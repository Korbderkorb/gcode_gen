"""The toolpath: one ordered polyline plus a value per point for every channel.

Everything is in millimetres, machine coordinates (bed front-left = 0,0,0).

Channels (all index-aligned with ``pos``):

    pos      (N,3)  point position
    travel   (N,)   the segment ARRIVING at this point is a dry move
    flow     (N,)   extrusion multiplier (1.0 = nominal)
    speed    (N,)   feedrate in mm/s for the segment arriving here
    pause    (N,)   ms to dwell AFTER arriving (0 none, -1 wait for confirmation)
    width    (N,)   line width in mm (extrusion cross-section)
    height   (N,)   layer height in mm (extrusion cross-section)
    layer    (N,)   layer index (int)
    feature  (N,)   what the point belongs to (see FEATURES)
    normal   (N,3)  outward direction of the wall at this point (unit or 0)
    overhang (N,)   share of the line width hanging over the layer below
                    (0 fully supported .. 1 in the air), walls only

The travel flag is per SEGMENT (stored on the point it arrives at), which is
the natural form for a slicer. The Grasshopper/merger convention (rule b: a
segment is dry only when BOTH endpoints are flagged) is produced from it only
at export, in gcode.write_geometry.

No bpy in here.
"""

import numpy as np

# Feature codes. Order matters only for the colours in the preview.
FEATURES = [
    ("OUTER", "Outer Wall", (0.95, 0.55, 0.20)),
    ("INNER", "Inner Wall", (0.95, 0.85, 0.30)),
    ("INFILL", "Sparse Infill", (0.75, 0.25, 0.30)),
    ("SOLID", "Solid Infill", (0.65, 0.35, 0.85)),
    ("SPIRAL", "Spiral (Vase)", (0.25, 0.65, 0.98)),
    ("STRUT", "Wire Strut", (0.30, 0.85, 0.55)),
    ("RING", "Wire Ring", (0.15, 0.80, 0.80)),
    ("TRAVEL", "Travel", (0.55, 0.55, 0.60)),
    ("CUSTOM", "Custom Path", (0.85, 0.85, 0.85)),
    ("BOTTOM", "Bottom / Top Solid", (0.55, 0.30, 0.90)),
    ("SKIRT", "Skirt", (0.55, 0.80, 0.85)),
    ("BRIM", "Brim", (0.30, 0.75, 0.70)),
    ("SUPPORT", "Support", (0.62, 0.66, 0.74)),
    ("INTERFACE", "Support Interface", (0.42, 0.52, 0.82)),
    # Point Lattice line classes (0.21): effects that act on wire struts act
    # on these too (bridge.effect_dicts)
    ("BRIDGE", "Wire Bridge", (0.30, 0.60, 0.98)),
    ("CANTILEVER", "Wire Overhang", (0.98, 0.62, 0.18)),
    ("BRACE", "Support Strut", (0.72, 0.45, 0.95)),
]
F = {code: i for i, (code, _, _) in enumerate(FEATURES)}


class Toolpath:
    CHANNELS = ("pos", "travel", "flow", "speed", "pause", "width", "height",
                "layer", "feature", "normal", "overhang")

    def __init__(self, n=0):
        self.pos = np.zeros((n, 3))
        self.travel = np.zeros(n, bool)
        self.flow = np.ones(n)
        self.speed = np.full(n, 60.0)
        self.pause = np.zeros(n)
        self.width = np.full(n, 0.45)
        self.height = np.full(n, 0.2)
        self.layer = np.zeros(n, np.int32)
        self.feature = np.zeros(n, np.int32)
        self.normal = np.zeros((n, 3))
        self.overhang = np.zeros(n)
        self._material = np.zeros(n, np.int16)
        self._fan = np.full(n, np.nan, np.float32)
        self.meta = {}

    # material (0.15): index into the print's material list, per point (the
    # segment ARRIVING at the point prints in it). Not one of CHANNELS (the
    # slicers never set it): it follows the path's length, 0 where unset.
    @property
    def material(self):
        n = len(self.pos)
        m = getattr(self, "_material", None)
        if m is None or len(m) != n:
            m = np.zeros(n, np.int16)
            self._material = m
        return m

    @material.setter
    def material(self, value):
        self._material = np.asarray(value).astype(np.int16).reshape(-1)

    # fan (0.22): the part-cooling fan (0..1) for the segment ARRIVING at the
    # point, NaN = the usual fan (the filament's, or the kind of line's).
    # Like material it follows the path's length; only Point Lattice sets it
    # (point attributes, the calibration catalogue).
    @property
    def fan(self):
        n = len(self.pos)
        f = getattr(self, "_fan", None)
        if f is None or len(f) != n:
            f = np.full(n, np.nan, np.float32)
            self._fan = f
        return f

    @fan.setter
    def fan(self, value):
        self._fan = np.asarray(value, np.float32).reshape(-1)

    def __len__(self):
        return len(self.pos)

    def copy(self):
        t = Toolpath(0)
        for c in self.CHANNELS:
            setattr(t, c, getattr(self, c).copy())
        t.material = self.material.copy()
        t.fan = self.fan.copy()
        t.meta = dict(self.meta)
        return t

    def subset(self, mask):
        t = Toolpath(0)
        for c in self.CHANNELS:
            setattr(t, c, getattr(self, c)[mask])
        t.material = self.material[mask]
        t.fan = self.fan[mask]
        t.meta = dict(self.meta)
        return t

    # ------------------------------------------------------------ measures
    def seg_lengths(self):
        """Length of the segment arriving at each point (0 for the first)."""
        if len(self.pos) < 2:
            return np.zeros(len(self.pos))
        d = np.zeros(len(self.pos))
        d[1:] = np.linalg.norm(np.diff(self.pos, axis=0), axis=1)
        return d

    def printing(self):
        """Mask of points whose arriving segment extrudes."""
        m = ~self.travel.copy()
        if len(m):
            m[0] = False
        return m

    def stats(self):
        n = len(self.pos)
        if n == 0:
            return {"points": 0}
        seg = self.seg_lengths()
        pr = self.printing()
        lo, hi = self.pos.min(axis=0), self.pos.max(axis=0)
        return {
            "points": n,
            "layers": int(self.layer.max()) + 1 if n else 0,
            "length": float(seg.sum()),
            "print_length": float(seg[pr].sum()),
            "travel_length": float(seg[~pr].sum()),
            "bbox_min": lo.tolist(),
            "bbox_max": hi.tolist(),
            "pauses": int((self.pause >= 1).sum()),
            "confirm_pauses": int((self.pause == -1).sum()),
            "pause_ms": float(self.pause[self.pause > 0].sum()),
        }


class Builder:
    """Collects runs of points and turns them into a Toolpath in one go.

    Runs are stored as numpy blocks and concatenated at the end, so building a
    path of a million points costs a few hundred block appends, not a million
    Python calls.
    """

    def __init__(self, defaults):
        # defaults: dict with width, height, speed, travel_speed, zhop
        self.d = dict(defaults)
        self.blocks = []
        self.last = None          # last position (3,)
        self.layer = 0

    def _block(self, pts, travel_first, travel_rest, feature, speed, width,
               height, normals=None, flow=1.0, pause=None, overhang=None):
        pts = np.asarray(pts, float).reshape(-1, 3)
        k = len(pts)
        if k == 0:
            return
        tr = np.full(k, bool(travel_rest))
        tr[0] = bool(travel_first)
        nrm = np.zeros((k, 3)) if normals is None else np.asarray(normals, float).reshape(-1, 3)
        pz = np.zeros(k) if pause is None else np.broadcast_to(np.asarray(pause, float), (k,)).copy()
        ov = np.zeros(k) if overhang is None else np.broadcast_to(np.asarray(overhang, float), (k,)).copy()
        self.blocks.append({
            "overhang": ov,
            "pos": pts, "travel": tr,
            "flow": np.broadcast_to(np.asarray(flow, float), (k,)).copy(),
            "speed": np.broadcast_to(np.asarray(speed, float), (k,)).copy(),
            "pause": pz,
            "width": np.broadcast_to(np.asarray(width, float), (k,)).copy(),
            "height": np.broadcast_to(np.asarray(height, float), (k,)).copy(),
            "layer": np.full(k, self.layer, np.int32),
            "feature": np.full(k, feature, np.int32),
            "normal": nrm,
        })
        self.last = pts[-1].copy()

    def travel_to(self, p, hop=None, layer_height=None):
        """A dry move to p. With a hop: lift, cross, descend (all explicit
        points, so the preview shows exactly what the printer does)."""
        p = np.asarray(p, float)
        if self.last is None:
            self._block([p], True, True, F["TRAVEL"], self.d["travel_speed"], 0, 0)
            return
        dist = float(np.linalg.norm(p - self.last))
        if dist < 1e-6:
            return
        if hop is None:
            # Short hops inside a layer (infill rows, wall to wall) stay
            # down; only travels long enough to drag across the part lift.
            hop = self.d.get("zhop", 0.0) if dist >= self.d.get("hop_min", 2.0) else 0.0
        pts = []
        dz = p[2] - self.last[2]
        flat = float(np.hypot(p[0] - self.last[0], p[1] - self.last[1]))
        if hop and hop > 0:
            top = max(self.last[2], p[2]) + hop
            pts.append([self.last[0], self.last[1], top])
            pts.append([p[0], p[1], top])
        elif dz > 1e-6 and flat > 1e-6:
            # going up (a layer change): straight up first, then across, so
            # the nozzle never sweeps over the lines it just printed at less
            # than a layer's height
            pts.append([self.last[0], self.last[1], p[2]])
        elif dz < -1e-6 and flat > 1e-6:
            # going down: across at the height we are at, then down
            pts.append([p[0], p[1], self.last[2]])
        pts.append(p)
        self._block(pts, True, True, F["TRAVEL"], self.d["travel_speed"], 0, 0)

    def run(self, pts, feature, speed=None, width=None, height=None,
            normals=None, closed=False, flow=1.0, pause=None, connect="travel",
            overhang=None):
        """Print through pts. The move INTO the first point is a travel unless
        connect == 'print' (continue extruding from where we are)."""
        pts = np.asarray(pts, float).reshape(-1, 3)
        if len(pts) == 0:
            return
        if normals is not None:
            normals = np.asarray(normals, float).reshape(-1, 3)
        if overhang is not None and np.ndim(overhang):
            overhang = np.asarray(overhang, float)
        if closed:
            pts = np.vstack([pts, pts[:1]])
            if normals is not None:
                normals = np.vstack([normals, normals[:1]])
            if pause is not None and np.ndim(pause):
                pause = np.concatenate([pause, [0.0]])
            if np.ndim(flow):
                flow = np.concatenate([flow, flow[:1]])
            if overhang is not None and np.ndim(overhang):
                overhang = np.concatenate([overhang, overhang[:1]])
        speed = self.d["speed"] if speed is None else speed
        width = self.d["width"] if width is None else width
        height = self.d["height"] if height is None else height
        ov_rest = overhang if overhang is None or not np.ndim(overhang) else overhang[1:]

        def rest(v):
            # per-point arrays (speed / width / height may be one per point)
            return v[1:] if np.ndim(v) else v
        if connect != "travel" and self.last is not None:
            if np.linalg.norm(pts[0] - self.last) < 1e-6 and len(pts) > 1:
                # already standing on the first point: no zero-length move
                pts = pts[1:]
                normals = None if normals is None else normals[1:]
                flow = flow if not np.ndim(flow) else flow[1:]
                pause = pause if pause is None or not np.ndim(pause) else pause[1:]
                overhang = ov_rest
                speed, width, height = rest(speed), rest(width), rest(height)
            self._block(pts, False, False, feature, speed, width, height,
                        normals, flow, pause, overhang)
            return
        # The first point is reached by a travel; printing starts from there.
        count = len(self.blocks)
        self.travel_to(pts[0])
        if len(self.blocks) > count:
            # The travel's landing point IS the run's first point: give it the
            # run's normal and pause (effects and dwell use them), and the
            # run's layer, but it stays a travel point.
            land = self.blocks[-1]
            # Same feature as the run, so a closed loop's start and end are
            # treated alike by effects (no seam mismatch); the travel flag
            # still says how this point is reached.
            land["feature"][-1] = feature
            if normals is not None:
                land["normal"][-1] = normals[0]
            if pause is not None and np.ndim(pause):
                land["pause"][-1] = pause[0]
            if overhang is not None and np.ndim(overhang):
                land["overhang"][-1] = overhang[0]
        self._block(pts[1:], False, False, feature, rest(speed), rest(width), rest(height),
                    None if normals is None else normals[1:],
                    flow if not np.ndim(flow) else flow[1:],
                    None if pause is None or not np.ndim(pause) else pause[1:],
                    ov_rest)

    def run_many(self, paths, links, feature, speed, width=None, height=None):
        """Many short printed polylines in one block (infill): paths are
        (k,3) arrays in print order; links[i] True = reach path i by
        printing from the previous end, else by a travel (with a hop when
        long, like travel_to). Much faster than one run() per line."""
        if not paths:
            return
        width = self.d["width"] if width is None else width
        height = self.d["height"] if height is None else height
        hop = self.d.get("zhop", 0.0)
        hop_min = self.d.get("hop_min", 2.0)
        pos, trv, hops = [], [], []
        last = self.last
        one_t, one_f = np.ones(1, bool), np.zeros(1, bool)
        for p, link in zip(paths, links):
            if last is None:
                pos.append(p[:1])
                trv.append(one_t)
                hops.append(one_f)
            elif link:
                pos.append(p[:1])
                trv.append(one_f)
                hops.append(one_f)
            else:
                dist = float(np.linalg.norm(p[0] - last))
                if hop > 0 and dist >= hop_min:
                    top = max(last[2], p[0, 2]) + hop
                    pos.append(np.array([[last[0], last[1], top], [p[0, 0], p[0, 1], top], p[0]]))
                    trv.append(np.ones(3, bool))
                    hops.append(np.array([True, True, False]))
                elif dist > 1e-6:
                    pos.append(p[:1])
                    trv.append(one_t)
                    hops.append(one_f)
            pos.append(p[1:])
            trv.append(np.zeros(len(p) - 1, bool))
            hops.append(np.zeros(len(p) - 1, bool))
            last = p[-1]
        P = np.vstack(pos)
        T = np.concatenate(trv)
        H = np.concatenate(hops)
        k = len(P)
        if k == 0:
            return
        feat = np.where(H, F["TRAVEL"], feature).astype(np.int32)
        # hop points are plain travel; landing points carry the feature
        sp = np.where(T, self.d["travel_speed"], speed).astype(float)
        sp[~T] = speed
        self.blocks.append({
            "pos": P, "travel": T, "flow": np.ones(k), "speed": sp,
            "pause": np.zeros(k), "width": np.where(T, 0.0, width).astype(float),
            "height": np.where(T, 0.0, height).astype(float),
            "layer": np.full(k, self.layer, np.int32), "feature": feat,
            "normal": np.zeros((k, 3)), "overhang": np.zeros(k),
        })
        self.last = P[-1].copy()

    def build(self, meta=None):
        tp = Toolpath(0)
        if not self.blocks:
            tp.meta = meta or {}
            return tp
        for c in Toolpath.CHANNELS:
            setattr(tp, c, np.concatenate([b[c] for b in self.blocks]))
        tp.travel[0] = True
        tp.meta = meta or {}
        tp.meta.setdefault("zhop", float(self.d.get("zhop", 0.0)))
        tp.meta.setdefault("travel_speed", float(self.d.get("travel_speed", 0.0)))
        return tp


def from_points(pts, flow=None, speed=None, pause=None, travel=None, layer=None,
                width=0.45, height=0.2, base_speed=60.0, feature=F["CUSTOM"]):
    """A toolpath straight from an authored polyline (the Grasshopper way).

    travel here follows the GRASSHOPPER rule (b): a segment is dry only when
    BOTH of its endpoints are flagged; converted to per-segment flags.
    """
    pts = np.asarray(pts, float).reshape(-1, 3)
    n = len(pts)
    tp = Toolpath(n)
    tp.pos = pts.copy()
    if flow is not None:
        tp.flow = np.asarray(flow, float).reshape(n)
    tp.speed = (np.asarray(speed, float).reshape(n) if speed is not None
                else np.full(n, base_speed))
    if pause is not None:
        tp.pause = np.asarray(pause, float).reshape(n)
    if travel is not None:
        pt = np.asarray(travel).reshape(n) != 0
        seg = np.zeros(n, bool)
        seg[1:] = pt[:-1] & pt[1:]
        tp.travel = seg
    if n:
        tp.travel[0] = True
    tp.width[:] = width
    tp.height[:] = height
    if layer is not None:
        tp.layer = np.asarray(layer, np.int32).reshape(n)
    tp.feature[:] = feature
    tp.feature[tp.travel] = F["TRAVEL"]
    return tp
