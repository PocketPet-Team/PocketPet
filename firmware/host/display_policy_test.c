#include "display_policy.h"
#include <stdio.h>
#include <stdlib.h>

static int replay(bool retain)
{
    struct display_cache cache = {0};
    const struct display_frame frames[] = {
        {.mood = 100}, {.mood = 100}, {.mood = 100, .alternate = true},
        {.mood = 100, .alternate = true}, {.mood = 99, .alternate = true}, {.mood = 99, .alternate = true}
    };
    int writes = 0;
    for (size_t i = 0; i < sizeof(frames) / sizeof(frames[0]); ++i) {
        if (display_needs_write(&cache, frames[i], retain)) {
            ++writes;
            display_commit(&cache, frames[i]);
        }
        if (!cache.valid || cache.shown.mood != frames[i].mood ||
            cache.shown.alternate != frames[i].alternate) {
            return -1;
        }
    }
    return writes;
}

int main(void)
{
    if (replay(false) != 6 || replay(true) != 3) {
        fputs("Display policies differ in visible frame or write count\n", stderr);
        return EXIT_FAILURE;
    }
    return EXIT_SUCCESS;
}
