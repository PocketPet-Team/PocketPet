#include "press_filter.h"

bool press_filter_edge(struct press_filter *filter, bool level, int64_t now_ms,
                       uint32_t settle_ms)
{
    /* The contact bounced back before the level was read, so nothing changed. */
    if (level == filter->down) {
        return false;
    }
    const bool settled = !filter->started || now_ms - filter->changed_ms >= settle_ms;
    *filter = (struct press_filter){.changed_ms = now_ms, .down = level, .started = true};
    return level && settled;
}
