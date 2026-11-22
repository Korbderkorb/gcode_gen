"""Support under overhangs: NORMAL (columns of lines) or TREE (branches).

Everything works on boolean pictures of the layers (pg.Raster, one frame for
all layers), so unions, differences and growing are plain numpy:

    model_L    the model's section at layer L
    need_L     what of layer L hangs further out than the overhang angle
               allows past layer L-1 (it needs something underneath)

NORMAL: the need of every layer is carried straight down as a column (a
union, so it widens as more overhangs join), kept xy_gap away from the
model, and stopped z_gap layers above any model surface it would land on
(or dropped entirely where the model is anywhere below, with bed_only).
The top interface_layers of a column print dense.

TREE: tips are spread over the need areas; going down layer by layer every
branch leans (at most branch_angle from vertical) towards its neighbours,
away from the model, and branches that meet merge. A branch's radius grows
as it goes down. Each layer of the tree is the union of the branch discs:
one wall around it and sparse lines inside; tips print dense.

The result per layer is plain 2D geometry (walls, lines, dense lines);
slicer.py prints it before the model's own lines of that layer. No bpy.
"""

import math

import numpy as np

from . import polygons as pg


# --------------------------------------------------------------------------
# Picture helpers
# --------------------------------------------------------------------------

def _step(out, diag):
    o = out.copy()
    o[1:, :] |= out[:-1, :]
    o[:-1, :] |= out[1:, :]
    o[:, 1:] |= out[:, :-1]
    o[:, :-1] |= out[:, 1:]
    if diag:
        o[1:, 1:] |= out[:-1, :-1]
        o[:-1, :-1] |= out[1:, 1:]
        o[1:, :-1] |= out[:-1, 1:]
        o[:-1, 1:] |= out[1:, :-1]
    return o


def grow(img, cells):
    """Grow a mask by about 'cells' pixels (4- and 8-neighbour steps in turn:
    close to a disc)."""
    out = img
    for i in range(int(round(max(cells, 0)))):
        out = _step(out, i % 2 == 1)
    return out


def shrink(img, cells):
    return ~grow(~img, cells)


def distance_cells(img, cap):
    """Approximate distance (in pixels, up to cap) of every pixel to the
    nearest True pixel of img (0 inside)."""
    d = np.full(img.shape, float(cap), np.float32)
    cur = img.copy()
    d[cur] = 0.0
    for k in range(1, int(cap) + 1):
        nxt = _step(cur, k % 2 == 0)
        new = nxt & ~cur
        if not new.any():
            break
        d[new] = k
        cur = nxt
    return d


def _speckles(img):
    """Pixels with no neighbour at all (rounding noise of the fill)."""
    n = np.zeros(img.shape, np.int8)
    p = np.pad(img, 1).astype(np.int8)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dx or dy:
                n += p[1 + dy:p.shape[0] - 1 + dy, 1 + dx:p.shape[1] - 1 + dx]
    return img & (n == 0)


def outline(raster, mask, inset=0.0):
    """Boundary loops (2D, material on the left) of a mask's pixels, moved
    'inset' mm inwards; the pixel steps are smoothed (3x3 blur)."""
    if inset > 0:
        mask = shrink(mask, int(round(inset / raster.cell)))
    if not mask.any():
        return []
    g = np.pad(mask, 2).astype(np.float32)
    b = g.copy()
    b[1:-1, 1:-1] = (g[:-2, :-2] + g[:-2, 1:-1] + g[:-2, 2:] + g[1:-1, :-2] + g[1:-1, 1:-1]
                     + g[1:-1, 2:] + g[2:, :-2] + g[2:, 1:-1] + g[2:, 2:]) / 9.0
    lo = raster.lo + 0.5 * raster.cell - 2 * raster.cell
    loops = pg._march(b - 0.5 + 1e-4, lo, raster.cell)
    out = []
    for l in loops:
        l = pg.simplify(l, raster.cell * 0.3)
        if len(l) >= 3 and abs(pg.signed_area(l)) > (2 * raster.cell) ** 2:
            out.append(l)
    return out


def scan_lines(raster, mask, spacing, axis, inset, phase=0.0):
    """Straight lines across the mask every 'spacing' mm (rows of pixels),
    along X (axis 0) or Y (axis 1), ends pulled in by 'inset'. Returns
    (segments [(2,2)], angle) for slicer.zigzag_chains."""
    c = raster.cell
    img = mask if axis == 0 else mask.T
    n_rows = img.shape[0]
    step = max(int(round(spacing / c)), 1)
    start = int(round(phase / c)) % step
    rows = np.arange(start, n_rows, step)
    segs = []
    lo_run = raster.lo[0] if axis == 0 else raster.lo[1]
    lo_row = raster.lo[1] if axis == 0 else raster.lo[0]
    for j in rows:
        r = img[j]
        if not r.any():
            continue
        d = np.diff(np.concatenate([[0], r.astype(np.int8), [0]]))
        s0 = np.nonzero(d == 1)[0]
        s1 = np.nonzero(d == -1)[0]
        y = lo_row + (j + 0.5) * c
        for a, b in zip(s0, s1):
            x0 = lo_run + a * c + inset
            x1 = lo_run + b * c - inset
            if x1 - x0 < 2 * inset:
                continue
            if axis == 0:
                segs.append(np.array([[x0, y], [x1, y]]))
            else:
                segs.append(np.array([[y, x0], [y, x1]]))
    return segs, (0.0 if axis == 0 else 90.0)


# --------------------------------------------------------------------------
# Where support is needed
# --------------------------------------------------------------------------

class Plan:
    """The support of a whole print, as pictures per layer."""

    def __init__(self, layer_loops, zs, s):
        self.s = s
        self.zs = np.asarray(zs, float)
        self.nl = len(layer_loops)
        w = float(s["line_width"])
        self.w = w
        allp = [l for ls in layer_loops for l in ls if len(l)]
        if not allp:
            self.raster = None
            return
        P = np.vstack(allp)
        margin = 3.0 * w + float(s.get("support_xy_gap", 0.8)) + 2.0
        lo = P.min(axis=0) - margin
        hi = P.max(axis=0) + margin
        cell = max(w * 0.5, float((hi - lo).max()) / 900.0)
        self.raster = R = pg.Raster(lo, hi, cell)
        self.model = [R.fill(ls) if ls else R.empty() for ls in layer_loops]

    def need(self):
        """need_L per layer (layer 0 stands on the bed: nothing)."""
        R = self.raster
        s = self.s
        ang = math.radians(min(max(float(s.get("support_angle", 50.0)), 0.0), 89.0))
        h = float(s["layer_height"])
        out = [R.empty()]
        for L in range(1, self.nl):
            # (adaptive layers: each layer's own height)
            hl = float(self.zs[L] - self.zs[L - 1]) if len(self.zs) > L else h
            r_cells = max(1, int(round(max(hl, 1e-3) * math.tan(ang) / R.cell)))
            n = self.model[L] & ~grow(self.model[L - 1], r_cells)
            n &= ~_speckles(n)
            if n.any():
                # where a step out is too steep, the whole step needs support,
                # not just what sticks out past the allowance: else every
                # layer adds a thin ring that never touches the next one
                n |= self.model[L] & ~self.model[L - 1] & grow(n, r_cells + 1)
            out.append(n)
        return out

    def normal(self):
        """(support, interface) masks per layer for NORMAL support."""
        R = self.raster
        s = self.s
        nl = self.nl
        need = self.need()
        gap = max(int(s.get("support_z_gap", 1)), 0)
        xy = int(math.ceil(float(s.get("support_xy_gap", 0.8)) / R.cell))
        bed_only = bool(s.get("support_bed_only", False))
        keep_off = [grow(m, xy) if m.any() else m for m in self.model]
        below = []
        acc = R.empty()
        for L in range(nl):
            below.append(acc.copy())             # model anywhere under layer L
            acc |= keep_off[L]
        A = R.empty()
        sup = [R.empty() for _ in range(nl)]
        for L in range(nl - 1, -1, -1):
            up = L + gap + 1
            if up < nl:
                A |= need[up]
            A &= ~self.model[L]                  # a column ends on the model
            S = A & ~keep_off[L]
            if bed_only:
                S &= ~below[L]
            for k in range(1, gap + 1):          # stay z_gap above a surface under it
                if L - k >= 0:
                    S &= ~self.model[L - k]
            sup[L] = S
        n_if = max(int(s.get("support_interface", 2)), 0)
        inter = []
        for L in range(nl):
            if n_if == 0:
                inter.append(R.empty())
                continue
            cont = sup[L].copy()
            for k in range(1, n_if + 1):
                cont &= sup[L + k] if L + k < nl else R.empty()
            inter.append(sup[L] & ~cont)
        return sup, inter

    def tree(self):
        """(support, interface) masks per layer for TREE support, plus the
        number of branches that found no way down (bed_only)."""
        R = self.raster
        s = self.s
        nl = self.nl
        c = R.cell
        h = float(s["layer_height"])
        need = self.need()
        gap = max(int(s.get("support_z_gap", 1)), 0)
        xy = float(s.get("support_xy_gap", 0.8))
        bed_only = bool(s.get("support_bed_only", False))
        lean = h * math.tan(math.radians(min(max(float(s.get("tree_angle", 40.0)), 0.0), 75.0)))
        r_tip = max(float(s.get("tree_tip", 1.6)) * 0.5, self.w)
        grow_r = h * math.tan(math.radians(min(max(float(s.get("tree_growth", 4.0)), 0.0), 30.0)))
        r_max = max(float(s.get("tree_max", 8.0)) * 0.5, r_tip)
        tip_sp = max(float(s.get("tree_spacing", 5.0)), 2 * r_tip)
        n_if = max(int(s.get("support_interface", 2)), 0)
        X = np.zeros(0)
        Y = np.zeros(0)
        Rr = np.zeros(0)
        age = np.zeros(0, np.int64)
        sup = [R.empty() for _ in range(nl)]
        inter = [R.empty() for _ in range(nl)]
        lost = 0
        xs = R.lo[0] + (np.arange(R.nx) + 0.5) * c
        ys = R.lo[1] + (np.arange(R.ny) + 0.5) * c
        step = max(int(round(tip_sp / c)), 1)
        cap = int(math.ceil((r_max + xy + lean * 2) / c)) + 2
        for L in range(nl - 1, -1, -1):
            up = L + gap + 1
            # ---- new tips under this layer's overhangs (where no branch is)
            if up < nl and need[up].any():
                nd = need[up].copy()
                if len(X):
                    nd &= ~self._discs(X, Y, Rr)
                if nd.any():
                    jj, ii = np.nonzero(nd)
                    on = ((jj % step) == step // 2) & ((ii % step) == step // 2)
                    pick = set(zip(jj[on].tolist(), ii[on].tolist()))
                    covered = self._discs(xs[ii[on]], ys[jj[on]], np.full(on.sum(), tip_sp * 0.5)) \
                        if on.any() else R.empty()
                    rest = nd & ~covered
                    # what the grid missed (thin slivers, small patches): a
                    # finer grid, then single tips for anything still left
                    half = max(step // 2, 1)
                    for _ in range(40):
                        if not rest.any():
                            break
                        j2, i2 = np.nonzero(rest)
                        fine = ((j2 % half) == 0) & ((i2 % half) == 0)
                        if fine.any() and _ == 0:
                            j2, i2 = j2[fine], i2[fine]
                        else:
                            j2, i2 = j2[len(j2) // 2:len(j2) // 2 + 1], i2[len(i2) // 2:len(i2) // 2 + 1]
                        pick.update(zip(j2.tolist(), i2.tolist()))
                        rest &= ~self._discs(xs[i2], ys[j2], np.full(len(i2), tip_sp * 0.5))
                    if pick:
                        pj = np.array([p[0] for p in pick])
                        pi = np.array([p[1] for p in pick])
                        X = np.concatenate([X, xs[pi]])
                        Y = np.concatenate([Y, ys[pj]])
                        Rr = np.concatenate([Rr, np.full(len(pi), r_tip)])
                        age = np.concatenate([age, np.zeros(len(pi), np.int64)])
            if len(X) == 0:
                continue
            # ---- this layer: the discs, never into the model
            keep_off = grow(self.model[L], int(math.ceil(xy / c)))
            disc = self._discs(X, Y, Rr) & ~keep_off
            for k in range(1, gap + 1):
                if L - k >= 0:
                    disc &= ~self.model[L - k]
            sup[L] = disc
            young = age < n_if
            if young.any():
                inter[L] = self._discs(X[young], Y[young], Rr[young]) & disc
            if L == 0:
                break
            # ---- step down: lean towards the neighbours, away from the model
            below = self.model[L - 1]
            if below.any():
                dist = distance_cells(below, cap) * c
                gy, gx = np.gradient(dist)
            else:
                dist = None
            tx, ty = self._towards_neighbours(X, Y, Rr, tip_sp * 4.0)
            dx, dy = tx - X, ty - Y
            ln = np.hypot(dx, dy)
            f = np.minimum(1.0, lean * 0.9 / np.maximum(ln, 1e-9))
            nX, nY = X + dx * f, Y + dy * f
            alive = np.ones(len(X), bool)
            if dist is not None:
                ii = np.clip(((nX - R.lo[0]) / c).astype(int), 0, R.nx - 1)
                jj = np.clip(((nY - R.lo[1]) / c).astype(int), 0, R.ny - 1)
                clear = Rr + xy
                hit = dist[jj, ii] < clear
                if hit.any():
                    # push out along the distance field, as far as the lean allows
                    for _ in range(3):
                        g = np.column_stack([gx[jj, ii], gy[jj, ii]])
                        gl = np.hypot(g[:, 0], g[:, 1])
                        mv = np.where(hit, lean / np.maximum(gl, 1e-9), 0.0)
                        nX = nX + g[:, 0] * mv * 0.5
                        nY = nY + g[:, 1] * mv * 0.5
                        ii = np.clip(((nX - R.lo[0]) / c).astype(int), 0, R.nx - 1)
                        jj = np.clip(((nY - R.lo[1]) / c).astype(int), 0, R.ny - 1)
                        hit = dist[jj, ii] < clear
                        if not hit.any():
                            break
                    on_model = below[jj, ii]
                    # a branch that cannot get past: it stands on the model
                    # (it ends here), or with bed_only it is lost
                    if bed_only:
                        lost += int(hit.sum())
                    alive &= ~(hit & (on_model | bed_only | (dist[jj, ii] < Rr * 0.5)))
                    # a branch that only grazes: shrink it so it fits
                    graze = hit & alive
                    Rr = np.where(graze, np.maximum(dist[jj, ii] - xy, self.w), Rr)
            X, Y, Rr, age = nX[alive], nY[alive], Rr[alive], age[alive] + 1
            # ---- merge branches that touch, grow the rest
            X, Y, Rr, age = self._merge(X, Y, Rr, age)
            Rr = np.minimum(Rr + grow_r, r_max)
        return sup, inter, lost

    # -- tree helpers
    _stamps = {}

    def _discs(self, X, Y, Rr):
        """Union of discs, stamped all at once per radius (in half pixels)."""
        R = self.raster
        img = R.empty()
        c = R.cell
        X, Y, Rr = np.atleast_1d(X), np.atleast_1d(Y), np.atleast_1d(Rr)
        if len(X) == 0:
            return img
        ci = np.floor((X - R.lo[0]) / c).astype(np.int64)
        cj = np.floor((Y - R.lo[1]) / c).astype(np.int64)
        key = np.round(Rr / c * 2).astype(np.int64)
        for k in np.unique(key):
            st = self._stamps.get(k)
            if st is None:
                r = k * 0.5
                n = int(math.ceil(r)) + 1
                oy, ox = np.mgrid[-n:n + 1, -n:n + 1]
                m = ox * ox + oy * oy <= r * r + 0.25
                st = (oy[m], ox[m])
                self._stamps[k] = st
            sel = key == k
            jj = (cj[sel][:, None] + st[0][None, :]).ravel()
            ii = (ci[sel][:, None] + st[1][None, :]).ravel()
            ok = (jj >= 0) & (jj < R.ny) & (ii >= 0) & (ii < R.nx)
            img[jj[ok], ii[ok]] = True
        return img

    @staticmethod
    def _towards_neighbours(X, Y, Rr, reach):
        """Where each branch would like to go: the weighted middle of the
        branches within reach (itself included), so groups draw together."""
        n = len(X)
        if n < 2:
            return X.copy(), Y.copy()
        key_x = np.floor(X / reach).astype(np.int64)
        key_y = np.floor(Y / reach).astype(np.int64)
        wgt = Rr * Rr
        sx = np.zeros(n)
        sy = np.zeros(n)
        sw = np.zeros(n)
        cells = {}
        for i, k in enumerate(zip(key_x.tolist(), key_y.tolist())):
            cells.setdefault(k, []).append(i)
        for k, idx in cells.items():
            idx = np.array(idx)
            near = []
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    near += cells.get((k[0] + dx, k[1] + dy), [])
            near = np.array(near)
            d2 = (X[idx, None] - X[None, near]) ** 2 + (Y[idx, None] - Y[None, near]) ** 2
            m = (d2 <= reach * reach) * wgt[None, near]
            sx[idx] = (m * X[None, near]).sum(1)
            sy[idx] = (m * Y[None, near]).sum(1)
            sw[idx] = m.sum(1)
        return sx / np.maximum(sw, 1e-12), sy / np.maximum(sw, 1e-12)

    @staticmethod
    def _merge(X, Y, Rr, age):
        """Branches that touch become one (a little thicker)."""
        n = len(X)
        if n < 2:
            return X, Y, Rr, age
        order = np.argsort(-Rr)
        X, Y, Rr, age = X[order], Y[order], Rr[order], age[order]
        reach = float(Rr.max())
        kx = np.floor(X / reach).astype(np.int64)
        ky = np.floor(Y / reach).astype(np.int64)
        cells = {}
        for i, k in enumerate(zip(kx.tolist(), ky.tolist())):
            cells.setdefault(k, []).append(i)
        gone = np.zeros(n, bool)
        for i in range(n):
            if gone[i]:
                continue
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for j in cells.get((kx[i] + dx, ky[i] + dy), ()):
                        if j <= i or gone[j]:
                            continue
                        if math.hypot(X[i] - X[j], Y[i] - Y[j]) < 0.9 * (Rr[i] + Rr[j]):
                            wi, wj = Rr[i] ** 2, Rr[j] ** 2
                            X[i] = (X[i] * wi + X[j] * wj) / (wi + wj)
                            Y[i] = (Y[i] * wi + Y[j] * wj) / (wi + wj)
                            Rr[i] = max(Rr[i], Rr[j]) + 0.3 * min(Rr[i], Rr[j])
                            age[i] = min(age[i], age[j])
                            gone[j] = True
        k = ~gone
        return X[k], Y[k], Rr[k], age[k]


# --------------------------------------------------------------------------
# From pictures to lines
# --------------------------------------------------------------------------

def layer_paths(raster, sup, inter, li, s, tree=False):
    """What to print for one layer of support: {"walls": [loops],
    "sets": [infill sets], "dense": [infill sets]} (2D)."""
    w = float(s["line_width"])
    out = {"walls": [], "sets": [], "dense": [], "outline": []}
    if not sup.any():
        return out
    body = sup & ~inter
    out["outline"] = outline(raster, sup)
    n_walls = int(s.get("support_walls", 1 if tree else 0))
    if n_walls > 0:
        for k in range(n_walls):
            out["walls"] += outline(raster, sup, (k + 0.5) * w)
        body = shrink(body, int(round(n_walls * w / raster.cell)))
        # a pixel less for the dense top: a tree's tips are small discs
        inner_if = shrink(inter, max(int(round(n_walls * w / raster.cell)) - 1, 0))
    else:
        inner_if = inter
    dens = min(max(float(s.get("support_density", 0.15)), 0.02), 1.0)
    cross = s.get("support_pattern", "CROSS") == "CROSS"
    axis = (li % 2) if cross else 0
    if body.any():
        segs, ang = scan_lines(raster, body, w / dens, axis, 0.5 * w, phase=0.0)
        if segs:
            out["sets"].append({"angle": ang, "sp": w / dens, "segs": segs})
    if inner_if.any():
        di = min(max(float(s.get("support_interface_density", 0.8)), 0.1), 1.0)
        segs, ang = scan_lines(raster, inner_if, w / di, 1 - axis if cross else 1, 0.5 * w)
        if segs:
            out["dense"].append({"angle": ang, "sp": w / di, "segs": segs})
    return out


def build(layer_loops, zs, s):
    """Per layer the support's paths (see layer_paths), plus a report."""
    plan = Plan(layer_loops, zs, s)
    nl = len(layer_loops)
    empty = {"walls": [], "sets": [], "dense": [], "outline": []}
    if plan.raster is None:
        return [dict(empty) for _ in range(nl)], {"layers": 0}
    tree = s.get("support_type", "NORMAL") == "TREE"
    if tree:
        sup, inter, lost = plan.tree()
    else:
        sup, inter = plan.normal()
        lost = 0
    out = [layer_paths(plan.raster, sup[L], inter[L], L, s, tree) for L in range(nl)]
    area = float(sum(m.sum() for m in sup)) * plan.raster.cell ** 2
    rep = {"layers": int(sum(1 for m in sup if m.any())), "area_mm2": area, "lost": lost,
           "masks": (sup, inter), "raster": plan.raster}
    return out, rep
