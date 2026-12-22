"""Command-line entry point: ``pocketpet-ble <command>``."""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import sys
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.exc import BleakError

from pocketpet_ble import __version__, protocol
from pocketpet_ble import schedule as schedules
from pocketpet_ble.log import SessionLog
from pocketpet_ble.session import describe, run_session, validate_window

# Time after the last scheduled Find that a session keeps listening by default,
# long enough to see a Find-triggered early routine update.
DEFAULT_TAIL_S = 2.0


# What bleak and the operating system's Bluetooth stack raise for a refused
# request, a lost link or an adapter that is off.
BLUETOOTH_ERRORS = (BleakError, TimeoutError, OSError)


class DeviceSelectionError(Exception):
    pass


def _is_pocketpet(adv: AdvertisementData) -> bool:
    # The name is in the advertising data and the service UUID in the scan response.
    uuids = {u.lower() for u in adv.service_uuids}
    return adv.local_name == protocol.DEVICE_NAME or protocol.SERVICE_UUID in uuids


async def _scan(timeout_s: float) -> list[tuple[BLEDevice, AdvertisementData]]:
    found = await BleakScanner.discover(timeout=timeout_s, return_adv=True)
    return list(found.values())


async def _select_device(address: str | None, timeout_s: float) -> BLEDevice:
    """Pick one tag. Without an address, refuse to guess between several."""
    found = await _scan(timeout_s)
    if address is not None:
        matches = [d for d, _ in found if d.address.lower() == address.lower()]
    else:
        matches = [d for d, adv in found if _is_pocketpet(adv)]
    if not matches:
        target = address or f"a device named {protocol.DEVICE_NAME}"
        raise DeviceSelectionError(f"No advertisement from {target} within {timeout_s} s")
    if len(matches) > 1:
        addresses = ", ".join(d.address for d in matches)
        raise DeviceSelectionError(f"Several tags in range ({addresses}); pass --address")
    return matches[0]


def _rq2_uuid(client: BleakClient) -> str | None:
    """The RQ2 characteristic to read, preferring the clock-aware one like the app."""
    for candidate in (protocol.RQ2_CLOCK_UUID, protocol.RQ2_UUID):
        if client.services.get_characteristic(candidate) is not None:
            return candidate
    return None


def _print(result: Any) -> None:
    sys.stdout.write(json.dumps(result, indent=2) + "\n")


async def _cmd_scan(args: argparse.Namespace) -> int:
    rows = [
        {
            "address": device.address,
            "name": adv.local_name,
            "rssi": adv.rssi,
            "pocketpet": _is_pocketpet(adv),
        }
        for device, adv in await _scan(args.timeout)
        if args.all or _is_pocketpet(adv)
    ]
    _print(sorted(rows, key=lambda row: row["rssi"], reverse=True))
    return 0


async def _cmd_read(args: argparse.Namespace) -> int:
    device = await _select_device(args.address, args.scan_timeout)
    async with BleakClient(device) as client:
        result: dict[str, Any] = {
            "address": device.address,
            "mood": protocol.decode_state(await client.read_gatt_char(protocol.STATE_UUID)),
        }
        rq2_uuid = _rq2_uuid(client)
        if rq2_uuid is not None:
            result["parameters"] = protocol.decode_rq2(await client.read_gatt_char(rq2_uuid))
    _print(result)
    return 0


async def _cmd_find(args: argparse.Namespace) -> int:
    device = await _select_device(args.address, args.scan_timeout)
    loop = asyncio.get_running_loop()
    async with BleakClient(device) as client:
        start = loop.time()
        await client.write_gatt_char(
            protocol.FIND_UUID, protocol.FIND_REQUEST, response=not args.no_response
        )
        elapsed_ms = (loop.time() - start) * 1000
    _print({"address": device.address, "response": not args.no_response, "elapsed_ms": elapsed_ms})
    return 0


def _session_offsets(args: argparse.Namespace) -> list[float]:
    if args.schedule is not None:
        return schedules.load(args.schedule)
    return schedules.periodic(
        args.count, args.interval_s, start_s=args.start_s, jitter_s=args.jitter_s, seed=args.seed
    )


async def _cmd_session(args: argparse.Namespace) -> int:
    offsets = _session_offsets(args)
    duration_s = args.duration_s
    if duration_s is None:
        duration_s = (offsets[-1] if offsets else 0.0) + DEFAULT_TAIL_S
    try:
        validate_window(duration_s, offsets)
    except ValueError as error:
        raise ValueError(str(error).replace("duration_s", "--duration-s")) from error

    device = await _select_device(args.address, args.scan_timeout)
    log = SessionLog.create(args.log)
    try:
        log.write(
            "sessionStarted",
            session_id=str(uuid.uuid4()),
            # Lets the analysis keep desktop sessions out of formal phone comparisons.
            central="desktop",
            wall_utc=datetime.now(UTC).isoformat(timespec="milliseconds"),
            tool_version=__version__,
            bleak_version=version("bleak"),
            python=platform.python_version(),
            os=f"{platform.system()} {platform.release()}",
            address=device.address,
            label=args.label,
            schedule=str(args.schedule) if args.schedule else None,
            seed=None if args.schedule else args.seed,
            find_s=offsets,
            duration_s=duration_s,
        )
        disconnected = asyncio.Event()
        closing = False

        def on_disconnect(_client: BleakClient) -> None:
            # bleak also reports the disconnect this tool requests when it finishes.
            if not closing:
                log.write("disconnected")
            disconnected.set()

        log.write("connectionRequested")
        async with BleakClient(device, disconnected_callback=on_disconnect) as client:
            log.link_epoch = 1
            log.write("connected")
            rq2_uuid = _rq2_uuid(client)
            result = await run_session(
                client,
                log,
                offsets,
                duration_s=duration_s,
                disconnected=disconnected,
                rq2_uuid=rq2_uuid,
            )
            closing = True
        log.write("sessionEnded", **result.to_dict())
    except BLUETOOTH_ERRORS as error:
        # Close the record, so a failed session is not mistaken for a truncated file.
        log.write("sessionEnded", error=describe(error))
        if log.link_epoch == 0:
            raise
        sys.stderr.write(f"pocketpet-ble: {describe(error)}\n")
        return 1
    finally:
        # A late disconnect callback must not write to the closed log.
        closing = True
        log.close()

    _print(result.to_dict())
    clean = (
        result.initial_state_valid
        and not result.disconnected
        and result.finds_failed == 0
        and result.finds_missed == 0
        and result.invalid_notifications == 0
        and result.rq2_stable is not False
    )
    return 0 if clean else 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pocketpet-ble",
        description="Desktop BLE central for PocketPet bring-up, regression and pilot sessions.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--address", help="tag address (a device UUID on macOS)")
        command.add_argument("--scan-timeout", type=float, default=10.0, metavar="S")
        return command

    command = commands.add_parser("scan", help="list advertising PocketPet tags")
    command.add_argument("--timeout", type=float, default=5.0, metavar="S")
    command.add_argument("--all", action="store_true", help="include every advertiser")
    command.set_defaults(run=_cmd_scan)

    command = add("read", "read State and, on RQ2 builds, the active connection parameters")
    command.set_defaults(run=_cmd_read)

    command = add("find", "send one Find request")
    command.add_argument("--no-response", action="store_true", help="write without response")
    command.set_defaults(run=_cmd_find)

    command = add("session", "send scheduled Find requests on one link and log every event")
    command.add_argument("--log", type=Path, required=True, help="new JSON Lines file to write")
    command.add_argument("--label", help="free text stored in the log header")
    source = command.add_mutually_exclusive_group()
    source.add_argument("--schedule", type=Path, help='JSON file {"find_s": [...]}')
    source.add_argument("--count", type=int, default=0, help="number of periodic Find requests")
    command.add_argument("--interval-s", type=float, default=10.0)
    command.add_argument("--start-s", type=float, default=1.0)
    command.add_argument("--jitter-s", type=float, default=0.0)
    command.add_argument("--seed", type=int, default=0)
    command.add_argument(
        "--duration-s",
        type=float,
        help=f"window length; default is the last Find plus {DEFAULT_TAIL_S} s",
    )
    command.set_defaults(run=_cmd_session)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return asyncio.run(args.run(args))
    except (DeviceSelectionError, ValueError, FileExistsError) as error:
        sys.stderr.write(f"pocketpet-ble: {error}\n")
        return 2
    except BLUETOOTH_ERRORS as error:
        sys.stderr.write(f"pocketpet-ble: {describe(error)}\n")
        return 2
