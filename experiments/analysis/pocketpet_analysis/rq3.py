"""Frozen RQ3 advertising controls shared by experiment plans and paired comparisons."""

from bisect import bisect_left, bisect_right
from typing import Any

from pocketpet_analysis.trace import MarkerTrace, decimal_ms, number

RQ3_CONTROLS = ("initial_adv_interval_units", "tx_power_dbm", "lfclk", "phone_locked")
RQ3_SWITCH_CONTROLS = ("adv_fast_duration_ms", "slow_adv_interval_units", "candidate_return_phase")
# NCS controller TX power choices for the nRF52840 in both research boards.
NRF52840_TX_DBM = {-40, -20, -16, -12, -8, -4, 0, 2, 3, 4, 5, 6, 7, 8}


def control_value(metadata: dict, field: str) -> Any:
    value = metadata.get(field)
    if field == "lfclk" and isinstance(value, str):
        clock = value.strip().lower()
        return "crystal" if clock == "xtal" else clock
    return value


def expected_return_phase(meta: dict, role: str, condition: str, run_id: str) -> str:
    for field in ("board_id", "board_rev", "phone_model", "os_version"):
        if not isinstance(meta.get(field), str) or meta[field].strip().lower() in ("", "none"):
            raise ValueError(f"formal RQ3 run {run_id!r} needs {field}")
    for field in ("command_sequence", "feedback_settings"):
        value = meta.get(field)
        if field == "command_sequence" and isinstance(value, list):
            continue  # An explicit empty sequence means the operator issued no commands.
        if isinstance(value, str):
            value = value.strip()
        if not isinstance(value, (str, list, dict)) or not value:
            raise ValueError(f"formal RQ3 run {run_id!r} needs {field}")
    if meta["supply_v"] <= 0:
        raise ValueError("formal RQ3 requires positive supply_v")
    interval = meta.get("initial_adv_interval_units")
    if type(interval) is not int or not 32 <= interval <= 16384:
        raise ValueError("formal RQ3 needs initial_adv_interval_units in the firmware range")
    power = meta.get("tx_power_dbm")
    if type(power) is not int or power not in NRF52840_TX_DBM:
        raise ValueError("formal RQ3 needs a configured nRF52840 tx_power_dbm")
    if control_value(meta, "lfclk") not in ("crystal", "rc"):
        raise ValueError("formal RQ3 needs the observed lfclk (crystal/XTAL or RC)")
    if meta.get("phone_locked") is not True:
        raise ValueError("formal RQ3 requires phone_locked to be true")
    expected = "adv_fast"
    if role == "candidate":
        slow = meta.get("slow_adv_interval_units")
        duration = meta.get("adv_fast_duration_ms")
        if type(slow) is not int or not interval < slow <= 16384:
            raise ValueError("formal RQ3 needs a slower candidate slow_adv_interval_units")
        if type(duration) is not int or not 1 <= duration <= 4294967:
            raise ValueError("formal RQ3 needs the configured candidate adv_fast_duration_ms")
        expected = meta.get("candidate_return_phase")
        if expected not in ("adv_fast", "adv_slow"):
            raise ValueError("formal RQ3 needs the frozen candidate_return_phase")
        named_phase = {"before-switch": "adv_fast", "after-switch": "adv_slow"}.get(
            condition.strip().casefold()
        )
        if named_phase is not None and expected != named_phase:
            raise ValueError("candidate_return_phase disagrees with the named return condition")
    elif meta.get("slow_adv_interval_units", interval) != interval:
        raise ValueError("the fixed-rate baseline must retain its initial advertising interval")
    return expected


def observed_advertising(trace: MarkerTrace, loss: float, recovery: float | None) -> dict:
    """Keep actual controller phases from link loss until recovery or the last sample."""
    first = bisect_left(trace.times, loss)
    stop = len(trace.times) if recovery is None else bisect_left(trace.times, recovery)
    phases = []
    for i in range(first, stop):
        state = trace.markers.state_of(trace.keys[i])
        if not phases or state != phases[-1]["state"]:
            phases.append({"state": state, "start_ms": trace.times[i]})
    return {"phases": phases, "end_ms": trace.last_ms if recovery is None else recovery}


def check_advertising_schedule(trial: dict, run: dict, expected: str) -> None:
    evidence = trial.get("advertising")
    if not isinstance(evidence, dict) or not evidence.get("phases"):
        raise ValueError("summarize the RQ3 capture again to record advertising transitions")
    phases = evidence["phases"]
    states = [p["state"] for p in phases]
    starts = [decimal_ms(number(p["start_ms"], "advertising start")) for p in phases]
    end = decimal_ms(number(evidence["end_ms"], "last advertising observation"))
    back = decimal_ms(number(trial["return_ms"], "return_ms"))
    if not starts[0] <= back <= end or starts != sorted(set(starts)) or starts[-1] > end:
        raise ValueError("inconsistent RQ3 advertising observation bounds")
    if states[bisect_right(starts, back) - 1] != expected:
        raise ValueError(f"formal RQ3 needs observed {expected} advertising at each return")
    if states[0] == "idle":
        states, starts = states[1:], starts[1:]  # The controller may start after link loss.
    if run["role"] == "baseline":
        if states != ["adv_fast"]:
            raise ValueError("the fixed RQ3 baseline must stay in fast advertising until recovery")
        return
    if states not in (
        ["adv_fast"],
        ["adv_fast", "adv_slow"],
        ["adv_fast", "idle"],
        ["adv_fast", "idle", "adv_slow"],
    ):
        raise ValueError("formal RQ3 needs one fast advertising phase followed by its rate switch")
    deadline = starts[0] + run["metadata"]["adv_fast_duration_ms"]
    # Both marker edges are sampled and the firmware sets its deadline in whole ms.
    tolerance = 1 + decimal_ms(number(run["capture"]["sample_period_s"], "sample period")) * 1000
    for transition in starts[1:]:
        if abs(transition - deadline) > tolerance:
            raise ValueError("observed RQ3 rate switch disagrees with frozen adv_fast_duration_ms")
    # A link can recover before the timer expires, or a timeout can end observation.
    if states[-1] != "adv_slow" and end > deadline + tolerance:
        raise ValueError("no RQ3 rate switch observed by the frozen adv_fast_duration_ms deadline")
