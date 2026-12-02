#ifndef POCKETPET_BAG_WATCH_H
#define POCKETPET_BAG_WATCH_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum bag_phase { BAG_OFF, BAG_SETTLING, BAG_WATCHING, BAG_MOVED };
enum { BAG_COMMAND_BYTES = 6, BAG_STATUS_BYTES = 7, BAG_MAX_QUIET_S = 60 };
/* Covers the configurable minimum gap (up to 1000 ms) at millisecond resolution. */
enum { BAG_MOTION_HISTORY_MS = 1024 };

struct bag_watch {
    enum bag_phase phase;
    uint32_t session;
    uint8_t quiet_s;
    uint64_t quiet_until_ms;
    uint64_t first_motion_ms, last_motion_ms;
    uint8_t motion_times[BAG_MOTION_HISTORY_MS / 8];
    bool confirming;
};

/* A nonzero quiet interval starts a session. Zero stops the matching one. */
bool bag_watch_command(struct bag_watch *bag, const uint8_t *bytes, size_t length, uint64_t now);
bool bag_watch_settle(struct bag_watch *bag, uint64_t now);
/* Each call represents a distinct, sensor-qualified activity sample. */
bool bag_watch_motion(struct bag_watch *bag, uint64_t now, uint16_t min_gap_ms, uint16_t window_ms);
void bag_watch_mask_motor(struct bag_watch *bag, uint64_t until_ms);
void bag_watch_encode(const struct bag_watch *bag, uint8_t out[BAG_STATUS_BYTES]);

#endif
