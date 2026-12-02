"""Pictures for the sidebar, drawn with numpy and shown as icons.

Panels cannot draw, but an icon can be any image (the Path Systems trick):
every graph is a square image in a preview collection, keyed by what it
shows, so it is only drawn again when that changes. Rows run bottom to top.
"""

import math

import bpy.utils.previews
import numpy as np

from ..core import strokefont

SIZE = 128
MOST = 240
# the neutral colours follow the Blender theme (theme(), 0.19): lists, so the
# default arguments that hold them change with them
PANEL = [0.11, 0.11, 0.12, 1.0]
GRID = [0.22, 0.22, 0.24, 1.0]
WHITE = [0.92, 0.92, 0.92, 1.0]
DIM = [0.45, 0.45, 0.48, 1.0]
WARN = (0.95, 0.30, 0.25, 1.0)
# drawing resolution: pictures are designed in fixed pixels (SIZE, BIG) and
# drawn PX times finer, as large as they are shown (0.19)
PX = [1.0]

COLOURS = {
    "PRINTER": (0.62, 0.62, 0.70, 1.0),
    "ANALYZE": (0.25, 0.60, 0.98, 1.0),
    "SETTINGS": (0.15, 0.80, 0.78, 1.0),
    "SLICE": (0.38, 0.82, 0.36, 1.0),
    "MODIFY": (0.96, 0.78, 0.22, 1.0),
    "PREVIEW": (0.98, 0.56, 0.20, 1.0),
    "EXPORT": (0.94, 0.33, 0.42, 1.0),
}

_collection = None
_order = []


def register():
    global _collection
    _collection = bpy.utils.previews.new()


def unregister():
    global _collection
    if _collection is not None:
        bpy.utils.previews.remove(_collection)
    _collection = None
    _order.clear()


def _mix(a, b, t):
    return [a[i] + (b[i] - a[i]) * t for i in range(3)] + [1.0]


def theme():
    """The neutral colours from the Blender theme: the panel's background,
    lines and lettering between it and the text colour (dark and light
    themes alike)."""
    try:
        t = bpy.context.preferences.themes[0].user_interface
        back = list(t.panel_back)[:3]
        ink = list(t.wcol_regular.text)[:3]
    except Exception:
        back, ink = [0.239, 0.239, 0.239], [0.902, 0.902, 0.902]
    PANEL[:] = back + [1.0]
    GRID[:] = _mix(back, ink, 0.10)
    DIM[:] = _mix(back, ink, 0.42)
    WHITE[:] = _mix(back, ink, 0.95)
    INK[:] = _mix(back, ink, 0.85)
    FAINT[:] = _mix(back, ink, 0.30)
    return tuple(round(x, 3) for x in back + ink)


def to_alpha(img, back):
    """Colour to alpha: the background colour becomes transparent, every
    other colour the most transparent colour that looks the same over it
    (anti-aliased edges stay smooth over any background)."""
    C = img[..., :3]
    B = np.asarray(back[:3], np.float32)
    up = np.where(C > B, (C - B) / np.maximum(1.0 - B, 1e-6), 0.0)
    dn = np.where(C < B, (B - C) / np.maximum(B, 1e-6), 0.0)
    a = np.clip(np.maximum(up, dn).max(axis=2), 0.0, 1.0)
    out = np.where(a[..., None] > 1e-4, (C - B) / np.maximum(a[..., None], 1e-4) + B, 0.0)
    a = a * img[..., 3]
    # Blender draws icon pixels as premultiplied alpha
    img[..., :3] = np.clip(out, 0.0, 1.0) * a[..., None]
    img[..., 3] = a
    return img


def icon(key, draw, px=1.0, clear=False):
    """The picture under key (drawn once). px: drawn that many times finer;
    clear: on a transparent background in the theme's colours."""
    if _collection is None:
        return 0
    key = f"{key} @{px:.2f}{' c' if clear else ''}"
    known = _collection.get(key)
    if known is not None:
        return known.icon_id
    if clear:
        theme()
    PX[0] = px
    try:
        picture = np.ascontiguousarray(draw(), np.float32)
        if clear:
            picture = to_alpha(picture, PANEL)
    except Exception:
        import traceback
        traceback.print_exc()
        picture = canvas()
    finally:
        PX[0] = 1.0
    preview = _collection.new(key)
    preview.image_size = (picture.shape[1], picture.shape[0])
    preview.image_pixels_float = picture.ravel()
    _order.append(key)
    while len(_order) > MOST:
        _collection.pop(_order.pop(0), None)
    return preview.icon_id


# --------------------------------------------------------------------------
# Primitives
# --------------------------------------------------------------------------

def canvas(size=SIZE, colour=PANEL, grid=True):
    """A square picture, 'size' design pixels (PX times as many real ones)."""
    size = int(round(size * PX[0]))
    image = np.empty((size, size, 4), np.float32)
    image[:] = colour
    if grid:
        for at in (0.25, 0.5, 0.75):
            spot = int(at * size)
            image[spot, :] = GRID
            image[:, spot] = GRID
    return image


def bars(image, heights, colour, colours=None, root=True):
    size = image.shape[0]
    h = np.asarray(heights, np.float64)
    if h.size == 0:
        return
    top = max(float(h.max()), 1e-12)
    shown = (np.sqrt(h / top) if root else h / top) * (size - 3)
    cols = np.minimum(np.arange(size) * len(h) // size, len(h) - 1)
    rows = np.arange(size)[:, None]
    fill = rows <= shown[cols][None, :]
    if colours is None:
        image[..., :3][fill] = colour[:3]
    else:
        c = np.asarray(colours)[cols][:, :3]
        img = image[..., :3]
        for x in range(size):
            img[fill[:, x], x] = c[x]


def curve(image, ys, colour, width=2):
    size = image.shape[0]
    ys = np.clip(np.asarray(ys, np.float64), 0.0, 1.0)
    if len(ys) < 2:
        return
    at = np.interp(np.arange(size * 4) / (size * 4 - 1), np.linspace(0, 1, len(ys)), ys) * (size - 1)
    cols = np.arange(size * 4) // 4
    for off in range(-(width // 2), width - width // 2):
        rows = np.clip(np.round(at).astype(np.int64) + off, 0, size - 1)
        image[rows, cols] = colour


def area_fill(image, ys, colour, amount=0.35):
    size = image.shape[0]
    ys = np.clip(np.asarray(ys, np.float64), 0, 1)
    at = np.interp(np.arange(size) / (size - 1), np.linspace(0, 1, len(ys)), ys) * (size - 1)
    rows = np.arange(size)[:, None]
    fill = rows <= at[None, :]
    img = image[..., :3]
    img[fill] = img[fill] * (1 - amount) + np.array(colour[:3]) * amount


def hline(image, y, colour, width=1):
    size = image.shape[0]
    r = int(np.clip(y, 0, 1) * (size - 1))
    image[max(r - width // 2, 0):r + width - width // 2] = colour


def vline(image, x, colour, width=1):
    size = image.shape[0]
    c = int(np.clip(x, 0, 1) * (size - 1))
    image[:, max(c - width // 2, 0):c + width - width // 2] = colour


def rect(image, x0, y0, x1, y1, colour, fill=True, width=1):
    size = image.shape[0]
    a = [int(np.clip(v, 0, 1) * (size - 1)) for v in (x0, y0, x1, y1)]
    xa, ya, xb, yb = min(a[0], a[2]), min(a[1], a[3]), max(a[0], a[2]), max(a[1], a[3])
    if fill:
        image[ya:yb + 1, xa:xb + 1] = colour
    else:
        image[ya:ya + width, xa:xb + 1] = colour
        image[yb - width + 1:yb + 1, xa:xb + 1] = colour
        image[ya:yb + 1, xa:xa + width] = colour
        image[ya:yb + 1, xb - width + 1:xb + 1] = colour


def scatter(image, xs, ys, colour, density=False):
    size = image.shape[0]
    xs = np.clip(np.asarray(xs) * (size - 1), 0, size - 1).astype(int)
    ys = np.clip(np.asarray(ys) * (size - 1), 0, size - 1).astype(int)
    if not density:
        image[ys, xs] = colour
        return
    cnt = np.zeros((size, size))
    np.add.at(cnt, (ys, xs), 1)
    t = np.clip(np.log1p(cnt) / max(np.log1p(cnt).max(), 1e-9), 0, 1)[..., None]
    on = cnt > 0
    img = image[..., :3]
    img[on] = (np.array(DIM[:3]) * (1 - t[on]) + np.array(colour[:3]) * t[on])


def badge(text, colour, ink=(0.06, 0.06, 0.07, 1.0)):
    """A round, coloured badge with a thin technical number or letter."""
    size = 64
    image = np.zeros((size, size, 4), np.float32)
    cov = _coverage((size, size), np.array([[size / 2 - 0.5, size / 2 - 0.5]]), size / 2 - 1.5)
    image[..., :3] = colour[:3]
    image[..., 3] = cov
    t = str(text)
    cap = 30.0 if len(t) == 1 else 22.0
    segs = strokefont.segments(t, cap, align="center")
    segs = segs + np.array([size / 2 - 0.5, size / 2 - 0.5 - cap / 2])
    _stroke(image, segs, ink, 4.6 if len(t) == 1 else 3.6)
    return image


GLYPH_COLOURS = {
    "FILAMENT": (0.72, 0.52, 0.92, 1.0),
    "ADHESION": (0.30, 0.78, 0.70, 1.0),
    "SPEEDS": (0.96, 0.70, 0.24, 1.0),
    "RETRACT": (0.92, 0.42, 0.56, 1.0),
    "WIRE": (0.36, 0.86, 0.52, 1.0),
    "SUPPORT": (0.52, 0.64, 0.92, 1.0),
    "MIX": (0.98, 0.56, 0.26, 1.0),
    "ADAPTIVE": (0.98, 0.84, 0.30, 1.0),
    "DENSITY": (0.55, 0.80, 0.98, 1.0),
}


def glyph(kind, colour=None, ink=(0.06, 0.06, 0.07, 1.0)):
    """A rounded, coloured tile with a thin pictogram: the icon of a
    sub-panel (same look as the numbered step badges)."""
    colour = colour or GLYPH_COLOURS.get(kind, WHITE)
    size = 64
    img = np.zeros((size, size, 4), np.float32)
    img[..., :3] = colour[:3]
    # rounded square
    r, a, b = 12.0, 3.0, size - 4.0
    t = np.linspace(0, math.pi / 2, 8)
    corners = [(b - r, b - r, 0), (a + r, b - r, 1), (a + r, a + r, 2), (b - r, a + r, 3)]
    pts = []
    for cx, cy, q in corners:
        for u in t + q * math.pi / 2:
            pts.append((cx + r * math.cos(u), cy + r * math.sin(u)))
    tile = np.zeros((size, size, 4), np.float32)
    fill_poly(tile, np.array(pts), (1, 1, 1, 1))
    img[..., 3] = tile[..., 0]
    lw = 3.6
    P = lambda *xy: np.array(xy, float).reshape(-1, 2)   # noqa: E731
    if kind == "FILAMENT":                       # a spool with a tail
        ang = np.linspace(0, 2 * math.pi, 40)
        polyline(img, np.column_stack([32 + 16 * np.cos(ang), 34 + 16 * np.sin(ang)]), ink, lw, True)
        polyline(img, np.column_stack([32 + 5 * np.cos(ang), 34 + 5 * np.sin(ang)]), ink, lw, True)
        polyline(img, P(46, 26, 52, 14, 54, 10), ink, lw)
    elif kind == "ADHESION":                     # part, brim, skirt
        polyline(img, P(26, 26, 38, 26, 38, 38, 26, 38), ink, lw, True)
        polyline(img, P(20, 20, 44, 20, 44, 44, 20, 44), ink, lw * 0.75, True)
        polyline(img, P(12, 12, 52, 12, 52, 52, 12, 52), ink, lw * 0.75, True, dash=4.0)
    elif kind == "SPEEDS":                       # a gauge
        ang = np.linspace(math.radians(200), math.radians(-20), 30)
        polyline(img, np.column_stack([32 + 19 * np.cos(ang), 26 + 19 * np.sin(ang)]), ink, lw)
        polyline(img, P(32, 26, 44, 40), ink, lw)
        dots(img, P(32, 26), ink, 4.0)
    elif kind == "RETRACT":                      # lift, travel, drop
        polyline(img, P(12, 18, 12, 44, 52, 44, 52, 22), ink, lw)
        polyline(img, P(45, 29, 52, 20, 59, 29), ink, lw)
        polyline(img, P(6, 18, 22, 18), ink, lw)
    elif kind == "WIRE":                         # two rings, a zig-zag between
        polyline(img, P(10, 14, 54, 14), ink, lw)
        polyline(img, P(10, 48, 54, 48), ink, lw)
        polyline(img, P(12, 14, 20, 48, 28, 14, 36, 48, 44, 14, 52, 48), ink, lw * 0.75)
    elif kind == "SUPPORT":                      # a slab on pillars
        polyline(img, P(10, 48, 54, 48), ink, lw * 1.3)
        for x in (16, 26, 38, 48):
            polyline(img, P(x, 42, x, 12), ink, lw * 0.7)
        polyline(img, P(10, 10, 54, 10), ink, lw * 0.7)
    elif kind == "TREE":                         # a branching tree under a slab
        polyline(img, P(10, 50, 54, 50), ink, lw * 1.3)
        polyline(img, P(32, 10, 32, 26, 18, 44), ink, lw * 0.8)
        polyline(img, P(32, 26, 46, 44), ink, lw * 0.8)
        polyline(img, P(32, 30, 32, 44), ink, lw * 0.8)
    elif kind == "ADAPTIVE":                     # thick layers, thin where it leans
        for y in (12, 22, 32):
            polyline(img, P(10, y, 34, y), ink, lw * 1.25)
        for y in range(12, 36, 3):
            polyline(img, P(36, y, 36 + (y - 12) * 0.8, y), ink, lw * 0.45)
        polyline(img, P(10, 44, 54, 44), ink, lw * 1.25)
        polyline(img, P(10, 52, 54, 52), ink, lw * 1.25)
    elif kind == "DENSITY":                      # a net, denser to the right
        polyline(img, P(10, 12, 54, 12), ink, lw * 0.7)
        polyline(img, P(10, 52, 54, 52), ink, lw * 0.7)
        polyline(img, P(10, 12, 18, 52, 26, 12), ink, lw * 0.6)
        polyline(img, P(34, 32, 54, 32), ink, lw * 0.6)
        polyline(img, P(26, 12, 30, 32, 34, 12, 38, 32, 42, 12, 46, 32, 50, 12), ink, lw * 0.5)
        polyline(img, P(30, 32, 34, 52, 38, 32, 42, 52, 46, 32, 50, 52, 54, 32), ink, lw * 0.5)
    elif kind == "MIX":                          # half solid, half wire
        for y in range(14, 50, 5):
            polyline(img, P(10, y, 30, y), ink, lw * 0.6)
        polyline(img, P(34, 14, 54, 14), ink, lw * 0.8)
        polyline(img, P(34, 48, 54, 48), ink, lw * 0.8)
        polyline(img, P(34, 14, 42, 48, 48, 14, 54, 48), ink, lw * 0.6)
    return img


def wire_pattern(pattern, rings=True, ends=True):
    """Three ring heights seen from the side, the strut net between them:
    every strut stands on an apex of the height below. rings: the middle
    ring is printed; ends: the bottom and top ones (no rings at all: off)."""
    img = canvas(grid=False)
    h, wd = img.shape[0], img.shape[1]
    ring = (0.15, 0.80, 0.80, 1.0)
    ys = [h * 0.2, h * 0.5, h * 0.8]          # (rows go up)
    x0, x1 = wd * 0.06, wd * 0.94
    for i, y in enumerate(ys):
        if (rings if i == 1 else ends):
            polyline(img, np.array([[x0, y], [x1, y]]), ring, 3.0)
    n = 5 if pattern == "ZIGZAG" else 6
    pitch = (x1 - x0) / n
    lean = pitch * 0.35
    feet = x0 + pitch * (np.arange(n + 2) - 0.5)
    for k in range(2):
        yb, yt = ys[k], ys[k + 1]
        sh = {"TWISTED": lean, "DIAMOND": lean * (-1 if k % 2 == 0 else 1),
              "ZIGZAG": pitch / 2}.get(pattern, 0.0)
        ap = feet + sh
        pts = []
        # a height leaning back runs its diagonals the other way
        pairs = list(zip(feet, ap))
        for f, a in (pairs[::-1] if sh < 0 else pairs):
            pts += [[f, yb], [a, yt]]
        P_ = np.array(pts, float)
        inside = (P_[:, 0] >= x0 - 1) & (P_[:, 0] <= x1 + 1)
        # whole strands only: cut at the picture's sides
        first = int(np.argmax(inside))
        last = len(inside) - int(np.argmax(inside[::-1]))
        P_ = P_[first:last]
        if len(P_) >= 2:
            polyline(img, P_, (0.30, 0.85, 0.55, 1.0), 2.2)
            up = P_[:, 1] > (yb + yt) / 2
            dots(img, P_[up], (0.95, 0.85, 0.30, 1.0), 2.6)
        feet = ap
    return img


def ramp_colours(t):
    from .draw import ramp
    return np.column_stack([ramp(t), np.ones(len(np.atleast_1d(t)))])


# --------------------------------------------------------------------------
# The graphs
# --------------------------------------------------------------------------

def bed_top(bed_x, bed_y, exclude, pts_xy=None, bbox=None, colour=COLOURS["PRINTER"]):
    """The bed from above: plate, purge corner, and the model on it."""
    img = canvas(grid=False)
    span = max(bed_x, bed_y)
    ox = (1 - bed_x / span) / 2
    oy = (1 - bed_y / span) / 2
    def X(x):
        return ox + x / span * 0.94 + 0.03
    def Y(y):
        return oy + y / span * 0.94 + 0.03
    rect(img, X(0), Y(0), X(bed_x), Y(bed_y), (0.17, 0.18, 0.20, 1))
    for gx in np.arange(50, bed_x, 50):
        vline_seg(img, X(gx), Y(0), Y(bed_y), GRID)
    for gy in np.arange(50, bed_y, 50):
        hline_seg(img, Y(gy), X(0), X(bed_x), GRID)
    rect(img, X(0), Y(0), X(bed_x), Y(bed_y), (0.6, 0.62, 0.7, 1), fill=False)
    if exclude:
        xs = [p[0] for p in exclude]
        ys = [p[1] for p in exclude]
        rect(img, X(min(xs)), Y(min(ys)), X(max(xs)), Y(max(ys)), (0.7, 0.2, 0.18, 1))
    if pts_xy is not None and len(pts_xy):
        scatter(img, X(pts_xy[:, 0]), Y(pts_xy[:, 1]), colour, density=True)
        outside = ((pts_xy[:, 0] < 0) | (pts_xy[:, 0] > bed_x) |
                   (pts_xy[:, 1] < 0) | (pts_xy[:, 1] > bed_y))
        if outside.any():
            scatter(img, np.clip(X(pts_xy[outside, 0]), 0, 1), np.clip(Y(pts_xy[outside, 1]), 0, 1), WARN)
    elif bbox is not None:
        (x0, y0), (x1, y1) = bbox
        inside = x0 >= 0 and y0 >= 0 and x1 <= bed_x and y1 <= bed_y
        rect(img, X(x0), Y(y0), X(x1), Y(y1), colour if inside else WARN, fill=False, width=2)
    return img


def vline_seg(img, x, y0, y1, colour):
    s = img.shape[0]
    c = int(np.clip(x, 0, 1) * (s - 1))
    a, b = sorted((int(np.clip(y0, 0, 1) * (s - 1)), int(np.clip(y1, 0, 1) * (s - 1))))
    img[a:b + 1, c] = colour


def hline_seg(img, y, x0, x1, colour):
    s = img.shape[0]
    r = int(np.clip(y, 0, 1) * (s - 1))
    a, b = sorted((int(np.clip(x0, 0, 1) * (s - 1)), int(np.clip(x1, 0, 1) * (s - 1))))
    img[r, a:b + 1] = colour


def section_profile(zs, areas, colour=COLOURS["ANALYZE"]):
    """Cross-section area (across) against height (up)."""
    img = canvas()
    a = np.asarray(areas, float)
    if not len(a):
        return img
    top = max(a.max(), 1e-9)
    size = img.shape[0]
    rows = np.linspace(0, 1, size)
    w = np.interp(rows, np.linspace(0, 1, len(a)), a / top) * 0.9
    for r in range(size):
        c = int(w[r] * (size - 1))
        img[r, :c + 1, :3] = np.array(colour[:3]) * 0.55
        img[r, c:c + 2] = colour
    return img


def overhang_hist(hist, limit_deg, colour=COLOURS["ANALYZE"]):
    """Surface area by angle from straight down (0) to straight up (180).
    Bars left of the limit line are overhangs."""
    img = canvas()
    h = np.asarray(hist, float)
    if not len(h) or h.max() <= 0:
        return img
    centers = (np.arange(len(h)) + 0.5) * 180.0 / len(h)
    cols = np.array([WARN if c < 90 - limit_deg else colour for c in centers])
    bars(img, h, colour, colours=cols)
    vline(img, (90 - limit_deg) / 180.0, WHITE)
    return img


def line_section(width, height, layer_count=3, colour=COLOURS["SETTINGS"]):
    """Extrusion cross-section: stacked lines, as wide and tall as set."""
    img = canvas(grid=False)
    size = img.shape[0]
    scale = 0.8 / max(width * 1.2, height * layer_count, 1e-6)
    cy = 0.12
    yy, xx = np.mgrid[0:size, 0:size] / (size - 1.0)
    for i in range(layer_count):
        for j in (-1, 0, 1):
            cx = 0.5 + j * width * scale
            hw = width * scale / 2
            hh = height * scale / 2
            yc = cy + hh + i * height * scale
            # stadium: rectangle with round ends
            r = hh
            dx = np.maximum(np.abs(xx - cx) - (hw - r), 0)
            inside = dx ** 2 + (yy - yc) ** 2 <= r ** 2
            shade = 0.55 + 0.45 * (i + 1) / layer_count
            img[inside, :3] = np.array(colour[:3]) * shade * (1.0 if j == 0 else 0.6)
    hline(img, cy, GRID)
    return img


def layer_times(lt, min_t, colour=COLOURS["SLICE"]):
    img = canvas()
    lt = np.asarray(lt, float)
    if not len(lt):
        return img
    n = min(len(lt), 128)
    idx = np.linspace(0, len(lt) - 1, n).astype(int)
    v = lt[idx]
    top = max(v.max(), min_t, 1e-9)
    cols = np.array([WARN if (x < min_t and min_t > 0) else colour for x in v])
    bars(img, v / top, colour, colours=cols, root=False)
    if min_t > 0:
        hline(img, min_t / top * (img.shape[0] - 3) / img.shape[0], WHITE)
    return img


def histogram(values, lo, hi, colour, bins=32, marks=()):
    img = canvas()
    v = np.asarray(values, float)
    if not len(v) or hi <= lo:
        return img
    h, _ = np.histogram(np.clip(v, lo, hi), bins=bins, range=(lo, hi))
    t = (np.arange(bins) + 0.5) / bins
    bars(img, h, colour, colours=ramp_colours(t))
    for m, c in marks:
        vline(img, (m - lo) / (hi - lo), c)
    return img


def gauge(share, colour, warn=1.0):
    img = canvas()
    size = img.shape[0]
    level = int(np.clip(share, 0, 1) * (size - 1))
    use = WARN if share >= warn else colour
    img[:level, 16:-16, :3] = use[:3]
    if warn < 1.0:
        hline(img, warn, WHITE)
    return img


def side_view(pos, printing, colour, axis=0):
    """The printed path from the front (axis 0: X across) or side (1: Y)."""
    img = canvas(grid=False)
    if pos is None or len(pos) < 2:
        return img
    p = pos[printing]
    if len(p) == 0:
        return img
    if len(p) > 200000:
        p = p[:: len(p) // 200000 + 1]
    u = p[:, axis]
    z = p[:, 2]
    lo_u, hi_u = u.min(), u.max()
    lo_z, hi_z = z.min(), z.max()
    span = max(hi_u - lo_u, hi_z - lo_z, 1e-6) * 1.08
    cu = (lo_u + hi_u) / 2
    x = 0.5 + (u - cu) / span
    y = 0.04 + (z - lo_z) / span
    scatter(img, x, y, colour, density=True)
    return img


def pattern_curve(values, colour=COLOURS["MODIFY"]):
    img = canvas()
    hline(img, 0.5, DIM)
    curve(img, values, colour)
    return img


def mask_hist(m, colour=COLOURS["MODIFY"]):
    img = canvas()
    m = np.asarray(m, float)
    if not len(m):
        return img
    h, _ = np.histogram(np.clip(m, 0, 1), bins=24, range=(0, 1))
    bars(img, h, colour)
    return img


def where_graph(info, mats=(), colour=COLOURS["MODIFY"], w=256, h=112):
    w, h = int(round(w * PX[0])), int(round(h * PX[0]))
    """The Where of an effect (0.18), wide and low: a histogram of the
    source values over the input range; bars in the material each value
    prints in (Material effects on the same source; unchanged = material 0) or
    shaded by the weight, the weight curve on top, vertical lines where a
    material starts or the weight starts / is full / reaches the threshold."""
    img = np.empty((h, w, 4), np.float32)
    img[:] = PANEL
    for at in (0.25, 0.5, 0.75):
        img[:, int(at * (w - 1))] = GRID
    img[int(0.5 * (h - 1)), :] = GRID
    vals = np.asarray(info.get("values", ()), float)
    a, b = info.get("span", (0.0, 1.0))
    bins = 64
    if len(vals) and b > a:
        hist, _ = np.histogram(np.clip(vals, a, b), bins=bins, range=(a, b))
        top = max(float(hist.max()), 1.0)
        tall = np.sqrt(hist / top) * (h - 4)
        cols = np.minimum(np.arange(w) * bins // w, bins - 1)
        centre = (cols + 0.5) / bins
        bands = info.get("bands")
        cv = np.asarray(info.get("curve", ()), float)
        if bands is not None:
            k = np.minimum((centre * len(bands)).astype(int), len(bands) - 1)
            cc = []
            for i in k:
                mi = bands[i] if bands[i] is not None else 0   # unchanged: the default
                if mi >= len(mats):
                    cc.append((0.42, 0.42, 0.45))
                else:
                    cc.append(tuple(mats[mi])[:3])
            cc = np.asarray(cc, np.float32)
        else:
            wt = np.interp(centre, np.linspace(0, 1, len(cv)), np.clip(cv, 0, 1)) if len(cv)                 else np.ones(w)
            base = np.asarray(colour[:3], np.float32)
            cc = (0.3 + 0.7 * wt)[:, None] * base[None, :]
        rows = np.arange(h)[:, None]
        fill = rows <= tall[cols][None, :]
        for x in range(w):
            img[fill[:, x], x, :3] = cc[x]
        if bands is None and len(cv) > 1:
            ys = np.interp(np.arange(w) / (w - 1), np.linspace(0, 1, len(cv)), np.clip(cv, 0, 1))
            yy = np.clip(np.round(ys * (h - 3)).astype(int) + 1, 0, h - 1)
            for x in range(w):
                img[yy[x], x] = WHITE
                if yy[x] + 1 < h:
                    img[yy[x] + 1, x] = WHITE
    for x, c in info.get("lines", ()):
        cx = int(np.clip(x, 0, 1) * (w - 1))
        img[:, max(cx - 1, 0):cx + 1] = c
    return img


# --------------------------------------------------------------------------
# Line drawings (pixel coordinates, y up)
# --------------------------------------------------------------------------

BIG = 256
INK = [0.80, 0.82, 0.86, 1.0]
FAINT = [0.36, 0.37, 0.41, 1.0]
GOOD = (0.40, 0.85, 0.45, 1.0)
MARK = (0.98, 0.78, 0.22, 1.0)
_DISC = {}


def _disc(r):
    if r not in _DISC:
        rr = int(math.ceil(r))
        yy, xx = np.mgrid[-rr:rr + 1, -rr:rr + 1]
        m = xx * xx + yy * yy <= r * r + 0.25
        _DISC[r] = (xx[m], yy[m])
    return _DISC[r]


def _coverage(shape, pts, r, step=None):
    """Anti-aliased coverage (0..1, per pixel) of discs of radius r at the
    float points pts (n,2). Pixel (i, j) has its centre at x = i, y = j."""
    h, w = shape[:2]
    cov = np.zeros(h * w, np.float32)
    pts = np.asarray(pts, float).reshape(-1, 2)
    if len(pts) == 0:
        return cov.reshape(h, w)
    R = int(math.ceil(r + 1.0))
    oy, ox = np.mgrid[-R:R + 1, -R:R + 1]
    ox, oy = ox.ravel(), oy.ravel()
    base = np.round(pts).astype(np.int64)
    for k in range(0, len(pts), 20000):            # keep memory small
        bp = base[k:k + 20000]
        fp = pts[k:k + 20000]
        X = bp[:, 0][:, None] + ox[None, :]
        Y = bp[:, 1][:, None] + oy[None, :]
        d = np.hypot(X - fp[:, 0][:, None], Y - fp[:, 1][:, None])
        c = np.clip(r + 0.5 - d, 0.0, 1.0)
        ok = (X >= 0) & (X < w) & (Y >= 0) & (Y < h) & (c > 0)
        np.maximum.at(cov, (Y[ok] * w + X[ok]), c[ok].astype(np.float32))
    return cov.reshape(h, w)


def _blend(img, cov, colour, alpha=1.0):
    a = (cov * alpha)[..., None]
    img[..., :3] = img[..., :3] * (1 - a) + np.array(colour[:3], np.float32) * a


def _sample_segments(segs, step=0.3, dash=0.0):
    """Points along segments (m,2,2) every 'step' px (dashes skip)."""
    segs = np.asarray(segs, float).reshape(-1, 2, 2)
    if len(segs) == 0:
        return np.zeros((0, 2))
    d = segs[:, 1] - segs[:, 0]
    L = np.hypot(d[:, 0], d[:, 1])
    n = np.maximum(np.ceil(L / step).astype(np.int64), 1)
    sid = np.repeat(np.arange(len(segs)), n + 1)
    k = np.arange(int((n + 1).sum())) - np.repeat(np.cumsum(n + 1) - (n + 1), n + 1)
    t = k / n[sid]
    q = segs[sid, 0] + d[sid] * t[:, None]
    if dash > 0:
        start = np.concatenate([[0.0], np.cumsum(L)[:-1]])
        s_ = start[sid] + L[sid] * t
        q = q[(s_ // dash) % 2 == 0]
    return q


def design(img):
    """(width, height) of a picture in design pixels."""
    return img.shape[1] / PX[0], img.shape[0] / PX[0]


def _stroke(img, segs, colour, width=1.0, alpha=1.0, dash=0.0):
    k = PX[0]
    pts = _sample_segments(np.asarray(segs, float) * k, 0.3, dash * k)
    if len(pts):
        _blend(img, _coverage(img.shape, pts, max(width * 0.5 * k, 0.35)), colour, alpha)


def dots(img, pts, colour, r=0.6, alpha=1.0):
    """An anti-aliased disc of radius r (px) at every point (n,2)."""
    if len(pts) == 0:
        return
    _blend(img, _coverage(img.shape, np.asarray(pts, float) * PX[0], r * PX[0]), colour, alpha)


def polyline(img, pts, colour, width=1.0, closed=False, alpha=1.0, dash=0.0):
    pts = np.asarray(pts, float)
    if len(pts) < 2:
        return
    if closed:
        pts = np.vstack([pts, pts[:1]])
    _stroke(img, np.stack([pts[:-1], pts[1:]], axis=1), colour, width, alpha, dash)


def fill_poly(img, pts, colour, alpha=1.0):
    """Filled polygon, anti-aliased (4 samples per pixel)."""
    from ..core.polygons import points_in_polygon
    pts = np.asarray(pts, float) * PX[0]
    h, w = img.shape[:2]
    x0, y0 = np.floor(pts.min(axis=0)).astype(int) - 1
    x1, y1 = np.ceil(pts.max(axis=0)).astype(int) + 1
    x0, y0 = max(x0, 0), max(y0, 0)
    x1, y1 = min(x1, w - 1), min(y1, h - 1)
    if x1 < x0 or y1 < y0:
        return
    yy, xx = np.mgrid[y0:y1 + 1, x0:x1 + 1]
    cov = np.zeros(yy.shape, np.float32)
    for dx, dy in ((-0.25, -0.25), (0.25, -0.25), (-0.25, 0.25), (0.25, 0.25)):
        q = np.column_stack([xx.ravel() + dx, yy.ravel() + dy])
        cov += points_in_polygon(q, pts).reshape(yy.shape) * 0.25
    sub = img[y0:y1 + 1, x0:x1 + 1]
    _blend(sub, cov, colour, alpha)


def text(img, s, x, y, colour=INK, size=7.0, align="left", width=1.0, bg=None):
    """Technical single-stroke lettering; (x, y) is the baseline start (or
    centre / right end), size the cap height in px."""
    segs = strokefont.segments(str(s), size, align)
    if not len(segs):
        return
    segs = segs + np.array([x, y])
    if bg is not None:
        lo = (segs.reshape(-1, 2).min(axis=0) - 2.5) * PX[0]
        hi = (segs.reshape(-1, 2).max(axis=0) + 2.5) * PX[0]
        h_, w_ = img.shape[:2]
        img[max(int(lo[1]), 0):min(int(hi[1]) + 1, h_), max(int(lo[0]), 0):min(int(hi[0]) + 1, w_)] = bg
    _stroke(img, segs, colour, width)


def text3d(img, P, s, origin, u, v, size, colour=INK, width=1.0, align="left", alpha=1.0):
    """Lettering lying in a plane of the drawing: u = reading direction,
    v = up direction (unit 3D vectors), size = cap height in model units."""
    segs = strokefont.segments(str(s), size, align)
    if not len(segs):
        return
    q = segs.reshape(-1, 2)
    o = np.asarray(origin, float)
    p3 = o[None, :] + q[:, :1] * np.asarray(u, float)[None, :] + q[:, 1:] * np.asarray(v, float)[None, :]
    _stroke(img, P(p3).reshape(-1, 2, 2), colour, width, alpha)


def marker(img, n, x, y, colour=MARK, r=6.5):
    """A numbered circle (the same numbers stand in front of the settings)."""
    dots(img, [(x, y)], PANEL, r + 1.2)
    dots(img, [(x, y)], colour, r)
    t = str(n)
    text(img, t, x, y - 3.5, (0.07, 0.07, 0.08, 1.0), 7.0, align="center", width=1.25)


def leader(img, x0, y0, x1, y1, colour=MARK):
    polyline(img, [(x0, y0), (x1, y1)], colour, 0.9, alpha=0.85)


class Iso:
    """Isometric projection fitted into the image."""

    def __init__(self, lo, hi, size=BIG, margin=26, bottom=None):
        self.c30 = math.cos(math.radians(30))
        self.s30 = math.sin(math.radians(30))
        corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1])
                            for z in (lo[2], hi[2])], float)
        uv = self.raw(corners)
        umin, vmin = uv.min(axis=0)
        umax, vmax = uv.max(axis=0)
        span = max(umax - umin, vmax - vmin, 1e-9)
        self.k = (size - 2 * margin) / span
        self.ou = (size - (umax - umin) * self.k) / 2 - umin * self.k
        self.ov = (size - (vmax - vmin) * self.k) / 2 - vmin * self.k
        if bottom is not None:
            self.ov = bottom - vmin * self.k

    def raw(self, p):
        p = np.asarray(p, float).reshape(-1, 3)
        return np.column_stack([(p[:, 0] - p[:, 1]) * self.c30,
                                (p[:, 0] + p[:, 1]) * self.s30 + p[:, 2]])

    def __call__(self, p):
        uv = self.raw(p)
        return np.column_stack([uv[:, 0] * self.k + self.ou, uv[:, 1] * self.k + self.ov])


def _box_edges(lo, hi):
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    c = {(i, j, k): (x1 if i else x0, y1 if j else y0, z1 if k else z0)
         for i in (0, 1) for j in (0, 1) for k in (0, 1)}
    edges = []
    for a in c:
        for d in range(3):
            if a[d] == 0:
                b = list(a)
                b[d] = 1
                edges.append((c[a], c[tuple(b)], a, tuple(b)))
    return edges


def _fmt(v):
    return f"{v:.0f}" if v >= 10 else f"{v:.1f}"


VIEW = np.array([-1.0, -1.0, 1.0]) / math.sqrt(3.0)     # towards the viewer
LIGHT = np.array([-0.45, -0.85, 1.25]) / np.linalg.norm([-0.45, -0.85, 1.25])


def splat(img, P, pts, nrm, colour, ss=2):
    """A small shaded rendering of a surface given as sample points with
    normals: z-buffered splats on a 2x grid, holes closed, averaged down
    (anti-aliased edges)."""
    pts = np.asarray(pts, float).reshape(-1, 3)
    if len(pts) == 0:
        return
    h, w = img.shape[:2]
    H, W = h * ss, w * ss
    uv = P(pts) * PX[0] * ss + (ss - 1) * 0.5
    ix = np.round(uv[:, 0]).astype(np.int64)
    iy = np.round(uv[:, 1]).astype(np.int64)
    ok = (ix >= 0) & (ix < W) & (iy >= 0) & (iy < H)
    ix, iy, p3, n3 = ix[ok], iy[ok], pts[ok], np.asarray(nrm, float).reshape(-1, 3)[ok]
    if len(ix) == 0:
        return
    nl = np.linalg.norm(n3, axis=1, keepdims=True)
    n3 = n3 / np.maximum(nl, 1e-12)
    n3 = np.where(((n3 @ VIEW) < 0)[:, None], -n3, n3)        # two-sided
    lam = np.clip(n3 @ LIGHT, 0.0, 1.0)
    rim = np.clip(1.0 - np.abs(n3 @ VIEW), 0.0, 1.0) ** 3
    shade = 0.28 + 0.62 * lam + 0.12 * rim
    shade = np.where(nl[:, 0] > 0.5, shade, 0.75)
    depth = p3 @ VIEW
    # every sample covers 2x2 cells of the fine grid (no gaps between them)
    ix = np.concatenate([ix, ix + 1, ix, ix + 1])
    iy = np.concatenate([iy, iy, iy + 1, iy + 1])
    shade = np.tile(shade, 4)
    depth = np.tile(depth, 4)
    inb = (ix < W) & (iy < H)
    ix, iy, shade, depth = ix[inb], iy[inb], shade[inb], depth[inb]
    # nearest sample per pixel: sort by depth, keep the last of each pixel
    key = iy * W + ix
    order = np.lexsort((depth, key))
    key_s = key[order]
    last = np.r_[key_s[1:] != key_s[:-1], True]
    sel = order[last]
    col = np.zeros((H * W, 3), np.float32)
    cov = np.zeros(H * W, np.float32)
    zb = np.full(H * W, -np.inf, np.float32)
    col[key[sel]] = np.asarray(colour[:3], np.float32)[None, :] * shade[sel, None]
    cov[key[sel]] = 1.0
    zb[key[sel]] = depth[sel]
    col = col.reshape(H, W, 3)
    cov = cov.reshape(H, W)
    zb = zb.reshape(H, W)
    # close pinholes: an empty pixel with filled neighbours on both sides
    for _ in range(2):
        empty = cov == 0
        acc = np.zeros_like(col)
        cnt = np.zeros_like(cov)
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            sh_c = np.roll(np.roll(cov, dy, 0), dx, 1)
            sh_col = np.roll(np.roll(col, dy, 0), dx, 1)
            acc += sh_col * sh_c[..., None]
            cnt += sh_c
        fill = empty & (cnt >= 3)
        col[fill] = acc[fill] / cnt[fill][:, None]
        cov[fill] = 1.0
    col = col.reshape(h, ss, w, ss, 3).mean(axis=(1, 3))
    cov = cov.reshape(h, ss, w, ss).mean(axis=(1, 3))
    a = cov[..., None]
    img[..., :3] = img[..., :3] * (1 - a) + np.where(a > 0, col / np.maximum(a, 1e-6), 0) * a


def _dimension(img, P, a, b, off, label, colour, size, up, width=0.9):
    """A dimension in the drawing's plane: extension lines from the edge a-b
    out by 'off' (a 3D vector), the dimension line with slash ticks, and
    the value lying in the same plane above the line."""
    a, b, off = (np.asarray(x, float) for x in (a, b, off))
    gap = off / max(np.linalg.norm(off), 1e-9)
    ext = np.linalg.norm(off)
    a2, b2 = a + off, b + off
    for e0 in (a, b):
        polyline(img, P([e0 + gap * ext * 0.15, e0 + off + gap * ext * 0.25]), colour, 0.7, alpha=0.6)
    polyline(img, P([a2, b2]), colour, width, alpha=0.9)
    d = (b - a) / max(np.linalg.norm(b - a), 1e-9)
    t = size * 0.45
    for e in (a2, b2):
        polyline(img, P([e - (d + gap) * t, e + (d + gap) * t]), colour, width * 1.3)
    mid = (a2 + b2) / 2
    up = np.asarray(up, float)
    text3d(img, P, label, mid + up * size * 0.35, d, up, size, colour, 1.0, align="center")


def _ellipse(bx, by, z, n=96, t0=0.0, t1=2 * math.pi):
    t = np.linspace(t0, t1, n)
    return np.column_stack([bx / 2 + bx / 2 * np.cos(t), by / 2 + by / 2 * np.sin(t),
                            np.full(n, z)])


def _chord(bx, by, along, v):
    """Ends of a grid line across a round bed (x = v when along == 0, else
    y = v), or None outside it."""
    rx, ry = bx / 2, by / 2
    if along == 0:
        k = 1 - ((v - rx) / rx) ** 2
        if k <= 0:
            return None
        h = ry * math.sqrt(k)
        return (v, ry - h, 0), (v, ry + h, 0)
    k = 1 - ((v - ry) / ry) ** 2
    if k <= 0:
        return None
    h = rx * math.sqrt(k)
    return (rx - h, v, 0), (rx + h, v, 0)


def volume_axo(bx, by, bz, model=None, exclude=None, cloud=None, model_colour=None,
               round_bed=False, origin=(0.0, 0.0)):
    """The print volume in axonometric view with its dimensions, the model
    in it (a shaded rendering of 'cloud' = (points, normals) in mm when
    given) and the model's bounding box with its dimensions (green when it
    fits, red when not). A round bed is a cylinder; 'origin' (mm from the
    front-left) is where the machine's X0 Y0 is, marked when not 0, 0."""
    from ..core import printers
    img = canvas(BIG, grid=False)
    P = Iso((0, 0, 0), (bx, by, bz), margin=30)
    fs = 7.5 / P.k                                    # lettering, in mm
    line = (0.62, 0.65, 0.72, 1.0)
    # the bed
    bed = P(_ellipse(bx, by, 0)) if round_bed else P([(0, 0, 0), (bx, 0, 0), (bx, by, 0), (0, by, 0)])
    fill_poly(img, bed, (0.165, 0.175, 0.20, 1))
    step = 10.0 if max(bx, by) <= 120 else 50.0 if max(bx, by) <= 600 else 100.0
    for gx in np.arange(step, bx - 1e-6, step):
        seg = _chord(bx, by, 0, gx) if round_bed else ((gx, 0, 0), (gx, by, 0))
        if seg:
            polyline(img, P(list(seg)), FAINT, 0.7, alpha=0.45)
    for gy in np.arange(step, by - 1e-6, step):
        seg = _chord(bx, by, 1, gy) if round_bed else ((0, gy, 0), (bx, gy, 0))
        if seg:
            polyline(img, P(list(seg)), FAINT, 0.7, alpha=0.45)
    if exclude:
        xs = [e[0] for e in exclude]
        ys = [e[1] for e in exclude]
        fill_poly(img, P([(min(xs), min(ys), 0), (max(xs), min(ys), 0), (max(xs), max(ys), 0),
                          (min(xs), max(ys), 0)]), WARN, alpha=0.35)
    # the volume's hidden edges (behind the model)
    vis_edges = []
    vis_curves = []
    if round_bed:
        # the back half of the floor circle is hidden; the sides are the two
        # lines where the cylinder turns away from the view (at 135 and 315 deg)
        polyline(img, P(_ellipse(bx, by, 0, 64, -math.pi / 4, 3 * math.pi / 4)), FAINT, 0.8, dash=3.0)
        vis_curves.append(_ellipse(bx, by, 0, 64, 3 * math.pi / 4, 7 * math.pi / 4))
        vis_curves.append(_ellipse(bx, by, bz, 128))
        for tt in (3 * math.pi / 4, 7 * math.pi / 4):
            x, y = bx / 2 + bx / 2 * math.cos(tt), by / 2 + by / 2 * math.sin(tt)
            vis_edges.append(((x, y, 0), (x, y, bz)))
    else:
        for a, b, ia, ib in _box_edges((0, 0, 0), (bx, by, bz)):
            if ia == (0, 1, 0) or ib == (0, 1, 0):
                polyline(img, P([a, b]), FAINT, 0.8, dash=3.0)
            else:
                vis_edges.append((a, b))
    fits = True
    col = GOOD
    if model is not None:
        (x0, y0, z0), (x1, y1, z1) = model
        fits = printers.bbox_fits((x0, y0, z0), (x1, y1, z1), bx, by, bz,
                                  "round" if round_bed else "rect")
        col = GOOD if fits else WARN
        fill_poly(img, P([(x0, y0, max(z0, 0)), (x1, y0, max(z0, 0)), (x1, y1, max(z0, 0)),
                          (x0, y1, max(z0, 0))]), col, alpha=0.12)
        for a, b, ia, ib in _box_edges((x0, y0, z0), (x1, y1, z1)):
            if ia == (0, 1, 0) or ib == (0, 1, 0):
                polyline(img, P([a, b]), col, 0.7, alpha=0.55, dash=2.5)
    if cloud is not None and len(cloud[0]):
        splat(img, P, cloud[0], cloud[1], model_colour or (0.78, 0.80, 0.84, 1.0))
    if model is not None:
        for a, b, ia, ib in _box_edges((x0, y0, z0), (x1, y1, z1)):
            if not (ia == (0, 1, 0) or ib == (0, 1, 0)):
                polyline(img, P([a, b]), col, 0.9, alpha=0.9)
    for a, b in vis_edges:
        polyline(img, P([a, b]), line, 1.0)
    for c in vis_curves:
        polyline(img, P(c), line, 1.0)
    ox, oy = origin
    if abs(ox) > 1e-6 or abs(oy) > 1e-6:
        # the machine's X0 Y0: a small red X / green Y cross
        a = max(bx, by) * 0.06
        polyline(img, P([(ox, oy, 0), (ox + a, oy, 0)]), (0.95, 0.3, 0.3, 1), 1.6)
        polyline(img, P([(ox, oy, 0), (ox, oy + a, 0)]), (0.35, 0.9, 0.35, 1), 1.6)
    # the volume's dimensions, lying in the bed plane / the front face
    off = fs * 1.2
    pre = "Ø " if round_bed and abs(bx - by) < 0.01 else ""
    if pre:
        text3d(img, P, f"Ø {_fmt(bx)}", (bx / 2, -off - fs, 0), (1, 0, 0), (0, 1, 0), fs, INK,
               align="center")
    else:
        text3d(img, P, f"X {_fmt(bx)}", (bx / 2, -off - fs, 0), (1, 0, 0), (0, 1, 0), fs, INK,
               align="center")
        text3d(img, P, f"Y {_fmt(by)}", (-off - fs, by / 2, 0), (0, -1, 0), (1, 0, 0), fs, INK,
               align="center")
    text3d(img, P, f"Z {_fmt(bz)}", (bx + off + fs, 0, bz / 2), (0, 0, 1), (-1, 0, 0), fs, INK,
           align="center")
    # the model's size: dimension lines on its own front edges when it is
    # big enough in the drawing, else one compact label above it
    if model is not None:
        corners = P([(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (max(z0, 0), z1)])
        extent = corners.max(axis=0) - corners.min(axis=0)
        dims = (_fmt(x1 - x0), _fmt(y1 - y0), _fmt(z1 - z0))
        if min(extent) >= 70:
            fm = fs * 0.95
            o = fm * 1.6
            _dimension(img, P, (x0, y0, max(z0, 0)), (x1, y0, max(z0, 0)), (0, -o, 0),
                       dims[0], col, fm, (0, 1, 0))
            _dimension(img, P, (x0, y1, max(z0, 0)), (x0, y0, max(z0, 0)), (-o, 0, 0),
                       dims[1], col, fm, (1, 0, 0))
            _dimension(img, P, (x1, y0, max(z0, 0)), (x1, y0, z1), (o, 0, 0),
                       dims[2], col, fm, (-1, 0, 0))
        else:
            top = corners.max(axis=0)[1]
            cx = float(corners[:, 0].mean())
            label = " × ".join(dims)
            half = strokefont.width(label, 7.0) / 2
            cx = float(np.clip(cx, half + 4, BIG - half - 4))
            text(img, label, cx, min(top + 7, BIG - 12), col, 7.0, align="center")
    return img


# --------------------------------------------------------------------------
# Slicing mode diagrams with numbered markers
# --------------------------------------------------------------------------

def _ring(cx, cy, z, r, n=72):
    t = np.linspace(0, 2 * math.pi, n, endpoint=False)
    return np.column_stack([cx + r * np.cos(t), cy + r * np.sin(t), np.full(n, z)])


def _split_front(P, pts3):
    """Ring points split into the half facing the viewer and the back half."""
    front = (pts3[:, 0] + pts3[:, 1]) <= (pts3[:, 0].mean() + pts3[:, 1].mean())
    # the viewer looks from -x,-y: smaller x+y is nearer
    return front


def _draw_ring(img, P, pts3, colour, width, closed=True, back_alpha=0.35):
    uv = P(pts3)
    front = _split_front(P, pts3)
    n = len(uv)
    for i in range(n if closed else n - 1):
        j = (i + 1) % n
        a = front[i] and front[j]
        polyline(img, uv[[i, j]], colour, width, alpha=1.0 if a else back_alpha)


def mode_diagram(mode, p):
    """An isometric sketch of a generic part sliced in this mode, drawn with
    the current settings, with numbered markers (the same numbers stand in
    front of the settings). p: dict of the settings that shape it."""
    img = canvas(BIG, grid=False)
    col = COLOURS["SETTINGS"]
    dim = (0.55, 0.62, 0.65, 1.0)
    h = float(p.get("layer_height", 0.2))
    h0 = float(p.get("first_layer_height", 0.25))
    w = float(p.get("line_width", 0.45))
    # schematic scale: a 0.2 mm layer is 7 px, everything follows from it
    lay = np.clip(h / 0.2, 0.4, 3.0) * 0.15
    lay0 = np.clip(h0 / 0.2, 0.4, 3.0) * 0.15
    ww = np.clip(w / 0.45, 0.4, 3.0) * 0.07
    marks = []
    if mode in ("SHELL", "SOLID"):
        return _cutaway(mode, p)
    if mode == "SPIRAL":
        n_l = 7
        zs = [lay0] + [lay0 + lay * (i + 1) for i in range(n_l - 1)]
        height = zs[-1]
        R = 1.0
        if mode == "SOLID":
            P = Iso((-1.2, -1.2, 0), (1.2, 1.2, max(height, 1.0)), margin=30, bottom=34)
        else:
            P = Iso((-1.2, -1.2, 0), (1.2, 1.2, max(height, 1.0)), margin=30, bottom=34)
        walls = int(p.get("walls", 2)) if mode != "SPIRAL" else 1
        n_bot = int(p.get("bottom_layers", 0))
        n_top = int(p.get("top_layers", 0)) if mode == "SOLID" else 0
        px_w = float(np.clip(ww * P.k * 0.45, 1.2, 4.0))
        if mode == "SPIRAL":
            # a helix rising one layer per turn
            t = np.linspace(0, 2 * math.pi * (n_l - 1), 72 * (n_l - 1))
            z = lay0 + lay * t / (2 * math.pi)
            helix = np.column_stack([R * np.cos(t), R * np.sin(t), z])
            first = _ring(0, 0, lay0, R)
            nb = min(n_bot, 3)
            for i in range(nb):
                zb = lay0 + lay * i
                _hatch_disc(img, P, R - ww, zb, max(ww * 2.2, 0.08), dim)
            _draw_ring(img, P, first, col, px_w)
            uv = P(helix)
            fr = _split_front(P, helix)
            for i in range(len(uv) - 1):
                polyline(img, uv[[i, i + 1]], col, px_w, alpha=1.0 if (fr[i] and fr[i + 1]) else 0.35)
            seam = P([(R, 0, lay0)])[0]
            dots(img, [seam], WARN, 3.0)
            # point spacing: dots on the top turn
            sp = float(p.get("point_spacing", 0.5))
            k_ = int(np.clip(36 * 0.5 / max(sp, 0.05), 6, 72))
            tt = np.linspace(0, 2 * math.pi, k_, endpoint=False) + t[-1]
            pd = np.column_stack([R * np.cos(tt), R * np.sin(tt), lay0 + lay * tt / (2 * math.pi)])
            pd = pd[pd[:, 2] <= z[-1] + 1e-6]
            dots(img, P(pd)[_split_front(P, pd)], WHITE, 1.4)
            top = z[-1]
            a = P([(R * math.cos(t[-1]), R * math.sin(t[-1]), top)])[0]
            b = P([(R * math.cos(t[-1]), R * math.sin(t[-1]), top - lay)])[0]
            marks = [(1, a, b, "layer"), (2, P([(-R * 0.7, -R * 0.7, lay0)])[0], None, "first"),
                     (3, P([(0, 0, lay0)])[0], None, "bottom"), (4, seam, None, "seam"),
                     (5, P(pd[-1:])[0] if len(pd) else a, None, "points")]
        else:
            for li, zt in enumerate(zs):
                width_l = px_w * (lay0 / lay if li == 0 else 1.0) ** 0.3
                bottom = li < n_bot
                topskin = mode == "SOLID" and li >= n_l - n_top
                for k in range(min(walls, 6)):
                    rr = R - ww * (k + 0.5) * 1.6
                    if rr <= 0.1:
                        break
                    _draw_ring(img, P, _ring(0, 0, zt, rr), col if k == 0 else
                               (col[0] * 0.75, col[1] * 0.75, col[2] * 0.75, 1), px_w)
                inner_r = R - ww * 1.6 * walls
                if (bottom or topskin) and inner_r > 0.1 and li in (n_bot - 1, n_l - 1):
                    _hatch_disc(img, P, inner_r, zt, max(ww * 2.2, 0.06), dim)
            top = zs[-1]
            # infill on the top section (Solid): pattern and density
            if mode == "SOLID":
                inner_r = R - ww * 1.6 * walls
                dens = float(np.clip(p.get("infill_density", 0.15), 0.02, 1.0))
                if n_top == 0 and inner_r > 0.1:
                    _pattern_disc(img, P, inner_r, top, p.get("infill_pattern", "RECTILINEAR"),
                                  dens, (0.75, 0.25, 0.30, 1), max(1.0, px_w * 0.7))
                # a cut-away window into the infill below the top skin
                cut_z = zs[max(n_l - n_top - 1, 1)]
                _pattern_disc(img, P, inner_r * 0.9, cut_z, p.get("infill_pattern", "RECTILINEAR"),
                              dens, (0.75, 0.25, 0.30, 1), max(1.0, px_w * 0.7), sector=True)
            seam = P([(R, 0, top)])[0]
            dots(img, [seam], WARN, 3.0)
            a = P([(-R * 0.71, -R * 0.71, top)])[0]
            b = P([(-R * 0.71, -R * 0.71, top - lay)])[0]
            marks = [(1, a, b, "layer"), (2, P([(-R * 0.71, -R * 0.71, lay0)])[0], None, "first"),
                     (3, P([(R * 0.71, -R * 0.71, top)])[0], None, "walls")]
            if mode == "SOLID":
                marks += [(4, P([(0, 0, zs[max(n_l - n_top - 1, 1)])])[0], None, "infill"),
                          (5, P([(0.3, 0.3, top)])[0], None, "top"),
                          (6, P([(0.2, -0.4, lay0)])[0], None, "bottom"),
                          (7, seam, None, "seam")]
            else:
                marks += [(4, P([(0.2, -0.4, lay0)])[0], None, "bottom"), (5, seam, None, "seam")]
        # the gap between two layers, made visible: a bracket
        for n_, a, b, kind in marks:
            if kind == "layer" and b is not None:
                polyline(img, [(a[0] - 6, a[1]), (a[0] - 10, a[1]), (a[0] - 10, b[1]), (a[0] - 6, b[1])],
                         MARK, 0.8)
        _place_markers(img, marks)
        return img
    if mode == "WIRE_RINGS":
        wh = float(p.get("wire_height", 5.0))
        segs = int(np.clip(p.get("wire_segments", 48), 3, 64))
        n_r = 4
        pitch = np.clip(wh / 5.0, 0.3, 3.0) * 0.45
        P = Iso((-1.2, -1.2, 0), (1.2, 1.2, pitch * (n_r - 1) + 0.2), margin=30, bottom=30)
        R = 1.0
        for i in range(n_r):
            _draw_ring(img, P, _ring(0, 0, pitch * i, R, 96), col, 1.8)
        apex = []
        for i in range(n_r - 1):
            t = np.linspace(0, 2 * math.pi, segs * 2 + 1)
            z = pitch * i + np.where(np.arange(len(t)) % 2 == 1, pitch, 0.0)
            zz = np.column_stack([R * np.cos(t), R * np.sin(t), z])
            _draw_ring(img, P, zz, (0.30, 0.85, 0.55, 1), 1.2, closed=False)
            ap = zz[np.arange(len(t)) % 2 == 1]
            ap = ap[_split_front(P, ap)]
            apex.append(ap)
        ap = np.vstack(apex) if apex else np.zeros((0, 3))
        dots(img, P(ap), WARN, 2.2)
        a = P([(-R * 0.71, -R * 0.71, pitch * (n_r - 1))])[0]
        b = P([(-R * 0.71, -R * 0.71, pitch * (n_r - 2))])[0]
        polyline(img, [(a[0] - 6, a[1]), (a[0] - 10, a[1]), (a[0] - 10, b[1]), (a[0] - 6, b[1])], MARK, 0.8)
        marks = [(1, a, b, "layer"), (2, P([(R * 0.71, -R * 0.71, pitch * 0.5)])[0], None, "segments"),
                 (3, P(ap[:1])[0] if len(ap) else a, None, "dwell"),
                 (4, P([(R, 0, 0)])[0], None, "strand")]
        _place_markers(img, marks)
        return img
    if mode == "WIRE_LATTICE":
        return _lattice_sketch(img, p)
    # CURVE: an authored path with its point attributes
    t = np.linspace(0, 1, 160)
    pts = np.column_stack([np.cos(t * 13) * (1 - 0.35 * t), np.sin(t * 13) * (1 - 0.35 * t), t * 1.6])
    P = Iso((-1.1, -1.1, 0), (1.1, 1.1, 1.6), margin=36)
    uv = P(pts)
    widths = 1.0 + 3.0 * np.abs(np.sin(t * 9))
    for i in range(len(uv) - 1):
        if 0.55 < t[i] < 0.62:
            continue
        polyline(img, uv[i:i + 2], col, widths[i])
    a, b = uv[np.searchsorted(t, 0.55)], uv[np.searchsorted(t, 0.62)]
    polyline(img, [a, b], FAINT, 1.0, dash=3)
    dots(img, [uv[30]], WARN, 3.0)
    marks = [(1, uv[10], None, "flow"), (2, uv[80], None, "speed"), (3, uv[30], None, "pause"),
             (4, (a + b) / 2, None, "travel")]
    _place_markers(img, marks)
    return img


LAT_COLOURS = {   # line class -> colour (core.lattice classes), as the viewport's features
    0: (0.30, 0.85, 0.55, 1.0),     # strut
    1: (0.20, 0.62, 0.42, 1.0),     # down strut
    2: (0.30, 0.60, 0.98, 1.0),     # bridge
    3: (0.98, 0.62, 0.18, 1.0),     # cantilever
    4: (0.72, 0.45, 0.95, 1.0),     # support strut
    5: (0.15, 0.80, 0.80, 1.0),     # bed line
    6: (0.98, 0.62, 0.18, 1.0),     # printed anyway
}
SKIP_RED = (0.95, 0.25, 0.20, 1.0)


def demo_lattice():
    """A small regular lattice with an overhang (no model picked)."""
    pts = [(x * 8.0, y * 8.0, z * 8.0) for z in (0, 1, 2) for x in (0, 1, 2) for y in (0, 1)
           if not (x == 2 and z < 2)]
    pts.append((24.0, 0.0, 16.0))
    pts.append((24.0, 8.0, 16.0))
    return np.array(pts, float), None


def lattice_piece(P, seed, tol, spacing=None, target=12):
    """A small piece of the point cloud P (mm) for the drawing: a box around
    a point picked by seed, three bands tall. Returns (points, standing):
    standing marks the piece's points held from below in the whole cloud
    (on the bed, or a point of the whole cloud right under them)."""
    P = np.asarray(P, float).reshape(-1, 3)
    if len(P) < 4:
        return demo_lattice()
    tol = max(float(tol), 1e-6)
    bk = np.round(P[:, 2] / tol).astype(np.int64)
    ub, band = np.unique(bk, return_inverse=True)
    band = band.reshape(-1)
    zb = np.array([P[band == b, 2].mean() for b in range(len(ub))])
    dz = float(np.median(np.diff(zb))) if len(zb) > 1 else 10.0
    if not spacing or spacing <= 0:
        q = P[band == band[np.argmin(P[:, 2])]][:400]
        if len(q) > 1:
            d = np.linalg.norm(q[:, None, :2] - q[None, :, :2], axis=2)
            d[d < 1e-9] = np.inf
            spacing = float(np.median(d.min(axis=1)))
        else:
            spacing = dz
    rng = np.random.default_rng(int(seed) * 7919 + 17)
    top_ok = band <= max(len(ub) - 3, 0)
    cand = np.nonzero(top_ok)[0] if top_ok.any() else np.arange(len(P))
    if int(seed) == 0:
        # the first piece: from the bottom, near the middle
        low = cand[band[cand] == band[cand].min()]
        mid = P[low, :2].mean(axis=0)
        c = int(low[np.argmin(np.linalg.norm(P[low, :2] - mid, axis=1))])
    else:
        c = int(rng.choice(cand))
    z0 = zb[band[c]]
    # the picked point's column and its nearest columns (2 x 2 on a grid),
    # three bands tall: about 12 points, on any cloud
    win = (P[:, 2] >= z0 - 0.5 * tol) & (P[:, 2] <= z0 + 2.0 * dz + 0.5 * tol)
    cols = np.unique(np.round(P[win, :2] / max(0.25 * spacing, 1e-6)).astype(np.int64), axis=0)
    cxy = cols * max(0.25 * spacing, 1e-6)
    d = np.linalg.norm(cxy - P[c, :2], axis=1)
    centre = P[:, :2].mean(axis=0)
    # nearest first; among equals the side towards the cloud's middle
    tie = np.linalg.norm(cxy - centre, axis=1) * 1e-3
    n_cols = max(int(round(target / 3)), 2)
    pick = cxy[np.argsort(d + tie)[:n_cols]]
    sel = np.zeros(len(P), bool)
    for q in pick:
        sel |= win & (np.linalg.norm(P[:, :2] - q, axis=1) <= 0.3 * spacing)
    if sel.sum() < 0.6 * target:
        # no columns (a random cloud): the nearest points in the window
        idx = np.nonzero(win)[0]
        dd = np.linalg.norm(P[idx] - P[c], axis=1)
        sel = np.zeros(len(P), bool)
        sel[idx[np.argsort(dd)[:target]]] = True
    piece = P[sel]
    # held from below in the whole cloud?
    zbed = float(P[:, 2].min())
    held = piece[:, 2] <= zbed + tol
    lowest = piece[:, 2] <= piece[:, 2].min() + 0.5 * tol
    for i in np.nonzero(lowest & ~held)[0]:
        p = piece[i]
        cb = P[(P[:, 2] < p[2] - 0.5 * tol) & (P[:, 2] >= p[2] - 1.5 * dz)]
        if len(cb) and np.hypot(cb[:, 0] - p[0], cb[:, 1] - p[1]).min() <= 0.6 * spacing:
            held[i] = True
    return piece, held


def lattice_sketch_path(p):
    """The Point Lattice run for real (core.lattice, or the 2_4 port with
    2_4 Order) on the piece of the point cloud in p['lat_points'] (else a
    small demo lattice) with the panel's settings. Returns (points,
    toolpath, line class per point, error)."""
    from ..core import lattice as lt, wireframe as wf
    pts = p.get("lat_points")
    standing = p.get("lat_standing")
    if pts is None or len(pts) < 2:
        pts, standing = demo_lattice()
    pts = np.asarray(pts, float).reshape(-1, 3)
    raw = str(p.get("nozzle_profile") or "").replace(";", ",").split(",")
    s = dict(p)
    s.update({"line_width": p.get("line_width", 0.6), "travel_speed": 150.0, "check": True,
              "nozzle_profile": [v for v in raw if v.strip()]})
    s.pop("lat_points", None)
    s.pop("lat_standing", None)
    try:
        if p.get("lat_classic"):
            tp = wf.classic_toolpath([tuple(q) for q in pts], s)
            cls = np.where(tp.travel, -1, 0)
        else:
            _, first = np.unique(np.round(pts, 4), axis=0, return_index=True)
            first = np.sort(first)
            st = None if standing is None else np.asarray(standing, bool)[first]
            tp = lt.build(pts[first], s, standing=st)
            cls = np.asarray(tp.meta["lattice_class"], int)
    except Exception as ex:
        return pts, None, None, str(ex)
    return pts, tp, cls, None


def _lattice_sketch(img, p):
    pts, tp, cls, err = lattice_sketch_path(p)
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    if tp is not None and len(tp.pos):
        pr = ~tp.travel
        if pr.any():
            lo = np.minimum(lo, tp.pos[pr].min(axis=0))
            hi = np.maximum(hi, tp.pos[pr].max(axis=0))
    pad = 0.08 * max(float((hi - lo).max()), 1.0)
    P = Iso(lo - pad, hi + pad, margin=34)
    if tp is None:
        dots(img, P(pts), WHITE, 1.6)
        text(img, (err or "nothing to print")[:40], design(img)[0] // 2, design(img)[1] - 12,
             colour=WARN, size=6.0, align="center")
        return img
    path = tp.pos
    trav = tp.travel
    marks = []
    first_of = {}
    for i in range(1, len(path)):
        seg = path[i - 1:i + 1]
        if trav[i]:
            # travels: only the low part (the lift to the clearance height
            # would push the drawing out of scale)
            if trav[i - 1] and max(seg[:, 2]) > hi[2] + pad:
                continue
            polyline(img, P(seg), FAINT, 0.8, dash=2.5, alpha=0.6)
            continue
        c = int(cls[i]) if cls[i] >= 0 else 0
        polyline(img, P(seg), LAT_COLOURS.get(c, GOOD), 2.0 if c != 1 else 1.6)
        first_of.setdefault(c, i)
    sk = np.asarray(tp.meta.get("lattice_skipped", np.zeros((0, 6))), float).reshape(-1, 6)
    for row in sk:
        polyline(img, P(row.reshape(2, 3)), SKIP_RED, 1.4, dash=2.0)
    dots(img, P(pts), WHITE, 1.5)
    dw = path[(tp.pause > 0) & ~trav]
    if len(dw):
        dots(img, P(dw), MARK, 1.2)
    hits = np.asarray(tp.meta.get("collisions") or [], float).reshape(-1, 3)
    if len(hits):
        # a few small red rings: where the hot end would touch (the count
        # is in the title); the lines stay readable
        step = max(len(hits) // 12, 1)
        for q in P(hits[::step][:12]):
            t = np.linspace(0, 2 * np.pi, 13)
            polyline(img, np.column_stack([q[0] + 2.2 * np.cos(t), q[1] + 2.2 * np.sin(t)]),
                     (0.95, 0.25, 0.2, 1.0), 0.9)
    # the numbered markers: the settings that shape what they point at
    up = [i for i in range(1, len(path)) if not trav[i] and cls[i] == 0 and tp.pause[i] > 0]
    if up:
        k = up[len(up) // 2]
        marks.append((1, P(path[k:k + 1])[0], None, "apex dwell"))
    for c, n in ((2, 2), (3, 3), (4, 4)):
        if c in first_of:
            i = first_of[c]
            marks.append((n, P([path[i - 1:i + 1].mean(axis=0)])[0], None, ""))
    if len(sk) and 3 not in first_of:
        marks.append((3, P([sk[0].reshape(2, 3).mean(axis=0)])[0], None, ""))
    _place_markers(img, marks)
    counts = {c: int((cls[1:] == c).sum()) for c in range(7)}
    mode = {"TRUSS": "Truss", "LATTICE": "Lattice", "FLOORS": "Floors",
            "PILLARS": "Pillars"}.get(str(p.get("wire_mode", "TRUSS")), "Truss")
    if p.get("lat_classic"):
        mode += " (2_4)"
    bits = [mode, f"{len(pts)} points"]
    if counts.get(3, 0) + counts.get(6, 0):
        bits.append(f"{counts.get(3, 0) + counts.get(6, 0)} overhang")
    if len(sk):
        bits.append(f"{len(sk)} left out")
    if len(hits):
        bits.append(f"{len(hits)} collision{'s' if len(hits) != 1 else ''}")
    text(img, "  ·  ".join(bits), design(img)[0] // 2, design(img)[1] - 12,
         colour=WARN if (len(hits) or len(sk)) else INK, size=6.5, align="center")
    return img


def _place_markers(img, marks, edge=10, pitch=17):
    """Numbered circles in a tidy column at the left or right edge (the side
    nearer the thing they point at), evenly spaced, with thin leaders that
    end in a small dot on the thing itself."""
    size = design(img)[1]
    sides = {"L": [], "R": []}
    for m in marks:
        a = np.asarray(m[1], float)
        side = m[4] if len(m) > 4 else ("L" if a[0] < size / 2 else "R")
        sides[side].append((m[0], a))
    for side, items in sides.items():
        if not items:
            continue
        items.sort(key=lambda it: -it[1][1])
        x = edge if side == "L" else size - 1 - edge
        ys = []
        for n, a in items:
            y = float(np.clip(a[1], edge, size - 1 - edge))
            if ys and ys[-1] - y < pitch:
                y = ys[-1] - pitch
            ys.append(y)
        if ys and ys[-1] < edge:
            shift = edge - ys[-1]
            ys = [min(y + shift, size - 1 - edge) for y in ys]
        for (n, a), y in zip(items, ys):
            # leader: horizontal out of the marker, then straight to the spot
            kx = x + (9 if side == "L" else -9)
            polyline(img, [(x, y), (kx, y), (a[0], a[1])], MARK, 0.8, alpha=0.8)
            dots(img, [a], PANEL, 2.2)
            dots(img, [a], MARK, 1.4)
            marker(img, n, x, y)


# feature colours, as in the preview
F_SKIRT = (0.55, 0.80, 0.85, 1.0)
F_BRIM = (0.30, 0.75, 0.70, 1.0)
F_OUTER = (0.95, 0.55, 0.20, 1.0)
F_INNER = (0.95, 0.85, 0.30, 1.0)
F_INFILL = (0.75, 0.25, 0.30, 1.0)
F_SOLID = (0.60, 0.35, 0.88, 1.0)


def _stadium(P, centre, axis, wid, hei, n=14):
    """A printed line's cross-section (rounded rectangle) standing in a cut
    face: centre (3,), axis 'x' or 'y' (the face's horizontal direction)."""
    r = hei / 2
    half = max(wid / 2 - r, 0.0)
    t = np.linspace(-math.pi / 2, math.pi / 2, n)
    right = np.column_stack([half + r * np.cos(t), r * np.sin(t)])
    left = np.column_stack([-half - r * np.cos(t), -r * np.sin(t)])
    q = np.vstack([right, left])
    c = np.asarray(centre, float)
    if axis == "x":
        pts = np.column_stack([c[0] + q[:, 0], np.full(len(q), c[1]), c[2] + q[:, 1]])
    else:
        pts = np.column_stack([np.full(len(q), c[0]), c[1] + q[:, 0], c[2] + q[:, 1]])
    return P(pts)


def _cutaway(mode, p):
    """Shell / Solid: a block with its front corner cut away. The two cut
    faces show every printed line as its cross-section: how many walls,
    how wide, how tall each layer is, the first layer, the solid floors and
    roofs, the sparse infill between them."""
    img = canvas(BIG, grid=False)
    h = float(p.get("layer_height", 0.2))
    h0 = float(p.get("first_layer_height", 0.25))
    w = float(p.get("line_width", 0.45))
    walls = int(np.clip(p.get("walls", 2), 1, 8))
    solid = mode == "SOLID"
    n_bot = int(np.clip(p.get("bottom_layers", 0), 0, 6))
    n_top = int(np.clip(p.get("top_layers", 0), 0, 6)) if solid else 0
    dens = float(np.clip(p.get("infill_density", 0.15), 0.0, 1.0)) if solid else 0.0
    hs = float(np.clip(0.15 * h / 0.2, 0.06, 0.40))
    h0s = float(np.clip(0.15 * h0 / 0.2, 0.06, 0.40))
    ws = float(np.clip(0.11 * w / 0.45, 0.05, 0.30))
    n_l = int(np.clip(round(1.25 / hs), 5, 12))
    n_l = max(n_l, n_bot + n_top + 2)
    zt = [h0s] + [h0s + hs * (i + 1) for i in range(n_l - 1)]
    zb = [0.0] + zt[:-1]
    H = zt[-1]
    # skirt and brim around the foot (distances squeezed: it is a sketch)
    adh = p.get("adhesion", "NONE")
    brim_n = int(np.clip(p.get("brim_lines", 0), 0, 12)) if adh in ("BRIM", "BOTH") else 0
    skirt_n = int(np.clip(p.get("skirt_loops", 0), 0, 4)) if adh in ("SKIRT", "BOTH") else 0
    brim_gap = min(float(p.get("brim_gap", 0.0)) / max(w, 1e-6) * ws, ws * 2)
    brim_w = brim_gap + brim_n * ws
    skirt_gap = 0.10 + 0.05 * math.log1p(max(float(p.get("skirt_distance", 3.0)), 0.0))
    reach = (brim_w if brim_n else 0.0) + ((skirt_gap + skirt_n * ws) if skirt_n else 0.0)
    e = reach + 0.02
    P = Iso((-1 - e, -1 - e, 0), (1 + e, 1 + e, H), margin=40 - min(reach * 30, 12), bottom=22)
    shade_l, shade_r = 0.55, 0.75
    foot = np.array([(-1, 0), (0, 0), (0, -1), (1, -1), (1, 1), (-1, 1)], float)
    adh_marks = []
    if brim_n or skirt_n:
        from ..core import polygons as pg
        R = pg.Region([foot], reach=reach + ws, cell=0.008)
        lw = max(ws * P.k * 0.55, 0.9)
        loops = []
        for k in range(brim_n):
            loops += [(F_BRIM, o) for o, _ in R.offset(-(brim_gap + (k + 0.5) * ws))]
        for k in range(skirt_n):
            d = (brim_w if brim_n else 0.0) + skirt_gap + (k + 0.5) * ws
            loops += [(F_SKIRT, o) for o, _ in R.offset(-d)]
        for c_, o in loops:
            polyline(img, P(np.column_stack([o, np.zeros(len(o))])), c_, lw, closed=True)
        if brim_n:
            d = brim_gap + (brim_n - 0.5) * ws
            adh_marks.append(("B", P([(0.6, -1 - d, 0)])[0], None, "brim", "R"))
        if skirt_n:
            d = (brim_w if brim_n else 0.0) + skirt_gap + (skirt_n - 0.5) * ws
            adh_marks.append(("S", P([(-1 - d, 0.6, 0)])[0], None, "skirt", "L"))

    def face(pts3, colour, k):
        fill_poly(img, P(pts3), tuple(c * k for c in colour[:3]) + (1,))

    # outer skin on the two visible outer faces, banded per layer
    for li in range(n_l):
        face([(-1, 0, zb[li]), (-1, 1, zb[li]), (-1, 1, zt[li]), (-1, 0, zt[li])], F_OUTER,
             shade_l * (0.92 if li % 2 else 1.0))
        face([(0, -1, zb[li]), (1, -1, zb[li]), (1, -1, zt[li]), (0, -1, zt[li])], F_OUTER,
             shade_r * (0.92 if li % 2 else 1.0))
    # top: the L-shaped roof, with its walls and what fills it
    roof = [(-1, 0, H), (-1, 1, H), (1, 1, H), (1, -1, H), (0, -1, H), (0, 0, H)]
    top_is_solid = solid and n_top > 0
    fill_poly(img, P(roof), (0.30, 0.31, 0.34, 1))
    for k in range(walls):
        o = -1 + ws * (k + 0.5)
        polyline(img, P([(o, 0, H), (o, -o, H), (-o, -o, H), (-o, o, H), (0, o, H)]),
                 F_OUTER if k == 0 else F_INNER, max(ws * P.k * 0.8, 1.0))
    inner = -1 + ws * walls
    if top_is_solid or (not solid and n_l <= n_bot):
        fill_col, sp = F_SOLID, ws * 1.15
    elif solid and dens > 0:
        fill_col, sp = F_INFILL, ws / max(dens, 0.05)
    else:
        fill_col, sp = None, 0
    if fill_col is not None:
        for o in np.arange(-2.0, 2.0, sp * 1.414):
            seg = []
            for t in np.linspace(0, 1, 60):
                x = inner + (-inner - inner) * t
                y = o - x
                if inner <= y <= -inner and (x >= 0 or y >= 0):
                    seg.append((x, y, H))
                elif seg:
                    polyline(img, P(seg), fill_col, max(ws * P.k * 0.6, 1.0))
                    seg = []
            if seg:
                polyline(img, P(seg), fill_col, max(ws * P.k * 0.6, 1.0))
    # the two cut faces: dark section, then each line's cross-section
    face([(-1, 0, 0), (0, 0, 0), (0, 0, H), (-1, 0, H)], (0.22, 0.23, 0.26, 1), 1.0)
    face([(0, -1, 0), (0, 0, 0), (0, 0, H), (0, -1, H)], (0.18, 0.19, 0.21, 1), 1.0)
    for li in range(n_l):
        zc = (zb[li] + zt[li]) / 2
        hh = zt[li] - zb[li]
        full = li < n_bot or li >= n_l - n_top
        for axis in ("x", "y"):
            def at(u):
                return (u, 0, zc) if axis == "x" else (0, u, zc)
            for k in range(walls):
                u = -1 + ws * (k + 0.5)
                fill_poly(img, _stadium(P, at(u), axis, ws * 1.02, hh * 0.98),
                          F_OUTER if k == 0 else F_INNER)
            u0 = -1 + ws * walls
            if full:
                for u in np.arange(u0 + ws / 2, -ws * 0.3, ws):
                    fill_poly(img, _stadium(P, at(u), axis, ws * 1.02, hh * 0.98), F_SOLID)
            elif dens > 0:
                spc = ws / dens
                phase = (li % 2) * spc * 0.5
                for u in np.arange(u0 + spc / 2 + phase, -ws * 0.3, spc):
                    fill_poly(img, _stadium(P, at(u), axis, ws * 1.02, hh * 0.98), F_INFILL)
    # the seam: where every layer starts (one dot per layer)
    seam = np.array([(0.55, -1, (zb[i] + zt[i]) / 2) for i in range(n_l)])
    dots(img, P(seam), WARN, max(hs * P.k * 0.28, 1.4))
    # markers
    mid = n_l // 2
    zc_top = (zb[-1] + zt[-1]) / 2
    a_layer = P([(0.95, -1, zt[mid])])[0]
    b_layer = P([(0.95, -1, zt[mid - 1])])[0]
    polyline(img, [(a_layer[0] + 4, a_layer[1]), (a_layer[0] + 8, a_layer[1]),
                   (a_layer[0] + 8, b_layer[1]), (a_layer[0] + 4, b_layer[1])], MARK, 0.8)
    marks = [
        (1, (a_layer + b_layer) / 2 + np.array([8, 0]), None, "layer", "R"),
        (2, P([(-1 + ws * 0.5, 0, h0s / 2)])[0], None, "first", "L"),
        (3, P([(-1 + ws * 0.5, 0, (zb[mid] + zt[mid]) / 2)])[0], None, "width", "L"),
        (4, P([(0, -1 + ws * (walls - 0.5), (zb[mid + 1] + zt[mid + 1]) / 2)])[0], None, "walls", "R"),
    ]
    nxt = 5
    if solid:
        if dens > 0 and n_l - n_top - n_bot > 0:
            li = n_bot + (n_l - n_top - n_bot) // 2
            marks.append((nxt, P([(-0.35, 0, (zb[li] + zt[li]) / 2)])[0], None, "infill", "L"))
        nxt += 1
        if n_top:
            marks.append((nxt, P([(0, -0.3, zc_top)])[0], None, "top", "R"))
        nxt += 1
    if n_bot:
        marks.append((nxt, P([(-0.3, 0, (zb[0] + zt[min(n_bot, n_l) - 1]) / 2)])[0], None,
                      "bottom", "L"))
    nxt += 1
    marks.append((nxt, P(seam[-2:-1])[0], None, "seam", "R"))
    _place_markers(img, marks + adh_marks)
    if solid and dens > 0:
        text(img, f"INFILL {dens * 100:.0f}%", design(img)[0] / 2, 6, DIM, 6.5, align="center")
    return img


def _hatch_disc(img, P, r, z, spacing, colour):
    """Solid layer: parallel lines inside a circle."""
    ys = np.arange(-r + spacing / 2, r, spacing)
    for y in ys:
        x = math.sqrt(max(r * r - y * y, 0))
        polyline(img, P([(-x, y, z), (x, y, z)]), colour, 1.0, alpha=0.7)


def _pattern_disc(img, P, r, z, pattern, density, colour, width, sector=False):
    """Infill pattern inside a circle at a density (sector: a quarter cut)."""
    sp = max(0.07 / max(density, 0.02), 0.05)
    lines = []

    def scan(angle, spacing, phase=0.0):
        th = math.radians(angle)
        d = np.array([math.cos(th), math.sin(th)])
        nrm = np.array([-d[1], d[0]])
        for o in np.arange(-r + (phase % spacing), r, spacing):
            hl = math.sqrt(max(r * r - o * o, 0))
            a = nrm * o - d * hl
            b = nrm * o + d * hl
            lines.append((a, b))

    if pattern in ("GRID",):
        scan(45, sp * 2)
        scan(135, sp * 2)
    elif pattern in ("TRIANGLES", "CUBIC"):
        for k in range(3):
            scan(45 + 60 * k, sp * 3, phase=(z * 0.7 if pattern == "CUBIC" else 0) * (1 if k != 1 else -1))
    elif pattern == "CONCENTRIC":
        for rr in np.arange(r - sp / 2, 0.02, -sp):
            ring = _ring(0, 0, z, rr, 64)
            if sector:
                ring = ring[(ring[:, 0] < 0) & (ring[:, 1] < 0)]
                polyline(img, P(ring), colour, width)
            else:
                polyline(img, P(ring), colour, width, closed=True)
        return
    elif pattern == "GYROID":
        per = sp * 2.4
        for o in np.arange(-r, r, per):
            xs = np.linspace(-r, r, 60)
            ys = o + per * 0.25 * np.sin(xs / per * 2 * math.pi)
            keep = xs * xs + ys * ys <= r * r
            if sector:
                keep &= (xs < 0) & (ys < 0)
            q = np.column_stack([xs, ys, np.full(len(xs), z)])[keep]
            if len(q) > 1:
                polyline(img, P(q), colour, width)
        return
    else:
        scan(45, sp)
    for a, b in lines:
        if sector:
            # clip to the quarter facing the viewer (x<0, y<0)
            t = np.linspace(0, 1, 40)
            q = a[None] + (b - a)[None] * t[:, None]
            q = q[(q[:, 0] < 0) & (q[:, 1] < 0)]
            if len(q) < 2:
                continue
            a, b = q[0], q[-1]
        polyline(img, P([(a[0], a[1], z), (b[0], b[1], z)]), colour, width)


# --------------------------------------------------------------------------
# Legend samples (0.20): a small picture of a line type for a legend row
# --------------------------------------------------------------------------

def legend_swatch(kind, colour=None):
    """A 40 x 20 (design px) sample: 'line', 'thick', 'dash', 'dot', 'dots',
    'box' (outline), 'fill', 'bar', 'curve', 'num:<n>', 'grad' (dark to
    bright: print order)."""
    c = list(colour) if colour is not None else list(INK)
    if len(c) < 4:
        c = c[:3] + [1.0]
    w, h = 40, 20
    img = np.empty((int(round(h * PX[0])), int(round(w * PX[0])), 4), np.float32)
    img[:] = PANEL
    y = h / 2
    if kind in ("line", "thick"):
        polyline(img, [(4, y), (w - 4, y)], c, 2.6 if kind == "thick" else 1.4)
    elif kind == "dash":
        polyline(img, [(4, y), (w - 4, y)], c, 1.2, dash=3.0)
    elif kind == "dot":
        dots(img, [(w / 2, y)], c, 2.6)
    elif kind == "dots":
        dots(img, [(10, y), (20, y), (30, y)], c, 1.6)
    elif kind == "box":
        polyline(img, [(8, 4), (w - 8, 4), (w - 8, h - 4), (8, h - 4)], c, 1.2, closed=True)
    elif kind == "fill":
        fill_poly(img, [(8, 4), (w - 8, 4), (w - 8, h - 4), (8, h - 4)], c)
    elif kind == "bar":
        for i, t in enumerate((0.35, 0.8, 0.55, 0.95, 0.45)):
            fill_poly(img, [(6 + i * 6, 3), (10 + i * 6, 3), (10 + i * 6, 3 + t * 14),
                            (6 + i * 6, 3 + t * 14)], c)
    elif kind == "curve":
        xs = np.linspace(4, w - 4, 20)
        polyline(img, np.column_stack([xs, 4 + (xs - 4) / (w - 8) * 12]), c, 1.4)
    elif kind == "grad":
        for i in range(8):
            t = i / 7
            cc = [PANEL[k] + (c[k] - PANEL[k]) * (0.35 + 0.65 * t) for k in range(3)] + [1.0]
            polyline(img, [(4 + i * 4, y), (8 + i * 4, y)], cc, 2.4)
    elif kind.startswith("num:"):
        marker(img, kind[4:], w / 2, y)
    return img


# --------------------------------------------------------------------------
# 0.22: the hot-end shape and the calibration catalogue
# --------------------------------------------------------------------------

HOT_Z = (0.36, 0.62, 0.98, 1.0)     # heights (as the editor's table)
HOT_R = (0.96, 0.52, 0.30, 1.0)     # radii


def _box(img, x0, y0, x1, y1, colour, fill=True, alpha=1.0, width=0.8):
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    if fill:
        fill_poly(img, pts, colour, alpha)
    else:
        polyline(img, pts, colour, width, closed=True, alpha=alpha)


def hotend_drawing(rows, clear_deg=None, size=BIG):
    """The hot end's side outline (mirrored about the nozzle axis) from its
    rows (h, r): numbered heights on the left, radii on the right (in the
    table's order), and the steepest strand that clears it, dashed."""
    img = canvas(size, PANEL, grid=False)
    W, H = design(img)
    rows = [(float(h), float(r)) for h, r in rows]
    if not rows:
        text(img, "no rows", W / 2, H / 2, WARN, 7.0, align="center")
        return img
    srt = sorted(rows)
    hmax = max(max(h for h, _ in srt), 1.0)
    rmax = max(max(r for _, r in srt), 1.0)
    top = hmax * 1.15 + 1.0
    sc = min((W - 96) / (2 * rmax), (H - 50) / top)
    cx, by = W / 2, 24.0

    def Pt(r, h):
        return (cx + r * sc, by + h * sc)

    outline = ([Pt(-srt[-1][1], top)] + [Pt(-r, h) for h, r in reversed(srt)]
               + [Pt(r, h) for h, r in srt] + [Pt(srt[-1][1], top)])
    fill_poly(img, outline, FAINT, 0.55)
    polyline(img, outline, INK, 1.2)
    polyline(img, [(cx, by - 10), (cx, H - 20)], DIM, 0.8, dash=3.0)
    polyline(img, [(14, by), (W - 14, by)], GRID, 0.8)
    if clear_deg is not None and clear_deg < 89.5:
        t = math.radians(clear_deg)
        L = min((W / 2 - 40) / max(math.cos(t), 1e-3), (H - by - 24) / max(math.sin(t), 1e-3))
        for sgn in (1, -1):
            polyline(img, [(cx, by), (cx + sgn * L * math.cos(t), by + L * math.sin(t))],
                     GOOD, 1.1, dash=3.0, alpha=0.9)
        text(img, f"strands up to {clear_deg:.0f} deg clear it", cx, by - 13, GOOD, 5.5,
             align="center")
    used = []
    order = sorted(range(len(rows)), key=lambda i: rows[i][0])
    for i in order:
        h, r = rows[i]
        x, y = Pt(r, h)
        polyline(img, [(cx, y), (x, y)], HOT_R, 1.0, alpha=0.9)
        dots(img, [(x, y)], HOT_R, 1.6)
        dots(img, [(cx, y)], HOT_Z, 1.4)
        ly = max(y, (used[-1] + 14) if used else y)
        used.append(ly)
        polyline(img, [(cx - 3, y), (40, ly)], HOT_Z, 0.6, alpha=0.45)
        polyline(img, [(x + 3, y), (W - 40, ly)], HOT_R, 0.6, alpha=0.45)
        marker(img, i + 1, 14, ly, HOT_Z, 5.5)
        text(img, f"{h:g}", 23, ly - 3, HOT_Z, 6.0)
        marker(img, i + 1, W - 14, ly, HOT_R, 5.5)
        text(img, f"{r:g}", W - 23, ly - 3, HOT_R, 6.0, align="right")
    text(img, "height above tip (mm)", 8, H - 11, HOT_Z, 5.5)
    text(img, "radius (mm)", W - 8, H - 11, HOT_R, 5.5, align="right")
    return img


def catalogue_segments(cat, tp):
    """Per piece: [(a, b, class)] of the sliced catalogue's printed lines,
    and its skipped lines [(a, b)]."""
    from ..core import lattice as lt
    dx, dy, _ = cat["grid"]
    boxes = np.array([p["box"] for p in cat["pieces"]], float).reshape(-1, 4)
    m = 0.6 * min(dx, dy)
    segs = [[] for _ in cat["pieces"]]
    skipped = [[] for _ in cat["pieces"]]
    if tp is None or not len(boxes):
        return segs, skipped

    def owner(q):
        i = np.nonzero((boxes[:, 0] - m <= q[0]) & (q[0] <= boxes[:, 2] + dx + m)
                       & (boxes[:, 1] - m <= q[1]) & (q[1] <= boxes[:, 3] + m))[0]
        return int(i[0]) if len(i) else -1

    cls = tp.meta.get("lattice_class", np.zeros(len(tp.pos), np.int8))
    P = tp.pos
    for i in range(1, len(P)):
        if tp.travel[i]:
            continue
        o = owner(P[i])
        if o >= 0:
            segs[o].append((P[i - 1], P[i], int(cls[i]) if cls[i] >= 0 else lt.STRUT))
    for row in np.asarray(tp.meta.get("lattice_skipped", np.zeros((0, 6))), float).reshape(-1, 6):
        o = owner(row[3:])
        if o >= 0:
            skipped[o].append((row[:3], row[3:]))
    return segs, skipped


def slices_as(c):
    """What a piece's span sliced as, in a few words."""
    from ..core import lattice as lt
    names = ((lt.BRIDGE, "bridge"), (lt.CANT, "cantilever"), (lt.HANG, "unsupported"),
             (lt.STRUT, "strut"), (lt.DOWN, "down"), (lt.BRACE, "support"))
    bits = [f"{c[k]} {n}" for k, n in names if c.get(k)]
    if c.get("skipped"):
        bits.append(f"{c['skipped']} left out")
    return "span: " + (", ".join(bits) if bits else "nothing")


def _segs_by_colour(segs, f):
    """{(colour, width): [(p, q) 2D]} so each colour is one stroke call (a
    call costs the whole picture: few calls keep big pictures fast)."""
    from ..core import lattice as lt
    out = {}
    for a, b, c in segs:
        key = (LAT_COLOURS.get(c, GOOD), 1.5 if c != lt.DOWN else 1.1)
        out.setdefault(key, []).append((f(a), f(b)))
    return out


def _txt(s):
    """Drawn text: the stroke font has no middle dot."""
    return str(s).replace("  ·  ", ", ").replace("·", ",")


LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def table_letter(i):
    """0.27: the tables of the catalogue are A, B, C ... (plate, window, report)."""
    return LETTERS[i % 26] + ("" if i < 26 else str(i // 26))


def _cat_cell(img, cat, p, segs, skipped, x0, y0, w, h, classes=None, labels=True,
              text_size=6.0, side_only=False, sc_fixed=None, ztop=None, warn=False):
    """One piece in the box (x0, y0, w, h) (design px, y up): its side view
    (X-Z) above its top view (X-Y), its number and (labels) its settings and
    what its span sliced as. side_only (0.27, the tables): the side view
    above the top view at the scale sc_fixed, its number small in the corner
    (red: a line left out or unsupported). Drawn on a small picture of its own, then put
    in place (every stroke costs its whole picture)."""
    from ..core import calibration as cb, lattice as lt
    k = PX[0]
    X0, Y0 = int(math.floor(x0 * k)), int(math.floor(y0 * k))
    X1, Y1 = min(int(math.ceil((x0 + w) * k)), img.shape[1]), \
        min(int(math.ceil((y0 + h) * k)), img.shape[0])
    sub = img[Y0:Y1, X0:X1].copy()
    ox0, oy0 = X0 / k, Y0 / k
    x0, y0 = x0 - ox0, y0 - oy0
    dx, dy, dz = cat["grid"]
    bx0, by0, bx1, by1 = p["box"]
    bx1 += dx
    if ztop is None:
        ztop = float(cat["points"][p["idx"], 2].max()) if len(p["idx"]) else dz
    span_x = max(bx1 - bx0, 1.0)
    if side_only:
        depth = by1 - by0
        sc = sc_fixed or min((w - 12) / span_x,
                             (h - text_size - 10) / max(ztop * 1.05 + 1.7 * depth, 1e-6))
        ox = x0 + (w - span_x * sc) / 2
        top_y = y0 + max((h - text_size - 6 - (ztop + 1.7 * depth) * sc) / 2, 3.0)
        side_y = top_y + 1.7 * depth * sc
    else:
        lab_h = (3 * text_size + 14) if labels else 0.0
        z_room = ztop * 1.3 + 0.3 * dz
        y_room = (by1 - by0)
        sc = min((w - 36) / span_x, (h - lab_h - 14) / max(z_room + y_room + 0.8 * dy, 1.0))
        ox = x0 + 28 + (w - 36 - span_x * sc) / 2
        top_y = y0 + lab_h + 5
        side_y = top_y + y_room * sc + 0.8 * dy * sc

    def S(q):
        return (ox + (q[0] - bx0) * sc, side_y + q[2] * sc)

    def T(q):
        return (ox + (q[0] - bx0) * sc, top_y + (q[1] - by0) * sc)

    if side_only:
        _stroke(sub, [[(ox - 4, side_y), (ox + span_x * sc + 4, side_y)]], GRID, 0.8)
    else:
        _stroke(sub, [[(x0 + 22, side_y), (x0 + w - 4, side_y)]], GRID, 0.8)
    for (col, wd), ss in _segs_by_colour(segs, S).items():
        _stroke(sub, ss, col, wd)
    for (col, wd), ss in _segs_by_colour(segs, T).items():
        _stroke(sub, ss, col, 0.9, alpha=0.8)
    if skipped:
        _stroke(sub, [(S(a), S(b)) for a, b in skipped], SKIP_RED, 1.2, dash=2.0)
    pts = cat["points"][p["idx"]]
    dots(sub, [S(q) for q in pts], WHITE, 0.9)
    if len(p["span"]):
        dots(sub, [S(q) for q in cat["points"][p["span"]]], MARK, 1.0)
    if side_only:
        text(sub, str(p["n"]), x0 + 4, y0 + h - text_size - 3, WARN if warn else DIM,
             text_size)
    else:
        marker(sub, p["n"], x0 + 12, side_y + ztop * sc * 0.5, MARK, 7.0)
    if labels and not side_only:
        head, vals = cb.piece_label(p)
        text(sub, head, x0 + 6, y0 + lab_h - text_size - 4, INK, text_size)
        text(sub, vals, x0 + 6, y0 + lab_h - 2 * text_size - 8,
             MARK if p["variant"] else DIM, text_size)
        if classes is not None:
            text(sub, slices_as(classes), x0 + 6, y0 + lab_h - 3 * text_size - 12,
                 WARN if (classes.get(lt.HANG) or classes.get("skipped")) else DIM,
                 text_size * 0.9)
    img[Y0:Y1, X0:X1] = sub


def _block_geometry(b, ts):
    """(label column width, header height) of a table."""
    rows_l = b["row_labels"]
    lw = (max(len(s) for s in rows_l) * ts * 0.75 + 12) if any(rows_l) else 2.0
    head = ts + 10 + (ts + 6 if any(b["col_labels"]) else 0)
    return lw, head


def _block_draw(img, cat, bi, segs, skipped, x0, y0, w, h, classes=None, title=None,
                ts=6.0):
    """0.27: one table of the catalogue in the box (y up): the axis names,
    the column values on top, the row values on the left, a side view per
    cell at one scale with its number (red: a line left out or
    unsupported). title: a line above it (the JPG)."""
    from ..core import lattice as lt
    b = cat["blocks"][bi]
    cells = b["cells_n"]
    nr, nc = len(cells), len(cells[0])
    lw, head = _block_geometry(b, ts)
    if title:
        head += ts * 1.3 + 10
    cw = (w - lw) / nc
    chh = min((h - head) / nr, cw * 1.4)
    y = y0 + h - max((h - head - chh * nr) / 2, 0.0)
    if title:
        text(img, _txt(title), x0 + 2, y - ts * 1.3 - 2, INK, ts * 1.3)
        y -= ts * 1.3 + 10
    if b["x_title"]:
        text(img, b["x_title"], x0 + lw + cw * nc / 2, y - ts, DIM, ts * 0.9, align="center")
    if any(b["row_labels"]) and b["y_title"]:
        text(img, b["y_title"], x0 + 2, y - ts, DIM, ts * 0.9)
    y -= ts + 10
    if any(b["col_labels"]):
        for c, lab in enumerate(b["col_labels"]):
            text(img, lab, x0 + lw + (c + 0.5) * cw, y - ts, MARK, ts, align="center")
        y -= ts + 6
    gtop = y
    gx0, gx1 = x0 + lw, x0 + lw + nc * cw
    frames = [[(gx0, gtop - r * chh), (gx1, gtop - r * chh)] for r in range(nr + 1)]
    frames += [[(gx0 + c * cw, gtop), (gx0 + c * cw, gtop - nr * chh)] for c in range(nc + 1)]
    _stroke(img, frames, GRID, 0.7)
    dx = cat["grid"][0]
    ns = [n for row in cells for n in row]
    spans = [cat["pieces"][n]["box"][2] + dx - cat["pieces"][n]["box"][0] for n in ns]
    zt = max(float(cat["points"][cat["pieces"][n]["idx"], 2].max()) for n in ns)
    zt = max(zt, cat["grid"][2])
    scale = min((cw - 12) / max(max(spans), 1.0),
                (chh - ts - 12) / max(zt * 1.05 + 1.7 * cat["grid"][1], 1e-6))
    for r, row in enumerate(cells):
        cy = gtop - (r + 1) * chh
        if b["row_labels"][r]:
            text(img, b["row_labels"][r], x0 + lw - 6, cy + chh / 2 - ts / 2, MARK, ts,
                 align="right")
        for c, n in enumerate(row):
            p = cat["pieces"][n]
            cl = classes[n] if classes else None
            warn = bool(cl and (cl.get(lt.HANG) or cl.get("skipped")))
            _cat_cell(img, cat, p, segs[n], skipped[n], gx0 + c * cw + 1, cy + 1, cw - 2,
                      chh - 2, labels=False, side_only=True, sc_fixed=scale, ztop=zt,
                      warn=warn, text_size=ts * 0.9)


def _plate(img, cat, x0, y0, w, h, bed=None):
    """The plate from above in the box: every piece, numbered (on a picture
    of its own, put in place)."""
    k = PX[0]
    X0, Y0 = int(math.floor(x0 * k)), int(math.floor(y0 * k))
    X1, Y1 = min(int(math.ceil((x0 + w) * k)), img.shape[1]), \
        min(int(math.ceil((y0 + h) * k)), img.shape[0])
    sub = img[Y0:Y1, X0:X1].copy()
    _plate_draw(sub, cat, x0 - X0 / k, y0 - Y0 / k, w, h, bed)
    img[Y0:Y1, X0:X1] = sub


def _plate_draw(img, cat, x0, y0, w, h, bed=None):
    """0.27: the bed from above (front at the bottom), the tables framed with
    their letter, the pieces in their colour with their number."""
    pw, pd, _ = cat["size"]
    BW, BD = (float(bed[0]), float(bed[1])) if bed else (pw, pd)
    BW, BD = max(BW, pw), max(BD, pd)
    hh = h - 12
    sc = min(w / max(BW, 1.0), hh / max(BD, 1.0))
    bx, by = x0 + (w - BW * sc) / 2, y0 + 12 + (hh - BD * sc) / 2
    ox, oy = bx + (BW - pw) / 2 * sc, by + (BD - pd) / 2 * sc
    if bed:
        _box(img, bx, by, bx + BW * sc, by + BD * sc, GRID, fill=False, width=0.8)
    text(img, "front", bx + BW * sc / 2, by - 9, DIM, 5.0, align="center")
    dx, dy, _ = cat["grid"]
    pad = 0.7 * dx
    frames = []
    for bi, b in enumerate(cat.get("blocks", [])):
        ps = [cat["pieces"][n] for row in b["cells_n"] for n in row]
        fx0 = ox + (min(p["box"][0] for p in ps) - pad) * sc
        fx1 = ox + (max(p["box"][2] for p in ps) + dx + pad) * sc
        fy0 = oy + (min(p["box"][1] for p in ps) - pad) * sc
        fy1 = oy + (max(p["box"][3] for p in ps) + pad) * sc
        frames.append((bi, fx0, fy0, fx1, fy1))
        polyline(img, [(fx0, fy0), (fx1, fy0), (fx1, fy1), (fx0, fy1)], DIM, 0.6,
                 closed=True, alpha=0.6)
    numbers = 2 * dy * sc >= 5.0
    for p in cat["pieces"]:
        x_0, y_0, x_1, y_1 = p["box"]
        x_1 += dx
        col = {"BRIDGE": LAT_COLOURS[2], "CANT": LAT_COLOURS[3]}.get(p["kind"], LAT_COLOURS[0])
        _box(img, ox + x_0 * sc, oy + y_0 * sc, ox + x_1 * sc, oy + max(y_1 * sc, y_0 * sc + 1.5),
             col, alpha=0.9)
        if numbers:
            text(img, str(p["n"]), ox + x_1 * sc + 1.5, oy + y_0 * sc - 0.5, INK,
                 min(4.5, max(dy * sc * 1.6, 3.0)))
    for bi, fx0, fy0, fx1, fy1 in frames:
        marker(img, table_letter(bi), fx0, fy1, MARK, 5.5)


def catalogue_overview(cat, size=BIG, bed=None):
    """The plate from above: the tables lettered, every piece numbered (the
    window's first page)."""
    img = canvas(size, PANEL, grid=False)
    W, H = design(img)
    _plate(img, cat, 8, 8, W - 16, H - 16, bed)
    return img


def catalogue_block(cat, bi, segs, skipped, classes=None, size=BIG):
    """0.27: one table of the catalogue (the window's pages)."""
    img = canvas(size, PANEL, grid=False)
    W, H = design(img)
    _block_draw(img, cat, bi, segs, skipped, 6, 6, W - 12, H - 12, classes)
    return img


def catalogue_piece(cat, i, segs, skipped, cell=(300, 170)):
    """0.26: one piece on its own picture (the report's cards): side view
    above the top view, its number. Rows bottom to top."""
    W, H = cell
    k = PX[0]
    img = np.empty((int(round(H * k)), int(round(W * k)), 4), np.float32)
    img[:] = PANEL
    _cat_cell(img, cat, cat["pieces"][i], segs[i], skipped[i], 2, 2, W - 4, H - 4,
              labels=False)
    return img


def catalogue_plate(cat, cell=(560, 300), bed=None):
    """0.26: the plate from above, the tables lettered, every piece numbered
    (for the report)."""
    W, H = cell
    k = PX[0]
    img = np.empty((int(round(H * k)), int(round(W * k)), 4), np.float32)
    img[:] = PANEL
    _plate(img, cat, 10, 6, W - 20, H - 12, bed)
    return img


def catalogue_report_block(cat, bi, segs, skipped, classes=None, cell=(120, 100)):
    """0.27: a table for the report (its size from its cells)."""
    b = cat["blocks"][bi]
    ts = 6.0
    lw, head = _block_geometry(b, ts)
    nr, nc = len(b["cells_n"]), len(b["cells_n"][0])
    W, H = lw + nc * cell[0] + 8, head + nr * cell[1] + 8
    k = PX[0]
    img = np.empty((int(round(H * k)), int(round(W * k)), 4), np.float32)
    img[:] = PANEL
    _block_draw(img, cat, bi, segs, skipped, 4, 4, W - 8, H - 8, classes, ts=ts)
    return img


def catalogue_sheet(cat, segs, skipped, classes, header=(), cell=(130, 110), bed=None):
    """The whole catalogue as one picture (the JPG): a header with the
    settings, the plate from above, then every table (lettered as on the
    plate). Rows bottom to top (Blender images)."""
    from ..core import calibration as cb
    ts = 6.0
    sizes = []
    for b in cat["blocks"]:
        lw, head = _block_geometry(b, ts)
        nr, nc = len(b["cells_n"]), len(b["cells_n"][0])
        sizes.append((lw + nc * cell[0], head + ts * 1.3 + 10 + nr * cell[1]))
    W = max(max((s[0] for s in sizes), default=0) + 24, 600)
    head_h = 22 + 10 * max(len(header) - 1, 0) + 8
    ov_h = 240
    H = head_h + ov_h + sum(s[1] + 18 for s in sizes) + 10
    k = PX[0]
    img = np.empty((int(round(H * k)), int(round(W * k)), 4), np.float32)
    img[:] = PANEL
    y = H - 18
    for i, line in enumerate(header):
        text(img, _txt(line), 12, y, MARK if i == 0 else INK, 8.0 if i == 0 else 6.0)
        y -= 14 if i == 0 else 10
    _plate(img, cat, 20, H - head_h - ov_h + 6, W - 40, ov_h - 12, bed)
    y = H - head_h - ov_h - 8
    for bi, (bw, bh) in enumerate(sizes):
        b = cat["blocks"][bi]
        _block_draw(img, cat, bi, segs, skipped, 12, y - bh, bw, bh, classes,
                    title=f"{table_letter(bi)}   {b['title']}", ts=ts)
        y -= bh + 18
    return img
