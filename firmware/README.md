# Firmware

> **Status:** The portable pet state machine, the advertising policy, the sync policy, and their host replays are available. A first Zephyr application for the nRF52840 DK builds but has not run on hardware yet. It also builds for a [compact revA board definition](#compact-reva-board), which has not run on a board either.

## Run on macOS

From the repository root, use a C11 compiler such as Apple Clang from the Xcode Command Line Tools and CMake 3.20 or newer.

```sh
cmake -S firmware/host -B build/pet-host
cmake --build build/pet-host
ctest --test-dir build/pet-host --output-on-failure
./build/pet-host/pet_replay
./build/pet-host/adv_replay
./build/pet-host/sync_replay
./build/pet-host/tag_replay
```

CI runs the same build and tests on Linux and macOS with strict warnings, AddressSanitizer, and UndefinedBehaviorSanitizer.

The replay connects at time zero and advances the simulated clock by 30 minutes. A button press then brings mood to 98 and returns a display refresh. A routine sync becomes pending, a connected Find returns a haptic action, and the final event flushes the pending state update.

The combined `tag_replay` runs the [same event dispatcher](core/tag.c) as the Zephyr work item. It delivers the switch timer and reconnect at the same virtual timestamp in both orders, restores the subscription, checks one transfer for two pending updates and issues Find during a new hold. The board adapter applies feedback before the transfer.

### Portable state machine

- [`core/pet_state.h`](core/pet_state.h) defines the events, actions, and timestamp contract. [`core/pet_state.c`](core/pet_state.c) implements the state machine in C11 using only the standard library.
- Mood starts at 100, drops by one for each elapsed five-minute period, and gains four after a button press. These are prototype rules. Mood stays in the range 0–100. Each event accounts for elapsed time in one calculation and preserves any partial period.
- Repeated routine sync requests coalesce into one pending update. A connected caller can flush that update after handling button and Find events. Pending updates survive link loss. A Find event produces a haptic action only on an established link.
- The caller supplies monotonic millisecond timestamps and dispatches returned actions. The replay validates action selection and order with a simulated clock. Physical display, radio, and haptic timing require device tests.

- [`core/press_filter.h`](core/press_filter.h) turns the bench button's edges into presses. It reports a press on its first edge and ignores bounce after the press and after its release. The companion classifies taps and holds itself.

### Advertising policy

- [`core/adv_policy.h`](core/adv_policy.h) decides the advertising rate while the tag has no link (RQ3). [`core/adv_policy.c`](core/adv_policy.c) implements it in C11 using only the standard library.
- A policy advertises at a fast interval after link loss and moves to a slow interval once a configured time has passed. Setting the slow interval equal to the fast one gives the fixed-rate baseline, so the two policies of a matched pair start at the same rate.
- Intervals are in Bluetooth units of 0.625 ms and must lie between 20 ms and 10.24 s. The intervals and the switch time are parameters. Their pilot values are not chosen yet.
- The caller reports link loss, the switch timer, and connection with monotonic millisecond timestamps. Each step returns whether to restart advertising at a new interval and whether to arm or cancel the switch timer. A timer that fires early or after reconnection does nothing.
- `adv_replay` prints, for each separation, how many advertising events the fixed and fast-then-slow policies schedule and the longest wait for the next event when the phone returns. Run it without arguments for an example, or pass your own values:

  ```sh
  ./build/pet-host/adv_replay FAST_MS SLOW_MS FAST_DURATION_S SEPARATION_S...
  ```

  The counts ignore the random 0 to 10 ms delay a controller adds to each event, so they are upper bounds. They count radio events only. Charge per event and reconnection time must be measured on the device.

### Sync policy

- [`core/sync_policy.h`](core/sync_policy.h) decides when routine state updates go out over the link (RQ4). [`core/sync_policy.c`](core/sync_policy.c) implements it in C11 using only the standard library.
- An update may be held for up to a configured time so that later updates share its transfer. A hold of zero sends every update at once, which is the unbatched baseline, so both configurations of a matched pair run the same code.
- The policy schedules its first submission by the hold deadline while a peer can receive. The wait is measured from the oldest pending update, and updates that arrive without a peer go out once one can receive them. If the stack is temporarily busy at submission, the tag retains the batch and retries after 25 ms, backing off to at most 1 s per retry. A Find exchange can send the pending batch sooner. Record actual receipt times when scoring freshness.
- A Find exchange uses the radio anyway, so the caller can report it and any held update goes out with it. Button and Find handling never wait on the policy.
- `sync_replay` counts the transfers a day of periodic updates needs with and without a hold. Run it without arguments for an example, or pass your own values:

  ```sh
  ./build/pet-host/sync_replay UPDATE_PERIOD_S MAX_HOLD_S DURATION_S [FIND_PERIOD_S]
  ```

  With updates every 300 s for a day, a 900 s hold needs 72 transfers where sending at once needs 288. Adding a Find every 2000 s raises that to 86, of which 43 share a Find exchange and 43 go out alone. These are counts of transfers. What a transfer costs, and whether sharing one with a Find exchange saves charge, must be measured on the device.

### Marker layout

- [`core/marker.h`](core/marker.h) defines the logic lines that label a PPK2 capture: a two-line operating state code and one line each for the `button`, `haptic`, and `transfer` events. [`docs/ppk2-markers.md`](../docs/ppk2-markers.md) describes what each line means.
- `marker_map` prints the layout as the `markers` object of a run manifest. The committed copy is [`app/ppk2-markers.json`](app/ppk2-markers.json), and the `marker_map_is_current` test fails when it no longer matches the header.

## Target Platforms

- **Bench bring-up & debugger-isolated fallback:** Nordic `nRF52840 DK`
- **Planned compact tag:** `Raytac MDBT50Q-1MV2` (nRF52840 BLE module), board target `pocketpet_compact_reva/nrf52840`

## Planned Subsystems

| Module | Responsibility | Related RQ |
| --- | --- | --- |
| **Power & Clock Manager** | Use System ON idle for continuous offline RTC time and retained LCD frames. Treat System OFF, hard cutoff and unqualified resets as an epoch boundary. Record the active LFCLK and crystal-link population. | RQ2 |
| **Motion Driver (`BMA400`)** | Compare periodic polling with interrupt wake. On compact-revA, BMA400 INT1 (U4.5) reaches P0.12 and TP8. INT2 (U4.6) is unconnected. Configure the DK fallback for its actual sensor-adapter wiring. | RQ1 |
| **BLE Stack & Reconnection** | GATT services, phone-accepted connection-interval telemetry, fixed vs. fast-then-slow advertising schedules | RQ2, RQ3, RQ4 |
| **Display Scheduler (`SHARP Memory LCD`)** | Start the 3502-R1 rail with SHOW and SPI low, clear the panel, then release DISP. Maintain serial M1 during retained frames. On controlled shutdown, clear while powered and allow the panel's T6 after blanking. | RQ4 |
| **Haptics (`DRV2605L`)** | Default P0.16 (`HAPTIC_EN`) and P0.07 (`HAPTIC_ARM`) low. For a fresh accepted Find, qualify the buffered warning, assert EN, wait for clear release, then pulse ARM once before configuring U5 and issuing GO. Lower EN after playback. On warning, cancel the transaction, invalidate queued ARM and GO callbacks, lower both GPIOs and log interrupted feedback. Check that a delayed callback from the canceled Find cannot start the motor after the warning clears. | RQ3, RQ4 |
| **Event Markers & Replay Hooks** | Deterministic workload execution and logic-pin toggles synchronized to Nordic PPK2 captures. State and event markers exist in the Zephyr application; replay hooks are planned. | All |

## Zephyr application

[`app/`](app/) runs both portable cores on the nRF52840 DK with nRF Connect SDK v3.4.2.

- The DK's Button 1 is the pet button. LED1 toggles on each display refresh and LED2 lights for 500 ms on a Find request. They stand in for the SHARP display and the DRV2605L until those drivers exist.
- The tag advertises as `PocketPet` and follows the advertising policy: fast after boot or link loss, slow after the configured time. Advertising restarts after the stack releases the old connection.
- A routine state update becomes due every 300 s. The sync policy decides when it is sent as a notification: at once by default, or after a hold of up to `CONFIG_POCKETPET_SYNC_MAX_HOLD_MS`, in which case a Find request sends it early. An update that becomes due while nobody is subscribed waits for the next subscription.
- The log reports the running LF clock source after Bluetooth starts, and the connection interval, latency, and supervision timeout on connection and on every parameter update.
- The GATT service is described in [`docs/ble-protocol.md`](../docs/ble-protocol.md). The default bench image requires no pairing, so any nearby central can read the mood and trigger Find.
- Five GPIO lines mark the operating state and the button, haptic, and transfer events for a PPK2. On the DK they are P1.03 to P1.07, a provisional bench assignment. [`docs/ppk2-markers.md`](../docs/ppk2-markers.md) has the layout and wiring. Set `CONFIG_POCKETPET_PPK2_MARKERS=n` to build without them.

All inputs (button interrupt, Bluetooth callbacks, timers) go through one queue and are applied to the state machines from a single work item, so the cores see events in order and never run concurrently.

The advertising intervals, the switch time, the routine sync period, the sync hold, and the Find indication length are Kconfig options in [`app/Kconfig`](app/Kconfig). Their defaults make the application run; they are not pilot values.

### Build

Install the SDK and toolchain with [nRF Util](https://www.nordicsemi.com/Products/Development-tools/nRF-Util):

```sh
nrfutil install sdk-manager
nrfutil sdk-manager install v3.4.2
```

Then open the toolchain environment and build from the SDK directory (`C:\ncs\v3.4.2` on Windows, `~/ncs/v3.4.2` on Linux, `/opt/nordic/ncs/v3.4.2` on macOS):

```sh
nrfutil sdk-manager toolchain launch --ncs-version v3.4.2 --shell
west build -b nrf52840dk/nrf52840 -d <build-dir> <repo>/firmware/app
```

Zephyr does not support spaces in source or build paths. If the clone path contains one, build through a link without spaces (a directory junction on Windows, a symlink elsewhere). On Windows, also keep the build directory path short. The companion image stops with `No such file or directory` on a dependency file once its object paths pass 260 characters.

For the RQ2 comparison, build a second image that runs the LF clock from the calibrated RC oscillator:

```sh
west build -b nrf52840dk/nrf52840 -d <rc-build-dir> <repo>/firmware/app -- -DEXTRA_CONF_FILE=clock-rc.conf
```

With NCS v3.4.2 this image sets `CONFIG_CLOCK_CONTROL_NRF_K32SRC_RC=y` and calibrates every 4000 ms (`CONFIG_MPSL_CALIBRATION_PERIOD`). The default image uses the 32.768 kHz crystal. Check `zephyr/.config` in the build directory to confirm which one a build used.

For RQ2, select an interval profile in addition to the clock. The short and long profiles request 30 ms and 120 ms respectively, with zero peripheral latency, a 4 s supervision timeout and fixed controller TX power of 0 dBm. These values are bench starting points. The pilot must establish which intervals the phone will accept.

```sh
west build -b nrf52840dk/nrf52840 -d build/xtal-short <repo>/firmware/app -- "-DEXTRA_CONF_FILE=measurement.conf;rq2-short.conf"
west build -b nrf52840dk/nrf52840 -d build/xtal-long <repo>/firmware/app -- "-DEXTRA_CONF_FILE=measurement.conf;rq2-long.conf"
west build -b nrf52840dk/nrf52840 -d build/rc-short <repo>/firmware/app -- "-DEXTRA_CONF_FILE=measurement.conf;rq2-short.conf;clock-rc.conf"
west build -b nrf52840dk/nrf52840 -d build/rc-long <repo>/firmware/app -- "-DEXTRA_CONF_FILE=measurement.conf;rq2-long.conf;clock-rc.conf"
```

Zephyr's GAP worker requests the configured interval on each connection. The phone chooses the active interval. At bring-up, check the running LF clock in the boot log and the active interval in the connection and parameter-update logs. For a charge capture, use [measurement.conf](app/measurement.conf) as shown above and read the [RQ2 characteristic](../docs/ble-protocol.md#rq2-connection-parameters) just before and after the integration window. Record the active values in the run metadata. Repeat or label the run separately if the phone uses another interval, changes latency or renegotiates during the window. Compare short and long runs within each clock on the same board, then compare the two charge savings.

CI checks that all four RQ2 images and both RQ3 measurement images disable `CONFIG_SERIAL`, `CONFIG_CONSOLE` and `CONFIG_LOG`. This removes the DK's UART RX driver from those images. The version 2 characteristic includes the LFCLK source read from the hardware with each parameter snapshot. The CI workflow also builds the default image, the RC clock image and an image without PPK2 markers. It treats compiler warnings as errors and checks the generated configurations using the SDK pinned in [`west.yml`](west.yml).

```sh
west init -l --mf firmware/west.yml <clone>
west update --narrow -o=--depth=1
west build -b nrf52840dk/nrf52840 -d build/default <clone>/firmware/app
```

These commands run from the directory that contains the clone, which becomes the west workspace. They have only been run in the CI container. Keep the SDK version in `west.yml`, in the container tag in [`firmware-zephyr.yml`](../.github/workflows/firmware-zephyr.yml), and in the install command above the same.

### RQ3 advertising profiles

Build the two nRF52840 DK images from the same source. The baseline adds
[`rq3-fixed.conf`](app/rq3-fixed.conf). Both images use the same initial interval.
The baseline keeps it for the entire separation. The defaults are 100 ms initially,
then 1 s after 30 s of advertising in the candidate. These are bring-up settings.

The fast window begins when the controller accepts the initial interval. If a
stop or start fails, the tag retries after 100 ms, doubling the delay up to 5 s.
A connection cancels the retry. During recovery the PPK2 state lines report the
last active interval, or idle once advertising has stopped.

From a configured west workspace with the clone at `pocketpet`:

```sh
west build -b nrf52840dk/nrf52840 -d build/rq3-fixed pocketpet/firmware/app -- \
  "-DEXTRA_CONF_FILE=measurement.conf;rq3-fixed.conf" -DCONFIG_BT_CTLR_TX_PWR_0=y
west build -b nrf52840dk/nrf52840 -d build/rq3-switching pocketpet/firmware/app -- \
  -DEXTRA_CONF_FILE=measurement.conf -DCONFIG_BT_CTLR_TX_PWR_0=y
```

For a UART bring-up check, omit `measurement.conf` from both images and use separate build directories. Apply any pilot changes
to the initial interval to both builds. Before measuring, check each generated
`app/zephyr/.config` for matching initial interval, LF clock, TX power and marker
settings. Follow the [first separation trial](../docs/bench-analysis.md#first-rq3-pilot)
to capture and score the two profiles.

### Compact revA board

[`boards/pocketpet/pocketpet_compact_reva`](boards/pocketpet/pocketpet_compact_reva/) describes the compact tag. Its pins follow the [revA pin table](https://github.com/PocketPet-Team/PocketPet/blob/2e41656824b67b541cb68aa044fc1090c0dababb/hardware/pcb/compact-revA/README.md#clock-and-gpio-assignments). The images below build with NCS v3.4.2, and CI builds them. None has run on a board. The display and haptic sequences below also run on emulated pins and an emulated SPI bus in the Inky replay ([`tests/inky/gated.overlay`](tests/inky/gated.overlay)).

Pass the board root with every build. From a west workspace with the clone at `pocketpet`:

```sh
west build -b pocketpet_compact_reva/nrf52840 -d build/reva pocketpet/firmware/app -- \
  -DBOARD_ROOT="$PWD/pocketpet/firmware"
west build --no-sysbuild -b pocketpet_compact_reva/nrf52840 -d build/reva-companion pocketpet/firmware/app -- \
  -DBOARD_ROOT="$PWD/pocketpet/firmware" -DEXTRA_CONF_FILE=companion.conf \
  -DCONFIG_POCKETPET_MOTION=y -DBMA400_API_DIR="$(west list bma400-api -f '{abspath}')"
```

Flash the tag only with images built for this board. A DK image drives the DK's LED pins and, in the companion profile, its QSPI flash pins. On the tag those pins are the LCD bus, the replay input and the marker lines.

The board selects the SHARP panel and the motor, so the default image uses both where the DK image uses LEDs. Motion stays optional, as on the DK. `measurement.conf`, `clock-rc.conf` and the RQ2, RQ3 and RQ4 profiles apply unchanged. Every profile on the tag also powers the panel and runs its serial VCOM, which the DK measurement images do not, so compare captures only within one board.

| Function | Behavior on the tag |
| --- | --- |
| Display | The [serial link](app/src/memory_lcd.c) sends eight rows per transfer at 1 MHz, with 6 µs on each side of the clock train in the pinned NCS GPIO-CS driver and at least 6 µs between transfers. On SPI failure the link explicitly lowers SCS before another command or power removal. After reset and each supply disable, the firmware holds LCD_PWR_EN low for at least 50 ms before re-enabling U6. A separate 50 ms startup delay lets the rail settle. The link clears and writes the blanked panel, then checks the warning before raising SHOW. R17 and R14 with C14 give a nominal enable time constant of about 2.15 ms. The 50 ms off time is a provisional board setting. Scope U6.3 and FPC 6/7 on the fitted carrier through a short warning and warm reset to qualify both intervals. If the first frame fails, the default tag starts BLE and retries the frame. Static images refresh hourly by default. The switched SHARP link accepts configured refresh periods from 1 to 7140 s. A 7140 s timer on a clock running 500 ppm slow expires after 7143.6 s. The dedicated panel queue can still rewrite a full frame while motor I²C occupies the system workqueue. |
| Haptics | With a healthy warning input, each fresh Find releases HAPTIC_EN, waits 10 µs, checks the warning, pulses HAPTIC_ARM for 10 µs and waits 250 µs. With EN high the driver verifies the device ID, clears GO, resets U5, configures the ERM and verifies its registers before issuing GO. D3 rises only after a successful start. While a Find is active, the workqueue checks GO every 10 ms. A confirmed ROM completion closes the latch early. The indication deadline still limits a running effect. A second Find uses the same stop sequence before re-arming. The pilot uses ROM library B with rated drive and overdrive limited to 3.0 V. Qualify the library against measured rise and brake times. |
| Battery warning | An edge invalidates queued Finds and stops a pixel write at a chunk boundary. Once the admitted transfer finishes, the link clears pixel memory. The panel blanks DISP for at least 30 µs before dropping LCD_PWR_EN and observes the full off time even if the warning has already cleared. The hardware latch removes motor drive on warning assertion. If GO might still be set when EN falls, the firmware keeps ARM inhibited even after voltage recovers. EN must be high for register access. A warm MCU reset with an uncertain stop also keeps the gate closed. Use the local recovery procedure below after fully discharging the shared U5/MCU rail. Scope U5 VDD, REG, EN and motor onset through a cut and restart on the fitted board. |
| Motion and replay | The BMA400 interrupt is P0.12. For an isolated replay, build with motion enabled (`-DCONFIG_POCKETPET_MOTION=y` and `BMA400_API_DIR`, as in the companion command above) and add `-DEXTRA_DTC_OVERLAY_FILE=reva-replay.overlay`. The tag then wakes on J3.3 (P0.17, active low). Without motion enabled the overlay has no effect and the replay input is never read. The sensor keeps sensing and its interrupt pin keeps its polarity. |
| Markers | Lines 0 to 4 are P0.19 to P0.23 on J4.3 to J4.7. P0.06 (TP9) is high during each pixel write, including the first frame after boot. [Wiring](../docs/ppk2-markers.md#wiring-on-the-compact-reva-board) |
| Logs | The board has no UART. Logs go to SEGGER RTT over the SWD header. The shell commands for motion capture have not been built for an RTT shell on this board. |
| LF clock | The default image runs from the crystal through R12 and R13. `clock-rc.conf` selects the RC oscillator. For LFRC, open both links, remove Y1 and both load capacitors, or qualify the fitted network at the selected calibration interval. Record the [as-built clock network](../docs/bench-analysis.md#rq2-clock-and-connection-interval) for every formal run. |

The nominal M1 interval is 16 ms. After a successful command the link allows at least 15.3 ms from completion before requesting the opposite polarity. The [RTC2 compare routed by PPI to DISP](app/src/panel_guard.c) blanks the panel approximately 17.3 ms from the **first attempt** to send that level. A bus error can occur after the glass received M1, so retrying the same absolute level leaves the cutoff anchored to the first attempt. The compare also disables the EGU4 route that raises DISP and works during a flash stall. A timeout, missed deadline or repeated error blanks DISP before the recovery clear. Either failed command could already have changed M1 on the glass. A fresh frame is retried after 30 s. The companion requests 2 ms partial flash erases, and SPIM has 2 ms completion tolerance. Verify DISP at TP11 and M1 on the bus during NVS sector rollover and bus faults.

The 3.0 V ERM setting programs RATED_VOLTAGE to 142. The open-loop full scale uses OD_CLAMP, set to 138 (2.979 V nominal) to stay below the cap. Measure the fitted motor under load. Phones can read the [haptic interlock](../docs/ble-protocol.md#haptic-status) independently of battery voltage.

On a COM fault the link disables SHOW before the recovery CLEAR. A failed pixel packet blanks DISP at the SPI error, and a complete replacement frame restores it. A dedicated workqueue handles BAT_WARN_N even while the system workqueue waits for the haptic I²C bus. A brief warning still requires a controlled stop and the 50 ms enable-low hold. Probe LCD_PWR_EN, DISP and SCS together when verifying this sequence on the assembly. The bench recorder reads [Panel Status](../docs/ble-protocol.md#panel-preflight) before collection. Formal RQ2 and RQ4 runs also [capture SCLK, SI, SCS and DISP at the panel FPC](../docs/bench-analysis.md#compact-reva-logic-probes) with the shared transfer marker.

The motion-disabled image resets the BMA400 and checks the requested mode in ACC_CONFIG0, the interrupt enables and the running mode in STATUS bits 2:1 on every boot, including a warm flash from a 100 Hz acquisition image. It tries up to three times. If all attempts fail, the tag still advertises and serves diagnostics. Its [Sensor Sleep characteristic](../docs/ble-protocol.md#sensor-sleep-preflight) marks this boot invalid for power measurements, including with logging off. Restore the sensor connection and reboot before collecting a new run.

The motion-enabled image initializes sensing for its own profile. Both profiles use latched PORT/SENSE on P0.11, P0.12, P0.17 and P0.28. For a matched idle-current pilot add `-DEXTRA_DTC_OVERLAY_FILE=reva-in-events.overlay` to the same revA measurement build for the dedicated-IN control. Keep the board, workload and probe wiring fixed. Exercise short warning pulses during queued and active Finds and observe TP10, U11 Q and the next ARM pulse before accepting either profile on hardware.

MOUNT_SENSE_N (P0.02) has no firmware support. On the dock-contact pilot only, sample P0.02 with a pull-up, debounce, then disconnect the input and pull-up between reads. The unpopulated input supplies no attachment evidence.

#### Haptic commissioning and recovery

Each gated Find writes and reads back pending records in two NVS logs before issuing GO. U5 can acknowledge I²C while disabled. The firmware records a clean stop after it verifies GO is zero, reads the U5 device ID with the latch enabled and checks the warning generation. Cold and warm boots require a clean stop in both logs. If NVS skips a damaged allocation entry and returns an older stop in one log, the pending record in the other keeps the latch closed. A missing copy, disagreement or read failure also leaves Find inhibited. The tag continues to offer BLE diagnostics. Include the writes and readbacks in both logs, GO polling and sector rollover in Find charge measurements.

Settings, including bonds and pet state, retain their 32 KiB region at `0xf8000`. The second log occupies two 4 KiB erase pages at `0xf6000`. Both firmware slots keep their previous start addresses and each has 464 KiB usable. A tag upgraded from a single-record image needs local commissioning once.

An older secondary image may have left data in both witness pages. If NVS reports that both pages are closed, the tag records pending in settings and waits for the complete recovery gesture. It then erases just those two pages, initializes the new log and verifies pending in both locations. A fresh Find and confirmed stop complete migration. Other flash errors keep the gate closed.

Use the following procedure for first commissioning, migration from an older image or an uncertain stop.

1. Disconnect the battery and external power, including a debugger or PPK2 source. Disconnect the replay fixture from J3. At bring-up, verify full discharge at U5 VDD and REG and qualify the next supply ramp against TI's requirements. Use the measured discharge time for the fitted assembly.
2. Hold the tag button while restoring power. After two seconds with the battery warning clear, release it briefly, hold it again for at least three seconds, then release. Complete the sequence within ten seconds of startup. The tag keeps both haptic commands low throughout.
3. Reconnect the phone and read Haptic Status. A successful gesture permits a fresh Find during this boot. Keep power connected until that Find finishes. A warning before its verified stop revokes local authorization, and a reboot before the stop requires the gesture again. A failed gesture or flash error leaves vibration inhibited. BLE diagnostics remain available.

The gesture confirms a discharged rail for the current boot. Both flash logs stay pending until the tag observes GO clear with U5 enabled. The MCU has no independent U5 power-on witness, and a voltage sag can clear RESETREAS while U5 retains registers. If a warning cuts the latch between ROM completion and the next successful GO read, the tag keeps the pending records. Workqueue and I²C delays can extend the nominal 10 ms poll interval. Qualify the U5 VDD/REG ramp, motor onset and early stop on the fitted board.

### Flash

`west flash -d <build-dir>` is the standard command for the DK, but it has not been run against a board yet. It needs SEGGER J-Link installed. For battery-input measurements, add `measurement.conf` to each arm of the comparison and check the generated configuration. Use a separate shell-enabled build for recording motion traces.

See [../README.md](../README.md) and [../docs/architecture.md](../docs/architecture.md) for system targets and measurement constraints.

## Optional bench peripherals

### Daily companion firmware

Build the companion profile from the west workspace root. Update west after switching to this branch so the pinned cryptography modules are available for Bluetooth pairing.

```sh
west update --narrow -o=--depth=1
west build -b nrf52840dk/nrf52840 -d build/companion pocketpet/firmware/app -- \
  -DEXTRA_CONF_FILE=companion.conf
```

This image uses the DK button and feedback LEDs. For a DK with a BMA400 breakout at 0x14, wire SDA/SCL to the Arduino I2C header and INT1 to D7 (P1.08), with compatible power and common ground. Build the motion variant with the pinned Bosch source:

```sh
west build --no-sysbuild -b nrf52840dk/nrf52840 -d build/companion-irq pocketpet/firmware/app -- \
  -DEXTRA_CONF_FILE=companion.conf -DEXTRA_DTC_OVERLAY_FILE=companion-motion.overlay \
  -DBMA400_API_DIR="$(west list bma400-api -f '{abspath}')" -DCONFIG_POCKETPET_MOTION=y
```

For a paired sensor-polling image, use a distinct build directory and add `-DCONFIG_POCKETPET_MOTION_POLL=y -DCONFIG_POCKETPET_MOTION_POLL_MS=250`. Set the portion, digestion, hungry threshold, nap, hold, reaction duration, cooldown and tilt parameters with the `POCKETPET_` options in [Kconfig](app/Kconfig). Save each image's actual `zephyr/.config` (under `app/` in sysbuild).

The motion-enabled companion also exposes [Bag watch](../docs/companion.md#watch-a-resting-bag). The connected iPhone selects the quiet period for each watch. The firmware confirms movement using the configured `POCKETPET_BAG_MIN_GAP_MS` and `POCKETPET_BAG_WINDOW_MS`.

The optional `companion-warning.overlay` expects a driven active-low voltage-warning signal on P0.28. Add it only for a wired input. Without it the phone reports no voltage-warning capability. The compact revA tag has its own [board definition](#compact-reva-board) with the display power and haptic enable sequences. The DK motion wiring and the virtual display overlay target the DK and the emulator respectively. [Gestures, state transitions and paired experiments](../docs/companion.md)

The companion profile also protects a tag that nobody is watching:

| Fault | Response |
| --- | --- |
| Fatal error | `CONFIG_RESET_ON_FATAL_ERROR` restarts the tag. |
| Hung system workqueue | The nRF watchdog restarts the tag after 60 s without a feed. The workqueue that runs the pet, the motor and the display feeds it every 20 s. |
| Failed startup step | The tag sleeps for a minute and restarts. The bench images stay down, so the operator sees the failure. |

A restart leaves RESETREAS set, so the haptic recovery and [pairing](../docs/companion.md#clear-the-pairing) gestures need a real power-up afterwards. A started nRF watchdog cannot be stopped and is expected to survive a soft reset. Power-cycle the tag after flashing a bench image over a companion image.

Pairing rules are in the [BLE protocol](../docs/ble-protocol.md#security). `CONFIG_POCKETPET_PAIRING_WINDOW_S` and `CONFIG_POCKETPET_UNSECURED_LINK_S` set their time limits.

### Inky on the Memory LCD

The companion selects Inky automatically with an enabled `pocketpet-panel` alias measuring 144 columns by 168 rows. The DK breakout overlay selects the SHARP LS0XX SPI driver. It uses header D10 for active-high CS, D11 for MOSI and D13 for SCLK on a stock Adafruit 3502 in serial VCOM mode. The driver's requested VCOM interval is 16 ms. The panel code rewrites a held SHARP image after one hour without a pixel write (`CONFIG_POCKETPET_PANEL_REFRESH_S`), in the bench profiles as well as in Inky. On this DK overlay a frame is one bus transaction of about 27 ms at 1 MHz, and the driver's VCOM thread waits for it. Actual inversion cadence, panel orientation and optical latency need measurement. The compact board has its own pin map and power sequence, described under [Compact revA board](#compact-reva-board).

```sh
west build --no-sysbuild -b nrf52840dk/nrf52840 -d build/inky-dk pocketpet/firmware/app -- \
  -DEXTRA_CONF_FILE=companion.conf \
  "-DEXTRA_DTC_OVERLAY_FILE=companion-motion.overlay;companion-display-dk.overlay" \
  -DCONFIG_POCKETPET_MOTION=y -DBMA400_API_DIR="$(west list bma400-api -f '{abspath}')"
```

Append `companion-warning.overlay` to that overlay list only with the warning input wired. The LED-only DK build and the smaller monochrome fixtures keep their existing display paths. The RQ4 bench firmware keeps its original pictures and timing.

After a failed Inky frame write, the player retries at 50, 100 and 200 ms. If the bus stays unavailable, it retries the current pose every 30 s. A successful write restores normal frame timing, including SHARP's maintenance refresh for a held image.

The QEMU replay drives the tag entry point through emulated button edges, BMA400 registers, motor registers, a warning GPIO, injected BLE callbacks and GATT writes. A recording display compares all 16 clips to the renderer, including intermediate beats and held images. Test-only digestion and nap intervals shorten the run. From the west workspace:

```sh
west build --no-sysbuild -b mps2/an385 -d build/inky-replay pocketpet/firmware/tests/inky -- \
  -DBMA400_API_DIR="$(west list bma400-api -f '{abspath}')"
qemu-system-arm -machine mps2-an385 -nographic -icount shift=0,align=off,sleep=off \
  -kernel build/inky-replay/zephyr/zephyr.elf
```

Look for `PASS: all 16 Inky clips` and `PROJECT EXECUTION SUCCESSFUL`. Exit an idle QEMU console with Ctrl-A, X. Add `-DEXTRA_DTC_OVERLAY_FILE=gated.overlay -DEXTRA_CONF_FILE=gated.conf` to run the same replay behind the compact board's panel supply and haptic gate on emulated pins, with the application's serial LCD link on an emulated SPI bus. A model of the panel decodes every transfer and takes as long as the bus would. That run boots under a battery warning and checks that the panel stays unpowered and untouched until the warning clears. It checks the start and stop order of the supply pins, a haptic start-up that fails and is retried, a board veto during an effect, and a Find that was accepted before a warning and must not play after it. At the end it requires every COM polarity change to have come 1/66 s to 1/57 s after the one before, including those inside a frame. Look for `PASS: panel held dark through a boot under a battery warning`, `PASS: haptic gate start-up retry and veto`, `PASS: a battery warning voids the Finds accepted before it` and the `COM polarity changes` line. The low-power clip is only composed in this run, because the panel is dark while the warning lasts, so the last line reads `PASS: 15 Inky clips on the switched panel`. The synthetic replay covers software trigger ordering, framebuffer contents and stopping the animation timer. Physical BLE, visible LCD response and battery-input charge require the tag. [Clip artwork and pixel format](assets/black-cat/README.md)

### Bench adapters

Enable the adapters separately from the default LED firmware. The tag uses the same event dispatcher, button reaction and Find priority in each build. Both virtual overlays are software fixtures. Physical builds need the actual board's reviewed devicetree and motor settings.

| Option | Behavior and hardware contract |
| --- | --- |
| `POCKETPET_PANEL` | `pocketpet-panel` selects a full-width, byte-aligned monochrome display. Boot draws the first frame. Buttons change the expression immediately. Routine ticks update the mood bar. For a SHARP LS0XX panel, configure continuous VCOM via its driver (EXTCOMIN or serial inversion) independently of frame traffic. |
| `POCKETPET_DISPLAY_RETAIN` | Retention skips an unchanged frame after a successful write. The redraw baseline sends the identical pixels on every routine tick. Use both configurations with and without `POCKETPET_SYNC_MAX_HOLD_MS` to separate display and transfer effects. On a SHARP Memory LCD both configurations also rewrite a held image once `POCKETPET_PANEL_REFRESH_S` (3600 s by default) passes without a pixel write, so a retained image costs one frame write an hour. Keep the value identical within a pair. |
| `POCKETPET_MOTOR` | `pocketpet-motor` selects a `ti,drv2605` I²C device configured for ERM. Set rated and maximum drive voltage for the actual motor. Select the same ROM effect and library for both runs. The haptic marker stays active until the stop succeeds. Failed stops retry after 25 ms, doubling up to 1 s, with companion motion masked throughout. Establish actual motor onset using the physical reference. |
| `POCKETPET_MOTION` | The Bosch SensorAPI initializes a BMA400 on the `pocketpet-motion` I²C node and keeps it in normal sensing mode. Both roles use 100 Hz, ±2 g and the same GEN1 any-axis detector. Threshold and duration are Kconfig inputs. Their defaults are bring-up values. |
| `POCKETPET_MOTION_POLL` | The baseline reads latched status and acceleration at the configured period. The interrupt candidate attaches the `pocketpet-wake` GPIO and reads the sensor after an active edge. For physical acquisition use INT1. For an isolated bench replay route the rig to the MCU wake input while the sensor remains active. Avoid electrically joining driven outputs. |
| `POCKETPET_MOTION_CAPTURE` | Enable `CONFIG_SHELL` for a battery-powered recording build. Use `wake_begin` to set the recording origin, then `wake_end` to stop and dump `time_ms` rows. Save the reported duration, origin and sensor settings with the recording. An overflow or sample error invalidates the recording. Duration includes the final millisecond bin. The candidate timestamps IRQ arrival. The baseline timestamps the sensor status read at a poll. A background poll queued before capture starts can contribute an in-window status read. Stopping waits for outstanding reads and retains detections even when their callbacks finish later. Keep the label clock aligned. Disable shell capture for quiet charge measurements. |

The [virtual bench checks](../docs/hardware-free-acceptance.md) cross-compile the motion, haptic and panel paths. The RQ4 acceptance profiles use one-second updates and hold them for either zero or 1500 ms. These values exercise batching in software. Freeze the freshness limit separately during the pilot. Stopping a motion capture waits for its outstanding sensor reads before reporting errors. The Bosch source is pinned in [west.yml](west.yml). Pass `-DBMA400_API_DIR=<absolute-bosch-checkout>` when building the motion adapter with `west build --no-sysbuild`.
