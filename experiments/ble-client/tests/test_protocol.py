import json
from pathlib import Path

import pytest

from pocketpet_ble import protocol

# The same vectors drive the C encoder and Swift decoder tests in apps/.
VECTORS = json.loads(
    (Path(__file__).resolve().parents[3] / "apps/TrialKitTests/Fixtures/wire.json").read_text(
        encoding="utf-8"
    )
)


@pytest.mark.parametrize("vector", VECTORS["states"])
def test_state_matches_shared_vectors(vector):
    data = bytes(vector["bytes"])
    if "error" in vector:
        with pytest.raises(protocol.PacketError) as caught:
            protocol.decode_state(data)
        assert caught.value.kind == vector["error"]
    else:
        assert protocol.decode_state(data) == vector["mood"]


@pytest.mark.parametrize("vector", VECTORS["rq2"])
def test_rq2_matches_shared_vectors(vector):
    data = bytes(vector["bytes"])
    if "error" in vector:
        with pytest.raises(protocol.PacketError) as caught:
            protocol.decode_rq2(data)
        assert caught.value.kind == vector["error"]
    else:
        # Field names and the absent clock on version 1 match the app's log.
        assert protocol.decode_rq2(data) == vector["fields"]


def test_find_request_is_the_accepted_vector():
    accepted = [v for v in VECTORS["find"] if "error" not in v]

    assert [bytes(v["bytes"]) for v in accepted] == [protocol.FIND_REQUEST]
