"""Pair run summaries into baseline-candidate comparisons and check that pairs match."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pocketpet_analysis.manifest import PAIRING_FIELDS
from pocketpet_analysis.stats import DEFAULT_RESAMPLES, paired_difference_ci
from pocketpet_analysis.trace import decimal_ms, number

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


def compare_runs(
    summaries: list[dict[str, Any]],
    *,
    metric: str = "total.charge_uc",
    seed: int,
    resamples: int = DEFAULT_RESAMPLES,
) -> list[dict[str, Any]]:
    """Return one comparison per (rq, condition), built from complete matched pairs."""
    return [
        _compare_condition(rq, condition, pairs, metric, seed, resamples)
        for (rq, condition), pairs in matched_pairs(summaries).items()
    ]


Pair = tuple[str, dict[str, Any], dict[str, Any]]


def matched_pairs(summaries: list[dict[str, Any]]) -> dict[tuple[str, str], list[Pair]]:
    """Group summaries by (rq, condition) into (pair_id, baseline, candidate) tuples.

    Raises ValueError for a run without pairing fields, a pair that lacks a role or has
    one twice, and a pair whose two runs are not matched.
    """
    conditions: dict[tuple[str, str], dict[str, dict[str, dict[str, Any]]]] = {}
    run_ids = set()
    for summary in summaries:
        missing = [name for name in PAIRING_FIELDS if name not in summary]
        if missing:
            raise ValueError(f"run {summary['run_id']!r} is missing pairing fields {missing}")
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
        roles[summary["role"]] = summary

    matched: dict[tuple[str, str], list[Pair]] = {}
    for key, pairs in sorted(conditions.items()):
        matched[key] = []
        for pair_id, roles in sorted(pairs.items()):
            if set(roles) != {"baseline", "candidate"}:
                raise ValueError(f"pair {pair_id!r} in {key[1]!r} needs a baseline and a candidate")
            _require_matched(pair_id, roles["baseline"], roles["candidate"])
            matched[key].append((pair_id, roles["baseline"], roles["candidate"]))
    return matched


def _compare_condition(
    rq: str,
    condition: str,
    pairs: list[Pair],
    metric: str,
    seed: int,
    resamples: int,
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
    tolerances = {r["rq3"].get("apart_tolerance_ms", 0) for r in runs if "rq3" in r}
    if len(tolerances) > 1:
        raise ValueError(f"{condition!r} mixes several frozen separation tolerances")
    for section, field in (("rq3", "timeout_ms"), ("rq4", "freshness_limit_ms")):
        limits = {r[section][field] for r in runs if field in r.get(section, {})}
        if len(limits) > 1:
            raise ValueError(f"{condition!r} mixes several frozen {field} values")
    result = paired_difference_ci(
        [_metric(run, metric) for run in baselines],
        [_metric(run, metric) for run in candidates],
        seed=seed,
        resamples=resamples,
    )
    all_formal = all(run["metadata"]["phase"] == "formal-frozen" for run in runs)
    return {
        "rq": rq,
        "condition": condition,
        "metric": metric,
        "baseline_variant": single_value(baselines, "variant", condition),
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


def _require_matched(pair_id: str, baseline: dict[str, Any], candidate: dict[str, Any]) -> None:
    mismatched = [
        name
        for name in MATCHED_METADATA
        if baseline["metadata"].get(name) != candidate["metadata"].get(name)
    ]
    if baseline["workload"] != candidate["workload"]:
        mismatched.append("workload")
    if "rq3" in baseline or "rq3" in candidate:
        for field in ("initial_adv_interval_units", "tx_power_dbm", "lfclk", "phone_locked"):
            if baseline["metadata"].get(field) != candidate["metadata"].get(field):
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
    value: Any = summary
    for part in dotted_path.split("."):
        value = value[part]
    if not isinstance(value, (float, int)):
        raise ValueError(f"{dotted_path} is unavailable for run {summary['run_id']!r}")
    return float(value)
