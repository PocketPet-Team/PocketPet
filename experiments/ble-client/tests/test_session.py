import asyncio
import io
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bleak.exc import BleakError

from pocketpet_ble import cli, protocol
from pocketpet_ble.log import SessionLog
from pocketpet_ble.session import run_session

RQ2_V2 = [2, 0, 96, 0, 192, 212, 1, 0, 0, 0, 200, 0, 0, 0, 0, 0, 1]


class FakeClient:
    """Stands in for a connected tag: answers reads, accepts Finds, notifies on request."""

    def __init__(self, *, fail_find=(), rq2_after=None, drop_on_find=None, disconnected=None):
        self.fail_find = set(fail_find)
        self.drop_on_find = drop_on_find
        self.disconnected = disconnected
        self.rq2_after = rq2_after or RQ2_V2
        self.rq2_reads = 0
        self.finds = 0
        self.callback = None

    async def read_gatt_char(self, uuid):
        if uuid == protocol.STATE_UUID:
            return bytearray([1, 50])
        assert uuid == protocol.RQ2_CLOCK_UUID
        self.rq2_reads += 1
        return bytearray(RQ2_V2 if self.rq2_reads == 1 else self.rq2_after)

    async def write_gatt_char(self, uuid, data, response=None):
        assert uuid == protocol.FIND_UUID and data == protocol.FIND_REQUEST and response
        index = self.finds
        self.finds += 1
        if index == self.drop_on_find:
            self.disconnected.set()
            raise OSError("link lost")
        if index in self.fail_find:
            raise OSError("ATT error")
        # A Find makes the tag send a held routine update early.
        self.callback(None, bytearray([1, 49]))

    async def start_notify(self, uuid, callback):
        self.callback = callback

    async def stop_notify(self, uuid):
        self.callback = None


def run(client, offsets, *, duration_s=0.05, rq2=True, disconnected=None, setup=None):
    stream = io.StringIO()
    log = SessionLog(stream)
    log.link_epoch = 1
    event = disconnected or asyncio.Event()

    async def go():
        task = asyncio.create_task(setup(client)) if setup else None
        result = await run_session(
            client,
            log,
            offsets,
            duration_s=duration_s,
            disconnected=event,
            rq2_uuid=protocol.RQ2_CLOCK_UUID if rq2 else None,
        )
        if task:
            await task
        return result

    result = asyncio.run(go())
    rows = [json.loads(line) for line in stream.getvalue().splitlines()]
    return result, rows


def events(rows):
    return [row["event"] for row in rows]


def test_rows_follow_the_app_log_format():
    _, rows = run(FakeClient(), [0.0])

    for row in rows:
        assert sorted(row) == ["details", "event", "link_epoch", "phone_ms"]
        assert type(row["phone_ms"]) is int and row["link_epoch"] == 1
    times = [row["phone_ms"] for row in rows]
    assert times == sorted(times)


@pytest.mark.parametrize(
    ("reply", "event", "exit_code"),
    [
        (b"\x01\x32", "stateReceived", 0),
        (b"\x01\x7f", "invalidState", 1),
        (OSError("read failed"), "stateReadFailed", 1),
    ],
)
def test_initial_state_read_determines_session_exit(monkeypatch, tmp_path, reply, event, exit_code):
    class Tag(FakeClient):
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def read_gatt_char(self, uuid):
            assert uuid == protocol.STATE_UUID
            if isinstance(reply, Exception):
                raise reply
            return bytearray(reply)

    monkeypatch.setattr(
        cli, "_select_device", AsyncMock(return_value=SimpleNamespace(address="tag"))
    )
    monkeypatch.setattr(cli, "BleakClient", lambda *args, **kwargs: Tag())
    monkeypatch.setattr(cli, "_rq2_uuid", lambda client: None)
    path = tmp_path / "session.jsonl"
    assert cli.main(["session", "--log", str(path), "--duration-s", "0"]) == exit_code
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert event in events(rows)
    assert rows[-1]["details"]["initial_state_valid"] == (exit_code == 0)
    assert rows[-1]["details"]["invalid_notifications"] == 0


@pytest.mark.parametrize(
    ("fails_at", "exit_code"), [("connect", 2), ("subscribe", 1)], ids=["connect", "subscribe"]
)
def test_bluetooth_error_closes_the_log(monkeypatch, tmp_path, capsys, fails_at, exit_code):
    on_disconnect = None

    class Tag(FakeClient):
        async def __aenter__(self):
            if fails_at == "connect":
                raise TimeoutError
            return self

        async def __aexit__(self, *args):
            pass

        async def start_notify(self, uuid, callback):
            raise BleakError("subscription refused")

    def connect(*args, disconnected_callback, **kwargs):
        nonlocal on_disconnect
        on_disconnect = disconnected_callback
        return Tag()

    monkeypatch.setattr(
        cli, "_select_device", AsyncMock(return_value=SimpleNamespace(address="tag"))
    )
    monkeypatch.setattr(cli, "BleakClient", connect)
    monkeypatch.setattr(cli, "_rq2_uuid", lambda client: None)
    path = tmp_path / "session.jsonl"
    assert cli.main(["session", "--log", str(path), "--duration-s", "0"]) == exit_code

    expected = "TimeoutError" if fails_at == "connect" else "BleakError: subscription refused"
    assert expected in capsys.readouterr().err
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert rows[-1]["event"] == "sessionEnded"
    assert rows[-1]["details"]["error"].startswith(expected)
    # The stack can report the disconnect after the session has closed its log.
    on_disconnect(None)


def test_setup_and_closing_reads_stay_outside_the_window():
    result, rows = run(FakeClient(), [0.0, 0.01])

    assert events(rows) == [
        "subscriptionRequested",
        "subscription",
        "stateReceived",
        "parametersRequested",
        "parametersReceived",
        "windowStarted",
        "findRequested",
        "stateReceived",
        "findWriteAcknowledged",
        "findRequested",
        "stateReceived",
        "findWriteAcknowledged",
        "windowEnded",
        "parametersRequested",
        "parametersReceived",
        "subscriptionRequested",
        "subscription",
    ]
    assert rows[4]["details"]["parameters"]["observedLFClock"] == "crystal"
    assert result.finds_acknowledged == 2
    assert result.notifications == 2
    assert result.rq2_stable is True


def test_find_requests_wait_for_their_offsets():
    # The second slot is wide enough for a coarse event-loop timer to land in it.
    _, rows = run(FakeClient(), [0.0, 0.03], duration_s=0.2)

    start = next(r["phone_ms"] for r in rows if r["event"] == "windowStarted")
    second = [r for r in rows if r["event"] == "findRequested"][1]
    assert second["details"]["offset_s"] == 0.03
    assert second["details"]["late_ms"] >= 0
    # Whole-millisecond stamps: allow for truncation at both ends.
    assert second["phone_ms"] >= start + 29


def test_failed_find_is_logged_and_the_session_continues():
    result, rows = run(FakeClient(fail_find={0}), [0.0, 0.01])

    assert (result.finds_requested, result.finds_failed, result.finds_acknowledged) == (2, 1, 1)
    failure = next(r for r in rows if r["event"] == "findWriteFailed")
    assert failure["details"]["index"] == 0 and "ATT error" in failure["details"]["error"]


def test_changed_link_parameters_are_flagged():
    changed = RQ2_V2[:12] + [1, 0, 0, 0] + RQ2_V2[16:]
    result, _ = run(FakeClient(rq2_after=changed), [])

    assert result.rq2_stable is False


def test_invalid_parameters_are_kept_as_bytes():
    result, rows = run(FakeClient(rq2_after=RQ2_V2[:16]), [])

    invalid = next(r for r in rows if r["event"] == "invalidParameters")
    assert invalid["details"]["bytes"] == RQ2_V2[:16]
    assert result.rq2_stable is False


def test_without_rq2_there_is_no_parameter_traffic():
    result, rows = run(FakeClient(), [0.0], rq2=False)

    assert not any(e.startswith("parameters") for e in events(rows))
    assert result.rq2_stable is None


def test_disconnect_ends_the_session_without_closing_reads():
    disconnected = asyncio.Event()
    client = FakeClient(drop_on_find=0, disconnected=disconnected)
    result, rows = run(client, [0.0, 0.01], duration_s=5.0, disconnected=disconnected)

    assert result.disconnected is True
    assert result.rq2_stable is False
    assert client.finds == 1
    assert events(rows)[-1] == "windowEnded"
    # The window ends at the drop instead of running for the full 5 s.
    assert rows[-1]["phone_ms"] < 1000


def test_malformed_notification_is_counted():
    async def notify_garbage(client):
        await asyncio.sleep(0.005)
        client.callback(None, bytearray([9]))

    result, rows = run(FakeClient(), [], duration_s=0.02, rq2=False, setup=notify_garbage)

    assert result.invalid_notifications == 1
    bad = next(r for r in rows if r["event"] == "invalidState")
    assert bad["details"]["bytes"] == [9]


def test_duration_must_cover_the_schedule():
    with pytest.raises(ValueError, match="duration_s"):
        run(FakeClient(), [1.0], duration_s=0.5)


def test_slow_att_write_does_not_replay_missed_slots():
    class SlowTag(FakeClient):
        async def write_gatt_char(self, *args, **kwargs):
            self.finds += 1
            await asyncio.Event().wait()

    client = SlowTag()
    result, rows = run(client, [0.0, 0.01, 0.02], duration_s=0.05, rq2=False)
    assert client.finds == result.finds_requested == result.finds_failed == 1
    assert result.finds_acknowledged == 0
    assert result.finds_missed == 2
    assert [r["details"]["index"] for r in rows if r["event"] == "findMissed"] == [1, 2]


def test_no_catch_up_after_a_late_ack_inside_the_window():
    class SlowFirstAck(FakeClient):
        async def write_gatt_char(self, *args, **kwargs):
            if not self.finds:
                await asyncio.sleep(0.04)
            await super().write_gatt_char(*args, **kwargs)

    result, rows = run(SlowFirstAck(), [0, 0.01, 0.10], duration_s=0.18, rq2=False)
    assert result.finds_acknowledged == 2
    assert result.finds_missed == 1
    assert [r["details"]["index"] for r in rows if r["event"] == "findRequested"] == [0, 2]
