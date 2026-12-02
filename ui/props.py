"""Every setting of the add-on, on the scene (scene.gcg).

Printer, filament and slicing settings are plain properties: changing one
asks for a live update (live.request) instead of doing work in the callback,
so dragging a slider never blocks the UI.
"""

import zlib

import bpy
from bpy.props import (BoolProperty, IntVectorProperty, CollectionProperty, EnumProperty, FloatProperty,
                       FloatVectorProperty, IntProperty, PointerProperty, StringProperty)

from ..core import printers
from . import live

# --------------------------------------------------------------------------
# Printers (dynamic enum, stored as a slug string so saved files survive a
# registry that grows)
# --------------------------------------------------------------------------

_PRINTER_ITEMS = []
_NUM_TO_SLUG = {}


def _num(slug):
    return zlib.crc32(slug.encode()) & 0x7FFFFFFF


def printer_items(self, context):
    if not _PRINTER_ITEMS:
        vendor = None
        for slug in printers.sorted_slugs():
            p = printers.PRINTERS[slug]
            group = "My Printers" if (p.get("user") and not p.get("builtin")) else p["vendor"]
            if group != vendor:
                vendor = group
                _PRINTER_ITEMS.append(("", vendor, ""))
            n = _num(slug)
            _NUM_TO_SLUG[n] = slug
            size = (f"Ø{p['bed'][0]:g} x {p['height']:g} mm, round"
                    if printers.bed_shape(p) == "round" else
                    f"{p['bed'][0]} x {p['bed'][1]} x {p['height']} mm")
            desc = f"{size}, {printers.firmware(p['firmware'])['label']}"
            label = p["label"] + (" (customised)" if p.get("user") and p.get("builtin") else "")
            _PRINTER_ITEMS.append((slug, label, desc, n))
    return _PRINTER_ITEMS


def refresh_printer_items():
    """After the user's printers changed: rebuild the dropdown."""
    _PRINTER_ITEMS.clear()
    _NUM_TO_SLUG.clear()


def _get_printer(self):
    printer_items(self, None)
    return _num(self.printer_slug) if self.printer_slug in printers.PRINTERS else _num("bambu_p1s")


def _set_printer(self, value):
    printer_items(self, None)
    slug = _NUM_TO_SLUG.get(value, "bambu_p1s")
    self.printer_slug = slug
    apply_printer(self, slug)


def apply_printer(g, slug):
    p = printers.get(slug)
    g.bed_x, g.bed_y = float(p["bed"][0]), float(p["bed"][1])
    g.bed_z = float(p["height"])
    g.bed_shape = "ROUND" if printers.bed_shape(p) == "round" else "RECT"
    mode = printers.origin_mode(p)
    g.bed_origin = mode.upper()
    if mode == "custom":
        g.origin_x, g.origin_y = printers.origin_offset(p)
    sync_heaters(g, slug)
    if p.get("nozzle"):
        try:
            g.nozzle_diameter = float(p["nozzle"])
            g.strand_width = round(float(p["nozzle"]), 3)
        except (TypeError, ValueError):
            pass
    g.profile_id = ""
    g.quality_id = ""
    try:
        from . import ams
        ams.load(g)
    except Exception as e:  # never block picking a printer
        print("GCODE_GEN: AMS", e)
    # 0.21: the printer's Standard preset for its nozzle (as Bambu Studio
    # does), not an empty 'Quality...'
    try:
        from ..core import quality
        n, st = quality.standard(quality.presets(p.get("firmware"), _model(g), g.nozzle_diameter),
                                 g.nozzle_diameter)
        if st is not None:
            apply_quality(g, "Q:" + n, st)
    except Exception as e:
        print("GCODE_GEN: quality preset", e)
    # 0.22: the printer's hot end (your preset made for it, else the built-in)
    try:
        from ..core import hotends
        apply_hotend(g, hotends.printer_default(slug))
    except Exception as e:
        print("GCODE_GEN: hot end", e)
    live.request("preview")


def sync_heaters(g, slug, temps=None):
    """The printer's extra heaters on the scene, keeping the temperatures of
    heaters that were already there (by key) unless 'temps' gives new ones."""
    old = {h.key: h.temp for h in g.heaters}
    old.update(temps or {})
    g.heaters.clear()
    for h in printers.get(slug).get("heaters") or []:
        it = g.heaters.add()
        it.key = h.get("key", "heater")
        it.label = h.get("label", it.key)
        it.temp = int(round(float(old.get(it.key, h.get("temp", 0)) or 0)))


def origin_offset(g):
    """Where machine X0 Y0 lies on the scene's bed (mm from its front-left)."""
    if g.bed_origin == "CENTER":
        return (g.bed_x / 2.0, g.bed_y / 2.0)
    if g.bed_origin == "CUSTOM":
        return (g.origin_x, g.origin_y)
    return (0.0, 0.0)


# ---- print profiles (core/profiles.py) ------------------------------------
_PROFILE_ITEMS = []


def profile_items(self, context):
    _PROFILE_ITEMS.clear()
    from ..core import profiles
    _PROFILE_ITEMS.append(("NONE", "Choose a profile...", "Settings for this printer: extruder, "
                                                        "nozzle and material", 0))
    for i, (pid, pr) in enumerate(profiles.for_printer(self.printer_slug)):
        tag = "" if pr.get("builtin") else " (yours)"
        desc = pr.get("source") or "Saved in GCODE_GEN"
        _PROFILE_ITEMS.append((pid, pr["name"] + tag, f"From {desc}", _num(pid)))
    return _PROFILE_ITEMS


def _get_profile(self):
    return _num(self.profile_id) if self.profile_id else 0


def _set_profile(self, value):
    from ..core import profiles
    for pid, pr in profiles.for_printer(self.printer_slug):
        if _num(pid) == value:
            apply_profile(self, pid)
            return
    self.profile_id = ""


# ---- nozzle size and quality preset (0.20, core/quality.py) ----------------
_QUALITY_ITEMS = []
_QUALITY_DATA = {}
_NOZZLE_ITEMS = []


def _model(g):
    from . import ams
    return ams.toolchange_model(g)


def quality_list(g):
    """[(id, name, description, settings or None)]: the presets for this
    printer and nozzle, then the imported / saved profiles."""
    from ..core import profiles, quality
    p = printers.get(g.printer_slug)
    out = []
    for name, st in quality.presets(p.get("firmware"), _model(g), g.nozzle_diameter):
        src = "Bambu Studio" if p.get("firmware") == "bambu" and "mm " not in name[:6] \
            else "GCODE GEN, from the nozzle size"
        out.append(("Q:" + name, name, f"{src}: layer {st['layer_height']:g} mm, "
                    f"first layer {st.get('first_layer_height', 0):g} mm, line "
                    f"{st.get('line_width', 0):g} mm, {st.get('walls', 2)} walls", st))
    for pid, pr in profiles.for_printer(g.printer_slug):
        nd = (pr.get("settings") or {}).get("nozzle_diameter")
        if nd and abs(float(nd) - g.nozzle_diameter) > 1e-6:
            continue
        tag = "" if pr.get("builtin") else " (yours)"
        out.append(("P:" + pid, pr["name"] + tag, f"From {pr.get('source') or 'GCODE GEN'}", None))
    return out


def quality_items(self, context):
    _QUALITY_ITEMS.clear()
    _QUALITY_DATA.clear()
    _QUALITY_ITEMS.append(("NONE", "Quality...", "Pick the settings for this nozzle", 0))
    for qid, name, desc, st in quality_list(self):
        _QUALITY_ITEMS.append((qid, name, desc, _num(qid)))
        _QUALITY_DATA[qid] = st
    return _QUALITY_ITEMS


def _get_quality(self):
    return _num(self.quality_id) if self.quality_id else 0


def _set_quality(self, value):
    for qid, name, _d, st in quality_list(self):
        if _num(qid) == value:
            if qid.startswith("P:"):
                apply_profile(self, qid[2:])
                self.quality_id = qid
            else:
                apply_quality(self, qid, st)
            return


QUALITY_KEYS = ("auto_width", "layer_height", "first_layer_height", "line_width", "walls",
                "top_layers", "bottom_layers", "infill_percent", "speed_outer", "speed_wall",
                "speed_infill", "speed_solid", "speed_first", "speed_support", "travel_speed")


def apply_quality(g, qid, st):
    import json
    live.SUSPEND += 1
    try:
        for k in QUALITY_KEYS:
            if k in st:
                try:
                    setattr(g, k, st[k])
                except (TypeError, ValueError, AttributeError):
                    pass
    finally:
        live.SUSPEND -= 1
    g.quality_id = qid
    g.quality_ref = json.dumps({k: st[k] for k in QUALITY_KEYS if k in st})
    live.request("slice")


def quality_modified(g):
    """The settings were changed after the preset was picked."""
    import json
    if not g.quality_id.startswith("Q:") or not g.quality_ref:
        return False
    try:
        ref = json.loads(g.quality_ref)
    except ValueError:
        return False
    for k, v in ref.items():
        cur = getattr(g, k, None)
        if isinstance(v, bool) or isinstance(cur, bool):
            if bool(cur) != bool(v):
                return True
        elif cur is None or abs(float(cur) - float(v)) > 1e-4:
            return True
    return False


def nozzle_items(self, context):
    from ..core import quality
    p = printers.get(self.printer_slug)
    _NOZZLE_ITEMS.clear()
    for d in quality.sizes(self.printer_slug, p.get("firmware"), _model(self), self.nozzle_diameter):
        _NOZZLE_ITEMS.append((f"{d:g}", f"{d:g} mm", f"A {d:g} mm nozzle", int(round(d * 1000))))
    return _NOZZLE_ITEMS


def _get_nozzle(self):
    return int(round(self.nozzle_diameter * 1000))


def _set_nozzle(self, value):
    """A nozzle size: every nozzle of a Bambu printer (one size for all), the
    single nozzle of others; then that nozzle's Standard preset."""
    from ..core import quality
    d = value / 1000.0
    set_nozzle_size(self, d, None)
    p = printers.get(self.printer_slug)
    n, st = quality.standard(quality.presets(p.get("firmware"), _model(self), d), d)
    if st is not None:
        apply_quality(self, "Q:" + n, st)


def set_nozzle_size(g, d, index, sync=True):
    """index None: all nozzles. sync False: the caller syncs the slots."""
    from . import ams
    ams._LOADING[0] = True
    try:
        for i, nz in enumerate(g.nozzles):
            if index is None or i == index:
                nz.diameter = d
    finally:
        ams._LOADING[0] = False
    if index is None or index == 0 or not len(g.nozzles):
        g.nozzle_diameter = d
    ams.save(g)
    if sync:
        ams.sync(g)


def apply_profile(g, pid):
    """Put a profile's settings on the scene (the order of profiles.KEYS)."""
    from ..core import profiles
    pr = profiles.get(pid)
    if pr is None:
        return False
    st = pr.get("settings") or {}
    for k in profiles.KEYS:
        if k not in st:
            continue
        try:
            setattr(g, k, st[k])
        except (TypeError, ValueError, AttributeError):
            print("GCODE_GEN: profile value not taken", k, st[k])
    sync_heaters(g, g.printer_slug, {k: v for k, v in (pr.get("heaters") or {}).items()})
    if "nozzle_diameter" in st:
        try:
            set_nozzle_size(g, float(st["nozzle_diameter"]), None, sync=False)   # the cards too
        except (TypeError, ValueError):
            pass
    try:
        from . import ams
        ams.from_filament(g)        # the filament values live in the main slot
    except Exception as e:
        print("GCODE_GEN: profile filament", e)
    g.profile_id = pid
    live.request("slice")
    return True


FILAMENTS = {
    # name: (nozzle, nozzle first, bed, bed first, density, fan, max vol mm3/s)
    "PLA": (215, 220, 60, 65, 1.24, 1.0, 21.0),
    "PETG": (240, 245, 75, 75, 1.27, 0.5, 13.0),
    "ABS": (255, 260, 95, 95, 1.04, 0.2, 18.0),
    "ASA": (260, 260, 95, 95, 1.07, 0.3, 18.0),
    "TPU": (225, 225, 40, 40, 1.21, 0.8, 3.6),
    "PA": (275, 280, 90, 90, 1.12, 0.2, 12.0),
    "PVA": (220, 220, 55, 55, 1.23, 0.5, 8.0),
    # not heated: no temperature commands are written; no flow limit
    "CLAY": (0, 0, 0, 0, 1.9, 0.0, 0.0),
    # 0.15, values of BambuStudio's Generic PHA / PLA Wood profiles
    "PHA": (220, 220, 55, 55, 1.24, 1.0, 6.0),
    "PLA-WOOD": (220, 220, 55, 60, 1.21, 1.0, 18.0),
}
FILAMENT_LABELS = {"CLAY": "Clay / Paste", "PLA-WOOD": "Wood-filled PLA"}
# enum values stay fixed (saved files store the number): new types go last
_FIL_NUM = {k: i for i, k in enumerate(("PLA", "PETG", "ABS", "ASA", "TPU", "PA", "PVA", "CLAY"))}
_FIL_NUM.update({"CUSTOM": 8, "PHA": 9, "PLA-WOOD": 10})


def filament_items(custom=True):
    out = [(k, FILAMENT_LABELS.get(k, k), "", _FIL_NUM[k]) for k in FILAMENTS]
    if custom:
        out.append(("CUSTOM", "Custom", "", 8))
    return out


def _upd(kind):
    def f(self, context):
        live.request(kind)
    return f


def _filament_update(self, context):
    v = FILAMENTS.get(self.filament)
    if v:
        (self.nozzle_temp, self.nozzle_temp_first, self.bed_temp, self.bed_temp_first,
         self.filament_density, self.fan_speed, self.max_volumetric) = v
    live.request("stats")


def _nozzle_update(self, context):
    if self.auto_width:
        self.line_width = round(self.nozzle_diameter * 1.125, 3)
        self.layer_height = round(min(self.layer_height, self.nozzle_diameter * 0.75), 3)
    live.request("slice")


def _width_update(self, context):
    live.request("slice")


def layer_count():
    from . import state
    tp = state.FINAL
    if tp is None or not len(tp.pos):
        return 1
    return int(tp.layer.max()) + 1


def _get_scrub(self):
    n = layer_count()
    return min(self.layer_hi, n - 1) / max(n - 1, 1)


def _set_scrub(self, value):
    n = layer_count()
    self.layer_hi = int(round(value * (n - 1)))


SLICE = _upd("slice")


def _source_update(self, context):
    """Picking a model switches GCODE GEN on in the viewport (it starts off,
    so a new Blender file looks as usual), shows all its layers and measures
    it (0.20: the analysis runs by itself)."""
    if self.source is not None and not self.tool_on:
        self.tool_on = True
    self.layer_hi = 100000
    self.layer_lo = 0
    self.layer_progress = 1.0
    live.request("analyze")
    SLICE(self, context)


_TOOL_WAS = {}


def _tool_on_update(self, context):
    """Switched on: the view frames the print volume and sees from 0.1 mm to
    100 m (0.20). Only when it really was off (0.25: Blender runs this on
    every assignment, a slice re-framed the view)."""
    key = self.id_data.name if self.id_data is not None else ""
    was = _TOOL_WAS.get(key, False)
    _TOOL_WAS[key] = bool(self.tool_on)
    if self.tool_on and not was:
        try:
            from . import bridge
            bridge.frame_volume(context)
        except Exception as e:
            print("GCODE_GEN: frame", e)
    live.request("preview")
EFFECTS = _upd("effects")
PREVIEW = _upd("preview")
STATS = _upd("stats")

FEATURE_ITEMS = [
    ("OUTER", "Outer Wall", "", 1), ("INNER", "Inner Walls", "", 2),
    ("SPIRAL", "Spiral", "", 4), ("RING", "Wire Rings", "", 8),
    ("STRUT", "Wire Struts", "", 16), ("CUSTOM", "Custom Path", "", 32),
    ("INFILL", "Infill", "", 64), ("SOLID", "Solid / Skins", "", 128),
]


def _effect_slot_update(self, context):
    _resync(context)
    live.request("effects")


def _resync(context):
    try:
        from . import ams
        ams.sync(context.scene.gcg)
    except Exception as e:  # never block an edit
        print("GCODE_GEN: slots", e)


def _use_ams_update(self, context):
    from . import ams
    if ams._LOADING[0]:
        return
    ams.save(self)
    ams.sync(self)
    live.request("effects")


def _main_slot_update(self, context):
    _resync(context)
    live.request("effects")


class GCG_Effect(bpy.types.PropertyGroup):
    name: StringProperty(default="Effect", update=EFFECTS)
    uid: StringProperty()
    enabled: BoolProperty(default=True, update=EFFECTS)
    type: EnumProperty(name="Effect", update=EFFECTS, items=[
        ("DISPLACE", "Displace", "Move points along a direction (fuzzy skin, textures)", "MOD_DISPLACE", 0),
        ("FLOW", "Flow", "Extrusion multiplier per point", "MOD_FLUIDSIM", 1),
        ("SPEED", "Speed", "Feedrate multiplier per point", "SORTTIME", 2),
        ("PAUSE", "Pause", "Dwell at points where the weight is high", "PAUSE", 3),
        ("ZOFFSET", "Z Offset", "Move points up and down (non-planar)", "EMPTY_SINGLE_ARROW", 4),
        ("WIDTH", "Line Width", "Line width multiplier (extrusion follows)", "ARROW_LEFTRIGHT", 5),
        ("SMOOTH", "Smooth", "Relax the path where weighted", "MOD_SMOOTH", 6),
        ("OPEN", "Openings", "Leave the wall open where the pattern says", "MOD_WIREFRAME", 7),
        ("MATERIAL", "Material", "Print in another material where the weight is high "
                                 "(Slice Settings > Materials)", "MATERIAL", 8),
    ])
    # ---- where ----
    mask: EnumProperty(name="Where", update=EFFECTS, items=[
        ("ALL", "Everywhere", "The whole path", "WORLD", 0),
        ("VGROUP", "Vertex Group", "Weights painted on the source mesh", "GROUP_VERTEX", 1),
        ("ATTRIBUTE", "Attribute", "A point attribute of the model (point cloud, Geometry Nodes "
                                   "points, mesh vertices) or a mesh attribute, in any range",
         "SPREADSHEET", 2),
        ("ATTRACTOR", "Attractor", "Distance to an object", "FORCE_FORCE", 3),
        ("HEIGHT", "Height", "Ramp between two heights", "SORTSIZE", 4),
        ("LAYERS", "Layer Range", "Only some layers", "ALIGN_JUSTIFY", 5),
        ("TEXTURE", "Texture", "A Blender texture at each point", "TEXTURE", 6),
    ])
    mask_name: StringProperty(name="Name", update=EFFECTS)
    # 0.18: an attribute's values in any range -> 0..1
    attr_auto: BoolProperty(name="Auto Range", default=True, update=EFFECTS)
    attr_lo: FloatProperty(name="From", default=0.0, update=EFFECTS)
    attr_hi: FloatProperty(name="To", default=1.0, update=EFFECTS)
    invert: BoolProperty(name="Invert", update=EFFECTS)
    strength: FloatProperty(name="Strength", default=1.0, min=0.0, soft_max=1.0, update=EFFECTS)
    remap_lo: FloatProperty(name="Low", default=0.0, min=0.0, max=1.0, update=EFFECTS,
                            description="Weights at or below this count as 0")
    remap_hi: FloatProperty(name="High", default=1.0, min=0.0, max=1.0, update=EFFECTS,
                            description="Weights at or above this count as 1")
    gamma: FloatProperty(name="Contrast", default=1.0, min=0.05, max=8.0, update=EFFECTS)
    features: EnumProperty(name="Acts On", options={'ENUM_FLAG'}, items=FEATURE_ITEMS,
                           default={"OUTER", "INNER", "SPIRAL", "RING", "STRUT", "CUSTOM"},
                           update=EFFECTS)
    attractor: PointerProperty(name="Attractor", type=bpy.types.Object, update=EFFECTS)
    radius: FloatProperty(name="Radius", default=20.0, min=0.01, update=EFFECTS,
                          description="Reach of the attractor, in millimetres")
    falloff: EnumProperty(name="Falloff", update=EFFECTS, items=[
        ("SMOOTH", "Smooth", ""), ("LINEAR", "Linear", ""), ("SHARP", "Sharp", ""),
        ("CONSTANT", "Constant", "")])
    attractor_3d: BoolProperty(name="3D Distance", default=True, update=EFFECTS)
    z_from: FloatProperty(name="From Z", default=0.0, update=EFFECTS)
    z_to: FloatProperty(name="To Z", default=50.0, update=EFFECTS)
    layer_from: IntProperty(name="From Layer", default=0, min=0, update=EFFECTS)
    layer_to: IntProperty(name="To Layer", default=10000, min=0, update=EFFECTS)
    # ---- what / how ----
    pattern: EnumProperty(name="Pattern", update=EFFECTS, items=[
        ("CONSTANT", "Constant", "The same everywhere (the mask alone shapes it)", "MESH_PLANE", 0),
        ("NOISE", "Fuzzy", "Rough random per point (fuzzy skin)", "RNDCURVE", 1),
        ("SMOOTH_NOISE", "Smooth Noise", "Organic 3D noise", "FORCE_TURBULENCE", 2),
        ("WAVE", "Wave", "Sine along the path or around the object", "IPO_SINE", 3),
        ("ZIGZAG", "Zigzag", "Triangle wave", "IPO_LINEAR", 4),
        ("SQUARE", "Square", "Square wave", "IPO_CONSTANT", 5),
        ("IMAGE", "Image (UV)", "An image mapped by the source mesh's UVs", "IMAGE_DATA", 6),
        ("TEXTURE", "Texture", "A Blender procedural texture at each point", "TEXTURE", 7),
        ("HONEYCOMB", "Honeycomb", "Point-up honeycomb cells on the wall", "MESH_GRID", 8),
    ])
    amount: FloatProperty(name="Amount", default=0.3, update=EFFECTS,
                          description="Distance in mm (Displace/Z), multiplier at full weight (Flow/Speed/Width), or ms (Pause)")
    follow: EnumProperty(name="Inner Walls", update=EFFECTS, default="WALLS", items=[
        ("SKIN", "Stay", "Only what the effect acts on moves; the inner walls keep the "
                         "model's shape and support the skin (the usual fuzzy skin)", "MESH_CIRCLE", 0),
        ("WALLS", "Follow", "Every inner wall moves with the outer wall next to it: all walls "
                            "carry the texture and stay parallel, no lines cross", "MOD_OFFSET", 1),
        ("ALL", "Follow + Infill", "Inner walls follow, and the infill ends that meet them "
                                   "move too", "MOD_SOLIDIFY", 2),
    ], description="What the walls behind the textured skin do")
    direction: EnumProperty(name="Direction", update=EFFECTS, items=[
        ("NORMAL", "Wall Normal", "Out of the wall, horizontal"),
        ("MESH_NORMAL", "Mesh Normal", "The source surface normal (3D)"),
        ("RADIAL", "Radial", "Away from the layer's centre"),
        ("Z", "Z", ""), ("X", "X", ""), ("Y", "Y", "")])
    bias: EnumProperty(name="Side", update=EFFECTS, items=[
        ("BOTH", "In & Out", "Pattern swings both ways"),
        ("OUT", "Out", "Only outwards"), ("IN", "In", "Only inwards")])
    scale: FloatProperty(name="Size", default=1.0, min=0.01, update=EFFECTS,
                         description="Noise cell / wavelength in mm")
    count: IntProperty(name="Waves Around", default=24, min=1, update=EFFECTS)
    wave_along: EnumProperty(name="Along", update=EFFECTS, items=[
        ("PATH", "Path", "Wavelength in mm along the path"),
        ("ANGLE", "Around", "A whole number of waves around the object (ribs line up)")])
    phase: FloatProperty(name="Phase", default=0.0, update=EFFECTS, subtype='ANGLE')
    layer_shift: FloatProperty(name="Shift / Layer", default=0.0, update=EFFECTS, subtype='ANGLE',
                               description="Phase change per layer: twisted ribs, braids")
    layer_mode: EnumProperty(name="Layers", update=EFFECTS, items=[
        ("TWIST", "Shift", "Turn the wave by an angle on every layer"),
        ("ALTERNATE", "Alternate", "Flip the wave every N layers")])
    layer_every: IntProperty(name="Flip Every", default=1, min=1, max=100, update=EFFECTS)
    stitch_lift: FloatProperty(name="Stitch Lift", default=0.0, min=0.0, max=0.45,
                               subtype='FACTOR', update=EFFECTS)
    cell_angle: FloatProperty(name="Cell Slope", default=40.0, min=10.0, max=60.0,
                              update=EFFECTS)
    gap_min: FloatProperty(name="Min Opening", default=1.0, min=0.0, soft_max=10.0,
                           update=EFFECTS)
    line_min: FloatProperty(name="Min Line", default=1.0, min=0.0, soft_max=10.0,
                            update=EFFECTS)
    support_check: BoolProperty(name="Nothing in the Air", default=True, update=EFFECTS)
    bridge_max: FloatProperty(name="Max Bridge", default=5.0, min=0.0, soft_max=30.0,
                              update=EFFECTS)
    seed: IntProperty(name="Seed", default=0, min=0, update=EFFECTS)
    octaves: IntProperty(name="Detail", default=2, min=1, max=6, update=EFFECTS)
    image: PointerProperty(name="Image", type=bpy.types.Image, update=EFFECTS)
    uv_map: StringProperty(name="UV Map", update=EFFECTS)
    texture: PointerProperty(name="Texture", type=bpy.types.Texture, update=EFFECTS)
    tex_scale: FloatProperty(name="Texture Scale", default=0.05, min=1e-5, update=EFFECTS,
                             description="Texture coordinates per millimetre")
    threshold: FloatProperty(name="Threshold", default=0.5, min=0.0, max=1.0, update=EFFECTS)
    amount_lo: FloatProperty(name="At 0", default=1.0, update=EFFECTS)
    dwell_scaled: BoolProperty(name="Scale by Weight", default=False, update=EFFECTS)
    material: IntProperty(name="Material", default=1, min=0, max=63, update=EFFECTS)
    slot: StringProperty(name="Filament", default="", update=_effect_slot_update)
    min_gap: FloatProperty(name="Min Gap", default=5.0, min=0.0, update=EFFECTS,
                           description="Minimum path length between two pauses (mm)")
    confirm: BoolProperty(name="Wait for Confirmation", default=False, update=EFFECTS)
    iterations: IntProperty(name="Iterations", default=4, min=1, max=50, update=EFFECTS)
    show_expanded: BoolProperty(default=True)


def _material_type_update(self, context):
    v = FILAMENTS.get(self.type)
    if v:
        (self.nozzle_temp, self.nozzle_temp_first, self.bed_temp, self.bed_temp_first,
         self.density, _fan, self.max_volumetric) = v
    live.request("stats")


def _material_update(self, context):
    live.request("stats")


def _attr_update(self, context):
    """A path attribute's name (Custom mode builds its path from it)."""
    live.request("slice" if self.mode == "CURVE" else "effects")


def _mode_update(self, context):
    live.request("slice")
    # a mesh's Geometry Nodes points count only in Point Lattice mode
    live.request("analyze")


class GCG_Material(bpy.types.PropertyGroup):
    """One material of a multi-material print (Slice Settings > Materials)."""
    name: StringProperty(name="Name", default="PLA", update=_material_update)
    type: EnumProperty(name="Type", items=filament_items(False), update=_material_type_update)
    colour: FloatVectorProperty(name="Colour", subtype='COLOR', size=3, min=0, max=1,
                                default=(0.91, 0.91, 0.91), update=_material_update)
    nozzle_temp: IntProperty(name="Nozzle °C", default=215, min=0, max=500, update=_material_update)
    nozzle_temp_first: IntProperty(name="First Layer", default=220, min=0, max=500,
                                   update=_material_update)
    bed_temp: IntProperty(name="Bed °C", default=60, min=0, max=150, update=_material_update)
    bed_temp_first: IntProperty(name="First Layer", default=65, min=0, max=150,
                                update=_material_update)
    density: FloatProperty(name="Density", default=1.24, min=0.5, max=3.0, update=_material_update)
    max_volumetric: FloatProperty(name="Max Volumetric", default=21.0, min=0.0, max=200.0,
                                  update=_material_update)
    flow: FloatProperty(name="Flow", default=1.0, min=0.1, max=3.0, update=_material_update)
    tool: IntProperty(name="Nozzle", default=0, min=0, max=15, update=_material_update)
    slot: StringProperty(name="AMS Slot", default="")
    filament_id: StringProperty(name="Preset ID", default="", update=_material_update)


def _slot_changed(self, context):
    from . import ams
    if ams._LOADING[0]:
        return
    g = context.scene.gcg
    ams.save(g)
    ams.sync(g)
    live.request("effects")


def _slot_type_update(self, context):
    from . import ams
    if not ams._LOADING[0]:
        v = FILAMENTS.get(self.type)
        if v:
            ams._LOADING[0] = True
            try:
                (self.nozzle_temp, self.nozzle_temp_first, self.bed_temp, self.bed_temp_first,
                 self.density, self.fan, self.max_volumetric) = v
                self.filament_id = ""
                self.preset = ""
            finally:
                ams._LOADING[0] = False
    _slot_changed(self, context)


def _ams_units_update(self, context):
    from . import ams
    ams.units_changed(self)
    live.request("stats")


def _ams_nozzle_update(self, context):
    from . import ams
    if ams._LOADING[0]:
        return
    ams.save(self)
    ams.sync(self)
    live.request("stats")


class GCG_AmsSlot(bpy.types.PropertyGroup):
    """One slot of an AMS (or the external spool) of the printer: the filament loaded."""
    key: StringProperty(default="A1")
    loaded: BoolProperty(name="Loaded", default=True, update=_slot_changed)
    name: StringProperty(name="Name", default="", update=_slot_changed)
    type: EnumProperty(name="Type", items=filament_items(False), update=_slot_type_update)
    colour: FloatVectorProperty(name="Colour", subtype='COLOR', size=3, min=0, max=1,
                                default=(0.95, 0.95, 0.95), update=_slot_changed)
    nozzle_temp: IntProperty(name="Nozzle °C", default=215, min=0, max=500, update=_slot_changed)
    nozzle_temp_first: IntProperty(name="First Layer", default=220, min=0, max=500,
                                   update=_slot_changed)
    bed_temp: IntProperty(name="Bed °C", default=60, min=0, max=150, update=_slot_changed)
    bed_temp_first: IntProperty(name="First Layer", default=65, min=0, max=150,
                                update=_slot_changed)
    density: FloatProperty(name="Density", default=1.24, min=0.5, max=3.0, update=_slot_changed)
    max_volumetric: FloatProperty(name="Max Volumetric", default=21.0, min=0.0, max=200.0,
                                  update=_slot_changed)
    flow: FloatProperty(name="Flow", default=1.0, min=0.1, max=3.0, update=_slot_changed)
    fan: FloatProperty(name="Fan", default=1.0, min=0.0, max=1.0, subtype='FACTOR',
                       update=_slot_changed)
    fan_first_layer: IntProperty(name="Fan From Layer", default=1, min=0, update=_slot_changed)
    nozzle: IntProperty(name="Feeds Nozzle", default=-1, min=-1, max=15, update=_slot_changed)
    filament_id: StringProperty(name="Preset ID", default="", update=_slot_changed)
    preset: StringProperty(name="Preset", default="")
    show: BoolProperty(name="Show Settings", default=False)


def _nozzle_changed(self, context):
    from . import ams
    if ams._LOADING[0]:
        return
    g = context.scene.gcg
    if ams.shared_size(g):                  # Bambu: one size for every nozzle
        ams._LOADING[0] = True
        try:
            for nz in g.nozzles:
                if abs(nz.diameter - self.diameter) > 1e-9:
                    nz.diameter = self.diameter
        finally:
            ams._LOADING[0] = False
    ams.save(g)
    ams.sync(g)
    live.request("slice")


class GCG_Nozzle(bpy.types.PropertyGroup):
    """One nozzle (extruder) of the printer: its size and kind (0.20)."""
    diameter: FloatProperty(name="Diameter", default=0.4, min=0.1, max=30.0, soft_max=2.0,
                            step=10, precision=2, update=_nozzle_changed)
    volume: EnumProperty(name="Flow", update=_nozzle_changed, items=[
        ("Standard", "Standard", "A standard hot end"),
        ("High Flow", "High Flow", "A high-flow hot end (Bambu Lab: longer melt zone)"),
        ("TPU High Flow", "TPU High Flow", "Bambu Lab's hot end for TPU")])
    hardened: BoolProperty(name="Hardened Steel", default=False, update=_nozzle_changed)


class GCG_ToolDef(bpy.types.PropertyGroup):
    """One nozzle / tool of the printer being edited."""
    name: StringProperty(name="Name", default="T0")
    offset_x: FloatProperty(name="Offset X", default=0.0)
    offset_y: FloatProperty(name="Offset Y", default=0.0)
    reach_from: FloatProperty(name="Reach X from", default=0.0)
    reach_to: FloatProperty(name="to", default=0.0)


class GCG_Heater(bpy.types.PropertyGroup):
    """One extra heater of the printer (chamber, pellet barrel...) with its
    temperature for this print. Which heaters there are comes from the
    printer; the temperatures belong to the print (a profile sets them)."""
    key: StringProperty()
    label: StringProperty()
    temp: IntProperty(name="Temperature", default=0, min=0, max=500, update=STATS)


class GCG_HeaterDef(bpy.types.PropertyGroup):
    """A heater in the printer editor: what it is and its commands."""
    key: StringProperty(name="Key", default="")
    label: StringProperty(name="Name", default="Chamber")
    set_cmd: StringProperty(name="Set", default="M141 S{t}")
    wait_cmd: StringProperty(name="Wait", default="M191 S{t}")


# ---- hot-end shape (0.22, core/hotends.py) --------------------------------
_HOTEND_GUARD = [0]
_HOTEND_ITEMS = []


def hotend_rows(g):
    return [(r.height, r.radius) for r in g.hotend_rows]


def _hotend_rows_update(self, context):
    """A row edited: the shape is now this file's own (unless it still
    matches the preset), the collision check reads the new text."""
    if _HOTEND_GUARD[0]:
        return
    g = context.scene.gcg
    write_hotend(g, hotend_rows(g), keep_id=True)


def write_hotend(g, rows, keep_id=False):
    from ..core import hotends
    _HOTEND_GUARD[0] += 1
    try:
        rows = hotends.clean(rows)
        if [tuple(map(float, r)) for r in hotend_rows(g)] != [tuple(r) for r in rows] \
                and not keep_id:
            g.hotend_rows.clear()
            for h, r in rows:
                it = g.hotend_rows.add()
                it.height, it.radius = h, r
        if keep_id and g.hotend_id != "custom":
            p = hotends.all_presets().get(g.hotend_id)
            if p is None or hotends.clean(p["rows"]) != rows:
                g["hotend_id"] = "custom"
        text = hotends.to_text(rows)
        if text and text != g.nozzle_profile:
            g.nozzle_profile = text
    finally:
        _HOTEND_GUARD[0] -= 1


def hotend_items(self, context):
    from ..core import hotends
    _HOTEND_ITEMS.clear()
    for i, (k, p) in enumerate(hotends.all_presets().items()):
        _HOTEND_ITEMS.append((k, p["label"], p["note"] or p["label"],
                              'CHECKMARK' if p["measured"] else 'BLANK1', _num(k)))
    _HOTEND_ITEMS.append(("custom", "Custom (this file)",
                          "The rows below, not saved as a preset", 'GREASEPENCIL', _num("custom")))
    return _HOTEND_ITEMS


def _get_hotend(self):
    return _num(self.get("hotend_id", "") or "generic")


def _set_hotend(self, value):
    from ..core import hotends
    pid = next((k for k, *_ in hotend_items(self, bpy.context) if _num(k) == value), "generic")
    apply_hotend(self, pid)


def apply_hotend(g, pid):
    from ..core import hotends
    g["hotend_id"] = pid
    if pid == "custom":
        return
    p = hotends.get(pid)
    write_hotend(g, p["rows"])
    g.hotend_measured = p["measured"]


class GCG_HotendRow(bpy.types.PropertyGroup):
    """One height of the hot-end shape: the radius it reaches there."""
    height: FloatProperty(name="Height", default=0.0, min=0.0, max=200.0, precision=2,
                          update=_hotend_rows_update)
    radius: FloatProperty(name="Radius", default=1.0, min=0.0, max=200.0, precision=2,
                          update=_hotend_rows_update)


class GCG_CalibFeedback(bpy.types.PropertyGroup):
    """0.26: how one printed test piece came out (the catalogue window)."""
    n: IntProperty(name="Piece", default=0, min=0)
    rating: EnumProperty(name="Result", items=[
        ("NONE", "", "", 'RADIOBUT_OFF', 0), ("GOOD", "Good", "", 'CHECKMARK', 1),
        ("MID", "In Between", "", 'REMOVE', 2), ("BAD", "Failed", "", 'X', 3)])
    note: StringProperty(name="Note", default="")
    measured: FloatProperty(name="Measured", default=0.0, min=0.0, max=1000.0, precision=2)


class GCG_Settings(bpy.types.PropertyGroup):
    # ---------------------------------------------------------------- printer
    printer_slug: StringProperty(default="bambu_p1s")
    printer: EnumProperty(name="Printer", items=printer_items, get=_get_printer, set=_set_printer)
    bed_x: FloatProperty(name="Bed X", default=256.0, min=1.0, update=STATS, unit='NONE')
    bed_y: FloatProperty(name="Bed Y", default=256.0, min=1.0, update=STATS)
    bed_z: FloatProperty(name="Height", default=250.0, min=1.0, update=STATS)
    nozzle_diameter: FloatProperty(name="Nozzle", default=0.4, min=0.1, max=30.0, soft_max=2.0,
                                   step=10, precision=2, update=_nozzle_update)
    bed_shape: EnumProperty(name="Bed Shape", update=STATS, items=[
        ("RECT", "Rectangle", "", "MESH_PLANE", 0), ("ROUND", "Round", "", "MESH_CIRCLE", 1)])
    bed_origin: EnumProperty(name="Machine Origin", update=STATS, items=[
        ("CORNER", "Front-Left Corner", "", 0), ("CENTER", "Centre", "", 1),
        ("CUSTOM", "Custom", "", 2)])
    origin_x: FloatProperty(name="Origin X", default=0.0, update=STATS)
    origin_y: FloatProperty(name="Origin Y", default=0.0, update=STATS)
    heaters: CollectionProperty(type=GCG_Heater)
    profile_id: StringProperty(default="")
    quality_id: StringProperty(default="")
    quality_ref: StringProperty(default="")
    quality: EnumProperty(name="Quality", items=quality_items, get=_get_quality, set=_set_quality)
    nozzle_choice: EnumProperty(name="Nozzle", items=nozzle_items, get=_get_nozzle,
                                set=_set_nozzle)
    nozzles: CollectionProperty(type=GCG_Nozzle)
    flush_by_colour: BoolProperty(name="By Colour", default=True, update=STATS)
    profile: EnumProperty(name="Profile", items=profile_items, get=_get_profile, set=_set_profile)
    units: EnumProperty(name="Model Units", update=SLICE, items=[
        ("MM", "1 unit = 1 mm", "Blender units are millimetres (recommended)"),
        ("SCENE", "Scene Units", "Follow the scene's unit scale"),
        ("CM", "1 unit = 1 cm", ""), ("M", "1 unit = 1 m", "")])
    # ---------------------------------------------------------------- filament
    filament: EnumProperty(name="Filament", update=_filament_update, items=filament_items())
    filament_diameter: FloatProperty(name="Diameter", default=1.75, min=0.5, max=12.0, soft_max=3.5,
                                     update=STATS)
    filament_density: FloatProperty(name="Density", default=1.24, min=0.5, max=3.0, update=STATS,
                                    description="g/cm³")
    filament_colour: FloatVectorProperty(name="Colour", subtype='COLOR', size=3, min=0, max=1,
                                         default=(0.95, 0.95, 0.95))
    nozzle_temp: IntProperty(name="Nozzle", default=215, min=0, max=500)
    nozzle_temp_first: IntProperty(name="First Layer", default=220, min=0, max=500)
    bed_temp: IntProperty(name="Bed", default=60, min=0, max=150)
    bed_temp_first: IntProperty(name="First Layer", default=65, min=0, max=150)
    fan_speed: FloatProperty(name="Fan", default=1.0, min=0.0, max=1.0, subtype='FACTOR')
    fan_first_layer: IntProperty(name="Fan From Layer", default=1, min=0)
    max_volumetric: FloatProperty(name="Max Flow", default=21.0, min=0.0, update=STATS,
                                  description="Max volumetric speed in mm³/s; faster moves are slowed (0 = off)")
    # ---------------------------------------------------------------- slicing
    source: PointerProperty(name="Model", type=bpy.types.Object, update=_source_update,
                            poll=lambda self, o: o.type in {'MESH', 'CURVE', 'CURVES', 'POINTCLOUD'}
                            and not o.get("gcg_toolpath"))
    toolpath: PointerProperty(name="Toolpath", type=bpy.types.Object)
    mode: EnumProperty(name="Mode", update=_mode_update, items=[
        ("SPIRAL", "Spiral Vase", "One seamless spiral up the outer wall", "MOD_SCREW", 0),
        ("SHELL", "Shell", "Walls only, planar layers", "MOD_SOLIDIFY", 1),
        ("SOLID", "Solid", "Walls, skins and infill", "MESH_CUBE", 2),
        ("WIRE_RINGS", "Wireframe", "Rings joined by struts, or the mesh's edges, printed into the air", "MOD_WIREFRAME", 3),
        ("WIRE_LATTICE", "Point Lattice", "Wireframe through the mesh's vertices (point cloud)", "OUTLINER_DATA_POINTCLOUD", 4),
        ("CURVE", "Custom", "Use a curve / edge chain as the toolpath itself", "CURVE_DATA", 5),
    ])
    layer_height: FloatProperty(name="Layer Height", default=0.2, min=0.02, max=20.0, soft_max=2.0,
                                step=1, precision=3, update=SLICE)
    first_layer_height: FloatProperty(name="First Layer", default=0.25, min=0.05, max=20.0,
                                      soft_max=2.0, step=1, precision=3, update=SLICE)
    auto_width: BoolProperty(name="Width from Nozzle", default=True, update=_nozzle_update)
    line_width: FloatProperty(name="Line Width", default=0.45, min=0.1, max=40.0, soft_max=3.0,
                              step=1, precision=3, update=_width_update)
    point_spacing: FloatProperty(name="Point Spacing", default=0.5, min=0.05, max=50.0, soft_max=10.0,
                                 update=SLICE,
                                 description="Distance between path points: small enough for the "
                                             "finest texture you want (fuzzy skin ~0.3-0.5 mm)")
    walls: IntProperty(name="Walls", default=2, min=1, max=20, update=SLICE)
    wall_order: EnumProperty(name="Wall Order", update=SLICE, items=[
        ("INNER_FIRST", "Inner First", ""), ("OUTER_FIRST", "Outer First", "")])
    top_layers: IntProperty(name="Top Layers", default=4, min=0, max=50, update=SLICE)
    bottom_layers: IntProperty(name="Bottom Layers", default=3, min=0, max=50, update=SLICE)
    infill_percent: FloatProperty(name="Infill", default=15.0, min=0.0, max=100.0,
                                  subtype='PERCENTAGE', precision=0, update=SLICE,
                                  description="Sparse infill density")
    infill_pattern: EnumProperty(name="Pattern", update=SLICE, items=[
        ("RECTILINEAR", "Rectilinear", "Parallel lines, turned 90° every layer (fast)"),
        ("GRID", "Grid", "Both directions every layer (stronger, lines cross)"),
        ("TRIANGLES", "Triangles", "Three directions, 60° apart"),
        ("CUBIC", "Cubic", "Three directions shifting with height: 3D cubes, strong in every direction"),
        ("GYROID", "Gyroid", "Smooth waves, strong and even in every direction"),
        ("CONCENTRIC", "Concentric", "Rings following the outline (flexible parts)"),
        ("LINES", "Lines", "One direction on every layer (fastest, weakest)"),
    ])
    infill_angle: FloatProperty(name="Infill Angle", default=45.0, update=SLICE)
    infill_overlap: FloatProperty(name="Infill Overlap", default=0.15, min=0.0, max=0.5, update=SLICE)
    close_gaps: FloatProperty(name="Close Gaps", default=2.0, min=0.0, max=20.0, update=SLICE,
                              description="Sections a broken (not watertight) mesh leaves open are "
                                          "closed across gaps up to this size (mm)")
    # adhesion
    adhesion: EnumProperty(name="Adhesion", update=SLICE, items=[
        ("NONE", "None", "Nothing around the first layer"),
        ("SKIRT", "Skirt", "Loops around the part, not touching it: primes the nozzle"),
        ("BRIM", "Brim", "Lines around the part, touching it: holds it down"),
        ("BOTH", "Skirt + Brim", "")])
    skirt_loops: IntProperty(name="Skirt Loops", default=2, min=1, max=20, update=SLICE)
    skirt_distance: FloatProperty(name="Skirt Distance", default=4.0, min=0.0, max=200.0, soft_max=50.0,
                                  update=SLICE,
                                  description="Gap between the skirt and the part (or its brim), mm")
    brim_lines: IntProperty(name="Brim Lines", default=8, min=1, max=100, update=SLICE)
    brim_gap: FloatProperty(name="Brim Gap", default=0.0, min=0.0, max=2.0, update=SLICE,
                            description="Gap between brim and part, so it breaks off cleanly (mm)")
    seam: EnumProperty(name="Seam", update=SLICE, items=[
        ("NEAREST", "Aligned", "Each layer starts nearest the previous seam"),
        ("SHORTEST", "Shortest Travel", "Wherever the nozzle arrives (fastest, seams scatter)"),
        ("REAR", "Rear", "At the back (largest Y)"),
        ("SHARPEST", "Sharpest Corner", "Hidden in a concave corner"),
        ("RANDOM", "Random", ""),
        ("OBJECT", "At Object", "Nearest the seam object")])
    seam_object: PointerProperty(name="Seam Object", type=bpy.types.Object, update=SLICE)
    corner_deg: FloatProperty(name="Keep Corners", default=35.0, min=0.0, max=180.0, update=SLICE,
                              description="Corners sharper than this are kept exactly when resampling")
    z_start: FloatProperty(name="Start Height", default=0.0, update=SLICE,
                           description="Raise the whole path (print onto an object); 0 = from the model's base")
    use_z_start: BoolProperty(name="Custom Start Height", default=False, update=SLICE)
    flat_top: BoolProperty(name="Flat Last Round", default=True, update=SLICE)
    taper_end: BoolProperty(name="Taper End", default=True, update=SLICE)
    use_mesh_normals: BoolProperty(name="Sample Mesh", default=True, update=SLICE,
                                   description="Sample vertex groups, attributes and normals from the source mesh onto the path")
    auto_slice: BoolProperty(name="Live Slicing", default=False,
                             description="Re-slice automatically when a slicing setting or the model changes")
    # speeds (mm/s)
    speed_base: FloatProperty(name="Base Speed", default=60.0, min=1.0, update=STATS,
                              description="The speed the Grasshopper/merger format calls 100%")
    speed_outer: FloatProperty(name="Outer Wall", default=40.0, min=1.0, update=SLICE)
    speed_wall: FloatProperty(name="Inner Walls", default=60.0, min=1.0, update=SLICE)
    speed_spiral: FloatProperty(name="Spiral", default=40.0, min=1.0, update=SLICE)
    speed_first: FloatProperty(name="First Layer", default=20.0, min=1.0, update=SLICE)
    speed_solid: FloatProperty(name="Solid", default=60.0, min=1.0, update=SLICE)
    speed_infill: FloatProperty(name="Infill", default=80.0, min=1.0, update=SLICE)
    travel_speed: FloatProperty(name="Travel", default=200.0, min=1.0, update=SLICE)
    use_min_layer_time: BoolProperty(
        name="Min Layer Time", default=False, update=STATS,
        description="Slow down whole layers that print faster than the time below. Off for usual "
                    "FDM printing (every line at its set speed); for liquid, clay or paste printing, "
                    "where a layer must firm up before the next one")
    min_layer_time: FloatProperty(name="Min Layer Time", default=4.0, min=0.0, update=STATS,
                                  description="Slow down layers faster than this (s) so they can firm up")
    min_speed: FloatProperty(name="Min Speed", default=10.0, min=1.0, update=STATS)
    overhang_slowdown: BoolProperty(name="Slow Down Overhangs", default=True, update=STATS,
                                    description="The further a line hangs over the layer below, "
                                                "the slower it prints")
    overhang_speed: FloatProperty(name="Overhang Speed", default=15.0, min=1.0, update=STATS,
                                  description="Speed of a line with nothing below it (mm/s)")
    overhang_threshold: FloatProperty(name="From Overhang", default=0.25, min=0.0, max=0.95,
                                      subtype='FACTOR', update=STATS,
                                      description="Share of the line width in the air where "
                                                  "slowing starts")
    texture_overhang_slowdown: BoolProperty(
        name="Texture Overhangs", default=False, update=STATS,
        description="Measure the overhangs again after the effects (a texture pushed out past "
                    "the layer below makes new ones) and slow those down at a speed of their own")
    texture_overhang_speed: FloatProperty(name="Texture Speed", default=20.0, min=1.0, update=STATS,
                                          description="Speed of a texture line with nothing below "
                                                      "it (mm/s)")
    texture_overhang_threshold: FloatProperty(name="From Overhang", default=0.25, min=0.0, max=0.95,
                                              subtype='FACTOR', update=STATS,
                                              description="Share of the line width in the air where "
                                                          "slowing starts")
    max_speed: FloatProperty(name="Max Speed", default=300.0, min=10.0, update=STATS)
    global_flow: FloatProperty(name="Flow", default=1.0, min=0.05, max=10.0, soft_max=3.0,
                               update=STATS)
    speed_factor: FloatProperty(name="Speed Factor", default=1.0, min=0.05, max=5.0, update=STATS)
    # retraction
    retract_travel: BoolProperty(name="Retract on Travel", default=True, update=STATS)
    retract_length: FloatProperty(name="Length", default=0.8, min=0.0, max=100.0, soft_max=15.0,
                                  update=STATS)
    retract_speed: FloatProperty(name="Speed", default=35.0, min=1.0, update=STATS)
    deretract_speed: FloatProperty(name="Prime Speed", default=30.0, min=1.0, update=STATS)
    retract_min_dist: FloatProperty(name="Min Travel", default=1.5, min=0.0, update=STATS)
    zhop: FloatProperty(name="Z Hop", default=0.4, min=0.0, max=50.0, soft_max=10.0, update=SLICE)
    hop_min: FloatProperty(name="Hop Above", default=2.0, min=0.0, update=SLICE,
                           description="Only travels longer than this lift (mm)")
    pause_retract: BoolProperty(name="Retract on Pauses", default=False, update=STATS)
    pause_retract_length: FloatProperty(name="Length", default=0.4, min=0.0, update=STATS)
    pause_retract_min_ms: FloatProperty(name="From (ms)", default=500.0, min=0.0, update=STATS)
    retract_override: BoolProperty(name="Override Reference Retraction", default=False,
                                   description="In reference mode, use these values instead of the reference's")
    # wire modes
    wire_height: FloatProperty(name="Ring Height", default=5.0, min=0.3, update=SLICE)
    wire_segments: IntProperty(name="Segments", default=48, min=3, max=2000, update=SLICE)
    dwell_ms: FloatProperty(name="Apex Dwell", default=600.0, min=0.0, update=SLICE,
                            description="Pause at every apex while the strand freezes (ms)")
    # 0.25: a strand in the air is about as thick as the nozzle; 0.6 on a 0.4
    # nozzle extruded 2.25x (the strands sagged straight out of the nozzle)
    strand_width: FloatProperty(name="Strand Width", default=0.4, min=0.05, update=SLICE)
    speed_ring: FloatProperty(name="Ring Speed", default=15.0, min=0.5, update=SLICE)
    speed_strut: FloatProperty(name="Strut Speed", default=8.0, min=0.5, update=SLICE)
    ring_flow: FloatProperty(name="Ring Flow", default=1.0, min=0.0, update=SLICE)
    strut_flow: FloatProperty(name="Strut Flow", default=1.0, min=0.0, update=SLICE)
    speed_down: FloatProperty(name="Down Speed", default=8.0, min=0.5, update=SLICE)
    foot_dwell_ms: FloatProperty(name="Foot Dwell", default=0.0, min=0.0, update=SLICE)
    apex_sag: FloatProperty(name="Sag Compensation", default=0.0, min=0.0, max=10.0,
                            subtype='DISTANCE', update=SLICE)
    apex_knot: FloatProperty(name="Apex Knot", default=0.0, min=0.0, max=5.0, update=SLICE)
    wire_structure: EnumProperty(name="Structure", update=SLICE, items=[
        ("RINGS", "Rings", "Contour rings joined by struts", "MESH_CIRCLE", 0),
        ("EDGES", "Mesh Edges", "The model's own edges as strands", "MOD_WIREFRAME", 1)])
    wire_pattern: EnumProperty(name="Pattern", update=SLICE, items=[
        ("VERTICAL", "Verticals", "", 0), ("ZIGZAG", "Zig-Zag", "", 1),
        ("TWISTED", "Twisted", "", 2), ("DIAMOND", "Diamonds", "", 3)])
    strut_twist: FloatProperty(name="Lean", default=3.0, min=-30.0, max=30.0, subtype='DISTANCE',
                               update=SLICE)
    strut_spacing: FloatProperty(name="Strut Spacing", default=0.0, min=0.0, max=200.0,
                                 subtype='DISTANCE', update=SLICE)
    ring_every: IntProperty(name="Rings Every", default=1, min=0, max=50, update=SLICE)
    strut_layout: EnumProperty(name="Struts", update=SLICE, items=[
        ("SPACING", "By Spacing", "", "ARROW_LEFTRIGHT", 0),
        ("COUNT", "Fixed Count", "", "LINENUMBERS_ON", 1)])
    strut_count: IntProperty(name="Struts", default=0, min=0, max=2000, update=SLICE)
    strut_tight: EnumProperty(name="When Too Tight", update=SLICE, items=[
        ("MERGE", "Merge Struts", "", 0), ("SHORTER", "Shorter Rings", "", 1),
        ("KEEP", "Keep", "", 2)])
    use_wire_density: BoolProperty(name="Wire Density", default=False, update=SLICE)
    wire_density_group: StringProperty(name="Vertex Group", default="", update=SLICE)
    wire_rings: BoolProperty(name="Rings", default=True, update=SLICE)
    foot_knot: FloatProperty(name="Foot Knot", default=0.0, min=0.0, max=5.0, update=SLICE)
    knot_sync: BoolProperty(name="Sync Knots", default=False, update=SLICE)
    wire_density_mode: EnumProperty(name="Density", update=SLICE, items=[
        ("BOTH", "Spacing & Height", "", "MOD_LATTICE", 0),
        ("SPACING", "Spacing Only", "", "ARROW_LEFTRIGHT", 1)])
    wire_density_steps: IntProperty(name="Steps", default=2, min=1, max=3, update=SLICE)
    wire_density_close: BoolProperty(name="Closed at Full Weight", default=True, update=SLICE)
    wire_dense_height: FloatProperty(name="Densest Ring Height", default=0.0, min=0.0, max=50.0,
                                     subtype='DISTANCE', update=SLICE)
    wire_base: IntProperty(name="Solid Base", default=0, min=0, max=20, update=SLICE)
    reorder: BoolProperty(name="Sort Rings by Angle", default=False, update=SLICE)
    # 0.21: Zigzag / Spike / Spike Retrace (1, 2, 3) are gone; addon._migrate
    # turns them into Truss. The numbers stay so old files read right.
    wire_mode: EnumProperty(name="Mode", update=SLICE, items=[
        ("TRUSS", "Truss", "V-struts up to the band above and down again, horizontal lines "
                           "where no point above is in reach", "MOD_LATTICE", 0),
        ("LATTICE", "Lattice", "Every line between neighbours, the lowest first", "MESH_GRID", 4),
        ("FLOORS", "Floors", "Per band: the horizontal net first, then the struts up to the "
                             "next band", "ALIGN_JUSTIFY", 5),
        ("PILLARS", "Pillars", "Per band: vertical struts first, then the diagonal braces; "
                               "horizontal lines bridge between the pillar tops", "SNAP_EDGE", 6)])
    lat_classic: BoolProperty(name="2_4 Order", default=False, update=SLICE)
    lat_min_angle: FloatProperty(name="Min Strut Angle", default=30.0, min=0.0, max=89.0,
                                 update=SLICE)
    lat_max_bridge: FloatProperty(name="Max Bridge", default=15.0, min=0.0, max=500.0,
                                  subtype='DISTANCE', update=SLICE)
    lat_max_cant: FloatProperty(name="Max Cantilever", default=5.0, min=0.0, max=200.0,
                                subtype='DISTANCE', update=SLICE)
    lat_chain: IntProperty(name="Max Overhang Chain", default=2, min=0, max=20, update=SLICE)
    lat_unsupported: EnumProperty(name="Unsupported", update=SLICE, items=[
        ("SUPPORT", "Support Struts", "", "MOD_SIMPLEDEFORM", 0),
        ("SKIP", "Skip", "", "X", 1),
        ("ANYWAY", "Print Anyway", "", "ERROR", 2)])
    lat_support_angle: FloatProperty(name="Support Angle", default=30.0, min=0.0, max=80.0,
                                     update=SLICE)
    lat_from_bed: BoolProperty(name="Columns from the Bed", default=True, update=SLICE)
    lat_pillar_angle: FloatProperty(name="Pillar Angle", default=75.0, min=30.0, max=90.0,
                                    update=SLICE)
    # 0.24: printable order (from the first calibration print)
    lat_down_angle: FloatProperty(name="Max Down Angle", default=45.0, min=5.0, max=85.0,
                                  update=SLICE)
    lat_diagonals: EnumProperty(name="Vertical Faces", update=SLICE, items=[
        ("ALT", "Alternating", "", 0), ("SAME", "Same Direction", "", 1)])
    lat_coast: FloatProperty(name="Coast", default=0.0, min=0.0, max=5.0, subtype='DISTANCE',
                             update=SLICE)
    # 0.25: the hot end swept along every line against what is printed
    lat_contact: FloatProperty(name="Max Hot-End Contact", default=0.5, min=0.0, max=20.0,
                               update=SLICE)
    lat_ooze: BoolProperty(name="Retract at Pauses", default=True, update=STATS)
    lat_ooze_length: FloatProperty(name="Length", default=0.4, min=0.0, max=5.0, update=STATS)
    lat_ooze_ms: FloatProperty(name="From (ms)", default=300.0, min=0.0, update=STATS)
    bridge_speed: FloatProperty(name="Bridge Speed", default=6.0, min=0.5, update=SLICE)
    bridge_flow: FloatProperty(name="Bridge Flow", default=1.0, min=0.0, update=SLICE)
    bridge_sag: FloatProperty(name="Bridge Sag Compensation", default=0.0, min=0.0, max=10.0,
                              subtype='DISTANCE', update=SLICE)
    cant_speed: FloatProperty(name="Cantilever Speed", default=4.0, min=0.5, update=SLICE)
    cant_flow: FloatProperty(name="Cantilever Flow", default=1.0, min=0.0, update=SLICE)
    cant_sag: FloatProperty(name="Cantilever Sag Compensation", default=0.5, min=0.0, max=10.0,
                            subtype='DISTANCE', update=SLICE)
    cant_dwell: FloatProperty(name="End Dwell", default=800.0, min=0.0, update=SLICE)
    fan_bridge: FloatProperty(name="Bridge Fan", default=1.0, min=0.0, max=1.0,
                              subtype='FACTOR', update=STATS)
    fan_cant: FloatProperty(name="Cantilever Fan", default=1.0, min=0.0, max=1.0,
                            subtype='FACTOR', update=STATS)
    lat_preview_seed: IntProperty(name="Preview Piece", default=0, min=0)
    calib_spacing: FloatProperty(name="Spacing", default=5.0, min=1.0, max=50.0,
                                 subtype='DISTANCE')
    calib_steps: IntProperty(name="Lengths", default=4, min=1, max=8)   # before 0.27
    # 0.27: the free points per kind (from, to) and the strut towers' height
    calib_bridge_len: IntVectorProperty(name="Bridge Free Points", size=2, default=(1, 4),
                                        min=1, max=10)
    calib_cant_len: IntVectorProperty(name="Cantilever Free Points", size=2, default=(1, 3),
                                      min=1, max=10)
    calib_strut_height: IntProperty(name="Strut Tower Points", default=4, min=2, max=12)
    # 0.22: the catalogue (core/calibration.py)
    calib_x: FloatProperty(name="X", default=5.0, min=0.5, max=50.0, subtype='DISTANCE')
    calib_y: FloatProperty(name="Y", default=5.0, min=0.5, max=50.0, subtype='DISTANCE')
    calib_z: FloatProperty(name="Z", default=3.0, min=0.5, max=50.0, subtype='DISTANCE')
    calib_height: IntProperty(name="Tower Points", default=3, min=2, max=8)
    calib_bridges: BoolProperty(name="Bridges", default=True)
    calib_cants: BoolProperty(name="Cantilevers", default=True)
    calib_struts: BoolProperty(name="Struts", default=True)
    calib_t_dwell: BoolProperty(name="Dwell", default=False)
    calib_dwell: FloatVectorProperty(name="Dwell", size=2, default=(300.0, 1500.0), min=0.0,
                                     max=10000.0)
    calib_dwell_n: IntProperty(name="Steps", default=3, min=1, max=8)
    # 0.26: feedback per printed piece, for the catalogue it was given on
    calib_feedback: CollectionProperty(type=GCG_CalibFeedback)
    calib_fb_sig: StringProperty(name="Feedback For", default="")
    calib_combine: EnumProperty(name="Combine", items=[
        ("ONE", "One at a Time", "", 0), ("ALL", "Every Combination", "", 1)])
    calib_t_speed: BoolProperty(name="Speed", default=True)
    calib_speed: FloatVectorProperty(name="Speed", size=2, default=(3.0, 9.0), min=0.5,
                                     max=200.0)
    calib_speed_n: IntProperty(name="Steps", default=3, min=1, max=8)
    calib_t_sag: BoolProperty(name="Sag", default=False)
    calib_sag: FloatVectorProperty(name="Sag", size=2, default=(0.0, 1.0), min=0.0, max=10.0)
    calib_sag_n: IntProperty(name="Steps", default=3, min=1, max=8)
    calib_t_fan: BoolProperty(name="Fan", default=False)
    calib_fan: FloatVectorProperty(name="Fan", size=2, default=(40.0, 100.0), min=0.0,
                                   max=100.0)
    calib_fan_n: IntProperty(name="Steps", default=2, min=1, max=8)
    calib_t_flow: BoolProperty(name="Flow", default=False)
    calib_flow: FloatVectorProperty(name="Flow", size=2, default=(0.9, 1.2), min=0.1, max=3.0)
    calib_flow_n: IntProperty(name="Steps", default=3, min=1, max=8)
    calib_page: IntProperty(name="Page", default=0, min=0)
    neighbors: IntProperty(name="Neighbours", default=6, min=1, max=26, update=SLICE)
    triangulate: BoolProperty(name="Triangulate", default=True, update=SLICE)
    tol: FloatProperty(name="Grouping Tolerance", default=0.5, min=0.001, update=SLICE)
    clearance: FloatProperty(name="Clearance", default=5.0, min=0.0, update=SLICE)
    nozzle_profile: StringProperty(name="Hot-End Profile", default="0, 0.5, 2, 3, 5, 6, 15, 12, 25, 18",
                                   update=SLICE,
                                   description="Pairs of height above the tip, radius (mm). MEASURE YOURS")
    # 0.22: the shape as a preset and a table (core/hotends.py)
    hotend: EnumProperty(name="Hot End", items=hotend_items, get=_get_hotend, set=_set_hotend,
                         update=SLICE)
    hotend_id: StringProperty(default="")
    hotend_rows: CollectionProperty(type=GCG_HotendRow)
    hotend_measured: BoolProperty(name="Measured", default=False, update=SLICE)
    hotend_new_name: StringProperty(name="Name", default="My hot end")
    hotend_for_printer: BoolProperty(name="Use for This Printer", default=True)
    check_collisions: BoolProperty(name="Collision Check", default=True, update=SLICE)
    # adaptive layer height (Spiral / Shell / Solid)
    adaptive: BoolProperty(name="Adaptive Layers", default=False, update=SLICE)
    adaptive_mode: EnumProperty(name="Adapt", update=SLICE, items=[
        ("REGION", "Where Needed", "", "MOD_LATTICE", 0),
        ("WHOLE", "Whole Layers", "", "ALIGN_JUSTIFY", 1)])
    adaptive_min: FloatProperty(name="Min Layer Height", default=0.08, min=0.01, max=10.0,
                                step=1, precision=3, update=SLICE)
    adaptive_step: FloatProperty(name="Max Step", default=40.0, min=5.0, max=150.0,
                                 subtype='PERCENTAGE', update=SLICE)
    adaptive_smooth: FloatProperty(name="Smoothness", default=25.0, min=2.0, max=100.0,
                                   subtype='PERCENTAGE', update=SLICE)
    adaptive_blend: FloatProperty(name="Blend", default=2.0, min=0.0, max=50.0,
                                  subtype='DISTANCE', update=SLICE)
    # mixed: wireframe with shell areas
    use_mix: BoolProperty(name="Shell Areas", default=False, update=SLICE)
    mix_group: StringProperty(name="Vertex Group", default="", update=SLICE)
    mix_walls: IntProperty(name="Shell Walls", default=2, min=1, max=10, update=SLICE)
    mix_blend: FloatProperty(name="Blend", default=20.0, min=0.0, max=200.0, subtype='DISTANCE',
                             update=SLICE)
    # support (Shell / Solid)
    support: BoolProperty(name="Support", default=False, update=SLICE)
    support_type: EnumProperty(name="Type", update=SLICE, items=[
        ("NORMAL", "Normal", "Straight columns of lines", "MOD_BUILD", 0),
        ("TREE", "Tree", "Branches that merge into trunks", "OUTLINER_DATA_LIGHTPROBE", 1)])
    support_angle: FloatProperty(name="Overhang Angle", default=50.0, min=0.0, max=89.0,
                                 update=SLICE)
    support_bed_only: BoolProperty(name="On Bed Only", default=False, update=SLICE)
    support_z_gap: IntProperty(name="Top Gap", default=1, min=0, max=5, update=SLICE)
    support_xy_gap: FloatProperty(name="Side Gap", default=0.8, min=0.0, max=5.0, update=SLICE)
    support_percent: FloatProperty(name="Density", default=15.0, min=2.0, max=100.0,
                                   subtype='PERCENTAGE', precision=0, update=SLICE)
    support_pattern: EnumProperty(name="Pattern", update=SLICE, items=[
        ("CROSS", "Crossed", "Lines turned 90° on every layer"),
        ("LINES", "Lines", "Lines in one direction on every layer")])
    support_walls: IntProperty(name="Walls", default=0, min=0, max=3, update=SLICE)
    support_interface: IntProperty(name="Interface Layers", default=2, min=0, max=10, update=SLICE)
    support_interface_percent: FloatProperty(name="Interface Density", default=80.0, min=10.0,
                                             max=100.0, subtype='PERCENTAGE', precision=0,
                                             update=SLICE)
    speed_support: FloatProperty(name="Support", default=50.0, min=1.0, update=SLICE)
    tree_angle: FloatProperty(name="Branch Angle", default=40.0, min=0.0, max=75.0, update=SLICE)
    tree_tip: FloatProperty(name="Tip Diameter", default=1.6, min=0.4, max=10.0, update=SLICE)
    tree_growth: FloatProperty(name="Thickening", default=4.0, min=0.0, max=30.0, update=SLICE)
    tree_max: FloatProperty(name="Max Diameter", default=8.0, min=1.0, max=50.0, update=SLICE)
    tree_spacing: FloatProperty(name="Tip Spacing", default=5.0, min=1.0, max=30.0, update=SLICE)
    # authored path attributes (CURVE mode)
    attr_flow: StringProperty(name="Flow Attribute", default="flow", update=_attr_update)
    attr_speed: StringProperty(name="Speed Attribute", default="speed", update=_attr_update)
    attr_pause: StringProperty(name="Pause Attribute", default="pause", update=_attr_update)
    attr_travel: StringProperty(name="Travel Attribute", default="travel", update=SLICE)
    # Point Lattice values per point (0.22): read at slicing, by name
    lat_attr_speed: StringProperty(name="Speed (mm/s)", default="lat_speed", update=SLICE)
    lat_attr_flow: StringProperty(name="Flow (x)", default="lat_flow", update=SLICE)
    lat_attr_sag: StringProperty(name="Sag (mm)", default="lat_sag", update=SLICE)
    lat_attr_fan: StringProperty(name="Fan (0-1)", default="lat_fan", update=SLICE)
    # 0.26: values per point only when switched on
    lat_use_attrs: BoolProperty(name="Values per Point", default=False, update=SLICE)
    lat_attr_dwell: StringProperty(name="Dwell (ms)", default="lat_dwell", update=SLICE)
    curve_speed_is_factor: BoolProperty(name="Speed Is Multiplier", default=True, update=SLICE)
    # ---------------------------------------------------------------- materials (0.15)
    use_materials: BoolProperty(name="Several Materials", default=False, update=EFFECTS)
    materials: CollectionProperty(type=GCG_Material)
    material_index: IntProperty(default=0)
    attr_material: StringProperty(name="Material Attribute", default="material",
                                  update=_attr_update)
    # the printer's AMS (0.17, ui/ams.py): stored with the printer
    ams_units: IntProperty(name="AMS Units", default=1, min=0, max=4, update=_ams_units_update)
    ams_nozzle: IntVectorProperty(name="Feeds Nozzle", size=4, default=(0, 1, 0, 1), min=0,
                                  max=1, update=_ams_nozzle_update)
    ams_slots: CollectionProperty(type=GCG_AmsSlot)
    filament_slot: StringProperty(name="AMS Slot", default="")
    filament_id: StringProperty(name="Preset ID", default="", update=STATS)
    material_order: EnumProperty(name="Order", update=STATS, items=[
        ("LAYER", "Per Layer", "Every layer prints material by material, the loaded one first: "
                               "the fewest changes (Shell and Solid)", "SORTSIZE", 0),
        ("PATH", "Along the Path", "Changes where the material changes along the path, the "
                                   "order stays as sliced (always so for wireframes and "
                                   "lattices: their order is structural)", "CURVE_PATH", 1)])
    material_merge: FloatProperty(name="Merge Islands", default=0.0, min=0.0, soft_max=50.0,
                                  update=STATS)
    flush_volume: FloatProperty(name="Purge Volume", default=300.0, min=0.0, soft_max=1000.0,
                                update=STATS)
    support_material: IntProperty(name="Support Material", default=-1, min=-1, max=63,
                                  update=STATS)
    # 0.19: the filaments are the slots (ui/ams.py)
    use_ams: BoolProperty(name="AMS", default=False, update=_use_ams_update)
    main_slot: StringProperty(name="Main Filament", default="", update=_main_slot_update)
    support_slot: StringProperty(name="Support Filament", default="", update=_main_slot_update)
    slots_migrated: BoolProperty(default=False)
    idle_temps: BoolProperty(name="Cool Idle Nozzles", default=True, update=STATS)
    prime_tower: BoolProperty(name="Prime Tower", default=False, update=STATS)
    tower_size: FloatProperty(name="Size", default=20.0, min=8.0, max=80.0, update=STATS)
    tower_prime: FloatProperty(name="Prime Volume", default=30.0, min=0.0, max=500.0,
                               update=STATS)
    tower_auto: BoolProperty(name="Place Automatically", default=True, update=STATS)
    tower_x: FloatProperty(name="X", default=20.0, update=STATS)
    tower_y: FloatProperty(name="Y", default=20.0, update=STATS)
    # ---------------------------------------------------------------- effects
    effects: CollectionProperty(type=GCG_Effect)
    effect_index: IntProperty(default=0)
    effects_live: BoolProperty(name="Live", default=True)
    # ---------------------------------------------------------------- preview
    color_by: EnumProperty(name="Colour", update=STATS, items=[
        ("FEATURE", "Feature", "", "NODE_MATERIAL", 0),
        ("SPEED", "Speed", "", "SORTTIME", 1),
        ("FLOW", "Flow", "", "MOD_FLUIDSIM", 2),
        ("VOLUMETRIC", "Volumetric", "mm³/s", "MOD_OCEAN", 3),
        ("WIDTH", "Width", "", "ARROW_LEFTRIGHT", 4),
        ("HEIGHT", "Height (Z)", "", "SORTSIZE", 5),
        ("LAYER_TIME", "Layer Time", "", "TIME", 6),
        ("DISPLACE", "Displacement", "", "MOD_DISPLACE", 7),
        ("MASK", "Effect Mask", "Weight of the active effect", "MOD_MASK", 8),
        ("OVERHANG", "Overhang", "How much of each line hangs over the layer below", "MOD_SOLIDIFY", 9),
        ("MATERIAL", "Material", "Which material each line prints in", "MATERIAL", 10),
    ])
    display: EnumProperty(name="Display", update=PREVIEW, items=[
        ("EXTRUSION", "Extrusions", "Lines as wide and tall as they print (like a slicer)", "MESH_CYLINDER", 0),
        ("LINES", "Lines", "Thin lines (fastest, for huge paths)", "IPO_LINEAR", 1),
    ])
    layer_lo: IntProperty(name="From", default=0, min=0, update=PREVIEW)
    layer_hi: IntProperty(name="Layer", default=100000, min=0, update=PREVIEW,
                          description="The top layer shown (scroll through the print)")
    layer_scrub: FloatProperty(name="Layer", min=0.0, max=1.0, subtype='FACTOR',
                               get=_get_scrub, set=_set_scrub,
                               description="Drag to scroll through the layers")
    layer_only: BoolProperty(name="Only This Layer", default=False, update=PREVIEW,
                             description="Show just the current layer")
    layer_progress: FloatProperty(name="Move", default=1.0, min=0.0, max=1.0,
                                  subtype='FACTOR', update=PREVIEW,
                                  description="Follow the nozzle through the current layer")
    play_speed: FloatProperty(name="Speed", default=20.0, min=0.1, max=1000.0,
                              description="Playback speed (x real time)")
    tool_on: BoolProperty(name="GCODE GEN in the Viewport", default=False, update=_tool_on_update,
                          description="Show GCODE GEN in the viewport (print volume, toolpath, "
                                      "controls). Off: the viewport is left alone")
    show_hud: BoolProperty(name="Viewport Controls", default=True, update=PREVIEW,
                           description="The slice button and the layer bar in the viewport")
    show_overlay: BoolProperty(name="Show Toolpath", default=True, update=PREVIEW)
    show_overhang_mesh: BoolProperty(name="Show Overhangs on Model", default=False, update=PREVIEW,
                                     description="Colour the model's faces by how far they overhang")
    show_travel: BoolProperty(name="Travel", default=False, update=PREVIEW)
    show_bed: BoolProperty(name="Print Volume", default=True, update=PREVIEW)
    show_markers: BoolProperty(name="Pauses", default=True, update=PREVIEW)
    show_collisions: BoolProperty(name="Collisions", default=True, update=PREVIEW)
    show_legend: BoolProperty(name="Legend", default=True, update=PREVIEW)
    line_px: FloatProperty(name="Line Width", default=2.0, min=0.5, max=10.0, update=PREVIEW)
    dim_lower: BoolProperty(name="Dim Lower Layers", default=False, update=PREVIEW)
    on_top: BoolProperty(name="Draw on Top", default=False, update=PREVIEW,
                         description="Draw the toolpath through the model")
    # ---------------------------------------------------------------- export
    export_mode: EnumProperty(name="Export", items=[
        ("STANDALONE", "Standalone", "Complete G-code written by GCODE_GEN", "FILE_BLANK", 0),
        ("REFERENCE", "Reference File", "Merged into a sliced reference (keeps the printer's own "
                                        "start/end and calibration; best for Bambu)", "LINKED", 1),
        ("GEOMETRY", "Geometry Only", "The ;GH geometry file for the external merger", "FILE_SCRIPT", 2),
    ])
    gcode_3mf: BoolProperty(name=".gcode.3mf", default=True,
                            description="Bambu printers: pack the G-code as a plate sliced 3MF")
    output_dir: StringProperty(name="Folder", subtype='DIR_PATH', default="")
    file_name: StringProperty(name="Name", default="")
    reference_path: StringProperty(name="Reference", subtype='FILE_PATH', default="")
    reference_info: StringProperty(default="")
    bed_leveling: BoolProperty(name="Bed Leveling", default=True)
    purge: BoolProperty(name="Purge Line", default=True)
    origin_object: PointerProperty(name="0-Point", type=bpy.types.Object,
                                   description="Drive here after the start sequence and wait, to place an object to print onto")
    use_origin: BoolProperty(name="Print onto an Object (0-Point)", default=False)
    origin_confirm: BoolProperty(name="Wait for Confirmation", default=True)
    origin_pause_ms: FloatProperty(name="Pause (ms)", default=5000.0, min=0.0)
    pause_gcode: StringProperty(name="Pause Command", default="",
                                description="Override the confirmation pause command (empty = printer default)")
    start_text: PointerProperty(name="Start G-code", type=bpy.types.Text)
    end_text: PointerProperty(name="End G-code", type=bpy.types.Text)
    allow_outside: BoolProperty(name="Allow Outside Volume", default=False)
    last_export: StringProperty(default="")
    report_on_export: BoolProperty(name="Print Report with Every Export", default=True)


def _toolchange():
    from ..core import toolchange
    return toolchange


class GCG_PrinterEdit(bpy.types.PropertyGroup):
    """The printer being edited in the printer dialog (window manager, not
    saved in the .blend: printers live in their own file)."""
    slug: StringProperty()
    is_new: BoolProperty()
    label: StringProperty(name="Name", default="My Printer")
    vendor: StringProperty(name="Maker", default="My Printers")
    bed_x: FloatProperty(name="X", default=220.0, min=10.0, max=2000.0)
    bed_y: FloatProperty(name="Y", default=220.0, min=10.0, max=2000.0)
    height: FloatProperty(name="Z", default=250.0, min=10.0, max=2000.0)
    nozzle: FloatProperty(name="Nozzle", default=0.4, min=0.1, max=30.0, soft_max=2.0, precision=2)
    shape: EnumProperty(name="Bed Shape", items=[
        ("RECT", "Rectangle", "", "MESH_PLANE", 0), ("ROUND", "Round", "", "MESH_CIRCLE", 1)])
    origin: EnumProperty(name="Machine Origin", items=[
        ("CORNER", "Front-Left Corner", "", 0), ("CENTER", "Centre", "", 1),
        ("CUSTOM", "Custom", "", 2)])
    origin_x: FloatProperty(name="Origin X", default=0.0)
    origin_y: FloatProperty(name="Origin Y", default=0.0)
    prime: EnumProperty(name="Prime", items=[(k, v, "") for k, v in printers.PRIMES])
    leveling: EnumProperty(name="Bed Leveling", items=[
        ("FIRMWARE", "Firmware Default", ""), ("NONE", "None", ""), ("CUSTOM", "Custom", "")])
    leveling_cmd: StringProperty(name="Command", default="G29")
    progress: BoolProperty(name="Progress (M73)", default=True)
    heaters: CollectionProperty(type=GCG_HeaterDef)
    firmware: EnumProperty(name="Firmware", items=[(k, v, "") for k, v in printers.FIRMWARES])
    model_id: StringProperty(name="Bambu Model ID",
                             description="printer_model_id for .gcode.3mf (Bambu only, e.g. C12)")
    use_exclude: BoolProperty(name="No-Print Corner",
                              description="A rectangle on the bed that must stay free (purge / cutter)")
    ex_x0: FloatProperty(name="X from", default=0.0)
    ex_y0: FloatProperty(name="Y from", default=0.0)
    ex_x1: FloatProperty(name="X to", default=18.0)
    ex_y1: FloatProperty(name="Y to", default=28.0)
    start_text: PointerProperty(name="Start G-code", type=bpy.types.Text)
    end_text: PointerProperty(name="End G-code", type=bpy.types.Text)
    start_source: StringProperty(default="")
    temp_nozzle: FloatProperty(default=0.0)
    temp_bed: FloatProperty(default=0.0)
    pause_gcode: StringProperty(name="Pause Command", default="",
                                description="Empty = the firmware's default (M400 U1, M601, PAUSE...)")
    # nozzles and material changes (0.15, core.toolchange)
    tools_kind: EnumProperty(name="Nozzles", items=[
        (k, label, desc, i) for i, (k, label, desc) in enumerate(_toolchange().KINDS)])
    tools: CollectionProperty(type=GCG_ToolDef)
    tools_source: StringProperty(default="generic")
    tools_style: StringProperty(default="tcode")
    tools_profile: StringProperty(name="Slicer Profile", default="")
    change_text: PointerProperty(name="Change G-code", type=bpy.types.Text)
    filament_changer: BoolProperty(name="Filament Changer per Nozzle", default=False)
    idle: EnumProperty(name="Idle Nozzles", items=[
        (k, label, desc, i) for i, (k, label, desc) in enumerate(_toolchange().IDLE)])
    idle_lift: FloatProperty(name="Lifted by", default=0.0, min=0.0, max=50.0)
    switch_time: FloatProperty(name="Switch Time", default=10.0, min=0.0, max=600.0)
    change_time: FloatProperty(name="Change Time", default=60.0, min=0.0, max=1200.0)
    apply_offsets: BoolProperty(name="Apply Offsets", default=False)
    purge_x: FloatProperty(name="Purge X", default=5.0)
    purge_y: FloatProperty(name="Purge Y", default=5.0)
    standby_delta: FloatProperty(name="Standby", default=0.0, min=-300.0, max=0.0)


CLASSES = (GCG_Nozzle, GCG_Material, GCG_AmsSlot, GCG_ToolDef, GCG_Effect, GCG_Heater, GCG_HeaterDef,
           GCG_HotendRow, GCG_CalibFeedback, GCG_Settings,
           GCG_PrinterEdit)


def register():
    from . import tips
    tips.apply(CLASSES)
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.gcg = PointerProperty(type=GCG_Settings)
    bpy.types.WindowManager.gcg_printer = PointerProperty(type=GCG_PrinterEdit)


def unregister():
    del bpy.types.WindowManager.gcg_printer
    del bpy.types.Scene.gcg
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
