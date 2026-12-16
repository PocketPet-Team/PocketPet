#include <string.h>
#include <zephyr/drivers/spi.h>
#include <zephyr/kernel.h>

#include "memory_lcd.h"
#include "panel_guard.h"

#define LCD DT_ALIAS(pocketpet_panel)
#define ROW_BYTES (DT_PROP(LCD, width) / 8)
#define ROWS DT_PROP(LCD, height)
/* A row address is one byte and the first row is 1. */
BUILD_ASSERT(DT_PROP(LCD, width) % 8 == 0 && ROWS <= UINT8_MAX);
/* SHARP LD-2023X06 table 6-3-1. Zephyr rounds GPIO CS delays up to microseconds. */
BUILD_ASSERT(DT_PROP(LCD, spi_cs_setup_delay_ns) >= 6000 &&
             DT_PROP(LCD, spi_cs_hold_delay_ns) >= 2000);

/* Mode bits. The panel takes every byte least significant bit first. */
#define MODE_WRITE BIT(0)
#define MODE_COM BIT(1)
#define MODE_CLEAR BIT(2)

/* A pixel transfer is the mode byte, then an address, the pixels and a dummy
 * byte for each row, then one closing dummy byte. */
#define PIXEL_BYTES(rows) (2U + (rows) * (ROW_BYTES + 2U))
/* Rows per pixel transfer. Short transfers waste less of the time before a
 * polarity change, because a transfer starts only if it also ends before it. */
#define CHUNK_ROWS 8U
#define CHUNK_US ((uint64_t)PIXEL_BYTES(CHUNK_ROWS) * 8U * USEC_PER_SEC / DT_PROP(LCD, spi_max_frequency))
#define COM_INTERVAL_US ((uint64_t)DT_PROP(LCD, com_inversion_ms) * USEC_PER_MSEC)
/* Leave LF clock tolerance above the panel's 1/66 s minimum shown phase. */
#define COM_MIN_PHASE_US 15300U
/* Twice the bus time: the spare half covers starting the transfer and waking
 * this thread for the polarity command. */
#define CHUNK_ROOM_US (2U * CHUNK_US)
BUILD_ASSERT(2U * CHUNK_ROOM_US < COM_INTERVAL_US, "No time for pixels between polarity changes");

static const struct spi_dt_spec bus =
    SPI_DT_SPEC_GET(LCD, SPI_OP_MODE_MASTER | SPI_WORD_SET(8) | SPI_TRANSFER_LSB | SPI_CS_ACTIVE_HIGH);

enum job_kind { JOB_START, JOB_WRITE, JOB_STOP };
/* One job at a time: the caller fills it, then waits for job_done. */
static struct {
    enum job_kind kind;
    const uint8_t *pixels;
    int result;
} job;
static K_SEM_DEFINE(job_ready, 0, 1);
static K_SEM_DEFINE(job_done, 0, 1);

/* Owned by the link thread. */
static uint8_t transfer[PIXEL_BYTES(CHUNK_ROWS)];
static bool inverting, polarity;
static int64_t next_change;
/* Only the link thread changes this state. STOP acknowledges the failed
 * transfer. A successful new START restores the link. */
enum link_fault { HEALTHY, NEEDS_STOP, NEEDS_RESTART };
static atomic_t fault;
static struct k_work *report_fault;
static bool (*power_revoked)(void);

/* Every command carries the current polarity in its M1 bit. */
static int send(uint8_t mode, size_t length)
{
    transfer[0] = mode;
    const struct spi_buf buffer = {.buf = transfer, .len = length};
    const struct spi_buf_set set = {.buffers = &buffer, .count = 1};
    int err = spi_write_dt(&bus, &set);
    /* The nrfx timeout path can stop EasyDMA without the completion ISR
     * that normally releases GPIO SCS. Give CLEAR its own rising edge. */
    if (err && spi_cs_is_gpio(&bus.config)) {
        k_busy_wait(bus.config.cs.delay);
        (void)gpio_pin_set_dt(&bus.config.cs.gpio, 0);
    }
    /* Also separate back-to-back row transfers by the minimum SCS low time. */
    k_busy_wait(6);
    return err;
}

static int command(uint8_t mode)
{
    transfer[1] = 0;
    return send(mode, 2);
}

static int send_rows(const uint8_t *pixels, unsigned first, unsigned count)
{
    uint8_t *out = &transfer[1];
    for (unsigned row = first; row < first + count; ++row) {
        *out++ = (uint8_t)(row + 1U);
        memcpy(out, &pixels[row * ROW_BYTES], ROW_BYTES);
        out += ROW_BYTES;
        *out++ = 0;
    }
    *out = 0;
    return send(MODE_WRITE | (polarity ? MODE_COM : 0U), PIXEL_BYTES(count));
}

static void finish(int result)
{
    job.result = result;
    k_sem_give(&job_done);
}

static void serve(void *a, void *b, void *c)
{
    ARG_UNUSED(a);
    ARG_UNUSED(b);
    ARG_UNUSED(c);
    const int64_t interval = k_us_to_ticks_near64(COM_INTERVAL_US);
    /* Uptime rounds down; the extra tick keeps this lower bound conservative. */
    const int64_t min_phase = k_us_to_ticks_ceil64(COM_MIN_PHASE_US) + 1;
    const int64_t chunk_room = k_us_to_ticks_ceil64(CHUNK_ROOM_US);
    bool writing = false;
    unsigned row = 0;

    for (;;) {
        if (!inverting) {
            /* Stopped: the bus carries nothing until a start. */
            (void)k_sem_take(&job_ready, K_FOREVER);
            if (job.kind == JOB_START) {
                if (atomic_get(&fault) == NEEDS_STOP) {
                    finish(-EIO);
                    continue;
                }
                int err = spi_is_ready_dt(&bus) ? 0 : -ENODEV;
                panel_guard_begin();
                uint32_t issued = panel_guard_now();
                polarity = false;
                err = err ? err : command(MODE_CLEAR);
                if (!err && !panel_guard_renew(issued)) { err = -ETIMEDOUT; }
                if (!err) {
                    atomic_set(&fault, HEALTHY);
                    inverting = true;
                    next_change = k_uptime_ticks() + interval;
                } else {
                    panel_guard_end();
                }
                finish(err);
            } else if (job.kind == JOB_STOP && atomic_get(&fault) == NEEDS_STOP) {
                int err = command(MODE_CLEAR | (polarity ? MODE_COM : 0U));
                atomic_set(&fault, NEEDS_RESTART);
                finish(err);
            } else {
                finish(job.kind == JOB_STOP ? 0 : -ENOTCONN);
            }
            continue;
        }

        if (power_revoked && power_revoked()) {
            /* End the frame at a transaction boundary. Clear while the rail
             * is up, then hand the stopped link back for blanking and power-off. */
            (void)command(MODE_CLEAR | (polarity ? MODE_COM : 0U));
            inverting = false;
            if (writing) {
                writing = false;
                finish(-ECANCELED);
            }
            continue;
        }
        int64_t now = k_uptime_ticks();
        if (now >= next_change) {
            /* The polarity command is always its own short transfer, so the
             * panel sees the same cadence with and without pixel traffic. */
            /* M1 sets an absolute level. A retry with the same bit is safe
             * even if the first command reached the glass before SPI failed. */
            uint8_t mode = polarity ? 0U : MODE_COM;
            const uint32_t first_issue = panel_guard_now();
            int err = panel_guard_expired() ? -ETIMEDOUT : command(mode);
            if (err && err != -ETIMEDOUT && !panel_guard_expired()) {
                err = command(mode);
            }
            /* A failed first attempt may have changed the glass. Repeating
             * that absolute level cannot extend its maximum shown phase. */
            if (err || !panel_guard_renew(first_issue)) {
                /* The glass may already have accepted the failed command.
                 * Hide it before a recovery CLEAR can carry the old M1. */
                atomic_set(&fault, NEEDS_STOP);
                panel_guard_end();
                inverting = false;
                k_work_submit(report_fault);
                if (writing) {
                    writing = false;
                    finish(-EIO);
                }
                continue;
            }
            polarity = !polarity;
            /* Keep the nominal cadence unless a late delivery would make
             * the next shown phase too short. Completion bounds that delivery. */
            next_change = MAX(now + interval, k_uptime_ticks() + min_phase);
            continue;
        }

        if (!writing) {
            if (k_sem_take(&job_ready, K_TIMEOUT_ABS_TICKS(next_change)) != 0) {
                continue;
            }
            if (job.kind == JOB_WRITE) {
                writing = true;
                row = 0;
            } else if (job.kind == JOB_STOP) {
                int err = command(MODE_CLEAR | (polarity ? MODE_COM : 0U));
                inverting = false;
                finish(err);
            } else {
                finish(0);
            }
            continue;
        }

        if (next_change - now < chunk_room) {
            k_sleep(K_TIMEOUT_ABS_TICKS(next_change));
            continue;
        }
        unsigned count = MIN(CHUNK_ROWS, ROWS - row);
        int err = send_rows(job.pixels, row, count);
        row += count;
        if (err) {
            /* Some rows may already be on glass. DISP stays low until a
             * subsequent write completes every row of the replacement frame. */
            panel_guard_blank();
        }
        if (err || row == ROWS) {
            writing = false;
            finish(err);
        }
    }
}

/*
 * The stack gets a section name of its own. Zephyr's stack macros build the
 * name from the source path, and the assembler rejects a path with a space.
 * On Windows that happens even in a build through a junction without one,
 * because the compiler resolves the junction to the real path.
 */
static Z_KERNEL_STACK_DEFINE_IN(link_stack, 1024, Z_GENERIC_SECTION(.noinit.memory_lcd_link));
static struct k_thread link_thread;

static int run(enum job_kind kind, const uint8_t *pixels)
{
    static bool serving;
    if (!serving) {
        /* Runs ahead of every waiting application thread. A cooperative
         * thread that is already running still delays a polarity command
         * until it blocks. */
        k_tid_t link = k_thread_create(&link_thread, link_stack, K_KERNEL_STACK_SIZEOF(link_stack),
                                       serve, NULL, NULL, NULL, K_PRIO_COOP(1), 0, K_NO_WAIT);
        (void)k_thread_name_set(link, "memory_lcd");
        serving = true;
    }
    job.kind = kind;
    job.pixels = pixels;
    k_sem_give(&job_ready);
    (void)k_sem_take(&job_done, K_FOREVER);
    return job.result;
}

int memory_lcd_start(struct k_work *fault_work, bool (*cancelled)(void))
{
    report_fault = fault_work;
    power_revoked = cancelled;
    return run(JOB_START, NULL);
}

bool memory_lcd_faulted(void)
{
    return atomic_get(&fault) != HEALTHY;
}

int memory_lcd_write(const uint8_t *pixels)
{
    return run(JOB_WRITE, pixels);
}

int memory_lcd_stop(void)
{
    return run(JOB_STOP, NULL);
}
