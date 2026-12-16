"""PocketPet GATT layout and value decoding, as described in docs/ble-protocol.md.

The decoders mirror ``apps/TrialKit/Wire.swift`` and are tested against the
same packet vectors, so the desktop client and the iPhone app agree on every
accepted and rejected value.
"""

from __future__ import annotations

import struct
from typing import Any

DEVICE_NAME = "PocketPet"
SERVICE_UUID = "d0f80001-b8bf-4fa6-a92b-fad4ab69a07d"
STATE_UUID = "d0f80002-b8bf-4fa6-a92b-fad4ab69a07d"
FIND_UUID = "d0f80003-b8bf-4fa6-a92b-fad4ab69a07d"
# RQ2 builds only. The clock-aware version 2 packet is preferred when present.
RQ2_UUID = "d0f80004-b8bf-4fa6-a92b-fad4ab69a07d"
RQ2_CLOCK_UUID = "d0f80005-b8bf-4fa6-a92b-fad4ab69a07d"

FIND_REQUEST = b"\x01"
MOOD_MAX = 100

# Little-endian: version u8, TX power i8, requested interval u16 (1.25 ms units),
# active interval u32 (µs), latency u16, supervision timeout u16 (10 ms units),
# update counter u32. Version 2 appends the LF clock source as one byte.
_RQ2_LAYOUT = struct.Struct("<BbHIHHI")
_LF_CLOCK_SOURCES = ("not running", "crystal", "RC", "synthesized", "unknown")


class PacketError(ValueError):
    """A malformed value. ``kind`` is one of the shared vector error names."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def decode_state(data: bytes | bytearray) -> int:
    """Return the mood carried by a State read or notification."""
    if len(data) != 2:
        raise PacketError("length", f"State value has {len(data)} bytes, expected 2")
    if data[0] != 1:
        raise PacketError("version", f"Unsupported State format version {data[0]}")
    if data[1] > MOOD_MAX:
        raise PacketError("value", f"Mood {data[1]} is above {MOOD_MAX}")
    return data[1]


def decode_rq2(data: bytes | bytearray) -> dict[str, Any]:
    """Decode either RQ2 packet into the field names the iPhone app logs.

    ``observedLFClock`` is present only in version 2 packets, as in the app.
    """
    if not data:
        raise PacketError("length", "RQ2 value is empty")
    version = data[0]
    expected = {1: 16, 2: 17}.get(version)
    if expected is None:
        raise PacketError("version", f"Unsupported RQ2 format version {version}")
    if len(data) != expected:
        raise PacketError(
            "length", f"RQ2 version {version} value has {len(data)} bytes, expected {expected}"
        )
    _, tx, requested, active_us, latency, timeout, updates = _RQ2_LAYOUT.unpack_from(bytes(data))
    fields: dict[str, Any] = {
        "configuredTxDBm": tx,
        "requestedUnits": requested,
        "activeUs": active_us,
        "latency": latency,
        "timeoutUnits": timeout,
        "updateCount": updates,
    }
    if version == 2:
        source = data[16]
        if source >= len(_LF_CLOCK_SOURCES):
            raise PacketError("value", f"Unknown LF clock source {source}")
        fields["observedLFClock"] = _LF_CLOCK_SOURCES[source]
    return fields
