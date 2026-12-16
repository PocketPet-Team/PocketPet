"""Check the 3502-R1 work instructions against an Adafruit EAGLE carrier board."""

import argparse
from pathlib import Path
from xml.etree import ElementTree


def check_carrier(path):
    board = ElementTree.parse(path).find(".//board")
    if board is None:
        raise ValueError("Expected an EAGLE board")
    elements = {part.get("name"): part for part in board.findall("elements/element")}
    for ref, value in {"U1": "74HC4050D", "U2": "MCP1824T-3302E/OT", "C1": "0.1µF",
                       "C4": "10µF", "C5": "10µF", "R1": "10K"}.items():
        if ref not in elements or elements[ref].get("value") != value:
            raise ValueError(f"Check the donor revision and fitted part at {ref}")

    nets = {}
    for signal in board.findall("signals/signal"):
        pins = {f"{p.get('element')}.{p.get('pad')}" for p in signal.findall("contactref")}
        for pin in pins:
            if pin in nets:
                raise ValueError(f"{pin} appears on multiple donor nets")
            nets[pin] = pins

    # Check both sides of each physical cut or bridge before modeling the rework.
    for group in (
        "JP1.1 U2.1 U2.3 C4.1",
        "JP1.2 U2.5 C3.1 C5.1 FB1.1 IC1.P$7 U1.1 R1.1",
        "JP1.8 U1.11 R1.2",
        "U1.12 C1.1 IC1.P$5",
        "FB1.2 C2.1 IC1.P$6",
    ):
        pins = group.split()
        if nets.get(pins[0]) != set(pins):
            raise ValueError(f"Unexpected donor copper at {pins[0]}")
    if not {"C1.2", "IC1.P$9"}.issubset(nets.get("JP1.3", set())):
        raise ValueError("The DISP capacitor must return to panel VSS")

    # Bridges join PCB lands. The removed devices and lifted buffer lead no
    # longer drive those lands. C1 is replaced at its original location.
    removed = {"U2", "C4", "R1"}
    rail = {p for p in nets["U2.3"] | nets["U2.5"] if p.split(".")[0] not in removed}
    disp = (nets["U1.11"] | nets["U1.12"]) - {"R1.2", "U1.12"}
    if rail != {"JP1.1", "JP1.2", "IC1.P$7", "FB1.1", "C3.1", "C5.1", "U1.1"}:
        raise ValueError("Unexpected load on the host-supplied carrier rail")
    if disp != {"JP1.8", "IC1.P$5", "C1.1", "U1.11"}:
        raise ValueError("Unexpected load or competing driver on the panel DISP path")
    print("PASS: donor CAD and modeled 3502-R1 bridges, isolated lead and rail loads.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path, help="Original Adafruit 1.3-inch carrier .brd")
    check_carrier(parser.parse_args().board)
