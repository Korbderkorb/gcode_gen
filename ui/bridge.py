"""Between Blender and the core.

* settings(scene)       -> the plain dict the core functions take
* source_mesh(...)      -> the model as millimetre triangles (evaluated: its
                           modifiers count)
* slice_scene(scene)    -> BASE, then effects, then the toolpath object
* apply_effects(scene)  -> RESULT from BASE (fast, numpy) and write it
* final(scene)          -> what the printer gets: RESULT, or the toolpath
                           object as its own Blender modifiers leave it

The toolpath object is a mesh of points joined by edges in print order. Its
point attributes hold every channel (gcg_flow, gcg_speed, ...) so Geometry
Nodes can read and change them, and so a saved file keeps the path.
"""

import math
import time

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

from ..core import effects as fx
from ..core import gcode, printers, slicer, wireframe
from ..core.toolpath import F, Toolpath, from_points
from . import state

TOOLPATH_NAME = "GCG Toolpath"
COLLECTION = "GCODE_GEN"


# --------------------------------------------------------------------------
# Units and settings
# --------------------------------------------------------------------------

def mm_per_unit(scene):
    u = scene.gcg.units
    if u == "MM":
        return 1.0
    if u == "CM":
        return 10.0
    if u == "M":
        return 1000.0
    us = scene.unit_settings
    if us.system == 'NONE':
        return 1.0
    return us.scale_length * 1000.0


def source_points(obj, dg=None, mode=None):
    """World positions (Blender units) of a point-cloud source, or None for
    a model with faces: a POINTCLOUD object, the points Geometry Nodes make
    on a mesh object (when it has no faces, or in Point Lattice mode), or
    the vertices of a mesh without faces (0.20.2)."""
    if obj is None:
        return None
    dg = dg or depsgraph()
    ev = obj.evaluated_get(dg)
    M = np.array(ev.matrix_world)
    co = None
    if obj.type == 'POINTCLOUD':
        pc = ev.data
        co = np.empty(len(pc.points) * 3, np.float32)
        pc.points.foreach_get("co", co)
    elif obj.type == 'MESH':
        me = ev.data
        faces = len(me.polygons) > 0
        holder, pc = _evaluated_points(obj, dg)
        if pc is not None and (not faces or mode == "WIRE_LATTICE"):
            co = np.empty(len(pc.points) * 3, np.float32)
            pc.points.foreach_get("co", co)
        elif not faces and len(me.vertices):
            co = np.empty(len(me.vertices) * 3, np.float32)
            me.vertices.foreach_get("co", co)
        del holder
    if co is None:
        return None
    co = co.reshape(-1, 3).astype(np.float64)
    return co @ M[:3, :3].T + M[:3, 3]


def analyze(scene):
    """Measure the source mesh (size, health, overhangs, sections) into
    state.ANALYSIS (0.20: also runs by itself when a model is picked; 0.20.2:
    a point cloud gets its own numbers)."""
    from ..core import analysis
    g = scene.gcg
    state.ANALYSIS_POINTS = None
    if g.source is None or g.source.type not in ('MESH', 'POINTCLOUD'):
        state.ANALYSIS = None
        return {"empty": True}
    k = mm_per_unit(scene)
    pts = source_points(g.source, depsgraph(), g.mode)
    if pts is not None:
        state.ANALYSIS = analysis.analyze_points(pts * k, settings(scene))
        state.ANALYSIS_MESH = None
        if not state.ANALYSIS.get("empty"):
            state.ANALYSIS_POINTS = {"mm": pts * k, "name": g.source.name}
        state.ANALYSIS_KEY = (g.source.name, state.VERSION)
        return state.ANALYSIS
    src = SourceMesh(g.source, depsgraph(), k)
    try:
        state.ANALYSIS = analysis.analyze(src.verts, src.tris, settings(scene))
        a = state.ANALYSIS
        if not a.get("empty"):
            state.ANALYSIS_MESH = {"verts": src.verts / k, "tris": src.tris.copy(),
                                   "angle": a["face_overhang"], "limit": a["overhang_limit"],
                                   "unit": 1.0 / k, "name": g.source.name,
                                   "matrix": np.array(g.source.matrix_world)}
    finally:
        src.free()
    state.ANALYSIS_KEY = (g.source.name, state.VERSION)
    return state.ANALYSIS


def frame_volume(context):
    """Every 3D view frames the print volume and sees from 0.1 mm to 100 m."""
    g = context.scene.gcg
    k = mm_per_unit(context.scene)
    for win in context.window_manager.windows:
        for area in win.screen.areas:
            if area.type != 'VIEW_3D':
                continue
            for sp in area.spaces:
                if sp.type != 'VIEW_3D':
                    continue
                sp.clip_start = 0.1 / k
                sp.clip_end = 100000.0 / k
                r3 = sp.region_3d
                if r3 is not None:
                    r3.view_location = (g.bed_x / 2 / k, g.bed_y / 2 / k, g.bed_z / 4 / k)
                    r3.view_distance = max(g.bed_x, g.bed_y, g.bed_z) * 1.7 / k
            area.tag_redraw()


def _sync_slots(g):
    """The print's materials from the slots (ui/ams.py, 0.19)."""
    try:
        from . import ams
        ams.sync(g)
    except Exception as e:
        print("GCODE_GEN: slots", e)


def settings(scene):
    g = scene.gcg
    _sync_slots(g)
    k = mm_per_unit(scene)
    s = {
        "mode": g.mode,
        "layer_height": g.layer_height, "first_layer_height": g.first_layer_height,
        "line_width": g.line_width, "point_spacing": g.point_spacing,
        "walls": g.walls, "wall_order": g.wall_order,
        "top_layers": g.top_layers, "bottom_layers": g.bottom_layers,
        "infill_density": g.infill_percent / 100.0, "infill_angle": g.infill_angle,
        "infill_overlap": g.infill_overlap, "infill_pattern": g.infill_pattern,
        "close_gaps": g.close_gaps,
        "adhesion": g.adhesion, "skirt_loops": g.skirt_loops, "skirt_distance": g.skirt_distance,
        "brim_lines": g.brim_lines, "brim_gap": g.brim_gap,
        "overhang_slowdown": g.overhang_slowdown, "overhang_speed": g.overhang_speed,
        "overhang_threshold": g.overhang_threshold,
        "texture_overhang_slowdown": g.texture_overhang_slowdown,
        "texture_overhang_speed": g.texture_overhang_speed,
        "texture_overhang_threshold": g.texture_overhang_threshold,
        "seam": "NEAREST" if g.seam == "OBJECT" else g.seam,
        "corner_deg": g.corner_deg, "flat_top": g.flat_top, "taper_end": g.taper_end,
        "speed_base": g.speed_base, "speed_outer": g.speed_outer, "speed_wall": g.speed_wall,
        "speed_spiral": g.speed_spiral, "speed_first": g.speed_first,
        "speed_solid": g.speed_solid, "speed_infill": g.speed_infill,
        "travel_speed": g.travel_speed, "speed_ring": g.speed_ring,
        "speed_strut": g.speed_strut,
        "min_layer_time": g.min_layer_time if g.use_min_layer_time else 0.0, "min_speed": g.min_speed, "max_speed": g.max_speed,
        "global_flow": g.global_flow, "speed_factor": g.speed_factor,
        "max_volumetric": g.max_volumetric,
        "zhop": g.zhop, "hop_min": g.hop_min,
        "retract_travel": g.retract_travel, "retract_length": g.retract_length,
        "retract_speed": g.retract_speed, "deretract_speed": g.deretract_speed,
        "retract_min_dist": g.retract_min_dist, "retract_override": g.retract_override,
        "pause_retract": g.pause_retract, "pause_retract_length": g.pause_retract_length,
        "pause_retract_min_ms": g.pause_retract_min_ms,
        "wire_height": g.wire_height, "wire_segments": g.wire_segments,
        "dwell_ms": g.dwell_ms, "strand_width": g.strand_width,
        "ring_flow": g.ring_flow, "strut_flow": g.strut_flow, "reorder": g.reorder,
        "speed_down": g.speed_down, "foot_dwell_ms": g.foot_dwell_ms, "apex_sag": g.apex_sag,
        "apex_knot": g.apex_knot, "strut_twist": g.strut_twist, "wire_base": g.wire_base,
        "wire_pattern": g.wire_pattern, "ring_every": g.ring_every,
        "wire_rings": g.wire_rings, "foot_knot": g.foot_knot, "knot_sync": g.knot_sync,
        "strut_spacing": g.strut_spacing, "wire_dense_height": g.wire_dense_height,
        "strut_layout": g.strut_layout, "strut_count": g.strut_count,
        "strut_tight": g.strut_tight,
        "wire_density_mode": g.wire_density_mode, "wire_density_steps": g.wire_density_steps,
        "wire_density_close": g.wire_density_close,
        # adaptive layer height (Spiral / Shell / Solid; Spiral: whole layers)
        "adaptive": bool(g.adaptive) and g.mode in ("SPIRAL", "SHELL", "SOLID"),
        "adaptive_mode": g.adaptive_mode, "adaptive_min": g.adaptive_min,
        "adaptive_step": g.adaptive_step / 100.0, "adaptive_smooth": g.adaptive_smooth / 100.0,
        "adaptive_blend": g.adaptive_blend,
        "wire_mode": g.wire_mode, "neighbors": g.neighbors, "triangulate": g.triangulate,
        "tol": g.tol, "clearance": g.clearance, "check": g.check_collisions,
        # Point Lattice 0.21
        "lat_classic": g.lat_classic, "lat_min_angle": g.lat_min_angle,
        "lat_max_bridge": g.lat_max_bridge, "lat_max_cant": g.lat_max_cant,
        "lat_chain": g.lat_chain, "lat_unsupported": g.lat_unsupported,
        "lat_support_angle": g.lat_support_angle, "lat_from_bed": g.lat_from_bed,
        "lat_pillar_angle": g.lat_pillar_angle,
        "lat_down_angle": g.lat_down_angle, "lat_diagonals": g.lat_diagonals,
        "lat_coast": g.lat_coast, "lat_contact": g.lat_contact,
        "bridge_speed": g.bridge_speed, "bridge_flow": g.bridge_flow, "bridge_sag": g.bridge_sag,
        "cant_speed": g.cant_speed, "cant_flow": g.cant_flow, "cant_sag": g.cant_sag,
        "cant_dwell": g.cant_dwell,
        "feature_fan": ({F["BRIDGE"]: g.fan_bridge, F["CANTILEVER"]: g.fan_cant}
                        if g.mode == "WIRE_LATTICE" else {}),
        "nozzle_profile": _floats(g.nozzle_profile),
        "hotend_label": _hotend_label(g), "hotend_measured": bool(g.hotend_measured),
        "filament_diameter": g.filament_diameter, "filament_density": g.filament_density,
        "filament_type": g.filament if g.filament != "CUSTOM" else "PLA",
        "filament_colour": "#%02X%02X%02X" % tuple(int(c * 255) for c in g.filament_colour),
        "filament_id": g.filament_id or _generic_id(g, g.filament if g.filament != "CUSTOM" else "PLA"),
        "filament_slot": g.filament_slot,
        "nozzle_temp": g.nozzle_temp, "nozzle_temp_first": g.nozzle_temp_first,
        "bed_temp": g.bed_temp, "bed_temp_first": g.bed_temp_first,
        "fan_speed": g.fan_speed, "fan_first_layer": g.fan_first_layer,
        "nozzle_diameter": round(g.nozzle_diameter, 4), "printable_height": g.bed_z,
        # the bed as the export sees it: machine X/Y = add-on X/Y - origin_offset
        "bed": (g.bed_x, g.bed_y), "bed_shape": "round" if g.bed_shape == "ROUND" else "rect",
        "origin_offset": _origin_offset(g),
        "heaters": [{"key": h.key, "temp": h.temp} for h in g.heaters],
        "bed_leveling": g.bed_leveling, "purge": g.purge,
        "pause_gcode": g.pause_gcode.strip() or None,
        "seed": 0,
        # support (Shell / Solid only)
        "support": bool(g.support) and g.mode in ("SHELL", "SOLID"),
        "support_type": g.support_type, "support_angle": g.support_angle,
        "support_bed_only": g.support_bed_only, "support_z_gap": g.support_z_gap,
        "support_xy_gap": g.support_xy_gap, "support_density": g.support_percent / 100.0,
        "support_pattern": g.support_pattern,
        "support_walls": max(g.support_walls, 1) if g.support_type == "TREE" else g.support_walls,
        "support_interface": g.support_interface,
        "support_interface_density": g.support_interface_percent / 100.0,
        "speed_support": g.speed_support,
        "tree_angle": g.tree_angle, "tree_tip": g.tree_tip, "tree_growth": g.tree_growth,
        "tree_max": g.tree_max, "tree_spacing": g.tree_spacing,
        # mixed wireframe + shell areas
        "mix_walls": g.mix_walls,
        "mix_blend": g.mix_blend if g.wire_structure == "RINGS" else 0.0,
    }
    if g.use_z_start:
        s["z_start"] = g.z_start
    if g.seam == "OBJECT" and g.seam_object is not None:
        s["seam_point"] = np.array(g.seam_object.matrix_world.translation[:2]) * k
    if g.mode == "WIRE_LATTICE" and g.lat_ooze:
        # 0.24: a short retraction while the strand sets (apex, cantilever
        # end): the plastic does not keep flowing out at the overhangs
        s["pause_retract"] = True
        s["pause_retract_length"] = g.lat_ooze_length
        s["pause_retract_min_ms"] = g.lat_ooze_ms
    if g.use_origin and g.origin_object is not None:
        s["origin"] = {"xyz": tuple(np.array(g.origin_object.matrix_world.translation) * k),
                       "confirm": g.origin_confirm, "pause_ms": g.origin_pause_ms}
    if g.start_text is not None:
        s["start_gcode_override"] = g.start_text.as_string()
    if g.end_text is not None:
        s["end_gcode_override"] = g.end_text.as_string()
    s["nozzles"] = [{"diameter": round(n.diameter, 4), "volume": n.volume, "hardened": n.hardened}
                    for n in g.nozzles]
    s["flush_by_colour"] = g.flush_by_colour
    mats = material_list(g)
    if mats:
        # several materials (0.15): the export prepares the path for them; the
        # one-material values follow the first material (start temperatures)
        s["materials"] = mats
        s["material_order"] = g.material_order
        s["material_merge"] = g.material_merge
        s["flush_volume"] = g.flush_volume
        from . import ams
        si_ = ams.material_index(g, g.support_slot) if g.support_slot else None
        s["support_material"] = -1 if si_ is None else si_
        s["idle_temps"] = g.idle_temps
        s["prime_tower"] = g.prime_tower
        s["tower_size"] = g.tower_size
        s["tower_prime"] = g.tower_prime
        s["tower_xy"] = None if g.tower_auto else (g.tower_x, g.tower_y)
        m0 = mats[0]
        s.update({"nozzle_temp": m0["nozzle_temp"], "nozzle_temp_first": m0["nozzle_temp_first"],
                  "bed_temp": max(m["bed_temp"] for m in mats),
                  "bed_temp_first": max(m["bed_temp_first"] for m in mats),
                  "filament_type": m0["type"], "filament_colour": m0["colour"],
                  "filament_density": m0["density"]})
    return s


def material_list(g):
    """The Materials list as plain dicts (core.materials), or None when the
    print uses one material (Several Materials off or the list empty)."""
    if not g.use_materials or not len(g.materials):
        return None
    out = []
    for i, m in enumerate(g.materials):
        out.append({"name": m.name.strip() or f"Material {i}", "type": m.type,
                    "colour": "#%02X%02X%02X" % tuple(int(round(c * 255)) for c in m.colour),
                    "nozzle_temp": m.nozzle_temp, "nozzle_temp_first": m.nozzle_temp_first,
                    "bed_temp": m.bed_temp, "bed_temp_first": m.bed_temp_first,
                    "density": m.density, "max_volumetric": m.max_volumetric,
                    "diameter": g.filament_diameter, "flow": m.flow, "tool": m.tool,
                    "nozzle_diameter": (g.nozzles[m.tool].diameter if m.tool < len(g.nozzles)
                                        else g.nozzle_diameter),
                    "slot": m.slot, "filament_id": m.filament_id or _generic_id(g, m.type)})
    return out


def _generic_id(g, ftype):
    try:
        from . import ams
        return ams.generic_id(g, ftype)
    except Exception:
        return ""


_SETUP = {}


def material_setup(g, slug=None):
    """The printer's tool setup with its templates resolved (slicer profile
    read once per printer and setup)."""
    import json
    from ..core import toolchange
    slug = slug or g.printer_slug
    raw = printers.tool_setup(slug)
    key = (slug, json.dumps(raw, sort_keys=True, default=str))
    hit = _SETUP.get(key)
    if hit is None:
        hit = toolchange.resolve_templates(raw, printers.get(slug)["label"])
        _SETUP.clear()
        _SETUP[key] = hit
    return hit


def _origin_offset(g):
    from . import props
    return props.origin_offset(g)


def _floats(text):
    out = []
    for t in str(text).replace(";", ",").split(","):
        t = t.strip()
        if t:
            try:
                out.append(float(t))
            except ValueError:
                pass
    return out


def point_attribute_names(obj, dg=None):
    """Numeric point attributes of a point cloud, of Geometry Nodes points
    on a mesh, or of a mesh's vertices (for the pickers)."""
    if obj is None:
        return []
    keep = {'FLOAT', 'INT', 'INT8', 'BOOLEAN', 'FLOAT_COLOR', 'BYTE_COLOR'}
    names = []
    holder, pc = (None, None)
    try:
        holder, pc = _sample_points(obj)  # noqa: F841 (keeps pc alive)
    except Exception:
        pc = None
    attrs = None
    if pc is not None:
        attrs = pc.attributes
    elif obj.type == 'MESH':
        ev = obj.evaluated_get(dg or depsgraph())
        attrs = ev.data.attributes
    if attrs is None:
        return []
    for a in attrs:
        if a.domain != 'POINT' or a.data_type not in keep:
            continue
        if a.name.startswith(".") or a.name in ("position", "radius", "id"):
            continue
        names.append(a.name)
    return sorted(set(names))


def effect_dicts(scene, only_enabled=True):
    g = scene.gcg
    k = mm_per_unit(scene)
    out = []
    slot_index = {m.slot: i for i, m in enumerate(g.materials)}
    for e in g.effects:
        if only_enabled and not e.enabled:
            continue
        # 0.19: a Material effect names a slot; its number is the slot's
        # place in the print's materials (an unloaded slot: the effect rests)
        mat = slot_index.get(e.slot) if e.type == "MATERIAL" else e.material
        if e.type == "MATERIAL" and mat is None:
            if only_enabled:
                continue
            mat = 0
        d = {
            "type": e.type, "enabled": e.enabled, "uid": e.uid or e.name,
            "mask": e.mask, "mask_name": e.mask_name, "invert": e.invert,
            "strength": e.strength, "remap_lo": e.remap_lo, "remap_hi": e.remap_hi,
            "gamma": e.gamma, "falloff": e.falloff, "attractor_3d": e.attractor_3d,
            "radius": e.radius, "z_from": e.z_from, "z_to": e.z_to,
            "layer_from": e.layer_from, "layer_to": e.layer_to,
            "pattern": e.pattern, "amount": e.amount, "direction": e.direction,
            "bias": e.bias, "scale": e.scale, "count": e.count, "wave_along": e.wave_along,
            "phase": math.degrees(e.phase), "layer_shift": math.degrees(e.layer_shift),
            "seed": e.seed, "octaves": e.octaves, "threshold": e.threshold,
            "min_gap": e.min_gap, "confirm": e.confirm, "iterations": e.iterations,
            "follow": e.follow, "layer_mode": e.layer_mode, "layer_every": e.layer_every,
            "stitch_lift": e.stitch_lift, "cell_angle": e.cell_angle, "gap_min": e.gap_min,
            "line_min": e.line_min, "support_check": e.support_check,
            "bridge_max": e.bridge_max,
            "features": ({F[f] for f in e.features} | ({F["BOTTOM"]} if e.type == "MATERIAL"
                                                       and "SOLID" in e.features else set())
                         # 0.21: the Point Lattice's bridges, overhangs and support
                         # struts are wire struts too
                         | ({F["BRIDGE"], F["CANTILEVER"], F["BRACE"]}
                            if "STRUT" in e.features else set())
                         # its bed lines (RING) too
                         | ({F["RING"]} if "STRUT" in e.features
                            and scene.gcg.mode == "WIRE_LATTICE" else set())),
            "material": mat, "slot": e.slot,
            # 0.18: an Attribute's input range, the value at weight 0, dwell by weight
            "attr_auto": e.attr_auto, "attr_lo": e.attr_lo, "attr_hi": e.attr_hi,
            "amount_lo": e.amount_lo if e.type in ("FLOW", "SPEED", "WIDTH") else 1.0,
            "dwell_scaled": e.dwell_scaled,
        }
        if e.attractor is not None:
            d["attractor"] = tuple(np.array(e.attractor.matrix_world.translation) * k)
        elif e.mask == "ATTRACTOR":
            d["mask"] = "ALL"
            d["strength"] = 0.0
        out.append(d)
    return out


# --------------------------------------------------------------------------
# Reading the source
# --------------------------------------------------------------------------

def attr_array(a, size):
    """One float per element of a Blender attribute: numbers as they are,
    colours as luminance, vectors as their length. None for other types."""
    dt = a.data_type
    if dt in ("FLOAT", "INT", "INT8", "BOOLEAN"):
        buf = np.empty(size, np.float64 if dt == "FLOAT" else (np.int32 if dt != "BOOLEAN" else bool))
        a.data.foreach_get("value", buf)
        return buf.astype(np.float64)
    if dt in ("FLOAT_COLOR", "BYTE_COLOR"):
        buf = np.empty(size * 4, np.float32)
        a.data.foreach_get("color", buf)
        c = buf.reshape(-1, 4)
        return (0.2126 * c[:, 0] + 0.7152 * c[:, 1] + 0.0722 * c[:, 2]).astype(np.float64)
    if dt in ("FLOAT_VECTOR", "FLOAT2"):
        m = 3 if dt == "FLOAT_VECTOR" else 2
        buf = np.empty(size * m, np.float32)
        a.data.foreach_get("vector", buf)
        return np.linalg.norm(buf.reshape(-1, m), axis=1).astype(np.float64)
    return None


def _mesh_point_attr(obj, dg, name, n, first):
    """A mesh lattice's vertex attribute for its unique points, or None."""
    try:
        me = obj.evaluated_get(dg).data
        a = me.attributes.get(name) if name else None
        if a is None or a.domain != 'POINT' or len(me.vertices) != n:
            return None
        v = attr_array(a, n)
        return None if v is None else v[first]
    except Exception:
        return None


def pointcloud_attribute(pc, name):
    """A float per point of a point cloud's attribute, or None."""
    a = pc.attributes.get(name) if name else None
    if a is None or a.domain != 'POINT':
        return None
    return attr_array(a, len(pc.points))


def duration(seconds):
    """A rough range: the estimate up to twice it ('25-50 s', '2-4 min').
    The path's length per point depends on the grid and the neighbours."""
    lo, hi = seconds, 2.0 * seconds
    if hi < 90:
        return f"{max(int(round(lo)), 1)}-{max(int(round(hi)), 2)} s"
    return f"{max(int(round(lo / 60.0)), 1)}-{max(int(round(hi / 60.0)), 2)} min"


class LargeLattice(ValueError):
    """More lattice points than wireframe.LATTICE_CONFIRM: only slower, so
    the Slice button asks first; live re-slicing never starts it alone."""

    def __init__(self, n, mode, check):
        self.n = n
        self.seconds = wireframe.lattice_seconds(n, mode, check)
        self.mode = mode
        msg = f"{n:,} points: a large lattice, roughly {duration(self.seconds)} to slice"
        if str(mode).upper() == "LATTICE":
            msg += " (the Lattice motif grows with the square of the points; Truss is far faster)"
        super().__init__(msg + ". Press Slice and confirm to go ahead.")


def _check_lattice_size(n, s, allow_large):
    if n > wireframe.LATTICE_CONFIRM and not allow_large:
        raise LargeLattice(n, s.get("wire_mode", "TRUSS"), s.get("check", True))


def _evaluated_points(obj, dg):
    """(holder, point cloud) that a Geometry Nodes modifier makes on a mesh
    object (Distribute Points in Volume, Mesh to Points ...), or (None,
    None). to_mesh() drops points, so they are read from the evaluated
    geometry set (Blender 4.3+). The point cloud lives only as long as the
    holder: keep it in a local variable while reading, never across calls."""
    ev = obj.evaluated_get(dg)
    f = getattr(ev, "evaluated_geometry", None)
    if f is None:
        return None, None
    try:
        gs = f()
        pc = getattr(gs, "pointcloud", None)
    except Exception:
        return None, None
    if pc is None or len(pc.points) == 0:
        return None, None
    return gs, pc


def _sample_points(obj):
    """(holder, point cloud) whose attributes a lattice path reads: the
    object's own, or the one its Geometry Nodes make. (None, None) for a
    plain mesh."""
    dg = depsgraph()
    if obj.type == 'POINTCLOUD':
        ev = obj.evaluated_get(dg)
        return ev, ev.data
    if obj.type == 'MESH':
        return _evaluated_points(obj, dg)
    return None, None


def _hotend_label(g):
    from ..core import hotends
    hid = g.get("hotend_id", "") or "generic"
    if hid == "custom":
        return "Custom (this file)"
    return hotends.get(hid)["label"]


LATTICE_VALUE_ATTRS = (("speed_mms", "lat_attr_speed"), ("flow", "lat_attr_flow"),
                       ("sag", "lat_attr_sag"), ("fan", "lat_attr_fan"),
                       ("dwell", "lat_attr_dwell"))


def lattice_values(g, get):
    """Point Lattice values per point (0.22, core.lattice VALUE_KEYS):
    the attributes named in the settings (speed mm/s, flow x, sag mm, fan
    0..1, dwell ms); get(name) -> one float per lattice point, or None. NaN
    in an attribute = the settings for that point. Only with Values per
    Point on (0.26)."""
    if not getattr(g, "lat_use_attrs", True):
        return None
    vals = {}
    for key, prop in LATTICE_VALUE_ATTRS:
        name = getattr(g, prop, "")
        v = get(name) if name else None
        if v is not None:
            vals[key] = np.asarray(v, float)
    return vals or None


class SourceMesh:
    """The evaluated source as numpy arrays, in mm (world space x k)."""

    def __init__(self, obj, depsgraph, k):
        self.obj = obj
        ev = obj.evaluated_get(depsgraph)
        self.ev = ev
        me = ev.to_mesh()
        try:
            me.calc_loop_triangles()
            n = len(me.vertices)
            co = np.empty(n * 3, np.float32)
            me.vertices.foreach_get("co", co)
            co = co.reshape(-1, 3).astype(np.float64)
            M = np.array(ev.matrix_world)
            self.verts = (co @ M[:3, :3].T + M[:3, 3]) * k
            nt = len(me.loop_triangles)
            tv = np.empty(nt * 3, np.int32)
            me.loop_triangles.foreach_get("vertices", tv)
            self.tris = tv.reshape(-1, 3).astype(np.int64)
            tl = np.empty(nt * 3, np.int32)
            me.loop_triangles.foreach_get("loops", tl)
            self.tri_loops = tl.reshape(-1, 3)
            tp_ = np.empty(nt, np.int32)
            me.loop_triangles.foreach_get("polygon_index", tp_)
            self.tri_poly = tp_
            vn = np.empty(n * 3, np.float32)
            try:
                me.vertex_normals.foreach_get("vector", vn)
            except AttributeError:
                me.vertices.foreach_get("normal", vn)
            nrm = vn.reshape(-1, 3).astype(np.float64) @ np.linalg.inv(M[:3, :3]).T
            self.vnormals = nrm / np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
            self.edges = None
            if len(me.edges):
                ev_ = np.empty(len(me.edges) * 2, np.int32)
                me.edges.foreach_get("vertices", ev_)
                self.edges = ev_.reshape(-1, 2)
            self.n_verts = n
            self.n_loops = len(me.loops)
            self.n_polys = len(me.polygons)
            # vertex groups in one pass (Python, once per sample request)
            self._me = me
        except Exception:
            ev.to_mesh_clear()
            raise

    def weights(self, names):
        """{name: (V,) weights} for vertex groups of the source."""
        out = {}
        groups = {vg.name: vg.index for vg in self.obj.vertex_groups}
        want = {groups[n]: n for n in names if n in groups}
        if not want:
            return {n: np.zeros(self.n_verts) for n in names}
        arrs = {gi: np.zeros(self.n_verts) for gi in want}
        for v in self._me.vertices:
            for ge in v.groups:
                a = arrs.get(ge.group)
                if a is not None:
                    a[v.index] = ge.weight
        for gi, n in want.items():
            out[n] = arrs[gi]
        for n in names:
            out.setdefault(n, np.zeros(self.n_verts))
        return out

    def attribute(self, name):
        """A float per vertex (POINT) / per triangle corner, as
        ('POINT'|'CORNER'|'FACE', array)."""
        a = self._me.attributes.get(name)
        if a is None:
            return None
        dom = a.domain
        size = {"POINT": self.n_verts, "CORNER": self.n_loops, "FACE": self.n_polys}.get(dom)
        if size is None:
            return None
        vals = attr_array(a, size)
        return None if vals is None else (dom, vals)

    def uv(self, name):
        uvl = self._me.uv_layers.get(name) if name else self._me.uv_layers.active
        if uvl is None:
            return None
        buf = np.empty(self.n_loops * 2, np.float32)
        uvl.uv.foreach_get("vector", buf)
        return buf.reshape(-1, 2).astype(np.float64)

    def free(self):
        try:
            self.ev.to_mesh_clear()
        except Exception:
            pass


def depsgraph():
    return bpy.context.evaluated_depsgraph_get()


def source_signature(obj, depsgraph_):
    ev = obj.evaluated_get(depsgraph_)
    M = tuple(round(x, 6) for row in ev.matrix_world for x in row)
    return (obj.name, M, getattr(ev.data, "session_uid", 0), len(getattr(ev.data, "vertices", [])))


# --------------------------------------------------------------------------
# Building the path
# --------------------------------------------------------------------------

def _curve_toolpath(src, s, scene):
    """CURVE mode: the source's edges (or curve) in order are the path."""
    if src.edges is None or len(src.edges) == 0:
        raise ValueError("The source has no edges: use a curve or an edge chain.")
    n = src.n_verts
    adj = [[] for _ in range(n)]
    for a, b in src.edges.tolist():
        adj[a].append(b)
        adj[b].append(a)
    seen = np.zeros(n, bool)
    chains = []
    ends = [i for i in range(n) if len(adj[i]) == 1]
    starts = ends + [i for i in range(n) if len(adj[i]) > 0]
    for st in starts:
        if seen[st] or not adj[st]:
            continue
        chain = [st]
        seen[st] = True
        cur = st
        while True:
            nxt = [j for j in adj[cur] if not seen[j]]
            if not nxt:
                break
            cur = nxt[0]
            seen[cur] = True
            chain.append(cur)
        if len(chain) > 1:
            chains.append(chain)
    if not chains:
        raise ValueError("No edge chain found in the source.")
    g = scene.gcg

    def attr(name, default):
        if not name:
            return None
        r = src.attribute(name)
        if r is None or r[0] != "POINT":
            return None
        return r[1]

    fl = attr(g.attr_flow, 1.0)
    sp = attr(g.attr_speed, 1.0)
    pa = attr(g.attr_pause, 0.0)
    tr = attr(g.attr_travel, 0.0)
    order = np.concatenate(chains)
    pts = src.verts[order]
    # chain starts are reached by travel: flag the join under rule (b)
    trav = np.zeros(len(order))
    if tr is not None:
        trav = tr[order]
    base_speed = s["speed_wall"]
    speed = None
    if sp is not None:
        speed = sp[order] * (base_speed if g.curve_speed_is_factor else 1.0)
    tp = from_points(pts, flow=None if fl is None else fl[order], speed=speed,
                     pause=None if pa is None else pa[order], travel=trav,
                     width=s["line_width"], height=s["layer_height"], base_speed=base_speed)
    # every chain after the first is reached by a dry move
    starts = np.cumsum([len(c) for c in chains])[:-1]
    tp.travel[starts] = True
    tp.feature[starts] = F["CUSTOM"]
    tp.speed[tp.travel] = s["travel_speed"]
    # layers from Z bands of one layer height, normals from the curve's turn
    z = tp.pos[:, 2]
    tp.layer = np.floor((z - z.min()) / max(s["layer_height"], 1e-6)).astype(np.int32)
    d = np.zeros_like(tp.pos)
    if len(tp.pos) > 2:
        t = np.gradient(tp.pos[:, :2], axis=0)
        nrm = np.column_stack([t[:, 1], -t[:, 0]])
        nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
        d[:, :2] = nrm
    tp.normal = d
    tp.meta = {"mode": "CURVE", "warnings": []}
    return tp


class Job:
    """A slice split in three: prepare (main thread, reads Blender), run
    (pure numpy core, may run in a background thread), finish (main thread,
    writes Blender). run() on its own needs nothing from bpy."""

    def __init__(self, scene, allow_large=False):
        """allow_large: slice a lattice above wireframe.LATTICE_CONFIRM
        points (else LargeLattice is raised: the operator asks first)."""
        g = scene.gcg
        obj = g.source
        if obj is None:
            raise ValueError("Pick a model first (1 Printer).")
        self.k = mm_per_unit(scene)
        self.s = settings(scene)
        self.mode = g.mode
        self.t0 = time.time()
        self.result = None      # a core Toolpath, once run() is done
        self.ready = None       # a Toolpath built on the main thread already
        self.mesh = None
        self.edges = None       # (verts, edges) for a mesh-edge lattice
        self.zone = None        # shell areas of a mixed print (core.mixed.Zone)
        self.density = None     # painted wire density (core.wireframe.DensityField)
        self.skip_edge = None
        self.stands = None
        self.lattice_values = None  # per-point attributes of the lattice points
        self.lattice_index = None   # source point / vertex of each lattice point
        dg = depsgraph()
        holder, pc = None, None
        if obj.type == 'POINTCLOUD' or (g.mode == "WIRE_LATTICE" and obj.type == 'MESH'):
            holder, pc = _sample_points(obj)    # own points, or Geometry Nodes made
        if pc is not None:
            n = len(pc.points)
            co = np.empty(n * 3, np.float32)
            pc.points.foreach_get("co", co)
            M = np.array(obj.evaluated_get(dg).matrix_world)
            pts = (co.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3]) * self.k
            if g.mode != "WIRE_LATTICE":
                raise ValueError("A point cloud can only be printed as a Point Lattice.")
            _check_lattice_size(n, self.s, allow_large)
            self.lattice = pts.tolist()
            # Pause / Material / Flow effects map attributes onto the path
            # after slicing; speed / flow / sag / fan per point (0.22) go
            # into the lattice itself
            self.lattice_values = lattice_values(g, lambda nm: pointcloud_attribute(pc, nm))
            self.lattice_index = np.arange(n, dtype=np.int64)
            return
        src = SourceMesh(obj, dg, self.k)
        try:
            if g.mode == "CURVE":
                self.ready = _curve_toolpath(src, self.s, scene)
                return
            use_edges = (g.mode == "WIRE_RINGS" and g.wire_structure == "EDGES"
                         and src.edges is not None and len(src.edges))
            if g.mode == "WIRE_LATTICE" and not use_edges:
                pts, first = np.unique(np.round(src.verts, 4), axis=0, return_index=True)
                _check_lattice_size(len(pts), self.s, allow_large)
                self.lattice = pts.tolist()
                self.lattice_index = first.astype(np.int64)
                self.lattice_values = lattice_values(
                    g, lambda nm: _mesh_point_attr(obj, dg, nm, len(src.verts), first))
                return
            if use_edges:
                if len(src.edges) > 60000:
                    raise ValueError(f"{len(src.edges):,} edges is too many for a printed lattice "
                                     f"(max 60,000): decimate the model.")
                self.edges = (src.verts.copy(), np.asarray(src.edges, np.int64))
            if len(src.tris) == 0:
                if use_edges and not g.use_mix:
                    return                      # a bare edge net: no faces needed
                raise ValueError("The model has no faces to slice.")
            self.mesh = slicer.TriMesh(src.verts, src.tris)
            if g.mode == "WIRE_RINGS" and g.wire_structure == "RINGS" and g.use_wire_density:
                name = g.wire_density_group
                if not name or name not in obj.vertex_groups:
                    raise ValueError("Wire Density: pick the vertex group painted where the "
                                     "wireframe should be denser.")
                dw = src.weights([name])[name]
                self.density = wireframe.DensityField(src.verts, src.tris, dw)
            if g.mode == "WIRE_RINGS" and g.use_mix:
                from ..core import mixed
                name = g.mix_group
                if not name or name not in obj.vertex_groups:
                    raise ValueError("Shell Areas: pick the vertex group painted on the faces "
                                     "that should print as solid shell.")
                wv = src.weights([name])[name]
                tri_w = wv[src.tris].mean(axis=1)
                patch = src.tris[tri_w >= 0.5]
                if len(patch) == 0:
                    raise ValueError(f"Shell Areas: nothing is painted in '{name}' "
                                     f"(weights of 0.5 or more count).")
                self.zone = mixed.Zone(slicer.TriMesh(src.verts, patch))
                if self.edges is not None:
                    E = self.edges[1]
                    self.skip_edge = (wv[E[:, 0]] >= 0.5) & (wv[E[:, 1]] >= 0.5)
                    self.stands = wv >= 0.5
        finally:
            src.free()

    def run(self, progress=None):
        """The heavy part. No bpy in here."""
        if self.ready is not None:
            self.result = self.ready
        elif self.zone is not None:
            from ..core import mixed
            self.result = mixed.build(self.mesh, self.s, self.zone, edges=self.edges,
                                      skip_edge=self.skip_edge, stands=self.stands,
                                      progress=progress, density=self.density)
        elif self.edges is not None:
            self.result = wireframe.edges_path(self.edges[0], self.edges[1], self.s, progress)
        elif self.mesh is None:
            tp = wireframe.lattice_toolpath(self.lattice, self.s, self.lattice_values,
                                            progress=progress)
            si = tp.meta.get("source_index")
            if si is not None and self.lattice_index is not None:
                # lattice point -> the source's own point / vertex index
                tp.meta["source_index"] = np.where(si >= 0, self.lattice_index[np.maximum(si, 0)], -1)
            self.result = tp
        elif self.mode == "SPIRAL":
            self.result = slicer.build_spiral(self.mesh, self.s, progress)
        elif self.mode == "WIRE_RINGS":
            self.result = wireframe.rings_path(
                self.mesh, self.s, progress,
                density=self.density.at if self.density is not None else None)
        else:
            self.result = slicer.build_layers(self.mesh, self.s, progress)
        return self.result


def build_base(scene, progress=None):
    job = Job(scene)
    return job.run(progress), None


def slice_scene(scene, progress=None, job=None, allow_large=False):
    """Slice (or take a finished background job), sample nothing yet
    (lazy), apply effects, write the object. allow_large: see Job."""
    g = scene.gcg
    t0 = job.t0 if job is not None else time.time()
    state.SLICE_ERROR = ""
    try:
        if job is None:
            job = Job(scene, allow_large)
            job.run(progress)
        base = job.result
    except Exception as e:
        state.SLICE_ERROR = str(e)
        state.MESSAGES = [("ERROR", str(e))]
        raise
    if base is None or len(base.pos) == 0:
        state.SLICE_ERROR = "Slicing produced no path."
        raise ValueError(state.SLICE_ERROR)
    # The object stores the path as float32 attributes. Rounding BASE to what
    # a saved file holds keeps position-hashed patterns (fuzzy skin) identical
    # after reopening: a 1e-5 mm difference can flip a noise cell.
    k = mm_per_unit(scene)
    base.pos = (base.pos / k).astype(np.float32).astype(np.float64) * k
    base.normal = base.normal.astype(np.float32).astype(np.float64)
    old = state.BASE
    was_top = (old is None or not len(old.layer) or g.layer_hi >= int(old.layer.max()))
    state.BASE = base
    state.CHANNELS = {}
    state.SAMPLE = None
    state.STALE = False
    # settings changed before this slice started are in it already
    from . import live
    live._pending.discard("slice")
    state.SLICE_INFO = {"time": time.time() - t0, "mode": g.mode,
                        "warnings": list(base.meta.get("warnings", []))}
    state.POINT_ATTRS = []
    if g.mode == "WIRE_LATTICE":
        try:
            state.POINT_ATTRS = point_attribute_names(g.source)
        except Exception:
            pass
    sup = np.isin(base.feature, (F["SUPPORT"], F["INTERFACE"])) & base.printing()
    if sup.any():
        L = base.seg_lengths()
        state.SLICE_INFO["support"] = (f"{L[sup].sum() / 1000:.2f} m of support on "
                                       f"{len(np.unique(base.layer[sup]))} layers")
    ad = base.meta.get("adaptive")
    if ad:
        if ad.get("region"):
            state.SLICE_INFO["adaptive"] = (
                f"{ad['thin']} of {ad['uniform']} layers get thin part-layers "
                f"({ad['parts']} extra, down to {ad['min_h']:.2f} mm)" if ad["thin"] else
                "No wall leans too far: every layer at full height")
        else:
            state.SLICE_INFO["adaptive"] = (
                f"{ad['layers']} layers instead of {ad['uniform']}, {ad['thin']} thinner, "
                f"thinnest {ad['min_h']:.2f} mm" if ad["thin"] else
                "No wall leans too far: every layer at full height")
    # the layer bar stays at the top when it was there (adaptive layers
    # change the number of layers a lot)
    if was_top or g.layer_hi >= 100000 or g.layer_hi > int(base.layer.max()):
        g.layer_hi = int(base.layer.max())
    apply_effects(scene)
    return base


# --------------------------------------------------------------------------
# Sampling the source onto the path (lazy)
# --------------------------------------------------------------------------

def _ensure_sample(scene, src):
    """Nearest triangle + barycentric weights of every BASE point on src.

    Only numpy arrays are kept: an evaluated mesh can be freed by Blender at
    the next depsgraph update, so it is never held between calls. A sample is
    reused while the source keeps the same topology.
    """
    smp = state.SAMPLE
    if smp is not None and smp["n_verts"] == src.n_verts and smp["n_tris"] == len(src.tris):
        smp["tris"], smp["tri_loops"], smp["tri_poly"] = src.tris, src.tri_loops, src.tri_poly
        return smp
    if len(src.tris) == 0 or state.BASE is None:
        return None
    bvh = BVHTree.FromPolygons(src.verts.tolist(), src.tris.tolist(), all_triangles=True)
    P = state.BASE.pos
    n = len(P)
    tri = np.zeros(n, np.int64)
    loc = np.zeros((n, 3))
    fn = bvh.find_nearest
    for i in range(n):
        r = fn(P[i])
        if r[0] is not None:
            loc[i] = r[0]
            tri[i] = r[2]
        else:
            loc[i] = P[i]
    a = src.verts[src.tris[tri, 0]]
    b = src.verts[src.tris[tri, 1]]
    c = src.verts[src.tris[tri, 2]]
    v0, v1, v2 = b - a, c - a, loc - a
    d00 = (v0 * v0).sum(1)
    d01 = (v0 * v1).sum(1)
    d11 = (v1 * v1).sum(1)
    d20 = (v2 * v0).sum(1)
    d21 = (v2 * v1).sum(1)
    den = d00 * d11 - d01 * d01
    den = np.where(np.abs(den) < 1e-18, 1.0, den)
    bv = (d11 * d20 - d01 * d21) / den
    bw = (d00 * d21 - d01 * d20) / den
    bu = 1.0 - bv - bw
    bary = np.clip(np.column_stack([bu, bv, bw]), 0, 1)
    bary /= np.maximum(bary.sum(1, keepdims=True), 1e-12)
    state.SAMPLE = {"tri": tri, "bary": bary, "tris": src.tris, "n_verts": src.n_verts,
                    "n_tris": len(src.tris), "tri_loops": src.tri_loops,
                    "tri_poly": src.tri_poly}
    return state.SAMPLE


def _interp_vertex(sample, per_vertex):
    vi = sample["tris"][sample["tri"]]          # (n,3) vertex ids
    v = per_vertex[vi]
    if v.ndim == 2:
        return (v * sample["bary"]).sum(1)
    return (v * sample["bary"][:, :, None]).sum(1)


def _interp_corner(sample, per_corner):
    li = sample["tri_loops"][sample["tri"]]
    v = per_corner[li]
    if v.ndim == 2:
        return (v * sample["bary"]).sum(1)
    return (v * sample["bary"][:, :, None]).sum(1)


def _bilinear(img, w, h, uv):
    x = (uv[:, 0] % 1.0) * w - 0.5
    y = (uv[:, 1] % 1.0) * h - 0.5
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx, fy = x - x0, y - y0
    x0 %= w
    y0 %= h
    x1 = (x0 + 1) % w
    y1 = (y0 + 1) % h
    def at(xx, yy):
        return img[yy, xx]
    return (at(x0, y0) * (1 - fx) * (1 - fy) + at(x1, y0) * fx * (1 - fy)
            + at(x0, y1) * (1 - fx) * fy + at(x1, y1) * fx * fy)


_IMAGE_CACHE = {}


def _image_lum(image):
    key = (image.name, image.size[0], image.size[1], getattr(image, "is_dirty", False))
    hit = _IMAGE_CACHE.get(image.name)
    if hit and hit[0] == key:
        return hit[1]
    w, h = image.size
    if w == 0 or h == 0:
        return None
    buf = np.empty(w * h * image.channels, np.float32)
    image.pixels.foreach_get(buf)
    px = buf.reshape(h, w, image.channels)
    lum = (0.2126 * px[..., 0] + 0.7152 * px[..., 1] + 0.0722 * px[..., 2]) \
        if image.channels >= 3 else px[..., 0]
    _IMAGE_CACHE[image.name] = (key, lum.astype(np.float64))
    return _IMAGE_CACHE[image.name][1]


def ensure_channels(scene, eds):
    """Make sure every channel the effects read exists in state.CHANNELS."""
    ch = state.CHANNELS
    need_vg = [e["mask_name"] for e in eds if e["mask"] == "VGROUP" and e["mask_name"]
               and ("vg:" + e["mask_name"]) not in ch]
    need_at = [e["mask_name"] for e in eds if e["mask"] == "ATTRIBUTE" and e["mask_name"]
               and ("at:" + e["mask_name"]) not in ch]
    need_n = any(e["type"] == "DISPLACE" and e["direction"] == "MESH_NORMAL" for e in eds) \
        and "mesh_normal" not in ch
    need_img = [e for e in eds if e["pattern"] == "IMAGE" and f"image:{e['uid']}" not in ch]
    need_tex = [e for e in eds if (e["pattern"] == "TEXTURE" or e["mask"] == "TEXTURE")
                and f"texture:{e['uid']}" not in ch]
    if not (need_vg or need_at or need_n or need_img or need_tex):
        return
    g = scene.gcg
    if need_tex:
        k = mm_per_unit(scene)
        for e in need_tex:
            prop = _effect_by_uid(scene, e["uid"])
            tex = prop.texture if prop else None
            if tex is None:
                continue
            P = state.BASE.pos * prop.tex_scale
            vals = np.empty(len(P))
            ev = tex.evaluate
            for i in range(len(P)):
                r = ev(P[i])
                vals[i] = r[3] if len(r) > 3 else r[0]
            ch[f"texture:{e['uid']}"] = np.clip(vals, 0, 1)
    if not (need_vg or need_at or need_n or need_img):
        return
    si = state.BASE.meta.get("source_index") if state.BASE is not None else None
    if si is not None and len(si) == len(state.BASE.pos):
        # a Point Lattice: every path point stands on a source point, so
        # the source's values are read by index (no faces needed)
        _sample_by_index(ch, scene, np.asarray(si, np.int64), need_vg, need_at, need_n, need_img)
        return
    if not g.use_mesh_normals:
        state.MESSAGES = [("WARNING", "Sampling from the mesh is off (Slice > Sample Mesh)")]
        return
    obj = g.source
    if obj is None or obj.type != 'MESH' or state.BASE is None:
        state.MESSAGES = [("WARNING", "Vertex groups, attributes and images need a mesh source")]
        return
    src = SourceMesh(obj, depsgraph(), mm_per_unit(scene))
    try:
        sample = _ensure_sample(scene, src)
        if sample is None:
            state.MESSAGES = [("WARNING", "The source has no faces to sample from")]
            return
        _sample_into(ch, src, sample, need_vg, need_at, need_n, need_img, scene)
    finally:
        src.free()


def _sample_into(ch, src, sample, need_vg, need_at, need_n, need_img, scene):
    if need_vg:
        W = src.weights(need_vg)
        for name, arr in W.items():
            ch["vg:" + name] = np.clip(_interp_vertex(sample, arr), 0, 1)
    for name in need_at:
        r = src.attribute(name)
        if r is None:
            ch["at:" + name] = np.zeros(len(state.BASE.pos))
            continue
        dom, vals = r
        if dom == "POINT":
            v = _interp_vertex(sample, vals)
        elif dom == "CORNER":
            v = _interp_corner(sample, vals)
        else:
            v = vals[sample["tri_poly"][sample["tri"]]]
        ch["at:" + name] = v
    if need_n:
        ch["mesh_normal"] = _interp_vertex(sample, src.vnormals)
    for e in need_img:
        prop = _effect_by_uid(scene, e["uid"])
        if prop is None or prop.image is None:
            continue
        lum = _image_lum(prop.image)
        uvs = src.uv(prop.uv_map)
        if lum is None or uvs is None:
            continue
        uv = _interp_corner(sample, uvs)
        ch[f"image:{e['uid']}"] = np.clip(_bilinear(lum, lum.shape[1], lum.shape[0], uv), 0, 1)


def _sample_by_index(ch, scene, si, need_vg, need_at, need_n, need_img):
    """Channels for a lattice path: each path point takes the value of the
    source point it stands on (si; -1 = a lift or duplicate point: the value
    of the lattice point before it)."""
    n = len(si)
    obj = scene.gcg.source
    msgs = []
    # the lattice point each path point belongs to (carried over lift points)
    idx = np.where(si >= 0, np.arange(n), -1)
    np.maximum.accumulate(idx, out=idx)
    first = int(np.argmax(si >= 0)) if (si >= 0).any() else -1
    idx = np.where(idx < 0, first, idx)
    held = si[np.maximum(idx, 0)] if first >= 0 else si

    def take(arr):
        arr = np.asarray(arr, float)
        ok = (held >= 0) & (held < len(arr))
        if (held >= len(arr)).any():
            msgs.append("The source has fewer points than when it was sliced: slice again")
        out = np.zeros((n,) + arr.shape[1:])
        out[ok] = arr[held[ok]]
        return out

    if obj is None:
        return
    holder, pc = _sample_points(obj)  # noqa: F841 (keeps pc alive)
    if pc is not None:
        for name in need_at:
            v = pointcloud_attribute(pc, name)
            ch["at:" + name] = take(v) if v is not None else np.zeros(n)
        for name in need_vg:
            ch["vg:" + name] = np.zeros(n)
        if need_vg:
            msgs.append("A point cloud has no vertex groups: use 'Attribute' as Where")
        if need_n:
            ch["mesh_normal"] = np.zeros((n, 3))
            msgs.append("A point cloud has no normals: displace along an axis or radially")
    elif obj.type == 'MESH':
        src = SourceMesh(obj, depsgraph(), mm_per_unit(scene))
        try:
            if need_vg:
                for name, arr in src.weights(need_vg).items():
                    ch["vg:" + name] = np.clip(take(arr), 0, 1)
            for name in need_at:
                r = src.attribute(name)
                if r is None or r[0] != "POINT":
                    ch["at:" + name] = np.zeros(n)
                    if r is not None:
                        msgs.append(f"Attribute '{name}': a Point Lattice reads point "
                                    f"attributes only (this one is per {r[0].lower()})")
                    continue
                ch["at:" + name] = take(r[1])
            if need_n:
                ch["mesh_normal"] = take(src.vnormals)
        finally:
            src.free()
    if need_img:
        msgs.append("Image textures need faces with UVs: a Point Lattice cannot use them")
    if msgs:
        state.MESSAGES = [("WARNING", m) for m in dict.fromkeys(msgs)]


def _effect_by_uid(scene, uid):
    for e in scene.gcg.effects:
        if (e.uid or e.name) == uid:
            return e
    return None


def drop_channels(prefix=None):
    if prefix is None:
        state.CHANNELS = {}
    else:
        for k in [k for k in state.CHANNELS if k.startswith(prefix)]:
            del state.CHANNELS[k]


# --------------------------------------------------------------------------
# Effects -> object -> final
# --------------------------------------------------------------------------

def apply_effects(scene):
    if state.BASE is None:
        return None
    _sync_slots(scene.gcg)
    eds = effect_dicts(scene)
    ensure_channels(scene, eds)
    rep = {}
    # openings move dry at travel speed (also after reopening a file)
    state.BASE.meta["travel_speed"] = float(scene.gcg.travel_speed)
    state.RESULT = fx.apply(state.BASE, eds, state.CHANNELS, rep, zhop=scene.gcg.zhop)
    state.SLICE_INFO["moved"] = rep.get("moved", 0.0)
    state.SLICE_INFO["openings"] = {k: rep[k] for k in ("opened_mm", "bridged_mm",
                                                        "support_opened_mm") if k in rep}
    write_object(scene, state.RESULT)
    refresh_final(scene)
    return state.RESULT


def active_mask(scene, sample=True):
    """Weight of the active effect per point (for the Mask colour mode).
    sample=False never reads the source (safe inside a panel's draw)."""
    g = scene.gcg
    if state.BASE is None or not len(g.effects):
        return None
    i = min(max(g.effect_index, 0), len(g.effects) - 1)
    eds = effect_dicts(scene, only_enabled=False)
    e = eds[i]
    if sample:
        ensure_channels(scene, [e])
    elif e["mask"] in ("VGROUP", "ATTRIBUTE"):
        key = ("vg:" if e["mask"] == "VGROUP" else "at:") + e["mask_name"]
        if key not in state.CHANNELS:
            return None
    m = fx.mask(e, state.BASE, state.CHANNELS)
    return np.clip(m, 0, 1)


def _source_key(e):
    """Effects with the same key read the same values (their graphs share an axis)."""
    m = e["mask"]
    if m in ("VGROUP", "ATTRIBUTE"):
        return (m, e["mask_name"])
    if m == "HEIGHT":
        return (m, round(e["z_from"], 4), round(e["z_to"], 4))
    if m == "ATTRACTOR":
        return (m, e.get("attractor"), e["radius"], e["falloff"], e["attractor_3d"])
    if m == "LAYERS":
        return (m, e["layer_from"], e["layer_to"])
    return (m, e["uid"])


def where_graph(scene, index):
    """What the Where graph of effect `index` shows (0.18), or None when its
    values are not sampled yet. Never reads the source (panel draw).
    {values: raw values of the points in scope, lo / hi: the input range
    (the x axis), share: part of the points with weight > 0.01,
    curve: weight (x strength) over 128 steps of lo..hi, bands: material per
    step from every Material effect on the same source (stack order, later
    wins; None = not changed), lines: [(x 0..1, rgba)]}."""
    g = scene.gcg
    if state.BASE is None or not (0 <= index < len(g.effects)):
        return None
    eds = effect_dicts(scene, only_enabled=False)
    e = eds[index]
    if e["mask"] == "ALL":
        return None
    if e["mask"] in ("VGROUP", "ATTRIBUTE"):
        key = ("vg:" if e["mask"] == "VGROUP" else "at:") + e["mask_name"]
        if key not in state.CHANNELS:
            return None
    base, ch = state.BASE, state.CHANNELS
    raw, _t, w, ok = fx.where(e, base, ch)
    lo, hi = fx.source_range(e, base, raw)
    sel = ok & np.isfinite(raw)
    si = base.meta.get("source_index") if base.meta else None
    if si is not None and len(si) == len(raw):
        sel &= np.asarray(si) >= 0
    vals = raw[sel]
    st = float(e["strength"])
    share = float(((w * st) > 0.01)[sel].mean()) if sel.any() else 0.0
    a, b = (lo, hi) if hi > lo else (lo - 0.5, lo + 0.5)
    xs = np.linspace(a, b, 128)
    from ..core.remap import normalise

    def weight(d, x):
        lo_, hi_ = fx.source_range(d, base, raw) if d["mask"] == "ATTRIBUTE" else (0.0, 1.0)
        t = normalise(x, lo_, hi_) if d["mask"] == "ATTRIBUTE" else np.clip(x, 0, 1)
        return fx.shape(d, t) * float(d["strength"])

    out = {"values": vals, "lo": lo, "hi": hi, "share": share, "lines": [],
           "curve": weight(e, xs), "bands": None, "x": xs}
    mats = list(g.materials)
    span = max(b - a, 1e-12)
    if e["type"] == "MATERIAL":
        key = _source_key(e)
        band = [None] * len(xs)
        for d in eds:
            if d["type"] != "MATERIAL" or not d["enabled"] and d is not e:
                continue
            if d.get("slot") not in {m.slot for m in g.materials}:
                continue
            if _source_key(d) != key or d["pattern"] != "CONSTANT":
                continue
            hit = weight(d, xs) >= float(d["threshold"]) - 1e-9
            for k in np.nonzero(hit)[0]:
                band[k] = int(d["material"])
        out["bands"] = band
        for k in range(1, len(xs)):
            if band[k] != band[k - 1]:
                mi = band[k] if band[k] is not None else band[k - 1]
                c = tuple(mats[mi].colour) + (1.0,) if mi is not None and mi < len(mats) \
                    else (0.9, 0.9, 0.9, 1.0)
                out["lines"].append(((k - 0.5) / (len(xs) - 1), c))
    else:
        c = (0.92, 0.92, 0.92, 1.0)
        if e["type"] in ("PAUSE", "OPEN"):
            thr = float(e["threshold"])
            hit = out["curve"] >= thr
            for k in range(1, len(xs)):
                if hit[k] != hit[k - 1]:
                    out["lines"].append(((k - 0.5) / (len(xs) - 1), c))
        else:
            # where the weight starts to rise and where it is full
            cv = out["curve"]
            top = float(cv.max()) if len(cv) else 0.0
            for k in range(1, len(xs)):
                for level in (1e-3, top - 1e-3):
                    if (cv[k - 1] < level) != (cv[k] < level) and 0 < level < top:
                        out["lines"].append(((k - 0.5) / (len(xs) - 1), (0.6, 0.6, 0.62, 1.0)))
    out["span"] = (a, a + span)
    return out


def _collection(scene):
    col = bpy.data.collections.get(COLLECTION)
    if col is None:
        col = bpy.data.collections.new(COLLECTION)
    if col.name not in scene.collection.children:
        try:
            scene.collection.children.link(col)
        except RuntimeError:
            pass
    return col


ATTRS_F = ("gcg_flow", "gcg_speed", "gcg_pause", "gcg_width", "gcg_height", "gcg_overhang",
           "gcg_base_flow", "gcg_base_speed", "gcg_base_pause", "gcg_base_width")
ATTRS_I = ("gcg_layer", "gcg_feature", "gcg_travel", "gcg_base_travel")
ATTRS_V = ("gcg_normal", "gcg_base")


def toolpath_object(scene, create=True):
    g = scene.gcg
    obj = g.toolpath
    if obj is not None and obj.name in bpy.data.objects and obj.type == 'MESH':
        return obj
    obj = bpy.data.objects.get(TOOLPATH_NAME)
    if obj is not None and obj.type == 'MESH':
        g.toolpath = obj
        return obj
    if not create:
        return None
    me = bpy.data.meshes.new(TOOLPATH_NAME)
    obj = bpy.data.objects.new(TOOLPATH_NAME, me)
    obj["gcg_toolpath"] = 1
    _collection(scene).objects.link(obj)
    obj.hide_render = True
    obj.display_type = 'WIRE'
    g.toolpath = obj
    # The overlay draws the path in colour; the plain object would draw it
    # again in black. Eye-hidden objects are still evaluated (checked on
    # Blender 5.2), so modifiers on it keep working while it is hidden.
    try:
        obj.hide_set(True)
    except RuntimeError:
        pass
    return obj


def _set_attr(me, name, kind, values):
    a = me.attributes.get(name)
    want = {"F": "FLOAT", "I": "INT", "V": "FLOAT_VECTOR"}[kind]
    if a is not None and (a.data_type != want or a.domain != 'POINT'):
        me.attributes.remove(a)
        a = None
    if a is None:
        a = me.attributes.new(name, want, 'POINT')
    if kind == "V":
        a.data.foreach_set("vector", np.ascontiguousarray(values, np.float32).ravel())
    elif kind == "I":
        a.data.foreach_set("value", np.ascontiguousarray(values, np.int32).ravel())
    else:
        a.data.foreach_set("value", np.ascontiguousarray(values, np.float32).ravel())


def write_object(scene, tp):
    """Points + edges in print order, every channel as an attribute."""
    obj = toolpath_object(scene)
    me = obj.data
    k = mm_per_unit(scene)
    n = len(tp.pos)
    state.WRITING = True
    try:
        if len(me.vertices) != n or len(me.edges) != max(n - 1, 0):
            me.clear_geometry()
            me.vertices.add(n)
            if n > 1:
                me.edges.add(n - 1)
                e = np.empty((n - 1, 2), np.int32)
                e[:, 0] = np.arange(n - 1)
                e[:, 1] = np.arange(1, n)
                me.edges.foreach_set("vertices", e.ravel())
        me.vertices.foreach_set("co", (tp.pos / k).astype(np.float32).ravel())
        b = state.BASE if state.BASE is not None and len(state.BASE.pos) == n else tp
        _set_attr(me, "gcg_flow", "F", tp.flow)
        _set_attr(me, "gcg_speed", "F", tp.speed)
        _set_attr(me, "gcg_pause", "F", tp.pause)
        _set_attr(me, "gcg_width", "F", tp.width)
        _set_attr(me, "gcg_height", "F", tp.height)
        _set_attr(me, "gcg_layer", "I", tp.layer)
        _set_attr(me, "gcg_feature", "I", tp.feature)
        _set_attr(me, "gcg_travel", "I", tp.travel.astype(np.int32))
        # the sliced travels (Openings add dry moves to the result only)
        _set_attr(me, "gcg_base_travel", "I", b.travel.astype(np.int32))
        _set_attr(me, "gcg_normal", "V", tp.normal)
        _set_attr(me, "gcg_overhang", "F", tp.overhang)
        _set_attr(me, "gcg_base", "V", b.pos / k)
        _set_attr(me, "gcg_base_flow", "F", b.flow)
        _set_attr(me, "gcg_base_speed", "F", b.speed)
        _set_attr(me, "gcg_base_pause", "F", b.pause)
        _set_attr(me, "gcg_base_width", "F", b.width)
        _set_attr(me, "gcg_material", "I", tp.material.astype(np.int32))
        if np.isfinite(tp.fan).any():
            _set_attr(me, "gcg_fan", "F", np.nan_to_num(tp.fan, nan=-1.0))
        elif me.attributes.get("gcg_fan") is not None:
            me.attributes.remove(me.attributes["gcg_fan"])
        si = b.meta.get("source_index")
        if si is not None and len(si) == n:
            # the source point each lattice point stands on (effects read
            # the source's attributes through it, also after reopening)
            _set_attr(me, "gcg_source", "I", si)
        elif me.attributes.get("gcg_source") is not None:
            me.attributes.remove(me.attributes["gcg_source"])
        me.update()
        obj.matrix_world.identity()
        obj["gcg_units_mm"] = k
    finally:
        state.WRITING = False


def _read_attr(me, name, kind, n):
    a = me.attributes.get(name)
    if a is None or a.domain != 'POINT' or len(a.data) != n:
        return None
    if kind == "V":
        buf = np.empty(n * 3, np.float32)
        a.data.foreach_get("vector", buf)
        return buf.reshape(-1, 3).astype(np.float64)
    buf = np.empty(n, np.float32 if a.data_type == "FLOAT" else np.int32)
    try:
        a.data.foreach_get("value", buf)
    except Exception:
        return None
    return buf.astype(np.float64)


def has_modifiers(obj):
    return obj is not None and any(m.show_viewport for m in obj.modifiers)


def refresh_final(scene):
    """FINAL = what the printer gets. With Blender modifiers on the toolpath
    object, its evaluated points (and any gcg_* attributes Geometry Nodes
    changed) are read back; the point count must stay the same."""
    obj = toolpath_object(scene, create=False)
    res = state.RESULT
    if res is None:
        state.FINAL = None
        return None
    k = mm_per_unit(scene)
    moved = obj is not None and not np.allclose(np.array(obj.matrix_world), np.eye(4))
    if obj is None or (not has_modifiers(obj) and not moved):
        state.FINAL = res
    else:
        ev = obj.evaluated_get(depsgraph())
        me = ev.data
        n = len(me.vertices)
        if n != len(res.pos):
            state.MESSAGES = [("ERROR", f"Modifiers on the toolpath changed its point count "
                                        f"({len(res.pos):,} -> {n:,}). Only modifiers that move "
                                        f"points can be used; the result without them is shown.")]
            state.FINAL = res
        else:
            co = np.empty(n * 3, np.float32)
            me.vertices.foreach_get("co", co)
            M = np.array(ev.matrix_world)
            P = (co.reshape(-1, 3).astype(np.float64) @ M[:3, :3].T + M[:3, 3]) * k
            fin = res.copy()
            fin.pos = P
            for name, ch in (("gcg_flow", "flow"), ("gcg_speed", "speed"),
                             ("gcg_pause", "pause"), ("gcg_width", "width")):
                v = _read_attr(me, name, "F", n)
                if v is not None:
                    setattr(fin, ch, v)
            mt = _read_attr(me, "gcg_material", "I", n)      # Geometry Nodes may set it
            if mt is not None:
                fin.material = mt.astype(np.int16)
            fa = _read_attr(me, "gcg_fan", "F", n)
            if fa is not None:
                fin.fan = np.where(fa < 0, np.nan, fa)
            state.FINAL = fin
    update_stats(scene)
    return state.FINAL


def _texture_overhang(scene, s):
    """FINAL.overhang_tex: the overhang the effects added (only when asked
    for, and only when something moved; measured once per FINAL)."""
    fin, base = state.FINAL, state.BASE
    need = (s.get("texture_overhang_slowdown") or scene.gcg.color_by == "OVERHANG")
    if not need or base is None or len(base.pos) != len(fin.pos):
        return
    if getattr(fin, "overhang_tex", None) is not None and len(fin.overhang_tex) == len(fin.pos):
        return
    if fin is base or not np.any(fin.pos != base.pos):
        fin.overhang_tex = np.zeros(len(fin.pos))
        return
    fin.overhang_tex = fx.texture_overhang(base, fin)


def update_stats(scene):
    if state.FINAL is None:
        if state.RESULT is None:
            return
        state.FINAL = state.RESULT
    s = settings(scene)
    _texture_overhang(scene, s)
    state.SEG = gcode.segments(state.FINAL, s)
    state.EST = gcode.estimate(state.FINAL, s, state.SEG)
    g = scene.gcg
    state.PROBLEMS = gcode.check_volume(state.FINAL, g.bed_x, g.bed_y, g.bed_z,
                                        printers.get(g.printer_slug).get("exclude"),
                                        shape="round" if g.bed_shape == "ROUND" else "rect")
    state.MATERIAL_STATS = None
    if s.get("materials"):
        try:
            ms = material_stats(scene, s)
            state.MATERIAL_STATS = ms
            state.PROBLEMS = list(state.PROBLEMS) + ms["reach"]
            # the estimate everyone sees includes the changes and the purge
            est = dict(state.EST)
            est["time_s"] = est["time_s"] + ms["time_s"] + ms.get("tower_s", 0.0)
            est["material_s"] = ms["time_s"] + ms.get("tower_s", 0.0)
            est["purge_g"] = ms["purge_g"]
            used_g = sum(u["g"] for u in ms["used"].values())
            if used_g > 0:
                est["filament_g"] = used_g + ms["purge_g"] + ms.get("tower_g", 0.0)
            state.EST = est
        except Exception as e:          # never let the panel die on it
            import traceback
            traceback.print_exc()
            state.MATERIAL_STATS = {"error": str(e)}
    state.bump()


def material_stats(scene, s):
    """What the Materials panel shows: changes, time, purge, use per
    material, nozzles out of reach, materials that bond poorly."""
    from ..core import materials, toolchange
    g = scene.gcg
    setup, note = material_setup(g)
    tp, mats = materials.prepare(state.FINAL, s)
    seg = gcode.segments(tp, s)
    st = materials.stats(tp, mats, setup, s["flush_volume"], seg, s)
    plan = st.pop("plan", [])
    st["tower_xy"] = None
    if s.get("prime_tower") and plan:
        from ..core import tower as tw
        pr = tp.printing()
        bb = ((float(tp.pos[pr, 0].min()), float(tp.pos[pr, 1].min())),
              (float(tp.pos[pr, 0].max()), float(tp.pos[pr, 1].max())))
        tools = sorted(set(int(mats[j].get("tool", 0)) for j in np.unique(tp.material[pr])))
        areas = [setup["areas"][t] for t in tools if t < len(setup["areas"])]
        centre = s.get("tower_xy") or tw.place(s.get("bed") or (g.bed_x, g.bed_y), bb,
                                               s["tower_size"], areas=areas,
                                               exclude=printers.get(g.printer_slug).get("exclude"))
        st["tower_xy"] = centre
        if centre is None:
            st["setup_problems"] = ["No room for the prime tower beside the print: make it "
                                    "smaller, place it yourself or turn it off"]
        else:
            t_ = tw.PrimeTower(centre, s["tower_size"], s["layer_height"],
                               s.get("first_layer_height", 0.2), s["line_width"],
                               s["tower_prime"], 60.0, s["travel_speed"])
            mm = 0.0
            for k, a, b in plan:
                mv = t_.build(float(tp.pos[k - 1, 2]))
                mm += sum(np.linalg.norm(np.subtract(mv[i][:3], mv[i - 1][:3]))
                          for i in range(1, len(mv)) if mv[i][3])
            area = float(gcode.line_area(s["line_width"], s["layer_height"]))
            st["tower_g"] = mm * area * float(mats[0].get("density", 1.24)) / 1000.0
            st["tower_s"] = mm / 60.0
            st["tower_h"] = t_.top
            st["tower_size"] = s["tower_size"]
    if "setup_problems" not in st or not st["setup_problems"]:
        st["setup_problems"] = materials.setup_problems(mats, setup)
    used = [j for j, u in st["used"].items() if u["mm"] > 0]
    st["reach"] = materials.reach_problems(tp, mats, setup)
    st["adhesion"] = toolchange.adhesion_warnings([mats[j]["type"] for j in used])
    st["source"] = note
    st["kind"] = setup["kind"]
    st["count"] = setup["count"]
    st["names"] = setup["names"]
    st["ordered"] = bool(tp.meta.get("ordered_by_material"))
    st["unused"] = [mats[j]["name"] for j in range(len(mats)) if j not in used]
    return st


def restore_from_object(scene):
    """After opening a file: rebuild BASE/RESULT from the toolpath object."""
    obj = toolpath_object(scene, create=False)
    if obj is None or obj.type != 'MESH':
        return False
    me = obj.data
    n = len(me.vertices)
    if n == 0 or me.attributes.get("gcg_base") is None:
        return False
    k = obj.get("gcg_units_mm", mm_per_unit(scene))
    base = Toolpath(n)
    res = Toolpath(n)
    co = np.empty(n * 3, np.float32)
    me.vertices.foreach_get("co", co)
    res.pos = co.reshape(-1, 3).astype(np.float64) * k
    bp = _read_attr(me, "gcg_base", "V", n)
    base.pos = bp * k if bp is not None else res.pos.copy()
    for name, ch, dst in (("gcg_flow", "flow", res), ("gcg_speed", "speed", res),
                          ("gcg_pause", "pause", res), ("gcg_width", "width", res),
                          ("gcg_base_flow", "flow", base), ("gcg_base_speed", "speed", base),
                          ("gcg_base_pause", "pause", base), ("gcg_base_width", "width", base)):
        v = _read_attr(me, name, "F", n)
        if v is not None:
            setattr(dst, ch, v)
    for name, ch, conv in (("gcg_height", "height", float), ("gcg_layer", "layer", np.int32),
                           ("gcg_feature", "feature", np.int32), ("gcg_overhang", "overhang", float)):
        v = _read_attr(me, name, "F" if ch in ("height", "overhang") else "I", n)
        if v is not None:
            setattr(base, ch, v.astype(conv) if conv is not float else v)
            setattr(res, ch, v.astype(conv) if conv is not float else v)
    tr = _read_attr(me, "gcg_travel", "I", n)
    if tr is not None:
        base.travel = tr.astype(bool)
        res.travel = tr.astype(bool)
    btr = _read_attr(me, "gcg_base_travel", "I", n)     # (0.5+; older files: the same)
    if btr is not None:
        base.travel = btr.astype(bool)
    nr = _read_attr(me, "gcg_normal", "V", n)
    if nr is not None:
        base.normal = nr
        res.normal = nr.copy()
    si = _read_attr(me, "gcg_source", "I", n)
    if si is not None:
        base.meta["source_index"] = si.astype(np.int64)
    mt = _read_attr(me, "gcg_material", "I", n)
    if mt is not None:
        res.material = mt.astype(np.int16)
    fa = _read_attr(me, "gcg_fan", "F", n)
    if fa is not None:
        base.fan = np.where(fa < 0, np.nan, fa)
        res.fan = base.fan.copy()
    state.BASE, state.RESULT = base, res
    state.CHANNELS, state.SAMPLE = {}, None
    refresh_final(scene)
    return True


# --------------------------------------------------------------------------
# Odds and ends
# --------------------------------------------------------------------------

def redraw():
    wm = bpy.context.window_manager
    if wm is None:
        return
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type in ('VIEW_3D', 'PROPERTIES'):
                area.tag_redraw()


def copy_weights_to_toolpath(scene, names):
    """Real vertex groups on the toolpath object (for Blender's own
    modifiers: Displace, Smooth, Geometry Nodes with 'vertex group')."""
    obj = toolpath_object(scene, create=False)
    if obj is None or state.BASE is None:
        return 0
    eds = [{"mask": "VGROUP", "mask_name": n, "type": "FLOW", "pattern": "CONSTANT",
            "direction": "NORMAL", "uid": n} for n in names]
    ensure_channels(scene, eds)
    made = 0
    for n in names:
        w = state.CHANNELS.get("vg:" + n)
        if w is None or len(w) != len(obj.data.vertices):
            continue
        vg = obj.vertex_groups.get(n) or obj.vertex_groups.new(name=n)
        q = np.round(np.clip(w, 0, 1) * 255).astype(np.int32)
        vg.remove(list(range(len(w))))
        for level in np.unique(q):
            if level == 0:
                continue
            idx = np.where(q == level)[0].tolist()
            vg.add(idx, float(level) / 255.0, 'REPLACE')
        made += 1
    return made
