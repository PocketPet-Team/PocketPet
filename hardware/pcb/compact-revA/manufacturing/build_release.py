"""Build the China-site, one-up pilot release from the editable KiCad design."""
import argparse
import csv
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pcbnew as k
from shapely.geometry import Point, Polygon
from assembly_drawing import draw_assembly, outline, pin_one, xy
from check_cam import check_cam, cam_xy, CATALOG_AXIS_DEGREES, FILMS

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STEM = "compact-revA"
DNP = {"C18", "R18", "J6"}
TERMINATIONS = {"M1", *(f"TP{i}" for i in range(1, 12))}
BOTTOM_DIP = {"J3", "J4"}
TOP_DIP = {"J5", "JP1"}
SCHEMATIC_EXPORTS = (STEM + ".pdf", STEM + "-bom.csv")
CAD_INPUTS = (STEM+".kicad_pro", STEM+".kicad_pcb", "*.kicad_sch", "*.kicad_sym", "*-lib-table",
              "PocketPet.pretty/*.kicad_mod")
SUPPORT_INPUTS = ("README.md", "check_*.py", "feedback-limits.cir", "manufacturing/*.py",
                  "manufacturing/*.json", "manufacturing/*.csv", "manufacturing/README.md")
PANEL_SUBSTITUTIONS = {
    "C18": ("Capacitor_SMD:C_1206_3216Metric", "PocketPet:C_1206_3216Metric_NoPaste"),
    "R18": ("Resistor_SMD:R_0603_1608Metric", "PocketPet:R_0603_1608Metric_NoPaste"),
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def run(cwd, *arguments):
    subprocess.run([str(arg) for arg in arguments], cwd=cwd, check=True)


def input_files(root, patterns):
    return sorted(path for pattern in patterns for path in root.glob(pattern))


def input_digests():
    return {path.relative_to(ROOT): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in input_files(ROOT, CAD_INPUTS + SUPPORT_INPUTS)}


def apply_factory_stroke_width(board):
    # Placement geometry lives in the project library. Stock KiCad passives and
    # connectors may regain 0.12 mm outline strokes on a footprint refresh.
    changed = False
    for fp in board.GetFootprints():
        for item in fp.GraphicalItems():
            if (isinstance(item, k.PCB_SHAPE) and item.GetLayer() in (k.F_SilkS, k.B_SilkS)
                    and item.GetWidth() < k.FromMM(.15)):
                item.SetWidth(k.FromMM(.15))
                changed = True
    return changed


def verify_panel_parity(unit_dir, panel_path, work):
    # KiCad resolves hierarchical schematic instances by the root project name.
    # Check the actual panel under that name with its own project rules and library.
    directory = work / "panel-parity"
    directory.mkdir()
    for source in unit_dir.glob("*.kicad_sch"):
        shutil.copy2(source, directory / source.name)
    for name in ("PocketPet.kicad_sym", "sym-lib-table"):
        shutil.copy2(unit_dir / name, directory / name)
    shutil.copytree(panel_path.parent / "PocketPet.pretty", directory / "PocketPet.pretty")
    shutil.copy2(panel_path.parent / "fp-lib-table", directory / "fp-lib-table")
    for file in (panel_path, panel_path.with_suffix(".kicad_pro"), *panel_path.parent.glob("*.kicad_dru")):
        shutil.copy2(file, directory / (STEM + file.suffix))
    report = directory / "parity.json"
    run(directory, "kicad-cli", "pcb", "drc", "--all-track-errors", "--schematic-parity", "--severity-all",
        "--format", "json", "-o", report, STEM + ".kicad_pcb")
    result = json.loads(report.read_text())
    check(not result["violations"] and not result["unconnected_items"], "Panel DRC or unconnected pads")
    expected = {
        ("Footprint " + ref, f"{panel} doesn't match footprint given by symbol ({source}).")
        for ref, (source, panel) in PANEL_SUBSTITUTIONS.items()
    }
    for issue in result["schematic_parity"]:
        items = issue["items"]
        key = (items[0]["description"], issue["description"]) if len(items) == 1 else None
        check(issue["type"] == "footprint_symbol_mismatch" and issue["severity"] == "warning"
              and key in expected, f"Unexpected panel schematic difference: {issue}")
        expected.remove(key)
    check(not expected, f"Expected NoPaste footprint substitutions missing: {expected}")
    return [{"reference": ref, "schematic": sch, "panel": pcb, "type": "footprint_symbol_mismatch"}
            for ref, (sch, pcb) in PANEL_SUBSTITUTIONS.items()]


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(columns)
        writer.writerows(rows)


def ref_order(ref):
    prefix, index = re.fullmatch(r"([A-Z]+)(\d+)", ref).groups()
    return prefix, int(index)


def dimensions(board):
    bb = outline(board).BBox()
    return round(bb.GetWidth()/1e6, 3), round(bb.GetHeight()/1e6, 3)


def verify_holes_outside_lands(board):
    for via in (t for t in board.GetTracks() if isinstance(t, k.PCB_VIA)):
        check(via.GetViaType() == k.VIATYPE_THROUGH and (via.TopLayer(), via.BottomLayer()) == (k.F_Cu, k.B_Cu),
              "The standard four-layer job uses through vias only")
    holes = [(Point(*xy(v.GetPosition())), v.GetDrillValue()/2e6)
             for v in board.GetTracks() if isinstance(v, k.PCB_VIA)]
    min_gap = float("inf")
    for fp in board.GetFootprints():
        layer = k.B_Cu if fp.IsFlipped() else k.F_Cu
        for pad in fp.Pads():
            if pad.GetAttribute() != k.PAD_ATTRIB_SMD or not pad.GetLayerSet().Contains(layer):
                continue
            poly = pad.GetEffectivePolygon(layer, k.ERROR_OUTSIDE)
            if not poly.OutlineCount():
                continue
            copper = Polygon([xy(p) for p in poly.Outline(0).CPoints()])
            expansion = max(0, pad.GetSolderMaskExpansion(k.B_Mask if fp.IsFlipped() else k.F_Mask))/1e6
            for pt, radius in holes:
                distance = copper.distance(pt) - radius - expansion
                min_gap = min(min_gap, distance)
                check(distance >= .149, f"Via drill approaches exposed land {fp.GetReference()}.{pad.GetNumber()}")
    return round(min_gap, 3)


def verify_panel(unit, panel):
    check(dimensions(unit) == (54, 52) and dimensions(panel) == (74, 72), "Unexpected host or panel profile")
    check(unit.GetCopperLayerCount() == panel.GetCopperLayerCount() == 4, "Expected four copper layers")
    by_ref = {f.GetReference(): f for f in panel.GetFootprints()}
    shift = panel.FindFootprintByReference("J5").GetPosition() - unit.FindFootprintByReference("J5").GetPosition()
    for original in unit.GetFootprints():
        ref = original.GetReference()
        placed = by_ref[ref]
        check((original.GetPosition() + shift - placed.GetPosition()).EuclideanNorm() < 2000, ref+" moved")
        check(original.GetOrientationDegrees() == placed.GetOrientationDegrees() and original.GetLayer() == placed.GetLayer(), ref+" rotated or flipped")
        check(original.IsDNP() == placed.IsDNP(), ref+" population changed")
        pads = lambda f: sorted((p.GetNumber(), p.GetNetname()) for p in f.Pads())
        check(pads(original) == pads(placed), ref+" panel pad/net mismatch")
    fid = [f for f in by_ref.values() if f.GetReference().startswith("KiKit_FID_")]
    check(len(fid) == 6 and sum(f.GetReference().startswith("KiKit_FID_T") for f in fid) == 3, "Panel fiducials")
    bb = outline(panel).BBox()
    for f in fid:
        pad = next(iter(f.Pads())); size=pad.GetSizeX()/1e6
        mask = k.B_Mask if f.GetReference().startswith("KiKit_FID_B") else k.F_Mask
        check(abs(size-1)<.001 and abs(size+2*pad.GetSolderMaskExpansion(mask)/1e6-2)<.001, "Fiducial aperture")
        px,py=xy(pad.GetPosition())
        check(min(px-bb.GetLeft()/1e6, bb.GetRight()/1e6-px, py-bb.GetTop()/1e6, bb.GetBottom()/1e6-py)>=3.85, "Fiducial edge margin")
    tooling = [f for f in by_ref.values() if f.GetReference().startswith("KiKit_TO_")]
    check(len(tooling)==4 and all(next(iter(f.Pads())).GetDrillSizeX()==k.FromMM(2) for f in tooling), "Expected four 2 mm tooling holes")
    bridges = defaultdict(list)
    for ref, f in by_ref.items():
        if ref.startswith("KiKit_MB_"):
            pad = next(iter(f.Pads()))
            check(pad.GetAttribute()==k.PAD_ATTRIB_NPTH and pad.GetDrillSizeX()==k.FromMM(.6), "Bridge drill")
            bridges[ref.rsplit("_",1)[0]].append(xy(pad.GetPosition()))
    check(len(bridges)==6, "Expected two side bridges on each side and one at each end")
    for points in bridges.values():
        points.sort()
        check(5<=len(points)<=8, "Bridge perforation count")
        check(all(.949 <= math.dist(a,b) <= 1.001 for a,b in zip(points,points[1:])), "Bridge hole pitch")
    return len(bridges), sum(map(len,bridges.values()))


def selections(netlist):
    comps = {c.get("ref"): c for c in ET.parse(netlist).findall("./components/comp")}
    check({r for r,c in comps.items() if c.find("./property[@name='dnp']") is not None}==DNP, "Review changed schematic DNP population")
    rows = list(csv.DictReader((HERE/"assembly-parts.csv").open(encoding="utf-8-sig")))
    refs = []
    for row in rows:
        for ref in row["Designators"].split():
            refs.append(ref)
            part = comps[ref].findtext("./fields/field[@name='MPN']")
            if not part and ref.startswith("U"):
                part = comps[ref].findtext("value")
            check(not part or part==row["MPN"], f"{ref} factory MPN conflicts with schematic")
        code = row["Catalog ID"]
        check(not code or re.fullmatch(r"C[1-9]\d*",code), "Invalid catalog ID "+code)
    check(len(refs)==len(set(refs)) and set(refs)==comps.keys()-DNP-TERMINATIONS, "Population needs BOM reconciliation")
    return rows, set(refs)


def body_center(fp):
    fab = k.B_Fab if fp.IsFlipped() else k.F_Fab
    edges = [e.GetBoundingBox() for e in fp.GraphicalItems() if isinstance(e,k.PCB_SHAPE) and e.GetLayer()==fab]
    check(edges, "Missing body drawing for "+fp.GetReference())
    return ((min(e.GetLeft() for e in edges)+max(e.GetRight() for e in edges))/2e6,
            (min(e.GetTop() for e in edges)+max(e.GetBottom() for e in edges))/2e6)


def placement_angle(fp, part, native_angle):
    axis = part["Catalog pin 1 to 2"]
    if not axis:
        return native_angle % 360
    # Fit the indexed package's zero to two real lands in top-view, Y-up coordinates.
    first = fp.FindPadByNumber("1").GetPosition()
    second = fp.FindPadByNumber("2").GetPosition()
    observed = math.degrees(math.atan2(first.y - second.y, second.x - first.x))
    return round(observed - CATALOG_AXIS_DEGREES[axis], 3) % 360


def assembly_files(out, rows, refs, panel, raw_pos):
    # KiCad's native angle handles bottom-side placement. Header anchors can be
    # pin 1; the China-site coordinates describe the package centre instead.
    rotation = {r["Ref"]: float(r["Rot"]) for r in csv.DictReader(raw_pos.open())}
    ox, oy = xy(panel.GetDesignSettings().GetAuxOrigin())
    parts = {ref: row for row in rows for ref in row["Designators"].split()}
    placement = []
    for ref in sorted(refs,key=ref_order):
        fp = panel.FindFootprintByReference(ref)
        check(fp and not fp.IsDNP() and ref in rotation, "Missing active placement "+ref)
        check(fp.IsFlipped() == (ref in BOTTOM_DIP), ref+" wrong assembly side")
        x,y = body_center(fp)
        angle = placement_angle(fp, parts[ref], rotation[ref])
        pin1 = pin_one(fp)
        check(pin1 is not None, f"{ref} has no pin 1 for placement")
        coords = (x - ox, oy - y, *cam_xy(panel, fp.GetPosition()), *cam_xy(panel, pin1.GetPosition()))
        placement.append([ref, parts[ref]["Footprint"], *(f"{v:.4f}" for v in coords),
                          "Bottom" if fp.IsFlipped() else "Top", f"{angle:g}", parts[ref]["MPN"]])
    write_csv(out/"SMT-CPL.csv",["Designator","Footprint","Mid X","Mid Y","Ref X","Ref Y",
                                  "Pad X","Pad Y","Layer","Rotation","Comment"],placement)
    bom = ([r["MPN"], ",".join(r["Designators"].split()), r["Footprint"],r["Manufacturer"],
            len(r["Designators"].split()),r["Catalog ID"]] for r in rows)
    write_csv(out/"SMT-BOM.csv",["Comment","Designator","Footprint","Manufacturer","Quantity","LCSC Part #"],bom)


def expected_drills(board):
    oz = board.GetDesignSettings().GetAuxOrigin()
    def key(point,diameter):
        return ((point.x-oz.x)/1e6,(oz.y-point.y)/1e6,round(diameter/1e6,3))
    holes = {"PTH":Counter(),"NPTH":Counter()}
    for via in board.GetTracks():
        if isinstance(via,k.PCB_VIA):holes["PTH"][key(via.GetPosition(),via.GetDrillValue())]+=1
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            if pad.HasDrilledHole():
                check(pad.GetDrillSizeX()==pad.GetDrillSizeY(),"Slot requires CAM verification")
                kind="NPTH" if pad.GetAttribute()==k.PAD_ATTRIB_NPTH else "PTH"
                holes[kind][key(pad.GetPosition(),pad.GetDrillSizeX())]+=1
    return holes


def read_drills(path):
    tools={}; points=Counter();selected=None
    for line in path.read_text().splitlines():
        definition=re.fullmatch(r"T(\d+)C([.\d]+)",line)
        select=re.fullmatch(r"T(\d+)",line)
        hole=re.fullmatch(r"X(-?[\d.]+)Y(-?[\d.]+)",line)
        if definition:tools[definition[1]]=float(definition[2])
        elif select:selected=select[1]
        elif hole:points[(round(float(hole[1]),3),round(float(hole[2]),3),round(tools[selected],3))]+=1
    return points


def configure_factory_panel(panel, panel_dir):
    # Key the bottom-right tooling hole so the fixture rejects a reversed panel.
    tooling = panel.FindFootprintByReference("KiKit_TO_4")
    check(tooling is not None, "Missing bottom-right tooling hole")
    tooling.Move(k.VECTOR2I(k.FromMM(-5), 0))
    # Preserve the rework lands in copper and mask. The editable panel should
    # also produce the release stencil when replotted on a different machine.
    for fp in panel.GetFootprints():
        if not fp.IsDNP() or not any(p.IsOnLayer(k.F_Paste) for p in fp.Pads()):
            continue
        for pad in fp.Pads():
            layers = pad.GetLayerSet()
            layers.RemoveLayer(k.F_Paste)
            layers.RemoveLayer(k.B_Paste)
            pad.SetLayerSet(layers)
        name = fp.GetFPIDAsString().split(":", 1)[1] + "_NoPaste"
        fp.SetFPID(k.LIB_ID("PocketPet", name))
        template = fp.Duplicate()
        template.SetPosition(k.VECTOR2I(0, 0))
        template.SetOrientationDegrees(0)
        template.SetReference("REF**")
        template.SetValue(name)
        template.SetPath(k.KIID_PATH())
        template.SetSheetname("")
        template.SetSheetfile("")
        template.SetDNP(False)
        for pad in template.Pads():
            pad.SetNetCode(0)
        k.PCB_IO_KICAD_SEXPR().FootprintSave(str(panel_dir / "PocketPet.pretty"), template)
    plot = panel.GetPlotOptions()
    plot.SetUseAuxOrigin(True)
    plot.SetUseGerberProtelExtensions(True)
    plot.SetUseGerberX2format(False)
    plot.SetIncludeGerberNetlistInfo(True)
    plot.SetSubtractMaskFromSilk(True)
    layers = k.LSET()
    for layer in (k.F_Cu, k.In1_Cu, k.In2_Cu, k.B_Cu, k.F_Mask, k.B_Mask,
                  k.F_SilkS, k.B_SilkS, k.F_Paste, k.Edge_Cuts):
        layers.AddLayer(layer)
    plot.SetLayerSelection(layers)
    panel.SetPlotOptions(plot)


def gerbers(out, work, pcb_path, panel):
    layers="F.Cu,In1.Cu,In2.Cu,B.Cu,F.Mask,B.Mask,F.Silkscreen,B.Silkscreen,F.Paste,Edge.Cuts"
    cam=work/"cam";cam.mkdir()
    gerber_args=["--use-drill-file-origin","--no-x2","--subtract-soldermask"]
    run(pcb_path.parent,"kicad-cli","pcb","export","gerbers","-o",cam,"-l",layers,*gerber_args,pcb_path.name)
    run(pcb_path.parent,"kicad-cli","pcb","export","drill","--excellon-separate-th","--drill-origin","plot","-o",cam,pcb_path.name)
    for kind,expected in expected_drills(panel).items():
        observed=read_drills(cam/(pcb_path.stem+"-"+kind+".drl"))
        # Excellon prints metric coordinates to three decimal places.
        # Match actual holes bijectively at that resolution, including half ties.
        remaining=list(observed.elements())
        for x,y,diameter in expected.elements():
            matches=[i for i,(px,py,d) in enumerate(remaining) if d==diameter and abs(px-x)<=.000501 and abs(py-y)<=.000501]
            check(len(matches)==1,f"Missing or ambiguous {kind} drill at {(x,y,diameter)}")
            remaining.pop(matches[0])
        check(not remaining,f"Unexpected {kind} Excellon holes: {remaining}")
    films = [cam / f"{pcb_path.stem}-{name}.{ext}" for name, ext in FILMS.items()]
    check(all(p.read_text().rstrip().endswith("M02*") for p in films), "Incomplete Gerber film")
    with ZipFile(out/"PCB-Gerber.zip","w",ZIP_DEFLATED) as archive:
        for f in sorted([*films,*cam.glob("*.drl")]):
            archive.write(f,f.name)
    return len(films)


def build(out,work):
    unit_dir=work/"unit";panel_dir=work/"panel"
    unit_dir.mkdir();panel_dir.mkdir()
    for source in input_files(ROOT, CAD_INPUTS):
        target = unit_dir/source.relative_to(ROOT)
        target.parent.mkdir(exist_ok=True)
        shutil.copy2(source, target)
    shutil.copytree(unit_dir/"PocketPet.pretty", panel_dir/"PocketPet.pretty")
    for name in ("fp-lib-table", "sym-lib-table"):
        shutil.copy2(unit_dir/name, panel_dir/name)
    sch=STEM+".kicad_sch";pcb=STEM+".kicad_pcb"
    run(unit_dir,"kicad-cli","sch","erc","--severity-all","--exit-code-violations","-o",work/"erc.txt",sch)
    run(unit_dir, "kicad-cli", "sch", "export", "pdf", "--no-background-color", "--exclude-pdf-property-popups",
        "-o", SCHEMATIC_EXPORTS[0], sch)
    run(unit_dir, "kicad-cli", "sch", "export", "bom", "--fields", "Reference,Value,Footprint,MPN,${DNP},Assembly",
        "--labels", "Reference,Value,Footprint,MPN,DNP,Assembly", "--sort-asc", "-o", SCHEMATIC_EXPORTS[1], sch)
    run(unit_dir,"kicad-cli","sch","export","netlist","--format","kicadxml","-o",work/"net.xml",sch)
    run(unit_dir,sys.executable,ROOT/"check_netlist.py",work/"net.xml")
    run(unit_dir,sys.executable,ROOT/"check_display_footprint.py",unit_dir/"PocketPet.pretty")
    unit=k.LoadBoard(str(unit_dir/pcb))
    if apply_factory_stroke_width(unit):
        k.SaveBoard(str(unit_dir/pcb), unit)
    run(unit_dir,"kicad-cli","pcb","drc","--all-track-errors","--schematic-parity","--severity-all","--exit-code-violations","-o",work/"unit-drc.txt",pcb)
    rows,refs=selections(work/"net.xml")
    min_web=verify_holes_outside_lands(unit)
    panel_path=panel_dir/(STEM+"-panel.kicad_pcb")
    run(unit_dir,"kikit","panelize","-p",HERE/"panel.json",unit_dir/pcb,panel_path)
    panel=k.LoadBoard(str(panel_path))
    bb=outline(panel).BBox();panel.GetDesignSettings().SetAuxOrigin(k.VECTOR2I(bb.GetLeft(),bb.GetBottom()))
    configure_factory_panel(panel, panel_dir)
    k.SaveBoard(str(panel_path),panel)
    # A one-up panel keeps the unit net names. Carry their actual KiCad rules
    # into the generated project, including the motor net class.
    panel_project=panel_path.with_suffix(".kicad_pro")
    settings=json.loads(panel_project.read_text())
    unit_settings=json.loads((unit_dir/(STEM+".kicad_pro")).read_text())
    settings["net_settings"]=unit_settings["net_settings"]
    settings["board"]["design_settings"]=unit_settings["board"]["design_settings"]
    panel_project.write_text(json.dumps(settings,indent=2)+"\n")
    run(panel_dir,"kicad-cli","pcb","drc","--all-track-errors","--severity-all","--exit-code-violations","-o",work/"panel-drc.txt",panel_path.name)
    substitutions = verify_panel_parity(unit_dir, panel_path, work)
    bridges,perforations=verify_panel(unit,panel)
    raw=work/"positions.csv"
    run(panel_dir,"kicad-cli","pcb","export","pos","--format","csv","--units","mm","--side","both","--use-drill-file-origin","-o",raw,panel_path.name)
    assembly_files(out,rows,refs,panel,raw)
    films=gerbers(out,work,panel_path,panel)
    physical = check_cam(out/"PCB-Gerber.zip", panel, work/"net.xml", out/"SMT-CPL.csv", out/"Legend-1to1.pdf")
    draw_assembly(unit,panel,out/"Assembly.pdf",physical["catalog_CPL_angles_deg"])
    with ZipFile(out/"Panel-KiCad.zip","w",ZIP_DEFLATED) as archive:
        for f in (panel_path,panel_project,panel_dir/"fp-lib-table",*sorted(panel_dir.glob("*.kicad_dru")),
                  *sorted((panel_dir/"PocketPet.pretty").glob("*.kicad_mod"))):
            archive.write(f,f.relative_to(panel_dir))
    result={"KiCad":k.GetBuildVersion(),"finished_mm":dimensions(unit),"panel_mm":dimensions(panel),
            "copper_layers":4,"gerber_layers":films,"assembly_positions":len(refs),"bom_lines":len(rows),
            "top_smt":len(refs)-len(TOP_DIP|BOTTOM_DIP),"top_through_hole":sorted(TOP_DIP),
            "bottom_through_hole":sorted(BOTTOM_DIP),"DNP":sorted(DNP),"breakaway_bridges":bridges,
            "breakaway_holes":perforations,"minimum_measured_via_drill_to_land_mask_mm":min_web,
            "ERC_violations":0,"unit_DRC_violations":0,"unit_unrouted":0,"unit_schematic_parity_findings":0,
            "panel_DRC_violations":0,"panel_unrouted":0,"panel_schematic_parity_findings":len(substitutions),
            "panel_allowed_NoPaste_substitutions":substitutions,"panel_unexpected_schematic_parity_findings":0,
            "unit_and_schematic_export_sha256": {name: hashlib.sha256((unit_dir / name).read_bytes()).hexdigest()
                                                for name in (pcb, *SCHEMATIC_EXPORTS)},
            "CAM_readback":physical,
            "sha256":{f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(out.iterdir())}}
    (out/"verification.json").write_text(json.dumps(result,indent=2)+"\n")
    return unit_dir


def bundle(out, unit_dir, destination, initial_inputs):
    destination.parent.mkdir(parents=True,exist_ok=True)
    # Include the editable unit, the exact factory inputs and their rebuild tools.
    with tempfile.NamedTemporaryFile(dir=destination.parent,suffix=".zip",delete=False) as temp:
        temp_name=Path(temp.name)
    try:
        with ZipFile(temp_name,"w",ZIP_DEFLATED) as archive:
            archive.writestr("START-HERE.txt",
                "PocketPet compact-revA | China-site Standard PCBA\n\n"
                "Read compact-revA/manufacturing/README.md for assembly choices.\n"
                "In compact-revA/manufacturing/jlc-cn/, upload PCB-Gerber.zip to the PCB quote,\n"
                "then SMT-BOM.csv and SMT-CPL.csv to Standard SMT. Check Assembly.pdf at DFM.\n"
                "Use the supplied one-up panel, 74 x 72 mm, as drawn.\n"
                "There are 56 top SMT parts. After reflow, hand-solder all four through-hole connectors.\n"
                "Insert J3/J4 from the bottom and J5/JP1 from the top. U3 is populated.\n"
                "U4 PCB proof: retain twelve 0.30 x 0.35 mm lands, centred 0.40 x 0.45 mm NSMD openings\n"
                "and a 0.100 mm nominal mask web. Hold any 1:1 LDI reset or other mask compensation\n"
                "for written approval of the dimensioned CAM proof before fabrication.\n"
                "U4 stencil proof: twelve 0.25 x 0.30 mm apertures, actual local foil <=0.10 mm including\n"
                "tolerance and actual area ratio >0.66. Submit cutter or foil changes for separate approval.\n"
                "Check and sign off the first-panel SPI deposits at all twelve lands before continuing.\n"
                "Check both insertion faces against Legend-1to1.pdf and review the thermal/hand-solder notes.\n\n"
                "Extract this ZIP in full to open compact-revA/compact-revA.kicad_pro with KiCad 9.\n"
                "Extract Panel-KiCad.zip separately to edit or replot the fabrication panel.\n")
            for f in input_files(ROOT, SUPPORT_INPUTS):
                archive.write(f,Path(STEM)/f.relative_to(ROOT))
            for f in input_files(unit_dir, CAD_INPUTS + SCHEMATIC_EXPORTS):
                archive.write(f, Path(STEM)/f.relative_to(unit_dir))
            for f in sorted(out.iterdir()):
                if f.is_file():archive.write(f,Path(STEM)/"manufacturing"/"jlc-cn"/f.name)
        check(input_digests() == initial_inputs, "Release inputs changed during export; rebuild from the saved design")
        temp_name.replace(destination)
    finally:
        temp_name.unlink(missing_ok=True)



if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path,help="Release output directory")
    parser.add_argument("--bundle",type=Path,help="Also create a self-contained engineering and factory ZIP")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="pocketpet-cam-") as td:
        work=Path(td);stage=work/"release";stage.mkdir()
        initial_inputs = input_digests()
        unit_dir = build(stage,work)
        check(input_digests() == initial_inputs, "Release inputs changed during verification; rebuild")
        if args.bundle:bundle(stage,unit_dir,args.bundle,initial_inputs)
        args.output.mkdir(parents=True,exist_ok=True)
        for f in sorted(stage.iterdir()):shutil.copy2(f,args.output/f.name)
        if args.output.resolve() == HERE / "jlc-cn":
            for name in (STEM+".kicad_pcb", *SCHEMATIC_EXPORTS):
                if not (ROOT/name).exists() or (unit_dir/name).read_bytes() != (ROOT/name).read_bytes():
                    shutil.copy2(unit_dir/name, ROOT/name)
        print("Verified manufacturing files:",args.output.resolve())

