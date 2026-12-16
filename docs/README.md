# Documentation Index

Technical documentation and specifications for PocketPet's battery-life hardware and firmware co-design study. The current co-design proposal governs the research questions, experiment methods, and engineering targets.

## Available Documents

- [System & Measurement Architecture](architecture.md) — Hardware/firmware block diagram, RQ1–RQ4 experimental controls, and power validation methodology.
- [Pet state machine on macOS](../firmware/README.md#run-on-macos) — Build, run, and test the portable firmware core on a Mac.

- [Hardware-free acceptance](hardware-free-acceptance.md) — Run the host, emulated-device and board-build checks.
- [Offline phone trials](../apps/README.md) — Replay simulated events, export a run and verify it with the bench analysis CLI.
- [BLE protocol](ble-protocol.md) — Provisional GATT service, characteristics, and advertising behavior of the Zephyr application.
- [PPK2 logic markers](ppk2-markers.md) — Provisional state and event lines the firmware drives for charge attribution, with the bench wiring on the DK.
- [Bench analysis](bench-analysis.md) — Record trial boundaries, score physical responses, check a reference load and project daily charge.
- [Compact tag schematic and pinout](../hardware/pcb/compact-revA/README.md) — Five KiCad sheets, a printable PDF, J5 mounting geometry, GPIO assignments and PPK2 wiring.
- [Compact tag fabrication and assembly](../hardware/pcb/compact-revA/manufacturing/README.md) — Routed host PCB, one-up China-site panel, Gerbers, drills, factory BOM and placement drawing.

## Planned Specifications

The following documents will be added as bring-up and design decisions stabilize:

- `hardware-pinout.md` — `nRF52840 DK` and `compact-revA` GPIO, SPI, I2C, wake-pin, and final PPK2 logic-marker pin mappings.
- `bench-protocol.md` — Step-by-step wiring, calibration load checks, video timing alignment, and PPK2 export procedures.

## Related Repository Files

- [Project README](../README.md)
- [AI Assistant Guide](../AGENTS.md)
- [Firmware Module](../firmware/README.md) · [Hardware Module](../hardware/README.md) · [Apps Module](../apps/README.md) · [Experiments Module](../experiments/README.md)
