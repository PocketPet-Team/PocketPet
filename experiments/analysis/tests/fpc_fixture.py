"""Synthetic mode-0 wire acquisitions. Times are milliseconds on the instrument clock."""

import csv
import json
from decimal import Decimal
from pathlib import Path

from pocketpet_analysis import cli
from pocketpet_analysis.rq2 import phone_window

D = Decimal


def rc_config(root, period=4000, skip=1, accuracy=500, *, units=24):
    path = root / f"rq2-{units}-rc.config"
    path.write_text(
        'CONFIG_BOARD_TARGET="pocketpet_compact_reva/nrf52840"\n'
        "CONFIG_POCKETPET_RQ2=y\n"
        "CONFIG_BT_GAP_AUTO_UPDATE_CONN_PARAMS=y\n"
        "CONFIG_BT_GAP_PERIPHERAL_PREF_PARAMS=y\n"
        f"CONFIG_BT_PERIPHERAL_PREF_MIN_INT={units}\n"
        f"CONFIG_BT_PERIPHERAL_PREF_MAX_INT={units}\n"
        "CONFIG_BT_PERIPHERAL_PREF_LATENCY=0\n"
        "CONFIG_BT_PERIPHERAL_PREF_TIMEOUT=400\n"
        "CONFIG_BT_CTLR_TX_PWR_DBM=0\n"
        "CONFIG_CLOCK_CONTROL_MPSL=y\n"
        "CONFIG_CLOCK_CONTROL_NRF_K32SRC_RC=y\n"
        "CONFIG_CLOCK_CONTROL_NRF_K32SRC_RC_CALIBRATION=y\n"
        "CONFIG_CLOCK_CONTROL_NRF_CALIBRATION_TEMP_DIFF=2\n"
        "# CONFIG_MPSL_USE_EXTERNAL_CLOCK_CONTROL is not set\n"
        f"CONFIG_MPSL_CALIBRATION_PERIOD={period}\n"
        f"CONFIG_CLOCK_CONTROL_NRF_CALIBRATION_MAX_SKIP={skip}\n"
        f"CONFIG_CLOCK_CONTROL_NRF_ACCURACY={accuracy}\n"
    )
    return path.name


def write_wire(path, bounds, transfers, packets, *, disp_low=(), stuck_si=False):
    levels = {}

    def change(t, ch, value):
        levels.setdefault(D(str(t)), {})[ch] = value

    begin, end = map(lambda x: D(str(x)), bounds)
    levels[begin] = {}
    levels[end] = {}
    for a, b in transfers:
        change(a, 4, 1)
        change(b, 4, 0)
    for a, b in disp_low:
        change(a, 3, 0)
        change(b, 3, 1)
    for a, b, data in packets:
        a, b = D(str(a)), D(str(b))
        change(a, 0, 1)
        change(b, 0, 0)
        for i in range(len(data) * 8):
            bit_start = a + D(".006") + D(i) / 1000
            if bit_start + D(".001") >= b:
                break
            change(bit_start, 2, 0 if stuck_si else (data[i // 8] >> (i % 8)) & 1)
            change(bit_start + D(".0005"), 1, 1)
            change(bit_start + D(".001"), 1, 0)
    state = [0, 0, 0, 1, 0]
    with Path(path).open("w", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(("time_ms", "fpc_scs", "fpc_sclk", "fpc_si", "fpc_disp", "transfer"))
        for stamp, updates in sorted(levels.items()):
            old = state.copy()
            for ch, value in updates.items():
                state[ch] = value
            if begin <= stamp <= end and (state != old or stamp in (begin, end)):
                writer.writerow((stamp, *state))


def pixel_bytes(row, polarity):
    data = bytearray([1 | (polarity << 1)])
    for addr in range(row, row + 8):
        data.extend(bytes([addr]) + bytes([0x35]) * 18 + bytes([0]))
    return bytes(data) + bytes([0])


def setup_file(root, board_id, carrier_id):
    (root / "probe-record.txt").write_text("Synthetic FPC fixture connection record.\n")
    path = root / "probe-setup.json"
    path.write_text(
        json.dumps(
            {
                "board_id": board_id,
                "carrier_id": carrier_id,
                "carrier_rev": "3502-R1",
                "panel_part": "LS013B7DH05",
                "fpc_pins": {"fpc_sclk": 1, "fpc_si": 2, "fpc_scs": 3, "fpc_disp": 5},
                "sample_rate_hz": 20_000_000,
                "vdd_v": 3,
                "threshold_v": 1.5,
                "probe_record": "probe-record.txt",
            }
        )
    )
    return path.name


def sync_parent(root, raw, sync_pulses):
    """Add genuine, resolved PPK2 samples either side of this synthetic crop."""
    path = root / raw["capture"]
    with path.open() as handle:
        reader = csv.reader(handle)
        head = next(reader)
        rows = list(reader)
    dt = D(str(raw["sample_period_s"])) * 1000
    start, last = D(rows[0][0]), D(rows[-1][0])

    def padding(t):
        high = any(a <= t < b for a, b in sync_pulses)
        return [str(t), rows[0][1], "11001001" if high else "11000001"]

    pre, post = [], []
    t = start - dt
    while t >= sync_pulses[0][0] - 2 * dt:
        pre.append(padding(t))
        t -= dt
    t = last + dt
    while t <= sync_pulses[-1][1] + 2 * dt:
        post.append(padding(t))
        t += dt
    name = raw["run_id"] + "-sync.csv"
    with (root / name).open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(head)
        writer.writerows(reversed(pre))
        writer.writerows(rows)
        writer.writerows(post)
    raw["source_recording"] = name
    raw["metadata"]["rq4_charge_window_ms"] = [str(start), str(last + dt)]
    return name


def joint_scs(root, raw, transfers, pulses=None, bounds=None, *, phase_ms=0):
    transfers = [(D(str(a)), D(str(b))) for a, b in transfers]
    if pulses is None:
        anchor = transfers[0][0] - 5 + phase_ms
        pulses = [(a, a + D(".028")) for a in (anchor, anchor + 16)]
    pulses = sorted((D(str(a)), D(str(b))) for a, b in pulses)
    times = [t for pair in transfers + pulses for t in pair]
    begin, end = map(lambda x: D(str(x)), bounds or (min(times) - 1, max(times) + 1))
    phase = [(a, b) for a, b in pulses if b - a < 1]
    first = phase[0][0] if phase else begin
    last = phase[-1][0] if phase else end
    anchor = transfers[0][0] if transfers else begin
    sync = [(anchor - 40, anchor - 38), (anchor + 64, anchor + 66)]
    begin = min(begin - 48, sync[0][0] - 4)
    end = max(end + 48, sync[1][1] + 4)
    modes = {a: i % 2 for i, (a, b) in enumerate(phase)}
    for sign, edge in ((-1, first), (1, last)):
        t = edge + 16 * sign
        polarity = modes.get(edge, 0) ^ 1
        while begin < t and t + D(".028") < end:
            pulses.append((t, t + D(".028")))
            modes[t] = polarity
            polarity ^= 1
            t += 16 * sign
    packets = []
    polarity = row = 0
    for a, b in sorted(pulses):
        if a in modes:
            polarity = modes[a]
            payload = bytes([2 * polarity, 0])
        else:
            payload = pixel_bytes(row % 168 + 1, polarity)
            row += 8
        packets.append((a, b, payload))
    formal = raw["metadata"]["phase"] == "formal-frozen"
    wire_transfers = transfers + sync if formal else transfers
    path = root / "logic.csv"
    write_wire(path, (begin, end), wire_transfers, packets)
    spec = {"fpc_edge_csv": path.name, "sample_rate_hz": 20_000_000, "carrier_id": "fixture-panel"}
    if formal:
        sync_parent(root, raw, sync)
        spec["setup_file"] = setup_file(root, raw["metadata"]["board_id"], spec["carrier_id"])
    raw["observations"]["reva"]["lcd_scs"] = spec


FITTED = dict.fromkeys(("R12", "R13", "Y1", "C6", "C7"), "fitted")
ISOLATED = FITTED | {"R12": "open", "R13": "open"}


def sample(root, raw):
    path = root / (raw["run_id"] + ".json")
    path.write_text(json.dumps(raw))
    return cli.summarize(path, chunk_rows=107)


def fixture(root, rq, i, *, clock="crystal", long=False, fault=None, packet=None):
    name = f"{rq}-{i}-{clock}-{long}"
    role = "candidate" if long else "baseline"
    sync = [(D(-5), D(-4)), (D(68), D(69))]
    traffic = [(D(45), D(46))] if rq == "RQ4" else []
    if fault == "clipped-transfer":
        traffic.append((D("63.5"), D("64.5")))
    raw = {
        "run_id": name,
        "capture": name + ".csv",
        "rq": rq,
        "pair_id": str(i),
        "condition": "desk",
        "role": role,
        "variant": role,
        "workload": "desk",
        "sample_period_s": 0.0001,
        "metadata": {
            "board_id": "unit",
            "board_rev": "compact-revA",
            "firmware_sha": "abcdef0",
            "phase": "formal-frozen",
            "supply_v": 3.7,
            "ambient_temp_c": 20,
            "phone_model": "fixture",
            "os_version": "test",
            "command_sequence": "script",
            "feedback_settings": "fixed",
        },
        "observations": {"reva": {"haptic_gate": {"start_ms": 0, "end_ms": 64, "high_ms": []}}},
    }
    if rq == "RQ2":
        raw["metadata"]["lf_network"] = dict(FITTED if clock == "crystal" else ISOLATED)
    offset = 4 * i + 2 * (clock == "RC") + long
    rows = []
    for t in range(640):
        high = any(a <= D(t) / 10 < b for a, b in traffic)
        rows.append(f"{D(t) / 10},{20 + offset + 100 * high},{'11001001' if high else '11000001'}")
    (root / raw["capture"]).write_text("Timestamp(ms),Current(uA),D0-D7\n" + "\n".join(rows) + "\n")
    sync_parent(root, raw, sorted(sync + traffic))
    delta = D(offset) / 1000
    packets = []
    for k, t in enumerate(range(-40, 105, 16)):
        a = D(t) + delta
        length = D(".060") if fault in ("stretched", "empty-long") and t == 24 else D(".028")
        mode = 2 * (k % 2)
        if fault == "short" and t == 24:
            length = D(".025")
        if fault == "bad-mode" and t == 24:
            mode |= 8
        data = bytes((mode, 0))
        if fault == "missing-clock" and t == 24:
            data = data[:1]
        if fault == "empty-long" and t == 24:
            data = b""
        packets.append((a, a + length, data))
        if fault in ("retry-34", "retry-41", "opposite-retry") and t == 24:
            retry = a + (D(".041") if fault == "retry-41" else D(".034"))
            payload = bytes((mode ^ 2, 0)) if fault == "opposite-retry" else data
            packets.append((retry, retry + D(".028"), payload))
    wire = root / (name + ".fpc.csv")
    write_wire(
        wire,
        (-52, 115),
        sync + traffic,
        packets,
        stuck_si=fault == "si-low",
        disp_low=[(D("12.0001"), D("12.0002"))] if fault == "disp-low" else [],
    )
    raw["observations"]["reva"]["lcd_scs"] = {
        "fpc_edge_csv": wire.name,
        "sample_rate_hz": 20_000_000,
        "carrier_id": "panel",
        "setup_file": setup_file(root, "unit", "panel"),
    }
    if rq == "RQ2":
        p = dict(
            configuredTxDBm=0,
            requestedUnits=96 if long else 24,
            activeUs=120000 if long else 30000,
            latency=0,
            timeoutUnits=400,
            updateCount=2,
            observedLFClock=clock,
        )
        if packet:
            p.update(packet)
        log = root / (name + ".jsonl")
        events = [
            (0, "sessionStarted", {"session_id": name}),
            (1, "connected", {}),
            (2, "panelStatusRequested", {}),
            (3, "panelStatus", {"available": True}),
            (5, "parametersRequested", {}),
            (6, "parametersReceived", {"parameters": p}),
            (82, "parametersRequested", {}),
            (83, "parametersReceived", {"parameters": p}),
            (85, "sessionEnded", {}),
        ]
        log.write_text(
            "".join(
                json.dumps(dict(phone_ms=t, event=e, details=d, link_epoch=int(t > 0))) + "\n"
                for t, e, d in events
            )
        )
        raw["observations"]["rq2"] = phone_window(
            log,
            10,
            74,
            clock,
            4000 if clock == "RC" else None,
            capture=root / raw["capture"],
            phone_at_capture_start_ms=10,
        )
        if clock == "RC":
            raw["observations"]["rq2"]["lf_build_config"] = rc_config(
                root, units=96 if long else 24
            )
    else:
        raw["observations"]["rq4"] = {}
    return raw
