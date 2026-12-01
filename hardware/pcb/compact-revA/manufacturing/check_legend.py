"""Check finished legend ink against exposed metal, readable text and installed bodies."""
import math

import pcbnew as k
from gerbonara.graphic_objects import Flash
from gerbonara.utils import MM
from shapely import STRtree, get_parts, union_all
from shapely.geometry import Point, Polygon, box

from assembly_drawing import draw_legend_proof
from cam_geometry import cam_xy, composited_image, film_shape, require


def text_polygon(board, text):
    polygons = k.SHAPE_POLY_SET()
    text.TransformTextToPolySet(polygons, 0, 1000, k.ERROR_INSIDE)

    def coords(chain):
        return [cam_xy(board, v) for v in chain.CPoints()]

    return union_all([Polygon(coords(polygons.Outline(i)),
                              [coords(polygons.Hole(i, j)) for j in range(polygons.HoleCount(i))])
                      for i in range(polygons.OutlineCount())])


def check_text(board, layer, tree):
    texts = list(board.GetDrawings())
    for fp in board.GetFootprints():
        texts.extend(fp.GetFields())
        texts.extend(fp.GraphicalItems())
    labels = {}
    for text in texts:
        if not isinstance(text, k.PCB_TEXT) or text.GetLayer() != layer or not text.IsVisible():
            continue
        label = text.GetShownText(False)
        require(text.IsMirrored() == (layer == k.B_SilkS), f"Legend reads backwards on the assembly face: {label}")
        expected = text_polygon(board, text)
        indices = tree.query(expected, predicate="intersects")
        printed = union_all(tree.geometries.take(indices))
        # Polygons from KiCad's stroke font and the Gerber arc tessellation can
        # differ by microns. Check the interiors and every disconnected stroke.
        require(not printed.is_empty and printed.buffer(.004).covers(expected)
                and expected.buffer(.004).covers(printed), f"Clipped, merged or missing legend: {label}")
        require(abs(text.GetDrawRotation().AsDegrees()) % 180 == 0, f"Review rotated text height: {label}")
        height = printed.bounds[3] - printed.bounds[1]
        require(height >= 1.0, f"{label} prints only {height:.3f} mm high")
        labels[label] = printed
    require(labels, "Missing printed labels")
    return labels


def body_envelopes(board, bottom):
    bodies = []
    for fp in board.GetFootprints():
        if fp.IsFlipped() != bottom or fp.GetReference().startswith(("KiKit_", "TP", "H", "M")):
            continue
        # The optional J6 header has a pin-1 mark even on an unpopulated site.
        if fp.IsDNP() and fp.GetReference() != "J6":
            continue
        bounds = [g.GetBoundingBox() for g in fp.GraphicalItems() if isinstance(g, k.PCB_SHAPE)
                  and g.GetLayer() == (k.B_Fab if bottom else k.F_Fab)]
        require(bounds, f"Missing body outline for {fp.GetReference()}")
        xy1 = k.VECTOR2I(min(bb.GetLeft() for bb in bounds), max(bb.GetBottom() for bb in bounds))
        xy2 = k.VECTOR2I(max(bb.GetRight() for bb in bounds), min(bb.GetTop() for bb in bounds))
        bodies.append(box(*cam_xy(board, xy1), *cam_xy(board, xy2)))
    return union_all(bodies)


def mark_clearances(name, ink, mask, metal, pad_copper, bodies):
    distances = {"to_exposed_metal_mm": ink.distance(metal), "to_any_pad_mm": ink.distance(pad_copper),
                 "to_mask_opening_mm": ink.distance(mask)}
    require(min(distances.values()) >= .30, f"{name} approaches a land or mask opening")
    require(ink.disjoint(bodies), f"{name} is covered by a component body")
    distances["to_body_mm"] = ink.distance(bodies)
    return {key: round(value, 4) for key, value in distances.items()}


def check_pin_one(board, fp, tree, mask, metal, pad_copper, pads, bodies):
    ref = fp.GetReference()
    connector = ref.startswith("J")
    layer = k.B_SilkS if fp.IsFlipped() else k.F_SilkS
    shape = k.SHAPE_T_POLY if connector else k.SHAPE_T_CIRCLE
    marks = [g for g in fp.GraphicalItems() if isinstance(g, k.PCB_SHAPE) and g.GetLayer() == layer
             and g.GetShape() == shape and g.IsFilled()]
    require(len(marks) == 1, f"{ref} needs one filled pin-1 mark on the insertion face")
    mark, = marks
    if connector:
        vertices = [cam_xy(board, p) for p in mark.GetPolyShape().Outline(0).CPoints()]
        require(len(vertices) == 3, f"{ref} needs a triangle")
        ideal = Polygon(vertices)
        centre = ideal.centroid
    else:
        centre = Point(*cam_xy(board, mark.GetStart()))
    found = tree.query(centre, predicate="intersects")
    require(len(found) == 1, f"{ref} orientation mark missing from film")
    ink = tree.geometries[found[0]]
    pin = pads["1"]
    require(ink.distance(pin) < 2 and all(centre.distance(pin.centroid) < centre.distance(p.centroid)
            for n, p in pads.items() if n != "1"), f"{ref} mark does not identify etched land 1")
    if connector:
        printed = ideal.buffer(mark.GetWidth()/2e6)
        require(printed.buffer(.003).covers(ink) and ink.buffer(.003).covers(printed),
                f"{ref} triangle clipped or merged")
        widths = []
        for i, (x, y) in enumerate(vertices):
            x0, y0 = vertices[i-1]
            length = math.hypot(x-x0, y-y0)
            projections = [(px*(y-y0) - py*(x-x0))/length for px, py in ink.exterior.coords]
            widths.append(max(projections) - min(projections))
        altitude = min(widths)
        require(altitude >= 1.0, f"{ref} printed pin-1 triangle is undersize")
        direction = (pin.centroid.x - centre.x, pin.centroid.y - centre.y)
        alignment = max(((x-centre.x)*direction[0] + (y-centre.y)*direction[1]) /
                        (math.dist((x,y), centre.coords[0])*math.hypot(*direction)) for x,y in vertices)
        require(alignment > .98, f"{ref} triangle must point to pin 1")
        require(ink.distance(pin) <= ink.distance(pad_copper) + .001,
                f"{ref} triangle is closer to another etched land than to pin 1")
        size = {"printed_triangle_min_altitude_mm": round(altitude, 3)}
    else:
        diameter = 1.0 if ref in {"U1", "U3", "U4", "U5"} else .85
        require(ink.covers(centre.buffer(diameter/2-.003)) and centre.buffer(diameter/2+.003).covers(ink),
                f"{ref} needs an isolated {diameter:.2f} mm solid pin-1 dot")
        size = {"printed_dot_diameter_mm": round(ink.bounds[2] - ink.bounds[0], 3)}
    return {**size, "to_pin_1_mm": round(ink.distance(pin), 4),
            **mark_clearances(ref, ink, mask, metal, pad_copper, bodies)}


def check_legend(films, copper, board, substrate, holes, npth, proof):
    results, views = {}, []
    for side, bottom in (("F", False), ("B", True)):
        ink = composited_image(films[side+"_Silkscreen"])
        mask = composited_image(films[side+"_Mask"])
        exposed = copper[side+"_Cu"].intersection(mask).difference(holes)
        gap = exposed.distance(ink)
        require(gap >= .15, f"{side} legend to exposed metal: {gap:.4f} mm (minimum 0.15)")
        tree = STRtree(get_parts(ink))
        layer = k.B_SilkS if bottom else k.F_SilkS
        bodies = body_envelopes(board, bottom)
        refs = ["J3", "J4", "J6"] if bottom else ["J1", "J2", "J5", "JP1", *(f"U{i}" for i in range(1, 12))]
        inspect = (["J5", *(f"TP{i}" for i in range(1, 12))] if bottom else ["R12", "R13", "J2"])
        pins = {r: {} for r in refs + inspect}
        lands = []
        for obj in films[side+"_Cu"].objects:
            if not isinstance(obj, Flash):
                continue
            contact = obj.attrs.get(".P", ())
            if len(contact) >= 2 and contact[1]:
                land = union_all([film_shape(p) for p in obj.to_primitives(MM)])
                lands.append(land)
                if contact[0] in pins:
                    pins[contact[0]][contact[1]] = land
        pad_copper = union_all(lands)
        marks = {r: check_pin_one(board, board.FindFootprintByReference(r), tree, mask, exposed, pad_copper, pins[r], bodies)
                 for r in refs}
        selected_lands = (["J5.8", *(f"TP{i}.1" for i in range(1, 12))] if bottom else
                          ["R12.1", "R12.2", "R13.1", "R13.2", "J2.1"])
        gaps = {}
        for name in selected_lands:
            ref, number = name.split(".")
            surface = pins[ref][number].intersection(exposed)
            require(not surface.is_empty, f"Missing exposed land {name}")
            gaps[name] = round(surface.distance(ink), 4)
        labels = check_text(board, layer, tree)
        heights = {name: round(shape.bounds[3] - shape.bounds[1], 3) for name, shape in sorted(labels.items())}
        results[side] = {"minimum_ink_to_exposed_metal_mm": round(gap, 4), "pin_1": marks,
                         "land_to_nearest_ink_mm": gaps, "printed_label_heights_mm": heights}
        if not bottom:
            polarity = {}
            for label, number, other in (("+", "1", "2"), ("0V", "2", "1")):
                require(label in labels, f"Missing J1 polarity label {label}")
                marking = labels[label]
                distance = marking.distance(pins["J1"][number])
                require(distance < min(2, marking.distance(pins["J1"][other])), f"J1 {label} identifies the wrong land")
                polarity[label] = {"pin": number, "to_labelled_pin_mm": round(distance, 4),
                                   **mark_clearances("J1 " + label, marking, mask, exposed, pad_copper, bodies)}
            results[side]["J1_polarity"] = polarity
        if proof:
            views.append((exposed, npth.union(holes.intersection(mask)), ink))
    if proof:
        draw_legend_proof(proof, substrate, views)
    return results
