"""Wire Density on a grid (Wireframe, Rings, Verticals / Zig-Zag).

The strut net lives on a grid on the surface: around the ring (a fraction
f of the ring's length, from its +X side) and up (rows). A base cell is
one strut spacing wide and one ring height tall. Every base cell gets a
density level from the painted weights (or the Blend towards shell areas):

* SPACING & HEIGHT ("BOTH"): a cell of level l is split into 2^l x 2^l
  cells, half as wide AND half as tall per level, so every strut keeps
  the angle of the base pattern (printable at every level) and every
  node of a fine cell lies on the grid of the coarser one.
* SPACING ONLY: the ring height stays; the struts get closer (halving).
  Strands get steeper: levels the hot end cannot clear are left out.
* The last level can be CLOSED: layer lines (line width x layer height)
  that fill the cell, a closed surface.

Neighbouring cells differ by at most one level (2:1), so a transition
always passes through every step. Verticals: square cells (an upright
strut and a down diagonal per cell); Zig-Zag: diamond cells (the strands
are the diamond's sides, the ring is its horizontal diagonal), so every
peak still carries the low point above it.

Printing is bottom-up, row by row of the finest grid: first the strands
ending at the row (as foot -> apex -> foot chains), then the horizontal
lines at the row. A horizontal line only runs from node to node and only
between nodes that stand (never a cantilever). A node that is needed but
stands on nothing (a fine cell's corner halfway along a coarse cell's
side, a new strut foot) gets a horizontal line to the nearest standing
nodes on both sides, also with rings off, so no area floats.

numpy only, no bpy.
"""

import math

import numpy as np

from . import polygons as pg
from .toolpath import Builder, F

Q = 10 ** 7          # fraction keys: f rounded to 1e-7


def fkey(f):
    return int(round((f % 1.0) * Q)) % Q


def density_levels(s):
    """Strand height per level, sparse to dense (the closed level, if on,
    last: a layer). Used by the grid and by the Shell Areas blend."""
    H = max(float(s.get("wire_height", 5.0)), 0.3)
    L = int(min(max(int(s.get("wire_density_steps", 2)), 1), 3))
    both = s.get("wire_density_mode", "BOTH") != "SPACING"
    out = [H / 2 ** l if both else H for l in range(L + 1)]
    if s.get("wire_density_close", True):
        out.append(float(s.get("layer_height", 0.2)))
    return out


# --------------------------------------------------------------------------
# fractions on a circle
# --------------------------------------------------------------------------

def _norm(a, b):
    """Interval a..b (b >= a, may pass 1) as pieces in [0, 1]."""
    if b - a >= 1.0 - 1e-12:
        return [(0.0, 1.0)]
    a0 = a % 1.0
    b0 = a0 + (b - a)
    if b0 <= 1.0:
        return [(a0, b0)]
    return [(a0, 1.0), (0.0, b0 - 1.0)]


def _union(iv):
    iv = sorted(iv)
    out = []
    for a, b in iv:
        if out and a <= out[-1][1] + 1e-9:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _intersect(A, B):
    out = []
    for a, b in A:
        for c, d in B:
            lo, hi = max(a, c), min(b, d)
            if hi > lo + 1e-9:
                out.append((lo, hi))
    return _union(out)


def _dilate(A, d):
    out = []
    for a, b in A:
        out += _norm(a - d, b + d)
    return _union(out)


# --------------------------------------------------------------------------
# tracks: one closed loop followed up through the heights
# --------------------------------------------------------------------------

class _Loop:
    def __init__(self, lp):
        c = lp.mean(axis=0)
        ang = np.arctan2(lp[:, 1] - c[1], lp[:, 0] - c[0])
        i0 = int(np.argmin(np.abs(ang)))
        self.p = np.roll(lp, -i0, axis=0)
        P = np.vstack([self.p, self.p[:1]])
        self.cum = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))])
        self.per = float(self.cum[-1])
        self.c = c
        self.sign = 1.0 if pg.signed_area(lp) > 0 else -1.0
        self.area = abs(pg.signed_area(lp))

    def at(self, f):
        f = np.asarray(f, float)
        P = np.vstack([self.p, self.p[:1]])
        d = (f % 1.0) * self.per
        i = np.clip(np.searchsorted(self.cum, d, side="right") - 1, 0, len(self.p) - 1)
        t = (d - self.cum[i]) / np.maximum(self.cum[i + 1] - self.cum[i], 1e-12)
        return P[i] + (P[i + 1] - P[i]) * t[..., None]

    def tangent(self, f):
        e = 0.4 / max(self.per, 1e-9)
        t = self.at(np.asarray(f) + e) - self.at(np.asarray(f) - e)
        return t / np.maximum(np.linalg.norm(t, axis=-1, keepdims=True), 1e-9)

    def arc(self, fa, fb):
        """Points along the loop from fraction fa to fb (fb >= fa)."""
        da, db = fa * self.per, fb * self.per
        n = len(self.p)
        cum2 = np.concatenate([self.cum[:-1] + k * self.per for k in range(int(db // self.per) + 2)])
        P2 = np.vstack([self.p] * (int(db // self.per) + 2))
        inside = (cum2 > da + 1e-9) & (cum2 < db - 1e-9)
        mids = P2[inside]
        return np.vstack([self.at(np.array([fa]))] + ([mids] if len(mids) else []) +
                         [self.at(np.array([fb]))]) if n else np.zeros((0, 2))


def grid_path(mesh, s, density, progress=None, blocked=None, cut=None, solid=None,
              resting=None):
    from . import wireframe as wf
    H = max(float(s.get("wire_height", 5.0)), 0.3)
    lh = float(s.get("layer_height", 0.2))
    profile, _ = wf.parse_profile(s.get("nozzle_profile") or [])
    slope = wf.down_slope(profile)
    r_tip = float(profile[0][1])
    cap = int(max(s.get("wire_segments", 48), 3))
    w = float(s.get("strand_width", s["line_width"]))
    lw = float(s["line_width"])
    dwell = float(s.get("dwell_ms", 600.0))
    foot_dwell = float(s.get("foot_dwell_ms", 0.0))
    sag = max(float(s.get("apex_sag", 0.0)), 0.0)
    knot = max(float(s.get("apex_knot", 0.0)), 0.0)
    foot_knot = knot if s.get("knot_sync") else max(float(s.get("foot_knot", 0.0)), 0.0)
    pattern = "ZIGZAG" if s.get("wire_pattern") == "ZIGZAG" else "VERTICAL"
    min_sp = max(float(s.get("strut_spacing", 0.0)), 0.0)
    every = max(int(s.get("ring_every", 1)), 0)
    rings_on = bool(s.get("wire_rings", True))
    close = bool(s.get("wire_density_close", True))
    both = s.get("wire_density_mode", "BOTH") != "SPACING"
    L = int(min(max(int(s.get("wire_density_steps", 2)), 1), 3))
    close_gaps = float(s.get("close_gaps", 2.0))
    warnings = []

    def need(dz):
        return slope * (dz + sag) * 1.05 + r_tip + knot

    # the base pitch: a down strand of the base pattern is printable
    k_pat = 2.0 if pattern == "ZIGZAG" else 1.0
    p0 = max(k_pat * need(H), 2.0 * w, min_sp)
    if both:
        # every halving keeps the strut angles, but the tip's radius does
        # not halve: widen the base so the finest step is printable too
        p0 = max([p0] + [2 ** l * k_pat * need(H / 2 ** l) for l in range(1, L + 1)])
    # the levels the hot end can print (a fine cell's down strand)
    L_ok = 0
    for l in range(1, L + 1):
        dz = H / 2 ** l if both else H
        if p0 / 2 ** l >= k_pat * need(dz) - 1e-9:
            L_ok = l
    if L_ok < L:
        if both:
            warnings.append(f"Wire Density: {L - L_ok} step(s) are too fine for the hot end's "
                            f"tip: {L_ok} used")
        else:
            warnings.append(f"Wire Density (spacing only): struts {p0 / 2 ** L:.1f} mm apart "
                            f"would be too steep to print; {L_ok} step(s) used. Raise Strut "
                            f"Spacing for more")
    Lg = L_ok                                   # strut levels 0..Lg
    Lc = Lg + 1 if close else Lg                # closed level (if on)
    R = 2 ** Lg if both else 1                  # grid rows per ring height
    hf = H / R

    base_zs = wf.base_heights(mesh, s)
    z0 = base_zs[-1] if base_zs else mesh.lo[2] + s["first_layer_height"]
    n_co = int(np.floor((mesh.hi[2] - z0) / H + 1e-6))
    if n_co < 1:
        raise ValueError("Wire Rings needs at least two ring heights: lower the ring height.")
    G = n_co * R
    zg = z0 + np.arange(G + 1) * hf
    spacing = max(min(0.6, hf / 3), 0.25)
    cache = {}

    def loops_at(z):
        key = round(float(z), 4)
        hit = cache.get(key)
        if hit is None:
            zc = min(max(z - 0.05, mesh.lo[2] + 1e-4), mesh.hi[2] - 1e-4)
            loops, _ = mesh.slice_closed(zc, close_gaps)
            hit = []
            for o, hs in pg.nest(loops):
                for lp in [o] + list(hs):
                    if abs(pg.signed_area(lp)) >= (2 * w) ** 2:
                        hit.append(_Loop(pg.resample(lp, spacing, corner_deg=30.0)))
            cache[key] = hit
        return hit

    # ---- tracks over the grid rows
    tracks = []          # each: {"rows": {g: _Loop}, "start": g}
    alive = []
    for g in range(G + 1):
        if progress:
            progress(0.15 * g / max(G, 1), "Wire grid")
        here = loops_at(zg[g])
        taken = set()
        nxt = []
        for ti in alive:
            ref = tracks[ti]["rows"][g - 1]
            best, bd = None, None
            for li, lp in enumerate(here):
                if li in taken or lp.sign != ref.sign:
                    continue
                d = float(np.hypot(*(lp.c - ref.c)))
                if d < max(5.0, 0.6 * math.sqrt(ref.area)) and (bd is None or d < bd):
                    best, bd = li, d
            if best is not None:
                taken.add(best)
                tracks[ti]["rows"][g] = here[best]
                nxt.append(ti)
        for li, lp in enumerate(here):
            if li not in taken:
                tracks.append({"rows": {g: lp}, "start": g})
                nxt.append(len(tracks) - 1)
        alive = nxt

    def loop_at(ti, z):
        """The track's loop at any height (closed layers, cell centres)."""
        rows = tracks[ti]["rows"]
        g = int(np.clip(np.floor((z - z0) / hf + 1e-6), min(rows), max(rows)))
        while g not in rows and g > min(rows):
            g -= 1
        ref = rows[g]
        if abs(z - zg[g]) < 1e-6:
            return ref
        best, bd = None, None
        for lp in loops_at(z):
            if lp.sign != ref.sign:
                continue
            d = float(np.hypot(*(lp.c - ref.c)))
            if bd is None or d < bd:
                best, bd = lp, d
        return best if best is not None and bd < max(5.0, 0.6 * math.sqrt(ref.area)) else ref

    def xy(ti, g, f):
        return tracks[ti]["rows"][g].at(np.asarray(f, float))

    # ---- the graph
    nodes = {}           # key -> (ti, g, f)
    strands = set()      # (lower key, upper key)
    want = {}            # (ti, g) -> list of fraction intervals wanted as lines
    closed = []          # (ti, kind, z_lo, z_hi, f_centre, half width (fraction))

    def node(ti, g, f):
        k = (ti, g, fkey(f))
        if k not in nodes:
            nodes[k] = (ti, g, f % 1.0)
        return k

    def strand(ti, g0, f0, g1, f1):
        if g0 == g1 or g0 < 0 or g1 > G:
            return
        if g0 > g1:
            g0, f0, g1, f1 = g1, f1, g0, f0
        a, c = node(ti, g0, f0), node(ti, g1, f1)
        strands.add((a, c))

    def line(ti, g, fa, fb):
        if 0 <= g <= G:
            node(ti, g, fa)
            node(ti, g, fb)
            want.setdefault((ti, g), []).extend(_norm(fa, fb))

    def balance(lev, nb):
        """2:1: a cell is at least its densest neighbour minus one."""
        changed = True
        while changed:
            changed = False
            for c, l in list(lev.items()):
                for n in nb(c):
                    if n in lev and lev[n] < l - 1:
                        lev[n] = l - 1
                        changed = True

    def level_of(ti, f, z):
        lp = loop_at(ti, z)
        d = float(density(lp.at(np.array([f])), z)[0])
        return int(min(max(round(d * Lc), 0), Lc))

    for ti, tr in enumerate(tracks):
        rows = tr["rows"]
        g_lo, g_hi = min(rows), max(rows)
        k_lo = int(math.ceil(g_lo / R))
        k_hi = int(g_hi // R)
        if k_hi - k_lo < 1:
            continue
        # columns per band: doubling / halving only
        Ns = {}
        N = None
        for k in range(k_lo, k_hi):
            per = min(rows[k * R].per, rows[min((k + 1) * R, g_hi)].per)
            ideal = per / max(p0, per / cap)
            if N is None:
                N = max(int(ideal), 3)
            else:
                while N > ideal and N % 2 == 0 and N // 2 >= 3:
                    N //= 2
                while N * 2 <= ideal:
                    N *= 2
            Ns[k] = N
        # segments of equal column count
        segs = []
        for k in range(k_lo, k_hi):
            if segs and segs[-1][2] == Ns[k]:
                segs[-1][1] = k + 1
            else:
                segs.append([k, k + 1, Ns[k]])
        seg_levels = []
        for ka, kb, N in segs:
            ga, gb = ka * R, kb * R
            diamond = not (pattern == "VERTICAL" or not both)
            if not diamond:
                cells = [(i, k) for k in range(ka, kb) for i in range(N)]
            else:
                # diamonds: bottom vertex at (x, m) (columns, ring rows),
                # x = d / 2; d has the parity of m
                cells = [(m, d) for m in range(ka - 2, kb + 1)
                         for d in range(m % 2, 2 * N, 2)]
            lev = {}
            for c in cells:
                f, zc = _centre(c, N, diamond, z0, H)
                zc = min(max(zc, zg[ga]), zg[gb])
                lev[c] = level_of(ti, f, zc)
            seg_levels.append((ka, kb, N, diamond, lev))
        # 2:1 inside each segment and across the rows where the column
        # count changes (cells touching the shared row, overlapping around)
        changed = True
        while changed:
            changed = False
            for ka, kb, N, diamond, lev in seg_levels:
                before = dict(lev)
                balance(lev, lambda c, N=N, diamond=diamond: _neighbours(c, N, diamond))
                changed |= before != lev
            for (ka, kb, N, dA, A), (kb2, _, N2, dB, B) in zip(seg_levels, seg_levels[1:]):
                top = [(c, _extent(c, N, dA)) for c in A if _extent(c, N, dA)[3] >= kb]
                bot = [(c, _extent(c, N2, dB)) for c in B if _extent(c, N2, dB)[2] <= kb2]
                for ca, ea in top:
                    for cb, eb in bot:
                        if _overlap(ea, eb):
                            if A[ca] < B[cb] - 1:
                                A[ca] = B[cb] - 1
                                changed = True
                            elif B[cb] < A[ca] - 1:
                                B[cb] = A[ca] - 1
                                changed = True
        for ka, kb, N, diamond, lev in seg_levels:
            for c, l in lev.items():
                _emit_cell(c, l, N, ti, ka * R, kb * R, R, Lg, Lc, both, pattern, strand, line,
                           closed, zg, hf, H)
        # rows with full rings
        if rings_on:
            for k in range(k_lo, k_hi + 1):
                if k == k_lo or k == k_hi or (every > 0 and k % every == 0):
                    want.setdefault((ti, k * R), []).append((0.0, 1.0))

    # split strands at nodes lying on them (a fine cell's corner on a
    # coarse cell's side): every line ends on a node
    by_row = {}
    for k in nodes:
        by_row.setdefault((k[0], k[1]), set()).add(k[2])
    out = set()
    for a, c in strands:
        ti, g0, f0 = nodes[a]
        _, g1, f1 = nodes[c]
        df = ((f1 - f0 + 0.5) % 1.0) - 0.5
        prev = a
        for g in range(g0 + 1, g1):
            fk = fkey(f0 + df * (g - g0) / (g1 - g0))
            if fk in by_row.get((ti, g), ()):
                cur = (ti, g, fk)
                out.add((prev, cur))
                prev = cur
        out.add((prev, c))
    strands = out

    # needed nodes: lower ends of strands and ends of wanted lines
    needed = set(a for a, _ in strands)
    for (ti, g), iv in want.items():
        for a, b in iv:
            for f in (a, b):
                k = (ti, g, fkey(f))
                if k in nodes:
                    needed.add(k)

    # ---- printing
    b = Builder({"width": w, "height": w, "speed": s["speed_ring"],
                 "travel_speed": s["travel_speed"], "zhop": max(s.get("zhop", 0.0), 0.4),
                 "hop_min": s.get("hop_min", 2.0)})
    top = [mesh.lo[2]]
    if base_zs:
        _print_base(b, mesh, s, base_zs, close_gaps, top)
    off = max(len(base_zs) - 1, 0)
    layer = [off]
    layer_z = list(base_zs[:-1])
    E = set()            # nodes that stand
    for k, (ti, g, f) in nodes.items():
        if g == 0:
            E.add(k)
    if solid is not None or resting is not None:
        # nodes on a shell area's walls or lying on its top stand
        for (ti, g), keys in by_row.items():
            ks = sorted(keys)
            if not ks:
                continue
            P = xy(ti, g, np.array(ks) / Q)
            on = np.zeros(len(ks), bool)
            if solid is not None:
                on |= solid(P, zg[g])
            if resting is not None:
                on |= resting(P, zg[g])
            for fk_, o in zip(ks, on):
                if o:
                    E.add((ti, g, fk_))
    count = {"strands": 0, "lines": 0, "layers": 0, "dropped": 0}

    def hop_to(p):
        p = np.asarray(p, float)
        if b.last is None:
            b.travel_to(p)
            return
        flat = float(np.hypot(*(b.last[:2] - p[:2])))
        if flat <= 0.3 and abs(b.last[2] - p[2]) <= 1.5 * max(lh, 0.3):
            if abs(b.last[2] - p[2]) > 1e-6 or flat > 1e-6:
                b.travel_to(p, hop=0.0)         # the next layer, right above
            return
        b.travel_to(p, hop=max(b.d["zhop"], top[0] + b.d["zhop"] - p[2]))

    by_upper = {}
    for a, c in strands:
        by_upper.setdefault(c[1], []).append((a, c))

    def blocked_strand(a, c):
        if blocked is None:
            return False
        ti, ga, fa = nodes[a]
        _, gc, fc = nodes[c]
        dz = zg[gc] - zg[ga]
        return bool(blocked(xy(ti, ga, np.array([fa])), zg[ga], dz)[0]
                    or blocked(xy(ti, gc, np.array([fc])), zg[gc], dz)[0])

    def print_strands(g):
        todo = [(a, c) for a, c in by_upper.get(g, []) if not blocked_strand(a, c)]
        if not todo:
            return
        ups, downs = {}, {}
        for a, c in todo:
            ti, _, fa = nodes[a]
            _, _, fc = nodes[c]
            df = ((fc - fa + 0.5) % 1.0) - 0.5
            if df >= -1e-9:
                ups.setdefault(a, []).append(c)
            else:
                downs.setdefault(c, []).append(a)
        used = set()
        starts = sorted(ups, key=lambda k: (k[0], k[2]))

        def p3(k, dz=0.0):
            ti_, g_, f_ = nodes[k]
            p = xy(ti_, g_, np.array([f_]))[0]
            return [p[0], p[1], zg[g_] + dz]

        for st in starts:
            for c0 in ups[st]:
                if (st, c0) in used or st not in E:
                    continue
                ti = st[0]
                pts, pauses = [], []
                lo, hi = st, c0
                hop_to(np.array(p3(lo)))
                while True:
                    used.add((lo, hi))
                    if foot_knot > 0:
                        f_ = nodes[lo][2]
                        tg = tracks[ti]["rows"][lo[1]].tangent(np.array([f_]))[0]
                        q = np.array(p3(lo)[:2]) + tg * foot_knot
                        pts.append([q[0], q[1], zg[lo[1]]])
                        pauses.append(0.0)
                    pa = p3(hi, sag)
                    pts.append(pa)
                    pauses.append(dwell)
                    if knot > 0:
                        f_ = nodes[hi][2]
                        tg = tracks[ti]["rows"][hi[1]].tangent(np.array([f_]))[0]
                        pts.append([pa[0] + tg[0] * knot, pa[1] + tg[1] * knot, pa[2]])
                        pauses.append(0.0)
                    E.add(hi)
                    count["strands"] += 1
                    # down to a standing foot, then up again from there
                    nxt = next((q_ for q_ in downs.get(hi, [])
                                if (q_, hi) not in used and q_ in E), None)
                    if nxt is None:
                        break
                    used.add((nxt, hi))
                    pts.append(p3(nxt))
                    pauses.append(foot_dwell)
                    count["strands"] += 1
                    cont = [u_ for u_ in ups.get(nxt, []) if (nxt, u_) not in used]
                    if not cont:
                        break
                    lo, hi = nxt, cont[0]
                if pts:
                    wf._emit_struts(b, pts, pauses, s, w)
                    top[0] = max(top[0], float(np.max(np.asarray(pts)[:, 2])))
        # strands left over whose top stands on nothing yet (a node only a
        # 'down' strand reaches, at a transition): printed upwards from
        # their standing foot
        for c, los in downs.items():
            for a in los:
                if (a, c) in used or a not in E or c in E:
                    continue
                ti = a[0]
                pa = xy(ti, a[1], np.array([nodes[a][2]]))[0]
                pc = xy(ti, c[1], np.array([nodes[c][2]]))[0]
                hop_to(np.array([pa[0], pa[1], zg[a[1]]]))
                wf._emit_struts(b, [[pc[0], pc[1], zg[c[1]] + sag]], [dwell], s, w)
                top[0] = max(top[0], zg[c[1]] + sag)
                used.add((a, c))
                E.add(c)
                count["strands"] += 1
        # down strands left over: both ends stand
        for c, los in downs.items():
            for a in los:
                if (a, c) in used or c not in E or a not in E:
                    continue
                ti = c[0]
                pc = xy(ti, c[1], np.array([nodes[c][2]]))[0]
                pa = xy(ti, a[1], np.array([nodes[a][2]]))[0]
                hop_to(np.array([pc[0], pc[1], zg[c[1]] + sag]))
                wf._emit_struts(b, [[pa[0], pa[1], zg[a[1]]]], [foot_dwell], s, w)
                count["strands"] += 1
        for a, c in todo:
            if (a, c) not in used and not (c in downs and a in downs.get(c, [])):
                count["dropped"] += 1

    def print_arc(ti, g, fa, fb, z, width, height, feature=F["RING"], whole=False):
        lp = tracks[ti]["rows"][g] if g is not None else loop_at(ti, z)
        if whole:
            P = lp.p
        else:
            P = lp.arc(fa, fb)
        if len(P) < 2:
            return False
        keep = np.ones(len(P), bool) if cut is None else ~cut(P, z)
        pieces = []
        if keep.all():
            pieces = [P]
        else:
            dd = np.diff(np.concatenate([[0], keep.astype(np.int8), [0]]))
            for a_, e_ in zip(np.nonzero(dd == 1)[0], np.nonzero(dd == -1)[0]):
                if e_ - a_ >= 2:
                    pieces.append(P[a_:e_])
            whole = False
        first = g == 0
        sp = s["speed_first"] if first else s["speed_ring"]
        for Pc in pieces:
            P3 = np.column_stack([Pc, np.full(len(Pc), z)])
            hop_to(P3[0])
            b.run(P3, feature, speed=sp, width=width, height=height, closed=whole,
                  flow=s.get("ring_flow", 1.0), connect="print")
        top[0] = max(top[0], z)
        return bool(pieces)

    last_runs = {}       # ti -> [(z, intervals)] of recent lines / layers

    def record(ti, z, iv):
        h = last_runs.setdefault(ti, [])
        h.append((z, iv))
        if len(h) > 64:
            del h[:32]

    def print_lines(g):
        for ti in range(len(tracks)):
            keys = sorted(by_row.get((ti, g), ()))
            if g not in tracks[ti]["rows"] or len(keys) < 2:
                continue
            iv = _union(want.get((ti, g), []))
            fs = np.array(keys) / Q
            n = len(fs)
            nxt = np.roll(np.arange(n), -1)
            seg_len = (fs[nxt] - fs) % 1.0
            seg_len[seg_len < 1e-9] = 1.0
            mid = (fs + 0.5 * seg_len) % 1.0
            wanted = np.array([any(a - 1e-9 <= m_ <= b_ + 1e-9 for a, b_ in iv) for m_ in mid]) \
                if iv else np.zeros(n, bool)
            ex = np.array([(ti, g, k) in E for k in keys])
            # a needed node that stands on nothing: a line to its standing
            # neighbours on both sides
            for i in range(n):
                k = (ti, g, keys[i])
                if ex[i] or k not in needed:
                    continue
                lft = next((j for j in ((i - q) % n for q in range(1, n)) if ex[j]), None)
                rgt = next((j for j in ((i + q) % n for q in range(1, n)) if ex[j]), None)
                if lft is None or rgt is None:
                    continue
                j = lft
                while j != i:
                    wanted[j] = True
                    j = (j + 1) % n
                j = i
                while j != rgt:
                    wanted[j] = True
                    j = (j + 1) % n
            if not wanted.any() or not ex.any():
                continue
            runs_done = []
            if wanted.all():
                i0 = int(np.argmax(ex))
                ok = print_arc(ti, g, fs[i0], fs[i0] + 1.0, zg[g],
                               lw if g == 0 else w, s["first_layer_height"] if g == 0 else w,
                               whole=True)
                if ok:
                    for kk in keys:
                        E.add((ti, g, kk))
                    runs_done.append((0.0, 1.0))
                    count["lines"] += 1
            else:
                i0 = int(np.argmin(wanted))
                order = [(i0 + q) % n for q in range(n)]
                q = 0
                while q < n:
                    i = order[q]
                    if not wanted[i]:
                        q += 1
                        continue
                    r0 = q
                    while q < n and wanted[order[q]]:
                        q += 1
                    seg_ids = order[r0:q]
                    nds = seg_ids + [(seg_ids[-1] + 1) % n]
                    # trim to standing ends: no line ends in the air
                    a_ = 0
                    while a_ < len(nds) and not ex[nds[a_]]:
                        a_ += 1
                    e_ = len(nds) - 1
                    while e_ > a_ and not ex[nds[e_]]:
                        e_ -= 1
                    if e_ <= a_:
                        continue
                    fa = fs[nds[a_]]
                    fb = fa + sum(seg_len[j] for j in nds[a_:e_])
                    if print_arc(ti, g, fa, fb, zg[g], lw if g == 0 else w,
                                 s["first_layer_height"] if g == 0 else w):
                        for j in nds[a_:e_ + 1]:
                            E.add((ti, g, keys[j]))
                            ex[j] = True
                        runs_done += _norm(fa, fb)
                        count["lines"] += 1
            if runs_done:
                record(ti, zg[g], _union(runs_done))

    # closed layers: per track, the heights and intervals
    clayers = {}
    for ti, kind, za, zb, fc, hw in closed:
        nz = int(math.floor((zb - za) / lh + 1e-6))
        for q in range(1, nz + 1):
            z = za + q * lh
            if kind == "sq":
                iv = _norm(fc - hw, fc + hw)
            else:
                zm = 0.5 * (za + zb)
                h_ = hw * max(1.0 - abs(z - zm) / max(zm - za, 1e-9), 0.0)
                if h_ <= 1e-6:
                    continue
                iv = _norm(fc - h_, fc + h_)
            clayers.setdefault(round(z, 4), {}).setdefault(ti, []).extend(iv)
    cz = sorted(clayers)
    ci = 0

    def print_layers_upto(zmax):
        nonlocal ci
        while ci < len(cz) and cz[ci] <= zmax + 1e-6:
            z = cz[ci]
            ci += 1
            nb0 = len(b.blocks)
            for ti, iv in clayers[z].items():
                iv = _union(iv)
                lp = loop_at(ti, z)
                dd = 0.5 * w / max(lp.per, 1e-9)
                # what lies right under this layer (within 1.5 layers)
                sup = [iv_ for z_, ivs in last_runs.get(ti, []) if z - 1.5 * lh - 1e-6 <= z_ < z
                       for iv_ in ivs]
                # standing nodes just below seed the growth (a diamond's
                # bottom vertex)
                gb_ = int(np.floor((z - z0) / hf + 1e-6))
                seeds = [kk / Q for kk in by_row.get((ti, gb_), ()) if (ti, gb_, kk) in E]
                sup = sup + [(f_, f_) for f_ in seeds]
                if solid is not None or resting is not None:
                    # a shell area under or beside the layer carries it
                    on = np.zeros(len(lp.p), bool)
                    if solid is not None:
                        on |= solid(lp.p, z)
                    if resting is not None:
                        on |= resting(lp.p, z)
                    fr = lp.cum[:-1] / max(lp.per, 1e-9)
                    sup += [(f_, f_) for f_ in fr[on]]
                sup = _union(sup)
                ok = _intersect(iv, _dilate(sup, dd)) if sup else []
                done = []
                for a, c in ok:
                    if print_arc(ti, None, a, c, z, lw, lh):
                        done.append((a, c))
                        count["layers"] += 1
                if done:
                    record(ti, z, _union(done))
                    # nodes on the closed top stand
                    gt = int(round((z - z0) / hf))
                    if abs(zg[min(max(gt, 0), G)] - z) < 0.6 * lh:
                        for kk in by_row.get((ti, gt), ()):
                            f_ = kk / Q
                            if any(a - 1e-6 <= f_ <= c + 1e-6 for a, c in done):
                                E.add((ti, gt, kk))
            if len(b.blocks) > nb0:
                layer_z.append(z)
                layer[0] += 1
                b.layer = layer[0]

    b.layer = layer[0]
    for g in range(G + 1):
        if progress:
            progress(0.2 + 0.8 * g / max(G, 1), "Wire density")
        print_layers_upto(zg[g])
        nb0 = len(b.blocks)
        if g > 0:
            print_strands(g)
        print_lines(g)
        if len(b.blocks) > nb0:
            layer_z.append(zg[g])
            layer[0] += 1
            b.layer = layer[0]
    if count["dropped"]:
        warnings.append(f"{count['dropped']} strand(s) had nothing to stand on: left out")
    tp = b.build({"mode": "WIRE_RINGS", "warnings": warnings, "layer_z": layer_z})
    mode = "spacing and height" if both else "spacing only"
    wf._wire_status(tp, s, f"Wire density ({mode}): {Lg} step(s){' + closed' if close else ''}, "
                           f"{count['strands']} strands, {count['lines']} lines, "
                           f"{count['layers']} closed layer lines; base spacing {p0:.1f} mm",
                    tol=0.2 + sag)
    return tp


def _centre(c, N, diamond, z0, H):
    """A base cell's centre: (fraction, height)."""
    if diamond:
        m, d = c
        return (d / 2.0) / N, z0 + (m + 1) * H
    i, k = c
    return (i + 0.5) / N, z0 + (k + 0.5) * H


def _neighbours(c, N, diamond):
    if diamond:
        m, d = c
        return [(m - 1, (d + 1) % (2 * N)), (m + 1, (d + 1) % (2 * N)),
                (m + 1, (d - 1) % (2 * N)), (m - 1, (d - 1) % (2 * N))]
    i, k = c
    return [((i - 1) % N, k), ((i + 1) % N, k), (i, k - 1), (i, k + 1)]


def _extent(c, N, diamond):
    """(fraction from, fraction to, row from, row to) of a base cell (ring
    rows)."""
    if diamond:
        m, d = c
        x = d / 2.0
        return ((x - 0.5) / N, (x + 0.5) / N, m, m + 2)
    i, k = c
    return (i / N, (i + 1) / N, k, k + 1)


def _overlap(ea, eb):
    for sh in (-1.0, 0.0, 1.0):
        if min(ea[1], eb[1] + sh) - max(ea[0], eb[0] + sh) > 1e-9:
            return True
    return False


def _emit_cell(c, l, N, ti, ga, gb, R, Lg, Lc, both, pattern, strand, line, closed, zg, hf, H):
    """The strands and lines of one base cell at level l."""
    in_rows = lambda g: ga <= g <= gb       # noqa: E731
    if pattern == "VERTICAL" or not both:
        i, k = c
        if l > Lg:                                  # closed
            g0, g1 = k * R, (k + 1) * R
            fa, fb = i / N, (i + 1) / N
            closed.append((ti, "sq", zg[g0], zg[g1], 0.5 * (fa + fb), 0.5 * (fb - fa)))
            line(ti, g0, fa, fb)                    # it starts on a line
            strand_nodes = [(g1, fa), (g1, fb)]
            for g_, f_ in strand_nodes:
                line(ti, g_, f_, f_)
            return
        n = 2 ** l
        wf_ = 1.0 / (N * n)
        if both:
            s_ = R // n
            for a in range(n):
                for bb in range(n):
                    x0 = i / N + a * wf_
                    r0 = k * R + bb * s_
                    _leaf_vertical(ti, x0, r0, wf_, s_, l, strand, line, in_rows)
        else:
            for a in range(n):
                x0 = i / N + a * wf_
                _leaf_vertical(ti, x0, k, wf_, 1, l, strand, line, in_rows)
        return
    # diamonds (zig-zag, spacing and height)
    m, d = c
    x = d / 2.0
    if l > Lg:
        za, zb = zg[0] + m * H, zg[0] + (m + 2) * H
        g_b, g_t = m * R, (m + 2) * R
        if g_b < ga or g_t > gb:
            # cut by the segment: close what is inside
            za, zb = max(za, zg[ga]), min(zb, zg[gb])
        closed.append((ti, "dm", za, zb, x / N, 0.5 / N))
        return
    n = 2 ** l
    u = np.array([0.5, 1.0]) / n
    v = np.array([-0.5, 1.0]) / n
    B0 = np.array([x, float(m)])
    for a in range(n):
        for bb in range(n):
            Bp = B0 + a * u + bb * v
            Rp, Tp, Lp = Bp + u, Bp + u + v, Bp + v
            pts = {}
            for nm, P in (("B", Bp), ("R", Rp), ("T", Tp), ("L", Lp)):
                g = int(round(P[1] * R))
                pts[nm] = (g, P[0] / N)
            for p_, q_ in (("B", "R"), ("B", "L"), ("L", "T"), ("R", "T")):
                g0, f0 = pts[p_]
                g1, f1 = pts[q_]
                if in_rows(g0) and in_rows(g1):
                    strand(ti, g0, f0, g1, f1)
            if l >= 1:
                gL, fL = pts["L"]
                gR, fR = pts["R"]
                if in_rows(gL):
                    line(ti, gL, fL, fR)


def _leaf_vertical(ti, x0, r0, wf_, s_, l, strand, line, in_rows):
    """One square cell: an upright strut on its left side, a diagonal down
    to its bottom right corner; dense cells (l >= 1) print their top and
    bottom lines."""
    g0, g1 = r0, r0 + s_
    if not (in_rows(g0) and in_rows(g1)):
        return
    strand(ti, g0, x0, g1, x0)
    strand(ti, g1, x0, g0, x0 + wf_)
    if l >= 1:
        line(ti, g0, x0, x0 + wf_)
        line(ti, g1, x0, x0 + wf_)


def _print_base(b, mesh, s, base_zs, close_gaps, top):
    """The solid base under a ring print (as rings_path prints it)."""
    from .slicer import zigzag_chains
    for bi, zb in enumerate(base_zs):
        b.layer = bi
        first = bi == 0
        hh = s["first_layer_height"] if first else float(s.get("layer_height", 0.2))
        lw = float(s["line_width"])
        zc = min(max(zb - 0.05, mesh.lo[2] + 1e-4), mesh.hi[2] - 1e-4)
        loops, _ = mesh.slice_closed(zc, close_gaps)
        loops = [lp for lp in loops if abs(pg.signed_area(lp)) >= (2 * lw) ** 2]
        for lp in loops:
            b.run(np.column_stack([lp, np.full(len(lp), zb)]), F["OUTER"],
                  speed=s["speed_first"] if first else s["speed_ring"],
                  width=lw, height=hh, closed=True)
        inner = []
        for o, hs in pg.nest(loops):
            inner += pg.offset_island(o, list(hs), lw * 0.9)
        angle = 45.0 + (90.0 if bi % 2 else 0.0)
        segs = [np.vstack([a, c]) for row in pg.scanlines(inner, angle, lw) for a, c in row]
        for chain in zigzag_chains(segs, angle, lw):
            P = np.vstack(chain)
            b.run(np.column_stack([P, np.full(len(P), zb)]), F["BOTTOM"],
                  speed=s["speed_first"] if first else s["speed_ring"], width=lw, height=hh)
        top[0] = max(top[0], zb)
