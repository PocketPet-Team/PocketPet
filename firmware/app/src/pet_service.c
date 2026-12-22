#include "pet_service.h"

#include <errno.h>

#include <zephyr/bluetooth/att.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/sys/atomic.h>

#include "wire.h"
#include "bench_peripherals.h"
#include "panel.h"
#include <zephyr/devicetree.h>

#define GATED_MOTOR (DT_HAS_COMPAT_STATUS_OKAY(pocketpet_haptic_gate) && IS_ENABLED(CONFIG_POCKETPET_MOTOR))
#if GATED_MOTOR
static const struct bt_uuid_128 haptic_status_uuid = BT_UUID_INIT_128(PET_UUID_ENCODE(12));
#define ATT_HAPTIC_INHIBITED 0x80
static ssize_t read_haptic_status(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                                  void *buf, uint16_t len, uint16_t offset)
{
    const uint8_t status[] = {1, motor_needs_power_cycle()};
    return bt_gatt_attr_read(conn, attr, buf, len, offset, status, sizeof(status));
}
#endif

static const struct bt_uuid_128 service_uuid = BT_UUID_INIT_128(PET_SERVICE_UUID_VAL);
static const struct bt_uuid_128 state_uuid = BT_UUID_INIT_128(PET_STATE_UUID_VAL);
static const struct bt_uuid_128 find_uuid = BT_UUID_INIT_128(PET_FIND_UUID_VAL);

static const struct pet_service_callbacks *service_callbacks;
/* Set before BLE starts. A failed sleep preflight invalidates this boot's
 * power measurements, including on measurement images with logging off. */
static bool sleep_unverified;
/* Written by the application work item, read by the Bluetooth RX thread. */
static atomic_t stored_mood;

#define BENCH_PANEL (IS_ENABLED(CONFIG_POCKETPET_PANEL) && !IS_ENABLED(CONFIG_POCKETPET_COMPANION) && \
                     DT_HAS_COMPAT_STATUS_OKAY(pocketpet_panel_supply))
#if BENCH_PANEL
static const struct bt_uuid_128 panel_status_uuid = BT_UUID_INIT_128(PET_PANEL_STATUS_UUID_VAL);

static ssize_t read_panel_status(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                                 void *buf, uint16_t len, uint16_t offset)
{
    const uint8_t value[] = {1, panel_available_for_bench()};
    return bt_gatt_attr_read(conn, attr, buf, len, offset, value, sizeof(value));
}
#endif

static int bench_preflight(void)
{
    if (sleep_unverified) { return BT_GATT_ERR(PET_ATT_ERR_SENSOR_SLEEP_UNVERIFIED); }
#if BENCH_PANEL
    if (!panel_available_for_bench()) { return BT_GATT_ERR(PET_ATT_ERR_PANEL_UNAVAILABLE); }
#endif
    return 0;
}

#ifdef CONFIG_POCKETPET_MOTION_SLEEP
static const struct bt_uuid_128 sleep_uuid = BT_UUID_INIT_128(PET_SENSOR_SLEEP_UUID_VAL);

static ssize_t read_sensor_sleep(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                                 void *buf, uint16_t len, uint16_t offset)
{
    const uint8_t value[] = {1, !sleep_unverified};
    return bt_gatt_attr_read(conn, attr, buf, len, offset, value, sizeof(value));
}
#endif

#ifdef CONFIG_POCKETPET_RQ2
#include "lf_clock.h"

static const struct bt_uuid_128 rq2_uuid = BT_UUID_INIT_128(PET_RQ2_UUID_VAL);
static const struct bt_uuid_128 rq2_clock_uuid = BT_UUID_INIT_128(PET_RQ2_CLOCK_UUID_VAL);
static atomic_t param_updates;

void pet_service_note_param_update(void)
{
    atomic_inc(&param_updates);
}

static ssize_t read_rq2(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf,
                        uint16_t len, uint16_t offset)
{
    struct bt_conn_info info;
    uint8_t value[RQ2_CLOCK_BYTES];
    int err = bench_preflight();
    if (err) { return err; }
    if (bt_conn_get_info(conn, &info) != 0) {
        return BT_GATT_ERR(BT_ATT_ERR_UNLIKELY);
    }
    const struct rq2_parameters params = {
        .tx_dbm = CONFIG_BT_CTLR_TX_PWR_DBM,
        .requested_units = CONFIG_BT_PERIPHERAL_PREF_MIN_INT,
        .active_us = info.le.interval_us,
        .latency = info.le.latency,
        .timeout_units = info.le.timeout,
        .update_count = (uint32_t)atomic_get(&param_updates),
    };
    if (bt_uuid_cmp(attr->uuid, &rq2_clock_uuid.uuid) == 0) {
        wire_rq2_clocked(value, &params, active_lf_clock());
        return bt_gatt_attr_read(conn, attr, buf, len, offset, value, RQ2_CLOCK_BYTES);
    }
    wire_rq2(value, &params);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, value, RQ2_BYTES);
}
#endif

static void encode_state(uint8_t value[STATE_BYTES])
{
    wire_state(value, (uint8_t)atomic_get(&stored_mood));
}

static ssize_t read_state(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf,
                          uint16_t len, uint16_t offset)
{
    uint8_t value[STATE_BYTES];

    int err = bench_preflight();
    if (err) { return err; }
    encode_state(value);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, value, sizeof(value));
}

static ssize_t write_find(struct bt_conn *conn, const struct bt_gatt_attr *attr, const void *buf,
                          uint16_t len, uint16_t offset, uint8_t flags)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(attr);
    ARG_UNUSED(flags);

    switch (wire_find(buf, len, offset)) {
    case FIND_INVALID_OFFSET:
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_OFFSET);
    case FIND_INVALID_LENGTH:
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
    case FIND_INVALID_VALUE:
        return BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED);
    case FIND_ACCEPTED:
        break;
    }

    if (service_callbacks == NULL || service_callbacks->find_requested == NULL ||
        !service_callbacks->find_requested()) {
#if GATED_MOTOR
        if (motor_needs_power_cycle()) { return BT_GATT_ERR(ATT_HAPTIC_INHIBITED); }
#endif
        return BT_GATT_ERR(BT_ATT_ERR_INSUFFICIENT_RESOURCES);
    }
    return len;
}

static void state_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);

    if (service_callbacks != NULL && service_callbacks->notifications_changed != NULL) {
        service_callbacks->notifications_changed(value == BT_GATT_CCC_NOTIFY);
    }
}

/*
 * The bench keeps its original open Find write. The companion profile
 * requires a paired phone for commands, as the care service does.
 */
#define FIND_PERM (!IS_ENABLED(CONFIG_POCKETPET_COMPANION) ? BT_GATT_PERM_WRITE : \
                   IS_ENABLED(CONFIG_POCKETPET_PASSKEY) ? BT_GATT_PERM_WRITE_AUTHEN : \
                                                          BT_GATT_PERM_WRITE_ENCRYPT)
BT_GATT_SERVICE_DEFINE(pet_service,
    BT_GATT_PRIMARY_SERVICE(&service_uuid),
    BT_GATT_CHARACTERISTIC(&state_uuid.uuid, BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_READ, read_state, NULL, NULL),
    BT_GATT_CCC(state_ccc_changed, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
    BT_GATT_CHARACTERISTIC(&find_uuid.uuid,
                           BT_GATT_CHRC_WRITE | BT_GATT_CHRC_WRITE_WITHOUT_RESP,
                           FIND_PERM, NULL, write_find, NULL),
    IF_ENABLED(CONFIG_POCKETPET_RQ2,
        (BT_GATT_CHARACTERISTIC(&rq2_uuid.uuid, BT_GATT_CHRC_READ, BT_GATT_PERM_READ,
                                read_rq2, NULL, NULL),
         BT_GATT_CHARACTERISTIC(&rq2_clock_uuid.uuid, BT_GATT_CHRC_READ, BT_GATT_PERM_READ,
                                read_rq2, NULL, NULL),))
#if GATED_MOTOR
    BT_GATT_CHARACTERISTIC(&haptic_status_uuid.uuid, BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_READ, read_haptic_status, NULL, NULL),
    BT_GATT_CCC(NULL, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
#endif
#ifdef CONFIG_POCKETPET_MOTION_SLEEP
    BT_GATT_CHARACTERISTIC(&sleep_uuid.uuid, BT_GATT_CHRC_READ, BT_GATT_PERM_READ,
                           read_sensor_sleep, NULL, NULL),
#endif
#if BENCH_PANEL
    BT_GATT_CHARACTERISTIC(&panel_status_uuid.uuid, BT_GATT_CHRC_READ, BT_GATT_PERM_READ,
                           read_panel_status, NULL, NULL),
#endif
);

/* Index of the state value attribute in pet_service.attrs. */
#define STATE_VALUE_ATTR 2

#if GATED_MOTOR
static void notify_inhibit(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(haptic_notice, notify_inhibit);
static void notify_inhibit(struct k_work *work)
{
    ARG_UNUSED(work);
    if (bt_is_ready()) {
        const uint8_t status[] = {1, 1};
        int err = bt_gatt_notify_uuid(NULL, &haptic_status_uuid.uuid, pet_service.attrs,
                                      status, sizeof(status));
        if (err == -ENOMEM || err == -EAGAIN || err == -ENOBUFS) {
            k_work_reschedule(&haptic_notice, K_MSEC(250));
        }
    }
}
#endif

void pet_service_haptic_fault(void)
{
#if GATED_MOTOR
    /* A later subscriber also reads the sticky interlock on discovery. */
    k_work_reschedule(&haptic_notice, K_NO_WAIT);
#endif
}

void pet_service_init(const struct pet_service_callbacks *callbacks, bool sensor_sleep_failed)
{
    service_callbacks = callbacks;
    sleep_unverified = sensor_sleep_failed;
}

void pet_service_set_mood(uint8_t mood)
{
    atomic_set(&stored_mood, mood);
}

static void state_notification_sent(struct bt_conn *conn, void *user_data)
{
    ARG_UNUSED(conn);


    if (service_callbacks != NULL && service_callbacks->state_sent != NULL) {
        service_callbacks->state_sent((uintptr_t)user_data);
    }
}

int pet_service_notify_state(struct bt_conn *conn, uintptr_t generation)
{
    uint8_t value[STATE_BYTES];
    struct bt_gatt_notify_params params = {
        .attr = &pet_service.attrs[STATE_VALUE_ATTR],
        .data = value,
        .len = sizeof(value),
        .func = state_notification_sent,
        .user_data = (void *)generation,
    };

    encode_state(value);
    if (!bt_gatt_is_subscribed(conn, params.attr, BT_GATT_CCC_NOTIFY)) {
        return -ENOTCONN;
    }
    return bt_gatt_notify_cb(conn, &params);
}
