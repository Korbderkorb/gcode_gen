"""The sidebar, tab "GCODE GEN". One numbered, coloured panel per step:

1 Printer  1 Printer  3 Settings  3 Slice  5 Modify  5 Preview  6 Export

Pictures are kept for what a picture says better than text: the print
volume with the model in it, and a sketch of the chosen slicing mode whose
numbered markers stand in front of the matching settings. Everything else is
short text with icons, red where something needs attention.
"""

import os

import bpy
import numpy as np

from ..core import gcode, printers
from ..core.effects import profile_curve
from ..core.toolpath import F, FEATURES
from . import bridge, graphs, props, state
from .operators import PRESETS, MENU, _wrap as _wrap_text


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


# Every picture is a plain template_icon (0.20.1; 0.19 used template_icon_view,
# whose click opened a picker). The caption under it opens the legend
# (gcg.pic_detail). _PIC keeps each picture's icon and legend.
PIC_NAMES = ("bed", "mode", "wire", "pattern", "where_l", "where_r")
_PIC = {}


def _pic_items_for(name):
    def items(self, context):
        return _PIC.get(name) or [("P", " ", " ", 0, 0)]
    return items


def _room(context):
    ui = context.preferences.system.ui_scale or 1.0
    return max(context.region.width - 44 * ui, 60.0), ui


def pic(layout, context, name, key, draw, title, legend, fraction=1.0, design=256, count=1):
    """A drawing as wide as fraction x the sidebar (count = pictures in the
    row), drawn at that size on a transparent background; legend = its
    tooltip. Returns the icon id."""
    room, ui = _room(context)
    shown = room * fraction / count
    px = max(1.0, round(shown / design * 4) / 4)          # sharp at the size shown
    ic = graphs.icon(key, draw, px, clear=True)
    _PIC[name] = [("P", title, legend, ic, 0)]
    return shown / (20 * ui) - 0.4


def show_pics(layout, context, names_scales):
    row = layout.row(align=True)
    row.alignment = 'CENTER'
    row.emboss = 'NONE'
    for name, sc in names_scales:
        # a plain picture (0.20.1): clicking it no longer opens a picker
        items = _PIC.get(name)
        if items:
            row.template_icon(icon_value=items[0][3], scale=max(sc, 2.0))


def picture(layout, context, name, key, draw, title, legend, fraction=1.0, design=256):
    sc = pic(layout, context, name, key, draw, title, legend, fraction, design)
    show_pics(layout, context, [(name, sc)])


# what the detail popup of a drawing shows (0.20): filled when it is drawn
_DETAIL = {}


def detail(name, title, key, draw, rows, notes=(), design=256):
    """rows: [(sample kind, colour or None, text)] (graphs.legend_swatch)."""
    _DETAIL[name] = {"title": title, "key": key, "draw": draw, "rows": list(rows),
                     "notes": list(notes), "design": design}


def caption(layout, name, text, icon='INFO', alert=False):
    """The line under a drawing: a button (0.21: it looks like one) that
    opens the drawing large with its legend beside the sidebar."""
    r = layout.row()
    r.alignment = 'CENTER'
    r.alert = alert
    r.operator("gcg.pic_detail", text=text + "  ›", icon=icon).name = name


def swatch_icon(kind, colour):
    c = tuple(round(float(x), 3) for x in colour) if colour is not None else None
    return graphs.icon(f"sw {kind} {c}", lambda: graphs.legend_swatch(kind, colour),
                       2.0, clear=True)


def draw_detail(layout, context, name):
    d = _DETAIL.get(name)
    if not d:
        layout.label(text="Nothing drawn yet", icon='INFO')
        return
    layout.label(text=d["title"])
    ui = context.preferences.system.ui_scale or 1.0
    ic = graphs.icon(d["key"], d["draw"], max(1.0, round(400 * ui / d["design"] * 4) / 4),
                     clear=True)
    row = layout.row()
    row.alignment = 'CENTER'
    row.template_icon(icon_value=ic, scale=19.0)
    col = layout.column(align=True)
    for kind, colour, text in d["rows"]:
        r = col.row(align=True)
        r.label(text=text, icon_value=swatch_icon(kind, colour))
    if d["notes"]:
        col = layout.column(align=True)
        for k, note in enumerate(d["notes"]):
            for j, line in enumerate(_wrap_text(note, 60)):
                col.label(text=line, icon='INFO' if j == 0 and k == 0 else 'BLANK1')


def mode_rows(mode):
    """The legend of the slicing-mode drawing."""
    G = graphs
    if mode == "WIRE_LATTICE":
        C = G.LAT_COLOURS
        rows = [("thick", C[0], "Strut (up from a held point)"),
                ("line", C[1], "Down strut (onto a held point)"),
                ("thick", C[2], "Bridge (both ends held)"),
                ("thick", C[3], "Cantilever (one end held) / unsupported"),
                ("thick", C[4], "Support strut (added)"),
                ("thick", C[5], "Bed line"),
                ("dash", G.SKIP_RED, "Left out: nothing holds it"),
                ("dash", G.FAINT, "Travel"), ("dots", G.WHITE, "Lattice point"),
                ("dot", G.MARK, "Dwell"), ("dot", (0.95, 0.25, 0.2, 1.0),
                                          "Collision: the nozzle would hit a strut")]
    elif mode == "WIRE_RINGS":
        rows = [("thick", G.COLOURS["SETTINGS"], "Ring (printed flat)"),
                ("line", G.DIM, "Strut (printed in the air)")]
    elif mode == "CURVE":
        rows = [("line", G.COLOURS["SETTINGS"], "Your path"), ("dash", G.FAINT, "Travel")]
    else:
        rows = [("thick", G.F_OUTER, "Outer wall"), ("thick", G.F_INNER, "Inner walls")]
        if mode == "SOLID":
            rows += [("thick", G.F_INFILL, "Infill"), ("thick", G.F_SOLID, "Solid skins")]
        rows += [("line", G.F_SKIRT, "Skirt (S)"), ("line", G.F_BRIM, "Brim (B)")]
    rows += [("num:%d" % n, None, f"{label}: {value}") for n, label, value in _MARKS]
    return rows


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


_MARKS = []


def marked(layout, n, data, prop, **kw):
    """A setting with its marker number in front (remembered for the
    drawing's legend)."""
    try:
        rp = data.bl_rna.properties[prop]
        v = getattr(data, prop)
        if rp.type == 'ENUM':
            v = rp.enum_items[v].name if v in rp.enum_items else v
        elif isinstance(v, float):
            v = f"{v:g}"
        _MARKS.append((n, kw.get("text") or rp.name, str(v)))
    except Exception:
        pass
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
    ap = state.ANALYSIS_POINTS
    if ap is not None and g.source is not None and g.source.name == ap.get("name"):
        P = ap["mm"]

        def make():
            sel = P[:: max(len(P) // 40000, 1)]
            return sel, np.tile([0.0, 0.0, 1.0], (len(sel), 1))
        return ("points", ap["name"], len(P), id(ap)), make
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
        sub.operator("gcg.tool_toggle", text="", icon='HIDE_OFF' if g.tool_on else 'HIDE_ON',
                     emboss=False)


class GCG_PT_view_quick(bpy.types.Panel):
    """The viewport's view switch (next to the slice button): how the sliced
    path is shown. Everything else is in 5 Preview."""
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
        r.prop(g, "show_markers", text="Markers", toggle=True, icon='PMARKER_ACT')
        r.prop(g, "show_collisions", text="Collisions", toggle=True, icon='ERROR')
        r = col.row(align=True)
        r.prop(g, "layer_only", text="Only Layer", toggle=True, icon='SNAP_FACE')
        r.prop(g, "dim_lower", text="Dim Below", toggle=True, icon='MOD_MASK')
        r = col.row(align=True)
        r.prop(g, "show_bed", text="Volume", toggle=True, icon='MESH_GRID')
        r.prop(g, "show_legend", text="Legend", toggle=True, icon='INFO')
        r = col.row(align=True)
        r.prop(g, "on_top", toggle=True)
        r.prop(g, "show_overhang_mesh", text="Overhangs", toggle=True, icon='MOD_SOLIDIFY')
        col = lay.column(align=True)
        sub = col.row(align=True)
        sub.enabled = not g.layer_only
        sub.prop(g, "layer_lo", text="Show From Layer")
        if g.display == "LINES":
            col.prop(g, "line_px")
        col.prop(g, "play_speed", text="Play Speed")


# ------------------------------------------------------------------ 1 Printer
class GCG_PT_printer(Step, bpy.types.Panel):
    bl_label = "Printer"
    bl_order = 0
    digit, colour = '1', 'PRINTER'

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        p = printers.get(g.printer_slug)
        from ..core import profiles
        from . import ams
        row = lay.row(align=True)
        row.prop(g, "printer", text="")
        row.operator("gcg.printer_settings", text="", icon='PREFERENCES')
        row.operator("gcg.printer_edit", text="", icon='ADD').new = True
        # the nozzle and a quality preset for it (0.20)
        nz = ams.nozzle_count(g)
        if nz > 1:
            r = lay.row(align=True)
            r.label(text="Nozzles: " + "  ·  ".join(
                f"{ams.nozzle_name(g, i).replace(' nozzle', '')} {n.diameter:g}"
                for i, n in enumerate(g.nozzles)), icon='TOOL_SETTINGS')
            row = lay.row(align=True)
        else:
            sp = lay.split(factor=0.34, align=True)
            sp.prop(g, "nozzle_choice", text="")
            row = sp.row(align=True)
        row.prop(g, "quality", text="", icon='PRESET')
        if props.quality_modified(g):
            row.operator("gcg.quality_reset", text="", icon='LOOP_BACK')
        row.operator("gcg.profile_save", text="", icon='FILE_TICK')
        if (profiles.get(g.profile_id) or {}).get("user") and g.quality_id.startswith("P:"):
            row.operator("gcg.profile_remove", text="", icon='TRASH')
        # the model
        row = lay.row(align=True)
        row.prop(g, "source", text="", icon='MESH_DATA')
        row.operator("gcg.use_selected", text="", icon='EYEDROPPER')
        row.operator("gcg.place_on_bed", text="", icon='SNAP_FACE_CENTER')
        pr = profiles.get(g.profile_id) if g.quality_id.startswith("P:") else None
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
        fits = None
        if bb is not None:
            fits = printers.bbox_fits(bb[0], bb[1], g.bed_x, g.bed_y, g.bed_z, shape)
        legend = (f"The print volume, {g.bed_x:.0f} x {g.bed_y:.0f} x {g.bed_z:.0f} mm"
                  + (" (round bed)" if rnd else "") + ", with the model in it. "
                  "Its bounding box is green when it fits, red when not"
                  + (". The cross marks the machine's X0 Y0" if any(origin) else ""))
        draw_bed = (lambda: graphs.volume_axo(
            g.bed_x, g.bed_y, g.bed_z, None if bb is None else (tuple(bb[0]), tuple(bb[1])),
            p.get("exclude"), cmake() if cmake else None, _visible(mcol),
            round_bed=rnd, origin=origin))
        picture(lay, context, "bed", str(key), draw_bed, "Print volume", legend, 0.82)
        rows = [("box", graphs.DIM, f"Print volume {g.bed_x:g} x {g.bed_y:g} x {g.bed_z:g} mm"),
                ("fill", (0.25, 0.35, 0.6, 1.0), "The bed" + (" (round)" if rnd else "")),
                ("fill", mcol, "The model (sliced: its path)"),
                ("box", graphs.GOOD, "Its bounding box: fits"),
                ("box", graphs.WARN, "Its bounding box: does not fit")]
        notes = []
        if any(origin):
            notes.append(f"Machine X0 Y0 is {origin[0]:g}, {origin[1]:g} mm from the front-left "
                         "corner (marked)")
        if p.get("exclude"):
            notes.append("The hatched corner is kept free (purge / cutter)")
        detail("bed", "Print volume", str(key), draw_bed, rows, notes)
        if bb is not None:
            size = bb[1] - bb[0]
            caption(lay, "bed", (f"Fits: {size[0]:.0f} x {size[1]:.0f} x {size[2]:.0f} mm" if fits
                                 else f"Does not fit: {size[0]:.0f} x {size[1]:.0f} x "
                                      f"{size[2]:.0f} mm"),
                    'CHECKMARK' if fits else 'ERROR', alert=not fits)
        else:
            caption(lay, "bed", f"{g.bed_x:g} x {g.bed_y:g} x {g.bed_z:g} mm")
        # the analysis, in one line (0.20)
        a = state.ANALYSIS
        if g.source is not None and g.source.type in ('MESH', 'POINTCLOUD'):
            r = lay.row(align=True)
            if a and a.get("points") and not a.get("empty"):
                bits = [f"{a['count']:,} points", f"spacing {a['spacing']:.1f} mm",
                        f"{a['bottom']} on the bed"]
                warn = a.get("too_close") or a.get("duplicates")
                r.operator("gcg.analysis_detail", text=" · ".join(bits) + "  ›",
                           icon='ERROR' if warn else 'POINTCLOUD_DATA')
            elif a and not a.get("empty"):
                bad = (not a["watertight"]) or a["inside_out"]
                bits = ["Closed" if not bad else "Not closed"]
                bits.append(f"{a['overhang_share'] * 100:.0f}% overhang")
                if a.get("needs_support"):
                    bits.append("needs support")
                else:
                    bits.append(f"{a['est_layers']} layers")
                r.alert = bad
                r.operator("gcg.analysis_detail", text=" · ".join(bits) + "  ›",
                           icon='ERROR' if bad or a.get("needs_support") else 'CHECKMARK')
            else:
                r.operator("gcg.analyze", text="Analyze Model", icon='VIEWZOOM')
        st = printers.gcode_status(g.printer_slug)
        if not st["verified"]:
            r = lay.row(align=True)
            r.label(text="Generic start G-code", icon='INFO')
            r.operator("gcg.printer_edit", text="Set Up").new = False


def slot_tiles(layout, g, slots, main_key, columns=4):
    """Slots side by side, like a slicer's AMS view: the name, a colour
    swatch (click: the colour), the filament (click: its settings)."""
    from . import ams
    grid = layout.grid_flow(row_major=True, columns=columns, even_columns=True,
                            even_rows=True, align=False)
    for s in slots:
        c = grid.column(align=True)
        head = c.row(align=True)
        head.alignment = 'CENTER'
        head.scale_y = 0.75
        is_main = s.loaded and s.key == main_key
        head.label(text=ams.display(g, s.key))
        sw = c.row(align=True)
        sw.scale_y = 1.1
        if s.loaded:
            sw.prop(s, "colour", text="")
        else:
            sw.operator("gcg.ams_slot", text="+").slot = s.key
        b = c.row(align=True)
        b.operator("gcg.ams_slot", text=ams.short(s) if s.loaded else "Empty",
                   icon='SOLO_ON' if is_main else 'NONE').slot = s.key
    for _ in range((-len(slots)) % columns):
        grid.column()


def spool_tiles(layout, g, spools, main_key):
    """External spools (0.20.1): with an AMS each is a checkmark and its tile
    shows only when ticked; without one the spool is the filament, always shown."""
    from . import ams
    if not g.use_ams:
        slot_tiles(layout, g, spools, main_key)
        return
    for s in spools:
        layout.prop(s, "loaded", text="External spool" + ("" if s.key.startswith("EXT")
                                                          else f" ({s.key})"))
        if s.loaded:
            slot_tiles(layout, g, [s], main_key)


class GCG_PT_filament(Sub, bpy.types.Panel):
    """The filaments: one spool per nozzle, or the slots of the AMS. Each opens to its
    settings; the main one (star) prints wherever no Material effect says otherwise"""
    bl_label = "Filament"
    glyph = "FILAMENT"
    bl_parent_id = "GCG_PT_printer"

    def draw_header_preset(self, context):
        g = context.scene.gcg
        r = self.layout.row(align=True)
        r.prop(g, "use_ams", text="AMS")
        r.operator("gcg.ams_info", text="", icon='INFO', emboss=False)

    def draw(self, context):
        from . import ams
        g = context.scene.gcg
        lay = self.layout
        if not len(g.ams_slots):
            lay.operator("gcg.ams_load", icon='ADD')
            return
        m = ams.main(g)
        mk = m.key if m is not None else ""
        nz = ams.nozzle_count(g)
        names = printers.tool_setup(g.printer_slug).get("names") or []
        if g.use_ams:
            r = lay.row(align=True)
            r.label(text="AMS units")
            r.prop(g, "ams_units", text="")
        if nz > 1:
            for i in range(nz):
                self._card(lay, g, i, mk)
        else:
            if g.use_ams:
                for u in range(g.ams_units):
                    unit = ams.UNITS[u]
                    slots = [s for s in g.ams_slots if s.key[0] == unit and not ams.is_spool(s.key)]
                    slot_tiles(lay, g, slots, mk)
                lay.separator(factor=0.5)
            spools = [s for s in g.ams_slots if ams.is_spool(s.key)]
            spool_tiles(lay, g, spools, mk)
        if m is None:
            item(lay, 'ERROR', "Load a filament: click a slot", alert=True)
        elif g.use_materials and len(g.materials) > 1:
            st = state.MATERIAL_STATS or {}
            txt = f"{len(g.materials)} filaments"
            if st.get("changes") is not None and not st.get("error"):
                txt += f" · {st['changes']} changes · +{gcode.format_duration(st['time_s'])}"
            lay.label(text=txt + "  (Slice Settings > Multi-Material)", icon='MATERIAL')

    def _card(self, lay, g, i, mk):
        """One nozzle: its size and hot end (cog), what feeds it, the tiles."""
        from . import ams
        box = lay.box()
        n = g.nozzles[i] if i < len(g.nozzles) else None
        hr = box.row(align=True)
        hr.label(text=ams.nozzle_name(g, i), icon='TOOL_SETTINGS')
        if n is not None:
            hr.label(text=f"{n.diameter:g} mm · {n.volume}")
        hr.operator("gcg.nozzle_settings", text="", icon="PREFERENCES").index = i
        r = box.row()
        r.scale_y = 0.8
        r.label(text="Fed by: " + ams.fed_by(g, i))
        nz = ams.nozzle_count(g)
        if g.use_ams:
            if ams.per_slot(g):
                slots = [s for s in g.ams_slots if not ams.is_spool(s.key)
                         and ams.slot_nozzle(g, s.key) == i]
                if slots:
                    slot_tiles(box, g, slots, mk)
            else:
                for u in range(g.ams_units):
                    if ams.unit_nozzle(g, u) != i:
                        continue
                    unit = ams.UNITS[u]
                    r = box.row(align=True)
                    r.label(text=f"AMS {unit}", icon='PACKAGE')
                    other = (i + 1) % nz
                    op = r.operator("gcg.ams_unit_nozzle", icon='ARROW_LEFTRIGHT',
                                    text=f"To {ams.nozzle_name(g, other).replace(' nozzle', '')}")
                    op.unit, op.nozzle = u, other
                    slots = [s for s in g.ams_slots if s.key[0] == unit and not ams.is_spool(s.key)]
                    slot_tiles(box, g, slots, mk)
        spools = [s for s in g.ams_slots if ams.is_spool(s.key) and ams.slot_nozzle(g, s.key) == i]
        if spools:
            spool_tiles(box, g, spools, mk)


# ------------------------------------------------------------------ 1 Printer
def draw_analysis(lay, context):
    """The model's analysis (0.20: the Analyze step became this popup; it
    runs by itself when a model is picked)."""
    g = context.scene.gcg
    r = lay.row(align=True)
    r.label(text=g.source.name if g.source else "No model", icon='MESH_DATA')
    r.operator("gcg.analyze", text="", icon='FILE_REFRESH')
    a = state.ANALYSIS
    if not a or a.get("empty"):
        lay.label(text="Pick a model and press Analyze", icon='INFO')
        return
    if a.get("points"):
        _draw_point_analysis(lay, g, a)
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



def _draw_point_analysis(lay, g, a):
    """A point cloud (0.20.2): what a Point Lattice is built from."""
    from ..core import wireframe
    sx, sy, sz = a["size"]
    lo, hi = np.array(a["bbox_min"]), np.array(a["bbox_max"])
    shape = "round" if g.bed_shape == "ROUND" else "rect"
    col = lay.column(align=True)
    item(col, 'POINTCLOUD_DATA', f"Point cloud: {a['count']:,} points")
    item(col, 'CUBE', f"{sx:.1f} x {sy:.1f} x {sz:.1f} mm")
    c = np.array([g.bed_x / 2, g.bed_y / 2, 0.0])
    half = np.array([sx / 2, sy / 2, 0.0])
    fits = printers.bbox_fits(c - half, c + half + np.array([0, 0, sz]),
                              g.bed_x, g.bed_y, g.bed_z, shape)
    placed = printers.bbox_fits(np.array([lo[0], lo[1], 0.0]), np.array([hi[0], hi[1], 0.0]),
                                g.bed_x, g.bed_y, g.bed_z, shape)
    if not fits:
        item(col, 'ERROR', "Larger than the print volume", alert=True)
    elif not placed or abs(lo[2]) > 0.01:
        item(col, 'INFO', "Fits, but is not on the bed: Place on Bed")
    else:
        item(col, 'CHECKMARK', "Fits the print volume and stands on the bed")
    col = lay.column(align=True)
    item(col, 'DRIVER_DISTANCE', f"Spacing {a['spacing']:.2f} mm (closest {a['spacing_min']:.2f} mm)")
    if a.get("too_close"):
        item(col, 'ERROR', f"Points closer than 2 line widths ({2 * a['line_width']:.1f} mm): "
                           "struts there will merge", alert=True)
    if a.get("duplicates"):
        item(col, 'ERROR', f"{a['duplicates']:,} duplicate points (printed once)", alert=True)
    item(col, 'TRIA_DOWN_BAR', f"{a['bottom']} point(s) on the lowest level")
    if a["bottom"] < 3:
        item(col, 'ERROR', "Stands on fewer than 3 points: it may tip over", alert=True)
    item(col, 'SORTTIME', f"{a['levels']:,} heights")
    if a["count"] > wireframe.LATTICE_CONFIRM:
        item(col, 'INFO', "Large lattice: slicing asks first (it takes a while)")
    if g.mode != "WIRE_LATTICE":
        item(col, 'ERROR', "A point cloud prints as a Point Lattice (Slice Settings)", alert=True)


# ------------------------------------------------------------------ 3 Settings
MODE_LEGEND = {
    "SPIRAL": "One continuous line that rises around the model (vase mode). The numbered "
              "markers are the numbered settings below",
    "SHELL": "A cut through the walls: skirt (S) and brim (B) at the foot, outer wall orange, "
             "inner walls yellow. The numbered markers are the numbered settings below",
    "SOLID": "A cut through the print: outer wall orange, inner walls yellow, infill red, "
             "solid skins purple, skirt (S) and brim (B) at the foot. The numbered markers are "
             "the numbered settings below",
    "WIRE_RINGS": "Rings printed flat, joined by struts printed in the air. The numbered "
                  "markers are the numbered settings below",
    "WIRE_LATTICE": "A small piece of your point cloud sliced for real with these settings "
                    "(the refresh button picks another piece). Its lowest points count as held "
                    "where the whole cloud holds them. Colours: the kind of line. The numbered "
                    "markers are the numbered settings below",
    "CURVE": "Your own path from a curve or mesh edges, with its point attributes. The "
             "numbered markers are the numbered settings below",
}


def graphs_title(mode):
    return {"SPIRAL": "Spiral", "SHELL": "Shell", "SOLID": "Solid", "WIRE_RINGS": "Wireframe",
            "WIRE_LATTICE": "Point Lattice", "CURVE": "Custom"}.get(mode, mode)


def diagram_params(g):
    d = {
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
    if g.mode == "WIRE_LATTICE":
        for k in ("lat_classic", "lat_min_angle", "lat_max_bridge", "lat_max_cant", "lat_chain",
                  "lat_unsupported", "lat_support_angle", "lat_from_bed", "lat_pillar_angle",
                  "bridge_sag", "cant_sag", "cant_dwell", "apex_sag", "apex_knot", "foot_knot",
                  "knot_sync", "foot_dwell_ms", "tol", "strand_width"):
            d[k] = getattr(g, k)
        d["line_width"] = g.strand_width
        d["lat_seed"] = g.lat_preview_seed
    return d


_PIECE = {}


def lattice_piece(g):
    """(key, points, standing) of the piece of the point cloud the lattice
    drawing shows (from the analysis in memory: panels never sample)."""
    ap = state.ANALYSIS_POINTS
    if ap is None or g.source is None or g.source.name != ap.get("name"):
        return ("demo",), None, None
    a = state.ANALYSIS or {}
    key = (ap["name"], len(ap["mm"]), id(ap), int(g.lat_preview_seed), round(g.tol, 4))
    if _PIECE.get("key") != key:
        pts, held = graphs.lattice_piece(ap["mm"], g.lat_preview_seed, g.tol, a.get("spacing"))
        _PIECE.update(key=key, pts=pts, held=held)
    return key, _PIECE["pts"], _PIECE["held"]


class GCG_PT_settings(Step, bpy.types.Panel):
    bl_label = "Slice Settings"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 2
    digit, colour = '2', 'SETTINGS'

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        grid = lay.grid_flow(row_major=True, columns=3, even_columns=True, align=True)
        grid.prop(g, "mode", expand=True)
        m = g.mode
        dp = diagram_params(g)
        key = "mode " + m + " " + str(sorted((k, round(v, 4) if isinstance(v, float) else v)
                                             for k, v in dp.items()))
        if m == "WIRE_LATTICE":
            pk, pts, held = lattice_piece(g)
            key += str(pk)
            dp["lat_points"], dp["lat_standing"] = pts, held
        draw_mode = (lambda m=m, dp=dp: graphs.mode_diagram(m, dp))
        picture(lay, context, "mode", key, draw_mode, graphs_title(m), MODE_LEGEND.get(m, ""), 0.9)
        _MARKS.clear()
        caption_at = lay.column()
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
            r = col.row(align=True)
            r.use_property_split = False
            r.prop(g, "wire_mode", expand=True)
            col.separator()
            col.prop(g, "neighbors")
            col.prop(g, "lat_diagonals")
            col.prop(g, "tol")
            col.prop(g, "strand_width")
            marked(col, 1, g, "dwell_ms")
            col.prop(g, "clearance")
            warn = (state.BASE.meta.get("lattice_grid_warning") if state.BASE is not None
                    else "") or ""
            if warn:
                b = lay.box()
                for j, line in enumerate(_wrap_text(warn, 46)):
                    r = b.row()
                    r.alert = True
                    r.label(text=line, icon='ERROR' if j == 0 else 'BLANK1')
        else:
            marked(col, 1, g, "attr_flow", text="Flow")
            marked(col, 2, g, "attr_speed", text="Speed")
            marked(col, 3, g, "attr_pause", text="Pause (ms)")
            marked(col, 4, g, "attr_travel", text="Travel (0/1)")
            col.prop(g, "curve_speed_is_factor")
            col.prop(g, "layer_height")
            col.prop(g, "line_width")
        if m in ("WIRE_RINGS", "WIRE_LATTICE"):
            # the wireframe settings belong here (0.23), below a thin line
            lay.separator(type='LINE')
            r = lay.row()
            r.label(text="Wireframe" if m == "WIRE_RINGS" else "Lines and Points",
                    icon_value=graphs.icon("glyph WIRE", lambda: graphs.glyph("WIRE")))
            _Wire.draw_into(lay, context)
            lay.separator(type='LINE')
        if m in ("SPIRAL", "SHELL", "SOLID", "WIRE_RINGS"):
            row = lay.row(heading="Start Height")
            row.prop(g, "use_z_start", text="")
            sub = row.row()
            sub.enabled = g.use_z_start
            sub.prop(g, "z_start", text="")
        lay.prop(g, "use_mesh_normals")
        detail("mode", graphs_title(m), key, draw_mode, mode_rows(m), [MODE_LEGEND.get(m, "")])
        if m == "WIRE_LATTICE":
            r = caption_at.row(align=True)
            r.alignment = 'CENTER'
            r.operator("gcg.pic_detail", text=graphs_title(m) + " · legend  ›",
                       icon='INFO').name = "mode"
            r.operator("gcg.lattice_piece_next", text="", icon='FILE_REFRESH')
        else:
            caption(caption_at, "mode", graphs_title(m) + " · legend")


def _num3(v):
    a = abs(v)
    if a >= 1000 or (0 < a < 0.01):
        return f"{v:.3g}"
    return f"{v:.3f}".rstrip("0").rstrip(".") if a < 10 else f"{v:.1f}"


class GCG_PT_multi(Sub, bpy.types.Panel):
    """Prints with several filaments: in which order they print, purging, the idle nozzles,
    the prime tower and what the changes cost"""
    bl_label = "Multi-Material"
    bl_parent_id = "GCG_PT_settings"
    bl_options = {'DEFAULT_CLOSED'}
    glyph = "FILAMENT"

    def draw(self, context):
        from . import ams
        g = context.scene.gcg
        lay = self.layout
        setup = printers.tool_setup(g.printer_slug)
        n = len(g.materials)
        if n < 2:
            col = lay.column(align=True)
            col.label(text="One filament in this print.", icon='INFO')
            col.label(text="A Material effect (4 Modify Path) or a", icon='BLANK1')
            col.label(text="support filament adds another.", icon='BLANK1')
        else:
            row = lay.row(align=True)
            for m in g.materials:
                row.label(text=m.name, icon_value=mat_swatch(m.colour))
        body = lay.column()
        body.active = n > 1
        _split(body)
        col = body.column(align=True)
        r = col.row()
        r.active = g.mode in ("SHELL", "SOLID")
        r.prop(g, "material_order")
        col.prop(g, "material_merge")
        changer = setup["kind"] == "filament" or setup.get("filament_changer") or g.use_ams
        if changer:
            col = body.column(align=True)
            col.prop(g, "flush_volume", text="Purge (mm³)")
            col.prop(g, "flush_by_colour")
        if setup["count"] > 1 and not setup.get("dynamic_nozzles"):
            body.prop(g, "idle_temps")
        box = body.box()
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
            box.label(text="Off: Bambu Lab purges through its chute", icon='INFO')
        for w in ams.nozzle_warnings(g):
            item(lay, 'ERROR', w, alert=True)
        st = state.MATERIAL_STATS
        if n < 2 or st is None:
            return
        if st.get("error"):
            item(lay, 'ERROR', st["error"], alert=True)
            return
        box = lay.box()
        box.label(text=f"{st['changes']} change(s), +{gcode.format_duration(st['time_s'])}, "
                       f"{st['purge_g']:.1f} g purged", icon='TIME')
        if st["switches"]:
            box.label(text=f"{st['switches']} nozzle switch(es)", icon='BLANK1')
        for j, u in sorted(st["used"].items()):
            if j < len(g.materials) and u["mm"] > 0:
                box.label(text=f"{g.materials[j].name}: {u['g']:.1f} g ({u['mm'] / 1000:.2f} m)",
                          icon_value=mat_swatch(g.materials[j].colour))
        for w in (st.get("setup_problems") or []) + (st.get("reach") or []):
            for k, line in enumerate(_wrap_text(w, 38)):
                item(lay, 'ERROR' if k == 0 else 'BLANK1', line, alert=True)
        for w in st.get("adhesion") or []:
            for k, line in enumerate(_wrap_text(w, 38)):
                item(lay, 'INFO' if k == 0 else 'BLANK1', line)
        if setup["count"] > 1 and g.mode in ("WIRE_RINGS", "WIRE_LATTICE", "CURVE"):
            r = lay.row(align=True)
            r.operator("gcg.idle_check", icon='MOD_PHYSICS')
            ic = state.IDLE_CHECK
            if ic is not None:
                r = lay.row()
                r.alert = bool(ic["hits"])
                r.label(text=(f"{ic['hits']} spot(s): an idle nozzle hits the print" if ic["hits"]
                              else "Idle nozzles clear the print"),
                        icon='ERROR' if ic["hits"] else 'CHECKMARK')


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


def _head(layout, text):
    """A small heading inside a section (no sub-panel)."""
    r = layout.row()
    r.active = False
    r.label(text=text)


class _Wire:
    """The Wireframe / Point Lattice settings, drawn inside Slice Settings
    under a line (0.23: no sub-panel of their own)."""

    @classmethod
    def draw_into(cls, layout, context):
        w = cls()
        w.layout = layout
        w.draw(context)

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        _split(lay)
        if g.mode == "WIRE_LATTICE":
            self._lattice(context, lay, g)
            return
        rings = g.mode == "WIRE_RINGS" and g.wire_structure == "RINGS"
        edges = g.mode == "WIRE_RINGS" and g.wire_structure == "EDGES"
        if rings:
            # the pattern of the struts between two rings
            lay.prop(g, "wire_pattern")
            rings_mid = g.wire_rings and g.ring_every == 1
            key = f"wire pattern {g.wire_pattern} {rings_mid} {g.wire_rings}"
            picture(lay, context, "wire", key, lambda: graphs.wire_pattern(
                g.wire_pattern, rings_mid, g.wire_rings), "Strut pattern",
                "The struts between two rings, seen from the side: bottom ring, the struts "
                "up and down, top ring", 0.45, design=graphs.SIZE)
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
            _head(lay, "Struts")
            col = lay.column(align=True)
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
        from . import calib
        calib.hotend_row(lay, g)

    def _lattice(self, context, lay, g):
        """Point Lattice (0.21): every kind of line with its own speed,
        flow, sag compensation, dwell and fan."""
        classic = g.lat_classic
        _head(lay, "Struts")
        col = lay.column(align=True)
        col.prop(g, "speed_strut", text="Speed")
        col.prop(g, "strut_flow", text="Flow")
        col.prop(g, "speed_down")
        col.prop(g, "lat_down_angle")
        col.prop(g, "lat_contact")
        col.prop(g, "foot_dwell_ms")
        col.prop(g, "apex_sag")
        col.prop(g, "apex_knot")
        sub = col.column(align=True)
        sub.active = not g.knot_sync
        sub.prop(g, "foot_knot")
        col.prop(g, "knot_sync")
        col.enabled = not classic
        _head(lay, "Bridges")
        col = lay.column(align=True)
        col.enabled = not classic
        marked(col, 2, g, "bridge_speed", text="Speed")
        col.prop(g, "bridge_flow", text="Flow")
        col.prop(g, "bridge_sag", text="Sag Compensation")
        col.prop(g, "fan_bridge", text="Fan")
        _head(lay, "Cantilevers")
        col = lay.column(align=True)
        col.enabled = not classic
        marked(col, 3, g, "cant_speed", text="Speed")
        col.prop(g, "cant_flow", text="Flow")
        col.prop(g, "cant_sag", text="Sag Compensation")
        col.prop(g, "cant_dwell")
        col.prop(g, "fan_cant", text="Fan")
        _head(lay, "Ooze")
        col = lay.column(align=True)
        col.prop(g, "lat_ooze")
        sub = col.column(align=True)
        sub.active = g.lat_ooze
        sub.prop(g, "lat_ooze_length")
        sub.prop(g, "lat_ooze_ms")
        col.prop(g, "lat_coast", text="Coast (cantilevers)")
        _head(lay, "Bed Lines")
        col = lay.column(align=True)
        col.prop(g, "ring_flow", text="Flow")
        if g.wire_mode == "TRUSS":
            col.prop(g, "triangulate")
        # 0.22: values per point, read from the cloud's attributes
        # 0.26: only when switched on (the fields open with the checkbox)
        r = lay.row()
        r.enabled = not classic
        r.use_property_split = False
        r.prop(g, "lat_use_attrs", text="Values per Point (attributes)")
        if g.lat_use_attrs:
            col = lay.column(align=True)
            col.enabled = not classic
            col.prop(g, "lat_attr_speed", text="Speed (mm/s)")
            col.prop(g, "lat_attr_flow", text="Flow (x)")
            col.prop(g, "lat_attr_sag", text="Sag (mm)")
            col.prop(g, "lat_attr_fan", text="Fan (0-1)")
            col.prop(g, "lat_attr_dwell", text="Dwell (ms)")
            got = [n for n in (g.lat_attr_speed, g.lat_attr_flow, g.lat_attr_sag,
                               g.lat_attr_fan, g.lat_attr_dwell)
                   if n and n in (state.POINT_ATTRS or [])]
            r = lay.row()
            r.alignment = 'RIGHT'
            r.label(text=("On the model: " + ", ".join(got)) if got else
                    "A line takes its end point's value", icon='CHECKMARK' if got else 'INFO')
            r = lay.row()
            r.alignment = 'RIGHT'
            r.label(text="Pause, material: Modify Path", icon='BLANK1')
        _head(lay, "Hot End")
        lay.prop(g, "check_collisions")
        from . import calib
        calib.hotend_row(lay, g)
        lay.prop(g, "lat_classic")


class GCG_PT_overhangs(Sub, bpy.types.Panel):
    """Point Lattice: which lines count as held, how far overhangs may reach,
    and what happens to lines nothing holds"""
    bl_label = "Overhangs"
    bl_parent_id = "GCG_PT_settings"
    glyph = "SUPPORT"

    @classmethod
    def poll(cls, context):
        return context.scene.gcg.mode == "WIRE_LATTICE"

    def draw(self, context):
        g = context.scene.gcg
        lay = self.layout
        _split(lay)
        lay.active = not g.lat_classic
        if g.lat_classic:
            lay.label(text="2_4 Order: no support rules", icon='INFO')
        col = lay.column(align=True)
        col.prop(g, "lat_min_angle")
        col.prop(g, "lat_max_bridge")
        col.prop(g, "lat_max_cant")
        col.prop(g, "lat_chain")
        lay.label(text="Lines nothing holds:")
        r = lay.row(align=True)
        r.use_property_split = False
        r.prop(g, "lat_unsupported", expand=True)
        if g.lat_unsupported == "SUPPORT":
            col = lay.column(align=True)
            marked(col, 4, g, "lat_support_angle")
            col.prop(g, "lat_from_bed")
        if g.wire_mode == "PILLARS":
            lay.prop(g, "lat_pillar_angle")
        st = state.BASE.meta.get("lattice_counts") if (state.BASE is not None
                                                        and state.BASE.meta) else None
        if st and g.mode == "WIRE_LATTICE":
            box = lay.box()
            c = box.column(align=True)
            c.scale_y = 0.8
            for name, n in st.items():
                if n:
                    c.label(text=f"{name}: {n:,}")
            sk = state.BASE.meta.get("lattice_skipped")
            if sk is not None and len(sk):
                c.label(text=f"Left out: {len(sk):,}", icon='ERROR')


class GCG_PT_calibration(Sub, bpy.types.Panel):
    """A test piece: bridges and cantilevers of growing length. Print it once per
    filament and read off what held"""
    bl_label = "Calibration"
    bl_parent_id = "GCG_PT_settings"
    bl_options = {'DEFAULT_CLOSED'}
    glyph = "ADHESION"

    @classmethod
    def poll(cls, context):
        return context.scene.gcg.mode == "WIRE_LATTICE"

    def draw(self, context):
        from . import calib
        calib.draw_calibration_panel(self.layout, context)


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
        from . import ams
        r = lay.row(align=True)
        s = ams.find(g, g.support_slot) if g.support_slot else None
        if s is not None and s.loaded and ams.shown(g, s):
            r.label(text=f"Filament: {ams.label(s, g)}", icon_value=mat_swatch(s.colour))
        else:
            r.label(text="Filament: same as the model", icon='MATERIAL')
        op = r.operator("gcg.pick_slot", text="", icon='DOWNARROW_HLT')
        op.target = "SUPPORT"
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


# ------------------------------------------------------------------ 3 Slice
class GCG_PT_slice(Step, bpy.types.Panel):
    bl_label = "Slice"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 3
    digit, colour = '3', 'SLICE'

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
        if item.type == "MATERIAL":
            from . import ams
            s = ams.find(context.scene.gcg, item.slot)
            if s is not None and s.loaded:
                row.label(text="", icon_value=mat_swatch(s.colour))
            else:
                row.label(text="", icon='ERROR')


class GCG_MT_add_effect(bpy.types.Menu):
    bl_label = "Add Effect"
    bl_idname = "GCG_MT_add_effect"

    def draw(self, context):
        by = {p[0]: p for p in PRESETS}
        for ident in MENU:
            if ident is None:
                self.layout.separator()
                continue
            _i, label, _d, icon = by[ident]
            self.layout.operator("gcg.effect_add", text=label, icon=icon).preset = ident


class GCG_PT_modify(Step, bpy.types.Panel):
    bl_label = "Modify Path"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 4
    digit, colour = '4', 'MODIFY'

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

    def _where_graph(self, context, lay, g, e):
        """The Where's values (histogram over the input range) with the weight curve, or
        for Material effects the material each value prints in (0.18)."""
        key = ("where", state.VERSION, len(state.CHANNELS), g.effect_index,
               str(sorted((k, str(v)) for k, v in bridge.effect_dicts(context.scene, False)[
                   g.effect_index].items())),
               tuple(tuple(round(c, 3) for c in m.colour) for m in g.materials),
               tuple((x.type, x.enabled, x.material, round(x.threshold, 4), x.mask, x.mask_name)
                     for x in g.effects))
        key = "where " + str(hash(key))
        hit = _MASKS.get(key)
        if hit is None:
            try:
                info = bridge.where_graph(context.scene, g.effect_index)
            except Exception:
                import traceback
                traceback.print_exc()
                info = None
            if info is None:
                if e.mask in ("VGROUP", "ATTRIBUTE") and state.BASE is not None:
                    lay.label(text="Values not sampled yet: Refresh", icon='INFO')
                return
            lo, hi = info["lo"], info["hi"]
            cap = f"{info['share'] * 100:.0f}% of points"
            if e.mask == "ATTRIBUTE":
                cap = f"{_num3(lo)} … {_num3(hi)}  ·  " + cap
            hit = (info, cap)
            _MASKS.clear()
            _MASKS[key] = hit
        info = hit[0]
        mats = [tuple(m.colour) for m in g.materials]
        if e.type == "MATERIAL":
            legend = ("How often each value occurs (left = lowest, right = highest), each bar "
                      "in the colour of the filament it prints in; a vertical line where the "
                      "next filament starts (every Material effect on the same Where)")
        else:
            legend = ("How often each value occurs (left = lowest, right = highest), bars "
                      "brighter where the effect is stronger; the white curve is the weight "
                      "0..1, the vertical lines mark where it starts" +
                      (" and the threshold" if e.type in ("PAUSE", "OPEN") else " and is full"))
        if e.mask == "ATTRIBUTE":
            legend += f". Values {_num3(info['lo'])} to {_num3(info['hi'])}"

        def half(side, info=info, mats=mats):
            img = graphs.where_graph(info, mats, w=256, h=128)
            k = img.shape[1] // 2
            return (img[:, :k] if side == 0 else img[:, k:]).copy()
        scl = pic(lay, context, "where_l", key + " L", lambda: half(0), "Where", legend,
                  1.0, design=128, count=2)
        pic(lay, context, "where_r", key + " R", lambda: half(1), "Where", legend,
            1.0, design=128, count=2)
        show_pics(lay, context, [("where_l", scl), ("where_r", scl)])
        r = lay.row()
        r.alignment = 'CENTER'
        r.scale_y = 0.7
        r.label(text=hit[1])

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
            row = col.row(align=True)
            if src is not None and src.type in ('MESH', 'POINTCLOUD') and g.mode != "WIRE_LATTICE":
                row.prop_search(e, "mask_name", src.data, "attributes", text="Attribute")
            else:
                row.prop(e, "mask_name", text="Attribute")
            row.operator("gcg.point_attribute_pick", text="", icon='VIEWZOOM').index = g.effect_index
            r = col.row(align=True)
            r.prop(e, "attr_auto", toggle=True)
            if not e.attr_auto:
                r.prop(e, "attr_lo")
                r.prop(e, "attr_hi")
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
            r = sub.row(align=True)
            r.prop(e, "remap_lo")
            r.prop(e, "remap_hi")
            r = sub.row(align=True)
            r.prop(e, "gamma")
            r.prop(e, "invert", toggle=True)
            self._where_graph(context, box, g, e)
        box.prop(e, "strength")
        box.label(text="Acts On")
        grid = box.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
        grid.use_property_split = False
        grid.prop(e, "features", expand=True)
        # -- what
        col = box.column(align=True)
        t = e.type
        if t in ("DISPLACE", "ZOFFSET", "FLOW", "SPEED", "WIDTH", "PAUSE", "OPEN", "MATERIAL"):
            col.prop(e, "pattern")
        if t == "MATERIAL":
            from . import ams
            s = ams.find(g, e.slot)
            r = col.row(align=True)
            sub = r.row(align=True)
            if s is not None and s.loaded and ams.shown(g, s):
                sub.label(text=ams.label(s, g), icon_value=mat_swatch(s.colour))
            else:
                sub.alert = True
                sub.label(text="Pick a filament", icon='ERROR')
            op = r.operator("gcg.pick_slot", text="", icon='DOWNARROW_HLT')
            op.target, op.index = "EFFECT", g.effect_index
            col.prop(e, "threshold", text="Where Weight Above")
            if e.mask != "ALL":
                col.operator("gcg.material_next", icon='ADD')
        p = e.pattern
        amount_name = {"DISPLACE": "Distance (mm)", "ZOFFSET": "Height (mm)", "FLOW": "Flow at 1",
                       "SPEED": "Speed at 1", "WIDTH": "Width at 1", "PAUSE": "Dwell (ms)"}.get(t)
        if amount_name and t in ("FLOW", "SPEED", "WIDTH") and e.mask != "ALL":
            r = col.row(align=True)
            r.use_property_split = False
            r.prop(e, "amount_lo", text=amount_name.replace(" at 1", " at 0"))
            r.prop(e, "amount", text="at 1")
        elif amount_name:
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
            col.prop(e, "dwell_scaled")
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
        # -- the pattern
        if t != "SMOOTH" and p != "CONSTANT":
            d = {"pattern": p, "scale": e.scale, "seed": e.seed, "octaves": e.octaves,
                 "wave_along": e.wave_along, "count": e.count, "bias": e.bias,
                 "phase": e.phase * 57.2958, "cell_angle": e.cell_angle}
            key = "pat " + str(sorted(d.items()))
            picture(box, context, "pattern", key,
                    lambda: graphs.pattern_curve(profile_curve(d)), "Pattern",
                    "The pattern along the path: up = full amount outwards, the middle line "
                    "= none, down = inwards", 0.5, design=graphs.SIZE)


# ------------------------------------------------------------------ 5 Preview
class GCG_PT_preview(Step, bpy.types.Panel):
    bl_label = "Preview"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 5
    digit, colour = '5', 'PREVIEW'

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
        zs = tp.pos[(tp.layer == hi) & ~tp.travel, 2]  # printed points: not the travel lifts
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


# ------------------------------------------------------------------ 6 Export
class GCG_PT_export(Step, bpy.types.Panel):
    bl_label = "Export"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 6
    digit, colour = '6', 'EXPORT'

    def draw(self, context):
        from .operators import export_folder
        g = context.scene.gcg
        lay = self.layout
        lay.row().prop(g, "export_mode", expand=True)
        _split(lay)
        bambu = printers.is_bambu(g.printer_slug)
        mode = g.export_mode
        ext = {"GEOMETRY": ".gcode",
               "REFERENCE": ".gcode.3mf" if g.reference_path.lower().endswith(".3mf")
               else "_merged.gcode",
               "STANDALONE": ".gcode.3mf" if bambu and g.gcode_3mf else ".gcode"}[mode]
        # where to (nothing is written before a folder is picked)
        folder = export_folder(g)
        box = lay.box()
        box.label(text="Save to", icon='FILE_FOLDER')
        col = box.column(align=True)
        r = col.row(align=True)
        r.alert = folder is None
        r.prop(g, "output_dir", text="Folder")
        col.prop(g, "file_name", text="Name")
        name = bpy.path.clean_name(g.file_name.strip() or (g.source.name if g.source else "toolpath"))
        if folder is None:
            item(box, 'ERROR', "Pick a folder first", alert=True)
        else:
            r = box.row()
            r.alignment = 'RIGHT'
            exists = os.path.exists(os.path.join(folder, name + ext))
            r.alert = exists
            r.label(text=name + ext + ("  (exists: Export asks)" if exists else ""),
                    icon='ERROR' if exists else 'FILE')
        # what goes around the path
        box = lay.box()
        if mode == "REFERENCE":
            box.label(text="Reference", icon='LINKED')
            row = box.row(align=True)
            row.prop(g, "reference_path", text="File")
            row.operator("gcg.load_reference", text="", icon='FILEBROWSER')
            if g.reference_info:
                box.label(text=g.reference_info, icon='CHECKMARK')
            col = box.column(align=True)
            col.label(text="Its start, end, calibration and filament slot are", icon='INFO')
            col.label(text="used: slice it with the filament and slot you want.", icon='BLANK1')
            box.prop(g, "bed_leveling")
        elif mode == "STANDALONE":
            box.label(text="From the printer", icon='SETTINGS')
            _start_end_line(box, g)
            _pause_line(box, g)
            col = box.column(align=True)
            col.use_property_split = False
            if bambu:
                col.prop(g, "gcode_3mf", text="Bambu Plate File (.gcode.3mf)")
            col.prop(g, "purge")
            col.prop(g, "bed_leveling")
        else:
            col = box.column(align=True)
            col.label(text="The ;GH geometry file for gcode_merger", icon='INFO')
            col.label(text="(.py / _web.html): no start, end or temperatures.", icon='BLANK1')
        if mode == "REFERENCE":
            _pause_line(lay.box(), g)
        # printing onto something (optional)
        if mode != "GEOMETRY":
            box = lay.box()
            box.use_property_split = False
            box.prop(g, "use_origin")
            if g.use_origin:
                col = box.column(align=True)
                col.prop(g, "origin_object")
                col.prop(g, "origin_confirm")
                sub = col.row(align=True)
                sub.active = not g.origin_confirm
                sub.prop(g, "origin_pause_ms")
                if g.origin_object is None:
                    item(box, 'ERROR', "Pick the object to drive to", alert=True)
        st = state.MATERIAL_STATS
        if g.use_materials and len(g.materials) > 1:
            b = lay.box()
            if mode == "GEOMETRY":
                item(b, 'ERROR', "The geometry file has no materials", alert=True)
            else:
                n = st.get("changes", 0) if st and not st.get("error") else 0
                b.label(text=f"{len(g.materials)} materials, {n} change(s)", icon='MATERIAL')
                if mode == "REFERENCE":
                    b.label(text="Changes, start and end from the reference", icon='BLANK1')
                elif st and st.get("source"):
                    for k, line in enumerate(_wrap_text("Changes: " + st["source"], 46)):
                        b.label(text=line, icon='BLANK1')
        for prob in (state.PROBLEMS or [])[:3]:
            item(lay, 'ERROR', prob, alert=True)
        if state.PROBLEMS:
            lay.prop(g, "allow_outside")
        col = lay.column()
        col.enabled = folder is not None
        _big(col, "gcg.export", 'EXPORT', "Export " + {"GEOMETRY": "Geometry",
                                                       "REFERENCE": "Merged",
                                                       "STANDALONE": "G-code"}[mode])
        row = lay.row(align=True)
        row.operator("gcg.open_folder", icon='FILE_FOLDER')
        row.operator("gcg.export_mesh_3mf", icon='MESH_DATA')
        if mode == "REFERENCE":
            row.operator("gcg.show_report", icon='TEXT')
        box = lay.box()
        box.use_property_split = False
        row = box.row(align=True)
        row.operator("gcg.print_report", icon='DOCUMENTS')
        row.operator("gcg.open_report", text="", icon='URL')
        row.operator("gcg.load_report", text="", icon='IMPORT')
        box.prop(g, "report_on_export", text="With Every Export")
        if g.last_export:
            r = lay.row()
            r.alignment = 'RIGHT'
            r.label(text="Last: " + os.path.basename(g.last_export), icon='CHECKMARK')


def _start_end_line(layout, g):
    """The printer's start / end G-code, with a way to set it up."""
    st = printers.gcode_status(g.printer_slug)
    r = layout.row(align=True)
    if st["verified"]:
        r.label(text="Start / end: " + {"sliced": "from a sliced file",
                                        "imported": "from your slicer",
                                        "bambu_studio": "Bambu Studio's"}.get(st["start"],
                                                                              "your own"),
                icon='CHECKMARK')
    else:
        r.alert = True
        r.label(text="Start / end: generic, not verified", icon='ERROR')
        r.operator("gcg.printer_edit", text="Set Up", icon='PREFERENCES').new = False
    if g.start_text is not None or g.end_text is not None:
        # older files could replace them here; the printer setup owns them now
        r = layout.row(align=True)
        r.label(text="This file replaces them (text blocks)", icon='INFO')
        r.operator("gcg.clear_overrides", text="", icon='X')


def _pause_line(layout, g):
    """The printer's pause command (Printer > Set Up), or a warning."""
    cmd = g.pause_gcode.strip() or printers.pause_gcode(g.printer_slug)
    r = layout.row(align=True)
    if cmd:
        own = " (this file)" if g.pause_gcode.strip() else ""
        r.label(text=f"Pause: {cmd.splitlines()[0][:28]}{own}", icon='CHECKMARK')
        if own:
            r.operator("gcg.clear_overrides", text="", icon='X')
    else:
        r.alert = True
        r.label(text="No pause command: pauses are left out", icon='ERROR')
        r.operator("gcg.printer_edit", text="Set Up", icon='PREFERENCES').new = False


_FOLD_GEN = [0]
_FOLD_KEEP = ("GCG_PT_title", "GCG_PT_view_quick")
_FOLD_OPEN = ("GCG_PT_printer", "GCG_PT_filament")


def fold_sections():
    """Every section closed but the printer (0.23: GCODE GEN switched on).
    Blender keeps a panel's open state by its id and offers no way to set
    it, so the panels are registered again under new ids: Blender sees new
    panels and opens them as their bl_options say (DEFAULT_CLOSED)."""
    cl = [c for c in CLASSES if issubclass(c, bpy.types.Panel) and c.__name__ not in _FOLD_KEEP]
    for c in reversed(cl):
        try:
            bpy.utils.unregister_class(c)
        except RuntimeError:
            pass
    _FOLD_GEN[0] += 1
    ids = {}
    for c in cl:
        ids[c.__name__] = f"{c.__name__}_{_FOLD_GEN[0]}"
        c.bl_idname = ids[c.__name__]
        opts = set(c.__dict__.get("bl_options", set()) or getattr(c, "bl_options", set()))
        if c.__name__ in _FOLD_OPEN:
            opts.discard('DEFAULT_CLOSED')
        else:
            opts.add('DEFAULT_CLOSED')
        c.bl_options = opts
    for c in cl:
        par = c.__dict__.get("_parent0")
        if par is None:
            par = getattr(c, "bl_parent_id", "")
            c._parent0 = par
        if par:
            c.bl_parent_id = ids.get(par, par)
        bpy.utils.register_class(c)
    return None


CLASSES = (GCG_UL_effects, GCG_MT_add_effect, GCG_PT_title, GCG_PT_view_quick, GCG_PT_printer, GCG_PT_filament,
           GCG_PT_settings, GCG_PT_multi, GCG_PT_support, GCG_PT_adaptive, GCG_PT_adhesion, GCG_PT_speeds, GCG_PT_retraction,
           GCG_PT_overhangs, GCG_PT_calibration, GCG_PT_mix, GCG_PT_wire_density,
           GCG_PT_slice, GCG_PT_modify, GCG_PT_preview, GCG_PT_export)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    for n in PIC_NAMES:
        setattr(bpy.types.WindowManager, "gcg_pic_" + n,
                bpy.props.EnumProperty(name=" ", items=_pic_items_for(n)))


def unregister():
    for n in PIC_NAMES:
        try:
            delattr(bpy.types.WindowManager, "gcg_pic_" + n)
        except AttributeError:
            pass
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
