// THROWAWAY PROBE v4: a plain window that logs every event AppKit hands to an
// app, to see what touchscreen input looks like from *inside* an app (which is
// where a Fusion add-in runs). Touch inside the big window.
import AppKit

let logPath = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "probe4.log"
FileManager.default.createFile(atPath: logPath, contents: nil)
let logHandle = FileHandle(forWritingAtPath: logPath)!
let t0 = Date()
func log(_ s: String) {
    let line = String(format: "%8.3f ", Date().timeIntervalSince(t0)) + s
    print(line)
    logHandle.write((line + "\n").data(using: .utf8)!)
}

var lastLogged: [UInt: Date] = [:]

func describe(_ e: NSEvent) -> String {
    var s = "type=\(e.type.rawValue)"
    switch e.type {
    case .scrollWheel:
        s += " scroll phase=\(e.phase.rawValue) mom=\(e.momentumPhase.rawValue) precise=\(e.hasPreciseScrollingDeltas) dx=\(e.scrollingDeltaX) dy=\(e.scrollingDeltaY) direct=\(e.isDirectionInvertedFromDevice)"
    case .magnify: s += " magnify phase=\(e.phase.rawValue) m=\(e.magnification)"
    case .rotate: s += " rotate phase=\(e.phase.rawValue) r=\(e.rotation)"
    case .smartMagnify: s += " smartMagnify"
    case .leftMouseDown, .leftMouseUp, .leftMouseDragged, .rightMouseDown, .rightMouseUp, .otherMouseDown, .otherMouseUp, .otherMouseDragged:
        s += " mouse btn=\(e.buttonNumber) clicks=\(e.clickCount) sub=\(e.subtype.rawValue) pressure=\(e.pressure)"
    case .pressure: s += " pressure stage=\(e.stage) p=\(e.pressure)"
    case .tabletPoint, .tabletProximity: s += " tablet"
    case .gesture, .beginGesture, .endGesture: s += " gesture phase=\(e.phase.rawValue)"
    default: break
    }
    if [.gesture, .magnify, .rotate, .scrollWheel, .beginGesture, .endGesture].contains(e.type) {
        let all = e.allTouches()
        if !all.isEmpty {
            let direct = all.filter { $0.type == .direct }.count
            s += " touches=\(all.count) direct=\(direct) indirect=\(all.count - direct)"
        }
    }
    return s + " flags=0x\(String(e.modifierFlags.rawValue, radix: 16))"
}

final class App: NSApplication {
    override func sendEvent(_ e: NSEvent) {
        let t = e.type.rawValue
        let throttled: Set<NSEvent.EventType> = [.mouseMoved, .leftMouseDragged, .gesture, .scrollWheel, .magnify, .rotate]
        let phaseEdge = (e.type == .scrollWheel || e.type == .magnify || e.type == .rotate) && e.phase != .changed && e.phase != []
        if !throttled.contains(e.type) || phaseEdge || Date().timeIntervalSince(lastLogged[t] ?? .distantPast) > 0.15 {
            lastLogged[t] = Date()
            log("APP " + describe(e))
        }
        super.sendEvent(e)
    }
}

final class TouchView: NSView {
    override init(frame: NSRect) {
        super.init(frame: frame)
        allowedTouchTypes = [.direct, .indirect]
        wantsRestingTouches = true
    }
    required init?(coder: NSCoder) { fatalError() }
    override var acceptsFirstResponder: Bool { true }
    private func t(_ name: String, _ e: NSEvent) {
        let all = e.touches(matching: .touching, in: self)
        let direct = all.filter { $0.type == .direct }.count
        log("VIEW \(name) touching=\(all.count) direct=\(direct)")
    }
    override func touchesBegan(with e: NSEvent) { t("touchesBegan", e) }
    override func touchesEnded(with e: NSEvent) { t("touchesEnded", e) }
    override func touchesCancelled(with e: NSEvent) { t("touchesCancelled", e) }
    override func draw(_ r: NSRect) {
        NSColor.windowBackgroundColor.setFill(); r.fill()
        let msg = "Touch here: 1-finger drag, 2-finger drag, pinch, tap. Hands off trackpad."
        msg.draw(at: NSPoint(x: 40, y: bounds.midY), withAttributes: [.font: NSFont.systemFont(ofSize: 22)])
    }
}

let app = App.shared
app.setActivationPolicy(.regular)
let screen = NSScreen.main!.visibleFrame
let win = NSWindow(contentRect: screen.insetBy(dx: 60, dy: 60), styleMask: [.titled, .closable], backing: .buffered, defer: false)
win.title = "Touch probe — touch inside this window"
win.contentView = TouchView(frame: win.contentRect(forFrameRect: win.frame))
win.makeKeyAndOrderFront(nil)
app.activate(ignoringOtherApps: true)
log("Window up. Touch inside it. Closes in 120s.")
DispatchQueue.main.asyncAfter(deadline: .now() + 120) { log("Done."); exit(0) }
app.run()
