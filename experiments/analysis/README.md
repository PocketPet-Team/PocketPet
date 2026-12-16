# PocketPet analysis

Python tools that turn a Nordic PPK2 capture into a compact charge summary, compare matched baseline and candidate runs, and generate the trigger schedules for the RQ1 wake-rate sweep.

> **Status:** The pipeline has been tested on synthetic captures. The DK has a provisional marker layout. Wiring, timing accuracy and device currents still need bench verification.

## Setup and checks

Install [uv](https://docs.astral.sh/uv/), then run from `experiments/analysis/`:

```sh
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

`uv sync` needs Python 3.11 or newer and installs NumPy, pytest and Ruff at the versions in `uv.lock`.

## Try it on synthetic data

```sh
uv run pocketpet-analysis synth demo --pairs 10 --seed 1
uv run pocketpet-analysis summarize "demo/*.json" --output-dir demo/summaries
uv run pocketpet-analysis compare "demo/summaries/*.json" --seed 1
```

`synth` writes 20 captures in the Power Profiler CSV layout, each with a manifest. Their currents are arbitrary round numbers and every manifest says `board_rev: synthetic`. The candidate runs advertise at 25 µA where the baseline uses 40 µA, for 5 s per run, so `compare` should report a mean difference near −75 µC. Delete `demo/` afterwards; it is not project data.

## Workflow for a real run

1. Write an experiment definition and run `prepare` (see below). It fixes the run order and writes a manifest skeleton for every run.
2. Capture the runs in the order `plan.csv` lists them. Export CSV from the Power Profiler with timestamp, current, and one of the digital options selected, and save each export under the name its manifest expects.
3. Fill in `ambient_temp_c` in each manifest as you go.
4. Run `summarize` and commit the summary JSON under `experiments/data/`.
5. Run `compare` on the summaries of one research question.

For reconnection, transfer freshness, button and Find timing, precision loads and the mixed-use day, see the [bench analysis guide](../../docs/bench-analysis.md). It describes the optional manifest sections, the physical observations each metric needs and the commands to reproduce the analysis.

For a single pair or a quick trial, `uv run pocketpet-analysis plan --pairs 10 --seed <n>` prints which role runs first in each pair, and the manifests can be written by hand (format below).

## Prepare an experiment

An experiment definition states, before any capture, what a set of matched pairs compares:

```json
{
  "rq": "RQ1",
  "pairs": 10,
  "seed": 20261126,
  "order": "rounds",
  "baseline": {"variant": "polling"},
  "candidate": {"variant": "interrupt"},
  "conditions": [
    {"condition": "wake-0ph", "workload": "wake-sweep-random-0ph-s1"},
    {"condition": "wake-12ph", "workload": "wake-sweep-random-12ph-s1"}
  ],
  "metadata": {
    "board_rev": "nrf52840-dk",
    "board_id": "dk-01",
    "firmware_sha": "<commit of the flashed firmware>",
    "supply_v": 3.7,
    "phone_model": "none",
    "os_version": "none",
    "phase": "pilot"
  },
  "markers_file": "ppk2-markers.json",
  "schedules": ["workloads/*.schedule.json"]
}
```

The values above only show the shape of the file. Then:

```sh
uv run pocketpet-analysis prepare rq1-pilot.plan.json ../data/raw/rq1-pilot
```

`prepare` writes `plan.csv` and one `<run_id>.json` manifest per run into the output directory, which is also where the captures go. `experiments/data/raw/` is ignored by Git, so commit the definition somewhere else. It refuses to replace a file that already exists, because a manifest may hold values recorded during its run.

- `plan.csv` lists the runs in the order to capture them. The two runs of a pair are adjacent and their order is random. With `"order": "rounds"` (the default) each round holds one pair of every condition in a random order, so slow drift in the battery or the room spreads evenly over the conditions. `"order": "grouped"` runs all pairs of a condition together, in the order the definition lists the conditions.
- The same definition always gives the same plan. Change `seed` to get another.
- Each manifest has every field filled in except `metadata.ambient_temp_c`, which is `null`. `summarize` rejects the manifest until the temperature is recorded.
- A role can carry its own `firmware_sha` when baseline and candidate are different commits. Otherwise both use the one in `metadata`.
- `markers` holds the marker block inline, and `markers_file` reads it from a JSON file. Paths in a definition are relative to the definition file.
- `schedules` is optional. When given, every `workload` must be the `schedule_id` of one of those files, and `plan.csv` shows each run's length in `duration_s`.
- A definition whose `phase` is `formal-frozen` needs at least 10 pairs.
- For formal RQ3, put `slow_adv_interval_units` and `adv_fast_duration_ms` in the definition's `candidate` object. Set `candidate_return_phase` on each entry in `conditions`. The generated candidate manifests carry these frozen controls.

## Run manifest

```json
{
  "run_id": "rq3-sep10-p01-baseline",
  "capture": "rq3-sep10-p01-baseline.csv",
  "rq": "RQ3",
  "condition": "separation-10min",
  "workload": "rq3-separation-10min",
  "pair_id": "p01",
  "role": "baseline",
  "variant": "fixed-advertising",
  "metadata": {
    "board_rev": "nrf52840-dk",
    "firmware_sha": "<commit of the flashed firmware>",
    "supply_v": 3.7,
    "ambient_temp_c": 23.5,
    "phone_model": "<model>",
    "os_version": "<version>",
    "phase": "pilot"
  },
  "markers": {
    "state_channels": [0, 1],
    "states": {"0": "sleep", "1": "advertising", "2": "connected"},
    "events": {"2": "button", "3": "find"}
  }
}
```

The values above only show the shape of the file. `capture` is relative to the manifest. Every `metadata` field is required; `phase` is `pilot` or `formal-frozen`, and a bench run with no phone writes `none` for the two phone fields. The `board_id` field names the physical board. Formal RQ3 pairs require it and the [separation controls](../../docs/bench-analysis.md#rq3-separation-and-return). The six fields from `rq` to `variant` are needed by `compare` and can be left out for a standalone capture such as the 24-hour mixed-use run. Optional `sample_period_s` overrides the period inferred from the timestamps, and optional `notes` is copied into the summary.

The optional top-level `source_recording` path identifies the original, untrimmed acquisition, relative to the manifest. For example, a manifest may name `"capture": "first-hour.csv"` and `"source_recording": "day.ppk2"`. Keep this same parent for every export from that acquisition. An original full CSV can serve as its own source. For a crop from a CSV parent, retain the parent's timestamps and resolution. The analyzer checks the export against the samples at those timestamps. For a rebased or averaged instrument export, retain the original native recording and the export settings. Summaries store the CSV byte hash, a format-independent hash of timestamp/current pairs, and the source fingerprint when supplied. Native PPK2 sources use their file hash, and full CSV sources use the decoded waveform hash. Formal RQ3 and RQ4 pairs, pooled formal physical responses and independent full-day validations use this provenance.

For a CSV crop, each GPIO in the manifest's marker map must be present in the parent and match sample by sample. Packed and separate digital columns are equivalent, including mixed (`X`) and undriven (`-`) levels. If a file includes both packed and individual digital columns, each repeated level must agree on every row. A current-only analysis can use an analog-only source. The capture summary records how it checked the source in `source_check` and keeps the waveform fingerprint independent of the marker layout for duplicate detection.

For formal RQ4 total charge, use the complete source CSV or declare the planned integration interval in `metadata.rq4_charge_window_ms` as `[start_ms, exclusive_end_ms]`. The first sample and the end of the final sample must match those bounds. All runs in a condition must cover the same duration. For formal RQ2, regenerate older phone windows from the original completed session JSONL before summarizing. [Phone-window import](../../docs/bench-analysis.md#import-a-phone-window)

### Logic markers

The firmware drives PPK2 logic inputs so the analysis can tell what the tag was doing:

- `state_channels` lists the channels that carry a binary state code, least significant first. `states` names each code. With channels `[0, 1]`, code 2 means D1 high and D0 low.
- `events` maps a channel to an event name. The firmware holds the channel high for as long as the event lasts.

For compact-revA RQ2/RQ4, `prepare` and `summarize` default to the packaged eight-channel map. Remapped leads must retain both ordered state bits, all four states, six events and active-low battery warning. Formal fixed-feedback runs need the FPC SCS, SCLK, SI and DISP levels captured with D4, the full PPK2 reference, and the qualified carrier setup. Set `observations.reva.lcd_scs.fpc_edge_csv` to the original joint edge export. Quiet RQ2 also needs a verified low HAPTIC_EN. RQ4 isolated transfer charge needs HAPTIC_EN and the same background probes, sample period and matched conditions throughout the comparison. Formal RQ4 totals require resolved markers and continuous sampling even with no `observations.rq4`. For other runs an omitted `markers` block treats the capture as one state called `run`. [Marker map](pocketpet_analysis/compact-revA-markers.json) · [FPC wiring and manifest examples](../../docs/bench-analysis.md#compact-reva-logic-probes)

## What `summarize` computes

Each sample is charged for one sample period. The Power Profiler stores the average current of each period when it records below 100 kHz, so this sum is the charge. Samples the export left out add nothing, and the summary reports them as `gap_count` and `gap_s`.

Every sample belongs to one group: its state plus the set of events active at that moment. For each state, `background_ua` is the mean current of the samples with no event active, and `background_charge_uc` applies that current to the whole time in the state. An event group gets only its charge above that background, as `incremental_charge_uc`. Two overlapping events form a third group (`["button", "find"]`), so the overlap is counted once. Background plus increments add up to the total; `unattributed_charge_uc` holds the remainder and is zero unless a state never had a quiet sample.

A logic channel that changed inside one averaged sample is exported as `X`. It counts as high, and `marker_mixed_samples` says how often that happened. A channel exported as `-` counts as low and is tallied in `marker_undriven_samples`.

Charge is in microcoulombs (µA·s). `charge_mah` divides by 3.6 × 10⁶.

## What `compare` computes

Batch `summarize --output-dir` requires distinct, portable output names and refuses to replace existing files. Use a fresh directory for a rerun or select a single output explicitly with `-o`. Run plans also require condition names to remain distinct when lowercased.

`compare` groups summaries by `rq` and `condition`, pairs them by `pair_id`, and refuses a pair whose two runs differ in `board_rev`, `board_id`, `supply_v`, `phone_model`, `os_version` or `workload`. It reports the mean within-pair difference (candidate minus baseline) of `--metric`, which defaults to `total.charge_uc`, and the relative change, each with a 95% bootstrap-t interval that resamples whole pairs.

The output carries `board_revs` and both sets of firmware SHAs. Formal RQ2, RQ3 and RQ4 comparisons require at least ten complete pairs per condition. RQ3 and RQ4 also require the original `source_recording` for every run. Repeated acquisitions under different roles, filenames or pair IDs invalidate the comparison. See the [bench analysis guide](../../docs/bench-analysis.md) for clock-window, advertising and transfer checks.

For formal revA RQ2/RQ4, use the full native analyzer export and set `observations.reva.lcd_scs.ppk2_offset_ms` separately for each run. The comparison checks all five raw levels between shared D4 edges for translated or cropped duplicates. Distinct physical windows may share an original. When compact summaries lack comparable coverage, pass the original exports to `compare` or `clock-savings` with `--lcd-scs-source "raw/*.edges.csv"`. Regenerate older formal summaries to record native timing, idle levels and partial TP11 observations. For RQ2, record the fitted LF network, attach the generated RC application `zephyr/.config` at `observations.rq2.lf_build_config`, and retain any required drift qualification. [Joint acquisition evidence](../../docs/bench-analysis.md#compact-reva-logic-probes) · [Clock assembly and qualification](../../docs/bench-analysis.md#rq2-clock-and-connection-interval)

For two pairs with different observed effects, the point estimate remains available and the bootstrap-t interval is null. Every resample with nonzero spread contains both original observations.

The interval is studentized because the percentile bootstrap is too narrow at this sample size. In a simulation with normal differences and 10 pairs (4000 trials), the percentile interval covered the true mean 90.7% of the time and the bootstrap-t interval 95.0%. With lognormal differences both fell short, at 81% and 92%, so check the within-pair differences for strong skew before quoting an interval.

## Wake-rate sweep and break-even (RQ1)

RQ1 asks at what rate of unwanted wakes the interrupt-driven wake policy stops saving charge over periodic polling. The bench answers it with a sweep: each matched pair runs the polling baseline and the interrupt candidate against the same trigger schedule, and the sweep repeats that at several trigger rates.

### Trigger schedules

A schedule lists when the replay rig fires a wake trigger, in whole milliseconds from the start of a run:

```json
{
  "schema": 1,
  "schedule_id": "wake-sweep-random-3ph-s1",
  "duration_ms": 3600000,
  "min_gap_ms": 5000,
  "source": {"type": "generated", "pattern": "random", "seed": 1},
  "times_ms": [91250, 402117, 610554]
}
```

`sweep` writes one schedule per rate:

```sh
uv run pocketpet-analysis sweep workloads --rates 0 6 12 24 48 --duration-s 3600 --min-gap-ms 5000 --seed 1
```

The numbers in that command are examples. The rates, the run length, and the gap are pilot parameters that have not been chosen. Each schedule holds exactly `rate × duration` triggers, so a rate that does not give a whole number is refused. `--pattern random` (the default) places them at random and `--pattern periodic` spaces them evenly. Either way no trigger falls within `--min-gap-ms` of another, of the start, or of the end. Set the gap to at least the time the tag needs to finish handling one wake. Include rate 0: it measures the saving the other rates are compared against.

`import-schedule` turns recorded interrupt times into a schedule, so a desk or bag-carry recording can be replayed on the bench:

```sh
uv run pocketpet-analysis import-schedule bag-walk.csv --schedule-id bag-walk --duration-s 1800 --min-gap-ms 5000 -o workloads/bag-walk.schedule.json
```

The recording is a CSV with a `time_ms` column, in order, counted from the start of the recording. A trigger closer than the gap to the one kept before it is dropped, and `source.dropped_triggers` records how many were. How the tag will log these timestamps is not designed yet, so this input format is provisional.

A run that replays a schedule names it in the manifest's `workload` field, using the `schedule_id`.

### Try it on synthetic data

```sh
uv run pocketpet-analysis sweep demo/schedules --rates 0 6 12 24 48 --duration-s 1800 --min-gap-ms 5000 --seed 1
uv run pocketpet-analysis synth demo/runs --schedules "demo/schedules/*.json" --pairs 10 --seed 1
uv run pocketpet-analysis summarize "demo/runs/*.json" --output-dir demo/summaries
uv run pocketpet-analysis breakeven "demo/summaries/*.json" --schedules "demo/schedules/*.json" --seed 1
```

The synthetic polling run draws 20 µA whatever the triggers do. The synthetic interrupt run idles at 8 µA and adds 3000 µA for 1 s per trigger. These are arbitrary round numbers, chosen so the two policies meet at 14.4 triggers per hour. `breakeven` should report a rate near that, a saving near 12 µA, and about 3000 µC per trigger. Delete `demo/` afterwards.

### What `breakeven` computes

For every pair it takes the difference in mean current, candidate minus baseline, and the trigger rate of the schedule the pair replayed. It fits a straight line through the differences against the rate and reports:

- `saving_at_zero_ua`, the candidate's saving with no triggers (the line's intercept, sign reversed);
- `charge_per_trigger_uc`, what one trigger costs the candidate (the slope over one hour);
- `break_even_rate_per_h`, the rate where the line crosses zero;
- `rates`, the measured mean difference at each rate with its own interval, next to the fitted value.

Each figure has a 95% bootstrap-t interval. Whole pairs are resampled, and only among pairs measured at the same rate, so every resample keeps the sweep's design.

`breakeven` warns when:

- the break-even rate lies outside the measured rates, so it is an extrapolation;
- the fitted line misses a rate's own interval, which suggests the cost per trigger is not constant (wakes that overlap at high rates would do this);
- the slope's interval reaches zero. The break-even rate then has no bounded interval and `break_even_ci` is `null`;
- the saving with no triggers is not distinguishable from zero;
- a run's length differs from its schedule's by more than 1%.

The trigger rate comes from the schedule, not from the capture. Validate the delivered wake edges separately with `check-replay` and an aligned interrupt recording before interpreting the fitted break-even rate.

The interval was chosen by simulation, as for `compare`. With five rates, ten pairs per rate, and normal noise, it covered the true break-even rate in 94.3% and 94.9% of 2000 trials at two noise levels. With lognormal noise it covered 92.7%. With three pairs per rate it covered 97.7% at low noise and 93.4% at high noise, and in the high-noise case 3.5% of trials had no bounded interval. A percentile interval covered 85% to 94% in the same designs.

## Other commands

`response` scores timing trials against the response targets. It reads a CSV with `run_id` and `latency_ms` columns, treats a blank latency as a timeout, and counts timeouts as failures:

```sh
uv run pocketpet-analysis response trials.csv --threshold-ms 150
```

The CSV command's `meets_target` field compares the observed fraction with the requested target. Its interval is approximate with few runs and unavailable for one run. Use [response-criteria](../../docs/bench-analysis.md#button-and-nearby-find) to evaluate formal physical observations with their phase and source metadata.

`budget` converts a cell capacity and runtime target into an average current, and compares a summary against it:

```sh
uv run pocketpet-analysis budget --capacity-mah 100 --days 60 --summary run.summary.json
```

Pass the measured usable capacity once it exists. `covers_24h` is false for a shorter capture, whose `projected_daily_mah` is only an extrapolation.

## Limits

- The reader handled about 0.5 million rows per second on the development laptop, so a 24-hour capture at 1 kHz takes roughly three minutes. A 24-hour export at 100 kHz is too large to process this way.
- The Power Profiler records currents below 0.2 µA as zero.
- Logic channels other than those named in the manifest are ignored.

The export format was checked against [`exportChartAction.ts`](https://github.com/NordicSemiconductor/pc-nrfconnect-ppk/blob/aff05f489d52dfa062bb03184224ec45aa9ac5aa/src/actions/exportChartAction.ts) in Power Profiler 4.4.1.

### Labeled motion captures

Run `uv run pocketpet-analysis score-motion motion.json` on each battery-powered recording. Use the unfiltered interrupt CSV with a `time_ms` column from the same clock as the pickup annotations. The JSON sidecar needs the usual `metadata` block plus the following fields (illustrative timing):

```json
{
  "run_id": "pickup-example", "condition": "graded-bag-carry",
  "interrupts_csv": "wakes.csv", "duration_ms": 30000,
  "pickup_times_ms": [9000, 20000], "pickup_window_ms": 300
}
```

Append the run metadata before use. Each label matches the first interrupt from its onset through its inclusive deadline. Extra interrupts, including duplicates and additional interrupts within a pickup window, count as unnecessary wakes. Their hourly rate uses the entire recording duration. Pass an empty label list for a desk or carry segment with no deliberate pickups. Keep conditions separate and use fully observed, disjoint windows on the half-open recording interval. Select the window in the pilot and freeze it for formal comparisons. The compact output retains per-pickup outcomes and board/firmware metadata.

Use the [replay cursor and host preview](../replay-controller/README.md) to turn the recorded or generated schedule into C data and check pulse timing before connecting the rig.


To verify a bench replay, use the same motion sidecar with `schedule_origin_ms` (the synchronized arm edge on the recording clock) and `tolerance_ms`. Run `uv run pocketpet-analysis check-replay motion.json workload.schedule.json`. The recording must cover the full schedule. Record any RAM capture faults as `overflow` and `sample_error` booleans. Faulted runs are rejected. The checker matches the nearest wake within each inclusive timing window, reports missing and extra edges on the schedule clock, and sets `matches_schedule`. Wakes outside the scheduled run are excluded. Keep the tolerance below half the separation of adjacent triggers.
