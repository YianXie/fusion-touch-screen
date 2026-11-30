import ctypes
import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("needs macOS AppKit", allow_module_level=True)
ctypes.cdll.LoadLibrary("/System/Library/Frameworks/AppKit.framework/AppKit")

from touch import objc  # noqa: E402
from touch.hook import EventHook, HookError  # noqa: E402

V = ctypes.c_void_p
IMP = ctypes.CFUNCTYPE(None, V, V, V)
NSAPP = objc.send_id(objc.cls("NSApplication"), objc.sel("sharedApplication"))
SEND = objc.msg(None, V)


def shift_now():
    return bool(objc.send_ulong(objc.cls("NSEvent"), objc.sel("modifierFlags")) & 0x20000)


@pytest.fixture
def recorder():
    """Replace -[NSApplication sendEvent:] with a recorder for the test's duration.
    EventHook then sees the recorder as 'the original'."""
    m = objc.class_getInstanceMethod(objc.object_getClass(NSAPP), objc.sel("sendEvent:"))
    real = objc.method_getImplementation(m)
    seen = []

    def rec(self_, cmd, ev):
        seen.append((ev, shift_now()))

    cb = IMP(rec)
    objc.method_setImplementation(m, ctypes.cast(cb, V))
    yield seen
    objc.method_setImplementation(m, real)


def scroll_ev():
    return objc.ns_from_cg(objc.cg_create(22))


def mouse_ev():
    return objc.ns_from_cg(objc.cg_create(1))


def send(ev):
    SEND(NSAPP, objc.sel("sendEvent:"), ev)


def current_imp():
    m = objc.class_getInstanceMethod(objc.object_getClass(NSAPP), objc.sel("sendEvent:"))
    return objc.method_getImplementation(m)


def test_install_and_remove_restore_imp(recorder):
    before = current_imp()
    h = EventHook(lambda ev, t: None, lambda msg: None, {22})
    h.install()
    assert h.installed and current_imp() != before
    h.remove()
    assert not h.installed and current_imp() == before
    h.remove()  # idempotent


def test_handler_none_passes_original(recorder):
    h = EventHook(lambda ev, t: None, lambda msg: None, {22})
    h.install()
    ev = scroll_ev()
    send(ev)
    h.remove()
    assert recorder == [(ev, False)]


def test_handler_list_dispatches_replacements_in_order(recorder):
    a, b = scroll_ev(), scroll_ev()
    h = EventHook(lambda ev, t: [(a, False), (b, False)], lambda msg: None, {22})
    h.install()
    send(scroll_ev())
    h.remove()
    assert [e for e, _ in recorder] == [a, b]


def test_handler_empty_list_drops(recorder):
    h = EventHook(lambda ev, t: [], lambda msg: None, {22})
    h.install()
    send(scroll_ev())
    h.remove()
    assert recorder == []


def test_forced_dispatch_reports_shift(recorder):
    rep = scroll_ev()
    h = EventHook(lambda ev, t: [(rep, True)], lambda msg: None, {22})
    h.install()
    send(scroll_ev())
    h.remove()
    assert recorder == [(rep, True)]


def test_flags_override_inactive_outside_dispatch(recorder):
    h = EventHook(lambda ev, t: [(ev, True)], lambda msg: None, {22})
    h.install()
    send(scroll_ev())
    assert shift_now() is False
    h.remove()
    assert shift_now() is False


def test_handler_exception_passes_original(recorder):
    def boom(ev, t):
        raise RuntimeError("x")
    h = EventHook(boom, lambda msg: None, {22})
    h.install()
    ev = scroll_ev()
    send(ev)
    h.remove()
    assert recorder == [(ev, False)]


def test_repeated_errors_unhook_and_call_on_fatal_once(recorder):
    fatal = []

    def boom(ev, t):
        raise RuntimeError("kaput")
    h = EventHook(boom, fatal.append, {22})
    h.install()
    for _ in range(8):
        send(scroll_ev())
    assert not h.installed
    assert len(fatal) == 1 and "kaput" in fatal[0]
    assert len(recorder) == 8  # every event still reached the original


def test_non_candidate_type_skips_handler(recorder):
    called = []
    h = EventHook(lambda ev, t: called.append(t), lambda msg: None, {22})
    h.install()
    ev = mouse_ev()
    send(ev)
    h.remove()
    assert called == [] and recorder == [(ev, False)]


def test_dispatch_from_outside_uses_original(recorder):
    h = EventHook(lambda ev, t: None, lambda msg: None, {22})
    h.install()
    ev = scroll_ev()
    h.dispatch(ev, force_shift=True)
    h.remove()
    assert recorder == [(ev, True)]



def test_fail_safe_works_again_after_reinstall(recorder):
    fatal = []

    def boom(ev, t):
        raise RuntimeError("kaput")
    h = EventHook(boom, fatal.append, {22})
    for round_ in (1, 2):
        h.install()
        send(scroll_ev())                       # one error: still installed after a re-enable
        assert h.installed
        for _ in range(7):
            send(scroll_ev())
        assert not h.installed and len(fatal) == round_


def test_is_current_detects_a_later_swizzle(recorder):
    h = EventHook(lambda ev, t: None, lambda msg: None, {22})
    assert not h.is_current()
    h.install()
    assert h.is_current()
    m = objc.class_getInstanceMethod(objc.object_getClass(NSAPP), objc.sel("sendEvent:"))
    ours = objc.method_setImplementation(m, h._send_orig_ptr)   # someone replaces us
    assert not h.is_current()
    objc.method_setImplementation(m, ours)
    assert h.is_current()
    h.remove()
    assert not h.is_current()
