"""Printers, firmware families and the start/end gcode a standalone export needs.

The machine table itself is NOT duplicated here: it is the CustomGcode
``printer_profiles.py``, vendored unchanged in ``core/vendor``. That keeps the
Blender add-on, the CLI merger and the web page agreeing about every printer.

What this module adds on top is only what the merger never needed, because it
always had a reference file to copy from:

* Bambu ``printer_model_id`` values (written into ``slice_info.config`` of a
  standalone ``.gcode.3mf``),
* bed exclusion zones (the purge/cutter corner of the X1/P1 family),
* a few corrections where BambuStudio's own profile declares a different
  height than the spec sheet (a P1S declares 250 mm, see the user's files),
* start/end gcode templates per firmware family for STANDALONE export.

No bpy in here.
"""

import importlib.util
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_VENDOR = os.path.join(_HERE, "vendor")


# Vendored modules live under this package's own name (e.g.
# bl_ext.user_default.gcode_gen.core.vendor.printer_profiles): a Blender
# extension must not add top-level modules to sys.modules.
_PKG = __name__.rsplit(".", 1)[0] if "." in __name__ else "gcode_gen_core"


def _load_vendor(name):
    """Import a vendored file (unchanged) as <package>.vendor.<name>."""
    alias = f"{_PKG}.vendor.{name}"
    if alias in sys.modules:
        return sys.modules[alias]
    spec = importlib.util.spec_from_file_location(alias, os.path.join(_VENDOR, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        del sys.modules[alias]
        raise
    return mod


profiles = _load_vendor("printer_profiles")


def load_merger():
    """The vendored GCodeMerger module. It does 'import printer_profiles':
    that top-level name points at the vendored copy only while the merger
    loads (so it never picks up a stray one on sys.path), and is removed
    (or the previous one restored) right after. The merger keeps its own
    reference."""
    alias = f"{_PKG}.vendor.gcode_merger"
    if alias in sys.modules:
        return sys.modules[alias]
    missing = object()
    prev = sys.modules.get("printer_profiles", missing)
    sys.modules["printer_profiles"] = profiles
    try:
        return _load_vendor("gcode_merger")
    finally:
        if prev is missing:
            sys.modules.pop("printer_profiles", None)
        else:
            sys.modules["printer_profiles"] = prev


# --------------------------------------------------------------------------
# Extras per registry slug
# --------------------------------------------------------------------------
# model_id: BambuStudio's printer_model_id (slice_info.config). Values marked
# 'best known' come from BambuStudio's machine profiles; a mismatch only makes
# BambuStudio/Handy warn that the file was sliced for another printer.
_BAMBU_FRONT_EXCLUDE = [(0, 0), (18, 0), (18, 28), (0, 28)]

EXTRAS = {
    "bambu_x1c": {"model_id": "BL-P001", "height": 250, "exclude": _BAMBU_FRONT_EXCLUDE},
    "bambu_x1": {"model_id": "BL-P002", "height": 250, "exclude": _BAMBU_FRONT_EXCLUDE},
    "bambu_x1e": {"model_id": "C13", "height": 250, "exclude": _BAMBU_FRONT_EXCLUDE},
    "bambu_p1p": {"model_id": "C11", "height": 250, "exclude": _BAMBU_FRONT_EXCLUDE},
    "bambu_p1s": {"model_id": "C12", "height": 250, "exclude": _BAMBU_FRONT_EXCLUDE},
    "bambu_p2s": {"model_id": "N7"},          # best known
    "bambu_a1_mini": {"model_id": "N1"},
    "bambu_a1": {"model_id": "N2S"},
    # H2D: the bed both nozzles share (BambuStudio printable_area 0..350);
    # each nozzle reaches only part of it (toolchange.BUILTIN areas)
    "bambu_h2d": {"model_id": "O1D", "bed": (350, 320), "height": 325},
    "bambu_h2s": {"model_id": "O1S", "bed": (340, 320), "height": 340},   # Bambu Studio 02.09
    "bambu_h2d_pro": {"model_id": "O1E"},
    "bambu_h2c": {"model_id": "O1C2"},
    "bambu_x2d": {"model_id": "N6"},
    "bambu_h3c": {"model_id": "N10"},
    "bambu_p3c": {"model_id": "N11"},
    "bambu_a2l": {"model_id": "N9"},
}

# Printers missing from the shared registry. Kept here (not in the vendored
# file) so the CustomGcode repo stays the single source for what it has.
ADDED = {
    "bambu_p2s": {"label": "Bambu Lab P2S", "vendor": "Bambu Lab",
                  "bed": (256, 256), "height": 256, "firmware": "bambu",
                  "aliases": ["Bambu Lab P2S", "P2S"]},
    # model ids and sizes from BambuStudio's machine profiles (02.05)
    "bambu_h2d_pro": {"label": "Bambu Lab H2D Pro", "vendor": "Bambu Lab",
                      "bed": (350, 320), "height": 325, "firmware": "bambu",
                      "aliases": ["Bambu Lab H2D Pro", "H2D Pro"]},
    "bambu_h2c": {"label": "Bambu Lab H2C", "vendor": "Bambu Lab",
                  "bed": (330, 320), "height": 325, "firmware": "bambu",
                  "aliases": ["Bambu Lab H2C", "H2C"]},
    # Bambu Studio 2.09 printers
    "bambu_x2d": {"label": "Bambu Lab X2D", "vendor": "Bambu Lab", "bed": (256, 256),
                  "height": 261, "firmware": "bambu", "aliases": ["Bambu Lab X2D", "X2D"]},
    "bambu_h3c": {"label": "Bambu Lab H3C", "vendor": "Bambu Lab", "bed": (330, 320),
                  "height": 325, "firmware": "bambu", "aliases": ["Bambu Lab H3C", "H3C"]},
    "bambu_p3c": {"label": "Bambu Lab P3C", "vendor": "Bambu Lab", "bed": (256, 256),
                  "height": 260, "firmware": "bambu", "aliases": ["Bambu Lab P3C", "P3C"]},
    "bambu_a2l": {"label": "Bambu Lab A2L", "vendor": "Bambu Lab", "bed": (330, 320),
                  "height": 325, "firmware": "bambu", "aliases": ["Bambu Lab A2L", "A2L"]},
    "generic_dual": {"label": "Generic dual-nozzle printer", "vendor": "Generic",
                     "bed": (300, 300), "height": 300, "firmware": "marlin",
                     "aliases": [],
                     "tools": {"kind": "dual", "count": 2, "style": "tcode",
                               "idle": "parked", "names": ["T0", "T1"]}},
    "generic_marlin": {"label": "Generic Marlin printer", "vendor": "Generic",
                       "bed": (220, 220), "height": 250, "firmware": "marlin",
                       "aliases": []},
    "generic_klipper": {"label": "Generic Klipper printer", "vendor": "Generic",
                        "bed": (300, 300), "height": 300, "firmware": "klipper",
                        "aliases": []},
    "custom": {"label": "Custom (enter volume)", "vendor": "Custom",
               "bed": (200, 200), "height": 200, "firmware": "marlin",
               "aliases": []},
}

# --------------------------------------------------------------------------
# WASP deltas (3dwasp.com). Round beds, machine X0 Y0 in the centre. Sizes
# are the cylinders from WASP's manuals (the Simplify3D profiles enter the
# square that fits inside the circle: 2040 = 141, 4070 = 283, 60100 = 424,
# 3MT = 708). The firmware is Marlin-derived. The machine keeps its own
# auto-calibration, so the start is only heat + G28 (no G29, no purge line);
# heater numbering from WASP's profiles: T0 nozzle, T1 second nozzle or
# the HDP pellet barrel, T5 the heated chamber, T2 the 60100 HDP firecap.
# The start / end below is the sequence WASP's own Simplify3D profiles
# produce; it has not been run on a machine by GCODE_GEN.
# --------------------------------------------------------------------------
WASP_START = ("G90 ; absolute positioning\n"
              "M82\n"
              "M106 S0\n"
              "{heat_up}\n"
              "G28 ; home (the machine keeps its own calibration)\n"
              "G92 E0\n"
              "T0")
WASP_END = ("M107 ; fan off\n"
            "{heaters_off}\n"
            "G28 ; home: a delta parks at the top")


def _wasp_heaters(*keys):
    table = {
        "tool1": {"label": "Barrel / 2nd Nozzle (T1)", "set": "M104 T1 S{t}", "wait": "M109 T1 S{t}"},
        "firecap": {"label": "Firecap (T2)", "set": "M104 T2 S{t}", "wait": "M109 T2 S{t}"},
        "chamber": {"label": "Chamber (T5)", "set": "M104 T5 S{t}", "wait": "M109 T5 S{t}"},
    }
    return [dict(table[k], key=k, temp=0) for k in keys]


def _wasp(label, diameter, height, nozzle, heaters, aliases):
    return {"label": label, "vendor": "WASP", "bed": (diameter, diameter), "height": height,
            "firmware": "marlin", "shape": "round", "origin": "center", "nozzle": nozzle,
            "heaters": _wasp_heaters(*heaters), "leveling": "", "prime": "none",
            "progress": False, "start_gcode": WASP_START, "end_gcode": WASP_END,
            "start_source": "vendor", "aliases": aliases}


ADDED.update({
    "wasp_2040": _wasp("Delta WASP 2040", 200, 400, 0.4, ("tool1", "chamber"),
                       ["WASP 2040", "Delta WASP 2040"]),
    "wasp_4070": _wasp("Delta WASP 4070", 400, 700, 0.7, ("tool1", "chamber"),
                       ["WASP 4070", "Delta WASP 4070"]),
    "wasp_40100": _wasp("Delta WASP 40100 Clay", 400, 1000, 3.0, (),
                        ["WASP 40100", "Delta WASP 40100"]),
    "wasp_60100": _wasp("Delta WASP 60100", 600, 1000, 1.0, ("tool1", "firecap"),
                        ["WASP 60100", "Delta WASP 60100"]),
    "wasp_3mt": _wasp("Delta WASP 3MT", 1000, 1000, 3.0, ("tool1",),
                      ["WASP 3MT", "Delta WASP 3MT"]),
})

# Travel speed used by the time estimate when the user sets none (mm/s).
TRAVEL_SPEED = {"bambu": 300.0, "klipper": 200.0, "prusa_buddy": 180.0}


def all_printers():
    """slug -> profile dict (registry + added + the user's own), each with
    'extras' merged. A user entry with the slug of a built-in printer is
    that printer customised."""
    out = {}
    for slug, p in list(profiles.PRINTER_PROFILES.items()) + list(ADDED.items()):
        q = dict(p)
        q["bed"] = tuple(q["bed"])
        ex = EXTRAS.get(slug, {})
        q["model_id"] = ex.get("model_id")
        q["exclude"] = ex.get("exclude", [])
        if "height" in ex:
            q["height"] = ex["height"]
        if "bed" in ex:
            q["bed"] = tuple(ex["bed"])
        q["builtin"] = True
        out[slug] = q
    for slug, u in USER.items():
        base = dict(out.get(slug) or out.get(u.get("based_on", "")) or {})
        q = dict(base)
        q.update({k: v for k, v in u.items() if v is not None})
        q["bed"] = tuple(q.get("bed", (200, 200)))
        q.setdefault("exclude", [])
        q.setdefault("vendor", "My Printers")
        q.setdefault("firmware", "marlin")
        q.setdefault("height", 200)
        q.setdefault("label", slug)
        q.setdefault("aliases", [])
        q["user"] = True
        q["builtin"] = slug in out and out[slug].get("builtin", False)
        out[slug] = q
    return out


# ---- the user's own printers (a JSON file next to the add-on's user data) --
USER = {}
USER_PROFILES = {}      # print profiles (core/profiles.py), saved in the same file
USER_HOTENDS = {}       # hot-end shapes (core/hotends.py, 0.22), saved in the same file
USER_FILE = None

# fields a user printer may set
USER_FIELDS = ("label", "vendor", "bed", "height", "firmware", "model_id", "exclude",
               "nozzle", "start_gcode", "end_gcode", "pause_gcode", "based_on",
               "start_source", "temps_in_start",
               # 0.7: bed shape and origin, extra heaters, start options
               "shape", "origin", "heaters", "leveling", "prime", "progress", "imported_from",
               # 0.15: nozzles / tools and how materials change (core.toolchange)
               "tools",
               # 0.17: what is loaded in the AMS units (see set_ams)
               "ams")


def set_user_file(path):
    """Where the user's printers live; loads them."""
    global USER_FILE
    USER_FILE = path
    load_user()


def _slugify(text):
    import re
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")


def _repair_orphans():
    """A user entry holding only an AMS for a printer that is not built in
    (0.17 / 0.18 could store one after the printer itself was removed): a
    duplicate 'my_<model label>_<n>' gets its model back as based_on and
    a label; anything else stays as it is."""
    builtin = dict(profiles.PRINTER_PROFILES)
    builtin.update(ADDED)
    for slug, u in USER.items():
        if slug in builtin or u.get("label") or u.get("based_on"):
            continue
        stem = slug[3:] if slug.startswith("my_") else slug
        best = None
        for b, bp in builtin.items():
            lab = _slugify((bp or {}).get("label", "") if isinstance(bp, dict) else "")
            if lab and (stem == lab or stem.startswith(lab + "_")) and \
                    (best is None or len(lab) > len(best[1])):
                best = (b, lab)
        if best is not None:
            u["based_on"] = best[0]
            u["label"] = stem.replace("_", " ").title()
            print(f"GCODE_GEN: printer '{slug}' repaired (based on {best[0]})")


def load_user():
    import json
    global PRINTERS
    USER.clear()
    USER_PROFILES.clear()
    USER_HOTENDS.clear()
    if USER_FILE and os.path.exists(USER_FILE):
        try:
            with open(USER_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            for slug, p in (data.get("printers") or {}).items():
                USER[slug] = {k: p[k] for k in USER_FIELDS if k in p}
            _repair_orphans()
            for pid, pr in (data.get("profiles") or {}).items():
                if isinstance(pr, dict) and pr.get("name"):
                    USER_PROFILES[pid] = pr
            for hid, h in (data.get("hotends") or {}).items():
                if isinstance(h, dict) and h.get("rows"):
                    USER_HOTENDS[hid] = h
        except Exception as e:  # a broken file must not take the add-on down
            print("GCODE_GEN: could not read", USER_FILE, e)
    PRINTERS = all_printers()
    return PRINTERS


def save_user():
    """The user's printers and print profiles, in one file."""
    import json
    if not USER_FILE:
        raise RuntimeError("No place to save printers (user folder unknown)")
    os.makedirs(os.path.dirname(USER_FILE), exist_ok=True)
    tmp = USER_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"version": 2, "printers": USER, "profiles": USER_PROFILES,
                   "hotends": USER_HOTENDS}, f, indent=2)
    os.replace(tmp, USER_FILE)


def put_user(slug, fields):
    """Add or replace a user printer (or a built-in's customisation)."""
    global PRINTERS
    USER[slug] = {k: fields[k] for k in USER_FIELDS if k in fields}
    save_user()
    PRINTERS = all_printers()


def set_ams(slug, data):
    """Store what this printer's AMS holds (0.17): {"units": n, "nozzle":
    [nozzle fed by each unit], "slots": {"A1": {...}, ..., "EXT": {...}}}.
    A built-in printer gets a user entry holding only this."""
    global PRINTERS
    if slug in USER:
        USER[slug]["ams"] = data
    elif slug in PRINTERS:
        USER[slug] = {"ams": data}
    else:
        return                  # no such printer (removed): nothing to attach it to
    save_user()
    PRINTERS = all_printers()


def duplicate(slug, label):
    """A copy of a printer under a new name (several printers of the same
    model, each with its own AMS): based on the built-in model. Returns the
    new slug."""
    import re
    global PRINTERS
    p = get(slug)
    u = {k: v for k, v in (USER.get(slug) or {}).items()}
    if slug in profiles.PRINTER_PROFILES or slug in ADDED:
        u["based_on"] = slug                    # a built-in model (maybe customised)
    elif p.get("based_on"):
        u["based_on"] = p["based_on"]
    u["label"] = label
    stem = "my_" + (re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_") or "printer")
    new, k = stem, 2
    while new in PRINTERS or new in USER:
        new, k = f"{stem}_{k}", k + 1
    USER[new] = {f: u[f] for f in USER_FIELDS if f in u}
    save_user()
    PRINTERS = all_printers()
    return new


def remove_user(slug):
    """Delete a user printer, or reset a customised built-in to its default."""
    global PRINTERS
    USER.pop(slug, None)
    save_user()
    PRINTERS = all_printers()


def new_slug(label):
    import re
    base = "user_" + (re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_") or "printer")
    slug, i = base, 2
    while slug in PRINTERS:
        slug = f"{base}_{i}"
        i += 1
    return slug


PRINTERS = all_printers()


def sorted_slugs():
    """The user's own printers first, then Bambu, then by vendor and name."""
    def key(slug):
        p = PRINTERS[slug]
        if p.get("user") and not p.get("builtin"):
            first = -1
        else:
            first = 0 if p["vendor"] == "Bambu Lab" else (2 if p["vendor"] in ("Generic", "Custom") else 1)
        return (first, p["vendor"], p["label"])
    return sorted(PRINTERS.keys(), key=key)


def get(slug):
    return PRINTERS.get(slug) or PRINTERS["custom"]


def firmware(key):
    return profiles.firmware_profile(key)


def is_bambu(slug):
    return get(slug)["firmware"] == "bambu"


def bambu_profile(slug):
    """The Bambu Studio machine profile this printer's start, end and layer
    G-code come from, when Bambu Studio is installed and the printer has no
    start G-code of its own; else None."""
    from . import toolchange
    p = get(slug)
    if p.get("firmware") != "bambu" or p.get("start_gcode"):
        return None
    st = tool_setup(slug)
    if st.get("source") != "bambu_studio" or not st.get("profile"):
        return None
    try:
        toolchange.bambu_machine(st["profile"])
    except (FileNotFoundError, TypeError):
        return None
    return st["profile"]


def tool_setup(slug):
    """How this printer changes material (core.toolchange.setup_for): a
    user printer based on a built-in one inherits its setup."""
    from . import toolchange
    p = get(slug)
    base = slug if slug in toolchange.BUILTIN else p.get("based_on")
    return toolchange.setup_for(p, base if base in toolchange.BUILTIN else slug)


def detect_from_lines(lines):
    """Registry match for a reference file's lines (the merger's own logic)."""
    return profiles.detect_printer(lines)


# --------------------------------------------------------------------------
# Start / end gcode for STANDALONE export
# --------------------------------------------------------------------------
# A standalone export has no reference file to borrow a preamble from, so it
# writes one. These are deliberately conservative: home, heat, optional mesh,
# a purge line along the FRONT edge of the bed, relative extrusion. They are
# a starting point: every one can be replaced by a Blender text block, and for
# Bambu printers the reference workflow (a BambuStudio .gcode.3mf) is the more
# faithful route because it keeps Bambu's own calibration sequence.

# ---- bed shape and machine origin -----------------------------------------
# Inside the add-on every position is measured from the front-left corner of
# the bed's bounding box (a round bed of diameter D is a D x D square with
# the circle in it). Only the export moves to machine coordinates, by
# subtracting the origin offset: a WASP delta (X0 Y0 in the middle) gets
# X - D/2, Y - D/2. The slicer, the effects and the viewport never change.

SHAPES = (("rect", "Rectangle"), ("round", "Round"))
ORIGINS = (("corner", "Front-Left Corner"), ("center", "Centre"), ("custom", "Custom"))
PRIMES = (("auto", "Automatic"), ("line", "Purge Line"), ("arc", "Purge Arc"), ("none", "None"))


def bed_shape(p):
    return "round" if p.get("shape") == "round" else "rect"


def origin_mode(p):
    o = p.get("origin")
    if isinstance(o, (list, tuple)):
        return "custom"
    return o if o in ("corner", "center") else "corner"


def origin_offset(p, bed=None):
    """Where the machine's X0 Y0 lies, in mm from the front-left corner of
    the bed's bounding box."""
    bx, by = bed or p["bed"]
    o = p.get("origin")
    if o == "center":
        return (float(bx) / 2.0, float(by) / 2.0)
    if isinstance(o, (list, tuple)) and len(o) == 2:
        return (float(o[0]), float(o[1]))
    return (0.0, 0.0)


def inside_bed(x, y, bx, by, shape="rect", tol=0.001):
    """True where (x, y) (add-on coordinates, scalars or arrays) is on the
    bed. A round bed is the ellipse in the bed's bounding box."""
    import numpy as np
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    if shape == "round":
        rx, ry = max(bx / 2.0, 1e-9), max(by / 2.0, 1e-9)
        # tolerance as a distance at the rim
        return ((x - bx / 2.0) / (rx + tol)) ** 2 + ((y - by / 2.0) / (ry + tol)) ** 2 <= 1.0
    return (x >= -tol) & (x <= bx + tol) & (y >= -tol) & (y <= by + tol)


def bbox_fits(lo, hi, bx, by, bz, shape="rect", tol=0.01):
    """A bounding box (lo, hi: x, y, z) on the bed and under the height. On
    a round bed all four floor corners must be inside the circle (safe)."""
    if hi[2] > bz + tol or lo[2] < -tol:
        return False
    xs = (lo[0], hi[0], hi[0], lo[0])
    ys = (lo[1], lo[1], hi[1], hi[1])
    return bool(inside_bed(xs, ys, bx, by, shape, tol).all())


def machine_geometry(slug, s=None):
    """(bed_x, bed_y, shape, (origin_x, origin_y)) for the export: the
    settings' values (the scene can change them) before the printer's."""
    p = get(slug)
    s = s or {}
    bed = s.get("bed") or p["bed"]
    bx, by = float(bed[0]), float(bed[1])
    shape = s.get("bed_shape") or bed_shape(p)
    off = s.get("origin_offset")
    if off is None:
        off = origin_offset(p, (bx, by))
    return bx, by, shape, (float(off[0]), float(off[1]))


def heaters(slug, s=None):
    """The printer's extra heaters (chamber, barrel, second nozzle...) with
    the temperatures of the settings (s['heaters'], by key) or the printer's
    defaults. Each: key, label, set, wait (commands with {t}), temp."""
    p = get(slug)
    temps = {}
    for h in (s or {}).get("heaters") or []:
        temps[h.get("key")] = h.get("temp", 0)
    out = []
    for h in p.get("heaters") or []:
        q = dict(h)
        if q.get("key") in temps:
            q["temp"] = temps[q["key"]]
        out.append(q)
    return out


def _cmd(template, t):
    return str(template).replace("{t}", str(int(round(t))))


def heat_up_lines(slug, s):
    """Set every heater, then wait for each: bed, extra heaters, nozzle.
    A temperature of 0 means 'not heated' (clay, paste, no bed): no command."""
    T0 = int(round(s.get("nozzle_temp_first", 0)))
    B0 = int(round(s.get("bed_temp_first", 0)))
    sets, waits = [], []
    if B0 > 0:
        sets.append(f"M140 S{B0} ; bed")
        waits.append(f"M190 S{B0} ; wait for the bed")
    for h in heaters(slug, s):
        t = float(h.get("temp") or 0)
        if t <= 0:
            continue
        if h.get("set"):
            sets.append(f"{_cmd(h['set'], t)} ; {h.get('label', h.get('key', 'heater'))}")
        if h.get("wait"):
            waits.append(f"{_cmd(h['wait'], t)} ; wait: {h.get('label', h.get('key', 'heater'))}")
    if T0 > 0:
        sets.append(f"M104 S{T0} ; nozzle")
        waits.append(f"M109 S{T0} ; wait for the nozzle")
    return sets + waits


def heaters_off_lines(slug, s):
    out = ["M104 S0 ; nozzle off", "M140 S0 ; bed off"]
    for h in heaters(slug, s):
        if h.get("set"):
            out.append(f"{_cmd(h['set'], 0)} ; {h.get('label', h.get('key', 'heater'))} off")
    return out


def prime_style(slug, s=None):
    p = get(slug)
    pr = p.get("prime") or "auto"
    if pr == "auto":
        bx, by, shape, _off = machine_geometry(slug, s)
        return "arc" if shape == "round" else "line"
    return pr


def leveling_command(slug):
    """The bed leveling command of this printer: its own ('' = the machine
    has none or keeps its calibration), else the firmware's usual one."""
    p = get(slug)
    lv = p.get("leveling")
    if lv is not None:
        return lv.strip()
    return {"klipper": "BED_MESH_CALIBRATE", "prusa_buddy": "G29 ; mesh bed leveling",
            "prusa_einsy": "G29 ; mesh bed leveling", "rrf": "G29 S1 ; load height map",
            "bambu": "G29 ; bed leveling"}.get(p["firmware"], "G29 ; auto bed leveling")


def uses_progress(slug):
    """M73 progress lines: the printer's own choice, else by firmware."""
    p = get(slug)
    if p.get("progress") is not None:
        return bool(p["progress"])
    return p["firmware"] in ("bambu", "marlin", "prusa_buddy", "prusa_einsy")


def _to_machine(s_geo, x, y):
    off = s_geo[3]
    return x - off[0], y - off[1]


def _e_per_mm(s, width_factor=1.5):
    """Extrusion per mm for a purge: a line 1.5 nozzles wide."""
    import math
    d = float(s.get("nozzle_diameter", 0.4))
    h = float(s.get("first_layer_height", 0.2))
    fd = float(s.get("filament_diameter", 1.75))
    return d * width_factor * h * float(s.get("global_flow", 1.0)) / (math.pi * (fd / 2.0) ** 2)


def _purge_line(bed_x, bed_y, s, exclude, geo=None):
    """Two passes along the front edge, clear of an exclusion corner."""
    geo = geo or (bed_x, bed_y, "rect", (0.0, 0.0))
    x0 = 20.0
    for (ex, ey) in exclude:
        x0 = max(x0, float(ex) + 2.0)
    x1 = min(bed_x - 20.0, x0 + 120.0)
    y = 2.0 if not exclude else 1.0
    a = _to_machine(geo, x0, y)
    b = _to_machine(geo, x1, y + 0.6)
    c = _to_machine(geo, x0 + 10, y + 0.6)
    return [
        f"G1 Z5 F1200 ; lift",
        f"G1 X{a[0]:.1f} Y{a[1]:.1f} F{s['travel_speed'] * 60:.0f} ; to purge start",
        f"G1 Z{s['first_layer_height']:.2f} F600",
        "G92 E0",
        f"G1 X{b[0]:.1f} E{(x1 - x0) * 0.06:.3f} F1500 ; purge line",
        f"G1 Y{b[1]:.1f} F1500",
        f"G1 X{c[0]:.1f} E{(x1 - x0 - 10) * 0.03:.3f} F2400 ; purge line back",
        "G92 E0",
        "G1 E-0.5 F2100 ; small retraction",
        "G1 Z2 F1200",
    ]


def _purge_arc(s, geo):
    """A purge along the front rim of a round bed: one arc of about 60
    degrees, 6 mm inside the edge (on a big bed further in, never closer
    to the centre than half the radius)."""
    import math
    bx, by = geo[0], geo[1]
    cx, cy = bx / 2.0, by / 2.0
    r = max(min(bx, by) / 2.0 - max(6.0, 3.0 * float(s.get("nozzle_diameter", 0.4))),
            min(bx, by) / 4.0)
    e_mm = _e_per_mm(s)
    angs = [math.radians(a) for a in range(240, 301, 5)]
    pts = [(cx + r * math.cos(a), cy + r * math.sin(a)) for a in angs]
    m = [_to_machine(geo, x, y) for x, y in pts]
    out = ["G1 Z5 F1200 ; lift",
           f"G1 X{m[0][0]:.2f} Y{m[0][1]:.2f} F{s['travel_speed'] * 60:.0f} ; to the purge arc",
           f"G1 Z{s['first_layer_height']:.2f} F600", "G92 E0"]
    speed = min(25.0, float(s.get("speed_first", 20.0))) * 60
    for (x0, y0), (x1, y1), (mx, my) in zip(pts[:-1], pts[1:], m[1:]):
        out.append(f"G1 X{mx:.2f} Y{my:.2f} E{math.hypot(x1 - x0, y1 - y0) * e_mm:.4f} F{speed:.0f}")
    out[4] += " ; purge arc"
    out += ["G92 E0", "G1 E-0.5 F2100 ; small retraction", "G1 Z2 F1200"]
    return out


# ---- the user's own start / end gcode -------------------------------------

def placeholder_values(slug, s, max_z=0.0):
    p = get(slug)
    geo = machine_geometry(slug, s)
    cx, cy = _to_machine(geo, geo[0] / 2.0, geo[1] / 2.0)
    v = {
        # whole blocks the add-on writes (so one template fits every material:
        # heaters at 0 °C are left out)
        "heat_up": "\n".join(heat_up_lines(slug, s)) or "; (nothing to heat)",
        "heaters_off": "\n".join(heaters_off_lines(slug, s)),
        # the bed in machine coordinates
        "bed_center_x": round(cx, 3), "bed_center_y": round(cy, 3),
        "bed_min_x": round(-geo[3][0], 3), "bed_min_y": round(-geo[3][1], 3),
        "bed_max_x": round(geo[0] - geo[3][0], 3), "bed_max_y": round(geo[1] - geo[3][1], 3),
        "nozzle_temp": int(round(s.get("nozzle_temp", 210))),
        "nozzle_temp_first": int(round(s.get("nozzle_temp_first", s.get("nozzle_temp", 210)))),
        "bed_temp": int(round(s.get("bed_temp", 60))),
        "bed_temp_first": int(round(s.get("bed_temp_first", s.get("bed_temp", 60)))),
        "bed_x": p["bed"][0], "bed_y": p["bed"][1], "height": p["height"],
        "layer_height": s.get("layer_height", 0.2),
        "first_layer_height": s.get("first_layer_height", 0.2),
        "nozzle_diameter": s.get("nozzle_diameter", 0.4),
        "filament_type": s.get("filament_type", "PLA"),
        "max_z": round(float(max_z), 3),
        "travel_speed_mm_min": int(s.get("travel_speed", 150) * 60),
    }
    # the names PrusaSlicer / Orca / BambuStudio / Cura templates use
    alias = {
        "temperature": "nozzle_temp", "nozzle_temperature": "nozzle_temp",
        "first_layer_temperature": "nozzle_temp_first",
        "nozzle_temperature_initial_layer": "nozzle_temp_first",
        "material_print_temperature_layer_0": "nozzle_temp_first",
        "material_print_temperature": "nozzle_temp",
        "bed_temperature": "bed_temp", "first_layer_bed_temperature": "bed_temp_first",
        "bed_temperature_initial_layer_single": "bed_temp_first",
        "bed_temperature_initial_layer": "bed_temp_first",
        "material_bed_temperature_layer_0": "bed_temp_first",
        "material_bed_temperature": "bed_temp",
        "max_layer_z": "max_z", "initial_layer_print_height": "first_layer_height",
        # Simplify3D
        "extruder0_temperature": "nozzle_temp_first", "bed0_temperature": "bed_temp_first",
        "layer_height_mm": "layer_height",
    }
    for a, b in alias.items():
        v[a] = v[b]
    # the extra heaters: {chamber_temp}, {tool1_temp}...
    for h in heaters(slug, s):
        if h.get("key"):
            v[f"{h['key']}_temp"] = int(round(float(h.get("temp") or 0)))
    return v


def fill_template(text, slug, s, max_z=0.0):
    """Replace {name} / [name] / {name[0]} placeholders. Returns (lines,
    unknown placeholder names). Conditionals ({if ...}) are not evaluated:
    they are reported as unknown."""
    import re
    vals = placeholder_values(slug, s, max_z)
    unknown = set()

    def sub(m):
        name = m.group(2)
        if name in vals:
            return str(vals[name])
        unknown.add(name)
        return m.group(0)

    out = re.sub(r"([\{\[])\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:\[\s*\w+\s*\])?\s*([\}\]])",
                 lambda m: sub(m) if (m.group(1) + m.group(3)) in ("{}", "[]") else m.group(0),
                 text)
    if re.search(r"\{\s*(if|elsif|else|endif)\b", text):
        unknown.add("{if ...} conditionals")
    return out.splitlines(), sorted(unknown)


def retemper(lines, orig_nozzle, orig_bed, s):
    """In start gcode taken from a sliced file, swap the temperatures that
    file was sliced with for the current ones (exact matches only, so a
    deliberate 'preheat to 140' stays)."""
    import re
    tn = int(round(s.get("nozzle_temp_first", 210)))
    tb = int(round(s.get("bed_temp_first", 60)))
    out = []
    for ln in lines:
        code = ln.split(";", 1)[0]
        m = re.match(r"\s*(M104|M109|M140|M190)\b.*?\bS(\d+(?:\.\d+)?)", code)
        if m:
            val = float(m.group(2))
            if m.group(1) in ("M104", "M109") and orig_nozzle and abs(val - orig_nozzle) < 0.5:
                ln = ln.replace("S" + m.group(2), f"S{tn}", 1)
            elif m.group(1) in ("M140", "M190") and orig_bed and abs(val - orig_bed) < 0.5:
                ln = ln.replace("S" + m.group(2), f"S{tb}", 1)
        out.append(ln)
    return out


def gcode_status(slug):
    """How far the start/end gcode for this printer can be trusted.

    Returns {"verified": bool, "start": "user"|"sliced"|"generic", "text": ...}.
    Only gcode the user supplied (typed in, or taken from a file their own
    slicer made for this machine) counts as verified; the built-in template
    is a generic sequence nobody has run on this exact printer.
    """
    p = get(slug)
    src = p.get("start_source") or ("user" if p.get("start_gcode") else "generic")
    has_end = bool(p.get("end_gcode"))
    if src == "vendor" and p.get("start_gcode"):
        return {"verified": False, "start": "vendor",
                "text": f"Start/end G-code: the sequence {p.get('vendor', 'the maker')}'s own "
                        "slicer profiles use (heat, home), not yet run on this printer from "
                        "GCODE_GEN."}
    if src == "imported" and p.get("start_gcode"):
        return {"verified": True, "start": "imported",
                "text": "Start/end G-code: from your imported slicer profile"
                        + (f" ({p['imported_from']})." if p.get("imported_from") else ".")}
    if p.get("start_gcode") and has_end:
        how = "taken from a file sliced for this printer" if src == "sliced" else "your own"
        return {"verified": True, "start": src,
                "text": f"Start/end G-code: {how}."}
    if p["firmware"] == "bambu":
        prof = bambu_profile(slug)
        if prof:
            return {"verified": True, "start": "bambu_studio",
                    "text": f"Start/end G-code: Bambu Studio's own (profile '{prof}'), with its "
                            "calibration, filament load and per-layer G-code."}
        return {"verified": False, "start": "generic",
                "text": "Generic start G-code: heat, home, level, purge. It does NOT run Bambu's "
                        "own calibration (nozzle wipe, flow and vibration calibration)."}
    return {"verified": False, "start": "generic",
            "text": "Generic start G-code (heat, home, level, purge), not tested on this printer."}


def extract_start_end(lines):
    """Start and end gcode of a sliced file (lines without newlines), the way
    the merger splits a reference. Returns dict(start, end, nozzle, bed,
    printer) -- nozzle/bed are the first-layer temperatures it was sliced
    with (for retemper)."""
    m = load_merger()

    class _Stub:
        report = {}
        reference_file = type("N", (), {"name": "reference"})()

        def log(self, *a, **k):
            pass

    bambu = any("EXECUTABLE_BLOCK_START" in l for l in lines[:4000])
    data = (m.GCodeMerger._parse_reference_bambu(_Stub(), lines) if bambu
            else m.GCodeMerger._parse_reference_marlin(_Stub(), lines))
    start = [l.rstrip("\r\n") for l in data["executable_start"]
             if "EXECUTABLE_BLOCK_START" not in l]
    end = [l.rstrip("\r\n") for l in data["executable_end"]
           if "EXECUTABLE_BLOCK_END" not in l]
    # drop progress lines: the export writes its own
    start = [l for l in start if not l.strip().startswith("M73 ")]
    end = [l for l in end if not l.strip().startswith("M73 ")]

    # the filament this file prints with (Bambu: the AMS slot it selects);
    # per-filament settings are lists, one value per slot
    import re
    slot = 0
    for l in start:
        mm = re.match(r"\s*M620\s+S(\d+)A", l)
        if mm:
            slot = int(mm.group(1))
            break

    def conf(*keys):
        for k in keys:
            needle = "; " + k
            for s_ in lines:
                t = s_.strip()
                if t.startswith(needle) and "=" in t:
                    head, _, val = t.partition("=")
                    if head.strip() == needle:
                        vals = [v.strip() for v in val.split(";")[0].split(",")]
                        try:
                            return float(vals[slot] if slot < len(vals) else vals[0])
                        except ValueError:
                            pass
        return None
    noz = conf("nozzle_temperature_initial_layer", "first_layer_temperature")
    bed = conf("bed_temperature_initial_layer_single", "first_layer_bed_temperature",
               "bed_temperature_initial_layer")
    if noz is None:   # Cura: the first M109 / M190 in the start
        import re
        for l in start:
            mm = re.match(r"\s*M109\b.*?\bS(\d+)", l)
            if mm:
                noz = float(mm.group(1))
                break
    if bed is None:
        import re
        for l in start:
            mm = re.match(r"\s*M190\b.*?\bS(\d+)", l)
            if mm:
                bed = float(mm.group(1))
                break
    det = detect_from_lines(lines)
    return {"start": start, "end": end, "nozzle": noz, "bed": bed,
            "printer": det.get("slug"), "bambu": bambu}


def start_gcode(slug, s):
    """Lines of a standalone start sequence. s: dict of resolved settings."""
    p = get(slug)
    if p.get("start_gcode"):
        if p.get("start_source") == "sliced":
            lines = p["start_gcode"].splitlines()
            t = p.get("temps_in_start") or {}
            return retemper(lines, t.get("nozzle"), t.get("bed"), s)
        return fill_template(p["start_gcode"], slug, s)[0]
    fw = p["firmware"]
    geo = machine_geometry(slug, s)
    bx, by = geo[0], geo[1]
    T0 = int(round(s["nozzle_temp_first"]))
    B0 = int(round(s["bed_temp_first"]))
    level = leveling_command(slug) if s.get("bed_leveling") else ""
    extra = heaters(slug, s)
    out = [f"; ---- GCODE_GEN start ({p['label']}, {fw}) ----",
           "G90 ; absolute positioning", "M83 ; relative extrusion"]
    if B0 > 0:
        out.append(f"M140 S{B0} ; bed")
    # extra heaters (chamber, barrel...) start first: they are the slowest
    for h in extra:
        t = float(h.get("temp") or 0)
        if t > 0 and h.get("set"):
            out.append(f"{_cmd(h['set'], t)} ; {h.get('label', h.get('key'))}")

    def warm(t):
        # the nozzle warms below oozing while the bed heats; nothing when unheated
        return [f"M104 S{t}"] if t > 0 else []

    def wait_bed():
        return [f"M190 S{B0} ; wait for bed"] if B0 > 0 else []

    def wait_nozzle(comment=""):
        return [f"M104 S{T0}", f"M109 S{T0}{comment}"] if T0 > 0 else []

    if fw == "bambu":
        out += ["M220 S100 ; reset feedrate", "M221 S100 ; reset flow"]
        out += [f"{l} ; warm the nozzle without oozing" for l in warm(min(T0, 150))]
        out += wait_bed() + ["G28 ; home"]
        out += [level] if level else []
        out += wait_nozzle(" ; wait for nozzle")
    elif fw in ("prusa_buddy", "prusa_einsy"):
        out += warm(min(T0, 170)) + wait_bed() + ["G28 W ; home without mesh"]
        out += [level] if level else []
        out += wait_nozzle()
    elif fw == "rrf":
        out += wait_bed() + ["G28"]
        out += [level] if level else []
        out += [f"M109 S{T0}"] if T0 > 0 else []
    else:  # marlin / klipper / unknown
        out += warm(min(T0, 150)) + wait_bed() + ["G28"]
        out += [level] if level else []
        out += wait_nozzle()
    for h in extra:
        t = float(h.get("temp") or 0)
        if t > 0 and h.get("wait"):
            out.append(f"{_cmd(h['wait'], t)} ; wait: {h.get('label', h.get('key'))}")
    out += ["M83", "G92 E0"]
    if s.get("purge", True):
        style = prime_style(slug, s)
        if style == "arc":
            out += _purge_arc(s, geo)
        elif style == "line":
            out += _purge_line(bx, by, s, p.get("exclude") or [], geo)
    out += ["M106 S0 ; part fan off for the first layer",
            "; ---- GCODE_GEN start end ----"]
    return out


def end_gcode(slug, s, max_z):
    p = get(slug)
    if p.get("end_gcode"):
        return fill_template(p["end_gcode"], slug, s, max_z)[0]
    fw = p["firmware"]
    geo = machine_geometry(slug, s)
    bx, by, shape = geo[0], geo[1], geo[2]
    height = float(s.get("printable_height") or p["height"])
    park_z = min(max(max_z + 20.0, 30.0), height)
    if shape == "round":
        # front of the circle, a little inside the rim (a corner is off the bed)
        px, py = _to_machine(geo, bx / 2.0, by / 2.0 - 0.8 * by / 2.0)
    else:
        px, py = _to_machine(geo, min(10.0, bx), min(by - 10.0, by))
    out = ["; ---- GCODE_GEN end ----",
           "M400",
           "G1 E-1.5 F2100 ; retract",
           f"G1 Z{park_z:.2f} F900 ; lift clear of the print",
           f"G1 X{px:.1f} Y{py:.1f} F{s['travel_speed'] * 60:.0f} ; park"]
    out += heaters_off_lines(slug, s) + ["M106 S0 ; fan off"]
    if fw == "bambu":
        out += ["M106 P2 S0", "M106 P3 S0"]
    if fw in ("marlin", "prusa_buddy", "prusa_einsy", "bambu", "unknown"):
        out += ["M84 ; motors off"]
    elif fw == "klipper":
        out += ["M84"]
    out += ["; ---- GCODE_GEN end end ----"]
    return out


def pause_gcode(slug):
    p = get(slug)
    if p.get("pause_gcode"):
        return p["pause_gcode"]
    return firmware(p["firmware"]).get("pause_gcode")


FIRMWARES = (("bambu", "Bambu Lab"), ("marlin", "Marlin"), ("klipper", "Klipper"),
             ("prusa_buddy", "Prusa (Buddy)"), ("prusa_einsy", "Prusa (Einsy)"),
             ("rrf", "RepRapFirmware"))
