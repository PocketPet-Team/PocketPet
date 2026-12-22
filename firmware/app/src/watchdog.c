#include <errno.h>
#include <zephyr/device.h>
#include <zephyr/drivers/watchdog.h>
#include <zephyr/kernel.h>

#include "watchdog.h"

/* Startup can wait ten seconds each for the haptic and pairing gestures, so
 * the limit leaves room for both. Feeding from the workqueue that runs the
 * pet, the motor and the display makes a hang in any of them visible. */
#define LIMIT_MS (60 * MSEC_PER_SEC)
#define FEED_PERIOD K_SECONDS(20)

static const struct device *const wdt = DEVICE_DT_GET(DT_ALIAS(watchdog0));
static int channel;
static void feed(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(feed_work, feed);

static void feed(struct k_work *work)
{
    ARG_UNUSED(work);
    (void)wdt_feed(wdt, channel);
    k_work_reschedule(&feed_work, FEED_PERIOD);
}

int watchdog_start(void)
{
    if (!device_is_ready(wdt)) {
        return -ENODEV;
    }
    const struct wdt_timeout_cfg config = {.window.max = LIMIT_MS, .flags = WDT_FLAG_RESET_SOC};
    channel = wdt_install_timeout(wdt, &config);
    if (channel < 0) {
        return channel;
    }
    int err = wdt_setup(wdt, WDT_OPT_PAUSE_HALTED_BY_DBG);
    if (!err) {
        k_work_reschedule(&feed_work, K_NO_WAIT);
    }
    return err;
}
