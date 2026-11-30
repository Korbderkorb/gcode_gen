"""Point Lattice (0.21): a point cloud printed as a lattice, bottom-up, with
every line held by what is already printed (or knowingly not).

The lattice graph is the same as in the 2_4 port (core.wireframe): points
grouped into height bands by the tolerance, every point joined to its
nearest neighbours. What is new is HOW it is printed.

Modes (which lines, in which order, band by band from the bottom):

  TRUSS    the 2_4 motif: in every band a serpentine through the points, a
           V up to a point of the band above and down to the next point;
           a horizontal line where no point above is in reach (+ the
           band's horizontal net with Triangulate)
  LATTICE  every line between neighbours, the lowest first (a greedy walk)
  FLOORS   per band: the horizontal net first, then every strut up from it
           (chained as V's: up to a point above, down to the next foot)
  PILLARS  per band: the horizontal lines between the pillar tops, then
           the (near) vertical struts, then the diagonal braces

Support. A point is HELD (level 0) when it lies on the bed or a strut that
rises steeper than min_angle reaches it from a held point. A line that only
one held end carries (a cantilever) holds its free end at level + 1, and
levels up to max_chain may carry further lines: small overhangs print, a
whole unsupported area cannot creep out sideways step by step. A strut up
from a partly held point holds its top one level better, so an overhang
can grow by max_chain points per band (an overhang angle), no further.

Line classes (each with its own speed / flow / sag / dwell / fan):

  STRUT       up from a held point, steeper than min_angle
  DOWN        down from a point onto a held point (the V's second leg)
  BRIDGE      flat or shallow, both ends held, at most max_bridge long
  CANTILEVER  one end held, at most max_cantilever long
  BRACE       a support strut the slicer added (from a held point below
              within support_angle of vertical, or a column from the bed)
  BED         a flat line on the bed
  HANG        unsupported, printed anyway (Unsupported: Print Anyway)

Unsupported lines: SUPPORT adds braces until they are held (else skips
them), SKIP leaves them out, ANYWAY prints them (HANG). Skipped lines are
returned for the preview.

Which lines (0.24). The neighbour graph is cleaned before printing:
  * no line across more than one band (many Neighbours joined points two
    or three levels apart: long lines through the lattice)
  * no line that passes a point it does not end at (a skip connection)
  * no two non-horizontal lines that cross or nearly touch away from a
    shared point (a vertical face with both diagonals: the second one cuts
    through the first). One of each pair stays: verticals first, then the
    diagonal the pattern wants (Alternating: rising one way, then the
    other, cell by cell; Same Direction: always the same way), then the
    steeper. Crossings in a horizontal plane stay (they print flat).

How a line may be printed (0.24):
  * DOWN lines are sloped, never vertical: at most Max Down Angle from
    horizontal, and clear of the hot end along their whole length (the
    strand just printed trails up behind the nozzle; its flank must pass
    it); and they lead AWAY from the strut the nozzle just came up (going
    back under it pushes it down). A line that may not go down is printed
    upward from its other end.
  * Truss: up a vertical (or the steepest) strut, then down a diagonal to
    the next point of the row.

The hot end against what is printed (0.25, from the second print: the
nozzle pressed struts down, the red collision marks). Before a line is
printed its whole path is checked: the hot-end shape (Hot End table) swept
along it against every strand printed so far. A strand rising from the
line's own start or end point counts with the hot end's flank only (a
strand leaving the node at the nozzle's slope is fine, a vertical one
standing on it is not). A line that would push the hot end more than Max
Hot-End Contact into a strand, or cross a printed (non-flat) line, is not
printed that way: the walk takes another line or the other direction; a
line no order can print is left out (counted, red in the preview).

Truss (0.25) is the zig-zag: along each row, up the vertical at a point,
down the diagonal to the next point's foot, up its vertical, ... (rows
along X and Y in turn, band by band); a point above that no vertical
reaches gets the steepest strut. Struts everywhere, diagonals where the
order allows.

Values per point (0.22, build(values=...)): a LINE takes the value of the
point it ends at, or, where that point has none (NaN), of the point it
starts from; neither: the settings. So a part of the cloud (a test piece's
span) can carry its own values while the points around it (its towers)
carry NaN and print as set.

  flow       x the class's flow
  speed      x the class's speed          speed_mms  the speed in mm/s
  sag        sag compensation in mm at the line's end (a strut's apex, a
             cantilever's free end, a bridge's middle), replacing the
             class's own (bridges / cantilevers: mm per 10 mm)
  fan        the part-cooling fan 0..1 for the line (tp.fan)
  pause      ms dwell where a line arrives at the point (at least the
             class's dwell; -1 = wait for confirmation)
  dwell      ms dwell where the line arrives, REPLACING the class's (0.26:
             the catalogue tests shorter and longer apex dwells)
  material   index into the print's materials

No bpy in here.
"""

import math

import numpy as np

from . import wireframe as wf
from .toolpath import F, Toolpath

MODES = ("TRUSS", "LATTICE", "FLOORS", "PILLARS")
# 2_4 motifs that were removed in 0.21 -> what replaces them
LEGACY = {"ZIGZAG": "TRUSS", "SPIKE": "TRUSS", "SPIKE_RETRACE": "TRUSS"}

STRUT, DOWN, BRIDGE, CANT, BRACE, BED, HANG = range(7)
# the values a point may carry (build(values=...), 0.22)
VALUE_KEYS = ("flow", "speed", "speed_mms", "sag", "fan", "pause", "material", "dwell")
CLASS_NAMES = ("Strut", "Down strut", "Bridge", "Cantilever", "Support strut", "Bed line",
               "Unsupported (printed anyway)")
CLASS_FEATURE = {STRUT: "STRUT", DOWN: "STRUT", BRIDGE: "BRIDGE", CANT: "CANTILEVER",
                 BRACE: "BRACE", BED: "RING", HANG: "CANTILEVER"}
INF = 1 << 30


def options(s):
    """The lattice settings with their defaults (also for the sketch)."""
    knot = max(float(s.get("apex_knot", 0.0)), 0.0)
    return {
        "mode": LEGACY.get(str(s.get("wire_mode", "TRUSS")).upper(),
                           str(s.get("wire_mode", "TRUSS")).upper()),
        "neighbors": int(min(max(int(s.get("neighbors", 6)), 1), 26)),
        "triangulate": bool(s.get("triangulate", True)),
        "tol": max(float(s.get("tol", 0.5)), 1e-6),
        "clearance": max(float(s.get("clearance", 5.0)), 0.0),
        "dwell": max(float(s.get("dwell_ms", 600.0)), 0.0),
        "foot_dwell": max(float(s.get("foot_dwell_ms", 0.0)), 0.0),
        "knot": knot,
        "foot_knot": knot if s.get("knot_sync") else max(float(s.get("foot_knot", 0.0)), 0.0),
        "sag": max(float(s.get("apex_sag", 0.0)), 0.0),
        "min_angle": float(np.clip(s.get("lat_min_angle", 30.0), 0.0, 89.0)),
        "max_bridge": max(float(s.get("lat_max_bridge", 15.0)), 0.0),
        "max_cant": max(float(s.get("lat_max_cant", 5.0)), 0.0),
        "chain": int(max(int(s.get("lat_chain", 2)), 0)),
        "unsupported": str(s.get("lat_unsupported", "SUPPORT")).upper(),
        "support_angle": float(np.clip(s.get("lat_support_angle", 30.0), 0.0, 80.0)),
        "from_bed": bool(s.get("lat_from_bed", True)),
        "pillar_angle": float(np.clip(s.get("lat_pillar_angle", 75.0), 30.0, 90.0)),
        "speed": {STRUT: float(s.get("speed_strut", 8.0)),
                  DOWN: float(s.get("speed_down") or s.get("speed_strut", 8.0)),
                  BRIDGE: float(s.get("bridge_speed", 6.0)),
                  CANT: float(s.get("cant_speed", 4.0)),
                  BRACE: float(s.get("speed_strut", 8.0)),
                  BED: float(s.get("speed_ring", 15.0)),
                  HANG: float(s.get("cant_speed", 4.0))},
        "flow": {STRUT: float(s.get("strut_flow", 1.0)), DOWN: float(s.get("strut_flow", 1.0)),
                 BRIDGE: float(s.get("bridge_flow", 1.0)), CANT: float(s.get("cant_flow", 1.0)),
                 BRACE: float(s.get("strut_flow", 1.0)), BED: float(s.get("ring_flow", 1.0)),
                 HANG: float(s.get("cant_flow", 1.0))},
        "bridge_sag": max(float(s.get("bridge_sag", 0.0)), 0.0),
        "cant_sag": max(float(s.get("cant_sag", 0.5)), 0.0),
        "cant_dwell": max(float(s.get("cant_dwell", 800.0)), 0.0),
        "width": float(s.get("strand_width", s.get("line_width", 0.6))),
        "travel_speed": float(s.get("travel_speed", 150.0)),
        "check": bool(s.get("check", True)),
        "standing": None,
        # 0.24
        "down_max": float(np.clip(s.get("lat_down_angle", 45.0), 5.0, 85.0)),
        "diagonals": str(s.get("lat_diagonals", "ALT")).upper(),
        "coast": max(float(s.get("lat_coast", 0.0)), 0.0),
        "profile": wf.parse_profile(s.get("nozzle_profile") or [])[0],
        # 0.25
        "contact": max(float(s.get("lat_contact", 0.5)), 0.0),
        "nozzle": float(s.get("nozzle_diameter", 0.4)),
    }


class _Graph:
    """Nodes (unique points), height bands, the neighbour edges."""

    def __init__(self, points, o):
        P0 = np.asarray(points, float).reshape(-1, 3)
        keys = np.round(P0, 4)
        _, first = np.unique(keys, axis=0, return_index=True)
        first = np.sort(first)
        self.P = P0[first]
        self.orig = first.astype(np.int64)          # node -> input point
        n = len(self.P)
        tol = o["tol"]
        bk = np.round(self.P[:, 2] / tol).astype(np.int64)
        ub = np.unique(bk)
        self.band = np.searchsorted(ub, bk).astype(np.int64)
        self.nb = len(ub)
        self.zbed = float(self.P[:, 2].min()) if n else 0.0
        pts = [tuple(p) for p in self.P]
        axis = wf._axis_spacing(pts, tol)
        nbrs = wf._neighbours(pts, o["neighbors"], axis, tol)
        mm = math.sqrt(axis[0] ** 2 + axis[1] ** 2 + axis[2] ** 2) * 1.05
        self.max_member = mm if mm > tol else max(axis + (1.0,)) * 1.05
        es = set()
        for a, nb in enumerate(nbrs):
            for b in nb:
                if a != b:
                    es.add((min(a, b), max(a, b)))
        E = np.array(sorted(es), np.int64).reshape(-1, 2)
        self.axis = axis
        self.removed = {"levels": 0, "through": 0, "crossing": 0}
        E = self._clean(E, o, crossings=(o["mode"] != "TRUSS"))
        self.E = E
        self.adj = [[] for _ in range(n)]
        for k, (a, b) in enumerate(E):
            self.adj[a].append(k)
            self.adj[b].append(k)
        d = self.P[E[:, 1]] - self.P[E[:, 0]] if len(E) else np.zeros((0, 3))
        self.L = np.linalg.norm(d, axis=1)
        self.flat_xy = np.hypot(d[:, 0], d[:, 1])
        self.angle = np.degrees(np.arctan2(np.abs(d[:, 2]), self.flat_xy))
        self.same_band = (self.band[E[:, 0]] == self.band[E[:, 1]]) if len(E) else np.zeros(0, bool)
        lo = np.where(self.P[E[:, 0], 2] <= self.P[E[:, 1], 2], E[:, 0], E[:, 1]) if len(E) \
            else np.zeros(0, np.int64)
        self.lo_band = self.band[lo] if len(E) else np.zeros(0, np.int64)
        self.median_len = float(np.median(self.L)) if len(self.L) else 5.0

    # ------------------------------------------------------------ 0.24 clean
    def _clean(self, E, o, crossings=True):
        if not len(E):
            return E
        P = self.P
        band = self.band
        # lines across more than one band
        keep = np.abs(band[E[:, 0]] - band[E[:, 1]]) <= 1
        self.removed["levels"] = int((~keep).sum())
        E = E[keep]
        w = max(float(o.get("width", 0.6)), 0.2)
        cell = max(self.max_member, 1e-3)
        # lines passing a point they do not end at
        A, B = P[E[:, 0]], P[E[:, 1]]
        node_b = _buckets(P, cell)
        mids = (A + B) / 2.0
        edge_b = _buckets(mids, cell)
        near = 0.45 * max(min([a for a in self.axis if a > o["tol"]] or [1.0]), w)
        bad = np.zeros(len(E), bool)
        for key, eids in edge_b.items():
            cand = _gather(node_b, key)
            if not len(cand):
                continue
            a, b = A[eids], B[eids]
            d, t = _point_seg(P[cand], a, b)                 # (m, n)
            own = (cand[None, :] == E[eids, 0][:, None]) | (cand[None, :] == E[eids, 1][:, None])
            hit = (d < near) & (t > 0.02) & (t < 0.98) & ~own
            bad[eids] |= hit.any(axis=1)
        self.removed["through"] = int(bad.sum())
        E = E[~bad]
        if not crossings:
            return E
        # non-horizontal lines that cross or nearly touch
        A, B = P[E[:, 0]], P[E[:, 1]]
        flat = band[E[:, 0]] == band[E[:, 1]]
        dv = B - A
        ang = np.degrees(np.arctan2(np.abs(dv[:, 2]), np.hypot(dv[:, 0], dv[:, 1])))
        pri = self._priority(E, A, B, ang, flat, o)
        mids = (A + B) / 2.0
        edge_b = _buckets(mids, cell)
        lim = max(1.5 * w, 0.9)
        conflicts = {}
        for key, eids in edge_b.items():
            cand = _gather(edge_b, key)
            cand = cand[cand > -1]
            if not len(cand):
                continue
            d = _seg_seg(A[eids], B[eids], A[cand], B[cand])           # (m, n)
            ea, eb = E[eids], E[cand]
            share = ((ea[:, 0, None] == eb[None, :, 0]) | (ea[:, 0, None] == eb[None, :, 1]) |
                     (ea[:, 1, None] == eb[None, :, 0]) | (ea[:, 1, None] == eb[None, :, 1]))
            both_flat = flat[eids][:, None] & flat[cand][None, :]
            hit = (d < lim) & ~share & ~both_flat & (eids[:, None] < cand[None, :])
            for i, j in zip(*np.nonzero(hit)):
                x, y = int(eids[i]), int(cand[j])
                conflicts.setdefault(x, set()).add(y)
                conflicts.setdefault(y, set()).add(x)
        drop = np.zeros(len(E), bool)
        kept = set()
        for k in sorted(conflicts, key=lambda k: pri[k], reverse=True):
            if any(j in kept for j in conflicts[k]):
                drop[k] = True
            else:
                kept.add(k)
        self.removed["crossing"] = int(drop.sum())
        return E[~drop]

    def _priority(self, E, A, B, ang, flat, o):
        """Which of two crossing lines stays: verticals, then the
        diagonal of the pattern, then the steeper, then the shorter."""
        lo = np.where((A[:, 2] <= B[:, 2])[:, None], A, B)
        hi = np.where((A[:, 2] <= B[:, 2])[:, None], B, A)
        u = hi[:, :2] - lo[:, :2]
        axis = np.where(np.abs(u[:, 0]) >= np.abs(u[:, 1]), 0, 1)
        step = np.array([max(self.axis[0], 1e-3), max(self.axis[1], 1e-3)])[axis]
        coord = np.minimum(lo[np.arange(len(E)), axis], hi[np.arange(len(E)), axis])
        cell = np.floor(coord / step + 1e-4).astype(np.int64)
        sign = np.sign(u[np.arange(len(E)), axis]) > 0
        j = self.band[np.where(A[:, 2] <= B[:, 2], E[:, 0], E[:, 1])]
        if o.get("diagonals", "ALT") == "SAME":
            pref = sign
        else:
            pref = sign == ((cell + j) % 2 == 0)
        L = np.linalg.norm(B - A, axis=1)
        vert = ang >= 80.0
        return [(int(vert[k]), int(pref[k]) if not flat[k] else 0, round(float(ang[k]), 1),
                 -float(L[k]), -k) for k in range(len(E))]

    def other(self, k, a):
        e = self.E[k]
        return int(e[1]) if int(e[0]) == a else int(e[0])

    def edge(self, a, b):
        for k in self.adj[a]:
            if self.other(k, a) == b:
                return k
        return None


class _Printer:
    """Emits the path, keeps the support levels."""

    def __init__(self, G, o):
        self.G, self.o = G, o
        n = len(G.P)
        self.sup = np.full(n, INF, np.int64)
        st = o.get("standing")
        if st is not None:
            self.sup[np.asarray(st, bool)] = 0
        self.sup[G.P[:, 2] <= G.zbed + o["tol"]] = 0
        self.printed = np.zeros(len(G.E), bool)
        self.pos, self.trav, self.cls, self.speed, self.flow = [], [], [], [], []
        self.pause, self.src, self.layer = [], [], []
        self.cur = None                 # the node we stand on (None: elsewhere)
        self.layer_now = 0
        self.top = G.zbed
        self.skipped = []
        self.braces = []                # (from, to) points
        self.count = {c: 0 for c in range(7)}
        self.hold = []                  # (point, class) for the preview: where lines end free
        self.last_up = None
        # values per point (0.22): node arrays, NaN = none; per emitted point
        # the value of the line it belongs to
        self.vals = {}
        self.cur_v = {}
        self.pv = {k: [] for k in VALUE_KEYS}
        self.lines = []                 # (input a, input b, class) per printed line
        self.last_up_from = None
        # 0.24: may a line be printed DOWN (its own slope, the hot end)
        self.down_clear = _down_clear(G, o)
        # 0.25: the hot end swept along a line against what is printed
        self.sweep = _Sweep(G, o)
        self.last_line = -1             # the sweep's id of the strand just printed
        self.why = None                 # why classify said no: 'hotend' / 'cross'
        self.left_out = {"hotend": 0, "cross": 0, "held": 0}

    def set_values(self, values, n_in):
        for key in VALUE_KEYS:
            v = (values or {}).get(key)
            if v is None:
                continue
            v = np.asarray(v, float).reshape(-1)
            if len(v) != n_in:
                raise ValueError(f"point attribute '{key}': {len(v)} values for {n_in} points")
            v = v[self.G.orig].copy()
            v[~np.isfinite(v)] = np.nan
            self.vals[key] = v

    def _line_values(self, a, b):
        out = {}
        for key, v in self.vals.items():
            x = v[b]
            if not np.isfinite(x):
                x = v[a]
            out[key] = float(x)
        return out

    # ------------------------------------------------------------ emitting
    def _add(self, p, travel, cls, pause=0.0, src=-1, flow=None):
        self.pos.append(np.asarray(p, float))
        self.trav.append(bool(travel))
        self.cls.append(-1 if travel else cls)
        o = self.o
        self.speed.append(o["travel_speed"] if travel else o["speed"][cls])
        self.flow.append(1.0 if travel else (o["flow"][cls] if flow is None else flow))
        self.pause.append(float(pause))
        self.src.append(int(src))
        self.layer.append(self.layer_now)
        cv = {} if travel else self.cur_v
        for key in self.vals:
            self.pv[key].append(cv.get(key, math.nan))
        if not travel:
            self.top = max(self.top, float(p[2]))

    def go(self, a):
        """Travel to node a (up over the print, across, down)."""
        if self.cur == a:
            return
        G = self.G
        p = G.P[a]
        if not self.pos:
            self._add(p, True, -1, src=G.orig[a])
            self.cur = a
            return
        last = self.pos[-1]
        flat = math.hypot(p[0] - last[0], p[1] - last[1])
        if flat > 1.0 or abs(p[2] - last[2]) > 1.0:
            hz = max(self.top, last[2], p[2]) + self.o["clearance"]
            self._add((last[0], last[1], hz), True, -1)
            self._add((p[0], p[1], hz), True, -1)
        self._add(p, True, -1, src=G.orig[a])
        self.cur = a

    def go_point(self, p):
        last = self.pos[-1] if self.pos else None
        if last is not None:
            hz = max(self.top, last[2], p[2]) + self.o["clearance"]
            self._add((last[0], last[1], hz), True, -1)
            self._add((p[0], p[1], hz), True, -1)
        self._add(p, True, -1)
        self.cur = None

    def line(self, a, b, cls, k=None):
        """Print from node a (where we stand) to node b as class cls."""
        G, o = self.G, self.o
        self.go(a)
        pa, pb = self.pos[-1], G.P[b].copy()
        L = float(np.linalg.norm(G.P[b] - G.P[a]))
        dxy = np.array([pb[0] - pa[0], pb[1] - pa[1]])
        nxy = np.linalg.norm(dxy)
        dxy = dxy / nxy if nxy > 1e-9 else np.array([1.0, 0.0])
        up = G.P[b, 2] > G.P[a, 2] + o["tol"] * 0.5
        self.cur_v = self._line_values(a, b) if self.vals else {}
        sag_v = self.cur_v.get("sag", math.nan)
        own = math.isfinite(sag_v)
        sag_v = max(sag_v, 0.0) if own else 0.0
        if cls in (STRUT, BRACE) and up:
            if o["foot_knot"] > 0 and self.last_up != a:
                self._add((pa[0] + dxy[0] * o["foot_knot"], pa[1] + dxy[1] * o["foot_knot"],
                           pa[2]), False, cls)
            pb[2] += sag_v if own else o["sag"]
            self._add(pb, False, cls, o["dwell"], G.orig[b])
            if o["knot"] > 0:
                self._add((pb[0] + dxy[0] * o["knot"], pb[1] + dxy[1] * o["knot"], pb[2]),
                          False, cls)
        elif cls == DOWN:
            self._add(pb, False, cls, o["foot_dwell"], G.orig[b])
        elif cls in (BRIDGE, BED):
            lift = (sag_v if own else o["bridge_sag"] * L / 10.0) if cls == BRIDGE else 0.0
            if lift > 1e-4:
                # the middle of the two points (not of a sag-raised start)
                m = (G.P[a] + G.P[b]) / 2.0
                m[2] += lift
                self._add(m, False, cls)
            self._add(pb, False, cls, 0.0, G.orig[b])
        else:                           # CANT / HANG
            pb[2] += sag_v if own else o["cant_sag"] * L / 10.0
            c = o["coast"]
            if c > 0 and L > 2.0 * c:
                # 0.24: stop extruding before the free end: the nozzle's
                # pressure finishes the line (less ooze at the end)
                q = np.asarray(pa) + (pb - np.asarray(pa)) * (1.0 - c / L)
                self._add(q, False, cls)
                self._add(pb, False, cls, o["cant_dwell"], G.orig[b], flow=0.0)
            else:
                self._add(pb, False, cls, o["cant_dwell"], G.orig[b])
            self.hold.append((G.P[b].copy(), cls))
        self.cur_v = {}
        self.last_line = self.sweep.add(G.P[a], G.P[b], a, b, bool(G.same_band[k])
                                        if k is not None else abs(G.P[a, 2] - G.P[b, 2]) <= o["tol"])
        self.last_up = b if (cls in (STRUT, BRACE) and up) else None
        self.last_up_from = a if (cls in (STRUT, BRACE) and up) else None
        self.cur = b
        self.count[cls] += 1
        self.lines.append((int(G.orig[a]), int(G.orig[b]), int(cls)))
        if k is not None:
            self.printed[k] = True
        # support
        s = self.sup
        if cls in (STRUT, BRACE):
            # a strut up from a partly held point (a cantilever's end) holds
            # its top one level better: overhangs may grow by Max Overhang
            # Chain points per band, like an overhang angle, not without end
            if up:
                s[b] = min(s[b], max(s[a] - 1, 0))
        elif cls == CANT:
            s[b] = min(s[b], s[a] + 1)
        elif cls == HANG:
            s[b] = min(s[b], max(s[a], o["chain"]) if s[a] < INF else o["chain"])
        elif cls in (BRIDGE, BED):
            pass

    # ------------------------------------------------------------ rules
    def held(self, a):
        return self.sup[a] <= self.o["chain"]

    def classify(self, a, b, k):
        """The class of the line from a to b, or None (not held, or the hot
        end / a crossing forbids it, 0.25: self.why)."""
        self.why = None
        c = self._classify(a, b, k)
        if c is None:
            return None
        flat = bool(self.G.same_band[k])
        pen, cross = self.sweep.check(a, b, flat, self.last_line if self.cur == a else -1)
        if cross:
            self.why = "cross"
            return None
        if pen > self.o["contact"]:
            self.why = "hotend"
            return None
        return c

    def _classify(self, a, b, k):
        G, o, s = self.G, self.o, self.sup
        if s[a] > o["chain"]:
            return None
        za, zb = G.P[a, 2], G.P[b, 2]
        steep = (not G.same_band[k]) and G.angle[k] >= o["min_angle"]
        if steep:
            if zb > za:
                return STRUT
            if s[b] <= o["chain"] and self.down_ok(a, b, k):
                return DOWN
            # never a strand hanging DOWN onto nothing: it would build an
            # unsupported area from above (up a strut, down a hanger,
            # sideways without end)
            return None
        if s[b] <= o["chain"]:
            if G.L[k] <= o["max_bridge"] + 1e-9:
                on_bed = za <= G.zbed + o["tol"] and zb <= G.zbed + o["tol"]
                return BED if on_bed else BRIDGE
            return None
        if G.L[k] <= o["max_cant"] + 1e-9 and s[a] + 1 <= o["chain"]:
            return CANT
        return None

    def down_ok(self, a, b, k, frm=None):
        """0.24: a line from a DOWN to b: sloped (not steeper than Max
        Down Angle), clear of the hot end, and away from the strut the
        nozzle just came up (frm: its foot; default: the last line's)."""
        G = self.G
        if G.angle[k] > self.o["down_max"] + 1e-6 or not self.down_clear[k]:
            return False
        if frm is None and self.cur == a and self.last_up == a:
            frm = self.last_up_from
        if frm is not None:
            v1 = G.P[b, :2] - G.P[a, :2]
            v2 = G.P[frm, :2] - G.P[a, :2]
            if np.hypot(*v2) > 1e-6 and float(np.dot(v1, v2)) > 1e-6:
                return False            # back under the strut just printed
        return True

    # 0.25: the order a zig-zag keeps: a diagonal comes AFTER the vertical
    # under its top (else that vertical rises into it) and BEFORE the
    # vertical at its foot (that one stands where the nozzle has to be)
    def _vertical(self, n, up=True):
        """The unprinted vertical strut up from (up) / down to node n."""
        G = self.G
        for j in G.adj[n]:
            if G.angle[j] >= 80.0 and not G.same_band[j] and not self.printed[j]:
                m = G.other(j, n)
                if (G.P[m, 2] > G.P[n, 2]) == up:
                    return j
        return None

    def waits(self, k):
        """A diagonal whose top still lacks its vertical."""
        G = self.G
        if G.same_band[k] or G.angle[k] >= 80.0:
            return False
        a, b = int(G.E[k, 0]), int(G.E[k, 1])
        top = a if G.P[a, 2] > G.P[b, 2] else b
        return self._vertical(top, up=False) is not None

    def blocks(self, a, k):
        """A vertical up from a while a still has diagonals to the band above."""
        G = self.G
        if G.angle[k] < 80.0 or G.same_band[k]:
            return False
        return any(j != k and not self.printed[j] and not G.same_band[j]
                   and G.angle[j] < 80.0 and G.lo_band[j] == G.band[a] for j in G.adj[a])

    def deferred(self, a, t):
        k, _b, c = t
        return self.waits(k) or (c == STRUT and self.blocks(a, k))

    def options_from(self, a, ks):
        out = []
        for k in ks:
            b = self.G.other(k, a)
            c = self.classify(a, b, k)
            if c is not None:
                out.append((k, b, c))
        return out


def _walk(pr, edges, prefer):
    """Print the edges in 'edges' (a set of edge ids) as long walks: go on
    from where the nozzle stands, else jump to the nearest printable start.
    prefer(a, options) -> the option to take (or None). Returns what was
    left (not printable now)."""
    G = pr.G
    left = set(int(k) for k in edges if not pr.printed[k])
    if not left:
        return left
    by_node = {}
    for k in left:
        a, b = G.E[k]
        by_node.setdefault(int(a), set()).add(k)
        by_node.setdefault(int(b), set()).add(k)

    def take(k):
        left.discard(k)
        a, b = G.E[k]
        by_node.get(int(a), set()).discard(k)
        by_node.get(int(b), set()).discard(k)

    def pick(a, strict):
        opts = pr.options_from(a, list(by_node[a]))
        if strict:
            # 0.25: the zig-zag order first (a diagonal after the vertical
            # under its top, before the vertical at its foot)
            opts = [t for t in opts if not pr.deferred(a, t)]
        return prefer(a, opts) if opts else None

    while left:
        while pr.cur is not None and by_node.get(pr.cur):
            ch = pick(pr.cur, True)
            if ch is None:
                break
            k, b, c = ch
            a = pr.cur
            take(k)
            pr.line(a, b, c, k)
        # jump: the nearest node with a printable line (in order, else any)
        nodes = np.array([a for a, ks in by_node.items() if ks], np.int64)
        if not len(nodes):
            break
        here = pr.pos[-1] if pr.pos else G.P[nodes[0]]
        d = np.linalg.norm(G.P[nodes] - here, axis=1) + 1000.0 * (G.P[nodes, 2] - G.P[nodes, 2].min())
        found = None
        for strict in (True, False):
            for i in np.argsort(d, kind="stable"):
                a = int(nodes[i])
                ch = pick(a, strict)
                if ch is not None:
                    found = (a, ch)
                    break
            if found is not None:
                break
        if found is None:
            break
        a, (k, b, c) = found
        take(k)
        pr.line(a, b, c, k)
    return left


def _prefer_flat(a, opts):
    # bridges before cantilevers, then the shortest
    return min(opts, key=lambda t: (t[2] != BRIDGE and t[2] != BED, t[2] == CANT, t[0])) if opts else None


def _make_prefer_rise(pr, band):
    G = pr.G

    def prefer(a, opts):
        if not opts:
            return None
        here_low = G.band[a] <= band
        ups = [t for t in opts if t[2] in (STRUT,) and G.P[t[1], 2] > G.P[a, 2]]
        downs = [t for t in opts if t[2] == DOWN]

        def way_down(t):
            # the top of this strut has a sloped line down, away from it
            j = t[1]
            return any(not pr.printed[k] and G.P[G.other(k, j), 2] < G.P[j, 2] - 1e-6
                       and pr.down_ok(j, G.other(k, j), k, frm=a) for k in G.adj[j])
        if here_low and ups:
            return min(ups, key=lambda t: (pr.waits(t[0]), pr.blocks(a, t[0]), not way_down(t),
                                           -G.angle[t[0]], G.L[t[0]]))
        if downs:
            # land on a foot that has more to print up from it
            def more(t):
                b = t[1]
                return -sum(1 for k in G.adj[b] if not pr.printed[k] and G.lo_band[k] == band
                            and not G.same_band[k])
            return min(downs, key=lambda t: (pr.waits(t[0]), more(t), G.L[t[0]]))
        if ups:
            return min(ups, key=lambda t: (pr.waits(t[0]), pr.blocks(a, t[0]), G.L[t[0]]))
        rest = [t for t in opts if t[2] == CANT]
        return min(rest, key=lambda t: G.L[t[0]]) if rest else None
    return prefer


def _prefer_lowest(pr):
    G = pr.G

    def prefer(a, opts):
        if not opts:
            return None
        return min(opts, key=lambda t: (max(G.P[t[1], 2], G.P[a, 2]),
                                        pr.waits(t[0]),
                                        t[2] == STRUT and pr.blocks(a, t[0]),
                                        t[2] == CANT, G.L[t[0]]))
    return prefer


def _find_brace(pr, f):
    """A held point below f, within the support angle of vertical: the
    shortest the hot end can print (0.25). None if there is none."""
    G, o = pr.G, pr.o
    ok = (pr.sup == 0) & (G.P[:, 2] < G.P[f, 2] - o["tol"])
    if not ok.any():
        return None
    idx = np.nonzero(ok)[0]
    d = G.P[f] - G.P[idx]
    dz = d[:, 2]
    dxy = np.hypot(d[:, 0], d[:, 1])
    lim = np.tan(np.radians(o["support_angle"])) * dz
    L = np.linalg.norm(d, axis=1)
    good = (dxy <= lim + 1e-6) & (L <= 2.5 * max(G.max_member, G.median_len))
    if not good.any():
        return None
    for i in np.argsort(np.where(good, L, np.inf))[:int(good.sum())]:
        q = int(idx[i])
        pen, cross = pr.sweep.check(q, f, False, pr.last_line if pr.cur == q else -1)
        if pen <= o["contact"] and not cross:
            return q
    return None


def _support(pr, k):
    """Unsupported edge k: Print Anyway / Skip / add support struts."""
    G, o = pr.G, pr.o
    a, b = int(G.E[k, 0]), int(G.E[k, 1])
    if pr.sup[b] < pr.sup[a]:
        a, b = b, a
    pol = o["unsupported"]
    flat = bool(G.same_band[k])
    if pol == "ANYWAY":
        # 0.25: unsupported may print, through the hot end may not
        best = None
        for x, y in ((a, b), (b, a)):
            pen, cross = pr.sweep.check(x, y, flat, pr.last_line if pr.cur == x else -1)
            if not cross and pen <= o["contact"] and (best is None or pen < best[0]):
                best = (pen, x, y)
        if best is None:
            pr.left_out["hotend"] += 1
            pr.skipped.append((G.P[a].copy(), G.P[b].copy()))
            pr.printed[k] = True
            return False
        _, a, b = best
        if pr.sup[a] >= INF:
            pr.go(a)
        pr.line(a, b, HANG, k)
        return True
    if pol == "SKIP":
        why = None
        for x, y in ((a, b), (b, a)):
            if pr._classify(x, y, k) is not None and pr.classify(x, y, k) is None:
                why = pr.why
        pr.left_out[why or "held"] += 1
        pr.skipped.append((G.P[a].copy(), G.P[b].copy()))
        pr.printed[k] = True
        return False
    # SUPPORT: brace every end that is not held
    for f in (a, b):
        if pr.held(f):
            continue
        q = _find_brace(pr, f)
        if q is not None:
            pr.go(q)
            pr.line(q, f, BRACE)
            pr.braces.append((G.P[q].copy(), G.P[f].copy()))
            pr.sup[f] = 0
        elif o["from_bed"] and pr.sweep.check_pts(
                np.array([G.P[f, 0], G.P[f, 1], G.zbed]), G.P[f], -1, f)[0] <= o["contact"]:
            foot = np.array([G.P[f, 0], G.P[f, 1], G.zbed])
            pr.go_point(foot)
            pr.cur = None
            # a column straight up from the bed
            pr._add(G.P[f] + np.array([0.0, 0.0, o["sag"]]), False, BRACE, o["dwell"], G.orig[f])
            pr.last_line = pr.sweep.add(foot, G.P[f], -1, f, False)
            pr.cur = f
            pr.count[BRACE] += 1
            pr.braces.append((foot, G.P[f].copy()))
            pr.sup[f] = 0
    c = pr.classify(a, b, k)
    why = pr.why
    if c is None:
        c2 = pr.classify(b, a, k)
        why = why or pr.why
        if c2 is not None:
            a, b, c = b, a, c2
    if c is None:
        pr.left_out[why or "held"] += 1
        pr.skipped.append((G.P[a].copy(), G.P[b].copy()))
        pr.printed[k] = True
        return False
    pr.line(a, b, c, k)
    return True


def _finish(pr, left, walker):
    """Lines left in a phase: the unsupported rule, one at a time, then the
    walk again (a brace or a printed line may hold more)."""
    G = pr.G
    guard = 0
    while left and guard < 100000:
        guard += 1
        k = min(left, key=lambda k: (min(G.P[G.E[k, 0], 2], G.P[G.E[k, 1], 2]), G.L[k]))
        left.discard(k)
        if pr.printed[k]:
            continue
        _support(pr, k)
        left = walker(left)


def _serp_ids(G, nodes, o, bi):
    pts = [tuple(G.P[i]) for i in nodes]
    key = {tuple(np.round(G.P[i], 4)): i for i in nodes}
    if o["triangulate"] and o["mode"] == "TRUSS":
        order = wf._serpentine_weave(pts, o["tol"], swap=(bi % 2 == 1))
    else:
        order = wf._serpentine(pts, o["tol"])
    return [key[tuple(np.round(p, 4))] for p in order]


def _truss_band(pr, bi, bands):
    """0.25: the zig-zag. Along the rows of band bi: up the vertical at a
    point (else its steepest strut), down the diagonal to the next point's
    foot, up its vertical ... Every point gets its strut; a diagonal where
    the order and the hot end allow it."""
    G, o = pr.G, pr.o
    hi_set = set(bands[bi + 1]) if bi + 1 < len(bands) else set()
    if not hi_set:
        return set()
    order = _serp_ids(G, bands[bi], o, bi)
    left = set()
    for i, A in enumerate(order):
        ups = [(k, G.other(k, A)) for k in G.adj[A]
               if G.other(k, A) in hi_set and G.angle[k] >= o["min_angle"]]
        if not ups:
            continue
        k, T = max(ups, key=lambda t: (G.angle[t[0]] >= 80.0, G.angle[t[0]], -G.L[t[0]]))
        if pr.printed[k]:
            continue
        c = pr.classify(A, T, k)
        if c != STRUT:
            left.add(k)
            continue
        pr.line(A, T, c, k)
        if i + 1 < len(order):
            B = order[i + 1]
            kd = G.edge(T, B)
            if kd is not None and not pr.printed[kd]:
                c = pr.classify(T, B, kd)
                # (flatter than Min Strut Angle: a sloped bridge, both ends held)
                if c == DOWN or (c == BRIDGE and G.P[B, 2] < G.P[T, 2] - o["tol"]):
                    pr.line(T, B, c, kd)
    return left


def _truss_band_024(pr, bi, bands):
    """The 0.21-0.24 Truss (V's), kept for reference."""
    G, o = pr.G, pr.o
    lo_nodes = bands[bi]
    hi_set = set(bands[bi + 1]) if bi + 1 < len(bands) else set()
    order = _serp_ids(G, lo_nodes, o, bi)
    plan = []                    # (a, b, k) directed lines in motif order
    prev_apex = None
    for i in range(len(order) - 1):
        A, B = order[i], order[i + 1]
        reach = []
        for k in G.adj[A]:
            j = G.other(k, A)
            if j in hi_set and np.linalg.norm(G.P[j] - G.P[B]) <= G.max_member:
                reach.append(j)
        pool = [j for j in reach if j != prev_apex] or reach
        # 0.24: up the steepest strut (a vertical first) to an apex from
        # which a sloped line leads down to B, away from that strut
        good = []
        for j in pool:
            k1, k2 = G.edge(A, j), G.edge(j, B)
            if k1 is None or k2 is None or pr.printed[k2]:
                continue
            if G.angle[k1] >= o["min_angle"] and pr.down_ok(j, B, k2, frm=A):
                good.append(j)
        if good:
            apex = max(good, key=lambda j: (G.angle[G.edge(A, j)], -G.L[G.edge(A, j)]))
            prev_apex = apex
            plan.append((A, apex, G.edge(A, apex)))
            plan.append((apex, B, G.edge(apex, B)))
        elif pool:
            # no way down from here: the strut alone (up), the rest later
            apex = max(pool, key=lambda j: (G.angle[G.edge(A, j)], -G.L[G.edge(A, j)]))
            prev_apex = None
            plan.append((A, apex, G.edge(A, apex)))
        else:
            prev_apex = None
            kb = G.edge(A, B)
            if kb is not None:
                plan.append((A, B, kb))
    left = set()
    for a, b, k in plan:
        if k is None or pr.printed[k]:
            continue
        c = pr.classify(a, b, k)
        if c is None:
            c2 = pr.classify(b, a, k)
            if c2 is not None and pr.cur != a:
                pr.line(b, a, c2, k)
            else:
                left.add(k)
            continue
        pr.line(a, b, c, k)
    return left


def build(points, s, values=None, progress=None, standing=None):
    """The lattice as a Toolpath. values: per-input-point attributes
    (VALUE_KEYS, see the module notes; optional). standing: a mask of
    input-unique nodes held from the start (the sketch: a piece cut out of
    a larger lattice)."""
    o = options(s)
    o["standing"] = standing
    G = _Graph(points, o)
    if not len(G.P):
        raise ValueError("Point Lattice: no points")
    pr = _Printer(G, o)
    pr.set_values(values, len(np.asarray(points).reshape(-1, 3)))
    bands = [list(np.nonzero(G.band == b)[0]) for b in range(G.nb)]
    if G.nb < 2:
        pr.o["notes"] = [f"only {G.nb} height band(s): check the Grouping Tolerance "
                         "against your point spacing"]
    flat_of = {}
    rise_of = {}
    for k in range(len(G.E)):
        (flat_of if G.same_band[k] else rise_of).setdefault(int(G.lo_band[k]), []).append(k)
    mode = o["mode"]
    hi_band = np.maximum(G.band[G.E[:, 0]], G.band[G.E[:, 1]]) if len(G.E) else np.zeros(0, int)
    # a line that rises into band b + 1 and can not be printed yet waits for
    # that band: its horizontal lines may hold its top (then it prints down
    # onto its foot, or as a bridge). The Unsupported rule only applies when
    # a line's last chance has passed.
    pending = {}

    def defer(left, bi, walker):
        now = {k for k in left if hi_band[k] <= bi and not pr.printed[k]}
        if now:
            _finish(pr, now, walker)
        for k in left:
            if not pr.printed[k] and hi_band[k] > bi:
                pending.setdefault(int(hi_band[k]), set()).add(k)

    flat_walk = (lambda L: _walk(pr, L, _prefer_flat))
    for bi in range(G.nb):
        if progress is not None and bi % 2 == 0:
            progress(0.7 * bi / max(G.nb, 1), "Lattice path")
        pr.layer_now = bi
        flats = flat_of.get(bi, [])
        rises = rise_of.get(bi, [])
        due = pending.pop(bi, set())
        rise_walk = (lambda L, bi=bi: _walk(pr, L, _make_prefer_rise(pr, bi)))
        if mode == "TRUSS":
            first = (set(flats) if o["triangulate"] else set()) | due
            defer(_walk(pr, first, _prefer_flat), bi, flat_walk)
            defer(_truss_band(pr, bi, bands), bi, rise_walk)
            # the points of the band above that no V reached: a strut each
            # (else everything above them would hang)
            sup = pr.sup

            def to_unheld(a, opts):
                ups = [t for t in opts if t[2] == STRUT and G.P[t[1], 2] > G.P[a, 2]
                       and sup[t[1]] > 0]
                return min(ups, key=lambda t: (G.angle[t[0]] < 60, G.L[t[0]])) if ups else None
            _walk(pr, [k for k in rises if not pr.printed[k]], to_unheld)
        elif mode == "LATTICE":
            walker = (lambda L: _walk(pr, L, _prefer_lowest(pr)))
            defer(walker(set(flats) | set(rises) | due), bi, walker)
        else:
            defer(_walk(pr, set(flats) | due, _prefer_flat), bi, flat_walk)
            if mode == "PILLARS":
                vert = [k for k in rises if G.angle[k] >= o["pillar_angle"]]
                rises = [k for k in rises if G.angle[k] < o["pillar_angle"]]

                def up_only(a, opts):
                    ups = [t for t in opts if t[2] == STRUT and G.P[t[1], 2] > G.P[a, 2]]
                    return min(ups, key=lambda t: G.L[t[0]]) if ups else None
                defer(_walk(pr, vert, up_only), bi, (lambda L: _walk(pr, L, up_only)))
            defer(rise_walk(rises), bi, rise_walk)
    rest = set()
    for v in pending.values():
        rest |= v
    if rest:
        _finish(pr, rest, flat_walk)
    return _toolpath(pr, G, o, s, values, progress, len(np.asarray(points).reshape(-1, 3)))


def _toolpath(pr, G, o, s, values, progress, n_in):
    n = len(pr.pos)
    if n < 2:
        raise ValueError("Point Lattice: nothing printable (check Neighbours, the "
                         "Grouping Tolerance and the overhang settings)")
    tp = Toolpath(n)
    tp.pos = np.array(pr.pos, float)
    tp.travel = np.array(pr.trav, bool)
    tp.travel[0] = True
    cls = np.array(pr.cls, np.int64)
    # a travel's landing point takes the class of the line that leaves it
    for i in range(n - 1):
        if cls[i] < 0 and cls[i + 1] >= 0:
            cls[i] = cls[i + 1]
    feat = np.array([F[CLASS_FEATURE[c]] if c >= 0 else F["TRAVEL"] for c in cls], np.int32)
    tp.feature = feat
    tp.speed = np.array(pr.speed, float)
    tp.flow = np.array(pr.flow, float)
    tp.pause = np.array(pr.pause, float)
    tp.width[:] = o["width"]
    tp.height[:] = o["width"]
    tp.layer = np.array(pr.layer, np.int32)
    src = np.array(pr.src, np.int64)
    PV = {k: np.array(v, float) for k, v in pr.pv.items() if k in pr.vals}
    pr_ = ~tp.travel
    if "flow" in PV:
        f = PV["flow"]
        tp.flow = np.where(pr_ & np.isfinite(f), tp.flow * np.where(np.isfinite(f), f, 1.0),
                           tp.flow)
    if "speed" in PV:
        f = PV["speed"]
        tp.speed = np.where(pr_ & np.isfinite(f) & (f > 0),
                            tp.speed * np.where(np.isfinite(f), f, 1.0), tp.speed)
    if "speed_mms" in PV:
        f = PV["speed_mms"]
        tp.speed = np.where(pr_ & np.isfinite(f) & (f > 0), np.where(np.isfinite(f), f, 0.0),
                            tp.speed)
    if "fan" in PV:
        tp.fan = np.where(pr_, np.clip(PV["fan"], 0.0, 1.0), np.nan)
    if "pause" in pr.vals:
        # where a line arrives at a point (the point's own value)
        v = pr.vals["pause"]
        node = np.full(n, -1, np.int64)
        inv = {int(o_): i for i, o_ in enumerate(G.orig)}
        for i in range(n):
            if src[i] >= 0 and pr_[i]:
                node[i] = inv.get(int(src[i]), -1)
        pv = np.where(node >= 0, v[np.maximum(node, 0)], 0.0)
        pv = np.where(np.isfinite(pv), pv, 0.0)
        tp.pause = np.where(pv < 0, pv, np.maximum(tp.pause, pv))
    if "dwell" in PV:
        # 0.26: the line's own dwell where it arrives (replaces the class's)
        f = PV["dwell"]
        arrive = pr_ & (src >= 0) & np.isfinite(f)
        tp.pause = np.where(arrive, np.maximum(np.where(np.isfinite(f), f, 0.0), 0.0), tp.pause)
    if "material" in pr.vals:
        # a line prints in its material; a travel takes the next line's
        per = np.where(pr_ & np.isfinite(PV["material"]), np.rint(PV["material"]), -1)
        per = per.astype(np.int64)
        nxt = int(per[per >= 0][0]) if (per >= 0).any() else 0
        for i in range(n - 1, -1, -1):
            if per[i] < 0:
                per[i] = nxt
            nxt = per[i]
        tp.material = np.maximum(per, 0)
    seg_travel = tp.travel.copy()
    hits = []
    n_hits, worst = 0, 0.0
    if o["check"]:
        profile, _ = wf.parse_profile(s.get("nozzle_profile") or [])
        hits, worst, first, n_hits = wf.check_collisions(
            tp.pos, seg_travel, profile,
            progress=None if progress is None else (lambda f, t: progress(0.7 + 0.3 * f, t)))
    c = pr.count
    used = sorted(pr.vals)
    lines = [f"Point Lattice ({o['mode'].title()}): {len(G.P):,} points, {len(G.E):,} lines, "
             f"{G.nb} bands",
             f"Struts {c[STRUT]} · down {c[DOWN]} · bridges {c[BRIDGE]} · cantilevers {c[CANT]} "
             f"· support struts {c[BRACE]} · bed lines {c[BED]}"]
    warnings = list(pr.o.get("notes", []))
    rm = G.removed
    grid = _grid_check(G, o)
    if grid:
        warnings.append(grid)
    if pr.skipped:
        lo = pr.left_out
        why = [f"{v} {t}" for v, t in ((lo["held"], "not held"),
                                        (lo["hotend"], "the hot end would press printed strands"),
                                        (lo["cross"], "would cross a printed line")) if v]
        warnings.append(f"{len(pr.skipped)} line(s) left out: " + ", ".join(why or ["not held"])
                        + " (see the preview, red)")
    if o["width"] > 1.15 * o["nozzle"]:
        warnings.append(f"Strand Width {o['width']:g} mm on a {o['nozzle']:g} mm nozzle extrudes "
                        f"{(o['width'] / o['nozzle']) ** 2:.1f}x a nozzle-thick strand: the strands "
                        "sag (set it to about the nozzle diameter)")
    if c[HANG]:
        warnings.append(f"{c[HANG]} line(s) printed without support (Unsupported: Print Anyway)")
    if any(rm.values()):
        lines.append(f"Left out of the graph: {rm['crossing']} crossing, {rm['levels']} across "
                     f"bands, {rm['through']} through a point")
    if used:
        lines.append("Point attributes: " + ", ".join(used))
    if o["check"]:
        lines.append(wf.hotend_line(s))
        lines.append("COLLISIONS: none detected" if not n_hits else
                     f"COLLISIONS: {n_hits} sample(s), worst {worst:.1f} mm inside the hot end")
    sk = np.array([np.concatenate([a, b]) for a, b in pr.skipped], float).reshape(-1, 6)
    br = np.array([np.concatenate([a, b]) for a, b in pr.braces], float).reshape(-1, 6)
    tp.meta = {"mode": "LATTICE", "status": "\n".join(lines), "warnings": warnings,
               "collisions": hits, "lattice_edges": int(len(G.E)),
               "source_index": src, "point_attributes": used,
               "lattice_counts": {CLASS_NAMES[k]: int(v) for k, v in c.items()},
               "lattice_skipped": sk, "lattice_braces": br,
               "lattice_class": cls.astype(np.int8),
               "lattice_lines": np.array(pr.lines, np.int64).reshape(-1, 3),
               "lattice_removed": dict(rm), "lattice_grid": tuple(float(a) for a in G.axis),
               "lattice_left_out": dict(pr.left_out),
               "lattice_grid_warning": grid}
    return tp


def calibration_points(spacing=5.0, steps=4, height=3):
    """A test piece (0.21): towers of points 'height' bands tall with
    unsupported spans between them (bridges over 1..steps free points) and
    arms out of single towers (cantilevers 1..steps points long), side by
    side. Printed with Unsupported: Print Anyway it shows how far your
    filament bridges and reaches."""
    d = float(spacing)
    pts = []
    x = 0.0
    zs = [d * i for i in range(height)]
    top = zs[-1]

    def tower(x0, y0):
        for z in zs:
            for dx in (0.0, d):
                for dy in (0.0, d):
                    pts.append((x0 + dx, y0 + dy, z))

    for k in range(1, steps + 1):
        tower(x, 0.0)
        for i in range(k):
            for dy in (0.0, d):
                pts.append((x + d * (2 + i), dy, top))
        tower(x + d * (2 + k), 0.0)
        x += d * (2 + k) + 3 * d
    y = 4 * d
    x = 0.0
    for k in range(1, steps + 1):
        tower(x, y)
        for i in range(k):
            for dy in (0.0, d):
                pts.append((x + d * (2 + i), y + dy, top))
        x += d * (2 + k) + 3 * d
    return np.array(pts, float)


# --------------------------------------------------------------------------
# 0.24 helpers: buckets, distances, the hot end against a down line
# --------------------------------------------------------------------------

def _buckets(P, cell):
    keys = np.floor(np.asarray(P, float) / cell).astype(np.int64)
    out = {}
    for i, k in enumerate(map(tuple, keys)):
        out.setdefault(k, []).append(i)
    return {k: np.array(v, np.int64) for k, v in out.items()}


def _gather(buckets, key):
    x, y, z = key
    parts = [buckets.get((x + i, y + j, z + k)) for i in (-1, 0, 1) for j in (-1, 0, 1)
             for k in (-1, 0, 1)]
    parts = [p for p in parts if p is not None]
    return np.concatenate(parts) if parts else np.zeros(0, np.int64)


def _point_seg(P, A, B):
    """Distances (m, n) from n points to m segments, and the parameter t."""
    d = (B - A)[:, None, :]
    r = P[None, :, :] - A[:, None, :]
    dd = np.maximum((d * d).sum(-1), 1e-12)
    t = np.clip((r * d).sum(-1) / dd, 0.0, 1.0)
    q = A[:, None, :] + d * t[..., None]
    return np.linalg.norm(P[None, :, :] - q, axis=-1), t


def _seg_seg(A1, B1, A2, B2):
    """Closest distances (m, n) between m segments and n segments."""
    d1 = (B1 - A1)[:, None, :]
    d2 = (B2 - A2)[None, :, :]
    r = A1[:, None, :] - A2[None, :, :]
    a = (d1 * d1).sum(-1)
    e = (d2 * d2).sum(-1)
    f = (d2 * r).sum(-1)
    c = (d1 * r).sum(-1)
    b = (d1 * d2).sum(-1)
    den = a * e - b * b
    with np.errstate(divide="ignore", invalid="ignore"):
        s = np.where(den > 1e-12, np.clip((b * f - c * e) / den, 0.0, 1.0), 0.0)
        t = (b * s + f) / np.maximum(e, 1e-12)
        s = np.where(t < 0.0, np.clip(-c / np.maximum(a, 1e-12), 0.0, 1.0), s)
        s = np.where(t > 1.0, np.clip((b - c) / np.maximum(a, 1e-12), 0.0, 1.0), s)
    t = np.clip(t, 0.0, 1.0)
    p = A1[:, None, :] + d1 * s[..., None]
    q = A2[None, :, :] + d2 * t[..., None]
    return np.linalg.norm(p - q, axis=-1)


def _down_clear(G, o, margin=0.3):
    """Per edge: printed DOWN, does the strand just laid (rising behind the
    nozzle at the line's slope) stay clear of the hot end? Along the strand
    at height h above the tip it is h / tan(angle) away; the hot end reaches
    r(h) - r(0) beyond the tip there."""
    prof = np.array(o.get("profile") or wf.DEFAULT_PROFILE, float)
    if not len(G.E):
        return np.zeros(0, bool)
    hp, rp = prof[:, 0], prof[:, 1] - prof[0, 1]
    ang = np.radians(np.maximum(G.angle, 0.1))
    top = G.L * np.sin(ang)
    ok = np.ones(len(G.E), bool)
    for f in np.linspace(0.1, 1.0, 12):
        h = top * f
        reach = np.interp(h, hp, rp)
        ok &= reach <= h / np.tan(ang) + margin
    return ok


class _Sweep:
    """0.25: the printed strands as sample points (every 0.4 mm), and the
    hot end swept along a new line against them."""

    STEP = 0.4

    def __init__(self, G, o):
        prof = np.array(o.get("profile") or wf.DEFAULT_PROFILE, float)
        self.hp, self.rp = prof[:, 0], prof[:, 1]
        self.r0 = float(prof[0, 1])
        self.P = G.P
        self.tol = 0.25                  # material this little above the tip: it presses on
        dz = max(float(G.axis[2]), 1.0) if len(G.axis) > 2 else 5.0
        self.hmax = float(min(self.hp[-1], 1.6 * max(G.max_member, dz) + 1.0))
        self.R = float(np.interp(self.hmax, self.hp, self.rp)) + 0.5
        self.cell = max(self.R / 2.0, 2.0)
        self.cross_lim = max(1.5 * float(o.get("width", 0.4)), 0.9)
        self.b = {}                      # (ix, iy, iz) -> list of rows
        self.arr = {}                    # cached arrays
        self.mod = {}                    # bucket -> the add that changed it last
        self.cache = {}                  # (a, b, flat, skip) -> (when, result)
        self.blocked = {}                # results over the limit: final (material only grows)
        self.limit = float(o.get("contact", 0.5))
        self.n_add = 0
        self.la, self.lb, self.flat = [], [], []
        self.la_a = self.lb_a = self.flat_a = None

    def _key(self, p):
        return tuple(int(math.floor(v / self.cell)) for v in p)

    def add(self, p, q, a, b, flat):
        p, q = np.asarray(p, float), np.asarray(q, float)
        lid = len(self.la)
        self.la.append(int(a))
        self.lb.append(int(b))
        self.flat.append(bool(flat))
        self.la_a = self.lb_a = self.flat_a = None
        self.n_add += 1
        n = max(2, int(np.linalg.norm(q - p) / self.STEP) + 1)
        for t in np.linspace(0.0, 1.0, n + 1):
            x = p + (q - p) * t
            key = self._key(x)
            self.b.setdefault(key, []).append((x[0], x[1], x[2], lid))
            self.arr.pop(key, None)
            self.mod[key] = self.n_add
        return lid

    def _keys(self, lo, hi):
        k0, k1 = self._key(lo), self._key(hi)
        return [(i, j, m) for i in range(k0[0], k1[0] + 1) for j in range(k0[1], k1[1] + 1)
                for m in range(k0[2], k1[2] + 1)]

    def _gather(self, keys):
        parts = []
        for key in keys:
            a = self.arr.get(key)
            if a is None:
                rows = self.b.get(key)
                if not rows:
                    continue
                a = self.arr[key] = np.array(rows, float)
            parts.append(a)
        return np.concatenate(parts) if parts else np.zeros((0, 4))

    def check(self, a, b, flat=False, skip=-1):
        """(how far the hot end goes into printed strands, mm; crosses a
        printed non-flat line) for the line from node a to node b."""
        if not self.la:
            return -1.0, False
        pa, pb = self.P[a], self.P[b]
        lim = self.cross_lim
        lo = np.minimum(pa, pb) - np.array([self.R, self.R, lim])
        hi = np.maximum(pa, pb) + np.array([self.R, self.R, self.hmax])
        keys = self._keys(lo, hi)
        ck = (a, b, bool(flat), skip)
        res = self.blocked.get(ck)
        if res is not None:
            return res
        hit = self.cache.get(ck)
        if hit is not None and all(self.mod.get(k, 0) <= hit[0] for k in keys):
            return hit[1]
        res = self._check(a, b, pa, pb, flat, skip, keys)
        if res[1] or res[0] > self.limit:
            self.blocked[ck] = res
            self.cache.pop(ck, None)
        else:
            self.cache[ck] = (self.n_add, res)
        return res

    def check_pts(self, pa, pb, a=-1, b=-1):
        """check() for a line between two positions (a support column)."""
        if not self.la:
            return -1.0, False
        pa, pb = np.asarray(pa, float), np.asarray(pb, float)
        keys = self._keys(np.minimum(pa, pb) - np.array([self.R, self.R, self.cross_lim]),
                          np.maximum(pa, pb) + np.array([self.R, self.R, self.hmax]))
        return self._check(a, b, pa, pb, False, -1, keys)

    def _check(self, a, b, pa, pb, flat, skip, keys):
        lim = self.cross_lim
        Q = self._gather(keys)
        if not len(Q):
            return -1.0, False
        # only material above the lower end (minus the crossing distance),
        # within the hot end's reach of the line
        zlo = min(pa[2], pb[2])
        # (the hot end reaches r(h) at h above the tip: a sample further
        # from the line's box than that can not be hit)
        rq = np.interp(Q[:, 2] - zlo, self.hp, self.rp) + lim
        dx = np.maximum(np.maximum(min(pa[0], pb[0]) - Q[:, 0], Q[:, 0] - max(pa[0], pb[0])), 0.0)
        dy = np.maximum(np.maximum(min(pa[1], pb[1]) - Q[:, 1], Q[:, 1] - max(pa[1], pb[1])), 0.0)
        keep = (Q[:, 2] > zlo - lim) & (np.hypot(dx, dy) <= rq)
        Q = Q[keep]
        lid = Q[:, 3].astype(np.int64)
        Q = Q[lid != skip]
        lid = lid[lid != skip]
        if not len(Q):
            return -1.0, False
        if self.la_a is None:
            self.la_a = np.array(self.la, np.int64)
            self.lb_a = np.array(self.lb, np.int64)
            self.flat_a = np.array(self.flat, bool)
        la, lb = self.la_a[lid], self.lb_a[lid]
        L = float(np.linalg.norm(pb - pa))
        n = max(2, int(L / self.STEP) + 1)
        T = pa[None, :] + (pb - pa)[None, :] * np.linspace(0.0, 1.0, n + 1)[:, None]
        h = Q[None, :, 2] - T[:, None, 2]                         # (m, n)
        d = np.hypot(Q[None, :, 0] - T[:, None, 0], Q[None, :, 1] - T[:, None, 1])
        reach = np.interp(h, self.hp, self.rp)
        valid = h > self.tol
        for node, pn in ((a, pa), (b, pb)):
            inc = ((la == node) | (lb == node)) if node >= 0 else np.zeros(len(la), bool)
            if not inc.any():
                continue
            rise = Q[:, 2] - pn[2]
            # the joint: with the tip close to the node, the strands meeting
            # there (their first mm above it) are meant to be touched; the
            # strands of the node count with the hot end's flank (they leave
            # from the tip). Away from the node they are material like any.
            near = np.linalg.norm(T - pn[None, :], axis=1) <= 2.0
            valid &= ~(near[:, None] & (inc & (rise <= 1.0))[None, :])
            reach = np.where(inc[None, :], reach - self.r0, reach)
        pen = float((reach - d)[valid].max()) if valid.any() else -1.0
        cross = False
        if not flat:
            share = ((la == a) | (lb == a)) & (a >= 0) | ((la == b) | (lb == b)) & (b >= 0)
            fl = self.flat_a[lid]
            cand = ~share & ~fl
            if cand.any():
                dd, t = _point_seg(Q[cand, :3], pa[None, :], pb[None, :])
                cross = bool(((dd[0] < self.cross_lim) & (t[0] > 0.05) & (t[0] < 0.95)).any())
        return pen, cross


def grid_need(dz, profile, width):
    """(hot-end radius dz above the tip, the spacing that clears it)."""
    prof = np.array(profile or wf.DEFAULT_PROFILE, float)
    r = float(np.interp(dz, prof[:, 0], prof[:, 1]))
    return r, r + width / 2.0


def _grid_check(G, o):
    """A warning when the grid is tighter than the hot end: a strut one
    band high next to the nozzle stands inside it."""
    dx, dy, dz = (float(a) for a in G.axis)
    hs = [a for a in (dx, dy) if a > o["tol"]]
    if not hs or dz <= o["tol"]:
        return ""
    s_h = min(hs)
    r, need = grid_need(dz, o.get("profile"), o["width"])
    if s_h >= need:
        return ""
    return (f"Grid {s_h:g} mm apart, {dz:g} mm high is tighter than the hot end: "
            f"{dz:g} mm above the tip it reaches {r:.1f} mm, so struts next to the nozzle "
            f"get hit. Clears from about {need:.1f} mm apart at this height")
