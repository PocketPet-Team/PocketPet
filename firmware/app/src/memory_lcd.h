#ifndef POCKETPET_MEMORY_LCD_H
#define POCKETPET_MEMORY_LCD_H

#include <stdint.h>
#include <stdbool.h>
struct k_work;

/*
 * Serial link to a SHARP Memory LCD wired for serial COM inversion (EXTMODE
 * low), selected by the pocketpet,sharp-memory-lcd compatible. One thread owns
 * the bus. It sends a polarity command on a fixed schedule and fits each
 * pixel transfer between two of them, so a frame never delays a polarity
 * change.
 *
 * Each call blocks until the panel has the data. Call from one thread at a time.
 */

/* Clear the powered panel and start inversion. A revoked supply ends bus
 * traffic at a transaction boundary, including during retention. A COM fault submits
 * fault_work so a static frame can also be shut down and restored. */
int memory_lcd_start(struct k_work *fault_work, bool (*power_revoked)(void));

/* A failed COM retry needs a controlled stop, even with no pending frame. */
bool memory_lcd_faulted(void);

/* Send a whole frame: one bit per pixel, rows from the top, bit 0 leftmost,
 * a set bit white. Fails with -ENOTCONN unless the link is started. */
int memory_lcd_write(const uint8_t *pixels);

/* Clear the pixel memory and stop COM inversion. The bus stays idle from then
 * on, so the panel supply can be switched off. */
int memory_lcd_stop(void);

#endif
