"""Shared types and the base class for independently drawable artwork elements."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import ClassVar, Literal

import numpy as np


CompositeMode = Literal["over", "replace"]
Color = tuple[int, int, int]
RGBA = tuple[int, int, int, int]


def transform_points(points: np.ndarray, anchor: np.ndarray, scale: float, rotation_rad: float) -> np.ndarray:
    """Scale and rotate points around anchor; the identity transform returns the input unchanged."""
    if scale == 1.0 and rotation_rad == 0.0:
        return points
    c, s = math.cos(rotation_rad), math.sin(rotation_rad)
    rel = points - anchor
    rotated = np.column_stack([rel[:, 0] * c - rel[:, 1] * s, rel[:, 0] * s + rel[:, 1] * c]) * scale
    return anchor + rotated


@dataclass(kw_only=True, eq=False)
class ChalkElement:
    """Common identity, placement and z-order for every drawable artwork element."""

    element_id: str
    kind: str
    z_order: int
    anchor_xy: tuple[float, float]
    parent_id: str | None = None
    rotation_rad: float = 0.0
    scale: float = 1.0
    visible: bool = True
    paints_in_place: ClassVar[bool] = False

    def render(self, shape: tuple[int, int]) -> np.ndarray:
        """Return this element alone as an RGBA layer of (height, width) shape."""
        raise NotImplementedError
