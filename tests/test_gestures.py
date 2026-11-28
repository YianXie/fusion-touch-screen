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


def test_translate_locks_pan_and_emits_began_with_accumulated_delta():
    # pan scroll deltas are the negated translation: verified in Fusion (content follows fingers)
    m = GestureMachine(Config())
    assert m.feed(facts(TRANSLATE, PH_BEGAN, dx=3, ts=0.00)) == []
    assert m.feed(facts(TRANSLATE, PH_CHANGED, dx=4, ts=0.01)) == [PanScroll(-10.5, 0.0, PH_BEGAN)]
    assert m.feed(facts(TRANSLATE, PH_CHANGED, dx=2, ts=0.02)) == [PanScroll(-3.0, 0.0, PH_CHANGED)]


def test_magnify_locks_zoom():
    m = GestureMachine(Config())
    assert m.feed(facts(MAGNIFY, PH_BEGAN, mag=0.02, ts=0.00)) == []
    out = m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.02, ts=0.01))
    assert len(out) == 1 and out[0].phase == PH_BEGAN
    assert out[0].magnification == pytest.approx(0.06)
    assert m.feed(facts(TRANSLATE, PH_CHANGED, dx=5, ts=0.02)) == []
    later = m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.01, ts=0.03))
    assert later == [ScaledMagnify(pytest.approx(0.015), PH_CHANGED)]


def test_pan_locked_drops_magnify_and_rotate():
    m = GestureMachine(Config())
    m.feed(facts(TRANSLATE, PH_BEGAN, dx=10, ts=0.0))
    assert m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.5, ts=0.01)) == []
    assert m.feed(facts(ROTATE, PH_CHANGED, ts=0.02)) == []


def test_end_phase_closes_pan():
    m = GestureMachine(Config())
    m.feed(facts(TRANSLATE, PH_BEGAN, dx=10, ts=0.0))
    assert m.feed(facts(TRANSLATE, PH_ENDED, ts=0.1)) == [PanScroll(0.0, 0.0, PH_ENDED)]
    # next event starts a fresh undecided gesture
    assert m.feed(facts(TRANSLATE, PH_BEGAN, dx=1, ts=0.5)) == []


def test_end_while_undecided_emits_nothing():
    m = GestureMachine(Config())
    m.feed(facts(TRANSLATE, PH_BEGAN, dx=1, ts=0.0))
    assert m.feed(facts(TRANSLATE, PH_ENDED, ts=0.01)) == []


def test_pan_timeout_emits_ended_scroll():
    m = GestureMachine(Config())
    m.feed(facts(TRANSLATE, PH_BEGAN, dx=10, ts=1.0))
    assert m.tick(1.2) == []
    assert m.tick(1.4) == [PanScroll(0.0, 0.0, PH_ENDED)]
    assert m.tick(1.6) == []


def test_zoom_timeout_emits_ended_magnify():
    m = GestureMachine(Config())
    m.feed(facts(MAGNIFY, PH_BEGAN, mag=0.1, ts=1.0))
    assert m.tick(1.5) == [ScaledMagnify(0.0, PH_ENDED)]


def test_reset_mid_pan_emits_ended_scroll():
    m = GestureMachine(Config())
    m.feed(facts(TRANSLATE, PH_BEGAN, dx=10, ts=0.0))
    assert m.reset() == [PanScroll(0.0, 0.0, PH_ENDED)]
    assert m.reset() == []


def test_reset_idle_returns_empty():
    assert GestureMachine(Config()).reset() == []


def test_undecided_timeout_picks_larger_ratio():
    m = GestureMachine(Config())
    out = []
    for i in range(5):  # 0.0 .. 0.2 s; translate ratio 5*0.5/6, magnify ratio 5*0.005/0.03
        out += m.feed(facts(TRANSLATE, PH_BEGAN if i == 0 else PH_CHANGED, dx=0.5, ts=i * 0.05))
        out += m.feed(facts(MAGNIFY, PH_CHANGED, mag=0.005, ts=i * 0.05 + 0.01))
    assert out and isinstance(out[0], ScaledMagnify) and out[0].phase == PH_BEGAN


def test_pan_invert_flips_sign():
    m = GestureMachine(Config(pan_invert=True))
    assert m.feed(facts(TRANSLATE, PH_BEGAN, dx=10, dy=-2, ts=0.0)) == [PanScroll(15.0, -3.0, PH_BEGAN)]


def test_rotate_alone_never_outputs():
    m = GestureMachine(Config())
    assert m.feed(facts(ROTATE, PH_BEGAN, ts=0.0)) == []
    assert m.feed(facts(ROTATE, PH_CHANGED, ts=0.3)) == []


def test_set_config_applies_at_next_gesture():
    m = GestureMachine(Config())
    m.feed(facts(TRANSLATE, PH_BEGAN, dx=10, ts=0.0))
    m.set_config(Config(pan_speed=2.0))
    assert m.feed(facts(TRANSLATE, PH_CHANGED, dx=1, ts=0.01)) == [PanScroll(-1.5, 0.0, PH_CHANGED)]
    m.feed(facts(TRANSLATE, PH_ENDED, ts=0.02))
    assert m.feed(facts(TRANSLATE, PH_BEGAN, dx=10, ts=1.0)) == [PanScroll(-20.0, 0.0, PH_BEGAN)]


def _locks(a, b):
    m = GestureMachine(Config())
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
