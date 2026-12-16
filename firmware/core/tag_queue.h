#ifndef POCKETPET_TAG_QUEUE_H
#define POCKETPET_TAG_QUEUE_H

#include <stddef.h>
#include "tag.h"

enum { TAG_QUEUE_NORMAL_LIMIT = 16, TAG_QUEUE_RESERVED_CLASSES = 6 };

/* Four link transitions and the two one-shot timers must survive a full queue.
 * An admitted physical press also reserves its release. */
struct tag_queue {
    enum tag_event events[TAG_QUEUE_NORMAL_LIMIT + TAG_QUEUE_RESERVED_CLASSES + 1];
    size_t count;
    bool button_release_reserved;
};

bool tag_queue_push(struct tag_queue *queue, enum tag_event event);
bool tag_queue_pop(struct tag_queue *queue, enum tag_event *event);
void tag_queue_discard_finds(struct tag_queue *queue);

#endif
