#include "bag_watch.h"
#include <string.h>

bool bag_watch_command(struct bag_watch *bag, const uint8_t *bytes, size_t length, uint64_t now)
{
    if (length != BAG_COMMAND_BYTES || bytes[0] != 1 || bytes[1] > BAG_MAX_QUIET_S) {
        return false;
    }
    uint32_t session = bytes[2] | (uint32_t)bytes[3] << 8 |
                       (uint32_t)bytes[4] << 16 | (uint32_t)bytes[5] << 24;
    if (!session) {
        return false;
    }
    if (bytes[1] == 0) {
        if (bag->session && bag->session != session) {
            return false;
        }
        *bag = (struct bag_watch){0};
    } else if (session == bag->session) {
        return bytes[1] == bag->quiet_s;
    } else if (bag->phase == BAG_OFF || bag->phase == BAG_MOVED) {
        *bag = (struct bag_watch){
            .phase = BAG_SETTLING, .session = session, .quiet_s = bytes[1],
            .quiet_until_ms = now + bytes[1] * 1000U,
        };
    } else {
        return false;
    }
    return true;
}

bool bag_watch_settle(struct bag_watch *bag, uint64_t now)
{
    if (bag->phase != BAG_SETTLING || now < bag->quiet_until_ms) {
        return false;
    }
    bag->phase = BAG_WATCHING;
    return true;
}

static bool confirms_lift(struct bag_watch *bag, uint64_t now, uint16_t min_gap, uint16_t window)
{
    if (!min_gap || min_gap > BAG_MOTION_HISTORY_MS || min_gap > window) {
        return false;
    }
    if (!bag->confirming || now - bag->last_motion_ms > window) {
        memset(bag->motion_times, 0, sizeof(bag->motion_times));
        bag->first_motion_ms = now;
        bag->confirming = true;
    } else {
        /* The last timestamp is still in range. Discard expired samples until
         * the oldest remaining one can be tested against the minimum gap. */
        for (;;) {
            unsigned slot = bag->first_motion_ms % BAG_MOTION_HISTORY_MS;
            uint8_t mask = 1U << (slot % 8);
            if (now - bag->first_motion_ms <= window && (bag->motion_times[slot / 8] & mask)) {
                break;
            }
            bag->motion_times[slot / 8] &= ~mask;
            ++bag->first_motion_ms;
        }
        if (now - bag->first_motion_ms >= min_gap) {
            return true;
        }
    }
    /* Until a pair confirms, pending timestamps span less than min_gap and
     * cannot alias in this bitmap. No history of the full window is needed. */
    unsigned slot = now % BAG_MOTION_HISTORY_MS;
    bag->motion_times[slot / 8] |= 1U << (slot % 8);
    bag->last_motion_ms = now;
    return false;
}

bool bag_watch_motion(struct bag_watch *bag, uint64_t now, uint16_t min_gap_ms, uint16_t window_ms)
{
    bool changed = bag_watch_settle(bag, now);
    if (bag->phase == BAG_SETTLING) {
        bag->quiet_until_ms = now + bag->quiet_s * 1000U;
    } else if (bag->phase == BAG_WATCHING && confirms_lift(bag, now, min_gap_ms, window_ms)) {
        bag->phase = BAG_MOVED;
        return true;
    }
    return changed;
}

void bag_watch_mask_motor(struct bag_watch *bag, uint64_t until_ms)
{
    /* Inputs on opposite sides of a Find vibration cannot confirm a lift. */
    bag->confirming = false;
    if (bag->phase == BAG_SETTLING) {
        bag->quiet_until_ms = until_ms + bag->quiet_s * 1000U;
    }
}

void bag_watch_encode(const struct bag_watch *bag, uint8_t out[BAG_STATUS_BYTES])
{
    out[0] = 1;
    out[1] = (uint8_t)bag->phase;
    out[2] = bag->quiet_s;
    for (unsigned i = 0; i < 4; ++i) {
        out[3 + i] = (uint8_t)(bag->session >> (8 * i));
    }
}
