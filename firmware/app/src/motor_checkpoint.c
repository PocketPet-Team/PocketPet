#include <errno.h>
#include <string.h>
#include <zephyr/drivers/flash.h>
#include <zephyr/kernel.h>
#include <zephyr/kvss/nvs.h>
#include <zephyr/settings/settings.h>
#include <zephyr/storage/flash_map.h>
#ifdef CONFIG_SOC_NRF52840
#include <hal/nrf_power.h>
#endif
#include "bench_peripherals.h"
#include "motor_checkpoint.h"

BUILD_ASSERT(IS_ENABLED(CONFIG_SETTINGS_NVS), "The haptic interlock needs nonvolatile settings");
BUILD_ASSERT(!IS_ENABLED(CONFIG_NVS_INIT_BAD_MEMORY_REGION), "Haptic log erasure requires local recovery");

#define GO_KEY "haptic/go"
#define WITNESS_KEY 1U
#define WITNESS_PART haptic_witness_partition
#define ERASE_SIZE DT_PROP(DT_GPARENT(DT_NODELABEL(haptic_witness_partition)), erase_block_size)
BUILD_ASSERT(PARTITION_OFFSET(WITNESS_PART) % ERASE_SIZE == 0 &&
             PARTITION_SIZE(WITNESS_PART) == 2 * ERASE_SIZE);
BUILD_ASSERT(PARTITION_OFFSET(WITNESS_PART) + PARTITION_SIZE(WITNESS_PART) <=
             PARTITION_OFFSET(storage_partition) ||
             PARTITION_OFFSET(storage_partition) + PARTITION_SIZE(storage_partition) <=
             PARTITION_OFFSET(WITNESS_PART));
#if defined(CONFIG_BOARD_POCKETPET_COMPACT_REVA) && !defined(CONFIG_USE_DT_CODE_PARTITION)
BUILD_ASSERT(CONFIG_FLASH_LOAD_SIZE > 0 &&
             CONFIG_FLASH_LOAD_OFFSET + CONFIG_FLASH_LOAD_SIZE <= PARTITION_OFFSET(WITNESS_PART),
             "The standalone revA image must end before the haptic witness");
#endif
static struct nvs_fs witness = {
    .flash_device = PARTITION_DEVICE(WITNESS_PART),
    .offset = PARTITION_OFFSET(WITNESS_PART),
    .sector_size = ERASE_SIZE,
    .sector_count = 2,
};

/* Format version, state byte, and its complement. */
static const uint8_t stopped_record[] = {1, 0x53, 0xac};
static const uint8_t pending_record[] = {1, 0x50, 0xaf};
static const struct gpio_dt_spec button = GPIO_DT_SPEC_GET(DT_ALIAS(sw0), gpios);

static int open_witness(void)
{
    return witness.ready ? 0 : nvs_mount(&witness);
}

static bool primary_matches(const uint8_t *expected)
{
    uint8_t value[sizeof(stopped_record) + 1];
    ssize_t size = settings_load_one(GO_KEY, value, sizeof(value));
    return size == sizeof(stopped_record) && memcmp(value, expected, sizeof(stopped_record)) == 0;
}

static bool witness_matches(const uint8_t *expected)
{
    uint8_t value[sizeof(stopped_record) + 1];
    ssize_t size = nvs_read(&witness, WITNESS_KEY, value, sizeof(value));
    return size == sizeof(stopped_record) && memcmp(value, expected, sizeof(stopped_record)) == 0;
}

static int store_primary(const uint8_t *record)
{
    int err = settings_save_one(GO_KEY, record, sizeof(stopped_record));
    if (err) { return err; }
    return primary_matches(record) ? 0 : -EIO;
}

int motor_checkpoint_store(bool stopped)
{
    const uint8_t *record = stopped ? stopped_record : pending_record;
    int err = open_witness();
    if (err) { return err; }
    /* NVS can skip a damaged newest allocation entry and return an old value.
     * A rollback of either log must leave the other pending after a GO. */
    err = store_primary(record);
    if (err) { return err; }
    ssize_t written = nvs_write(&witness, WITNESS_KEY, record, sizeof(stopped_record));
    if (written < 0) { return (int)written; }
    return witness_matches(record) ? 0 : -EIO;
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

enum haptic_boot_permission motor_checkpoint_ready(const struct gpio_dt_spec *warning)
{
    if (settings_subsys_init() != 0) { return HAPTIC_BLOCKED; }
    int err = nvs_mount(&witness);
    /* Both pages can contain old image data rather than an NVS log. */
    bool rebuild = err == -EDEADLK;
    if (err && !rebuild) { return HAPTIC_BLOCKED; }
    if (!err && primary_matches(stopped_record) && witness_matches(stopped_record)) {
        return HAPTIC_VERIFIED_STOP;
    }

    /* U5 has no readable power-on witness while its gate is closed. Only an
     * operator who has discharged the shared rail may commission an unknown
     * record. Ordinary taps, a switch stuck low and a warm reset cannot do it. */
#ifdef CONFIG_SOC_NRF52840
    if (nrf_power_resetreas_get(NRF_POWER) != 0) { return HAPTIC_BLOCKED; }
#endif
    uint32_t generation = motor_warning_generation();
    if (!gpio_is_ready_dt(&button) || gpio_pin_configure_dt(&button, GPIO_INPUT) != 0 ||
        gpio_pin_get_dt(&button) != 1 || gpio_pin_get_dt(warning) != 0) {
        return HAPTIC_BLOCKED;
    }
    /* A pending primary keeps a reset during migration closed. Only a later
     * GO=0 read from an enabled U5 can publish a durable stop in both logs. */
    int64_t deadline = k_uptime_get() + 10000;
    err = rebuild ? store_primary(pending_record) : motor_checkpoint_store(false);
    if (err ||
        !wait_button(warning, generation, 0, 100, deadline) ||
        !wait_button(warning, generation, 1, 3000, deadline) ||
        !wait_button(warning, generation, 0, 100, deadline)) {
        return HAPTIC_BLOCKED;
    }
    if (rebuild) {
        if (flash_erase(witness.flash_device, witness.offset, PARTITION_SIZE(WITNESS_PART)) != 0 ||
            nvs_mount(&witness) != 0 || motor_checkpoint_store(false) != 0) {
            return HAPTIC_BLOCKED;
        }
    }
    if (generation != motor_warning_generation() || gpio_pin_get_dt(warning) != 0) {
        return HAPTIC_BLOCKED;
    }
    return HAPTIC_LOCAL_RECOVERY;
}
