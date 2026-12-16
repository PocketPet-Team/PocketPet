#ifndef POCKETPET_WIRE_H
#define POCKETPET_WIRE_H

#include <stddef.h>
#include <stdint.h>

enum { STATE_BYTES = 2, RQ2_BYTES = 16, RQ2_CLOCK_BYTES = 17 };
enum rq2_lfclk { RQ2_CLOCK_STOPPED, RQ2_CLOCK_CRYSTAL, RQ2_CLOCK_RC, RQ2_CLOCK_SYNTH, RQ2_CLOCK_UNKNOWN };
enum find_status { FIND_ACCEPTED, FIND_INVALID_OFFSET, FIND_INVALID_LENGTH, FIND_INVALID_VALUE };

struct rq2_parameters {
    int8_t tx_dbm;
    uint16_t requested_units;
    uint32_t active_us;
    uint16_t latency;
    uint16_t timeout_units;
    uint32_t update_count;
};

void wire_state(uint8_t out[STATE_BYTES], uint8_t mood);
void wire_rq2(uint8_t out[RQ2_BYTES], const struct rq2_parameters *p);
void wire_rq2_clocked(uint8_t out[RQ2_CLOCK_BYTES], const struct rq2_parameters *p,
                      enum rq2_lfclk clock);
enum find_status wire_find(const uint8_t *data, size_t len, size_t offset);

#endif
