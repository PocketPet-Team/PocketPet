"""Check the compact revA SPI select and D4 on a common logic-analyzer clock."""

import csv
import hashlib
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from itertools import pairwise
from pathlib import Path

from pocketpet_analysis.capture_identity import file_sha256, recording_version
from pocketpet_analysis.ppk2 import SAMPLE_CLOCK_VERSION
from pocketpet_analysis.trace import LogicProbe, MarkerTrace, sample_window_ms

EVIDENCE_VERSION = 2
# 1 MHz SPI, 6 us setup and 2 us hold. The two-byte command and the
# 162-byte, eight-row pixel packet have different wire times. Longer-than-
# expected assertions cannot establish which packet was sent.
COMMAND_MIN_MS = Fraction(24, 1000)
ROW_MIN_MS = Fraction(1304, 1000)
MIN_LOW_MS = Fraction(6, 1000)
MIN_PHASE_MS = Fraction(1000, 66)
MAX_PHASE_MS = Fraction(1000, 57)
PACKETS_PER_FRAME = 168 // 8


def check_cached_evidence(capture: dict) -> None:
    evidence = capture.get("lcd_scs_evidence")
    clock = capture.get("sample_clock")
    if not (
        isinstance(evidence, dict)
        and evidence.get("version") == EVIDENCE_VERSION
        and all(
            isinstance(evidence.get(key), str) and re.fullmatch("[0-9a-f]{64}", evidence[key])
            for key in ("sha256", "source_edges_sha256", "samples_sha256")
        )
        and evidence["samples_sha256"] == capture.get("samples_sha256")
        and isinstance(clock, dict)
        and clock.get("version") == SAMPLE_CLOCK_VERSION
    ):
        raise ValueError("summarize the original capture again to verify LCD_SCS evidence")


def source_evidence(path: Path, scs: LogicProbe, transfer: LogicProbe, samples_sha256: str) -> dict:
    # The same transitions can be exported with different low padding or CSV formatting.
    edges = hashlib.sha256()
    for probe in (scs, transfer):
        edges.update(f"{probe.name}\n".encode())
        for rise, fall in zip(probe.rises, probe.falls, strict=True):
            edges.update(f"{rise} {fall}\n".encode())
    return {
        "version": EVIDENCE_VERSION,
        "sha256": file_sha256(path),
        "source_edges_sha256": edges.hexdigest(),
        "samples_sha256": samples_sha256,
    }


def check_independent_windows(runs: list[dict]) -> None:
    """A shared analyzer acquisition can corroborate disjoint intervals on its original clock."""
    windows = defaultdict(list)
    for run in runs:
        if run["metadata"]["board_rev"].casefold() != "compact-reva" or (
            "lcd_scs" not in run["event_counts"]
        ):
            continue
        capture = run["capture"]
        check_cached_evidence(capture)
        start, end = sample_window_ms(capture)
        source = capture["lcd_scs_evidence"]["source_edges_sha256"]
        windows[source].append((start, end, run["run_id"]))
    for intervals in windows.values():
        for (_, end, previous), (start, _, current) in pairwise(sorted(intervals)):
            if start < end:
                raise ValueError(
                    f"overlapping or reused LCD_SCS analyzer window in {previous!r} and {current!r}"
                )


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
    starts, ends = trace.edges["pixel_write", "rise"], trace.edges["pixel_write", "fall"]
    if len(packets) != PACKETS_PER_FRAME * len(starts):
        return False
    for i, (rise, fall) in enumerate(zip(starts, ends, strict=True)):
        first = packets[i * PACKETS_PER_FRAME][0]
        last = packets[(i + 1) * PACKETS_PER_FRAME - 1][1]
        if first < Decimal(str(rise)) or last > Decimal(str(fall)):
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
