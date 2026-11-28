"""Parse TouchProbe logs (docs/research/touch-probe/*.log) into EventFacts for tests."""
from __future__ import annotations

import re

from touch.facts import (EventFacts, MAGNIFY, PH_BEGAN, PH_CANCELLED, PH_CHANGED, PH_ENDED,
                         PH_MAY_BEGIN, PH_NONE, PH_STATIONARY, ROTATE, SCROLL, TRANSLATE)

KINDS = {"ScrollWheel": SCROLL, "Magnify": MAGNIFY, "Rotate": ROTATE, "Translate": TRANSLATE}
PHASES = {"None": PH_NONE, "Began": PH_BEGAN, "Stationary": PH_STATIONARY, "Changed": PH_CHANGED,
          "Ended": PH_ENDED, "Cancelled": PH_CANCELLED, "MayBegin": PH_MAY_BEGIN}

_RE_TYPE = re.compile(r"NSEvent: type=(\w+)")
_RE_PHASE = re.compile(r"(?<!momentum)[Pp]hase[=:](\w+)")
_RE_MOM = re.compile(r"momentumPhase=(\w+)")
_RE_FLAGS = re.compile(r"flags=0x([0-9a-f]+)")
_RE_DX = re.compile(r"deltaX=(-?[\d.]+)")
_RE_DY = re.compile(r"deltaY=(-?[\d.]+)")
_RE_MAG = re.compile(r"magnification=(-?[\d.]+)")


def _cg(cg_part: str) -> dict:
    """'41=17587 119=0/1.500' -> {41: (17587, 17587.0), 119: (0, 1.5)}."""
    out = {}
    for tok in cg_part.split():
        if "=" not in tok:
            continue
        k, v = tok.split("=", 1)
        if not k.isdigit():
            continue
        try:
            if "/" in v:
                i, d = v.split("/", 1)
                out[int(k)] = (int(i), float(d))
            else:
                out[int(k)] = (int(v), float(v))
        except ValueError:
            continue
    return out


def parse_log(path: str, pid: int) -> list:
    facts = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.split()
            if len(parts) < 3 or parts[1] != "APP" or "|| CG " not in line:
                continue
            desc, cg_part = line.split("|| CG ", 1)
            m = _RE_TYPE.search(desc)
            if not m or m.group(1) not in KINDS:
                continue
            kind = KINDS[m.group(1)]
            ns = desc.split("NSEvent:", 1)[1]
            cg = _cg(cg_part.split(" loc=")[0])
            ph = _RE_PHASE.search(ns)
            mom = _RE_MOM.search(ns)
            dx = dy = mag = 0.0
            if kind == SCROLL:
                dx = float(_RE_DX.search(ns).group(1))
                dy = float(_RE_DY.search(ns).group(1))
            elif kind == TRANSLATE:
                dx = cg.get(119, (0, 0.0))[1]
                dy = cg.get(120, (0, 0.0))[1]
            elif kind == MAGNIFY:
                mag = float(_RE_MAG.search(ns).group(1))
            flags = _RE_FLAGS.search(cg_part)  # trailing 'flags=0x..' written by the probe
            facts.append(EventFacts(
                kind=kind,
                phase=PHASES.get(ph.group(1), PH_NONE) if ph else PH_NONE,
                momentum_phase=PHASES.get(mom.group(1), PH_NONE) if mom else PH_NONE,
                dx=dx, dy=dy, magnification=mag,
                flags=int(flags.group(1), 16) if flags else 0,
                source_pid=cg.get(41, (0, 0.0))[0],
                device_ids=(cg.get(87, (0, 0.0))[0], cg.get(52, (0, 0.0))[0], cg.get(85, (0, 0.0))[0]),
                timestamp=float(parts[0]),
                over_canvas=True,
            ))
    return facts
