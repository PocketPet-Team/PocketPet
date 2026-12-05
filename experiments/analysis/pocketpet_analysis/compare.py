"""Pair run summaries into baseline-candidate comparisons and check that pairs match."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

from pocketpet_analysis import lcd_scs, lf_network, rq2, rq3
from pocketpet_analysis.capture_identity import (
    RQ4_CHARGE_WINDOW_REQUIRED,
    SOURCE_CHECK_VERSION,
    check_new_capture,
    rq4_charge_duration_ms,
)
from pocketpet_analysis.manifest import (
    PAIRING_FIELDS,
    check_reva_capture,
    check_rq4_quality,
    parse_metadata,
)
from pocketpet_analysis.ppk2 import SAMPLE_CLOCK_VERSION
from pocketpet_analysis.stats import DEFAULT_RESAMPLES, MIN_FORMAL_PAIRS, paired_difference_ci
from pocketpet_analysis.trace import clock_value, decimal_ms, number
from pocketpet_analysis.trials import FRESHNESS_EVIDENCE_VERSION, HAPTIC_GATE_EVIDENCE_VERSION

# A pair must share these, because a difference in any of them is a competing explanation
# for a charge difference. ``board_id`` is checked too when a manifest records it.
MATCHED_METADATA = (
    "board_rev",
    "board_id",
    "supply_v",
    "phone_model",
    "os_version",
    "feedback_settings",
    "command_sequence",
)
DURATION_TOLERANCE = 0.01
RQ4_TRANSFER_CHARGE = {"rq4.mean_isolated_incremental_uc", "rq4.window_incremental_charge_uc"}


def compare_runs(
    summaries: list[dict[str, Any]],
    *,
    metric: str = "total.charge_uc",
    seed: int,
    resamples: int = DEFAULT_RESAMPLES,
    lcd_scs_sources: Sequence[Path] = (),
) -> list[dict[str, Any]]:
    """Return one comparison per (rq, condition), built from complete matched pairs."""
    conditions = matched_pairs(summaries, metric=metric)
    originals = lcd_scs.read_originals(lcd_scs_sources, summaries)
    rq2.check_comparison_windows(
        [
            r
            for r in summaries
            if _uses_question(r["rq"], metric, "RQ2")
            and (
                "rq2" in r
                or r["metadata"]["phase"] == "formal-frozen"
                or r["metadata"]["board_rev"].casefold() == "compact-reva"
            )
        ]
    )
    return [
        _compare_condition(rq, condition, pairs, metric, seed, resamples, originals)
        for (rq, condition), pairs in conditions.items()
    ]


Pair = tuple[str, dict[str, Any], dict[str, Any]]


def matched_pairs(
    summaries: list[dict[str, Any]], *, metric: str = ""
) -> dict[tuple[str, str], list[Pair]]:
    """Group summaries by (rq, condition) into (pair_id, baseline, candidate) tuples.

    Raises ValueError for a run without pairing fields, a pair that lacks a role or has
    one twice, and a pair whose two runs are not matched.
    """
    conditions: dict[tuple[str, str], dict[str, dict[str, dict[str, Any]]]] = {}
    run_ids = set()
    captures = {}
    for summary in summaries:
        missing = [name for name in PAIRING_FIELDS if name not in summary]
        if missing:
            raise ValueError(f"run {summary['run_id']!r} is missing pairing fields {missing}")
        formal = summary["metadata"]["phase"] == "formal-frozen"
        condition = summary["condition"]
        if formal and (not isinstance(condition, str) or not condition.strip()):
            raise ValueError("a formal matched comparison needs a named condition")
        pairs = conditions.setdefault((summary["rq"], summary["condition"]), {})
        roles = pairs.setdefault(summary["pair_id"], {})
        if summary["role"] in roles:
            raise ValueError(
                f"pair {summary['pair_id']!r} in {summary['condition']!r} has two "
                f"{summary['role']} runs"
            )
        run_id = summary["run_id"]
        if run_id in run_ids:
            raise ValueError(f"duplicate run {run_id!r} in paired comparisons")
        run_ids.add(run_id)
        formal_rq3 = formal and _uses_question(summary["rq"], metric, "RQ3")
        if _uses_question(summary["rq"], metric, "RQ4"):
            check_reva_capture(summary)
            if formal or metric in RQ4_TRANSFER_CHARGE:
                check_rq4_quality(summary["capture"])
        if formal_rq3:
            _require_rq3_controls(summary)
        if formal_rq3 or _uses_question(summary["rq"], metric, "RQ4"):
            check_new_capture(summary, captures, require_source=formal, allow_legacy_csv=not formal)
        if formal_rq3 and (
            summary["capture"].get("source_check_version") != SOURCE_CHECK_VERSION
            or summary["capture"].get("source_check")
            not in ("original-csv", "verified-csv-window", "native-file-hash")
        ):
            raise ValueError("summarize the formal RQ3 capture again to check its marker source")
        roles[summary["role"]] = summary

    matched: dict[tuple[str, str], list[Pair]] = {}
    for key, pairs in sorted(conditions.items()):
        matched[key] = []
        for pair_id, roles in sorted(pairs.items()):
            if set(roles) != {"baseline", "candidate"}:
                raise ValueError(f"pair {pair_id!r} in {key[1]!r} needs a baseline and a candidate")
            _require_matched(
                pair_id,
                roles["baseline"],
                roles["candidate"],
                _uses_question(key[0], metric, "RQ3"),
            )
            matched[key].append((pair_id, roles["baseline"], roles["candidate"]))
    return matched


def _compare_condition(
    rq: str,
    condition: str,
    pairs: list[Pair],
    metric: str,
    seed: int,
    resamples: int,
    originals: dict[str, lcd_scs.JointEdges],
) -> dict[str, Any]:
    baselines, candidates, warnings = [], [], []
    for pair_id, baseline, candidate in pairs:
        durations = [run["total"]["duration_s"] for run in (baseline, candidate)]
        if abs(durations[0] - durations[1]) > DURATION_TOLERANCE * max(durations):
            warnings.append(
                f"pair {pair_id!r} durations differ: {durations[0]:.3f} s and {durations[1]:.3f} s"
            )
        baselines.append(baseline)
        candidates.append(candidate)

    runs = baselines + candidates
    if metric in RQ4_TRANSFER_CHARGE:
        _check_rq4_backgrounds(runs)
        if runs[0]["metadata"]["phase"] != "formal-frozen":
            warnings.extend(lcd_scs.check_independent_windows(runs, originals))
    all_formal = all(run["metadata"]["phase"] == "formal-frozen" for run in runs)
    if all_formal and len(pairs) < MIN_FORMAL_PAIRS:
        for question in ("RQ2", "RQ3", "RQ4"):
            if _uses_question(rq, metric, question):
                raise ValueError(
                    f"formal {question} needs at least {MIN_FORMAL_PAIRS} matched pairs"
                )
    if (
        all_formal
        and _uses_question(rq, metric, "RQ4")
        and metric in ("total.charge_uc", "total.charge_mah")
    ):
        durations_ms = {
            rq4_charge_duration_ms(run["capture"], run["metadata"].get("rq4_charge_window_ms"))
            for run in runs
        }
        if None in durations_ms:
            raise ValueError(RQ4_CHARGE_WINDOW_REQUIRED)
        if len(durations_ms) != 1:
            raise ValueError(
                "formal RQ4 total charge needs equal fixed window durations across pairs"
            )
    if _uses_question(rq, metric, "RQ2") and any("rq2" in run for run in runs):
        if not all("rq2" in run for run in runs):
            raise ValueError("each RQ2 comparison run needs its observed controls")
        rq2.check_matched_controls(runs)
        for role_runs in (baselines, candidates):
            cells = {
                (r["rq2"]["observed_lfclk"], r["rq2"]["parameters"]["activeUs"]) for r in role_runs
            }
            if len(cells) != 1:
                raise ValueError(
                    "an RQ2 comparison role must use one clock and interval per condition"
                )
    if all_formal and _uses_question(rq, metric, "RQ3"):
        for field in rq3.RQ3_CONTROLS:
            if len({rq3.control_value(run["metadata"], field) for run in runs}) != 1:
                raise ValueError(f"{condition!r} mixes several frozen {field} values")
        for field in rq3.RQ3_SWITCH_CONTROLS:
            if len({run["metadata"][field] for run in candidates}) != 1:
                raise ValueError(f"{condition!r} mixes several frozen {field} values")
    tolerances = {r["rq3"].get("apart_tolerance_ms", 0) for r in runs if "rq3" in r}
    if len(tolerances) > 1:
        raise ValueError(f"{condition!r} mixes several frozen separation tolerances")
    for section, field in (("rq3", "timeout_ms"), ("rq4", "freshness_limit_ms")):
        limits = {r[section][field] for r in runs if field in r.get(section, {})}
        if len(limits) > 1:
            raise ValueError(f"{condition!r} mixes several frozen {field} values")
    if any(_uses_question(rq, metric, question) for question in ("RQ2", "RQ4")):
        lcd_scs.check_feedback_runs(runs, originals)
    result = paired_difference_ci(
        [_metric(run, metric) for run in baselines],
        [_metric(run, metric) for run in candidates],
        seed=seed,
        resamples=resamples,
    )
    return {
        "rq": rq,
        "condition": condition,
        "metric": metric,
        "baseline_variant": single_value(baselines, "variant", condition),
        **(lf_network.report(runs) if _uses_question(rq, metric, "RQ2") else {}),
        "candidate_variant": single_value(candidates, "variant", condition),
        "phase": "formal-frozen" if all_formal else "pilot",
        "board_revs": sorted({run["metadata"]["board_rev"] for run in runs}),
        "baseline_firmware_shas": sorted({run["metadata"]["firmware_sha"] for run in baselines}),
        "candidate_firmware_shas": sorted({run["metadata"]["firmware_sha"] for run in candidates}),
        **result,
        "warnings": warnings,
    }


def _apart_ms(trial: dict) -> Decimal:
    # Summaries retain both original decimal timestamps, including older
    # summaries whose stored duration contains binary subtraction roundoff.
    if "depart_ms" not in trial and "return_ms" not in trial:
        return decimal_ms(number(trial["apart_ms"], "apart_ms"))
    start = decimal_ms(number(trial["depart_ms"], "depart_ms"))
    end = decimal_ms(number(trial["return_ms"], "return_ms"))
    return end - start


def _uses_question(rq: str, metric: str, question: str) -> bool:
    return str(rq).strip().upper() == question or metric.startswith(question.lower() + ".")


def _check_rq4_backgrounds(runs: list[dict]) -> None:
    first = runs[0]
    reference_period = clock_value(first["capture"], "sample_period_s", "period_s")
    for run in runs:
        capture = run["capture"]
        board_id = run["metadata"].get("board_id")
        if run["metadata"]["phase"] == "formal-frozen" and (
            not isinstance(board_id, str) or not board_id.strip()
        ):
            raise ValueError("formal RQ4 transfer charge needs the physical board_id")
        for field in (*MATCHED_METADATA, "phase"):
            if run["metadata"].get(field) != first["metadata"].get(field):
                raise ValueError(f"RQ4 charge comparisons require the same {field} across pairs")
        if run["workload"] != first["workload"]:
            raise ValueError("RQ4 charge comparisons require the same workload across pairs")
        if not capture.get("marker_map") or capture["marker_map"] != first["capture"]["marker_map"]:
            raise ValueError("RQ4 charge comparisons need the same recorded marker map")
        if run["event_counts"].keys() != first["event_counts"].keys():
            raise ValueError(
                "RQ4 charge comparisons require the same HAPTIC_EN and LCD_SCS background evidence"
            )
        clock = capture.get("sample_clock")
        if not isinstance(clock, dict) or clock.get("version") != SAMPLE_CLOCK_VERSION:
            raise ValueError("summarize the RQ4 capture again to verify the sampling period")
        period = clock_value(capture, "sample_period_s", "period_s")
        if period <= 0 or period != reference_period:
            raise ValueError("RQ4 charge comparisons need the same sampling period across pairs")


def _require_rq3_controls(run: dict) -> None:
    expected = rq3.expected_return_phase(
        parse_metadata(run["metadata"]), run["role"], run["condition"], run["run_id"]
    )
    observation = run.get("rq3", {})
    if number(observation.get("timeout_ms"), "RQ3 timeout_ms") <= 0:
        raise ValueError("formal RQ3 needs a positive frozen timeout_ms")
    trials = observation.get("trials")
    if not isinstance(trials, list) or not trials:
        raise ValueError("formal RQ3 needs separation trials")
    for trial in trials:
        state = trial.get("state_at_return")
        if state == "connected" and trial.get("recovery_ms") == 0:
            state = trial.get("advertising_at_return")
        if state != expected:
            raise ValueError(f"formal RQ3 needs observed {expected} advertising at each return")
        rq3.check_advertising_schedule(trial, run, expected)


def _require_matched(
    pair_id: str, baseline: dict[str, Any], candidate: dict[str, Any], rq3_condition: bool
) -> None:
    mismatched = [
        name
        for name in MATCHED_METADATA
        if baseline["metadata"].get(name) != candidate["metadata"].get(name)
    ]
    if baseline["workload"] != candidate["workload"]:
        mismatched.append("workload")
    if rq3_condition or "rq3" in baseline or "rq3" in candidate:
        for field in rq3.RQ3_CONTROLS:
            if rq3.control_value(baseline["metadata"], field) != rq3.control_value(
                candidate["metadata"], field
            ):
                mismatched.append(field)
    for section, field in (("rq3", "timeout_ms"), ("rq4", "freshness_limit_ms")):
        if baseline.get(section, {}).get(field) != candidate.get(section, {}).get(field):
            mismatched.append(field)
    base_rq3, cand_rq3 = baseline.get("rq3", {}), candidate.get("rq3", {})
    base_trials, cand_trials = base_rq3.get("trials", []), cand_rq3.get("trials", [])
    tolerance = number(base_rq3.get("apart_tolerance_ms", 0), "apart_tolerance_ms")
    if tolerance < 0 or tolerance != number(
        cand_rq3.get("apart_tolerance_ms", 0), "apart_tolerance_ms"
    ):
        mismatched.append("apart_tolerance_ms")
    elif len(base_trials) != len(cand_trials):
        mismatched.append("number of separations")
    elif any(
        abs(_apart_ms(a) - _apart_ms(b)) > decimal_ms(tolerance)
        for a, b in zip(base_trials, cand_trials, strict=True)
    ):
        mismatched.append("separation durations (apart_ms)")
    if baseline.get("rq4", {}).get("updates") != candidate.get("rq4", {}).get("updates"):
        mismatched.append("number of due updates")
    if mismatched:
        raise ValueError(f"pair {pair_id!r} is not matched on {mismatched}")


def single_value(runs: list[dict[str, Any]], name: str, context: str) -> str:
    """The one value of ``name`` that all ``runs`` share."""
    values = {run[name] for run in runs}
    if len(values) != 1:
        raise ValueError(f"{context!r} mixes several {name} values in one role: {sorted(values)}")
    return values.pop()


def _metric(summary: dict[str, Any], dotted_path: str) -> float:
    if dotted_path in RQ4_TRANSFER_CHARGE and (
        summary["metadata"]["board_rev"].casefold() == "compact-reva"
    ):
        rq4 = summary["rq4"]
        for probe, flag in (
            ("haptic_gate", "haptic_gate_observed"),
            ("lcd_scs", "lcd_scs_observed"),
        ):
            if rq4.get(flag) is not (probe in summary["event_counts"]):
                raise ValueError(
                    "summarize the original capture again to verify its background probes"
                )
        if rq4.get("haptic_gate_observed") is True:
            if rq4.get("haptic_gate_evidence_version") != HAPTIC_GATE_EVIDENCE_VERSION:
                raise ValueError(
                    "summarize the original capture again to verify HAPTIC_EN evidence"
                )
        if (
            rq4["lcd_scs_observed"]
            and summary["capture"].get("lcd_scs_evidence", {}).get("version")
            != lcd_scs.EVIDENCE_VERSION
        ):
            raise ValueError(
                "summarize the original FPC and PPK2 captures for SCS-dependent charge"
            )
        if dotted_path == "rq4.mean_isolated_incremental_uc" and not (
            rq4["haptic_gate_observed"] and rq4["lcd_scs_observed"]
        ):
            raise ValueError(
                "isolated revA transfer charge needs synchronized HAPTIC_EN and LCD_SCS evidence"
            )
    if dotted_path in {
        "rq4.freshness_failures",
        "rq4.max_delivered_age_ms",
        "rq4.meets_freshness",
        "rq4.undelivered",
        "rq4.max_observed_hold_ms",
        "rq4.updates_with_transfer_index",
        "rq4.verified_receipts",
    }:
        rq4 = summary["rq4"]
        if rq4.get("freshness_evidence_version") != FRESHNESS_EVIDENCE_VERSION or (
            rq4.get("verified_receipts") != rq4["updates"] - rq4["undelivered"]
        ):
            raise ValueError("summarize the RQ4 capture again to verify receipt evidence")
    value: Any = summary
    for part in dotted_path.split("."):
        value = value[part]
    if not isinstance(value, (float, int)):
        raise ValueError(f"{dotted_path} is unavailable for run {summary['run_id']!r}")
    return float(value)
