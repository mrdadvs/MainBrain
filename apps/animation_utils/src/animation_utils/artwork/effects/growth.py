"""Growth timing: derives each element's animation window from its attachment point on its parent path."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from animation_utils.artwork.elements.base import ChalkElement
from animation_utils.artwork.elements.paths import PathElement, arc_fraction


def linear(p: float) -> float:
    return p


def ease_out_cubic(p: float) -> float:
    return 1.0 - (1.0 - p) ** 3


def ease_out_back(p: float, back: float = 1.4) -> float:
    """Pop-in with a small overshoot. back=1.4 peaks near 107% and settles exactly on 1.0."""
    c3 = back + 1.0
    return 1.0 + c3 * (p - 1.0) ** 3 + back * (p - 1.0) ** 2


@dataclass(frozen=True)
class GrowthTiming:
    """Seconds on the clip timeline. Child starts are derived from attachment points, not hardcoded."""

    stem_start_s: float = 0.4
    stem_duration_s: float = 10.0
    branch_delay_s: float = 0.0
    branch_duration_s: float = 1.0
    leaf_delay_s: float = 0.35
    leaf_duration_s: float = 0.9
    flower_delay_s: float = 0.2
    flower_duration_s: float = 1.0
    flower_back: float = 1.4


@dataclass(frozen=True)
class GrowthWindow:
    element_id: str
    start_s: float
    duration_s: float
    ease: Callable[[float], float]

    @property
    def end_s(self) -> float:
        return self.start_s + self.duration_s

    def progress(self, t: float) -> float:
        return min(max((t - self.start_s) / self.duration_s, 0.0), 1.0)


def _time_when_reached(window: GrowthWindow, target: float) -> float:
    """Clip time at which the window's eased progress first reaches target (ease must be monotonic)."""
    if target <= 0.0:
        return window.start_s
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if window.ease(mid) < target:
            lo = mid
        else:
            hi = mid
    return window.start_s + hi * window.duration_s


def plan_windows(elements: Sequence[ChalkElement], timing: GrowthTiming) -> dict[str, GrowthWindow]:
    """Growth window for every element. Each child starts when its parent path reaches its anchor."""
    by_id = {e.element_id: e for e in elements}
    windows: dict[str, GrowthWindow] = {}

    def window_for(element_id: str) -> GrowthWindow:
        if element_id in windows:
            return windows[element_id]
        e = by_id[element_id]
        if e.parent_id is None:
            if e.kind != "stem":
                raise ValueError(f"Element {element_id} has no parent path to grow from")
            window = GrowthWindow(element_id, timing.stem_start_s, timing.stem_duration_s, linear)
        else:
            if not isinstance(by_id[e.parent_id], PathElement):
                raise TypeError(f"Parent of {element_id} must be a path element")
            parent = window_for(e.parent_id)
            reach_s = _time_when_reached(parent, arc_fraction(by_id[e.parent_id].points, e.anchor_xy))
            if e.kind == "branch":
                delay, duration, ease = timing.branch_delay_s, timing.branch_duration_s, ease_out_cubic
            elif e.kind == "leaf":
                delay, duration, ease = timing.leaf_delay_s, timing.leaf_duration_s, ease_out_cubic
            elif e.kind == "flower":
                back = timing.flower_back
                delay, duration, ease = timing.flower_delay_s, timing.flower_duration_s, lambda p: ease_out_back(p, back)
            else:
                raise ValueError(f"No growth rule for element kind {e.kind!r}")
            window = GrowthWindow(element_id, reach_s + delay, duration, ease)
        windows[element_id] = window
        return window

    for e in elements:
        window_for(e.element_id)
    return windows


def completion_time(windows: dict[str, GrowthWindow]) -> float:
    return max(w.end_s for w in windows.values())


def pose_elements(
    elements: Sequence[ChalkElement],
    windows: dict[str, GrowthWindow],
    t: float,
) -> list[ChalkElement]:
    """Copies of the elements posed at clip time t. Paths get growth, leaves and flowers get scale."""
    posed: list[ChalkElement] = []
    for e in elements:
        w = windows.get(e.element_id)
        if w is None:
            posed.append(e)
            continue
        value = max(0.0, w.ease(w.progress(t)))
        if isinstance(e, PathElement):
            posed.append(replace(e, growth=value))
        else:
            posed.append(replace(e, scale=value))
    return posed
