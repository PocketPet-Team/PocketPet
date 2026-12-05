"""Identify PPK2 acquisitions across file copies, export formats and trimmed windows."""

import hashlib
import re
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

from pocketpet_analysis.ppk2 import SAMPLE_CLOCK_VERSION, read_capture
from pocketpet_analysis.trace import clock_value, sample_window_ms

SOURCE_CHECK_VERSION = 2
RQ4_CHARGE_WINDOW_REQUIRED = (
    "formal RQ4 total charge needs the complete source CSV or a crop with frozen "
    "metadata.rq4_charge_window_ms. Summarize the intended window again"
)


def file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def recording_version(path: Path) -> tuple[int, ...]:
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def source_evidence(path: Path, export: Path, capture: dict, marker_mask: int) -> dict[str, str]:
    if path.stat().st_size == 0:
        raise ValueError("source_recording must contain the original acquisition")
    if path.suffix.lower() == ".ppk2":
        return {"source_sha256": file_sha256(path), "source_check": "native-file-hash"}
    if path.suffix.lower() != ".csv":
        raise ValueError("source_recording must be the original PPK2 recording or full CSV")
    if path.samefile(export):
        return {"source_sha256": capture["samples_sha256"], "source_check": "original-csv"}
    digest = hashlib.sha256()
    window = hashlib.sha256()
    markers = hashlib.sha256()
    for chunk in read_capture(path):
        waveform = chunk.waveform_bytes()
        digest.update(waveform)
        inside = (chunk.time_ms >= capture["first_sample_ms"]) & (
            chunk.time_ms <= capture["last_sample_ms"]
        )
        window.update(waveform[inside])
        if marker_mask and inside.any():
            markers.update(chunk.marker_bytes(marker_mask)[inside])
    if window.hexdigest() != capture["samples_sha256"]:
        raise ValueError(
            "CSV source_recording must contain the exported waveform at its timestamps"
        )
    if marker_mask and markers.hexdigest() != capture["markers_sha256"]:
        raise ValueError("exported GPIO marker levels disagree with the CSV source_recording")
    return {"source_sha256": digest.hexdigest(), "source_check": "verified-csv-window"}


def rq4_charge_duration_ms(capture: dict, planned: list | None) -> Fraction | None:
    """Return the verified duration, or None when the intended interval is unknown."""
    clock = capture.get("sample_clock")
    if not isinstance(clock, dict) or clock.get("version") != SAMPLE_CLOCK_VERSION:
        raise ValueError("summarize the RQ4 capture again to verify its fixed charge window")
    start, end = sample_window_ms(capture)
    samples = capture.get("samples")
    period = clock_value(capture, "sample_period_s", "period_s") * 1000
    if type(samples) is not int or samples < 1 or samples * period != end - start:
        raise ValueError("RQ4 sample count and clock must cover the full fixed charge window")
    if planned is not None:
        if not isinstance(planned, list) or len(planned) != 2:
            raise ValueError("rq4_charge_window_ms needs [start_ms, exclusive_end_ms]")
        try:
            bounds = tuple(Fraction(Decimal(str(t))) for t in planned)
        except (ValueError, InvalidOperation, OverflowError) as error:
            raise ValueError("rq4_charge_window_ms needs finite decimal bounds") from error
        if (start, end) != bounds:
            raise ValueError("RQ4 capture does not cover the frozen rq4_charge_window_ms bounds")
    elif not (
        capture.get("source_check_version") == SOURCE_CHECK_VERSION
        and capture.get("source_check") in ("original-csv", "verified-csv-window")
        and capture.get("source_sha256")
        and capture["source_sha256"] == capture.get("samples_sha256")
    ):
        return None
    return end - start


def capture_fingerprints(
    summary: dict, *, require_source: bool, allow_legacy_csv: bool = False
) -> set[str]:
    capture = summary["capture"]
    fields = ["sha256"]
    if require_source or not allow_legacy_csv or "samples_sha256" in capture:
        fields.append("samples_sha256")
    if require_source or "source_sha256" in capture:
        fields.append("source_sha256")
    fingerprints = set()
    for field in fields:
        digest = capture.get(field)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            hint = " with the original source_recording" if field == "source_sha256" else ""
            raise ValueError(f"summarize {summary['run_id']!r} again{hint} to record {field}")
        fingerprints.add(digest.lower())
    return fingerprints


def check_new_capture(
    run: dict, seen: dict[str, str], *, require_source: bool, allow_legacy_csv: bool = False
) -> None:
    fingerprints = capture_fingerprints(
        run, require_source=require_source, allow_legacy_csv=allow_legacy_csv
    )
    for fingerprint in fingerprints:
        if fingerprint in seen:
            raise ValueError(
                f"duplicate raw capture in {seen[fingerprint]!r} and {run['run_id']!r}"
            )
    seen.update(dict.fromkeys(fingerprints, run["run_id"]))
