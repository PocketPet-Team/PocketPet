"""Integrate a capture and attribute its charge to operating states and events.

Every sample belongs to exactly one (state, active events) group, read from the logic
markers. A state's background current is its mean current while no event is active. An
event group is charged only for what it draws above that background, so overlapping
events are reported as their own group and no charge is counted twice.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Iterable
from decimal import Decimal
from fractions import Fraction
from itertools import chain, pairwise
from typing import Any

import numpy as np

from pocketpet_analysis.manifest import MarkerMap
from pocketpet_analysis.ppk2 import SAMPLE_CLOCK_VERSION, CaptureReader, Chunk, median_period_s
from pocketpet_analysis.trace import LogicProbe, MarkerTrace, decimal_ms

UC_PER_MAH = 3.6e6
# A timestamp step longer than this many sample periods means the export dropped samples.
GAP_FACTOR = 1.5


def _step_quality(counts: Counter[Decimal], period_s: Decimal) -> tuple[int, int, float]:
    """Apply the capture's regularity and dropped-sample thresholds on its CSV clock."""
    period_ms = Fraction(period_s) * 1000
    tolerance_ms = (1 + period_ms) / 1_000_000  # atol=1e-6 ms, rtol=1e-6
    gap_start_ms = Fraction(GAP_FACTOR) * period_ms
    irregular = gaps = 0
    missing_ms = Fraction(0)
    for step, count in counts.items():
        step_ms = Fraction(step)
        if abs(step_ms - period_ms) > tolerance_ms:
            irregular += count
        if step_ms > gap_start_ms:
            gaps += count
            missing_ms += count * (step_ms - period_ms)
    return irregular, gaps, float(missing_ms)


def _capture_period(chunks: Iterable[Chunk]) -> tuple[Decimal, Iterable[Chunk]]:
    """Infer a period for an in-memory stream without an original CSV clock."""
    stream = iter(chunks)
    first = next(stream, None)
    if first is None:
        raise ValueError("the capture has no samples")
    head = [first]
    times = first.time_ms
    if times.size == 1:
        second = next(stream, None)
        if second is None:
            raise ValueError("cannot infer the sample period; set sample_period_s")
        head.append(second)
        times = np.concatenate((times, second.time_ms))
    steps = Counter(b - a for a, b in pairwise(map(decimal_ms, times)))
    return median_period_s(steps), chain(head, stream)


def attribute_charge(
    chunks: Iterable[Chunk],
    markers: MarkerMap,
    sample_period_s: float | Decimal | None = None,
    *,
    trace: MarkerTrace | None = None,
    record_clock: bool = False,
    probes: dict[int, LogicProbe] | None = None,
    transfer_reference: LogicProbe | None = None,
) -> dict[str, Any]:
    """Return totals, per-state background, and per-event incremental charge.

    Each sample is charged for one sample period, which matches how the Power Profiler
    averages when it records below 100 kHz. Dropped samples therefore add no charge.
    The period comes from the median timestamp step unless ``sample_period_s`` is given.
    """
    # External signals occupy higher bits. The PPK2 digest covers its eight physical inputs.
    used_mask = markers.used_mask & 0xFF
    probes = probes or {}
    key_count = 1 << (max(probes, default=7) + 1)
    invert = markers.active_low_mask
    current_sum = np.zeros(key_count)
    sample_count = np.zeros(key_count, dtype=np.int64)
    segment_count = np.zeros(key_count, dtype=np.int64)
    event_starts = dict.fromkeys(markers.events, 0)
    transfer_bit = next((1 << ch for ch, name in markers.events.items() if name == "transfer"), 0)
    reference_matches = True
    clock = None
    irregular_steps, gap_count, gap_ms = 0, 0, 0.0
    if isinstance(chunks, CaptureReader) and (
        sample_period_s is None or record_clock or trace is not None
    ):
        first, last, counts = chunks.timestamp_steps()
        inferred = sample_period_s is None
        sample_period_s = median_period_s(counts) if inferred else Decimal(str(sample_period_s))
        irregular_steps, gap_count, gap_ms = _step_quality(counts, sample_period_s)
        if trace is not None and (irregular_steps or gap_count):
            raise ValueError("trial analysis needs a continuous, uniformly sampled capture")
        clock = {
            "version": SAMPLE_CLOCK_VERSION,
            "first_ms": str(first),
            "last_ms": str(last),
            "period_s": str(sample_period_s),
            "method": "decimal-median" if inferred else "declared",
        }
        elapsed_s = float((Fraction(last) - Fraction(first)) / 1000 + Fraction(sample_period_s))
    elif sample_period_s is None:
        sample_period_s, chunks = _capture_period(chunks)
    period_s = float(sample_period_s)
    period_ms = period_s * 1000.0
    probe_period_ms = Fraction(str(sample_period_s)) * 1000
    previous_time: float | None = None
    first_time: float | None = None
    previous_key = 0
    mixed_samples, undriven_samples = 0, 0
    waveform = hashlib.sha256()
    marker_digest = hashlib.sha256()

    for chunk in chunks:
        waveform.update(chunk.waveform_bytes())
        if used_mask and chunk.high is None:
            raise ValueError("the manifest declares markers but the capture has no logic columns")

        times = chunk.time_ms
        if first_time is None:
            first_time = float(times[0])
        if previous_time is not None:
            times = np.concatenate(([previous_time], times))
        steps = np.diff(times)
        if (clock is None or trace is not None) and steps.size and steps.min() <= 0:
            raise ValueError("timestamps are not strictly increasing")
        if clock is None:
            irregular_steps += int(
                np.count_nonzero(~np.isclose(steps, period_ms, rtol=1e-6, atol=1e-6))
            )
            gaps = steps[steps > GAP_FACTOR * period_ms]
            gap_count += gaps.size
            gap_ms += float((gaps - period_ms).sum())

        if used_mask:
            marker_digest.update(chunk.marker_bytes(used_mask))
            key = chunk.high & used_mask
            if invert:
                # X contains both levels and counts as active for either polarity.
                # An undriven input supplies no assertion, even when active low.
                key = ((key ^ invert) | (chunk.mixed & invert)) & ~chunk.undriven
            mixed_samples += int(np.count_nonzero(chunk.mixed & used_mask))
            undriven_samples += int(np.count_nonzero(chunk.undriven & used_mask))
        else:
            key = np.zeros(chunk.current_ua.size, dtype=np.uint8)
        if probes:
            stamps = chunk.timestamp_text if chunk.timestamp_text is not None else chunk.time_ms
            key = key.astype(np.uint16)
            for bit, probe in probes.items():
                active = probe.active_samples(stamps, probe_period_ms)
                key |= active.astype(np.uint16) << bit
            if transfer_reference is not None:
                observed = transfer_reference.active_samples(stamps, probe_period_ms)
                reference_matches &= np.array_equal(observed, (key & transfer_bit) != 0)
        current_sum += np.bincount(key, weights=chunk.current_ua, minlength=key_count)
        sample_count += np.bincount(key, minlength=key_count)

        # Count event assertions, including one that straddles two chunks.
        with_previous = np.concatenate(([previous_key], key))
        starts = key != with_previous[:-1]
        if previous_time is None:
            starts[0] = True
        segment_count += np.bincount(key[starts], minlength=key_count)
        if trace is not None:
            trace.observe(chunk, key, starts, period_ms, clock_checked=clock is not None)
        for channel in event_starts:
            level = (with_previous >> channel) & 1
            event_starts[channel] += int(np.count_nonzero(level[1:] > level[:-1]))

        previous_time = float(chunk.time_ms[-1])
        previous_key = int(key[-1])

    if previous_time is None:
        raise ValueError("the capture has no samples")
    if clock is None:
        elapsed_s = (previous_time - first_time + period_ms) / 1000

    result = _attribute(current_sum * period_s, sample_count * period_s, segment_count, markers)
    result["capture"] = {
        "samples_sha256": waveform.hexdigest(),
        "first_sample_ms": first_time,
        "last_sample_ms": previous_time,
        "samples": int(sample_count.sum()),
        "sample_period_s": period_s,
        "elapsed_s": elapsed_s,
        "irregular_steps": irregular_steps,
        "gap_count": int(gap_count),
        "gap_s": gap_ms / 1000.0,
        "marker_mixed_samples": mixed_samples,
        "marker_undriven_samples": undriven_samples,
    }
    result["event_counts"] = {markers.events[ch]: n for ch, n in sorted(event_starts.items())}
    if transfer_reference is not None:
        result["capture"]["transfer_reference_matches"] = reference_matches
    if used_mask:
        result["capture"]["markers_sha256"] = marker_digest.hexdigest()
    if invert:
        result["capture"]["active_low_events"] = list(markers.active_low_events)
    if clock is not None:
        result["capture"]["sample_clock"] = clock
    return result


def _attribute(
    charge_uc: np.ndarray, duration_s: np.ndarray, segment_count: np.ndarray, markers: MarkerMap
) -> dict[str, Any]:
    """Split per-key charge into state background and event increments."""
    groups: dict[str, dict[tuple[str, ...], list[float]]] = {}
    for key in np.flatnonzero(duration_s):
        by_events = groups.setdefault(markers.state_of(int(key)), {})
        totals = by_events.setdefault(markers.events_of(int(key)), [0.0, 0.0, 0])
        totals[0] += float(charge_uc[key])
        totals[1] += float(duration_s[key])
        totals[2] += int(segment_count[key])

    states, events, warnings = [], [], []
    attributed_uc = 0.0
    for state, by_events in sorted(groups.items()):
        quiet_charge, quiet_duration, _ = by_events.get((), (0.0, 0.0, 0))
        state_duration = sum(duration for _, duration, _ in by_events.values())
        if quiet_duration:
            background_ua = quiet_charge / quiet_duration
            background_uc = background_ua * state_duration
            attributed_uc += background_uc
        else:
            background_ua = background_uc = None
            warnings.append(
                f"state {state!r} has no event-free samples, so its background current and "
                "event increments are undefined"
            )
        states.append(
            {
                "state": state,
                "duration_s": state_duration,
                "background_ua": background_ua,
                "background_charge_uc": background_uc,
            }
        )
        for active, (charge, duration, segments) in sorted(by_events.items()):
            if not active:
                continue
            incremental = None if background_ua is None else charge - background_ua * duration
            attributed_uc += incremental or 0.0
            events.append(
                {
                    "state": state,
                    "events": list(active),
                    "duration_s": duration,
                    "incremental_charge_uc": incremental,
                    "segments": segments,
                }
            )

    total_uc = float(charge_uc.sum())
    total_s = float(duration_s.sum())
    return {
        "total": {
            "duration_s": total_s,
            "charge_uc": total_uc,
            "charge_mah": total_uc / UC_PER_MAH,
            "mean_current_ua": total_uc / total_s,
        },
        "states": states,
        "events": events,
        # Zero up to rounding unless a state above has an undefined background.
        "unattributed_charge_uc": total_uc - attributed_uc,
        "warnings": warnings,
    }
