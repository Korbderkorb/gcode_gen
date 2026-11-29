"""The viewport controls: slice button, view switch and layer bar.

draw.draw_hud paints them (POST_PIXEL); here invisible 2D gizmos make them
work: Blender's gizmo system does the hover test (test_select against the
same rectangles, draw.hud_layout), the click and the drag, with no modal
operator left running. Gizmos live per 3D view and only while the tool is
on (scene.gcg.tool_on) with its controls shown (show_hud).
"""

import bpy

from . import draw, state


class GCG_OT_hud_slice(bpy.types.Operator):
    """Slice the model (again); while slicing, stop it"""
    bl_idname = "gcg.hud_slice"
    bl_label = "Slice"
    bl_options = {'INTERNAL'}

    @classmethod
    def description(cls, context, properties):
        kind, _ = draw.button_state(context.scene)
        return {"busy": "Stop slicing", "none": "Pick a model first (2 Analyze)",
                "stale": "Settings changed since the last slice: slice again",
                "done": "Print time, filament weight and length. Click to slice again"}.get(
            kind, "Slice the model")

    def invoke(self, context, event):
        return self.execute(context)

    def execute(self, context):
        if state.PROGRESS.get("active"):
            return bpy.ops.gcg.slice_cancel()
        if context.scene.gcg.source is None:
            self.report({'WARNING'}, "Pick a model first (2 Analyze)")
            return {'CANCELLED'}
        if bpy.app.background:
            return bpy.ops.gcg.slice()
        return bpy.ops.gcg.slice('INVOKE_DEFAULT')


class GCG_OT_hud_view(bpy.types.Operator):
    """Preview settings: what the viewport shows"""
    bl_idname = "gcg.hud_view"
    bl_label = "Preview Settings"
    bl_options = {'INTERNAL'}

    # The gizmo runs this on the mouse PRESS. A panel opened while the button
    # is held closes again on the release (Blender treats it like a drag
    # menu), so it opens only once the button is up (0.20.2): one click
    # opens it, it stays (keep_open), a click outside closes it.
    def invoke(self, context, event):
        if event.value != 'PRESS':
            return self.execute(context)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type in {'LEFTMOUSE', 'RIGHTMOUSE', 'ESC'} and event.value == 'RELEASE':
            return self.execute(context)
        if event.type == 'ESC':
            return {'CANCELLED'}
        return {'RUNNING_MODAL'}

    def execute(self, context):
        bpy.ops.wm.call_panel('INVOKE_DEFAULT', name="GCG_PT_view_quick", keep_open=True)
        return {'FINISHED'}


def _inside(rect, loc):
    x0, y0, x1, y1 = rect
    return x0 <= loc[0] <= x1 and y0 <= loc[1] <= y1


def layer_at(scene, y, layout):
    """The layer under height y (region pixels) of the layer bar."""
    tp = state.FINAL
    if tp is None or not len(tp.pos):
        return None
    nl = int(tp.layer.max()) + 1
    t = (y - layout["bar_y0"]) / max(layout["bar_y1"] - layout["bar_y0"], 1.0)
    return int(round(min(max(t, 0.0), 1.0) * (nl - 1)))


class GCG_GT_hud(bpy.types.Gizmo):
    """One control of the viewport HUD (drawn by draw.draw_hud)."""
    bl_idname = "GCG_GT_hud"
    __slots__ = ("part", "start")

    def setup(self):
        self.part = "slice"
        self.start = 0

    def draw(self, context):
        hov = bool(self.is_highlight)
        if draw.HOVER.get(self.part) != hov:
            draw.HOVER[self.part] = hov

    def test_select(self, context, location):
        g = context.scene.gcg
        if not (g.tool_on and g.show_hud):
            return -1
        if self.part == "bar":
            tp = state.FINAL
            if tp is None or not len(tp.pos) or not g.show_overlay:
                return -1
        L = draw.hud_layout(context.region)
        hit = _inside(L[self.part], location)
        if draw.HOVER.get(self.part) != hit:
            draw.HOVER[self.part] = hit
            context.region.tag_redraw()
        return 0 if hit else -1

    def invoke(self, context, event):
        if self.part != "bar":
            return {'PASS_THROUGH'}
        g = context.scene.gcg
        self.start = g.layer_hi
        self._to(context, event)
        return {'RUNNING_MODAL'}

    def _to(self, context, event):
        li = layer_at(context.scene, event.mouse_region_y, draw.hud_layout(context.region))
        if li is not None and li != context.scene.gcg.layer_hi:
            context.scene.gcg.layer_hi = li
        context.region.tag_redraw()

    def modal(self, context, event, tweak):
        if self.part == "bar":
            self._to(context, event)
        return {'RUNNING_MODAL'}

    def exit(self, context, cancel):
        if cancel and self.part == "bar":
            context.scene.gcg.layer_hi = self.start


class GCG_GGT_hud(bpy.types.GizmoGroup):
    bl_idname = "GCG_GGT_hud"
    bl_label = "GCODE GEN Viewport Controls"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'PERSISTENT', 'SHOW_MODAL_ALL'}

    @classmethod
    def poll(cls, context):
        g = getattr(context.scene, "gcg", None)
        return g is not None and g.tool_on and g.show_hud

    def setup(self, context):
        for part in ("slice", "switch", "bar"):
            gz = self.gizmos.new(GCG_GT_hud.bl_idname)
            gz.part = part
            gz.use_draw_hover = False
            if part == "slice":
                gz.target_set_operator("gcg.hud_slice")
            elif part == "switch":
                gz.target_set_operator("gcg.hud_view")


CLASSES = (GCG_OT_hud_slice, GCG_OT_hud_view, GCG_GT_hud, GCG_GGT_hud)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
    draw.HOVER.update(slice=False, switch=False, bar=False)
