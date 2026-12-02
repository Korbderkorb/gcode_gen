"""The Point Lattice calibration catalogue (0.22).

Test pieces on the grid of your lattice (X / Y / Z spacing): a BRIDGE piece
is two towers with k free points between them at the top, a CANTILEVER
piece one tower with an arm k points long, a STRUT piece (0.26) one tower
whose own struts carry the tested values (do the verticals reach their
height, do the bands hold?). 0.27: laid out as TABLES (blocks_for): for
bridges / cantilevers X = the free points (a range per kind), Y = a tested
value; for struts X = the first tested value, Y = the second; a table per
further value (every combination) or per tested value (one at a time).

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
    ("dwell", "Dwell", "ms", "dwell", (300.0, 1500.0)),
)
KINDS = ("BRIDGE", "CANT", "STRUT")
KIND_NAMES = {"BRIDGE": "Bridge", "CANT": "Cantilever", "STRUT": "Struts"}
# 0.26: how a printed piece came out (the feedback, Blender's catalogue window)
RATINGS = ("NONE", "GOOD", "MID", "BAD")
RATING_NAMES = {"NONE": "not rated", "GOOD": "good", "MID": "in between", "BAD": "failed"}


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


KIND_PLURAL = {"BRIDGE": "Bridges", "CANT": "Cantilevers", "STRUT": "Struts"}


def _param(key):
    return {k: (lab, unit) for k, lab, unit, *_ in PARAMS}[key]


def blocks_for(kind, params, combine, lengths):
    """0.27: the tables of one kind, as printed: [{kind, fixed {key: v},
    test (the key tested ONE at a time, else None), x_key / y_key (a
    parameter key, or 'k' = the free points), cols, rows (values), cells
    [[variant + k]]}]. Bridges / cantilevers: X = the free points, Y = the
    first tested value, a table per value of the second (and further) one.
    Struts: X = the first tested value, Y = the second, a table per further
    value. One at a Time: a table per tested value."""
    keys = [k for k, *_ in PARAMS if k in params]
    vals = {k: steps(*params[k]) for k in keys}
    lens = list(range(int(lengths[0]), int(lengths[1]) + 1)) if kind != "STRUT" else [0]
    out = []

    def table(fixed, test, xk, xs, yk, ys):
        cells = []
        for yv in ys:
            row = []
            for xv in xs:
                v = dict(fixed)
                k = 0
                for key, val in ((xk, xv), (yk, yv)):
                    if key == "k":
                        k = val
                    elif key is not None:
                        v[key] = val
                row.append((v, k))
            cells.append(row)
        out.append({"kind": kind, "fixed": dict(fixed), "test": test, "x_key": xk,
                    "y_key": yk, "cols": list(xs), "rows": list(ys), "cells": cells})

    if not keys:
        table({}, None, "k" if kind != "STRUT" else None, lens, None, [None])
    elif combine != "ALL":
        for key in keys:
            if kind == "STRUT":
                table({}, key, key, vals[key], None, [None])
            else:
                table({}, key, "k", lens, key, vals[key])
    else:
        if kind == "STRUT":
            xk, yk, rest = keys[0], (keys[1] if len(keys) > 1 else None), keys[2:]
        else:
            xk, yk, rest = "k", keys[0], keys[1:]
        for combo in itertools.product(*(vals[k] for k in rest)):
            fixed = dict(zip(rest, combo))
            xs = lens if xk == "k" else vals[xk]
            ys = vals[yk] if yk is not None else [None]
            table(fixed, None, xk, xs, yk, ys)
    return out


def axis_title(key):
    if key == "k":
        return "Free points"
    if key is None:
        return ""
    lab, unit = _param(key)
    return f"{lab} ({unit})"


def axis_value(key, v):
    if key == "k":
        return f"{v} pt"
    if key is None or v is None:
        return ""
    return fmt_value(key, v)


def block_title(b):
    t = KIND_PLURAL[b["kind"]]
    if b["fixed"]:
        t += "  ·  " + "  ".join(f"{_param(k)[0]} {fmt_value(k, b['fixed'][k])}"
                                 for k, *_ in PARAMS if k in b["fixed"])
    if b["test"]:
        t += f"  ·  testing {_param(b['test'])[0]}"
    if not b["fixed"] and not b["test"] and b["y_key"] is None and b["x_key"] in (None, "k"):
        t += "  ·  as set"
    return t


def build(x=5.0, y=5.0, z=5.0, steps_=4, height=3, kinds=KINDS, params=None,
          combine="ONE", bridge_len=None, cant_len=None, strut_height=None, bed=None):
    """The catalogue: {"points" (N,3) from 0, "values" {lattice key: (N,)
    NaN where not tested}, "pieces": [...], "blocks": [...], "size": (w, d,
    h), "grid"}. A piece: n (1..), kind, k (free points), variant {key:
    value}, block / r / c (its table and cell), row (the plate row, front to
    back = last to first), col, idx (its points), span (index of its span
    points), box (x0, y0, x1, y1), length (mm of free span; struts: tower
    height), plus 'tower' (x of its towers). 0.27: bridge_len / cant_len =
    (from, to) free points (default 1 .. steps_), strut_height = the strut
    towers' points (default height). bed (w, d) mm: tables side by side
    while they fit its width. Reading order: the first table at the back
    left, its first row on top."""
    dx, dy, dz = max(float(x), 0.5), max(float(y), 0.5), max(float(z), 0.5)
    height = max(int(height), 2)
    steps_ = max(int(steps_), 1)
    bl = sorted(int(max(v, 1)) for v in (bridge_len or (1, steps_)))
    cl = sorted(int(max(v, 1)) for v in (cant_len or (1, steps_)))
    sh = max(int(strut_height or height), 2)
    kinds = [k for k in KINDS if k in (kinds or ())] or ["BRIDGE"]
    params = params or {}
    var = variants(params, combine)
    # the lattice joins points up to this far (core.wireframe._neighbours)
    reach = math.sqrt(dx * dx + dy * dy + dz * dz) * 1.05
    gx = int(math.ceil(reach / dx)) + 1          # free grid steps between pieces
    gy = int(math.ceil(reach / dy)) + 1
    row_h = 2 + gy

    def width(kind, k):                          # in grid steps, minus one
        if kind == "STRUT":
            return 1
        return (k + 3) if kind == "BRIDGE" else (k + 1)

    blocks = []
    for kind in kinds:
        blocks += blocks_for(kind, params, combine,
                             bl if kind == "BRIDGE" else cl if kind == "CANT" else (0, 0))
    # each table's columns (x in grid steps) and size, then the tables on
    # shelves: left to right while they fit the bed's width, a new shelf
    # per kind; the first shelf at the back, a table's first row on top
    for b in blocks:
        xs, cx = [], 0
        for v, k in b["cells"][0]:
            xs.append(cx)
            cx += width(b["kind"], k) + 1 + gx
        b["_xs"], b["_w"], b["_h"] = xs, cx, len(b["rows"]) * row_h
    shelves = []
    for bi, b in enumerate(blocks):
        s = shelves[-1] if shelves else None
        if (s is None or blocks[s[-1]]["kind"] != b["kind"] or bed is None
                or (sum(blocks[i]["_w"] for i in s) + b["_w"]) * dx > bed[0]):
            shelves.append([bi])
        else:
            s.append(bi)
    sh_h = [max(blocks[i]["_h"] for i in s) for s in shelves]
    sh_y = [0] * len(shelves)
    cur = 0
    for si in range(len(shelves) - 1, -1, -1):
        sh_y[si] = cur
        cur += sh_h[si] + 1
    for si, s in enumerate(shelves):
        x0 = 0
        for bi in s:
            b = blocks[bi]
            b["_x0"], b["_ytop"] = x0, sh_y[si] + sh_h[si]
            x0 += b["_w"] + 2
    pts, owner, span_mask = [], [], []
    pieces = []
    gi = 0
    for bi, b in enumerate(blocks):
        kind = b["kind"]
        top = (sh if kind == "STRUT" else height) - 1
        xs = [b["_x0"] + x for x in b["_xs"]]
        b["cells_n"] = []
        for r, cells in enumerate(b["cells"]):
            iy0 = b["_ytop"] - (r + 1) * row_h
            gi += 1
            ns = []
            for c, (v, k) in enumerate(cells):
                n = len(pieces)
                ix0 = xs[c]
                first = len(pts)

                def put(ix, iy, iz, sp):
                    pts.append((ix * dx, iy * dy, iz * dz))
                    owner.append(n)
                    span_mask.append(sp)

                towers = [ix0, ix0 + k + 2] if kind == "BRIDGE" else [ix0]
                for t in towers:
                    for iz in range(top + 1):
                        for ddx in (0, 1):
                            for ddy in (0, 1):
                                put(t + ddx, iy0 + ddy, iz, kind == "STRUT")
                for i in range(k if kind != "STRUT" else 0):
                    for ddy in (0, 1):
                        put(ix0 + 2 + i, iy0 + ddy, top, True)
                idx = np.arange(first, len(pts))
                span = np.array([j for j in idx if span_mask[j]], np.int64)
                x1 = ix0 + width(kind, k)
                length = ((k + 1) * dx if kind == "BRIDGE" else
                          k * dx if kind == "CANT" else top * dz)
                pieces.append({
                    "n": n + 1, "kind": kind, "k": k, "variant": dict(v), "row": gi - 1,
                    "col": c, "block": bi, "r": r, "c": c, "idx": idx, "span": span,
                    "box": (ix0 * dx, iy0 * dy, x1 * dx, (iy0 + 1) * dy),
                    "length": length,
                    "tower": [t * dx for t in towers]})
                ns.append(n)
            b["cells_n"].append(ns)
        b["title"] = block_title(b)
        b["x_title"], b["y_title"] = axis_title(b["x_key"]), axis_title(b["y_key"])
        b["col_labels"] = [axis_value(b["x_key"], v) for v in b["cols"]]
        b["row_labels"] = [axis_value(b["y_key"], v) for v in b["rows"]]
    P = np.array(pts, float).reshape(-1, 3)
    values = {}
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
            P[:, 2].max() if len(P) else 0.0)
    return {"points": P, "values": values, "pieces": pieces, "blocks": blocks, "size": size,
            "grid": (dx, dy, dz), "height": height, "strut_height": sh, "steps": steps_,
            "bridge_len": tuple(bl), "cant_len": tuple(cl), "kinds": kinds,
            "variants": var, "combine": combine}


def block_json(b):
    """A table for the report / the catalogue stored on the object."""
    return {k: b[k] for k in ("kind", "title", "x_title", "y_title", "col_labels", "row_labels",
                              "cells_n")}


def short_label(p, b=None, names=True):
    """What sets a piece apart within its table: its free points and the
    values its table does not fix (names=False: the values alone, as the
    window's lines under the table's axis names)."""
    bits = []
    if p["kind"] != "STRUT":
        bits.append(f"{p['k']} pt")
    fixed = (b or {}).get("fixed", {})
    bits += [(f"{_param(k)[0]} " if names else "") + fmt_value(k, p["variant"][k])
             for k, *_ in PARAMS if k in p["variant"] and k not in fixed]
    return "  ·  ".join(bits) if bits else "as set"


def setup_text(sp):
    """0.27: the calibration as set (core.build's arguments), line by line:
    what the report shows to set it up again."""
    out = [("Grid", f"X {sp['x']:g}  Y {sp['y']:g}  Z {sp['z']:g} mm")]
    kinds = sp.get("kinds") or []
    if "BRIDGE" in kinds:
        a, b = sp.get("bridge_len") or (1, sp.get("steps_", 4))
        out.append(("Bridges", f"{a} to {b} free points, towers {sp['height']} points"))
    if "CANT" in kinds:
        a, b = sp.get("cant_len") or (1, sp.get("steps_", 4))
        out.append(("Cantilevers", f"{a} to {b} free points, towers {sp['height']} points"))
    if "STRUT" in kinds:
        out.append(("Struts", f"towers {sp.get('strut_height') or sp['height']} points"))
    for key, lab, unit, *_ in PARAMS:
        if key in (sp.get("params") or {}):
            lo, hi, n = sp["params"][key]
            out.append((f"Test {lab}", f"{fmt_value(key, lo)} to {fmt_value(key, hi)}, {n} steps"))
    out.append(("Combine", "every combination" if sp.get("combine") == "ALL"
                else "one at a time"))
    return out


def fmt_value(key, v):
    unit = {k: u for k, _, u, _, _ in PARAMS}[key]
    if unit == "%":
        return f"{v:.0f}%"
    if unit == "x":
        return f"x{v:.2f}"
    if unit == "mm/s":
        return f"{v:.1f} mm/s"
    if unit == "ms":
        return f"{v:.0f} ms"
    return f"{v:.2f} mm"


def piece_label(p):
    """Two short lines under a piece in the catalogue."""
    if p["kind"] == "STRUT":
        head = f"#{p['n']} Struts {p['length']:g} mm"
    else:
        head = f"#{p['n']} {KIND_NAMES[p['kind']]} {p['k']} pt / {p['length']:.0f} mm"
    v = p["variant"]
    if not v:
        return head, "as set"
    names = {k: lab for k, lab, *_ in PARAMS}
    return head, "  ".join(f"{names[k]} {fmt_value(k, v[k])}" for k, *_ in PARAMS if k in v)


def printed_with(p, s, fan_default=1.0):
    """0.26: what the piece's tested lines were printed with: the setting
    of their line class, replaced by the piece's variant. s: the slice
    settings (bridge.settings + the catalogue's overrides); fan_default:
    the part fan the struts get (the filament's). Values in the panel's
    units (speed mm/s, sag mm or 'mm / 10 mm', fan %, flow x, dwell ms)."""
    kind = p["kind"]
    if kind == "BRIDGE":
        base = {"speed": s.get("bridge_speed", 6.0), "sag": f"{s.get('bridge_sag', 0.0):g} / 10 mm",
                "fan": 100.0 * float((s.get("fans") or {}).get("BRIDGE", fan_default)),
                "flow": s.get("bridge_flow", 1.0), "dwell": 0.0}
    elif kind == "CANT":
        base = {"speed": s.get("cant_speed", 4.0), "sag": f"{s.get('cant_sag', 0.5):g} / 10 mm",
                "fan": 100.0 * float((s.get("fans") or {}).get("CANT", fan_default)),
                "flow": s.get("cant_flow", 1.0), "dwell": s.get("cant_dwell", 800.0)}
    else:
        base = {"speed": s.get("speed_strut", 8.0), "sag": float(s.get("apex_sag", 0.0)),
                "fan": 100.0 * float(fan_default), "flow": s.get("strut_flow", 1.0),
                "dwell": s.get("dwell_ms", 600.0)}
    out = {}
    names = {k: lab for k, lab, *_ in PARAMS}
    for key, *_ in PARAMS:
        v = p["variant"].get(key, base[key])
        tested = key in p["variant"]
        out[names[key]] = ((fmt_value(key, float(v)) if not isinstance(v, str) else v)
                           + (" (tested)" if tested else ""))
    return out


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
            "tables": len(cat.get("blocks", ())),
            "w": w, "d": d, "h": h, "fits": fits, "points": len(cat["points"])}
