import hashlib
import json
from decimal import Decimal
from itertools import pairwise
from statistics import median

import pytest

from pocketpet_analysis import cli
from pocketpet_analysis.rq2 import check_comparison_windows


def quiet_probes():
    return {
        "panel_disp": {"start_ms": 0, "end_ms": 10, "high_ms": [[0, 10]]},
        "haptic_gate": {"start_ms": 0, "end_ms": 10, "high_ms": []},
    }


def rq2_run(root, clock, long, block):
    us = 120000 if long else 30000
    packet = dict(
        configuredTxDBm=-4,
        requestedUnits=us // 1250,
        activeUs=us,
        latency=0,
        timeoutUnits=400,
        updateCount=123,
    )
    obs = {
        "before": packet.copy(),
        "after": packet.copy(),
        "observed_lfclk": clock,
        "same_link": True,
    }
    if clock == "RC":
        obs["calibration_period_ms"] = 4000
    run = {
        "run_id": f"{clock}-{us}-{block}",
        "rq": "RQ2",
        "pair_id": block,
        "workload": "idle",
        "metadata": {
            "board_rev": "synthetic",
            "board_id": "sim-a",
            "firmware_sha": "abcdef0",
            "phase": "pilot",
            "supply_v": 3.7,
            "ambient_temp_c": 20,
            "phone_model": "sim",
            "os_version": "sim",
            "command_sequence": "idle",
            "feedback_settings": "fixed",
        },
        "capture": "sim.csv",
        "sample_period_s": 0.001,
        "markers": {
            "states": {"1": "connected"},
            "state_channels": [0],
            "events": {"2": "button", "3": "haptic", "4": "transfer"},
        },
        "observations": {"rq2": obs},
    }
    current = 100 - (40 if clock == "RC" else 30) * long
    (root / "sim.csv").write_text(
        "Timestamp(ms),Current(uA),D0-D7\n"
        + "".join(f"{i},{current},10000000\n" for i in range(10))
    )
    return run


def import_bound_window(
    root, run, start, end, *, before=(), after=(), epoch=1, quiet=True, complete=True
):
    packet = {"parameters": run["observations"]["rq2"]["before"]}
    rows = [
        (0, "sessionStarted", 0, {"session_id": run["run_id"]}),
        *before,
        (start - 2, "parametersRequested", epoch, {}),
        (start - 1, "parametersReceived", epoch, packet),
        (end + 3, "parametersRequested", epoch, {}),
        (end + 4, "parametersReceived", epoch, packet),
        *after,
    ]
    if complete:
        rows.append((rows[-1][0] + 1, "sessionEnded", epoch, {}))
    log = root / "phone.jsonl"
    log.write_text(
        "".join(
            json.dumps(dict(phone_ms=t, event=event, link_epoch=link, details=details)) + "\n"
            for t, event, link, details in rows
        )
    )
    return cli.phone_window(
        log,
        start,
        end,
        "crystal",
        None,
        capture=root / run["capture"],
        phone_at_capture_start_ms=start,
        quiet=quiet,
    )


@pytest.mark.parametrize("cached", [False, True])
def test_formal_window_requires_current_phone_import(tmp_path, cached):
    raw = rq2_run(tmp_path, "crystal", False, "a")
    raw["metadata"]["phase"] = "formal-frozen"
    # Older devices have no Panel Status characteristic. Their original log is sufficient.
    obs = import_bound_window(tmp_path, raw, 10, 20)
    evidence = obs["phone_window"]["import_evidence"]
    assert (
        evidence["log_sha256"]
        == hashlib.sha256((tmp_path / "phone.jsonl").read_bytes()).hexdigest()
    )
    assert evidence["quiet_checked"] is True
    raw["observations"]["rq2"] = obs
    path = tmp_path / "run.json"
    path.write_text(json.dumps(raw))
    valid = cli.summarize(path)
    check_comparison_windows([valid])
    window = (valid["rq2"] if cached else obs)["phone_window"]
    for imported in (None, {**evidence, "version": 0}, {**evidence, "quiet_checked": False}):
        if imported is None:
            del window["import_evidence"]
        else:
            window["import_evidence"] = imported
        with pytest.raises(ValueError, match="original phone log"):
            if cached:
                check_comparison_windows([valid])
            else:
                path.write_text(json.dumps(raw))
                cli.summarize(path)


def test_formal_window_needs_the_finished_phone_session(tmp_path):
    raw = rq2_run(tmp_path, "crystal", False, "a")
    raw["observations"]["rq2"] = import_bound_window(tmp_path, raw, 10, 20, complete=False)
    path = tmp_path / "run.json"
    path.write_text(json.dumps(raw))
    summary = cli.summarize(path)
    assert summary["rq2"]["quiet"]
    summary["metadata"]["phase"] = "formal-frozen"
    with pytest.raises(ValueError, match="sessionEnded"):
        check_comparison_windows([summary])


@pytest.mark.parametrize(
    "fault,details",
    [
        ("panelStatus", {"available": False}),
        ("panelUnavailable", {}),
        ("sensorSleep", {"verified": False}),
        ("sensorSleepUnverified", {}),
    ],
)
@pytest.mark.parametrize("position", ["earlier epoch", "before reads", "after reads"])
def test_power_session_stays_invalid_until_new_session(tmp_path, fault, details, position):
    raw = rq2_run(tmp_path, "crystal", False, "a")
    raw["metadata"]["phase"] = "formal-frozen"
    epoch = 2 if position == "earlier epoch" else 1
    healthy = [(6, "panelStatus", epoch, {"available": True})]
    before = [(2, fault, 1, details)]
    if epoch == 2:
        before += [(3, "disconnected", 1, {}), (4, "connected", 2, {})]
    after = []
    if position == "after reads":
        before, after = [], [(30, fault, 1, details)]
    for quiet in (False, True):
        with pytest.raises(ValueError, match="panel unavailable|BMA400 sleep"):
            import_bound_window(
                tmp_path,
                raw,
                10,
                20,
                before=before + healthy,
                after=after,
                epoch=epoch,
                quiet=quiet,
            )
    raw["run_id"] = "new-session"
    raw["observations"]["rq2"] = import_bound_window(
        tmp_path, raw, 10, 20, before=healthy, epoch=epoch
    )
    path = tmp_path / "recovered.json"
    path.write_text(json.dumps(raw))
    check_comparison_windows([cli.summarize(path)])


def test_complete_clock_comparison(tmp_path, capsys):
    files = []
    for block in ("a", "b"):
        for clock in ("crystal", "RC"):
            for long in (False, True):
                run = rq2_run(tmp_path, clock, long, block)
                path = tmp_path / "run.json"
                path.write_text(json.dumps(run))
                out = tmp_path / (run["run_id"] + ".summary.json")
                assert cli.main(["summarize", str(path), "-o", str(out)]) == 0
                files.append(str(out))
    assert cli.main(["clock-savings", *files]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["short_minus_long_uc"]["RC"]["mean_difference"] == pytest.approx(0.4)
    assert result["rc_minus_crystal_saving_uc"]["mean_difference_ci"] == pytest.approx([0.1, 0.1])
    assert cli.main(["clock-savings", *files[:-1]]) == 1
    assert cli.main(["clock-savings", *files, files[0]]) == 1
    run = json.loads(out.read_text())
    run["metadata"]["board_id"] = "other-board"
    out.write_text(json.dumps(run))
    assert cli.main(["clock-savings", *files]) == 1


@pytest.mark.parametrize("level", ["11000101", "11000011", "11000000", "1100000X", "1100000-"])
def test_reva_quiet_excludes_irq_pixels_and_active_low_warning(tmp_path, level):
    run = rq2_run(tmp_path, "crystal", False, "a")
    run["metadata"]["board_rev"] = "compact-revA"
    run["observations"]["reva"] = quiet_probes()
    old_map = run.pop("markers")
    path = tmp_path / "run.json"
    path.write_text(json.dumps(run))
    csv = tmp_path / "sim.csv"
    quiet = csv.read_text().replace("10000000", "11000001")
    csv.write_text(quiet)
    assert cli.summarize(path)["rq2"]["quiet"]
    csv.write_text(quiet.replace("5,100,11000001", f"5,100,{level}"))
    with pytest.raises(ValueError, match="event marker active|resolved markers"):
        cli.summarize(path, chunk_rows=2)
    run["markers"] = old_map
    path.write_text(json.dumps(run))
    with pytest.raises(ValueError, match="full board marker map"):
        cli.summarize(path)


@pytest.mark.parametrize(
    "state_channels,states",
    [
        ([0], {"1": "connected"}),
        ([0, 1], {"1": "connected"}),
        ([0, 1], {"0": "idle", "1": "connected", "2": "adv_slow", "3": "adv_fast"}),
    ],
)
def test_reva_rejects_incomplete_or_relabelled_state_bits(tmp_path, state_channels, states):
    from pocketpet_analysis.manifest import board_marker_map

    raw = rq2_run(tmp_path, "crystal", False, "a")
    raw["metadata"]["board_rev"] = "compact-revA"
    raw["markers"] = board_marker_map(None, "compact-revA", True) | {
        "state_channels": state_channels,
        "states": states,
    }
    run = tmp_path / "run.json"
    run.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="full board marker map"):
        cli.summarize(run)


def test_remapped_state_bits_survive_summary_round_trip(tmp_path):
    from pocketpet_analysis.manifest import board_marker_map

    raw = rq2_run(tmp_path, "crystal", False, "a")
    raw["metadata"]["board_rev"] = "compact-revA"
    raw["observations"]["reva"] = quiet_probes()
    wiring = board_marker_map(None, "compact-revA", True)
    wiring["state_channels"] = [0, 6]
    wiring["events"]["1"] = wiring["events"].pop("6")
    raw["markers"] = wiring
    capture = tmp_path / "sim.csv"
    capture.write_text(capture.read_text().replace("10000000", "10000011"))
    path = tmp_path / "run.json"
    path.write_text(json.dumps(raw))
    result = json.loads(json.dumps(cli.summarize(path)))
    check_comparison_windows([result])
    del result["event_counts"]["haptic_gate"]
    with pytest.raises(ValueError, match="synchronized HAPTIC_EN"):
        check_comparison_windows([result])
    del result["capture"]["marker_map"]
    with pytest.raises(ValueError, match="full board marker map"):
        check_comparison_windows([result])


def test_find_ack_cannot_certify_quiet_while_haptic_gate_opens(tmp_path):
    run = rq2_run(tmp_path, "crystal", False, "a")
    run["metadata"]["board_rev"] = "compact-revA"
    del run["markers"]
    csv = tmp_path / run["capture"]
    csv.write_text(csv.read_text().replace("10000000", "11000001"))
    packet = {"parameters": run["observations"]["rq2"]["before"]}
    events = [
        (1, "connected", {}),
        (2, "findRequested", {}),
        (3, "findWriteAcknowledged", {}),
        (4, "parametersRequested", {}),
        (5, "parametersReceived", packet),
        (21, "parametersRequested", {}),
        (22, "parametersReceived", packet),
    ]
    phone = tmp_path / "phone.jsonl"
    phone.write_text(
        "".join(
            json.dumps(dict(phone_ms=t, event=name, link_epoch=1, details=detail)) + "\n"
            for t, name, detail in events
        )
    )
    run["observations"]["rq2"] = cli.phone_window(phone, 10, 20, "crystal", None)
    probes = quiet_probes()
    run["observations"]["reva"] = probes
    path = tmp_path / "run.json"
    probes["haptic_gate"]["high_ms"] = [["4.9999", 5]]
    path.write_text(json.dumps(run))
    with pytest.raises(ValueError, match="HAPTIC_EN low"):
        cli.summarize(path)
    del probes["haptic_gate"]
    path.write_text(json.dumps(run))
    with pytest.raises(ValueError, match="synchronized HAPTIC_EN"):
        cli.summarize(path)
    run["observations"]["rq2"]["quiet"] = False
    path.write_text(json.dumps(run))
    assert cli.summarize(path)["rq2"]["quiet"] is False
    probes["panel_disp"]["high_ms"] = [[0, 4], [4.01, 10]]
    path.write_text(json.dumps(run))
    dropout = cli.summarize(path)
    assert dropout["capture"]["panel_feedback"]["status"] == "mismatch"
    assert "DISP went low" in dropout["capture"]["panel_feedback"]["reason"]
    with pytest.raises(ValueError, match="continuous panel_disp"):
        check_comparison_windows([dropout])


@pytest.mark.parametrize("case", ["counter", "override", "lost", "markers", "calibration", "gap"])
def test_invalid_window(tmp_path, case):
    run = rq2_run(tmp_path, "RC", False, "a")
    obs = run["observations"]["rq2"]
    if case == "counter":
        obs["after"]["updateCount"] += 1
    elif case == "override":
        obs["after"]["activeUs"] = obs["before"]["activeUs"] = 20000
    elif case == "lost":
        obs["same_link"] = False
    elif case == "calibration":
        obs.pop("calibration_period_ms")
    else:
        path = tmp_path / "sim.csv"
        content = (
            path.read_text().replace("10000000", "00000000", 1)
            if case == "markers"
            else (path.read_text().replace("5,100,10000000\n", ""))
        )
        path.write_text(content)
    path = tmp_path / "run.json"
    path.write_text(json.dumps(run))
    assert cli.main(["summarize", str(path)]) == 1


def test_phone_log_window(tmp_path, capsys):
    run = rq2_run(tmp_path, "RC", False, "a")
    obs = run["observations"]["rq2"]
    packet = {"parameters": obs["before"]}

    def row(t, event, details=None, epoch=1):
        return dict(phone_ms=t, event=event, link_epoch=epoch, details=details or {})

    start = [
        row(0, "sessionStarted", epoch=0),
        row(1, "connected"),
        row(2, "parametersRequested"),
        row(3, "parametersReceived", packet),
    ]
    end = [row(41, "parametersRequested"), row(42, "parametersReceived", packet)]
    log = tmp_path / "phone.jsonl"
    args = [
        "phone-window",
        str(log),
        "--start-ms",
        "10",
        "--end-ms",
        "40",
        "--lfclk",
        "RC",
        "--calibration-period-ms",
        "4000",
    ]

    def write(rows):
        log.write_text("".join(json.dumps(r) + "\n" for r in rows))

    write(start + [end[0], row(42, "invalidState"), end[1]])
    assert cli.main(args) == 0
    extracted = json.loads(capsys.readouterr().out)
    assert extracted == obs | {
        "phone_window": {
            "start_ms": 10,
            "end_ms": 40,
            "link_epoch": 1,
            "session_id": hashlib.sha256(log.read_bytes()).hexdigest(),
        }
    }
    # A 30 ms phone window cannot validate this 10 ms capture.
    run["observations"]["rq2"] = extracted
    path = tmp_path / "run.json"
    path.write_text(json.dumps(run))
    with pytest.raises(ValueError, match="duration disagrees"):
        cli.summarize(path)
    start[0]["details"]["session_id"] = "session-a"
    write(start + end)
    matched_args = args.copy()
    matched_args[matched_args.index("--end-ms") + 1] = "20"
    assert cli.main(matched_args) == 0
    matched = json.loads(capsys.readouterr().out)
    run["observations"]["rq2"] = matched
    path.write_text(json.dumps(run))
    assert cli.summarize(path)["rq2"]["phone_window"] == {
        "start_ms": 10,
        "end_ms": 20,
        "link_epoch": 1,
        "session_id": "session-a",
    }
    stable_id = start[0]["details"].pop("session_id")
    csv = tmp_path / run["capture"]
    write(start + end)
    with pytest.raises(ValueError, match="complete original log"):
        cli.phone_window(log, 10, 20, "RC", 4000, capture=csv, phone_at_capture_start_ms=10)
    legacy_rows = start + end + [row(45, "sessionEnded")]
    write(legacy_rows)
    first_id = cli.phone_window(log, 10, 20, "RC", 4000)["phone_window"]["session_id"]
    log.write_bytes(b"\r\n".join(json.dumps(r, sort_keys=True).encode() for r in legacy_rows))
    assert cli.phone_window(log, 10, 20, "RC", 4000)["phone_window"]["session_id"] == first_id
    start[0]["details"]["session_id"] = stable_id
    for middle in ("disconnected", "serviceInvalidated", "parametersRequested"):
        write(start + [row(20, middle)] + end)
        assert cli.main(args) == 1
    write(start + [end[0], row(42, "parametersReadFailed")])
    assert cli.main(args) == 1

    for middle in (
        [row(20, "findRequested")],
        [row(10, "stateReceived")],
        [row(40, "subscription")],
        [row(8, "subscriptionRequested")],
        [row(8, "hapticSubscriptionRequested"), row(9, "subscription")],
        [row(20, "hapticSubscription", {"enabled": False})],
        [row(8, "sensorSleepRequested")],
        [row(8, "panelStatusRequested"), row(9, "stateReceived")],
        [row(8, "panelStatusRequested"), row(12, "panelStatus", {"available": True})],
        [row(8, "findRequested")],
    ):
        write(start + middle + end)
        assert cli.main(args) == 1
    assert cli.main([*args, "--allow-activity"]) == 0

    for bad in [
        row(5, "sensorSleep", {"verified": False}),
        row(5, "sensorSleepUnverified"),
        row(5, "panelUnavailable"),
        row(5, "panelStatus", {"available": False}),
    ]:
        write(start + [bad] + end)
        assert cli.main([*args, "--allow-activity"]) == 1
    write(start + [row(5, "sensorSleepRequested"), row(6, "sensorSleep", {"verified": True})] + end)
    assert cli.main(args) == 0
    write(
        start + [row(5, "panelStatusRequested"), row(6, "panelStatus", {"available": True})] + end
    )
    assert cli.main(args) == 0

    packet["parameters"] = packet["parameters"] | {"observedLFClock": "RC"}
    write(start + end)
    no_clock = [*args[: args.index("--lfclk")], "--calibration-period-ms", "4000"]
    assert cli.main(no_clock) == 0
    assert cli.main([*no_clock, "--lfclk", "crystal"]) == 1
    end[1]["details"] = {"parameters": packet["parameters"] | {"observedLFClock": "crystal"}}
    write(start + end)
    assert cli.main(no_clock) == 1


def test_quiet_charge_verifies_event_lines(tmp_path):
    run = rq2_run(tmp_path, "crystal", False, "a")
    path = tmp_path / "r.json"
    path.write_text(json.dumps(run))
    capture = tmp_path / "sim.csv"
    capture.write_text(capture.read_text().replace("10000000", "10010000", 1))
    with pytest.raises(ValueError, match="event marker active"):
        cli.summarize(path)
    run["observations"]["rq2"]["quiet"] = False
    path.write_text(json.dumps(run))
    assert cli.summarize(path)["rq2"]["quiet"] is False
    del run["observations"]["rq2"]["quiet"]
    del run["markers"]["events"]["3"]
    path.write_text(json.dumps(run))
    with pytest.raises(ValueError, match="need the button"):
        cli.summarize(path)


def test_formal_window_needs_clock_alignment(tmp_path):
    run = rq2_run(tmp_path, "crystal", False, "a")
    path = tmp_path / "run.json"
    path.write_text(json.dumps(run))
    legacy = cli.summarize(path)
    assert legacy["rq2"]["phone_window"] is None
    legacy["metadata"]["phase"] = "formal-frozen"
    with pytest.raises(ValueError, match="phone_window"):
        cli.clock_savings([legacy], 0, 100)
    run["metadata"]["phase"] = "formal-frozen"
    path.write_text(json.dumps(run))
    with pytest.raises(ValueError, match="phone_window"):
        cli.summarize(path)


@pytest.mark.parametrize(("span", "accepted"), [(12, True), (13, False), (1, False)])
def test_phone_and_ppk2_endpoint_resolution(tmp_path, span, accepted):
    run = rq2_run(tmp_path, "crystal", False, "a")
    run["observations"]["rq2"]["phone_window"] = {
        "start_ms": 100,
        "end_ms": 100 + span,
        "link_epoch": 1,
        "session_id": "fixture",
    }
    path = tmp_path / "run.json"
    path.write_text(json.dumps(run))
    if accepted:
        assert cli.summarize(path)["rq2"]["phone_window"]["end_ms"] == 100 + span
    else:
        with pytest.raises(ValueError, match="phone_window"):
            cli.summarize(path)


@pytest.mark.parametrize(("count", "span"), [(1001, 99), (99, 11)])
@pytest.mark.parametrize("chunk", [1, 3, 97, 2000])
def test_inferred_fractional_period_includes_both_exact_tolerance_limits(
    tmp_path, count, span, chunk
):
    run = rq2_run(tmp_path, "crystal", False, "a")
    del run["sample_period_s"]
    # Retain the absolute acquisition clock, including a nonzero origin.
    csv = tmp_path / run["capture"]
    csv.write_text(
        "Timestamp(ms),Current(uA),D0-D7\n"
        + "".join(f"{Decimal('12100.1') + Decimal(i) / 10},30,10000000\n" for i in range(count))
    )
    window = {"start_ms": 100, "end_ms": 100 + span, "session_id": "session", "link_epoch": 1}
    run["observations"]["rq2"]["phone_window"] = window
    path = tmp_path / "run.json"
    path.write_text(json.dumps(run))
    assert cli.summarize(path, chunk_rows=chunk)["capture"]["sample_period_s"] == 0.0001
    window["end_ms"] += -1 if count == 1001 else 1
    path.write_text(json.dumps(run))
    with pytest.raises(ValueError, match="duration disagrees"):
        cli.summarize(path, chunk_rows=chunk)


@pytest.mark.parametrize("origin", [0, 72000000])
@pytest.mark.parametrize(
    ("count", "phone_span", "outside_period_s"),
    [(99, 11, 0.00009999999), (1001, 99, 0.0001000000005)],
)
def test_phone_tolerance_uses_the_integrated_period(
    tmp_path, origin, count, phone_span, outside_period_s
):
    run = rq2_run(tmp_path, "crystal", False, "a")
    csv = tmp_path / run["capture"]
    csv.write_text(
        "Timestamp(ms),Current(uA),D0-D7\n"
        + "".join(f"{origin + Decimal(i) / 10},30,10000000\n" for i in range(count))
    )
    run["metadata"]["phase"] = "formal-frozen"
    run["observations"]["rq2"] = import_bound_window(tmp_path, run, 100, 100 + phone_span)
    path = tmp_path / "window.json"
    run["sample_period_s"] = 0.0001
    path.write_text(json.dumps(run))
    summary = cli.summarize(path)
    # Compare also reads compact summaries produced by earlier analyzer versions.
    summary["capture"]["sample_period_s"] = outside_period_s
    with pytest.raises(ValueError, match="duration disagrees"):
        check_comparison_windows([summary])
    run["sample_period_s"] = outside_period_s
    path.write_text(json.dumps(run))
    with pytest.raises(ValueError, match="duration disagrees"):
        cli.summarize(path)


@pytest.mark.parametrize("chunk_rows", [17, 10000])
@pytest.mark.parametrize("varied", [False, True])
def test_inference_ranks_original_decimal_steps_across_chunks(tmp_path, chunk_rows, varied):
    run = rq2_run(tmp_path, "crystal", False, "a")
    del run["sample_period_s"]
    origin = Decimal("36000000.01")
    timestamps = [origin + i * Decimal("0.2") for i in range(1001)]
    if varied:
        pattern = (0, 1, -1, 0)
        for i in range(1, 1000):
            timestamps[i] += Decimal("0.00000001") * pattern[i % 4]
    else:
        timestamps = [Decimal(str(float(origin) + i * 0.2)) for i in range(1001)]
    expected = median([b - a for a, b in pairwise(timestamps)]) / 1000
    assert expected == (Decimal("0.000200000005") if varied else Decimal("0.0002"))
    csv = tmp_path / run["capture"]
    csv.write_text(
        "Timestamp(ms),Current(uA),D0-D7\n" + "".join(f"{t},30,10000000\n" for t in timestamps)
    )
    path = tmp_path / "run.json"
    path.write_text(json.dumps(run))
    assert cli.summarize(path, chunk_rows)["capture"]["sample_period_s"] == float(expected)
    run["observations"]["rq2"]["phone_window"] = {
        "start_ms": 10,
        "end_ms": 209,
        "link_epoch": 1,
        "session_id": "one",
    }
    path.write_text(json.dumps(run))
    if varied:
        with pytest.raises(ValueError, match="duration disagrees"):
            cli.summarize(path, chunk_rows)
    else:
        assert cli.summarize(path, chunk_rows)["rq2"]["quiet"]


@pytest.mark.parametrize(
    ("origin", "jitter_ms", "accepted"),
    [
        ("1000000000000", "0", True),
        ("36000000", "0.00000109999", True),
        ("36000000.00000005", "0.00000110001", False),
    ],
)
@pytest.mark.parametrize("inferred", [False, True])
def test_rq2_regularity_uses_each_original_timestamp_step(
    tmp_path, origin, jitter_ms, accepted, inferred
):
    run = rq2_run(tmp_path, "crystal", False, "a")
    if inferred:
        del run["sample_period_s"]
    else:
        run["sample_period_s"] = 0.0001
    stamps = [Decimal(origin) + Decimal(i) / 10 for i in range(1001)]
    stamps[500] += Decimal(jitter_ms)
    csv = tmp_path / run["capture"]
    csv.write_text(
        "Timestamp(ms),Current(uA),D0-D7\n" + "".join(f"{t},30,10000000\n" for t in stamps)
    )
    path = tmp_path / "run.json"
    path.write_text(json.dumps(run))
    if accepted:
        assert cli.summarize(path)["capture"]["irregular_steps"] == 0
    else:
        with pytest.raises(ValueError, match="continuous connected capture"):
            cli.summarize(path)


def test_actual_adc_bounds_and_adjacent_phone_traffic(tmp_path):
    raw = rq2_run(tmp_path, "crystal", False, "a")
    csv = tmp_path / raw["capture"]
    raw["metadata"]["phase"] = "formal-frozen"
    packet = {"parameters": raw["observations"]["rq2"]["before"]}
    rows = [
        (0, "sessionStarted", {"session_id": "test-session"}),
        (90, "parametersReceived", packet),
        (99, "stateReceived", {}),
        (110, "findRequested", {}),
        (115, "findWriteAcknowledged", {}),
        (120, "parametersRequested", {}),
        (121, "parametersReceived", packet),
        (122, "sessionEnded", {}),
    ]
    log = tmp_path / "phone.jsonl"
    log.write_text(
        "".join(
            json.dumps(dict(phone_ms=t, event=name, details=details, link_epoch=1)) + "\n"
            for t, name, details in rows
        )
    )
    obs = cli.phone_window(
        log, 100, 108, "crystal", None, capture=csv, phone_at_capture_start_ms=100
    )
    window = obs["phone_window"]
    assert (window["clear_after_ms"], window["clear_before_ms"]) == (99, 110)
    raw["observations"]["rq2"] = obs
    path = tmp_path / "run.json"
    path.write_text(json.dumps(raw))
    s = cli.summarize(path)  # 100–110 ms, the following request is outside the half-open capture.
    # The same nominal ten samples cannot explain a measured 13 ms capture.
    s["capture"]["last_sample_ms"] += 3
    with pytest.raises(ValueError, match="duration disagrees"):
        check_comparison_windows([s])
    window.update(start_ms=100, end_ms=109, phone_at_capture_start_ms=101)
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="phone traffic overlaps"):
        cli.summarize(path)
    window.update(phone_at_capture_start_ms=99)
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="phone traffic overlaps"):
        cli.summarize(path)
    del window["clear_before_ms"], window["clear_after_ms"]
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="import phone-window again"):
        cli.summarize(path)
    window.update(phone_at_capture_start_ms=100, end_ms=110)
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="original phone log"):
        cli.summarize(path)


def test_formal_clock_windows_are_bound_to_the_csv_and_the_external_clock(tmp_path):
    runs = []
    for i in range(10):
        for clock in ("crystal", "RC"):
            for long in (False, True):
                raw = rq2_run(tmp_path, clock, long, str(i))
                raw["metadata"]["phase"] = "formal-frozen"
                current = 40 + 10 * (clock == "RC") + 20 * long + i
                csv = tmp_path / raw["capture"]
                csv.write_text(
                    "Timestamp(ms),Current(uA),D0-D7\n"
                    + "".join(f"{t},{current},10000000\n" for t in range(1001))
                )
                obs = raw["observations"]["rq2"]
                packet = {"parameters": obs["before"] | {"observedLFClock": clock}}
                start = 2000 * len(runs) + 10
                rows = [
                    (0, "sessionStarted", {"session_id": "bench-session"}),
                    (start - 2, "parametersRequested", {}),
                    (start - 1, "parametersReceived", packet),
                    (start + 1010, "parametersRequested", {}),
                    (start + 1011, "parametersReceived", packet),
                    (start + 1012, "sessionEnded", {}),
                ]
                log = tmp_path / "phone.jsonl"
                log.write_text(
                    "".join(
                        json.dumps(
                            {
                                "event": kind,
                                "details": details,
                                "phone_ms": t,
                                "link_epoch": i + 1,
                            }
                        )
                        + "\n"
                        for t, kind, details in rows
                    )
                )
                raw["observations"]["rq2"] = cli.phone_window(
                    log,
                    start,
                    start + 999,
                    clock,
                    obs.get("calibration_period_ms"),
                    capture=csv,
                    phone_at_capture_start_ms=start,
                )
                path = tmp_path / "run.json"
                path.write_text(json.dumps(raw))
                runs.append(cli.summarize(path))
    report = cli.clock_savings(runs, 0, 100)
    assert len(report["block_ids"]) == 10 and report["condition"] == "idle"
    legacy = runs[0] | {"capture": runs[0]["capture"].copy()}
    del legacy["capture"]["sample_clock"]
    with pytest.raises(ValueError, match="again to verify its sampling period"):
        cli.clock_savings([legacy, *runs[1:]], 0, 100)
    paired = []
    for r in runs:
        role = "baseline" if r["rq2"]["parameters"]["requestedUnits"] == 24 else "candidate"
        paired.append(r | {"condition": r["rq2"]["observed_lfclk"], "role": role, "variant": role})
    assert all(c["pairs"] == 10 for c in cli.compare_runs(paired, seed=0))
    assert cli.clock_savings(paired, 0, 100)["condition"] == "idle"
    desk = [r | {"condition": f"desk-{r['condition']}"} for r in paired]
    assert cli.clock_savings(desk, 0, 100)["condition"] == "desk"
    for wrong_role in ("both", "candidate"):
        swapped = [
            r | {"condition": "desk-crystal" if r["condition"] == "desk-RC" else "desk-RC"}
            if wrong_role == "both" or r["role"] == wrong_role
            else r
            for r in desk
        ]
        with pytest.raises(ValueError, match="clock qualifier"):
            cli.compare_runs(swapped, seed=0)
        with pytest.raises(ValueError, match="clock qualifier"):
            cli.clock_savings(swapped, 0, 100)
    assert (
        cli.clock_savings([r | {"condition": "desk"} for r in runs], 0, 100)["condition"] == "desk"
    )
    for different_placement in (
        lambda r: int(r["pair_id"]) >= 5,
        lambda r: r["role"] == "candidate",
        lambda r: r["rq2"]["observed_lfclk"] == "RC",
    ):
        mixed = [
            r | {"condition": r["condition"].replace("desk", "bag")}
            if different_placement(r)
            else r
            for r in desk
        ]
        with pytest.raises(ValueError, match="one representative condition"):
            cli.clock_savings(mixed, 0, 100)
    with pytest.raises(ValueError, match="one representative condition"):
        cli.clock_savings([runs[0], *desk[1:]], 0, 100)
    params = runs[-1]["rq2"]["parameters"]
    for field in ("configuredTxDBm", "latency", "timeoutUnits"):
        params[field] += 1
        with pytest.raises(ValueError, match=field):
            cli.compare_runs(paired, seed=0)
        with pytest.raises(ValueError, match=field):
            cli.clock_savings(runs, 0, 100)
        params[field] -= 1
    window = runs[-1]["rq2"]["phone_window"]
    digest = window.pop("capture_sha256")
    with pytest.raises(ValueError, match="bound to this PPK2 CSV"):
        cli.clock_savings(runs, 0, 100)
    window["capture_sha256"] = runs[0]["capture"]["sha256"]
    with pytest.raises(ValueError, match="bound to this PPK2 CSV"):
        cli.clock_savings(runs, 0, 100)
    window["capture_sha256"] = digest
    window["phone_at_capture_start_ms"] -= 5
    with pytest.raises(ValueError, match="synchronized PPK2 start"):
        cli.clock_savings(runs, 0, 100)
    previous = runs[0]["rq2"]["phone_window"]
    window["session_id"] = previous["session_id"].upper()
    for shift in (0, 100):
        for field in (
            "start_ms",
            "end_ms",
            "phone_at_capture_start_ms",
            "clear_after_ms",
            "clear_before_ms",
        ):
            window[field] = previous[field] + shift
        with pytest.raises(ValueError, match="overlapping or reused phone_window"):
            cli.clock_savings(runs, 0, 100)
    paired = [
        r | {"condition": "quiet", "role": role, "variant": role, "pair_id": str(i // 2)}
        for i, (r, role) in enumerate(zip(runs, ["baseline", "candidate"] * 20, strict=True))
    ]
    with pytest.raises(ValueError, match="overlapping or reused phone_window"):
        cli.compare_runs(paired, seed=0)


def test_desktop_sessions_serve_pilots_only(tmp_path):
    raw = rq2_run(tmp_path, "crystal", False, "a")
    csv = tmp_path / raw["capture"]
    csv.write_text(
        "Timestamp(ms),Current(uA),D0-D7\n" + "".join(f"{t},40,10000000\n" for t in range(1001))
    )
    packet = {"parameters": raw["observations"]["rq2"]["before"] | {"observedLFClock": "crystal"}}
    rows = [
        (0, "sessionStarted", {"session_id": "desk-session", "central": "desktop"}),
        (8, "parametersRequested", {}),
        (9, "parametersReceived", packet),
        (1020, "parametersRequested", {}),
        (1021, "parametersReceived", packet),
    ]
    log = tmp_path / "desktop.jsonl"
    log.write_text(
        "".join(
            json.dumps({"event": e, "details": d, "phone_ms": t, "link_epoch": 1}) + "\n"
            for t, e, d in rows
        )
    )
    obs = cli.phone_window(
        log, 10, 1009, "crystal", None, capture=csv, phone_at_capture_start_ms=10
    )
    assert obs["phone_window"]["central"] == "desktop"
    raw["observations"]["rq2"] = obs
    path = tmp_path / "run.json"
    path.write_text(json.dumps(raw))
    assert cli.summarize(path)["rq2"]["phone_window"]["central"] == "desktop"
    raw["metadata"]["phase"] = "formal-frozen"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="iPhone central"):
        cli.summarize(path)
