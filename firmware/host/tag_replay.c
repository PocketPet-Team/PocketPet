#include "tag.h"
#include "tag_queue.h"

#include <stdio.h>
#include <stdlib.h>

#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, "line %d: %s\n", __LINE__, #expr); return false; \
} } while (0)

static bool separation(bool timer_first)
{
    struct tag tag;
    const struct adv_policy_config adv = {32, 1600, 100};
    const struct sync_policy_config sync = {30};
    CHECK(tag_init(&tag, &adv, &sync, 0));
    tag_dispatch(&tag, TAG_CONNECTED, 0, false);
    tag_dispatch(&tag, TAG_SUBSCRIBED, 1, true);
    tag_dispatch(&tag, TAG_DISCONNECTED, 10, false);
    struct tag_actions action = tag_dispatch(&tag, TAG_CAN_ADVERTISE, 10, false);
    CHECK(action.advertising.start && action.advertising.interval_units == 32);
    CHECK(action.advertising.switch_deadline_ms == 110);
    CHECK(!tag_dispatch(&tag, TAG_UPDATE_DUE, 20, false).send_state);
    CHECK(!tag_dispatch(&tag, TAG_UPDATE_DUE, 30, false).send_state);
    CHECK(tag_dispatch(&tag, TAG_FIND, 40, false).feedback == PET_ACTION_NONE);

    if (timer_first) {
        action = tag_dispatch(&tag, TAG_SWITCH_TIMER, 110, false);
        CHECK(action.advertising.start && action.advertising.interval_units == 1600);
        CHECK(tag.advertising.phase == ADV_PHASE_SLOW);
        tag_dispatch(&tag, TAG_CONNECTED, 110, false);
    } else {
        action = tag_dispatch(&tag, TAG_CONNECTED, 110, false);
        CHECK(action.advertising.cancel_switch_timer);
        CHECK(!tag_dispatch(&tag, TAG_SWITCH_TIMER, 110, false).advertising.start);
    }
    CHECK(tag.pet.connected && tag.advertising.phase == ADV_PHASE_STOPPED);
    CHECK(tag.pet.routine_sync_pending);
    action = tag_dispatch(&tag, TAG_SUBSCRIBED, 115, true);
    CHECK(action.send_state && action.sync.flushed_updates == 2);
    CHECK(!tag_dispatch(&tag, TAG_SUBSCRIBED, 116, true).send_state);

    action = tag_dispatch(&tag, TAG_UPDATE_DUE, 120, true);
    CHECK(!action.send_state && action.sync.hold_deadline_ms == 150);
    action = tag_dispatch(&tag, TAG_FIND, 121, true);
    CHECK(action.feedback == PET_ACTION_START_HAPTIC && action.send_state);
    CHECK(action.sync.cancel_hold_timer && action.sync.flushed_updates == 1);
    CHECK(!tag_dispatch(&tag, TAG_HOLD_TIMER, 150, true).send_state);

    tag_dispatch(&tag, TAG_UNSUBSCRIBED, 151, false);
    CHECK(!tag_dispatch(&tag, TAG_UPDATE_DUE, 152, false).send_state);
    action = tag_dispatch(&tag, TAG_SUBSCRIBED, 153, true);
    CHECK(action.send_state && action.sync.flushed_updates == 1);
    CHECK(!action.sync.arm_hold_timer);
    CHECK(!tag_dispatch(&tag, TAG_HOLD_TIMER, 182, true).send_state);
    tag_dispatch(&tag, TAG_DISCONNECTED_PENDING, 190, false);
    tag_dispatch(&tag, TAG_CONNECTED, 200, false);
    CHECK(tag_dispatch(&tag, TAG_SUBSCRIBED, 201, true).send_state);
    CHECK(!tag_dispatch(&tag, TAG_SUBSCRIBED, 202, true).send_state);
    return true;
}

/* The stack restores a bonded phone's subscription before it reports the link,
 * so the two events arrive in reverse. Updates must flow all the same. */
static bool restored_subscription(uint32_t max_hold_ms)
{
    struct tag tag;
    const struct adv_policy_config adv = {32, 1600, 100};
    const struct sync_policy_config sync = {max_hold_ms};
    CHECK(tag_init(&tag, &adv, &sync, 0));
    tag_dispatch(&tag, TAG_CAN_ADVERTISE, 0, false);
    CHECK(!tag_dispatch(&tag, TAG_UPDATE_DUE, 5, false).send_state);
    CHECK(!tag_dispatch(&tag, TAG_SUBSCRIBED, 10, true).send_state);
    struct tag_actions action = tag_dispatch(&tag, TAG_CONNECTED, 11, true);
    CHECK(action.send_state && action.sync.flushed_updates == 1);
    CHECK(tag.pet.connected && tag.advertising.phase == ADV_PHASE_STOPPED);
    CHECK(!tag_dispatch(&tag, TAG_SUBSCRIBED, 12, true).send_state);
    action = tag_dispatch(&tag, TAG_UPDATE_DUE, 20, true);
    CHECK(action.send_state == (max_hold_ms == 0));
    CHECK(action.sync.arm_hold_timer == (max_hold_ms != 0));
    return true;
}

static bool reconnect_when_full(void)
{
    struct tag_queue queue = {0};
    struct tag tag;
    struct adv_policy_config adv = {32, 1600, 100};
    struct sync_policy_config sync = {30};
    CHECK(tag_init(&tag, &adv, &sync, 0));
    for (int i = 0; i < TAG_QUEUE_NORMAL_LIMIT; ++i) {
        CHECK(tag_queue_push(&queue, TAG_BUTTON));
    }
    CHECK(!tag_queue_push(&queue, TAG_FIND));
    CHECK(tag_queue_push(&queue, TAG_CONNECTED));
    for (int i = 0; i < 100; ++i) {
        CHECK(tag_queue_push(&queue, TAG_SUBSCRIBED));
        CHECK(tag_queue_push(&queue, TAG_UNSUBSCRIBED));
    }
    CHECK(tag_queue_push(&queue, TAG_DISCONNECTED_PENDING));
    CHECK(tag_queue_push(&queue, TAG_DISCONNECTED));
    CHECK(tag_queue_push(&queue, TAG_CAN_ADVERTISE));
    CHECK(queue.count == TAG_QUEUE_NORMAL_LIMIT + 4);
    enum tag_event event;
    bool restarted = false;
    while (tag_queue_pop(&queue, &event)) {
        struct tag_actions actions = tag_dispatch(&tag, event, 10, false);
        restarted |= actions.advertising.start;
    }
    CHECK(!tag.pet.connected && restarted && tag.pet.routine_sync_pending);
    return true;
}

static bool release_when_full(void)
{
    struct tag_queue queue = {0};
    CHECK(tag_queue_push(&queue, TAG_TOUCH_DOWN));
    for (int i = 1; i < TAG_QUEUE_NORMAL_LIMIT; ++i) {
        CHECK(tag_queue_push(&queue, TAG_UPDATE_DUE));
    }
    CHECK(tag_queue_push(&queue, TAG_CONNECTED));
    CHECK(tag_queue_push(&queue, TAG_SUBSCRIBED));
    CHECK(tag_queue_push(&queue, TAG_DISCONNECTED));
    CHECK(tag_queue_push(&queue, TAG_CAN_ADVERTISE));
    for (int i = 0; i < 2; ++i) {
        CHECK(tag_queue_push(&queue, TAG_SWITCH_TIMER));
        CHECK(tag_queue_push(&queue, TAG_HOLD_TIMER));
    }
    CHECK(tag_queue_push(&queue, TAG_LOCAL_MEAL));
    CHECK(queue.count == sizeof(queue.events) / sizeof(queue.events[0]));
    CHECK(!tag_queue_push(&queue, TAG_TOUCH_DOWN));
    CHECK(!tag_queue_push(&queue, TAG_LOCAL_MEAL));
    enum tag_event event;
    unsigned int switches = 0, flushes = 0;
    while (tag_queue_pop(&queue, &event)) {
        switches += event == TAG_SWITCH_TIMER;
        flushes += event == TAG_HOLD_TIMER;
    }
    CHECK(switches == 1 && flushes == 1);
    return true;
}

/* A battery warning voids the Finds accepted before it. Everything else in
 * the queue keeps its place and order, and a held press keeps its release. */
static bool finds_discarded(void)
{
    struct tag_queue queue = {0};
    const enum tag_event queued[] = {TAG_FIND, TAG_TOUCH_DOWN, TAG_FIND, TAG_CONNECTED, TAG_FIND};
    for (size_t i = 0; i < sizeof(queued) / sizeof(queued[0]); ++i) {
        CHECK(tag_queue_push(&queue, queued[i]));
    }
    tag_queue_discard_finds(&queue);
    CHECK(queue.count == 2 && queue.button_release_reserved);
    CHECK(tag_queue_push(&queue, TAG_FIND));
    const enum tag_event expected[] = {TAG_TOUCH_DOWN, TAG_CONNECTED, TAG_FIND};
    enum tag_event event;
    for (size_t i = 0; i < sizeof(expected) / sizeof(expected[0]); ++i) {
        CHECK(tag_queue_pop(&queue, &event) && event == expected[i]);
    }
    CHECK(!tag_queue_pop(&queue, &event));
    tag_queue_discard_finds(&queue);
    CHECK(queue.count == 0);
    return true;
}

int main(void)
{
    if (!separation(false) || !separation(true) || !reconnect_when_full() || !release_when_full() ||
        !finds_discarded() || !restored_subscription(0) || !restored_subscription(30)) {
        return EXIT_FAILURE;
    }
    puts("Both reconnect/timer orderings passed, including resubscription and Find.");
    return EXIT_SUCCESS;
}
