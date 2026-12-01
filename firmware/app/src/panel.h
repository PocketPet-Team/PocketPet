#ifndef POCKETPET_PANEL_H
#define POCKETPET_PANEL_H
#include "display_policy.h"

/* Called only from the tag event worker, or at boot before events are enabled. */
int panel_present(uint8_t mood, bool button);
#endif
