#include <errno.h>
#include <string.h>
#include <zephyr/kernel.h>
#include <zephyr/settings/settings.h>
#ifdef CONFIG_SOC_NRF52840
#include <hal/nrf_power.h>
#endif
#include "bench_peripherals.h"
#include "motor_checkpoint.h"

BUILD_ASSERT(IS_ENABLED(CONFIG_SETTINGS_NVS), "The haptic interlock needs nonvolatile settings");

#define GO_KEY "haptic/go"
/* Format version, state byte, and its complement. */
static const uint8_t stopped_record[] = {1, 0x53, 0xac};
static const uint8_t pending_record[] = {1, 0x50, 0xaf};
static const struct gpio_dt_spec button = GPIO_DT_SPEC_GET(DT_ALIAS(sw0), gpios);

static bool record_matches(const uint8_t *expected)
{
    uint8_t value[sizeof(stopped_record) + 1];
    ssize_t size = settings_load_one(GO_KEY, value, sizeof(value));
    return size == sizeof(stopped_record) && memcmp(value, expected, sizeof(stopped_record)) == 0;
}

int motor_checkpoint_store(bool stopped)
{
    const uint8_t *record = stopped ? stopped_record : pending_record;
    int err = settings_save_one(GO_KEY, record, sizeof(stopped_record));
    if (err) { return err; }
    return record_matches(record) ? 0 : -EIO;
}

static bool wait_button(const struct gpio_dt_spec *warning, uint32_t generation,
                        int level, int stable_ms, int64_t deadline)
{
    int64_t since = -1;
    for (int64_t now = k_uptime_get(); now < deadline; now = k_uptime_get()) {
        int pressed = gpio_pin_get_dt(&button);
        if (pressed < 0 || gpio_pin_get_dt(warning) != 0 ||
            motor_warning_generation() != generation) {
            return false;
        }
        if (pressed != level) {
            since = -1;
        } else if (since < 0) {
            since = now;
        } else if (now - since >= stable_ms) {
            return true;
        }
        k_msleep(25);
    }
    return false;
}

bool motor_checkpoint_ready(const struct gpio_dt_spec *warning)
{
    if (settings_subsys_init() != 0) { return false; }
    if (record_matches(stopped_record)) { return true; }

    /* U5 has no readable power-on witness while its gate is closed. Only an
     * operator who has discharged the shared rail may commission an unknown
     * record. Ordinary taps, a switch stuck low and a warm reset cannot do it. */
#ifdef CONFIG_SOC_NRF52840
    if (nrf_power_resetreas_get(NRF_POWER) != 0) { return false; }
#endif
    uint32_t generation = motor_warning_generation();
    if (!gpio_is_ready_dt(&button) || gpio_pin_configure_dt(&button, GPIO_INPUT) != 0 ||
        gpio_pin_get_dt(&button) != 1 || gpio_pin_get_dt(warning) != 0) {
        return false;
    }
    int64_t deadline = k_uptime_get() + 10000;
    return wait_button(warning, generation, 0, 100, deadline) &&
           wait_button(warning, generation, 1, 3000, deadline) &&
           wait_button(warning, generation, 0, 100, deadline) &&
           motor_checkpoint_store(true) == 0;
}
