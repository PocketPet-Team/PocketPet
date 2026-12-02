#ifndef POCKETPET_BENCH_PERIPHERALS_H
#define POCKETPET_BENCH_PERIPHERALS_H

#include <stdbool.h>
#include <stdint.h>

typedef void (*motion_activity_handler)(int16_t x, int16_t y, int16_t z);
int motion_init(motion_activity_handler on_activity);
void motion_set_motor_state(bool running, int64_t quiet_until_ms);
int motor_init(void);
int motor_start(void);
int motor_stop(void);

#endif
