"""The AMS of each printer (0.17): what is loaded in which slot.

The slots belong to the PRINTER (stored with it in the user's printer file,
core.printers.set_ams), so a second printer of the same model (Duplicate)
has its own. The scene holds a working copy (scene.gcg.ams_slots), loaded
when the printer is picked and saved back on every change.

How a Bambu Lab printer picks a slot: a .gcode.3mf names its filaments
(type, colour and Bambu's preset id, e.g. GFA00 = Bambu PLA Basic), never a
slot. When the file is sent (Bambu Studio, Handy, or started on the printer)
each filament is mapped to a slot: automatically to the slot with the same
preset id and colour (the AMS reads both from a Bambu spool's tag; other
spools from what was entered on the printer), and the mapping can be changed
in that dialog. GCODE GEN writes exactly the slot's type, colour and preset
id, so the automatic mapping lands on that slot.
"""

import bpy

from ..core import printers

UNITS = "ABCD"
_LOADING = [False]
FIELDS = ("loaded", "name", "type", "colour", "nozzle_temp", "nozzle_temp_first", "bed_temp",
          "bed_temp_first", "density", "max_volumetric", "flow", "filament_id", "preset")
PALETTE = ((0.95, 0.95, 0.95), (0.10, 0.10, 0.10), (0.85, 0.20, 0.20), (0.20, 0.45, 0.85),
           (0.95, 0.80, 0.15), (0.20, 0.65, 0.30), (0.95, 0.50, 0.10), (0.55, 0.30, 0.70))

# Bambu Studio's filament types -> GCODE GEN's material types
_TYPE = {"PLA": "PLA", "PETG": "PETG", "PET": "PETG", "PCTG": "PETG", "ABS": "ABS",
         "ASA": "ASA", "TPU": "TPU", "PVA": "PVA", "BVOH": "PVA", "PHA": "PHA",
         "PA": "PA", "PAHT": "PA", "PA6": "PA", "PA12": "PA", "PPA": "PA"}


def our_type(bambu_type, name=""):
    t = (bambu_type or "PLA").upper()
    if "WOOD" in (name or "").upper():
        return "PLA-WOOD"
    if t in _TYPE:
        return _TYPE[t]
    head = t.split("-")[0]
    return _TYPE.get(head, "PLA")


def keys(units, nozzles):
    """Slot names: A1..A4, B1.. per unit, then the external spool(s)."""
    out = [f"{UNITS[u]}{k + 1}" for u in range(max(0, min(units, 4))) for k in range(4)]
    out += ["EXT"] if nozzles < 2 else ["EXT-L", "EXT-R"]
    return out


def nozzle_count(g):
    return int(printers.tool_setup(g.printer_slug).get("count", 1))


def default_units(slug):
    st = printers.tool_setup(slug)
    return 1 if (st["kind"] == "filament" or st.get("filament_changer")) else 0


def slot_nozzle(g, key):
    """The nozzle a slot feeds (two-nozzle printers: by its unit)."""
    if nozzle_count(g) < 2:
        return 0
    if key.startswith("EXT"):
        return 1 if key.endswith("R") else 0
    u = UNITS.index(key[0])
    return int(g.ams_nozzle[u]) if u < len(g.ams_nozzle) else 0


def _defaults(s, i):
    from . import props
    s.loaded = True
    s.type = "PLA"
    v = props.FILAMENTS["PLA"]
    (s.nozzle_temp, s.nozzle_temp_first, s.bed_temp, s.bed_temp_first, s.density, _f,
     s.max_volumetric) = v
    s.colour = PALETTE[i % len(PALETTE)]
    s.name = ""
    s.flow = 1.0
    s.filament_id = ""
    s.preset = ""


def load(g):
    """The printer's stored AMS into the scene (or a fresh one)."""
    slug = g.printer_slug
    data = printers.get(slug).get("ams") or {}
    _LOADING[0] = True
    try:
        g.ams_units = int(data.get("units", default_units(slug)))
        noz = list(data.get("nozzle") or [0, 1, 0, 1])
        g.ams_nozzle = [int(noz[i]) if i < len(noz) else 0 for i in range(4)]
        _rebuild(g, data.get("slots") or {})
    finally:
        _LOADING[0] = False


def _rebuild(g, stored):
    """Slots for the current unit count, keeping what is known by name."""
    old = {s.key: {f: _get(s, f) for f in FIELDS} for s in g.ams_slots}
    old.update(stored)
    g.ams_slots.clear()
    for i, k in enumerate(keys(g.ams_units, nozzle_count(g))):
        s = g.ams_slots.add()
        s.key = k
        _defaults(s, i)
        for f, v in (old.get(k) or {}).items():
            if f in FIELDS:
                try:
                    setattr(s, f, v)
                except (TypeError, ValueError, AttributeError):
                    pass


def _get(s, f):
    v = getattr(s, f)
    return tuple(v) if f == "colour" else v


def save(g):
    if _LOADING[0]:
        return
    data = {"units": int(g.ams_units), "nozzle": [int(x) for x in g.ams_nozzle],
            "slots": {s.key: {f: _get(s, f) for f in FIELDS} for s in g.ams_slots}}
    try:
        printers.set_ams(g.printer_slug, data)
    except Exception as e:   # no user folder (tests without one): keep the scene copy
        print("GCODE_GEN: AMS not saved:", e)


def units_changed(g):
    if _LOADING[0]:
        return
    _LOADING[0] = True
    try:
        _rebuild(g, {})
    finally:
        _LOADING[0] = False
    save(g)


def find(g, key):
    for s in g.ams_slots:
        if s.key == key:
            return s
    return None


def label(s):
    what = s.name or s.preset or s.type
    return f"{s.key}  {what}" if s.loaded else f"{s.key}  (empty)"


def short(s):
    """A few letters for the slot table: the type (PLA, PETG-CF...)."""
    return (s.type or s.name or "?").replace("_", "-")[:6]


def filament_id(g, s):
    """The slot's Bambu preset id, or the generic one of its type."""
    if s.filament_id:
        return s.filament_id
    return generic_id(g, s.type)


_GENERIC = {}


def generic_id(g, ftype):
    p = printers.get(g.printer_slug)
    if p.get("firmware") != "bambu":
        return ""
    from ..core import toolchange
    model = toolchange_model(g)
    k = (model, ftype)
    if k not in _GENERIC:
        base = {"PLA-WOOD": "PLA", "CLAY": "PLA"}.get(ftype, ftype)
        _GENERIC[k] = toolchange.generic_filament_id(base, model)
    return _GENERIC[k]


def toolchange_model(g):
    """'Bambu Lab P1S' for the printer (also for a duplicate of it)."""
    st = printers.tool_setup(g.printer_slug)
    prof = st.get("profile") or ""
    if prof:
        return prof.replace(" 0.4 nozzle", "")
    return printers.get(g.printer_slug).get("label", "")


# ---------------------------------------------------------------- applying a slot

def to_material(g, m, s):
    """A material takes the slot's filament (and the slot's nozzle)."""
    m.slot = s.key
    m.type = s.type
    for f in ("nozzle_temp", "nozzle_temp_first", "bed_temp", "bed_temp_first", "density",
              "max_volumetric", "flow"):
        setattr(m, f, getattr(s, f))
    m.colour = s.colour
    m.filament_id = filament_id(g, s)
    m.name = s.name or s.preset or s.type
    if nozzle_count(g) > 1:
        m.tool = slot_nozzle(g, s.key)


def to_filament(g, s):
    """The single filament (1 Printer > Filament) takes the slot's."""
    g.filament_slot = s.key
    g.filament = s.type
    g.nozzle_temp, g.nozzle_temp_first = s.nozzle_temp, s.nozzle_temp_first
    g.bed_temp, g.bed_temp_first = s.bed_temp, s.bed_temp_first
    g.filament_density = s.density
    g.max_volumetric = s.max_volumetric
    g.filament_colour = s.colour
    g.filament_id = filament_id(g, s)


def push(g, s):
    """A slot changed: the materials (and the filament) that use it follow."""
    for m in g.materials:
        if m.slot == s.key:
            to_material(g, m, s)
    if g.filament_slot == s.key:
        to_filament(g, s)


def apply_preset(g, s, profile, shown):
    """Fill a slot from a Bambu Studio filament preset."""
    from ..core import toolchange
    v = toolchange.bambu_preset_values(profile)
    _LOADING[0] = True
    try:
        s.type = our_type(v["type"], shown)
        s.nozzle_temp, s.nozzle_temp_first = v["nozzle_temp"], v["nozzle_temp_first"]
        s.bed_temp, s.bed_temp_first = v["bed_temp"], v["bed_temp_first"]
        s.density, s.max_volumetric = v["density"], v["max_volumetric"]
        s.filament_id = v["filament_id"]
        s.preset = shown
        s.loaded = True
    finally:
        _LOADING[0] = False
    save(g)
    push(g, s)


def presets(g):
    from ..core import toolchange
    if printers.get(g.printer_slug).get("firmware") != "bambu":
        return []
    try:
        return toolchange.bambu_filament_presets(toolchange_model(g))
    except Exception:
        return []


def explain():
    """How the printer knows the slot (shown in the AMS panel)."""
    return ("A sent file names its filaments (type, colour, Bambu preset), not slots. "
            "Bambu Studio, Handy or the printer map each filament to the AMS slot "
            "with the same preset and colour (Bambu spools are read from their tag), "
            "and you can change the mapping there. GCODE GEN writes each slot's "
            "exact type, colour and preset, so the automatic mapping picks that slot.")
