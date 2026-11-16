"""Flower element and builder. Flowers sit at branch tips and scale around their center."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math

import cv2
import numpy as np

from animation_utils.artwork.elements.base import Color, ChalkElement
from animation_utils.artwork.elements.paths import BranchSpec


def petal_outline(center: tuple[float, float], angle: float, length: float, half_width: float) -> np.ndarray:
    """Rounded petal from the flower center to length; widest toward the outer end."""
    cx, cy = center
    dx, dy = math.cos(angle), math.sin(angle)
    px, py = -dy, dx
    us = np.linspace(0.0, math.pi, 36)
    along = length * (1.0 - np.cos(us)) / 2.0
    s = along / length
    across = half_width * np.sin(us) ** 0.35 * (0.3 + 0.7 * s ** 0.7)
    left = np.column_stack([cx + dx * along + px * across, cy + dy * along + py * across])
    right = np.column_stack([cx + dx * along - px * across, cy + dy * along - py * across])
    return np.vstack([left, right[::-1]]).astype(np.float32)


@dataclass(kw_only=True, eq=False)
class FlowerElement(ChalkElement):
    """Five- or six-petal flower; scale and rotation pivot around the center."""

    radius_px: float
    base_rotation_rad: float
    petal_colors: list[Color]
    length_scales: list[float]
    center_color: Color
    petal_alpha: int = 235

    def render(self, shape: tuple[int, int]) -> np.ndarray:
        layer = np.zeros((*shape, 4), dtype=np.uint8)
        if self.scale <= 0.0:
            return layer
        cx, cy = self.anchor_xy
        radius = self.radius_px * self.scale
        n = len(self.petal_colors)
        rotation = self.base_rotation_rad + self.rotation_rad
        for k, (col, ls) in enumerate(zip(self.petal_colors, self.length_scales)):
            angle = rotation + 2.0 * math.pi * k / n
            outline = petal_outline((cx, cy), angle, radius * ls, radius * 0.38)
            pts = np.round(outline * 4).astype(np.int32)
            cv2.fillPoly(layer, [pts], col + (self.petal_alpha,), cv2.LINE_AA, shift=2)
            edge = tuple(int(0.6 * c) for c in col)
            cv2.polylines(layer, [pts], True, edge + (255,), 1, cv2.LINE_AA, shift=2)
        cv2.circle(layer, (int(round(cx)), int(round(cy))), max(2, int(round(radius * 0.2))),
                   self.center_color + (255,), -1, cv2.LINE_AA)
        return layer


@dataclass(frozen=True)
class FlowerParams:
    base_radius_px: float = 68.0
    min_scale: float = 0.7
    petal_counts: tuple[int, ...] = (5, 6)
    palette: tuple[Color, ...] = (
        (160, 98, 214),  # purple
        (88, 156, 240),  # blue
    )
    center_color: Color = (255, 214, 92)
    radius_jitter: tuple[float, float] = (0.92, 1.08)
    petal_length_jitter: tuple[float, float] = (0.9, 1.08)
    front_probability: float = 0.5
    z_behind_base: int = 100
    z_front_base: int = 300


def plan_flowers(
    branches: Sequence[BranchSpec],
    params: FlowerParams,
    seed: int,
) -> list[FlowerElement]:
    rng = np.random.default_rng(seed)
    flowers: list[FlowerElement] = []
    for i, b in enumerate(branches):
        scale = params.min_scale + (1.0 - params.min_scale) * b.stem_t
        radius = params.base_radius_px * scale * float(rng.uniform(*params.radius_jitter))
        color = params.palette[int(rng.integers(len(params.palette)))]
        petal_count = int(params.petal_counts[int(rng.integers(len(params.petal_counts)))])
        length_scales = [float(rng.uniform(*params.petal_length_jitter)) for _ in range(petal_count)]
        rotation = float(rng.uniform(0.0, 2.0 * math.pi))
        front = bool(rng.random() < params.front_probability)
        flowers.append(FlowerElement(
            element_id=f"flower_{i + 1:02d}",
            kind="flower",
            z_order=(params.z_front_base + i) if front else (params.z_behind_base + i),
            anchor_xy=b.tip_xy,
            parent_id=b.element_id,
            radius_px=float(radius),
            base_rotation_rad=rotation,
            petal_colors=[color] * petal_count,
            length_scales=length_scales,
            center_color=tuple(params.center_color),
        ))
    return flowers
