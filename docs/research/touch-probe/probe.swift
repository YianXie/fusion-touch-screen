// THROWAWAY PROBE: logs raw touchscreen HID reports and the scroll/gesture
// events macOS generates from them, so we can see whether finger count is
// observable and how it correlates with the events Fusion receives.
import Foundation
import IOKit.hid
import CoreGraphics
import AppKit

let logPath = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "probe.log"
FileManager.default.createFile(atPath: logPath, contents: nil)
let logHandle = FileHandle(forWritingAtPath: logPath)!
let t0 = Date()
func log(_ s: String) {
    let line = String(format: "%8.3f ", Date().timeIntervalSince(t0)) + s
    print(line)
    logHandle.write((line + "\n").data(using: .utf8)!)
}

// ---------- Permissions ----------
log("IOHID listen access: \(IOHIDCheckAccess(kIOHIDRequestTypeListenEvent).rawValue) (0=granted,1=denied,2=unknown)")
if IOHIDCheckAccess(kIOHIDRequestTypeListenEvent) != kIOHIDAccessTypeGranted {
    log("Requesting Input Monitoring access...")
    _ = IOHIDRequestAccess(kIOHIDRequestTypeListenEvent)
}
log("CG listen preflight: \(CGPreflightListenEventAccess())")
if !CGPreflightListenEventAccess() { _ = CGRequestListenEventAccess() }

// ---------- Channel 1: raw digitizer ----------
let usageNames: [UInt32: String] = [
    0x42: "TipSwitch", 0x47: "Confidence", 0x48: "Width", 0x49: "Height",
    0x51: "ContactID", 0x54: "ContactCount", 0x56: "ScanTime", 0x32: "InRange",
]
var lastContactCount = -1
var tipByContact: [Int: Int] = [:]
var currentContact = -1

let manager = IOHIDManagerCreate(kCFAllocatorDefault, IOOptionBits(kIOHIDOptionsTypeNone))
IOHIDManagerSetDeviceMatching(manager, [
    kIOHIDDeviceUsagePageKey: 0x0D, kIOHIDDeviceUsageKey: 0x04,
] as CFDictionary)

IOHIDManagerRegisterDeviceMatchingCallback(manager, { _, _, _, device in
    let name = IOHIDDeviceGetProperty(device, kIOHIDProductKey as CFString) as? String ?? "?"
    log("HID device matched: \(name)")
}, nil)

IOHIDManagerRegisterInputValueCallback(manager, { _, _, _, value in
    let el = IOHIDValueGetElement(value)
    let page = IOHIDElementGetUsagePage(el)
    let usage = IOHIDElementGetUsage(el)
    let v = IOHIDValueGetIntegerValue(value)
    if page == 0x0D {
        switch usage {
        case 0x51: currentContact = v
        case 0x42:
            if tipByContact[currentContact] != v {
                tipByContact[currentContact] = v
                let down = tipByContact.values.filter { $0 != 0 }.count
                log("HID contact \(currentContact) tip=\(v)  -> fingers down (tip-tracked)=\(down)")
            }
        case 0x54:
            if v != lastContactCount { lastContactCount = v; log("HID ContactCount=\(v)") }
        default: break
        }
    }
}, nil)

IOHIDManagerScheduleWithRunLoop(manager, CFRunLoopGetMain(), CFRunLoopMode.defaultMode.rawValue)
let openRes = IOHIDManagerOpen(manager, IOOptionBits(kIOHIDOptionsTypeNone))
log("IOHIDManagerOpen result: \(openRes) (0 = ok)")

// ---------- Channel 2: events macOS synthesizes ----------
var lastScrollLog = Date.distantPast
let types: [CGEventType] = [.scrollWheel, .leftMouseDown, .leftMouseUp, .leftMouseDragged, .mouseMoved,
                            .otherMouseDown, .otherMouseDragged]
var mask: CGEventMask = 0
for t in types { mask |= (1 << t.rawValue) }
for raw: UInt32 in [29, 30, 31, 18, 19, 20] { mask |= (1 << CGEventMask(raw)) } // gesture/magnify/swipe/rotate/etc

let cb: CGEventTapCallBack = { _, type, event, _ in
    let app = NSWorkspace.shared.frontmostApplication?.localizedName ?? "?"
    let flags = event.flags.rawValue
    switch type {
    case .scrollWheel:
        let phase = event.getIntegerValueField(.scrollWheelEventScrollPhase)
        let mom = event.getIntegerValueField(.scrollWheelEventMomentumPhase)
        let cont = event.getIntegerValueField(.scrollWheelEventIsContinuous)
        let dy = event.getDoubleValueField(.scrollWheelEventPointDeltaAxis1)
        let dx = event.getDoubleValueField(.scrollWheelEventPointDeltaAxis2)
        // throttle mid-gesture spam, but always log phase changes
        if phase != 2 || Date().timeIntervalSince(lastScrollLog) > 0.15 {
            lastScrollLog = Date()
            log("EV scroll phase=\(phase) mom=\(mom) cont=\(cont) dx=\(dx) dy=\(dy) flags=0x\(String(flags, radix: 16)) fingersHID=\(tipByContact.values.filter{$0 != 0}.count) app=\(app)")
        }
    case .mouseMoved, .leftMouseDragged:
        break // too noisy; clicks below are enough
    default:
        var extra = ""
        if let ns = NSEvent(cgEvent: event) {
            extra = " ns=\(ns.type.rawValue)"
            if ns.type == .magnify { extra += " mag=\(ns.magnification)" }
            if ns.type == .rotate { extra += " rot=\(ns.rotation)" }
            if ns.type == .gesture || ns.type == .magnify || ns.type == .rotate {
                extra += " phase=\(ns.phase.rawValue) touches(any)=\(ns.touches(matching: .any, in: nil).count)"
            }
        }
        log("EV type=\(type.rawValue)\(extra) loc=\(event.location) fingersHID=\(tipByContact.values.filter{$0 != 0}.count) app=\(app)")
    }
    return Unmanaged.passUnretained(event)
}

if let tap = CGEvent.tapCreate(tap: .cgSessionEventTap, place: .headInsertEventTap, options: .listenOnly,
                               eventsOfInterest: mask, callback: cb, userInfo: nil) {
    let src = CFMachPortCreateRunLoopSource(kCFAllocatorDefault, tap, 0)
    CFRunLoopAddSource(CFRunLoopGetMain(), src, .commonModes)
    CGEvent.tapEnable(tap: tap, enable: true)
    log("Event tap installed")
} else {
    log("Event tap FAILED (missing Input Monitoring permission?)")
}

let seconds = 90.0
log("Probe running for \(Int(seconds))s. Drag 1 finger, then 2 fingers, then pinch, then tap — on the built-in screen.")
DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { log("Done."); exit(0) }
RunLoop.main.run()
