/* Exercise the default tag entry point with a warm sensor and a failed first LCD clear. */
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/drivers/gpio/gpio_emul.h>
#include <zephyr/drivers/i2c_emul.h>
#include <zephyr/drivers/spi_emul.h>
#include <zephyr/ztest.h>
#include "pet_service.h"
#include "wire.h"

BUILD_ASSERT(IS_ENABLED(CONFIG_POCKETPET_MOTION_SLEEP));
extern int boot_tag(void);
extern void fixture_leave_sensor_running(void);
extern bool fixture_sensor_active(void);
extern const struct bt_gatt_service_static pet_service;
static unsigned attempts, rows, advertisements;
static unsigned chip_id_reads;
static K_SEM_DEFINE(first_clear_failed, 0, 1);

static int sensor_io(const struct emul *target, struct i2c_msg *msgs, int count, int addr)
{
    if (count == 2 && msgs[0].len == 1 && msgs[0].buf[0] == 0x00) {
        ++chip_id_reads;
        if (IS_ENABLED(TEST_SENSOR_OFFLINE) || chip_id_reads == 1) { return -EIO; }
    }
    return -ENOSYS; /* Let the register fixture handle all other transactions. */
}
static struct i2c_emul_api sensor_mock = {.transfer = sensor_io};

static int panel_io(const struct emul *target, const struct spi_config *config,
                    const struct spi_buf_set *tx, const struct spi_buf_set *rx)
{
    if (++attempts == 1) {
        k_sem_give(&first_clear_failed);
        return -EIO;
    }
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
    EMUL_DT_GET(DT_ALIAS(pocketpet_motion))->bus.i2c->mock_api = &sensor_mock;
    zassert_true(fixture_sensor_active());
    zassert_ok(boot_tag());
    zassert_ok(k_sem_take(&first_clear_failed, K_SECONDS(1)));
    k_msleep(20);
    zassert_equal(attempts, 1, "read preflight during panel recovery backoff");
    zassert_true(advertisements > 0);
    const struct bt_gatt_attr *state = &pet_service.attrs[2];
    uint8_t value[STATE_BYTES];
    ssize_t result = state->read(NULL, state, value, sizeof(value), 0);
    const struct bt_uuid_128 sleep_uuid = BT_UUID_INIT_128(PET_SENSOR_SLEEP_UUID_VAL);
    const struct bt_gatt_attr *preflight = NULL;
    for (size_t i = 0; i < pet_service.attr_count; ++i) {
        if (!bt_uuid_cmp(pet_service.attrs[i].uuid, &sleep_uuid.uuid)) {
            preflight = &pet_service.attrs[i];
            break;
        }
    }
    uint8_t sleep_status[2];
    zassert_not_null(preflight);
    zassert_equal(preflight->read(NULL, preflight, sleep_status, sizeof(sleep_status), 0), 2);
    zassert_mem_equal(sleep_status, ((uint8_t[]){1, !IS_ENABLED(TEST_SENSOR_OFFLINE)}), 2);
    if (IS_ENABLED(TEST_SENSOR_OFFLINE)) {
        zassert_true(fixture_sensor_active());
        zassert_equal(chip_id_reads, 3);
        zassert_equal(result, BT_GATT_ERR(PET_ATT_ERR_SENSOR_SLEEP_UNVERIFIED));
    } else {
        zassert_false(fixture_sensor_active());
        zassert_equal(chip_id_reads, 2);
        zassert_equal(result, BT_GATT_ERR(PET_ATT_ERR_PANEL_UNAVAILABLE));
    }
    zassert_equal(gpio_emul_output_get_dt(&show), 0);
    k_msleep(30500);
    zassert_true(rows >= 168 && gpio_emul_output_get_dt(&show) == 1);
    result = state->read(NULL, state, value, sizeof(value), 0);
    zassert_equal(result, IS_ENABLED(TEST_SENSOR_OFFLINE) ?
                  BT_GATT_ERR(PET_ATT_ERR_SENSOR_SLEEP_UNVERIFIED) : (ssize_t)sizeof(value));
    const struct gpio_dt_spec button = GPIO_DT_SPEC_GET(DT_ALIAS(sw0), gpios);
    const unsigned before_press = rows;
    zassert_ok(gpio_emul_input_set_dt(&button, 1));
    zassert_ok(gpio_emul_input_set_dt(&button, 0));
    k_msleep(200);
    zassert_true(rows >= before_press + 168, "button did not draw a new frame after recovery");
    printk("PASS: BMA400 preflight after %u reads; BLE advertises and LCD redraws\n", chip_id_reads);
}
ZTEST_SUITE(boot, NULL, NULL, NULL, NULL, NULL);
