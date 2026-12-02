#include "display_policy.h"

bool display_needs_write(const struct display_cache *cache, struct display_frame frame,
                         bool retain)
{
    return !retain || !cache->valid || cache->shown.mood != frame.mood ||
           cache->shown.alternate != frame.alternate || cache->shown.pose != frame.pose ||
           cache->shown.food_marks != frame.food_marks;
}

void display_commit(struct display_cache *cache, struct display_frame frame)
{
    cache->shown = frame;
    cache->valid = true;
}
