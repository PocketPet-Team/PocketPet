"""Check J5 from the display side using the KiCad 9 pcbnew Python module."""

import argparse
from pathlib import Path

import pcbnew


def mm_pair(point):
    return round(pcbnew.ToMM(point.x), 3), round(pcbnew.ToMM(point.y), 3)


def check(library):
    footprint = pcbnew.FootprintLoad(str(library), "Adafruit_3502_Socket")
    if footprint is None:
        raise ValueError(f"Cannot load J5 from {library}")

    pads = list(footprint.Pads())
    expected_positions = {str(n): (0, round(2.54 * (n - 1), 2)) for n in range(1, 10)}
    if len(pads) != 9 or {p.GetNumber(): mm_pair(p.GetPosition()) for p in pads} != expected_positions:
        raise ValueError("Expected VIN at the origin and EIN 20.32 mm down the socket")
    for pad in pads:
        if pad.GetAttribute() != pcbnew.PAD_ATTRIB_PTH or mm_pair(pad.GetDrillSize()) != (1.04, 1.04):
            raise ValueError(f"Unexpected contact or drill at pad {pad.GetNumber()}")

    # Adafruit PCB 58b3ede, viewed from the display side. EAGLE JP1.1 is
    # (9.808, 2.54). In KiCad's host top view, x = 2.54 - yE, y = xE - 9.808.
    # A reflection leaves every electrical pad in place and moves all four holes.
    drawings = [g for g in footprint.GraphicalItems() if isinstance(g, pcbnew.PCB_SHAPE)]
    if any(g.GetLayer() == pcbnew.Edge_Cuts for g in drawings):
        raise ValueError("The carrier drawing must not cut the host PCB")
    geometry = [g for g in drawings if g.GetLayer() == pcbnew.Dwgs_User]
    boxes = [g for g in geometry if g.GetShape() == pcbnew.SHAPE_T_RECT]
    if len(boxes) != 1 or (mm_pair(boxes[0].GetStart()), mm_pair(boxes[0].GetEnd())) != (
        (-36.46, -9.84), (2.54, 30.16)
    ):
        raise ValueError("Carrier bounds disagree with the display-facing assembly")
    circles = [g for g in geometry if g.GetShape() == pcbnew.SHAPE_T_CIRCLE]
    expected_holes = {(x, y) for x in (-33.46, -0.46) for y in (-6.84, 27.16)}
    if (len(circles) != 4 or {mm_pair(g.GetCenter()) for g in circles} != expected_holes
            or any(g.GetRadius() != pcbnew.FromMM(1.5) for g in circles)):
        raise ValueError("Expected four 3 mm carrier hole guides at the CAD coordinates")
    print("PASS: J5 pad order, display-side bounds and four mounting guides.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", nargs="?", type=Path,
                        default=Path(__file__).resolve().with_name("PocketPet.pretty"))
    check(parser.parse_args().library)
