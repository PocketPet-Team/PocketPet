# Hardware

The [compact-revA schematic](pcb/compact-revA/compact-revA.pdf) and [routed PCB](pcb/compact-revA/compact-revA.kicad_pcb) cover the battery-powered tag and its bench connections. Open the [KiCad project](pcb/compact-revA/compact-revA.kicad_pro) to edit them. The [revision notes](pcb/compact-revA/README.md) give the GPIO map and measurement connections. The [China-site fabrication and assembly files](pcb/compact-revA/manufacturing/README.md) cover the pilot build. Physical bring-up is pending.

## Compact revA files

| Task | Files |
| --- | --- |
| Open or edit the board | [KiCad project](pcb/compact-revA/compact-revA.kicad_pro), [local footprints](pcb/compact-revA/PocketPet.pretty), and [revision notes](pcb/compact-revA/README.md). Clone or download the whole revision so KiCad can resolve the local libraries and hierarchical sheets. |
| Prepare a China-site pilot quote | [PCB Gerber and drill ZIP](pcb/compact-revA/manufacturing/jlc-cn/PCB-Gerber.zip), [SMT BOM](pcb/compact-revA/manufacturing/jlc-cn/SMT-BOM.csv), [SMT CPL](pcb/compact-revA/manufacturing/jlc-cn/SMT-CPL.csv), and [assembly drawing](pcb/compact-revA/manufacturing/jlc-cn/Assembly.pdf). Follow the [manufacturing instructions](pcb/compact-revA/manufacturing/README.md) for the panel settings, parts and factory approvals. |
| Inspect or regenerate manufacturing files | [Editable panel ZIP](pcb/compact-revA/manufacturing/jlc-cn/Panel-KiCad.zip), [1:1 legend proof](pcb/compact-revA/manufacturing/jlc-cn/Legend-1to1.pdf), [verification manifest](pcb/compact-revA/manufacturing/jlc-cn/verification.json), and [rebuild commands](pcb/compact-revA/manufacturing/README.md#rebuild). |

## Hardware directory layout

```text
hardware/
├── pcb/          # KiCad projects versioned by board revision (e.g., compact-revA/)
├── enclosure/    # 3D-printed keychain & fridge-magnet mechanical housing (STEP / STL)
└── bench-rig/    # Wiring diagrams for nRF52840 DK, TPS63900EVM, PPK2, and optocoupler triggers
```

## Target Compact-Tag Architecture & Co-Design Requirements

- **Compute & BLE Module:** `Raytac MDBT50Q-1MV2` (`nRF52840`)
- **External LF Clock (RQ2):** `Abracon ABS07-32.768KHZ-9-T` with two removable links at the module pins. Record the crystal-network population and active LFCLK for each run on the same physical board. See the [clock configurations](pcb/compact-revA/README.md#clock-and-gpio-assignments) before selecting a formal comparison.
- **Motion Sensing (RQ1):** `Bosch BMA400` (12-LGA) with dedicated interrupt line(s) routed to `nRF52840` wake-capable GPIO
- **Display interface:** J5 mates with the 3502-R1 assembly, an Adafruit 3502 carrier modified for the host's switched 3.0 V supply and panel-side DISP drive. The screen extends left with VIN-to-EIN running down the socket. Follow the [carrier work instructions and timing checks](pcb/compact-revA/README.md#lcd-power-and-timing) before first power.
- **Haptics:** A `DRV2605L` drives the `VCLP1020B002L` ERM. A low battery warning or low request asynchronously clears the enable flip-flop. Recovery requires a fresh rising edge on `HAPTIC_ARM`. TP10 carries the buffered warning.
- **Mount sensing:** J6/R18 are optional for an enclosed, dock-actuated contact. Qualify the mechanical fit, magnetic retention and attached-state classification with the actual dock.
- **Power Regulation & Battery:** `TI TPS63900` 3.3 V buck-boost regulator fed by an `Adafruit 1570` 3.7 V 100 mAh LiPo via JST-PH
- **Instrumentation & Isolation:**
  - Dedicated battery-input measurement pads upstream of the `TPS63900` regulator for Nordic PPK2 ammeter-mode profiling
  - Removable 2×5 1.27 mm SWD debug header (`Adafruit 4048` footprint) so debugger current is isolated during measurements
  - Breakout power LEDs disabled on bench sensor boards (`SEN-21208`) to avoid parasitic draw

Every PCB revision must carry a distinct `board_rev` identifier on silkscreen and in committed files so measurement datasets trace cleanly to exact hardware revisions.

See [../README.md](../README.md) and [../docs/architecture.md](../docs/architecture.md) for the overall system and bench setup.
