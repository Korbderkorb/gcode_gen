"""2D polygon tools for the slicer. numpy only (Blender ships no shapely/scipy).

Convention: a closed loop is an (n,2) array WITHOUT the first point repeated.
Loops are oriented with the MATERIAL ON THE LEFT: outer boundaries run
counter-clockwise, holes clockwise. With that one rule:

* offsetting INTO the material is always an offset to the left,
* the wall's outward normal (towards air) is always the right-hand normal.
"""

import math

import numpy as np


def signed_area(p):
    x, y = p[:, 0], p[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))


def perimeter(p, closed=True):
    d = np.diff(np.vstack([p, p[:1]]) if closed else p, axis=0)
    return float(np.linalg.norm(d, axis=1).sum())


def points_in_polygon(pts, poly):
    """Even-odd test of many points against one loop. pts (m,2)."""
    pts = np.asarray(pts, float).reshape(-1, 2)
    x, y = pts[:, 0][:, None], pts[:, 1][:, None]
    a = poly
    b = np.roll(poly, -1, axis=0)
    ay, by_ = a[:, 1][None, :], b[:, 1][None, :]
    ax, bx = a[:, 0][None, :], b[:, 0][None, :]
    cond = (ay > y) != (by_ > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        xin = ax + (y - ay) * (bx - ax) / (by_ - ay)
    hit = cond & (x < xin)
    return (hit.sum(axis=1) % 2) == 1


def points_in_polygon_multi(pts, loops):
    """Even-odd inside test against several loops at once (a region with
    holes): inside when the total crossing count is odd."""
    pts = np.asarray(pts, float).reshape(-1, 2)
    total = np.zeros(len(pts), np.int64)
    for l in loops:
        total += points_in_polygon(pts, l).astype(np.int64)
    return (total % 2) == 1


def inside_or_near(pts, loops, tol):
    """Inside the region (even-odd) or within tol of its boundary: a link
    running along the boundary counts as inside."""
    pts = np.asarray(pts, float).reshape(-1, 2)
    ok = points_in_polygon_multi(pts, loops)
    rest = np.nonzero(~ok)[0]
    if len(rest) == 0 or not loops:
        return ok
    A = np.vstack(loops)
    B = np.vstack([np.roll(l, -1, axis=0) for l in loops])
    d = B - A
    L2 = np.maximum((d * d).sum(axis=1), 1e-18)
    for chunk in np.array_split(rest, max(1, len(rest) * len(A) // 2_000_000 + 1)):
        q = pts[chunk]
        t = np.clip(((q[:, None, :] - A[None]) * d[None]).sum(axis=2) / L2[None], 0, 1)
        near = A[None] + t[..., None] * d[None]
        dist = np.sqrt(((q[:, None, :] - near) ** 2).sum(axis=2)).min(axis=1)
        ok[chunk] = dist <= tol
    return ok


def clean(p, eps=1e-4):
    """Drop consecutive duplicates (and a duplicated closing point)."""
    if len(p) < 2:
        return p
    d = np.linalg.norm(np.diff(np.vstack([p, p[:1]]), axis=0), axis=1)
    keep = d > eps
    if not keep.any():
        return p[:1]
    return p[keep]


def orient(p, ccw=True):
    a = signed_area(p)
    if (a > 0) != ccw:
        return p[::-1].copy()
    return p


def nest(loops):
    """Group loops into islands: [(outer, [holes...]), ...].

    Nesting depth by containment decides the role: even depth is an outer
    boundary (made CCW), odd depth a hole (made CW) belonging to the smallest
    loop around it. Islands inside holes are islands of their own.
    """
    if not loops:
        return []
    areas = [abs(signed_area(l)) for l in loops]
    order = sorted(range(len(loops)), key=lambda i: -areas[i])
    samples = [l[0] for l in loops]
    parent = [-1] * len(loops)
    depth = [0] * len(loops)
    for idx_pos, i in enumerate(order):
        # the smallest larger loop containing loop i
        best = -1
        for j in reversed(order[:idx_pos]):
            if areas[j] <= areas[i]:
                continue
            if points_in_polygon(samples[i][None, :], loops[j])[0]:
                best = j
                break
        parent[i] = best
        depth[i] = 0 if best < 0 else depth[best] + 1
    islands = {}
    for i in order:
        if depth[i] % 2 == 0:
            islands[i] = (orient(loops[i], True), [])
    for i in order:
        if depth[i] % 2 == 1 and parent[i] in islands:
            islands[parent[i]][1].append(orient(loops[i], False))
    return [islands[i] for i in order if i in islands]


def right_normals(p):
    """Per-vertex outward normals (right-hand side) of a closed loop."""
    prev = np.roll(p, 1, axis=0)
    nxt = np.roll(p, -1, axis=0)
    t = nxt - prev
    n = np.stack([t[:, 1], -t[:, 0]], axis=1)
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    return n / np.maximum(ln, 1e-12)


def resample(p, spacing, closed=True, corner_deg=35.0):
    """Even spacing along the loop, keeping its sharp corners.

    Fuzzy skin and vertex-group textures need points everywhere, not only
    where the mesh happened to have edges. Corners sharper than corner_deg
    are kept exactly so a box stays a box.
    """
    if len(p) < 2 or spacing <= 0:
        return p.copy()
    pts = np.vstack([p, p[:1]]) if closed else p
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    total = s[-1]
    if total <= 1e-9:
        return p[:1].copy()
    n = max(int(math.ceil(total / spacing)), 3 if closed else 1)
    grid = np.linspace(0.0, total, n, endpoint=not closed)
    if corner_deg and len(p) >= 3:
        a = np.roll(p, 1, axis=0) if closed else p[:-2]
        b = p if closed else p[1:-1]
        c = np.roll(p, -1, axis=0) if closed else p[2:]
        u = b - a
        v = c - b
        nu = np.linalg.norm(u, axis=1)
        nv = np.linalg.norm(v, axis=1)
        cosang = (u * v).sum(axis=1) / np.maximum(nu * nv, 1e-12)
        sharp = np.where(cosang < math.cos(math.radians(corner_deg)))[0]
        if not closed:
            sharp = sharp + 1
        if len(sharp):
            cs = s[sharp]
            # drop grid points too close to a corner, then add the corners
            dist = np.abs(grid[:, None] - cs[None, :]).min(axis=1)
            grid = np.sort(np.concatenate([grid[dist > spacing * 0.35], cs]))
    x = np.interp(grid, s, pts[:, 0])
    y = np.interp(grid, s, pts[:, 1])
    out = np.stack([x, y], axis=1)
    return clean(out) if closed else out


def densify(p, step):
    """An open polyline with extra points so no segment is longer than step;
    every original point (corner) is kept."""
    p = np.asarray(p, float)
    if len(p) < 2 or step <= 0:
        return p.copy()
    d = np.linalg.norm(np.diff(p, axis=0), axis=1)
    k = np.maximum(np.ceil(d / step).astype(np.int64), 1)
    seg = np.repeat(np.arange(len(d)), k)
    t = (np.arange(int(k.sum())) - np.repeat(np.cumsum(k) - k, k)) / np.repeat(k, k)
    out = p[seg] + (p[seg + 1] - p[seg]) * t[:, None]
    return np.vstack([out, p[-1:]])


def resample_count(p, count, closed=True):
    """Exactly count points, evenly by arc length (for matching two loops)."""
    pts = np.vstack([p, p[:1]]) if closed else p
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    grid = np.linspace(0.0, s[-1], count, endpoint=not closed)
    return np.stack([np.interp(grid, s, pts[:, 0]), np.interp(grid, s, pts[:, 1])], axis=1)


def seam_index(p, mode, ref=None, rng=None):
    """Where a closed loop starts.

    REAR: largest Y. FRONT: smallest Y. NEAREST: closest to ref (the previous
    seam, or a seam point). SHARPEST: the most concave corner (hides the
    seam). RANDOM: anywhere.
    """
    if len(p) == 0:
        return 0
    if mode == "FRONT":
        return int(np.argmin(p[:, 1] + p[:, 0] * 1e-6))
    if mode == "REAR":
        return int(np.argmax(p[:, 1] - p[:, 0] * 1e-6))
    if mode == "RANDOM":
        rng = rng or np.random.default_rng(0)
        return int(rng.integers(0, len(p)))
    if mode == "SHARPEST":
        a = np.roll(p, 1, axis=0)
        c = np.roll(p, -1, axis=0)
        u = p - a
        v = c - p
        cross = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
        nu = np.linalg.norm(u, axis=1) * np.linalg.norm(v, axis=1)
        turn = cross / np.maximum(nu, 1e-12)   # <0: concave on a CCW loop
        i = int(np.argmin(turn))
        if turn[i] < -0.2:
            return i
        mode = "NEAREST" if ref is not None else "REAR"
        return seam_index(p, mode, ref)
    if ref is not None:
        d = ((p - np.asarray(ref)[:2]) ** 2).sum(axis=1)
        return int(np.argmin(d))
    return int(np.argmax(p[:, 1]))


def roll_to(p, i):
    return np.roll(p, -int(i), axis=0)


def offset_left(p, d, miter=2.5):
    """Offset a closed loop to its LEFT (into the material) by d.

    Edges move along their left normals; vertices go to the meeting point of
    the two moved edges, clamped at miter * d. Spots where the loop folds over
    itself (an edge that now points backwards) are removed until none are
    left. Returns None when the loop disappears (a wall thinner than 2d).
    """
    p = clean(p)
    if len(p) < 3:
        return None
    a0 = signed_area(p)
    for _ in range(12):
        nxt = np.roll(p, -1, axis=0)
        e = nxt - p
        el = np.linalg.norm(e, axis=1)
        keep = el > 1e-9
        if not keep.all():
            p = p[keep]
            if len(p) < 3:
                return None
            continue
        n = np.stack([-e[:, 1], e[:, 0]], axis=1) / el[:, None]      # left normals of edges
        n_prev = np.roll(n, 1, axis=0)
        m = n + n_prev
        ml = np.linalg.norm(m, axis=1)
        m = m / np.maximum(ml, 1e-12)[:, None]
        cosh = (m * n).sum(axis=1)
        scale = d / np.maximum(cosh, 1.0 / miter)
        q = p + m * scale[:, None]
        # Folded spots: the offset edge points against the original edge.
        qe = np.roll(q, -1, axis=0) - q
        bad = (qe * e).sum(axis=1) <= 0
        if not bad.any():
            break
        # remove the start vertex of each reversed edge (and keep going)
        drop = bad.copy()
        if drop.all():
            return None
        p = p[~drop]
        if len(p) < 3:
            return None
    else:
        return None
    a1 = signed_area(q)
    if a0 == 0 or (a1 > 0) != (a0 > 0) or abs(a1) < (d * d * 0.5):
        return None
    # A loop whose perimeter outgrew the original (on an inward offset of an
    # outer loop) has looped round itself: discard rather than print garbage.
    if a0 > 0 and abs(a1) > abs(a0):
        return None
    return clean(q)


def offset_island(outer, holes, d):
    """Offset an island (outer + holes) into its material by d. Returns a
    list of loops (outer and holes mixed, orientation kept), or []."""
    out = []
    o = offset_left(outer, d)
    if o is None:
        return []
    out.append(o)
    for h in holes:
        hh = offset_left(h, d)
        if hh is not None:
            out.append(hh)
    return out


def scanlines(loops, angle_deg, spacing, phase=0.0):
    """Even-odd scanline intervals of a region, at an angle.

    loops: every boundary of the region (orientation ignored, even-odd fill).
    Returns a list of rows, each a list of (a, b) segment endpoints (2,) in
    the ORIGINAL frame, rows in order and segments left to right.
    """
    if not loops or spacing <= 0:
        return []
    th = math.radians(angle_deg)
    c, s = math.cos(-th), math.sin(-th)
    R = np.array([[c, -s], [s, c]])
    Rinv = R.T
    edges_a, edges_b = [], []
    for l in loops:
        r = l @ R.T
        edges_a.append(r)
        edges_b.append(np.roll(r, -1, axis=0))
    A = np.vstack(edges_a)
    B = np.vstack(edges_b)
    ymin = float(min(A[:, 1].min(), B[:, 1].min()))
    ymax = float(max(A[:, 1].max(), B[:, 1].max()))
    start = math.floor((ymin - phase) / spacing) * spacing + phase + spacing * 0.5
    rows = []
    y = start
    ay, by_ = A[:, 1], B[:, 1]
    ax, bx = A[:, 0], B[:, 0]
    while y < ymax:
        cross = (ay > y) != (by_ > y)
        if cross.any():
            t = (y - ay[cross]) / (by_[cross] - ay[cross])
            xs = np.sort(ax[cross] + t * (bx[cross] - ax[cross]))
            segs = []
            for k in range(0, len(xs) - 1, 2):
                if xs[k + 1] - xs[k] > 1e-6:
                    a = np.array([xs[k], y]) @ Rinv.T
                    b = np.array([xs[k + 1], y]) @ Rinv.T
                    segs.append((a, b))
            if segs:
                rows.append(segs)
        y += spacing
    return rows


class Raster:
    """A boolean picture of a region, to tell solid infill from sparse.

    Pixels are 'cell' wide over a fixed frame shared by all layers, so masks
    of different layers can be combined with plain numpy logic.
    """

    def __init__(self, lo, hi, cell):
        self.lo = np.asarray(lo, float)
        self.cell = float(cell)
        size = np.ceil((np.asarray(hi, float) - self.lo) / self.cell).astype(int) + 2
        self.nx, self.ny = int(max(size[0], 1)), int(max(size[1], 1))

    def empty(self):
        return np.zeros((self.ny, self.nx), bool)

    def fill(self, loops):
        """Even-odd fill of loops at pixel centres, fully vectorised.

        Every edge toggles the parity of the pixels to the right of where it
        crosses each pixel row; a running sum along the row then gives the
        even-odd inside test for all pixels at once.
        """
        img = self.empty()
        if not loops:
            return img
        A = np.vstack(loops)
        B = np.vstack([np.roll(l, -1, axis=0) for l in loops])
        ay, by_ = A[:, 1], B[:, 1]
        ax, bx = A[:, 0], B[:, 0]
        ylo = np.minimum(ay, by_)
        yhi = np.maximum(ay, by_)
        c = self.cell
        # rows whose centre y satisfies ylo <= y < yhi
        j0 = np.ceil((ylo - self.lo[1]) / c - 0.5).astype(np.int64)
        j1 = np.ceil((yhi - self.lo[1]) / c - 0.5).astype(np.int64)
        j0 = np.clip(j0, 0, self.ny)
        j1 = np.clip(j1, 0, self.ny)
        cnt = np.maximum(j1 - j0, 0)
        if cnt.sum() == 0:
            return img
        e = np.repeat(np.arange(len(A)), cnt)
        off = np.arange(cnt.sum()) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        j = j0[e] + off
        y = self.lo[1] + (j + 0.5) * c
        t = (y - ay[e]) / (by_[e] - ay[e])
        x = ax[e] + t * (bx[e] - ax[e])
        k = np.floor((x - self.lo[0]) / c - 0.5).astype(np.int64) + 1
        k = np.clip(k, 0, self.nx)
        tog = np.zeros((self.ny, self.nx + 1), np.int32)
        np.add.at(tog, (j, k), 1)
        img[:] = (np.cumsum(tog, axis=1)[:, :self.nx] % 2) == 1
        return img

    def sample(self, img, pts):
        pts = np.asarray(pts, float).reshape(-1, 2)
        ij = np.floor((pts - self.lo) / self.cell).astype(int)
        ok = (ij[:, 0] >= 0) & (ij[:, 0] < self.nx) & (ij[:, 1] >= 0) & (ij[:, 1] < self.ny)
        out = np.zeros(len(pts), bool)
        out[ok] = img[ij[ok, 1], ij[ok, 0]]
        return out

    @staticmethod
    def dilate(img, steps=1):
        out = img.copy()
        for _ in range(steps):
            o = out.copy()
            o[1:, :] |= out[:-1, :]
            o[:-1, :] |= out[1:, :]
            o[:, 1:] |= out[:, :-1]
            o[:, :-1] |= out[:, 1:]
            out = o
        return out


# --------------------------------------------------------------------------
# Robust offsets: a signed distance field and its iso-lines
# --------------------------------------------------------------------------
#
# Offsetting polygon vertices (miter offset + removing folds) breaks on dense,
# wavy outlines: inner walls vanished in places, loops folded over themselves.
# Here the region is turned into an EXACT signed distance field (distance to
# the nearest boundary edge, computed in a narrow band), and every wall is an
# iso-line of that one field, traced with marching squares. Islands that
# split, holes that merge with the outline, thin spots: all handled by
# construction. Linear interpolation of an exact distance gives sub-cell
# accuracy, so a cell of a fifth of the line width is plenty.

def simplify(p, tol, closed=True):
    """Douglas-Peucker. Keeps index 0 (the seam)."""
    n = len(p)
    if n < 4 or tol <= 0:
        return p
    pts = np.vstack([p, p[:1]]) if closed else p
    keep = np.zeros(len(pts), bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        a, b = pts[i], pts[j]
        ab = b - a
        L = math.hypot(ab[0], ab[1])
        seg = pts[i + 1:j] - a
        if L < 1e-12:
            d = np.hypot(seg[:, 0], seg[:, 1])
        else:
            d = np.abs(seg[:, 0] * ab[1] - seg[:, 1] * ab[0]) / L
        k = int(np.argmax(d))
        if d[k] > tol:
            m = i + 1 + k
            keep[m] = True
            stack.append((i, m))
            stack.append((m, j))
    out = pts[keep]
    return out[:-1] if closed else out


def winding_fill(loops, lo, cell, nx, ny):
    """Nonzero-winding inside test at grid nodes lo + (i, j) * cell.

    Loops carry their orientation (material on the left = CCW outer): the
    union of overlapping shells is inside, as in every slicer.
    """
    img = np.zeros((ny, nx), bool)
    if not loops:
        return img
    A = np.vstack(loops)
    B = np.vstack([np.roll(l, -1, axis=0) for l in loops])
    ay, by_ = A[:, 1], B[:, 1]
    ax, bx = A[:, 0], B[:, 0]
    up = by_ > ay
    ylo = np.minimum(ay, by_)
    yhi = np.maximum(ay, by_)
    j0 = np.clip(np.ceil((ylo - lo[1]) / cell).astype(np.int64), 0, ny)
    j1 = np.clip(np.ceil((yhi - lo[1]) / cell).astype(np.int64), 0, ny)
    cnt = np.maximum(j1 - j0, 0)
    if cnt.sum() == 0:
        return img
    e = np.repeat(np.arange(len(A)), cnt)
    off = np.arange(cnt.sum()) - np.repeat(np.cumsum(cnt) - cnt, cnt)
    j = j0[e] + off
    y = lo[1] + j * cell
    t = (y - ay[e]) / (by_[e] - ay[e])
    x = ax[e] + t * (bx[e] - ax[e])
    k = np.clip(np.ceil((x - lo[0]) / cell).astype(np.int64), 0, nx)
    tog = np.zeros((ny, nx + 1), np.int32)
    np.add.at(tog, (j, k), np.where(up[e], 1, -1).astype(np.int32))
    wind = np.cumsum(tog, axis=1)[:, :nx]
    return wind != 0


def distance_band(loops, lo, cell, nx, ny, r):
    """Exact distance from grid nodes to the nearest edge, within r of an
    edge (elsewhere +inf)."""
    dist = np.full(ny * nx, np.inf)
    A = np.vstack(loops)
    B = np.vstack([np.roll(l, -1, axis=0) for l in loops])
    i0 = np.clip(np.floor((np.minimum(A[:, 0], B[:, 0]) - r - lo[0]) / cell).astype(np.int64), 0, nx - 1)
    i1 = np.clip(np.ceil((np.maximum(A[:, 0], B[:, 0]) + r - lo[0]) / cell).astype(np.int64), 0, nx - 1)
    j0 = np.clip(np.floor((np.minimum(A[:, 1], B[:, 1]) - r - lo[1]) / cell).astype(np.int64), 0, ny - 1)
    j1 = np.clip(np.ceil((np.maximum(A[:, 1], B[:, 1]) + r - lo[1]) / cell).astype(np.int64), 0, ny - 1)
    wi = (i1 - i0 + 1).astype(np.int32)
    cnt = wi.astype(np.int64) * (j1 - j0 + 1)
    # per edge, in the edge's own frame: start relative to the grid origin
    # (in cells), direction (in cells) and 1/|d|^2 -- one row gather per pair
    D = (B - A) / cell
    L2 = (D * D).sum(axis=1)
    inv = np.where(L2 > 0, 1.0 / np.maximum(L2, 1e-30), 0.0)
    ED = np.column_stack([(A[:, 0] - lo[0]) / cell - i0, (A[:, 1] - lo[1]) / cell - j0,
                          D[:, 0], D[:, 1], inv]).astype(np.float32)
    base_idx = (j0 * nx + i0).astype(np.int64)
    # chunks of edges so a chunk holds at most ~3M (edge, node) pairs
    csum = np.cumsum(cnt)
    start = 0
    E = len(A)
    while start < E:
        base = csum[start - 1] if start else 0
        stop = int(np.searchsorted(csum, base + 3_000_000, side="right"))
        stop = max(stop, start + 1)
        idx = np.arange(start, stop)
        c = cnt[idx]
        e = np.repeat(idx, c)
        off = (np.arange(c.sum()) - np.repeat(np.cumsum(c) - c, c)).astype(np.int32)
        wie = wi[e]
        di = off % wie
        dj = off // wie
        g = ED[e]
        # node relative to the edge start, in cells
        px = di - g[:, 0]
        py = dj - g[:, 1]
        t = np.clip((px * g[:, 2] + py * g[:, 3]) * g[:, 4], 0.0, 1.0)
        qx = px - t * g[:, 2]
        qy = py - t * g[:, 3]
        d = np.sqrt(qx * qx + qy * qy)
        np.minimum.at(dist, base_idx[e] + dj.astype(np.int64) * nx + di, d.astype(np.float64) * cell)
        start = stop
    return dist.reshape(ny, nx)


def thin(p, tol, closed=True, passes=12):
    """Vectorised simplification: repeatedly drop every other point lying
    within tol of the line through its neighbours. Keeps index 0."""
    p = np.asarray(p, float)
    for _ in range(passes):
        n = len(p)
        if n < (4 if closed else 3):
            return p
        if closed:
            a = np.roll(p, 1, axis=0)
            c = np.roll(p, -1, axis=0)
        else:
            a = np.vstack([p[:1], p[:-2], p[-1:]])
            c = np.vstack([p[:1], p[2:], p[-1:]])
        ac = c - a
        L = np.hypot(ac[:, 0], ac[:, 1])
        ap = p - a
        dev = np.abs(ap[:, 0] * ac[:, 1] - ap[:, 1] * ac[:, 0]) / np.maximum(L, 1e-12)
        cand = dev < tol
        cand[0] = False
        if not closed:
            cand[-1] = False
        # never two neighbours at once: only odd positions in this pass
        idx = np.nonzero(cand)[0]
        if len(idx) == 0:
            return p
        drop = idx[::2] if len(idx) > 1 else idx
        keep = np.ones(n, bool)
        keep[drop] = False
        # two dropped in a row would not happen with idx[::2] unless the
        # candidates are adjacent: then keep the second of each adjacent pair
        adj = np.nonzero(np.diff(drop) == 1)[0]
        keep[drop[adj + 1]] = True
        p = p[keep]
    return p


def _march(g, lo, cell, mask=None, opens=False, cells=None):
    """Marching squares: the g = 0 iso-line as loops ((n,2) arrays).

    mask (nodes, bool): only cells whose four corners are in the mask are
    traced (clipping a pattern to a region); opens=True also returns the
    chains the clipping cut open, as (loops, opens). cells: optional (jj, ii)
    of the only cells that can hold the line (a narrow band).
    """
    ny, nx = g.shape
    if cells is not None:
        jj, ii = cells
        b00 = g[jj, ii] > 0
        b10 = g[jj, ii + 1] > 0
        b11 = g[jj + 1, ii + 1] > 0
        b01 = g[jj + 1, ii] > 0
        code = (b00.astype(np.uint8) | (b10.astype(np.uint8) << 1)
                | (b11.astype(np.uint8) << 2) | (b01.astype(np.uint8) << 3))
        act = (code != 0) & (code != 15)
        jj, ii, cs = jj[act], ii[act], code[act]
    else:
        ins = g > 0
        code = (ins[:-1, :-1].astype(np.uint8) | (ins[:-1, 1:].astype(np.uint8) << 1)
                | (ins[1:, 1:].astype(np.uint8) << 2) | (ins[1:, :-1].astype(np.uint8) << 3))
        active = (code != 0) & (code != 15)
        if mask is not None:
            active &= mask[:-1, :-1] & mask[:-1, 1:] & mask[1:, 1:] & mask[1:, :-1]
        jj, ii = np.nonzero(active)
        cs = code[jj, ii]
    if len(jj) == 0:
        return ([], []) if opens else []
    v00 = g[jj, ii]
    v10 = g[jj, ii + 1]
    v11 = g[jj + 1, ii + 1]
    v01 = g[jj + 1, ii]
    nh = ny * nx

    def hpt(j, i, a, b):              # edge (j,i)-(j,i+1)
        t = a / (a - b)
        return np.stack([lo[0] + (i + t) * cell, lo[1] + j * cell], axis=1), j * nx + i

    def vpt(j, i, a, b):              # edge (j,i)-(j+1,i)
        t = a / (a - b)
        return np.stack([lo[0] + i * cell, lo[1] + (j + t) * cell], axis=1), nh + j * nx + i

    with np.errstate(divide="ignore", invalid="ignore"):
        e_pts = [hpt(jj, ii, v00, v10), vpt(jj, ii + 1, v10, v11),
                 hpt(jj + 1, ii, v01, v11), vpt(jj, ii, v00, v01)]
    crossed = np.stack([(v00 > 0) != (v10 > 0), (v10 > 0) != (v11 > 0),
                        (v01 > 0) != (v11 > 0), (v00 > 0) != (v01 > 0)], axis=1)
    P_all = np.stack([p for p, _ in e_pts], axis=1)          # (m,4,2)
    K_all = np.stack([k for _, k in e_pts], axis=1)          # (m,4)
    saddle = (cs == 5) | (cs == 10)
    # ordinary cells: the two crossed edges, oriented so that the inside
    # (g > 0) is on the left, judged by the cell's gradient
    ns = np.nonzero(~saddle)[0]
    f = crossed[ns]
    ea = np.argmax(f, axis=1)
    f2 = f.copy()
    f2[np.arange(len(ns)), ea] = False
    eb = np.argmax(f2, axis=1)
    A = P_all[ns, ea]
    B = P_all[ns, eb]
    KA = K_all[ns, ea]
    KB = K_all[ns, eb]
    gx = (v10[ns] - v00[ns]) + (v11[ns] - v01[ns])
    gy = (v01[ns] - v00[ns]) + (v11[ns] - v10[ns])
    d = B - A
    flip = (d[:, 0] * gy - d[:, 1] * gx) < 0
    P0 = [np.where(flip[:, None], B, A)]
    P1 = [np.where(flip[:, None], A, B)]
    K0 = [np.where(flip, KB, KA)]
    K1 = [np.where(flip, KA, KB)]
    sd = np.nonzero(saddle)[0]
    if len(sd):
        centre = (v00[sd] + v10[sd] + v11[sd] + v01[sd]) > 0
        pair_a = (cs[sd] == 5) == centre        # A: (e0,e1),(e2,e3)  B: (e3,e0),(e1,e2)
        corner_xy = {0: (0, 0), 1: (1, 0), 2: (1, 1), 3: (0, 1)}
        corner_v = {0: v00[sd], 1: v10[sd], 2: v11[sd], 3: v01[sd]}
        # the corner each edge pair cuts off: (e0,e1)->v10 (e2,e3)->v01
        # (e3,e0)->v00 (e1,e2)->v11
        for (x0, x1, xc), (y0, y1, yc) in (((0, 1, 1), (3, 0, 0)), ((2, 3, 3), (1, 2, 2))):
            e1 = np.where(pair_a, x0, y0)
            e2 = np.where(pair_a, x1, y1)
            A = P_all[sd, e1]
            B = P_all[sd, e2]
            KA = K_all[sd, e1]
            KB = K_all[sd, e2]
            cxy_a = np.array(corner_xy[xc], float)
            cxy_b = np.array(corner_xy[yc], float)
            cpos = np.where(pair_a[:, None], cxy_a, cxy_b)
            cpos = np.column_stack([lo[0] + (ii[sd] + cpos[:, 0]) * cell,
                                    lo[1] + (jj[sd] + cpos[:, 1]) * cell])
            cval = np.where(pair_a, corner_v[xc], corner_v[yc])
            mid = (A + B) * 0.5
            d = B - A
            to_c = cpos - mid
            left = (d[:, 0] * to_c[:, 1] - d[:, 1] * to_c[:, 0]) > 0
            flip = left != (cval > 0)
            P0.append(np.where(flip[:, None], B, A))
            P1.append(np.where(flip[:, None], A, B))
            K0.append(np.where(flip, KB, KA))
            K1.append(np.where(flip, KA, KB))
    loops, chains = _chain_oriented(np.concatenate(P0), np.concatenate(P1),
                                    np.concatenate(K0), np.concatenate(K1))
    return (loops, chains) if opens else loops


def _chain_oriented(P0, P1, K0, K1):
    """Chain oriented segments (end key of one = start key of the next).
    Returns (closed loops, open chains)."""
    m = len(P0)
    if m == 0:
        return [], []
    order = np.argsort(K0, kind="stable")
    sk = K0[order]
    pos = np.searchsorted(sk, K1)
    pos = np.minimum(pos, m - 1)
    found = sk[pos] == K1
    succ = np.where(found, order[pos], -1)
    has_pred = np.zeros(m, bool)
    has_pred[succ[succ >= 0]] = True
    succ_l = succ.tolist()
    seen = bytearray(m)
    loops, chains = [], []
    for s0 in np.nonzero(~has_pred)[0].tolist():      # open chains from their heads
        idx = []
        s = s0
        while s != -1 and not seen[s]:
            seen[s] = 1
            idx.append(s)
            s = succ_l[s]
        pts = np.vstack([P0[idx], P1[idx[-1]][None, :]])
        if len(pts) >= 2:
            chains.append(pts)
    for s0 in range(m):                               # the rest are cycles
        if seen[s0]:
            continue
        idx = []
        s = s0
        while s != -1 and not seen[s]:
            seen[s] = 1
            idx.append(s)
            s = succ_l[s]
        if len(idx) >= 3:
            loops.append(P0[idx])
    return loops, chains


class Region:
    """One layer's material, ready for offsets at any distance.

    loops: oriented boundary loops (material on the left), overlaps allowed.
    reach: the largest offset that will be asked for.
    """

    def __init__(self, loops, reach, cell=None, max_nodes=4_000_000):
        loops = [l for l in loops if len(l) >= 3]
        if not loops:
            self.ok = False
            return
        self.ok = True
        allp = np.vstack(loops)
        lo = allp.min(axis=0)
        hi = allp.max(axis=0)
        span = hi - lo
        c = cell or 0.08
        c = max(c, math.sqrt(max(span[0] * span[1], 1e-9) / max_nodes))
        # fewer, longer edges where the outline is nearly straight: the
        # distance field costs per edge; 1/20 of a cell is far below what
        # the iso-lines can resolve
        self.loops = [thin(l, c * 0.05) for l in loops]
        self.loops = [l for l in self.loops if len(l) >= 3]
        if not self.loops:
            self.ok = False
            return
        # room for offsets outwards (skirt, brim) as far as the reach
        pad = 3 * c + max(float(reach), 0.0)
        self.lo = lo - pad
        self.cell = c
        self.nx = int(math.ceil((span[0] + 2 * pad) / c)) + 1
        self.ny = int(math.ceil((span[1] + 2 * pad) / c)) + 1
        inside = winding_fill(self.loops, self.lo, c, self.nx, self.ny)
        r = reach + 2 * c
        self.reach = reach
        d = distance_band(self.loops, self.lo, c, self.nx, self.ny, r)
        band = d < r
        big = r * 4 + 1.0
        d = np.minimum(d, big)
        self.field = np.where(inside, d, -d)
        # the outermost ring of nodes is always outside: closed iso-lines
        self.field[0, :] = self.field[-1, :] = -big
        self.field[:, 0] = self.field[:, -1] = -big
        band[0, :] = band[-1, :] = band[:, 0] = band[:, -1] = True
        cb = band[:-1, :-1] | band[:-1, 1:] | band[1:, 1:] | band[1:, :-1]
        self._cells = np.nonzero(cb)

    def offset(self, d, min_area=None, tol=None):
        """Islands [(outer, [holes])] of the region shrunk by d (grown when
        d < 0, up to the reach the region was built for)."""
        if not self.ok:
            return []
        # never exactly on a node value: distances on a grid are often exact
        # multiples of the cell (straight outlines), and a contour through a
        # node can come apart
        dd = d + self.cell * 3.1416e-5
        loops, chains = _march(self.field - dd, self.lo, self.cell, cells=self._cells, opens=True)
        for c in chains:
            # a contour that came back open but nearly closed: close it
            if len(c) >= 3 and np.hypot(*(c[0] - c[-1])) < 2.5 * self.cell:
                loops.append(c[:-1] if np.hypot(*(c[0] - c[-1])) < 1e-9 else c)
        tol = self.cell * 0.05 if tol is None else tol
        out = []
        amin = (self.cell * 2) ** 2 if min_area is None else min_area
        for l in loops:
            l = thin(l, tol)
            if len(l) >= 3 and abs(signed_area(l)) >= amin:
                out.append(l)
        return nest(out)

    def nodes(self):
        """x and y of the grid nodes (1D each)."""
        return (self.lo[0] + np.arange(self.nx) * self.cell,
                self.lo[1] + np.arange(self.ny) * self.cell)

    def sample(self, pts):
        """Signed distance (inside > 0) at points, bilinear. Far away or
        off the grid: a large negative number (outside)."""
        pts = np.asarray(pts, float).reshape(-1, 2)
        if not self.ok:
            return np.full(len(pts), -1e3)
        u = (pts[:, 0] - self.lo[0]) / self.cell
        v = (pts[:, 1] - self.lo[1]) / self.cell
        i0 = np.floor(u).astype(np.int64)
        j0 = np.floor(v).astype(np.int64)
        ok = (i0 >= 0) & (j0 >= 0) & (i0 < self.nx - 1) & (j0 < self.ny - 1)
        out = np.full(len(pts), float(self.field.min()))
        if ok.any():
            i, j = i0[ok], j0[ok]
            fu, fv = u[ok] - i, v[ok] - j
            f = self.field
            out[ok] = (f[j, i] * (1 - fu) * (1 - fv) + f[j, i + 1] * fu * (1 - fv)
                       + f[j + 1, i] * (1 - fu) * fv + f[j + 1, i + 1] * fu * fv)
        return out

    def pattern(self, values, inside_level):
        """Iso-lines (value = 0) of a scalar pattern over this grid, clipped
        to where the region is at least inside_level deep. values: (ny, nx).
        Returns polylines (open chains and closed loops, closed ones with the
        first point repeated)."""
        if not self.ok:
            return []
        mask = self.field >= inside_level
        loops, chains = _march(values + 3.1416e-7, self.lo, self.cell, mask=mask, opens=True)
        out = [np.vstack([l, l[:1]]) for l in loops] + list(chains)
        return [thin(c, self.cell * 0.05, closed=False) for c in out if len(c) >= 2]


def order_paths(starts, ends, cur, reversible=True):
    """Greedy nearest-neighbour order of paths given their start/end points.

    Returns [(index, reversed)]. A reversible path may be entered at either
    end. O(n^2) in numpy, fine for the few thousand paths of a layer.
    """
    n = len(starts)
    if n == 0:
        return []
    S = np.asarray(starts, float)[:, :2]
    E = np.asarray(ends, float)[:, :2]
    used = np.zeros(n, bool)
    cur = np.asarray(cur, float)[:2] if cur is not None else S[0]
    start = cur.copy()
    out = []
    for _ in range(n):
        ds = ((S - cur) ** 2).sum(axis=1)
        ds[used] = np.inf
        if reversible:
            de = ((E - cur) ** 2).sum(axis=1)
            de[used] = np.inf
            i_s = int(np.argmin(ds))
            i_e = int(np.argmin(de))
            if de[i_e] < ds[i_s]:
                out.append((i_e, True))
                used[i_e] = True
                cur = S[i_e]
                continue
        else:
            i_s = int(np.argmin(ds))
        out.append((i_s, False))
        used[i_s] = True
        cur = E[i_s]
    if reversible and 3 <= n <= 600:
        out = _two_opt(out, S, E, start)
    return out


def _two_opt(order, S, E, start, rounds=60):
    """Improve a greedy order: reversing a stretch of it (which also flips
    every path in it) when that shortens the travel. Vectorised over all
    stretches; a few rounds remove the long jumps greedy leaves behind."""
    idx = np.array([i for i, _ in order])
    rev = np.array([r for _, r in order])
    for _ in range(rounds):
        st = np.where(rev[:, None], E[idx], S[idx])      # entry point of each path
        en = np.where(rev[:, None], S[idx], E[idx])      # exit point
        n = len(idx)
        prev_end = np.vstack([start[None, :], en[:-1]])  # where we come from
        nxt_start = np.vstack([st[1:], st[-1:]])
        has_next = np.ones(n, bool)
        has_next[-1] = False
        # reversing i..j: come from prev_end[i] into en[j], leave st[i] to nxt_start[j]
        old = (np.hypot(*(prev_end - st).T)[:, None]
               + np.where(has_next, np.hypot(*(en - nxt_start).T), 0.0)[None, :])
        new = (np.hypot(*(prev_end[:, None, :] - en[None, :, :]).transpose(2, 0, 1))
               + np.where(has_next[None, :],
                          np.hypot(*(st[:, None, :] - nxt_start[None, :, :]).transpose(2, 0, 1)), 0.0))
        gain = old - new
        gain = np.triu(gain, 1)
        k = int(np.argmax(gain))
        i, j = divmod(k, n)
        if gain[i, j] <= 1e-6:
            break
        idx[i:j + 1] = idx[i:j + 1][::-1].copy()
        rev[i:j + 1] = ~rev[i:j + 1][::-1]
    return list(zip(idx.tolist(), rev.tolist()))


def nearest_on_loop(loop, p):
    """Index of the loop vertex nearest p."""
    d = ((loop - np.asarray(p, float)[:2]) ** 2).sum(axis=1)
    return int(np.argmin(d))


def islands_loops(islands):
    out = []
    for o, hs in islands:
        out.append(o)
        out.extend(hs)
    return out


def split_by_mask(a, b, raster, img, want, step):
    """Parts of segment a-b where the mask equals want. Returns [(a, b)]."""
    L = float(np.linalg.norm(b - a))
    if L < 1e-9:
        return []
    n = max(int(L / step), 1)
    t = (np.arange(n) + 0.5) / n
    pts = a[None, :] + (b - a)[None, :] * t[:, None]
    m = raster.sample(img, pts) == want
    out = []
    i = 0
    while i < n:
        if not m[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and m[j + 1]:
            j += 1
        t0 = i / n
        t1 = (j + 1) / n
        out.append((a + (b - a) * t0, a + (b - a) * t1))
        i = j + 1
    return out


def nearest_by_key(cand_xy, cand_key, q_xy, q_key, radius):
    """For every query point, the nearest candidate with the SAME key (e.g.
    the same layer) within 'radius', on a hash grid of radius-sized cells
    (3x3 cells around each query). Returns (index into cand or -1, distance
    or inf). numpy only: no KD-tree in Blender's python."""
    cand_xy = np.asarray(cand_xy, float).reshape(-1, 2)
    q_xy = np.asarray(q_xy, float).reshape(-1, 2)
    nq = len(q_xy)
    best = np.full(nq, -1, np.int64)
    bd = np.full(nq, np.inf)
    if nq == 0 or len(cand_xy) == 0:
        return best, bd
    r = max(float(radius), 1e-6)
    lo = np.minimum(cand_xy.min(axis=0), q_xy.min(axis=0)) - 2 * r
    ci = np.floor((cand_xy - lo) / r).astype(np.int64)
    qi = np.floor((q_xy - lo) / r).astype(np.int64)
    span = int(max(ci.max(), qi.max())) + 3
    ck = (np.asarray(cand_key, np.int64) * span + ci[:, 1]) * span + ci[:, 0]
    order = np.argsort(ck, kind="stable")
    sk = ck[order]
    qk0 = np.asarray(q_key, np.int64)
    for dy in (-1, 0, 1):
        # the three cells of a row are neighbours in key order: one range
        row = (qk0 * span + (qi[:, 1] + dy)) * span + qi[:, 0]
        a = np.searchsorted(sk, row - 1, side="left")
        b = np.searchsorted(sk, row + 1, side="right")
        cnt = b - a
        j = 0
        act = np.nonzero(cnt > 0)[0]
        while len(act):
            ci_ = order[a[act] + j]
            d = np.hypot(*(cand_xy[ci_] - q_xy[act]).T)
            better = d < bd[act]
            bd[act[better]] = d[better]
            best[act[better]] = ci_[better]
            j += 1
            act = act[cnt[act] > j]
    far = bd > r
    best[far] = -1
    bd[far] = np.inf
    return best, bd
