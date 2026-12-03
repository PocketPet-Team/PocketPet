import pytest

from pocketpet_ble import cli


def test_parser_rejects_schedule_with_count(tmp_path):
    with pytest.raises(SystemExit):
        cli._parser().parse_args(
            ["session", "--log", "x.jsonl", "--schedule", "s.json", "--count", "3"]
        )


def test_session_refuses_a_duration_shorter_than_the_schedule(tmp_path, capsys):
    log = tmp_path / "session.jsonl"
    code = cli.main(
        ["session", "--log", str(log), "--count", "3", "--interval-s", "5", "--duration-s", "4"]
    )

    assert code == 2
    assert "--duration-s" in capsys.readouterr().err
    # Validation happens before scanning, so no log is created.
    assert not log.exists()
