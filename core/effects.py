"""The effect stack: what turns a plain sliced path into a designed one.

Each effect = WHAT it changes x WHERE (a mask, 0..1 per point) x a PATTERN.

    DISPLACE  move points along a direction by amount (mm)   fuzzy skin, textures
    ZOFFSET   move points up/down by amount (mm)             non-planar rims, waves
    FLOW      flow  x lerp(1, amount, w)                     extrusion per vertex
    SPEED     speed x lerp(1, amount, w)                     slow down where painted
    PAUSE     dwell 'amount' ms where w crosses a threshold  wire apexes, cooling
    SMOOTH    relax positions along the path, w = strength   calm a noisy mesh
    WIDTH     line width x lerp(1, amount, w)                (flow follows width)
    OPEN      no extrusion where w >= threshold               pores, honeycomb, gaps

OPEN turns printed segments into dry moves (the travel flag; the point count
stays). Short gaps are printed through, short leftover lines are left out,
and a bottom-up support check keeps nothing in the air: a line over an
opening is kept as a bridge when it is anchored on both sides and short
enough, otherwise it is opened too.

Waves can flip half a period every N layers (layer_mode ALTERNATE): the
layers interlock like a chain stitch. DISPLACE's stitch_lift adds the
matching rise and fall (a quarter period out of step), at most 45% of the
layer height so a line never digs into the one below.

DISPLACE / ZOFFSET can carry the skin's movement inwards ("follow"): SKIN
moves only what the effect acts on (the slicer convention for fuzzy skin:
inner walls stay put and support it), WALLS moves every inner wall point by
the movement of the nearest outer-wall point of its layer, so the walls stay
parallel and never cross, ALL also moves the infill ends that touch them.

w = mask x pattern. Masks come from vertex groups or attributes painted on the
SOURCE mesh (sampled onto the path when slicing), an attractor point, height,
layer range or feature type. Patterns are deterministic functions of position
so a closed loop's first and last point (the same spot) always agree, and a
re-slice gives the same texture.

No bpy in here: vertex-group weights, image and texture samples arrive as
arrays in 'channels'.
"""

import math

import numpy as np

from . import polygons as pg
from .toolpath import F

WALL_FEATURES = {F["OUTER"], F["INNER"], F["SPIRAL"], F["RING"], F["STRUT"], F["CUSTOM"],
                 F["BRIDGE"], F["CANTILEVER"], F["BRACE"]}
SKIN = (F["OUTER"], F["SPIRAL"])
FOLLOW_WALL = (F["INNER"],)
FOLLOW_FILL = (F["INFILL"], F["SOLID"], F["BOTTOM"])
_cache = {}


# --------------------------------------------------------------------------
# Noise
# --------------------------------------------------------------------------

def _hash3(ix, iy, iz, seed):
    """Integer lattice hash -> [0,1). Vectorised, deterministic."""
    h = (ix.astype(np.int64) * 73856093) ^ (iy.astype(np.int64) * 19349663) \
        ^ (iz.astype(np.int64) * 83492791) ^ (int(seed) * 2654435761)
    h = h & 0x7FFFFFFF
    h = (h ^ (h >> 13)) * 1274126177
    h = h & 0x7FFFFFFF
    return (h % 1000003) / 1000003.0


def value_noise(p, scale, seed=0, octaves=1):
    """Smooth 3D value noise in [-1,1], features about 'scale' mm wide."""
    p = np.asarray(p, float) / max(scale, 1e-6)
    out = np.zeros(len(p))
    amp, tot, freq = 1.0, 0.0, 1.0
    for o in range(max(int(octaves), 1)):
        q = p * freq
        i = np.floor(q)
        f = q - i
        u = f * f * (3 - 2 * f)
        ix, iy, iz = i[:, 0], i[:, 1], i[:, 2]
        acc = np.zeros(len(p))
        for dx in (0, 1):
            wx = u[:, 0] if dx else 1 - u[:, 0]
            for dy in (0, 1):
                wy = u[:, 1] if dy else 1 - u[:, 1]
                for dz in (0, 1):
                    wz = u[:, 2] if dz else 1 - u[:, 2]
                    acc += wx * wy * wz * _hash3(ix + dx, iy + dy, iz + dz, seed + o * 101)
        out += amp * (acc * 2 - 1)
        tot += amp
        amp *= 0.5
        freq *= 2.0
    return out / tot


def point_noise(p, cell, seed=0):
    """Rough per-point noise in [-1,1] (fuzzy skin): random per cell of
    'cell' mm, identical for identical positions."""
    q = np.floor(np.asarray(p, float) / max(cell, 1e-4))
    return _hash3(q[:, 0], q[:, 1], q[:, 2], seed) * 2 - 1


# --------------------------------------------------------------------------
# Path parameters
# --------------------------------------------------------------------------

def arc_length(pos, breaks):
    """Cumulative length along the path, restarting where breaks is True."""
    d = np.zeros(len(pos))
    if len(pos) > 1:
        d[1:] = np.linalg.norm(np.diff(pos, axis=0), axis=1)
    d[breaks] = 0.0
    s = np.cumsum(d)
    # restart at each break
    starts = np.where(breaks)[0]
    if len(starts):
        base = np.zeros(len(pos))
        base[starts] = s[starts]
        base = np.maximum.accumulate(base)
        s = s - base
    return s


def centre_xy(pos, layer):
    """Per-point centre of its layer (for angle-based patterns)."""
    c = np.zeros((len(pos), 2))
    if len(pos) == 0:
        return c
    L = layer.astype(np.int64)
    n = int(L.max()) + 1
    cnt = np.bincount(L, minlength=n).astype(float)
    sx = np.bincount(L, weights=pos[:, 0], minlength=n)
    sy = np.bincount(L, weights=pos[:, 1], minlength=n)
    cnt[cnt == 0] = 1
    c[:, 0] = (sx / cnt)[L]
    c[:, 1] = (sy / cnt)[L]
    return c


# --------------------------------------------------------------------------
# Mask and pattern
# --------------------------------------------------------------------------

def _falloff(t, kind):
    t = np.clip(t, 0.0, 1.0)
    if kind == "LINEAR":
        return 1 - t
    if kind == "SHARP":
        return (1 - t) ** 3
    if kind == "CONSTANT":
        return (t < 1.0).astype(float)
    return 1 - t * t * (3 - 2 * t)    # SMOOTH


def source_values(e, base, ch):
    """The raw value of the effect's Where per point, before Low / High: a
    weight 0..1, or an Attribute's own values (any range)."""
    n = len(base.pos)
    src = e.get("mask", "ALL")
    if src in ("VGROUP", "ATTRIBUTE"):
        key = ("vg:" if src == "VGROUP" else "at:") + e.get("mask_name", "")
        arr = ch.get(key)
        return np.zeros(n) if arr is None else np.asarray(arr, float).reshape(n)
    if src == "HEIGHT":
        z = base.pos[:, 2]
        lo, hi = e.get("z_from", 0.0), e.get("z_to", 100.0)
        return np.clip((z - lo) / max(hi - lo, 1e-6), 0, 1)
    if src == "LAYERS":
        lo, hi = int(e.get("layer_from", 0)), int(e.get("layer_to", 10 ** 9))
        return ((base.layer >= lo) & (base.layer <= hi)).astype(float)
    if src == "ATTRACTOR":
        a = np.asarray(e.get("attractor", (0, 0, 0)), float)
        r = max(float(e.get("radius", 20.0)), 1e-6)
        d = np.linalg.norm(base.pos - a[None, :], axis=1) if e.get("attractor_3d", True) \
            else np.linalg.norm(base.pos[:, :2] - a[None, :2], axis=1)
        return _falloff(d / r, e.get("falloff", "SMOOTH"))
    if src == "TEXTURE":
        arr = ch.get(f"texture:{e.get('uid', '')}")
        return np.zeros(n) if arr is None else np.asarray(arr, float).reshape(n)
    return np.ones(n)


def scope(e, base):
    """The points the effect may touch: the kinds of path it acts on, no
    travel hops (landing points of a run do count)."""
    feats = e.get("features")
    if feats is None:
        feats = WALL_FEATURES
    ok = np.isin(base.feature, list(feats))
    if not e.get("affect_travel", False):
        ok &= base.feature != F["TRAVEL"]
    return ok


def source_range(e, base, raw):
    """(lo, hi) of the values that count as 0 and 1 before Low / High (0.18).
    An Attribute holds values in any range: Auto Range takes the lowest and
    highest value of the points the effect can act on (on a Point Lattice
    only the lattice points themselves), else From / To. Every other Where
    is a weight already: 0..1."""
    if e.get("mask") != "ATTRIBUTE":
        return 0.0, 1.0
    if not e.get("attr_auto", True):
        return float(e.get("attr_lo", 0.0)), float(e.get("attr_hi", 1.0))
    ok = scope(e, base) & np.isfinite(raw)
    si = base.meta.get("source_index") if base.meta else None
    if si is not None and len(si) == len(raw):
        ok &= np.asarray(si) >= 0
    if not ok.any():
        ok = np.isfinite(raw)
    if not ok.any():
        return 0.0, 1.0
    return float(raw[ok].min()), float(raw[ok].max())


def shape(e, t):
    """Low / High / Contrast / Invert on inputs 0..1 (no strength)."""
    t = np.asarray(t, float)
    lo, hi = float(e.get("remap_lo", 0.0)), float(e.get("remap_hi", 1.0))
    if (lo, hi) != (0.0, 1.0):
        t = np.clip((t - lo) / max(hi - lo, 1e-6), 0, 1)
    g = float(e.get("gamma", 1.0))
    if g != 1.0:
        t = np.clip(t, 0, 1) ** max(g, 1e-3)
    if e.get("invert", False):
        t = 1.0 - t
    return t


def where(e, base, ch):
    """(raw, t, w, ok): the Where's raw values, them spread to 0..1, the
    weight after Low / High / Contrast / Invert (0 outside the scope, no
    strength) and the scope."""
    raw = source_values(e, base, ch)
    if e.get("mask") == "ATTRIBUTE":
        from .remap import normalise
        lo, hi = source_range(e, base, raw)
        t = normalise(raw, lo, hi)
    else:
        t = raw
    ok = scope(e, base)
    return raw, t, np.where(ok, shape(e, t), 0.0), ok


def mask(e, base, ch):
    """0..1 per point: where the effect acts (x strength)."""
    _raw, _t, w, _ok = where(e, base, ch)
    return w * float(e.get("strength", 1.0))


def pattern(e, base, ch, signed=True):
    """The shape of the effect in [-1,1] (signed) or [0,1]."""
    n = len(base.pos)
    p = e.get("pattern", "CONSTANT")
    seed = int(e.get("seed", 0))
    scale = max(float(e.get("scale", 2.0)), 1e-4)
    if p == "CONSTANT":
        v = np.ones(n)
        return v
    if p == "NOISE":
        v = point_noise(base.pos, scale, seed)
    elif p == "SMOOTH_NOISE":
        v = value_noise(base.pos, scale, seed, int(e.get("octaves", 2)))
    elif p in ("WAVE", "ZIGZAG", "SQUARE"):
        breaks = base.travel.copy()
        if len(breaks):
            breaks[0] = True
        s = arc_length(base.pos, breaks) if e.get("wave_along", "PATH") == "PATH" else None
        if s is None:
            c = centre_xy(base.pos, base.layer)
            ang = np.arctan2(base.pos[:, 1] - c[:, 1], base.pos[:, 0] - c[:, 0])
            # ANGLE: 'scale' = number of waves around the object
            ph = ang * max(round(float(e.get("count", 24))), 1)
        else:
            ph = 2 * math.pi * s / scale
        ph = ph + math.radians(float(e.get("phase", 0.0)))
        if e.get("layer_mode", "TWIST") == "ALTERNATE":
            every = max(int(e.get("layer_every", 1)), 1)
            ph = ph + math.pi * ((base.layer.astype(np.int64) // every) % 2)
        else:
            ph = ph + math.radians(float(e.get("layer_shift", 0.0))) * base.layer
        if p == "WAVE":
            v = np.sin(ph)
        elif p == "ZIGZAG":
            v = 2 * np.abs(2 * ((ph / (2 * math.pi)) % 1.0) - 1) - 1
        else:
            v = np.sign(np.sin(ph))
    elif p == "HONEYCOMB":
        v = honeycomb(e, base) * 2 - 1
    elif p in ("IMAGE", "TEXTURE"):
        arr = ch.get(f"{p.lower()}:{e.get('uid', '')}")
        if arr is None:
            v = np.zeros(n)
        else:
            v = np.asarray(arr, float).reshape(n) * 2 - 1
    elif p == "WEIGHT":
        # use the mask itself as the shape (0..1)
        v = np.ones(n)
    else:
        v = np.ones(n)
    if signed:
        bias = e.get("bias", "BOTH")
        if bias == "OUT":
            v = (v + 1) * 0.5
        elif bias == "IN":
            v = -(v + 1) * 0.5
        return v
    return (v + 1) * 0.5


SQRT3 = math.sqrt(3.0)


def honeycomb(e, base):
    """Point-up honeycomb cells on the wall, 0 on a cell wall .. 1 in a cell's
    centre. Across: a whole number of cells around the object ('count',
    wave_along ANGLE: they stack from layer to layer) or cells 'scale' mm
    wide along the path. Up: the cells are stretched so their slanted top
    edges lean 'cell_angle' degrees from vertical; openings cut from them
    close over the top without support (40 deg suits any FDM printer)."""
    n = len(base.pos)
    if n == 0:
        return np.zeros(0)
    a = math.radians(min(max(float(e.get("cell_angle", 40.0)), 10.0), 80.0))
    k = SQRT3 / math.tan(a)                 # vertical stretch of a regular hexagon
    if e.get("wave_along", "PATH") == "ANGLE":
        c = centre_xy(base.pos, base.layer)
        dx, dy = base.pos[:, 0] - c[:, 0], base.pos[:, 1] - c[:, 1]
        cnt = max(int(round(float(e.get("count", 24)))), 1)
        x = np.arctan2(dy, dx) / (2 * math.pi) * cnt
        r = np.hypot(dx, dy)
        wall = np.isin(base.feature, list(WALL_FEATURES)) & ~base.travel
        rm = float(np.median(r[wall])) if wall.any() else float(np.median(r))
        width = max(2 * math.pi * rm / cnt, 0.1)
    else:
        breaks = base.travel.copy()
        breaks[0] = True
        width = max(float(e.get("scale", 5.0)), 0.1)
        x = arc_length(base.pos, breaks) / width
    x = x + float(e.get("phase", 0.0)) / 360.0
    y = base.pos[:, 2] / (width * k)
    # nearest centre of the lattice (columns 1 apart, rows sqrt3/2 apart,
    # every other row half a cell over): the nearer of two rectangular grids
    P = np.column_stack([x, y])
    R = np.array([1.0, SQRT3])
    A = np.mod(P, R) - R / 2
    B = np.mod(P - R / 2, R) - R / 2
    use_a = (A * A).sum(1) < (B * B).sum(1)
    Q = np.abs(np.where(use_a[:, None], A, B))
    h = np.maximum(Q[:, 0], Q[:, 0] * 0.5 + Q[:, 1] * SQRT3 / 2)   # 0.5 on the wall
    return np.clip(1.0 - h / 0.5, 0.0, 1.0)


def direction(e, base, ch):
    d = e.get("direction", "NORMAL")
    n = len(base.pos)
    if d == "Z":
        return np.tile([0.0, 0.0, 1.0], (n, 1))
    if d == "X":
        return np.tile([1.0, 0.0, 0.0], (n, 1))
    if d == "Y":
        return np.tile([0.0, 1.0, 0.0], (n, 1))
    if d == "MESH_NORMAL" and "mesh_normal" in ch:
        v = np.asarray(ch["mesh_normal"], float).reshape(n, 3)
    elif d == "RADIAL":
        c = centre_xy(base.pos, base.layer)
        v = np.column_stack([base.pos[:, 0] - c[:, 0], base.pos[:, 1] - c[:, 1], np.zeros(n)])
    else:
        v = base.normal.copy()
    ln = np.linalg.norm(v, axis=1, keepdims=True)
    return v / np.maximum(ln, 1e-12)


# --------------------------------------------------------------------------
# The stack
# --------------------------------------------------------------------------

def _smooth(pos, w, breaks, iterations):
    """Laplacian relax of each run, ends fixed, strength w per point."""
    p = pos.copy()
    run_start = breaks.copy()
    run_end = np.zeros(len(p), bool)
    run_end[:-1] = run_start[1:]
    run_end[-1] = True
    movable = ~(run_start | run_end)
    for _ in range(max(int(iterations), 1)):
        avg = p.copy()
        avg[1:-1] = (p[:-2] + p[2:]) * 0.5
        p = np.where(movable[:, None], p + (avg - p) * w[:, None] * 0.5, p)
    return p


def _line_width(tp):
    pr = tp.printing() if len(tp.pos) else np.zeros(0, bool)
    return float(np.median(tp.width[pr])) if pr.any() else 0.45


def follow_map(base):
    """Which outer-wall point each inner wall / infill point follows, and how
    much: (idx (-1 = none), weight, kind 1 = wall, 2 = infill). Cached per
    BASE (it only changes with a re-slice)."""
    key = ("follow", id(base), len(base.pos))
    if _cache.get("follow_key") == key:
        return _cache["follow"]
    n = len(base.pos)
    idx = np.full(n, -1, np.int64)
    wt = np.zeros(n)
    kind = np.zeros(n, np.int8)
    w = _line_width(base)
    lead = np.isin(base.feature, SKIN)
    fw = np.isin(base.feature, FOLLOW_WALL)
    ff = np.isin(base.feature, FOLLOW_FILL)
    li = np.nonzero(lead)[0]
    if len(li) and (fw.any() or ff.any()):
        qi = np.nonzero(fw | ff)[0]
        j, d = pg.nearest_by_key(base.pos[li, :2], base.layer[li], base.pos[qi, :2],
                                 base.layer[qi], radius=max(w * 8.0, 1.0))
        ok = j >= 0
        idx[qi[ok]] = li[j[ok]]
        is_wall = fw[qi]
        kind[qi[is_wall]] = 1
        kind[qi[~is_wall]] = 2
        wt[qi[ok & is_wall]] = 1.0
        # the infill ends lie about one line inside the innermost wall: full
        # movement there, fading out over two lines further in
        dw = d[ok & is_wall]
        reach = (float(np.percentile(dw, 95)) if len(dw) else 0.0) + w
        sel = ok & ~is_wall
        wt[qi[sel]] = np.clip(1.0 - (d[sel] - reach) / (2.0 * w), 0.0, 1.0)
    _cache["follow_key"] = key
    _cache["follow"] = (idx, wt, kind)
    return _cache["follow"]


def _carry(base, old, new, follow):
    """Give the followers the movement of the skin point they follow."""
    if follow not in ("WALLS", "ALL"):
        return new
    idx, wt, kind = follow_map(base)
    sel = (idx >= 0) & ((kind == 1) | ((kind == 2) & (follow == "ALL")))
    if not sel.any():
        return new
    delta = new - old
    delta[sel] = delta[idx[sel]] * wt[sel, None]
    return old + delta


def apply(base, effects, ch, report=None, zhop=None):
    """Run every enabled effect on a COPY of base, in order. When the effects
    moved anything up or down, travels are lifted over it (safe_travel)."""
    tp = base.copy()
    for e in effects:
        if not e.get("enabled", True):
            continue
        kind = e.get("type", "DISPLACE")
        cur = tp       # masks see the path as it is now (stacking works)
        m = mask(e, cur, ch)
        amt = float(e.get("amount", 0.0))
        lo_amt = float(e.get("amount_lo", 1.0))
        if kind in ("FLOW", "SPEED", "WIDTH") and e.get("mask", "ALL") != "ALL" \
                and abs(lo_amt - 1.0) > 1e-9:
            # 0.18: weight 0 gives 'at 0', weight 1 'at 1' (both x strength)
            st = float(e.get("strength", 1.0))
            w = m / st if st > 1e-9 else m * 0.0
            v = pattern(e, cur, ch, signed=False) if e.get("pattern", "CONSTANT") != "CONSTANT" \
                else np.ones(len(m))
            full = lo_amt + (amt - lo_amt) * np.clip(w, 0.0, None) * v
            fac = np.where(scope(e, cur), 1.0 + (full - 1.0) * st, 1.0)
            if kind == "FLOW":
                tp.flow = tp.flow * fac
            elif kind == "SPEED":
                tp.speed = tp.speed * np.maximum(fac, 1e-3)
            else:
                tp.width = tp.width * fac
            continue
        if not np.any(m):
            continue
        if kind == "DISPLACE":
            v = pattern(e, cur, ch, signed=True)
            d = direction(e, cur, ch)
            new = tp.pos + d * (amt * m * v)[:, None]
            lift = min(max(float(e.get("stitch_lift", 0.0)), 0.0), 0.45)
            if lift > 0 and e.get("pattern") in ("WAVE", "ZIGZAG", "SQUARE"):
                # a quarter period out of step: up where the line crosses
                # over the layer below, down where it crosses under
                q = pattern(dict(e, phase=float(e.get("phase", 0.0)) + 90.0, bias="BOTH"),
                            cur, ch, signed=True)
                new[:, 2] += lift * cur.height * np.clip(m, 0.0, 1.0) * q
            tp.pos = _carry(base, tp.pos, new, e.get("follow", "SKIN"))
        elif kind == "ZOFFSET":
            v = pattern(e, cur, ch, signed=True)
            new = tp.pos.copy()
            new[:, 2] += amt * m * v
            tp.pos = _carry(base, tp.pos, new, e.get("follow", "SKIN"))
        elif kind in ("FLOW", "SPEED", "WIDTH"):
            v = pattern(e, cur, ch, signed=False) if e.get("pattern", "CONSTANT") != "CONSTANT" \
                else np.ones(len(m))
            fac = 1.0 + (amt - 1.0) * m * v
            if kind == "FLOW":
                tp.flow = tp.flow * fac
            elif kind == "SPEED":
                tp.speed = tp.speed * fac
            else:
                tp.width = tp.width * fac
        elif kind == "PAUSE":
            v = pattern(e, cur, ch, signed=False) if e.get("pattern", "CONSTANT") != "CONSTANT" \
                else np.ones(len(m))
            hit = (m * v) >= float(e.get("threshold", 0.5))
            si_ = cur.meta.get("source_index") if cur.meta else None
            if si_ is not None and len(si_) == len(hit):
                hit &= (np.asarray(si_) >= 0) & ~cur.travel   # lattice: arrivals only
            gap = float(e.get("min_gap", 5.0))
            if gap > 0 and hit.any():
                s = np.cumsum(np.concatenate([[0.0], np.linalg.norm(np.diff(cur.pos, axis=0), axis=1)]))
                keep = np.zeros(len(hit), bool)
                last = -1e18
                for i in np.where(hit)[0]:
                    if s[i] - last >= gap:
                        keep[i] = True
                        last = s[i]
                hit = keep
            src_i, dst_i = _lattice_dwell_points(tp, cur, hit)
            if e.get("confirm", False):
                tp.pause[dst_i] = -1.0
            else:
                # 0.18 Scale by Weight: the dwell grows with the weight
                ms = max(amt, 0.0) * (np.clip(m * v, 0.0, 1.0)[src_i]
                                      if e.get("dwell_scaled", False) else 1.0)
                keep = tp.pause[dst_i] >= 0      # a confirmation pause (-1) stays
                tp.pause[dst_i[keep]] = np.broadcast_to(ms, src_i.shape)[keep]
        elif kind == "MATERIAL":
            # where the weight (x pattern) reaches the threshold, the path
            # prints in this material (0.15); later effects win
            v = pattern(e, cur, ch, signed=False) if e.get("pattern", "CONSTANT") != "CONSTANT" \
                else np.ones(len(m))
            hit = (m * v) >= float(e.get("threshold", 0.5)) - 1e-9
            tp.material = np.where(hit, int(e.get("material", 0)), tp.material)
        elif kind == "OPEN":
            v = pattern(e, cur, ch, signed=False)
            openings(tp, m * v, e, report)
        elif kind == "SMOOTH":
            breaks = cur.travel.copy()
            if len(breaks):
                breaks[0] = True
            tp.pos = _smooth(tp.pos, np.clip(m, 0, 1), breaks, int(e.get("iterations", 4)))
    if len(tp.pos):
        moved_sup = adapt_support(base, tp)
        if report is not None and moved_sup:
            report["support_adapted"] = moved_sup
        _anchor_hops(base, tp)
    dz = np.abs(tp.pos[:, 2] - base.pos[:, 2]) if len(tp.pos) else np.zeros(0)
    if len(dz) and dz.max() > 1e-6:
        raised = safe_travel(tp, zhop, lift=float(dz.max()))
        if report is not None:
            report["raised_travels"] = raised
    if report is not None:
        report["moved"] = float(np.linalg.norm(tp.pos - base.pos, axis=1).max()) if len(tp.pos) else 0.0
    return tp


SUPPORT_F = (F["SUPPORT"], F["INTERFACE"])

# the lift of a lattice's duplicate dwell point (wireframe.EPS_DUP)
_EPS_DUP = 0.0005


def _lattice_dwell_points(tp, base, hit):
    """On a Point Lattice a dwell belongs where a strut arrives at a lattice
    point (or on the motif's duplicate dwell point right after it): hits
    elsewhere (lift points, strut middles) are dropped."""
    si = base.meta.get("source_index") if base.meta else None
    n = len(tp.pos)
    if si is None or len(si) != n:
        return np.arange(n)[hit], np.arange(n)[hit]
    si = np.asarray(si, np.int64)
    src = np.nonzero(hit & (si >= 0) & ~tp.travel)[0]
    P = tp.pos
    dst = src.copy()
    for k, i in enumerate(src):
        if (i + 1 < n and tp.travel[i + 1] and abs(P[i + 1, 2] - P[i, 2] - _EPS_DUP) < 2.5e-4
                and abs(P[i + 1, 0] - P[i, 0]) < 1e-5 and abs(P[i + 1, 1] - P[i, 1]) < 1e-5):
            dst[k] = i + 1              # the motif dwells on the duplicate point
    return src, dst


def adapt_support(base, tp):
    """The support follows what it holds up. Effects never act on support
    (it is not a kind of line they can pick), but they move the model's
    lines above it: a Z offset lifts an overhang, a bulge pushes it out.
    Every support point takes the movement of the nearest model point in
    the layer it holds up (z_gap + 1 layers higher), fully at the top of the
    support and fading out over the layers below it, so the support's top
    stays exactly under the moved lines and its foot stays on the bed.
    Returns how many support points moved."""
    sup = np.isin(base.feature, SUPPORT_F)
    if not sup.any():
        return 0
    # only what the support holds up: walls hanging out (their overhang) and
    # skins / infill (printed over it); a straight wall next to the support
    # (a stem) is not held, and its texture must not shake the support
    walls = np.isin(base.feature, (F["OUTER"], F["INNER"], F["SPIRAL"]))
    model = ((walls & (base.overhang > 0.25))
             | np.isin(base.feature, (F["SOLID"], F["BOTTOM"], F["INFILL"])))
    d = tp.pos - base.pos
    mv = model & (np.abs(d).max(axis=1) > 1e-6)
    if not mv.any():
        return 0
    mi = np.nonzero(model)[0]
    si = np.nonzero(sup)[0]
    gap = int(tp.meta.get("support_z_gap", base.meta.get("support_z_gap", 1)))
    hh = base.height[base.printing()]
    h = float(np.median(hh)) if len(hh) else 0.2
    w = _line_width(base)
    # fade over enough layers that no layer gets more than ~25% taller or
    # thinner, and over at least 4
    depth = max(4, int(math.ceil(float(np.abs(d[mv, 2]).max()) / (0.25 * max(h, 0.05)))))
    depth = min(depth, 200)
    radius = max(4.0 * w, 2.0)
    delta = np.zeros((len(si), 3))
    todo = np.ones(len(si), bool)
    for k in range(depth):
        q = np.nonzero(todo)[0]
        if len(q) == 0:
            break
        j, _ = pg.nearest_by_key(base.pos[mi, :2], base.layer[mi].astype(np.int64),
                                 base.pos[si[q], :2],
                                 base.layer[si[q]].astype(np.int64) + gap + 1 + k, radius)
        ok = j >= 0
        if ok.any():
            delta[q[ok]] = d[mi[j[ok]]] * (1.0 - k / depth)
            todo[q[ok]] = False
    moved = np.abs(delta).max(axis=1) > 1e-9
    tp.pos[si] = base.pos[si] + delta
    return int(moved.sum())


def travel_runs(tp):
    """(first, last) point index of every run of travel segments: point
    first-1 is where the travel leaves, point last is where it lands."""
    tr = tp.travel.copy()
    if len(tr):
        tr[0] = False
    d = np.diff(np.concatenate([[0], tr.astype(np.int8), [0]]))
    return list(zip(np.nonzero(d == 1)[0].tolist(), (np.nonzero(d == -1)[0] - 1).tolist()))


def _hop_anchors(base):
    """(hop point indices, the run end each stands above). Cached per BASE."""
    key = ("anchors", id(base), len(base.pos))
    if _cache.get("anchors_key") == key:
        return _cache["anchors"]
    hi, an = [], []
    for a, b in travel_runs(base):
        if a == 0 or b <= a:
            continue
        idx = np.arange(a, b)
        xy = base.pos[idx, :2]
        at_start = np.all(np.abs(xy - base.pos[a - 1, :2]) < 1e-9, axis=1)
        at_end = np.all(np.abs(xy - base.pos[b, :2]) < 1e-9, axis=1) & ~at_start
        hi += [idx[at_start], idx[at_end]]
        an += [np.full(int(at_start.sum()), a - 1), np.full(int(at_end.sum()), b)]
    res = (np.concatenate(hi).astype(np.int64) if hi else np.zeros(0, np.int64),
           np.concatenate(an).astype(np.int64) if an else np.zeros(0, np.int64))
    _cache["anchors_key"] = key
    _cache["anchors"] = res
    return res


def _anchor_hops(base, tp):
    """Lift points stand straight above the point a travel leaves from or
    lands on; effects move those points (fuzzy skin, textures) but not the
    lift points, so they are carried along here (XY only: their height is
    the travel's own)."""
    hi, an = _hop_anchors(base)
    if len(hi):
        tp.pos[hi, :2] = tp.pos[an, :2]


def safe_travel(tp, zhop=None, clearance=None, lift=0.0):
    """Lift travels over what is already printed. Effects that move lines up
    (Z offset, non-planar displacement) can put printed lines above the
    height a travel was planned at. For every travel, the highest printed
    point near its way across (within 'clearance' of the line, printed
    before it) is found, and the travel's lift points are raised to clear it
    by zhop. Only the lift points move (the point count stays), so the
    landing and the printed path are untouched. Returns how many travels
    were raised."""
    n = len(tp.pos)
    if n < 3:
        return 0
    zhop = float(tp.meta.get("zhop", 0.4) if zhop is None else zhop)
    zhop = max(zhop, 0.2)
    w = _line_width(tp)
    clearance = max(2.0 * w, 1.0) if clearance is None else float(clearance)
    pr = tp.printing()
    pidx = np.nonzero(pr)[0]
    if len(pidx) == 0:
        return 0
    P = tp.pos
    lay = tp.layer.astype(np.int64)
    # printed points by layer (index ranges into pidx, layers ascend)
    order = np.argsort(lay[pidx], kind="stable")
    pl = pidx[order]
    nl = int(lay.max()) + 1
    starts = np.searchsorted(lay[pl], np.arange(nl + 1))
    hmed = max(float(np.median(tp.height[pidx])), 0.05)
    span = int(np.ceil((abs(lift) + 2.0 * zhop) / hmed)) + 2
    raised = 0
    for a, b in travel_runs(tp):
        if a == 0:
            continue
        hops = np.arange(a, b)          # the lift / cross points (not the landing)
        if len(hops) == 0 or not np.any(tp.feature[hops] == F["TRAVEL"]):
            continue                    # (an opening: a dry move along the wall)
        path = P[a - 1:b + 1]
        z_way = float(path[:, 2].min())
        # which layers can stand above this travel: the ones near it
        L = int(lay[b])
        lo_l, hi_l = max(L - span, 0), min(L + 1, nl)
        cand = pl[starts[lo_l]:starts[hi_l]]
        cand = cand[cand < a]
        if len(cand) == 0:
            continue
        cand = cand[P[cand, 2] > z_way - zhop]
        if len(cand) == 0:
            continue
        # distance of the candidates to the travel's way across (XY)
        A = path[:-1, :2]
        B = path[1:, :2]
        q = P[cand, :2]
        d = np.full(len(cand), np.inf)
        for s0, s1 in zip(A, B):
            e = s1 - s0
            L2 = float(e @ e)
            t = np.clip(((q - s0) @ e) / L2, 0.0, 1.0) if L2 > 1e-12 else np.zeros(len(q))
            d = np.minimum(d, np.hypot(*(q - (s0 + t[:, None] * e)).T))
        near = d <= clearance
        if not near.any():
            continue
        need = float(P[cand[near], 2].max()) + zhop
        cur = float(P[hops, 2].min())
        if need <= cur + 1e-6:
            continue
        # raise: the lift points go up to 'need' (vertical out, across, and
        # straight down onto the landing)
        P[hops, 2] = np.maximum(P[hops, 2], need)
        raised += 1
    return raised


# --------------------------------------------------------------------------
# Openings
# --------------------------------------------------------------------------

def _true_runs(b):
    """(start, stop) index arrays of the runs of True in b (stop exclusive)."""
    d = np.diff(np.concatenate([[0], b.astype(np.int8), [0]]))
    return np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]


def _dense(tp, seg, step):
    """XY points along the segments arriving at 'seg', at most 'step' apart
    (a long infill line has only its two ends)."""
    if len(seg) == 0:
        return np.zeros((0, 2))
    a = tp.pos[seg - 1, :2]
    b = tp.pos[seg, :2]
    ln = np.hypot(*(b - a).T)
    k = np.maximum(np.ceil(ln / step).astype(np.int64), 1)
    i = np.repeat(np.arange(len(seg)), k)
    t = (np.arange(len(i)) - np.repeat(np.cumsum(k) - k, k)) / np.repeat(k, k)
    return np.vstack([a[i] + (b[i] - a[i]) * t[:, None], b])


def _held(tp, here, touch, unsup, k):
    """Is point k (a line's free end) the same spot as another printed,
    supported point of its layer (the other end of a closed loop)?"""
    d = np.hypot(*(tp.pos[here, :2] - tp.pos[k, :2]).T)
    twin = here[(d < 0.01) & (here != k) & touch]
    return bool(len(twin)) and not unsup[twin].all()


def openings(tp, w, e, report=None):
    """Stop extruding where w >= threshold (see the module notes). Changes
    tp.travel / speed / overhang in place; returns the opened length (mm)."""
    n = len(tp.pos)
    if n < 2:
        return 0.0
    thr = float(e.get("threshold", 0.5))
    gap_min = max(float(e.get("gap_min", 1.0)), 0.0)
    line_min = max(float(e.get("line_min", 1.0)), 0.0)
    bridge_max = max(float(e.get("bridge_max", 5.0)), 0.0)
    feats = e.get("features")
    feats = list(WALL_FEATURES if feats is None else feats)
    L = tp.seg_lengths()
    pr = tp.printing()
    # segments the effect may open: its kinds of line, never the first layer
    cand = pr & np.isin(tp.feature, feats) & (tp.layer > 0)
    cand[0] = False
    hole = cand & (w >= thr - 1e-9)
    prev = np.zeros(n, bool)
    prev[1:] = hole[:-1]
    op = cand & (hole | prev)            # a segment touching an opened point
    # gaps too short to be worth a stop: print through (only between two
    # printed lines; a gap at a line's end, e.g. split by a loop's seam, stays)
    s0, s1 = _true_runs(op)
    for a, b in zip(s0, s1):
        inside = a > 1 and b < n and pr[a - 1] and not op[a - 1] and pr[b] and not op[b]
        if inside and L[a:b].sum() < gap_min:
            op[a:b] = False
    # leftover lines too short to print cleanly between two gaps: leave out
    # (a short piece at a line's end may go on across a loop's seam: stays)
    if line_min > 0:
        s0, s1 = _true_runs(pr & ~op)
        for a, b in zip(s0, s1):
            if a > 0 and op[a - 1] and b < n and op[b]:
                if cand[a:b].all() and L[a:b].sum() < line_min:
                    op[a:b] = True
    opened = float(L[op].sum())
    bridged = 0.0
    forced = 0.0
    if e.get("support_check", True) and op.any():
        lw = _line_width(tp)
        reach = 0.75 * lw + 0.1
        # the end of a line may stick out a little past the edge below (the
        # points of two layers do not sit at the same places along the path)
        sp = L[pr & (L > 1e-6)]
        cant = max(2.0 * lw, 2.5 * float(np.median(sp)) if len(sp) else lw)
        step = max(lw * 0.5, 0.2)
        lay = tp.layer.astype(np.int64)
        nl = int(lay.max()) + 1
        order = np.argsort(lay, kind="stable")
        starts = np.searchsorted(lay[order], np.arange(nl + 1))
        is_f = np.isin(tp.feature, feats)
        for li in range(1, nl):
            below = order[starts[li - 1]:starts[li]]
            if not op[below].any():
                continue
            here = order[starts[li]:starts[li + 1]]
            pk = pr & ~op
            # points of this layer touching a printed (not opened) segment
            t = pk[here].copy()
            inner = here + 1 < n
            t[inner] |= pk[here[inner] + 1]
            q = here[t & is_f[here]]
            if len(q) == 0:
                continue
            now = _dense(tp, below[pk[below] & (below > 0)], step)
            was = _dense(tp, below[pr[below] & (below > 0)], step)
            zq = np.zeros(len(q), np.int64)
            jn, _ = pg.nearest_by_key(now, np.zeros(len(now), np.int64), tp.pos[q, :2], zq,
                                      radius=reach)
            jw, _ = pg.nearest_by_key(was, np.zeros(len(was), np.int64), tp.pos[q, :2], zq,
                                      radius=reach)
            # only what the openings took away counts (the model's own
            # overhangs are the overhang slowdown's business)
            lost = q[(jn < 0) & (jw >= 0)]
            if len(lost) == 0:
                continue
            u = np.zeros(n, bool)
            u[lost] = True
            r0, r1 = _true_runs(u)
            for i, j in zip(r0, r1 - 1):
                # the printed piece around points i..j: points a..b
                a = i
                while a > 0 and pk[a]:
                    a -= 1
                b = j
                while b + 1 < n and pk[b + 1]:
                    b += 1
                seg = np.arange(max(i, a + 1), min(j + 1, b) + 1)   # segments touching i..j
                span = float(L[seg].sum())
                # a closed loop's start and end are the same spot: a free end
                # there is held by the loop's other end when that one stands
                left = i > a or _held(tp, here, t, u, a)
                right = j < b or _held(tp, here, t, u, b)
                if left and right and span <= bridge_max:
                    tp.overhang[i - 1:j + 2] = 1.0       # a bridge: slow it down
                    bridged += span
                elif (left or right) and span <= cant:
                    tp.overhang[max(i - 1, 0):j + 2] = 1.0   # a short line end out
                else:
                    seg = seg[pk[seg]]
                    op[seg] = True
                    pk[seg] = False
                    forced += float(L[seg].sum())
    if op.any():
        tp.travel = tp.travel | op
        ts = tp.meta.get("travel_speed")
        if ts:
            tp.speed = np.where(op, float(ts), tp.speed)
    if report is not None:
        report["opened_mm"] = report.get("opened_mm", 0.0) + opened + forced
        report["bridged_mm"] = report.get("bridged_mm", 0.0) + bridged
        report["support_opened_mm"] = report.get("support_opened_mm", 0.0) + forced
    return opened + forced


# --------------------------------------------------------------------------
# Overhangs the effects made
# --------------------------------------------------------------------------

def path_overhang(tp, w=None, only=None):
    """Share of each wall line hanging over the layer below (0..1), from the
    path itself: how far a point stands out past the nearest wall point of
    the layer below, along that point's outward normal, in line widths.
    only: a mask of the points to measure (the rest stay 0)."""
    n = len(tp.pos)
    ov = np.zeros(n)
    if n == 0:
        return ov
    w = _line_width(tp) if w is None else float(w)
    wall = np.isin(tp.feature, (F["OUTER"], F["INNER"], F["SPIRAL"]))
    ci = np.nonzero(wall)[0]
    q = wall & (tp.layer > 0) & tp.printing()
    if only is not None:
        q &= only
    qi = np.nonzero(q)[0]
    if len(ci) == 0 or len(qi) == 0:
        return ov
    j, d = pg.nearest_by_key(tp.pos[ci, :2], tp.layer[ci].astype(np.int64) + 1,
                             tp.pos[qi, :2], tp.layer[qi], radius=1.25 * w)
    ok = j >= 0
    c = ci[j[ok]]
    nrm = tp.normal[c, :2]
    ln = np.linalg.norm(nrm, axis=1)
    nrm = nrm / np.maximum(ln, 1e-12)[:, None]
    out = ((tp.pos[qi[ok], :2] - tp.pos[c, :2]) * nrm).sum(axis=1)
    res = np.ones(len(qi))                  # nothing below within reach: in the air
    res[ok] = np.where(ln > 0.5, np.clip(out / w, 0.0, 1.0), 0.0)
    ov[qi] = res
    return ov


def texture_overhang(base, final):
    """Overhang the effects ADDED: the path's own overhang after the effects
    minus the same measure on the plain sliced path (so a sphere's own
    underside, which the slicer already slows for, does not count twice)."""
    if base is None or final is None or len(base.pos) != len(final.pos):
        return None
    w = _line_width(base)
    key = ("tex_base", id(base), len(base.pos))
    if _cache.get("tex_base_key") != key:
        _cache["tex_base"] = path_overhang(base, w)
        _cache["tex_base_key"] = key
    # only the points the effects moved can stand out further than before
    moved = np.any(np.abs(final.pos - base.pos) > 1e-6, axis=1)
    if not moved.any():
        return np.zeros(len(base.pos))
    out = path_overhang(final, w, only=moved)
    return np.clip(out - _cache["tex_base"], 0.0, 1.0)


def profile_curve(e, samples=128):
    """A 1D picture of the pattern (for the panel graph): values in [0,1]
    along 'samples' steps of 4 pattern periods."""
    from .toolpath import Toolpath
    tp = Toolpath(samples)
    span = max(float(e.get("scale", 2.0)), 1e-3) * 4
    tp.pos[:, 0] = np.linspace(0, span, samples)
    tp.travel[0] = True
    tp.feature[:] = F["OUTER"]
    tp.normal[:, 1] = -1
    p = e.get("pattern", "CONSTANT")
    if p in ("IMAGE", "TEXTURE"):
        return np.full(samples, 0.5)
    ee = dict(e)
    if ee.get("wave_along") == "ANGLE":
        ee["wave_along"] = "PATH"
        ee["scale"] = span / 4
    v = pattern(ee, tp, {}, signed=True)
    return np.clip((v + 1) * 0.5, 0, 1)
