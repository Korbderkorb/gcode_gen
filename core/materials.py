"""Multi-material printing: which material each part of the path prints in,
in which order, and what the changes cost.

A print has a list of materials (dicts: name, type, colour, nozzle_temp,
nozzle_temp_first, bed_temp, bed_temp_first, density, max_volumetric,
diameter, flow, tool). tp.material holds an index into it per point: the
segment ARRIVING at the point prints in that material.

1. assign      a lattice: point attribute; every mode: Material effects
               (core.effects, type MATERIAL)
2. merge       islands shorter than a length take the material around them
               (fewer changes)
3. order       Per Layer: within each layer every material prints once, the
               one already loaded first (layered modes: Shell, Solid);
               Along the Path: as designed (wireframes and lattices: their
               order is structural, struts stand on what is printed before)
4. plan        where each change goes, and what it is: another nozzle
               (switch) or another filament in the same nozzle (change)
5. check       each nozzle's reach (H2D: left X 0-325, right 25-350); idle
               nozzles hitting what is printed

No bpy in here.
"""

import math

import numpy as np

from . import toolchange
from .toolpath import F

LAYERED = ("SHELL", "SOLID")

DEFAULT_COLOURS = ["#E8E8E8", "#2F6FDE", "#E0533A", "#3FA34D", "#E8B32F", "#8E5BD6",
                   "#2BB3B1", "#D65B9E", "#7A5A3A"]


def material_dict(**kw):
    d = {"name": "PLA", "type": "PLA", "colour": "#E8E8E8", "nozzle_temp": 215,
         "nozzle_temp_first": 220, "bed_temp": 60, "bed_temp_first": 65, "density": 1.24,
         "max_volumetric": 21.0, "diameter": 1.75, "flow": 1.0, "tool": 0, "fan": 1.0}
    d.update(kw)
    return d


# --------------------------------------------------------------------------
# 1. assign / 2. merge
# --------------------------------------------------------------------------

def clamp(tp, n):
    if n <= 0:
        return tp
    tp.material = np.clip(tp.material, 0, n - 1)
    return tp


def runs_along(tp):
    """(material, [indices of printed points]) in path order: a new run
    starts where the material changes (travels in between do not end a run
    of the same material)."""
    pr = tp.printing()
    idx = np.nonzero(pr)[0]
    if not len(idx):
        return []
    mat = tp.material[idx]
    cut = np.nonzero(np.diff(mat) != 0)[0] + 1
    return [(int(mat[g[0]]), idx[g]) for g in np.split(np.arange(len(idx)), cut)]


def merge_islands(tp, min_mm):
    """Runs of a material shorter than min_mm (printed length) take the
    material of the run before them (the first run: the one after)."""
    if min_mm <= 0 or len(tp.pos) < 2:
        return tp
    L = tp.seg_lengths()
    for _ in range(4):
        runs = runs_along(tp)
        if len(runs) < 2:
            break
        changed = False
        mat = tp.material.copy()
        for k, (m, ii) in enumerate(runs):
            if L[ii].sum() >= min_mm:
                continue
            nb = runs[k - 1][0] if k > 0 else runs[k + 1][0]
            if nb != m:
                mat[ii] = nb
                changed = True
        tp.material = mat
        if not changed:
            break
    return tp


# --------------------------------------------------------------------------
# 3. order
# --------------------------------------------------------------------------

def _pieces(tp):
    """Printed runs of one material: (start index, [printed indices]); a run
    that changes material in the middle is split there (the second piece
    starts where the first ended)."""
    n = len(tp.pos)
    pr = tp.printing()
    out = []
    i = 1
    while i < n:
        if not pr[i]:
            i += 1
            continue
        start = i - 1
        m = tp.material[i]
        pts = []
        while i < n and pr[i] and tp.material[i] == m:
            pts.append(i)
            i += 1
        out.append((start, pts, int(m)))
    return out


def order_by_layer(tp, zhop=0.4, travel_speed=150.0, first=None):
    """The path with every layer printed material by material: the material
    loaded at the end of the layer below first, then the others in the
    order they first appear. Pieces keep their own order within a material.
    New travels lift by zhop when they cross. Returns a new Toolpath."""
    from .toolpath import Toolpath
    n = len(tp.pos)
    if n < 2:
        return tp
    pieces = _pieces(tp)
    if not pieces:
        return tp
    by_layer = {}
    order_layers = []
    for pc in pieces:
        L_ = int(tp.layer[pc[1][0]])
        if L_ not in by_layer:
            by_layer[L_] = []
            order_layers.append(L_)
        by_layer[L_].append(pc)
    active = pieces[0][2] if first is None else first
    seq = []
    for L_ in order_layers:
        pcs = by_layer[L_]
        mats = []
        for _, _, m in pcs:
            if m not in mats:
                mats.append(m)
        if active in mats:
            mats.remove(active)
            mats.insert(0, active)
        for m in mats:
            seq += [pc for pc in pcs if pc[2] == m]
        active = mats[-1]
    # rebuild
    rows = []      # (source index, travel flag, override pos or None)
    cur = None
    for start, pts, m in seq:
        sp = tp.pos[start]
        if cur is None:
            rows.append((start, True, None))
        else:
            d = float(np.linalg.norm(tp.pos[cur, :2] - sp[:2]))
            if d > 1e-6 or abs(tp.pos[cur, 2] - sp[2]) > 1e-6:
                if zhop > 0 and d > 1.0:
                    top = max(tp.pos[cur, 2], sp[2]) + zhop
                    rows.append((start, True, (tp.pos[cur, 0], tp.pos[cur, 1], top)))
                    rows.append((start, True, (sp[0], sp[1], top)))
                elif sp[2] > tp.pos[cur, 2] + 1e-6:
                    rows.append((start, True, (tp.pos[cur, 0], tp.pos[cur, 1], sp[2])))
                rows.append((start, True, None))
        for i in pts:
            rows.append((i, False, None))
        cur = pts[-1]
    src = np.array([r[0] for r in rows], np.int64)
    out = Toolpath(0)
    for c in Toolpath.CHANNELS:
        setattr(out, c, getattr(tp, c)[src].copy())
    out.material = tp.material[src].copy()
    trav = np.array([r[1] for r in rows], bool)
    out.travel = trav
    for k, r in enumerate(rows):
        if r[2] is not None:
            out.pos[k] = r[2]
    # a travel row carries the material it travels to and no extrusion data
    tv = np.nonzero(trav)[0]
    out.feature[tv] = F["TRAVEL"]
    out.flow[tv] = 1.0
    out.pause[tv] = 0.0
    out.speed[tv] = float(tp.meta.get("travel_speed") or travel_speed)
    for k in tv:
        # the material of the piece this travel leads to
        j = k
        while j < len(rows) and rows[j][1]:
            j += 1
        if j < len(rows):
            out.material[k] = out.material[j]
    out.travel[0] = True
    out.meta = dict(tp.meta)
    out.meta["ordered_by_material"] = True
    return out


def prepare(tp, s):
    """The path as it will print with s['materials']: indices clamped,
    support in its own material, short islands merged, layers ordered by
    material (Per Layer, layered modes), each material's flow applied.
    Returns (toolpath, materials) or (tp, None) for a one-material print."""
    mats = s.get("materials") or []
    if not mats:
        return tp, None
    out = tp.copy()
    clamp(out, len(mats))
    sm = int(s.get("support_material", -1))
    if 0 <= sm < len(mats):
        sup = np.isin(out.feature, (F["SUPPORT"], F["INTERFACE"]))
        out.material = np.where(sup, sm, out.material)
    merge_islands(out, float(s.get("material_merge", 0.0)))
    if s.get("material_order", "LAYER") == "LAYER" and s.get("mode") in LAYERED:
        out = order_by_layer(out, float(s.get("zhop", 0.4)), float(s.get("travel_speed", 150.0)))
    fl = np.array([float(m.get("flow", 1.0)) for m in mats])
    if np.any(fl != 1.0):
        pr = out.printing()
        out.flow = np.where(pr, out.flow * fl[out.material], out.flow)
    return out, mats


# --------------------------------------------------------------------------
# 4. plan
# --------------------------------------------------------------------------

def first_material(tp):
    pr = tp.printing()
    idx = np.nonzero(pr)[0]
    return int(tp.material[idx[0]]) if len(idx) else 0


def plan(tp):
    """[(k, prev, next)]: a change before point k (the nozzle stands at
    point k-1), from material prev to next. k is the first point of the
    travel that leads to the new material, or the printed point itself
    where the material changes in the middle of a line."""
    n = len(tp.pos)
    pr = tp.printing()
    out = []
    active = first_material(tp)
    i = 1
    while i < n:
        if pr[i] and int(tp.material[i]) != active:
            k = i
            if not pr[i - 1] and i - 1 > 0:
                # back to the first point of the travel run before it
                k = i - 1
                while k - 1 > 0 and not pr[k - 1]:
                    k -= 1
            out.append((k, active, int(tp.material[i])))
            active = int(tp.material[i])
        i += 1
    return out


def stats(tp, mats, setup, flush_mm3, seg=None, s=None):
    """What the changes cost and how much of each material is used."""
    changes = plan(tp)
    loaded = {}
    first = first_material(tp)
    if mats:
        loaded[int(mats[first].get("tool", 0))] = first
    switches = fil = 0
    t = 0.0
    purge = 0.0
    purge_g = 0.0
    sw_t = float(setup.get("switch_time", 10.0))
    ch_t = float(setup.get("change_time", 60.0))
    for k, a, b in changes:
        tb, ta = int(mats[b].get("tool", 0)), int(mats[a].get("tool", 0))
        pv = toolchange.purge_volume(setup, mats, loaded, a, b, flush_mm3,
                                     bool((s or {}).get("flush_by_colour", False)))
        if tb != ta:
            switches += 1
            t += sw_t
        if loaded.get(tb) != b and (tb == ta or setup.get("filament_changer") or
                                    setup["kind"] == "filament"):
            fil += 1
            t += ch_t
        if pv > 0:
            fvs = float(mats[b].get("max_volumetric") or 10.0) or 10.0
            t += pv / fvs
        purge += pv
        purge_g += pv * float(mats[b].get("density", 1.24)) / 1000.0
        loaded[tb] = b
    used = {}
    if seg is not None:
        E = seg["E"]
        area = math.pi / 4.0 * float((s or {}).get("filament_diameter", 1.75)) ** 2
        for j, m in enumerate(mats):
            e = float(E[tp.material == j].sum())
            used[j] = {"mm": e, "g": e * area * float(m.get("density", 1.24)) / 1000.0}
    return {"changes": len(changes), "switches": switches, "filament_changes": fil,
            "time_s": t, "purge_mm3": purge, "purge_g": purge_g, "used": used,
            "plan": changes}


# --------------------------------------------------------------------------
# 5. checks
# --------------------------------------------------------------------------

def tool_of(tp, mats):
    tools = np.array([int(m.get("tool", 0)) for m in mats] or [0], np.int64)
    return tools[np.clip(tp.material.astype(np.int64), 0, len(tools) - 1)]


def reach_problems(tp, mats, setup):
    """Printed points outside the X range their nozzle reaches."""
    out = []
    if not mats or not any(setup["areas"]):
        return out
    pr = tp.printing()
    tool = tool_of(tp, mats)
    for t, area in enumerate(setup["areas"]):
        if not area:
            continue
        sel = pr & (tool == t)
        if not sel.any():
            continue
        x = tp.pos[sel, 0]
        bad = (x < area[0] - 0.01) | (x > area[1] + 0.01)
        if bad.any():
            out.append(f"{int(bad.sum())} point(s) printed with the {setup['names'][t]} nozzle "
                       f"lie outside its reach (X {area[0]:.0f}-{area[1]:.0f} mm)")
    used_tools = set(int(m.get("tool", 0)) for m in mats)
    for t in used_tools:
        if t >= setup["count"]:
            out.append(f"a material is on nozzle {t + 1}, the printer has {setup['count']}")
    return out


def setup_problems(mats, setup):
    """Materials that this printer cannot hold at once."""
    out = []
    if setup["kind"] == "single" and len(set(m["name"] for m in mats)) > 1:
        out.append("This printer has one nozzle and no filament changer: pick a printer with an "
                   "AMS / MMU or several nozzles (Printer > Edit > Nozzles)")
    if setup["kind"] in ("dual", "changer") and not setup.get("filament_changer"):
        per = {}
        for m in mats:
            per.setdefault(int(m.get("tool", 0)), []).append(m["name"])
        for t, names in per.items():
            if len(names) > 1:
                out.append(f"{', '.join(names)} share nozzle {t + 1}, which has no filament changer")
    return out


def idle_collisions(tp, mats, setup, profile, limit=20000):
    """Idle nozzles that hit printed material: for every printed point, each
    other nozzle stands at its offset (and idle_lift higher when lifted).
    Returns (count, first index, points). Parked nozzles never collide."""
    from .wireframe import HeightMap, DEFAULT_PROFILE
    if setup["count"] < 2 or setup.get("idle") == "parked" or not mats:
        return 0, -1, []
    used = sorted(set(int(m.get("tool", 0)) for m in mats))
    if len(used) < 2 and setup["count"] < 2:
        return 0, -1, []
    profile = profile or DEFAULT_PROFILE
    lift = float(setup.get("idle_lift", 0.0)) if setup.get("idle") == "lifted" else 0.0
    offs = np.array(setup["offsets"], float)
    hm = HeightMap(max(max(r for _, r in profile) / 6.0, 1.0), profile)
    pr = tp.printing()
    tool = tool_of(tp, mats)
    n = len(tp.pos)
    step = max(1, int(pr.sum() // max(limit, 1)))
    hits, first, pts = 0, -1, []
    seen = 0
    pending = []
    for i in range(1, n):
        if pr[i]:
            seen += 1
            if seen % step == 0:
                x, y, z = tp.pos[i]
                t = int(tool[i])
                for o in range(setup["count"]):
                    if o == t:
                        continue
                    dx, dy = offs[o] - offs[t]
                    pen = hm.strike(x + dx, y + dy, z + lift, tol=0.2)
                    if pen is not None and pen > 0:
                        hits += 1
                        if first < 0:
                            first = i
                        if len(pts) < 500:
                            pts.append((x + dx, y + dy, z + lift))
            pending.append((tuple(tp.pos[i - 1]), tuple(tp.pos[i])))
            if len(pending) > 2:
                hm.add(*pending.pop(0))
        else:
            for seg in pending:
                hm.add(*seg)
            pending = []
    return hits, first, pts


def apply_offsets(pos, tp, mats, setup):
    """Machine positions with the nozzle offsets taken off (only where the
    firmware does not apply them itself: setup apply_offsets)."""
    if not setup.get("apply_offsets") or not mats:
        return pos
    offs = np.array(setup["offsets"] + [[0.0, 0.0]], float)
    tool = np.clip(tool_of(tp, mats), 0, len(offs) - 1)
    out = pos.copy()
    out[:, 0] -= offs[tool, 0]
    out[:, 1] -= offs[tool, 1]
    return out
