"""The Point Lattice calibration catalogue (0.22).

Test pieces on the grid of your lattice (X / Y / Z spacing): a BRIDGE piece
is two towers with k free points between them at the top, a CANTILEVER
piece one tower with an arm k points long. Columns: k = 1 .. steps. Rows:
every kind x every VARIANT of the tested settings (speed, sag compensation,
fan, flow): one setting at a time, or every combination.

Each piece's span carries its variant as point values (core.lattice
build(values=...)); its towers carry none (NaN) and print as set. So the
whole catalogue is ONE point cloud, sliced and printed like any lattice,
and the slice says per piece which lines it really became (a span point
a diagonal of its tower reaches is held by a strut, not a bridge).

Every piece lies on the same grid (offsets are whole grid steps) and far
enough from the next that the lattice never joins two pieces.

No bpy in here.
"""

import itertools
import math

import numpy as np

# key, label, unit, value key for core.lattice, (default from, to)
PARAMS = (
    ("speed", "Speed", "mm/s", "speed_mms", (3.0, 9.0)),
    ("sag", "Sag", "mm", "sag", (0.0, 1.0)),
    ("fan", "Fan", "%", "fan", (40.0, 100.0)),
    ("flow", "Flow", "x", "flow", (0.9, 1.2)),
)
KINDS = ("BRIDGE", "CANT")
KIND_NAMES = {"BRIDGE": "Bridge", "CANT": "Cantilever"}


def rise_angles(x, y, z):
    """Degrees: a diagonal in the X-Z plane, the Y-Z plane, the space
    diagonal (the shallowest strut the grid makes)."""
    x, y, z = max(float(x), 1e-6), max(float(y), 1e-6), max(float(z), 1e-6)
    return (math.degrees(math.atan2(z, x)), math.degrees(math.atan2(z, y)),
            math.degrees(math.atan2(z, math.hypot(x, y))))


def steps(lo, hi, count):
    count = max(int(count), 1)
    if count == 1:
        return [float(lo)]
    return [float(lo) + (float(hi) - float(lo)) * i / (count - 1) for i in range(count)]


def variants(params, combine="ONE"):
    """params: {key: (from, to, count)} of the tested settings (in their
    units). ONE: one setting at a time (the others as set); ALL: every
    combination. A list of {key: value}; [{}] when nothing is tested."""
    keys = [k for k, *_ in PARAMS if k in params]
    if not keys:
        return [{}]
    vals = {k: steps(*params[k]) for k in keys}
    if combine == "ALL":
        return [dict(zip(keys, c)) for c in itertools.product(*(vals[k] for k in keys))]
    out = []
    for k in keys:
        out += [{k: v} for v in vals[k]]
    return out


def lattice_values(v):
    """A variant in the units core.lattice takes (fan 0..1)."""
    out = {}
    for key, _, unit, vk, _ in PARAMS:
        if key in v:
            out[vk] = float(v[key]) / 100.0 if unit == "%" else float(v[key])
    return out


def build(x=5.0, y=5.0, z=5.0, steps_=4, height=3, kinds=KINDS, params=None,
          combine="ONE"):
    """The catalogue: {"points" (N,3) from 0, "values" {lattice key: (N,)
    NaN where not tested}, "pieces": [...], "size": (w, d, h), "grid"}.
    A piece: n (1..), kind, k (free points), variant {key: value}, row,
    col, idx (its points), span (index of its span points), box (x0, y0,
    x1, y1), length (mm of free span), plus 'tower' (x of its towers)."""
    dx, dy, dz = max(float(x), 0.5), max(float(y), 0.5), max(float(z), 0.5)
    height = max(int(height), 2)
    steps_ = max(int(steps_), 1)
    kinds = [k for k in KINDS if k in (kinds or ())] or ["BRIDGE"]
    var = variants(params or {}, combine)
    # the lattice joins points up to this far (core.wireframe._neighbours)
    reach = math.sqrt(dx * dx + dy * dy + dz * dz) * 1.05
    gx = int(math.ceil(reach / dx)) + 1          # free grid steps between pieces
    gy = int(math.ceil(reach / dy)) + 1
    top = (height - 1)

    def width(kind, k):                          # in grid steps, minus one
        return (k + 3) if kind == "BRIDGE" else (k + 1)

    col_w = [max(width(kd, k) for kd in kinds) for k in range(1, steps_ + 1)]
    col_x = []
    cx = 0
    for w in col_w:
        col_x.append(cx)
        cx += w + 1 + gx
    pts, owner, span_mask = [], [], []
    pieces = []
    row = 0
    for kind in kinds:
        for v in var:
            for ci, k in enumerate(range(1, steps_ + 1)):
                n = len(pieces)
                ix0, iy0 = col_x[ci], row * (1 + 1 + gy)
                first = len(pts)

                def put(ix, iy, iz, sp):
                    pts.append((ix * dx, iy * dy, iz * dz))
                    owner.append(n)
                    span_mask.append(sp)

                towers = [ix0, ix0 + k + 2] if kind == "BRIDGE" else [ix0]
                for t in towers:
                    for iz in range(height):
                        for ddx in (0, 1):
                            for ddy in (0, 1):
                                put(t + ddx, iy0 + ddy, iz, False)
                for i in range(k):
                    for ddy in (0, 1):
                        put(ix0 + 2 + i, iy0 + ddy, top, True)
                idx = np.arange(first, len(pts))
                span = np.array([j for j in idx if span_mask[j]], np.int64)
                x1 = ix0 + width(kind, k)
                pieces.append({
                    "n": n + 1, "kind": kind, "k": k, "variant": dict(v), "row": row,
                    "col": ci, "idx": idx, "span": span,
                    "box": (ix0 * dx, iy0 * dy, x1 * dx, (iy0 + 1) * dy),
                    "length": (k + 1) * dx if kind == "BRIDGE" else k * dx,
                    "tower": [t * dx for t in towers]})
            row += 1
    P = np.array(pts, float).reshape(-1, 3)
    values = {}
    span_mask = np.array(span_mask, bool)
    for key, _, unit, vk, _ in PARAMS:
        if not any(key in p["variant"] for p in pieces):
            continue
        arr = np.full(len(P), np.nan)
        for p in pieces:
            if key in p["variant"]:
                val = float(p["variant"][key]) / (100.0 if unit == "%" else 1.0)
                arr[p["span"]] = val
        values[vk] = arr
    size = (P[:, 0].max() + dx if len(P) else 0.0, P[:, 1].max() + dy if len(P) else 0.0,
            top * dz)
    return {"points": P, "values": values, "pieces": pieces, "size": size,
            "grid": (dx, dy, dz), "height": height, "steps": steps_, "kinds": kinds,
            "variants": var, "combine": combine}


def fmt_value(key, v):
    unit = {k: u for k, _, u, _, _ in PARAMS}[key]
    if unit == "%":
        return f"{v:.0f}%"
    if unit == "x":
        return f"x{v:.2f}"
    if unit == "mm/s":
        return f"{v:.1f} mm/s"
    return f"{v:.2f} mm"


def piece_label(p):
    """Two short lines under a piece in the catalogue."""
    head = f"#{p['n']} {KIND_NAMES[p['kind']]} {p['k']} pt / {p['length']:.0f} mm"
    v = p["variant"]
    if not v:
        return head, "as set"
    names = {k: lab for k, lab, *_ in PARAMS}
    return head, "  ".join(f"{names[k]} {fmt_value(k, v[k])}" for k, *_ in PARAMS if k in v)


def piece_classes(cat, tp):
    """Per piece: how many lines touching its SPAN became which lattice
    class (core.lattice classes), plus 'skipped' (left out). From the
    sliced catalogue's meta['lattice_lines'] / lattice_skipped."""
    span_of = np.full(len(cat["points"]), -1, np.int64)
    for i, p in enumerate(cat["pieces"]):
        span_of[p["span"]] = i
    out = [dict({c: 0 for c in range(7)}, skipped=0) for _ in cat["pieces"]]
    for a, b, c in tp.meta.get("lattice_lines", np.zeros((0, 3), np.int64)):
        o = span_of[b] if span_of[b] >= 0 else span_of[a]
        if o >= 0:
            out[o][int(c)] += 1
    P = cat["points"]
    for row in tp.meta.get("lattice_skipped", np.zeros((0, 6))):
        for q in (row[:3], row[3:]):
            d = np.linalg.norm(P - q, axis=1)
            j = int(np.argmin(d)) if len(d) else -1
            if j >= 0 and d[j] < 1e-3 and span_of[j] >= 0:
                out[span_of[j]]["skipped"] += 1
                break
    return out


def summary(cat, bed=None):
    """Numbers for the panel: pieces, rows, footprint, fits the bed."""
    w, d, h = cat["size"]
    fits = True if bed is None else (w <= bed[0] - 10 and d <= bed[1] - 10)
    return {"pieces": len(cat["pieces"]), "rows": 1 + max((p["row"] for p in cat["pieces"]),
                                                          default=0),
            "w": w, "d": d, "h": h, "fits": fits, "points": len(cat["points"])}
