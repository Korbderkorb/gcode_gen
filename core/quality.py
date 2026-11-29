"""Nozzle sizes and quality presets (0.20).

A print starts from two linked choices under the printer, as in Bambu
Studio and OrcaSlicer: the NOZZLE (0.2 / 0.4 / 0.6 / 0.8 ...) and a QUALITY
preset for that nozzle (layer height, first layer, line width, walls,
shells, infill and speeds together).

* Bambu Lab printers: Bambu Studio's own process presets for that model and
  nozzle, read from its installed profiles (compatible_printers holds
  '<model> <d> nozzle', e.g. 'Bambu Lab P1S 0.4 nozzle'). Bambu Studio has
  no mixed nozzle sizes on one printer (its H2D machine presets are 0.4/0.4,
  0.6/0.6 ...), so a two-nozzle Bambu printer has one size for both.
* Every other printer: a rule-based set from the nozzle diameter d
  (Fine / Standard / Draft = layer height 0.25 d / 0.5 d / 0.75 d, first
  layer at most 0.5 d ... see generic_presets).

numpy free, no bpy.
"""

import glob
import json
import os
import re

from . import toolchange

GENERIC_SIZES = (0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0, 1.2)

# Bambu Studio process keys -> scene settings (first found wins)
_BAMBU_KEYS = {
    "layer_height": ("layer_height",),
    "first_layer_height": ("initial_layer_print_height",),
    "line_width": ("inner_wall_line_width", "line_width", "outer_wall_line_width"),
    "walls": ("wall_loops",),
    "top_layers": ("top_shell_layers",),
    "bottom_layers": ("bottom_shell_layers",),
    "infill_percent": ("sparse_infill_density",),
    "speed_outer": ("outer_wall_speed",),
    "speed_wall": ("inner_wall_speed",),
    "speed_infill": ("sparse_infill_speed",),
    "speed_solid": ("internal_solid_infill_speed",),
    "speed_first": ("initial_layer_speed",),
    "speed_support": ("support_speed",),
    "travel_speed": ("travel_speed",),
}
INT_KEYS = ("walls", "top_layers", "bottom_layers")


def _num(v):
    if isinstance(v, list):
        v = v[0] if v else None
    if v in (None, ""):
        return None
    s = str(v).strip().rstrip("%")
    try:
        return float(s)
    except ValueError:
        return None


def _fmt(d):
    return f"{float(d):g}"


_PRESETS = {}


def bambu_presets(model, nozzle, folder=None):
    """[(name, settings)] of Bambu Studio's process presets for '<model>
    <nozzle> nozzle', sorted by layer height. Read once per model / nozzle."""
    folder = folder or toolchange.bambu_profiles_dir()
    if not folder or not model:
        return []
    want = f"{model} {_fmt(nozzle)} nozzle"
    key = (folder, want)
    if key in _PRESETS:
        return _PRESETS[key]
    out = []
    for path in glob.glob(os.path.join(folder, "process", "*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                j = json.load(f)
        except (OSError, ValueError):
            continue
        if str(j.get("instantiation", "true")).lower() == "false":
            continue
        if want not in (j.get("compatible_printers") or []):
            continue
        name = j.get("name") or os.path.splitext(os.path.basename(path))[0]
        try:
            full = toolchange._load_bambu(folder, "process", name)
        except Exception:
            full = j
        st = {}
        for ours, theirs in _BAMBU_KEYS.items():
            for t in theirs:
                v = _num(full.get(t))
                if v is not None and v > 0:
                    st[ours] = int(round(v)) if ours in INT_KEYS else v
                    break
        if "layer_height" not in st:
            continue
        st["auto_width"] = False
        shown = re.sub(r"\s*@BBL.*$", "", name).strip()
        out.append((shown, st))
    out.sort(key=lambda it: (it[1]["layer_height"], it[0]))
    # the same name twice (X1C / P1P variants of one preset): keep the first
    seen, uniq = set(), []
    for n, st in out:
        if n not in seen:
            seen.add(n)
            uniq.append((n, st))
    _PRESETS[key] = uniq
    return uniq


def bambu_nozzles(model, folder=None):
    """The nozzle sizes Bambu Studio has machine presets for (this model)."""
    folder = folder or toolchange.bambu_profiles_dir()
    if not folder or not model:
        return []
    out = set()
    for path in glob.glob(os.path.join(folder, "machine", f"{model} *nozzle.json")):
        m = re.match(re.escape(model) + r" ([\d.]+) nozzle\.json$", os.path.basename(path))
        if m:
            out.add(float(m.group(1)))
    return sorted(out)


def generic_presets(d):
    """Fine / Standard / Draft for a nozzle of diameter d (mm): layer height
    0.25 d / 0.5 d / 0.75 d (rounded to 0.02 mm), first layer at most 0.5 d
    and at least the layer height, line width 1.125 d (walls 1.05 d is the
    slicers' usual range), speeds a little lower for big nozzles (the flow
    limit of the filament slows them anyway)."""
    d = float(d)

    def r2(x):
        return max(round(x / 0.02) * 0.02, 0.04)
    out = []
    for name, f, speed in (("Fine", 0.25, 0.8), ("Standard", 0.5, 1.0), ("Draft", 0.75, 1.0)):
        lh = r2(d * f)
        st = {"layer_height": lh, "first_layer_height": max(r2(min(d * 0.5, 0.3 * d / 0.4)), lh),
              "line_width": round(d * 1.125, 3), "auto_width": False,
              "walls": 2 if d >= 0.6 else 3 if d <= 0.25 else 2,
              "top_layers": max(3, int(round(0.8 / lh))), "bottom_layers": max(3, int(round(0.6 / lh))),
              "infill_percent": 15.0,
              "speed_outer": round(60 * speed * (0.4 / d) ** 0.3),
              "speed_wall": round(100 * speed * (0.4 / d) ** 0.3),
              "speed_infill": round(150 * speed * (0.4 / d) ** 0.3),
              "speed_first": 30.0}
        out.append((f"{lh:.2f} mm {name}", st))
    return out


def sizes(slug, firmware, model, current=None):
    """The nozzle sizes offered for a printer."""
    out = bambu_nozzles(model) if firmware == "bambu" else []
    if not out:
        out = list(GENERIC_SIZES)
    if current and all(abs(current - x) > 1e-6 for x in out):
        out.append(round(float(current), 3))
    return sorted(out)


def presets(firmware, model, nozzle):
    """[(name, settings)] for this printer and nozzle."""
    if firmware == "bambu":
        got = bambu_presets(model, nozzle)
        if got:
            return got
    return generic_presets(nozzle)


def standard(presets_, d=None):
    """The Standard preset of a list (else the middle one). Several
    'Standard' presets (H2D 0.4: 0.16 / 0.20 / 0.24 mm): the one whose layer
    is nearest half the nozzle (Bambu Studio's default), else the first."""
    std = [(n, st) for n, st in presets_ if "Standard" in n]
    if std:
        if d and len(std) > 1:
            return min(std, key=lambda t: abs(float(t[1].get("layer_height", 0)) - 0.5 * d))
        return std[0]
    return presets_[len(presets_) // 2] if presets_ else (None, None)
