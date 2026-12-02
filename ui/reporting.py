"""0.22: the print report (core/report.py) from the scene: written by the
Print Report button and, with Print Report with Every Export, next to every
export. Load Settings from Report puts a report's settings back.
"""

import json
import os

import bpy
import numpy as np
from bpy.props import StringProperty

from . import bridge, state


def _g(context):
    return context.scene.gcg


# settings that are bookkeeping, not print settings
# the printer's own values (shown under Machine) and the output's
_DERIVED = {"printer_slug", "quality_id", "quality_ref", "profile_id", "bed_x", "bed_y", "bed_z",
            "output_dir", "file_name", "nozzle_profile"}
_SKIP = {"last_export", "hotend_id", "hotend_new_name", "hotend_for_printer", "calib_page",
         "lat_preview_seed", "reference_info", "start_source", "temp_nozzle", "temp_bed",
         "layer_hi", "layer_lo", "layer_progress", "scrub", "play_speed", "tool_on",
         "calib_fb_sig"}
_SIMPLE = {"BOOLEAN", "INT", "FLOAT", "STRING", "ENUM"}


def _value(g, p):
    v = getattr(g, p.identifier)
    if getattr(p, "is_array", False) or (p.type in ("INT", "FLOAT", "BOOLEAN")
                                         and getattr(p, "array_length", 0) > 0):
        return [round(x, 6) if isinstance(x, float) else x for x in v]
    if isinstance(v, float):
        return round(v, 6)
    if p.type == "ENUM" and getattr(p, "is_enum_flag", False):
        return sorted(v)
    return v


def _default(p):
    if p.type == "ENUM":
        return p.default_flag if getattr(p, "is_enum_flag", False) else p.default
    if getattr(p, "array_length", 0) > 0:
        return [round(x, 6) if isinstance(x, float) else x for x in p.default_array]
    d = p.default
    return round(d, 6) if isinstance(d, float) else d


def scene_props(g):
    """{identifier: value} of every simple setting, and the changed ones
    [(label, value, default)]."""
    out, changed = {}, []
    for p in g.bl_rna.properties:
        ident = p.identifier
        if ident in ("rna_type", "name") or ident in _SKIP or p.type not in _SIMPLE:
            continue
        if ident.startswith("ex_") or ident.startswith("ui_"):
            continue
        try:
            v = _value(g, p)
        except Exception:
            continue
        out[ident] = v
        try:
            d = _default(p)
        except Exception:
            d = None
        if p.type == "ENUM" and ident in ("printer", "hotend", "quality", "nozzle_choice",
                                          "profile"):
            continue            # dynamic lists: no meaningful default
        if ident in _DERIVED or ident.startswith("calib_"):
            continue
        if d is not None and v != d and not (isinstance(v, float) and isinstance(d, float)
                                             and abs(v - d) < 1e-6):
            changed.append((f"{p.name or ident}  [{ident}]", v, d))
    return out, changed


def collect(context, export_path=None):
    """Everything the report holds (core.report.build)."""
    from ..core import gcode, lattice as lt, printers, report
    from . import props
    sc = context.scene
    g = _g(context)
    s = bridge.settings(sc)
    fin = state.FINAL if state.FINAL is not None else state.RESULT
    est = state.EST or {}
    nl = int(fin.layer.max()) + 1 if fin is not None and len(fin.pos) else None
    p = printers.get(g.printer_slug)
    mats = []
    ms = state.MATERIAL_STATS or {}
    used = ms.get("used") or {}
    for i, m in enumerate(s.get("materials") or []):
        mats.append({"slot": m.get("slot", ""), "name": m.get("name", ""),
                     "type": m.get("type", ""), "colour": m.get("colour", ""),
                     "nozzle_temp": m.get("nozzle_temp", ""),
                     "used_g": (used.get(i) or {}).get("g")})
    if not mats:
        mats.append({"slot": g.main_slot,
                     "name": s.get("filament_type", g.filament), "type": s.get("filament_type"),
                     "colour": s.get("filament_colour"), "nozzle_temp": s.get("nozzle_temp"),
                     "used_g": est.get("filament_g")})
    sizes = sorted({round(n.diameter, 2) for n in g.nozzles} or {round(g.nozzle_diameter, 2)})
    lat = None
    if fin is not None and g.mode == "WIRE_LATTICE":
        base = state.BASE if state.BASE is not None else fin
        m = base.meta
        lat = {"mode": g.wire_mode.title()}
        for k, v in (m.get("lattice_counts") or {}).items():
            lat[k] = v
        lat["Lines left out"] = int(len(m.get("lattice_skipped", [])))
        lat["Support struts added"] = int(len(m.get("lattice_braces", [])))
        lat["Collision samples"] = int(len(m.get("collisions") or []))
        lat["Point values"] = ", ".join(m.get("point_attributes") or []) or "none"
    warnings = list(state.PROBLEMS or [])
    if fin is not None:
        warnings += list(fin.meta.get("warnings") or [])
    cat = None
    if g.source is not None and g.source.get("gcg_catalogue"):
        try:
            cat = json.loads(g.source["gcg_catalogue"])
            _catalogue_details(context, g, s, cat)
        except Exception as e:
            print("GCODE_GEN: report catalogue", e)
            cat = None
    vals, changed = scene_props(g)
    flat = {k: v for k, v in s.items()
            if isinstance(v, (int, float, str, bool)) or
            (isinstance(v, (list, tuple)) and len(v) <= 12 and
             all(isinstance(x, (int, float, str, bool)) for x in v))}
    hid = g.get("hotend_id", "") or "generic"
    info = {
        "model": g.source.name if g.source else "toolpath",
        "blend": bpy.data.filepath or "(unsaved)",
        "export": export_path,
        "printer": p.get("label", g.printer_slug), "printer_slug": g.printer_slug,
        "nozzles": " / ".join(f"{x:g} mm" for x in sizes),
        "hotend": {"id": hid, "label": s.get("hotend_label"),
                   "measured": bool(g.hotend_measured), "rows": props.hotend_rows(g)},
        "materials": mats,
        "mode": (g.bl_rna.properties["mode"].enum_items[g.mode].name
                 + (f" ({g.wire_mode.title()})" if g.mode == "WIRE_LATTICE" else "")),
        "estimate": report.estimate_block(est, nl),
        "lattice": lat,
        "warnings": warnings,
        "changed": changed,
        "settings": flat,
        "props": vals,
        "catalogue": cat,
    }
    return report.build(info), fin


def _same_catalogue(context, g, cat):
    """The catalogue window's (sliced) catalogue when it is the printed
    one (same settings), else None."""
    from . import calib
    if cat.get("sig") and cat["sig"] != calib.feedback_sig(g):
        return None
    c = calib.catalogue(context)
    if len(c["cat"]["pieces"]) != len(cat.get("pieces", [])):
        return None
    return c


def _catalogue_details(context, g, s, cat):
    """0.26: per piece what it printed with, what it sliced as and your
    feedback (rating, note, measured)."""
    from ..core import calibration as cb
    from . import calib, graphs
    c = _same_catalogue(context, g, cat)
    fb = {}
    if c is not None:
        calib.ensure_feedback(g, c["cat"])
        fb = {f["n"]: f for f in calib.feedback_list(g)}
    sc = dict(c["s"] if c is not None else s)
    sc["fans"] = {"BRIDGE": g.fan_bridge, "CANT": g.fan_cant}
    full = {p["n"]: p for p in (c["cat"]["pieces"] if c is not None else [])}
    for i, piece in enumerate(cat.get("pieces", [])):
        p = full.get(piece["n"], piece)
        piece["printed_with"] = cb.printed_with(p, sc, s.get("fan_speed", 1.0))
        if c is not None and c["classes"]:
            piece["slices_as"] = graphs.slices_as(c["classes"][i])
        f = fb.get(piece["n"])
        if f:
            piece["rating"] = f["rating"]
            piece["rating_text"] = cb.RATING_NAMES.get(f["rating"], "")
            piece["note"] = f["note"]
            piece["measured_mm"] = f["measured"] if f["measured"] > 0 else None
    cat["rated"] = {k: sum(1 for p in cat.get("pieces", []) if p.get("rating") == k)
                    for k in cb.RATINGS}
    if cat.get("setup"):
        cat["setup_rows"] = cb.setup_text(cat["setup"])


def catalogue_pictures(context, cat):
    """{n: PNG bytes} per piece and the plate ('plate'), drawn as in the
    catalogue window. Empty when the printed catalogue is not the one set."""
    from ..core import threemf
    from . import graphs
    g = _g(context)
    c = _same_catalogue(context, g, cat)
    if c is None:
        return {}
    out = {}
    graphs.theme()
    graphs.PX[0] = 2.0
    try:
        for i, p in enumerate(c["cat"]["pieces"]):
            img = graphs.catalogue_piece(c["cat"], i, c["segs"], c["skipped"])
            out[p["n"]] = threemf.png_bytes(np.ascontiguousarray(img[::-1]))
        out["plate"] = threemf.png_bytes(np.ascontiguousarray(
            graphs.catalogue_plate(c["cat"], bed=(g.bed_x, g.bed_y))[::-1]))
        for bi in range(len(c["cat"].get("blocks", ()))):
            out[f"table{bi}"] = threemf.png_bytes(np.ascontiguousarray(
                graphs.catalogue_report_block(c["cat"], bi, c["segs"], c["skipped"],
                                              c["classes"])[::-1]))
    finally:
        graphs.PX[0] = 1.0
    return out


def feedback_json(r):
    """The feedback file: per piece what it tested, printed with, sliced as
    and how it came out, with the settings that matter for it."""
    cat = r.get("catalogue") or {}
    st = r.get("settings") or {}
    keys = ("wire_mode", "speed_strut", "speed_down", "bridge_speed", "cant_speed", "dwell_ms",
            "foot_dwell_ms", "cant_dwell", "apex_sag", "bridge_sag", "cant_sag", "strut_flow",
            "bridge_flow", "cant_flow", "fan_speed", "strand_width", "nozzle_diameter",
            "nozzle_temp", "filament_type", "lat_min_angle", "lat_down_angle", "lat_contact",
            "lat_coast", "lat_ooze", "neighbors", "hotend_label")
    return {"format": "gcode_gen_calibration_feedback", "format_version": 1,
            "plugin_version": r.get("plugin_version"), "date": r.get("date"),
            "model": r.get("model"), "export": r.get("export"), "printer": r.get("printer"),
            "hotend": r.get("hotend"), "grid": cat.get("grid"), "tower_points": cat.get("height"),
            "rated": cat.get("rated"),
            "setup": cat.get("setup"), "setup_rows": cat.get("setup_rows"),
            "tables": [{k: tb.get(k) for k in ("letter", "title", "x_title", "y_title",
                                               "col_labels", "row_labels")}
                       for tb in cat.get("tables") or []],
            "settings": {k: st[k] for k in keys if k in st},
            "pieces": [{k: p.get(k) for k in ("n", "kind", "k", "length", "variant", "table",
                                              "row", "col", "short", "label",
                                              "printed_with", "slices_as", "rating", "note",
                                              "measured_mm")}
                       for p in cat.get("pieces", [])]}


def write(context, export_path=None):
    """Write <name>_report.html + .json (next to the export, else in the
    export folder). Returns the HTML path."""
    from ..core import report, threemf
    from .operators import output_path
    r, fin = collect(context, export_path)
    if export_path:
        stem = export_path
        for ext in (".gcode.3mf", "_merged.gcode", ".gcode", ".3mf"):
            if stem.lower().endswith(ext):
                stem = stem[:-len(ext)]
                break
        base = stem + "_report"
    else:
        base = output_path(context, "_report")
    png = None
    if fin is not None and len(fin.pos) > 1:
        try:
            img = threemf.render_thumbnail(fin.pos, fin.printing(), 720, "ISO",
                                           bg=(0.11, 0.11, 0.12, 1.0))
            png = threemf.png_bytes(img)
        except Exception:
            png = None
    jpg = (state.CATALOGUE or {}).get("jpg")
    jpg_name = None
    if jpg and r.get("catalogue") and os.path.exists(jpg):
        jpg_name = os.path.relpath(jpg, os.path.dirname(base)).replace("\\", "/")
    pics = {}
    if r.get("catalogue"):
        try:
            pics = catalogue_pictures(context, r["catalogue"])
        except Exception as e:
            print("GCODE_GEN: catalogue pictures", e)
        stem = base[:-len("_report")] if base.endswith("_report") else base
        with open(stem + "_feedback.json", "w", encoding="utf-8") as f:
            f.write(report.to_json(feedback_json(r)))
    with open(base + ".json", "w", encoding="utf-8") as f:
        f.write(report.to_json(r))
    with open(base + ".html", "w", encoding="utf-8") as f:
        f.write(report.html(r, png, jpg_name, pics))
    return base + ".html"


class GCG_OT_print_report(bpy.types.Operator):
    """Write a print report next to the export: printer, hot end, filaments, every setting
    (the ones you changed first), time and filament, the lattice's lines and warnings, a
    picture and room for notes (.html, and .json to load the settings back)"""
    bl_idname = "gcg.print_report"
    bl_label = "Print Report"

    @classmethod
    def poll(cls, context):
        return state.RESULT is not None or state.FINAL is not None

    def execute(self, context):
        g = _g(context)
        exp = g.last_export if g.last_export and os.path.exists(g.last_export) else None
        try:
            path = write(context, exp)
        except Exception as e:
            self.report({'ERROR'}, f"Could not write the report: {e}")
            return {'CANCELLED'}
        state.LAST_EXPORT["report"] = path
        self.report({'INFO'}, f"Report: {path}")
        return {'FINISHED'}


class GCG_OT_open_report(bpy.types.Operator):
    """Open the last print report in your browser"""
    bl_idname = "gcg.open_report"
    bl_label = "Open Report"

    @classmethod
    def poll(cls, context):
        p = state.LAST_EXPORT.get("report")
        return bool(p) and os.path.exists(p)

    def execute(self, context):
        bpy.ops.wm.url_open(url="file:///" + state.LAST_EXPORT["report"].replace("\\", "/"))
        return {'FINISHED'}


_LOAD_FIRST = ("printer", "mode")


def apply_props(g, vals, hotend=None):
    """Settings from a report back onto the scene: the printer first (it
    applies its presets), then everything else over it. Returns (set,
    skipped) counts."""
    from . import live, props
    done, skipped = 0, 0
    live.SUSPEND += 1
    try:
        for k in _LOAD_FIRST:
            if k in vals:
                try:
                    setattr(g, k, vals[k])
                    done += 1
                except Exception:
                    skipped += 1
        for k, v in vals.items():
            if k in _LOAD_FIRST or k in ("hotend",):
                continue
            if not hasattr(g, k):
                skipped += 1
                continue
            try:
                if getattr(g, k) != v:
                    setattr(g, k, v)
                done += 1
            except Exception:
                skipped += 1
        if hotend and hotend.get("rows"):
            props.write_hotend(g, hotend["rows"])
            g["hotend_id"] = hotend.get("id") or "custom"
            g.hotend_measured = bool(hotend.get("measured"))
    finally:
        live.SUSPEND -= 1
    live.request("slice")
    return done, skipped


class GCG_OT_load_report(bpy.types.Operator):
    """Load the settings of a print report (.json) back: printer, mode, every setting and the
    hot end. Filament slots and the Modify Path effects stay as they are"""
    bl_idname = "gcg.load_report"
    bl_label = "Load Settings from Report"
    bl_options = {'REGISTER', 'UNDO'}
    filepath: StringProperty(subtype='FILE_PATH')
    filter_glob: StringProperty(default="*_report.json;*.json", options={'HIDDEN'})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        try:
            with open(self.filepath, "r", encoding="utf-8") as f:
                r = json.load(f)
        except Exception as e:
            self.report({'ERROR'}, f"Could not read {self.filepath}: {e}")
            return {'CANCELLED'}
        if r.get("format") != "gcode_gen_print_report" or not r.get("props"):
            self.report({'ERROR'}, "Not a GCODE GEN print report")
            return {'CANCELLED'}
        done, skipped = apply_props(_g(context), r["props"], r.get("hotend"))
        msg = f"{done} settings loaded from the report ({r.get('date', '')})"
        if skipped:
            msg += f", {skipped} not (renamed or unknown)"
        self.report({'INFO'}, msg)
        return {'FINISHED'}


CLASSES = (GCG_OT_print_report, GCG_OT_open_report, GCG_OT_load_report)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
