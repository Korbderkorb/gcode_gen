"""The viewport: print volume, bed, and the toolpath in colour, like a slicer.

Two looks for the path:

* EXTRUSION: every printed segment as a lit 3D bead, as wide and as tall as
  the line it prints (width and layer height made visible). Built ONCE per
  path/colour; scrolling the layers or following the nozzle only changes
  which index range is drawn (draw_range), so the sliders are instant.
* LINES: thin lines, rebuilt for the visible range (for huge paths).

Batches are rebuilt only when what they show changes (state.VERSION plus the
preview settings); every redraw just draws them.
"""

import math

import blf
import bpy
import gpu
import mathutils
import numpy as np
from gpu_extras.batch import batch_for_shader

from ..core import printers, strokefont
from ..core.toolpath import FEATURES, F
from . import state

_handles = []
_cache = {"key": None}
_tube = {"key": None}
_bed_cache = {"key": None}
_ovh = {"key": None}
_shader = {}

# (perspective matrix, view direction) for offscreen renders; None = viewport
VIEW_OVERRIDE = None

# beyond this many printed segments the extrusion look falls back to lines
TUBE_BUDGET = 1_600_000

# A perceptual-ish ramp (blue -> cyan -> green -> yellow -> red)
RAMP = np.array([[0.19, 0.24, 0.85], [0.10, 0.62, 0.95], [0.15, 0.85, 0.55],
                 [0.95, 0.88, 0.20], [0.95, 0.35, 0.15]])


def ramp(t):
    t = np.clip(np.nan_to_num(t), 0, 1)
    x = np.linspace(0, 1, len(RAMP))
    return np.column_stack([np.interp(t, x, RAMP[:, i]) for i in range(3)])


def _k(scene):
    from .bridge import mm_per_unit
    return mm_per_unit(scene)


# --------------------------------------------------------------------------
# What to colour by
# --------------------------------------------------------------------------

UNITS = {"SPEED": "mm/s", "FLOW": "x", "VOLUMETRIC": "mm³/s", "WIDTH": "mm",
         "HEIGHT": "mm", "LAYER_TIME": "s", "DISPLACE": "mm", "MASK": "", "OVERHANG": "%"}


def values(scene, mode):
    tp = state.FINAL
    seg = state.SEG
    if tp is None:
        return None
    if mode == "SPEED" and seg is not None:
        return seg["v"]
    if mode == "FLOW":
        return tp.flow
    if mode == "VOLUMETRIC" and seg is not None:
        return seg["vol"]
    if mode == "WIDTH":
        return tp.width
    if mode == "HEIGHT":
        return tp.pos[:, 2]
    if mode == "LAYER_TIME" and state.EST is not None:
        lt = state.EST["layer_time"]
        return lt[np.clip(tp.layer, 0, len(lt) - 1)] if len(lt) else None
    if mode == "DISPLACE" and state.BASE is not None and len(state.BASE.pos) == len(tp.pos):
        return np.linalg.norm(tp.pos - state.BASE.pos, axis=1)
    if mode == "OVERHANG":
        tex = getattr(tp, "overhang_tex", None)
        if tex is not None and len(tex) == len(tp.overhang):
            return np.maximum(tp.overhang, tex) * 100.0
        return tp.overhang * 100.0
    if mode == "MASK":
        from .bridge import active_mask
        try:
            return active_mask(scene, sample=False)
        except Exception:
            return None
    return None


def legend_range(v, mask):
    sel = v[mask] if mask is not None and mask.any() else v
    if len(sel) == 0:
        return 0.0, 1.0
    lo, hi = float(np.percentile(sel, 1)), float(np.percentile(sel, 99))
    if hi - lo < 1e-9:
        hi = lo + 1e-6
    return lo, hi


def material_palette(scene):
    """(colours, names) of the Materials list (default colours without it)."""
    from ..core.materials import DEFAULT_COLOURS
    g = scene.gcg
    if g.use_materials and len(g.materials):
        cols = [tuple(m.colour) for m in g.materials]
        names = [m.name or f"Material {i}" for i, m in enumerate(g.materials)]
    else:
        cols = [tuple(int(h[i:i + 2], 16) / 255.0 for i in (1, 3, 5)) for h in DEFAULT_COLOURS]
        names = [f"Material {i}" for i in range(len(cols))]
    return np.array(cols, np.float32), names


def _materials_key(scene):
    g = scene.gcg
    if g.color_by != "MATERIAL":
        return None
    return tuple((tuple(round(c, 3) for c in m.colour), m.name) for m in g.materials) \
        if g.use_materials else ()


def segment_colours(scene, idx, pr_all):
    """Colour of each printed segment idx (arriving at point idx)."""
    g = scene.gcg
    tp = state.FINAL
    mode = g.color_by
    pal = np.array([c for _, _, c in FEATURES], np.float32)
    if mode == "MATERIAL":
        mp, _ = material_palette(scene)
        return mp[np.clip(tp.material[idx], 0, len(mp) - 1)], ("MATERIAL", None, None)
    if mode == "FEATURE":
        return pal[np.clip(tp.feature[idx], 0, len(pal) - 1)], ("FEATURE", None, None)
    v = values(scene, mode)
    if v is None:
        return pal[np.clip(tp.feature[idx], 0, len(pal) - 1)], ("FEATURE", None, None)
    if mode in ("FLOW", "WIDTH", "MASK", "OVERHANG"):
        vs = (v[idx] + v[idx - 1]) * 0.5
    else:
        vs = v[idx]
    if mode == "MASK":
        a, b = 0.0, 1.0
    elif mode == "OVERHANG":
        a, b = 0.0, 100.0
    else:
        a, b = legend_range(v, pr_all)
    return ramp((vs - a) / (b - a)).astype(np.float32), (mode, a, b)


# --------------------------------------------------------------------------
# The extrusion look: a lit bead per printed segment
# --------------------------------------------------------------------------

_VERT = """
void main()
{
    fcol = color;
    fnrm = nrm;
    gl_Position = viewProjectionMatrix * vec4(pos, 1.0);
}
"""

_FRAG = """
void main()
{
    vec3 n = normalize(fnrm);
    float head = abs(dot(n, viewDir));
    float up = max(n.z, 0.0);
    float l = 0.30 + 0.55 * pow(head, 0.7) + 0.20 * up;
    FragColor = vec4(fcol.rgb * l * dim, 1.0);
}
"""


def tube_shader():
    if "tube" in _shader:
        return _shader["tube"]
    info = gpu.types.GPUShaderCreateInfo()
    info.push_constant('MAT4', "viewProjectionMatrix")
    info.push_constant('VEC3', "viewDir")
    info.push_constant('FLOAT', "dim")
    info.vertex_in(0, 'VEC3', "pos")
    info.vertex_in(1, 'VEC3', "nrm")
    info.vertex_in(2, 'VEC3', "color")
    iface = gpu.types.GPUStageInterfaceInfo("gcg_tube_iface")
    iface.smooth('VEC3', "fcol")
    iface.smooth('VEC3', "fnrm")
    info.vertex_out(iface)
    info.fragment_out(0, 'VEC4', "FragColor")
    info.vertex_source(_VERT)
    info.fragment_source(_FRAG)
    sh = gpu.shader.create_from_info(info)
    _shader["tube"] = sh
    _shader["iface"] = iface      # keep alive with the shader
    return sh


def tube_arrays(P, W, H, idx, col):
    """Vertices, normals, colours and triangle indices of a diamond-section
    bead for each printed segment idx (from P[idx-1] to P[idx]). P is the
    point position (the TOP of a layer line, where the nozzle is; the
    middle of a free-standing strand); W/H are the line width and height
    per segment, in the same units as P. The section is square to the
    segment, so a steep strut is as thick as a ring of the same width."""
    m = len(idx)
    a = P[idx - 1]
    b = P[idx]
    d = b - a
    dl = np.linalg.norm(d, axis=1, keepdims=True)
    dn = np.where(dl > 1e-12, d / np.maximum(dl, 1e-12), np.array([1.0, 0.0, 0.0]))
    up = np.array([0.0, 0.0, 1.0])
    s = np.cross(dn, up)
    ln = np.linalg.norm(s, axis=1, keepdims=True)
    s = np.where(ln > 1e-6, s / np.maximum(ln, 1e-12), np.array([1.0, 0.0, 0.0]))
    n2 = np.cross(s, dn)
    n2 /= np.maximum(np.linalg.norm(n2, axis=1, keepdims=True), 1e-12)
    n2 = np.where((n2[:, 2] < 0)[:, None], -n2, n2)
    hw = (W * 0.5)[:, None]
    hh = (H * 0.5)[:, None]
    # a flat line hangs below the nozzle; a vertical strand is centred on it
    drop = hh * n2[:, 2:3]
    verts = np.empty((m, 8, 3), np.float32)
    nrms = np.empty((m, 8, 3), np.float32)
    for e, base in ((0, a), (1, b)):
        c = base - n2 * drop
        o = e * 4
        verts[:, o + 0] = c + n2 * hh          # top
        verts[:, o + 1] = c + s * hw           # side
        verts[:, o + 2] = c - n2 * hh          # bottom
        verts[:, o + 3] = c - s * hw           # other side
        nrms[:, o + 0] = n2
        nrms[:, o + 1] = s
        nrms[:, o + 2] = -n2
        nrms[:, o + 3] = -s
    cols = np.repeat(col[:, None, :3], 8, axis=1).astype(np.float32)
    # 4 quads around: (k, k+1) at the start ring, same at the end ring
    quad = []
    for k in range(4):
        k1 = (k + 1) % 4
        quad += [(k, k1, 4 + k1), (k, 4 + k1, 4 + k)]
    q = np.array(quad, np.int64)                          # (8,3)
    tris = (np.arange(m, dtype=np.int64)[:, None, None] * 8 + q[None]).reshape(-1, 3)
    return verts.reshape(-1, 3), nrms.reshape(-1, 3), cols.reshape(-1, 3), tris.astype(np.uint32)


def _build_tubes(scene):
    g = scene.gcg
    tp = state.FINAL
    k = _k(scene)
    out = {"batch": None, "seg_point": None, "legend": None, "monotonic": True}
    pr = tp.printing()
    idx = np.nonzero(pr)[0]
    idx = idx[idx > 0]
    if len(idx) == 0 or len(idx) > TUBE_BUDGET:
        out["too_many"] = len(idx) > TUBE_BUDGET
        return out
    col, legend = segment_colours(scene, idx, pr)
    out["legend"] = legend
    W = np.maximum(tp.width[idx], 0.05) / k
    Hh = np.maximum(tp.height[idx], 0.03) / k
    v, n, c, t = tube_arrays(tp.pos / k, W, Hh, idx, col)
    sh = tube_shader()
    out["batch"] = batch_for_shader(sh, 'TRIS', {"pos": v, "nrm": n, "color": c}, indices=t)
    out["seg_point"] = idx                # segment j ends at point seg_point[j]
    out["seg_layer"] = tp.layer[idx]
    out["monotonic"] = bool(np.all(np.diff(out["seg_layer"]) >= 0))
    return out


def visible_points(scene):
    """(first, last+1) point index range shown, the top layer's first point
    and the point the nozzle is at (for the move simulation)."""
    g = scene.gcg
    tp = state.FINAL
    lay = tp.layer
    nl = int(lay.max()) + 1
    hi = min(g.layer_hi, nl - 1)
    lo = hi if g.layer_only else min(g.layer_lo, hi)
    top = np.nonzero(lay == hi)[0]
    vis = (lay >= lo) & (lay <= hi)
    if len(top):
        cut = top[0] + int(round((len(top) - 1) * g.layer_progress)) + 1
    else:
        cut = len(lay)
    return lo, hi, vis, cut


# --------------------------------------------------------------------------
# The lines look (and travel, markers) for the visible range
# --------------------------------------------------------------------------

def _build(scene):
    g = scene.gcg
    tp = state.FINAL
    k = _k(scene)
    out = {"lines": None, "travel": None, "points": None, "coll": None, "legend": None,
           "counts": (0, 0), "nozzle": None}
    if tp is None or len(tp.pos) < 2:
        return out
    P = (tp.pos / k).astype(np.float32)
    lo, hi, vis, cut = visible_points(scene)
    vis = vis.copy()
    vis[0] = False
    vis[cut:] = False
    pr = tp.printing()
    pseg = vis & pr
    idx = np.where(pseg)[0]
    if g.display == "LINES" or _tube.get("too_many") or _tube.get("monotonic") is False:
        col, legend = segment_colours(scene, idx, pr)
        out["legend"] = legend
        nrm = tp.normal[idx]
        light = np.array([-0.45, -0.75, 0.0])
        light /= np.linalg.norm(light)
        lit = np.clip((nrm * light).sum(axis=1), -1, 1)
        has_n = np.linalg.norm(nrm, axis=1) > 0.5
        shade = np.where(has_n, 0.62 + 0.38 * (lit * 0.5 + 0.5), 0.9).astype(np.float32)
        col = col * shade[:, None]
        if g.dim_lower and hi > lo:
            below = tp.layer[idx] < hi
            col = col.copy()
            col[below] *= 0.45
        if len(idx):
            pos = np.empty((len(idx) * 2, 3), np.float32)
            pos[0::2] = P[idx - 1]
            pos[1::2] = P[idx]
            c4 = np.ones((len(idx) * 2, 4), np.float32)
            c4[0::2, :3] = col
            c4[1::2, :3] = col
            sh = gpu.shader.from_builtin('POLYLINE_SMOOTH_COLOR')
            out["lines"] = (sh, batch_for_shader(sh, 'LINES', {"pos": pos, "color": c4}))
    if g.show_travel:
        tidx = np.where(vis & ~pr)[0]
        if len(tidx):
            pos = np.empty((len(tidx) * 2, 3), np.float32)
            pos[0::2] = P[tidx - 1]
            pos[1::2] = P[tidx]
            sh = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
            out["travel"] = (sh, batch_for_shader(sh, 'LINES', {"pos": pos}))
    lay = tp.layer
    if g.show_markers:
        pi = np.where((tp.pause != 0) & vis)[0]
        if len(pi):
            ms = tp.pause[pi]
            t = np.clip(ms / 10000.0, 0, 1)[:, None]
            c = (np.array([0.98, 0.78, 0.24]) * (1 - t) + np.array([0.80, 0.12, 0.12]) * t)
            c[ms == -1] = (0.75, 0.24, 0.80)
            c4 = np.ones((len(pi), 4), np.float32)
            c4[:, :3] = c
            sh = gpu.shader.from_builtin('POINT_FLAT_COLOR')
            out["points"] = (sh, batch_for_shader(sh, 'POINTS', {"pos": P[pi], "color": c4}))
    coll = (state.BASE.meta.get("collisions") if state.BASE is not None else None) or []
    if g.show_collisions and coll:
        cp = (np.asarray(coll, float) / k).astype(np.float32)
        sh = gpu.shader.from_builtin('POINT_UNIFORM_COLOR')
        out["coll"] = (sh, batch_for_shader(sh, 'POINTS', {"pos": cp}))
    # the nozzle, while following the print through a layer
    if g.layer_progress < 0.999 and cut > 0:
        out["nozzle"] = _nozzle(P[min(cut - 1, len(P) - 1)], 1.0 / k)
    out["counts"] = (len(idx), int(vis.sum()))
    return out


def _nozzle(p, unit):
    """A small cone with its tip at p (8 mm tall)."""
    hgt, r = 8.0 * unit, 3.0 * unit
    n = 16
    t = np.linspace(0, 2 * math.pi, n, endpoint=False)
    ring = np.column_stack([p[0] + r * np.cos(t), p[1] + r * np.sin(t), np.full(n, p[2] + hgt)])
    verts = np.vstack([p[None, :], ring]).astype(np.float32)
    tris = [(0, 1 + i, 1 + (i + 1) % n) for i in range(n)]
    tris += [(1, 1 + i, 1 + (i + 1) % n) for i in range(1, n - 1)]
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    return sh, batch_for_shader(sh, 'TRIS', {"pos": verts}, indices=tris)


def _bed(scene):
    g = scene.gcg
    k = _k(scene)
    bx, by, bz = g.bed_x / k, g.bed_y / k, g.bed_z / k
    p = printers.get(g.printer_slug)
    sh_u = gpu.shader.from_builtin('UNIFORM_COLOR')
    sh_l = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    step = 10.0 / k
    if max(g.bed_x, g.bed_y) > 600:
        step = 50.0 / k                   # big machines: a 5 cm grid
    grid = []
    if g.bed_shape == "ROUND":
        # a disc, the grid cut at the rim, a cylinder
        n = 128
        t = np.linspace(0, 2 * math.pi, n, endpoint=False)
        rx, ry = bx / 2, by / 2
        ring = np.column_stack([rx + rx * np.cos(t), ry + ry * np.sin(t), np.zeros(n)])
        verts = np.vstack([[(rx, ry, 0)], ring]).astype(np.float32)
        plate = batch_for_shader(sh_u, 'TRIS', {"pos": verts},
                                 indices=[(0, 1 + i, 1 + (i + 1) % n) for i in range(n)])
        x = step
        while x < bx - 1e-6:
            h = ry * math.sqrt(max(1 - ((x - rx) / rx) ** 2, 0.0))
            grid += [(x, ry - h, 0), (x, ry + h, 0)]
            x += step
        y = step
        while y < by - 1e-6:
            h = rx * math.sqrt(max(1 - ((y - ry) / ry) ** 2, 0.0))
            grid += [(rx - h, y, 0), (rx + h, y, 0)]
            y += step
        top = ring + np.array([0, 0, bz])
        pts = np.vstack([ring, top]).astype(np.float32)
        idx = [(i, (i + 1) % n) for i in range(n)] + [(n + i, n + (i + 1) % n) for i in range(n)]
        idx += [(i, n + i) for i in range(0, n, n // 4)]
        box = batch_for_shader(sh_l, 'LINES', {"pos": pts}, indices=idx)
        outline = batch_for_shader(sh_l, 'LINES', {"pos": ring.astype(np.float32)},
                                   indices=[(i, (i + 1) % n) for i in range(n)])
    else:
        plate = batch_for_shader(sh_u, 'TRIS', {"pos": [(0, 0, 0), (bx, 0, 0), (bx, by, 0), (0, by, 0)]},
                                 indices=[(0, 1, 2), (0, 2, 3)])
        x = step
        while x < bx - 1e-6:
            grid += [(x, 0, 0), (x, by, 0)]
            x += step
        y = step
        while y < by - 1e-6:
            grid += [(0, y, 0), (bx, y, 0)]
            y += step
        c = [(0, 0, 0), (bx, 0, 0), (bx, by, 0), (0, by, 0),
             (0, 0, bz), (bx, 0, bz), (bx, by, bz), (0, by, bz)]
        box_idx = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
                   (0, 4), (1, 5), (2, 6), (3, 7)]
        box = batch_for_shader(sh_l, 'LINES', {"pos": c}, indices=box_idx)
        outline = batch_for_shader(sh_l, 'LINES', {"pos": c[:4]}, indices=box_idx[:4])
    gridb = batch_for_shader(sh_l, 'LINES', {"pos": grid}) if grid else None
    excl = None
    ex = p.get("exclude") or []
    if ex:
        xs = [e[0] / k for e in ex]
        ys = [e[1] / k for e in ex]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        excl = batch_for_shader(sh_u, 'TRIS', {"pos": [(x0, y0, 0.001), (x1, y0, 0.001),
                                                        (x1, y1, 0.001), (x0, y1, 0.001)]},
                                indices=[(0, 1, 2), (0, 2, 3)])
    a = max(15.0, 0.04 * max(g.bed_x, g.bed_y)) / k
    # the axes stand where the machine's X0 Y0 is (the centre of a delta)
    from . import props
    ox, oy = props.origin_offset(g)
    ox, oy = ox / k, oy / k
    axes = batch_for_shader(gpu.shader.from_builtin('POLYLINE_FLAT_COLOR'), 'LINES',
                            {"pos": [(ox, oy, 0), (ox + a, oy, 0), (ox, oy, 0), (ox, oy + a, 0),
                                     (ox, oy, 0), (ox, oy, a)],
                             "color": [(1, .25, .25, 1)] * 2 + [(.3, 1, .3, 1)] * 2 + [(.3, .5, 1, 1)] * 2})
    return {"plate": (sh_u, plate), "grid": (sh_l, gridb), "box": (sh_l, box),
            "outline": (sh_l, outline), "excl": (sh_u, excl), "tag": _tag(k, sh_l),
            "axes": (gpu.shader.from_builtin('POLYLINE_FLAT_COLOR'), axes)}


TAG = (("gcode_GEN", 7.0), ("by Korbinian Enzinger", 2.8))


def _tag(k, sh):
    """The maker's tag, lettered flat on the floor in front of the plate's
    front-left corner, like a nameplate: single-stroke technical letters."""
    out = []
    y = -4.0
    for txt, cap in TAG:
        y -= cap
        segs = strokefont.segments(txt, cap)
        if len(segs):
            q = segs.reshape(-1, 2)
            pos = np.column_stack([q[:, 0], q[:, 1] + y, np.zeros(len(q))]) / k
            out.append((batch_for_shader(sh, 'LINES', {"pos": pos.astype(np.float32)}), cap))
        y -= cap * 0.38 + 2.0          # room for descenders, then the gap
    return out


def sh_tag():
    return gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')


def _overhang_batch(scene):
    """The model's faces coloured by overhang (analysis), slightly lifted
    off the surface so they do not flicker."""
    am = state.ANALYSIS_MESH
    if am is None:
        return None
    verts, tris, ang, limit = am["verts"], am["tris"], am["angle"], am["limit"]
    sel = ang > max(limit - 10.0, 1.0)
    if not sel.any():
        return None
    t = tris[sel]
    a = verts[t[:, 0]]
    b = verts[t[:, 1]]
    c = verts[t[:, 2]]
    n = np.cross(b - a, c - a)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    lift = n * am["unit"] * 0.05
    pos = np.stack([a + lift, b + lift, c + lift], axis=1).reshape(-1, 3).astype(np.float32)
    x = np.clip((ang[sel] - (limit - 10.0)) / (90.0 - (limit - 10.0)), 0, 1)
    col = np.column_stack([np.ones_like(x) * 0.98, 0.85 - 0.65 * x, 0.15 * (1 - x),
                           0.35 + 0.45 * x]).astype(np.float32)
    col = np.repeat(col, 3, axis=0)
    sh = gpu.shader.from_builtin('SMOOTH_COLOR')
    return sh, batch_for_shader(sh, 'TRIS', {"pos": pos, "color": col})


def _key(scene):
    g = scene.gcg
    return (state.VERSION, g.color_by, g.layer_lo, g.layer_hi, g.layer_only,
            round(g.layer_progress, 4), g.show_travel, g.show_markers, g.show_collisions,
            g.dim_lower, g.units, g.display, g.effect_index if g.color_by == "MASK" else -1,
            _materials_key(scene))


def _tube_key(scene):
    g = scene.gcg
    return (state.VERSION, g.color_by, g.units, g.effect_index if g.color_by == "MASK" else -1,
            _materials_key(scene))


def invalidate():
    _cache["key"] = None
    _tube["key"] = None
    _bed_cache["key"] = None
    _ovh["key"] = None


# --------------------------------------------------------------------------
# Draw callbacks
# --------------------------------------------------------------------------

def _polyline(sh, batch, width, colour=None):
    if batch is None:
        return
    region = bpy.context.region
    sh.bind()
    sh.uniform_float("viewportSize", (region.width, region.height))
    sh.uniform_float("lineWidth", width)
    if colour is not None:
        sh.uniform_float("color", colour)
    batch.draw(sh)


def _draw_tubes(scene, g):
    t = _tube
    if t.get("batch") is None:
        return False
    tp = state.FINAL
    lo, hi, vis, cut = visible_points(scene)
    sp = t["seg_point"]
    if not t["monotonic"]:
        return False
    # printed segments whose end point is in [first point of lo, cut)
    first_pt = int(np.argmax(tp.layer >= lo))
    s0 = int(np.searchsorted(sp, first_pt, side="left"))
    s1 = int(np.searchsorted(sp, cut, side="left"))
    if s1 <= s0:
        return True
    top_pt = int(np.argmax(tp.layer >= hi))
    sm = int(np.searchsorted(sp, top_pt, side="left")) if (g.dim_lower and hi > lo) else s0
    sh = tube_shader()
    sh.bind()
    if VIEW_OVERRIDE is not None:          # offscreen renders (tests)
        pm, vd = VIEW_OVERRIDE
    else:
        rd = bpy.context.region_data
        pm = rd.perspective_matrix
        vd = rd.view_rotation @ mathutils.Vector((0.0, 0.0, 1.0))
    sh.uniform_float("viewProjectionMatrix", pm)
    sh.uniform_float("viewDir", tuple(vd))
    if sm > s0:
        sh.uniform_float("dim", 0.45)
        t["batch"].draw_range(sh, elem_start=s0 * 24, elem_count=(sm - s0) * 24)
    sh.uniform_float("dim", 1.0)
    t["batch"].draw_range(sh, elem_start=max(sm, s0) * 24, elem_count=(s1 - max(sm, s0)) * 24)
    return True


def _draw_tower(scene, ms):
    """The prime tower's outline on the bed (Materials > Prime Tower)."""
    from .bridge import mm_per_unit
    k = mm_per_unit(scene)
    x, y = ms["tower_xy"]
    r = ms.get("tower_size", 20.0) / 2
    h = max(ms.get("tower_h", 0.0), 0.2)
    c = [(x - r, y - r), (x + r, y - r), (x + r, y + r), (x - r, y + r)]
    pts = []
    for z in (0.05, h):
        for a, b in zip(c, c[1:] + c[:1]):
            pts += [(a[0] / k, a[1] / k, z / k), (b[0] / k, b[1] / k, z / k)]
    for a in c:
        pts += [(a[0] / k, a[1] / k, 0.05 / k), (a[0] / k, a[1] / k, h / k)]
    sh = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    gpu.state.depth_test_set('LESS_EQUAL')
    _polyline(sh, batch_for_shader(sh, 'LINES', {"pos": pts}), 2.0, (0.95, 0.62, 0.18, 0.9))


def draw_view():
    scene = bpy.context.scene
    g = getattr(scene, "gcg", None)
    if g is None or not g.tool_on:
        return
    try:
        gpu.state.blend_set('ALPHA')
        if g.show_bed:
            key = (g.bed_x, g.bed_y, g.bed_z, g.printer_slug, g.units, g.bed_shape,
                   g.bed_origin, g.origin_x, g.origin_y)
            if _bed_cache["key"] != key:
                _bed_cache.update(_bed(scene))
                _bed_cache["key"] = key
            b = _bed_cache
            gpu.state.depth_test_set('LESS_EQUAL')
            gpu.state.depth_mask_set(False)
            sh, plate = b["plate"]
            sh.bind()
            sh.uniform_float("color", (0.16, 0.17, 0.19, 0.55))
            plate.draw(sh)
            sh, ex = b["excl"]
            if ex is not None:
                sh.bind()
                sh.uniform_float("color", (0.85, 0.20, 0.18, 0.45))
                ex.draw(sh)
            _polyline(*b["grid"], 1.0, (0.45, 0.47, 0.52, 0.35))
            _polyline(*b["outline"], 2.0, (0.75, 0.78, 0.85, 0.9))
            _polyline(*b["box"], 1.2, (0.55, 0.62, 0.75, 0.55))
            _polyline(*b["axes"], 2.5)
            for bt, cap in b.get("tag") or ():
                big = cap > 4
                _polyline(sh_tag(), bt, 1.4 if big else 1.0,
                          (0.72, 0.75, 0.82, 0.55) if big else (0.62, 0.65, 0.72, 0.45))
            gpu.state.depth_mask_set(True)
        ms = state.MATERIAL_STATS
        if g.use_materials and g.prime_tower and ms and ms.get("tower_xy"):
            _draw_tower(scene, ms)
        am = state.ANALYSIS_MESH
        if g.show_overhang_mesh and am is not None and g.source is not None \
                and g.source.name == am.get("name") \
                and np.allclose(np.array(g.source.matrix_world), am["matrix"], atol=1e-6):
            key = (id(state.ANALYSIS_MESH),)
            if _ovh["key"] != key:
                _ovh["batch"] = _overhang_batch(scene)
                _ovh["key"] = key
            if _ovh.get("batch"):
                gpu.state.depth_test_set('LESS_EQUAL')
                gpu.state.depth_mask_set(False)
                sh, bt = _ovh["batch"]
                sh.bind()
                bt.draw(sh)
        if g.show_overlay and state.FINAL is not None and len(state.FINAL.pos) > 1:
            tubes = g.display == "EXTRUSION"
            if tubes:
                tk = _tube_key(scene)
                if _tube["key"] != tk:
                    _tube.clear()
                    _tube.update(_build_tubes(scene))
                    _tube["key"] = tk
            key = _key(scene)
            if _cache["key"] != key:
                _cache.update(_build(scene))
                _cache["key"] = key
            c = _cache
            gpu.state.depth_test_set('ALWAYS' if g.on_top else 'LESS_EQUAL')
            gpu.state.depth_mask_set(True)
            drawn = False
            if tubes and not _tube.get("too_many"):
                # (a path whose layers go up and down is drawn as lines)
                drawn = _draw_tubes(scene, g)
            if not drawn and c.get("lines"):
                _polyline(*c["lines"], g.line_px)
            if c.get("travel"):
                _polyline(*c["travel"], 1.0, (0.62, 0.64, 0.70, 0.7))
            if c.get("nozzle"):
                sh, bt = c["nozzle"]
                sh.bind()
                sh.uniform_float("color", (0.95, 0.35, 0.25, 0.85))
                bt.draw(sh)
            gpu.state.depth_test_set('ALWAYS')
            if c.get("points"):
                gpu.state.point_size_set(7.0)
                sh, bt = c["points"]
                sh.bind()
                bt.draw(sh)
            if c.get("coll"):
                gpu.state.point_size_set(6.0)
                sh, bt = c["coll"]
                sh.bind()
                sh.uniform_float("color", (1.0, 0.1, 0.1, 1.0))
                bt.draw(sh)
            gpu.state.point_size_set(1.0)
    finally:
        gpu.state.depth_test_set('NONE')
        gpu.state.depth_mask_set(False)
        gpu.state.blend_set('NONE')


def _rect(sh, x0, y0, x1, y1, colour):
    b = batch_for_shader(sh, 'TRIS', {"pos": [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]},
                         indices=[(0, 1, 2), (0, 2, 3)])
    sh.bind()
    sh.uniform_float("color", colour)
    b.draw(sh)


def _left_margin(ui):
    """Clear of the toolbar when it overlaps the viewport."""
    area = bpy.context.area
    x = 14 * ui
    if area is not None:
        for r in area.regions:
            if r.type == 'TOOLS' and r.width > 1:
                x = max(x, r.width + 10 * ui)
    return x


def _right_margin(ui):
    """Clear of the sidebar when it overlaps the viewport."""
    area = bpy.context.area
    x = 0.0
    try:
        overlap = bpy.context.preferences.system.use_region_overlap
    except Exception:
        overlap = True
    if area is not None and overlap:
        for r in area.regions:
            if r.type == 'UI' and r.width > 1:
                x = max(x, float(r.width))
    return x


def hud_layout(region=None, ui=None):
    """Where the viewport controls sit (region pixels): the slice button at
    the bottom centre with the view switch beside it, the layer bar up the
    left edge, the legend right of the bar. Shared by drawing and gizmos."""
    region = region or bpy.context.region
    ui = ui or (bpy.context.preferences.system.ui_scale or 1.0)
    W = region.width if region is not None else 1000
    H = region.height if region is not None else 700
    left = _left_margin(ui)
    right = _right_margin(ui)
    cx = (left + W - right) / 2
    bw, bh = 236 * ui, 30 * ui
    sw = bh
    x0 = cx - (bw + 6 * ui + sw) / 2
    y0 = 14 * ui
    bar_x = left + 10 * ui
    # 0.21: the layer bar starts above the move row (play, move bar, speed)
    by0, by1 = 62 * ui, max(62 * ui + 120 * ui, H * 0.5)
    my0, my1 = 16 * ui, 38 * ui
    mx0 = bar_x + 18 * ui
    mx1 = max(min(mx0 + 220 * ui, x0 - 60 * ui), mx0 + 60 * ui)
    return {
        "slice": (x0, y0, x0 + bw, y0 + bh),
        "switch": (x0 + bw + 6 * ui, y0, x0 + bw + 6 * ui + sw, y0 + bh),
        "bar": (bar_x - 12 * ui, by0 - 10 * ui, bar_x + 12 * ui, by1 + 10 * ui),
        "play": (bar_x - 11 * ui, my0, bar_x + 11 * ui, my1),
        "move": (mx0, my0, mx1, my1),
        "mult": (mx1 + 6 * ui, my0, mx1 + 48 * ui, my1),
        "move_x0": mx0 + 6 * ui, "move_x1": mx1 - 6 * ui,
        "bar_x": bar_x, "bar_y0": by0, "bar_y1": by1,
        "legend_x": bar_x + 30 * ui, "ui": ui,
    }


HOVER = {"slice": False, "switch": False, "bar": False, "play": False, "move": False,
         "mult": False}
PLAY_SPEEDS = (1, 2, 5, 10, 20, 50, 100, 200, 500)


def move_at(x, L):
    """The share of the layer under x (region pixels) of the move bar."""
    a, b = L["move_x0"], L["move_x1"]
    return float(min(max((x - a) / max(b - a, 1.0), 0.0), 1.0))


def layer_label(scene):
    """The layer bar's label: layer, height, how far through the layer."""
    g = scene.gcg
    tp = state.FINAL
    if tp is None or not len(tp.pos):
        return None
    nl = int(tp.layer.max()) + 1
    hi = min(g.layer_hi, nl - 1)
    zs = tp.pos[(tp.layer == hi) & ~tp.travel, 2]  # printed points: not the travel lifts
    z = float(zs.max()) if len(zs) else 0.0
    move = "" if g.layer_progress >= 0.999 else f"  {g.layer_progress * 100:.0f}% of the layer"
    return f"Layer {hi + 1} / {nl}   Z {z:.2f} mm{move}"


def button_state(scene):
    """(kind, text) of the slice button: 'busy', 'none', 'slice', 'stale', 'done'."""
    from ..core.gcode import format_duration
    g = scene.gcg
    P = state.PROGRESS
    if P.get("active"):
        return "busy", f"{P.get('text') or 'Slicing'}   {P.get('frac', 0.0) * 100:.0f}%"
    if g.source is None:
        return "none", "Pick a model to slice"
    tp = state.FINAL
    if tp is None or not len(tp.pos):
        return "slice", "Slice"
    if state.STALE:
        return "stale", "Slice again  ·  settings changed"
    e = state.EST
    if e is None:
        return "done", "Sliced"
    return "done", (f"{format_duration(e['time_s'])}   ·   {e['filament_g']:.1f} g   ·   "
                    f"{e['filament_mm'] / 1000:.2f} m")


def hud_lines(scene):
    """Text of the viewport controls (also used by the tests): the layer
    bar's label, the slice button's text, then problems."""
    lines = []
    lab = layer_label(scene)
    if lab:
        lines.append((lab, (0.95, 0.80, 0.45, 1)))
    lines.append((button_state(scene)[1], (0.85, 0.87, 0.92, 1)))
    for prob in (state.PROBLEMS or [])[:3]:
        lines.append(("OUTSIDE: " + prob, (1.0, 0.35, 0.3, 1)))
    return lines


def _round_rect(sh, x0, y0, x1, y1, r, colour):
    r = max(min(r, (x1 - x0) / 2, (y1 - y0) / 2), 0.0)
    pts = []
    for cx, cy, a0 in ((x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180),
                       (x1 - r, y0 + r, 270)):
        for k in range(7):
            t = math.radians(a0 + 90 * k / 6)
            pts.append((cx + r * math.cos(t), cy + r * math.sin(t)))
    c = ((x0 + x1) / 2, (y0 + y1) / 2)
    verts = [c] + pts
    tris = [(0, i + 1, (i + 1) % len(pts) + 1) for i in range(len(pts))]
    b = batch_for_shader(sh, 'TRIS', {"pos": verts}, indices=tris)
    sh.bind()
    sh.uniform_float("color", colour)
    b.draw(sh)


def _lines2d(segs, colour, width):
    if not segs:
        return
    sh = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    region = bpy.context.region
    b = batch_for_shader(sh, 'LINES', {"pos": [p for s_ in segs for p in s_]})
    sh.bind()
    sh.uniform_float("viewportSize", (region.width, region.height) if region else (1000, 700))
    sh.uniform_float("lineWidth", width)
    sh.uniform_float("color", colour)
    b.draw(sh)


def _shadowed(sh, rect, r, colour, ui):
    x0, y0, x1, y1 = rect
    _round_rect(sh, x0 - 1 * ui, y0 - 1 * ui, x1 + 1 * ui, y1 + 1 * ui, r + 1 * ui, (0.0, 0.0, 0.0, 0.35))
    _round_rect(sh, x0, y0, x1, y1, r, colour)


def _draw_button(scene, L, font):
    ui = L["ui"]
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    kind, label = button_state(scene)
    x0, y0, x1, y1 = L["slice"]
    hov = HOVER.get("slice", False)
    base = {"busy": (0.13, 0.14, 0.16, 0.92), "none": (0.16, 0.17, 0.19, 0.75),
            "slice": (0.22, 0.52, 0.27, 0.95), "stale": (0.78, 0.47, 0.13, 0.95),
            "done": (0.15, 0.16, 0.18, 0.92)}[kind]
    if hov and kind != "none":
        base = tuple(min(c * 1.25 + 0.03, 1.0) for c in base[:3]) + (base[3],)
    _shadowed(sh, L["slice"], 6 * ui, base, ui)
    if kind == "busy":
        f = float(np.clip(state.PROGRESS.get("frac", 0.0), 0, 1))
        _round_rect(sh, x0, y0, x0 + max((x1 - x0) * f, 12 * ui), y1, 6 * ui, (0.22, 0.52, 0.27, 0.9))
    # icon: play (slice), x (cancel), tick (done)
    ix, iy, s_ = x0 + 15 * ui, (y0 + y1) / 2, 4.5 * ui
    ink = (0.95, 0.96, 0.98, 1.0) if kind != "none" else (0.6, 0.62, 0.66, 1.0)
    if kind == "busy":
        _lines2d([((ix - s_, iy - s_), (ix + s_, iy + s_)), ((ix - s_, iy + s_), (ix + s_, iy - s_))],
                 ink, 1.6 * ui)
    elif kind == "done":
        _lines2d([((ix - s_, iy), (ix - s_ * 0.3, iy - s_ * 0.8)),
                  ((ix - s_ * 0.3, iy - s_ * 0.8), (ix + s_, iy + s_ * 0.8))],
                 (0.45, 0.85, 0.5, 1), 1.8 * ui)
    else:
        b = batch_for_shader(sh, 'TRIS', {"pos": [(ix - s_ * 0.7, iy - s_), (ix - s_ * 0.7, iy + s_),
                                                  (ix + s_, iy)]})
        sh.bind()
        sh.uniform_float("color", ink)
        b.draw(sh)
    blf.size(font, 12 * ui)
    tw = blf.dimensions(font, label)[0]
    tx = max((x0 + x1) / 2 - tw / 2 + 8 * ui, x0 + 27 * ui)
    blf.color(font, *ink)
    blf.position(font, tx, (y0 + y1) / 2 - 4.5 * ui, 0)
    blf.draw(font, label)
    # the view switch: a small square with a sliders glyph
    x0, y0, x1, y1 = L["switch"]
    hov = HOVER.get("switch", False)
    _shadowed(sh, L["switch"], 6 * ui, (0.22, 0.23, 0.26, 0.95) if hov else (0.15, 0.16, 0.18, 0.92), ui)
    cx_, cy_ = (x0 + x1) / 2, (y0 + y1) / 2
    knobs = ((-1, 0.35), (0, -0.3), (1, 0.15))
    _lines2d([((cx_ - 8 * ui, cy_ + k * 6 * ui), (cx_ + 8 * ui, cy_ + k * 6 * ui)) for k, _ in knobs],
             (0.70, 0.72, 0.78, 1), 1.2 * ui)
    for k, knob in knobs:
        yy = cy_ + k * 6 * ui
        xx = cx_ + knob * 16 * ui
        _round_rect(sh, xx - 2.3 * ui, yy - 2.3 * ui, xx + 2.3 * ui, yy + 2.3 * ui, 2.3 * ui,
                    (0.95, 0.96, 0.98, 1))


def _draw_bar(scene, L, font):
    g = scene.gcg
    tp = state.FINAL
    if tp is None or not len(tp.pos):
        return
    ui = L["ui"]
    nl = int(tp.layer.max()) + 1
    hi = min(g.layer_hi, nl - 1)
    lo = hi if g.layer_only else min(g.layer_lo, hi)
    x, y0, y1 = L["bar_x"], L["bar_y0"], L["bar_y1"]
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    hov = HOVER.get("bar", False)

    def Y(layer):
        return y0 + (y1 - y0) * (layer / max(nl - 1, 1))
    _shadowed(sh, (x - 2 * ui, y0, x + 2 * ui, y1), 2 * ui, (0.30, 0.31, 0.35, 0.95), ui)
    acc = (0.98, 0.80, 0.40, 1.0)
    _round_rect(sh, x - 2 * ui, Y(lo), x + 2 * ui, Y(hi), 2 * ui, (acc[0], acc[1], acc[2], 0.85))
    _lines2d([((x + 5 * ui, Y(t * (nl - 1))), (x + 8 * ui, Y(t * (nl - 1))))
              for t in np.linspace(0, 1, 11)], (0.55, 0.57, 0.62, 0.8), 1.0)
    hy = Y(hi)
    hw, hh = 9 * ui, 5 * ui
    _shadowed(sh, (x - hw, hy - hh, x + hw, hy + hh), 3.5 * ui, (1.0, 0.90, 0.60, 1) if hov else acc, ui)
    blf.size(font, 11 * ui)
    blf.color(font, 0.62, 0.64, 0.70, 1)
    if abs(hy - y1) > 16 * ui:
        blf.position(font, x + 12 * ui, y1 - 4 * ui, 0)
        blf.draw(font, f"{nl}")
    if abs(hy - y0) > 16 * ui:
        blf.position(font, x + 12 * ui, y0 - 4 * ui, 0)
        blf.draw(font, "1")
    # the label beside the handle
    zs = tp.pos[(tp.layer == hi) & ~tp.travel, 2]  # printed points: not the travel lifts
    z = float(zs.max()) if len(zs) else 0.0
    blf.size(font, 13 * ui)
    blf.color(font, *acc)
    blf.position(font, x + 14 * ui, hy - 4.5 * ui, 0)
    blf.draw(font, f"{hi + 1}")
    w1 = blf.dimensions(font, f"{hi + 1}")[0]
    blf.size(font, 11 * ui)
    blf.color(font, 0.80, 0.82, 0.87, 1)
    blf.position(font, x + 14 * ui + w1 + 6 * ui, hy - 4 * ui, 0)
    extra = "" if g.layer_progress >= 0.999 else f"   {g.layer_progress * 100:.0f}%"
    blf.draw(font, f"Z {z:.2f}{extra}")


def draw_hud(height=None):
    """The viewport controls (slice button, view switch, layer bar), the
    legend right of the bar, and problems above it."""
    scene = bpy.context.scene
    g = getattr(scene, "gcg", None)
    if g is None or not g.tool_on:
        return
    ui = bpy.context.preferences.system.ui_scale or 1.0
    font = 0
    L = hud_layout(bpy.context.region, ui)
    gpu.state.blend_set('ALPHA')
    try:
        bar = g.show_hud and g.show_overlay and state.FINAL is not None and len(state.FINAL.pos)
        if g.show_hud:
            _draw_button(scene, L, font)
            if bar:
                _draw_bar(scene, L, font)
                _draw_move(scene, L, font)
        x = L["legend_x"] if bar else _left_margin(ui)
        _draw_legend(scene, g, x, ui, font, base=(L["bar_y0"] - 8 * ui) if bar else 22 * ui)
    finally:
        gpu.state.blend_set('NONE')


def _draw_move(scene, L, font):
    """The move row under the layer bar (0.21): play / pause this layer, the
    nozzle's way through it (drag), the play speed (click: faster, Shift:
    slower)."""
    from .operators import GCG_OT_play
    g = scene.gcg
    ui = L["ui"]
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    acc = (0.98, 0.80, 0.40, 1.0)
    ink = (0.95, 0.96, 0.98, 1.0)
    # play / pause
    x0, y0, x1, y1 = L["play"]
    hov = HOVER.get("play", False)
    _shadowed(sh, L["play"], 6 * ui, (0.22, 0.23, 0.26, 0.95) if hov else (0.15, 0.16, 0.18, 0.92),
              ui)
    cx, cy, s_ = (x0 + x1) / 2, (y0 + y1) / 2, 4.5 * ui
    if GCG_OT_play.running:
        for dx in (-2.2 * ui, 2.2 * ui):
            _rect(sh, cx + dx - 1.1 * ui, cy - s_, cx + dx + 1.1 * ui, cy + s_, ink)
    else:
        b = batch_for_shader(sh, 'TRIS', {"pos": [(cx - s_ * 0.7, cy - s_), (cx - s_ * 0.7, cy + s_),
                                                  (cx + s_, cy)]})
        sh.bind()
        sh.uniform_float("color", ink)
        b.draw(sh)
    # the move bar
    x0, y0, x1, y1 = L["move"]
    a, b_ = L["move_x0"], L["move_x1"]
    cy = (y0 + y1) / 2
    hov = HOVER.get("move", False)
    _shadowed(sh, (a, cy - 2 * ui, b_, cy + 2 * ui), 2 * ui, (0.30, 0.31, 0.35, 0.95), ui)
    p = float(g.layer_progress)
    hx = a + (b_ - a) * p
    _round_rect(sh, a, cy - 2 * ui, max(hx, a + 4 * ui), cy + 2 * ui, 2 * ui,
                (acc[0], acc[1], acc[2], 0.85))
    _shadowed(sh, (hx - 5 * ui, cy - 7 * ui, hx + 5 * ui, cy + 7 * ui), 3.5 * ui,
              (1.0, 0.90, 0.60, 1) if hov else acc, ui)
    # its label: the layer's time so far
    tp = state.FINAL
    e = state.EST
    nl = int(tp.layer.max()) + 1
    hi = min(g.layer_hi, nl - 1)
    txt = f"Layer {hi + 1}  ·  {p * 100:.0f}%"
    if e is not None and len(e.get("layer_time", [])) > hi:
        from ..core.gcode import format_duration
        lt = float(e["layer_time"][hi])
        txt += f"  ·  {format_duration(lt * p)} / {format_duration(lt)}"
    blf.size(font, 10 * ui)
    blf.color(font, 0.62, 0.64, 0.70, 1)
    blf.position(font, a, y1 + 3 * ui, 0)
    blf.draw(font, txt)
    # the speed
    x0, y0, x1, y1 = L["mult"]
    hov = HOVER.get("mult", False)
    _shadowed(sh, L["mult"], 6 * ui, (0.22, 0.23, 0.26, 0.95) if hov else (0.15, 0.16, 0.18, 0.92),
              ui)
    sp = g.play_speed
    label = f"x{sp:g}" if sp < 1000 else "x1k"
    blf.size(font, 11 * ui)
    tw = blf.dimensions(font, label)[0]
    blf.color(font, *ink)
    blf.position(font, (x0 + x1) / 2 - tw / 2, (y0 + y1) / 2 - 4 * ui, 0)
    blf.draw(font, label)


def _draw_legend(scene, g, x, ui, font, base=None):
    if not (g.show_legend and (g.show_overlay or g.show_bed)):
        return
    blf.size(font, 11 * ui)
    lines = []
    for prob in (state.PROBLEMS or [])[:3]:
        lines.append(("OUTSIDE: " + prob, (1.0, 0.35, 0.3, 1)))
    if state.SLICE_ERROR:
        lines.append((state.SLICE_ERROR, (1.0, 0.35, 0.3, 1)))
    if _tube.get("too_many") and g.display == "EXTRUSION":
        lines.append((f"Over {TUBE_BUDGET // 1000}k segments: drawn as lines", (0.75, 0.78, 0.84, 1)))
    leg = (_tube.get("legend") if g.display == "EXTRUSION" and _tube.get("legend") else
           _cache.get("legend")) if g.show_overlay else None
    if state.FINAL is None:
        leg = None
    present = []
    if leg and leg[0] == "FEATURE":
        pf = set(np.unique(state.FINAL.feature[state.FINAL.printing()]).tolist())
        lat = g.mode == "WIRE_LATTICE"
        present = [("Bed Line" if (lat and code == "RING") else label, col)
                   for i, (code, label, col) in enumerate(FEATURES)
                   if i in pf and code != "TRAVEL"]
    elif leg and leg[0] == "MATERIAL":
        cols, names = material_palette(bpy.context.scene)
        pm = set(np.unique(state.FINAL.material[state.FINAL.printing()]).tolist())
        present = [(names[i], tuple(cols[i])) for i in sorted(pm) if i < len(names)]
    line_h = 16 * ui
    leg_h = 0
    if leg:
        leg_h = (len(present) * 15 * ui if leg[0] in ("FEATURE", "MATERIAL") else 30 * ui) + 8 * ui
    y = (22 * ui if base is None else base) + leg_h + line_h * (len(lines) - 1)
    for txt, col in lines:
        blf.color(font, *col)
        blf.position(font, x, y, 0)
        blf.draw(font, txt)
        y -= line_h
    if not leg:
        return
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    y -= 4 * ui
    mode, a, b = leg
    if mode in ("FEATURE", "MATERIAL"):
        for label, col in present:
            _rect(sh, x, y - 2 * ui, x + 12 * ui, y + 8 * ui, (*col, 1))
            blf.color(font, 0.85, 0.87, 0.92, 1)
            blf.position(font, x + 18 * ui, y - 1 * ui, 0)
            blf.draw(font, label)
            y -= 15 * ui
    else:
        w, h = 160 * ui, 10 * ui
        y -= 4 * ui
        steps = 32
        cols = ramp(np.linspace(0, 1, steps))
        for i in range(steps):
            _rect(sh, x + w * i / steps, y, x + w * (i + 1) / steps, y + h, (*cols[i], 1))
        blf.color(font, 0.85, 0.87, 0.92, 1)
        blf.position(font, x, y - 14 * ui, 0)
        u = UNITS.get(mode, "")
        blf.draw(font, f"{a:.3g} {u}")
        tw = blf.dimensions(font, f"{b:.3g} {u}")[0]
        blf.position(font, x + w - tw, y - 14 * ui, 0)
        blf.draw(font, f"{b:.3g} {u}")
        blf.position(font, x + w + 8 * ui, y, 0)
        name = {it.identifier: it.name for it in
                g.bl_rna.properties["color_by"].enum_items}.get(mode, mode)
        blf.draw(font, name)


def register():
    _handles.append((bpy.types.SpaceView3D.draw_handler_add(draw_view, (), 'WINDOW', 'POST_VIEW'), 'WINDOW'))
    _handles.append((bpy.types.SpaceView3D.draw_handler_add(draw_hud, (), 'WINDOW', 'POST_PIXEL'), 'WINDOW'))


def unregister():
    for h, r in _handles:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(h, r)
        except Exception:
            pass
    _handles.clear()
    invalidate()
    _shader.clear()
