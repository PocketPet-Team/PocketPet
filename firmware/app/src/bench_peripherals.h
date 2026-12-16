#ifndef POCKETPET_BENCH_PERIPHERALS_H
#define POCKETPET_BENCH_PERIPHERALS_H

#include <stdbool.h>
#include <stdint.h>

typedef void (*motion_activity_handler)(int16_t x, int16_t y, int16_t z);
int motion_init(motion_activity_handler on_activity);
int motion_sleep(void);
void motion_set_motor_state(bool running, int64_t quiet_until_ms);
/* Called on the system workqueue when the board cuts a running effect short. */
typedef void (*motor_veto_handler)(void);
int motor_init(motor_veto_handler on_veto, void (*on_inhibit)(void));
bool motor_needs_power_cycle(void);
/*
 * A board with a haptic gate can veto an effect through its battery warning.
 * Take the generation when a Find is accepted and pass it on. It stops
 * matching at the next warning edge, so that Find can no longer start the
 * motor, even after the warning has cleared.
 */
uint32_t motor_warning_generation(void);
/* False while the board would veto an effect accepted at this generation. */
bool motor_can_start(uint32_t generation);
int motor_start(uint32_t generation);
int motor_stop(void);
/* On a gated driver, observe the ROM sequencer's own GO completion. */
bool motor_playback_finished(void);

#endif
