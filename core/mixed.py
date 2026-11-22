"""Mixed prints: a wireframe with SHELL AREAS (a vertex group of the model).

The shell areas are printed as solid walls (planar layers, like Shell
mode), the rest as wireframe (Wire Rings or the mesh's edges). The two are
printed in height order: before the wire pass that climbs to a ring height,
every shell layer up to that height is printed, so

* the shell is never printed under a strut (the strut comes after), and
* the struts keep a clearance from the shell areas: near a shell that
  already stands at the top of the pass, the hot end's flank would hit it.
  The rings run up to the shell and join it (a ring is printed at the
  height the shell has just reached, nothing stands above the nozzle).

Shell walls are the Shell mode walls of the whole model, kept where the
painted patch's own section is near (within the wall thickness). Every run
of both is re-laid through one Builder: each travel lifts over everything
printed so far. No bpy.
"""

import numpy as np

from . import polygons as pg
from . import slicer, wireframe
from .toolpath import Builder, F


class Zone:
    """Where the shell areas are, at any height: the section of the painted
    patch (an open or closed surface) as dense points."""

    def __init__(self, patch_mesh, step=0.4):
        self.mesh = patch_mesh
        self.step = step
        self._cache = {}

    def section(self, z):
        key = round(float(z), 3)
        hit = self._cache.get(key)
        if hit is None:
            zc = min(max(z, self.mesh.lo[2] + 1e-4), self.mesh.hi[2] - 1e-4) \
                if len(self.mesh.t) else z
            loops, chains = self.mesh.slice(zc) if len(self.mesh.t) else ([], [])
            if z < self.mesh.lo[2] - 1e-3 or z > self.mesh.hi[2] + 1e-3:
                loops, chains = [], []
            pts = [pg.densify(np.vstack([l, l[:1]]), self.step) for l in loops]
            pts += [pg.densify(c, self.step) for c in chains]
            hit = np.vstack(pts) if pts else np.zeros((0, 2))
            if len(self._cache) > 4000:
                self._cache.clear()
            self._cache[key] = hit
        return hit

    def near(self, xy, z, radius):
        """Is each point (n,2) within radius of the shell area at height z?"""
        xy = np.asarray(xy, float).reshape(-1, 2)
        P = self.section(z)
        if len(P) == 0 or len(xy) == 0:
            return np.zeros(len(xy), bool)
        j, _ = pg.nearest_by_key(P, np.zeros(len(P), np.int64), xy,
                                 np.zeros(len(xy), np.int64), radius=radius)
        return j >= 0


def _runs(tp, a, b):
    """The printed runs of points a..b-1: (landing index, end index excl.).
    Hop points are dropped: the new Builder makes its own. The landing is
    the last travel point before printed ones (a strut chain lands on its
    first foot with a TRAVEL point: that foot must stay)."""
    out = []
    i = a
    while i < b:
        if tp.travel[i] and (i + 1 >= b or tp.travel[i + 1]):
            i += 1
            continue
        j = i + 1
        while j < b and not tp.travel[j]:
            j += 1
        if j - i >= 2:
            out.append((i, j))
        i = j
    return out


def _append(bld, tp, i, j, state):
    """Points i..j-1 of tp: a fresh travel to i (lifted over everything
    printed when it is long or anything stands higher), then i+1..j-1 as
    they are."""
    p = tp.pos[i]
    last = bld.last
    zmax = state["zmax"]
    if last is None:
        hop = None
    else:
        dist = float(np.linalg.norm(p - last))
        low = max(last[2], p[2])
        if dist < bld.d.get("hop_min", 2.0) and zmax <= low + 1e-6:
            hop = 0.0
        else:
            hop = max(bld.d["zhop"], zmax + bld.d["zhop"] - low)
    count = len(bld.blocks)
    bld.travel_to(p, hop=hop)
    if len(bld.blocks) > count:
        land = bld.blocks[-1]
        land["feature"][-1] = tp.feature[i]
        land["normal"][-1] = tp.normal[i]
        land["pause"][-1] = tp.pause[i]
    sl = slice(i + 1, j)
    k = j - i - 1
    if k > 0:
        bld.blocks.append({
            "pos": tp.pos[sl].copy(), "travel": tp.travel[sl].copy(), "flow": tp.flow[sl].copy(),
            "speed": tp.speed[sl].copy(), "pause": tp.pause[sl].copy(),
            "width": tp.width[sl].copy(), "height": tp.height[sl].copy(),
            "layer": np.full(k, bld.layer, np.int32), "feature": tp.feature[sl].copy(),
            "normal": tp.normal[sl].copy(), "overhang": tp.overhang[sl].copy(),
        })
        bld.last = tp.pos[j - 1].copy()
    state["zmax"] = max(zmax, float(tp.pos[i:j, 2].max()))


def build(mesh, s, zone, edges=None, skip_edge=None, stands=None, progress=None,
          density=None):
    """A mixed print. mesh: the whole model (TriMesh); zone: Zone of the
    shell areas; edges: (verts, edges) for a mesh-edge lattice, else Wire
    Rings. skip_edge: edges inside the shell areas (left out); stands:
    nodes on the shell areas (edges may start there). density: a
    wireframe.DensityField (painted wire density) or None.

    Rings: the wire gets denser towards the shell areas over mix_blend mm
    (shorter struts, partial rings in between: a gradient into the solid),
    and every ring runs a line width into the shell's walls, so wire and
    shell are one part."""
    w = float(s["line_width"])
    walls = max(int(s.get("mix_walls", 2)), 1)
    keep_d = walls * w + 0.5 * w
    profile, _ = wireframe.parse_profile(s.get("nozzle_profile") or [])
    H = max(float(s.get("wire_height", 5.0)), 0.3)
    clear = wireframe.cone_radius(profile, H) + keep_d
    blend = max(float(s.get("mix_blend", 0.0)), 0.0)

    # ---- the shell areas: Shell mode walls, kept near the patch
    shell_s = dict(s, mode="SHELL", walls=walls, bottom_layers=0, adhesion="NONE",
                   support=False)
    shell = slicer.build_layers(mesh, shell_s, (lambda f, t: progress(0.4 * f, t)) if progress else None)
    keep = np.zeros(len(shell.pos), bool)
    lz = shell.meta.get("layer_z", [])
    for li in range(int(shell.layer.max()) + 1 if len(shell.pos) else 0):
        m = np.nonzero((shell.layer == li) & (shell.feature != F["TRAVEL"]))[0]
        if len(m) and li < len(lz):
            keep[m] = zone.near(shell.pos[m, :2], lz[li], keep_d)
    # a point is kept with the segment arriving at it only if its
    # predecessor is kept too: cut pieces start with a dry move
    cut = shell.subset(keep)
    idx = np.nonzero(keep)[0]
    if len(idx):
        gap = np.ones(len(idx), bool)
        gap[1:] = (idx[1:] != idx[:-1] + 1)
        cut.travel = cut.travel | gap

    # ---- the wire, clear of the shell areas
    def blocked(xy, z, dz=None):
        """No strut within the hot end's reach of the shell that already
        stands to z (a strut dz tall)."""
        r = (wireframe.cone_radius(profile, dz) + keep_d) if dz is not None else clear
        return zone.near(xy, z, r)

    # the densest ring height (as rings_path works it out) and, per
    # halving, how close to the shell a strut of that height may stand
    from . import wiregrid
    steps = wiregrid.density_levels(s)
    M = len(steps) - 1
    fits = [wireframe.cone_radius(profile, st) + keep_d for st in steps]

    def dens(xy, z):
        d = density.at(xy, z) if density is not None else np.zeros(len(xy))
        if blend > 0 and M > 0:
            P = zone.section(z)
            if len(P):
                _, dist = pg.nearest_by_key(P, np.zeros(len(P), np.int64), xy,
                                            np.zeros(len(xy), np.int64),
                                            radius=max(blend + keep_d, fits[0]))
                d = np.maximum(d, np.clip(1.0 - (dist - keep_d) / blend, 0.0, 1.0))
                # near the shell: at least dense enough for a strut to fit
                for m in range(M, 0, -1):
                    d = np.where(dist < fits[m - 1], np.maximum(d, m / M), d)
        return d

    lh = float(s["layer_height"])

    def resting(xy, z):
        """A ring lies on a shell area when the shell's top is at most
        ~1.5 mm under it (a ring height rarely meets the top exactly)."""
        out = np.zeros(len(xy), bool)
        for dz in np.arange(lh * 0.5, max(1.5, 2 * lh) + 1e-6, lh):
            out |= zone.near(xy, z - dz, keep_d)
        return out

    if edges is not None:
        V, E = edges
        wire = wireframe.edges_path(V, E, s, skip_edge=skip_edge, stands=stands)
        zmin = float(np.asarray(V)[:, 2].min())
        pass_top = [zmin + (k + 1) * H for k in range(int(wire.layer.max()) + 1 if len(wire.pos) else 0)]
    else:
        # rings stop a line width INSIDE the shell's walls: they join
        ring_cut = max(keep_d - w, 0.5 * w)
        wire = wireframe.rings_path(mesh, s, blocked=blocked, resting=resting,
                                    cut=lambda xy, z: zone.near(xy, z, ring_cut),
                                    solid=lambda xy, z: zone.near(xy, z, keep_d + w),
                                    density=dens if (density is not None or blend > 0) else None)
        pass_top = list(wire.meta.get("layer_z", []))

    # ---- one path, in height order
    bld = Builder({"width": w, "height": s["layer_height"], "speed": s["speed_wall"],
                   "travel_speed": s["travel_speed"], "zhop": max(s.get("zhop", 0.0), 0.4),
                   "hop_min": s.get("hop_min", 2.0)})
    state = {"zmax": -1e9}
    shell_layers = []
    if len(cut.pos):
        for li in np.unique(cut.layer):
            r = np.nonzero(cut.layer == li)[0]
            shell_layers.append((lz[li] if li < len(lz) else float(cut.pos[r, 2].max()),
                                 int(r[0]), int(r[-1]) + 1))
    wire_passes = []
    for k in range(int(wire.layer.max()) + 1 if len(wire.pos) else 0):
        r = np.nonzero(wire.layer == k)[0]
        if len(r):
            top = pass_top[k] if k < len(pass_top) else float(wire.pos[r, 2].max())
            wire_passes.append((top, int(r[0]), int(r[-1]) + 1))
    si = 0
    layer = 0
    for top, a, b in wire_passes:
        while si < len(shell_layers) and shell_layers[si][0] <= top + 1e-6:
            bld.layer = layer
            _, sa, sb = shell_layers[si]
            for i, j in _runs(cut, sa, sb):
                _append(bld, cut, i, j, state)
            layer += 1
            si += 1
        bld.layer = layer
        for i, j in _runs(wire, a, b):
            _append(bld, wire, i, j, state)
        layer += 1
    while si < len(shell_layers):
        bld.layer = layer
        _, sa, sb = shell_layers[si]
        for i, j in _runs(cut, sa, sb):
            _append(bld, cut, i, j, state)
        layer += 1
        si += 1
    tp = bld.build({"mode": "MIXED", "warnings": list(wire.meta.get("warnings", []))})
    n_shell = int((tp.printing() & np.isin(tp.feature, [F["OUTER"], F["INNER"]])).sum())
    if n_shell == 0:
        tp.meta["warnings"].append("The shell areas are empty: paint the vertex group on the "
                                   "faces that should print solid")
    wireframe._wire_status(tp, s, f"Mixed: wireframe + shell areas ({walls} wall(s)), "
                                  f"struts kept {clear:.1f} mm from the shell")
    return tp
