"""Compact revA RQ2 assembly and fitted-network qualification records."""

import hashlib
import json
import re
from fractions import Fraction
from pathlib import Path

from pocketpet_analysis.trace import number

PARTS = ("R12", "R13", "Y1", "C6", "C7")
RC_TARGET = {
    "CONFIG_BOARD_TARGET": '"pocketpet_compact_reva/nrf52840"',
    "CONFIG_CLOCK_CONTROL_MPSL": "y",
    "CONFIG_CLOCK_CONTROL_NRF_K32SRC_RC": "y",
    "CONFIG_CLOCK_CONTROL_NRF_K32SRC_RC_CALIBRATION": "y",
    "CONFIG_CLOCK_CONTROL_NRF_CALIBRATION_TEMP_DIFF": "2",
    "CONFIG_MPSL_USE_EXTERNAL_CLOCK_CONTROL": "n",
}
RC_FIELDS = (
    "CONFIG_MPSL_CALIBRATION_PERIOD",
    "CONFIG_CLOCK_CONTROL_NRF_CALIBRATION_MAX_SKIP",
    "CONFIG_CLOCK_CONTROL_NRF_ACCURACY",
)
SCA_PPM = (20, 30, 50, 75, 100, 150, 250, 500)


def formal_reva(meta: dict) -> bool:
    return meta["phase"] == "formal-frozen" and meta["board_rev"].casefold() == "compact-reva"


def read_rc_config(path: Path, firmware_sha: str) -> dict:
    """Extract the effective NCS v3.4.2 MPSL inputs from the built application's .config."""
    data = path.read_bytes()
    settings = {}
    keys = set(RC_TARGET) | set(RC_FIELDS)
    for line in data.decode().splitlines():
        if line.startswith("# CONFIG_") and line.endswith(" is not set"):
            key, value = line[2:-11], "n"
        else:
            key, _, value = line.partition("=")
        if key in keys:
            if key in settings:
                raise ValueError(f"duplicate {key} in the LFRC build configuration")
            settings[key] = value
    if any(settings.get(key) != value for key, value in RC_TARGET.items()):
        raise ValueError("LFRC needs the generated compact-revA MPSL RC build configuration")
    try:
        period, skip, accuracy = (int(settings[key]) for key in RC_FIELDS)
    except (ValueError, KeyError) as error:
        raise ValueError(
            "missing LFRC period, maximum skip or SCA in the generated build"
        ) from error
    return {
        "sha256": hashlib.sha256(data).hexdigest(),
        "firmware_sha": firmware_sha,
        "period_ms": period,
        "max_skip": skip,
        "sca_ppm": accuracy,
    }


def rc_settings(window: dict, meta: dict) -> tuple[int, int, int]:
    build = window.get("lf_rc_build")
    if not (
        isinstance(build, dict)
        and build.get("firmware_sha") == meta["firmware_sha"]
        and isinstance(build.get("sha256"), str)
        and re.fullmatch("[0-9a-f]{64}", build["sha256"])
    ):
        raise ValueError("formal LFRC needs lf_build_config from the flashed firmware build")
    period, skip, accuracy = (build.get(k) for k in ("period_ms", "max_skip", "sca_ppm"))
    if (
        not all(type(v) is int for v in (period, skip, accuracy))
        or type(window.get("calibration_period_ms")) is not int
        or period != window["calibration_period_ms"]
        or period % 250
        or not 1 <= period // 250 <= 255
        or not 1 <= skip + 1 <= 33
        or period * (skip + 1) > 8000
        or accuracy not in SCA_PPM
    ):
        raise ValueError(
            "LFRC period, calibration skips or SCA disagrees with the supported MPSL build"
        )
    return period, skip, accuracy


def read_qualification(path: Path) -> dict:
    data = path.read_bytes()
    record = json.loads(data)
    fields = {"board_id", "population", "calibration_period_ms", "limit_ppm", "elapsed_s"}
    if not isinstance(record, dict) or record.keys() != fields:
        raise ValueError(
            "LFRC qualification needs board, population, calibration and drift evidence"
        )
    return {
        "sha256": hashlib.sha256(data).hexdigest(),
        "record": record,
        "record_sha256": record_digest(record),
    }


def record_digest(record: dict) -> str:
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def check(meta: dict, window: dict) -> tuple[str, ...]:
    if not isinstance(meta.get("board_id"), str) or not meta["board_id"].strip():
        raise ValueError("record the physical board_id with its lf_network")
    population = meta.get("lf_network")
    if not isinstance(population, dict) or population.keys() != set(PARTS):
        raise ValueError("record R12/R13, Y1 and C6/C7 in metadata.lf_network")
    if any(population[p] not in ("fitted", "open") for p in PARTS):
        raise ValueError("lf_network needs fitted or open for every component")
    fitted = tuple(population[p] for p in PARTS)
    clock, period = window.get("observed_lfclk"), window.get("calibration_period_ms")
    if clock == "crystal":
        if "open" in fitted:
            raise ValueError("LFXO needs both links, Y1 and both load capacitors fitted")
        if period is not None:
            raise ValueError("RC calibration applies only to RC runs")
        return fitted
    if clock != "RC":
        raise ValueError("unknown observed revA LF clock")
    _, _, accuracy = rc_settings(window, meta)
    if (
        "lf_qualification" in window
        or accuracy < 500
        or (fitted[:2] != ("open", "open") and fitted[2:] != ("open", "open", "open"))
    ):
        qualification = window.get("lf_qualification", {})
        if not isinstance(qualification, dict):
            raise ValueError("missing LFRC network qualification")
        record = qualification.get("record")
        if not (
            isinstance(record, dict)
            and qualification.get("record_sha256") == record_digest(record)
            and isinstance(qualification.get("sha256"), str)
            and re.fullmatch("[0-9a-f]{64}", qualification["sha256"])
            and record.get("board_id") == meta.get("board_id")
            and record.get("population") == population
            and type(record.get("calibration_period_ms")) is int
            and record["calibration_period_ms"] == period
        ):
            raise ValueError(
                "LFRC needs isolation, depopulation, or qualification of this board and network"
            )
        limit = number(record.get("limit_ppm"), "frozen drift limit")
        times = record.get("elapsed_s")
        if not 0 < limit <= accuracy:
            raise ValueError("LFRC qualification limit must be positive and within the build's SCA")
        if not isinstance(times, list) or not times:
            raise ValueError(
                "LFRC qualification needs a positive frozen limit and timing observations"
            )
        for pair in times:
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError("LFRC elapsed_s needs [reference, device] pairs")
            reference, device = (number(t, "elapsed seconds") for t in pair)
            ref, observed, maximum = (Fraction(str(x)) for x in (reference, device, limit))
            if min(ref, observed) <= 0 or abs(observed - ref) * 1_000_000 > maximum * ref:
                raise ValueError("LFRC timing falls outside its qualified drift limit")
    return fitted


def assembly(meta: dict, window: dict) -> dict:
    check(meta, window)
    return {
        "version": 2,
        "board_id": meta["board_id"],
        "population": dict(meta["lf_network"]),
        "observed_lfclk": window["observed_lfclk"],
        "calibration_period_ms": window.get("calibration_period_ms"),
        **({"rc_build": dict(window["lf_rc_build"])} if window["observed_lfclk"] == "RC" else {}),
    }


def report(runs: list[dict]) -> dict:
    by_clock = {
        r["rq2"]["observed_lfclk"]: r["metadata"]["lf_network"]
        for r in runs
        if "rq2" in r and formal_reva(r["metadata"])
    }
    return {"lf_network_by_clock": by_clock} if by_clock else {}
