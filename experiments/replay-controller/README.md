# Wake trigger replay

The C11 cursor reads a constant table of wake times from flash and returns absolute rising and falling edge deadlines in milliseconds from run start. It uses no heap, OS or GPIO API. The host preview and the STM32F103 Zephyr adapter consume the same cursor. Each pulse must fit within the run and have a low gap before the next pulse.

Generate and preview a synthetic schedule from the repository root. The pulse width below is an example for software verification.

```sh
uv run --project experiments/analysis pocketpet-analysis sweep build/rig --rates 12 --duration-s 3600 --min-gap-ms 100 --pattern periodic
uv run --project experiments/analysis pocketpet-analysis compile-schedule build/rig/wake-sweep-periodic-12ph.schedule.json --pulse-ms 5 -o build/rig/trial.c
cc -std=c11 -Iexperiments/replay-controller experiments/replay-controller/{preview,replay}.c build/rig/trial.c -o build/rig/preview
build/rig/preview
```

For a recorded workload, pass the JSON written by `import-schedule` to `compile-schedule`. Arm both runs of the pair with the same table and pulse width. The preview lists **scheduled** edge times.

## STM32F103 adapter

From an NCS 3.4.2 west workspace containing the STM32 HAL pinned by Zephyr, build with the application and generated C file at absolute paths:

```sh
repo=$(git -C pocketpet rev-parse --show-toplevel)
west build --no-sysbuild -b stm32_min_dev -d build/rig "$repo/experiments/replay-controller/zephyr" -- \
  "-DTRIAL_SOURCE=$repo/build/rig/trial.c" -DDTC_OVERLAY_FILE=virtual.overlay
```

The project west manifest includes `hal_stm32` at the revision selected by the pinned SDK.

The virtual overlay binds both signals to an emulator. For the physical rig, provide a reviewed board overlay with `rig-arm` and `rig-trigger` aliases identifying nodes with `gpios` properties and the correct logical polarity. An optional `rig-video` alias mirrors each edge to a timing LED. The firmware initializes the outputs inactive and timestamps the first arm interrupt, then issues absolute millisecond deadlines on a 1 kHz clock. A missed tick or failed write aborts the run and requests an inactive output. Reset before rearming. Verify output width, idle level, isolation and arm-to-first-edge timing electrically.

For a short emulator run, target `qemu_cortex_m3` with the virtual overlay, a short generated schedule and `-DRIG_EMULATE=ON`. Run `west build -d <build-dir> -t run`. The emulated arm and output callbacks print the observed edge times. Exit QEMU after the completion message.
