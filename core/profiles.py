"""Print profiles: the settings for one printer + extruder + nozzle + material.

A printer (printers.py) is the machine: bed, shape, origin, firmware, heaters,
start/end G-code. A profile is what a slicer calls a print / filament profile:
layer height, widths, speeds, temperatures, flow, retraction... One printer
has many of them (a WASP 4070 with a Spitfire 0.7 for PLA, the same with a
Zen for ABS + HIPS...).

A profile is a dict:
    name      shown in the list
    printers  slugs it is made for (optional)
    vendor    or: every printer of this maker (optional; neither = any printer)
    settings  scene.gcg property -> value (only the names in KEYS)
    heaters   extra heater key -> temperature (chamber, barrel...)
    notes     what the add-on could not take over (shown under the list)
    source    where it came from (a file name)

Built-in profiles come from core/wasp_profiles.py; the user's own are kept in
the printers file (printers.USER_PROFILES). No bpy in here.
"""

import re

from . import printers

# scene.gcg properties a profile may set, in the order they are applied:
# 'filament' first (picking a material fills in its temperatures), the nozzle
# before the widths (the nozzle can set the width), the width switch before
# the width itself.
KEYS = (
    "filament", "nozzle_diameter", "auto_width", "layer_height", "first_layer_height",
    "line_width", "walls", "top_layers", "bottom_layers", "infill_percent",
    "speed_outer", "speed_wall", "speed_spiral", "speed_first", "speed_solid",
    "speed_infill", "speed_support", "travel_speed",
    "use_min_layer_time", "min_layer_time", "min_speed", "global_flow",
    "retract_travel", "retract_length", "retract_speed", "deretract_speed",
    "retract_min_dist", "zhop",
    "filament_diameter", "filament_density", "nozzle_temp", "nozzle_temp_first",
    "bed_temp", "bed_temp_first", "fan_speed", "fan_first_layer", "max_volumetric",
    "adhesion", "skirt_loops", "skirt_distance", "brim_lines", "mode",
)

BUILTIN = {}


def _load_builtin():
    try:
        from . import wasp_profiles
    except ImportError:          # the data file is optional
        return
    for pid, pr in wasp_profiles.PROFILES.items():
        BUILTIN[pid] = dict(pr, builtin=True)


_load_builtin()


def all_profiles():
    out = dict(BUILTIN)
    for pid, pr in printers.USER_PROFILES.items():
        out[pid] = dict(pr, user=True)
    return out


def matches(pr, slug):
    p = printers.get(slug)
    if pr.get("printers"):
        return slug in pr["printers"] or (p.get("based_on") in pr["printers"])
    if pr.get("vendor"):
        return p.get("vendor") == pr["vendor"]
    return True


def for_printer(slug):
    """[(id, profile)] that fit this printer, the user's first, by name."""
    items = [(pid, pr) for pid, pr in all_profiles().items() if matches(pr, slug)]
    return sorted(items, key=lambda kv: (not kv[1].get("user"), kv[1]["name"].lower()))


def get(pid):
    return all_profiles().get(pid)


def new_id(name):
    base = "prof_" + (re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_") or "profile")
    pid, i = base, 2
    existing = all_profiles()
    while pid in existing:
        pid = f"{base}_{i}"
        i += 1
    return pid


def clean(settings):
    """Only the settings a profile may carry."""
    return {k: settings[k] for k in KEYS if k in settings and settings[k] is not None}


def put(pid, profile):
    pr = dict(profile)
    pr["settings"] = clean(pr.get("settings") or {})
    pr.pop("user", None)
    pr.pop("builtin", None)
    printers.USER_PROFILES[pid] = pr
    printers.save_user()


def remove(pid):
    printers.USER_PROFILES.pop(pid, None)
    printers.save_user()
