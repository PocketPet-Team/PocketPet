# Firmware

> **Status: Planned / scaffolded.** No nRF Connect SDK / Zephyr workspace, board overlays, or C source files are committed yet.

## Target Platforms

- **Bench bring-up & debugger-isolated fallback:** Nordic `nRF52840 DK`
- **Planned compact tag:** `Raytac MDBT50Q-1MV2` (nRF52840 BLE module)

## Planned Subsystems

| Module | Responsibility | Related RQ |
| --- | --- | --- |
| **Power & Clock Manager** | Use System ON idle for continuous offline RTC time and retained LCD frames. Treat System OFF, hard cutoff and unqualified resets as an epoch boundary. Record the active LFCLK and crystal-link population. | RQ2 |
| **Motion Driver (`BMA400`)** | Compare periodic polling with interrupt wake. On compact-revA, BMA400 INT1 (U4.5) reaches P0.12 and TP8. INT2 (U4.6) is unconnected. Configure the DK fallback for its actual sensor-adapter wiring. | RQ1 |
| **BLE Stack & Reconnection** | GATT services, phone-accepted connection-interval telemetry, fixed vs. fast-then-slow advertising schedules | RQ2, RQ3, RQ4 |
| **Display Scheduler (`SHARP Memory LCD`)** | Start the 3502-R1 rail with SHOW and SPI low, clear the panel, then release DISP. Maintain serial M1 during retained frames. On controlled shutdown, clear while powered and allow the panel's T6 after blanking. | RQ4 |
| **Haptics (`DRV2605L`)** | Default P0.16 (`HAPTIC_EN`) and P0.07 (`HAPTIC_ARM`) low. For a fresh accepted Find, qualify the buffered warning, assert EN, wait for clear release, then pulse ARM once before configuring U5 and issuing GO. Lower EN after playback. On warning, cancel the transaction, invalidate queued ARM and GO callbacks, lower both GPIOs and log interrupted feedback. Check that a delayed callback from the canceled Find cannot start the motor after the warning clears. | RQ3, RQ4 |
| **Event Markers & Replay Hooks** | Deterministic workload execution and logic-pin toggles synchronized to Nordic PPK2 captures | All |

## Build & Flashing

The [compact-board pin map](../hardware/pcb/compact-revA/README.md#clock-and-gpio-assignments) and [enable timing](../hardware/pcb/compact-revA/README.md#power-and-measurement) define the target contract. On the dock-contact pilot only, sample P0.02 with a pull-up, debounce, then disconnect the input and pull-up between reads. The unpopulated input supplies no attachment evidence.

Build instructions (`west build` / `west flash`), Devicetree overlays, and pinout mappings will be added here once the Zephyr / nRF Connect SDK project is initialized.

See [../README.md](../README.md) and [../docs/architecture.md](../docs/architecture.md) for system targets and measurement constraints.
