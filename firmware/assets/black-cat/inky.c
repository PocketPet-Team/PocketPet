#include "inky.h"
#include <stddef.h>
#include "inky_data.inc"

/* Each logical pixel occupies two adjacent horizontal bits on two rows. */
static const uint8_t double_bits[16] = {
    0x00, 0x03, 0x0c, 0x0f, 0x30, 0x33, 0x3c, 0x3f,
    0xc0, 0xc3, 0xcc, 0xcf, 0xf0, 0xf3, 0xfc, 0xff
};

uint16_t inky_draw(uint8_t panel[INKY_PANEL_BYTES], enum inky_clip clip, uint32_t elapsed_ms)
{
    if (!panel || (unsigned)clip >= INKY_CLIP_COUNT) {
        return 0;
    }
    const struct inky_beat *beat = &inky_score[inky_start[clip]];
    while (beat->duration && elapsed_ms >= beat->duration) {
        elapsed_ms -= beat->duration;
        ++beat;
    }

    const size_t stride = INKY_PANEL_WIDTH / 8;
    for (size_t y = 0; y < 48; ++y) {
        /* (8, 28) leaves the existing food marks and mood bar intact. */
        uint8_t *dst = panel + (28 + 2 * y) * stride + 1;
        for (size_t x = 0; x < 8; ++x) {
            unsigned tile = inky_frames[beat->frame][(y / 8) * 8 + x];
            uint8_t row = inky_tiles[tile][y % 8];
            dst[0] = dst[stride] = double_bits[row & 15];
            dst[1] = dst[stride + 1] = double_bits[row >> 4];
            dst += 2;
        }
    }
    return beat->duration ? (uint16_t)(beat->duration - elapsed_ms) : 0;
}
