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
