#include <errno.h>
#include <zephyr/bluetooth/att.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>

#include "bag_service.h"
#include "bag_watch.h"

LOG_MODULE_REGISTER(pocketpet_bag, LOG_LEVEL_INF);

static struct k_spinlock lock;
static struct bag_watch bag;
static uint64_t motor_until_ms;
static bool motor_running;
static struct bt_conn *owner;
static const struct bt_gatt_attr *status_attr;

static void settle(struct k_work *work);
static void publish(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(quiet_timer, settle);
static K_WORK_DELAYABLE_DEFINE(send_status, publish);

static void settle(struct k_work *work)
{
    ARG_UNUSED(work);
    k_spinlock_key_t key = k_spin_lock(&lock);
    uint64_t now = k_uptime_get();
    if (motor_running) {
        /* A successful stop starts a new quiet period. */
        k_spin_unlock(&lock, key);
        return;
    }
    if (bag_watch_settle(&bag, now)) {
        k_work_reschedule(&send_status, K_NO_WAIT);
    } else if (bag.phase == BAG_SETTLING) {
        /* Handling the bag extends this deadline without waking the radio. */
        k_work_reschedule(&quiet_timer, K_MSEC(bag.quiet_until_ms - now));
    }
    k_spin_unlock(&lock, key);
}

void bag_service_motion(uint64_t now)
{
    k_spinlock_key_t key = k_spin_lock(&lock);
    if (bag_watch_motion(&bag, now, CONFIG_POCKETPET_BAG_MIN_GAP_MS,
                         CONFIG_POCKETPET_BAG_WINDOW_MS)) {
        k_work_reschedule(&send_status, K_NO_WAIT);
    }
    k_spin_unlock(&lock, key);
}

void bag_service_set_motor_state(bool running, uint64_t quiet_until_ms)
{
    k_spinlock_key_t key = k_spin_lock(&lock);
    motor_running = running;
    motor_until_ms = quiet_until_ms;
    bag_watch_mask_motor(&bag, quiet_until_ms);
    if (!running && bag.phase == BAG_SETTLING) {
        int64_t remaining = (int64_t)bag.quiet_until_ms - k_uptime_get();
        k_work_reschedule(&quiet_timer, K_MSEC(MAX(0, remaining)));
    }
    k_spin_unlock(&lock, key);
}

static void publish(struct k_work *work)
{
    ARG_UNUSED(work);
    uint8_t bytes[BAG_STATUS_BYTES];
    k_spinlock_key_t key = k_spin_lock(&lock);
    bool report = bag.phase == BAG_WATCHING || bag.phase == BAG_MOVED;
    struct bt_conn *conn = owner && report ? bt_conn_ref(owner) : NULL;
    const struct bt_gatt_attr *attr = status_attr;
    uint32_t session = bag.session;
    bag_watch_encode(&bag, bytes);
    k_spin_unlock(&lock, key);
    if (!conn) {
        return;
    }
    int err = bt_gatt_notify(conn, attr, bytes, sizeof(bytes));
    if (err == -ENOMEM || err == -ENOBUFS || err == -EAGAIN || err == -EBUSY) {
        key = k_spin_lock(&lock);
        if (owner == conn && bag.session == session) {
            k_work_reschedule(&send_status, K_MSEC(250));
        }
        k_spin_unlock(&lock, key);
    } else if (err) {
        LOG_WRN("Bag watch notification failed (%d)", err);
    }
    bt_conn_unref(conn);
}

ssize_t bag_service_read(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf,
                         uint16_t len, uint16_t offset)
{
    uint8_t bytes[BAG_STATUS_BYTES];
    k_spinlock_key_t key = k_spin_lock(&lock);
    bag_watch_encode(&bag, bytes);
    k_spin_unlock(&lock, key);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, bytes, sizeof(bytes));
}

ssize_t bag_service_write(struct bt_conn *conn, const struct bt_gatt_attr *attr, const void *buf,
                          uint16_t len, uint16_t offset, uint8_t flags)
{
    ARG_UNUSED(flags);
    const uint8_t *bytes = buf;
    if (offset) { return BT_GATT_ERR(BT_ATT_ERR_INVALID_OFFSET); }
    if (len != BAG_COMMAND_BYTES) { return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN); }
    if (bytes[1] && !bt_gatt_is_subscribed(conn, attr, BT_GATT_CCC_NOTIFY)) {
        return BT_GATT_ERR(BT_ATT_ERR_CCC_IMPROPER_CONF);
    }
    struct bt_conn *release = NULL;
    k_spinlock_key_t key = k_spin_lock(&lock);
    uint32_t previous = bag.session;
    uint64_t now = k_uptime_get();
    if ((owner && owner != conn) || !bag_watch_command(&bag, bytes, len, MAX(now, motor_until_ms))) {
        k_spin_unlock(&lock, key);
        return BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED);
    }
    if (bag.session != previous) {
        if (bag.phase == BAG_OFF) {
            release = owner;
            owner = NULL;
            k_work_cancel_delayable(&quiet_timer);
            k_work_cancel_delayable(&send_status);
        } else {
            if (!owner) { owner = bt_conn_ref(conn); }
            status_attr = attr;
            k_work_reschedule(&quiet_timer, K_SECONDS(bag.quiet_s));
        }
    }
    k_spin_unlock(&lock, key);
    if (release) { bt_conn_unref(release); }
    return len;
}

static void disconnected(struct bt_conn *conn, uint8_t reason)
{
    ARG_UNUSED(reason);
    k_spinlock_key_t key = k_spin_lock(&lock);
    bool release = owner == conn;
    if (release) {
        owner = NULL;
        bag = (struct bag_watch){0};
        k_work_cancel_delayable(&quiet_timer);
        k_work_cancel_delayable(&send_status);
    }
    k_spin_unlock(&lock, key);
    if (release) { bt_conn_unref(conn); }
}

BT_CONN_CB_DEFINE(bag_connections) = { .disconnected = disconnected };
