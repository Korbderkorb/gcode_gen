"""Live updates: settings ask, a timer does the work a moment later.

Property callbacks only call request(kind). A short timer then runs the
heaviest pending job once: slice > effects > stats > preview. Dragging a
slider therefore costs one job per pause in the drag, never one per pixel.
"""

import time

import bpy

ORDER = ("slice", "effects", "final", "stats", "preview")
_pending = set()
_registered = False
_last = 0.0
DELAY = {"slice": 0.25, "effects": 0.06, "final": 0.05, "stats": 0.05, "preview": 0.0,
         "analyze": 0.4}
SUSPEND = 0   # >0 while operators write settings in bulk


def request(kind):
    global _registered, _last
    if SUSPEND:
        return
    _pending.add(kind)
    _last = time.time()
    if not _registered:
        _registered = True
        delay = max(DELAY.get(k, 0.05) for k in _pending)
        bpy.app.timers.register(_run, first_interval=max(delay, 0.01))


def _run():
    global _registered
    # wait until requests stop coming for the longest delay asked
    need = max((DELAY.get(k, 0.05) for k in _pending), default=0.0)
    if time.time() - _last < need:
        return need
    from . import state as _st
    if _st.PROGRESS.get("active"):
        return 0.3      # a background slice is running: ask again later
    jobs = set(_pending)
    _pending.clear()
    _registered = False
    from . import bridge, state
    try:
        scene = bpy.context.scene
        if scene is None:
            return None
        g = scene.gcg
        if "analyze" in jobs and g.source is not None and g.source.type in ('MESH', 'POINTCLOUD'):
            try:
                bridge.analyze(scene)
            except Exception as e:
                print("GCODE_GEN: analysis", e)
        if "slice" in jobs and g.auto_slice and g.source is not None:
            bridge.slice_scene(scene)           # effects and stats included
        else:
            if "slice" in jobs and state.BASE is not None:
                state.STALE = True              # shown in the panel: press Slice
            if "effects" in jobs and g.effects_live and state.BASE is not None:
                bridge.apply_effects(scene)     # stats included
            elif "final" in jobs and state.RESULT is not None:
                bridge.refresh_final(scene)     # toolpath modifiers changed
            elif "stats" in jobs and state.RESULT is not None:
                bridge.update_stats(scene)
        bridge.redraw()
    except Exception as e:  # never let a timer die silently
        import traceback
        traceback.print_exc()
        from . import state
        state.MESSAGES = [("ERROR", f"Live update failed: {e}")]
    return None


def cancel():
    global _registered
    _pending.clear()
    if _registered and bpy.app.timers.is_registered(_run):
        bpy.app.timers.unregister(_run)
    _registered = False
