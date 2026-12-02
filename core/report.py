"""The print report (0.22): what was printed, with which settings, so a print
can be traced (and its settings loaded back) later.

build() makes a plain dict (also the .json next to the export); html()
turns it into one self-contained page (picture embedded) that prints to
PDF from any browser. No bpy in here: the UI collects the values.
"""

import base64
import html as _h
import json
from datetime import datetime

from .gcode import VERSION, format_duration


def build(info):
    """info: {"model", "blend", "export", "printer", "nozzles", "hotend",
    "materials", "mode", "settings" (flat), "changed" [(name, value,
    default)], "props" (scene values for loading back), "estimate",
    "lattice", "warnings", "catalogue"}: whatever the caller has."""
    r = {"format": "gcode_gen_print_report", "format_version": 1,
         "plugin_version": VERSION, "date": datetime.now().isoformat(timespec="seconds"),
         "notes": ""}
    r.update({k: v for k, v in info.items() if v is not None})
    return r


def _jsonable(o):
    try:
        import numpy as np
        if isinstance(o, np.ndarray):
            return o.tolist()
        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, (np.floating,)):
            return float(o)
    except Exception:
        pass
    if isinstance(o, (set, tuple)):
        return list(o)
    return str(o)


def to_json(r):
    return json.dumps(r, indent=2, default=_jsonable)


def _e(x):
    return _h.escape(str(x))


def _fmt(v):
    if isinstance(v, float):
        return f"{v:.4g}"
    if isinstance(v, (list, tuple)) and len(v) <= 8 and all(isinstance(x, (int, float)) for x in v):
        return ", ".join(_fmt(x) for x in v)
    return str(v)


def _table(rows, head=None, cls=""):
    out = [f'<table class="{cls}">']
    if head:
        out.append("<tr>" + "".join(f"<th>{_e(h)}</th>" for h in head) + "</tr>")
    for row in rows:
        out.append("<tr>" + "".join(f"<td>{_e(_fmt(c))}</td>" for c in row) + "</tr>")
    out.append("</table>")
    return "".join(out)


CSS = """
:root{--bg:#fafafa;--ink:#1c1c1e;--dim:#6b6b70;--line:#d9d9de;--acc:#e8572a;--card:#fff}
@media (prefers-color-scheme:dark){:root{--bg:#1d1d20;--ink:#ececf0;--dim:#9a9aa2;
--line:#38383e;--acc:#ff8a5c;--card:#26262a}}
body{background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,Segoe UI,
sans-serif;margin:0;padding:24px 16px}
main{max-width:960px;margin:0 auto}
h1{font-size:22px;margin:0 0 4px}h2{font-size:15px;margin:28px 0 8px;color:var(--acc);
text-transform:uppercase;letter-spacing:.04em}
.sub{color:var(--dim);margin-bottom:16px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.kpi b{display:block;font-size:18px}.kpi span{color:var(--dim);font-size:12px}
table{border-collapse:collapse;width:100%;background:var(--card);margin:4px 0}
td,th{border-bottom:1px solid var(--line);padding:4px 8px;text-align:left;vertical-align:top}
th{color:var(--dim);font-weight:600}
td:first-child{color:var(--dim);white-space:nowrap}
.changed td{color:var(--ink)}
img{max-width:100%;border:1px solid var(--line);border-radius:8px;background:#000}
.warn{color:#d23f2f}
textarea{width:100%;min-height:90px;background:var(--card);color:var(--ink);
border:1px solid var(--line);border-radius:8px;padding:8px;font:inherit;box-sizing:border-box}
details summary{cursor:pointer;color:var(--dim);margin:6px 0}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px;
break-inside:avoid}
.card img{width:100%;border:none;border-radius:6px;display:block}
.card h3{font-size:14px;margin:8px 0 2px}.card .tested{color:var(--acc);font-weight:600}
.card table td{padding:2px 6px;font-size:12px}.card .sl{color:var(--dim);font-size:12px}
.rate{display:inline-block;border-radius:99px;padding:1px 10px;font-weight:600;font-size:12px;
margin:6px 0 2px;border:1px solid var(--line)}
.rate.GOOD{background:#2e9e5b;color:#fff;border-color:#2e9e5b}
.rate.MID{background:#d9a21b;color:#1c1c1e;border-color:#d9a21b}
.rate.BAD{background:#d23f2f;color:#fff;border-color:#d23f2f}
.rate.NONE{color:var(--dim)}
.note{white-space:pre-wrap;margin-top:4px}
@media print{body{background:#fff;color:#000}textarea{border:1px solid #999}}
"""


def _b64(png):
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def _card(c, pics):
    out = ["<div class='card'>"]
    if pics.get(c.get("n")):
        out.append(f"<img alt='Piece {_e(c.get('n'))}' src='{_b64(pics[c['n']])}'>")
    where = f"{c['table']} · " if c.get("table") else ""
    out.append(f"<h3>{_e(where)}{_e(c.get('label', ''))}</h3>")
    out.append(f"<div class='tested'>{_e(c.get('values') or 'as set')}</div>")
    pw = c.get("printed_with") or {}
    if pw:
        out.append(_table([(k, v) for k, v in pw.items()]))
    if c.get("slices_as"):
        out.append(f"<div class='sl'>{_e(c['slices_as'])}</div>")
    rt = c.get("rating") or "NONE"
    out.append(f"<span class='rate {_e(rt)}'>{_e(c.get('rating_text') or 'not rated')}</span>")
    if c.get("measured_mm"):
        out.append(f" <span class='sl'>measured {_e(_fmt(float(c['measured_mm'])))} mm</span>")
    if c.get("note"):
        out.append(f"<div class='note'>{_e(c['note'])}</div>")
    out.append("</div>")
    return "".join(out)


def _catalogue_cards(cat, pics):
    """0.26: a card per piece: its picture, what it tested, what it printed
    with, what it sliced as, how it came out (rating, measured, note).
    0.27: first the setup (to print it again), then table by table: its
    drawing, then its cards."""
    out = []
    if cat.get("setup_rows"):
        out.append("<h3>Setup</h3>")
        out.append(_table([(k, v) for k, v in cat["setup_rows"]]))
        out.append("<p class='sub'>To print it again: Calibration &gt; Load Calibration Setup "
                   "(the folder button next to Preview Test Pieces) with this report's "
                   ".json or _feedback.json.</p>")
    tables = cat.get("tables") or []
    if tables:
        rated = cat.get("rated") or {}
        if rated:
            out.append(f"<p class='sub'>{rated.get('GOOD', 0)} good · {rated.get('MID', 0)} in "
                       f"between · {rated.get('BAD', 0)} failed · {rated.get('NONE', 0)} not "
                       "rated</p>")
        if pics.get("plate"):
            out.append(f"<p><img alt='The plate from above, tables lettered' "
                       f"src='{_b64(pics['plate'])}'></p>")
        for i, tb in enumerate(tables):
            out.append(f"<h3>{_e(tb.get('letter', ''))} · {_e(tb.get('title', ''))}</h3>")
            if pics.get(f"table{i}"):
                out.append(f"<p><img alt='Table {_e(tb.get('letter', ''))}' "
                           f"src='{_b64(pics[f'table{i}'])}'></p>")
            out.append("<div class='cards'>")
            for c in cat.get("pieces", []):
                if c.get("table") == tb.get("letter"):
                    out.append(_card(c, pics))
            out.append("</div>")
        return "".join(out)
    out += _catalogue_cards_flat(cat, pics)
    return "".join(out)


def _catalogue_cards_flat(cat, pics):
    """Before 0.27 (no tables): the cards one after the other."""
    out = []
    rated = cat.get("rated") or {}
    if rated:
        out.append(f"<p class='sub'>{rated.get('GOOD', 0)} good · {rated.get('MID', 0)} in "
                   f"between · {rated.get('BAD', 0)} failed · {rated.get('NONE', 0)} not rated"
                   "</p>")
    if pics.get("plate"):
        out.append(f"<p><img alt='The plate from above, pieces numbered' "
                   f"src='{_b64(pics['plate'])}'></p>")
    out.append("<div class='cards'>")
    for c in cat.get("pieces", []):
        out.append(_card(c, pics))
    out.append("</div>")
    return out


def html(r, picture_png=None, catalogue_jpg_name=None, pictures=None):
    """The report as one HTML page."""
    est = r.get("estimate") or {}
    title = f"Print report: {r.get('model', 'print')}"
    p = []
    p.append(f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
             f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
             f"<title>{_e(title)}</title><style>{CSS}</style></head><body><main>")
    p.append(f"<h1>{_e(title)}</h1>")
    p.append(f"<div class='sub'>{_e(r.get('date', ''))} · GCODE GEN {_e(r.get('plugin_version'))}"
             f" · {_e(r.get('export') or 'not exported')}</div>")
    k = [("Print time", est.get("time_text")), ("Filament", est.get("filament_text")),
         ("Layers", est.get("layers")), ("Mode", r.get("mode")),
         ("Printer", r.get("printer")), ("Nozzle", r.get("nozzles"))]
    p.append("<div class='grid'>" + "".join(
        f"<div class='kpi'><b>{_e(v)}</b><span>{_e(n)}</span></div>" for n, v in k
        if v not in (None, "")) + "</div>")
    if picture_png:
        b64 = base64.b64encode(picture_png).decode("ascii")
        p.append(f"<h2>Toolpath</h2><img alt='The printed path' src='data:image/png;base64,{b64}'>")
    p.append("<h2>Notes after printing</h2><textarea placeholder='How did it print? "
             "What held, what failed?'></textarea>")
    if r.get("warnings"):
        p.append("<h2>Warnings</h2><ul>" + "".join(f"<li class='warn'>{_e(w)}</li>"
                                                   for w in r["warnings"]) + "</ul>")
    p.append("<h2>Machine</h2>")
    he = r.get("hotend") or {}
    rows = [("Printer", r.get("printer")), ("Nozzle(s)", r.get("nozzles")),
            ("Hot end", f"{he.get('label', '?')} ({'measured' if he.get('measured') else 'approximate'})"),
            ("Hot-end shape (height, radius)", "  ".join(f"{h:g}/{rr:g}"
                                                         for h, rr in he.get("rows") or []))]
    p.append(_table([x for x in rows if x[1]]))
    if r.get("materials"):
        p.append("<h2>Filaments</h2>")
        p.append(_table([(m.get("slot", ""), m.get("name", ""), m.get("type", ""),
                          m.get("colour", ""), f"{m.get('nozzle_temp', '')} °C",
                          f"{m.get('used_g', 0):.1f} g" if m.get("used_g") is not None else "")
                         for m in r["materials"]],
                        head=("Slot", "Name", "Type", "Colour", "Nozzle", "Used")))
    if est:
        p.append("<h2>Estimate</h2>")
        rows = [("Print time", est.get("time_text")), ("Filament", est.get("filament_text")),
                ("Printing", est.get("print_text")), ("Travel", est.get("travel_text")),
                ("Dwells", est.get("dwell_text")), ("Layers", est.get("layers"))]
        rows += [(f"  {n}", t) for n, t in est.get("by_feature") or []]
        p.append(_table([x for x in rows if x[1] not in (None, "")]))
    lat = r.get("lattice")
    if lat:
        p.append("<h2>Point Lattice</h2>")
        p.append(_table([(k_, v) for k_, v in lat.items()]))
    cat = r.get("catalogue")
    if cat:
        p.append("<h2>Calibration catalogue</h2>")
        p.append(_catalogue_cards(cat, pictures or {}))
        if catalogue_jpg_name:
            p.append(f"<details><summary>The catalogue sheet (JPG)</summary><p><img "
                     f"alt='The catalogue' src='{_e(catalogue_jpg_name)}'></p></details>")
    if r.get("changed"):
        p.append("<h2>Settings you changed</h2>")
        p.append(_table([(n, v, d) for n, v, d in r["changed"]],
                        head=("Setting", "Value", "Default"), cls="changed"))
    if r.get("settings"):
        p.append("<details><summary>All settings</summary>")
        p.append(_table(sorted((k_, v) for k_, v in r["settings"].items())))
        p.append("</details>")
    p.append("<p class='sub'>The .json file next to this page holds the same, and "
             "GCODE GEN can load its settings back (Export &gt; Load Settings from Report).</p>")
    p.append("</main></body></html>")
    return "".join(p)


def estimate_block(est, layers=None):
    """The estimate dict made readable."""
    if not est:
        return {}
    return {"time_s": est.get("time_s"), "time_text": format_duration(est.get("time_s", 0)),
            "filament_g": est.get("filament_g"),
            "filament_text": f"{est.get('filament_g', 0):.1f} g / "
                             f"{est.get('filament_mm', 0) / 1000:.2f} m",
            "print_text": format_duration(est.get("print_s", 0)),
            "travel_text": format_duration(est.get("travel_s", 0) + est.get("hop_s", 0)),
            "dwell_text": format_duration(est.get("dwell_s", 0)),
            "layers": layers,
            "by_feature": [(n, format_duration(t)) for n, t, _ in est.get("by_feature") or []]}
