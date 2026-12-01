"""RQ2 connection-window checks and blocked clock-by-interval comparisons."""

import json
import math
from collections import defaultdict

from pocketpet_analysis.stats import MIN_FORMAL_PAIRS, paired_difference_ci

# Fields exported by the Swift LinkParameters codec. The requested interval is
# in 1.25 ms units; the stack reports the active interval in microseconds.
FIELDS = {
    "configuredTxDBm": (-128, 127),
    "requestedUnits": (6, 3200),
    "activeUs": (7500, 4000000),
    "latency": (0, 499),
    "timeoutUnits": (10, 3200),
    "updateCount": (0, 2**32 - 1),
}


def _check_parameters(observation: dict) -> dict:
    for field in ("before", "after"):
        packet = observation[field]
        for key, (low, high) in FIELDS.items():
            value = packet[key]
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"invalid RQ2 {field}.{key}")
    before, after = observation["before"], observation["after"]
    if any(before[key] != after[key] for key in FIELDS):
        raise ValueError("RQ2 parameters or update counter changed across the capture")
    if before["requestedUnits"] * 1250 != before["activeUs"]:
        raise ValueError("phone did not accept the requested interval")
    if observation["same_link"] is not True:
        raise ValueError("RQ2 reads must bracket the capture on one uninterrupted link")
    clock = observation["observed_lfclk"]
    if clock not in ("crystal", "RC"):
        raise ValueError("supply the observed LF clock from the running firmware")
    calibration = observation.get("calibration_period_ms")
    if clock == "RC" and (type(calibration) is not int or calibration <= 0):
        raise ValueError("record the RC calibration period from the build")
    if clock == "crystal" and calibration is not None:
        raise ValueError("RC calibration applies only to RC runs")
    return {
        "observed_lfclk": clock,
        "calibration_period_ms": calibration,
        "parameters": {key: before[key] for key in FIELDS},
    }


def check_window(observation: dict, summary: dict) -> dict:
    if [row["state"] for row in summary["states"]] != ["connected"] or any(
        summary["capture"][key]
        for key in (
            "gap_count",
            "irregular_steps",
            "marker_mixed_samples",
            "marker_undriven_samples",
        )
    ):
        raise ValueError("RQ2 needs a continuous connected capture with resolved markers")
    return _check_parameters(observation)


def clock_savings(runs: list[dict], seed: int, resamples: int) -> dict:
    """Each pair_id is one matched block of four equal-duration charge windows."""
    blocks = defaultdict(dict)
    ids = set()
    controls = []
    durations = []
    profiles = set()
    for run in runs:
        if run["rq"] != "RQ2" or run["run_id"] in ids:
            raise ValueError("supply distinct RQ2 runs")
        ids.add(run["run_id"])
        window, meta = run["rq2"], run["metadata"]
        params = window["parameters"]
        fixed = (
            "board_rev",
            "board_id",
            "supply_v",
            "phone_model",
            "os_version",
            "phase",
            "command_sequence",
            "feedback_settings",
        )
        # A report covers one set of controls, even when pair IDs are reused
        # in another experiment. Require a physical board identifier.
        if any(meta.get(k) is None or meta[k] == "" for k in fixed):
            raise ValueError("RQ2 comparison needs complete matched control metadata")
        controls.append(
            (
                *(meta[k] for k in fixed),
                run["workload"],
                params["configuredTxDBm"],
                params["latency"],
                params["timeoutUnits"],
            )
        )
        durations.append(run["total"]["duration_s"])
        if window["observed_lfclk"] == "RC":
            profiles.add(window["calibration_period_ms"])
        cell = (window["observed_lfclk"], params["activeUs"])
        block = blocks[run["pair_id"]]
        if cell in block:
            raise ValueError(f"duplicate RQ2 clock/interval in block {run['pair_id']!r}")
        block[cell] = run["total"]["charge_uc"]
    if not runs or any(row != controls[0] for row in controls[1:]) or len(profiles) != 1:
        raise ValueError("RQ2 runs must share controls and one RC calibration period")
    if not all(math.isclose(d, durations[0], rel_tol=1e-9) for d in durations):
        raise ValueError("compare charge over equal-duration RQ2 windows")
    intervals = sorted({interval for block in blocks.values() for _, interval in block})
    if len(intervals) != 2:
        raise ValueError("RQ2 comparison needs two distinct active intervals")
    short, long = intervals
    cells = {(clock, interval) for clock in ("crystal", "RC") for interval in intervals}
    if any(set(block) != cells for block in blocks.values()):
        raise ValueError("each RQ2 block needs both clocks at both intervals")
    if runs[0]["metadata"]["phase"] == "formal-frozen" and len(blocks) < MIN_FORMAL_PAIRS:
        raise ValueError(
            f"a formal RQ2 comparison needs at least {MIN_FORMAL_PAIRS} complete blocks"
        )
    ordered = [blocks[k] for k in sorted(blocks)]

    def comparison(a, b):
        return paired_difference_ci(a, b, seed=seed, resamples=resamples)

    savings = {}
    effects = {}
    for clock in ("crystal", "RC"):
        a = [block[clock, short] for block in ordered]
        b = [block[clock, long] for block in ordered]
        effects[clock] = comparison(b, a)
        savings[clock] = [x - y for x, y in zip(a, b, strict=True)]
    return {
        "intervals_us": intervals,
        "duration_s": durations[0],
        "board_rev": runs[0]["metadata"]["board_rev"],
        "phase": runs[0]["metadata"]["phase"],
        "firmware_shas": sorted({r["metadata"]["firmware_sha"] for r in runs}),
        "block_ids": sorted(blocks),
        "short_minus_long_uc": effects,
        "rc_minus_crystal_saving_uc": comparison(savings["crystal"], savings["RC"]),
    }


def phone_window(path, start_ms, end_ms, clock, calibration):
    """Select successful reads bracketing the charge window on the phone's clock."""
    if not 0 <= start_ms < end_ms:
        raise ValueError("supply an increasing charge window on the phone clock")
    rows = []
    previous = -1
    with path.open(encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            t = row["phone_ms"]
            if type(t) is not int or t < 0 or t < previous:
                raise ValueError("phone log timestamps must be nonnegative and ordered")
            if row["event"] == "sessionStarted" and rows:
                raise ValueError("select a single phone session")
            rows.append(row)
            previous = t
    # Reads are requested explicitly by the operator. Both the request and the
    # callback that completes it must lie outside the integration window.
    preceding = [
        i
        for i, r in enumerate(rows)
        if r["event"] == "parametersReceived" and r["phone_ms"] < start_ms
    ]
    following = [
        i
        for i, r in enumerate(rows)
        if r["event"] == "parametersRequested" and r["phone_ms"] > end_ms
    ]
    if not preceding or not following:
        raise ValueError("need successful parameter reads immediately before and after the window")
    first, request = preceding[-1], following[0]
    subsequent = next(
        (
            i
            for i in range(request + 1, len(rows))
            if rows[i]["event"]
            in {
                "parametersReceived",
                "parametersReadFailed",
                "invalidParameters",
                "parametersRequested",
            }
        ),
        None,
    )
    if subsequent is None or rows[subsequent]["event"] != "parametersReceived":
        raise ValueError("the closing parameter read did not succeed")
    epoch = rows[first]["link_epoch"]
    if type(epoch) is not int or epoch <= 0:
        raise ValueError("missing established link at initial parameter read")
    invalid = {
        "bluetoothState",
        "serviceInvalidated",
        "disconnected",
        "connected",
        "sessionEnded",
        "connectionFailed",
        "sessionStarted",
    }
    if any(r["link_epoch"] != epoch or r["event"] in invalid for r in rows[first : subsequent + 1]):
        raise ValueError("the reads must share one uninterrupted link")
    if any(
        r["event"] in ("parametersReceived", "parametersRequested")
        for r in rows[first + 1 : request]
    ):
        raise ValueError("parameter read overlaps the integration window")
    observation = {
        "before": rows[first]["details"]["parameters"],
        "after": rows[subsequent]["details"]["parameters"],
        "observed_lfclk": clock,
        "same_link": True,
    }
    if calibration is not None:
        observation["calibration_period_ms"] = calibration
    _check_parameters(observation)
    return observation
