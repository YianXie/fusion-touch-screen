"""Build the replacement NSEvents FusionTouch dispatches instead of touchscreen events.

Field facts (docs/research/spike-results.md):
- scroll: 93/94 fixed-point deltas (double), 96/97 point deltas (int), 99 scroll phase,
  88 continuous. Never write 11/12 (CG recomputes 93-97 from them).
- magnify: CG type 29, subtype 110 = 8; 113 holds the magnification (114-118/164 alias it);
  132 gesture phase.
"""
from __future__ import annotations

import math

from . import objc
from .facts import PH_BEGAN, PH_CANCELLED, PH_CHANGED, PH_ENDED, PH_MAY_BEGIN

SHIFT = 0x20000  # kCGEventFlagMaskShift

# NSEventPhase -> CG scroll phase (field 99)
_SCROLL_PHASE = {PH_BEGAN: 1, PH_CHANGED: 2, PH_ENDED: 4, PH_CANCELLED: 8, PH_MAY_BEGIN: 128}


def _round_keep_sign(v: float) -> int:
    """Round half away from zero; a non-zero input never becomes 0."""
    if v == 0:
        return 0
    r = int(math.floor(abs(v) + 0.5)) or 1
    return r if v > 0 else -r


def _wrap(cgev: int) -> int:
    try:
        return objc.ns_from_cg(cgev)
    finally:
        objc.cg_release(cgev)


def _cg_of(nsevent: int) -> int:
    return objc.send_id(nsevent, objc.sel("CGEvent"))


def shifted_scroll(nsevent: int, scale: float) -> int:
    c = objc.cg_copy(_cg_of(nsevent))
    objc.cg_set_flags(c, objc.cg_flags(c) | SHIFT)
    for f in (93, 94):
        objc.cg_set_double(c, f, objc.cg_get_double(c, f) * scale)
    for f in (96, 97):
        v = objc.cg_get_int(c, f)
        if v:
            objc.cg_set_int(c, f, _round_keep_sign(v * scale))
    return _wrap(c)


def scaled_magnify(nsevent: int, magnification: float, phase_cg132: int) -> int:
    c = objc.cg_copy(_cg_of(nsevent))
    objc.cg_set_type(c, 29)
    objc.cg_set_int(c, 110, 8)
    objc.cg_set_double(c, 113, magnification)
    objc.cg_set_int(c, 132, phase_cg132)
    return _wrap(c)


def magnify_at(x: float, y: float, window_number: int, magnification: float, phase_cg132: int) -> int:
    """A pinch (magnify) event at a global (top-left origin) location, aimed at a window."""
    c = objc.cg_create(29)
    objc.cg_set_int(c, 110, 8)
    objc.cg_set_double(c, 113, magnification)
    objc.cg_set_int(c, 132, phase_cg132)
    objc.cg_set_location(c, x, y)
    objc.cg_set_int(c, 51, window_number)
    return _wrap(c)


def _pan_cg(dx: float, dy: float, phase: int) -> int:
    c = objc.cg_create(22)
    objc.cg_set_int(c, 88, 1)
    objc.cg_set_int(c, 99, _SCROLL_PHASE.get(phase, 2))
    objc.cg_set_int(c, 96, _round_keep_sign(dy))
    objc.cg_set_int(c, 97, _round_keep_sign(dx))
    objc.cg_set_double(c, 93, dy / 10.0)
    objc.cg_set_double(c, 94, dx / 10.0)
    return c


def pan_scroll_at(x: float, y: float, window_number: int, dx: float, dy: float, phase: int) -> int:
    """A pan scroll at a global (top-left origin) location, aimed at a window by number."""
    c = _pan_cg(dx, dy, phase)
    objc.cg_set_location(c, x, y)
    objc.cg_set_int(c, 51, window_number)
    return _wrap(c)


def pan_scroll(template_nsevent: int, dx: float, dy: float, phase: int) -> int:
    t = _cg_of(template_nsevent)
    c = _pan_cg(dx, dy, phase)
    if t:
        x, y = objc.cg_location(t)
        objc.cg_set_location(c, x, y)
        objc.cg_set_int(c, 51, objc.cg_get_int(t, 51))
        objc.cg_set_timestamp(c, objc.cg_timestamp(t))
    return _wrap(c)

