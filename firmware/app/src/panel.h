#ifndef POCKETPET_PANEL_H
#define POCKETPET_PANEL_H
#include "display_policy.h"

/* Called only from the tag event worker, or at boot before events are enabled. */
int panel_present(uint8_t mood, bool button);
int panel_companion(uint8_t mood, uint8_t fullness, uint8_t phase);
/* Point-in-time preflight for the switched panel on a bench image. */
bool panel_available_for_bench(void);
#ifdef CONFIG_POCKETPET_INKY
#include "inky.h"
/* Returns the next beat delay, zero for a held frame, or a negative sink error. */
int panel_inky(uint8_t mood, uint8_t fullness, enum inky_clip clip, uint32_t elapsed_ms);
/* Show a six-digit pairing code. Returns zero or a negative sink error. */
int panel_passkey(uint32_t code);
#endif
#endif
