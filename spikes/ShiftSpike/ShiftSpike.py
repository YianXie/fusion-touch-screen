# THROWAWAY SPIKE (Task 1 of docs/superpowers/plans/2026-11-28-touch-orbit.md)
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
    ('CGEventSetFlags', None, [V, ctypes.c_uint64])]:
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


def install():
    nsapp = send_id(objc.objc_getClass(b'NSApplication'), sel('sharedApplication'))
    m = objc.class_getInstanceMethod(objc.object_getClass(nsapp), sel('sendEvent:'))
    orig_ptr = objc.method_getImplementation(m)
    orig = IMP(orig_ptr)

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
                    if t in (22, 30):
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
        h = WorkspaceHandler()
        _ui.workspaceActivated.add(h)
        _handlers.append(h)
        _ui.messageBox(
            'ShiftSpike is running.\n\nNo keyboard keys held. By touch:\n'
            '1. one-finger drag in the 3D view\n2. two-finger drag\n3. pinch\n'
            '4. one-finger drag over the Browser tree\n5. one-finger drag over the Timeline\n'
            '6. switch to a Drawing (or the Drawing workspace) and back\n\n'
            'Then stop ShiftSpike in Utilities > Add-Ins.', 'ShiftSpike')
    except Exception:
        if _ui:
            _ui.messageBox('ShiftSpike failed:\n{}'.format(traceback.format_exc()))


def stop(context):
    try:
        for m, o in _restore:
            objc.method_setImplementation(m, o)
        _restore.clear()
        for h in _handlers:
            _ui.workspaceActivated.remove(h)
        _handlers.clear()
        log('STOP')
        if _log:
            _log.close()
    except Exception:
        pass
