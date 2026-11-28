"""Gesture state machine: touchscreen EventFacts in, rewrite actions out (no native code).

- One-finger drag (scroll, incl. momentum)  -> ShiftedScroll  (Fusion orbits)
- Two-finger gesture (translate/magnify/rotate):
  simultaneous (default): translate pans as soon as it passes pan_lock_px, and magnify zooms
    once the finger-spread change passes zoom_engage_pts (no jump: the dead zone is dropped)
  exclusive: arbitrated once per gesture into pan OR zoom
  rotate is always dropped.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .config import Config
from .facts import (EventFacts, MAGNIFY, PH_BEGAN, PH_CANCELLED, PH_CHANGED, PH_ENDED, ROTATE,
                    SCROLL, TRANSLATE)


@dataclass(frozen=True)
class PassThrough:
    pass


@dataclass(frozen=True)
class Drop:
    pass


@dataclass(frozen=True)
class ShiftedScroll:
    scale: float


@dataclass(frozen=True)
class ScaledMagnify:
    magnification: float
    phase: int


@dataclass(frozen=True)
class PanScroll:
    dx: float
    dy: float
    phase: int


_IDLE, _UNDECIDED, _PAN, _ZOOM, _SIMUL = "idle", "undecided", "pan", "zoom", "simul"
# Magnification -> approximate finger-spread change in points (two fingers ~200 pt apart), so
# pinch and drag evidence are compared in the same unit.
ZOOM_PTS_PER_UNIT = 200.0
_TWO_FINGER = (TRANSLATE, MAGNIFY, ROTATE)


class GestureMachine:
    def __init__(self, cfg: Config):
        self._pending_cfg = cfg
        self._cfg = cfg
        self._state = _IDLE
        self._start_ts = 0.0
        self._last_ts = 0.0
        self._tx = self._ty = self._mag = 0.0
        self._panning = self._zooming = False

    def set_config(self, cfg: Config) -> None:
        self._pending_cfg = cfg
        if self._state == _IDLE:
            self._cfg = cfg

    # -- public API ---------------------------------------------------------
    def feed(self, f: EventFacts) -> list:
        if f.kind == SCROLL:
            return [ShiftedScroll(self._cfg.orbit_speed)]
        if f.kind not in _TWO_FINGER:
            return [PassThrough()]

        if self._state == _IDLE:
            self._begin(f.timestamp)
        self._last_ts = f.timestamp
        ending = f.phase in (PH_ENDED, PH_CANCELLED)

        if self._state == _SIMUL:
            return self._end() if ending else self._simultaneous(f)
        if self._state == _UNDECIDED:
            out = self._arbitrate(f)
            if ending:
                out += self._end()
            return out
        if ending:
            return self._end()
        return self._locked(f)

    def tick(self, now: float) -> list:
        if self._state != _IDLE and now - self._last_ts > self._cfg.gesture_timeout_s:
            return self._end()
        return []

    def reset(self) -> list:
        return self._end() if self._state != _IDLE else []

    # -- internals ----------------------------------------------------------
    def _begin(self, ts: float) -> None:
        self._cfg = self._pending_cfg
        self._state = _SIMUL if self._cfg.simultaneous else _UNDECIDED
        self._start_ts = ts
        self._tx = self._ty = self._mag = 0.0
        self._panning = self._zooming = False

    def _simultaneous(self, f: EventFacts) -> list:
        s = self._pan_scale()
        if f.kind == TRANSLATE:
            if self._panning:
                return [PanScroll(f.dx * s, f.dy * s, PH_CHANGED)]
            self._tx += f.dx
            self._ty += f.dy
            if math.hypot(self._tx, self._ty) >= self._cfg.pan_lock_px:
                self._panning = True
                return [PanScroll(self._tx * s, self._ty * s, PH_BEGAN)]
            return []
        if f.kind == MAGNIFY and f.phase != PH_BEGAN:   # Began magnify = landing spike
            if self._zooming:
                return [ScaledMagnify(f.magnification * self._cfg.zoom_speed, PH_CHANGED)]
            self._mag += f.magnification
            if abs(self._mag) * ZOOM_PTS_PER_UNIT >= self._cfg.zoom_engage_pts:
                self._zooming = True
                return [ScaledMagnify(f.magnification * self._cfg.zoom_speed, PH_BEGAN)]
        return []

    def _pan_scale(self) -> float:
        # Scroll deltas are the negated finger translation: verified in Fusion, this makes the
        # model follow the fingers. pan_invert flips it.
        return -self._cfg.pan_speed * (-1.0 if self._cfg.pan_invert else 1.0)

    def _arbitrate(self, f: EventFacts) -> list:
        if f.kind == TRANSLATE:
            self._tx += f.dx
            self._ty += f.dy
        elif f.kind == MAGNIFY and f.phase != PH_BEGAN:
            # the Began magnify is a landing spike from the fingers touching down: ignore it
            self._mag += f.magnification
        pan_pts = math.hypot(self._tx, self._ty)
        zoom_pts = abs(self._mag) * ZOOM_PTS_PER_UNIT
        elapsed = f.timestamp - self._start_ts
        # Thresholds tuned on recorded gestures (docs/research/touch-probe/): pinches move the
        # finger midpoint too, so zoom wins on spread change relative to translation.
        ready = elapsed >= self._cfg.min_decide_s and max(pan_pts, zoom_pts) >= self._cfg.pan_lock_px
        timed_out = elapsed >= self._cfg.max_undecided_s and (pan_pts or zoom_pts)
        if not (ready or timed_out):
            return []
        choice = _ZOOM if zoom_pts >= self._cfg.zoom_share * pan_pts else _PAN
        self._state = choice
        if choice == _PAN:
            s = self._pan_scale()
            return [PanScroll(self._tx * s, self._ty * s, PH_BEGAN)]
        return [ScaledMagnify(self._mag * self._cfg.zoom_speed, PH_BEGAN)]

    def _locked(self, f: EventFacts) -> list:
        if self._state == _PAN and f.kind == TRANSLATE:
            s = self._pan_scale()
            return [PanScroll(f.dx * s, f.dy * s, PH_CHANGED)]
        if self._state == _ZOOM and f.kind == MAGNIFY:
            return [ScaledMagnify(f.magnification * self._cfg.zoom_speed, f.phase or PH_CHANGED)]
        return []

    def _end(self) -> list:
        state = self._state
        self._state = _IDLE
        self._cfg = self._pending_cfg
        if state == _SIMUL:
            out = []
            if self._panning:
                out.append(PanScroll(0.0, 0.0, PH_ENDED))
            if self._zooming:
                out.append(ScaledMagnify(0.0, PH_ENDED))
            self._panning = self._zooming = False
            return out
        if state == _PAN:
            return [PanScroll(0.0, 0.0, PH_ENDED)]
        if state == _ZOOM:
            return [ScaledMagnify(0.0, PH_ENDED)]
        return []
