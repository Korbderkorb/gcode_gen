"""Buttons."""

import os
import uuid
import zipfile

import bpy
import numpy as np
from bpy.props import EnumProperty, IntProperty, StringProperty

from ..core import analysis, gcode, printers, threemf
from . import bridge, draw, live, props, state


def _g(context):
    return context.scene.gcg


def _wrap(text, width):
    out, line = [], ""
    for word in str(text).split():
        if line and len(line) + 1 + len(word) > width:
            out.append(line)
            line = word
        else:
            line = (line + " " + word).strip()
    if line:
        out.append(line)
    return out


def _report_messages(op):
    for level, text in state.MESSAGES:
        op.report({'WARNING' if level != 'ERROR' else 'ERROR'}, text)


class GCG_OT_setup_scene(bpy.types.Operator):
    """Millimetre units, a view that can see a whole print bed"""
    bl_idname = "gcg.setup_scene"
    bl_label = "Set Up Scene for Printing"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        sc = context.scene
        sc.gcg.tool_on = True
        us = sc.unit_settings
        us.system = 'METRIC'
        us.scale_length = 0.001
        us.length_unit = 'MILLIMETERS'
        sc.gcg.units = "MM"
        for win in context.window_manager.windows:
            for area in win.screen.areas:
                if area.type == 'VIEW_3D':
                    for sp in area.spaces:
                        if sp.type == 'VIEW_3D':
                            sp.clip_start = 0.1
                            sp.clip_end = 20000.0
                            sp.overlay.grid_scale = 10.0
                            r3 = sp.region_3d
                            r3.view_location = (sc.gcg.bed_x / 2, sc.gcg.bed_y / 2, 0)
                            r3.view_distance = max(sc.gcg.bed_x, sc.gcg.bed_y) * 1.6
        self.report({'INFO'}, "Scene in millimetres: 1 Blender unit = 1 mm")
        return {'FINISHED'}


def _world_bbox(obj, depsgraph):
    # a point cloud: its real points (bound_box of a Geometry Nodes object
    # is the mesh's, not the points', 0.20.2)
    pts = bridge.source_points(obj, depsgraph, bpy.context.scene.gcg.mode)
    if pts is not None:
        return (pts.min(axis=0), pts.max(axis=0)) if len(pts) else None
    ev = obj.evaluated_get(depsgraph)
    M = np.array(ev.matrix_world)
    if obj.type == 'MESH':
        me = ev.data
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        if len(co) == 0:
            return None
    else:
        co = np.array([c[:] for c in ev.bound_box], float)
    w = co @ M[:3, :3].T + M[:3, 3]
    return w.min(axis=0), w.max(axis=0)


class GCG_OT_place_on_bed(bpy.types.Operator):
    """Centre the model on the bed and stand it on the plate"""
    bl_idname = "gcg.place_on_bed"
    bl_label = "Place on Bed"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return _g(context).source is not None

    def execute(self, context):
        g = _g(context)
        obj = g.source
        bb = _world_bbox(obj, context.evaluated_depsgraph_get())
        if bb is None:
            return {'CANCELLED'}
        lo, hi = bb
        k = bridge.mm_per_unit(context.scene)
        cx, cy = g.bed_x / 2 / k, g.bed_y / 2 / k
        d = np.array([cx - (lo[0] + hi[0]) / 2, cy - (lo[1] + hi[1]) / 2, -lo[2]])
        obj.matrix_world.translation = (np.array(obj.matrix_world.translation) + d).tolist()
        live.request("slice")
        return {'FINISHED'}


class GCG_OT_use_selected(bpy.types.Operator):
    """Use the active object as the model"""
    bl_idname = "gcg.use_selected"
    bl_label = "Use Active Object"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        o = context.active_object
        return o is not None and o.type in {'MESH', 'CURVE', 'POINTCLOUD'} and not o.get("gcg_toolpath")

    def execute(self, context):
        _g(context).source = context.active_object
        return {'FINISHED'}


class GCG_OT_analyze(bpy.types.Operator):
    """Measure the model: size, volume, mesh health, overhangs, sections"""
    bl_idname = "gcg.analyze"
    bl_label = "Analyze Model"

    @classmethod
    def poll(cls, context):
        s = _g(context).source
        return s is not None and s.type in ('MESH', 'POINTCLOUD')

    def execute(self, context):
        a = bridge.analyze(context.scene)
        if a.get("empty"):
            self.report({'WARNING'}, "The model has no faces or points")
            return {'CANCELLED'}
        if a.get("points"):
            state.bump()
            return {'FINISHED'}
        if not a["watertight"]:
            self.report({'WARNING'}, f"Not watertight: {a['boundary_edges']} open and "
                                     f"{a['nonmanifold_edges']} non-manifold edges")
        state.bump()
        return {'FINISHED'}


class SliceCancelled(Exception):
    pass


class GCG_OT_slice(bpy.types.Operator):
    """Slice the model into a toolpath (then the effect stack runs on it).
    Runs in the background: the button shows the progress, Esc cancels"""
    bl_idname = "gcg.slice"
    bl_label = "Slice"

    # a large lattice: invoke asks first (confirm dialog), then runs again
    # with confirmed=True in the background
    confirmed: bpy.props.BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})
    asked: bpy.props.BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return _g(context).source is not None and not state.PROGRESS["active"]

    def execute(self, context):
        if self.asked and not bpy.app.background and context.window is not None:
            # confirmed in the dialog: slice in the background as usual
            return bpy.ops.gcg.slice('INVOKE_DEFAULT', confirmed=True)
        # the blocking way (scripts, tests, background mode): a script asked
        # for it, so a large lattice goes ahead without asking
        if not _g(context).tool_on:
            _g(context).tool_on = True
        wm = context.window_manager
        wm.progress_begin(0, 100)

        def prog(f, _text):
            wm.progress_update(int(f * 100))
        try:
            bridge.slice_scene(context.scene, prog, allow_large=True)
        except Exception as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        finally:
            wm.progress_end()
        self._done_report()
        return {'FINISHED'}

    def _done_report(self):
        st = state.FINAL.stats() if state.FINAL is not None else {}
        for w in state.SLICE_INFO.get("warnings", []):
            self.report({'WARNING'}, w)
        self.report({'INFO'}, f"Sliced: {st.get('points', 0):,} points, {st.get('layers', 0)} layers "
                              f"in {state.SLICE_INFO.get('time', 0):.2f} s")
        draw.invalidate()
        bridge.redraw()

    def invoke(self, context, event):
        import threading
        import time
        P = state.PROGRESS
        if not _g(context).tool_on:      # (setting it again re-framed the view, 0.25)
            _g(context).tool_on = True
        try:
            self.job = bridge.Job(context.scene, allow_large=self.confirmed)
        except bridge.LargeLattice as e:
            self.asked = True
            return context.window_manager.invoke_confirm(
                self, event, title="Large Lattice", message=str(e).replace(
                    " Press Slice and confirm to go ahead.", " Slice anyway? (Esc cancels it)"),
                confirm_text="Slice", icon='WARNING')
        except Exception as e:
            state.SLICE_ERROR = str(e)
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        P.update(active=True, frac=0.0, text="Starting", cancel=False, started=time.time())
        state.SLICE_ERROR = ""
        self.error = None
        self.finish_next = False

        def prog(f, text):
            if P["cancel"]:
                raise SliceCancelled()
            P["frac"] = 0.95 * f
            P["text"] = text

        def work():
            try:
                self.job.run(prog)
            except SliceCancelled:
                self.error = "cancelled"
            except Exception as e:  # reported on the main thread
                import traceback
                traceback.print_exc()
                self.error = e

        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()
        wm = context.window_manager
        self.timer = wm.event_timer_add(0.1, window=context.window)
        wm.modal_handler_add(self)
        _redraw_ui(context)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        P = state.PROGRESS
        if event.type == 'ESC' and event.value == 'PRESS':
            P["cancel"] = True
            P["text"] = "Cancelling"
        if event.type != 'TIMER':
            return {'PASS_THROUGH'}
        _redraw_ui(context)
        if self.thread.is_alive():
            return {'PASS_THROUGH'}
        if self.error is None and not self.finish_next:
            # show "writing" for one tick before the main-thread part
            self.finish_next = True
            P["frac"] = 0.96
            P["text"] = "Effects and toolpath object"
            return {'PASS_THROUGH'}
        context.window_manager.event_timer_remove(self.timer)
        P["active"] = False
        if self.error == "cancelled" or P["cancel"]:
            self.report({'WARNING'}, "Slicing cancelled")
            _redraw_ui(context)
            return {'CANCELLED'}
        if self.error is not None:
            state.SLICE_ERROR = str(self.error)
            self.report({'ERROR'}, str(self.error))
            _redraw_ui(context)
            return {'CANCELLED'}
        try:
            bridge.slice_scene(context.scene, job=self.job)
            # settings changed while it ran: say so
            now = bridge.settings(context.scene)
            plain = (int, float, str, bool, type(None))
            if any(now.get(k) != v for k, v in self.job.s.items() if isinstance(v, plain)):
                state.STALE = True
        except Exception as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        finally:
            _redraw_ui(context)
        self._done_report()
        return {'FINISHED'}


def _redraw_ui(context):
    wm = context.window_manager
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type in ('VIEW_3D', 'PROPERTIES'):
                area.tag_redraw()


class GCG_OT_slice_cancel(bpy.types.Operator):
    """Stop the slicing that is running"""
    bl_idname = "gcg.slice_cancel"
    bl_label = "Cancel Slicing"

    def execute(self, context):
        state.PROGRESS["cancel"] = True
        return {'FINISHED'}


# --------------------------------------------------------------------------
# Layers: step, jump, play
# --------------------------------------------------------------------------

def _layers():
    tp = state.FINAL
    return int(tp.layer.max()) + 1 if tp is not None and len(tp.pos) else 0


class GCG_OT_layer_step(bpy.types.Operator):
    """Show the next / previous layer"""
    bl_idname = "gcg.layer_step"
    bl_label = "Step Layer"
    delta: IntProperty(default=1)

    def execute(self, context):
        g = _g(context)
        n = _layers()
        if n == 0:
            return {'CANCELLED'}
        g.layer_hi = int(np.clip(min(g.layer_hi, n - 1) + self.delta, 0, n - 1))
        g.layer_progress = 1.0
        return {'FINISHED'}


class GCG_OT_layer_jump(bpy.types.Operator):
    """Jump to the first or the last layer"""
    bl_idname = "gcg.layer_jump"
    bl_label = "Jump to Layer"
    to: EnumProperty(items=[("FIRST", "First", ""), ("LAST", "Last", "")])

    def execute(self, context):
        g = _g(context)
        n = _layers()
        g.layer_hi = 0 if self.to == "FIRST" else max(n - 1, 0)
        g.layer_progress = 1.0
        return {'FINISHED'}


class GCG_OT_play(bpy.types.Operator):
    """Play the print: the nozzle runs through the layers (press again,
    or Esc, to stop)"""
    bl_idname = "gcg.play"
    bl_label = "Play"
    running = False
    run_id = 0          # a stopped run's modal must not keep going after a restart
    layer_only: bpy.props.BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        if properties.layer_only:
            return ("Play this layer: the nozzle runs through it at the speed beside the bar "
                    "(click again to stop)")
        return "Play the print: the nozzle runs through the layers (press again, or Esc, to stop)"

    def invoke(self, context, event):
        cls = GCG_OT_play
        if cls.running:
            cls.running = False
            cls.run_id += 1
            return {'CANCELLED'}
        if state.FINAL is None or state.EST is None:
            return {'CANCELLED'}
        g = _g(context)
        if g.layer_progress >= 0.999:
            n = _layers()
            if min(g.layer_hi, n - 1) >= n - 1 and not getattr(self, "layer_only", False):
                g.layer_hi = 0
            g.layer_progress = 0.0
        cls.running = True
        cls.run_id += 1
        self.my_id = cls.run_id
        import time
        self.last = time.time()
        wm = context.window_manager
        self.timer = wm.event_timer_add(1 / 30, window=context.window)
        wm.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        import time
        cls = GCG_OT_play
        if self.my_id != cls.run_id:          # stopped (and maybe restarted) meanwhile
            context.window_manager.event_timer_remove(self.timer)
            return {'CANCELLED'}
        if event.type == 'ESC' or not cls.running or state.FINAL is None or _layers() == 0:
            cls.running = False
            cls.run_id += 1
            context.window_manager.event_timer_remove(self.timer)
            return {'CANCELLED'}
        if event.type != 'TIMER':
            return {'PASS_THROUGH'}
        now = time.time()
        dt = (now - self.last) * _g(context).play_speed
        self.last = now
        g = _g(context)
        n = _layers()
        lt = state.EST["layer_time"]
        cur = min(g.layer_hi, n - 1)
        t_layer = max(float(lt[cur]) if len(lt) > cur else 1.0, 0.05)
        p = g.layer_progress + dt / t_layer
        while p >= 1.0:
            if cur >= n - 1 or getattr(self, "layer_only", False):
                g.layer_hi = cur
                g.layer_progress = 1.0
                cls.running = False
                cls.run_id += 1
                context.window_manager.event_timer_remove(self.timer)
                return {'FINISHED'}
            over = (p - 1.0) * t_layer
            cur += 1
            t_layer = max(float(lt[cur]) if len(lt) > cur else 1.0, 0.05)
            p = over / t_layer
        if cur != g.layer_hi:
            g.layer_hi = cur
        g.layer_progress = min(p, 0.9999)
        return {'PASS_THROUGH'}


class GCG_OT_refresh(bpy.types.Operator):
    """Re-run the effect stack and re-read the source's weights"""
    bl_idname = "gcg.refresh"
    bl_label = "Refresh Effects"

    def execute(self, context):
        if state.BASE is None:
            if not bridge.restore_from_object(context.scene):
                self.report({'WARNING'}, "Nothing sliced yet")
                return {'CANCELLED'}
        bridge.drop_channels()
        bridge.apply_effects(context.scene)
        _report_messages(self)
        bridge.redraw()
        return {'FINISHED'}


# --------------------------------------------------------------------------
# Effect stack
# --------------------------------------------------------------------------

PRESETS = [
    ("FUZZY", "Fuzzy Skin", "Random in/out jitter of the walls", "RNDCURVE"),
    ("FUZZY_GROUP", "Fuzzy where Painted", "Fuzzy skin only where a vertex group is painted", "GROUP_VERTEX"),
    ("RIBS", "Ribs / Waves", "Waves around the object that line up from layer to layer", "IPO_SINE"),
    ("TWIST", "Twisted Ribs", "Ribs that turn with height", "MOD_SCREW"),
    ("KNIT", "Knit / Chain Stitch", "Waves that flip on every layer and rise and fall: the "
             "layers interlock like knitting", "MOD_CLOTH"),
    ("HONEYCOMB", "Openings", "Leave the wall open: honeycomb cells that print without "
                  "support (pattern and Where choose the openings)", "MOD_WIREFRAME"),
    ("OPEN_GROUP", "Openings where Painted", "Leave the wall open where a vertex group is "
                   "painted", "GROUP_VERTEX"),
    ("NOISE", "Organic Noise", "Smooth 3D noise displacement", "FORCE_TURBULENCE"),
    ("IMAGE", "Image Texture (UV)", "Displace by an image on the source's UVs", "IMAGE_DATA"),
    ("TEXTURE", "Procedural Texture", "Displace by a Blender texture", "TEXTURE"),
    ("FLOW_GROUP", "Flow", "Extrude more (or less) where painted", "MOD_FLUIDSIM"),
    ("SPEED_GROUP", "Speed", "Slow down where painted", "SORTTIME"),
    ("ATTRACTOR", "Attractor Bulge", "Push the wall out near an object (Path Manipulator)", "FORCE_FORCE"),
    ("PAUSE_GROUP", "Pauses", "Dwell where painted", "PAUSE"),
    ("ZWAVE", "Wavy Layers (Z)", "Non-planar: layers go up and down", "EMPTY_SINGLE_ARROW"),
    ("SMOOTH", "Smooth", "Relax a jagged path", "MOD_SMOOTH"),
    ("MATERIAL_GROUP", "Material where Painted", "Print in another material where a vertex "
                       "group (or, on a point cloud, an attribute) is painted", "MATERIAL"),
    ("MATERIAL_HEIGHT", "Material by Height", "Print in another material above a height",
     "SORTSIZE"),
    ("MATERIAL", "Material", "Print in another filament where painted (a vertex group or a "
                 "point attribute) or above a height", "MATERIAL"),
]

# The + menu shows each kind of effect once (0.20.2); variants (fuzzy where
# painted, twisted ribs, openings where painted, material by height) are
# settings of the effect: Where, Shift / Layer, Alternate. Knit is listed
# again (0.27): its stitch (Alternate + Stitch Lift) is hard to find from
# Ribs. The other preset ids stay for scripts and gcg.material_effect.
# None = a separator.
MENU = ["FUZZY", "RIBS", "KNIT", "NOISE", "IMAGE", "TEXTURE", "ATTRACTOR", "ZWAVE", "SMOOTH", None,
        "HONEYCOMB", None, "FLOW_GROUP", "SPEED_GROUP", "PAUSE_GROUP", None, "MATERIAL"]


def _first_group(context):
    s = _g(context).source
    if s is not None and s.type == 'MESH' and s.vertex_groups:
        return s.vertex_groups.active.name if s.vertex_groups.active else s.vertex_groups[0].name
    return ""


class GCG_OT_effect_add(bpy.types.Operator):
    """Add an effect to the stack"""
    bl_idname = "gcg.effect_add"
    bl_label = "Add Effect"
    bl_options = {'REGISTER', 'UNDO'}
    preset: EnumProperty(items=[(a, b, c, d, i) for i, (a, b, c, d) in enumerate(PRESETS)])

    def execute(self, context):
        g = _g(context)
        live.SUSPEND += 1
        try:
            e = g.effects.add()
            e.uid = uuid.uuid4().hex[:8]
            label = dict((p[0], p[1]) for p in PRESETS)[self.preset]
            e.name = label
            p = self.preset
            if p in ("FUZZY", "FUZZY_GROUP", "RIBS", "TWIST", "KNIT", "NOISE", "IMAGE", "TEXTURE",
                     "ATTRACTOR", "ZWAVE"):
                # surface effects shape the visible skin, as fuzzy skin does in
                # a slicer: inner walls stay put so they keep supporting it
                e.features = {"OUTER", "SPIRAL", "RING", "STRUT", "CUSTOM"}
            if p in ("FUZZY", "FUZZY_GROUP"):
                e.type, e.pattern, e.amount, e.scale, e.bias = "DISPLACE", "NOISE", 0.3, 0.4, "BOTH"
                if p == "FUZZY_GROUP":
                    e.mask, e.mask_name = "VGROUP", _first_group(context)
            elif p in ("RIBS", "TWIST"):
                e.type, e.pattern, e.amount, e.wave_along, e.count = "DISPLACE", "WAVE", 0.8, "ANGLE", 24
                if p == "TWIST":
                    e.layer_shift = 0.02
            elif p == "KNIT":
                e.type, e.pattern, e.amount, e.wave_along, e.count = "DISPLACE", "WAVE", 0.5, "ANGLE", 48
                e.layer_mode, e.layer_every, e.stitch_lift = "ALTERNATE", 1, 0.25
            elif p in ("HONEYCOMB", "OPEN_GROUP"):
                # every wall, so the opening goes through the whole shell
                e.features = {"OUTER", "INNER", "SPIRAL", "CUSTOM"}
                e.type, e.threshold = "OPEN", 0.5
                if p == "HONEYCOMB":
                    e.pattern, e.wave_along, e.count = "HONEYCOMB", "ANGLE", 12
                else:
                    e.pattern, e.mask, e.mask_name = "CONSTANT", "VGROUP", _first_group(context)
            elif p == "NOISE":
                e.type, e.pattern, e.amount, e.scale, e.octaves = "DISPLACE", "SMOOTH_NOISE", 1.0, 8.0, 3
            elif p == "IMAGE":
                e.type, e.pattern, e.amount, e.bias = "DISPLACE", "IMAGE", 0.6, "OUT"
            elif p == "TEXTURE":
                e.type, e.pattern, e.amount = "DISPLACE", "TEXTURE", 0.6
                e.texture = next(iter(bpy.data.textures), None) or bpy.data.textures.new("GCG Texture", 'CLOUDS')
                show_texture(context, e.texture)
            elif p == "FLOW_GROUP":
                e.type, e.mask, e.mask_name, e.amount = "FLOW", "VGROUP", _first_group(context), 1.5
            elif p == "SPEED_GROUP":
                e.type, e.mask, e.mask_name, e.amount = "SPEED", "VGROUP", _first_group(context), 0.4
            elif p == "ATTRACTOR":
                e.type, e.mask, e.amount, e.radius = "DISPLACE", "ATTRACTOR", 3.0, 25.0
                e.attractor = _new_empty(context, "GCG Attractor")
            elif p == "PAUSE_GROUP":
                e.type, e.mask, e.mask_name, e.amount = "PAUSE", "VGROUP", _first_group(context), 500.0
            elif p == "ZWAVE":
                e.type, e.pattern, e.amount, e.wave_along, e.count = "ZOFFSET", "WAVE", 0.15, "ANGLE", 6
            elif p == "SMOOTH":
                e.type, e.amount = "SMOOTH", 0.0
            elif p == "MATERIAL":
                src = g.source
                painted = src is not None and (
                    src.type == 'POINTCLOUD' or g.mode == "WIRE_LATTICE"
                    or (src.type == 'MESH' and len(src.vertex_groups)))
                _material_effect(context, e, "MATERIAL_GROUP" if painted else "MATERIAL_HEIGHT")
            elif p in ("MATERIAL_GROUP", "MATERIAL_HEIGHT"):
                _material_effect(context, e, p)
            g.effect_index = len(g.effects) - 1
        finally:
            live.SUSPEND -= 1
        live.request("effects")
        return {'FINISHED'}


def _next_slot(g, after=None):
    """A loaded filament other than the main one (after 'after', cycling)."""
    from . import ams
    m = ams.main(g)
    pool = [s.key for s in ams.loaded(g) if m is None or s.key != m.key]
    if not pool:
        return ""
    if after in pool:
        return pool[(pool.index(after) + 1) % len(pool)]
    return pool[0]


def _material_effect(context, e, preset, slot=None):
    """A Material effect on every kind of line, for a filament (by default
    the first loaded one that is not the main filament)."""
    from . import ams
    g = _g(context)
    e.type, e.threshold = "MATERIAL", 0.5
    e.features = {it[0] for it in props.FEATURE_ITEMS}
    e.slot = slot if slot is not None else _next_slot(g)
    s = ams.find(g, e.slot)
    name = ams.what(s) if s is not None else "Material"
    if preset == "MATERIAL_HEIGHT":
        e.mask = "HEIGHT"
        lo, hi = 0.0, 20.0
        if state.FINAL is not None and len(state.FINAL.pos):
            z = state.FINAL.pos[:, 2]
            lo = hi = float((z.min() + z.max()) / 2)
        e.z_from, e.z_to = lo, hi + 0.01
        e.name = f"{name} above {lo:.0f} mm"
    else:
        src = g.source
        if (src is not None and src.type == 'POINTCLOUD') or g.mode == "WIRE_LATTICE":
            names = state.POINT_ATTRS or []
            e.mask = "ATTRIBUTE"
            e.mask_name = g.attr_material if g.attr_material in names or not names else names[0]
            e.threshold = 0.5
        else:
            e.mask, e.mask_name = "VGROUP", _first_group(context)
        e.name = f"{name} where painted"


def _new_empty(context, name):
    g = _g(context)
    k = bridge.mm_per_unit(context.scene)
    em = bpy.data.objects.new(name, None)
    em.empty_display_type = 'SPHERE'
    em.empty_display_size = 10.0 / k
    loc = (g.bed_x / 2 / k, g.bed_y / 2 / k, 20.0 / k)
    if g.source is not None:
        bb = _world_bbox(g.source, context.evaluated_depsgraph_get())
        if bb is not None:
            lo, hi = bb
            loc = (hi[0], (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2)
    em.location = loc
    context.scene.collection.objects.link(em)
    return em


# --------------------------------------------------------------------------
# Materials (0.15)
# --------------------------------------------------------------------------

def _hex_rgb(h):
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (1, 3, 5))


_SLOT_ITEMS = []
_PRESET_ITEMS = []
_PRESET_LIST = []


_SLOT_TARGET = ["EFFECT"]


def _slot_items(self, context):
    from . import ams
    g = context.scene.gcg
    _SLOT_ITEMS.clear()
    if _SLOT_TARGET[0] == "SUPPORT":
        _SLOT_ITEMS.append(("_MODEL", "Same as the model", "The support prints in the "
                                                            "filament of the model next to it"))
    for s in ams.loaded(g):
        _SLOT_ITEMS.append((s.key, ams.label(s, g), f"The filament in {ams.display(g, s.key)}"))
    if len(_SLOT_ITEMS) < 1:
        _SLOT_ITEMS.append(("", "(nothing loaded)", "Load a filament in 1 Printer > Filament"))
    return _SLOT_ITEMS


class GCG_OT_pick_slot(bpy.types.Operator):
    """Pick a loaded filament (AMS slot or spool)"""
    bl_idname = "gcg.pick_slot"
    bl_label = "Pick Filament"
    bl_options = {'REGISTER', 'UNDO'}
    bl_property = "key"
    target: StringProperty(default="EFFECT", options={'HIDDEN'})
    index: IntProperty(default=-1, options={'HIDDEN'})
    key: EnumProperty(name="Filament", items=_slot_items)

    @classmethod
    def description(cls, context, properties):
        return {"SUPPORT": "The filament the support prints in",
                "MAIN": "The filament that prints wherever no Material effect says otherwise"
                }.get(properties.target, "The filament this effect prints in")

    def invoke(self, context, event):
        _SLOT_TARGET[0] = self.target
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        from . import ams
        g = _g(context)
        key = "" if self.key == "_MODEL" else self.key
        if self.target == "SUPPORT":
            g.support_slot = key
        elif self.target == "MAIN":
            g.main_slot = key
        elif 0 <= self.index < len(g.effects):
            e = g.effects[self.index]
            e.slot = key
            s = ams.find(g, key)
            if s is not None and (not e.name or e.name.startswith(("Effect", "Material"))):
                e.name = f"{ams.what(s)} {e.mask_name}".strip()
        else:
            return {'CANCELLED'}
        ams.sync(g)
        live.request("effects")
        return {'FINISHED'}


class GCG_OT_slot_main(bpy.types.Operator):
    """Make this the main filament: it prints wherever no Material effect says otherwise"""
    bl_idname = "gcg.slot_main"
    bl_label = "Main Filament"
    bl_options = {'REGISTER', 'UNDO'}
    slot: StringProperty(options={'HIDDEN'})

    def execute(self, context):
        g = _g(context)
        g.main_slot = self.slot
        live.request("effects")
        return {'FINISHED'}


def _preset_items(self, context):
    from . import ams
    _PRESET_ITEMS.clear()
    _PRESET_LIST[:] = ams.presets(context.scene.gcg)
    for i, (shown, _prof) in enumerate(_PRESET_LIST):
        _PRESET_ITEMS.append((f"P{i}", shown, f"Bambu Studio's '{shown}' preset"))
    if not _PRESET_ITEMS:
        _PRESET_ITEMS.append(("", "(no presets: Bambu Studio not found)", "Bambu Studio's "
                                                                          "filament presets"))
    return _PRESET_ITEMS


class GCG_OT_ams_preset(bpy.types.Operator):
    """Fill this slot from one of Bambu Studio's filament presets for this printer
    (temperatures, density, flow limit and Bambu's preset id, which the slot mapping uses)"""
    bl_idname = "gcg.ams_preset"
    bl_label = "Filament Preset"
    bl_options = {'REGISTER', 'UNDO'}
    bl_property = "preset"
    slot: StringProperty(options={'HIDDEN'})
    preset: EnumProperty(name="Preset", items=_preset_items)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        from . import ams
        g = _g(context)
        s = ams.find(g, self.slot)
        if s is None or not self.preset:
            return {'CANCELLED'}
        i = int(self.preset[1:])
        if not (0 <= i < len(_PRESET_LIST)):
            return {'CANCELLED'}
        shown, profile = _PRESET_LIST[i]
        ams.apply_preset(g, s, profile, shown)
        live.request("stats")
        return {'FINISHED'}


class GCG_OT_ams_load(bpy.types.Operator):
    """Load the AMS slots stored with this printer (or start a fresh set)"""
    bl_idname = "gcg.ams_load"
    bl_label = "Set Up AMS Slots"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from . import ams
        ams.load(_g(context))
        return {'FINISHED'}


class GCG_OT_printer_duplicate(bpy.types.Operator):
    """A copy of this printer under a new name: for several printers of the same model with
    different filaments in their AMS. The copy is based on the same model"""
    bl_idname = "gcg.printer_duplicate"
    bl_label = "Duplicate Printer"
    bl_options = {'REGISTER', 'UNDO'}
    label: StringProperty(name="Name", default="")

    def invoke(self, context, event):
        g = _g(context)
        self.label = printers.get(g.printer_slug)["label"] + " 2"
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        from . import ams
        g = _g(context)
        if not self.label.strip():
            return {'CANCELLED'}
        ams.save(g)                     # the copy starts with this AMS
        try:
            new = printers.duplicate(g.printer_slug, self.label.strip())
        except RuntimeError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        props.printer_items(g, context)
        g.printer_slug = new
        props.apply_printer(g, new)
        self.report({'INFO'}, f"New printer '{self.label.strip()}'")
        return {'FINISHED'}


_PICK_ITEMS = []


def _pick_items(self, context):
    _PICK_ITEMS.clear()
    try:
        names = bridge.point_attribute_names(context.scene.gcg.source)
    except Exception:
        names = []
    for n in names:
        _PICK_ITEMS.append((n, n, f"The point attribute '{n}' of the model"))
    if not _PICK_ITEMS:
        _PICK_ITEMS.append(("", "(no point attributes)", "The model has no numeric point "
                                                         "attributes"))
    return _PICK_ITEMS


class GCG_OT_point_attribute_pick(bpy.types.Operator):
    """Pick one of the model's attributes (point cloud, Geometry Nodes points or the mesh's
    vertices) as this effect's Where"""
    bl_idname = "gcg.point_attribute_pick"
    bl_label = "Pick Attribute"
    bl_options = {'REGISTER', 'UNDO'}
    bl_property = "name"
    index: IntProperty(default=-1, options={'HIDDEN'})
    name: EnumProperty(name="Attribute", items=_pick_items)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        g = _g(context)
        if not self.name or not (0 <= self.index < len(g.effects)):
            return {'CANCELLED'}
        e = g.effects[self.index]
        e.mask = "ATTRIBUTE"
        e.mask_name = self.name
        return {'FINISHED'}


class GCG_OT_material_next(bpy.types.Operator):
    """Another Material effect on the same Where right after this one: the next material
    where the weight is higher (half way between this threshold and 1). Layered effects
    split the values into bands, the later one wins"""
    bl_idname = "gcg.material_next"
    bl_label = "Next Material Above"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        g = _g(context)
        return len(g.effects) > 0 and g.effects[g.effect_index].type == "MATERIAL"

    def execute(self, context):
        g = _g(context)
        if not _next_slot(g):
            self.report({'WARNING'}, "Load another filament first (1 Printer > Filament)")
            return {'CANCELLED'}
        i = g.effect_index
        src = g.effects[i]
        live.SUSPEND += 1
        try:
            e = g.effects.add()
            for p in src.bl_rna.properties:
                if p.identifier in ("rna_type",) or p.is_readonly:
                    continue
                setattr(e, p.identifier, getattr(src, p.identifier))
            e.uid = uuid.uuid4().hex[:8]
            from . import ams
            e.slot = _next_slot(g, src.slot)
            e.threshold = round((src.threshold + 1.0) / 2.0, 3)
            s = ams.find(g, e.slot)
            e.name = f"{ams.what(s) if s else 'Material'} above {e.threshold:.2f}"
            g.effects.move(len(g.effects) - 1, i + 1)
            g.effect_index = i + 1
        finally:
            live.SUSPEND -= 1
        live.request("effects")
        return {'FINISHED'}


class GCG_OT_ams_slot(bpy.types.Operator):
    """The filament in this slot: preset, type, colour, temperatures, fan, flow"""
    bl_idname = "gcg.ams_slot"
    bl_label = "Filament"
    bl_options = {'REGISTER'}
    slot: StringProperty(options={'HIDDEN'})

    @classmethod
    def description(cls, context, properties):
        from . import ams
        g = _g(context)
        s = ams.find(g, properties.slot)
        if s is None:
            return "A slot"
        name = ams.display(g, s.key)
        if not s.loaded:
            return f"{name}: empty. Click to load a filament"
        m = ams.main(g)
        star = " (main)" if m is not None and m.key == s.key else ""
        return (f"{name}{star}: {ams.what(s)}, {s.nozzle_temp} °C / bed {s.bed_temp} °C. "
                f"Click for its settings")

    def invoke(self, context, event):
        from . import side
        return side.open_side(GCG_OT_ams_slot, context, event, "s", slot=self.slot)

    def draw(self, context):
        from . import ams
        g = _g(context)
        s = ams.find(g, self.slot)
        lay = self.layout
        if s is None:
            lay.label(text="No such slot", icon='ERROR')
            return
        m = ams.main(g)
        is_main = m is not None and m.key == s.key
        r = lay.row(align=True)
        r.label(text=ams.display(g, s.key))
        r.prop(s, "loaded", text="Loaded", toggle=True)
        sub = r.row(align=True)
        sub.enabled = s.loaded
        sub.operator("gcg.slot_main", text="Main", icon='SOLO_ON' if is_main else 'SOLO_OFF',
                     depress=is_main).slot = s.key
        col = lay.column()
        col.enabled = s.loaded
        if ams.presets(g):
            rr = col.row(align=True)
            rr.operator("gcg.ams_preset", text=s.preset or "Bambu Preset...",
                        icon='PRESET').slot = s.key
        r = col.row(align=True)
        r.prop(s, "type", text="")
        r.prop(s, "colour", text="")
        col.prop(s, "name", text="", placeholder="Name (optional)")
        col.separator()
        grid = col.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
        grid.prop(s, "nozzle_temp", text="Nozzle")
        grid.prop(s, "nozzle_temp_first", text="1st Layer")
        grid.prop(s, "bed_temp", text="Bed")
        grid.prop(s, "bed_temp_first", text="1st Layer")
        grid.prop(s, "fan", text="Fan")
        grid.prop(s, "fan_first_layer", text="From Layer")
        col.separator()
        if ams.per_slot(g) and not ams.is_spool(s.key):
            r = col.row(align=True)
            r.label(text="Feeds")
            cur = ams.slot_nozzle(g, s.key)
            for j in range(ams.nozzle_count(g)):
                op = r.operator("gcg.slot_nozzle", text=ams.nozzle_name(g, j), depress=cur == j)
                op.slot, op.nozzle = s.key, j
        elif ams.nozzle_count(g) > 1:
            col.label(text=f"Feeds the {ams.nozzle_name(g, ams.slot_nozzle(g, s.key)).lower()}",
                      icon='TOOL_SETTINGS')
        col.separator()
        grid = col.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
        grid.prop(s, "flow", text="Flow")
        grid.prop(s, "max_volumetric", text="Max mm³/s")
        grid.prop(s, "density", text="g/cm³")
        grid.prop(s, "filament_id", text="ID")

    def execute(self, context):
        return {'FINISHED'}


class GCG_OT_printer_settings(bpy.types.Operator):
    """The printer's bed, nozzle, start G-code and scene units"""
    bl_idname = "gcg.printer_settings"
    bl_label = "Printer Settings"
    bl_options = {'REGISTER'}

    def invoke(self, context, event):
        from . import side
        return side.open_side(GCG_OT_printer_settings, context, event, "m")

    def draw(self, context):
        from ..core import printers as pr
        g = _g(context)
        lay = self.layout
        p = pr.get(g.printer_slug)
        rnd = g.bed_shape == "ROUND"
        r = lay.row(align=True)
        r.label(text=p["label"], icon='SETTINGS')
        r.operator("gcg.printer_edit", text="Edit", icon='GREASEPENCIL').new = False
        if p.get("user"):
            r.operator("gcg.printer_remove", text="", icon='LOOP_BACK' if p.get("builtin") else 'TRASH')
        r.operator("gcg.printer_duplicate", text="", icon='DUPLICATE')
        r.operator("gcg.import_profile", text="", icon='IMPORT')
        col = lay.column(align=True)
        col.label(text="Bed")
        row = col.row(align=True)
        row.prop(g, "bed_x", text="Ø X" if rnd else "X")
        row.prop(g, "bed_y", text="Ø Y" if rnd else "Y")
        row.prop(g, "bed_z", text="Z")
        row = col.row(align=True)
        row.prop(g, "bed_shape", text="")
        row.prop(g, "bed_origin", text="")
        if g.bed_origin == "CUSTOM":
            row = col.row(align=True)
            row.prop(g, "origin_x", text="X0 at")
            row.prop(g, "origin_y", text="Y0 at")
        col = lay.column(align=True)
        col.label(text="Filament")
        col.prop(g, "filament_diameter", text="Filament Ø")
        if len(g.heaters):
            col = lay.column(align=True)
            for h in g.heaters:
                col.prop(h, "temp", text=f"{h.label} °C (0 = off)")
        col = lay.column(align=True)
        col.label(text=f"G-code: {pr.firmware(p['firmware'])['label']}")
        st = pr.gcode_status(g.printer_slug)
        r = col.row(align=True)
        if st["verified"]:
            r.label(text="Start / end: " + {"sliced": "from a sliced file",
                                            "imported": "from your slicer profile",
                                            "bambu_studio": "Bambu Studio's own"}.get(
                                                st["start"], "your own"), icon='CHECKMARK')
        else:
            r.label(text="Start: generic", icon='INFO')
            r.operator("gcg.printer_edit", text="Set Up", icon='PREFERENCES').new = False
        pc = pr.pause_gcode(g.printer_slug)
        r = col.row(align=True)
        if pc:
            r.label(text=f"Pause: {pc.splitlines()[0][:30]}", icon='CHECKMARK')
        else:
            r.alert = True
            r.label(text="No pause command", icon='ERROR')
            r.operator("gcg.printer_edit", text="Set Up", icon='PREFERENCES').new = False
        col = lay.column(align=True)
        col.label(text="Scene")
        r = col.row(align=True)
        r.prop(g, "units", text="")
        r.operator("gcg.setup_scene", text="", icon='PREFERENCES')
        r.operator("gcg.view_bed", text="", icon='VIEW_PERSPECTIVE')

    def execute(self, context):
        return {'FINISHED'}


class GCG_OT_nozzle_settings(bpy.types.Operator):
    """This nozzle: its size, hot end and which filaments feed it"""
    bl_idname = "gcg.nozzle_settings"
    bl_label = "Nozzle"
    bl_options = {'REGISTER'}
    index: IntProperty(default=0, options={'HIDDEN'})

    @classmethod
    def description(cls, context, properties):
        from . import ams
        g = _g(context)
        i = properties.index
        if i >= len(g.nozzles):
            return "A nozzle"
        n = g.nozzles[i]
        return (f"{ams.nozzle_name(g, i)}: {n.diameter:g} mm, {n.volume}. Fed by "
                f"{ams.fed_by(g, i)}. Click for its settings")

    def invoke(self, context, event):
        from . import side
        return side.open_side(GCG_OT_nozzle_settings, context, event, "s", index=self.index)

    def draw(self, context):
        from . import ams
        g = _g(context)
        lay = self.layout
        i = self.index
        if i >= len(g.nozzles):
            lay.label(text="No such nozzle", icon='ERROR')
            return
        n = g.nozzles[i]
        lay.label(text=ams.nozzle_name(g, i), icon='TOOL_SETTINGS')
        col = lay.column()
        col.use_property_split = True
        col.use_property_decorate = False
        col.prop(n, "diameter", text="Size (mm)")
        if ams.shared_size(g):
            col.label(text="Bambu Studio: one size for all nozzles", icon='INFO')
        col.prop(n, "volume")
        col.prop(n, "hardened")
        lay.separator()
        lay.label(text="Fed by: " + ams.fed_by(g, i), icon='PACKAGE')
        if g.use_ams and not ams.per_slot(g):
            for u in range(g.ams_units):
                r = lay.row(align=True)
                r.label(text=f"AMS {ams.UNITS[u]}")
                for j in range(ams.nozzle_count(g)):
                    op = r.operator("gcg.ams_unit_nozzle", text=ams.nozzle_name(g, j),
                                    depress=ams.unit_nozzle(g, u) == j)
                    op.unit, op.nozzle = u, j

    def execute(self, context):
        return {'FINISHED'}


class GCG_OT_ams_unit_nozzle(bpy.types.Operator):
    """Plug this AMS unit into this nozzle: all four of its slots feed it"""
    bl_idname = "gcg.ams_unit_nozzle"
    bl_label = "AMS Unit to Nozzle"
    bl_options = {'REGISTER', 'UNDO'}
    unit: IntProperty(options={'HIDDEN'})
    nozzle: IntProperty(options={'HIDDEN'})

    def execute(self, context):
        g = _g(context)
        if 0 <= self.unit < len(g.ams_nozzle):
            g.ams_nozzle[self.unit] = self.nozzle
        live.request("effects")
        return {'FINISHED'}


class GCG_OT_slot_nozzle(bpy.types.Operator):
    """The nozzle this slot's filament goes to"""
    bl_idname = "gcg.slot_nozzle"
    bl_label = "Slot to Nozzle"
    bl_options = {'REGISTER', 'UNDO'}
    slot: StringProperty(options={'HIDDEN'})
    nozzle: IntProperty(options={'HIDDEN'})

    def execute(self, context):
        from . import ams
        s = ams.find(_g(context), self.slot)
        if s is None:
            return {'CANCELLED'}
        s.nozzle = self.nozzle
        live.request("effects")
        return {'FINISHED'}


class GCG_OT_quality_reset(bpy.types.Operator):
    """Settings were changed after the quality preset was picked: back to the preset"""
    bl_idname = "gcg.quality_reset"
    bl_label = "Back to the Preset"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        g = _g(context)
        qid = g.quality_id
        for q, _n, _d, st in props.quality_list(g):
            if q == qid and st is not None:
                props.apply_quality(g, q, st)
                return {'FINISHED'}
        return {'CANCELLED'}


class GCG_OT_lattice_piece_next(bpy.types.Operator):
    """Show another piece of the point cloud in the drawing"""
    bl_idname = "gcg.lattice_piece_next"
    bl_label = "Another Piece"
    bl_options = {'INTERNAL'}

    def execute(self, context):
        g = _g(context)
        g.lat_preview_seed = g.lat_preview_seed + 1
        for area in context.screen.areas if context.screen else ():
            area.tag_redraw()
        return {'FINISHED'}


class GCG_OT_lattice_calibration(bpy.types.Operator):
    """Make the test pieces (Calibration): bridges and cantilevers of every length, each
    with the settings it tests as point values. It becomes the model and prints with
    Unsupported: Print Anyway, so you see how far each setting reaches"""
    bl_idname = "gcg.lattice_calibration"
    bl_label = "Create Test Pieces"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from . import calib
        cat = calib.create_pieces(context)
        self.report({'INFO'}, f"{len(cat['pieces'])} test pieces made. Changed: Unsupported = "
                              "Print Anyway, Max Bridge / Cantilever / Overhang Chain raised "
                              "(set them back for your model)")
        return {'FINISHED'}


class GCG_OT_pic_detail(bpy.types.Operator):
    """The drawing large, with its legend"""
    bl_idname = "gcg.pic_detail"
    bl_label = "Drawing"
    bl_options = {'REGISTER'}
    name: StringProperty(options={'HIDDEN'})

    def invoke(self, context, event):
        from . import side
        return side.open_side(GCG_OT_pic_detail, context, event, "l", name=self.name)

    def draw(self, context):
        from . import panels
        panels.draw_detail(self.layout, context, self.name)

    def execute(self, context):
        return {'FINISHED'}


class GCG_OT_analysis_detail(bpy.types.Operator):
    """The model's analysis: size, mesh, bed contact, overhangs"""
    bl_idname = "gcg.analysis_detail"
    bl_label = "Model"
    bl_options = {'REGISTER'}

    def invoke(self, context, event):
        from . import side
        return side.open_side(GCG_OT_analysis_detail, context, event, "m")

    def draw(self, context):
        from . import panels
        panels.draw_analysis(self.layout, context)

    def execute(self, context):
        return {'FINISHED'}


class GCG_OT_ams_info(bpy.types.Operator):
    """How the printer knows the slot"""
    bl_idname = "gcg.ams_info"
    bl_label = "How the Printer Finds the Slot"
    bl_options = {'INTERNAL'}

    @classmethod
    def description(cls, context, properties):
        from . import ams
        return ams.explain(_g(context))

    def execute(self, context):
        return {'CANCELLED'}


class GCG_OT_material_effect(bpy.types.Operator):
    """Add a Material effect for the active material to 4 Modify Path: where it prints"""
    bl_idname = "gcg.material_effect"
    bl_label = "Where it Prints"
    bl_options = {'REGISTER', 'UNDO'}
    preset: EnumProperty(items=[("MATERIAL_GROUP", "Where Painted", "A vertex group (point "
                                 "cloud: an attribute) says where"),
                                ("MATERIAL_HEIGHT", "By Height", "Above a height")])
    slot: StringProperty(default="", options={'HIDDEN'})

    def execute(self, context):
        g = _g(context)
        live.SUSPEND += 1
        try:
            e = g.effects.add()
            e.uid = uuid.uuid4().hex[:8]
            _material_effect(context, e, self.preset, self.slot or None)
            g.effect_index = len(g.effects) - 1
        finally:
            live.SUSPEND -= 1
        live.request("effects")
        return {'FINISHED'}


class GCG_OT_idle_check(bpy.types.Operator):
    """Check the nozzles that are not printing against what is printed already (they sit
    beside the active one: tall struts can be hit). Wireframes and lattices"""
    bl_idname = "gcg.idle_check"
    bl_label = "Check Idle Nozzles"

    @classmethod
    def poll(cls, context):
        return state.FINAL is not None

    def execute(self, context):
        from ..core import materials, wireframe
        g = _g(context)
        s = bridge.settings(context.scene)
        if not s.get("materials"):
            self.report({'WARNING'}, "Several Materials is off")
            return {'CANCELLED'}
        setup, _ = bridge.material_setup(g)
        tp, mats = materials.prepare(state.FINAL, s)
        profile, _ = wireframe.parse_profile(s.get("nozzle_profile") or [])
        hits, first, pts = materials.idle_collisions(tp, mats, setup, profile)
        state.IDLE_CHECK = {"hits": hits, "first": first, "points": pts,
                            "idle": setup.get("idle"), "count": setup["count"]}
        draw.invalidate()
        bridge.redraw()
        if setup["count"] < 2 or setup.get("idle") == "parked":
            self.report({'INFO'}, "The idle nozzles are parked (or there is one): nothing to hit")
        elif hits:
            self.report({'WARNING'}, f"{hits} spot(s) where an idle nozzle hits the print "
                                     f"(first at point {first})")
        else:
            self.report({'INFO'}, "No idle nozzle hits the print")
        return {'FINISHED'}


class GCG_OT_effect_remove(bpy.types.Operator):
    """Remove the active effect"""
    bl_idname = "gcg.effect_remove"
    bl_label = "Remove Effect"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return len(_g(context).effects) > 0

    def execute(self, context):
        g = _g(context)
        g.effects.remove(g.effect_index)
        g.effect_index = max(min(g.effect_index, len(g.effects) - 1), 0)
        live.request("effects")
        return {'FINISHED'}


class GCG_OT_effect_move(bpy.types.Operator):
    """Move the active effect up or down the stack (order matters)"""
    bl_idname = "gcg.effect_move"
    bl_label = "Move Effect"
    bl_options = {'REGISTER', 'UNDO'}
    direction: EnumProperty(items=[("UP", "Up", ""), ("DOWN", "Down", "")])

    def execute(self, context):
        g = _g(context)
        i = g.effect_index
        j = i - 1 if self.direction == "UP" else i + 1
        if 0 <= j < len(g.effects):
            g.effects.move(i, j)
            g.effect_index = j
            live.request("effects")
        return {'FINISHED'}


class GCG_OT_effect_duplicate(bpy.types.Operator):
    """Duplicate the active effect"""
    bl_idname = "gcg.effect_duplicate"
    bl_label = "Duplicate Effect"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return len(_g(context).effects) > 0

    def execute(self, context):
        g = _g(context)
        src = g.effects[g.effect_index]
        live.SUSPEND += 1
        try:
            e = g.effects.add()
            for p in src.bl_rna.properties:
                if p.identifier in ("rna_type",) or p.is_readonly:
                    continue
                setattr(e, p.identifier, getattr(src, p.identifier))
            e.uid = uuid.uuid4().hex[:8]
            e.name = src.name + " copy"
            g.effect_index = len(g.effects) - 1
        finally:
            live.SUSPEND -= 1
        live.request("effects")
        return {'FINISHED'}


class GCG_OT_paint_group(bpy.types.Operator):
    """Paint this effect's vertex group on the model (Weight Paint)"""
    bl_idname = "gcg.paint_group"
    bl_label = "Paint Weights"
    bl_options = {'REGISTER', 'UNDO'}
    index: IntProperty(default=-1)

    @classmethod
    def poll(cls, context):
        s = _g(context).source
        return s is not None and s.type == 'MESH'

    def execute(self, context):
        g = _g(context)
        obj = g.source
        e = g.effects[self.index] if 0 <= self.index < len(g.effects) else None
        name = (e.mask_name if e and e.mask_name else (e.name if e else "GCG Weights"))
        vg = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
        obj.vertex_groups.active_index = vg.index
        if e is not None:
            e.mask = "VGROUP"
            e.mask_name = vg.name
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for o in context.selected_objects:
            o.select_set(False)
        obj.hide_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode='WEIGHT_PAINT')
        self.report({'INFO'}, f"Painting '{vg.name}': the path updates as you paint")
        return {'FINISHED'}


class GCG_OT_copy_weights(bpy.types.Operator):
    """Copy the model's vertex groups onto the toolpath object, so Blender's
    own modifiers (Displace, Smooth, Geometry Nodes) can use them on the path"""
    bl_idname = "gcg.copy_weights"
    bl_label = "Vertex Groups to Toolpath"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        s = _g(context).source
        return state.BASE is not None and s is not None and s.type == 'MESH' and len(s.vertex_groups)

    def execute(self, context):
        names = [vg.name for vg in _g(context).source.vertex_groups]
        n = bridge.copy_weights_to_toolpath(context.scene, names)
        self.report({'INFO'}, f"{n} vertex group(s) on the toolpath")
        return {'FINISHED'}


class GCG_OT_select_toolpath(bpy.types.Operator):
    """Show and select the toolpath object, to add Blender modifiers to it
    (Displace, Lattice, Simple Deform, Geometry Nodes...). They are exported."""
    bl_idname = "gcg.select_toolpath"
    bl_label = "Edit Toolpath Object"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return bridge.toolpath_object(context.scene, create=False) is not None

    def execute(self, context):
        obj = bridge.toolpath_object(context.scene, create=False)
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        obj.hide_set(False)
        for o in context.selected_objects:
            o.select_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        for area in context.screen.areas:
            if area.type == 'PROPERTIES':
                for sp in area.spaces:
                    if sp.type == 'PROPERTIES':
                        try:
                            sp.context = 'MODIFIER'
                        except TypeError:
                            pass
        return {'FINISHED'}


class GCG_OT_hide_toolpath(bpy.types.Operator):
    """Hide the toolpath object again (the coloured overlay stays)"""
    bl_idname = "gcg.hide_toolpath"
    bl_label = "Hide Toolpath Object"

    def execute(self, context):
        obj = bridge.toolpath_object(context.scene, create=False)
        if obj is not None:
            obj.hide_set(True)
        return {'FINISHED'}


# --------------------------------------------------------------------------
# Printer, reference, templates
# --------------------------------------------------------------------------

def _read_reference_lines(path):
    if path.lower().endswith(".3mf"):
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.startswith("Metadata/plate_") and n.endswith(".gcode")]
            if not names:
                raise ValueError("This .3mf holds no sliced plate. In BambuStudio use "
                                 "'Export plate sliced file'.")
            return z.read(sorted(names)[0]).decode("utf-8", errors="replace").splitlines()
    with open(path, "r", errors="replace") as f:
        return f.read().splitlines()


def _config_value(lines, key):
    needle = "; " + key
    for s in lines:
        s = s.strip()
        if s.startswith(needle) and "=" in s:
            head, _, val = s.partition("=")
            if head.strip() == needle:
                return val.strip()
    return None


def inspect_reference(g, path):
    lines = _read_reference_lines(path)
    det = printers.detect_from_lines(lines)
    info = []
    if det.get("slug"):
        g.printer = det["slug"]
        info.append(f"{det['profile']['label']}")
    else:
        info.append(f"unknown printer '{det.get('declared_name') or '?'}'")
    area = _config_value(lines, "printable_area") or _config_value(lines, "bed_shape")
    if area:
        from ..core import importers
        pts = importers._corner_list(area)
        if pts:
            bx, by, shape, origin = importers.bed_from_corners(pts)
            g.bed_x, g.bed_y = bx, by
            g.bed_shape = "ROUND" if shape == "round" else "RECT"
            if isinstance(origin, list):
                g.bed_origin = "CUSTOM"
                g.origin_x, g.origin_y = origin
            else:
                g.bed_origin = origin.upper()
    h = _config_value(lines, "printable_height")
    if h:
        try:
            g.bed_z = float(h.split(",")[0])
        except ValueError:
            pass
    noz = _config_value(lines, "nozzle_diameter")
    if noz:
        try:
            g.nozzle_diameter = float(noz.split(",")[0])
            info.append(f"nozzle {g.nozzle_diameter:g}")
        except ValueError:
            pass
    slot = reference_filament(path, lines)
    if slot:
        info.append(slot)
    else:
        ft = _config_value(lines, "filament_type")
        if ft:
            info.append(ft.split(";")[0].split(",")[0])
    g.reference_info = " | ".join(info)
    return det


def reference_filament(path, lines):
    """Which filament (and AMS slot) the reference was sliced with: it is
    what the merged file will use, so the panel says so."""
    import re
    slot = None
    for l in lines[:6000]:
        m = re.match(r"\s*M620\s+S(\d+)A", l)
        if m:
            slot = int(m.group(1)) + 1
            break
    kind = colour = None
    if path.lower().endswith(".3mf"):
        try:
            with zipfile.ZipFile(path) as z:
                cfg = z.read("Metadata/slice_info.config").decode("utf-8", "replace")
            m = re.search(r'<filament id="(\d+)"[^>]*type="([^"]*)"[^>]*color="([^"]*)"', cfg)
            if m:
                slot = slot or int(m.group(1))
                kind, colour = m.group(2), m.group(3)
        except Exception:
            pass
    if kind is None:
        ft = _config_value(lines, "filament_type")
        kind = ft.split(";")[0].split(",")[0] if ft else None
    if slot is None and kind is None:
        return ""
    out = kind or "filament"
    if colour:
        out += f" {colour}"
    if slot:
        out += f", slot {slot}"
    return out


# --------------------------------------------------------------------------
# Printer editor
# --------------------------------------------------------------------------

def _fill_edit(wm, slug, as_new):
    from . import props
    e = wm.gcg_printer
    p = printers.get(slug)
    e.slug = "" if as_new else slug
    e.is_new = as_new
    e.label = ("My " + p["label"]) if as_new else p["label"]
    e.vendor = "My Printers" if as_new else p.get("vendor", "My Printers")
    e.bed_x, e.bed_y = float(p["bed"][0]), float(p["bed"][1])
    e.height = float(p["height"])
    e.nozzle = float(p.get("nozzle") or _g(bpy.context).nozzle_diameter or 0.4)
    fw = p.get("firmware", "marlin")
    e.firmware = fw if fw in dict(printers.FIRMWARES) else "marlin"
    e.model_id = p.get("model_id") or ""
    ex = p.get("exclude") or []
    e.use_exclude = bool(ex)
    if ex:
        e.ex_x0, e.ex_x1 = min(q[0] for q in ex), max(q[0] for q in ex)
        e.ex_y0, e.ex_y1 = min(q[1] for q in ex), max(q[1] for q in ex)
    e.pause_gcode = p.get("pause_gcode") or ""
    e.shape = "ROUND" if printers.bed_shape(p) == "round" else "RECT"
    e.origin = printers.origin_mode(p).upper()
    e.origin_x, e.origin_y = printers.origin_offset(p)
    e.prime = p.get("prime") or "auto"
    lv = p.get("leveling")
    e.leveling = "FIRMWARE" if lv is None else ("NONE" if not lv.strip() else "CUSTOM")
    e.leveling_cmd = lv.strip() if lv else (printers.leveling_command(slug) or "G29")
    e.progress = printers.uses_progress(slug)
    e.heaters.clear()
    for h in p.get("heaters") or []:
        d = e.heaters.add()
        d.key = h.get("key", "heater")
        d.label = h.get("label", d.key)
        d.set_cmd = h.get("set", "")
        d.wait_cmd = h.get("wait", "")
    e["imported_from"] = p.get("imported_from") or ""
    e.start_source = p.get("start_source") or ""
    t = p.get("temps_in_start") or {}
    e.temp_nozzle = float(t.get("nozzle") or 0.0)
    e.temp_bed = float(t.get("bed") or 0.0)
    base = e.label
    for which in ("start", "end"):
        txt = p.get(which + "_gcode")
        name = f"GCG {which.title()} - {base}"
        if txt:
            tb = bpy.data.texts.get(name) or bpy.data.texts.new(name)
            tb.clear()
            tb.write(txt)
            setattr(e, which + "_text", tb)
        else:
            setattr(e, which + "_text", None)
    _fill_tools(e, slug, as_new)
    e["pending"] = False


def _fill_tools(e, slug, as_new):
    """The editor's nozzle fields from the printer's tool setup."""
    import json
    st = printers.tool_setup(slug)
    e.tools_kind = st["kind"]
    e.tools_source = st.get("source") or "generic"
    e.tools_style = st.get("style") or "tcode"
    e.tools_profile = st.get("profile") or ""
    e.filament_changer = bool(st.get("filament_changer"))
    e.idle = st.get("idle", "parked")
    e.idle_lift = float(st.get("idle_lift", 0.0))
    e.switch_time = float(st.get("switch_time", 10.0))
    e.change_time = float(st.get("change_time", 60.0))
    e.apply_offsets = bool(st.get("apply_offsets"))
    px, py = (st.get("purge_xy") or [5.0, 5.0])[:2]
    e.purge_x, e.purge_y = float(px), float(py)
    e.standby_delta = float(st.get("standby_delta", 0.0))
    e.tools.clear()
    for i in range(st["count"]):
        d = e.tools.add()
        d.name = st["names"][i]
        d.offset_x, d.offset_y = st["offsets"][i]
        a = st["areas"][i]
        d.reach_from, d.reach_to = (a if a else (0.0, 0.0))
    name = f"GCG Change - {e.label}"
    own = st.get("change_gcode") if st.get("source") in ("sliced", "user") else None
    if own:
        tb = bpy.data.texts.get(name) or bpy.data.texts.new(name)
        tb.clear()
        tb.write(own)
        e.change_text = tb
    else:
        e.change_text = None
    e["tools_config"] = json.dumps(st.get("config") or {}) if st.get("source") == "sliced" else ""
    sliced = st.get("source") == "sliced"
    e["tools_start"] = (st.get("start_gcode") or "") if sliced else ""
    e["tools_end"] = (st.get("end_gcode") or "") if sliced else ""


def _tools_fields(e):
    """The editor's nozzle fields as the printer's 'tools' field."""
    import json
    kind = e.tools_kind
    n = 1 if kind in ("single", "filament") else max(len(e.tools), 2)
    names, offs, areas = [], [], []
    for i in range(n):
        d = e.tools[i] if i < len(e.tools) else None
        names.append(d.name if d else f"T{i}")
        offs.append([d.offset_x, d.offset_y] if d else [0.0, 0.0])
        areas.append([d.reach_from, d.reach_to] if d and d.reach_to > d.reach_from else None)
    src = e.tools_source
    out = {"kind": kind, "count": n, "style": e.tools_style, "source": src,
           "profile": e.tools_profile.strip() or None, "names": names, "offsets": offs,
           "areas": areas, "idle": e.idle, "idle_lift": e.idle_lift,
           "switch_time": e.switch_time, "change_time": e.change_time,
           "apply_offsets": e.apply_offsets, "filament_changer": e.filament_changer,
           "purge_xy": [e.purge_x, e.purge_y], "standby_delta": e.standby_delta}
    if e.change_text is not None and e.change_text.as_string().strip():
        out["change_gcode"] = e.change_text.as_string()
        if src not in ("sliced",):
            out["source"] = "user"
    else:
        out["change_gcode"] = None
    if out["source"] == "sliced":
        try:
            out["config"] = json.loads(e.get("tools_config") or "{}")
        except ValueError:
            out["config"] = {}
        out["start_gcode"] = e.get("tools_start") or None
        out["end_gcode"] = e.get("tools_end") or None
    return out


class GCG_OT_printer_tool_add(bpy.types.Operator):
    """Add a nozzle / tool to the printer"""
    bl_idname = "gcg.printer_tool_add"
    bl_label = "Add Nozzle"
    bl_options = {'INTERNAL'}

    def execute(self, context):
        e = context.window_manager.gcg_printer
        d = e.tools.add()
        d.name = f"T{len(e.tools) - 1}"
        if e.tools_kind in ("single", "filament"):
            e.tools_kind = "dual" if len(e.tools) == 2 else "changer"
        elif len(e.tools) > 2:
            e.tools_kind = "changer"
        e["pending"] = True
        bpy.ops.gcg.printer_dialog('INVOKE_DEFAULT')
        return {'FINISHED'}


class GCG_OT_printer_tool_remove(bpy.types.Operator):
    """Remove this nozzle / tool"""
    bl_idname = "gcg.printer_tool_remove"
    bl_label = "Remove Nozzle"
    bl_options = {'INTERNAL'}
    index: IntProperty(default=0)

    def execute(self, context):
        e = context.window_manager.gcg_printer
        if 0 <= self.index < len(e.tools) and len(e.tools) > 1:
            e.tools.remove(self.index)
        if len(e.tools) == 2 and e.tools_kind == "changer":
            e.tools_kind = "dual"
        e["pending"] = True
        bpy.ops.gcg.printer_dialog('INVOKE_DEFAULT')
        return {'FINISHED'}


class GCG_OT_printer_tools_source(bpy.types.Operator):
    """Where the material change G-code comes from"""
    bl_idname = "gcg.printer_tools_source"
    bl_label = "Change G-code Source"
    bl_options = {'INTERNAL'}
    source: EnumProperty(items=[
        ("SLICER", "From the Slicer on this Computer", "Bambu Studio's or PrusaSlicer's own "
                                                       "template for this printer"),
        ("GENERIC", "Generic", "A plain T-command change (any Marlin / Klipper / RRF "
                               "multi-tool printer; not tested on yours)")])

    def execute(self, context):
        from ..core import toolchange
        e = context.window_manager.gcg_printer
        if self.source == "GENERIC":
            e.tools_source, e.tools_style = "generic", "tcode"
            e.change_text = None
        else:
            slug = _g(context).printer_slug if not e.is_new else (e.get("based_on_slug") or "")
            b = toolchange.BUILTIN.get(e.slug or slug) or toolchange.BUILTIN.get(slug) or {}
            prof = e.tools_profile.strip() or b.get("profile") or ""
            style = b.get("style") or ("bambu" if e.firmware == "bambu" else "prusa")
            if not prof:
                self.report({'ERROR'}, "Type the slicer's machine profile name (e.g. 'Bambu Lab "
                                       "H2D 0.4 nozzle') or take it from a sliced file")
                bpy.ops.gcg.printer_dialog('INVOKE_DEFAULT')
                return {'CANCELLED'}
            e.tools_profile = prof
            e.tools_style = style
            e.tools_source = "bambu_studio" if style == "bambu" else "prusa_slicer"
            e.change_text = None
            st, note = toolchange.resolve_templates(
                {**toolchange.DEFAULTS, "kind": e.tools_kind, "count": max(len(e.tools), 1),
                 "source": e.tools_source, "profile": prof, "style": style})
            if not st.get("change_gcode"):
                self.report({'ERROR'}, note)
            else:
                self.report({'INFO'}, f"Change G-code: {note}")
        e["pending"] = True
        bpy.ops.gcg.printer_dialog('INVOKE_DEFAULT')
        return {'FINISHED'}


def _heater_defs(e):
    """The heaters of the printer editor as printer fields. A heater keeps
    its key (profiles give temperatures by key); a new one gets one from
    what it is: 'chamber', 'firecap', else its tool number ('tool1')."""
    import re
    from ..core.importers import _heater_key
    out, used = [], set()
    for d in e.heaters:
        if not (d.label.strip() or d.set_cmd.strip()):
            continue
        key = d.key.strip()
        if not key:
            m = re.search(r"\bT(\d+)", d.set_cmd, re.I)
            key = _heater_key(d.label, int(m.group(1)) if m else 9,
                              chamber="M141" in d.set_cmd.upper())
        base, i = key, 2
        while key in used:
            key = f"{base}_{i}"
            i += 1
        used.add(key)
        out.append({"key": key, "label": d.label.strip() or key, "set": d.set_cmd.strip(),
                    "wait": d.wait_cmd.strip(), "temp": 0})
    return out


class GCG_OT_printer_heater_add(bpy.types.Operator):
    """Add a heater the start G-code heats and the end G-code switches off
    (a heated chamber, a pellet extruder's barrel...). Its temperature is set
    under Filament"""
    bl_idname = "gcg.printer_heater_add"
    bl_label = "Add Heater"
    bl_options = {'INTERNAL'}

    def execute(self, context):
        e = context.window_manager.gcg_printer
        d = e.heaters.add()
        d.key = ""
        d.label = "Chamber"
        d.set_cmd = "M141 S{t}"
        d.wait_cmd = "M191 S{t}"
        e["pending"] = True
        bpy.ops.gcg.printer_dialog('INVOKE_DEFAULT')
        return {'FINISHED'}


class GCG_OT_printer_heater_remove(bpy.types.Operator):
    """Remove this heater from the printer"""
    bl_idname = "gcg.printer_heater_remove"
    bl_label = "Remove Heater"
    bl_options = {'INTERNAL'}
    index: IntProperty(default=0)

    def execute(self, context):
        e = context.window_manager.gcg_printer
        if 0 <= self.index < len(e.heaters):
            e.heaters.remove(self.index)
        e["pending"] = True
        bpy.ops.gcg.printer_dialog('INVOKE_DEFAULT')
        return {'FINISHED'}


class GCG_OT_printer_edit(bpy.types.Operator):
    """Edit this printer: volume, firmware, start/end G-code. A built-in
    printer is saved as your customised version (Reset brings it back)"""
    bl_idname = "gcg.printer_edit"
    bl_label = "Edit Printer"
    new: bpy.props.BoolProperty(default=False, options={'SKIP_SAVE'})

    def invoke(self, context, event):
        wm = context.window_manager
        slug = _g(context).printer_slug
        e = wm.gcg_printer
        keep = e.get("pending") and ((e.is_new and self.new) or (not e.is_new and e.slug == slug))
        if not keep:
            _fill_edit(wm, slug, self.new)
        bpy.ops.gcg.printer_dialog('INVOKE_DEFAULT')
        return {'FINISHED'}

    def execute(self, context):
        return self.invoke(context, None)


class GCG_OT_printer_dialog(bpy.types.Operator):
    """Edit the printer: build volume, nozzle, firmware, no-print corner and start/end G-code"""
    bl_idname = "gcg.printer_dialog"
    bl_label = "Printer"
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=480, confirm_text="Save Printer")

    def draw(self, context):
        e = context.window_manager.gcg_printer
        lay = self.layout
        lay.label(text="New printer" if e.is_new else f"Customise '{e.label}'",
                  icon='ADD' if e.is_new else 'PREFERENCES')
        col = lay.column(align=True)
        col.prop(e, "label")
        col.prop(e, "vendor")
        col.prop(e, "firmware")
        row = lay.row(align=True)
        row.prop(e, "shape", expand=True)
        lay.label(text="Build volume (mm)" + (": X and Y are the circle's size (diameter)"
                                              if e.shape == "ROUND" else ""))
        row = lay.row(align=True)
        row.prop(e, "bed_x")
        row.prop(e, "bed_y")
        row.prop(e, "height")
        row = lay.row(align=True)
        row.prop(e, "origin", text="X0 Y0 at")
        if e.origin == "CUSTOM":
            row = lay.row(align=True)
            row.label(text="from the front-left:")
            row.prop(e, "origin_x", text="X")
            row.prop(e, "origin_y", text="Y")
        row = lay.row(align=True)
        row.prop(e, "nozzle")
        if e.firmware == "bambu":
            row.prop(e, "model_id", text="Model ID")
        box = lay.box()
        box.label(text="Generic start (used when no start G-code is set)", icon='SETTINGS')
        row = box.row(align=True)
        row.prop(e, "leveling", text="Leveling")
        if e.leveling == "CUSTOM":
            row.prop(e, "leveling_cmd", text="")
        row = box.row(align=True)
        row.prop(e, "prime")
        row.prop(e, "progress")
        box = lay.box()
        row = box.row()
        row.label(text="Extra heaters (chamber, pellet barrel...)", icon='LIGHT_SUN')
        row.operator("gcg.printer_heater_add", text="", icon='ADD')
        for i, d in enumerate(e.heaters):
            r = box.row(align=True)
            r.prop(d, "label", text="")
            r.prop(d, "set_cmd", text="")
            r.prop(d, "wait_cmd", text="")
            r.operator("gcg.printer_heater_remove", text="", icon='X').index = i
        if len(e.heaters):
            box.label(text="Commands: {t} is the temperature (Set: M104 T5 S{t}, Wait: M109 T5 S{t})")
        lay.prop(e, "use_exclude")
        if e.use_exclude:
            row = lay.row(align=True)
            row.prop(e, "ex_x0")
            row.prop(e, "ex_x1")
            row = lay.row(align=True)
            row.prop(e, "ex_y0")
            row.prop(e, "ex_y1")
        _draw_tools(lay, e)
        box = lay.box()
        box.label(text="Start / end G-code", icon='TEXT')
        verified = e.start_text is not None and e.end_text is not None
        if e.start_source == "sliced":
            box.label(text=f"Taken from a sliced file; its temperatures "
                           f"({e.temp_nozzle:.0f}/{e.temp_bed:.0f} °C) follow your filament",
                      icon='CHECKMARK')
        elif verified:
            box.label(text="Your own G-code (placeholders like {nozzle_temp} are filled in)",
                      icon='CHECKMARK')
        else:
            r = box.row()
            r.alert = True
            r.label(text="None: a GENERIC template would be used (not tested on this printer)",
                    icon='ERROR')
        r = box.row(align=True)
        r.operator("gcg.printer_take_gcode", icon='IMPORT')
        r = box.row(align=True)
        r.prop(e, "start_text", text="Start")
        r.operator("gcg.printer_open_text", text="", icon='WINDOW').which = "START"
        r = box.row(align=True)
        r.prop(e, "end_text", text="End")
        r.operator("gcg.printer_open_text", text="", icon='WINDOW').which = "END"
        box.label(text="Placeholders: {heat_up} {heaters_off} {nozzle_temp_first} "
                       "{bed_temp_first} {chamber_temp} {max_z} ...")
        lay.prop(e, "pause_gcode")

    def execute(self, context):
        wm = context.window_manager
        e = wm.gcg_printer
        from . import props
        bridge._SETUP.clear()
        slug = e.slug if (e.slug and not e.is_new) else printers.new_slug(e.label)
        fields = {
            "label": e.label.strip() or "My Printer", "vendor": e.vendor.strip() or "My Printers",
            "bed": [e.bed_x, e.bed_y], "height": e.height, "firmware": e.firmware,
            "nozzle": e.nozzle, "model_id": e.model_id.strip() or None,
            "exclude": ([[e.ex_x0, e.ex_y0], [e.ex_x1, e.ex_y0], [e.ex_x1, e.ex_y1], [e.ex_x0, e.ex_y1]]
                        if e.use_exclude else []),
            "start_gcode": e.start_text.as_string() if e.start_text else None,
            "end_gcode": e.end_text.as_string() if e.end_text else None,
            "pause_gcode": e.pause_gcode.strip() or None,
            "start_source": e.start_source or ("user" if e.start_text else None),
            "temps_in_start": ({"nozzle": e.temp_nozzle, "bed": e.temp_bed}
                               if e.start_source == "sliced" else None),
            "shape": "round" if e.shape == "ROUND" else "rect",
            "origin": ("center" if e.origin == "CENTER" else
                       [e.origin_x, e.origin_y] if e.origin == "CUSTOM" else "corner"),
            "prime": e.prime,
            "leveling": (None if e.leveling == "FIRMWARE" else
                         "" if e.leveling == "NONE" else e.leveling_cmd.strip()),
            "progress": e.progress,
            "heaters": _heater_defs(e),
            "imported_from": e.get("imported_from") or None,
            "tools": _tools_fields(e),
        }
        if e.is_new:
            fields["based_on"] = _g(context).printer_slug
        try:
            printers.put_user(slug, fields)
        except Exception as ex:
            self.report({'ERROR'}, f"Could not save the printer: {ex}")
            return {'CANCELLED'}
        e["pending"] = False
        props.refresh_printer_items()
        _g(context).printer_slug = slug
        props.apply_printer(_g(context), slug)
        draw.invalidate()
        self.report({'INFO'}, f"Saved printer '{fields['label']}'")
        return {'FINISHED'}


def _draw_tools(lay, e):
    """The printer editor's box: nozzles and how materials change."""
    from ..core import toolchange
    box = lay.box()
    box.label(text="Nozzles & material changes", icon='MATERIAL')
    box.row().prop(e, "tools_kind", expand=True)
    kind = e.tools_kind
    if kind in ("dual", "changer"):
        r = box.row()
        r.label(text="Nozzle")
        r.label(text="Offset X / Y (mm)")
        r.label(text="Reaches X from / to")
        for i, d in enumerate(e.tools):
            r = box.row(align=True)
            r.prop(d, "name", text="")
            r.prop(d, "offset_x", text="")
            r.prop(d, "offset_y", text="")
            r.prop(d, "reach_from", text="")
            r.prop(d, "reach_to", text="")
            r.operator("gcg.printer_tool_remove", text="", icon='X').index = i
        r = box.row(align=True)
        r.operator("gcg.printer_tool_add", icon='ADD')
        r.prop(e, "apply_offsets")
        box.prop(e, "filament_changer")
        r = box.row(align=True)
        r.prop(e, "idle", text="Idle")
        if e.idle == "lifted":
            r.prop(e, "idle_lift")
        box.label(text="Reach both 0 = the whole bed. The firmware usually applies the offsets.",
                  icon='INFO')
    if kind != "single":
        r = box.row(align=True)
        if kind != "filament" or e.filament_changer:
            r.prop(e, "change_time")
        if kind in ("dual", "changer"):
            r.prop(e, "switch_time")
        # where the change G-code comes from
        src = e.tools_source
        if e.change_text is not None and e.change_text.as_string().strip():
            how = ("taken from a sliced file" if src == "sliced" else "your own template")
            box.label(text=f"Change G-code: {how}", icon='CHECKMARK')
        elif src in ("bambu_studio", "prusa_slicer"):
            app = "Bambu Studio" if src == "bambu_studio" else "PrusaSlicer"
            found = (toolchange.bambu_profiles_dir() if src == "bambu_studio"
                     else toolchange.prusa_ini())
            r = box.row()
            r.alert = not found
            r.label(text=(f"Change G-code: {app}'s profile" if found else
                          f"{app} not found on this computer: take the G-code from a "
                          f"sliced file"), icon='CHECKMARK' if found else 'ERROR')
            box.prop(e, "tools_profile")
            if found:
                box.label(text=f"Several materials: start and end from {app}'s profile too",
                          icon='INFO')
        else:
            box.label(text="Change G-code: generic T-command (not tested on this printer)",
                      icon='INFO')
            if kind == "filament":
                r = box.row(align=True)
                r.prop(e, "purge_x")
                r.prop(e, "purge_y")
            else:
                box.prop(e, "standby_delta")
        r = box.row(align=True)
        r.operator("gcg.printer_tools_source", text="From the Slicer", icon='IMPORT').source = "SLICER"
        r.operator("gcg.printer_tools_source", text="Generic", icon='LOOP_BACK').source = "GENERIC"
        r = box.row(align=True)
        r.prop(e, "change_text", text="Own")
        r.operator("gcg.printer_open_text", text="", icon='WINDOW').which = "CHANGE"
        box.label(text="'Take from a Sliced File' below also takes the change G-code of a "
                       "multi-material file", icon='INFO')


class GCG_OT_printer_take_gcode(bpy.types.Operator):
    """Take the start and end G-code from a file sliced for this printer
    (.gcode or a BambuStudio .gcode.3mf): the machine's real sequence"""
    bl_idname = "gcg.printer_take_gcode"
    bl_label = "Take from a Sliced File..."
    filepath: StringProperty(subtype='FILE_PATH')
    filter_glob: StringProperty(default="*.3mf;*.gcode", options={'HIDDEN'})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        e = context.window_manager.gcg_printer
        try:
            lines = _read_reference_lines(self.filepath)
            got = printers.extract_start_end(lines)
        except Exception as ex:
            self.report({'ERROR'}, f"Could not read the start/end G-code: {ex}")
            bpy.ops.gcg.printer_dialog('INVOKE_DEFAULT')
            return {'CANCELLED'}
        base = e.label or "printer"
        for which in ("start", "end"):
            name = f"GCG {which.title()} - {base}"
            tb = bpy.data.texts.get(name) or bpy.data.texts.new(name)
            tb.clear()
            tb.write("\n".join(got[which]) + "\n")
            setattr(e, which + "_text", tb)
        e.start_source = "sliced"
        e.temp_nozzle = float(got["nozzle"] or 0.0)
        e.temp_bed = float(got["bed"] or 0.0)
        if got.get("bambu"):
            e.firmware = "bambu"
        msg = f"Start: {len(got['start'])} lines, end: {len(got['end'])} lines"
        try:
            tc = _take_tools(e, self.filepath, lines)
            if tc:
                msg += "; " + tc
        except Exception as ex:          # the start/end are still taken
            msg += f"; material change not read: {ex}"
        e["pending"] = True
        self.report({'INFO'}, msg)
        bpy.ops.gcg.printer_dialog('INVOKE_DEFAULT')
        return {'FINISHED'}


def _take_tools(e, path, lines):
    """Nozzles, templates and their variables from a sliced file into the
    printer editor. Returns what was found (text) or ''."""
    import json
    from ..core import toolchange
    proj = None
    if path.lower().endswith(".3mf"):
        try:
            with zipfile.ZipFile(path) as z:
                if "Metadata/project_settings.config" in z.namelist():
                    proj = json.loads(z.read("Metadata/project_settings.config"))
        except Exception:
            proj = None
    got = toolchange.extract_from_file(lines, proj)
    if not got.get("change_gcode"):
        return ""
    e.tools_source = "sliced"
    e.tools_style = got.get("style") or e.tools_style
    kind = got.get("kind")
    if kind:
        e.tools_kind = kind
    n = int(got.get("count") or (1 if kind in ("single", "filament", None) else 2))
    if kind in ("dual", "changer"):
        while len(e.tools) < n:
            d = e.tools.add()
            d.name = f"T{len(e.tools) - 1}"
        while len(e.tools) > n:
            e.tools.remove(len(e.tools) - 1)
        for i, a in enumerate(got.get("areas") or []):
            if a and i < len(e.tools):
                e.tools[i].reach_from, e.tools[i].reach_to = a
        e.filament_changer = e.tools_style == "bambu"
    for k in ("switch_time", "change_time", "idle_lift"):
        if k in got:
            setattr(e, k, float(got[k]))
    if got.get("idle"):
        e.idle = got["idle"]
    name = f"GCG Change - {e.label or 'printer'}"
    tb = bpy.data.texts.get(name) or bpy.data.texts.new(name)
    tb.clear()
    tb.write(got["change_gcode"])
    e.change_text = tb
    e["tools_config"] = json.dumps(got.get("config") or {}, default=str)
    e["tools_start"] = got.get("start_gcode") or ""
    e["tools_end"] = got.get("end_gcode") or ""
    return f"material change: {', '.join(got['found'])}"


class GCG_OT_printer_open_text(bpy.types.Operator):
    """Open this G-code in its own window to edit it, then come back with
    the Edit Printer button (your edits are kept)"""
    bl_idname = "gcg.printer_open_text"
    bl_label = "Edit G-code in a Window"
    which: EnumProperty(items=[("START", "Start", ""), ("END", "End", ""), ("CHANGE", "Change", "")])

    def execute(self, context):
        e = context.window_manager.gcg_printer
        if self.which == "CHANGE":
            from ..core import toolchange
            tb = e.change_text
            if tb is None:
                tb = bpy.data.texts.get(f"GCG Change - {e.label or 'printer'}") or \
                    bpy.data.texts.new(f"GCG Change - {e.label or 'printer'}")
                if not tb.as_string().strip():
                    st, _ = toolchange.resolve_templates(
                        printers.tool_setup(_g(context).printer_slug))
                    tb.write(st.get("change_gcode") or toolchange.GENERIC_TOOLCHANGE)
                e.change_text = tb
                if e.tools_source not in ("sliced",):
                    e.tools_source = "user"
            e["pending"] = True
            open_text_window(context, tb)
            return {'FINISHED'}
        attr = "start_text" if self.which == "START" else "end_text"
        tb = getattr(e, attr)
        if tb is None:
            name = f"GCG {self.which.title()} - {e.label or 'printer'}"
            tb = bpy.data.texts.get(name) or bpy.data.texts.new(name)
            if not tb.as_string().strip():
                s = bridge.settings(context.scene)
                slug = _g(context).printer_slug
                gen = (printers.start_gcode(slug, s) if self.which == "START"
                       else printers.end_gcode(slug, s, 100.0))
                tb.write("\n".join(gen) + "\n")
            setattr(e, attr, tb)
            if e.start_source != "sliced":
                e.start_source = "user"
        e["pending"] = True
        open_text_window(context, tb)
        return {'FINISHED'}


def open_text_window(context, tb):
    """Show a text block in a Text Editor: an existing one, or a new window."""
    for area in context.screen.areas:
        if area.type == 'TEXT_EDITOR':
            area.spaces.active.text = tb
            return
    before = set(context.window_manager.windows[:])
    try:
        bpy.ops.wm.window_new()
    except RuntimeError:
        return
    new = [w for w in context.window_manager.windows if w not in before]
    win = new[0] if new else context.window_manager.windows[-1]
    area = max(win.screen.areas, key=lambda a: a.width * a.height)
    area.type = 'TEXT_EDITOR'
    area.spaces.active.text = tb


class GCG_OT_printer_remove(bpy.types.Operator):
    """Delete your printer, or reset a customised built-in printer"""
    bl_idname = "gcg.printer_remove"
    bl_label = "Delete / Reset Printer"

    @classmethod
    def poll(cls, context):
        return printers.get(_g(context).printer_slug).get("user", False)

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        from . import props
        g = _g(context)
        slug = g.printer_slug
        builtin = printers.get(slug).get("builtin")
        printers.remove_user(slug)
        props.refresh_printer_items()
        if not builtin:
            g.printer_slug = "bambu_p1s"
        props.apply_printer(g, g.printer_slug)
        draw.invalidate()
        self.report({'INFO'}, "Printer reset to its default" if builtin else "Printer deleted")
        return {'FINISHED'}


class GCG_OT_load_reference(bpy.types.Operator):
    """Pick a sliced reference (BambuStudio .gcode.3mf or a slicer .gcode):
    the printer, bed and nozzle are read from it"""
    bl_idname = "gcg.load_reference"
    bl_label = "Load Reference"
    filepath: StringProperty(subtype='FILE_PATH')
    filter_glob: StringProperty(default="*.3mf;*.gcode", options={'HIDDEN'})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        g = _g(context)
        try:
            inspect_reference(g, self.filepath)
        except Exception as e:
            self.report({'ERROR'}, f"Could not read the reference: {e}")
            return {'CANCELLED'}
        g.reference_path = self.filepath
        g.export_mode = "REFERENCE"
        self.report({'INFO'}, f"Reference: {g.reference_info}")
        return {'FINISHED'}


class GCG_OT_edit_gcode(bpy.types.Operator):
    """Write the printer's start/end G-code into a text block you can edit;
    the export then uses your text"""
    bl_idname = "gcg.edit_gcode"
    bl_label = "Edit Start/End G-code"
    which: EnumProperty(items=[("START", "Start", ""), ("END", "End", "")])

    def execute(self, context):
        g = _g(context)
        s = bridge.settings(context.scene)
        p = printers.get(g.printer_slug)
        name = f"GCG {self.which.title()} - {p['label']}"
        txt = bpy.data.texts.get(name) or bpy.data.texts.new(name)
        txt.clear()
        if self.which == "START":
            txt.write("\n".join(printers.start_gcode(g.printer_slug, s)) + "\n")
            g.start_text = txt
        else:
            txt.write("\n".join(printers.end_gcode(g.printer_slug, s, 100.0)) + "\n")
            g.end_text = txt
        for area in context.screen.areas:
            if area.type == 'TEXT_EDITOR':
                area.spaces[0].text = txt
                break
        self.report({'INFO'}, f"'{name}' created: open it in a Text Editor to change it")
        return {'FINISHED'}


# --------------------------------------------------------------------------
# Import from other slicers, print profiles
# --------------------------------------------------------------------------

def import_files(context, paths):
    """Import slicer files: the printer (a known one, one of yours, or a new
    one) and the print profile. Returns (printer slug, profile id, messages)."""
    from ..core import importers, profiles
    from . import props
    g = _g(context)
    msgs, last_slug, last_pid = [], None, None
    for path in paths:
        name = os.path.basename(path)
        try:
            res = importers.load(path)
        except Exception as ex:
            msgs.append(('ERROR', f"{name}: {ex}"))
            continue
        slug, fields = importers.resolve_printer(res)
        if fields is not None:
            slug = printers.new_slug(fields["label"])
            printers.put_user(slug, fields)
            msgs.append(('INFO', f"{name}: new printer '{fields['label']}'"))
        elif slug is not None:
            msgs.append(('INFO', f"{name}: printer '{printers.get(slug)['label']}'"))
        else:
            slug = g.printer_slug
            msgs.append(('WARNING', f"{name}: no machine in the file, the settings go to "
                                    f"'{printers.get(slug)['label']}'"))
        prof = res.get("profile") or {}
        if prof.get("settings"):
            pid = profiles.new_id(prof.get("name") or name)
            profiles.put(pid, dict(prof, printers=[slug]))
            last_pid = pid
        else:
            msgs.append(('WARNING', f"{name}: no print settings in it"))
        for n in res.get("notes") or []:
            msgs.append(('INFO', f"{name}: {n}"))
        last_slug = slug
    if last_slug:
        props.refresh_printer_items()
        g.printer_slug = last_slug
        props.apply_printer(g, last_slug)
        if last_pid:
            props.apply_profile(g, last_pid)
        draw.invalidate()
    return last_slug, last_pid, msgs


class GCG_OT_import_profile(bpy.types.Operator):
    """Read printers and print settings from other slicers: Simplify3D (.fff or its G-code), PrusaSlicer / SuperSlicer (.ini), OrcaSlicer / BambuStudio (.json, .gcode.3mf), Cura (.def.json, .curaprofile) or any sliced G-code. Pick several files at once to import a whole set"""
    bl_idname = "gcg.import_profile"
    bl_label = "Import from a Slicer..."
    filepath: StringProperty(subtype='FILE_PATH')
    directory: StringProperty(subtype='DIR_PATH')
    files: bpy.props.CollectionProperty(type=bpy.types.OperatorFileListElement)
    filter_glob: StringProperty(default="*.fff;*.ini;*.json;*.gcode;*.3mf;*.curaprofile;*.cfg",
                                options={'HIDDEN'})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        paths = [os.path.join(self.directory, f.name) for f in self.files if f.name] \
            or [self.filepath]
        slug, pid, msgs = import_files(context, paths)
        errors = [t for lv, t in msgs if lv == 'ERROR']
        for lv, t in msgs[:12]:
            self.report({lv if lv != 'ERROR' else 'WARNING'}, t)
        if slug is None:
            self.report({'ERROR'}, errors[0] if errors else "Nothing could be imported")
            return {'CANCELLED'}
        txt = bpy.data.texts.get("GCG Import Log") or bpy.data.texts.new("GCG Import Log")
        txt.clear()
        txt.write("\n".join(f"[{lv}] {t}" for lv, t in msgs) + "\n")
        self.report({'INFO'}, f"Imported {len(paths) - len(errors)} of {len(paths)} file(s): "
                              "see the text block 'GCG Import Log'")
        return {'FINISHED'}


def current_settings(g):
    """The scene's settings a profile keeps (not the design: no mode)."""
    from ..core import profiles
    out = {}
    for k in profiles.KEYS:
        if k == "mode":
            continue
        v = getattr(g, k)
        out[k] = round(v, 5) if isinstance(v, float) else v
    return out


class GCG_OT_profile_save(bpy.types.Operator):
    """Save the current settings (layer height, widths, speeds, temperatures, flow, retraction, heaters) as a print profile of this printer. A profile of yours with the same name is replaced"""
    bl_idname = "gcg.profile_save"
    bl_label = "Save Profile"
    name: StringProperty(name="Name", default="My Profile")

    def invoke(self, context, event):
        from ..core import profiles
        pr = profiles.get(_g(context).profile_id)
        if pr is not None:
            self.name = pr["name"] if pr.get("user") else pr["name"] + " (mine)"
        return context.window_manager.invoke_props_dialog(self, width=360)

    def execute(self, context):
        from ..core import profiles
        from . import props
        g = _g(context)
        name = self.name.strip() or "My Profile"
        pid = next((k for k, pr in profiles.for_printer(g.printer_slug)
                    if pr.get("user") and pr["name"] == name), None) or profiles.new_id(name)
        try:
            profiles.put(pid, {"name": name, "printers": [g.printer_slug],
                               "settings": current_settings(g),
                               "heaters": {h.key: h.temp for h in g.heaters},
                               "source": "saved in GCODE_GEN"})
        except Exception as ex:
            self.report({'ERROR'}, f"Could not save the profile: {ex}")
            return {'CANCELLED'}
        g.profile_id = pid
        props.profile_items(g, context)
        self.report({'INFO'}, f"Saved profile '{name}'")
        return {'FINISHED'}


class GCG_OT_profile_remove(bpy.types.Operator):
    """Delete this print profile of yours (built-in profiles stay)"""
    bl_idname = "gcg.profile_remove"
    bl_label = "Delete Profile"

    @classmethod
    def poll(cls, context):
        from ..core import profiles
        pr = profiles.get(_g(context).profile_id)
        return bool(pr and pr.get("user"))

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        from ..core import profiles
        g = _g(context)
        profiles.remove(g.profile_id)
        g.profile_id = ""
        self.report({'INFO'}, "Profile deleted")
        return {'FINISHED'}


# --------------------------------------------------------------------------
# Export
# --------------------------------------------------------------------------

def export_folder(g):
    """The folder exports go to, or None until one is picked (0.23: never
    the .blend's folder or home by default)."""
    raw = g.output_dir.strip()
    if not raw or raw == "//":
        return None
    if raw.startswith("//") and not bpy.data.filepath:
        return None                     # relative to an unsaved file: nowhere
    return bpy.path.abspath(raw)


def export_ext(g):
    """The ending Export writes for the current export mode (0.25)."""
    if g.export_mode == "GEOMETRY":
        return ".gcode"
    multi = len(bridge.material_list(g) or []) > 1
    if g.export_mode == "REFERENCE":
        ref = (g.reference_path or "").lower()
        if ref.endswith(".3mf"):
            return ".gcode.3mf" if (not multi or printers.is_bambu(g.printer_slug)) else ".gcode"
        return ".gcode" if multi else "_merged.gcode"
    if printers.is_bambu(g.printer_slug) and g.gcode_3mf:
        return ".gcode.3mf"
    return ".gcode"


def planned_path(context, ext=None):
    """Where Export will write (None: no folder yet). Nothing is created."""
    g = _g(context)
    d = export_folder(g)
    if d is None:
        return None
    name = g.file_name.strip() or (g.source.name if g.source else "toolpath")
    return os.path.join(d, bpy.path.clean_name(name) + (ext or export_ext(g)))


def output_path(context, ext):
    g = _g(context)
    d = export_folder(g)
    if d is None:
        raise RuntimeError("Pick the export folder first (6 Export > Folder)")
    os.makedirs(d, exist_ok=True)
    name = g.file_name.strip() or (g.source.name if g.source else "toolpath")
    name = bpy.path.clean_name(name)
    return os.path.join(d, name + ext)


def _generic_start(g):
    """Standalone with no verified start G-code for this printer."""
    return (g.export_mode == "STANDALONE" and not g.start_text
            and not printers.gcode_status(g.printer_slug)["verified"])


class GCG_OT_export(bpy.types.Operator):
    """Write the print file to the folder below, in the chosen export mode. Refused when the path leaves the build volume (see Allow Outside Volume)"""
    bl_idname = "gcg.export"
    bl_label = "Export"

    @classmethod
    def poll(cls, context):
        if export_folder(_g(context)) is None:
            cls.poll_message_set("Pick the export folder first")
            return False
        return state.RESULT is not None or bridge.toolpath_object(context.scene, create=False) is not None

    def invoke(self, context, event):
        g = _g(context)
        tgt = planned_path(context)
        exists = bool(tgt) and os.path.exists(tgt)
        generic = _generic_start(g)
        if exists or generic:
            # 0.25: never overwrite a file silently; rename it here or confirm
            # (and, as before, honest about a generic start G-code)
            return context.window_manager.invoke_props_dialog(
                self, width=480, title="File exists" if exists else "Generic start G-code",
                confirm_text="Export")
        return self.execute(context)

    def draw(self, context):
        g = _g(context)
        lay = self.layout
        tgt = planned_path(context)
        if tgt:
            col = lay.column(align=True)
            exists = os.path.exists(tgt)
            r = col.row()
            r.alert = exists
            r.label(text=(f"{os.path.basename(tgt)} already exists in this folder" if exists
                          else f"New file: {os.path.basename(tgt)}"),
                    icon='ERROR' if exists else 'CHECKMARK')
            col.prop(g, "file_name", text="File Name")
            col.label(text="Export overwrites it." if exists else "", icon='BLANK1')
        if not _generic_start(g):
            return
        p = printers.get(g.printer_slug)
        st = printers.gcode_status(g.printer_slug)
        lay.separator()
        col = lay.column(align=True)
        r = col.row()
        r.alert = True
        r.label(text=f"No verified start/end G-code for {p['label']}.", icon='ERROR')
        for line in _wrap(st["text"], 70):
            col.label(text=line)
        col.separator()
        col.label(text="Safer, either:")
        col.label(text="  - Export mode 'Reference File' with a file sliced for this printer", icon='LINKED')
        col.label(text="  - Printer > Edit > 'Take from a Sliced File' (once, then it is verified)",
                  icon='PREFERENCES')

    def execute(self, context):
        sc = context.scene
        g = sc.gcg
        if state.RESULT is None and not bridge.restore_from_object(sc):
            self.report({'ERROR'}, "Slice first")
            return {'CANCELLED'}
        fin = bridge.refresh_final(sc)
        if fin is None or len(fin.pos) < 2:
            self.report({'ERROR'}, "The toolpath is empty")
            return {'CANCELLED'}
        probs = state.PROBLEMS or []
        if probs and not g.allow_outside and g.export_mode != "GEOMETRY":
            for p in probs:
                self.report({'ERROR'}, "Outside the print volume: " + p)
            return {'CANCELLED'}
        s = bridge.settings(sc)
        slug = g.printer_slug
        mats = s.get("materials") or []
        multi = len(mats) > 1
        if multi and g.export_mode != "GEOMETRY":
            ms = state.MATERIAL_STATS or {}
            for prob in ms.get("setup_problems") or []:
                self.report({'ERROR'}, prob)
                return {'CANCELLED'}
        try:
            if multi and g.export_mode == "REFERENCE":
                path, msg = self._multi_reference(context, fin, s, slug)
                if path is None:
                    return {'CANCELLED'}
            elif g.export_mode == "GEOMETRY":
                path = output_path(context, ".gcode")
                with open(path, "w", newline="\n") as f:
                    f.write(gcode.write_geometry(fin, s))
                msg = f"Geometry for the merger: {path}"
            elif g.export_mode == "REFERENCE":
                ref = bpy.path.abspath(g.reference_path)
                if not ref or not os.path.exists(ref):
                    self.report({'ERROR'}, "Pick a reference file first")
                    return {'CANCELLED'}
                ext = ".gcode.3mf" if ref.lower().endswith(".3mf") else "_merged.gcode"
                path = output_path(context, ext)
                overrides = {}
                if s.get("pause_gcode"):
                    overrides["pause_gcode"] = s["pause_gcode"]
                path, report, log = gcode.merge_reference(fin, s, ref, path, overrides)
                est = report.get("estimates") or {}
                state.LAST_EXPORT = {"path": path, "log": log, "report": report}
                msg = (f"Merged with {os.path.basename(ref)}: {path}  "
                       f"({est.get('print_time_text', '?')}, {est.get('total_grams', 0):.1f} g)")
                for w in report.get("warnings", [])[:4]:
                    self.report({'WARNING'}, w)
            else:
                if multi:
                    s["material_setup"] = bridge.material_setup(g)[0]
                text, info = gcode.emit_standalone(fin, s, slug)
                if multi:
                    self._multi_report(context, info)
                if printers.is_bambu(slug) and g.gcode_3mf:
                    path = output_path(context, ".gcode.3mf")
                    threemf.write_gcode_3mf(path, text, slug, s, info, fin.pos, fin.printing(),
                                            g.source.name if g.source else "toolpath")
                else:
                    path = output_path(context, ".gcode")
                    with open(path, "w", newline="\n") as f:
                        f.write(text)
                for w in info.get("warnings", [])[:4]:
                    self.report({'WARNING'}, w)
                state.LAST_EXPORT = {"path": path, "info": info}
                msg = (f"Exported {path}  ({gcode.format_duration(info['time_s'])}, "
                       f"{info['filament_g']:.1f} g)")
        except Exception as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        if multi and g.export_mode == "GEOMETRY":
            self.report({'WARNING'}, "The geometry file carries no materials: use Standalone or "
                                     "Reference File for a multi-material print")
        g.last_export = path
        self.report({'INFO'}, msg)
        if g.report_on_export:
            # 0.22: the print report next to the file
            try:
                from . import reporting
                state.LAST_EXPORT["report"] = reporting.write(context, path)
            except Exception as e:
                self.report({'WARNING'}, f"Print report not written: {e}")
        return {'FINISHED'}

    def _multi_report(self, context, info):
        mi = info.get("materials") or {}
        for w in info.get("warnings", [])[:4]:
            self.report({'WARNING'}, w)
        g = _g(context)
        if g.mode in ("WIRE_RINGS", "WIRE_LATTICE", "CURVE"):
            from ..core import materials, wireframe
            setup = bridge.material_setup(g)[0]
            if setup["count"] > 1 and setup.get("idle") != "parked":
                s = bridge.settings(context.scene)
                prof, _ = wireframe.parse_profile(s.get("nozzle_profile") or [])
                hits, first, pts = materials.idle_collisions(info["toolpath"], s["materials"],
                                                             setup, prof)
                state.IDLE_CHECK = {"hits": hits, "first": first, "points": pts,
                                    "idle": setup.get("idle"), "count": setup["count"]}
                if hits:
                    self.report({'WARNING'}, f"{hits} spot(s) where an idle nozzle hits the print "
                                             "(see Materials)")
        self.report({'INFO'}, f"{mi.get('changes', 0)} material change(s), "
                              f"+{gcode.format_duration(mi.get('time_s', 0))}, "
                              f"{mi.get('purge_g', 0):.1f} g purged")

    def _multi_reference(self, context, fin, s, slug):
        """Reference File with several materials: the reference's own start,
        end and material change (its templates and settings) on the whole
        path, written by GCODE GEN (the merger takes one material)."""
        import json
        from ..core import toolchange
        g = _g(context)
        ref = bpy.path.abspath(g.reference_path)
        if not ref or not os.path.exists(ref):
            self.report({'ERROR'}, "Pick a reference file first")
            return None, None
        lines = _read_reference_lines(ref)
        proj = None
        if ref.lower().endswith(".3mf"):
            with zipfile.ZipFile(ref) as z:
                if "Metadata/project_settings.config" in z.namelist():
                    proj = json.loads(z.read("Metadata/project_settings.config"))
        got = toolchange.extract_from_file(lines, proj)
        setup = dict(bridge.material_setup(g)[0])
        if got.get("change_gcode"):
            setup.update({k: v for k, v in got.items() if k not in ("found",) and v is not None})
            setup["source"] = "sliced"
            setup = toolchange.setup_for({"tools": setup}, None)
        else:
            self.report({'WARNING'}, "The reference holds no material change: the printer's own "
                                     "is used")
        s["material_setup"] = setup
        # the reference's start / end when it has no templates for them
        if not setup.get("start_gcode"):
            se = printers.extract_start_end(lines)
            s["start_gcode_override"] = "\n".join(se["start"])
            s["end_gcode_override"] = "\n".join(se["end"])
        text, info = gcode.emit_standalone(fin, s, slug)
        self._multi_report(context, info)
        if ref.lower().endswith(".3mf") and printers.is_bambu(slug):
            path = output_path(context, ".gcode.3mf")
            threemf.write_gcode_3mf(path, text, slug, s, info, info["toolpath"].pos,
                                    info["toolpath"].printing(),
                                    g.source.name if g.source else "toolpath")
        else:
            path = output_path(context, ".gcode")
            with open(path, "w", newline="\n") as f:
                f.write(text)
        state.LAST_EXPORT = {"path": path, "info": info}
        return path, (f"{len(s['materials'])} materials with {os.path.basename(ref)}'s own "
                      f"changes: {path} ({gcode.format_duration(info['time_s'])}, "
                      f"{info['filament_g']:.1f} g)")


class GCG_OT_export_mesh_3mf(bpy.types.Operator):
    """Save the model as a plain mesh .3mf (millimetres) for any slicer"""
    bl_idname = "gcg.export_mesh_3mf"
    bl_label = "Model as 3MF"

    @classmethod
    def poll(cls, context):
        s = _g(context).source
        return s is not None and s.type == 'MESH'

    def execute(self, context):
        sc = context.scene
        try:
            path = output_path(context, "_model.3mf")
        except RuntimeError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        src = bridge.SourceMesh(sc.gcg.source, context.evaluated_depsgraph_get(), bridge.mm_per_unit(sc))
        try:
            threemf.write_mesh_3mf(path, src.verts, src.tris, sc.gcg.source.name)
        finally:
            src.free()
        self.report({'INFO'}, f"Saved {path}")
        return {'FINISHED'}


class GCG_OT_open_folder(bpy.types.Operator):
    """Open the folder of the last export"""
    bl_idname = "gcg.open_folder"
    bl_label = "Open Folder"

    @classmethod
    def poll(cls, context):
        return bool(_g(context).last_export)

    def execute(self, context):
        p = _g(context).last_export
        d = os.path.dirname(p)
        if os.path.isdir(d):
            bpy.ops.wm.path_open(filepath=d)
        return {'FINISHED'}


class GCG_OT_show_report(bpy.types.Operator):
    """Put the merger's log of the last reference export into a text block"""
    bl_idname = "gcg.show_report"
    bl_label = "Merge Log"

    @classmethod
    def poll(cls, context):
        return bool(state.LAST_EXPORT.get("log"))

    def execute(self, context):
        txt = bpy.data.texts.get("GCG Merge Log") or bpy.data.texts.new("GCG Merge Log")
        txt.clear()
        txt.write(state.LAST_EXPORT["log"])
        self.report({'INFO'}, "See the text block 'GCG Merge Log'")
        return {'FINISHED'}


class GCG_OT_tool_toggle(bpy.types.Operator):
    """Show or hide GCODE GEN in the viewport. Switched on, every section but the printer
    starts closed"""
    bl_idname = "gcg.tool_toggle"
    bl_label = "GCODE GEN On / Off"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        g = _g(context)
        g.tool_on = not g.tool_on
        if g.tool_on:
            from . import panels
            if not bpy.app.timers.is_registered(panels.fold_sections):
                bpy.app.timers.register(panels.fold_sections, first_interval=0.01)
        return {'FINISHED'}


class GCG_OT_clear_overrides(bpy.types.Operator):
    """Use the printer's own start / end G-code and pause command again (this file replaced
    them; they are set in Printer > Set Up now)"""
    bl_idname = "gcg.clear_overrides"
    bl_label = "Use the Printer's"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    def execute(self, context):
        g = _g(context)
        g.start_text = None
        g.end_text = None
        g.pause_gcode = ""
        return {'FINISHED'}


class GCG_OT_view_bed(bpy.types.Operator):
    """Frame the print bed"""
    bl_idname = "gcg.view_bed"
    bl_label = "Frame Bed"

    def execute(self, context):
        g = _g(context)
        k = bridge.mm_per_unit(context.scene)
        r3 = context.space_data.region_3d if context.space_data and context.space_data.type == 'VIEW_3D' else None
        if r3 is None:
            for area in context.screen.areas:
                if area.type == 'VIEW_3D':
                    r3 = area.spaces[0].region_3d
                    break
        if r3 is not None:
            r3.view_location = (g.bed_x / 2 / k, g.bed_y / 2 / k, g.bed_z / 4 / k)
            r3.view_distance = max(g.bed_x, g.bed_y, g.bed_z) * 1.7 / k
        return {'FINISHED'}


def show_texture(context, tex):
    """Open tex in the Texture tab of a Properties editor. Blender only shows
    textures there that something it knows uses (a brush, a modifier), so
    the editor is pinned to the texture. Returns False if no Properties
    editor is open."""
    if tex is None:
        return False
    wm = context.window_manager
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type != 'PROPERTIES':
                continue
            sp = area.spaces.active
            sp.pin_id = tex
            sp.use_pin_id = True
            try:
                sp.context = 'TEXTURE'
            except TypeError:
                # the tab list is rebuilt at the next redraw (checked in a GUI
                # session: the pinned texture then opens its tab by itself);
                # make sure once more after it
                def later(sp=sp):
                    try:
                        if sp.pin_id is not None and sp.context != 'TEXTURE':
                            sp.context = 'TEXTURE'
                    except (TypeError, ReferenceError):
                        pass
                    return None
                bpy.app.timers.register(later, first_interval=0.1)
            area.tag_redraw()
            return True
    return False


class GCG_OT_texture_new(bpy.types.Operator):
    """Make a new procedural texture (Clouds) for this effect and open it in the Texture tab of the Properties editor, where you can change its type, size and contrast"""
    bl_idname = "gcg.texture_new"
    bl_label = "New Texture"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        g = _g(context)
        if not len(g.effects):
            return {'CANCELLED'}
        e = g.effects[min(g.effect_index, len(g.effects) - 1)]
        tex = bpy.data.textures.new("GCG Texture", 'CLOUDS')
        tex.noise_scale = 0.5
        e.texture = tex
        if not show_texture(context, tex):
            self.report({'INFO'}, "Open a Properties editor to edit the texture (Texture tab)")
        return {'FINISHED'}


class GCG_OT_texture_show(bpy.types.Operator):
    """Open this effect's texture in the Texture tab of the Properties editor to edit it (type, size, contrast, colours)"""
    bl_idname = "gcg.texture_show"
    bl_label = "Edit Texture"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        g = _g(context)
        return len(g.effects) and g.effects[min(g.effect_index, len(g.effects) - 1)].texture is not None

    def execute(self, context):
        g = _g(context)
        e = g.effects[min(g.effect_index, len(g.effects) - 1)]
        if not show_texture(context, e.texture):
            self.report({'WARNING'}, "No Properties editor is open: open one to edit the texture")
            return {'CANCELLED'}
        return {'FINISHED'}


CLASSES = (GCG_OT_pick_slot, GCG_OT_slot_main, GCG_OT_printer_settings, GCG_OT_nozzle_settings, GCG_OT_ams_unit_nozzle,
           GCG_OT_slot_nozzle, GCG_OT_pic_detail, GCG_OT_quality_reset, GCG_OT_analysis_detail,
           GCG_OT_lattice_piece_next, GCG_OT_lattice_calibration,
           GCG_OT_ams_preset, GCG_OT_ams_load, GCG_OT_printer_duplicate,
           GCG_OT_point_attribute_pick, GCG_OT_material_next, GCG_OT_ams_slot, GCG_OT_ams_info, GCG_OT_setup_scene, GCG_OT_place_on_bed, GCG_OT_use_selected, GCG_OT_analyze,
           GCG_OT_slice, GCG_OT_slice_cancel, GCG_OT_layer_step, GCG_OT_layer_jump, GCG_OT_play,
           GCG_OT_printer_edit, GCG_OT_printer_dialog, GCG_OT_printer_take_gcode,
           GCG_OT_printer_open_text, GCG_OT_printer_remove,
           GCG_OT_printer_heater_add, GCG_OT_printer_heater_remove,
           GCG_OT_import_profile, GCG_OT_profile_save, GCG_OT_profile_remove,
           GCG_OT_refresh, GCG_OT_effect_add, GCG_OT_effect_remove,
           GCG_OT_effect_move, GCG_OT_effect_duplicate, GCG_OT_paint_group,
           GCG_OT_copy_weights, GCG_OT_select_toolpath, GCG_OT_hide_toolpath,
           GCG_OT_load_reference, GCG_OT_edit_gcode, GCG_OT_export, GCG_OT_export_mesh_3mf,
           GCG_OT_open_folder, GCG_OT_show_report, GCG_OT_tool_toggle, GCG_OT_clear_overrides, GCG_OT_view_bed, GCG_OT_texture_new,
           GCG_OT_texture_show,
           # 0.15: several materials, nozzles of the printer
           GCG_OT_material_effect, GCG_OT_idle_check, GCG_OT_printer_tool_add,
           GCG_OT_printer_tool_remove, GCG_OT_printer_tools_source)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
