/* Exercise the default tag entry point with a warm sensor and a failed first LCD clear. */
#include <string.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/drivers/flash.h>
#include <zephyr/drivers/flash/flash_simulator.h>
#include <zephyr/drivers/gpio/gpio_emul.h>
#include <zephyr/drivers/i2c_emul.h>
#include <zephyr/drivers/spi_emul.h>
#include <zephyr/kvss/nvs.h>
#include <zephyr/settings/settings.h>
#include <zephyr/storage/flash_map.h>
#include <zephyr/ztest.h>
#include "bench_peripherals.h"
#include "motor_checkpoint.h"
#include "panel.h"
#include "pet_service.h"
#include "wire.h"

BUILD_ASSERT(IS_ENABLED(CONFIG_POCKETPET_MOTION_SLEEP));
extern int boot_tag(void);
extern void fixture_leave_sensor_running(void);
extern bool fixture_sensor_active(void);
extern const struct bt_gatt_service_static pet_service;
extern void __real_markers_set_pixel(bool writing);
static const struct gpio_dt_spec show =
    GPIO_DT_SPEC_GET(DT_COMPAT_GET_ANY_STATUS_OKAY(pocketpet_panel_supply), show_gpios);
static const struct gpio_dt_spec supply =
    GPIO_DT_SPEC_GET(DT_COMPAT_GET_ANY_STATUS_OKAY(pocketpet_panel_supply), enable_gpios);
static const struct gpio_dt_spec warning = GPIO_DT_SPEC_GET(DT_ALIAS(pocketpet_battery_warning), gpios);
static const struct gpio_dt_spec scs = SPI_CS_GPIOS_DT_SPEC_GET(DT_ALIAS(pocketpet_panel));
static const struct gpio_dt_spec button = GPIO_DT_SPEC_GET(DT_ALIAS(sw0), gpios);
static const bool sleep_fault = IS_ENABLED(TEST_SENSOR_OFFLINE) || IS_ENABLED(TEST_SENSOR_AWAKE);
static unsigned attempts, rows, advertisements;
static unsigned chip_id_reads;
static K_SEM_DEFINE(first_clear_failed, 0, 1);
static atomic_t pause_first_show;
static unsigned fail_com, failed_m1, inversions, fail_row;
static bool expect_fault_clear;
static K_SEM_DEFINE(retry_failed, 0, 1);
static K_SEM_DEFINE(fault_cleared, 0, 1);
static K_SEM_DEFINE(queue_blocked, 0, 1);
static K_SEM_DEFINE(release_queue, 0, 1);
static unsigned gesture_step;
static bool warn_at_release;

static void recovery_gesture(struct k_timer *timer)
{
    const unsigned durations_ms[] = {250, 3250};
    zassert_ok(gpio_emul_input_set_dt(&button, gesture_step != 1));
    if (gesture_step < ARRAY_SIZE(durations_ms)) {
        k_timer_start(timer, K_MSEC(durations_ms[gesture_step]), K_NO_WAIT);
    } else if (warn_at_release) {
        zassert_ok(gpio_emul_input_set_dt(&warning, 0));
    }
    ++gesture_step;
}
static K_TIMER_DEFINE(gesture, recovery_gesture, NULL);

static void commission(bool warn)
{
    gesture_step = 0;
    warn_at_release = warn;
    zassert_ok(gpio_emul_input_set_dt(&button, 0));
    k_timer_start(&gesture, K_MSEC(200), K_NO_WAIT);
    zassert_ok(motor_init(NULL, NULL));
}

static void check_rolled_back_stop(struct nvs_fs *log, bool settings)
{
    zassert_ok(motor_checkpoint_store(true));
    zassert_ok(nvs_mount(log));
    uint32_t next_entry = log->ate_wra;
    zassert_ok(motor_checkpoint_store(false));
    size_t bytes;
    uint8_t *flash = flash_simulator_get_memory(log->flash_device, &bytes);
    size_t crc = log->offset + (next_entry >> 16) * log->sector_size + (next_entry & 0xffff) + 7;
    zassert_true(crc < bytes);
    /* In NCS v3.4.2 the CRC is byte 7 of the allocation entry. Damage
     * the index after a verified pending write, then mount the log again. */
    flash[crc] ^= 1;
    zassert_ok(nvs_mount(log));
    uint8_t record[3];
    ssize_t n = settings ? settings_load_one("haptic/go", record, sizeof(record)) :
                           nvs_read(log, 1, record, sizeof(record));
    zassert_equal(n, sizeof(record));
    zassert_mem_equal(record, ((uint8_t[]){1, 0x53, 0xac}), sizeof(record));
    zassert_false(motor_checkpoint_ready(&warning), "an older stop in one log permitted ARM");
    flash[crc] ^= 1;
    zassert_ok(nvs_mount(log));
}

static void check_old_image_tail(struct nvs_fs *mirror)
{
    const uint8_t other[] = {3, 7, 5, 1};
    zassert_ok(settings_save_one("unit/keep", other, sizeof(other)));
    zassert_ok(settings_save_one("haptic/go", ((uint8_t[]){1, 0x53, 0xac}), 3));
    size_t size;
    uint8_t *flash = flash_simulator_get_memory(mirror->flash_device, &size);
    size_t bytes = 2 * mirror->sector_size;
    zassert_true(mirror->offset + bytes <= size);
    uint8_t *region = flash + mirror->offset;
    memset(region, flash_get_parameters(mirror->flash_device)->erase_value, bytes);
    region[mirror->sector_size - 1] = 0x33;
    region[bytes - 1] = 0x55;
    zassert_equal(nvs_mount(mirror), -EDEADLK);
    zassert_false(motor_checkpoint_ready(&warning));
    commission(true);
    zassert_ok(gpio_emul_input_set_dt(&warning, 1));
    zassert_true(motor_needs_power_cycle());
    zassert_equal(region[mirror->sector_size - 1], 0x33);
    zassert_equal(region[bytes - 1], 0x55);
    commission(false);
    zassert_false(motor_needs_power_cycle());
    zassert_false(motor_checkpoint_ready(&warning), "rebuilding the log persisted a stop");
    zassert_ok(motor_start(motor_warning_generation()));
    zassert_ok(motor_stop());
    zassert_equal(motor_checkpoint_ready(&warning), HAPTIC_VERIFIED_STOP);
    uint8_t saved[sizeof(other)];
    zassert_equal(settings_load_one("unit/keep", saved, sizeof(saved)), sizeof(saved));
    zassert_mem_equal(saved, other, sizeof(saved));
}

static void check_haptic_checkpoint(void)
{
    zassert_false(motor_checkpoint_ready(&warning), "a missing record cannot authorize ARM");
    zassert_ok(settings_save_one("haptic/go", ((uint8_t[]){1, 0x53, 0xac}), 3));
    zassert_false(motor_checkpoint_ready(&warning), "a legacy stop has no independent witness");
    const uint8_t damaged[] = {1, 0x53, 0xad};
    zassert_ok(settings_save_one("haptic/go", damaged, sizeof(damaged)));
    zassert_false(motor_checkpoint_ready(&warning), "a damaged record cannot authorize ARM");
    commission(true);
    zassert_ok(gpio_emul_input_set_dt(&warning, 1));
    zassert_true(motor_needs_power_cycle());
    zassert_false(motor_checkpoint_ready(&warning), "an interrupted gesture persisted");
    commission(false);
    zassert_false(motor_needs_power_cycle());
    zassert_false(motor_checkpoint_ready(&warning), "a gesture alone survived a reboot");
    zassert_ok(gpio_emul_input_set_dt(&warning, 0));
    zassert_ok(gpio_emul_input_set_dt(&warning, 1));
    zassert_equal(motor_start(motor_warning_generation()), -EAGAIN);
    commission(false);
    zassert_ok(motor_start(motor_warning_generation()));
    zassert_ok(motor_stop());
    zassert_equal(motor_checkpoint_ready(&warning), HAPTIC_VERIFIED_STOP);
    struct nvs_fs *primary;
    zassert_ok(settings_storage_get((void **)&primary));
    struct nvs_fs mirror = {
        .flash_device = PARTITION_DEVICE(haptic_witness_partition),
        .offset = PARTITION_OFFSET(haptic_witness_partition),
        .sector_size = PARTITION_SIZE(haptic_witness_partition) / 2,
        .sector_count = 2,
    };
    check_rolled_back_stop(primary, true);
    check_rolled_back_stop(&mirror, false);
    check_old_image_tail(&mirror);
    zassert_ok(motor_checkpoint_store(false)); /* Reset during an unconfirmed GO. */
}

void __wrap_markers_set_pixel(bool writing)
{
    __real_markers_set_pixel(writing);
    if (!writing && atomic_cas(&pause_first_show, 1, 0)) {
        /* All pixel bytes arrived. Delay only the presenter before SHOW. */
        fail_com = 2;
        zassert_ok(k_sem_take(&retry_failed, K_MSEC(50)));
    }
}

static void block_system_queue(struct k_work *work)
{
    k_sem_give(&queue_blocked);
    k_sem_take(&release_queue, K_FOREVER);
}
static K_WORK_DEFINE(blocker, block_system_queue);

static int sensor_io(const struct emul *target, struct i2c_msg *msgs, int count, int addr)
{
    if (count == 2 && msgs[0].len == 1 && msgs[0].buf[0] == 0x00) {
        ++chip_id_reads;
        if (IS_ENABLED(TEST_SENSOR_OFFLINE) || (!IS_ENABLED(TEST_SENSOR_AWAKE) && chip_id_reads == 1)) {
            return -EIO;
        }
    }
    if (IS_ENABLED(TEST_SENSOR_AWAKE) && count == 2 && msgs[0].buf[0] == 0x03) {
        msgs[1].buf[0] = 0x14; /* STATUS says normal mode, with CMD ready. */
        return 0;
    }
    return -ENOSYS; /* Let the register fixture handle all other transactions. */
}
static struct i2c_emul_api sensor_mock = {.transfer = sensor_io};

static int panel_io(const struct emul *target, const struct spi_config *config,
                    const struct spi_buf_set *tx, const struct spi_buf_set *rx)
{
    zassert_equal(gpio_emul_output_get_dt(&scs), 0, "transaction needs a fresh SCS edge");
    if (++attempts == 1) {
        zassert_ok(gpio_pin_set_dt(&scs, 1)); /* Missing SPIM END callback. */
        k_sem_give(&first_clear_failed);
        return -ETIMEDOUT;
    }
    const uint8_t *bytes = tx->buffers[0].buf;
    if (bytes[0] & BIT(0)) {
        if (bytes[1] == fail_row) {
            fail_row = 0;
            return -EIO;
        }
        rows += (tx->buffers[0].len - 2) / 20;
    } else if (bytes[0] & BIT(2)) {
        if (expect_fault_clear) {
            expect_fault_clear = false;
            zassert_not_equal(bytes[0] & BIT(1), failed_m1);
            zassert_equal(gpio_emul_output_get_dt(&show), 0,
                          "pending first SHOW exposed a reversal in recovery CLEAR");
            k_sem_give(&fault_cleared);
            zassert_ok(gpio_pin_set_dt(&scs, 1));
            return -ETIMEDOUT;
        }
    } else {
        ++inversions;
        if (fail_com) {
            if (--fail_com) {
                failed_m1 = bytes[0] & BIT(1); /* Applied before returning the bus error. */
            } else {
                zassert_equal(bytes[0] & BIT(1), failed_m1);
                expect_fault_clear = true;
                k_sem_give(&retry_failed);
            }
            return -EIO;
        }
    }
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

static const struct bt_gatt_attr *attribute(const struct bt_uuid_128 *uuid)
{
    /* bt_enable is stubbed, so the static service has no registered handles. */
    for (size_t i = 0; i < pet_service.attr_count; ++i) {
        if (!bt_uuid_cmp(pet_service.attrs[i].uuid, &uuid->uuid)) {
            return &pet_service.attrs[i];
        }
    }
    return NULL;
}

static void check_panel_faults(const struct bt_gatt_attr *state)
{
    const struct bt_uuid_128 status_uuid = BT_UUID_INIT_128(PET_PANEL_STATUS_UUID_VAL);
    const struct bt_gatt_attr *status = attribute(&status_uuid);
    uint8_t value[STATE_BYTES];
    zassert_not_null(status);
    unsigned before = rows;
    fail_row = 9;
    zassert_equal(panel_present(27, true), -EIO);
    k_msleep(250);
    zassert_equal(rows, before + 8);
    zassert_equal(gpio_emul_output_get_dt(&show), 0);
    zassert_equal(state->read(NULL, state, value, sizeof(value), 0),
                  BT_GATT_ERR(PET_ATT_ERR_PANEL_UNAVAILABLE));
    zassert_equal(status->read(NULL, status, value, sizeof(value), 0), 2);
    zassert_mem_equal(value, ((uint8_t[]){1, 0}), 2);
    zassert_ok(panel_present(27, false));
    zassert_equal(rows, before + 8 + 168);
    zassert_equal(gpio_emul_output_get_dt(&show), 1);
    zassert_equal(status->read(NULL, status, value, sizeof(value), 0), 2);
    zassert_mem_equal(value, ((uint8_t[]){1, 1}), 2);

    k_work_submit(&blocker);
    zassert_ok(k_sem_take(&queue_blocked, K_MSEC(50)));
    before = rows;
    k_msleep(CONFIG_POCKETPET_PANEL_REFRESH_S * MSEC_PER_SEC + 100);
    zassert_equal(rows, before + 168, "a blocked system workqueue delayed the static rewrite");
    zassert_true(panel_available_for_bench());
    before = inversions;
    zassert_ok(gpio_emul_input_set_dt(&warning, 0));
    k_msleep(80);
    zassert_equal(inversions, before);
    zassert_equal(gpio_emul_output_get_dt(&show), 0);
    zassert_equal(gpio_emul_output_get_dt(&supply), 0);
    atomic_set(&pause_first_show, 1);
    zassert_ok(gpio_emul_input_set_dt(&warning, 1));
    k_sem_give(&release_queue);
    zassert_ok(k_sem_take(&fault_cleared, K_SECONDS(1)));
    k_msleep(250);
    zassert_false(panel_available_for_bench());
    zassert_equal(gpio_emul_output_get_dt(&scs), 0, "power cut with SCS still asserted");
    zassert_equal(gpio_emul_output_get_dt(&supply), 0);
    k_msleep(30500);
    zassert_true(panel_available_for_bench());
}

ZTEST(boot, test_first_frame_and_warm_sensor)
{
    zassert_ok(gpio_pin_configure_dt(&warning, GPIO_INPUT));
    zassert_ok(gpio_emul_input_set_dt(&warning, 1));
    zassert_ok(gpio_pin_configure_dt(&scs, GPIO_OUTPUT_INACTIVE));
    zassert_ok(gpio_pin_configure_dt(&button, GPIO_INPUT));
    zassert_ok(gpio_emul_input_set_dt(&button, 1));
    if (!sleep_fault) { check_haptic_checkpoint(); }
    fixture_leave_sensor_running();
    EMUL_DT_GET(DT_ALIAS(pocketpet_motion))->bus.i2c->mock_api = &sensor_mock;
    zassert_true(fixture_sensor_active());
    zassert_ok(boot_tag());
    zassert_ok(k_sem_take(&first_clear_failed, K_SECONDS(1)));
    k_msleep(20);
    zassert_equal(attempts, 1, "read preflight during panel recovery backoff");
    zassert_true(advertisements > 0);
    zassert_true(motor_needs_power_cycle());
    zassert_equal(motor_start(motor_warning_generation()), -EAGAIN, "unsafe boot issued a new Find");
    const struct bt_gatt_attr *state = &pet_service.attrs[2];
    uint8_t value[STATE_BYTES];
    ssize_t result = state->read(NULL, state, value, sizeof(value), 0);
    const struct bt_uuid_128 sleep_uuid = BT_UUID_INIT_128(PET_SENSOR_SLEEP_UUID_VAL);
    const struct bt_gatt_attr *preflight = attribute(&sleep_uuid);
    uint8_t sleep_status[2];
    zassert_not_null(preflight);
    zassert_equal(preflight->read(NULL, preflight, sleep_status, sizeof(sleep_status), 0), 2);
    zassert_mem_equal(sleep_status, ((uint8_t[]){1, !sleep_fault}), 2);
    if (sleep_fault) {
        zassert_equal(fixture_sensor_active(), IS_ENABLED(TEST_SENSOR_OFFLINE));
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
    zassert_equal(result, sleep_fault ?
                  BT_GATT_ERR(PET_ATT_ERR_SENSOR_SLEEP_UNVERIFIED) : (ssize_t)sizeof(value));
    const unsigned before_press = rows;
    zassert_ok(gpio_emul_input_set_dt(&button, 1));
    zassert_ok(gpio_emul_input_set_dt(&button, 0));
    k_msleep(200);
    zassert_true(rows >= before_press + 168, "button did not draw a new frame after recovery");
    /* The release after a long press bounces. It must not count as a press. */
    const unsigned after_press = rows;
    for (int level = 1; level >= 0; --level) {
        zassert_ok(gpio_emul_input_set_dt(&button, level));
    }
    zassert_ok(gpio_emul_input_set_dt(&button, 1));
    k_msleep(200);
    zassert_equal(rows, after_press, "release bounce drew a frame");
    if (!sleep_fault) { check_panel_faults(state); }
    printk("PASS: BMA400 preflight after %u reads; BLE advertises and LCD redraws\n", chip_id_reads);
}
ZTEST_SUITE(boot, NULL, NULL, NULL, NULL, NULL);
