# fusion-touch-screen

Touchscreen navigation for Autodesk Fusion on a MacBook Pro with a touch display.

| Gesture (touchscreen, in the 3D view) | Does |
|---|---|
| One-finger drag | Orbit |
| Two-finger drag | Pan |
| Pinch | Zoom |
| Tap | Select (unchanged) |

Trackpad, mouse and keyboard behaviour is not changed. Touches that start over panels
(Browser, Timeline, dialogs) behave as before. Only the Design workspace is affected.

## Install

```bash
tools/install.sh
```

Then in Fusion: **Utilities → Add-Ins → Scripts and Add-Ins → Add-Ins tab → FusionTouch → Run**.
It then starts with Fusion automatically.

Fusion may list FusionTouch twice: once by the link in its AddIns folder and once by this
project folder. Both are the same add-in; run only the one whose path ends in
`API/AddIns/FusionTouch`.

A **Touch Navigation** checkbox appears in **Utilities → Add-Ins**; untick it to turn touch
navigation off.

### If touch stops working (one finger pans, two fingers do nothing)

FusionTouch orbits by sending Fusion a Shift + scroll, so it only works while Fusion itself
orbits on **Shift + two-finger trackpad scroll**. Try that first; if it pans, restart Fusion.

Fusion hooks `-[NSApplication sendEvent:]` itself once a design opens (NuBase10,
`-[NSApplication(Tracking) mySendEvent:]`) and takes Shift and gesture state from the events
it sees there. FusionTouch therefore sends its replacement events from the top of that chain,
and on stop it never removes a hook installed after its own (an older build did, which broke
Fusion's own Shift + trackpad orbit until Fusion was restarted).

`FusionTouch/debug.log` gets a `STATE` line whenever the add-in's state changes (workspace,
hook, recognizers, Fusion's navigation preferences). Set `debug_log` to `true` for a line per
touch event.

## Settings

`FusionTouch/settings.json` (created when you use the toggle; you can create or edit it by
hand; changes apply at your next gesture):

| Key | Default | Meaning |
|---|---|---|
| `enabled` | `true` | Touch navigation on/off |
| `orbit_speed` | `1.5` | Multiplier for one-finger orbit |
| `pan_speed` | `1.5` | Multiplier for two-finger pan |
| `zoom_speed` | `1.5` | Multiplier for pinch zoom |
| `pan_invert` | `false` | Flip pan direction |
| `zoom_engage_pts` | `15` | Finger-spread change (points) before two-finger zoom starts |
| `debug_log` | `false` | Write `FusionTouch/debug.log` |

Two fingers can pan and zoom in the same motion.

Advanced, used only for two-finger gestures that arrive as events: on macOS before 27, and
on macOS 27 until the recognizers are attached to the 3D canvas (they are not when the
add-in can't find the canvas view or the recognizers fail to install):
`simultaneous`, `pan_lock_px`, `gesture_timeout_s`, `zoom_share`, `min_decide_s`,
`max_undecided_s`.

## How it works / caveats

The add-in hooks Fusion's event handling from Python (`ctypes`) and rewrites touchscreen
events before Fusion sees them: a one-finger touch scroll is re-sent with Shift held (Fusion
orbits on Shift + scroll).

On macOS 27 a plain two-finger drag on the screen produces no events at all; an app sees it
only through a gesture recognizer on its view. Fusion has none, so the add-in attaches a
two-finger pan recognizer and a pinch recognizer to the 3D canvas and turns them into the
scroll (pan) and magnify (zoom) events Fusion already understands. Its pinch recognizer gives
up as soon as a single finger has moved, so one-finger orbit is not held back. This uses undocumented macOS/Fusion internals, so a Fusion or
macOS update could stop it working; if anything goes wrong it switches itself off and Fusion
behaves as without it. Background: `docs/superpowers/specs/` and `docs/research/`.

## Uninstall

Stop the add-in in Fusion, then delete the link:

```bash
rm "$HOME/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/FusionTouch"
```

## Development

```bash
uv run --with pytest pytest -q
```
