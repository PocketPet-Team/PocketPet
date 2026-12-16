# China-site fabrication and assembly

This release builds one PocketPet compact-revA pilot tag per handling panel. The editable [host PCB](../compact-revA.kicad_pcb), [five-sheet schematic](../compact-revA.pdf) and [carrier rework instructions](../README.md#3502-r1-carrier-assembly) describe the same default assembly.

The current local DFM package is `build/deliverables/PocketPet-compact-revA-JLC-CN.zip`. The earlier `PocketPet-compact-revA-KiCad.zip` is a historical schematic-only archive. This release calls for U3 to be fitted during top-side reflow. Any deferred U3 assembly requires a separately reviewed BOM, placement file, paste treatment and second-heat process.

## Factory inputs

| File | Use on the China site |
| --- | --- |
| [PCB-Gerber.zip](jlc-cn/PCB-Gerber.zip) | Upload this archive to the PCB quotation. It contains ten RS-274X films and two metric Excellon files. Copper order from top to bottom is GTL, G1, G2, GBL. GM1 is the routed profile, GTP the top stencil. Keep both PTH and NPTH drills. |
| [SMT-BOM.csv](jlc-cn/SMT-BOM.csv) | Upload under Standard SMT (标准型). Each line gives the complete orderable part and the count per panel. Check the manufacturer and full suffix when matching. |
| [SMT-CPL.csv](jlc-cn/SMT-CPL.csv) | Upload as the placement file. Mid X/Y locate the package body, Ref X/Y the footprint origin, and Pad X/Y a physical land numbered 1. All coordinates use millimetres from the panel's lower-left corner in top view, including the bottom headers. |
| [Assembly.pdf](jlc-cn/Assembly.pdf) | Use the top and bottom maps to check pin 1, connector faces and population in DFM. Page 3 has true-scale host and panel views and a 50 mm print calibration bar. |
| [Legend-1to1.pdf](jlc-cn/Legend-1to1.pdf) | Print at actual size, verify the 50 mm bar and compare the white ink on both faces with the factory's cropped legend and placement overlay. The bottom view looks directly at the insertion face. |
| [Panel-KiCad.zip](jlc-cn/Panel-KiCad.zip) · [verification.json](jlc-cn/verification.json) | Editable panel project with its local footprint library, plus the checks and SHA-256 hashes for this release. |

1. At the domestic PCB quote, select a **customer-panelized** board (客户已拼板), four-layer FR-4, nominal 1.6 mm, ENIG, green solder mask and white legend. The finished tag is **54 × 52 mm**. The order drawing already includes the **74 × 72 mm** one-up panel. Request the panel as drawn. A five-panel PCB order gives five tags.
2. Select **standard PCBA** for **two panels** if following the two-prototype plan. The SMT BOM has the population for one panel. All surface-mount components go on the top. Four connectors need through-hole assembly. J5 and JP1 enter from the top, J3 and J4 from the bottom. Specify hand soldering after top SMT reflow for all four connectors. Solder J3/J4 on the populated top face and J5/JP1 on the bottom. The J3.2 tail is 2.11 mm from the centre of R10, and J4.1 is 3.61 mm from the centre of C3. These are inside the 5 mm wave-soldering clearance. Have the quote and work order record the hand-solder sequence. [JLC connector clearance](https://www.jlc-smt.com/technology/detail/62761.html)
3. Match **U3** to Raytac MDBT50Q-1MV2 **C5118826** (tray), **U4** to Bosch BMA400 **C437655** (tape), and **U9** to TI SN74AUP1G08DBVR **C139409**. For customer-supplied parts, confirm factory acceptance, packaging, loss allowance and receipt into the ordering account's private inventory. Confirm allocation for this order. Match the six uncoded rows by exact manufacturer and MPN. Confirm a feeder-compatible presentation or agreed manual placement for the half-shrouded Adafruit 4048 at J2. SW1 is the KMR221NG ULC LFS variant, Y78B22124FP. [U3](https://www.jlc-smt.com/lcsc/detail/C5118826.html) · [U4](https://www.jlc-smt.com/lcsc/detail/C437655.html) · [U9](https://www.jlc-smt.com/lcsc/detail/C139409.html) · [Consignment guide](https://www.jlc.com/portal/q6i20260.html) · [J2](https://www.adafruit.com/product/4048)
4. Match the three rail marks in the DFM preview. J1.1 is PACK+. The J2 notch faces the odd-numbered row. Compare the actual pin 1 on U1, U3 and U4 with CPL Pad X/Y and page 1 of the drawing. Page 2 shows which headers enter from the bottom. The order should show 56 top SMT positions and four through-hole positions per panel. [BOM fields](https://www.jlc.com/portal/server_guide_19337.html) · [Placement fields](https://www.jlc.com/portal/q7i53182.html) · [Standard SMT capability](https://www.jlc-smt.com/vtechnology)

### Part substitutions

On 2026-12-12 the release parts below had no JLC stock, and the BOM, placement file, [sourcing table](assembly-parts.csv) and schematic MPN fields now name the replacements. Designators, footprints, coordinates, layers and rotations did not change.

| Ref | Release part | Fitted part | Catalog ID | Basis |
| --- | --- | --- | --- | --- |
| C1 | TDK C2012X5R1A226M125AB | Murata GRM21BR61A226ME51L | C77074 | 22 µF ±20%, X5R, 10 V, same 0805 case and thickness. Typical 9.1 µF at 4.2 V. |
| C2 | TDK C3216X5R1A476M160AB | Murata GRM31CR61A476ME15L | C94034 | 47 µF ±20%, X5R, 10 V, same 1206 case and thickness. Typical 27.8 µF at 3.3 V. |
| C6, C7 | Murata GRM1885C1H120JA01D | Murata GCM1885C1H120JA16D | C126546 | Same 12 pF ±5% C0G 50 V specification; AEC-Q200 version. No DC-bias change. |
| C10, C12 | Murata GRM188R71C105KA12D | Murata GCM188R71C105KA64D | C161212 | Same 1 µF ±10% X7R 16 V specification. Typical 0.987 µF at 3.28 V against 0.967 µF for the release part. |
| R20 | Yageo RC0603FR-0718R2L | Walsin WR06X18R2FTL | C170498 | Same 18.2 Ω ±1%, 0603, 1/10 W, ±100 ppm/°C. The 3.3 V edge time constant and current limit are unchanged. |

Capacitor values are Murata typical curves at 25 °C, read on 2026-12-12. The bench measurement of C1 and C2 in the [power notes](../README.md) applies to the Murata parts. R20 stock was low (78) on 2026-12-12. FOJAN FRC0603F18R2TS (C49196921) lists the same ratings, but only distributor data was checked, so it is not an approved substitution. The DNP C18 position still names the TDK 47 µF part.

A full [rebuild](#rebuild) with KiCad 9.0.2+dfsg-1 and KiKit 1.8.1 on 2026-12-12 passed every check with these parts and reproduced the committed SMT-BOM.csv, SMT-CPL.csv and schematic BOM byte for byte. The substitution does not touch the board, so the Gerber, panel and PDF files from the original release were kept. Their bytes change on every export (creation dates and aperture numbering). `verification.json` therefore still records the original release build, including its BOM, CPL and schematic hashes.

### Placement orientation

J1, J2, J5 and JP1 have filled triangles pointing to land 1 on top. J3, J4 and the unpopulated J6 carry the same cue on the bottom insertion face. At J1 the triangle and + identify PACK+ and 0V identifies land 2. Use the keyed SWD mating drawing for J2 and confirm continuity on the Samtec harnesses. J1 and J2 retain their specified rectangular SMT land patterns. The through-hole headers use a square land 1 and round numbered lands of the same nominal width. Confirm these land patterns and the external triangles in the factory proof against JLC's enlarged-square convention. Preserve the connector manufacturer's copper and bore dimensions. [JLC polarity marking guide](https://www.jlc.com/portal/q7i62705.html)

U1 (WSON), U3 (module), U4 (LGA) and U5 (VSSOP) have 1.00 mm solid white dots. The SOT/SC-70 devices U2 and U6–U11 have 0.85 mm dots. The submitted dots and triangles clear all same-face exposed lands and mask openings by at least 0.30 mm and lie outside the fitted component bodies in the Fab drawing. Check the received package outline, actual pin-1 mark and feeder/tray orientation on the production overlay before signing it.

For J1 and U1–U11, the CPL uses the zero-degree footprint indexed by the exact catalog C number. The [sourcing table](assembly-parts.csv) records the direction from land 1 to land 2 in that footprint, viewed from above with north at the top. The exporter measures the same two lands on the panel and calculates the counterclockwise rotation. The CAM check compares that rotation with the etched lands. The other positions use the assembly drawing and native KiCad angle. Confirm the orientation of the actual incoming tray, reel or loose parts in the factory preview, particularly the U3 tray, J2 key and SW1 contacts. [China-site rotation convention](https://www.jlc.com/portal/server_guide_4074.html) · [Official catalog footprint for U9](https://easyeda.com/api/products/C139409/components?version=6.5.51) · [Official catalog footprint for U4](https://easyeda.com/api/products/C437655/components?version=6.5.51)

| Final CPL rotation | Positions in the indexed catalog frame |
| --- | --- |
| 0° | U1, U3, U4, U10 |
| 180° | J1, U2, U6, U8, U9 |
| 270° | U5, U7, U11 |

## Panel and population

The 8 mm frame and 2 mm routed gap surround the host. Six bridges carry six 0.60 mm nonplated holes each, at 0.98 mm centre spacing. The perforation centres lie on the finished host outline. One bridge is centred at each end, clear of the antenna, with two on either side. The rail carries four 2 mm tooling bores. The lower-right bore sits 5 mm farther inward along the bottom rail to key the fixture. Three 1 mm optical marks per face have 2 mm mask openings and 4.5 mm edge margins. Support the host during depaneling and dress the edges before fitting the battery, motor and display. [PCB input formats](https://www.jlc.com/portal/2/serviceGuide) · [Panel and fiducial guidance](https://www.jlc.com/portal/q7i64042.html) · [Keyed tooling holes](https://www.jlc.com/portal/q7i51514.html) · [Mousebite geometry](https://www.jlc-smt.com/technology/detail/62704.html)

F.Cu and B.Cu carry signals and ground fill. In1.Cu is ground and In2.Cu is +3V3. All vias span the four layers and use the common plated-through drill file. U1's capacitor loops, both LX traces and the 32.768 kHz crystal network run on F.Cu. U3 retains its 61 lands, a 3.80 mm antenna clearance on all four layers and the adjacent 1.60 × 1.20 mm top-side exclusion. Ground vias near the module corners connect outside the antenna area. The central 0.90 × 0.90 mm beneath the BMA400 is free of copper and drills on all four layers. Its twelve 0.30 × 0.35 mm lands have 0.40 × 0.45 mm mask openings and 0.25 × 0.30 mm stencil apertures. The 1.00 mm white pin-1 dot is outside the package at its pin-1 corner. [Raytac approval sheet, §§2.2–2.3](https://atta.szlcsc.com/upload/public/pdf/source/20230606/35774BD2C96BA53AFB7E2DA8EC789E8F.pdf) · [Bosch landing pattern, §8.3](https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bma400-ds000.pdf#page=114) · [TI layout, §10](https://www.ti.com/lit/ds/symlink/tps63900.pdf#page=31)

### Fabrication and first-panel approvals

| Evidence requested | Acceptance for this assembly |
| --- | --- |
| U4 solder mask, GTL with GTS | Approve twelve 0.30 × 0.35 mm Bosch copper lands, each with a 0.40 × 0.45 mm centred NSMD opening (0.05 mm expansion per edge) and a **0.100 mm nominal minimum mask web**. Confirm mask registration and the residual web on the manufactured panel. An LDI reset to 1:1 copper/mask would change this design. Return any proposed mask compensation or equivalent process with actual dimensions for separate approval. [Bosch §8.3](https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bma400-ds000.pdf#page=114) · [JLC mask processing](https://www.jlc.com/portal/vtechnology.html) |
| U4 stencil, GTP with actual cutter proof | Approve twelve **0.25 × 0.30 mm** apertures and **≤0.10 mm actual local foil**, including thickness tolerance. Use opening area divided by perimeter times foil thickness, i.e. `A/(P*t)`. Require **>0.66** using the smallest finished opening and thickest local foil. Nominal is 0.682 at 0.10 mm and 0.568 at 0.12 mm. An opening reduced to 0.24 × 0.29 mm gives only 0.657 at 0.10 mm. Record first-panel SPI deposits for all twelve sites and resolve poor transfer before proceeding. Obtain this stencil approval independently of the mask proof. [JLC stencil guidance](https://www.jlc.com/portal/q7i37227.html) · [Area ratio](https://www.jlc.com/portal/q7i373.html) |
| U1, DNP and hidden joints | Preserve both 1.00 × 0.80 mm EP windows with 0.10 mm corner radii and the full **0.30 mm steel bridge**. Coverage is about 66% of the 1.20 × 2.00 mm copper pad. Keep C18, R18 and J6 unpopulated with no paste. Agree on inspection of U1 EP, U3 underside and U4 LGA joints with the assembler. |
| Passive thermal balance and spacing | Review unequal copper loading at R1.2, R7.2 and C3.2, and nozzle/reflow clearance between 0402 links R12/R13 (about 0.71 mm between Fab envelopes). Review the stencil and thermal profile, then use first-panel SPI and post-reflow AOI to check paste transfer, tombstones, offset and insufficient solder. Yield is unmeasured. Any change to U1 returns or the crystal network needs separate electrical review. [JLC assembly design guidance](https://www.jlc.com/portal/q7i64042.html) |
| Hand assembly | Confirm a work order for top reflow followed by bottom insertion/top hand solder on J3/J4, and top insertion/bottom hand solder on J5/JP1. Verify tail and tool clearance, hole fit, harness pin order and the motor lead polarity on the first unit. |

The four factory-inserted connectors specify finished plated bores of 0.89 mm for J3/J4, 1.04 mm for J5 and 1.02 mm for JP1. The four H1–H4 carrier bores are 3.00 mm NPTH on a 33 × 34 mm pattern. J2 separately uses two 1.00 mm nonplated locator bores. The Raytac, WSON, pin-header, SOT, VSSOP, 0402 link and test-pad variants derive from the KiCad 9 libraries, copyright KiCad Community, CC BY-SA 4.0 with the library exception. [Samtec TMM](https://suddendocs.samtec.com/prints/tmm-sth.pdf) · [SSW](https://suddendocs.samtec.com/prints/ssw-s.pdf) · [TSW standard land pattern](https://suddendocs.samtec.com/prints/tsw-xxx-xx-x-x-xx-xxx-footprint.pdf) · [KiCad library license](https://www.kicad.org/libraries/license/)

| Assembly item | Default treatment |
| --- | --- |
| C18, R18, J6 | Leave empty. The top stencil omits the paste openings of the two surface-mount DNP positions. |
| TP1–TP11 and H1–H4 | Exposed measurement lands and nonplated mounting holes. They do not consume components. |
| M1 | Wire the VCLP1020B002L motor after reflow. Red to M1.1, blue to M1.2. Add strain relief. |
| J5 and display | Fit the female SSW-109-01-T-S host socket. Install a matching 2.54 mm male strip on the underside of the modified 3502-R1 donor. Check VIN, EIN, spacer height, four 3 mm bores and button access on a physical assembly. |
| JP1 and cell | Fit the TSW-102-07-G-S header. Supply its removable 2.54 mm shunt separately. With JP1 open, verify the actual protected cell lead at TP1 relative to TP3 before closing the link. |
| J2, J3, J4 | J2 uses the keyed 1.27 mm top-side SWD footprint. J3/J4 are 2.00 mm headers for removable bench adapters. |

The 3502-R1 donor modifications, panel timing, stable motor recovery, antenna performance with the cell and magnet, and usable battery capacity require physical checks. The production package covers the assembled host PCB. Follow the [bring-up and measurement notes](../README.md) when the samples arrive.

## Rebuild

Extract the complete engineering ZIP before opening `compact-revA.kicad_pro`. Keep the schematic sheets, both project library tables and `PocketPet.pretty` together. To open the editable fabrication panel, extract `Panel-KiCad.zip` into its own directory. Its local library includes the two unpasted SMT land patterns for the default build.

The tested exporter uses KiCad CLI and `pcbnew` 9.0.2, KiKit 1.8.1, Gerbonara 1.6.3, Shapely 2.1 and ReportLab. Install the standard KiCad 9 symbol, footprint and template libraries and initialize the global library tables. Expose `kicad-cli` and `kikit` on PATH for the Python environment. From the extracted revision directory, run

```sh
python3 manufacturing/check_cam.py manufacturing/jlc-cn
python3 manufacturing/build_release.py manufacturing/jlc-cn --bundle ../PocketPet-compact-revA-JLC-CN.zip
```

The first command reads the shipped fabrication ZIP against the schematic, panel, BOM and CPL. It reconstructs copper islands joined by plated barrels, checks the inner planes, keepouts, drills, placement and apertures, and measures the final dark/clear legend against metal exposed through the mask. It compares every visible text stroke with the finished films and checks pin-1 geometry, clearance and body visibility on the insertion face.

The second command exports the five-sheet PDF and schematic BOM from the current schematic and checks unit ERC, netlist, display footprint and unit DRC/parity. It also runs panel DRC and compares the actual panel against the original schematic. Only the C18 and R18 footprint substitutions recorded in `verification.json` are accepted. The official ZIP takes the host board and both schematic exports from that same verified build. When writing the standard `manufacturing/jlc-cn` directory, it also synchronizes those three project files. A redirected build leaves the source directory untouched. ZIP timestamps and generated KiCad identifiers can vary between runs. The [sourcing table](assembly-parts.csv) controls purchasing choices.

The revised geometry is in `PocketPet.pretty`. When updating footprints from libraries, preserve the placed reference positions, visibility and text styles. The exporter reapplies the 0.15 mm outline stroke floor to stock footprints before DRC and plotting. Use the complete release command after a library refresh and compare its actual films with the approved proof.
