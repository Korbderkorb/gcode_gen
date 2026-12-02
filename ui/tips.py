"""Tooltips: what every setting does, in plain words.

Blender shows a property's name and then its description. A description
that only repeats the name tells nobody anything, so every setting gets one
here: what it does, when to change it, and a typical value. They are put on
the properties before registration (apply()), so props.py stays readable
and this file is the one place to edit the wording.

TIPS:  class name -> {property: description}
ENUMS: class name -> {property: {item: description}}
"""

TIPS = {
    "GCG_CalibFeedback": {
        "n": "The test piece's number (as in the catalogue)",
        "rating": "How this piece came out on the plate: good, in between or failed",
        "note": "A short note on this piece: what you see (sagged, snapped, blobs, ...)",
        "measured": "Optional: a measurement in mm, e.g. how high the struts really reached "
                    "or how far a span hangs down (0 = none)",
    },
    "GCG_HotendRow": {
        "height": "Height above the nozzle tip, in mm",
        "radius": "How far the hot end reaches from the nozzle's centre at this height, "
                  "in mm (its widest side)",
    },
    "GCG_Material": {
        "name": "Your name for this material (shown in the list, the preview legend and the "
                "printer's filament list)",
        "type": "The kind of plastic: sets temperatures, density and flow limit (you can change "
                "them after) and the warnings about materials that bond poorly",
        "colour": "The colour shown in the preview (Colour by Material) and sent to the printer "
                  "for its AMS / filament mapping",
        "nozzle_temp": "Nozzle temperature for this material after the first layer, °C",
        "nozzle_temp_first": "Nozzle temperature for this material on the first layer, °C",
        "bed_temp": "Bed temperature this material wants, °C. The bed holds one temperature: "
                    "the start uses the highest of the materials on the first layer",
        "bed_temp_first": "Bed temperature for the first layer, °C",
        "density": "g/cm³: for the weight of each material and of the purge",
        "max_volumetric": "The most this material can melt per second, mm³/s: the speed of the "
                          "purge and of BambuStudio's flush (PHA is slow: about 6)",
        "flow": "Extrusion multiplier for this material only (1.0 = as sliced)",
        "tool": "Which nozzle prints this material (0 = the first: Left on an H2D, T0 on a "
                "tool changer). On a single nozzle with an AMS every material uses nozzle 0",
        "slot": "The AMS slot this material comes from (its settings follow the slot)",
        "filament_id": "Bambu's preset id of this material (from its AMS slot), written into "
                       "the file for the printer's slot mapping",
    },
    "GCG_Nozzle": {
        "diameter": "The nozzle's size in mm (Bambu Lab printers: one size for all nozzles)",
        "volume": "The hot end: standard, high flow or TPU high flow (written into the file "
                  "for the printer)",
        "hardened": "A hardened steel nozzle (abrasive filaments: carbon or glass filled)",
    },
    "GCG_AmsSlot": {
        "nozzle": "The nozzle this slot feeds (-1: the one its AMS unit feeds)",
        "fan": "Part cooling fan for this filament (1 = full)",
        "fan_first_layer": "The fan starts at this layer (0 = from the first)",
        "key": "The slot's name: AMS unit A-D and tray 1-4, or EXT for the external spool",
        "loaded": "A filament is in this slot (off: empty, materials cannot use it)",
        "name": "Your name for the filament in this slot (shown in the lists)",
        "type": "The kind of plastic: sets temperatures, density and flow limit; Bambu "
                "printers match it when the file is sent",
        "colour": "The colour of the spool: written into the file, so the printer's automatic "
                  "slot mapping finds this slot",
        "nozzle_temp": "Nozzle temperature for this filament after the first layer, °C",
        "nozzle_temp_first": "Nozzle temperature for this filament on the first layer, °C",
        "bed_temp": "Bed temperature this filament wants, °C",
        "bed_temp_first": "Bed temperature for the first layer, °C",
        "density": "g/cm³: for the weight",
        "max_volumetric": "The most this filament can melt per second, mm³/s",
        "flow": "Extrusion multiplier for this filament (1.0 = as sliced)",
        "filament_id": "Bambu's preset id (GFA00 = Bambu PLA Basic, GFL99 = Generic PLA): "
                       "the AMS reads it from a Bambu spool's tag, and the sent file names "
                       "it, so the mapping finds the slot. Empty: the generic id of the type",
        "preset": "The Bambu Studio filament preset the slot was filled from",
        "show": "Show this slot's settings",
    },
    "GCG_ToolDef": {
        "name": "The nozzle's name (Left, Right, T2...)",
        "offset_x": "Where this nozzle sits relative to the first one, X in mm (the firmware "
                    "usually corrects it: only used for the idle-nozzle check unless Apply "
                    "Offsets is on)",
        "offset_y": "Where this nozzle sits relative to the first one, Y in mm",
        "reach_from": "The smallest X this nozzle reaches, mm (both 0 = the whole bed)",
        "reach_to": "The largest X this nozzle reaches, mm (H2D: left 0-325, right 25-350)",
    },
    "GCG_Settings": {
        "ams_units": "How many AMS units are on this printer (4 slots each). Stored with the "
                     "printer: a second printer of the same model gets its own (Duplicate)",
        "ams_nozzle": "Two-nozzle printers: which nozzle each AMS unit feeds (0 = left, "
                      "1 = right)",
        "ams_slots": "The slots of the printer's AMS units and its external spool",
        "filament_slot": "The slot the main filament comes from",
        "quality": "Layer height, first layer, line width, walls, shells, infill and speeds "
                   "together, for this printer and nozzle: Bambu Studio's presets on Bambu Lab "
                   "printers, else Fine / Standard / Draft from the nozzle size; your saved and "
                   "imported profiles too",
        "nozzle_choice": "The nozzle size: picks that nozzle's Standard quality preset",
        "nozzles": "The printer's nozzles: size and hot end (stored with the printer)",
        "flush_by_colour": "Scale the purge by the colour change: dark to light purges more, "
                           "light to dark less, the same colour least (an approximation of the "
                           "slicers' flushing tables)",
        "use_ams": "This printer has an AMS (or another filament changer): its slots can each "
                   "hold a filament, Material effects say where each prints. Off: one spool "
                   "per nozzle. Stored with the printer",
        "main_slot": "The filament that prints wherever no Material effect says otherwise "
                     "(the star in the slots; empty: the first loaded slot)",
        "support_slot": "The filament the support prints in (empty: the model's, next to it)",
        "filament_id": "Bambu's preset id of the filament (from its AMS slot), written into "
                       "the file for the printer's slot mapping",
        "use_materials": "Print with several materials: a list of materials, Material effects "
                         "(painted groups, heights, point attributes...) say where each one goes, and the "
                         "export writes the printer's own material changes",
        "attr_material": "Point Lattice: the point attribute that holds each point's material "
                         "number (0 = the first material; rounded). A strut prints in the "
                         "material of the point it is printed towards",
        "material_order": "In which order the materials print within a layer",
        "material_merge": "Bits of a material shorter than this (mm of printed line) take the "
                          "material around them: fewer changes. 0 = off",
        "flush_volume": "Plastic purged at every change of filament in a nozzle, mm³ (Bambu "
                        "Lab: at least 100). Switching to another nozzle that already holds the "
                        "material purges nothing",
        "idle_temps": "Two-nozzle printers (H2D, X2D): the nozzle that waits cools down after "
                      "a switch and heats up again in time for its next use, as Bambu Studio "
                      "does it (only for waits over 30 s): less oozing, no waiting at the switch",
        "prime_tower": "A small tower beside the print: after every change the new nozzle "
                       "primes and wipes on it before it prints on the part. Off: no tower "
                       "(Bambu Lab printers purge through the chute)",
        "tower_size": "Width of the square prime tower, mm",
        "tower_prime": "Plastic primed on the tower after each change, mm³ (about 30 for a "
                       "nozzle switch)",
        "tower_auto": "Put the tower beside the print, 25 mm away, where every nozzle reaches "
                      "it. Off: at X / Y below",
        "tower_x": "X of the tower's centre, mm from the bed's front-left corner",
        "tower_y": "Y of the tower's centre, mm from the bed's front-left corner",
        "support_material": "The material support prints in (-1 = the material of the model "
                            "around it, from the effects; e.g. PVA for soluble support)",
        # ---- 1 printer
        "printer": "The printer you print on. It sets the build volume, the nozzle, the firmware "
                   "flavour and the start/end G-code",
        "bed_x": "Width of the build plate (X), in mm. Set by the printer; change it only for a "
                 "custom machine",
        "bed_y": "Depth of the build plate (Y), in mm. Set by the printer; change it only for a "
                 "custom machine",
        "bed_z": "Highest printable height (Z), in mm. The export refuses paths that go above it",
        "bed_shape": "Rectangular plate, or a round one (deltas like the WASP printers): then X "
                     "and Y are the circle's diameter and the export refuses paths outside the "
                     "circle",
        "bed_origin": "Where the printer's X0 Y0 is. The model stays where it is in Blender; "
                      "only the exported coordinates move. Deltas have it in the centre",
        "origin_x": "Where X0 is, in mm from the bed's left edge",
        "origin_y": "Where Y0 is, in mm from the bed's front edge",
        "heaters": "The printer's extra heaters (chamber, pellet barrel...) and their "
                   "temperatures for this print",
        "profile_id": "The print profile picked last (its id), so the list shows it",
        "profile": "Print profiles of this printer: settings for one extruder, nozzle and "
                   "material (built in, imported from a slicer, or saved by you). Picking one "
                   "sets layer height, widths, speeds, temperatures, flow and retraction",
        "nozzle_diameter": "Diameter of the nozzle's hole, in mm (usually 0.4). With 'Width from "
                           "Nozzle' on, the line width follows it",
        "units": "How long one Blender unit is. GCODE GEN works in millimetres: '1 unit = 1 mm' "
                 "is the simplest; pick the others if your model was made in cm or m",
        "filament": "The material. Picking one fills in sensible temperatures, fan, density and "
                    "max flow for it",
        "filament_diameter": "Diameter of the filament on the spool, in mm (1.75 almost "
                             "everywhere). Used to turn line volume into extruder movement",
        "filament_density": "Weight of the material in g/cm³ (PLA ~1.24, PETG ~1.27). Only used "
                            "for the weight estimate",
        "filament_colour": "Colour of the filament: the model is drawn in it in the printer "
                           "picture, and Bambu .gcode.3mf files show it",
        "nozzle_temp": "Nozzle temperature for all layers after the first, in °C",
        "nozzle_temp_first": "Nozzle temperature for the first layer, in °C (often a few degrees "
                             "hotter for better bed adhesion)",
        "bed_temp": "Bed temperature after the first layer, in °C",
        "bed_temp_first": "Bed temperature for the first layer, in °C",
        "fan_speed": "Part-cooling fan power once it is on (100% = full). PLA likes it high, "
                     "ABS/ASA low or off",
        "fan_first_layer": "The layer the fan switches on at (counted from 0). 1 = off for the "
                           "first layer, which helps it stick",
        "max_volumetric": "The most plastic the hot end can melt per second, in mm³/s (PLA on a "
                          "standard hot end ~15-20). Moves that would need more are slowed down. "
                          "0 = no limit",
        # ---- 2 analyze / 3 settings
        "source": "The model to slice. Any mesh (also with modifiers), a curve for Authored "
                  "Path, or a point cloud for Point Lattice",
        "mode": "How the model is turned into a path. Each mode draws a sketch above its "
                "settings",
        "layer_height": "Height of each layer, in mm. Smaller = finer surface but longer print. "
                        "Typical: half the nozzle diameter (0.2 for 0.4)",
        "first_layer_height": "Height of the first layer, in mm. A bit thicker than the others "
                              "(e.g. 0.25) evens out a slightly uneven bed",
        "auto_width": "Use a line width that matches the nozzle (about 1.1 x its diameter). Turn "
                      "off to set the width yourself",
        "line_width": "Width of a printed line, in mm. Usually a little wider than the nozzle "
                      "(0.45 for 0.4). Wider = stronger and faster, narrower = finer detail",
        "point_spacing": "Distance between the path's points, in mm. Textures can only move the "
                         "points that exist: use 0.3-0.5 for fuzzy skin, more for plain prints "
                         "(smaller files)",
        "walls": "How many lines form the wall. 2 is normal; more makes the part stronger and "
                 "hides infill. In Shell mode the walls are all there is",
        "wall_order": "Which wall of a layer prints first. Inner First gives a cleaner outer "
                      "surface; Outer First gives more exact outer dimensions",
        "top_layers": "Number of solid layers that close the top of the part (Solid mode). "
                      "3-5 hide the infill underneath",
        "bottom_layers": "Number of solid layers at the bottom. In Shell and Spiral mode: 0 = "
                         "open bottom (a tube), 3 or more = a closed floor",
        "infill_percent": "How much of the inside is filled, in %. 10-20% for most parts, more "
                          "for strength. 100% = solid",
        "infill_pattern": "The shape of the infill lines inside the part",
        "infill_angle": "Direction of the infill lines, in degrees",
        "infill_overlap": "How far infill reaches into the innermost wall, as a share of the "
                          "line width (0.15 = 15%). More = better bond, too much = bulges",
        "close_gaps": "A mesh with holes (not watertight) gives open sections. Gaps up to this "
                      "size (mm) are bridged so no layer is lost. Fix the mesh if this is high",
        "adhesion": "Extra lines on the first layer around the part: a skirt primes the nozzle, "
                    "a brim helps the part stay on the bed",
        "skirt_loops": "How many loops the skirt has. 1-2 is enough to get the plastic flowing",
        "skirt_distance": "Gap between the skirt and the part (or its brim), in mm",
        "brim_lines": "How many lines wide the brim is. More = holds better on small or tall "
                      "parts; the panel shows the brim width",
        "brim_gap": "Small gap between brim and part, in mm, so the brim breaks off cleanly. "
                    "0 = touching (holds best)",
        "seam": "Where each layer's loop starts and ends. That spot leaves a small mark: line "
                "it up, hide it at the back or in a corner, or scatter it",
        "seam_object": "The seam goes to the point nearest this object (an Empty works well)",
        "corner_deg": "When the path's points are spread evenly, corners sharper than this angle "
                      "(degrees) keep their exact point, so a box stays a box",
        "z_start": "Start the first layer at this height (mm) instead of at the model's base: "
                   "for printing onto something already on the bed",
        "use_z_start": "Start the print higher than the model's base (print onto an object)",
        "flat_top": "Finish the spiral with one flat round, so the rim is level instead of "
                    "ending in a step",
        "taper_end": "Let the flow fade out over the last round, so the spiral does not end in "
                     "a blob",
        "use_mesh_normals": "Read vertex groups, attributes and the surface direction from the "
                            "model for the effects. Off: effects that need them do nothing "
                            "(faster)",
        "auto_slice": "Slice again automatically whenever a slicing setting or the model "
                      "changes. Off: press Slice yourself (better for heavy models)",
        # ---- speeds
        "speed_base": "The speed that counts as 100% in the Geometry Only / Reference File "
                      "exports (the merger's format), in mm/s. Other speeds are written relative "
                      "to it",
        "speed_outer": "Speed of the outer wall, in mm/s. Slower = nicer visible surface",
        "speed_wall": "Speed of the inner walls, in mm/s",
        "speed_spiral": "Speed of the spiral in vase mode, in mm/s",
        "speed_first": "Speed of everything on the first layer, in mm/s. Slow (15-30) so it "
                       "sticks well",
        "speed_solid": "Speed of solid top and bottom layers, in mm/s",
        "speed_infill": "Speed of the sparse infill, in mm/s (hidden inside, so it can be fast)",
        "travel_speed": "Speed of moves that do not print, in mm/s",
        "use_min_layer_time": "Slow down whole layers that would print faster than the time "
                              "below. Off for normal FDM printing (every line at its set "
                              "speed). On for liquid, clay or paste, where a layer must firm up "
                              "before the next one lands on it",
        "min_layer_time": "Each layer takes at least this long, in seconds. Faster layers are "
                          "slowed down as a whole",
        "min_speed": "Layer-time slowing never goes below this speed, in mm/s",
        "overhang_slowdown": "Print lines slower the more they hang out over the layer below, "
                             "so they have time to cool and do not droop",
        "overhang_speed": "Speed of a line with nothing at all below it, in mm/s. Lines that "
                          "hang out only partly print between this and their normal speed",
        "overhang_threshold": "How much of a line must hang out before it slows down, as a "
                              "share of the line width (25% = a quarter of the line in the air)",
        "texture_overhang_slowdown": "Measure the overhangs again after the effects ran: a "
                                     "texture pushed out past the layer below makes new "
                                     "overhangs. Those print at their own speed below",
        "texture_overhang_speed": "Speed of a texture line with nothing below it, in mm/s",
        "texture_overhang_threshold": "How much of a texture line must hang out before it "
                                      "slows down, as a share of the line width",
        "max_speed": "No move prints faster than this, in mm/s (your printer's safe limit)",
        "global_flow": "Multiplies all extrusion (1.0 = as calculated). Raise a little if lines "
                       "have gaps, lower if they bulge",
        "speed_factor": "Multiplies all printing speeds at once (1.0 = as set). Quick way to "
                        "print everything slower or faster",
        # ---- retraction & travel
        "retract_travel": "Pull the filament back a little before a travel, so it does not "
                          "ooze strings across the part",
        "retract_length": "How far the filament is pulled back, in mm (direct drive ~0.8, "
                          "Bowden ~4-6)",
        "retract_speed": "How fast the filament is pulled back, in mm/s",
        "deretract_speed": "How fast the filament is pushed forward again before printing "
                           "resumes, in mm/s",
        "retract_min_dist": "Travels shorter than this (mm) do not retract (short hops ooze "
                            "very little)",
        "zhop": "Lift the nozzle by this much (mm) during longer travels, so it does not drag "
                "across printed parts. Travels are also lifted higher where effects raised "
                "the lines below them",
        "hop_min": "Only travels longer than this (mm) lift the nozzle. Short moves inside a "
                   "part stay down",
        "pause_retract": "Pull the filament back during pauses (dwells), so it does not ooze "
                         "while the nozzle waits",
        "pause_retract_length": "How far the filament is pulled back on a pause, in mm",
        "pause_retract_min_ms": "Only pauses at least this long (ms) retract",
        "retract_override": "With a reference file, use the retraction above instead of the "
                            "one in the reference",
        # ---- wireframe
        "wire_height": "Vertical distance between two rings, in mm. The zig-zag struts span "
                       "this height. Point Lattice (mesh edges): the height of one printing "
                       "band",
        "wire_segments": "The most zig-zag struts around one ring. Fewer are used where the hot "
                         "end could not clear a steeper downward strand (from its profile)",
        "wire_structure": "What the wireframe is made of: horizontal rings joined by "
                          "struts (any shape), or the model's own edges as strands, "
                          "printed bottom-up (model a lattice, print it as it is)",
        "wire_pattern": "How the struts between two rings run (see the picture)",
        "strut_spacing": "The least distance between two struts along a ring, in mm "
                         "(sparser, more open pattern). 0 = as close as the hot end allows",
        "strut_layout": "How many struts go around: from a spacing (more struts where the "
                        "model is wider, fewer where it narrows) or a fixed number all the "
                        "way up (the pattern stays the same, the spacing follows the shape)",
        "strut_count": "Struts around the widest ring; every height has the same number, "
                       "so each strut runs on from the bottom to the top. Holes and other "
                       "parts get theirs by their circumference. 0 = as many as fit on the "
                       "widest ring",
        "strut_tight": "What happens where the shape narrows so much that the struts would "
                       "be closer than the hot end can print",
        "ring_every": "The struts form a net: every strut stands on an apex of the height "
                      "below. A ring through the apexes holds them together: 1 = at every "
                      "height, 2 = every second, 0 = only the bottom and the top ring",
        "wire_rings": "Print the rings through the apexes. Off: only the strut net (each "
                      "peak carries the low point above it); dense parts of a Wire Density "
                      "or Shell Areas blend still get their rings",
        "foot_knot": "A short line along the ring where a strut starts (mm): the strand "
                     "grips the apex below over a longer stretch",
        "knot_sync": "The foot knot lies exactly on the apex knot below it (same length, "
                     "same place): the two heights touch along the whole knot",
        "use_wire_density": "Make the wireframe denser where a vertex group is painted: "
                            "shorter struts closer together and partial rings in between",
        "wire_density_group": "The vertex group painted where the wireframe should be denser "
                              "(weight 0 = the normal Ring Height, 1 = the densest; "
                              "in between: a gradient)",
        "wire_dense_height": "The ring height at the densest (weight 1, or right next to a "
                             "shell area), in mm. The ring height halves from Ring Height down "
                             "to this (0 = the Layer Height). Rings closer than about a strand "
                             "width lie on each other as layer lines and the surface "
                             "closes: at 0 the densest parts print like a shell",
        "wire_density_mode": "How the wireframe gets denser where painted",
        "wire_density_steps": "How many times the cells halve from the base (weight 0) to the "
                              "densest (weight 1). Neighbouring cells differ by one step at "
                              "most, so transitions pass through every step",
        "wire_density_close": "At full weight (and right next to shell areas) the cells are "
                              "filled with layer lines: a closed surface",
        "mix_blend": "Rings: how far from the shell areas the wireframe starts getting denser "
                     "(mm), down to the Densest Ring Height at the shell: a gradient from wire "
                     "to solid. 0 = no gradient",
        "adaptive": "Thinner layers where the wall leans so far that a normal layer would "
                    "leave openings (a sphere's top and bottom), full height elsewhere",
        "adaptive_mode": "Where Needed: only the leaning parts of a layer get thin "
                         "part-layers, a vertical side next to them stays at full height. "
                         "Whole Layers: every layer as thick as its most leaning spot allows",
        "adaptive_min": "The thinnest layer used, in mm. Where even this is not enough the "
                        "wall is close to flat (a ceiling): that needs support instead",
        "adaptive_step": "How far a layer may step out (overhang) or in (a shell closing "
                         "in) from the one below, as a share of the line width. Lower = "
                         "thinner layers sooner, closed surface; 40% suits most printers",
        "adaptive_smooth": "Whole Layers: how quickly the layer height may change, per "
                           "layer. Lower = gentler, more gradual transitions",
        "adaptive_blend": "Where Needed: how far the thin part-layers reach past the area "
                          "that needs them along the wall, in mm (a smooth transition)",
        "use_mix": "Mix two modes: faces in a vertex group print as solid shell walls, the "
                   "rest as wireframe. The rings run into the shell's walls: one part",
        "mix_group": "The vertex group painted on the faces that should print as solid shell "
                     "(weight 0.5 or more counts)",
        "mix_walls": "How many walls the shell areas get",
        # ---- support
        "support": "Print support under overhangs that are too steep to print in the air. "
                   "Removed after printing. Modify Path effects never change it, but it "
                   "follows what they do to the lines above it",
        "support_type": "Normal: straight columns. Tree: thin branches that merge into trunks "
                        "(less material, easier to remove, touches less)",
        "support_angle": "Overhangs leaning further than this from vertical get support. 0 = "
                         "everything that hangs out, 45-55 = usual, higher = only flat "
                         "ceilings",
        "support_bed_only": "Support only stands on the build plate, never on the model "
                            "(no marks on the model's surface; some overhangs stay unsupported)",
        "support_z_gap": "Empty layers between the support's top and the model, so it comes "
                         "off. 1 = usual, 0 = welded on (hard to remove)",
        "support_xy_gap": "Sideways gap between support and model walls, in mm",
        "support_percent": "How much of the support's inside is filled with lines. 10-20% = "
                           "usual, higher = stiffer and harder to remove",
        "support_pattern": "How the support lines run from layer to layer",
        "support_walls": "Outline loops around each support column. 0 = lines only (easiest "
                         "to remove), 1 = sturdier for tall columns. Tree support always has "
                         "one",
        "support_interface": "Layers at the top of the support printed dense, so the model's "
                             "underside comes out smooth. 0 = none",
        "support_interface_percent": "How dense the interface layers are. 70-90% = smooth "
                                     "underside, 100% = solid (hard to remove)",
        "speed_support": "Speed of the support lines, in mm/s",
        "tree_angle": "How far a branch may lean from vertical as it grows down towards its "
                      "neighbours and around the model, degrees",
        "tree_tip": "Diameter of a branch where it touches the model, in mm. Smaller = "
                    "smaller marks, less hold",
        "tree_max": "Thickest a trunk gets, in mm",
        "tree_growth": "How quickly a branch thickens going down, degrees (0 = stays thin)",
        "tree_spacing": "Distance between the branch tips under an overhang, in mm. Smaller = "
                        "more tips, better hold",
        "dwell_ms": "How long the nozzle waits at each top point so the strand can cool and "
                    "stand, in ms",
        "strand_width": "Thickness of a strand printed in the air, in mm: the extrusion "
                        "amount is a round strand this thick. About the nozzle diameter (more over-extrudes: the strands sag)",
        "speed_ring": "Speed of the horizontal rings, in mm/s",
        "speed_strut": "Speed of the struts printed into the air, in mm/s. Slow, so they set "
                       "while printing",
        "ring_flow": "Extrusion multiplier for the rings (1.0 = normal)",
        "strut_flow": "Extrusion multiplier for the struts in the air (1.0 = normal)",
        "speed_down": "Speed of the strands going DOWN, in mm/s (Speed > Strut Speed is "
                      "the speed going up). Faster down pulls the strand straight",
        "foot_dwell_ms": "Pause at the bottom of every strut, where it meets the ring "
                         "below, in ms: welds the joint before the nozzle climbs again",
        "apex_sag": "Wire Rings: print every apex this much higher than its ring (mm). "
                    "A strand sags while it cools; the ring then presses it onto itself",
        "apex_knot": "At every apex, a short move along the ring (Wire Rings) or out and "
                     "back (mesh edges), in mm: a small knot the next strand hooks onto. "
                     "0 = none",
        "strut_twist": "Twisted / Diamonds: how far each strut leans sideways along the "
                       "ring, in mm (every foot stands this far behind its apex). "
                       "Negative leans the other way",
        "wire_base": "Wire Rings: solid layers at the bottom (perimeter and lines), so the "
                     "print sticks to the bed and stands on a closed floor. 0 = the first "
                     "ring is the only contact",
        "reorder": "Start every ring at the same angle, so the struts line up from ring to "
                   "ring",
        "wire_mode": "How the lattice is printed: which lines, in which order, band by band "
                     "from the bottom",
        "lat_classic": "Print the lattice exactly as the original 2_4 component does (no "
                       "support rules, no overhang classes): for comparison",
        "lat_min_angle": "A strut steeper than this (degrees from horizontal) stands on its "
                         "own; a flatter one is treated like a horizontal line: it needs both "
                         "ends held (a bridge) or counts as a cantilever",
        "lat_max_bridge": "Longest horizontal line between two held points, in mm. Longer "
                          "spans are unsupported",
        "lat_max_cant": "Longest line that only one held end carries (its other end in the "
                        "air), in mm. 0 = no cantilevers",
        "lat_chain": "How many cantilevers in a row may build on each other. A point reached "
                     "only by a cantilever is partly held: small overhangs print, a whole "
                     "unsupported area can not creep out sideways. 0 = no cantilevers",
        "lat_unsupported": "What happens to a line nothing holds",
        "lat_support_angle": "Support struts: how far from vertical they may lean, degrees",
        "lat_from_bed": "When no held point below is in reach, a column straight up from "
                        "the bed supports the point",
        "lat_pillar_angle": "Pillars: struts steeper than this (degrees from horizontal) are "
                            "the pillars, printed first",
        "bridge_speed": "Speed of the horizontal lines between two held points (bridges), "
                        "in mm/s",
        "bridge_flow": "Extrusion multiplier for bridges (1.0 = normal)",
        "bridge_sag": "Aim the middle of a bridge this much higher per 10 mm of span, in mm: "
                      "it sags while it cools",
        "cant_speed": "Speed of the lines only one end carries (cantilevers), in mm/s. Slow, "
                      "so the strand sets while it is printed",
        "cant_flow": "Extrusion multiplier for cantilevers (1.0 = normal)",
        "cant_sag": "Aim the free end of a cantilever this much higher per 10 mm of length, "
                    "in mm: it droops while it cools",
        "cant_dwell": "Pause at the free end of a cantilever, in ms, so it sets before the "
                      "nozzle moves on",
        "fan_bridge": "Part fan on bridges (1 = full), from the fan layer on; the filament's "
                      "fan elsewhere",
        "fan_cant": "Part fan on cantilevers and lines printed without support (1 = full)",
        "lat_down_angle": "Point Lattice: lines printed downward are at most this steep (from "
                          "horizontal) and clear of the hot end; steeper ones are printed upward "
                          "from their other end. A down line never goes back under the strut "
                          "just printed",
        "lat_diagonals": "Point Lattice: where a vertical face has two crossing diagonals only "
                         "one is printed (the second would cut through the first)",
        "lat_contact": "Point Lattice: how far (mm) the hot end may touch printed strands "
                       "on its way along a line (its shape from the Hot End table). A line "
                       "that would go further is printed another way or left out (red). "
                       "Large = print everything",
        "lat_coast": "Point Lattice: stop extruding this far before the free end of a "
                     "cantilever; the nozzle's pressure finishes it (less ooze). 0 = off",
        "lat_ooze": "Point Lattice: retract the filament during the dwells (apex, cantilever "
                    "end) and push it back before the next line, so it does not ooze",
        "lat_ooze_length": "How far to retract during a dwell, in mm of filament",
        "lat_ooze_ms": "Only dwells at least this long (ms) retract",
        "lat_preview_seed": "Which piece of the point cloud the drawing shows",
        "calib_spacing": "Distance between the points of the test piece, in mm (use your "
                         "lattice's spacing)",
        "calib_steps": "Before 0.27: how many lengths per test (now Free Points per kind)",
        "calib_bridge_len": "Bridges: free points between the towers, from .. to (a column "
                            "per length)",
        "calib_cant_len": "Cantilevers: free points the arm reaches out, from .. to (a column "
                          "per length)",
        "calib_strut_height": "Strut towers: how many points high (more bands show how much "
                              "height each one loses)",
        "calib_x": "Point spacing of the test pieces along X, in mm (use your lattice's: "
                   "Grid from Model)",
        "calib_y": "Point spacing of the test pieces along Y, in mm",
        "calib_z": "Point spacing of the test pieces in height, in mm. With X it sets how "
                   "steep the tower diagonals rise",
        "calib_height": "How many points high the bridge and cantilever towers are",
        "calib_bridges": "Bridge pieces: two towers with free points between them at the top",
        "calib_struts": "Strut pieces: one tower whose own struts print with the tested "
                        "values (do the verticals reach their height, do the bands hold?)",
        "calib_t_dwell": "Test the dwell where a line arrives (ms; for struts: the apex "
                         "dwell), replacing the setting",
        "calib_dwell": "Dwell from .. to, in ms",
        "calib_dwell_n": "How many dwell values from .. to",
        "calib_feedback": "How each printed piece came out (rated in the catalogue window)",
        "calib_fb_sig": "The catalogue the feedback belongs to",
        "lat_use_attrs": "Read values per point (speed, flow, sag, fan, dwell) from the "
                         "model's point attributes named below. Off: the settings everywhere",
        "lat_attr_dwell": "Point attribute with the dwell in ms where a line arrives at the "
                          "point (replaces the line's own dwell)",
        "calib_cants": "Cantilever pieces: one tower with an arm of free points",
        "calib_combine": "How the tested settings make rows of pieces",
        "calib_t_speed": "Test the speed of the span's lines (mm/s)",
        "calib_speed": "The lowest and highest speed tested, in mm/s",
        "calib_speed_n": "How many speeds from .. to",
        "calib_t_sag": "Test the sag compensation: how much higher the span's line ends are "
                       "aimed, in mm",
        "calib_sag": "The lowest and highest sag compensation tested, in mm",
        "calib_sag_n": "How many sag values from .. to",
        "calib_t_fan": "Test the part fan on the span's lines (%)",
        "calib_fan": "The lowest and highest part fan tested, in %",
        "calib_fan_n": "How many fan values from .. to",
        "calib_t_flow": "Test the flow of the span's lines (x the setting)",
        "calib_flow": "The lowest and highest flow multiplier tested",
        "calib_flow_n": "How many flow values from .. to",
        "calib_page": "The page of the catalogue window",
        "hotend": "The hot end's shape for the collision check: a preset (approximate "
                  "unless measured) or your own. The gear edits it",
        "hotend_id": "The picked hot-end preset (internal)",
        "hotend_rows": "The hot end's shape: heights above the tip with the radius there",
        "hotend_measured": "Tick when the shape was measured on your printer (the slice "
                           "stops calling it approximate)",
        "hotend_new_name": "Name of the preset to save",
        "hotend_for_printer": "Pick this hot end whenever this printer is picked",
        "lat_attr_speed": "Point attribute with a speed in mm/s per point (a line takes its "
                          "end point's value, else its start point's; NaN or none = as set). "
                          "Empty = not used",
        "lat_attr_flow": "Point attribute with a flow multiplier per point (x the line's flow)",
        "lat_attr_sag": "Point attribute with the sag compensation in mm per point: a strut's "
                        "apex, a cantilever's end, a bridge's middle is aimed this much higher",
        "lat_attr_fan": "Point attribute with the part fan per point, 0..1 (an M106 where it "
                        "changes)",
        "report_on_export": "Write a print report (.html + .json) next to every exported file",
        "neighbors": "How many nearby points each point connects to. More = denser lattice, "
                     "more collisions to check",
        "triangulate": "Connect the points into triangles (a stiffer lattice)",
        "tol": "Points whose height differs less than this (mm) count as one band of the "
               "lattice",
        "clearance": "How far above the highest printed point the nozzle moves when it leaves "
                     "a band, in mm",
        "nozzle_profile": "The shape of your hot end, for the collision check: pairs of height "
                          "above the nozzle tip and radius, in mm, e.g. '0,0.5, 2,4, 10,15'. "
                          "Measure your own",
        "check_collisions": "Check that the hot end does not hit struts already printed, and "
                            "mark the spots where it would",
        # ---- authored path
        "attr_flow": "Name of the point attribute on your curve, mesh or point cloud that "
                     "sets the flow (1.0 = normal). Point Lattice: a strut gets the mean of "
                     "its two points. Empty = not used",
        "attr_speed": "Name of the point attribute that sets the speed. Point Lattice: a "
                      "strut gets the mean of its two points",
        "attr_pause": "Name of the point attribute that sets a pause in ms (-1 = wait for "
                      "confirmation). Point Lattice: a dwell where a strut arrives at the "
                      "point, at least the motif's own Dwell",
        "attr_travel": "Name of the point attribute that marks travel points (1 = do not "
                       "print to here)",
        "curve_speed_is_factor": "On: the speed attribute multiplies the base speed (1.0 = "
                                 "normal). Off: it is the speed in mm/s",
        # ---- effects / preview
        "effects_live": "Re-run the effect stack right away whenever an effect changes",
        "color_by": "What the toolpath's colours show in the viewport",
        "display": "How the toolpath is drawn in the viewport",
        "layer_lo": "Lowest layer shown: hide the layers below it",
        "layer_hi": "Highest layer shown: scroll through the print",
        "layer_scrub": "Drag to scroll through the layers",
        "layer_only": "Show just the current layer, nothing below it",
        "layer_progress": "Follow the nozzle through the current layer: 0% = start of the "
                          "layer, 100% = finished",
        "play_speed": "How fast Play runs, as a multiple of the real print time",
        "tool_on": "GCODE GEN in the viewport: print volume, toolpath, slice button and layer "
                   "bar. Off in a new file (Blender looks as usual); it turns on by itself when you set up "
                   "the scene, pick a model or slice",
        "show_hud": "Show the slice button and the layer bar in the viewport",
        "show_overlay": "Show the sliced toolpath in the viewport",
        "show_overhang_mesh": "Colour the model's faces by how much they overhang (from "
                              "Analyze): red needs support or a slower speed",
        "show_travel": "Show the moves that do not print (thin grey lines), including the lift "
                       "at each layer change",
        "show_bed": "Show the build plate and the print volume",
        "show_markers": "Show where the nozzle pauses (dots)",
        "show_collisions": "Show where the hot end would hit printed struts (red dots)",
        "show_legend": "Show what the colours mean, in the corner of the viewport",
        "line_px": "Thickness of the toolpath lines on screen, in pixels (Lines display)",
        "dim_lower": "Draw the layers below the current one darker, so the current layer "
                     "stands out",
        "on_top": "Draw the toolpath through the model, so you can see it even inside",
        # ---- export
        "export_mode": "What kind of file the export writes",
        "gcode_3mf": "For Bambu printers: pack the G-code into a .gcode.3mf (with preview "
                     "image), which the printer and Bambu Studio open directly",
        "output_dir": "Folder the files are written to ('//' = next to the .blend file)",
        "file_name": "File name of the export (empty = the model's name)",
        "reference_path": "A file you sliced for this printer in your normal slicer. Its start, "
                          "end and calibration are kept and your toolpath is put in between",
        "bed_leveling": "Probe the bed before printing (automatic bed leveling). Turn off to "
                        "save time when the bed was just leveled",
        "purge": "Print a short line at the edge of the bed before the part, to get the "
                 "plastic flowing",
        "origin_object": "After the start sequence, drive to this object and wait: place "
                         "something on the bed there to print onto it",
        "use_origin": "Drive to an object's spot after the start sequence and wait there, to place something on the bed to print onto",
        "origin_confirm": "At the 0-Point, wait until you confirm on the printer (instead of a "
                          "fixed time)",
        "origin_pause_ms": "At the 0-Point, wait this long (ms) before printing",
        "pause_gcode": "The command used for pauses that wait for you (empty = the printer's "
                       "own, e.g. M400 U1 on Bambu)",
        "start_text": "Your own start G-code, from a text block (replaces the printer's)",
        "end_text": "Your own end G-code, from a text block (replaces the printer's)",
        "allow_outside": "Export even when the path leaves the build volume or prints into the "
                         "purge corner. Only if you know the printer can reach there",
    },
    "GCG_Effect": {
        "material": "The material (number in Slice Settings > Materials, 0 = the first) the path "
                    "prints in where this effect's weight reaches the Threshold",
        "type": "What this effect changes on the path",
        "mask": "Where the effect works: everywhere, or only where a painted group, an "
                "attribute, an object's distance, a height range or some layers say so",
        "mask_name": "The vertex group or attribute of the model that says where the effect "
                     "works (a group: 1 = full effect, 0 = none; an attribute: its highest "
                     "value = full, its lowest = none, see Auto Range)",
        "attr_auto": "Spread the attribute's own lowest..highest value (over the points the "
                     "effect acts on; on a Point Lattice the lattice points) to weight 0..1. "
                     "Off: set From / To yourself, e.g. the same mapping for several models",
        "attr_lo": "The attribute value that counts as weight 0 (lower values too)",
        "attr_hi": "The attribute value that counts as weight 1 (higher values too). From above "
                   "To turns the mapping round",
        "amount_lo": "Flow, speed or width multiplier where the weight is 0 (1.0 = unchanged). "
                     "With the value at 1 below, the weight spreads between the two, e.g. "
                     "x0.6 at the lowest attribute value to x1.4 at the highest",
        "slot": "The filament (AMS slot or spool) this Material effect prints in",
        "dwell_scaled": "The dwell grows with the weight: the full Dwell at weight 1, less "
                        "where the weight is lower (set the Threshold to 0 to dwell at every "
                        "point). Off: the same dwell wherever the weight reaches the Threshold",
        "invert": "Swap where and where not: the effect works where the weight is low",
        "strength": "How strongly the effect works overall (1.0 = fully, 0 = off)",
        "remap_lo": "Weights at or below this count as 0 (no effect): cuts off faint painting",
        "remap_hi": "Weights at or above this count as 1 (full effect): reach full strength "
                    "with lighter painting",
        "gamma": "Shapes the weights: above 1 the effect stays weak longer and rises sharply, "
                 "below 1 it rises quickly",
        "features": "Which kinds of lines the effect touches (outer wall, inner walls, infill, "
                    "...). Shift-click to pick several",
        "attractor": "The object whose distance controls the effect (an Empty works well): "
                     "full effect at it, none at the radius",
        "radius": "How far the attractor reaches, in mm",
        "falloff": "How the effect fades from the attractor out to the radius",
        "attractor_3d": "Measure the distance in 3D. Off: only across (XY), the same at every "
                        "height",
        "z_from": "Height (mm) where the effect starts (0 below)",
        "z_to": "Height (mm) where the effect is at full strength",
        "layer_from": "First layer the effect works on",
        "layer_to": "Last layer the effect works on",
        "pattern": "The shape of the effect along the path",
        "amount": "How much: a distance in mm for Displace and Z Offset, a multiplier at full "
                  "weight for Flow, Speed and Line Width (1.5 = +50%), milliseconds for Pause",
        "follow": "What the walls behind the textured outer wall do",
        "direction": "Which way Displace moves the points",
        "bias": "Whether the pattern pushes outwards, inwards or both ways",
        "scale": "Size of the pattern in mm: the noise grain, the wavelength along the path, "
                 "or the width of a honeycomb cell. Fuzzy skin ~0.3-0.5",
        "count": "How many waves (or honeycomb cells) go once around the object. Whole "
                 "numbers line up from layer to layer into ribs and columns of cells",
        "wave_along": "Count the waves along the path (mm) or around the object (ribs)",
        "phase": "Shifts the wave sideways (degrees)",
        "layer_shift": "Turns the wave a little more on every layer: ribs become a twist, "
                       "two effects with opposite shifts a braid",
        "layer_mode": "What the wave does from one layer to the next: turn a little "
                      "(twist), or flip to the opposite side (interlocking stitches)",
        "layer_every": "Flip the wave after this many layers. 1 = every layer (a fine chain "
                       "stitch), 2-3 = taller stitches",
        "stitch_lift": "Lets the line rise where it crosses over the layer below and dip where "
                       "it crosses under, as a share of the layer height: the layers knit "
                       "together. 0 = flat, 0.25 = clearly knitted. At most 0.45 so the nozzle "
                       "never digs into the layer below",
        "cell_angle": "How steeply the top of each cell closes, in degrees from vertical. "
                      "40 prints on any printer without support; smaller = taller, narrower "
                      "cells, larger = rounder cells that need a good fan",
        "gap_min": "Openings shorter than this (mm) are printed through: the nozzle would "
                   "only dribble over them",
        "line_min": "Bits of line shorter than this (mm) left between two openings are left "
                    "out too: too short to print cleanly",
        "support_check": "Checks every layer from the bottom up so nothing is printed into "
                         "the air: a line over an opening is printed as a bridge when it is "
                         "short enough, otherwise it is left open as well",
        "bridge_max": "Longest line (mm) printed across an opening below it, as a bridge, "
                      "slowed down by the overhang speed. Longer ones are left open. "
                      "5-10 mm suits most PLA prints",
        "seed": "Another seed gives another random pattern with the same look",
        "octaves": "Layers of finer noise added on top (1 = smooth blobs, 4 = rough and "
                   "detailed)",
        "image": "The image that drives the effect: bright = full effect, dark = none. Mapped "
                 "with the model's UVs",
        "uv_map": "Which UV map of the model places the image",
        "texture": "The Blender texture that drives the effect (Clouds, Voronoi, ...)",
        "tex_scale": "Size of the texture: texture units per mm (smaller = bigger pattern)",
        "threshold": "Pause: a pause is placed where the weight reaches this value. "
                     "Openings: the wall is left open where the weight reaches it (lower = "
                     "bigger openings, thinner walls between them)",
        "min_gap": "At least this much path (mm) between two pauses",
        "confirm": "The printer waits until you confirm, instead of a fixed time",
        "iterations": "How many times the smoothing runs (more = smoother)",
        "enabled": "Turn this effect on or off",
        "name": "Name of this effect in the list",
    },
    "GCG_Heater": {
        "temp": "Temperature of this heater for the print, in °C (0 = not heated: no "
                "command is written)",
    },
    "GCG_HeaterDef": {
        "key": "Internal name the print profiles use for this heater",
        "label": "Name of the heater, shown with its temperature under Filament",
        "set_cmd": "Command that sets the temperature without waiting; {t} is the "
                   "temperature (e.g. M141 S{t}, or M104 T5 S{t} on a WASP)",
        "wait_cmd": "Command that waits until the temperature is reached (e.g. M191 S{t}); "
                    "empty = do not wait",
    },
    "GCG_PrinterEdit": {
        "tools_kind": "How this printer holds several materials",
        "tools": "The printer's nozzles / tools",
        "tools_source": "Where the material change G-code comes from",
        "tools_style": "Which slicer's template language and numbering the change G-code uses",
        "tools_profile": "The machine profile of Bambu Studio / PrusaSlicer the change, start "
                         "and end templates are read from (e.g. 'Bambu Lab H2D 0.4 nozzle')",
        "change_text": "The material change G-code: a template in the slicers' language "
                       "({if}, [next_extruder], {max_layer_z + 2}...). Empty = from the slicer "
                       "profile or a generic T-command",
        "filament_changer": "Every nozzle has a filament changer (AMS on an H2D): materials can "
                            "share a nozzle, a change in the same nozzle purges",
        "idle": "What the nozzles that are not printing do: for the collision check of "
                "wireframes and lattices",
        "idle_lift": "How far the idle nozzle sits above the printing one, mm (H2D: 5, from "
                     "BambuStudio's extruder_height_gap; measure yours)",
        "switch_time": "Seconds to switch to another nozzle (H2D 5.6 s): for the time estimate",
        "change_time": "Seconds to unload and load a filament in a nozzle (AMS about 60 s), "
                       "without the purge: for the time estimate",
        "apply_offsets": "Take the nozzle offsets off the coordinates in the G-code. Off: the "
                         "firmware does it (Bambu Lab, Prusa XL and most multi-tool machines)",
        "purge_x": "Generic filament changer: X of the spot the purge goes to (a bin, a bed "
                   "corner), mm",
        "purge_y": "Generic filament changer: Y of the purge spot, mm",
        "standby_delta": "Generic tool change: the old nozzle cools by this much while it waits "
                         "(e.g. -40 °C); 0 = stays hot",
        "shape": "Rectangular plate, or a round one (a delta): X and Y are then the circle's "
                 "diameter",
        "origin": "Where the printer's X0 Y0 is: the front-left corner (most printers), the "
                  "centre (deltas) or somewhere else",
        "origin_x": "Where X0 is, in mm from the bed's left edge",
        "origin_y": "Where Y0 is, in mm from the bed's front edge",
        "prime": "How the generic start primes the nozzle: a line along the front edge, an "
                 "arc along a round bed's rim, or nothing",
        "leveling": "Bed leveling in the generic start: the firmware's usual command, none "
                    "(the machine keeps its own calibration) or your own command",
        "leveling_cmd": "Your bed leveling command (e.g. G29, BED_MESH_CALIBRATE)",
        "progress": "Write M73 progress lines so the printer's display shows the progress. "
                    "Turn off for firmware that does not know M73",
        "heaters": "Extra heaters the start G-code heats and the end G-code switches off",
        "label": "Name of the printer in the list",
        "vendor": "Maker: printers are grouped by it in the list",
        "bed_x": "Width of the build plate (X), in mm",
        "bed_y": "Depth of the build plate (Y), in mm",
        "height": "Highest printable height (Z), in mm",
        "nozzle": "Nozzle diameter, in mm",
        "firmware": "The firmware flavour: decides commands for pauses, fans, progress",
        "model_id": "Bambu only: the printer's model id for .gcode.3mf files (e.g. C12 for the "
                    "P1S), so the printer accepts the file",
        "use_exclude": "A rectangle on the bed that must stay free (purge chute, cutter): "
                       "the export refuses paths that print into it",
        "ex_x0": "Left edge of the no-print rectangle, in mm",
        "ex_y0": "Front edge of the no-print rectangle, in mm",
        "ex_x1": "Right edge of the no-print rectangle, in mm",
        "ex_y1": "Back edge of the no-print rectangle, in mm",
        "start_text": "The start G-code: heating, homing, purge. Runs before the print",
        "end_text": "The end G-code: cooling, parking, motors off. Runs after the print",
    },
}

ENUMS = {
    "GCG_Material": {
        "type": {},          # filled below from GCG_Settings.filament
    },
    "GCG_PrinterEdit": {
        "shape": {"RECT": "A rectangular plate", "ROUND": "A round plate (delta printers)"},
        "origin": {"CORNER": "X0 Y0 at the front-left corner (most printers)",
                   "CENTER": "X0 Y0 in the middle of the bed (deltas, some big printers)",
                   "CUSTOM": "X0 Y0 somewhere else: enter where"},
        "prime": {"auto": "A purge line on a rectangular bed, a purge arc on a round one",
                  "line": "Two passes along the front edge",
                  "arc": "An arc along the front of a round bed's rim",
                  "none": "No priming (the machine or the skirt does it)"},
        "leveling": {"FIRMWARE": "The firmware's usual command (G29, BED_MESH_CALIBRATE...)",
                     "NONE": "No leveling: the printer keeps its own calibration",
                     "CUSTOM": "Your own command"},
        "firmware": {"bambu": "Bambu Lab printers (X1, P1, A1, H2): Bambu's own commands, "
                              ".gcode.3mf files",
                     "marlin": "Marlin: most Creality, Elegoo, Anycubic, Sovol and other "
                               "printers",
                     "klipper": "Klipper: Voron, Elegoo Neptune 4, Sovol SV08, QIDI and "
                                "other Klipper machines",
                     "prusa_buddy": "Prusa MK4, MINI, XL, CORE One (Buddy board)",
                     "prusa_einsy": "Prusa MK3 and older (Einsy board)",
                     "rrf": "RepRapFirmware: Duet boards"},
    },
    "GCG_Settings": {
        "lat_diagonals": {"ALT": "Rising one way, then the other, cell by cell (a zigzag)",
                          "SAME": "Always rising the same way"},
        "calib_combine": {"ONE": "One setting at a time, the others as set: a row per value",
                          "ALL": "Every combination of the tested values: a row each"},
        "bed_shape": {"RECT": "A rectangular plate", "ROUND": "A round plate (delta printers)"},
        "bed_origin": {"CORNER": "X0 Y0 at the front-left corner (most printers)",
                       "CENTER": "X0 Y0 in the middle of the bed (deltas)",
                       "CUSTOM": "X0 Y0 somewhere else: enter where"},
        "units": {"MM": "1 Blender unit = 1 mm: the model's numbers are millimetres "
                        "(recommended)",
                  "SCENE": "Follow the scene's unit settings (Scene Properties > Units)",
                  "CM": "1 Blender unit = 1 cm: a model 10 units tall prints 100 mm tall",
                  "M": "1 Blender unit = 1 m: a model 0.1 units tall prints 100 mm tall"},
        "filament": {"PLA": "Easy, stiff, low warp. ~210 °C, bed 60 °C, fan full",
                     "PETG": "Tougher and a bit flexible. ~240 °C, bed 70-80 °C, fan medium",
                     "ABS": "Heat resistant, warps: needs an enclosure. ~250 °C, bed 100 °C, "
                            "little fan",
                     "ASA": "Like ABS but UV resistant (outdoors). ~250 °C, bed 100 °C",
                     "TPU": "Rubbery and flexible. Print slowly. ~225 °C",
                     "PA": "Nylon: strong and tough, absorbs water (keep dry). ~270 °C",
                     "PVA": "Dissolves in water: for supports",
                     "CLAY": "Clay, paste, concrete: nothing is heated (no temperature "
                             "commands), no flow limit. Usually with Min Layer Time on",
                     "PHA": "Biodegradable (soil, water). Melts slowly: max about 6 mm³/s. "
                            "~220 °C, bed 55 °C",
                     "PLA-WOOD": "PLA with wood fibres: rougher, takes up water. Use a 0.6 mm "
                                 "nozzle or larger if it clogs. ~220 °C",
                     "CUSTOM": "Your own values below"},
        "mode": {"SPIRAL": "Vase mode: one seamless spiral up the outer wall, one line thick. "
                           "Fast, no seam, open top",
                 "SHELL": "Flat layers of walls only, as many as 'Walls' says. The mode for "
                          "textured shells and vases with thicker walls",
                 "SOLID": "A normal slicer print: walls, solid top and bottom, infill inside",
                 "WIRE_RINGS": "Wireframe: horizontal rings every few mm joined by struts "
                               "(pick a pattern), or the model's own edges, printed into "
                               "the air",
                 "WIRE_LATTICE": "A lattice through the model's points (a regular 3D grid "
                                 "or a point cloud), joined by a motif",
                 "CURVE": "Your curve or edge chain IS the toolpath. Point attributes set "
                          "flow, speed, pauses and travels (Geometry Nodes can make them)"},
        "wall_order": {"INNER_FIRST": "Inner walls first, outer last: the outer wall leans "
                                      "on the inner ones, cleaner surface",
                       "OUTER_FIRST": "Outer wall first: more exact outer size, can be "
                                      "rougher on overhangs"},
        "infill_pattern": {"RECTILINEAR": "Parallel lines, turned 90° every layer. Fast, "
                                          "good all-round",
                           "GRID": "Lines in both directions on every layer. Stronger; the "
                                   "nozzle crosses its own lines",
                           "TRIANGLES": "Three directions 60° apart: stiff in the plane",
                           "CUBIC": "Three directions that shift with height into 3D cubes: "
                                    "strong in every direction",
                           "GYROID": "Smooth waves, equally strong in every direction; "
                                     "looks great through clear material",
                           "CONCENTRIC": "Rings that follow the outline: for flexible parts",
                           "LINES": "One direction on every layer: fastest, weakest"},
        "adhesion": {"NONE": "Nothing extra around the part",
                     "SKIRT": "Loops around the part, not touching it: primes the nozzle and "
                              "shows the first layer is good",
                     "BRIM": "Lines touching the part on the first layer: more grip, against "
                             "warping and for small feet",
                     "BOTH": "A brim on the part and a skirt around that"},
        "seam": {"NEAREST": "Every layer starts where the last one did: the seam is one tidy "
                            "line up the part",
                 "SHORTEST": "Every layer starts where the nozzle happens to be: fastest, the "
                             "seam spots scatter",
                 "REAR": "Every layer starts at the back (largest Y), out of sight from the "
                         "front",
                 "SHARPEST": "Hidden in the sharpest inward corner of each layer",
                 "RANDOM": "A random spot on every layer: no seam line, small dots all over",
                 "OBJECT": "Nearest to the Seam Object you pick"},
        "support_type": {"NORMAL": "Straight columns of lines under every overhang: sturdy, "
                                   "simple, uses more material",
                         "TREE": "Branches from small tips that lean and merge into trunks: "
                                 "less material, fewer marks, easy to remove"},
        "support_pattern": {"CROSS": "Lines turned 90° on every layer: stiffer columns",
                            "LINES": "Lines in one direction: easiest to remove"},
        "wire_structure": {"RINGS": "Horizontal rings every few mm, joined by struts in "
                                    "the pattern you pick",
                           "EDGES": "The model's own edges become strands, printed bottom-up "
                                    "from the bed (any mesh)"},
        "strut_layout": {"SPACING": "Struts from Strut Spacing: their number halves or "
                                    "doubles as the rings get smaller or larger",
                         "COUNT": "The same number of struts at every height: each one runs "
                                  "from the bottom to the top"},
        "strut_tight": {"MERGE": "Where they get too close, every second strut ends on an "
                                 "apex (or every third, ...): fewer struts only there, the "
                                 "rest of the pattern stays",
                        "SHORTER": "Where they get closer, the rings get shorter too: every "
                                   "cell keeps its shape, just smaller (down to about two "
                                   "strand widths, then struts merge)",
                        "KEEP": "Print the struts as set even where the hot end cannot "
                                "clear them (see the collisions)"},
        "wire_density_mode": {"BOTH": "Every step halves the strut spacing AND the ring "
                                      "height: the struts keep their angle, every step is "
                                      "as printable as the base pattern",
                              "SPACING": "Every step halves only the strut spacing, the ring "
                                         "height stays: struts get steeper (steps the hot end "
                                         "cannot print are left out; raise Strut Spacing)"},
        "wire_pattern": {"VERTICAL": "Each strut goes straight up, then down at a slant to "
                                     "the next: N-shaped, columns of struts",
                         "ZIGZAG": "Up and down at the same slant: every peak carries the "
                                   "low point of the next height, a diamond net that holds "
                                   "without rings",
                         "TWISTED": "All struts lean the same way along the ring: a "
                                    "twisted, helical look (Lean)",
                         "DIAMOND": "The lean changes direction at every height: crossing "
                                    "struts form diamonds (Lean)"},
        "adaptive_mode": {"REGION": "Thin part-layers only where the wall leans too far, "
                                    "full height everywhere else",
                          "WHOLE": "Each whole layer as thick as its most leaning spot "
                                   "allows (simplest, slower on mixed shapes)"},
        "wire_mode": {"TRUSS": "V-struts up to the band above and down to the next point, "
                               "horizontal lines where nothing above is in reach (the 2_4 "
                               "motif)",
                      "LATTICE": "Every line between neighbours, the lowest one first",
                      "FLOORS": "Per band: the horizontal net first, then the struts up to "
                                "the next band. The most predictable order on regular grids",
                      "PILLARS": "Per band: the vertical struts first, then the diagonal "
                                 "braces; the horizontal lines bridge between the pillar "
                                 "tops. For large overhanging areas"},
        "lat_unsupported": {"SUPPORT": "Add a support strut from a held point below (or a "
                                       "column from the bed); skip the line if neither fits",
                            "SKIP": "Leave the line out (red in the preview)",
                            "ANYWAY": "Print it in the air (with a warning)"},
        "color_by": {"FEATURE": "What each line is: outer wall, inner wall, infill, skirt, ...",
                     "SPEED": "Real print speed after every slowdown, mm/s",
                     "FLOW": "Extrusion multiplier (1.0 = normal)",
                     "VOLUMETRIC": "Plastic melted per second, mm³/s: find spots that ask "
                                   "too much of the hot end",
                     "WIDTH": "Line width, mm",
                     "HEIGHT": "Height above the bed, mm",
                     "LAYER_TIME": "How long each layer takes: short layers may not cool",
                     "DISPLACE": "How far the effects moved each point, mm",
                     "MASK": "Where the selected effect works (its weight 0-1)",
                     "OVERHANG": "How much of each line hangs in the air, % (the model's own "
                                 "and the texture's)",
                     "MATERIAL": "Which material each line prints in (Slice Settings > "
                                 "Materials)"},
        "display": {"EXTRUSION": "Lines as wide and tall as they print, like a slicer preview",
                    "LINES": "Thin lines: fastest for very big paths"},
        "export_mode": {"STANDALONE": "Complete G-code made by GCODE GEN: heat, home, purge, "
                                      "your path, end. For any printer",
                        "REFERENCE": "Your path put into a file you sliced in your usual "
                                     "slicer: keeps the printer's own start, calibration and "
                                     "end (best for Bambu)",
                        "GEOMETRY": "Only the path, as the ;GH file the CustomGcode merger "
                                    "reads"},
    },
    "GCG_Effect": {
        "type": {"DISPLACE": "Move the points sideways (or along X, Y, Z): fuzzy skin, ribs, "
                             "textures",
                 "FLOW": "Extrude more or less plastic: thicker or thinner lines where it acts",
                 "SPEED": "Print faster or slower where it acts",
                 "PAUSE": "Stop and wait at points: to let strands cool, or for you",
                 "ZOFFSET": "Move points up and down: non-planar, wavy layers. Travels are "
                            "lifted over what this raises",
                 "WIDTH": "Make lines wider or narrower (the extrusion follows)",
                 "SMOOTH": "Calm a jagged path by evening out its points",
                 "OPEN": "Leave the wall open where the pattern or painting says: pores, "
                         "windows, honeycomb lace. The nozzle moves across without "
                         "extruding; nothing is left hanging in the air"},
        "mask": {"ALL": "The whole path (only 'Acts On' limits it)",
                 "VGROUP": "Where a vertex group is painted on the model (Weight Paint)",
                 "ATTRIBUTE": "Where a float or colour attribute of the model says so: "
                              "Geometry Nodes can make it",
                 "ATTRACTOR": "Near an object: full effect at it, fading out to the radius",
                 "HEIGHT": "A ramp from one height to another",
                 "LAYERS": "Only a range of layers",
                 "TEXTURE": "Where a Blender texture is bright (Clouds, Voronoi, ...): make "
                            "one with New, edit it in the Texture tab"},
        "pattern": {"CONSTANT": "The same everywhere: only the 'Where' weight shapes it",
                    "NOISE": "Rough and random from point to point: fuzzy skin",
                    "SMOOTH_NOISE": "Soft, organic blobs (3D noise)",
                    "WAVE": "A smooth sine wave along the path or around the object",
                    "ZIGZAG": "A sharp triangle wave",
                    "SQUARE": "A wave that jumps between in and out",
                    "IMAGE": "An image on the model's UVs: bright = full effect",
                    "TEXTURE": "A Blender procedural texture sampled at each point",
                    "HONEYCOMB": "Honeycomb cells standing on a point, so their tops close "
                                 "at a printable slope: strongest in the cell centres"},
        "layer_mode": {"TWIST": "Turn the wave by 'Shift / Layer' on every layer: twisted "
                                "ribs",
                       "ALTERNATE": "Flip the wave to the other side every N layers: each "
                                    "layer bulges where the one below dips, like a chain "
                                    "stitch"},
        "follow": {"SKIN": "Only the lines the effect acts on move. The inner walls keep the "
                           "model's shape and support the textured skin (the usual fuzzy skin)",
                   "WALLS": "Every inner wall moves with the outer wall next to it: all walls "
                            "carry the texture, stay parallel and never cross",
                   "ALL": "Inner walls follow, and the infill ends that meet them move too"},
        "direction": {"NORMAL": "Straight out of the wall, level (the usual for textures)",
                      "MESH_NORMAL": "Along the model's surface direction: tilted on slopes",
                      "RADIAL": "Away from the centre of each layer",
                      "Z": "Up and down", "X": "Along X", "Y": "Along Y"},
        "bias": {"BOTH": "The pattern pushes out and pulls in",
                 "OUT": "Only outwards (the wall gets thicker, never thinner)",
                 "IN": "Only inwards"},
        "wave_along": {"PATH": "Wavelength in mm along the path",
                       "ANGLE": "A whole number of waves around the object: ribs that line "
                                "up from layer to layer"},
        "falloff": {"SMOOTH": "Eases in and out", "LINEAR": "Even fade",
                    "SHARP": "Strong close to the attractor, drops quickly",
                    "CONSTANT": "Full strength inside the radius, nothing outside"},
        "features": {"OUTER": "The visible outer wall", "INNER": "The walls behind it",
                     "SPIRAL": "The vase-mode spiral", "RING": "Wireframe rings",
                     "STRUT": "Wireframe struts", "CUSTOM": "An authored path",
                     "INFILL": "Sparse infill", "SOLID": "Solid top / bottom layers"},
    },
}


# a material's type: the same words as the single filament
ENUMS["GCG_CalibFeedback"] = {
    "rating": {"NONE": "Not rated yet", "GOOD": "Printed as it should",
               "MID": "Printed, but not well (sagged, thin, partly held)",
               "BAD": "Failed (fell, snapped, did not hold)"}}
ENUMS["GCG_Material"]["type"] = {k: v for k, v in ENUMS["GCG_Settings"]["filament"].items()
                                 if k != "CUSTOM"}
# the Material effect
ENUMS["GCG_Effect"]["type"]["MATERIAL"] = ("Print in another material where the weight reaches "
                                           "the Threshold (Slice Settings > Materials)")


def _with_tips(items, tips):
    out = []
    for it in items:
        it = tuple(it)
        if len(it) >= 3 and it[0] in tips:
            it = (it[0], it[1], tips[it[0]]) + it[3:]
        out.append(it)
    return out


def apply(classes):
    """Put the descriptions on the classes' property annotations (before
    they are registered)."""
    for cls in classes:
        tips = TIPS.get(cls.__name__, {})
        enums = ENUMS.get(cls.__name__, {})
        ann = getattr(cls, "__annotations__", {})
        for name, prop in ann.items():
            kw = getattr(prop, "keywords", None)
            if kw is None:
                continue
            if name in tips:
                kw["description"] = tips[name]
            if name in enums and isinstance(kw.get("items"), (list, tuple)):
                kw["items"] = _with_tips(kw["items"], enums[name])
