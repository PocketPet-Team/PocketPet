#include <zephyr/drivers/i2c.h>
#include <zephyr/kernel.h>

#include "bench_peripherals.h"

/* U4 shares the unswitched MCU rail. Reflashing the MCU leaves the previous
 * profile's ODR, interrupt routing and latched IRQ intact until a sensor reset. */
static int reset_and_check_sleep(void)
{
    static const struct i2c_dt_spec sensor = I2C_DT_SPEC_GET(DT_ALIAS(pocketpet_motion));
    enum { CHIP_ID = 0x00, STATUS = 0x03, ACC_CONFIG0 = 0x19, INT_CONFIG0 = 0x1f, CMD = 0x7e };
    uint8_t id, mode, status, interrupts[2];
    if (!i2c_is_ready_dt(&sensor)) { return -ENODEV; }
    int err = i2c_reg_read_byte_dt(&sensor, CHIP_ID, &id);
    if (err || id != 0x90) { return err ? err : -ENODEV; }
    err = i2c_reg_write_byte_dt(&sensor, CMD, 0xb6);
    if (err) { return err; }
    k_msleep(5); /* Bosch SensorAPI soft-reset recovery time. */
    err = i2c_reg_read_byte_dt(&sensor, ACC_CONFIG0, &mode);
    if (err) { return err; }
    err = i2c_burst_read_dt(&sensor, INT_CONFIG0, interrupts, sizeof(interrupts));
    if (err) { return err; }
    /* ACC_CONFIG0 is the request. STATUS[2:1] reports the running mode. */
    err = i2c_reg_read_byte_dt(&sensor, STATUS, &status);
    if (err) { return err; }
    return ((mode & 3U) || (status & (BIT(1) | BIT(2))) || interrupts[0] || interrupts[1]) ? -EIO : 0;
}

int motion_sleep(void)
{
    int err;
    for (unsigned attempt = 0; attempt < 3; ++attempt) {
        /* A reset command may have reached the sensor even if I2C reported
         * an error. Let it finish before trying the whole sequence again. */
        if (attempt) { k_msleep(5); }
        err = reset_and_check_sleep();
        if (!err) { break; }
    }
    return err;
}
