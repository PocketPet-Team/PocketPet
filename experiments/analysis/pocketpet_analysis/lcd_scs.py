"""Check the compact revA SPI select and D4 on a common logic-analyzer clock."""

import csv
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from itertools import combinations
from pathlib import Path

from pocketpet_analysis import panel_fpc
from pocketpet_analysis.capture_identity import file_sha256, recording_version
from pocketpet_analysis.fpc_source import Bounds, EdgeFile, shift, transfer_spans
from pocketpet_analysis.ppk2 import SAMPLE_CLOCK_VERSION
from pocketpet_analysis.trace import LogicProbe, MarkerTrace, sample_window_ms

EVIDENCE_VERSION = panel_fpc.SCOPE_VERSION
PACKETS_PER_FRAME = 168 // 8


def check_cached_evidence(capture: dict) -> dict:
    evidence = capture.get("lcd_scs_evidence")
    clock = capture.get("sample_clock")
    if not (
        isinstance(evidence, dict)
        and type(evidence.get("version")) is int
        and evidence["version"] in (2, 3, 4, EVIDENCE_VERSION)
        and all(
            isinstance(evidence.get(key), str) and re.fullmatch("[0-9a-f]{64}", evidence[key])
            for key in ("sha256", "source_edges_sha256", "samples_sha256")
        )
        and evidence["samples_sha256"] == capture.get("samples_sha256")
        and isinstance(clock, dict)
        and clock.get("version") == SAMPLE_CLOCK_VERSION
    ):
        raise ValueError("summarize the original capture again to verify LCD_SCS evidence")
    return evidence


def source_evidence(
    path: Path, recording: panel_fpc.Recording, capture: dict, offset: Fraction
) -> dict:
    native = recording.scs.start_ms, recording.scs.end_ms
    measured = shift(sample_window_ms(capture), -offset)
    file = EdgeFile(path, recording.sample_rate_hz, native)
    # The falling edge at an exclusive export boundary may be a clipped
    # high interval. Only instrument-observed falls delimit complete spans.
    falls = [t for t in recording.transfer.falls if t < native[1]]
    spans = transfer_spans(falls, measured)
    file.fingerprint([native, measured, *spans])
    return {
        "version": EVIDENCE_VERSION,
        "sample_rate_hz": recording.sample_rate_hz,
        "sha256": file_sha256(path),
        "source_edges_sha256": file.hashes[native],
        "source_bounds_ms": list(map(str, shift(native, offset))),
        "native_bounds_ms": list(map(str, native)),
        "native_window_ms": list(map(str, measured)),
        "ppk2_offset_ms": str(offset),
        "window_edges_sha256": file.hashes[measured],
        "d4_spans": [[str(a), str(b), file.hashes[a, b]] for a, b in spans],
        "samples_sha256": capture["samples_sha256"],
    }


def _bounds(raw) -> Bounds:
    if not isinstance(raw, list) or len(raw) != 2 or not all(isinstance(t, str) for t in raw):
        raise ValueError("invalid FPC acquisition bounds")
    a, b = map(Fraction, raw)
    if b <= a:
        raise ValueError("invalid FPC acquisition duration")
    return a, b


def read_originals(paths: Sequence[Path], runs: list[dict]) -> dict[str, EdgeFile]:
    if not paths:
        return {}
    expected = {}
    for run in runs:
        if "lcd_scs_evidence" in run["capture"]:
            e = check_cached_evidence(run["capture"])
            spec = (
                (e["sample_rate_hz"], _bounds(e["native_bounds_ms"]))
                if e["version"] == EVIDENCE_VERSION
                else None
            )
            if expected.setdefault(e["sha256"], spec) != spec:
                raise ValueError("conflicting acquisition records for the same LCD_SCS source")
    originals = {}
    matched = False
    for path in paths:
        before = recording_version(path)
        digest = file_sha256(path)
        if digest in expected:
            matched = True
            if digest not in originals and expected[digest] is not None:
                originals[digest] = EdgeFile(path, *expected[digest])
        if recording_version(path) != before:
            raise ValueError("LCD_SCS source changed while checking the original edge CSV")
    if not matched:
        raise ValueError(
            "no --lcd-scs-source file matches an original edge CSV hash in these summaries"
        )
    return originals


@dataclass
class _ScopeWindow:
    run_id: str
    measured: Bounds
    coverage: Bounds
    file_sha: str
    ranges: dict[Bounds, str]
    spans: dict[Bounds, str]
    original: EdgeFile | None

    @property
    def bracketed(self):
        return bool(self.spans) and (
            min(self.spans)[0] <= self.measured[0] and max(self.spans)[1] >= self.measured[1]
        )


def _scope_window(run: dict, originals: dict[str, EdgeFile]) -> _ScopeWindow:
    capture = run["capture"]
    e = check_cached_evidence(capture)
    if e["version"] == 2 and run["event_counts"]["pixel_write"]:
        raise ValueError(
            "summarize the original PPK2 capture again to verify sampled D6 frame bounds"
        )
    if e["version"] != EVIDENCE_VERSION:
        raise ValueError(
            "summarize the original FPC and PPK2 captures to verify the analyzer time mapping"
        )
    try:
        native, measured = _bounds(e["native_bounds_ms"]), _bounds(e["native_window_ms"])
        offset = Fraction(e["ppk2_offset_ms"])
        if (
            shift(measured, offset) != sample_window_ms(capture)
            or shift(native, offset) != _bounds(e["source_bounds_ms"])
            or not native[0] <= measured[0] < measured[1] <= native[1]
        ):
            raise ValueError
        spans = {}
        ranges = {native: e["source_edges_sha256"]}

        def remember(bounds, digest):
            if (
                not re.fullmatch("[0-9a-f]{64}", digest)
                or ranges.setdefault(bounds, digest) != digest
            ):
                raise ValueError

        remember(measured, e["window_edges_sha256"])
        previous = None
        for a, b, digest in e["d4_spans"]:
            a, b = _bounds([a, b])
            if not (native[0] < a < b < native[1] and a < measured[1] and measured[0] < b):
                raise ValueError
            if previous is not None and a != previous:
                raise ValueError
            previous = b
            remember((a, b), digest)
            spans[a, b] = digest
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as error:
        raise ValueError(
            "summarize the original capture again to verify LCD_SCS evidence"
        ) from error
    original = originals.get(e["sha256"])
    if original is not None:
        original.fingerprint(ranges)
        if list(spans) != transfer_spans(original.falls, measured) or any(
            original.hashes[bounds] != digest for bounds, digest in ranges.items()
        ):
            raise ValueError("cached LCD_SCS waveform disagrees with its original edge CSV")
    return _ScopeWindow(run["run_id"], measured, native, e["sha256"], ranges, spans, original)


def _overlap(left: Bounds, right: Bounds) -> bool:
    return max(left[0], right[0]) < min(left[1], right[1])


def _possible_translations(left: _ScopeWindow, right: _ScopeWindow):
    # At any reused physical instant, BOTH observations see the same entire
    # interval between consecutive D4 falls. Align matching intervals first,
    # then test whether the measured portions really intersect on that clock.
    candidates = defaultdict(list)
    for bounds, digest in right.spans.items():
        candidates[digest].append(bounds)
    seen = set()
    for (a, b), digest in left.spans.items():
        used = max(a, left.measured[0]), min(b, left.measured[1])
        for c, d in candidates[digest]:
            delta = a - c
            if (
                b - a == d - c
                and delta not in seen
                and _overlap(used, shift(right.measured, delta))
            ):
                seen.add(delta)
                yield delta


def _source_difference(left: _ScopeWindow, right: _ScopeWindow, delta: Fraction) -> bool | None:
    """Can the two full observations be distinguished at this candidate translation?"""
    if right.original and not left.original:
        left, right, delta = right, left, -delta
    shifted = shift(right.coverage, delta)
    common = max(left.coverage[0], shifted[0]), min(left.coverage[1], shifted[1])
    on_left = {shift(b, delta): digest for b, digest in right.ranges.items()}
    if any(left.ranges[b] != on_left[b] for b in left.ranges.keys() & on_left.keys()):
        return True
    if common in left.ranges and common in on_left:
        return False
    if right.original:
        return left.original.hash_over(common) != right.original.hash_over(shift(common, -delta))
    if left.original:
        # A single streaming pass checks all comparable ranges from the other
        # export, even for active runs with many D4 pulses.
        comparable = [b for b in on_left if common[0] <= b[0] and b[1] <= common[1]]
        left.original.fingerprint(comparable)
        if any(left.original.hashes[b] != on_left[b] for b in comparable):
            return True
        if common in comparable:
            return False
    return None


def check_independent_windows(
    runs: list[dict], originals: dict[str, EdgeFile], *, feedback=False
) -> list[str]:
    """Compare physical analyzer intervals only within the caller's matched condition."""
    windows = [
        _scope_window(run, originals)
        for run in runs
        if run["metadata"]["board_rev"].casefold() == "compact-reva"
        and (feedback or "lcd_scs" in run["event_counts"])
    ]
    formal = any(r["metadata"]["phase"] == "formal-frozen" for r in runs)
    if formal and any(not w.bracketed for w in windows):
        raise ValueError(
            "formal FPC independence needs complete bracketing D4 falls in the original capture"
        )
    warnings = []
    for left, right in combinations(windows, 2):
        pair = f"{left.run_id!r} and {right.run_id!r}"
        same_wave = left.ranges[left.coverage] == right.ranges[right.coverage]
        if left.file_sha == right.file_sha:
            if not same_wave or left.coverage != right.coverage:
                raise ValueError(
                    f"conflicting native coordinates for the same FPC acquisition in {pair}"
                )
            if _overlap(left.measured, right.measured):
                raise ValueError(f"overlapping or reused LCD_SCS analyzer window in {pair}")
            continue
        if same_wave and _overlap(
            shift(left.measured, -left.coverage[0]), shift(right.measured, -right.coverage[0])
        ):
            raise ValueError(f"overlapping or reused LCD_SCS analyzer window in {pair}")
        if left.bracketed and right.bracketed:
            for delta in _possible_translations(left, right):
                different = _source_difference(left, right, delta)
                if not different:
                    break
            else:
                continue
        else:
            different = None
        reason = (
            "The five-channel waveforms agree throughout their shared coverage."
            if different is False
            else "Supply the hash-matched original joint edge CSVs with --lcd-scs-source."
        )
        message = f"FPC windows in {pair} lack distinguishable acquisition evidence. {reason}"
        if formal:
            raise ValueError(message)
        if not warnings:
            warnings.append(message)
    return warnings


def check_feedback_runs(runs: list[dict], originals: dict[str, EdgeFile]) -> None:
    physical = [
        r
        for r in runs
        if r["metadata"]["phase"] == "formal-frozen"
        and r["metadata"]["board_rev"].casefold() == "compact-reva"
    ]
    if not physical:
        return
    for run in physical:
        panel_fpc.check_cached(run)
    if (
        len(
            {
                (r["metadata"]["board_id"], r["capture"]["panel_feedback"]["carrier_id"])
                for r in physical
            }
        )
        != 1
    ):
        raise ValueError(
            "formal fixed display feedback needs the same physical board_id and carrier_id"
        )
    parents = [r["capture"]["panel_feedback"]["sync"]["reference_sha256"] for r in physical]
    if len(parents) != len(set(parents)):
        raise ValueError("reused original PPK2 sync acquisition in formal feedback comparison")
    check_independent_windows(physical, originals, feedback=True)


def load(
    raw: dict, directory: Path, versions: dict
) -> tuple[LogicProbe, LogicProbe | None, Path | None]:
    if not isinstance(raw, dict) or "edge_csv" not in raw:
        return LogicProbe.parse("lcd_scs", raw), None, None
    if (
        raw.keys() - {"edge_csv", "sample_rate_hz"}
        or not isinstance(raw["edge_csv"], str)
        or not raw["edge_csv"]
    ):
        raise ValueError("supply LCD_SCS and its D4 reference together in one edge_csv")
    path = directory / raw["edge_csv"]
    versions[path] = recording_version(path)
    scs, transfer = _read_edges(path)
    return scs, transfer, path


def _read_edges(path: Path) -> tuple[LogicProbe, LogicProbe]:
    """Read simultaneous levels at each change, with a final exclusive bound."""
    names = ("lcd_scs", "transfer")
    highs: dict[str, list] = {name: [] for name in names}
    opened = {}
    first = last = None
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = csv.DictReader(handle)
        if rows.fieldnames != ["time_ms", *names]:
            raise ValueError("LCD_SCS edge CSV needs time_ms,lcd_scs,transfer")
        for row in rows:
            try:
                stamp = Decimal(row["time_ms"])
            except (InvalidOperation, TypeError) as error:
                raise ValueError("invalid LCD_SCS edge timestamp") from error
            if not stamp.is_finite() or (last is not None and stamp <= last):
                raise ValueError("LCD_SCS timestamps must be finite and increasing")
            if first is None:
                first = stamp
            last = stamp
            for name in names:
                if row[name] not in ("0", "1"):
                    raise ValueError(f"LCD_SCS edge CSV needs resolved {name} levels")
                if row[name] == "1":
                    opened.setdefault(name, stamp)
                elif name in opened:
                    highs[name].append([str(opened.pop(name)), str(stamp)])
    if first is None or first == last:
        raise ValueError("LCD_SCS edge CSV needs initial levels and a final timestamp")
    for name, rise in opened.items():
        if rise < last:
            highs[name].append([str(rise), str(last)])
    bounds = {"start_ms": str(first), "end_ms": str(last)}
    return (
        LogicProbe.parse("lcd_scs", bounds | {"high_ms": highs["lcd_scs"]}),
        LogicProbe.parse("transfer", bounds | {"high_ms": highs["transfer"]}),
    )


def check_frames(
    glass: panel_fpc.Recording, trace: MarkerTrace, start: Fraction, end: Fraction
) -> None:
    """Match the decoded addresses of 21 complete eight-row writes to each sampled D6 frame."""
    pixel = next(ch for ch, name in trace.markers.events.items() if name == "pixel_write")
    if (trace.keys[0] | trace.keys[-1]) & (1 << pixel):
        raise panel_fpc.MissingEvidence("sampled D6 frame clipped at the PPK2 boundary")
    packets = [p for p in glass.packets if p.first_row and p.rise < end and p.fall > start]
    if len(packets) != PACKETS_PER_FRAME * len(trace.pixel_frame_lows):
        raise ValueError("FPC row packet count disagrees with complete sampled D6 frames")
    for i, (previous_low, next_low) in enumerate(trace.pixel_frame_lows):
        frame = packets[i * PACKETS_PER_FRAME : (i + 1) * PACKETS_PER_FRAME]
        if frame[0].rise <= previous_low or frame[-1].fall > next_low:
            raise ValueError("FPC row packet outside its sampled D6 frame")
        if [p.first_row for p in frame] != list(range(1, 169, 8)):
            raise ValueError("FPC row addresses do not cover the D6 frame in order")


def verified_transfers(
    transfer: LogicProbe,
    trace: MarkerTrace,
    start: Fraction,
    end: Fraction,
    matches: bool,
) -> list[tuple[Fraction, Fraction]]:
    if not matches:
        return []
    # A narrow pulse can fall between digital samples. Count every analyzer
    # pulse touching the window and require both edges on both instruments.
    first = bisect_right(transfer.falls, start)
    stop = bisect_left(transfer.rises, end)
    if (
        first < stop
        and start < transfer.rises[first]
        and transfer.falls[stop - 1] < end
        and stop - first
        == len(trace.edges["transfer", "rise"])
        == len(trace.edges["transfer", "fall"])
    ):
        return list(zip(transfer.rises[first:stop], transfer.falls[first:stop], strict=True))
    return []
