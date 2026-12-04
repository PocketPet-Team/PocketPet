"""A scripted session on one established link: subscribe, send scheduled Finds, log everything."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Protocol

from pocketpet_ble import protocol
from pocketpet_ble.log import SessionLog


class GattClient(Protocol):
    """The part of ``bleak.BleakClient`` a session uses, so tests can supply a fake."""

    async def read_gatt_char(self, char_specifier: str) -> bytearray: ...

    async def write_gatt_char(
        self, char_specifier: str, data: bytes, response: bool | None = None
    ) -> None: ...

    async def start_notify(
        self, char_specifier: str, callback: Callable[[Any, bytearray], None]
    ) -> None: ...

    async def stop_notify(self, char_specifier: str) -> None: ...


@dataclass
class SessionResult:
    initial_state_valid: bool = False
    finds_requested: int = 0
    finds_acknowledged: int = 0
    finds_failed: int = 0
    finds_missed: int = 0
    notifications: int = 0
    invalid_notifications: int = 0
    disconnected: bool = False
    # None when the firmware has no RQ2 characteristic.
    rq2_stable: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _describe(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"


async def _wait_or_disconnect(disconnected: asyncio.Event, delay_s: float) -> bool:
    """Sleep for ``delay_s`` unless the link drops first. Returns True on a disconnect."""
    if disconnected.is_set():
        return True
    if delay_s <= 0:
        return False
    try:
        await asyncio.wait_for(disconnected.wait(), timeout=delay_s)
    except TimeoutError:
        return False
    return True


async def _read_parameters(client: GattClient, log: SessionLog, uuid: str) -> dict | None:
    log.write("parametersRequested")
    try:
        data = await client.read_gatt_char(uuid)
    except Exception as error:
        log.write("parametersReadFailed", error=_describe(error))
        return None
    try:
        fields = protocol.decode_rq2(data)
    except protocol.PacketError as error:
        log.write("invalidParameters", bytes=list(data), error=str(error))
        return None
    log.write("parametersReceived", parameters=fields, bytes=list(data))
    return fields


async def run_session(
    client: GattClient,
    log: SessionLog,
    find_offsets_s: Sequence[float],
    *,
    duration_s: float,
    disconnected: asyncio.Event,
    rq2_uuid: str | None,
) -> SessionResult:
    """Run one session on a connected client.

    Setup traffic (subscription, the first State read and the opening RQ2 read)
    happens before ``windowStarted`` and the closing RQ2 read after
    ``windowEnded``. The session ends early if the link drops; it does not
    reconnect, because a reconnect starts a new trial.

    A Find goes out in its own slot or is counted as missed. It is never sent
    late to catch up, and a write is abandoned at the end of the window, so a
    slow link cannot move load to a different time or outside the window.
    """
    validate_window(duration_s, find_offsets_s)
    result = SessionResult()
    loop = asyncio.get_running_loop()

    def record_state(data: bytearray) -> bool:
        """Log a State value as the app does. Returns False if it was malformed."""
        try:
            mood = protocol.decode_state(data)
        except protocol.PacketError as error:
            log.write("invalidState", bytes=list(data), error=str(error))
            return False
        log.write("stateReceived", mood=mood, bytes=list(data))
        return True

    def on_state(_sender: Any, data: bytearray) -> None:
        result.notifications += 1
        if not record_state(data):
            result.invalid_notifications += 1

    log.write("subscriptionRequested")
    await client.start_notify(protocol.STATE_UUID, on_state)
    log.write("subscription", enabled=True)
    try:
        result.initial_state_valid = record_state(await client.read_gatt_char(protocol.STATE_UUID))
    except Exception as error:
        log.write("stateReadFailed", error=_describe(error))

    before = await _read_parameters(client, log, rq2_uuid) if rq2_uuid else None

    # Scheduling uses the event loop's float clock; the log keeps whole milliseconds.
    window_start = loop.time()
    deadline = window_start + duration_s
    log.write("windowStarted", duration_s=duration_s)

    previous_write_end = None
    for index, offset_s in enumerate(find_offsets_s):
        due = window_start + offset_s
        link_lost = await _wait_or_disconnect(disconnected, due - loop.time())
        requested = loop.time()
        # A slot lasts until the next Find is due, or until the window ends.
        last = index + 1 == len(find_offsets_s)
        next_slot = deadline if last else window_start + find_offsets_s[index + 1]
        if link_lost:
            reason = "disconnected"
        elif requested >= deadline:
            reason = "windowEnded"
        elif previous_write_end is not None and previous_write_end > due:
            reason = "previousWritePending"
        elif requested >= next_slot:
            reason = "slotExpired"
        else:
            reason = None
        if reason is not None:
            result.finds_missed += 1
            log.write("findMissed", index=index, offset_s=offset_s, reason=reason)
            continue
        result.finds_requested += 1
        # Logged before the write so a hung write still leaves a record.
        log.write(
            "findRequested",
            index=index,
            offset_s=offset_s,
            late_ms=round((requested - due) * 1000, 3),
        )
        try:
            async with asyncio.timeout_at(deadline):
                await client.write_gatt_char(
                    protocol.FIND_UUID, protocol.FIND_REQUEST, response=True
                )
        except Exception as error:
            # An ATT error or a stack timeout alike counts as a failed request.
            result.finds_failed += 1
            log.write("findWriteFailed", index=index, error=_describe(error))
            continue
        finally:
            previous_write_end = loop.time()
        result.finds_acknowledged += 1
        # The tag queued the Find. Motor onset needs a separate observation.
        log.write(
            "findWriteAcknowledged",
            index=index,
            elapsed_ms=round((loop.time() - requested) * 1000, 3),
        )

    await _wait_or_disconnect(disconnected, window_start + duration_s - loop.time())
    result.disconnected = disconnected.is_set()
    log.write("windowEnded", disconnected=result.disconnected)
    if result.disconnected:
        if rq2_uuid:
            result.rq2_stable = False
        return result

    if rq2_uuid:
        after = await _read_parameters(client, log, rq2_uuid)
        # Equal fields include the update counter and, on version 2, the LF clock.
        result.rq2_stable = before is not None and after is not None and before == after
    log.write("subscriptionRequested")
    await client.stop_notify(protocol.STATE_UUID)
    log.write("subscription", enabled=False)
    return result


def validate_window(duration_s: float, offsets: Sequence[float]) -> None:
    """Reject a window that cannot hold every scheduled Find and its write."""
    if not math.isfinite(duration_s) or duration_s < 0:
        raise ValueError("duration_s must be finite and non-negative")
    if offsets and max(offsets) >= duration_s:
        raise ValueError("duration_s must cover the last scheduled Find with time for its write")
