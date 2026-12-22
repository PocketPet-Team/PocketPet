#include "press_filter.h"

#include <stdio.h>
#include <stdlib.h>

#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, "line %d: %s\n", __LINE__, #expr); return EXIT_FAILURE; \
} } while (0)

enum { SETTLE_MS = 50 };

int main(void)
{
    struct press_filter filter = {0};
    /* The first edge acts at once, and the bounce after it does not. */
    CHECK(press_filter_edge(&filter, true, 10, SETTLE_MS));
    CHECK(!press_filter_edge(&filter, false, 11, SETTLE_MS));
    CHECK(!press_filter_edge(&filter, true, 12, SETTLE_MS));

    /* Releasing a long hold bounces well after the press. */
    CHECK(!press_filter_edge(&filter, false, 900, SETTLE_MS));
    CHECK(!press_filter_edge(&filter, true, 901, SETTLE_MS));
    CHECK(!press_filter_edge(&filter, false, 903, SETTLE_MS));

    /* The next press needs a settled release, counted from the last bounce. */
    CHECK(press_filter_edge(&filter, true, 903 + SETTLE_MS, SETTLE_MS));

    /* An interrupt can read the level after the contact has bounced back. */
    CHECK(!press_filter_edge(&filter, true, 1500, SETTLE_MS));
    CHECK(!press_filter_edge(&filter, false, 1501, SETTLE_MS));
    CHECK(!press_filter_edge(&filter, true, 1502, SETTLE_MS));
    CHECK(!press_filter_edge(&filter, false, 1503, SETTLE_MS));
    CHECK(!press_filter_edge(&filter, false, 2000, SETTLE_MS));
    CHECK(press_filter_edge(&filter, true, 2001, SETTLE_MS));

    /* A button held since boot reports only its release. */
    filter = (struct press_filter){0};
    CHECK(!press_filter_edge(&filter, false, 5, SETTLE_MS));
    CHECK(press_filter_edge(&filter, true, 6, SETTLE_MS));
    return EXIT_SUCCESS;
}
