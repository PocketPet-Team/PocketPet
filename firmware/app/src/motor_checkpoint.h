#ifndef POCKETPET_MOTOR_CHECKPOINT_H
#define POCKETPET_MOTOR_CHECKPOINT_H

#include <stdbool.h>
#include <zephyr/drivers/gpio.h>

enum haptic_boot_permission { HAPTIC_BLOCKED, HAPTIC_VERIFIED_STOP, HAPTIC_LOCAL_RECOVERY };
enum haptic_boot_permission motor_checkpoint_ready(const struct gpio_dt_spec *warning);
int motor_checkpoint_store(bool stopped);

#endif
