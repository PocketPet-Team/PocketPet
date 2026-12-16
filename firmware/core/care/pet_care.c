#include "pet_care.h"
#include <stdlib.h>
#include <string.h>

static uint32_t read_u32(const uint8_t *bytes)
{
    return bytes[0] | (uint32_t)bytes[1] << 8 | (uint32_t)bytes[2] << 16 |
           (uint32_t)bytes[3] << 24;
}

void care_init(struct pet_care *pet, uint64_t now_ms)
{
    *pet = (struct pet_care){
        .value = {.mood = 100, .fullness = CARE_START_FULLNESS},
        .digestion_ms = now_ms, .last_activity_ms = now_ms,
    };
}

struct care_value care_read(const struct pet_care *pet, uint64_t now_ms, const struct care_rules *rules)
{
    struct care_value value = pet->value;
    uint32_t period_ms = rules->digestion_ms;
    if (period_ms && now_ms >= pet->digestion_ms) {
        uint64_t points = (now_ms - pet->digestion_ms) / period_ms;
        value.fullness = points >= value.fullness ? 0 : value.fullness - (uint8_t)points;
    }
    if (pet->held) {
        value.phase = CARE_ATTENTIVE;
    } else if (now_ms >= pet->reaction_end_ms) {
        if (value.fullness <= rules->hungry_at) {
            value.phase = CARE_HUNGRY;
        } else if (now_ms - pet->last_activity_ms >= rules->nap_ms) {
            value.phase = CARE_ASLEEP;
        } else {
            value.phase = CARE_CONTENT;
        }
    }
    return value;
}

uint64_t care_deadline(const struct pet_care *pet, uint64_t now_ms, const struct care_rules *rules)
{
    struct care_value value = care_read(pet, now_ms, rules);
    uint64_t next = 0;
    if (rules->digestion_ms && value.fullness) {
        uint64_t elapsed = now_ms - pet->digestion_ms;
        next = now_ms + rules->digestion_ms - elapsed % rules->digestion_ms;
    }
    if (!pet->held) {
        uint64_t phase_end = pet->reaction_end_ms;
        if (phase_end <= now_ms && value.phase == CARE_CONTENT) {
            phase_end = pet->last_activity_ms + rules->nap_ms;
        }
        if (phase_end > now_ms && (!next || phase_end < next)) {
            next = phase_end;
        }
    }
    return next;
}

static void react(struct pet_care *pet, enum care_phase phase, uint64_t now_ms,
                  const struct care_rules *rules)
{
    pet->value.phase = phase;
    pet->last_activity_ms = now_ms;
    pet->reaction_end_ms = now_ms + rules->reaction_ms;
}

void care_touch(struct pet_care *pet, uint64_t now_ms)
{
    pet->held = true;
    pet->last_activity_ms = now_ms;
}

enum care_gesture care_button_finish(struct care_button *button, uint64_t now_ms,
                                    uint16_t debounce_ms, uint16_t hold_ms)
{
    if (!button->releasing || now_ms - button->up_ms < debounce_ms) {
        return CARE_NO_GESTURE;
    }
    button->releasing = false;
    button->down = false;
    return button->up_ms - button->down_ms >= hold_ms ? CARE_HOLD : CARE_TAP;
}

struct care_button_edges care_button_edge(struct care_button *button, bool level, uint64_t now_ms,
                                          uint16_t debounce_ms, uint16_t hold_ms)
{
    struct care_button_edges result = {
        .released = care_button_finish(button, now_ms, debounce_ms, hold_ms),
    };
    if (level) {
        if (!button->down) {
            button->down = true;
            button->down_ms = now_ms;
            result.touched = true;
        }
        button->releasing = false;
    } else if (button->down && !button->releasing) {
        button->releasing = true;
        button->up_ms = now_ms;
    }
    return result;
}

void care_pet(struct pet_care *pet, uint64_t now_ms, const struct care_rules *rules)
{
    pet->held = false;
    react(pet, CARE_PETTED, now_ms, rules);
}

bool care_motion(struct pet_care *pet, int16_t x, int16_t y, int16_t z,
                 uint64_t now_ms, const struct care_rules *rules)
{
    if (pet->held || (now_ms < pet->reaction_end_ms &&
        pet->value.phase != CARE_EXPLORING && pet->value.phase != CARE_PLAYING)) {
        return false;
    }
    int side = 0;
    if (abs((int)x) >= rules->tilt_threshold && abs((int)x) > abs((int)y) &&
        abs((int)x) > abs((int)z)) {
        side = x > 0 ? 1 : -1;
    }
    bool rock = side && pet->tilt_side == -side && now_ms - pet->last_tilt_ms <= rules->tilt_window_ms;
    if (side) {
        pet->tilt_side = (int8_t)side;
        pet->last_tilt_ms = now_ms;
    }
    if (now_ms < pet->motion_allowed_ms && !(rock && pet->value.phase == CARE_EXPLORING)) {
        return false;
    }
    react(pet, rock ? CARE_PLAYING : CARE_EXPLORING, now_ms, rules);
    pet->motion_allowed_ms = now_ms + rules->motion_cooldown_ms;
    return true;
}

enum feed_status care_sequence(uint32_t previous, uint32_t requested)
{
    if (requested == 0) {
        return FEED_OUT_OF_ORDER;
    }
    if (previous == requested) {
        return FEED_REPLAY;
    }
    uint32_t next = previous == UINT32_MAX ? 1 : previous + 1;
    return requested == next ? FEED_NEW : FEED_OUT_OF_ORDER;
}

void care_local_feed(struct pet_care *pet, uint64_t now_ms, const struct care_rules *rules)
{
    uint32_t period_ms = rules->digestion_ms;
    struct care_value value = care_read(pet, now_ms, rules);
    bool full = value.fullness == 100;
    unsigned int total = value.fullness + rules->portion;
    value.fullness = total > 100 ? 100 : (uint8_t)total;
    pet->value = value;
    pet->held = false;
    react(pet, full ? CARE_FULL : CARE_EATING, now_ms, rules);
    if (period_ms && now_ms >= pet->digestion_ms) {
        pet->digestion_ms += (now_ms - pet->digestion_ms) / period_ms * period_ms;
    }
}

enum feed_status care_feed(struct pet_care *pet, uint32_t sequence, uint64_t now_ms,
                           const struct care_rules *rules)
{
    enum feed_status status = care_sequence(pet->value.sequence, sequence);
    if (status == FEED_NEW) {
        care_local_feed(pet, now_ms, rules);
        pet->value.sequence = sequence;
        pet->value.result = pet->value.phase == CARE_FULL ? MEAL_FULL : MEAL_ATE;
    }
    return status;
}

void care_encode(uint8_t out[CARE_BYTES], const struct care_value *value)
{
    out[0] = 1;
    out[1] = value->mood;
    out[2] = value->fullness;
    out[3] = value->result;
    for (size_t i = 0; i < 4; ++i) {
        out[4 + i] = (uint8_t)(value->sequence >> (8 * i));
        out[9 + i] = (uint8_t)(value->revision >> (8 * i));
    }
    out[8] = value->phase;
    out[13] = value->power;
}

bool care_decode(struct care_value *value, const uint8_t *bytes, size_t len)
{
    if (len != CARE_BYTES || bytes[0] != 1 || bytes[1] > 100 || bytes[2] > 100 ||
        bytes[3] > MEAL_FULL || bytes[8] > CARE_PLAYING || bytes[13] > CARE_POWER_LOW) {
        return false;
    }
    uint32_t sequence = read_u32(bytes + 4);
    if ((sequence == 0) != (bytes[3] == MEAL_NONE)) {
        return false;
    }
    *value = (struct care_value){
        sequence, bytes[1], bytes[2], bytes[3], bytes[8], read_u32(bytes + 9), bytes[13],
    };
    return true;
}

bool care_publish(struct care_value *current, struct care_value next)
{
    if (current->phase == next.phase && current->mood == next.mood &&
        current->fullness == next.fullness && current->sequence == next.sequence &&
        current->result == next.result && current->power == next.power) {
        return false;
    }
    next.revision = current->revision + 1;
    *current = next;
    return true;
}

bool care_restore(struct pet_care *pet, const uint8_t *checkpoint, size_t len)
{
    if (len != CARE_CHECKPOINT_BYTES) { return false; }
    uint8_t bytes[CARE_BYTES] = {0};
    memcpy(bytes, checkpoint, len);
    return care_decode(&pet->value, bytes, sizeof(bytes));
}

bool feed_decode(uint32_t *sequence, const uint8_t *bytes, size_t len)
{
    if (len != FEED_BYTES || bytes[0] != 1) {
        return false;
    }
    *sequence = read_u32(bytes + 1);
    return *sequence != 0;
}
