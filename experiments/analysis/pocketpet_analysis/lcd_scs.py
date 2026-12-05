"""Check the compact revA SPI select and D4 on a common logic-analyzer clock."""

import csv
import hashlib
import re
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from itertools import pairwise
from pathlib import Path

from pocketpet_analysis.capture_identity import file_sha256, recording_version
from pocketpet_analysis.ppk2 import SAMPLE_CLOCK_VERSION
from pocketpet_analysis.trace import LogicProbe, MarkerTrace, sample_window_ms

EVIDENCE_VERSION = 3
Bounds = tuple[Fraction, Fraction]
# 1 MHz SPI, 6 us setup and 2 us hold. The two-byte command and the
# 162-byte, eight-row pixel packet have different wire times. Longer-than-
# expected assertions cannot establish which packet was sent.
COMMAND_MIN_MS = Fraction(24, 1000)
ROW_MIN_MS = Fraction(1304, 1000)
MIN_LOW_MS = Fraction(6, 1000)
MIN_PHASE_MS = Fraction(1000, 66)
MAX_PHASE_MS = Fraction(1000, 57)
PACKETS_PER_FRAME = 168 // 8


def check_cached_evidence(capture: dict) -> dict:
    evidence = capture.get("lcd_scs_evidence")
    clock = capture.get("sample_clock")
    if not (
        isinstance(evidence, dict)
        and type(evidence.get("version")) is int
        and evidence["version"] in (2, EVIDENCE_VERSION)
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


@dataclass
class JointEdges:
    scs: LogicProbe
    transfer: LogicProbe
    _hashes: dict[Bounds, str] = field(default_factory=dict, init=False)

    @property
    def bounds(self) -> Bounds:
        return self.scs.start_ms, self.scs.end_ms

    def hash_over(self, bounds: Bounds) -> str:
        """Hash both levels on [start, end), retaining the analyzer's clock origin."""
        if bounds not in self._hashes:
            start, end = bounds
            edges = hashlib.sha256()
            for probe in (self.scs, self.transfer):
                probe.check_coverage(start, end)
                edges.update(f"{probe.name}\n".encode())
                for i in range(bisect_right(probe.falls, start), bisect_left(probe.rises, end)):
                    rise, fall = max(start, probe.rises[i]), min(end, probe.falls[i])
                    edges.update(f"{rise} {fall}\n".encode())
            self._hashes[bounds] = edges.hexdigest()
        return self._hashes[bounds]


def source_evidence(path: Path, scs: LogicProbe, transfer: LogicProbe, capture: dict) -> dict:
    recording = JointEdges(scs, transfer)
    return {
        "version": EVIDENCE_VERSION,
        "sha256": file_sha256(path),
        "source_edges_sha256": recording.hash_over(recording.bounds),
        "source_bounds_ms": [str(t) for t in recording.bounds],
        "window_edges_sha256": recording.hash_over(sample_window_ms(capture)),
        "samples_sha256": capture["samples_sha256"],
    }


def read_originals(paths: Sequence[Path], runs: list[dict]) -> dict[str, JointEdges]:
    if not paths:
        return {}
    expected = {
        check_cached_evidence(run["capture"])["sha256"]
        for run in runs
        if "lcd_scs_evidence" in run["capture"] and "lcd_scs" in run["event_counts"]
    }
    originals = {}
    for path in paths:
        before = recording_version(path)
        digest = file_sha256(path)
        if digest in expected and digest not in originals:
            originals[digest] = JointEdges(*_read_edges(path))
        if recording_version(path) != before:
            raise ValueError("LCD_SCS source changed while checking the original edge CSV")
    if not originals:
        raise ValueError(
            "no --lcd-scs-source file matches an original edge CSV hash in these summaries"
        )
    return originals


@dataclass
class _ScopeWindow:
    run_id: str
    measured: Bounds
    coverage: Bounds
    source_hash: str
    ranges: dict[Bounds, str]
    original: JointEdges | None

    def hash_over(self, bounds: Bounds) -> str | None:
        if self.original is not None:
            return self.original.hash_over(bounds)
        return self.ranges.get(bounds)


def _scope_window(run: dict, originals: dict[str, JointEdges]) -> _ScopeWindow:
    capture = run["capture"]
    evidence = check_cached_evidence(capture)
    if evidence["version"] == 2 and run["event_counts"]["pixel_write"]:
        raise ValueError(
            "summarize the original PPK2 capture again to verify sampled D6 frame bounds"
        )
    measured = sample_window_ms(capture)
    source_hash = evidence["source_edges_sha256"]
    original = originals.get(evidence["sha256"])
    ranges = {}
    source = measured  # Version 2 proves coverage of at least the measured interval.
    if evidence["version"] == EVIDENCE_VERSION:
        try:
            bounds = evidence["source_bounds_ms"]
            if not isinstance(bounds, list) or not all(isinstance(t, str) for t in bounds):
                raise ValueError
            start, end = map(Fraction, bounds)
            window_hash = evidence["window_edges_sha256"]
            if not (
                start <= measured[0] < measured[1] <= end
                and isinstance(window_hash, str)
                and re.fullmatch("[0-9a-f]{64}", window_hash)
                and ((start, end) != measured or source_hash == window_hash)
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError, ZeroDivisionError) as error:
            raise ValueError(
                "summarize the original capture again to verify LCD_SCS evidence"
            ) from error
        source = start, end
        ranges.update({source: source_hash, measured: window_hash})
    if original is not None:
        original.scs.check_coverage(*measured)
        if evidence["version"] == EVIDENCE_VERSION and original.bounds != source:
            raise ValueError("LCD_SCS source bounds disagree with its original edge CSV")
        source = original.bounds
        ranges[source] = source_hash
        if any(original.hash_over(bounds) != digest for bounds, digest in ranges.items()):
            raise ValueError("cached LCD_SCS waveform disagrees with its original edge CSV")
    return _ScopeWindow(run["run_id"], measured, source, source_hash, ranges, original)


def _source_difference(left: _ScopeWindow, right: _ScopeWindow) -> bool | None:
    # Different hashes only prove different acquisitions over the same observed interval.
    # A longer export may contain additional real commands outside the shorter view.
    common = max(left.coverage[0], right.coverage[0]), min(left.coverage[1], right.coverage[1])
    # Start with the entire intersection. Equal levels there cannot distinguish
    # the views. If its hash is unavailable, a difference on a smaller span suffices.
    for bounds in (common, left.measured, right.measured):
        if common[0] <= bounds[0] < bounds[1] <= common[1]:
            left_hash, right_hash = left.hash_over(bounds), right.hash_over(bounds)
            if left_hash is not None and right_hash is not None:
                if left_hash != right_hash:
                    return True
                if bounds == common:
                    return False
    return None


def check_independent_windows(runs: list[dict], originals: dict[str, JointEdges]) -> list[str]:
    """Check overlapping analyzer coverage within one matched transfer-charge condition."""
    windows = [
        _scope_window(run, originals)
        for run in runs
        if run["metadata"]["board_rev"].casefold() == "compact-reva"
        and "lcd_scs" in run["event_counts"]
    ]
    windows.sort(key=lambda item: item.measured[0])
    warnings = []
    for i, left in enumerate(windows):
        for j in range(i + 1, len(windows)):
            right = windows[j]
            if right.measured[0] >= left.measured[1]:
                break
            pair = f"{left.run_id!r} and {right.run_id!r}"
            if left.source_hash == right.source_hash:
                raise ValueError(f"overlapping or reused LCD_SCS analyzer window in {pair}")
            different = _source_difference(left, right)
            if different:
                continue
            message = (
                f"overlapping LCD_SCS windows in {pair} lack distinguishable acquisition evidence. "
            )
            if different is False:
                message += (
                    "The joint waveforms agree throughout their shared coverage. "
                    "Summarize from independently distinguishable original recordings."
                )
            else:
                message += "Supply the hash-matched original joint edge CSVs with --lcd-scs-source."
            if runs[0]["metadata"]["phase"] == "formal-frozen":
                raise ValueError(message)
            if not warnings:
                warnings.append(message)
    return warnings


def load(
    raw: dict, directory: Path, versions: dict
) -> tuple[LogicProbe, LogicProbe | None, Path | None]:
    if not isinstance(raw, dict) or "edge_csv" not in raw:
        return LogicProbe.parse("lcd_scs", raw), None, None
    if raw.keys() != {"edge_csv"} or not isinstance(raw["edge_csv"], str) or not raw["edge_csv"]:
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


def _check_waveform(
    scs: LogicProbe, start: Fraction, end: Fraction, trace: MarkerTrace | None
) -> bool:
    """Reject impossible transactions. Return False when a crop cannot prove coverage."""
    scs.check_coverage(start, end)
    commands, packets = [], []
    complete = True
    previous_fall = None
    for rise, fall in zip(scs.rises, scs.falls, strict=True):
        if fall <= start - MAX_PHASE_MS or rise >= end + MAX_PHASE_MS:
            continue
        width = fall - rise
        clipped = rise == scs.start_ms or fall == scs.end_ms
        inside = rise < end and fall > start
        if inside and previous_fall is not None and rise - previous_fall < MIN_LOW_MS:
            raise ValueError("LCD_SCS low time is too short for separate transactions")
        previous_fall = fall
        if clipped and width <= 2 * ROW_MIN_MS:
            complete &= not inside
            continue
        if COMMAND_MIN_MS <= width <= 2 * COMMAND_MIN_MS:
            commands.append(rise)
        elif inside:
            if not ROW_MIN_MS <= width <= 2 * ROW_MIN_MS:
                raise ValueError("LCD_SCS pulse width cannot verify a command or eight-row packet")
            if rise < start or fall > end:
                complete = False
            packets.append((rise, fall))

    # The cadence belongs to short COM commands. A stream of pixel packets
    # cannot fill a missing polarity change, even when the bus looks busy.
    visible_commands = [t for t in commands if start <= t < end]
    if any(b - a > MAX_PHASE_MS for a, b in pairwise([start, *visible_commands, end])):
        raise ValueError("LCD_SCS is missing serial maintenance during the shown window")
    witnessed_phase = False
    for a, b in pairwise(commands):
        if a < end and b > start:
            if not MIN_PHASE_MS <= b - a <= MAX_PHASE_MS:
                raise ValueError("LCD_SCS command spacing cannot verify the shown COM cadence")
            witnessed_phase = True
    if not witnessed_phase or not complete or trace is None:
        return False

    # Every completed D6 frame encloses 21 eight-row packets. A retained
    # image can have zero frames, but it cannot have unmarked row traffic.
    pixel = next(ch for ch, name in trace.markers.events.items() if name == "pixel_write")
    if (trace.keys[0] | trace.keys[-1]) & (1 << pixel):
        return False
    if len(packets) != PACKETS_PER_FRAME * len(trace.pixel_frame_lows):
        return False
    for i, (previous_low, next_low) in enumerate(trace.pixel_frame_lows):
        first = packets[i * PACKETS_PER_FRAME][0]
        last = packets[(i + 1) * PACKETS_PER_FRAME - 1][1]
        # SCS is high at a packet's rise and low at its exclusive fall.
        # Both D6 low samples must lie outside the packet train.
        if first <= previous_low or last > next_low:
            return False
    return True


def verified_transfers(
    scs: LogicProbe,
    transfer: LogicProbe | None,
    trace: MarkerTrace | None,
    start: Fraction,
    end: Fraction,
    matches: bool,
) -> list[tuple[Fraction, Fraction]]:
    if not _check_waveform(scs, start, end, trace) or not matches or transfer is None:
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
