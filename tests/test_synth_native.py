import ctypes
import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("needs macOS AppKit", allow_module_level=True)
ctypes.cdll.LoadLibrary("/System/Library/Frameworks/AppKit.framework/AppKit")

from touch import objc, synth  # noqa: E402
from touch.facts import PH_BEGAN, PH_CHANGED, PH_ENDED  # noqa: E402


def touch_scroll(dy_pt=2, dy_fixed=0.2, phase_cg=2):
    ev = objc.cg_create(22)
    objc.cg_set_int(ev, 88, 1)
    objc.cg_set_int(ev, 99, phase_cg)
    objc.cg_set_int(ev, 96, dy_pt)
    objc.cg_set_double(ev, 93, dy_fixed)
    objc.cg_set_location(ev, 400.0, 300.0)
    return objc.ns_from_cg(ev)


def cg_of(ns):
    return objc.send_id(ns, objc.sel("CGEvent"))


def test_shifted_scroll_sets_shift_and_scales():
    ev = touch_scroll(dy_pt=2, dy_fixed=0.2)
    new = synth.shifted_scroll(ev, 1.5)
    assert objc.cg_flags(cg_of(new)) & synth.SHIFT
    assert objc.send_double(new, objc.sel("scrollingDeltaY")) == pytest.approx(3.0)
    assert objc.cg_get_double(cg_of(new), 93) == pytest.approx(0.3, abs=1e-3)
    assert not objc.cg_flags(cg_of(ev)) & synth.SHIFT  # original untouched
    assert objc.send_double(ev, objc.sel("scrollingDeltaY")) == pytest.approx(2.0)


def test_shifted_scroll_keeps_small_deltas_nonzero():
    new = synth.shifted_scroll(touch_scroll(dy_pt=1, dy_fixed=0.1), 0.4)
    assert objc.send_double(new, objc.sel("scrollingDeltaY")) == pytest.approx(1.0)
    neg = synth.shifted_scroll(touch_scroll(dy_pt=-1, dy_fixed=-0.1), 0.4)
    assert objc.send_double(neg, objc.sel("scrollingDeltaY")) == pytest.approx(-1.0)


def test_pan_scroll_fields():
    template = touch_scroll()
    new = synth.pan_scroll(template, 4.5, -3.0, PH_BEGAN)
    c = cg_of(new)
    assert objc.send_ulong(new, objc.sel("type")) == 22
    assert objc.cg_get_int(c, 99) == 1 and objc.cg_get_int(c, 88) == 1
    assert objc.send_ulong(new, objc.sel("phase")) == PH_BEGAN
    assert objc.send_double(new, objc.sel("scrollingDeltaX")) == pytest.approx(5.0)   # round(4.5) half away from zero
    assert objc.send_double(new, objc.sel("scrollingDeltaY")) == pytest.approx(-3.0)
    assert objc.cg_location(c) == pytest.approx(objc.cg_location(cg_of(template)))


def test_pan_scroll_phase_mapping_and_zero_end():
    template = touch_scroll()
    changed = synth.pan_scroll(template, 0.4, 0.0, PH_CHANGED)
    assert objc.send_ulong(changed, objc.sel("phase")) == PH_CHANGED
    assert objc.send_double(changed, objc.sel("scrollingDeltaX")) == pytest.approx(1.0)  # nonzero stays nonzero
    ended = synth.pan_scroll(template, 0.0, 0.0, PH_ENDED)
    assert objc.send_ulong(ended, objc.sel("phase")) == PH_ENDED
    assert objc.send_double(ended, objc.sel("scrollingDeltaX")) == 0.0


def magnify_event(mag=0.02, cg132=2):
    ev = objc.cg_create(29)
    objc.cg_set_int(ev, 110, 8)
    objc.cg_set_int(ev, 132, cg132)
    objc.cg_set_double(ev, 113, mag)
    return objc.ns_from_cg(ev)


def test_scaled_magnify_sets_value():
    new = synth.scaled_magnify(magnify_event(0.02), 0.03, 2)
    assert objc.send_ulong(new, objc.sel("type")) == 30
    assert objc.send_double(new, objc.sel("magnification")) == pytest.approx(0.03, abs=1e-6)


def test_scaled_magnify_from_translate_template_becomes_magnify():
    tr = objc.cg_create(29)
    objc.cg_set_int(tr, 110, 4)          # translate subtype
    objc.cg_set_int(tr, 132, 2)
    objc.cg_set_double(tr, 119, 3.0)
    new = synth.scaled_magnify(objc.ns_from_cg(tr), 0.05, 1)
    assert objc.send_ulong(new, objc.sel("type")) == 30
    assert objc.send_double(new, objc.sel("magnification")) == pytest.approx(0.05, abs=1e-6)
    assert objc.send_ulong(new, objc.sel("phase")) == PH_BEGAN


def test_responds_and_class_name():
    assert objc.responds(objc.cls("NSEvent"), "magnification", instances=True)
    assert not objc.responds(objc.cls("NSEvent"), "definitelyNotASelector", instances=True)
    assert objc.class_name(magnify_event()).endswith("Event")


def test_pan_scroll_copies_template_timestamp():
    t = objc.cg_create(29)
    objc.cg_set_timestamp(t, 123456789000)
    new = synth.pan_scroll(objc.ns_from_cg(t), 1.0, 0.0, PH_CHANGED)
    assert objc.cg_timestamp(cg_of(new)) == 123456789000


def test_pan_scroll_at_places_event_without_template():
    ev = synth.pan_scroll_at(512.0, 384.0, 77, -3.0, 2.0, PH_BEGAN)
    cg = cg_of(ev)
    assert objc.send_ulong(ev, objc.sel("type")) == 22
    assert objc.cg_location(cg) == (512.0, 384.0)
    assert objc.cg_get_int(cg, 51) == 77
    assert objc.cg_get_int(cg, 99) == 1
    assert objc.cg_get_int(cg, 97) == -3 and objc.cg_get_int(cg, 96) == 2


def test_magnify_at_builds_a_magnify_event_without_template():
    ev = synth.magnify_at(512.0, 384.0, 77, 0.04, 2)
    cg = cg_of(ev)
    assert objc.send_ulong(ev, objc.sel("type")) == 30
    assert objc.send_double(ev, objc.sel("magnification")) == pytest.approx(0.04)
    assert objc.cg_location(cg) == (512.0, 384.0)
    assert objc.cg_get_int(cg, 51) == 77 and objc.cg_get_int(cg, 132) == 2
