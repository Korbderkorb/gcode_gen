"""Pictures for the sidebar, drawn with numpy and shown as icons.

Panels cannot draw, but an icon can be any image (the Path Systems trick):
every graph is a square image in a preview collection, keyed by what it
shows, so it is only drawn again when that changes. Rows run bottom to top.
"""

import math

import bpy.utils.previews
import numpy as np

SIZE = 128
MOST = 160
PANEL = (0.11, 0.11, 0.12, 1.0)
GRID = (0.22, 0.22, 0.24, 1.0)
WHITE = (0.92, 0.92, 0.92, 1.0)
DIM = (0.45, 0.45, 0.48, 1.0)
WARN = (0.95, 0.30, 0.25, 1.0)

COLOURS = {
    "PRINTER": (0.62, 0.62, 0.70, 1.0),
    "ANALYZE": (0.25, 0.60, 0.98, 1.0),
    "SETTINGS": (0.15, 0.80, 0.78, 1.0),
    "SLICE": (0.38, 0.82, 0.36, 1.0),
    "MODIFY": (0.96, 0.78, 0.22, 1.0),
    "PREVIEW": (0.98, 0.56, 0.20, 1.0),
    "EXPORT": (0.94, 0.33, 0.42, 1.0),
}

DIGITS = {
    '1': "00100 01100 00100 00100 00100 00100 01110",
    '2': "01110 10001 00001 00110 01000 10000 11111",
    '3': "11110 00001 00001 01110 00001 00001 11110",
    '4': "00010 00110 01010 10010 11111 00010 00010",
    '5': "11111 10000 11110 00001 00001 10001 01110",
    '6': "00110 01000 10000 11110 10001 10001 01110",
    '7': "11111 00001 00010 00100 01000 01000 01000",
    '8': "01110 10001 10001 01110 10001 10001 01110",
    '9': "01110 10001 10001 01111 00001 00010 01100",
    '0': "01110 10001 10011 10101 11001 10001 01110",
}

# a small font for dimensions on the drawings (5x7, rows top to bottom)
GLYPHS = dict(DIGITS)
GLYPHS.update({
    '.': "00000 00000 00000 00000 00000 01100 01100",
    'x': "00000 00000 10001 01010 00100 01010 10001",
    '-': "00000 00000 00000 11111 00000 00000 00000",
    'm': "00000 00000 11010 10101 10101 10101 10101",
    'X': "10001 10001 01010 00100 01010 10001 10001",
    'Y': "10001 10001 01010 00100 00100 00100 00100",
    'Z': "11111 00001 00010 00100 01000 10000 11111",
    ' ': "00000 00000 00000 00000 00000 00000 00000",
    '%': "11001 11010 00010 00100 01000 01011 10011",
    '/': "00001 00010 00010 00100 01000 01000 10000",
})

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


def icon(key, draw):
    if _collection is None:
        return 0
    known = _collection.get(key)
    if known is not None:
        return known.icon_id
    try:
        picture = np.ascontiguousarray(draw(), np.float32)
    except Exception:
        import traceback
        traceback.print_exc()
        picture = canvas()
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


def badge(text, colour):
    size = 64
    y, x = np.mgrid[0:size, 0:size] + 0.5
    r = np.hypot(x - size / 2, y - size / 2)
    image = np.zeros((size, size, 4), np.float32)
    image[..., :3] = colour[:3]
    image[..., 3] = np.clip(size / 2 - 1 - r, 0, 1)
    rows = DIGITS[text].split()
    scale = 6
    width, height = 5 * scale, 7 * scale
    left, top = (size - width) // 2, (size + height) // 2
    for row, bits in enumerate(rows):
        for col, bit in enumerate(bits):
            if bit == '1':
                y0 = top - (row + 1) * scale
                x0 = left + col * scale
                image[y0:y0 + scale, x0:x0 + scale, :3] = (0.06, 0.06, 0.07)
    return image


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


# --------------------------------------------------------------------------
# Line drawings (pixel coordinates, y up)
# --------------------------------------------------------------------------

BIG = 256
INK = (0.80, 0.82, 0.86, 1.0)
FAINT = (0.36, 0.37, 0.41, 1.0)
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


def dots(img, pts, colour, r=0.6, alpha=1.0):
    """Stamp a disc of radius r (px) at every point (n,2)."""
    if len(pts) == 0:
        return
    h, w = img.shape[:2]
    ox, oy = _disc(r)
    p = np.round(np.asarray(pts, float)).astype(np.int64)
    X = (p[:, 0][:, None] + ox[None, :]).ravel()
    Y = (p[:, 1][:, None] + oy[None, :]).ravel()
    ok = (X >= 0) & (X < w) & (Y >= 0) & (Y < h)
    X, Y = X[ok], Y[ok]
    if alpha >= 1.0:
        img[Y, X] = colour
    else:
        img[Y, X, :3] = img[Y, X, :3] * (1 - alpha) + np.array(colour[:3]) * alpha


def polyline(img, pts, colour, width=1.0, closed=False, alpha=1.0, dash=0.0):
    pts = np.asarray(pts, float)
    if len(pts) < 2:
        return
    if closed:
        pts = np.vstack([pts, pts[:1]])
    seg = np.diff(pts, axis=0)
    L = np.hypot(seg[:, 0], seg[:, 1])
    out = []
    for a, d, ln in zip(pts[:-1], seg, L):
        n = max(int(ln * 2.0), 1)
        t = np.arange(n + 1) / n
        q = a[None, :] + d[None, :] * t[:, None]
        if dash > 0:
            s = np.cumsum(np.r_[0, np.hypot(*np.diff(q, axis=0).T)])
            q = q[(s // dash) % 2 == 0]
        out.append(q)
    dots(img, np.vstack(out), colour, max(width * 0.5, 0.5), alpha)


def fill_poly(img, pts, colour, alpha=1.0):
    from ..core.polygons import points_in_polygon
    pts = np.asarray(pts, float)
    h, w = img.shape[:2]
    x0, y0 = np.floor(pts.min(axis=0)).astype(int)
    x1, y1 = np.ceil(pts.max(axis=0)).astype(int)
    x0, y0 = max(x0, 0), max(y0, 0)
    x1, y1 = min(x1, w - 1), min(y1, h - 1)
    if x1 < x0 or y1 < y0:
        return
    yy, xx = np.mgrid[y0:y1 + 1, x0:x1 + 1]
    q = np.column_stack([xx.ravel() + 0.5, yy.ravel() + 0.5])
    m = points_in_polygon(q, pts).reshape(yy.shape)
    sub = img[y0:y1 + 1, x0:x1 + 1]
    sub[m, :3] = sub[m, :3] * (1 - alpha) + np.array(colour[:3]) * alpha


def text(img, s, x, y, colour=INK, px=2, align="left", bg=None):
    """Draw s with the 5x7 font; (x, y) is the bottom-left (or centre/right)."""
    s = str(s)
    w = len(s) * 6 * px - px
    if align == "center":
        x -= w / 2
    elif align == "right":
        x -= w
    x, y = int(round(x)), int(round(y))
    if bg is not None:
        h_, w_ = img.shape[:2]
        img[max(y - px, 0):min(y + 8 * px, h_), max(x - px, 0):min(x + w + px, w_)] = bg
    for i, ch in enumerate(s):
        rows = GLYPHS.get(ch, GLYPHS[' ']).split()
        for r, bits in enumerate(rows):
            for c, bit in enumerate(bits):
                if bit == '1':
                    yy = y + (6 - r) * px
                    xx = x + i * 6 * px + c * px
                    if 0 <= yy and yy + px <= img.shape[0] and 0 <= xx and xx + px <= img.shape[1]:
                        img[yy:yy + px, xx:xx + px] = colour


def marker(img, n, x, y, colour=MARK, r=11):
    """A numbered circle (the same numbers stand in front of the settings)."""
    yy, xx = np.mgrid[0:img.shape[0], 0:img.shape[1]]
    d = np.hypot(xx - x, yy - y)
    img[d <= r] = colour
    img[(d > r) & (d <= r + 1.5)] = PANEL
    text(img, str(n), x + 1, y - 7, (0.06, 0.06, 0.07, 1.0), px=2, align="center")


def leader(img, x0, y0, x1, y1, colour=MARK):
    polyline(img, [(x0, y0), (x1, y1)], colour, 1.2, alpha=0.9)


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


def volume_axo(bx, by, bz, model=None, exclude=None):
    """The print volume as an isometric box with its dimensions, and the
    model's bounding box inside it (green when it fits, red when not)."""
    img = canvas(BIG, grid=False)
    pad = max(bx, by, bz) * 0.02
    P = Iso((0, 0, 0), (bx, by, bz), margin=34)
    # the bed
    bed = P([(0, 0, 0), (bx, 0, 0), (bx, by, 0), (0, by, 0)])
    fill_poly(img, bed, (0.19, 0.20, 0.23, 1))
    for gx in np.arange(50, bx, 50):
        polyline(img, P([(gx, 0, 0), (gx, by, 0)]), FAINT, 1.0, alpha=0.5)
    for gy in np.arange(50, by, 50):
        polyline(img, P([(0, gy, 0), (bx, gy, 0)]), FAINT, 1.0, alpha=0.5)
    if exclude:
        xs = [e[0] for e in exclude]
        ys = [e[1] for e in exclude]
        fill_poly(img, P([(min(xs), min(ys), 0), (max(xs), min(ys), 0), (max(xs), max(ys), 0),
                          (min(xs), max(ys), 0)]), WARN, alpha=0.6)
    # the volume: the three hidden edges dashed
    for a, b, ia, ib in _box_edges((0, 0, 0), (bx, by, bz)):
        hidden = (ia[1] == 1 and ib[1] == 1 and ia[0] == 0 and ib[0] == 0) or \
                 (ia == (0, 1, 0) or ib == (0, 1, 0))
        polyline(img, P([a, b]), FAINT if hidden else INK, 1.0 if hidden else 1.6,
                 dash=4 if hidden else 0)
    # the model's bounding box
    fits = True
    if model is not None:
        (x0, y0, z0), (x1, y1, z1) = model
        fits = x0 >= -0.01 and y0 >= -0.01 and z0 >= -0.01 and x1 <= bx + 0.01 \
            and y1 <= by + 0.01 and z1 <= bz + 0.01
        col = GOOD if fits else WARN
        foot = P([(x0, y0, max(z0, 0)), (x1, y0, max(z0, 0)), (x1, y1, max(z0, 0)), (x0, y1, max(z0, 0))])
        fill_poly(img, foot, col, alpha=0.35)
        for a, b, ia, ib in _box_edges((x0, y0, z0), (x1, y1, z1)):
            hidden = ia == (0, 1, 0) or ib == (0, 1, 0)
            polyline(img, P([a, b]), col, 1.0 if hidden else 1.8, alpha=0.6 if hidden else 1.0,
                     dash=3 if hidden else 0)
        top = P([((x0 + x1) / 2, (y0 + y1) / 2, z1)])[0]
        label = f"{_fmt(x1 - x0)}x{_fmt(y1 - y0)}x{_fmt(z1 - z0)}"
        text(img, label, top[0], min(top[1] + 8, BIG - 18), col, px=2, align="center", bg=PANEL)
    # the volume's dimensions, each beside its own edge: X along the front
    # right edge, Y along the front left edge, Z up the right corner
    u = P([(bx / 2, 0, 0)])[0]
    text(img, "X" + _fmt(bx), u[0] + 6, u[1] - 20, INK, px=2, align="left")
    u = P([(0, by / 2, 0)])[0]
    text(img, "Y" + _fmt(by), u[0] - 6, u[1] - 20, INK, px=2, align="right")
    u = P([(bx, 0, bz / 2)])[0]
    text(img, "Z" + _fmt(bz), min(u[0] + 6, BIG - 4 - 6 * 2 * (len(_fmt(bz)) + 1)), u[1],
         INK, px=2, align="left")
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
                         MARK, 1.2)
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
        polyline(img, [(a[0] - 6, a[1]), (a[0] - 10, a[1]), (a[0] - 10, b[1]), (a[0] - 6, b[1])], MARK, 1.2)
        marks = [(1, a, b, "layer"), (2, P([(R * 0.71, -R * 0.71, pitch * 0.5)])[0], None, "segments"),
                 (3, P(ap[:1])[0] if len(ap) else a, None, "dwell"),
                 (4, P([(R, 0, 0)])[0], None, "strand")]
        _place_markers(img, marks)
        return img
    if mode == "WIRE_LATTICE":
        rng = np.random.default_rng(3)
        pts = np.array([[x, y, z] for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (0, 1, 2)], float)
        pts += rng.normal(0, 0.08, pts.shape)
        P = Iso((-1.3, -1.3, -0.1), (1.3, 1.3, 2.2), margin=30)
        nb = int(np.clip(p.get("neighbors", 6), 1, 8))
        d = np.linalg.norm(pts[:, None] - pts[None], axis=2)
        for i in range(len(pts)):
            for j in np.argsort(d[i])[1:nb + 1]:
                if j > i and pts[j, 2] >= pts[i, 2] - 0.2:
                    polyline(img, P(pts[[i, j]]), (0.30, 0.85, 0.55, 1), 1.2, alpha=0.8)
        dots(img, P(pts), WHITE, 2.0)
        c = P([(0, 0, 2.6)])[0]
        cone = P([(0, 0, 2.05), (0.6, 0, 2.9), (-0.6, 0, 2.9)])
        polyline(img, cone, WARN, 1.2, closed=True, alpha=0.8)
        marks = [(1, P(pts[13:14])[0], None, "motif"), (2, P(pts[4:5])[0], None, "neighbours"),
                 (3, c, None, "clearance"), (4, P(pts[26:27])[0], None, "dwell")]
        _place_markers(img, marks)
        return img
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


def _place_markers(img, marks):
    """Numbered circles in a tidy column at the left or right edge (the side
    nearer the thing they point at), spaced evenly, leader lines in."""
    size = img.shape[0]
    sides = {"L": [], "R": []}
    for m in marks:
        a = np.asarray(m[1], float)
        side = m[4] if len(m) > 4 else ("L" if a[0] < size / 2 else "R")
        sides[side].append((m[0], a))
    for side, items in sides.items():
        if not items:
            continue
        items.sort(key=lambda it: -it[1][1])
        x = 14 if side == "L" else size - 14
        ys = []
        for n, a in items:
            y = float(np.clip(a[1], 14, size - 14))
            if ys and ys[-1] - y < 25:
                y = ys[-1] - 25
            ys.append(y)
        # if the column ran off the bottom, slide it all up
        if ys and ys[-1] < 14:
            shift = 14 - ys[-1]
            ys = [min(y + shift, size - 14) for y in ys]
        for (n, a), y in zip(items, ys):
            leader(img, a[0], a[1], x, y)
            dots(img, [a], MARK, 1.8)
            marker(img, n, x, y)


# feature colours, as in the preview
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
    P = Iso((-1, -1, 0), (1, 1, H), margin=40, bottom=22)
    shade_l, shade_r = 0.55, 0.75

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
                   (a_layer[0] + 8, b_layer[1]), (a_layer[0] + 4, b_layer[1])], MARK, 1.2)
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
    _place_markers(img, marks)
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
