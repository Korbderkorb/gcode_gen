"""From a Toolpath to G-code, three ways.

1. write_geometry  -- the Grasshopper geometry file (';GH_CONFIG' header and
   ';GH FLOW= SPEED= PAUSE= TRAVEL=' per point), byte-compatible with what
   GCode_Generator.py writes, so the CustomGcode merger (CLI or web page)
   accepts it unchanged.
2. merge_reference -- that file merged into a sliced reference (BambuStudio
   .gcode.3mf or a Marlin .gcode) by the vendored merger itself: the
   reference's own start/end, calibration, Bambu container. The most faithful
   route for Bambu printers.
3. emit_standalone -- complete G-code with no reference: start/end from
   printers.py, extrusion from the line cross-section, retraction, pauses,
   fan and temperature changes, layer markers.

No bpy in here.
"""

import io
import math
import os
import shutil
import tempfile
import contextlib
from datetime import datetime

import numpy as np

from . import printers
from .toolpath import F

SPEED_MIN_MMS = 3.0
SPEED_MAX_MMS = 300.0
EPS_DUP = 0.0005
VERSION = "0.27.0"


def line_area(w, h):
    """Cross-section of a printed line (mm^2): a rectangle with round sides;
    a round strand when it is as tall as it is wide."""
    w = np.asarray(w, float)
    h = np.asarray(h, float)
    rect = (w - h) * h + math.pi * (h * 0.5) ** 2
    round_ = math.pi * (np.minimum(w, h) * 0.5) ** 2
    return np.where(w > h, rect, round_)


def filament_area(d):
    return math.pi * (d * 0.5) ** 2


# --------------------------------------------------------------------------
# Per-segment numbers shared by the exporters, the stats and the preview
# --------------------------------------------------------------------------

def segments(tp, s):
    """Length, E, feedrate (mm/s), volumetric rate and time of every segment
    (the one ARRIVING at each point; index 0 is the approach, no E)."""
    n = len(tp.pos)
    L = tp.seg_lengths()
    pr = tp.printing()
    # FLOW/SPEED averaged over the two endpoints of a printing segment, as the
    # merger does; a segment starting at a travel landing uses its end value.
    flow = tp.flow.copy()
    spd = tp.speed.copy()
    if n > 1:
        f_avg = (tp.flow[:-1] + tp.flow[1:]) * 0.5
        s_avg = (tp.speed[:-1] + tp.speed[1:]) * 0.5
        both = pr[1:] & ~tp.travel[:-1]
        flow[1:] = np.where(both, f_avg, tp.flow[1:])
        spd[1:] = np.where(both, s_avg, tp.speed[1:])
    area = line_area(tp.width, tp.height)
    fa = filament_area(s["filament_diameter"])
    e_per_mm = area * flow * s.get("global_flow", 1.0) / fa
    E = np.where(pr & (L > 0.001), L * e_per_mm, 0.0)
    v = np.clip(spd * s.get("speed_factor", 1.0), SPEED_MIN_MMS, s.get("max_speed", SPEED_MAX_MMS))
    v = np.where(pr, v, np.maximum(spd, 1.0))
    t_plain = np.where(L > 0, L / np.maximum(v, 1e-6), 0.0)
    # Overhang slowdown: the more of the line hangs in the air, the slower,
    # down to overhang_speed for a line with nothing below it.
    ov_slowed = np.zeros(n, bool)
    if s.get("overhang_slowdown", True) and n and getattr(tp, "overhang", None) is not None:
        ov = tp.overhang.copy()
        if n > 1:
            ov[1:] = np.maximum(tp.overhang[1:], np.where(pr[1:] & ~tp.travel[:-1], tp.overhang[:-1], 0.0))
        thr = float(s.get("overhang_threshold", 0.25))
        k = np.clip((ov - thr) / max(1.0 - thr, 1e-6), 0.0, 1.0)
        target = v * (1.0 - k) + float(s.get("overhang_speed", 15.0)) * k
        ov_slowed = pr & (k > 0) & (target < v)
        v = np.where(ov_slowed, np.maximum(target, SPEED_MIN_MMS), v)
    t_ov0 = np.where(L > 0, L / np.maximum(v, 1e-6), 0.0)
    # Texture overhangs: where the effects push a line out past the layer
    # below (tp.overhang_tex, set after the effects ran), a speed of its own.
    tex_slowed = np.zeros(n, bool)
    tov = getattr(tp, "overhang_tex", None)
    if s.get("texture_overhang_slowdown", False) and n and tov is not None and len(tov) == n:
        ov = tov.copy()
        if n > 1:
            ov[1:] = np.maximum(tov[1:], np.where(pr[1:] & ~tp.travel[:-1], tov[:-1], 0.0))
        thr = float(s.get("texture_overhang_threshold", 0.25))
        k = np.clip((ov - thr) / max(1.0 - thr, 1e-6), 0.0, 1.0)
        target = v * (1.0 - k) + float(s.get("texture_overhang_speed", 20.0)) * k
        tex_slowed = pr & (k > 0) & (target < v)
        v = np.where(tex_slowed, np.maximum(target, SPEED_MIN_MMS), v)
    t_ov = np.where(L > 0, L / np.maximum(v, 1e-6), 0.0)
    # Volumetric limit: never ask more melt per second than the hot end gives.
    vol = area * flow * s.get("global_flow", 1.0) * v
    lim = s.get("max_volumetric", 0.0)
    limited = np.zeros(n, bool)
    if lim and lim > 0:
        over = pr & (vol > lim)
        if over.any():
            v = np.where(over, np.maximum(lim / np.maximum(area * flow * s.get("global_flow", 1.0), 1e-9), SPEED_MIN_MMS), v)
            limited = over
            vol = area * flow * s.get("global_flow", 1.0) * v
    # Min layer time: slow a whole layer that would print faster than it cools.
    t = np.where(L > 0, L / np.maximum(v, 1e-6), 0.0)
    t_vol = t.copy()
    mlt = s.get("min_layer_time", 0.0)
    slowed = 0
    if mlt and mlt > 0 and n:
        lay = tp.layer.astype(np.int64)
        nl = int(lay.max()) + 1
        lt = np.bincount(lay, weights=np.where(pr, t, 0.0), minlength=nl)
        fac = np.ones(nl)
        need = (lt > 0) & (lt < mlt)
        fac[need] = lt[need] / mlt
        f_pt = fac[lay]
        newv = np.where(pr, np.maximum(v * f_pt, s.get("min_speed", 10.0)), v)
        slowed = int(need.sum())
        v = newv
        t = np.where(L > 0, L / np.maximum(v, 1e-6), 0.0)
        vol = np.where(pr, area * flow * s.get("global_flow", 1.0) * v, 0.0)
    dwell = np.where(tp.pause > 0, tp.pause / 1000.0, 0.0)
    # what each slowdown cost, in seconds (printing segments only)
    extra = {
        "overhang": float((t_ov0 - t_plain)[pr].sum()),
        "texture_overhang": float((t_ov - t_ov0)[pr].sum()),
        "volumetric": float((t_vol - t_ov)[pr].sum()),
        "cooling": float((t - t_vol)[pr].sum()),
    }
    return {"L": L, "E": E, "v": v, "vol": np.where(pr, vol, 0.0), "t": t,
            "dwell": dwell, "printing": pr, "limited": limited,
            "slowed_layers": slowed, "e_per_mm": e_per_mm,
            "overhang_slowed": ov_slowed, "texture_slowed": tex_slowed, "extra": extra}


# Groups for the time breakdown: label, feature codes
TIME_GROUPS = [
    ("Outer wall", ("OUTER", "SPIRAL")),
    ("Inner walls", ("INNER",)),
    ("Top/bottom", ("SOLID", "BOTTOM")),
    ("Infill", ("INFILL",)),
    ("Wireframe", ("RING", "STRUT", "BRIDGE", "CANTILEVER", "BRACE")),
    ("Custom path", ("CUSTOM",)),
    ("Skirt/brim", ("SKIRT", "BRIM")),
    ("Support", ("SUPPORT", "INTERFACE")),
]


def travel_runs(tp, L):
    """(start, end, length) of every run of consecutive travel segments."""
    n = len(tp.pos)
    tr = tp.travel.copy()
    if n:
        tr[0] = False
    if not tr.any():
        return []
    d = np.diff(np.concatenate([[0], tr.astype(np.int8), [0]]))
    starts = np.nonzero(d == 1)[0]
    ends = np.nonzero(d == -1)[0] - 1
    cs = np.concatenate([[0.0], np.cumsum(L)])
    return [(int(a), int(b), float(cs[b + 1] - cs[a])) for a, b in zip(starts, ends)]


def estimate(tp, s, seg=None):
    seg = seg or segments(tp, s)
    fa = filament_area(s["filament_diameter"])
    e_total = float(seg["E"].sum())
    pr = seg["printing"]
    t_print = float(seg["t"][pr].sum())
    t_travel = float(seg["t"][~pr].sum())
    t_dwell = float(seg["dwell"].sum())
    lay = tp.layer.astype(np.int64) if len(tp.pos) else np.zeros(0, np.int64)
    nl = int(lay.max()) + 1 if len(lay) else 0
    layer_time = np.bincount(lay, weights=seg["t"] + seg["dwell"], minlength=nl) if nl else np.zeros(0)
    # retractions: every travel run long enough (as the exporters do it)
    runs = travel_runs(tp, seg["L"])
    n_retract = 0
    if s.get("retract_travel", True) and s.get("retract_length", 0) > 0:
        n_retract = sum(1 for a, b, ln in runs if ln >= s.get("retract_min_dist", 1.5))
    rl = float(s.get("retract_length", 0.0))
    t_retract = n_retract * (rl / max(s.get("retract_speed", 35.0), 1e-6)
                             + rl / max(s.get("deretract_speed", 30.0), 1e-6))
    # travel split: z-hops (vertical moves) and the moves across
    dz = np.zeros(len(tp.pos))
    if len(tp.pos) > 1:
        dz[1:] = np.abs(np.diff(tp.pos[:, 2]))
    hop = (~pr) & (seg["L"] > 0) & (dz > seg["L"] * 0.95)
    t_hop = float(seg["t"][hop].sum())
    by_feature = []
    feats = tp.feature
    for label, codes in TIME_GROUPS:
        m = pr & np.isin(feats, [F[c] for c in codes])
        tt = float(seg["t"][m].sum())
        if tt > 0:
            by_feature.append((label, tt, codes[0]))
    rest = t_print - sum(t for _, t, _ in by_feature)
    if rest > 0.5:
        by_feature.append(("Other", rest, "CUSTOM"))
    total = t_print + t_travel + t_dwell + t_retract
    return {
        "time_s": total,
        "print_s": t_print, "travel_s": t_travel - t_hop, "hop_s": t_hop, "dwell_s": t_dwell,
        "retract_s": t_retract, "retractions": n_retract, "travels": len(runs),
        "by_feature": by_feature, "extra": seg.get("extra", {}),
        "overhang_moves": int(seg.get("overhang_slowed", np.zeros(0, bool)).sum()),
        "texture_moves": int(seg.get("texture_slowed", np.zeros(0, bool)).sum()),
        "filament_mm": e_total,
        "filament_g": e_total * fa * s.get("filament_density", 1.24) / 1000.0,
        "volume_mm3": e_total * fa,
        "peak_vol": float(seg["vol"].max()) if len(seg["vol"]) else 0.0,
        "limited": int(seg["limited"].sum()),
        "slowed_layers": seg["slowed_layers"],
        "layer_time": layer_time,
    }


def format_duration(seconds):
    seconds = max(float(seconds), 0.0)
    total = int(round(seconds))
    h, rem = divmod(total, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m {sec:02d}s"
    return f"{sec}s"


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------

def machine_offset(s):
    """Add-on X/Y minus this = machine X/Y (printers.origin_offset): (0, 0)
    for a printer with X0 Y0 at the bed's front-left corner."""
    off = s.get("origin_offset") or (0.0, 0.0)
    return float(off[0]), float(off[1])


def check_volume(tp, bed_x, bed_y, height, exclude=None, tol=0.001, shape="rect"):
    """Problems as text lines; empty when the path fits the machine. A round
    bed is the circle (ellipse) in the bed_x x bed_y bounding box."""
    out = []
    if len(tp.pos) == 0:
        return ["the toolpath is empty"]
    lo = tp.pos.min(axis=0)
    hi = tp.pos.max(axis=0)
    if shape == "round":
        ok = printers.inside_bed(tp.pos[:, 0], tp.pos[:, 1], bed_x, bed_y, "round", tol)
        if not ok.all():
            d = f"Ø{bed_x:.0f}" if abs(bed_x - bed_y) < 0.01 else f"{bed_x:.0f} x {bed_y:.0f}"
            out.append(f"{int((~ok).sum())} point(s) leave the round bed ({d} mm)")
    else:
        if lo[0] < -tol or hi[0] > bed_x + tol:
            out.append(f"X {lo[0]:.1f}..{hi[0]:.1f} mm leaves the bed 0..{bed_x:.0f}")
        if lo[1] < -tol or hi[1] > bed_y + tol:
            out.append(f"Y {lo[1]:.1f}..{hi[1]:.1f} mm leaves the bed 0..{bed_y:.0f}")
    if lo[2] < -tol:
        out.append(f"Z goes down to {lo[2]:.2f} mm, below the bed")
    if hi[2] > height + tol:
        out.append(f"Z reaches {hi[2]:.1f} mm, above the machine's {height:.0f} mm")
    if exclude:
        xs = [p[0] for p in exclude]
        ys = [p[1] for p in exclude]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        pr = tp.printing()
        inside = pr & (tp.pos[:, 0] > x0) & (tp.pos[:, 0] < x1) & \
            (tp.pos[:, 1] > y0) & (tp.pos[:, 1] < y1) & (tp.pos[:, 2] < 5.0)
        if inside.any():
            out.append(f"{int(inside.sum())} printed point(s) inside the excluded corner "
                       f"X{x0:.0f}-{x1:.0f} Y{y0:.0f}-{y1:.0f} (purge / cutter area)")
    return out


# --------------------------------------------------------------------------
# 1. Grasshopper geometry file (for the merger)
# --------------------------------------------------------------------------

def _rule_b(tp):
    """Per-segment travel -> per-point flags under rule (b), inserting a
    duplicate (nudged by EPS_DUP) where a travel run starts after a printed
    point. Returns index list into tp and per-entry (flag, nudge)."""
    out = []
    n = len(tp.pos)
    for i in range(n):
        if tp.travel[i] and i > 0 and not tp.travel[i - 1]:
            # the run leaves from point i-1, which was reached by printing
            out.append((i - 1, 1, True))
        out.append((i, 1 if tp.travel[i] else 0, False))
    # a point reached by printing but followed by a travel keeps flag 0 and
    # its duplicate carries the 1; a point reached by travel and followed by
    # printing carries 1 and the next segment still prints (needs both).
    return out


def write_geometry(tp, s):
    """The ';GH' geometry text. Speeds become multipliers of the base speed;
    width/height become part of FLOW, relative to the nominal line."""
    base_speed = float(s.get("speed_base", 60.0))
    nominal = float(line_area(s["line_width"], s["layer_height"]))
    area = line_area(tp.width, tp.height)
    flow_tag = tp.flow * np.where(tp.travel, 1.0, area / max(nominal, 1e-9))
    spd_tag = tp.speed / max(base_speed, 1e-6)
    ox, oy = machine_offset(s)
    lines = ["; Generated from Blender (GCODE_GEN %s) - FLOW + SPEED" % VERSION,
             ";GH_CONFIG SPEED_MMS={:.4f} FLOW={:.4f} BED_LEVELING={}".format(
                 base_speed, float(s.get("global_flow", 1.0)), 1 if s.get("bed_leveling", True) else 0)]
    if ox or oy:
        lines.append(f"; machine coordinates: X0 Y0 is {ox:.3f}, {oy:.3f} mm from the bed's "
                     "front-left corner")
    org = s.get("origin")
    if org is not None:
        x, y, z = org["xyz"]
        if org.get("confirm", True):
            lines.append(";GH_ORIGIN X{:.3f} Y{:.3f} Z{:.3f} CONFIRM=1".format(x - ox, y - oy, z))
        else:
            lines.append(";GH_ORIGIN X{:.3f} Y{:.3f} Z{:.3f} PAUSE={:.0f}".format(
                x - ox, y - oy, z, float(org.get("pause_ms", 0))))
    lines.append("; Points: {}".format(len(tp.pos)))
    lines.append(";GH_SETTINGS TRAVEL_RETRACTION={}".format(1 if s.get("retract_travel", True) else 0))
    if s.get("retract_override", False):
        lines.append(";GH_SETTINGS TRAVEL_RETRACT_LENGTH={:.4f} TRAVEL_RETRACT_SPEED={:.4f} "
                     "TRAVEL_DERETRACT_SPEED={:.4f} TRAVEL_MIN_DIST={:.4f}".format(
                         s["retract_length"], s["retract_speed"], s["deretract_speed"],
                         s["retract_min_dist"]))
    if s.get("pause_retract", False):
        lines.append(";GH_SETTINGS PAUSE_RETRACT_LENGTH={:.4f} PAUSE_RETRACT_SPEED={:.4f} "
                     "PAUSE_MIN_MS={:.4f}".format(s["pause_retract_length"],
                                                  s["retract_speed"], s["pause_retract_min_ms"]))
    lines.append("; Tags per line: ;GH FLOW=<mult> SPEED=<mult> PAUSE=<ms> TRAVEL=<0|1>")
    lines.append("; TRAVEL: a segment is dry only when BOTH its endpoints are flagged")
    lines.append("")
    pos = tp.pos - np.array([ox, oy, 0.0]) if (ox or oy) else tp.pos
    for (i, flag, dup) in _rule_b(tp):
        x, y, z = pos[i]
        if dup:
            z = z + EPS_DUP
            lines.append("G1 X{:.3f} Y{:.3f} Z{:.4f} ;GH FLOW={:.4f} SPEED={:.4f} PAUSE=0 TRAVEL=1".format(
                x, y, z, 1.0, spd_tag[i]))
            continue
        lines.append("G1 X{:.3f} Y{:.3f} Z{:.3f} ;GH FLOW={:.4f} SPEED={:.4f} PAUSE={:.0f} TRAVEL={}".format(
            x, y, z, flow_tag[i], spd_tag[i], tp.pause[i], flag))
    lines.append("")
    lines.append("; End of geometry")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# 2. Merge into a reference (vendored merger)
# --------------------------------------------------------------------------

def merge_reference(tp, s, reference, out_path, overrides=None):
    """Run the CustomGcode merger on this toolpath and a reference file.

    Returns (output_path, report_dict, log_text). Raises on a fatal problem
    (out of volume, unreadable reference) with the merger's own message.
    """
    merger = printers.load_merger()
    work = tempfile.mkdtemp(prefix="gcode_gen_")
    log = io.StringIO()
    try:
        name = os.path.splitext(os.path.basename(out_path))[0]
        if name.endswith(".gcode"):
            name = name[:-6]
        name = name or "toolpath"
        geo = os.path.join(work, name + ".gcode")
        with open(geo, "w", newline="\n") as f:
            f.write(write_geometry(tp, s))
        ref_name = os.path.basename(reference)
        if ref_name == name + ".gcode" or ref_name == name + ".gcode.3mf":
            ref_name = "reference_" + ref_name
        shutil.copy2(reference, os.path.join(work, ref_name))
        config = {"custom_file": name + ".gcode", "reference_file": ref_name}
        ox, oy = machine_offset(s)
        if (ox or oy) and s.get("bed"):
            # the geometry is in machine coordinates: so must be the bed the
            # merger checks it against (an explicit override wins over the
            # reference and the registry, both of which assume 0..size)
            bx, by = s["bed"]
            config["printable_area"] = (-ox, -oy, float(bx) - ox, float(by) - oy)
        config.update(overrides or {})
        with contextlib.redirect_stdout(log):
            m = merger.GCodeMerger(work, None, config=config)
            m.run()
        produced = str(m.output_path)
        os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
        shutil.move(produced, out_path)
        rep = getattr(m, "report_path", None)
        if rep and os.path.exists(str(rep)):
            shutil.move(str(rep), os.path.splitext(out_path)[0].replace(".gcode", "") + "_merge_report.txt")
        return out_path, m.report, log.getvalue()
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------
# 3. Standalone G-code
# --------------------------------------------------------------------------

def first_layer_bbox(tp, ox=0.0, oy=0.0):
    """((x0, y0), (x1, y1)) of the lowest printed layer, machine coordinates."""
    pr = tp.printing()
    if not pr.any():
        return ((0.0, 0.0), (0.0, 0.0))
    lay = tp.layer[pr]
    P = tp.pos[pr][lay == lay.min()]
    lo, hi = P.min(axis=0), P.max(axis=0)
    return ((float(lo[0] - ox), float(lo[1] - oy)), (float(hi[0] - ox), float(hi[1] - oy)))


class MultiMaterial:
    """The material changes of one export (s['materials'], two or more):
    where they go, their G-code from the printer's templates, the start and
    end for several materials."""

    def __init__(self, tp, s, slug, mats, nl):
        from . import materials, toolchange
        p = printers.get(slug)
        raw = s.get("material_setup") or printers.tool_setup(slug)
        self.setup, self.source_note = toolchange.resolve_templates(raw, p["label"])
        self.mats = mats
        self.plan = materials.plan(tp)
        self.at = {k: (a, b) for k, a, b in self.plan}
        self.first = materials.first_material(tp)
        ox, oy = machine_offset(s)
        # the first material every nozzle prints (Bambu starts heat them)
        pr = tp.printing()
        first_by_tool = {}
        seen = []
        if pr.any():
            mp = tp.material[pr]
            _, first_idx = np.unique(mp, return_index=True)
            seen = [int(mp[k]) for k in sorted(first_idx)]
        for j in seen:
            first_by_tool.setdefault(int(mats[j].get("tool", 0)), j)
        sx = dict(s, first_material=self.first, layer_count=nl,
                  first_layer_bbox=first_layer_bbox(tp, ox, oy), first_by_tool=first_by_tool,
                  print_bbox=((float(tp.pos[pr, 0].min() - ox), float(tp.pos[pr, 1].min() - oy)),
                              (float(tp.pos[pr, 0].max() - ox), float(tp.pos[pr, 1].max() - oy)))
                  if pr.any() else None,
                  max_print_z=float(tp.pos[pr, 2].max()) if pr.any() else 0.0)
        self.base = toolchange.base_variables(self.setup, mats, sx,
                                              self.setup.get("model") or p["label"])
        self.loaded = {int(mats[self.first].get("tool", 0)): self.first}
        self.count = 0
        self.missing = set()
        self.flush = float(s.get("flush_volume", 300.0))
        self.by_colour = bool(s.get("flush_by_colour", False))
        self.retract = float(s.get("retract_length", 0.8))
        self.toolchange = toolchange
        self.started_from_template = False
        self.used_tools = set()

    def start(self, fallback, bambu, sliced):
        """Start lines: the printer's multi-material start template where
        it has one (Bambu Studio / PrusaSlicer profile or sliced file),
        else its own start with the first material selected."""
        st = self.setup
        if st.get("start_gcode") and st.get("source") in ("bambu_studio", "prusa_slicer", "sliced"):
            lines, miss = self.toolchange.render_start_end(st, self.base, "start")
            self.missing |= {f"start: {m}" for m in miss}
            self.started_from_template = True
            if bambu:
                # BambuStudio writes the machine limits and fans off first
                lines = self.toolchange.machine_limits(self.base) + list(lines)
            return lines
        out = list(fallback)
        f = self.first
        if bambu and sliced:
            # a start sliced with another AMS slot: load the first material
            import re
            out = [re.sub(r"^(\s*M62[01]\s+S)\d+(A)", rf"\g<1>{f}\2", l) for l in out]
            out = [re.sub(r"^(\s*)T\d+(\s*(;.*)?)$", rf"\g<1>T{f}\2", l)
                   if not re.match(r"^\s*T(255|1000|65535|65279)\b", l) else l for l in out]
        elif st["kind"] != "single" and not bambu:
            ti = self.toolchange.template_index(st, self.mats, f)
            out.append(f"T{ti} ; first material: {self.mats[f]['name']}")
            t = int(round(self.mats[f]["nozzle_temp_first"]))
            if t > 0:
                out.append(f"M109 S{t}")
        return out

    def change(self, prev, nxt, ctx):
        tool = int(self.mats[nxt].get("tool", 0))
        old_tool = int(self.mats[prev].get("tool", 0)) if prev is not None else tool
        # a nozzle switched away from stays retracted by the toolchange
        # retraction (BambuStudio: R0 on its first use, then
        # retract_length_toolchange; checked on a real H2D file)
        back = tool != old_tool and tool in self.used_tools
        rl = self.base.get("retract_length_toolchange")
        ext = (self.setup.get("extruders") or list(range(self.setup["count"])))
        e_ = ext[tool] if tool < len(ext) else tool
        rlv = rl[e_] if isinstance(rl, list) and e_ < len(rl) else (rl[0] if isinstance(rl, list) and rl else rl)
        ctx = dict(ctx, count=self.count, new_retracted=float(rlv or 0.0) if back else 0.0,
                   purge_mm3=self.toolchange.purge_volume(self.setup, self.mats, self.loaded,
                                                          prev, nxt, self.flush, self.by_colour))
        self.used_tools.add(old_tool)
        self.used_tools.add(tool)
        lines, miss = self.toolchange.render_change(self.setup, self.base, self.mats, prev, nxt, ctx)
        self.missing |= {f"change: {m}" for m in miss}
        self.count += 1
        self.loaded[tool] = nxt
        return lines

    def end(self, fallback, max_z):
        st = self.setup
        if st.get("end_gcode") and st.get("source") in ("bambu_studio", "prusa_slicer", "sliced"):
            lines, miss = self.toolchange.render_start_end(
                st, self.base, "end", {"max_layer_z": max_z, "layer_z": max_z})
            self.missing |= {f"end: {m}" for m in miss}
            return lines
        return fallback


def single_material(s):
    """The print's one material (Filament settings) as a material dict."""
    return {"name": s.get("filament_type", "PLA"), "type": s.get("filament_type", "PLA"),
            "colour": s.get("filament_colour", "#FFFFFF"),
            "nozzle_temp": s.get("nozzle_temp", 215), "nozzle_temp_first": s.get("nozzle_temp_first", 220),
            "bed_temp": s.get("bed_temp", 60), "bed_temp_first": s.get("bed_temp_first", 65),
            "density": s.get("filament_density", 1.24), "max_volumetric": s.get("max_volumetric", 21.0),
            "diameter": s.get("filament_diameter", 1.75), "flow": 1.0, "tool": 0}


def _times(tp, seg, plan, setup):
    """Time (s) at every point, the changes' own time added."""
    t = seg["t"] + np.where(tp.pause > 0, tp.pause / 1000.0, 0.0)
    times = np.cumsum(t)
    for k, a, b in plan:
        times[k:] += float(setup.get("switch_time", 10.0))
    return times


def emit_standalone(tp, s, slug):
    """Complete G-code for printer 'slug'. Returns (text, info). With two or
    more s['materials'] the path is prepared for them (core.materials) and
    every change gets the printer's change G-code."""
    from . import materials as mm
    p = printers.get(slug)
    fw = p["firmware"]
    bambu = fw == "bambu"
    tp, mats = mm.prepare(tp, s)
    multi = mats is not None and len(mats) > 1
    if not multi and len(tp.pos) and tp.material.any():
        # one material: Material effects left in the stack do not count
        tp = tp.copy()
        tp.material = np.zeros(len(tp.pos), np.int16)
    seg = segments(tp, s)
    est = estimate(tp, s, seg)
    n = len(tp.pos)
    out = []
    w = out.append
    ox, oy = machine_offset(s)
    max_z = float(tp.pos[:, 2].max()) if n else 0.0
    nl = int(tp.layer.max()) + 1 if n else 0
    M = MultiMaterial(tp, s, slug, mats, nl) if multi else None
    # Bambu Lab: the printer's own start, end and per-layer G-code from its
    # Bambu Studio profile (or sliced file), also with one material
    T = M
    if T is None and bambu and not p.get("start_gcode"):
        T = MultiMaterial(tp, s, slug, [single_material(s)], nl)
        if T.setup.get("source") not in ("bambu_studio", "sliced") or not (
                T.setup.get("start_gcode") or T.setup.get("layer_gcode")):
            T = None
    # idle nozzles (pre-cooling / pre-heating) and the prime tower
    from . import tower as tw
    idle_cool, idle_heat, prime = {}, {}, None
    tower_e = tower_t = 0.0
    if M is not None:
        times = _times(tp, seg, M.plan, M.setup)
        if s.get("idle_temps", True):
            M.setup["idle_temps"] = True
            idle_cool, idle_heat = tw.idle_plan(times, M.plan, mats, M.setup, M.base, M.first)
        if s.get("prime_tower"):
            pr_ = tp.printing()
            bb = ((float(tp.pos[pr_, 0].min()), float(tp.pos[pr_, 1].min())),
                  (float(tp.pos[pr_, 0].max()), float(tp.pos[pr_, 1].max())))
            used_tools = sorted(set(int(mats[j].get("tool", 0)) for j in np.unique(tp.material[pr_])))
            areas = [M.setup["areas"][t_] for t_ in used_tools if t_ < len(M.setup["areas"])]
            size = float(s.get("tower_size", 20.0))
            centre = s.get("tower_xy") or tw.place(s.get("bed") or p["bed"], bb, size,
                                                   areas=areas, exclude=p.get("exclude"))
            if centre is None:
                raise ValueError("No room for the prime tower beside the print: make it smaller, "
                                 "place it yourself, or turn it off")
            prime = tw.PrimeTower(centre, size, s["layer_height"], s.get("first_layer_height", 0.2),
                                  s["line_width"], float(s.get("tower_prime", 30.0)),
                                  min(float(s.get("speed_wall", 60.0)), 80.0), s["travel_speed"])
    mstats = None
    if M is not None:
        mstats = mm.stats(tp, mats, M.setup, M.flush, seg, s)
        est["time_s"] += mstats["time_s"]
        est["filament_g"] = sum(u["g"] for u in mstats["used"].values()) + mstats["purge_g"]
    if bambu:
        w("; HEADER_BLOCK_START")
        w(f"; GCODE_GEN {VERSION} (Blender)")
        w(f"; model printing time: {format_duration(est['time_s'])}; total estimated time: {format_duration(est['time_s'])}")
        w(f"; total layer number: {nl}")
        w(f"; total filament length [mm] : {est['filament_mm']:.2f}")
        w(f"; total filament volume [cm^3] : {est['volume_mm3'] / 1000.0:.2f}")
        w(f"; total filament weight [g] : {est['filament_g']:.2f}")
        w(f"; filament_density: {s.get('filament_density', 1.24)}")
        w(f"; filament_diameter: {s['filament_diameter']}")
        w(f"; max_z_height: {max_z:.2f}")
        w("; HEADER_BLOCK_END")
        w("")
        w("; CONFIG_BLOCK_START")
        bx, by = p["bed"]
        w(f"; printer_model = {p['label']}")
        w(f"; printable_area = 0x0,{bx}x0,{bx}x{by},0x{by}")
        w(f"; printable_height = {s.get('printable_height', p['height'])}")
        nz = bambu_nozzles(s)
        w(f"; printer_settings_id = {p['label']} {nz['diameter'][0]} nozzle")
        w("; nozzle_diameter = " + ",".join(nz["diameter"]))
        w("; nozzle_type = " + ",".join(nz["type"]))
        w("; nozzle_volume_type = " + ",".join(nz["volume"]))
        w("; default_nozzle_volume_type = " + ",".join(nz["volume"]))
        w("; extruder_nozzle_stats = " + ",".join(f"{v}#1" for v in nz["volume"]))
        w(f"; layer_height = {s['layer_height']}")
        if M is not None:
            w("; filament_type = " + ";".join(str(m["type"]) for m in mats))
            w("; filament_colour = " + ";".join(str(m.get("colour", "#FFFFFF")) for m in mats))
            w("; filament_diameter = " + ",".join(str(m.get("diameter", 1.75)) for m in mats))
            w("; filament_density = " + ",".join(str(m.get("density", 1.24)) for m in mats))
            w("; nozzle_temperature = " + ",".join(str(int(round(m["nozzle_temp"]))) for m in mats))
            w("; filament_map = " + ",".join(str(int(m.get("tool", 0)) + 1) for m in mats))
        else:
            w(f"; filament_type = {s.get('filament_type', 'PLA')}")
            w(f"; filament_diameter = {s['filament_diameter']}")
            w(f"; filament_density = {s.get('filament_density', 1.24)}")
            w(f"; nozzle_temperature = {s['nozzle_temp']}")
        w(f"; bed_temperature = {s['bed_temp']}")
        w(f"; retraction_length = {s['retract_length']}")
        w(f"; retraction_speed = {s['retract_speed']}")
        w(f"; machine_pause_gcode = {printers.pause_gcode(slug) or 'M400 U1'}")
        w("; CONFIG_BLOCK_END")
        w("")
        w("; EXECUTABLE_BLOCK_START")
    else:
        w(f";FLAVOR:{'Marlin' if fw != 'klipper' else 'Klipper'}")
        w(f";TIME:{int(round(est['time_s']))}")
        w(f";Filament used: {est['filament_mm'] / 1000.0:.4f}m")
        w(f";Layer height: {s['layer_height']}")
        shift = np.array([ox, oy, 0.0])
        lo = tp.pos.min(axis=0) - shift if n else np.zeros(3)
        hi = tp.pos.max(axis=0) - shift if n else np.zeros(3)
        for k, a in zip("XYZ", range(3)):
            w(f";MIN{k}:{lo[a]:.3f}")
            w(f";MAX{k}:{hi[a]:.3f}")
        w(f";Generated with GCODE_GEN {VERSION} (Blender) {datetime.now():%Y-%m-%d %H:%M}")
        w(f";TARGET_MACHINE.NAME:{p['label']}")
        w(f";LAYER_COUNT:{nl}")
        if ox or oy:
            w(f"; machine coordinates: X0 Y0 is {ox:.3f}, {oy:.3f} mm from the bed's "
              "front-left corner")
    use_m73 = printers.uses_progress(slug)
    if use_m73:
        w(f"M73 P0 R{int(est['time_s'] // 60)}")
    start = s.get("start_gcode_override")
    if M is not None:
        base_start = start.splitlines() if start else printers.start_gcode(slug, s)
        sliced = p.get("start_source") == "sliced" and not start
        w("\n".join(M.start(base_start, bambu, sliced)))
    elif T is not None and not start and T.setup.get("start_gcode"):
        w("\n".join(T.start([], bambu, False)))
    else:
        w(start if start else "\n".join(printers.start_gcode(slug, s)))
    w("M83 ; relative extrusion for the toolpath")
    w("G92 E0")
    # ---- origin ("0-Point") ----
    org = s.get("origin")
    pause_cmd = s.get("pause_gcode") or printers.pause_gcode(slug)
    parks = bool(printers.firmware(fw).get("parks_on_pause"))
    warnings = []
    if org is not None:
        x, y, z = org["xyz"]
        x, y = x - ox, y - oy
        w("; [ORIGIN] 0-Point - place the object to print on, then confirm")
        w(f"G0 Z{max(z, 10.0):.3f} F1200")
        w(f"G0 X{x:.3f} Y{y:.3f} F{s['travel_speed'] * 60:.0f}")
        w(f"G0 Z{z:.3f} F1200")
        w("M400")
        if org.get("confirm", True):
            if not pause_cmd:
                raise ValueError("The 0-Point waits for confirmation, but no pause command "
                                 f"is known for {p['label']}. Set one in Export > Pause Command.")
            w(f"{pause_cmd} ; [ORIGIN] wait for confirmation")
        elif org.get("pause_ms", 0) > 0:
            w(f"G4 P{int(org['pause_ms'])} ; [ORIGIN] timed pause")
    # ---- the path ----
    retract_on = s.get("retract_travel", True)
    rl, rs, ds = s["retract_length"], s["retract_speed"], s["deretract_speed"]
    min_d = s["retract_min_dist"]
    # travel runs: contiguous travel segments
    travel = tp.travel.copy()
    L = seg["L"]
    run_len = np.zeros(n)
    i = 0
    runs = []
    while i < n:
        if travel[i] and i > 0:
            j = i
            while j + 1 < n and travel[j + 1]:
                j += 1
            runs.append((i, j, float(L[i:j + 1].sum())))
            i = j + 1
        else:
            i += 1
    run_start = {a: (b, ln) for a, b, ln in runs}
    run_end = {b for a, b, ln in runs}
    retracting = set(a for a, b, ln in runs if retract_on and ln >= min_d and rl > 0)
    retract_end = set(b for a, b, ln in runs if a in retracting)
    fan_layer = int(s.get("fan_first_layer", 1))
    fan_val = int(round(max(min(s.get("fan_speed", 1.0), 1.0), 0.0) * 255))
    # 0.21: a fan per kind of line (Point Lattice bridges / overhangs), from
    # the fan layer on; back to the filament's fan after
    feat_fan = {int(k): int(round(max(min(float(v), 1.0), 0.0) * 255))
                for k, v in (s.get("feature_fan") or {}).items()}
    # 0.22: a fan per point (Point Lattice point attributes, the calibration
    # catalogue): NaN = the fan of the kind of line
    pt_fan = tp.fan if np.isfinite(tp.fan).any() else None
    tag_w = tag_h = None        # the last ; LINE_WIDTH / ; LAYER_HEIGHT written (Bambu)
    fan_now = None

    temp_first, temp = int(round(s["nozzle_temp_first"])), int(round(s["nozzle_temp"]))
    bed_first, bed = int(round(s["bed_temp_first"])), int(round(s["bed_temp"]))
    cur_layer = -1
    elapsed = 0.0
    total_t = max(est["time_s"], 1e-6)
    pos = tp.pos - np.array([ox, oy, 0.0]) if (ox or oy) else tp.pos
    E = seg["E"]
    V = seg["v"]
    feats = tp.feature
    last_feat = None
    first_move = True
    pause_retract = s.get("pause_retract", False)
    prl = s.get("pause_retract_length", 0.4)
    p_min_ms = s.get("pause_retract_min_ms", 500.0)
    if n:
        # safe approach: lift, cross, descend (no extrusion)
        x0, y0, z0 = pos[0]
        w(f"G0 Z{max(z0 + 5.0, 10.0) if org is None else z0 + 2.0:.3f} F1200 ; [SAFETY] lift before the first travel")
        w(f"G0 X{x0:.3f} Y{y0:.3f} F{s['travel_speed'] * 60:.0f}")
        w(f"G1 Z{z0:.3f} F1200")
        if (s.get("purge", True) and not start and not p.get("start_gcode")
                and not (T is not None and T.started_from_template)
                and printers.prime_style(slug, s) != "none"):
            # the built-in start sequence ends 0.5 mm retracted after the purge
            w(f"G1 E0.5 F{ds * 60:.0f} ; prime back the purge retraction")
    active = M.first if M is not None else 0
    max_done = 0.0          # the highest point printed so far (safe travels)
    multi_noz = M is not None and M.setup["count"] > 1 and not M.setup.get("dynamic_nozzles")
    for i in range(n):
        for ln in idle_heat.get(i, ()):
            w(ln)
        if M is not None and i in M.at:
            prev, nxt = M.at[i]
            x, y, z = pos[i - 1]
            w(f"; ---- material change: {mats[prev]['name']} -> {mats[nxt]['name']} ----")
            if rl > 0:
                w(f"G1 E-{rl:.5f} F{rs * 60:.0f}")
            for ln in idle_cool.get(i, ()):
                w(ln)
            nxt_print = i
            while nxt_print < n - 1 and travel[nxt_print]:
                nxt_print += 1
            for ln in M.change(prev, nxt, {
                    "layer_num": int(tp.layer[i]), "layer_z": float(tp.pos[i - 1, 2]),
                    "max_layer_z": float(max(max_done, tp.pos[i - 1, 2])),
                    "first_layer": int(tp.layer[i]) == int(tp.layer.min()),
                    "pos": (x, y, z), "next_pos": tuple(pos[max(nxt_print - 1, 0)])}):
                w(ln)
            safe = max(max_done, z) + max(float(s.get("zhop", 0.4)), 1.0)
            first_l = int(tp.layer[i]) == int(tp.layer.min())
            t_ = int(round(mats[nxt]["nozzle_temp_first" if first_l else "nozzle_temp"]))
            if multi_noz and t_ > 0:
                # the new nozzle back to its print temperature (it was cooled
                # or pre-heated 10 °C below while idle)
                e_new = (M.setup.get("extruders") or list(range(M.setup["count"])))[
                    int(mats[nxt].get("tool", 0))]
                w(f"M104 T{tw.physical(M.base, e_new)} S{t_} N0 W ;reheat after the switch")
            if prime is not None:
                e_mm = float(line_area(s["line_width"], s["layer_height"])) / \
                    filament_area(s["filament_diameter"]) * s.get("global_flow", 1.0)
                tl, te, tt = tw.tower_gcode(prime.build(float(tp.pos[i - 1, 2])), e_mm, prime.speed,
                                            s["travel_speed"], float(s.get("zhop", 0.4)), rl, rs, ds,
                                            safe)
                for ln in tl:
                    w(ln)
                tower_e += te
                tower_t += tt
            if multi_noz and t_ > 0 and prime is None:
                w(f"M109 S{t_} ; {mats[nxt]['name']}: wait for print temperature")
            w(f"G0 Z{safe:.3f} F1200 ; [CHANGE] back above the print")
            w(f"G0 X{x:.3f} Y{y:.3f} F{s['travel_speed'] * 60:.0f}")
            w(f"G1 Z{z:.3f} F1200")
            if rl > 0:
                w(f"G1 E{rl:.5f} F{ds * 60:.0f}")
            if cur_layer >= 1 and t_ > 0 and not multi_noz:
                w(f"M104 S{t_} ; {mats[nxt]['name']}")
            active = nxt
            last_feat = None
        L_i = tp.layer[i]
        if L_i != cur_layer:
            cur_layer = int(L_i)
            z = pos[i, 2]
            if bambu:
                w("; CHANGE_LAYER")
                w(f"; Z_HEIGHT: {z:.3f}")
                w(f"; LAYER_HEIGHT: {tp.height[i]:.3f}")
                tag_h = round(float(tp.height[i]), 3)
                lg = T.setup.get("layer_gcode") if T is not None else None
                if lg:
                    # the printer's own per-layer G-code (progress, fans: P2S)
                    from . import macro as _macro
                    tool_a = int((mats or [single_material(s)])[active].get("tool", 0))
                    v_ = dict(T.base, layer_num=cur_layer, total_layer_count=nl,
                              current_extruder=active, current_filament_id=active,
                              current_nozzle_id=tool_a, max_layer_z=float(max(max_done, z)),
                              layer_z=float(z))
                    txt, miss_ = _macro.render(lg, v_)
                    T.missing |= {f"layer: {m_}" for m_ in miss_}
                    for ln in txt.splitlines():
                        if ln.strip():
                            w(ln)
                else:
                    w(f"M73 L{cur_layer + 1}")
                    w("M991 S0 P{} ;notify layer change".format(cur_layer))
            else:
                w(";LAYER_CHANGE")
                w(f";Z:{z:.3f}")
                w(f";LAYER:{cur_layer}")
            if use_m73 and cur_layer > 0:
                w(f"M73 P{min(int(100 * elapsed / total_t), 99)} R{int(max(total_t - elapsed, 0) // 60)}")
            if cur_layer == 1:
                if M is not None:
                    t_ = int(round(mats[active]["nozzle_temp"]))
                    t0_ = int(round(mats[active]["nozzle_temp_first"]))
                    if t_ != t0_ and t_ > 0:
                        w(f"M104 S{t_} ; {mats[active]['name']}")
                elif temp != temp_first and (temp > 0 or temp_first > 0):
                    w(f"M104 S{temp}")
                if bed != bed_first and (bed > 0 or bed_first > 0):
                    w(f"M140 S{bed}")
            if cur_layer == fan_layer:
                w(f"M106 S{fan_val}")
                fan_now = fan_val
                if bambu and s.get("aux_fan", False):
                    w("M106 P2 S{}".format(fan_val))
        if i == 0:
            continue
        x, y, z = pos[i]
        if travel[i]:
            if i in run_start and i in retracting:
                w(f"G1 E-{rl:.5f} F{rs * 60:.0f}")
            w(f"G0 X{x:.3f} Y{y:.3f} Z{z:.3f} F{V[i] * 60:.0f}")
            if i in retract_end:
                w(f"G1 E{rl:.5f} F{ds * 60:.0f}")
        else:
            f = feats[i]
            if bambu:
                wd, ht = round(float(tp.width[i]), 3), round(float(tp.height[i]), 3)
                if f != last_feat:
                    w(f"; FEATURE: {_BAMBU_ROLE.get(int(f), 'Custom')}")
                if wd != tag_w and wd > 0:
                    w(f"; LINE_WIDTH: {wd:g}")
                    tag_w = wd
                if ht != tag_h and ht > 0:
                    w(f"; LAYER_HEIGHT: {ht:g}")
                    tag_h = ht
            if f != last_feat:
                last_feat = f
                if not bambu:
                    w(f";TYPE:{_TYPE.get(int(f), 'Custom')}")
                if feat_fan and fan_now is not None and pt_fan is None:
                    want = feat_fan.get(int(f), fan_val)
                    if want != fan_now:
                        w(f"M106 S{want} ; fan for this kind of line")
                        fan_now = want
            if pt_fan is not None and fan_now is not None:
                fv = float(pt_fan[i])
                want = int(round(max(min(fv, 1.0), 0.0) * 255)) if math.isfinite(fv) \
                    else feat_fan.get(int(f), fan_val)
                if want != fan_now:
                    w(f"M106 S{want} ; fan for this line" if math.isfinite(fv)
                      else f"M106 S{want} ; fan for this kind of line")
                    fan_now = want
            if E[i] > 0:
                w(f"G1 X{x:.3f} Y{y:.3f} Z{z:.3f} E{E[i]:.5f} F{V[i] * 60:.0f}")
            elif L[i] > 0:
                w(f"G1 X{x:.3f} Y{y:.3f} Z{z:.3f} F{V[i] * 60:.0f}")
        elapsed += seg["t"][i]
        if not travel[i] and z > max_done:
            max_done = z
        pz = tp.pause[i]
        if pz == -1:
            if not pause_cmd:
                warnings.append(f"confirmation pause at point {i} dropped: no pause command known")
            else:
                w("M400 ; [PAUSE]")
                if pause_retract:
                    w(f"G1 E-{prl:.4f} F{rs * 60:.0f}")
                w(f"{pause_cmd} ; [PAUSE] wait for confirmation")
                if pause_retract:
                    w(f"G1 E{prl:.4f} F{ds * 60:.0f}")
                if parks:
                    w(f"G1 X{x:.3f} Y{y:.3f} Z{z:.3f} F{V[i] * 60:.0f} ; back to the pause point")
        elif pz >= 1:
            ms = int(round(pz))
            w("M400 ; [PAUSE]")
            wrap = pause_retract and ms >= p_min_ms
            if wrap:
                w(f"G1 E-{prl:.4f} F{rs * 60:.0f}")
            w(f"G4 P{ms} ; [PAUSE] dwell")
            if wrap:
                w(f"G1 E{prl:.4f} F{ds * 60:.0f}")
            elapsed += ms / 1000.0
    if use_m73:
        w("M73 P100 R0")
    end = s.get("end_gcode_override")
    if M is not None and not end:
        w("\n".join(M.end(printers.end_gcode(slug, s, max_z), max_z)))
    elif T is not None and not end and T.setup.get("end_gcode"):
        w("\n".join(T.end(printers.end_gcode(slug, s, max_z), max_z)))
    else:
        w(end if end else "\n".join(printers.end_gcode(slug, s, max_z)))
    if bambu:
        w("; EXECUTABLE_BLOCK_END")
    text = "\n".join(out) + "\n"
    info = dict(est)
    st = printers.gcode_status(slug)
    if start:
        st = {"verified": True, "start": "override", "text": "Start/end G-code: your text block."}
    info["gcode_status"] = st
    info["warnings"] = warnings
    info["layers"] = nl
    info["max_z"] = max_z
    if M is not None:
        info["materials"] = mstats
        info["material_names"] = [m["name"] for m in mats]
        info["material_source"] = M.source_note
        info["first_material"] = M.first
        info["missing_variables"] = sorted(M.missing)
        if M.missing:
            warnings.append("The printer's templates used values GCODE GEN does not know "
                            f"(0 was used): {', '.join(sorted(M.missing)[:8])}")
        st_ = M.setup
        if st_.get("source") != "sliced" and st_.get("dynamic_nozzles") and any(
                "hotend" in (st_.get(k) or "") for k in ("change_gcode", "start_gcode")):
            # Bambu Studio 2.09+ templates: 'H' = the hotend, which Bambu Studio
            # sets to the nozzle id or -1 by a rule its source does not show
            warnings.append("The hotend numbers (H...) of this printer's G-code are not "
                            "verified: compare with a file sliced in Bambu Studio before "
                            "printing (Printer > Edit > Take from a Sliced File)")
            info["hotend_unverified"] = True
    if T is not None and M is None:
        info["start_source"] = T.source_note
        if T.missing:
            warnings.append("The printer's templates used values GCODE GEN does not know "
                            f"(0 was used): {', '.join(sorted(T.missing)[:8])}")
    if prime is not None:
        fa = filament_area(s["filament_diameter"])
        info["tower"] = {"centre": prime.c, "size": prime.size, "layers": prime.n,
                         "mm": tower_e, "g": tower_e * fa * s.get("filament_density", 1.24) / 1000,
                         "time_s": tower_t}
        info["time_s"] = info.get("time_s", 0.0) + tower_t
        info["filament_g"] = info.get("filament_g", 0.0) + info["tower"]["g"]
    info["idle"] = {"cool": len(idle_cool), "heat": sum(len(v) for v in idle_heat.values())}
    info["toolpath"] = tp
    return text, info


# Bambu Studio's line types (; FEATURE: , ExtrusionEntity::string_to_role)
_BAMBU_ROLE = {F["OUTER"]: "Outer wall", F["INNER"]: "Inner wall", F["INFILL"]: "Sparse infill",
               F["SOLID"]: "Internal solid infill", F["SPIRAL"]: "Outer wall",
               F["STRUT"]: "Outer wall", F["RING"]: "Outer wall", F["CUSTOM"]: "Outer wall",
               F["BOTTOM"]: "Bottom surface", F["SKIRT"]: "Skirt", F["BRIM"]: "Brim",
               F["SUPPORT"]: "Support", F["INTERFACE"]: "Support interface",
               F["BRIDGE"]: "Bridge", F["CANTILEVER"]: "Overhang wall", F["BRACE"]: "Support"}


def bambu_nozzles(s):
    """The nozzle fields Bambu Studio writes (and the printer checks against
    its own nozzle: 'nozzle setting does not match'): diameter, type
    (stainless / hardened steel) and flow (Standard / High Flow) per nozzle."""
    nzs = s.get("nozzles") or [{"diameter": s.get("nozzle_diameter", 0.4), "volume": "Standard",
                                "hardened": False}]
    return {"diameter": [f"{float(n.get('diameter', 0.4)):g}" for n in nzs],
            "type": ["hardened_steel" if n.get("hardened") else "stainless_steel" for n in nzs],
            "volume": [str(n.get("volume") or "Standard") for n in nzs]}


_TYPE = {F["OUTER"]: "WALL-OUTER", F["INNER"]: "WALL-INNER", F["INFILL"]: "FILL",
         F["SOLID"]: "SKIN", F["SPIRAL"]: "WALL-OUTER", F["STRUT"]: "SUPPORT",
         F["RING"]: "WALL-OUTER", F["CUSTOM"]: "WALL-OUTER", F["BOTTOM"]: "SKIN",
         F["SKIRT"]: "SKIRT", F["BRIM"]: "SKIRT", F["SUPPORT"]: "SUPPORT",
         F["INTERFACE"]: "SUPPORT-INTERFACE", F["BRIDGE"]: "SUPPORT",
         F["CANTILEVER"]: "SUPPORT", F["BRACE"]: "SUPPORT"}
