# BLE protocol

> **Status: Provisional.** This describes the Zephyr application in [`firmware/app/`](../firmware/app/). It builds but has not been tested against a phone, and the UUIDs and value formats may change before the iPhone test app depends on them.

## Advertising

The tag advertises connectable, undirected legacy advertising with the complete name `PocketPet`. The scan response carries the 128-bit service UUID.

The advertising interval follows the policy in [`firmware/core/adv_policy.h`](../firmware/core/adv_policy.h): a fast interval after boot or link loss, then a slow interval once the fast period ends. Advertising stops when a central connects. Only one connection is allowed.

## PocketPet service

All UUIDs share one random base and differ in the first 32 bits.

| Item | UUID | Properties | Value |
| --- | --- | --- | --- |
| Service | `d0f80001-b8bf-4fa6-a92b-fad4ab69a07d` | | |
| State | `d0f80002-b8bf-4fa6-a92b-fad4ab69a07d` | Read, Notify | 2 bytes: format version (`0x01`), mood (0 to 100) |
| Find | `d0f80003-b8bf-4fa6-a92b-fad4ab69a07d` | Write, Write Without Response | 1 byte: `0x01` |

A read of State returns the mood as of the last event the tag processed. Mood decays with time, so the value can be older than the read.

A notification on State is a routine update. One becomes due every routine sync period and is sent once a central has enabled notifications. Updates that become due while no central is subscribed collapse into one.

The tag can hold a routine update for a configured time so that later updates share its notification. The hold is zero by default, which sends each update when it is due. With a hold, the central sees mood changes up to that much later, and a Find write makes the tag send a held update early. The policy is in [`firmware/core/sync_policy.h`](../firmware/core/sync_policy.h).

Writing `0x01` to Find starts the Find indication if the link is up. Any other length or value is rejected with an ATT error: Invalid Attribute Value Length for a length other than 1, Value Not Allowed for another byte, and Invalid Offset for a non-zero offset. A write with response returns Insufficient Resources when the action queue is full. A successful write acknowledgement means the tag queued Find. Physical motor onset requires a separate observation.

## Sensor sleep preflight

A motion-disabled revA tag publishes read-only Sensor Sleep in the PocketPet service
at `d0f8000d-b8bf-4fa6-a92b-fad4ab69a07d`. Its two bytes are version 1 and the
boot result. `01 01` confirms a sleep request, observed sleep in BMA400
`STATUS[2:1]` and disabled interrupts. `01 00` marks
this boot invalid for power measurements. The bench recorder reads this characteristic
at discovery, before the integration window. A separate read-only UUID distinguishes
the reply from unsolicited State notifications. On a failed boot, State and both
RQ2 parameter reads also return ATT application error `0x81`. The tag remains
connectable. Repair the sensor connection and reboot before a new measurement.

## Panel preflight

Switched-panel bench images expose read-only Panel Status at
`d0f8000e-b8bf-4fa6-a92b-fad4ab69a07d`, including images without RQ2 parameters.
The two bytes are version 1 and availability. `01 01` means the firmware completed
a frame and commands DISP high on a healthy link. The panel has no return data
line. Formal compact-board runs verify M1 independently at the FPC using the
[synchronized logic capture](bench-analysis.md#compact-reva-logic-probes).
`01 00` covers startup, a battery warning, a failed pixel write and a
COM fault. While the panel is unavailable, State and RQ2 parameter reads return
`0x82` after passing the sensor sleep check. State notifications and Find remain
available for diagnostics.

The recorder reads Panel Status on discovery. It logs `panelStatusRequested` and
the `panelStatus` reply, separately from routine State notifications. A failed or
invalid reply marks the session unsuitable for power measurements. Start a new
session after recovery. A successful read records availability at that instant.
Probe DISP throughout the window to catch a failed frame followed by a successful
redraw. Older firmware can still send State and accept Find when Panel Status is absent.

## RQ2 connection parameters

RQ2 builds expose two read-only characteristics. The original UUID `d0f80004-b8bf-4fa6-a92b-fad4ab69a07d` returns the 16-byte version 1 packet. The recorder prefers `d0f80005-b8bf-4fa6-a92b-fad4ab69a07d`, which returns a 17-byte version 2 packet with the LF clock source sampled from the hardware at read time. Multi-byte integers are little-endian.

| Offset | Type | Field |
| --- | --- | --- |
| 0 | u8 | Format version, 1 or 2 |
| 1 | i8 | Configured controller TX power in dBm |
| 2 | u16 | Requested interval in 1.25 ms units |
| 4 | u32 | Active connection interval in µs from the stack |
| 8 | u16 | Active peripheral latency in connection events |
| 10 | u16 | Active supervision timeout in 10 ms units |
| 12 | u32 | Number of parameter-update callbacks since boot, modulo 2³² |
| 16 | u8 | Version 2 only. 0 = stopped, 1 = crystal, 2 = RC, 3 = synthesized, 4 = unknown. RQ2 accepts crystal and RC. |

Read the characteristic on the same uninterrupted link immediately before and after a charge window. Check that the active parameters meet the trial definition and that the counter stays constant. The read itself uses the radio, so keep it outside the integration window. The characteristic works independently of UART logging. A reconnect starts a new trial.

## Compatibility tests

The [shared vectors](../apps/TrialKitTests/Fixtures/wire.json) exercise the C encoder used by the GATT service and the Swift decoder. They include short packets, unknown versions, signed TX power, a wrapping counter at its maximum, different requested and active intervals, and invalid Find writes. Run them with the [recorder checks](../apps/README.md#verify). The [desktop BLE client](../experiments/ble-client/README.md) decodes the State and RQ2 vectors in its own tests.

## Security

The original bench profile permits unpaired State and Find. The companion profile requires a paired phone for Find, Care (including its subscription), Snapshot, Feed, Profile and Bag watch. State and Haptic Status stay readable without pairing, and State retains its original mood-only format.

| Companion rule | Behavior |
| --- | --- |
| New pairing | Accepted only within `CONFIG_POCKETPET_PAIRING_WINDOW_S` (60 s) of a press on the tag's button. One press admits one phone. LE Secure Connections only. |
| With the Inky panel | The tag shows a random six-digit code and the phone enters it. The characteristics above require this authenticated pairing. A peer that cannot enter a code is refused. The compact board switches its panel off during a battery warning, so pairing needs a charged cell. |
| Without the panel | The button press is the only confirmation. An active attacker in range at that moment can still intercept the pairing. |
| One bond slot | A stored bond is never replaced by a new pairing. To change phones, or after the phone has forgotten the tag, [clear the pairing on the tag](companion.md#clear-the-pairing). |
| Unsecured link | The tag drops a connection that has not reached the required security within `CONFIG_POCKETPET_UNSECURED_LINK_S` (20 s). An accepted pairing gets 60 s. A desktop client that only reads State is dropped too. |
| Address | The tag advertises with a resolvable private address that changes every 15 minutes. |

Dropping unsecured links limits how long a stranger holds the only connection. A peer that keeps reconnecting still competes with the owner's phone.

Forgetting a selection in the phone app stops monitoring and clears its local record. The system bond on the iPhone and the bond on the tag are separate.

## Haptic status

The gated revA tag also exposes Haptic Status in the original PocketPet service,
`d0f8000c-b8bf-4fa6-a92b-fad4ab69a07d` (Read, Notify). The two bytes are
version 1 and the interlock state: 0 permits a fresh request subject to the
battery warning, 1 inhibits Find until the tag's local recovery procedure has
been completed. Current revA firmware checks two flash logs in separate erase
regions for the last confirmed U5 stop. Migrating from an image with one
record, initial commissioning and recovery of an interrupted effect require a
discharged shared rail and a deliberate button sequence at power-up.
The sequence permits a Find for this boot. A verified stop after that Find
restores permission across resets.
[Haptic commissioning and recovery](../firmware/README.md#haptic-commissioning-and-recovery)

The iPhone enables
Find on a supporting tag after confirming notifications and receiving a ready
value. Subscription failure or loss disables Find until the subscription and
status are confirmed again.
A Find write with response returns application ATT error `0x80` while inhibited.
The battery warning in the Care packet continues to describe the measured warning
input. A phone connected to older firmware uses the existing Find characteristic.

## Companion service

The original advertised UUID remains the discovery filter. Companion firmware also exposes service suffix `0006` on the same UUID base. All multi-byte fields are little-endian.

| Characteristic suffix | Access | Layout |
| --- | --- | --- |
| Care `0007` | Read, Notify | 14 bytes. Version 1, mood (0–100), fullness (0–100), last phone meal result (0 none, 1 ate, 2 full), phone meal sequence (u32), pet phase (u8), snapshot revision (u32), battery warning (0 unavailable, 1 normal, 2 low). |
| Feed `0008` | Write with response | Version 1 followed by the next nonzero phone meal sequence (u32). The first request uses 1. After 0xffffffff the next sequence is 1. |
| Profile `0009` | Read | Version 1, motion mode (0 disabled, 1 interrupt, 2 polling), portion and hungry threshold (four u8 fields in total). Digestion s, nap s and sensor polling ms follow as three u32 fields. Hold ms, reaction ms, tilt threshold, tilt window ms and motion cooldown ms are five u16 fields. The final four bytes hold GEN1 threshold (u8), GEN1 duration (u16), and hardware flags (bit 0 panel, 1 motor, 2 voltage warning). |

The encrypted read-only Snapshot characteristic (suffix `000a`) returns the same 14 Care bytes. The iPhone subscribes on `0007` and reads on `000a`. This lets it attribute callbacks to the actual read or notification and keep one outstanding read even if an interaction arrives during a poll.

Phase codes in order from 0 to 8 are Content, Hungry, Asleep, Attentive, Petted, Eating, Full, Exploring and Playing. Every applied snapshot change advances the revision. On each link the phone rejects older revisions using unsigned serial-number arithmetic. The phone subscribes and reads the current snapshot at connection. It releases the old snapshot on loss or service invalidation. It derives no local mood or phase.

The Feed write confirms admission. The matching Care sequence confirms a durable meal. Resending the current sequence has no effect on fullness. The tag rejects stale or skipped numbers, and the phone persists one outstanding online attempt for explicit retry. Reconnection only reconciles the receipt. Button meals keep the last phone receipt intact. A storage failure leaves the previous receipt in place. [Behavior and timing](companion.md)

### Bag watch

Compatible motion-enabled companion images append encrypted characteristic `000b` to service `0006`. Discover it by UUID. Sensorless images omit it. On polling builds, the inclusive movement-confirmation window must contain a positive multiple of the sampling period for the characteristic to be present. Older tags continue to support their existing operations.

| Operation | Bytes in wire order |
| --- | --- |
| Write with response | Version `1`, quiet interval in seconds (u8), session ID (nonzero u32, little-endian). A value of 1–60 seconds starts a watch. Zero stops the matching watch. Subscribe before starting. |
| Read or notify | Version `1`, phase (u8), quiet interval (u8), session ID (u32, little-endian). Phases are Off (0), Settling (1), Watching (2), and Moved (3). Off has zero interval and session ID. |

Read status after subscribing and after a command response. The tag notifies on entering Watching and Moved. Reads leave the quiet interval alone. Repeating a start with the same ID and interval preserves its progress, including a latched movement. A fresh ID starts a new watch from Off or Moved. A stop for a different active ID fails. The tag clears the session on BLE disconnect or reboot. A client can recover the current state after restoring the same live connection.
