import os

from logparse import parse_log
from touch.facts import (EventFacts, MAGNIFY, PH_BEGAN, PH_CHANGED, ROTATE, SCROLL, TRANSLATE,
                         is_touchscreen)

LOG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "docs", "research", "touch-probe", "run2-full-fields.log")
PID = 17587


def window(evs, a, b, kind):
    return [e for e in evs if a <= e.timestamp < b and e.kind == kind]


def test_touch_scrolls_are_touchscreen():
    evs = parse_log(LOG, PID)
    w = window(evs, 5, 12, SCROLL)
    assert w and all(is_touchscreen(e, PID) for e in w)


def test_trackpad_scrolls_are_not_touchscreen():
    evs = parse_log(LOG, PID)
    w = window(evs, 43, 57, SCROLL)
    assert w and not any(is_touchscreen(e, PID) for e in w)


def test_translate_events_parse_with_translation():
    t = window(parse_log(LOG, PID), 17, 26, TRANSLATE)
    assert len(t) > 50 and any(abs(e.dx) > 0 for e in t)
    assert all(is_touchscreen(e, PID) for e in t)


def test_magnify_and_rotate_parse_with_phase():
    evs = parse_log(LOG, PID)
    m = window(evs, 30, 42, MAGNIFY)
    assert m and any(e.phase == PH_BEGAN for e in m) and any(abs(e.magnification) > 0 for e in m)
    assert window(evs, 30, 42, ROTATE)


def test_trackpad_scroll_with_shift_is_not_touch():
    f = EventFacts(SCROLL, PH_CHANGED, 0, 1.0, 0.0, 0.0, 0x20000, 0,
                   (4294971511, 1454915, 1454915), 0.0, True)
    assert not is_touchscreen(f, PID)


def test_other_pid_is_not_touch():
    f = EventFacts(SCROLL, PH_CHANGED, 0, 1.0, 0.0, 0.0, 0, 999, (0, 0, 0), 0.0, True)
    assert not is_touchscreen(f, PID)


def test_other_kind_is_never_touch():
    f = EventFacts("other", PH_CHANGED, 0, 0.0, 0.0, 0.0, 0, PID, (0, 0, 0), 0.0, True)
    assert not is_touchscreen(f, PID)
