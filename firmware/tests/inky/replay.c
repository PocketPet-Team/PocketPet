/* Run the production tag and its workqueue. Only the controller-facing BLE
 * edges are injected. GPIO, I2C, NVS, gesture timing and LCD writes run in Zephyr. */
#include <string.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/drivers/display.h>
#include <zephyr/drivers/gpio/gpio_emul.h>
#include <zephyr/ztest.h>

#include "inky.h"
#include "marker.h"
#include "bag_watch.h"
#include "pet_care.h"
#include "pet_service.h"

BUILD_ASSERT(IS_ENABLED(CONFIG_POCKETPET_INKY));
extern int boot_tag(void);
extern void fixture_tilt(int16_t x);
extern void fixture_motion_event(void);
extern unsigned fixture_samples(void);
extern bool fixture_playing(void);
extern void fixture_reject_motor_stop(bool reject);
extern void fixture_reject_motion_status(bool reject);
extern const struct bt_gatt_service_static care_service, pet_service;
static const struct gpio_dt_spec button = GPIO_DT_SPEC_GET(DT_ALIAS(sw0), gpios);
static const struct gpio_dt_spec wake = GPIO_DT_SPEC_GET(DT_ALIAS(pocketpet_wake), gpios);
static const struct gpio_dt_spec warning = GPIO_DT_SPEC_GET(DT_ALIAS(pocketpet_battery_warning), gpios);
static bt_addr_le_t peer = {.type = BT_ADDR_LE_PUBLIC, .a.val = {1}};
static max_align_t connection_token;
static struct bt_conn *const link = (struct bt_conn *)&connection_token;

/* The injected controller has no bond database or initialized host work
 * items. Keep care checkpoints on the actual settings/NVS path. */
int __real_settings_load_subtree(const char *subtree);
int __wrap_settings_load_subtree(const char *subtree)
{
    return subtree && !strcmp(subtree, "bt") ? 0 : __real_settings_load_subtree(subtree);
}
int __wrap_bt_enable(bt_ready_cb_t cb) { return 0; }
static bool fail_fast_start = true, fail_slow_start = true;
static int64_t fast_started, slow_started;
static unsigned adv_attempts;
int __wrap_bt_le_adv_start(const struct bt_le_adv_param *param, const struct bt_data *ad,
                           size_t ad_len, const struct bt_data *sd, size_t sd_len)
{
    ++adv_attempts;
    bool fast = param->interval_min == CONFIG_POCKETPET_ADV_FAST_INTERVAL;
    bool *fail = fast ? &fail_fast_start : &fail_slow_start;
    if (*fail) {
        *fail = false;
        return -ENOMEM;
    }
    if (fast) {
        fast_started = k_uptime_get();
    } else {
        slow_started = k_uptime_get();
    }
    return 0;
}
int __wrap_bt_le_adv_stop(void) { return 0; }
struct bt_conn *__wrap_bt_conn_ref(struct bt_conn *conn) { return conn; }
void __wrap_bt_conn_unref(struct bt_conn *conn) {}
const bt_addr_le_t *__wrap_bt_conn_get_dst(const struct bt_conn *conn) { return &peer; }
int __wrap_bt_conn_get_info(const struct bt_conn *conn, struct bt_conn_info *info)
{
    *info = (struct bt_conn_info){.type = BT_CONN_TYPE_LE};
    return 0;
}

static const struct bt_gatt_attr *bag_attr;
static bool bag_subscribed;
static uint8_t bag_notification[BAG_STATUS_BYTES];
static unsigned bag_notifications;
static const struct bt_gatt_attr *routine_attr;
static unsigned routine_attempts;
static K_SEM_DEFINE(state_submitted, 0, 1);

bool __wrap_bt_gatt_is_subscribed(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                                  uint16_t ccc)
{
    return conn == link && ccc == BT_GATT_CCC_NOTIFY &&
           (attr == routine_attr || (attr == bag_attr && bag_subscribed));
}

int __wrap_bt_gatt_notify_cb(struct bt_conn *conn, struct bt_gatt_notify_params *params)
{
    if (params->attr == routine_attr) {
        if (++routine_attempts == 1) {
            return -ENOMEM;
        }
        params->func(conn, params->user_data);
        k_sem_give(&state_submitted);
        return 0;
    }
    zassert_true(conn == link && params->attr == bag_attr && bag_subscribed);
    zassert_equal(params->len, sizeof(bag_notification));
    memcpy(bag_notification, params->data, params->len);
    ++bag_notifications;
    return 0;
}

static uint8_t screen[INKY_PANEL_BYTES], expected[INKY_PANEL_BYTES];
static unsigned attempts, fail_writes;
static int record(const struct device *dev, uint16_t x, uint16_t y,
                  const struct display_buffer_descriptor *desc, const void *buf)
{
    zassert_true(!x && !y && desc->width == 144 && desc->height == 168 &&
                 desc->pitch == 144 && desc->buf_size == sizeof(screen));
    ++attempts;
    if (fail_writes) {
        --fail_writes;
        memset(screen, 0, sizeof(screen));
        return -EIO;
    }
    memcpy(screen, buf, sizeof(screen));
    return 0;
}
static DEVICE_API(display, recording_api) = {.write = record};
DEVICE_DT_DEFINE(DT_ALIAS(pocketpet_panel), NULL, NULL, NULL, NULL, POST_KERNEL, 80, &recording_api);

static bool sprite_matches(void)
{
    for (size_t row = 28; row < 124; ++row) {
        if (memcmp(screen + row * 18 + 1, expected + row * 18 + 1, 16)) {
            return false;
        }
    }
    return true;
}

static unsigned seen;
static uint16_t expect_pose(enum inky_clip clip, uint32_t elapsed, int timeout_ms)
{
    uint16_t delay = inky_draw(expected, clip, elapsed);
    int64_t until = k_uptime_get() + timeout_ms;
    while (!sprite_matches() && k_uptime_get() < until) {
        k_msleep(2);
    }
    zassert_true(sprite_matches(), "Missing clip %d at artistic time %u (writes %u)",
                 (int)clip, (unsigned)elapsed, attempts);
    return delay;
}

static void verify_clip(enum inky_clip clip, const char *name)
{
    uint32_t elapsed = 0;
    uint16_t delay;
    do {
        delay = expect_pose(clip, elapsed, elapsed ? 350 : 1150);
        elapsed += delay;
    } while (delay);
    seen |= BIT(clip);
    printk("Verified %s through its holding frame\n", name);
}
#define expect_clip(clip) verify_clip(clip, #clip)

static void input(const struct gpio_dt_spec *pin, bool active)
{
    bool physical_high = (pin->dt_flags & GPIO_ACTIVE_LOW) ? !active : active;
    zassert_ok(gpio_emul_input_set_dt(pin, physical_high));
    k_msleep(2);
}

static void tilt(int16_t x)
{
    input(&wake, false);
    fixture_tilt(x);
    input(&wake, true);
}

static const struct bt_gatt_attr *attribute(const struct bt_gatt_service_static *service, uint8_t id)
{
    struct bt_uuid_128 uuid = BT_UUID_INIT_128(PET_UUID_ENCODE(id));
    for (size_t i = 0; i < service->attr_count; ++i) {
        if (!bt_uuid_cmp(service->attrs[i].uuid, &uuid.uuid)) {
            return &service->attrs[i];
        }
    }
    return NULL;
}

static void feed(uint8_t sequence)
{
    const struct bt_gatt_attr *attr = attribute(&care_service, 8);
    uint8_t bytes[FEED_BYTES] = {1, sequence};
    zassert_not_null(attr);
    zassert_equal(attr->write(link, attr, bytes, sizeof(bytes), 0, 0), sizeof(bytes));
    k_msleep(2);
}

static ssize_t find(uint8_t command)
{
    const struct bt_gatt_attr *attr = attribute(&pet_service, 3);
    zassert_not_null(attr);
    return attr->write(link, attr, &command, 1, 0, 0);
}

static const struct bt_conn_cb *tag_callbacks(void)
{
    STRUCT_SECTION_FOREACH(bt_conn_cb, cb) {
        if (cb->connected && cb->disconnected && cb->recycled && cb->security_changed &&
            cb->le_param_updated) {
            return cb;
        }
    }
    return NULL;
}

static void buttons_and_food(void)
{
    input(&button, true);
    expect_clip(INKY_ATTENTIVE);
    input(&button, false);
    expect_clip(INKY_PETTED);
    expect_clip(INKY_GROOM);
    input(&button, true);
    input(&button, false);
    expect_clip(INKY_KNEAD);
    input(&button, true);
    k_msleep(CONFIG_POCKETPET_HOLD_MS);
    input(&button, false);
    expect_clip(INKY_EATING);

    /* Two accepted phone meals in the same reaction window restart its first
     * frame; replaying a receipt does not restart the animation. */
    feed(1);
    expect_pose(INKY_EATING, 0, 80);
    expect_pose(INKY_EATING, 140, 220);
    unsigned before = attempts;
    feed(1);
    zassert_equal(attempts, before);
    feed(2);
    expect_pose(INKY_EATING, 0, 80);
    feed(3);
    expect_clip(INKY_FULL);
}

static void movement(void)
{
    k_msleep(950);
    tilt(-900);
    expect_clip(INKY_EXPLORING);
    tilt(900);
    expect_clip(INKY_PLAYING);
    k_msleep(1050);
    tilt(900);
    tilt(-900);
    expect_clip(INKY_PEEK);
    expect_pose(INKY_ASLEEP, 0, CONFIG_POCKETPET_NAP_S * 1000 + 100);
    expect_clip(INKY_ASLEEP);
    tilt(900);
    expect_clip(INKY_STRETCH);
}

static void links_and_power(void)
{
    k_msleep(1000);
    const struct bt_conn_cb *cb = tag_callbacks();
    zassert_not_null(cb);
    unsigned before = attempts;
    bt_addr_le_t identity = peer;
    peer.type = BT_ADDR_LE_RANDOM;
    peer.a.val[5] = 0x40;
    cb->connected(link, 0);
    cb->security_changed(link, BT_SECURITY_L2, BT_SECURITY_ERR_SUCCESS);
    cb->identity_resolved(link, &peer, &identity);
    peer = identity;
    k_msleep(5);
    zassert_equal(attempts, before);
    cb->disconnected(link, 0);
    cb->connected(link, 0);
    cb->security_changed(link, BT_SECURITY_L1, BT_SECURITY_ERR_SUCCESS);
    k_msleep(5);
    zassert_equal(attempts, before);
    cb->security_changed(link, BT_SECURITY_L2, BT_SECURITY_ERR_SUCCESS);
    expect_clip(INKY_REUNION);
    before = attempts;
    cb->security_changed(link, BT_SECURITY_L2, BT_SECURITY_ERR_SUCCESS);
    k_msleep(5);
    zassert_equal(attempts, before);

    zassert_true(find(0) < 0);
    zassert_equal(find(1), 1);
    expect_pose(INKY_FIND, 0, 80);
    zassert_true(fixture_playing());
    expect_clip(INKY_FIND);
    input(&button, true);
    expect_pose(INKY_ATTENTIVE, 0, 60);
    input(&button, false);
    k_msleep(100);
    input(&warning, true);
    expect_clip(INKY_LOW_POWER);
    zassert_true(find(1) < 0);
    before = attempts;
    k_msleep(180);
    zassert_equal(attempts, before);
    input(&warning, false);
    zassert_true(find(1) == 1);
    expect_pose(INKY_FIND, 0, 60);
    /* The button cuts off an in-flight Find. Its queued beat must not repaint. */
    input(&button, true);
    expect_clip(INKY_ATTENTIVE);
    k_msleep(180);
    expect_pose(INKY_ATTENTIVE, UINT32_MAX, 0);
    input(&button, false);
}

static void watch_bag(void)
{
    uint8_t command[BAG_COMMAND_BYTES] = {1, 1, 0x78, 0x56, 0x34, 0x12};
    uint8_t expected[BAG_STATUS_BYTES] = {1, BAG_SETTLING, 1, 0x78, 0x56, 0x34, 0x12};
    uint8_t value[BAG_STATUS_BYTES];
    bag_attr = attribute(&care_service, 11);
    zassert_not_null(bag_attr);
    zassert_true(bag_attr->perm & BT_GATT_PERM_READ_ENCRYPT);
    zassert_true(bag_attr->perm & BT_GATT_PERM_WRITE_ENCRYPT);
    zassert_false(bag_attr->perm & (BT_GATT_PERM_READ | BT_GATT_PERM_WRITE));
    zassert_true(bag_attr->write(link, bag_attr, command, sizeof(command), 0, 0) < 0);
    bag_subscribed = true;
    zassert_equal(bag_attr->write(link, bag_attr, command, sizeof(command), 0, 0), sizeof(command));
    zassert_equal(bag_attr->read(link, bag_attr, value, sizeof(value), 0), sizeof(value));
    zassert_mem_equal(value, expected, sizeof(value));
    k_msleep(1050);
    expected[1] = BAG_WATCHING;
    zassert_equal(bag_notifications, 1);
    zassert_mem_equal(bag_notification, expected, sizeof(expected));
    tilt(-900);
    k_msleep(200);
    zassert_equal(bag_notifications, 1);
    tilt(900);
    expected[1] = BAG_MOVED;
    zassert_equal(bag_notifications, 2);
    zassert_mem_equal(bag_notification, expected, sizeof(expected));
    tilt(-900);
    k_msleep(200);
    tilt(900);
    zassert_equal(bag_notifications, 2);
    command[1] = 0;
    zassert_equal(bag_attr->write(link, bag_attr, command, sizeof(command), 0, 0), sizeof(command));
    zassert_equal(bag_attr->read(link, bag_attr, value, sizeof(value), 0), sizeof(value));
    const uint8_t off[BAG_STATUS_BYTES] = {1, BAG_OFF};
    zassert_mem_equal(value, off, sizeof(value));
    printk("PASS: bag GATT permissions, settled and moved packets, one-shot delivery and stop\n");
}

static int link_marker(void)
{
    static const struct gpio_dt_spec low = GPIO_DT_SPEC_GET_BY_IDX(DT_NODELABEL(bench_markers), gpios, 0);
    static const struct gpio_dt_spec high = GPIO_DT_SPEC_GET_BY_IDX(DT_NODELABEL(bench_markers), gpios, 1);
    return gpio_emul_output_get_dt(&low) | (gpio_emul_output_get_dt(&high) << 1);
}

static void connection_during_retry(void)
{
    const struct bt_conn_cb *cb = tag_callbacks();
    fail_fast_start = true;
    cb->disconnected(link, 0);
    cb->recycled();
    k_msleep(10);
    zassert_false(fail_fast_start);
    zassert_equal(link_marker(), MARKER_STATE_IDLE, "a rejected start must not mark advertising");
    unsigned before = adv_attempts;
    cb->connected(link, 0);
    k_msleep(250);
    zassert_equal(adv_attempts, before, "a new link must cancel the retry");
    zassert_equal(link_marker(), MARKER_STATE_CONNECTED);
}

static void wait_for_poll(void)
{
    unsigned before = fixture_samples();
    int64_t deadline = k_uptime_get() + 2 * CONFIG_POCKETPET_MOTION_POLL_MS;
    while (fixture_samples() == before && k_uptime_get() < deadline) {
        k_msleep(2);
    }
    zassert_true(fixture_samples() > before);
}

ZTEST(inky, test_polled_motor_latch)
{
    if (!IS_ENABLED(CONFIG_POCKETPET_MOTION_POLL)) {
        ztest_test_skip();
        return;
    }
    zassert_ok(boot_tag());
    tag_callbacks()->connected(link, 0);
    bag_attr = attribute(&care_service, 11);
    bag_subscribed = true;
    uint8_t arm[BAG_COMMAND_BYTES] = {1, 1, 1, 0, 0, 0};
    zassert_equal(bag_attr->write(link, bag_attr, arm, sizeof(arm), 0, 0), sizeof(arm));
    k_msleep(1100);
    wait_for_poll();
    zassert_equal(find(1), 1);
    k_msleep(20);
    zassert_true(fixture_playing());
    fixture_motion_event(); /* Latched during Find, no physical pickup. */
    wait_for_poll();
    zassert_false(fixture_playing());
    uint8_t care[CARE_BYTES];
    const struct bt_gatt_attr *snapshot = attribute(&care_service, 10);
    zassert_equal(snapshot->read(link, snapshot, care, sizeof(care), 0), sizeof(care));
    zassert_not_equal(care[8], CARE_EXPLORING);
    fixture_motion_event();
    wait_for_poll();
    uint8_t status[BAG_STATUS_BYTES];
    zassert_equal(bag_attr->read(link, bag_attr, status, sizeof(status), 0), sizeof(status));
    zassert_equal(status[1], BAG_WATCHING, "one real bump cannot confirm movement");
    fixture_motion_event();
    wait_for_poll();
    zassert_equal(bag_attr->read(link, bag_attr, status, sizeof(status), 0), sizeof(status));
    zassert_equal(status[1], BAG_MOVED, "ordinary motion must resume after Find");

    arm[2] = 2;
    zassert_equal(bag_attr->write(link, bag_attr, arm, sizeof(arm), 0, 0), sizeof(arm));
    k_msleep(1100);
    fixture_reject_motor_stop(true);
    zassert_equal(find(1), 1);
    k_msleep(CONFIG_POCKETPET_FIND_INDICATION_MS + 100);
    for (int i = 0; i < 2; ++i) {
        zassert_true(fixture_playing());
        fixture_motion_event();
        wait_for_poll();
    }
    zassert_equal(bag_attr->read(link, bag_attr, status, sizeof(status), 0), sizeof(status));
    zassert_equal(status[1], BAG_WATCHING, "failed stop must keep vibration masked");
    fixture_reject_motor_stop(false);
    k_msleep(1100);
    zassert_false(fixture_playing(), "stop must retry without a new Find");
    for (int i = 0; i < 2; ++i) {
        fixture_motion_event();
        wait_for_poll();
    }
    zassert_equal(bag_attr->read(link, bag_attr, status, sizeof(status), 0), sizeof(status));
    zassert_equal(status[1], BAG_MOVED, "motion must recover after a confirmed stop");

    arm[2] = 3;
    zassert_equal(bag_attr->write(link, bag_attr, arm, sizeof(arm), 0, 0), sizeof(arm));
    k_msleep(1100);
    fixture_reject_motion_status(true);
    zassert_equal(find(1), 1);
    k_msleep(20);
    fixture_motion_event();
    /* The drain worker is now waiting for its five-second retry. */
    k_msleep(CONFIG_POCKETPET_FIND_INDICATION_MS + 6700);
    zassert_false(fixture_playing());
    fixture_reject_motion_status(false);
    wait_for_poll();
    fixture_motion_event();
    wait_for_poll();
    zassert_equal(bag_attr->read(link, bag_attr, status, sizeof(status), 0), sizeof(status));
    zassert_equal(status[1], BAG_WATCHING, "the recovered poll drains the old motor latch");
    fixture_motion_event();
    wait_for_poll();
    zassert_equal(bag_attr->read(link, bag_attr, status, sizeof(status), 0), sizeof(status));
    zassert_equal(status[1], BAG_MOVED, "two fresh bumps count before the next drain retry");
}

ZTEST(inky, test_tag_inputs_and_pixels)
{
    if (IS_ENABLED(CONFIG_POCKETPET_MOTION_POLL)) {
        ztest_test_skip();
        return;
    }
    zassert_ok(boot_tag());
    expect_clip(INKY_CONTENT);
    zassert_equal(screen[21 * 18 + 2] & BIT(2), 0);
    zassert_equal(screen[126 * 18 + 2] & BIT(2), 0);
    unsigned before = attempts;
    k_msleep(150);
    zassert_equal(attempts, before);
    zassert_true(fast_started > 0, "A transient controller error left the tag undiscoverable");
    zassert_equal(link_marker(), MARKER_STATE_ADV_FAST);
    buttons_and_food();
    if (!IS_ENABLED(CONFIG_POCKETPET_ADV_FIXED_RATE)) {
        zassert_true(slow_started - fast_started >= CONFIG_POCKETPET_ADV_FAST_DURATION_MS,
                     "The slow advertiser must recover after a full fast window");
        zassert_equal(link_marker(), MARKER_STATE_ADV_SLOW);
    }
    movement();
    links_and_power();

    /* Fast digestion in this profile drives the real care deadline to hunger. */
    const struct bt_gatt_attr *snapshot = attribute(&care_service, 10);
    uint8_t bytes[CARE_BYTES];
    zassert_not_null(snapshot);
    zassert_equal(snapshot->read(NULL, snapshot, bytes, sizeof(bytes), 0), sizeof(bytes));
    zassert_true(bytes[2] > CONFIG_POCKETPET_HUNGRY_AT);
    k_msleep((bytes[2] - CONFIG_POCKETPET_HUNGRY_AT - 1U) * CONFIG_POCKETPET_DIGESTION_S * 1000U);
    expect_clip(INKY_HUNGRY);
    zassert_equal(seen, BIT(INKY_CLIP_COUNT) - 1);

    /* Exhaust digestion first so no HUD change can rescue a failed draw. */
    k_msleep((CONFIG_POCKETPET_HUNGRY_AT + 1U) * CONFIG_POCKETPET_DIGESTION_S * 1000U);
    fail_writes = 1;
    input(&button, true);
    expect_pose(INKY_ATTENTIVE, 0, 100);
    fail_writes = 12;
    before = attempts;
    input(&warning, true);
    k_msleep(800);
    zassert_equal(attempts, before + 4, "bounded panel retries");
    fail_writes = 0;
    expect_pose(INKY_LOW_POWER, UINT32_MAX, 32000);
    before = attempts;
    k_msleep(200);
    zassert_equal(attempts, before, "a recovered holding frame stays quiet");
    input(&warning, false);
    expect_pose(INKY_ATTENTIVE, 0, 100);
    watch_bag();
    connection_during_retry();
    /* Routine ticks accumulated while unsubscribed. The first submission
     * fails once. A healthy link must retry before another routine tick. */
    routine_attr = attribute(&pet_service, 2);
    const struct bt_gatt_attr *ccc = routine_attr + 1;
    struct bt_gatt_ccc_managed_user_data *subscription = ccc->user_data;
    subscription->cfg_changed(ccc, BT_GATT_CCC_NOTIFY);
    zassert_ok(k_sem_take(&state_submitted, K_MSEC(200)));
    zassert_equal(routine_attempts, 2);
    printk("PASS: all 16 Inky clips, real workqueue deadlines, retained pixels and I/O recovery\n");
}
ZTEST_SUITE(inky, NULL, NULL, NULL, NULL, NULL);
