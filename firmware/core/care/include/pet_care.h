#ifndef POCKETPET_CARE_H
#define POCKETPET_CARE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum { CARE_BYTES = 14, CARE_CHECKPOINT_BYTES = 8, FEED_BYTES = 5, CARE_START_FULLNESS = 50 };
enum care_power { CARE_POWER_UNKNOWN, CARE_POWER_NORMAL, CARE_POWER_LOW };
enum meal_result { MEAL_NONE, MEAL_ATE, MEAL_FULL };
enum feed_status { FEED_NEW, FEED_REPLAY, FEED_OUT_OF_ORDER };
enum care_phase {
    CARE_CONTENT, CARE_HUNGRY, CARE_ASLEEP, CARE_ATTENTIVE, CARE_PETTED,
    CARE_EATING, CARE_FULL, CARE_EXPLORING, CARE_PLAYING,
};

struct care_rules {
    uint32_t digestion_ms, nap_ms, reaction_ms, motion_cooldown_ms, tilt_window_ms;
    uint16_t hold_ms, tilt_threshold;
    uint8_t portion, hungry_at;
};

struct care_value {
    uint32_t sequence;
    uint8_t mood;
    uint8_t fullness;
    uint8_t result;
    uint8_t phase;
    uint32_t revision;
    uint8_t power;
};

struct pet_care {
    struct care_value value;
    uint64_t digestion_ms;
    uint64_t last_activity_ms, reaction_end_ms, last_tilt_ms, motion_allowed_ms;
    int8_t tilt_side;
    bool held;
};

void care_init(struct pet_care *pet, uint64_t now_ms);
/* Four food marks on the monochrome panel. A partial portion stays visible. */
static inline uint8_t care_food_marks(uint8_t fullness) { return (fullness + 24U) / 25U; }
/* Compute fullness without waking periodically or discarding a fractional period. */
struct care_value care_read(const struct pet_care *pet, uint64_t now_ms, const struct care_rules *rules);
/* Next visible state/fullness change. Zero means no outstanding deadline. */
uint64_t care_deadline(const struct pet_care *pet, uint64_t now_ms, const struct care_rules *rules);
void care_touch(struct pet_care *pet, uint64_t now_ms);
void care_pet(struct pet_care *pet, uint64_t now_ms, const struct care_rules *rules);
void care_local_feed(struct pet_care *pet, uint64_t now_ms, const struct care_rules *rules);
enum care_gesture { CARE_NO_GESTURE, CARE_TAP, CARE_HOLD };
struct care_button {
    uint64_t down_ms, up_ms;
    bool down, releasing;
};
struct care_button_edges {
    enum care_gesture released;
    bool touched;
};
/* Finish a stable release before accepting a later press, even when the
 * debounce worker was busy at the deadline. Bounce keeps the first down edge. */
enum care_gesture care_button_finish(struct care_button *button, uint64_t now_ms,
                                    uint16_t debounce_ms, uint16_t hold_ms);
struct care_button_edges care_button_edge(struct care_button *button, bool level, uint64_t now_ms,
                                          uint16_t debounce_ms, uint16_t hold_ms);
bool care_motion(struct pet_care *pet, int16_t x, int16_t y, int16_t z,
                 uint64_t now_ms, const struct care_rules *rules);
enum feed_status care_sequence(uint32_t previous, uint32_t requested);
enum feed_status care_feed(struct pet_care *pet, uint32_t sequence, uint64_t now_ms,
                           const struct care_rules *rules);
void care_encode(uint8_t out[CARE_BYTES], const struct care_value *value);
/* Assign a revision only for a new snapshot. Unsigned rollover is intentional. */
bool care_publish(struct care_value *current, struct care_value next);
bool care_restore(struct pet_care *pet, const uint8_t *checkpoint, size_t len);
bool care_decode(struct care_value *value, const uint8_t *bytes, size_t len);
bool feed_decode(uint32_t *sequence, const uint8_t *bytes, size_t len);

#endif
