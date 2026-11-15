from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .io import iter_video_frames, read_frame, read_tracking_result
from .types import Annotation


def _draw_grid(
    frame: np.ndarray,
    homography: np.ndarray,
    extent: tuple[float, float, float, float],
    spacing: float,
    reliable: bool,
) -> np.ndarray:
    rendered = frame.copy()
    frame_h, frame_w = frame.shape[:2]
    frame_diag = float(np.hypot(frame_w, frame_h))
    x_min, x_max, y_min, y_max = extent
    line_color = (0, 220, 255) if reliable else (0, 0, 255)
    marker_color = (255, 255, 255) if reliable else (0, 100, 255)
    thickness = 2 if reliable else 3

    def project_many(plane_pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        pts_h = np.hstack([plane_pts.astype(np.float64), np.ones((plane_pts.shape[0], 1), dtype=np.float64)])
        mapped = pts_h @ homography.astype(np.float64).T
        w = mapped[:, 2]
        valid = w > 1e-6
        safe_w = np.where(valid, w, 1.0)
        xy = mapped[:, :2] / safe_w[:, None]
        finite = np.isfinite(xy).all(axis=1)
        bounded = (np.abs(xy[:, 0]) < 1e6) & (np.abs(xy[:, 1]) < 1e6)
        valid = valid & finite & bounded
        return xy.astype(np.float32), valid

    def draw_parametric_polyline(plane_line_pts: np.ndarray) -> None:
        img_pts, valid = project_many(plane_line_pts)
        for i in range(len(plane_line_pts) - 1):
            if not (valid[i] and valid[i + 1]):
                continue
            p0f = img_pts[i]
            p1f = img_pts[i + 1]
            if float(np.linalg.norm(p1f - p0f)) > frame_diag * 1.5:
                continue
            p0 = (int(round(float(p0f[0]))), int(round(float(p0f[1]))))
            p1 = (int(round(float(p1f[0]))), int(round(float(p1f[1]))))
            ok, c0, c1 = cv2.clipLine((0, 0, frame_w, frame_h), p0, p1)
            if ok:
                cv2.line(rendered, c0, c1, line_color, thickness, cv2.LINE_AA)

    x_vals = np.arange(x_min, x_max + 1e-6, spacing, dtype=np.float32)
    y_vals = np.arange(y_min, y_max + 1e-6, spacing, dtype=np.float32)
    line_samples = max(80, int(round((max(abs(x_max - x_min), abs(y_max - y_min)) / max(spacing, 1e-6)) * 8)))

    for x in x_vals:
        ys = np.linspace(y_min, y_max, num=line_samples, dtype=np.float32)
        xs = np.full_like(ys, float(x))
        plane_line = np.column_stack([xs, ys])
        draw_parametric_polyline(plane_line)

    for y in y_vals:
        xs = np.linspace(x_min, x_max, num=line_samples, dtype=np.float32)
        ys = np.full_like(xs, float(y))
        plane_line = np.column_stack([xs, ys])
        draw_parametric_polyline(plane_line)

    label_step = max(1, int(round(1.0 / spacing)))
    marker_plane_points: list[tuple[str, float, float, tuple[int, int, int]]] = [
        ("J1", 0.20, 0.70, (255, 80, 80)),
        ("J2", 0.78, 0.45, (80, 220, 80)),
        ("J3", 0.48, -0.80, (80, 180, 255)),
        ("J4", 0.35, -2.20, (220, 120, 255)),
    ]

    for ix, x in enumerate(x_vals):
        for iy, y in enumerate(y_vals):
            img_pt, valid = project_many(np.array([[float(x), float(y)]], dtype=np.float32))
            if not valid[0]:
                continue
            p = (int(round(float(img_pt[0, 0]))), int(round(float(img_pt[0, 1]))))
            if p[0] < 0 or p[0] >= frame_w or p[1] < 0 or p[1] >= frame_h:
                continue
            cv2.circle(rendered, p, 3, marker_color, -1, cv2.LINE_AA)
            if ix % label_step == 0 and iy % label_step == 0:
                cv2.putText(
                    rendered,
                    f"{ix},{iy}",
                    (p[0] + 3, p[1] - 3),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.35,
                    marker_color,
                    1,
                    cv2.LINE_AA,
                )

    marker_pts = np.array([[m[1], m[2]] for m in marker_plane_points], dtype=np.float32)
    marker_img, marker_valid = project_many(marker_pts)
    for i, (label, _, _, color) in enumerate(marker_plane_points):
        if not marker_valid[i]:
            continue
        p = (int(round(float(marker_img[i, 0]))), int(round(float(marker_img[i, 1]))))
        if p[0] < 0 or p[0] >= frame_w or p[1] < 0 or p[1] >= frame_h:
            continue
        cv2.circle(rendered, p, 11, color, -1, cv2.LINE_AA)
        cv2.circle(rendered, p, 14, (0, 0, 0), 2, cv2.LINE_AA)
        cv2.putText(
            rendered,
            label,
            (p[0] + 12, p[1] - 12),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.65,
            color,
            2,
            cv2.LINE_AA,
        )

    return rendered


def render_grid_preview_image(
    input_video: Path,
    annotation: Annotation,
    output_image: Path,
    frame_index: int = 0,
    grid_extent: tuple[float, float, float, float] = (0.0, 1.0, -6.0, 2.0),
    grid_spacing: float = 0.25,
) -> Path:
    frame = read_frame(input_video, frame_index=frame_index)
    plane_rect = np.asarray([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], dtype=np.float32)
    homography = cv2.getPerspectiveTransform(plane_rect, annotation.plane_corners_px.astype(np.float32))
    rendered = _draw_grid(
        frame=frame,
        homography=homography,
        extent=grid_extent,
        spacing=grid_spacing,
        reliable=True,
    )
    output_image.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(output_image), rendered):
        raise ValueError(f"failed to write grid preview image: {output_image}")
    return output_image


def render_grid_overlay_video(
    input_video: Path,
    tracking_json: Path,
    output_video: Path,
    grid_extent: tuple[float, float, float, float] = (0.0, 1.0, -6.0, 2.0),
    grid_spacing: float = 0.25,
) -> Path:
    tracking = read_tracking_result(tracking_json)
    video_meta, frames = iter_video_frames(input_video)
    records = tracking.get("frames", [])
    if len(records) != len(frames):
        raise ValueError("tracking frame count does not match video frame count")

    output_video.parent.mkdir(parents=True, exist_ok=True)
    fps = video_meta["fps"] if video_meta["fps"] > 0 else 30.0
    width = int(video_meta["width"])
    height = int(video_meta["height"])
    writer = cv2.VideoWriter(
        str(output_video),
        cv2.VideoWriter_fourcc(*"mp4v"),
        fps,
        (width, height),
    )
    if not writer.isOpened():
        raise ValueError(f"failed to open output video writer: {output_video}")

    for i, frame in enumerate(frames):
        rec = records[i]
        h = np.asarray(rec["homography_plane_to_image"], dtype=np.float32)
        confidence = rec.get("confidence", {})
        reliable = bool(confidence.get("reliable", False))
        status = str(confidence.get("status", "unknown"))

        rendered = _draw_grid(
            frame=frame,
            homography=h,
            extent=grid_extent,
            spacing=grid_spacing,
            reliable=reliable,
        )
        label = f"frame={i} status={status}"
        cv2.putText(
            rendered,
            label,
            (20, 30),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (0, 255, 0) if reliable else (0, 0, 255),
            2,
            cv2.LINE_AA,
        )
        if not reliable:
            cv2.putText(
                rendered,
                "UNRELIABLE",
                (20, 65),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.9,
                (0, 0, 255),
                3,
                cv2.LINE_AA,
            )
        writer.write(rendered)

    writer.release()
    return output_video
