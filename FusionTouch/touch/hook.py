"""Swizzle -[NSApplication sendEvent:] in Fusion's process, with a fail-safe.

Also overrides +[NSEvent modifierFlags] so that, only while a "forced" event is being
dispatched, Fusion sees Shift held (it reads the live modifier state synchronously during
dispatch; docs/research/spike-results.md). Outside a forced dispatch the override returns the
real value untouched.
"""
from __future__ import annotations

import ctypes
import time
from collections import deque

from . import objc

V = ctypes.c_void_p
_SEND_IMP = ctypes.CFUNCTYPE(None, V, V, V)
_FLAGS_IMP = ctypes.CFUNCTYPE(ctypes.c_ulong, V, V)
SHIFT = 0x20000
# Hooks (and their ctypes callbacks) left in a method chain must outlive the add-in: see remove().
_PROCESS_KEEP = ctypes.__dict__.setdefault("_fusiontouch_hook_keep", [])


class HookError(Exception):
    pass


class EventHook:
    def __init__(self, handler, on_fatal, candidate_types, max_errors: int = 5, window_s: float = 10.0,
                 on_error=None):
        self._handler = handler
        self._on_error = on_error
        self._on_fatal = on_fatal
        self._candidates = frozenset(candidate_types)
        self._max_errors = max_errors
        self._window_s = window_s
        self._errors = deque()
        self._fatal_sent = False
        self._force = False
        self._nsapp = None
        self._send_method = self._send_orig_ptr = self._send_orig = None
        self._flags_method = self._flags_orig_ptr = None
        self._keep = []
        self.installed = False
        self._passing = 0               # >0 while our own replacement event travels the chain
        self._top_cache = (None, None)  # (IMP address, callable) of a hook installed above ours
        self.forced_dispatches = 0      # diagnostics: Shift-forced events sent ...
        self.forced_flag_reads = 0      # ... and +[NSEvent modifierFlags] reads during them

    # -- lifecycle --------------------------------------------------------------
    def install(self) -> None:
        if self.installed:
            return
        nsapp = objc.send_id(objc.cls("NSApplication"), objc.sel("sharedApplication"))
        if not nsapp:
            raise HookError("NSApp is not available")
        send_m = objc.class_getInstanceMethod(objc.object_getClass(nsapp), objc.sel("sendEvent:"))
        nsevent_cls = objc.cls("NSEvent")
        flags_m = objc.class_getInstanceMethod(objc.object_getClass(nsevent_cls), objc.sel("modifierFlags")) \
            if nsevent_cls else None
        if not send_m:
            raise HookError("-[NSApplication sendEvent:] not found")
        if not flags_m:
            raise HookError("+[NSEvent modifierFlags] not found")

        self._nsapp = nsapp
        self._send_method = send_m
        self._send_orig_ptr = objc.method_getImplementation(send_m)
        self._send_orig = _SEND_IMP(self._send_orig_ptr)
        self._flags_method = flags_m
        self._flags_orig_ptr = objc.method_getImplementation(flags_m)
        flags_orig = _FLAGS_IMP(self._flags_orig_ptr)

        def flags_hook(self_, cmd):
            v = flags_orig(self_, cmd)
            if self._force:
                self.forced_flag_reads += 1
                return v | SHIFT
            return v

        def send_hook(self_, cmd, event):
            self._on_event(self_, cmd, event)

        self._errors.clear()            # a re-enable starts with a fresh fail-safe
        self._fatal_sent = False
        flags_cb = _FLAGS_IMP(flags_hook)
        send_cb = _SEND_IMP(send_hook)
        self._keep = [self._send_orig, flags_orig, flags_cb, send_cb]
        _PROCESS_KEEP.append((self, self._keep))
        objc.method_setImplementation(flags_m, ctypes.cast(flags_cb, V))
        objc.method_setImplementation(send_m, ctypes.cast(send_cb, V))
        self.installed = True

    def remove(self) -> None:
        if not self.installed:
            return
        self.installed = False
        self._force = False
        # Restore a method only while it still runs our code. If something hooked it after us
        # (Fusion hooks +[NSEvent modifierFlags] itself, 2026-11-30), its hook calls ours as
        # "the original": putting the system IMP back would delete its hook (Fusion then lost
        # Shift for trackpad orbit too). Ours stays in that chain as a pass-through instead
        # (installed is False; _PROCESS_KEEP keeps it alive after the add-in unloads).
        flags_cb, send_cb = self._keep[2], self._keep[3]
        if objc.method_getImplementation(self._send_method) == ctypes.cast(send_cb, V).value:
            objc.method_setImplementation(self._send_method, self._send_orig_ptr)
        if objc.method_getImplementation(self._flags_method) == ctypes.cast(flags_cb, V).value:
            objc.method_setImplementation(self._flags_method, self._flags_orig_ptr)

    def is_current(self) -> bool:
        """True while both swizzled methods still run our code (something installed after us
        could replace them, silently bypassing the hook). Used for diagnostics."""
        if not self.installed:
            return False
        flags_cb, send_cb = self._keep[2], self._keep[3]
        return (objc.method_getImplementation(self._send_method) == ctypes.cast(send_cb, V).value
                and objc.method_getImplementation(self._flags_method) == ctypes.cast(flags_cb, V).value)

    def owners(self) -> str:
        """Who runs each hooked method now, and what we chained to (diagnostics)."""
        if not self._send_method:
            return "send=- flags=-"
        flags_cb, send_cb = self._keep[2], self._keep[3]

        def who(method, ours):
            imp = objc.method_getImplementation(method)
            return "ours" if imp == ctypes.cast(ours, V).value else objc.describe_address(imp)
        return "send=%s(orig %s) flags=%s(orig %s)" % (
            who(self._send_method, send_cb), objc.describe_address(self._send_orig_ptr),
            who(self._flags_method, flags_cb), objc.describe_address(self._flags_orig_ptr))

    def dispatch(self, nsevent: int, force_shift: bool = False) -> None:
        """Send an event (e.g. timer-emitted) to Fusion, like a replacement event."""
        if not self._send_orig:
            return
        self._call_orig(self._nsapp, objc.sel("sendEvent:"), nsevent, force_shift)

    # -- internals --------------------------------------------------------------
    def _call_orig(self, self_, cmd, event, force_shift: bool) -> None:
        """Deliver a replacement event from the top of the sendEvent: chain.

        Fusion hooks sendEvent: itself once a design opens (NuBase10 -[NSApplication(Tracking)
        mySendEvent:], seen 2026-11-30), above ours, and takes Shift and gesture state from the
        events it sees there. Sent straight to the IMP below ours, our replacements bypassed it,
        so Fusion panned on our Shift scrolls and ignored our pans and pinches. Sent from the top,
        they pass every hook; when one reaches ours it goes straight on (_passing)."""
        top = objc.method_getImplementation(self._send_method) if self._send_method else None
        send = self._send_orig
        if self.installed and top and top != ctypes.cast(self._keep[3], V).value:
            if self._top_cache[0] != top:
                self._top_cache = (top, _SEND_IMP(top))
            send = self._top_cache[1]
        if force_shift:
            self.forced_dispatches += 1
        self._passing += 1
        self._force = force_shift
        try:
            send(self_, cmd, event)
        finally:
            self._force = False
            self._passing -= 1

    def _on_event(self, self_, cmd, event) -> None:
        try:
            ev_type = objc.send_ulong(event, objc.sel("type"))
        except Exception:
            ev_type = -1
        if ev_type not in self._candidates or not self.installed or self._passing:
            self._send_orig(self_, cmd, event)
            return
        try:
            result = self._handler(event, ev_type)
        except Exception as e:  # noqa: BLE001 - any failure must fall back to the original
            self._send_orig(self_, cmd, event)
            self._record_error(e)
            return
        if result is None:
            self._send_orig(self_, cmd, event)
            return
        for ev, force in result:
            try:
                self._call_orig(self_, cmd, ev, force)
            except Exception as e:  # noqa: BLE001
                self._record_error(e)

    def _record_error(self, err: Exception) -> None:
        if self._on_error:
            try:
                import traceback
                self._on_error("".join(traceback.format_exception(type(err), err, err.__traceback__)))
            except Exception:
                pass
        now = time.monotonic()
        self._errors.append(now)
        while self._errors and now - self._errors[0] > self._window_s:
            self._errors.popleft()
        if len(self._errors) > self._max_errors and not self._fatal_sent:
            self._fatal_sent = True
            self.remove()
            try:
                self._on_fatal("Touch navigation turned off after repeated errors: %s" % err)
            except Exception:
                pass
