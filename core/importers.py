"""Read printer and print settings from other slicers' files.

One entry point, load(path), for:
  * Simplify3D profiles (.fff, XML)
  * PrusaSlicer / SuperSlicer / OrcaSlicer / BambuStudio: config bundles
    (.ini), Orca/Bambu .json presets, and the config every one of them writes
    into its sliced .gcode / .gcode.3mf
  * Simplify3D sliced .gcode (it writes its whole profile into the header)
  * Cura: machine definitions (.def.json), .curaprofile, and sliced .gcode
    (Cura stores only the settings that differ from the defaults: partial)

Every reader returns the same thing:

    {"kind":    "Simplify3D profile", ...
     "name":    the profile's name,
     "printer": printer fields for printers.put_user (None if the file has
                no machine in it),
     "profile": {"name", "settings", "heaters", "notes", "source"} for
                profiles.put,
     "notes":   what could not be taken over}

Units: slicers use mm/s, Simplify3D mm/min (converted here). Placeholders in
start/end G-code are turned into the add-on's own ({nozzle_temp_first}...).
No bpy in here.
"""

import json
import math
import os
import re
import zipfile

from . import printers

FILAMENT_NAMES = ("PLA", "PETG", "ABS", "ASA", "TPU", "PA", "PVA")


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------

def load(path):
    low = path.lower()
    src = os.path.basename(path)
    if low.endswith(".fff"):
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return read_fff(f.read(), src)
    if low.endswith(".curaprofile"):
        return read_curaprofile(path, src)
    if low.endswith(".3mf"):
        with zipfile.ZipFile(path) as z:
            names = sorted(n for n in z.namelist()
                           if n.startswith("Metadata/plate_") and n.endswith(".gcode"))
            if not names:
                raise ValueError("This .3mf holds no sliced plate (export a plate sliced file)")
            text = z.read(names[0]).decode("utf-8", "replace")
        return read_gcode(text.splitlines(), src)
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    if low.endswith(".json"):
        data = json.loads(text)
        if "overrides" in data or "metadata" in data and "inherits" in data:
            return read_cura_definition(data, src)
        return read_keyvalues(_flatten_json(data), src, kind="OrcaSlicer / BambuStudio preset")
    if low.endswith(".ini") or low.endswith(".cfg"):
        return read_keyvalues(_parse_ini(text), src, kind="PrusaSlicer / SuperSlicer config")
    if text.lstrip().startswith("<?xml") and "<profile" in text[:400]:
        return read_fff(text, src)
    return read_gcode(text.splitlines(), src)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _num(v, default=None):
    """First number in a value ('0.4', '0.4,0.4', '15%', [0.4], '0.4;0.6')."""
    if v is None:
        return default
    if isinstance(v, (list, tuple)):
        return _num(v[0], default) if v else default
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"-?\d+(?:\.\d+)?(?:[eE]-?\d+)?", str(v))
    return float(m.group(0)) if m else default


def _first(v):
    if isinstance(v, (list, tuple)):
        return v[0] if v else None
    return v


def _pct(v):
    return v is not None and "%" in str(_first(v))


def _filament_name(t):
    t = str(t or "").upper()
    for n in FILAMENT_NAMES:
        if t.startswith(n):
            return n
    return "CUSTOM"


def _heater_key(name, num, chamber=False):
    """Heaters are matched between printers and profiles by key: 'chamber'
    and 'firecap' by name, every other one by its tool number ('tool1' is
    T1, whether that is a second nozzle or a pellet barrel)."""
    k = str(name).lower()
    if chamber or "chamber" in k or "camera" in k:
        return "chamber"
    if "firecap" in k:
        return "firecap"
    return f"tool{int(num)}"


def bed_from_corners(points):
    """A slicer bed outline (list of (x, y), machine coordinates) ->
    (bed_x, bed_y, shape, origin) in the add-on's terms: the bounding box,
    'round' when the outline is a circle, and where machine X0 Y0 lies."""
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    bx, by = x1 - x0, y1 - y0
    shape = "rect"
    if len(points) >= 8 and bx > 0 and by > 0:
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        r = [math.hypot((x - cx) / (bx / 2), (y - cy) / (by / 2)) for x, y in points]
        if max(r) - min(r) < 0.03:
            shape = "round"
    ox, oy = -x0, -y0
    if abs(ox) < 1e-6 and abs(oy) < 1e-6:
        origin = "corner"
    elif abs(ox - bx / 2) < 0.01 and abs(oy - by / 2) < 0.01:
        origin = "center"
    else:
        origin = [round(ox, 3), round(oy, 3)]
    return round(bx, 3), round(by, 3), shape, origin


def _corner_list(text):
    pts = []
    for c in str(_first(text) if isinstance(text, list) else text).replace(";", ",").split(","):
        c = c.strip()
        if "x" in c:
            a, b = c.split("x", 1)
            try:
                pts.append((float(a), float(b)))
            except ValueError:
                pass
    return pts


# Simplify3D / Prusa / Cura placeholder -> the add-on's
_PLACEHOLDERS = [
    (r"\[extruder0_temperature\]", "{nozzle_temp_first}"),
    (r"\[extruder\d+_temperature\]", "{nozzle_temp_first}"),
    (r"\[bed0_temperature\]", "{bed_temp_first}"),
    (r"\[bed\d+_temperature\]", "{bed_temp_first}"),
]


def _translate_gcode(text):
    for a, b in _PLACEHOLDERS:
        text = re.sub(a, b, text)
    return text


def _settings_notes(settings):
    notes = []
    if settings.get("filament_diameter", 1.75) > 3.2:
        notes.append(f"Filament diameter {settings['filament_diameter']:g} mm: this profile uses "
                     "it as the extruder's calibration (paste, clay or pellets), keep it")
    return notes


# --------------------------------------------------------------------------
# Simplify3D (.fff and the header of its sliced .gcode)
# --------------------------------------------------------------------------

def read_fff(text, source="profile.fff", script_sep=","):
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise ValueError(f"Not a readable Simplify3D profile ({e})")
    if root.tag != "profile":
        raise ValueError("Not a Simplify3D profile (no <profile>)")

    def t(tag, default=None):
        v = root.findtext(tag)
        return default if v is None else v.strip()

    def n(tag, default=None):
        return _num(t(tag), default)

    exts = root.findall("extruder")
    prim = int(n("primaryExtruder", 0) or 0)
    ex = exts[min(prim, len(exts) - 1)] if exts else None

    def e(tag, default=None):
        return _num(ex.findtext(tag), default) if ex is not None else default

    tool = int(e("toolheadNumber", 0) or 0)
    name = root.get("name") or os.path.splitext(source)[0]
    notes = []
    # ---- temperatures
    nozzle = bed = None
    extra = []
    beds = []
    for tc in root.findall("temperatureController"):
        sp = sorted(((int(_num(s.get("layer"), 1)), _num(s.get("temperature"), 0))
                     for s in tc.findall("setpoint")), key=lambda a: a[0])
        rec = {"name": tc.get("name") or "heater", "num": int(_num(tc.findtext("temperatureNumber"), 0)),
               "bed": tc.findtext("isHeatedBed") == "1",
               "chamber": tc.findtext("isChamber") == "1",
               "wait": tc.findtext("stabilizeAtStartup") != "0",
               "first": sp[0][1] if sp else 0.0, "last": sp[-1][1] if sp else 0.0,
               "steps": len(sp)}
        if rec["bed"]:
            beds.append(rec)
        elif nozzle is None and rec["num"] == tool and not rec["chamber"]:
            nozzle = rec
        else:
            extra.append(rec)
    if nozzle is None:
        tools = [h for h in extra if not h["chamber"]]
        if tools:
            nozzle = tools[0]
            extra.remove(nozzle)
    if beds:
        # the bed is the one called a bed; another heated-bed slot (a WASP
        # 3MT firecap) is an extra heater on M140, and then the bed is it
        named = [b for b in beds if re.search(r"bed|piatto|plate|platte", b["name"], re.I)]
        bed = named[0] if named else beds[0]
        if not named:
            notes.append(f"'{bed['name']}' is on the bed heater (M140): its temperature is "
                         "the Bed temperature")
        for b in beds:
            if b is not bed:
                notes.append(f"'{b['name']}' is a second M140 heater: it takes the bed "
                             "temperature slot")
    heaters, heater_temps = [], {}
    for h in extra:
        key = _heater_key(h["name"], h["num"], h["chamber"])
        if key in heater_temps:
            key = f"{key}_{h['num']}"
        if h["chamber"]:
            heaters.append({"key": key, "label": h["name"], "set": "M141 S{t}",
                            "wait": "M191 S{t}" if h["wait"] else "", "temp": 0})
        else:
            heaters.append({"key": key, "label": f"{h['name']} (T{h['num']})",
                            "set": f"M104 T{h['num']} S{{t}}",
                            "wait": f"M109 T{h['num']} S{{t}}" if h["wait"] else "", "temp": 0})
        heater_temps[key] = h["first"]
        if (key.startswith("tool") and h["first"] > 0
                and re.search(r"extru|nozzle|left|right|hotend|ugello|\d\s*$", h["name"], re.I)
                and not re.search(r"barrel|cilindro", h["name"], re.I)):
            heater_temps[key] = 0
            notes.append(f"'{h['name']}' is a second nozzle: GCODE_GEN prints with one (T{tool}), "
                         f"so it stays cold (the profile heats it to {h['first']:g} °C)")
        elif h["steps"] > 1:
            notes.append(f"'{h['name']}' changes temperature during the print in the profile; "
                         f"only its start value ({h['first']:g} °C) is used")
    # ---- settings
    lh = n("layerHeight", 0.2)
    nd = e("diameter", 0.4)
    width = e("width", nd * 1.2)         # with auto width Simplify3D keeps the value too
    v = (n("defaultSpeed", 3600) or 3600) / 60.0
    s = {
        "nozzle_diameter": nd, "auto_width": False, "line_width": width,
        "layer_height": lh,
        "first_layer_height": round(lh * (n("firstLayerHeightPercentage", 100) or 100) / 100.0, 4),
        "walls": int(n("perimeterOutlines", 2) or 2),
        "top_layers": int(n("topSolidLayers", 3) or 0),
        "bottom_layers": int(n("bottomSolidLayers", 3) or 0),
        "infill_percent": n("infillPercentage", 15),
        "speed_wall": v, "speed_infill": v,
        "speed_outer": v * (n("outlineUnderspeed", 1.0) or 1.0),
        "speed_solid": v * (n("solidInfillUnderspeed", 1.0) or 1.0),
        "speed_first": v * (n("firstLayerUnderspeed", 1.0) or 1.0),
        "speed_support": v * (n("supportUnderspeed", 1.0) or 1.0),
        "travel_speed": (n("rapidXYspeed", 6000) or 6000) / 60.0,
        "global_flow": e("extrusionMultiplier", 1.0),
        "retract_travel": (ex is not None and ex.findtext("useRetract") == "1"),
        "retract_length": e("retractionDistance", 0.0),
        "retract_speed": (e("retractionSpeed", 1800) or 1800) / 60.0,
        "deretract_speed": (e("retractionSpeed", 1800) or 1800) / 60.0,
        "retract_min_dist": n("retractionMinTravel", 1.5) if t("useRetractionMinTravel") == "1" else 0.0,
        "zhop": e("retractionZLift", 0.0),
    }
    s["speed_spiral"] = s["speed_outer"]
    # Simplify3D counts a line as a full rectangle (width x height); GCODE_GEN
    # as a rectangle with round sides (like PrusaSlicer), a few % less. The
    # profile's extrusion multiplier was tuned on Simplify3D's volume, so the
    # flow takes the difference: the same plastic per mm comes out.
    from .gcode import line_area
    rnd = float(line_area(width, lh))
    if rnd > 0:
        k = width * lh / rnd
        s["global_flow"] = round(s["global_flow"] * k, 4)
        notes.append(f"Flow x{k:.3f}: Simplify3D counts a line as a full rectangle, GCODE_GEN "
                     "with round sides; the flow makes up for it (same extrusion per mm)")
    fd = t("filamentDiameters") or t("filamentDiameter")
    if fd:
        s["filament_diameter"] = _num(fd.split("|")[tool if tool < len(fd.split("|")) else 0], 1.75)
    dens = t("filamentDensities") or t("filamentDensity")
    if dens:
        s["filament_density"] = _num(dens.split("|")[0], 1.24)
    if nozzle is not None:
        s["nozzle_temp_first"], s["nozzle_temp"] = int(nozzle["first"]), int(nozzle["last"])
    else:
        s["nozzle_temp_first"] = s["nozzle_temp"] = 0
    if bed is not None:
        s["bed_temp_first"], s["bed_temp"] = int(bed["first"]), int(bed["last"])
    else:
        s["bed_temp_first"] = s["bed_temp"] = 0
    fan = root.find("fanSpeed")
    if fan is not None:
        pts = sorted(((int(_num(p.get("layer"), 1)), _num(p.get("speed"), 0))
                      for p in fan.findall("setpoint")), key=lambda a: a[0])
        top = max((sp for _, sp in pts), default=0.0)
        s["fan_speed"] = round(top / 100.0, 3)
        on = [ly for ly, sp in pts if sp > 0]
        s["fan_first_layer"] = max(on[0] - 1, 0) if on else 0
    s["use_min_layer_time"] = t("adjustSpeedForCooling") == "1"
    s["min_layer_time"] = n("minSpeedLayerTime", 0.0)
    if t("useSkirt") == "1":
        off = n("skirtOffset", 0.0)
        loops = int(n("skirtOutlines", 1) or 1)
        if off and off > 0:
            s.update(adhesion="SKIRT", skirt_loops=loops, skirt_distance=off)
        else:
            s.update(adhesion="BRIM", brim_lines=loops)
    else:
        s["adhesion"] = "NONE"
    if t("spiralVaseMode") == "1":
        s["mode"] = "SPIRAL"
    s["filament"] = "CUSTOM"
    for k in FILAMENT_NAMES:
        if re.search(rf"(^|[_\- ]){k}([_\- ]|$)", name.upper()):
            s["filament"] = k        # applied first: the profile's own values follow
            break
    notes += _settings_notes(s)
    # ---- the machine
    printer = None
    if t("overrideMachineDefinition", "1") != "0" or t("strokeXoverride"):
        sx, sy, sz = n("strokeXoverride", 200), n("strokeYoverride", 200), n("strokeZoverride", 200)
        ox, oy = n("originOffsetXoverride", 0.0), n("originOffsetYoverride", 0.0)
        delta = t("machineTypeOverride") == "1"
        if delta:
            # Simplify3D draws a delta's volume as a cylinder of diameter X
            d = max(sx, sy)
            bx = by = d
            shape = "round"
            # the origin, measured in the square around the circle
            ox, oy = ox + (d - sx) / 2.0, oy + (d - sy) / 2.0
        else:
            bx, by, shape = sx, sy, "rect"
        if abs(ox) < 1e-6 and abs(oy) < 1e-6:
            origin = "corner"
        elif abs(ox - bx / 2) < 0.01 and abs(oy - by / 2) < 0.01:
            origin = "center"
        else:
            origin = [ox, oy]
        fw = (t("firmwareTypeOverride") or "").lower()
        firmware = ("klipper" if "klipper" in fw else "rrf" if ("reprapfirmware" in fw or "duet" in fw)
                    else "marlin")
        # .fff and Simplify3D 4 put ',' between script lines, version 5 '|'
        start = _translate_gcode((t("startingGcode") or "").replace(script_sep, "\n"))
        end = _translate_gcode((t("endingGcode") or "").replace(script_sep, "\n"))
        # Simplify3D writes the heat-up itself unless the script does
        heats = re.search(r"^\s*M1(04|09|40|90)\b|\{nozzle_temp|\{bed_temp", start, re.M | re.I)
        head = ["G90", "M82", "M106 S0"]
        if not heats:
            head.append("{heat_up}")
        start = "\n".join(head) + "\n" + start.strip() + f"\nT{tool}"
        if not re.search(r"^\s*M104\s+S0|heaters_off", end, re.M | re.I):
            end = end.rstrip() + "\n{heaters_off}"
        printer = {
            "label": f"{'Delta' if delta else 'Printer'} {bx:g} x {by:g} x {sz:g}",
            "vendor": "My Printers", "bed": [bx, by], "height": sz, "firmware": firmware,
            "shape": shape, "origin": origin, "nozzle": nd, "heaters": heaters,
            "start_gcode": start.strip(), "end_gcode": end.strip(),
            "start_source": "imported", "imported_from": source, "progress": False,
            "prime": "none", "leveling": "",
        }
        for tag, what in (("layerChangeGcode", "layer change"), ("retractionGcode", "retraction"),
                          ("toolChangeGcode", "tool change")):
            if (t(tag) or "").strip():
                notes.append(f"The profile's {what} script is not used")
        if (t("postProcessing") or "").strip():
            notes.append("The profile's post-processing commands are not used")
        extra_start = [l.strip() for l in (t("startingGcode") or "").split(script_sep)
                       if re.match(r"\s*M(92|301|500|665)\b", l)]
        if extra_start:
            notes.append("The start G-code changes machine settings (" + ", ".join(
                l.split(";")[0].strip() for l in extra_start) + "): kept, check them")
    return {"kind": "Simplify3D profile", "name": name, "printer": printer,
            "profile": {"name": name, "settings": s, "heaters": heater_temps,
                        "notes": "; ".join(notes), "source": source},
            "notes": notes}


def _s3d_header_pairs(lines):
    """Simplify3D writes its settings as ';   key,value' lines at the top of
    its G-code. Returns the (key, value) pairs in order (keys repeat in
    version 5: one block per extruder / heater / fan) and the version."""
    pairs, version = [], 0
    for l in lines[:3000]:
        if version == 0:
            m = re.search(r"Simplify3D\(R\) Version (\d+)", l)
            if m:
                version = int(m.group(1))
        m = re.match(r";\s{2,}(\w+),(.*)$", l)
        if m:
            pairs.append((m.group(1), m.group(2).strip()))
        elif pairs and not l.startswith(";"):
            break
    return pairs, version


def _xml(tag, value):
    from xml.sax.saxutils import escape
    return f"<{tag}>{escape(str(value))}</{tag}>"


def _s3d4_header(pairs, source):
    """Version 4: the .fff tags, extruder ones with 'extruder' in front,
    heaters as parallel comma lists. Rebuilt as a .fff and read by read_fff."""
    from xml.sax.saxutils import escape
    kv = dict(pairs)
    parts = ['<?xml version="1.0"?>',
             f'<profile name="{escape(kv.get("processName") or os.path.splitext(source)[0])}">']
    names = kv.get("extruderName", "Extruder").split(",")
    ex = {}
    for k, v in kv.items():
        if k.startswith("extruder") and k != "extruderName":
            tag = k[len("extruder"):]
            ex[tag[:1].lower() + tag[1:]] = v.split(",")[0]
    parts.append(f'<extruder name="{escape(names[0])}">'
                 + "".join(_xml(k, v) for k, v in ex.items()) + "</extruder>")
    skip = ("temperature", "fan", "extruder")
    for k, v in kv.items():
        if not k.startswith(skip):
            parts.append(_xml(k, v))
    tn = kv.get("temperatureName", "").split(",")
    nums = kv.get("temperatureNumber", "").split(",")
    beds = kv.get("temperatureHeatedBed", "").split(",")
    stab = kv.get("temperatureStabilizeAtStartup", "").split(",")
    counts = [int(_num(c, 1)) for c in kv.get("temperatureSetpointCount", "").split(",") if c.strip()]
    layers = kv.get("temperatureSetpointLayers", "").split(",")
    temps = kv.get("temperatureSetpointTemperatures", "").split(",")
    i = 0
    for j, name in enumerate(tn):
        if not name.strip():
            continue
        c = counts[j] if j < len(counts) else 1
        sp = "".join(f'<setpoint layer="{layers[i + q] if i + q < len(layers) else 1}" '
                     f'temperature="{temps[i + q] if i + q < len(temps) else 0}"/>'
                     for q in range(c))
        i += c
        parts.append(f'<temperatureController name="{escape(name)}">'
                     + _xml("temperatureNumber", nums[j] if j < len(nums) else 0)
                     + _xml("isHeatedBed", beds[j] if j < len(beds) else 0)
                     + _xml("stabilizeAtStartup", stab[j] if j < len(stab) else 1)
                     + sp + "</temperatureController>")
    fl = [a for a in kv.get("fanLayers", "").split(",") if a.strip()]
    fs = kv.get("fanSpeeds", "").split(",")
    if fl:
        parts.append("<fanSpeed>" + "".join(f'<setpoint layer="{a}" speed="{b}"/>'
                                            for a, b in zip(fl, fs)) + "</fanSpeed>")
    parts.append("</profile>")
    return read_fff("".join(parts), source)


_S3D5_EXTRUDER = {"toolheadNumber", "nozzleDiameter", "extrusionMultiplier", "extrusionWidthMode",
                  "extrusionWidth", "useRetraction", "retractDistance", "extraRestartDistance",
                  "retractVerticalLift", "retractSpeed", "useCoasting", "coastingDistance",
                  "useWiping", "wipingDistance", "speedMaxFlowRate", "toolheadOffsetX",
                  "toolheadOffsetY", "filamentDiameter", "filamentPricePerKilogram",
                  "filamentDensity"}


def _s3d5_header(pairs, source):
    """Version 5: blocks of keys per extruder / temperature controller / fan
    (the block starts with 'extruder', 'temperatureController', 'fan'),
    scripts with '|' between lines. Rebuilt as a .fff and read by read_fff."""
    from xml.sax.saxutils import escape
    g, extruders, heaters, fans = {}, [], [], []
    cur = None
    for k, v in pairs:
        if k == "extruder":
            cur = ("e", {"name": v})
            extruders.append(cur[1])
        elif k == "temperatureController":
            cur = ("t", {"name": v})
            heaters.append(cur[1])
        elif k == "fan":
            cur = ("f", {"name": v})
            fans.append(cur[1])
        elif cur and cur[0] == "e" and k in _S3D5_EXTRUDER:
            cur[1][k] = v
        elif cur and cur[0] == "t" and (k.startswith(("temperature", "cooldown")) or k in (
                "enableTemperatureController", "stabilizeAtStartup", "useIdleCooldown")):
            cur[1][k] = v
        elif cur and cur[0] == "f" and ("fan" in k.lower() or k.startswith("blip")):
            cur[1][k] = v
        else:
            cur = None
            g.setdefault(k, v)
    prim_name = g.get("primaryExtruder")
    prim = next((i for i, e in enumerate(extruders) if e["name"] == prim_name), 0)
    e = extruders[prim] if extruders else {}
    nd = _num(e.get("nozzleDiameter"), 0.4)
    width = _num(e.get("extrusionWidth"), nd * 1.2)
    if e.get("extrusionWidthMode", "manual") == "auto":
        width = nd * 1.2
    lh = _num(g.get("layerHeight"), 0.2)
    if g.get("firstLayerUnits", "percentage") == "percentage":
        flp = _num(g.get("firstLayerHeightPercentage"), 100)
        fsp = _num(g.get("firstLayerSpeedPercentage"), 100) / 100.0
    else:
        flp = _num(g.get("firstLayerHeightAbsolute"), lh) / lh * 100.0
        fsp = (_num(g.get("firstLayerSpeedAbsolute"), 1800)
               / max(_num(g.get("defaultPrintSpeed"), 3600), 1.0))
    vol_round = g.get("buildVolumeShape") == "cylindrical"
    bx = _num(g.get("buildVolumeDiameter") if vol_round else g.get("buildVolumeX"), 200)
    by = bx if vol_round else _num(g.get("buildVolumeY"), 200)
    f = {
        "primaryExtruder": prim, "layerHeight": lh, "firstLayerHeightPercentage": flp,
        "perimeterOutlines": g.get("outlinePerimeters", 2),
        "topSolidLayers": g.get("topSolidLayers", 3), "bottomSolidLayers": g.get("bottomSolidLayers", 3),
        "infillPercentage": g.get("sparseInfillPercentage", 15),
        "defaultSpeed": g.get("defaultPrintSpeed", 3600),
        "outlineUnderspeed": _num(g.get("outerPerimeterSpeedPercentage"), 100) / 100.0,
        "solidInfillUnderspeed": _num(g.get("solidInfillSpeedPercentage"), 100) / 100.0,
        "supportUnderspeed": _num(g.get("sparseSupportSpeedPercentage"), 100) / 100.0,
        "firstLayerUnderspeed": fsp, "rapidXYspeed": g.get("travelSpeedXY", 6000),
        "filamentDiameters": "|".join(x.get("filamentDiameter", "1.75") for x in extruders) or "1.75",
        "filamentDensities": "|".join(x.get("filamentDensity", "1.25") for x in extruders) or "1.25",
        "adjustSpeedForCooling": g.get("reduceSpeedForQuickLayers", "0"),
        "minSpeedLayerTime": g.get("speedMaxQuickLayerTime", 0),
        "useSkirt": g.get("useSkirt", "0"), "skirtOffset": g.get("skirtOffset", 0),
        "skirtOutlines": g.get("skirtOutlines", 1), "spiralVaseMode": g.get("useVaseMode", "0"),
        "useRetractionMinTravel": g.get("useRetractionMinTravel", "0"),
        "retractionMinTravel": g.get("retractionMinTravel", 0),
        "machineTypeOverride": "1" if vol_round else "0",
        "strokeXoverride": bx, "strokeYoverride": by, "strokeZoverride": g.get("buildVolumeZ", 200),
        "originOffsetXoverride": g.get("originOffsetX", 0),
        "originOffsetYoverride": g.get("originOffsetY", 0),
        "startingGcode": g.get("startingScript", ""), "endingGcode": g.get("endingScript", ""),
        "layerChangeGcode": g.get("preLayerChangeScript", "") + g.get("postLayerChangeScript", ""),
        "retractionGcode": g.get("preRetractionScript", "") + g.get("postRetractionScript", ""),
        "toolChangeGcode": g.get("preToolChangeScript", "") + g.get("postToolChangeScript", ""),
        "postProcessing": g.get("postProcessingScript", ""),
    }
    parts = ['<?xml version="1.0"?>',
             f'<profile name="{escape(g.get("profileName") or os.path.splitext(source)[0])}">']
    for x in extruders:
        parts.append(f'<extruder name="{escape(x["name"])}">'
                     + _xml("toolheadNumber", x.get("toolheadNumber", 0))
                     + _xml("diameter", x.get("nozzleDiameter", 0.4))
                     + _xml("width", width if x is e else x.get("extrusionWidth", 0.48))
                     + _xml("extrusionMultiplier", x.get("extrusionMultiplier", 1))
                     + _xml("useRetract", x.get("useRetraction", 1))
                     + _xml("retractionDistance", x.get("retractDistance", 0))
                     + _xml("retractionSpeed", x.get("retractSpeed", 1800))
                     + _xml("retractionZLift", x.get("retractVerticalLift", 0)) + "</extruder>")
    for k, v in f.items():
        parts.append(_xml(k, v))
    for h in heaters:
        if h.get("enableTemperatureController", "1") == "0":
            continue
        kind = h.get("temperatureType", "extruder")
        sp = "".join(f'<setpoint layer="{a}" temperature="{b}"/>' for a, b in
                     (q.split("|", 1) for q in h.get("temperatureSetpoints", "1|0").split(",")
                      if "|" in q))
        parts.append(f'<temperatureController name="{escape(h["name"])}">'
                     + _xml("temperatureNumber", h.get("temperatureNumber", 0))
                     + _xml("isHeatedBed", 1 if kind == "platform" else 0)
                     + _xml("isChamber", 1 if kind == "chamber" else 0)
                     + _xml("stabilizeAtStartup", h.get("stabilizeAtStartup", 1))
                     + sp + "</temperatureController>")
    if fans:
        sp = "".join(f'<setpoint layer="{a}" speed="{b}"/>' for a, b in
                     (q.split("|", 1) for q in fans[0].get("fanSetpoints", "1|0").split(",")
                      if "|" in q))
        parts.append(f"<fanSpeed>{sp}</fanSpeed>")
    parts.append("</profile>")
    return read_fff("".join(parts), source, script_sep="|")


# --------------------------------------------------------------------------
# PrusaSlicer / SuperSlicer / Orca / Bambu: key = value
# --------------------------------------------------------------------------

def _parse_ini(text):
    kv = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] in "#;[":
            continue
        if "=" in line:
            k, _, v = line.partition("=")
            kv.setdefault(k.strip(), v.strip())
    return kv


def _flatten_json(data):
    out = {}
    for k, v in data.items():
        if isinstance(v, list) and v and not isinstance(v[0], (dict, list)):
            out[k] = v if k in ("printable_area", "bed_shape") else v[0]
        elif not isinstance(v, (dict, list)):
            out[k] = v
    return out


def _unescape(v):
    v = str(_first(v) or "")
    if len(v) >= 2 and v[0] == v[-1] == '"':
        v = v[1:-1]
    return v.replace("\\n", "\n").replace('\\"', '"')


def _pick(kv, *keys):
    for k in keys:
        if k in kv and str(_first(kv[k])).strip() not in ("", "nil"):
            return kv[k]
    return None


def read_keyvalues(kv, source, kind="slicer config", start_end=None):
    """PrusaSlicer-family settings (also what they write into G-code)."""
    notes = []
    s = {}
    nd = _num(_pick(kv, "nozzle_diameter"), None)

    def put(key, *names, scale=1.0, cast=float, pct_of=None):
        v = _pick(kv, *names)
        if v is None:
            return
        x = _num(v)
        if x is None:
            return
        if _pct(v):
            if pct_of is None:
                return
            x = pct_of * x / 100.0
        s[key] = cast(x * scale)

    if nd:
        s["nozzle_diameter"] = nd
    put("layer_height", "layer_height")
    put("first_layer_height", "first_layer_height", "initial_layer_print_height",
        pct_of=s.get("layer_height"))
    w = _pick(kv, "perimeter_extrusion_width", "extrusion_width", "line_width", "inner_wall_line_width")
    if w is not None and _num(w):
        x = _num(w)
        if _pct(w) and nd:
            x = nd * x / 100.0
        if not _pct(w) or nd:
            s["line_width"], s["auto_width"] = x, False
    put("walls", "perimeters", "wall_loops", cast=int)
    put("top_layers", "top_solid_layers", "top_shell_layers", cast=int)
    put("bottom_layers", "bottom_solid_layers", "bottom_shell_layers", cast=int)
    fill = _pick(kv, "fill_density", "sparse_infill_density")
    if fill is not None and _num(fill) is not None:
        x = _num(fill)
        s["infill_percent"] = x if (_pct(fill) or x > 1.0) else x * 100.0   # '20%' or 0.2
    put("speed_wall", "perimeter_speed", "inner_wall_speed")
    put("speed_outer", "external_perimeter_speed", "outer_wall_speed", pct_of=s.get("speed_wall"))
    put("speed_infill", "infill_speed", "sparse_infill_speed")
    put("speed_solid", "solid_infill_speed", "internal_solid_infill_speed",
        pct_of=s.get("speed_infill"))
    put("speed_first", "first_layer_speed", "initial_layer_speed", pct_of=s.get("speed_wall"))
    put("speed_support", "support_material_speed", "support_speed")
    put("travel_speed", "travel_speed")
    if "speed_outer" in s:
        s["speed_spiral"] = s["speed_outer"]
    put("retract_length", "retract_length", "retraction_length")
    put("retract_speed", "retract_speed", "retraction_speed")
    put("deretract_speed", "deretract_speed", "deretraction_speed")
    if s.get("deretract_speed", 1) == 0 and "retract_speed" in s:
        s["deretract_speed"] = s["retract_speed"]
    put("zhop", "retract_lift", "z_hop")
    put("retract_min_dist", "retract_before_travel", "retraction_minimum_travel")
    put("filament_diameter", "filament_diameter")
    put("filament_density", "filament_density")
    put("global_flow", "extrusion_multiplier", "filament_flow_ratio")
    put("nozzle_temp", "temperature", "nozzle_temperature", cast=int)
    put("nozzle_temp_first", "first_layer_temperature", "nozzle_temperature_initial_layer", cast=int)
    put("bed_temp", "bed_temperature", "hot_plate_temp", cast=int)
    put("bed_temp_first", "first_layer_bed_temperature", "bed_temperature_initial_layer_single",
        "hot_plate_temp_initial_layer", cast=int)
    fan = _pick(kv, "max_fan_speed", "fan_max_speed")
    if fan is not None:
        s["fan_speed"] = round(_num(fan, 100) / 100.0, 3)
    put("fan_first_layer", "disable_fan_first_layers", "close_fan_the_first_x_layers", cast=int)
    put("min_layer_time", "slowdown_below_layer_time", "slow_down_layer_time")
    put("max_volumetric", "filament_max_volumetric_speed")
    loops = _pick(kv, "skirts", "skirt_loops")
    if loops is not None and _num(loops, 0) > 0:
        s["adhesion"] = "SKIRT"
        s["skirt_loops"] = int(_num(loops))
        put("skirt_distance", "skirt_distance")
    if str(_first(_pick(kv, "spiral_vase", "spiral_mode")) or "0") in ("1", "true"):
        s["mode"] = "SPIRAL"
    ft = _pick(kv, "filament_type")
    s["filament"] = "CUSTOM"
    if ft:
        name = _filament_name(_first(ft) if not isinstance(ft, str) else ft.split(";")[0])
        if name != "CUSTOM":
            notes.append(f"Material: {name}")
    notes += _settings_notes(s)
    # ---- the machine
    printer = None
    pts = _corner_list(_pick(kv, "bed_shape", "printable_area") or "")
    if pts:
        bx, by, shape, origin = bed_from_corners(pts)
        height = _num(_pick(kv, "max_print_height", "printable_height"), 200.0)
        flavor = str(_first(_pick(kv, "gcode_flavor")) or "").lower()
        firmware = ("klipper" if "klipper" in flavor else "rrf" if "reprapfirmware" in flavor
                    else "marlin")
        name = str(_first(_pick(kv, "printer_model", "printer_settings_id", "printer_name",
                                 "name")) or "Imported printer").strip('"')
        start = _unescape(_pick(kv, "start_gcode", "machine_start_gcode") or "")
        end = _unescape(_pick(kv, "end_gcode", "machine_end_gcode") or "")
        if start_end:
            start, end = start_end
        if "bambu" in name.lower() or re.search(r"^\s*M620\b", start, re.M):
            firmware = "bambu"
        printer = {"label": name, "vendor": "My Printers", "bed": [bx, by], "height": height,
                   "firmware": firmware, "shape": shape, "origin": origin,
                   "nozzle": nd or 0.4, "start_gcode": start or None, "end_gcode": end or None,
                   "start_source": "imported" if start else None, "imported_from": source}
        if re.search(r"\{\s*if\b", start + end):
            notes.append("The start/end G-code has {if ...} conditions: GCODE_GEN does not "
                         "evaluate them, check the G-code")
    name = str(_first(_pick(kv, "print_settings_id", "name", "printer_settings_id")) or
               os.path.splitext(source)[0]).strip('"')
    return {"kind": kind, "name": name, "printer": printer,
            "profile": {"name": name, "settings": s, "heaters": {}, "notes": "; ".join(notes),
                        "source": source},
            "notes": notes}


# --------------------------------------------------------------------------
# Cura
# --------------------------------------------------------------------------

_CURA = {
    "layer_height": "layer_height", "layer_height_0": "first_layer_height",
    "line_width": "line_width", "wall_line_count": "walls", "top_layers": "top_layers",
    "bottom_layers": "bottom_layers", "infill_sparse_density": "infill_percent",
    "speed_wall_0": "speed_outer", "speed_wall_x": "speed_wall", "speed_infill": "speed_infill",
    "speed_topbottom": "speed_solid", "speed_layer_0": "speed_first", "speed_travel": "travel_speed",
    "speed_support": "speed_support",
    "retraction_amount": "retract_length", "retraction_speed": "retract_speed",
    "retraction_prime_speed": "deretract_speed", "retraction_hop": "zhop",
    "retraction_min_travel": "retract_min_dist",
    "material_print_temperature": "nozzle_temp",
    "material_print_temperature_layer_0": "nozzle_temp_first",
    "material_bed_temperature": "bed_temp", "material_bed_temperature_layer_0": "bed_temp_first",
    "material_diameter": "filament_diameter", "machine_nozzle_size": "nozzle_diameter",
    "cool_min_layer_time": "min_layer_time", "skirt_line_count": "skirt_loops",
    "skirt_gap": "skirt_distance", "brim_line_count": "brim_lines",
}
_INT = {"walls", "top_layers", "bottom_layers", "skirt_loops", "brim_lines",
        "nozzle_temp", "nozzle_temp_first", "bed_temp", "bed_temp_first", "fan_first_layer"}


def _cura_settings(values):
    s, notes = {}, []
    for k, v in values.items():
        if str(v).startswith("="):
            continue                  # a formula, not a number
        if k in _CURA:
            x = _num(v)
            if x is not None:
                key = _CURA[k]
                s[key] = int(x) if key in _INT else x
        elif k == "material_flow":
            s["global_flow"] = _num(v, 100) / 100.0
        elif k == "cool_fan_speed":
            s["fan_speed"] = _num(v, 100) / 100.0
        elif k == "cool_fan_full_layer":
            s["fan_first_layer"] = max(int(_num(v, 2)) - 1, 0)
        elif k == "adhesion_type":
            s["adhesion"] = {"skirt": "SKIRT", "brim": "BRIM", "none": "NONE"}.get(str(v).strip(),
                                                                               "NONE")
            if str(v).strip() == "raft":
                notes.append("Raft adhesion is not supported: none is used")
        elif k == "magic_spiralize" and str(v).lower() == "true":
            s["mode"] = "SPIRAL"
    if "line_width" in s:
        s["auto_width"] = False
    if "speed_outer" in s:
        s["speed_spiral"] = s["speed_outer"]
    if s:
        s["filament"] = "CUSTOM"
    return s, notes


def _cura_ini_values(text):
    vals, inside = {}, False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            inside = line == "[values]"
            continue
        if inside and "=" in line:
            k, _, v = line.partition("=")
            vals.setdefault(k.strip(), v.strip())
    return vals


def read_curaprofile(path, source):
    vals = {}
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if n.startswith("__MACOSX") or n.endswith("/"):
                continue
            vals.update({k: v for k, v in _cura_ini_values(
                z.read(n).decode("utf-8", "replace")).items() if k not in vals})
    s, notes = _cura_settings(vals)
    notes.append("A Cura profile holds only the settings that differ from the printer's "
                 "defaults: the rest stays as it is")
    name = os.path.splitext(source)[0]
    return {"kind": "Cura profile", "name": name, "printer": None,
            "profile": {"name": name, "settings": s, "heaters": {}, "notes": "; ".join(notes),
                        "source": source}, "notes": notes}


def read_cura_definition(data, source):
    ov = {k: (v.get("default_value") if isinstance(v, dict) else v)
          for k, v in (data.get("overrides") or {}).items()}
    s, notes = _cura_settings({k: v for k, v in ov.items() if v is not None})
    bx = _num(ov.get("machine_width"), 200.0)
    by = _num(ov.get("machine_depth"), 200.0)
    bz = _num(ov.get("machine_height"), 200.0)
    shape = "round" if str(ov.get("machine_shape", "")).lower() == "elliptic" else "rect"
    origin = "center" if str(ov.get("machine_center_is_zero", "")).lower() in ("true", "1") else "corner"
    flavor = str(ov.get("machine_gcode_flavor", "")).lower()
    firmware = "rrf" if "reprap (reprap)" in flavor else "marlin"
    start = ov.get("machine_start_gcode") or None
    end = ov.get("machine_end_gcode") or None
    name = data.get("name") or os.path.splitext(os.path.splitext(source)[0])[0]
    printer = {"label": name, "vendor": (data.get("metadata") or {}).get("manufacturer") or "My Printers",
               "bed": [bx, by], "height": bz, "firmware": firmware, "shape": shape,
               "origin": origin, "nozzle": s.get("nozzle_diameter", 0.4),
               "start_gcode": start, "end_gcode": end,
               "start_source": "imported" if start else None, "imported_from": source}
    if data.get("inherits") and data.get("inherits") != "fdmprinter":
        notes.append(f"It inherits from '{data['inherits']}': only its own values were read")
    return {"kind": "Cura machine definition", "name": name, "printer": printer,
            "profile": {"name": name, "settings": s, "heaters": {}, "notes": "; ".join(notes),
                        "source": source}, "notes": notes}


def _cura_gcode_settings(lines):
    blob = "".join(l[len(";SETTING_3 "):].rstrip("\n") for l in lines[-400:]
                   if l.startswith(";SETTING_3 "))
    if not blob:
        return None
    try:
        data = json.loads(blob)
    except ValueError:
        return None
    vals = _cura_ini_values(data.get("global_quality", ""))
    for q in data.get("extruder_quality", []) or []:
        for k, v in _cura_ini_values(q).items():
            vals.setdefault(k, v)
    return vals


# --------------------------------------------------------------------------
# sliced G-code
# --------------------------------------------------------------------------

def read_gcode(lines, source):
    """Whichever slicer wrote it: its settings, and its start/end G-code."""
    lines = [l.rstrip("\r\n") for l in lines]
    pairs, version = _s3d_header_pairs(lines)
    if version and pairs:
        res = (_s3d5_header if version >= 5 else _s3d4_header)(pairs, source)
        res["kind"] = f"Simplify3D {version} G-code"
        return res
    kv = {}
    for l in lines[-6000:] + lines[:600]:
        m = re.match(r";\s*([A-Za-z_][\w]*)\s*=\s?(.*)$", l)
        if m:
            kv.setdefault(m.group(1), m.group(2))
    start_end = None
    try:
        got = printers.extract_start_end(lines)
        start_end = ("\n".join(got["start"]), "\n".join(got["end"]))
    except Exception:
        got = None
    if len(kv) > 20:
        res = read_keyvalues(kv, source, kind="sliced G-code", start_end=start_end)
        if res["printer"] is not None and got:
            res["printer"]["start_source"] = "sliced"
            res["printer"]["temps_in_start"] = {"nozzle": got.get("nozzle"), "bed": got.get("bed")}
        return res
    cura = _cura_gcode_settings(lines)
    s, notes = _cura_settings(cura or {})
    notes.append("Cura G-code holds no build volume and only the settings that differ from "
                 "the defaults")
    name = os.path.splitext(source)[0]
    printer = None
    if got and start_end and start_end[0].strip():
        det = printers.detect_from_lines(lines)
        base = printers.get(det["slug"]) if det.get("slug") else None
        if base is not None:
            printer = {"label": base["label"], "vendor": "My Printers",
                       "bed": list(base["bed"]), "height": base["height"],
                       "firmware": base["firmware"], "based_on": det["slug"],
                       "start_gcode": start_end[0], "end_gcode": start_end[1],
                       "start_source": "sliced", "imported_from": source,
                       "temps_in_start": {"nozzle": got.get("nozzle"), "bed": got.get("bed")}}
        else:
            notes.append("The printer is not known: only the print settings were taken")
    return {"kind": "Cura G-code" if cura else "G-code", "name": name, "printer": printer,
            "profile": {"name": name, "settings": s, "heaters": {}, "notes": "; ".join(notes),
                        "source": source}, "notes": notes}


# --------------------------------------------------------------------------
# matching an imported machine with a known printer
# --------------------------------------------------------------------------

def match_builtin(fields):
    """A built-in printer this imported machine is, or None. A round bed
    also matches when the file gives the square inside the circle (WASP's
    Simplify3D profiles: 283 mm for the Ø400 of a 4070)."""
    if not fields:
        return None
    bx, by = fields["bed"]
    bz = fields.get("height", 0)
    shape = fields.get("shape", "rect")
    for slug, p in printers.PRINTERS.items():
        if p.get("user") or abs(float(p["height"]) - float(bz)) > 1.0:
            continue
        if printers.bed_shape(p) != shape:
            continue
        pbx, pby = p["bed"]
        if shape == "round":
            for d in (bx, bx * math.sqrt(2.0)):
                if abs(d - pbx) / pbx < 0.03 and abs(by / bx * d - pby) / pby < 0.03:
                    return slug
        elif abs(bx - pbx) < 1.0 and abs(by - pby) < 1.0:
            return slug
    return None


_PLAIN = re.compile(
    r"^\s*(G90|G91|G21|M82|M83|M107|M106(\s+S\d+)?|M84.*|G28.*|G92\s+E0.*|T\d+|M117.*|"
    r"G[01]\s.*|G4\s.*|M400|M220\s+S100|M221\s+S100|\{heat_up\}|\{heaters_off\}|"
    r"M10[49](\s+[ST]\d+)*|M1[49]0(\s+S\d+)?|M10[49]\s+S0\s+T\d+|M104\s+T\d+\s+S0)?\s*(;.*)?$",
    re.I)


def unusual_lines(text):
    """Lines of a start/end G-code beyond heating, homing, moving and
    switching off: machine settings (M92 steps, M301 PID, M500 save...),
    vendor commands. Kept on the printer they came with."""
    return [l.strip() for l in str(text or "").splitlines() if not _PLAIN.match(l)]


def resolve_printer(res):
    """Which printer an import belongs to. Returns (slug, fields):
    (slug, None)  an existing printer fits (a built-in one when the file's
                  machine is it and its start/end is only heat and home;
                  or one of the user's printers with the same content)
    (None, fields) a new user printer is needed (fields for put_user)."""
    f = res.get("printer")
    if not f:
        return None, None
    temps = res.get("profile", {}).get("heaters") or {}
    m = match_builtin(f)
    if m:
        p = printers.get(m)
        have = {h.get("key") for h in p.get("heaters") or []}
        plain = not unusual_lines(f.get("start_gcode")) and not unusual_lines(f.get("end_gcode"))
        if plain and all(k in have for k, t in temps.items() if t and t > 0):
            return m, None
        # the same machine with its own start/end or heaters: a customised copy
        f = dict(f, based_on=m, vendor=p.get("vendor", "My Printers"), bed=list(p["bed"]),
                 height=p["height"], shape=printers.bed_shape(p), origin=p.get("origin", "corner"),
                 label=f"{p['label']} ({res.get('name') or 'imported'})")
        keys = {h["key"] for h in f.get("heaters") or []}
        f["heaters"] = list(f.get("heaters") or []) + [
            h for h in p.get("heaters") or [] if h["key"] not in keys]
    same = ("bed", "height", "shape", "origin", "firmware", "start_gcode", "end_gcode", "heaters")
    for slug, u in printers.USER.items():
        if all(_same(u.get(k), f.get(k)) for k in same):
            return slug, None
    return None, f


def _same(a, b):
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 1e-6
    return a == b

