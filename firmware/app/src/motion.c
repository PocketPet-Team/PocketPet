#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/i2c.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#ifdef CONFIG_POCKETPET_MOTION_CAPTURE
#include <zephyr/shell/shell.h>
#endif

#include "bench_peripherals.h"
#include "bma400.h"

LOG_MODULE_REGISTER(pocketpet_motion, LOG_LEVEL_INF);

#define SENSOR DT_ALIAS(pocketpet_motion)
#define INPUT DT_ALIAS(pocketpet_wake)
/* A replay rig can wake the tag on its own input. The sensor's interrupt pin
 * then keeps the polarity of the net it is wired to. */
#if DT_NODE_EXISTS(DT_ALIAS(pocketpet_sensor_irq))
#define SENSOR_IRQ DT_ALIAS(pocketpet_sensor_irq)
#else
#define SENSOR_IRQ INPUT
#endif
static const struct i2c_dt_spec bus = I2C_DT_SPEC_GET(SENSOR);
static const struct gpio_dt_spec wake = GPIO_DT_SPEC_GET(INPUT, gpios);
static struct gpio_callback wake_callback;
static struct k_work work;
static struct k_timer poll_timer;
static motion_activity_handler activity_handler;

static int8_t read_reg(uint8_t reg, uint8_t *data, uint32_t len, void *context)
{
    ARG_UNUSED(context);
    return i2c_burst_read_dt(&bus, reg, data, len) == 0 ? 0 : -1;
}

static int8_t write_reg(uint8_t reg, const uint8_t *data, uint32_t len, void *context)
{
    ARG_UNUSED(context);
    return i2c_burst_write_dt(&bus, reg, data, len) == 0 ? 0 : -1;
}

static void delay_us(uint32_t us, void *context)
{
    ARG_UNUSED(context);
    k_usleep(us);
}

static struct bma400_dev sensor = {
    .intf = BMA400_I2C_INTF,
    .intf_ptr = (void *)&bus,
    .read = read_reg, .write = write_reg, .delay_us = delay_us, .read_write_len = 32,
};

#ifdef CONFIG_POCKETPET_MOTION_CAPTURE
static struct k_spinlock capture_lock;
/* Both items use the same workqueue, so access to the sensor stays serialized. */
static struct k_work capture_work;
static int64_t origin;
static int64_t capture_stop_ms;
static uint32_t capture_stops;
static uint32_t timestamps[CONFIG_POCKETPET_WAKE_CAPACITY];
static size_t count;
static bool overflow;
static bool recording;
static bool dumping;
static bool sample_failed;

/* Caller holds capture_lock. */
static void record_wake_locked(int64_t now)
{
    if (now < origin) {
        return;
    }
    if (count == ARRAY_SIZE(timestamps) || now - origin > UINT32_MAX) {
        overflow = true;
    } else {
        timestamps[count++] = (uint32_t)(now - origin);
    }
}

static int capture_begin(const struct shell *sh, size_t argc, char **argv)
{
    ARG_UNUSED(argc);
    ARG_UNUSED(argv);
    k_spinlock_key_t key = k_spin_lock(&capture_lock);
    if (recording || dumping) {
        k_spin_unlock(&capture_lock, key);
        return -EBUSY;
    }
    count = 0;
    overflow = false;
    sample_failed = false;
    const int64_t start_ms = k_uptime_get();
    origin = start_ms;
    recording = true;
    k_spin_unlock(&capture_lock, key);
    shell_print(sh, "Recording from uptime %lld ms", start_ms);
    return 0;
}

static int capture_end(const struct shell *sh, size_t argc, char **argv)
{
    ARG_UNUSED(argc);
    ARG_UNUSED(argv);
    k_spinlock_key_t key = k_spin_lock(&capture_lock);
    if (!recording) {
        k_spin_unlock(&capture_lock, key);
        return -EINVAL;
    }
    recording = false;
    dumping = true;
    /* Timestamps are quantized down to ms. Include the final timestamp bin. */
    capture_stop_ms = k_uptime_get();
    ++capture_stops;
    int64_t duration = capture_stop_ms - origin + 1;
    k_spin_unlock(&capture_lock, key);
    /* A background poll queued before wake_begin can read inside the capture. */
    struct k_work_sync sync;
    k_work_flush(&work, &sync);
    k_work_flush(&capture_work, &sync);
    shell_print(sh, "Duration %lld ms, overflow %u, sample error %u", duration,
                (unsigned)overflow, (unsigned)sample_failed);
    shell_print(sh, "time_ms");
    for (size_t i = 0; i < count; ++i) {
        shell_print(sh, "%u", timestamps[i]);
    }
    int result = overflow ? -ENOSPC : (sample_failed ? -EIO : 0);
    key = k_spin_lock(&capture_lock);
    dumping = false;
    k_spin_unlock(&capture_lock, key);
    return result;
}
SHELL_CMD_REGISTER(wake_begin, NULL, "Start a new RAM capture", capture_begin);
SHELL_CMD_REGISTER(wake_end, NULL, "Stop and dump the interrupt CSV", capture_end);
#endif

/* A failed INT_STAT read can leave the BMA400's latched IRQ asserted. No
 * further rising edge is possible then. Acknowledge the old event on the
 * same workqueue without counting the recovery as motion or a capture. */
static void clear_latch(struct k_work *item);
static K_WORK_DELAYABLE_DEFINE(latch_retry, clear_latch);
static unsigned latch_retry_ms;
/* Owned by the sensor and motor workers on the system workqueue. A latched
 * GEN1 bit has no timestamp, so drain it before re-enabling interactions. */
static int64_t motor_quiet_until;
static bool motor_running;

void motion_set_motor_state(bool running, int64_t quiet_until_ms)
{
    motor_running = running;
    motor_quiet_until = quiet_until_ms;
    if (running) {
        k_work_cancel_delayable(&latch_retry);
    } else {
        int64_t remaining = quiet_until_ms - k_uptime_get();
        k_work_reschedule(&latch_retry, K_MSEC(MAX(0, remaining)));
    }
}

static void clear_latch(struct k_work *item)
{
    ARG_UNUSED(item);
    uint16_t ignored;
    if (motor_running) {
        return;
    }
    int64_t remaining = motor_quiet_until - k_uptime_get();
    if (remaining > 0) {
        k_work_reschedule(&latch_retry, K_MSEC(remaining));
        return;
    }
    if ((!motor_quiet_until && gpio_pin_get_dt(&wake) == 0) ||
        bma400_get_interrupt_status(&ignored, &sensor) == BMA400_OK) {
        motor_quiet_until = 0;
        latch_retry_ms = 0;
        return;
    }
    latch_retry_ms = latch_retry_ms ? MIN(2U * latch_retry_ms, 5000U) : 25;
    k_work_reschedule(&latch_retry, K_MSEC(latch_retry_ms));
}

static void sample(struct k_work *item)
{
    ARG_UNUSED(item);
    uint16_t status;
    struct bma400_sensor_data xyz;
    const bool motor_masked = motor_running || motor_quiet_until != 0;
    /* Only a read started after the guard can acknowledge its last vibration. */
    const bool drain_motor = !motor_running && motor_quiet_until != 0 &&
                             k_uptime_get() >= motor_quiet_until;
#ifdef CONFIG_POCKETPET_MOTION_CAPTURE
    k_spinlock_key_t key = k_spin_lock(&capture_lock);
    uint32_t stops_before_read = capture_stops;
    k_spin_unlock(&capture_lock, key);
#endif
    int8_t result = bma400_get_interrupt_status(&status, &sensor);
#ifdef CONFIG_POCKETPET_MOTION_CAPTURE
    int64_t observed_ms = k_uptime_get();
    key = k_spin_lock(&capture_lock);
    /* A background read can span both shell commands. The stop count also
     * distinguishes it from a new poll in the same millisecond after stop. */
    bool capture_sample = recording || item == &capture_work || stops_before_read != capture_stops;
    if (IS_ENABLED(CONFIG_POCKETPET_MOTION_POLL) && result == BMA400_OK &&
        (status & BMA400_ASSERTED_GEN1_INT) && capture_sample &&
        (recording || observed_ms <= capture_stop_ms)) {
        record_wake_locked(observed_ms);
    }
    k_spin_unlock(&capture_lock, key);
#endif
    if (drain_motor && result == BMA400_OK) {
        /* This sample is still masked. The following IRQ or poll is fresh. */
        motor_quiet_until = 0;
        latch_retry_ms = 0;
        k_work_cancel_delayable(&latch_retry);
    } else if (!IS_ENABLED(CONFIG_POCKETPET_MOTION_POLL) && !motor_masked) {
        if (result != BMA400_OK) {
            latch_retry_ms = 25;
            k_work_reschedule(&latch_retry, K_MSEC(latch_retry_ms));
        } else if (latch_retry_ms) {
            k_work_cancel_delayable(&latch_retry);
            latch_retry_ms = 0;
        }
    }
    if (result != BMA400_OK || bma400_get_accel_data(BMA400_DATA_ONLY, &xyz, &sensor) != BMA400_OK) {
#ifdef CONFIG_POCKETPET_MOTION_CAPTURE
        key = k_spin_lock(&capture_lock);
        if (capture_sample) {
            sample_failed = true;
        }
        k_spin_unlock(&capture_lock, key);
#endif
        LOG_ERR("Motion sample failed; repeat this run");
        return;
    }
    if (activity_handler && !motor_masked && (status & BMA400_ASSERTED_GEN1_INT)) {
        activity_handler(xyz.x, xyz.y, xyz.z);
    }
}

static void request_sample(bool interrupt)
{
#ifdef CONFIG_POCKETPET_MOTION_CAPTURE
    k_spinlock_key_t key = k_spin_lock(&capture_lock);
    if (recording && interrupt) {
        record_wake_locked(k_uptime_get());
    }
    k_work_submit(recording ? &capture_work : &work);
    k_spin_unlock(&capture_lock, key);
#else
    ARG_UNUSED(interrupt);
    k_work_submit(&work);
#endif
}

static void polled(struct k_timer *timer)
{
    ARG_UNUSED(timer);
    request_sample(false);
}

static void interrupted(const struct device *port, struct gpio_callback *cb, gpio_port_pins_t pins)
{
    ARG_UNUSED(port);
    ARG_UNUSED(cb);
    ARG_UNUSED(pins);
    request_sample(true);
}

int motion_init(motion_activity_handler on_activity)
{
    if (!i2c_is_ready_dt(&bus) || !gpio_is_ready_dt(&wake)) {
        return -ENODEV;
    }
    k_work_init(&work, sample);
    activity_handler = on_activity;
#ifdef CONFIG_POCKETPET_MOTION_CAPTURE
    k_work_init(&capture_work, sample);
#endif
    struct bma400_sensor_conf settings[2] = {
        {.type = BMA400_ACCEL},
        {.type = BMA400_GEN1_INT},
    };
    if (bma400_init(&sensor) || bma400_soft_reset(&sensor) ||
        bma400_get_sensor_conf(settings, ARRAY_SIZE(settings), &sensor)) {
        return -EIO;
    }
    settings[0].param.accel.odr = BMA400_ODR_100HZ;
    settings[0].param.accel.range = BMA400_RANGE_2G;
    settings[0].param.accel.data_src = BMA400_DATA_SRC_ACCEL_FILT_1;
    settings[1].param.gen_int = (struct bma400_gen_int_conf){
        .axes_sel = BMA400_AXIS_XYZ_EN, .criterion_sel = BMA400_ACTIVITY_INT,
        .evaluate_axes = BMA400_ANY_AXES_INT, .ref_update = BMA400_UPDATE_EVERY_TIME,
        .data_src = BMA400_DATA_SRC_ACC_FILT1, .int_chan = BMA400_INT_CHANNEL_1,
        .gen_int_thres = CONFIG_POCKETPET_MOTION_THRESHOLD,
        .gen_int_dur = CONFIG_POCKETPET_MOTION_DURATION,
    };
    struct bma400_device_conf pin = {.type = BMA400_INT_PIN_CONF};
    pin.param.int_conf.int_chan = BMA400_INT_CHANNEL_1;
    pin.param.int_conf.pin_conf = (DT_GPIO_FLAGS(SENSOR_IRQ, gpios) & GPIO_ACTIVE_LOW) ?
        BMA400_INT_PUSH_PULL_ACTIVE_0 : BMA400_INT_PUSH_PULL_ACTIVE_1;
    struct bma400_int_enable enable[] = {
        {.type = BMA400_GEN1_INT_EN, .conf = BMA400_ENABLE},
        {.type = BMA400_LATCH_INT_EN, .conf = BMA400_ENABLE},
    };
    if (bma400_set_sensor_conf(settings, ARRAY_SIZE(settings), &sensor) ||
        bma400_set_device_conf(&pin, 1, &sensor) ||
        bma400_set_power_mode(BMA400_MODE_NORMAL, &sensor)) {
        return -EIO;
    }
    if (!IS_ENABLED(CONFIG_POCKETPET_MOTION_POLL)) {
        gpio_init_callback(&wake_callback, interrupted, BIT(wake.pin));
        if (gpio_pin_configure_dt(&wake, GPIO_INPUT) || gpio_add_callback(wake.port, &wake_callback) ||
            gpio_pin_interrupt_configure_dt(&wake, GPIO_INT_EDGE_TO_ACTIVE)) {
            return -EIO;
        }
    }
    if (bma400_enable_interrupt(enable, ARRAY_SIZE(enable), &sensor)) {
        return -EIO;
    }
    if (IS_ENABLED(CONFIG_POCKETPET_MOTION_POLL)) {
        k_timer_init(&poll_timer, polled, NULL);
        k_timeout_t period = K_MSEC(CONFIG_POCKETPET_MOTION_POLL_MS);
        k_timer_start(&poll_timer, period, period);
    }
    return 0;
}
