"""Streaming reader for CSV files exported by the nRF Connect Power Profiler (PPK2).

The export writes a header chosen from ``Timestamp(ms)``, ``Current(uA)``, ``D0-D7`` and
``D0,D1,...,D7``. Each logic channel is one character: ``0`` low, ``1`` high, ``X`` both levels
seen inside one averaged sample, ``-`` no valid reading. Samples whose current is NaN are left
out of the file, so timestamps can skip.
"""

from __future__ import annotations

import itertools
import warnings
from bisect import bisect_right
from collections import Counter
from collections.abc import Generator, Iterator
from dataclasses import dataclass
from decimal import Decimal, Inexact, InvalidOperation, localcontext
from pathlib import Path

import numpy as np

TIMESTAMP_COLUMN = "Timestamp(ms)"
CURRENT_COLUMN = "Current(uA)"
PACKED_COLUMN = "D0-D7"
CHANNEL_COLUMNS = [f"D{i}" for i in range(8)]
CHANNEL_COUNT = 8
DEFAULT_CHUNK_ROWS = 1_000_000
SAMPLE_CLOCK_VERSION = 1

_BIT_WEIGHTS = (1 << np.arange(CHANNEL_COUNT)).astype(np.uint8)


@dataclass(frozen=True)
class Chunk:
    """A run of consecutive samples. Bit ``n`` of each mask describes logic channel ``Dn``."""

    time_ms: np.ndarray
    current_ua: np.ndarray
    # ``high`` includes mixed samples so a marker pulse shorter than one averaged sample
    # is still seen. All three masks are None when the export has no logic columns.
    high: np.ndarray | None
    mixed: np.ndarray | None
    undriven: np.ndarray | None
    timestamp_text: np.ndarray | None = None

    def waveform_bytes(self) -> np.ndarray:
        """Interleave timestamp and current in a fixed byte order, independent of CSV layout."""
        values = np.column_stack((self.time_ms, self.current_ua)).astype("<f8", copy=False)
        values[values == 0] = 0  # Signed zeros describe the same sample.
        return values.view(np.uint8)

    def marker_bytes(self, mask: int) -> np.ndarray:
        """Encode low, high, mixed and undriven levels on the selected GPIOs per sample."""
        if self.high is None:
            raise ValueError("the CSV is missing logic columns for the declared marker channels")
        return np.column_stack((self.high, self.mixed, self.undriven)) & mask


def median_period_s(steps_ms: Counter[Decimal]) -> Decimal:
    """Find both middle ranks among the recorded decimal steps."""
    n = steps_ms.total()
    if n == 0:
        raise ValueError("cannot infer the sample period; set sample_period_s")
    steps = sorted(steps_ms)
    ends = list(itertools.accumulate(steps_ms[step] for step in steps))
    lo = steps[bisect_right(ends, (n - 1) // 2)]
    hi = steps[bisect_right(ends, n // 2)]
    with localcontext() as ctx:
        ctx.prec = max(
            ctx.prec,
            max(lo.adjusted(), hi.adjusted())
            - min(lo.as_tuple().exponent, hi.as_tuple().exponent)
            + 3,
        )
        return (lo + hi) / 2000


class CaptureReader(Iterator[Chunk]):
    """A streaming capture with access to the original decimal timestamps."""

    def __init__(self, path: Path, chunk_rows: int, *, retain_timestamps: bool = False):
        self.path = path
        self._chunks = _read_chunks(path, chunk_rows, retain_timestamps)

    def __next__(self) -> Chunk:
        return next(self._chunks)

    def close(self) -> None:
        self._chunks.close()

    def timestamp_steps(self) -> tuple[Decimal, Decimal, Counter[Decimal]]:
        """Read exact endpoints and count distinct spacings without retaining sample rows."""
        steps = Counter()
        first = last = None
        with self.path.open(encoding="utf-8-sig") as lines, localcontext() as ctx:
            ctx.traps[Inexact] = True
            header = lines.readline().strip().split(",")
            _column_layout(header, self.path)
            column = header.index(TIMESTAMP_COLUMN)
            for line in lines:
                row = line.partition("#")[0].strip()
                if not row:
                    continue
                try:
                    stamp = Decimal(row.split(",", column + 1)[column])
                except (IndexError, InvalidOperation) as error:
                    raise ValueError("invalid PPK2 timestamp") from error
                if not stamp.is_finite():
                    raise ValueError("timestamps must be finite")
                if last is None:
                    first = stamp
                elif stamp <= last:
                    raise ValueError("timestamps are not strictly increasing")
                else:
                    try:
                        delta = stamp - last
                    except Inexact:
                        # Retain additional digits only when the CSV actually needs them.
                        ctx.prec = (
                            max(stamp.adjusted(), last.adjusted())
                            - min(stamp.as_tuple().exponent, last.as_tuple().exponent)
                            + 2
                        )
                        delta = stamp - last
                    steps[delta] += 1
                last = stamp
        if first is None:
            raise ValueError("the capture has no samples")
        return first, last, steps


def read_capture(
    path: Path, chunk_rows: int = DEFAULT_CHUNK_ROWS, *, retain_timestamps: bool = False
) -> CaptureReader:
    return CaptureReader(path, chunk_rows, retain_timestamps=retain_timestamps)


def _read_chunks(
    path: Path, chunk_rows: int, retain_timestamps: bool
) -> Generator[Chunk, None, None]:
    """Yield the capture in chunks so a multi-hour export never has to fit in memory."""
    # Universal newlines, so an export re-saved with CRLF endings parses the same way.
    with path.open(encoding="utf-8-sig") as lines:
        header = lines.readline().strip().split(",")
        usecols, dtype = _column_layout(header, path)
        if retain_timestamps:
            # Binary-search the original CSV times at sparse external probe edges.
            usecols.append(header.index(TIMESTAMP_COLUMN))
            dtype.append(("timestamp_text", "O"))
        while True:
            batch = list(itertools.islice(lines, chunk_rows))
            if not batch:
                return
            with warnings.catch_warnings():
                # A batch of only blank trailing lines parses to zero rows with a warning.
                warnings.simplefilter("ignore", UserWarning)
                rows = np.loadtxt(batch, delimiter=",", dtype=dtype, usecols=usecols, ndmin=1)
            if rows.size:
                yield _to_chunk(rows)


def _column_layout(header: list[str], path: Path) -> tuple[list[int], list[tuple[str, str]]]:
    for name in (TIMESTAMP_COLUMN, CURRENT_COLUMN, PACKED_COLUMN, *CHANNEL_COLUMNS):
        if header.count(name) > 1:
            raise ValueError(f"{path.name}: duplicate column {name!r}")
    for required in (TIMESTAMP_COLUMN, CURRENT_COLUMN):
        if required not in header:
            raise ValueError(
                f"{path.name}: column {required!r} is missing; re-export the capture with "
                "timestamp and current selected"
            )
    usecols = [header.index(TIMESTAMP_COLUMN), header.index(CURRENT_COLUMN)]
    dtype = [("time_ms", "f8"), ("current_ua", "f8")]
    if PACKED_COLUMN in header:
        usecols.append(header.index(PACKED_COLUMN))
        # An extra byte exposes overlong fields that NumPy would otherwise truncate.
        dtype.append(("packed", f"S{CHANNEL_COUNT + 1}"))
    separate = [name for name in CHANNEL_COLUMNS if name in header]
    if PACKED_COLUMN in header or len(separate) == CHANNEL_COUNT:
        usecols += [header.index(name) for name in separate]
        dtype += [(name, "S2") for name in separate]
    return usecols, dtype


def _to_chunk(rows: np.ndarray) -> Chunk:
    if not (np.isfinite(rows["time_ms"]).all() and np.isfinite(rows["current_ua"]).all()):
        raise ValueError("timestamps and currents must be finite")
    names = rows.dtype.names
    timestamp_text = rows["timestamp_text"] if "timestamp_text" in names else None
    if "packed" in names:
        packed = np.frombuffer(rows["packed"].tobytes(), dtype="S1").reshape(-1, CHANNEL_COUNT + 1)
        if (packed[:, CHANNEL_COUNT] != b"").any():
            raise ValueError("a packed logic value must contain exactly eight levels")
        levels = packed[:, :CHANNEL_COUNT]
        for bit, name in enumerate(CHANNEL_COLUMNS):
            if name in names and not np.array_equal(levels[:, bit], rows[name]):
                raise ValueError(f"packed and separate logic columns disagree on {name}")
    elif CHANNEL_COLUMNS[0] in names:
        levels = np.stack([rows[name] for name in CHANNEL_COLUMNS], axis=1)
    else:
        return Chunk(rows["time_ms"], rows["current_ua"], None, None, None, timestamp_text)

    low, high = levels == b"0", levels == b"1"
    mixed, undriven = levels == b"X", levels == b"-"
    if not (low | high | mixed | undriven).all():
        raise ValueError("logic channel columns contain characters other than 0, 1, X and -")
    return Chunk(
        rows["time_ms"],
        rows["current_ua"],
        _pack(high | mixed),
        _pack(mixed),
        _pack(undriven),
        timestamp_text,
    )


def _pack(channel_flags: np.ndarray) -> np.ndarray:
    return (channel_flags * _BIT_WEIGHTS).sum(axis=1, dtype=np.uint8)
