#ifndef POCKETPET_MOTOR_CHECKPOINT_H
#define POCKETPET_MOTOR_CHECKPOINT_H

#include <stdbool.h>
#include <zephyr/drivers/gpio.h>

bool motor_checkpoint_ready(const struct gpio_dt_spec *warning);
int motor_checkpoint_store(bool stopped);

#endif
