"""The sidebar, tab "GCODE GEN". One numbered, coloured panel per step:

1 Printer  2 Analyze  3 Settings  4 Slice  5 Modify  6 Preview  7 Export

Pictures are kept for what a picture says better than text: the print
volume with the model in it, and a sketch of the chosen slicing mode whose
numbered markers stand in front of the matching settings. Everything else is
short text with icons, red where something needs attention.
"""

import bpy
import numpy as np

from ..core import gcode, printers
from ..core.effects import profile_curve
from ..core.toolpath import F, FEATURES
from . import bridge, graphs, props, state
from .operators import PRESETS, _wrap as _wrap_text


_MASKS = {}


class Tab:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "GCODE GEN"


class Step(Tab):
    digit = '1'
    colour = 'PRINTER'

    def draw_header(self, context):
        key = f"badge {self.digit} {self.colour}"
        self.layout.label(text="", icon_value=graphs.icon(
            key, lambda: graphs.badge(self.digit, graphs.COLOURS[self.colour])))


class Sub(Tab):
    """A sub-panel with a colour-coded pictogram in its header; toggle names
    a setting shown as a checkbox there (the whole panel on / off);
    glyph_for(context) may pick the pictogram from the settings. The header
    is made per class (it only reads the class's own constants)."""
    glyph = "SPEEDS"
    toggle = None
    glyph_for = None

    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        kind0, toggle, pick = cls.glyph, cls.toggle, cls.glyph_for

        def draw_header(self, context):
            kind = pick(context) if pick else kind0
            row = self.layout.row(align=True)
            if toggle:
                row.prop(context.scene.gcg, toggle, text="")
            row.label(text="", icon_value=graphs.icon(f"glyph {kind}", lambda: graphs.glyph(kind)))
        cls.draw_header = draw_header


def _split(layout):
    layout.use_property_split = True
    layout.use_property_decorate = False


def tiles(layout, context, pictures):
    """A row of square pictures across the sidebar, captions underneath."""
    ui = context.preferences.system.ui_scale or 1.0
    room = context.region.width - 44 * ui
    count = max(len(pictures), 1)
    scale = max(room / count / (20 * ui) - 0.35, 1.5)
    row = layout.row(align=True)
    for pic, _ in pictures:
        row.template_icon(icon_value=pic, scale=scale)
    if any(cap for _, cap in pictures):
        row = layout.row(align=True)
        row.scale_y = 0.7
        for _, cap in pictures:
            c = row.row()
            c.alignment = 'CENTER'
            c.label(text=cap)


def picture(layout, context, pic, fraction=1.0):
    """One square picture, as wide as the sidebar (times fraction)."""
    ui = context.preferences.system.ui_scale or 1.0
    room = (context.region.width - 44 * ui) * fraction
    row = layout.row()
    row.alignment = 'CENTER'
    row.template_icon(icon_value=pic, scale=max(room / (20 * ui) - 0.35, 3.0))


def num(n):
    """Icon: the numbered marker n (as drawn in the mode sketch)."""
    return graphs.icon(f"num {n}", lambda: graphs.badge(str(n), graphs.MARK))


def swatch(code):
    col = dict((c, rgb) for c, _, rgb in FEATURES).get(code, (0.7, 0.7, 0.7))

    def make():
        img = np.zeros((32, 32, 4), np.float32)
        img[4:28, 4:28, :3] = col
        img[4:28, 4:28, 3] = 1.0
        return img
    return graphs.icon(f"swatch {code}", make)


def mat_swatch(rgb):
    """Icon: a square of a material's colour."""
    col = tuple(round(float(c), 3) for c in rgb[:3])

    def make():
        img = np.zeros((32, 32, 4), np.float32)
        img[3:29, 3:29, :3] = col
        img[3:29, 3:29, 3] = 1.0
        return img
    return graphs.icon(f"matsw {col}", make)


def marked(layout, n, data, prop, **kw):
    """A setting with its marker number in front."""
    row = layout.row(align=True)
    row.label(text="", icon_value=num(n))
    row.prop(data, prop, **kw)
    return row


def _texture_ui(col, e):
    """Texture picker: New makes a Clouds texture and opens it in the Texture
    tab of the Properties editor, the pencil opens the current one there."""
    row = col.row(align=True)
    row.template_ID(e, "texture", new="gcg.texture_new")
    if e.texture is not None:
        row.operator("gcg.texture_show", text="", icon='GREASEPENCIL')
    col.prop(e, "tex_scale")


def item(layout, icon, text, alert=False):
    r = layout.row()
    r.alert = alert
    r.label(text=text, icon=icon)
    return r


def bar(layout, factor, text):
    """A native progress bar (Blender 4+), plain text otherwise."""
    if hasattr(layout, "progress"):
        layout.progress(factor=float(np.clip(factor, 0.0, 1.0)), type='BAR', text=text)
    else:
        layout.label(text=text)


def _big(layout, op, icon, text=None):
    row = layout.row()
    row.scale_y = 1.5
    if text is None:
        row.operator(op, icon=icon)
    else:
        row.operator(op, icon=icon, text=text)


def _messages(layout):
    for level, text in state.MESSAGES[-3:]:
        layout.label(text=text, icon='ERROR' if level == 'ERROR' else 'INFO')


def _visible(c):
    """The filament colour, lifted when it is too dark to read on the panel."""
    lum = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    if lum >= 0.35:
        return c
    t = (0.35 - lum) / 0.35
    return tuple(c[i] * (1 - t) + 0.62 * t for i in range(3)) + (1.0,)


def model_bbox(context):
    """Bounding box of what will be printed (the path if sliced, else the
    analysed model), in mm, or None."""
    tp = state.FINAL
    if tp is not None and len(tp.pos):
        pr = tp.printing()
        if pr.any():
            P = tp.pos[pr]
            return P.min(axis=0), P.max(axis=0)
    a = state.ANALYSIS
    if a and not a.get("empty"):
        return np.array(a["bbox_min"]), np.array(a["bbox_max"])
    return None


def model_cloud(context):
    """Points with normals (mm) to draw the model in the print volume: the
    printed path when sliced, else the analysed model's surface. Returns
    (key, (points, normals)) or (None, None). Reads only what is in memory."""
    tp = state.FINAL
    if tp is not None and len(tp.pos):
        pr = tp.printing()
        idx = np.nonzero(pr)[0]
        if len(idx):
            key = ("path", len(tp.pos), round(float(tp.pos[idx[-1], 2]), 3))

            def make():
                sel = idx[:: max(len(idx) // 60000, 1)]
                return tp.pos[sel], tp.normal[sel]
            return key, make
    am = state.ANALYSIS_MESH
    g = context.scene.gcg
    if am is not None and g.source is not None and g.source.name == am.get("name"):
        key = ("mesh", am["name"], len(am["verts"]), id(am))

        def make():
            v = am["verts"] / am["unit"]
            t = am["tris"]
            a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
            n = np.cross(b - a, c - a)
            area = np.linalg.norm(n, axis=1)
            if area.sum() <= 0:
                return np.zeros((0, 3)), np.zeros((0, 3))
            rng = np.random.default_rng(1)
            k = 40000
            pick = rng.choice(len(t), k, p=area / area.sum())
            r1 = np.sqrt(rng.random(k))[:, None]
            r2 = rng.random(k)[:, None]
            pts = a[pick] * (1 - r1) + b[pick] * (r1 * (1 - r2)) + c[pick] * (r1 * r2)
            return pts, n[pick]
        return key, make
    return None, None


# ------------------------------------------------------------------ title
class GCG_PT_title(Tab, bpy.types.Panel):
    """The tool's name, and the eye that turns it on and off in the viewport"""
    bl_label = "GCODE GEN"
    bl_order = 0
    bl_options = {'HIDE_HEADER'}

    def draw(self, context):
        g = context.scene.gcg
        row = self.layout.row(align=True)
        row.scale_y = 1.35
        row.label(text="GCODE GEN", icon_value=graphs.icon(
            "logo", lambda: graphs.badge("G", graphs.COLOURS["SLICE"])))
        sub = row.row(align=True)
        sub.alignment = 'RIGHT'
        if g.tool_on:
            sub.prop(g, "show_hud", text="", icon='RESTRICT_SELECT_OFF' if g.show_hud
                     else 'RESTRICT_SELECT_ON', emboss=False)
        sub.prop(g, "tool_on", text="", icon='HIDE_OFF' if g.tool_on else 'HIDE_ON', emboss=False)


class GCG_PT_view_quick(bpy.types.Panel):
    """The viewport's view switch (next to the slice button): how the sliced
    path is shown. Everything else is in 6 Preview."""
    bl_label = "View"
    bl_idname = "GCG_PT_view_quick"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'HEADER'
    bl_ui_units_x = 11

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        lay.label(text="Toolpath View", icon='HIDE_OFF')
        lay.row().prop(g, "display", expand=True)
        lay.prop(g, "color_by", text="")
        col = lay.column(align=True)
        r = col.row(align=True)
        r.prop(g, "show_overlay", text="Path", toggle=True, icon='OUTLINER_DATA_CURVE')
        r.prop(g, "show_travel", text="Travel", toggle=True, icon='TRACKING')
        r = col.row(align=True)
        r.prop(g, "layer_only", text="Only Layer", toggle=True, icon='SNAP_FACE')
        r.prop(g, "dim_lower", text="Dim Below", toggle=True, icon='MOD_MASK')
        r = col.row(align=True)
        r.prop(g, "show_bed", text="Volume", toggle=True, icon='MESH_GRID')
        r.prop(g, "show_legend", text="Legend", toggle=True, icon='INFO')


# ------------------------------------------------------------------ 1 Printer
class GCG_PT_printer(Step, bpy.types.Panel):
    bl_label = "Printer"
    bl_order = 0
    digit, colour = '1', 'PRINTER'

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        p = printers.get(g.printer_slug)
        row = lay.row(align=True)
        row.prop(g, "printer", text="")
        row.operator("gcg.printer_edit", text="", icon='PREFERENCES').new = False
        row.operator("gcg.printer_edit", text="", icon='ADD').new = True
        if p.get("user"):
            row.operator("gcg.printer_remove", text="",
                         icon='LOOP_BACK' if p.get("builtin") else 'TRASH')
        row.operator("gcg.import_profile", text="", icon='IMPORT')
        # print profiles of this printer (extruder + nozzle + material)
        from ..core import profiles
        row = lay.row(align=True)
        row.prop(g, "profile", text="", icon='PRESET')
        row.operator("gcg.profile_save", text="", icon='FILE_TICK')
        if (profiles.get(g.profile_id) or {}).get("user"):
            row.operator("gcg.profile_remove", text="", icon='TRASH')
        pr = profiles.get(g.profile_id)
        if pr and pr.get("notes"):
            col = lay.column(align=True)
            for k, note in enumerate(n for n in pr["notes"].split("; ") if n):
                for j, line in enumerate(_wrap_text(note, 48)):
                    col.label(text=line, icon='INFO' if j == 0 else 'BLANK1')
                if k >= 3:
                    break
        rnd = g.bed_shape == "ROUND"
        shape = "round" if rnd else "rect"
        bb = model_bbox(context)
        ckey, cmake = model_cloud(context)
        mcol = tuple(g.filament_colour[:3]) + (1.0,)
        key = ("vol", g.bed_x, g.bed_y, g.bed_z, g.printer_slug, g.bed_shape, g.bed_origin,
               g.origin_x, g.origin_y,
               None if bb is None else tuple(np.round(np.concatenate(bb), 1)), ckey,
               tuple(round(c, 2) for c in mcol))
        origin = props.origin_offset(g)
        pic = graphs.icon(str(key), lambda: graphs.volume_axo(
            g.bed_x, g.bed_y, g.bed_z, None if bb is None else (tuple(bb[0]), tuple(bb[1])),
            p.get("exclude"), cmake() if cmake else None, _visible(mcol),
            round_bed=rnd, origin=origin))
        picture(lay, context, pic, 0.82)
        if bb is not None:
            size = bb[1] - bb[0]
            fits = printers.bbox_fits(bb[0], bb[1], g.bed_x, g.bed_y, g.bed_z, shape)
            item(lay, 'CHECKMARK' if fits else 'ERROR',
                 (f"Fits: {size[0]:.0f} x {size[1]:.0f} x {size[2]:.0f} mm" if fits else
                  f"Does not fit: {size[0]:.0f} x {size[1]:.0f} x {size[2]:.0f} mm "
                  f"(or not on the bed)"), alert=not fits)
        col = lay.column(align=True)
        row = col.row(align=True)
        row.prop(g, "bed_x", text="Ø X" if rnd else "X")
        row.prop(g, "bed_y", text="Ø Y" if rnd else "Y")
        row.prop(g, "bed_z", text="Z")
        row = col.row(align=True)
        row.prop(g, "bed_shape", text="")
        row.prop(g, "bed_origin", text="")
        if g.bed_origin == "CUSTOM":
            row = col.row(align=True)
            row.prop(g, "origin_x", text="X0 at")
            row.prop(g, "origin_y", text="Y0 at")
        row = lay.row(align=True)
        row.prop(g, "nozzle_diameter")
        row.label(text=printers.firmware(p["firmware"])["label"], icon='SETTINGS')
        st = printers.gcode_status(g.printer_slug)
        if st["verified"]:
            item(lay, 'CHECKMARK', "Start/end G-code: " + {
                "sliced": "from a sliced file", "imported": "from your slicer profile",
                "bambu_studio": "Bambu Studio's own"}.get(
                    st["start"], "your own"))
        elif st["start"] == "vendor":
            r = lay.row(align=True)
            r.label(text=f"Start G-code: {p.get('vendor', 'maker')}'s sequence", icon='INFO')
            r.operator("gcg.printer_edit", text="Check", icon='PREFERENCES').new = False
        else:
            r = lay.row(align=True)
            r.label(text="Generic start G-code", icon='INFO')
            r.operator("gcg.printer_edit", text="Set Up", icon='PREFERENCES').new = False
        row = lay.row(align=True)
        row.prop(g, "units", text="")
        row.operator("gcg.setup_scene", text="", icon='PREFERENCES')
        row.operator("gcg.view_bed", text="", icon='VIEW_PERSPECTIVE')


class GCG_PT_filament(Sub, bpy.types.Panel):
    bl_label = "Filament"
    glyph = "FILAMENT"
    bl_parent_id = "GCG_PT_printer"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        r = lay.row(align=True)
        r.label(text=f"AMS slot {g.filament_slot}" if g.filament_slot else "No AMS slot",
                icon='PACKAGE')
        r.operator("gcg.use_slot", text="From Slot", icon='VIEWZOOM').target = "FILAMENT"
        _split(lay)
        lay.prop(g, "filament")
        col = lay.column(align=True)
        col.prop(g, "nozzle_temp", text="Nozzle °C")
        col.prop(g, "nozzle_temp_first", text="First Layer")
        col = lay.column(align=True)
        col.prop(g, "bed_temp", text="Bed °C")
        col.prop(g, "bed_temp_first", text="First Layer")
        if len(g.heaters):
            col = lay.column(align=True)
            for h in g.heaters:
                col.prop(h, "temp", text=f"{h.label} °C")
            col.label(text="0 °C = not heated", icon='INFO')
        col = lay.column(align=True)
        col.prop(g, "fan_speed")
        col.prop(g, "fan_first_layer")
        col = lay.column(align=True)
        col.prop(g, "filament_diameter")
        col.prop(g, "filament_density")
        col.prop(g, "max_volumetric")
        lay.prop(g, "filament_colour")


class GCG_PT_ams(Sub, bpy.types.Panel):
    """What is loaded in this printer's AMS units: each slot's filament, stored with the
    printer. Materials and the filament pick a slot; the file names the slot's filament so
    the printer's mapping finds it"""
    bl_label = "AMS Slots"
    glyph = "FILAMENT"
    bl_parent_id = "GCG_PT_printer"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        from . import ams
        g = context.scene.gcg
        lay = self.layout
        if not len(g.ams_slots):
            lay.operator("gcg.ams_load", icon='ADD')
            return
        p = printers.get(g.printer_slug)
        lay.label(text=f"Loaded in: {p['label']}", icon='DISK_DRIVE')
        lay.prop(g, "ams_units")
        nz = ams.nozzle_count(g)
        names = printers.tool_setup(g.printer_slug).get("names") or []
        bambu = p.get("firmware") == "bambu"
        cur, col = None, None
        for s in g.ams_slots:
            unit = "EXT" if s.key.startswith("EXT") else s.key[0]
            if unit != cur:
                cur = unit
                box = lay.box()
                hr = box.row(align=True)
                if unit == "EXT":
                    hr.label(text="External spool" + ("s" if nz > 1 else ""), icon='DOT')
                else:
                    hr.label(text=f"AMS {unit}", icon='PACKAGE')
                    if nz > 1:
                        u = ams.UNITS.index(unit)
                        hr.prop(g, "ams_nozzle", index=u, text="Nozzle")
                        n_ = int(g.ams_nozzle[u])
                        hr.label(text=names[n_] if n_ < len(names) else "")
                col = box.column(align=True)
            r = col.row(align=True)
            r.prop(s, "show", text="", icon='TRIA_DOWN' if s.show else 'TRIA_RIGHT', emboss=False)
            if s.loaded:
                r.label(text=s.key, icon_value=mat_swatch(s.colour))
                r.label(text=s.name or s.preset or props.FILAMENT_LABELS.get(s.type, s.type))
            else:
                r.label(text=s.key, icon='BLANK1')
                r.label(text="empty")
            r.prop(s, "loaded", text="")
            if not s.show:
                continue
            b = col.box()
            _split(b)
            if bambu:
                rr = b.row(align=True)
                rr.label(text=s.preset or "no preset", icon='PRESET')
                rr.operator("gcg.ams_preset", text="Preset", icon='VIEWZOOM').slot = s.key
            b.prop(s, "name")
            b.prop(s, "type")
            b.prop(s, "colour")
            c = b.column(align=True)
            c.prop(s, "nozzle_temp")
            c.prop(s, "nozzle_temp_first")
            c = b.column(align=True)
            c.prop(s, "bed_temp")
            c.prop(s, "bed_temp_first")
            c = b.column(align=True)
            c.prop(s, "flow")
            c.prop(s, "max_volumetric")
            c.prop(s, "density")
            if bambu:
                b.prop(s, "filament_id")
        if bambu:
            col = lay.column(align=True)
            for j, line in enumerate(_wrap_text(ams.explain(), 36)):
                col.label(text=line, icon='INFO' if j == 0 else 'BLANK1')
        lay.operator("gcg.printer_duplicate", text="Same Model, Other AMS: Duplicate", icon='DUPLICATE')


# ------------------------------------------------------------------ 2 Analyze
class GCG_PT_analyze(Step, bpy.types.Panel):
    bl_label = "Analyze"
    bl_order = 1
    digit, colour = '2', 'ANALYZE'

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        row = lay.row(align=True)
        row.prop(g, "source", text="")
        row.operator("gcg.use_selected", text="", icon='EYEDROPPER')
        row = lay.row(align=True)
        row.operator("gcg.place_on_bed", icon='SNAP_FACE_CENTER')
        row.operator("gcg.analyze", icon='VIEWZOOM')
        a = state.ANALYSIS
        if not a or a.get("empty"):
            lay.label(text="Pick a model and press Analyze", icon='INFO')
            return
        sx, sy, sz = a["size"]
        col = lay.column(align=True)
        lo, hi = np.array(a["bbox_min"]), np.array(a["bbox_max"])
        shape = "round" if g.bed_shape == "ROUND" else "rect"
        # does it fit when centred, and does it fit where it is
        c = np.array([g.bed_x / 2, g.bed_y / 2, 0.0])
        half = np.array([sx / 2, sy / 2, 0.0])
        fits = printers.bbox_fits(c - half, c + half + np.array([0, 0, sz]),
                                  g.bed_x, g.bed_y, g.bed_z, shape)
        placed = printers.bbox_fits(np.array([lo[0], lo[1], 0.0]), np.array([hi[0], hi[1], 0.0]),
                                    g.bed_x, g.bed_y, g.bed_z, shape)
        item(col, 'CUBE', f"{sx:.1f} x {sy:.1f} x {sz:.1f} mm, {a['volume'] / 1000:.1f} cm³")
        if not fits:
            item(col, 'ERROR', "Larger than the print volume", alert=True)
        elif not placed or abs(lo[2]) > 0.01:
            item(col, 'INFO', "Fits, but is not on the bed: Place on Bed")
        else:
            item(col, 'CHECKMARK', "Fits the print volume and stands on the bed")
        if a["watertight"]:
            item(col, 'CHECKMARK', f"Closed mesh ({a['tris']:,} triangles)")
        else:
            n_bad = a['boundary_edges'] + a['nonmanifold_edges']
            item(col, 'ERROR', f"Mesh not closed ({n_bad:,} bad edges)", alert=True)
        if a["inside_out"]:
            item(col, 'ERROR', "Normals point inwards", alert=True)
        if a.get("small_contact"):
            item(col, 'ERROR', f"Tiny bed contact ({a['footprint']:.0f} mm²): use a brim",
                 alert=True)
        else:
            item(col, 'CHECKMARK', f"Bed contact {a['footprint'] / 100:.1f} cm²")
        # overhangs
        box = lay.box()
        bc = box.column(align=True)
        share = a["overhang_share"]
        hdr = bc.row(align=True)
        hdr.alert = a.get("needs_support", False)
        hdr.label(text=(f"Overhangs {share * 100:.0f}% of surface"
                        + (", needs support" if a.get("needs_support") else "")),
                  icon='ERROR' if a.get("needs_support") else 'MOD_SOLIDIFY')
        total = max(a["area"], 1e-9)
        for b in a.get("overhang_bands", []):
            if b["area"] <= 0:
                continue
            bar(bc, b["area"] / total / max(share, 1e-9) if share > 0 else 0,
                f"{b['from']:.0f}-{b['to']:.0f}°  {b['label']}  {b['area'] / 100:.1f} cm²")
        if a.get("overhang_z"):
            z0, z1 = a["overhang_z"]
            bc.label(text=f"Between Z {z0:.1f} and {z1:.1f} mm, steepest {a['max_overhang']:.0f}°")
        bc.prop(g, "show_overhang_mesh", toggle=True, icon='HIDE_OFF')
        col = lay.column(align=True)
        if a["multi_island_sections"]:
            item(col, 'INFO', "No vase mode (several islands)")
        else:
            item(col, 'CHECKMARK', "Vase mode possible")
        item(col, 'SORTTIME', f"~{a['est_layers']} layers")
        item(col, 'MOD_FLUIDSIM', f"Shell {a['est_shell_g']:.0f} g, solid {a['est_solid_g']:.0f} g")


# ------------------------------------------------------------------ 3 Settings
def diagram_params(g):
    return {
        "layer_height": g.layer_height, "first_layer_height": g.first_layer_height,
        "line_width": g.line_width if g.mode not in ("WIRE_RINGS", "WIRE_LATTICE") else g.strand_width,
        "walls": g.walls, "bottom_layers": g.bottom_layers, "top_layers": g.top_layers,
        "infill_density": g.infill_percent / 100.0,
        "adhesion": g.adhesion, "skirt_loops": g.skirt_loops, "skirt_distance": g.skirt_distance,
        "brim_lines": g.brim_lines, "brim_gap": g.brim_gap, "infill_pattern": g.infill_pattern,
        "point_spacing": g.point_spacing, "wire_height": g.wire_height,
        "wire_segments": g.wire_segments, "neighbors": g.neighbors,
        "wire_mode": g.wire_mode, "triangulate": g.triangulate, "clearance": g.clearance,
        "dwell_ms": g.dwell_ms, "nozzle_profile": g.nozzle_profile,
    }


class GCG_PT_settings(Step, bpy.types.Panel):
    bl_label = "Slice Settings"
    bl_order = 2
    digit, colour = '3', 'SETTINGS'

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        grid = lay.grid_flow(row_major=True, columns=3, even_columns=True, align=True)
        grid.prop(g, "mode", expand=True)
        m = g.mode
        dp = diagram_params(g)
        key = "mode " + m + " " + str(sorted((k, round(v, 4) if isinstance(v, float) else v)
                                             for k, v in dp.items()))
        picture(lay, context, graphs.icon(key, lambda: graphs.mode_diagram(m, dp)), 0.9)
        _split(lay)
        col = lay.column(align=True)
        if m in ("SHELL", "SOLID", "SPIRAL"):
            marked(col, 1, g, "layer_height")
            marked(col, 2, g, "first_layer_height")
            if m == "SPIRAL":
                marked(col, 3, g, "bottom_layers")
                marked(col, 4, g, "seam")
                if g.seam == "OBJECT":
                    col.prop(g, "seam_object")
                marked(col, 5, g, "point_spacing")
                col = lay.column(align=True)
                col.prop(g, "auto_width")
                sub = col.column(align=True)
                sub.enabled = not g.auto_width
                sub.prop(g, "line_width")
                col.prop(g, "flat_top")
                col.prop(g, "taper_end")
            else:
                r = marked(col, 3, g, "line_width")
                r.enabled = not g.auto_width
                col.prop(g, "auto_width")
                marked(col, 4, g, "walls")
                col.prop(g, "wall_order")
                if m == "SOLID":
                    col = lay.column(align=True)
                    marked(col, 5, g, "infill_percent")
                    col.prop(g, "infill_pattern")
                    col.prop(g, "infill_angle")
                    marked(col, 6, g, "top_layers")
                    marked(col, 7, g, "bottom_layers")
                    marked(col, 8, g, "seam")
                else:
                    marked(col, 5, g, "bottom_layers")
                    marked(col, 6, g, "seam")
                if g.seam == "OBJECT":
                    col.prop(g, "seam_object")
                col = lay.column(align=True)
                col.prop(g, "point_spacing")
            col = lay.column(align=True)
            col.prop(g, "corner_deg")
            col.prop(g, "close_gaps")
        elif m == "WIRE_RINGS":
            col.row(align=True).prop(g, "wire_structure", expand=True)
            if g.wire_structure == "EDGES":
                marked(col, 1, g, "wire_height", text="Band Height")
                marked(col, 3, g, "dwell_ms")
                marked(col, 4, g, "strand_width")
            else:
                marked(col, 1, g, "wire_height")
                marked(col, 2, g, "wire_segments")
                marked(col, 3, g, "dwell_ms")
                marked(col, 4, g, "strand_width")
                col.prop(g, "layer_height")
                col.prop(g, "seam")
        elif m == "WIRE_LATTICE":
            marked(col, 1, g, "wire_mode")
            marked(col, 2, g, "neighbors")
            marked(col, 3, g, "clearance")
            marked(col, 4, g, "dwell_ms")
            col.prop(g, "strand_width")
            col.label(text="Attributes: Point Attributes below",
                      icon='OUTLINER_DATA_POINTCLOUD')
        else:
            marked(col, 1, g, "attr_flow", text="Flow")
            marked(col, 2, g, "attr_speed", text="Speed")
            marked(col, 3, g, "attr_pause", text="Pause (ms)")
            marked(col, 4, g, "attr_travel", text="Travel (0/1)")
            col.prop(g, "curve_speed_is_factor")
            col.prop(g, "layer_height")
            col.prop(g, "line_width")
        if m in ("SPIRAL", "SHELL", "SOLID", "WIRE_RINGS"):
            row = lay.row(heading="Start Height")
            row.prop(g, "use_z_start", text="")
            sub = row.row()
            sub.enabled = g.use_z_start
            sub.prop(g, "z_start", text="")
        lay.prop(g, "use_mesh_normals")


def _num3(v):
    a = abs(v)
    if a >= 1000 or (0 < a < 0.01):
        return f"{v:.3g}"
    return f"{v:.3f}".rstrip("0").rstrip(".") if a < 10 else f"{v:.1f}"


class GCG_PT_points(Sub, bpy.types.Panel):
    """Point Lattice: the model's point attributes drive the print. Each setting reads one
    attribute, spreads its values over a curve (black = lowest, white = highest) and maps
    them to a range of flow, speed or dwell; materials by the ramp's markers"""
    bl_label = "Point Attributes"
    bl_parent_id = "GCG_PT_settings"
    glyph = "DENSITY"

    @classmethod
    def poll(cls, context):
        return context.scene.gcg.mode == "WIRE_LATTICE"

    def draw(self, context):
        from ..core import remap
        g = context.scene.gcg
        lay = self.layout
        names = state.POINT_ATTRS or []
        if names:
            lay.label(text="On the points: " + ", ".join(names[:6]) + (" ..." if len(names) > 6 else ""),
                      icon='OUTLINER_DATA_POINTCLOUD')
        else:
            lay.label(text="No point attributes found (slice first)", icon='INFO')
        units = {"FLOW": "×", "SPEED": "×", "PAUSE": "ms"}
        for target, key, akey, label in bridge.MAP_TARGETS:
            mp = getattr(g, key)
            name = getattr(g, akey)
            box = lay.box()
            head = box.row(align=True)
            if target == "MATERIAL" and not (g.use_materials and len(g.materials) > 1):
                head.label(text="Material", icon='MATERIAL')
                box.label(text="Turn on Materials with 2 or more to pick them here",
                          icon='INFO')
                continue
            head.prop(mp, "use", text="")
            head.label(text=label)
            sub = head.row(align=True)
            sub.active = mp.use
            sub.prop(g, akey, text="")
            sub.operator("gcg.point_attribute_pick", text="", icon='VIEWZOOM').target = target
            if not mp.use:
                continue
            if not name:
                box.label(text="Name an attribute", icon='INFO')
                continue
            info = state.POINT_MAPS.get(target)
            lo = hi = None
            if info is None:
                box.label(text="Slice to read the values", icon='INFO')
            elif info.get("missing"):
                box.label(text=f"'{name}' is not on the points", icon='ERROR')
            else:
                lo, hi = info["lo"], info["hi"]
                box.label(text=f"{_num3(info['min'])} to {_num3(info['max'])} on "
                               f"{info['n']:,} points")
                vals = info.get("values")
                if vals is not None and len(vals):
                    span = (min(lo, hi), max(lo, hi))
                    k_ = f"pmap {target} {name} {info['n']} {info['min']:.6g} {info['max']:.6g} {lo:.6g} {hi:.6g}"
                    picture(box, context, graphs.icon(k_, lambda v=vals, s_=span: graphs.histogram(
                        v, s_[0] - 1e-9, s_[1] + 1e-9, graphs.COLOURS["SETTINGS"], bins=40)), 0.6)
            r = box.row(align=True)
            r.prop(mp, "auto")
            if not mp.auto:
                r = box.row(align=True)
                r.prop(mp, "lo")
                r.prop(mp, "hi")
                lo, hi = mp.lo, mp.hi
            if target == "MATERIAL":
                box.prop(mp, "direct")
                if mp.direct:
                    continue
            if mp.ramp is not None:
                box.template_color_ramp(mp.ramp, "color_ramp", expand=False)
            box.operator("gcg.point_map_reset", text="Reset Curve" if target != "MATERIAL"
                         else f"One Marker per Material ({len(g.materials)})",
                         icon='LOOP_BACK').target = target
            if target != "MATERIAL":
                r = box.row(align=True)
                r.prop(mp, "out_lo", text=f"Black {units[target]}")
                r.prop(mp, "out_hi", text=f"White {units[target]}")
                continue
            # which values print in which material
            if mp.ramp is not None and lo is not None:
                els = sorted(mp.ramp.color_ramp.elements, key=lambda e: e.position)
                pos = [e.position for e in els]
                n = len(g.materials)
                labels = [k % n for k in range(len(pos))]
                col = box.column(align=True)
                for va, vb, mi, nm in remap.describe(pos, labels, lo, hi, [m.name for m in g.materials]):
                    row = col.row(align=True)
                    row.label(text=f"{_num3(va)} to {_num3(vb)}",
                              icon_value=mat_swatch(g.materials[mi].colour))
                    row.label(text=f"{mi}  {nm}")


class GCG_UL_materials(bpy.types.UIList):
    """The materials of a multi-material print."""

    def draw_item(self, context, layout, data, item, icon, active_data, active_prop, index=0):
        st = state.MATERIAL_STATS or {}
        names = st.get("names") or []
        row = layout.row(align=True)
        row.label(text=f"{index}", icon_value=mat_swatch(item.colour))
        row.prop(item, "name", text="", emboss=False)
        sub = row.row()
        sub.alignment = 'RIGHT'
        info = props.FILAMENT_LABELS.get(item.type, item.type)
        if len(names) > 1:
            info += " · " + (names[item.tool] if item.tool < len(names) else f"T{item.tool}?")
        sub.label(text=info)


class GCG_PT_materials(Sub, bpy.types.Panel):
    """Several materials in one print: the list, where each prints (Material effects, or a
    point attribute on a lattice), in which order, and what the changes cost"""
    bl_label = "Materials"
    bl_parent_id = "GCG_PT_settings"
    bl_options = {'DEFAULT_CLOSED'}
    glyph = "FILAMENT"
    toggle = "use_materials"

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        lay.active = g.use_materials
        p = printers.get(g.printer_slug)
        setup = printers.tool_setup(g.printer_slug)
        # what this printer can do
        kind = {"single": "one nozzle, no filament changer",
                "filament": "one nozzle with a filament changer (AMS / MMU)",
                "dual": f"{setup['count']} nozzles ({', '.join(setup['names'])})"
                        + (", a filament changer on each" if setup.get("filament_changer") else ""),
                "changer": f"tool changer, {setup['count']} tools"}[setup["kind"]]
        col = lay.column(align=True)
        for k, line in enumerate(_wrap_text(f"{p['label']}: {kind}", 36)):
            r = col.row()
            r.alert = setup["kind"] == "single"
            r.label(text=line, icon=('ERROR' if setup["kind"] == "single" else 'TOOL_SETTINGS')
                    if k == 0 else 'BLANK1')
        if setup["kind"] == "single":
            col.label(text="Set up its nozzles: Printer > Edit (cog)", icon='BLANK1')
        row = lay.row()
        row.template_list("GCG_UL_materials", "", g, "materials", g, "material_index", rows=3)
        c = row.column(align=True)
        c.operator("gcg.material_add", text="", icon='ADD')
        c.operator("gcg.material_remove", text="", icon='REMOVE')
        c.separator()
        c.operator("gcg.material_move", text="", icon='TRIA_UP').direction = "UP"
        c.operator("gcg.material_move", text="", icon='TRIA_DOWN').direction = "DOWN"
        if not len(g.materials):
            lay.label(text="Add materials: the first is the default,", icon='INFO')
            lay.label(text="the others print where effects say so.", icon='BLANK1')
            return
        i = min(g.material_index, len(g.materials) - 1)
        m = g.materials[i]
        box = lay.box()
        r = box.row(align=True)
        r.label(text=f"AMS slot {m.slot}" if m.slot else "No AMS slot", icon='PACKAGE')
        r.operator("gcg.use_slot", text="From Slot", icon='VIEWZOOM').target = "MATERIAL"
        _split(box)
        box.prop(m, "type")
        box.prop(m, "colour")
        if setup["count"] > 1:
            r = box.row(align=True)
            r.prop(m, "tool")
            r.label(text=setup["names"][m.tool] if m.tool < setup["count"] else "no such nozzle",
                    icon='NONE' if m.tool < setup["count"] else 'ERROR')
        c = box.column(align=True)
        c.prop(m, "nozzle_temp")
        c.prop(m, "nozzle_temp_first")
        c = box.column(align=True)
        c.prop(m, "bed_temp")
        c.prop(m, "bed_temp_first")
        c = box.column(align=True)
        c.prop(m, "flow")
        c.prop(m, "max_volumetric")
        c.prop(m, "density")
        # where each material prints
        box = lay.box()
        box.label(text="Where it prints", icon='MOD_MASK')
        n_eff = sum(1 for e in g.effects if e.type == "MATERIAL" and e.enabled)
        if i == 0:
            box.label(text=f"'{m.name}' is the default: everywhere")
            box.label(text="no effect gives another material.")
        r = box.row(align=True)
        r.operator("gcg.material_effect", text="Where Painted", icon='GROUP_VERTEX').preset = "MATERIAL_GROUP"
        r.operator("gcg.material_effect", text="By Height", icon='SORTSIZE').preset = "MATERIAL_HEIGHT"
        box.label(text=f"{n_eff} Material effect(s) in 5 Modify Path", icon='MODIFIER')
        if g.mode == "WIRE_LATTICE":
            box.label(text=f"Lattice: attribute '{g.attr_material}' (Point Attributes)",
                      icon='OUTLINER_DATA_POINTCLOUD')
        r = box.row(align=True)
        r.prop(g, "support_material", text="Support")
        sm = g.support_material
        if 0 <= sm < len(g.materials):
            r.label(text=g.materials[sm].name, icon_value=mat_swatch(g.materials[sm].colour))
        else:
            r.label(text="as the model" if sm < 0 else "no such material")
        # order and purge
        _split(lay)
        layered = g.mode in ("SHELL", "SOLID")
        r = lay.row()
        r.active = layered
        r.prop(g, "material_order")
        if not layered:
            lay.label(text="Wireframes, lattices, spirals: along the path", icon='INFO')
        lay.prop(g, "material_merge")
        if setup["kind"] == "filament" or setup.get("filament_changer"):
            lay.prop(g, "flush_volume")
        if setup["count"] > 1 and not setup.get("dynamic_nozzles"):
            lay.prop(g, "idle_temps")
        box = lay.box()
        r = box.row()
        r.prop(g, "prime_tower")
        if g.prime_tower:
            _split(box)
            c = box.column(align=True)
            c.prop(g, "tower_size")
            c.prop(g, "tower_prime")
            box.prop(g, "tower_auto")
            if not g.tower_auto:
                c = box.column(align=True)
                c.prop(g, "tower_x")
                c.prop(g, "tower_y")
            st_ = state.MATERIAL_STATS or {}
            if st_.get("tower_xy"):
                x_, y_ = st_["tower_xy"]
                box.label(text=f"At X {x_:.0f} Y {y_:.0f}, {st_.get('tower_g', 0):.1f} g, "
                               f"{st_.get('tower_h', 0):.0f} mm tall", icon='MESH_CUBE')
        else:
            box.label(text="Off: no tower (Bambu Lab purges through the chute)", icon='INFO')
        # what it costs
        st = state.MATERIAL_STATS
        if not g.use_materials:
            return
        if st is None:
            lay.label(text="Slice to see the changes", icon='INFO')
            return
        if st.get("error"):
            item(lay, 'ERROR', st["error"], alert=True)
            return
        box = lay.box()
        box.label(text=f"{st['changes']} material change(s)", icon='MATERIAL')
        if st["switches"]:
            box.label(text=f"{st['switches']} nozzle switch(es)", icon='BLANK1')
        if st["filament_changes"]:
            box.label(text=f"{st['filament_changes']} filament load(s)", icon='BLANK1')
        box.label(text=f"+{gcode.format_duration(st['time_s'])}, "
                       f"{st['purge_g']:.1f} g purged", icon='TIME')
        for j, u in sorted(st["used"].items()):
            if j < len(g.materials) and u["mm"] > 0:
                box.label(text=f"{g.materials[j].name}: {u['g']:.1f} g ({u['mm'] / 1000:.2f} m)",
                          icon_value=mat_swatch(g.materials[j].colour))
        for k, line in enumerate(_wrap_text(f"Changes: {st['source']}", 40)):
            box.label(text=line, icon='TEXT' if k == 0 else 'BLANK1')
        for w in (st.get("setup_problems") or []) + (st.get("reach") or []):
            for k, line in enumerate(_wrap_text(w, 46)):
                item(lay, 'ERROR' if k == 0 else 'BLANK1', line, alert=True)
        for w in st.get("adhesion") or []:
            for k, line in enumerate(_wrap_text(w, 46)):
                item(lay, 'INFO' if k == 0 else 'BLANK1', line)
        if st.get("unused"):
            item(lay, 'INFO', "Not used: " + ", ".join(st["unused"]))
        if setup["count"] > 1 and g.mode in ("WIRE_RINGS", "WIRE_LATTICE", "CURVE"):
            r = lay.row(align=True)
            r.operator("gcg.idle_check", icon='MOD_PHYSICS')
            ic = state.IDLE_CHECK
            if ic is not None:
                if ic["hits"]:
                    r = lay.row()
                    r.alert = True
                    r.label(text=f"{ic['hits']} spot(s): an idle nozzle hits the print",
                            icon='ERROR')
                else:
                    lay.label(text="Idle nozzles clear the print", icon='CHECKMARK')


class GCG_PT_adhesion(Sub, bpy.types.Panel):
    bl_label = "Skirt & Brim"
    glyph = "ADHESION"
    bl_parent_id = "GCG_PT_settings"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return context.scene.gcg.mode in ("SPIRAL", "SHELL", "SOLID")

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        lay.row().prop(g, "adhesion", expand=True)
        _split(lay)
        if g.adhesion in ("SKIRT", "BOTH"):
            col = lay.column(align=True)
            marked(col, "S", g, "skirt_loops")
            col.prop(g, "skirt_distance")
        if g.adhesion in ("BRIM", "BOTH"):
            col = lay.column(align=True)
            marked(col, "B", g, "brim_lines")
            col.prop(g, "brim_gap")
            col.label(text=f"Brim width {g.brim_lines * g.line_width:.1f} mm", icon='INFO')


class GCG_PT_speeds(Sub, bpy.types.Panel):
    bl_label = "Speeds"
    glyph = "SPEEDS"
    bl_parent_id = "GCG_PT_settings"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        _split(lay)
        col = lay.column(align=True)
        m = g.mode
        if m == "SPIRAL":
            col.prop(g, "speed_spiral")
        if m in ("SHELL", "SOLID", "SPIRAL", "CURVE"):
            col.prop(g, "speed_outer")
            col.prop(g, "speed_wall")
        if m == "SOLID":
            col.prop(g, "speed_solid")
            col.prop(g, "speed_infill")
        if m in ("WIRE_RINGS", "WIRE_LATTICE"):
            col.prop(g, "speed_ring")
            col.prop(g, "speed_strut")
        if m in ("SHELL", "SOLID") and g.support:
            col.prop(g, "speed_support")
        col.prop(g, "speed_first")
        col.prop(g, "travel_speed")
        col = lay.column(heading="Overhangs", align=True)
        col.prop(g, "overhang_slowdown", text="Slow Down")
        sub = col.column(align=True)
        sub.enabled = g.overhang_slowdown
        sub.prop(g, "overhang_speed")
        sub.prop(g, "overhang_threshold")
        col = lay.column(heading="Texture", align=True)
        col.prop(g, "texture_overhang_slowdown", text="Slow Down")
        sub = col.column(align=True)
        sub.enabled = g.texture_overhang_slowdown
        sub.prop(g, "texture_overhang_speed")
        sub.prop(g, "texture_overhang_threshold")
        col = lay.column(heading="Layer Time", align=True)
        col.prop(g, "use_min_layer_time", text="Slow Down (liquid / clay)")
        sub = col.column(align=True)
        sub.enabled = g.use_min_layer_time
        sub.prop(g, "min_layer_time")
        sub.prop(g, "min_speed")
        col = lay.column(align=True)
        col.prop(g, "max_speed")
        col = lay.column(align=True)
        col.prop(g, "speed_factor")
        col.prop(g, "global_flow")
        col.prop(g, "speed_base")
        area = float(gcode.line_area(g.line_width, g.layer_height))
        if g.max_volumetric > 0:
            lay.label(text=f"Hot end limit: {g.max_volumetric / area:.0f} mm/s at "
                           f"{g.line_width:.2f} x {g.layer_height:.2f} mm", icon='INFO')


class GCG_PT_retraction(Sub, bpy.types.Panel):
    bl_label = "Retraction & Travel"
    glyph = "RETRACT"
    bl_parent_id = "GCG_PT_settings"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        _split(lay)
        lay.prop(g, "retract_travel")
        col = lay.column(align=True)
        col.enabled = g.retract_travel
        col.prop(g, "retract_length")
        col.prop(g, "retract_speed")
        col.prop(g, "deretract_speed")
        col.prop(g, "retract_min_dist")
        col = lay.column(align=True)
        col.prop(g, "zhop")
        col.prop(g, "hop_min")
        lay.prop(g, "pause_retract")
        col = lay.column(align=True)
        col.enabled = g.pause_retract
        col.prop(g, "pause_retract_length")
        col.prop(g, "pause_retract_min_ms")
        lay.prop(g, "retract_override")


class GCG_PT_wire(Sub, bpy.types.Panel):
    bl_label = "Wireframe"
    glyph = "WIRE"
    bl_parent_id = "GCG_PT_settings"

    @classmethod
    def poll(cls, context):
        return context.scene.gcg.mode in ("WIRE_RINGS", "WIRE_LATTICE")

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        _split(lay)
        if g.mode == "WIRE_LATTICE":
            col = lay.column(align=True)
            col.prop(g, "triangulate")
            col.prop(g, "tol")
        rings = g.mode == "WIRE_RINGS" and g.wire_structure == "RINGS"
        edges = g.mode == "WIRE_RINGS" and g.wire_structure == "EDGES"
        if rings:
            # the pattern of the struts between two rings
            lay.prop(g, "wire_pattern")
            rings_mid = g.wire_rings and g.ring_every == 1
            key = f"wire pattern {g.wire_pattern} {rings_mid} {g.wire_rings}"
            picture(lay, context, graphs.icon(key, lambda: graphs.wire_pattern(
                g.wire_pattern, rings_mid, g.wire_rings)), 0.45)
            if g.wire_pattern in ("TWISTED", "DIAMOND"):
                lay.prop(g, "strut_twist")
            lay.row().prop(g, "strut_layout", expand=True)
            col = lay.column(align=True)
            if g.strut_layout == "COUNT":
                col.prop(g, "strut_count")
                col.prop(g, "strut_tight")
            else:
                col.prop(g, "strut_spacing")
            col = lay.column(heading="Rings", align=True)
            col.prop(g, "wire_rings", text="Print Rings")
            sub = col.column(align=True)
            sub.active = g.wire_rings
            sub.prop(g, "ring_every")
        col = lay.column(align=True)
        col.prop(g, "ring_flow")
        col.prop(g, "strut_flow")
        if rings or edges:
            col = lay.column(heading="Struts", align=True)
            col.prop(g, "speed_down")
            col.prop(g, "dwell_ms")
            col.prop(g, "foot_dwell_ms")
            col.prop(g, "apex_knot")
            if rings:
                sub = col.column(align=True)
                sub.active = not g.knot_sync
                sub.prop(g, "foot_knot")
                col.prop(g, "knot_sync")
        if rings:
            col.prop(g, "apex_sag")
            lay.prop(g, "wire_base")
        lay.prop(g, "check_collisions")
        lay.prop(g, "nozzle_profile", text="Hot End")


class GCG_PT_mix(Sub, bpy.types.Panel):
    bl_label = "Shell Areas"
    bl_parent_id = "GCG_PT_settings"
    bl_options = {'DEFAULT_CLOSED'}
    glyph = "MIX"
    toggle = "use_mix"

    @classmethod
    def poll(cls, context):
        g = context.scene.gcg
        return g.mode == "WIRE_RINGS"

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        lay.active = g.use_mix
        _split(lay)
        src = g.source
        if src is not None and src.type == 'MESH':
            lay.prop_search(g, "mix_group", src, "vertex_groups")
        else:
            lay.prop(g, "mix_group")
        lay.prop(g, "mix_walls")
        if g.wire_structure == "RINGS":
            col = lay.column(align=True)
            col.prop(g, "mix_blend")
            sub = col.column(align=True)
            sub.active = g.mix_blend > 0
            sub.prop(g, "wire_density_mode", text="")
            sub.prop(g, "wire_density_steps")
            sub.prop(g, "wire_density_close")
        col = lay.column(align=True)
        col.label(text="Painted faces print as solid walls,", icon='INFO')
        col.label(text="the rest as wireframe, getting denser", icon='BLANK1')
        col.label(text="towards them; rings run into the walls.", icon='BLANK1')


class GCG_PT_wire_density(Sub, bpy.types.Panel):
    bl_label = "Wire Density"
    bl_parent_id = "GCG_PT_settings"
    bl_options = {'DEFAULT_CLOSED'}
    glyph = "DENSITY"
    toggle = "use_wire_density"

    @classmethod
    def poll(cls, context):
        g = context.scene.gcg
        return g.mode == "WIRE_RINGS" and g.wire_structure == "RINGS"

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        lay.active = g.use_wire_density
        _split(lay)
        src = g.source
        if src is not None and src.type == 'MESH':
            lay.prop_search(g, "wire_density_group", src, "vertex_groups")
        else:
            lay.prop(g, "wire_density_group")
        lay.prop(g, "wire_density_mode", expand=True)
        col = lay.column(align=True)
        col.prop(g, "wire_density_steps")
        col.prop(g, "wire_density_close")
        col = lay.column(align=True)
        if g.wire_pattern not in ("VERTICAL", "ZIGZAG"):
            col.label(text="Works with Verticals and Zig-Zag", icon='ERROR')
        col.label(text="Every step halves the cells" + (" (spacing" if g.wire_density_mode ==
                  "SPACING" else ","), icon='INFO')
        col.label(text=("and height): weight 0 = base, 1 = densest" if g.wire_density_mode ==
                        "BOTH" else "only): weight 0 = base, 1 = densest"), icon='BLANK1')


class GCG_PT_support(Sub, bpy.types.Panel):
    bl_label = "Support"
    bl_parent_id = "GCG_PT_settings"
    bl_options = {'DEFAULT_CLOSED'}
    toggle = "support"
    glyph_for = staticmethod(lambda context: "TREE" if context.scene.gcg.support_type == "TREE"
                             else "SUPPORT")

    @classmethod
    def poll(cls, context):
        return context.scene.gcg.mode in ("SHELL", "SOLID")

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        lay.active = g.support
        lay.row().prop(g, "support_type", expand=True)
        _split(lay)
        col = lay.column(align=True)
        col.prop(g, "support_angle")
        col.prop(g, "support_bed_only")
        col = lay.column(align=True)
        col.prop(g, "support_z_gap")
        col.prop(g, "support_xy_gap")
        col = lay.column(align=True)
        if g.support_type == "TREE":
            col.prop(g, "tree_angle")
            col.prop(g, "tree_tip")
            col.prop(g, "tree_max")
            col.prop(g, "tree_growth")
            col.prop(g, "tree_spacing")
            col = lay.column(align=True)
        col.prop(g, "support_percent")
        col.prop(g, "support_pattern")
        if g.support_type == "NORMAL":
            col.prop(g, "support_walls")
        col = lay.column(align=True)
        col.prop(g, "support_interface")
        sub = col.column(align=True)
        sub.enabled = g.support_interface > 0
        sub.prop(g, "support_interface_percent")
        lay.prop(g, "speed_support")
        info = state.SLICE_INFO.get("support")
        if info:
            lay.label(text=info, icon='INFO')


class GCG_PT_adaptive(Sub, bpy.types.Panel):
    bl_label = "Adaptive Layers"
    bl_parent_id = "GCG_PT_settings"
    bl_options = {'DEFAULT_CLOSED'}
    toggle = "adaptive"
    glyph = "ADAPTIVE"

    @classmethod
    def poll(cls, context):
        return context.scene.gcg.mode in ("SPIRAL", "SHELL", "SOLID")

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        lay.active = g.adaptive
        if g.mode == "SPIRAL":
            lay.label(text="Spiral: whole layers (one line)", icon='INFO')
        else:
            lay.row().prop(g, "adaptive_mode", expand=True)
        _split(lay)
        col = lay.column(align=True)
        col.prop(g, "layer_height", text="Max Layer Height")
        col.prop(g, "adaptive_min")
        col = lay.column(align=True)
        col.prop(g, "adaptive_step")
        if g.adaptive_mode == "WHOLE" or g.mode == "SPIRAL":
            col.prop(g, "adaptive_smooth")
        else:
            col.prop(g, "adaptive_blend")
        info = state.SLICE_INFO.get("adaptive")
        if info and g.adaptive:
            lay.label(text=info, icon='INFO')


# ------------------------------------------------------------------ 4 Slice
class GCG_PT_slice(Step, bpy.types.Panel):
    bl_label = "Slice"
    bl_order = 3
    digit, colour = '4', 'SLICE'

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        P = state.PROGRESS
        row = lay.row(align=True)
        row.scale_y = 1.9
        if P["active"]:
            bar(row, P["frac"], f"{P['text']}   {P['frac'] * 100:.0f}%")
            row.operator("gcg.slice_cancel", text="", icon='X')
        else:
            sub = row.row(align=True)
            sub.alert = state.STALE
            sub.operator("gcg.slice", text="Slice again" if state.STALE else "Slice",
                         icon='PLAY', depress=not state.STALE)
            row.prop(g, "auto_slice", text="", icon='AUTO' if g.auto_slice else 'PAUSE', toggle=True)
        if state.STALE and not P["active"]:
            lay.label(text="Settings changed since the last slice", icon='ERROR')
        if state.SLICE_ERROR:
            lay.label(text=state.SLICE_ERROR, icon='CANCEL')
        tp = state.FINAL
        if tp is None:
            if bridge.toolpath_object(context.scene, create=False) is not None:
                lay.operator("gcg.refresh", text="Load Saved Toolpath", icon='FILE_REFRESH')
            return
        st = tp.stats()
        e = state.EST or {}
        col = lay.column(align=True)
        col.label(text=f"{st['points']:,} points, {st['layers']} layers "
                       f"(sliced in {state.SLICE_INFO.get('time', 0):.1f} s)",
                  icon='OUTLINER_DATA_POINTCLOUD')
        if e:
            col.label(text=f"Filament {e['filament_mm'] / 1000:.2f} m, {e['filament_g']:.1f} g",
                      icon='MOD_FLUIDSIM')
            peak = e["peak_vol"]
            over = g.max_volumetric and peak > g.max_volumetric + 0.1
            r = col.row()
            r.alert = bool(over)
            r.label(text=f"Peak flow {peak:.1f} mm³/s"
                         + (f" ({e['limited']:,} moves slowed to the limit)" if e["limited"] else ""),
                    icon='ERROR' if over else 'MOD_OCEAN')
            self._time(lay, e)
        if st["pauses"] or st["confirm_pauses"]:
            lay.label(text=f"{st['pauses']} dwells ({st['pause_ms'] / 1000:.1f} s), "
                           f"{st['confirm_pauses']} confirmations", icon='PAUSE')
        status = (state.BASE.meta.get("status") if state.BASE is not None else None)
        if status:
            box = lay.box()
            for line in status.splitlines()[-3:]:
                box.label(text=line)
        for w in state.SLICE_INFO.get("warnings", [])[:4]:
            lay.label(text=w, icon='INFO')
        for prob in (state.PROBLEMS or [])[:3]:
            item(lay, 'ERROR', prob, alert=True)

    def _time(self, lay, e):
        fmt = gcode.format_duration
        total = max(e["time_s"], 1e-9)
        box = lay.box()
        box.label(text=f"Print time {fmt(e['time_s'])} (plus heat-up)", icon='TIME')
        col = box.column(align=True)

        def row(icon_value, label, t, extra=""):
            if t <= 0.05:
                return
            r = col.row(align=True)
            sp = r.split(factor=0.46, align=True)
            if icon_value:
                sp.label(text=label, icon_value=icon_value)
            else:
                sp.label(text=label, icon='BLANK1')
            bar(sp, t / total, f"{fmt(t)}  {t / total * 100:.0f}%{extra}")
        for label, t, code in e.get("by_feature", []):
            row(swatch(code), label, t)
        row(swatch("TRAVEL"), "Travel", e.get("travel_s", 0.0), f"  ({e.get('travels', 0):,})")
        row(swatch("TRAVEL"), "Z-hops", e.get("hop_s", 0.0))
        row(swatch("TRAVEL"), "Retracts", e.get("retract_s", 0.0),
            f"  ({e.get('retractions', 0):,})")
        row(swatch("STRUT"), "Dwell", e.get("dwell_s", 0.0))
        row(None, "Material changes", e.get("material_s", 0.0))
        ex = e.get("extra") or {}
        notes = []
        if ex.get("overhang", 0) > 0.5:
            notes.append(f"overhangs +{fmt(ex['overhang'])}")
        if ex.get("texture_overhang", 0) > 0.5:
            notes.append(f"texture overhangs +{fmt(ex['texture_overhang'])}")
        if ex.get("cooling", 0) > 0.5:
            notes.append(f"cooling +{fmt(ex['cooling'])}")
        if ex.get("volumetric", 0) > 0.5:
            notes.append(f"flow limit +{fmt(ex['volumetric'])}")
        if notes:
            for n_ in notes:
                box.label(text="Slower: " + n_, icon='SORTTIME')


# ------------------------------------------------------------------ 5 Modify
class GCG_UL_effects(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active, prop):
        row = layout.row(align=True)
        row.prop(item, "enabled", text="")
        ic = item.bl_rna.properties["type"].enum_items[item.type].icon
        row.prop(item, "name", text="", emboss=False, icon=ic)
        if item.mask in ("VGROUP", "ATTRIBUTE") and item.mask_name:
            row.label(text=item.mask_name, icon='GROUP_VERTEX' if item.mask == "VGROUP" else 'SPREADSHEET')


class GCG_MT_add_effect(bpy.types.Menu):
    bl_label = "Add Effect"
    bl_idname = "GCG_MT_add_effect"

    def draw(self, context):
        for ident, label, desc, icon in PRESETS:
            self.layout.operator("gcg.effect_add", text=label, icon=icon).preset = ident


class GCG_PT_modify(Step, bpy.types.Panel):
    bl_label = "Modify Path"
    bl_order = 4
    digit, colour = '5', 'MODIFY'

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        row = lay.row()
        row.template_list("GCG_UL_effects", "", g, "effects", g, "effect_index", rows=4)
        col = row.column(align=True)
        col.menu("GCG_MT_add_effect", text="", icon='ADD')
        col.operator("gcg.effect_remove", text="", icon='REMOVE')
        col.separator()
        col.operator("gcg.effect_move", text="", icon='TRIA_UP').direction = "UP"
        col.operator("gcg.effect_move", text="", icon='TRIA_DOWN').direction = "DOWN"
        col.separator()
        col.operator("gcg.effect_duplicate", text="", icon='DUPLICATE')
        row = lay.row(align=True)
        row.prop(g, "effects_live", toggle=True, icon='AUTO')
        row.operator("gcg.refresh", text="Refresh", icon='FILE_REFRESH')
        if not len(g.effects):
            lay.label(text="Add an effect: fuzzy skin, ribs, flow by", icon='INFO')
            lay.label(text="vertex group, attractor, image texture...")
        else:
            self._effect(context, lay, g, g.effects[min(g.effect_index, len(g.effects) - 1)])
        _messages(lay)
        box = lay.box()
        box.label(text="Blender's own tools on the path", icon='MODIFIER')
        r = box.row(align=True)
        r.operator("gcg.select_toolpath", icon='RESTRICT_SELECT_OFF')
        r.operator("gcg.hide_toolpath", text="", icon='HIDE_ON')
        box.operator("gcg.copy_weights", icon='GROUP_VERTEX')
        obj = bridge.toolpath_object(context.scene, create=False)
        if obj is not None and bridge.has_modifiers(obj):
            box.label(text=f"{len(obj.modifiers)} modifier(s) on the toolpath are exported",
                      icon='CHECKMARK')

    def _effect(self, context, lay, g, e):
        box = lay.box()
        _split(box)
        box.prop(e, "type")
        src = g.source
        # -- where
        col = box.column(align=True)
        col.prop(e, "mask")
        if e.mask == "VGROUP":
            row = col.row(align=True)
            if src is not None and src.type == 'MESH':
                row.prop_search(e, "mask_name", src, "vertex_groups", text="Group")
            else:
                row.prop(e, "mask_name", text="Group")
            op = row.operator("gcg.paint_group", text="", icon='BRUSH_DATA')
            op.index = g.effect_index
        elif e.mask == "ATTRIBUTE":
            if src is not None and src.type in ('MESH', 'POINTCLOUD'):
                col.prop_search(e, "mask_name", src.data, "attributes", text="Attribute")
            else:
                col.prop(e, "mask_name", text="Attribute")
        elif e.mask == "ATTRACTOR":
            col.prop(e, "attractor")
            col.prop(e, "radius")
            col.prop(e, "falloff")
            col.prop(e, "attractor_3d")
        elif e.mask == "HEIGHT":
            col.prop(e, "z_from")
            col.prop(e, "z_to")
        elif e.mask == "LAYERS":
            col.prop(e, "layer_from")
            col.prop(e, "layer_to")
        elif e.mask == "TEXTURE":
            _texture_ui(col, e)
        if e.mask != "ALL":
            sub = box.column(align=True)
            sub.prop(e, "remap_lo")
            sub.prop(e, "remap_hi")
            sub.prop(e, "gamma")
            sub.prop(e, "invert")
        box.prop(e, "strength")
        hd = box.column(heading="Acts On")
        hd.prop(e, "features")
        # -- what
        col = box.column(align=True)
        t = e.type
        if t in ("DISPLACE", "ZOFFSET", "FLOW", "SPEED", "WIDTH", "PAUSE", "OPEN", "MATERIAL"):
            col.prop(e, "pattern")
        if t == "MATERIAL":
            r = col.row(align=True)
            mats = g.materials
            if e.material < len(mats) and g.use_materials:
                r.prop(e, "material", text="Material")
                r.label(text=mats[e.material].name, icon_value=mat_swatch(mats[e.material].colour))
            else:
                r.alert = True
                r.prop(e, "material", text="Material")
                r.label(text="not in Materials", icon='ERROR')
            col.prop(e, "threshold", text="Where Weight Above")
            if not g.use_materials:
                box.label(text="Turn on Slice Settings > Materials", icon='INFO')
        p = e.pattern
        amount_name = {"DISPLACE": "Distance (mm)", "ZOFFSET": "Height (mm)", "FLOW": "Flow at 1",
                       "SPEED": "Speed at 1", "WIDTH": "Width at 1", "PAUSE": "Dwell (ms)"}.get(t)
        if amount_name:
            col.prop(e, "amount", text=amount_name)
        if t == "DISPLACE":
            col.prop(e, "direction")
        if t in ("DISPLACE", "ZOFFSET") and p != "CONSTANT":
            col.prop(e, "bias")
        if t in ("DISPLACE", "ZOFFSET") and g.mode in ("SHELL", "SOLID"):
            r = col.row(align=True)
            r.prop(e, "follow", expand=True)
        if p in ("NOISE", "SMOOTH_NOISE"):
            col.prop(e, "scale")
            col.prop(e, "seed")
            if p == "SMOOTH_NOISE":
                col.prop(e, "octaves")
        elif p in ("WAVE", "ZIGZAG", "SQUARE"):
            col.prop(e, "wave_along")
            if e.wave_along == "ANGLE":
                col.prop(e, "count")
            else:
                col.prop(e, "scale", text="Wavelength (mm)")
            col.prop(e, "phase")
            col.row(align=True).prop(e, "layer_mode", expand=True)
            if e.layer_mode == "ALTERNATE":
                col.prop(e, "layer_every")
            else:
                col.prop(e, "layer_shift")
            if t == "DISPLACE":
                col.prop(e, "stitch_lift")
        elif p == "HONEYCOMB":
            col.prop(e, "wave_along")
            if e.wave_along == "ANGLE":
                col.prop(e, "count", text="Cells Around")
            else:
                col.prop(e, "scale", text="Cell Width (mm)")
            col.prop(e, "cell_angle")
            col.prop(e, "phase")
        elif p == "IMAGE":
            col.template_ID(e, "image", open="image.open")
            if src is not None and src.type == 'MESH':
                col.prop_search(e, "uv_map", src.data, "uv_layers", text="UV Map")
        elif p == "TEXTURE" and e.mask != "TEXTURE":
            _texture_ui(col, e)
        if t == "PAUSE":
            col.prop(e, "threshold")
            col.prop(e, "min_gap")
            col.prop(e, "confirm")
        if t == "SMOOTH":
            col.prop(e, "iterations")
        if t == "OPEN":
            col.prop(e, "threshold", text="Open Above")
            col.prop(e, "gap_min")
            col.prop(e, "line_min")
            col.prop(e, "support_check")
            sub = col.column(align=True)
            sub.active = e.support_check
            sub.prop(e, "bridge_max")
            info = state.SLICE_INFO.get("openings") or {}
            if e.enabled and info.get("opened_mm"):
                b = box.column(align=True)
                b.label(text=f"{info['opened_mm'] / 1000:.2f} m left open, "
                             f"{info.get('bridged_mm', 0):.0f} mm bridged", icon='MOD_WIREFRAME')
                extra = info.get("support_opened_mm", 0.0)
                if extra > 0.5:
                    r = b.row()
                    r.alert = True
                    r.label(text=f"{extra / 1000:.2f} m more left open: nothing below it",
                            icon='ERROR')
                    b.label(text="Raise Max Bridge, or use the Honeycomb pattern", icon='BLANK1')
        # -- pictures
        pics = []
        if t != "SMOOTH" and p != "CONSTANT":
            d = {"pattern": p, "scale": e.scale, "seed": e.seed, "octaves": e.octaves,
                 "wave_along": e.wave_along, "count": e.count, "bias": e.bias,
                 "phase": e.phase * 57.2958, "cell_angle": e.cell_angle}
            key = "pat " + str(sorted(d.items()))
            pics.append((graphs.icon(key, lambda: graphs.pattern_curve(profile_curve(d))), "Pattern"))
        if state.BASE is not None and e.mask != "ALL":
            key = (f"mask {state.VERSION} {e.uid} {e.mask} {e.mask_name} {e.remap_lo} "
                   f"{e.remap_hi} {e.gamma} {e.invert} {e.radius} {e.strength}")
            hit = _MASKS.get(key)
            if hit is None:
                try:
                    m = bridge.active_mask(context.scene, sample=False)
                except Exception:
                    m = None
                if m is not None:
                    sel = m[m > 0] if (m > 0).any() else m
                    hit = (sel, float((m > 0.01).mean()))
                    _MASKS.clear()
                    _MASKS[key] = hit
            if hit is not None:
                pics.append((graphs.icon(key, lambda: graphs.mask_hist(hit[0])),
                             f"{hit[1] * 100:.0f}% of points"))
            elif e.mask in ("VGROUP", "ATTRIBUTE"):
                box.label(text="Weights not sampled yet: Refresh", icon='INFO')
        if pics:
            tiles(box, context, pics)


# ------------------------------------------------------------------ 6 Preview
class GCG_PT_preview(Step, bpy.types.Panel):
    bl_label = "Preview"
    bl_order = 5
    digit, colour = '6', 'PREVIEW'

    def draw(self, context):
        from .operators import GCG_OT_play
        g = context.scene.gcg
        lay = self.layout
        row = lay.row(align=True)
        row.prop(g, "show_overlay", toggle=True, icon='HIDE_OFF')
        row.prop(g, "show_bed", toggle=True, icon='MESH_GRID')
        row.prop(g, "show_legend", toggle=True, icon='INFO')
        row.prop(g, "show_hud", text="", toggle=True, icon='RESTRICT_SELECT_OFF')
        lay.row().prop(g, "display", expand=True)
        lay.prop(g, "color_by")
        tp = state.FINAL
        if tp is None or not len(tp.pos):
            lay.label(text="Slice to see the toolpath", icon='INFO')
            return
        nl = int(tp.layer.max()) + 1
        hi = min(g.layer_hi, nl - 1)
        zs = tp.pos[tp.layer == hi, 2]
        z = float(zs.max()) if len(zs) else 0.0
        box = lay.box()
        head = box.row(align=True)
        head.label(text=f"Z {z:.2f} mm", icon='ALIGN_JUSTIFY')
        head.prop(g, "layer_only", text="Only", icon='SNAP_FACE', toggle=True)
        head.prop(g, "dim_lower", text="Dim", icon='MOD_MASK', toggle=True)
        # the layer scroller: jump, step, drag
        r = box.row(align=True)
        r.scale_y = 1.4
        r.operator("gcg.layer_jump", text="", icon='REW').to = "FIRST"
        r.operator("gcg.layer_step", text="", icon='TRIA_LEFT').delta = -1
        r.prop(g, "layer_scrub", text=f"Layer {hi + 1} / {nl}", slider=True)
        r.operator("gcg.layer_step", text="", icon='TRIA_RIGHT').delta = 1
        r.operator("gcg.layer_jump", text="", icon='FF').to = "LAST"
        # the move scroller: follow the nozzle through this layer
        e = state.EST
        r = box.row(align=True)
        r.scale_y = 1.4
        r.operator("gcg.play", text="", icon='PAUSE' if GCG_OT_play.running else 'PLAY')
        r.prop(g, "layer_progress", text="Move", slider=True)
        if e is not None and len(e["layer_time"]) > hi:
            lt = float(e["layer_time"][hi])
            sub = box.row()
            sub.label(text=f"{gcode.format_duration(lt * g.layer_progress)} / "
                           f"{gcode.format_duration(lt)}", icon='TIME')
            sub.prop(g, "play_speed", text="x")
        sub = box.row(align=True)
        sub.enabled = not g.layer_only
        sub.prop(g, "layer_lo", text="Show From Layer")
        row = lay.row(align=True)
        row.prop(g, "show_travel", toggle=True)
        row.prop(g, "show_markers", toggle=True)
        row.prop(g, "show_collisions", toggle=True)
        row = lay.row(align=True)
        row.prop(g, "on_top", toggle=True)
        if g.display == "LINES":
            row.prop(g, "line_px")


# ------------------------------------------------------------------ 7 Export
class GCG_PT_export(Step, bpy.types.Panel):
    bl_label = "Export"
    bl_order = 6
    digit, colour = '7', 'EXPORT'

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        lay.row().prop(g, "export_mode", expand=True)
        _split(lay)
        bambu = printers.is_bambu(g.printer_slug)
        if g.export_mode == "REFERENCE":
            row = lay.row(align=True)
            row.prop(g, "reference_path", text="Reference")
            row.operator("gcg.load_reference", text="", icon='FILEBROWSER')
            if g.reference_info:
                lay.label(text=g.reference_info, icon='CHECKMARK')
            col = lay.column(align=True)
            col.label(text="Start/end, calibration and the filament / AMS slot", icon='INFO')
            col.label(text="come from the reference: slice it with the filament")
            col.label(text="and slot you want. E is recalculated from its lines.")
        elif g.export_mode == "STANDALONE":
            st = printers.gcode_status(g.printer_slug)
            box = lay.box()
            if g.start_text is not None or st["verified"]:
                box.label(text="Start/end G-code: " + ("your text block" if g.start_text is not None
                                                       else st["text"]), icon='CHECKMARK')
            else:
                r = box.row()
                r.alert = True
                r.label(text="Generic start G-code", icon='ERROR')
                box.label(text="Not verified on this printer.")
                box.label(text="Better: 'Reference File' mode,")
                box.label(text="or Printer > Set Up > Take from")
                box.label(text="a Sliced File (once).")
                if bambu:
                    box.label(text="Bambu: no wipe or calibration.")
            if bambu:
                lay.prop(g, "gcode_3mf")
                if g.gcode_3mf:
                    lay.label(text="Filament slot: pick it when sending", icon='INFO')
            col = lay.column(align=True)
            col.prop(g, "purge")
            row = lay.row(align=True)
            row.prop(g, "start_text", text="Start")
            row.operator("gcg.edit_gcode", text="", icon='TEXT').which = "START"
            row = lay.row(align=True)
            row.prop(g, "end_text", text="End")
            row.operator("gcg.edit_gcode", text="", icon='TEXT').which = "END"
        else:
            lay.label(text="The ;GH file for gcode_merger(.py/_web.html)", icon='INFO')
        lay.prop(g, "bed_leveling")
        col = lay.column(align=True)
        col.prop(g, "origin_object")
        if g.origin_object is not None:
            col.prop(g, "origin_confirm")
            if not g.origin_confirm:
                col.prop(g, "origin_pause_ms")
        lay.prop(g, "pause_gcode")
        col = lay.column(align=True)
        col.prop(g, "output_dir")
        col.prop(g, "file_name", text="Name")
        st = state.MATERIAL_STATS
        if g.use_materials and len(g.materials) > 1:
            b = lay.box()
            if g.export_mode == "GEOMETRY":
                item(b, 'ERROR', "The geometry file has no materials", alert=True)
            else:
                n = st.get("changes", 0) if st and not st.get("error") else 0
                b.label(text=f"{len(g.materials)} materials, {n} change(s)", icon='MATERIAL')
                if g.export_mode == "REFERENCE":
                    b.label(text="Changes, start and end from the reference", icon='BLANK1')
                elif st and st.get("source"):
                    for k, line in enumerate(_wrap_text("Changes: " + st["source"], 46)):
                        b.label(text=line, icon='BLANK1')
        for prob in (state.PROBLEMS or [])[:3]:
            item(lay, 'ERROR', prob, alert=True)
        if state.PROBLEMS:
            lay.prop(g, "allow_outside")
        ext = {"GEOMETRY": "geometry .gcode",
               "REFERENCE": ".gcode.3mf" if g.reference_path.lower().endswith(".3mf") else "merged .gcode",
               "STANDALONE": ".gcode.3mf" if bambu and g.gcode_3mf else ".gcode"}[g.export_mode]
        _big(lay, "gcg.export", 'EXPORT', f"Export {ext}")
        row = lay.row(align=True)
        row.operator("gcg.open_folder", icon='FILE_FOLDER')
        row.operator("gcg.show_report", icon='TEXT')
        row.operator("gcg.export_mesh_3mf", icon='MESH_DATA')
        if g.last_export:
            lay.label(text=g.last_export, icon='FILE')


CLASSES = (GCG_UL_effects, GCG_UL_materials, GCG_MT_add_effect, GCG_PT_title, GCG_PT_view_quick, GCG_PT_printer, GCG_PT_filament, GCG_PT_ams, GCG_PT_analyze,
           GCG_PT_settings, GCG_PT_points, GCG_PT_support, GCG_PT_adaptive, GCG_PT_adhesion, GCG_PT_speeds, GCG_PT_retraction,
           GCG_PT_wire, GCG_PT_mix, GCG_PT_wire_density, GCG_PT_materials,
           GCG_PT_slice, GCG_PT_modify, GCG_PT_preview, GCG_PT_export)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
