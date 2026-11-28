# Spike results (Task 1 / 1b), 2026-11-28

Spikes: `spikes/ShiftSpike/` (spike 1) and `spikes/ShiftSpike2/` (spike 2). Both ran in
Fusion PID 17587, `productType=DesignProductType`.

## Verdicts (from the user)

| Check | Result |
|---|---|
| Touch scroll with Shift set **only in the event's flags** orbits | **No**, it pans (spike 1) |
| Scaling scroll deltas (doubles 93/94, ints 96/97) speeds up the drag | **Yes** |
| Scaling magnification (double field 113) speeds up pinch zoom | **Yes** |
| Mode A: Shift in event flags **+** `+[NSEvent modifierFlags]` reports Shift only while that event is dispatched | **Orbits** (drags 1, 2) |
| Mode B: synthetic Shift FlagsChanged down/up around the gesture (event flags also set) | Pans (drags 3, 4) |
| A + B | Orbits (drags 5, 6) |

Spike 2 log: Fusion calls `+[NSEvent modifierFlags]` **synchronously inside dispatch**: 4 calls on
the Began event, 3 per Changed event, 1 on Ended. So the override can be scoped to a single
`sendEvent:` call and never leaks to other input.

## Values for the build

- `ORBIT_MECHANISM`: mode A. Dispatch the rewritten scroll (event flags | 0x20000, scaled deltas)
  while a class-method override of `+[NSEvent modifierFlags]` ORs in 0x20000; the override is a
  no-op outside that call.
- `CG132_PHASE_MAP = {1: PH_BEGAN, 2: PH_CHANGED, 4: PH_ENDED}` (Translate; cancelled never seen,
  map 8 → PH_CANCELLED as a guess).
- `CANVAS_VIEW_CLASS`: **not usable.** Every hit view in Fusion is `QNSView` (chains of 5–6
  nested `QNSView`s under `NSKVONotifying_NSThemeFrame`). The canvas must be identified another
  way (see the plan ruling: deepest hit view's size ≈ `app.activeViewport` size).
- `DESIGN_PRODUCT_TYPE = "DesignProductType"`. The Drawing product type wasn't observed (the user
  doesn't use Drawing); the add-in remaps only when the active product type equals this value.
- Field facts measured while building the spike (outside Fusion):
  - Writing line-delta ints 11/12 makes CG recompute 93–97. Never write 11/12.
  - Magnify fields 113/114/116/118 (double) and 115/117/164 (float bits) alias one value. Write
    only double 113.
  - `CGEventCreateScrollWheelEvent2` is variadic. Build scroll events with `CGEventCreate` +
    `CGEventSetType(22)` + fields instead.
