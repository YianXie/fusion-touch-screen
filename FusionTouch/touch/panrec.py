"""Two-finger touchscreen pan and pinch recognizers attached to Fusion's 3D canvas view.

macOS 27 does not turn a plain two-finger drag on the screen into events: an app sees it only
through a gesture recognizer on its view (NSPanGestureRecognizer.minimumNumberOfTouches, new in
macOS 27; recognizers accept direct touches by default). Fusion attaches none, so the add-in
attaches its own. Once it does, macOS also stops sending pinch (magnify) events, so a pinch
recognizer runs alongside it (the two may recognise at the same time). Reports:
  on_pan(state, dx, dy, x, y, window_number)   dx, dy: points since the last report, y up
  on_zoom(state, total, x, y, window_number)   total: magnification since the pinch began
  x, y: finger midpoint in global display coordinates (top-left origin)
"""
from __future__ import annotations

import ctypes
import math
import os
import traceback

from . import objc

V = ctypes.c_void_p
NSPoint = objc.NSPoint
CLASS_NAME = b"FusionTouchPanTarget"
PAN_ACTION = "fusionTouchPan:"
ZOOM_ACTION = "fusionTouchZoom:"
SIMULTANEOUS = "gestureRecognizer:shouldRecognizeSimultaneouslyWithGestureRecognizer:"
PINCH_CLASS = b"FusionTouchPinchRecognizer"
ONE_FINGER_FAIL_PTS = 8.0
_TOUCHING = 1 | 2 | 4             # NSTouchPhaseTouching
_TOUCH_EVENT_TYPES = (29, 37)     # gesture, direct touch: both answer touchesMatchingPhase:inView:
_ACTION_IMP = ctypes.CFUNCTYPE(None, V, V, V)
_VOID_IMP = ctypes.CFUNCTYPE(None, V, V)
_BOOL2_IMP = ctypes.CFUNCTYPE(ctypes.c_bool, V, V, V, V)
_KEEP = ctypes.__dict__.setdefault("_fusiontouch_keep", [])   # survives add-in reloads

_set_long = objc.msg(None, ctypes.c_long)
_set_ulong = objc.msg(None, ctypes.c_ulong)
_set_bool = objc.msg(None, ctypes.c_bool)
_init_target_action = objc.msg(V, V, V)
_point_in_view = objc.msg(NSPoint, V)
_set_translation = objc.msg(None, NSPoint, V)
_to_screen = objc.msg(NSPoint, NSPoint)
_get_bool = objc.msg(ctypes.c_bool)
_touches = objc.msg(V, ctypes.c_ulong, V)
_at = objc.msg(V, ctypes.c_ulong)


def one_finger_drag(touching: int, seen_two: bool, moved: float) -> bool:
    """Should the pinch recognizer give up? macOS holds a one-finger drag back while any
    recognizer might still want the touch; the stock pinch recognizer waits until the finger
    lifts (recorded 2026-11-28: one-finger orbit arrived as a single burst at lift-off)."""
    return not seen_two and touching == 1 and moved >= ONE_FINGER_FAIL_PTS


def trackpad_event(pid41: int, dev87: int, own_pid: int) -> bool:
    """A magnify event from the trackpad (it carries a device id and is not synthesised in our
    own process). The pinch recognizer must not act on those: Fusion zooms them itself."""
    return dev87 != 0 and pid41 != own_pid


def _ensure_class(name: bytes, superclass: str, methods: list) -> int:
    """Create (or, after an add-in reload, update) a runtime class with these methods."""
    klass = objc.cls(name.decode())
    fresh = not klass
    if fresh:
        klass = objc.objc_allocateClassPair(objc.cls(superclass), name, 0)
    for sel_name, imp, types in methods:
        objc.class_replaceMethod(klass, objc.sel(sel_name), ctypes.cast(imp, V), types)
    if fresh:
        objc.objc_registerClassPair(klass)
    return klass


# Every macOS 27 selector the recognizers call later (a missing one would raise inside Fusion).
_REQUIRED = (("NSPanGestureRecognizer", "setMinimumNumberOfTouches:"),
             ("NSPanGestureRecognizer", "setMaximumNumberOfTouches:"),
             ("NSPanGestureRecognizer", "setAllowedTouchTypes:"),
             ("NSEvent", "touchesMatchingPhase:inView:"))


def available() -> bool:
    return all(objc.responds(objc.cls(c), s, instances=True) for c, s in _REQUIRED)


class TouchRecognizers:
    def __init__(self, on_pan, on_zoom, on_error=None):
        self._on_pan = on_pan
        self._on_zoom = on_zoom
        self._on_error = on_error
        self.target = None
        self._recs = []
        self.attached_view = None
        self._pinch_start = None   # first touch position of the current pinch attempt
        self._seen_two = False

    def install(self) -> None:
        if self._recs:
            return
        if not available():
            raise RuntimeError("NSPanGestureRecognizer has no minimumNumberOfTouches (needs macOS 27)")
        s = objc.sel
        target_methods = [(PAN_ACTION, _ACTION_IMP(self._pan_action), b"v@:@"),
                          (ZOOM_ACTION, _ACTION_IMP(self._zoom_action), b"v@:@"),
                          (SIMULTANEOUS, _BOOL2_IMP(lambda self_, cmd, a, b: True), b"B@:@@")]
        base = objc.cls("NSMagnificationGestureRecognizer")
        sup = {n: _ACTION_IMP(objc.method_getImplementation(objc.class_getInstanceMethod(base, s(n))))
               for n in ("touchesBeganWithEvent:", "touchesMovedWithEvent:")}
        sup_reset = _VOID_IMP(objc.method_getImplementation(objc.class_getInstanceMethod(base, s("reset"))))
        sup_magnify = _ACTION_IMP(objc.method_getImplementation(
            objc.class_getInstanceMethod(base, s("magnifyWithEvent:"))))
        sup["magnifyWithEvent:"] = sup_magnify
        pinch_methods = [
            ("magnifyWithEvent:", _ACTION_IMP(lambda r, c, e: self._pinch_magnify(r, c, e, sup_magnify)),
             b"v@:@"),
            ("touchesBeganWithEvent:", _ACTION_IMP(lambda r, c, e: self._pinch_touches(r, c, e, sup)), b"v@:@"),
            ("touchesMovedWithEvent:", _ACTION_IMP(lambda r, c, e: self._pinch_touches(r, c, e, sup)), b"v@:@"),
            ("reset", _VOID_IMP(lambda r, c: self._pinch_reset(r, c, sup_reset)), b"v@:"),
        ]
        _KEEP.extend(imp for _, imp, _ in target_methods + pinch_methods)
        _KEEP.extend(list(sup.values()) + [sup_reset])
        klass = _ensure_class(CLASS_NAME, "NSObject", target_methods)
        pinch_class = _ensure_class(PINCH_CLASS, "NSMagnificationGestureRecognizer", pinch_methods)
        self.target = objc.send_id(objc.send_id(klass, s("alloc")), s("init"))

        pan = self._make(objc.cls("NSPanGestureRecognizer"), PAN_ACTION)
        _set_long(pan, s("setMinimumNumberOfTouches:"), 2)
        _set_long(pan, s("setMaximumNumberOfTouches:"), 2)
        _set_ulong(pan, s("setButtonMask:"), 0)              # never a mouse drag
        pinch = self._make(pinch_class, ZOOM_ACTION)
        self._recs = [pan, pinch]

    def _make(self, klass: int, action: str) -> int:
        s = objc.sel
        rec = objc.send_id(klass, s("alloc"))
        rec = _init_target_action(rec, s("initWithTarget:action:"), self.target, s(action))
        _set_ulong(rec, s("setAllowedTouchTypes:"), 1)       # NSTouchTypeMaskDirect
        _set_bool(rec, s("setDelaysPrimaryMouseButtonEvents:"), False)
        objc.send_id_id(rec, s("setDelegate:"), self.target)  # pan and pinch together
        return rec

    def attach(self, view: int) -> None:
        if not self._recs or not view or view == self.attached_view:
            return
        self.detach()
        objc.send_id(view, objc.sel("retain"))
        for rec in self._recs:
            objc.send_id_id(view, objc.sel("addGestureRecognizer:"), rec)
        self.attached_view = view

    def detach(self) -> None:
        view = self.attached_view
        if not view:
            return
        self.attached_view = None
        for rec in self._recs:
            objc.send_id_id(view, objc.sel("removeGestureRecognizer:"), rec)
        objc.send_id(view, objc.sel("release"))

    def remove(self) -> None:
        self.detach()
        for rec in self._recs:
            objc.send_id_id(rec, objc.sel("setDelegate:"), None)
            objc.send_id(rec, objc.sel("release"))
        if self.target:
            objc.send_id(self.target, objc.sel("release"))
        self._recs = []
        self.target = None

    def _pan_action(self, self_, cmd, rec) -> None:
        try:
            s = objc.sel
            view = objc.send_id(rec, s("view"))
            t = _point_in_view(rec, s("translationInView:"), view)
            _set_translation(rec, s("setTranslation:inView:"), NSPoint(0.0, 0.0), view)
            dy = -t.y if view and _get_bool(view, s("isFlipped")) else t.y
            self._on_pan(objc.send_long(rec, s("state")), t.x, dy, *_where(rec, view))
        except Exception:   # never let an exception reach AppKit
            self._report("pan action")

    def _zoom_action(self, self_, cmd, rec) -> None:
        try:
            s = objc.sel
            view = objc.send_id(rec, s("view"))
            total = objc.send_double(rec, s("magnification"))
            self._on_zoom(objc.send_long(rec, s("state")), total, *_where(rec, view))
        except Exception:
            self._report("zoom action")

    def _report(self, where: str) -> None:
        if self._on_error:
            try:
                self._on_error("%s failed:\n%s" % (where, traceback.format_exc()))
            except Exception:
                pass

    # -- the pinch recognizer subclass: give up on a one-finger drag ---------------------------
    def _pinch_touches(self, rec, cmd, event, sup) -> None:
        name = "touchesBeganWithEvent:" if cmd == objc.sel("touchesBeganWithEvent:") else "touchesMovedWithEvent:"
        sup[name](rec, cmd, event)
        try:
            s = objc.sel
            if objc.send_ulong(event, s("type")) not in _TOUCH_EVENT_TYPES:
                return
            view = objc.send_id(rec, s("view"))
            touching = _touches(event, s("touchesMatchingPhase:inView:"), _TOUCHING, view)
            n = objc.send_ulong(touching, s("count")) if touching else 0
            if n >= 2:
                self._seen_two = True
            if n != 1:
                return
            p = _point_in_view(objc.send_id(touching, s("anyObject")), s("locationInView:"), view)
            if self._pinch_start is None:
                self._pinch_start = (p.x, p.y)
            moved = math.hypot(p.x - self._pinch_start[0], p.y - self._pinch_start[1])
            if one_finger_drag(n, self._seen_two, moved) and objc.send_long(rec, s("state")) == 0:
                _set_long(rec, s("setState:"), 5)            # NSGestureRecognizerStateFailed
        except Exception:
            pass

    def _pinch_magnify(self, rec, cmd, event, sup_magnify) -> None:
        try:
            cg = objc.send_id(event, objc.sel("CGEvent"))
            if cg and trackpad_event(objc.cg_get_int(cg, 41), objc.cg_get_int(cg, 87), os.getpid()):
                return              # trackpad pinch: not ours; the view still gets the event
        except Exception:
            pass
        sup_magnify(rec, cmd, event)

    def _pinch_reset(self, rec, cmd, sup_reset) -> None:
        self._pinch_start = None
        self._seen_two = False
        sup_reset(rec, cmd)


def _where(rec: int, view: int) -> tuple:
    """Finger midpoint in global top-left coordinates, and the window number."""
    s = objc.sel
    win = objc.send_id(view, s("window")) if view else None
    if not win:
        return 0.0, 0.0, 0
    p = _to_screen(win, s("convertPointToScreen:"), _point_in_view(rec, s("locationInView:"), None))
    main = _at(objc.send_id(objc.cls("NSScreen"), s("screens")), s("objectAtIndex:"), 0)
    return p.x, objc.send_rect(main, s("frame")).size.height - p.y, objc.send_long(win, s("windowNumber"))
