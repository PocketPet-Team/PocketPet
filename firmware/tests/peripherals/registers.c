/* Minimal register fixtures for exercising bus traffic. Only chip identity
 * and self-clearing reset bits model device behavior. */
#include <zephyr/drivers/i2c_emul.h>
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
static K_SEM_DEFINE(sample_started, 0, 1);

void fixture_fail_next_sample(void) { atomic_set(&fail_sample, 1); }
void fixture_reject_motion_status(bool reject) { atomic_set(&reject_motion_status, reject); }
void fixture_reject_motor_stop(bool reject) { atomic_set(&reject_motor_stop, reject); }
int fixture_wait_for_sample(void) { return k_sem_take(&sample_started, K_SECONDS(1)); }

static int transfer(const struct emul *target, struct i2c_msg *msgs, int n, int addr)
{
    ARG_UNUSED(addr);
    if (n <= 0 || msgs[0].len == 0 || msgs[0].flags & I2C_MSG_READ) {
        return -EIO;
    }
    uint8_t *regs = target->data;
    uint8_t reg = msgs[0].buf[0];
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
bool fixture_playing(void) { return (motor_regs[0x0c] & 1U) != 0; }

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
