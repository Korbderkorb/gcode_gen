"""Adaptive layer height: thinner layers where the wall leans so far that a
layer of the normal height would step further than a line can reach.

A wall that leans steps sideways from one layer to the next by
    step = layer height / tan(angle from horizontal)
so halving the layer height halves the step. Outwards (an overhang: the
bottom of a sphere) the new line hangs in the air; inwards (a top closing
in: the top of a sphere) a shell's line lands beside the one below, not on
it. Both leave openings once the step is more than a fraction of a line.

Two ways to use it (both numpy only, no bpy):

* plan(): WHOLE LAYERS. Every layer is as thick as its most demanding spot
  allows (from probes sliced at the minimum height), changing smoothly up
  the model. Works for Spiral, Shell and Solid.
* need() / runs(): WHERE NEEDED (slicer.build_layers): layers keep the
  normal height, and only the parts of the walls that lean too far get
  thinner part-layers in between, so a vertical side prints at full height
  while the overhanging side next to it gets two or three thin ones.
"""

import math

import numpy as np

from . import polygons as pg


def limits(s):
    """(outward, inward) step a layer may make, in mm. Inwards a Solid
    print is always held (skins and infill underneath); a shell only by its
    own walls: an inner step of up to (walls - 1) lines still lands on one."""
    w = float(s["line_width"])
    out = max(float(s.get("adaptive_step", 0.4)), 0.05) * w
    if s.get("mode") == "SOLID":
        return out, math.inf
    walls = max(int(s.get("walls", 1)), 1)
    return out, out + (walls - 1) * w


def h_range(s):
    H = float(s["layer_height"])
    hmin = float(s.get("adaptive_min", 0.08))
    return min(max(hmin, 0.01), H), H


def _outline_points(loops, w):
    """Points along the outlines, plus for every point the index of the next
    point on its loop (for point-to-segment distances)."""
    pts, nxt, keep = [], [], []
    n0 = 0
    for lp in loops:
        if abs(pg.signed_area(lp)) < w * w:
            continue
        keep.append(lp)
        p = pg.resample(lp, max(0.5 * w, 0.2), corner_deg=180.0)
        pts.append(p)
        nxt.append(n0 + (np.arange(len(p)) + 1) % len(p))
        n0 += len(p)
    if not pts:
        return np.zeros((0, 2)), np.zeros(0, np.int64), keep
    return np.vstack(pts), np.concatenate(nxt), keep


def _seg_dist(q, P, nxt, j):
    """Distance from q to the outline P near its nearest point j (the two
    segments at j), not just to the point: a point grid along a curve is
    half a spacing away from the curve between its points."""
    prv = np.empty_like(nxt)
    prv[nxt] = np.arange(len(nxt))
    best = np.full(len(q), np.inf)
    for a, b in ((j, nxt[j]), (prv[j], j)):
        A, B = P[a], P[b]
        d = B - A
        t = np.clip(((q - A) * d).sum(axis=1) / np.maximum((d * d).sum(axis=1), 1e-12), 0, 1)
        best = np.minimum(best, np.linalg.norm(q - (A + d * t[:, None]), axis=1))
    return best


def plan(mesh, s, progress=None):
    """Whole layers. Returns (zs tops, hs heights, info)."""
    hmin, H = h_range(s)
    h0 = float(s["first_layer_height"])
    w = float(s["line_width"])
    L_out, L_in = limits(s)
    smooth = max(float(s.get("adaptive_smooth", 0.25)), 0.02)
    lo, hi = float(mesh.lo[2]), float(mesh.hi[2])
    base = lo if s.get("z_start") is None else float(s["z_start"])
    z0 = base + h0
    dz = max(hmin, (hi - lo) / 2000.0)
    zp = np.arange(z0, hi + 1e-9, dz)
    A = np.full(len(zp), H)
    radius = max(4.0 * w, 2.0)
    close_tol = float(s.get("close_gaps", 2.0))
    prev_pts, prev_nxt, prev_loops = None, None, None
    for i, z in enumerate(zp):
        if progress and i % 20 == 0:
            progress(0.1 * i / max(len(zp), 1), "Layer heights")
        zc = min(max(z - 0.5 * dz, lo + 1e-4), hi - 1e-4)
        loops, _ = mesh.slice_closed(zc, close_tol)
        pts, nxt, keep = _outline_points(loops, w)
        if prev_pts is not None and len(pts) and len(prev_pts):
            j, _ = pg.nearest_by_key(prev_pts, np.zeros(len(prev_pts), np.int64), pts,
                                     np.zeros(len(pts), np.int64), radius=radius)
            ok = j >= 0
            if ok.any():
                d = _seg_dist(pts[ok], prev_pts, prev_nxt, j[ok])
                inside = pg.points_in_polygon_multi(pts[ok], prev_loops)
                lim = np.where(inside, L_in, L_out)
                a = np.minimum(dz * lim / np.maximum(d, 1e-6), 10.0 * H)   # inf: held
                A[i] = float(np.clip(np.percentile(a, 1.0), hmin, H))
        prev_pts, prev_nxt, prev_loops = pts, nxt, keep
    # organic: the allowed height changes by at most 'smooth' per mm of Z
    # (about that share of a layer per layer), looking both up and down
    for i in range(1, len(A)):
        A[i] = min(A[i], A[i - 1] + smooth * dz)
    for i in range(len(A) - 2, -1, -1):
        A[i] = min(A[i], A[i + 1] + smooth * dz)
    zs, hs = [z0], [h0]
    z = z0
    while True:
        h = H
        for _ in range(4):
            m = (zp > z + 1e-9) & (zp <= z + h + 1e-9)
            a = float(A[m].min()) if m.any() else H
            h = max(min(H, a), hmin)
        h = max(round(h / 0.005) * 0.005, hmin)
        if z + h > hi + 1e-9:
            if hi - z > h * 0.35:
                zs.append(z + h)
                hs.append(h)
            break
        z += h
        zs.append(z)
        hs.append(h)
    hs_a = np.asarray(hs)
    info = {"layers": len(zs), "thin": int((hs_a[1:] < H - 1e-6).sum()),
            "min_h": float(hs_a[1:].min()) if len(hs_a) > 1 else H,
            "uniform": int(math.ceil((hi - z0) / H)) + 1}
    return np.asarray(zs), hs_a, info


def need(lp, depth_prev, k, w, scale, L_out, L_in):
    """Per point of a wall loop at depth (k + 0.5) w: how far it steps from
    the layer below over a full layer (scale = full height / the actual
    gap), and whether that is too far. Returns (need bool, step_abs)."""
    step = (np.asarray(depth_prev, float) - (k + 0.5) * w) * scale   # + = inwards
    too = (-step > L_out) | (step > L_in)
    lim = np.where(step < 0, L_out, L_in)
    return too, np.abs(step), lim


def grow(mask, n):
    """Widen True runs of a cyclic mask by n points either side."""
    m = np.asarray(mask, bool).copy()
    if n <= 0 or not m.any() or m.all():
        return m
    out = m.copy()
    for d in range(1, n + 1):
        out |= np.roll(m, d) | np.roll(m, -d)
    return out


def runs(mask):
    """Cyclic True runs as (start, stop) index pairs into the loop (stop may
    exceed len: the run wraps). The whole loop: [(0, n)]."""
    m = np.asarray(mask, bool)
    n = len(m)
    if not m.any():
        return []
    if m.all():
        return [(0, n)]
    i0 = int(np.argmin(m))              # a False point: start there
    r = np.roll(m, -i0)
    d = np.diff(np.concatenate([[0], r.astype(np.int8), [0]]))
    return [(int(a) + i0, int(e) + i0) for a, e in zip(np.nonzero(d == 1)[0], np.nonzero(d == -1)[0])]


def take(arr, a, e):
    """arr[a:e] on a loop (e may exceed len)."""
    n = len(arr)
    idx = np.arange(a, e) % n
    return arr[idx]
