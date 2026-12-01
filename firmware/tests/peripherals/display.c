#include <string.h>
#include <zephyr/drivers/display.h>
#include "panel.h"

#define PANEL DT_ALIAS(pocketpet_panel)
#define WIDTH DT_PROP(PANEL, width)
#define HEIGHT DT_PROP(PANEL, height)
static uint8_t visible[WIDTH / 8 * HEIGHT];
static unsigned writes;
static bool fail_next;

static int accept_frame(const struct device *dev, uint16_t x, uint16_t y,
                        const struct display_buffer_descriptor *desc, const void *buf)
{
    ARG_UNUSED(dev);
    if (x || y || desc->width != WIDTH || desc->height != HEIGHT || desc->pitch != WIDTH ||
        desc->buf_size != sizeof(visible)) {
        return -EINVAL;
    }
    ++writes;
    if (fail_next) {
        fail_next = false;
        memset(visible, 0, sizeof(visible));
        return -EIO;
    }
    memcpy(visible, buf, sizeof(visible));
    return 0;
}

static DEVICE_API(display, recording_api) = {.write = accept_frame};
DEVICE_DT_DEFINE(PANEL, NULL, NULL, NULL, NULL, POST_KERNEL, 80, &recording_api);

bool fixture_check_panel(void)
{
    uint8_t rest[sizeof(visible)], pressed[sizeof(visible)];
    if (panel_present(100, false)) {
        return false;
    }
    memcpy(rest, visible, sizeof(rest));
    if (panel_present(100, false) || writes != (IS_ENABLED(CONFIG_POCKETPET_DISPLAY_RETAIN) ? 1U : 2U)) {
        return false;
    }
    if (panel_present(100, true) || memcmp(visible, rest, sizeof(rest)) == 0) {
        return false;
    }
    memcpy(pressed, visible, sizeof(pressed));
    fail_next = true;
    return panel_present(50, false) == -EIO && panel_present(100, false) == 0 &&
           memcmp(visible, pressed, sizeof(pressed)) == 0;
}
