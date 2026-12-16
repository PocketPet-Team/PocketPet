# Bench analysis

Run the commands below from `experiments/analysis/`. Start with a [run manifest](../experiments/analysis/README.md#run-manifest) and add the sections needed for the run. All numbers in the examples are illustrative. The tests use synthetic CSV exports. Board measurements and frozen pilot limits are pending.

## Synchronize a trial

Use the timestamp column of the PPK2 export as the clock for each run, in milliseconds. Align phone, rig and video timestamps to that clock before entering them. Keep the original observations, synchronization reference and trial order with the raw capture. Use the [DK map](../firmware/app/ppk2-markers.json) or [compact revA map](../experiments/analysis/pocketpet_analysis/compact-revA-markers.json) for the flashed board and probe wiring. Start recording before the first relevant edge and continue past the last outcome or deadline.

The optional `observations` object accepts `rq2`, `rq3`, `rq4` and `responses` independently, plus synchronized `reva` probes for compact-board RQ2 and RQ4. For these sections, export continuous, uniformly sampled data with resolved levels on the lines the trial needs. An averaged transition marked `X`, an undriven line or a dropped sample makes edge timing ambiguous. RQ3 needs the state lines. RQ4 needs all mapped lines to identify concurrent events. Ordinary charge summaries still report capture-quality counts.

### Compact revA logic probes

Formal compact-revA RQ2 and RQ4 runs need a measurement at the fitted LS013B7DH05.
On the modified 3502-R1 carrier, probe the panel side of the FPC at pins 1 (SCLK),
2 (SI), 3 (SCS) and 5 (DISP), with a common ground. Connect a fifth digital
channel to the transfer marker that also feeds PPK2 D4. Use the same carrier and
probe placement throughout a matched condition. Record the donor, panel, probe
placement or powered-off continuity, measured panel supply and analyzer threshold.
J5.6, TP11 and the BLE Panel Status remain useful host diagnostics. A broken SI
connection can leave all three looking healthy while the panel receives a constant
M1. [Compact-revA carrier assembly and pinout](https://github.com/PocketPet-Team/PocketPet/blob/2e41656824b67b541cb68aa044fc1090c0dababb/hardware/pcb/compact-revA/README.md#3502-r1-carrier-assembly)

Record all five channels simultaneously at 20 MS/s or faster. Export an edge
CSV from that acquisition with this exact header.

```csv
time_ms,fpc_scs,fpc_sclk,fpc_si,fpc_disp,transfer
```

Include initial levels, the simultaneous 0/1 levels at every change, and a final
exclusive coverage timestamp. Use increasing decimal milliseconds. From the
analyzer UI or capture CLI, save the original acquisition and export the full
five-channel digital trace once on its native clock. Preserve its acquisition
origin, precision and pre/post-roll when converting the column names and time
units. Record the offset separately in `observations.reva.lcd_scs.ppk2_offset_ms`.
The convention is `PPK2 time = analyzer time + offset`. For example, when an
edge at 105.125 ms on the analyzer aligns with 80.125 ms on the PPK2, enter
`"-25"`. Zero is the default for an already shared clock. Keep the original
analyzer file, full CSV, PPK2 source and clock alignment with the run.
Generating SPI levels from a firmware log, decoded
commands, expected display pattern or mainboard probes loses the glass-side
observation.

Acquire a complete D4 pulse before and after the charge window on both
instruments. For a quiet RQ2 measurement, generate those transfers before the
opening parameter read and after the closing read. Keep the PPK2 running through
both transfers and export the selected quiet interval separately. A CSV
`source_recording` supplies the full synchronization trace. When retaining a
native `.ppk2` original, also set `lcd_scs.sync_csv` to its full digital CSV
export. The selected timestamps, current and GPIO levels must match that CSV.
The analyzer checks every common D4 sample and edge on the full reference. D4
levels at sample instants establish synchronization. For charge integration, any
SCS high time in a PPK2 sample excludes that sample from quiet background.

For example, these manifest fields describe a planned 64 ms RQ4 crop. The
HAPTIC_EN observation covers U9.1 on the same clock. Its empty interval list
records a continuously low measurement.

```json
{
  "capture": "run-window.csv",
  "source_recording": "run-full.csv",
  "metadata": {"board_id": "board-a", "rq4_charge_window_ms": [100, 164]},
  "observations": {"reva": {
    "haptic_gate": {"start_ms": 100, "end_ms": 164, "high_ms": []},
    "lcd_scs": {
      "fpc_edge_csv": "run-fpc.edges.csv", "ppk2_offset_ms": "-25",
      "sample_rate_hz": 20000000,
      "carrier_id": "carrier-a", "setup_file": "probe-setup.json"
    }
  }}
}
```

Use a setup file for the actual installation. The acquisition and setup paths
are relative to the manifest, and the probe record path is relative to the setup
file. These values illustrate the format.

```json
{
  "board_id": "board-a", "carrier_id": "carrier-a",
  "carrier_rev": "3502-R1", "panel_part": "LS013B7DH05",
  "fpc_pins": {"fpc_sclk": 1, "fpc_si": 2, "fpc_scs": 3, "fpc_disp": 5},
  "sample_rate_hz": 20000000, "vdd_v": 3.0, "threshold_v": 1.5,
  "probe_record": "carrier-probe-placement.jpg"
}
```

Start the analyzer at least two shown phases before the selected interval and
continue at least one phase beyond it, until the bracketing polarity changes and
D4 pulses are complete. For the fixed 1 MHz target, SCS is active high, SCLK
idles low and SI is sampled LSB first on rising edges. M1 is the second sampled
bit. A maintenance command has 16 clocks and a zero trailer. An eight-row write
has 1,296 clocks, eight consecutive row addresses and the row and packet trailers.
Both ends use the NCS GPIO-CS delay of 6 µs, giving nominal widths of 28 µs and
1,308 µs respectively. An interrupt can extend the select envelope. The decoder
checks the clock burst and bytes inside it, including SI setup and hold. A 25 µs
pulse or a long select without its clocks cannot qualify. Check the analog edge
rates, threshold margins, waveform loading and panel supply during physical
setup. [SHARP LD-2023X06, AC characteristics](https://www.sharpsde.com/fileadmin/products/Displays/Specs/LS013B7DH05_25Jan24_Spec_LD-2023X06.pdf#page=26)

During the measured window and its bracketing transitions, DISP must stay high.
If a TP11 observation is also present, every instant it covers inside the
measured window must agree with shown DISP. A partial observation can reveal
a dropout. Coverage ending at the window start or starting at its exclusive
end has no overlap.
The decoded M1 must change every 1/66 to 1/57 s with sufficient sampling margin.
A phase crossing either limit within one analyzer tick is unverified. A phase
whose entire uncertainty interval falls outside the limits is a mismatch.
A second complete maintenance transaction can carry the same absolute M1 after a
retry, including at 34 or 41 µs between assertions. It counts as one polarity
change and does not restart the phase deadline. Each complete D6 frame must contain
21 ordered eight-row packets. At 100 kS/s, a low at 9.000 ms followed by a high at
9.010 ms can contain the first select at 9.0095 ms. This digital evidence measures
commands at the panel inputs. Visible image content, internal VCOM and optical
response require separate bench observations. [SHARP serial mode](https://www.sharpsde.com/fileadmin/products/Displays/Specs/LS013B7DH05_25Jan24_Spec_LD-2023X06.pdf#page=38)

From the opening bracketing polarity transaction through the closing one, SI
and SCLK must both be low whenever SCS is low. The check includes a high level
already present at a window boundary. Read simultaneous levels at deselection.
An idle clock burst can draw current during a D4 pulse even with valid M1
packets on either side. [SHARP LD-2023X06 §4, common condition 5](https://www.sharpsde.com/fileadmin/products/Displays/Specs/LS013B7DH05_25Jan24_Spec_LD-2023X06.pdf#page=17)

The summary records `capture.panel_feedback.status`. A qualified run binds
decoded phase extrema, DISP coverage, setup and source hashes, matched D4 edges,
and the measured sample window. `unverified` identifies missing or unresolved
evidence. `mismatch` identifies a contradiction such as stuck SI or an invalid
packet. Inspect the reason and available PPK2 totals and transfer counts in
either case. Formal fixed-feedback comparisons require qualification on every
run, including RQ4 totals with no transfer observations.

Keep independent PPK2 acquisitions for matched runs. For several windows on
one continuous analyzer recording, point every manifest to the same original
full edge CSV. Give each run its measured PPK2 offset. Record distinctive D4
sync pulses and retain the independent time reference that identifies the
correct pulse in a repeated schedule. The report checks half-open window
bounds on the analyzer clock, so disjoint physical windows can share that file.

In `capture.lcd_scs_evidence`, `sha256` identifies the original file bytes and
`source_edges_sha256` fingerprints the full five-channel waveform independently
of its time origin. The same record stores the native bounds and selected
window, the applied offset, and the measured interval's fingerprint. Each
waveform fingerprint includes the exact
durations of successive observed level combinations. For each pair of D4
falls surrounding any measured samples, it also stores the native interval and
its fingerprint. Two views of the same physical instant necessarily contain
the same complete interval between D4 falls. The comparison tests each such
possible alignment for overlap and for a difference on mutually observed
coverage. Renaming the CSV, shifting all its timestamps or trimming its ends
cannot establish a new independent acquisition.

When cached intervals cannot decide an overlap, pass the hash-matched original
edge exports to `compare` or `clock-savings`. Both commands can then check
the common interval directly on each instrument clock. Independent recordings
with identical digital signals throughout that interval are indistinguishable
from duplicate views. A missing original or a difference only beyond the
shorter export cannot resolve that ambiguity. Retain those measurements as
diagnostic and collect distinguishable trials for the formal comparison.

```sh
uv run pocketpet-analysis compare "summaries/*.json" --metric rq4.window_incremental_charge_uc \
  --lcd-scs-source "raw/*.edges.csv"
```

Quiet RQ2 also requires HAPTIC_EN low throughout. A queued Find can raise U9.1
before D3, and a failed motor start can leave D3 low. Finish the discovery-time
Panel Status read before the quiet window. Keep the phone log and the independent
FPC observation for each run.

### RQ2 clock and connection interval

Supply a capture trimmed to the equal-duration charge window. Read the RQ2 characteristic immediately before and after it on the same connection. Version 2 reports the running LF clock in both packets, including on builds with logging disabled. For a legacy packet, supply the clock observed in the boot log. The following pilot example uses legacy reads. For formal runs, [import the synchronized window](#import-a-phone-window) with its CSV and clock reference.

```json
{
  "observed_lfclk": "RC",
  "calibration_period_ms": 4000,
  "phone_window": {"session_id": "example-session", "link_epoch": 1, "start_ms": 15000, "end_ms": 25000},
  "same_link": true,
  "before": {"requestedUnits": 24, "activeUs": 30000, "configuredTxDBm": 0, "latency": 0, "timeoutUnits": 400, "updateCount": 3},
  "after":  {"requestedUnits": 24, "activeUs": 30000, "configuredTxDBm": 0, "latency": 0, "timeoutUnits": 400, "updateCount": 3}
}
```

Use `"crystal"` and omit the calibration period for crystal runs. The packet fields match the companion's decoded `LinkParameters`. The active interval must equal the request in microseconds, both reads must agree (including the update count), and the entire PPK2 window must decode as connected. Keep rejected or renegotiated runs with their original observations for separate review.

For formal compact-revA runs, inspect the assembly with power disconnected and
record all five component positions in `metadata.lf_network`. Use `"fitted"`
or `"open"` at each position. This example shows the default crystal assembly.

```json
{"R12": "fitted", "R13": "fitted", "Y1": "fitted", "C6": "fitted", "C7": "fitted"}
```

LFXO requires that complete network. For LFRC, open both links to isolate it,
or remove Y1 and both load capacitors. For any other LFRC population, qualify
the as-used network with an independent timing reference on the same physical
board at the same calibration interval. Freeze the drift limit and measurement
protocol during the pilot. Keep the underlying timing observations and assembly
record with the run. Quote which hardware condition produced each clock result.
[Compact-revA clock network and LFRC options](https://github.com/PocketPet-Team/PocketPet/blob/2e41656824b67b541cb68aa044fc1090c0dababb/hardware/pcb/compact-revA/README.md#clock-and-gpio-assignments)

Supply `observations.rq2.lf_qualification_file` when using the qualified-network
option. This relative JSON file records elapsed seconds as [reference, device]
pairs. The following numbers illustrate the file shape.

```json
{
  "board_id": "board-a",
  "population": {"R12": "fitted", "R13": "fitted", "Y1": "fitted", "C6": "fitted", "C7": "fitted"},
  "calibration_period_ms": 4000, "limit_ppm": 100,
  "elapsed_s": [[1000, 1000.05], [1000, 999.95]]
}
```

For every formal compact-revA LFRC run, also set
`observations.rq2.lf_build_config` to the generated application `zephyr/.config`
from the flashed NCS v3.4.2 build. Keep it with the binary and its firmware SHA.
After importing the phone window, add the path relative to the run manifest.
The summary binds the file hash, MPSL period, maximum consecutive skips and
configured sleep clock accuracy (SCA) to that run. A crystal run may also
supply its build configuration. Whenever one is supplied, its selected clock
must agree with the observed source.

Use the build file for the specific interval and TX power of that run.
The RQ2 GATT characteristics require `CONFIG_POCKETPET_RQ2=y`. Both preferred
interval limits must select the single interval reported as `requestedUnits`,
and `CONFIG_BT_CTLR_TX_PWR_DBM` must match the signed `configuredTxDBm`.
The phone must accept the interval. The active interval, peripheral latency
and supervision timeout come from the live connection, and `updateCount`
counts firmware callbacks. Negotiated latency and timeout may differ from the
build's preferences. Keep their observed values matched across runs.
[GATT parameter reader](../firmware/app/src/pet_service.c) · [Fixed RQ2 build checks](../firmware/app/src/main.c)

The target's default 4,000 ms period encodes 16 quarter-seconds. One permitted
skip gives a maximum of 8 s between calibrations. The configured SCA is 500 ppm.
For another build, the recorded period must be exactly representable in nonzero
8-bit quarter-second units, the skip count plus one must fit the MPSL range
1–33, and their maximum calibration interval must stay within 8 s. Use the same
settings across RC cells. Each measured drift must stay within a positive
frozen limit at or below the configured SCA. A build advertising better than
500 ppm also needs measured drift evidence.
Regenerate formal compact-revA RQ2 summaries with `lf_assembly.version` below 3
from the original manifest. Older RC summaries lack the packet settings, and
older crystal summaries do not record whether a build configuration was supplied.
Both comparison commands check the saved build settings against each run's packet.
[NCS clock initialization](https://github.com/nrfconnect/sdk-nrf/blob/f0b8ad4c737745efc407b294d99fbc2279ea09a1/subsys/mpsl/init/mpsl_init.c#L398-L419) · [MPSL clock constraints](https://github.com/nrfconnect/sdk-nrfxlib/blob/43e5c2a78592f917d47b06e56d7df0bce4a87493/mpsl/include/mpsl_clock.h#L48-L105)

Every interval, role and block for one observed clock must share that clock's
population. The two clocks can use their respective documented assemblies.
Both comparison commands check the evidence retained in each summary. Regenerate
older compact-revA summaries with the fitted component record and the original
FPC and PPK2 captures. The DK and pilot inputs retain their existing formats.

Within a workload, use a shared `pair_id` for a randomized block of four runs, one per clock and active interval. Record `rq: RQ2`, `workload`, the common `board_id`, `command_sequence`, `feedback_settings` and the usual metadata. Process one matched condition at a time:

```sh
uv run pocketpet-analysis summarize "raw/*.run.json" --output-dir summaries
uv run pocketpet-analysis clock-savings "summaries/*.summary.json" --seed 1
```

The first result for each clock uses short minus long charge, in µC. The interaction uses RC saving minus crystal saving within each four-run block. Two blocks suffice for a point estimate. With two unequal paired effects, the 95% bootstrap-t interval is null. Use at least ten complete blocks for a formal comparison.

For a two-role comparison, give each role a fixed clock and accepted interval within its condition. Both `compare` and `clock-savings` check TX power, peripheral latency, supervision timeout, RC calibration period, workload, quiet or active mode, board, phone and integration duration.

Give all four clock/interval cells and every block in a `clock-savings` report the same representative `condition`, such as `desk`. If the same summaries feed a two-role report, use `desk-crystal` and `desk-RC`. Both commands check the suffix against each run's observed clock. Run a separate report for each placement. Older runs that all omit `condition`, or all use just the observed clock names, use the shared `workload` as their condition. Use one labeling convention throughout a report. The result includes the condition that qualified.

### RQ3 separation and return

Use a distinct `run_id` for every run entering a paired comparison. All pairs
in a condition must share the frozen reconnection timeout and, when tracking
RQ4 updates, the freshness limit. The analysis compares timestamps at their
recorded decimal precision. An observation exactly at its deadline is on time.

```json
{"observations": {"rq3": {"timeout_ms": 5000, "trials": [
  {"depart_ms": 1000, "return_ms": 17000}
]}}}
```

Record when the locked phone leaves and returns to range. The tag may keep its link until supervision expires. The charge window starts at physical departure and ends at return, including the appropriate fraction of each boundary sample. The tag must have an established link at departure and lose it before return. Recovery ends at the first observed transition back to `connected`. A recovery at the deadline counts as on time. A timeout requires observation through that deadline.

Keep before-switch and after-switch returns in separate named conditions. Match the initial advertising interval, clock, TX power, physical board, phone, lock state, feedback and separation schedule for both policies. Freeze `timeout_ms` during the pilot. The per-trial output includes the state at return. The run reports total charge apart, timeout count and mean latency among successful recoveries. A run with no recovery has a null mean latency. Report timeouts alongside any latency comparison.

Formal RQ3 comparisons require at least ten complete pairs per condition. Each run's `metadata` records the following controls.

- `board_id`, a positive `supply_v`, `phone_model` and `os_version`
- `command_sequence` and `feedback_settings` as named or structured descriptions
- `initial_adv_interval_units` in 0.625 ms units (32–16384), the configured nRF52840 `tx_power_dbm`, the observed `lfclk` (crystal/XTAL or RC) and `phone_locked: true`
- For the switching candidate, `slow_adv_interval_units`, `adv_fast_duration_ms` and the planned `candidate_return_phase` (`adv_fast` or `adv_slow`).

Freeze both candidate rates, the switch delay, the expected phase at return, TX power and LF clock within each condition. The markers must show `adv_fast` for every baseline return and the planned phase for every candidate return. If recovery coincides with return, the last advertising state before recovery identifies the phase. Each formal run needs its original `source_recording`. The paired comparison checks each separation duration in recorded order. If the timing reference requires a tolerance, freeze a common nonnegative `observations.rq3.apart_tolerance_ms` before collection. It defaults to zero.

Each trial summary records the advertising transitions from link loss through reconnection or the last observed sample. The comparison times the switch from the first on-air fast marker. It checks the end of fast advertising and the start of slow advertising within one PPK2 sample period plus one millisecond for the firmware clock. A link that recovers earlier can contribute a before-switch trial. A capture that continues past the deadline must show the switch. Regenerate older formal summaries from their captures to obtain these transitions.

For a cropped CSV, retain the full recording with the GPIO channels in the manifest's marker map. The analyzer matches each exported timestamp, current and declared logic level to that source window. A formal comparison requires a summary with the current `capture.source_check_version`. Regenerate older summaries, including those that recorded a source check before the parser verified redundant GPIO columns. For a native `.ppk2` source, `capture.source_check` identifies the file hash method. Keep the original instrument export and settings with that recording.

```sh
uv run pocketpet-analysis summarize "raw/*.run.json" --output-dir summaries
uv run pocketpet-analysis compare "summaries/*.summary.json" --metric rq3.apart_charge_uc
uv run pocketpet-analysis compare "summaries/*.summary.json" --metric rq3.timeouts
uv run pocketpet-analysis compare "summaries/*.summary.json" --metric rq3.mean_recovery_ms
```

Use the manifest filenames from your own run plan. Compare at least ten randomized matched pairs per formal condition. Each confidence interval resamples whole pairs. An unavailable metric is reported as an error identifying the run. For a zero baseline mean the absolute difference remains defined and the relative change is null.

#### First RQ3 pilot

1. Build the [fixed and switching images](../firmware/README.md#rq3-advertising-profiles).
   Start with a logging-enabled bring-up. On the same DK and iPhone, establish the
   link in [Live bench session](../apps/README.md#live-bench-session) and send a Find
   request. LED2 checks the command path on the default DK build. A physical Find
   trial needs the motor and its onset reference. Use the UART log to check that
   advertising restarts at the same interval after link loss on both images and
   that the switching image later changes interval.
2. Use the images built with `measurement.conf` for charge captures. Run one matched pair per
   return condition to check the workflow. In each condition use
   `uv run pocketpet-analysis plan --pairs 1 --seed 1` to order the images, using
   a different recorded seed for the second condition.
   Use the same physical route, separation duration and locked iPhone in each pair.
   Do a short and a long separation that put the candidate in `adv_fast` and
   `adv_slow` respectively when the phone returns. Confirm the phase from the
   markers, since the switch timer starts when the tag begins advertising after
   link loss.
3. Record physical departure and return with a synchronized external reference.
   Keep the phone log and PPK2 capture, and enter the aligned times and a pilot
   deadline in `observations.rq3`. Keep recording through the deadline.
   Run `uv run pocketpet-analysis summarize <run.json>` for each capture and check
   `state_at_return`, `apart_charge_uc`, `recovery_ms` and `timeouts`. The fixed
   profile should show `adv_fast` at return in both conditions. Inspect the individual
   summaries for the first pair. The paired report needs at least two pairs per
   condition.

### RQ4 transfers and state freshness

For isolated transfer charge on revA, add HAPTIC_EN at U9.1 to the
synchronized FPC and D4 measurement. Samples containing SCS or HAPTIC_EN activity
are excluded from quiet background. An observed D4 pulse overlapping either
signal is excluded from the isolated mean. A probe edge exactly at the end of a
sample belongs to the following sample. Characterize analog settling after SCS
falls before interpreting incremental battery-input charge as BLE charge.
[Probe wiring and export](#compact-reva-logic-probes)

Older manifests may supply `haptic_gate` in `observations.rq4`. Each D3 onset needs gate-high
evidence in the same sample. D3 may stay high after EN falls. If the evidence conflicts, the
analyzer drops the gate observation and recalculates background with the remaining signals.
With either probe unavailable, otherwise isolated pulses have `overlap: null`. The analyzer
still counts complete transfers and scores receipts. Window incremental charge uses the
background observed in that run. A legacy `edge_csv` can describe host bus
activity. An optional `sample_rate_hz` lets the analyzer flag an SCS pulse whose
upper duration bound is shorter than the 28 µs command. An unknown or coarse
host rate leaves that timing unverified. Missing synchronization, clipped frames
or contradictory glass-side feedback leave SCS out of the formal background calculation. A qualified FPC
capture with no HAPTIC_EN still supports total charge, counts and the matched
window increment. Its isolated BLE mean is unavailable.

For both transfer-charge metrics, use one PPK2 sample period, marker map and set
of corroborated probes across all pairs in a condition. Keep the board, supply,
phone/OS, workload, commands and feedback settings matched across those pairs.
Identify the physical board with `metadata.board_id` for formal transfer charge.
Formal RQ4 totals also require continuous sampling and resolved marker levels,
including manifests with only the RQ label. Both summary generation and
comparison of saved summaries check the quality counts. Each formal compact-revA
window also needs qualified glass-side feedback.

For a formal `total.charge_uc` or `total.charge_mah` comparison, freeze the
integration duration for the condition. A complete original CSV supplies both
bounds. For a planned crop or a native `.ppk2` source, put both boundaries on
the PPK2 clock in `metadata.rq4_charge_window_ms`. For example, `[100, 164]`
selects 64 ms starting at 100 ms. At a 0.1 ms period the export must include all
640 samples through 163.9 ms. The upper bound is exclusive. Each run may have a
different clock origin. Keep the timing reference used to locate its frozen
interval with the full source. A native file hash identifies the recording but
cannot confirm the exported waveform.

A trial summary with `observations.rq4` can still report transfers from a crop
whose intended total-charge bounds are unknown. It warns about the missing bounds,
and `compare` rejects that summary for formal total charge.

```json
{"observations": {"rq4": {"freshness_limit_ms": 500, "updates": [
  {"due_ms": 1100, "transfer_index": 1, "received_ms": 1430},
  {"due_ms": 1300, "transfer_index": 1, "received_ms": 1430},
  {"due_ms": 1900, "received_ms": null}
]}}}
```

Record each scheduled routine update once. Match it to the first phone receipt containing its state or a newer state that supersedes it. Several due updates can share one receipt. When the associated pulse is identifiable, enter its one-based `transfer_index`. This measures the hold from due time to stack submission. Each reported receipt needs a connected state at receipt and a transfer start on the same uninterrupted link between due time and receipt, inclusive. A due update can wait across a disconnection and use a later transfer. The freshness check uses the full delay from due time to phone receipt. If a merged marker obscures a needed submission start, repeat the capture with distinguishable timing before scoring that receipt. An undelivered update counts as a failure once its deadline has been observed. `max_delivered_age_ms` covers delivered updates and `max_observed_hold_ms` covers updates with a pulse index. Both are null when their population is empty.

For pulse analysis alone use `"rq4": {}`. Each high pulse reports start, end, charge above the background of each state traversed, and whether another event was active. The sum over pulse windows includes concurrent activity. The isolated mean uses only pulses with no other marked event. Two submissions sharing one high pulse are indistinguishable. A disconnect or failed submission can also end the pulse. Use the phone record to verify delivery.

A full snapshot covers every update due at submission. Updates with different first receipt times need distinct transfer starts. The earlier snapshot must have been submitted before the next update became due. This rule also applies when the operator omits a pulse index. Only the final outstanding updates can have a null receipt. An indexed submission needs a connected marker even if delivery failed. Regenerate older RQ4 summaries with `summarize` before comparing freshness or hold metrics. For formal comparisons, record the original `source_recording` for each run and collect at least ten independent matched pairs per condition.

Pilot transfer counts can use older summaries with the required marker evidence.
Version 5 of `lcd_scs_evidence` records the physical analyzer intervals and
their mapping. Version 4 used aligned timestamps and omitted idle SI/SCLK from
its hashes. Versions 2 and 3 recorded select and D4 only. Formal compact-revA
results require the new scope record and version 2 of `panel_feedback`, which
also checks partial TP11 observations and idle levels. Regenerate old summaries
from the original FPC, PPK2 and setup records. Passing edge files to a comparison
of old summaries cannot recover the other original observations. Recollect
matched runs when the required channels or coverage are missing.

Use the same update schedule, freshness limit, feedback settings and animation behavior for immediate and batched runs. Use separate conditions for the display policy held fixed in each pair. Repeat the measurement for retention alone and for retention with batching. Example comparison metrics are `rq4.transfer_count`, `rq4.window_incremental_charge_uc`, `rq4.mean_isolated_incremental_uc`, `rq4.max_observed_hold_ms` and `rq4.freshness_failures`.

### Button and nearby Find

```json
{"observations": {"responses": {"source": "physical", "trials": [
  {"kind": "button", "request_ms": 400, "response_ms": 550},
  {"kind": "find", "request_ms": 1200, "response_ms": null}
]}}}
```

For a button trial record physical contact and the first changed LCD frame. For a nearby Find trial record the phone request and calibrated motor onset. The tag must be connected at request time. Use each trial's distance and placement to label its condition. Enter every attempted trial. Use null for an observed timeout and retain the actual onset for a late response.

The DK can exercise the same pipeline with `"source": "firmware-proxy"`. Either timestamp can then reference a capture edge, for example `{"marker":"button","edge":"fall","index":1}`. Indices start at one for each marker and direction. A button rise and fall bracket firmware handling. A Find request timestamp and a haptic rise bracket the command and indication. Pair edges to the recorded stimulus explicitly so a missing response cannot shift all later pairs. Merged pulses cannot establish multiple responses. Pilot and proxy trials retain their observed rates. A physical target verdict uses the observed on-time fraction from at least ten distinct formal physical runs in the reported group.

```sh
uv run pocketpet-analysis response-criteria "summaries/*.summary.json" --seed 1
```

The thresholds are inclusive at 150 ms for button and 2000 ms for Find. The observed target is at least 95% on time, with late responses and timeouts in the denominator. Report the observed fraction alongside its 95% confidence interval from resampling whole runs within each condition, role, firmware and evidence source. A single run yields a null interval because between-run variability is unobservable. The formal verdict is null for insufficient runs, pilot records and nonphysical sources.

For pooled runs, regenerate older summaries so the analyzer can identify duplicate waveforms across CSV formats. Keep one export of each trial. For formal physical runs, include the original acquisition using `source_recording` and name the representative `condition` in each manifest. A group without a condition retains its observed results and receives a null physical target verdict.

## Check a precision load

Capture a steady known load and omit logic markers. Add one of the following blocks to its manifest.

```json
{"calibration": {"resistance_ohm": 47000, "tolerance_pct": 2}}
```

```json
{"calibration": {"reference_ua": 100, "tolerance_pct": 2}}
```

For a resistor, record its known resistance and the voltage measured across the load in `metadata.supply_v`. Set the allowed error before testing. Run `summarize` once per load. The `calibration` section gives expected and measured mean current, signed error in µA and percent, and a tolerance verdict. Keep the session's load summaries with its captures. The check applies no correction to later samples.

## Model a mixed-use day

Summarize a representative profile with all the states and event groups needed by the workload. Enter each state's total hours, including time spent handling events. The hours must sum to 24. Supply the cell's measured usable capacity at cutoff.

```json
{
  "workload": "example-day",
  "state_hours": {"connected": 18, "adv_slow": 6},
  "event_segments": [
    {"state": "connected", "events": ["transfer"], "count": 24},
    {"state": "connected", "events": ["haptic", "transfer"], "count": 2}
  ]
}
```

A segment is an uninterrupted span with the same state and active event set. A transfer that overlaps a haptic halfway through can contribute to several segments. Count each such span once. Omitted groups have zero segments in this workload. The model charges the event-free background for all 24 hours, then adds each group's measured mean incremental charge per segment times its daily count. Re-run `summarize` on older profiles to populate segment counts.

```sh
uv run pocketpet-analysis mixed-day profile.summary.json day.json --capacity-mah 80
uv run pocketpet-analysis mixed-day profile.summary.json day.json --capacity-mah 80 --measured-day day.summary.json
```

The second form checks a separate continuous 24-hour acquisition with the same workload name, board and firmware. In both manifests, set `source_recording` to the original full recording from which the CSV was exported. All crops of a recording share that source. A CSV parent must contain the export's timestamp/current pairs over its window. The analyzer compares run IDs, CSV hashes, decoded waveforms and source fingerprints before reporting measured charge alongside the model and the capacity/60 allowance. A model-only projection can use an older profile without provenance. Runtime still requires a timed full-to-cutoff discharge.

Run the executable synthetic examples and their failure cases with pytest.

```sh
uv run pytest -q tests/test_bench.py tests/test_power.py
```

### Import a phone window

The live bench screen writes one JSON object per line in a new file for each session. Identify the PPK2 integration boundaries on the phone's elapsed clock using a shared timing reference. Read parameters once before and once after the window, then extract the observation from the phone log. The [desktop BLE client](../experiments/ble-client/README.md#log-format) writes the same format for pilot windows. Its observations carry `"central": "desktop"`, and `summarize` rejects them in `formal-frozen` runs.

```sh
uv run pocketpet-analysis phone-window phone.jsonl --start-ms 15000 --end-ms 25000 \
  --capture quiet.csv --phone-at-capture-start-ms 15000 --calibration-period-ms 4000 -o rq2.json
```

Place the resulting object at `observations.rq2`. Supply the phone time of the first exported PPK2 sample from the independent synchronization reference and retain that reference with the run. The importer binds the CSV hash to the session, link epoch and selected interval. It records the bracketing reads or nearer quiet-window traffic in `clear_after_ms` and `clear_before_ms`. The measured window starts at the synchronized first sample and ends one period after the last CSV timestamp. Its duration, the integrated sample duration and the selected phone duration must agree within one phone millisecond plus one PPK2 sample period, inclusive. The full measured interval must stay clear of intervening phone traffic. Selected and measured windows in a session may touch at their endpoints and must otherwise be disjoint.

For formal runs, stop the phone recording and import its complete JSONL. The bound
window's `import_evidence` records the log hash, importer version, session completion
and quiet-check mode. If an older observation or summary lacks this evidence, run
`phone-window` on the original log, replace `observations.rq2` and run `summarize`
again. Devices without Panel Status can use the same procedure. For older logs
without session IDs, the importer derives the session ID from the normalized
JSON rows. Partial legacy logs support pilot timing only.

The analyzer counts adjacent decimal timestamp steps across the full CSV. It uses the declared period when supplied and the median step otherwise. Regularity, dropped samples, elapsed time and phone-window bounds are checked on that same decimal clock. The capture summary retains the endpoints, period, method and evidence version in `sample_clock`. Regenerate formal RQ2 summaries that predate this timing evidence from the original CSV, including runs that previously appeared to pass.

A disconnect, service invalidation, changed link epoch, overlapping parameter read or changed parameter count between the bracketing reads invalidates the window. An unavailable Panel Status, ATT `0x82` or unverified sensor sleep anywhere in the recording invalidates the whole power session, including windows on a reconnected link. After recovery, start a new phone session. Supply the configured calibration period for RC. For legacy firmware, add `--lfclk RC` or `--lfclk crystal` from an independent boot observation. A manual label must agree with any packet clock.

Windows default to quiet. The phone importer rejects Find traffic (including an outstanding write), state notifications and subscription activity in the window. The charge check requires the button, haptic and transfer lines in the marker map and rejects active event samples. For a deliberately active workload, declare it before collection and use `--allow-activity` (`quiet: false` in a manual observation). Compare runs of the same window type. Old summaries with incomplete marker evidence must be regenerated from the capture for quiet comparisons.

### Timed full-to-cutoff discharge

Run `uv run pocketpet-analysis discharge discharge.json` on a separate discharge record. Supply the usual `metadata`, `run_id`, `workload`, a description of the observed `cutoff_criterion`, `full_at_start: true`, and monotonic `start_s` and `end_s` from a single clock. For a finished discharge set `cutoff_observed: true` and supply increasing cumulative delivered-charge meter readings `meter_start_mah` and `meter_end_mah` taken at the boundaries. The result reports elapsed runtime, measured usable capacity, and capacity divided by 60 in mAh/day. For an interrupted capture set `cutoff_observed: false`. Its elapsed time is retained and capacity and runtime stay null.
