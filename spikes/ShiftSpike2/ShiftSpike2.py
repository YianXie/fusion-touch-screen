# THROWAWAY SPIKE 2 (Task 1b): can Fusion be made to see Shift during a touch drag?
# Mode by one-finger gesture number: 1-2 = A (override +[NSEvent modifierFlags] only while
# dispatching each touch scroll), 3-4 = B (synthetic Shift FlagsChanged down/up around the
# gesture), 5+ = A+B. Speed x1.5 as in spike 1.
# (derived from ShiftSpike, Task 1)
# - Touch one-finger scroll -> copy with Shift flag + deltas x1.5 (should orbit, faster)
# - Touch pinch (Magnify) -> magnification x1.5 (should zoom faster)
# - Logs, per touch gesture edge: type, CG132, NSEvent phase, hit-view class chain
# - Logs activeProduct.productType on start and on every workspace switch
# Log: spikes/ShiftSpike/spike.log

import adsk.core
import ctypes
import os
import struct
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(HERE, 'spike.log')
TICK_ID = 'ShiftSpike2Tick'
SCALE = 1.5
SHIFT = 0x20000
PID = os.getpid()

_app = None
_ui = None
_log = None
_t0 = time.monotonic()
_keep = []
_restore = []
_handlers = []
_last_log = {}

objc = ctypes.cdll.LoadLibrary('/usr/lib/libobjc.A.dylib')
cg = ctypes.cdll.LoadLibrary('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
cf = ctypes.cdll.LoadLibrary('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')

V = ctypes.c_void_p
for name, res, args in [
    ('objc_getClass', V, [ctypes.c_char_p]), ('sel_registerName', V, [ctypes.c_char_p]),
    ('object_getClass', V, [V]), ('class_getName', ctypes.c_char_p, [V]),
    ('class_getInstanceMethod', V, [V, V]), ('method_getImplementation', V, [V]),
    ('method_setImplementation', V, [V, V])]:
    f = getattr(objc, name); f.restype = res; f.argtypes = args
for name, res, args in [
    ('CGEventGetIntegerValueField', ctypes.c_int64, [V, ctypes.c_uint32]),
    ('CGEventGetDoubleValueField', ctypes.c_double, [V, ctypes.c_uint32]),
    ('CGEventSetIntegerValueField', None, [V, ctypes.c_uint32, ctypes.c_int64]),
    ('CGEventSetDoubleValueField', None, [V, ctypes.c_uint32, ctypes.c_double]),
    ('CGEventCreateCopy', V, [V]), ('CGEventGetFlags', ctypes.c_uint64, [V]),
    ('CGEventSetFlags', None, [V, ctypes.c_uint64]),
    ('CGEventCreateKeyboardEvent', V, [V, ctypes.c_uint16, ctypes.c_bool]),
    ('CGEventSetType', None, [V, ctypes.c_uint32])]:
    f = getattr(cg, name); f.restype = res; f.argtypes = args
cf.CFRelease.argtypes = [V]

_msg = ctypes.cast(objc.objc_msgSend, V).value


class NSPoint(ctypes.Structure):
    _fields_ = [('x', ctypes.c_double), ('y', ctypes.c_double)]


def _fn(res, *args):
    return ctypes.CFUNCTYPE(res, V, V, *args)(_msg)


send_id = _fn(V)
send_ulong = _fn(ctypes.c_ulong)
send_id_id = _fn(V, V)
send_point = _fn(NSPoint)
send_hit = _fn(V, NSPoint)
send_convert = _fn(NSPoint, NSPoint, V)

_sels = {}


def sel(n):
    if n not in _sels:
        _sels[n] = objc.sel_registerName(n.encode())
    return _sels[n]


NSEvent = objc.objc_getClass(b'NSEvent')
IMP = ctypes.CFUNCTYPE(None, V, V, V)


def log(msg):
    try:
        _log.write('%8.3f %s\n' % (time.monotonic() - _t0, msg)); _log.flush()
    except Exception:
        pass


def gi(ev, f): return cg.CGEventGetIntegerValueField(ev, f)
def gd(ev, f): return cg.CGEventGetDoubleValueField(ev, f)


def is_touch(cgev):
    return gi(cgev, 41) == PID and gi(cgev, 87) == 0 and gi(cgev, 52) == 0 and gi(cgev, 85) == 0


def cname(obj):
    return objc.class_getName(objc.object_getClass(obj)).decode() if obj else 'nil'


def hit_chain(event):
    win = send_id(event, sel('window'))
    if not win:
        return 'win=nil'
    content = send_id(win, sel('contentView'))
    if not content:
        return 'content=nil'
    sup = send_id(content, sel('superview'))
    loc = send_point(event, sel('locationInWindow'))
    pt = send_convert(sup, sel('convertPoint:fromView:'), loc, None) if sup else loc
    v = send_hit(content, sel('hitTest:'), pt)
    chain = []
    for _ in range(7):
        if not v:
            break
        chain.append(cname(v))
        v = send_id(v, sel('superview'))
    return 'win=%s hit=%s' % (cname(win), ' > '.join(chain))


def f32bits_scale(v, k):
    f = struct.unpack('<f', struct.pack('<i', ctypes.c_int32(v).value))[0] * k
    return struct.unpack('<i', struct.pack('<f', f))[0]


def rewrite(cgev, t):
    c = cg.CGEventCreateCopy(cgev)
    if t == 22:
        cg.CGEventSetFlags(c, cg.CGEventGetFlags(c) | SHIFT)
        # 93/94 = fixed-point deltas (double), 96/97 = point deltas (int).
        # Never write 11/12 (line deltas): CG recomputes 93-97 from them.
        for f in (93, 94):
            cg.CGEventSetDoubleValueField(c, f, gd(c, f) * SCALE)
        for f in (96, 97):
            v = gi(c, f)
            if v:
                nv = int(round(v * SCALE)) or (1 if v > 0 else -1)
                cg.CGEventSetIntegerValueField(c, f, nv)
    elif t == 30:
        # 113/114/116/118 (double) and 115/117/164 (float bits) are aliases of ONE
        # stored value: write exactly one of them, once.
        cg.CGEventSetDoubleValueField(c, 113, gd(c, 113) * SCALE)
    ns = send_id_id(NSEvent, sel('eventWithCGEvent:'), c)
    cf.CFRelease(c)
    return ns


# ---- spike 2 state ----
_force_shift = False
_flag_calls = 0
_gesture = 0
_mode = ''
_shift_down = False
_last_touch_scroll = 0.0
_nsapp = None
_orig_send = None
_timer = None
_custom = None

MODE_BY_GESTURE = {1: 'A', 2: 'A', 3: 'B', 4: 'B'}
CLS_FLAGS_IMP = ctypes.CFUNCTYPE(ctypes.c_ulong, V, V)


def install_class_flags_hook():
    meta = objc.object_getClass(NSEvent)
    m = objc.class_getInstanceMethod(meta, sel('modifierFlags'))
    orig_ptr = objc.method_getImplementation(m)
    orig = CLS_FLAGS_IMP(orig_ptr)

    def flags_hook(self_, cmd):
        global _flag_calls
        v = orig(self_, cmd)
        if _force_shift:
            _flag_calls += 1
            v |= SHIFT
        return v

    cb = CLS_FLAGS_IMP(flags_hook)
    _keep.extend([orig, cb])
    objc.method_setImplementation(m, ctypes.cast(cb, V))
    _restore.append((m, orig_ptr))


def send_shift(down):
    global _shift_down
    ev = cg.CGEventCreateKeyboardEvent(None, 56, down)
    cg.CGEventSetType(ev, 12)  # kCGEventFlagsChanged
    cg.CGEventSetFlags(ev, (SHIFT | 0x2 | 0x100) if down else 0x100)
    ns = send_id_id(NSEvent, sel('eventWithCGEvent:'), ev)
    cf.CFRelease(ev)
    _orig_send(_nsapp, sel('sendEvent:'), ns)
    _shift_down = down
    log('SHIFT %s (synthetic FlagsChanged)' % ('DOWN' if down else 'UP'))


def arm_timer():
    global _timer
    import threading
    if _timer:
        _timer.cancel()
    _timer = threading.Timer(0.6, lambda: _app.fireCustomEvent(TICK_ID))
    _timer.daemon = True
    _timer.start()


class TickHandler(adsk.core.CustomEventHandler):
    def notify(self, args):
        try:
            if _shift_down and time.monotonic() - _last_touch_scroll > 0.5:
                send_shift(False)
        except Exception:
            log('ERR tick ' + traceback.format_exc().replace('\n', ' | '))


def install():
    nsapp = send_id(objc.objc_getClass(b'NSApplication'), sel('sharedApplication'))
    m = objc.class_getInstanceMethod(objc.object_getClass(nsapp), sel('sendEvent:'))
    orig_ptr = objc.method_getImplementation(m)
    orig = IMP(orig_ptr)
    global _nsapp, _orig_send
    _nsapp, _orig_send = nsapp, orig
    install_class_flags_hook()

    def hook(self_, cmd, event):
        out = event
        try:
            t = send_ulong(event, sel('type'))
            if t in (22, 30, 18, 36):
                cgev = send_id(event, sel('CGEvent'))
                if cgev and is_touch(cgev):
                    c132 = gi(cgev, 132)
                    nsphase = send_ulong(event, sel('phase')) if t in (22, 30, 18) else -1
                    mom = send_ulong(event, sel('momentumPhase')) if t == 22 else -1
                    now = time.monotonic()
                    edge = (t == 36 and c132 != 2) or (t != 36 and nsphase not in (4,)) or (mom not in (-1, 0, 4))
                    if edge or now - _last_log.get(t, 0) > 0.5:
                        _last_log[t] = now
                        extra = ''
                        if t == 36:
                            extra = ' tr=(%.2f,%.2f)' % (gd(cgev, 119), gd(cgev, 120))
                        log('TOUCH type=%d cg132=%d nsphase=%d mom=%d%s %s' % (
                            t, c132, nsphase, mom, extra, hit_chain(event)))
                    if t == 22:
                        global _gesture, _mode, _force_shift, _flag_calls, _last_touch_scroll
                        if nsphase == 1:
                            if _shift_down:
                                send_shift(False)
                            _gesture += 1
                            _mode = MODE_BY_GESTURE.get(_gesture, 'AB')
                            log('GESTURE %d mode=%s' % (_gesture, _mode))
                            if 'B' in _mode:
                                send_shift(True)
                        _last_touch_scroll = time.monotonic()
                        out = rewrite(cgev, t) or event
                        if 'A' in _mode:
                            _flag_calls = 0
                            _force_shift = True
                            try:
                                orig(self_, cmd, out)
                            finally:
                                _force_shift = False
                            if nsphase in (1, 8) or now - _last_log.get('fc', 0) > 0.5:
                                _last_log['fc'] = now
                                log('  +modifierFlags calls during dispatch: %d (phase=%d mom=%d)' % (_flag_calls, nsphase, mom))
                            if _shift_down:
                                arm_timer()
                            return
                        if _shift_down:
                            arm_timer()
                    elif t == 30:
                        out = rewrite(cgev, t) or event
        except Exception:
            log('ERR ' + traceback.format_exc().replace('\n', ' | '))
            out = event
        orig(self_, cmd, out)

    cb = IMP(hook)
    _keep.extend([orig, cb])
    objc.method_setImplementation(m, ctypes.cast(cb, V))
    _restore.append((m, orig_ptr))
    log('hooked %s' % cname(nsapp))


class WorkspaceHandler(adsk.core.WorkspaceEventHandler):
    def notify(self, args):
        try:
            log('WORKSPACE id=%s productType=%s' % (args.workspace.id, _app.activeProduct.productType))
        except Exception:
            log('ERR ws ' + traceback.format_exc().replace('\n', ' | '))


def run(context):
    global _app, _ui, _log
    try:
        _app = adsk.core.Application.get()
        _ui = _app.userInterface
        _log = open(LOG_PATH, 'w')
        log('START pid=%d productType=%s' % (PID, _app.activeProduct.productType))
        install()
        global _custom
        _custom = _app.registerCustomEvent(TICK_ID)
        th = TickHandler()
        _custom.add(th)
        _handlers.append(th)
        _ui.messageBox(
            'ShiftSpike2 is running.\n\nNo keyboard keys held. In the 3D view, make SIX separate '
            'one-finger drags (lift your finger and pause ~2 s between them).\n'
            'For each drag 1-6, note: did it ROTATE or PAN?\n\n'
            'Then stop ShiftSpike2 in Utilities > Add-Ins.', 'ShiftSpike2')
    except Exception:
        if _ui:
            _ui.messageBox('ShiftSpike2 failed:\n{}'.format(traceback.format_exc()))


def stop(context):
    try:
        if _timer:
            _timer.cancel()
        if _shift_down and _orig_send:
            send_shift(False)
        for m, o in reversed(_restore):
            objc.method_setImplementation(m, o)
        _restore.clear()
        if _custom:
            for h in _handlers:
                _custom.remove(h)
            _app.unregisterCustomEvent(TICK_ID)
        _handlers.clear()
        log('STOP')
        if _log:
            _log.close()
    except Exception:
        pass
