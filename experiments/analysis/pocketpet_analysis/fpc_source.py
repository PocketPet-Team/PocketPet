"""Fingerprint five simultaneous analyzer channels on the instrument's own clock."""

import csv
import hashlib
import json
from collections import deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from itertools import pairwise
from pathlib import Path

from pocketpet_analysis.capture_identity import recording_version

HEADER = ["time_ms", "fpc_scs", "fpc_sclk", "fpc_si", "fpc_disp", "transfer"]
Bounds = tuple[Fraction, Fraction]


class MissingEvidence(ValueError):
    """The observation cannot decide whether the feedback was delivered."""


def rows(path: Path, rate: int) -> Iterator[tuple[Decimal, tuple[int, ...]]]:
    if type(rate) is not int or rate < 20_000_000:
        raise MissingEvidence("FPC acquisition needs at least 20 MS/s on simultaneous channels")
    tick = Decimal(1000) / rate
    first = last = previous = None
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        if next(reader, None) != HEADER:
            raise MissingEvidence(
                "need simultaneous raw FPC SCS/SCLK/SI/DISP and transfer channels"
            )
        for row in reader:
            if len(row) != 6 or any(v not in ("0", "1") for v in row[1:]):
                raise MissingEvidence("unresolved level in FPC edge CSV")
            try:
                t = Decimal(row[0])
            except InvalidOperation as exc:
                raise ValueError("invalid FPC timestamp") from exc
            if not t.is_finite() or (last is not None and t <= last):
                raise ValueError("FPC timestamps must be finite and strictly increasing")
            levels = tuple(map(int, row[1:]))
            if last is not None and levels != previous and t - last < tick:
                raise MissingEvidence("FPC edges closer than the declared analyzer sample period")
            if first is None:
                first = t
            yield t, levels
            last, previous = t, levels
    if first is None or first == last:
        raise MissingEvidence("FPC CSV needs initial levels and a final exclusive timestamp")


def offset_ms(value: object) -> Fraction:
    try:
        return Fraction(Decimal(str(value)))
    except (ValueError, InvalidOperation, OverflowError) as error:
        raise ValueError("ppk2_offset_ms needs a finite decimal in milliseconds") from error


def shift(bounds: Bounds, delta: Fraction) -> Bounds:
    return bounds[0] + delta, bounds[1] + delta


def evidence_digest(evidence: dict) -> str:
    return hashlib.sha256(
        json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def transfer_spans(falls: Iterable[Fraction], measured: Bounds) -> list[Bounds]:
    return [(a, b) for a, b in pairwise(falls) if a < measured[1] and measured[0] < b]


@dataclass
class EdgeFile:
    path: Path
    rate: int
    bounds: Bounds
    hashes: dict[Bounds, str] = field(default_factory=dict, init=False)
    falls: list[Fraction] = field(default_factory=list, init=False)
    version: tuple = field(init=False)

    def __post_init__(self):
        self.version = recording_version(self.path)

    def fingerprint(self, ranges: Iterable[Bounds]) -> None:
        """Hash the level and exact duration of every plateau in each half-open interval."""
        pending = deque(sorted(set(ranges) - self.hashes.keys()))
        if recording_version(self.path) != self.version:
            raise ValueError("FPC original changed during analysis")
        if not pending:
            return
        if any(not self.bounds[0] <= a < b <= self.bounds[1] for a, b in pending):
            raise ValueError("FPC fingerprint interval exceeds the original acquisition")
        active = {}

        def plateau(start: Fraction, end: Fraction, levels: bytes):
            while pending and pending[0][0] < end:
                active[pending.popleft()] = hashlib.sha256()
            for bounds in list(active):
                a, b = bounds
                duration = min(end, b) - max(start, a)
                active[bounds].update(f"{duration} ".encode() + levels + b"\n")
                if b <= end:
                    self.hashes[bounds] = active.pop(bounds).hexdigest()

        first = last = onset = None
        previous = None
        falls = []
        for stamp, state in rows(self.path, self.rate):
            last = stamp
            if state != previous:
                t = Fraction(stamp)
                if onset is not None:
                    plateau(onset, t, bytes(previous))
                    if previous[4] and not state[4] and t < self.bounds[1]:
                        falls.append(t)
                else:
                    first = t
                onset, previous = t, state
        if (first, Fraction(last)) != self.bounds:
            raise ValueError("FPC coverage changed since reading the original edge CSV")
        if onset < last:
            plateau(onset, Fraction(last), bytes(previous))
        if recording_version(self.path) != self.version:
            raise ValueError("FPC original changed during analysis")
        self.falls = falls

    def hash_over(self, bounds: Bounds) -> str:
        self.fingerprint([bounds])
        return self.hashes[bounds]
