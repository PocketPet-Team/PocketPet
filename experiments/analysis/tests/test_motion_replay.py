import json
import subprocess
from pathlib import Path

import pytest

from pocketpet_analysis import cli
from pocketpet_analysis.schedule import Schedule, replay_source

RIG = Path(__file__).resolve().parents[2] / "replay-controller"


def test_motion_scores_original_recording(tmp_path, capsys):
    sidecar = tmp_path / "motion.json"
    (tmp_path / "wake.csv").write_text("time_ms\n10\n24.5\n30\n85\n")
    raw = {
        "run_id": "simulation",
        "condition": "bag",
        "duration_ms": 100,
        "pickup_window_ms": 5,
        "interrupts_csv": "wake.csv",
        "pickup_times_ms": [20, 50, 80],
        "metadata": {
            "board_rev": "synthetic",
            "firmware_sha": "abcdef0",
            "phase": "pilot",
            "phone_model": "none",
            "os_version": "none",
            "supply_v": 3.7,
            "ambient_temp_c": 20,
        },
    }
    sidecar.write_text(json.dumps(raw))
    assert cli.main(["score-motion", str(sidecar)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert [x["wake_ms"] for x in result["detections"]] == [24.5, None, 85]
    assert (result["missed_pickups"], result["unnecessary_wakes"]) == (1, 2)
    assert result["unnecessary_wakes_per_hour"] == pytest.approx(72000)
    for labels in ([95], [20, 25]):
        sidecar.write_text(json.dumps(raw | {"pickup_times_ms": labels}))
        assert cli.main(["score-motion", str(sidecar)]) == 1
    (tmp_path / "wake.csv").write_text("time_ms\n0.8\n2.800001\n")
    sidecar.write_text(json.dumps(raw | {"pickup_times_ms": [0.1, 2.1], "pickup_window_ms": 0.7}))
    assert cli.main(["score-motion", str(sidecar)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert [row["wake_ms"] for row in result["detections"]] == [0.8, None]
    sidecar.write_text(json.dumps(raw | {"pickup_times_ms": []}))
    for log in ["time_ms\n-1\n", "time_ms\n7\n6\n", "time_ms\nnan\n", "time_ms\n100\n"]:
        (tmp_path / "wake.csv").write_text(log)
        assert cli.main(["score-motion", str(sidecar)]) == 1


@pytest.mark.parametrize("times", [(), (0, 10, 95)])
def test_schedule_to_rig(tmp_path, times):
    schedule = Schedule("simulation", 100, 1, times, {})
    path = tmp_path / "schedule.json"
    path.write_text(json.dumps(schedule.to_json()))
    source = tmp_path / "trial.c"
    assert cli.main(["compile-schedule", str(path), "--pulse-ms", "5", "-o", str(source)]) == 0
    program = tmp_path / "preview"
    subprocess.run(
        [
            "cc",
            "-std=c11",
            "-Wall",
            "-Werror",
            "-I",
            str(RIG),
            str(RIG / "replay.c"),
            str(RIG / "preview.c"),
            str(source),
            "-o",
            str(program),
        ],
        check=True,
    )
    lines = subprocess.check_output([program], text=True).splitlines()
    assert lines == ["time_ms,high", *(row for t in times for row in (f"{t},1", f"{t + 5},0"))]


@pytest.mark.parametrize(("times", "width"), [((0, 5), 5), ((99,), 2), ((), 0), ((), 2**32)])
def test_rig_rejects_unrepresentable_pulses(times, width):
    with pytest.raises(ValueError):
        replay_source(Schedule("s", 100, 1, times, {}), width)


def test_recorded_replay_reports_extra_and_missing_wakes(tmp_path, capsys):
    schedule = Schedule("synthetic", 100, 5, (10, 30, 80), {})
    schedule_file = tmp_path / "schedule.json"
    schedule_file.write_text(json.dumps(schedule.to_json()))
    record = {
        "run_id": "mock",
        "condition": "smoke",
        "duration_ms": 120,
        "schedule_origin_ms": 10,
        "tolerance_ms": 3,
        "interrupts_csv": "wake.csv",
        "metadata": {
            "board_rev": "synthetic",
            "firmware_sha": "abcdef0",
            "supply_v": 3.7,
            "ambient_temp_c": 20,
            "phone_model": "none",
            "os_version": "none",
            "phase": "pilot",
        },
    }
    path = tmp_path / "r.json"
    path.write_text(json.dumps(record))
    csv = tmp_path / "wake.csv"
    csv.write_text("time_ms\n0\n19\n20\n40.25\n110\n")
    args = ["check-replay", str(path), str(schedule_file)]
    assert cli.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["extra_ms"] == [9] and result["missing_ms"] == [80]
    assert result["max_abs_error_ms"] == 0.25 and not result["matches_schedule"]
    csv.write_text("time_ms\n17\n40\n93\n")
    assert cli.main(args) == 0 and json.loads(capsys.readouterr().out)["matches_schedule"]
    for change in ({"overflow": True}, {"duration_ms": 109}, {"tolerance_ms": 10}):
        path.write_text(json.dumps(record | change))
        assert cli.main(args) == 1
    path.write_text(json.dumps(record | {"schedule_origin_ms": 0.2, "tolerance_ms": 0.1}))
    csv.write_text("time_ms\n10.3\n30.1\n80.300001\n")
    assert cli.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["missing_ms"] == [80] and result["extra_ms"] == [80.100001]
