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


def _load_vendor(name, alias):
    """Import a vendored module under a private name, and also under the name
    the merger imports it by, so 'import printer_profiles' inside the merger
    finds this copy and never a stray one on sys.path."""
    if alias in sys.modules:
        return sys.modules[alias]
    spec = importlib.util.spec_from_file_location(alias, os.path.join(_VENDOR, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


profiles = _load_vendor("printer_profiles", "gcode_gen_printer_profiles")


def load_merger():
    """The vendored GCodeMerger module. 'printer_profiles' is bound to the
    vendored copy for the duration of the import."""
    prev = sys.modules.get("printer_profiles")
    sys.modules["printer_profiles"] = profiles
    try:
        return _load_vendor("gcode_merger", "gcode_gen_gcode_merger")
    finally:
        if prev is not None:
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
    "bambu_h2d": {"model_id": "O1D"},         # best known
    "bambu_h2s": {"model_id": "O1S"},         # best known
}

# Printers missing from the shared registry. Kept here (not in the vendored
# file) so the CustomGcode repo stays the single source for what it has.
ADDED = {
    "bambu_p2s": {"label": "Bambu Lab P2S", "vendor": "Bambu Lab",
                  "bed": (256, 256), "height": 256, "firmware": "bambu",
                  "aliases": ["Bambu Lab P2S", "P2S"]},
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
USER_FILE = None

# fields a user printer may set
USER_FIELDS = ("label", "vendor", "bed", "height", "firmware", "model_id", "exclude",
               "nozzle", "start_gcode", "end_gcode", "pause_gcode", "based_on",
               "start_source", "temps_in_start")


def set_user_file(path):
    """Where the user's printers live; loads them."""
    global USER_FILE
    USER_FILE = path
    load_user()


def load_user():
    import json
    global PRINTERS
    USER.clear()
    if USER_FILE and os.path.exists(USER_FILE):
        try:
            with open(USER_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            for slug, p in (data.get("printers") or {}).items():
                USER[slug] = {k: p[k] for k in USER_FIELDS if k in p}
        except Exception as e:  # a broken file must not take the add-on down
            print("GCODE_GEN: could not read", USER_FILE, e)
    PRINTERS = all_printers()
    return PRINTERS


def save_user():
    import json
    if not USER_FILE:
        raise RuntimeError("No place to save printers (user folder unknown)")
    os.makedirs(os.path.dirname(USER_FILE), exist_ok=True)
    tmp = USER_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "printers": USER}, f, indent=2)
    os.replace(tmp, USER_FILE)


def put_user(slug, fields):
    """Add or replace a user printer (or a built-in's customisation)."""
    global PRINTERS
    USER[slug] = {k: fields[k] for k in USER_FIELDS if k in fields}
    save_user()
    PRINTERS = all_printers()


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

def _purge_line(bed_x, bed_y, s, exclude):
    """Two passes along the front edge, clear of an exclusion corner."""
    x0 = 20.0
    for (ex, ey) in exclude:
        x0 = max(x0, float(ex) + 2.0)
    x1 = min(bed_x - 20.0, x0 + 120.0)
    y = 2.0 if not exclude else 1.0
    return [
        f"G1 Z5 F1200 ; lift",
        f"G1 X{x0:.1f} Y{y:.1f} F{s['travel_speed'] * 60:.0f} ; to purge start",
        f"G1 Z{s['first_layer_height']:.2f} F600",
        "G92 E0",
        f"G1 X{x1:.1f} E{(x1 - x0) * 0.06:.3f} F1500 ; purge line",
        f"G1 Y{y + 0.6:.1f} F1500",
        f"G1 X{x0 + 10:.1f} E{(x1 - x0 - 10) * 0.03:.3f} F2400 ; purge line back",
        "G92 E0",
        "G1 E-0.5 F2100 ; small retraction",
        "G1 Z2 F1200",
    ]


# ---- the user's own start / end gcode -------------------------------------

def placeholder_values(slug, s, max_z=0.0):
    p = get(slug)
    v = {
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
    }
    for a, b in alias.items():
        v[a] = v[b]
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
    if p.get("start_gcode") and has_end:
        how = "taken from a file sliced for this printer" if src == "sliced" else "your own"
        return {"verified": True, "start": src,
                "text": f"Start/end G-code: {how}."}
    if p["firmware"] == "bambu":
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
    bx, by = p["bed"]
    T0 = int(round(s["nozzle_temp_first"]))
    B0 = int(round(s["bed_temp_first"]))
    out = [f"; ---- GCODE_GEN start ({p['label']}, {fw}) ----",
           "G90 ; absolute positioning", "M83 ; relative extrusion",
           f"M140 S{B0} ; bed"]
    if fw == "bambu":
        out += [
            "M220 S100 ; reset feedrate", "M221 S100 ; reset flow",
            f"M104 S{min(T0, 150)} ; warm the nozzle without oozing",
            f"M190 S{B0} ; wait for bed",
            "G28 ; home",
        ]
        if s.get("bed_leveling"):
            out += ["G29 ; bed leveling"]
        out += [f"M104 S{T0}", f"M109 S{T0} ; wait for nozzle"]
    elif fw == "klipper":
        out += [f"M104 S{min(T0, 150)}", f"M190 S{B0}", "G28"]
        if s.get("bed_leveling"):
            out += ["BED_MESH_CALIBRATE"]
        out += [f"M104 S{T0}", f"M109 S{T0}"]
    elif fw in ("prusa_buddy", "prusa_einsy"):
        out += [f"M104 S170", f"M190 S{B0}", "G28 W ; home without mesh"]
        if s.get("bed_leveling"):
            out += ["G29 ; mesh bed leveling"]
        out += [f"M104 S{T0}", f"M109 S{T0}"]
    elif fw == "rrf":
        out += [f"M190 S{B0}", "G28"]
        if s.get("bed_leveling"):
            out += ["G29 S1 ; load height map"]
        out += [f"M109 S{T0}"]
    else:  # marlin / unknown
        out += [f"M104 S{min(T0, 150)}", f"M190 S{B0}", "G28"]
        if s.get("bed_leveling"):
            out += ["G29 ; auto bed leveling"]
        out += [f"M104 S{T0}", f"M109 S{T0}"]
    out += ["M83", "G92 E0"]
    if s.get("purge", True):
        out += _purge_line(bx, by, s, p.get("exclude") or [])
    out += ["M106 S0 ; part fan off for the first layer",
            "; ---- GCODE_GEN start end ----"]
    return out


def end_gcode(slug, s, max_z):
    p = get(slug)
    if p.get("end_gcode"):
        return fill_template(p["end_gcode"], slug, s, max_z)[0]
    fw = p["firmware"]
    bx, by = p["bed"]
    height = float(s.get("printable_height") or p["height"])
    park_z = min(max(max_z + 20.0, 30.0), height)
    out = ["; ---- GCODE_GEN end ----",
           "M400",
           "G1 E-1.5 F2100 ; retract",
           f"G1 Z{park_z:.2f} F900 ; lift clear of the print",
           f"G1 X{min(10.0, bx):.1f} Y{min(by - 10.0, by):.1f} F{s['travel_speed'] * 60:.0f} ; park",
           "M104 S0 ; nozzle off", "M140 S0 ; bed off", "M106 S0 ; fan off"]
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
