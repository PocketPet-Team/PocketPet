# Pet care and key separation alerts

The tag owns one pet. Its display, the readable Care characteristic and the iPhone use the same firmware snapshot. The phone can feed the pet and send a nearby Find request over its selected live link. Disconnecting clears the live controls and the displayed pet. Physical interactions continue on the tag. Reconnecting subscribes and reads the latest snapshot before enabling feeding.

## One button and three-axis motion

Compact revA has one active-low user button, SW1 on P0.11. Its BMA400 provides motion interrupts and signed X/Y/Z samples. The fitted voltage supervisor provides a digital warning. The mount contact is an assembly option. See the [revA pin map and population notes](https://github.com/PocketPet-Team/PocketPet/blob/2e41656824b67b541cb68aa044fc1090c0dababb/hardware/pcb/compact-revA/README.md#clock-and-gpio-assignments).

| Input | Result with the default companion profile |
| --- | --- |
| Press SW1 | The pet looks up on the first edge. Release is debounced for 50 ms. Gesture duration uses edge timestamps. |
| Release before 800 ms | Pet the tag. Mood gains four points, capped at 100. |
| Hold at least 800 ms, then release | Give one portion. Each release performs one action. A long press works without a phone. |
| Move the tag | A BMA400 GEN1 activity event makes the pet look around. The default cooldown is 10 s. A stationary poll or a failed sensor read produces no interaction. |
| Rock from one side to the other | Two GEN1 samples with opposite dominant X orientations within 2.5 s trigger play. Each needs at least 512 raw X counts at the configured ±2 g range, with X magnitude greater than Y and Z. This is a gesture heuristic. Calibrate against deliberate tilts and ordinary bag carry. |
| Tap **Feed a bite** on the connected iPhone | The tag adds up to 25 fullness points or signals that it is already full. The phone waits for the tag's receipt. Local meals do not advance the phone's receipt number. |
| Tap **Find keys** on the connected iPhone | The tag requests motor playback, or uses the DK feedback LED. A write acknowledgment means the request was accepted. The companion masks motion until the motor stop succeeds, the 50 ms quiet interval passes and the sensor latch clears. With a wired battery warning asserted, the firmware declines new Find requests and the phone disables Find after receiving that snapshot. |

### State transitions

| Firmware state | Enter | Leave |
| --- | --- | --- |
| Content | Awake, fullness above 25, no active reaction | New input, the nap deadline, or fullness reaching 25 |
| Hungry | Fullness at or below 25 and no active reaction | Interaction temporarily takes priority. After feeding, recompute fullness. |
| Asleep | 120 s without an accepted interaction, fullness above 25 | Press, feed, accepted motion, or the hunger threshold |
| Attentive | First physical press edge | Stable release dispatches a tap or a local meal |
| Petted | Short release | Reaction deadline or another button/meal |
| Eating | Accepted meal when fullness is below 100 | Reaction deadline or another button/meal |
| Full | A meal offered at 100 fullness | Reaction deadline or another button/meal |
| Exploring | Qualifying activity outside cooldown | Recognized rock, higher-priority input, or reaction deadline |
| Playing | Qualifying opposite tilts | Higher-priority input or reaction deadline |

Default reactions last 900 ms. Held input takes priority, followed by an active reaction, hunger, a nap and finally contentment. Motion cannot interrupt petting or eating. Opposite tilts can advance exploring to playing during the cooldown. BLE link loss changes the phone's controls independently of the pet's state.

Fullness starts at 50 and loses one point per 600 s of powered time. The firmware schedules the next visible change. Reads leave the digestion clock untouched. Mood follows the existing firmware clock. Flash checkpoints on meals and short presses include mood, fullness and the last phone receipt. Idle decay, motion and reads do not write flash. On power-up, care resumes from the last checkpoint. A checkpoint the firmware cannot read is replaced by a new pet instead of stopping the tag. Time spent without power and uncheckpointed idle time are not reconstructed.

## Use the companion

The native-size LCD shows Inky above the mood bar, with up to four food marks. Each mark represents up to 25 fullness points. Short presses alternate cheek rubs and kneading. Play gestures alternate pouncing and peeking from a box. Motion after a nap starts a stretch. The care phase and food values still come from the same snapshot as the phone.

An asserted voltage warning holds the battery pose until it clears. A successful Find starts the call animation after haptic feedback starts. When the same phone restores encryption within the same boot, an idle cat greets it once per connection. Find and reunion last up to 900 ms, then the display restores the current care pose. New interactions can interrupt either cue. Each animation stops scheduling frames once its final pose is visible. [All sixteen poses](../firmware/assets/black-cat/field-guide.png)

After a low-battery snapshot, Find stays disabled through a failed read or service rediscovery on the same link. A current snapshot that clears the warning restores Find. Disconnecting clears the phone's cached warning.

1. Run the **PocketPetTrials** scheme on an iPhone. On **My pet**, search for a keychain, press the keychain's button and select its identifier within a minute. Enter the six-digit code from the keychain's screen in the system pairing prompt. A build without the screen asks only for confirmation. If the minute has passed, press the button again and tap **Retry discovery**.
2. Open **Keychain settings**, enable **Separation alerts** and allow notifications. An unexpected loss starts one local notification with a default 30 s delay. Returning during that delay cancels it. Repeated reconnect attempts keep the original deadline. A local Bluetooth shutdown, forgetting the keychain, or starting a live bench session cancels the pending alert.
3. **Remember last iPhone location** is optional. It requests one foreground fix when connected, records its timestamp locally, and clears it when switched off. The map opens the sampled iPhone position. The keychain has no GPS in this design.
4. In Simulator, **Try a simulated keychain** runs the portable C model. **Research → Simulator controls** provides button, tilt and link events. Synthetic runs are labeled in exports. Physical BLE, motor onset and locked-phone delivery require an iPhone and tag.

The app declares the Bluetooth central background mode and restores the selected peripheral when iOS supplies a restored session. Delivery depends on iOS, notification settings and app lifecycle. Verify lock-screen behavior on each phone/OS used in the study. [Apple Bluetooth restoration rules](https://developer.apple.com/documentation/technotes/tn3115-bluetooth-state-restoration-app-relaunch-rules)

### Clear the pairing

The keychain remembers one phone. Clear it before pairing another one, or when the paired iPhone has forgotten the keychain in its Bluetooth settings.

1. Disconnect all tag power, including a debugger or PPK2 source.
2. Hold the keychain's button while reconnecting power, and keep holding it for ten seconds. The screen stays blank until the time is up. Release the button when Inky appears.
3. On the old iPhone, forget **PocketPet** in **Settings → Bluetooth** and forget the keychain in the app. Until then the app reports that the pairing was cleared and stops reconnecting.
4. Pair the new phone within a minute, or press the button again first.

Releasing early keeps the pairing, and Inky appears at once. The gesture works only after a power-up, so a button pressed in a bag during a warm restart cannot clear anything. The pet's fullness, mood and meal count stay. The two-second release in the [haptic recovery gesture](../firmware/README.md#haptic-commissioning-and-recovery) keeps the two gestures apart.

## Watch a resting bag

Clip the tag to the bag. In **My pet → Bag watch**, choose how long the bag must rest and tap **Start bag watch**. Allow notifications when prompted. The default is five seconds. Each BMA400 activity event during this period restarts the quiet interval. The tag enters Watching on its own timer. The iPhone displays **Watching for movement** when it receives that state.

Use **Retry bag watch connection** after a discovery, subscription or status-read error. If the tag reports an active watch that this iPhone did not start, stop it and start a new watch to enable alerts here. A failed BMA400 interrupt-status read invalidates an active research capture. The firmware clears the latched interrupt so later activity can be detected. Clearing it generates no pet interaction or bag alert.

With default firmware settings, two qualified activity events separated by 150–1500 ms trigger **Your bag moved** once for that watch. An isolated bump expires. A later pair can still trigger the alert. The tag checks bag movement before the pet animation cooldown. A failed Find stop keeps motion masked and leaves the haptic marker active while the tag retries. After a successful stop it waits 50 ms. The first successful BMA400 status read after that guard clears the vibration latch, whether it comes from an interrupt, a poll or the retry timer. The next movement counts toward a lift. The phone keeps the alert independent of the separation preference and foreground polling. **Watch again** starts a fresh session. **Stop bag watch**, BLE disconnection or a tag restart ends monitoring. Reconnecting alone leaves it off.

The iPhone posts a local notification. To receive it on a paired Apple Watch, enable PocketPet under **Watch → Notifications → Mirror iPhone Alerts From**, wear and unlock the watch, allow alert haptics and lock the iPhone. Apple routes the alert according to device state, connectivity, Focus and notification settings. An unlocked iPhone normally presents it locally. [Apple Watch notification routing](https://support.apple.com/en-us/108369)

The feature needs a [motion-enabled companion image](../firmware/README.md#daily-companion-firmware). Its GATT characteristic is absent on sensorless images. The app offers 3, 5, 10, 15, 30 and 60 seconds of settling time. Tune `CONFIG_POCKETPET_BAG_MIN_GAP_MS` and `CONFIG_POCKETPET_BAG_WINDOW_MS` alongside the existing GEN1 threshold, duration and acquisition mode. Record the image's `.config` with each run. The watch adds no periodic BLE poll or flash checkpoint on the tag.

**Simulator check.** Pair a simulated keychain. Optionally start a companion recording in **Research → Companion measurements**. Start bag watch, wait for **Watching for movement**, then use **Research → Simulator controls → Lift bag**. This injects two sensor-qualified events 300 ms apart. A single tilt represents one event. Repeat the lift to check one-shot delivery. Start a new watch, move the keychain out of range and bring it back to verify it stays off. The log distinguishes a state transition, notification request, OS acceptance and foreground presentation.

**Physical pilot.** Test intentional lifts, single table knocks, repeated knocks and slow carries on the actual bag and mount. Count missed lifts and false alerts per hour. With separation alerts disabled, repeat real lifts inside BLE range with the iPhone unlocked, then locked and connected to an unlocked Apple Watch. Record observed phone or wrist delivery and latency separately from the app's notification request. Use the same board, movement schedule and feedback for PPK2 charge comparisons.

## Tune a matched run

**Research → Companion measurements** accepts a foreground poll interval of 0–3600 whole seconds and a separation delay of 1–3600 s. Set polling to 0 for updates from the tag plus handshake, foreground, manual and receipt-recovery reads. A positive interval adds state reads while the phone is active and the care service is ready. A pending read suppresses overlapping polls. Changing the grace period applies to the next separation.

Start **Record companion run** after pairing and discovery. Finish the recording to export JSONL. Each row carries monotonic elapsed phone milliseconds. The log includes phone settings, the firmware's reported timing and sensor profile when available, actual read requests by reason, received revisions, meal receipts, link changes and notification requests. Each accepted `careValue` read or notification records the tag's `power` code (0 unavailable, 1 normal, 2 low). Older logs lack this field. The app freezes tuning during recording. It omits coordinates and peripheral identifiers. A scheduled alert is distinct from an observed presentation.

| Comparison | Change | Hold fixed and observe |
| --- | --- | --- |
| Additional phone polling | On the same image, compare 0 s to a chosen positive interval | Keep the phone foreground, input schedule, display, haptics, sensor mode and alert delay identical. Count actual `careReadRequested` rows and compare battery-input PPK2 charge over matched windows. |
| Sensor polling versus interrupt | Build the same profile with BMA400 interrupt or periodic status reads | Replay the same movements and button actions. Keep the sensor range, ODR, GEN1 thresholds, phone polling and feedback fixed. Record accepted reactions, false wakes and integrated charge. |
| Key separation | Change the alert delay on the same image | Repeat the same separation and return schedule with the same phone lock state. Record false alerts, missed alerts, time to observable alert and reconnection. Calibrate physical departure/return independently. |

Keep the generated Zephyr `.config`, board revision, firmware SHA, phone/OS, supply conditions, feedback hardware, trace and PPK2 capture with each run. Use the project's randomized matched-pair protocol. The existing transfer GPIO marks legacy State notifications. Companion reads, notifications and flash work are included in whole-window charge. Use phone events for alignment and a synchronized external observation for physical latency. [Measurement protocol](architecture.md#engineering-targets--validation-plan)
