#ifndef POCKETPET_TAG_QUEUE_H
#define POCKETPET_TAG_QUEUE_H

#include <stddef.h>
#include "tag.h"

enum { TAG_QUEUE_NORMAL_LIMIT = 16 };

/* Admission reserves one entry for each link transition class when the
 * normal FIFO fills. The adapter serializes push and pop, including in ISRs. */
struct tag_queue {
    enum tag_event events[TAG_QUEUE_NORMAL_LIMIT + 4];
    size_t count;
};

bool tag_queue_push(struct tag_queue *queue, enum tag_event event);
bool tag_queue_pop(struct tag_queue *queue, enum tag_event *event);

#endif
