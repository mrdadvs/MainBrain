"""Generic transparent animation compositor for plane-tracked surfaces.

This module provides a reusable rendering pipeline that:
- Takes per-frame homographies from plane tracking
- Accepts independently-written animation modules (render_frame interface)
- Projects animated frames onto the tracked surface
- Preserves transparency and correct perspective
- Supports configurable resolution and animation bounds
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .io import iter_video_frames, write_json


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


def _project_plane_image(
    plane_image: np.ndarray,
    plane_bounds: tuple[float, float, float, float],
    homography: np.ndarray,
    frame_width: int,
    frame_height: int,
) -> np.ndarray:
    """Project a plane-space RGBA image onto a video frame using homography.

    Args:
        plane_image: RGBA image in plane coordinates
        plane_bounds: (x_min, y_min, x_max, y_max) in plane coordinates
        homography: 3x3 perspective transform matrix (plane to image)
        frame_width: output frame width
        frame_height: output frame height

    Returns:
        RGBA image (same size as frame) with projected animation
    """
    if plane_image.size == 0 or plane_image.shape[2] != 4:
        return np.zeros((frame_height, frame_width, 4), dtype=np.uint8)

    x_min, y_min, x_max, y_max = plane_bounds
    plane_h, plane_w = plane_image.shape[:2]

    # Map plane corners to image coordinates
    plane_corners = np.array(
        [[x_min, y_min], [x_max, y_min], [x_max, y_max], [x_min, y_max]], dtype=np.float32
    )
    pts_h = np.hstack(
        [plane_corners, np.ones((plane_corners.shape[0], 1), dtype=np.float32)]
    )
    projected = pts_h @ homography.astype(np.float64).T
    w = projected[:, 2]
    valid = w > 1e-6
    safe_w = np.where(valid, w, 1.0)
    img_corners = projected[:, :2] / safe_w[:, None]

    if not valid.all():
        return np.zeros((frame_height, frame_width, 4), dtype=np.uint8)

    # Compute perspective transform from plane to image
    src_pts = np.array(
        [[0.0, 0.0], [plane_w, 0.0], [plane_w, plane_h], [0.0, plane_h]], dtype=np.float32
    )
    dst_pts = img_corners.astype(np.float32)

    H = cv2.getPerspectiveTransform(src_pts, dst_pts)

    # Warp the plane image with alpha channel preservation
    warped = cv2.warpPerspective(
        plane_image,
        H,
        (frame_width, frame_height),
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0, 0),
    )

    # Clip to frame boundaries
    if warped.shape[:2] != (frame_height, frame_width):
        warped = cv2.resize(warped, (frame_width, frame_height))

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

    # Alpha blend the animation onto the video frame
    alpha = projected_rgba[:, :, 3:4].astype(np.float32) / 255.0
    animation_rgb = projected_rgba[:, :, :3].astype(np.float32)
    video_rgb = video_frame.astype(np.float32)

    blended = (
        animation_rgb * alpha + video_rgb * (1.0 - alpha)
    )
    return np.clip(blended, 0, 255).astype(np.uint8)


class AnimationCompositor:
    """Renders an animation module onto tracked plane footage."""

    def __init__(
        self,
        render_frame_fn: Callable[[float, int, int], np.ndarray],
        params: AnimationParams,
        tracking_data: dict,
    ):
        """Initialize the compositor.

        Args:
            render_frame_fn: Function(time_seconds, width, height) -> RGBA image
            params: Animation parameters
            tracking_data: Tracking result dict with 'frames' and 'metadata'
        """
        self.render_frame_fn = render_frame_fn
        self.params = params
        self.tracking_data = tracking_data
        self.metadata = tracking_data.get("metadata", {})
        self.frame_records = tracking_data.get("frames", [])

    def render_composite_video(
        self,
        input_video: Path,
        output_video: Path,
        scale: float = 1.0,
    ) -> Path:
        """Render full composite video with animation.

        Args:
            input_video: Path to source video
            output_video: Path to output composited video
            scale: Resolution scale factor (1.0 = full, 0.5 = half, etc.)

        Returns:
            Path to output video
        """
        video_meta, frames = iter_video_frames(input_video)
        fps = video_meta["fps"] if video_meta["fps"] > 0 else 30.0

        out_width = int(video_meta["width"] * scale)
        out_height = int(video_meta["height"] * scale)

        output_video.parent.mkdir(parents=True, exist_ok=True)
        writer = cv2.VideoWriter(
            str(output_video),
            cv2.VideoWriter_fourcc(*"mp4v"),
            fps,
            (out_width, out_height),
        )
        if not writer.isOpened():
            raise ValueError(f"failed to open output video writer: {output_video}")

        for frame_idx, video_frame in enumerate(frames):
            if frame_idx >= len(self.frame_records):
                break

            # Compute time in animation
            time_sec = frame_idx / fps
            if time_sec > self.params.duration_seconds:
                time_sec = self.params.duration_seconds

            # Generate animation frame
            animation_rgba = self.render_frame_fn(
                time_sec, self.params.render_width, self.params.render_height
            )

            # Get homography for this frame
            rec = self.frame_records[frame_idx]
            homography = np.asarray(rec["homography_plane_to_image"], dtype=np.float32)

            # Composite onto video frame (returns BGR)
            composited = composite_animation_onto_frame(
                video_frame, animation_rgba, self.params, homography
            )

            # Scale if needed
            if scale != 1.0:
                composited = cv2.resize(composited, (out_width, out_height))

            # Ensure BGR format for video writer
            if len(composited.shape) == 3 and composited.shape[2] == 4:
                composited = cv2.cvtColor(composited, cv2.COLOR_RGBA2BGR)

            writer.write(composited)

        writer.release()
        return output_video

    def render_transparent_overlay_video(
        self,
        output_video: Path,
        scale: float = 1.0,
        codec: str = "png",
    ) -> Path:
        """Render transparent animation overlay suitable for external compositing.

        Args:
            output_video: Path to output video
            scale: Resolution scale factor
            codec: Video codec ('mp4v', 'prores', 'png', etc.)

        Returns:
            Path to output video
        """
        fps = self.metadata.get("fps", 30.0)
        frame_count = self.metadata.get("frame_count", len(self.frame_records))

        out_width = int(self.metadata.get("frame_width", 1280) * scale)
        out_height = int(self.metadata.get("frame_height", 720) * scale)

        output_video.parent.mkdir(parents=True, exist_ok=True)

        # Try ProRes 4444 for alpha support if available
        if codec == "prores":
            fourcc = cv2.VideoWriter_fourcc(*"ap4h")
        elif codec == "mp4v":
            fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        else:
            # Fallback to mp4v for alpha (limited support)
            fourcc = cv2.VideoWriter_fourcc(*"mp4v")

        writer = cv2.VideoWriter(
            str(output_video),
            fourcc,
            fps,
            (out_width, out_height),
        )

        if not writer.isOpened():
            raise ValueError(f"failed to open output writer for transparent overlay: {output_video}")

        for frame_idx in range(min(frame_count, len(self.frame_records))):
            time_sec = frame_idx / fps
            if time_sec > self.params.duration_seconds:
                time_sec = self.params.duration_seconds

            # Generate animation frame
            animation_rgba = self.render_frame_fn(
                time_sec, self.params.render_width, self.params.render_height
            )

            # Get homography
            rec = self.frame_records[frame_idx]
            homography = np.asarray(rec["homography_plane_to_image"], dtype=np.float32)

            # Project to image space (preserve transparency, no background)
            plane_bounds = (
                self.params.plane_x,
                self.params.plane_y,
                self.params.plane_x + self.params.plane_width,
                self.params.plane_y + self.params.plane_height,
            )

            projected = _project_plane_image(
                animation_rgba, plane_bounds, homography, out_width, out_height
            )

            # Convert RGBA to BGR for video (opencv doesn't preserve alpha in video output)
            bgra = cv2.cvtColor(projected, cv2.COLOR_RGBA2BGRA)
            writer.write(bgra)

        writer.release()
        return output_video

    def render_transparent_png_sequence(
        self,
        output_dir: Path,
        scale: float = 1.0,
    ) -> Path:
        """Render transparent PNG sequence for reliable alpha export.

        Args:
            output_dir: Directory to save PNG frames
            scale: Resolution scale factor

        Returns:
            Path to output directory
        """
        fps = self.metadata.get("fps", 30.0)
        frame_count = self.metadata.get("frame_count", len(self.frame_records))

        out_width = int(self.metadata.get("frame_width", 1280) * scale)
        out_height = int(self.metadata.get("frame_height", 720) * scale)

        output_dir.mkdir(parents=True, exist_ok=True)

        for frame_idx in range(min(frame_count, len(self.frame_records))):
            time_sec = frame_idx / fps
            if time_sec > self.params.duration_seconds:
                time_sec = self.params.duration_seconds

            # Generate animation frame
            animation_rgba = self.render_frame_fn(
                time_sec, self.params.render_width, self.params.render_height
            )

            # Get homography
            rec = self.frame_records[frame_idx]
            homography = np.asarray(rec["homography_plane_to_image"], dtype=np.float32)

            # Project to image space
            plane_bounds = (
                self.params.plane_x,
                self.params.plane_y,
                self.params.plane_x + self.params.plane_width,
                self.params.plane_y + self.params.plane_height,
            )

            projected = _project_plane_image(
                animation_rgba, plane_bounds, homography, out_width, out_height
            )

            # Save as PNG (preserves alpha)
            output_path = output_dir / f"frame_{frame_idx:06d}.png"
            bgra = cv2.cvtColor(projected, cv2.COLOR_RGBA2BGRA)
            if not cv2.imwrite(str(output_path), bgra):
                raise ValueError(f"failed to write PNG frame: {output_path}")

        return output_dir

    def render_topdown_preview(
        self,
        output_image: Path,
        frame_time_sec: float = 0.0,
        background: str = "transparent",
    ) -> Path:
        """Render a top-down preview of the animation.

        Args:
            output_image: Path to output preview image
            frame_time_sec: Animation time to preview
            background: 'transparent' or 'checkerboard'

        Returns:
            Path to output image
        """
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
            # Convert RGBA to BGRA and blend with checkerboard
            bgra = cv2.cvtColor(animation_rgba, cv2.COLOR_RGBA2BGRA)
            alpha = bgra[:, :, 3:4].astype(np.float32) / 255.0
            blended = (
                bgra[:, :, :3].astype(np.float32) * alpha
                + checker.astype(np.float32) * (1.0 - alpha)
            )
            result = np.clip(blended, 0, 255).astype(np.uint8)
            result = cv2.cvtColor(result, cv2.COLOR_BGR2RGB)
        else:
            # Transparent: just return RGBA as RGB with alpha discarded or as BGRA PNG
            result = cv2.cvtColor(animation_rgba, cv2.COLOR_RGBA2BGRA)

        output_image.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(output_image), result):
            raise ValueError(f"failed to write preview image: {output_image}")

        return output_image
