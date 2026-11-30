import ctypes
import os
import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("needs macOS AppKit", allow_module_level=True)
ctypes.cdll.LoadLibrary("/System/Library/Frameworks/AppKit.framework/AppKit")

from touch import adapter, objc, synth  # noqa: E402
from touch.config import Config  # noqa: E402
from touch.facts import PH_BEGAN, PH_CHANGED, SCROLL, TRANSLATE  # noqa: E402

PID = os.getpid()


def scroll_ev(phase_cg=1, dy=2, pid=PID):
    ev = objc.cg_create(22)
    for f, v in [(88, 1), (99, phase_cg), (96, dy), (41, pid)]:
        objc.cg_set_int(ev, f, v)
    objc.cg_set_double(ev, 93, dy / 10)
    return objc.ns_from_cg(ev)


def translate_ev(dx, cg132, ts=1.0):
    ev = objc.cg_create(29)
    objc.cg_set_timestamp(ev, int(ts * 1e9))
    for f, v in [(110, 4), (132, cg132), (41, PID)]:
        objc.cg_set_int(ev, f, v)
    objc.cg_set_double(ev, 119, dx)
    return objc.ns_from_cg(ev)


def make(tmp_path, over=True, monkeypatch=None, cfg=None):
    if monkeypatch is not None:
        monkeypatch.setattr(adapter, "is_over_canvas", lambda ev, vp: over)
    a = adapter.TouchAdapter(cfg or Config(), PID, lambda: (1000, 800),
                             settings_path=str(tmp_path / "settings.json"))
    a.set_product(adapter.DESIGN_PRODUCT_TYPE)
    return a


def test_read_facts_scroll():
    f = adapter.read_facts(scroll_ev(phase_cg=1, dy=2), 22, True)
    assert f.kind == SCROLL and f.phase == PH_BEGAN and f.dy == pytest.approx(2.0)
    assert f.source_pid == PID and f.device_ids == (0, 0, 0) and f.over_canvas


def test_read_facts_translate_uses_cg_fields():
    ev = translate_ev(3.5, 2)
    t = objc.send_ulong(ev, objc.sel("type"))
    f = adapter.read_facts(ev, t, True)
    assert f.kind == TRANSLATE and f.dx == pytest.approx(3.5) and f.phase == PH_CHANGED


def test_adapter_passes_through_when_not_over_canvas(tmp_path, monkeypatch):
    a = make(tmp_path, over=False, monkeypatch=monkeypatch)
    assert a.handle(scroll_ev(1), 22) is None
    assert a.handle(scroll_ev(2), 22) is None


def test_adapter_shifts_touch_scroll_over_canvas(tmp_path, monkeypatch):
    a = make(tmp_path, over=True, monkeypatch=monkeypatch)
    out = a.handle(scroll_ev(1), 22)
    assert len(out) == 1
    ev, force = out[0]
    assert force is True
    assert objc.cg_flags(objc.send_id(ev, objc.sel("CGEvent"))) & synth.SHIFT


def test_adapter_ignores_non_touch(tmp_path, monkeypatch):
    a = make(tmp_path, over=True, monkeypatch=monkeypatch)
    assert a.handle(scroll_ev(1, pid=0), 22) is None


def test_adapter_ignores_non_candidate_type(tmp_path, monkeypatch):
    a = make(tmp_path, over=True, monkeypatch=monkeypatch)
    assert a.handle(scroll_ev(1), 1) is None


def test_disabled_passes_through(tmp_path, monkeypatch):
    a = make(tmp_path, over=True, monkeypatch=monkeypatch)
    a.set_enabled(False)
    assert a.handle(scroll_ev(1), 22) is None


def test_non_design_product_passes_through(tmp_path, monkeypatch):
    a = make(tmp_path, over=True, monkeypatch=monkeypatch)
    a.set_product("DrawingProductType")
    assert a.handle(scroll_ev(1), 22) is None


def test_adapter_pans_two_finger_translate(tmp_path, monkeypatch):
    a = make(tmp_path, over=True, monkeypatch=monkeypatch)
    first = translate_ev(3.0, 1, ts=1.0)
    t = objc.send_ulong(first, objc.sel("type"))
    assert a.handle(first, t) == []                     # undecided -> dropped
    out = a.handle(translate_ev(5.0, 2, ts=1.13), t)    # 8 px after 0.13 s -> pan locks
    assert len(out) == 1 and out[0][1] is False
    assert objc.send_ulong(out[0][0], objc.sel("type")) == 22
    assert objc.send_double(out[0][0], objc.sel("scrollingDeltaX")) == pytest.approx(-12.0)
    closing = a.reset()                                  # mid-pan reset closes the stream
    assert len(closing) == 1 and objc.send_ulong(closing[0][0], objc.sel("phase")) == 8


def test_is_over_canvas_false_without_window():
    assert adapter.is_over_canvas(scroll_ev(1), (1000, 800)) is False


def test_settings_reloaded_at_gesture_start(tmp_path, monkeypatch):
    a = make(tmp_path, over=True, monkeypatch=monkeypatch)
    (tmp_path / "settings.json").write_text('{"orbit_speed": 3.0}')
    ev, _ = a.handle(scroll_ev(1, dy=2), 22)[0]
    assert objc.send_double(ev, objc.sel("scrollingDeltaY")) == pytest.approx(6.0)


def test_two_finger_canvas_check_rechecked_until_lock(tmp_path, monkeypatch):
    """The first gesture event can carry the pointer's previous position; decide at lock time."""
    answers = iter([False, False, True, True, True])
    monkeypatch.setattr(adapter, "is_over_canvas", lambda ev, vp: next(answers))
    a = make(tmp_path)
    first = translate_ev(1.0, 1, ts=1.0)
    t = objc.send_ulong(first, objc.sel("type"))
    a.handle(first, t)
    a.handle(translate_ev(1.0, 2, ts=1.05), t)
    out = a.handle(translate_ev(6.0, 2, ts=1.13), t)   # 8 px total -> locks while over canvas
    assert out and objc.send_ulong(out[0][0], objc.sel("type")) == 22


def test_two_finger_not_over_canvas_at_lock_passes_through(tmp_path, monkeypatch):
    monkeypatch.setattr(adapter, "is_over_canvas", lambda ev, vp: False)
    a = make(tmp_path)
    first = translate_ev(3.0, 1, ts=1.0)
    t = objc.send_ulong(first, objc.sel("type"))
    assert a.handle(first, t) is None
    assert a.handle(translate_ev(5.0, 2, ts=1.05), t) is None
    assert a.handle(translate_ev(5.0, 2, ts=1.13), t) is None


def _phases(out):
    return [objc.send_ulong(ev, objc.sel("phase")) for ev, _ in out]


def test_pan_resumes_after_pause_seen_first_by_the_next_event(tmp_path, monkeypatch):
    # a 0.32 s pause mid-pan (recorded 2026-11-28) before the ticker noticed it
    a = make(tmp_path, over=True, monkeypatch=monkeypatch)
    first = translate_ev(10.0, 1, ts=1.0)
    t = objc.send_ulong(first, objc.sel("type"))
    a.handle(first, t)
    out = a.handle(translate_ev(0.25, 2, ts=1.32), t)
    assert _phases(out) == [8, 1]                        # close the old stream, reopen at once
    assert objc.send_double(out[1][0], objc.sel("scrollingDeltaX")) < 0   # whole points; sign kept


def test_pan_resumes_after_pause_seen_first_by_the_ticker(tmp_path, monkeypatch):
    a = make(tmp_path, over=True, monkeypatch=monkeypatch)
    first = translate_ev(10.0, 1, ts=1.0)
    t = objc.send_ulong(first, objc.sel("type"))
    a.handle(first, t)
    assert _phases(a.tick(1.35)) == [8]
    out = a.handle(translate_ev(0.25, 2, ts=1.4), t)
    assert _phases(out) == [1]


# ---- pans from the touchscreen pan recognizer ---------------------------------------------------

def test_recognizer_pan_becomes_pan_scrolls(tmp_path, monkeypatch):
    a = make(tmp_path, monkeypatch=monkeypatch)
    out = a.on_pan(1, 4.0, 2.0, 500.0, 300.0, 0)
    assert _phases(out) == [1] and out[0][1] is False
    assert objc.send_double(out[0][0], objc.sel("scrollingDeltaX")) == pytest.approx(-6.0)
    assert objc.cg_location(objc.send_id(out[0][0], objc.sel("CGEvent"))) == (500.0, 300.0)
    assert _phases(a.on_pan(2, 1.0, 0.0, 501.0, 300.0, 0)) == [4]
    assert _phases(a.on_pan(3, 0.0, 0.0, 501.0, 300.0, 0)) == [8]


def test_recognizer_pan_ignored_when_disabled_or_not_design(tmp_path, monkeypatch):
    a = make(tmp_path, monkeypatch=monkeypatch)
    a.set_enabled(False)
    assert a.on_pan(1, 4.0, 2.0, 500.0, 300.0, 0) == []
    a.set_enabled(True)
    a.set_product("CAMProductType")
    assert a.on_pan(1, 4.0, 2.0, 500.0, 300.0, 0) == []


def test_reset_closes_an_open_recognizer_pan(tmp_path, monkeypatch):
    a = make(tmp_path, monkeypatch=monkeypatch)
    a.on_pan(1, 4.0, 2.0, 500.0, 300.0, 0)
    assert _phases(a.reset()) == [8]
    a.on_pan(1, 4.0, 2.0, 500.0, 300.0, 0)
    assert _phases(a.set_enabled(False)) == [8]


def test_system_translate_does_not_pan_while_recognizer_active(tmp_path, monkeypatch):
    a = make(tmp_path, monkeypatch=monkeypatch)
    a.recognizer_active = True
    first = translate_ev(10.0, 1, ts=1.0)
    t = objc.send_ulong(first, objc.sel("type"))
    assert a.handle(first, t) == []
    assert a.handle(translate_ev(10.0, 2, ts=1.01), t) == []


def test_find_canvas_view_matches_viewport_size():
    rect = objc.NSRect(objc.NSPoint(0, 0), objc.NSSize(640, 480))
    init = objc.msg(ctypes.c_void_p, objc.NSRect, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_bool)
    win = init(objc.send_id(objc.cls("NSWindow"), objc.sel("alloc")),
               objc.sel("initWithContentRect:styleMask:backing:defer:"), rect, 0, 2, False)
    canvas = objc.msg(ctypes.c_void_p, objc.NSRect)(
        objc.send_id(objc.cls("NSView"), objc.sel("alloc")), objc.sel("initWithFrame:"),
        objc.NSRect(objc.NSPoint(0, 0), objc.NSSize(400, 300)))
    objc.send_id_id(objc.send_id(win, objc.sel("contentView")), objc.sel("addSubview:"), canvas)
    scale = objc.send_double(win, objc.sel("backingScaleFactor")) or 1.0
    assert adapter.find_canvas_view((400 * scale, 300 * scale), [win]) == canvas
    assert adapter.find_canvas_view((123, 45), [win]) is None



def test_recognizer_zoom_becomes_magnify_events_and_reset_closes_it(tmp_path, monkeypatch):
    a = make(tmp_path, monkeypatch=monkeypatch)
    assert a.on_zoom(1, 0.1, 500.0, 300.0, 0) != []
    out = a.on_zoom(2, 0.12, 500.0, 300.0, 0)          # totals: this step is 0.02
    assert len(out) == 1 and objc.send_ulong(out[0][0], objc.sel("type")) == 30
    assert objc.send_double(out[0][0], objc.sel("magnification")) == pytest.approx(0.03)
    closing = a.reset()
    assert [objc.send_ulong(e, objc.sel("type")) for e, _ in closing] == [30]
    a.set_enabled(False)
    assert a.on_zoom(1, 0.1, 500.0, 300.0, 0) == []


def test_recognizers_wanted_only_while_enabled_in_design(tmp_path, monkeypatch):
    # review: attached recognizers swallow the system pinch, so they must come off when the
    # add-in is toggled off or another workspace (e.g. Manufacture) is active
    a = make(tmp_path, monkeypatch=monkeypatch)
    assert a.wants_recognizers() is True
    a.set_enabled(False)
    assert a.wants_recognizers() is False
    a.set_enabled(True)
    a.set_product("CAMProductType")
    assert a.wants_recognizers() is False


def _window_with(*frames_and_hidden):
    rect = objc.NSRect(objc.NSPoint(0, 0), objc.NSSize(640, 480))
    init = objc.msg(ctypes.c_void_p, objc.NSRect, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_bool)
    win = init(objc.send_id(objc.cls("NSWindow"), objc.sel("alloc")),
               objc.sel("initWithContentRect:styleMask:backing:defer:"), rect, 0, 2, False)
    make_view = objc.msg(ctypes.c_void_p, objc.NSRect)
    set_hidden = objc.msg(None, ctypes.c_bool)
    parent = objc.send_id(win, objc.sel("contentView"))
    views = []
    for (w, h), hidden, nest in frames_and_hidden:
        v = make_view(objc.send_id(objc.cls("NSView"), objc.sel("alloc")), objc.sel("initWithFrame:"),
                      objc.NSRect(objc.NSPoint(0, 0), objc.NSSize(w, h)))
        objc.send_id_id(views[-1] if nest and views else parent, objc.sel("addSubview:"), v)
        set_hidden(v, objc.sel("setHidden:"), hidden)
        views.append(v)
    return win, views


def test_find_canvas_view_skips_hidden_views():
    # review: with two documents open, another tab's same-sized canvas may be hidden
    win, (hidden, shown) = _window_with(((400, 300), True, False), ((400, 300), False, False))
    scale = objc.send_double(win, objc.sel("backingScaleFactor")) or 1.0
    assert adapter.find_canvas_view((400 * scale, 300 * scale), [win]) == shown


def test_find_canvas_view_prefers_the_deepest_match():
    win, (outer, inner, sibling) = _window_with(((400, 300), False, False), ((400, 300), False, True),
                                                ((400, 300), False, False))
    scale = objc.send_double(win, objc.sel("backingScaleFactor")) or 1.0
    assert adapter.find_canvas_view((400 * scale, 300 * scale), [win]) == inner


def test_end_recognizer_streams_closes_open_pan_and_zoom_once(tmp_path, monkeypatch):
    # review: moving the recognizers to another view (or detaching them) mid-gesture must not
    # leave Fusion mid-scroll or mid-magnify
    a = make(tmp_path, monkeypatch=monkeypatch)
    a.on_pan(1, 4.0, 2.0, 500.0, 300.0, 0)
    a.on_zoom(1, 0.2, 500.0, 300.0, 0)
    closing = a.end_recognizer_streams()
    types = sorted(objc.send_ulong(e, objc.sel("type")) for e, _ in closing)
    assert types == [22, 30]
    assert _phases([c for c in closing if objc.send_ulong(c[0], objc.sel("type")) == 22]) == [8]
    assert a.end_recognizer_streams() == []


def test_design_product_arriving_after_start_turns_navigation_on(tmp_path, monkeypatch):
    # 2026-11-30: started at Fusion launch (no product yet) or left on the Home tab, the
    # adapter must pick up a Design product read later by the poll, not only at run()
    monkeypatch.setattr(adapter, "is_over_canvas", lambda ev, vp: True)
    a = adapter.TouchAdapter(Config(), PID, lambda: (1000, 800),
                             settings_path=str(tmp_path / "settings.json"))
    a.set_product("")
    assert a.handle(scroll_ev(1), 22) is None and not a.wants_recognizers()
    a.set_product(adapter.DESIGN_PRODUCT_TYPE)
    assert a.design and a.wants_recognizers()
    out = a.handle(scroll_ev(1), 22)
    assert out and out[0][1] is True        # one-finger touch scroll -> Shift scroll (orbit)


def test_set_product_outside_design_resets_only_when_leaving_design(tmp_path, monkeypatch):
    a = make(tmp_path, monkeypatch=monkeypatch)
    calls = []
    monkeypatch.setattr(a, "reset", lambda: calls.append(1) or [])
    a.set_product("")
    a.set_product("")                       # polled again: already off, no second reset
    a.set_product("CAMProductType")
    assert calls == [1] and not a.design
    a.set_product(adapter.DESIGN_PRODUCT_TYPE)
    a.set_product(adapter.DESIGN_PRODUCT_TYPE)
    assert calls == [1] and a.design
