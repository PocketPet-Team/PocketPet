---
name: PocketPet for iPhone
description: A woodland clearing for pet care and an instrument panel for research.
colors:
  forest: "rgb(10% 36% 27%)"
  forest-dark-mode: "rgb(55% 86% 73%)"
  clearing-page: "rgb(95% 96% 93%)"
  clearing-page-dark: "rgb(6% 9% 8%)"
  instrument: "rgb(8.5% 14% 21%)"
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

Research uses system blue for actions and the selected tab. Its navy instrument panel retains white status text, gray field labels and a fine grid in either appearance.

## Typography

Use Dynamic Type roles. Inky's name uses a bold rounded large title. The link status uses a semibold monospaced title, with bold monospaced subheadlines for Source, Polling and Trace. Navigation rows pair a headline with a secondary subheadline. Meter values use bold tabular digits.

## Layout

Both tab roots scroll in a single column capped at 560 points. My pet uses 18-point side insets and Research uses 20. At accessibility text sizes, the two care meters, the Feed and Find buttons, and the three research readouts each stack vertically.

## Elevation & Depth

The pet portrait and settings rows sit on the system's secondary grouped background. Research uses a dark panel above a flat list with dividers. The custom panels have no drop shadows.

## Shapes

A single rounded rectangle clips the clearing and its white or dark system surface together. The settings group and instrument panel use progressively tighter corners. The artwork preserves the proportions and hard pixel edges of the firmware's black-cat poster frames through nearest-neighbor scaling.

## Components

**Clearing.** Before pairing, the welcome illustration introduces Inky. With a remembered keychain, a care snapshot supplies the pose and meter values. While awaiting a snapshot, the clearing stays empty. The illustration is hidden from VoiceOver and the text conveys the current state.

**Care actions.** Feed uses a prominent bordered button and Find keys uses a bordered button beside it. Their availability follows the link and pet state. A low-battery label explains when vibration is paused. Location, separation alerts and forgetting the keychain belong in Keychain settings.

**Research tools.** Companion measurements, Live bench session and Simulated BLE trial have separate navigation rows. Each row includes a system symbol, title, description and disclosure indicator. The instrument panel identifies the selected source and whether a trace is recording.

## Do's and Don'ts

- Do expose each meter's spoken label and value out of 100.
- Do label simulator inputs and distinguish timing settings from observed events.
- Don't show a remembered pet's pose or meters before its care snapshot arrives.
