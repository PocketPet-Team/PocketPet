"""RQ2 connection-window checks and blocked clock-by-interval comparisons."""

import hashlib
import json
import math
import re
from collections import defaultdict
from fractions import Fraction
from itertools import pairwise
from pathlib import Path

from pocketpet_analysis import lcd_scs, lf_network, panel_fpc
from pocketpet_analysis.capture_identity import check_new_capture, file_sha256
from pocketpet_analysis.manifest import check_reva_capture
from pocketpet_analysis.ppk2 import SAMPLE_CLOCK_VERSION
from pocketpet_analysis.stats import MIN_FORMAL_PAIRS, paired_difference_ci
from pocketpet_analysis.trace import clock_value, number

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

QUIET_MARKERS = {"button", "haptic", "transfer"}
PHONE_IMPORT_VERSION = 1
PHONE_TRAFFIC = {
    "panelStatusRequested",
    "panelStatus",
    "sensorSleepRequested",
    "sensorSleep",
    "hapticSubscriptionRequested",
    "hapticSubscription",
    "hapticStatusRequested",
    "hapticStatus",
    "findRequested",
    "findWriteAcknowledged",
    "findWriteFailed",
    "stateReceived",
    "invalidState",
    "stateReadFailed",
    "subscription",
    "subscriptionRequested",
    "parametersRequested",
    "parametersReceived",
    "parametersReadFailed",
    "invalidParameters",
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
    clock = observation.get("observed_lfclk")
    if "observedLFClock" in before or "observedLFClock" in after:
        measured = before.get("observedLFClock")
        if measured not in ("crystal", "RC") or after.get("observedLFClock") != measured:
            raise ValueError("runtime LF clock must agree across both reads")
        if clock is not None and clock != measured:
            raise ValueError("declared LF clock disagrees with the running firmware")
        clock = measured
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


def _check_capture(summary: dict, quiet: bool, *, require_disp: bool = True) -> None:
    check_reva_capture(summary, require_disp=require_disp)
    if type(quiet) is not bool:
        raise ValueError("RQ2 quiet must be a boolean")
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
    if quiet:
        reva = summary["metadata"]["board_rev"].casefold() == "compact-reva"
        if reva and "lcd_scs" in summary["event_counts"]:
            lcd_scs.check_cached_evidence(summary["capture"])
        if reva and (
            "haptic_gate" not in summary["event_counts"]
            or summary["event_counts"]["haptic_gate"] != 0
        ):
            raise ValueError(
                "quiet compact-revA RQ2 requires synchronized HAPTIC_EN low for the whole window"
            )
        if not QUIET_MARKERS.issubset(summary["event_counts"]):
            raise ValueError("quiet RQ2 windows need the button, haptic and transfer markers")
        # Standalone SCS pulses maintain the retained panel in the RQ2 idle workload.
        if any(not reva or row["events"] != ["lcd_scs"] for row in summary["events"]):
            raise ValueError("event marker active during a quiet RQ2 window")


def _capture_spans_ms(capture: dict, formal: bool) -> tuple[Fraction, Fraction, Fraction]:
    """Return the elapsed and integrated durations and the PPK2 sample period."""
    period_ms = clock_value(capture, "sample_period_s", "period_s") * 1000
    samples = capture["samples"]
    if type(samples) is not int or samples < 1 or period_ms <= 0:
        raise ValueError("RQ2 needs a positive sample count and period")
    if "first_sample_ms" in capture and "last_sample_ms" in capture:
        first = clock_value(capture, "first_sample_ms", "first_ms")
        last = clock_value(capture, "last_sample_ms", "last_ms")
        measured_span = last - first + period_ms
    elif not formal and "elapsed_s" in capture:
        measured_span = Fraction(str(number(capture["elapsed_s"], "capture elapsed time"))) * 1000
    else:
        raise ValueError("summarize the RQ2 capture again to record its first and last samples")
    return measured_span, samples * period_ms, period_ms


def _check_phone_window(
    window: dict | None, summary: dict, quiet: bool
) -> tuple[int, Fraction] | None:
    formal = summary["metadata"]["phase"] == "formal-frozen"
    if window is None:
        if formal:
            raise ValueError(
                "formal RQ2 runs need synchronized phone_window bounds and session. "
                "Import the original phone log with phone-window"
            )
        return None
    if not isinstance(window, dict):
        raise ValueError("phone_window must be an object")
    # RQ2 measures the interval the phone accepts, so a desktop central only serves pilots.
    if formal and window.get("central") == "desktop":
        raise ValueError("formal RQ2 runs need an iPhone central, not a desktop session")
    start, end = window["start_ms"], window["end_ms"]
    if type(start) is not int or type(end) is not int or not 0 <= start < end:
        raise ValueError("phone_window needs increasing integer millisecond bounds")
    if not isinstance(window["session_id"], str) or not window["session_id"].strip():
        raise ValueError("phone_window needs its original session identifier")
    if type(window["link_epoch"]) is not int or window["link_epoch"] < 1:
        raise ValueError("phone_window needs an established link epoch")
    capture = summary["capture"]
    measured_span, integrated_span, period_ms = _capture_spans_ms(capture, formal)
    # Endpoint quantization contributes one phone millisecond and one PPK2 sample.
    tolerance_ms = 1 + period_ms
    if tolerance_ms >= min(end - start, measured_span, integrated_span):
        raise ValueError("phone_window is too short to verify at this sampling resolution")
    spans = (end - start, measured_span, integrated_span)
    if max(spans) - min(spans) > tolerance_ms:
        raise ValueError(
            "phone_window duration disagrees with the measured or integrated PPK2 window. "
            "If the period was inferred by an older analyzer, summarize the original capture again"
        )
    if formal or "capture_sha256" in window:
        digest = window.get("capture_sha256")
        if not isinstance(digest, str) or digest.lower() != capture.get("sha256"):
            raise ValueError(
                "phone_window must be bound to this PPK2 CSV with --capture. "
                "Import the original phone log with phone-window"
            )
    if formal or "phone_at_capture_start_ms" in window:
        anchor = window.get("phone_at_capture_start_ms")
        if type(anchor) is not int or anchor < 0:
            raise ValueError("supply the synchronized --phone-at-capture-start-ms")
        capture_end = anchor + measured_span
        if max(abs(start - anchor), abs(end - capture_end)) > tolerance_ms:
            raise ValueError("phone_window bounds disagree with the synchronized PPK2 start")
        if formal:
            evidence = window.get("import_evidence")
            if not (
                isinstance(evidence, dict)
                and type(evidence.get("version")) is int
                and evidence["version"] == PHONE_IMPORT_VERSION
                and evidence.get("quiet_checked") is quiet
                and evidence.get("session_complete") is True
                and isinstance(evidence.get("log_sha256"), str)
                and re.fullmatch(r"[0-9a-f]{64}", evidence["log_sha256"])
                and "clear_after_ms" in window
                and "clear_before_ms" in window
            ):
                raise ValueError(
                    "import phone-window again from the original phone log after sessionEnded "
                    "to verify session preflight and traffic for this RQ2 window"
                )
        if "clear_after_ms" in window or "clear_before_ms" in window:
            before, after = window.get("clear_after_ms"), window.get("clear_before_ms")
            if not (
                type(before) is int and type(after) is int and 0 <= before < start < end < after
            ):
                raise ValueError("invalid phone traffic bounds from phone-window")
            if anchor <= before or capture_end > after:
                raise ValueError("phone traffic overlaps the actual PPK2 capture")
        clock = capture.get("sample_clock", {})
        if formal and (
            clock.get("version") != SAMPLE_CLOCK_VERSION
            or clock.get("method") not in ("declared", "decimal-median")
        ):
            raise ValueError("summarize the formal RQ2 capture again to verify its sampling period")
        return anchor, capture_end
    return None


def check_window(observation: dict, summary: dict, directory: Path) -> dict:
    quiet = observation.get("quiet", True)
    _check_capture(summary, quiet, require_disp=False)
    window = observation.get("phone_window")
    _check_phone_window(window, summary, quiet)
    result = _check_parameters(observation) | {"quiet": quiet, "phone_window": window}
    if lf_network.formal_reva(summary["metadata"]):
        rc = result["observed_lfclk"] == "RC"
        if rc or "lf_build_config" in observation:
            name = observation.get("lf_build_config")
            if not isinstance(name, str) or not name.strip():
                raise ValueError("formal RQ2 needs lf_build_config from the flashed firmware build")
            result["lf_rc_build" if rc else "lf_crystal_build"] = lf_network.read_build_config(
                directory / name, summary["metadata"]["firmware_sha"], result["observed_lfclk"]
            )
        if "lf_qualification_file" in observation:
            name = observation["lf_qualification_file"]
            if not isinstance(name, str) or not name.strip():
                raise ValueError("lf_qualification_file needs the LFRC qualification record path")
            result["lf_qualification"] = lf_network.read_qualification(directory / name)
        result["lf_assembly"] = lf_network.assembly(summary["metadata"], result)
    return result


def check_comparison_windows(runs: list[dict]) -> None:
    """Validate stored summaries and count each observed phone interval at most once."""
    session_windows = defaultdict(list)
    captures = {}
    for run in runs:
        window = run.get("rq2")
        if not isinstance(window, dict):
            raise ValueError(f"summarize {run['run_id']!r} with its RQ2 window observations")
        quiet = window.get("quiet", True)
        _check_capture(run, quiet)
        phone = window.get("phone_window")
        aligned = _check_phone_window(phone, run, quiet)
        if run["metadata"]["phase"] == "formal-frozen":
            if lf_network.formal_reva(run["metadata"]):
                if window.get("lf_assembly") != lf_network.assembly(run["metadata"], window):
                    raise ValueError(
                        "summarize the original RQ2 capture to verify its lf_network and "
                        "lf_build_config packet evidence"
                    )
                panel_fpc.check_cached(run)
            check_new_capture(run, captures, require_source=False)
        if phone is not None:
            session = phone["session_id"].strip().casefold()
            session_windows[session, "selected"].append((phone["start_ms"], phone["end_ms"]))
            if aligned is not None:
                session_windows[session, "measured"].append(aligned)
    for intervals in session_windows.values():
        intervals.sort()
        if any(a[1] > b[0] for a, b in pairwise(intervals)):
            raise ValueError("overlapping or reused phone_window in one phone session")


def check_matched_controls(runs: list[dict]) -> str:
    """Check the fixed controls for one comparison and return its representative condition."""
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
    reference = None
    rc_periods = set()
    assemblies = {}
    rc_builds = set()
    drift_limits = set()
    for run in runs:
        window, meta = run["rq2"], run["metadata"]
        params = window["parameters"]
        if lf_network.formal_reva(meta):
            assembly = lf_network.check(meta, window)
            clock = window["observed_lfclk"]
            if assemblies.setdefault(clock, assembly) != assembly:
                raise ValueError(f"formal RQ2 must keep the same lf_network within {clock} runs")
            if clock == "RC" and "lf_qualification" in window:
                drift_limits.add(window["lf_qualification"]["record"]["limit_ppm"])
            if clock == "RC":
                rc_builds.add(lf_network.rc_settings(window, meta))
        if any(meta.get(k) is None or meta[k] == "" for k in fixed):
            raise ValueError("RQ2 comparison needs complete matched control metadata")
        if meta["phase"] == "formal-frozen":
            for field in ("board_id", "board_rev", "phone_model", "os_version"):
                if not isinstance(meta[field], str) or meta[field].strip().lower() in ("", "none"):
                    raise ValueError(f"formal RQ2 needs the recorded {field}")
        controls = {k: meta[k] for k in fixed}
        controls.update(workload=run["workload"], quiet=window.get("quiet", True))
        controls.update({k: params[k] for k in ("configuredTxDBm", "latency", "timeoutUnits")})
        if reference is None:
            reference = controls
        for field, value in controls.items():
            if value != reference[field]:
                raise ValueError(f"RQ2 runs must share controls including {field}")
        if window["observed_lfclk"] == "RC":
            rc_periods.add(window["calibration_period_ms"])
        if not math.isclose(
            run["total"]["duration_s"], runs[0]["total"]["duration_s"], rel_tol=1e-9
        ):
            raise ValueError("compare charge over equal-duration RQ2 windows")
    if len(rc_periods) > 1:
        raise ValueError("RQ2 runs must share one RC calibration period")
    if len(drift_limits) > 1:
        raise ValueError("RQ2 runs must share one frozen LFRC qualification limit")
    if len(rc_builds) > 1:
        raise ValueError("RQ2 runs must share the LFRC calibration period, maximum skip and SCA")
    conditions = {_clock_condition(run) for run in runs}
    if len(conditions) != 1:
        raise ValueError("RQ2 comparisons need one representative condition across all runs")
    _, condition = conditions.pop()
    return condition


def _clock_condition(run: dict) -> tuple[str, str]:
    """Return the label convention and representative condition for one RQ2 run."""
    name = run.get("condition", run["workload"])
    convention = "named" if "condition" in run else "workload"
    if convention == "named" and isinstance(name, str):
        prefix, separator, suffix = name.strip().rpartition("-")
        clock = {"rc": "RC", "crystal": "crystal"}.get(suffix.casefold())
        if clock is not None:
            if clock != run["rq2"]["observed_lfclk"]:
                raise ValueError("RQ2 condition clock qualifier disagrees with the observed clock")
            # Older two-role reports label each clock separately, e.g. desk-RC.
            convention = "clock-qualified" if separator else "clock-only"
            name = prefix if separator else run["workload"]
    if not isinstance(name, str) or not name.strip():
        raise ValueError("RQ2 comparisons need a named representative condition")
    return convention, name.strip()


def clock_savings(runs: list[dict], seed: int, resamples: int, *, lcd_scs_sources=()) -> dict:
    """Each pair_id is one matched block of four equal-duration charge windows."""
    if (
        not runs
        or any(run.get("rq") != "RQ2" for run in runs)
        or len({r["run_id"] for r in runs}) != len(runs)
    ):
        raise ValueError("supply distinct RQ2 runs")
    check_comparison_windows(runs)
    condition = check_matched_controls(runs)
    lcd_scs.check_feedback_runs(runs, lcd_scs.read_originals(lcd_scs_sources, runs))
    blocks = defaultdict(dict)
    for run in runs:
        window = run["rq2"]
        params = window["parameters"]
        cell = (window["observed_lfclk"], params["activeUs"])
        block = blocks[run["pair_id"]]
        if cell in block:
            raise ValueError(f"duplicate RQ2 clock/interval in block {run['pair_id']!r}")
        block[cell] = run["total"]["charge_uc"]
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
        "condition": condition,
        "duration_s": runs[0]["total"]["duration_s"],
        "all_phone_window_durations_checked": all(
            r["rq2"].get("phone_window") is not None for r in runs
        ),
        "board_rev": runs[0]["metadata"]["board_rev"],
        "phase": runs[0]["metadata"]["phase"],
        "firmware_shas": sorted({r["metadata"]["firmware_sha"] for r in runs}),
        "block_ids": sorted(blocks),
        "short_minus_long_uc": effects,
        **lf_network.report(runs),
        "rc_minus_crystal_saving_uc": comparison(savings["crystal"], savings["RC"]),
    }


def phone_window(
    path,
    start_ms,
    end_ms,
    clock,
    calibration,
    *,
    quiet=True,
    capture=None,
    phone_at_capture_start_ms=None,
):
    """Select successful reads bracketing the charge window on the phone's clock."""
    if not 0 <= start_ms < end_ms:
        raise ValueError("supply an increasing charge window on the phone clock")
    if phone_at_capture_start_ms is not None and (
        capture is None
        or type(phone_at_capture_start_ms) is not int
        or phone_at_capture_start_ms < 0
    ):
        raise ValueError("--phone-at-capture-start-ms needs --capture and a nonnegative timestamp")
    rows = []
    previous = -1
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for line in f:
            digest.update(line)
            row = json.loads(line)
            t = row["phone_ms"]
            if type(t) is not int or t < 0 or t < previous:
                raise ValueError("phone log timestamps must be nonnegative and ordered")
            if rows and (row["event"] == "sessionStarted" or rows[-1]["event"] == "sessionEnded"):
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
    # BenchCentral clears its power-run issue only when a new session begins.
    for row in rows:
        event = row["event"]
        details = row.get("details", {})
        if event == "sensorSleepUnverified" or (
            event == "sensorSleep" and details.get("verified") is not True
        ):
            raise ValueError("BMA400 sleep was not verified for this power run")
        if event == "panelUnavailable" or (
            event == "panelStatus" and details.get("available") is not True
        ):
            raise ValueError("panel unavailable during the power session")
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
    if quiet:
        # A Find can span the entire window without either endpoint inside it.
        pending = set()
        for row in rows:
            if row["phone_ms"] > end_ms:
                break
            event = row["event"]
            if row["phone_ms"] >= start_ms and (pending or event in PHONE_TRAFFIC):
                raise ValueError("phone traffic overlaps the quiet RQ2 window")
            if event == "findRequested":
                pending.add("find")
            elif event in ("findWriteAcknowledged", "findWriteFailed"):
                pending.discard("find")
            elif event == "subscriptionRequested":
                pending.add("subscription")
            elif event == "subscription":
                pending.discard("subscription")
            elif event == "hapticSubscriptionRequested":
                pending.add("hapticSubscription")
            elif event == "hapticSubscription":
                pending.discard("hapticSubscription")
            elif event == "hapticStatusRequested":
                pending.add("hapticStatus")
            elif event == "hapticStatus":
                pending.discard("hapticStatus")
            elif event == "sensorSleepRequested":
                pending.add("sensorSleep")
            elif event == "sensorSleep":
                pending.discard("sensorSleep")
            elif event == "panelStatusRequested":
                pending.add("panelStatus")
            elif event == "panelStatus":
                pending.discard("panelStatus")
            elif event in ("disconnected", "bluetoothState", "serviceInvalidated"):
                pending.clear()
        if pending:
            raise ValueError("a GATT operation is still pending during the quiet RQ2 window")
    recorded_session = (
        rows[0].get("details", {}).get("session_id")
        if rows[0]["event"] == "sessionStarted"
        else None
    )
    complete_session = rows[0]["event"] == "sessionStarted" and rows[-1]["event"] == "sessionEnded"
    if recorded_session:
        session_id = recorded_session
    elif complete_session:
        # A legacy log has no UUID. Formatting and line endings can change across copies.
        canonical = hashlib.sha256()
        for row in rows:
            canonical.update(
                json.dumps(row, sort_keys=True, separators=(",", ":")).encode() + b"\n"
            )
        session_id = "legacy-" + canonical.hexdigest()
    elif phone_at_capture_start_ms is not None:
        raise ValueError("binding a legacy phone session requires its complete original log")
    else:
        session_id = digest.hexdigest()
    observation = {
        "before": rows[first]["details"]["parameters"],
        "after": rows[subsequent]["details"]["parameters"],
        "observed_lfclk": clock,
        "same_link": True,
        "phone_window": {
            "start_ms": start_ms,
            "end_ms": end_ms,
            "link_epoch": epoch,
            "session_id": session_id,
        },
    }
    if calibration is not None:
        observation["calibration_period_ms"] = calibration
    # The desktop BLE client marks its sessions; the iPhone app writes no central.
    if rows[0]["event"] == "sessionStarted" and rows[0].get("details", {}).get("central") == (
        "desktop"
    ):
        observation["phone_window"]["central"] = "desktop"
    if capture is not None:
        observation["phone_window"]["capture_sha256"] = file_sha256(capture)
    if phone_at_capture_start_ms is not None:
        before, after = rows[first]["phone_ms"], rows[request]["phone_ms"]
        if quiet:
            for row in rows[first + 1 : request]:
                if row["event"] in PHONE_TRAFFIC:
                    stamp = row["phone_ms"]
                    if stamp < start_ms:
                        before = max(before, stamp)
                    elif stamp > end_ms:
                        after = min(after, stamp)
        observation["phone_window"].update(
            phone_at_capture_start_ms=phone_at_capture_start_ms,
            clear_after_ms=before,
            clear_before_ms=after,
            import_evidence={
                "version": PHONE_IMPORT_VERSION,
                "log_sha256": digest.hexdigest(),
                "quiet_checked": quiet,
                "session_complete": complete_session,
            },
        )
    observation["observed_lfclk"] = _check_parameters(observation)["observed_lfclk"]
    if not quiet:
        observation["quiet"] = False
    return observation
