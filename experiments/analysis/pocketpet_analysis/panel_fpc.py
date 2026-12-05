"""Decode the sampled panel inputs on a modified 3502-R1 carrier's FPC."""

import hashlib
import json
import re
from bisect import bisect_left, bisect_right
from contextlib import closing
from dataclasses import dataclass, replace
from decimal import Decimal
from fractions import Fraction
from itertools import pairwise
from pathlib import Path

import numpy as np

from pocketpet_analysis import fpc_source
from pocketpet_analysis.capture_identity import file_sha256, recording_version, source_evidence
from pocketpet_analysis.fpc_source import MissingEvidence
from pocketpet_analysis.ppk2 import read_capture
from pocketpet_analysis.trace import LogicProbe, clock_value, sample_window_ms

MIN_PHASE = Fraction(1000, 66)
MAX_PHASE = Fraction(1000, 57)
MIN_COMMAND_MS = Fraction(28, 1000)
VERSION = 2
SCOPE_VERSION = 5
PINS = {"fpc_sclk": 1, "fpc_si": 2, "fpc_scs": 3, "fpc_disp": 5}


def tp11_observation(probe: LogicProbe | None, start: Fraction, end: Fraction) -> dict | None:
    """Retain known TP11 levels within the charge window, including partial observations."""
    if probe is None:
        return None
    lo, hi = max(start, probe.start_ms), min(end, probe.end_ms)
    return {
        "coverage_ms": [str(probe.start_ms), str(probe.end_ms)],
        "longest_low_ms": str(probe.longest_low_ms(lo, hi)) if lo < hi else None,
    }


def check_tp11(observation: dict | None, window: tuple[Fraction, Fraction]) -> None:
    if observation is None:
        return
    start, end = map(Fraction, observation["coverage_ms"])
    overlap = max(start, window[0]) < min(end, window[1])
    low = observation["longest_low_ms"]
    if start >= end or (overlap and Fraction(low) != 0) or (not overlap and low is not None):
        raise ValueError("TP11 contradicts the shown FPC window")


def check_setup(setup: dict, board_id: str, carrier_id: str, rate: int) -> None:
    if not (
        isinstance(setup, dict)
        and setup.get("board_id") == board_id
        and setup.get("carrier_id") == carrier_id
        and setup.get("carrier_rev") == "3502-R1"
        and setup.get("panel_part") == "LS013B7DH05"
        and setup.get("fpc_pins") == PINS
        and setup.get("sample_rate_hz") == rate
    ):
        raise ValueError("FPC setup does not match the board, carrier, probe pins or sample rate")
    vdd = setup.get("vdd_v")
    threshold = setup.get("threshold_v")
    if (
        type(vdd) not in (int, float)
        or type(threshold) not in (int, float)
        or not (2.7 <= vdd <= 3.3 and 0 < threshold < vdd)
    ):
        raise ValueError("record the measured FPC VDD and analyzer threshold")


def setup_evidence(
    path: Path, board_id: str, carrier_id: str, rate: int, acquisition: Path
) -> dict:
    """Bind the physical probe setup and its bench artifact to this installation."""
    data = path.read_bytes()
    setup = json.loads(data)
    check_setup(setup, board_id, carrier_id, rate)
    if not isinstance(setup.get("probe_record"), str) or not setup["probe_record"].strip():
        raise MissingEvidence("FPC setup needs its probe-placement or continuity record")
    record = path.parent / setup["probe_record"]
    before = recording_version(record)
    if (
        not record.is_file()
        or record.stat().st_size == 0
        or record.samefile(acquisition)
        or record.samefile(path)
    ):
        raise ValueError("FPC setup needs its separate probe-placement or continuity record")
    digest = file_sha256(record)
    if recording_version(record) != before:
        raise ValueError("probe record changed while checking the FPC setup")
    return {
        "sha256": hashlib.sha256(data).hexdigest(),
        "probe_sha256": digest,
        "carrier_rev": "3502-R1",
        "panel_part": "LS013B7DH05",
        "fpc_pins": PINS.copy(),
        "vdd_v": setup["vdd_v"],
        "threshold_v": setup["threshold_v"],
        "board_id": board_id,
        "carrier_id": carrier_id,
        "sample_rate_hz": rate,
    }


@dataclass
class Packet:
    rise: Fraction
    fall: Fraction
    m1_at: Fraction
    mode: int
    first_row: int
    error: str


class Transfer:
    """Keep one transaction's wire bytes and sampled timing extrema."""

    def __init__(self, start: Decimal, clipped: bool):
        self.start = start
        self.clipped = clipped
        self.data = bytearray()
        self.bits = 0
        self.first_clock = self.last_clock = self.m1_at = start
        self.min_half = Decimal("Infinity")
        self.max_half = Decimal(0)
        self.error = ""
        self.last_si = None
        self.last_rise = None

    def data_change(self, stamp: Decimal, tick: Decimal):
        if self.last_rise is not None and stamp - self.last_rise - tick < Decimal(".00035"):
            self.error = "FPC SI violates hold around rising SCLK"
        self.last_si = stamp

    def clock(self, stamp: Decimal, rising: bool, si: int, tick: Decimal):
        if self.bits:
            half = stamp - self.last_clock
            self.min_half = min(self.min_half, half)
            self.max_half = max(self.max_half, half)
        else:
            self.first_clock = stamp
        self.last_clock = stamp
        if rising:
            if self.last_si is not None and stamp - self.last_si - tick < Decimal(".00025"):
                self.error = "FPC SI violates setup around rising SCLK"
            self.last_rise = stamp
            if self.bits == 1:
                self.m1_at = stamp
            if self.bits < 1296:
                if self.bits % 8 == 0:
                    self.data.append(0)
                self.data[-1] |= si << (self.bits % 8)
            self.bits += 1

    def finish(self, end: Decimal, tick: Decimal, clk: int, clipped: bool = False) -> Packet:
        mode = self.data[0] if self.data else -1
        row = 0
        error = self.error
        if self.clipped or clipped:
            error = "clipped SCS transaction"
        elif clk or self.bits not in (16, 1296):
            error = "incomplete 16-clock command or 1296-clock row packet"
        elif (
            self.first_clock - self.start < Decimal(".006") - tick
            or end - self.last_clock < Decimal(".006") - tick
        ):
            error = "SCS violates the target's 6 us setup or hold"
        elif end - self.start < Decimal(self.bits + 12) / 1000 - tick:
            error = "SCS is too short for the observed 1 MHz packet"
        elif self.min_half < Decimal(".0005") - tick or self.max_half > Decimal(".0005") + tick:
            error = "sampled SCLK does not resolve the target's 1 MHz clock"
        elif abs(
            (self.last_clock - self.first_clock) - (Decimal(self.bits) - Decimal(".5")) / 1000
        ) > (tick + Decimal(self.bits) * Decimal(".000005")):
            error = "FPC burst frequency disagrees with the 1 MHz target"
        elif self.bits == 16:
            if mode not in (0, 2, 4, 6) or self.data[1] != 0:
                error = "wrong maintenance/CLEAR mode or trailer"
        else:
            row = self.data[1]
            if (
                mode not in (1, 3)
                or not 1 <= row <= 161
                or (row - 1) % 8
                or self.data[-1]
                or any(self.data[1 + 20 * i] != row + i or self.data[20 + 20 * i] for i in range(8))
            ):
                error = "invalid eight-row write, row address or trailer"
        return Packet(
            Fraction(self.start),
            Fraction(end),
            Fraction(self.m1_at),
            mode,
            row,
            error,
        )


@dataclass
class Recording:
    scs: LogicProbe
    transfer: LogicProbe
    disp: LogicProbe
    idle_high: LogicProbe
    packets: list[Packet]
    sample_rate_hz: int

    def aligned(self, offset: Fraction) -> "Recording":
        if not offset:
            return self

        def moved(probe):
            return LogicProbe(
                probe.name,
                probe.start_ms + offset,
                probe.end_ms + offset,
                [t + offset for t in probe.rises],
                [t + offset for t in probe.falls],
            )

        return Recording(
            moved(self.scs),
            moved(self.transfer),
            moved(self.disp),
            moved(self.idle_high),
            [
                replace(p, rise=p.rise + offset, fall=p.fall + offset, m1_at=p.m1_at + offset)
                for p in self.packets
            ],
            self.sample_rate_hz,
        )

    def check_idle(self, start: Fraction, end: Fraction) -> None:
        if self.idle_high.high_during(start, end):
            raise ValueError("FPC SI or SCLK high while SCS is low in the shown phase")

    def qualify(self, start: Fraction, end: Fraction) -> dict:
        self.check_idle(start, end)
        if start < self.disp.start_ms or end > self.disp.end_ms:
            a, b = max(start, self.disp.start_ms), min(end, self.disp.end_ms)
            if a < b and self.disp.longest_low_ms(a, b):
                raise ValueError("FPC DISP went low in the selected window")
            raise MissingEvidence("FPC recording does not cover the selected window")
        idx = bisect_right(self.disp.rises, start) - 1
        if idx < 0 or self.disp.falls[idx] < end:
            raise ValueError("FPC DISP went low in the selected window")
        shown = self.disp.rises[idx], self.disp.falls[idx]
        # Two phases of preroll can establish the level before the opening transition.
        window = [
            p
            for p in self.packets
            if p.fall >= start - 3 * MAX_PHASE
            and p.rise <= end + 2 * MAX_PHASE
            and p.rise < shown[1]
            and p.fall > shown[0]
        ]
        for p in window:
            if p.rise < end and p.fall > start:
                if p.error.startswith("clipped"):
                    raise MissingEvidence(p.error)
                if p.error or p.mode in (4, 6):
                    raise ValueError(p.error or "CLEAR during the shown measurement")
        changes = []
        for i, (a, b) in enumerate(pairwise(window), 1):
            if (
                not (a.error or b.error)
                and b.mode in (0, 2)
                and a.mode in (0, 1, 2, 3)
                and (a.mode ^ b.mode) & 2
            ):
                changes.append(i)
        before = [i for i in changes if window[i].m1_at <= start]
        after = [i for i in changes if window[i].m1_at >= end]
        tick = Fraction(1000, self.sample_rate_hz)
        if not before or not after:
            # A fully observed phase longer than the deadline already disproves the feedback.
            inside = [window[i].m1_at for i in changes if start < window[i].m1_at < end]
            if any(b - a - tick > MAX_PHASE for a, b in pairwise([start, *inside, end])):
                raise ValueError("FPC M1 did not alternate throughout the selected window")
            raise MissingEvidence("record alternating FPC M1 before and after the selected window")
        lo, hi = before[-1], after[0]
        selected = window[lo - 1 : hi + 1]
        self.check_idle(window[lo].rise, window[hi].fall)
        if selected[0].rise < shown[0] or selected[-1].fall > shown[1]:
            raise MissingEvidence("FPC DISP does not cover the bracketing commands")
        retries = 0
        repeated = False
        for previous, packet in pairwise(selected):
            if previous.error or packet.error or packet.mode in (4, 6):
                raise ValueError(
                    previous.error or packet.error or "unexpected CLEAR in the shown phase"
                )
            if packet.rise - previous.fall < Fraction(6, 1000) - tick:
                raise ValueError("FPC SCS low time is too short between transactions")
            same = (previous.mode & 2) == (packet.mode & 2)
            if packet.first_row and not same:
                raise ValueError("FPC row write changes M1 outside a polarity command")
            if packet.mode in (0, 2) and same:
                if previous.mode != packet.mode or repeated:
                    raise ValueError("unexpected repeated FPC M1 maintenance command")
                repeated = True
                retries += 1
            else:
                repeated = False
        times = [window[i].m1_at for i in changes if lo <= i <= hi]
        phases = [b - a for a, b in pairwise(times)]
        shortest, longest = min(phases), max(phases)
        if shortest + tick < MIN_PHASE or longest - tick > MAX_PHASE:
            raise ValueError("decoded FPC M1 phase outside 57–66 changes per second")
        if shortest - tick < MIN_PHASE or longest + tick > MAX_PHASE:
            raise MissingEvidence("phase at the FPC acquisition's resolution limit")
        return {
            "disp_high_ms": list(map(str, shown)),
            "first_change_ms": str(times[0]),
            "last_change_ms": str(times[-1]),
            "phase_count": len(phases),
            "min_phase_ms": str(shortest),
            "max_phase_ms": str(longest),
            "same_m1_retries": retries,
            "decoded_packets": len(selected),
        }


def read(path: Path, sample_rate_hz: int) -> Recording:
    first = last = None
    previous = (0, 0, 0, 0, 0, 0)
    opened, highs = {}, {0: [], 3: [], 4: [], 5: []}
    packets = []
    active = None
    for stamp, raw in fpc_source.rows(path, sample_rate_hz):
        scs, clk, si, _, _ = raw
        # The instrument reports simultaneous levels. A clock or data line
        # that goes low on the same sample as deselection has no idle-high span.
        levels = (*raw, int(not scs and (clk or si)))
        initial = first is None
        if initial:
            first = stamp
            tick = Decimal(1000) / sample_rate_hz
        for ch in highs:
            if levels[ch] and not previous[ch]:
                opened[ch] = stamp
            elif previous[ch] and not levels[ch]:
                highs[ch].append((opened.pop(ch), stamp))
        if scs and not previous[0]:
            active = Transfer(stamp, initial)
            if clk or previous[1]:
                active.error = "SCLK not idle at SCS assertion"
        if active is not None and si != previous[2]:
            active.data_change(stamp, tick)
        if active is not None and clk != previous[1]:
            active.clock(stamp, bool(clk), si, tick)
        if active is not None and not scs:
            packets.append(active.finish(stamp, tick, clk))
            active = None
        previous, last = levels, stamp
    if active is not None:
        packets.append(active.finish(last, tick, previous[1], clipped=True))
    for ch, rise in opened.items():
        if rise < last:
            highs[ch].append((rise, last))

    def probe(ch, name):
        return LogicProbe(
            name,
            Fraction(first),
            Fraction(last),
            [Fraction(a) for a, _ in highs[ch]],
            [Fraction(b) for _, b in highs[ch]],
        )

    return Recording(
        probe(0, "lcd_scs"),
        probe(4, "transfer"),
        probe(3, "panel_disp"),
        probe(5, "idle_high"),
        packets,
        sample_rate_hz,
    )


def synchronize(
    recording: Recording, reference: Path, export: Path, capture: dict, markers
) -> dict:
    """Match shared digital points and complete pulses on the full PPK2 clock, including preroll."""
    if reference.suffix.lower() != ".csv":
        raise MissingEvidence("supply the original PPK2 sync CSV with pre/post transfer markers")
    source = source_evidence(reference, export, capture, markers.used_mask)
    if (
        capture.get("source_check") in ("original-csv", "verified-csv-window")
        and source["source_sha256"] != capture["source_sha256"]
    ):
        raise ValueError(
            "FPC sync CSV and declared PPK2 source_recording are different acquisitions"
        )
    ref = recording.transfer
    reader = read_capture(reference, retain_timestamps=True)
    src_first, src_last, steps = reader.timestamp_steps()
    period = clock_value(capture, "sample_period_s", "period_s") * 1000
    if any(abs(Fraction(step) - period) > (1 + period) / 1_000_000 for step in steps):
        raise MissingEvidence(
            "FPC synchronization needs a continuous PPK2 reference on the export grid"
        )
    bit = next(1 << ch for ch, name in markers.events.items() if name == "transfer")
    count = 0
    previous = None
    first = last = None
    with closing(reader):
        for chunk in reader:
            if chunk.high is None:
                raise MissingEvidence("PPK2 sync CSV lacks its physical transfer channel")
            stamps = chunk.timestamp_text
            a = bisect_left(stamps, ref.start_ms, key=Decimal)
            b = bisect_left(stamps, ref.end_ms, lo=a, key=Decimal)
            if a == b:
                continue
            t = stamps[a:b]
            if first is None:
                first = Fraction(t[0])
            last = Fraction(t[-1])
            if np.any((chunk.mixed[a:b] | chunk.undriven[a:b]) & bit):
                raise MissingEvidence("unresolved PPK2 transfer synchronization reference")
            observed = (chunk.high[a:b] & bit) != 0
            levels = ref.levels_at(t)
            if not np.array_equal(observed, levels):
                raise ValueError("FPC transfer timing disagrees with its physical PPK2 reference")
            count += int(np.count_nonzero(observed[1:] != observed[:-1]))
            if previous is not None:
                count += int(previous != observed[0])
            previous = observed[-1]
    if first is None:
        raise MissingEvidence("FPC and PPK2 reference have no common observations")
    edges = sorted(t for t in (*ref.rises, *ref.falls) if first < t <= last)
    if count != len(edges):
        raise ValueError("analyzer transfer edge missing from the PPK2 sync reference")
    start, end = sample_window_ms(capture)
    prior = [b for a, b in zip(ref.rises, ref.falls, strict=True) if first < a < b <= start]
    later = [a for a, b in zip(ref.rises, ref.falls, strict=True) if end <= a < b <= last]
    if not prior or not later:
        raise MissingEvidence(
            "need resolved transfer sync pulses before and after the measured window"
        )
    return {
        "reference_sha256": source["source_sha256"],
        "file_sha256": file_sha256(reference),
        "source_bounds_ms": [str(src_first), str(src_last)],
        "before_ms": str(prior[-1]),
        "after_ms": str(later[0]),
        "matched_edges": count,
    }


def unverified(error: Exception) -> dict:
    reason = (
        f"required FPC input unavailable ({error.strerror})"
        if isinstance(error, OSError)
        else str(error)
    )
    return {"status": "unverified", "reason": reason}


def bind(
    glass: Recording,
    witness: dict,
    options: dict,
    manifest,
    directory: Path,
    capture: dict,
    scope: dict,
    versions: dict,
) -> dict:
    reference = manifest.source_recording
    if "sync_csv" in options:
        if not isinstance(options["sync_csv"], str) or not options["sync_csv"].strip():
            raise MissingEvidence("sync_csv needs the full PPK2 export path")
        supplied = directory / options["sync_csv"]
        if reference is not None and reference.suffix.lower() == ".csv":
            # The current-waveform fingerprint alone cannot detect changed GPIO
            # outside the export. Read D4 from the declared full CSV itself.
            if not supplied.samefile(reference) and file_sha256(supplied) != file_sha256(reference):
                raise ValueError("sync_csv disagrees with the declared full PPK2 CSV")
        else:
            reference = supplied
    if reference is None:
        raise MissingEvidence("missing full PPK2 CSV for FPC synchronization")
    versions.setdefault(reference, recording_version(reference))
    sync = synchronize(glass, reference, manifest.capture, capture, manifest.markers)
    carrier, board = options.get("carrier_id"), manifest.metadata.get("board_id")
    if not all(isinstance(label, str) and label.strip() for label in (carrier, board)):
        raise MissingEvidence("record the physical board_id and carrier_id")
    if not isinstance(options.get("setup_file"), str):
        raise MissingEvidence("record the installed carrier's FPC probe setup")
    path = directory / options["setup_file"]
    versions[path] = recording_version(path)
    setup = setup_evidence(
        path, board, carrier, glass.sample_rate_hz, directory / options["fpc_edge_csv"]
    )
    return witness | {
        "status": "qualified",
        "version": VERSION,
        "sample_rate_hz": glass.sample_rate_hz,
        "carrier_id": carrier,
        "board_id": board,
        "window_ms": list(map(str, sample_window_ms(capture))),
        "edge_sha256": scope["sha256"],
        "scope_evidence_sha256": fpc_source.evidence_digest(scope),
        "samples_sha256": capture["samples_sha256"],
        "markers_sha256": capture["markers_sha256"],
        "ppk2_source_sha256": capture.get("source_sha256"),
        "ppk2_export_sha256": capture["sha256"],
        "sync": sync,
        "setup": setup,
    }


def check_cached(run: dict) -> None:
    cap = run["capture"]
    proof = cap.get("panel_feedback", {})
    try:
        if proof.get("status") != "qualified":
            raise ValueError
        window = sample_window_ms(cap)
        check_tp11(proof["tp11"], window)
        scope = cap["lcd_scs_evidence"]
        sync = proof["sync"]
        lo, hi = map(Fraction, proof["disp_high_ms"])
        a, b = Fraction(proof["first_change_ms"]), Fraction(proof["last_change_ms"])
        shortest, longest = Fraction(proof["min_phase_ms"]), Fraction(proof["max_phase_ms"])
        n = proof["phase_count"]
        tick = Fraction(1000, proof["sample_rate_hz"])
        setup = proof["setup"]
        check_setup(
            setup, run["metadata"]["board_id"], proof["carrier_id"], proof["sample_rate_hz"]
        )
        scope_start, scope_end = map(Fraction, scope["source_bounds_ms"])
        sync_start, sync_last = map(Fraction, sync["source_bounds_ms"])
        if not (
            proof["version"] == VERSION
            and scope["version"] == SCOPE_VERSION
            and proof["scope_evidence_sha256"] == fpc_source.evidence_digest(scope)
            and scope["sample_rate_hz"] == proof["sample_rate_hz"]
            and proof["edge_sha256"] == scope["sha256"]
            and all(
                isinstance(d, str) and re.fullmatch("[0-9a-f]{64}", d)
                for d in (
                    proof["edge_sha256"],
                    sync["reference_sha256"],
                    sync["file_sha256"],
                    proof["markers_sha256"],
                    proof["samples_sha256"],
                )
            )
            and proof["samples_sha256"] == scope["samples_sha256"] == cap["samples_sha256"]
            and proof["markers_sha256"] == cap["markers_sha256"]
            and proof["ppk2_export_sha256"] == cap["sha256"]
            and re.fullmatch("[0-9a-f]{64}", cap["sha256"])
            and tuple(map(Fraction, proof["window_ms"])) == window
            and scope_start <= lo <= a <= window[0] < window[1] <= b <= hi <= scope_end
            and max(scope_start, sync_start) < Fraction(sync["before_ms"]) <= window[0]
            and window[1] <= Fraction(sync["after_ms"]) < min(scope_end, sync_last)
            and type(sync["matched_edges"]) is int
            and sync["matched_edges"] >= 4
            and type(n) is int
            and n >= 1
            and shortest * n <= b - a <= longest * n
            and type(proof["sample_rate_hz"]) is int
            and proof["sample_rate_hz"] >= 20_000_000
            and MIN_PHASE + tick <= shortest <= longest <= MAX_PHASE - tick
            and type(proof["decoded_packets"]) is int
            and proof["decoded_packets"] >= n + 2
            and type(proof["same_m1_retries"]) is int
            and 0 <= proof["same_m1_retries"] <= proof["decoded_packets"] - n - 2
            and isinstance(proof["carrier_id"], str)
            and proof["carrier_id"].strip()
            and isinstance(proof["board_id"], str)
            and proof["board_id"].strip()
            and proof["board_id"] == run["metadata"]["board_id"]
            and all(re.fullmatch("[0-9a-f]{64}", setup[k]) for k in ("sha256", "probe_sha256"))
            and proof["ppk2_source_sha256"] == cap.get("source_sha256")
            and (
                cap.get("source_check") not in ("original-csv", "verified-csv-window")
                or sync["reference_sha256"] == cap["source_sha256"]
            )
        ):
            raise ValueError
    except (
        AttributeError,
        KeyError,
        OverflowError,
        TypeError,
        ValueError,
        ZeroDivisionError,
    ) as exc:
        raise ValueError(
            "formal compact-revA feedback needs qualified FPC evidence for this PPK2 window. "
            "Summarize the original FPC and PPK2 captures"
        ) from exc
