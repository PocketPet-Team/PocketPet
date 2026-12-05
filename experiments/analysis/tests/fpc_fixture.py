"""Synthetic mode-0 wire acquisitions. Times are milliseconds on the instrument clock."""

import csv
import json
from decimal import Decimal
from pathlib import Path

D = Decimal


def rc_config(root, period=4000, skip=1, accuracy=500):
    path = root / "rq2-rc.config"
    path.write_text(
        'CONFIG_BOARD_TARGET="pocketpet_compact_reva/nrf52840"\n'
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
