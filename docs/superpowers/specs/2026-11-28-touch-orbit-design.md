# Fusion touchscreen navigation add-in — design

Date: 2026-11-28
Status: draft for approval

## Intent

The user runs Autodesk Fusion on a MacBook Pro with a built-in touchscreen
(macOS 27.3, Apple M5 Pro). Touch already works in Fusion: a one-finger drag
pans the view, a pinch zooms, and a tap clicks. **What's missing is rotating
the model with your fingers**, and that's the main thing that stops touch from
feeling natural. Pan and zoom feel fine today.

The goal is a Fusion add-in that gives the user this touch mapping in Fusion's
3D view:

| Gesture (touchscreen)  | Today            | With the add-in |
|------------------------|------------------|-----------------|
| One-finger drag        | Pan              | **Orbit**, slightly faster |
| Two-finger drag        | Almost nothing   | **Pan**, slightly faster |
| Pinch                  | Zoom             | Zoom, **slightly faster** |
| Tap                    | Click / select   | Click / select (as today) |

## Goals

- One-finger drag on the touchscreen orbits the model, using Fusion's own
  orbit, so it feels exactly like Shift + trackpad orbit.
- Two-finger drag on the touchscreen pans the model.
- Pinch keeps zooming; taps keep clicking and selecting.
- **All three touch motions are slightly faster than today.** The user finds
  touch orbit (tested with Shift held), pan and zoom all a bit slow.
  Direction is fine as it is. Each motion gets its own speed multiplier,
  defaulting to a modest boost (start around 1.5×) and tuned with the user
  in the manual pass.
- The user can turn the behaviour on and off from inside Fusion.
- Nothing extra to install or grant: no helper app and no macOS permission
  prompts.

## Non-goals

- Touch-friendly UI: bigger buttons, radial menus, on-screen controls.
- Custom camera behaviour, such as orbiting around the touched point or
  adding inertia beyond what Fusion's own orbit gives.
- Mapping the two-finger rotate gesture to anything.
- Windows, or touch displays other than the built-in Mac touchscreen.
- Changing how the trackpad, mouse or keyboard behave.

## Anti-goals (failure even if it "works")

- **Any change to trackpad or mouse behaviour.** Only touchscreen-originated
  events may be altered.
- **Destabilising Fusion.** A bug or a Fusion update must never crash Fusion
  or leave input broken. The worst acceptable outcome is that the add-in
  quietly stops working and Fusion behaves as it does without it.
- **Noticeable lag** in orbit or pan compared with the native trackpad.
- Pan jittering into zoom, or zoom into pan, during a two-finger gesture.

## What the probes established (evidence)

Raw logs and probe code are in `docs/research/touch-probe/`.
`run2-full-fields.log` is the important one; time windows: 5–12 s one-finger
drag, 17–26 s two-finger drag, 30–42 s pinch, 43–57 s trackpad two-finger
scroll.

1. **Touches can't be seen from outside Fusion.** IOHIDManager, a CGEventTap
   (session level, all event types), MultitouchSupport.framework, and a plain
   AppKit test window all saw nothing from the touchscreen. The digitizer
   ("Kiwi", HID usage page 0x0D / usage 0x04) is an `AppleMultitouchDevice`,
   and macOS turns touches into events **inside the receiving app's process**.
   That rules out a separate helper app.
2. **Inside Fusion's process, all touch input is visible** by hooking
   `-[NSApplication sendEvent:]` (Fusion's `NSApp` is a Qt
   `QNSApplication`, shown as `NSKVONotifying_QNSApplication`):
   - One-finger drag → `NSEventTypeScrollWheel` (22), precise deltas, phase
     Began/Changed/Ended, then **momentum** events (`momentumPhase` 1 and 4)
     after the finger lifts.
   - Two-finger drag → mostly **event type 36, `NSEventTypeTranslate`**, with
     `translation={dx, dy}` (CG double fields 119/120, also 139/140), phase
     Began/Changed/Ended. It comes with small `Magnify` (30) and `Rotate`
     (18) events.
   - Pinch → `Magnify` with larger values, plus `Rotate` and some `Translate`.
   - Tap → `LMouseDown`/`LMouseUp`, subtype 0, at the touch point.
3. **Touchscreen and trackpad events can be told apart reliably:**
   - Touchscreen events: CG field 41 (event source PID) == Fusion's own PID
     (they're synthesised in-process). CG fields 87 and 52/85 (hardware
     device / registry IDs) are absent (0). Gesture events carry no `NSTouch`
     objects.
   - Trackpad events: field 87 and 52/85 are non-zero, field 41 is 0, and
     `NSEventTypeGesture` events carry indirect `NSTouch`es.
4. **Orbit is reachable through Fusion's own input path.** The user confirmed
   that holding the keyboard Shift key while dragging one finger on the
   touchscreen orbits the model. So "touch scroll + Shift flag" = Fusion
   orbit, with no camera API involved.

## Approaches considered

| Approach | Verdict |
|---|---|
| **A. Background helper app** that intercepts touches system-wide and rewrites them (the original plan) | **Ruled out by evidence.** Touch events never pass through anything a separate process can observe (finding 1). |
| **B. Helper/add-in driving the camera through Fusion's API** (`viewport.camera`) | Rejected. API camera updates are much slower than native navigation, which would feel laggy (anti-goal), and it would need far more code. |
| **C. Add-in-only, on-screen orbit controls** (a palette with drag pad / buttons) | Rejected. The user wants to rotate by touching the model, not a panel. |
| **D. In-process event rewriting inside a Fusion add-in** | **Chosen by the user.** Hook Fusion's event dispatch from a Python add-in, recognise touchscreen events (finding 3), and rewrite them before Fusion handles them, using Fusion's own navigation. |

Trade-off of D, accepted by the user: it depends on undocumented internals
(Objective-C method swizzling from Python, the new `Translate` event type, CG
field numbers). A Fusion or macOS update could break it, hence the strict
fail-safe requirements below.

## Design

### Shape

A standard Fusion Python add-in, living in this repo, named **FusionTouch**:

```
FusionTouch/
  FusionTouch.manifest
  FusionTouch.py          # Fusion entry points run()/stop(), UI toggle
  touch/
    objc.py               # ctypes bridge: objc runtime, msgSend prototypes, CG calls
    hook.py               # installs/removes the sendEvent: swizzle, fail-safe
    classify.py           # "is this a touchscreen event?" — pure function of event fields
    gestures.py           # pure state machine: input event facts -> output actions
    synth.py              # builds the replacement NSEvents (shifted scroll, pan scroll)
    config.py             # tunables (sensitivities, thresholds), defaults
tests/                    # pytest, runs with system Python, no Fusion required
```

Only `objc.py`, `hook.py` and `synth.py` touch native code. `classify.py` and
`gestures.py` work on plain Python data ("event facts") so they can be
unit-tested against the recorded probe logs.

### Event path

1. On `run()`, swizzle `sendEvent:` on `object_getClass(NSApp)` (as the
   probe did), keeping the original IMP. On `stop()`, restore it.
2. For every event, the hook reads only cheap fields: type, and for candidate
   types (22, 30, 18, 36) the CG fields needed for classification. Anything
   not from the touchscreen goes **straight to the original IMP unchanged**.
3. Touchscreen events go to the gesture state machine, which returns one of:
   *pass through*, *drop*, or *replace with event(s) X*. The hook then calls
   the original IMP with the result.

### Gesture rules

- **One finger (touch `ScrollWheel`, including its momentum events):**
  replace with a copy that has the Shift modifier added **and its scroll
  deltas multiplied by the orbit speed** (consistently across every delta
  representation Fusion might read: NSEvent `scrollingDeltaX/Y`, CG line
  deltas 11/12, fixed-point 93/94, point deltas 96/97). Keep the sign, so
  direction doesn't change. Base it on the copy (`CGEventCreateCopy`
  → `CGEventSetFlags(flags | kCGEventFlagMaskShift)` →
  `+[NSEvent eventWithCGEvent:]`). Fusion then orbits natively. Momentum
  events get the same treatment, so orbit keeps Fusion's normal coast after
  lift-off. (Builder: if coasting orbit feels bad in testing, dropping
  momentum events is a one-line change; raise it with the user.)
- **Two fingers (touch `Translate` / `Magnify` / `Rotate`):** arbitration
  per gesture:
  - On gesture begin, enter *undecided*. Accumulate |translation| and
    |magnification| over the first few events. Lock to **pan** or **zoom**
    once one clearly dominates (thresholds in `config.py`). Hold or drop
    events while undecided; it should last only a few tens of milliseconds.
  - **Pan locked:** turn each `Translate` into a synthesised continuous
    (pixel-unit) scroll event with the matching phase (Began/Changed/Ended)
    and deltas = translation × pan speed (which also covers the
    "slightly faster" requirement), **no** Shift, at the
    gesture's location and window. Drop `Magnify`/`Rotate` until the gesture
    ends.
  - **Zoom locked:** replace each `Magnify` with a copy whose
    magnification is multiplied by the zoom speed, and drop
    `Translate`/`Rotate`. The probe log shows the magnification value in
    several CG fields (doubles 113/114/116/118, and the same value as
    float bits in 115/117/164); all must be scaled consistently.
    Verify which one Fusion reads.
  - `Rotate` is always dropped.
  - Gesture end (Ended/Cancelled phase on any of the three, or a timeout
    when events stop) resets to idle and makes sure the synthesised scroll
    stream gets an Ended phase, so Fusion never thinks a pan is still in
    progress.
- **Taps / mouse-button events:** never touched.
- If the user is physically holding Shift during a one-finger drag, the
  result is the same orbit; no special handling.

### Where the remapping applies (my call, after the builder check)

- **Only over the 3D canvas.** Touch over the Browser tree, Timeline,
  toolbars, dialogs, palettes, the Data Panel and text fields must behave
  exactly as today. Adding Shift there would turn scrolling into
  horizontal scrolling. So each candidate touch event needs a hit test:
  which view is under `locationInWindow`, and is it the graphics canvas?
- The canvas view's class/identity isn't known yet (the probes only saw
  events that were already over the canvas). The first build step includes
  a quick probe to find it, plus a crash-safe way to check it per event:
  only call methods that exist on `NSWindow` / `NSView` (`contentView`,
  `hitTest:`, `class`), and cache the result per gesture, not per event.
- The **Drawing** workspace (2D sheets) passes everything through
  unchanged; orbit doesn't exist there. Sketch mode inside Design keeps
  the remapping, because orbiting while sketching is normal in Fusion.
- If the canvas can't be identified reliably, the add-in does not remap at
  all (fail-safe). It does not fall back to remapping everywhere.

### Build order (my call)

1. **Go/no-go spike first:** rewrite touch scroll events with an added
   Shift flag inside `sendEvent:` and confirm Fusion orbits **with no
   physical key held**. So far only the physical Shift key has been
   tested, and Fusion/Qt might read live keyboard state instead of the
   event's flags. In the same spike, check that scaling the copied deltas
   actually changes orbit speed (Fusion reads at least one of the delta
   fields). Also probe the canvas view identity here.
   If the Shift rewrite doesn't orbit, **stop and come back to the user**.
   Don't fake global modifier state (that risks a stuck Shift for
   keyboard and mouse, an anti-goal).
2. Then the classifier and gesture state machine with unit tests, then
   the toggle UI, then the fail-safes and the manual acceptance pass.

### Classifier strictness and updates (my call)

- Treat an event as touchscreen only when **both** hold: field 41 ==
  Fusion's PID **and** fields 87/52/85 are all 0. Everything else passes
  through.
- Known input devices on this Mac (from the HID listing): built-in
  trackpad and keyboard, a Logitech MX Mechanical Mini keyboard, and a
  Glorious Model O 2 Mini mouse. No SpaceMouse, tablet or Sidecar was seen.
  The manual test pass covers the mouse and external keyboard (Shift held
  while mouse-scrolling must behave as before).
- No version allowlist. The add-in keeps running after Fusion/macOS
  updates and relies on the startup checks (the `sendEvent:` method exists
  on NSApp's class, `NSEventTypeTranslate`/required selectors resolve, and
  the canvas view can be found) plus the error-rate kill switch. If touch
  behaves oddly after an update, the user turns it off with the toggle.
  The "self-check of classification fields" mentioned below means these
  structural checks; no touch event is needed at startup.

### Two-finger pan feel (my call)

- The content follows the fingers (direct manipulation), checked against
  the user's natural-scrolling setting during the manual pass.
- No coasting after lift-off: `Translate` has no momentum phase, and
  synthesising one would add a timer-driven event stream with its own
  failure modes. It can be added later if the user wants it.

### Testing logistics

- Every in-Fusion check is a session with the user at the touchscreen
  MacBook. Unit tests and the outside-Fusion smoke test run without them.
  Installing development builds into the user's Fusion AddIns folder (by
  symlink) is expected.

### On/off control

- A toggle command, "Touch Navigation", in Fusion's toolbar (UTILITIES tab
  → ADD-INS panel is fine; builder's call). Its state persists across
  sessions (a small JSON file next to the add-in, or Fusion's attribute
  store; builder's call).
- When off, the hook stays installed but passes everything through, or is
  removed; builder's call. Either way, off behaves exactly like no add-in.

### Fail-safe requirements (anti-goal enforcement)

- Every native call made in the hook must be valid for that event type.
  Calling a selector that raises an Objective-C exception would crash
  Fusion. (The probe crashed exactly this way once, by calling `subtype` on
  a key event.)
- The hook body is wrapped so that any Python exception falls through to
  the original IMP with the **original** event.
- If errors repeat (e.g. more than N in a short window), the add-in removes
  its hook, restores the original IMP, and shows the user one message
  saying touch navigation was turned off and why.
- If at startup the expected class/selector isn't found, or a self-check of
  the classification fields fails, the add-in doesn't hook and tells the
  user once.
- `stop()` always restores the original IMP. ctypes callback objects are
  kept alive for the lifetime of the hook.
- No logging per event in normal operation; an optional debug log behind a
  config flag, written in the same format as the probe logs.

### Performance

The hook runs Python per event (~120 Hz during gestures). Non-candidate
events must exit after a single type check. Target: no perceptible
difference from the trackpad; measure hook time with the debug flag during
development.

### Testing

- **Unit (pytest, no Fusion):** `classify.py` and `gestures.py`, fed with
  event facts parsed from `docs/research/touch-probe/run2-full-fields.log`
  (and hand-written sequences for edge cases: undecided→pan,
  undecided→zoom, gesture ended mid-arbitration, trackpad scroll interleaved
  with touch). The log throttled events, so some phase edges are missing.
  Tests must not assume every Ended phase is present; the state machine
  needs the timeout path anyway.
- **Smoke test outside Fusion:** load `objc.py`/`synth.py` in system Python
  with AppKit loaded. Build a shifted scroll event and a synthesised pan
  scroll from synthetic events, and check their fields. (The probe used
  this technique successfully.)
- **Manual in Fusion (the real acceptance test), with the user:**
  one-finger orbit; two-finger pan without zoom jitter; pinch zoom without
  pan jitter; tap-select; trackpad two-finger scroll and pinch unchanged;
  mouse unchanged; toggle off returns to today's behaviour; stop/restart
  the add-in repeatedly without crashing.

### Install and development workflow

- The add-in lives in the repo. Installation is a symlink from Fusion's
  AddIns folder
  (`~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/`)
  to `FusionTouch/`, via a small script plus README instructions. If
  Fusion's add-in loader doesn't accept a symlink, fall back to adding the
  repo folder through the "+" button in Scripts and Add-Ins.
- `runOnStartup: true` once it's stable, so touch navigation is always on.
- Remove the throwaway `TouchProbe` add-in from the AddIns folder once
  FusionTouch works (the probe code is preserved in `docs/research/`).

## Constraints

- Fusion's bundled Python, standard library only (`ctypes`); no PyObjC or
  other installs.
- macOS only (`supportedOS: mac`).
- Relies on Fusion's default navigation, where Shift + touch/trackpad scroll
  orbits and plain scroll pans. If the user changes Fusion's navigation
  preferences, the mapping may change.

## Left to the builder

- Arbitration thresholds and gesture timeout.
- Exact speed multipliers: orbit, pan and zoom each have their own value
  in `config.py`, starting around 1.5× and tuned with the user. They're
  read at gesture start, so changing one doesn't need a Fusion restart
  (an in-Fusion settings UI isn't required).
- How to build the synthesised pan scroll event (`CGEventCreateScrollWheelEvent2`
  with pixel units + setting the continuous / phase / point-delta fields, or
  copying a template event); verify against the fields recorded in the probe
  logs for real scroll events.
- Toggle placement and persistence mechanism.
- Whether the "off" state unhooks or passes through.

## Addendum after acceptance testing (Task 9)

Two-finger pan and pinch cannot be met by rewriting events on macOS 27: a plain two-finger
drag on the touch screen produces no event at all, and once anything claims two-finger
touches the system's pinch events stop too (`docs/research/acceptance.md`). The add-in
therefore attaches its own two-finger `NSPanGestureRecognizer` and a pinch recognizer
(a subclass of `NSMagnificationGestureRecognizer` that gives up on a one-finger drag) to the
3D canvas view and converts them into the scroll and magnify events Fusion already handles.
One-finger orbit (Shift-scroll rewrite) is unchanged. The event-based two-finger path remains
only as a fallback where the recognizers are unavailable (macOS before 27).
