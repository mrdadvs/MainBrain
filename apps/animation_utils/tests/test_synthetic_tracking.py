from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from animation_utils.grid_render import render_grid_overlay_video, render_grid_preview_image
from animation_utils.io import extract_frame, read_annotation
from animation_utils.tracking import track_plane_in_video, track_plane_on_frames
from animation_utils.types import Annotation


def _make_plane_texture(width: int = 800, height: int = 600) -> np.ndarray:
    img = np.full((height, width, 3), 220, dtype=np.uint8)
    rng = np.random.default_rng(123)
    for _ in range(1200):
        x = int(rng.integers(0, width))
        y = int(rng.integers(0, height))
        color = int(rng.integers(20, 120))
        cv2.circle(img, (x, y), 1, (color, color, color), -1)
    for x in range(0, width, 40):
        cv2.line(img, (x, 0), (x, height - 1), (180, 180, 180), 1)
    for y in range(0, height, 40):
        cv2.line(img, (0, y), (width - 1, y), (180, 180, 180), 1)
    return img


def _warp_frames(num_frames: int = 24) -> tuple[list[np.ndarray], list[np.ndarray], np.ndarray]:
    frame_w, frame_h = 640, 480
    plane = _make_plane_texture()
    ph, pw = plane.shape[:2]
    src = np.array([[0, 0], [pw - 1, 0], [pw - 1, ph - 1], [0, ph - 1]], dtype=np.float32)
    frames: list[np.ndarray] = []
    homographies: list[np.ndarray] = []
    first_quad = None
    for i in range(num_frames):
        t = i / max(1, num_frames - 1)
        quad = np.array(
            [
                [120 + 40 * t, 140 + 20 * t],
                [500 - 80 * t, 110 + 35 * t],
                [570 - 30 * t, 390 - 10 * t],
                [80 + 60 * t, 410 - 20 * t],
            ],
            dtype=np.float32,
        )
        if first_quad is None:
            first_quad = quad.copy()
        h = cv2.getPerspectiveTransform(np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=np.float32), quad)
        homographies.append(h)
        h_plane_to_frame = cv2.getPerspectiveTransform(src, quad)
        frame = np.full((frame_h, frame_w, 3), 30, dtype=np.uint8)
        warped = cv2.warpPerspective(plane, h_plane_to_frame, (frame_w, frame_h))
        mask = cv2.warpPerspective(np.full((ph, pw), 255, dtype=np.uint8), h_plane_to_frame, (frame_w, frame_h))
        frame[mask > 0] = warped[mask > 0]
        frames.append(frame)
    assert first_quad is not None
    return frames, homographies, first_quad


def test_track_plane_on_synthetic_frames() -> None:
    frames, true_h, first_quad = _warp_frames()
    ann = Annotation(plane_corners_px=first_quad.astype(np.float32), surface_polygon_px=None)
    result = track_plane_on_frames(frames, ann)
    assert len(result["frames"]) == len(frames)

    sample_plane = np.array([[0.2, 0.2], [0.5, 0.5], [0.8, 0.8], [0.2, 0.8]], dtype=np.float32)
    errors: list[float] = []
    for i, record in enumerate(result["frames"]):
        est_h = np.asarray(record["homography_plane_to_image"], dtype=np.float32)
        gt_h = true_h[i]
        est_pts = cv2.perspectiveTransform(sample_plane.reshape(-1, 1, 2), est_h).reshape(-1, 2)
        gt_pts = cv2.perspectiveTransform(sample_plane.reshape(-1, 1, 2), gt_h).reshape(-1, 2)
        err = np.linalg.norm(est_pts - gt_pts, axis=1).mean()
        errors.append(float(err))
    assert np.median(errors) < 6.0


def test_track_plane_with_mid_reference_frame() -> None:
    frames, true_h, _ = _warp_frames(num_frames=24)
    ref_idx = 12
    # true_h already maps plane to image; derive annotation corners from reference homography.
    plane_corners = cv2.perspectiveTransform(
        np.array([[[0.0, 0.0]], [[1.0, 0.0]], [[1.0, 1.0]], [[0.0, 1.0]]], dtype=np.float32),
        true_h[ref_idx],
    ).reshape(-1, 2)
    ann = Annotation(plane_corners_px=plane_corners, surface_polygon_px=None)
    result = track_plane_on_frames(frames, ann, reference_frame_index=ref_idx)
    assert result["metadata"]["reference_frame_index"] == ref_idx
    assert len(result["frames"]) == len(frames)
    assert result["frames"][ref_idx]["confidence"]["status"] == "reference_frame"

    sample_plane = np.array([[0.2, 0.2], [0.5, 0.5], [0.8, 0.8], [0.2, 0.8]], dtype=np.float32)
    errors: list[float] = []
    for i, record in enumerate(result["frames"]):
        est_h = np.asarray(record["homography_plane_to_image"], dtype=np.float32)
        gt_h = true_h[i]
        est_pts = cv2.perspectiveTransform(sample_plane.reshape(-1, 1, 2), est_h).reshape(-1, 2)
        gt_pts = cv2.perspectiveTransform(sample_plane.reshape(-1, 1, 2), gt_h).reshape(-1, 2)
        errors.append(float(np.linalg.norm(est_pts - gt_pts, axis=1).mean()))
    assert np.median(errors) < 8.0


def test_end_to_end_video_tracking_and_render(tmp_path: Path) -> None:
    frames, _, first_quad = _warp_frames(num_frames=16)
    video_path = tmp_path / "synthetic.mp4"
    out_json = tmp_path / "tracking.json"
    out_grid = tmp_path / "grid.mp4"
    frame0 = tmp_path / "frame0.png"
    ann_path = tmp_path / "annotation.json"

    writer = cv2.VideoWriter(str(video_path), cv2.VideoWriter_fourcc(*"mp4v"), 20.0, (640, 480))
    assert writer.isOpened()
    for frame in frames:
        writer.write(frame)
    writer.release()

    extract_frame(video_path, frame0, frame_index=0)
    assert frame0.exists()

    ann_path.write_text(
        json.dumps({"plane_corners_px": first_quad.tolist(), "surface_polygon_px": first_quad.tolist()}),
        encoding="utf-8",
    )
    ann = read_annotation(ann_path)
    result = track_plane_in_video(video_path, ann, out_json)
    assert out_json.exists()
    assert result["metadata"]["frame_count"] == len(frames)
    assert len(result["metadata"]["unreliable_frames"]) < len(frames) // 2

    render_grid_overlay_video(video_path, out_json, out_grid)
    assert out_grid.exists()
    assert out_grid.stat().st_size > 0

    preview_path = tmp_path / "preview.png"
    render_grid_preview_image(video_path, ann, preview_path, frame_index=8)
    assert preview_path.exists()
    assert preview_path.stat().st_size > 0
