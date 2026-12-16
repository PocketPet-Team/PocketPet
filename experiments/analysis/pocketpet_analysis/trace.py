"""Sparse marker transitions and charge at synchronized trial boundaries."""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Any

import numpy as np

from pocketpet_analysis.manifest import MarkerMap
from pocketpet_analysis.ppk2 import Chunk


def decimal_ms(stamp: float | str) -> Decimal:
    """Use the recorded decimal timestamps for inclusive deadline comparisons."""
    return Decimal(str(stamp))


def number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


def clock_value(capture: dict, field: str, precise_field: str) -> Fraction:
    """Read a capture bound or period, checking both stored representations."""
    value = number(capture.get(field), field)
    if "sample_clock" not in capture:
        return Fraction(str(value))
    try:
        exact = Decimal(capture["sample_clock"][precise_field])
    except (KeyError, TypeError, InvalidOperation) as error:
        raise ValueError("invalid decimal sample clock in capture summary") from error
    if not exact.is_finite() or float(exact) != value:
        raise ValueError("capture duration disagrees with stored sample clock")
    return Fraction(exact)


def sample_window_ms(capture: dict) -> tuple[Fraction, Fraction]:
    """Return the half-open interval covered by the recorded sample clock."""
    start = clock_value(capture, "first_sample_ms", "first_ms")
    last = clock_value(capture, "last_sample_ms", "last_ms")
    period = clock_value(capture, "sample_period_s", "period_s") * 1000
    if last < start or period <= 0:
        raise ValueError("invalid PPK2 sample window")
    return start, last + period


def records(section: dict, name: str) -> list[dict]:
    rows = section[name]
    if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"{name} needs a non-empty list of records")
    return rows


@dataclass
class LogicProbe:
    """A synchronized digital signal with observed bounds and half-open high intervals."""

    name: str
    start_ms: Fraction
    end_ms: Fraction
    rises: list[Fraction]
    falls: list[Fraction]

    @classmethod
    def parse(cls, name: str, raw: dict | None) -> LogicProbe:
        if not isinstance(raw, dict) or not isinstance(raw.get("high_ms"), list):
            raise ValueError(f"{name} needs observation bounds and a high_ms interval list")

        def edge(value: Any) -> Fraction:
            if type(value) not in (int, float, str):
                raise ValueError(f"{name} timestamps must be finite numbers")
            try:
                stamp = Decimal(str(value))
            except InvalidOperation as error:
                raise ValueError(f"invalid decimal {name} timestamp") from error
            if not stamp.is_finite():
                raise ValueError(f"{name} timestamps must be finite numbers")
            return Fraction(stamp)

        start, end = edge(raw.get("start_ms")), edge(raw.get("end_ms"))
        if end <= start:
            raise ValueError(f"{name} needs a positive observation duration")
        rises, falls = [], []
        for pair in raw["high_ms"]:
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError(f"each {name} interval needs a rise and a fall")
            rise, fall = map(edge, pair)
            if not (start <= rise < fall <= end) or (falls and rise < falls[-1]):
                raise ValueError(f"{name} intervals must be in bounds, ordered and disjoint")
            if falls and falls[-1] == rise:
                falls[-1] = fall
                continue
            rises.append(rise)
            falls.append(fall)
        return cls(name, start, end, rises, falls)

    def check_coverage(self, start: Fraction, end: Fraction) -> None:
        if start < self.start_ms or end > self.end_ms:
            raise ValueError(f"{self.name} observation must cover the entire PPK2 capture")

    def high_during(self, start: Fraction, end: Fraction) -> bool:
        return bisect_right(self.falls, start) < bisect_left(self.rises, end)

    def longest_low_ms(self, start: Fraction, end: Fraction) -> Fraction:
        """Include low intervals shorter than a single PPK2 sample."""
        self.check_coverage(start, end)
        last = start
        longest = Fraction(0)
        for i in range(bisect_right(self.falls, start), bisect_left(self.rises, end)):
            longest = max(longest, self.rises[i] - last)
            last = self.falls[i]
        return max(longest, end - last)

    def active_samples(self, times: np.ndarray, period_ms: Fraction) -> np.ndarray:
        first = decimal_ms(times[0])
        end = Fraction(decimal_ms(times[-1])) + period_ms
        self.check_coverage(first, end)
        active = np.zeros(len(times), dtype=bool)
        # [t, t + period) overlaps [rise, fall) iff rise - period < t < fall.
        # Only samples near a probe edge need an exact timestamp conversion.
        for i in range(bisect_right(self.falls, first), bisect_left(self.rises, end)):
            lo = bisect_right(times, self.rises[i] - period_ms, key=decimal_ms)
            hi = bisect_left(times, self.falls[i], lo=lo, key=decimal_ms)
            active[lo:hi] = True
        return active

    def levels_at(self, times: np.ndarray) -> np.ndarray:
        """Sample the digital level at each timestamp, including a rise and excluding a fall."""
        first, last = decimal_ms(times[0]), decimal_ms(times[-1])
        levels = np.zeros(len(times), dtype=bool)
        for i in range(bisect_right(self.falls, first), bisect_right(self.rises, last)):
            lo = bisect_left(times, self.rises[i], key=decimal_ms)
            hi = bisect_left(times, self.falls[i], lo=lo, key=decimal_ms)
            levels[lo:hi] = True
        return levels


class MarkerTrace:
    """Keep one entry per marker change, independent of sample and CSV chunk counts."""

    def __init__(self, markers: MarkerMap, observations: dict, *, all_markers: bool = False):
        self.markers = markers
        state_mask = sum(1 << ch for ch in markers.state_channels)
        self.mask = state_mask if "rq3" in observations else 0
        if "rq4" in observations or all_markers:
            self.mask = markers.used_mask
        if "responses" in observations:
            channels = {name: ch for ch, name in markers.events.items()}
            for row in records(observations["responses"], "trials"):
                if row["kind"] == "find":
                    self.mask |= state_mask
                for point in (row["request_ms"], row["response_ms"]):
                    if isinstance(point, dict) and point.get("marker") in channels:
                        self.mask |= 1 << channels[point["marker"]]
        self.times: list[float] = []
        self.keys: list[int] = []
        self.charge_uc: list[float] = []
        self.end_ms = 0.0
        self.last_ms = 0.0
        self.total_uc = 0.0
        self.edges: dict[tuple[str, str], list[float]] = defaultdict(list)
        # Each complete pixel frame has a sampled low immediately before
        # the first high and a sampled low immediately after the last high.
        self.pixel_frame_lows: list[tuple[Decimal, Decimal]] = []
        self._before_pixel_frame: Decimal | None = None
        self._last_stamp = None
        trials = records(observations["rq3"], "trials") if "rq3" in observations else []
        self.boundaries = sorted(
            {number(t[field], field) for t in trials for field in ("depart_ms", "return_ms")}
        )
        self.apart_charge_at: dict[float, float] = {}

    def observe(
        self,
        chunk: Chunk,
        key: np.ndarray,
        starts: np.ndarray,
        period_ms: float,
        *,
        clock_checked: bool = False,
    ) -> None:
        times = chunk.time_ms
        if not clock_checked:
            if self.times and not math.isclose(times[0], self.end_ms, rel_tol=0, abs_tol=1e-6):
                raise ValueError("trial analysis needs a continuous, uniformly sampled capture")
            if not np.allclose(np.diff(times), period_ms, rtol=1e-6, atol=1e-6):
                raise ValueError("trial analysis needs a continuous, uniformly sampled capture")
        if chunk.high is not None and np.any((chunk.mixed | chunk.undriven) & (self.mask & 0xFF)):
            raise ValueError(
                "trial analysis needs resolved levels on the channels used by the trial"
            )

        prefix = np.concatenate(([0.0], np.cumsum(chunk.current_ua))) * (period_ms / 1000)
        stamps = chunk.timestamp_text if chunk.timestamp_text is not None else times
        self.last_ms = float(times[-1])
        self.end_ms = self.last_ms + period_ms
        for i in np.flatnonzero(starts):
            stamp, new = float(times[i]), int(key[i]) & self.mask
            if self.keys:
                old = self.keys[-1]
                if new == old:
                    continue
                for ch, name in self.markers.events.items():
                    if (old ^ new) & (1 << ch):
                        edge = "rise" if new & (1 << ch) else "fall"
                        self.edges[name, edge].append(stamp)
                        if name == "pixel_write":
                            if edge == "rise":
                                prior = stamps[i - 1] if i else self._last_stamp
                                self._before_pixel_frame = decimal_ms(prior)
                            elif self._before_pixel_frame is not None:
                                self.pixel_frame_lows.append(
                                    (self._before_pixel_frame, decimal_ms(stamps[i]))
                                )
                                self._before_pixel_frame = None
            self.times.append(stamp)
            self.keys.append(new)
            self.charge_uc.append(self.total_uc + float(prefix[i]))

        # Clip the boundary sample when a phone timestamp falls between two PPK2 ticks.
        lo = bisect_left(self.boundaries, times[0])
        hi = bisect_right(self.boundaries, self.end_ms)
        for stamp in self.boundaries[lo:hi]:
            i = min(int(np.searchsorted(times, stamp, side="right")) - 1, len(times) - 1)
            partial = chunk.current_ua[i] * (stamp - times[i]) / 1000
            self.apart_charge_at[stamp] = self.total_uc + float(prefix[i] + partial)
        self.total_uc += float(prefix[-1])
        self._last_stamp = stamps[-1]

    def timestamp(self, value: Any, *, markers_allowed: bool = True) -> float:
        """Resolve an aligned timestamp or an explicitly identified, one-based edge."""
        if markers_allowed and isinstance(value, dict):
            name, edge, n = value["marker"], value["edge"], value["index"]
            if not isinstance(name, str) or edge not in ("rise", "fall") or type(n) is not int:
                raise ValueError("a marker reference needs a name, rise/fall and integer index")
            edges = self.edges.get((name, edge), [])
            if not 1 <= n <= len(edges):
                raise ValueError(f"no {name} {edge} edge at index {n}")
            return edges[n - 1]
        stamp = number(value, "timestamp")
        if not self.times[0] <= stamp < self.end_ms:
            raise ValueError(f"timestamp {stamp} is outside the capture")
        return stamp

    def state_at(self, stamp: float) -> str:
        return self.markers.state_of(self.keys[bisect_right(self.times, stamp) - 1])
