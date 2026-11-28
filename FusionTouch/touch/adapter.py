"""Glue between native NSEvents and the pure gesture logic.

handle()/tick()/reset() return either None (dispatch the original event unchanged) or a list of
(nsevent, force_shift) tuples to dispatch instead ([] = drop). force_shift=True asks the hook to
make +[NSEvent modifierFlags] report Shift while that one event is dispatched (Fusion reads the
live modifier state, not the event's flags; docs/research/spike-results.md).
"""
from __future__ import annotations

import os
import time

from . import objc, synth
from .config import SETTINGS_PATH, Config, load_config
from .facts import (EventFacts, MAGNIFY, OTHER, PH_BEGAN, PH_CANCELLED, PH_CHANGED, PH_ENDED,
                    PH_MAY_BEGIN, ROTATE, SCROLL, TRANSLATE, is_touchscreen)
from .gestures import GestureMachine, PanScroll, PassThrough, ScaledMagnify, ShiftedScroll

CANDIDATE_TYPES = {22, 30, 18, 36}
DESIGN_PRODUCT_TYPE = "DesignProductType"
CG132_PHASE_MAP = {1: PH_BEGAN, 2: PH_CHANGED, 4: PH_ENDED, 8: PH_CANCELLED}
_CG132_FOR = {v: k for k, v in CG132_PHASE_MAP.items()}
_KIND = {22: SCROLL, 30: MAGNIFY, 18: ROTATE, 36: TRANSLATE}
_CANVAS_TOLERANCE_PX = 4.0
DEBUG_LOG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "debug.log")


def cg132_for(phase: int) -> int:
    return _CG132_FOR.get(phase, 2)


def read_facts(nsevent: int, ev_type: int, over_canvas: bool) -> EventFacts:
    """Only selectors valid for the event's type are called; type 36 is read from CG fields only."""
    s = objc.sel
    cg = objc.send_id(nsevent, s("CGEvent"))
    kind = _KIND.get(ev_type, OTHER)
    phase = mom = 0
    dx = dy = mag = 0.0
    if ev_type in (22, 30, 18):
        phase = objc.send_ulong(nsevent, s("phase"))
    if ev_type == 22:
        mom = objc.send_ulong(nsevent, s("momentumPhase"))
        dx = objc.send_double(nsevent, s("scrollingDeltaX"))
        dy = objc.send_double(nsevent, s("scrollingDeltaY"))
    elif ev_type == 30:
        mag = objc.send_double(nsevent, s("magnification"))
    elif ev_type == 36 and cg:
        dx = objc.cg_get_double(cg, 119)
        dy = objc.cg_get_double(cg, 120)
        phase = CG132_PHASE_MAP.get(objc.cg_get_int(cg, 132), PH_CHANGED)
    if cg:
        pid = objc.cg_get_int(cg, 41)
        ids = (objc.cg_get_int(cg, 87), objc.cg_get_int(cg, 52), objc.cg_get_int(cg, 85))
        flags = objc.cg_flags(cg)
    else:
        pid, ids, flags = 0, (1, 0, 0), 0   # no CGEvent: never treated as touch
    return EventFacts(kind, phase, mom, dx, dy, mag, flags, pid, ids,
                      objc.send_double(nsevent, s("timestamp")), over_canvas)


def is_over_canvas(nsevent: int, viewport_px: tuple) -> bool:
    """True when the deepest view under the touch has the 3D viewport's size.

    Every Fusion view is a QNSView, so the canvas is recognised by size. The viewport size may
    be reported in pixels or points, so both are accepted.
    """
    vw, vh = viewport_px or (0, 0)
    if not vw or not vh:
        return False
    s = objc.sel
    win = objc.send_id(nsevent, s("window"))
    if not win:
        return False
    content = objc.send_id(win, s("contentView"))
    if not content:
        return False
    sup = objc.send_id(content, s("superview"))
    loc = objc.send_point(nsevent, s("locationInWindow"))
    pt = objc.send_convert(sup, s("convertPoint:fromView:"), loc, None) if sup else loc
    hit = objc.send_hit(content, s("hitTest:"), pt)
    if not hit:
        return False
    size = objc.send_rect(hit, s("bounds")).size
    scale = objc.send_double(win, s("backingScaleFactor")) or 1.0
    for k in (scale, 1.0):
        if (abs(size.width * k - vw) <= _CANVAS_TOLERANCE_PX
                and abs(size.height * k - vh) <= _CANVAS_TOLERANCE_PX):
            return True
    return False


class TouchAdapter:
    def __init__(self, cfg: Config, own_pid: int, viewport_px, settings_path: str = SETTINGS_PATH):
        self.cfg = cfg
        self._pid = own_pid
        self._viewport_px = viewport_px
        self._settings_path = settings_path
        self._settings_mtime = None
        self._machine = GestureMachine(cfg)
        self._enabled = cfg.enabled
        self._design = False
        self._scroll_over = None      # cached over-canvas for the current one-finger gesture
        self._two_over = None         # cached over-canvas for the current two-finger gesture
        self._two_last_ts = 0.0
        self._template = None         # retained NSEvent used to position synthesised pan scrolls

    # -- state changes ----------------------------------------------------------
    def set_enabled(self, on: bool) -> list:
        closing = self.reset() if not on else []
        self._enabled = on
        return closing

    def set_product(self, product_type: str) -> list:
        design = product_type == DESIGN_PRODUCT_TYPE
        closing = self.reset() if not design else []
        self._design = design
        return closing

    def reset(self) -> list:
        out = self._apply(self._machine.reset(), None)
        self._release_template()
        self._scroll_over = None
        self._two_over = None
        return out or []

    def tick(self, now: float) -> list:
        acts = self._machine.tick(now)
        if not acts:
            return []
        out = self._apply(acts, None) or []
        self._release_template()
        self._two_over = None
        return out

    # -- per event --------------------------------------------------------------
    def handle(self, nsevent: int, ev_type: int):
        if not self._enabled or not self._design or ev_type not in CANDIDATE_TYPES:
            return None
        f = read_facts(nsevent, ev_type, True)
        if not is_touchscreen(f, self._pid):
            return None

        if f.kind == SCROLL:
            starting = f.momentum_phase == 0 and f.phase in (PH_BEGAN, PH_MAY_BEGIN)
            if starting or self._scroll_over is None:
                self._gesture_start()
                self._scroll_over = is_over_canvas(nsevent, self._viewport_px())
            if not self._scroll_over:
                return None
        else:
            new_gesture = (self._two_over is None
                           or f.timestamp - self._two_last_ts > self.cfg.gesture_timeout_s)
            if new_gesture:
                # a stale remapped gesture must be closed before a new one starts
                pending = self._apply(self._machine.reset(), None) or []
                self._release_template()
                self._gesture_start()
                self._two_over = is_over_canvas(nsevent, self._viewport_px())
            else:
                pending = []
            self._two_last_ts = f.timestamp
            ending = f.phase in (PH_ENDED, PH_CANCELLED)
            if not self._two_over:
                if ending:
                    self._two_over = None
                return pending + [(nsevent, False)] if pending else None
            self._set_template(nsevent)

        acts = self._machine.feed(f)
        out = self._apply(acts, nsevent)
        if f.kind != SCROLL:
            out = pending + (out if out is not None else [(nsevent, False)])
            if f.phase in (PH_ENDED, PH_CANCELLED):
                self._release_template()
                self._two_over = None
        self._debug(f, acts)
        return out

    # -- helpers ----------------------------------------------------------------
    def _gesture_start(self) -> None:
        try:
            mtime = os.path.getmtime(self._settings_path)
        except OSError:
            mtime = None
        if mtime != self._settings_mtime:
            self._settings_mtime = mtime
            self.cfg = load_config(self._settings_path)
            self._machine.set_config(self.cfg)

    def _apply(self, acts: list, nsevent):
        """Map actions to (event, force_shift) tuples. None means 'pass the original'."""
        if acts and all(isinstance(a, PassThrough) for a in acts):
            return None
        out = []
        for a in acts:
            if isinstance(a, ShiftedScroll) and nsevent:
                out.append((synth.shifted_scroll(nsevent, a.scale), True))
            elif isinstance(a, ScaledMagnify):
                src = nsevent or self._template
                if src:
                    out.append((synth.scaled_magnify(src, a.magnification, cg132_for(a.phase)), False))
            elif isinstance(a, PanScroll):
                src = self._template or nsevent
                if src:
                    out.append((synth.pan_scroll(src, a.dx, a.dy, a.phase), False))
        return out

    def _set_template(self, nsevent: int) -> None:
        if self._template == nsevent:
            return
        objc.send_id(nsevent, objc.sel("retain"))
        self._release_template()
        self._template = nsevent

    def _release_template(self) -> None:
        if self._template:
            objc.send_id(self._template, objc.sel("release"))
            self._template = None

    def _debug(self, f: EventFacts, acts: list) -> None:
        if not self.cfg.debug_log:
            return
        try:
            with open(DEBUG_LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write("%.3f %s ph=%d mom=%d d=(%.2f,%.2f) mag=%.4f -> %s\n" % (
                    time.monotonic(), f.kind, f.phase, f.momentum_phase, f.dx, f.dy,
                    f.magnification, acts))
        except OSError:
            pass
