/* Virtual wiring for a short emulator acceptance run. Excluded from rig builds. */
#include <zephyr/drivers/gpio/gpio_emul.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>

static const struct gpio_dt_spec trigger = GPIO_DT_SPEC_GET(DT_ALIAS(rig_trigger), gpios);
static const struct gpio_dt_spec arm = GPIO_DT_SPEC_GET(DT_ALIAS(rig_arm), gpios);
static struct gpio_callback observer;
static int64_t start;
static void record(const struct device *port, struct gpio_callback *cb, gpio_port_pins_t pins)
{
    ARG_UNUSED(cb);
    ARG_UNUSED(pins);
    printk("Output %lld ms: %d\n", k_uptime_get() - start, gpio_emul_output_get(port, trigger.pin));
}

static void simulate(void *a, void *b, void *c)
{
    ARG_UNUSED(a);
    ARG_UNUSED(b);
    ARG_UNUSED(c);
    gpio_init_callback(&observer, record, BIT(trigger.pin));
    if (gpio_add_callback(trigger.port, &observer) == 0) {
        start = k_uptime_get();
        (void)gpio_emul_input_set_dt(&arm, 1);
    }
}
K_THREAD_DEFINE(simulated_rig, 1024, simulate, NULL, NULL, NULL, 5, 0, 100);
