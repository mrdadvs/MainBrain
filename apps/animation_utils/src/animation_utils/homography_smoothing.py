from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import cv2
import numpy as np


SmoothMethod = Literal["moving_average", "savitzky_golay"]


@dataclass(frozen=True)
class SmoothingConfig:
    window_size: int = 5
    method: SmoothMethod = "moving_average"
    sg_poly_order: int = 2
    grid_x_count: int = 7
    grid_y_count: int = 11
    discontinuity_threshold_px: float = 35.0
    min_segment_length: int = 5


def _parse_raw_homographies(tracking: dict[str, Any]) -> list[np.ndarray]:
    frames = tracking.get("frames", [])
    if not frames:
        raise ValueError("tracking must contain non-empty 'frames'")
    homographies: list[np.ndarray] = []
    for rec in frames:
        h = np.asarray(rec["homography_plane_to_image"], dtype=np.float64)
        if h.shape != (3, 3):
            raise ValueError("invalid homography shape in tracking JSON")
        homographies.append(h)
    return homographies


def _reference_img_to_plane_h(tracking: dict[str, Any]) -> np.ndarray:
    ann = tracking.get("annotation")
    if ann is None:
        raise ValueError("tracking missing annotation")
    corners = np.asarray(ann["plane_corners_px"], dtype=np.float32)
    if corners.shape != (4, 2):
        raise ValueError("annotation plane_corners_px must be [4,2]")
    unit = np.asarray([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], dtype=np.float32)
    h_img_from_plane = cv2.getPerspectiveTransform(unit, corners)
    return np.linalg.inv(h_img_from_plane)


def _valid_plane_polygon(tracking: dict[str, Any]) -> np.ndarray:
    ann = tracking["annotation"]
    poly_px = ann.get("surface_polygon_px")
    if poly_px is None:
        poly_px = ann["plane_corners_px"]
    poly_ref = np.asarray(poly_px, dtype=np.float32)
    if poly_ref.ndim != 2 or poly_ref.shape[1] != 2 or poly_ref.shape[0] < 3:
        raise ValueError("surface polygon must be [N,2], N>=3")
    h_plane_from_ref = _reference_img_to_plane_h(tracking)
    plane_poly = cv2.perspectiveTransform(poly_ref.reshape(-1, 1, 2), h_plane_from_ref).reshape(-1, 2)
    return plane_poly.astype(np.float64)


def _build_control_points(tracking: dict[str, Any], cfg: SmoothingConfig) -> np.ndarray:
    poly = _valid_plane_polygon(tracking)
    x_min, y_min = np.min(poly, axis=0)
    x_max, y_max = np.max(poly, axis=0)
    xs = np.linspace(float(x_min), float(x_max), cfg.grid_x_count, dtype=np.float64)
    ys = np.linspace(float(y_min), float(y_max), cfg.grid_y_count, dtype=np.float64)
    points: list[tuple[float, float]] = []
    for y in ys:
        for x in xs:
            inside = cv2.pointPolygonTest(poly.astype(np.float32), (float(x), float(y)), False)
            if inside >= 0:
                points.append((float(x), float(y)))
    if len(points) < 6:
        raise ValueError("insufficient control points inside valid plane polygon")
    return np.asarray(points, dtype=np.float64)


def _project_points(points_plane: np.ndarray, homography: np.ndarray) -> np.ndarray:
    pts = points_plane.reshape(-1, 1, 2).astype(np.float64)
    mapped = cv2.perspectiveTransform(pts.astype(np.float32), homography.astype(np.float32))
    return mapped.reshape(-1, 2).astype(np.float64)


def _sg_coeffs(window_size: int, poly_order: int) -> np.ndarray:
    if window_size % 2 == 0 or window_size < 3:
        raise ValueError("window_size must be odd and >= 3")
    if poly_order < 1 or poly_order >= window_size:
        raise ValueError("sg poly_order must be >=1 and < window_size")
    half = window_size // 2
    t = np.arange(-half, half + 1, dtype=np.float64)
    a = np.vstack([t**p for p in range(poly_order + 1)]).T
    pinv = np.linalg.pinv(a)
    return pinv[0]


def _smooth_sequence(seq: np.ndarray, cfg: SmoothingConfig) -> np.ndarray:
    n = seq.shape[0]
    out = seq.copy()
    half = cfg.window_size // 2
    sg = _sg_coeffs(cfg.window_size, cfg.sg_poly_order) if cfg.method == "savitzky_golay" else None
    for i in range(n):
        lo = max(0, i - half)
        hi = min(n, i + half + 1)
        chunk = seq[lo:hi]
        if chunk.shape[0] == 0:
            continue
        if cfg.method == "moving_average":
            out[i] = np.mean(chunk)
            continue
        if chunk.shape[0] < cfg.window_size:
            out[i] = seq[i]
            continue
        out[i] = float(np.dot(sg, chunk))
    return out


def _build_segments(tracking: dict[str, Any], control_points: np.ndarray, cfg: SmoothingConfig) -> list[tuple[int, int]]:
    frames = tracking["frames"]
    homographies = _parse_raw_homographies(tracking)
    reliable = [bool(rec.get("confidence", {}).get("reliable", True)) for rec in frames]
    segments: list[tuple[int, int]] = []
    start: int | None = None
    prev_proj: np.ndarray | None = None
    prev_idx: int | None = None
    for i, (is_reliable, h) in enumerate(zip(reliable, homographies)):
        if not is_reliable:
            if start is not None and prev_idx is not None and prev_idx - start + 1 >= cfg.min_segment_length:
                segments.append((start, prev_idx))
            start = None
            prev_proj = None
            prev_idx = None
            continue
        proj = _project_points(control_points, h)
        discontinuity = False
        if prev_proj is not None:
            displacement = np.linalg.norm(proj - prev_proj, axis=1)
            if float(np.median(displacement)) > cfg.discontinuity_threshold_px:
                discontinuity = True
        if discontinuity:
            if start is not None and prev_idx is not None and prev_idx - start + 1 >= cfg.min_segment_length:
                segments.append((start, prev_idx))
            start = i
        elif start is None:
            start = i
        prev_proj = proj
        prev_idx = i
    if start is not None and prev_idx is not None and prev_idx - start + 1 >= cfg.min_segment_length:
        segments.append((start, prev_idx))
    return segments


def smooth_tracking_homographies(tracking: dict[str, Any], cfg: SmoothingConfig) -> dict[str, Any]:
    if cfg.window_size % 2 == 0 or cfg.window_size < 3:
        raise ValueError("window_size must be odd and >=3")
    homographies = _parse_raw_homographies(tracking)
    control_plane = _build_control_points(tracking, cfg)
    segments = _build_segments(tracking, control_plane, cfg)

    projections = np.zeros((len(homographies), control_plane.shape[0], 2), dtype=np.float64)
    for i, h in enumerate(homographies):
        projections[i] = _project_points(control_plane, h)
    smoothed_proj = projections.copy()
    for start, end in segments:
        seg = projections[start : end + 1]
        for p in range(seg.shape[1]):
            smoothed_proj[start : end + 1, p, 0] = _smooth_sequence(seg[:, p, 0], cfg)
            smoothed_proj[start : end + 1, p, 1] = _smooth_sequence(seg[:, p, 1], cfg)

    output = {
        "metadata": dict(tracking["metadata"]),
        "annotation": tracking["annotation"],
        "frames": [],
    }
    output["metadata"]["smoothing"] = {
        "method": cfg.method,
        "window_size": cfg.window_size,
        "sg_poly_order": cfg.sg_poly_order,
        "grid_x_count": cfg.grid_x_count,
        "grid_y_count": cfg.grid_y_count,
        "discontinuity_threshold_px": cfg.discontinuity_threshold_px,
        "segments": [{"start": s, "end": e} for s, e in segments],
    }

    segment_lookup = np.zeros(len(homographies), dtype=bool)
    for s, e in segments:
        segment_lookup[s : e + 1] = True
    for i, (rec, raw_h) in enumerate(zip(tracking["frames"], homographies)):
        new_rec = dict(rec)
        conf = dict(new_rec.get("confidence", {}))
        if segment_lookup[i]:
            dst = smoothed_proj[i].astype(np.float32)
            src = control_plane.astype(np.float32)
            h_fit, _ = cv2.findHomography(src, dst, method=0)
            if h_fit is None:
                h_fit = raw_h
                conf["smoothing_status"] = "fit_failed_raw_used"
            else:
                conf["smoothing_status"] = "smoothed"
            new_rec["homography_plane_to_image"] = [[float(v) for v in row] for row in h_fit]
        else:
            new_rec["homography_plane_to_image"] = [[float(v) for v in row] for row in raw_h]
            conf["smoothing_status"] = "raw_unmodified"
        new_rec["confidence"] = conf
        output["frames"].append(new_rec)
    return output

