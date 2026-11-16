"""Layer compositing: paint independent elements onto a transparent RGBA canvas in z-order."""

from __future__ import annotations

from collections.abc import Callable, Sequence

import numpy as np

from animation_utils.artwork.elements.base import ChalkElement, CompositeMode


def composite(dst: np.ndarray, src: np.ndarray, mode: CompositeMode) -> None:
    """Composite an RGBA layer onto dst in place. 'over' is standard alpha-over; 'replace' overwrites covered pixels."""
    src_mask = src[:, :, 3] > 0
    if not np.any(src_mask):
        return
    if mode == "replace":
        dst[src_mask] = src[src_mask]
        return
    s = src[src_mask].astype(np.float32)
    d = dst[src_mask].astype(np.float32)
    sa = s[:, 3:4] / 255.0
    da = d[:, 3:4] / 255.0
    out_a = sa + da * (1.0 - sa)
    out_rgb = (s[:, :3] * sa + d[:, :3] * da * (1.0 - sa)) / np.maximum(out_a, 1e-9)
    dst[src_mask] = np.clip(np.round(np.column_stack([out_rgb, out_a * 255.0])), 0, 255).astype(np.uint8)


def paint(canvas: np.ndarray, element: ChalkElement, mode: CompositeMode) -> None:
    """Paint one element. Replace mode draws path elements in place to reproduce approved strokes exactly."""
    if mode == "replace" and element.paints_in_place:
        element.draw(canvas)
    else:
        composite(canvas, element.render(canvas.shape[:2]), mode)


def compose(
    elements: Sequence[ChalkElement],
    shape: tuple[int, int],
    mode: CompositeMode = "over",
    after_paths: Callable[[np.ndarray], None] | None = None,
    finish: Callable[[np.ndarray], None] | None = None,
) -> np.ndarray:
    """Paint visible elements in z-order onto a transparent canvas.

    after_paths runs once after the path group (stem and branches) and before any other element.
    finish runs last, after every element is painted.
    """
    canvas = np.zeros((*shape, 4), dtype=np.uint8)
    paths_done = False
    for element in sorted((e for e in elements if e.visible), key=lambda e: e.z_order):
        if not paths_done and not element.paints_in_place:
            if after_paths is not None:
                after_paths(canvas)
            paths_done = True
        paint(canvas, element, mode)
    if not paths_done and after_paths is not None:
        after_paths(canvas)
    if finish is not None:
        finish(canvas)
    return canvas


def checkerboard(h: int, w: int, tile: int = 24) -> np.ndarray:
    out = np.zeros((h, w, 3), dtype=np.uint8)
    for y in range(0, h, tile):
        for x in range(0, w, tile):
            v = 206 if ((x // tile + y // tile) % 2 == 0) else 170
            out[y : y + tile, x : x + tile] = (v, v, v)
    return out


def over_checkerboard(rgba: np.ndarray) -> np.ndarray:
    """Flatten an RGBA artwork over a grey checkerboard, returning BGR for OpenCV writers."""
    h, w = rgba.shape[:2]
    bg = checkerboard(h, w)
    alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
    fg = rgba[:, :, :3][:, :, ::-1].astype(np.float32)  # RGB -> BGR
    return np.clip(fg * alpha + bg.astype(np.float32) * (1.0 - alpha), 0, 255).astype(np.uint8)
