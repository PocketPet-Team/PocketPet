/* Run the production tag and its workqueue. Only the controller-facing BLE
 * edges are injected. GPIO, I2C, NVS, gesture timing and LCD writes run in Zephyr. */
#include <string.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/drivers/display.h>
#include <zephyr/drivers/emul.h>
#include <zephyr/drivers/gpio/gpio_emul.h>
#include <zephyr/drivers/spi_emul.h>
#include <zephyr/ztest.h>

#include "inky.h"
#include "panel.h"
#include "marker.h"
#include "bag_watch.h"
#include "pairing.h"
#include "pet_care.h"
#include "pet_service.h"

BUILD_ASSERT(IS_ENABLED(CONFIG_POCKETPET_INKY));
extern int boot_tag(void);
extern void fixture_tilt(int16_t x);
extern void fixture_motion_event(void);
extern unsigned fixture_samples(void);
extern bool fixture_playing(void);
extern unsigned fixture_go_commands(void);
extern uint8_t fixture_motor_clamp(void);
extern void fixture_reject_motor_stop(bool reject);
extern void fixture_reject_motor(bool reject);
extern void fixture_reject_motion_status(bool reject);
extern const struct bt_gatt_service_static care_service, pet_service;
static const struct gpio_dt_spec button = GPIO_DT_SPEC_GET(DT_ALIAS(sw0), gpios);
static const struct gpio_dt_spec wake = GPIO_DT_SPEC_GET(DT_ALIAS(pocketpet_wake), gpios);
static const struct gpio_dt_spec warning = GPIO_DT_SPEC_GET(DT_ALIAS(pocketpet_battery_warning), gpios);
/* gated.overlay adds the compact board's panel supply and haptic gate. */
#define SUPPLY DT_COMPAT_GET_ANY_STATUS_OKAY(pocketpet_panel_supply)
#define GATE DT_COMPAT_GET_ANY_STATUS_OKAY(pocketpet_haptic_gate)
#define GATED (DT_NODE_EXISTS(SUPPLY) && DT_NODE_EXISTS(GATE))
#if GATED
#include <zephyr/settings/settings.h>
#include "motor_checkpoint.h"
extern void fixture_finish_rom(void);
extern bool fixture_all_go_recorded(void);
static const struct gpio_dt_spec supply_enable = GPIO_DT_SPEC_GET(SUPPLY, enable_gpios);
static const struct gpio_dt_spec supply_show = GPIO_DT_SPEC_GET(SUPPLY, show_gpios);
static const struct gpio_dt_spec gate_enable = GPIO_DT_SPEC_GET(GATE, enable_gpios);
static const struct gpio_dt_spec gate_arm = GPIO_DT_SPEC_GET(GATE, arm_gpios);
static const struct gpio_dt_spec haptic_marker =
    GPIO_DT_SPEC_GET_BY_IDX(DT_NODELABEL(bench_markers), gpios, 3);
BUILD_ASSERT(MARKER_STATE_CHANNELS + MARKER_EVENT_HAPTIC == 3);
#endif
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

static const struct bt_conn_auth_cb *auth;
static struct bt_conn_auth_info_cb *auth_info;
static unsigned unpaired, dropped;
int __wrap_bt_conn_auth_cb_register(const struct bt_conn_auth_cb *cb) { auth = cb; return 0; }
int __wrap_bt_conn_auth_info_cb_register(struct bt_conn_auth_info_cb *cb) { auth_info = cb; return 0; }
int __wrap_bt_unpair(uint8_t id, const bt_addr_le_t *addr)
{
    zassert_true(id == BT_ID_DEFAULT && bt_addr_le_eq(addr, BT_ADDR_LE_ANY));
    ++unpaired;
    return 0;
}
int __wrap_bt_conn_disconnect(struct bt_conn *conn, uint8_t reason)
{
    zassert_equal(conn, link);
    ++dropped;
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
#if GATED
extern unsigned fixture_stale_rearms(void);
static unsigned fail_com, marker_rises;
static bool warn_in_first_frame, warn_in_visible_frame, expect_warning_clear;
static enum { COM_NORMAL, COM_DELAY_START, COM_ACCEPT_THEN_FAIL, COM_EXPECT_RETRY,
              COM_FAIL_BOTH, COM_REJECT_RETRY, COM_TIMEOUT } com_fault;
static uint32_t blanked_after_us;
/*
 * Model of the Memory LCD on the emulated SPI bus. It decodes what the
 * application's serial link sends into the same screen the other replays
 * record, and checks the link against the panel's rules as it goes:
 * - nothing reaches an unpowered panel
 * - the COM polarity changes only in a command of its own
 * - the first frame after a start arrives while the panel is still blanked
 * A transfer takes as long here as it does on the wire, so a link that
 * holds the bus too long shows up as a late polarity change.
 */
#define LCD_ROW_BYTES (INKY_PANEL_WIDTH / 8)
#define LCD_MODE_WRITE BIT(0)
#define LCD_MODE_COM BIT(1)
#define LCD_MODE_CLEAR BIT(2)
static struct {
    bool running, polarity, in_frame, first_frame, blanked;
    unsigned transfers, clears, changes, changes_in_frames, power_ups, power_downs;
    uint32_t changed_at, shortest, longest, blanked_at, supply_off_at;
} lcd = {.shortest = UINT32_MAX};

static int lcd_transfer(const struct emul *target, const struct spi_config *config,
                        const struct spi_buf_set *tx, const struct spi_buf_set *rx)
{
    ARG_UNUSED(target);
    ARG_UNUSED(rx);
    zassert_true(tx && tx->count == 1 && tx->buffers[0].len >= 2);
    const uint8_t *bytes = tx->buffers[0].buf;
    const size_t length = tx->buffers[0].len;
    const uint8_t mode = bytes[0];
    zassert_true((config->operation & SPI_TRANSFER_LSB) && (config->operation & SPI_CS_ACTIVE_HIGH));
    zassert_true(config->cs.cs_is_gpio && config->cs.delay == 6);
    zassert_equal(gpio_emul_output_get_dt(&supply_enable), 1, "bus traffic to an unpowered panel");
    ++lcd.transfers;
    if (expect_warning_clear) {
        zassert_true(mode & LCD_MODE_CLEAR, "a warning must end the frame at the current chunk");
        expect_warning_clear = false;
    }
    if ((warn_in_first_frame || warn_in_visible_frame) && (mode & LCD_MODE_WRITE)) {
        zassert_equal(lcd.first_frame, warn_in_first_frame);
        zassert_equal(gpio_emul_output_get_dt(&supply_show), warn_in_visible_frame);
        warn_in_first_frame = false;
        warn_in_visible_frame = false;
        expect_warning_clear = true;
        zassert_ok(gpio_emul_input_set_dt(&warning, 0));
    }
    const bool com_command = !(mode & (LCD_MODE_WRITE | LCD_MODE_CLEAR));
    if (fail_com && com_command) {
        --fail_com;
        return -EIO;
    }
    if (com_command && com_fault == COM_TIMEOUT) {
        com_fault = COM_NORMAL;
        k_msleep(20);
        zassert_equal(gpio_emul_output_get_dt(&supply_show), 0, "SPI is still blocked; DISP must be low");
        k_msleep(180);
        return -ETIMEDOUT;
    }

    const bool delayed = com_command && com_fault == COM_DELAY_START;
    if (delayed) {
        k_busy_wait(980); /* Before any bit reaches the panel. */
        com_fault = COM_NORMAL;
    }
    const uint32_t now = k_cycle_get_32();
    const bool polarity = mode & LCD_MODE_COM;
    if (com_command && com_fault == COM_REJECT_RETRY) {
        zassert_equal(polarity, lcd.polarity);
        com_fault = COM_NORMAL;
        return -EIO;
    }
    if (com_command && com_fault == COM_EXPECT_RETRY) {
        zassert_equal(polarity, lcd.polarity, "retry must repeat the delivered M1");
        com_fault = COM_TIMEOUT; /* Block the following inversion. */
    }
    if (mode & LCD_MODE_CLEAR) {
        /* The link clears the pixel memory once to start and once to stop. */
        zassert_equal(length, 2);
        if (lcd.running && polarity != lcd.polarity) {
            zassert_equal(gpio_emul_output_get_dt(&supply_show), 0,
                          "recovery CLEAR reversed a possibly delivered M1 while shown");
        }
        memset(screen, 0xff, sizeof(screen));
        ++lcd.clears;
        lcd.running = !lcd.running;
        lcd.in_frame = false;
        if (lcd.running) {
            zassert_equal(gpio_emul_output_get_dt(&supply_show), 0, "started while shown");
            lcd.first_frame = true;
            lcd.polarity = polarity;
            lcd.changed_at = now;
        }
    } else {
        zassert_true(lcd.running, "traffic outside a started link");
        if (polarity != lcd.polarity) {
            zassert_true(length == 2 && !(mode & LCD_MODE_WRITE), "polarity changed in a pixel transfer");
            lcd.shortest = MIN(lcd.shortest, now - lcd.changed_at);
            lcd.longest = MAX(lcd.longest, now - lcd.changed_at);
            lcd.changes += 1;
            lcd.changes_in_frames += lcd.in_frame;
            lcd.polarity = polarity;
            lcd.changed_at = now;
        }
    }
    if (com_command && (com_fault == COM_ACCEPT_THEN_FAIL || com_fault == COM_FAIL_BOTH)) {
        com_fault = com_fault == COM_FAIL_BOTH ? COM_REJECT_RETRY : COM_EXPECT_RETRY;
        k_busy_wait(800); /* M1 has changed, but the caller sees a bus error. */
        return -EIO;
    }
    if (mode & LCD_MODE_WRITE) {
        zassert_equal((length - 2) % (LCD_ROW_BYTES + 2), 0);
        const uint8_t *row = &bytes[1];
        if (row[0] == 1) {
            /* The top row opens a frame, which is one attempt as for the
             * recording display. A failed frame leaves garbage behind. */
            ++attempts;
            if (lcd.first_frame) {
                zassert_equal(gpio_emul_output_get_dt(&supply_show), 0, "shown before the first frame");
            }
            if (fail_writes) {
                --fail_writes;
                memset(screen, 0, sizeof(screen));
                return -EIO;
            }
            lcd.in_frame = true;
        }
        for (; row < &bytes[length - 1]; row += LCD_ROW_BYTES + 2) {
            zassert_true(row[0] >= 1 && row[0] <= INKY_PANEL_HEIGHT);
            memcpy(&screen[(row[0] - 1) * LCD_ROW_BYTES], &row[1], LCD_ROW_BYTES);
            if (row[0] == INKY_PANEL_HEIGHT) {
                lcd.in_frame = false;
                lcd.first_frame = false;
            }
        }
    }
    uint32_t wire_us = 2U * config->cs.delay + (uint64_t)length * 8U * USEC_PER_SEC / config->frequency;
    if (delayed) {
        k_busy_wait(wire_us); /* Preserve the sub-tick completion time for this boundary case. */
    } else {
        k_sleep(K_USEC(wire_us));
    }
    return 0;
}
static const struct spi_emul_api lcd_api = {.io = lcd_transfer};
static int lcd_init(const struct emul *target, const struct device *parent)
{
    ARG_UNUSED(target);
    ARG_UNUSED(parent);
    return 0;
}
/* The link is a bus client and does not supply its own Zephyr device. */
DEVICE_DT_DEFINE(DT_ALIAS(pocketpet_panel), NULL, NULL, NULL, NULL, POST_KERNEL, 80, NULL);
EMUL_DT_DEFINE(DT_ALIAS(pocketpet_panel), lcd_init, NULL, NULL, &lcd_api, NULL);

/* The supply pins, checked on every edge against the board's start and stop order. */
static void supply_edge(const struct device *port, struct gpio_callback *cb, gpio_port_pins_t pins)
{
    static int enabled, shown;
    ARG_UNUSED(port);
    ARG_UNUSED(cb);
    const int enable = gpio_emul_output_get_dt(&supply_enable);
    const int show = gpio_emul_output_get_dt(&supply_show);
    if (!shown && show) {
        zassert_equal(gpio_pin_get_dt(&warning), 0, "SHOW rose during a battery warning");
    }
    if ((pins & BIT(haptic_marker.pin)) && gpio_emul_output_get_dt(&haptic_marker) > 0) {
        ++marker_rises;
    }
    if (shown && !show) {
        lcd.blanked = true;
        lcd.blanked_at = k_cycle_get_32();
        blanked_after_us = k_cyc_to_us_ceil32(lcd.blanked_at - lcd.changed_at);
    }
    if (!enabled && enable) {
        if (lcd.power_downs) {
            uint32_t off_us = k_cyc_to_us_floor32(k_cycle_get_32() - lcd.supply_off_at);
            zassert_true(off_us >= DT_PROP(SUPPLY, min_off_ms) * USEC_PER_MSEC,
                         "supply was low for only %u us", off_us);
        }
        zassert_equal(gpio_pin_get_dt(&warning), 0, "panel supply enabled during a battery warning");
        zassert_equal(show, 0, "panel supply enabled while shown");
        ++lcd.power_ups;
    }
    if (enabled && !enable) {
        lcd.supply_off_at = k_cycle_get_32();
        zassert_false(lcd.running, "panel supply dropped under a running link");
        zassert_equal(show, 0, "panel supply dropped while shown");
        zassert_true(!lcd.blanked || k_cyc_to_us_floor32(k_cycle_get_32() - lcd.blanked_at) >= 30,
                     "panel supply dropped within 30 us of blanking");
        lcd.blanked = false;
        ++lcd.power_downs;
    }
    enabled = enable;
    shown = show;
}
static struct gpio_callback supply_wiring;

static void expect_dark(const char *when)
{
    zassert_equal(gpio_emul_output_get_dt(&supply_enable), 0, "panel supply on %s", when);
    zassert_equal(gpio_emul_output_get_dt(&supply_show), 0, "panel shown %s", when);
    zassert_false(lcd.running, "panel link running %s", when);
}

/* The panel's reference condition allows 57 to 66 polarity changes a second. */
static void check_com_cadence(void)
{
    const uint32_t shortest_us = k_cyc_to_us_floor32(lcd.shortest);
    const uint32_t longest_us = k_cyc_to_us_ceil32(lcd.longest);
    zassert_true(lcd.running && lcd.changes > 1000);
    zassert_true(shortest_us >= DIV_ROUND_UP(USEC_PER_SEC, 66), "polarity changed after only %d us", (int)shortest_us);
    zassert_true(longest_us <= USEC_PER_SEC / 57, "polarity held for %d us", (int)longest_us);
    zassert_true(k_cyc_to_us_ceil32(k_cycle_get_32() - lcd.changed_at) <= USEC_PER_SEC / 57,
                 "COM inversion stopped");
    zassert_true(lcd.changes_in_frames > 0, "no frame was long enough to straddle a polarity change");
    printk("PASS: %u COM polarity changes %d to %d us apart, %u of them inside a frame\n",
           lcd.changes, (int)shortest_us, (int)longest_us, lcd.changes_in_frames);
}
#else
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
#endif

/* Extra time a pose needs on the serial link, where a frame takes about 40 ms
 * and may wait for the frame before it. The recording display is instant. */
#define FRAME_MS (GATED ? 100 : 0)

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
#if GATED
    /* The sprite is on the panel before the rows below it. Let the tag finish
     * the frame, so the next step meets it as idle as after an instant write. */
    while (lcd.in_frame) {
        k_msleep(1);
    }
    /* The model ends the frame when its last transfer starts. */
    k_msleep(5);
#endif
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
    ssize_t written = attr->write(link, attr, bytes, sizeof(bytes), 0, 0);
    zassert_equal(written, sizeof(bytes), "meal %u refused (%d)", sequence, (int)written);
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

    /* The third phone meal finds a full pet only if no point of fullness is
     * digested after the second. Start the meals right after a digestion
     * tick, so all three fall well inside one period. */
    const struct bt_gatt_attr *snapshot = attribute(&care_service, 10);
    uint8_t care[CARE_BYTES], fullness;
    zassert_not_null(snapshot);
    zassert_equal(snapshot->read(NULL, snapshot, care, sizeof(care), 0), sizeof(care));
    fullness = care[2];
    for (int waited = 0; care[2] == fullness && waited < 2 * CONFIG_POCKETPET_DIGESTION_S * 1000; ++waited) {
        k_msleep(1);
        zassert_equal(snapshot->read(NULL, snapshot, care, sizeof(care), 0), sizeof(care));
    }
    zassert_not_equal(care[2], fullness, "no digestion tick to align the meals with");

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

#if GATED
/* A failed startup has no proxy onset. Two accepted Finds can reuse the
 * driver when a stopped GO is verified before the second ARM. */
static void gated_find(void)
{
    unsigned edges = marker_rises;
    unsigned commands = fixture_go_commands();
    zassert_equal(find(1), 1);
    k_msleep(100);
    zassert_false(fixture_playing(), "the refused driver cannot play");
    zassert_equal(fixture_go_commands(), commands);
    zassert_equal(marker_rises, edges, "a failed start produced a proxy onset");
    zassert_equal(gpio_emul_output_get_dt(&gate_enable), 0, "a failed start leaves the gate open");
    zassert_equal(gpio_emul_output_get_dt(&haptic_marker), 0, "a failed start leaves its marker up");

    fixture_reject_motor(false);
    zassert_equal(find(1), 1);
    k_msleep(300);
    zassert_true(fixture_playing(), "the next Find must retry the driver's start-up");
    zassert_equal(gpio_emul_output_get_dt(&gate_enable), 1);
    zassert_equal(gpio_emul_output_get_dt(&gate_arm), 0, "the arm line is a pulse");
    zassert_equal(gpio_emul_output_get_dt(&haptic_marker), 1);
    zassert_equal(marker_rises, edges + 1);
    zassert_equal(fixture_motor_clamp(), 138, "3 V open-loop clamp per TI equation 6");
    zassert_equal(find(1), 1, "a second Find can replace a running effect");
    k_msleep(CONFIG_POCKETPET_FIND_INDICATION_MS + 100);
    zassert_false(fixture_playing());

    zassert_equal(find(1), 1);
    k_msleep(60);
    zassert_true(fixture_playing());
    fixture_finish_rom();
    k_msleep(60);
    zassert_equal(gpio_emul_output_get_dt(&gate_enable), 0);
    zassert_equal(gpio_emul_output_get_dt(&haptic_marker), 0);
    input(&warning, true);
    k_msleep(30);
    input(&warning, false);
    k_msleep(200);
    zassert_equal(find(1), 1, "completed ROM effect must survive a later warning");
    k_msleep(CONFIG_POCKETPET_FIND_INDICATION_MS + 100);
    zassert_true(fixture_all_go_recorded(), "U5 accepted GO before the pending record was durable");
}

static void cut_running_find(void)
{
    zassert_equal(find(1), 1);
    k_msleep(200);
    zassert_true(fixture_playing());
    zassert_ok(gpio_emul_input_set_dt(&warning, 0));
    zassert_equal(gpio_emul_output_get_dt(&gate_enable), 0, "a veto must close the gate at once");
    zassert_false(fixture_playing());
    /* The marker follows from the work queue, behind at most one frame. */
    k_msleep(100);
    zassert_equal(gpio_emul_output_get_dt(&haptic_marker), 0, "a veto must end the haptic marker");
    expect_dark("during a battery warning");
    input(&warning, false);
    k_msleep(CONFIG_POCKETPET_FIND_INDICATION_MS);
    zassert_false(fixture_playing(), "a vetoed effect must not resume");
    zassert_equal(find(1), BT_GATT_ERR(0x80), "report the retained interlock separately from queue pressure");
    const struct bt_gatt_attr *health = attribute(&pet_service, 12);
    uint8_t status[2];
    zassert_not_null(health);
    zassert_equal(health->read(link, health, status, sizeof(status), 0), sizeof(status));
    zassert_mem_equal(status, ((uint8_t[]){1, 1}), sizeof(status));
    const struct bt_gatt_attr *care = attribute(&care_service, 7);
    uint8_t reading[CARE_BYTES];
    zassert_equal(care->read(link, care, reading, sizeof(reading), 0), sizeof(reading));
    zassert_equal(reading[13], CARE_POWER_NORMAL, "battery recovery is independent of the motor inhibit");
    zassert_equal(fixture_stale_rearms(), 0);
    printk("PASS: haptic gate start-up retry and veto\n");
}

static K_SEM_DEFINE(queue_held, 0, 1);
static K_SEM_DEFINE(queue_released, 0, 1);
static void hold_queue(struct k_work *work)
{
    ARG_UNUSED(work);
    k_sem_give(&queue_held);
    (void)k_sem_take(&queue_released, K_SECONDS(2));
}
static K_WORK_DEFINE(queue_holder, hold_queue);

/* A Find the tag accepted and then a battery warning: the Find is void, even
 * if the warning has cleared again before the tag gets to it. */
static void find_before_warning(void)
{
    const unsigned commands = fixture_go_commands();
    const unsigned power_ups = lcd.power_ups;
    k_work_submit(&queue_holder);
    zassert_ok(k_sem_take(&queue_held, K_MSEC(500)));
    zassert_equal(find(1), 1, "a healthy tag accepts the Find");
    input(&warning, true);
    input(&warning, false);
    k_sem_give(&queue_released);
    k_msleep(CONFIG_POCKETPET_FIND_INDICATION_MS);
    zassert_equal(lcd.power_ups, power_ups + 1, "a completed warning pulse must cycle the supply");
    zassert_equal(gpio_emul_output_get_dt(&supply_show), 1);
    zassert_equal(fixture_go_commands(), commands, "a Find from before the warning set GO");
    zassert_false(fixture_playing());
    zassert_equal(gpio_emul_output_get_dt(&gate_enable), 0);
    zassert_equal(gpio_emul_output_get_dt(&haptic_marker), 0, "a void Find raised the haptic marker");

    zassert_equal(find(1), 1);
    k_msleep(300);
    zassert_equal(fixture_go_commands(), commands + 1, "a fresh Find after the warning must play");
    zassert_true(fixture_playing());
    k_msleep(CONFIG_POCKETPET_FIND_INDICATION_MS);
    zassert_false(fixture_playing());
    printk("PASS: a battery warning voids the Finds accepted before it\n");
}
#endif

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

#if GATED
    gated_find();
    find_before_warning();
#endif
    zassert_true(find(0) < 0);
    zassert_equal(find(1), 1);
    expect_pose(INKY_FIND, 0, 80 + FRAME_MS);
    zassert_true(fixture_playing());
#if GATED
    zassert_equal(gpio_emul_output_get_dt(&gate_enable), 1, "playing behind a closed gate");
#endif
    expect_clip(INKY_FIND);
    input(&button, true);
    expect_pose(INKY_ATTENTIVE, 0, 60 + FRAME_MS);
    input(&button, false);
    k_msleep(100);
    input(&warning, true);
#if GATED
    /* The switched panel goes dark for the warning, so its low-power clip is
     * only composed. The stop clears the pixel memory first. */
    k_msleep(FRAME_MS);
    expect_dark("during a battery warning");
    for (size_t i = 0; i < sizeof(screen); ++i) {
        zassert_equal(screen[i], 0xff, "pixel memory not cleared before the supply dropped");
    }
#else
    expect_clip(INKY_LOW_POWER);
#endif
    zassert_true(find(1) < 0);
    before = attempts;
    k_msleep(180);
    zassert_equal(attempts, before);
    input(&warning, false);
    zassert_true(find(1) == 1);
    /* A switched panel first has to come back up and take the current pose. */
    expect_pose(INKY_FIND, 0, 60 + (GATED ? 250 : 0));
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
    zassert_true(bag_attr->perm & BT_GATT_PERM_READ_AUTHEN);
    zassert_true(bag_attr->perm & BT_GATT_PERM_WRITE_AUTHEN);
    zassert_false(bag_attr->perm & (BT_GATT_PERM_READ | BT_GATT_PERM_WRITE |
                                    BT_GATT_PERM_READ_ENCRYPT | BT_GATT_PERM_WRITE_ENCRYPT));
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

#if !GATED
/* Read a shown digit back from one pixel in the middle of each segment. */
static int shown_digit(unsigned column)
{
    static const uint8_t probe[7][2] = {{8, 1}, {14, 8}, {14, 24}, {8, 30}, {1, 24}, {1, 8}, {8, 15}};
    static const char *const digits[10] = {
        "abcdef", "bc", "abdeg", "abcdg", "bcfg", "acdfg", "acdefg", "abc", "abcdefg", "abcdfg",
    };
    unsigned lit = 0;
    for (size_t i = 0; i < ARRAY_SIZE(probe); ++i) {
        unsigned x = column + probe[i][0], y = INKY_PANEL_HEIGHT / 2 - 16 + probe[i][1];
        lit |= (screen[y * (INKY_PANEL_WIDTH / 8) + x / 8] & BIT(x % 8)) ? 0 : BIT(i);
    }
    for (int digit = 0; digit < 10; ++digit) {
        unsigned expected_lit = 0;
        for (const char *segment = digits[digit]; *segment; ++segment) {
            expected_lit |= BIT(*segment - 'a');
        }
        if (lit == expected_lit) {
            return digit;
        }
    }
    return -1;
}

static void expect_passkey(unsigned code)
{
    static const uint8_t column[6] = {10, 30, 50, 78, 98, 118};
    unsigned shown = 0;
    for (size_t i = 0; i < ARRAY_SIZE(column); ++i) {
        int digit = shown_digit(column[i]);
        zassert_true(digit >= 0, "digit %u is unreadable", (unsigned)i);
        shown = 10 * shown + digit;
    }
    zassert_equal(shown, code, "the panel shows %u", shown);
}

/* Pairing needs a recent press and a peer that can type the code. A peer that
 * stays unsecured loses the link, whatever else it does. */
static void pairing_and_strangers(void)
{
    const struct bt_conn_cb *cb = NULL;
    STRUCT_SECTION_FOREACH(bt_conn_cb, candidate) {
        if (candidate->security_changed && !candidate->recycled) {
            cb = candidate;
        }
    }
    zassert_true(cb && auth && auth_info);
    const struct bt_conn_pairing_feat keyboard = {.io_capability = 4}, none = {.io_capability = 3};
    const unsigned limit_ms = CONFIG_POCKETPET_UNSECURED_LINK_S * MSEC_PER_SEC;

    k_msleep(CONFIG_POCKETPET_PAIRING_WINDOW_S * MSEC_PER_SEC);
    unsigned before = dropped;
    cb->connected(link, 0);
    k_msleep(limit_ms - 500);
    zassert_equal(auth->pairing_accept(link, &keyboard), BT_SECURITY_ERR_PAIR_NOT_ALLOWED);
    cb->security_changed(link, BT_SECURITY_L2, BT_SECURITY_ERR_SUCCESS);
    zassert_equal(dropped, before);
    k_msleep(1000);
    zassert_equal(dropped, before + 1, "a stranger kept the only connection");
    cb->disconnected(link, 0);

    input(&button, true);
    input(&button, false);
    k_msleep(100);
    cb->connected(link, 0);
    zassert_equal(auth->pairing_accept(link, &none), BT_SECURITY_ERR_AUTH_REQUIREMENT);
    zassert_equal(auth->pairing_accept(link, &keyboard), BT_SECURITY_ERR_SUCCESS);
    k_msleep(1000);
    auth->passkey_display(link, 37);
    k_msleep(100);
    expect_passkey(37);
    /* The pet's own state changes must not paint over the code. */
    input(&button, true);
    input(&button, false);
    k_msleep(1200);
    expect_passkey(37);
    k_msleep(limit_ms);
    zassert_equal(dropped, before + 1, "typing the code ran out of time");
    auth->passkey_display(link, 918264);
    k_msleep(100);
    expect_passkey(918264);
    auth_info->pairing_complete(link, true);
    cb->security_changed(link, BT_SECURITY_L4, BT_SECURITY_ERR_SUCCESS);
    expect_pose(INKY_HUNGRY, UINT32_MAX, 200);
    zassert_equal(auth->pairing_accept(link, &keyboard), BT_SECURITY_ERR_PAIR_NOT_ALLOWED,
                  "one press pairs one phone");
    k_msleep(61 * MSEC_PER_SEC);
    zassert_equal(dropped, before + 1, "a paired phone lost its link");
    cb->disconnected(link, 0);
    printk("PASS: pairing needs a press and the shown code, strangers are dropped\n");
}
#endif

static int link_marker(void)
{
    static const struct gpio_dt_spec low = GPIO_DT_SPEC_GET_BY_IDX(DT_NODELABEL(bench_markers), gpios, 0);
    static const struct gpio_dt_spec high = GPIO_DT_SPEC_GET_BY_IDX(DT_NODELABEL(bench_markers), gpios, 1);
    return gpio_emul_output_get_dt(&low) | (gpio_emul_output_get_dt(&high) << 1);
}

/* Every state code the marker lines have shown since the last reset. */
static uint8_t shown_states;
static void state_edge(const struct device *port, struct gpio_callback *cb, gpio_port_pins_t pins)
{
    ARG_UNUSED(port);
    ARG_UNUSED(cb);
    ARG_UNUSED(pins);
    shown_states |= BIT(link_marker());
}

static void connection_during_retry(void)
{
    const struct bt_conn_cb *cb = tag_callbacks();
    static struct gpio_callback state_wiring;
    const struct gpio_dt_spec state[] = {
        GPIO_DT_SPEC_GET_BY_IDX(DT_NODELABEL(bench_markers), gpios, 0),
        GPIO_DT_SPEC_GET_BY_IDX(DT_NODELABEL(bench_markers), gpios, 1),
    };
    gpio_init_callback(&state_wiring, state_edge, BIT(state[0].pin) | BIT(state[1].pin));
    zassert_ok(gpio_add_callback(state[0].port, &state_wiring));
    zassert_equal(link_marker(), MARKER_STATE_CONNECTED);
    shown_states = 0;
    fail_fast_start = true;
    cb->disconnected(link, 0);
    k_msleep(10);
    zassert_equal(shown_states, BIT(MARKER_STATE_IDLE), "a lost link showed another state on its way to idle");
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
#if GATED
    /* This replay starts with a commissioned tag and a known stopped U5. */
    zassert_ok(settings_subsys_init());
    zassert_ok(motor_checkpoint_store(true));
    const struct gpio_dt_spec scs = SPI_CS_GPIOS_DT_SPEC_GET(DT_ALIAS(pocketpet_panel));
    zassert_ok(gpio_pin_configure_dt(&scs, GPIO_OUTPUT_INACTIVE));
    zassert_ok(gpio_pin_configure_dt(&button, GPIO_INPUT));
    zassert_ok(gpio_emul_input_set_dt(&button, 1));
    fixture_reject_motor(true);
    gpio_init_callback(&supply_wiring, supply_edge,
                       BIT(supply_enable.pin) | BIT(supply_show.pin) | BIT(haptic_marker.pin));
    zassert_ok(gpio_add_callback(supply_enable.port, &supply_wiring));
    /* Power-on with the cell already low: BAT_WARN_N is active before the tag
     * configures a single pin. The panel must stay off and the tag must still boot. */
    zassert_ok(gpio_pin_configure_dt(&warning, GPIO_INPUT));
    zassert_ok(gpio_emul_input_set_dt(&warning, 0));

    /* A press released before ten seconds keeps the pairing. */
    zassert_false(pairing_clear_requested());
    zassert_ok(gpio_emul_input_set_dt(&button, 0));
    pairing_watch_boot_button();
    k_msleep(9900);
    zassert_ok(gpio_emul_input_set_dt(&button, 1));
    k_msleep(50);
    zassert_ok(gpio_emul_input_set_dt(&button, 0));
    k_msleep(200);
    zassert_false(pairing_clear_requested(), "a second press extended the first");
    /* Boot with the button down for the full time, and with a checkpoint
     * this firmware cannot read. */
    const uint8_t unknown[CARE_CHECKPOINT_BYTES] = {0x7f};
    zassert_ok(settings_save_one("pocketpet/care", unknown, sizeof(unknown)));
    const int64_t power_up = k_uptime_get();
#endif
    zassert_ok(boot_tag());
#if GATED
    zassert_true(k_uptime_get() - power_up >= 10000);
    zassert_equal(unpaired, 1, "a ten-second hold at power-up must clear the pairing");
    zassert_ok(gpio_emul_input_set_dt(&button, 1));
    printk("PASS: a ten-second hold at power-up clears the pairing\n");
    zassert_equal(gpio_emul_output_get_dt(&gate_enable), 0, "the gate stays closed after boot");
    k_msleep(200);
    expect_dark("after a boot under a battery warning");
    zassert_true(lcd.transfers == 0 && lcd.power_ups == 0, "the panel was touched under a battery warning");
    input(&warning, false);
    k_msleep(200);
    zassert_equal(lcd.power_ups, 1);
    zassert_equal(gpio_emul_output_get_dt(&supply_show), 1, "the first frame must show the panel");
    printk("PASS: panel held dark through a boot under a battery warning\n");
#endif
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
    /* The switched panel is dark whenever the low-power clip would show. */
    zassert_equal(seen, (BIT(INKY_CLIP_COUNT) - 1) & ~(GATED ? BIT(INKY_LOW_POWER) : 0));

    /* Exhaust digestion first so no HUD change can rescue a failed draw. */
    k_msleep((CONFIG_POCKETPET_HUNGRY_AT + 1U) * CONFIG_POCKETPET_DIGESTION_S * 1000U);
    fail_writes = 1;
    input(&button, true);
    expect_pose(INKY_ATTENTIVE, 0, 100 + FRAME_MS);
#if GATED
    /* The warning stops the panel, so the failing writes belong to the
     * restart: the frame that follows the warning meets a broken bus. */
    input(&warning, true);
    k_msleep(FRAME_MS);
    expect_dark("during a battery warning");
    fail_writes = 12;
    before = attempts;
    input(&warning, false);
    k_msleep(800);
    zassert_equal(attempts, before + 4, "bounded panel retries");
    fail_writes = 0;
    expect_pose(INKY_ATTENTIVE, UINT32_MAX, 32000);
    before = attempts;
    k_msleep(200);
    zassert_equal(attempts, before, "a recovered holding frame stays quiet");
#else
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
#endif
    watch_bag();
#if !GATED
    /* The serial panel model runs at about real time, too slow for these waits. */
    input(&button, false);
    pairing_and_strangers();
#endif
    connection_during_retry();
    /* Routine ticks accumulated while unsubscribed. The first submission
     * fails once. A healthy link must retry before another routine tick. */
    routine_attr = attribute(&pet_service, 2);
    const struct bt_gatt_attr *ccc = routine_attr + 1;
    struct bt_gatt_ccc_managed_user_data *subscription = ccc->user_data;
    subscription->cfg_changed(ccc, BT_GATT_CCC_NOTIFY);
    zassert_ok(k_sem_take(&state_submitted, K_MSEC(200)));
    zassert_equal(routine_attempts, 2);
#if GATED
    zassert_equal(gpio_emul_output_get_dt(&gate_enable), 0, "the gate stays closed between effects");
    zassert_equal(gpio_emul_output_get_dt(&gate_arm), 0);
    zassert_equal(gpio_emul_output_get_dt(&supply_show), 1);
    fail_com = 1;
    k_msleep(100);
    zassert_equal(fail_com, 0);
    com_fault = COM_DELAY_START;
    k_msleep(80);
    zassert_equal(com_fault, COM_NORMAL);
    zassert_equal(gpio_emul_output_get_dt(&supply_show), 1);
    check_com_cadence();
    /* A flash-resident thread cannot execute through a full-page erase.
     * The fixture models the hardware clear independently of thread scheduling. */
    k_sched_lock();
    k_busy_wait(85000);
    zassert_equal(gpio_emul_output_get_dt(&supply_show), 0);
    k_sched_unlock();
    k_msleep(100);
    expect_dark("after a simulated flash stall");
    int flash_blank_us = (int)blanked_after_us;
    zassert_true(flash_blank_us > 0 && flash_blank_us <= USEC_PER_SEC / 57,
                 "late flash blank: %d us", flash_blank_us);
    k_msleep(30500);
    zassert_equal(gpio_emul_output_get_dt(&supply_show), 1);
    com_fault = COM_TIMEOUT;
    k_msleep(350);
    expect_dark("after a delayed SPI timeout");
    int spi_blank_us = (int)blanked_after_us;
    zassert_true(spi_blank_us > 0 && spi_blank_us <= USEC_PER_SEC / 57,
                 "late SPI blank: %d us", spi_blank_us);
    k_msleep(30500);
    zassert_equal(gpio_emul_output_get_dt(&supply_show), 1);
    printk("PASS: missed COM deadlines blank DISP after %d us (flash) and %d us (SPI)\n",
           flash_blank_us, spi_blank_us);
    com_fault = COM_ACCEPT_THEN_FAIL;
    k_msleep(350);
    zassert_equal(com_fault, COM_NORMAL, "the retry and blocked inversion must both execute");
    expect_dark("after a delivered M1, retry and blocked inversion");
    zassert_true(blanked_after_us > 0 && blanked_after_us <= USEC_PER_SEC / 57,
                 "duplicate M1 extended the phase to %u us", blanked_after_us);
    printk("PASS: duplicate M1 kept the original deadline (%u us to DISP low)\n", blanked_after_us);
    k_msleep(30500);
    zassert_equal(gpio_emul_output_get_dt(&supply_show), 1);
    com_fault = COM_FAIL_BOTH;
    k_msleep(150);
    zassert_equal(com_fault, COM_NORMAL);
    expect_dark("after repeated COM failures");
    /* Interrupt the first recovery frame while its work item owns the panel. */
    warn_in_first_frame = true;
    k_msleep(30500);
    zassert_false(warn_in_first_frame);
    expect_dark("after a warning in the first recovery frame");
    input(&warning, false);
    k_msleep(250);
    zassert_equal(gpio_emul_output_get_dt(&supply_show), 1);
    warn_in_visible_frame = true;
    zassert_ok(panel_present(61, true));
    zassert_false(warn_in_visible_frame || expect_warning_clear);
    expect_dark("after a warning during a visible frame");
    input(&warning, false);
    k_msleep(250);
    zassert_equal(gpio_emul_output_get_dt(&supply_show), 1);
    cut_running_find();
    zassert_true(lcd.power_downs >= 3 && lcd.power_ups == lcd.power_downs + 1 &&
                 lcd.clears == lcd.power_ups + lcd.power_downs,
                 "every stop clears the panel and every healthy restart redraws it");
    printk("PASS: panel supply before the first frame, gate closed between effects\n");
    printk("PASS: 15 Inky clips on the switched panel, real workqueue deadlines, retained pixels "
           "and I/O recovery\n");
#else
    printk("PASS: all 16 Inky clips, real workqueue deadlines, retained pixels and I/O recovery\n");
#endif
}
ZTEST_SUITE(inky, NULL, NULL, NULL, NULL, NULL);
