---
name: PocketPet for iPhone
description: A woodland clearing for pet care and an instrument panel for research.
colors:
  forest: "rgb(10% 36% 27%)"
  forest-dark-mode: "rgb(55% 86% 73%)"
  clearing-page: "rgb(95% 96% 93%)"
  clearing-page-dark: "rgb(6% 9% 8%)"
  instrument: "rgb(8.5% 14% 21%)"
  research-blue: "rgb(0% 34% 72%)"
  research-blue-dark-mode: "rgb(0% 57% 100%)"
typography:
  pet-name:
    fontFamily: "SF Pro Rounded"
    fontWeight: 700
  link-status:
    fontFamily: "SF Mono"
    fontWeight: 600
rounded:
  clearing: "22pt"
  settings-group: "18pt"
  instrument: "14pt"
spacing:
  panel-inset: "20pt"
  page-block-inset: "12pt"
components:
  instrument-panel:
    backgroundColor: "{colors.instrument}"
    rounded: "{rounded.instrument}"
    padding: "{spacing.panel-inset}"
---

# Design System: PocketPet for iPhone

## Overview

**Creative North Star: "Inky's clearing"**

My pet opens on a woodland scene. Inky's pose, the phase label and two care meters tell the owner how the keychain pet is doing. Research opens on the companion link so the operator can check the source and trace state before starting a trial.

- Static pixel artwork for pet care.
- Labeled readouts for research.
- Native tabs, navigation stacks and grouped detail forms.

## Colors

Forest green marks actions, the phase label and Fullness. In dark appearance it becomes mint, and the prominent button label switches from white to black. The clearing page changes from pale green to deep green. The artwork switches from day to night. The Mood meter uses system orange.

Research uses deeper blue in light appearance and brighter blue in dark appearance for actions and the selected tab. The prominent replay action uses white text in light appearance and black text in dark appearance. The navy instrument panel retains white status text, a white spinner, gray field labels and a fine grid in either appearance.

Status indicators use system green for an established link, system red for a failure or an active recording, and gray otherwise. A spinner replaces the dot while the app is searching or reconnecting. Text always accompanies the indicator.

## Typography

Use Dynamic Type roles. Inky's name uses a bold rounded large title. The instrument panel's link status uses a semibold monospaced second-level title and switches to a proportional subheadline at accessibility sizes. Source, Polling and Trace use bold monospaced subheadlines. Navigation rows pair a headline with a secondary subheadline. Meter values, timers, counts and logged milliseconds use tabular digits. Logged event identifiers use the monospaced design because they match the exported file.

## Layout

Both tab roots scroll in a single column capped at 560 points. My pet uses 18-point side insets and Research uses 20. At accessibility text sizes, the pet phase and source, the two care meters, the Feed and Find buttons, the three research readouts and paired operator buttons each stack vertically. Navigation rows place the icons above the labels to give the text the full row width.

## Elevation & Depth

The pet portrait and settings rows sit on the system's secondary grouped background. Research sets a dark panel above the same grouped rows on the system grouped background, so its tools match the forms they open. The custom panels have no drop shadows.

## Shapes

A single rounded rectangle clips the clearing and its white or dark system surface together. The settings group and instrument panel use progressively tighter corners. The artwork preserves the proportions and hard pixel edges of the firmware's black-cat poster frames through nearest-neighbor scaling.

## Components

**Clearing.** Before pairing, the welcome illustration introduces Inky. With a remembered keychain, a care snapshot supplies the pose and meter values. While awaiting a snapshot, the clearing stays empty. The illustration is hidden from VoiceOver and the text conveys the current state.

**Care actions.** Feed uses a large prominent bordered button and Find keys uses a bordered button beside it. Their availability follows the link and pet state. Meal receipts and the low-battery warning appear as notices on the grouped surface below the buttons. A notice that needs the owner to act or retry uses an orange warning triangle. Other notices use a gray info symbol. Location, separation alerts and forgetting the keychain belong in Keychain settings.

**Research tools.** Companion measurements, Live bench session and Simulated BLE trial have separate navigation rows. Each row includes a system symbol, title, description and disclosure indicator. A row shows a status line while its tool has a recording or trial in progress. The instrument panel identifies the selected source and whether a trace is recording.

**Status badge.** A dot or spinner followed by the model's status text. It appears beside Inky's name, in the instrument panel, in connection rows and at the top of a bench session.

**Operator pads.** Paired actions an operator taps at an exact moment, such as marking departure and return or stepping a replay, are large bordered buttons with a symbol above a short title. Bench choices with two or three options use segmented controls.

**Event lists.** The bench session lists its newest logged rows by event identifier and elapsed milliseconds. The trial recorder shows replay progress above a log of named events.

## Do's and Don'ts

- Do expose each meter's spoken label and value out of 100.
- Do label simulator inputs and distinguish timing settings from observed events.
- Don't show a remembered pet's pose or meters before its care snapshot arrives.
- Don't color a synthetic trial's timeout counts as a pass or fail verdict.
- Don't animate the event lists row by row. Fade state changes and keep motion under 0.5 seconds.
