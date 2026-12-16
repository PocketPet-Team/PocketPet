"""JSON Lines session log in the iPhone app's live bench format.

Each row is ``{"details", "event", "link_epoch", "phone_ms"}`` with sorted keys,
as ``apps/TrialApp/BenchCentral.swift`` writes it, so ``pocketpet-analysis
phone-window`` reads desktop and phone logs alike. In a desktop log
``phone_ms`` is the host's monotonic clock in whole milliseconds since the
session started; the ``sessionStarted`` row says ``"central": "desktop"``.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import IO, Any


class SessionLog:
    def __init__(self, stream: IO[str], clock_ns=time.perf_counter_ns):
        self._stream = stream
        self._clock_ns = clock_ns
        self._origin_ns = clock_ns()
        # Incremented on each connection, as in the app; 0 means no link yet.
        self.link_epoch = 0

    @classmethod
    def create(cls, path: Path) -> SessionLog:
        # A log is a trial record; never replace one that already exists.
        path.parent.mkdir(parents=True, exist_ok=True)
        return cls(path.open("x", encoding="utf-8", newline="\n"))

    def now_ms(self) -> int:
        # Truncated like the app's elapsed clock. Taking the time at write time
        # keeps the file ordered, which the importer requires.
        return (self._clock_ns() - self._origin_ns) // 1_000_000

    def write(self, event: str, **details: Any) -> dict[str, Any]:
        record = {
            "details": details,
            "event": event,
            "link_epoch": self.link_epoch,
            "phone_ms": self.now_ms(),
        }
        self._stream.write(json.dumps(record, sort_keys=True, allow_nan=False) + "\n")
        # Flush every row so a crash or a pulled adapter keeps what was logged.
        self._stream.flush()
        return record

    def close(self) -> None:
        self._stream.close()
