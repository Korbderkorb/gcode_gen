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


def _divisors(N):
    return [d for d in range(1, N + 1) if N % d == 0 and N // d >= 3]


def grid_path(mesh, s, density=None, progress=None, blocked=None, cut=None, solid=None,
              resting=None):
    """The ring wireframe on the grid (every pattern, with or without a
    density). density(xy, z) -> 0..1 or None (the base pattern only)."""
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
    tw_ = float(s.get("strut_twist", 0.0))
    pattern = s.get("wire_pattern") or ("DIAMOND" if (tw_ and s.get("twist_alternate")) else
                                        "TWISTED" if tw_ else "VERTICAL")
    if pattern not in ("VERTICAL", "ZIGZAG", "TWISTED", "DIAMOND"):
        pattern = "VERTICAL"
    lean = float(s.get("strut_twist", 0.0)) if pattern in ("TWISTED", "DIAMOND") else 0.0
    if pattern == "DIAMOND" and abs(lean) < 1e-6:
        lean = 3.0
    min_sp = max(float(s.get("strut_spacing", 0.0)), 0.0)
    every = max(int(s.get("ring_every", 1)), 0)
    rings_on = bool(s.get("wire_rings", True))
    dens_on = density is not None
    close = bool(s.get("wire_density_close", True)) and dens_on
    both = s.get("wire_density_mode", "BOTH") != "SPACING" or not dens_on
    L = int(min(max(int(s.get("wire_density_steps", 2)), 1), 3)) if dens_on else 0
    count_mode = s.get("strut_layout", "SPACING") == "COUNT"
    n_count = int(max(s.get("strut_count", 0), 0))
    tight = s.get("strut_tight", "MERGE")
    if tight not in ("MERGE", "SHORTER", "KEEP"):
        tight = "MERGE"
    close_gaps = float(s.get("close_gaps", 2.0))
    warnings = []
    diamond = pattern == "ZIGZAG" and both          # diamond cells (else square)

    def need(dz):
        return slope * (dz + sag) * 1.05 + r_tip + knot

    k_pat = 2.0 if pattern == "ZIGZAG" else 1.0

    def p_need(dz, lean_mm):
        """The narrowest printable cell dz tall (its struts lean lean_mm)."""
        return k_pat * need(dz) + abs(lean_mm)

    # the base pitch: a down strand of the base pattern is printable
    p0 = max(p_need(H, lean), 2.0 * w, min_sp)
    if both and not count_mode:
        # every halving keeps the strut angles, but the tip's radius does
        # not halve: widen the base so the finest step is printable too
        p0 = max([p0] + [2 ** l * p_need(H / 2 ** l, lean / 2 ** l) for l in range(1, L + 1)])
    if count_mode:
        Lg = L                                  # capped per band below
    else:
        # the levels the hot end can print (a fine cell's down strand)
        L_ok = 0
        for l in range(1, L + 1):
            dz = H / 2 ** l if both else H
            if p0 / 2 ** l >= p_need(dz, lean * dz / H) - 1e-9:
                L_ok = l
        if L_ok < L:
            if both:
                warnings.append(f"Wire Density: {L - L_ok} step(s) are too fine for the hot "
                                f"end's tip: {L_ok} used")
            else:
                warnings.append(f"Wire Density (spacing only): struts {p0 / 2 ** L:.1f} mm apart "
                                f"would be too steep to print; {L_ok} step(s) used. Raise Strut "
                                f"Spacing for more")
        Lg = L_ok                               # strut levels 0..Lg
    Lc = Lg + 1 if close else Lg                # closed level (if on)
    R = 2 ** Lg if both else 1                  # grid rows per ring height

    base_zs = wf.base_heights(mesh, s)
    z0 = base_zs[-1] if base_zs else mesh.lo[2] + s["first_layer_height"]
    n_co = int(np.floor((mesh.hi[2] - z0) / H + 1e-6))
    if n_co < 1:
        raise ValueError("Wire Rings needs at least two ring heights: lower the ring height.")
    spacing0 = max(min(0.6, H / R / 3), 0.25)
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
                        hit.append(_Loop(pg.resample(lp, spacing0, corner_deg=30.0)))
            cache[key] = hit
        return hit

    def make_tracks(zg, frac=0.15):
        tracks, alive = [], []
        for g in range(len(zg)):
            if progress:
                progress(frac * g / max(len(zg) - 1, 1), "Wire grid")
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
        return tracks

    def subdivide(zr):
        return np.concatenate([np.linspace(zr[k], zr[k + 1], R + 1)[:-1]
                               for k in range(len(zr) - 1)] + [zr[-1:]])

    def counts(tracks):
        """Fixed count: the struts of each track (the count on the widest
        loop of the model, the others by their circumference)."""
        pmax = [max(lp.per for lp in tr["rows"].values()) for tr in tracks]
        top = max(pmax) if pmax else 1.0
        n0 = n_count if n_count > 0 else max(int(top / p0), 3)
        return [max(int(round(n0 * p / top)), 3) for p in pmax], pmax, n0

    zr = z0 + np.arange(n_co + 1) * H           # ring heights
    zg = subdivide(zr)
    tracks = make_tracks(zg)
    if count_mode and tight == "SHORTER":
        # shorter rings where the struts get close: every ring as tall as
        # its spacing lets the hot end print (down to dz_min)
        Ntr, pmax, _ = counts(tracks)
        dz_min = max(1.5 * w, 3 * lh, 0.5)
        zs = np.linspace(zr[0], mesh.hi[2], 200)
        req = np.full(len(zs), H)
        for ti, tr in enumerate(tracks):
            gs = sorted(tr["rows"])
            zz = np.array([zg[g] for g in gs])
            pp = np.array([tr["rows"][g].per for g in gs])
            inside = (zs >= zz[0] - 1e-6) & (zs <= zz[-1] + 1e-6)
            pitch = np.interp(zs, zz, pp) / Ntr[ti]
            avail = 0.97 * (pitch - abs(lean) * pitch * Ntr[ti] / max(pmax[ti], 1e-9))
            dz = (avail / k_pat - r_tip - knot) / (1.05 * slope) - sag
            req = np.where(inside, np.minimum(req, np.clip(dz, dz_min, H)), req)
        zl = [zr[0]]
        while True:
            dz = H
            for _ in range(4):
                m_ = (zs >= zl[-1] - 1e-6) & (zs <= zl[-1] + dz + 1e-6)
                dz = float(min(req[m_].min() if m_.any() else H, H))
            if zl[-1] + dz > mesh.hi[2] + 1e-6:
                break
            zl.append(zl[-1] + dz)
        if len(zl) >= 2 and (len(zl) != len(zr) or not np.allclose(zl, zr)):
            zr = np.array(zl)
            n_co = len(zr) - 1
            zg = subdivide(zr)
            tracks = make_tracks(zg)
    G = n_co * R

    def g_floor(z):
        return int(np.clip(np.searchsorted(zg, z + 1e-6, side="right") - 1, 0, G))

    def zr_at(x):
        """Height at a ring coordinate (k + fraction)."""
        return float(np.interp(x, np.arange(n_co + 1), zr))

    # ---- columns and the lean (an offset of the grid per row: Twisted
    # turns, Diamonds swing back and forth), per track
    if count_mode:
        Ntr, pmax, n0 = counts(tracks)
    offs = []            # per track: {g: fraction offset}
    track_N = []         # per track: {k: columns} of its base rows
    mirror = []          # per track: {k: (row mirrored, seam column or None)}
    caps = []            # per track: {k: densest printable level}
    tight_bands = [0]
    merged = [0]
    pitches = []
    for ti, tr in enumerate(tracks):
        rows = tr["rows"]
        g_lo, g_hi = min(rows), max(rows)
        k_lo = int(math.ceil(g_lo / R))
        k_hi = int(g_hi // R)

        def per_k(k):
            ga, gb = k * R, min((k + 1) * R, g_hi)
            return min(rows[ga].per, rows[gb].per) if ga in rows and gb in rows else \
                rows[min(rows, key=lambda q: abs(q - ga))].per
        # lean per ring as a fraction of the loop
        phi = {}
        for k in range(k_lo, k_hi + 1):
            if count_mode:
                phi[k] = lean / max(pmax[ti], 1e-9)
            else:
                g_ = min(max(k * R, g_lo), g_hi)
                phi[k] = lean / max(rows[g_].per, 1e-9)
        ok_ = {}
        acc = 0.0
        for k in range(k_lo, k_hi + 1):
            if pattern == "TWISTED":
                ok_[k] = acc
                acc += phi[k]
            elif pattern == "DIAMOND":
                ok_[k] = phi[k] if k % 2 else 0.0
            else:
                ok_[k] = 0.0
        off = {}
        for g in rows:
            k = g // R
            t = (g - k * R) / R
            a = ok_.get(k, 0.0)
            c = ok_.get(k + 1, a)
            off[g] = a + (c - a) * t
        offs.append(off)
        # columns per band
        Ns, mir, cp = {}, {}, {}
        N = None
        for k in range(k_lo, k_hi):
            per = per_k(k)
            dz_k = zr[k + 1] - zr[k]
            if count_mode:
                Nt = Ntr[ti]
                lean_mm = abs(lean) * per / max(pmax[ti], 1e-9)
                ch = None
                for d in ([1] if tight == "KEEP" else (_divisors(Nt) or [1])):
                    if per / (Nt // d) >= p_need(dz_k, lean_mm) - 1e-6:
                        ch = d
                        break
                if ch is None:
                    tight_bands[0] += 1
                    ch = 1 if tight == "KEEP" else (_divisors(Nt) or [1])[-1]
                elif ch > 1:
                    merged[0] += 1
                N = Nt // ch
            else:
                ideal = per / max(p0, per / cap)
                if N is None:
                    N = max(int(ideal), 3)
                else:
                    while N > ideal and N % 2 == 0 and N // 2 >= 3:
                        N //= 2
                    while N * 2 <= ideal:
                        N *= 2
            Ns[k] = N
            pitch = per / N
            pitches.append(pitch)
            # the row's lean (mm) and direction: a row leaning back is
            # mirrored (its diagonals run the other way)
            lean_mm = (ok_.get(k + 1, 0.0) - ok_.get(k, 0.0)) * per
            row_mir = lean_mm < -1e-9
            seam = None
            if not diamond and abs(lean_mm) < 0.95 * need(dz_k):
                # the struts stand (nearly) upright: a closed ring of them
                # cannot be printed without landing next to the first one,
                # so one cell per row runs its diagonal the other way,
                # never twice in the same place
                seam = int(((k * 0.6180339887) % 1.0) * N) % N
            mir[k] = (row_mir, seam)
            # the densest level the hot end can print here
            lev = 0
            for l in range(1, Lg + 1):
                dz = dz_k / 2 ** l if both else dz_k
                if pitch / 2 ** l >= p_need(dz, lean_mm / 2 ** l if both else lean_mm) - 1e-6:
                    lev = l
            cp[k] = lev
        track_N.append(Ns)
        mirror.append(mir)
        caps.append(cp)
    if tight_bands[0]:
        warnings.append(f"Fixed Count: {tight_bands[0]} ring band(s) too tight for the hot end"
                        + (" (kept anyway: check the collisions)" if tight == "KEEP" else
                           ": fewer struts there"))

    def xy(ti, g, f):
        return tracks[ti]["rows"][g].at(np.asarray(f, float) + offs[ti].get(g, 0.0))

    def off_at(ti, z):
        off = offs[ti]
        gs = sorted(off)
        return float(np.interp(z, [zg[g] for g in gs], [off[g] for g in gs]))

    def loop_at(ti, z):
        """The track's loop at any height (closed layers, cell centres)."""
        rows = tracks[ti]["rows"]
        g = int(np.clip(g_floor(z), min(rows), max(rows)))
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

    # ---- the graph
    nodes = {}           # key -> (ti, g, f)
    strands = {}         # (lower key, upper key) -> 'u' (printed up) / 'd' (down)
    want = {}            # (ti, g) -> list of fraction intervals wanted as lines
    closed = []          # (ti, kind, z_lo, z_hi, f_centre, half width (fraction))

    def node(ti, g, f):
        k = (ti, g, fkey(f))
        if k not in nodes:
            nodes[k] = (ti, g, f % 1.0)
        return k

    def strand(ti, g0, f0, g1, f1):
        """A strand printed from (g0, f0) to (g1, f1): up or down."""
        if g0 == g1 or min(g0, g1) < 0 or max(g0, g1) > G:
            return
        kind = "u" if g0 < g1 else "d"
        if g0 > g1:
            g0, f0, g1, f1 = g1, f1, g0, f0
        e = (node(ti, g0, f0), node(ti, g1, f1))
        if strands.get(e) != "u":
            strands[e] = kind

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
        if not dens_on:
            return 0
        lp = loop_at(ti, z)
        d = float(density(lp.at(np.array([f + off_at(ti, z)])), z)[0])
        return int(min(max(round(d * Lc), 0), Lc))

    for ti, tr in enumerate(tracks):
        rows = tr["rows"]
        Ns = track_N[ti]
        if not Ns:
            continue
        ks = sorted(Ns)
        segs = []
        for k in ks:
            if segs and segs[-1][2] == Ns[k] and segs[-1][1] == k:
                segs[-1][1] = k + 1
            else:
                segs.append([k, k + 1, Ns[k]])
        seg_levels = []
        for ka, kb, N in segs:
            ga, gb = ka * R, kb * R
            if not diamond:
                cells = [(i, k) for k in range(ka, kb) for i in range(N)]
            else:
                # diamonds: bottom vertex at (x, m) (columns, ring rows),
                # x = d / 2; d has the parity of m
                cells = [(m, d) for m in range(ka - 2, kb + 1)
                         for d in range(m % 2, 2 * N, 2)]
            lev = {}
            for c in cells:
                f, kc = _centre(c, N, diamond)
                zc = min(max(zr_at(kc), zg[ga]), zg[gb])
                lev[c] = level_of(ti, f, zc)
            seg_levels.append((ka, kb, N, lev))
        # 2:1 inside each segment and across the rows where the column
        # count changes (cells touching the shared row, overlapping around)
        changed = True
        while changed:
            changed = False
            for ka, kb, N, lev in seg_levels:
                before = dict(lev)
                balance(lev, lambda c, N=N: _neighbours(c, N, diamond))
                changed |= before != lev
            for (ka, kb, N, A), (kb2, _, N2, B) in zip(seg_levels, seg_levels[1:]):
                top = [(c, _extent(c, N, diamond)) for c in A if _extent(c, N, diamond)[3] >= kb]
                bot = [(c, _extent(c, N2, diamond)) for c in B if _extent(c, N2, diamond)[2] <= kb2]
                for ca, ea in top:
                    for cb, eb in bot:
                        if _overlap(ea, eb):
                            if A[ca] < B[cb] - 1:
                                A[ca] = B[cb] - 1
                                changed = True
                            elif B[cb] < A[ca] - 1:
                                B[cb] = A[ca] - 1
                                changed = True
        for ka, kb, N, lev in seg_levels:
            for c, l in lev.items():
                k_row = c[1] if not diamond else min(max(c[0] + 1, ka), kb - 1)
                cap_ = caps[ti].get(k_row, Lg)
                if l <= Lg and l > cap_:
                    l = cap_
                mir = (False, None)
                if not diamond:
                    rm, seam = mirror[ti].get(c[1], (False, None))
                    mir = rm != (seam == c[0])
                _emit_cell(c, l, N, ti, ka * R, kb * R, R, Lg, both, diamond, mir, strand, line,
                           closed, zg, zr_at)
        # rows with full rings
        if rings_on:
            k_lo, k_hi = ks[0], ks[-1] + 1
            for k in range(k_lo, k_hi + 1):
                if k == k_lo or k == k_hi or (every > 0 and k % every == 0):
                    want.setdefault((ti, k * R), []).append((0.0, 1.0))

    # split strands at nodes lying on them (a fine cell's corner on a
    # coarse cell's side): every line ends on a node
    by_row = {}
    for k in nodes:
        by_row.setdefault((k[0], k[1]), set()).add(k[2])
    out = {}
    for (a, c), kind in strands.items():
        ti, g0, f0 = nodes[a]
        _, g1, f1 = nodes[c]
        df = ((f1 - f0 + 0.5) % 1.0) - 0.5
        prev = a
        for g in range(g0 + 1, g1):
            fk = fkey(f0 + df * (g - g0) / (g1 - g0))
            if fk in by_row.get((ti, g), ()):
                cur = (ti, g, fk)
                if out.get((prev, cur)) != "u":
                    out[(prev, cur)] = kind
                prev = cur
        if out.get((prev, c)) != "u":
            out[(prev, c)] = kind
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
    count = {"strands": 0, "lines": 0, "layers": 0, "dropped": 0, "forced": 0}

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
    for (a, c), kind in strands.items():
        by_upper.setdefault(c[1], []).append((a, c, kind))

    def blocked_strand(a, c):
        if blocked is None:
            return False
        ti, ga, fa = nodes[a]
        _, gc, fc = nodes[c]
        dz = zg[gc] - zg[ga]
        return bool(blocked(xy(ti, ga, np.array([fa])), zg[ga], dz)[0]
                    or blocked(xy(ti, gc, np.array([fc])), zg[gc], dz)[0])

    def p2(k):
        ti_, g_, f_ = nodes[k]
        return xy(ti_, g_, np.array([f_]))[0]

    def p3(k, dz=0.0):
        p = p2(k)
        return [p[0], p[1], zg[k[1]] + dz]

    def print_strands(g):
        """The strands ending at row g, as foot -> apex -> foot chains.
        An upright strand waits for the strands landing at its foot from
        the side it does not lean away from (the hot end would hit it)."""
        todo = [(a, c, kd) for a, c, kd in by_upper.get(g, []) if not blocked_strand(a, c)]
        if not todo:
            return
        ups, downs, land = {}, {}, {}
        for a, c, kd in todo:
            e = (a, c)
            if kd == "u":
                ups.setdefault(a, []).append(e)
            else:
                downs.setdefault(c, []).append(e)
                land.setdefault(a, []).append(e)
        used = set()
        conf = {}

        def conflict(up, dn):
            """Does landing dn at up's foot need the hot end where up stands?"""
            key = (up, dn)
            if key not in conf:
                a, c = up
                ti_, ga, fa = nodes[a]
                tg = tracks[ti_]["rows"][ga].tangent(np.array([fa + offs[ti_].get(ga, 0.0)]))[0]
                pa = p2(a)
                side = float(np.dot(p2(dn[1]) - pa, tg))
                lean_ = float(np.dot(p2(c) - pa, tg))
                dz = zg[c[1]] - zg[ga]
                conf[key] = lean_ * np.sign(side) > -0.95 * need(dz)
            return conf[key]

        def can_up(e, force=False):
            if e in used or e[0] not in E:
                return False
            if force:
                return True
            return not any(conflict(e, d) for d in land.get(e[0], []) if d not in used)

        def can_down(d, force=False):
            if d in used or d[0] not in E or d[1] not in E:
                return False
            if force:
                return True
            return not any(conflict(u, d) for u in ups.get(d[0], []) if u in used)

        def emit(pts, pauses):
            if pts:
                wf._emit_struts(b, pts, pauses, s, w)
                top[0] = max(top[0], float(np.max(np.asarray(pts)[:, 2])))

        def walk(e, force=False):
            ti = e[0][0]
            pts, pauses = [], []
            lo, hi = e
            hop_to(np.array(p3(lo)))
            while True:
                used.add((lo, hi))
                if foot_knot > 0:
                    f_ = nodes[lo][2] + offs[ti].get(lo[1], 0.0)
                    tg = tracks[ti]["rows"][lo[1]].tangent(np.array([f_]))[0]
                    q = np.array(p3(lo)[:2]) + tg * foot_knot
                    pts.append([q[0], q[1], zg[lo[1]]])
                    pauses.append(0.0)
                pa = p3(hi, sag)
                pts.append(pa)
                pauses.append(dwell)
                if knot > 0:
                    f_ = nodes[hi][2] + offs[ti].get(hi[1], 0.0)
                    tg = tracks[ti]["rows"][hi[1]].tangent(np.array([f_]))[0]
                    pts.append([pa[0] + tg[0] * knot, pa[1] + tg[1] * knot, pa[2]])
                    pauses.append(0.0)
                E.add(hi)
                count["strands"] += 1
                # down to a standing foot (one the walk can go on from
                # first), then up again from there
                cands = [d for d in downs.get(hi, []) if can_down(d, force)]
                if not cands:
                    break
                nxt = None
                for d in cands:
                    used.add(d)
                    if any(can_up(u, force) for u in ups.get(d[0], [])):
                        nxt = d
                    used.discard(d)
                    if nxt is not None:
                        break
                d = nxt or cands[0]
                used.add(d)
                pts.append(p3(d[0]))
                pauses.append(foot_dwell)
                count["strands"] += 1
                cont = [u for u in ups.get(d[0], []) if can_up(u, force)]
                if not cont:
                    break
                lo, hi = cont[0]
            emit(pts, pauses)

        feet = sorted(ups, key=lambda k: (k[0], k[2]))
        while True:
            moved = False
            for st in feet:
                for e in ups[st]:
                    if can_up(e):
                        walk(e)
                        moved = True
            if moved:
                continue
            # a down strand both of whose ends stand (the second strand
            # landing at a foot)
            for c in sorted(downs):
                for d in downs[c]:
                    if can_down(d):
                        a = d[0]
                        hop_to(np.array(p3(c, sag)))
                        emit([p3(a)], [foot_dwell])
                        used.add(d)
                        count["strands"] += 1
                        moved = True
                        for u in ups.get(a, []):
                            if can_up(u):
                                walk(u)
            if moved:
                continue
            # a 'down' strand whose top nothing reaches (at a transition):
            # printed upwards from its standing foot
            for c in sorted(downs):
                for d in downs[c]:
                    a = d[0]
                    if d in used or a not in E or c in E:
                        continue
                    hop_to(np.array(p3(a)))
                    emit([p3(c, sag)], [dwell])
                    used.add(d)
                    E.add(c)
                    count["strands"] += 1
                    moved = True
            if moved:
                continue
            # what is left can only be printed next to a strand that
            # already stands: the hot end may touch it
            for st in feet:
                for e in ups[st]:
                    if can_up(e, True):
                        walk(e, True)
                        count["forced"] += 1
                        moved = True
                        break
                if moved:
                    break
            if moved:
                continue
            for c in sorted(downs):
                for d in downs[c]:
                    if can_down(d, True):
                        hop_to(np.array(p3(c, sag)))
                        emit([p3(d[0])], [foot_dwell])
                        used.add(d)
                        count["strands"] += 1
                        count["forced"] += 1
                        moved = True
            if not moved:
                break
        for a, c, kd in todo:
            if (a, c) not in used:
                count["dropped"] += 1

    def print_arc(ti, g, fa, fb, z, width, height, feature=F["RING"], whole=False):
        if g is not None:
            lp, o = tracks[ti]["rows"][g], offs[ti].get(g, 0.0)
        else:
            lp, o = loop_at(ti, z), off_at(ti, z)
        if whole:
            # the whole loop, from the node at fa round to it
            P = lp.arc(fa + o, fa + o + 1.0)[:-1]
        else:
            P = lp.arc(fa + o, fb + o)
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
                o = off_at(ti, z)
                dd = 0.5 * w / max(lp.per, 1e-9)
                # what lies right under this layer (within 1.5 layers)
                sup = [iv_ for z_, ivs in last_runs.get(ti, []) if z - 1.5 * lh - 1e-6 <= z_ < z
                       for iv_ in ivs]
                # standing nodes just below seed the growth (a diamond's
                # bottom vertex)
                gb_ = g_floor(z)
                seeds = [kk / Q for kk in by_row.get((ti, gb_), ()) if (ti, gb_, kk) in E]
                sup = sup + [(f_, f_) for f_ in seeds]
                if solid is not None or resting is not None:
                    # a shell area under or beside the layer carries it
                    on = np.zeros(len(lp.p), bool)
                    if solid is not None:
                        on |= solid(lp.p, z)
                    if resting is not None:
                        on |= resting(lp.p, z)
                    fr = (lp.cum[:-1] / max(lp.per, 1e-9) - o) % 1.0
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
                    gt = int(np.argmin(np.abs(zg - z)))
                    if abs(zg[gt] - z) < 0.6 * lh:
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
            progress(0.2 + 0.8 * g / max(G, 1), "Wire net")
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
    if count["forced"]:
        warnings.append(f"{count['forced']} strand(s) could only be printed next to a strand "
                        f"that already stands (see the collisions)")
    tp = b.build({"mode": "WIRE_RINGS", "warnings": warnings, "layer_z": layer_z})
    if pitches:
        pa, pb = min(pitches), max(pitches)
        sp_txt = f"{pa:.1f} mm" if pb - pa < 0.05 else f"{pa:.1f}-{pb:.1f} mm"
    else:
        sp_txt = "-"
    if count_mode:
        head = f"{max(Ntr) if Ntr else 0} struts around, {sp_txt} apart"
        if merged[0]:
            head += f" (fewer on {merged[0]} tight ring band(s))"
        if tight == "SHORTER" and len(zr) > 1:
            dzs = np.diff(zr)
            head += f", rings {dzs.min():.1f}-{dzs.max():.1f} mm tall" if np.ptp(dzs) > 0.05 \
                else f", rings {H:.1f} mm tall"
    else:
        head = f"struts {sp_txt} apart, rings {H:.1f} mm tall"
    if dens_on:
        mode = "spacing and height" if both else "spacing only"
        head += f"; density ({mode}): {Lg} step(s){' + closed' if close else ''}"
    wf._wire_status(tp, s, f"{head}; {count['strands']} strands, {count['lines']} lines"
                           + (f", {count['layers']} closed layer lines" if close else ""),
                    tol=0.2 + sag)
    return tp


def _centre(c, N, diamond):
    """A base cell's centre: (fraction, ring coordinate)."""
    if diamond:
        m, d = c
        return (d / 2.0) / N, m + 1.0
    i, k = c
    return (i + 0.5) / N, k + 0.5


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


def _emit_cell(c, l, N, ti, ga, gb, R, Lg, both, diamond, mir, strand, line, closed, zg, zr_at):
    """The strands and lines of one base cell at level l (mir: its
    diagonals run the other way)."""
    in_rows = lambda g: ga <= g <= gb       # noqa: E731
    if not diamond:
        i, k = c
        if l > Lg:                                  # closed
            g0, g1 = k * R, (k + 1) * R
            fa, fb = i / N, (i + 1) / N
            closed.append((ti, "sq", zg[g0], zg[g1], 0.5 * (fa + fb), 0.5 * (fb - fa)))
            line(ti, g0, fa, fb)                    # it starts on a line
            for g_, f_ in ((g1, fa), (g1, fb)):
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
                    _leaf_vertical(ti, x0, r0, wf_, s_, l, strand, line, in_rows, mir)
        else:
            for a in range(n):
                x0 = i / N + a * wf_
                _leaf_vertical(ti, x0, k, wf_, 1, l, strand, line, in_rows, mir)
        return
    # diamonds (zig-zag, spacing and height)
    m, d = c
    x = d / 2.0
    if l > Lg:
        za, zb = zr_at(m), zr_at(m + 2)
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
            # up the right-leaning sides, down the left-leaning ones
            for p_, q_ in (("B", "R"), ("L", "B"), ("L", "T"), ("T", "R")):
                g0, f0 = pts[p_]
                g1, f1 = pts[q_]
                if in_rows(g0) and in_rows(g1):
                    strand(ti, g0, f0, g1, f1)
            if l >= 1:
                gL, fL = pts["L"]
                gR, fR = pts["R"]
                if in_rows(gL):
                    line(ti, gL, fL, fR)


def _leaf_vertical(ti, x0, r0, wf_, s_, l, strand, line, in_rows, mir=False):
    """One square cell: an upright strut on its left side, a diagonal down
    to its bottom right corner (mirrored: uprights on both sides, the
    diagonal from the top right down to the bottom left); dense cells
    (l >= 1) print their top and bottom lines."""
    g0, g1 = r0, r0 + s_
    if not (in_rows(g0) and in_rows(g1)):
        return
    strand(ti, g0, x0, g1, x0)
    if mir:
        strand(ti, g0, x0 + wf_, g1, x0 + wf_)
        strand(ti, g1, x0 + wf_, g0, x0)
    else:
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
