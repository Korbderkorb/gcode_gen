"""Nozzles, tools and material changes: how a printer switches material.

Every printer has a TOOL SETUP (printers.tool_setup):

    kind      single    one nozzle, one material
              filament  one nozzle with a filament changer (Bambu AMS, Prusa
                        MMU, ERCF): every change unloads, loads and purges
              dual      two nozzles (Bambu H2D / H2C, IDEX, dual extruders);
                        each may have a filament changer of its own
              changer   a tool changer with N tools (Prusa XL, Bambu H3C)
    count     nozzles / tools
    change    the material change G-code, a TEMPLATE in the slicers' own
              language (core.macro): Bambu Lab's change_filament_gcode,
              PrusaSlicer's toolchange_gcode, or a generic T-command one
    start/end optional templates for a multi-material start (every nozzle
              used is heated and checked) and end
    config    the variables those templates read (filament lists, machine
              values), from the slicer profile or a sliced file
    areas     the X range each nozzle reaches (H2D: left 0..325, right 25..350)
    offsets   nozzle offsets (firmware applies them unless apply_offsets)
    idle      what the nozzles not printing do: lifted (by idle_lift mm),
              parked (out of the way) or fixed (at their offset, same height)
    times     switch_time (another nozzle), change_time (unload + load)

Where a template comes from, best first:
1. a file sliced for the printer (.gcode.3mf / .gcode): its config holds
   the templates and every variable (Printer > Edit > Take from a Sliced File)
2. the slicer installed on this computer (BambuStudio / PrusaSlicer profile)
3. a generic T-command template (any Marlin / Klipper / RRF multi-tool)

No bpy in here.
"""

import glob
import json
import math
import os
import re

from . import macro

KINDS = (("single", "Single Nozzle", "One nozzle, one material at a time"),
         ("filament", "Filament Changer", "One nozzle with a filament changer (AMS, MMU, ERCF): "
                                          "every change unloads, loads and purges"),
         ("dual", "Two Nozzles", "Two nozzles (H2D, H2C, IDEX, dual extruder); each may also have "
                                 "a filament changer"),
         ("changer", "Tool Changer", "A tool changer with several tools (Prusa XL, Bambu H3C)"))
IDLE = (("lifted", "Lifted", "The nozzles not printing are lifted (H2D)"),
        ("parked", "Parked", "The nozzles not printing are parked away from the print (IDEX, "
                             "tool changers)"),
        ("fixed", "Fixed", "The nozzles not printing stay beside the active one, at the same "
                           "height (simple dual extruders)"))

FILAMENT_AREA_175 = math.pi / 4.0 * 1.75 ** 2

# Bambu Lab's own minimum and portion sizes for a purge (BambuStudio
# GCode.cpp: g_min_purge_volume, g_purge_volume_one_time, g_max_flush_count)
MIN_PURGE_MM3 = 100.0
PURGE_PORTION_MM3 = 135.0
MAX_PORTIONS = 4

# ---- generic templates (core.macro language, PrusaSlicer variable names) --
GENERIC_TOOLCHANGE = """; GCODE GEN tool change T{previous_extruder} -> T{next_extruder}
G1 Z{min(max_layer_z + 2, max_print_height)} F1200 ; lift clear of the print
{if standby_temperature_delta != 0}M104 T{previous_extruder} S{old_filament_temp + standby_temperature_delta} ; standby
{endif}T{next_extruder}
M109 T{next_extruder} S{new_filament_temp} ; wait for the new nozzle
"""
GENERIC_FILAMENT_CHANGE = """; GCODE GEN filament change {previous_extruder} -> {next_extruder}
G1 Z{min(max_layer_z + 2, max_print_height)} F1200 ; lift clear of the print
G1 X{purge_x} Y{purge_y} F{travel_speed * 60} ; to the purge spot
T{next_extruder}
M109 S{new_filament_temp}
G1 E{flush_length} F{new_filament_e_feedrate} ; purge the old material
G1 E-{retract_length_toolchange} F2400
"""

# ---- per printer defaults (the rest comes from the slicer profile) --------
# areas: the X range each nozzle reaches, from BambuStudio's
# extruder_printable_area; idle_lift: its extruder_height_gap (how far the
# idle nozzle sits above the printing one: an assumption, measure yours).
_BAMBU_SINGLE = {"kind": "filament", "count": 1, "style": "bambu", "source": "bambu_studio",
                 "idle": "lifted", "idle_lift": 0.0, "change_time": 57.0}
# times from BambuStudio's machine profiles (02.05): machine_switch_extruder_time,
# machine_load_filament_time + machine_unload_filament_time
BUILTIN = {
    "bambu_x1c": dict(_BAMBU_SINGLE, profile="Bambu Lab X1 Carbon 0.4 nozzle"),
    "bambu_x1": dict(_BAMBU_SINGLE, profile="Bambu Lab X1 0.4 nozzle"),
    "bambu_x1e": dict(_BAMBU_SINGLE, profile="Bambu Lab X1E 0.4 nozzle"),
    "bambu_p1p": dict(_BAMBU_SINGLE, profile="Bambu Lab P1P 0.4 nozzle"),
    "bambu_p1s": dict(_BAMBU_SINGLE, profile="Bambu Lab P1S 0.4 nozzle"),
    "bambu_p2s": dict(_BAMBU_SINGLE, profile="Bambu Lab P2S 0.4 nozzle"),
    "bambu_a1": dict(_BAMBU_SINGLE, profile="Bambu Lab A1 0.4 nozzle"),
    "bambu_a1_mini": dict(_BAMBU_SINGLE, profile="Bambu Lab A1 mini 0.4 nozzle"),
    "bambu_h2s": dict(_BAMBU_SINGLE, profile="Bambu Lab H2S 0.4 nozzle"),
    "bambu_h2d": {"kind": "dual", "count": 2, "style": "bambu", "source": "bambu_studio",
                  "profile": "Bambu Lab H2D 0.4 nozzle", "filament_changer": True,
                  "areas": [[0.0, 325.0], [25.0, 350.0]], "offsets": [[0.0, 0.0], [25.0, 0.0]],
                  "idle": "lifted", "idle_lift": 5.0, "names": ["Left", "Right"],
                  "switch_time": 5.6, "change_time": 60.0},
    "bambu_h2d_pro": {"kind": "dual", "count": 2, "style": "bambu", "source": "bambu_studio",
                      "profile": "Bambu Lab H2D Pro 0.4 nozzle", "filament_changer": True,
                      "areas": [[0.0, 325.0], [25.0, 350.0]], "offsets": [[0.0, 0.0], [25.0, 0.0]],
                      "idle": "lifted", "idle_lift": 5.0, "names": ["Left", "Right"],
                      "switch_time": 5.6, "change_time": 60.0},
    # H2C: a left nozzle and a rack of 6 on the right extruder (Bambu Studio
    # 2.09: extruder_max_nozzle_count 1, 6). Nozzle = tool; 'extruders' says
    # which extruder each sits on (filament_map = extruder + 1)
    "bambu_h2c": {"kind": "changer", "count": 7, "style": "bambu", "source": "bambu_studio",
                  "profile": "Bambu Lab H2C 0.4 nozzle", "filament_changer": True,
                  "extruders": [0, 1, 1, 1, 1, 1, 1],
                  "areas": [[0.0, 325.0]] + [[25.0, 330.0]] * 6,
                  "offsets": [[0.0, 0.0]] + [[25.0, 0.0]] * 6,
                  "idle": "lifted", "idle_lift": 5.0,
                  "names": ["Left"] + [f"Right {i}" for i in range(1, 7)],
                  "dynamic_nozzles": True,
                  "switch_time": 5.0, "change_time": 30.0},
    # Bambu Studio 2.09 printers (model ids, sizes, times from its profiles)
    "bambu_x2d": {"kind": "dual", "count": 2, "style": "bambu", "source": "bambu_studio",
                  "profile": "Bambu Lab X2D 0.4 nozzle", "filament_changer": True,
                  "areas": [[0.0, 256.0], [20.5, 256.0]], "offsets": [[0.0, 0.0], [20.5, 0.0]],
                  "idle": "lifted", "idle_lift": 7.0, "names": ["Left", "Right"],
                  "switch_time": 5.0, "change_time": 58.0},
    "bambu_h3c": {"kind": "changer", "count": 9, "style": "bambu", "source": "bambu_studio",
                  "profile": "Bambu Lab H3C 0.4 nozzle", "filament_changer": True,
                  "extruders": [0] * 9, "idle": "parked",
                  "names": [f"Nozzle {i}" for i in range(1, 10)], "dynamic_nozzles": True,
                  "switch_time": 4.0, "change_time": 43.0},
    "bambu_p3c": {"kind": "changer", "count": 7, "style": "bambu", "source": "bambu_studio",
                  "profile": "Bambu Lab P3C 0.4 nozzle", "filament_changer": True,
                  "extruders": [0] * 7, "idle": "parked",
                  "names": [f"Nozzle {i}" for i in range(1, 8)], "dynamic_nozzles": True,
                  "switch_time": 4.0, "change_time": 43.0},
    "bambu_a2l": dict(_BAMBU_SINGLE, profile="Bambu Lab A2L 0.4 nozzle", change_time=23.0),
    "prusa_xl": {"kind": "changer", "count": 5, "style": "prusa", "source": "prusa_slicer",
                 "profile": "Original Prusa XL - 5T 0.4 nozzle", "idle": "parked",
                 "switch_time": 20.0},
    "snapmaker_j1": {"kind": "dual", "count": 2, "style": "tcode", "source": "generic",
                     "idle": "parked", "switch_time": 10.0, "names": ["Left", "Right"]},
}

DEFAULTS = {"kind": "single", "count": 1, "style": "tcode", "source": "generic",
            "change_gcode": None, "start_gcode": None, "end_gcode": None, "layer_gcode": None,
            "config": {},
            "offsets": None, "apply_offsets": False, "areas": None, "idle": "parked",
            "idle_lift": 0.0, "switch_time": 10.0, "change_time": 60.0,
            "filament_changer": False, "purge_xy": [5.0, 5.0], "profile": None,
            "names": None, "standby_delta": 0.0, "extruders": None}


def setup_for(printer, slug=None):
    """The tool setup of a printer profile dict: its own 'tools' field over
    the built-in defaults for its slug over the generic ones."""
    out = dict(DEFAULTS)
    if slug in BUILTIN:
        out.update(BUILTIN[slug])
    own = printer.get("tools") if printer else None
    if own:
        out.update({k: v for k, v in own.items() if v is not None})
    n = max(int(out.get("count") or 1), 1)
    if out["kind"] in ("single", "filament"):
        n = 1
    out["count"] = n
    offs = list(out.get("offsets") or [])
    out["offsets"] = [list(map(float, offs[i])) if i < len(offs) else [0.0, 0.0] for i in range(n)]
    areas = list(out.get("areas") or [])
    out["areas"] = [list(map(float, areas[i])) if i < len(areas) and areas[i] else None
                    for i in range(n)]
    ex = list(out.get("extruders") or [])
    if len(ex) < n:
        # by default every nozzle is its own extruder (dual), or all on one
        ex = [i if out["kind"] == "dual" else (ex[0] if ex else 0) for i in range(n)] \
            if not ex else ex + [ex[-1]] * (n - len(ex))
    out["extruders"] = [int(x) for x in ex[:n]]
    names = list(out.get("names") or [])
    out["names"] = [names[i] if i < len(names) else (f"T{i}" if n > 1 else "Nozzle")
                    for i in range(n)]
    return out


def multi_capable(setup):
    return setup["kind"] != "single"


# --------------------------------------------------------------------------
# Slicer profiles installed on this computer
# --------------------------------------------------------------------------

def _candidates_bambu():
    env = os.environ
    out = []
    for base in (env.get("APPDATA"), os.path.expanduser("~/Library/Application Support"),
                 os.path.expanduser("~/.config")):
        if base:
            out.append(os.path.join(base, "BambuStudio", "system", "BBL"))
    for base in (env.get("ProgramFiles", r"C:\Program Files"), env.get("ProgramW6432")):
        if base:
            out.append(os.path.join(base, "Bambu Studio", "resources", "profiles", "BBL"))
    out.append("/Applications/BambuStudio.app/Contents/Resources/profiles/BBL")
    out.append("/usr/share/BambuStudio/profiles/BBL")
    return out


def bambu_profiles_dir(extra=None):
    """The newest BambuStudio profile folder (BBL) found, or None. The
    user's system folder is updated online and wins when both exist."""
    found = [d for d in ([extra] if extra else []) + _candidates_bambu()
             if d and os.path.isdir(os.path.join(d, "machine"))]
    if not found:
        return None

    def version(d):
        try:
            with open(os.path.join(os.path.dirname(d), "BBL.json"), encoding="utf-8") as f:
                v = json.load(f).get("version", "0")
            return tuple(int(x) for x in re.findall(r"\d+", v))
        except Exception:
            return (0,)
    return max(found, key=version)


_CACHE = {}


def _load_bambu(folder, kind, name, depth=0):
    key = (folder, kind, name)
    if key in _CACHE:
        return dict(_CACHE[key])
    p = os.path.join(folder, kind, name + ".json")
    if not os.path.exists(p) or depth > 12:
        raise FileNotFoundError(f"BambuStudio profile '{name}' not found in {folder}")
    with open(p, encoding="utf-8") as f:
        d = json.load(f)
    out = {}
    if d.get("inherits"):
        out.update(_load_bambu(folder, kind, d["inherits"], depth + 1))
    out.update({k: v for k, v in d.items() if k != "include"})
    for inc in d.get("include") or []:
        try:
            sub = _load_bambu(folder, kind, inc, depth + 1)
            out.update({k: v for k, v in sub.items()
                        if k not in ("name", "inherits", "instantiation", "type", "from",
                                     "setting_id")})
        except FileNotFoundError:
            pass
    out.pop("inherits", None)
    _CACHE[key] = dict(out)
    return out


def bambu_machine(name, folder=None):
    folder = folder or bambu_profiles_dir()
    if not folder:
        raise FileNotFoundError("Bambu Studio is not installed on this computer")
    return _load_bambu(folder, "machine", name)


def _short_model(model):
    """'Bambu Lab X1 Carbon' -> 'X1C', as BambuStudio names its profiles."""
    short = str(model).replace("Bambu Lab ", "").replace("X1 Carbon", "X1C").replace(" ", "")
    return {"H2DPro": "H2DP", "A1mini": "A1M"}.get(short, short)


_PRESETS = {}


def bambu_filament_presets(model, folder=None):
    """Bambu Studio's filament presets this printer model can use (its
    0.4 mm nozzle: the preset's compatible_printers): [(name shown, profile
    name)], e.g. ('Bambu PLA Basic', 'Bambu PLA Basic @BBL X1C'). Read once
    per model."""
    import glob
    folder = folder or bambu_profiles_dir()
    if not folder:
        return []
    key = (folder, model)
    if key in _PRESETS:
        return _PRESETS[key]
    want = f"{model} 0.4 nozzle"
    found = {}
    for path in glob.glob(os.path.join(folder, "filament", "**", "*.json"), recursive=True):
        try:
            with open(path, encoding="utf-8") as f:
                j = json.load(f)
        except (OSError, ValueError):
            continue
        if str(j.get("instantiation", "true")).lower() == "false":
            continue
        if want not in (j.get("compatible_printers") or []):
            continue
        n = j.get("name") or os.path.splitext(os.path.basename(path))[0]
        shown = n.split(" @")[0]
        # the preset made for this model wins over a shared one
        rank = 0 if _short_model(model) in n else 1
        if shown not in found or rank < found[shown][1]:
            found[shown] = (n, rank)
    out = sorted(((k, v[0]) for k, v in found.items()), key=lambda kv: kv[0].lower())
    _PRESETS[key] = out
    return out


def bambu_preset_values(profile, folder=None):
    """What a filament preset sets (0.17, AMS slots): type, Bambu's preset
    id (tray_info_idx, the id the AMS reads from a Bambu spool's tag),
    temperatures (textured PEI plate), density, flow limit, vendor."""
    j = _load_bambu(folder or bambu_profiles_dir(), "filament", profile)

    def first(k, d=None):
        v = j.get(k)
        if isinstance(v, list):
            v = v[0] if v else None
        if v in (None, ""):
            return d
        try:
            return float(v)
        except (TypeError, ValueError):
            return v
    bed = first("textured_plate_temp") or first("hot_plate_temp", 60.0)
    bed1 = first("textured_plate_temp_initial_layer") or first("hot_plate_temp_initial_layer", bed)
    noz = first("nozzle_temperature", 220.0)
    return {"type": str(first("filament_type", "PLA")), "filament_id": str(j.get("filament_id") or ""),
            "nozzle_temp": int(round(noz)),
            "nozzle_temp_first": int(round(first("nozzle_temperature_initial_layer", noz))),
            "bed_temp": int(round(bed)), "bed_temp_first": int(round(bed1)),
            "density": float(first("filament_density", 1.24)),
            "max_volumetric": float(first("filament_max_volumetric_speed", 12.0)),
            "fan": min(max(float(first("fan_max_speed", 100.0)) / 100.0, 0.0), 1.0),
            "vendor": str(first("filament_vendor", "") or "")}


def generic_filament_id(ftype, model, folder=None):
    """Bambu's id of the 'Generic <type>' preset ('GFL99' for PLA), '' when
    there is none (what Bambu Studio writes for a generic filament)."""
    try:
        return str(bambu_filament(ftype, model, folder).get("filament_id") or "")
    except Exception:
        return ""


def bambu_filament(ftype, model, folder=None):
    """A BambuStudio filament profile for a material type on a printer
    model ('Bambu Lab H2D'): 'Generic <type> @BBL <short>' where it exists."""
    folder = folder or bambu_profiles_dir()
    if not folder:
        return {}
    short = _short_model(model)
    base = {"PLA-WOOD": "PLA", "WOOD": "PLA", "CLAY": "PLA"}.get(ftype.upper(), ftype.upper())
    names = [f"Generic {base} @BBL {short}", f"Generic {base} @BBL {short} 0.4 nozzle",
             f"Generic {base} @BBL X1C", f"Generic {base} @base", "Generic PLA @BBL X1C"]
    if ftype.upper() in ("PLA-WOOD", "WOOD"):
        names = [f"Bambu PLA Wood @BBL {short}", f"Bambu PLA Wood @BBL {short} 0.4 nozzle"] + names
    for n in names:
        try:
            return _load_bambu(folder, "filament", n)
        except FileNotFoundError:
            continue
    return {}


def prusa_ini():
    env = os.environ
    for base in (env.get("ProgramFiles", r"C:\Program Files"), env.get("ProgramW6432"),
                 "/Applications/Original Prusa Drivers/PrusaSlicer.app/Contents/Resources",
                 "/usr/share/PrusaSlicer"):
        if not base:
            continue
        for p in (os.path.join(base, "Prusa3D", "PrusaSlicer", "resources", "profiles", "PrusaResearch.ini"),
                  os.path.join(base, "profiles", "PrusaResearch.ini")):
            if os.path.exists(p):
                return p
    return None


def _ini_sections(path):
    key = ("ini", path)
    if key in _CACHE:
        return _CACHE[key]
    secs, cur = {}, None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.rstrip("\n")
            m = re.match(r"^\[(.+)\]\s*$", line)
            if m:
                cur = secs.setdefault(m.group(1), {})
                continue
            if cur is not None and " = " in line and not line.startswith("#"):
                k, _, v = line.partition(" = ")
                cur[k.strip()] = v
    _CACHE[key] = secs
    return secs


def prusa_printer(name, path=None):
    """A PrusaSlicer printer section with its 'inherits' chain resolved."""
    path = path or prusa_ini()
    if not path:
        raise FileNotFoundError("PrusaSlicer is not installed on this computer")
    secs = _ini_sections(path)

    def resolve(sec, depth=0):
        d = secs.get(sec)
        if d is None or depth > 12:
            return {}
        out = {}
        for parent in [p.strip() for p in d.get("inherits", "").split(";") if p.strip()]:
            out.update(resolve("printer:" + parent, depth + 1))
        out.update(d)
        return out
    d = resolve("printer:" + name)
    if not d:
        raise FileNotFoundError(f"PrusaSlicer printer '{name}' not found")
    return {k: macro.parse_config_value(v) for k, v in d.items()}


# --------------------------------------------------------------------------
# Templates from a sliced file
# --------------------------------------------------------------------------

def config_from_lines(lines, project_json=None):
    """Every '; key = value' setting a sliced file carries (BambuStudio and
    Orca in a CONFIG_BLOCK, PrusaSlicer at the end), as values for
    core.macro; a BambuStudio project_settings.config wins where given."""
    cfg = {}
    for l in lines:
        if l.startswith("; ") and " = " in l:
            k, _, v = l[2:].partition(" = ")
            k = k.strip()
            if re.match(r"^[a-z][a-z0-9_]*$", k):
                cfg[k] = macro.parse_config_value(v)
    if project_json:
        for k, v in project_json.items():
            if isinstance(v, (str, list, int, float)):
                cfg[k] = macro.parse_config_value(v)
    return cfg


_CHANGE_KEYS = ("change_filament_gcode", "toolchange_gcode")


def extract_from_file(lines, project_json=None):
    """What a sliced file says about material changes: the templates and
    the variables, or (for files without a config: Cura) the change block
    itself as written, made into a template. Returns a dict for the
    printer's 'tools' field (partial), with 'found' saying what was found."""
    cfg = config_from_lines(lines, project_json)
    out = {"config": {}, "found": []}
    change = None
    for k in _CHANGE_KEYS:
        v = cfg.get(k)
        if isinstance(v, str) and v.strip():
            change = v
            out["found"].append(k)
            break
    if change:
        out["change_gcode"] = change
        out["source"] = "sliced"
        for k in ("machine_start_gcode", "start_gcode"):
            if isinstance(cfg.get(k), str) and cfg[k].strip():
                out["start_gcode"] = cfg[k]
                out["found"].append(k)
                break
        for k in ("machine_end_gcode", "end_gcode"):
            if isinstance(cfg.get(k), str) and cfg[k].strip():
                out["end_gcode"] = cfg[k]
                out["found"].append(k)
                break
        if isinstance(cfg.get("layer_change_gcode"), str) and cfg["layer_change_gcode"].strip():
            out["layer_gcode"] = cfg["layer_change_gcode"]
            out["found"].append("layer_change_gcode")
    else:
        blk = _change_block_from_gcode(lines)
        if blk:
            out["change_gcode"] = blk
            out["source"] = "sliced"
            out["found"].append("change block (from the G-code)")
    # the variables, without the long templates and the per-object noise
    skip = set(_CHANGE_KEYS) | {"machine_start_gcode", "machine_end_gcode", "start_gcode",
                                "end_gcode", "layer_change_gcode", "time_lapse_gcode",
                                "printing_by_object_gcode", "template_custom_gcode",
                                "wrapping_detection_gcode", "before_layer_change_gcode",
                                "filament_start_gcode", "filament_end_gcode",
                                "machine_pause_gcode", "change_extrusion_role_gcode"}
    out["config"] = {k: v for k, v in cfg.items() if k not in skip}
    # what the file tells about the machine
    n_ext = _count_extruders(cfg)
    if "bambu" in str(cfg.get("printer_model", "")).lower() or "M620 S" in (change or ""):
        out["style"] = "bambu"
    elif change and "toolchange_gcode" in out["found"]:
        out["style"] = "prusa"
    if n_ext >= 2:
        out["kind"] = "changer" if n_ext > 2 else "dual"
        out["count"] = n_ext
        ar = cfg.get("extruder_printable_area")
        if isinstance(ar, list) and len(ar) >= n_ext:
            areas = []
            for a in ar[:n_ext]:
                pts = a if isinstance(a, list) else str(a).split(",")
                xs = [float(str(p).split("x")[0]) for p in pts if "x" in str(p)]
                areas.append([min(xs), max(xs)] if xs else None)
            out["areas"] = areas
    elif change and out.get("style") == "bambu":
        out["kind"] = "filament"
        out["count"] = 1
    for k, dst in (("machine_switch_extruder_time", "switch_time"),):
        try:
            if cfg.get(k) not in (None, ""):
                out[dst] = float(_first(cfg[k]))
        except (TypeError, ValueError):
            pass
    try:
        t = float(_first(cfg.get("machine_load_filament_time", 0))) + \
            float(_first(cfg.get("machine_unload_filament_time", 0)))
        if t > 0:
            out["change_time"] = t
    except (TypeError, ValueError):
        pass
    gap = cfg.get("extruder_height_gap")
    if gap not in (None, "") and n_ext >= 2:
        try:
            out["idle_lift"] = float(_first(gap))
            out["idle"] = "lifted"
        except (TypeError, ValueError):
            pass
    return out


def _first(v):
    return v[0] if isinstance(v, (list, tuple)) and v else v


def _count_extruders(cfg):
    for k in ("extruder_printable_area", "extruder_type", "nozzle_diameter", "extruder_offset"):
        v = cfg.get(k)
        if isinstance(v, list) and len(v) > 1:
            if k == "nozzle_diameter" and "filament_map" not in cfg and "toolchange_gcode" not in cfg:
                continue
            return len(v)
    return 1


def _change_block_from_gcode(lines):
    """For a file without its settings (Cura): the lines around the first
    tool change after the start, from the last extrusion before the T
    command to the first extrusion after it, with temperatures and tool
    numbers made into template variables."""
    tl = re.compile(r"^\s*T(\d+)\b")
    ext = re.compile(r"^\s*G[01]\b.*\bE[-+]?\d*\.?\d+")
    started = False
    for i, l in enumerate(lines):
        if not started:
            if re.match(r"^;\s*(LAYER:0|LAYER_CHANGE)", l):
                started = True
            continue
        m = tl.match(l)
        if not m:
            continue
        a = i
        while a > 0 and not ext.match(lines[a - 1]) and i - a < 40:
            a -= 1
        b = i + 1
        while b < len(lines) and not ext.match(lines[b]) and b - i < 40:
            b += 1
        nxt = int(m.group(1))
        block = []
        for s in lines[a:b]:
            s = re.sub(r"^(\s*)T%d\b" % nxt, r"\1T{next_extruder}", s)
            s = re.sub(r"\bT%d\b" % nxt, "T{next_extruder}", s)
            s = re.sub(r"^(\s*M10[49]\b.*?\bS)\d+(\.\d+)?", r"\1{new_filament_temp}", s)
            if re.match(r"^\s*G[01]\b.*\bX", s) and not ext.match(s):
                continue          # moves to where that file printed next
            block.append(s)
        return "; change block taken from a sliced file\n" + "\n".join(block) + "\n"
    return None


# --------------------------------------------------------------------------
# Loading a setup's templates
# --------------------------------------------------------------------------

def resolve_templates(setup, printer_label=""):
    """Fill change/start/end templates and the config from the installed
    slicer where the setup asks for it. Returns (setup, note): the note
    says where they came from or what is missing."""
    st = dict(setup)
    if st.get("change_gcode") and st.get("source") in ("sliced", "user"):
        return st, ("from a sliced file" if st["source"] == "sliced" else "your own template")
    src = st.get("source")
    if src == "bambu_studio" and st.get("profile"):
        try:
            d = bambu_machine(st["profile"])
        except FileNotFoundError as e:
            return st, f"{e}: load a file sliced for this printer instead"
        st["change_gcode"] = d.get("change_filament_gcode")
        st["start_gcode"] = d.get("machine_start_gcode")
        st["end_gcode"] = d.get("machine_end_gcode")
        st["layer_gcode"] = d.get("layer_change_gcode")
        # the printer's standard process profile underneath: process values
        # some templates read (accelerations, chamber options...)
        cfg = {}
        short = _short_model(d.get("printer_model", printer_label))
        for name in (f"0.20mm Standard @BBL {short}", f"0.20mm Standard @BBL {short} 0.4 nozzle",
                     "0.20mm Standard @BBL X1C"):
            try:
                proc = _load_bambu(bambu_profiles_dir(), "process", name)
            except (FileNotFoundError, TypeError):
                continue
            cfg.update({k: macro.parse_config_value(v) for k, v in proc.items()
                        if not k.endswith("_gcode")})
            break
        cfg.update({k: macro.parse_config_value(v) for k, v in d.items()
                    if not k.endswith("_gcode")})
        cfg.update(st.get("config") or {})
        st["config"] = cfg
        st.setdefault("model", d.get("printer_model", printer_label))
        st["model"] = d.get("printer_model", printer_label)
        try:
            st["switch_time"] = float(_first(cfg.get("machine_switch_extruder_time", st["switch_time"])))
            ct = float(_first(cfg.get("machine_load_filament_time", 0))) + \
                float(_first(cfg.get("machine_unload_filament_time", 0)))
            if ct > 0:
                st["change_time"] = ct
        except (TypeError, ValueError):
            pass
        return st, f"Bambu Studio profile '{st['profile']}'"
    if src == "prusa_slicer" and st.get("profile"):
        try:
            d = prusa_printer(st["profile"])
        except FileNotFoundError as e:
            return st, f"{e}: load a file sliced for this printer instead"
        st["change_gcode"] = d.get("toolchange_gcode") if isinstance(d.get("toolchange_gcode"), str) else None
        st["start_gcode"] = d.get("start_gcode") if isinstance(d.get("start_gcode"), str) else None
        st["end_gcode"] = d.get("end_gcode") if isinstance(d.get("end_gcode"), str) else None
        cfg = {k: v for k, v in d.items() if not k.endswith("_gcode")}
        cfg.update(st.get("config") or {})
        st["config"] = cfg
        return st, f"PrusaSlicer profile '{st['profile']}'"
    if not st.get("change_gcode"):
        st["change_gcode"] = (GENERIC_FILAMENT_CHANGE if st["kind"] == "filament"
                              else GENERIC_TOOLCHANGE)
        return st, "generic T-command template (not tested on this printer)"
    return st, "your own template"


# --------------------------------------------------------------------------
# Variables for the templates
# --------------------------------------------------------------------------

# per-filament values the add-on owns (from the Materials list)
def _material_lists(mats, cfg, bambu_fils):
    n = len(mats)

    def from_cfg(key, default):
        """Values of the reference / profile for the materials: the slot of
        the same type, else the first; Bambu filament profiles first."""
        ref_types = cfg.get("filament_type")
        ref_types = ref_types if isinstance(ref_types, list) else [ref_types]
        vals = cfg.get(key)
        out = []
        for j, m in enumerate(mats):
            bf = bambu_fils[j] if bambu_fils else {}
            if key in bf:
                v = bf[key]
                v = v[0] if isinstance(v, list) and v else v
                out.append(macro.parse_config_value(v))
                continue
            if isinstance(vals, list) and vals:
                k = next((i for i, t in enumerate(ref_types) if str(t).upper() == m["type"].upper()), 0)
                out.append(vals[k] if k < len(vals) else vals[0])
            elif vals is not None:
                out.append(vals)
            else:
                out.append(default)
        return out

    L = {}
    L["filament_type"] = [_bambu_type(m["type"]) for m in mats]
    L["nozzle_temperature"] = [int(round(m["nozzle_temp"])) for m in mats]
    L["nozzle_temperature_initial_layer"] = [int(round(m["nozzle_temp_first"])) for m in mats]
    L["temperature"] = L["nozzle_temperature"]
    L["first_layer_temperature"] = L["nozzle_temperature_initial_layer"]
    L["filament_max_volumetric_speed"] = [float(m.get("max_volumetric") or 12.0) or 12.0 for m in mats]
    L["filament_density"] = [float(m.get("density", 1.24)) for m in mats]
    L["filament_diameter"] = [float(m.get("diameter", 1.75)) for m in mats]
    L["filament_colour"] = [m.get("colour", "#FFFFFF") for m in mats]
    L["filament_map"] = [int(m.get("extruder", m.get("tool", 0))) + 1 for m in mats]
    L["filament_notes"] = ["" for _ in mats]
    L["filament_abrasive"] = [0 for _ in mats]
    L["filament_soluble"] = [1 if m["type"].upper() == "PVA" else 0 for m in mats]
    L["is_extruder_used"] = [True] * n
    bed = [int(round(m.get("bed_temp", 60))) for m in mats]
    bed0 = [int(round(m.get("bed_temp_first", m.get("bed_temp", 60)))) for m in mats]
    for k in ("hot_plate_temp", "cool_plate_temp", "eng_plate_temp", "textured_plate_temp",
              "supertack_plate_temp", "bed_temperature"):
        L[k] = bed
    for k in ("hot_plate_temp_initial_layer", "cool_plate_temp_initial_layer",
              "eng_plate_temp_initial_layer", "textured_plate_temp_initial_layer",
              "supertack_plate_temp_initial_layer", "first_layer_bed_temperature"):
        L[k] = bed0
    for key, default in (("filament_flush_temp", 0), ("filament_flush_volumetric_speed", 0),
                         ("nozzle_temperature_range_high", 240), ("nozzle_temperature_range_low", 190),
                         ("long_retractions_when_cut", 0), ("retraction_distances_when_cut", 18),
                         ("long_retractions_when_ec", 0), ("retraction_distances_when_ec", 0),
                         ("filament_cooling_before_tower", 0), ("filament_retract_length_nc", 0),
                         ("temperature_vitrification", 45), ("chamber_temperatures", 0),
                         ("filament_ids", "GFL99"), ("filament_vendor", "Generic"),
                         ("filament_tower_interface_purge_volume", 0),
                         ("filament_tower_interface_print_temp", 0),
                         ("activate_air_filtration", 0), ("filament_flush_temp_fast", 0),
                         ("retract_length_toolchange", 2)):
        L[key] = from_cfg(key, default)
    # BambuStudio: 0 means 'use the filament's own value'
    L["flush_volumetric_speeds"] = [float(a) if float(a or 0) > 0 else float(b)
                                    for a, b in zip(L["filament_flush_volumetric_speed"],
                                                    L["filament_max_volumetric_speed"])]
    L["flush_temperatures"] = [float(a) if float(a or 0) > 0 else float(b)
                               for a, b in zip(L["filament_flush_temp"],
                                               L["nozzle_temperature_range_high"])]
    return L


def _bambu_type(t):
    t = str(t).upper()
    return {"PLA-WOOD": "PLA", "WOOD": "PLA", "CLAY": "PLA"}.get(t, t)


def index_space(setup):
    """'filament': templates number the materials (Bambu Lab: next_extruder
    is the filament, filament_map its nozzle; single-nozzle changers);
    'tool': they number the tools (PrusaSlicer, T-command printers)."""
    if setup.get("style") == "bambu" or setup["kind"] in ("filament", "single"):
        return "filament"
    return "tool"


def template_index(setup, mats, j):
    """The number a template uses for material j."""
    if j is None or j < 0:
        return -1
    return j if index_space(setup) == "filament" else int(mats[j].get("tool", 0))


def _slots(setup, mats):
    """What the template's per-extruder lists hold: the materials, or per
    tool the material on it (an unused tool repeats the first material)."""
    if index_space(setup) == "filament":
        return list(mats), [True] * len(mats)
    n = max(int(setup.get("count", 1)), max(int(m.get("tool", 0)) for m in mats) + 1)
    slots, used = [], []
    for t in range(n):
        on = [m for m in mats if int(m.get("tool", 0)) == t]
        slots.append(dict(on[0]) if on else dict(mats[0], tool=t))
        used.append(bool(on))
    return slots, used


def base_variables(setup, mats, s, model=""):
    """The variables every template of this print sees: the setup's config
    (profile or sliced file), the materials as filament lists (per tool for
    tool-numbered templates), the print's own values. Per change,
    change_variables adds the rest."""
    cfg = dict(setup.get("config") or {})
    exts = setup.get("extruders") or []
    mats = [dict(m, extruder=exts[int(m.get("tool", 0))] if int(m.get("tool", 0)) < len(exts)
                 else int(m.get("tool", 0))) for m in mats]
    slots, used = _slots(setup, mats)
    bambu_fils = None
    if setup.get("style") == "bambu" and setup.get("source") == "bambu_studio":
        bambu_fils = [bambu_filament(m["type"], model or setup.get("model", "")) for m in slots]
    v = dict(cfg)
    # per-filament lists of a sliced file, in the order of these materials
    # (the slot of the same type, else the first): every list as long as
    # that file's filament list
    ref_types = cfg.get("filament_type")
    if isinstance(ref_types, list) and len(ref_types) >= 2:
        nref = len(ref_types)
        n_ext = len(cfg["nozzle_diameter"]) if isinstance(cfg.get("nozzle_diameter"), list) else 1
        if nref != n_ext:
            for k, val in cfg.items():
                if isinstance(val, list) and len(val) == nref:
                    v[k] = [val[next((i for i, t in enumerate(ref_types)
                                      if str(t).upper() == _bambu_type(m["type"])), 0)]
                            for m in slots]
    # every value of the Bambu filament profiles, one per material
    if bambu_fils:
        keys = set().union(*[set(f) for f in bambu_fils if f])
        for k in keys:
            if k in v and not k.startswith("filament_") or k in ("name", "inherits", "from",
                                                                  "setting_id", "instantiation",
                                                                  "type", "compatible_printers",
                                                                  "filament_id"):
                continue
            vals = []
            for f in bambu_fils:
                x = f.get(k)
                x = x[0] if isinstance(x, list) and x else x
                vals.append(macro.parse_config_value(x) if x is not None else 0)
            v[k] = vals
    v.update(_material_lists(slots, cfg, bambu_fils))
    v["is_extruder_used"] = used
    v.setdefault("spiral_mode", s.get("mode") == "SPIRAL")
    # BambuStudio fills this at slicing time: the strongest auxiliary fan
    # any of the materials asks for (P2S chamber auto-cooling)
    # A2L per-layer G-code: Bambu Studio computes a Y acceleration limit per
    # layer (not in its profiles): the machine's own maximum is used, never
    # more than the printer allows anyway
    may = cfg.get("machine_max_acceleration_y")
    v.setdefault("curr_y_acceleration_limit", int(_num(may, 8000)))
    acf = v.get("additional_cooling_fan_speed")
    acf = acf if isinstance(acf, list) else [acf if acf is not None else 0]
    v.setdefault("max_additional_fan", max(_num(x, 0) for x in acf))
    if not isinstance(cfg.get("idle_temperature"), list):
        v["idle_temperature"] = ["nil"] * len(slots)
    if not isinstance(cfg.get("nozzle_high_flow"), list):
        v["nozzle_high_flow"] = [0] * len(slots)
    bed = s.get("bed") or (200.0, 200.0)
    off = s.get("origin_offset") or (0.0, 0.0)
    v["print_bed_min"] = [-float(off[0]), -float(off[1])]
    v["print_bed_max"] = [float(bed[0]) - float(off[0]), float(bed[1]) - float(off[1])]
    v["print_bed_size"] = [float(bed[0]), float(bed[1])]
    first = template_index(setup, mats, int(s.get("first_material", 0)))
    lh = float(s.get("layer_height", 0.2))
    v.update({
        "initial_extruder": first, "initial_tool": first, "initial_no_support_extruder": first,
        "current_extruder": first, "num_extruders": len(mats),
        "layer_height": lh, "initial_layer_print_height": float(s.get("first_layer_height", lh)),
        "first_layer_height": float(s.get("first_layer_height", lh)),
        "travel_speed": float(s.get("travel_speed", 150)),
        "max_print_height": float(s.get("printable_height", 250)),
        "printable_height": float(s.get("printable_height", 250)),
        "standby_temperature_delta": float(setup.get("standby_delta", 0.0)),
        "purge_x": float((setup.get("purge_xy") or [5, 5])[0]),
        "purge_y": float((setup.get("purge_xy") or [5, 5])[1]),
        "curr_bed_type": s.get("bed_type", "Textured PEI Plate"),
        # the bed: the hottest of the first material of each extruder (real
        # files, BambuStudio 02.09: P1S PLA first -> 55; H2D PLA left,
        # PETG right -> 70)
        "bed_temperature_initial_layer_single": _first_bed(s, mats, setup),
        "bed_temperature_initial_layer_vector": ",".join(str(int(round(m.get("bed_temp_first", 60)))) for m in mats),
        "z_offset": 0.0, "zhop": float(s.get("zhop", 0.4)),
        "has_wipe_tower": False, "is_prime_tower_interface": False, "wipe_avoid_perimeter": False,
        "wipe_avoid_pos_x": 110.0, "wipe_tower_center_pos_valid": False,
        "wipe_tower_center_pos_x": 0.0, "wipe_tower_center_pos_y": 0.0,
        "print_sequence": "by layer", "timelapse_type": 0, "timelapse": False,
        "has_tpu_in_first_layer": any(m["type"].upper() == "TPU" for m in mats),
        "is_all_bbl_filament": False, "total_layer_count": int(s.get("layer_count", 1)),
        "plate_name": s.get("name", "toolpath"),
        # outer wall speed x width x layer height, at most the first
        # material's flow limit (BambuStudio: F4800 = 12 mm³/s on a P1S)
        "outer_wall_volumetric_speed": _outer_wall_vol(cfg, s, mats),
        "min_vitrification_temperature": min(float(x) for x in v.get("temperature_vitrification", [45])) if mats else 45,
        "overall_chamber_temperature": max([float(x) for x in v.get("chamber_temperatures", [0])] + [0]),
        "default_acceleration": _num(cfg.get("default_acceleration"), 10000),
        "initial_layer_acceleration": _num(cfg.get("initial_layer_acceleration"), 500),
        "travel_acceleration": _num(cfg.get("travel_acceleration"), 10000),
        "z_hop_types": cfg.get("z_hop_types", "Spiral Lift"),
    })
    # process values some start templates read (BambuStudio's defaults where
    # neither the profile nor the sliced file gives them)
    for k, d in (("outer_wall_acceleration", 5000), ("inner_wall_acceleration", 0),
                 ("top_surface_acceleration", 2000), ("bridge_speed", 50),
                 ("outer_wall_speed", 200), ("inner_wall_speed", 300),
                 # BambuStudio app options, off unless set there
                 ("hold_chamber_temp_for_flat_print", False)):
        v.setdefault(k, cfg.get(k, d))
    v["bed_temperature_initial_layer"] = v["first_layer_bed_temperature"]
    v["max_print_z"] = float(s.get("max_print_z", 0.0))
    v["long_retraction_when_ec"] = _at(v.get("long_retractions_when_ec"), first, 0)
    v["retraction_distance_when_ec"] = _at(v.get("retraction_distances_when_ec"), first, 0)
    v["long_retraction_when_cut"] = _at(v.get("long_retractions_when_cut"), first, 0)
    v["retraction_distance_when_cut"] = _at(v.get("retraction_distances_when_cut"), first, 18)
    # the first material each nozzle prints, by PHYSICAL nozzle (Bambu: the
    # H2D's left nozzle, filament_map 1, is physical T1; physical_extruder_map)
    # per EXTRUDER (a nozzle rack sits on one): the first material and the
    # nozzle it prints with, by physical extruder
    exts = setup.get("extruders") or list(range(max(int(setup.get("count", 1)), 1)))
    n_ext = max(exts) + 1 if exts else 1
    pem = cfg.get("physical_extruder_map")
    pem = [int(_num(x, i)) for i, x in enumerate(pem)] if isinstance(pem, list) else list(range(n_ext))
    ff = [-1] * max(n_ext, len(pem))
    fh = [-1] * len(ff)
    for tool, mat in sorted((s.get("first_by_tool") or {first: first}).items()):
        ext = exts[tool] if tool < len(exts) else tool
        phys = pem[ext] if ext < len(pem) else ext
        if 0 <= phys < len(ff) and ff[phys] < 0:
            ff[phys] = int(mat)
            fh[phys] = hotend(setup, int(tool))
    v["first_filaments"] = ff
    v["first_non_support_filaments"] = list(ff)
    v["first_non_support_hotend"] = fh
    v["first_hotend"] = list(fh)
    # Bambu Studio 2.09: filaments, nozzles and hotends have their own ids.
    # nozzle id = the nozzle (tool) a material prints with; hotend = that
    # nozzle (BambuStudio: the nozzle id where the printer maps nozzles
    # dynamically, else -1: NOT verified for the H2D)
    n_noz = max(int(setup.get("count", 1)), 1)
    noz = s.get("nozzles") or []
    v["nozzle_diameter_at_nozzle_id"] = [float(noz[i]["diameter"]) if i < len(noz)
                                         else float(s.get("nozzle_diameter", 0.4))
                                         for i in range(n_noz)]
    v["nozzle_volume_types"] = [noz[i].get("volume", "Standard") if i < len(noz) else "Standard"
                                for i in range(n_noz)]
    fm = mats[first] if 0 <= first < len(mats) else mats[0]
    v["initial_no_support_filament_id"] = first
    v["initial_filament_id"] = first
    v["initial_no_support_nozzle_id"] = int(fm.get("tool", 0))
    v["initial_nozzle_id"] = int(fm.get("tool", 0))
    v["initial_no_support_hotend"] = hotend(setup, int(fm.get("tool", 0)))
    v["initial_no_support_extruder_id"] = int(fm.get("extruder", 0))
    v["current_hotend"] = hotend(setup, int(fm.get("tool", 0)))
    v["current_nozzle_id"] = int(fm.get("tool", 0))
    v["current_filament_id"] = first
    for i, (px, py) in enumerate(change_path(cfg, s.get("print_bbox")), 1):
        v[f"travel_point_{i}_x"] = px
        v[f"travel_point_{i}_y"] = py
    bb = s.get("first_layer_bbox")
    if bb:
        (x0, y0), (x1, y1) = bb
        v["first_layer_print_min"] = [x0, y0]
        v["first_layer_print_max"] = [x1, y1]
        v["first_layer_print_size"] = [x1 - x0, y1 - y0]
        v["first_layer_center_no_wipe_tower"] = [(x0 + x1) / 2, (y0 + y1) / 2]
    v["max_layer_z"] = 0.0
    v["layer_z"] = 0.0
    v["layer_num"] = -1
    return v


def change_path(cfg, bbox):
    """The three travel points of a filament change (M620.1 in Bambu Lab's
    templates): BambuStudio's get_path_of_change_filament (GCode.cpp),
    with the whole print as one object (bbox: ((x0, y0), (x1, y1)), machine
    coordinates): from the start point along the cutter's edge to a free X
    beside the print, then back to the end point's Y."""
    fallback = [(54.0, 0.0), (54.0, 0.0), (54.0, 245.0)]

    def pt(p):
        x, _, y = str(p).partition("x")
        return float(x), float(y)
    try:
        se = cfg.get("start_end_points")
        ex = cfg.get("bed_exclude_area")
        if not isinstance(se, list) or len(se) != 2 or not isinstance(ex, list) or len(ex) != 4:
            return fallback
        (sx, _sy), (ex_, ey) = pt(se[0]), pt(se[1])
        cutter_y = pt(ex[2])[1] + 2
    except (TypeError, ValueError):
        return fallback
    if not bbox:
        return fallback
    (x0, y0), (x1, _y1) = bbox
    from_left = not (x0 < sx and y0 < cutter_y)
    intervals = [(x0 - 2, x1 + 2)]
    avail, start = [], 0.0
    for a, b in intervals:
        if a > start:
            avail.append((start, a))
        start = b
    avail.append((start, 255.0))
    new = 255.0
    for a, b in avail:
        if a > ex_:
            dist = a - ex_
            new = new if abs(ex_ - new) < dist else a
            break
        if b >= ex_:
            new = ex_
            break
        if not from_left and b < sx:
            continue
        new = b
    if new < sx:
        return [(sx, cutter_y), (new, cutter_y), (new, ey)]
    return [(new, 0.0), (new, 0.0), (new, ey)]


def hotend(setup, tool):
    """The hotend number Bambu Lab's templates write (H...): BambuStudio
    gives the nozzle id only where the printer maps nozzles dynamically (the
    nozzle racks), else -1. Checked with a file BambuStudio 02.09 sliced for
    the H2D: 'M620 S2A H-1', 'T2 H-1'."""
    return int(tool) if setup.get("dynamic_nozzles") else -1


def _first_bed(s, mats, setup):
    exts = setup.get("extruders") or list(range(max(int(setup.get("count", 1)), 1)))
    firsts = {}
    for tool, mat in (s.get("first_by_tool") or {}).items():
        e = exts[tool] if tool < len(exts) else tool
        firsts.setdefault(e, mat)
    if not firsts:
        firsts = {0: int(s.get("first_material", 0))}
    temps = [mats[min(max(m, 0), len(mats) - 1)].get("bed_temp_first", 60) for m in firsts.values()]
    return int(round(max(temps)))


def _outer_wall_vol(cfg, s, mats):
    sp = _num(cfg.get("outer_wall_speed"), float(s.get("speed_outer", 40.0)))
    w = _num(cfg.get("outer_wall_line_width"), float(s.get("line_width", 0.42)))
    h = _num(cfg.get("layer_height"), float(s.get("layer_height", 0.2)))
    m0 = mats[min(max(int(s.get("first_material", 0)), 0), len(mats) - 1)]
    mv = float(m0.get("max_volumetric") or 0) or 1e9
    return round(min(sp * w * h, mv), 4)


def machine_limits(cfg):
    """The machine limits BambuStudio writes before its start G-code
    (M201 / M203 / M204 / M205, from the machine profile)."""
    def f(k, d):
        return _num(cfg.get(k), d)
    if cfg.get("machine_max_acceleration_x") is None:
        return []
    return [f"M201 X{f('machine_max_acceleration_x', 20000):.0f} Y{f('machine_max_acceleration_y', 20000):.0f} "
            f"Z{f('machine_max_acceleration_z', 500):.0f} E{f('machine_max_acceleration_e', 5000):.0f}",
            f"M203 X{f('machine_max_speed_x', 500):.0f} Y{f('machine_max_speed_y', 500):.0f} "
            f"Z{f('machine_max_speed_z', 20):.0f} E{f('machine_max_speed_e', 30):.0f}",
            f"M204 P{f('machine_max_acceleration_extruding', 20000):.0f} "
            f"R{f('machine_max_acceleration_retracting', 5000):.0f} "
            # BambuStudio writes T with the extruding value (real P1S / H2D files:
            # T20000 while machine_max_acceleration_travel is 9000)
            f"T{f('machine_max_acceleration_extruding', 20000):.0f}",
            f"M205 X{f('machine_max_jerk_x', 9):.2f} Y{f('machine_max_jerk_y', 9):.2f} "
            f"Z{f('machine_max_jerk_z', 3):.2f} E{f('machine_max_jerk_e', 2.5):.2f}",
            "M106 S0", "M106 P2 S0"]


def _at(lst, i, default):
    if isinstance(lst, (list, tuple)):
        return lst[i] if 0 <= i < len(lst) else (lst[0] if lst else default)
    return default if lst is None else lst


def _num(v, default):
    v = _first(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _rgb(h):
    try:
        h = str(h).lstrip("#")
        return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except (ValueError, IndexError):
        return (0.5, 0.5, 0.5)


def colour_factor(c_from, c_to):
    """How much more (or less) purge a colour change needs (0.20, an
    approximation of the slicers' flushing-volume tables): dark to light
    needs most, light to dark little, the same colour least.
    0.4 (same colour) .. 2.0 (black to white)."""
    a, b = _rgb(c_from), _rgb(c_to)

    def lum(c):
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    dist = math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)) / 3.0)
    f = 0.4 + 1.2 * max(lum(b) - lum(a), 0.0) + 0.3 * dist
    return min(max(f, 0.4), 2.0)


def purge_volume(setup, mats, loaded, prev, nxt, flush_mm3, by_colour=False):
    """mm³ purged at a change prev -> nxt (material indices). loaded: per
    nozzle, the material in it now. No purge when the nozzle switched to
    already holds the new material (another nozzle, H2D). by_colour: the
    volume scaled by the colours of the old and the new filament in that
    nozzle (colour_factor)."""
    tool = int(mats[nxt].get("tool", 0))
    if loaded.get(tool) == nxt:
        return 0.0
    if setup["kind"] in ("dual", "changer") and not setup.get("filament_changer"):
        return 0.0          # every tool keeps its own material
    v = float(flush_mm3)
    if by_colour and v > 0:
        old = loaded.get(tool, prev)
        if old is not None and 0 <= old < len(mats):
            v *= colour_factor(mats[old].get("colour", "#808080"), mats[nxt].get("colour", "#808080"))
    return max(v, MIN_PURGE_MM3) if v > 0 else 0.0


def change_variables(base, setup, mats, prev, nxt, ctx):
    """The variables one change adds (BambuStudio's names, PrusaSlicer's
    where they differ). ctx: layer_num, layer_z, max_layer_z, pos (x,y,z of
    the nozzle), next_pos, first_layer, count (changes so far), purge_mm3."""
    v = dict(base)
    exts = setup.get("extruders") or []
    mats = [dict(m, extruder=exts[int(m.get("tool", 0))] if int(m.get("tool", 0)) < len(exts)
                 else int(m.get("tool", 0))) for m in mats]
    first = ctx.get("first_layer", False)
    mp, mn = mats[prev] if prev is not None and prev >= 0 else None, mats[nxt]

    def area(m):
        return math.pi / 4.0 * float(m.get("diameter", 1.75)) ** 2

    def temp(m):
        return int(round(m["nozzle_temp_first"] if first else m["nozzle_temp"]))

    def e_feed(m, fallback):
        mv = float(m.get("max_volumetric") or 0)
        f = int(60.0 * mv / area(m)) if mv > 0 else 0
        return f if f > 0 else fallback
    purge = float(ctx.get("purge_mm3", 0.0))
    length = purge / area(mn)
    count = min(MAX_PORTIONS, int(round(purge / PURGE_PORTION_MM3)))
    if count == 0 and purge > 0:
        count = 1
    unit = length / count if count else 0.0
    for i in range(1, MAX_PORTIONS + 1):
        v[f"flush_length_{i}"] = unit if i <= count else 0.0
    pos = ctx.get("pos") or (0.0, 0.0, 0.0)
    nxt_pos = ctx.get("next_pos") or pos
    rl = v.get("retract_length_toolchange")
    rl = rl if isinstance(rl, list) else [rl if rl is not None else 2]

    def at(lst, i, d):
        return lst[i] if isinstance(lst, list) and 0 <= i < len(lst) else d
    variants = v.get("printer_extruder_variant")
    old_tool = int(mp.get("tool", 0)) if mp else 0
    new_tool = int(mn.get("tool", 0))
    # the numbers the template uses (filaments for Bambu Lab, tools else)
    pi = template_index(setup, mats, prev) if mp else -1
    ni = template_index(setup, mats, nxt)
    prev, nxt = (pi if mp else None), ni
    # 2.09 names: filament ids (the materials), nozzle / hotend ids (tools)
    v.update({
        "current_filament_id": pi if mp else ni, "next_filament_id": ni,
        "current_nozzle_id": old_tool, "next_nozzle_id": new_tool,
        "current_hotend": hotend(setup, old_tool), "next_hotend": hotend(setup, new_tool),
    })
    v.update({
        "previous_extruder": pi,
        "next_extruder": ni,
        "current_extruder": pi if mp else ni,
        "current_extruder_id": int(mp.get("extruder", old_tool)) if mp else 0,
        "next_extruder_id": int(mn.get("extruder", new_tool)),
        "layer_num": int(ctx.get("layer_num", 0)), "layer_z": float(ctx.get("layer_z", 0.0)),
        "toolchange_z": float(ctx.get("layer_z", 0.0)),
        "max_layer_z": float(ctx.get("max_layer_z", 0.0)),
        "toolchange_count": int(ctx.get("count", 0)) + 1,
        "flush_length": length, "first_flush_volume": length / 2.0,
        "second_flush_volume": length / 2.0,
        "old_filament_temp": temp(mp) if mp else 210, "new_filament_temp": temp(mn),
        "old_filament_e_feedrate": e_feed(mp, 200) if mp else 200,
        "new_filament_e_feedrate": e_feed(mn, 100),
        "old_retract_length_toolchange": float(at(rl, prev, rl[0])) if mp else 0.0,
        "new_retract_length_toolchange": float(at(rl, nxt, rl[0])),
        "retract_length_toolchange": float(at(rl, nxt, rl[0])),
        "new_extruder_retracted_length": float(ctx.get("new_retracted", 0.0)),
        # no cooling before the tower on the first layer (a real H2D file:
        # C255 on its first change, then C245; that change is also the first
        # use of the nozzle, so the file cannot tell the two rules apart)
        "filament_cooling_before_tower": ([0] * len(v["filament_cooling_before_tower"])
                                          if first and isinstance(v.get("filament_cooling_before_tower"), list)
                                          else v.get("filament_cooling_before_tower", 0)),
        "x_after_toolchange": float(nxt_pos[0]), "y_after_toolchange": float(nxt_pos[1]),
        "z_after_toolchange": float(pos[2]),
        "position": [float(pos[0]), float(pos[1]), float(pos[2])],
        "old_extruder_variant": at(variants, old_tool, "Direct Drive Standard"),
        "new_extruder_variant": at(variants, new_tool, "Direct Drive Standard"),
        "long_retraction_when_cut": at(v.get("long_retractions_when_cut"), prev if mp else nxt, 0),
        "retraction_distance_when_cut": at(v.get("retraction_distances_when_cut"), prev if mp else nxt, 18),
        "long_retraction_when_ec": at(v.get("long_retractions_when_ec"), prev if mp else nxt, 0),
        "retraction_distance_when_ec": at(v.get("retraction_distances_when_ec"), prev if mp else nxt, 0),
    })
    return v


def render_change(setup, base, mats, prev, nxt, ctx):
    """The G-code lines of one change, and the names that had no value."""
    tmpl = setup.get("change_gcode") or ""
    v = change_variables(base, setup, mats, prev, nxt, ctx)
    text, missing = macro.render(tmpl, v)
    return [l for l in text.splitlines()], missing


def render_start_end(setup, base, which, ctx=None):
    tmpl = setup.get(which + "_gcode")
    if not tmpl:
        return None, set()
    v = dict(base)
    v.update(ctx or {})
    text, missing = macro.render(tmpl, v)
    return text.splitlines(), missing


# --------------------------------------------------------------------------
# Materials that may not stick together
# --------------------------------------------------------------------------

_FAMILY = {"PLA": "pla", "PLA-WOOD": "pla", "WOOD": "pla", "PHA": "pla", "PVA": "pva",
           "PETG": "petg", "ABS": "styrene", "ASA": "styrene", "PA": "pa", "TPU": "tpu",
           "PC": "pc", "CLAY": "clay"}
_BONDS = {frozenset(("pla", "pva")), frozenset(("tpu", "pla")), frozenset(("tpu", "petg")),
          frozenset(("tpu", "styrene")), frozenset(("styrene", "pc"))}


def adhesion_warnings(types):
    """A short warning for every pair of materials that is known to bond
    poorly. Only a warning: any combination can be printed."""
    fams = []
    for t in types:
        f = _FAMILY.get(str(t).upper(), str(t).lower())
        if f not in [x[0] for x in fams]:
            fams.append((f, str(t)))
    out = []
    for i in range(len(fams)):
        for j in range(i + 1, len(fams)):
            a, b = fams[i], fams[j]
            if "clay" in (a[0], b[0]):
                out.append(f"{a[1]} and {b[1]}: clay / paste and plastics are not printed together.")
                continue
            if frozenset((a[0], b[0])) in _BONDS:
                continue
            out.append(f"{a[1]} and {b[1]} usually bond poorly: where they meet the print may "
                       f"separate.")
    return out
