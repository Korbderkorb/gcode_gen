"""Registration and app handlers of the add-on (kept out of the package
__init__ so the core can be imported without Blender)."""

import bpy
from bpy.app.handlers import persistent

from . import bridge, calib, draw, graphs, hud, live, operators, panels, props, reporting, side, state


def _is(idb, obj):
    try:
        return obj is not None and idb.original == obj
    except ReferenceError:
        return False


@persistent
def _on_depsgraph(scene, depsgraph):
    if state.WRITING or live.SUSPEND:
        return
    g = getattr(scene, "gcg", None)
    if g is None:
        return
    src = g.source
    tp = g.toolpath
    src_data = src.data if src is not None else None
    for u in depsgraph.updates:
        idb = u.id
        if isinstance(idb, bpy.types.Object):
            if _is(idb, src):
                if bpy.context.mode == 'PAINT_WEIGHT':
                    # painting: the path stays, only the weights change
                    bridge.drop_channels("vg:")
                    live.request("effects")
                elif u.is_updated_geometry or u.is_updated_transform:
                    # 0.21: the model check follows the model (moved, scaled, edited)
                    live.request("analyze")
                    if state.BASE is not None or g.auto_slice:
                        live.request("slice")
            elif _is(idb, tp) and (u.is_updated_geometry or u.is_updated_transform):
                if bridge.has_modifiers(tp) or u.is_updated_transform:
                    live.request("final")
            elif state.BASE is not None and any(
                    e.attractor is not None and _is(idb, e.attractor) for e in g.effects):
                live.request("effects")
            elif g.seam == "OBJECT" and _is(idb, g.seam_object):
                live.request("slice")
        elif isinstance(idb, bpy.types.Image) and state.BASE is not None:
            bridge.drop_channels("image:")
            live.request("effects")
        elif isinstance(idb, bpy.types.Texture) and state.BASE is not None:
            bridge.drop_channels("texture:")
            live.request("effects")
        elif isinstance(idb, bpy.types.Mesh) and src_data is not None and _is(idb, src_data):
            if bpy.context.mode == 'PAINT_WEIGHT':
                bridge.drop_channels("vg:")
                live.request("effects")


SETTINGS_VERSION = 9      # bumped when saved settings change meaning


@persistent
def _on_save(_dummy):
    for sc in bpy.data.scenes:
        g = getattr(sc, "gcg", None)
        if g is not None:
            g["gcg_settings"] = SETTINGS_VERSION


def _migrate(scene):
    """Settings saved by older versions under another name (0.1: infill as a
    0..1 factor, now a percentage). 0.8: tool_on defaults to off; a file
    that already uses GCODE GEN (a model picked, never switched off) keeps
    it on."""
    g = scene.gcg
    # 0.9: Mesh Edges moved from Point Lattice into Wireframe; the twist's
    # Alternate became the Diamonds pattern. Files saved by 0.9+ carry
    # gcg_settings (stamped at save): only older ones are migrated.
    if int(g.get("gcg_settings", 0)) < SETTINGS_VERSION:
        live.SUSPEND += 1
        try:
            if g.get("mode") == 4 and int(g.get("lattice_source", 0)) == 0:
                g.mode = "WIRE_RINGS"           # Point Lattice from mesh edges (old default)
                g.wire_structure = "EDGES"
            tw = g.get("strut_twist")
            if g.get("twist_alternate"):
                g.wire_pattern = "DIAMOND"
            elif tw is not None and abs(float(tw)) > 1e-6:
                g.wire_pattern = "TWISTED"
            for k in ("lattice_source", "twist_alternate"):
                if k in g:
                    del g[k]
            g["gcg_settings"] = SETTINGS_VERSION
        finally:
            live.SUSPEND -= 1
    if g.get("tool_on") is None and (g.source is not None or g.toolpath is not None):
        live.SUSPEND += 1
        try:
            g.tool_on = True
        finally:
            live.SUSPEND -= 1
    # 0.22: the hot end as a table + preset (core/hotends.py): a file from
    # before keeps its shape (the old default = the Generic preset)
    if not len(g.hotend_rows):
        from ..core import hotends
        from . import props
        live.SUSPEND += 1
        try:
            rows = hotends.from_text(g.nozzle_profile) or hotends.BUILTIN["generic"][1]
            if not g.get("hotend_id"):
                g["hotend_id"] = "generic" if rows == hotends.clean(
                    hotends.BUILTIN["generic"][1]) else "custom"
            props.write_hotend(g, rows)
        finally:
            live.SUSPEND -= 1
    # 0.26: Values per Point is a switch (off by default): a file whose model
    # carries one of the named attributes keeps using them (once)
    if not g.get("gcg_attrs_026"):
        try:
            src = g.source
            names = {getattr(g, p) for p in ("lat_attr_speed", "lat_attr_flow", "lat_attr_sag",
                                              "lat_attr_fan")}
            have = set()
            if src is not None and getattr(src, "data", None) is not None and \
                    hasattr(src.data, "attributes"):
                have = {a.name for a in src.data.attributes}
            if names & have:
                live.SUSPEND += 1
                try:
                    g["lat_use_attrs"] = True
                finally:
                    live.SUSPEND -= 1
        except Exception:
            pass
        g["gcg_attrs_026"] = 1
    # 0.27: Lengths became free points per kind (from .. to)
    if not g.get("gcg_calib_027"):
        try:
            st = g.get("calib_steps")
            if st is not None:
                live.SUSPEND += 1
                try:
                    g["calib_bridge_len"] = [1, int(st)]
                    g["calib_cant_len"] = [1, int(st)]
                finally:
                    live.SUSPEND -= 1
        except Exception:
            pass
        g["gcg_calib_027"] = 1
    # 0.25: the old Strand Width default (0.6) on a smaller nozzle extruded
    # far too much; such a file gets the nozzle's diameter (once)
    if not g.get("gcg_strand_025"):
        sw = g.get("strand_width")
        if sw is not None and abs(float(sw) - 0.6) < 1e-6 and g.nozzle_diameter < 0.55:
            live.SUSPEND += 1
            try:
                g["strand_width"] = round(float(g.nozzle_diameter), 3)
            finally:
                live.SUSPEND -= 1
        g["gcg_strand_025"] = 1
    # 0.23: the 0-Point is optional (Print onto an Object): a file that had
    # one picked keeps printing onto it
    if g.get("use_origin") is None and g.origin_object is not None:
        g["use_origin"] = True
    # 0.21: Zigzag / Spike / Spike Retrace were removed: Truss instead
    if g.get("wire_mode") in (1, 2, 3):
        live.SUSPEND += 1
        try:
            g["wire_mode"] = 0
        finally:
            live.SUSPEND -= 1
    old = g.get("infill_density")
    if old is not None:
        live.SUSPEND += 1
        try:
            g.infill_percent = float(old) * 100.0
            del g["infill_density"]
        finally:
            live.SUSPEND -= 1


def _restore():
    try:
        # 0.17's hidden point-map curves are no longer used (0.18: effects)
        for t in [t for t in bpy.data.textures if t.name.startswith(".GCG ")
                  and t.name.endswith(" Curve") and t.use_fake_user and t.users <= 1]:
            bpy.data.textures.remove(t)
        for sc in bpy.data.scenes:
            if getattr(sc, "gcg", None) is not None:
                _migrate(sc)
                from . import ams
                from ..core import printers as _pr
                # the slots belong to the printer: its stored AMS wins
                if not len(sc.gcg.ams_slots) or _pr.get(sc.gcg.printer_slug).get("ams"):
                    ams.load(sc.gcg)
                ams.migrate(sc.gcg)
                ams.sync(sc.gcg)
    except Exception:
        import traceback
        traceback.print_exc()
    try:
        scene = bpy.context.scene
        if scene is not None and state.BASE is None:
            bridge.restore_from_object(scene)
            draw.invalidate()
            bridge.redraw()
    except Exception:
        import traceback
        traceback.print_exc()
    return None


@persistent
def _on_load(_dummy):
    live.cancel()
    state.clear()
    state.ANALYSIS = None
    state.ANALYSIS_POINTS = None
    state.MESSAGES = []
    draw.invalidate()
    bpy.app.timers.register(_restore, first_interval=0.2)


@persistent
def _on_undo(scene, _dummy=None):
    """Undo/redo swaps the toolpath mesh under us: rebuild memory from it."""
    live.cancel()
    try:
        sc = bpy.context.scene
        if bridge.restore_from_object(sc):
            draw.invalidate()
        else:
            state.clear()
    except Exception:
        state.clear()


HANDLERS = (("depsgraph_update_post", "_on_depsgraph"), ("load_post", "_on_load"),
            ("undo_post", "_on_undo"), ("redo_post", "_on_undo"),
            ("save_pre", "_on_save"))


def _user_printer_file():
    """printers.json in the extension's user folder (kept across updates);
    a legacy add-on install falls back to Blender's config folder."""
    import os
    pkg = __package__.rsplit(".", 1)[0]
    try:
        d = bpy.utils.extension_path_user(pkg, path="", create=True)
    except Exception:
        d = bpy.utils.user_resource('CONFIG', path="gcode_gen", create=True)
    return os.path.join(d, "printers.json")


def register():
    from ..core import printers
    try:
        printers.set_user_file(_user_printer_file())
    except Exception:
        import traceback
        traceback.print_exc()
    props.refresh_printer_items()
    props.register()
    operators.register()
    calib.register()
    reporting.register()
    panels.register()
    graphs.register()
    draw.register()
    hud.register()
    side.register()
    for lst, fn in HANDLERS:
        getattr(bpy.app.handlers, lst).append(globals()[fn])
    bpy.app.timers.register(_restore, first_interval=0.5)


def unregister():
    live.cancel()
    for lst, fn in ((bpy.app.handlers.depsgraph_update_post, _on_depsgraph),
                    (bpy.app.handlers.load_post, _on_load),
                    (bpy.app.handlers.undo_post, _on_undo),
                    (bpy.app.handlers.redo_post, _on_undo),
                    (bpy.app.handlers.save_pre, _on_save)):
        if fn in lst:
            lst.remove(fn)
    if bpy.app.timers.is_registered(_restore):
        bpy.app.timers.unregister(_restore)
    side.unregister()
    hud.unregister()
    draw.unregister()
    graphs.unregister()
    panels.unregister()
    reporting.unregister()
    calib.unregister()
    operators.unregister()
    props.unregister()
    state.clear()
