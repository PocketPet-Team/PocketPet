"""Physical analyzer coordinates, partial host observations and wire timing."""

import csv
import json
from bisect import bisect_right
from decimal import Decimal as D

import pytest
from fpc_fixture import fixture, sample, write_wire

from pocketpet_analysis import cli, panel_fpc

CHARGE = ("total.charge_uc", "rq4.mean_isolated_incremental_uc", "rq4.window_incremental_charge_uc")


def export_view(source, dest, *, offset=0, bounds=None, changes=()):
    """Re-export the same five sampled levels with optional physical edits for controls."""
    with source.open() as handle:
        rows = csv.reader(handle)
        header = next(rows)
        waveform = {D(t): list(map(int, state)) for t, *state in rows}
    times = sorted(waveform)
    lo, hi = bounds or (times[0], times[-1])
    stamps = {t for t in times if lo <= t <= hi} | {lo, hi}
    for a, b, _, _ in changes:
        stamps.update((a, b))
    with dest.open("w", newline="") as handle:
        out = csv.writer(handle)
        out.writerow(header)
        for t in sorted(stamps):
            state = waveform[times[bisect_right(times, t) - 1]].copy()
            for a, b, ch, level in changes:
                if a <= t < b:
                    state[ch] = level
            out.writerow([t + offset, *state])


def check_group(rq, runs, sources=(), error=None):
    def reports():
        if rq == "RQ2":
            yield lambda: len(
                cli.clock_savings(runs, 21, 100, lcd_scs_sources=sources)["block_ids"]
            )
            yield lambda: cli.compare_runs(
                runs[::2], seed=21, resamples=100, lcd_scs_sources=sources
            )[0]["pairs"]
        else:
            for metric in CHARGE:
                yield lambda m=metric: cli.compare_runs(
                    runs, metric=m, seed=21, resamples=100, lcd_scs_sources=sources
                )[0]["pairs"]

    for report in reports():
        if error:
            with pytest.raises(ValueError, match=error):
                report()
        else:
            assert report() == 10


@pytest.mark.parametrize("rq", ["RQ2", "RQ4"])
def test_translated_acquisitions_and_partial_disp_in_formal_groups(tmp_path, rq):
    clocks = ("crystal", "RC") if rq == "RQ2" else ("crystal",)
    manifests = [
        fixture(tmp_path, rq, i, clock=clock, long=long)
        for i in range(10)
        for long in (False, True)
        for clock in clocks
    ]
    series = [sample(tmp_path, m) for m in manifests]
    sources = [tmp_path / m["observations"]["reva"]["lcd_scs"]["fpc_edge_csv"] for m in manifests]
    check_group(rq, series)
    # One genuinely independent PPK2 run is paired with a copy of another
    # instrument record. Even the bracketing D4 samples agree at 100 us resolution.
    index = len(series) - len(clocks)
    raw = manifests[index]
    scs = raw["observations"]["reva"]["lcd_scs"]
    dest = tmp_path / "translated.csv"
    for crop in (None, (D("-31.9"), D("89.1"))):
        export_view(sources[0], dest, offset=D("9999.961"), bounds=crop)
        scs.update(fpc_edge_csv=dest.name, ppk2_offset_ms="-10000")
        foreign = sample(tmp_path, raw)
        panel_fpc.check_cached(foreign)
        joined = series.copy()
        joined[index] = json.loads(json.dumps(foreign))
        all_sources = sources.copy()
        all_sources[index] = dest
        for supplied in ([], all_sources):
            check_group(rq, joined, supplied, "reused|distinguishable")
        if crop is None:
            a, b = (r["capture"]["lcd_scs_evidence"] for r in (series[0], foreign))
            assert (
                a["sha256"] != b["sha256"] and a["source_edges_sha256"] == b["source_edges_sha256"]
            )
    stale = json.loads(json.dumps(series))
    stale[0]["capture"]["lcd_scs_evidence"]["version"] = 4
    for supplied in ([], sources):
        check_group(rq, stale, supplied, "qualified FPC")

    scs.pop("ppk2_offset_ms")
    scs["fpc_edge_csv"] = sources[index].name
    raw["observations"]["reva"]["panel_disp"] = {"start_ms": 12, "end_ms": 13, "high_ms": []}
    bad = sample(tmp_path, raw)
    assert bad["capture"]["panel_feedback"]["status"] == "mismatch"
    joined[index] = bad
    check_group(rq, joined, error="panel_disp|qualified FPC")

    raw["observations"]["reva"].pop("panel_disp")
    # D4 is high here in RQ4. The controller remains quiet in RQ2, while the
    # deselected panel sees a clock and a high SI on the independent analyzer.
    export_view(sources[index], dest, changes=[(D(45), D(46), ch, 1) for ch in (1, 2)])
    scs["fpc_edge_csv"] = dest.name
    joined[index] = sample(tmp_path, raw)
    assert joined[index]["capture"]["panel_feedback"]["status"] == "mismatch"
    if rq == "RQ4":
        assert joined[index]["rq4"]["mean_isolated_incremental_uc"] is None
    check_group(rq, joined, error="qualified FPC|LCD_SCS background")


def test_disjoint_native_windows_and_overlapping_rebased_ppk2_clocks(tmp_path):
    manifests = [
        fixture(tmp_path, "RQ4", i, long=long) for i in range(10) for long in (False, True)
    ]
    source = tmp_path / "continuous.csv"
    transfers = [(D(t + delta), D(t + delta + 1)) for delta in (0, 160) for t in (-5, 45, 68)]
    packets = [
        (D(t), D(t) + D(".028"), bytes([2 * (k % 2), 0])) for k, t in enumerate(range(-40, 265, 16))
    ]
    write_wire(source, (-52, 275), transfers, packets)
    for i in (0, 1):
        manifests[i]["observations"]["reva"]["lcd_scs"].update(
            fpc_edge_csv=source.name, ppk2_offset_ms=-160 * i
        )
    runs = [sample(tmp_path, m) for m in manifests]
    assert (
        runs[0]["capture"]["panel_feedback"]["window_ms"]
        == runs[1]["capture"]["panel_feedback"]["window_ms"]
    )
    assert [r["capture"]["lcd_scs_evidence"]["native_window_ms"] for r in runs[:2]] == [
        ["0", "64"],
        ["160", "224"],
    ]
    check_group("RQ4", runs, [source])

    # The two PPK2 windows now have disjoint numeric times, but both use
    # exactly [0,64) from the one continuous analyzer recording.
    raw = manifests[1]
    for field in ("capture", "source_recording"):
        p = tmp_path / raw[field]
        with p.open() as f:
            rows = list(csv.reader(f))
        with p.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(rows[0])
            w.writerows([D(t) + 160, *rest] for t, *rest in rows[1:])
    raw["metadata"]["rq4_charge_window_ms"] = [160, 224]
    raw["observations"]["reva"]["haptic_gate"].update(start_ms=160, end_ms=224)
    raw["observations"]["reva"]["lcd_scs"]["ppk2_offset_ms"] = 160
    runs[1] = sample(tmp_path, raw)
    check_group("RQ4", runs, [source], "reused")


@pytest.mark.parametrize(
    ("a", "b", "high", "ok"),
    [
        (-10, 0, [], True),
        (64, 70, [], True),
        (60, 70, [[60, 64]], True),
        (12, 13, [[12, 13]], True),
        (-1, 1, [], False),
        (63, 64, [[63, 63.9999]], False),
    ],
)
def test_partial_tp11_uses_exact_half_open_intersection(tmp_path, a, b, high, ok):
    raw = fixture(tmp_path, "RQ2", 0)
    raw["observations"]["reva"]["panel_disp"] = {"start_ms": a, "end_ms": b, "high_ms": high}
    r = sample(tmp_path, raw)
    assert (r["capture"]["panel_feedback"]["status"] == "qualified") == ok
    if ok:
        panel_fpc.check_cached(r)
        del r["capture"]["panel_feedback"]["tp11"]
        with pytest.raises(ValueError, match="qualified FPC"):
            panel_fpc.check_cached(r)


@pytest.mark.parametrize(
    ("ch", "start", "end", "ok"),
    [
        (1, "-0.01", "0.01", False),
        (2, "63.99", "64.01", False),
        (1, "108", "109", True),
        (2, "24.024", "24.028", True),
    ],
)
def test_deselected_levels_and_fingerprints(tmp_path, ch, start, end, ok):
    raw = fixture(tmp_path, "RQ4", 0)
    prior = sample(tmp_path, raw)["capture"]["lcd_scs_evidence"]
    options = raw["observations"]["reva"]["lcd_scs"]
    dest = tmp_path / "modified.csv"
    export_view(tmp_path / options["fpc_edge_csv"], dest, changes=[(D(start), D(end), ch, 1)])
    options["fpc_edge_csv"] = dest.name
    run = sample(tmp_path, raw)
    proof = run["capture"]["panel_feedback"]
    if ok:
        assert proof["status"] == "qualified"
        assert (
            prior["source_edges_sha256"]
            != run["capture"]["lcd_scs_evidence"]["source_edges_sha256"]
        )
    else:
        assert proof["status"] == "mismatch" and "while SCS is low" in proof["reason"]
        assert run["rq4"]["mean_isolated_incremental_uc"] is None
    assert run["rq4"]["transfer_count"] == 1


def test_known_idle_violation_without_any_edge_or_phase_bracket(tmp_path):
    raw = fixture(tmp_path, "RQ4", 0)
    options = raw["observations"]["reva"]["lcd_scs"]
    wire = tmp_path / options["fpc_edge_csv"]
    wire.write_text(
        "time_ms,fpc_scs,fpc_sclk,fpc_si,fpc_disp,transfer\n12,0,0,1,1,0\n13,0,0,1,1,0\n"
    )
    run = sample(tmp_path, raw)
    assert run["capture"]["panel_feedback"]["status"] == "mismatch"
    assert "while SCS is low" in run["capture"]["panel_feedback"]["reason"]


@pytest.mark.parametrize(
    ("phase", "status"),
    [
        ("15.15145", "mismatch"),
        ("15.15150", "unverified"),
        ("15.15155", "unverified"),
        ("15.15160", "qualified"),
        ("17.54380", "qualified"),
        ("17.54385", "unverified"),
        ("17.54390", "unverified"),
        ("17.54395", "mismatch"),
    ],
)
def test_phase_uncertainty_on_both_sides_of_limits(tmp_path, phase, status):
    raw = fixture(tmp_path, "RQ4", 0)
    wire = tmp_path / raw["observations"]["reva"]["lcd_scs"]["fpc_edge_csv"]
    pulses = []
    for k, t in enumerate(range(-40, 105, 16)):
        a = D(t) + (D(phase) - 16 if t >= 24 else 0)
        pulses.append((a, a + D(".028"), bytes([2 * (k % 2), 0])))
    write_wire(wire, (-52, 115), [(-5, -4), (45, 46), (68, 69)], pulses)
    run = sample(tmp_path, raw)
    assert run["capture"]["panel_feedback"]["status"] == status
    assert (run["rq4"]["mean_isolated_incremental_uc"] is not None) == (status == "qualified")
