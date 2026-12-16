# Experiments & Power Analysis

> **Status:** The [analysis pipeline](analysis/README.md) is available and tested on synthetic captures. It can generate wake trigger schedules and compute the RQ1 break-even rate. The [replay controller core](replay-controller/README.md) previews trigger edges on the host. The STM32F103 adapter builds with virtual GPIO, and QEMU exercises its output timing. Physical wiring and measured datasets await rig bring-up.

## Directory Layout

```text
experiments/
├── replay-controller/   # C11 wake pulse cursor and host preview for the STM32F103 rig
├── workloads/           # Planned: trace definitions (desk, graded bag-carry, pickup, active-use, 24h mixed-use, wake-rate sweep schedules)
├── analysis/            # Python package for PPK2 charge integration, event attribution, and 95% CIs
├── ble-client/          # Desktop BLE central for bring-up, regression and pilot Find sessions
└── data/                # Planned: compact processed CSV/JSON summaries (data/raw/ is gitignored)
```

## Analysis Pipeline

[`analysis/`](analysis/README.md) reads a Power Profiler CSV export and a run manifest, integrates charge, splits it into per-state background and per-event increments, and compares matched baseline and candidate runs with bootstrap confidence intervals. It also plans the run order of an experiment and writes its manifest skeletons, writes the trigger schedules for a wake-rate sweep, and fits the RQ1 break-even rate from the sweep's runs. Its README covers setup, the manifest and schedule formats, and the checks to run.

## Desktop BLE Client

[`ble-client/`](ble-client/README.md) connects to the tag from a computer, reads State and the RQ2 connection parameters, and sends Find requests on a seeded schedule. It writes logs in the iPhone app's live bench format. It is meant for firmware bring-up, regression checks and pilot sessions. Formal runs use the [iPhone app](../apps/README.md#live-bench-session) as the central.

## Measurement & Validation Protocol

The [bench analysis guide](../docs/bench-analysis.md) covers RQ3 and RQ4 marker analysis, physical response trials, precision-load summaries and the 24-hour workload model.

1. **Calibration:** Verify Nordic PPK2 accuracy against 0.1% precision load resistors (100 kΩ, 47 kΩ, 1 kΩ, 100 Ω) before formal runs. Record ambient temperature (`PCT2075`) and supply voltage for every session.
2. **Isolation:** Measure battery-side current upstream of the `TPS63900` regulator with the SWD/DK debugger physically disconnected and the measurement rig powered separately.
3. **Physical vs. Bench Capture (RQ1):** Capture real battery-powered desk, graded bag-carry, and labeled-pickup traces to log missed pickups, unnecessary wakes/hour, and interrupt timestamps; replay recorded wake schedules and wake-rate sweeps on the bench with the `BMA400` active.
4. **Video Timing Verification:** Film physical button contact alongside the first changed LCD frame (≤ 150 ms target), and film find commands using an LED indicator calibrated against physical ERM motor onset (≤ 2 s target).
5. **Paired Statistics & Runtime Validation:**
   - Freeze pilot-tuned thresholds prior to formal comparisons.
   - Run ≥ 10 randomized matched baseline–candidate pairs per representative condition and report 95% confidence intervals via whole-run / within-pair resampling.
   - Attribute charge without double-counting overlapping wakes and interactions.
   - Check modeled daily charge against a continuous 24-hour mixed-use run, and separately run a timed full-to-cutoff discharge on the compact tag.

## Required Metadata per Run

Every committed summary table or dataset should record the fields below. The analysis pipeline rejects a run manifest that lacks any of them.
- `board_rev` (e.g., `nrf52840-dk`, `compact-revA`)
- `firmware_sha` (exact Git commit)
- `supply_v` and `ambient_temp_c`
- `phone_model` and `os_version`
- `phase` (`pilot` or `formal-frozen`)

See [../AGENTS.md](../AGENTS.md) and [../docs/architecture.md](../docs/architecture.md) for methodological invariants.
