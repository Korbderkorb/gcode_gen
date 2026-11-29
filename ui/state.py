"""What lives in memory between redraws (never saved: rebuilt from the
toolpath object's attributes when a file is opened).

BASE     the sliced path before effects (core Toolpath, mm)
CHANNELS sampled source data per path point: vertex groups, attributes,
         mesh normals, image/texture samples (dict of arrays)
SAMPLE   how each path point maps onto the source mesh (triangle + weights),
         so a newly picked vertex group samples in one numpy gather
RESULT   BASE after the effect stack
FINAL    RESULT as the printer will see it (after Blender modifiers on the
         toolpath object, if any)
SEG      per-segment numbers of FINAL (speed, E, volumetric, time)
"""

BASE = None
CHANNELS = {}
SAMPLE = None
RESULT = None
FINAL = None
SEG = None
EST = None
ANALYSIS = None
ANALYSIS_KEY = None
SLICE_INFO = {}
MESSAGES = []           # (level, text) shown in the panels
VERSION = 0             # bumps whenever FINAL changes (graphs and GPU key on it)
SLICE_ERROR = ""
STALE = False           # slicing settings changed since the last slice
WRITING = False         # we are writing the toolpath mesh (ignore its depsgraph update)
PROBLEMS = []           # build-volume problems of FINAL
BUSY = ""
SOURCE_SIG = None       # signature of the source mesh at the last slice
LAST_EXPORT = {}
# a slice running in the background: shown as the progress bar in the
# Slice button. frac 0..1, text, cancel asks the worker to stop.
PROGRESS = {"active": False, "frac": 0.0, "text": "", "cancel": False, "started": 0.0}
ANALYSIS_MESH = None    # (verts in Blender units, tris, per-face overhang) for the overlay
# several materials (0.15): what the Materials panel shows (bridge.material_stats)
# and the last idle-nozzle collision check (count, first point, points)
MATERIAL_STATS = None
IDLE_CHECK = None
# Point Lattice attribute mappings (0.17): per target {min, max, lo, hi, n, values}
POINT_MAPS = {}
POINT_ATTRS = []    # the numeric point attributes of the lattice's source


def bump():
    global VERSION
    VERSION += 1


def clear():
    global BASE, CHANNELS, SAMPLE, RESULT, FINAL, SEG, EST, SLICE_INFO, SOURCE_SIG
    global MATERIAL_STATS, IDLE_CHECK, POINT_MAPS
    BASE = None
    CHANNELS = {}
    SAMPLE = None
    RESULT = None
    FINAL = None
    SEG = None
    EST = None
    SLICE_INFO = {}
    SOURCE_SIG = None
    MATERIAL_STATS = None
    IDLE_CHECK = None
    POINT_MAPS = {}
    bump()
