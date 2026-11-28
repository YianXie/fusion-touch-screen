# FusionTouch (touchscreen orbit/pan/zoom) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Fusion Python add-in that makes a one-finger touchscreen drag orbit, a two-finger drag pan, and a pinch zoom (all a little faster than today) in Fusion's 3D canvas, without changing trackpad, mouse or keyboard behaviour.

**Architecture:** The add-in swizzles `-[NSApplication sendEvent:]` inside Fusion's process with Python `ctypes`. It recognises touchscreen-originated events by their CG fields and rewrites them before Fusion sees them. One-finger scrolls get a Shift flag plus scaled deltas (Fusion's native orbit). Two-finger `Translate` events become synthesised scrolls (pan). `Magnify` events get a scaled magnification. Decision logic is pure Python (unit-tested against recorded probe logs); native code is confined to three small modules.

**Tech Stack:** Python 3.14 (Fusion's bundled interpreter; standard library only, `ctypes`), Objective-C runtime + CoreGraphics via `ctypes`, Fusion API (`adsk.core`), pytest (run with `uv run --with pytest`, outside Fusion).

**Spec:** `docs/superpowers/specs/2026-11-28-touch-orbit-design.md` (read it first; its "What the probes established" section defines every CG field number used below). Evidence: `docs/research/touch-probe/run2-full-fields.log`. Time windows in it: 5–12 s one-finger drag, 17–26 s two-finger drag, 30–42 s pinch, 43–57 s trackpad two-finger scroll.

## Global Constraints

- Standard library only inside the add-in (`ctypes`, `json`, `os`, `time`, `threading`, `dataclasses`). No PyObjC, no pip installs. Fusion's interpreter is Python 3.14.
- `supportedOS: mac`. Fusion add-in folder name and entry file: `FusionTouch/FusionTouch.py`.
- Only events where **CG field 41 == Fusion's PID and CG fields 87, 52 and 85 are all 0** may be changed. Everything else goes to the original `sendEvent:` IMP unchanged.
- Remap only when the gesture began over the 3D canvas, and never in the Drawing workspace.
- Never call an Objective-C selector that isn't valid for the event's type (an ObjC exception crashes Fusion). For type 36 (`Translate`), read only CG fields, never NSEvent selectors.
- Any Python exception in the hook → dispatch the original event unchanged. More than 5 errors within 10 s → unhook and show one message.
- Default speeds: orbit 1.5, pan 1.5, zoom 1.5 (tuned with the user in Task 9).
- No coasting for two-finger pan. Rotate (type 18) touch events are always dropped.
- No per-event logging unless `debug_log` is true in settings.

## Review Focus

1. **Gesture starts over a panel (browser tree, timeline, dialog):** touch scroll there must scroll as today, with no Shift and no scaling. Test: `test_adapter_passes_through_when_not_over_canvas` (Task 6).
2. **Physical Shift held while trackpad- or mouse-scrolling:** must be untouched. Test: `test_trackpad_scroll_with_shift_is_not_touch` (Task 3).
3. **Two-finger pan whose Ended event never arrives** (lost, or events just stop): Fusion must not be left mid-pan. Test: `test_pan_timeout_emits_ended_scroll` (Task 4).
4. **Add-in stopped or toggled off mid-pan:** a closing Ended scroll is emitted before passing everything through. Test: `test_reset_mid_pan_emits_ended_scroll` (Task 4).
5. **Corrupt or hand-edited settings file:** defaults are used per bad key and the add-in still starts. Test: `test_invalid_values_fall_back_per_key` (Task 2).

---

## Amendments after Task 1 (binding; they override the task text below)

Source: `docs/research/spike-results.md`.

1. **Orbit needs a scoped modifier override.** Shift in the event's flags alone doesn't orbit. `EventHook` (Task 7) also swizzles the class method `+[NSEvent modifierFlags]` (on `object_getClass(NSEvent)`); while a forced dispatch is in progress, it ORs in `0x20000`, and outside one it returns the original value untouched. The adapter's `handle()` and `tick()` return **`list[tuple[int, bool]]`** (`(nsevent, force_shift)`) instead of a list of pointers. `ShiftedScroll` → `force_shift=True`; everything else → False. `EventHook.dispatch(nsevent, force_shift=False)`. `remove()` restores both IMPs. Add Task 7 tests `test_forced_dispatch_reports_shift` (inside the recording original, `send_ulong(cls('NSEvent'), sel('modifierFlags')) & 0x20000` is non-zero) and `test_flags_override_inactive_outside_dispatch`.
2. **Delta fields:** `shifted_scroll` scales only doubles 93/94 and ints 96/97 (never writes 11/12). `scaled_magnify` writes only double 113 (plus int 132 for phase, and type/subtype as stated). Drop the 114–118/164 writes.
3. **No variadic CG calls.** Replace `objc.cg_scroll_event` with `cg_create(cg_type: int) -> int` (`CGEventCreate(NULL)` + `CGEventSetType`). `pan_scroll` builds from `cg_create(22)` and sets: 88=1; 99 = CG scroll phase for the NSEventPhase (`{PH_BEGAN: 1, PH_CHANGED: 2, PH_ENDED: 4, PH_CANCELLED: 8, PH_MAY_BEGIN: 128}`); ints 96/97 = round(dy)/round(dx), non-zero inputs stay non-zero; doubles 93/94 = dy/10, dx/10 (the observed point:fixed ratio); int 51 and location from the template. `scaled_magnify` keeps `CGEventSetType(copy, 29)` + int 110 = 8. Tests in Task 5 build events with `cg_create` too.
4. **Canvas detection by size, not class** (every Fusion view is `QNSView`). `is_over_canvas(nsevent, viewport_px: tuple) -> bool`: take the **deepest** hit view (no superview walk). Its `bounds` size × `[window backingScaleFactor]` must be within 4 px of `viewport_px` on both axes. Nil window/view or a `(0, 0)` viewport → False. `TouchAdapter.__init__(self, cfg, own_pid, viewport_px: Callable[[], tuple])`; it calls `viewport_px()` only at gesture start. Task 8 passes `lambda: (app.activeViewport.width, app.activeViewport.height)`. Task 6 test `test_is_over_canvas_false_without_window`. Task 8 manual step adds: a one-finger drag starting over the Browser panel must not rotate the model.
5. **Product gate:** `DESIGN_PRODUCT_TYPE = "DesignProductType"`. `TouchAdapter.set_product(product_type: str) -> list` replaces `set_drawing`; remapping happens only when the active product type equals it (Drawing, CAM etc. pass through). `CG132_PHASE_MAP = {1: PH_BEGAN, 2: PH_CHANGED, 4: PH_ENDED, 8: PH_CANCELLED}`; `cg132_for` is its inverse.
6. Task 8's startup checks drop `CANVAS_VIEW_CLASS`, and add `responds(cls('NSView'), 'hitTest:')` and `responds(cls('NSWindow'), 'backingScaleFactor')`.

## File Structure

```
FusionTouch/
  FusionTouch.manifest      # Fusion add-in manifest
  FusionTouch.py            # run()/stop(), toggle command, workspace tracking, tick custom event
  touch/__init__.py
  touch/config.py           # Config dataclass, load/save settings.json        (pure)
  touch/facts.py            # EventFacts dataclass, is_touchscreen(), phase constants (pure)
  touch/gestures.py         # GestureMachine + Action dataclasses               (pure)
  touch/objc.py             # ctypes bridge: objc runtime, typed msgSend, CG functions (native)
  touch/synth.py            # build replacement events from actions             (native)
  touch/adapter.py          # read_facts(), canvas hit test, TouchAdapter glue   (native)
  touch/hook.py             # EventHook: swizzle sendEvent:, fail-safe          (native)
spikes/ShiftSpike/          # Task 1 throwaway spike add-in
tests/
  conftest.py               # puts FusionTouch/ on sys.path
  logparse.py               # parses probe logs into EventFacts
  test_config.py  test_facts.py  test_gestures.py      # pure, run anywhere
  test_synth_native.py  test_adapter_native.py  test_hook_native.py   # need macOS + AppKit (skip otherwise)
tools/install.sh            # symlink FusionTouch/ into Fusion's AddIns folder
.gitignore                  # FusionTouch/settings.json, FusionTouch/debug.log, __pycache__/
```

Run all tests with: `uv run --with pytest pytest -q` from the repo root.

---

### Task 1: Go/no-go spike in Fusion (manual gate)

Confirms the four unknowns the design depends on. **If step 5 shows that a code-added Shift does not orbit, STOP and report to the user. Do not continue to Task 2.**

**Files:**
- Create: `spikes/ShiftSpike/ShiftSpike.manifest`, `spikes/ShiftSpike/ShiftSpike.py`
- Create: `docs/research/spike-results.md`

**Interfaces:**
- Consumes: the ctypes bridge in `docs/research/touch-probe/TouchProbe.py` (copy what's needed: typed `objc_msgSend`, `sel()`, the `sendEvent:` swizzle, `cg_fields()`).
- Produces: `docs/research/spike-results.md`, containing the values later tasks need: `CANVAS_VIEW_CLASS` (string), `CG132_PHASE_MAP` (dict int → NSEventPhase int), `DRAWING_PRODUCT_TYPE` (string), and yes/no for each check.

- [ ] **Step 1: Write the spike add-in.** It swizzles `sendEvent:` on `object_getClass(NSApp)`. For events of type 22 where CG field 41 == `os.getpid()` and fields 87/52/85 == 0:
  - copy the CGEvent (`CGEventCreateCopy`) and OR `0x20000` (`kCGEventFlagMaskShift`) into its flags;
  - multiply double fields 93/94/96/97 by 1.5 and int fields 11/12/96/97 by 1.5 (rounded, keep sign);
  - pass `+[NSEvent eventWithCGEvent:]` of the copy to the original IMP, then `CFRelease` the copy.

  For type 30 touch events, scale double fields 113/114/116/118 by 1.5, and int fields 115/117/164 as float bits (`struct.unpack('<f', struct.pack('<i', v))` → ×1.5 → back). Log one line per touch-gesture phase edge to `spikes/ShiftSpike/spike.log` with: type, CG 132, NSEvent phase (types 22/30 only), and the class names of the hit view and its first 6 superviews. Get the hit view with `[[win contentView] hitTest: [[[win contentView] superview] convertPoint:locationInWindow fromView:nil]]`, where `win = [event window]`, and skip it if nil. On `run()`, also log `app.activeProduct.productType`. Register `ui.workspaceActivated` to log `app.activeProduct.productType` on every workspace switch.
- [ ] **Step 2: Install it.** `ln -s "$PWD/spikes/ShiftSpike" "$HOME/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/ShiftSpike"`. Ask the user to save their work, then run it from Utilities → Add-Ins.
- [ ] **Step 3: User session, by touch with no keyboard keys held:** one-finger drag in the canvas; two-finger drag; pinch; one-finger drag over the Browser tree; one-finger drag over the Timeline; switch to a Drawing (or open the Drawing workspace) and back.
- [ ] **Step 4: Read `spike.log` and write `docs/research/spike-results.md`:** the canvas view class (a class seen in the hit chain for canvas touches but not for Browser/Timeline touches), the CG 132 values for Translate Began/Changed/Ended, the Drawing `productType` string, and the user's verdicts on the questions below.
- [ ] **Step 5: Gate questions for the user:** Did one-finger drag orbit with no Shift key held? Was orbit faster than before? Was pinch-zoom faster? Did the Browser/Timeline still scroll? (The spike remaps everywhere; a "no" on that last one is expected and fine.) If orbit failed, stop here.
- [ ] **Step 6: Remove the spike symlink and commit.**

```bash
rm "$HOME/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/ShiftSpike"
git add spikes/ShiftSpike docs/research/spike-results.md
git commit -m "spike: confirm Shift rewrite orbits, record canvas class and phase codes"
```

---

### Task 2: Add-in scaffold and settings

**Files:**
- Create: `FusionTouch/FusionTouch.manifest`, `FusionTouch/FusionTouch.py` (empty `run`/`stop` for now), `FusionTouch/touch/__init__.py`, `FusionTouch/touch/config.py`, `.gitignore`, `tests/conftest.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces:
  - `@dataclass class Config` with fields and defaults: `enabled: bool = True`, `orbit_speed: float = 1.5`, `pan_speed: float = 1.5`, `zoom_speed: float = 1.5`, `pan_invert: bool = False`, `pan_lock_px: float = 6.0`, `zoom_lock: float = 0.03`, `max_undecided_s: float = 0.15`, `gesture_timeout_s: float = 0.3`, `debug_log: bool = False`
  - `load_config(path: str) -> Config` (missing or unreadable file → all defaults; unknown keys ignored; a key whose value has the wrong type, or a speed/threshold ≤ 0, → that key's default)
  - `save_config(cfg: Config, path: str) -> None` (JSON, atomic write via temp file + `os.replace`)
  - `SETTINGS_PATH: str` = `FusionTouch/settings.json`, computed relative to `config.py`

Manifest: copy the shape of `docs/research/touch-probe/TouchProbe.manifest`, with a new UUID, description "Touchscreen orbit, pan and zoom for Fusion's 3D view.", `"runOnStartup": false` (Task 9 flips it).

- [ ] **Step 1: Write the failing tests.** `test_missing_file_gives_defaults`, `test_round_trip` (save then load equals the original), `test_unknown_keys_ignored`, and `test_invalid_values_fall_back_per_key`:

```python
def test_invalid_values_fall_back_per_key(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text('{"orbit_speed": "fast", "pan_speed": -2, "zoom_speed": 2.0, "enabled": false}')
    cfg = load_config(str(p))
    assert cfg.orbit_speed == 1.5 and cfg.pan_speed == 1.5
    assert cfg.zoom_speed == 2.0 and cfg.enabled is False

def test_corrupt_json_gives_defaults(tmp_path):
    p = tmp_path / "settings.json"; p.write_text("{not json")
    assert load_config(str(p)) == Config()
```

- [ ] **Step 2: Run them and confirm they fail.** `uv run --with pytest pytest tests/test_config.py -q` → fails (ImportError).
- [ ] **Step 3: Implement `config.py`, the manifest, the stub entry file, `.gitignore` and `conftest.py`.** `conftest.py` inserts `<repo>/FusionTouch` at the front of `sys.path`.
- [ ] **Step 4: Run the tests and confirm they pass.** Same command → all pass.
- [ ] **Step 5: Commit** — `git commit -m "feat: add FusionTouch scaffold and settings"`

---

### Task 3: Event facts, touchscreen classifier, probe-log parser

**Files:**
- Create: `FusionTouch/touch/facts.py`, `tests/logparse.py`
- Test: `tests/test_facts.py`

**Interfaces:**
- Produces (in `facts.py`):
  - Phase constants (NSEventPhase values): `PH_NONE=0, PH_BEGAN=1, PH_STATIONARY=2, PH_CHANGED=4, PH_ENDED=8, PH_CANCELLED=16, PH_MAY_BEGIN=32`
  - Kind constants: `SCROLL="scroll"` (type 22), `MAGNIFY="magnify"` (30), `ROTATE="rotate"` (18), `TRANSLATE="translate"` (36), `OTHER="other"`
  - `@dataclass(frozen=True) class EventFacts: kind: str; phase: int; momentum_phase: int; dx: float; dy: float; magnification: float; flags: int; source_pid: int; device_ids: tuple; timestamp: float; over_canvas: bool`. `dx`/`dy` are scroll deltas for SCROLL and translation for TRANSLATE. `device_ids` = (CG87, CG52, CG85).
  - `is_touchscreen(f: EventFacts, own_pid: int) -> bool`: `f.kind != OTHER and f.source_pid == own_pid and not any(f.device_ids)`
- Produces (in `tests/logparse.py`): `parse_log(path: str, pid: int) -> list[EventFacts]`. It parses only lines whose 2nd token is `APP` and that contain `|| CG `. Type comes from the NSEvent description (`type=ScrollWheel|Magnify|Rotate|Translate`). Phase comes from the description's `phase=...` text mapped to the PH_ constants (scroll `phase=` / `momentumPhase=`, magnify/rotate `phase:`). For Translate, dx/dy come from CG doubles 119/120; magnification from `magnification=`. `source_pid` = CG41 (0 if absent); device ids = CG87/52/85 (0 if absent); flags from `flags=0x..`; `timestamp` = the first column; `over_canvas=True`. The probe's Fusion PID was 17587.

- [ ] **Step 1: Write the failing tests.**

```python
LOG = "docs/research/touch-probe/run2-full-fields.log"
def window(evs, a, b, kind): return [e for e in evs if a <= e.timestamp < b and e.kind == kind]

def test_touch_scrolls_are_touchscreen():
    evs = parse_log(LOG, 17587)
    assert window(evs, 5, 12, SCROLL) and all(is_touchscreen(e, 17587) for e in window(evs, 5, 12, SCROLL))

def test_trackpad_scrolls_are_not_touchscreen():
    evs = parse_log(LOG, 17587)
    assert window(evs, 43, 57, SCROLL) and not any(is_touchscreen(e, 17587) for e in window(evs, 43, 57, SCROLL))

def test_translate_events_parse_with_translation():
    t = window(parse_log(LOG, 17587), 17, 26, TRANSLATE)
    assert len(t) > 50 and any(abs(e.dx) > 0 for e in t)

def test_trackpad_scroll_with_shift_is_not_touch():
    f = EventFacts(SCROLL, PH_CHANGED, 0, 1.0, 0.0, 0.0, 0x20000, 0, (4294971511, 1454915, 1454915), 0.0, True)
    assert not is_touchscreen(f, 17587)

def test_other_pid_is_not_touch():
    f = EventFacts(SCROLL, PH_CHANGED, 0, 1.0, 0.0, 0.0, 0, 999, (0, 0, 0), 0.0, True)
    assert not is_touchscreen(f, 17587)
```

- [ ] **Step 2: Run them and confirm they fail.** `uv run --with pytest pytest tests/test_facts.py -q` → fails (ImportError).
- [ ] **Step 3: Implement `facts.py` and `logparse.py`.**
- [ ] **Step 4: Run the tests and confirm they pass.**
- [ ] **Step 5: Commit** — `git commit -m "feat: add event facts, touchscreen classifier and probe-log parser"`

---

### Task 4: Gesture state machine

**Files:**
- Create: `FusionTouch/touch/gestures.py`
- Test: `tests/test_gestures.py`

**Interfaces:**
- Consumes: `EventFacts`, PH_/kind constants (Task 3); `Config` (Task 2).
- Produces:
  - Actions (frozen dataclasses): `PassThrough()`, `Drop()`, `ShiftedScroll(scale: float)` (rewrite the current scroll), `ScaledMagnify(magnification: float, phase: int)` (rewrite the current magnify with this absolute value and phase), `PanScroll(dx: float, dy: float, phase: int)` (synthesise a pan scroll)
  - `class GestureMachine: __init__(self, cfg: Config)`, `feed(self, f: EventFacts) -> list` (actions, in order), `tick(self, now: float) -> list` (actions to dispatch on a timer), `reset(self) -> list` (closing actions), `set_config(self, cfg: Config) -> None` (takes effect at the next gesture start)
  - Contract: `feed` is only called with touchscreen facts that are over the canvas (the adapter filters). An empty list means drop.

Rules:
- **SCROLL** (including momentum events) → `[ShiftedScroll(cfg.orbit_speed)]`.
- **Two-finger gesture** (TRANSLATE/MAGNIFY/ROTATE). A gesture starts on the first such event while idle, and ends on PH_ENDED/PH_CANCELLED of any of them, or by timeout.
  - *Undecided:* accumulate `tx += dx, ty += dy, mag += magnification`; return `[]`. Lock **pan** when `hypot(tx, ty) / pan_lock_px >= 1` before `abs(mag) / zoom_lock >= 1`, and **zoom** in the opposite case. If `max_undecided_s` passes since the gesture's first event with neither reached, lock whichever ratio is larger.
  - *On locking pan:* `PanScroll(tx*s, ty*s, PH_BEGAN)`, where `s = pan_speed * (-1 if pan_invert else 1)`.
  - *On locking zoom:* `ScaledMagnify(mag * zoom_speed, PH_BEGAN)`.
  - *Pan locked:* TRANSLATE → `PanScroll(dx*s, dy*s, PH_CHANGED)`; MAGNIFY/ROTATE → `[]`.
  - *Zoom locked:* MAGNIFY → `ScaledMagnify(f.magnification * zoom_speed, f.phase)`; TRANSLATE/ROTATE → `[]`.
  - ROTATE never produces output.
  - *Gesture end:* pan → `PanScroll(0, 0, PH_ENDED)`; zoom → `ScaledMagnify(0, PH_ENDED)`; undecided → `[]`. Then idle.
- `tick(now)`: if a gesture is active and `now - last_event_ts > gesture_timeout_s`, return the gesture-end actions and go idle; otherwise `[]`.
- `reset()`: the gesture-end actions if a gesture is active (else `[]`), then idle.

- [ ] **Step 1: Write the failing tests** (helper `facts(kind, phase=PH_CHANGED, dx=0, dy=0, mag=0, ts=0.0)` builds touch facts):
  - `test_scroll_becomes_shifted_scroll_with_orbit_speed`: feed SCROLL → `[ShiftedScroll(1.5)]`; also for a momentum event (`momentum_phase=4`).
  - `test_translate_locks_pan_and_emits_began_with_accumulated_delta`: feed TRANSLATE Began dx=3, then dx=4 → second call returns `[PanScroll(10.5, 0.0, PH_BEGAN)]` (7×1.5); third TRANSLATE dx=2 → `[PanScroll(3.0, 0.0, PH_CHANGED)]`.
  - `test_magnify_locks_zoom`: MAGNIFY Began mag=0.02, then 0.02 → `[ScaledMagnify(approx 0.06, PH_BEGAN)]`; TRANSLATE afterwards → `[]`.
  - `test_pan_locked_drops_magnify_and_rotate`.
  - `test_end_phase_closes_pan`: after a pan lock, TRANSLATE with PH_ENDED → `[PanScroll(0, 0, PH_ENDED)]`, and the next TRANSLATE starts a new undecided gesture.
  - `test_pan_timeout_emits_ended_scroll`: lock pan at ts=1.0; `tick(1.2)` → `[]`; `tick(1.4)` → `[PanScroll(0, 0, PH_ENDED)]`.
  - `test_reset_mid_pan_emits_ended_scroll` and `test_reset_idle_returns_empty`.
  - `test_undecided_timeout_picks_larger_ratio`: tiny translate and magnify events spread over 0.2 s, with magnify's ratio larger → zoom.
  - `test_pan_invert_flips_sign`.
  - `test_fixture_two_finger_drag_locks_pan` / `test_fixture_pinch_locks_zoom`: feed `parse_log(...)` facts from 17–26 s (and 30–42 s) in order, calling `tick(e.timestamp)` before each `feed`. Every gesture that locks in the first window locks pan, and at least 80% of gestures in the second window lock zoom. If the defaults fail on the real data, tune `pan_lock_px` / `zoom_lock` defaults in Task 2's `Config`, and record the new values in the commit message.
- [ ] **Step 2: Run them and confirm they fail.** `uv run --with pytest pytest tests/test_gestures.py -q` → fails.
- [ ] **Step 3: Implement `GestureMachine`.**
- [ ] **Step 4: Run all tests and confirm they pass.** `uv run --with pytest pytest -q`.
- [ ] **Step 5: Commit** — `git commit -m "feat: add gesture state machine for orbit/pan/zoom"`

---

### Task 5: ctypes bridge and event synthesis (native)

**Files:**
- Create: `FusionTouch/touch/objc.py`, `FusionTouch/touch/synth.py`
- Test: `tests/test_synth_native.py` (module-level `pytest.skip` unless `sys.platform == "darwin"`; loads AppKit with `ctypes.cdll.LoadLibrary('/System/Library/Frameworks/AppKit.framework/AppKit')`)

**Interfaces:**
- Produces (`objc.py`): `sel(name: str) -> int`; `cls(name: str) -> int`; typed senders `send_id`, `send_ulong`, `send_long`, `send_double`, `send_point` (returns `NSPoint` with `.x`/`.y`) and `send_id_id(obj, sel, arg)`; `class_name(obj: int) -> str`; `responds(obj_or_cls: int, selector: str) -> bool` (via `respondsToSelector:` / `instancesRespondToSelector:`); and CG wrappers `cg_get_int(ev, field) -> int`, `cg_get_double(ev, field) -> float`, `cg_set_int`, `cg_set_double`, `cg_copy(ev) -> int`, `cg_release(ev)`, `cg_flags(ev) -> int`, `cg_set_flags(ev, flags)`, `cg_location(ev) -> (x, y)`, `cg_set_location(ev, x, y)`, `cg_scroll_event(dy: int, dx: int) -> int` (`CGEventCreateScrollWheelEvent2(NULL, kCGScrollEventUnitPixel=0, 2, dy, dx, 0)`), and `ns_from_cg(ev) -> int` (`+[NSEvent eventWithCGEvent:]`, autoreleased).
- Produces (`synth.py`): `SHIFT = 0x20000`; `shifted_scroll(nsevent: int, scale: float) -> int`, `scaled_magnify(nsevent: int, magnification: float, phase_cg132: int) -> int` and `pan_scroll(template_nsevent: int, dx: float, dy: float, phase: int) -> int`, each returning a new autoreleased NSEvent pointer, with the CGEvent copy released before returning.
  - `shifted_scroll`: copy, OR in SHIFT, scale doubles 93/94/96/97 and ints 11/12/96/97 (round half away from zero; a non-zero input never becomes 0).
  - `scaled_magnify`: copy, `CGEventSetType(copy, 29)` and int 110 = 8 (so it works when the template is a Translate event, e.g. zoom locking on a translate), set doubles 113/114/116/118 = `magnification`, ints 115/117/164 = float bits of `magnification`, and int 132 = `phase_cg132`.
  - `pan_scroll`: `cg_scroll_event(round(dy), round(dx))`; set 88=1 (continuous), 99=`phase`, doubles 96/97 = dy/dx, doubles 93/94 = dy/dx; location = template's `cg_location`; int 51 (window number) = template's 51.

- [ ] **Step 1: Write the failing tests.**
  - `test_shifted_scroll_sets_shift_and_scales`: build a scroll with `cg_scroll_event(2, 3)`, set 88=1 and 99=4, then `ns_from_cg`. `shifted_scroll(ev, 1.5)` → its CG flags include SHIFT; `send_double(new, sel('scrollingDeltaY'))` ≈ 1.5 × the original's; the original event's flags are unchanged.
  - `test_shifted_scroll_keeps_small_deltas_nonzero` (delta 1 × 0.4 stays 1).
  - `test_pan_scroll_fields`: `pan_scroll(template, 4.5, -3.0, 1)` → type 22, CG 99 == 1, CG 88 == 1, `scrollingDeltaX` ≈ 4.5, `scrollingDeltaY` ≈ -3.0, location == template's.
  - `test_scaled_magnify_sets_value`: build a type-30 event with `CGEventCreate(NULL)`, `CGEventSetType(ev, 29)`, and int fields 110=8, 132=2, 113 double 0.02. Wrap it; `scaled_magnify(ev, 0.03, 2)` → `send_double(new, sel('magnification'))` ≈ 0.03. (If AppKit doesn't surface a hand-built magnify event as type 30, note it in the test, mark it `xfail`, and keep the CG-field assertions.)
- [ ] **Step 2: Run them and confirm they fail.** `uv run --with pytest pytest tests/test_synth_native.py -q`.
- [ ] **Step 3: Implement `objc.py` and `synth.py`.** Set `restype`/`argtypes` on every CG function, and build every msgSend prototype by casting `objc_msgSend`'s address to a `CFUNCTYPE`, as `TouchProbe.py` does.
- [ ] **Step 4: Run the tests and confirm they pass.**
- [ ] **Step 5: Commit** — `git commit -m "feat: add ctypes bridge and event synthesis"`

---

### Task 6: Adapter — read facts, canvas hit test, apply actions (native glue)

**Files:**
- Create: `FusionTouch/touch/adapter.py`
- Test: `tests/test_adapter_native.py` (macOS + AppKit, skip otherwise)

**Interfaces:**
- Consumes: `objc`/`synth` (Task 5), `facts` (Task 3), `GestureMachine` + actions (Task 4), `Config`/`load_config` (Task 2), and `CANVAS_VIEW_CLASS`, `CG132_PHASE_MAP` and `DRAWING_PRODUCT_TYPE` from `docs/research/spike-results.md` (Task 1), copied as module constants.
- Produces:
  - `CANDIDATE_TYPES = {22, 30, 18, 36}`
  - `cg132_for(phase: int) -> int`: inverse of `CG132_PHASE_MAP`.
  - `read_facts(nsevent: int, ev_type: int, over_canvas: bool) -> EventFacts`. Types 22/30/18 use NSEvent selectors (`phase`, `momentumPhase`, `scrollingDeltaX/Y`, `magnification`); type 36 uses CG doubles 119/120 and `CG132_PHASE_MAP[cg132]`. Common fields come from the CGEvent (`[nsevent CGEvent]`): 41, 87, 52, 85, flags; `timestamp` = `[nsevent timestamp]`.
  - `is_over_canvas(nsevent: int) -> bool`: hit-test as in Task 1 step 1, then walk up to 8 superviews looking for `CANVAS_VIEW_CLASS`. Nil window/view → False.
  - `class TouchAdapter: __init__(self, cfg: Config, own_pid: int)`; `handle(self, nsevent: int, ev_type: int) -> list | None` (None = pass original; list = NSEvent pointers to dispatch instead; `[]` = drop); `tick(self, now: float) -> list` (NSEvent pointers); `set_enabled(self, on: bool) -> list` (closing events when turning off); `set_drawing(self, is_drawing: bool) -> list`; `reset(self) -> list`.
  - Behaviour: if disabled, in Drawing, `ev_type` not in CANDIDATE_TYPES, or not touchscreen → None. Compute `over_canvas` only at a gesture's first event (scroll PH_BEGAN / PH_MAY_BEGIN / momentum began, or the first two-finger event while idle), and cache it until that gesture ends; a gesture not over the canvas → None for all its events. Reload settings (`load_config(SETTINGS_PATH)`, only if the file's mtime changed) at each gesture start and pass them via `GestureMachine.set_config`. Map actions: `PassThrough` → None, `Drop` / empty → `[]`, `ShiftedScroll` → `synth.shifted_scroll(ev, scale)`, `ScaledMagnify` → `synth.scaled_magnify(ev, m, cg132_for(phase))`, `PanScroll` → `synth.pan_scroll(last_template, dx, dy, phase)`. `last_template` is the most recent touch event of the gesture; keep it with `retain` and release it on gesture end. If `cfg.debug_log`, append one line per handled event (input facts → output actions) to `FusionTouch/debug.log`; otherwise no file I/O.

- [ ] **Step 1: Write the failing tests**, using synthetic touch-like events built with `objc.cg_scroll_event` plus `cg_set_int(ev, 41, os.getpid())`:
  - `test_read_facts_scroll` (kind, phase, deltas, `source_pid`).
  - `test_adapter_passes_through_when_not_over_canvas`: monkeypatch `adapter.is_over_canvas` to return False → `handle()` returns None for Began and Changed.
  - `test_adapter_shifts_touch_scroll_over_canvas`: monkeypatch True → one event returned, with SHIFT in its flags.
  - `test_adapter_ignores_non_touch` (field 41 = 0).
  - `test_disabled_passes_through`.
  - `test_drawing_passes_through`.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement `adapter.py`.**
- [ ] **Step 4: Run all tests and confirm they pass.**
- [ ] **Step 5: Commit** — `git commit -m "feat: add touch adapter (facts, canvas hit test, action mapping)"`

---

### Task 7: Event hook with fail-safe (native)

**Files:**
- Create: `FusionTouch/touch/hook.py`
- Test: `tests/test_hook_native.py` (macOS + AppKit, skip otherwise)

**Interfaces:**
- Consumes: `objc` (Task 5).
- Produces: `class HookError(Exception)`; `class EventHook: __init__(self, handler, on_fatal, candidate_types)`. `handler(nsevent: int, ev_type: int) -> list | None` and `on_fatal(message: str) -> None`. Methods: `install(self) -> None` (raises HookError if NSApp is nil or `sendEvent:` is missing); `remove(self) -> None` (idempotent); `dispatch(self, nsevent: int) -> None` (calls the original IMP; used for timer-emitted events); `installed: bool`.
  - Hook body: read the type first. If it's not in `candidate_types`, call the original immediately. Otherwise call `handler`. Result None → original with the original event; list → original for each element, in order. Exception → original with the original event, and record the error time. More than 5 errors within 10 s → `remove()` then `on_fatal("Touch navigation turned off after repeated errors: <last error>")`, at most once.
  - Keep the CFUNCTYPE objects alive on the instance. `remove()` restores the original IMP.

- [ ] **Step 1: Write the failing tests** (in system Python with AppKit loaded, `NSApp = [NSApplication sharedApplication]`; drive the hook by calling `[NSApp sendEvent:]` with a synthetic scroll event from `objc.cg_scroll_event` + `ns_from_cg`):
  - `test_install_and_remove_restore_imp`: the IMP changes after install, is identical to the original after remove, and remove twice doesn't raise.
  - `test_handler_none_passes_original` (record which events the original saw by swapping in a recording original via a test hook).
  - `test_handler_exception_passes_original`.
  - `test_repeated_errors_unhook_and_call_on_fatal_once`.
  - `test_non_candidate_type_skips_handler`.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement `hook.py`.**
- [ ] **Step 4: Run all tests and confirm they pass.**
- [ ] **Step 5: Commit** — `git commit -m "feat: add sendEvent hook with fail-safe"`

---

### Task 8: Fusion entry point, toggle, install script

**Files:**
- Modify: `FusionTouch/FusionTouch.py`
- Create: `tools/install.sh`; modify `README.md`

**Interfaces:**
- Consumes: `EventHook` (Task 7), `TouchAdapter` (Task 6), `load_config`/`save_config`/`SETTINGS_PATH` (Task 2), `DRAWING_PRODUCT_TYPE` (Task 6 constant), `objc.responds`.
- Behaviour:
  - `run(context)`:
    1. Startup checks: `responds(cls('NSEvent'), …)` for `phase`, `momentumPhase`, `scrollingDeltaX`, `magnification`, `CGEvent`, `window`, `locationInWindow`, `timestamp`, and `CANVAS_VIEW_CLASS` resolves via `cls()`. On failure: show one message box, "FusionTouch couldn't start touch navigation: <reason>", and return without hooking.
    2. Load settings.
    3. Build `TouchAdapter` and `EventHook(adapter.handle, on_fatal, CANDIDATE_TYPES)`, then `install()`.
    4. Add a checkbox command `FusionTouchToggle`, named "Touch Navigation", via `cmdDefs.addCheckBoxDefinition(...)`, to the UTILITIES tab's ADD-INS panel (`ui.allToolbarPanels.itemById('SolidScriptsAddinsPanel')`). Checked state = `cfg.enabled`; toggling calls `adapter.set_enabled(...)`, dispatches the returned events through `hook.dispatch`, and saves settings.
    5. Register `ui.workspaceActivated` and `app.documentActivated` → `adapter.set_drawing(app.activeProduct.productType == DRAWING_PRODUCT_TYPE)` (dispatch the returned events).
    6. Register custom event `FusionTouchTick`. A `threading.Timer` loop (every 0.1 s, daemon) calls `app.fireCustomEvent('FusionTouchTick')`; its handler runs on the main thread and dispatches the events from `adapter.tick(now)`, where `now = [[NSProcessInfo processInfo] systemUptime]` (the same clock as `[NSEvent timestamp]`).
  - `on_fatal(msg)`: `ui.messageBox(msg, 'FusionTouch')`, and set the toggle unchecked.
  - `stop(context)`: dispatch `adapter.reset()` events, `hook.remove()`, stop the timer, unregister the custom event and handlers, and delete the command/control. Every step is wrapped so that one failure doesn't skip the rest.
  - `tools/install.sh`: `ln -sfn "<repo>/FusionTouch" "$HOME/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/FusionTouch"`, and print the path. README: install, enable in Utilities → Add-Ins, the toggle, `settings.json` keys and speeds, and how to uninstall (delete the symlink).

- [ ] **Step 1: Implement `FusionTouch.py`, `install.sh` and the README section.**
- [ ] **Step 2: Check it outside Fusion:** `python3 -m py_compile FusionTouch/FusionTouch.py FusionTouch/touch/*.py` → no output; `uv run --with pytest pytest -q` → all pass.
- [ ] **Step 3: Load it in Fusion with the user:** run `tools/install.sh`, then run FusionTouch from Utilities → Add-Ins. Expected: no error box, "Touch Navigation" checkbox visible and checked. Stop and re-run the add-in 3 times: no error, and Fusion stays responsive.
- [ ] **Step 4: Commit** — `git commit -m "feat: wire FusionTouch into Fusion with toggle and install script"`

---

### Task 9: Acceptance pass and tuning with the user

**Files:**
- Modify: `FusionTouch/touch/config.py` (default speeds/thresholds, if tuned), `FusionTouch/FusionTouch.manifest` (`runOnStartup: true`), `README.md`
- Create: `docs/research/acceptance.md` (checklist results)

- [ ] **Step 1: Walk the checklist with the user, recording pass/fail in `acceptance.md`:**
  1. One-finger drag orbits, slightly faster than before, in the expected direction.
  2. Two-finger drag pans, with content following the fingers and no zoom jitter.
  3. Pinch zooms faster, with no pan jitter.
  4. Tap selects a face.
  5. One-finger drag on the Browser tree and the Timeline scrolls as before.
  6. Trackpad two-finger scroll and pinch behave as before; so do Shift + trackpad scroll and the mouse wheel.
  7. Drawing workspace: touch behaves as before.
  8. Toggle off → behaviour returns to today's; toggle on → remapping again.
  9. Stopping the add-in mid-pan leaves Fusion responsive (the view isn't stuck panning).
- [ ] **Step 2: Tune.** Adjust `orbit_speed`/`pan_speed`/`zoom_speed` (and `pan_invert`) in `settings.json` live until the user is happy, then copy the final values into `Config` defaults so a fresh install gets them.
- [ ] **Step 3: Flip `runOnStartup` to true, remove the throwaway `TouchProbe` folder from Fusion's AddIns folder (with the user's OK), and run all tests.** `uv run --with pytest pytest -q` → all pass.
- [ ] **Step 4: Commit** — `git commit -m "chore: tune defaults, enable run on startup, record acceptance"`
