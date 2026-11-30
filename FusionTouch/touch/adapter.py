"""Glue between native NSEvents and the pure gesture logic.

handle()/tick()/reset() return either None (dispatch the original event unchanged) or a list of
(nsevent, force_shift) tuples to dispatch instead ([] = drop). force_shift=True asks the hook to
make +[NSEvent modifierFlags] report Shift while that one event is dispatched (Fusion reads the
live modifier state, not the event's flags; docs/research/spike-results.md).
"""
from __future__ import annotations

import dataclasses
import ctypes
import os

from . import objc, synth
from .config import SETTINGS_PATH, Config, load_config
from .facts import (EventFacts, MAGNIFY, OTHER, PH_BEGAN, PH_CANCELLED, PH_CHANGED, PH_ENDED,
                    PH_MAY_BEGIN, ROTATE, SCROLL, TRANSLATE, is_touchscreen)
from .gestures import (GestureMachine, PanScroll, PanStream, PassThrough, ScaledMagnify, ShiftedScroll,
                       ZoomStream)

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
    return _matches_viewport(hit, win, (vw, vh))


def describe_hit(nsevent: int, viewport_px: tuple) -> str:
    """For debug.log: the view under the event and whether it is taken for the 3D canvas."""
    s = objc.sel
    win = objc.send_id(nsevent, s("window"))
    if not win:
        return "hit=no-window vp=%sx%s" % tuple(viewport_px or (0, 0))
    content = objc.send_id(win, s("contentView"))
    sup = objc.send_id(content, s("superview")) if content else None
    loc = objc.send_point(nsevent, s("locationInWindow"))
    pt = objc.send_convert(sup, s("convertPoint:fromView:"), loc, None) if sup else loc
    hit = objc.send_hit(content, s("hitTest:"), pt) if content else None
    if not hit:
        return "hit=none vp=%sx%s" % tuple(viewport_px or (0, 0))
    size = objc.send_rect(hit, s("bounds")).size
    return "hit=%s %.0fx%.0f scale=%.1f vp=%sx%s over=%s" % (
        objc.class_name(hit), size.width, size.height,
        objc.send_double(win, s("backingScaleFactor")), viewport_px[0], viewport_px[1],
        bool(viewport_px[0] and viewport_px[1] and _matches_viewport(hit, win, viewport_px)))


def _matches_viewport(view: int, win: int, viewport_px: tuple) -> bool:
    vw, vh = viewport_px
    size = objc.send_rect(view, objc.sel("bounds")).size
    scale = objc.send_double(win, objc.sel("backingScaleFactor")) or 1.0
    for k in (scale, 1.0):
        if (abs(size.width * k - vw) <= _CANVAS_TOLERANCE_PX
                and abs(size.height * k - vh) <= _CANVAS_TOLERANCE_PX):
            return True
    return False


_at_index = objc.msg(ctypes.c_void_p, ctypes.c_ulong)


def _items(nsarray: int) -> list:
    n = objc.send_ulong(nsarray, objc.sel("count")) if nsarray else 0
    return [_at_index(nsarray, objc.sel("objectAtIndex:"), i) for i in range(n)]


def app_windows() -> list:
    """Visible windows, key and main window first."""
    s = objc.sel
    nsapp = objc.send_id(objc.cls("NSApplication"), s("sharedApplication"))
    if not nsapp:
        return []
    first = [objc.send_id(nsapp, s("keyWindow")), objc.send_id(nsapp, s("mainWindow"))]
    out = []
    for win in first + _items(objc.send_id(nsapp, s("windows"))):
        if win and win not in out and objc.send_bool(win, s("isVisible")):
            out.append(win)
    return out


def find_canvas_view(viewport_px: tuple, windows=None):
    """The deepest shown view with the 3D viewport's size, or None. Hidden views are skipped
    (with several documents open, another tab's canvas may be the same size but hidden)."""
    vw, vh = viewport_px or (0, 0)
    if not vw or not vh:
        return None
    s = objc.sel
    for win in app_windows() if windows is None else windows:
        if not win:
            continue
        stack = [(objc.send_id(win, s("contentView")), 0)]
        found, found_depth = None, -1
        while stack:
            view, depth = stack.pop()
            if not view or objc.send_bool(view, s("isHidden")):
                continue
            if depth > found_depth and _matches_viewport(view, win, (vw, vh)):
                found, found_depth = view, depth
            stack.extend((v, depth + 1) for v in _items(objc.send_id(view, s("subviews"))))
        if found:
            return found
    return None


class TouchAdapter:
    def __init__(self, cfg: Config, own_pid: int, viewport_px, settings_path: str = SETTINGS_PATH):
        self.cfg = cfg
        self._pid = own_pid
        self._viewport_px = viewport_px
        self._settings_path = settings_path
        self._settings_mtime = None
        self._machine = GestureMachine(cfg)
        self._pans = PanStream(cfg)   # two-finger pans from the touchscreen pan recognizer
        self._zooms = ZoomStream(cfg)  # pinch zoom from the touchscreen magnification recognizer
        self._pan_where = (0.0, 0.0, 0)
        self._zoom_where = (0.0, 0.0, 0)
        self.recognizer_active = False   # the recognizer, not translate events, drives pan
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

    @property
    def design(self) -> bool:
        return self._design

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_product(self, product_type: str) -> list:
        """Called on every activation event and polled about once a second, so it resets the
        gesture state only when leaving Design (not on every call outside it)."""
        design = product_type == DESIGN_PRODUCT_TYPE
        closing = self.reset() if self._design and not design else []
        self._design = design
        return closing

    def reset(self) -> list:
        out = ((self._apply(self._machine.reset(), None) or []) + self._pan_out(self._pans.reset())
               + self._zoom_out(self._zooms.reset()))
        self._release_template()
        self._scroll_over = None
        self._two_over = None
        return out or []

    def end_recognizer_streams(self) -> list:
        """Close an open recognizer pan or zoom (before the recognizers move to another view or
        come off it mid-gesture, so Fusion is not left mid-scroll or mid-magnify)."""
        return self._pan_out(self._pans.reset()) + self._zoom_out(self._zooms.reset())

    def tick(self, now: float) -> list:
        acts = self._machine.tick(now)
        if not acts:
            return []
        out = self._apply(acts, None) or []
        self._release_template()
        self._two_over = None
        return out

    # -- pan recognizer -----------------------------------------------------------
    def wants_recognizers(self) -> bool:
        """Attached recognizers stop macOS sending its own pinch events, so they belong on the
        canvas only while touch navigation is active."""
        return self._enabled and self._design

    def on_pan(self, state: int, dx: float, dy: float, x: float, y: float, window_number: int) -> list:
        """A step from the touchscreen pan recognizer (touch.panrec)."""
        if self.cfg.debug_log:
            self._log_line("RECPAN-IN st=%d d=(%.2f,%.2f) enabled=%s design=%s"
                           % (state, dx, dy, self._enabled, self._design))
        if not self._enabled or not self._design:
            return []
        if state == 1:
            self._gesture_start()
            self._pans.set_config(self.cfg)
        self._pan_where = (x, y, window_number)
        acts = self._pans.feed(state, dx, dy)
        if self.cfg.debug_log:
            self._log_line("RECPAN st=%d d=(%.2f,%.2f) at=(%.0f,%.0f) win=%d -> %s"
                          % (state, dx, dy, x, y, window_number, acts))
        return self._pan_out(acts)

    def on_zoom(self, state: int, dmag: float, x: float, y: float, window_number: int) -> list:
        """A step from the touchscreen magnification recognizer (touch.panrec)."""
        if self.cfg.debug_log:
            self._log_line("RECZOOM-IN st=%d m=%.4f enabled=%s design=%s"
                           % (state, dmag, self._enabled, self._design))
        if not self._enabled or not self._design:
            return []
        if state == 1:
            self._gesture_start()
            self._zooms.set_config(self.cfg)
        self._zoom_where = (x, y, window_number)
        acts = self._zooms.feed(state, dmag)
        if self.cfg.debug_log:
            self._log_line("RECZOOM st=%d m=%.4f at=(%.0f,%.0f) -> %s" % (state, dmag, x, y, acts))
        return self._zoom_out(acts)

    def _zoom_out(self, acts: list) -> list:
        x, y, number = self._zoom_where
        return [(synth.magnify_at(x, y, number, a.magnification, cg132_for(a.phase)), False) for a in acts]

    def _pan_out(self, acts: list) -> list:
        x, y, number = self._pan_where
        return [(synth.pan_scroll_at(x, y, number, a.dx, a.dy, a.phase), False) for a in acts]

    # -- per event --------------------------------------------------------------
    def handle(self, nsevent: int, ev_type: int):
        if not self._enabled or not self._design or ev_type not in CANDIDATE_TYPES:
            return None
        f = read_facts(nsevent, ev_type, True)
        if self.cfg.debug_log:
            self._log_raw(nsevent, f)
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
            return self._handle_two_finger(nsevent, f)

        acts = self._machine.feed(f)
        out = self._apply(acts, nsevent)
        self._debug(f, acts, out)
        return out

    def _handle_two_finger(self, nsevent: int, f: EventFacts):
        if self.recognizer_active and f.kind == TRANSLATE:
            f = dataclasses.replace(f, dx=0.0, dy=0.0)   # the pan recognizer handles pan
        return self._handle_two_finger_facts(nsevent, f)

    def _handle_two_finger_facts(self, nsevent: int, f: EventFacts):
        """Two-finger gestures. The first events of a gesture can carry the pointer's previous
        position, so "over the canvas?" is re-checked on every event until the gesture locks to
        pan or zoom, and the answer at that moment decides the whole gesture."""
        pending = []
        if self._two_over is None or f.timestamp - self._two_last_ts > self.cfg.gesture_timeout_s:
            # A pause: close the gesture as a timeout (not a reset) so that, if this event
            # continues it (phase Changed), the open pan/zoom streams resume straight away.
            closing = self._machine.tick(f.timestamp) + self._machine.reset()
            if self._two_over is True:      # close a stale remapped gesture first
                pending = self._apply(closing, None) or []
            self._release_template()
            self._gesture_start()
            self._two_over = "pending"
        self._two_last_ts = f.timestamp
        ending = f.phase in (PH_ENDED, PH_CANCELLED)

        if self._two_over == "pending":
            over = is_over_canvas(nsevent, self._viewport_px())
            if over:
                self._set_template(nsevent)
            acts = self._machine.feed(f)
            if acts and over:
                self._two_over = True
                out = pending + (self._apply(acts, nsevent) or [])
            elif acts:                      # locked while not over the canvas: leave it alone
                self._two_over = False
                self._machine.reset()
                self._release_template()
                out = pending + [(nsevent, False)] if pending else None
            else:
                out = pending + [] if over else (pending + [(nsevent, False)] if pending else None)
            if ending:
                self._end_two_finger()
            self._debug(f, acts, out, over)
            return out

        if self._two_over is False:
            if ending:
                self._end_two_finger()
            self._debug(f, [], None)
            return None

        self._set_template(nsevent)
        acts = self._machine.feed(f)
        out = self._apply(acts, nsevent)
        if ending:
            self._end_two_finger()
        self._debug(f, acts, out)
        return out

    def _end_two_finger(self) -> None:
        # The machine already saw the ending event (feed) or was reset; only local state remains.
        self._release_template()
        self._two_over = None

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

    def log_error(self, msg: str) -> None:
        """Errors are always written to debug.log, whatever debug_log says (they are rare: the
        hook turns itself off after a burst)."""
        self._log_line("ERROR " + msg)

    def log_state(self, msg: str) -> None:
        """State changes (product, hook, recognizers) are always written: they are rare and are
        what tells "touch stopped working" apart from a gesture-handling bug."""
        self._log_line("STATE " + msg)

    def _log_line(self, msg: str) -> None:
        try:
            with open(DEBUG_LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write("EXP %s\n" % msg)
        except OSError:
            pass

    def _log_raw(self, nsevent: int, f: EventFacts) -> None:
        """debug_log: every candidate event before the touchscreen test, with what the canvas
        hit test sees at the start of a scroll (diagnoses "touch does nothing")."""
        try:
            extra = ""
            if f.kind != SCROLL or (f.momentum_phase == 0 and f.phase in (PH_BEGAN, PH_MAY_BEGIN)):
                extra = " " + describe_hit(nsevent, self._viewport_px())
            self._log_line("RAW %.3f %s ph=%d mom=%d pid=%d own=%d ids=%s d=(%.2f,%.2f) mag=%.4f%s" % (
                f.timestamp, f.kind, f.phase, f.momentum_phase, f.source_pid, self._pid, f.device_ids,
                f.dx, f.dy, f.magnification, extra))
        except Exception:
            pass

    def _debug(self, f: EventFacts, acts: list, out=None, over=None) -> None:
        if not self.cfg.debug_log:
            return
        try:
            sent = []
            for ev, force in out or []:
                t = objc.send_ulong(ev, objc.sel("type"))
                c = objc.send_id(ev, objc.sel("CGEvent"))
                desc = "t=%d win=%s ts=%.3f" % (t, "y" if objc.send_id(ev, objc.sel("window")) else "n",
                                                objc.send_double(ev, objc.sel("timestamp")))
                if t == 22:
                    desc += " ph=%d d=(%.1f,%.1f) cg99=%d" % (
                        objc.send_ulong(ev, objc.sel("phase")),
                        objc.send_double(ev, objc.sel("scrollingDeltaX")),
                        objc.send_double(ev, objc.sel("scrollingDeltaY")),
                        objc.cg_get_int(c, 99) if c else -1)
                sent.append(desc + (" SHIFT" if force else ""))
            with open(DEBUG_LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write("%.3f %s ph=%d mom=%d d=(%.2f,%.2f) mag=%.4f over=%s -> %s => %s\n" % (
                    f.timestamp, f.kind, f.phase, f.momentum_phase, f.dx, f.dy,
                    f.magnification, over, acts, sent if out is not None else "PASS"))
        except Exception:
            pass
