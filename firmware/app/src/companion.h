#ifndef POCKETPET_COMPANION_H
#define POCKETPET_COMPANION_H

#include <stdbool.h>
#include <stdint.h>
#include "inky_view.h"

int companion_init(uint8_t *initial_mood, int (*show)(uint8_t mood, uint8_t fullness, uint8_t phase));
int companion_start(void);
void companion_touch(void);
void companion_local_meal(void);
void companion_motion(int16_t x, int16_t y, int16_t z);
void companion_set_motor_state(bool running, uint32_t quiet_ms);
bool companion_allows_find(void);
void companion_update_mood(uint8_t mood, bool button);
void companion_indication(enum inky_input input);

#endif
