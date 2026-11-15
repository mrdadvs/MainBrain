from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .io import iter_video_frames, write_json
from .types import Annotation, to_serializable_matrix


@dataclass
class TrackerConfig:
    max_features: int = 500
    min_features: int = 120
    quality_level: float = 0.01
    min_distance: int = 7
    block_size: int = 7
    lk_win_size: tuple[int, int] = (21, 21)
    lk_max_level: int = 3
    lk_max_count: int = 30
    lk_eps: float = 0.01
    ransac_reproj_threshold: float = 3.0
    reliability_min_inliers: int = 30
    reliability_min_ratio: float = 0.5
    reliability_max_reproj_error: float = 4.0


def _polygon_mask(shape: tuple[int, int], polygon: np.ndarray) -> np.ndarray:
    mask = np.zeros(shape, dtype=np.uint8)
    cv2.fillPoly(mask, [polygon.astype(np.int32)], 255)
    return mask


def _project_points(points: np.ndarray, homography: np.ndarray) -> np.ndarray:
    pts = points.reshape(-1, 1, 2).astype(np.float32)
    projected = cv2.perspectiveTransform(pts, homography)
    return projected.reshape(-1, 2)


def _build_detection_mask(
    frame_shape: tuple[int, int],
    current_homography: np.ndarray,
    surface_polygon_plane: np.ndarray | None,
) -> np.ndarray | None:
    if surface_polygon_plane is None:
        return None
    polygon_img = _project_points(surface_polygon_plane, current_homography)
    return _polygon_mask(frame_shape, polygon_img)


def _detect_features(
    gray: np.ndarray,
    max_features: int,
    quality_level: float,
    min_distance: int,
    block_size: int,
    mask: np.ndarray | None,
) -> np.ndarray:
    pts = cv2.goodFeaturesToTrack(
        gray,
        maxCorners=max_features,
        qualityLevel=quality_level,
        minDistance=min_distance,
        blockSize=block_size,
        mask=mask,
    )
    if pts is None:
        return np.empty((0, 2), dtype=np.float32)
    return pts.reshape(-1, 2)


def _filter_new_points(candidate_pts: np.ndarray, existing_pts: np.ndarray, min_distance: float) -> np.ndarray:
    if candidate_pts.size == 0:
        return candidate_pts
    if existing_pts.size == 0:
        return candidate_pts
    keep: list[np.ndarray] = []
    for pt in candidate_pts:
        d = np.linalg.norm(existing_pts - pt[None, :], axis=1)
        if float(np.min(d)) >= min_distance:
            keep.append(pt)
    if not keep:
        return np.empty((0, 2), dtype=np.float32)
    return np.asarray(keep, dtype=np.float32)


def track_plane_on_frames(
    frames: list[np.ndarray],
    annotation: Annotation,
    config: TrackerConfig | None = None,
    reference_frame_index: int = 0,
) -> dict[str, Any]:
    if not frames:
        raise ValueError("frames must not be empty")
    if reference_frame_index < 0 or reference_frame_index >= len(frames):
        raise ValueError("reference_frame_index out of bounds")
    cfg = config or TrackerConfig()
    ref_frame = frames[reference_frame_index]
    h, w = ref_frame.shape[:2]
    plane_rect = np.asarray([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], dtype=np.float32)
    h_img_from_plane = cv2.getPerspectiveTransform(plane_rect, annotation.plane_corners_px.astype(np.float32))
    h_plane_from_img = np.linalg.inv(h_img_from_plane)

    surface_polygon_img = annotation.surface_polygon_px
    if surface_polygon_img is None:
        surface_polygon_img = annotation.plane_corners_px
    surface_polygon_plane = _project_points(surface_polygon_img, h_plane_from_img)

    gray_ref = cv2.cvtColor(ref_frame, cv2.COLOR_BGR2GRAY)
    init_mask = _build_detection_mask(gray_ref.shape, h_img_from_plane, surface_polygon_plane)
    ref_img_pts = _detect_features(
        gray_ref,
        cfg.max_features,
        cfg.quality_level,
        cfg.min_distance,
        cfg.block_size,
        init_mask,
    )
    if ref_img_pts.shape[0] < 4:
        raise ValueError("insufficient initial features; adjust annotation/surface polygon")
    ref_plane_pts = _project_points(ref_img_pts, h_plane_from_img)
    frame_results: list[dict[str, Any] | None] = [None] * len(frames)

    def append_frame_result(
        frame_index: int,
        homography: np.ndarray,
        inliers: int,
        total: int,
        reproj_error: float | None,
        reliable: bool,
        status: str,
    ) -> None:
        ratio = float(inliers / total) if total > 0 else 0.0
        frame_results[frame_index] = {
            "frame_index": frame_index,
            "homography_plane_to_image": to_serializable_matrix(homography),
            "confidence": {
                "tracked_points": int(total),
                "inlier_count": int(inliers),
                "inlier_ratio": ratio,
                "reprojection_error": float(reproj_error) if reproj_error is not None else None,
                "reliable": bool(reliable),
                "status": status,
            },
        }

    append_frame_result(
        frame_index=reference_frame_index,
        homography=h_img_from_plane,
        inliers=int(ref_img_pts.shape[0]),
        total=int(ref_img_pts.shape[0]),
        reproj_error=0.0,
        reliable=True,
        status="reference_frame",
    )

    lk_criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, cfg.lk_max_count, cfg.lk_eps)

    def track_direction(target_indices: list[int]) -> None:
        gray_prev = gray_ref.copy()
        prev_img_pts = ref_img_pts.copy()
        prev_plane_pts = ref_plane_pts.copy()
        current_h = h_img_from_plane.copy()
        for frame_index in target_indices:
            frame = frames[frame_index]
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if prev_img_pts.shape[0] < 4:
                append_frame_result(
                    frame_index,
                    current_h,
                    inliers=0,
                    total=int(prev_img_pts.shape[0]),
                    reproj_error=None,
                    reliable=False,
                    status="too_few_points",
                )
                gray_prev = gray
                continue

            next_pts_raw, status, _ = cv2.calcOpticalFlowPyrLK(
                gray_prev,
                gray,
                prev_img_pts.astype(np.float32).reshape(-1, 1, 2),
                None,
                winSize=cfg.lk_win_size,
                maxLevel=cfg.lk_max_level,
                criteria=lk_criteria,
            )
            if next_pts_raw is None or status is None:
                append_frame_result(
                    frame_index,
                    current_h,
                    inliers=0,
                    total=int(prev_img_pts.shape[0]),
                    reproj_error=None,
                    reliable=False,
                    status="optical_flow_failed",
                )
                gray_prev = gray
                continue

            status_flat = status.reshape(-1).astype(bool)
            next_pts = next_pts_raw.reshape(-1, 2)[status_flat]
            matched_plane_pts = prev_plane_pts[status_flat]

            in_bounds = (
                (next_pts[:, 0] >= 0)
                & (next_pts[:, 0] < w)
                & (next_pts[:, 1] >= 0)
                & (next_pts[:, 1] < h)
            )
            next_pts = next_pts[in_bounds]
            matched_plane_pts = matched_plane_pts[in_bounds]

            if next_pts.shape[0] >= 4:
                estimated_h, inlier_mask = cv2.findHomography(
                    matched_plane_pts.astype(np.float32),
                    next_pts.astype(np.float32),
                    method=cv2.RANSAC,
                    ransacReprojThreshold=cfg.ransac_reproj_threshold,
                )
            else:
                estimated_h, inlier_mask = None, None

            if estimated_h is None or inlier_mask is None:
                append_frame_result(
                    frame_index,
                    current_h,
                    inliers=0,
                    total=int(next_pts.shape[0]),
                    reproj_error=None,
                    reliable=False,
                    status="homography_failed",
                )
                gray_prev = gray
                prev_img_pts = next_pts
                prev_plane_pts = matched_plane_pts
                continue

            inliers_bool = inlier_mask.reshape(-1).astype(bool)
            inlier_img = next_pts[inliers_bool]
            inlier_plane = matched_plane_pts[inliers_bool]
            inlier_count = int(inlier_img.shape[0])
            tracked_total = int(next_pts.shape[0])

            reproj_error: float | None = None
            if inlier_count > 0:
                projected = _project_points(inlier_plane, estimated_h)
                errors = np.linalg.norm(projected - inlier_img, axis=1)
                reproj_error = float(np.median(errors))

            inlier_ratio = float(inlier_count / tracked_total) if tracked_total > 0 else 0.0
            reliable = (
                inlier_count >= cfg.reliability_min_inliers
                and inlier_ratio >= cfg.reliability_min_ratio
                and reproj_error is not None
                and reproj_error <= cfg.reliability_max_reproj_error
            )
            status_text = "ok" if reliable else "low_confidence"
            current_h = estimated_h

            keep_img_pts = inlier_img
            keep_plane_pts = inlier_plane
            detect_mask = _build_detection_mask(gray.shape, current_h, surface_polygon_plane)
            needed = max(0, cfg.max_features - keep_img_pts.shape[0])
            if needed > 0:
                candidates = _detect_features(
                    gray,
                    max_features=min(cfg.max_features, needed * 2),
                    quality_level=cfg.quality_level,
                    min_distance=cfg.min_distance,
                    block_size=cfg.block_size,
                    mask=detect_mask,
                )
                new_img_pts = _filter_new_points(candidates, keep_img_pts, float(cfg.min_distance))
                if new_img_pts.shape[0] > needed:
                    new_img_pts = new_img_pts[:needed]
                if new_img_pts.shape[0] > 0:
                    new_plane_pts = _project_points(new_img_pts, np.linalg.inv(current_h))
                    keep_img_pts = np.vstack([keep_img_pts, new_img_pts])
                    keep_plane_pts = np.vstack([keep_plane_pts, new_plane_pts])

            append_frame_result(
                frame_index=frame_index,
                homography=current_h,
                inliers=inlier_count,
                total=tracked_total,
                reproj_error=reproj_error,
                reliable=reliable,
                status=status_text,
            )

            prev_img_pts = keep_img_pts
            prev_plane_pts = keep_plane_pts
            gray_prev = gray

            if prev_img_pts.shape[0] < cfg.min_features:
                detect_mask = _build_detection_mask(gray.shape, current_h, surface_polygon_plane)
                refill = _detect_features(
                    gray,
                    cfg.max_features,
                    cfg.quality_level,
                    cfg.min_distance,
                    cfg.block_size,
                    detect_mask,
                )
                refill = _filter_new_points(refill, prev_img_pts, float(cfg.min_distance))
                if refill.shape[0] > 0:
                    refill_plane = _project_points(refill, np.linalg.inv(current_h))
                    prev_img_pts = np.vstack([prev_img_pts, refill])
                    prev_plane_pts = np.vstack([prev_plane_pts, refill_plane])

    track_direction(list(range(reference_frame_index + 1, len(frames))))
    track_direction(list(range(reference_frame_index - 1, -1, -1)))

    results = [r for r in frame_results if r is not None]
    if len(results) != len(frames):
        missing = [i for i, r in enumerate(frame_results) if r is None]
        raise ValueError(f"tracking did not produce all frame results; missing={missing}")
    unreliable = [r["frame_index"] for r in results if not r["confidence"]["reliable"]]
    return {
        "metadata": {
            "frame_count": len(frames),
            "frame_width": int(w),
            "frame_height": int(h),
            "reference_frame_index": int(reference_frame_index),
            "unreliable_frames": unreliable,
        },
        "annotation": {
            "plane_corners_px": annotation.plane_corners_px.tolist(),
            "surface_polygon_px": annotation.surface_polygon_px.tolist()
            if annotation.surface_polygon_px is not None
            else None,
        },
        "frames": results,
    }


def track_plane_in_video(
    video_path: Path,
    annotation: Annotation,
    output_json: Path,
    config: TrackerConfig | None = None,
    reference_frame_index: int = 0,
) -> dict[str, Any]:
    video_meta, frames = iter_video_frames(video_path)
    result = track_plane_on_frames(
        frames,
        annotation=annotation,
        config=config,
        reference_frame_index=reference_frame_index,
    )
    result["metadata"]["fps"] = video_meta["fps"]
    write_json(output_json, result)
    return result
