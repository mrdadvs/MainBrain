"""Canvas-level chalk texture passes. All grain is computed on fixed rectified canvas coordinates."""

from __future__ import annotations

import cv2
import numpy as np


def chalk_edge_mask(mask: np.ndarray) -> np.ndarray:
    """Boolean pixels of mask that lie on its outline, where chalk edges may drop out."""
    return mask & (cv2.erode(mask.astype(np.uint8), np.ones((3, 3), np.uint8)) == 0)


def apply_stem_texture(rgba: np.ndarray, seed: int, alpha_floor: float = 217.0) -> None:
    """Stem-stage chalk roughness: alpha jitter with ~85% opacity floor and a canvas-fixed tint."""
    mask = rgba[:, :, 3] > 0
    if not np.any(mask):
        return
    h, w = rgba.shape[:2]
    rng = np.random.default_rng(seed)
    alpha = rgba[:, :, 3].astype(np.float32)
    noise = rng.normal(loc=0.0, scale=1.0, size=alpha.shape).astype(np.float32)
    alpha_jitter = np.clip(alpha * (0.985 + 0.02 * noise), 0.0, 255.0)
    alpha_locked = np.clip(alpha_jitter, alpha_floor, 255.0)
    rgba[:, :, 3] = np.where(mask, alpha_locked, alpha).astype(np.uint8)

    tex = np.sin(np.arange(w, dtype=np.float32)[None, :] * 0.04) + np.cos(np.arange(h, dtype=np.float32)[:, None] * 0.03)
    tex = (tex - tex.min()) / (tex.max() - tex.min() + 1e-9)
    rgb = rgba[:, :, :3].astype(np.float32) * (0.92 + 0.08 * tex[:, :, None])
    rgba[:, :, :3] = np.clip(rgb, 0, 255).astype(np.uint8)


def apply_chalk_texture(
    rgba: np.ndarray,
    seed: int,
    grain_strength: float,
    speck_threshold: float,
    edge_dropout_threshold: float,
    alpha_floor: float = 217.0,
    edge_mask: np.ndarray | None = None,
) -> None:
    """Finished-art chalk grain, pale specks and ragged edges.

    edge_mask lets an animation pass the outline of the fully assembled artwork, so partially
    drawn frames dropout exactly the same edge pixels as the final frame. When omitted, the
    outline is taken from the canvas itself.
    """
    mask = rgba[:, :, 3] > 0
    if not np.any(mask):
        return
    rng = np.random.default_rng(seed)
    grain = rng.normal(0.0, 1.0, size=mask.shape).astype(np.float32)
    grain = cv2.GaussianBlur(grain, (0, 0), 0.7)
    grain /= float(np.std(grain)) + 1e-9

    rgb = rgba[:, :, :3].astype(np.float32)
    rgb *= 1.0 + grain_strength * grain[:, :, None]
    specks = mask & (grain > speck_threshold)
    rgb[specks] = rgb[specks] * 0.8 + 255.0 * 0.2
    rgba[:, :, :3] = np.clip(rgb, 0, 255).astype(np.uint8)

    if edge_mask is None:
        edge_mask = chalk_edge_mask(mask)
    alpha = np.clip(rgba[:, :, 3].astype(np.float32) * (0.99 + 0.01 * grain), alpha_floor, 255.0)
    alpha[mask & edge_mask & (grain < edge_dropout_threshold)] = 0.0
    rgba[:, :, 3] = np.where(mask, alpha, 0.0).astype(np.uint8)
