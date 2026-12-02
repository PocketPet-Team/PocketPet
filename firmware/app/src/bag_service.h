#ifndef POCKETPET_BAG_SERVICE_H
#define POCKETPET_BAG_SERVICE_H

#include <zephyr/bluetooth/gatt.h>

ssize_t bag_service_read(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf,
                         uint16_t len, uint16_t offset);
ssize_t bag_service_write(struct bt_conn *conn, const struct bt_gatt_attr *attr, const void *buf,
                          uint16_t len, uint16_t offset, uint8_t flags);
void bag_service_motion(uint64_t now);
void bag_service_set_motor_state(bool running, uint64_t quiet_until_ms);

#endif
