#ifndef POCKETPET_INKY_VIEW_H
#define POCKETPET_INKY_VIEW_H

#include "pet_care.h"

/* Snapshot refreshes never replay a pose. An accepted interaction can replay
 * the same phase, including a second meal while the first is still on screen. */
enum inky_input {
    INKY_SNAPSHOT, INKY_ACTION, INKY_FIND_ACCEPTED, INKY_PEER_RETURNED, INKY_PEER_LOST
};

void inky_view_update(struct care_value value, enum inky_input input);

#endif
