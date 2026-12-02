#ifndef POCKETPET_TAG_QUEUE_H
#define POCKETPET_TAG_QUEUE_H

#include <stddef.h>
#include "tag.h"

enum { TAG_QUEUE_NORMAL_LIMIT = 16 };

/* Reserve one entry per link transition class and one release for an admitted
 * physical press. The adapter serializes push and pop, including in ISRs. */
struct tag_queue {
    enum tag_event events[TAG_QUEUE_NORMAL_LIMIT + 4 + 1];
    size_t count;
    bool button_release_reserved;
};

bool tag_queue_push(struct tag_queue *queue, enum tag_event event);
bool tag_queue_pop(struct tag_queue *queue, enum tag_event *event);

#endif
