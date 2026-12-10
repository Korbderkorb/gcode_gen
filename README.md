# GCODE GEN

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25046355.svg)](https://doi.org/10.5281/zenodo.25046355)

**Toolpath design for FDM printing, inside Blender.**

GCODE GEN slices a model into a toolpath and lets you shape that toolpath with
Blender's own tools: vertex groups, attributes, textures, modifiers and
Geometry Nodes. It exports G-code for 100+ printers, or a ready-to-print
`.gcode.3mf` for Bambu Lab.

Most slicers treat the model as fixed and offer global settings. GCODE GEN
treats **the toolpath itself as design material**: paint where a texture, a
flow change or an opening happens; print struts straight into the air; or
write the path yourself as a curve whose point attributes set flow and speed.

Blender 4.2+ (tested on 4.2 and 5.2, on Windows) · GPL-3.0-or-later

<!-- screenshot / GIF here -->

> [!IMPORTANT]
> **Research software, under development.** G-code drives a real machine.
> Read [Status and safety](#status-and-safety) before printing.

---

## Install

1. Download `gcode_gen-<version>.zip` from [Releases](../../releases), or from [`versions/`](versions/) (every version since 0.1.0).
2. In Blender: *Edit > Preferences > Get Extensions > ⌄ > Install from Disk*, pick the zip.
3. In the 3D Viewport press **N** and open the **GCODE GEN** tab.

No other dependencies: it uses only Python and numpy, both shipped with Blender.

<details>
<summary>Build the zip yourself</summary>

```
git clone https://github.com/Korbderkorb/gcode_gen.git
blender --command extension build --source-dir gcode_gen --output-dir .
```
</details>

## Quick start

1. **1 Printer:** pick your printer. The cog runs *Set Up Scene* (millimetres, bed framed).
2. Select your model, click **Use Active Object**, then **Place on Bed**. The model check below shows what needs attention in red.
3. **2 Slice Settings:** pick a mode (start with **Shell** or **Spiral**) and a layer height.
4. Press the green **Slice** button (sidebar, or bottom of the viewport).
5. **4 Modify Path:** **+ > Fuzzy Skin**, set *Where* to *Vertex Group* and paint it: the path follows each stroke without slicing again.
6. **5 Preview:** drag the layer bar on the left of the viewport; colour by speed, flow or overhang.
7. **6 Export:** pick a folder, choose *Standalone*, click **Export**.

The tool starts switched off in a new file. The eye in the panel's title row turns it on.

---

## What it does

<details>
<summary><b>Slicing modes</b></summary>

| Mode | Toolpath |
|---|---|
| **Spiral** | One seamless spiral up the outer wall; optional solid bottom, flat last turn, tapered end |
| **Shell** | Planar layers, walls only; the mode for textured shells and openings |
| **Solid** | Walls, top / bottom skins, sparse infill (7 patterns), normal and tree support, adaptive layers |
| **Wireframe** | Contour rings joined by struts, or the model's mesh edges, printed into the air; nozzle-cone collision check, variable density, solid *Shell Areas* |
| **Point Lattice** | A point cloud (or a mesh's points) printed as a lattice, bottom-up, with rules for struts, bridges and cantilevers, support struts and the collision check; values per point from point attributes |
| **Custom** | A curve or edge chain **is** the toolpath. Point attributes `flow`, `speed`, `pause`, `travel` drive it, so Geometry Nodes can author complete toolpaths |
</details>

<details>
<summary><b>Modify Path: the effect stack</b></summary>

Each effect is **What × Where × Pattern**, applied top to bottom and re-run live
(about 0.1 s for 150,000 points).

* **What:** Displace, Z Offset (non-planar), Flow, Speed, Line Width, Pause, Smooth, Openings, Material.
* **Where:** everywhere, a painted vertex group, a mesh or point attribute, an attractor object, a height ramp, a layer range, a texture. Remap with Low / High, Contrast, Invert, Strength; limit to outer wall, inner walls, infill, struts...
* **Pattern:** constant, fuzzy, smooth noise, wave / zigzag / square (along the path or *N times around*, with twist and alternate), stitch lift (knitted layers), honeycomb, image (UV), procedural texture.
* **Openings** leave the wall open where the pattern says; a bottom-up check bridges what can be bridged and leaves the rest open, so nothing is printed in the air.
* Texture overhangs are measured again on the finished path and slowed down.
</details>

<details>
<summary><b>Blender's own tools on the path</b></summary>

The toolpath is a real object, *GCG Toolpath*, a mesh of points in print order.
Every channel is a point attribute (`gcg_flow`, `gcg_speed`, `gcg_pause`,
`gcg_width`, `gcg_layer`, ...). Any modifier that moves points (Displace,
Lattice, Simple Deform, Geometry Nodes) changes the export. Geometry Nodes may
write `gcg_flow`, `gcg_speed`, `gcg_pause` and `gcg_width`; the export reads them
back. Modifiers must keep the point count.
</details>

<details>
<summary><b>Printers, filaments and several materials</b></summary>

* **100+ built-in printers:** Bambu Lab, Creality, Anycubic, Elegoo, Prusa, Sovol, Artillery, Voron, QIDI, WASP, FlashForge, Snapmaker, UltiMaker and more; or your own.
* Round beds, any machine origin, extra heaters (chamber, pellet barrel), firmware Bambu / Marlin / Klipper / Prusa / RepRapFirmware.
* **Import from a slicer:** Simplify3D `.fff`, PrusaSlicer `.ini`, OrcaSlicer / Bambu Studio `.json`, Cura profiles, or any sliced G-code. The settings become a print profile.
* **Clay and paste:** a filament at 0 °C writes no heating commands at all; *Layer Time* slows small layers.
* **Several materials:** AMS / MMU slots, two nozzles (H2D), tool changers, nozzle racks. A Material effect decides where each filament prints; purge, idle-nozzle cooling and an optional prime tower are planned.
</details>

<details>
<summary><b>Preview and export</b></summary>

* **Preview:** extrusions at their real width and height, or lines; colour by feature, speed, flow, volumetric flow, width, height, layer time, displacement, effect weight or overhang; layer bar and playback in the viewport.
* **Standalone:** complete G-code with start / end, retraction and z-hop, pauses, fan, progress. Bambu Lab printers get a `.gcode.3mf` with thumbnails; with Bambu Studio installed, its own start, layer and end G-code is used.
* **Reference File:** merges the toolpath into a file you sliced in Bambu Studio, Orca, PrusaSlicer or Cura, keeping that printer's start sequence and calibration.
* **Geometry Only:** the `;GH` geometry format of the CustomGcode Grasshopper toolkit.
* **Print report:** an `.html` + `.json` page per export with the printer, filaments, estimate, changed settings and a picture of the path; settings load back from it.
* Export refuses a path that leaves the build volume or enters the purge corner.
</details>

<details>
<summary><b>Calibration for lattices</b></summary>

A calibration catalogue for Point Lattice prints tables of bridges, cantilevers
and strut towers with one tested value per piece (speed, sag, fan, flow,
dwell). The report has a card per piece to rate how it printed, and the result
feeds back into the lattice settings.
</details>

---

## Status and safety

GCODE GEN is research software and under active development.

* **Test small first.** Print a small test before a long print or a new printer, material or mode.
* **What is checked:** the Bambu Lab start sequence matches files sliced by Bambu Studio 02.09; the Point Lattice rules come from calibration prints on a Bambu Lab printer.

* **What is not yet checked on a machine:** several materials (checked against Bambu Studio files, not printed), the prime tower and idle-nozzle timing, the nozzle-rack printers (H2C, H3C, P3C), and the start / end of non-Bambu printers unless set up from your own sliced file.
* **Not checked against the nozzle:** effects that move the path (Z Offset, Displace, toolpath modifiers). Only travels are lifted over raised lines.
* **Solid mode** is a basic slicer: no bridge detection, ironing, raft, arcs or gap fill. Use a production slicer for ordinary functional parts.
* The print-time estimate ignores acceleration: it is a lower bound.
* **Large lattices are slow to slice:** time grows with roughly the square of the point count (about 30 s for 4,000 points, many minutes above 10,000).
* **Bambu Lab start / change G-code** comes from your installed Bambu Studio; it was checked against version 02.09. Printers your Bambu Studio does not know get a generic start.

The software comes with **no warranty** (see [LICENSE](LICENSE), sections 15 and 16).
You are responsible for what you send to your printer.

<details>
<summary><b>Troubleshooting</b></summary>

| Symptom | Fix |
|---|---|
| Nothing in the viewport | The tool is off: click the eye in the title row |
| Model tiny or huge | Set *Model Units* in 1 Printer, or run *Set Up Scene* |
| Missing layers | Mesh not watertight (see the model check); raise *Close Gaps* or fix the mesh |
| Texture looks blocky | Point Spacing too large: use 0.3–0.5 mm |
| Effect does nothing | Check the vertex group / attribute name and *Acts On* (infill and skins are off by default) |
| Export refused | The path leaves the volume or enters the purge corner |
| Bambu print skips calibration | Bambu Studio is not installed; install it, or use *Reference File* export |
| Toolpath modifier broke the path | It changed the point count; use only modifiers that move points |
</details>

---

## Cite

If you use GCODE GEN in research, please cite it. GitHub's **Cite this
repository** button (from [CITATION.cff](CITATION.cff)) gives APA and BibTeX.

```
Enzinger, K. (2026). GCODE GEN: toolpath design for FDM printing in Blender
(Version v0.27.1) [Computer software]. Zenodo. https://doi.org/10.5281/zenodo.25046355
```

```bibtex
@software{enzinger_gcode_gen_2026,
  author    = {Enzinger, Korbinian},
  title     = {GCODE GEN: toolpath design for FDM printing in Blender},
  version   = {0.27.1},
  year      = {2026},
  publisher = {Zenodo},
  doi       = {10.5281/zenodo.25046355},
  url       = {https://doi.org/10.5281/zenodo.25046355}
}
```

## License

[GPL-3.0-or-later](LICENSE) · © 2026 Korbinian Enzinger

Printer data and the G-code merger (`core/vendor/`) come from the author's own
CustomGcode Grasshopper toolkit. With Bambu Studio installed, its start and end
G-code are read from that installation at runtime; none of it is included here.

## Acknowledgments

Developed by Korbinian Enzinger, Digital Built Environment, Faculty of
Human-Environment Studies, Kyushu University.

<sub>Parts of the code were written with AI assistance (Claude, Anthropic).
Design, testing and responsibility are the author's.</sub>
