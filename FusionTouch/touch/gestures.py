"""Gesture state machine: touchscreen EventFacts in, rewrite actions out (no native code).

- One-finger drag (scroll, incl. momentum)  -> ShiftedScroll  (Fusion orbits)
- Two-finger gesture (translate/magnify/rotate) is arbitrated once per gesture:
  pan  -> translate becomes PanScroll; magnify/rotate dropped
  zoom -> magnify becomes ScaledMagnify; translate/rotate dropped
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


_IDLE, _UNDECIDED, _PAN, _ZOOM = "idle", "undecided", "pan", "zoom"
_TWO_FINGER = (TRANSLATE, MAGNIFY, ROTATE)


class GestureMachine:
    def __init__(self, cfg: Config):
        self._pending_cfg = cfg
        self._cfg = cfg
        self._state = _IDLE
        self._start_ts = 0.0
        self._last_ts = 0.0
        self._tx = self._ty = self._mag = 0.0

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
        self._state = _UNDECIDED
        self._start_ts = ts
        self._tx = self._ty = self._mag = 0.0

    def _pan_scale(self) -> float:
        # Scroll deltas are the negated finger translation: verified in Fusion, this makes the
        # model follow the fingers. pan_invert flips it.
        return -self._cfg.pan_speed * (-1.0 if self._cfg.pan_invert else 1.0)

    def _arbitrate(self, f: EventFacts) -> list:
        if f.kind == TRANSLATE:
            self._tx += f.dx
            self._ty += f.dy
        elif f.kind == MAGNIFY:
            self._mag += f.magnification
        pan_ratio = math.hypot(self._tx, self._ty) / self._cfg.pan_lock_px
        zoom_ratio = abs(self._mag) / self._cfg.zoom_lock
        if pan_ratio >= 1.0 or zoom_ratio >= 1.0:
            choice = _PAN if pan_ratio >= zoom_ratio else _ZOOM
        elif f.timestamp - self._start_ts >= self._cfg.max_undecided_s and (pan_ratio or zoom_ratio):
            choice = _PAN if pan_ratio >= zoom_ratio else _ZOOM
        else:
            return []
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
        if state == _PAN:
            return [PanScroll(0.0, 0.0, PH_ENDED)]
        if state == _ZOOM:
            return [ScaledMagnify(0.0, PH_ENDED)]
        return []
