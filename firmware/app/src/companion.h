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
void companion_ignore_motor_motion(uint32_t duration_ms);
bool companion_allows_find(void);
void companion_update_mood(uint8_t mood, bool button);
void companion_indication(enum inky_input input);

#endif
