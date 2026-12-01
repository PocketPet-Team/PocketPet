# Documentation Index

Technical documentation and specifications for PocketPet's battery-life hardware and firmware co-design study. The current co-design proposal governs the research questions, experiment methods, and engineering targets.

## Available Documents

- [System & Measurement Architecture](architecture.md) — Hardware/firmware block diagram, RQ1–RQ4 experimental controls, and power validation methodology.
- [Compact tag schematic and pinout](../hardware/pcb/compact-revA/README.md) — Five KiCad sheets, a printable PDF, J5 mounting geometry, GPIO assignments and PPK2 wiring.
- [Compact tag fabrication and assembly](../hardware/pcb/compact-revA/manufacturing/README.md) — Routed host PCB, one-up China-site panel, Gerbers, drills, factory BOM and placement drawing.

## Planned Specifications

The following documents will be added as bring-up and design decisions stabilize:

- `ble-protocol.md` — GATT service UUIDs, characteristic schemas, connection parameter profiles, and advertising state machine.
- DK bench pinout and compact-board bring-up results.
- `bench-protocol.md` — Step-by-step wiring, calibration load checks, video timing alignment, and PPK2 export procedures.

## Related Repository Files

- [Project README](../README.md)
- [AI Assistant Guide](../AGENTS.md)
- [Firmware Module](../firmware/README.md) · [Hardware Module](../hardware/README.md) · [Apps Module](../apps/README.md) · [Experiments Module](../experiments/README.md)
