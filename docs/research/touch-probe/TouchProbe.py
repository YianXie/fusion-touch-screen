# THROWAWAY PROBE ADD-IN
# Logs the events Fusion's own process receives, so we can see what touchscreen
# input looks like from inside Fusion. It changes nothing; it only observes.
# Log: TouchProbe/probe.log (next to this file).

import adsk.core
import ctypes
import ctypes.util
import os
import time
import traceback

LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'probe.log')

_app = None
_ui = None
_log = None
_t0 = time.monotonic()
_last = {}
_keep = []          # keep CFUNCTYPE objects alive
_restore = []       # (Method, original IMP) to restore on stop

objc = ctypes.cdll.LoadLibrary('/usr/lib/libobjc.A.dylib')
objc.objc_getClass.restype = ctypes.c_void_p
objc.objc_getClass.argtypes = [ctypes.c_char_p]
objc.sel_registerName.restype = ctypes.c_void_p
objc.sel_registerName.argtypes = [ctypes.c_char_p]
objc.object_getClass.restype = ctypes.c_void_p
objc.object_getClass.argtypes = [ctypes.c_void_p]
objc.class_getName.restype = ctypes.c_char_p
objc.class_getName.argtypes = [ctypes.c_void_p]
objc.class_getInstanceMethod.restype = ctypes.c_void_p
objc.class_getInstanceMethod.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
objc.method_getImplementation.restype = ctypes.c_void_p
objc.method_getImplementation.argtypes = [ctypes.c_void_p]
objc.method_setImplementation.restype = ctypes.c_void_p
objc.method_setImplementation.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
objc.class_copyMethodList.restype = ctypes.POINTER(ctypes.c_void_p)
objc.class_copyMethodList.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
objc.method_getName.restype = ctypes.c_void_p
objc.method_getName.argtypes = [ctypes.c_void_p]
objc.sel_getName.restype = ctypes.c_char_p
objc.sel_getName.argtypes = [ctypes.c_void_p]
objc.objc_copyClassList.restype = ctypes.POINTER(ctypes.c_void_p)
objc.objc_copyClassList.argtypes = [ctypes.POINTER(ctypes.c_uint)]
libc = ctypes.CDLL(ctypes.util.find_library('c'))
libc.free.argtypes = [ctypes.c_void_p]

_msg_addr = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value


def _fn(restype, *argtypes):
    return ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes)(_msg_addr)


send_id = _fn(ctypes.c_void_p)
send_ulong = _fn(ctypes.c_ulong)
send_long = _fn(ctypes.c_long)
send_short = _fn(ctypes.c_short)
send_double = _fn(ctypes.c_double)
send_id_ulong_id = _fn(ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p)


class NSPoint(ctypes.Structure):
    _fields_ = [('x', ctypes.c_double), ('y', ctypes.c_double)]


send_point = _fn(NSPoint)

SEL = {}


def sel(name):
    if name not in SEL:
        SEL[name] = objc.sel_registerName(name.encode())
    return SEL[name]


IMP_EVENT = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)

TYPE_NAMES = {1: 'LMouseDown', 2: 'LMouseUp', 3: 'RMouseDown', 4: 'RMouseUp', 5: 'MouseMoved',
              6: 'LMouseDragged', 7: 'RMouseDragged', 8: 'MouseEntered', 9: 'MouseExited',
              10: 'KeyDown', 11: 'KeyUp', 12: 'FlagsChanged', 13: 'AppKitDefined', 14: 'SystemDefined',
              15: 'AppDefined', 16: 'Periodic', 17: 'CursorUpdate', 18: 'Rotate', 19: 'BeginGesture',
              20: 'EndGesture', 22: 'ScrollWheel', 23: 'TabletPoint', 24: 'TabletProximity',
              25: 'OtherMouseDown', 26: 'OtherMouseUp', 27: 'OtherMouseDragged', 29: 'Gesture',
              30: 'Magnify', 31: 'Swipe', 32: 'SmartMagnify', 34: 'Pressure', 37: 'ChangeMode'}
MOUSE_TYPES = {1, 2, 3, 4, 6, 7, 25, 26, 27}
GESTURE_TYPES = {18, 19, 20, 29, 30, 31}
NOISY = {5, 6, 7, 27, 22, 29, 30, 18, 34}


def log(msg):
    try:
        _log.write('%8.3f %s\n' % (time.monotonic() - _t0, msg))
        _log.flush()
    except Exception:
        pass


def count_set(nsset):
    return send_ulong(nsset, sel('count')) if nsset else 0


def touches_summary(event, view=None):
    # NSTouchPhaseTouching = Began|Moved|Stationary = 1|2|4
    s = send_id_ulong_id(event, sel('touchesMatchingPhase:inView:'), 7, view)
    if not s:
        return 'touching=0'
    arr = send_id(s, sel('allObjects'))
    n = send_ulong(arr, sel('count'))
    kinds = []
    for i in range(n):
        t = _fn(ctypes.c_void_p, ctypes.c_ulong)(arr, sel('objectAtIndex:'), i)
        kinds.append(send_long(t, sel('type')))   # 0 = direct (screen), 1 = indirect (trackpad)
    return 'touching=%d types=%s' % (n, kinds)


cg = ctypes.cdll.LoadLibrary('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
cg.CGEventGetIntegerValueField.restype = ctypes.c_int64
cg.CGEventGetIntegerValueField.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
cg.CGEventGetDoubleValueField.restype = ctypes.c_double
cg.CGEventGetDoubleValueField.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
send_cstr = _fn(ctypes.c_char_p)


def ns_description(event):
    try:
        d = send_id(event, sel('description'))
        return send_cstr(d, sel('UTF8String')).decode(errors='replace')
    except Exception:
        return '?'


def cg_fields(event):
    ref = send_id(event, sel('CGEvent'))
    if not ref:
        return 'none'
    out = []
    for f in range(0, 256):
        iv = cg.CGEventGetIntegerValueField(ref, f)
        dv = cg.CGEventGetDoubleValueField(ref, f)
        if iv or dv:
            out.append('%d=%d/%.3f' % (f, iv, dv) if dv != iv else '%d=%d' % (f, iv))
    return ' '.join(out)


def describe(event):
    t = send_ulong(event, sel('type'))
    name = TYPE_NAMES.get(t, str(t))
    s = name
    flags = send_ulong(event, sel('modifierFlags'))
    if t in MOUSE_TYPES:
        sub = send_short(event, sel('subtype'))
        s += ' btn=%d clicks=%d subtype=%d' % (send_long(event, sel('buttonNumber')),
                                               send_long(event, sel('clickCount')), sub)
    if t == 22:
        s += ' phase=%d mom=%d precise=%d dx=%.2f dy=%.2f' % (
            send_ulong(event, sel('phase')), send_ulong(event, sel('momentumPhase')),
            send_long(event, sel('hasPreciseScrollingDeltas')) & 1,
            send_double(event, sel('scrollingDeltaX')), send_double(event, sel('scrollingDeltaY')))
    if t in (30, 18):
        s += ' phase=%d val=%.4f' % (send_ulong(event, sel('phase')),
                                     send_double(event, sel('magnification' if t == 30 else 'rotation')))
    if t in GESTURE_TYPES:
        s += ' ' + touches_summary(event)
    p = send_point(event, sel('locationInWindow'))
    if t in (22, 30, 18, 36, 37, 29) or t not in TYPE_NAMES:
        s += ' || ' + ns_description(event) + ' || CG ' + cg_fields(event)
    return t, '%s loc=(%.0f,%.0f) flags=0x%x' % (s, p.x, p.y, flags)


def make_hook(label, orig_imp):
    orig = IMP_EVENT(orig_imp)

    def hook(self_, cmd, event):
        try:
            t, d = describe(event)
            if 'touches' in label and t not in GESTURE_TYPES:
                d += ' ' + touches_summary(event)
            key = (label, t)
            now = time.monotonic()
            if t not in NOISY or now - _last.get(key, 0) > 0.05:
                _last[key] = now
                log('%s %s' % (label, d))
        except Exception:
            log('ERR ' + traceback.format_exc().replace('\n', ' | '))
        orig(self_, cmd, event)

    cb = IMP_EVENT(hook)
    _keep.extend([orig, cb])
    return cb


def own_methods(cls):
    n = ctypes.c_uint(0)
    lst = objc.class_copyMethodList(cls, ctypes.byref(n))
    names = set()
    for i in range(n.value):
        names.add(objc.sel_getName(objc.method_getName(lst[i])).decode())
    if lst:
        libc.free(lst)
    return names


def swizzle(cls, selector, label):
    m = objc.class_getInstanceMethod(cls, sel(selector))
    if not m:
        return False
    orig = objc.method_getImplementation(m)
    cb = make_hook(label, orig)
    objc.method_setImplementation(m, ctypes.cast(cb, ctypes.c_void_p))
    _restore.append((m, orig))
    return True


def install():
    nsapp_cls = objc.objc_getClass(b'NSApplication')
    nsapp = send_id(nsapp_cls, sel('sharedApplication'))
    app_cls = objc.object_getClass(nsapp)
    log('NSApp class: %s' % objc.class_getName(app_cls).decode())
    swizzle(app_cls, 'sendEvent:', 'APP')

    # Find Qt's view/window classes and hook the event methods they implement themselves.
    n = ctypes.c_uint(0)
    classes = objc.objc_copyClassList(ctypes.byref(n))
    wanted = ['touchesBeganWithEvent:', 'touchesMovedWithEvent:', 'touchesEndedWithEvent:',
              'touchesCancelledWithEvent:', 'scrollWheel:', 'magnifyWithEvent:', 'mouseDown:',
              'mouseDragged:', 'mouseUp:', 'sendEvent:']
    hooked = []
    for i in range(n.value):
        name = objc.class_getName(classes[i]).decode()
        if 'QNSView' in name or 'QNSWindow' in name or 'QNSPanel' in name:
            mine = own_methods(classes[i])
            for w in wanted:
                if w in mine and swizzle(classes[i], w, '%s.%s' % (name, w.rstrip(':'))):
                    hooked.append('%s.%s' % (name, w))
    if classes:
        libc.free(classes)
    log('Hooked: %s' % ', '.join(hooked) if hooked else 'Hooked: (no Qt view/window classes found)')


def run(context):
    global _app, _ui, _log
    try:
        _app = adsk.core.Application.get()
        _ui = _app.userInterface
        _log = open(LOG_PATH, 'w')
        log('TouchProbe started')
        install()
        _ui.messageBox('TouchProbe is logging.\n\nHands off trackpad and keyboard. In the 3D view, '
                       'by touch:\n1. one-finger drag\n2. two-finger drag\n3. pinch\n4. tap a face\n\n'
                       'Then stop the add-in (Utilities > Add-Ins).', 'TouchProbe')
    except Exception:
        if _ui:
            _ui.messageBox('TouchProbe failed:\n{}'.format(traceback.format_exc()))


def stop(context):
    try:
        for m, orig in reversed(_restore):
            objc.method_setImplementation(m, orig)
        _restore.clear()
        log('TouchProbe stopped')
        if _log:
            _log.close()
    except Exception:
        pass
