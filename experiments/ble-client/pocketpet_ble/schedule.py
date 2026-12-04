"""Find request schedules, as offsets in seconds from the start of a session's window."""

from __future__ import annotations

import json
import math
import random
from pathlib import Path


def periodic(
    count: int, interval_s: float, start_s: float = 0.0, jitter_s: float = 0.0, seed: int = 0
) -> list[float]:
    """Evenly spaced requests, each delayed by a seeded uniform jitter in [0, jitter_s).

    Jitter keeps requests from locking onto the connection interval or the
    routine sync period. It stays below the spacing so the order never changes.
    """
    if count < 0:
        raise ValueError("count must not be negative")
    if count > 1 and not interval_s > 0:
        raise ValueError("interval_s must be positive")
    if start_s < 0 or jitter_s < 0:
        raise ValueError("start_s and jitter_s must not be negative")
    if count > 1 and jitter_s >= interval_s:
        raise ValueError("jitter_s must be smaller than interval_s")
    rng = random.Random(seed)
    return [start_s + i * interval_s + rng.uniform(0.0, jitter_s) for i in range(count)]


def validate(offsets: list[float]) -> list[float]:
    """Check that offsets are finite, non-negative and strictly increasing."""
    previous = -math.inf
    for offset in offsets:
        if not isinstance(offset, int | float) or isinstance(offset, bool):
            raise ValueError(f"Offset {offset!r} is not a number")
        if not math.isfinite(offset) or offset < 0:
            raise ValueError(f"Offset {offset} must be finite and non-negative")
        if offset <= previous:
            raise ValueError("Offsets must be strictly increasing")
        previous = offset
    return [float(offset) for offset in offsets]


def load(path: Path) -> list[float]:
    """Read a schedule file of the form ``{"find_s": [1.0, 4.5, ...]}``."""
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or not isinstance(document.get("find_s"), list):
        raise ValueError(f"{path}: expected an object with a find_s list")
    return validate(document["find_s"])
