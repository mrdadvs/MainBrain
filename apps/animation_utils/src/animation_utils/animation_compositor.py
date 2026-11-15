"""Generic transparent animation compositor for plane-tracked surfaces."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import subprocess
from typing import Any
from typing import Callable

import cv2
import numpy as np

from .io import read_tracking_result


@dataclass
class AnimationParams:
    """Configuration for plane-space animation placement."""

    plane_x: float
    """Left edge of animation region in plane coordinates (meters)."""

    plane_y: float
    """Bottom edge of animation region in plane coordinates (meters)."""

    plane_width: float
    """Width of animation region in plane coordinates (meters)."""

    plane_height: float
    """Height of animation region in plane coordinates (meters)."""

    duration_seconds: float
    """Total animation duration (seconds)."""

    render_width: int
    """Animation canvas width (pixels)."""

    render_height: int
    """Animation canvas height (pixels)."""


def _safe_project_points(plane_points: np.ndarray, homography: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    pts_h = np.hstack([plane_points.astype(np.float64), np.ones((plane_points.shape[0], 1), dtype=np.float64)])
    mapped = pts_h @ homography.astype(np.float64).T
    w = mapped[:, 2]
    valid_w = w > 1e-6
    safe_w = np.where(valid_w, w, 1.0)
    xy = mapped[:, :2] / safe_w[:, None]
    finite = np.isfinite(xy).all(axis=1)
    bounded = (np.abs(xy[:, 0]) < 1e6) & (np.abs(xy[:, 1]) < 1e6)
    valid = valid_w & finite & bounded
    return xy.astype(np.float32), valid


def _project_plane_image(
    plane_image: np.ndarray,
    plane_bounds: tuple[float, float, float, float],
    homography: np.ndarray,
    frame_width: int,
    frame_height: int,
) -> np.ndarray:
    """Project a plane-space RGBA image onto an image frame using homography."""
    if plane_image.size == 0 or plane_image.shape[2] != 4:
        return np.zeros((frame_height, frame_width, 4), dtype=np.uint8)

    x_min, y_min, x_max, y_max = plane_bounds
    plane_h, plane_w = plane_image.shape[:2]

    plane_corners = np.array(
        [[x_min, y_min], [x_max, y_min], [x_max, y_max], [x_min, y_max]], dtype=np.float32
    )
    img_corners, valid = _safe_project_points(plane_corners, homography)

    if not valid.all():
        return np.zeros((frame_height, frame_width, 4), dtype=np.uint8)

    area = abs(float(cv2.contourArea(img_corners)))
    if area < 1.0:
        return np.zeros((frame_height, frame_width, 4), dtype=np.uint8)

    frame_diag = float(np.hypot(frame_width, frame_height))
    edge_lengths = np.linalg.norm(np.roll(img_corners, -1, axis=0) - img_corners, axis=1)
    if np.any(edge_lengths > frame_diag * 3.0):
        return np.zeros((frame_height, frame_width, 4), dtype=np.uint8)

    src_pts = np.array(
        [[0.0, 0.0], [float(plane_w - 1), 0.0], [float(plane_w - 1), float(plane_h - 1)], [0.0, float(plane_h - 1)]],
        dtype=np.float32,
    )
    H = cv2.getPerspectiveTransform(src_pts, img_corners.astype(np.float32))

    warped = cv2.warpPerspective(
        plane_image,
        H,
        (frame_width, frame_height),
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0, 0),
    )

    return warped


def composite_animation_onto_frame(
    video_frame: np.ndarray,
    animation_rgba: np.ndarray,
    params: AnimationParams,
    homography: np.ndarray,
) -> np.ndarray:
    """Composite an animation frame onto a video frame.

    Args:
        video_frame: BGR video frame (numpy array)
        animation_rgba: RGBA animation frame (numpy array)
        params: Animation placement and sizing parameters
        homography: 3x3 homography matrix (plane to image coordinates)

    Returns:
        Composited BGR frame with animation overlaid
    """
    frame_height, frame_width = video_frame.shape[:2]
    plane_bounds = (
        params.plane_x,
        params.plane_y,
        params.plane_x + params.plane_width,
        params.plane_y + params.plane_height,
    )

    # Project animation to image space
    projected_rgba = _project_plane_image(
        animation_rgba, plane_bounds, homography, frame_width, frame_height
    )

    if projected_rgba.size == 0 or projected_rgba.shape[:2] != (frame_height, frame_width):
        return video_frame.copy()

    # Convert projected RGBA (R,G,B,A) to BGR for blending with OpenCV BGR frames.
    animation_bgr = projected_rgba[:, :, :3][:, :, ::-1].astype(np.float32)
    alpha = projected_rgba[:, :, 3:4].astype(np.float32) / 255.0
    video_bgr = video_frame.astype(np.float32)

    blended = animation_bgr * alpha + video_bgr * (1.0 - alpha)
    return np.clip(blended, 0, 255).astype(np.uint8)


class AnimationCompositor:
    """Renders an animation module onto tracked plane footage."""

    def __init__(
        self,
        render_frame_fn: Callable[[float, int, int], np.ndarray],
        params: AnimationParams,
        tracking_data: dict[str, Any],
    ):
        """Initialize the compositor."""
        self.render_frame_fn = render_frame_fn
        self.params = params
        self.tracking_data = tracking_data
        self.metadata = tracking_data.get("metadata", {})
        self.frame_records = tracking_data.get("frames", [])
        if not self.frame_records:
            raise ValueError("tracking_data must contain non-empty 'frames'")
        self.tracking_width = int(self.metadata.get("frame_width", 0))
        self.tracking_height = int(self.metadata.get("frame_height", 0))

    def _render_time(self, frame_idx: int, fps: float) -> float:
        t = frame_idx / fps
        return min(t, self.params.duration_seconds)

    def _scaled_homography(self, homography: np.ndarray, output_width: int, output_height: int) -> np.ndarray:
        if self.tracking_width <= 0 or self.tracking_height <= 0:
            return homography
        sx = float(output_width) / float(self.tracking_width)
        sy = float(output_height) / float(self.tracking_height)
        if abs(sx - 1.0) < 1e-9 and abs(sy - 1.0) < 1e-9:
            return homography
        scale = np.array([[sx, 0.0, 0.0], [0.0, sy, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32)
        return scale @ homography

    def render_projected_rgba_frame(self, frame_idx: int, output_width: int, output_height: int) -> np.ndarray:
        if frame_idx < 0 or frame_idx >= len(self.frame_records):
            raise ValueError(f"frame_idx out of range: {frame_idx}")
        fps = float(self.metadata.get("fps", 30.0))
        time_sec = self._render_time(frame_idx, fps)
        animation_rgba = self.render_frame_fn(time_sec, self.params.render_width, self.params.render_height)
        raw_h = np.asarray(self.frame_records[frame_idx]["homography_plane_to_image"], dtype=np.float32)
        homography = self._scaled_homography(raw_h, output_width, output_height)
        plane_bounds = (
            self.params.plane_x,
            self.params.plane_y,
            self.params.plane_x + self.params.plane_width,
            self.params.plane_y + self.params.plane_height,
        )
        return _project_plane_image(animation_rgba, plane_bounds, homography, output_width, output_height)

    def render_composite_video(
        self,
        input_video: Path,
        output_video: Path,
        scale: float = 1.0,
        output_size: tuple[int, int] | None = None,
    ) -> Path:
        cap = cv2.VideoCapture(str(input_video))
        if not cap.isOpened():
            raise ValueError(f"failed to open video: {input_video}")
        fps = float(cap.get(cv2.CAP_PROP_FPS))
        if fps <= 0:
            fps = float(self.metadata.get("fps", 30.0))
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if output_size is not None:
            out_width, out_height = output_size
        else:
            out_width = max(1, int(round(width * scale)))
            out_height = max(1, int(round(height * scale)))

        output_video.parent.mkdir(parents=True, exist_ok=True)
        writer = cv2.VideoWriter(
            str(output_video),
            cv2.VideoWriter_fourcc(*"mp4v"),
            fps,
            (out_width, out_height),
        )
        if not writer.isOpened():
            cap.release()
            raise ValueError(f"failed to open output video writer: {output_video}")

        frame_idx = 0
        while True:
            ok, video_frame = cap.read()
            if not ok or video_frame is None or frame_idx >= len(self.frame_records):
                break

            time_sec = self._render_time(frame_idx, fps)
            animation_rgba = self.render_frame_fn(
                time_sec, self.params.render_width, self.params.render_height
            )
            rec = self.frame_records[frame_idx]
            raw_h = np.asarray(rec["homography_plane_to_image"], dtype=np.float32)
            homography = self._scaled_homography(raw_h, width, height)
            composited = composite_animation_onto_frame(
                video_frame, animation_rgba, self.params, homography
            )
            if scale != 1.0:
                composited = cv2.resize(composited, (out_width, out_height))
            writer.write(composited)
            frame_idx += 1

        cap.release()
        writer.release()
        return output_video

    def render_transparent_png_sequence(
        self,
        output_dir: Path,
        scale: float = 1.0,
        output_size: tuple[int, int] | None = None,
    ) -> Path:
        fps = self.metadata.get("fps", 30.0)
        frame_count = self.metadata.get("frame_count", len(self.frame_records))
        if output_size is not None:
            out_width, out_height = output_size
        else:
            out_width = max(1, int(round(self.metadata.get("frame_width", 1280) * scale)))
            out_height = max(1, int(round(self.metadata.get("frame_height", 720) * scale)))
        output_dir.mkdir(parents=True, exist_ok=True)

        for frame_idx in range(min(frame_count, len(self.frame_records))):
            time_sec = self._render_time(frame_idx, fps)
            animation_rgba = self.render_frame_fn(
                time_sec, self.params.render_width, self.params.render_height
            )
            rec = self.frame_records[frame_idx]
            raw_h = np.asarray(rec["homography_plane_to_image"], dtype=np.float32)
            homography = self._scaled_homography(raw_h, out_width, out_height)
            plane_bounds = (
                self.params.plane_x,
                self.params.plane_y,
                self.params.plane_x + self.params.plane_width,
                self.params.plane_y + self.params.plane_height,
            )
            projected = _project_plane_image(animation_rgba, plane_bounds, homography, out_width, out_height)
            output_path = output_dir / f"frame_{frame_idx:06d}.png"
            bgra = cv2.cvtColor(projected, cv2.COLOR_RGBA2BGRA)
            if not cv2.imwrite(str(output_path), bgra):
                raise ValueError(f"failed to write PNG frame: {output_path}")

        return output_dir

    def render_transparent_overlay_video(
        self,
        output_video: Path,
        png_sequence_dir: Path,
        codec: str = "prores_4444",
    ) -> Path:
        if codec != "prores_4444":
            raise ValueError("only 'prores_4444' is supported for transparent overlay export")
        fps = float(self.metadata.get("fps", 30.0))
        first = png_sequence_dir / "frame_%06d.png"
        output_video.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            "ffmpeg",
            "-y",
            "-framerate",
            f"{fps:.8f}",
            "-i",
            str(first),
            "-c:v",
            "prores_ks",
            "-profile:v",
            "4444",
            "-pix_fmt",
            "yuva444p10le",
            str(output_video),
        ]
        proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
        if proc.returncode != 0:
            raise ValueError(f"ffmpeg failed to encode transparent overlay: {proc.stderr}")
        return output_video

    @staticmethod
    def verify_video_alpha(video_path: Path) -> bool:
        cmd = [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=pix_fmt",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ]
        proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
        if proc.returncode != 0:
            raise ValueError(f"ffprobe failed: {proc.stderr}")
        pix_fmt = proc.stdout.strip()
        return "a" in pix_fmt

    def render_topdown_preview(
        self,
        output_image: Path,
        frame_time_sec: float = 0.0,
        background: str = "transparent",
    ) -> Path:
        """Render a top-down preview of the animation."""
        animation_rgba = self.render_frame_fn(
            frame_time_sec, self.params.render_width, self.params.render_height
        )

        if background == "checkerboard":
            checker = np.zeros(
                (self.params.render_height, self.params.render_width, 3), dtype=np.uint8
            )
            sq_size = 16
            for y in range(0, self.params.render_height, sq_size):
                for x in range(0, self.params.render_width, sq_size):
                    if ((x // sq_size) + (y // sq_size)) % 2 == 0:
                        checker[y : y + sq_size, x : x + sq_size] = 200
                    else:
                        checker[y : y + sq_size, x : x + sq_size] = 100
            bgra = cv2.cvtColor(animation_rgba, cv2.COLOR_RGBA2BGRA)
            alpha = bgra[:, :, 3:4].astype(np.float32) / 255.0
            blended = (
                bgra[:, :, :3].astype(np.float32) * alpha
                + checker.astype(np.float32) * (1.0 - alpha)
            )
            result = np.clip(blended, 0, 255).astype(np.uint8)
        else:
            result = cv2.cvtColor(animation_rgba, cv2.COLOR_RGBA2BGRA)

        output_image.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(output_image), result):
            raise ValueError(f"failed to write preview image: {output_image}")

        return output_image


def load_tracking_json(path: Path) -> dict[str, Any]:
    return read_tracking_result(path)
