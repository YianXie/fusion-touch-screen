# Acceptance (Task 9), 2026-11-28

Tested by the user on the MacBook Pro touch display (macOS 27.3), Fusion Design workspace,
FusionTouch run from `API/AddIns/FusionTouch`.

| Check | Result |
|---|---|
| Add-in starts, no message box | Pass |
| One-finger drag orbits, smooth and immediate | Pass |
| Two-finger drag pans, every time, without pinching first | Pass |
| Pan direction follows the fingers (both axes) | Pass |
| Pinch zooms at a reasonable speed | Pass |
| Pan and zoom in one motion | Pass |
| Tap selects | Pass |
| Browser panel drag unchanged | Pass (before the recognizers; re-check) |
| Trackpad and mouse unchanged | Pass (before the recognizers; re-check trackpad pinch) |
| Unticking Touch Navigation restores stock behaviour | Pass (before the recognizers; re-check pinch) |
| Pinch in another workspace (e.g. Manufacture) is stock | To check |
| Two-finger pan with two documents open | To check |

User verdict on the final build: "Everything worked well. This is definitely the best version
so far."

## How two-finger pan was found to need a recognizer

Logs in `touch-probe/` (run6 to run11):

- run7/run8: some two-finger pans left no event of any type in `-[NSApplication sendEvent:]`;
  pans that did arrive came with an incidental pinch or twist (translate events only come
  bundled with magnify/rotate).
- run9: listeners on window `sendEvent:` and on the canvas view's gesture/touch methods also
  saw nothing for those pans. The macOS 27 SDK adds `NSPanGestureRecognizer.minimumNumberOfTouches`
  and makes recognizers accept direct touches by default: plain two-finger screen drags reach
  apps only through a recognizer.
- run10: with a pan recognizer attached, pans fired every time. Vertical over-movement came from
  rounding each fractional step up to a whole scroll point (fixed: fractions carry). Pinch
  events stopped entirely once the recognizer claimed the touches.
- run11: with a pinch recognizer added, its magnification proved cumulative (zoom was far too
  fast until only the change was applied), vertical pan was reversed (flipped), and one-finger
  orbit arrived as one burst at lift-off because the stock pinch recognizer never gives up on a
  single finger (fixed with a subclass that fails after 8 pt of one-finger movement).
