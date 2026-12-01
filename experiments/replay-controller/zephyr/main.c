#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/printk.h>

#include "replay.h"

extern const struct replay_schedule trial_schedule;

static const struct gpio_dt_spec trigger = GPIO_DT_SPEC_GET(DT_ALIAS(rig_trigger), gpios);
static const struct gpio_dt_spec arm = GPIO_DT_SPEC_GET(DT_ALIAS(rig_arm), gpios);
static const struct gpio_dt_spec video = GPIO_DT_SPEC_GET_OR(DT_ALIAS(rig_video), gpios, {0});
static struct gpio_callback arm_callback;
static atomic_t started;
static int64_t origin;
K_SEM_DEFINE(start_run, 0, 1);

static void armed(const struct device *port, struct gpio_callback *cb, gpio_port_pins_t pins)
{
    ARG_UNUSED(port);
    ARG_UNUSED(cb);
    ARG_UNUSED(pins);
    if (atomic_cas(&started, 0, 1)) {
        origin = k_uptime_ticks();
        k_sem_give(&start_run);
    }
}

int main(void)
{
    struct replay_cursor cursor;
    if (!replay_init(&cursor, &trial_schedule) || !gpio_is_ready_dt(&trigger) ||
        !gpio_is_ready_dt(&arm) || gpio_pin_configure_dt(&trigger, GPIO_OUTPUT_INACTIVE) ||
        gpio_pin_configure_dt(&arm, GPIO_INPUT) ||
        (video.port && (!gpio_is_ready_dt(&video) ||
                        gpio_pin_configure_dt(&video, GPIO_OUTPUT_INACTIVE)))) {
        printk("Rig initialization failed\n");
        return 1;
    }
    gpio_init_callback(&arm_callback, armed, BIT(arm.pin));
    if (gpio_add_callback(arm.port, &arm_callback) ||
        gpio_pin_interrupt_configure_dt(&arm, GPIO_INT_EDGE_TO_ACTIVE)) {
        printk("Arm input unavailable\n");
        return 1;
    }

    printk("Ready for one arm edge\n");
    k_sem_take(&start_run, K_FOREVER);
    struct replay_edge edge;
    while (replay_next(&cursor, &edge)) {
        const int64_t deadline = origin + k_ms_to_ticks_ceil64(edge.at_ms);
        if (k_uptime_ticks() < deadline) {
            k_sleep(K_TIMEOUT_ABS_TICKS(deadline));
        }
        // Never compress missed edges into a train of immediate pulses.
        if (k_uptime_ticks() != deadline || gpio_pin_set_dt(&trigger, edge.high) ||
            (video.port && gpio_pin_set_dt(&video, edge.high)) || k_uptime_ticks() != deadline) {
            (void)gpio_pin_set_dt(&trigger, 0);
            if (video.port) {
                (void)gpio_pin_set_dt(&video, 0);
            }
            printk("Invalid run at scheduled %u ms; reset to rearm\n", edge.at_ms);
            return 1;
        }
    }
    k_sleep(K_TIMEOUT_ABS_TICKS(origin + k_ms_to_ticks_ceil64(trial_schedule.duration_ms)));
    printk("Schedule complete; reset to rearm\n");
    return 0;
}
