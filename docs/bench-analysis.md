# Bench analysis

Run the commands below from `experiments/analysis/`. Start with a [run manifest](../experiments/analysis/README.md#run-manifest) and add the sections needed for the run. All numbers in the examples are illustrative. The tests use synthetic CSV exports. Board measurements and frozen pilot limits are pending.

## Synchronize a trial

Use the timestamp column of the PPK2 export as the clock for each run, in milliseconds. Align phone, rig and video timestamps to that clock before entering them. Keep the original observations, synchronization reference and trial order with the raw capture. Use the [DK map](../firmware/app/ppk2-markers.json) or [compact revA map](../experiments/analysis/pocketpet_analysis/compact-revA-markers.json) for the flashed board and probe wiring. Start recording before the first relevant edge and continue past the last outcome or deadline.

The optional `observations` object accepts `rq2`, `rq3`, `rq4` and `responses` independently, plus synchronized `reva` probes for compact-board RQ2 and RQ4. For these sections, export continuous, uniformly sampled data with resolved levels on the lines the trial needs. An averaged transition marked `X`, an undriven line or a dropped sample makes edge timing ambiguous. RQ3 needs the state lines. RQ4 needs all mapped lines to identify concurrent events. Ordinary charge summaries still report capture-quality counts.

### Compact revA logic probes

For revA RQ2 and RQ4, record DISP at TP11 (or FPC 5 after verifying carrier continuity) on a
logic analyzer synchronized to the PPK2. Use the same probe wiring in both arms. Keep the
raw logic trace and clock-alignment reference with the run. Place the measured intervals in
`observations.reva` alongside `observations.rq2` or `observations.rq4`. For example, this
fragment describes ten milliseconds with a shown panel and an idle motor. The SCS
edge file is relative to the manifest.

```json
{"reva": {
  "panel_disp": {"start_ms": 100, "end_ms": 110, "high_ms": [[100, 110]]},
  "haptic_gate": {"start_ms": 100, "end_ms": 110, "high_ms": []},
  "lcd_scs": {"edge_csv": "panel-logic.csv"}
}}
```

For DISP and HAPTIC_EN, use decimal timestamps on the PPK2 millisecond clock. The observation must cover the
first sample through the end of the last sample. List every high interval, including
ones clipped at either observation boundary. `[]` means the probe was observed low
throughout. Intervals include their start and exclude their end. A DISP dropout, even
between sample timestamps, invalidates the power window. A successful BLE read at each
end cannot establish uninterrupted display operation.

For RQ4 isolated charge, connect the analyzer to the same transfer marker as PPK2 D4
and to LCD_SCS. Export the two channels together on the aligned PPK2 millisecond
clock. Include initial levels, both levels at each change and a final exclusive
timestamp. Keep enough steady-display time on the analyzer to observe at least two
complete COM commands. This example brackets a D4 pulse from 105 to 106 ms.

```csv
time_ms,lcd_scs,transfer
99,0,0
103.200,1,0
103.228,0,0
105,0,1
106,0,0
119.200,1,0
119.228,0,0
120,0,0
```

Use the full joint edge export for each analyzer acquisition and preserve its clock
origin and timestamp precision. The analyzer compares D4 at each PPK2 digital
sample timestamp and counts all D4 pulses in the window, including ones between
samples. For charge attribution,
any SCS assertion within an integrated sample counts as activity. An SCS or
HAPTIC_EN assertion during the physical D4 pulse also excludes it from the isolated mean.

Within each matched condition, independent PPK2 runs can use disjoint intervals from
one continuous analyzer recording. If two PPK2 windows overlap on the analyzer
clock, formal transfer-charge comparisons require a difference in SCS or D4 on an
interval observed by both sources. An extra COM command after the shorter export
ends gives no evidence about the shared interval.

The summary hashes the full joint waveform and the portion used for charge. When
the cached ranges cannot establish independence, supply the original edge CSVs.
`compare` matches their byte hashes to the summaries and checks the joint levels
over their common coverage. A formal comparison stops if the acquisitions remain
indistinguishable. A pilot report flags insufficient evidence in its warnings.

```sh
uv run pocketpet-analysis compare "summaries/*.json" --metric rq4.window_incremental_charge_uc \
  --lcd-scs-source "raw/*.edges.csv"
```

The current 1 MHz firmware sends two-byte
commands and 162-byte row packets with 6 µs setup and 2 µs hold. The analyzer
accepts complete high pulses of 24–48 µs or 1.304–2.608 ms, at least 6 µs low
between transactions and a COM period between 1/66 s and 1/57 s. Each complete
D6 frame must account for 21 row packets. The first SCS assertion must follow the
last sampled D6 low before the frame. The final packet can end at the next sampled
low. At 100 kS/s, a low at 9.000 ms followed by a high at 9.010 ms is consistent
with a packet starting at 9.0095 ms. Verify the physical SCLK, M1 and DISP timing
on the fitted board.

A quiet RQ2 window also needs HAPTIC_EN (U9.1) low throughout. A queued Find can still
raise EN and configure U5 after the phone receives its write acknowledgement. A failed
start can leave D3 low throughout. Normal serial COM maintenance continues in quiet RQ2.
Finish the discovery-time Panel Status read before starting a quiet window. A State
notification cannot complete that read.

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

For isolated transfer charge on revA, add HAPTIC_EN at U9.1 and LCD_SCS at J5.6 to the
[synchronized DISP recording](#compact-reva-logic-probes). SCS captures the polarity commands
sent about every 16 ms while D6 is low. Verify the analyzer can resolve the short SCS pulses
and record every assertion, including row transfers. The analyzer excludes samples that
overlap either probe from quiet background. A D4 pulse overlapping either signal cannot
contribute to the isolated mean. A probe edge exactly at the end of a sample belongs to
the following sample. Characterize analog settling after SCS falls on the fitted board
before attributing the entire incremental battery-input charge to BLE.

Older manifests may supply `haptic_gate` in `observations.rq4`. Each D3 onset needs gate-high
evidence in the same sample. D3 may stay high after EN falls. If the evidence conflicts, the
analyzer drops the gate observation and recalculates background with the remaining signals.
With either probe unavailable, otherwise isolated pulses have `overlap: null`. The analyzer
still counts complete transfers and scores receipts. Window incremental charge uses the
background observed in that run. A legacy SCS interval list alone cannot establish
clock alignment. Missing synchronization, a cropped frame or mismatched D4 leaves
SCS out of the background calculation. An impossible pulse width or missing
maintenance invalidates the supplied waveform.

For both transfer-charge metrics, use one PPK2 sample period, marker map and set
of corroborated probes across all pairs in a condition. Keep the board, supply,
phone/OS, workload, commands and feedback settings matched across those pairs.
Identify the physical board with `metadata.board_id` for formal transfer charge.
Formal RQ4 totals also require continuous sampling and resolved marker levels,
including manifests with only the RQ label and DISP. Both summary generation and
comparison of saved summaries check the quality counts. Regenerate incompatible
summaries from the original acquisition and the joint edge export.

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
Version 3 of `lcd_scs_evidence` stores the analyzer coverage and the hash of the
measured interval. Version 2 retains its PPK2 binding and can verify disjoint
windows with no pixel writes. For overlapping version 2 windows with no pixel writes,
supply the hash-matched original edge CSVs or regenerate the summaries. A version 2
run with pixel writes needs a new summary to check the exact D6 low samples.
Earlier versions require a new summary from each PPK2 capture and its joint edge CSV.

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

The live bench screen writes one JSON object per line in a new file for each session. Identify the PPK2 integration boundaries on the phone's elapsed clock using a shared timing reference. Read parameters once before and once after the window, then extract the observation from the phone log:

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
