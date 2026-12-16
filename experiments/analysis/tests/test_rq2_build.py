"""Check firmware-generated RQ2 controls against independently imported phone observations."""

import copy
import json
from pathlib import Path

import pytest
from fpc_fixture import fixture, sample

from pocketpet_analysis import cli

BUILDS = Path(__file__).parent / "data" / "rq2-builds"
NEGOTIATED = {"configuredTxDBm": -4, "latency": 2, "timeoutUnits": 430, "updateCount": 9}


def use_config(raw, name):
    path = BUILDS / f"{name}.config"
    raw["observations"]["rq2"]["lf_build_config"] = str(path)
    return path


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("rq2-rc-short-minus4", "requestedUnits"),
        ("rq2-rc-long-zero", "configuredTxDBm"),
        ("rq3-rc-fixed", "CONFIG_POCKETPET_RQ2=y"),
        ("rq4-rc-batched", "CONFIG_POCKETPET_RQ2=y"),
    ],
)
def test_wrong_generated_build_for_long_rc_run(tmp_path, name, reason):
    raw = fixture(tmp_path, "RQ2", 0, clock="RC", long=True, packet=NEGOTIATED)
    use_config(raw, name)
    with pytest.raises(ValueError, match=reason):
        sample(tmp_path, raw)


def test_supplied_crystal_build_confirms_packet_and_clock(tmp_path):
    raw = fixture(tmp_path, "RQ2", 0, packet={"latency": 2, "timeoutUnits": 430})
    use_config(raw, "rq2-crystal-short")
    assert sample(tmp_path, raw)["rq2"]["lf_crystal_build"]["configured_lfclk"] == "crystal"
    use_config(raw, "rq2-rc-short-minus4")
    with pytest.raises(ValueError, match="observed_lfclk"):
        sample(tmp_path, raw)
    raw = fixture(tmp_path, "RQ2", 0, clock="RC")
    use_config(raw, "rq2-crystal-short")
    with pytest.raises(ValueError, match="observed_lfclk"):
        sample(tmp_path, raw)


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("PREF_MAX_INT=96", "PREF_MAX_INT=97", "one fixed connection interval"),
        ("PREF_TIMEOUT=400", "PREF_TIMEOUT=10", "preferred latency or supervision timeout"),
        (
            "# CONFIG_BT_CTLR_TX_PWR_DYNAMIC_CONTROL is not set",
            "CONFIG_BT_CTLR_TX_PWR_DYNAMIC_CONTROL=y",
            "TX_PWR_DYNAMIC_CONTROL=n",
        ),
        (
            "# CONFIG_BT_TRANSMIT_POWER_CONTROL is not set",
            "CONFIG_BT_TRANSMIT_POWER_CONTROL=y",
            "BT_TRANSMIT_POWER_CONTROL=n",
        ),
        (
            "# CONFIG_BT_CTLR_LE_POWER_CONTROL is not set",
            "CONFIG_BT_CTLR_LE_POWER_CONTROL=y",
            "CTLR_LE_POWER_CONTROL=n",
        ),
    ],
)
def test_config_could_build_the_fixed_rq2_packet(tmp_path, old, new, reason):
    raw = fixture(tmp_path, "RQ2", 0, clock="RC", long=True, packet=NEGOTIATED)
    config = (BUILDS / "rq2-rc-long-minus4.config").read_text()
    assert old in config
    path = tmp_path / "altered.config"
    path.write_text(config.replace(old, new))
    raw["observations"]["rq2"]["lf_build_config"] = path.name
    with pytest.raises(ValueError, match=reason):
        sample(tmp_path, raw)


def test_cached_builds_remain_bound_to_each_of_ten_blocks(tmp_path):
    runs, originals = [], []
    for i in range(10):
        for long in (False, True):
            for clock in ("crystal", "RC"):
                raw = fixture(tmp_path, "RQ2", i, clock=clock, long=long, packet=NEGOTIATED)
                if clock == "RC":
                    use_config(raw, "rq2-rc-long-minus4" if long else "rq2-rc-short-minus4")
                originals.append(tmp_path / raw["observations"]["reva"]["lcd_scs"]["fpc_edge_csv"])
                runs.append(json.loads(json.dumps(sample(tmp_path, raw))))
    for sources in ([], originals):
        assert len(cli.clock_savings(runs, 3, 100, lcd_scs_sources=sources)["block_ids"]) == 10
        assert (
            cli.compare_runs(runs[1::2], seed=3, resamples=100, lcd_scs_sources=sources)[0]["pairs"]
            == 10
        )
    old_crystal = copy.deepcopy(runs[::2])
    for r in old_crystal:
        r["rq2"]["lf_assembly"]["version"] = 2
    with pytest.raises(ValueError, match="summarize the original.*lf_build_config"):
        cli.compare_runs(old_crystal, seed=3, resamples=100)

    raw = fixture(tmp_path, "RQ2", 10, clock="RC", long=True)
    use_config(raw, "rq2-rc-long-zero")
    zero_tx = sample(tmp_path, raw)["rq2"]["lf_rc_build"]
    for case, reason in [
        ("short", "requestedUnits"),
        ("wrong-power", "configuredTxDBm"),
        ("feature-off", "CONFIG_POCKETPET_RQ2=y"),
        ("legacy", "summarize the original"),
        ("active-interval", "activeUs"),
    ]:
        mixed = copy.deepcopy(runs)
        for ix in range(3, len(mixed), 4):
            w = mixed[ix]["rq2"]
            if case == "short":
                w["lf_rc_build"] = copy.deepcopy(runs[ix - 2]["rq2"]["lf_rc_build"])
            elif case == "wrong-power":
                w["lf_rc_build"] = copy.deepcopy(zero_tx)
            elif case == "feature-off":
                w["lf_rc_build"]["rq2_config"]["CONFIG_POCKETPET_RQ2"] = "n"
            elif case == "legacy":
                del w["lf_rc_build"]["rq2_config"]
            else:
                w["parameters"]["activeUs"] = 30000
            # Keep BOTH cached copies consistent. The captured packet must
            # identify the error even without the assembly-copy check.
            w["lf_assembly"]["rc_build"] = copy.deepcopy(w["lf_rc_build"])
        for sources in ([], originals):
            with pytest.raises(ValueError, match=reason):
                cli.clock_savings(mixed, 3, 100, lcd_scs_sources=sources)
            with pytest.raises(ValueError, match=reason):
                cli.compare_runs(mixed[1::2], seed=3, resamples=100, lcd_scs_sources=sources)
