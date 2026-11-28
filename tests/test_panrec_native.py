import ctypes
import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("needs macOS AppKit", allow_module_level=True)
ctypes.cdll.LoadLibrary("/System/Library/Frameworks/AppKit.framework/AppKit")

from touch import objc, panrec  # noqa: E402

V = ctypes.c_void_p


def new_view():
    v = objc.send_id(objc.cls("NSView"), objc.sel("alloc"))
    return objc.send_id(v, objc.sel("init"))


def recognizers(view):
    arr = objc.send_id(view, objc.sel("gestureRecognizers"))
    n = objc.send_ulong(arr, objc.sel("count")) if arr else 0
    at = objc.msg(V, ctypes.c_ulong)
    return [at(arr, objc.sel("objectAtIndex:"), i) for i in range(n)]


def by_class(view):
    return {objc.class_name(g): g for g in recognizers(view)}


def make(pan=None, zoom=None):
    r = panrec.TouchRecognizers(pan or (lambda *a: None), zoom or (lambda *a: None))
    r.install()
    return r


def test_attach_adds_touch_only_pan_and_pinch_and_detach_removes_them():
    r = make()
    view = new_view()
    r.attach(view)
    r.attach(view)                                       # idempotent
    recs = by_class(view)
    assert set(recs) == {"NSPanGestureRecognizer", panrec.PINCH_CLASS.decode()}
    pan = recs["NSPanGestureRecognizer"]
    assert objc.send_long(pan, objc.sel("minimumNumberOfTouches")) == 2
    assert objc.send_ulong(pan, objc.sel("buttonMask")) == 0       # never a mouse drag
    for g in recs.values():
        assert objc.send_ulong(g, objc.sel("allowedTouchTypes")) == 1  # direct (screen) touches
    assert r.attached_view == view
    other = new_view()
    r.attach(other)                                      # moves to a new canvas view
    assert recognizers(view) == [] and len(recognizers(other)) == 2
    r.remove()
    assert recognizers(other) == [] and r.attached_view is None


def test_pan_and_pinch_may_recognise_together():
    r = make()
    view = new_view()
    r.attach(view)
    recs = by_class(view)
    pan, pinch = recs["NSPanGestureRecognizer"], recs[panrec.PINCH_CLASS.decode()]
    ask = objc.msg(ctypes.c_bool, V, V)
    try:
        delegate = objc.send_id(pan, objc.sel("delegate"))
        assert delegate and delegate == objc.send_id(pinch, objc.sel("delegate"))
        assert ask(delegate, objc.sel("gestureRecognizer:shouldRecognizeSimultaneouslyWithGestureRecognizer:"),
                   pan, pinch) is True
    finally:
        r.remove()


def test_actions_report_state_and_deltas():
    pans, zooms = [], []
    r = make(lambda *a: pans.append(a), lambda *a: zooms.append(a))
    view = new_view()
    r.attach(view)
    recs = by_class(view)
    try:
        objc.send_id_id(r.target, objc.sel(panrec.PAN_ACTION), recs["NSPanGestureRecognizer"])
        objc.send_id_id(r.target, objc.sel(panrec.ZOOM_ACTION), recs[panrec.PINCH_CLASS.decode()])
    finally:
        r.remove()
    assert pans and pans[0][:3] == (0, 0.0, 0.0)          # Possible, no movement yet
    assert zooms and zooms[0][:2] == (0, 0.0)


def test_callback_exception_does_not_escape():
    def boom(*a):
        raise RuntimeError("x")
    r = make(boom, boom)
    view = new_view()
    r.attach(view)
    recs = by_class(view)
    try:
        objc.send_id_id(r.target, objc.sel(panrec.PAN_ACTION), recs["NSPanGestureRecognizer"])
        objc.send_id_id(r.target, objc.sel(panrec.ZOOM_ACTION), recs[panrec.PINCH_CLASS.decode()])
    finally:
        r.remove()



def test_pinch_recognizer_is_a_magnification_recognizer():
    r = make()
    view = new_view()
    r.attach(view)
    pinch = by_class(view)[panrec.PINCH_CLASS.decode()]
    try:
        assert objc.send_bool_id(pinch, objc.sel("isKindOfClass:"), objc.cls("NSMagnificationGestureRecognizer"))
        ev = objc.ns_from_cg(objc.cg_create(29))             # a gesture event with no touches
        for name in ("touchesBeganWithEvent:", "touchesMovedWithEvent:"):
            objc.send_id_id(pinch, objc.sel(name), ev)        # overrides run and call super
        objc.send_id(pinch, objc.sel("reset"))
        assert objc.send_long(pinch, objc.sel("state")) == 0
    finally:
        r.remove()


@pytest.mark.parametrize("touching,seen_two,moved,fail", [
    (1, False, 8.0, True),      # one finger dragged: let the one-finger orbit through
    (1, False, 5.0, False),     # still within the wait for a second finger
    (2, False, 20.0, False),    # a pinch
    (1, True, 20.0, False),     # a pinch where one finger lifted first
])
def test_one_finger_drag_rule(touching, seen_two, moved, fail):
    assert panrec.one_finger_drag(touching, seen_two, moved) is fail


@pytest.mark.parametrize("pid41,dev87,trackpad", [
    (0, 4294971511, True),      # trackpad magnify (recorded: pid 0, device id set)
    (1234, 0, False),           # touchscreen, synthesised in Fusion's own process
    (0, 0, False),              # unknown: let the recognizer see it, as before
])
def test_trackpad_magnify_rule(pid41, dev87, trackpad):
    assert panrec.trackpad_event(pid41, dev87, 1234) is trackpad


def test_pinch_recognizer_overrides_magnify_and_survives_a_trackpad_event():
    r = make()
    view = new_view()
    r.attach(view)
    pinch = by_class(view)[panrec.PINCH_CLASS.decode()]
    cg = objc.cg_create(29)
    objc.cg_set_int(cg, 110, 8)
    objc.cg_set_int(cg, 87, 4294971511)
    try:
        objc.send_id_id(pinch, objc.sel("magnifyWithEvent:"), objc.ns_from_cg(cg))
        assert objc.send_long(pinch, objc.sel("state")) == 0
    finally:
        r.remove()


def test_callback_exception_is_reported_to_on_error():
    def boom(*a):
        raise RuntimeError("kaput")
    errors = []
    r = panrec.TouchRecognizers(boom, boom, on_error=errors.append)
    r.install()
    view = new_view()
    r.attach(view)
    recs = by_class(view)
    try:
        objc.send_id_id(r.target, objc.sel(panrec.PAN_ACTION), recs["NSPanGestureRecognizer"])
        objc.send_id_id(r.target, objc.sel(panrec.ZOOM_ACTION), recs[panrec.PINCH_CLASS.decode()])
    finally:
        r.remove()
    assert len(errors) == 2 and all("kaput" in e for e in errors)


REQUIRED = [("NSPanGestureRecognizer", "setMinimumNumberOfTouches:"),
            ("NSPanGestureRecognizer", "setMaximumNumberOfTouches:"),
            ("NSPanGestureRecognizer", "setAllowedTouchTypes:"),
            ("NSEvent", "touchesMatchingPhase:inView:")]


@pytest.mark.parametrize("missing", REQUIRED)
def test_available_checks_every_macos27_selector(monkeypatch, missing):
    names = {objc.cls(c): c for c, _ in REQUIRED}
    real = objc.responds

    def fake(obj, selector, instances=False):
        if (names.get(obj), selector) == missing:
            return False
        return real(obj, selector, instances)
    monkeypatch.setattr(objc, "responds", fake)
    assert panrec.available() is False
