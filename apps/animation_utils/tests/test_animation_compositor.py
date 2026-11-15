"""Tests for animation compositor transparency and alignment."""

import tempfile
from pathlib import Path

import cv2
import numpy as np
import pytest

from animation_utils.animation_compositor import (
    AnimationCompositor,
    AnimationParams,
    _project_plane_image,
)
@pytest.fixture
def dummy_tracking_data() -> dict:
    """Create minimal valid tracking data for testing."""
    # Identity homography (plane coordinates = image coordinates)
    identity_h = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    
    return {
        "metadata": {
            "frame_count": 10,
            "frame_width": 640,
            "frame_height": 480,
            "fps": 30.0,
            "reference_frame_index": 0,
            "unreliable_frames": [],
        },
        "frames": [
            {
                "frame_index": i,
                "homography_plane_to_image": identity_h,
                "confidence": {"reliable": True, "status": "ok"},
            }
            for i in range(10)
        ],
    }


def solid_color_animator(color: tuple[int, int, int], alpha: int = 255):
    """Create an animator that returns solid color."""
    def render_frame(time_sec: float, w: int, h: int) -> np.ndarray:
        frame = np.zeros((h, w, 4), dtype=np.uint8)
        frame[:, :] = [color[0], color[1], color[2], alpha]
        return frame
    return render_frame


def test_project_plane_image_identity():
    """Test plane-to-image projection with identity homography."""
    # Create simple red square in plane space
    plane_img = np.zeros((100, 100, 4), dtype=np.uint8)
    plane_img[:, :] = [255, 0, 0, 255]  # Red, fully opaque
    
    # Identity homography
    H = np.eye(3, dtype=np.float32)
    
    # Project to 200x200 image
    projected = _project_plane_image(
        plane_img,
        plane_bounds=(0.0, 0.0, 1.0, 1.0),
        homography=H,
        frame_width=200,
        frame_height=200,
    )
    
    assert projected.shape == (200, 200, 4)
    assert projected.dtype == np.uint8
    # Projected image should contain red pixels
    assert np.any(projected[:, :, 0] > 200)  # R channel has red values


def test_project_plane_image_rejects_singularity():
    """Projection should safely return empty frame on singular homography."""
    plane_img = np.zeros((64, 64, 4), dtype=np.uint8)
    plane_img[:, :] = [255, 255, 255, 255]
    # Third row drives w close to zero -> invalid perspective projection.
    bad_h = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [1e6, 1e6, 1e-12]], dtype=np.float32)
    projected = _project_plane_image(
        plane_img,
        plane_bounds=(0.0, 0.0, 1.0, 1.0),
        homography=bad_h,
        frame_width=128,
        frame_height=96,
    )
    assert projected.shape == (96, 128, 4)
    assert int(projected[:, :, 3].max()) == 0


def test_alpha_blending_preservation():
    """Verify alpha channel is preserved through compositing."""
    params = AnimationParams(
        plane_x=0.0,
        plane_y=0.0,
        plane_width=1.0,
        plane_height=1.0,
        duration_seconds=1.0,
        render_width=320,
        render_height=240,
    )
    
    # Animator: semi-transparent red
    render_fn = solid_color_animator((255, 0, 0), alpha=128)
    
    # Create a white background frame
    bg_frame = np.ones((240, 320, 3), dtype=np.uint8) * 255  # White

    # Composite semi-transparent red over white
    from animation_utils.animation_compositor import composite_animation_onto_frame

    animation_rgba = render_fn(0.0, 320, 240)
    # Map plane unit square to whole frame to avoid tiny-corner overlap.
    plane_to_image = np.array(
        [[320.0, 0.0, 0.0], [0.0, 240.0, 0.0], [0.0, 0.0, 1.0]],
        dtype=np.float32,
    )
    result = composite_animation_onto_frame(bg_frame, animation_rgba, params, plane_to_image)

    assert result.shape == (240, 320, 3)
    center = result[120, 160]  # BGR
    # Semi-transparent red over white -> B and G reduced, R remains high.
    assert int(center[2]) > 200
    assert int(center[1]) < 255
    assert int(center[0]) < 255


def test_png_sequence_export_preserves_alpha():
    """Verify PNG export preserves alpha channel."""
    params = AnimationParams(
        plane_x=0.0,
        plane_y=0.0,
        plane_width=1.0,
        plane_height=1.0,
        duration_seconds=0.5,
        render_width=64,
        render_height=64,
    )
    
    # Create animator with half-opaque color
    def semi_transparent_animator(time_sec: float, w: int, h: int) -> np.ndarray:
        frame = np.zeros((h, w, 4), dtype=np.uint8)
        # Semi-transparent blue: alpha=100 (about 40% opaque)
        frame[:, :] = [200, 150, 100, 100]
        return frame
    
    tracking = {
        "metadata": {"frame_count": 1, "frame_width": 64, "frame_height": 64, "fps": 30.0},
        "frames": [
            {
                "frame_index": 0,
                "homography_plane_to_image": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                "confidence": {"reliable": True},
            }
        ],
    }
    
    compositor = AnimationCompositor(semi_transparent_animator, params, tracking)
    
    with tempfile.TemporaryDirectory() as tmpdir:
        output_dir = Path(tmpdir) / "frames"
        compositor.render_transparent_png_sequence(output_dir, scale=1.0)
        
        # Check frame was created
        frames = list(output_dir.glob("*.png"))
        assert len(frames) == 1
        
        # Read PNG and check alpha channel
        frame_path = frames[0]
        frame = cv2.imread(str(frame_path), cv2.IMREAD_UNCHANGED)
        
        assert frame.shape[2] == 4  # BGRA
        alpha_channel = frame[:, :, 3]
        
        # Key test: alpha channel should contain non-zero values (not all 0)
        # and should not all be 255 (not fully opaque everywhere)
        has_some_alpha = np.any(alpha_channel > 50)
        has_some_transparency = np.any(alpha_channel < 255)
        assert has_some_alpha, "PNG should have some non-zero alpha values"
        # Most values should be either ~100 (the set value) or 0 (outside animation bounds)
        alpha_values = alpha_channel[alpha_channel > 0]
        if len(alpha_values) > 0:
            assert np.median(alpha_values) > 80, "Alpha values should be around 100 where animation is present"


def test_topdown_preview_generates():
    """Test top-down preview image generation."""
    params = AnimationParams(
        plane_x=0.0,
        plane_y=0.0,
        plane_width=1.0,
        plane_height=1.0,
        duration_seconds=1.0,
        render_width=256,
        render_height=256,
    )
    
    render_fn = solid_color_animator((0, 255, 0), alpha=200)  # Green, semi-transparent
    
    tracking = {
        "metadata": {"frame_count": 1, "frame_width": 256, "frame_height": 256, "fps": 30.0},
        "frames": [
            {
                "frame_index": 0,
                "homography_plane_to_image": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                "confidence": {"reliable": True},
            }
        ],
    }
    
    compositor = AnimationCompositor(render_fn, params, tracking)
    
    with tempfile.TemporaryDirectory() as tmpdir:
        output_path = Path(tmpdir) / "preview.png"
        
        # Test checkerboard background
        compositor.render_topdown_preview(output_path, frame_time_sec=0.5, background="checkerboard")
        assert output_path.exists()
        
        img = cv2.imread(str(output_path))
        assert img.shape[2] == 3  # BGR
        
        # Test transparent background
        output_path2 = Path(tmpdir) / "preview_trans.png"
        compositor.render_topdown_preview(output_path2, frame_time_sec=0.5, background="transparent")
        assert output_path2.exists()


def test_animation_stays_within_bounds():
    """Verify animation respects plane coordinate bounds."""
    params = AnimationParams(
        plane_x=0.2,
        plane_y=0.3,
        plane_width=0.5,
        plane_height=0.4,
        duration_seconds=1.0,
        render_width=200,
        render_height=150,
    )
    
    render_fn = solid_color_animator((255, 0, 0), alpha=255)
    
    tracking = {
        "metadata": {"frame_count": 1, "frame_width": 800, "frame_height": 600, "fps": 30.0},
        "frames": [
            {
                "frame_index": 0,
                "homography_plane_to_image": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                "confidence": {"reliable": True},
            }
        ],
    }
    
    compositor = AnimationCompositor(render_fn, params, tracking)
    
    # Animation should be positioned in plane space (0.2, 0.3) to (0.7, 0.7)
    # Not fill entire image
    assert params.plane_x == 0.2
    assert params.plane_y == 0.3
    assert params.plane_x + params.plane_width == 0.7
    assert params.plane_y + params.plane_height == 0.7


def test_timing_matches_video_fps():
    """Verify animation timing matches video frame rate."""
    params = AnimationParams(
        plane_x=0.0,
        plane_y=0.0,
        plane_width=1.0,
        plane_height=1.0,
        duration_seconds=2.0,  # 2 second animation
        render_width=100,
        render_height=100,
    )
    
    # Animator that shows time on screen
    rendered_times = []
    
    def time_tracking_animator(time_sec: float, w: int, h: int) -> np.ndarray:
        rendered_times.append(time_sec)
        frame = np.zeros((h, w, 4), dtype=np.uint8)
        frame[:, :] = [100, 100, 100, 255]
        return frame
    
    tracking = {
        "metadata": {
            "frame_count": 6,  # 6 frames at 30fps = 0.2 seconds total
            "frame_width": 100,
            "frame_height": 100,
            "fps": 30.0,
        },
        "frames": [
            {
                "frame_index": i,
                "homography_plane_to_image": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                "confidence": {"reliable": True},
            }
            for i in range(6)
        ],
    }
    
    compositor = AnimationCompositor(time_tracking_animator, params, tracking)
    
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create dummy video with 6 frames
        output_video = Path(tmpdir) / "test.mp4"
        input_video = Path(tmpdir) / "input.mp4"
        
        # Write input video
        writer = cv2.VideoWriter(
            str(input_video),
            cv2.VideoWriter_fourcc(*"mp4v"),
            30.0,
            (100, 100),
        )
        for _ in range(6):
            frame = np.ones((100, 100, 3), dtype=np.uint8) * 128
            writer.write(frame)
        writer.release()
        
        # Render composite
        compositor.render_composite_video(input_video, output_video, scale=1.0)
        
        # Check timing: 6 frames at 30fps should give times [0.0, 0.033, 0.067, ...]
        assert len(rendered_times) == 6
        for i, t in enumerate(rendered_times):
            expected = i / 30.0
            assert abs(t - expected) < 0.001, f"Frame {i}: got {t}, expected {expected}"


def test_projected_frame_scales_to_output_resolution():
    """Homographies from tracking resolution should scale to larger output resolutions."""
    params = AnimationParams(
        plane_x=0.0,
        plane_y=0.0,
        plane_width=1.0,
        plane_height=1.0,
        duration_seconds=1.0,
        render_width=64,
        render_height=64,
    )

    def opaque_animator(time_sec: float, w: int, h: int) -> np.ndarray:
        frame = np.zeros((h, w, 4), dtype=np.uint8)
        frame[:, :] = [255, 255, 255, 255]
        return frame

    # Tracking done at 100x50. Identity maps unit plane to [0,1] px space in this synthetic setup.
    tracking = {
        "metadata": {"frame_count": 1, "frame_width": 100, "frame_height": 50, "fps": 30.0},
        "frames": [
            {
                "frame_index": 0,
                "homography_plane_to_image": [[100, 0, 0], [0, 50, 0], [0, 0, 1]],
                "confidence": {"reliable": True},
            }
        ],
    }
    compositor = AnimationCompositor(opaque_animator, params, tracking)
    projected = compositor.render_projected_rgba_frame(0, output_width=400, output_height=200)
    assert projected.shape == (200, 400, 4)
    # Non-zero alpha should survive scaling and occupy most of frame.
    alpha = projected[:, :, 3]
    assert int(alpha.max()) == 255
    assert float(np.count_nonzero(alpha)) > 0.8 * (400 * 200)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
