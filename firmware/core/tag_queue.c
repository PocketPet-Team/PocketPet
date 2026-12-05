#include "tag_queue.h"

#include <string.h>

static int reserved_class(enum tag_event event)
{
    switch (event) {
    case TAG_CONNECTED:
    case TAG_CAN_ADVERTISE:
    case TAG_SWITCH_TIMER:
    case TAG_HOLD_TIMER:
        return event;
    case TAG_DISCONNECTED:
    case TAG_DISCONNECTED_PENDING:
        return TAG_DISCONNECTED;
    case TAG_SUBSCRIBED:
    case TAG_UNSUBSCRIBED:
        return TAG_SUBSCRIBED;
    default:
        return -1;
    }
}

static void remove_at(struct tag_queue *queue, size_t index)
{
    --queue->count;
    memmove(&queue->events[index], &queue->events[index + 1],
            (queue->count - index) * sizeof(queue->events[0]));
}

void tag_queue_discard_finds(struct tag_queue *queue)
{
    size_t kept = 0;
    for (size_t i = 0; i < queue->count; ++i) {
        if (queue->events[i] != TAG_FIND) {
            queue->events[kept++] = queue->events[i];
        }
    }
    queue->count = kept;
}

bool tag_queue_push(struct tag_queue *queue, enum tag_event event)
{
    /* A displayed press must always get its matching tap or hold, even if
     * Bluetooth and timers fill the queue between the two physical edges. */
    bool release = queue->button_release_reserved && (event == TAG_BUTTON || event == TAG_LOCAL_MEAL);
    if (event == TAG_TOUCH_DOWN && queue->button_release_reserved) {
        return false;
    }
    if (queue->count >= TAG_QUEUE_NORMAL_LIMIT && !release) {
        const int transition = reserved_class(event);
        if (transition < 0) {
            return false;
        }
        /* The latest transition goes after intervening events. Once normal
         * slots fill, each class can add at most one further entry. */
        for (size_t i = queue->count; i > 0; --i) {
            if (reserved_class(queue->events[i - 1]) == transition) {
                if (queue->events[i - 1] == TAG_DISCONNECTED_PENDING) {
                    event = TAG_DISCONNECTED_PENDING;
                }
                remove_at(queue, i - 1);
                break;
            }
        }
    }
    if (release) { queue->button_release_reserved = false; }
    if (event == TAG_TOUCH_DOWN) { queue->button_release_reserved = true; }
    queue->events[queue->count++] = event;
    return true;
}

bool tag_queue_pop(struct tag_queue *queue, enum tag_event *event)
{
    if (queue->count == 0) {
        return false;
    }
    *event = queue->events[0];
    remove_at(queue, 0);
    return true;
}
