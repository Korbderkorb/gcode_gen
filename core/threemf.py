"""3MF containers: a Bambu '.gcode.3mf' (plate sliced file) and a mesh '.3mf'.

The '.gcode.3mf' layout follows what BambuStudio 2.x writes for 'Export plate
sliced file' (checked against P1S files sliced in BambuStudio): the plate G-code and
its md5, slice_info.config with the printer model id, model_settings.config,
plate_1.json, project_settings.config, thumbnails, and the OPC parts
([Content_Types].xml stored first and uncompressed, as the merger does).

No bpy in here.
"""

import hashlib
import json
import math
import os
import struct
import zipfile
import zlib
from datetime import datetime

import numpy as np

from . import printers


# --------------------------------------------------------------------------
# PNG
# --------------------------------------------------------------------------

def png_bytes(rgba):
    """Encode an (h, w, 4) float 0..1 or uint8 image, rows top to bottom."""
    img = np.asarray(rgba)
    if img.dtype != np.uint8:
        img = (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)
    h, w = img.shape[:2]
    raw = b"".join(b"\x00" + img[y].tobytes() for y in range(h))

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6))
            + chunk(b"IEND", b""))


def render_thumbnail(pos, printing, size=512, view="ISO", bg=(0.0, 0.0, 0.0, 0.0),
                     colour=(0.20, 0.62, 0.98)):
    """A small picture of the printed path (rows top to bottom), shaded by
    height. view: ISO or TOP."""
    img = np.zeros((size, size, 4), np.float32)
    img[:] = bg
    if len(pos) < 2:
        return img
    a = pos[:-1][printing[1:]]
    b = pos[1:][printing[1:]]
    if len(a) == 0:
        return img
    # sample along segments
    L = np.linalg.norm(b - a, axis=1)
    lo = pos.min(axis=0)
    hi = pos.max(axis=0)
    span = max(float((hi - lo).max()), 1e-6)
    step = span / (size * 1.5)
    k = np.maximum((L / step).astype(int), 1)
    k = np.minimum(k, 200)
    idx = np.repeat(np.arange(len(a)), k)
    t = (np.arange(k.sum()) - np.repeat(np.cumsum(k) - k, k)) / np.repeat(k, k)
    P = a[idx] + (b[idx] - a[idx]) * t[:, None]
    c = (lo + hi) * 0.5
    Q = P - c
    if view == "TOP":
        u, v, d = Q[:, 0], Q[:, 1], Q[:, 2]
    else:
        ang = math.radians(45)
        x = Q[:, 0] * math.cos(ang) - Q[:, 1] * math.sin(ang)
        y = Q[:, 0] * math.sin(ang) + Q[:, 1] * math.cos(ang)
        el = math.radians(35)
        u = x
        v = y * math.sin(el) + Q[:, 2] * math.cos(el)
        d = y * math.cos(el) - Q[:, 2] * math.sin(el)
    ext = max(float(np.abs(u).max()), float(np.abs(v).max()), 1e-6) * 1.08
    px = ((u / ext) * 0.5 + 0.5) * (size - 1)
    py = (0.5 - (v / ext) * 0.5) * (size - 1)
    # paint far to near so near strokes win
    order = np.argsort(-d) if view != "TOP" else np.argsort(Q[:, 2])
    px, py = px[order].astype(int), py[order].astype(int)
    zz = ((P[order, 2] - lo[2]) / max(hi[2] - lo[2], 1e-6))
    shade = 0.55 + 0.45 * zz
    col = np.asarray(colour)[None, :] * shade[:, None]
    for dx in (0, 1):
        for dy in (0, 1):
            xx = np.clip(px + dx, 0, size - 1)
            yy = np.clip(py + dy, 0, size - 1)
            img[yy, xx, :3] = col
            img[yy, xx, 3] = 1.0
    return img


# --------------------------------------------------------------------------
# .gcode.3mf
# --------------------------------------------------------------------------

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
 <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
 <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
 <Default Extension="png" ContentType="image/png"/>
 <Default Extension="gcode" ContentType="text/x.gcode"/>
</Types>
"""

_RELS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
 <Relationship Target="/Metadata/plate_1.png" Id="rel-2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail"/>
 <Relationship Target="/Metadata/plate_1.png" Id="rel-4" Type="http://schemas.bambulab.com/package/2021/cover-thumbnail-middle"/>
 <Relationship Target="/Metadata/plate_1_small.png" Id="rel-5" Type="http://schemas.bambulab.com/package/2021/cover-thumbnail-small"/>
</Relationships>
"""

_MODEL_RELS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Target="/Metadata/plate_1.gcode" Id="rel-1" Type="http://schemas.bambulab.com/package/2021/gcode"/>
</Relationships>
"""


def _model_xml(title):
    d = datetime.now().strftime("%Y-%m-%d")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" requiredextensions="p">
 <metadata name="Application">BambuStudio-02.07.01.62</metadata>
 <metadata name="BambuStudio:3mfVersion">1</metadata>
 <metadata name="CreationDate">{d}</metadata>
 <metadata name="ModificationDate">{d}</metadata>
 <metadata name="Title">{_esc(title)}</metadata>
 <metadata name="Designer">GCODE_GEN</metadata>
 <resources>
 </resources>
 <build/>
</model>
"""


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _model_settings():
    return """<?xml version="1.0" encoding="UTF-8"?>
<config>
  <plate>
    <metadata key="plater_id" value="1"/>
    <metadata key="plater_name" value=""/>
    <metadata key="locked" value="false"/>
    <metadata key="gcode_file" value="Metadata/plate_1.gcode"/>
    <metadata key="thumbnail_file" value="Metadata/plate_1.png"/>
    <metadata key="thumbnail_no_light_file" value="Metadata/plate_no_light_1.png"/>
    <metadata key="top_file" value="Metadata/top_1.png"/>
    <metadata key="pick_file" value="Metadata/pick_1.png"/>
    <metadata key="pattern_bbox_file" value="Metadata/plate_1.json"/>
  </plate>
</config>
"""


def _slice_info(slug, s, info, name):
    p = printers.get(slug)
    mid = p.get("model_id") or ""
    noz = s.get("nozzle_diameter", 0.4)
    ft = s.get("filament_type", "PLA")
    col = s.get("filament_colour", "#FFFFFF")
    used_m = info.get("filament_mm", 0.0) / 1000.0
    used_g = info.get("filament_g", 0.0)
    mats = s.get("materials") or []
    mi = info.get("materials")
    nzs = s.get("nozzles") or []

    def nd(t):
        return float(nzs[t]["diameter"]) if t < len(nzs) else float(noz)

    def nv(t):
        return nzs[t].get("volume", "Standard") if t < len(nzs) else "Standard"
    if len(mats) > 1 and mi:
        # one entry per material: the printer maps them to AMS trays / nozzles
        rows = []
        for j, m in enumerate(mats):
            u = mi["used"].get(j, {"mm": 0.0, "g": 0.0})
            if u["mm"] <= 0:
                continue
            rows.append(f'    <filament id="{j + 1}" tray_info_idx="{_esc(m.get("filament_id") or "")}" '
                        f'type="{_esc(_btype(m["type"]))}" '
                        f'color="{_esc(m.get("colour", "#FFFFFF"))}" used_m="{u["mm"] / 1000.0:.2f}" '
                        f'used_g="{u["g"]:.2f}" group_id="{int(m.get("tool", 0))}" '
                        f'nozzle_diameter="{nd(int(m.get("tool", 0))):.2f}" '
                        f'volume_type="{nv(int(m.get("tool", 0)))}" '
                        f'used_for_object="true" used_for_support="false"/>')
        maps = " ".join(str(int(m.get("tool", 0)) + 1) for m in mats)
        nozzles = sorted(set(int(m.get("tool", 0)) for m in mats))
        noz_rows = "\n".join(f'    <nozzle id="{t}" extruder_id="{t + 1}" nozzle_diameter="{nd(t):g}" '
                             f'volume_type="{nv(t)}"/>' for t in nozzles)
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<config>
  <header>
    <header_item key="X-BBL-Client-Type" value="slicer"/>
    <header_item key="X-BBL-Client-Version" value="02.07.01.62"/>
  </header>
  <plate>
    <metadata key="index" value="1"/>
    <metadata key="extruder_type" value="0"/>
    <metadata key="nozzle_volume_type" value="0"/>
    <metadata key="printer_model_id" value="{mid}"/>
    <metadata key="nozzle_diameters" value="{" ".join(f"{nd(t):g}" for t in nozzles)}"/>
    <metadata key="timelapse_type" value="0"/>
    <metadata key="prediction" value="{int(round(info.get('time_s', 0)))}"/>
    <metadata key="weight" value="{used_g:.2f}"/>
    <metadata key="outside" value="false"/>
    <metadata key="support_used" value="false"/>
    <metadata key="label_object_enabled" value="false"/>
    <metadata key="filament_maps" value="{maps}"/>
    <object identify_id="1" name="{_esc(name)}" skipped="false" />
""" + "\n".join(rows) + "\n" + noz_rows + """
  </plate>
</config>
"""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<config>
  <header>
    <header_item key="X-BBL-Client-Type" value="slicer"/>
    <header_item key="X-BBL-Client-Version" value="02.07.01.62"/>
  </header>
  <plate>
    <metadata key="index" value="1"/>
    <metadata key="extruder_type" value="0"/>
    <metadata key="nozzle_volume_type" value="0"/>
    <metadata key="printer_model_id" value="{mid}"/>
    <metadata key="nozzle_diameters" value="{noz}"/>
    <metadata key="timelapse_type" value="0"/>
    <metadata key="prediction" value="{int(round(info.get('time_s', 0)))}"/>
    <metadata key="weight" value="{used_g:.2f}"/>
    <metadata key="outside" value="false"/>
    <metadata key="support_used" value="false"/>
    <metadata key="label_object_enabled" value="false"/>
    <object identify_id="1" name="{_esc(name)}" skipped="false" />
    <filament id="1" tray_info_idx="{_esc(s.get('filament_id') or '')}" type="{_esc(ft)}" color="{_esc(col)}" used_m="{used_m:.2f}" used_g="{used_g:.2f}" />
  </plate>
</config>
"""


def _btype(t):
    t = str(t).upper()
    return {"PLA-WOOD": "PLA", "WOOD": "PLA", "CLAY": "PLA"}.get(t, t)


# 0.25: Bambu Studio asks to confirm 'customized presets' for every preset
# name in a project it does not ship. The names are taken from its own
# profiles where it is installed (else the usual ones).
_BBL_DIRS = [
    os.path.join(os.environ.get("APPDATA", ""), "BambuStudio", "system", "BBL"),
    os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Bambu Studio",
                 "resources", "profiles", "BBL"),
    os.path.expanduser("~/Library/Application Support/BambuStudio/system/BBL"),
    "/Applications/BambuStudio.app/Contents/Resources/profiles/BBL",
]
_SYSTEM = None


def _system_presets():
    """{'filament': [(name, compatible printers)], 'process': [...]} from
    an installed Bambu Studio (empty lists without one)."""
    global _SYSTEM
    if _SYSTEM is not None:
        return _SYSTEM
    out = {"filament": [], "process": []}
    for d in _BBL_DIRS:
        if not d or not os.path.isdir(os.path.join(d, "filament")):
            continue
        for kind in out:
            folder = os.path.join(d, kind)
            for fn in sorted(os.listdir(folder)):
                if not fn.endswith(".json"):
                    continue
                try:
                    with open(os.path.join(folder, fn), encoding="utf-8") as f:
                        j = json.load(f)
                except (OSError, ValueError):
                    continue
                if str(j.get("instantiation", "")).lower() != "true":
                    continue
                out[kind].append((str(j.get("name", fn[:-5])),
                                  set(j.get("compatible_printers") or [])))
        if out["filament"]:
            break
    _SYSTEM = out
    return out


def system_names(printer_id, ftypes, layer_height=0.2):
    """Bambu Studio's own preset names for this printer: (process,
    [filament per type]). Generic filaments, the Standard process."""
    sp = _system_presets()

    def fits(name_ok, kind):
        return [n for n, comp in sp[kind] if name_ok(n) and printer_id in comp]
    lh = f"{float(layer_height):.2f}mm"
    proc = (fits(lambda n: n.startswith(lh + " Standard"), "process")
            or fits(lambda n: n.startswith(lh), "process")
            or fits(lambda n: n.startswith("0.20mm Standard"), "process"))
    process = min(proc, key=len) if proc else ""
    fil = []
    for t in ftypes:
        base = "Generic " + str(t).upper()
        c = fits(lambda n: n == base or n.startswith(base + " @"), "filament")
        fil.append(min(c, key=len) if c else base)
    return process, fil


def _project_settings(slug, s):
    """The keys BambuStudio and the merger read back from a project."""
    from . import gcode as gc
    p = printers.get(slug)
    nz = gc.bambu_nozzles(s)
    printer_id = f"{p['label']} {nz['diameter'][0]} nozzle"
    mats_ = s.get("materials") or []
    ftypes = ([_btype(m["type"]) for m in mats_] if len(mats_) > 1
              else [_btype(s.get("filament_type", "PLA"))])
    process_id, filament_ids = system_names(printer_id, ftypes, s.get("layer_height", 0.2))
    bx, by = p["bed"]
    excl = p.get("exclude") or []
    mats = s.get("materials") or []
    multi = {}
    if len(mats) > 1:
        multi = {
            "filament_type": [_btype(m["type"]) for m in mats],
            "filament_colour": [m.get("colour", "#FFFFFF") for m in mats],
            "filament_diameter": [str(m.get("diameter", 1.75)) for m in mats],
            "filament_density": [str(m.get("density", 1.24)) for m in mats],
            "nozzle_temperature": [str(int(round(m["nozzle_temp"]))) for m in mats],
            "filament_map": [str(int(m.get("tool", 0)) + 1) for m in mats],
            "filament_map_mode": "Manual",
            "filament_settings_id": filament_ids,
            "filament_ids": [m.get("filament_id") or "" for m in mats],
        }
    return json.dumps(dict({
        "printer_model": p["label"],
        "printer_settings_id": printer_id,
        "print_settings_id": process_id,
        "filament_settings_id": filament_ids[:1],
        "printer_variant": nz["diameter"][0],
        "printable_area": ["0x0", f"{bx}x0", f"{bx}x{by}", f"0x{by}"],
        "printable_height": str(s.get("printable_height", p["height"])),
        "bed_exclude_area": [f"{x}x{y}" for x, y in excl],
        "nozzle_diameter": gc.bambu_nozzles(s)["diameter"],
        "nozzle_type": gc.bambu_nozzles(s)["type"],
        "nozzle_volume_type": gc.bambu_nozzles(s)["volume"],
        "default_nozzle_volume_type": gc.bambu_nozzles(s)["volume"],
        "extruder_nozzle_stats": [f"{v}#1" for v in gc.bambu_nozzles(s)["volume"]],
        "layer_height": str(s.get("layer_height", 0.2)),
        "filament_type": [s.get("filament_type", "PLA")],
        "filament_ids": [s.get("filament_id") or ""],
        "filament_diameter": [str(s.get("filament_diameter", 1.75))],
        "filament_density": [str(s.get("filament_density", 1.24))],
        "nozzle_temperature": [str(int(s.get("nozzle_temp", 210)))],
        "retraction_length": [str(s.get("retract_length", 0.8))],
        "machine_pause_gcode": printers.pause_gcode(slug) or "M400 U1",
        "from": "GCODE_GEN",
        "version": "02.07.01.62",
    }, **multi), indent=4)


def write_gcode_3mf(path, gcode_text, slug, s, info, pos, printing, name="toolpath"):
    """Write a Bambu plate sliced file. Returns the md5 of the plate G-code."""
    data = gcode_text.encode("utf-8")
    md5 = hashlib.md5(data).hexdigest()
    lo = pos.min(axis=0) if len(pos) else np.zeros(3)
    hi = pos.max(axis=0) if len(pos) else np.zeros(3)
    plate_json = json.dumps({
        "bbox_all": [float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1])],
        "bbox_objects": [{"area": float((hi[0] - lo[0]) * (hi[1] - lo[1])),
                          "bbox": [float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1])],
                          "id": 1, "layer_height": float(s.get("layer_height", 0.2)),
                          "name": name}],
        "bed_type": "textured_plate",
        "filament_colors": ([m.get("colour", "#FFFFFF") for m in s["materials"]]
                            if len(s.get("materials") or []) > 1 else
                            [s.get("filament_colour", "#FFFFFF")]),
        "filament_ids": (list(range(len(s["materials"])))
                         if len(s.get("materials") or []) > 1 else [0]),
        "first_extruder": int(info.get("first_material", 0)), "is_seq_print": False,
        "nozzle_diameter": float(s.get("nozzle_diameter", 0.4)), "version": 2,
    })
    big = png_bytes(render_thumbnail(pos, printing, 512, "ISO"))
    small = png_bytes(render_thumbnail(pos, printing, 128, "ISO"))
    top = png_bytes(render_thumbnail(pos, printing, 512, "TOP"))
    files = [
        ("[Content_Types].xml", _CONTENT_TYPES.encode(), zipfile.ZIP_STORED),
        ("Metadata/plate_1.png", big, zipfile.ZIP_STORED),
        ("Metadata/plate_1_small.png", small, zipfile.ZIP_STORED),
        ("Metadata/plate_no_light_1.png", big, zipfile.ZIP_STORED),
        ("Metadata/top_1.png", top, zipfile.ZIP_STORED),
        ("Metadata/pick_1.png", top, zipfile.ZIP_STORED),
        ("Metadata/plate_1.json", plate_json.encode(), zipfile.ZIP_DEFLATED),
        ("3D/3dmodel.model", _model_xml(name).encode(), zipfile.ZIP_DEFLATED),
        ("Metadata/project_settings.config", _project_settings(slug, s).encode(), zipfile.ZIP_DEFLATED),
        ("Metadata/plate_1.gcode.md5", md5.encode(), zipfile.ZIP_DEFLATED),
        ("Metadata/plate_1.gcode", data, zipfile.ZIP_DEFLATED),
        ("Metadata/_rels/model_settings.config.rels", _MODEL_RELS.encode(), zipfile.ZIP_DEFLATED),
        ("Metadata/model_settings.config", _model_settings().encode(), zipfile.ZIP_DEFLATED),
        ("Metadata/slice_info.config", _slice_info(slug, s, info, name).encode(), zipfile.ZIP_DEFLATED),
        ("_rels/.rels", _RELS.encode(), zipfile.ZIP_DEFLATED),
    ]
    with zipfile.ZipFile(path, "w") as z:
        for arc, payload, comp in files:
            zi = zipfile.ZipInfo(arc, date_time=datetime.now().timetuple()[:6])
            zi.compress_type = comp
            z.writestr(zi, payload)
    return md5


def write_mesh_3mf(path, verts, tris, name="model"):
    """A plain mesh 3MF (millimetres) to open in any slicer."""
    v = "\n".join(f'     <vertex x="{x:.5f}" y="{y:.5f}" z="{z:.5f}"/>' for x, y, z in verts)
    t = "\n".join(f'     <triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in tris)
    model = f"""<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
 <metadata name="Application">GCODE_GEN</metadata>
 <resources>
  <object id="1" name="{_esc(name)}" type="model">
   <mesh>
    <vertices>
{v}
    </vertices>
    <triangles>
{t}
    </triangles>
   </mesh>
  </object>
 </resources>
 <build>
  <item objectid="1"/>
 </build>
</model>
"""
    ct = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
 <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
 <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>
"""
    rels = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
"""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("3D/3dmodel.model", model)
