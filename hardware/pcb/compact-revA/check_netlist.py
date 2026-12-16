"""Check the compact-revA measurement paths and assembly links in a KiCad XML netlist."""

import argparse
from pathlib import Path
from xml.etree import ElementTree


def check_netlist(path):
    root = ElementTree.parse(path).getroot()
    parts = {part.get("ref"): part for part in root.findall("components/comp")}
    display_footprint = parts["J5"].findtext("footprint")
    if display_footprint != "PocketPet:Adafruit_3502_Socket":
        raise ValueError(f"J5 must use PocketPet:Adafruit_3502_Socket, found {display_footprint!r}")

    nets = {}
    for net in root.findall("nets/net"):
        members = {f"{pin.get('ref')}.{pin.get('pin')}" for pin in net.findall("node")}
        for pin in members:
            if pin in nets:
                raise ValueError(f"{pin} appears on multiple nets")
            nets[pin] = members

    # Exact endpoint sets catch a meter bypass, a load cap on the MCU side of a
    # link, or an unexpected supply on the display's regulator output.
    isolated_groups = (
        "J1.1 JP1.1 TP1.1",
        "JP1.2 TP2.1 C1.1 C3.1 C17.1 U1.10 U2.3 U8.2",
        "U2.2 TP5.1 U1.1",
        "U8.1 R16.2 U7.3",
        "U7.4 U3.13 U9.2 TP10.1",
        "U3.38 R10.1 U9.1",
        "U9.4 U11.6",
        "U3.23 R21.1 U11.1",
        "U11.4 U5.5",
        "U3.48 R17.1",
        "R17.2 R14.1 C14.1 U6.3",
        "U6.5 C21.1 R11.1 TP6.1",
        "R11.2 TP7.1 J5.1 C20.1 U10.1 U10.5",
        "U6.4",
        "J5.2",
        "U7.1 U3.49 R15.1",
        "U7.6 U10.6",
        "U10.4 R20.1",
        "R20.2 R19.1 TP11.1 J5.8",
        "U3.37 R7.1 J5.4",
        "U3.36 R8.1 J5.5",
        "U3.39 R9.1 J5.6",
        "U3.11 R18.1",
        "R18.2 J6.1",
        "U3.17 R12.1",
        "R12.2 C6.1 Y1.1",
        "U3.18 R13.2",
        "R13.1 C7.1 Y1.2",
        "U3.29 U4.5 TP8.1",
        "U3.22 TP9.1",
        "SW1.1 R3.2 J3.2 U3.27",
        "R4.2 J3.3 U3.41",
        "U5.7 M1.1",
        "U5.9 M1.2",
    )
    for group in isolated_groups:
        pins = group.split()
        actual = nets.get(pins[0], set())
        if actual != set(pins):
            raise ValueError(f"Expected {group}, found {' '.join(sorted(actual)) or 'no net'}")

    for rail_pin, members in (
        ("U1.6", "TP4.1 C13.1 C15.1 C18.1 C19.1 C22.1 U6.1 U7.5 U9.5 U11.3 U11.5 R16.1 J2.1 J4.1"),
        ("TP3.1", "C6.2 C7.2 C13.2 C14.2 C15.2 C17.2 C18.2 C19.2 C20.2 C21.2 C22.2 "
                  "U6.2 U7.2 U8.3 U9.3 U10.2 U10.3 U11.2 R10.2 R14.2 R15.2 R19.2 R21.2 "
                  "J5.3 J5.7 J5.9 J6.2 SW1.2"),
    ):
        missing = set(members.split()) - nets.get(rail_pin, set())
        if missing:
            raise ValueError(f"Missing on {rail_pin}: {' '.join(sorted(missing))}")
    if nets["U1.6"] == nets["TP3.1"]:
        raise ValueError("The regulated rail is shorted to ground")

    for ref in ("R11", "R12", "R13"):
        if parts[ref].findtext("value") != "0 R" or parts[ref].find("property[@name='dnp']") is not None:
            raise ValueError(f"Default assembly requires a fitted zero-ohm link at {ref}")
    expected_dnp = {"C18", "J6", "R18"}
    actual_dnp = {ref for ref, part in parts.items() if part.find("property[@name='dnp']") is not None}
    if actual_dnp != expected_dnp:
        raise ValueError(f"Unexpected default DNP population: {sorted(actual_dnp)}")
    feedback_values = {
        "J5": "3502-R1 socket",
        "U6": "TPS7A0230PDBVR", "U7": "SN74AUP2G17DCKR",
        "U9": "SN74AUP1G08DBVR", "U10": "TS5A3159DBVR", "U11": "74AUP1G175GW,125",
        "R10": "10 k", "R14": "1 M", "R15": "1 M", "R16": "100 k", "R17": "22 k",
        "R18": "1 k", "R19": "1 M", "R20": "18.2 R", "R21": "10 k",
        "C13": "2.2 uF", "C14": "100 nF", "C20": "100 nF", "C21": "2.2 uF", "C22": "100 nF",
    }
    for ref, value in feedback_values.items():
        if parts[ref].findtext("value") != value:
            raise ValueError(f"Expected {value} at {ref}")

    print(f"PASS: {len(parts)} components, {len(actual_dnp)} DNP. Meter, clock, 3502-R1 interface, "
          "haptic clear/arm paths, dock and probes verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("netlist", type=Path, help="KiCad XML schematic netlist")
    check_netlist(parser.parse_args().netlist)
