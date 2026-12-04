/* Exercise the default tag entry point with a warm sensor and a failed first LCD clear. */
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/drivers/gpio/gpio_emul.h>
#include <zephyr/drivers/spi_emul.h>
#include <zephyr/ztest.h>

BUILD_ASSERT(IS_ENABLED(CONFIG_POCKETPET_MOTION_SLEEP));
extern int boot_tag(void);
extern void fixture_leave_sensor_running(void);
extern bool fixture_sensor_active(void);
static unsigned attempts, rows, advertisements;
static int panel_io(const struct emul *target, const struct spi_config *config,
                    const struct spi_buf_set *tx, const struct spi_buf_set *rx)
{
    if (++attempts == 1) { return -EIO; }
    const uint8_t *bytes = tx->buffers[0].buf;
    if (bytes[0] & BIT(0)) { rows += (tx->buffers[0].len - 2) / 20; }
    return 0;
}
static const struct spi_emul_api api = {.io = panel_io};
static int panel_init(const struct emul *target, const struct device *parent) { return 0; }
DEVICE_DT_DEFINE(DT_ALIAS(pocketpet_panel), NULL, NULL, NULL, NULL, POST_KERNEL, 80, NULL);
EMUL_DT_DEFINE(DT_ALIAS(pocketpet_panel), panel_init, NULL, NULL, &api, NULL);

int __wrap_bt_enable(bt_ready_cb_t cb) { return 0; }
int __wrap_bt_le_adv_stop(void) { return 0; }
int __wrap_bt_le_adv_start(const struct bt_le_adv_param *param, const struct bt_data *ad,
                           size_t ad_len, const struct bt_data *sd, size_t sd_len)
{
    ++advertisements;
    return 0;
}

ZTEST(boot, test_first_frame_and_warm_sensor)
{
    const struct gpio_dt_spec warning = GPIO_DT_SPEC_GET(DT_ALIAS(pocketpet_battery_warning), gpios);
    const struct gpio_dt_spec show = GPIO_DT_SPEC_GET(DT_COMPAT_GET_ANY_STATUS_OKAY(pocketpet_panel_supply), show_gpios);
    zassert_ok(gpio_pin_configure_dt(&warning, GPIO_INPUT));
    zassert_ok(gpio_emul_input_set_dt(&warning, 1));
    fixture_leave_sensor_running();
    zassert_true(fixture_sensor_active());
    zassert_ok(boot_tag());
    k_msleep(20);
    zassert_true(advertisements > 0 && !fixture_sensor_active());
    zassert_equal(gpio_emul_output_get_dt(&show), 0);
    k_msleep(30500);
    zassert_true(rows >= 168 && gpio_emul_output_get_dt(&show) == 1);
    const struct gpio_dt_spec button = GPIO_DT_SPEC_GET(DT_ALIAS(sw0), gpios);
    const unsigned before_press = rows;
    zassert_ok(gpio_emul_input_set_dt(&button, 1));
    zassert_ok(gpio_emul_input_set_dt(&button, 0));
    k_msleep(200);
    zassert_true(rows >= before_press + 168, "button did not draw a new frame after recovery");
    printk("PASS: warm BMA400 sleeps; BLE advertises through failed startup and LCD redraws\n");
}
ZTEST_SUITE(boot, NULL, NULL, NULL, NULL, NULL);
