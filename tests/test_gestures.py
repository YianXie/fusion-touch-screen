import os

import pytest

from logparse import parse_log
from touch.config import Config
from touch.facts import (EventFacts, MAGNIFY, PH_BEGAN, PH_CHANGED, PH_ENDED, ROTATE, SCROLL,
                         TRANSLATE)
from touch.gestures import GestureMachine, PanScroll, ScaledMagnify, ShiftedScroll

PID = 17587
LOG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "docs", "research", "touch-probe", "run2-full-fields.log")


def facts(kind, phase=PH_CHANGED, dx=0.0, dy=0.0, mag=0.0, ts=0.0, mom=0):
    return EventFacts(kind, phase, mom, dx, dy, mag, 0, PID, (0, 0, 0), ts, True)


def test_scroll_becomes_shifted_scroll_with_orbit_speed():
    m = GestureMachine(Config())
    assert m.feed(facts(SCROLL, PH_BEGAN, dy=2)) == [ShiftedScroll(1.5)]
    assert m.feed(facts(SCROLL, 0, dy=2, mom=4)) == [ShiftedScroll(1.5)]


T = 0.13  # just past Config.min_decide_s
EX = Config(simultaneous=False)  # pick-one (exclusive) pan-or-zoom mode


def lock_pan(m, ts=0.0, dx=10.0):
    m.feed(facts(TRANSLATE, PH_BEGAN, dx=dx, ts=ts))
    return m.feed(facts(TRANSLATE, PH_CHANGED, dx=0.0, ts=ts + T))


def test_translate_locks_pan_and_emits_began_with_accumulated_delta():
    # pan scroll deltas are the negated translation: verified in Fusion (content follows fingers)
    m = GestureMachine(EX)
    assert m.feed(facts(TRANSLATE, PH_BEGAN, dx=3, ts=0.00)) == []
    assert m.feed(facts(TRANSLATE, PH_CHANGED, dx=4, ts=0.05)) == []      # too early to decide
    assert m.feed(facts(TRANSLATE, PH_CHANGED, dx=1, ts=T)) == [PanScroll(-12.0, 0.0, PH_BEGAN)]
    assert m.feed(facts(TRANSLATE, PH_CHANGED, dx=2, ts=T + 0.01)) == [PanScroll(-3.0, 0.0, PH_CHANGED)]


def test_magnify_locks_zoom():
    m = GestureMachine(EX)
    assert m.feed(facts(MAGNIFY, PH_BEGAN, mag=0.5, ts=0.00)) == []       # landing spike ignored
    assert m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.02, ts=0.05)) == []
    out = m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.02, ts=T))              # 8 pt spread, no translation
    assert len(out) == 1 and out[0].phase == PH_BEGAN
    assert out[0].magnification == pytest.approx(0.06)                   # (0.02+0.02) * 1.5
    assert m.feed(facts(TRANSLATE, PH_CHANGED, dx=5, ts=T + 0.01)) == []
    later = m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.01, ts=T + 0.02))
    assert later == [ScaledMagnify(pytest.approx(0.015), PH_CHANGED)]


def test_pinch_with_midpoint_drift_locks_zoom():
    m = GestureMachine(EX)
    out = []
    for i in range(20):  # 8 ms apart; spread 0.01 (=2 pt) vs drift 3 pt per event pair
        ts = i * 0.008
        out += m.feed(facts(MAGNIFY, PH_BEGAN if i == 0 else PH_CHANGED, mag=0.01, ts=ts))
        out += m.feed(facts(TRANSLATE, PH_BEGAN if i == 0 else PH_CHANGED, dx=3.0, ts=ts + 0.001))
    assert out and isinstance(out[0], ScaledMagnify)


def test_landing_magnify_spike_does_not_lock_zoom():
    m = GestureMachine(EX)
    m.feed(facts(MAGNIFY, PH_BEGAN, mag=0.08, ts=0.00))
    m.feed(facts(TRANSLATE, PH_BEGAN, dx=5, dy=5, ts=0.01))
    out = m.feed(facts(TRANSLATE, PH_CHANGED, dx=1, ts=T))
    assert out and isinstance(out[0], PanScroll)


def test_pan_with_magnify_jitter_locks_pan():
    m = GestureMachine(EX)
    out = []
    for i in range(20):  # 8 ms apart; jitter 0.002 (=0.4 pt) vs drag 2.5 pt per event pair
        ts = i * 0.008
        out += m.feed(facts(MAGNIFY, PH_BEGAN if i == 0 else PH_CHANGED, mag=0.002 * (-1) ** i, ts=ts))
        out += m.feed(facts(TRANSLATE, PH_BEGAN if i == 0 else PH_CHANGED, dx=2.5, ts=ts + 0.001))
    assert out and isinstance(out[0], PanScroll)


def test_pan_locked_drops_magnify_and_rotate():
    m = GestureMachine(EX)
    lock_pan(m)
    assert m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.5, ts=0.2)) == []
    assert m.feed(facts(ROTATE, PH_CHANGED, ts=0.21)) == []


def test_end_phase_closes_pan():
    m = GestureMachine(EX)
    lock_pan(m)
    assert m.feed(facts(TRANSLATE, PH_ENDED, ts=0.2)) == [PanScroll(0.0, 0.0, PH_ENDED)]
    assert m.feed(facts(TRANSLATE, PH_BEGAN, dx=1, ts=0.5)) == []   # fresh undecided gesture


def test_end_while_undecided_emits_nothing():
    m = GestureMachine(EX)
    m.feed(facts(TRANSLATE, PH_BEGAN, dx=1, ts=0.0))
    assert m.feed(facts(TRANSLATE, PH_ENDED, ts=0.01)) == []


def test_pan_timeout_emits_ended_scroll():
    m = GestureMachine(EX)
    lock_pan(m, ts=1.0)                     # last event at 1.13
    assert m.tick(1.3) == []
    assert m.tick(1.5) == [PanScroll(0.0, 0.0, PH_ENDED)]
    assert m.tick(1.7) == []


def test_zoom_timeout_emits_ended_magnify():
    m = GestureMachine(EX)
    m.feed(facts(MAGNIFY, PH_BEGAN, mag=0.1, ts=1.0))
    m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.1, ts=1.0 + T))
    assert m.tick(1.6) == [ScaledMagnify(0.0, PH_ENDED)]


def test_reset_mid_pan_emits_ended_scroll():
    m = GestureMachine(EX)
    lock_pan(m)
    assert m.reset() == [PanScroll(0.0, 0.0, PH_ENDED)]
    assert m.reset() == []


def test_reset_idle_returns_empty():
    assert GestureMachine(EX).reset() == []


def test_undecided_timeout_picks_dominant_motion():
    m = GestureMachine(EX)
    out = []
    for i in range(6):  # 0.0 .. 0.25 s; tiny motion that never reaches 6 pt, spread dominates
        out += m.feed(facts(TRANSLATE, PH_BEGAN if i == 0 else PH_CHANGED, dx=0.2, ts=i * 0.05))
        out += m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.004, ts=i * 0.05 + 0.01))
    assert out and isinstance(out[0], ScaledMagnify) and out[0].phase == PH_BEGAN


def test_pan_invert_flips_sign():
    m = GestureMachine(Config(pan_invert=True, simultaneous=False))
    m.feed(facts(TRANSLATE, PH_BEGAN, dx=10, dy=-2, ts=0.0))
    assert m.feed(facts(TRANSLATE, PH_CHANGED, ts=T)) == [PanScroll(15.0, -3.0, PH_BEGAN)]


def test_rotate_alone_never_outputs():
    m = GestureMachine(Config())
    assert m.feed(facts(ROTATE, PH_BEGAN, ts=0.0)) == []
    assert m.feed(facts(ROTATE, PH_CHANGED, ts=0.3)) == []


def test_set_config_applies_at_next_gesture():
    m = GestureMachine(EX)
    lock_pan(m)
    m.set_config(Config(pan_speed=2.0, simultaneous=False))
    assert m.feed(facts(TRANSLATE, PH_CHANGED, dx=1, ts=0.2)) == [PanScroll(-1.5, 0.0, PH_CHANGED)]
    m.feed(facts(TRANSLATE, PH_ENDED, ts=0.21))
    assert lock_pan(m, ts=1.0) == [PanScroll(-20.0, 0.0, PH_BEGAN)]


def _locks(a, b):
    m = GestureMachine(EX)
    locks = []
    for e in parse_log(LOG, PID):
        if not (a <= e.timestamp < b) or e.kind == SCROLL:
            continue
        m.tick(e.timestamp)
        for act in m.feed(e):
            if getattr(act, "phase", None) == PH_BEGAN:
                locks.append("pan" if isinstance(act, PanScroll) else "zoom")
    return locks


def test_fixture_two_finger_drag_locks_pan():
    locks = _locks(17, 26)
    assert locks and all(x == "pan" for x in locks)


def test_fixture_pinch_locks_zoom():
    locks = _locks(30, 42)
    assert locks and locks.count("zoom") / len(locks) >= 0.8


DEBUG_LOG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "docs", "research", "touch-probe", "run3-pan-session-debug.log")


def _debug_facts(path=None):
    """Parse FusionTouch debug.log lines: '<ts> <kind> ph=<n> mom=<n> d=(x,y) mag=<m> ...'."""
    import re
    out = []
    for line in open(path or DEBUG_LOG, encoding="utf-8"):
        m = re.match(r"([\d.]+) (\w+) ph=(\d+) mom=(\d+) d=\((-?[\d.]+),(-?[\d.]+)\) mag=(-?[\d.]+)", line)
        if m:
            ts, kind, ph, mom, dx, dy, mag = m.groups()
            out.append(EventFacts(kind, int(ph), int(mom), float(dx), float(dy), float(mag), 0, PID,
                                  (0, 0, 0), float(ts), True))
    return out


def test_fixture_user_pan_session_locks_pan():
    """Session where the user made only two-finger drags (2026-11-28); every gesture must pan."""
    m = GestureMachine(EX)
    locks = []
    for e in _debug_facts():
        if e.kind == SCROLL:
            continue
        m.tick(e.timestamp)
        for act in m.feed(e):
            if getattr(act, "phase", None) == PH_BEGAN:
                locks.append("pan" if isinstance(act, PanScroll) else "zoom")
    assert len(locks) >= 15 and all(x == "pan" for x in locks), locks


# ---- simultaneous mode (default): two fingers pan and zoom at the same time ----------------

def test_simultaneous_translate_pans_immediately():
    m = GestureMachine(Config())
    assert m.feed(facts(TRANSLATE, PH_BEGAN, dx=3, ts=0.0)) == []          # 3 pt < 6 pt dead zone
    assert m.feed(facts(TRANSLATE, PH_CHANGED, dx=4, ts=0.01)) == [PanScroll(-10.5, 0.0, PH_BEGAN)]
    assert m.feed(facts(TRANSLATE, PH_CHANGED, dx=2, ts=0.02)) == [PanScroll(-3.0, 0.0, PH_CHANGED)]


def test_simultaneous_magnify_jitter_inside_dead_zone_does_not_zoom():
    m = GestureMachine(Config())
    out = []
    for i in range(10):
        out += m.feed(facts(MAGNIFY, PH_BEGAN if i == 0 else PH_CHANGED, mag=0.01 * (-1) ** i, ts=i * 0.01))
    assert out == []


def test_simultaneous_pinch_engages_zoom_without_jump():
    m = GestureMachine(Config())
    assert m.feed(facts(MAGNIFY, PH_BEGAN, mag=0.5, ts=0.00)) == []         # landing spike ignored
    assert m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.05, ts=0.01)) == []      # 10 pt < 15 pt
    out = m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.05, ts=0.02))             # 20 pt: engage
    assert out == [ScaledMagnify(pytest.approx(0.075), PH_BEGAN)]           # only this event's amount
    assert m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.01, ts=0.03)) == [ScaledMagnify(pytest.approx(0.015), PH_CHANGED)]


def test_simultaneous_pan_and_zoom_together_and_both_end():
    m = GestureMachine(Config())
    m.feed(facts(TRANSLATE, PH_BEGAN, dx=10, ts=0.0))
    m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.1, ts=0.01))
    assert m.feed(facts(TRANSLATE, PH_CHANGED, dx=2, ts=0.02)) == [PanScroll(-3.0, 0.0, PH_CHANGED)]
    assert m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.02, ts=0.03)) == [ScaledMagnify(pytest.approx(0.03), PH_CHANGED)]
    assert m.feed(facts(ROTATE, PH_CHANGED, ts=0.04)) == []
    end = m.feed(facts(TRANSLATE, PH_ENDED, ts=0.05))
    assert end == [PanScroll(0.0, 0.0, PH_ENDED), ScaledMagnify(0.0, PH_ENDED)]
    assert m.feed(facts(TRANSLATE, PH_BEGAN, dx=1, ts=0.5)) == []           # fresh gesture


def test_simultaneous_timeout_and_reset_close_open_streams():
    m = GestureMachine(Config())
    m.feed(facts(TRANSLATE, PH_BEGAN, dx=10, ts=1.0))
    assert m.tick(1.5) == [PanScroll(0.0, 0.0, PH_ENDED)]
    m.feed(facts(MAGNIFY, PH_BEGAN, mag=0.0, ts=2.0))
    m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.1, ts=2.01))
    assert m.reset() == [ScaledMagnify(0.0, PH_ENDED)]
    assert m.reset() == []


RUN4 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "docs", "research", "touch-probe", "run4-mixed-session-debug.log")


def _engagements(evs):
    """Per gesture (gap > 0.3 s): did pan / zoom engage? Also returns total |zoom| per gesture."""
    m = GestureMachine(Config())
    gestures, cur, last = [], None, None
    for e in evs:
        if e.kind == SCROLL:
            continue
        if last is None or e.timestamp - last > 0.3:
            cur = {"pan": False, "zoom": False, "spread": 0.0, "moved": 0.0}
            gestures.append(cur)
        last = e.timestamp
        if e.kind == MAGNIFY and e.phase != PH_BEGAN:
            cur["spread"] += abs(e.magnification)
        if e.kind == TRANSLATE:
            cur["moved"] += abs(e.dx) + abs(e.dy)
        m.tick(e.timestamp)
        for act in m.feed(e):
            if getattr(act, "phase", None) == PH_BEGAN:
                cur["pan" if isinstance(act, PanScroll) else "zoom"] = True
    return gestures


def test_simultaneous_fixture_every_drag_pans():
    drags = [g for g in _engagements(_debug_facts()) if g["moved"] >= 10]   # skip accidental taps
    assert len(drags) >= 15 and all(g["pan"] for g in drags)


def test_simultaneous_fixture_every_pinch_zooms():
    probe = [e for e in parse_log(LOG, PID) if 30 <= e.timestamp < 42]
    run4 = _engagements(_debug_facts(RUN4))
    pinches = _engagements(probe) + [g for g in run4 if g["spread"] * 200 >= 90]
    assert len(pinches) >= 9 and all(g["zoom"] for g in pinches)
