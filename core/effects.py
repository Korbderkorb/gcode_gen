"""The effect stack: what turns a plain sliced path into a designed one.

Each effect = WHAT it changes x WHERE (a mask, 0..1 per point) x a PATTERN.

    DISPLACE  move points along a direction by amount (mm)   fuzzy skin, textures
    ZOFFSET   move points up/down by amount (mm)             non-planar rims, waves
    FLOW      flow  x lerp(1, amount, w)                     extrusion per vertex
    SPEED     speed x lerp(1, amount, w)                     slow down where painted
    PAUSE     dwell 'amount' ms where w crosses a threshold  wire apexes, cooling
    SMOOTH    relax positions along the path, w = strength   calm a noisy mesh
    WIDTH     line width x lerp(1, amount, w)                (flow follows width)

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

from .toolpath import F

WALL_FEATURES = {F["OUTER"], F["INNER"], F["SPIRAL"], F["RING"], F["STRUT"], F["CUSTOM"]}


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


def mask(e, base, ch):
    """0..1 per point: where the effect acts."""
    n = len(base.pos)
    src = e.get("mask", "ALL")
    if src == "ALL":
        m = np.ones(n)
    elif src in ("VGROUP", "ATTRIBUTE"):
        key = ("vg:" if src == "VGROUP" else "at:") + e.get("mask_name", "")
        arr = ch.get(key)
        m = np.zeros(n) if arr is None else np.asarray(arr, float).reshape(n)
    elif src == "HEIGHT":
        z = base.pos[:, 2]
        lo, hi = e.get("z_from", 0.0), e.get("z_to", 100.0)
        m = np.clip((z - lo) / max(hi - lo, 1e-6), 0, 1)
    elif src == "LAYERS":
        lo, hi = int(e.get("layer_from", 0)), int(e.get("layer_to", 10 ** 9))
        m = ((base.layer >= lo) & (base.layer <= hi)).astype(float)
    elif src == "ATTRACTOR":
        a = np.asarray(e.get("attractor", (0, 0, 0)), float)
        r = max(float(e.get("radius", 20.0)), 1e-6)
        d = np.linalg.norm(base.pos - a[None, :], axis=1) if e.get("attractor_3d", True) \
            else np.linalg.norm(base.pos[:, :2] - a[None, :2], axis=1)
        m = _falloff(d / r, e.get("falloff", "SMOOTH"))
    elif src == "PATTERN_ONLY":
        m = np.ones(n)
    else:
        m = np.ones(n)
    # remap: values between lo..hi spread to 0..1
    lo, hi = float(e.get("remap_lo", 0.0)), float(e.get("remap_hi", 1.0))
    if (lo, hi) != (0.0, 1.0):
        m = np.clip((m - lo) / max(hi - lo, 1e-6), 0, 1)
    g = float(e.get("gamma", 1.0))
    if g != 1.0:
        m = np.clip(m, 0, 1) ** max(g, 1e-3)
    if e.get("invert", False):
        m = 1.0 - m
    # which kinds of path it touches
    feats = e.get("features")
    if feats is None:
        feats = WALL_FEATURES
    ok = np.isin(base.feature, list(feats))
    m = np.where(ok, m, 0.0)
    if not e.get("affect_travel", False):
        # hop points of a travel (not landing points of a run) stay put
        m = np.where((base.feature == F["TRAVEL"]), 0.0, m)
    return m * float(e.get("strength", 1.0))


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
        ph = ph + math.radians(float(e.get("phase", 0.0))) \
            + math.radians(float(e.get("layer_shift", 0.0))) * base.layer
        if p == "WAVE":
            v = np.sin(ph)
        elif p == "ZIGZAG":
            v = 2 * np.abs(2 * ((ph / (2 * math.pi)) % 1.0) - 1) - 1
        else:
            v = np.sign(np.sin(ph))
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


def apply(base, effects, ch, report=None):
    """Run every enabled effect on a COPY of base, in order."""
    tp = base.copy()
    for e in effects:
        if not e.get("enabled", True):
            continue
        kind = e.get("type", "DISPLACE")
        cur = tp       # masks see the path as it is now (stacking works)
        m = mask(e, cur, ch)
        if not np.any(m):
            continue
        amt = float(e.get("amount", 0.0))
        if kind == "DISPLACE":
            v = pattern(e, cur, ch, signed=True)
            d = direction(e, cur, ch)
            tp.pos = tp.pos + d * (amt * m * v)[:, None]
        elif kind == "ZOFFSET":
            v = pattern(e, cur, ch, signed=True)
            tp.pos = tp.pos.copy()
            tp.pos[:, 2] += amt * m * v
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
            ms = -1.0 if e.get("confirm", False) else max(amt, 0.0)
            tp.pause = np.where(hit, ms, tp.pause)
        elif kind == "SMOOTH":
            breaks = cur.travel.copy()
            if len(breaks):
                breaks[0] = True
            tp.pos = _smooth(tp.pos, np.clip(m, 0, 1), breaks, int(e.get("iterations", 4)))
    if report is not None:
        report["moved"] = float(np.linalg.norm(tp.pos - base.pos, axis=1).max()) if len(tp.pos) else 0.0
    return tp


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
