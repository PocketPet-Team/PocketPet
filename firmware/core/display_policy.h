#ifndef POCKETPET_DISPLAY_POLICY_H
#define POCKETPET_DISPLAY_POLICY_H

#include <stdbool.h>
#include <stdint.h>

/* The latest visible frame. A button changes the expression even at max mood. */
struct display_frame {
    uint8_t mood;
    bool alternate;
    uint8_t pose;
    uint8_t food_marks;
};

struct display_cache {
    struct display_frame shown;
    bool valid;
};

/* Only call display_commit after the sink accepted the complete frame.
 * Panel VCOM servicing is independent of pixel updates. */
bool display_needs_write(const struct display_cache *cache, struct display_frame frame,
                         bool retain);
void display_commit(struct display_cache *cache, struct display_frame frame);

#endif
