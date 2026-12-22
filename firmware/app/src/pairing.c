#include <errno.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/hci_types.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#ifdef CONFIG_SOC_NRF52840
#include <hal/nrf_power.h>
#endif

#include "inky_view.h"
#include "pairing.h"

LOG_MODULE_REGISTER(pocketpet_pairing, LOG_LEVEL_INF);

#define CLEAR_HOLD_MS 10000
#define BUTTON_POLL_MS 25
/* Time to read the code on the tag and type it on the phone. */
#define PAIRING_TIME_MS (60 * MSEC_PER_SEC)
#define REQUIRED_LEVEL (IS_ENABLED(CONFIG_POCKETPET_PASSKEY) ? BT_SECURITY_L3 : BT_SECURITY_L2)

static const struct gpio_dt_spec button = GPIO_DT_SPEC_GET(DT_ALIAS(sw0), gpios);
static atomic_t held_since_boot;
static int64_t watch_began;

static struct k_spinlock lock;
static int64_t window_ends;
/* The link that has not reached REQUIRED_LEVEL, with a reference held. */
static struct bt_conn *unsecured;
static int64_t secure_by;
static void drop_unsecured(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(drop_work, drop_unsecured);

static void poll_button(struct k_timer *timer)
{
    if (gpio_pin_get_dt(&button) != 1) {
        atomic_set(&held_since_boot, false);
        k_timer_stop(timer);
    }
}
static K_TIMER_DEFINE(button_poll, poll_button, NULL);

void pairing_watch_boot_button(void)
{
#ifdef CONFIG_SOC_NRF52840
    /* A button pressed in a bag must not clear the pairing after a watchdog
     * or other warm reset. Only a power-up leaves this register at zero. */
    if (nrf_power_resetreas_get(NRF_POWER) != 0) {
        return;
    }
#endif
    if (!gpio_is_ready_dt(&button) || gpio_pin_configure_dt(&button, GPIO_INPUT) != 0 ||
        gpio_pin_get_dt(&button) != 1) {
        return;
    }
    watch_began = k_uptime_get();
    atomic_set(&held_since_boot, true);
    k_timer_start(&button_poll, K_MSEC(BUTTON_POLL_MS), K_MSEC(BUTTON_POLL_MS));
}

bool pairing_clear_requested(void)
{
    while (atomic_get(&held_since_boot) && k_uptime_get() - watch_began < CLEAR_HOLD_MS) {
        k_msleep(BUTTON_POLL_MS);
    }
    k_timer_stop(&button_poll);
    return atomic_get(&held_since_boot);
}

void pairing_button_pressed(void)
{
    k_spinlock_key_t key = k_spin_lock(&lock);
    window_ends = k_uptime_get() + CONFIG_POCKETPET_PAIRING_WINDOW_S * MSEC_PER_SEC;
    k_spin_unlock(&lock, key);
}

#ifdef CONFIG_POCKETPET_PASSKEY
/* Bluetooth callbacks hand the code to the system workqueue, which owns the view. */
static atomic_t passkey = ATOMIC_INIT(INKY_NO_PASSKEY);
static void draw_passkey(struct k_work *work)
{
    ARG_UNUSED(work);
    inky_view_passkey((int32_t)atomic_get(&passkey));
}
static K_WORK_DEFINE(passkey_work, draw_passkey);

static void show_passkey(int32_t code)
{
    if (atomic_set(&passkey, code) != code) {
        k_work_submit(&passkey_work);
    }
}

static void passkey_display(struct bt_conn *conn, unsigned int code)
{
    ARG_UNUSED(conn);
    show_passkey((int32_t)code);
}

static void passkey_cancel(struct bt_conn *conn)
{
    ARG_UNUSED(conn);
    show_passkey(INKY_NO_PASSKEY);
}
#else
static void show_passkey(int32_t code)
{
    ARG_UNUSED(code);
}
#endif

/* IO capabilities from the pairing request, Core Spec Vol 3 Part H 3.5.1. */
static bool can_enter_passkey(const struct bt_conn_pairing_feat *feat)
{
    enum { KEYBOARD_ONLY = 2, KEYBOARD_DISPLAY = 4 };
    return feat->oob_data_flag == 0 &&
           (feat->io_capability == KEYBOARD_ONLY || feat->io_capability == KEYBOARD_DISPLAY);
}

static enum bt_security_err pairing_accept(struct bt_conn *conn,
                                           const struct bt_conn_pairing_feat *const feat)
{
    /* Without this check a peer could claim to have no keyboard, skip the
     * code and still take the only bond slot. */
    if (IS_ENABLED(CONFIG_POCKETPET_PASSKEY) && !can_enter_passkey(feat)) {
        LOG_WRN("Pairing refused: the peer cannot enter a code");
        return BT_SECURITY_ERR_AUTH_REQUIREMENT;
    }
    const int64_t now = k_uptime_get();
    k_spinlock_key_t key = k_spin_lock(&lock);
    const bool open = now < window_ends;
    if (open && conn == unsecured) {
        secure_by = now + PAIRING_TIME_MS;
    }
    k_spin_unlock(&lock, key);
    if (!open) {
        LOG_WRN("Pairing refused: press the button first");
        return BT_SECURITY_ERR_PAIR_NOT_ALLOWED;
    }
    return BT_SECURITY_ERR_SUCCESS;
}

static void pairing_complete(struct bt_conn *conn, bool bonded)
{
    ARG_UNUSED(conn);
    show_passkey(INKY_NO_PASSKEY);
    k_spinlock_key_t key = k_spin_lock(&lock);
    window_ends = 0;
    k_spin_unlock(&lock, key);
    LOG_INF("Paired, bonded %u", (unsigned)bonded);
}

static void pairing_failed(struct bt_conn *conn, enum bt_security_err reason)
{
    ARG_UNUSED(conn);
    show_passkey(INKY_NO_PASSKEY);
    LOG_WRN("Pairing failed (%d)", (int)reason);
}

int pairing_start(bool clear)
{
    static const struct bt_conn_auth_cb auth = {
        .pairing_accept = pairing_accept,
#ifdef CONFIG_POCKETPET_PASSKEY
        .passkey_display = passkey_display,
        .cancel = passkey_cancel,
#endif
    };
    static struct bt_conn_auth_info_cb info = {
        .pairing_complete = pairing_complete, .pairing_failed = pairing_failed,
    };
    int err = bt_conn_auth_cb_register(&auth);
    err = err ? err : bt_conn_auth_info_cb_register(&info);
    if (!err && clear) {
        err = bt_unpair(BT_ID_DEFAULT, BT_ADDR_LE_ANY);
        pairing_button_pressed();
        LOG_WRN("Paired phone cleared (%d)", err);
    }
    return err;
}

/* The tag has one connection. A peer that neither pairs nor restores its
 * bond would otherwise keep the owner's phone out for as long as it likes. */
static void drop_unsecured(struct k_work *work)
{
    ARG_UNUSED(work);
    k_spinlock_key_t key = k_spin_lock(&lock);
    struct bt_conn *conn = unsecured ? bt_conn_ref(unsecured) : NULL;
    const int64_t remaining = secure_by - k_uptime_get();
    k_spin_unlock(&lock, key);
    if (!conn) {
        return;
    }
    if (remaining > 0) {
        k_work_reschedule(&drop_work, K_MSEC(remaining));
    } else {
        int err = bt_conn_disconnect(conn, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
        LOG_WRN("Dropping a link that was never secured (%d)", err);
        if (err && err != -ENOTCONN) {
            k_work_reschedule(&drop_work, K_SECONDS(1));
        }
    }
    bt_conn_unref(conn);
}

static void forget_link(struct bt_conn *conn)
{
    k_spinlock_key_t key = k_spin_lock(&lock);
    const bool held = unsecured == conn;
    if (held) {
        unsecured = NULL;
    }
    k_spin_unlock(&lock, key);
    if (held) {
        (void)k_work_cancel_delayable(&drop_work);
        bt_conn_unref(conn);
    }
}

static void connected(struct bt_conn *conn, uint8_t err)
{
    if (err) {
        return;
    }
    k_spinlock_key_t key = k_spin_lock(&lock);
    unsecured = bt_conn_ref(conn);
    secure_by = k_uptime_get() + CONFIG_POCKETPET_UNSECURED_LINK_S * MSEC_PER_SEC;
    k_spin_unlock(&lock, key);
    k_work_reschedule(&drop_work, K_SECONDS(CONFIG_POCKETPET_UNSECURED_LINK_S));
}

static void disconnected(struct bt_conn *conn, uint8_t reason)
{
    ARG_UNUSED(reason);
    show_passkey(INKY_NO_PASSKEY);
    forget_link(conn);
}

static void security_changed(struct bt_conn *conn, bt_security_t level, enum bt_security_err err)
{
    if (!err && level >= REQUIRED_LEVEL) {
        forget_link(conn);
    }
}

BT_CONN_CB_DEFINE(pairing_connections) = {
    .connected = connected,
    .disconnected = disconnected,
    .security_changed = security_changed,
};
