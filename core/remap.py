"""Point attributes -> print settings (0.17).

An attribute holds values in any range (a density 0..37, a curvature
-0.2..0.8, a label 0/1/2). Every mapping takes the values of the points the
lattice prints, spreads them to 0..1 between an input range (the values'
own min..max, or one the user sets), runs them through a curve (a colour
ramp in Blender, sampled into a lookup table) and scales the result to an
output range (flow x0.5..x1.5, a dwell of 0..2000 ms ...). Materials use the
ramp's markers instead: the band of the ramp a value falls in picks the
material.

numpy only (no bpy).
"""

import numpy as np

TARGETS = ("FLOW", "SPEED", "PAUSE", "MATERIAL")

# what a mapping starts with (output range, unit)
DEFAULTS = {
    "FLOW": (0.6, 1.4, "x"),
    "SPEED": (0.6, 1.4, "x"),
    "PAUSE": (0.0, 1500.0, "ms"),
}


def value_range(v, on=None):
    """(min, max, count) of the finite values (where on)."""
    v = np.asarray(v, float).reshape(-1)
    ok = np.isfinite(v)
    if on is not None:
        ok &= np.asarray(on, bool)
    if not ok.any():
        return 0.0, 0.0, 0
    return float(v[ok].min()), float(v[ok].max()), int(ok.sum())


def normalise(v, lo, hi):
    """v spread to 0..1 between lo and hi (clamped). lo > hi inverts; a
    zero-width range gives 0.5 (all the same value: the middle)."""
    v = np.asarray(v, float)
    if abs(hi - lo) < 1e-12:
        return np.where(np.isfinite(v), 0.5, 0.0)
    t = (v - lo) / (hi - lo)
    return np.clip(np.where(np.isfinite(t), t, 0.0), 0.0, 1.0)


def curve(t, lut=None):
    """t (0..1) through a lookup table sampled evenly over 0..1 (None:
    straight)."""
    t = np.asarray(t, float)
    if lut is None or len(lut) < 2:
        return t
    lut = np.asarray(lut, float)
    return np.interp(t, np.linspace(0.0, 1.0, len(lut)), lut)


def to_output(t, out_lo, out_hi):
    return out_lo + np.asarray(t, float) * (out_hi - out_lo)


def map_values(v, lo, hi, lut, out_lo, out_hi):
    """The whole value mapping: input range -> curve -> output range."""
    return to_output(curve(normalise(v, lo, hi), lut), out_lo, out_hi)


def bands(t, positions, labels):
    """The label of the ramp band each t falls in: band k runs from
    positions[k] to the next marker (sorted); below the first marker the
    first band. positions / labels: one per marker."""
    pos = np.asarray(positions, float)
    lab = np.asarray(labels)
    if len(pos) == 0:
        return np.zeros(np.shape(t), int)
    order = np.argsort(pos, kind="stable")
    pos, lab = pos[order], lab[order]
    k = np.searchsorted(pos, np.asarray(t, float), side="right") - 1
    return lab[np.clip(k, 0, len(pos) - 1)]


def even_markers(n):
    """n markers spread evenly: the first at 0, band k from k/n."""
    n = max(int(n), 1)
    return [k / n for k in range(n)]


def nearest_colour(colours, palette):
    """For each colour (RGB), the index of the nearest palette colour."""
    c = np.asarray(colours, float).reshape(-1, 3)
    p = np.asarray(palette, float).reshape(-1, 3)
    if not len(p):
        return np.zeros(len(c), int)
    d = ((c[:, None, :] - p[None, :, :]) ** 2).sum(axis=2)
    return d.argmin(axis=1)


def describe(positions, labels, lo, hi, names):
    """Human text per band: 'lo..hi -> name' in the attribute's own units."""
    pos = np.asarray(positions, float)
    order = np.argsort(pos, kind="stable")
    pos = pos[order]
    lab = [labels[i] for i in order]
    out = []
    for k in range(len(pos)):
        a = 0.0 if k == 0 else pos[k]
        b = 1.0 if k + 1 == len(pos) else pos[k + 1]
        va, vb = lo + a * (hi - lo), lo + b * (hi - lo)
        nm = names[lab[k]] if 0 <= lab[k] < len(names) else f"material {lab[k]}"
        out.append((va, vb, lab[k], nm))
    return out
