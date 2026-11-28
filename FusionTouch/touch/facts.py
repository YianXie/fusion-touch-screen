"""Plain-data view of one input event, and the touchscreen test (no native code)."""
from __future__ import annotations

from dataclasses import dataclass

# NSEventPhase values
PH_NONE = 0
PH_BEGAN = 1
PH_STATIONARY = 2
PH_CHANGED = 4
PH_ENDED = 8
PH_CANCELLED = 16
PH_MAY_BEGIN = 32

SCROLL = "scroll"        # NSEventTypeScrollWheel (22)
MAGNIFY = "magnify"      # NSEventTypeMagnify (30)
ROTATE = "rotate"        # NSEventTypeRotate (18)
TRANSLATE = "translate"  # NSEventTypeTranslate (36, new in macOS 27)
OTHER = "other"


@dataclass(frozen=True)
class EventFacts:
    kind: str
    phase: int
    momentum_phase: int
    dx: float            # scroll delta (SCROLL) or translation (TRANSLATE)
    dy: float
    magnification: float
    flags: int
    source_pid: int      # CG field 41
    device_ids: tuple    # CG fields (87, 52, 85)
    timestamp: float
    over_canvas: bool


def is_touchscreen(f: EventFacts, own_pid: int) -> bool:
    """Touchscreen events are synthesised inside Fusion's own process and carry no device IDs."""
    return f.kind != OTHER and f.source_pid == own_pid and not any(f.device_ids)
