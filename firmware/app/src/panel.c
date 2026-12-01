#include <string.h>
#include <zephyr/drivers/display.h>

#include "panel.h"

/* The physical overlay supplies the panel and the driver-owned VCOM source.
 * The test overlay builds the identical path with a dummy controller. */
#define PANEL DT_ALIAS(pocketpet_panel)
#define WIDTH DT_PROP(PANEL, width)
#define HEIGHT DT_PROP(PANEL, height)
BUILD_ASSERT(WIDTH >= 16 && WIDTH % 8 == 0 && HEIGHT >= 8);
#if DT_NODE_HAS_COMPAT(PANEL, sharp_ls0xx)
BUILD_ASSERT(DT_PROP(PANEL, serial_vcom_inversion) || DT_NODE_HAS_PROP(PANEL, extcomin_gpios),
             "Configure continuous VCOM inversion on the panel");
#endif

static uint8_t pixels[HEIGHT][WIDTH / 8];
static struct display_cache cache;
static struct display_frame frame;

static void fill_rect(unsigned x, unsigned y, unsigned w, unsigned h)
{
    for (unsigned row = y; row < y + h; ++row) {
        for (unsigned col = x; col < x + w; ++col) {
            pixels[row][col / 8] &= ~(1U << (col % 8));
        }
    }
}

int panel_present(uint8_t mood, bool button)
{
    frame.mood = mood;
    if (button) {
        frame.alternate = !frame.alternate;
    }
    if (!display_needs_write(&cache, frame, IS_ENABLED(CONFIG_POCKETPET_DISPLAY_RETAIN))) {
        return 0;
    }

    const struct device *panel = DEVICE_DT_GET(PANEL);
    if (!device_is_ready(panel)) {
        return -ENODEV;
    }

    memset(pixels, 0xff, sizeof(pixels));
    unsigned eye_height = frame.alternate ? 1 : HEIGHT / 8;
    fill_rect(WIDTH / 4, HEIGHT / 3, WIDTH / 8, eye_height);
    fill_rect(5 * WIDTH / 8, HEIGHT / 3, WIDTH / 8, eye_height);
    fill_rect(WIDTH / 8, 3 * HEIGHT / 4, (3 * WIDTH / 4) * mood / 100, HEIGHT / 8);
    const struct display_buffer_descriptor desc = {
        .buf_size = sizeof(pixels), .width = WIDTH, .height = HEIGHT, .pitch = WIDTH,
    };
    int err = display_write(panel, 0, 0, &desc, pixels);
    if (!err) {
        display_commit(&cache, frame);
    } else {
        /* A partial bus write can also corrupt the previously cached frame. */
        cache.valid = false;
    }
    return err;
}
