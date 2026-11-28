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

Then in Fusion: **Utilities → Add-Ins → Scripts and Add-Ins → Add-Ins tab → FusionTouch → Run**
(tick *Run on Startup* to keep it on).

A **Touch Navigation** checkbox appears in **Utilities → Add-Ins**; untick it to turn touch
navigation off.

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
| `simultaneous` | `true` | Two fingers pan and zoom together (like Maps); `false` = each gesture is either a pan or a zoom |
| `zoom_engage_pts` | `15` | Finger-spread change (points) before two-finger zoom starts |
| `debug_log` | `false` | Write `FusionTouch/debug.log` |

Advanced: `pan_lock_px` (movement before pan starts), `gesture_timeout_s`, and for
`simultaneous: false` the pan-or-zoom decision: `zoom_share`, `min_decide_s`, `max_undecided_s`.

## How it works / caveats

The add-in hooks Fusion's event handling from Python (`ctypes`) and rewrites touchscreen
events before Fusion sees them. This uses undocumented macOS/Fusion internals, so a Fusion or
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
