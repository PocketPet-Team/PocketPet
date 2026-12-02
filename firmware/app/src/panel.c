#include <string.h>
#include <zephyr/drivers/display.h>

#include "panel.h"
#include "pet_care.h"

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

static uint8_t pixels[HEIGHT * (WIDTH / 8)];
static struct display_cache cache;
static struct display_frame frame;

static void fill_rect(unsigned x, unsigned y, unsigned w, unsigned h)
{
    for (unsigned row = y; row < y + h; ++row) {
        for (unsigned col = x; col < x + w; ++col) {
            pixels[row * (WIDTH / 8) + col / 8] &= ~(1U << (col % 8));
        }
    }
}

static void draw_face(uint8_t pose)
{
    unsigned eye_height = frame.alternate ? 1 : HEIGHT / 8;
    unsigned eye_x = WIDTH / 4;
    unsigned eye_y = HEIGHT / 3;
    switch (pose) {
    case CARE_ASLEEP:
    case CARE_PETTED:
        eye_height = 1;
        if (pose == CARE_PETTED) {
            fill_rect(WIDTH / 2, HEIGHT / 2, WIDTH / 8, 1);
        }
        break;
    case CARE_EATING:
        eye_y = HEIGHT / 2;
        fill_rect(WIDTH / 2 - WIDTH / 16, 5 * HEIGHT / 8, WIDTH / 8, HEIGHT / 8);
        break;
    case CARE_FULL:
        eye_x = WIDTH / 8;
        eye_height = 1;
        break;
    case CARE_EXPLORING:
        eye_x = 3 * WIDTH / 8;
        break;
    case CARE_PLAYING:
        fill_rect(WIDTH / 2, HEIGHT / 2, WIDTH / 4, HEIGHT / 8);
        eye_y = HEIGHT / 4;
        break;
    case CARE_ATTENTIVE:
        eye_height = HEIGHT / 4;
        break;
    case CARE_HUNGRY:
        fill_rect(WIDTH / 2 - WIDTH / 16, HEIGHT / 2, WIDTH / 8, HEIGHT / 8);
        break;
    default: break;
    }
    fill_rect(eye_x, eye_y, WIDTH / 8, eye_height);
    fill_rect(eye_x + 3 * WIDTH / 8, eye_y, WIDTH / 8, eye_height);
}

static int write_with_indicators(uint8_t mood, uint8_t food_marks)
{
    const struct device *panel = DEVICE_DT_GET(PANEL);
    if (!device_is_ready(panel)) {
        return -ENODEV;
    }
    for (unsigned i = 0; i < food_marks; ++i) {
        fill_rect(WIDTH / 8 + i * (WIDTH / 8), HEIGHT / 8, WIDTH / 16, 1);
    }
    fill_rect(WIDTH / 8, 3 * HEIGHT / 4, (3 * WIDTH / 4) * mood / 100, HEIGHT / 8);
    const struct display_buffer_descriptor desc = {
        .buf_size = sizeof(pixels), .width = WIDTH, .height = HEIGHT, .pitch = WIDTH,
    };
    return display_write(panel, 0, 0, &desc, pixels);
}

#ifdef CONFIG_POCKETPET_INKY
BUILD_ASSERT(WIDTH == INKY_PANEL_WIDTH && HEIGHT == INKY_PANEL_HEIGHT);
int panel_inky(uint8_t mood, uint8_t fullness, enum inky_clip clip, uint32_t elapsed_ms)
{
    memset(pixels, 0xff, sizeof(pixels));
    int delay = inky_draw(pixels, clip, elapsed_ms);
    cache.valid = false;
    int err = write_with_indicators(mood, care_food_marks(fullness));
    return err ? err : delay;
}
#endif

static int present(uint8_t mood, bool button, uint8_t pose, uint8_t food_marks)
{
    frame.mood = mood;
    frame.pose = pose;
    frame.food_marks = food_marks;
    if (button) {
        frame.alternate = !frame.alternate;
    }
    if (!display_needs_write(&cache, frame, IS_ENABLED(CONFIG_POCKETPET_DISPLAY_RETAIN))) {
        return 0;
    }

    memset(pixels, 0xff, sizeof(pixels));
    draw_face(pose);
    int err = write_with_indicators(mood, food_marks);
    if (!err) {
        display_commit(&cache, frame);
    } else {
        /* A partial bus write can also corrupt the previously cached frame. */
        cache.valid = false;
    }
    return err;
}

int panel_present(uint8_t mood, bool button)
{
    return present(mood, button, 0, 0);
}

int panel_companion(uint8_t mood, uint8_t fullness, uint8_t phase)
{
    frame.alternate = false;
    return present(mood, false, phase, care_food_marks(fullness));
}
