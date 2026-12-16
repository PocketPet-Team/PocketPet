"""Trial outcomes from PPK2 markers and external observations on the capture clock."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from decimal import Decimal
from typing import Any

from pocketpet_analysis import rq3
from pocketpet_analysis.capture_identity import check_new_capture
from pocketpet_analysis.stats import MIN_FORMAL_PAIRS, success_rate_ci
from pocketpet_analysis.trace import MarkerTrace, decimal_ms, number, records

THRESHOLD_MS = {"button": 150, "find": 2000}
TARGET_RATE = 0.95
FRESHNESS_EVIDENCE_VERSION = 3
HAPTIC_GATE_EVIDENCE_VERSION = 2


def _elapsed_ms(start: float, end: float) -> Decimal:
    # Classify at the precision of the recorded timestamps. Subtracting binary
    # floats can push an exactly on-time observation past its frozen deadline.
    return decimal_ms(end) - decimal_ms(start)


def _deadline(section: dict, field: str) -> Decimal:
    limit = decimal_ms(number(section[field], field))
    if limit <= 0:
        raise ValueError(f"{field} must be positive")
    return limit


def reconnect(trace: MarkerTrace, section: dict) -> dict:
    timeout = _deadline(section, "timeout_ms")
    tolerance = number(section.get("apart_tolerance_ms", 0), "apart_tolerance_ms")
    if tolerance < 0:
        raise ValueError("apart_tolerance_ms must be nonnegative")
    if "connected" not in trace.markers.state_names.values() or any(
        trace.markers.state_of(key).startswith("unmapped_") for key in set(trace.keys)
    ):
        raise ValueError("reconnection trials need decoded link states including connected")
    linked = [trace.markers.state_of(key) == "connected" for key in trace.keys]
    lost, restored = [], []
    for i in range(1, len(linked)):
        if linked[i] != linked[i - 1]:
            (restored if linked[i] else lost).append(trace.times[i])

    rows = []
    finished = Decimal("-Infinity")
    for trial in records(section, "trials"):
        depart = trace.timestamp(trial["depart_ms"], markers_allowed=False)
        back = trace.timestamp(trial["return_ms"], markers_allowed=False)
        if decimal_ms(depart) <= finished or depart >= back:
            raise ValueError("separation trials must be ordered and disjoint")
        loss = bisect_left(lost, depart)
        if (
            loss == len(lost)
            or lost[loss] >= back
            or (lost[loss] != depart and trace.state_at(depart) != "connected")
        ):
            raise ValueError("separation needs an established link and observed loss before return")
        i = bisect_left(restored, lost[loss])
        recovery = restored[i] if i < len(restored) else None
        if recovery is not None and recovery < back:
            raise ValueError("link restored before the recorded phone return")
        latency = _elapsed_ms(back, recovery) if recovery is not None else None
        success = latency is not None and latency <= timeout
        if not success and _elapsed_ms(back, trace.last_ms) < timeout:
            raise ValueError("capture ends before the reconnection timeout")
        finished = decimal_ms(recovery) if success else decimal_ms(back) + timeout
        state_at_return = trace.state_at(back)
        rows.append(
            {
                "depart_ms": depart,
                "return_ms": back,
                "state_at_return": state_at_return,
                "advertising": rq3.observed_advertising(trace, lost[loss], recovery),
                "apart_ms": float(_elapsed_ms(depart, back)),
                "apart_charge_uc": trace.apart_charge_at[back] - trace.apart_charge_at[depart],
                "recovery_ms": float(latency) if success else None,
            }
        )
        if recovery == back:
            previous_key = trace.keys[bisect_left(trace.times, back) - 1]
            rows[-1]["advertising_at_return"] = trace.markers.state_of(previous_key)
    latencies = [r["recovery_ms"] for r in rows if r["recovery_ms"] is not None]
    return {
        "timeout_ms": float(timeout),
        "apart_tolerance_ms": tolerance,
        "trials": rows,
        "timeouts": len(rows) - len(latencies),
        "apart_charge_uc": sum(r["apart_charge_uc"] for r in rows),
        "mean_recovery_ms": sum(latencies) / len(latencies) if latencies else None,
    }


def haptic_starts_gated(trace: MarkerTrace) -> bool:
    bits = {name: 1 << ch for ch, name in trace.markers.events.items()}
    was_running = False
    for key in trace.keys:
        # D3 may stay high after the latch closes. Its onset (or the
        # opening sample of a clipped onset) must have gate evidence.
        running = bool(key & bits["haptic"])
        if running and not was_running and not (key & bits["haptic_gate"]):
            return False
        was_running = running
    return True


def _transfer_windows(trace: MarkerTrace, summary: dict) -> list[dict]:
    if "transfer" not in trace.markers.events.values():
        raise ValueError("RQ4 needs the transfer marker")
    background = {r["state"]: r["background_ua"] for r in summary["states"]}
    windows = []
    active = None
    for i, key in enumerate(trace.keys):
        events = trace.markers.events_of(key)
        if "transfer" not in events:
            active = None
            continue
        if i == 0 or i + 1 == len(trace.keys):
            raise ValueError("capture starts or ends inside a transfer pulse")
        if active is None:
            active = {"start_ms": trace.times[i], "overlap": False, "incremental_charge_uc": 0.0}
            windows.append(active)
        state = trace.markers.state_of(key)
        if background[state] is None:
            active["incremental_charge_uc"] = None
        elif active["incremental_charge_uc"] is not None:
            dt = (trace.times[i + 1] - trace.times[i]) / 1000
            charge = trace.charge_uc[i + 1] - trace.charge_uc[i]
            active["incremental_charge_uc"] += charge - dt * background[state]
        active["end_ms"] = trace.times[i + 1]
        active["overlap"] |= len(events) > 1
    return windows


def transfers(
    trace: MarkerTrace,
    section: dict,
    summary: dict,
    haptic_gate: dict | None = None,
    *,
    probe_overlaps: list[bool] | None = None,
) -> dict:
    windows = _transfer_windows(trace, summary)
    if probe_overlaps:
        # A real collision can precede the first PPK2 sample that reads D4 high.
        for pulse, observed in zip(windows, probe_overlaps, strict=True):
            pulse["overlap"] |= observed
    reva = summary["metadata"]["board_rev"].casefold() == "compact-reva"
    gate_observed = "haptic_gate" in trace.markers.events.values()
    scs_observed = "lcd_scs" in trace.markers.events.values()
    if reva and not (gate_observed and scs_observed):
        for pulse in windows:
            if not pulse["overlap"]:
                pulse["overlap"] = None  # D3 misses preparation; D6 misses standalone M1.
    charges = [p["incremental_charge_uc"] for p in windows]
    clean = [p["incremental_charge_uc"] for p in windows if p["overlap"] is False]
    result = {
        "transfer_count": len(windows),
        "pulses": windows,
        "window_incremental_charge_uc": sum(charges) if None not in charges else None,
        "mean_isolated_incremental_uc": sum(clean) / len(clean)
        if clean and None not in clean
        else None,
    }
    if reva:
        result["haptic_gate_observed"] = gate_observed
        result["lcd_scs_observed"] = scs_observed
        if gate_observed:
            result["haptic_gate_evidence_version"] = HAPTIC_GATE_EVIDENCE_VERSION
            result["haptic_gate"] = haptic_gate
    if "updates" not in section and "freshness_limit_ms" not in section:
        return result
    limit = _deadline(section, "freshness_limit_ms")
    pulse_starts = [pulse["start_ms"] for pulse in windows]
    link_starts = []
    linked = False
    for stamp, key in zip(trace.times, trace.keys, strict=True):
        connected = trace.markers.state_of(key) == "connected"
        if connected and not linked:
            link_starts.append(stamp)
        linked = connected
    ages = []
    holds = []
    indexed_receipts = {}
    missing = 0
    previous_due = previous_receipt = -float("inf")
    latest_submission = -float("inf")
    for update in sorted(
        records(section, "updates"), key=lambda row: number(row["due_ms"], "due_ms")
    ):
        due = trace.timestamp(update["due_ms"], markers_allowed=False)
        if due == previous_due:
            raise ValueError("duplicate scheduled RQ4 update")
        previous_due = due
        received = update["received_ms"]
        if "transfer_index" in update:
            index = update["transfer_index"]
            if type(index) is not int or not 1 <= index <= len(windows):
                raise ValueError("transfer_index must identify an observed transfer pulse")
            queued = windows[index - 1]["start_ms"]
            if trace.state_at(queued) != "connected":
                raise ValueError("an indexed transfer needs an established link at submission")
            if queued < due or (received is not None and queued > number(received, "received_ms")):
                raise ValueError("transfer start must follow the due time and precede receipt")
            if indexed_receipts.setdefault(index, received) != received:
                raise ValueError("updates assigned to the same transfer must share its receipt")
            holds.append(float(_elapsed_ms(due, queued)))
        receipt_order = (
            float("inf") if received is None else trace.timestamp(received, markers_allowed=False)
        )
        if receipt_order < previous_receipt:
            raise ValueError("a newer snapshot supersedes every earlier update by its receipt time")
        if receipt_order != previous_receipt:
            # A full snapshot submitted on or after this due time would already
            # cover it at the previous receipt, even without a transfer index.
            if latest_submission >= due:
                raise ValueError(
                    "distinct first receipts need separate transfers before the next due time"
                )
            latest_submission = -float("inf")
        previous_receipt = receipt_order
        if received is None:
            if _elapsed_ms(due, trace.last_ms) < limit:
                raise ValueError("capture ends before the update freshness deadline")
            missing += 1
            continue
        received = receipt_order
        age = _elapsed_ms(due, received)
        if age < 0:
            raise ValueError("update received before it was due")
        if trace.state_at(received) != "connected":
            raise ValueError("an RQ4 receipt needs an established link at receipt time")
        link_start = link_starts[bisect_right(link_starts, received) - 1]
        earliest = max(due, link_start)
        if "transfer_index" in update:
            if queued < link_start:
                raise ValueError("the indexed transfer and receipt must share a connection")
        else:
            possible = bisect_left(pulse_starts, earliest)
            if possible == len(pulse_starts) or pulse_starts[possible] > received:
                raise ValueError("no transfer on the receipt's link between due time and receipt")
            queued = pulse_starts[possible]
        latest_submission = max(latest_submission, queued)
        ages.append(age)
    stale = missing + sum(age > limit for age in ages)
    return result | {
        "freshness_evidence_version": FRESHNESS_EVIDENCE_VERSION,
        "freshness_limit_ms": float(limit),
        "updates": len(ages) + missing,
        "undelivered": missing,
        "verified_receipts": len(ages),
        "updates_with_transfer_index": len(holds),
        "max_observed_hold_ms": max(holds, default=None),
        "max_delivered_age_ms": float(max(ages)) if ages else None,
        "freshness_failures": stale,
        "meets_freshness": stale == 0,
    }


def responses(trace: MarkerTrace, section: dict) -> dict:
    source = section["source"]
    if source not in ("physical", "firmware-proxy", "synthetic"):
        raise ValueError("response source must be physical, firmware-proxy or synthetic")
    grouped: dict[str, list] = defaultdict(list)
    requests, outcomes = set(), set()
    for row in records(section, "trials"):
        kind = row["kind"]
        if kind not in THRESHOLD_MS:
            raise ValueError("response kind must be button or find")
        request = trace.timestamp(row["request_ms"], markers_allowed=source != "physical")
        if (kind, request) in requests:
            raise ValueError("duplicate response trial request")
        requests.add((kind, request))
        if kind == "find" and trace.state_at(request) != "connected":
            raise ValueError("a nearby Find request needs an established link at request time")
        latency = None
        if row["response_ms"] is not None:
            onset = trace.timestamp(row["response_ms"], markers_allowed=source != "physical")
            if onset < request or (kind, onset) in outcomes:
                raise ValueError("response precedes its request or was already used")
            outcomes.add((kind, onset))
            latency = _elapsed_ms(request, onset)
        elif _elapsed_ms(request, trace.last_ms) < THRESHOLD_MS[kind]:
            raise ValueError("capture ends before the response deadline")
        grouped[kind].append(latency)
    return {
        "source": source,
        "by_kind": {
            kind: {
                "threshold_ms": THRESHOLD_MS[kind],
                "latencies_ms": [float(v) if v is not None else None for v in values],
                "trials": len(values),
                "successes": sum(v is not None and v <= THRESHOLD_MS[kind] for v in values),
                "timeouts": values.count(None),
            }
            for kind, values in grouped.items()
        },
    }


def response_criteria(summaries: list[dict], seed: int, resamples: int) -> list[dict]:
    groups: dict[tuple, list] = defaultdict(list)
    seen = set()
    captures = {}
    for summary in summaries:
        if summary["run_id"] in seen:
            raise ValueError(f"duplicate run {summary['run_id']!r}")
        seen.add(summary["run_id"])
        labels = {k: summary.get(k) for k in ("rq", "condition", "workload", "role", "variant")}
        if labels["condition"] is not None:
            if not isinstance(labels["condition"], str):
                raise ValueError("response condition must be a name")
            labels["condition"] = labels["condition"].strip() or None
        labels.update({k: summary["metadata"][k] for k in ("phase", "board_rev", "firmware_sha")})
        block = summary["responses"]
        if len(summaries) > 1:
            check_new_capture(
                summary,
                captures,
                require_source=(
                    labels["phase"] == "formal-frozen" and block["source"] == "physical"
                ),
            )
        for kind, counts in block["by_kind"].items():
            group = labels | {"source": block["source"], "kind": kind}
            groups[tuple(group.items())].append(counts)
    results: list[dict[str, Any]] = []
    for key, rows in groups.items():
        labels = dict(key)
        rate = success_rate_ci(
            [r["successes"] for r in rows],
            [r["trials"] for r in rows],
            seed=seed,
            resamples=resamples,
        )
        observed = rate["success_rate"] >= TARGET_RATE
        formal_physical = (
            labels["source"] == "physical"
            and labels["phase"] == "formal-frozen"
            and labels["condition"] is not None
            and rate["runs"] >= MIN_FORMAL_PAIRS
        )
        results.append(
            labels
            | rate
            | {
                "timeouts": sum(r["timeouts"] for r in rows),
                "threshold_ms": THRESHOLD_MS[labels["kind"]],
                "target_rate": TARGET_RATE,
                "observed_rate_meets_target": observed,
                "physical_target_met": observed if formal_physical else None,
            }
        )
    return results
