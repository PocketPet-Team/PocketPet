#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>

#include "inky_view.h"
#include "panel.h"

LOG_MODULE_REGISTER(inky_view, LOG_LEVEL_WRN);

/* Owned by the system workqueue after the synchronous boot image. */
static struct care_value latest;
static enum inky_clip base, visible;
static bool ready, knead_next, groom_next, peek_next;
static int64_t started_at, overlay_end, next_at;
static unsigned retries;
static int32_t passkey = INKY_NO_PASSKEY;
static void frame_due(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(frame_timer, frame_due);

static enum inky_clip alternating(bool *use_variant, enum inky_clip normal, enum inky_clip variant)
{
    enum inky_clip chosen = *use_variant ? variant : normal;
    *use_variant = !*use_variant;
    return chosen;
}

static enum inky_clip care_clip(uint8_t phase)
{
    switch (phase) {
    case CARE_CONTENT:   return alternating(&groom_next, INKY_CONTENT, INKY_GROOM);
    case CARE_HUNGRY:    return INKY_HUNGRY;
    case CARE_ASLEEP:    return INKY_ASLEEP;
    case CARE_ATTENTIVE: return INKY_ATTENTIVE;
    case CARE_PETTED:    return alternating(&knead_next, INKY_PETTED, INKY_KNEAD);
    case CARE_EATING:    return INKY_EATING;
    case CARE_FULL:      return INKY_FULL;
    case CARE_EXPLORING: return ready && latest.phase == CARE_ASLEEP ? INKY_STRETCH : INKY_EXPLORING;
    case CARE_PLAYING:   return alternating(&peek_next, INKY_PLAYING, INKY_PEEK);
    default:             return INKY_CONTENT;
    }
}

static void render(int64_t now)
{
    if (overlay_end && now >= overlay_end) {
        overlay_end = 0;
        visible = base;
        /* Restore the current care pose already settled after transient feedback. */
        started_at = -1;
    }
    uint32_t elapsed = started_at < 0 ? UINT32_MAX : MIN(now - started_at, UINT32_MAX);
    int delay = passkey == INKY_NO_PASSKEY ?
        panel_inky(latest.mood, latest.fullness, visible, elapsed) : panel_passkey((uint32_t)passkey);
    next_at = 0;
    if (delay < 0) {
        if (retries < 3) {
            next_at = now + (50U << retries++);
        } else {
            if (retries == 3) {
                LOG_WRN("Panel write failed after three retries (%d)", delay);
                ++retries;
            }
            /* An unchanged pose may last indefinitely. Restore its pixels
             * after a bus outage without continuing to wake at frame rate. */
            next_at = now + 30000;
        }
    } else {
        retries = 0;
        if (delay) {
            next_at = now + delay;
        }
        /* A held frame needs no timer here: the panel refreshes its own
         * static image (CONFIG_POCKETPET_PANEL_REFRESH_S). */
    }
    if (overlay_end && (!next_at || overlay_end < next_at)) {
        next_at = overlay_end;
    }
    if (next_at) {
        k_work_reschedule(&frame_timer, K_MSEC(MAX(0, next_at - k_uptime_get())));
    } else {
        k_work_cancel_delayable(&frame_timer);
    }
}

static void frame_due(struct k_work *work)
{
    ARG_UNUSED(work);
    int64_t now = k_uptime_get();
    if (next_at && now >= next_at) {
        render(now);
    } else if (next_at) {
        k_work_reschedule(&frame_timer, K_MSEC(next_at - now));
    }
}

void inky_view_update(struct care_value value, enum inky_input input)
{
    const int64_t now = k_uptime_get();
    bool new_pose = !ready || value.phase != latest.phase || input == INKY_ACTION;
    bool hud_changed = value.mood != latest.mood ||
                       care_food_marks(value.fullness) != care_food_marks(latest.fullness);
    if (new_pose) {
        base = care_clip(value.phase);
    }
    enum inky_clip chosen = base;
    bool restart = new_pose;
    if (value.power == CARE_POWER_LOW) {
        chosen = INKY_LOW_POWER;
        restart = false;
        overlay_end = 0;
    } else if (input == INKY_FIND_ACCEPTED ||
               (input == INKY_PEER_RETURNED && value.phase <= CARE_ASLEEP && visible != INKY_FIND)) {
        chosen = input == INKY_FIND_ACCEPTED ? INKY_FIND : INKY_REUNION;
        overlay_end = now + 900;
        restart = true;
    } else if (overlay_end > now && input != INKY_ACTION &&
               !(input == INKY_PEER_LOST && visible == INKY_REUNION)) {
        chosen = visible;
        restart = false;
    } else {
        overlay_end = 0;
    }
    restart = restart || !ready || chosen != visible;
    ready = true;
    latest = value;
    if (restart) {
        visible = chosen;
        started_at = now;
        retries = 0;
    }
    if (restart || hud_changed) {
        render(now);
    }
}

void inky_view_passkey(int32_t code)
{
    if (code == passkey) {
        return;
    }
    passkey = code;
    retries = 0;
    if (ready) {
        render(k_uptime_get());
    }
}
