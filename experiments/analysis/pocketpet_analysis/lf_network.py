"""Compact revA RQ2 assembly and fitted-network qualification records."""

import hashlib
import json
import re
from fractions import Fraction
from pathlib import Path

from pocketpet_analysis.trace import number

PARTS = ("R12", "R13", "Y1", "C6", "C7")


def formal_reva(meta: dict) -> bool:
    return meta["phase"] == "formal-frozen" and meta["board_rev"].casefold() == "compact-reva"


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
    elif clock != "RC":
        raise ValueError("unknown observed revA LF clock")
    elif type(period) is not int or period <= 0:
        raise ValueError("record the RC calibration interval for this lf_network")
    elif "lf_qualification" in window or (
        fitted[:2] != ("open", "open") and fitted[2:] != ("open", "open", "open")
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
        if limit <= 0 or not isinstance(times, list) or not times:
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
        "version": 1,
        "board_id": meta["board_id"],
        "population": dict(meta["lf_network"]),
        "observed_lfclk": window["observed_lfclk"],
        "calibration_period_ms": window.get("calibration_period_ms"),
    }


def report(runs: list[dict]) -> dict:
    by_clock = {
        r["rq2"]["observed_lfclk"]: r["metadata"]["lf_network"]
        for r in runs
        if "rq2" in r and formal_reva(r["metadata"])
    }
    return {"lf_network_by_clock": by_clock} if by_clock else {}
