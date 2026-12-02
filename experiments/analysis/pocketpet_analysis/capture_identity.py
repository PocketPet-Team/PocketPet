"""Identify PPK2 acquisitions across file copies, export formats and trimmed windows."""

import hashlib
import re
from pathlib import Path

from pocketpet_analysis.ppk2 import read_capture

SOURCE_CHECK_VERSION = 2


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
