#include "replay.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>

extern const struct replay_schedule trial_schedule;

int main(void)
{
    struct replay_cursor cursor;
    struct replay_edge edge;
    if (!replay_init(&cursor, &trial_schedule)) {
        fputs("Invalid pulse timing\n", stderr);
        return EXIT_FAILURE;
    }
    puts("time_ms,high");
    while (replay_next(&cursor, &edge)) {
        printf("%" PRIu32 ",%d\n", edge.at_ms, edge.high);
    }
    return EXIT_SUCCESS;
}
