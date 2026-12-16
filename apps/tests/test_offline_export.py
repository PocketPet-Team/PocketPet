"""Check the Swift recorder's exports through the analysis CLI. Run on macOS."""

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def replay():
    subprocess.run(["swift", "build", "--product", "trial-replay"], cwd=ROOT, check=True)
    build = subprocess.check_output(["swift", "build", "--show-bin-path"], cwd=ROOT, text=True)
    return Path(build.strip()) / "trial-replay"


@pytest.mark.parametrize(
    ("scenario", "latency", "recovery", "missed_updates"),
    [("recovered", 200, 80, 0), ("timeouts", None, None, 2), ("lateFind", 2010, 80, 0)],
)
def test_export(replay, tmp_path, scenario, latency, recovery, missed_updates):
    output = subprocess.check_output([replay, scenario, tmp_path], text=True)
    manifest = Path(output.strip())
    raw = json.loads(manifest.read_text())
    assert raw["markers"] == json.loads((ROOT / "firmware/app/ppk2-markers.json").read_text())
    assert raw["metadata"]["evidence"] == "synthetic"
    assert raw["parameter_reads"][0]["requested_interval_us"] == 120000
    assert raw["parameter_reads"][0]["active_interval_us"] == 30000
    assert raw["phone_events"][-1]["input"] == "end"

    summary_path = tmp_path / "summary.json"
    subprocess.run(["pocketpet-analysis", "summarize", manifest, "-o", summary_path], check=True)
    summary = json.loads(summary_path.read_text())
    assert summary["rq3"]["trials"][0]["recovery_ms"] == recovery
    assert summary["rq3"]["timeouts"] == int(recovery is None)
    assert summary["rq4"]["freshness_failures"] == missed_updates
    assert summary["rq4"]["undelivered"] == missed_updates
    counts = summary["responses"]["by_kind"]["find"]
    assert counts["latencies_ms"] == [latency]
    assert counts["timeouts"] == int(latency is None)
    assert counts["successes"] == int(scenario == "recovered")
    report = subprocess.check_output(["pocketpet-analysis", "response-criteria", summary_path])
    [row] = json.loads(report)
    assert row["source"] == "synthetic" and row["physical_target_met"] is None
