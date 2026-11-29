"""Side windows (0.21): the detail windows (a drawing large, a filament
slot, a nozzle, the printer, the model check) open beside the sidebar,
towards the viewport, and stay open until a click outside them. A thin line
with a dot leads from the window to the button that opened it.

How: the window is a popover panel (wm.call_panel, keep_open) that draws
what the operator would draw (its draw() with a stand-in 'self'). A popover
opens where the mouse is, so the cursor is moved there for the call and
moved back at once. A small modal operator watches for the click that
closes it, to take the line away.
"""

import time
from types import SimpleNamespace

import bpy
import gpu
from gpu_extras.batch import batch_for_shader

POP = {"cls": None, "args": {}, "click": None, "rect": None, "active": False, "gen": 0,
       "window": None}
_handles = []


class _Side:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'HEADER'
    bl_label = "Details"

    def draw(self, context):
        cls = POP.get("cls")
        if cls is None:
            return
        fake = SimpleNamespace(layout=self.layout, **POP["args"])
        try:
            cls.draw(fake, context)
        except Exception as ex:
            self.layout.label(text=f"{type(ex).__name__}: {ex}"[:80], icon='ERROR')


class GCG_PT_side_s(_Side, bpy.types.Panel):
    bl_idname = "GCG_PT_side_s"
    bl_ui_units_x = 15


class GCG_PT_side_m(_Side, bpy.types.Panel):
    bl_idname = "GCG_PT_side_m"
    bl_ui_units_x = 18


class GCG_PT_side_l(_Side, bpy.types.Panel):
    bl_idname = "GCG_PT_side_l"
    bl_ui_units_x = 22


_PANELS = {"s": ("GCG_PT_side_s", 15), "m": ("GCG_PT_side_m", 18), "l": ("GCG_PT_side_l", 22)}


def _sidebar(context, event):
    """The sidebar region the click came from (or the one under the mouse)."""
    r = context.region
    if r is not None and r.type == 'UI':
        return r
    area = context.area
    if area is not None:
        for rg in area.regions:
            if rg.type == 'UI' and rg.x <= event.mouse_x <= rg.x + rg.width:
                return rg
    return None


def open_side(op_cls, context, event, size="m", **args):
    """Open op_cls's draw() as a side window. Returns the operator result
    ({'FINISHED'}: the click is done; the window lives on by itself)."""
    if event is None or context.window is None:
        return {'CANCELLED'}
    name, units = _PANELS.get(size, _PANELS["m"])
    ui = context.preferences.system.ui_scale or 1.0
    w = units * 20 * ui
    win = context.window
    mx, my = int(event.mouse_x), int(event.mouse_y)
    sb = _sidebar(context, event)
    left = sb.x if sb is not None else mx - 20 * ui
    # the popover opens centred under the mouse: put the mouse where the
    # window's centre should be (just left of the sidebar; right of it when
    # the sidebar is on the left of the view)
    if sb is not None and sb.x + sb.width / 2 < win.width / 2:
        tx = int(min(sb.x + sb.width + 14 * ui + w / 2, win.width - w / 2 - 4 * ui))
    else:
        tx = int(max(left - 14 * ui - w / 2, w / 2 + 4 * ui))
    ty = int(my + 14 * ui)
    POP.update(cls=op_cls, args=dict(args), click=(mx, my), window=win,
               rect=(tx - w / 2, ty - 900 * ui, tx + w / 2, ty + 24 * ui), active=True)
    POP["gen"] += 1
    try:
        win.cursor_warp(tx, ty)
        bpy.ops.wm.call_panel('INVOKE_DEFAULT', name=name, keep_open=True)
    finally:
        win.cursor_warp(mx, my)
    try:
        bpy.ops.gcg.side_watch('INVOKE_DEFAULT', gen=POP["gen"])
    except Exception:
        pass
    _redraw(context)
    return {'FINISHED'}


def _redraw(context):
    win = POP.get("window") or context.window
    try:
        for area in win.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()
    except Exception:
        pass


class GCG_OT_side_watch(bpy.types.Operator):
    """Takes the line to a side window away once it closes"""
    bl_idname = "gcg.side_watch"
    bl_label = "Side Window"
    bl_options = {'INTERNAL'}
    gen: bpy.props.IntProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def invoke(self, context, event):
        self.t0 = time.time()
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if POP["gen"] != self.gen or not POP["active"]:
            return {'CANCELLED', 'PASS_THROUGH'}
        if event.type == 'ESC' or (event.type in {'LEFTMOUSE', 'RIGHTMOUSE'}
                                   and event.value == 'PRESS'):
            x0, y0, x1, y1 = POP["rect"] or (0, 0, 0, 0)
            inside = x0 <= event.mouse_x <= x1 and y0 <= event.mouse_y <= y1
            if event.type == 'ESC' or not inside:
                POP["active"] = False
                _redraw(context)
                # the click goes on to whatever is under it
                return {'CANCELLED', 'PASS_THROUGH'}
        return {'PASS_THROUGH'}


def _draw(region_kind):
    if not POP.get("active") or POP.get("click") is None:
        return
    reg = bpy.context.region
    if reg is None or bpy.context.window != POP.get("window"):
        return
    x0, y0, x1, y1 = POP["rect"]
    cx, cy = POP["click"]
    ui = bpy.context.preferences.system.ui_scale or 1.0
    ox, oy = reg.x, reg.y
    edge = x1 if abs(cx - x1) <= abs(cx - x0) else x0
    a = (edge - ox, cy - oy)
    b = (cx - ox, cy - oy)
    col = (0.98, 0.80, 0.40, 0.9)
    gpu.state.blend_set('ALPHA')
    try:
        sh = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        sh.bind()
        sh.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        sh.uniform_float("lineWidth", 1.6 * ui)
        sh.uniform_float("color", col)
        batch_for_shader(sh, 'LINES', {"pos": [a, b]}).draw(sh)
        if region_kind == 'UI':
            import math
            r = 5 * ui
            ring = [(b[0] + r * math.cos(t), b[1] + r * math.sin(t))
                    for t in [i * 2 * math.pi / 20 for i in range(21)]]
            batch_for_shader(sh, 'LINE_STRIP', {"pos": ring}).draw(sh)
    finally:
        gpu.state.blend_set('NONE')


CLASSES = (GCG_PT_side_s, GCG_PT_side_m, GCG_PT_side_l, GCG_OT_side_watch)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    for kind in ('WINDOW', 'UI'):
        _handles.append((bpy.types.SpaceView3D.draw_handler_add(_draw, (kind,), kind,
                                                                'POST_PIXEL'), kind))


def unregister():
    for h, kind in _handles:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(h, kind)
        except Exception:
            pass
    _handles.clear()
    POP.update(active=False, cls=None)
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
