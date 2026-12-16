#include <zephyr/devicetree.h>
#include <zephyr/irq.h>
#include <nrfx_spim.h>
#include <cmsis_core.h>

#define PANEL_BUS DT_BUS(DT_ALIAS(pocketpet_panel))
BUILD_ASSERT(DT_NODE_HAS_COMPAT(PANEL_BUS, nordic_nrf_spim) &&
             DT_CHILD_NUM_STATUS_OKAY(PANEL_BUS) == 1, "revA uses a dedicated SPIM for the panel");

void __real_nrfx_spim_abort(nrfx_spim_t *instance);

/* NCS v3.4.2 waits once more for completion after abort. A pending END
 * delivered after that wait can signal the next transaction. Quiesce the
 * dedicated panel IRQ while the driver still owns the old transaction.
 * An END already serviced before masking is consumed by that final wait. */
void __wrap_nrfx_spim_abort(nrfx_spim_t *instance)
{
    if (instance->p_reg != (NRF_SPIM_Type *)DT_REG_ADDR(PANEL_BUS)) {
        __real_nrfx_spim_abort(instance);
        return;
    }
    const unsigned int irq = DT_IRQN(PANEL_BUS);
    bool enabled = irq_is_enabled(irq);
    irq_disable(irq);
    __real_nrfx_spim_abort(instance);
    nrf_spim_event_clear(instance->p_reg, NRF_SPIM_EVENT_END);
    NVIC_ClearPendingIRQ((IRQn_Type)irq);
    if (enabled) { irq_enable(irq); }
}
