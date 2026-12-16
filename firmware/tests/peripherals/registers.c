/* Minimal register fixtures for exercising bus traffic. Only chip identity,
 * self-clearing reset bits and the haptic gate's latch model device behavior. */
#include <string.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/gpio/gpio_emul.h>
#include <zephyr/drivers/i2c_emul.h>
#include <zephyr/init.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/atomic.h>
#include "bma400.h"

#define SENSOR DT_ALIAS(pocketpet_motion)
#define MOTOR DT_ALIAS(pocketpet_motor)
static uint8_t sensor_regs[256] = {[BMA400_REG_CHIP_ID] = BMA400_CHIP_ID};
static uint8_t motor_regs[256] = {[0] = 0xe0}; /* DRV2605L ID */
static unsigned samples;
static atomic_t fail_sample;
static atomic_t reject_motion_status;
static atomic_t reject_motor_stop;
static atomic_t reject_motor;
static K_SEM_DEFINE(sample_started, 0, 1);

void fixture_fail_next_sample(void) { atomic_set(&fail_sample, 1); }
void fixture_reject_motion_status(bool reject) { atomic_set(&reject_motion_status, reject); }
void fixture_reject_motor_stop(bool reject) { atomic_set(&reject_motor_stop, reject); }
/* The haptic driver answers nothing, as on a bus fault. */
void fixture_reject_motor(bool reject) { atomic_set(&reject_motor, reject); }
int fixture_wait_for_sample(void) { return k_sem_take(&sample_started, K_SECONDS(1)); }

#define GATE DT_COMPAT_GET_ANY_STATUS_OKAY(pocketpet_haptic_gate)
#if DT_NODE_EXISTS(GATE)
#include <zephyr/settings/settings.h>
/*
 * The board's latch between the gate pins and the driver's EN pin. A low
 * enable request or an active battery warning clears it. A rising arm edge
 * sets it while neither holds it clear. With EN low the bus can still ACK,
 * but registers retain their values and are inaccessible (TI section 8.4.1.3).
 */
static const struct gpio_dt_spec gate_enable = GPIO_DT_SPEC_GET(GATE, enable_gpios);
static const struct gpio_dt_spec gate_arm = GPIO_DT_SPEC_GET(GATE, arm_gpios);
static const struct gpio_dt_spec gate_warning =
    GPIO_DT_SPEC_GET(DT_ALIAS(pocketpet_battery_warning), gpios);
static struct gpio_callback gate_wiring;
static bool driver_enabled, arm_was_high;
static unsigned stale_rearms;
unsigned fixture_stale_rearms(void) { return stale_rearms; }
static bool all_go_recorded = true;
bool fixture_all_go_recorded(void) { return all_go_recorded; }

static void gate_changed(const struct device *port, struct gpio_callback *cb, gpio_port_pins_t pins)
{
    ARG_UNUSED(port);
    ARG_UNUSED(cb);
    ARG_UNUSED(pins);
    bool arm_high = gpio_emul_output_get_dt(&gate_arm) > 0;
    if (gpio_emul_output_get_dt(&gate_enable) <= 0 || gpio_pin_get_dt(&gate_warning) != 0) {
        driver_enabled = false;
    } else if (arm_high && !arm_was_high) {
        if (!driver_enabled && (motor_regs[0x0c] & 1U)) {
            ++stale_rearms;
        }
        driver_enabled = true;
    }
    arm_was_high = arm_high;
}

static int wire_gate(void)
{
    gpio_init_callback(&gate_wiring, gate_changed,
                       BIT(gate_enable.pin) | BIT(gate_arm.pin) | BIT(gate_warning.pin));
    return gpio_add_callback(gate_enable.port, &gate_wiring);
}
SYS_INIT(wire_gate, APPLICATION, 0);
#else
static const bool driver_enabled = true;
#endif

/* GO writes that set the bit, whether or not the latch lets the motor move. */
static unsigned go_commands;
unsigned fixture_go_commands(void) { return go_commands; }

static int transfer(const struct emul *target, struct i2c_msg *msgs, int n, int addr)
{
    ARG_UNUSED(addr);
    if (n <= 0 || msgs[0].len == 0 || msgs[0].flags & I2C_MSG_READ) {
        return -EIO;
    }
    uint8_t *regs = target->data;
    uint8_t reg = msgs[0].buf[0];
    if (regs == motor_regs && atomic_get(&reject_motor)) {
        return -EIO;
    }
    if (regs == motor_regs && !driver_enabled) {
        for (int i = 0; i < n; ++i) {
            if (msgs[i].flags & I2C_MSG_READ) {
                memset(msgs[i].buf, 0, msgs[i].len);
            }
        }
        return 0;
    }
    if (regs == sensor_regs && reg == BMA400_REG_INT_STAT0 && atomic_get(&reject_motion_status)) {
        return -EIO;
    }
    if (regs == sensor_regs && reg == BMA400_REG_INT_STAT0 && atomic_cas(&fail_sample, 1, 0)) {
        k_sem_give(&sample_started);
        k_msleep(25);
        return -EIO;
    }
    for (int i = 0; i < n; ++i) {
        unsigned int first = i == 0 ? 1U : 0U;
        for (unsigned int j = first; j < msgs[i].len; ++j, ++reg) {
            if (msgs[i].flags & I2C_MSG_READ) {
                msgs[i].buf[j] = regs[reg];
                if (regs == sensor_regs && reg == BMA400_REG_INT_STAT0) {
                    regs[reg] = 0; /* Status read acknowledges the test's latched GEN1 event. */
                }
                if (regs == sensor_regs && reg == BMA400_REG_ACCEL_DATA) {
                    ++samples;
                }
            } else {
                if (regs == motor_regs && reg == 0x0c && !(msgs[i].buf[j] & 1) &&
                    atomic_get(&reject_motor_stop)) {
                    return -EIO;
                }
                regs[reg] = msgs[i].buf[j];
                if (regs == sensor_regs && reg == 0x7e && regs[reg] == BMA400_SOFT_RESET_CMD) {
                    memset(sensor_regs, 0, sizeof(sensor_regs));
                    sensor_regs[BMA400_REG_CHIP_ID] = BMA400_CHIP_ID;
                }
                if (regs == motor_regs && reg == 0x0c && (msgs[i].buf[j] & 1)) {
#if DT_NODE_EXISTS(GATE)
                    const uint8_t pending[] = {1, 0x50, 0xaf};
                    uint8_t record[sizeof(pending) + 1];
                    all_go_recorded &= settings_load_one("haptic/go", record, sizeof(record)) == sizeof(pending) &&
                                       memcmp(record, pending, sizeof(pending)) == 0;
#endif
                    ++go_commands;
                }
                if (regs == motor_regs && reg == 1) {
                    regs[reg] &= 0x7f; /* RESET clears after reboot. */
                }
            }
        }
    }
    return 0;
}

void fixture_motion_event(void) { sensor_regs[BMA400_REG_INT_STAT0] = BMA400_ASSERTED_GEN1_INT; }
bool fixture_motion_latched(void) { return sensor_regs[BMA400_REG_INT_STAT0] != 0; }
void fixture_tilt(int16_t x)
{
    sensor_regs[BMA400_REG_ACCEL_DATA] = (uint8_t)x;
    sensor_regs[BMA400_REG_ACCEL_DATA + 1] = ((uint16_t)x >> 8) & 0x0f;
    fixture_motion_event();
}
unsigned fixture_samples(void) { return samples; }
bool fixture_sensor_active(void)
{
    return (sensor_regs[BMA400_REG_ACCEL_CONFIG_0] & 3) == BMA400_MODE_NORMAL;
}
void fixture_leave_sensor_running(void) { sensor_regs[BMA400_REG_ACCEL_CONFIG_0] = BMA400_MODE_NORMAL; }
uint8_t fixture_motor_clamp(void) { return motor_regs[0x17]; }
bool fixture_playing(void) { return driver_enabled && (motor_regs[0x0c] & 1U) != 0; }
void fixture_finish_rom(void) { motor_regs[0x0c] = 0; }

static const struct i2c_emul_api api = {.transfer = transfer};
/* The Bosch API is a bus client and does not supply its own Zephyr device. */
DEVICE_DT_DEFINE(SENSOR, NULL, NULL, NULL, NULL, POST_KERNEL, 80, NULL);
static int init_fixture(const struct emul *target, const struct device *parent)
{
    ARG_UNUSED(target);
    ARG_UNUSED(parent);
    return 0;
}
EMUL_DT_DEFINE(SENSOR, init_fixture, sensor_regs, NULL, &api, NULL);
EMUL_DT_DEFINE(MOTOR, init_fixture, motor_regs, NULL, &api, NULL);
