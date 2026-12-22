#include "tag.h"

bool tag_init(struct tag *tag, const struct adv_policy_config *adv,
              const struct sync_policy_config *sync, uint64_t now_ms)
{
    pet_init(&tag->pet, now_ms);
    sync_policy_init(&tag->sync, sync, now_ms);
    return adv_policy_init(&tag->advertising, adv, now_ms);
}

struct tag_actions tag_dispatch(struct tag *tag, enum tag_event event,
                                uint64_t now_ms, bool can_notify)
{
    struct tag_actions actions = {0};
    bool subscribed = event == TAG_SUBSCRIBED;
    switch (event) {
    case TAG_TOUCH_DOWN:
    case TAG_LOCAL_MEAL:
    case TAG_COMPANION_RETURNED:
        /* The companion worker applies these to the care model. */
        break;
    case TAG_CAN_ADVERTISE:
        if (!tag->pet.connected) {
            adv_policy_step(&tag->advertising, ADV_EVENT_LINK_LOST, now_ms, &actions.advertising);
        }
        break;
    case TAG_SWITCH_TIMER:
        adv_policy_step(&tag->advertising, ADV_EVENT_SWITCH_TIMER, now_ms, &actions.advertising);
        break;
    case TAG_CONNECTED:
        pet_step(&tag->pet, PET_EVENT_LINK_CONNECTED, now_ms, &actions.feedback);
        adv_policy_step(&tag->advertising, ADV_EVENT_LINK_CONNECTED, now_ms, &actions.advertising);
        if (!can_notify) {
            break;
        }
        /* The stack restores a bonded phone's subscription before it reports
         * the connection, so TAG_SUBSCRIBED can precede this event. The phone
         * does not have to subscribe again, and no second event would follow. */
        subscribed = true;
        /* fall through */
    case TAG_SUBSCRIBED:
        if (tag->pet.connected) {
            sync_policy_step(&tag->sync, SYNC_EVENT_LINK_READY, now_ms, &actions.sync);
            /* The existing GATT subscription path sends the pending snapshot
             * immediately. Account for that transfer in both state machines. */
            if (can_notify && actions.sync.arm_hold_timer) {
                sync_policy_step(&tag->sync, SYNC_EVENT_RADIO_ACTIVE, now_ms, &actions.sync);
            }
        }
        break;
    case TAG_DISCONNECTED_PENDING:
        /* A notification still in flight may have been discarded by the stack. */
        tag->pet.routine_sync_pending = true;
        /* fall through */
    case TAG_DISCONNECTED:
        pet_step(&tag->pet, PET_EVENT_LINK_DISCONNECTED, now_ms, &actions.feedback);
        sync_policy_step(&tag->sync, SYNC_EVENT_LINK_LOST, now_ms, &actions.sync);
        break;
    case TAG_UNSUBSCRIBED:
        sync_policy_step(&tag->sync, SYNC_EVENT_LINK_LOST, now_ms, &actions.sync);
        break;
    case TAG_UPDATE_DUE:
        pet_step(&tag->pet, PET_EVENT_ROUTINE_SYNC_DUE, now_ms, &actions.feedback);
        sync_policy_step(&tag->sync, SYNC_EVENT_UPDATE, now_ms, &actions.sync);
        break;
    case TAG_HOLD_TIMER:
        sync_policy_step(&tag->sync, SYNC_EVENT_HOLD_TIMER, now_ms, &actions.sync);
        break;
    case TAG_BUTTON:
        pet_step(&tag->pet, PET_EVENT_BUTTON, now_ms, &actions.feedback);
        break;
    case TAG_FIND:
        pet_step(&tag->pet, PET_EVENT_FIND, now_ms, &actions.feedback);
        sync_policy_step(&tag->sync, SYNC_EVENT_RADIO_ACTIVE, now_ms, &actions.sync);
        break;
    }

    /* A pending snapshot can outlive a failed submission or a lost subscription. */
    if (can_notify && (actions.sync.flush ||
                       (subscribed && tag->sync.pending_updates == 0))) {
        enum pet_action transfer = PET_ACTION_NONE;
        pet_step(&tag->pet, PET_EVENT_FLUSH_ROUTINE_SYNC, now_ms, &transfer);
        actions.send_state = transfer == PET_ACTION_SEND_STATE;
    }
    return actions;
}
