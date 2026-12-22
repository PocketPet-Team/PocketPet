/*
 * PocketPet tag application for bench bring-up on the nRF52840 DK.
 *
 * Every input (button, Bluetooth callbacks, timers) is queued and applied to
 * the portable state machines from one work item, so pet_step(),
 * adv_policy_step() and sync_policy_step() always see events in order and
 * never run concurrently.
 * The board's LED1 stands in for the display and LED2 for the haptic motor
 * until those drivers exist. The same work item keeps the PPK2 marker lines in
 * step with the state machines.
 */

#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/sys/atomic.h>

#include "bench_peripherals.h"
#ifdef CONFIG_SOC_FAMILY_NORDIC_NRF
#include "lf_clock.h"
#endif
#include "panel.h"
#include "marker.h"
#include "markers.h"
#include "pet_service.h"
#include "tag.h"
#include "tag_queue.h"
#ifdef CONFIG_POCKETPET_COMPANION
#include <zephyr/settings/settings.h>
#include <zephyr/sys/reboot.h>
#include "companion.h"
#include "pairing.h"
#include "pet_care.h"
#include "watchdog.h"
#else
#include "press_filter.h"
#endif

LOG_MODULE_REGISTER(pocketpet, LOG_LEVEL_INF);

#ifdef CONFIG_POCKETPET_RQ2
/* The GAP worker uses these same values for the PPCP and its update request. */
BUILD_ASSERT(CONFIG_BT_PERIPHERAL_PREF_MIN_INT == CONFIG_BT_PERIPHERAL_PREF_MAX_INT);
BUILD_ASSERT(IN_RANGE(CONFIG_BT_PERIPHERAL_PREF_MAX_INT, 6, 3200));
BUILD_ASSERT(IN_RANGE(CONFIG_BT_PERIPHERAL_PREF_TIMEOUT, 10, 3200));
BUILD_ASSERT(CONFIG_BT_PERIPHERAL_PREF_TIMEOUT * 4 >
             (CONFIG_BT_PERIPHERAL_PREF_LATENCY + 1) * CONFIG_BT_PERIPHERAL_PREF_MAX_INT);
BUILD_ASSERT(!IS_ENABLED(CONFIG_BT_CTLR_TX_PWR_DYNAMIC_CONTROL));
BUILD_ASSERT(!IS_ENABLED(CONFIG_BT_TRANSMIT_POWER_CONTROL));
BUILD_ASSERT(!IS_ENABLED(CONFIG_BT_CTLR_LE_POWER_CONTROL));
#endif

#define BUTTON_LOCKOUT_MS 50
/* U5 has no completion output. Poll only during a gated Find. */
#define GO_POLL_MS 10
static struct k_spinlock queue_lock;
static struct tag_queue event_queue;
/* Under queue_lock, all queued Finds belong to the same warning generation. */
static uint32_t queued_find_generation;

static const struct gpio_dt_spec button = GPIO_DT_SPEC_GET(DT_ALIAS(sw0), gpios);
static const struct gpio_dt_spec display_led = GPIO_DT_SPEC_GET_OR(DT_ALIAS(led0), gpios, {0});
static const struct gpio_dt_spec haptic_led = GPIO_DT_SPEC_GET_OR(DT_ALIAS(led1), gpios, {0});
static struct gpio_callback button_callback;

static const struct bt_data advertising_data[] = {
    BT_DATA_BYTES(BT_DATA_FLAGS, BT_LE_AD_GENERAL | BT_LE_AD_NO_BREDR),
    BT_DATA(BT_DATA_NAME_COMPLETE, CONFIG_BT_DEVICE_NAME, sizeof(CONFIG_BT_DEVICE_NAME) - 1),
};
static const struct bt_data scan_response_data[] = {
    BT_DATA_BYTES(BT_DATA_UUID128_ALL, PET_SERVICE_UUID_VAL),
};

/* Owned by the event work item. */
static struct tag tag;
/* The controller can reject a requested interval. Track what actually started
 * for the PPK2 marker and keep the request until it succeeds or a link forms. */
static enum adv_phase on_air;
static struct adv_action pending_adv;
static unsigned int adv_retry_ms;
static unsigned int state_retry_ms;
static unsigned int motor_stop_retry_ms;
static int64_t find_stop_at_ms;

/* Shared with the Bluetooth RX thread. */
static struct k_spinlock link_lock;
static struct marker_transfers transfers;
static struct bt_conn *current_conn;
static atomic_t notifications_enabled;
#ifdef CONFIG_POCKETPET_INKY
static bool secure_this_link, identity_checked, have_peer;
static bt_addr_le_t last_peer;
#endif

static void process_events(struct k_work *work);
static void try_advertising(struct k_work *work);
static void switch_timer_expired(struct k_work *work);
static void routine_sync_due(struct k_work *work);
static void hold_timer_expired(struct k_work *work);
static void find_indication_done(struct k_work *work);

static K_WORK_DEFINE(event_work, process_events);
static K_WORK_DELAYABLE_DEFINE(adv_retry, try_advertising);
static K_WORK_DELAYABLE_DEFINE(switch_timer, switch_timer_expired);
static K_WORK_DELAYABLE_DEFINE(routine_sync_timer, routine_sync_due);
static K_WORK_DELAYABLE_DEFINE(hold_timer, hold_timer_expired);
static K_WORK_DELAYABLE_DEFINE(find_indication_timer, find_indication_done);

#ifdef CONFIG_POCKETPET_COMPANION
static int show_pet(uint8_t mood, uint8_t fullness, uint8_t phase)
{
    if (IS_ENABLED(CONFIG_POCKETPET_PANEL)) {
        return panel_companion(mood, fullness, phase);
    }
    return gpio_pin_set_dt(&display_led, phase >= CARE_ATTENTIVE);
}
#endif

/* Safe from interrupts and any thread. Returns false if the event was dropped. */
static bool queue_event(enum tag_event event)
{
    k_spinlock_key_t key = k_spin_lock(&queue_lock);
    if (event == TAG_FIND && IS_ENABLED(CONFIG_POCKETPET_MOTOR)) {
        uint32_t generation = motor_warning_generation();
        if (!motor_can_start(generation)) {
            k_spin_unlock(&queue_lock, key);
            return false;
        }
        /* Finds still queued from before a warning edge are void. Dropping
         * them here lets one stamp describe every Find in the queue. */
        if (generation != queued_find_generation) {
            tag_queue_discard_finds(&event_queue);
            queued_find_generation = generation;
        }
    }
    bool queued = tag_queue_push(&event_queue, event);
    k_spin_unlock(&queue_lock, key);
    if (!queued) {
        LOG_ERR("Event queue full, dropped event %d", (int)event);
        return false;
    }
    k_work_submit(&event_work);
    return true;
}

static void try_advertising(struct k_work *work)
{
    ARG_UNUSED(work);
    if (!pending_adv.start) {
        return;
    }
    const uint16_t interval_units = pending_adv.interval_units;
    const struct bt_le_adv_param param =
        BT_LE_ADV_PARAM_INIT(BT_LE_ADV_OPT_CONN, interval_units, interval_units, NULL);

    int err = 0;
    if (on_air != ADV_PHASE_STOPPED) {
        err = bt_le_adv_stop();
        if (!err) {
            on_air = ADV_PHASE_STOPPED;
            markers_set_state(MARKER_STATE_IDLE);
        }
    }
    if (!err) {
        err = bt_le_adv_start(&param, advertising_data, ARRAY_SIZE(advertising_data),
                              scan_response_data, ARRAY_SIZE(scan_response_data));
    }
    if (err) {
        if (!adv_retry_ms) {
            LOG_WRN("Advertising interval change failed (%d), retrying", err);
        }
        adv_retry_ms = adv_retry_ms ? MIN(2 * adv_retry_ms, 5000U) : 100;
        markers_set_state(marker_state_for(false, on_air));
        (void)k_work_reschedule(&adv_retry, K_MSEC(adv_retry_ms));
        return;
    }
    adv_retry_ms = 0;
    on_air = tag.advertising.phase;
    markers_set_state(marker_state_for(false, on_air));
    if (pending_adv.arm_switch_timer) {
        /* The matched fast window starts when the controller accepts the rate. */
        uint32_t duration = tag.advertising.config.fast_duration_ms;
        tag.advertising.switch_deadline_ms = (uint64_t)k_uptime_get() + duration;
        (void)k_work_reschedule(&switch_timer, K_MSEC(duration));
    }
    pending_adv.start = false;
    LOG_INF("Advertising every %u.%03u ms", (interval_units * 625U) / 1000U,
            (interval_units * 625U) % 1000U);
}

static void apply_adv_action(const struct adv_action *action, enum tag_event event)
{
    if (event == TAG_CONNECTED) {
        /* A connection automatically stops the controller's advertiser. */
        on_air = ADV_PHASE_STOPPED;
        pending_adv.start = false;
        adv_retry_ms = 0;
        (void)k_work_cancel_delayable(&adv_retry);
        (void)k_work_cancel_delayable(&switch_timer);
    } else if (action->start) {
        pending_adv = *action;
        try_advertising(NULL);
    }
}

static void state_sent(uintptr_t generation)
{
    k_spinlock_key_t key = k_spin_lock(&link_lock);
    marker_transfer_end(&transfers, generation);
    markers_set_event(MARKER_EVENT_TRANSFER, transfers.outstanding != 0);
    k_spin_unlock(&link_lock, key);
}

static int send_state(void)
{
    k_spinlock_key_t key = k_spin_lock(&link_lock);
    if (!current_conn || !atomic_get(&notifications_enabled)) {
        k_spin_unlock(&link_lock, key);
        return -ENOTCONN;
    }
    struct bt_conn *conn = bt_conn_ref(current_conn);
    uintptr_t generation = marker_transfer_begin(&transfers);
    markers_set_event(MARKER_EVENT_TRANSFER, true);
    k_spin_unlock(&link_lock, key);

    int err = pet_service_notify_state(conn, generation);
    if (err) {
        state_sent(generation);
    }
    bt_conn_unref(conn);
    return err;
}

static void submit_state(uint32_t updates, uint64_t now_ms)
{
    int err = send_state();
    if (!err) {
        if (state_retry_ms) {
            (void)k_work_cancel_delayable(&hold_timer);
        }
        state_retry_ms = 0;
        return;
    }

    /* Dispatch tentatively flushed this batch. Keep its snapshot due so a
     * Find, a restored subscription or the retry timer can submit it again. */
    tag.pet.routine_sync_pending = true;
    tag.sync.pending_updates = MAX(1U, updates);
    tag.sync.hold_deadline_ms = now_ms;
    if (!state_retry_ms) {
        LOG_WRN("State notification failed (%d)", err);
    }
    if (err == -ENOMEM || err == -ENOBUFS || err == -EAGAIN || err == -EBUSY) {
        state_retry_ms = state_retry_ms ? MIN(2 * state_retry_ms, 1000U) : 25;
        (void)k_work_reschedule(&hold_timer, K_MSEC(state_retry_ms));
    }
}

static k_timeout_t next_find_check(int64_t remaining_ms)
{
    if (IS_ENABLED(CONFIG_POCKETPET_HAPTIC_INTERLOCK)) {
        remaining_ms = MIN(remaining_ms, GO_POLL_MS);
    }
    return K_MSEC(remaining_ms);
}

static void apply_pet_action(enum pet_action action, uint32_t find_generation)
{
    switch (action) {
    case PET_ACTION_REFRESH_DISPLAY:
        if (IS_ENABLED(CONFIG_POCKETPET_COMPANION)) {
            break; /* The authoritative companion phase drives both outputs. */
        }
        if (IS_ENABLED(CONFIG_POCKETPET_PANEL)) {
            if (panel_present(tag.pet.mood, true) != 0) {
                LOG_WRN("Button frame write failed");
            }
        } else {
            (void)gpio_pin_toggle_dt(&display_led);
        }
        LOG_INF("Display refresh, mood %u", tag.pet.mood);
        break;
    case PET_ACTION_START_HAPTIC:
#ifdef CONFIG_POCKETPET_COMPANION
        if (!companion_allows_find()) {
            break;
        }
#endif
        /* A board that would veto the effect gets no marker edge, so the
         * request scores as a missed Find instead of a played one. */
        if (IS_ENABLED(CONFIG_POCKETPET_MOTOR) && !motor_can_start(find_generation)) {
            LOG_WRN("Find vetoed by the board");
            break;
        }
#ifdef CONFIG_POCKETPET_COMPANION
        if (IS_ENABLED(CONFIG_POCKETPET_MOTOR)) {
            companion_set_motor_state(true, CONFIG_POCKETPET_FIND_INDICATION_MS);
        }
#endif
        if ((IS_ENABLED(CONFIG_POCKETPET_MOTOR) ? motor_start(find_generation) :
             gpio_pin_set_dt(&haptic_led, 1)) != 0) {
            if (IS_ENABLED(CONFIG_POCKETPET_MOTOR)) {
                /* A failed I2C transaction leaves the actual GO bit uncertain. */
                find_stop_at_ms = k_uptime_get();
                k_work_reschedule(&find_indication_timer, K_NO_WAIT);
            } else {
                markers_set_event(MARKER_EVENT_HAPTIC, false);
            }
            LOG_ERR("Find feedback failed");
            break;
        }
        /* D3 records a successful driver start. A rejected I2C command must
         * not supply an onset edge to a firmware-proxy trial. */
        markers_set_event(MARKER_EVENT_HAPTIC, true);
        find_stop_at_ms = k_uptime_get() + CONFIG_POCKETPET_FIND_INDICATION_MS;
        (void)k_work_reschedule(&find_indication_timer, next_find_check(CONFIG_POCKETPET_FIND_INDICATION_MS));
#ifdef CONFIG_POCKETPET_INKY
        companion_indication(INKY_FIND_ACCEPTED);
#endif
        LOG_INF("Find indication");
        break;
    case PET_ACTION_NONE:
    default:
        break;
    }
}

static void process_events(struct k_work *work)
{
    ARG_UNUSED(work);
    enum tag_event event;

    for (;;) {
        k_spinlock_key_t key = k_spin_lock(&queue_lock);
        bool available = tag_queue_pop(&event_queue, &event);
        uint32_t find_generation = queued_find_generation;
        k_spin_unlock(&queue_lock, key);
        if (!available) {
            break;
        }
        if (event == TAG_FIND && IS_ENABLED(CONFIG_POCKETPET_MOTOR) &&
            !motor_can_start(find_generation)) {
            /* The battery warning changed after this Find was accepted. It
             * gets no haptic marker, so it scores as a missed Find. */
            LOG_WRN("Find cancelled by a battery warning");
            continue;
        }
        if (event == TAG_SWITCH_TIMER && on_air != ADV_PHASE_FAST) {
            continue; /* A queued timer from an earlier advertising window. */
        }
        const uint64_t now_ms = (uint64_t)k_uptime_get();
        const struct tag_actions actions =
            tag_dispatch(&tag, event, now_ms, atomic_get(&notifications_enabled));
        pet_service_set_mood(tag.pet.mood);
        apply_pet_action(actions.feedback, find_generation);
        if (!IS_ENABLED(CONFIG_POCKETPET_COMPANION) && IS_ENABLED(CONFIG_POCKETPET_PANEL) && event == TAG_UPDATE_DUE &&
            panel_present(tag.pet.mood, false) != 0) {
            LOG_WRN("Routine frame write failed");
        }
        if (event == TAG_BUTTON) {
            markers_set_event(MARKER_EVENT_BUTTON, false);
        }
#ifdef CONFIG_POCKETPET_COMPANION
        if (event == TAG_TOUCH_DOWN) {
            companion_touch();
            pairing_button_pressed();
            markers_set_event(MARKER_EVENT_BUTTON, false);
        } else if (event == TAG_LOCAL_MEAL) {
            companion_local_meal();
        }
        companion_update_mood(tag.pet.mood, event == TAG_BUTTON);
#ifdef CONFIG_POCKETPET_INKY
        if (event == TAG_COMPANION_RETURNED && tag.pet.connected) {
            companion_indication(INKY_PEER_RETURNED);
        } else if (event == TAG_DISCONNECTED || event == TAG_DISCONNECTED_PENDING) {
            companion_indication(INKY_PEER_LOST);
        }
#endif
#endif
        apply_adv_action(&actions.advertising, event);
        if (actions.sync.cancel_hold_timer) {
            (void)k_work_cancel_delayable(&hold_timer);
            if (!tag.sync.link_ready) {
                state_retry_ms = 0;
            }
        }
        if (actions.sync.arm_hold_timer) {
            (void)k_work_reschedule(&hold_timer, K_MSEC(actions.sync.hold_deadline_ms - now_ms));
        }
        if (actions.send_state) {
            submit_state(actions.sync.flushed_updates, now_ms);
        }
        markers_set_state(marker_state_for(tag.pet.connected, on_air));
    }
}

static void switch_timer_expired(struct k_work *work)
{
    ARG_UNUSED(work);
    queue_event(TAG_SWITCH_TIMER);
}

static void routine_sync_due(struct k_work *work)
{
    ARG_UNUSED(work);
    queue_event(TAG_UPDATE_DUE);
    (void)k_work_schedule(&routine_sync_timer, K_SECONDS(CONFIG_POCKETPET_ROUTINE_SYNC_PERIOD_S));
}

static void hold_timer_expired(struct k_work *work)
{
    ARG_UNUSED(work);
    queue_event(TAG_HOLD_TIMER);
}

static void find_indication_done(struct k_work *work)
{
    ARG_UNUSED(work);
    int64_t remaining = find_stop_at_ms - k_uptime_get();
    if (remaining > 0 &&
        !(IS_ENABLED(CONFIG_POCKETPET_HAPTIC_INTERLOCK) && motor_playback_finished())) {
        k_work_reschedule(&find_indication_timer, next_find_check(remaining));
        return;
    }
    if (IS_ENABLED(CONFIG_POCKETPET_MOTOR)) {
        if (motor_stop() != 0) {
            if (!motor_stop_retry_ms) {
                LOG_ERR("Find playback stop failed, retrying");
            }
            motor_stop_retry_ms = motor_stop_retry_ms ? MIN(2U * motor_stop_retry_ms, 1000U) : 25U;
            k_work_reschedule(&find_indication_timer, K_MSEC(motor_stop_retry_ms));
            return;
        }
        motor_stop_retry_ms = 0;
#ifdef CONFIG_POCKETPET_COMPANION
        companion_set_motor_state(false, BUTTON_LOCKOUT_MS);
#endif
    } else {
        (void)gpio_pin_set_dt(&haptic_led, 0);
    }
    markers_set_event(MARKER_EVENT_HAPTIC, false);
}

/* The board removed the motor's drive. Stop now so the haptic marker and the
 * motion mask end with the vibration and record the truncated effect. */
static void find_cut_short(void)
{
    LOG_WRN("Find effect truncated by battery warning");
    find_stop_at_ms = k_uptime_get();
    (void)k_work_reschedule(&find_indication_timer, K_NO_WAIT);
}

#ifdef CONFIG_POCKETPET_COMPANION
/* Acknowledge the first edge immediately. Classify exactly once after a stable
 * release using edge timestamps, so flash or workqueue latency cannot turn a tap into a hold. */
static struct k_spinlock gesture_lock;
static struct care_button gesture;
static void finish_press(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(release_work, finish_press);
static void submit_gesture(enum care_gesture result)
{
    if (result != CARE_NO_GESTURE) {
        (void)queue_event(result == CARE_HOLD ? TAG_LOCAL_MEAL : TAG_BUTTON);
    }
}

static void finish_press(struct k_work *work)
{
    ARG_UNUSED(work);
    k_spinlock_key_t key = k_spin_lock(&gesture_lock);
    uint64_t now = k_uptime_get();
    submit_gesture(care_button_finish(&gesture, now, BUTTON_LOCKOUT_MS,
                                      CONFIG_POCKETPET_HOLD_MS));
    if (gesture.releasing) {
        (void)k_work_reschedule(&release_work, K_MSEC(BUTTON_LOCKOUT_MS - (now - gesture.up_ms)));
    }
    k_spin_unlock(&gesture_lock, key);
}
#endif

static void button_pressed(const struct device *port, struct gpio_callback *callback,
                           uint32_t pins)
{
    ARG_UNUSED(port);
    ARG_UNUSED(callback);
    ARG_UNUSED(pins);
#ifdef CONFIG_POCKETPET_COMPANION
    const int level = gpio_pin_get_dt(&button);
    if (level < 0) { return; }
    k_spinlock_key_t key = k_spin_lock(&gesture_lock);
    struct care_button_edges edges = care_button_edge(&gesture, level != 0, k_uptime_get(),
                                                       BUTTON_LOCKOUT_MS, CONFIG_POCKETPET_HOLD_MS);
    submit_gesture(edges.released);
    if (edges.touched) {
        markers_set_event(MARKER_EVENT_BUTTON, true);
        if (!queue_event(TAG_TOUCH_DOWN)) {
            markers_set_event(MARKER_EVENT_BUTTON, false);
        }
    }
    if (gesture.releasing) {
        (void)k_work_reschedule(&release_work, K_MSEC(BUTTON_LOCKOUT_MS));
    }
    k_spin_unlock(&gesture_lock, key);
#else
    static struct press_filter filter;

    // The first edge is acted on at once; bounce after it or after the release is ignored.
    const int level = gpio_pin_get_dt(&button);
    if (level < 0 || !press_filter_edge(&filter, level != 0, k_uptime_get(), BUTTON_LOCKOUT_MS)) {
        return;
    }
    // Raised here so the marker covers the wait for the work item as well.
    markers_set_event(MARKER_EVENT_BUTTON, true);
    if (!queue_event(TAG_BUTTON)) {
        markers_set_event(MARKER_EVENT_BUTTON, false);
    }
#endif
}

static void log_connection_parameters(struct bt_conn *conn, const char *when)
{
    struct bt_conn_info info;

    if (bt_conn_get_info(conn, &info) == 0) {
        LOG_INF("%s: interval %u us, latency %u, timeout %u ms", when, info.le.interval_us,
                info.le.latency, info.le.timeout * 10U);
#ifdef CONFIG_POCKETPET_RQ2
        const unsigned int target_us = CONFIG_BT_PERIPHERAL_PREF_MIN_INT * 1250U;
        LOG_INF("RQ2 target_us=%u active_us=%u target_latency=%u active_latency=%u "
                "configured_tx_dbm=%d match=%u",
                target_us, info.le.interval_us, (unsigned)CONFIG_BT_PERIPHERAL_PREF_LATENCY,
                info.le.latency, CONFIG_BT_CTLR_TX_PWR_DBM,
                (unsigned)(info.le.interval_us == target_us &&
                           info.le.latency == CONFIG_BT_PERIPHERAL_PREF_LATENCY));
#endif
    } else {
        LOG_WRN("Active connection parameters unavailable at %s", when);
    }
}

static void connected(struct bt_conn *conn, uint8_t err)
{
    if (err != 0) {
        LOG_WRN("Connection failed (0x%02x)", err);
        return;
    }
    k_spinlock_key_t key = k_spin_lock(&link_lock);
    current_conn = bt_conn_ref(conn);
#ifdef CONFIG_POCKETPET_INKY
    secure_this_link = false;
    identity_checked = false;
#endif
    k_spin_unlock(&link_lock, key);
    log_connection_parameters(conn, "Connected");
    // The pet learns of the link first, so the state marker goes straight from
    // advertising to connected without passing through idle.
    queue_event(TAG_CONNECTED);
}

static void disconnected(struct bt_conn *conn, uint8_t reason)
{
    ARG_UNUSED(conn);
    LOG_INF("Disconnected (0x%02x)", reason);
    atomic_set(&notifications_enabled, false);
    k_spinlock_key_t key = k_spin_lock(&link_lock);
    struct bt_conn *old_conn = current_conn;
    current_conn = NULL;
    bool pending = marker_transfers_lost(&transfers);
    markers_set_event(MARKER_EVENT_TRANSFER, false);
    k_spin_unlock(&link_lock, key);
    // Queue the loss before releasing the final reference can enable advertising.
    queue_event(pending ? TAG_DISCONNECTED_PENDING : TAG_DISCONNECTED);
    if (old_conn) {
        bt_conn_unref(old_conn);
    }
}

/*
 * Advertising restarts here rather than in disconnected(): until the
 * connection object is released, starting connectable advertising can fail.
 */
static void recycled(void)
{
    queue_event(TAG_CAN_ADVERTISE);
}

static void parameters_updated(struct bt_conn *conn, uint16_t interval, uint16_t latency,
                               uint16_t timeout)
{
    ARG_UNUSED(interval);
    ARG_UNUSED(latency);
    ARG_UNUSED(timeout);
#ifdef CONFIG_POCKETPET_RQ2
    pet_service_note_param_update();
#endif
    log_connection_parameters(conn, "Parameters updated");
}

#ifdef CONFIG_POCKETPET_INKY
/* Encryption can precede identity distribution on the initial pairing. Only
 * remember resolved identities; the phone's private address rotates. */
static void note_identity(const bt_addr_le_t *peer)
{
    if (!secure_this_link || identity_checked || !peer || !bt_addr_le_is_identity(peer)) {
        return;
    }
    identity_checked = true;
    if (have_peer && bt_addr_le_eq(peer, &last_peer)) {
        queue_event(TAG_COMPANION_RETURNED);
    }
    bt_addr_le_copy(&last_peer, peer);
    have_peer = true;
}

static void identity_resolved(struct bt_conn *conn, const bt_addr_le_t *rpa, const bt_addr_le_t *id)
{
    ARG_UNUSED(rpa);
    k_spinlock_key_t key = k_spin_lock(&link_lock);
    if (conn == current_conn) {
        note_identity(id);
    }
    k_spin_unlock(&link_lock, key);
}

static void security_changed(struct bt_conn *conn, bt_security_t level, enum bt_security_err err)
{
    if (err || level < BT_SECURITY_L2) {
        return;
    }
    const bt_addr_le_t *peer = bt_conn_get_dst(conn);
    k_spinlock_key_t key = k_spin_lock(&link_lock);
    if (conn == current_conn) {
        secure_this_link = true;
        note_identity(peer);
    }
    k_spin_unlock(&link_lock, key);
}
#endif

BT_CONN_CB_DEFINE(connection_callbacks) = {
#ifdef CONFIG_POCKETPET_INKY
    .security_changed = security_changed,
    .identity_resolved = identity_resolved,
#endif
    .connected = connected,
    .disconnected = disconnected,
    .recycled = recycled,
    .le_param_updated = parameters_updated,
};

static bool find_requested(void)
{
#ifdef CONFIG_POCKETPET_COMPANION
    if (!companion_allows_find()) {
        return false;
    }
#endif
    return queue_event(TAG_FIND);
}

static void notifications_changed(bool enabled)
{
    atomic_set(&notifications_enabled, enabled);
    queue_event(enabled ? TAG_SUBSCRIBED : TAG_UNSUBSCRIBED);
}

static const struct pet_service_callbacks service_callbacks = {
    .find_requested = find_requested,
    .notifications_changed = notifications_changed,
    .state_sent = state_sent,
};

static int init_gpio(void)
{
    if (!gpio_is_ready_dt(&button) ||
        (!IS_ENABLED(CONFIG_POCKETPET_PANEL) && !gpio_is_ready_dt(&display_led)) ||
        (!IS_ENABLED(CONFIG_POCKETPET_MOTOR) && !gpio_is_ready_dt(&haptic_led))) {
        return -ENODEV;
    }

    int err = 0;
    if (!IS_ENABLED(CONFIG_POCKETPET_PANEL)) {
        err = gpio_pin_configure_dt(&display_led, GPIO_OUTPUT_INACTIVE);
    }
    if (!err && !IS_ENABLED(CONFIG_POCKETPET_MOTOR)) {
        err = gpio_pin_configure_dt(&haptic_led, GPIO_OUTPUT_INACTIVE);
    }
    err = err ? err : gpio_pin_configure_dt(&button, GPIO_INPUT);
    if (err) { return err; }
#ifdef CONFIG_POCKETPET_COMPANION
    err = companion_start();
    if (err) { return err; }
#endif
    err = gpio_pin_interrupt_configure_dt(&button, GPIO_INT_EDGE_BOTH);
    if (err != 0) {
        return err;
    }
    gpio_init_callback(&button_callback, button_pressed, BIT(button.pin));
    return gpio_add_callback_dt(&button, &button_callback);
}

/* Report the LF clock that is running, not only the one configured. */
static void log_lf_clock(void)
{
#ifdef CONFIG_SOC_FAMILY_NORDIC_NRF
    static const char *const names[] = {
        [RQ2_CLOCK_STOPPED] = "not running", [RQ2_CLOCK_CRYSTAL] = "crystal",
        [RQ2_CLOCK_RC] = "RC", [RQ2_CLOCK_SYNTH] = "synthesized", [RQ2_CLOCK_UNKNOWN] = "unknown",
    };
    LOG_INF("LF clock: %s (configured %s)", names[active_lf_clock()],
            IS_ENABLED(CONFIG_CLOCK_CONTROL_NRF_K32SRC_RC) ? "RC" : "crystal");
#endif
}

/* A bench image stays down so the operator sees the failed boot. The daily
 * companion has no operator, so it restarts and tries again. */
static int startup_failed(void)
{
#ifdef CONFIG_POCKETPET_COMPANION
    LOG_ERR("Startup failed, restarting in a minute");
    k_sleep(K_SECONDS(60));
    sys_reboot(SYS_REBOOT_COLD);
#endif
    return 0;
}

int main(void)
{
    static const struct adv_policy_config adv_config = {
        .fast_interval_units = CONFIG_POCKETPET_ADV_FAST_INTERVAL,
        .slow_interval_units = CONFIG_POCKETPET_ADV_SLOW_INTERVAL,
        .fast_duration_ms = CONFIG_POCKETPET_ADV_FAST_DURATION_MS,
    };
    static const struct sync_policy_config sync_config = {
        .max_hold_ms = CONFIG_POCKETPET_SYNC_MAX_HOLD_MS,
    };
    const uint64_t now_ms = (uint64_t)k_uptime_get();

    if (!tag_init(&tag, &adv_config, &sync_config, now_ms)) {
        LOG_ERR("Invalid advertising configuration");
        return startup_failed();
    }

#ifdef CONFIG_POCKETPET_COMPANION
    if (watchdog_start() != 0) {
        LOG_ERR("Watchdog unavailable");
    }
    pairing_watch_boot_button();
#endif
    /* Before the first frame, so its pixel write is marked too. */
    int err = markers_init();
    if (err != 0) {
        LOG_ERR("Marker init failed (%d)", err);
        return startup_failed();
    }
    /* Configure the gate before the first frame. Reconfiguring the shared
     * warning input later would briefly disarm the panel's edge interrupt. */
    if (IS_ENABLED(CONFIG_POCKETPET_MOTOR) && motor_init(find_cut_short, pet_service_haptic_fault) != 0) {
        LOG_ERR("Motor initialization failed");
        return startup_failed();
    }

#ifdef CONFIG_POCKETPET_COMPANION
    /* Waits while the button is still down from power-up. The first frame
     * comes after it, so the pet appearing tells the user to let go. */
    const bool clear_pairing = pairing_clear_requested();
    if (companion_init(&tag.pet.mood, show_pet)) {
        LOG_ERR("Cannot load pet checkpoint");
        return startup_failed();
    }
#endif
    if (!IS_ENABLED(CONFIG_POCKETPET_COMPANION) && IS_ENABLED(CONFIG_POCKETPET_PANEL) &&
        panel_present(tag.pet.mood, false) != 0) {
        LOG_WRN("Initial frame deferred; continuing tag startup");
    }
    pet_service_set_mood(tag.pet.mood);
    err = init_gpio();
    if (err != 0) {
        LOG_ERR("GPIO init failed (%d)", err);
        return startup_failed();
    }

    motion_activity_handler on_activity = NULL;
#ifdef CONFIG_POCKETPET_COMPANION
    on_activity = companion_motion;
#endif
    if (IS_ENABLED(CONFIG_POCKETPET_MOTION) && motion_init(on_activity) != 0) {
        LOG_ERR("Motion initialization failed");
        return startup_failed();
    }
    int sleep_err = IS_ENABLED(CONFIG_POCKETPET_MOTION_SLEEP) ? motion_sleep() : 0;
    if (sleep_err) {
        LOG_ERR("BMA400 sleep unverified (%d); discard this power run", sleep_err);
    }

    pet_service_init(&service_callbacks, sleep_err != 0);
    err = bt_enable(NULL);
    if (err != 0) {
        LOG_ERR("Bluetooth init failed (%d)", err);
        return startup_failed();
    }
    log_lf_clock();
#ifdef CONFIG_POCKETPET_COMPANION
    if (settings_load_subtree("bt")) {
        LOG_ERR("Cannot restore Bluetooth bonds");
        return startup_failed();
    }
    err = pairing_start(clear_pairing);
    if (err != 0) {
        LOG_ERR("Pairing setup failed (%d)", err);
        return startup_failed();
    }
#endif

    // Boot counts as a lost link, so advertising starts at the fast rate.
    queue_event(TAG_CAN_ADVERTISE);
    (void)k_work_schedule(&routine_sync_timer, K_SECONDS(CONFIG_POCKETPET_ROUTINE_SYNC_PERIOD_S));
    return 0;
}
