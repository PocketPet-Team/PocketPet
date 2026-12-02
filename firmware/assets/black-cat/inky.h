#ifndef POCKETPET_INKY_H
#define POCKETPET_INKY_H

#include <stdint.h>

enum inky_clip {
    INKY_CONTENT, INKY_HUNGRY, INKY_ASLEEP, INKY_ATTENTIVE, INKY_PETTED, INKY_EATING,
    INKY_FULL, INKY_EXPLORING, INKY_PLAYING, INKY_FIND, INKY_LOW_POWER, INKY_REUNION,
    INKY_KNEAD, INKY_GROOM, INKY_STRETCH, INKY_PEEK, INKY_CLIP_COUNT
};

enum {
    INKY_PANEL_WIDTH = 144, INKY_PANEL_HEIGHT = 168,
    INKY_PANEL_BYTES = INKY_PANEL_WIDTH / 8 * INKY_PANEL_HEIGHT
};

/* Paint the complete sprite window in an existing revA framebuffer.
 * The return value is the delay to the next frame. Zero means hold.
 * Pass elapsed_ms = UINT32_MAX for the settled pose without motion.
 * An unknown clip or null framebuffer does nothing and returns zero. */
uint16_t inky_draw(uint8_t panel[INKY_PANEL_BYTES], enum inky_clip clip, uint32_t elapsed_ms);

#endif
