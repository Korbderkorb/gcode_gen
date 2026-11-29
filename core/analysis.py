"""Step 1, Analyze: what the model is before anything is sliced.

Numbers a slicer would show before slicing, plus the ones that matter for
toolpath design: overhang distribution (does a shell print stand up?),
cross-section area along the height (where a spiral will bulge or pinch), and
mesh health (a spiral needs one closed section per layer).

No bpy in here.
"""

import math

import numpy as np

from . import polygons as pg
from .slicer import TriMesh, section_profile


def analyze(verts, tris, s=None, profile_samples=64):
    s = s or {}
    v = np.asarray(verts, float).reshape(-1, 3)
    t = np.asarray(tris, np.int64).reshape(-1, 3)
    out = {"verts": len(v), "tris": len(t)}
    if len(v) == 0 or len(t) == 0:
        out["empty"] = True
        return out
    lo, hi = v.min(axis=0), v.max(axis=0)
    out["bbox_min"] = lo.tolist()
    out["bbox_max"] = hi.tolist()
    out["size"] = (hi - lo).tolist()
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    cr = np.cross(b - a, c - a)
    dbl = np.linalg.norm(cr, axis=1)
    out["area"] = float(dbl.sum() * 0.5)
    vol = float((a * np.cross(b, c)).sum() / 6.0)
    out["volume"] = abs(vol)
    out["inside_out"] = vol < 0
    # edges: manifold check
    e = np.vstack([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    e.sort(axis=1)
    key = e[:, 0] * len(v) + e[:, 1]
    _, counts = np.unique(key, return_counts=True)
    out["boundary_edges"] = int((counts == 1).sum())
    out["nonmanifold_edges"] = int((counts > 2).sum())
    out["watertight"] = out["boundary_edges"] == 0 and out["nonmanifold_edges"] == 0
    out["degenerate"] = int((dbl < 1e-12).sum())
    # overhangs: angle between face normal and straight down
    n = cr / np.maximum(dbl, 1e-12)[:, None]
    if out["inside_out"]:
        n = -n
    down = np.degrees(np.arccos(np.clip(-n[:, 2], -1, 1)))   # 0 = facing straight down
    fa = dbl * 0.5
    zc = (a[:, 2] + b[:, 2] + c[:, 2]) / 3.0
    on_bed = zc < lo[2] + 0.2
    limit = float(s.get("overhang_angle", 45.0))
    over = (down < (90.0 - limit)) & ~on_bed
    out["overhang_area"] = float(fa[over].sum())
    out["overhang_share"] = float(fa[over].sum() / max(out["area"], 1e-9))
    hist, edges = np.histogram(down[~on_bed], bins=18, range=(0, 180), weights=fa[~on_bed])
    out["angle_hist"] = hist.tolist()
    out["overhang_limit"] = limit
    # overhang angle measured from the vertical: 0 = a vertical wall,
    # 90 = a flat ceiling (a bridge). Only faces looking down count.
    ov_ang = np.where(down < 90.0, 90.0 - down, 0.0)
    ov_ang[on_bed] = 0.0
    out["face_overhang"] = ov_ang.astype(np.float32)
    bands = []
    for a0, a1, label in ((limit, 60.0, "steep"), (60.0, 75.0, "severe"), (75.0, 90.1, "bridge")):
        a0 = min(a0, a1)
        m = (ov_ang > a0) & (ov_ang <= a1)
        bands.append({"from": a0, "to": min(a1, 90.0), "label": label,
                      "area": float(fa[m].sum())})
    out["overhang_bands"] = bands
    out["max_overhang"] = float(ov_ang.max()) if len(ov_ang) else 0.0
    if over.any():
        zo = zc[over]
        out["overhang_z"] = (float(zo.min()), float(zo.max()))
    else:
        out["overhang_z"] = None
    # needs supports? some area well past the limit, not only a sliver
    severe = fa[(ov_ang > max(limit, 55.0))].sum()
    out["needs_support"] = bool(severe > max(25.0, out["area"] * 0.005))
    # footprint and sections
    mesh = TriMesh(v, t)
    zs, areas = section_profile(mesh, profile_samples)
    out["section_z"] = zs.tolist()
    out["section_area"] = areas.tolist()
    first = mesh.slice(lo[2] + min(0.1, (hi[2] - lo[2]) * 0.5))[0]
    isl = pg.nest(first)
    out["footprint"] = float(sum(abs(pg.signed_area(o)) - sum(abs(pg.signed_area(h)) for h in hs)
                                 for o, hs in isl))
    out["islands_bottom"] = len(isl)
    # contact with the bed relative to the model's size: a ball on a point
    bb_area = max((hi[0] - lo[0]) * (hi[1] - lo[1]), 1e-9)
    out["small_contact"] = bool(out["footprint"] < max(20.0, 0.02 * bb_area))
    # sections with more than one island (bad for a spiral)
    multi = 0
    perims = []
    for z in np.linspace(lo[2], hi[2], 24)[1:-1]:
        ls, _ = mesh.slice(z)
        il = pg.nest(ls)
        if len(il) > 1:
            multi += 1
        perims.append(sum(pg.perimeter(o) for o, _ in il))
    out["multi_island_sections"] = multi
    out["mean_perimeter"] = float(np.mean(perims)) if perims else 0.0
    # rough material estimates for each mode
    h = float(s.get("layer_height", 0.2))
    w = float(s.get("line_width", 0.45))
    d = float(s.get("filament_diameter", 1.75))
    rho = float(s.get("filament_density", 1.24))
    fa_ = math.pi * (d / 2) ** 2
    line = (w - h) * h + math.pi * (h / 2) ** 2
    height = hi[2] - lo[2]
    # one wall: perimeter x line cross-section per layer, times the layers
    shell_vol = out["mean_perimeter"] * line * height / max(h, 1e-6)
    walls = int(s.get("walls", 1))
    out["est_layers"] = int(math.ceil(height / max(h, 1e-6)))
    out["est_vase_g"] = shell_vol * rho / 1000.0
    out["est_shell_g"] = shell_vol * walls * rho / 1000.0
    out["est_solid_g"] = out["volume"] * rho / 1000.0
    out["est_filament_vase_m"] = shell_vol / fa_ / 1000.0
    return out


def analyze_points(points, s=None, sample=2000):
    """A point cloud (a Point Lattice's input, 0.20.2): no faces to check, so
    its count, size, spacing (nearest neighbour, on a sample) and the points
    it stands on."""
    s = s or {}
    p = np.asarray(points, float).reshape(-1, 3)
    out = {"points": True, "count": len(p), "verts": len(p), "tris": 0}
    if len(p) == 0:
        out["empty"] = True
        return out
    lo, hi = p.min(axis=0), p.max(axis=0)
    out["bbox_min"] = lo.tolist()
    out["bbox_max"] = hi.tolist()
    out["size"] = (hi - lo).tolist()
    u = np.unique(np.round(p, 4), axis=0)
    out["duplicates"] = len(p) - len(u)
    if len(u) > 1:
        rng = np.random.default_rng(0)
        q = u if len(u) <= sample else u[rng.choice(len(u), sample, replace=False)]
        nn = np.empty(len(q))
        step = max(1, 2_000_000 // len(u))
        for i in range(0, len(q), step):
            d = np.linalg.norm(q[i:i + step, None, :] - u[None, :, :], axis=2)
            d[d < 1e-9] = np.inf                    # itself
            nn[i:i + step] = d.min(axis=1)
        out["spacing"] = float(np.median(nn))
        out["spacing_min"] = float(nn.min())
    else:
        out["spacing"] = out["spacing_min"] = 0.0
    tol = max(0.5 * float(s.get("layer_height", 0.2)), 0.05)
    out["bottom"] = int((u[:, 2] <= lo[2] + tol).sum())
    out["levels"] = int(len(np.unique(np.round(u[:, 2], 2))))
    w = float(s.get("line_width", s.get("nozzle_diameter", 0.4)))
    out["too_close"] = bool(out["spacing_min"] < 2 * w) if len(u) > 1 else False
    out["line_width"] = w
    return out
