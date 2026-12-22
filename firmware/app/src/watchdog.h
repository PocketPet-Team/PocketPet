#ifndef POCKETPET_WATCHDOG_H
#define POCKETPET_WATCHDOG_H

/* Restart the tag if its system workqueue stops running. Returns 0 or a
 * negative errno. Does nothing without CONFIG_POCKETPET_WATCHDOG. */
#ifdef CONFIG_POCKETPET_WATCHDOG
int watchdog_start(void);
#else
static inline int watchdog_start(void) { return 0; }
#endif

#endif
