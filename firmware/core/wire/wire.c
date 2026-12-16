#include "wire.h"

static void little16(uint8_t *out, uint16_t n)
{
    out[0] = (uint8_t)n;
    out[1] = (uint8_t)(n >> 8);
}

static void little32(uint8_t *out, uint32_t n)
{
    little16(out, (uint16_t)n);
    little16(out + 2, (uint16_t)(n >> 16));
}

void wire_state(uint8_t out[STATE_BYTES], uint8_t mood)
{
    out[0] = 1;
    out[1] = mood;
}

void wire_rq2(uint8_t out[RQ2_BYTES], const struct rq2_parameters *p)
{
    out[0] = 1;
    out[1] = (uint8_t)p->tx_dbm;
    little16(out + 2, p->requested_units);
    little32(out + 4, p->active_us);
    little16(out + 8, p->latency);
    little16(out + 10, p->timeout_units);
    little32(out + 12, p->update_count);
}

void wire_rq2_clocked(uint8_t out[RQ2_CLOCK_BYTES], const struct rq2_parameters *p,
                      enum rq2_lfclk clock)
{
    wire_rq2(out, p);
    out[0] = 2;
    out[RQ2_BYTES] = (uint8_t)clock;
}

enum find_status wire_find(const uint8_t *data, size_t len, size_t offset)
{
    if (offset != 0) return FIND_INVALID_OFFSET;
    if (len != 1) return FIND_INVALID_LENGTH;
    return data[0] == 1 ? FIND_ACCEPTED : FIND_INVALID_VALUE;
}
