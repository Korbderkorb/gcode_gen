"""Idle nozzles and the prime tower of a multi-material print.

IDLE NOZZLES (two-nozzle printers, Bambu Lab H2D / H2D Pro / X2D): after a
switch the nozzle that was left cools down, and it heats up again in time for
its next use, as BambuStudio's GCodeProcessor::PreCoolingInjector does it
(02.09): an idle time shorter than 30 s is left alone; otherwise the
nozzle cools at hotend_cooling_rate and re-heats at hotend_heating_rate so
that both meet within the idle time:

    mid  = max(floor, (T_now * h + T_next * c - gap * c * h) / (c + h))
    heat = (T_next - mid) / h  seconds before the next use
    cool = max(floor, T_now - (gap - heat) * c)

T_next is the next material's print temperature minus
filament_preheat_temperature_delta (10 °C). A nozzle that is not used again
cools to the floor. Lines: 'M104 T<physical> S<t> N0 C' (cool) / '... W'
(heat), as BambuStudio writes them.

PRIME TOWER (optional, off by default): a square tower beside the print.
At every change it is built up to the height of the print (it may be many
layers behind: a wireframe changes material high up), then the new nozzle
primes on its top layer and wipes before it returns to the print. No bpy.
"""

import math

import numpy as np

THRESHOLD_S = 30.0
# lowest temperature an idle nozzle that will print again cools to: the
# lowest pre-cooling in a real H2D file sliced by BambuStudio 02.09 (its
# own rule's floor is in code not read); a nozzle not used again turns off
REHEAT_FLOOR = 120.0


def idle_temperature(t_now, t_next, gap, c=2.0, h=3.6, floor=0.0):
    """(cool_to, heat_lead_s) for a nozzle idle for gap seconds: cool to
    cool_to right away, start heating heat_lead_s before the next use (to
    t_next). None for a gap below the threshold. t_next None: not used again
    (cool to the floor, no heating)."""
    if gap < THRESHOLD_S:
        return None
    if t_next is None:
        return max(floor, t_now - gap * c), None
    low = max(floor, min(REHEAT_FLOOR, t_next))
    mid = max(low, (t_now * h + t_next * c - gap * c * h) / (c + h))
    lead = max(t_next - mid, 0.0) / h
    cool = max(low, t_now - max(gap - lead, 0.0) * c)
    return int(cool), lead


def physical(cfg, extruder):
    """BambuStudio's physical extruder of a logical one (H2D: left = T1)."""
    pem = cfg.get("physical_extruder_map")
    if isinstance(pem, list) and 0 <= extruder < len(pem):
        try:
            return int(float(pem[extruder]))
        except (TypeError, ValueError):
            pass
    return extruder


def idle_plan(times, plan, mats, setup, cfg, first, first_layer_of=None):
    """Pre-cooling and pre-heating of idle nozzles.

    times: time (s) at each path point (index = point); plan: [(k, prev,
    next)] changes; first: the first material. Returns (cool, heat):
    cool[k] = [lines] written with the change at k, heat[i] = [lines]
    written before point i."""
    cool, heat = {}, {}
    if setup["count"] < 2 or setup.get("dynamic_nozzles") or not setup.get("idle_temps", True):
        return cool, heat
    exts = setup.get("extruders") or list(range(setup["count"]))

    def ext_of(m):
        t = int(mats[m].get("tool", 0))
        return exts[t] if t < len(exts) else t

    def rate(key, e, default):
        v = cfg.get(key)
        v = v[e] if isinstance(v, list) and e < len(v) else (v[0] if isinstance(v, list) and v else v)
        try:
            return float(v)
        except (TypeError, ValueError):
            return default

    delta = cfg.get("filament_preheat_temperature_delta")
    for j, (k, a, b) in enumerate(plan):
        e_old = ext_of(a)
        if e_old == ext_of(b):
            continue                     # same nozzle: the template handles it
        # the next time the old nozzle prints
        nxt = next(((kk, mm) for kk, aa, mm in plan[j + 1:] if ext_of(mm) == e_old), None)
        t_now = float(mats[a]["nozzle_temp"])
        c = rate("hotend_cooling_rate", e_old, 2.0)
        h = rate("hotend_heating_rate", e_old, 3.6)
        floor = 0.0
        mte = cfg.get("min_temperature_when_ec")
        try:
            v = float(mte[e_old] if isinstance(mte, list) and e_old < len(mte) else mte)
            floor = v if v > 0 else 0.0
        except (TypeError, ValueError):
            pass
        t_k = times[k]
        if nxt is None:
            gap = times[-1] - t_k
            r = idle_temperature(t_now, None, gap, c, h, floor)
        else:
            d = 10.0
            try:
                d = float(delta[nxt[1]] if isinstance(delta, list) and nxt[1] < len(delta) else (delta or 10))
            except (TypeError, ValueError):
                pass
            t_next = float(mats[nxt[1]]["nozzle_temp"]) - d
            gap = times[nxt[0]] - t_k
            r = idle_temperature(t_now, t_next, gap, c, h, floor)
        if r is None:
            continue
        cool_to, lead = r
        tn = physical(cfg, e_old)
        if cool_to < t_now:
            cool[k] = ["M400", f"M104 T{tn} S{int(cool_to)} N0 C ;Multi extruder pre cooling"]
        if nxt is not None and lead is not None:
            t_heat = times[nxt[0]] - lead
            i = int(np.searchsorted(times, t_heat, side="right")) - 1
            i = min(max(i, k + 1), nxt[0])
            heat.setdefault(i, []).append(
                f"M104 T{tn} S{int(t_next)} N0 W ;Multi extruder pre heating")
    return cool, heat


# --------------------------------------------------------------------------
# Prime tower
# --------------------------------------------------------------------------

def place(bed, bbox, size, gap=25.0, areas=None, exclude=None):
    """Centre of a free square of 'size' beside the print (bbox: ((x0, y0),
    (x1, y1)), add-on coordinates), at least 'gap' from it, on the bed,
    reachable by every nozzle (areas: X ranges), outside the excluded
    corner. None when nothing fits."""
    bx, by = bed
    (x0, y0), (x1, y1) = bbox
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    half = size / 2 + 5.0
    cands = [(x1 + gap + size / 2, cy), (x0 - gap - size / 2, cy),
             (cx, y1 + gap + size / 2), (cx, y0 - gap - size / 2),
             (x1 + gap + size / 2, y1 + gap + size / 2), (x0 - gap - size / 2, y1 + gap + size / 2)]
    lo_x, hi_x = half, bx - half
    for a in areas or []:
        if a:
            lo_x, hi_x = max(lo_x, a[0] + half), min(hi_x, a[1] - half)
    for x, y in cands:
        if not (lo_x <= x <= hi_x and half <= y <= by - half):
            continue
        if exclude:
            ex = [p[0] for p in exclude]
            ey = [p[1] for p in exclude]
            if (x - half < max(ex) and x + half > min(ex) and y - half < max(ey) and y + half > min(ey)):
                continue
        return (float(x), float(y))
    return None


class PrimeTower:
    """A square tower, built layer by layer when a change needs it."""

    def __init__(self, centre, size, layer_h, first_h, width, prime_mm3, speed, travel):
        self.c = centre
        self.size = float(size)
        self.lh = float(layer_h)
        self.fh = float(first_h)
        self.w = float(width)
        self.prime = float(prime_mm3)
        self.speed = float(speed)
        self.travel = float(travel)
        self.top = 0.0               # height of the last layer printed
        self.n = 0                   # layers printed

    def _loop(self, z, inset):
        x, y = self.c
        r = self.size / 2 - inset
        return [(x - r, y - r, z), (x + r, y - r, z), (x + r, y + r, z), (x - r, y + r, z),
                (x - r, y - r, z)]

    def build(self, z_print, prime=True):
        """The moves that bring the tower up to z_print (its last layer at or
        below it) and prime on top: [(x, y, z, extrude: bool)]. The first
        point is a travel to the tower."""
        moves = []
        zs = []
        z = self.top
        while True:
            nz = self.fh if self.n == 0 and not zs else (z + self.lh)
            if nz > z_print + 1e-6 and (zs or self.n):
                break
            zs.append(nz)
            z = nz
            if nz >= z_print - 1e-6:
                break
        if not zs:
            zs = [self.top]          # already at height: prime on the top layer again
        for li, z in enumerate(zs):
            for inset in (self.w / 2, 1.5 * self.w):
                lp = self._loop(z, inset)
                moves.append((lp[0][0], lp[0][1], z, False))
                moves += [(px, py, pz, True) for px, py, pz in lp[1:]]
            if not (prime and li == len(zs) - 1):
                # a sparse diagonal keeps catch-up layers stiff
                r = self.size / 2 - 2 * self.w
                x, y = self.c
                a, b = ((x - r, y - r), (x + r, y + r)) if (self.n + li) % 2 else ((x - r, y + r), (x + r, y - r))
                moves.append((a[0], a[1], z, False))
                moves.append((b[0], b[1], z, True))
        if prime and self.prime > 0:
            # zig-zag lines across the inside until the prime volume is laid
            z = zs[-1]
            r = self.size / 2 - 2 * self.w
            x, y = self.c
            area = self.w * self.lh
            need = self.prime / max(area, 1e-6)          # mm of line
            done, k, row = 0.0, 0, y - r
            moves.append((x - r, row, z, False))
            while done < need and k < 400:
                xa, xb = (x - r, x + r) if k % 2 == 0 else (x + r, x - r)
                moves.append((xb, row, z, True))
                done += 2 * r
                row += self.w
                if row > y + r:
                    row = y - r
                    z = z                                  # stays on this layer
                moves.append((xb, row, z, True))
                done += self.w
                k += 1
            # wipe: run along the edge without extruding
            moves.append((x + self.size / 2 - self.w, y - self.size / 2 + self.w, z, False))
        self.top = zs[-1]
        self.n += len([z for z in zs if z > 0])
        return moves


def tower_gcode(moves, e_per_mm, speed, travel, zhop, retract, rs, ds, z_safe):
    """G-code for tower moves: up to z_safe, across, down, print, retract,
    up again. Returns (lines, extruded mm of filament, time s)."""
    out = []
    e_total, t = 0.0, 0.0
    if not moves:
        return out, 0.0, 0.0
    x0, y0, z0, _ = moves[0]
    out.append(f"G0 Z{z_safe:.3f} F1200 ; [TOWER] above the print")
    out.append(f"G0 X{x0:.3f} Y{y0:.3f} F{travel * 60:.0f}")
    out.append(f"G1 Z{z0:.3f} F1200")
    if retract > 0:
        out.append(f"G1 E{retract:.5f} F{ds * 60:.0f}")
    last = (x0, y0, z0)
    for x, y, z, ex in moves[1:]:
        d = math.dist(last, (x, y, z))
        if ex and d > 1e-6:
            e = d * e_per_mm
            e_total += e
            out.append(f"G1 X{x:.3f} Y{y:.3f} Z{z:.3f} E{e:.5f} F{speed * 60:.0f}")
            t += d / max(speed, 1e-6)
        elif d > 1e-6:
            out.append(f"G0 X{x:.3f} Y{y:.3f} Z{z:.3f} F{travel * 60:.0f}")
            t += d / max(travel, 1e-6)
        last = (x, y, z)
    if retract > 0:
        out.append(f"G1 E-{retract:.5f} F{rs * 60:.0f}")
    out.append(f"G0 Z{max(z_safe, last[2] + zhop):.3f} F1200 ; [TOWER] done")
    return out, e_total, t
