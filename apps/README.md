# PocketPet companion and trial recorder

For an in-range motion alert, open **My pet → Bag watch** on a connected motion-capable keychain. The tag waits for the bag to settle and sends one movement alert per session. [Setup, Apple Watch mirroring and pilot checks](../docs/companion.md#watch-a-resting-bag)

The iPhone app opens on **My pet** for feeding, nearby Find and separation alerts. Open **Keychain settings** to manage alerts and the last iPhone location. In **Research**, choose **Companion measurements** to tune polling, set the separation delay or export a recorded trace. **Live bench session** and **Simulated BLE trial** open the respective experiment tools. Starting a live bench session pauses everyday monitoring until the session ends. Live radio and locked-phone behavior await verification on a tag and phone. [Companion behavior and verification](../docs/companion.md)

On gated revA firmware both Find controls require an active Haptic Status subscription and a ready value. A failed subscription keeps Find disabled even if an earlier read completes. Reconnect to check again. For a new tag or an interrupted effect, follow the [local haptic recovery procedure](../firmware/README.md#haptic-commissioning-and-recovery). After startup the phone reads the interlock again. Tags without Haptic Status retain their existing Find control.

## Run a trial on Mac

Use Swift 6 or newer. From the repository root:

```sh
run=$(swift run trial-replay recovered build/trials)
uv run --project experiments/analysis --locked pocketpet-analysis summarize "$run" -o build/recovered.summary.json
uv run --project experiments/analysis --locked pocketpet-analysis response-criteria build/recovered.summary.json
```

Each invocation writes a new directory containing a run manifest and a synthetic PPK2-format CSV. Finishing a trial assigns its run ID. Copies completed independently get separate IDs. Copies or repeated exports of an already finished trial keep its ID and contents. Earlier app versions assigned a fresh ID to each export. Keep one export per trial when pooling older records.

Keep the manifest and CSV together. The manifest includes the timestamped phone event log, raw characteristic bytes, decoded RQ2 parameter reads and the RQ3, RQ4 and Find observations consumed by the analysis CLI. The zero firmware SHA and numeric supply, temperature and current values are fixture data. All clocks share a simulated origin.

| Scenario | Reconnection | Find | Routine state |
| --- | --- | --- | --- |
| `recovered` | 80 ms after return | 200 ms | Two due updates share one receipt |
| `timeouts` | Restored after the 200 ms fixture deadline | No onset before the trial ends | Two updates undelivered |
| `lateFind` | 80 ms after return | Onset at 2010 ms, counted as late | Two due updates share one receipt |

To replay your own sequence, pass a JSON file instead of a scenario name. Start connected at 0 ms, use strictly increasing integer millisecond timestamps up to 60000 and finish with an `end` event. Provide enough observation time to distinguish a timeout from a truncated recording. The [event definitions and example schedules](TrialKit/Trial.swift) list the available inputs. A minimal Find trial with a response exactly at its deadline looks like this:

```json
[
  {"ms":0,"input":"connected"},
  {"ms":10,"input":"find","bytes":[1]},
  {"ms":2010,"input":"hapticOn"},
  {"ms":2020,"input":"hapticOff"},
  {"ms":2030,"input":"end"}
]
```

## Run the iPhone app

Open [PocketPetTrials.xcodeproj](PocketPetTrials.xcodeproj) in Xcode and run the PocketPetTrials scheme on an iPhone simulator with iOS 16 or newer. Open **Research → Simulated BLE trial**, choose a scenario and use **Step one event** to inspect each transition or **Run to end** to complete it. **Export trial files** saves the manifest and capture together. **New trial** resets the current simulation.

## Verify

```sh
swift test --disable-xctest
uv run --project experiments/analysis --locked pytest apps/tests
xcodebuild -project apps/PocketPetTrials.xcodeproj -scheme PocketPetTrials \
  -destination 'generic/platform=iOS Simulator' CODE_SIGNING_ALLOWED=NO build
```

The Swift tests compile the tag's C wire codec and the Swift decoder against the same [packet vectors](TrialKitTests/Fixtures/wire.json). The export tests run all three scenarios through the Python CLI and check timeout, delivery and source attribution. Synthetic trials produce no physical response verdict.

On a Mac with only Command Line Tools, a missing `TestingMacros` plug-in can prevent Swift test discovery. With the plug-in installed in the toolchain's testing directory, run:

```sh
swift test --disable-xctest -Xswiftc -plugin-path \
  -Xswiftc "$(xcode-select -p)/usr/lib/swift/host/plugins/testing"
```

## Live bench session

On motion-disabled revA firmware, the recorder reads [Sensor Sleep](../docs/ble-protocol.md#sensor-sleep-preflight) during discovery. A failed preflight marks the recording invalid for power measurements. Fix the sensor connection, reboot the tag and start a new session. On a switched-panel bench image, discovery also reads [Panel Status](../docs/ble-protocol.md#panel-preflight). Check **Display preflight** before collecting charge. **Ready** records one successful read. **Unsupported by firmware** permits legacy sessions with no panel preflight. A failed panel check or ATT error `0x82` on a State or parameter read flags the session. Start a new session after the panel has redrawn. For formal compact-revA power comparisons, record the [panel FPC channels and shared transfer marker](../docs/bench-analysis.md#compact-reva-logic-probes) alongside the PPK2.

Open **Live bench session**, choose **Start scanning**, and select the intended tag. The scanner filters by the PocketPet service UUID. After each connection it discovers characteristics, subscribes to State and enables Find and the optional RQ2 read. After losing an established link it retries that tag with delays from one to 30 seconds following failed attempts. Ending the session cancels retries. The app declares the Bluetooth central background mode.

Set the distance and placement before a Find request. The phone log distinguishes the request from the GATT write acknowledgement. Use synchronized video or a calibrated marker for physical motor onset. Use **Read link parameters** before and after a quiet RQ2 window. Foreground departure and return buttons timestamp operator marks. **Recent events** lists the newest 40 logged rows with their `phone_ms`. The exported log keeps every row. The session time beside the status counts from the phone's wall clock for orientation. Use `phone_ms` for analysis. Use an external synchronized reference for physical departure and return during locked-phone trials.

Each live session creates a unique JSONL file in the app's Documents folder. Rows carry elapsed `phone_ms`, `link_epoch` and decoded parameters or raw bytes where applicable. Scene changes are logged while the screen is active. Keep the screen open during a session. **End session** closes the log and enables sharing. Earlier and interrupted logs remain available through Files. Preserve the phone log with its run manifest and align its clock to the capture before analysis. [Bench analysis](../docs/bench-analysis.md#import-a-phone-window)

Find requests are sent by tapping. A planned scripted mode would send them from a fixed or seeded schedule, using the [desktop client's schedule format](../experiments/ble-client/README.md#sessions), so every baseline and candidate run gets the same command sequence. Until then, the [desktop BLE client](../experiments/ble-client/README.md) runs scripted Find sessions for firmware regression and pilot work and writes logs in this format. Formal runs still use the phone.
