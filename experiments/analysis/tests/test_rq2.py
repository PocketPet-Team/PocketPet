import json

import pytest

from pocketpet_analysis import cli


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
    assert json.loads(capsys.readouterr().out) == obs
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
        [row(8, "findRequested")],
    ):
        write(start + middle + end)
        assert cli.main(args) == 1
    assert cli.main([*args, "--allow-activity"]) == 0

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
