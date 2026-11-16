"""Composite vine builder: assembles stem, branch, leaf and flower elements from one spec."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from animation_utils.artwork.composites.layers import compose
from animation_utils.artwork.effects.chalk_texture import apply_chalk_texture, apply_stem_texture, chalk_edge_mask
from animation_utils.artwork.effects.growth import GrowthWindow, pose_elements
from animation_utils.artwork.elements.base import ChalkElement, CompositeMode
from animation_utils.artwork.elements.flowers import FlowerParams, plan_flowers
from animation_utils.artwork.elements.leaves import LeafParams, plan_leaves
from animation_utils.artwork.elements.paths import (
    BranchParams,
    StemParams,
    branch_elements,
    build_stem_path,
    plan_branches,
    stem_element,
)


@dataclass(frozen=True)
class ChalkTexture:
    """Finished-art chalk grain, specks and ragged edges. Only applied when a spec includes it."""

    grain_strength: float = 0.06
    speck_threshold: float = 1.8
    edge_dropout_threshold: float = -1.2


@dataclass(frozen=True)
class VineSpec:
    """Everything that defines a vine design. Leaves, flowers and chalk texture are optional stages."""

    seed: int = 42
    canvas_width: int = 451
    canvas_height: int = 1800
    stem: StemParams = field(default_factory=StemParams)
    branches: BranchParams = field(default_factory=BranchParams)
    leaves: LeafParams | None = None
    flowers: FlowerParams | None = None
    chalk_texture: ChalkTexture | None = None


@dataclass(frozen=True)
class VineArtwork:
    spec: VineSpec
    elements: tuple[ChalkElement, ...]
    metrics: dict[str, float]

    def element(self, element_id: str) -> ChalkElement:
        for e in self.elements:
            if e.element_id == element_id:
                return e
        raise KeyError(element_id)


def build_vine_elements(spec: VineSpec) -> VineArtwork:
    """Independent stem, branch, leaf and flower elements with z-order, anchors and parents set."""
    stem = build_stem_path(spec.canvas_width, spec.canvas_height, spec.stem)
    branches = plan_branches(stem, spec.canvas_width, spec.canvas_height, spec.branches, spec.seed)
    elements: list[ChalkElement] = [stem_element(stem, spec.stem), *branch_elements(branches, spec.branches)]
    x_vals = stem[:, 0]
    metrics: dict[str, float] = {
        "stem_coverage_ratio_canvas_width": float((np.max(x_vals) - np.min(x_vals)) / spec.canvas_width),
        "branch_count": float(len(branches)),
    }
    if spec.leaves is not None:
        leaves = plan_leaves(stem, spec.stem, branches, spec.leaves, spec.seed + 101)
        elements.extend(leaves)
        metrics["leaf_count"] = float(len(leaves))
    if spec.flowers is not None:
        flowers = plan_flowers(branches, spec.flowers, spec.seed + 202)
        elements.extend(flowers)
        front = sum(f.z_order >= spec.flowers.z_front_base for f in flowers)
        metrics.update({
            "flower_count": float(len(flowers)),
            "flower_front_count": float(front),
            "flower_behind_count": float(len(flowers) - front),
        })
    return VineArtwork(spec=spec, elements=tuple(elements), metrics=metrics)


def _shape(spec: VineSpec) -> tuple[int, int]:
    return spec.canvas_height, spec.canvas_width


def texture_edge_mask(
    spec: VineSpec,
    elements: list[ChalkElement] | tuple[ChalkElement, ...],
    composite: CompositeMode = "over",
) -> np.ndarray:
    """Chalk edge outline of the fully assembled artwork. Pass it to render_vine so partial frames match."""
    pre_texture = compose(elements, _shape(spec), mode=composite,
                          after_paths=lambda canvas: apply_stem_texture(canvas, seed=spec.seed))
    return chalk_edge_mask(pre_texture[:, :, 3] > 0)


def render_vine(
    spec: VineSpec,
    elements: list[ChalkElement] | tuple[ChalkElement, ...],
    composite: CompositeMode = "over",
    edge_mask: np.ndarray | None = None,
) -> np.ndarray:
    """Composite elements to a transparent RGBA canvas with the spec's texture passes."""
    texture = spec.chalk_texture

    def finish(rgba: np.ndarray) -> None:
        apply_chalk_texture(
            rgba,
            seed=spec.seed + 303,
            grain_strength=texture.grain_strength,
            speck_threshold=texture.speck_threshold,
            edge_dropout_threshold=texture.edge_dropout_threshold,
            edge_mask=edge_mask,
        )

    return compose(
        elements,
        _shape(spec),
        mode=composite,
        after_paths=lambda canvas: apply_stem_texture(canvas, seed=spec.seed),
        finish=finish if texture is not None else None,
    )


def render_growth_frame(
    spec: VineSpec,
    elements: list[ChalkElement] | tuple[ChalkElement, ...],
    windows: dict[str, GrowthWindow],
    t: float,
    edge_mask: np.ndarray | None = None,
    composite: CompositeMode = "over",
) -> np.ndarray:
    """Vine RGBA at clip time t. Pass the edge_mask from texture_edge_mask for flicker-free growth."""
    return render_vine(spec, pose_elements(elements, windows, t), composite, edge_mask)


def approved_flowering_vine(seed: int = 42) -> VineSpec:
    """The user-approved Stage 3 design: stem, branches, six leaves, blue and purple flowers, chalk texture."""
    return VineSpec(
        seed=seed,
        leaves=LeafParams(),
        flowers=FlowerParams(),
        chalk_texture=ChalkTexture(),
    )


def stage2_leafy_vine(seed: int = 42) -> VineSpec:
    """Approved Stage 2 design (stem, branches, leaves), kept for reproduction checks."""
    return VineSpec(seed=seed, leaves=LeafParams())


def stage1_stem_vine(seed: int = 42) -> VineSpec:
    """Approved Stage 1 design (stem and branches), kept for reproduction checks."""
    return VineSpec(seed=seed)


def alternate_flowering_vine(seed: int = 7) -> VineSpec:
    """Variation for comparison: taller stem curve, five larger leaves, smaller six-petal blue and purple flowers."""
    base = approved_flowering_vine(seed)
    return VineSpec(
        seed=seed,
        stem=StemParams(wiggle_amp_frac=0.19, sway_amp_frac=0.07),
        branches=BranchParams(count=7),
        leaves=LeafParams(
            max_count=5,
            length_px=(150.0, 200.0),
            half_width_frac=(0.23, 0.27),
            palette=((64, 150, 80), (84, 174, 96)),
        ),
        flowers=FlowerParams(base_radius_px=54.0, petal_counts=(6,)),
        chalk_texture=base.chalk_texture,
    )
