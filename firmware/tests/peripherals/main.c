#include <zephyr/drivers/gpio/gpio_emul.h>
#include <zephyr/kernel.h>
#include <zephyr/shell/shell.h>
#include <zephyr/shell/shell_dummy.h>
#include <string.h>
#include <zephyr/sys/printk.h>
#include "bench_peripherals.h"
#include "tag.h"
#include "pet_care.h"
#include "bag_watch.h"

void fixture_motion_event(void);
bool fixture_motion_latched(void);
void fixture_tilt(int16_t x);
void fixture_fail_next_sample(void);
int fixture_wait_for_sample(void);
unsigned fixture_samples(void);
bool fixture_sensor_active(void);
bool fixture_playing(void);
bool fixture_check_panel(void);

#define CHECK(expr) do { if (!(expr)) { printk("FAIL: %s\n", #expr); return 1; } } while (0)

static int check_routine_transfers(void)
{
    struct tag tag;
    const struct adv_policy_config adv = {32, 1600, 100};
    const struct sync_policy_config sync = {CONFIG_POCKETPET_SYNC_MAX_HOLD_MS};
    const uint64_t period = CONFIG_POCKETPET_ROUTINE_SYNC_PERIOD_S * 1000ULL;
    CHECK(tag_init(&tag, &adv, &sync, 0));
    tag_dispatch(&tag, TAG_CONNECTED, 0, false);
    tag_dispatch(&tag, TAG_SUBSCRIBED, 0, true);
    struct tag_actions first = tag_dispatch(&tag, TAG_UPDATE_DUE, period, true);
    if (sync.max_hold_ms == 0) {
        CHECK(first.send_state);
        CHECK(tag_dispatch(&tag, TAG_UPDATE_DUE, 2 * period, true).send_state);
        printk("Routine updates: 2, notifications: 2\n");
    } else {
        CHECK(!first.send_state && first.sync.arm_hold_timer);
        CHECK(first.sync.hold_deadline_ms > 2 * period);
        CHECK(!tag_dispatch(&tag, TAG_UPDATE_DUE, 2 * period, true).send_state);
        struct tag_actions flush = tag_dispatch(&tag, TAG_HOLD_TIMER, first.sync.hold_deadline_ms, true);
        CHECK(flush.send_state && flush.sync.flushed_updates == 2);
        printk("Routine updates: 2, notifications: 1\n");
    }
    return 0;
}

static struct pet_care pet;
static struct bag_watch bag;
static bool slow_callback;
static K_SEM_DEFINE(activity_started, 0, 1);
static K_SEM_DEFINE(worker_blocked, 0, 1);
static K_SEM_DEFINE(release_worker, 0, 1);
static void block_sensor_queue(struct k_work *item)
{
    ARG_UNUSED(item);
    k_sem_give(&worker_blocked);
    (void)k_sem_take(&release_worker, K_SECONDS(2));
}
static K_WORK_DEFINE(blocker, block_sensor_queue);
static const struct care_rules care = {
    .digestion_ms = 600000, .nap_ms = 120000, .reaction_ms = 900,
    .motion_cooldown_ms = 10000, .tilt_window_ms = 2500, .tilt_threshold = 512,
    .portion = 25, .hungry_at = 25,
};
static void motion_received(int16_t x, int16_t y, int16_t z)
{
    if (slow_callback) {
        k_sem_give(&activity_started);
        k_msleep(80);
    }
    uint64_t now = k_uptime_get();
    bag_watch_motion(&bag, now, 150, 1500);
    care_motion(&pet, x, y, z, now, &care);
}

int main(void)
{
    care_init(&pet, k_uptime_get());
    CHECK(motion_init(motion_received) == 0 && fixture_sensor_active());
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
    CHECK(pet.value.phase == CARE_CONTENT);
    const uint8_t watch[] = {1, 1, 1, 0, 0, 0};
    CHECK(bag_watch_command(&bag, watch, sizeof(watch), k_uptime_get()));
    k_msleep(1001);
    CHECK(bag_watch_settle(&bag, k_uptime_get()));
    const int16_t sides[] = {-900, 900};
    for (unsigned i = 0; i < ARRAY_SIZE(sides); ++i) {
        fixture_tilt(sides[i]);
        if (!IS_ENABLED(CONFIG_POCKETPET_MOTION_POLL)) {
            CHECK(gpio_emul_input_set_dt(&input, 0) == 0);
            CHECK(gpio_emul_input_set_dt(&input, 1) == 0);
        }
        k_msleep(CONFIG_POCKETPET_MOTION_POLL_MS + 1);
        CHECK(pet.value.phase == (i == 0 ? CARE_EXPLORING : CARE_PLAYING));
        CHECK(bag.phase == (i == 0 ? BAG_WATCHING : BAG_MOVED));
        if (i == 0) { k_msleep(200); }
    }
    printk("PASS: settled bag watch confirms two BMA400 activity samples\n");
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
    CHECK(shell_execute_cmd(shell, "wake_begin") == 0);
    fixture_motion_event();
    fixture_fail_next_sample();
    if (!IS_ENABLED(CONFIG_POCKETPET_MOTION_POLL)) {
        CHECK(gpio_emul_input_set_dt(&input, 0) == 0);
        CHECK(gpio_emul_input_set_dt(&input, 1) == 0);
    }
    CHECK(fixture_wait_for_sample() == 0);
    CHECK(shell_execute_cmd(shell, "wake_end") == -EIO);
    if (!IS_ENABLED(CONFIG_POCKETPET_MOTION_POLL)) {
        /* No second GPIO edge is possible until the failed status read is retried. */
        k_msleep(100);
        CHECK(!fixture_motion_latched());
    }
    CHECK(shell_execute_cmd(shell, "wake_begin") == 0);
    CHECK(shell_execute_cmd(shell, "wake_end") == 0);
    if (IS_ENABLED(CONFIG_POCKETPET_MOTION_POLL)) {
        /* Queue a background poll before opening the capture. Its status
         * read and slow callback straddle the two capture boundaries. */
        k_work_submit(&blocker);
        CHECK(k_sem_take(&worker_blocked, K_SECONDS(1)) == 0);
        k_msleep(CONFIG_POCKETPET_MOTION_POLL_MS + 1);
        shell_backend_dummy_clear_output(shell);
        CHECK(shell_execute_cmd(shell, "wake_begin") == 0);
        slow_callback = true;
        fixture_motion_event();
        k_sem_give(&release_worker);
        CHECK(k_sem_take(&activity_started, K_SECONDS(1)) == 0);
        CHECK(shell_execute_cmd(shell, "wake_end") == 0);
        slow_callback = false;
        size_t length;
        const char *csv = shell_backend_dummy_get_output(shell, &length);
        const char *header = strstr(csv, "time_ms");
        CHECK(length && header);
        const char *row = header + strlen("time_ms");
        row += strspn(row, "\r\n");
        CHECK(*row >= '0' && *row <= '9');
    }
    CHECK(check_routine_transfers() == 0);
    CHECK(fixture_check_panel());
    CHECK(motor_init(NULL, NULL) == 0);
    CHECK(motor_start(motor_warning_generation()) == 0 && fixture_playing());
    CHECK(motor_stop() == 0 && !fixture_playing());
    printk("PASS: active sensor, %u samples, display updates and motor start/stop\n", fixture_samples());
    return 0;
}
