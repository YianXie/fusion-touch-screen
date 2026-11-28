# FusionTouch: touchscreen orbit, pan and zoom for Fusion's 3D view.
#   one-finger drag -> orbit, two-finger drag -> pan, pinch -> zoom (each with a speed setting)
# Design: docs/superpowers/specs/2026-11-28-touch-orbit-design.md

import os
import sys
import threading
import traceback

import adsk.core

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from touch import objc  # noqa: E402
from touch import panrec  # noqa: E402
from touch.adapter import CANDIDATE_TYPES, TouchAdapter, find_canvas_view  # noqa: E402
from touch.config import SETTINGS_PATH, load_config, save_config  # noqa: E402
from touch.hook import EventHook  # noqa: E402

TITLE = "FusionTouch"
CMD_ID = "FusionTouchToggle"
PANEL_ID = "SolidScriptsAddinsPanel"
TICK_ID = "FusionTouchTick"
TICK_S = 0.1

_app = None
_ui = None
_cfg = None
_adapter = None
_hook = None
_panrec = None
_ticks = 0
_custom_event = None
_handlers = []
_ticker_stop = None
_fatal_shown = False


def _msg(text):
    try:
        _ui.messageBox(text, TITLE)
    except Exception:
        pass


def _uptime():
    info = objc.send_id(objc.cls("NSProcessInfo"), objc.sel("processInfo"))
    return objc.send_double(info, objc.sel("systemUptime"))


def _dispatch(events):
    if _hook and _hook.installed:
        for ev, force in events or []:
            _hook.dispatch(ev, force)


def _viewport_px():
    try:
        vp = _app.activeViewport
        return (vp.width, vp.height) if vp else (0, 0)
    except Exception:
        return (0, 0)


def _product_type():
    try:
        p = _app.activeProduct
        return p.productType if p else ""
    except Exception:
        return ""


def _startup_problem():
    ns_event = objc.cls("NSEvent")
    for s in ("phase", "momentumPhase", "scrollingDeltaX", "scrollingDeltaY", "magnification",
              "CGEvent", "window", "locationInWindow", "timestamp"):
        if not objc.responds(ns_event, s, instances=True):
            return "NSEvent no longer responds to %s" % s
    if not objc.responds(objc.cls("NSView"), "hitTest:", instances=True):
        return "NSView no longer responds to hitTest:"
    if not objc.responds(objc.cls("NSWindow"), "backingScaleFactor", instances=True):
        return "NSWindow no longer responds to backingScaleFactor"
    return None


def _sync_recognizers():
    """Keep the touch recognizers on the current 3D canvas while touch navigation is active,
    and off it otherwise: attached, they stop macOS sending its own pinch events."""
    if _panrec is None:
        return
    if _hook and _hook.installed and _adapter and _adapter.wants_recognizers():
        view = find_canvas_view(_viewport_px())
        if view and view != _panrec.attached_view:
            _end_recognizer_streams()   # moving mid-gesture: close Fusion's open scroll/magnify
            _panrec.attach(view)
    elif _panrec.attached_view:
        _end_recognizer_streams()
        _panrec.detach()


def _end_recognizer_streams():
    if _adapter:
        _dispatch(_adapter.end_recognizer_streams())


def _on_pan(*report):
    _dispatch(_adapter.on_pan(*report))


def _on_zoom(*report):
    _dispatch(_adapter.on_zoom(*report))


def _set_checkbox(checked):
    try:
        cmd_def = _ui.commandDefinitions.itemById(CMD_ID)
        if cmd_def:
            cmd_def.controlDefinition.isChecked = checked
    except Exception:
        pass


def _on_fatal(message):
    global _fatal_shown
    try:
        _adapter.log_error("FATAL " + message)
    except Exception:
        pass
    _set_checkbox(False)
    try:
        _sync_recognizers()         # the hook is off now: take the recognizers off too
    except Exception:
        pass
    if not _fatal_shown:
        _fatal_shown = True
        _msg(message)


class _ToggleCreated(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            cmd_def = _ui.commandDefinitions.itemById(CMD_ID)
            on = bool(cmd_def.controlDefinition.isChecked)
            if on and _hook and not _hook.installed:
                _hook.install()
            _dispatch(_adapter.set_enabled(on))
            _sync_recognizers()
            cfg = load_config(SETTINGS_PATH)   # keep hand edits made while Fusion runs
            cfg.enabled = on
            save_config(cfg, SETTINGS_PATH)
        except Exception:
            _msg("FusionTouch toggle failed:\n%s" % traceback.format_exc())


class _WorkspaceActivated(adsk.core.WorkspaceEventHandler):
    def notify(self, args):
        try:
            _dispatch(_adapter.set_product(_product_type()))
            _sync_recognizers()
        except Exception:
            pass


class _DocumentActivated(adsk.core.DocumentEventHandler):
    def notify(self, args):
        try:
            _dispatch(_adapter.set_product(_product_type()))
            _sync_recognizers()
        except Exception:
            pass


class _Tick(adsk.core.CustomEventHandler):
    def notify(self, args):
        global _ticks
        try:
            if _adapter and _hook and _hook.installed:
                _dispatch(_adapter.tick(_uptime()))
                _ticks += 1
                if _ticks % 10 == 0:        # about once a second: the canvas view can change
                    _sync_recognizers()
        except Exception:
            pass


def _start_ticker():
    global _ticker_stop
    stop_flag = threading.Event()

    def loop():
        while not stop_flag.wait(TICK_S):
            try:
                _app.fireCustomEvent(TICK_ID)
            except Exception:
                pass

    threading.Thread(target=loop, name="FusionTouchTicker", daemon=True).start()
    _ticker_stop = stop_flag


def run(context):
    global _app, _ui, _cfg, _adapter, _hook, _panrec, _custom_event, _fatal_shown
    try:
        _app = adsk.core.Application.get()
        _ui = _app.userInterface
        _fatal_shown = False

        problem = _startup_problem()
        if problem:
            _msg("FusionTouch couldn't start touch navigation: %s" % problem)
            return

        _cfg = load_config(SETTINGS_PATH)
        _adapter = TouchAdapter(_cfg, os.getpid(), _viewport_px)
        _adapter.set_product(_product_type())
        _adapter.set_enabled(_cfg.enabled)
        _hook = EventHook(_adapter.handle, _on_fatal, CANDIDATE_TYPES, on_error=_adapter.log_error)
        _hook.install()

        if panrec.available():      # macOS 27: two-finger pans only reach gesture recognizers
            try:
                _panrec = panrec.TouchRecognizers(_on_pan, _on_zoom, on_error=_adapter.log_error)
                _panrec.install()
                _adapter.recognizer_active = True
                _sync_recognizers()
            except Exception:
                _panrec = None
                _adapter.log_error("pan recognizer install failed:\n" + traceback.format_exc())

        # toolbar checkbox
        cmd_defs = _ui.commandDefinitions
        cmd_def = cmd_defs.itemById(CMD_ID)
        if cmd_def:
            cmd_def.deleteMe()
        cmd_def = cmd_defs.addCheckBoxDefinition(
            CMD_ID, "Touch Navigation",
            "Touchscreen: one finger orbits, two fingers pan, pinch zooms.", _cfg.enabled)
        created = _ToggleCreated()
        cmd_def.commandCreated.add(created)
        _handlers.append((cmd_def.commandCreated, created))
        panel = _ui.allToolbarPanels.itemById(PANEL_ID)
        if panel and not panel.controls.itemById(CMD_ID):
            panel.controls.addCommand(cmd_def)

        ws = _WorkspaceActivated()
        _ui.workspaceActivated.add(ws)
        _handlers.append((_ui.workspaceActivated, ws))
        doc = _DocumentActivated()
        _app.documentActivated.add(doc)
        _handlers.append((_app.documentActivated, doc))

        _custom_event = _app.registerCustomEvent(TICK_ID)
        tick = _Tick()
        _custom_event.add(tick)
        _handlers.append((_custom_event, tick))
        _start_ticker()
    except Exception:
        _msg("FusionTouch failed to start:\n%s" % traceback.format_exc())
        stop(context)


def stop(context):
    global _hook, _adapter, _panrec, _custom_event
    steps = []
    if _panrec is not None:
        steps.append(_panrec.remove)
    if _adapter is not None:
        steps.append(lambda: _dispatch(_adapter.reset()))
    if _hook is not None:
        steps.append(_hook.remove)
    if _ticker_stop is not None:
        steps.append(_ticker_stop.set)

    def remove_handlers():
        for event, handler in _handlers:
            try:
                event.remove(handler)
            except Exception:
                pass
        _handlers.clear()

    steps.append(remove_handlers)
    if _custom_event is not None:
        steps.append(lambda: _app.unregisterCustomEvent(TICK_ID))

    def remove_ui():
        panel = _ui.allToolbarPanels.itemById(PANEL_ID) if _ui else None
        ctrl = panel.controls.itemById(CMD_ID) if panel else None
        if ctrl:
            ctrl.deleteMe()
        cmd_def = _ui.commandDefinitions.itemById(CMD_ID) if _ui else None
        if cmd_def:
            cmd_def.deleteMe()

    steps.append(remove_ui)
    for step in steps:
        try:
            step()
        except Exception:
            pass
    _hook = None
    _panrec = None
    _adapter = None
    _custom_event = None
    # let a re-run pick up edited code
    for name in [n for n in sys.modules if n == "touch" or n.startswith("touch.")]:
        del sys.modules[name]
