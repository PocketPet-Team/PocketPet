#include "replay.h"

bool replay_init(struct replay_cursor *cursor, const struct replay_schedule *schedule)
{
    if (!cursor || !schedule || !schedule->duration_ms || !schedule->pulse_ms ||
        (schedule->count && !schedule->starts_ms)) {
        return false;
    }

    uint32_t last_end = 0;
    for (size_t i = 0; i < schedule->count; i++) {
        uint32_t start = schedule->starts_ms[i];
        if (start >= schedule->duration_ms || schedule->pulse_ms > schedule->duration_ms - start ||
            (i > 0 && start <= last_end)) {
            return false;
        }
        last_end = start + schedule->pulse_ms;
    }
    *cursor = (struct replay_cursor){ .schedule = schedule, .rising = true };
    return true;
}

bool replay_next(struct replay_cursor *cursor, struct replay_edge *edge)
{
    if (cursor->pulse == cursor->schedule->count) {
        return false;
    }
    edge->at_ms = cursor->schedule->starts_ms[cursor->pulse];
    edge->high = cursor->rising;
    if (!cursor->rising) {
        edge->at_ms += cursor->schedule->pulse_ms;
        cursor->pulse++;
    }
    cursor->rising = !cursor->rising;
    return true;
}
