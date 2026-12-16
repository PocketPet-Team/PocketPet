#ifndef POCKETPET_RIG_REPLAY_H
#define POCKETPET_RIG_REPLAY_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

struct replay_schedule {
    uint32_t duration_ms;
    uint32_t pulse_ms;
    size_t count;
    const uint32_t *starts_ms;
};

struct replay_cursor {
    const struct replay_schedule *schedule;
    size_t pulse;
    bool rising;
};

struct replay_edge {
    uint32_t at_ms;
    bool high;
};

/* The schedule and its timestamps must remain valid throughout replay. */
bool replay_init(struct replay_cursor *cursor, const struct replay_schedule *schedule);
bool replay_next(struct replay_cursor *cursor, struct replay_edge *edge);

#endif
