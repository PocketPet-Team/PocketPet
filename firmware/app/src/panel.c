#include <string.h>
#include <zephyr/device.h>
#include <zephyr/drivers/display.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>

#include "markers.h"
#include "memory_lcd.h"
#include "panel_guard.h"
#include "panel.h"
#include "pet_care.h"

/* The physical overlay supplies the panel and its VCOM source. The test
 * overlays build the identical path with an emulated controller. */
#define PANEL DT_ALIAS(pocketpet_panel)
#define WIDTH DT_PROP(PANEL, width)
#define HEIGHT DT_PROP(PANEL, height)
BUILD_ASSERT(WIDTH >= 16 && WIDTH % 8 == 0 && HEIGHT >= 8);
#if DT_NODE_HAS_COMPAT(PANEL, sharp_ls0xx)
BUILD_ASSERT(DT_PROP(PANEL, serial_vcom_inversion) || DT_NODE_HAS_PROP(PANEL, extcomin_gpios),
             "Configure continuous VCOM inversion on the panel");
#endif

/* The application's own serial link, or any Zephyr display driver. */
#define SERIAL_LINK DT_NODE_HAS_COMPAT(PANEL, pocketpet_sharp_memory_lcd)
#define SUPPLY DT_COMPAT_GET_ANY_STATUS_OKAY(pocketpet_panel_supply)
#define SWITCHED DT_NODE_EXISTS(SUPPLY)
#if SWITCHED
/* Zephyr's LS0XX driver cannot stop its VCOM thread, so it would keep driving
 * the bus of an unpowered panel. */
BUILD_ASSERT(SERIAL_LINK, "A switched panel supply needs the pocketpet,sharp-memory-lcd link");
BUILD_ASSERT(DT_PROP(SUPPLY, min_off_ms) > 0, "Set the board's supply discharge interval");
#endif

#define REFRESH_MS (CONFIG_POCKETPET_PANEL_REFRESH_S * MSEC_PER_SEC)
#define REDRAW_RETRY_MS 30000

/* Guards everything below. Frames come from the tag event worker and from
 * boot. The supply and redraw work items run in between. */
static K_MUTEX_DEFINE(lock);
static uint8_t pixels[HEIGHT * (WIDTH / 8)];
static struct display_cache cache;
static struct display_frame frame;
/* have_frame: pixels holds a complete frame. deferred: its owner was told it
 * is displayed, but the panel does not show it, so the panel code owes it. */
static bool have_frame, deferred;
static bool started;
static int64_t written_at;
static void redraw(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(redraw_work, redraw);

#if SWITCHED && DT_NODE_HAS_STATUS(DT_ALIAS(pocketpet_battery_warning), okay)
static struct k_work_q supply_queue;
#define MAINTENANCE_QUEUE (&supply_queue)
#else
#define MAINTENANCE_QUEUE (&k_sys_work_q)
#endif

#if SERIAL_LINK
static void recover_link(struct k_work *work);
static K_WORK_DEFINE(link_fault_work, recover_link);
static int64_t restart_at_ticks;
#if SWITCHED
static bool power_revoked(void);
#endif

static int link_start(void)
{
#if SWITCHED
    return memory_lcd_start(&link_fault_work, power_revoked);
#else
    return memory_lcd_start(&link_fault_work, NULL);
#endif
}

static int link_write(void)
{
    return memory_lcd_write(pixels);
}
#else
static int link_start(void)
{
    return device_is_ready(DEVICE_DT_GET(PANEL)) ? 0 : -ENODEV;
}

static int link_write(void)
{
    const struct display_buffer_descriptor desc = {
        .buf_size = sizeof(pixels), .width = WIDTH, .height = HEIGHT, .pitch = WIDTH,
    };
    return display_write(DEVICE_DT_GET(PANEL), 0, 0, &desc, pixels);
}
#endif

#if SWITCHED
static const struct gpio_dt_spec supply_enable = GPIO_DT_SPEC_GET(SUPPLY, enable_gpios);
static const struct gpio_dt_spec supply_show = GPIO_DT_SPEC_GET(SUPPLY, show_gpios);
static bool prepared;
static atomic_t warning_edges;
static atomic_t power_epoch;

#define WARNING DT_ALIAS(pocketpet_battery_warning)
#if DT_NODE_HAS_STATUS(WARNING, okay)
static const struct gpio_dt_spec warning = GPIO_DT_SPEC_GET(WARNING, gpios);
static struct gpio_callback warning_callback;
#endif

/* The supply stays off while the board reports a low battery. A failed read
 * counts as a warning. */
static bool held_dark(void)
{
#if DT_NODE_HAS_STATUS(WARNING, okay)
    return gpio_pin_get_dt(&warning) != 0;
#else
    return false;
#endif
}

static bool power_revoked(void)
{
    return atomic_get(&power_epoch) != atomic_get(&warning_edges) || held_dark();
}

bool panel_available_for_bench(void)
{
    return panel_guard_visible() && !power_revoked() && !memory_lcd_faulted();
}

/* Start the hold at the physical GPIO transition. The extra tick allows for
 * reading the tick counter just before it advances. */
static void hold_supply_off(void)
{
    restart_at_ticks = k_uptime_ticks() + k_ms_to_ticks_ceil64(DT_PROP(SUPPLY, min_off_ms)) + 1;
}

static void drop_supply(void)
{
    /* This also applies when the very first CLEAR times out with DISP low. */
    k_busy_wait(DT_PROP(SUPPLY, blank_us));
    (void)gpio_pin_set_dt(&supply_enable, 0);
    hold_supply_off();
}

/* Both outputs are on the MCU. Keep a serviced warning edge from landing
 * between the final epoch/level check and the GPIO write. */
static int raise_if_healthy(const struct gpio_dt_spec *pin)
{
    unsigned int key = irq_lock();
    int err = -ECANCELED;
    if (!power_revoked()) {
        err = pin == &supply_show ? panel_guard_show() : gpio_pin_set_dt(pin, 1);
    }
    irq_unlock(key);
    return err;
}

/*
 * Controlled stop, in the order the board guide gives: clear the pixel
 * memory, end the bus traffic, blank the panel, wait, then drop the supply.
 * A stop that fails on the bus still removes power.
 */
static void shut_down(void)
{
    if (!started) {
        return;
    }
    (void)memory_lcd_stop();
    panel_guard_end();
    drop_supply();
    started = false;
    deferred = have_frame;
}

#if DT_NODE_HAS_STATUS(WARNING, okay)
/* Motor I2C on the system workqueue must not delay a power cut or the
 * maintenance rewrite. The link thread still owns every SPI transaction. */
static Z_KERNEL_STACK_DEFINE_IN(supply_stack, 1024, Z_GENERIC_SECTION(.noinit.panel_supply));

static int start_supply_queue(void)
{
    k_work_queue_start(&supply_queue, supply_stack, K_KERNEL_STACK_SIZEOF(supply_stack),
                       K_PRIO_COOP(2), NULL);
    return 0;
}
SYS_INIT(start_supply_queue, APPLICATION, CONFIG_APPLICATION_INIT_PRIORITY);

static void supply_changed(struct k_work *work)
{
    ARG_UNUSED(work);
    k_mutex_lock(&lock, K_FOREVER);
    if (started && power_revoked()) {
        shut_down();
    }
    if (!held_dark() && deferred) {
        /* An owner that draws a fresh frame first makes this redraw a no-op. */
        (void)k_work_reschedule(&redraw_work, K_NO_WAIT);
    }
    k_mutex_unlock(&lock);
}
static K_WORK_DEFINE(supply_work, supply_changed);

static void warning_changed(const struct device *port, struct gpio_callback *cb, gpio_port_pins_t pins)
{
    ARG_UNUSED(port);
    ARG_UNUSED(cb);
    ARG_UNUSED(pins);
    atomic_inc(&warning_edges);
    k_work_submit_to_queue(&supply_queue, &supply_work);
}

static int watch_warning(void)
{
    if (!gpio_is_ready_dt(&warning)) {
        return -ENODEV;
    }
    int err = gpio_pin_configure_dt(&warning, GPIO_INPUT);
    gpio_init_callback(&warning_callback, warning_changed, BIT(warning.pin));
    err = err ? err : gpio_add_callback(warning.port, &warning_callback);
    return err ? err : gpio_pin_interrupt_configure_dt(&warning, GPIO_INT_EDGE_BOTH);
}
#else
static int watch_warning(void)
{
    return 0;
}
#endif

/* Drive both outputs low, where the board's pull-downs held them. */
static int prepare_supply(void)
{
    if (prepared) {
        return 0;
    }
    if (!gpio_is_ready_dt(&supply_enable) || !gpio_is_ready_dt(&supply_show)) {
        return -ENODEV;
    }
    int err = panel_guard_init();
    err = err ? err : gpio_pin_configure_dt(&supply_enable, GPIO_OUTPUT_INACTIVE);
    if (!err) {
        /* A warm reset can arrive with the carrier capacitors still charged. */
        hold_supply_off();
    }
    err = err ? err : watch_warning();
    prepared = !err;
    return err;
}
#endif

#if SERIAL_LINK
static void recover_link(struct k_work *work)
{
    ARG_UNUSED(work);
    k_mutex_lock(&lock, K_FOREVER);
    if (started && memory_lcd_faulted()) {
#if SWITCHED
        shut_down();
#else
        (void)memory_lcd_stop();
        started = false;
        deferred = have_frame;
#endif
        int64_t backoff = k_uptime_ticks() + k_ms_to_ticks_ceil64(REDRAW_RETRY_MS);
        restart_at_ticks = MAX(restart_at_ticks, backoff);
        (void)k_work_reschedule(&redraw_work, K_TIMEOUT_ABS_TICKS(restart_at_ticks));
    }
    k_mutex_unlock(&lock);
}
#endif

/*
 * Bring the panel to the point where it accepts a frame. A switched panel
 * gets its supply only while the battery warning is clear, then the settle
 * time, then the link, which clears the pixel memory while the panel is still
 * blanked. -ECANCELED defers the frame until power or the retry timer returns.
 */
static int bring_up(void)
{
    if (started) {
#if SWITCHED
        if (power_revoked()) {
            shut_down();
            return -ECANCELED;
        }
#endif
        return 0;
    }
#if SWITCHED
    int err = prepare_supply();
    if (err) {
        return err;
    }
#endif
#if SERIAL_LINK
    if (k_uptime_ticks() < restart_at_ticks) {
        (void)k_work_reschedule(&redraw_work, K_TIMEOUT_ABS_TICKS(restart_at_ticks));
        return -ECANCELED;
    }
#endif
#if SWITCHED
    atomic_set(&power_epoch, atomic_get(&warning_edges));
    err = raise_if_healthy(&supply_enable);
    if (err) {
        return err;
    }
    k_msleep(DT_PROP(SUPPLY, settle_ms));
    /* A warning during the settle time means the rail may not have come up. */
    err = power_revoked() ? -ECANCELED : link_start();
    if (err) {
        drop_supply();
        return err;
    }
#else
    int err = link_start();
    if (err) {
        return err;
    }
#endif
    started = true;
    return 0;
}

/* Send the composed frame. While the warning holds the panel dark the frame
 * only stays in pixels, and the redraw work sends it once the warning clears.
 * A frame that fails is reported and left to its owner to retry. */
static int put_frame(void)
{
    have_frame = true;
    deferred = false;
    int err = bring_up();
    if (err == -ECANCELED) {
        deferred = true;
        return 0;
    }
    if (err) {
        return err;
    }
    markers_set_pixel(true);
    err = link_write();
    markers_set_pixel(false);
#if SWITCHED
    if (!err && !panel_guard_visible()) {
        /* The first frame is in the pixel memory, so nothing stale shows. */
        err = raise_if_healthy(&supply_show);
    }
    if (err == -ECANCELED || power_revoked()) {
        shut_down();
        if (!held_dark()) {
            (void)k_work_reschedule(&redraw_work, K_TIMEOUT_ABS_TICKS(restart_at_ticks));
        }
        return 0; /* The warning worker restores the latest composed frame. */
    }
#endif
    if (err) {
        return err;
    }
    written_at = k_uptime_get();
    if (REFRESH_MS) {
        (void)k_work_reschedule_for_queue(MAINTENANCE_QUEUE, &redraw_work, K_MSEC(REFRESH_MS));
    }
    return 0;
}

/*
 * Rewrites the held frame without a new request: when the panel's refresh
 * period has passed since the last pixel write, and when a frame composed
 * while the panel was dark can finally be shown.
 */
static void redraw(struct k_work *work)
{
    ARG_UNUSED(work);
    k_mutex_lock(&lock, K_FOREVER);
    bool due = REFRESH_MS && k_uptime_get() - written_at >= REFRESH_MS;
    if (have_frame && (deferred || due) && put_frame() != 0) {
        /* No owner is waiting on this frame, so the retry is owed here. A
         * partial bus write can also corrupt the frame the cache describes. */
        deferred = true;
        cache.valid = false;
        (void)k_work_reschedule(&redraw_work, K_MSEC(REDRAW_RETRY_MS));
    }
    k_mutex_unlock(&lock);
}

static void fill_rect(unsigned x, unsigned y, unsigned w, unsigned h)
{
    for (unsigned row = y; row < y + h; ++row) {
        for (unsigned col = x; col < x + w; ++col) {
            pixels[row * (WIDTH / 8) + col / 8] &= ~(1U << (col % 8));
        }
    }
}

static void draw_face(uint8_t pose)
{
    unsigned eye_height = frame.alternate ? 1 : HEIGHT / 8;
    unsigned eye_x = WIDTH / 4;
    unsigned eye_y = HEIGHT / 3;
    switch (pose) {
    case CARE_ASLEEP:
    case CARE_PETTED:
        eye_height = 1;
        if (pose == CARE_PETTED) {
            fill_rect(WIDTH / 2, HEIGHT / 2, WIDTH / 8, 1);
        }
        break;
    case CARE_EATING:
        eye_y = HEIGHT / 2;
        fill_rect(WIDTH / 2 - WIDTH / 16, 5 * HEIGHT / 8, WIDTH / 8, HEIGHT / 8);
        break;
    case CARE_FULL:
        eye_x = WIDTH / 8;
        eye_height = 1;
        break;
    case CARE_EXPLORING:
        eye_x = 3 * WIDTH / 8;
        break;
    case CARE_PLAYING:
        fill_rect(WIDTH / 2, HEIGHT / 2, WIDTH / 4, HEIGHT / 8);
        eye_y = HEIGHT / 4;
        break;
    case CARE_ATTENTIVE:
        eye_height = HEIGHT / 4;
        break;
    case CARE_HUNGRY:
        fill_rect(WIDTH / 2 - WIDTH / 16, HEIGHT / 2, WIDTH / 8, HEIGHT / 8);
        break;
    default: break;
    }
    fill_rect(eye_x, eye_y, WIDTH / 8, eye_height);
    fill_rect(eye_x + 3 * WIDTH / 8, eye_y, WIDTH / 8, eye_height);
}

static int write_with_indicators(uint8_t mood, uint8_t food_marks)
{
    for (unsigned i = 0; i < food_marks; ++i) {
        fill_rect(WIDTH / 8 + i * (WIDTH / 8), HEIGHT / 8, WIDTH / 16, 1);
    }
    fill_rect(WIDTH / 8, 3 * HEIGHT / 4, (3 * WIDTH / 4) * mood / 100, HEIGHT / 8);
    return put_frame();
}

#ifdef CONFIG_POCKETPET_INKY
BUILD_ASSERT(WIDTH == INKY_PANEL_WIDTH && HEIGHT == INKY_PANEL_HEIGHT);
int panel_inky(uint8_t mood, uint8_t fullness, enum inky_clip clip, uint32_t elapsed_ms)
{
    k_mutex_lock(&lock, K_FOREVER);
    memset(pixels, 0xff, sizeof(pixels));
    int delay = inky_draw(pixels, clip, elapsed_ms);
    cache.valid = false;
    int err = write_with_indicators(mood, care_food_marks(fullness));
    k_mutex_unlock(&lock);
    return err ? err : delay;
}

/* Seven-segment digits need no font. Bit n of a pattern lights segment n. */
static void draw_digit(unsigned x, unsigned y, unsigned digit)
{
    enum { W = 16, H = 32, T = 4 };
    static const struct { uint8_t x, y, w, h; } segments[] = {
        {0, 0, W, T},                 /* top */
        {W - T, 0, T, H / 2},         /* upper right */
        {W - T, H / 2, T, H / 2},     /* lower right */
        {0, H - T, W, T},             /* bottom */
        {0, H / 2, T, H / 2},         /* lower left */
        {0, 0, T, H / 2},             /* upper left */
        {0, (H - T) / 2, W, T},       /* middle */
    };
    static const uint8_t patterns[10] = {
        0x3f, 0x06, 0x5b, 0x4f, 0x66, 0x6d, 0x7d, 0x07, 0x7f, 0x6f,
    };
    for (size_t i = 0; i < ARRAY_SIZE(segments); ++i) {
        if (patterns[digit] & BIT(i)) {
            fill_rect(x + segments[i].x, y + segments[i].y, segments[i].w, segments[i].h);
        }
    }
}

int panel_passkey(uint32_t code)
{
    /* Two groups of three, padded with zeroes and centered. */
    static const uint8_t column[6] = {10, 30, 50, 78, 98, 118};
    k_mutex_lock(&lock, K_FOREVER);
    memset(pixels, 0xff, sizeof(pixels));
    for (size_t i = ARRAY_SIZE(column); i-- > 0; code /= 10U) {
        draw_digit(column[i], HEIGHT / 2 - 16, code % 10U);
    }
    cache.valid = false;
    int err = put_frame();
    k_mutex_unlock(&lock);
    return err;
}
#endif

static int present(uint8_t mood, bool button, uint8_t pose, uint8_t food_marks)
{
    frame.mood = mood;
    frame.pose = pose;
    frame.food_marks = food_marks;
    if (button) {
        frame.alternate = !frame.alternate;
    }
    if (!display_needs_write(&cache, frame, IS_ENABLED(CONFIG_POCKETPET_DISPLAY_RETAIN))) {
        return 0;
    }

    memset(pixels, 0xff, sizeof(pixels));
    draw_face(pose);
    int err = write_with_indicators(mood, food_marks);
    if (!err) {
        display_commit(&cache, frame);
    } else {
        /* A partial bus write can also corrupt the previously cached frame. */
        cache.valid = false;
    }
    return err;
}

int panel_present(uint8_t mood, bool button)
{
    k_mutex_lock(&lock, K_FOREVER);
    int err = present(mood, button, 0, 0);
    if (err && have_frame) {
        deferred = true;
        (void)k_work_reschedule(&redraw_work, K_MSEC(REDRAW_RETRY_MS));
    }
    k_mutex_unlock(&lock);
    return err;
}

int panel_companion(uint8_t mood, uint8_t fullness, uint8_t phase)
{
    k_mutex_lock(&lock, K_FOREVER);
    frame.alternate = false;
    int err = present(mood, false, phase, care_food_marks(fullness));
    k_mutex_unlock(&lock);
    return err;
}
