#!/usr/bin/env bash
# Run in the project's Nordic toolchain environment with west, QEMU and Python.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
: "${BMA400_API_DIR:?Set BMA400_API_DIR to the pinned Bosch SensorAPI checkout}"
: "${BENCH_BUILD_DIR:?Set BENCH_BUILD_DIR to an absolute build directory}"
mkdir -p "$BENCH_BUILD_DIR"
compile=(west build --no-sysbuild)
strict=-DCONFIG_COMPILER_WARNINGS_AS_ERRORS=y

run_qemu() {
    local image=$1 transcript=$2
    python3 - "$image" "$transcript" "${3:-lm3s6965evb}" "${4:-5}" "${5:-PROJECT EXECUTION SUCCESSFUL}" <<'PY'
import os
import re
import selectors
import signal
import subprocess
import sys
from pathlib import Path
from time import monotonic

cmd = ["qemu-system-arm", "-machine", sys.argv[3], "-nographic", "-icount",
       "shift=0,align=off,sleep=off", "-kernel", sys.argv[1]]
output = bytearray()
expected = re.compile(sys.argv[5].encode())
error = "QEMU replay timed out"
deadline = monotonic() + int(sys.argv[4])
with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                      start_new_session=True) as proc, selectors.DefaultSelector() as selector:
    selector.register(proc.stdout, selectors.EVENT_READ)
    pending = b""
    try:
        while (remaining := deadline - monotonic()) > 0 and selector.select(remaining):
            chunk = os.read(proc.stdout.fileno(), 8192)
            if not chunk:
                error = "QEMU exited before the expected result"
                break
            output.extend(chunk)
            if monotonic() >= deadline:
                break
            lines = (pending + chunk).split(b"\n")
            pending = lines.pop()
            if any(line.rstrip(b"\r") == b"PROJECT EXECUTION FAILED" for line in lines):
                error = "Zephyr reported a failed replay"
                break
            if any(expected.fullmatch(line.rstrip(b"\r")) for line in lines):
                error = None
                break
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            # Darwin can report EPERM for an exited group leader awaiting wait().
            if proc.poll() is None:
                proc.kill()
Path(sys.argv[2]).write_bytes(output)
print(output.decode(errors="replace"))
if error:
    sys.exit(error)
PY
}

out="$BENCH_BUILD_DIR/inky-replay"
"${compile[@]}" -b mps2/an385 -d "$out" "$repo/firmware/tests/inky" -- \
    "-DBMA400_API_DIR=$BMA400_API_DIR" "$strict"
run_qemu "$out/zephyr/zephyr.elf" "$out/replay.log" mps2-an385 20
grep -q "PROJECT EXECUTION SUCCESSFUL" "$out/replay.log"
grep -q "PASS: all 16 Inky clips" "$out/replay.log"
grep -q "PASS: pairing needs a press and the shown code" "$out/replay.log"

# The same replay behind the compact board's panel supply and haptic gate,
# through the application's serial LCD link. The panel model spends bus time on
# every transfer, so this run takes longer than the others.
out="$BENCH_BUILD_DIR/inky-gated"
"${compile[@]}" -b mps2/an385 -d "$out" "$repo/firmware/tests/inky" -- \
    "-DBMA400_API_DIR=$BMA400_API_DIR" -DEXTRA_DTC_OVERLAY_FILE=gated.overlay \
    -DEXTRA_CONF_FILE=gated.conf "$strict"
run_qemu "$out/zephyr/zephyr.elf" "$out/replay.log" mps2-an385 180
grep -q "PROJECT EXECUTION SUCCESSFUL" "$out/replay.log"
grep -q "PASS: a ten-second hold at power-up clears the pairing" "$out/replay.log"
grep -q "PASS: panel held dark through a boot under a battery warning" "$out/replay.log"
grep -q "PASS: haptic gate start-up retry and veto" "$out/replay.log"
grep -q "PASS: a battery warning voids the Finds accepted before it" "$out/replay.log"
grep -q "PASS: [0-9]* COM polarity changes" "$out/replay.log"
grep -q "PASS: panel supply before the first frame" "$out/replay.log"
grep -q "PASS: 15 Inky clips on the switched panel" "$out/replay.log"
grep -q "PASS: missed COM deadlines blank DISP" "$out/replay.log"

out="$BENCH_BUILD_DIR/reva-boot"
for sensor in ready offline awake; do
    offline=OFF
    awake=OFF
    if [[ $sensor == offline ]]; then offline=ON; fi
    if [[ $sensor == awake ]]; then awake=ON; fi
    "${compile[@]}" -b mps2/an385 -d "$out" "$repo/firmware/tests/inky" -- \
        "-DBMA400_API_DIR=$BMA400_API_DIR" "$strict" -DEXTRA_DTC_OVERLAY_FILE=gated.overlay \
        -DCONF_FILE=boot.conf -DEXTRA_CONF_FILE=gated.conf "-DTEST_SENSOR_OFFLINE=$offline" "-DTEST_SENSOR_AWAKE=$awake"
    run_qemu "$out/zephyr/zephyr.elf" "$out/boot-$sensor.log" mps2-an385 20
    grep -q "PASS - test_first_frame_and_warm_sensor" "$out/boot-$sensor.log"
    grep -q "PROJECT EXECUTION SUCCESSFUL" "$out/boot-$sensor.log"
done

out="$BENCH_BUILD_DIR/inky-poll"
"${compile[@]}" -b mps2/an385 -d "$out" "$repo/firmware/tests/inky" -- \
    "-DBMA400_API_DIR=$BMA400_API_DIR" -DCONFIG_POCKETPET_MOTION_POLL=y \
    -DCONFIG_POCKETPET_MOTION_POLL_MS=1000 "$strict"
run_qemu "$out/zephyr/zephyr.elf" "$out/replay.log" mps2-an385
grep -q "PASS - test_polled_motor_latch" "$out/replay.log"
grep -q "PROJECT EXECUTION SUCCESSFUL" "$out/replay.log"

for poll in n y; do
    profile=immediate
    if [[ $poll == y ]]; then profile=batched; fi
    out="$BENCH_BUILD_DIR/peripheral-qemu-$poll"
    "${compile[@]}" -b qemu_cortex_m3 -d "$out" "$repo/firmware/tests/peripherals" -- \
        -DEXTRA_DTC_OVERLAY_FILE=panel.overlay "-DCONFIG_POCKETPET_DISPLAY_RETAIN=$poll" \
        "-DEXTRA_CONF_FILE=$repo/firmware/app/rq4-$profile.conf" \
        "-DBMA400_API_DIR=$BMA400_API_DIR" "-DDTC_OVERLAY_FILE=$repo/firmware/app/bench-virtual.overlay" \
        "-DCONFIG_POCKETPET_MOTION_POLL=$poll" "$strict"
    run_qemu "$out/zephyr/zephyr.elf" "$out/replay.log" lm3s6965evb 5 \
        'PASS: active sensor, [0-9]+ samples, display updates and motor start/stop'
    grep -q 'PASS: active sensor' "$out/replay.log"
    notifications=2
    if [[ $profile == batched ]]; then notifications=1; fi
    grep -q "Routine updates: 2, notifications: $notifications" "$out/replay.log"

    "${compile[@]}" -b nrf52840dk/nrf52840 -d "$BENCH_BUILD_DIR/motion-$poll" \
        "$repo/firmware/app" -- -DEXTRA_DTC_OVERLAY_FILE=bench-virtual.overlay \
        "-DBMA400_API_DIR=$BMA400_API_DIR" -DPOCKETPET_REGISTER_FIXTURES=ON -DCONFIG_EMUL=y \
        -DCONFIG_POCKETPET_MOTOR=y -DCONFIG_POCKETPET_MOTION=y "-DCONFIG_POCKETPET_MOTION_POLL=$poll" \
        -DCONFIG_SHELL=y -DCONFIG_POCKETPET_MOTION_CAPTURE=y "$strict"
done

for retain in n y; do
    for profile in immediate batched; do
        "${compile[@]}" -b nrf52840dk/nrf52840 -d "$BENCH_BUILD_DIR/display-$retain-$profile" \
            "$repo/firmware/app" -- -DEXTRA_DTC_OVERLAY_FILE=rq4-virtual.overlay \
            -DCONFIG_POCKETPET_PANEL=y "-DCONFIG_POCKETPET_DISPLAY_RETAIN=$retain" \
            "-DEXTRA_CONF_FILE=$repo/firmware/app/rq4-$profile.conf" "$strict"
    done
done

# Generate this with the project CLI before entering the toolchain container.
: "${TRIAL_SOURCE:?Set TRIAL_SOURCE to the compiled replay-smoke schedule with --pulse-ms 5}"
rig="$repo/experiments/replay-controller/zephyr"
out="$BENCH_BUILD_DIR/rig-qemu"
"${compile[@]}" -b qemu_cortex_m3 -d "$out" "$rig" -- "-DTRIAL_SOURCE=$TRIAL_SOURCE" \
    -DDTC_OVERLAY_FILE=virtual.overlay -DRIG_EMULATE=ON "$strict"
run_qemu "$out/zephyr/zephyr.elf" "$out/replay.log" lm3s6965evb 5 'Schedule complete; reset to rearm'
python3 - "$out/replay.log" <<'PY'
import re
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text()
edges = re.findall(r"Output (\d+) ms: ([01])", text)
if edges != [("15", "1"), ("20", "0"), ("70", "1"), ("75", "0")] or "Schedule complete" not in text:
    sys.exit("Virtual rig output differs from the smoke schedule")
PY

"${compile[@]}" -b stm32_min_dev -d "$BENCH_BUILD_DIR/rig-stm32" "$rig" -- \
    "-DTRIAL_SOURCE=$TRIAL_SOURCE" -DDTC_OVERLAY_FILE=virtual.overlay "$strict"
