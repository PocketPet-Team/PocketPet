#ifndef POCKETPET_PAIRING_H
#define POCKETPET_PAIRING_H

#include <stdbool.h>

/*
 * Who may pair with the daily companion, and how long a stranger may hold its
 * only connection. A new phone can pair for a short time after a press on the
 * tag's button. With a panel it also has to enter the code the tag shows.
 */

/* Start watching a button that is already down at power-up. Call before the
 * haptic gate starts: its own recovery gesture can take ten seconds. */
void pairing_watch_boot_button(void);

/* Wait while that button stays down. True once it has been down for ten
 * seconds since the watch began, without a release. */
bool pairing_clear_requested(void);

/* Call once the stored bonds are loaded, before advertising. Clearing
 * forgets the paired phone and lets a new one pair right away. */
int pairing_start(bool clear);

/* A press on the tag's button opens the time window for pairing. */
void pairing_button_pressed(void);

#endif
