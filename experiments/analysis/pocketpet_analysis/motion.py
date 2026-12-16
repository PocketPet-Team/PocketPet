"""Score labeled pickups against the original, unfiltered wake interrupt log."""

import json
from bisect import bisect_left, bisect_right
from pathlib import Path

from pocketpet_analysis.manifest import parse_metadata
from pocketpet_analysis.power import positive
from pocketpet_analysis.schedule import MS_PER_HOUR, Schedule, interrupt_times
from pocketpet_analysis.trace import decimal_ms, number


def _recording(path: Path) -> tuple[dict, list[float]]:
    run = json.loads(path.read_text(encoding="utf-8"))
    run["metadata"] = parse_metadata(run["metadata"])
    for field in ("run_id", "condition"):
        if not isinstance(run[field], str) or not run[field].strip():
            raise ValueError(f"{field} must be a non-empty label")
    duration = positive(run["duration_ms"], "duration_ms")
    if run.get("overflow", False) is not False or run.get("sample_error", False) is not False:
        raise ValueError("capture overflow or sample error invalidates the recording")
    return run, interrupt_times(path.parent / run["interrupts_csv"], duration)


def score_motion(path: Path) -> dict:
    run, wakes = _recording(path)
    duration = run["duration_ms"]
    window = positive(run["pickup_window_ms"], "pickup_window_ms")
    if not isinstance(run["pickup_times_ms"], list):
        raise ValueError("pickup_times_ms must be a list")
    detections = []
    last_deadline = -1.0
    for label in run["pickup_times_ms"]:
        start = number(label, "pickup time")
        deadline = decimal_ms(start) + decimal_ms(window)
        if decimal_ms(start) <= last_deadline or start < 0 or deadline >= decimal_ms(duration):
            raise ValueError("pickup windows must be disjoint and fully observed")
        index = bisect_left(wakes, start)
        wake = wakes[index] if index < len(wakes) and decimal_ms(wakes[index]) <= deadline else None
        detections.append({"pickup_ms": start, "wake_ms": wake})
        last_deadline = deadline

    detected = sum(row["wake_ms"] is not None for row in detections)
    extra = len(wakes) - detected
    return {
        "run_id": run["run_id"],
        "condition": run["condition"],
        "metadata": run["metadata"],
        "duration_ms": duration,
        "pickup_window_ms": window,
        "detections": detections,
        "missed_pickups": len(detections) - detected,
        "unnecessary_wakes": extra,
        "unnecessary_wakes_per_hour": extra * MS_PER_HOUR / duration,
        "interrupt_count": len(wakes),
    }


def check_replay(path: Path, schedule: Schedule) -> dict:
    """Compare observed wake edges with the predeclared schedule on an aligned clock."""
    run, raw = _recording(path)
    origin = decimal_ms(number(run["schedule_origin_ms"], "schedule_origin_ms"))
    tolerance = decimal_ms(number(run["tolerance_ms"], "tolerance_ms"))
    stop = origin + schedule.duration_ms
    if origin < 0 or stop > decimal_ms(run["duration_ms"]) or tolerance < 0:
        raise ValueError("recording must cover the full schedule; tolerance must be nonnegative")
    times = schedule.times_ms
    if any(b - a <= 2 * tolerance for a, b in zip(times, times[1:], strict=False)):
        raise ValueError("trigger tolerance windows overlap")
    observed = [t - origin for t in map(decimal_ms, raw) if origin <= t < stop]
    matched = set()
    errors = []
    missing = []
    for t in times:
        left = bisect_left(observed, t - tolerance)
        right = bisect_right(observed, t + tolerance)
        if left == right:
            missing.append(t)
        else:
            # Use the closest edge. Additional edges remain visible as extra wakes.
            best = min(range(left, right), key=lambda i: abs(observed[i] - t))
            matched.add(best)
            errors.append(float(observed[best] - t))
    extra = [float(t) for i, t in enumerate(observed) if i not in matched]
    return {
        "run_id": run["run_id"],
        "metadata": run["metadata"],
        "condition": run["condition"],
        "schedule_id": schedule.schedule_id,
        "schedule_origin_ms": float(origin),
        "tolerance_ms": float(tolerance),
        "expected_count": len(times),
        "observed_count": len(observed),
        "missing_ms": missing,
        "extra_ms": extra,
        "max_abs_error_ms": max(map(abs, errors), default=None),
        "matches_schedule": not missing and not extra,
    }
