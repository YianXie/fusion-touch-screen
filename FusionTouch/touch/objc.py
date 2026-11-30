"""Minimal ctypes bridge to the Objective-C runtime and CoreGraphics events.

Every objc_msgSend prototype is fixed (non-variadic), which is correct on arm64.
No variadic C functions are called (CGEventCreateScrollWheelEvent* are variadic: avoided).
"""
from __future__ import annotations

import ctypes

V = ctypes.c_void_p

_objc = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
_cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
_cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")


class NSPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class NSSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class NSRect(ctypes.Structure):
    _fields_ = [("origin", NSPoint), ("size", NSSize)]


def _sig(lib, name, res, args):
    f = getattr(lib, name)
    f.restype = res
    f.argtypes = args
    return f


objc_getClass = _sig(_objc, "objc_getClass", V, [ctypes.c_char_p])
sel_registerName = _sig(_objc, "sel_registerName", V, [ctypes.c_char_p])
object_getClass = _sig(_objc, "object_getClass", V, [V])
class_getName = _sig(_objc, "class_getName", ctypes.c_char_p, [V])
class_getInstanceMethod = _sig(_objc, "class_getInstanceMethod", V, [V, V])
method_getImplementation = _sig(_objc, "method_getImplementation", V, [V])
method_setImplementation = _sig(_objc, "method_setImplementation", V, [V, V])
objc_allocateClassPair = _sig(_objc, "objc_allocateClassPair", V, [V, ctypes.c_char_p, ctypes.c_size_t])
objc_registerClassPair = _sig(_objc, "objc_registerClassPair", None, [V])
class _DlInfo(ctypes.Structure):
    _fields_ = [("fname", ctypes.c_char_p), ("fbase", V), ("sname", ctypes.c_char_p), ("saddr", V)]


_dladdr = _sig(ctypes.CDLL(None), "dladdr", ctypes.c_int, [V, ctypes.POINTER(_DlInfo)])


def describe_address(addr) -> str:
    """'library:symbol' for a code address (diagnostics: who owns a method implementation)."""
    info = _DlInfo()
    if not addr or not _dladdr(addr, ctypes.byref(info)):
        return "unknown(%s)" % (hex(addr) if addr else "nil")
    lib = (info.fname or b"?").decode(errors="replace").rsplit("/", 1)[-1]
    sym = (info.sname or b"?").decode(errors="replace")
    return "%s:%s" % (lib, sym)


class_replaceMethod = _sig(_objc, "class_replaceMethod", V, [V, V, V, ctypes.c_char_p])

_get_int = _sig(_cg, "CGEventGetIntegerValueField", ctypes.c_int64, [V, ctypes.c_uint32])
_get_double = _sig(_cg, "CGEventGetDoubleValueField", ctypes.c_double, [V, ctypes.c_uint32])
_set_int = _sig(_cg, "CGEventSetIntegerValueField", None, [V, ctypes.c_uint32, ctypes.c_int64])
_set_double = _sig(_cg, "CGEventSetDoubleValueField", None, [V, ctypes.c_uint32, ctypes.c_double])
_create = _sig(_cg, "CGEventCreate", V, [V])
_create_copy = _sig(_cg, "CGEventCreateCopy", V, [V])
_set_type = _sig(_cg, "CGEventSetType", None, [V, ctypes.c_uint32])
_get_flags = _sig(_cg, "CGEventGetFlags", ctypes.c_uint64, [V])
_set_flags = _sig(_cg, "CGEventSetFlags", None, [V, ctypes.c_uint64])
_get_loc = _sig(_cg, "CGEventGetLocation", NSPoint, [V])
_set_loc = _sig(_cg, "CGEventSetLocation", None, [V, NSPoint])
_get_ts = _sig(_cg, "CGEventGetTimestamp", ctypes.c_uint64, [V])
_set_ts = _sig(_cg, "CGEventSetTimestamp", None, [V, ctypes.c_uint64])
_cf_release = _sig(_cf, "CFRelease", None, [V])

_MSG = ctypes.cast(_objc.objc_msgSend, V).value


def msg(restype, *argtypes):
    """A typed objc_msgSend: f(receiver, selector, *args)."""
    return ctypes.CFUNCTYPE(restype, V, V, *argtypes)(_MSG)


send_id = msg(V)
send_ulong = msg(ctypes.c_ulong)
send_long = msg(ctypes.c_long)
send_double = msg(ctypes.c_double)
send_point = msg(NSPoint)
send_rect = msg(NSRect)
send_id_id = msg(V, V)
send_bool = msg(ctypes.c_bool)
send_bool_id = msg(ctypes.c_bool, V)
send_hit = msg(V, NSPoint)
send_convert = msg(NSPoint, NSPoint, V)

_sels: dict = {}


def sel(name: str) -> int:
    s = _sels.get(name)
    if s is None:
        s = _sels[name] = sel_registerName(name.encode())
    return s


def cls(name: str) -> int:
    return objc_getClass(name.encode()) or 0


def class_name(obj: int) -> str:
    return class_getName(object_getClass(obj)).decode() if obj else "nil"


def responds(obj_or_cls: int, selector: str, instances: bool = False) -> bool:
    if not obj_or_cls:
        return False
    which = "instancesRespondToSelector:" if instances else "respondsToSelector:"
    return bool(send_bool_id(obj_or_cls, sel(which), sel(selector)))


# ---- CoreGraphics events ------------------------------------------------------
def cg_get_int(ev: int, field: int) -> int:
    return _get_int(ev, field)


def cg_get_double(ev: int, field: int) -> float:
    return _get_double(ev, field)


def cg_set_int(ev: int, field: int, value: int) -> None:
    _set_int(ev, field, int(value))


def cg_set_double(ev: int, field: int, value: float) -> None:
    _set_double(ev, field, float(value))


def cg_create(cg_type: int) -> int:
    ev = _create(None)
    _set_type(ev, cg_type)
    return ev


def cg_set_type(ev: int, cg_type: int) -> None:
    _set_type(ev, cg_type)


def cg_copy(ev: int) -> int:
    return _create_copy(ev)


def cg_release(ev: int) -> None:
    if ev:
        _cf_release(ev)


def cg_flags(ev: int) -> int:
    return _get_flags(ev)


def cg_set_flags(ev: int, flags: int) -> None:
    _set_flags(ev, flags)


def cg_location(ev: int) -> tuple:
    p = _get_loc(ev)
    return (p.x, p.y)


def cg_set_location(ev: int, x: float, y: float) -> None:
    _set_loc(ev, NSPoint(x, y))


def cg_timestamp(ev: int) -> int:
    return _get_ts(ev)


def cg_set_timestamp(ev: int, ts: int) -> None:
    _set_ts(ev, ts)


_NSEvent = None


def ns_from_cg(ev: int) -> int:
    """+[NSEvent eventWithCGEvent:] (autoreleased). The caller still owns `ev`."""
    global _NSEvent
    if _NSEvent is None:
        _NSEvent = cls("NSEvent")
    return send_id_id(_NSEvent, sel("eventWithCGEvent:"), ev)
