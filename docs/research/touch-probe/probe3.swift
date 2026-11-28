// THROWAWAY PROBE v3: (1) per-finger frames from every multitouch device via
// MultitouchSupport.framework (private; same stack the trackpad uses), and
// (2) an event tap on ALL event types, logging anything not from the trackpad noise.
import Foundation
import CoreGraphics
import AppKit

let logPath = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "probe3.log"
FileManager.default.createFile(atPath: logPath, contents: nil)
let logHandle = FileHandle(forWritingAtPath: logPath)!
let t0 = Date()
let lock = NSLock()
func log(_ s: String) {
    lock.lock(); defer { lock.unlock() }
    let line = String(format: "%8.3f ", Date().timeIntervalSince(t0)) + s
    print(line)
    logHandle.write((line + "\n").data(using: .utf8)!)
}

// ---------- Channel 1: MultitouchSupport ----------
typealias MTDeviceCreateListFn = @convention(c) () -> Unmanaged<CFArray>
typealias MTCallback = @convention(c) (UnsafeMutableRawPointer?, UnsafeMutableRawPointer?, Int32, Double, Int32) -> Int32
typealias MTRegisterFn = @convention(c) (UnsafeMutableRawPointer?, MTCallback) -> Void
typealias MTStartFn = @convention(c) (UnsafeMutableRawPointer?, Int32) -> Void
typealias MTBoolFn = @convention(c) (UnsafeMutableRawPointer?) -> Bool
typealias MTGetU64Fn = @convention(c) (UnsafeMutableRawPointer?, UnsafeMutablePointer<UInt64>) -> Int32
typealias MTGetI32Fn = @convention(c) (UnsafeMutableRawPointer?, UnsafeMutablePointer<Int32>) -> Int32

var deviceNames: [UnsafeMutableRawPointer: String] = [:]
var lastCount: [UnsafeMutableRawPointer: Int32] = [:]
var lastFrameLog: [UnsafeMutableRawPointer: Date] = [:]

let fw = dlopen("/System/Library/PrivateFrameworks/MultitouchSupport.framework/MultitouchSupport", RTLD_NOW)
if fw == nil {
    log("MultitouchSupport: dlopen FAILED")
} else {
    let createList = unsafeBitCast(dlsym(fw, "MTDeviceCreateList"), to: MTDeviceCreateListFn.self)
    let register = unsafeBitCast(dlsym(fw, "MTRegisterContactFrameCallback"), to: MTRegisterFn.self)
    let start = unsafeBitCast(dlsym(fw, "MTDeviceStart"), to: MTStartFn.self)
    let isBuiltIn = dlsym(fw, "MTDeviceIsBuiltIn").map { unsafeBitCast($0, to: MTBoolFn.self) }
    let getFamily = dlsym(fw, "MTDeviceGetFamilyID").map { unsafeBitCast($0, to: MTGetI32Fn.self) }
    let getID = dlsym(fw, "MTDeviceGetDeviceID").map { unsafeBitCast($0, to: MTGetU64Fn.self) }

    let list = createList().takeRetainedValue() as NSArray
    log("MultitouchSupport: \(list.count) device(s)")
    for (i, obj) in list.enumerated() {
        let dev = Unmanaged.passUnretained(obj as AnyObject).toOpaque()
        var fam: Int32 = -1; _ = getFamily?(dev, &fam)
        var id: UInt64 = 0; _ = getID?(dev, &id)
        let name = "dev\(i)(family=\(fam), id=0x\(String(id, radix: 16)), builtIn=\(isBuiltIn?(dev) ?? false))"
        deviceNames[dev] = name
        log("  \(name)")
        register(dev) { dev, _, n, ts, frame in
            guard let dev = dev else { return 0 }
            let name = deviceNames[dev] ?? "?"
            let prev = lastCount[dev] ?? -1
            let now = Date()
            if n != prev || now.timeIntervalSince(lastFrameLog[dev] ?? .distantPast) > 0.5 {
                lastCount[dev] = n
                lastFrameLog[dev] = now
                log("MT \(name) fingers=\(n) frame=\(frame)")
            }
            return 0
        }
        start(dev, 0)
    }
}

// ---------- Channel 2: event tap on ALL types ----------
let noisy: Set<UInt32> = [5, 6, 7, 27] // moved, drag variants
var seenTypes: [UInt32: Int] = [:]
let cb: CGEventTapCallBack = { _, type, event, _ in
    let t = type.rawValue
    seenTypes[t, default: 0] += 1
    if noisy.contains(t) || t == 29 { return Unmanaged.passUnretained(event) }
    let app = NSWorkspace.shared.frontmostApplication?.localizedName ?? "?"
    var extra = ""
    if t == 22 {
        extra = " phase=\(event.getIntegerValueField(.scrollWheelEventScrollPhase)) mom=\(event.getIntegerValueField(.scrollWheelEventMomentumPhase)) cont=\(event.getIntegerValueField(.scrollWheelEventIsContinuous)) dx=\(event.getDoubleValueField(.scrollWheelEventPointDeltaAxis2)) dy=\(event.getDoubleValueField(.scrollWheelEventPointDeltaAxis1))"
    }
    if let ns = NSEvent(cgEvent: event) { extra += " ns=\(ns.type.rawValue) sub=\(ns.subtype.rawValue)" }
    log("EV type=\(t)\(extra) loc=\(event.location) app=\(app)")
    return Unmanaged.passUnretained(event)
}
if let tap = CGEvent.tapCreate(tap: .cgSessionEventTap, place: .headInsertEventTap, options: .listenOnly,
                               eventsOfInterest: CGEventMask(UInt64.max), callback: cb, userInfo: nil) {
    CFRunLoopAddSource(CFRunLoopGetMain(), CFMachPortCreateRunLoopSource(kCFAllocatorDefault, tap, 0), .commonModes)
    CGEvent.tapEnable(tap: tap, enable: true)
    log("Event tap (all types) installed")
} else { log("Event tap FAILED") }

let seconds = 120.0
log("Running \(Int(seconds))s. Hands off trackpad. On the laptop screen: 1-finger drag, 2-finger drag, pinch, tap.")
DispatchQueue.main.asyncAfter(deadline: .now() + seconds) {
    log("Event type counts: \(seenTypes.sorted { $0.key < $1.key })")
    log("Done."); exit(0)
}
RunLoop.main.run()
