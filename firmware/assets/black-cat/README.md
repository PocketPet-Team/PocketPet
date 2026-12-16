# Inky, the PocketPet black cat

Inky watches with one ear turned out and the tip of her tail curled. She presses her cheek into a short pet, checks both directions when the tag moves, and folds her tail over her nose when she sleeps. Her bright eyes, whiskers and paw seams use the light pixels of the monochrome screen.

[Watch all sixteen clips](motion-reel.gif) · [See the pose sheet](field-guide.png) · [Open the native-size clips](previews)

## Gestures and cues

| Input or state | Motion |
| --- | --- |
| Content, hungry, asleep | A slow blink, a sniff to one side, or a tuck into a sleeping loaf |
| Button down, short release | Ears lift on the first frame of attention. Petting closes the eyes and draws the cheek toward the hand. |
| Eating, already full | A small fish approaches the muzzle and breaks into crumbs. A full cat sits back and pats her belly. |
| Exploring, playing | A low sideways stalk ends in a glance over the shoulder. A deeper crouch leads into a pounce and a soft landing. |
| Nearby Find, low voltage, reunion | A call with sound lines, a lowered tail beside a battery icon, or a raised paw with a musical note |
| Care variations | Knead on alternating short presses, wash a cheek on alternating entries to content, stretch on motion waking a sleeping cat, or peek from a box on alternating play gestures |

The companion firmware selects all sixteen clips on a 144 × 168 panel. A new interaction can interrupt a clip immediately. The three device cues share the same screen with the care phases. See the [firmware build and replay instructions](../../README.md#inky-on-the-memory-lcd).

## Pixel format and timing

The compact revA LS013B7DH05 has 144 columns and 168 rows in its native orientation. The master artwork is a 64 × 48 one-bit cell. Each master pixel covers 2 × 2 panel pixels. The sprite occupies columns 8–135 and rows 28–123, between the existing food marks and mood bar. The 128 × 128 virtual test panel has different geometry. [SHARP panel dimensions, table 3-1](https://cdn-shop.adafruit.com/product-files/3502/Data%20sheet.pdf#page=9)

- **Atlas**. Each row in [atlas.png](atlas.png) is one clip. Read cells from left to right using the durations in [atlas.json](atlas.json). Blank trailing cells are padding. The separate [effects strip](effects.png) has named 16 × 16 cells for the heart, fish, sound lines and other marks.
- **Cadence**. Draw the first pose on the input edge. Each score runs once, then holds its final frame. A zero duration means hold until the next cue. A new interaction can start immediately. The overview GIF adds a viewing pause and repeats. The individual GIFs play once and include sample food and mood indicators.
- **Display buffer**. Rows use 18 bytes, with the left pixel in bit zero and dark ink represented by a cleared bit, matching the existing panel buffer. Every draw replaces the entire sprite window, including its white space. The caller can reuse its 3,024-byte framebuffer. All tile and score data are constant. Drawing requires no heap or second framebuffer.
- **Footprint**. The 16 clips contain 64 timed poses, including 62 distinct images. A standalone Cortex-M4 Thumb object built with Clang `-Oz` had 15,680 bytes of read-only data and 192 bytes of code. The final linked firmware size depends on the board build.

## Use the C renderer

Compile [inky.c](inky.c) alongside the application with [inky.h](inky.h) and the generated [tile data](inky_data.inc) in the same directory. Use a 144 × 168 buffer, such as the following one owned by a display worker.

```c
#include <string.h>
#include "inky.h"

static uint8_t pixels[INKY_PANEL_BYTES];

/* At boot, before drawing the status indicators. */
void init_image(void)
{
    memset(pixels, 0xff, sizeof(pixels));
}

/* The display worker flushes pixels to the sink after this call. */
uint16_t draw_petting(uint32_t elapsed_since_release_ms)
{
    return inky_draw(pixels, INKY_PETTED, elapsed_since_release_ms);
}
```

After a successful flush, schedule one wake if the return value is positive. Supply elapsed time from the start of the current cue on each call so a late wake skips expired poses. Clear the old animation deadline when switching cues. A returned zero means the rendered pose should be displayed and held. For an immediate resting pose, pass `UINT32_MAX`. Keep frame changes visible to the panel write cache when a care phase stays constant across several poses. Maintain the panel driver's VCOM and retention-refresh duties independently. Keep animation selection, timing and haptics matched across RQ4 experiments.

## Edit and verify

Edit [art.py](art.py) for silhouettes and effects and [clips.py](clips.py) for the timing, gaze, posture and props. Python 3.11 or newer and Pillow generate the exports. Verification also needs a C11 compiler on macOS or Linux. Run these commands from this directory with uv.

```sh
uv run --no-project --python 3.13 --with Pillow==13.0.0 python build_art.py
uv run --no-project --python 3.13 --with Pillow==13.0.0 python verify.py
```

The verifier compiles the same C renderer used for embedding, then checks every beat against the PNG atlas and native GIF. It checks start and end timestamps, indefinite holds, invalid inputs and every byte outside the sprite window. Target assembly orientation, contrast in ambient light, visible reaction latency and battery-input charge require a physical tag.
