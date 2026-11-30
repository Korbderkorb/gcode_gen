"""Hot-end shapes for the collision check (0.22): presets and your own.

A hot end is a list of (height above the nozzle tip, radius) in mm: the
widest the hot end reaches at that height, all around (the check treats it
as round). Between two rows the radius changes linearly; above the last
row it stays.

The built-in shapes are APPROXIMATE (not measured on the machines): they
carry measured=False and the slice says so until you measure yours and save
it as your own preset (printers.USER_HOTENDS, in the printers file).

No bpy in here.
"""

from . import printers

# id: (label, rows, note). Approximate.
BUILTIN = {
    "generic": ("Generic (cautious)", [(0.0, 0.5), (2.0, 3.0), (5.0, 6.0), (15.0, 12.0),
                                       (25.0, 18.0)],
                "The 0.10-0.21 default: wide and low. Overstates collisions on slim hot ends"),
    "slim": ("Slim nozzle, no duct (V6 / Revo style)", [(0.0, 0.5), (1.5, 2.5), (3.0, 4.0),
                                                       (6.0, 4.0), (6.5, 12.0), (18.0, 12.0)],
             "A long nozzle under a heater block, the part fan far up"),
    "bambu_x1p1": ("Bambu X1 / P1 / P2S (approx.)", [(0.0, 0.5), (1.5, 2.0), (3.0, 3.5),
                                                     (4.0, 11.0), (14.0, 14.0), (20.0, 22.0)],
                   "Nozzle under the silicone sock, the fan duct at the front"),
    "bambu_a1": ("Bambu A1 (approx.)", [(0.0, 0.5), (1.5, 2.0), (3.0, 3.5), (4.0, 10.0),
                                        (14.0, 13.0), (20.0, 20.0)],
                 "Like the X1 / P1, a smaller sock"),
    "bambu_h2d": ("Bambu H2D (approx.)", [(0.0, 0.5), (1.5, 2.0), (3.0, 3.5), (4.0, 12.0),
                                          (12.0, 14.0), (18.0, 30.0)],
                  "Two hot ends side by side: the round shape reaches as far as the "
                  "second nozzle on every side, overstating the other sides"),
}


def for_printer(slug):
    """The built-in hot end a printer brings."""
    s = str(slug or "").lower()
    if "h2d" in s or "h2s" in s or "h2c" in s:
        return "bambu_h2d"
    if "a1" in s:
        return "bambu_a1"
    if s.startswith("bambu") or "x1" in s or "p1" in s or "p2s" in s:
        return "bambu_x1p1"
    return "generic"


def all_presets():
    """{id: {"label", "rows", "measured", "note", "user", "printer"}}: built-in
    first, then the user's (ids 'user:<name>')."""
    out = {}
    for k, (label, rows, note) in BUILTIN.items():
        out[k] = {"label": label, "rows": list(rows), "measured": False, "note": note,
                  "user": False, "printer": ""}
    for k, h in printers.USER_HOTENDS.items():
        out[k] = {"label": h.get("label", k), "rows": clean(h.get("rows") or []),
                  "measured": bool(h.get("measured", True)), "note": h.get("note", ""),
                  "user": True, "printer": h.get("printer", "")}
    return out


def get(pid):
    return all_presets().get(pid) or all_presets()["generic"]


def printer_default(slug):
    """The user's preset made for this printer, else the built-in one."""
    for k, h in printers.USER_HOTENDS.items():
        if h.get("printer") == slug:
            return k
    return for_printer(slug)


def clean(rows):
    """Rows as sorted (h, r) pairs, h >= 0, r > 0, duplicate heights merged
    (the wider radius)."""
    by = {}
    for row in rows:
        try:
            h, r = float(row[0]), abs(float(row[1]))
        except (TypeError, ValueError, IndexError):
            continue
        h = max(h, 0.0)
        by[round(h, 4)] = max(by.get(round(h, 4), 0.0), r)
    return sorted(by.items())


def to_text(rows):
    """The flat 'h, r, h, r' string the collision check reads."""
    return ", ".join(f"{h:g}, {r:g}" for h, r in clean(rows))


def from_text(text):
    nums = []
    for v in str(text or "").replace(";", ",").split(","):
        v = v.strip()
        if v:
            try:
                nums.append(float(v))
            except ValueError:
                pass
    return clean([(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)])


def radius(rows, h):
    rows = clean(rows)
    if not rows:
        return 0.0
    if h <= rows[0][0]:
        return rows[0][1]
    for (h0, r0), (h1, r1) in zip(rows, rows[1:]):
        if h <= h1:
            t = (h - h0) / (h1 - h0) if h1 > h0 else 1.0
            return r0 + (r1 - r0) * t
    return rows[-1][1]


def clear_angle(rows, skip=0.5):
    """The steepest strand (degrees from horizontal) that can rise from the
    nozzle tip without entering the hot end: min over heights of
    atan(h / r(h)) (heights below 'skip' mm left out: the tip touches the
    node it prints at). Material rising more steeply next to the nozzle
    collides."""
    import math
    rows = clean(rows)
    if not rows:
        return 90.0
    hs = sorted({h for h, _ in rows} | {skip})
    best = 90.0
    for h in hs:
        if h < skip:
            continue
        r = radius(rows, h)
        if r > 1e-6:
            best = min(best, math.degrees(math.atan2(h, r)))
    return best


def save_user(name, rows, measured=True, printer="", note=""):
    """Save (or replace) a user preset; returns its id."""
    import re
    pid = "user:" + (re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_") or "hot_end")
    if printer:
        # one preset per printer is its default: the others lose the mark
        for k, h in printers.USER_HOTENDS.items():
            if h.get("printer") == printer and k != pid:
                h["printer"] = ""
    printers.USER_HOTENDS[pid] = {"label": str(name), "rows": [list(r) for r in clean(rows)],
                                  "measured": bool(measured), "printer": printer or "",
                                  "note": note}
    printers.save_user()
    return pid


def delete_user(pid):
    if pid in printers.USER_HOTENDS:
        del printers.USER_HOTENDS[pid]
        printers.save_user()
        return True
    return False
