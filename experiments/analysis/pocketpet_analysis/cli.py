"""Command-line entry point: ``pocketpet-analysis <command>``."""

from __future__ import annotations

import argparse
import csv
import glob
import json
import sys
from collections.abc import Sequence
from contextlib import closing
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np

from pocketpet_analysis import __version__, fpc_source, lcd_scs, panel_fpc, trials
from pocketpet_analysis import schedule as schedules
from pocketpet_analysis.attribution import attribute_charge
from pocketpet_analysis.breakeven import break_even
from pocketpet_analysis.capture_identity import (
    RQ4_CHARGE_WINDOW_REQUIRED,
    SOURCE_CHECK_VERSION,
    file_sha256,
    recording_version,
    rq4_charge_duration_ms,
    source_evidence,
)
from pocketpet_analysis.compare import compare_runs
from pocketpet_analysis.manifest import (
    RunManifest,
    check_rq4_quality,
    is_power_bench,
    load_manifest,
)
from pocketpet_analysis.motion import check_replay, score_motion
from pocketpet_analysis.output import write_new_files
from pocketpet_analysis.power import check_load, discharge, mixed_day, positive
from pocketpet_analysis.ppk2 import DEFAULT_CHUNK_ROWS, read_capture
from pocketpet_analysis.rq2 import check_window, clock_savings, phone_window
from pocketpet_analysis.runplan import load_definition, write_run_files
from pocketpet_analysis.stats import DEFAULT_RESAMPLES, success_rate_ci
from pocketpet_analysis.synthetic import write_synthetic_pairs, write_synthetic_sweep
from pocketpet_analysis.trace import LogicProbe, MarkerTrace, number, sample_window_ms

SUMMARY_SCHEMA = 1
HOURS_PER_DAY = 24.0


def _attribute_capture(
    manifest: RunManifest,
    chunk_rows: int,
    probes: dict[str, LogicProbe],
    transfer_reference: LogicProbe | None = None,
    *,
    all_markers: bool = False,
) -> tuple[dict, MarkerTrace | None]:
    obs = manifest.observations
    layout = manifest.markers
    external = {
        bit: probes[name] for bit, name in ((8, "haptic_gate"), (9, "lcd_scs")) if name in probes
    }
    layout = replace(
        layout, events=layout.events | {bit: probe.name for bit, probe in external.items()}
    )
    trace = (
        MarkerTrace(layout, obs, all_markers=all_markers or transfer_reference is not None)
        if obs.keys() & {"rq3", "rq4", "responses"} or transfer_reference or all_markers
        else None
    )
    with closing(
        read_capture(manifest.capture, chunk_rows, retain_timestamps=bool(external))
    ) as chunks:
        result = attribute_charge(
            chunks,
            layout,
            manifest.sample_period_s,
            trace=trace,
            record_clock=is_power_bench(manifest.pairing.get("rq", ""), obs),
            probes=external,
            transfer_reference=transfer_reference,
        )
    return result, trace


def summarize(manifest_path: Path, chunk_rows: int = DEFAULT_CHUNK_ROWS) -> dict[str, Any]:
    """Build the compact summary for one run: labels, totals, and attributed charge."""
    manifest = load_manifest(manifest_path)
    versions = {
        p: recording_version(p)
        for p in (manifest.capture, manifest.source_recording)
        if p is not None
    }
    obs = manifest.observations
    raw_probes = obs.get("reva", {})
    probes = {
        name: LogicProbe.parse(name, raw) for name, raw in raw_probes.items() if name != "lcd_scs"
    }
    rq4 = str(manifest.pairing.get("rq", "")).strip().upper() == "RQ4" or "rq4" in obs
    reva_bench = manifest.metadata["board_rev"].casefold() == "compact-reva" and is_power_bench(
        manifest.pairing.get("rq", ""), obs
    )
    raw_scs = raw_probes.get("lcd_scs", {})
    fpc_requested = isinstance(raw_scs, dict) and "fpc_edge_csv" in raw_scs
    glass = None
    host_scs = None
    feedback = {"status": "unverified", "reason": "missing raw FPC SCS/SCLK/SI/DISP acquisition"}
    if fpc_requested:
        if set(raw_scs) - {
            "fpc_edge_csv",
            "sample_rate_hz",
            "carrier_id",
            "sync_csv",
            "setup_file",
            "ppk2_offset_ms",
        }:
            raise ValueError("unexpected FPC capture option")
        try:
            name = raw_scs["fpc_edge_csv"]
            if not isinstance(name, str) or not name.strip():
                raise panel_fpc.MissingEvidence(
                    "fpc_edge_csv needs the original FPC acquisition path"
                )
            fpc_path = manifest_path.parent / name
            versions[fpc_path] = recording_version(fpc_path)
            offset = fpc_source.offset_ms(raw_scs.get("ppk2_offset_ms", 0))
            original = panel_fpc.read(fpc_path, raw_scs.get("sample_rate_hz"))
            glass = original.aligned(offset)
        except (OSError, panel_fpc.MissingEvidence) as error:
            feedback = panel_fpc.unverified(error)
        except ValueError as error:
            feedback = {"status": "mismatch", "reason": str(error)}
    elif "lcd_scs" in raw_probes:
        # A host select records bus activity, including unsuccessful transactions.
        # It has no clock, data or glass-side DISP channel.
        try:
            host_scs, _, _ = lcd_scs.load(raw_scs, manifest_path.parent, versions)
            feedback["reason"] = "host LCD_SCS alone has no FPC clock, data or polarity evidence"
        except (OSError, ValueError) as error:
            feedback = panel_fpc.unverified(error)
    result, trace = _attribute_capture(manifest, chunk_rows, probes, all_markers=glass is not None)
    warnings = []
    sources = {"file": manifest.capture.name, "sha256": file_sha256(manifest.capture)}
    capture = result["capture"]
    if manifest.source_recording is not None:
        sources.update(
            source_evidence(
                manifest.source_recording, manifest.capture, capture, manifest.markers.used_mask
            ),
            source_check_version=SOURCE_CHECK_VERSION,
        )
    capture.update(sources)
    if "rq4" in obs and "haptic_gate" in probes and not trials.haptic_starts_gated(trace):
        del probes["haptic_gate"]
        result, trace = _attribute_capture(
            manifest, chunk_rows, probes, all_markers=glass is not None
        )
        warnings.append(
            "HAPTIC_EN did not corroborate a haptic marker onset; ignoring the external probe."
        )
    physical_transfers = []
    scs_evidence = None
    disp_high = False
    if reva_bench:
        start, end = sample_window_ms(capture)
        host_rate = raw_scs.get("sample_rate_hz") if isinstance(raw_scs, dict) else None
        if (
            host_scs
            and type(host_rate) is int
            and host_rate > 0
            and any(
                start < b
                and a < end
                and host_scs.start_ms < a < b < host_scs.end_ms
                and b - a + Fraction(1000, host_rate) < panel_fpc.MIN_COMMAND_MS
                for a, b in zip(host_scs.rises, host_scs.falls, strict=True)
            )
        ):
            feedback = {
                "status": "mismatch",
                "reason": "host SCS too short for a 1 MHz command and both 6 us delays",
            }
        host_disp = probes.get("panel_disp")
        tp11 = panel_fpc.tp11_observation(host_disp, start, end)
        host_dropout = tp11 is not None and tp11["longest_low_ms"] not in (None, "0")
        disp_high = bool(
            host_disp
            and host_disp.start_ms <= start
            and end <= host_disp.end_ms
            and not host_dropout
        )
        if host_dropout:
            feedback = {
                "status": "mismatch",
                "reason": "panel DISP went low during the power window",
            }
        elif glass is not None:
            try:
                if glass.disp.start_ms <= start and end <= glass.disp.end_ms:
                    disp_high = not glass.disp.longest_low_ms(start, end)
                witness = glass.qualify(start, end) | {"tp11": tp11}
                lcd_scs.check_frames(glass, trace, start, end)
                projected = probes | {"lcd_scs": glass.scs}
                decoded, decoded_trace = _attribute_capture(
                    manifest, chunk_rows, projected, glass.transfer
                )
                matches = decoded["capture"].pop("transfer_reference_matches")
                if not matches:
                    raise ValueError("FPC transfer timing disagrees with the selected PPK2 samples")
                physical_transfers = lcd_scs.verified_transfers(
                    glass.transfer, decoded_trace, start, end, matches
                )
                if (
                    "rq4" in obs
                    and glass.transfer.high_during(start, end)
                    and not physical_transfers
                ):
                    raise panel_fpc.MissingEvidence(
                        "FPC transfer pulses unresolved or clipped at the PPK2 boundary"
                    )
                scope = lcd_scs.source_evidence(fpc_path, original, capture, offset)
                try:
                    feedback = panel_fpc.bind(
                        glass,
                        witness,
                        raw_scs,
                        manifest,
                        manifest_path.parent,
                        capture,
                        scope,
                        versions,
                    )
                except (panel_fpc.MissingEvidence, OSError) as error:
                    if manifest.metadata["phase"] == "formal-frozen" or not physical_transfers:
                        raise
                    # Pilot pulses with an in-window common D4 can still describe
                    # charge. They carry no formal display qualification.
                    feedback = panel_fpc.unverified(error)
                result, trace, probes = decoded, decoded_trace, projected
                scs_evidence = scope
            except (OSError, panel_fpc.MissingEvidence) as error:
                feedback = panel_fpc.unverified(error)
                physical_transfers = []
            except ValueError as error:
                feedback = {"status": "mismatch", "reason": str(error)}
                physical_transfers = []
        if feedback["status"] != "qualified":
            warnings.append(
                f"FPC feedback {feedback['status']}: {feedback['reason']}. "
                "Formal display comparison unavailable."
            )
    capture = result["capture"]
    capture.update(sources)
    result["warnings"].extend(warnings)
    if rq4 and manifest.metadata["phase"] == "formal-frozen":
        check_rq4_quality(capture)
    if scs_evidence:
        capture["lcd_scs_evidence"] = scs_evidence
    if reva_bench:
        capture["panel_disp_verified"] = disp_high
        capture["panel_feedback"] = feedback
    if rq4 or manifest.metadata["board_rev"].casefold() == "compact-reva":
        layout = manifest.markers
        capture["marker_map"] = {
            "state_channels": list(layout.state_channels),
            "states": {str(code): name for code, name in layout.state_names.items()},
            "events": {str(channel): name for channel, name in layout.events.items()},
            "active_low_events": list(layout.active_low_events),
        }
    if rq4 and manifest.metadata["phase"] == "formal-frozen":
        bounds = manifest.metadata.get("rq4_charge_window_ms")
        if rq4_charge_duration_ms(capture, bounds) is None:
            if "rq4" not in obs:
                raise ValueError(RQ4_CHARGE_WINDOW_REQUIRED)
            result["warnings"].append(RQ4_CHARGE_WINDOW_REQUIRED)
    if any(recording_version(path) != before for path, before in versions.items()):
        raise ValueError("capture changed while summarizing. Finish the export and try again")
    summary = {
        "schema": SUMMARY_SCHEMA,
        "analysis_version": __version__,
        "run_id": manifest.run_id,
        **manifest.pairing,
        "metadata": manifest.metadata,
        **result,
    }
    if manifest.notes:
        summary["notes"] = manifest.notes
    if manifest.calibration is not None:
        summary["calibration"] = check_load(manifest.calibration, summary)
    if "rq2" in obs:
        summary["rq2"] = check_window(obs["rq2"], summary, manifest_path.parent)
    if trace is not None:
        if "rq3" in obs:
            summary["rq3"] = trials.reconnect(trace, obs["rq3"])
        if "rq4" in obs:
            event_probes = [probes[k] for k in ("lcd_scs", "haptic_gate") if k in probes]
            summary["rq4"] = trials.transfers(
                trace,
                obs["rq4"],
                summary,
                obs.get("reva", {}).get("haptic_gate"),
                probe_overlaps=[
                    any(probe.high_during(rise, fall) for probe in event_probes)
                    for rise, fall in physical_transfers
                ],
            )
        if "responses" in obs:
            summary["responses"] = trials.responses(trace, obs["responses"])
    return summary


def response_rate(
    trials_csv: Path, threshold_ms: float, target: float, seed: int, resamples: int
) -> dict[str, Any]:
    """Score response trials against a latency threshold; a blank latency is a timeout."""
    positive(threshold_ms, "threshold_ms")
    if not 0 <= number(target, "target") <= 1:
        raise ValueError("target must be a rate between zero and one")
    successes: dict[str, int] = {}
    trials: dict[str, int] = {}
    timeouts = 0
    with trials_csv.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if not row.get("run_id") or row.get("latency_ms") is None:
                raise ValueError("each response row needs a run_id and a latency_ms field")
            run_id, latency = row["run_id"], row["latency_ms"].strip()
            trials[run_id] = trials.get(run_id, 0) + 1
            timeouts += not latency
            on_time = False
            if latency:
                elapsed = number(float(latency), "latency_ms")
                if elapsed < 0:
                    raise ValueError("latency_ms cannot be negative")
                on_time = elapsed <= threshold_ms
            successes[run_id] = successes.get(run_id, 0) + on_time
    if not trials:
        raise ValueError(f"{trials_csv.name} has no trials")

    runs = sorted(trials)
    result = success_rate_ci(
        [successes[run] for run in runs],
        [trials[run] for run in runs],
        seed=seed,
        resamples=resamples,
    )
    return {
        "threshold_ms": threshold_ms,
        "target_rate": target,
        "timeouts": timeouts,
        **result,
        "meets_target": result["success_rate"] >= target,
    }


def randomized_plan(pairs: int, seed: int) -> list[tuple[str, int, str]]:
    """Return (pair_id, order, role) rows with the run order inside each pair randomized."""
    rng = np.random.default_rng(seed)
    rows = []
    for pair in range(1, pairs + 1):
        roles = ["baseline", "candidate"]
        rng.shuffle(roles)
        rows += [(f"p{pair:02d}", order, role) for order, role in enumerate(roles, start=1)]
    return rows


def budget(capacity_mah: float, days: float, summary: dict[str, Any] | None) -> dict[str, Any]:
    """Compare a run's mean current with the average current the cell capacity allows."""
    budget_ua = (
        positive(capacity_mah, "capacity_mah") * 1000 / (positive(days, "days") * HOURS_PER_DAY)
    )
    result: dict[str, Any] = {
        "capacity_mah": capacity_mah,
        "target_days": days,
        "daily_budget_mah": capacity_mah / days,
        "budget_current_ua": budget_ua,
    }
    if summary is not None:
        mean_ua = summary["total"]["mean_current_ua"]
        duration_h = summary["total"]["duration_s"] / 3600.0
        result |= {
            "run_id": summary["run_id"],
            "run_duration_h": duration_h,
            # Shorter runs only project a daily figure; they do not validate the budget.
            "covers_24h": duration_h >= HOURS_PER_DAY,
            "mean_current_ua": mean_ua,
            "projected_daily_mah": mean_ua * HOURS_PER_DAY / 1000.0,
            "budget_fraction": mean_ua / budget_ua,
        }
    return result


def _expand(paths: Sequence[Path]) -> list[Path]:
    """Expand wildcards ourselves, because PowerShell and cmd pass them through unexpanded."""
    expanded: list[Path] = []
    for path in paths:
        matches = sorted(glob.glob(str(path))) if glob.has_magic(str(path)) else []
        expanded += [Path(match) for match in matches] or [path]
    return expanded


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _emit(result: Any, output: Path | None) -> None:
    text = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if output is None:
        sys.stdout.write(text)
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pocketpet-analysis", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=help_text)
        command.add_argument("-o", "--output", type=Path, help="write here instead of stdout")
        return command

    def add_bootstrap_options(command: argparse.ArgumentParser) -> None:
        command.add_argument("--seed", type=int, default=0)
        command.add_argument("--resamples", type=int, default=DEFAULT_RESAMPLES)

    command = add("summarize", "integrate captures and attribute their charge")
    command.add_argument("manifests", type=Path, nargs="+")
    command.add_argument(
        "--output-dir", type=Path, help="write one <run_id>.summary.json per manifest here"
    )

    command = add("compare", "paired baseline-candidate comparison with 95%% bootstrap CIs")
    command.add_argument("summaries", type=Path, nargs="+")
    command.add_argument("--metric", default="total.charge_uc")
    command.add_argument(
        "--lcd-scs-source",
        type=Path,
        action="append",
        default=[],
        help="original edge CSV for overlapping RQ2/RQ4 windows (repeat or use a quoted glob)",
    )
    add_bootstrap_options(command)

    command = add("phone-window", "extract RQ2 observations from a live phone JSONL log")
    command.add_argument("log", type=Path)
    command.add_argument(
        "--capture", type=Path, help="bind the aligned PPK2 CSV to this phone window"
    )
    command.add_argument(
        "--phone-at-capture-start-ms",
        type=int,
        help="phone time of the first exported PPK2 sample from the sync reference",
    )
    command.add_argument("--start-ms", type=int, required=True)
    command.add_argument("--end-ms", type=int, required=True)
    command.add_argument(
        "--lfclk", choices=("RC", "crystal"), help="boot observation for legacy firmware"
    )
    command.add_argument(
        "--allow-activity", action="store_true", help="use a predeclared active RQ2 workload"
    )
    command.add_argument("--calibration-period-ms", type=int)

    command = add("clock-savings", "compare short-to-long charge savings on crystal and RC")
    command.add_argument("summaries", type=Path, nargs="+")
    command.add_argument(
        "--lcd-scs-source",
        type=Path,
        action="append",
        default=[],
        help="original FPC edge CSV (repeat or supply a quoted glob)",
    )
    add_bootstrap_options(command)

    command = add("response", "share of trials that responded within a latency threshold")
    command.add_argument("trials", type=Path, help="CSV with run_id and latency_ms columns")
    command.add_argument("--threshold-ms", type=float, required=True)
    command.add_argument("--target", type=float, default=0.95)
    add_bootstrap_options(command)

    command = add("plan", "randomized run order for matched pairs, as CSV")
    command.add_argument("--pairs", type=int, default=10)
    command.add_argument("--seed", type=int, required=True)

    command = add("response-criteria", "score button and nearby Find trials by run and condition")
    command.add_argument("summaries", type=Path, nargs="+")
    add_bootstrap_options(command)

    command = add("discharge", "report elapsed time and usable capacity at observed cutoff")
    command.add_argument("record", type=Path)

    command = add("mixed-day", "project a 24-hour workload from a profiled run")
    command.add_argument("profile", type=Path, help="run summary with state and event attribution")
    command.add_argument("workload", type=Path, help="JSON with state hours and event segments")
    command.add_argument(
        "--capacity-mah", type=float, required=True, help="usable capacity at cutoff"
    )
    command.add_argument("--measured-day", type=Path, help="continuous 24-hour workload summary")

    command = add("prepare", "write the run order and manifest skeletons for an experiment")
    command.add_argument("definition", type=Path, help="experiment definition (JSON)")
    command.add_argument("out_dir", type=Path, help="where the captures will be stored")

    command = add("budget", "average-current budget for a cell capacity and runtime target")
    command.add_argument("--capacity-mah", type=float, required=True)
    command.add_argument("--days", type=float, default=60.0)
    command.add_argument("--summary", type=Path)

    command = add("synth", "write synthetic paired captures for trying the pipeline")
    command.add_argument("out_dir", type=Path)
    command.add_argument("--pairs", type=int, default=10)
    command.add_argument("--seed", type=int, default=0)
    command.add_argument(
        "--schedules",
        type=Path,
        nargs="+",
        help="write a wake-policy sweep over these trigger schedules instead",
    )

    command = add("sweep", "write one trigger schedule per wake rate")
    command.add_argument("out_dir", type=Path)
    command.add_argument("--rates", type=float, nargs="+", required=True, help="triggers per hour")
    command.add_argument("--duration-s", type=float, required=True)
    command.add_argument(
        "--min-gap-ms", type=int, required=True, help="shortest time between two triggers"
    )
    command.add_argument("--pattern", choices=schedules.PATTERNS, default="random")
    command.add_argument("--seed", type=int, default=0)
    command.add_argument("--prefix", default="wake-sweep", help="start of each schedule_id")

    command = add("score-motion", "score labeled pickups and unnecessary wakes in one recording")
    command.add_argument("recording", type=Path, help="JSON sidecar with labels and interrupt CSV")

    command = add("check-replay", "match recorded wake edges to an aligned trigger schedule")
    command.add_argument("recording", type=Path)
    command.add_argument("schedule", type=Path)

    command = add("compile-schedule", "emit a C schedule for the replay controller")
    command.add_argument("schedule", type=Path)
    command.add_argument("--pulse-ms", type=int, required=True)

    command = add("import-schedule", "turn recorded interrupt times into a trigger schedule")
    command.add_argument("recording", type=Path, help="CSV with a time_ms column")
    command.add_argument("--schedule-id", required=True)
    command.add_argument("--duration-s", type=float, required=True, help="recording length")
    command.add_argument("--min-gap-ms", type=int, required=True)

    command = add("breakeven", "trigger rate at which a wake policy's saving is used up")
    command.add_argument("summaries", type=Path, nargs="+")
    command.add_argument("--schedules", type=Path, nargs="+", required=True)
    add_bootstrap_options(command)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "summarize":
            manifests = _expand(args.manifests)
            if args.output_dir is None and len(manifests) > 1:
                raise ValueError("several manifests need --output-dir")
            if args.output_dir is None:
                _emit(summarize(manifests[0]), args.output)
            else:
                files = []
                for manifest in manifests:
                    summary = summarize(manifest)
                    content = json.dumps(summary, indent=2, allow_nan=False) + "\n"
                    files.append((f"{summary['run_id']}.summary.json", content))
                write_new_files(args.output_dir, files)
        elif args.command == "compare":
            summaries = [_read_json(path) for path in _expand(args.summaries)]
            result = compare_runs(
                summaries,
                metric=args.metric,
                seed=args.seed,
                resamples=args.resamples,
                lcd_scs_sources=_expand(args.lcd_scs_source),
            )
            _emit(result, args.output)
        elif args.command == "phone-window":
            _emit(
                phone_window(
                    args.log,
                    args.start_ms,
                    args.end_ms,
                    args.lfclk,
                    args.calibration_period_ms,
                    quiet=not args.allow_activity,
                    capture=args.capture,
                    phone_at_capture_start_ms=args.phone_at_capture_start_ms,
                ),
                args.output,
            )
        elif args.command == "clock-savings":
            summaries = [_read_json(path) for path in _expand(args.summaries)]
            _emit(
                clock_savings(
                    summaries,
                    args.seed,
                    args.resamples,
                    lcd_scs_sources=_expand(args.lcd_scs_source),
                ),
                args.output,
            )
        elif args.command == "response":
            result = response_rate(
                args.trials, args.threshold_ms, args.target, args.seed, args.resamples
            )
            _emit(result, args.output)
        elif args.command == "response-criteria":
            summaries = [_read_json(path) for path in _expand(args.summaries)]
            _emit(trials.response_criteria(summaries, args.seed, args.resamples), args.output)
        elif args.command == "discharge":
            _emit(discharge(_read_json(args.record)), args.output)
        elif args.command == "mixed-day":
            measured = _read_json(args.measured_day) if args.measured_day else None
            _emit(
                mixed_day(
                    _read_json(args.profile), _read_json(args.workload), args.capacity_mah, measured
                ),
                args.output,
            )
        elif args.command == "plan":
            lines = ["pair_id,order,role"]
            lines += [",".join(map(str, row)) for row in randomized_plan(args.pairs, args.seed)]
            text = "\n".join(lines) + "\n"
            if args.output:
                args.output.write_text(text, encoding="utf-8")
            else:
                sys.stdout.write(text)
        elif args.command == "prepare":
            for path in write_run_files(load_definition(args.definition), args.out_dir):
                print(path)
        elif args.command == "budget":
            summary = _read_json(args.summary) if args.summary else None
            _emit(budget(args.capacity_mah, args.days, summary), args.output)
        elif args.command == "synth":
            if args.schedules:
                loaded = list(schedules.load_all(_expand(args.schedules)).values())
                manifests = write_synthetic_sweep(
                    args.out_dir, loaded, pairs=args.pairs, seed=args.seed
                )
            else:
                manifests = write_synthetic_pairs(args.out_dir, pairs=args.pairs, seed=args.seed)
            for manifest in manifests:
                print(manifest)
        elif args.command == "sweep":
            generated = schedules.sweep(
                args.prefix,
                args.rates,
                pattern=args.pattern,
                duration_s=args.duration_s,
                min_gap_ms=args.min_gap_ms,
                seed=args.seed,
            )
            for schedule in generated:
                print(schedules.save(schedule, args.out_dir))
        elif args.command == "score-motion":
            _emit(score_motion(args.recording), args.output)
        elif args.command == "check-replay":
            _emit(check_replay(args.recording, schedules.load(args.schedule)), args.output)
        elif args.command == "compile-schedule":
            source = schedules.replay_source(schedules.load(args.schedule), args.pulse_ms)
            if args.output:
                args.output.write_text(source, encoding="utf-8")
            else:
                sys.stdout.write(source)
        elif args.command == "import-schedule":
            schedule = schedules.from_recording(
                args.recording,
                schedule_id=args.schedule_id,
                duration_s=args.duration_s,
                min_gap_ms=args.min_gap_ms,
            )
            _emit(schedule.to_json(), args.output)
        elif args.command == "breakeven":
            result = break_even(
                [_read_json(path) for path in _expand(args.summaries)],
                schedules.load_all(_expand(args.schedules)),
                seed=args.seed,
                resamples=args.resamples,
            )
            _emit(result, args.output)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0
