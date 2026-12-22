#include <errno.h>
#include <zephyr/bluetooth/att.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/settings/settings.h>
#include <zephyr/sys/byteorder.h>

#include "companion.h"
#include "bench_peripherals.h"
#include "pet_care.h"
#include "pet_service.h"
#ifdef POCKETPET_HAS_BAG_SERVICE
#include "bag_service.h"
static const struct bt_uuid_128 bag_uuid = BT_UUID_INIT_128(PET_UUID_ENCODE(11));
#endif

LOG_MODULE_REGISTER(pocketpet_care, LOG_LEVEL_INF);

#define CARE_KEY "pocketpet/care"
static const struct care_rules rules = {
    .digestion_ms = CONFIG_POCKETPET_DIGESTION_S * 1000U,
    .nap_ms = CONFIG_POCKETPET_NAP_S * 1000U,
    .reaction_ms = CONFIG_POCKETPET_MEAL_FEEDBACK_MS,
    .motion_cooldown_ms = CONFIG_POCKETPET_MOTION_COOLDOWN_MS,
    .tilt_window_ms = CONFIG_POCKETPET_TILT_WINDOW_MS,
    .hold_ms = CONFIG_POCKETPET_HOLD_MS, .tilt_threshold = CONFIG_POCKETPET_TILT_THRESHOLD,
    .portion = CONFIG_POCKETPET_MEAL_PORTION, .hungry_at = CONFIG_POCKETPET_HUNGRY_AT,
};
static const struct bt_uuid_128 service_uuid = BT_UUID_INIT_128(PET_UUID_ENCODE(6));
static const struct bt_uuid_128 care_uuid = BT_UUID_INIT_128(PET_UUID_ENCODE(7));
static const struct bt_uuid_128 feed_uuid = BT_UUID_INIT_128(PET_UUID_ENCODE(8));
static const struct bt_uuid_128 profile_uuid = BT_UUID_INIT_128(PET_UUID_ENCODE(9));
static const struct bt_uuid_128 snapshot_uuid = BT_UUID_INIT_128(PET_UUID_ENCODE(10));

/* One worker owns mutations and flash. Bluetooth readers copy the last commit. */
static struct k_spinlock lock;
static struct pet_care pet;
static struct care_value published;
static uint32_t pending_meal;
static uint64_t armed_deadline;
static int (*draw)(uint8_t, uint8_t, uint8_t);
static unsigned frame_failures;
static bool started;
static void apply_meal(struct k_work *work);
static void deadline_elapsed(struct k_work *work);
static K_WORK_DEFINE(meal_work, apply_meal);
static K_WORK_DELAYABLE_DEFINE(state_timer, deadline_elapsed);

#define WARNING_INPUT DT_ALIAS(pocketpet_battery_warning)
#if DT_NODE_HAS_STATUS(WARNING_INPUT, okay)
static const struct gpio_dt_spec warning = GPIO_DT_SPEC_GET(WARNING_INPUT, gpios);
static struct gpio_callback warning_callback;
static void update_power(struct k_work *work);
static K_WORK_DEFINE(power_work, update_power);
#endif

static ssize_t read_care(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf,
                         uint16_t len, uint16_t offset)
{
    k_spinlock_key_t key = k_spin_lock(&lock);
    struct care_value value = published;
    k_spin_unlock(&lock, key);
    uint8_t bytes[CARE_BYTES];
    care_encode(bytes, &value);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, bytes, sizeof(bytes));
}

static ssize_t write_feed(struct bt_conn *conn, const struct bt_gatt_attr *attr, const void *buf,
                          uint16_t len, uint16_t offset, uint8_t flags)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(attr);
    ARG_UNUSED(flags);
    uint32_t sequence;
    if (offset) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_OFFSET);
    }
    if (len != FEED_BYTES) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
    }
    if (!feed_decode(&sequence, buf, len)) {
        return BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED);
    }
    k_spinlock_key_t key = k_spin_lock(&lock);
    enum feed_status status = care_sequence(published.sequence, sequence);
    if (status == FEED_REPLAY || sequence == pending_meal) {
        k_spin_unlock(&lock, key);
        return len;
    }
    if (status != FEED_NEW || pending_meal) {
        k_spin_unlock(&lock, key);
        return BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED);
    }
    if (published.phase == CARE_ATTENTIVE) {
        k_spin_unlock(&lock, key);
        return BT_GATT_ERR(BT_ATT_ERR_INSUFFICIENT_RESOURCES);
    }
    pending_meal = sequence;
    k_spin_unlock(&lock, key);
    k_work_submit(&meal_work);
    return len;
}

static ssize_t read_profile(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf,
                            uint16_t len, uint16_t offset)
{
    uint8_t bytes[30] = {1, 0, rules.portion, rules.hungry_at};
    sys_put_le32(CONFIG_POCKETPET_DIGESTION_S, bytes + 4);
    sys_put_le32(CONFIG_POCKETPET_NAP_S, bytes + 8);
#ifdef CONFIG_POCKETPET_MOTION
    bytes[1] = IS_ENABLED(CONFIG_POCKETPET_MOTION_POLL) ? 2 : 1;
    bytes[26] = CONFIG_POCKETPET_MOTION_THRESHOLD;
    sys_put_le16(CONFIG_POCKETPET_MOTION_DURATION, bytes + 27);
#ifdef CONFIG_POCKETPET_MOTION_POLL
    sys_put_le32(CONFIG_POCKETPET_MOTION_POLL_MS, bytes + 12);
#endif
#endif
    sys_put_le16(rules.hold_ms, bytes + 16);
    sys_put_le16(rules.reaction_ms, bytes + 18);
    sys_put_le16(rules.tilt_threshold, bytes + 20);
    sys_put_le16(rules.tilt_window_ms, bytes + 22);
    sys_put_le16(rules.motion_cooldown_ms, bytes + 24);
    bytes[29] = (IS_ENABLED(CONFIG_POCKETPET_PANEL) ? 1 : 0) |
                (IS_ENABLED(CONFIG_POCKETPET_MOTOR) ? 2 : 0) |
                (DT_NODE_HAS_STATUS(WARNING_INPUT, okay) ? 4 : 0);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, bytes, sizeof(bytes));
}

/* With a panel the phone must have entered the code. Otherwise a paired link is enough. */
#define READ_PAIRED (IS_ENABLED(CONFIG_POCKETPET_PASSKEY) ? BT_GATT_PERM_READ_AUTHEN : \
                                                           BT_GATT_PERM_READ_ENCRYPT)
#define WRITE_PAIRED (IS_ENABLED(CONFIG_POCKETPET_PASSKEY) ? BT_GATT_PERM_WRITE_AUTHEN : \
                                                            BT_GATT_PERM_WRITE_ENCRYPT)
BT_GATT_SERVICE_DEFINE(care_service,
    BT_GATT_PRIMARY_SERVICE(&service_uuid),
    BT_GATT_CHARACTERISTIC(&care_uuid.uuid, BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           READ_PAIRED, read_care, NULL, NULL),
    BT_GATT_CCC(NULL, READ_PAIRED | WRITE_PAIRED),
    BT_GATT_CHARACTERISTIC(&feed_uuid.uuid, BT_GATT_CHRC_WRITE, WRITE_PAIRED,
                           NULL, write_feed, NULL),
    BT_GATT_CHARACTERISTIC(&profile_uuid.uuid, BT_GATT_CHRC_READ, READ_PAIRED,
                           read_profile, NULL, NULL),
    /* Core Bluetooth uses the same delegate for reads and notifications.
     * A read-only alias lets the phone distinguish each radio operation. */
    BT_GATT_CHARACTERISTIC(&snapshot_uuid.uuid, BT_GATT_CHRC_READ, READ_PAIRED,
                           read_care, NULL, NULL),
#ifdef POCKETPET_HAS_BAG_SERVICE
    BT_GATT_CHARACTERISTIC(&bag_uuid.uuid, BT_GATT_CHRC_READ | BT_GATT_CHRC_WRITE | BT_GATT_CHRC_NOTIFY,
                           READ_PAIRED | WRITE_PAIRED,
                           bag_service_read, bag_service_write, NULL),
    BT_GATT_CCC(NULL, READ_PAIRED | WRITE_PAIRED)
#endif
);

static int checkpoint(const struct care_value *value)
{
    uint8_t bytes[CARE_BYTES];
    care_encode(bytes, value);
    return settings_save_one(CARE_KEY, bytes, CARE_CHECKPOINT_BYTES);
}

struct care_transfer {
    uint8_t bytes[CARE_BYTES];
    int error;
};

static void notify_peer(struct bt_conn *conn, void *context)
{
    struct care_transfer *transfer = context;
    const struct bt_gatt_attr *value = &care_service.attrs[2];
    if (bt_gatt_is_subscribed(conn, value, BT_GATT_CCC_NOTIFY)) {
        transfer->error = bt_gatt_notify(conn, value, transfer->bytes, sizeof(transfer->bytes));
    }
}

static void sync_latest(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(notify_retry, sync_latest);
static unsigned retry_ms;

static void render_latest(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(frame_retry, render_latest);

static void render_latest(struct k_work *work)
{
    ARG_UNUSED(work);
    if (draw(published.mood, published.fullness, published.phase) == 0) {
        frame_failures = 0;
        (void)k_work_cancel_delayable(&frame_retry);
    } else if (++frame_failures <= 3) {
        /* Redraw the current snapshot after a transient bus fault. A broken
         * panel gets three retries per face change rather than a permanent wake loop. */
        (void)k_work_reschedule(&frame_retry, K_MSEC(50U << (frame_failures - 1)));
    }
}

static void sync_latest(struct k_work *work)
{
    ARG_UNUSED(work);
    struct care_transfer transfer = {0};
    care_encode(transfer.bytes, &published);
    bt_conn_foreach(BT_CONN_TYPE_LE, notify_peer, &transfer);
    if (transfer.error == -ENOMEM || transfer.error == -EAGAIN ||
        transfer.error == -ENOBUFS || transfer.error == -EBUSY) {
        retry_ms = retry_ms ? MIN(2 * retry_ms, 1000U) : 50;
        (void)k_work_reschedule(&notify_retry, K_MSEC(retry_ms));
    } else if (retry_ms) {
        retry_ms = 0;
        (void)k_work_cancel_delayable(&notify_retry);
    }
}

/* The panel and subscribed phones consume precisely the snapshot served by reads.
 * A deadline exists only while a visible transition or digestion point is due. */
static void publish(enum inky_input input)
{
    uint64_t now = k_uptime_get();
    struct care_value value = care_read(&pet, now, &rules);
    k_spinlock_key_t key = k_spin_lock(&lock);
    struct care_value previous = published;
    bool changed = care_publish(&published, value);
    value = published;
    k_spin_unlock(&lock, key);
    bool face_changed = value.phase != previous.phase || value.mood != previous.mood ||
                        care_food_marks(value.fullness) != care_food_marks(previous.fullness);
    if (IS_ENABLED(CONFIG_POCKETPET_INKY)) {
        inky_view_update(value, input);
    } else if (face_changed || !started) {
        frame_failures = 0;
        render_latest(NULL);
    }
    if (started && changed) {
        sync_latest(NULL);
    }
    started = true;
    uint64_t deadline = care_deadline(&pet, now, &rules);
    if (armed_deadline != deadline) {
        armed_deadline = deadline;
        if (deadline) {
            (void)k_work_reschedule(&state_timer, K_MSEC(deadline - now));
        } else {
            (void)k_work_cancel_delayable(&state_timer);
        }
    }
}

void companion_indication(enum inky_input input)
{
    if (started && IS_ENABLED(CONFIG_POCKETPET_INKY)) {
        inky_view_update(published, input);
    }
}

bool companion_allows_find(void)
{
#if DT_NODE_HAS_STATUS(WARNING_INPUT, okay)
    /* A failed read also keeps the actuator idle. The board's hardware gate
     * independently removes drive when the electrical warning is asserted. */
    return gpio_pin_get_dt(&warning) == 0;
#else
    return true;
#endif
}

#if DT_NODE_HAS_STATUS(WARNING_INPUT, okay)
static void update_power(struct k_work *work)
{
    ARG_UNUSED(work);
    int level = gpio_pin_get_dt(&warning);
    pet.value.power = level < 0 ? CARE_POWER_UNKNOWN : level ? CARE_POWER_LOW : CARE_POWER_NORMAL;
    if (started) { publish(INKY_SNAPSHOT); }
}

static void warning_changed(const struct device *port, struct gpio_callback *cb, gpio_port_pins_t pins)
{
    ARG_UNUSED(port);
    ARG_UNUSED(cb);
    ARG_UNUSED(pins);
    k_work_submit(&power_work);
}
#endif

static void deadline_elapsed(struct k_work *work)
{
    ARG_UNUSED(work);
    armed_deadline = 0;
    publish(INKY_SNAPSHOT);
}

static void apply_meal(struct k_work *work)
{
    ARG_UNUSED(work);
    k_spinlock_key_t key = k_spin_lock(&lock);
    uint32_t sequence = pending_meal;
    k_spin_unlock(&lock, key);
    struct pet_care next = pet;
    bool held = next.held;
    care_feed(&next, sequence, k_uptime_get(), &rules);
    next.held = held;
    int err = checkpoint(&next.value);
    if (!err) {
        pet = next;
        publish(INKY_ACTION);
    }
    key = k_spin_lock(&lock);
    pending_meal = 0;
    k_spin_unlock(&lock, key);
    if (err) {
        LOG_ERR("Meal checkpoint failed (%d)", err);
    }
}

void companion_update_mood(uint8_t mood, bool button)
{
    if (!started || (!button && pet.value.mood == mood)) {
        return;
    }
    pet.value.mood = mood;
    if (button) {
        uint64_t now = k_uptime_get();
        care_pet(&pet, now, &rules);
        struct care_value value = care_read(&pet, now, &rules);
        if (checkpoint(&value)) {
            LOG_ERR("Button checkpoint failed");
        }
    }
    publish(button ? INKY_ACTION : INKY_SNAPSHOT);
}

int companion_start(void)
{
#if DT_NODE_HAS_STATUS(WARNING_INPUT, okay)
    int err = gpio_pin_interrupt_configure_dt(&warning, GPIO_INT_EDGE_BOTH);
    if (err) { return err; }
#endif
    publish(INKY_SNAPSHOT);
#if DT_NODE_HAS_STATUS(WARNING_INPUT, okay)
    k_work_submit(&power_work);
#endif
    return 0;
}

void companion_touch(void)
{
    if (started) {
        care_touch(&pet, k_uptime_get());
        publish(INKY_ACTION);
    }
}

void companion_local_meal(void)
{
    if (!started) { return; }
    struct pet_care next = pet;
    care_local_feed(&next, k_uptime_get(), &rules);
    int err = checkpoint(&next.value);
    if (!err) {
        pet = next;
    } else {
        pet.held = false;
        LOG_ERR("Local meal checkpoint failed");
    }
    publish(err ? INKY_SNAPSHOT : INKY_ACTION);
}

void companion_motion(int16_t x, int16_t y, int16_t z)
{
    uint64_t now = k_uptime_get();
    if (!started) { return; }
#ifdef POCKETPET_HAS_BAG_SERVICE
    bag_service_motion(now);
#endif
    if (care_motion(&pet, x, y, z, now, &rules)) {
        publish(INKY_ACTION);
    }
}

void companion_set_motor_state(bool running, uint32_t quiet_ms)
{
    const int64_t deadline = k_uptime_get() + quiet_ms;
    if (IS_ENABLED(CONFIG_POCKETPET_MOTION)) {
        motion_set_motor_state(running, deadline);
    }
#ifdef POCKETPET_HAS_BAG_SERVICE
    bag_service_set_motor_state(running, deadline);
#endif
    pet.tilt_side = 0;
}

int companion_init(uint8_t *initial_mood, int (*show)(uint8_t, uint8_t, uint8_t))
{
    int err = settings_subsys_init();
    if (err) {
        return err;
    }
    care_init(&pet, k_uptime_get());
    uint8_t bytes[CARE_CHECKPOINT_BYTES + 1];
    ssize_t size = settings_load_one(CARE_KEY, bytes, sizeof(bytes));
    if (size < 0 && size != -ENOENT) {
        return (int)size;
    }
    if (size > 0 && !care_restore(&pet, bytes, (size_t)size)) {
        /* A record from another firmware version must not keep the tag from
         * starting. The defaults stay, and the next meal or press replaces it. */
        LOG_ERR("Pet checkpoint unreadable, starting over");
    }
    draw = show;
    *initial_mood = pet.value.mood;
#if DT_NODE_HAS_STATUS(WARNING_INPUT, okay)
    if (!gpio_is_ready_dt(&warning)) { return -ENODEV; }
    err = gpio_pin_configure_dt(&warning, GPIO_INPUT);
    gpio_init_callback(&warning_callback, warning_changed, BIT(warning.pin));
    if (!err) { err = gpio_add_callback(warning.port, &warning_callback); }
    if (err) { return err; }
    update_power(NULL);
#endif
    LOG_INF("Meal portion %u, digestion %u s/point, feedback %u ms",
            CONFIG_POCKETPET_MEAL_PORTION, CONFIG_POCKETPET_DIGESTION_S,
            CONFIG_POCKETPET_MEAL_FEEDBACK_MS);
    return 0;
}
