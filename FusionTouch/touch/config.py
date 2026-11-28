"""FusionTouch settings: speeds, gesture thresholds, on/off. Stored as JSON next to the add-in."""
from __future__ import annotations

import dataclasses
import json
import math
import os
import tempfile
from dataclasses import dataclass

SETTINGS_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "settings.json")

# Numeric fields that must be strictly positive.
_POSITIVE = {"orbit_speed", "pan_speed", "zoom_speed", "pan_lock_px", "zoom_share", "min_decide_s", "zoom_engage_pts",
             "max_undecided_s", "gesture_timeout_s"}


@dataclass
class Config:
    enabled: bool = True
    orbit_speed: float = 1.5
    pan_speed: float = 1.5
    zoom_speed: float = 1.5
    pan_invert: bool = False
    simultaneous: bool = True       # two fingers pan AND zoom together (False: pick one)
    zoom_engage_pts: float = 15.0   # simultaneous: spread change (pt) before zoom starts
    pan_lock_px: float = 6.0        # points of motion needed before pan/zoom is decided
    zoom_share: float = 0.3         # zoom if finger-spread change >= this x translation
    min_decide_s: float = 0.12      # gather this long before deciding pan vs zoom
    max_undecided_s: float = 0.2
    gesture_timeout_s: float = 0.3
    debug_log: bool = False


def _valid(name: str, default, value) -> bool:
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return False
    return value > 0 if name in _POSITIVE else True


def load_config(path: str) -> Config:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return Config()
    if not isinstance(data, dict):
        return Config()
    defaults = Config()
    values = {}
    for field in dataclasses.fields(Config):
        default = getattr(defaults, field.name)
        if field.name in data and _valid(field.name, default, data[field.name]):
            v = data[field.name]
            values[field.name] = v if isinstance(default, bool) else float(v)
    return Config(**values)


def save_config(cfg: Config, path: str) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".settings-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(dataclasses.asdict(cfg), f, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
