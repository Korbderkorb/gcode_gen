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
          "bed_temp_first", "density", "max_volumetric", "flow", "filament_id", "preset",
          "fan", "fan_first_layer", "nozzle")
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


def spool_keys(nozzles):
    """The spools without an AMS: one per nozzle (EXT, EXT-L / EXT-R, or
    T1..Tn on a tool changer)."""
    if nozzles < 2:
        return ["EXT"]
    if nozzles == 2:
        return ["EXT-L", "EXT-R"]
    return [f"T{k + 1}" for k in range(nozzles)]


def keys(units, nozzles):
    """Slot names: A1..A4, B1.. per unit, then the spool(s)."""
    out = [f"{UNITS[u]}{k + 1}" for u in range(max(0, min(units, 4))) for k in range(4)]
    return out + spool_keys(nozzles)


def is_spool(key):
    return key.startswith("EXT") or (key[:1] == "T" and key[1:].isdigit())


def shown(g, s):
    """Is this slot in the table: spools always, AMS slots with Use AMS."""
    return is_spool(s.key) or bool(g.use_ams)


def visible(g):
    return [s for s in g.ams_slots if shown(g, s)]


def loaded(g):
    return [s for s in visible(g) if s.loaded]


def display(g, key):
    """The slot's name in the panel: A1.., Spool (no AMS) / Ext, Left / Right."""
    if key == "EXT":
        return "Ext" if g.use_ams else "Spool"
    if key in ("EXT-L", "EXT-R"):
        return ("Ext " if g.use_ams else "") + ("Left" if key == "EXT-L" else "Right")
    return key


def main(g):
    """The slot that prints wherever no Material effect says otherwise: the
    one marked main, else the first loaded one."""
    ls = loaded(g)
    for s in ls:
        if s.key == g.main_slot:
            return s
    return ls[0] if ls else None


def nozzle_count(g):
    return int(printers.tool_setup(g.printer_slug).get("count", 1))


def default_units(slug):
    st = printers.tool_setup(slug)
    return 1 if (st["kind"] == "filament" or st.get("filament_changer")) else 0


def is_bambu(g):
    return printers.get(g.printer_slug).get("firmware") == "bambu"


def shared_size(g):
    """Bambu Studio has one nozzle size for all nozzles of a printer (its
    H2D machine presets are 0.4/0.4, 0.6/0.6 ...)."""
    return is_bambu(g) and nozzle_count(g) > 1


def per_slot(g):
    """A slot can feed any nozzle (generic printers); on Bambu Lab printers
    a whole AMS unit is plugged into one nozzle."""
    return nozzle_count(g) > 1 and not is_bambu(g)


def nozzle_name(g, i):
    names = printers.tool_setup(g.printer_slug).get("names") or []
    n = names[i] if i < len(names) else f"Nozzle {i + 1}"
    if nozzle_count(g) == 2 and n in ("Left", "Right"):
        return f"{n} nozzle"
    return n


def unit_nozzle(g, u):
    return int(g.ams_nozzle[u]) if u < len(g.ams_nozzle) else 0


def slot_nozzle(g, key):
    """The nozzle a slot feeds (two-nozzle printers: by its unit)."""
    if nozzle_count(g) < 2:
        return 0
    if key[:1] == "T" and key[1:].isdigit():
        return int(key[1:]) - 1
    s = find(g, key)
    if s is not None and s.nozzle >= 0 and per_slot(g) and not is_spool(key):
        return min(s.nozzle, nozzle_count(g) - 1)
    if key.startswith("EXT"):
        return 1 if key.endswith("R") else 0
    u = UNITS.index(key[0])
    return int(g.ams_nozzle[u]) if u < len(g.ams_nozzle) else 0


def _defaults(s, i):
    from . import props
    s.loaded = True
    s.type = "PLA"
    v = props.FILAMENTS["PLA"]
    (s.nozzle_temp, s.nozzle_temp_first, s.bed_temp, s.bed_temp_first, s.density, s.fan,
     s.max_volumetric) = v
    s.fan_first_layer = 1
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
        g.use_ams = bool(data.get("use", False))
        noz = list(data.get("nozzle") or [0, 1, 0, 1])
        g.ams_nozzle = [int(noz[i]) if i < len(noz) else 0 for i in range(4)]
        _rebuild(g, data.get("slots") or {})
        _load_nozzles(g, data.get("nozzles") or [])
    finally:
        _LOADING[0] = False


def _load_nozzles(g, stored):
    """One entry per nozzle: what was stored, else the printer's size."""
    g.nozzles.clear()
    for i in range(nozzle_count(g)):
        n = g.nozzles.add()
        d = stored[i] if i < len(stored) and isinstance(stored[i], dict) else {}
        n.diameter = float(d.get("diameter", g.nozzle_diameter))
        try:
            n.volume = d.get("volume", "Standard")
        except TypeError:
            n.volume = "Standard"
        n.hardened = bool(d.get("hardened", False))
    if len(g.nozzles):
        g.nozzle_diameter = g.nozzles[0].diameter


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
    data = {"units": int(g.ams_units), "use": bool(g.use_ams),
            "nozzle": [int(x) for x in g.ams_nozzle],
            "slots": {s.key: {f: _get(s, f) for f in FIELDS} for s in g.ams_slots},
            "nozzles": [{"diameter": n.diameter, "volume": n.volume, "hardened": n.hardened}
                        for n in g.nozzles]}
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


def what(s):
    return s.name or s.preset or s.type


def label(s, g=None):
    k = display(g, s.key) if g is not None else s.key
    return f"{k}  {what(s)}" if s.loaded else f"{k}  (empty)"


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
    _set(m, "slot", s.key)
    _set(m, "type", s.type)
    for f in ("nozzle_temp", "nozzle_temp_first", "bed_temp", "bed_temp_first", "density",
              "max_volumetric", "flow"):
        _set(m, f, getattr(s, f))
    _set(m, "colour", tuple(s.colour))
    _set(m, "filament_id", filament_id(g, s))
    _set(m, "name", what(s))
    _set(m, "tool", slot_nozzle(g, s.key) if nozzle_count(g) > 1 else 0)


def to_filament(g, s):
    """The single filament (1 Printer > Filament) takes the slot's."""
    _set(g, "filament_slot", s.key)
    _set(g, "filament", s.type)
    for a, b in (("nozzle_temp", "nozzle_temp"), ("nozzle_temp_first", "nozzle_temp_first"),
                 ("bed_temp", "bed_temp"), ("bed_temp_first", "bed_temp_first"),
                 ("filament_density", "density"), ("max_volumetric", "max_volumetric"),
                 ("fan_speed", "fan"), ("fan_first_layer", "fan_first_layer")):
        _set(g, a, getattr(s, b))
    _set(g, "filament_colour", tuple(s.colour))
    _set(g, "filament_id", filament_id(g, s))


def push(g, s=None):
    """A slot changed: the print's materials follow."""
    sync(g)


def _set(obj, attr, v):
    """Assign only when it differs (every assignment runs update callbacks)."""
    cur = getattr(obj, attr)
    if hasattr(cur, "__len__") and not isinstance(cur, str):
        if len(cur) == len(v) and all(abs(a - b) < 1e-6 for a, b in zip(cur, v)):
            return
    elif isinstance(cur, float):
        if abs(cur - v) < 1e-9:
            return
    elif cur == v:
        return
    setattr(obj, attr, v)


def used_keys(g):
    """The slots this print uses, main first: the main slot, then every
    loaded slot a Material effect or the support asks for (slot order)."""
    m = main(g)
    if m is None:
        return []
    want = {e.slot for e in g.effects if e.type == "MATERIAL" and e.enabled}
    if g.support and g.support_slot:
        want.add(g.support_slot)
    return [m.key] + [s.key for s in loaded(g) if s.key in want and s.key != m.key]


_SYNC = [False]


def sync(g):
    """The print's materials (scene.gcg.materials, read by the export and the
    preview) from the slots: the main slot first, then the ones effects and
    the support use; the single-filament settings mirror the main slot.
    Safe to call often: it only writes what changed (never from a draw)."""
    if _SYNC[0] or _LOADING[0]:
        return
    from . import live
    _SYNC[0] = True
    live.SUSPEND += 1
    try:
        keys_ = used_keys(g)
        if [m.slot for m in g.materials] != keys_:
            g.materials.clear()
            for _k in keys_:
                g.materials.add()
        for m, k in zip(g.materials, keys_):
            to_material(g, m, find(g, k))
        # two slots with the same filament are still two materials
        names = [m.name for m in g.materials]
        for m, k in zip(g.materials, keys_):
            if names.count(m.name) > 1:
                _set(m, "name", f"{m.name} {display(g, k)}")
        _set(g, "use_materials", len(keys_) > 1)
        m0 = main(g)
        if m0 is not None:
            to_filament(g, m0)
            t = slot_nozzle(g, m0.key)
            if t < len(g.nozzles):
                _set(g, "nozzle_diameter", g.nozzles[t].diameter)
    finally:
        live.SUSPEND -= 1
        _SYNC[0] = False


def material_index(g, key):
    """The print's material number of a slot (None: not in the print)."""
    for i, m in enumerate(g.materials):
        if m.slot == key:
            return i
    return None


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
        if v.get("fan") is not None:
            s.fan = v["fan"]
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


def explain(g=None):
    """How the printer knows the slot (the info icon's tooltip)."""
    if g is not None and not g.use_ams:
        return ("One spool per nozzle. Tick AMS for a printer with an AMS / MMU: each slot "
                "then holds a filament, and Material effects (4 Modify Path) say where each "
                "prints. The main slot (star) prints everywhere else")
    return ("A sent file names its filaments (type, colour, Bambu preset), not slots. "
            "Bambu Studio, Handy or the printer map each filament to the AMS slot "
            "with the same preset and colour (Bambu spools are read from their tag), "
            "and you can change the mapping there. GCODE GEN writes each slot's "
            "exact type, colour and preset, so the automatic mapping picks that slot.")


# ---------------------------------------------------------------- older files

def _close(a, b, tol=0.06):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def migrate(g):
    """Files before 0.19 kept their own list of materials; now the slots are
    the materials. Each old material is matched to a loaded slot: the slot
    it came from, else one with the same type and colour. Material effects,
    the support and the main material follow the match; what matches no
    slot is dropped (the effect rests until it is given a slot). The
    printer's stored AMS is never changed by this."""
    if g.slots_migrated:
        return []
    g.slots_migrated = True
    mats = list(g.materials)
    if not mats:
        return []
    turned_on = False
    _LOADING[0] = True          # no sync while the old list is still read
    try:
        # the spools first, then the AMS slots (switched on only if used)
        pool = [s for s in g.ams_slots if s.loaded and is_spool(s.key)] +             [s for s in g.ams_slots if s.loaded and not is_spool(s.key)]
        mapping, lost = {}, []
        for i, m in enumerate(mats):
            hit = next((s for s in pool if m.slot and s.key == m.slot), None) or \
                next((s for s in pool if s.type == m.type and _close(s.colour, m.colour)), None)
            if hit is not None:
                mapping[i] = hit.key
            else:
                lost.append(m.name or f"material {i}")
        if not g.use_ams and any(not is_spool(k) for k in mapping.values()):
            g.use_ams = turned_on = True
        if 0 in mapping:
            g.main_slot = mapping[0]
        for e in g.effects:
            if e.type == "MATERIAL" and not e.slot:
                e.slot = mapping.get(e.material, "")
        if g.support_material >= 0:
            g.support_slot = mapping.get(g.support_material, "")
    finally:
        _LOADING[0] = False
    if turned_on:
        save(g)                 # only the AMS switch, never the slots
    if lost:
        print("GCODE_GEN: no AMS slot holds", ", ".join(lost), "- their effects rest")
    return lost


def from_filament(g):
    """A print profile set the filament values on the scene (temperatures,
    fan, flow limit...): they go into the main slot, the one place where
    filaments are set (0.19)."""
    s = main(g)
    if s is None:
        return
    _LOADING[0] = True
    try:
        if g.filament != "CUSTOM":
            _set(s, "type", g.filament)
        for a, b in (("nozzle_temp", "nozzle_temp"), ("nozzle_temp_first", "nozzle_temp_first"),
                     ("bed_temp", "bed_temp"), ("bed_temp_first", "bed_temp_first"),
                     ("filament_density", "density"), ("max_volumetric", "max_volumetric"),
                     ("fan_speed", "fan"), ("fan_first_layer", "fan_first_layer")):
            _set(s, b, getattr(g, a))
    finally:
        _LOADING[0] = False
    save(g)
    sync(g)


# ---------------------------------------------------------------- nozzles (0.20)

def fed_by(g, i):
    """What feeds nozzle i, in words: 'AMS A + external spool', 'External
    spool only', 'AMS A (A1, A2)' ..."""
    parts = []
    if g.use_ams:
        if per_slot(g):
            keys_ = [s.key for s in g.ams_slots if not is_spool(s.key) and s.loaded
                     and slot_nozzle(g, s.key) == i]
            if keys_:
                parts.append("AMS " + ", ".join(keys_))
        else:
            units = [UNITS[u] for u in range(g.ams_units) if unit_nozzle(g, u) == i]
            if units:
                parts.append("AMS " + " + ".join(units))
    spool = [s for s in g.ams_slots if is_spool(s.key) and slot_nozzle(g, s.key) == i]
    if g.use_ams:                       # with an AMS a spool is ticked on or not there (0.20.1)
        spool = [s for s in spool if s.loaded]
    if spool:
        word = "external spool" if parts else "External spool"
        parts.append(word + ("" if spool[0].loaded else " (empty)"))
    if not parts:
        return "Nothing loaded"
    return " + ".join(parts) + ("" if len(parts) > 1 or not g.use_ams else " only")


def nozzle_warnings(g):
    """Sizes that do not suit the print: a layer thicker than 80 % of a
    nozzle that prints, a line narrower than a nozzle that prints it."""
    out = []
    used = sorted({m.tool for m in g.materials}) or [0]
    for t in used:
        if t >= len(g.nozzles):
            continue
        d = g.nozzles[t].diameter
        name = nozzle_name(g, t)
        if g.layer_height > 0.8 * d + 1e-9:
            out.append(f"{name} ({d:g} mm): layer {g.layer_height:g} mm is too thick")
        if g.line_width < d - 1e-9 and g.mode not in ("WIRE_RINGS", "WIRE_LATTICE"):
            out.append(f"{name} ({d:g} mm): lines of {g.line_width:g} mm are narrower "
                       f"than the nozzle")
    return out
