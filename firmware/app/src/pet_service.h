#ifndef POCKETPET_PET_SERVICE_H
#define POCKETPET_PET_SERVICE_H

#include <stdbool.h>
#include <stdint.h>

#include <zephyr/bluetooth/uuid.h>

/*
 * Provisional 128-bit UUIDs for the PocketPet GATT service. They share one
 * random base and differ in the first 32 bits.
 */
#define PET_UUID_ENCODE(id) \
    BT_UUID_128_ENCODE(0xd0f80000U | (id), 0xb8bf, 0x4fa6, 0xa92b, 0xfad4ab69a07dULL)
#define PET_SERVICE_UUID_VAL PET_UUID_ENCODE(0x0001)
#define PET_STATE_UUID_VAL PET_UUID_ENCODE(0x0002)
#define PET_FIND_UUID_VAL PET_UUID_ENCODE(0x0003)
#define PET_RQ2_UUID_VAL PET_UUID_ENCODE(0x0004)
#define PET_RQ2_CLOCK_UUID_VAL PET_UUID_ENCODE(0x0005)
#define PET_SENSOR_SLEEP_UUID_VAL PET_UUID_ENCODE(0x000d)
#define PET_PANEL_STATUS_UUID_VAL PET_UUID_ENCODE(0x000e)
#define PET_ATT_ERR_SENSOR_SLEEP_UNVERIFIED 0x81
#define PET_ATT_ERR_PANEL_UNAVAILABLE 0x82

struct bt_conn;

struct pet_service_callbacks {
    /* A peer wrote the Find characteristic. Runs in the Bluetooth RX thread. */
    bool (*find_requested)(void);
    /* A peer enabled or disabled state notifications. Runs in the Bluetooth RX thread. */
    void (*notifications_changed)(bool enabled);
    /*
     * A state notification has been transmitted. Not called for one the stack
     * drops, for example on disconnection. May run in a Bluetooth thread.
     */
    void (*state_sent)(uintptr_t generation);
};

void pet_service_init(const struct pet_service_callbacks *callbacks, bool sensor_sleep_failed);
void pet_service_haptic_fault(void);

/* Store the mood a peer reads from the state characteristic. */
void pet_service_set_mood(uint8_t mood);

#ifdef CONFIG_POCKETPET_RQ2
/* Count parameter-update callbacks so two reads can bracket a quiet capture. */
void pet_service_note_param_update(void);
#endif

/* Notify subscribed peers of the stored mood; returns 0 or a negative errno. */
int pet_service_notify_state(struct bt_conn *conn, uintptr_t generation);

#endif
