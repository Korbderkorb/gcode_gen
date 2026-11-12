"""Wireframe / spatial printing paths.

Two generators, both from the Grasshopper toolkit:

* ``lattice_path`` -- a port of ``Pointcloud_Path_Generator.py`` (2_4): a 3D
  array of points becomes one continuous polyline, motif TRUSS / ZIGZAG /
  SPIKE / SPIKE_RETRACE / LATTICE, optional triangulation, with the
  nozzle-cone collision check. The logic, the order of passes and the
  rule-(b) travel flags are kept exactly; only Rhino types became tuples.

* ``rings_path`` -- the 2_3 wireframe: horizontal contour RINGS every few
  millimetres, joined by a zig-zag of free-standing STRUTS with a dwell at
  each apex (WirePrint style).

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


def check_collisions(pos, seg_travel, profile=None, limit=2000):
    """Run the cone check along a path. pos (N,3), seg_travel (N,) per segment.
    Returns (points, worst_penetration, first_index, hit_count)."""
    profile = profile or DEFAULT_PROFILE
    hmap = HeightMap(max(max(r for _, r in profile) / 6.0, 1.0), profile)
    pts = []
    worst = None
    n_hits = 0
    P = [tuple(map(float, p)) for p in pos]
    for i in range(1, len(P)):
        a, b = P[i - 1], P[i]
        for (pt, pen) in hmap.hits(a, b):
            n_hits += 1
            if len(pts) < limit:
                pts.append(pt)
            if worst is None or pen > worst[0]:
                worst = (pen, i)
        if not seg_travel[i]:
            hmap.add(a, b)
    return pts, (worst[0] if worst else 0.0), (worst[1] if worst else -1), n_hits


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
    # layer index from the Z bands, so the layer slider works
    zs = tp.pos[:, 2]
    tol = max(float(s.get("tol", 0.5)), 1e-6)
    keys = np.round(zs / tol).astype(np.int64)
    uniq = np.unique(keys)
    tp.layer = np.searchsorted(uniq, keys).astype(np.int32)
    tp.meta = {"mode": "LATTICE", "status": r["status"], "warnings": r["notes"],
               "collisions": r["collisions"], "lattice_edges": len(r["lattice_edges"])}
    return tp


# --------------------------------------------------------------------------
# 2_3: rings + zig-zag struts
# --------------------------------------------------------------------------

def rings_path(mesh, s, progress=None):
    """Contour rings every wire_height mm, joined by zig-zag struts.

    Ring k is printed flat; then the struts climb from ring k to the next
    ring's height and back down, one triangle per ring segment, with a dwell at
    every apex while the strand freezes; then ring k+1 is laid ON the apexes.
    While a zig-zag is printed nothing above the nozzle exists yet, so the
    order itself is collision-safe (the cone check still runs).
    """
    from . import slicer
    H = float(s.get("wire_height", 5.0))
    n = int(max(s.get("wire_segments", 48), 3))
    z_first = mesh.lo[2] + s["first_layer_height"]
    zs = [z_first]
    while zs[-1] + H <= mesh.hi[2] + 1e-6:
        zs.append(zs[-1] + H)
    rings = []
    ref = s.get("seam_point")
    for k, z in enumerate(zs):
        if progress:
            progress(k / max(len(zs), 1), "Rings")
        zc = min(max(z - 0.05, mesh.lo[2] + 1e-4), mesh.hi[2] - 1e-4)
        loops, _ = mesh.slice(zc)
        isl = pg.nest(loops)
        if not isl:
            continue
        outer = isl[0][0]
        if s.get("reorder", False):
            c = outer.mean(axis=0)
            ang = np.arctan2(outer[:, 1] - c[1], outer[:, 0] - c[0])
            outer = outer[np.argsort(ang)]
        ring = pg.resample_count(outer, n)
        i0 = pg.seam_index(ring, "NEAREST" if ref is not None else "REAR", ref)
        ring = pg.roll_to(ring, i0)
        ref = ring[0]
        rings.append((z, ring))
    if len(rings) < 2:
        raise ValueError("Wire Rings needs at least two rings: lower the ring height.")
    w = s.get("strand_width", s["line_width"])
    b = Builder({"width": w, "height": w, "speed": s["speed_ring"],
                 "travel_speed": s["travel_speed"], "zhop": s.get("zhop", 0.0)})
    dwell = float(s.get("dwell_ms", 600.0))
    for k, (z, ring) in enumerate(rings):
        b.layer = k
        r3 = np.column_stack([ring, np.full(n, z)])
        nrm = np.column_stack([pg.right_normals(ring), np.zeros(n)])
        hh = s["first_layer_height"] if k == 0 else w
        b.run(r3, F["RING"], speed=s["speed_first"] if k == 0 else s["speed_ring"],
              width=s["line_width"] if k == 0 else w, height=hh, normals=nrm,
              closed=True, flow=s.get("ring_flow", 1.0),
              connect="travel" if k == 0 else "print")
        if k + 1 >= len(rings):
            break
        z1, up = rings[k + 1]
        # apex j sits half a segment along the NEXT ring
        mid = (np.vstack([up[1:], up[:1]]) + up) * 0.5
        pts, pauses, nr = [], [], []
        upn = np.column_stack([pg.right_normals(up), np.zeros(n)])
        for j in range(n):
            pts.append([mid[j, 0], mid[j, 1], z1])
            pauses.append(dwell)
            nr.append(upn[j])
            jj = (j + 1) % n
            pts.append([ring[jj, 0], ring[jj, 1], z])
            pauses.append(0.0)
            nr.append(nrm[jj])
        b.run(np.asarray(pts), F["STRUT"], speed=s["speed_strut"], width=w, height=w,
              normals=np.asarray(nr), pause=np.asarray(pauses),
              flow=s.get("strut_flow", 1.0), connect="print")
        # climb to the next ring's start: a vertical strut
        b.run(np.array([[up[0, 0], up[0, 1], z1]]), F["STRUT"], speed=s["speed_strut"],
              width=w, height=w, normals=upn[:1], pause=np.array([dwell]),
              flow=s.get("strut_flow", 1.0), connect="print")
    tp = b.build({"mode": "WIRE_RINGS", "layer_z": [z for z, _ in rings], "warnings": []})
    if s.get("check", True) and len(tp.pos) > 1:
        profile, measured = parse_profile(s.get("nozzle_profile") or [])
        pts, worst, first, hits = check_collisions(tp.pos, tp.travel, profile)
        tp.meta["collisions"] = pts
        tp.meta["status"] = (f"{len(rings)} rings x {n} segments, struts {H:.1f} mm tall\n"
                             f"Hot end: {'measured' if measured else 'DEFAULT GUESS - measure yours'}\n"
                             + ("COLLISIONS: none detected" if not hits else
                                f"COLLISIONS: {hits} sample(s), worst {worst:.1f} mm inside the "
                                f"envelope at move {first}: fewer segments or lower rings"))
    return tp
