import json
from decimal import Decimal
from pathlib import Path

import pytest
from fpc_fixture import joint_scs

from pocketpet_analysis import cli, lcd_scs, rq3
from pocketpet_analysis.compare import matched_pairs
from pocketpet_analysis.fpc_source import evidence_digest
from pocketpet_analysis.stats import paired_difference_ci


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def reva_run():
    return {
        "capture": "panel.csv",
        "run_id": "overlap",
        "sample_period_s": 0.001,
        "metadata": {
            "board_rev": "compact-revA",
            "firmware_sha": "abcdef0",
            "phase": "pilot",
            "phone_model": "fixture",
            "os_version": "test",
            "supply_v": 3.7,
            "ambient_temp_c": 20,
        },
        "observations": {
            "rq4": {},
            "reva": {
                "panel_disp": {"start_ms": 0, "end_ms": 10, "high_ms": [[0, 10]]},
                "lcd_scs": {"start_ms": 0, "end_ms": 10, "high_ms": []},
            },
        },
    }


def test_reva_transfer_inside_pixel_write_is_never_isolated(tmp_path, reva_run):
    raw = reva_run
    levels = ["11000001", "11000011", "11001011", "11001010", "11000010", "11000001"]
    (tmp_path / "panel.csv").write_text(
        "Timestamp(ms),Current(uA),D0-D7\n"
        + "".join(f"{i},100,{key}\n" for i, key in enumerate(levels))
    )
    summary = cli.summarize(save(tmp_path / "run.json", raw), chunk_rows=1)
    assert summary["event_counts"]["battery_warning"] == 1
    assert summary["event_counts"]["pixel_write"] == 1
    assert summary["rq4"]["pulses"][0]["overlap"]
    assert summary["rq4"]["mean_isolated_incremental_uc"] is None

    # D3 never rises in this trace. The first D4 pulse intersects a failed
    # driver's preparation, the second runs with the latch closed.
    levels = ["11000001", "11000001", "11001001", "11000001", "11001001", "11000001"]
    currents = [10, 90, 100, 10, 30, 10]
    (tmp_path / "panel.csv").write_text(
        "Timestamp(ms),Current(uA),D0-D7\n"
        + "".join(f"{i},{currents[i]},{key}\n" for i, key in enumerate(levels))
    )
    unknown = cli.summarize(save(tmp_path / "run.json", raw))["rq4"]
    assert unknown["transfer_count"] == 2 and unknown["mean_isolated_incremental_uc"] is None
    assert all(p["overlap"] is None for p in unknown["pulses"])
    gate = {"start_ms": 0, "end_ms": 6, "high_ms": [[1, 2.5]]}
    joint_scs(tmp_path, raw, [(2, 3), (4, 5)])
    raw["observations"]["rq4"]["haptic_gate"] = gate
    summary = cli.summarize(save(tmp_path / "run.json", raw), chunk_rows=1)
    assert [p["overlap"] for p in summary["rq4"]["pulses"]] == [True, False]
    assert summary["states"][0]["background_ua"] == pytest.approx(10)
    assert summary["rq4"]["mean_isolated_incremental_uc"] == pytest.approx(0.020)
    assert summary["event_counts"]["haptic_gate"] == 1
    gate["high_ms"] = [[0, 6]]
    busy = cli.summarize(save(tmp_path / "run.json", raw))["rq4"]
    assert busy["transfer_count"] == 2
    assert busy["mean_isolated_incremental_uc"] is None
    assert busy["window_incremental_charge_uc"] is None
    gate["high_ms"] = []
    gate["end_ms"] = 5
    with pytest.raises(ValueError, match="entire PPK2"):
        cli.summarize(save(tmp_path / "run.json", raw))


def write_reva_samples(root, rows):
    (root / "panel.csv").write_text(
        "Timestamp(ms),Current(uA),D0-D7\n"
        + "".join(f"{stamp},{current},{levels}\n" for stamp, current, levels in rows)
    )


@pytest.mark.parametrize("origin", [Decimal("0"), Decimal("0.01"), Decimal("12345.67")])
@pytest.mark.parametrize("chunk_rows", [1, 10])
def test_touching_gate_and_transfer_do_not_overlap(tmp_path, reva_run, origin, chunk_rows):
    period = Decimal("0.01")
    times = [origin + period * i for i in range(11)]
    limits = {"start_ms": str(times[0]), "end_ms": str(times[-1])}
    reva_run["observations"]["reva"] = {
        "panel_disp": limits | {"high_ms": [[str(times[0]), str(times[-1])]]},
        "lcd_scs": limits | {"high_ms": []},
    }
    # A single gate-high sample is bracketed by two otherwise isolated D4 pulses.
    write_reva_samples(
        tmp_path,
        [
            (stamp, 100 if i in (5, 7) else 10, "11001001" if i in (5, 7) else "11000001")
            for i, stamp in enumerate(times[:-1])
        ],
    )
    reva_run["sample_period_s"] = 0.00001
    joint_scs(tmp_path, reva_run, [(times[5], times[6]), (times[7], times[8])])
    reva_run["observations"]["rq4"]["haptic_gate"] = {
        "start_ms": float(times[0]),
        "end_ms": float(times[-1]),
        "high_ms": [[float(times[6]), float(times[7])]],
    }
    rq4 = cli.summarize(save(tmp_path / "run.json", reva_run), chunk_rows=chunk_rows)["rq4"]
    assert [pulse["overlap"] for pulse in rq4["pulses"]] == [False, False]
    assert rq4["mean_isolated_incremental_uc"] == pytest.approx(0.0009)


def test_subsample_gate_uses_decimal_csv_and_manifest_edges(tmp_path, reva_run):
    # The two candidate rise times round to the same binary64. Only one
    # overlaps the sample ending at the exact CSV time + 0.01.
    stamps = ["0.040000000000000001", "0.050000000000000001", "0.060000000000000001"]
    rows = zip(stamps, [10, 100, 10], ["11000001", "11001001", "11000001"], strict=True)
    write_reva_samples(tmp_path, rows)
    reva_run["sample_period_s"] = 0.00001
    joint_scs(tmp_path, reva_run, [(stamps[1], stamps[2])])
    reva_run["observations"]["rq4"]["haptic_gate"] = {
        "start_ms": 0,
        "end_ms": 1,
        "high_ms": [["edge", 0.07]],
    }
    path = tmp_path / "run.json"
    for edge, overlaps in [("0.060000000000000001", False), ("0.0600000000000000009", True)]:
        path.write_text(json.dumps(reva_run).replace('"edge"', edge))
        rq4 = cli.summarize(path, chunk_rows=1)["rq4"]
        assert rq4["pulses"][0]["overlap"] is overlaps
        exported = json.loads(path.read_text())
        exported["observations"]["rq4"]["haptic_gate"] = rq4["haptic_gate"]
        assert cli.summarize(save(path, exported))["rq4"]["pulses"][0]["overlap"] is overlaps


def test_gate_must_cover_each_haptic_start_but_may_fall_before_d3(tmp_path, reva_run):
    # First haptic marker straddles a gate fall. Only the second GO lacks evidence.
    levels = [
        "11000001",
        "11000001",
        "11010001",
        "11010001",
        "11000001",
        "11001001",
        "11000001",
        "11010001",
        "11000001",
    ]
    write_reva_samples(tmp_path, [(i, 10 + i, value) for i, value in enumerate(levels)])
    joint_scs(tmp_path, reva_run, [(5, 6)])
    path = tmp_path / "run.json"
    original = cli.summarize(save(path, reva_run))
    gate = {"start_ms": 0, "end_ms": 9, "high_ms": [[1, 3], [6, 8]]}
    reva_run["observations"]["rq4"]["haptic_gate"] = gate
    valid = cli.summarize(save(path, reva_run), chunk_rows=1)
    assert valid["rq4"]["haptic_gate_observed"]
    assert valid["rq4"]["mean_isolated_incremental_uc"] is not None
    for high in ([[1, 3]], []):
        gate["high_ms"] = high
        rejected = cli.summarize(save(path, reva_run), chunk_rows=1)
        assert any("HAPTIC_EN did not corroborate" in w for w in rejected["warnings"])
        assert rejected["rq4"] == original["rq4"]
        assert rejected["states"] == original["states"]
        assert rejected["events"] == original["events"]
        assert rejected["event_counts"] == original["event_counts"]


def test_missing_background_preserves_transfer_count_and_receipt(tmp_path, reva_run):
    write_reva_samples(
        tmp_path,
        [
            (0, 10, "10000001"),
            (1, 100, "11001001"),
            (2, 10, "10000001"),
        ],
    )
    reva_run["observations"]["rq4"] = {
        "freshness_limit_ms": 2,
        "updates": [{"due_ms": 1, "transfer_index": 1, "received_ms": 1.5}],
    }
    rq4 = cli.summarize(save(tmp_path / "run.json", reva_run))["rq4"]
    assert rq4["transfer_count"] == rq4["verified_receipts"] == 1
    assert rq4["max_delivered_age_ms"] == 0.5
    assert rq4["pulses"][0]["incremental_charge_uc"] is None
    assert rq4["mean_isolated_incremental_uc"] is rq4["window_incremental_charge_uc"] is None


def test_comparing_old_reva_gate_charge_requires_a_new_summary(tmp_path, reva_run):
    reva_run.update(rq="RQ4", condition="resting", workload="idle")
    reva_run["observations"]["rq4"]["haptic_gate"] = {
        "start_ms": 0,
        "end_ms": 3,
        "high_ms": [],
    }
    runs = []
    for pair in ("a", "b"):
        for role in ("baseline", "candidate"):
            joint_scs(tmp_path, reva_run, [(1, 2)], phase_ms=Decimal(len(runs)) / 10)
            write_reva_samples(
                tmp_path,
                [(0, 10, "11000001"), (1, 100 + len(runs), "11001001"), (2, 10, "11000001")],
            )
            reva_run.update(pair_id=pair, role=role, variant=role, run_id=f"{pair}-{role}")
            runs.append(cli.summarize(save(tmp_path / "run.json", reva_run)))
    assert cli.compare_runs(runs, metric="rq4.mean_isolated_incremental_uc", seed=0)
    assert cli.compare_runs(runs, metric="rq4.window_incremental_charge_uc", seed=0)
    evidence = runs[0]["capture"].pop("lcd_scs_evidence")
    for metric in ("rq4.window_incremental_charge_uc", "rq4.mean_isolated_incremental_uc"):
        with pytest.raises(ValueError, match="verify LCD_SCS evidence"):
            cli.compare_runs(runs, metric=metric, seed=0)
    runs[0]["capture"]["lcd_scs_evidence"] = evidence
    del runs[0]["rq4"]["haptic_gate_evidence_version"]
    with pytest.raises(ValueError, match="summarize the original capture"):
        cli.compare_runs(runs, metric="rq4.mean_isolated_incremental_uc", seed=0)
    assert cli.compare_runs(runs, metric="rq4.transfer_count", seed=0)


def test_display_maintenance_overlaps_transfer_even_with_d6_low(tmp_path, reva_run):
    probes = reva_run["observations"]["reva"]
    probes["haptic_gate"] = {"start_ms": 0, "end_ms": 6, "high_ms": []}
    joint_scs(tmp_path, reva_run, [(1, 2), (3, 4)], [(-14.028, -14), (1.972, 2), (17.972, 18)])
    write_reva_samples(
        tmp_path,
        [
            (i, ua, "11001001" if i in (1, 3) else "11000001")
            for i, ua in enumerate([10, 100, 10, 30, 10, 10])
        ],
    )
    path = tmp_path / "run.json"
    summary = cli.summarize(save(path, reva_run), chunk_rows=1)
    assert summary["states"][0]["background_ua"] == pytest.approx(10)
    assert [p["overlap"] for p in summary["rq4"]["pulses"]] == [True, False]
    assert summary["rq4"]["mean_isolated_incremental_uc"] == pytest.approx(0.020)
    del probes["lcd_scs"]
    unobserved = cli.summarize(save(path, reva_run))["rq4"]
    assert unobserved["mean_isolated_incremental_uc"] is None
    assert all(p["overlap"] is None for p in unobserved["pulses"])
    joint_scs(tmp_path, reva_run, [(1, 2), (3, 4)], [(1.972, 2)], (0, 6))
    # Trim the original analyzer record down to a single polarity command.
    wire = tmp_path / "logic.csv"
    lines = wire.read_text().splitlines()
    wire.write_text(
        "\n".join(
            [
                lines[0],
                "0,0,0,0,1,0",
                *[r for r in lines[1:] if 0 < Decimal(r.split(",")[0]) < 6],
                "6,0,0,0,1,0",
            ]
        )
    )
    assert cli.summarize(save(path, reva_run))["rq4"] == unobserved


def test_reva_panel_evidence_covers_every_instant(tmp_path, reva_run):
    write_reva_samples(tmp_path, [(i, 10, "11000001") for i in range(6)])
    probes = reva_run["observations"]["reva"]
    path = tmp_path / "run.json"
    for high in ([], [[0, "1.000000000000000001"], ["1.000000000000000002", 6]], [[1, 6]]):
        probes["panel_disp"]["high_ms"] = high
        run = cli.summarize(save(path, reva_run), chunk_rows=1)
        assert run["capture"]["panel_feedback"]["status"] == "mismatch"
        assert "DISP went low" in run["capture"]["panel_feedback"]["reason"]
        assert not run["capture"]["panel_disp_verified"]
    probes["panel_disp"]["high_ms"] = [[0, 1], [1, 6]]
    assert cli.summarize(save(path, reva_run))["capture"]["panel_disp_verified"]
    del probes["panel_disp"]
    missing = cli.summarize(save(path, reva_run))
    assert missing["capture"]["panel_feedback"]["status"] == "unverified"
    assert missing["total"]["charge_uc"] > 0


def test_silent_scs_cannot_certify_a_shown_panel(tmp_path, reva_run):
    write_reva_samples(tmp_path, [(i, 10, "11000001") for i in range(20)])
    probes = reva_run["observations"]["reva"]
    probes["panel_disp"] = {"start_ms": 0, "end_ms": 20, "high_ms": [[0, 20]]}
    probes["lcd_scs"]["end_ms"] = 20
    result = cli.summarize(save(tmp_path / "run.json", reva_run))
    assert result["capture"]["panel_feedback"]["status"] == "unverified"
    assert result["rq4"]["mean_isolated_incremental_uc"] is None


def test_scs_clock_and_shape_on_retained_display(tmp_path, reva_run):
    # No D6 or D3 activity. The physical SCS at 24 ms overlaps only the first D4.
    pulses = [(t, t + Decimal("0.028")) for t in (8, 24, 40, 56)]
    transfers = [(24, 25), (30, 31)]
    bounds = {"start_ms": 0, "end_ms": 64}
    probes = reva_run["observations"]["reva"]
    probes["panel_disp"] = bounds | {"high_ms": [[0, 64]]}
    probes["haptic_gate"] = bounds | {"high_ms": []}
    reva_run["sample_period_s"] = 0.00001
    write_reva_samples(
        tmp_path,
        [
            (
                Decimal(i) / 100,
                20
                + 100 * (2400 <= i < 2500 or 3000 <= i < 3100)
                + 200 * (i % 1600 in range(800, 850)),
                "11001001" if 2400 <= i < 2500 or 3000 <= i < 3100 else "11000001",
            )
            for i in range(6400)
        ],
    )
    path = tmp_path / "run.json"
    joint_scs(tmp_path, reva_run, transfers, pulses, (0, 64))
    verified = cli.summarize(save(path, reva_run), chunk_rows=311)
    assert [p["overlap"] for p in verified["rq4"]["pulses"]] == [True, False]
    assert verified["rq4"]["mean_isolated_incremental_uc"] == pytest.approx(
        verified["rq4"]["pulses"][1]["incremental_charge_uc"]
    )
    del probes["lcd_scs"]
    absent = cli.summarize(save(path, reva_run))
    shift = Decimal("1.1")
    shifted_pulses = [(a + shift, b + shift) for a, b in pulses]
    for shared_reference in (False, True):
        if shared_reference:
            joint_scs(
                tmp_path,
                reva_run,
                [(a + shift, b + shift) for a, b in transfers],
                shifted_pulses,
                (0, 64),
            )
        else:
            probes["lcd_scs"] = bounds | {"high_ms": [[str(a), str(b)] for a, b in shifted_pulses]}
        shifted = cli.summarize(save(path, reva_run))
        for field in ("rq4", "states", "events", "event_counts"):
            assert shifted[field] == absent[field]
        assert shifted["rq4"]["transfer_count"] == 2
        assert shifted["rq4"]["mean_isolated_incremental_uc"] is None
        assert any("FPC feedback" in w for w in shifted["warnings"])

    for bad in (
        [(a, a + Decimal("0.001")) for a, _ in pulses],
        [(0, 64)],
        pulses[:2] + pulses[3:],
        pulses[:2] + [(30, Decimal("30.028"))] + pulses[2:],
    ):
        joint_scs(tmp_path, reva_run, transfers, bad, (0, 64))
        run = cli.summarize(save(path, reva_run))
        assert run["capture"]["panel_feedback"]["status"] != "qualified"
        assert (
            run["rq4"]["transfer_count"] == 2 and run["rq4"]["mean_isolated_incremental_uc"] is None
        )


@pytest.mark.parametrize("chunk_rows", [1, 211])
@pytest.mark.parametrize(
    ("rise", "command", "overlap"),
    [
        ("0.996", "0.8", False),
        ("1.004", "0.8", False),
        ("1.004", "1.1", True),
        ("1.004", "0.982", True),  # Physical overlap ends at the first sampled high.
        ("1.004", "2.008", True),  # SCS touches only the last integrated D4 sample.
    ],
)
def test_d4_sync_samples_points_and_charge_covers_bins(
    tmp_path, reva_run, chunk_rows, rise, command, overlap
):
    rise, command = Decimal(rise), Decimal(command)
    times = [Decimal(i) / 100 for i in range(400)]
    write_reva_samples(
        tmp_path,
        [
            (
                t,
                20 + 80 * (rise <= t < rise + 1),
                "11001001" if rise <= t < rise + 1 else "11000001",
            )
            for t in times
        ],
    )
    reva_run["sample_period_s"] = 0.00001
    reva_run["observations"]["reva"]["haptic_gate"] = {"start_ms": 0, "end_ms": 4, "high_ms": []}
    commands = [(t, t + Decimal("0.028")) for t in (command - 16, command, command + 16)]
    joint_scs(tmp_path, reva_run, [(rise, rise + 1)], commands)
    report = cli.summarize(save(tmp_path / "run.json", reva_run), chunk_rows)["rq4"]
    assert report["lcd_scs_observed"] and report["transfer_count"] == 1
    assert report["pulses"][0]["overlap"] is overlap
    assert (report["mean_isolated_incremental_uc"] is None) is overlap


@pytest.mark.parametrize(
    "reference",
    [
        [],
        [(1.015, 2.015)],
        [(1.004, 2.004), (2.081, 2.082)],
        [(1.004, 2.004), (3.999, 4.003)],
    ],
)
def test_false_or_incomplete_d4_reference_preserves_count_only(tmp_path, reva_run, reference):
    reva_run["sample_period_s"] = 0.00001
    reva_run["observations"]["reva"]["haptic_gate"] = {"start_ms": 0, "end_ms": 4, "high_ms": []}
    write_reva_samples(
        tmp_path,
        [
            (Decimal(i) / 100, 10 + (100 < i <= 200), "11001001" if 100 < i <= 200 else "11000001")
            for i in range(400)
        ],
    )
    joint_scs(tmp_path, reva_run, reference, [(-1, -0.972), (15, 15.028)], (-2, 16))
    report = cli.summarize(save(tmp_path / "run.json", reva_run))["rq4"]
    assert not report["lcd_scs_observed"]
    assert report["transfer_count"] == 1 and report["mean_isolated_incremental_uc"] is None
    assert report["window_incremental_charge_uc"] is not None


def test_reusing_joint_analyzer_export_across_formal_runs(tmp_path, reva_run):
    reva_run.update(rq="RQ4", source_recording="panel.csv", condition="retained", workload="mixed")
    reva_run["metadata"].update(phase="formal-frozen", board_id="test-board")
    reva_run["observations"]["reva"]["haptic_gate"] = {"start_ms": 0, "end_ms": 7, "high_ms": []}
    path = tmp_path / "run.json"
    runs = []
    for i in range(20):
        role = "candidate" if i % 2 else "baseline"
        reva_run.update(pair_id=str(i // 2), role=role, variant=role, run_id=f"run-{i}")
        write_reva_samples(
            tmp_path,
            [
                (t, 10 + i + 50 * (t in (2, 4)), "11001001" if t in (2, 4) else "11000001")
                for t in range(7)
            ],
        )
        command = Decimal(i) / 1000 + (2 if role == "candidate" else 1)
        pulses = [(t, t + Decimal("0.028")) for t in (command, command + 16)]
        joint_scs(tmp_path, reva_run, [(2, 3), (4, 5)], pulses, (-1, 20))
        runs.append(cli.summarize(save(path, reva_run)))
        if i == 0:
            (tmp_path / "baseline-logic.csv").write_bytes((tmp_path / "logic.csv").read_bytes())
    # A different PPK2 recording has the same D4. The wrong source clears a real collision.
    reva_run["observations"]["reva"]["lcd_scs"]["fpc_edge_csv"] = "baseline-logic.csv"
    source = tmp_path / "baseline-logic.csv"
    source.write_bytes(source.read_bytes().replace(b"-1,0,0", b"-2,0,0").replace(b"\n", b"\r\n"))
    foreign = cli.summarize(save(path, reva_run))
    assert runs[-1]["rq4"]["pulses"][0]["overlap"] and not foreign["rq4"]["pulses"][0]["overlap"]
    assert foreign["capture"]["source_sha256"] != runs[0]["capture"]["source_sha256"]
    assert (
        foreign["capture"]["lcd_scs_evidence"]["sha256"]
        != runs[0]["capture"]["lcd_scs_evidence"]["sha256"]
    )
    for metric in ("rq4.mean_isolated_incremental_uc", "rq4.window_incremental_charge_uc"):
        assert cli.compare_runs(runs, metric=metric, seed=1)[0]["pairs"] == 10
        with pytest.raises(ValueError, match="reused LCD_SCS analyzer window"):
            cli.compare_runs([*runs[:-1], foreign], metric=metric, seed=1)
        stale = runs[-1] | {
            "capture": runs[-1]["capture"]
            | {"lcd_scs_evidence": runs[0]["capture"]["lcd_scs_evidence"]}
        }
        with pytest.raises(ValueError, match="qualified FPC"):
            cli.compare_runs([*runs[:-1], stale], metric=metric, seed=1)
    assert foreign["rq4"]["transfer_count"] == 2
    with pytest.raises(ValueError, match="reused LCD_SCS"):
        cli.compare_runs([*runs[:-1], foreign], metric="rq4.transfer_count", seed=1)


def test_disjoint_charge_windows_on_one_analyzer_clock(tmp_path, reva_run):
    reva_run.update(rq="RQ4", condition="retained", workload="mixed")
    probes = reva_run["observations"]["reva"]
    probes["panel_disp"] = {"start_ms": 0, "end_ms": 16, "high_ms": [[0, 16]]}
    probes["haptic_gate"] = {"start_ms": 0, "end_ms": 16, "high_ms": []}
    joint_scs(
        tmp_path,
        reva_run,
        [(i, i + 1) for i in (1, 5, 9, 13)],
        [(0, 0.028), (16, 16.028)],
        (-1, 17),
    )

    def window(i, start):
        role = "candidate" if i % 2 else "baseline"
        reva_run.update(pair_id=str(i // 2), role=role, variant=role, run_id=f"run-{i}")
        write_reva_samples(
            tmp_path,
            [
                (t, 10 + i + 50 * (t % 4 == 1), "11001001" if t % 4 == 1 else "11000001")
                for t in range(start, start + 4)
            ],
        )
        return cli.summarize(save(tmp_path / "run.json", reva_run))

    runs = [window(i, 4 * i) for i in range(4)]
    partial = window(1, 3)
    for metric in ("rq4.mean_isolated_incremental_uc", "rq4.window_incremental_charge_uc"):
        assert cli.compare_runs(runs, metric=metric, seed=1)[0]["pairs"] == 2
        with pytest.raises(ValueError, match="overlapping or reused"):
            cli.compare_runs([runs[0], partial, *runs[2:]], metric=metric, seed=1)


@pytest.fixture
def scope_view(tmp_path, reva_run):
    reva_run.update(rq="RQ4", source_recording="panel.csv", condition="rest", workload="mixed")
    reva_run["metadata"].update(phase="formal-frozen", board_id="test-board")
    probes = reva_run["observations"]["reva"]
    probes["panel_disp"] = {"start_ms": 0, "end_ms": 82, "high_ms": [[0, 82]]}
    probes["haptic_gate"] = {"start_ms": 0, "end_ms": 82, "high_ms": []}
    transfers = [(24, 25), (31, 32)]

    def summarize_view(i, tag, phase, *, end, last_shift=0, start_sample=0, condition="rest"):
        role = "candidate" if i % 2 else "baseline"
        reva_run.update(
            run_id=tag, role=role, variant=role, pair_id=str(i // 2), condition=condition
        )
        # Separate PPK2 inputs, including the two arms that accidentally select one logic trace.
        offset = i + 30 * (condition != "rest")
        write_reva_samples(
            tmp_path,
            [
                (t, 10 + offset + 50 * (t in (24, 31)), "11001001" if t in (24, 31) else "11000001")
                for t in range(start_sample, start_sample + 64)
            ],
        )
        rises = [Decimal(t) + phase for t in (8, 24, 40, 56)]
        if end > 73:
            rises.append(Decimal(72) + phase + last_shift)
        pulses = [(a, a + Decimal("0.028")) for a in rises]
        joint_scs(tmp_path, reva_run, transfers, pulses, (0, end))
        source = tmp_path / f"{tag}.edges.csv"
        (tmp_path / "logic.csv").rename(source)
        probes["lcd_scs"]["fpc_edge_csv"] = source.name
        result = cli.summarize(save(tmp_path / "run.json", reva_run))
        return json.loads(json.dumps(result))

    return summarize_view


@pytest.fixture
def independent_scopes(scope_view):
    runs = []
    for i in range(20):
        base_phase = Decimal("1.1") + Decimal(i // 2) / 1000
        phase = Decimal(i) / 1000 if i % 2 else base_phase
        end = 64 if i % 2 else 82
        runs.append(scope_view(i, f"run-{i}", phase, end=end))
    return runs


SCOPE_METRICS = ("rq4.mean_isolated_incremental_uc", "rq4.window_incremental_charge_uc")


def test_scope_independence_is_checked_within_each_condition(independent_scopes, scope_view):
    other = []
    for i in range(20):
        phase = Decimal(i) / 1000 if i % 2 else Decimal("1.1") + Decimal(i // 2) / 1000
        other.append(scope_view(i, f"other-{i}", phase, end=64 if i % 2 else 82, condition="idle"))
    for metric in SCOPE_METRICS:
        reports = cli.compare_runs(independent_scopes + other, metric=metric, seed=1)
        assert [r["pairs"] for r in reports] == [10, 10]
        assert not any(r["warnings"] for r in reports)


def test_formal_charge_checks_cropped_views_of_one_recording(
    tmp_path, independent_scopes, scope_view
):
    reused = list(independent_scopes)
    for i in range(1, 20, 2):
        base_phase = Decimal("1.1") + Decimal(i // 2) / 1000
        assert reused[i]["rq4"]["pulses"][0]["overlap"]
        reused[i] = scope_view(i, f"short-{i}", base_phase, end=64)
        assert not reused[i]["rq4"]["pulses"][0]["overlap"]

    # The scope phase agrees on [0, 64); only the longer view sees the command after 72 ms.
    evidence = [r["capture"]["lcd_scs_evidence"] for r in reused]
    assert len({e["source_edges_sha256"] for e in evidence}) == 20
    assert len({e["window_edges_sha256"] for e in evidence}) == 10
    assert len({r["capture"]["source_sha256"] for r in reused}) == 20
    originals = [tmp_path / f"{r['run_id']}.edges.csv" for r in reused]
    for metric in SCOPE_METRICS:
        for sources in ([], originals):
            with pytest.raises(ValueError, match="distinguishable acquisition evidence"):
                cli.compare_runs(reused, metric=metric, seed=1, lcd_scs_sources=sources)
    assert all(r["rq4"]["transfer_count"] == 2 for r in reused)
    with pytest.raises(ValueError, match="distinguishable acquisition evidence"):
        cli.compare_runs(reused, metric="rq4.transfer_count", seed=1)
    pilot = [r | {"metadata": r["metadata"] | {"phase": "pilot"}} for r in reused[:4]]
    assert any(
        "distinguishable acquisition evidence" in warning
        for warning in cli.compare_runs(pilot, metric="rq4.window_incremental_charge_uc", seed=1)[
            0
        ]["warnings"]
    )

    # Different integration bounds also overlap. The extra post-window command
    # in the longer export cannot identify the acquisition of the shorter view.
    partial = scope_view(1, "partial", Decimal("1.1"), end=67, start_sample=2)
    with pytest.raises(ValueError, match="distinguishable acquisition evidence"):
        cli.compare_runs(
            [independent_scopes[0], partial, *independent_scopes[2:]],
            metric=SCOPE_METRICS[0],
            seed=1,
        )


def test_compare_uses_hash_matched_originals_to_distinguish_scopes(
    tmp_path, independent_scopes, scope_view
):
    # These two scopes genuinely differ after the PPK2 window, within BOTH
    # observations. The hash-matched original lets compare check that shared interval.
    shifted = scope_view(1, "shifted", Decimal("1.1"), end=80, last_shift=Decimal("0.1"))
    needs_original = [independent_scopes[0], shifted, *independent_scopes[2:]]
    for metric in SCOPE_METRICS:
        with pytest.raises(ValueError, match="--lcd-scs-source"):
            cli.compare_runs(
                needs_original,
                metric=metric,
                seed=1,
                lcd_scs_sources=[tmp_path / "run-1.edges.csv"],
            )
        assert (
            cli.compare_runs(
                needs_original,
                metric=metric,
                seed=1,
                lcd_scs_sources=[tmp_path / "run-0.edges.csv"],
            )[0]["pairs"]
            == 10
        )
    for run in needs_original:
        save(tmp_path / f"{run['run_id']}.summary.json", run)
    output = tmp_path / "report.json"
    assert (
        cli.main(
            [
                "compare",
                str(tmp_path / "*.summary.json"),
                "--metric",
                "rq4.window_incremental_charge_uc",
                "--lcd-scs-source",
                str(tmp_path / "run-0.edges.csv"),
                "-o",
                str(output),
            ]
        )
        == 0
    )
    assert json.loads(output.read_text())[0]["warnings"] == []


def test_cached_scope_ranges_and_originals_agree(tmp_path, independent_scopes):
    # Version 2 has the file and PPK2 bindings, but no equal-range hashes.
    legacy = json.loads(json.dumps(independent_scopes))
    for run in legacy:
        old = run["capture"]["lcd_scs_evidence"]
        old["version"] = 2
        del old["window_edges_sha256"], old["source_bounds_ms"]
    paths = [tmp_path / f"{r['run_id']}.edges.csv" for r in legacy]
    for supplied in ([], paths):
        with pytest.raises(ValueError, match="qualified FPC"):
            cli.compare_runs(legacy, metric=SCOPE_METRICS[0], seed=1, lcd_scs_sources=supplied)
    corrupted = json.loads(json.dumps(independent_scopes))
    cached = corrupted[0]["capture"]["lcd_scs_evidence"]
    cached["window_edges_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="qualified FPC"):
        cli.compare_runs(corrupted, metric=SCOPE_METRICS[1], seed=1)
    # Even a consistently re-serialized cache must agree with the actual file.
    corrupted[0]["capture"]["panel_feedback"]["scope_evidence_sha256"] = evidence_digest(cached)
    with pytest.raises(ValueError, match="disagrees with its original"):
        cli.compare_runs(corrupted, metric=SCOPE_METRICS[1], seed=1, lcd_scs_sources=paths[:1])
    cached["source_bounds_ms"] = ["0", "63"]
    with pytest.raises(ValueError, match="qualified FPC"):
        cli.compare_runs(corrupted, metric=SCOPE_METRICS[1], seed=1)


def test_rq4_formal_total_validates_quality_without_trial_observations(tmp_path, reva_run):
    reva_run["metadata"]["phase"] = "formal-frozen"
    reva_run.update(rq="RQ4", source_recording="panel.csv", condition="retained", workload="mixed")
    del reva_run["observations"]["rq4"]
    del reva_run["observations"]["reva"]["lcd_scs"]
    path = tmp_path / "run.json"
    runs = []
    for pair in range(10):
        for role in ("baseline", "candidate"):
            reva_run.update(pair_id=str(pair), run_id=f"{pair}-{role}", role=role, variant=role)
            write_reva_samples(tmp_path, [(i, 10 + len(runs), "11000001") for i in range(10)])
            runs.append(cli.summarize(save(path, reva_run)))
    with pytest.raises(ValueError, match="qualified FPC"):
        cli.compare_runs(runs, metric="total.charge_uc", seed=1)
    for field, stamp, levels in (
        ("gap_count", None, "11000001"),
        ("irregular_steps", 4.5, "11000001"),
        ("marker_mixed_samples", 5, "11X00001"),
        ("marker_undriven_samples", 5, "11-00001"),
    ):
        rows = [(i, 10, "11000001") for i in range(10)]
        rows[5:6] = [] if stamp is None else [(stamp, 10, levels)]
        write_reva_samples(tmp_path, rows)
        with pytest.raises(ValueError, match="continuous sampling"):
            cli.summarize(path)
        for old in (1, None):
            capture = runs[-1]["capture"].copy()
            capture[field] = old
            with pytest.raises(ValueError, match=field):
                cli.compare_runs(runs[:-1] + [runs[-1] | {"capture": capture}], seed=1)


def test_formal_rq4_total_includes_last_sample_and_accepts_a_planned_crop(tmp_path, reva_run):
    reva_run.update(
        rq="RQ4",
        source_recording="source.csv",
        condition="retained",
        workload="fixed",
        sample_period_s=0.0001,
    )
    del reva_run["observations"]["rq4"]
    # Test whole-source and crop integrity independently of glass qualification.
    reva_run["metadata"]["board_rev"] = "fixture-board"
    reva_run["markers"] = json.loads(
        (Path(cli.__file__).parent / "compact-revA-markers.json").read_text()
    )
    del reva_run["observations"]["reva"]
    meta = reva_run["metadata"]
    meta["phase"] = "formal-frozen"
    path, csv, source = tmp_path / "run.json", tmp_path / "panel.csv", tmp_path / "source.csv"
    complete, cropped = [], []
    for i in range(20):
        role = "candidate" if i % 2 else "baseline"
        reva_run.update(pair_id=str(i // 2), role=role, variant=role, run_id=f"run-{i}")
        # Independent recordings with the same pair total, a 100 us final peak,
        # and different acquisition origins on the PPK2 clock.
        origin = i
        rows = [
            (
                origin + Decimal(t) / 10,
                10 + i // 2 + (i % 2) * ((t == 0) - (t == 1)) + 5000 * (t == 639),
                "11000001",
            )
            for t in range(640)
        ]
        write_reva_samples(tmp_path, rows)
        source.write_bytes(csv.read_bytes())
        meta.pop("rq4_charge_window_ms", None)
        complete.append(cli.summarize(save(path, reva_run)))
        meta["rq4_charge_window_ms"] = [str(origin + Decimal("0.1")), origin + 64]
        write_reva_samples(tmp_path, rows[1:])
        cropped.append(cli.summarize(save(path, reva_run)))
    for metric in ("total.charge_uc", "total.charge_mah"):
        result = cli.compare_runs(complete, seed=1, metric=metric)[0]
        assert result["pairs"] == 10 and result["mean_difference"] == pytest.approx(0)
        assert cli.compare_runs(cropped, seed=1, metric=metric)[0]["pairs"] == 10

    # Re-export without the final peak. Checking just the retained CSV rows still succeeds.
    write_reva_samples(tmp_path, rows[:-1])
    meta["rq4_charge_window_ms"] = [origin, origin + 64]
    with pytest.raises(ValueError, match="frozen rq4_charge_window_ms"):
        cli.summarize(save(path, reva_run))
    del meta["rq4_charge_window_ms"]
    with pytest.raises(ValueError, match="complete source CSV"):
        cli.summarize(save(path, reva_run))
    meta["phase"] = "pilot"
    old = cli.summarize(save(path, reva_run))
    old["metadata"]["phase"] = "formal-frozen"
    assert old["capture"]["source_check"] == "verified-csv-window"
    assert old["capture"]["samples"] == 639
    with pytest.raises(ValueError, match="complete source CSV"):
        cli.compare_runs([*complete[:-1], old], seed=1)
    # Even an independently recorded whole CSV of a different duration cannot fill the pair.
    reva_run["source_recording"] = reva_run["capture"]
    meta["phase"] = "formal-frozen"
    short = cli.summarize(save(path, reva_run))
    with pytest.raises(ValueError, match="equal fixed window durations"):
        cli.compare_runs([*complete[:-1], short], seed=1)

    # An opaque native hash identifies the acquisition. Only the planned bounds specify the crop.
    write_reva_samples(tmp_path, rows)
    reva_run["source_recording"] = "native.ppk2"
    (tmp_path / "native.ppk2").write_bytes(b"synthetic native source for a hashing test")
    with pytest.raises(ValueError, match="complete source CSV"):
        cli.summarize(save(path, reva_run))
    reva_run["observations"]["rq4"] = {}
    native = cli.summarize(save(path, reva_run))
    assert native["rq4"]["transfer_count"] == 0
    assert any("rq4_charge_window_ms" in message for message in native["warnings"])
    with pytest.raises(ValueError, match="complete source CSV"):
        cli.compare_runs([*complete[:-1], native], seed=1)
    meta["rq4_charge_window_ms"] = [origin, origin + 64]
    native = cli.summarize(save(path, reva_run))
    assert cli.compare_runs([*complete[:-1], native], seed=1)[0]["pairs"] == 10


def test_scs_must_account_for_all_packets_in_a_d6_frame(tmp_path, reva_run):
    transfers = [(45, 46)]
    commands = [(t, t + Decimal("0.028")) for t in (8, 24, 40, 56)]
    starts = [Decimal("9.01") + Decimal("1.32") * i for i in range(10)] + [
        Decimal("24.10") + Decimal("1.32") * i for i in range(11)
    ]
    rows = [(t, t + Decimal("1.308")) for t in starts]
    reva_run["sample_period_s"] = 0.0001
    probes = reva_run["observations"]["reva"]
    probes["panel_disp"] = {"start_ms": 0, "end_ms": 64, "high_ms": [[0, 64]]}
    probes["haptic_gate"] = {"start_ms": 0, "end_ms": 64, "high_ms": []}
    write_reva_samples(
        tmp_path,
        [
            (
                Decimal(i) / 10,
                110 if 450 <= i < 460 else 10,
                "11001001" if 450 <= i < 460 else "11000011" if 90 <= i < 390 else "11000001",
            )
            for i in range(640)
        ],
    )
    for packets, verified in (
        (rows, True),
        (rows[:-1], False),
        (rows + [(42, Decimal("43.308"))], False),
        (rows[:-1] + [(38, Decimal("39.308"))], False),
    ):
        joint_scs(tmp_path, reva_run, transfers, commands + packets, (0, 64))
        summary = cli.summarize(save(tmp_path / "run.json", reva_run))
        result = summary["rq4"]
        assert result["lcd_scs_observed"] is verified
        assert (result["mean_isolated_incremental_uc"] is not None) is verified
        assert result["transfer_count"] == 1
        if verified:
            # Version 2 checked rounded timestamps and did not retain the D6 low samples.
            evidence = summary["capture"]["lcd_scs_evidence"]
            evidence["version"] = 2
            del evidence["source_bounds_ms"], evidence["window_edges_sha256"]
            with pytest.raises(ValueError, match="sampled D6 frame bounds"):
                lcd_scs.check_independent_windows([summary], {})


@pytest.mark.parametrize("chunk_rows", [901, 6400])
def test_d6_packet_train_uses_sampled_low_bounds(tmp_path, reva_run, chunk_rows):
    # At 100 kS/s the physical D6 rise at 9.0005 ms first reads high at
    # 9.010 ms. The first packet can already be on the wire at that sample.
    reva_run["sample_period_s"] = 0.00001
    probes = reva_run["observations"]["reva"]
    probes["panel_disp"] = {"start_ms": 0, "end_ms": 64, "high_ms": [[0, 64]]}
    probes["haptic_gate"] = {"start_ms": 0, "end_ms": 64, "high_ms": []}
    tiny = Decimal("0.000000000000000001")
    rows = [
        (
            Decimal(i) / 100 + (tiny if i in (900, 3900) else 0),
            110 if 4500 <= i < 4600 else 10,
            "11001001" if 4500 <= i < 4600 else "11000011" if 901 <= i < 3900 else "11000001",
        )
        for i in range(6400)
    ]
    write_reva_samples(tmp_path, rows)
    start = Decimal("9.0095")
    subsequent = [start + Decimal("1.32") * j for j in range(1, 10)] + [
        Decimal("24.1") + Decimal("1.32") * j for j in range(10)
    ]
    width = Decimal("1.308")
    commands = [(t, t + Decimal("0.028")) for t in (8, 24, 40, 56)]
    before, after = rows[900][0], rows[3900][0]
    for first, last, valid in (
        (before + tiny, after, True),
        (before, after, False),
        (before - tiny, after, False),
        (start, after + tiny, False),
        (start, Decimal("38.604"), True),
    ):
        starts = [first, *subsequent, last - width]
        packets = [(t, t + width) for t in starts]
        assert len(packets) == 21
        joint_scs(tmp_path, reva_run, [(45, 46)], commands + packets, (0, 64))
        result = cli.summarize(save(tmp_path / "run.json", reva_run), chunk_rows)["rq4"]
        assert result["lcd_scs_observed"] is valid
        assert (result["mean_isolated_incremental_uc"] is not None) is valid
        assert result["transfer_count"] == 1
    for unresolved in ("X", "-"):
        rows[901] = (rows[901][0], 10, f"110000{unresolved}1")
        write_reva_samples(tmp_path, rows)
        with pytest.raises(ValueError, match="resolved levels"):
            cli.summarize(save(tmp_path / "run.json", reva_run), chunk_rows)


@pytest.mark.parametrize(
    "metric", ["rq4.window_incremental_charge_uc", "rq4.mean_isolated_incremental_uc"]
)
def test_rq4_background_grid_and_controls_across_pairs(tmp_path, reva_run, metric):
    reva_run.update(rq="RQ4", condition="retained", workload="mixed")
    reva_run["metadata"]["board_id"] = "unit-1"
    reva_run["observations"]["reva"]["haptic_gate"] = {"start_ms": 0, "end_ms": 4, "high_ms": []}
    path = tmp_path / "run.json"
    runs = []
    for pair in ("first", "second"):
        for role in ("baseline", "candidate"):
            joint_scs(tmp_path, reva_run, [(2, 3)], phase_ms=Decimal(len(runs)) / 10)
            reva_run.update(pair_id=pair, role=role, variant=role, run_id=f"{pair}-{role}")
            write_reva_samples(
                tmp_path,
                [
                    (i, 10 + len(runs) + 100 * (i == 2), "11001001" if i == 2 else "11000001")
                    for i in range(4)
                ],
            )
            runs.append(cli.summarize(save(path, reva_run)))
    assert cli.compare_runs(runs, metric=metric, seed=1)
    write_reva_samples(
        tmp_path,
        [
            (
                Decimal(i) / 100,
                13 + 100 * (200 <= i < 300),
                "11001001" if 200 <= i < 300 else "11000001",
            )
            for i in range(400)
        ],
    )
    reva_run["sample_period_s"] = 0.00001
    finer = cli.summarize(save(path, reva_run))
    with pytest.raises(ValueError, match="sampling period"):
        cli.compare_runs(runs[:-1] + [finer], metric=metric, seed=1)
    for field, other in (("board_rev", "nrf52840-dk"), ("board_id", "unit-2")):
        other_pair = [r | {"metadata": r["metadata"] | {field: other}} for r in runs[2:]]
        with pytest.raises(ValueError, match=field):
            cli.compare_runs(runs[:2] + other_pair, metric=metric, seed=1)


@pytest.mark.parametrize("unmatched_probe", ["haptic_gate", "lcd_scs"])
def test_reva_window_charge_requires_matched_background_probes(tmp_path, reva_run, unmatched_probe):
    reva_run.update(rq="RQ4", condition="resting", workload="idle")
    runs = []
    for pair in ("a", "b"):
        for role in ("baseline", "candidate"):
            offset = len(runs)
            write_reva_samples(
                tmp_path,
                [
                    (i, ua + offset, "11001001" if i == 2 else "11000001")
                    for i, ua in enumerate([10, 90, 100, 10])
                ],
            )
            probes = reva_run["observations"]["reva"]
            probes["haptic_gate"] = {"start_ms": 0, "end_ms": 4, "high_ms": [[1, 2]]}
            joint_scs(tmp_path, reva_run, [(2, 3)], phase_ms=Decimal(offset) / 10)
            if role == "candidate":
                del probes[unmatched_probe]
            reva_run.update(pair_id=pair, role=role, variant=role, run_id=f"{pair}-{role}")
            runs.append(cli.summarize(save(tmp_path / "run.json", reva_run)))
    with pytest.raises(ValueError, match="same HAPTIC_EN and LCD_SCS"):
        cli.compare_runs(runs, metric="rq4.window_incremental_charge_uc", seed=0)
    assert cli.compare_runs(runs, metric="rq4.transfer_count", seed=0)
    del runs[0]["capture"]["panel_disp_verified"]
    with pytest.raises(ValueError, match="continuous panel_disp"):
        cli.compare_runs(runs, seed=0)


@pytest.fixture
def bench(tmp_path):
    markers = Path(__file__).resolve().parents[3] / "firmware/app/ppk2-markers.json"
    rows = ["Timestamp(ms),Current(uA),D0-D7"]
    for t in range(4001):
        state = 3
        if 100 <= t < 200 or 1050 <= t < 2000:
            state = 1
        if 200 <= t < 300:
            state = 2
        transfer = 350 <= t < 370 or 380 <= t < 390
        haptic = 355 <= t < 360
        button = 500 <= t < 650
        ua = {1: 20, 2: 5, 3: 10}[state] + transfer * 100 + haptic * 200 + button * 30
        mask = state | (button << 2) | (haptic << 3) | (transfer << 4)
        levels = f"{mask:08b}"[::-1]
        rows.append(f"{t},{ua},{levels}")
    (tmp_path / "trace.csv").write_text("\n".join(rows), encoding="utf-8")
    manifest = {
        "capture": "trace.csv",
        "run_id": "sim",
        "sample_period_s": 0.001,
        "markers": json.loads(markers.read_text()),
        "metadata": {
            "board_rev": "synthetic",
            "firmware_sha": "abcdef0",
            "phase": "pilot",
            "phone_model": "sim",
            "os_version": "sim",
            "supply_v": 3.7,
            "ambient_temp_c": 20,
        },
        "observations": {
            "rq3": {
                "timeout_ms": 100,
                "trials": [
                    {"depart_ms": 90.5, "return_ms": 250.5},
                    {"depart_ms": 1040, "return_ms": 1250},
                ],
            },
            "rq4": {
                "freshness_limit_ms": 50,
                "updates": [
                    {"due_ms": 320, "received_ms": 371, "transfer_index": 1},
                    {"due_ms": 321, "received_ms": 371, "transfer_index": 1},
                    {"due_ms": 400, "received_ms": None},
                ],
            },
            "responses": {
                "source": "firmware-proxy",
                "trials": [
                    {
                        "kind": "button",
                        "request_ms": {"marker": "button", "index": 1, "edge": "rise"},
                        "response_ms": {"marker": "button", "index": 1, "edge": "fall"},
                    },
                    {
                        "kind": "find",
                        "request_ms": 345,
                        "response_ms": {"marker": "haptic", "index": 1, "edge": "rise"},
                    },
                    {"kind": "find", "request_ms": 400, "response_ms": None},
                ],
            },
        },
    }
    return tmp_path, manifest


@pytest.mark.parametrize("chunk", [1, 355, 5000])
def test_charge_windows_onsets_and_chunk_boundaries(bench, chunk):
    root, raw = bench
    s = cli.summarize(save(root / "run.json", raw), chunk_rows=chunk)
    first, second = s["rq3"]["trials"]
    assert first["apart_charge_uc"] == pytest.approx((9.5 * 10 + 100 * 20 + 50.5 * 5) / 1000)
    assert first["state_at_return"] == "adv_slow"
    assert first["recovery_ms"] == 49.5 and second["recovery_ms"] is None
    assert s["rq3"]["timeouts"] == 1 and s["rq3"]["mean_recovery_ms"] == 49.5
    rq4 = s["rq4"]
    assert rq4["transfer_count"] == 2
    assert [p["overlap"] for p in rq4["pulses"]] == [True, False]
    assert [p["incremental_charge_uc"] for p in rq4["pulses"]] == pytest.approx([3, 1])
    assert rq4["mean_isolated_incremental_uc"] == pytest.approx(1)
    assert rq4["max_delivered_age_ms"] == 51 and rq4["freshness_failures"] == 2
    assert rq4["undelivered"] == 1 and rq4["max_observed_hold_ms"] == 30
    assert s["responses"]["by_kind"]["button"]["latencies_ms"] == [150]
    assert s["responses"]["by_kind"]["find"]["latencies_ms"] == [10, None]


def test_cli_compare_and_response_criteria(bench, capsys):
    root, raw = bench
    raw.update(rq="RQ3", workload="bench", condition="after-switch")
    outputs = []
    capture = root / raw["capture"]
    trace = capture.read_text()
    for i in range(2):
        for role in ("baseline", "candidate"):
            name = f"{role}-{i}"
            raw.update(role=role, variant=role, run_id=name, pair_id=str(i))
            # Distinct acquisitions with identical timed events.
            capture.write_text(f"{trace}\n4001,{len(outputs) + 1},00000000\n")
            file = root / f"{name}.summary.json"
            assert cli.main(["summarize", str(save(root / "run.json", raw)), "-o", str(file)]) == 0
            outputs.append(str(file))
    for metric in (
        "rq3.apart_charge_uc",
        "rq3.timeouts",
        "rq4.transfer_count",
        "rq4.mean_isolated_incremental_uc",
        "rq4.max_delivered_age_ms",
    ):
        assert cli.main(["compare", *outputs, "--metric", metric]) == 0
        [report] = json.loads(capsys.readouterr().out)
        assert report["mean_difference_ci"] == [0, 0] and report["pairs"] == 2
    assert cli.main(["response-criteria", *outputs]) == 0
    reports = json.loads(capsys.readouterr().out)
    assert len(reports) == 4
    find = next(r for r in reports if r["kind"] == "find")
    assert find["runs"] == 2 and find["trials"] == 4 and find["timeouts"] == 2
    assert find["success_rate_ci"] == [0.5, 0.5] and find["physical_target_met"] is None
    assert cli.main(["response-criteria", outputs[0], outputs[0]]) == 1
    assert "duplicate run" in capsys.readouterr().err


def test_physical_response_thresholds(bench, capsys):
    root, raw = bench
    raw["observations"] = {
        "responses": {
            "source": "physical",
            "trials": [
                {"kind": "find", "request_ms": 320, "response_ms": 2320},
                {"kind": "find", "request_ms": 340, "response_ms": 2340.1},
                *[
                    {"kind": "button", "request_ms": t * 160, "response_ms": t * 160 + 150}
                    for t in range(19)
                ],
                {"kind": "button", "request_ms": 3200, "response_ms": None},
            ],
        }
    }
    out = root / "summary.json"
    assert cli.main(["summarize", str(save(root / "r.json", raw)), "-o", str(out)]) == 0
    assert cli.main(["response-criteria", str(out)]) == 0
    find, button = json.loads(capsys.readouterr().out)
    assert find["successes"] == 1 and find["observed_rate_meets_target"] is False
    assert button["success_rate"] == 0.95 and button["observed_rate_meets_target"] is True
    for group in (button, find):
        assert group["physical_target_met"] is None and group["success_rate_ci"] is None


def test_formal_response_verdict_needs_independent_physical_runs(bench):
    root, raw = bench
    raw["metadata"]["phase"] = "formal-frozen"
    raw["source_recording"] = raw["capture"]
    raw["observations"] = {
        "responses": {
            "source": "physical",
            "trials": [{"kind": "button", "request_ms": 0, "response_ms": 100}],
        }
    }
    runs = []
    for i in range(10):
        raw["run_id"] = f"synthetic-test-{i}"
        # Distinct generated captures exercise the physical observation format.
        (root / "trace.csv").write_text(
            "Timestamp(ms),Current(uA),D0-D7\n"
            + "".join(f"{t},{10 + i},11000000\n" for t in range(151))
        )
        runs.append(cli.summarize(save(root / "formal.json", raw)))
    assert cli.trials.response_criteria(runs, 0, 100)[0]["physical_target_met"] is None
    for run in runs:
        run["condition"] = "bench-button"
    assert cli.trials.response_criteria(runs[:9], 0, 100)[0]["physical_target_met"] is None
    assert cli.trials.response_criteria(runs, 0, 100)[0]["physical_target_met"] is True
    split = [run | {"condition": "desk" if i < 5 else "in-bag"} for i, run in enumerate(runs)]
    assert all(
        row["physical_target_met"] is None for row in cli.trials.response_criteria(split, 0, 100)
    )
    with pytest.raises(ValueError, match="duplicate raw capture"):
        cli.trials.response_criteria([*runs, runs[0] | {"run_id": "renamed"}], 0, 100)

    # Re-serialize the same samples using a different supported logic layout.
    first = runs[-1]
    raw["run_id"] = "reformatted"
    raw["capture"] = raw["source_recording"] = "separate-lines.csv"
    (root / raw["capture"]).write_text(
        "Timestamp(ms),Current(uA),D0,D1,D2,D3,D4,D5,D6,D7\n"
        + "".join(f"{t}.0,19.00,1,1,0,0,0,0,0,0\n" for t in range(151))
    )
    second = cli.summarize(save(root / "reformatted.json", raw), chunk_rows=1)
    assert first["capture"]["sha256"] != second["capture"]["sha256"]
    assert first["capture"]["samples_sha256"] == second["capture"]["samples_sha256"]
    for phase in ("formal-frozen", "pilot"):
        for run in (first, second):
            run["metadata"]["phase"] = phase
        with pytest.raises(ValueError, match="duplicate raw capture"):
            cli.trials.response_criteria([first, second], 0, 100)


def test_deadlines_use_recorded_decimal_milliseconds(bench):
    root, raw = bench
    raw["observations"] = {
        "responses": {
            "source": "synthetic",
            "trials": [
                {"kind": "button", "request_ms": 106.1, "response_ms": 256.1},
                {"kind": "button", "request_ms": 306.1, "response_ms": 456.100001},
                {"kind": "find", "request_ms": 48.01, "response_ms": 2048.01},
            ],
        },
        "rq4": {
            "freshness_limit_ms": 50,
            "updates": [
                {"due_ms": 320.01, "received_ms": 370.01},
                {"due_ms": 360.02, "received_ms": 410.020001},
            ],
        },
    }
    summary = cli.summarize(save(root / "decimal.json", raw))
    by_kind = summary["responses"]["by_kind"]
    assert by_kind["button"]["successes"] == 1 and by_kind["find"]["successes"] == 1
    assert by_kind["find"]["latencies_ms"] == [2000]
    assert summary["rq4"]["freshness_failures"] == 1


@pytest.mark.parametrize(
    ("update", "message"),
    [
        ({"due_ms": 120, "received_ms": 140}, "established link"),
        ({"due_ms": 300, "received_ms": 320}, "no transfer"),
        ({"due_ms": 340, "received_ms": 2200}, "no transfer"),
        ({"due_ms": 340, "received_ms": 2200, "transfer_index": 1}, "share a connection"),
    ],
)
def test_freshness_rejects_receipts_without_matching_link_traffic(bench, update, message):
    root, raw = bench
    raw["observations"] = {"rq4": {"freshness_limit_ms": 50, "updates": [update]}}
    with pytest.raises(ValueError, match=message):
        cli.summarize(save(root / "run.json", raw))


@pytest.mark.parametrize("older_receipt", [None, 390])
def test_newer_full_snapshot_cannot_arrive_before_the_first_receipt_of_older_state(
    bench, older_receipt
):
    root, raw = bench
    raw["observations"] = {
        "rq4": {
            "freshness_limit_ms": 50,
            "updates": [
                {"due_ms": 335, "received_ms": 370},
                {"due_ms": 310, "received_ms": older_receipt},
            ],
        }
    }
    with pytest.raises(ValueError, match="supersedes"):
        cli.summarize(save(root / "updates.json", raw))


def test_hold_for_a_missing_update_requires_a_connected_submission(bench):
    root, raw = bench
    capture = root / raw["capture"]
    capture.write_text(capture.read_text().replace("150,20,10000000", "150,25,10001000"))
    raw["observations"] = {
        "rq4": {
            "freshness_limit_ms": 50,
            "updates": [{"due_ms": 110, "received_ms": None, "transfer_index": 1}],
        }
    }
    with pytest.raises(ValueError, match="established link at submission"):
        cli.summarize(save(root / "hold.json", raw))


@pytest.mark.parametrize("explicit", [(), (0,), (1,), (0, 1)])
def test_first_receipts_must_fit_distinct_full_snapshots(bench, explicit):
    root, raw = bench
    updates = [{"due_ms": 320, "received_ms": 365}, {"due_ms": 330, "received_ms": 375}]
    raw["observations"] = {"rq4": {"freshness_limit_ms": 50, "updates": updates}}
    for i in explicit:
        updates[i]["transfer_index"] = 1
    with pytest.raises(ValueError, match="distinct first receipts|same transfer"):
        cli.summarize(save(root / "conflict.json", raw))
    updates[1]["received_ms"] = 365
    assert cli.summarize(save(root / "batched.json", raw))["rq4"]["verified_receipts"] == 2
    updates[1].update(due_ms=370, received_ms=385)
    if 1 in explicit:
        updates[1]["transfer_index"] = 2
    assert cli.summarize(save(root / "two-pulses.json", raw))["rq4"]["meets_freshness"]


def test_rq3_crop_verifies_the_original_gpio_samples(bench):
    root, raw = bench
    raw["observations"] = {"rq3": raw["observations"]["rq3"]}
    raw["source_recording"] = "full.csv"
    manifest = save(root / "run.json", raw)
    original = root / raw["source_recording"]
    rows = (root / raw["capture"]).read_text().splitlines()[1:]
    decoded = [row.split(",") for row in rows]
    # The crop is packed. The full recording exports the same GPIOs in separate columns.
    decoded.append(["4001", "10", "00000000"])
    header = "Timestamp(ms),Current(uA)," + ",".join(f"D{i}" for i in range(8))

    def write_original():
        original.write_text(
            header
            + "\n"
            + "\n".join(",".join([stamp, current, *levels]) for stamp, current, levels in decoded)
        )

    write_original()
    checked = cli.summarize(manifest, chunk_rows=127)
    assert checked["capture"]["source_check"] == "verified-csv-window"
    levels = decoded[200][2]
    for change in ("0", "1", "X", "-"):
        if change != levels[0]:
            decoded[200][2] = change + levels[1:]
            write_original()
            with pytest.raises(ValueError, match="GPIO marker levels disagree"):
                cli.summarize(manifest)
    original.write_text(
        "Timestamp(ms),Current(uA)\n"
        + "\n".join(f"{stamp},{current}" for stamp, current, _ in decoded)
    )
    with pytest.raises(ValueError, match="missing logic columns"):
        cli.summarize(manifest)


@pytest.mark.parametrize("conflict_in", ["parent", "crop", "original"])
def test_rq3_rejects_two_gpio_encodings_of_different_advertising_phases(bench, conflict_in):
    root, raw = bench
    raw["observations"] = {"rq3": raw["observations"]["rq3"]}
    crop = root / raw["capture"]
    parent = root / "original.csv"
    header, *samples = crop.read_text().splitlines()
    parent.write_text("\n".join([header, *samples]))
    crop.write_text("\n".join([header, *samples[1:-1]]))
    raw["source_recording"] = parent.name
    if conflict_in == "original":
        raw["capture"] = parent.name

    path = crop if conflict_in == "crop" else parent
    header, *samples = path.read_text().splitlines()
    dual = [header + ",D0,D1,D2,D3,D4,D5,D6,D7"]
    for row in samples:
        stamp, _, packed = row.split(",")
        # During slow advertising the separate pins still report fast.
        separate = "10000000" if 200 <= int(stamp) < 300 else packed
        dual.append(row + "," + ",".join(separate))
    path.write_text("\n".join(dual))
    with pytest.raises(ValueError, match="logic columns disagree on D0"):
        cli.summarize(save(root / "run.json", raw), chunk_rows=127)


def test_return_on_the_recovery_tick_preserves_advertising_evidence(bench):
    root, raw = bench
    raw["observations"] = {
        "rq3": {"timeout_ms": 100, "trials": [{"depart_ms": 90, "return_ms": 300}]}
    }
    result = cli.summarize(save(root / "return.json", raw))["rq3"]["trials"][0]
    assert result["recovery_ms"] == 0 and result["state_at_return"] == "connected"
    assert result["advertising_at_return"] == "adv_slow"
    assert result["advertising"] == {
        "phases": [{"state": "adv_fast", "start_ms": 100}, {"state": "adv_slow", "start_ms": 200}],
        "end_ms": 300,
    }


@pytest.mark.parametrize(
    ("duration", "accepted"),
    [(97, False), (98, True), (100, True), (102, True), (103, False), (60000, False)],
)
def test_frozen_switch_delay_is_checked_against_actual_marker_edges(bench, duration, accepted):
    root, raw = bench
    raw["role"] = "candidate"
    raw["metadata"]["adv_fast_duration_ms"] = duration
    s = cli.summarize(save(root / "edges.json", raw))
    trial = s["rq3"]["trials"][0]
    if accepted:
        rq3.check_advertising_schedule(trial, s, "adv_slow")
    else:
        with pytest.raises(ValueError, match="frozen adv_fast_duration_ms"):
            rq3.check_advertising_schedule(trial, s, "adv_slow")
    # A fast phase still on air beyond the frozen deadline is also observable.
    with pytest.raises(ValueError, match="no RQ3 rate switch"):
        rq3.check_advertising_schedule(
            s["rq3"]["trials"][1], s | {"metadata": {"adv_fast_duration_ms": 100}}, "adv_fast"
        )
    with pytest.raises(ValueError, match="summarize the RQ3 capture again"):
        rq3.check_advertising_schedule({"state_at_return": "adv_slow"}, s, "adv_slow")


def test_older_freshness_summaries_need_reprocessing_for_a_verdict(bench):
    root, raw = bench
    raw.update(rq="RQ4", condition="held", workload="bench")
    runs = []
    capture = root / raw["capture"]
    trace = capture.read_text()
    for pair in ("p1", "p2"):
        for role in ("baseline", "candidate"):
            capture.write_text(f"{trace}\n4001,{len(runs)},00000000\n")
            raw.update(pair_id=pair, role=role, variant=role, run_id=f"{pair}-{role}")
            summary = cli.summarize(save(root / "run.json", raw))
            summary["rq4"].pop("verified_receipts")
            runs.append(summary)
    with pytest.raises(ValueError, match="summarize the RQ4 capture again"):
        cli.compare_runs(runs, metric="rq4.freshness_failures", seed=0)
    assert cli.compare_runs(runs, metric="rq4.transfer_count", seed=0)
    for run in runs:
        run["rq4"]["verified_receipts"] = 2
        run["rq4"]["freshness_evidence_version"] = 2
    with pytest.raises(ValueError, match="summarize the RQ4 capture again"):
        cli.compare_runs(runs, metric="rq4.max_observed_hold_ms", seed=0)


@pytest.mark.parametrize(("timeout", "missed"), [(0.7, 0), (0.699999, 1)])
def test_fractional_reconnection_deadline(bench, timeout, missed):
    root, raw = bench
    raw["sample_period_s"] = 0.00005
    raw["observations"] = {
        "rq3": {"timeout_ms": timeout, "trials": [{"depart_ms": 0, "return_ms": 0.1}]}
    }
    lines = ["Timestamp(ms),Current(uA),D0-D7"]
    for tick in range(21):
        state = "11000000" if tick == 0 or tick >= 16 else "10000000"
        lines.append(f"{tick / 20},10,{state}")
    (root / raw["capture"]).write_text("\n".join(lines))
    result = cli.summarize(save(root / "decimal.json", raw))["rq3"]
    assert result["timeouts"] == missed
    assert result["mean_recovery_ms"] == (None if missed else 0.7)


@pytest.mark.parametrize(
    ("section", "field"), [("rq3", "timeout_ms"), ("rq4", "freshness_limit_ms")]
)
def test_comparison_keeps_one_deadline_per_condition(bench, section, field):
    root, raw = bench
    raw.update(rq="RQ3", workload="bench", condition="after-switch")
    runs = []
    for pair, limit in [("p1", 100), ("p2", 200)]:
        raw["observations"][section][field] = limit
        for role in ("baseline", "candidate"):
            raw.update(role=role, variant=role, run_id=f"{pair}-{role}", pair_id=pair)
            runs.append(cli.summarize(save(root / "run.json", raw)))
    with pytest.raises(ValueError, match=field):
        cli.compare_runs(runs, seed=0)


@pytest.mark.parametrize(
    ("section", "change", "message"),
    [
        (
            "rq3",
            {
                "timeout_ms": 5000,
                "trials": [{"depart_ms": 1040, "return_ms": 1999}],
            },
            None,
        ),
        ("rq3", {"trials": [{"depart_ms": 91, "return_ms": 310}]}, "before the recorded"),
        ("rq3", {"trials": [{"depart_ms": 0, "return_ms": 60}]}, "observed loss"),
        (
            "responses",
            {"trials": [{"kind": "find", "request_ms": 120, "response_ms": None}]},
            "established link",
        ),
        (
            "responses",
            {"trials": [{"kind": "button", "request_ms": 3999, "response_ms": None}]},
            "ends before",
        ),
        ("responses", {"source": "physical"}, "finite number"),
        ("rq4", {"updates": [{"due_ms": 4000, "received_ms": None}]}, "ends before"),
        (
            "rq4",
            {"updates": [{"due_ms": 400, "received_ms": 410, "transfer_index": 1}]},
            "transfer start",
        ),
    ],
)
def test_observation_bounds(bench, section, change, message):
    root, raw = bench
    block = raw["observations"][section] | change
    raw["observations"] = {section: block}
    path = save(root / "invalid.json", raw)
    if message is None:
        assert cli.summarize(path)["rq3"]["trials"][0]["recovery_ms"] == 1
    else:
        with pytest.raises(ValueError, match=message):
            cli.summarize(path)


def test_truncated_capture_and_ambiguous_markers(bench):
    root, raw = bench
    path = save(root / "run.json", raw)
    capture = root / "trace.csv"
    rows = capture.read_text().splitlines()
    capture.write_text("\n".join(rows[:1301]))
    with pytest.raises(ValueError, match="reconnection timeout"):
        cli.summarize(path)
    capture.write_text("\n".join(rows[:19] + rows[20:]))
    with pytest.raises(ValueError, match="continuous"):
        cli.summarize(path)
    rows[120] = rows[120][:-8] + "X0000000"
    capture.write_text("\n".join(rows))
    with pytest.raises(ValueError, match="resolved levels"):
        cli.summarize(path)


def test_all_zero_baseline_metric_keeps_absolute_ci():
    result = paired_difference_ci([0, 0], [1, 1], seed=0)
    assert result["relative_change"] is None and result["relative_change_ci"] is None
    assert result["mean_difference_ci"] == [1, 1]


def test_matched_policy_changes_are_visible_in_the_report(bench):
    root, raw = bench
    raw.update(rq="RQ3", condition="mixed-returns", workload="bench")
    rows = (root / "trace.csv").read_text().splitlines()
    # Model a candidate that advertises at lower current, reconnects during the
    # second deadline, and coalesces the second notification into the first.
    for i in range(1, len(rows)):
        stamp, ua, bits = rows[i].split(",")
        t = int(stamp)
        if 1300 <= t < 2000:
            ua, bits = "10", "11" + bits[2:]
        elif bits.startswith("10"):
            ua = str(int(ua) - 5)
        if 380 <= t < 390:
            ua, bits = "10", "11000000"
        rows[i] = ",".join([stamp, ua, bits])
    (root / "batched.csv").write_text("\n".join(rows))
    summaries = []
    for p in ("p1", "p2"):
        for role, capture in (("baseline", "trace.csv"), ("candidate", "batched.csv")):
            if p == "p2":
                with (root / capture).open("a") as stream:
                    stream.write("\n4001,10,00000000\n")
            raw.update(pair_id=p, role=role, variant=role, run_id=f"{p}-{role}", capture=capture)
            summaries.append(cli.summarize(save(root / "run.json", raw)))
    for metric, expected in [
        ("rq3.apart_charge_uc", -1.5),
        ("rq3.timeouts", -1),
        ("rq4.transfer_count", -1),
        ("rq4.window_incremental_charge_uc", -1),
    ]:
        [report] = cli.compare_runs(summaries, metric=metric, seed=0)
        assert report["mean_difference"] == pytest.approx(expected)


def test_reconnection_ignores_uncertain_unrelated_event_and_checks_controls(bench):
    root, raw = bench
    raw["observations"] = {"rq3": raw["observations"]["rq3"]}
    # The PPK2 saw a partial button pulse. Both state bits remain resolved.
    cap = root / raw["capture"]
    rows = cap.read_text().splitlines()
    rows[10] = rows[10][:-6] + "X00000"
    cap.write_text("\n".join(rows))
    raw.update(
        rq="RQ3",
        condition="return",
        workload="matched",
        role="baseline",
        pair_id="p1",
        variant="fixed",
    )
    raw["metadata"]["tx_power_dbm"] = 0
    baseline = cli.summarize(save(root / "r.json", raw))
    candidate = baseline | {
        "run_id": "candidate",
        "role": "candidate",
        "metadata": baseline["metadata"] | {"tx_power_dbm": 4},
    }
    with pytest.raises(ValueError, match="not matched on .*tx_power_dbm"):
        cli.compare_runs([baseline, candidate], metric="rq3.apart_charge_uc", seed=0)


def test_each_separation_must_match_within_the_frozen_tolerance(bench):
    root, raw = bench
    raw.update(
        rq="RQ3", condition="return", workload="w", pair_id="p1", role="baseline", variant="a"
    )
    raw["observations"]["rq3"]["apart_tolerance_ms"] = 1
    baseline = cli.summarize(save(root / "base.json", raw))
    cand = raw["observations"]["rq3"]["trials"]
    cand[0]["depart_ms"] -= 2
    raw.update(role="candidate", variant="b", run_id="candidate")
    candidate = cli.summarize(save(root / "candidate.json", raw))
    with pytest.raises(ValueError, match="apart_ms"):
        cli.compare_runs([baseline, candidate], metric="rq3.apart_charge_uc", seed=0)
    cand[0]["depart_ms"] += 1
    candidate = cli.summarize(save(root / "candidate.json", raw))
    assert len(matched_pairs([baseline, candidate])["RQ3", "return"]) == 1


@pytest.mark.parametrize(("back", "matches"), [(250.3, True), (250.300001, False)])
def test_decimal_separation_tolerance_is_inclusive(bench, back, matches):
    root, raw = bench
    raw.update(
        rq="RQ3", condition="return", workload="w", pair_id="p1", role="baseline", variant="a"
    )
    section = raw["observations"]["rq3"]
    section["apart_tolerance_ms"] = 0.1
    section["trials"][0].update(depart_ms=10.1, return_ms=250.2)
    baseline = cli.summarize(save(root / "base.json", raw))
    raw.update(role="candidate", variant="b", run_id="candidate")
    section["trials"][0]["return_ms"] = back
    candidate = cli.summarize(save(root / "candidate.json", raw))
    if matches:
        assert matched_pairs([baseline, candidate])["RQ3", "return"]
        second_pair = [
            run
            | {
                "pair_id": "p2",
                "run_id": f"p2-{run['role']}",
                "rq3": run["rq3"] | {"apart_tolerance_ms": 0.2},
            }
            for run in (baseline, candidate)
        ]
        with pytest.raises(ValueError, match="frozen separation tolerances"):
            cli.compare_runs([baseline, candidate, *second_pair], seed=0)
    else:
        with pytest.raises(ValueError, match="apart_ms"):
            matched_pairs([baseline, candidate])
