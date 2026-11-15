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
    x_min, x_max, y_min, y_max = extent
    line_color = (0, 220, 255) if reliable else (0, 0, 255)
    marker_color = (50, 255, 50) if reliable else (0, 100, 255)
    thickness = 2 if reliable else 3

    def project(pt: tuple[float, float]) -> tuple[int, int]:
        src = np.array([[pt]], dtype=np.float32)
        dst = cv2.perspectiveTransform(src, homography)[0, 0]
        return int(round(dst[0])), int(round(dst[1]))

    x_vals = np.arange(x_min, x_max + 1e-6, spacing, dtype=np.float32)
    y_vals = np.arange(y_min, y_max + 1e-6, spacing, dtype=np.float32)

    for x in x_vals:
        p0 = project((float(x), float(y_min)))
        p1 = project((float(x), float(y_max)))
        cv2.line(rendered, p0, p1, line_color, thickness, cv2.LINE_AA)
    for y in y_vals:
        p0 = project((float(x_min), float(y)))
        p1 = project((float(x_max), float(y)))
        cv2.line(rendered, p0, p1, line_color, thickness, cv2.LINE_AA)

    label_step = max(1, int(round(1.0 / spacing)))
    for ix, x in enumerate(x_vals):
        for iy, y in enumerate(y_vals):
            p = project((float(x), float(y)))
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

    return rendered


def render_grid_preview_image(
    input_video: Path,
    annotation: Annotation,
    output_image: Path,
    frame_index: int = 0,
    grid_extent: tuple[float, float, float, float] = (-1.0, 3.0, -1.0, 3.0),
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
    grid_extent: tuple[float, float, float, float] = (-1.0, 3.0, -1.0, 3.0),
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
