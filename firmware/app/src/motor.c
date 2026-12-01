#include <zephyr/drivers/haptics.h>
#include <zephyr/drivers/haptics/drv2605.h>
#include "bench_peripherals.h"

#define MOTOR DT_ALIAS(pocketpet_motor)
BUILD_ASSERT(DT_NODE_HAS_COMPAT(MOTOR, ti_drv2605));
BUILD_ASSERT(DT_ENUM_IDX(MOTOR, actuator_mode) == 0, "Select the ERM actuator mode");

static const struct device *motor = DEVICE_DT_GET(MOTOR);
static struct drv2605_rom_data pattern = {
    .library = CONFIG_POCKETPET_ERM_LIBRARY,
    .trigger = DRV2605_MODE_INTERNAL_TRIGGER,
    .seq_regs = {CONFIG_POCKETPET_ERM_EFFECT, 0},
};

int motor_init(void)
{
    const union drv2605_config_data config = {.rom_data = &pattern};
    if (!device_is_ready(motor)) {
        return -ENODEV;
    }
    return drv2605_haptic_config(motor, DRV2605_HAPTICS_SOURCE_ROM, &config);
}

int motor_start(void)
{
    return haptics_start_output(motor);
}

int motor_stop(void)
{
    return haptics_stop_output(motor);
}
