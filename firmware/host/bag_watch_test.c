#include "bag_watch.h"
#include <stdio.h>
#include <string.h>

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "line %d: %s\n", __LINE__, #expr); return 1; } } while (0)

int main(void)
{
    struct bag_watch bag = {0};
    const uint8_t start[] = {1, 5, 0x42, 0, 0, 0};
    const uint8_t next[] = {1, 3, 0x43, 0, 0, 0};
    const uint8_t stop[] = {1, 0, 0x42, 0, 0, 0};
    const uint8_t bad[][6] = {{2, 5, 1}, {1, 61, 1}, {1, 5, 0}};
    for (unsigned i = 0; i < sizeof(bad) / sizeof(bad[0]); ++i) {
        CHECK(!bag_watch_command(&bag, bad[i], sizeof(bad[i]), 0));
    }
    CHECK(!bag_watch_command(&bag, start, sizeof(start) - 1, 0));
    CHECK(!bag_watch_motion(&bag, 0, 150, 1500));
    CHECK(bag_watch_command(&bag, start, sizeof(start), 0));
    CHECK(!bag_watch_command(&bag, next, sizeof(next), 1));
    CHECK(!bag_watch_motion(&bag, 4900, 150, 1500));
    CHECK(bag_watch_command(&bag, start, sizeof(start), 6000));
    CHECK(!bag_watch_settle(&bag, 9899));

    /* A late timer cannot erase the first input after the quiet boundary. */
    CHECK(bag_watch_motion(&bag, 9900, 150, 1500) && bag.phase == BAG_WATCHING);
    CHECK(!bag_watch_motion(&bag, 9920, 150, 1500));
    CHECK(!bag_watch_motion(&bag, 12000, 150, 1500));
    CHECK(!bag_watch_motion(&bag, 12149, 150, 1500));
    CHECK(bag_watch_motion(&bag, 12150, 150, 1500) && bag.phase == BAG_MOVED);
    CHECK(!bag_watch_settle(&bag, 14000));
    CHECK(!bag_watch_motion(&bag, 14100, 150, 1500));
    CHECK(bag_watch_command(&bag, start, sizeof(start), 14200) && bag.phase == BAG_MOVED);

    uint8_t bytes[BAG_STATUS_BYTES];
    const uint8_t moved[] = {1, BAG_MOVED, 5, 0x42, 0, 0, 0};
    bag_watch_encode(&bag, bytes);
    CHECK(memcmp(bytes, moved, sizeof(bytes)) == 0);
    CHECK(bag_watch_command(&bag, next, sizeof(next), 15000));
    CHECK(!bag_watch_command(&bag, stop, sizeof(stop), 15001));
    CHECK(bag_watch_settle(&bag, 18000));
    CHECK(!bag_watch_motion(&bag, 18001, 150, 1500));
    CHECK(bag_watch_motion(&bag, 19501, 150, 1500));
    CHECK(bag_watch_command(&bag, start, sizeof(start), 21000));
    CHECK(bag_watch_command(&bag, stop, sizeof(stop), 21001));
    CHECK(bag_watch_command(&bag, stop, sizeof(stop), 21002));
    CHECK(!bag_watch_settle(&bag, 90000) && bag.phase == BAG_OFF && !bag.session);

    CHECK(bag_watch_command(&bag, start, sizeof(start), 91000));
    bag_watch_mask_motor(&bag, 93000);
    CHECK(!bag_watch_settle(&bag, 97999));
    CHECK(bag_watch_settle(&bag, 98000));
    CHECK(!bag_watch_motion(&bag, 98100, 150, 1500));
    bag_watch_mask_motor(&bag, 98500);
    CHECK(!bag_watch_motion(&bag, 98600, 150, 1500));
    CHECK(bag_watch_motion(&bag, 98800, 150, 1500));

    /* The first event has expired, but the second can still confirm the lift. */
    CHECK(bag_watch_command(&bag, next, sizeof(next), 99000));
    CHECK(bag_watch_settle(&bag, 102000));
    CHECK(!bag_watch_motion(&bag, 102000, 150, 1500));
    CHECK(!bag_watch_motion(&bag, 102100, 150, 1500));
    CHECK(bag_watch_motion(&bag, 103550, 150, 1500));

    /* With a narrow window, the qualifying timestamp can be in the middle. */
    CHECK(bag_watch_command(&bag, start, sizeof(start), 104000));
    CHECK(bag_watch_settle(&bag, 109000));
    CHECK(!bag_watch_motion(&bag, 109000, 100, 100));
    CHECK(!bag_watch_motion(&bag, 109020, 100, 100));
    CHECK(!bag_watch_motion(&bag, 109090, 100, 100));
    CHECK(!bag_watch_motion(&bag, 109110, 100, 100));
    CHECK(bag_watch_motion(&bag, 109120, 100, 100));
    return 0;
}
