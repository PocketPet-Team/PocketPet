#include <zephyr/drivers/gpio/gpio_emul.h>
#include <zephyr/kernel.h>
#include <zephyr/shell/shell.h>
#include <zephyr/shell/shell_dummy.h>
#include <string.h>
#include <zephyr/sys/printk.h>
#include "bench_peripherals.h"

void fixture_motion_event(void);
unsigned fixture_samples(void);
bool fixture_sensor_active(void);
bool fixture_playing(void);
bool fixture_check_panel(void);

#define CHECK(expr) do { if (!(expr)) { printk("FAIL: %s\n", #expr); return 1; } } while (0)

int main(void)
{
    CHECK(motion_init() == 0 && fixture_sensor_active());
    const struct gpio_dt_spec input = GPIO_DT_SPEC_GET(DT_ALIAS(pocketpet_wake), gpios);
    if (!IS_ENABLED(CONFIG_POCKETPET_MOTION_POLL)) {
        k_msleep(2 * CONFIG_POCKETPET_MOTION_POLL_MS);
        CHECK(fixture_samples() == 0);
        CHECK(gpio_emul_input_set_dt(&input, 1) == 0);
    }
    k_msleep(2 * CONFIG_POCKETPET_MOTION_POLL_MS + 1);
    if (IS_ENABLED(CONFIG_POCKETPET_MOTION_POLL)) {
        CHECK(fixture_samples() >= 2);
    } else {
        CHECK(fixture_samples() == 1);
    }
    const struct shell *shell = shell_backend_dummy_get_ptr();
    for (int attempts = 1; attempts <= 3; attempts += 2) {
        CHECK(shell_execute_cmd(shell, "wake_begin") == 0);
        CHECK(shell_execute_cmd(shell, "wake_begin") == -EBUSY);
        for (int i = 0; i < attempts; ++i) {
            fixture_motion_event();
            if (!IS_ENABLED(CONFIG_POCKETPET_MOTION_POLL)) {
                CHECK(gpio_emul_input_set_dt(&input, 0) == 0);
                CHECK(gpio_emul_input_set_dt(&input, 1) == 0);
            }
            k_msleep(CONFIG_POCKETPET_MOTION_POLL_MS + 1);
        }
        int expected = attempts > CONFIG_POCKETPET_WAKE_CAPACITY ? -ENOSPC : 0;
        CHECK(shell_execute_cmd(shell, "wake_end") == expected);
        size_t length;
        const char *csv = shell_backend_dummy_get_output(shell, &length);
        CHECK(length > 0 && strstr(csv, "time_ms") != NULL);
        CHECK(shell_execute_cmd(shell, "wake_end") == -EINVAL);
    }
    CHECK(fixture_check_panel());
    CHECK(motor_init() == 0);
    CHECK(motor_start() == 0 && fixture_playing());
    CHECK(motor_stop() == 0 && !fixture_playing());
    printk("PASS: active sensor, %u samples, display updates and motor start/stop\n", fixture_samples());
    return 0;
}
