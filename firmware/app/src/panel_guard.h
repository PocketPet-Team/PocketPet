#ifndef POCKETPET_PANEL_GUARD_H
#define POCKETPET_PANEL_GUARD_H

#include <stdbool.h>
#include <stdint.h>

/* The link renews the deadline only after delivering an absolute COM level.
 * Once expired, only a complete stop and fresh start may raise DISP again. */
int panel_guard_init(void);
void panel_guard_begin(void);
uint32_t panel_guard_now(void);
bool panel_guard_renew(uint32_t command_start);
bool panel_guard_expired(void);
bool panel_guard_visible(void);
int panel_guard_show(void);
void panel_guard_blank(void);
void panel_guard_end(void);

#endif
