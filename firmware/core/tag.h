#ifndef POCKETPET_TAG_H
#define POCKETPET_TAG_H

#include "adv_policy.h"
#include "pet_state.h"
#include "sync_policy.h"

/* One queued input per stack, GPIO or timer callback. Recycling the connection
 * object is a separate input because the stack cannot advertise before then. */
enum tag_event {
    TAG_CAN_ADVERTISE, TAG_SWITCH_TIMER, TAG_CONNECTED, TAG_DISCONNECTED,
    TAG_SUBSCRIBED, TAG_UNSUBSCRIBED, TAG_UPDATE_DUE, TAG_HOLD_TIMER,
    TAG_BUTTON, TAG_FIND, TAG_DISCONNECTED_PENDING, TAG_TOUCH_DOWN, TAG_LOCAL_MEAL,
    TAG_COMPANION_RETURNED
};

struct tag {
    struct pet_state pet;
    struct adv_policy advertising;
    struct sync_policy sync;
};

struct tag_actions {
    struct adv_action advertising;
    struct sync_action sync;
    enum pet_action feedback;
    bool send_state;
};

bool tag_init(struct tag *tag, const struct adv_policy_config *adv,
              const struct sync_policy_config *sync, uint64_t now_ms);

/* Dispatch in queue order on one worker. Apply feedback before sending state.
 * can_notify also checks the live CCC flag in case the peer just left. */
struct tag_actions tag_dispatch(struct tag *tag, enum tag_event event,
                                uint64_t now_ms, bool can_notify);

#endif
