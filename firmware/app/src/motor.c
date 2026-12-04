#include <zephyr/device.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/haptics.h>
#include <zephyr/drivers/haptics/drv2605.h>
#include <zephyr/drivers/i2c.h>
#include <zephyr/kernel.h>
#include "bench_peripherals.h"

#define MOTOR DT_ALIAS(pocketpet_motor)
#define GATE DT_COMPAT_GET_ANY_STATUS_OKAY(pocketpet_haptic_gate)
BUILD_ASSERT(DT_NODE_HAS_COMPAT(MOTOR, ti_drv2605));
BUILD_ASSERT(DT_ENUM_IDX(MOTOR, actuator_mode) == 0, "Select the ERM actuator mode");

#if DT_NODE_EXISTS(GATE)
#include <zephyr/logging/log.h>
#ifdef CONFIG_SOC_NRF52840
#include <hal/nrf_power.h>
#endif
LOG_MODULE_REGISTER(pocketpet_motor, LOG_LEVEL_INF);
/*
 * The board holds the driver's EN pin low through a latch. The firmware opens
 * the gate for one effect and closes it afterwards, so the driver draws its
 * shutdown current between Find requests. The board clears the latch on its
 * own while the battery warning is active.
 *
 * This path addresses the DRV2605L directly. Zephyr's driver configures the
 * chip once and trusts it from then on. Here the chip can lose its registers
 * while the MCU keeps running, and it acknowledges the bus with EN low, so
 * every effect starts from a reset and reads back what it programmed.
 */
#define WARNING DT_ALIAS(pocketpet_battery_warning)
BUILD_ASSERT(DT_NODE_HAS_STATUS(WARNING, okay), "The haptic gate needs a pocketpet-battery-warning input");

static const struct gpio_dt_spec enable = GPIO_DT_SPEC_GET(GATE, enable_gpios);
static const struct gpio_dt_spec arm = GPIO_DT_SPEC_GET(GATE, arm_gpios);
static const struct gpio_dt_spec warning = GPIO_DT_SPEC_GET(WARNING, gpios);
static const struct i2c_dt_spec bus = I2C_DT_SPEC_GET(MOTOR);
static struct gpio_callback warning_irq;
/* Counts warning edges. A Find keeps the count from when it was accepted and
 * may drive the motor only while the count is still the same. */
static atomic_t warning_generation;
static motor_veto_handler on_cut;
static void (*on_inhibited)(void);
static void report_cut(struct k_work *work);
static K_WORK_DEFINE(cut_work, report_cut);
/* Owned by the system workqueue, which also runs motor_start() and motor_stop(). */
static bool playing;
static uint32_t playing_generation;
/* A warm MCU reset can leave U5 powered. Only a confirmed stop makes a
 * subsequent latch pulse safe. Distinct cookies distinguish retained state
 * from an uninitialized word after reset. */
#define GO_STOPPED 0x53544f50U
#define GO_PENDING 0x474f2121U
#define GO_INHIBITED 0x474f3f21U
static atomic_t __noinit go_state;

static void inhibit_rearm(void)
{
    if (atomic_set(&go_state, GO_INHIBITED) != GO_INHIBITED) {
        k_work_submit(&cut_work);
    }
    LOG_ERR("Haptic GO uncertain; power-cycle the tag before the next Find");
}

enum {
    REG_STATUS = 0x00, REG_MODE = 0x01, REG_LIBRARY = 0x03,
    REG_EFFECT = 0x04, REG_TERMINATOR = 0x05, REG_GO = 0x0c,
    REG_RATED = 0x16, REG_CLAMP = 0x17, REG_FEEDBACK = 0x1a, REG_CONTROL3 = 0x1d,
};
#define MODE_RESET 0x80
#define DEVICE_ID_DRV2605L 0xe0
/* TI equations 4 and 6. Open-loop ERM uses OD_CLAMP for full scale.
 * Round the clamp down so the programmed level stays within the board limit. */
#define ERM_RATED_CODE(mv) DIV_ROUND_CLOSEST((mv) * 1000U, 21180U)
#define ERM_CLAMP_CODE(mv) (((mv) * 1000U) / 21590U)
BUILD_ASSERT(ERM_RATED_CODE(DT_PROP(MOTOR, vib_rated_mv)) <= UINT8_MAX);
BUILD_ASSERT(ERM_CLAMP_CODE(DT_PROP(MOTOR, vib_overdrive_mv)) <= UINT8_MAX);

uint32_t motor_warning_generation(void)
{
    return (uint32_t)atomic_get(&warning_generation);
}

bool motor_needs_power_cycle(void) { return atomic_get(&go_state) == GO_INHIBITED; }

/* A failed read of the warning input counts as a veto. */
bool motor_can_start(uint32_t generation)
{
    return atomic_get(&go_state) != GO_INHIBITED && gpio_pin_get_dt(&warning) == 0 &&
           generation == motor_warning_generation();
}

static int close_gate(void)
{
    int enable_err = gpio_pin_set_dt(&enable, 0);
    int arm_err = gpio_pin_set_dt(&arm, 0);
    return enable_err ? enable_err : arm_err;
}

static void report_cut(struct k_work *work)
{
    ARG_UNUSED(work);
    if (playing && !motor_can_start(playing_generation) && on_cut) {
        on_cut();
    }
    if (motor_needs_power_cycle() && on_inhibited) {
        on_inhibited();
    }
}

static void warning_changed(const struct device *port, struct gpio_callback *cb, gpio_port_pins_t pins)
{
    ARG_UNUSED(port);
    ARG_UNUSED(cb);
    ARG_UNUSED(pins);
    /* Both edges count. A Find accepted before a warning must not play after
     * it, even if the warning has cleared again by the time the Find runs. */
    atomic_inc(&warning_generation);
    (void)atomic_cas(&go_state, GO_PENDING, GO_INHIBITED);
    (void)close_gate();
    k_work_submit(&cut_work);
}

int motor_init(motor_veto_handler handler, void (*inhibited)(void))
{
    if (!gpio_is_ready_dt(&enable) || !gpio_is_ready_dt(&arm) ||
        !gpio_is_ready_dt(&warning) || !i2c_is_ready_dt(&bus)) {
        return -ENODEV;
    }
    on_cut = handler;
    on_inhibited = inhibited;
#ifdef CONFIG_SOC_NRF52840
    /* RESETREAS is sticky across warm resets. Recovery requires a full
     * shared-rail power cycle. Leave the reset evidence available to the rig. */
    bool warm_reset = nrf_power_resetreas_get(NRF_POWER) != 0;
    atomic_val_t retained = atomic_get(&go_state);
    if (retained == GO_PENDING || retained == GO_INHIBITED || (warm_reset && retained != GO_STOPPED)) {
        inhibit_rearm();
    } else
#endif
    {
        atomic_set(&go_state, GO_STOPPED);
    }
    int err = gpio_pin_configure_dt(&enable, GPIO_OUTPUT_INACTIVE);
    err = err ? err : gpio_pin_configure_dt(&arm, GPIO_OUTPUT_INACTIVE);
    err = err ? err : gpio_pin_configure_dt(&warning, GPIO_INPUT);
    gpio_init_callback(&warning_irq, warning_changed, BIT(warning.pin));
    err = err ? err : gpio_add_callback(warning.port, &warning_irq);
    return err ? err : gpio_pin_interrupt_configure_dt(&warning, GPIO_INT_EDGE_BOTH);
}

/* Release the latch's clear input, then set the latch with one arm pulse. The
 * warning is checked again right before the pulse, as the board guide asks. */
static int open_gate(uint32_t generation)
{
    int err = close_gate();
    if (err || !motor_can_start(generation)) {
        return err ? err : -EAGAIN;
    }
    err = gpio_pin_set_dt(&enable, 1);
    k_busy_wait(DT_PROP(GATE, guard_us));
    if (err || !motor_can_start(generation)) {
        return err ? err : -EAGAIN;
    }
    err = gpio_pin_set_dt(&arm, 1);
    k_busy_wait(DT_PROP(GATE, guard_us));
    int low_err = gpio_pin_set_dt(&arm, 0);
    k_usleep(DT_PROP(GATE, startup_us));
    return err ? err : low_err;
}

static int verify_register(uint8_t reg, uint8_t mask, uint8_t expected)
{
    uint8_t observed;
    int err = i2c_reg_read_byte_dt(&bus, reg, &observed);
    if (err) {
        return err;
    }
    return (observed & mask) == expected ? 0 : -EIO;
}

/* EN must remain high for both transactions. An intervening warning can
 * atomically inhibit re-arm even after the read has returned. */
static void stop_before_closing(uint32_t generation)
{
    if (motor_can_start(generation) && i2c_reg_write_byte_dt(&bus, REG_GO, 0) == 0 &&
        verify_register(REG_GO, 1, 0) == 0 && motor_can_start(generation)) {
        (void)atomic_cas(&go_state, GO_PENDING, GO_STOPPED);
    } else {
        inhibit_rearm();
    }
}

/*
 * Put the driver into a known stopped state and program the effect: stop any
 * playback, reset the chip, then write the ERM configuration and read each
 * register back. A warning edge at any step abandons the effect.
 */
static int prepare_effect(uint32_t generation)
{
    const uint8_t config[][2] = {
        {REG_MODE, 0}, /* Leave standby and select the internal trigger. */
        {REG_RATED, ERM_RATED_CODE(DT_PROP(MOTOR, vib_rated_mv))},
        {REG_CLAMP, ERM_CLAMP_CODE(DT_PROP(MOTOR, vib_overdrive_mv))},
        /* ERM, the node's brake factor and loop gain, the reset back-EMF gain. */
        {REG_FEEDBACK, (DT_ENUM_IDX(MOTOR, feedback_brake_factor) << 4) |
                       (DT_ENUM_IDX(MOTOR, loop_gain) << 2) | 2},
        {REG_CONTROL3, 0xa0}, /* The reset value, which selects ERM open loop. */
        {REG_LIBRARY, CONFIG_POCKETPET_ERM_LIBRARY},
        {REG_EFFECT, CONFIG_POCKETPET_ERM_EFFECT},
        {REG_TERMINATOR, 0},
    };
    int err = verify_register(REG_STATUS, 0xe0, DEVICE_ID_DRV2605L);
    /* An earlier stop may have failed on the bus and left GO set. */
    err = err ? err : i2c_reg_write_byte_dt(&bus, REG_GO, 0);
    err = err ? err : verify_register(REG_GO, 1, 0);
    err = err ? err : i2c_reg_write_byte_dt(&bus, REG_MODE, MODE_RESET);
    if (err) {
        return err;
    }
    /* The reset bit clears itself once the chip is ready. */
    uint8_t mode = MODE_RESET;
    for (int tries = 0; tries < 10 && (mode & MODE_RESET); ++tries) {
        k_msleep(1);
        err = i2c_reg_read_byte_dt(&bus, REG_MODE, &mode);
        if (err || !motor_can_start(generation)) {
            return err ? err : -EAGAIN;
        }
    }
    if (mode & MODE_RESET) {
        return -ETIMEDOUT;
    }
    for (size_t i = 0; i < ARRAY_SIZE(config); ++i) {
        if (!motor_can_start(generation)) {
            return -EAGAIN;
        }
        err = i2c_reg_write_byte_dt(&bus, config[i][0], config[i][1]);
        err = err ? err : verify_register(config[i][0], 0xff, config[i][1]);
        if (err) {
            return err;
        }
    }
    return 0;
}

int motor_start(uint32_t generation)
{
    /* Repeated Finds may arrive during playback. Confirm the old GO is
     * clear while EN is still high, before pulsing the latch again. */
    int err = playing ? motor_stop() : 0;
    err = err ? err : open_gate(generation);
    err = err ? err : prepare_effect(generation);
    if (!err && !motor_can_start(generation)) {
        err = -EAGAIN;
    }
    if (!err) {
        atomic_set(&go_state, GO_PENDING);
        err = i2c_reg_write_byte_dt(&bus, REG_GO, 1);
    }
    /* A warning edge during the GO write has already closed the gate. */
    if (!err && !motor_can_start(generation)) {
        err = -EAGAIN;
    }
    if (err) {
        if (atomic_get(&go_state) == GO_PENDING) {
            stop_before_closing(generation);
        }
        (void)close_gate();
        return err;
    }
    playing_generation = generation;
    playing = true;
    return 0;
}

int motor_stop(void)
{
    if (playing) {
        stop_before_closing(playing_generation);
    }
    playing = false;
    /* A low EN pin stops the actuator even if the bus write failed. */
    return close_gate();
}

#else

static const struct device *motor = DEVICE_DT_GET(MOTOR);
static struct drv2605_rom_data pattern = {
    .library = CONFIG_POCKETPET_ERM_LIBRARY,
    .trigger = DRV2605_MODE_INTERNAL_TRIGGER,
    .seq_regs = {CONFIG_POCKETPET_ERM_EFFECT, 0},
};

/* Without a gate nothing on the board can veto an effect. */
uint32_t motor_warning_generation(void)
{
    return 0;
}

bool motor_can_start(uint32_t generation)
{
    ARG_UNUSED(generation);
    return true;
}

bool motor_needs_power_cycle(void) { return false; }

int motor_init(motor_veto_handler handler, void (*inhibited)(void))
{
    ARG_UNUSED(handler);
    ARG_UNUSED(inhibited);
    if (!device_is_ready(motor)) {
        return -ENODEV;
    }
    const union drv2605_config_data config = {.rom_data = &pattern};
    return drv2605_haptic_config(motor, DRV2605_HAPTICS_SOURCE_ROM, &config);
}

int motor_start(uint32_t generation)
{
    ARG_UNUSED(generation);
    return haptics_start_output(motor);
}

int motor_stop(void)
{
    return haptics_stop_output(motor);
}

#endif
