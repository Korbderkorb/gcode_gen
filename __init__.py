"""GCODE GEN: slice, design and export FDM toolpaths inside Blender.

Sidebar tab "GCODE GEN": 1 Printer, 2 Analyze, 3 Slice Settings, 4 Slice,
5 Modify Path, 6 Preview, 7 Export. See README.md.
"""

bl_info = {
    "name": "GCODE GEN",
    "author": "Korbinian Enzinger",
    "version": (0, 11, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > GCODE GEN",
    "description": "Slice models, shape the toolpath with vertex groups and export "
                   "G-code / .gcode.3mf for Bambu Lab and other printers",
    "category": "Import-Export",
}

try:
    import bpy  # noqa: F401
except ImportError:
    # Outside Blender only the core (GCODE_GEN.core) is usable: tests, scripts.
    bpy = None

if bpy is not None:
    from .ui.addon import _restore, register, unregister  # noqa: F401
