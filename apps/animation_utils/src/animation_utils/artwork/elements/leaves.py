"""Leaf element and builder. Leaves attach to stem edges and scale up from their base."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math

import cv2
import numpy as np

from animation_utils.artwork.elements.base import Color, ChalkElement, RGBA
from animation_utils.artwork.elements.paths import STEM_ID, BranchSpec, StemParams


def leaf_outline(
    base_xy: tuple[float, float],
    direction_rad: float,
    length_px: float,
    base_half_width_px: float,
    bend_px: float = 0.0,
) -> np.ndarray:
    """Heart-like leaf outline: rounded base, widest near the first third, smoothly sloping to a tip."""
    bx, by = base_xy
    dx, dy = math.cos(direction_rad), math.sin(direction_rad)
    px, py = -dy, dx
    a, b = 0.55, 0.9
    ts = np.linspace(0.0, 1.0, 96)
    left, right = [], []
    for t in ts:
        half = base_half_width_px * math.sin(math.pi * t**a) ** b
        cx = bx + dx * length_px * t + px * bend_px * t * (1.0 - t)
        cy = by + dy * length_px * t + py * bend_px * t * (1.0 - t)
        left.append((cx + px * half, cy + py * half))
        right.append((cx - px * half, cy - py * half))
    return np.array(left + right[::-1], dtype=np.float32)


@dataclass(kw_only=True, eq=False)
class LeafElement(ChalkElement):
    """Leaf attached at its base (anchor); scale and rotation pivot around the base."""

    direction_rad: float
    length_px: float
    half_width_px: float
    bend_px: float
    color_rgb: Color
    fill_alpha: int = 230
    vein_color: RGBA = (35, 95, 35, 245)

    def render(self, shape: tuple[int, int]) -> np.ndarray:
        layer = np.zeros((*shape, 4), dtype=np.uint8)
        if self.scale <= 0.0:
            return layer
        bx, by = self.anchor_xy
        direction = self.direction_rad + self.rotation_rad
        length = self.length_px * self.scale
        outline = leaf_outline(self.anchor_xy, direction, length, self.half_width_px * self.scale, self.bend_px * self.scale)
        cv2.fillPoly(layer, [np.round(outline * 4).astype(np.int32)], self.color_rgb + (self.fill_alpha,), cv2.LINE_AA, shift=2)
        dx, dy = math.cos(direction), math.sin(direction)
        v0 = (int(round(bx + dx * length * 0.12)), int(round(by + dy * length * 0.12)))
        v1 = (int(round(bx + dx * length * 0.8)), int(round(by + dy * length * 0.8)))
        cv2.line(layer, v0, v1, self.vein_color, 1, cv2.LINE_AA)
        return layer


@dataclass(frozen=True)
class LeafParams:
    max_count: int = 6
    candidate_count: int = 60
    candidate_start_index: int = 36
    candidate_end_margin: int = 42
    min_index_gap: int = 36
    branch_clearance_px: float = 30.0
    leaf_clearance_px: float = 12.0
    length_px: tuple[float, float] = (120.0, 172.0)
    half_width_frac: tuple[float, float] = (0.21, 0.25)
    bend_frac: tuple[float, float] = (-0.06, 0.06)
    direction_sweep: float = 0.55
    direction_jitter_rad: float = 0.10
    edge_inset_px: float = 3.0
    palette: tuple[Color, ...] = ((78, 171, 87), (92, 186, 101), (70, 156, 78))
    z_base: int = 200


def _min_dist_points(points: np.ndarray, other: np.ndarray) -> float:
    diff = points[:, None, :] - other[None, :, :]
    return float(np.min(np.linalg.norm(diff, axis=2)))


def _min_dist_to_segment(points: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
    ab = b - a
    denom = max(float(ab @ ab), 1e-9)
    t = np.clip(((points - a) @ ab) / denom, 0.0, 1.0)
    proj = a + t[:, None] * ab
    return float(np.min(np.linalg.norm(points - proj, axis=1)))


def plan_leaves(
    stem: np.ndarray,
    stem_params: StemParams,
    branches: Sequence[BranchSpec],
    params: LeafParams,
    seed: int,
) -> list[LeafElement]:
    rng = np.random.default_rng(seed)
    branch_segs = [
        (np.array(b.origin_xy, dtype=np.float64), np.array(b.tip_xy, dtype=np.float64)) for b in branches
    ]
    placed_outlines: list[np.ndarray] = []
    candidate_ids = np.linspace(
        params.candidate_start_index, len(stem) - params.candidate_end_margin, params.candidate_count
    ).astype(int)
    selected: list[int] = []
    leaves: list[LeafElement] = []
    for sid in candidate_ids:
        if len(leaves) >= params.max_count:
            break
        if selected and min(abs(int(sid) - s2) for s2 in selected) < params.min_index_gap:
            continue
        p_prev = stem[sid - 2]
        p_next = stem[sid + 2]
        tangent = p_next - p_prev
        theta = math.atan2(float(tangent[1]), float(tangent[0]))
        side = 1.0 if (len(selected) % 2 == 0) else -1.0
        normal_theta = theta + side * (math.pi / 2.0)
        # Leaves angle away from the stem, swept toward the growing tip.
        toward_tip = math.atan2(math.sin(theta - normal_theta), math.cos(theta - normal_theta))
        direction = normal_theta + params.direction_sweep * toward_tip + float(
            rng.uniform(-params.direction_jitter_rad, params.direction_jitter_rad)
        )

        x, y = float(stem[sid, 0]), float(stem[sid, 1])
        local_t = sid / (len(stem) - 1)
        local_stem_w = stem_params.width_at(local_t)
        edge_r = 0.5 * local_stem_w - params.edge_inset_px
        base = (x + math.cos(normal_theta) * edge_r, y + math.sin(normal_theta) * edge_r)

        length = float(rng.uniform(*params.length_px))
        base_half_w = length * float(rng.uniform(*params.half_width_frac))
        bend = float(rng.uniform(*params.bend_frac)) * length
        outline = leaf_outline(base, direction, length, base_half_w, bend)

        if any(_min_dist_to_segment(outline, a, b) < params.branch_clearance_px for a, b in branch_segs):
            continue
        if any(_min_dist_points(outline, other) < params.leaf_clearance_px for other in placed_outlines):
            continue
        selected.append(int(sid))
        placed_outlines.append(outline)
        i = len(leaves)
        leaves.append(LeafElement(
            element_id=f"leaf_{i + 1:02d}",
            kind="leaf",
            z_order=params.z_base + i,
            anchor_xy=(float(base[0]), float(base[1])),
            parent_id=STEM_ID,
            direction_rad=float(direction),
            length_px=float(length),
            half_width_px=float(base_half_w),
            bend_px=float(bend),
            color_rgb=tuple(params.palette[i % len(params.palette)]),
        ))
    return leaves
