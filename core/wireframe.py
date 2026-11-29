"""Wireframe / spatial printing paths.

Two generators, both from the Grasshopper toolkit:

* ``lattice_path`` -- a port of ``Pointcloud_Path_Generator.py`` (2_4): a 3D
  array of points becomes one continuous polyline, motif TRUSS / ZIGZAG /
  SPIKE / SPIKE_RETRACE / LATTICE, optional triangulation, with the
  nozzle-cone collision check. The logic, the order of passes and the
  rule-(b) travel flags are kept exactly; only Rhino types became tuples.

* ``rings_path`` -- the 2_3 wireframe: horizontal contour RINGS every few
  millimetres (every island and hole), joined by a zig-zag of free-standing
  STRUTS with a dwell at each apex (WirePrint style), spaced so the hot end
  clears every downward strand.

* ``edges_path`` -- a mesh's own edges as strands, printed bottom-up, each
  growing from something already standing.

``check_collisions`` is the cone check from 2_4, usable on any toolpath.

No bpy in here.
"""

import math

import numpy as np

from . import polygons as pg
from .toolpath import Builder, F, from_points

MODES = ("TRUSS", "ZIGZAG", "SPIKE", "SPIKE_RETRACE", "LATTICE")
# Plausible FDM hot end + shroud. MEASURE YOUR OWN.
DEFAULT_PROFILE = [(0.0, 0.5), (2.0, 3.0), (5.0, 6.0), (15.0, 12.0), (25.0, 18.0)]
# Separation of a deliberately duplicated apex: a real span for curve tools,
# but under the merger's 0.001 mm extrusion threshold.
EPS_DUP = 0.0005


def _dist(a, b):
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def parse_profile(values):
    """Flat [h0, r0, h1, r1, ...] -> sorted pairs, or the default."""
    try:
        nums = [float(v) for v in values if v is not None]
    except (TypeError, ValueError):
        return list(DEFAULT_PROFILE), False
    if len(nums) < 4:
        return list(DEFAULT_PROFILE), False
    pairs = [(nums[i], abs(nums[i + 1])) for i in range(0, len(nums) - 1, 2)]
    pairs.sort(key=lambda hr: hr[0])
    return pairs, True


def cone_radius(profile, dz):
    if dz <= profile[0][0]:
        return profile[0][1]
    for i in range(1, len(profile)):
        h0, r0 = profile[i - 1]
        h1, r1 = profile[i]
        if dz <= h1:
            t = (dz - h0) / (h1 - h0) if h1 > h0 else 0.0
            return r0 + (r1 - r0) * t
    return profile[-1][1]


class HeightMap:
    """Sparse XY grids of the highest printed material, queried against a
    CONE: material dz above the tip collides only if closer than the hot
    end's radius at that height. A fine grid near the tip (where the cone
    is narrow and distance matters), a coarse one further out."""

    def __init__(self, cell, profile):
        self.cell = max(float(cell), 0.5)
        self.fine = max(min(0.75, self.cell / 2.0), 0.25)
        self.g = {}
        self.gf = {}
        self.profile = profile
        self.max_r = max(r for _, r in profile)
        self.r0 = 2.0 * self.cell                 # coarse from here out
        self.ds = down_slope(profile)
        n = int(math.ceil(self.max_r / self.cell)) + 1
        offs = []
        for dx in range(-n, n + 1):
            for dy in range(-n, n + 1):
                d = math.sqrt(dx * dx + dy * dy) * self.cell
                if self.r0 + 0.25 * self.cell <= d <= self.max_r + self.cell:
                    offs.append((d, dx, dy))
        offs.sort()
        self.offsets = offs
        rf = self.r0 + 0.75 * self.cell
        n = int(math.ceil(rf / self.fine))
        offs = []
        for dx in range(-n, n + 1):
            for dy in range(-n, n + 1):
                d = math.sqrt(dx * dx + dy * dy) * self.fine
                if d <= rf:
                    offs.append((d, dx, dy))
        offs.sort()
        self.offsets_f = offs

    def _key(self, x, y, c=None):
        c = c or self.cell
        return (int(math.floor(x / c)), int(math.floor(y / c)))

    def add(self, a, b):
        d = _dist(a, b)
        n = max(2, int(d / self.fine) + 2)
        for i in range(n + 1):
            t = i / float(n)
            x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            z = a[2] + (b[2] - a[2]) * t
            for g, c in ((self.g, self.cell), (self.gf, self.fine)):
                k = self._key(x, y, c)
                if g.get(k, -1e9) < z:
                    g[k] = z

    def strike(self, x, y, z, tol=0.2, skip=(), base=None):
        """skip: nodes (x, y, z) the segment starts or ends at: material
        that only rises a little from such a node (the strands meeting
        there, which the tip has to touch) is no collision. base: the node
        the segment starts from: the strut standing right under it (the
        one the segment leaves from) is no collision either."""
        worst = None
        fx, fy = self._key(x, y, self.fine)
        for d, dx, dy in self.offsets_f:
            peak = self.gf.get((fx + dx, fy + dy))
            if peak is None:
                continue
            dz = peak - z
            if dz <= tol:
                continue
            if base is not None and peak <= base[2] + tol:
                mx, my = (fx + dx + 0.5) * self.fine, (fy + dy + 0.5) * self.fine
                if math.hypot(mx - base[0], my - base[1]) <= 1.0 + 0.5 * self.fine:
                    continue
            if skip:
                # a strand leaving the node no steeper than the hot end's
                # flank (as every strand of a chain does)
                mx, my = (fx + dx + 0.5) * self.fine, (fy + dy + 0.5) * self.fine
                if any(peak - q[2] <= max(1.5, (dq + self.fine) / self.ds)
                       for q in skip for dq in (math.hypot(mx - q[0], my - q[1]),)):
                    continue
            pen = cone_radius(self.profile, dz) - d
            if pen > 0 and (worst is None or pen > worst):
                worst = pen
        cx, cy = self._key(x, y)
        for d, dx, dy in self.offsets:
            peak = self.g.get((cx + dx, cy + dy))
            if peak is None:
                continue
            dz = peak - z
            if dz <= tol:
                continue
            pen = cone_radius(self.profile, dz) - d
            if pen > 0 and (worst is None or pen > worst):
                worst = pen
        return worst

    def hits(self, a, b, tol=0.2):
        d = _dist(a, b)
        n = max(2, int(d / self.fine) + 2)
        out = []
        for i in range(n + 1):
            t = i / float(n)
            x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            z = a[2] + (b[2] - a[2]) * t
            near = tuple(q for q in (a, b) if math.hypot(x - q[0], y - q[1]) <= 2.0
                         and abs(z - q[2]) <= 1.5)
            pen = self.strike(x, y, z, tol, near, a)
            if pen is not None:
                out.append(((x, y, z), pen))
        return out


LATTICE_CONFIRM = 20000     # more points than this: slicing asks first (time only)
# measured, pure Python (2026 desktop): path points per input point, and
# seconds per path point of the cone check
_PATH_PER_POINT = {"TRUSS": 1.95, "ZIGZAG": 2.0, "SPIKE": 5.1, "SPIKE_RETRACE": 5.1,
                   "LATTICE": 5.3}


def lattice_seconds(n, mode="TRUSS", check=True):
    """A rough guess of how long lattice_path takes for n points. Every
    motif grows linearly except LATTICE (its graph walk searches all points
    when it gets stuck: quadratic)."""
    mode = str(mode).upper()
    t = 6e-5 * n
    if mode == "LATTICE":
        t += 3.7e-7 * n * n
    if check:
        t += 5.8e-4 * n * _PATH_PER_POINT.get(mode, 2.0)
    return t


def check_collisions(pos, seg_travel, profile=None, limit=2000, tol=0.2, progress=None):
    """Run the cone check along a path. pos (N,3), seg_travel (N,) per segment.
    Returns (points, worst_penetration, first_index, hit_count).

    A segment is checked against everything printed before it EXCEPT the
    two printed segments just before it: that strand is still attached to
    the nozzle tip (at the shared point the tip's own radius always
    'overlaps' it), and the one before meets it at the apex the nozzle has
    just come down from (its low end is at the tip's height, below the
    tolerance).
    tol: material up to this far above the tip is not a collision (the
    nozzle presses onto it: a ring on sag-compensated apexes). Near the
    node a segment starts or ends at, material rising only a little from
    the node is no collision either (other strands meeting there: the tip
    touches the node); a strut standing up from it still is."""
    profile = profile or DEFAULT_PROFILE
    hmap = HeightMap(max(max(r for _, r in profile) / 6.0, 1.0), profile)
    pts = []
    worst = None
    n_hits = 0
    P = [tuple(map(float, p)) for p in pos]
    pending = []
    for i in range(1, len(P)):
        if progress is not None and i % 500 == 0:
            progress(i / len(P), "Collision check")
        a, b = P[i - 1], P[i]
        for (pt, pen) in hmap.hits(a, b, tol):
            n_hits += 1
            if len(pts) < limit:
                pts.append(pt)
            if worst is None or pen > worst[0]:
                worst = (pen, i)
        if seg_travel[i]:
            # a travel: the strands are left behind
            for seg in pending:
                hmap.add(*seg)
            pending = []
        else:
            pending.append((a, b))
            if len(pending) > 2:
                hmap.add(*pending.pop(0))
    for seg in pending:
        hmap.add(*seg)
    return pts, (worst[0] if worst else 0.0), (worst[1] if worst else -1), n_hits


def down_slope(profile):
    """How far a strand printed DOWNWARDS must run sideways per mm it drops
    so the hot end clears it: the steepest flank of the nozzle profile
    (its tip radius left out: the strand leaves from the tip)."""
    r0 = profile[0][1]
    best = 0.0
    for h, r in profile[1:]:
        if h > 1e-6:
            best = max(best, (r - r0) / h)
    return max(best, 0.5)


# --------------------------------------------------------------------------
# 2_4: point cloud lattice
# --------------------------------------------------------------------------

def _band(points, tol):
    buckets = {}
    for p in points:
        buckets.setdefault(int(round(p[2] / tol)), []).append(p)
    return [(sum(p[2] for p in buckets[k]) / len(buckets[k]), buckets[k])
            for k in sorted(buckets.keys())]


def _serpentine(pts, tol):
    rows = {}
    for p in pts:
        rows.setdefault(int(round(p[1] / tol)), []).append(p)
    ordered = []
    for i, k in enumerate(sorted(rows.keys())):
        row = sorted(rows[k], key=lambda p: p[0])
        if i % 2:
            row.reverse()
        ordered.extend(row)
    return ordered


def _serpentine_weave(pts, tol, swap=False):
    def major(p):
        return p[0] if swap else p[1]

    def minor(p):
        return p[1] if swap else p[0]

    rows = {}
    for p in pts:
        rows.setdefault(int(round(major(p) / tol)), []).append(p)
    keys = sorted(rows.keys())
    for k in keys:
        rows[k].sort(key=minor)
    ordered = []
    for a in range(0, len(keys), 2):
        ra = rows[keys[a]]
        rb = rows[keys[a + 1]] if a + 1 < len(keys) else None
        if rb is None:
            strip = list(ra)
        else:
            n = min(len(ra), len(rb))
            strip = []
            for c in range(n):
                if c % 2 == 0:
                    strip.append(ra[c])
                    strip.append(rb[c])
                else:
                    strip.append(rb[c])
                    strip.append(ra[c])
            strip.extend(ra[n:])
            strip.extend(rb[n:])
        if (a // 2) % 2:
            strip.reverse()
        ordered.extend(strip)
    return ordered


def _axis_spacing(pts, tol):
    def step(vals):
        vals = sorted(set(vals))
        gaps = [vals[i + 1] - vals[i] for i in range(len(vals) - 1)
                if vals[i + 1] - vals[i] > tol]
        return min(gaps) if gaps else 0.0
    return (step(round(p[0], 4) for p in pts),
            step(round(p[1], 4) for p in pts),
            step(round(p[2], 4) for p in pts))


def _neighbours(pts, max_count, axis, tol):
    dx, dy, dz = axis
    radius = math.sqrt(dx * dx + dy * dy + dz * dz) * 1.05
    if radius <= tol:
        radius = max(dx, dy, dz, 1.0) * 1.05
    cell = radius
    buckets = {}
    for i, p in enumerate(pts):
        buckets.setdefault((int(math.floor(p[0] / cell)), int(math.floor(p[1] / cell)),
                            int(math.floor(p[2] / cell))), []).append(i)
    out = []
    for i, p in enumerate(pts):
        key = (int(math.floor(p[0] / cell)), int(math.floor(p[1] / cell)),
               int(math.floor(p[2] / cell)))
        cand = []
        for ddx in (-1, 0, 1):
            for ddy in (-1, 0, 1):
                for ddz in (-1, 0, 1):
                    for j in buckets.get((key[0] + ddx, key[1] + ddy, key[2] + ddz), ()):
                        if j == i:
                            continue
                        d = _dist(p, pts[j])
                        if tol < d <= radius:
                            cand.append((d, j))
        cand.sort()
        out.append([j for _, j in cand[:max_count]])
    return out


def point_values(path, ch_travel, idx_of, values, n_in):
    """Per-point values of the INPUT points carried onto the lattice path.

    values: {"flow"|"speed"|"pause": sequence of n_in floats}, index-aligned
    with the input points (missing keys or None = not used).
    Returns (source, flow_fac, speed_fac, pause_ms): source = the input point
    each path point stands on (-1 for lift and duplicate points). A path
    point on an input point takes that point's flow and speed MULTIPLIER (1
    elsewhere); the G-code writer averages both ends of a segment, so a
    strut gets the mean of its two points. pause (ms) is a dwell at the
    point, at least the motif's own: on a printed arrival, or on its
    EPS_DUP duplicate right after it where the motif dwells there (SPIKE).
    """
    n = len(path)
    src = np.array([idx_of.get((round(p[0], 4), round(p[1], 4), round(p[2], 4)), -1)
                    for p in path], np.int64)
    on = src >= 0
    out = {}
    for key in ("flow", "speed", "pause"):
        v = None if not values else values.get(key)
        if v is None:
            out[key] = None
            continue
        v = np.asarray(v, float).reshape(-1)
        if len(v) != n_in:
            raise ValueError(f"point attribute '{key}': {len(v)} values for {n_in} points")
        v = np.where(np.isfinite(v), v, 0.0 if key == "pause" else 1.0)
        out[key] = np.where(on, v[np.maximum(src, 0)], 0.0 if key == "pause" else 1.0)
    pause = None
    if out["pause"] is not None:
        pause = np.zeros(n)
        for i in np.nonzero(on & (out["pause"] != 0))[0]:
            if ch_travel[i]:
                continue                    # a travel landing: no dwell there
            t = i
            if (i + 1 < n and ch_travel[i + 1] and abs(path[i + 1][2] - path[i][2] - EPS_DUP) < 1e-9
                    and path[i + 1][0] == path[i][0] and path[i + 1][1] == path[i][1]):
                t = i + 1                   # the motif dwells on the duplicate
            pause[t] = out["pause"][i]
    return src, out["flow"], out["speed"], pause


def lattice_path(points, mode="TRUSS", neighbors=6, triangulate=False,
                 profile=None, tol=0.5, dwell=800.0, clearance=5.0,
                 flow=1.0, speed=1.0, check=True, values=None, progress=None):
    """Port of the 2_4 component. points: iterable of (x,y,z).

    Returns a dict with the polyline and its four index-aligned channels
    (flow, speed MULTIPLIERS, pause ms, travel FLAGS under rule (b)), plus the
    lattice edges, collision points and the status text.

    values: optional per-INPUT-point attributes {"flow", "speed", "pause"}
    (see point_values). result["source"] maps every path point to the input
    point it stands on (-1: none).
    progress(fraction, text): optional; may raise to cancel.
    """
    def report(f, text):
        if progress is not None:
            progress(f, text)

    # the share of the time the path itself takes (the rest: the cone check)
    t_all = lattice_seconds(len(points) if hasattr(points, "__len__") else 0, mode, check)
    t_path = lattice_seconds(len(points) if hasattr(points, "__len__") else 0, mode, False)
    share = min(max(t_path / max(t_all, 1e-9), 0.05), 0.95)
    pts_in = [tuple(map(float, p)) for p in points]
    mode = str(mode).upper()
    tol = max(float(tol), 1e-6)
    dwell = max(float(dwell), 0.0)
    clearance = max(float(clearance), 0.0)
    n_max = int(max(0, min(26, neighbors)))
    profile = profile or list(DEFAULT_PROFILE)
    result = {"path": [], "flow": [], "speed": [], "pause": [], "travel": [],
              "lattice_edges": [], "collisions": [], "status": "", "notes": []}
    if not pts_in:
        result["status"] = "ERROR: no points"
        return result
    if mode not in MODES:
        result["status"] = f"ERROR: mode must be one of {MODES}"
        return result

    path, ch_flow, ch_speed, ch_pause, ch_travel = [], [], [], [], []
    notes = result["notes"]

    def emit(pt, travel=0, pause=0.0):
        if path and _dist(path[-1], pt) < 1e-9:
            if pause:
                ch_pause[-1] = float(pause)
            if travel:
                ch_travel[-1] = 1
            return
        path.append(pt)
        ch_travel.append(1 if travel else 0)
        ch_pause.append(float(pause))
        ch_flow.append(float(flow))
        ch_speed.append(float(speed))

    def travel_to(pt, lift=None):
        if not path:
            emit(pt, travel=1)
            return
        last = path[-1]
        emit((last[0], last[1], last[2] + EPS_DUP), travel=1)
        if lift is not None and lift > max(last[2], pt[2]) + EPS_DUP:
            emit((last[0], last[1], lift), travel=1)
            emit((pt[0], pt[1], lift), travel=1)
        emit(pt, travel=1)

    bands = _band(pts_in, tol)
    if len(bands) < 2:
        notes.append(f"only {len(bands)} Z band(s) found - need at least 2; check "
                     f"'tol' against your point spacing")
    axis = _axis_spacing(pts_in, tol)
    nbrs = _neighbours(pts_in, n_max, axis, tol)
    max_member = math.sqrt(axis[0] ** 2 + axis[1] ** 2 + axis[2] ** 2) * 1.05
    if max_member <= tol:
        max_member = max(axis + (1.0,)) * 1.05
    idx_of = {}
    for i, p in enumerate(pts_in):
        idx_of[(round(p[0], 4), round(p[1], 4), round(p[2], 4))] = i

    def key_of(p):
        return (round(p[0], 4), round(p[1], 4), round(p[2], 4))

    degrees = [len(n) for n in nbrs]
    for (a, nb) in enumerate(nbrs):
        for b in nb:
            if b > a:
                result["lattice_edges"].append((pts_in[a], pts_in[b]))

    printed_edges = set()

    def edge_key(a, b):
        return (min(a, b), max(a, b))

    def chord_pass(band_pts, escape_z):
        ids = [idx_of[key_of(p)] for p in band_pts if key_of(p) in idx_of]
        idset = set(ids)
        edges = []
        seen = set()
        for i in ids:
            for j in nbrs[i]:
                if j in idset:
                    e = (min(i, j), max(i, j))
                    if e not in seen:
                        seen.add(e)
                        edges.append(e)
        if not edges:
            return 0
        adj = {}
        for k, (a, b) in enumerate(edges):
            adj.setdefault(a, []).append((b, k))
            adj.setdefault(b, []).append((a, k))
        used = [False] * len(edges)
        cur = edges[0][0]
        travel_to(pts_in[cur], lift=escape_z)
        left = len(edges)
        while left > 0:
            nxt = None
            for (b, k) in adj.get(cur, ()):
                if not used[k]:
                    d = _dist(pts_in[cur], pts_in[b])
                    if nxt is None or d < nxt[0]:
                        nxt = (d, b, k)
            if nxt is None:
                cand = None
                for i in ids:
                    if any(not used[k] for (_, k) in adj.get(i, ())):
                        d = _dist(pts_in[cur], pts_in[i])
                        if cand is None or d < cand[0]:
                            cand = (d, i)
                if cand is None:
                    break
                travel_to(pts_in[cand[1]])
                cur = cand[1]
                continue
            _, b, k = nxt
            used[k] = True
            left -= 1
            emit(pts_in[b], travel=0)
            printed_edges.add(edge_key(cur, b))
            cur = b
        return len(edges)

    n_chords = 0
    n_multi_spike = 0
    if mode == "LATTICE":
        notes.append("LATTICE is experimental - its traversal is not strictly "
                     "bottom-up and collides on dense inputs; prefer TRUSS")
        edges = []
        for a, nb in enumerate(nbrs):
            for b in nb:
                if b > a:
                    edges.append((a, b))
        adj = {}
        for k, (a, b) in enumerate(edges):
            adj.setdefault(a, []).append((b, k))
            adj.setdefault(b, []).append((a, k))
        used = [False] * len(edges)
        visited = [False] * len(pts_in)
        order0 = sorted(range(len(pts_in)), key=lambda i: (pts_in[i][2], pts_in[i][0], pts_in[i][1]))
        cur = order0[0] if order0 else 0
        emit(pts_in[cur], travel=1)
        visited[cur] = True
        remaining = len(edges)
        escape_z = max(p[2] for p in pts_in) + clearance
        while remaining > 0:
            if remaining % 200 == 0:
                report(share * (1 - remaining / max(len(edges), 1)), "Lattice path")
            best = None
            for (nb_i, k) in adj.get(cur, ()):
                if used[k]:
                    continue
                score = (max(pts_in[nb_i][2], pts_in[cur][2]), _dist(pts_in[cur], pts_in[nb_i]))
                if best is None or score < best[0]:
                    best = (score, nb_i, k)
            if best is None:
                cand = None
                for i in range(len(pts_in)):
                    if any(not used[k] for (_, k) in adj.get(i, ())):
                        d = _dist(pts_in[cur], pts_in[i])
                        if cand is None or d < cand[0]:
                            cand = (d, i)
                if cand is None:
                    break
                travel_to(pts_in[cand[1]], lift=escape_z)
                cur = cand[1]
                continue
            _, nb_i, k = best
            used[k] = True
            remaining -= 1
            rising = pts_in[nb_i][2] - pts_in[cur][2] > tol
            fresh = not visited[nb_i]
            emit(pts_in[nb_i], travel=0, pause=dwell if (rising and fresh) else 0.0)
            visited[nb_i] = True
            cur = nb_i
    else:
        for bi in range(len(bands) - 1):
            report(share * bi / max(len(bands) - 1, 1), "Lattice path")
            if triangulate and mode == "TRUSS":
                lo_pts = _serpentine_weave(bands[bi][1], tol, swap=(bi % 2 == 1))
            else:
                lo_pts = _serpentine(bands[bi][1], tol)
            hi_pts = bands[bi + 1][1]
            escape_z = bands[bi + 1][0] + clearance
            hi_ids = set(idx_of[key_of(p)] for p in hi_pts if key_of(p) in idx_of)
            if triangulate:
                if mode == "ZIGZAG" and bi == 0:
                    notes.append("ZIGZAG already lays its own horizontal members, so "
                                 "'triangulate' duplicates them. Use TRUSS for a "
                                 "triangulated structure, or turn it off for ZIGZAG.")
                n_chords += chord_pass(bands[bi][1], escape_z)

            def ups(p, hi_ids=hi_ids):
                i = idx_of.get(key_of(p))
                if i is None:
                    return []
                return [j for j in nbrs[i] if j in hi_ids]

            if mode == "TRUSS":
                started = False
                prev_apex = None
                for i in range(len(lo_pts)):
                    A = lo_pts[i]
                    B = lo_pts[i + 1] if i + 1 < len(lo_pts) else None
                    ia = idx_of.get(key_of(A))
                    if not started:
                        travel_to(A, lift=escape_z)
                        started = True
                    if B is None or ia is None:
                        break
                    reach = [j for j in ups(A) if _dist(pts_in[j], B) <= max_member]
                    pool = [j for j in reach if j != prev_apex] or reach
                    if pool:
                        apex = min(pool, key=lambda j: _dist(pts_in[j], A) + _dist(pts_in[j], B))
                        prev_apex = apex
                        emit(pts_in[apex], travel=0, pause=dwell)
                        emit(B, travel=0)
                    else:
                        prev_apex = None
                        ib = idx_of.get(key_of(B))
                        if (ib is not None and _dist(A, B) <= max_member
                                and edge_key(ia, ib) not in printed_edges):
                            emit(B, travel=0)
                            printed_edges.add(edge_key(ia, ib))
                        else:
                            travel_to(B, lift=escape_z)
            elif mode == "ZIGZAG":
                pairs = [(L, ups(L)[0]) for L in lo_pts if ups(L)]
                n = len(pairs)
                if n:
                    travel_to(pairs[0][0], lift=escape_z)
                    i = 0
                    while i < n:
                        emit(pts_in[pairs[i][1]], travel=0, pause=dwell)
                        if i + 1 < n:
                            emit(pts_in[pairs[i + 1][1]], travel=0, pause=dwell)
                            emit(pairs[i + 1][0], travel=0)
                        if i + 2 < n:
                            emit(pairs[i + 2][0], travel=0)
                        i += 2
            else:  # SPIKE / SPIKE_RETRACE
                for L in lo_pts:
                    targets = sorted(ups(L), key=lambda j: -math.hypot(
                        pts_in[j][0] - L[0], pts_in[j][1] - L[1]))
                    if len(targets) > 1:
                        n_multi_spike += 1
                    for j in targets:
                        H = pts_in[j]
                        if mode == "SPIKE" and path:
                            emit((L[0], L[1], escape_z), travel=1)
                        emit(L, travel=1)
                        emit(H, travel=0)
                        emit((H[0], H[1], H[2] + EPS_DUP), travel=1, pause=dwell)
                        if mode == "SPIKE_RETRACE":
                            emit(L, travel=1)
                        else:
                            emit((H[0], H[1], escape_z), travel=1)
        if triangulate and len(bands) >= 1:
            n_chords += chord_pass(bands[-1][1], bands[-1][0] + clearance)

    src, f_fac, s_fac, p_ms = point_values(path, ch_travel, idx_of, values, len(pts_in))
    if f_fac is not None:
        ch_flow = [a * b for a, b in zip(ch_flow, f_fac)]
    if s_fac is not None:
        ch_speed = [a * b for a, b in zip(ch_speed, s_fac)]
    if p_ms is not None:
        # -1 (wait for confirmation) wins; otherwise the longer dwell
        ch_pause = [b if b < 0 else max(a, b) for a, b in zip(ch_pause, p_ms)]
    result["source"] = src.tolist()

    seg_travel = [False] * len(path)
    for i in range(1, len(path)):
        seg_travel[i] = bool(ch_travel[i - 1]) and bool(ch_travel[i])
    n_hits, worst, first = 0, 0.0, -1
    if check and len(path) > 1:
        cpts, worst, first, n_hits = check_collisions(
            path, seg_travel, profile,
            progress=None if progress is None else
            (lambda f, text: progress(share + (1 - share) * f, text)))
        result["collisions"] = cpts

    length = sum(_dist(path[i - 1], path[i]) for i in range(1, len(path)))
    printed = sum(_dist(path[i - 1], path[i]) for i in range(1, len(path)) if not seg_travel[i])
    n_travel = sum(1 for t in seg_travel if t)
    n_dwells = sum(1 for p in ch_pause if p >= 1)
    deg_used = [d for d in degrees if d]
    status = (f"MODE: {mode}{'  +triangulated' if triangulate else ''}\n"
              f"{len(pts_in)} input points -> {len(bands)} Z bands -> {len(path)} path points\n"
              f"Pitch measured: {axis[0]:.2f} x {axis[1]:.2f} x {axis[2]:.2f} mm | "
              f"neighbours capped at {n_max} (actual {min(deg_used) if deg_used else 0}-"
              f"{max(degrees) if degrees else 0})\n"
              f"Path: {length:.1f} mm total, {printed:.1f} mm printed\n"
              f"Segments: {max(len(path) - 1 - n_travel, 0)} printed, {n_travel} travel\n"
              f"Dwells: {n_dwells} x {dwell:.0f} ms\n"
              f"COLLISIONS: " + ("none detected" if n_hits == 0 else
                                 f"{n_hits} sample(s), worst {worst:.1f} mm inside the envelope, "
                                 f"first at move {first}"))
    if n_multi_spike:
        status += (f"\n{n_multi_spike} anchor(s) carry more than one spike (diagonal spikes "
                   f"block other anchors); lower 'neighbors' for clean spikes.")
    result.update({"path": path, "flow": ch_flow, "speed": ch_speed,
                   "pause": ch_pause, "travel": ch_travel, "status": status,
                   "chords": n_chords, "hits": n_hits})
    return result


def lattice_toolpath(points, s, values=None, progress=None):
    """The Point Lattice as a Toolpath: core.lattice (0.21: the support
    graph, four modes, overhang classes), or with lat_classic the 2_4 port
    exactly as before (for comparison)."""
    if not s.get("lat_classic"):
        from . import lattice
        return lattice.build(points, s, values, progress)
    return classic_toolpath(points, s, values, progress)


def classic_toolpath(points, s, values=None, progress=None):
    """lattice_path as a Toolpath (speed multiplier x the strut speed).

    values: per-point attributes of the input points (lattice_path). The
    path's meta["source_index"] maps every path point to its input point
    (-1: none), so effects can read the points' attributes later."""
    profile, _ = parse_profile(s.get("nozzle_profile") or [])
    mode = s.get("wire_mode", "TRUSS")
    if mode in ("FLOORS", "PILLARS"):
        mode = "TRUSS"
    r = lattice_path(points, mode, s.get("neighbors", 6),
                     s.get("triangulate", False), profile, s.get("tol", 0.5),
                     s.get("dwell_ms", 800.0), s.get("clearance", 5.0),
                     1.0, 1.0, s.get("check", True), values=values, progress=progress)
    if not r["path"]:
        raise ValueError(r["status"] or "no path")
    tp = from_points(r["path"], flow=np.asarray(r["flow"]) * s.get("strut_flow", 1.0),
                     speed=np.asarray(r["speed"]) * s.get("speed_strut", 10.0),
                     pause=r["pause"], travel=r["travel"],
                     width=s.get("strand_width", s["line_width"]),
                     height=s.get("strand_width", s["line_width"]),
                     feature=F["STRUT"])
    tp.speed[tp.travel] = s["travel_speed"]
    # layer index from the Z bands, so the layer slider works. A pass prints
    # up into the next band (apexes), so a point gets the highest band
    # reached so far minus one: the index only ever goes up along the path.
    zs = tp.pos[:, 2]
    tol = max(float(s.get("tol", 0.5)), 1e-6)
    keys = np.round(zs / tol).astype(np.int64)
    uniq = np.unique(keys)
    band = np.searchsorted(uniq, keys).astype(np.int64)
    tp.layer = np.maximum(np.maximum.accumulate(band) - 1, 0).astype(np.int32)
    mv = (values or {}).get("material")
    if mv is not None:
        # the material of every path point: its input point's value (rounded),
        # lift / duplicate points keep the one before (0.15)
        mv = np.asarray(mv, float).reshape(-1)
        src = np.asarray(r["source"], np.int64)
        per = np.where(src >= 0, np.rint(mv[np.maximum(src, 0)]), -1).astype(np.int64)
        last = int(per[per >= 0][0]) if (per >= 0).any() else 0
        for i in range(len(per)):
            if per[i] < 0:
                per[i] = last
            last = per[i]
        tp.material = np.maximum(per, 0)
    used = sorted(k for k, v in (values or {}).items() if v is not None)
    status = r["status"]
    if used:
        status += "\nPoint attributes: " + ", ".join(used)
    tp.meta = {"mode": "LATTICE", "status": status, "warnings": r["notes"],
               "collisions": r["collisions"], "lattice_edges": len(r["lattice_edges"]),
               "source_index": np.asarray(r["source"], np.int64),
               "point_attributes": used}
    return tp


# --------------------------------------------------------------------------
# 2_3: rings + zig-zag struts
# --------------------------------------------------------------------------

def _wire_status(tp, s, head, tol=0.2):
    profile, measured = parse_profile(s.get("nozzle_profile") or [])
    lines = [head, f"Hot end: {'measured' if measured else 'DEFAULT GUESS - measure yours'}"]
    if s.get("check", True) and len(tp.pos) > 1:
        pts, worst, first, hits = check_collisions(tp.pos, tp.travel, profile, tol=tol)
        tp.meta["collisions"] = pts
        lines.append("COLLISIONS: none detected" if not hits else
                     f"COLLISIONS: {hits} sample(s), worst {worst:.1f} mm inside the envelope "
                     f"at move {first}")
    tp.meta["status"] = "\n".join(lines)


def base_heights(mesh, s):
    """The solid base under a ring print (wire_base layers, 0 = none): its
    last layer is the first ring height."""
    n = int(max(s.get("wire_base", 0), 0))
    lh = float(s.get("layer_height", 0.2))
    return [mesh.lo[2] + s["first_layer_height"] + i * lh for i in range(n)]


def ring_heights(mesh, s):
    H = max(float(s.get("wire_height", 5.0)), 0.3)
    base = base_heights(mesh, s)
    zs = [base[-1] if base else mesh.lo[2] + s["first_layer_height"]]
    while zs[-1] + H <= mesh.hi[2] + 1e-6:
        zs.append(zs[-1] + H)
    return zs


class DensityField:
    """Weights painted on the model (a vertex group, 0..1), read at points
    of a section: the section of every triangle at that height carries the
    weights of its corners (interpolated along the edges), the nearest
    section point gives the weight. Smooth across faces, works on low-poly
    meshes (a cylinder with vertices only at top and bottom)."""

    def __init__(self, verts, tris, weights):
        self.v = np.asarray(verts, float)
        self.t = np.asarray(tris, np.int64).reshape(-1, 3)
        self.w = np.clip(np.asarray(weights, float), 0.0, 1.0)
        self._cache = {}

    def section(self, z):
        key = round(float(z), 3)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        V, T, W = self.v, self.t, self.w
        P = np.zeros((0, 2))
        Q = np.zeros(0)
        if len(T):
            vz = V[:, 2]
            tz = vz[T]
            T = T[(tz.min(axis=1) <= z) & (tz.max(axis=1) > z)]
        if len(T):
            ends = []
            for i, k in ((0, 1), (1, 2), (2, 0)):
                a, c = T[:, i], T[:, k]
                za, zc = V[a, 2], V[c, 2]
                hit_e = (np.minimum(za, zc) <= z) & (np.maximum(za, zc) > z)
                u = np.where(hit_e, (z - za) / np.where(np.abs(zc - za) > 1e-12, zc - za, 1.0), 0.0)
                p = V[a, :2] + (V[c, :2] - V[a, :2]) * u[:, None]
                q = W[a] + (W[c] - W[a]) * u
                ends.append((hit_e, p, q))
            # the two crossing edges of each triangle: a segment, densified
            hits = np.column_stack([e[0] for e in ends])
            two = hits.sum(axis=1) >= 2
            first = np.argmax(hits, axis=1)
            last = 2 - np.argmax(hits[:, ::-1], axis=1)
            Ps = np.stack([e[1] for e in ends], axis=1)
            Qs = np.column_stack([e[2] for e in ends])
            r = np.arange(len(T))
            A, B = Ps[r, first][two], Ps[r, last][two]
            qa, qb = Qs[r, first][two], Qs[r, last][two]
            L = np.linalg.norm(B - A, axis=1)
            n = np.maximum(np.ceil(L / 0.5).astype(np.int64), 1) + 1
            seg = np.repeat(np.arange(len(A)), n)
            tt = (np.arange(int(n.sum())) - np.repeat(np.cumsum(n) - n, n)) / np.repeat(n - 1, n)
            P = A[seg] + (B[seg] - A[seg]) * tt[:, None]
            Q = qa[seg] + (qb[seg] - qa[seg]) * tt
        if len(self._cache) > 2000:
            self._cache.clear()
        self._cache[key] = (P, Q)
        return P, Q

    def at(self, xy, z):
        xy = np.asarray(xy, float).reshape(-1, 2)
        P, Q = self.section(z)
        out = np.zeros(len(xy))
        if len(P) == 0 or len(xy) == 0:
            return out
        j, _ = pg.nearest_by_key(P, np.zeros(len(P), np.int64), xy,
                                 np.zeros(len(xy), np.int64), radius=2.0)
        miss = j < 0
        if miss.any():
            j2, _ = pg.nearest_by_key(P, np.zeros(len(P), np.int64), xy[miss],
                                      np.zeros(int(miss.sum()), np.int64), radius=25.0)
            j[miss] = j2
        ok = j >= 0
        out[ok] = Q[j[ok]]
        return out


def rings_path(mesh, s, progress=None, blocked=None, resting=None, cut=None, density=None,
               solid=None):
    """Contour rings every wire_height mm, joined by struts in a pattern
    (Verticals, Zig-Zag, Twisted, Diamonds): a net on a grid around the
    surface (core/wiregrid.py), so the pattern runs on without a seam.

    strut_layout: SPACING (columns from Strut Spacing, halving / doubling
    with the circumference) or COUNT (strut_count columns all the way up;
    strut_tight: MERGE / SHORTER / KEEP where they get too close).

    density(xy (n,2), z) -> 0..1 (optional): Wire Density, denser where
    higher (halving cells, see wiregrid).

    blocked(xy, z, dz) -> bool (n,): where no apex/foot may stand (shell
    areas of a mixed print, clearance for a strut dz tall). resting(xy, z):
    where a ring lies on something else. cut(xy, z): where a RING must not
    go. solid(xy, z): where a ring is carried by something else at its
    height (a shell area's walls).
    """
    from . import wiregrid
    return wiregrid.grid_path(mesh, s, density, progress, blocked=blocked, cut=cut,
                              solid=solid, resting=resting)


def _emit_struts(b, pts, pauses, s, w):
    if not pts:
        return
    P = np.asarray(pts, float)
    prev_z = np.concatenate([[b.last[2] if b.last is not None else P[0, 2]], P[:-1, 2]])
    down = P[:, 2] < prev_z - 0.05
    up_v = float(s["speed_strut"])
    speed = np.where(down, float(s.get("speed_down") or up_v), up_v)
    b.run(P, F["STRUT"], speed=speed, width=w, height=w,
          pause=np.asarray(pauses, float), flow=s.get("strut_flow", 1.0), connect="print")


# --------------------------------------------------------------------------
# A mesh's own edges, printed bottom-up
# --------------------------------------------------------------------------

def edges_path(verts, edges, s, progress=None, skip_edge=None, band_of=None, stands=None):
    """Print the edges of a mesh as free-standing strands, bottom-up.

    A node is 'standing' once it is on the bed or reached by a printed edge.
    Only edges with a standing end are printed, from that end out (a strand
    always grows from something solid). Edges go in height bands
    (wire_height): every edge whose top is in the band is printed before
    the next band starts, the nozzle following one edge into the next where
    it can, jumping (lifted over everything printed) where it cannot.
    Upwards is always fine; an edge that has to be printed downwards into
    the air must be no steeper than the hot end allows (down_slope), else it
    waits for its lower end to be reached another way, and only at the end
    of the band is it printed anyway (and counted).

    skip_edge: optional bool (m,) of edges to leave out (shell areas).
    stands: optional bool (n,) of nodes that stand already (on a shell area).
    band_of: optional function z -> band index (to interleave with shells).
    """
    V = np.asarray(verts, float)
    E = np.asarray(edges, np.int64).reshape(-1, 2)
    if len(E) == 0:
        raise ValueError("The mesh has no edges to print as a lattice.")
    L = np.linalg.norm(V[E[:, 0]] - V[E[:, 1]], axis=1)
    keep = L > 1e-6
    if skip_edge is not None:
        keep &= ~np.asarray(skip_edge, bool)
    E = E[keep]
    if len(E) == 0:
        raise ValueError("No edges left to print.")
    H = max(float(s.get("wire_height", 5.0)), 0.5)
    profile, _ = parse_profile(s.get("nozzle_profile") or [])
    slope = down_slope(profile)
    w = float(s.get("strand_width", s["line_width"]))
    dwell = float(s.get("dwell_ms", 600.0))
    foot_dwell = float(s.get("foot_dwell_ms", 0.0))
    knot = max(float(s.get("apex_knot", 0.0)), 0.0)
    speed_down = float(s.get("speed_down") or s["speed_strut"])
    zmin = float(V[:, 2].min())
    bed_tol = max(float(s.get("first_layer_height", 0.2)), 0.3)
    standing = V[:, 2] <= zmin + bed_tol
    if stands is not None:
        standing |= np.asarray(stands, bool)
    top = np.maximum(V[E[:, 0], 2], V[E[:, 1], 2])
    band = (np.floor((top - zmin) / H).astype(np.int64) if band_of is None
            else np.array([band_of(z) for z in top], np.int64))
    m = len(E)
    left = np.ones(m, bool)
    inc = [[] for _ in range(len(V))]
    for ei, (a, c) in enumerate(E.tolist()):
        inc[a].append(ei)
        inc[c].append(ei)
    b = Builder({"width": w, "height": w, "speed": s["speed_strut"],
                 "travel_speed": s["travel_speed"], "zhop": max(s.get("zhop", 0.0), 0.4),
                 "hop_min": s.get("hop_min", 0.5)})
    zmax_done = zmin
    forced = 0
    cur = None              # the node the nozzle stands on
    fresh = ~standing       # nodes not yet reached (a dwell when first reached from below)

    def printable(ei, frm):
        to = E[ei, 1] if E[ei, 0] == frm else E[ei, 0]
        dz = V[to, 2] - V[frm, 2]
        if dz >= -1e-6 or standing[to]:
            return True
        flat = float(np.hypot(*(V[to, :2] - V[frm, :2])))
        return flat >= slope * (-dz)

    n_bands = int(band.max()) + 1
    for bi in range(n_bands):
        if progress:
            progress(bi / max(n_bands, 1), "Lattice")
        b.layer = bi
        deferred_force = False
        while True:
            in_band = left & (band <= bi)
            if not in_band.any():
                break
            sa = standing[E[:, 0]]
            sc = standing[E[:, 1]]
            cand = in_band & (sa | sc)
            if not cand.any():
                break
            ei = None
            if cur is not None:
                # continue from where the nozzle stands
                opts = [e for e in inc[cur] if cand[e] and printable(e, cur)]
                if opts:
                    ei = min(opts, key=lambda e: (band[e], top[e]))
                    frm = cur
            if ei is None:
                ci = np.nonzero(cand)[0]
                frm_all = np.where(sa[ci] & (~sc[ci] | (V[E[ci, 0], 2] <= V[E[ci, 1], 2])),
                                   E[ci, 0], E[ci, 1])
                ok = np.array([printable(e, f) for e, f in zip(ci.tolist(), frm_all.tolist())]) \
                    if len(ci) < 4000 else np.ones(len(ci), bool)
                if not ok.any():
                    if deferred_force:
                        ok[:] = True
                    else:
                        deferred_force = True
                        continue
                ci, frm_all = ci[ok], frm_all[ok]
                here = b.last if b.last is not None else V[frm_all[0]]
                d = np.linalg.norm(V[frm_all] - here, axis=1) + (top[ci] - zmin) * 0.05
                k = int(np.argmin(d))
                ei, frm = int(ci[k]), int(frm_all[k])
                if not printable(ei, frm):
                    forced += 1
                p = V[frm]
                b.travel_to(p, hop=max(b.d["zhop"], zmax_done + b.d["zhop"] - max(p[2], b.last[2]
                                                                                    if b.last is not None else p[2])))
            deferred_force = False
            to = E[ei, 1] if E[ei, 0] == frm else E[ei, 0]
            dz = V[to, 2] - V[frm, 2]
            flat = abs(dz) < 0.2 * np.hypot(*(V[to, :2] - V[frm, :2])) + 1e-6
            first = V[frm, 2] <= zmin + bed_tol and V[to, 2] <= zmin + bed_tol
            apex = dz > 0.3 and fresh[to]
            pause = dwell if apex else (foot_dwell if dz < -0.3 else 0.0)
            sp = s["speed_first"] if first else (
                s["speed_ring"] if flat else (speed_down if dz < -0.05 else s["speed_strut"]))
            b.run(V[to][None, :], F["RING"] if flat else F["STRUT"],
                  speed=sp,
                  width=s["line_width"] if first else w,
                  height=s["first_layer_height"] if first else w,
                  pause=np.array([pause]), flow=s.get("ring_flow" if flat else "strut_flow", 1.0),
                  connect="print")
            if apex and knot > 0:
                # out along the edge's direction and back: a knot on the node
                d2 = V[to, :2] - V[frm, :2]
                n2 = float(np.hypot(*d2))
                d2 = d2 / n2 if n2 > 1e-6 else np.array([1.0, 0.0])
                kp = np.array([V[to, 0] + d2[0] * knot, V[to, 1] + d2[1] * knot, V[to, 2]])
                b.run(np.vstack([kp, V[to]]), F["STRUT"], speed=s["speed_strut"], width=w,
                      height=w, flow=s.get("strut_flow", 1.0), connect="print")
            left[ei] = False
            standing[to] = True
            fresh[to] = False
            zmax_done = max(zmax_done, V[to, 2], V[frm, 2])
            cur = int(to)
    tp = b.build({"mode": "WIRE_LATTICE", "warnings": []})
    if left.any():
        tp.meta["warnings"].append(f"{int(left.sum())} edge(s) could not be reached from the "
                                   f"bed (a part that floats): left out")
    if forced:
        tp.meta["warnings"].append(f"{forced} edge(s) had to be printed downwards more steeply "
                                   f"than the hot end clears")
    _wire_status(tp, s, f"{len(E):,} edges in {n_bands} bands of {H:.1f} mm, "
                        f"{int((~left).sum()):,} printed")
    return tp
