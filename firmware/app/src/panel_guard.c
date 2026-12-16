#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>

#include "panel_guard.h"

/* Leave margin for the LF clock tolerance and the GPIO path to DISP at
 * the 1/57 s maximum shown phase. Nominal inversion is every 16 ms. */
#define GUARD_US 17300U
#define SUPPLY DT_COMPAT_GET_ANY_STATUS_OKAY(pocketpet_panel_supply)
enum display_state { DISARMED, BLANK, SHOWN };
static atomic_t display_state;
static int set_disp(void);
static void clear_disp(void);

bool panel_guard_visible(void)
{
    return atomic_get(&display_state) == SHOWN && !panel_guard_expired();
}

/* The caller excludes warning interrupts through the SHOW request. The
 * hardware deadline can still revoke the SET route while the CPU stalls. */
int panel_guard_show(void)
{
    if (atomic_get(&display_state) == DISARMED) { return -EIO; }
    int err = set_disp();
    if (!err) { atomic_set(&display_state, SHOWN); }
    return err;
}

void panel_guard_blank(void)
{
    atomic_cas(&display_state, SHOWN, BLANK);
    clear_disp();
}

#ifdef CONFIG_BOARD_POCKETPET_COMPACT_REVA
#include <gpiote_nrfx.h>
#include <hal/nrf_egu.h>
#include <hal/nrf_rtc.h>
#include <helpers/nrfx_gppi.h>

BUILD_ASSERT(DT_NODE_HAS_STATUS(DT_NODELABEL(rtc2), reserved));
BUILD_ASSERT(DT_NODE_HAS_STATUS(DT_NODELABEL(egu4), reserved));
BUILD_ASSERT(DT_GPIO_FLAGS(SUPPLY, show_gpios) == GPIO_ACTIVE_HIGH);
static nrfx_gpiote_t *const gpiote =
    &GPIOTE_NRFX_INST_BY_NODE(DT_PHANDLE(DT_GPIO_CTLR(SUPPLY, show_gpios), gpiote_instance));
#define SHOW_PIN NRF_DT_GPIOS_TO_PSEL(SUPPLY, show_gpios)
#define RTC_MASK 0x00ffffffU
#define GUARD_TICKS (GUARD_US * 32768U / USEC_PER_SEC)
static bool initialized;
static nrfx_gppi_group_handle_t show_group;

static int route_deadline(void)
{
    uint32_t timeout = nrf_rtc_event_address_get(NRF_RTC2, NRF_RTC_EVENT_COMPARE_0);
    uint32_t request = nrf_egu_event_address_get(NRF_EGU4, NRF_EGU_EVENT_TRIGGERED0);
    uint32_t clear = nrfx_gpiote_clr_task_address_get(gpiote, SHOW_PIN);
    uint32_t set = nrfx_gpiote_set_task_address_get(gpiote, SHOW_PIN);
    nrfx_gppi_handle_t cutoff, show;
    int err = nrfx_gppi_group_alloc(nrfx_gppi_domain_id_get(request), &show_group);
    if (err) { return err; }
    err = nrfx_gppi_conn_alloc(timeout, clear, &cutoff);
    if (err) { goto free_group; }
    err = nrfx_gppi_conn_alloc(request, set, &show);
    if (err) { goto free_cutoff; }
    err = nrfx_gppi_group_ep_add(show_group, request);
    if (!err) {
        err = nrfx_gppi_ep_attach(nrfx_gppi_group_task_dis_addr(show_group), cutoff);
    }
    if (err) {
        nrfx_gppi_conn_free(request, set, show);
        goto free_cutoff;
    }
    nrfx_gppi_conn_enable(cutoff);
    return 0;
free_cutoff:
    nrfx_gppi_conn_free(timeout, clear, cutoff);
free_group:
    nrfx_gppi_group_free(show_group);
    return err;
}

int panel_guard_init(void)
{
    if (initialized) { return 0; }
    uint8_t channel;
    int err = nrfx_gpiote_channel_alloc(gpiote, &channel);
    if (err) { return err; }
    const nrfx_gpiote_output_config_t output = {
        .drive = NRF_GPIO_PIN_S0S1, .input_connect = NRF_GPIO_PIN_INPUT_DISCONNECT,
        .pull = NRF_GPIO_PIN_NOPULL,
    };
    const nrfx_gpiote_task_config_t task = {
        .task_ch = channel, .polarity = NRF_GPIOTE_POLARITY_HITOLO, .init_val = 0,
    };
    err = nrfx_gpiote_output_configure(gpiote, SHOW_PIN, &output, &task);
    if (!err) {
        err = route_deadline();
        if (!err) {
            nrf_rtc_task_trigger(NRF_RTC2, NRF_RTC_TASK_STOP);
            nrf_rtc_event_disable(NRF_RTC2, NRF_RTC_INT_COMPARE0_MASK);
            nrf_rtc_prescaler_set(NRF_RTC2, 0);
            nrfx_gpiote_out_task_enable(gpiote, SHOW_PIN);
            initialized = true;
            return 0;
        }
        (void)nrfx_gpiote_pin_uninit(gpiote, SHOW_PIN);
    }
    (void)nrfx_gpiote_channel_free(gpiote, channel);
    return err;
}

void panel_guard_begin(void)
{
    nrf_rtc_event_clear(NRF_RTC2, NRF_RTC_EVENT_COMPARE_0);
    nrf_egu_event_clear(NRF_EGU4, NRF_EGU_EVENT_TRIGGERED0);
    nrfx_gppi_group_enable(show_group);
    nrf_rtc_task_trigger(NRF_RTC2, NRF_RTC_TASK_START);
    atomic_set(&display_state, BLANK);
}

uint32_t panel_guard_now(void) { return nrf_rtc_counter_get(NRF_RTC2); }
bool panel_guard_expired(void) { return nrf_rtc_event_check(NRF_RTC2, NRF_RTC_EVENT_COMPARE_0); }

bool panel_guard_renew(uint32_t command_start)
{
    if (panel_guard_expired() || ((panel_guard_now() - command_start) & RTC_MASK) >= GUARD_TICKS - 3) {
        return false;
    }
    /* Keep the previous compare live until the new CC is installed. An
     * expiry racing this write is sticky and the PPI clear needs no ISR. */
    nrf_rtc_cc_set(NRF_RTC2, 0, (command_start + GUARD_TICKS) & RTC_MASK);
    nrf_rtc_event_enable(NRF_RTC2, NRF_RTC_INT_COMPARE0_MASK);
    return !panel_guard_expired() && ((panel_guard_now() - command_start) & RTC_MASK) < GUARD_TICKS - 2;
}

static void clear_disp(void)
{
    nrfx_gpiote_clr_task_trigger(gpiote, SHOW_PIN);
}

static int set_disp(void)
{
    if (!panel_guard_expired()) {
        /* A stall between the level check and this task cannot relight DISP:
         * the RTC event both clears the output and disables the SET route. */
        nrf_egu_task_trigger(NRF_EGU4, NRF_EGU_TASK_TRIGGER0);
        if (!panel_guard_expired()) { return 0; }
        clear_disp();
    }
    return -ETIMEDOUT;
}

void panel_guard_end(void)
{
    atomic_set(&display_state, DISARMED);
    nrfx_gppi_group_disable(show_group);
    clear_disp();
    nrf_rtc_event_disable(NRF_RTC2, NRF_RTC_INT_COMPARE0_MASK);
    nrf_rtc_task_trigger(NRF_RTC2, NRF_RTC_TASK_STOP);
}
#else
/* On the emulated panel a timer ISR models the independent RTC-to-GPIO
 * connection. The production guard also works when flash stalls all ISRs. */
static atomic_t expired;
#if DT_NODE_EXISTS(SUPPLY)
static const struct gpio_dt_spec show = GPIO_DT_SPEC_GET(SUPPLY, show_gpios);
#endif

int panel_guard_init(void)
{
#if DT_NODE_EXISTS(SUPPLY)
    return gpio_pin_configure_dt(&show, GPIO_OUTPUT_INACTIVE);
#else
    return 0;
#endif
}

static void clear_disp(void)
{
#if DT_NODE_EXISTS(SUPPLY)
    (void)gpio_pin_set_dt(&show, 0);
#endif
}
static void expire(struct k_timer *timer)
{
    ARG_UNUSED(timer);
    atomic_set(&expired, 1);
    panel_guard_blank();
}
static K_TIMER_DEFINE(deadline, expire, NULL);
void panel_guard_begin(void)
{
    atomic_clear(&expired);
    atomic_set(&display_state, BLANK);
}
uint32_t panel_guard_now(void) { return k_uptime_ticks(); }
bool panel_guard_expired(void) { return atomic_get(&expired) != 0; }
bool panel_guard_renew(uint32_t command_start)
{
    int64_t now = k_uptime_ticks();
    uint32_t elapsed = (uint32_t)now - command_start;
    uint32_t limit = k_us_to_ticks_floor32(GUARD_US);
    if (panel_guard_expired() || elapsed + 1 >= limit) { return false; }
    k_timer_start(&deadline, K_TIMEOUT_ABS_TICKS(now - elapsed + limit - 1), K_NO_WAIT);
    return !panel_guard_expired();
}
static int set_disp(void)
{
    if (panel_guard_expired()) { return -ETIMEDOUT; }
#if DT_NODE_EXISTS(SUPPLY)
    return gpio_pin_set_dt(&show, 1);
#else
    return 0;
#endif
}
void panel_guard_end(void)
{
    atomic_set(&display_state, DISARMED);
    clear_disp();
    k_timer_stop(&deadline);
}
#endif
