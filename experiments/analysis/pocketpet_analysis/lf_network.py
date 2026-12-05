"""Compact revA RQ2 assembly and fitted-network qualification records."""

import hashlib
import json
import re
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

from pocketpet_analysis.trace import number

PARTS = ("R12", "R13", "Y1", "C6", "C7")
MPSL_TARGET = {
    "CONFIG_BOARD_TARGET": '"pocketpet_compact_reva/nrf52840"',
    "CONFIG_CLOCK_CONTROL_MPSL": "y",
    "CONFIG_MPSL_USE_EXTERNAL_CLOCK_CONTROL": "n",
}
RC_TARGET = {
    "CONFIG_CLOCK_CONTROL_NRF_K32SRC_RC_CALIBRATION": "y",
    "CONFIG_CLOCK_CONTROL_NRF_CALIBRATION_TEMP_DIFF": "2",
}
CLOCK_SELECTORS = {
    "RC": "CONFIG_CLOCK_CONTROL_NRF_K32SRC_RC",
    "crystal": "CONFIG_CLOCK_CONTROL_NRF_K32SRC_XTAL",
}
RC_FIELDS = (
    "CONFIG_MPSL_CALIBRATION_PERIOD",
    "CONFIG_CLOCK_CONTROL_NRF_CALIBRATION_MAX_SKIP",
    "CONFIG_CLOCK_CONTROL_NRF_ACCURACY",
)
SCA_PPM = (20, 30, 50, 75, 100, 150, 250, 500)
RQ2_FLAGS = {
    "CONFIG_POCKETPET_RQ2": "y",
    "CONFIG_BT_GAP_AUTO_UPDATE_CONN_PARAMS": "y",
    "CONFIG_BT_GAP_PERIPHERAL_PREF_PARAMS": "y",
    "CONFIG_BT_CTLR_TX_PWR_DYNAMIC_CONTROL": "n",
    "CONFIG_BT_TRANSMIT_POWER_CONTROL": "n",
    "CONFIG_BT_CTLR_LE_POWER_CONTROL": "n",
}
RQ2_FIELDS = (
    "CONFIG_BT_PERIPHERAL_PREF_MIN_INT",
    "CONFIG_BT_PERIPHERAL_PREF_MAX_INT",
    "CONFIG_BT_PERIPHERAL_PREF_LATENCY",
    "CONFIG_BT_PERIPHERAL_PREF_TIMEOUT",
    "CONFIG_BT_CTLR_TX_PWR_DBM",
)


def formal_reva(meta: dict) -> bool:
    return meta["phase"] == "formal-frozen" and meta["board_rev"].casefold() == "compact-reva"


def _configured_packet(settings: dict | None) -> tuple[int, int]:
    """Return the two GATT parameter values compiled into read_rq2()."""
    if not isinstance(settings, dict) or not RQ2_FLAGS.keys() <= settings.keys():
        raise ValueError("summarize the original run with lf_build_config to verify its RQ2 packet")
    for key, expected in RQ2_FLAGS.items():
        if settings.get(key) != expected:
            raise ValueError(f"RQ2 requires {key}={expected} in lf_build_config")
    if any(not isinstance(settings.get(key), str) for key in RQ2_FIELDS):
        raise ValueError("summarize with the original lf_build_config to verify the RQ2 settings")
    try:
        low, high, latency, timeout, tx_dbm = (int(settings[key]) for key in RQ2_FIELDS)
    except ValueError as error:
        raise ValueError("invalid integer in the RQ2 preferred parameters or TX power") from error
    # main.c builds one fixed interval and a valid preferred supervision timeout.
    # The packet reports the *negotiated* latency and timeout from bt_conn_get_info().
    if not 6 <= low == high <= 3200:
        raise ValueError("RQ2 lf_build_config must request one fixed connection interval")
    if latency < 0 or not 10 <= timeout <= 3200 or timeout * 4 <= (latency + 1) * high:
        raise ValueError("invalid preferred latency or supervision timeout in the RQ2 build")
    if not -128 <= tx_dbm <= 127:
        raise ValueError("configured RQ2 TX power does not fit the signed GATT packet byte")
    return low, tx_dbm


def read_build_config(path: Path, firmware_sha: str, clock: str) -> dict:
    """Extract the fixed RQ2 packet and clock settings from the built application's .config."""
    data = path.read_bytes()
    settings = {}
    keys = {
        *MPSL_TARGET,
        *RC_TARGET,
        *CLOCK_SELECTORS.values(),
        *RC_FIELDS,
        *RQ2_FLAGS,
        *RQ2_FIELDS,
    }
    for line in data.decode().splitlines():
        if line.startswith("# CONFIG_") and line.endswith(" is not set"):
            key, value = line[2:-11], "n"
        else:
            key, _, value = line.partition("=")
        if key in keys:
            if key in settings:
                raise ValueError(f"duplicate {key} in the RQ2 build configuration")
            settings[key] = value
    packet_config = {key: settings.get(key, "n") for key in RQ2_FLAGS}
    packet_config.update((key, settings[key]) for key in RQ2_FIELDS if key in settings)
    _configured_packet(packet_config)
    if any(settings.get(key) != value for key, value in MPSL_TARGET.items()):
        raise ValueError("RQ2 needs the generated compact-revA MPSL build configuration")
    selected = [name for name, key in CLOCK_SELECTORS.items() if settings.get(key) == "y"]
    if selected != [clock]:
        raise ValueError("the LF clock selected in lf_build_config disagrees with observed_lfclk")
    build = {
        "sha256": hashlib.sha256(data).hexdigest(),
        "firmware_sha": firmware_sha,
        "configured_lfclk": clock,
        "rq2_config": packet_config,
    }
    if clock == "crystal":
        return build
    if any(settings.get(key) != value for key, value in RC_TARGET.items()):
        raise ValueError("LFRC needs the generated compact-revA MPSL RC build configuration")
    try:
        period, skip, accuracy = (int(settings[key]) for key in RC_FIELDS)
    except (ValueError, KeyError) as error:
        raise ValueError(
            "missing LFRC period, maximum skip or SCA in the generated build"
        ) from error
    return build | {"period_ms": period, "max_skip": skip, "sca_ppm": accuracy}


def read_rc_config(path: Path, firmware_sha: str) -> dict:
    """Read a formal LFRC run's generated application configuration."""
    return read_build_config(path, firmware_sha, "RC")


def _check_build_packet(build: dict | None, window: dict, meta: dict) -> None:
    if not (
        isinstance(build, dict)
        and build.get("firmware_sha") == meta["firmware_sha"]
        and isinstance(build.get("sha256"), str)
        and re.fullmatch("[0-9a-f]{64}", build["sha256"])
    ):
        raise ValueError("formal RQ2 needs lf_build_config from the flashed firmware build")
    requested, tx_dbm = _configured_packet(build.get("rq2_config"))
    if build.get("configured_lfclk") != window["observed_lfclk"]:
        raise ValueError("the LF clock selected in lf_build_config disagrees with observed_lfclk")
    params = window.get("parameters")
    if not isinstance(params, dict):
        raise ValueError("formal RQ2 needs the observed packet parameters")
    if type(params.get("requestedUnits")) is not int or params["requestedUnits"] != requested:
        raise ValueError("RQ2 requestedUnits disagrees with the fixed interval in lf_build_config")
    if type(params.get("configuredTxDBm")) is not int or params["configuredTxDBm"] != tx_dbm:
        raise ValueError("RQ2 configuredTxDBm disagrees with CONFIG_BT_CTLR_TX_PWR_DBM")
    if type(params.get("activeUs")) is not int or params["activeUs"] != requested * 1250:
        raise ValueError("RQ2 activeUs does not match the phone-accepted requested interval")


def rc_settings(window: dict, meta: dict) -> tuple[int, int, int]:
    build = window.get("lf_rc_build")
    _check_build_packet(build, window, meta)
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
        if "lf_rc_build" in window:
            raise ValueError("cached LFRC build disagrees with observed_lfclk")
        if "lf_crystal_build" in window:
            _check_build_packet(window["lf_crystal_build"], window, meta)
        if "open" in fitted:
            raise ValueError("LFXO needs both links, Y1 and both load capacitors fitted")
        if period is not None:
            raise ValueError("RC calibration applies only to RC runs")
        return fitted
    if clock != "RC":
        raise ValueError("unknown observed revA LF clock")
    if "lf_crystal_build" in window:
        raise ValueError("cached crystal build disagrees with observed_lfclk")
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
    result = {
        # Older crystal summaries cannot say whether a supplied build was ignored.
        "version": 3,
        "board_id": meta["board_id"],
        "population": dict(meta["lf_network"]),
        "observed_lfclk": window["observed_lfclk"],
        "calibration_period_ms": window.get("calibration_period_ms"),
    }
    if window["observed_lfclk"] == "RC":
        result["rc_build"] = deepcopy(window["lf_rc_build"])
    elif "lf_crystal_build" in window:
        result["crystal_build"] = deepcopy(window["lf_crystal_build"])
    return result


def report(runs: list[dict]) -> dict:
    by_clock = {
        r["rq2"]["observed_lfclk"]: r["metadata"]["lf_network"]
        for r in runs
        if "rq2" in r and formal_reva(r["metadata"])
    }
    return {"lf_network_by_clock": by_clock} if by_clock else {}
