"""Run the bench recorder callbacks on macOS without a Bluetooth device."""

import subprocess
from pathlib import Path

APPS = Path(__file__).resolve().parents[1]


def test_panel_preflight_callbacks(tmp_path):
    # The fixture attaches a synthetic peer through a same-file extension.
    main = tmp_path / "main.swift"
    main.write_text(
        (APPS / "TrialApp/BenchCentral.swift").read_text()
        + "\n"
        + (APPS / "tests/BenchPanelFixture.swift").read_text()
    )
    executable = tmp_path / "callbacks"
    subprocess.run(
        [
            "swiftc",
            main,
            APPS / "TrialApp/PetUUID.swift",
            APPS / "TrialKit/BenchReconnect.swift",
            APPS / "TrialKit/CompanionState.swift",
            APPS / "TrialKit/Wire.swift",
            "-o",
            executable,
        ],
        check=True,
    )
    subprocess.run([executable], check=True)
