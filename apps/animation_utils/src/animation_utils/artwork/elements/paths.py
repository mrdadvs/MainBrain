"""Stem and branch builders. Both use one path element type that can be drawn partially by arc length."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import ClassVar

import cv2
import numpy as np

from animation_utils.artwork.elements.base import ChalkElement, RGBA, transform_points


STEM_ID = "stem"


@dataclass(kw_only=True, eq=False)
class PathElement(ChalkElement):
    """Dual-stroke polyline. growth in [0, 1] draws that fraction of its total arc length."""

    points: np.ndarray
    core_widths: list[int]
    soft_widths: list[int]
    soft_color: RGBA
    core_color: RGBA
    growth: float = 1.0
    paints_in_place: ClassVar[bool] = True

    def _width(self, width: int) -> int:
        if self.scale == 1.0:
            return width
        return max(1, int(round(width * self.scale)))

    def _visible_segments(self) -> list[tuple[tuple, tuple, int, int]]:
        pts = transform_points(self.points, np.asarray(self.anchor_xy, dtype=np.float64), self.scale, self.rotation_rad)
        seg_len = np.linalg.norm(np.diff(pts, axis=0), axis=1)
        cum = np.concatenate([[0.0], np.cumsum(seg_len)])
        target = min(max(self.growth, 0.0), 1.0) * cum[-1]
        out = []
        for i in range(len(self.core_widths)):
            if target <= cum[i]:
                break
            if target >= cum[i + 1]:
                end = pts[i + 1]
            else:
                end = pts[i] + (target - cum[i]) / seg_len[i] * (pts[i + 1] - pts[i])
            p0 = tuple(np.round(pts[i]).astype(int))
            p1 = tuple(np.round(end).astype(int))
            out.append((p0, p1, self._width(self.soft_widths[i]), self._width(self.core_widths[i])))
        return out

    def draw(self, canvas: np.ndarray) -> None:
        for p0, p1, w_soft, w_core in self._visible_segments():
            cv2.line(canvas, p0, p1, self.soft_color, w_soft, cv2.LINE_AA)
            cv2.line(canvas, p0, p1, self.core_color, w_core, cv2.LINE_AA)

    def render(self, shape: tuple[int, int]) -> np.ndarray:
        layer = np.zeros((*shape, 4), dtype=np.uint8)
        self.draw(layer)
        return layer


@dataclass(frozen=True)
class StemParams:
    base_width_px: float = 22.0
    tip_width_px: float = 7.0
    samples: int = 420
    y_start_frac: float = 0.92
    y_span_frac: float = 0.84
    wiggle_amp_frac: float = 0.155
    wiggle_freq: float = 0.92
    wiggle_phase: float = 0.25
    sway_amp_frac: float = 0.055
    sway_freq: float = 2.25
    sway_phase: float = 1.15
    x_clip_frac: tuple[float, float] = (0.20, 0.80)
    soft_width_scale: float = 1.55
    soft_min_width_px: int = 4
    soft_color: RGBA = (120, 192, 112, 225)
    core_color: RGBA = (105, 185, 95, 255)

    def width_at(self, t: float) -> float:
        return self.base_width_px * (1.0 - t) + self.tip_width_px * t


@dataclass(frozen=True)
class BranchParams:
    count: int = 9
    first_index: int = 34
    end_margin_index: int = 40
    tangent_span: int = 2
    spread_rad: float = 0.95
    spread_jitter_rad: float = 0.24
    length_px: tuple[float, float] = (42.0, 85.0)
    x_clip_frac: tuple[float, float] = (0.19, 0.81)
    y_clip_frac: tuple[float, float] = (0.05, 0.96)
    base_width_px: float = 8.0
    tip_width_px: float = 4.0
    soft_width_scale: float = 1.45
    soft_min_width_px: int = 3
    soft_color: RGBA = (112, 182, 106, 220)
    core_color: RGBA = (97, 176, 89, 245)


@dataclass(frozen=True)
class BranchSpec:
    """Geometry of one branch; index is 1-based and matches its element_id."""

    index: int
    origin_xy: tuple[float, float]
    tip_xy: tuple[float, float]
    stem_t: float

    @property
    def element_id(self) -> str:
        return f"branch_{self.index:02d}"


def build_stem_path(canvas_width: int, canvas_height: int, params: StemParams) -> np.ndarray:
    """Gently winding centerline from the near edge toward the far end, as float32 (x, y) rows."""
    h, w = canvas_height, canvas_width
    t = np.linspace(0.0, 1.0, params.samples, dtype=np.float32)
    y = (params.y_start_frac - params.y_span_frac * t) * h
    x_center = 0.5 * w
    x = (
        x_center
        + params.wiggle_amp_frac * w * np.sin(2.0 * math.pi * (params.wiggle_freq * t) + params.wiggle_phase)
        + params.sway_amp_frac * w * np.sin(2.0 * math.pi * (params.sway_freq * t) + params.sway_phase)
    )
    x = np.clip(x, params.x_clip_frac[0] * w, params.x_clip_frac[1] * w)
    return np.column_stack([x, y]).astype(np.float32)


def arc_fraction(points: np.ndarray, xy: tuple[float, float]) -> float:
    """Arc-length fraction along a polyline of the point nearest to xy."""
    seg = np.diff(points.astype(np.float64), axis=0)
    seg_len = np.linalg.norm(seg, axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg_len)])
    rel = np.asarray(xy, dtype=np.float64) - points[:-1]
    t = np.clip(np.sum(rel * seg, axis=1) / np.maximum(seg_len**2, 1e-12), 0.0, 1.0)
    nearest = points[:-1] + t[:, None] * seg
    i = int(np.argmin(np.linalg.norm(nearest - np.asarray(xy, dtype=np.float64), axis=1)))
    return float((cum[i] + t[i] * seg_len[i]) / cum[-1])


def plan_branches(
    stem: np.ndarray,
    canvas_width: int,
    canvas_height: int,
    params: BranchParams,
    seed: int,
) -> list[BranchSpec]:
    rng = np.random.default_rng(seed)
    n = len(stem) - 1
    indices = np.linspace(params.first_index, len(stem) - params.end_margin_index, params.count).astype(int)
    branches: list[BranchSpec] = []
    for i, idx in enumerate(indices):
        p0 = stem[idx - params.tangent_span]
        p1 = stem[idx + params.tangent_span]
        tangent = p1 - p0
        theta = math.atan2(float(tangent[1]), float(tangent[0]))
        side = -1.0 if i % 2 == 0 else 1.0
        branch_theta = theta + side * (params.spread_rad + rng.uniform(-params.spread_jitter_rad, params.spread_jitter_rad))
        length = float(rng.uniform(*params.length_px))
        x0, y0 = float(stem[idx, 0]), float(stem[idx, 1])
        x1 = x0 + math.cos(branch_theta) * length
        y1 = y0 + math.sin(branch_theta) * length
        x1 = float(np.clip(x1, params.x_clip_frac[0] * canvas_width, params.x_clip_frac[1] * canvas_width))
        y1 = float(np.clip(y1, params.y_clip_frac[0] * canvas_height, params.y_clip_frac[1] * canvas_height))
        branches.append(BranchSpec(
            index=i + 1,
            origin_xy=(x0, y0),
            tip_xy=(x1, y1),
            stem_t=float(idx) / n,
        ))
    return branches


def stem_element(stem: np.ndarray, params: StemParams) -> PathElement:
    n = len(stem) - 1
    core_widths: list[int] = []
    soft_widths: list[int] = []
    for i in range(1, len(stem)):
        w_core = int(round(params.width_at(i / n)))
        core_widths.append(w_core)
        soft_widths.append(int(max(params.soft_min_width_px, round(w_core * params.soft_width_scale))))
    return PathElement(
        element_id=STEM_ID,
        kind="stem",
        z_order=0,
        anchor_xy=(float(stem[0, 0]), float(stem[0, 1])),
        points=stem.astype(np.float64),
        core_widths=core_widths,
        soft_widths=soft_widths,
        soft_color=params.soft_color,
        core_color=params.core_color,
    )


def branch_elements(branches: list[BranchSpec], params: BranchParams) -> list[PathElement]:
    elements: list[PathElement] = []
    for b in branches:
        w_core = int(round(params.base_width_px * (1.0 - b.stem_t) + params.tip_width_px * b.stem_t))
        elements.append(PathElement(
            element_id=b.element_id,
            kind="branch",
            z_order=b.index,
            anchor_xy=b.origin_xy,
            parent_id=STEM_ID,
            points=np.array([b.origin_xy, b.tip_xy], dtype=np.float64),
            core_widths=[w_core],
            soft_widths=[int(max(params.soft_min_width_px, round(w_core * params.soft_width_scale)))],
            soft_color=params.soft_color,
            core_color=params.core_color,
        ))
    return elements
