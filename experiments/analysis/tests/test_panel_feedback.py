"""End-to-end synthetic FPC acquisition and LF population controls."""

import copy
import json
from decimal import Decimal as D

import pytest
from fpc_fixture import pixel_bytes, rc_config, setup_file, sync_parent, write_wire

from pocketpet_analysis import cli, panel_fpc
from pocketpet_analysis.lf_network import record_digest
from pocketpet_analysis.rq2 import phone_window

FITTED = dict.fromkeys(("R12", "R13", "Y1", "C6", "C7"), "fitted")
ISOLATED = FITTED | {"R12": "open", "R13": "open"}


def sample(root, raw):
    path = root / (raw["run_id"] + ".json")
    path.write_text(json.dumps(raw))
    return cli.summarize(path, chunk_rows=107)


def fixture(root, rq, i, *, clock="crystal", long=False, fault=None):
    name = f"{rq}-{i}-{clock}-{long}"
    role = "candidate" if long else "baseline"
    sync = [(D(-5), D(-4)), (D(68), D(69))]
    traffic = [(D(45), D(46))] if rq == "RQ4" else []
    if fault == "clipped-transfer":
        traffic.append((D("63.5"), D("64.5")))
    raw = {
        "run_id": name,
        "capture": name + ".csv",
        "rq": rq,
        "pair_id": str(i),
        "condition": "desk",
        "role": role,
        "variant": role,
        "workload": "desk",
        "sample_period_s": 0.0001,
        "metadata": {
            "board_id": "unit",
            "board_rev": "compact-revA",
            "firmware_sha": "abcdef0",
            "phase": "formal-frozen",
            "supply_v": 3.7,
            "ambient_temp_c": 20,
            "phone_model": "fixture",
            "os_version": "test",
            "command_sequence": "script",
            "feedback_settings": "fixed",
        },
        "observations": {"reva": {"haptic_gate": {"start_ms": 0, "end_ms": 64, "high_ms": []}}},
    }
    if rq == "RQ2":
        raw["metadata"]["lf_network"] = dict(FITTED if clock == "crystal" else ISOLATED)
    offset = 4 * i + 2 * (clock == "RC") + long
    rows = []
    for t in range(640):
        high = any(a <= D(t) / 10 < b for a, b in traffic)
        rows.append(f"{D(t) / 10},{20 + offset + 100 * high},{'11001001' if high else '11000001'}")
    (root / raw["capture"]).write_text("Timestamp(ms),Current(uA),D0-D7\n" + "\n".join(rows) + "\n")
    sync_parent(root, raw, sorted(sync + traffic))
    delta = D(offset) / 1000
    packets = []
    for k, t in enumerate(range(-40, 105, 16)):
        a = D(t) + delta
        length = D(".060") if fault in ("stretched", "empty-long") and t == 24 else D(".028")
        mode = 2 * (k % 2)
        if fault == "short" and t == 24:
            length = D(".025")
        if fault == "bad-mode" and t == 24:
            mode |= 8
        data = bytes((mode, 0))
        if fault == "missing-clock" and t == 24:
            data = data[:1]
        if fault == "empty-long" and t == 24:
            data = b""
        packets.append((a, a + length, data))
        if fault in ("retry-34", "retry-41", "opposite-retry") and t == 24:
            retry = a + (D(".041") if fault == "retry-41" else D(".034"))
            payload = bytes((mode ^ 2, 0)) if fault == "opposite-retry" else data
            packets.append((retry, retry + D(".028"), payload))
    wire = root / (name + ".fpc.csv")
    write_wire(
        wire,
        (-52, 115),
        sync + traffic,
        packets,
        stuck_si=fault == "si-low",
        disp_low=[(D("12.0001"), D("12.0002"))] if fault == "disp-low" else [],
    )
    raw["observations"]["reva"]["lcd_scs"] = {
        "fpc_edge_csv": wire.name,
        "sample_rate_hz": 20_000_000,
        "carrier_id": "panel",
        "setup_file": setup_file(root, "unit", "panel"),
    }
    if rq == "RQ2":
        p = dict(
            configuredTxDBm=0,
            requestedUnits=96 if long else 24,
            activeUs=120000 if long else 30000,
            latency=0,
            timeoutUnits=400,
            updateCount=2,
            observedLFClock=clock,
        )
        log = root / (name + ".jsonl")
        events = [
            (0, "sessionStarted", {"session_id": name}),
            (1, "connected", {}),
            (2, "panelStatusRequested", {}),
            (3, "panelStatus", {"available": True}),
            (5, "parametersRequested", {}),
            (6, "parametersReceived", {"parameters": p}),
            (82, "parametersRequested", {}),
            (83, "parametersReceived", {"parameters": p}),
            (85, "sessionEnded", {}),
        ]
        log.write_text(
            "".join(
                json.dumps(dict(phone_ms=t, event=e, details=d, link_epoch=int(t > 0))) + "\n"
                for t, e, d in events
            )
        )
        raw["observations"]["rq2"] = phone_window(
            log,
            10,
            74,
            clock,
            4000 if clock == "RC" else None,
            capture=root / raw["capture"],
            phone_at_capture_start_ms=10,
        )
        if clock == "RC":
            raw["observations"]["rq2"]["lf_build_config"] = rc_config(root)
    else:
        raw["observations"]["rq4"] = {}
    return raw


@pytest.mark.parametrize(
    ("fault", "good"),
    [
        (None, True),
        ("retry-34", True),
        ("retry-41", True),
        ("stretched", True),
        ("si-low", False),
        ("short", False),
        ("missing-clock", False),
        ("empty-long", False),
        ("opposite-retry", False),
        ("bad-mode", False),
        ("disp-low", False),
    ],
)
def test_glass_transactions_preserve_measured_charge(tmp_path, fault, good):
    run = sample(tmp_path, fixture(tmp_path, "RQ4", 0, fault=fault))
    status = run["capture"]["panel_feedback"]
    assert (status["status"] == "qualified") is good
    assert run["rq4"]["transfer_count"] == 1 and run["total"]["charge_uc"] > 0
    assert (run["rq4"]["mean_isolated_incremental_uc"] is not None) is good
    if good:
        panel_fpc.check_cached(run)
        assert status["same_m1_retries"] == int(fault in ("retry-34", "retry-41"))
    else:
        assert status["status"] == "mismatch"
        with pytest.raises(ValueError, match="qualified FPC"):
            panel_fpc.check_cached(run)


def test_quiet_sync_and_window_binding(tmp_path):
    raw = fixture(tmp_path, "RQ2", 0)
    good = sample(tmp_path, raw)
    panel_fpc.check_cached(good)
    assert good["rq2"]["quiet"] and good["event_counts"]["transfer"] == 0
    moved = copy.deepcopy(good)
    moved["capture"]["panel_feedback"]["window_ms"] = ["1", "65"]
    with pytest.raises(ValueError, match="FPC"):
        panel_fpc.check_cached(moved)
    # Board-side DISP and a healthy BLE read still accompany disconnected SI.
    bad = fixture(tmp_path, "RQ2", 0, fault="si-low")
    bad["observations"]["reva"]["panel_disp"] = {"start_ms": 0, "end_ms": 64, "high_ms": [[0, 64]]}
    assert sample(tmp_path, bad)["capture"]["panel_feedback"]["status"] == "mismatch"
    raw = fixture(tmp_path, "RQ2", 0)
    raw["source_recording"] = raw["capture"]
    assert sample(tmp_path, raw)["capture"]["panel_feedback"]["status"] == "unverified"
    raw = fixture(tmp_path, "RQ2", 0)
    ref = tmp_path / raw["source_recording"]
    ref.write_text(ref.read_text().replace("11001001", "11000001", 1))
    assert sample(tmp_path, raw)["capture"]["panel_feedback"]["status"] == "mismatch"

    # An alternate reference has identical current and selected GPIO but a
    # different out-of-window D4. It must not replace the declared parent.
    raw = fixture(tmp_path, "RQ2", 1)
    ref = tmp_path / raw["source_recording"]
    (tmp_path / "alternate.csv").write_bytes(ref.read_bytes())
    ref.write_text(ref.read_text().replace("11001001", "11000001", 1))
    raw["observations"]["reva"]["lcd_scs"]["sync_csv"] = "alternate.csv"
    mismatch = sample(tmp_path, raw)["capture"]["panel_feedback"]
    assert mismatch["status"] == "mismatch" and "full PPK2 CSV" in mismatch["reason"]


def test_fixed_total_window_can_clip_a_transfer(tmp_path):
    raw = fixture(tmp_path, "RQ4", 0, fault="clipped-transfer")
    del raw["observations"]["rq4"]
    run = sample(tmp_path, raw)
    panel_fpc.check_cached(run)
    assert run["capture"]["samples"] == 640 and run["total"]["charge_uc"] > 0


@pytest.mark.parametrize(
    "fault", ["undersampled", "unresolved", "wrong-pins", "host-only", "host-coarse", "host-short"]
)
def test_source_and_setup_evidence(tmp_path, fault):
    raw = fixture(tmp_path, "RQ4", 0)
    reva = raw["observations"]["reva"]
    options = reva["lcd_scs"]
    if fault == "undersampled":
        options["sample_rate_hz"] = 100_000
    elif fault == "unresolved":
        wire = tmp_path / options["fpc_edge_csv"]
        wire.write_text(wire.read_text().replace("-52,0,0,0,1,0", "-52,0,0,X,1,0"))
    elif fault == "wrong-pins":
        path = tmp_path / options["setup_file"]
        setup = json.loads(path.read_text())
        setup["fpc_pins"]["fpc_scs"] = 6
        path.write_text(json.dumps(setup))
    else:
        reva["panel_disp"] = {"start_ms": 0, "end_ms": 64, "high_ms": [[0, 64]]}
        edge = tmp_path / "host.csv"
        edge.write_text("time_ms,lcd_scs,transfer\n0,0,0\n24,1,0\n24.025,0,0\n64,0,0\n")
        reva["lcd_scs"] = {"edge_csv": edge.name}
        if fault != "host-only":
            reva["lcd_scs"]["sample_rate_hz"] = 20_000_000 if fault == "host-short" else 40_000
    run = sample(tmp_path, raw)
    status = run["capture"]["panel_feedback"]["status"]
    assert status == ("mismatch" if fault in ("host-short", "wrong-pins") else "unverified")
    assert run["rq4"]["transfer_count"] == 1
    assert run["total"]["charge_uc"] > 0 and run["rq4"]["mean_isolated_incremental_uc"] is None
    with pytest.raises(ValueError, match="qualified FPC"):
        panel_fpc.check_cached(run)


def test_fpc_row_bytes_and_clock_train(tmp_path):
    good = pixel_bytes(1, 1)
    wrong_row = bytearray(good)
    wrong_row[21] = 1
    bad_trailer = good[:-1] + b"\x01"
    path = tmp_path / "rows.csv"
    packets = [
        (D(i), D(i) + D("1.308"), data)
        for i, data in ((0, good), (2, wrong_row), (4, bad_trailer), (6, good[:-1]))
    ]
    write_wire(path, (-1, 10), [], packets)
    rows = panel_fpc.read(path, 20_000_000).packets
    assert (rows[0].first_row, rows[0].mode, rows[0].error) == (1, 3, "")
    assert all(p.error for p in rows[1:])
    wire = path.read_text().splitlines()
    # Delay one observed SCLK edge while retaining every data bit and the 1,308 us width.
    wire = [
        line.replace("0.0065,", "0.0067,", 1) if line.startswith("0.0065,") else line
        for line in wire
    ]
    path.write_text("\n".join(wire) + "\n")
    assert "1 MHz" in panel_fpc.read(path, 20_000_000).packets[0].error


def test_formal_feedback_for_totals_and_clock_blocks(tmp_path):
    clocks = []
    rq4 = []
    for i in range(10):
        for long in (False, True):
            for clock in ("crystal", "RC"):
                clocks.append(sample(tmp_path, fixture(tmp_path, "RQ2", i, clock=clock, long=long)))
            raw = fixture(tmp_path, "RQ4", i, long=long)
            del raw["observations"]["rq4"]
            rq4.append(sample(tmp_path, raw))
    report = cli.clock_savings(clocks, 19, 100)
    assert len(report["block_ids"]) == 10
    for runs in (clocks[::2], clocks[1::2], rq4):
        assert cli.compare_runs(runs, seed=17, resamples=100)[0]["pairs"] == 10
        stale = copy.deepcopy(runs)
        del stale[0]["capture"]["panel_feedback"]
        with pytest.raises(ValueError, match="qualified FPC"):
            cli.compare_runs(stale, seed=17, resamples=100)
    stale = copy.deepcopy(clocks)
    del stale[0]["capture"]["panel_feedback"]
    with pytest.raises(ValueError, match="qualified FPC"):
        cli.clock_savings(stale, 19, 100)
    for population in (None, FITTED, ISOLATED | {"R13": "fitted"}):
        changed = copy.deepcopy(clocks)
        for r in changed:
            if r["rq2"]["observed_lfclk"] == "RC" and r["role"] == "candidate":
                if population is None:
                    del r["metadata"]["lf_network"]
                else:
                    r["metadata"]["lf_network"] = population
        with pytest.raises(ValueError, match="lf_network|qualification"):
            cli.clock_savings(changed, 19, 100)
        with pytest.raises(ValueError, match="lf_network|qualification"):
            cli.compare_runs(changed[1::2], seed=1, resamples=100)
    # Both configurations are individually eligible for RC, but cannot be
    # interchanged between short/long cells of the same formal condition.
    raw = fixture(tmp_path, "RQ2", 0, clock="RC", long=True)
    raw["metadata"]["lf_network"] = dict.fromkeys(FITTED, "open")
    changed = list(clocks)
    changed[3] = sample(tmp_path, raw)
    with pytest.raises(ValueError, match="same lf_network"):
        cli.clock_savings(changed, 19, 100)
    with pytest.raises(ValueError, match="same lf_network"):
        cli.compare_runs(changed[1::2], seed=1, resamples=100)

    path = tmp_path / "as-built-lfrc.json"
    qualification = {
        "board_id": "unit",
        "population": FITTED,
        "calibration_period_ms": 4000,
        "limit_ppm": 100,
        "elapsed_s": [[1000, 999.95]],
    }
    path.write_text(json.dumps(qualification))
    qualified = list(clocks)
    for i, run in enumerate(clocks):
        if run["rq2"]["observed_lfclk"] == "RC":
            raw = fixture(
                tmp_path, "RQ2", int(run["pair_id"]), clock="RC", long=run["role"] == "candidate"
            )
            raw["metadata"]["lf_network"] = FITTED
            raw["observations"]["rq2"]["lf_qualification_file"] = path.name
            qualified[i] = sample(tmp_path, raw)
    assert cli.clock_savings(qualified, 19, 100)["lf_network_by_clock"]["RC"] == FITTED
    for invalid in ("period", "loose-limit", "missing-build"):
        stale = copy.deepcopy(qualified)
        for r in stale[1::2]:
            window = r["rq2"]
            if invalid == "period":
                window["lf_rc_build"]["period_ms"] = window["calibration_period_ms"] = 1
            elif invalid == "loose-limit":
                q = window["lf_qualification"]
                q["record"].update(limit_ppm=1000, elapsed_s=[[1000, 1000.9]])
                q["record_sha256"] = record_digest(q["record"])
            else:
                del window["lf_rc_build"]
        with pytest.raises(ValueError, match="MPSL|SCA|lf_build_config"):
            cli.clock_savings(stale, 19, 100)
        with pytest.raises(ValueError, match="MPSL|SCA|lf_build_config"):
            cli.compare_runs(stale[1::2], seed=3, resamples=100)
    path.write_text(json.dumps(qualification | {"limit_ppm": 200}))
    qualified[-1] = sample(tmp_path, raw)
    with pytest.raises(ValueError, match="frozen LFRC qualification limit"):
        cli.clock_savings(qualified, 19, 100)


def test_formal_window_charge_without_haptic_probe(tmp_path):
    runs = []
    for i in range(10):
        for long in (False, True):
            raw = fixture(tmp_path, "RQ4", i, long=long)
            del raw["observations"]["reva"]["haptic_gate"]
            run = sample(tmp_path, raw)
            assert run["rq4"]["transfer_count"] == 1
            assert run["rq4"]["mean_isolated_incremental_uc"] is None
            runs.append(run)
    assert (
        cli.compare_runs(runs, metric="rq4.window_incremental_charge_uc", seed=21, resamples=100)[
            0
        ]["pairs"]
        == 10
    )
    with pytest.raises(ValueError, match="isolated revA"):
        cli.compare_runs(runs, metric="rq4.mean_isolated_incremental_uc", seed=21, resamples=100)


def test_lfrc_fitted_network_needs_qualified_board_and_calibration(tmp_path):
    raw = fixture(tmp_path, "RQ2", 0, clock="RC")
    raw["metadata"]["lf_network"] = dict(FITTED)
    with pytest.raises(ValueError, match="qualification"):
        sample(tmp_path, raw)
    record = {
        "board_id": "unit",
        "population": FITTED,
        "calibration_period_ms": 4000,
        "limit_ppm": 100,
        "elapsed_s": [[1000, 1000.05]],
    }
    path = tmp_path / "qualification.json"
    raw["observations"]["rq2"]["lf_qualification_file"] = path.name
    path.write_text(json.dumps(record))
    assert sample(tmp_path, raw)["rq2"]["lf_qualification"]["sha256"]
    for edits in (
        {"board_id": "another"},
        {"population": ISOLATED},
        {"calibration_period_ms": 2000},
        {"elapsed_s": [[1000, 1000.5]]},
    ):
        path.write_text(json.dumps(record | edits))
        with pytest.raises(ValueError, match="qualification|qualified"):
            sample(tmp_path, raw)
    crystal = fixture(tmp_path, "RQ2", 0)
    crystal["metadata"]["lf_network"] = ISOLATED
    with pytest.raises(ValueError, match="LFXO"):
        sample(tmp_path, crystal)


@pytest.mark.parametrize(
    ("period", "skip", "valid"),
    [
        (4000, 1, True),
        (2000, 3, True),
        (8000, 0, True),
        (250, 31, True),
        (1, 1, False),
        (375, 0, False),
        (4000, 2, False),
        (64000, 0, False),
        (250, -1, False),
        (250, 255, False),
    ],
)
def test_formal_rc_uses_representable_mpsl_calibration(tmp_path, period, skip, valid):
    raw = fixture(tmp_path, "RQ2", 0, clock="RC")
    obs = raw["observations"]["rq2"]
    obs.update(calibration_period_ms=period, lf_build_config=rc_config(tmp_path, period, skip))
    if valid:
        result = sample(tmp_path, raw)["rq2"]["lf_rc_build"]
        assert (result["period_ms"], result["max_skip"], result["sca_ppm"]) == (period, skip, 500)
    else:
        with pytest.raises(ValueError, match="MPSL"):
            sample(tmp_path, raw)


def test_rc_qualification_bounded_by_recorded_sca(tmp_path):
    raw = fixture(tmp_path, "RQ2", 0, clock="RC")
    obs = raw["observations"]["rq2"]
    raw["metadata"]["lf_network"] = FITTED
    path = tmp_path / "qualification.json"
    obs["lf_qualification_file"] = path.name
    for sca, limit, device, valid in [
        (500, 500, 1000.5, True),
        (500, 1000, 1000.9, False),
        (150, 200, 1000.05, False),
        (150, 100, 1000.05, True),
    ]:
        obs["lf_build_config"] = rc_config(tmp_path, accuracy=sca)
        record = dict(
            board_id="unit",
            population=FITTED,
            calibration_period_ms=4000,
            limit_ppm=limit,
            elapsed_s=[[1000, device]],
        )
        path.write_text(json.dumps(record))
        if valid:
            assert sample(tmp_path, raw)["rq2"]["lf_rc_build"]["sca_ppm"] == sca
        else:
            with pytest.raises(ValueError, match="SCA"):
                sample(tmp_path, raw)
    for setting in (
        "CONFIG_MPSL_USE_EXTERNAL_CLOCK_CONTROL=y",
        "CONFIG_MPSL_CALIBRATION_PERIOD=1000",
    ):
        path = tmp_path / rc_config(tmp_path)
        path.write_text(path.read_text() + setting + "\n")
        with pytest.raises(ValueError, match="duplicate"):
            sample(tmp_path, raw)
    del obs["lf_build_config"]
    with pytest.raises(ValueError, match="lf_build_config"):
        sample(tmp_path, raw)
