"""0.22: the hot-end editor and the calibration catalogue (side windows,
their buttons, the JPG).

The catalogue is core/calibration.py: test pieces on your lattice grid,
each with its own values per point. The window slices it with the current
settings (the same engine as the real slice) and shows it page by page;
Save as JPG writes the whole sheet with every piece's settings.
"""

import json
import math
import os

import bpy
import numpy as np
from bpy.props import EnumProperty, IntProperty

from . import bridge, graphs, live, side, state


def _g(context):
    return context.scene.gcg


# --------------------------------------------------------------------------
# Hot end
# --------------------------------------------------------------------------

def ensure_hotend_rows(g):
    """A new scene has no rows yet: fill them from the profile text."""
    if len(g.hotend_rows):
        return
    from ..core import hotends
    from . import props
    rows = hotends.from_text(g.nozzle_profile) or hotends.BUILTIN["generic"][1]
    live.SUSPEND += 1
    try:
        if not g.get("hotend_id"):
            g["hotend_id"] = "generic" if rows == hotends.clean(hotends.BUILTIN["generic"][1]) \
                else "custom"
        props.write_hotend(g, rows)
    finally:
        live.SUSPEND -= 1


def hotend_row(layout, g):
    """The hot-end dropdown with its gear (Wireframe / Point Lattice)."""
    row = layout.row(align=True)
    row.prop(g, "hotend", text="Hot End")
    row.operator("gcg.hotend_edit", text="", icon='PREFERENCES')
    if not g.hotend_measured:
        r = layout.row()
        r.alignment = 'RIGHT'
        r.label(text="Approximate: measure yours (gear)", icon='INFO')


def draw_hotend_editor(layout, context):
    from ..core import hotends
    from . import props
    g = _g(context)
    rows = props.hotend_rows(g)
    ang = hotends.clear_angle(rows)
    layout.label(text="Hot End: the shape the collision check uses")
    layout.prop(g, "hotend", text="")
    key = f"hotend {rows} {ang:.1f} {graphs.theme()}"
    ui = context.preferences.system.ui_scale or 1.0
    ic = graphs.icon(key, lambda: graphs.hotend_drawing(rows, ang),
                     max(1.0, round(330 * ui / graphs.BIG * 4) / 4), clear=True)
    r = layout.row()
    r.alignment = 'CENTER'
    r.template_icon(icon_value=ic, scale=15.0)
    box = layout.box()
    col = box.column(align=True)
    head = col.row(align=True)
    head.label(text="#")
    head.label(text="Height above Tip")
    head.label(text="Radius")
    head.label(text="", icon='BLANK1')
    for i, it in enumerate(g.hotend_rows):
        r = col.row(align=True)
        r.label(text=str(i + 1))
        r.prop(it, "height", text="")
        r.prop(it, "radius", text="")
        op = r.operator("gcg.hotend_row", text="", icon='REMOVE')
        op.action, op.index = "REMOVE", i
    r = box.row(align=True)
    op = r.operator("gcg.hotend_row", text="Add Height", icon='ADD')
    op.action, op.index = "ADD", -1
    col = layout.column(align=True)
    col.label(text=f"Strands rising up to {ang:.0f}° from the tip clear it", icon='INFO')
    col.label(text="Steeper material next to the nozzle collides.", icon='BLANK1')
    col.label(text="Measure the widest side (fan duct, 2nd nozzle):", icon='BLANK1')
    col.label(text="the check treats the hot end as round.", icon='BLANK1')
    layout.prop(g, "hotend_measured", text="Measured on My Printer")
    box = layout.box()
    box.label(text="Save as Preset", icon='FILE_TICK')
    box.prop(g, "hotend_new_name")
    box.prop(g, "hotend_for_printer")
    r = box.row(align=True)
    r.operator("gcg.hotend_save", icon='CHECKMARK')
    hid = g.get("hotend_id", "")
    if str(hid).startswith("user:"):
        r.operator("gcg.hotend_delete", icon='TRASH')


class GCG_OT_hotend_edit(bpy.types.Operator):
    """Set up the hot end's shape: pick a preset, edit the heights and radii, save your own"""
    bl_idname = "gcg.hotend_edit"
    bl_label = "Hot End"
    bl_options = {'REGISTER'}

    def invoke(self, context, event):
        ensure_hotend_rows(_g(context))
        return side.open_side(GCG_OT_hotend_edit, context, event, "l")

    def draw(self, context):
        draw_hotend_editor(self.layout, context)

    def execute(self, context):
        ensure_hotend_rows(_g(context))
        return {'FINISHED'}


class GCG_OT_hotend_row(bpy.types.Operator):
    """Add a height to the hot-end shape, or remove this one"""
    bl_idname = "gcg.hotend_row"
    bl_label = "Hot-End Row"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}
    action: EnumProperty(items=[("ADD", "Add", ""), ("REMOVE", "Remove", "")],
                         options={'SKIP_SAVE'})
    index: IntProperty(default=-1, options={'SKIP_SAVE'})

    def execute(self, context):
        from . import props
        g = _g(context)
        ensure_hotend_rows(g)
        rows = props.hotend_rows(g)
        if self.action == "ADD":
            h = max((r[0] for r in rows), default=0.0)
            r_ = rows[-1][1] if rows else 1.0
            rows.append((h + 5.0, r_))
        elif 0 <= self.index < len(rows):
            if len(rows) <= 1:
                self.report({'WARNING'}, "The shape needs at least one height")
                return {'CANCELLED'}
            rows.pop(self.index)
        g.hotend_rows.clear()
        props._HOTEND_GUARD[0] += 1
        try:
            for h, r_ in rows:
                it = g.hotend_rows.add()
                it.height, it.radius = h, r_
        finally:
            props._HOTEND_GUARD[0] -= 1
        props.write_hotend(g, rows, keep_id=True)
        return {'FINISHED'}


class GCG_OT_hotend_save(bpy.types.Operator):
    """Save the shape as your own preset (in your printers file, for every .blend). With
    Use for This Printer it is picked whenever you pick this printer"""
    bl_idname = "gcg.hotend_save"
    bl_label = "Save Preset"
    bl_options = {'REGISTER', 'INTERNAL'}

    def execute(self, context):
        from ..core import hotends
        from . import props
        g = _g(context)
        try:
            pid = hotends.save_user(g.hotend_new_name.strip() or "My hot end",
                                    props.hotend_rows(g), g.hotend_measured,
                                    g.printer_slug if g.hotend_for_printer else "")
        except Exception as e:
            self.report({'ERROR'}, f"Could not save: {e}")
            return {'CANCELLED'}
        g["hotend_id"] = pid
        self.report({'INFO'}, f"Saved hot end '{g.hotend_new_name}'")
        return {'FINISHED'}


class GCG_OT_hotend_delete(bpy.types.Operator):
    """Delete this preset of yours (the shape stays in this file as Custom)"""
    bl_idname = "gcg.hotend_delete"
    bl_label = "Delete Preset"
    bl_options = {'REGISTER', 'INTERNAL'}

    def execute(self, context):
        from ..core import hotends
        g = _g(context)
        if hotends.delete_user(g.get("hotend_id", "")):
            g["hotend_id"] = "custom"
        return {'FINISHED'}


# --------------------------------------------------------------------------
# Calibration catalogue
# --------------------------------------------------------------------------

def spec(g):
    """The catalogue's settings from the panel (core.calibration.build)."""
    params = {}
    for key, *_ in _params():
        if getattr(g, "calib_t_" + key):
            lo, hi = getattr(g, "calib_" + key)
            params[key] = (lo, hi, getattr(g, f"calib_{key}_n"))
    kinds = [k for k, on in (("BRIDGE", g.calib_bridges), ("CANT", g.calib_cants),
                             ("STRUT", g.calib_struts)) if on]
    return dict(x=g.calib_x, y=g.calib_y, z=g.calib_z, steps_=g.calib_steps,
                height=g.calib_height, kinds=kinds or ["BRIDGE"], params=params,
                combine=g.calib_combine)


# --------------------------------------------------------------------------
# 0.26: feedback per printed piece (rated in the catalogue window)
# --------------------------------------------------------------------------

def feedback_sig(g):
    """Which catalogue feedback belongs to: everything that shapes it."""
    return json.dumps(spec(g), sort_keys=True, default=str)


def feedback_list(g):
    return [{"n": f.n, "rating": f.rating, "note": f.note, "measured": round(f.measured, 2)}
            for f in g.calib_feedback]


def _has_content(items):
    return any(i["rating"] != "NONE" or i["note"].strip() or i["measured"] > 0 for i in items)


def ensure_feedback(g, cat):
    """One feedback row per piece of the catalogue as set. Another
    catalogue (settings changed): the rows given so far are kept aside (by
    catalogue) and come back when you return to it. Not from draw()."""
    sig = feedback_sig(g)
    fb = g.calib_feedback
    if g.calib_fb_sig != sig:
        try:
            stash = json.loads(g.get("calib_feedback_stash", "{}"))
        except ValueError:
            stash = {}
        cur = feedback_list(g)
        if g.calib_fb_sig and _has_content(cur):
            stash[g.calib_fb_sig] = cur
        fb.clear()
        for i in stash.pop(sig, []):
            it = fb.add()
            it.n, it.rating, it.note, it.measured = i["n"], i["rating"], i["note"], i["measured"]
        g["calib_feedback_stash"] = json.dumps(dict(list(stash.items())[-8:]))
        g.calib_fb_sig = sig
    have = {f.n for f in fb}
    for p in cat["pieces"]:
        if p["n"] not in have:
            fb.add().n = p["n"]


def feedback_item(g, n):
    if g.calib_fb_sig != feedback_sig(g):
        return None
    for f in g.calib_feedback:
        if f.n == n:
            return f
    return None


def feedback_counts(g):
    out = {"GOOD": 0, "MID": 0, "BAD": 0, "NONE": 0}
    if g.calib_fb_sig == feedback_sig(g):
        for f in g.calib_feedback:
            out[f.rating] = out.get(f.rating, 0) + 1
    return out


def _params():
    from ..core import calibration as cb
    return cb.PARAMS


def overrides(g):
    """The settings a test piece is printed with: every span prints (so you
    see where it fails), however long."""
    n = g.calib_steps
    return {"lat_unsupported": "ANYWAY", "lat_chain": max(g.lat_chain, n + 1),
            "lat_max_cant": max(g.lat_max_cant, g.calib_x * (n + 1) + 0.1),
            "lat_max_bridge": max(g.lat_max_bridge, g.calib_x * (n + 2) + 0.1),
            "tol": min(g.tol, min(g.calib_x, g.calib_y, g.calib_z) / 4)}


def summary(g):
    from ..core import calibration as cb
    cat = cb.build(**spec(g))
    return cat, cb.summary(cat, (g.bed_x, g.bed_y))


def catalogue(context, force=False):
    """The catalogue sliced with the current settings (+ overrides), cached
    by everything that shapes it: (cat, tp, classes, segs, skipped, error)."""
    from ..core import calibration as cb, lattice as lt
    g = _g(context)
    sp = spec(g)
    s = bridge.settings(context.scene)
    s.update(overrides(g))
    s["wire_mode"] = g.wire_mode
    s["check"] = False
    sig = json.dumps([sp, {k: v for k, v in s.items() if isinstance(v, (int, float, str, bool))}],
                     sort_keys=True, default=str)
    c = state.CATALOGUE
    if not force and c.get("sig") == sig:
        return c
    cat = cb.build(**sp)
    tp, err = None, None
    try:
        tp = lt.build(cat["points"], s, cat["values"])
    except Exception as e:          # shown in the window
        err = str(e)
    classes = cb.piece_classes(cat, tp) if tp is not None else None
    segs, skipped = graphs.catalogue_segments(cat, tp)
    state.CATALOGUE = {"sig": sig, "cat": cat, "tp": tp, "classes": classes, "segs": segs,
                       "skipped": skipped, "error": err, "s": s}
    return state.CATALOGUE


def sheet_header(context, c):
    from ..core import calibration as cb
    from ..core.gcode import VERSION
    g = _g(context)
    cat = c["cat"]
    s = c["s"]
    dx, dy, dz = cat["grid"]
    a = cb.rise_angles(dx, dy, dz)
    from datetime import date
    lines = [f"GCODE GEN calibration catalogue  {date.today().isoformat()}",
             f"Grid X {dx:g} Y {dy:g} Z {dz:g} mm (rise {a[0]:.0f} deg, diagonal {a[2]:.0f} deg), "
             f"towers {cat['height']} points, mode {g.wire_mode.title()}, "
             f"{len(cat['pieces'])} pieces",
             f"As set: struts {s.get('speed_strut', 0):g} mm/s, bridges {s.get('bridge_speed', 0):g} "
             f"mm/s sag {s.get('bridge_sag', 0):g} fan {100 * g.fan_bridge:.0f}%, cantilevers "
             f"{s.get('cant_speed', 0):g} mm/s sag {s.get('cant_sag', 0):g} fan "
             f"{100 * g.fan_cant:.0f}%, min strut angle {s.get('lat_min_angle', 0):g} deg",
             f"Filament {g.filament}, nozzle {g.nozzle_diameter:g} mm, strand "
             f"{s.get('strand_width', 0):g} mm, printed with Unsupported: Print Anyway.  "
             f"Span = the free points (yellow). Sag in mm at the line's end.  v{VERSION}"]
    return lines


def save_sheet(context, path):
    c = catalogue(context)
    graphs.theme()
    graphs.PX[0] = 2.0
    try:
        img = graphs.catalogue_sheet(c["cat"], c["segs"], c["skipped"], c["classes"],
                                     sheet_header(context, c))
    finally:
        graphs.PX[0] = 1.0
    h, w = img.shape[:2]
    im = bpy.data.images.new(".GCG catalogue", w, h, alpha=False)
    try:
        px = np.ascontiguousarray(img, np.float32)
        px[..., 3] = 1.0
        im.pixels.foreach_set(px.ravel())
        im.filepath_raw = path
        im.file_format = 'JPEG'
        im.save()
    finally:
        bpy.data.images.remove(im)
    return path


def draw_calibration_panel(layout, context):
    from ..core import calibration as cb
    g = _g(context)
    col = layout.column(align=True)
    col.label(text="Test pieces on your grid: bridges and cantilevers,")
    col.label(text="each length with the settings you want to test.")
    box = layout.box()
    r = box.row(align=True)
    r.label(text="Grid")
    r.prop(g, "calib_x")
    r.prop(g, "calib_y")
    r.prop(g, "calib_z")
    r.operator("gcg.calib_from_model", text="", icon='OUTLINER_DATA_POINTCLOUD')
    a = cb.rise_angles(g.calib_x, g.calib_y, g.calib_z)
    r = box.row()
    low = a[0] < g.lat_min_angle
    r.alert = low
    r.label(text=f"Rise {a[0]:.0f}° (X-Z), {a[2]:.0f}° (diagonal)" +
                 (f": under Min Strut Angle {g.lat_min_angle:.0f}°" if low else ""),
            icon='ERROR' if low else 'DRIVER_ROTATIONAL_DIFFERENCE')
    from ..core import lattice as lt, wireframe as wf
    rr, need = lt.grid_need(g.calib_z, wf.parse_profile(
        [v for v in g.nozzle_profile.replace(";", ",").split(",") if v.strip()])[0],
        g.strand_width)
    if min(g.calib_x, g.calib_y) < need:
        r = box.row()
        r.alert = True
        r.label(text=f"Tighter than the hot end: X / Y from {need:.1f} mm clear it", icon='ERROR')
    r = box.row(align=True)
    r.prop(g, "calib_height")
    r.prop(g, "calib_steps")
    r = layout.row(align=True)
    r.prop(g, "calib_bridges", toggle=True)
    r.prop(g, "calib_cants", toggle=True)
    r.prop(g, "calib_struts", toggle=True)
    box = layout.box()
    box.label(text="Test", icon='EXPERIMENTAL')
    for key, label, unit, _, _ in cb.PARAMS:
        r = box.row(align=True)
        r.prop(g, "calib_t_" + key, text=f"{label} ({unit})")
        sub = r.row(align=True)
        sub.active = getattr(g, "calib_t_" + key)
        sub.prop(g, "calib_" + key, text="")
        sub.prop(g, f"calib_{key}_n", text="")
    r = box.row()
    r.prop(g, "calib_combine", expand=True)
    try:
        _cat, sm = summary(g)
    except Exception as e:
        layout.label(text=str(e)[:60], icon='ERROR')
        return
    r = layout.row()
    r.alert = not sm["fits"]
    r.label(text=f"{sm['pieces']} pieces in {sm['rows']} rows, {sm['w']:.0f} x {sm['d']:.0f} mm"
                 + ("" if sm["fits"] else ": larger than the bed"),
            icon='CHECKMARK' if sm["fits"] else 'ERROR')
    r = layout.row(align=True)
    r.operator("gcg.calib_preview", text="Preview Test Pieces  ›", icon='IMAGE_DATA')
    r = layout.row(align=True)
    r.operator("gcg.lattice_calibration", icon='MOD_LATTICE')


def draw_catalogue(layout, context):
    g = _g(context)
    c = catalogue(context)
    cat = c["cat"]
    if c["error"]:
        layout.label(text=c["error"][:80], icon='ERROR')
    nrow = 1 + max((p["row"] for p in cat["pieces"]), default=0)
    page = min(max(g.calib_page, 0), nrow)
    r = layout.row(align=True)
    op = r.operator("gcg.calib_page", text="", icon='TRIA_LEFT')
    op.step = -1
    if page == 0:
        r.label(text=f"The plate: {len(cat['pieces'])} pieces")
    else:
        ps = [p for p in cat["pieces"] if p["row"] == page - 1]
        from ..core import calibration as cb
        p0 = ps[0] if ps else None
        same = len({json.dumps(p["variant"], sort_keys=True) for p in ps}) <= 1
        what = ((cb.KIND_NAMES[p0["kind"]] + ", " + (cb.piece_label(p0)[1] if same else
                                                     "each its own values"))
                if p0 else "")
        r.label(text=f"Row {page} of {nrow}: {what}")
    op = r.operator("gcg.calib_page", text="", icon='TRIA_RIGHT')
    op.step = 1
    ui = context.preferences.system.ui_scale or 1.0
    px = max(1.0, round(400 * ui / graphs.BIG * 4) / 4)
    key = f"cat {c['sig'].__hash__()} {page} {graphs.theme()}"
    if page == 0:
        ic = graphs.icon(key, lambda: graphs.catalogue_overview(cat), px, clear=True)
    else:
        ic = graphs.icon(key, lambda: graphs.catalogue_page(cat, page - 1, c["segs"],
                                                            c["skipped"]), px, clear=True)
    r = layout.row()
    r.alignment = 'CENTER'
    r.template_icon(icon_value=ic, scale=19.0)
    col = layout.column(align=True)
    if page:
        from ..core import calibration as cb
        for i, p in enumerate(cat["pieces"]):
            if p["row"] != page - 1:
                continue
            cl = c["classes"][i] if c["classes"] else None
            box = col.box()
            r = box.row()
            head, vals = cb.piece_label(p)
            r.label(text=f"{head}  ·  {vals}", icon='DOT')
            if cl is not None:
                sub = r.row()
                sub.alert = bool(cl.get(6) or cl.get("skipped"))
                sub.label(text=graphs.slices_as(cl))
            fb = feedback_item(g, p["n"])
            if fb is None:
                box.label(text="(open the window again to rate it)", icon='INFO')
                continue
            r = box.row(align=True)
            r.prop(fb, "rating", expand=True)
            sub = r.row(align=True)
            sub.ui_units_x = 5
            sub.prop(fb, "measured", text="")
            r.label(text="mm")
            box.prop(fb, "note", text="", icon='GREASEPENCIL')
    else:
        n = feedback_counts(g)
        col.label(text="Blue: bridge, orange: cantilever, green: strut pieces.",
                  icon='INFO')
        col.label(text=f"Rated: {n['GOOD']} good, {n['MID']} in between, {n['BAD']} failed, "
                       f"{n['NONE']} not yet (rate them row by row: arrows above)",
                  icon='CHECKMARK' if not n['NONE'] else 'BLANK1')
    col = layout.column(align=True)
    col.label(text="Side view above, top view below. Yellow dots: the span (tested).",
              icon='BLANK1')
    col.label(text="Green: strut, blue: bridge, orange: cantilever / unsupported,",
              icon='BLANK1')
    col.label(text="red dashed: left out.", icon='BLANK1')
    r = layout.row(align=True)
    r.operator("gcg.calib_save_jpg", icon='IMAGE_DATA')
    r.operator("gcg.lattice_calibration", icon='MOD_LATTICE')
    r = layout.row(align=True)
    r.scale_y = 1.2
    r.operator("gcg.calib_update_report", icon='TEXT')


class GCG_OT_calib_update_report(bpy.types.Operator):
    """Write the print report again with your ratings and notes per piece (a card per piece:
    its picture, what it tested, what it printed with, how it came out) and the feedback
    file next to it (<name>_feedback.json)"""
    bl_idname = "gcg.calib_update_report"
    bl_label = "Update Report with Feedback"
    bl_options = {'REGISTER'}

    def execute(self, context):
        from . import reporting
        g = _g(context)
        ensure_feedback(g, catalogue(context)["cat"])
        exp = g.last_export if g.last_export and os.path.exists(g.last_export) else None
        try:
            path = reporting.write(context, exp)
        except Exception as e:
            self.report({'ERROR'}, f"Could not write the report: {e}")
            return {'CANCELLED'}
        state.LAST_EXPORT["report"] = path
        n = feedback_counts(g)
        self.report({'INFO'}, f"Report with {n['GOOD'] + n['MID'] + n['BAD']} rated pieces: {path}")
        return {'FINISHED'}


class GCG_OT_calib_preview(bpy.types.Operator):
    """The test pieces as they will slice, with what each one tests: a drawing per row, the
    plate from above, and Save as JPG for a printed reference"""
    bl_idname = "gcg.calib_preview"
    bl_label = "Preview Test Pieces"
    bl_options = {'REGISTER'}

    def invoke(self, context, event):
        context.window.cursor_set('WAIT')
        try:
            ensure_feedback(_g(context), catalogue(context)["cat"])
        finally:
            context.window.cursor_set('DEFAULT')
        return side.open_side(GCG_OT_calib_preview, context, event, "l")

    def draw(self, context):
        draw_catalogue(self.layout, context)

    def execute(self, context):
        ensure_feedback(_g(context), catalogue(context)["cat"])
        return {'FINISHED'}


class GCG_OT_calib_page(bpy.types.Operator):
    """The next / previous row of the catalogue (the first page is the plate)"""
    bl_idname = "gcg.calib_page"
    bl_label = "Page"
    bl_options = {'INTERNAL'}
    step: IntProperty(default=1, options={'SKIP_SAVE'})

    def execute(self, context):
        g = _g(context)
        c = catalogue(context)
        ensure_feedback(g, c["cat"])
        nrow = 1 + max((p["row"] for p in c["cat"]["pieces"]), default=0)
        g.calib_page = (g.calib_page + self.step) % (nrow + 1)
        return {'FINISHED'}


class GCG_OT_calib_save_jpg(bpy.types.Operator):
    """Save the whole catalogue as a JPG (every piece with its settings below it) in the
    export folder"""
    bl_idname = "gcg.calib_save_jpg"
    bl_label = "Save as JPG"
    bl_options = {'REGISTER'}

    def execute(self, context):
        from .operators import output_path
        try:
            path = output_path(context, "_catalogue.jpg")
        except RuntimeError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        g = _g(context)
        if g.source is None or not g.source.name.startswith("GCG Calibration"):
            path = os.path.join(os.path.dirname(path), "GCG_Calibration_catalogue.jpg")
        try:
            save_sheet(context, path)
        except Exception as e:
            self.report({'ERROR'}, f"Could not save the JPG: {e}")
            return {'CANCELLED'}
        state.CATALOGUE["jpg"] = path
        self.report({'INFO'}, f"Saved {path}")
        return {'FINISHED'}


class GCG_OT_calib_from_model(bpy.types.Operator):
    """Take the grid from your model: the spacing of its points along X, Y and Z (so the test
    pieces rise at the angles your lattice has)"""
    bl_idname = "gcg.calib_from_model"
    bl_label = "Grid from Model"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from ..core import wireframe as wf
        g = _g(context)
        ap = state.ANALYSIS_POINTS
        P = None if not ap else ap.get("mm")
        if P is None or len(P) < 4 or (g.source is not None and g.source.name.startswith(
                "GCG Calibration")):
            self.report({'WARNING'}, "Pick your lattice model first (not the test piece)")
            return {'CANCELLED'}
        P = np.asarray(P, float)
        if len(P) > 6000:
            P = P[np.random.default_rng(0).choice(len(P), 6000, replace=False)]
        ax = wf._axis_spacing([tuple(p) for p in P], max(g.tol, 0.05))
        got = [a for a in ax if a > 0]
        if not got:
            self.report({'WARNING'}, "No regular spacing found in the model")
            return {'CANCELLED'}
        fb = float(np.median(got))
        g.calib_x, g.calib_y, g.calib_z = [round(a if a > 0 else fb, 2) for a in ax]
        self.report({'INFO'}, f"Grid X {g.calib_x:g}  Y {g.calib_y:g}  Z {g.calib_z:g} mm")
        return {'FINISHED'}


def create_pieces(context):
    """The catalogue as the point cloud 'GCG Calibration' with its values as
    point attributes (NaN on the towers), the model to slice."""
    from ..core import calibration as cb
    g = _g(context)
    k = bridge.mm_per_unit(context.scene)
    cat = cb.build(**spec(g))
    P = cat["points"].copy()
    lo, hi = P.min(axis=0), P.max(axis=0)
    P = P - [(lo[0] + hi[0]) / 2 - g.bed_x / 2, (lo[1] + hi[1]) / 2 - g.bed_y / 2, lo[2]]
    name = "GCG Calibration"
    old = bpy.data.objects.get(name)
    if old is not None and old.type == 'POINTCLOUD':
        if g.source == old:
            g.source = None
        bpy.data.objects.remove(old)
    pc = bpy.data.pointclouds.new(name)
    pc.resize(len(P))
    pc.points.foreach_set("co", (P / k).astype(np.float32).ravel())
    names = {vk: getattr(g, prop) or prop.replace("lat_attr_", "lat_")
             for vk, prop in bridge.LATTICE_VALUE_ATTRS}
    for vk, arr in cat["values"].items():
        a = pc.attributes.new(names[vk], 'FLOAT', 'POINT')
        a.data.foreach_set("value", np.asarray(arr, np.float32))
    ob = bpy.data.objects.new(name, pc)
    context.scene.collection.objects.link(ob)
    ob["gcg_catalogue"] = json.dumps({
        "sig": feedback_sig(g),
        "grid": list(cat["grid"]), "height": cat["height"],
        "pieces": [{"n": p["n"], "kind": p["kind"], "k": p["k"], "length": p["length"],
                    "variant": p["variant"], "label": cb.piece_label(p)[0],
                    "values": cb.piece_label(p)[1]} for p in cat["pieces"]]})
    live.SUSPEND += 1
    try:
        g.mode = "WIRE_LATTICE"
        g.lat_classic = False
        for vk, prop in bridge.LATTICE_VALUE_ATTRS:
            if not getattr(g, prop):
                setattr(g, prop, names[vk])
        g.lat_use_attrs = True          # the pieces' values are point attributes
        for key, v in overrides(g).items():
            setattr(g, key, v)
        ensure_feedback(g, cat)
    finally:
        live.SUSPEND -= 1
    g.source = ob
    return cat


CLASSES = (GCG_OT_hotend_edit, GCG_OT_hotend_row, GCG_OT_hotend_save, GCG_OT_hotend_delete,
           GCG_OT_calib_preview, GCG_OT_calib_page, GCG_OT_calib_save_jpg,
           GCG_OT_calib_update_report,
           GCG_OT_calib_from_model)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
