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
    """Sparse XY grid of the highest printed material, queried against a CONE:
    material dz above the tip collides only if closer than the hot end's
    radius at that height."""

    def __init__(self, cell, profile):
        self.cell = max(float(cell), 0.5)
        self.g = {}
        self.profile = profile
        self.max_r = max(r for _, r in profile)
        n = int(math.ceil(self.max_r / self.cell))
        offs = []
        for dx in range(-n, n + 1):
            for dy in range(-n, n + 1):
                d = math.sqrt(dx * dx + dy * dy) * self.cell
                if d <= self.max_r + self.cell:
                    offs.append((d, dx, dy))
        offs.sort()
        self.offsets = offs

    def _key(self, x, y):
        return (int(math.floor(x / self.cell)), int(math.floor(y / self.cell)))

    def add(self, a, b):
        d = _dist(a, b)
        n = max(2, int(d / self.cell) + 2)
        for i in range(n + 1):
            t = i / float(n)
            k = self._key(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            z = a[2] + (b[2] - a[2]) * t
            if self.g.get(k, -1e9) < z:
                self.g[k] = z

    def strike(self, x, y, z, tol=0.2):
        cx, cy = self._key(x, y)
        worst = None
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
        n = max(2, int(d / self.cell) + 2)
        out = []
        for i in range(n + 1):
            t = i / float(n)
            x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            z = a[2] + (b[2] - a[2]) * t
            pen = self.strike(x, y, z, tol)
            if pen is not None:
                out.append(((x, y, z), pen))
        return out


def check_collisions(pos, seg_travel, profile=None, limit=2000, tol=0.2):
    """Run the cone check along a path. pos (N,3), seg_travel (N,) per segment.
    Returns (points, worst_penetration, first_index, hit_count).

    A segment is checked against everything printed before it EXCEPT the
    segment just before it: that strand is still attached to the nozzle tip
    (at the shared point the tip's own radius always 'overlaps' it).
    tol: material up to this far above the tip is not a collision (the
    nozzle presses onto it: a ring on sag-compensated apexes)."""
    profile = profile or DEFAULT_PROFILE
    hmap = HeightMap(max(max(r for _, r in profile) / 6.0, 1.0), profile)
    pts = []
    worst = None
    n_hits = 0
    P = [tuple(map(float, p)) for p in pos]
    pending = None
    for i in range(1, len(P)):
        a, b = P[i - 1], P[i]
        for (pt, pen) in hmap.hits(a, b, tol):
            n_hits += 1
            if len(pts) < limit:
                pts.append(pt)
            if worst is None or pen > worst[0]:
                worst = (pen, i)
        if pending is not None:
            hmap.add(*pending)
            pending = None
        if not seg_travel[i]:
            pending = (a, b)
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


def lattice_path(points, mode="TRUSS", neighbors=6, triangulate=False,
                 profile=None, tol=0.5, dwell=800.0, clearance=5.0,
                 flow=1.0, speed=1.0, check=True):
    """Port of the 2_4 component. points: iterable of (x,y,z).

    Returns a dict with the polyline and its four index-aligned channels
    (flow, speed MULTIPLIERS, pause ms, travel FLAGS under rule (b)), plus the
    lattice edges, collision points and the status text.
    """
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

    seg_travel = [False] * len(path)
    for i in range(1, len(path)):
        seg_travel[i] = bool(ch_travel[i - 1]) and bool(ch_travel[i])
    n_hits, worst, first = 0, 0.0, -1
    if check and len(path) > 1:
        cpts, worst, first, n_hits = check_collisions(path, seg_travel, profile)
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


def lattice_toolpath(points, s):
    """lattice_path as a Toolpath (speed multiplier x the strut speed)."""
    profile, _ = parse_profile(s.get("nozzle_profile") or [])
    r = lattice_path(points, s.get("wire_mode", "TRUSS"), s.get("neighbors", 6),
                     s.get("triangulate", False), profile, s.get("tol", 0.5),
                     s.get("dwell_ms", 800.0), s.get("clearance", 5.0),
                     1.0, 1.0, s.get("check", True))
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
    tp.meta = {"mode": "LATTICE", "status": r["status"], "warnings": r["notes"],
               "collisions": r["collisions"], "lattice_edges": len(r["lattice_edges"])}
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


def rings_path(mesh, s, progress=None, blocked=None, resting=None, cut=None):
    """Contour rings every wire_height mm, joined by zig-zag struts.

    Every island and every hole of a section is a ring. Between two ring
    heights each upper ring gets apexes along it; each apex stands on the
    nearest point of a ring below (its foot). The zig-zag climbs from a
    foot to its apex (dwell while the strand freezes) and comes down to the
    next foot: apexes are spaced so that this downward strand is no steeper
    than the hot end's flank (down_slope), else the nozzle would hit the
    strand it just printed. The zig-zag ends going UP, at its last apex, and
    the upper ring is printed from there, lying on the apexes. A ring with
    nothing below to stand on is left out (it would hang in the air).

    blocked(xy (n,2), z) -> bool (n,): where the wire must not go (shell
    areas of a mixed print); rings are cut there, no apex stands there.
    resting(xy, z) -> bool (n,): where a ring lies on something else (the
    top of a shell area): such a ring needs no struts.
    cut(xy, z) -> bool (n,): where a RING must not go (the shell area
    itself; a ring may touch it, a strut keeps the clearance). Default:
    blocked.
    """
    from . import slicer  # noqa: F401  (mesh is a slicer.TriMesh)
    H = max(float(s.get("wire_height", 5.0)), 0.3)
    profile, _ = parse_profile(s.get("nozzle_profile") or [])
    slope = down_slope(profile)
    cap = int(max(s.get("wire_segments", 48), 3))
    w = float(s.get("strand_width", s["line_width"]))
    dwell = float(s.get("dwell_ms", 600.0))
    foot_dwell = float(s.get("foot_dwell_ms", 0.0))
    sag = max(float(s.get("apex_sag", 0.0)), 0.0)
    knot = max(float(s.get("apex_knot", 0.0)), 0.0)
    twist = float(s.get("strut_twist", 0.0))
    twist_alt = bool(s.get("twist_alternate", False))
    # the pattern (older settings: a twist, alternating or not)
    pattern = s.get("wire_pattern") or ("DIAMOND" if (twist and twist_alt) else
                                        "TWISTED" if twist else "VERTICAL")
    stagger = s.get("wire_stagger")         # None: apexes start next to the nozzle
    min_sp = max(float(s.get("strut_spacing", 0.0)), 0.0)
    reach = max(H * 2.5, 3.0) + abs(twist)   # the furthest a strut may lean
    zs = ring_heights(mesh, s)
    base_zs = base_heights(mesh, s)
    levels = []
    for k, z in enumerate(zs):
        if progress:
            progress(0.5 * k / max(len(zs), 1), "Rings")
        zc = min(max(z - 0.05, mesh.lo[2] + 1e-4), mesh.hi[2] - 1e-4)
        loops, _ = mesh.slice_closed(zc, float(s.get("close_gaps", 2.0)))
        rings = []
        for o, hs in pg.nest(loops):
            for lp in [o] + list(hs):
                if abs(pg.signed_area(lp)) < (2 * w) ** 2:
                    continue
                rings.append(pg.resample(lp, max(min(1.0, H / 4), 0.3), corner_deg=30.0))
        levels.append((z, rings))
    if sum(1 for _, r in levels if r) < 2:
        raise ValueError("Wire Rings needs at least two ring heights: lower the ring height.")
    b = Builder({"width": w, "height": w, "speed": s["speed_ring"],
                 "travel_speed": s["travel_speed"], "zhop": max(s.get("zhop", 0.0), 0.4),
                 "hop_min": s.get("hop_min", 2.0)})
    printed = []            # per level: list of ring point arrays actually printed
    skipped = 0
    gaps = 0
    top_z = [mesh.lo[2]]

    def print_ring(ring, z, k, start_xy=None):
        """A ring at z (cut where blocked), starting nearest start_xy."""
        r = ring
        if start_xy is not None:
            r = pg.roll_to(r, pg.nearest_on_loop(r, start_xy))
        stop = cut if cut is not None else blocked
        keep = np.ones(len(r), bool) if stop is None else ~stop(r, z)
        if not keep.any():
            return None
        first = k == 0
        sp = s["speed_first"] if first else s["speed_ring"]
        width = s["line_width"] if first else w
        hh = s["first_layer_height"] if first else w
        nrm = np.column_stack([pg.right_normals(r), np.zeros(len(r))])
        if keep.all():
            near = (start_xy is not None and b.last is not None
                    and abs(b.last[2] - z) < 1e-6 and np.hypot(*(b.last[:2] - r[0])) < 2.0)
            b.run(np.column_stack([r, np.full(len(r), z)]), F["RING"], speed=sp, width=width,
                  height=hh, normals=nrm, closed=True, flow=s.get("ring_flow", 1.0),
                  connect="print" if near else "travel")
        else:
            # open arcs between the blocked parts (rolled so an arc does not wrap)
            i0 = int(np.argmin(keep))
            r2, k2, n2 = np.roll(r, -i0, axis=0), np.roll(keep, -i0), np.roll(nrm, -i0, axis=0)
            d = np.diff(np.concatenate([[0], k2.astype(np.int8), [0]]))
            for a, e in zip(np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]):
                if e - a >= 2:
                    b.run(np.column_stack([r2[a:e], np.full(e - a, z)]), F["RING"], speed=sp,
                          width=width, height=hh, normals=n2[a:e], flow=s.get("ring_flow", 1.0))
        top_z[0] = max(top_z[0], z)
        return r[keep]

    # the solid base: perimeter + lines on every base layer (the last base
    # layer's perimeter is ring level 0)
    off = max(len(base_zs) - 1, 0)
    for bi, zb in enumerate(base_zs):
        b.layer = bi
        first = bi == 0
        hh = s["first_layer_height"] if first else float(s.get("layer_height", 0.2))
        lw = float(s["line_width"])
        zc = min(max(zb - 0.05, mesh.lo[2] + 1e-4), mesh.hi[2] - 1e-4)
        loops, _ = mesh.slice_closed(zc, float(s.get("close_gaps", 2.0)))
        loops = [lp for lp in loops if abs(pg.signed_area(lp)) >= (2 * lw) ** 2]
        if bi < len(base_zs) - 1:
            for lp in loops:
                b.run(np.column_stack([lp, np.full(len(lp), zb)]), F["OUTER"],
                      speed=s["speed_first"] if first else s["speed_ring"],
                      width=lw, height=hh, closed=True)
        inner = []
        for o, hs in pg.nest(loops):
            inner += pg.offset_island(o, list(hs), lw * 0.9)
        angle = 45.0 + (90.0 if bi % 2 else 0.0)
        segs = [np.vstack([a, c]) for row in pg.scanlines(inner, angle, lw) for a, c in row]
        from .slicer import zigzag_chains
        for chain in zigzag_chains(segs, angle, lw):
            P = np.vstack(chain)
            b.run(np.column_stack([P, np.full(len(P), zb)]), F["BOTTOM"],
                  speed=s["speed_first"] if first else s["speed_ring"], width=lw, height=hh)
        top_z[0] = max(top_z[0], zb)

    # level 0 sits on the bed (or tops the base)
    z0, rings0 = levels[0]
    b.layer = off
    done0 = []
    for ring in rings0:
        got = print_ring(ring, z0, 0 if len(base_zs) <= 1 else 1,
                         b.last[:2] if b.last is not None else None)
        if got is not None:
            done0.append(got)
    printed.append(done0)
    for k in range(1, len(levels)):
        if progress:
            progress(0.5 + 0.5 * k / len(levels), "Struts")
        z1, rings = levels[k]
        z = levels[k - 1][0]
        below = printed[-1]
        b.layer = off + k
        tw = {"TWISTED": twist, "DIAMOND": abs(twist) * (-1.0 if k % 2 == 0 else 1.0)}.get(pattern, 0.0)
        done = []
        B = np.vstack(below) if below else np.zeros((0, 2))
        for ring in _nearest_first(rings, b.last):
            if resting is not None:
                rest = resting(ring, z1)
                if rest.mean() > 0.5:
                    # it lies on a shell area's top: no struts needed
                    got = print_ring(ring, z1, k, b.last[:2] if b.last is not None else None)
                    if got is not None:
                        done.append(got)
                    continue
            if len(B) == 0:
                skipped += 1
                continue
            # apexes along the ring, spaced for a printable downward strand
            per = pg.perimeter(ring)
            # (a lean back and a knot both shorten the downward strand;
            # a symmetric zig-zag leans each strand by half a pitch)
            down = slope * (z1 - z + sag) * 1.05
            need = {"ZIGZAG": 2.0 * (down + knot), "DIAMOND": down + abs(twist) + knot,
                    "TWISTED": down + max(twist, 0.0) + knot}.get(pattern, down + knot)
            pitch = max(need, per / cap, 2.0 * w, min_sp)
            n_ap = max(int(per // pitch), 3)
            if stagger is None:
                ap = pg.resample_count(ring, n_ap)
            else:
                # fixed places: from the ring's +X end, shifted by 'stagger'
                # of a pitch at every height (0 = columns, 0.5 = brick-like)
                r0 = pg.roll_to(ring, int(np.argmax(ring[:, 0])))
                off = (float(stagger) * k) % 1.0
                ap = _at_arclength(r0, (off + np.arange(n_ap)) * per / n_ap)
            if pattern == "ZIGZAG":
                tw = 0.5 * per / n_ap
            if b.last is not None:
                ap = pg.roll_to(ap, pg.nearest_on_loop(ap, b.last[:2]))
            tan = np.roll(ap, -1, axis=0) - np.roll(ap, 1, axis=0)
            tan /= np.maximum(np.linalg.norm(tan, axis=1), 1e-9)[:, None]
            ok = np.ones(n_ap, bool) if blocked is None else ~blocked(ap, z1)
            j, dist = pg.nearest_by_key(B, np.zeros(len(B), np.int64), ap - tan * tw,
                                        np.zeros(n_ap, np.int64), radius=reach)
            ok &= j >= 0
            if blocked is not None and ok.any():
                ok[ok] &= ~blocked(B[j[ok]], z)
            if ok.sum() < 3:
                skipped += 1
                continue
            feet = B[np.maximum(j, 0)]
            # the zig-zag: foot -> apex (dwell) -> next foot -> ... ending UP
            idx = np.nonzero(ok)[0]
            pts, pauses = [], []
            last_i = None
            for i in idx:
                if last_i is not None and i != last_i + 1:
                    gaps += 1
                    _emit_struts(b, pts, pauses, s, w)
                    pts, pauses = [], []
                if not pts:
                    b.travel_to(np.array([feet[i, 0], feet[i, 1], z]),
                                hop=max(b.d["zhop"], top_z[0] + b.d["zhop"] - z))
                else:
                    pts.append([feet[i, 0], feet[i, 1], z])
                    pauses.append(foot_dwell)
                pts.append([ap[i, 0], ap[i, 1], z1 + sag])
                pauses.append(dwell)
                if knot > 0:
                    # a short flick along the ring: the strand hooks onto it
                    kp = ap[i] + tan[i] * knot
                    pts.append([kp[0], kp[1], z1 + sag])
                    pauses.append(0.0)
                last_i = i
            _emit_struts(b, pts, pauses, s, w)
            top_z[0] = max(top_z[0], z1 + sag)
            got = print_ring(ring, z1, k, b.last[:2])
            if got is not None:
                done.append(got)
        printed.append(done)
    tp = b.build({"mode": "WIRE_RINGS", "warnings": [],
                  "layer_z": list(base_zs[:-1]) + [z for z, _ in levels]})
    if skipped:
        tp.meta["warnings"].append(f"{skipped} ring(s) have nothing below them to stand on "
                                   f"(an island starting in mid-air): left out")
    if gaps:
        tp.meta["warnings"].append(f"{gaps} gap(s) in a zig-zag where no ring below was near "
                                   f"enough: the ring above bridges them")
    n_r = sum(len(p) for p in printed)
    _wire_status(tp, s, f"{n_r} rings on {len(levels)} heights, struts {H:.1f} mm tall, "
                        f"apexes at least {slope * H * 1.05:.1f} mm apart", tol=0.2 + sag)
    return tp


def _at_arclength(loop, d):
    """Points at arc lengths d along a closed loop (from its first point)."""
    P = np.vstack([loop, loop[:1]])
    seg = np.linalg.norm(np.diff(P, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    d = np.asarray(d, float) % max(cum[-1], 1e-12)
    i = np.clip(np.searchsorted(cum, d, side="right") - 1, 0, len(seg) - 1)
    t = (d - cum[i]) / np.maximum(seg[i], 1e-12)
    return P[i] + (P[i + 1] - P[i]) * t[:, None]


def _nearest_first(rings, last):
    out, todo = [], list(range(len(rings)))
    cur = None if last is None else last[:2]
    while todo:
        if cur is None:
            i = todo[0]
        else:
            i = min(todo, key=lambda q: float(((rings[q] - cur) ** 2).sum(axis=1).min()))
        todo.remove(i)
        out.append(rings[i])
        cur = rings[i][0]
    return out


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
