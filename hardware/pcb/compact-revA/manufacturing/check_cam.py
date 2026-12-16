"""Read the plotted panel films and drills back in their common, top-view mm datum."""
import csv
import math
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import pcbnew as k
from gerbonara import ExcellonFile, GerberFile
from gerbonara.graphic_objects import Arc, Flash, Line, Region
from gerbonara.utils import MM
from shapely import STRtree, get_parts, polygonize_full, union_all
from shapely.affinity import rotate, translate
from shapely.geometry import LineString, Point, Polygon, box

from cam_geometry import cam_xy, composited_image, film_shape, positive_image, require
from check_legend import check_legend

FILMS = {"F_Cu": "gtl", "In1_Cu": "g1", "In2_Cu": "g2", "B_Cu": "gbl",
         "F_Mask": "gts", "B_Mask": "gbs", "F_Silkscreen": "gto", "B_Silkscreen": "gbo",
         "F_Paste": "gtp", "Edge_Cuts": "gm1"}
CATALOG_AXIS_DEGREES = {"E": 0, "N": 90, "W": 180, "S": 270}
U4_FOIL_MM = .10


def pad_key(ref, x, y):
    return ref, round(x, 5), round(y, 5)


def local_area(board, ref, bounds):
    fp = board.FindFootprintByReference(ref)
    require(not fp.IsFlipped(), f"{ref} requires a top-side footprint")
    shape = rotate(box(*bounds), fp.GetOrientationDegrees(), origin=(0, 0))
    return translate(shape, *cam_xy(board, fp.GetPosition()))


def copper_connectivity(films, copper, pth, all_holes, netlist, plane_regions):
    # Split each etched layer at real drills, then join only by plated barrels.
    # The schematic and Gerber net attributes label the result after extraction.
    islands = {}
    trees = {}
    parents = {}
    for layer, image in copper.items():
        metal = image.difference(all_holes)
        islands[layer] = list(metal.geoms) if metal.geom_type == "MultiPolygon" else [metal]
        trees[layer] = STRtree(islands[layer])
        parents.update({(layer, i): (layer, i) for i in range(len(islands[layer]))})

    def root(node):
        while parents[node] != node:
            parents[node] = parents[parents[node]]
            node = parents[node]
        return node

    barrels = {}
    for x, y, diameter in pth:
        # Include a few microns of annulus to tolerate arc faceting and the
        # rounding of Excellon coordinates to 0.001 mm.
        ring = Point(x, y).buffer(diameter / 2 + .003, quad_segs=32).boundary
        nodes = [(layer, i) for layer, tree in trees.items()
                 for i in tree.query(ring, predicate="intersects")]
        require(nodes, f"Plated hole lacks an annulus at {(x, y)}")
        for node in nodes[1:]:
            parents[root(node)] = root(nodes[0])
        barrels[(x, y)] = nodes[0]

    expected = {(n.get("ref"), n.get("pin")): net.get("name")
                for net in ElementTree.parse(netlist).findall("./nets/net")
                for n in net.findall("node")}
    seen = set()
    by_net = defaultdict(set)
    by_island = defaultdict(set)
    for layer in ("F_Cu", "B_Cu"):
        for flash in films[layer].objects:
            if not isinstance(flash, Flash):
                continue
            pin = flash.attrs.get(".P", ())
            if len(pin) < 2 or not pin[1]:
                continue
            terminal = pin[:2]
            net = expected[terminal]
            plotted = flash.attrs.get(".N", ())
            require(len(plotted) == 1 and plotted[0].replace("{slash}", "/") == net,
                    f"Gerber net mismatch at {terminal}")
            seen.add(terminal)
            point = Point(flash.x, flash.y)
            ids = trees[layer].query(point, predicate="intersects")
            if len(ids) == 1:
                node = (layer, ids[0])
            else:
                near = [n for pos, n in barrels.items() if math.dist(pos, point.coords[0]) < .00072]
                require(len(near) == 1, f"Missing physical land at {terminal}")
                node = near[0]
            by_net[net].add(root(node))
            by_island[root(node)].add(net)
    require(seen == set(expected), f"Missing plotted schematic pins: {set(expected) - seen}")
    for net, nodes in by_net.items():
        # J1's two unconnected mechanical tabs share the schematic pin name MP.
        require(len(nodes) == 1 or net == "unconnected-(J1-MOUNT-PadMP)", f"CAM open on {net}")
    for nets in by_island.values():
        require(len(nets) == 1, f"CAM short between {sorted(nets)}")
    for layer, net in (("In1_Cu", "GND"), ("In2_Cu", "+3V3")):
        for region in plane_regions[layer]:
            point = region.difference(all_holes).representative_point()
            ids = trees[layer].query(point, predicate="intersects")
            require(len(ids) == 1 and root((layer, ids[0])) in by_net[net],
                    f"{layer} fill is disconnected from {net}")
    return len(expected), len(by_net)


def check_stencil_and_positions(films, board, cpl):
    apertures = Counter()
    for obj in films["F_Paste"].objects:
        require(isinstance(obj, Flash), "Unexpected undimensioned stencil region")
        ref, = obj.attrs[".C"]
        apertures[pad_key(ref, obj.x, obj.y)] += 1
        if ref == "U4":
            (x0, y0), (x1, y1) = obj.bounding_box(MM)
            require(sorted([round(x1 - x0, 3), round(y1 - y0, 3)]) == [.25, .30],
                    "BMA400 stencil aperture disagrees with Bosch section 8.3")
    expected = Counter()
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            require(not pad.IsOnLayer(k.B_Paste), "Unexpected bottom stencil land")
            if pad.IsOnLayer(k.F_Paste) and not fp.IsDNP():
                expected[pad_key(fp.GetReference(), *cam_xy(board, pad.GetPosition()))] += 1
    require(apertures == expected, "Top stencil differs from the populated footprint apertures")
    with cpl.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    dip = {"J3", "J4", "J5", "JP1"}
    fitted = {ref for ref, _, _ in apertures} | dip
    require(Counter(row["Designator"] for row in rows) == Counter(sorted(fitted)), "CPL population")
    with cpl.with_name("SMT-BOM.csv").open(encoding="utf-8-sig", newline="") as stream:
        parts = {}
        for part in csv.DictReader(stream):
            refs = part["Designator"].split(",")
            require(len(refs) == int(part["Quantity"]), "BOM group quantity")
            for ref in refs:
                require(ref not in parts, f"Duplicate BOM designator {ref}")
                parts[ref] = part
    require(parts.keys() == fitted, "BOM population differs from stencil and DIP list")
    for ref, code in (("U3", "C5118826"), ("U4", "C437655"), ("U9", "C139409")):
        require(parts[ref]["LCSC Part #"] == code, f"{ref} catalog mismatch")
    with Path(__file__).with_name("assembly-parts.csv").open(encoding="utf-8-sig", newline="") as stream:
        sources = {ref: part for part in csv.DictReader(stream) for ref in part["Designators"].split()}
    for row in rows:
        ref = row["Designator"]
        source = sources[ref]
        require(source["Catalog ID"] == parts[ref]["LCSC Part #"], f"{ref} production catalog ID")
        require(row["Comment"] == parts[ref]["Comment"], f"{ref} BOM/CPL MPN mismatch")
        require(row["Layer"] == ("Bottom" if ref in ("J3", "J4") else "Top"), f"{ref} insertion face")
        face = "B_Cu" if row["Layer"] == "Bottom" else "F_Cu"
        contacts = defaultdict(list)
        for obj in films[face].objects:
            if isinstance(obj, Flash) and obj.attrs.get(".P", ())[:1] == (ref,):
                contacts[obj.attrs[".P"][1]].append((obj.x, obj.y))
        target = (float(row["Pad X"]), float(row["Pad Y"]))
        require(any(math.dist(target, p) < .0001 for p in contacts["1"]), f"{ref} CPL pin 1 misses the copper")
        fp = board.FindFootprintByReference(ref)
        catalog_axis = source["Catalog pin 1 to 2"]
        require(catalog_axis in CATALOG_AXIS_DEGREES or (not catalog_axis and not ref.startswith("U") and ref != "J1"),
                f"Missing indexed package orientation for {ref}")
        if catalog_axis:
            first, = contacts["1"]
            second, = contacts["2"]
            delta = (second[0] - first[0], second[1] - first[1])
            length = math.hypot(*delta)
            bearing = math.radians(CATALOG_AXIS_DEGREES[catalog_axis] + float(row["Rotation"]))
            require(length > 0 and math.dist(delta, (length * math.cos(bearing), length * math.sin(bearing))) < .001,
                    f"{ref} catalog zero and CPL Rotation do not match the etched pin order")
        else:
            require(abs(math.remainder(float(row["Rotation"]) - fp.GetOrientationDegrees(), 360)) < .001,
                    f"{ref} drawing orientation")
        angle = math.radians(fp.GetOrientationDegrees())
        ox, oy = float(row["Ref X"]), float(row["Ref Y"])
        def place(x, y):
            return ox + x*math.cos(angle) - y*math.sin(angle), oy + x*math.sin(angle) + y*math.cos(angle)
        if ref == "SW1":
            require(math.dist(target, place(2.05, .80)) < .0001, "Use KMR2 terminal 1 for CPL Pad X/Y")
        for pad in fp.Pads():
            if not pad.GetNumber():
                continue
            # KiCad returns local pad coordinates with the mounting-face flip
            # already applied. The production coordinate frame always looks down.
            v = pad.GetFPRelativePosition()
            pos = place(v.x / 1e6, -v.y / 1e6)
            require(any(math.dist(pos, p) < .0001 for p in contacts[pad.GetNumber()]),
                    f"{ref}.{pad.GetNumber()} disagrees with the editable footprint and CPL reference centre")
        xs, ys = zip(*(p for group in contacts.values() for p in group))
        mid = ((max(xs)+min(xs))/2, (max(ys)+min(ys))/2)
        # The JST side-entry housing and the Raytac antenna extend beyond the
        # contact array. The remaining packages are centred on their land arrays.
        if ref == "J1":
            mid = place(0, -.60)
        elif ref == "U3":
            require(set(contacts) == {str(n) for n in range(1, 62)} and all(len(v) == 1 for v in contacts.values()),
                    "Populated Raytac module requires all 61 etched lands")
            mid = place(0, 0)
        require(math.dist(mid, (float(row["Mid X"]), float(row["Mid Y"]))) < .0001,
                f"{ref} CPL body centre misses the package")
    angles = {row["Designator"]: float(row["Rotation"]) for row in rows
              if sources[row["Designator"]]["Catalog pin 1 to 2"]}
    return sum(apertures.values()), angles


def panel_marks(films, copper, drills):
    marks = {(4.5, 4.5), (4.5, 67.5), (69.5, 67.5)}
    for side in ("F", "B"):
        mask = films[side + "_Mask"]
        legend = films[side + "_Silkscreen"]
        require(all(o.aperture.diameter >= .15 for o in legend.objects if isinstance(o, (Line, Arc))),
                f"Fine strokes on {side} production legend")
        openings = {(o.x, o.y): o for o in mask.objects if isinstance(o, Flash)}
        for pos in marks:
            point = Point(*pos)
            disk = point.buffer(.5, quad_segs=32)
            actual = copper[side + "_Cu"].intersection(point.buffer(3))
            require(actual.symmetric_difference(disk).area < .001, f"Fiducial copper or 3 mm clearance at {pos}")
            opening = openings[pos]
            require(opening.aperture.diameter == 2 and all(
                    q == pos or math.dist(pos, q) > 3 for q in openings), f"Fiducial mask at {pos}")
            for obj in legend.objects:
                if obj.polarity_dark:
                    (x0, y0), (x1, y1) = obj.bounding_box(MM)
                    require(box(x0, y0, x1, y1).distance(point) >= 3, f"Legend near fiducial at {pos}")
    tooling = {(x, y) for x, y, d in drills["NPTH"] if d == 2}
    require(tooling == {(11, 4), (11, 68), (58, 4), (63, 68)}, "Keyed tooling bore pattern")


def check_print_details(films, board):
    def flashed(obj):
        return union_all([film_shape(p) for p in obj.to_primitives(MM)])

    ep, = [flashed(o) for o in films["F_Cu"].objects if isinstance(o, Flash)
           and o.attrs.get(".P", ())[:2] == ("U1", "11")]
    windows = [flashed(o) for o in films["F_Paste"].objects if isinstance(o, Flash)
               and o.attrs.get(".C") == ("U1",) and ep.covers(Point(o.x, o.y))]
    require(len(windows) == 2 and all(ep.covers(w) for w in windows), "U1 exposed-pad stencil windows")
    for window in windows:
        x0, y0, x1, y1 = window.bounds
        require(sorted((round(x1-x0, 4), round(y1-y0, 4))) == [.80, 1.00], "U1 stencil window dimensions")
        rounded = box(x0+.10, y0+.10, x1-.10, y1-.10).buffer(.10, quad_segs=32)
        require(rounded.symmetric_difference(window).area < .00002, "U1 stencil window corner radius")
    bridge = windows[0].distance(windows[1])
    coverage = union_all(windows).area / ep.area
    require(abs(bridge-.30) < .0001 and .60 <= coverage <= .70, "U1 stencil bridge or coverage")
    sensor_windows = [flashed(o) for o in films["F_Paste"].objects if isinstance(o, Flash)
                      and o.attrs.get(".C") == ("U4",)]
    require(len(sensor_windows) == 12, "U4 needs twelve stencil apertures")
    ratio = min(w.area / (w.length * U4_FOIL_MM) for w in sensor_windows)
    require(ratio > .66, "U4 stencil release area ratio at the specified local foil thickness")

    sensor_lands = [flashed(o) for o in films["F_Cu"].objects if isinstance(o, Flash)
                    and o.attrs.get(".P", ())[:1] == ("U4",)]
    require(len(sensor_lands) == 12, "U4 needs twelve copper lands")
    top_mask = composited_image(films["F_Mask"])
    mask_tree = STRtree(get_parts(top_mask))
    openings = []
    for land in sensor_lands:
        x0, y0, x1, y1 = land.bounds
        require(sorted((round(x1-x0, 4), round(y1-y0, 4))) == [.30, .35]
                and abs(land.area-.30*.35) < .00001, "U4 copper land size")
        indices = mask_tree.query(land.centroid, predicate="intersects")
        require(len(indices) == 1, "Missing U4 mask opening")
        opening = mask_tree.geometries[indices[0]]
        # The 50 µm radial expansion rounds the four mask corners.
        require(opening.symmetric_difference(land.buffer(.05, quad_segs=32)).area < .00001,
                "U4 needs a centred 0.40 x 0.45 mm NSMD opening")
        openings.append(opening)
    web = min(a.distance(b) for a, b in combinations(openings, 2))
    require(abs(web-.100) < .00001, "U4 nominal solder-mask web")

    # Reconstruct the final legend after mask subtraction inside the pin-1 mark window.
    centre = local_area(board, "U4", (-1.81, -1.71, -1.79, -1.69)).centroid
    roi = centre.buffer(.57)
    ink = Polygon()
    for obj in films["F_Silkscreen"].objects:
        if not box(*obj.bounding_box(MM)[0], *obj.bounding_box(MM)[1]).intersects(roi):
            continue
        for primitive in obj.to_primitives(MM):
            shape = film_shape(primitive).intersection(roi)
            ink = ink.union(shape) if primitive.polarity_dark else ink.difference(shape)
    require(ink.covers(centre.buffer(.495)) and centre.buffer(.505).covers(ink),
            "U4 pin-1 dot must print fully at diameter 1.00 mm")
    nearby = [flashed(o) for o in films["F_Mask"].objects if isinstance(o, Flash)
              and centre.distance(Point(o.x, o.y)) < 4]
    mask_gap = ink.distance(union_all(nearby))
    require(mask_gap >= .30, "U4 pin-1 dot approaches a mask opening")
    return {"U1_EP_window_count": len(windows), "U1_EP_coverage_percent": round(coverage * 100, 2),
            "U1_EP_bridge_mm": round(bridge, 3), "U4_max_local_foil_mm": U4_FOIL_MM,
            "U4_NSMD_openings_checked": len(openings), "U4_minimum_mask_web_mm": round(web, 4),
            "U4_aperture_area_ratio_at_max_foil": round(ratio, 3),
            "U4_pin1_dot_mm": round(ink.bounds[2] - ink.bounds[0], 3),
            "U4_pin1_dot_to_mask_opening_mm": round(mask_gap, 3)}


def top_route_lengths(films):
    lengths = dict.fromkeys(("Net-(U1-LX1)", "Net-(U1-LX2)", "/Radio/LF_X1", "/Radio/LF_X2",
                             "Net-(C6-Pad1)", "Net-(C7-Pad1)"), 0.0)
    for layer in ("F_Cu", "In1_Cu", "In2_Cu", "B_Cu"):
        for obj in films[layer].objects:
            if not isinstance(obj, (Flash, Line, Arc)):
                continue
            nets = obj.attrs.get(".N", ())
            if len(nets) == 1 and nets[0] in lengths:
                require(layer == "F_Cu", f"{nets[0]} leaves the component layer")
                if isinstance(obj, (Line, Arc)):
                    lengths[nets[0]] += obj.curve_length(MM)
    require(all(v > 0 for v in lengths.values()), "Missing LX or crystal track")
    return {net: round(length, 3) for net, length in lengths.items()}


def check_cam(archive, board, netlist, cpl, legend_proof=None):
    prefix = "compact-revA-panel-"
    with ZipFile(archive) as z:
        require(z.testzip() is None, "Corrupt fabrication archive")
        films = {}
        for name, ext in FILMS.items():
            text = z.read(f"{prefix}{name}.{ext}").decode()
            require("%TF." not in text and "%TA." not in text and "%TO." not in text,
                    f"{name} contains X2 commands in a domestic RS-274X job")
            # KiCad writes optional attributes as inert comments in RS-274X.
            # Expose these labels to Gerbonara without altering any image command.
            annotated = "\n".join("%" + line[8:] + "%" if line.startswith("G04 #@! T") else line
                                  for line in text.splitlines())
            films[name] = GerberFile.from_string(annotated)
        drills = {}
        for kind in ("PTH", "NPTH"):
            data = z.read(f"{prefix}{kind}.drl").decode()
            parsed = ExcellonFile.from_string(data, plated=(kind == "PTH"))
            drills[kind] = [(o.x, o.y, o.aperture.diameter) for o in parsed.objects]
        require(len(z.namelist()) == len(FILMS) + 2, "Unexpected files in fabrication archive")
    layers = ("F_Cu", "In1_Cu", "In2_Cu", "B_Cu")
    copper, regions = {}, {}
    for level, layer in enumerate(layers, 1):
        require(films[layer].file_attrs[".FileFunction"][:2] == ("Copper", f"L{level}"),
                f"Wrong stack position for {layer}")
        copper[layer], regions[layer] = positive_image(films[layer])
    area = {layer: round(union_all(regions[layer]).area, 3) for layer in layers[1:3]}
    for layer, lid in (("In1_Cu", k.In1_Cu), ("In2_Cu", k.In2_Cu)):
        filled = sum(z.GetFilledPolysList(lid).Area() for z in board.Zones()
                     if not z.GetIsRuleArea() and z.IsOnLayer(lid)) / 1e12
        require(filled > 0 and abs(filled - area[layer]) < .03, f"{layer} missing filled plane")

    antenna = local_area(board, "U3", (-5.25, 3.95, 5.25, 7.75))
    keepout, = [z for z in board.Zones() if z.GetZoneName() == "ANTENNA CLEARANCE"]
    wing = Polygon([cam_xy(board, p) for p in keepout.Outline().COutline(0).CPoints()])
    notch = local_area(board, "U3", (-2.30, 2.75, -.70, 3.95))
    sensor = local_area(board, "U4", (-.45, -.45, .45, .45))
    for layer in layers:
        require(copper[layer].intersection(antenna.union(wing)).area < .000001, f"Copper in U3 antenna on {layer}")
        require(copper[layer].intersection(sensor).area < .000001, f"Copper under the BMA400 centre on {layer}")
    require(copper["F_Cu"].intersection(notch).area < .000001, "Copper in U3 ground exclusion notch")
    sda = [film_shape(p) for obj in films["B_Cu"].objects if isinstance(obj, (Line, Arc))
           and obj.attrs.get(".N") == ("I2C_SDA",) for p in obj.to_primitives(MM)]
    require(sda, "Missing B.Cu SDA route near U4")
    sda_gap = sensor.distance(union_all(sda))
    require(sda_gap >= .15, f"SDA approaches the BMA400 centre: {sda_gap:.3f} mm")
    holes = union_all([Point(x, y).buffer(d / 2, quad_segs=32)
                       for group in drills.values() for x, y, d in group])
    require(not holes.intersects(antenna.union(wing).union(notch).union(sensor)), "Drill inside RF or MEMS keepout")

    edges = [LineString([(line.x1, line.y1), (line.x2, line.y2)]) for line in films["Edge_Cuts"].objects]
    rings, cuts, dangles, invalid = polygonize_full(edges)
    require(all(g.is_empty for g in (cuts, dangles, invalid)), "Open or invalid plotted profile")
    substrate = max(rings.geoms, key=lambda p: p.area)
    require(substrate.bounds == (0, 0, 74, 72) and len(substrate.interiors) == 6,
            "Expected a 74 x 72 mm panel with six routed openings")
    # The released 54 x 52 mm outline has 2 mm corner radii. KiKit flattens
    # those arcs into short route segments for the panel.
    host = box(12, 12, 62, 60).buffer(2, quad_segs=128)
    require(host.difference(substrate).area < .01, "Routed channel cuts into the finished host")
    host_clearance = min(image.distance(host.boundary) for image in copper.values())
    require(host_clearance >= .30, "Copper approaches the final depanelled edge")
    for section, spans in (([(-1, 36), (75, 36)], [8, 54, 8]),
                           ([(20, -1), (20, 73)], [8, 52, 8])):
        pieces = substrate.intersection(LineString(section))
        require([round(p.length, 3) for p in pieces.geoms] == spans, "Host or rail width")
        require(all(abs(a.distance(b) - 2) < .001 for a, b in zip(pieces.geoms, list(pieces.geoms)[1:])),
                "Routed channel width")
    host_boundary = box(10, 10, 64, 62).boundary
    mousebites = [(x, y, d) for x, y, d in drills["NPTH"] if d == .6]
    require(len(mousebites) == 36 and all(host_boundary.distance(Point(x, y)) < .00051
                                          for x, y, _ in mousebites),
            "Mousebites must lie on the finished host profile")
    clearance = min(image.distance(Point(x, y)) - d / 2
                    for x, y, d in mousebites for image in copper.values())
    require(clearance >= .249, f"Insufficient mousebite-to-copper clearance: {clearance} mm")
    j5 = board.FindFootprintByReference("J5")
    vx, vy = cam_xy(board, j5.FindPadByNumber("1").GetPosition())
    mounts = {(round(x, 3), round(y, 3)) for x, y, d in drills["NPTH"] if d == 3}
    require(mounts == {(round(vx + dx, 3), round(vy + dy, 3))
                       for dx in (-33.46, -.46) for dy in (6.84, -27.16)}, "Display mounting holes")
    for ref, count, diameter in (("J3", 3, .89), ("J4", 7, .89), ("J5", 9, 1.04), ("JP1", 2, 1.02)):
        fp = board.FindFootprintByReference(ref)
        positions = [cam_xy(board, p.GetPosition()) for p in fp.Pads()]
        require(len(positions) == count and all(any(d == diameter and math.dist((x, y), pos) < .00072
                    for x, y, d in drills["PTH"]) for pos in positions), f"{ref} Samtec finished bores")
    terminals, nets = copper_connectivity(films, copper, drills["PTH"], holes, netlist, regions)
    panel_marks(films, copper, drills)
    paste_count, catalog_angles = check_stencil_and_positions(films, board, cpl)
    npth = union_all([Point(x, y).buffer(d / 2, quad_segs=32) for x, y, d in drills["NPTH"]])
    return {"inner_fill_mm2": area, "schematic_pins_on_copper": terminals, "nets_checked": nets,
            "top_only_track_lengths_mm": top_route_lengths(films),
            "plated_drills": len(drills["PTH"]), "nonplated_drills": len(drills["NPTH"]),
            "mousebite_to_copper_mm": round(clearance, 3), "host_edge_to_copper_mm": round(host_clearance, 3),
            "BMA400_bottom_SDA_to_centre_mm": round(sda_gap, 3), "BMA400_clear_copper_layers": list(layers),
            "top_paste_apertures": paste_count, "catalog_CPL_angles_deg": catalog_angles,
            "stencil_and_legend": check_print_details(films, board),
            "finished_legend": check_legend(films, copper, board, substrate, holes, npth, legend_proof)}


if __name__ == "__main__":
    import argparse
    import json
    import subprocess
    import tempfile

    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", nargs="?", type=Path, default=here / "jlc-cn")
    release = parser.parse_args().release.resolve()
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        with ZipFile(release / "Panel-KiCad.zip") as z:
            for suffix in ("kicad_pcb", "kicad_pro"):
                name = f"compact-revA-panel.{suffix}"
                (work / name).write_bytes(z.read(name))
        panel = k.LoadBoard(str(work / "compact-revA-panel.kicad_pcb"))
        xml = work / "unit.xml"
        subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml",
                        "-o", str(xml), str(here.parent / "compact-revA.kicad_sch")], check=True)
        print(json.dumps(check_cam(release / "PCB-Gerber.zip", panel, xml, release / "SMT-CPL.csv"), indent=2))
