#include "pet_care.h"
#include <stdio.h>
#include <stdlib.h>

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "line %d: %s\n", __LINE__, #expr); exit(1); } } while (0)

static const struct care_rules rules = {
    .digestion_ms = 1000, .nap_ms = 200, .reaction_ms = 30, .hold_ms = 800,
    .motion_cooldown_ms = 100, .tilt_window_ms = 60, .tilt_threshold = 512,
    .portion = 25, .hungry_at = 25,
};

static void rest_and_gestures(void)
{
    struct pet_care pet;
    care_init(&pet, 0);
    CHECK(care_read(&pet, 0, &rules).phase == CARE_CONTENT);
    CHECK(care_deadline(&pet, 0, &rules) == 200);
    CHECK(care_read(&pet, 199, &rules).phase == CARE_CONTENT);
    CHECK(care_read(&pet, 200, &rules).phase == CARE_ASLEEP);
    care_touch(&pet, 201);
    CHECK(care_read(&pet, 201, &rules).phase == CARE_ATTENTIVE);
    CHECK(!care_motion(&pet, 900, 0, 0, 202, &rules));
    struct care_button sw = {0};
    CHECK(care_button_edge(&sw, true, 0, 50, 800).touched);
    care_button_edge(&sw, false, 2, 50, 800);
    CHECK(!care_button_edge(&sw, true, 4, 50, 800).touched);
    care_button_edge(&sw, false, 799, 50, 800);
    CHECK(care_button_finish(&sw, 848, 50, 800) == CARE_NO_GESTURE);
    struct care_button_edges next = care_button_edge(&sw, true, 850, 50, 800);
    CHECK(next.released == CARE_TAP && next.touched);
    care_button_edge(&sw, false, 1650, 50, 800);
    CHECK(care_button_finish(&sw, 1700, 50, 800) == CARE_HOLD);
    CHECK(care_button_finish(&sw, 1800, 50, 800) == CARE_NO_GESTURE);
    care_pet(&pet, 210, &rules);
    CHECK(care_read(&pet, 239, &rules).phase == CARE_PETTED);
    CHECK(care_read(&pet, 240, &rules).phase == CARE_CONTENT);
    CHECK(care_deadline(&pet, 240, &rules) == 410);
    CHECK(care_read(&pet, 24999, &rules).phase == CARE_ASLEEP);
    CHECK(care_read(&pet, 25000, &rules).phase == CARE_HUNGRY);
    CHECK(care_read(&pet, 50000, &rules).fullness == 0);
    CHECK(care_deadline(&pet, 50000, &rules) == 0);
}

static void motion(void)
{
    struct pet_care pet;
    care_init(&pet, 0);
    CHECK(care_motion(&pet, 700, 2, 3, 201, &rules));
    CHECK(care_read(&pet, 201, &rules).phase == CARE_EXPLORING);
    CHECK(!care_motion(&pet, -700, 0, 999, 210, &rules)); /* Z dominates. */
    CHECK(care_motion(&pet, -700, 0, 600, 261, &rules)); /* Inclusive tilt window. */
    CHECK(care_read(&pet, 261, &rules).phase == CARE_PLAYING);
    CHECK(!care_motion(&pet, 700, 0, 0, 270, &rules));
    CHECK(care_read(&pet, 291, &rules).phase == CARE_CONTENT);
    CHECK(care_motion(&pet, -700, 0, 0, 400, &rules));
    CHECK(care_read(&pet, 400, &rules).phase == CARE_EXPLORING);
    care_local_feed(&pet, 401, &rules);
    CHECK(!care_motion(&pet, 700, 0, 0, 402, &rules));
    CHECK(care_read(&pet, 402, &rules).phase == CARE_EATING);
}

static void meals_and_recovery(void)
{
    struct pet_care pet;
    care_init(&pet, 10);
    CHECK(care_feed(&pet, 1, 1009, &rules) == FEED_NEW);
    CHECK(pet.value.fullness == 75 && pet.value.result == MEAL_ATE);
    CHECK(care_read(&pet, 1010, &rules).fullness == 74);
    CHECK(care_feed(&pet, 1, 1010, &rules) == FEED_REPLAY);
    CHECK(care_feed(&pet, 3, 1010, &rules) == FEED_OUT_OF_ORDER);
    care_local_feed(&pet, 1011, &rules);
    CHECK(pet.value.fullness == 99 && pet.value.sequence == 1);
    CHECK(care_feed(&pet, 2, 1012, &rules) == FEED_NEW && pet.value.fullness == 100);
    CHECK(care_feed(&pet, 3, 1013, &rules) == FEED_NEW && pet.value.result == MEAL_FULL);
    CHECK(care_read(&pet, 1014, &rules).phase == CARE_FULL);
    struct care_value published = {0};
    CHECK(care_publish(&published, care_read(&pet, 1014, &rules)) && published.revision == 1);
    CHECK(!care_publish(&published, care_read(&pet, 1015, &rules)));
    uint8_t bytes[CARE_BYTES];
    care_encode(bytes, &published);
    care_init(&pet, 0);
    CHECK(care_restore(&pet, bytes, CARE_CHECKPOINT_BYTES));
    CHECK(pet.value.sequence == 3 && pet.value.fullness == 100 && pet.value.revision == 0);
    CHECK(care_read(&pet, 0, &rules).phase == CARE_CONTENT);
    CHECK(care_feed(&pet, 3, 1, &rules) == FEED_REPLAY);
    CHECK(care_sequence(UINT32_MAX, 1) == FEED_NEW && care_sequence(0, 0) == FEED_OUT_OF_ORDER);
    bytes[2] = 101;
    CHECK(!care_restore(&pet, bytes, CARE_CHECKPOINT_BYTES));
    CHECK(!care_restore(&pet, bytes, CARE_CHECKPOINT_BYTES - 1));
}

int main(void)
{
    rest_and_gestures();
    motion();
    meals_and_recovery();
    return 0;
}
