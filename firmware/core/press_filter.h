#ifndef POCKETPET_PRESS_FILTER_H
#define POCKETPET_PRESS_FILTER_H

#include <stdbool.h>
#include <stdint.h>

/*
 * Reports a button press on its first edge, so the reaction is not delayed by
 * a debounce wait. Bounce after a press and after its release is ignored: a
 * press counts only if the contact had been open for settle_ms.
 */
struct press_filter {
    int64_t changed_ms;
    bool down;
    /* False until the first change, which has no bounce before it. */
    bool started;
};

/* Call on every edge of either polarity with the level read at that moment.
 * Returns true for a new press. */
bool press_filter_edge(struct press_filter *filter, bool level, int64_t now_ms,
                       uint32_t settle_ms);

#endif
