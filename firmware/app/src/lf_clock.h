#ifndef POCKETPET_LF_CLOCK_H
#define POCKETPET_LF_CLOCK_H

#include <hal/nrf_clock.h>
#include "wire.h"

static inline enum rq2_lfclk active_lf_clock(void)
{
    nrf_clock_lfclk_t source;
    if (!nrf_clock_is_running(NRF_CLOCK, NRF_CLOCK_DOMAIN_LFCLK, &source)) {
        return RQ2_CLOCK_STOPPED;
    }
    switch (source) {
    case NRF_CLOCK_LFCLK_XTAL: return RQ2_CLOCK_CRYSTAL;
    case NRF_CLOCK_LFCLK_RC: return RQ2_CLOCK_RC;
    case NRF_CLOCK_LFCLK_SYNTH: return RQ2_CLOCK_SYNTH;
    default: return RQ2_CLOCK_UNKNOWN;
    }
}

#endif
