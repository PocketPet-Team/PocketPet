"""Run manifest: the JSON sidecar that labels one capture and names its logic markers."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from decimal import Decimal
from importlib.resources import files
from pathlib import Path
from typing import Any

from pocketpet_analysis.output import check_filename
from pocketpet_analysis.ppk2 import CHANNEL_COUNT

PHASES = ("pilot", "formal-frozen")
ROLES = ("baseline", "candidate")
REQUIRED_METADATA = (
    "board_rev",
    "firmware_sha",
    "supply_v",
    "ambient_temp_c",
    "phone_model",
    "os_version",
    "phase",
)
# Labels that place a run in a comparison. A standalone capture, such as the 24-hour
# mixed-use run, leaves them out.
PAIRING_FIELDS = ("rq", "condition", "workload", "pair_id", "role", "variant")

_SHA_PATTERN = re.compile(r"[0-9a-f]{7,40}")


@dataclass(frozen=True)
class MarkerMap:
    """How PPK2 logic channels encode firmware state and events for one run.

    ``state_channels`` form a binary state code, least significant channel first. Each
    event is active high unless listed in `active_low_events`. Keys passed to
    the attribution and trial code already use logical (active-high) levels.
    """

    state_channels: tuple[int, ...] = ()
    state_names: dict[int, str] = field(default_factory=dict)
    events: dict[int, str] = field(default_factory=dict)
    active_low_events: tuple[str, ...] = ()

    @property
    def active_low_mask(self) -> int:
        return sum(1 << ch for ch, name in self.events.items() if name in self.active_low_events)

    @property
    def used_mask(self) -> int:
        return sum(1 << channel for channel in (*self.state_channels, *self.events))

    def state_of(self, key: int) -> str:
        if not self.state_channels:
            return "run"
        code = sum(((key >> channel) & 1) << bit for bit, channel in enumerate(self.state_channels))
        # An undeclared code is kept under a visible name so its charge still counts.
        return self.state_names.get(code, f"unmapped_{code}")

    def events_of(self, key: int) -> tuple[str, ...]:
        return tuple(name for channel, name in sorted(self.events.items()) if (key >> channel) & 1)


@dataclass(frozen=True)
class RunManifest:
    run_id: str
    capture: Path
    metadata: dict[str, Any]
    markers: MarkerMap
    pairing: dict[str, str]
    sample_period_s: Decimal | None
    notes: str | None
    observations: dict[str, Any] = field(default_factory=dict)
    calibration: dict[str, Any] | None = None
    source_recording: Path | None = None


def load_manifest(path: Path) -> RunManifest:
    text = path.read_text(encoding="utf-8")
    raw = json.loads(text)
    if isinstance(raw, dict) and isinstance(raw.get("sample_period_s"), float):
        # Keep the period as written for strict endpoint comparisons. All other
        # manifest fields retain their ordinary JSON types in the output.
        raw["sample_period_s"] = json.loads(text, parse_float=Decimal)["sample_period_s"]
    try:
        return _parse(raw, path.parent)
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"{path.name}: {error}") from error


def _parse(raw: dict[str, Any], base_dir: Path) -> RunManifest:
    run_id = raw["run_id"]
    if not isinstance(run_id, str) or not run_id:
        raise ValueError("run_id must be a non-empty string")
    check_filename(run_id)

    pairing = {name: raw[name] for name in PAIRING_FIELDS if name in raw}
    if "role" in pairing and pairing["role"] not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")

    period = raw.get("sample_period_s")
    if period is not None:
        if (
            type(period) not in (int, float, Decimal)
            or not math.isfinite(period)
            or float(period) <= 0
        ):
            raise ValueError("sample_period_s must be a positive number")
        period = Decimal(str(period))

    observations = raw.get("observations", {})
    if not isinstance(observations, dict) or set(observations) - {"rq2", "rq3", "rq4", "responses"}:
        raise ValueError("observations must be an object with rq2, rq3, rq4 or responses sections")
    if any(not isinstance(section, dict) for section in observations.values()):
        raise ValueError("each observations section must be an object")
    metadata = parse_metadata(raw["metadata"])
    bench = str(raw.get("rq", "")).strip().upper() in {"RQ2", "RQ4"} or bool(
        {"rq2", "rq4"} & observations.keys()
    )
    markers = board_marker_map(raw.get("markers"), metadata["board_rev"], bench)
    return RunManifest(
        run_id=run_id,
        capture=base_dir / raw["capture"],
        source_recording=base_dir / raw["source_recording"] if "source_recording" in raw else None,
        metadata=metadata,
        markers=parse_markers(markers or {}),
        pairing=pairing,
        sample_period_s=period,
        notes=raw.get("notes"),
        observations=observations,
        calibration=raw.get("calibration"),
    )


def parse_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    """Check a manifest's ``metadata`` block and return a copy of it."""
    missing = [name for name in REQUIRED_METADATA if name not in metadata]
    if missing:
        raise ValueError(f"metadata is missing {missing}")
    if metadata["phase"] not in PHASES:
        raise ValueError(f"metadata.phase must be one of {PHASES}")
    if not _SHA_PATTERN.fullmatch(str(metadata["firmware_sha"])):
        raise ValueError("metadata.firmware_sha must be 7 to 40 lowercase hex characters")
    for name in ("supply_v", "ambient_temp_c"):
        if not _is_number(metadata[name]):
            raise ValueError(f"metadata.{name} must be a number")
    for name in ("board_rev", "phone_model", "os_version"):
        if not isinstance(metadata[name], str) or not metadata[name]:
            raise ValueError(f"metadata.{name} must be a non-empty string")
    return dict(metadata)


def parse_markers(markers: dict[str, Any]) -> MarkerMap:
    """Check a manifest's ``markers`` block and return its channel map."""
    if not isinstance(markers, dict) or any(
        not isinstance(markers.get(key, {}), dict) for key in ("states", "events")
    ):
        raise ValueError("marker maps need states and events objects")
    state_channels = tuple(markers.get("state_channels", ()))
    events = {int(channel): name for channel, name in markers.get("events", {}).items()}
    state_names = {int(code): name for code, name in markers.get("states", {}).items()}
    if len(events) != len(markers.get("events", {})) or len(state_names) != len(
        markers.get("states", {})
    ):
        raise ValueError("duplicate numeric channel or state code in marker map")
    active_low = markers.get("active_low_events", [])

    channels = [*state_channels, *events]
    if any(type(ch) is not int or not 0 <= ch < CHANNEL_COUNT for ch in channels):
        raise ValueError(f"marker channels must be integers from 0 to {CHANNEL_COUNT - 1}")
    if len(set(channels)) != len(channels):
        raise ValueError("a logic channel can mark one state bit or one event, not both")
    if any(not 0 <= code < 2 ** len(state_channels) for code in state_names):
        raise ValueError("a state code does not fit in the declared state_channels")
    if len(set(events.values())) != len(events):
        raise ValueError("event names must be unique")
    if not isinstance(active_low, list) or any(name not in events.values() for name in active_low):
        raise ValueError("active_low_events must list declared event names")
    if len(set(active_low)) != len(active_low):
        raise ValueError("duplicate active_low_events")
    return MarkerMap(state_channels, state_names, events, tuple(active_low))


def _check_reva_wiring(layout: MarkerMap) -> None:
    reference = files(__package__).joinpath("compact-revA-markers.json")
    board = parse_markers(json.loads(reference.read_text(encoding="utf-8")))
    if (
        len(layout.state_channels) != len(board.state_channels)
        or layout.state_names != board.state_names
        or set(layout.events.values()) != set(board.events.values())
        or layout.active_low_events != board.active_low_events
    ):
        raise ValueError(
            "compact-revA RQ2/RQ4 needs the full board marker map with active-low battery_warning. "
            "Check the probe wiring and summarize the original capture again"
        )


def check_reva_capture(summary: dict) -> None:
    if summary["metadata"]["board_rev"].casefold() != "compact-reva":
        return
    capture = summary["capture"]
    layout = parse_markers(capture.get("marker_map", {}))
    _check_reva_wiring(layout)
    if not set(layout.events.values()).issubset(summary.get("event_counts", {})) or (
        list(layout.active_low_events) != capture.get("active_low_events")
    ):
        raise ValueError("summarize the original capture again to verify the full board marker map")


def board_marker_map(markers: dict | None, board_rev: str, bench: bool) -> dict | None:
    if bench and board_rev.casefold() == "compact-reva":
        if markers is None:
            resource = files(__package__).joinpath("compact-revA-markers.json")
            markers = json.loads(resource.read_text(encoding="utf-8"))
        layout = parse_markers(markers)
        _check_reva_wiring(layout)
    return markers


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
