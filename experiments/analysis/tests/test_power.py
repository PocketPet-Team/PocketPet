import copy
import json

import pytest

from pocketpet_analysis import cli
from pocketpet_analysis.power import mixed_day


def dump(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


@pytest.fixture
def profile(tmp_path):
    # Four one-second samples: quiet, transfer, transfer + button, transfer.
    raw = {
        "capture": "test.csv",
        "source_recording": "test.csv",
        "run_id": "profile",
        "sample_period_s": 1,
        "metadata": {
            "board_rev": "synthetic",
            "board_id": "sim",
            "firmware_sha": "0000000",
            "supply_v": 3.3,
            "phone_model": "none",
            "os_version": "none",
            "ambient_temp_c": 20,
            "phase": "pilot",
        },
        "markers": {"events": {"0": "transfer", "1": "button"}},
    }
    (tmp_path / "test.csv").write_text(
        "Timestamp(ms),Current(uA),D0-D7\n0,10,00000000\n1000,30,10000000\n"
        "2000,90,11000000\n3000,50,10000000\n4000,10,00000000\n"
    )
    manifest = tmp_path / "profile.json"
    dump(manifest, raw)
    return raw, cli.summarize(manifest)


def workload():
    return {
        "workload": "mixed-sim",
        "state_hours": {"run": 24},
        "event_segments": [
            {"state": "run", "events": ["transfer"], "count": 8},
            {"state": "run", "events": ["button", "transfer"], "count": 2},
        ],
    }


def test_mixed_day_cli_and_full_day_capture(tmp_path, profile, capsys):
    raw, summary = profile
    path = dump(tmp_path / "p.summary.json", summary)
    definition = dump(tmp_path / "workload.json", workload())
    # A separate, low-rate synthetic export with exactly one day's integrated charge.
    raw.update(
        run_id="whole-day",
        capture="day.csv",
        source_recording="day.csv",
        markers={},
        workload="mixed-sim",
        sample_period_s=60,
    )
    (tmp_path / "day.csv").write_text(
        "Timestamp(ms),Current(uA)\n" + "\n".join(f"{i * 60000},20" for i in range(1440))
    )
    day = tmp_path / "day.summary.json"
    assert cli.main(["summarize", dump(tmp_path / "day.json", raw), "-o", str(day)]) == 0
    assert (
        cli.main(
            ["mixed-day", path, definition, "--capacity-mah", "20", "--measured-day", str(day)]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    # Each transfer-only segment averages (20 + 40) / 2 uC above background.
    expected = 0.24 + (8 * 30 + 2 * 80) / 3.6e6
    assert report["modeled_daily_mah"] == pytest.approx(expected)
    assert report["within_modeled_budget"]
    assert report["measured_24h"]["charge_mah"] == pytest.approx(0.48)
    assert report["measured_24h"]["within_budget"] is False
    measured = json.loads(day.read_text())
    for field in ("run_id", "sha256"):
        reused = copy.deepcopy(measured)
        if field == "run_id":
            reused[field] = summary[field]
        else:
            reused["capture"][field] = summary["capture"][field]
        with pytest.raises(ValueError, match="requires a separate"):
            mixed_day(summary, workload(), 20, reused)

    # A cropped profile keeps its parent acquisition even after CSV reformatting.
    day_csv = tmp_path / "day.csv"
    lines = day_csv.read_text().splitlines()
    (tmp_path / "first-hour.csv").write_text("\n".join(lines[:61]))
    master = tmp_path / "master.csv"
    master.write_text(day_csv.read_text().replace(",20", ",20.000"))
    raw.update(capture="first-hour.csv", source_recording=master.name, run_id="first-hour")
    dump(tmp_path / "crop.json", raw)
    cropped = cli.summarize(tmp_path / "crop.json")
    simple_day = workload() | {"event_segments": []}
    with pytest.raises(ValueError, match="separate acquisition"):
        mixed_day(cropped, simple_day, 20, measured)
    cropped["capture"].pop("source_sha256")
    with pytest.raises(ValueError, match="source_recording"):
        mixed_day(cropped, simple_day, 20, measured)
    master.write_text(master.read_text().replace("0,20.000", "0,21.000", 1))
    with pytest.raises(ValueError, match="must contain the exported waveform"):
        cli.summarize(tmp_path / "crop.json")


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda w: w["state_hours"].update(run=23), "total 24"),
        (lambda w: w["event_segments"][-1].update(count=-1), "integer count"),
        (lambda w: w["event_segments"].append(w["event_segments"][0]), "duplicate"),
        (lambda w: w["event_segments"][-1].update(count=90000), "available time"),
    ],
)
def test_invalid_workload(profile, edit, message):
    _, summary = profile
    w = workload()
    edit(w)
    with pytest.raises(ValueError, match=message):
        mixed_day(summary, w, 100, None)


def test_budget_short_or_unmatched_day(profile):
    _, summary = profile
    day = copy.deepcopy(summary)
    day["workload"] = "mixed-sim"
    with pytest.raises(ValueError, match="continuous 24-hour"):
        mixed_day(summary, workload(), 90, day)
    # A misdeclared sample period can yield a full day of integrated samples in a short export.
    day["total"]["duration_s"] = 86400
    with pytest.raises(ValueError, match="continuous 24-hour"):
        mixed_day(summary, workload(), 90, day)
    day["metadata"]["board_id"] = "another"
    with pytest.raises(ValueError, match="match the workload"):
        mixed_day(summary, workload(), 90, day)


@pytest.mark.parametrize(
    ("reference", "passed"),
    [
        ({"reference_ua": 100}, True),
        ({"resistance_ohm": 33000}, True),
        ({"reference_ua": 90}, False),
    ],
)
def test_precision_load(tmp_path, profile, reference, passed):
    raw, _ = profile
    raw.update(markers={}, calibration=reference | {"tolerance_pct": 2})
    (tmp_path / "test.csv").write_text("Timestamp(ms),Current(uA)\n0,100\n1000,104\n")
    path = tmp_path / "cal.json"
    dump(path, raw)
    report = cli.summarize(path)["calibration"]
    assert report["measured_ua"] == 102 and report["within_tolerance"] is passed
    if passed:
        assert report["expected_ua"] == 100 and report["error_pct"] == 2
    (tmp_path / "test.csv").write_text("Timestamp(ms),Current(uA)\n0,100\n2000,104\n")
    with pytest.raises(ValueError, match="missing samples"):
        cli.summarize(path)


def test_timed_discharge_requires_observed_cutoff():
    from pocketpet_analysis.power import discharge

    run = {
        "run_id": "discharge-test",
        "workload": "mixed-day",
        "full_at_start": True,
        "cutoff_criterion": "synthetic cutoff signal",
        "start_s": 1,
        "end_s": 86401,
        "cutoff_observed": False,
        "metadata": {
            "board_rev": "synthetic",
            "firmware_sha": "abc1234",
            "phase": "pilot",
            "phone_model": "sim",
            "os_version": "sim",
            "supply_v": 3.7,
            "ambient_temp_c": 20,
        },
    }
    partial = discharge(run)
    assert partial["elapsed_days"] == 1 and partial["runtime_days"] is None
    assert partial["measured_usable_capacity_mah"] is None
    run.update(cutoff_observed=True, meter_start_mah=22, meter_end_mah=82)
    final = discharge(run)
    assert (final["runtime_days"], final["allowance_mah_per_day_60d"]) == (1, 1)
    for change in (dict(full_at_start=False), dict(end_s=1), dict(meter_end_mah=0)):
        with pytest.raises(ValueError):
            discharge(run | change)
