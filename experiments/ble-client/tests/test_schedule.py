import json

import pytest

from pocketpet_ble import schedule


def test_periodic_without_jitter_is_evenly_spaced():
    assert schedule.periodic(3, 2.0, start_s=1.0) == [1.0, 3.0, 5.0]


def test_periodic_jitter_is_seeded_and_bounded():
    first = schedule.periodic(20, 5.0, jitter_s=1.0, seed=7)

    assert first == schedule.periodic(20, 5.0, jitter_s=1.0, seed=7)
    assert first != schedule.periodic(20, 5.0, jitter_s=1.0, seed=8)
    for i, offset in enumerate(first):
        assert i * 5.0 <= offset < i * 5.0 + 1.0
    assert schedule.validate(first) == first


@pytest.mark.parametrize(
    "kwargs",
    [
        {"count": -1, "interval_s": 1.0},
        {"count": 2, "interval_s": 0.0},
        {"count": 2, "interval_s": 1.0, "jitter_s": 1.0},
        {"count": 1, "interval_s": 1.0, "start_s": -1.0},
    ],
)
def test_periodic_rejects_bad_parameters(kwargs):
    with pytest.raises(ValueError):
        schedule.periodic(**kwargs)


def test_load_reads_and_validates_a_file(tmp_path):
    path = tmp_path / "finds.json"
    path.write_text(json.dumps({"find_s": [0.5, 2, 7.25]}), encoding="utf-8")

    assert schedule.load(path) == [0.5, 2.0, 7.25]


@pytest.mark.parametrize(
    "document",
    [[1.0], {"find_s": [2.0, 1.0]}, {"find_s": [1.0, 1.0]}, {"find_s": [-1.0]}, {"find_s": [True]}],
)
def test_load_rejects_bad_files(tmp_path, document):
    path = tmp_path / "finds.json"
    path.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(ValueError):
        schedule.load(path)
