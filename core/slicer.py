"""Planar slicing and the path builders: Spiral (vase), Shell, Solid.

Input is a triangle mesh in machine millimetres. Output is a Toolpath.

Slicing a plane through a mesh gives one segment per crossed triangle. The
segments are chained into loops through the mesh EDGES they cross (an
intersection point is identified by the edge it lies on, not by its
coordinates), so chaining is exact and needs no tolerance. Every segment is
oriented by its triangle's normal (material on the left), so overlapping
shells unite and holes stay holes. Chains a broken mesh leaves open are
joined end to start, or closed on themselves, instead of being dropped: a
dropped chain was a missing outline, i.e. a gap in the print.

Walls are iso-lines of a signed distance field of each layer
(polygons.Region), which cannot fold, vanish in places or self-intersect
the way vertex offsets did on dense outlines.

No bpy in here.
"""

import math
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import polygons as pg
from .toolpath import Builder, F

EPS_Z = 1e-5


class TriMesh:
    def __init__(self, verts, tris):
        self.v = np.ascontiguousarray(verts, float).reshape(-1, 3)
        self.t = np.ascontiguousarray(tris, np.int64).reshape(-1, 3)
        z = self.v[:, 2][self.t]
        self.tzmin = z.min(axis=1)
        self.tzmax = z.max(axis=1)
        self.lo = self.v.min(axis=0) if len(self.v) else np.zeros(3)
        self.hi = self.v.max(axis=0) if len(self.v) else np.zeros(3)
        # Triangles sorted by their lowest Z: a layer only looks at those
        # whose range can contain it.
        self.order = np.argsort(self.tzmin, kind="stable")
        self.sorted_zmin = self.tzmin[self.order]
        if len(self.t):
            a, b, c = self.v[self.t[:, 0]], self.v[self.t[:, 1]], self.v[self.t[:, 2]]
            n = np.cross(b - a, c - a)
            self.nxy = n[:, :2]
            # an inside-out mesh: flip every normal so material stays left
            vol = float((a * np.cross(b, c)).sum())
            if vol < 0:
                self.nxy = -self.nxy
        else:
            self.nxy = np.zeros((0, 2))

    def _plane(self, z):
        """Nudge z off any vertex so no triangle touches the plane at a corner."""
        vz = self.v[:, 2]
        for _ in range(8):
            if not np.any(np.abs(vz - z) < 1e-7):
                return z
            z += EPS_Z
        return z

    def slice(self, z):
        """Oriented closed loops (material on the left) and open chains."""
        z = self._plane(z)
        upto = np.searchsorted(self.sorted_zmin, z, side="left")
        cand = self.order[:upto]
        cand = cand[self.tzmax[cand] > z]
        if len(cand) == 0:
            return [], []
        tri = self.t[cand]
        V = self.v
        nv = len(V)
        za = V[tri, 2]                      # (k,3)
        below = za < z
        pts_list = []
        # Each crossed triangle has exactly two crossing edges.
        for (i, j) in ((0, 1), (1, 2), (2, 0)):
            cross = below[:, i] != below[:, j]
            vi = tri[:, i]
            vj = tri[:, j]
            zi = za[:, i]
            zj = za[:, j]
            with np.errstate(divide="ignore", invalid="ignore"):
                t = (z - zi) / (zj - zi)
                p = V[vi, :2] + (V[vj, :2] - V[vi, :2]) * t[:, None]
            k = np.minimum(vi, vj) * nv + np.maximum(vi, vj)
            pts_list.append((cross, p, k))
        n = len(tri)
        P = np.zeros((n, 2, 2))
        K = np.zeros((n, 2), np.int64)
        filled = np.zeros(n, np.int64)
        for cross, p, k in pts_list:
            idx = np.where(cross)[0]
            slot = filled[idx]
            ok = slot < 2
            idx, slot = idx[ok], slot[ok]
            P[idx, slot] = p[idx]
            K[idx, slot] = k[idx]
            filled[idx] += 1
        good = filled == 2
        P, K = P[good], K[good]
        nxy = self.nxy[cand][good]
        # orient: the face normal (outwards, towards air) on the RIGHT
        d = P[:, 1] - P[:, 0]
        right = np.stack([d[:, 1], -d[:, 0]], axis=1)
        flip = (right * nxy).sum(axis=1) < 0
        P[flip] = P[flip][:, ::-1]
        K[flip] = K[flip][:, ::-1]
        return _chain(P, K)

    def slice_closed(self, z, close_tol=2.0):
        """Loops at z with broken chains repaired. Returns (loops, info)."""
        loops, opens = self.slice(z)
        info = {"open": len(opens), "joined": 0, "dropped": 0}
        if opens:
            fixed, dropped = close_chains(opens, close_tol)
            loops = loops + fixed
            info["joined"] = len(fixed)
            info["dropped"] = dropped
        return loops, info

    def area_at(self, z):
        loops, _ = self.slice(z)
        return sum(pg.signed_area(l) for l in pg_orient_all(loops))


def pg_orient_all(loops):
    out = []
    for outer, holes in pg.nest(loops):
        out.append(outer)
        out.extend(holes)
    return out


def close_chains(chains, tol):
    """Join open chains end-to-start (then end-to-end, reversed) within tol;
    close a chain on itself when that is its nearest continuation. Chains
    that end up mostly closed are kept, scraps are dropped.
    Returns (loops, dropped_count)."""
    pool = [np.asarray(c, float) for c in chains if len(c) >= 2]
    loops = []
    dropped = 0
    while pool:
        c = pool.pop(0)
        for _ in range(len(pool) + 2):
            end = c[-1]
            best, best_d, best_rev = None, np.hypot(*(c[0] - end)), False
            for i, o in enumerate(pool):
                d0 = float(np.hypot(*(o[0] - end)))
                if d0 < best_d:
                    best, best_d, best_rev = i, d0, False
                d1 = float(np.hypot(*(o[-1] - end)))
                if d1 < best_d:
                    best, best_d, best_rev = i, d1, True
            if best is None or best_d > tol:
                break
            o = pool.pop(best)
            c = np.vstack([c, o[::-1] if best_rev else o])
        gap = float(np.hypot(*(c[0] - c[-1])))
        length = pg.perimeter(c, closed=False)
        if len(c) >= 3 and (gap <= tol or length > 3.0 * gap):
            loop = pg.clean(c)
            if len(loop) >= 3:
                loops.append(loop)
                continue
        dropped += 1
    return loops, dropped


def _chain(P, K):
    """Join segments sharing an edge key into loops / open chains."""
    m = len(P)
    if m == 0:
        return [], []
    keys = K.ravel()                        # 2m endpoints; endpoint e belongs to segment e // 2
    order = np.argsort(keys, kind="stable")
    sk = keys[order]
    # partner endpoint: the other endpoint with the same key
    partner = np.full(2 * m, -1, np.int64)
    same = sk[1:] == sk[:-1]
    i = np.where(same)[0]
    # pair consecutive equal keys (manifold: exactly two per key)
    a = order[i]
    b = order[i + 1]
    # avoid triple-keys pairing the middle twice: take each only once
    taken = np.zeros(2 * m, bool)
    for x, y in zip(a.tolist(), b.tolist()):
        if taken[x] or taken[y]:
            continue
        partner[x] = y
        partner[y] = x
        taken[x] = taken[y] = True
    partner = partner.tolist()
    used = [False] * m
    loops, opens = [], []
    Pl = P.reshape(-1, 2)
    for s0 in range(m):
        if used[s0]:
            continue
        # walk forward from endpoint 1 of s0, then backward from endpoint 0
        used[s0] = True
        fwd = [2 * s0 + 1]
        e = partner[2 * s0 + 1]
        closed = False
        while e != -1:
            s = e // 2
            if s == s0:
                closed = True
                break
            if used[s]:
                break
            used[s] = True
            other = e ^ 1
            fwd.append(other)
            e = partner[other]
        if closed:
            # fwd ends on the endpoint that coincides with 2*s0: drop it
            loop = pg.clean(Pl[[2 * s0] + fwd[:-1]])
            if len(loop) >= 3:
                loops.append(loop)
            continue
        back = []
        e = partner[2 * s0]
        while e != -1:
            s = e // 2
            if used[s]:
                break
            used[s] = True
            other = e ^ 1
            back.append(other)
            e = partner[other]
        idx = list(reversed(back)) + [2 * s0] + fwd
        chain = Pl[idx]
        if len(chain) >= 2:
            opens.append(chain)
    return loops, opens


# --------------------------------------------------------------------------
# Layer heights
# --------------------------------------------------------------------------

def layer_heights(zmin, zmax, first, h, start=None):
    """Top-of-layer heights from zmin. start shifts the first layer up (for
    printing onto something) without changing the spacing."""
    base = zmin if start is None else start
    zs = [base + first]
    while zs[-1] + h <= zmax + 1e-9:
        zs.append(zs[-1] + h)
    if zmax - zs[-1] > h * 0.35:
        zs.append(zs[-1] + h)
    return np.asarray(zs)


def layer_plan(mesh, s, progress=None, allow_region=False):
    """Top heights and layer heights. Adaptive layers (s['adaptive']):
    WHOLE plans every layer's height from the walls' lean (adaptive.plan);
    REGION keeps the normal heights here (build_layers adds the thin
    part-layers). Returns (zs, hs, info or None)."""
    h = float(s["layer_height"])
    h0 = float(s["first_layer_height"])
    if s.get("adaptive") and (s.get("adaptive_mode", "WHOLE") == "WHOLE" or not allow_region):
        from . import adaptive
        return adaptive.plan(mesh, s, progress)
    zs = layer_heights(mesh.lo[2], mesh.hi[2], h0, h, s.get("z_start"))
    hs = np.full(len(zs), h)
    hs[0] = h0
    return zs, hs, None


def slice_z_for(z_top, h):
    """Slice in the middle of a layer: the section that layer represents."""
    return z_top - h * 0.5


# --------------------------------------------------------------------------
# Shared pieces
# --------------------------------------------------------------------------

def _defaults(s):
    return {
        "width": s["line_width"], "height": s["layer_height"],
        "speed": s["speed_wall"], "travel_speed": s["travel_speed"],
        "zhop": s.get("zhop", 0.0), "hop_min": s.get("hop_min", 2.0),
    }


def _loop3(loop2, z):
    return np.column_stack([loop2, np.full(len(loop2), z)])


def _normals3(loop2):
    n = pg.right_normals(loop2)
    return np.column_stack([n, np.zeros(len(n))])


def _cell(s):
    # iso-lines of an exact distance field are accurate to far below a
    # cell; corners are cut by at most ~cell/3 (0.05 mm at 0.45 mm lines)
    return max(float(s["line_width"]) / 3.0, 0.04)


def overhang_of(pts2, prev_region, w):
    """Share of a line (width w) centred on pts2 that hangs over the layer
    below: 0 = fully on the layer below, 1 = completely in the air."""
    if prev_region is None or not prev_region.ok:
        return np.zeros(len(pts2))
    depth = prev_region.sample(pts2)
    return np.clip((w * 0.5 - depth) / w, 0.0, 1.0)


def _progress(progress, f, text):
    if progress:
        progress(min(max(f, 0.0), 1.0), text)


PATTERNS = ("RECTILINEAR", "GRID", "TRIANGLES", "CUBIC", "GYROID", "CONCENTRIC", "LINES")


def infill_paths(region, inner_islands, inner_level, s, li, z, density, pattern, angle0):
    """What fills the inner area with a pattern at a density, as SETS:
    {"angle", "sp", "segs": [(2,2)...]} for straight scan lines (printed as
    zig-zag chains later) or {"polys": [(k,2)...]} for curves.

    inner_islands: the area as islands; inner_level: its depth in region's
    field (for the patterns that are traced from the field).
    """
    w = float(s["line_width"])
    density = float(min(max(density, 0.0), 1.0))
    if density <= 1e-3 or not inner_islands:
        return []
    loops = pg.islands_loops(inner_islands)
    sets = []
    out = []

    def lines(angle, sp, phase=0.0):
        segs = []
        for row in pg.scanlines(loops, angle, sp, phase=phase):
            for a, b in row:
                segs.append(np.vstack([a, b]))
        if segs:
            sets.append({"angle": angle, "sp": sp, "segs": segs})

    if pattern == "RECTILINEAR" or density >= 0.99:
        lines(angle0 + (90.0 if li % 2 else 0.0), w / density)
    elif pattern == "LINES":
        lines(angle0, w / density)
    elif pattern == "GRID":
        sp = 2 * w / density
        lines(angle0, sp)
        lines(angle0 + 90.0, sp)
    elif pattern == "TRIANGLES":
        sp = 3 * w / density
        for k in range(3):
            lines(angle0 + 60.0 * k, sp)
    elif pattern == "CUBIC":
        sp = 3 * w / density
        shift = z * math.sqrt(2.0 / 3.0) * 1.2
        for k, sgn in zip(range(3), (1.0, -1.0, 1.0)):
            lines(angle0 + 60.0 * k, sp, phase=(sgn * shift) % sp)
    elif pattern == "GYROID":
        # The gyroid's planar sections have a line length per area of
        # about 2.43 / period, so this period gives the asked density.
        a = 2.43 * w / density
        kk = 2.0 * math.pi / a
        xs, ys = region.nodes()
        X, Y = np.meshgrid(xs * kk, ys * kk)
        zz = z * kk
        val = np.sin(X) * np.cos(Y) + np.sin(Y) * math.cos(zz) + math.sin(zz) * np.cos(X)
        out += region.pattern(val, inner_level)
    elif pattern == "CONCENTRIC":
        sp = w / density
        cur = loops
        depth = sp * 0.5
        guard = 0
        while cur and guard < 400:
            guard += 1
            R = pg.Region(cur, reach=sp * 6 + 2 * w, cell=max(w / 4, 0.06))
            got_any = False
            for k in range(6):
                isl = R.offset(depth + k * sp)
                if not isl:
                    cur = []
                    break
                got_any = True
                for o, hs in isl:
                    for l in [o] + list(hs):
                        out.append(np.vstack([l, l[:1]]))
            if not got_any:
                break
            if cur:
                nxt = R.offset(depth + 6 * sp - sp * 0.5)
                cur = pg.islands_loops(nxt)
                depth = sp * 0.5
    out = [p for p in out if len(p) >= 2]
    if out:
        sets.append({"polys": out})
    return sets


def zigzag_chains(segs, angle, sp):
    """Group parallel scan segments into zig-zag chains: a segment continues
    the chain of the one row below when they overlap one-to-one (a monotone
    piece of the area), so a chain sweeps a region row after row instead of
    the nozzle jumping between far ends. Returns lists of (2,2) segments in
    print order, alternating direction."""
    if not segs:
        return []
    th = math.radians(angle)
    c, s_ = math.cos(-th), math.sin(-th)
    R = np.array([[c, -s_], [s_, c]])
    S = np.array(segs, float)                  # (m,2,2)
    rA = S[:, 0] @ R.T
    rB = S[:, 1] @ R.T
    swap = rA[:, 0] > rB[:, 0]
    x0 = np.where(swap, rB[:, 0], rA[:, 0])
    x1 = np.where(swap, rA[:, 0], rB[:, 0])
    y = (rA[:, 1] + rB[:, 1]) * 0.5
    # rows sit at whole multiples of sp from each other (scanlines)
    row = np.round((y - y.min()) / max(sp, 1e-9)).astype(np.int64)
    order = np.lexsort((x0, row))
    chains = []          # list of lists of segment ids
    active = []          # (chain index, x0, x1, row)
    i = 0
    m = len(order)
    while i < m:
        r = row[order[i]]
        j = i
        while j < m and row[order[j]] == r:
            j += 1
        ids = order[i:j].tolist()
        cont = [a for a in active if a[3] == r - 1]
        # overlap counts both ways
        hits = {}
        back = {}
        for sid in ids:
            for ai, a in enumerate(cont):
                if a[1] < x1[sid] and x0[sid] < a[2]:
                    hits.setdefault(sid, []).append(ai)
                    back.setdefault(ai, []).append(sid)
        new_active = []
        for sid in ids:
            h = hits.get(sid, [])
            if len(h) == 1 and len(back[h[0]]) == 1:
                ci = cont[h[0]][0]
                chains[ci].append(sid)
            else:
                ci = len(chains)
                chains.append([sid])
            new_active.append((ci, x0[sid], x1[sid], r))
        active = new_active
        i = j
    out = []
    for ch in chains:
        seq = []
        for k, sid in enumerate(ch):
            a, bb = S[sid, 0], S[sid, 1]
            # left to right in the scan frame, every other one reversed
            if swap[sid]:
                a, bb = bb, a
            if k % 2:
                a, bb = bb, a
            seq.append(np.vstack([a, bb]))
        out.append(seq)
    return out


def lay_paths(b, sets, z, feature, speed, hh, w, link_loops=None, link_max=None, flow=1.0):
    """Print infill sets: scan lines as zig-zag chains, curves as they are,
    every chain/curve in nearest-neighbour order (either direction). A gap
    shorter than link_max whose straight connection stays inside the area
    (link_loops, even-odd) is bridged by printing, everything else travels."""
    if not sets:
        return
    groups = []
    for st in sets:
        if "segs" in st:
            groups += zigzag_chains(st["segs"], st["angle"], st["sp"])
        else:
            groups += [[p] for p in st["polys"]]
    groups = [g for g in groups if g]
    if not groups:
        return
    S = [g[0][0] for g in groups]
    E = [g[-1][-1] for g in groups]
    cur = b.last[:2] if b.last is not None else None
    order = pg.order_paths(S, E, cur)
    link_max = (w * 2.2) if link_max is None else link_max
    seq = []
    for i, rev in order:
        g = groups[i]
        if rev:
            seq += [p[::-1] for p in reversed(g)]
        else:
            seq += g
    seq3 = [np.column_stack([p, np.full(len(p), z)]) for p in seq]
    n = len(seq3)
    links = np.zeros(n, bool)
    if link_loops and n:
        starts = np.array([p[0, :2] for p in seq3])
        prev = np.empty_like(starts)
        if n > 1:
            prev[1:] = np.array([p[-1, :2] for p in seq3[:-1]])
        if b.last is not None and abs(b.last[2] - z) < 1e-6:
            prev[0] = b.last[:2]
            first_ok = True
        else:
            prev[0] = starts[0]
            first_ok = False
        gap = np.hypot(*(starts - prev).T)
        cand = (gap > 1e-6) & (gap < link_max)
        if not first_ok:
            cand[0] = False
        ci = np.nonzero(cand)[0]
        if len(ci):
            q = np.vstack([starts[ci] * t + prev[ci] * (1 - t) for t in (0.25, 0.5, 0.75)])
            ins = pg.inside_or_near(q, link_loops, w * 0.25).reshape(3, -1).all(axis=0)
            links[ci[ins]] = True
    b.run_many(seq3, links.tolist(), feature, speed, height=hh)


def adhesion(b, first_loops, s, z0, h0, progress=None):
    """Skirt and/or brim around the first layer, printed before it."""
    w = float(s["line_width"])
    brim_n = int(s.get("brim_lines", 0)) if s.get("adhesion") in ("BRIM", "BOTH") else 0
    skirt_n = int(s.get("skirt_loops", 0)) if s.get("adhesion") in ("SKIRT", "BOTH") else 0
    if not first_loops or (brim_n <= 0 and skirt_n <= 0):
        return
    gap = float(s.get("skirt_distance", 3.0))
    brim_gap = float(s.get("brim_gap", 0.0))
    reach_brim = brim_gap + brim_n * w + w
    reach = max(reach_brim, (reach_brim if brim_n else 0.0) + gap + skirt_n * w + w)
    simple = [pg.simplify(l, 0.02) for l in first_loops]
    simple = [l for l in simple if len(l) >= 3]
    cell = max(w / 3.0, reach / 60.0)
    R = pg.Region(simple, reach=reach, cell=cell)
    speed = s.get("speed_first", 20.0)
    loops = []
    # skirt (outermost first), then brim from outside in, ending at the part
    brim_edge = (brim_gap + brim_n * w) if brim_n else 0.0
    for k in reversed(range(skirt_n)):
        d = brim_edge + gap + (k + 0.5) * w
        for o, hs in R.offset(-d):
            loops.append(("SKIRT", o))
    for k in reversed(range(brim_n)):
        d = brim_gap + (k + 0.5) * w
        for o, hs in R.offset(-d):
            loops.append(("BRIM", o))
            for hl in hs:
                loops.append(("BRIM", hl))
    for feat, lp in loops:
        lp = pg.resample(lp, max(float(s.get("point_spacing", 0.5)), w), corner_deg=0)
        if len(lp) < 3:
            continue
        cur = b.last[:2] if b.last is not None else lp[0]
        lp = pg.roll_to(lp, pg.nearest_on_loop(lp, cur))
        b.run(_loop3(lp, z0), F[feat], speed=speed, height=h0, normals=_normals3(lp), closed=True)


# --------------------------------------------------------------------------
# Spiral
# --------------------------------------------------------------------------

def build_spiral(mesh, s, progress=None):
    """Vase mode: one continuous, seamless spiral up the outer wall.

    Each revolution blends the contour of its own layer into the next by
    arc-length fraction, so the path drifts smoothly between differently
    shaped sections instead of stepping at a seam.
    """
    h = s["layer_height"]
    h0 = s["first_layer_height"]
    w = float(s["line_width"])
    zs, hs, ainfo = layer_plan(mesh, s, progress)
    spacing = s["point_spacing"]
    rng = np.random.default_rng(int(s.get("seed", 0)))
    seam_ref = s.get("seam_point")
    close_tol = float(s.get("close_gaps", 2.0))
    loops = []
    warn = []
    ref = seam_ref
    first_raw = None
    repaired = 0
    for li, zt in enumerate(zs):
        _progress(progress, 0.75 * li / max(len(zs), 1), f"Slicing layer {li + 1}/{len(zs)}")
        zc = slice_z_for(zt, hs[li])
        zc = min(max(zc, mesh.lo[2] + 1e-4), mesh.hi[2] - 1e-4)
        ls, info = mesh.slice_closed(zc, close_tol)
        repaired += info["joined"]
        isl = pg.nest(ls)
        if li == 0:
            first_raw = ls
        if not isl:
            loops.append(None)
            continue
        if len(isl) > 1 and len(warn) < 1:
            warn.append(f"layer {li}: {len(isl)} separate islands; spiral follows the largest")
        outer = isl[0][0]                      # largest area, CCW
        outer = pg.resample(outer, spacing, corner_deg=s.get("corner_deg", 35.0))
        i0 = pg.seam_index(outer, s.get("seam", "NEAREST"), ref, rng)
        outer = pg.roll_to(outer, i0)
        ref = outer[0] if seam_ref is None or s.get("seam") == "NEAREST" else seam_ref
        loops.append(outer)
    if repaired:
        warn.append(f"{repaired} broken section(s) closed (mesh not watertight)")
    # drop empty layers at the ends
    while loops and loops[-1] is None:
        loops.pop()
        zs, hs = zs[:-1], hs[:-1]
    while loops and loops[0] is None:
        loops.pop(0)
        zs, hs = zs[1:], hs[1:]
    if not loops:
        raise ValueError("Nothing to slice: the object has no closed cross-section.")
    # a layer with no section in the middle: carry the one below (no gap)
    missing = [i for i, l in enumerate(loops) if l is None]
    for i in missing:
        loops[i] = loops[i - 1]
    if missing:
        warn.append(f"{len(missing)} layer(s) without a section were bridged with the layer below")
    # overhang per point of each revolution, against the revolution below
    ovs = [np.zeros(len(loops[0]))]
    for li in range(1, len(loops)):
        _progress(progress, 0.75 + 0.1 * li / len(loops), "Overhangs")
        R = pg.Region([loops[li - 1]], reach=2 * w, cell=max(w / 3.0, 0.08))
        ovs.append(overhang_of(loops[li], R, w))
    b = Builder(_defaults(s))
    adhesion(b, first_raw, s, zs[0], h0)
    speed = s["speed_spiral"]
    n_bottom = int(s.get("bottom_layers", 0))
    # Solid bottom (optional): planar layers before the spiral begins, each
    # an outer wall plus dense lines inside it.
    for li in range(min(n_bottom, len(loops))):
        lp = loops[li]
        b.layer = li
        hh = hs[li]
        b.run(_loop3(lp, zs[li]), F["OUTER"],
              speed=s["speed_first"] if li == 0 else s["speed_outer"],
              height=hh, normals=_normals3(lp), closed=True, overhang=ovs[li])
        R = pg.Region([lp], reach=2 * w, cell=_cell(s))
        lvl = w * (1.0 - s.get("infill_overlap", 0.15))
        inner = R.offset(lvl)
        if inner:
            paths = infill_paths(R, inner, lvl, s, li, zs[li], 1.0, "RECTILINEAR",
                                 s.get("infill_angle", 45.0))
            lay_paths(b, paths, zs[li], F["BOTTOM"], s["speed_first"] if li == 0 else s["speed_solid"],
                      hh, w, pg.islands_loops(inner))
    start = min(n_bottom, len(loops) - 1)
    for li in range(start, len(loops)):
        _progress(progress, 0.85 + 0.15 * li / max(len(loops), 1), "Spiral")
        b.layer = li
        cur = loops[li]
        zt = zs[li]
        hh = hs[li]
        if li == start:
            # first revolution flat at its layer height: a sound base
            b.run(_loop3(cur, zt), F["SPIRAL"], speed=s["speed_first"] if li == 0 else speed,
                  height=hh, normals=_normals3(cur), closed=True,
                  connect="travel", overhang=ovs[li])
        nxt = loops[li + 1] if li + 1 < len(loops) else None
        if nxt is None:
            break
        z0, z1 = zt, zs[li + 1]
        n = max(len(cur), len(nxt))
        A = pg.resample_count(cur, n)
        B = pg.resample_count(nxt, n)
        t = np.arange(1, n + 1) / n            # 1/n .. 1 : ends ON the next seam
        Bn = np.vstack([B[1:], B[:1]])
        An = np.vstack([A[1:], A[:1]])
        xy = An * (1 - t)[:, None] + Bn * t[:, None]
        xy[-1] = B[0]
        zz = z0 + (z1 - z0) * t
        pts = np.column_stack([xy, zz])
        nrm = pg.right_normals(A)
        nrm = np.vstack([nrm[1:], nrm[:1]])
        ov = np.interp(np.linspace(0, 1, n), np.linspace(0, 1, len(ovs[li + 1])), ovs[li + 1])
        b.layer = li + 1
        b.run(pts, F["SPIRAL"], speed=speed, height=hs[li + 1],
              normals=np.column_stack([nrm, np.zeros(n)]), connect="print", overhang=ov)
    # last revolution: hold the top layer flat to finish the rim
    if s.get("flat_top", True) and len(loops) >= 2:
        b.layer = len(loops) - 1
        top = loops[-1]
        k = len(top)
        pts = _loop3(np.vstack([top[1:], top[:1]]), zs[-1])
        nrm = pg.right_normals(top)
        b.run(pts, F["SPIRAL"], speed=speed, height=hs[-1],
              normals=np.column_stack([np.vstack([nrm[1:], nrm[:1]]), np.zeros(k)]),
              flow=np.linspace(1.0, 0.0, k) if s.get("taper_end", True) else 1.0,
              connect="print")
    tp = b.build({"mode": "SPIRAL", "layer_z": zs.tolist(), "warnings": warn,
                  "adaptive": ainfo})
    _progress(progress, 1.0, "Done")
    return tp


# --------------------------------------------------------------------------
# Shell / Solid
# --------------------------------------------------------------------------

def _island_of(loop, outers):
    """Which island a loop lies in. Tested with a point nudged a hair into
    the loop's material (left side), never with a point ON a line: a vertex
    exactly on an island's own outline is in or out by rounding, and an
    outer wall dropped that way was a missing line on a whole layer."""
    loop = np.asarray(loop, float)
    if loop.ndim == 1:
        p = loop[None, :2]
    else:
        n = pg.right_normals(loop[:, :2])
        p = loop[:1, :2] - n[:1] * 1e-3
    for i, o in enumerate(outers):
        if pg.points_in_polygon(p, o)[0]:
            return i
    return -1


def build_layers(mesh, s, progress=None):
    """Planar layers: walls (Shell), plus top/bottom skins and infill (Solid).

    Shell is this with no infill and no skins: every layer is just its walls,
    as many as Walls says, which is what a textured shell print wants.
    """
    h = s["layer_height"]
    h0 = s["first_layer_height"]
    w = float(s["line_width"])
    walls = max(int(s.get("walls", 1)), 1)
    zs, hs, ainfo = layer_plan(mesh, s, progress, allow_region=True)
    region_mode = bool(s.get("adaptive")) and s.get("adaptive_mode", "WHOLE") == "REGION"
    spacing = s["point_spacing"]
    rng = np.random.default_rng(int(s.get("seed", 0)))
    seam_mode = s.get("seam", "NEAREST")
    seam_point = s.get("seam_point")
    solid_mode = s.get("mode") == "SOLID"
    n_top = int(s.get("top_layers", 0)) if solid_mode else 0
    n_bot = int(s.get("bottom_layers", 0))
    density = s.get("infill_density", 0.0) if solid_mode else 0.0
    pattern = s.get("infill_pattern", "RECTILINEAR")
    angle0 = float(s.get("infill_angle", 45.0))
    inner_first = s.get("wall_order", "INNER_FIRST") == "INNER_FIRST"
    overlap = float(s.get("infill_overlap", 0.15))
    inner_level = walls * w - w * overlap
    close_tol = float(s.get("close_gaps", 2.0))
    corner = s.get("corner_deg", 35.0)
    nl = len(zs)
    warn = []
    repaired = dropped = 0

    # ---- pass 1: sections, distance fields, walls per layer ----
    # reach: the deepest line asked for, and half a line either side of the
    # outline for the next layer's overhang test
    reach = max((walls - 0.5) * w, inner_level, 0.5 * w) + 0.25 * w
    if region_mode:
        # the step test reads the field of the layer below up to the
        # largest step thin layers can still fix (step limit x H / min)
        from . import adaptive
        hmin_, H_ = adaptive.h_range(s)
        reach = max(reach, (walls - 0.5) * w + adaptive.limits(s)[0] * H_ / hmin_ + w)
    cell = _cell(s)

    def section_at(zt, hh):
        zc = min(max(slice_z_for(zt, hh), mesh.lo[2] + 1e-4), mesh.hi[2] - 1e-4)
        ls, info = mesh.slice_closed(zc, close_tol)
        return ls, info, pg.Region(ls, reach=reach, cell=cell)

    def section(li):
        return section_at(zs[li], hs[li])

    done = [0]

    def chunk(a, bnd):
        """Layers a..bnd-1 in order; the layer below the chunk is sliced
        again for its overhang test (chunks run in parallel threads: numpy
        releases the GIL for the heavy array work)."""
        prev = section(a - 1)[2] if a > 0 else None
        res = []
        for li in range(a, bnd):
            ls, info, R = section(li)
            L = _pass1_layer(li, zs[li], hs[li], ls, info, R, prev, ctx)
            if region_mode and li > 0 and prev is not None:
                R = _part_layers(L, li, zs[li - 1], zs[li], hs[li], prev, R, section_at, ctx)
            res.append(L)
            prev = R
            done[0] += 1
            _progress(progress, 0.72 * done[0] / max(nl, 1), f"Slicing layer {done[0]}/{nl}")
        return res

    ctx = dict(walls=walls, w=w, spacing=spacing, corner=corner, inner_level=inner_level,
               n_bot=n_bot, n_top=n_top, solid_mode=solid_mode, density=density,
               pattern=pattern, angle0=angle0, s=s)
    threads = int(s.get("threads", 0)) or min(8, (os.cpu_count() or 2))
    n_chunks = max(1, min(threads * 2, nl // 12)) if threads > 1 else 1
    bounds = np.linspace(0, nl, n_chunks + 1).astype(int)
    if n_chunks == 1:
        parts = [chunk(0, nl)]
    else:
        with ThreadPoolExecutor(max_workers=threads) as ex:
            futs = [ex.submit(chunk, int(bounds[i]), int(bounds[i + 1])) for i in range(n_chunks)]
            parts = [f.result() for f in futs]
    layers = [L for part in parts for L in part]
    for L in layers:
        repaired += L.pop("joined")
        dropped += L.pop("dropped")
    first_raw = layers[0].pop("raw") if layers else []
    if region_mode:
        n_part = sum(len(L.get("parts", ())) for L in layers)
        hmin_used = min((p["h"] for L in layers for p in L.get("parts", ())), default=h)
        ainfo = {"layers": len(zs) + n_part, "thin": sum(1 for L in layers if L.get("parts")),
                 "parts": n_part, "min_h": hmin_used, "uniform": len(zs), "region": True}
    ctx["adaptive_info"] = ainfo
    if repaired:
        warn.append(f"{repaired} broken section(s) closed (mesh not watertight)")
    if dropped:
        warn.append(f"{dropped} scrap(s) of open sections ignored")
    return _build_layers_rest(mesh, s, progress, zs, layers, first_raw, warn, ctx, rng,
                              seam_mode, seam_point)


def _part_layers(L, li, z_below, zt, H, prev, R, section_at, ctx):
    """Adaptive layers, WHERE NEEDED: the walls of layer li that lean too
    far for one layer of height H get n - 1 thin part-layers below it (only
    there, as open arcs widened by a few mm so they blend in), and those
    stretches of the full layer itself print 1/n as high. Stored as
    L['parts'] = [{'z', 'h', 'arcs': [(pts, ov, k, wd)]}] and per-wall heights.
    A layer with part-layers is cut again just below its top (its own
    walls follow the last part-layer, not the middle of a full-height
    layer). Returns the region to use as 'the layer below' for the next
    layer (R unchanged when nothing is needed)."""
    from . import adaptive
    s, w = ctx["s"], ctx["w"]
    L_out, L_in = adaptive.limits(s)
    hmin, _ = adaptive.h_range(s)
    gap = max(zt - z_below, 1e-6)
    grow_n = max(int(round(float(s.get("adaptive_blend", 2.0)) / max(ctx["spacing"], 0.05))), 1)
    worst = math.inf
    marks = []
    for isl in L["islands"]:
        for k, loops in enumerate(isl["walls"]):
            for m, (lp, ov, wd, _) in enumerate(loops):
                too, step, lim = adaptive.need(lp, prev.sample(lp), k, w, H / gap, L_out, L_in)
                if too.any():
                    a = H * lim[too] / np.maximum(step[too], 1e-9)
                    worst = min(worst, float(np.percentile(a, 5)))
                    marks.append((isl, k, m, adaptive.grow(too, grow_n)))
    if not marks:
        return R
    n = int(min(math.ceil(H / max(worst, hmin) - 1e-6), math.floor(H / hmin + 1e-6)))
    if n < 2:
        return R
    hp = H / n
    sub_ctx = dict(ctx, solid_mode=False, density=0.0, n_bot=0, n_top=0)
    parts = []
    prev_sub = prev
    for j in range(1, n):
        zj = z_below + j * hp
        ls, info, Rj = section_at(zj, hp)
        Lj = _pass1_layer(li, zj, hp, ls, info, Rj, prev_sub, sub_ctx)
        arcs = []
        for isl in Lj["islands"]:
            for k, loops in enumerate(isl["walls"]):
                for lp, ov, wd, _ in loops:
                    too, _, _ = adaptive.need(lp, prev.sample(lp), k, w, H / (zj - z_below),
                                              L_out, L_in)
                    if not too.any():
                        continue
                    mk = adaptive.grow(too, grow_n)
                    for a, e in adaptive.runs(mk):
                        if e - a < 2:
                            continue
                        pts = adaptive.take(lp, a, e)
                        o2 = adaptive.take(ov, a, e)
                        if (a, e) == (0, len(lp)):
                            pts, o2 = np.vstack([pts, pts[:1]]), np.concatenate([o2, o2[:1]])
                        arcs.append((pts, o2, k, wd))
        if arcs:
            parts.append({"z": zj, "h": hp, "arcs": arcs})
        prev_sub = Rj
    L["parts"] = parts
    # the layer itself, cut at its top part-layer's middle
    ls, info, Rt = section_at(zt, hp)
    Lt = _pass1_layer(li, zt, H, ls, info, Rt, prev_sub, ctx)
    for isl in Lt["islands"]:
        for k, loops in enumerate(isl["walls"]):
            for m, (lp, ov, wd, _) in enumerate(loops):
                too, _, _ = adaptive.need(lp, prev.sample(lp), k, w, H / gap, L_out, L_in)
                if too.any():
                    loops[m] = (lp, ov, wd, np.where(adaptive.grow(too, grow_n), hp, H))
    L["islands"], L["loops"] = Lt["islands"], Lt["loops"]
    return Rt


def _pass1_layer(li, zt, hh, ls, info, R, prev_region, ctx):
    walls, w, spacing, corner = ctx["walls"], ctx["w"], ctx["spacing"], ctx["corner"]
    inner_level, n_bot, n_top = ctx["inner_level"], ctx["n_bot"], ctx["n_top"]
    solid_mode, density, pattern, angle0, s = (ctx["solid_mode"], ctx["density"],
                                               ctx["pattern"], ctx["angle0"], ctx["s"])
    if True:
        islands = []
        if R.ok:
            outer_isl = R.offset(0.5 * w)
            outers = [o for o, _ in outer_isl]
            islands = [{"walls": [[] for _ in range(walls)], "inner": [], "outer": o}
                       for o in outers]
            for k in range(walls):
                level = R.offset((k + 0.5) * w) if k else outer_isl
                for oi, (o, hs) in enumerate(level):
                    for lp in [o] + list(hs):
                        if k == 0 or len(outers) == 1:
                            j = oi if k == 0 else 0     # the outline IS the island
                        else:
                            j = _island_of(lp, outers)
                        if j < 0:
                            continue
                        lp = pg.resample(lp, spacing, corner_deg=corner)
                        if len(lp) < 3:
                            continue
                        ov = overhang_of(lp, prev_region, w) if li else np.zeros(len(lp))
                        islands[j]["walls"][k].append((lp, ov, None, None))
            # thin features (narrower than one line): no wall fits at half a
            # line in, so they would simply vanish -- the gaps a slicer must
            # not leave. Print them as one narrow loop at half their depth.
            for o, hs in R.offset(0.04 * w):
                if any(pg.points_in_polygon(oo[:1], o)[0] for oo in outers):
                    continue
                if abs(pg.signed_area(o)) < (0.3 * w) ** 2:
                    continue
                for lvl in (0.3 * w, 0.18 * w, 0.1 * w):
                    got = R.offset(lvl)
                    got = [(oo, hh_) for oo, hh_ in got if pg.points_in_polygon(oo[:1], o)[0]]
                    if got:
                        break
                if not got:
                    continue
                isl = {"walls": [[] for _ in range(walls)], "inner": [], "outer": got[0][0],
                       "thin": True}
                for oo, _ in got:
                    lp = pg.resample(oo, spacing, corner_deg=corner)
                    if len(lp) < 3:
                        continue
                    ov = overhang_of(lp, prev_region, w) if li else np.zeros(len(lp))
                    # the loop's two sides overlap: a line of about the
                    # feature's width, not a full line width each
                    isl["walls"][0].append((lp, ov, max(2.0 * lvl, 0.2 * w), None))
                if isl["walls"][0]:
                    islands.append(isl)
            for o, hs in R.offset(inner_level):
                j = _island_of(o, outers) if len(outers) > 1 else 0
                if j >= 0:
                    islands[j]["inner"].append((o, hs))
            # infill candidates now, while this layer's field exists (the
            # fields are too big to keep for every layer)
            for isl in islands:
                inner = isl["inner"]
                isl["inner_loops"] = pg.islands_loops(inner)
                if not inner:
                    continue
                if li < n_bot or (solid_mode and n_top):
                    isl["dense"] = infill_paths(R, inner, inner_level, s, li, zt, 1.0,
                                                "RECTILINEAR", angle0)
                if solid_mode and density > 0.001 and li >= n_bot:
                    isl["sparse"] = infill_paths(R, inner, inner_level, s, li, zt, density,
                                                 pattern, angle0)
    out = {"z": zt, "h": hh, "islands": islands, "joined": info["joined"],
           "dropped": info["dropped"], "loops": ls}
    if li == 0:
        out["raw"] = ls
    return out


def _build_layers_rest(mesh, s, progress, zs, layers, first_raw, warn, ctx, rng,
                       seam_mode, seam_point):
    walls, w, inner_level = ctx["walls"], ctx["w"], ctx["inner_level"]
    n_bot, n_top, solid_mode, density = ctx["n_bot"], ctx["n_top"], ctx["solid_mode"], ctx["density"]
    h0 = s["first_layer_height"]
    inner_first = s.get("wall_order", "INNER_FIRST") == "INNER_FIRST"
    nl = len(zs)

    # ---- pass 2: where skins go (raster, Solid mode only) ----
    raster = None
    regions = None
    if solid_mode and (n_top or n_bot or density > 0):
        lo = mesh.lo[:2] - 2 * w
        hi = mesh.hi[:2] + 2 * w
        raster = pg.Raster(lo, hi, max(w, (hi - lo).max() / 900.0))
        regions = []
        for li, L in enumerate(layers):
            _progress(progress, 0.72 + 0.05 * li / max(nl, 1), "Top and bottom skins")
            loops = []
            for isl in L["islands"]:
                for o, hs in isl["inner"]:
                    loops.append(o)
                    loops.extend(hs)
            regions.append(raster.fill(loops))

    # ---- support (its own pictures of every layer) ----
    sup_paths = None
    if s.get("support", False):
        _progress(progress, 0.77, "Support")
        from . import support as sup_mod
        sup_paths, rep = sup_mod.build([L.get("loops") or [] for L in layers], zs, s)
        if rep.get("lost"):
            warn.append(f"{rep['lost']} support branch(es) found no way down to the bed "
                        f"(Bed Only): those overhangs stay unsupported")
        if not rep.get("layers"):
            warn.append("Support is on, but nothing hangs out further than the support angle")
    for L in layers:
        L.pop("loops", None)

    # ---- pass 3: the path, island by island, nearest first ----
    b = Builder(_defaults(s))
    adhesion(b, first_raw, s, zs[0], h0)
    prev_seams = [np.asarray(seam_point, float)[:2]] if seam_point is not None else []
    printed_z = []          # Z of every printed layer (part-layers count as layers)
    for li, L in enumerate(layers):
        _progress(progress, 0.77 + 0.23 * li / max(nl, 1), f"Path of layer {li + 1}/{nl}")
        zt, hh = L["z"], L["h"]
        first = li == 0
        for part in L.get("parts", ()):
            b.layer = len(printed_z)
            printed_z.append(part["z"])
            _lay_arcs(b, part, s)
        b.layer = len(printed_z)
        printed_z.append(zt)
        if sup_paths is not None:
            lay_support(b, sup_paths[li], zt, hh, s, first)
        sp_outer = s["speed_first"] if first else s["speed_outer"]
        sp_inner = s["speed_first"] if first else s["speed_wall"]
        isl_list = [isl for isl in L["islands"] if any(isl["walls"]) or isl["inner"]]
        # the seam of each island's outer wall decides where the island starts
        for isl in isl_list:
            o = isl["walls"][0][0][0] if isl["walls"][0] else isl["outer"]
            if seam_mode == "SHORTEST":
                isl["seam"] = None
            elif seam_mode == "NEAREST" and prev_seams:
                c = o.mean(axis=0)
                ref = min(prev_seams, key=lambda q: float(((q - c) ** 2).sum()))
                isl["seam"] = o[pg.seam_index(o, "NEAREST", ref)]
            else:
                mode = "REAR" if seam_mode == "NEAREST" else seam_mode
                ref = seam_point if seam_mode == "OBJECT" else None
                isl["seam"] = o[pg.seam_index(o, "NEAREST" if ref is not None else mode, ref, rng)]
        seams_now = []
        remaining = list(range(len(isl_list)))
        while remaining:
            cur = b.last[:2] if b.last is not None else None
            if cur is None:
                j = remaining[0]
            else:
                def entry(ii):
                    sm = isl_list[ii]["seam"]
                    if sm is None:
                        o = isl_list[ii]["outer"]
                        return float(((o - cur) ** 2).sum(axis=1).min())
                    return float(((sm - cur) ** 2).sum())
                j = min(remaining, key=entry)
            remaining.remove(j)
            isl = isl_list[j]
            target = isl["seam"]
            if target is None:
                target = b.last[:2] if b.last is not None else isl["outer"][0]
            order = list(range(walls))
            if inner_first:
                order = order[::-1]
            for k in order:
                loops = isl["walls"][k]
                if not loops:
                    continue
                # several loops at one depth (holes, split islands): nearest first
                todo = list(range(len(loops)))
                while todo:
                    here = b.last[:2] if b.last is not None else target
                    t_ref = target if k == 0 else here
                    m = min(todo, key=lambda q: float(((loops[q][0] - t_ref) ** 2).sum(axis=1).min()))
                    todo.remove(m)
                    lp, ov, wd, hg = loops[m]
                    if k == 0 and m == 0 and isl["seam"] is not None:
                        i0 = pg.nearest_on_loop(lp, isl["seam"])
                    elif k == 0:
                        i0 = pg.nearest_on_loop(lp, here)
                    else:
                        # inner walls start next to the outer seam, so the
                        # step out to the outer wall is one line wide
                        i0 = pg.nearest_on_loop(lp, target if inner_first else here)
                    lp = pg.roll_to(lp, i0)
                    ov = np.roll(ov, -i0)
                    if k == 0 and m == 0:
                        seams_now.append(lp[0].copy())
                    feat = F["OUTER"] if k == 0 else F["INNER"]
                    if hg is None:
                        b.run(_loop3(lp, zt), feat, speed=sp_outer if k == 0 else sp_inner,
                              width=wd, height=hh, normals=_normals3(lp), closed=True, overhang=ov)
                    else:
                        # adaptive, where needed: thin where part-layers lie below
                        hg = np.roll(hg, -i0)
                        c = np.vstack([lp, lp[:1]])
                        b.run(_loop3(c, zt), feat, speed=sp_outer if k == 0 else sp_inner,
                              width=wd, height=np.concatenate([hg, hg[:1]]),
                              normals=_normals3(c), overhang=np.concatenate([ov, ov[:1]]))
            # ---- infill of this island ----
            if not isl["inner"]:
                continue
            links = isl["inner_loops"]
            if li < n_bot:
                lay_paths(b, isl.get("dense", []), zt, F["BOTTOM"],
                          s["speed_first"] if first else s["speed_solid"], hh, w, links)
                continue
            if solid_mode:
                solid_img = None
                if raster is not None and (n_top or n_bot):
                    own = regions[li]
                    above = [regions[j2] if j2 < len(regions) else raster.empty()
                             for j2 in range(li + 1, li + 1 + n_top)]
                    below = [regions[j2] if j2 >= 0 else raster.empty()
                             for j2 in range(li - n_bot, li)]
                    covered = own.copy()
                    for m_ in above:
                        covered &= m_
                    supported = own.copy()
                    for m_ in below:
                        supported &= m_
                    solid_img = own & (~covered | ~supported)
                    solid_img = pg.Raster.dilate(solid_img, 1) & own
                    if solid_img.any() and isl.get("dense"):
                        paths = _clip(isl["dense"], raster, solid_img, True)
                        lay_paths(b, paths, zt, F["SOLID"],
                                  s["speed_first"] if first else s["speed_solid"], hh, w, links,
                                  link_max=w * 3.0)
                if density > 0.001 and isl.get("sparse"):
                    paths = isl["sparse"]
                    if solid_img is not None and solid_img.any():
                        paths = _clip(paths, raster, solid_img, False)
                    sp = w / max(density, 1e-3)
                    lay_paths(b, paths, zt, F["INFILL"],
                              s["speed_first"] if first else s["speed_infill"], hh, w, links,
                              link_max=max(sp, w) * 2.2)
        if seams_now:
            prev_seams = seams_now
        L["islands"] = None
    tp = b.build({"mode": s.get("mode", "SHELL"), "layer_z": [float(z) for z in printed_z],
                  "warnings": warn, "support_z_gap": int(s.get("support_z_gap", 1)),
                  "adaptive": ctx.get("adaptive_info")})
    if len(tp.pos):
        pr = tp.printing() & (tp.feature != F["SKIRT"]) & (tp.feature != F["BRIM"])
        if pr.any():
            first = int(tp.layer[pr].min())
            if first > 0:
                warn.append(f"The first printed layer is at Z {printed_z[first]:.2f} mm: the model touches "
                            f"the bed only in a small spot (flatten the base or add a brim)")
    _progress(progress, 1.0, "Done")
    return tp


def _lay_arcs(b, part, s):
    """The thin part-layer pieces of adaptive layers (where needed),
    nearest first."""
    arcs = list(part["arcs"])
    z, hp = part["z"], part["h"]
    while arcs:
        cur = b.last[:2] if b.last is not None else arcs[0][0][0]

        def dist(q):
            return min(float(((arcs[q][0][0] - cur) ** 2).sum()),
                       float(((arcs[q][0][-1] - cur) ** 2).sum()))
        i = min(range(len(arcs)), key=dist)
        pts, ov, k, wd = arcs.pop(i)
        if float(((pts[-1] - cur) ** 2).sum()) < float(((pts[0] - cur) ** 2).sum()):
            pts, ov = pts[::-1], ov[::-1]
        b.run(_loop3(pts, z), F["OUTER"] if k == 0 else F["INNER"],
              speed=s["speed_outer"] if k == 0 else s["speed_wall"], width=wd, height=hp,
              normals=_normals3(pts), overhang=ov)


def lay_support(b, sp, z, hh, s, first=False):
    """One layer of support: its walls, then its lines as zig-zag chains (a
    chain prints as one line, rows joined at the ends), dense interface
    last. Points every ~1.5 mm so the support can follow a modified path
    above it (effects.adapt_support)."""
    if not sp or not (sp["walls"] or sp["sets"] or sp["dense"]):
        return
    w = float(s["line_width"])
    speed = s["speed_first"] if first else s.get("speed_support", s["speed_wall"])
    step = max(1.5, 2.0 * w)
    for lp in sp["walls"]:
        if len(lp) < 3:
            continue
        lp = pg.densify(np.vstack([lp, lp[:1]]), step)[:-1]
        cur = b.last[:2] if b.last is not None else lp[0]
        lp = pg.roll_to(lp, pg.nearest_on_loop(lp, cur))
        b.run(_loop3(lp, z), F["SUPPORT"], speed=speed, height=hh, closed=True)
    for key, feat in (("sets", F["SUPPORT"]), ("dense", F["INTERFACE"])):
        chains = []
        for st in sp[key]:
            for ch in zigzag_chains(st["segs"], st["angle"], st["sp"]):
                chains.append(pg.densify(np.vstack(ch), step))
        chains = [c for c in chains if len(c) >= 2]
        if not chains:
            continue
        cur = b.last[:2] if b.last is not None else None
        order = pg.order_paths([c[0] for c in chains], [c[-1] for c in chains], cur)
        for i, rev in order:
            c = chains[i][::-1] if rev else chains[i]
            b.run(np.column_stack([c, np.full(len(c), z)]), feat, speed=speed, height=hh)


def _clip(sets, raster, img, want):
    """The infill sets cut to where the raster mask equals want."""
    out = []
    for st in sets:
        if "segs" in st:
            segs = _clip_paths(st["segs"], raster, img, want)
            if segs:
                out.append(dict(st, segs=segs))
        else:
            polys = _clip_paths(st["polys"], raster, img, want)
            if polys:
                out.append({"polys": polys})
    return out


def _clip_paths(paths, raster, img, want):
    """Parts of polylines where the raster mask equals want."""
    out = []
    step = raster.cell * 0.5
    two = [p for p in paths if len(p) == 2]
    if two:
        # all straight lines at once: sample, find the runs, cut
        A = np.array([p[0] for p in two])
        B = np.array([p[1] for p in two])
        L = np.hypot(*(B - A).T)
        cnt = np.maximum((L / step).astype(np.int64), 1)
        seg = np.repeat(np.arange(len(two)), cnt)
        k = np.arange(cnt.sum()) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        t = (k + 0.5) / cnt[seg]
        pts = A[seg] + (B - A)[seg] * t[:, None]
        m = raster.sample(img, pts) == want
        prev_m = np.concatenate([[False], m[:-1]])
        prev_s = np.concatenate([[-1], seg[:-1]])
        next_m = np.concatenate([m[1:], [False]])
        next_s = np.concatenate([seg[1:], [-1]])
        st = np.nonzero(m & (~prev_m | (prev_s != seg)))[0]
        en = np.nonzero(m & (~next_m | (next_s != seg)))[0]
        for a_i, b_i in zip(st.tolist(), en.tolist()):
            sgi = seg[a_i]
            c = cnt[sgi]
            t0 = k[a_i] / c
            t1 = (k[b_i] + 1) / c
            out.append(np.vstack([A[sgi] + (B[sgi] - A[sgi]) * t0, A[sgi] + (B[sgi] - A[sgi]) * t1]))
    for p in paths:
        if len(p) == 2:
            continue
        m = raster.sample(img, p) == want
        i = 0
        n = len(p)
        while i < n:
            if not m[i]:
                i += 1
                continue
            j = i
            while j + 1 < n and m[j + 1]:
                j += 1
            if j > i:
                out.append(p[i:j + 1])
            i = j + 1
    return out


def section_profile(mesh, count=64):
    """Cross-section area at evenly spaced heights (for the analysis graph)."""
    if mesh.hi[2] - mesh.lo[2] <= 1e-9:
        return np.zeros(count), np.zeros(count)
    zs = np.linspace(mesh.lo[2], mesh.hi[2], count + 2)[1:-1]
    areas = []
    for z in zs:
        ls, _ = mesh.slice(z)
        isl = pg.nest(ls)
        a = 0.0
        for outer, holes in isl:
            a += abs(pg.signed_area(outer)) - sum(abs(pg.signed_area(hh)) for hh in holes)
        areas.append(a)
    return zs, np.asarray(areas)
