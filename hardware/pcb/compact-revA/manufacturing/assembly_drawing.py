"""Draw the board faces, assembly datums and 1:1 mechanical check from the KiCad files."""
from pathlib import Path

import pcbnew as k
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from shapely import STRtree
from shapely.geometry import LineString, box
from shapely.ops import nearest_points


def draw_legend_proof(destination, substrate, views):
    """Plot the two composited production faces in millimetres at 100% PDF scale."""
    c = canvas.Canvas(str(destination), pagesize=A4, invariant=True)
    c.setTitle("PocketPet compact-revA | 1:1 legend proof")
    c.setAuthor("PocketPet")
    c.setFont("Helvetica-Bold", 16)
    c.drawString(18*mm, 260*mm, "PocketPet compact-revA legend")
    c.setFont("Helvetica", 10)
    c.drawString(18*mm, 250*mm, "Print at actual size. Measure the 50 mm bar before checking the white ink and exposed lands.")
    for i, (exposed, open_bores, ink) in enumerate(views):
        left = (18 + 98*i)*mm
        c.drawString(left, 217*mm, ("Top / component side", "Bottom / insertion side")[i])
        c.saveState()
        c.translate(left + i*74*mm, 135*mm)
        c.scale(-mm if i else mm, mm)
        for geometry, color in ((substrate, "#185142"), (exposed, "#d5ad63"), (open_bores, "#102b28"),
                                (ink, "#ffffff")):
            c.setFillColor(HexColor(color))
            path = c.beginPath()
            parts = geometry.geoms if geometry.geom_type == "MultiPolygon" else [geometry]
            for part in parts:
                for ring in (part.exterior, *part.interiors):
                    points = list(ring.coords)
                    path.moveTo(*points[0])
                    for p in points[1:]:
                        path.lineTo(*p)
                    path.close()
            c.drawPath(path, fill=1, stroke=0, fillMode=0)
        c.restoreState()
    c.line(18*mm, 114*mm, 68*mm, 114*mm)
    for x in (18, 68):
        c.line(x*mm, 113*mm, x*mm, 115*mm)
    c.drawString(18*mm, 108*mm, "50 mm")
    c.drawString(18*mm, 92*mm, "J1, J2, J5 and JP1 mount on top. J3 and J4 enter from the bottom. Leave J6 empty.")
    c.drawString(18*mm, 85*mm, "Triangles point to connector land 1. Solid dots identify pin 1 on U1 through U11.")
    c.showPage()
    c.save()


def outline(board):
    poly = k.SHAPE_POLY_SET()
    if not board.GetBoardPolygonOutlines(poly) or poly.OutlineCount() != 1:
        raise ValueError("Expected one connected substrate with a closed outer profile")
    return poly


def xy(point):
    return point.x / 1e6, point.y / 1e6


def chain(line):
    return [xy(p) for p in line.CPoints()]


def pin_one(fp):
    # The KMR2 model uses number 1 for both ends of the first contact.
    # The manufacturer's NG top view places terminal 1 at the upper right.
    return max((p for p in fp.Pads() if p.GetNumber() == "1"),
               key=lambda p: p.GetFPRelativePosition().x, default=None)


def polygon(c, points, project, fill=False, stroke=True):
    points = [project(*p) for p in points]
    if not points:
        return
    path = c.beginPath()
    path.moveTo(*points[0])
    for pt in points[1:]:
        path.lineTo(*pt)
    path.close()
    c.drawPath(path, stroke=stroke, fill=fill)


def geometry(c, graphic, project, scale):
    shape = graphic.GetShape()
    start = project(*xy(graphic.GetStart()))
    end = project(*xy(graphic.GetEnd()))
    if shape == k.SHAPE_T_SEGMENT:
        c.line(*start, *end)
    elif shape == k.SHAPE_T_RECT:
        c.rect(min(start[0],end[0]),min(start[1],end[1]),abs(end[0]-start[0]),abs(end[1]-start[1]))
    elif shape == k.SHAPE_T_CIRCLE:
        center = project(*xy(graphic.GetCenter()))
        c.circle(*center,graphic.GetRadius()/1e6*scale)
    elif shape == k.SHAPE_T_POLY and graphic.GetPolyShape().OutlineCount():
        polygon(c,chain(graphic.GetPolyShape().Outline(0)),project)
    elif shape == k.SHAPE_T_ARC:
        curve = k.SHAPE_ARC(graphic.GetStart(), graphic.GetArcMid(), graphic.GetEnd(), 0)
        arc = curve.ConvertToPolyline(k.FromMM(.01))
        points = [project(*xy(p)) for p in arc.CPoints()]
        for a, b in zip(points, points[1:]):
            c.line(*a, *b)


def draw_labels(c, bodies, names, view):
    """Place labels next to the physical part, keeping leaders clear of other parts."""
    refs = sorted(bodies)
    tree = STRtree([bodies[ref] for ref in refs])
    occupied = []
    c.setFont("Helvetica-Bold", 7)
    for ref in sorted(names, key=lambda r: (-len(tree.query(bodies[r].buffer(14))), r)):
        body = bodies[ref]
        x0, y0, x1, y1 = body.bounds
        cx, cy = body.centroid.coords[0]
        label = names[ref]
        w = c.stringWidth(label, "Helvetica-Bold", 7) / 2 + 1
        h = 4.5
        poses = []
        for gap in (3, 7, 13, 21, 32):
            for offset in (0, -8, 8, -17, 17, -26, 26):
                poses.extend([(gap + abs(offset), x1 + gap + w, cy + offset),
                              (gap + abs(offset), x0 - gap - w, cy + offset),
                              (gap + abs(offset), cx + offset, y1 + gap + h),
                              (gap + abs(offset), cx + offset, y0 - gap - h)])
        for _, x, y in sorted(poses, key=lambda p: p[0]):
            tag = box(x-w, y-h, x+w, y+h)
            if not view.covers(tag) or len(tree.query(tag, predicate="intersects")):
                continue
            if any(tag.intersects(mark) for mark in occupied):
                continue
            a, b = nearest_points(body, tag)
            line = LineString([a, b])
            if any(refs[i] != ref for i in tree.query(line, predicate="intersects")):
                continue
            if any(line.intersects(mark) for mark in occupied):
                continue
            c.setLineWidth(.45)
            c.setStrokeColor(HexColor("#607c74"))
            c.line(a.x, a.y, b.x, b.y)
            c.setFillColor(HexColor("#142e2c"))
            c.drawCentredString(x, y-2.4, label)
            occupied.extend((tag, line))
            break
        else:
            raise ValueError(f"No legible assembly label position for {ref}")


def draw_face(c, board, bottom, left, base, scale, mechanical=False):
    poly = outline(board)
    bb = poly.BBox()
    x0, y0 = xy(bb.GetOrigin())
    x1 = bb.GetRight()/1e6
    y1 = bb.GetBottom()/1e6
    def project(x, y):
        return left+(x1-x if bottom else x-x0)*scale, base+(y1-y)*scale
    c.setStrokeColor(HexColor("#153f48")); c.setLineWidth(.8)
    c.setFillColor(HexColor("#f1f6f5"))
    polygon(c,chain(poly.Outline(0)),project,fill=True)
    copper = k.B_Cu if bottom else k.F_Cu
    fab = k.B_Fab if bottom else k.F_Fab
    c.saveState()
    clip = c.beginPath()
    corners = [project(*p) for p in chain(poly.Outline(0))]
    clip.moveTo(*corners[0])
    for corner in corners[1:]:
        clip.lineTo(*corner)
    clip.close()
    c.clipPath(clip, stroke=0, fill=0)
    for z in board.Zones():
        if z.GetZoneName()=="ANTENNA CLEARANCE":
            c.setFillColor(HexColor("#f9e7ce")); c.setStrokeColor(HexColor("#a06523")); c.setLineWidth(.45)
            polygon(c,chain(z.Outline().Outline(0)),project,fill=True)
    c.restoreState()
    bodies = {}
    labels = {}
    test_names = {t.GetText().split()[0]: t.GetText() for t in board.GetDrawings()
                  if isinstance(t, k.PCB_TEXT) and t.GetText().startswith("TP")}
    pad_one = []
    for fp in board.GetFootprints():
        ref = fp.GetReference()
        bounds = []
        side = fp.IsFlipped() == bottom
        first = pin_one(fp) if side and ref.startswith(("U","J","SW","Y","M","L")) else None
        if mechanical and ref not in ("J1","J2","J5","JP1","SW1","U3") and not ref.startswith("H"):
            continue
        for pad in fp.Pads():
            if not pad.GetLayerSet().Contains(copper):
                continue
            bounds.append(pad.GetBoundingBox())
            if mechanical and ref not in ("J5",) and not ref.startswith("H"):
                continue
            pol = pad.GetEffectivePolygon(copper,k.ERROR_OUTSIDE)
            for idx in range(pol.OutlineCount()):
                c.setFillColor(HexColor("#c0cbc9" if fp.IsDNP() else "#9bada7"))
                polygon(c,chain(pol.Outline(idx)),project,fill=True,stroke=False)
            if pad.HasDrilledHole():
                x,y = project(*xy(pad.GetPosition()))
                dx,dy = xy(pad.GetDrillSize())
                c.setFillColor(HexColor("#ffffff")); c.setStrokeColor(HexColor("#53615d"));c.setLineWidth(.3)
                c.ellipse(x-dx*scale/2,y-dy*scale/2,x+dx*scale/2,y+dy*scale/2,fill=True)
            if first is not None and pad.GetPosition() == first.GetPosition():
                pad_one.append(project(*xy(pad.GetPosition())))
        c.setStrokeColor(HexColor("#7c7870" if fp.IsDNP() else "#536b68"))
        c.setLineWidth(.65 if mechanical else .48)
        if fp.IsDNP(): c.setDash(2,1.5)
        for graphic in fp.GraphicalItems():
            if side and isinstance(graphic,k.PCB_SHAPE) and graphic.GetLayer()==fab:
                geometry(c,graphic,project,scale)
                bounds.append(graphic.GetBoundingBox())
        c.setDash()
        if bounds:
            corners = [project(*pt) for bb in bounds for pt in (
                       (bb.GetLeft()/1e6, bb.GetTop()/1e6), (bb.GetRight()/1e6, bb.GetBottom()/1e6))]
            xs, ys = zip(*corners)
            bodies[ref] = box(min(xs), min(ys), max(xs), max(ys))
        if ref.startswith("H"):
            if mechanical:
                x,y=project(*xy(fp.GetPosition()));c.setStrokeColor(HexColor("#51615e"))
                c.line(x-2.1*scale,y,x+2.1*scale,y);c.line(x,y-2.1*scale,x,y+2.1*scale)
            continue
        if side and not mechanical:
            labels[ref] = test_names.get(ref, ref) + (" DNP" if fp.IsDNP() else "")
    c.setFillColor(HexColor("#9a4c0b"))
    for x,y in pad_one:
        c.circle(x,y,.64 if mechanical else 1.35,stroke=0,fill=1)
    if mechanical:
        j=board.FindFootprintByReference("J5").GetPosition()
        jx,jy=xy(j)
        c.setDash(3,1.8);c.setStrokeColor(HexColor("#427e96"));c.setLineWidth(.6)
        polygon(c,[(jx-36.46,jy-9.84),(jx+2.54,jy-9.84),(jx+2.54,jy+30.16),(jx-36.46,jy+30.16)],project)
        c.setDash()
    else:
        draw_labels(c, bodies, labels, box(left+1, base+1, left+(x1-x0)*scale-1, base+(y1-y0)*scale-1))


def title(c, number, name, subtitle):
    c.setFillColor(HexColor("#31544e"));c.setFont("Helvetica",9)
    c.drawString(43,799,"POCKETPET  /  COMPACT-REVA")
    c.drawRightString(A4[0]-43,799,f"ASSEMBLY   {number} / 3")
    c.setFont("Helvetica-Bold",22);c.setFillColor(HexColor("#142d2b"));c.drawString(42,759,name)
    c.setFont("Helvetica",10);c.drawString(43,737,subtitle)


def notes(c, start, rows):
    y=start
    for head,lines in rows:
        c.setFont("Helvetica-Bold",10);c.setFillColor(HexColor("#1b4540"));c.drawString(43,y,head)
        y-=15;c.setFont("Helvetica",9);c.setFillColor(HexColor("#263733"))
        for line in lines:
            c.drawString(43,y,line);y-=13
        y-=10


def draw_assembly(board,panel,destination,catalog_angles):
    by_angle = {}
    for ref, degrees in catalog_angles.items():
        if ref.startswith("U"):
            by_angle.setdefault(degrees, []).append(ref)
    angle_text = ", ".join(f"{'/'.join(by_angle[degrees])} {degrees:g} deg" for degrees in sorted(by_angle))
    c=canvas.Canvas(str(Path(destination)),pagesize=A4,invariant=True)
    c.setTitle("PocketPet compact-revA | assembly and fit")
    c.setAuthor("PocketPet")
    title(c,1,"Top assembly","Component side, viewed from above. Amber dots mark land 1 on ICs and connectors.")
    draw_face(c,board,False,46,229,9.3)
    notes(c,199,[
        ("Top-side placement",["All surface-mount parts are on this face. J5 is the nine-position LCD socket. Fit JP1 as a header.",
          "Leave C18 and R18 empty. Fit R11, R12, R13, U10 and the 18.2-ohm R20 for the default build."]),
        ("RF and orientation",["Keep the display, cell and dock metal clear of the shaded antenna area. J1.1 is PACK+.",
          "The notch on J2 faces the odd-numbered row. Match U3.1 and U4.1 to the CPL Pad X/Y.",
          f"China-site CPL in the matched catalog frames (CCW)   {angle_text}."]),
        ("Display",["J5 accepts the modified 3502-R1. Follow the carrier rework and continuity checks before mating it.",
          "A stock Adafruit 3502 requires rework before it can use the host 3.0 V supply and DISP driver."])])
    c.showPage()
    title(c,2,"Bottom assembly","Board turned over about its vertical axis. Lower-left panel coordinates in the CPL remain top-view.")
    draw_face(c,board,True,46,229,9.3)
    notes(c,199,[
        ("Through-hole placement after top SMT reflow",["Insert J3 and J4 from the bottom and hand-solder their tails on the populated top face.",
          "Keep the iron clear of R10 and C3. Insert J5 and JP1 from the top, then hand-solder on the bottom.",
          "Leave J6 empty. Read CPL Pad X/Y in top view for both faces. J3.1 is GND and J4.1 is +3V3."]),
        ("First power",["With JP1 open, verify connector polarity at TP1 versus TP3 using the actual cable.",
          "For PPK2 Ampere Meter mode, open JP1 and connect VIN to TP1, VOUT to TP2 and GND to TP3."]),
        ("Motor and bench wiring",["Attach the motor after reflow. Red goes to M1.1 (OUT+), blue to M1.2 (OUT-). Provide strain relief.",
          "Use an isolated debug probe. Verify the connector key and the J3/J4 harness pin order by continuity."])])
    c.showPage()
    title(c,3,"Mechanical fit and panel","Print at 100% for the host fit check. Measure the scale bar before aligning a physical carrier.")
    draw_face(c,board,False,64,505,mm,mechanical=True)
    c.setFont("Helvetica-Bold",10);c.setFillColor(HexColor("#183938"));c.drawString(62,482,"54 x 52 mm host, top view")
    c.setStrokeColor(HexColor("#203a39"));c.setLineWidth(1)
    x=65;y=460;c.line(x,y,x+50*mm,y)
    for v in (0,10,20,30,40,50):c.line(x+v*mm,y-3,x+v*mm,y+3)
    c.setFont("Helvetica",9);c.drawString(x,y-15,"0");c.drawRightString(x+50*mm,y-15,"50 mm")
    pol=outline(panel);bb=pol.BBox();xo=bb.GetLeft()/1e6;yb=bb.GetBottom()/1e6
    def panel_pt(x,y):return 308+(x-xo)*mm,502+(yb-y)*mm
    c.setFillColor(HexColor("#e6efeb"));c.setStrokeColor(HexColor("#45635c"));c.setLineWidth(.5)
    polygon(c,chain(pol.Outline(0)),panel_pt,fill=True)
    c.setFillColor(HexColor("#ffffff"))
    for h in range(pol.HoleCount(0)):polygon(c,chain(pol.Hole(0,h)),panel_pt,fill=True)
    for fp in sorted(panel.GetFootprints(), key=lambda f: (f.GetX(), f.GetY(), f.GetReference())):
        r=fp.GetReference()
        if r.startswith(("KiKit_FID_T_","KiKit_TO_","KiKit_MB_")) or r in ("H1","H2","H3","H4"):
            pad=next(iter(fp.Pads()));x,y=panel_pt(*xy(pad.GetPosition()))
            fid=r.startswith("KiKit_FID");diam=(pad.GetSizeX() if fid else pad.GetDrillSizeX())/1e6
            c.setFillColor(HexColor("#191e1b") if fid else HexColor("#ffffff"))
            c.circle(x,y,diam*mm/2,stroke=1,fill=1)
    c.setFillColor(HexColor("#183938"));c.setFont("Helvetica-Bold",10);c.drawString(307,482,"74 x 72 mm one-up panel, 1:1")
    notes(c,400,[
        ("Display carrier and fasteners",["Align J5.1 (VIN), J5.9 (EIN) and the four 3.0 mm holes with the actual carrier. The dashed outline",
          "shows the outward-facing display. Use insulated M2.5 spacers matched to the mated socket height.",
          "Check lead height, the button, battery cable and debug plug before locking the enclosure."]),
        ("Panel construction",["Four-layer FR-4, nominal thickness 1.6 mm. Outer signal layers, inner GND and +3V3. ENIG finish.",
          "The 8 mm rails have four 2 mm tooling bores and three marks per face. The lower-right bore is offset 5 mm.",
          "Support the host while cutting the six perforated bridges. Dress the edges before fitting the carrier."]),
        ("Separate mask and stencil approvals",["U4: 12 lands, 0.30 x 0.35 mm copper, 0.40 x 0.45 mm NSMD openings, 0.100 mm nominal mask web.",
          "Hold any 1:1 mask reset or compensation for written approval of the dimensioned CAM proof.",
          "Stencil: 12 apertures, 0.25 x 0.30 mm, actual local foil <= 0.10 mm and actual area ratio > 0.66.",
          "Return cutter or foil changes for separate approval. Sign off first-panel SPI deposits at all 12 lands.",
          "U1: two 1.00 x 0.80 mm rounded windows with a 0.30 mm steel bridge. Omit paste at DNP positions."]),
        ("Before use",["Verify pin 1, both bottom headers, DNP sites and motor polarity against the DFM placement preview.",
          "Qualify carrier timing, running current, haptic recovery and BLE range on assembled hardware."])])
    c.showPage();c.save()

