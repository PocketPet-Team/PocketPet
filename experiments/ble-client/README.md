# PocketPet desktop BLE client

A scripted BLE central for firmware bring-up, regression checks and pilot sessions on the nRF52840 DK. It scans for the tag, reads State and the RQ2 connection parameters, and sends Find requests on a fixed or seeded schedule. Its session log uses the iPhone app's live bench format, so `pocketpet-analysis phone-window` reads it.

> **Status:** Tested against a fake GATT client and the shared packet vectors. It has not yet connected to a tag.

## Scope

The computer is not the central the research questions are about. Connection intervals, OS scheduling and lock behavior differ between a computer and an iPhone, so formal RQ2, RQ3 and response-criteria runs use the [iPhone app's live bench session](../../apps/README.md#live-bench-session). The analysis rejects a desktop session in a `formal-frozen` RQ2 run. Use this client to:

- confirm that a firmware build advertises, accepts Finds and sends State notifications;
- repeat the same scheduled Find sequence after a firmware change;
- try out trial procedures, schedules and quiet RQ2 windows during pilot work;
- measure the tag-side part of the Find response (write received to haptic marker) without the phone's contribution.

## Setup and checks

Install [uv](https://docs.astral.sh/uv/), then run from `experiments/ble-client/`:

```sh
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

`uv sync` needs Python 3.11 or newer and installs [Bleak](https://github.com/hbldh/bleak), pytest and Ruff at the versions in `uv.lock`. The tests need no Bluetooth adapter. They decode the [shared packet vectors](../../apps/TrialKitTests/Fixtures/wire.json) that the firmware encoder and the Swift decoder also use, so they need the whole repository checked out. The commands below need an adapter that Bleak supports on Windows, macOS or Linux.

## Commands

```sh
uv run pocketpet-ble scan                  # PocketPet tags in range, strongest first
uv run pocketpet-ble read                  # mood, plus RQ2 parameters on an RQ2 build
uv run pocketpet-ble find                  # one Find request
uv run pocketpet-ble session --log ../data/raw/ble/find-check.jsonl \
    --count 20 --interval-s 10 --jitter-s 2 --seed 1 --label "find regression"
```

Each command picks the only tag advertising the name `PocketPet` or the service UUID. If several are in range it stops and asks for `--address` (a device UUID on macOS). Sessions write Find with response, as the app does. `find --no-response` sends a single Write Without Response.

### Sessions

A session keeps one link for its whole length:

1. subscribe to State notifications and read State;
2. on an RQ2 build, read the connection parameters, preferring the clock-aware version 2 characteristic;
3. log `windowStarted` and send each scheduled Find at its offset from that point;
4. listen until the window ends (by default 2 s after the last Find) and log `windowEnded`;
5. on an RQ2 build, read the parameters again and check that every field, including the update counter and the LF clock, is unchanged;
6. unsubscribe.

If the link drops, the session logs it and stops without reconnecting, because a reconnect starts a new trial.

A Find is sent in its own slot or not at all. The session logs `findMissed` and skips the request when the link is down, when the write before it was still waiting for its acknowledgement at the Find's offset, or when the next Find's offset or the end of the window has already passed. A write still unacknowledged at the end of the window is cancelled and logged as `findWriteFailed`. The host's Bluetooth stack may still deliver a cancelled write, so discard the capture that goes with such a session. This keeps a slow link from shifting requests to later times or past the window, where the two runs of a matched pair would carry different loads.

Schedules come either from `--count`, `--interval-s`, `--start-s`, `--jitter-s` and `--seed` (evenly spaced requests, each delayed by a seeded uniform jitter below the spacing) or from a file:

```json
{"find_s": [1.0, 4.5, 12.0]}
```

Offsets are seconds from `windowStarted` and must be strictly increasing. The window must end after the last offset. The seed and the offsets are stored in the log, so a session can be repeated exactly.

The command prints a summary and exits with 0 if the initial State read succeeded and decoded, every Find was sent in its slot and acknowledged, every notification decoded, the link stayed up and the RQ2 parameters were stable. A failed or malformed initial read sets `initial_state_valid` to false. The session still records subsequent traffic and exits with 1. A Bluetooth error after connecting also exits with 1, and its `sessionEnded` row carries the error in place of the counts. Exit code 2 means the session could not start.

### Log format

Each session writes a new JSON Lines file and never overwrites one. Store logs under `experiments/data/raw/`, which Git ignores. Rows have the same shape as the app's: `event`, `phone_ms`, `link_epoch` and `details`. The field is called `phone_ms` for compatibility. In a desktop log it holds whole milliseconds on the host's monotonic clock since the session started. Event names match the app where the action is the same:

| Event | Details |
| --- | --- |
| `sessionStarted` | `session_id`, `central: "desktop"`, UTC wall time, tool and Bleak versions, Python, host OS, tag address, label, seed, `find_s`, duration |
| `connectionRequested`, `connected` | |
| `subscriptionRequested`, `subscription` | `enabled` |
| `stateReceived`, `invalidState`, `stateReadFailed` | `mood` and `bytes`, or `bytes` and the error |
| `parametersRequested`, `parametersReceived` | `parameters` with the app's field names, and `bytes` |
| `invalidParameters`, `parametersReadFailed` | `bytes` or the error |
| `windowStarted`, `windowEnded` | Desktop only: duration; whether the link dropped |
| `findRequested` | `index`, `offset_s`, `late_ms` |
| `findWriteAcknowledged`, `findWriteFailed` | `index`, and `elapsed_ms` or the error |
| `findMissed` | Desktop only: `index`, `offset_s` and `reason` (`disconnected`, `previousWritePending`, `slotExpired` or `windowEnded`) |
| `disconnected` | An unrequested link loss |
| `sessionEnded` | The summary counts, or `error` if a Bluetooth error ended the session |

`phone_ms` is not the PPK2 clock. Align it to the capture as the [bench analysis guide](../../docs/bench-analysis.md#import-a-phone-window) describes before using any time from the log. `findWriteAcknowledged` means the tag queued the Find. It says nothing about when the motor started. The response criteria are scored from the haptic marker or the calibrated video.

For a pilot RQ2 window, choose `--start-ms` and `--end-ms` between `windowStarted` and `windowEnded` in a session without Finds, then run `pocketpet-analysis phone-window` on the log. The resulting observation carries `"central": "desktop"`, which `summarize` accepts only for pilot runs.
