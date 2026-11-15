# Animation Compositor Documentation

## Overview

The Animation Compositor is a generic Python utility for rendering procedurally-generated animations onto plane-tracked surfaces. It enables:

- **Decoupled animation logic**: Animation modules need only implement a simple interface
- **Perspective-correct projection**: Uses pre-computed homographies from plane tracking
- **Transparent overlays**: Supports RGBA rendering with alpha-channel preservation
- **Multiple export formats**: Video composites, transparent overlays, and PNG sequences
- **Configurable placement**: Animations positioned in plane coordinates (real-world units)

## Architecture

```
Video + Tracking Data
    ↓
Animation Module (independent)
    ↓ render_frame(time, width, height) → RGBA
    ↓
AnimationCompositor
    ├→ Project RGBA to image space via homography
    ├→ Alpha blend with video frames
    ├→ Respect surface boundaries
    └→ Export to multiple formats
```

## Core Components

### `AnimationParams`

Configuration for animation placement and sizing in plane coordinates.

```python
@dataclass
class AnimationParams:
    plane_x: float          # Left edge in plane coordinates (meters)
    plane_y: float          # Bottom edge in plane coordinates (meters)
    plane_width: float      # Width in plane coordinates (meters)
    plane_height: float     # Height in plane coordinates (meters)
    duration_seconds: float # Total animation duration (seconds)
    render_width: int       # Canvas width (pixels)
    render_height: int      # Canvas height (pixels)
```

**Key insight**: Plane coordinates are independent of camera viewpoint. A 1-meter-wide animation rendered at different camera angles will appear correctly proportioned.

### `AnimationCompositor`

Main rendering engine.

```python
compositor = AnimationCompositor(
    render_frame_fn=lambda t, w, h: my_animator.render_frame(t, w, h),
    params=animation_params,
    tracking_data=tracking_json_data
)
```

**Methods**:

- `render_composite_video(input_video, output_video, scale=1.0)` - Composite onto source footage
- `render_transparent_overlay_video(output_video, scale=1.0, codec='mp4v')` - Export animation only
- `render_transparent_png_sequence(output_dir, scale=1.0)` - Export PNG frames
- `render_topdown_preview(output_image, frame_time_sec=0.0, background='transparent')` - Static preview

### Animation Module Interface

An animation module must implement:

```python
def render_frame(time_seconds: float, width: int, height: int) -> np.ndarray:
    """
    Args:
        time_seconds: Current animation time (0 to duration)
        width: Canvas width in pixels
        height: Canvas height in pixels
    
    Returns:
        RGBA image (H×W×4, dtype=uint8)
        
    Must:
    - Return exactly (height, width, 4) shaped array
    - Use RGBA color format
    - Keep alpha=0 for transparent regions
    - Be deterministic for given time and size
    """
```

The animation module:
- Does **not** need to know about camera movement
- Does **not** need to handle perspective transforms
- Does **not** need to manage plane coordinates directly (those are in AnimationParams)
- Should be **reproducible** and **deterministic**

## Workflow

### Step 1: Prepare Tracking Data

Run plane tracking on your video (previous step):

```bash
python -m animation_utils track-plane \
  --input video.mp4 \
  --annotation annotation.json \
  --output-json tracking.json \
  --reference-frame-index 180
```

This produces `tracking.json` with per-frame homographies.

### Step 2: Create Animation Module

```python
from vine_animation import SidewalkVineAnimator, VineConfig

config = VineConfig(
    vine_start_x=0.5,
    vine_start_y=0.8,
    vine_end_y=-1.0,
    # ... other parameters
)

animator = SidewalkVineAnimator(config, width=1280, height=720)

# The animator has a render_frame(time_sec, duration_sec) method
```

### Step 3: Configure Placement

```python
from animation_utils import AnimationParams

params = AnimationParams(
    plane_x=0.15,
    plane_y=-0.3,
    plane_width=0.7,
    plane_height=1.8,
    duration_seconds=13.4,
    render_width=1280,
    render_height=720,
)
```

**Determining plane coordinates**:
- Use the grid overlay video to identify where you want the animation
- Grid markers show plane coordinates (e.g., J1, J2, etc.)
- Measure in meters on the ground plane

### Step 4: Render

```python
from animation_utils import AnimationCompositor
from animation_utils.io import read_tracking_result

tracking = read_tracking_result(Path("tracking.json"))

compositor = AnimationCompositor(
    render_frame_fn=lambda t, w, h: animator.render_frame(t, 13.4),
    params=params,
    tracking_data=tracking,
)

# Preview: composited onto source video
compositor.render_composite_video("input.mp4", "preview.mp4")

# Export: transparent PNG sequence for reliable alpha
compositor.render_transparent_png_sequence("frames_dir/")

# Export: overlay video
compositor.render_transparent_overlay_video("overlay.mp4")
```

## Technical Details

### Projection Pipeline

1. **Plane-space animation**: Generated at full size in a flat 2D canvas
2. **Homography lookup**: Per-frame transformation matrix from tracking
3. **Perspective warp**: `cv2.warpPerspective` projects plane image to camera view
4. **Alpha blending**: Overlay composited using standard premultiplied alpha
5. **Boundary clipping**: Automatic clipping to frame edges

### Alpha Channel Handling

- Animation frames are RGBA with alpha values from 0 (transparent) to 255 (opaque)
- Alpha blending uses: `output = animation * alpha + background * (1 - alpha)`
- For transparent video export, PNG sequence is most reliable (full alpha support)
- MP4/ProRes export may limit alpha channels depending on codec and FFmpeg build

### Resolution Scaling

- `scale=1.0`: Full resolution (e.g., 1280×720)
- `scale=0.5`: Half resolution (e.g., 640×360) for preview
- Scaling is applied **after** projection to preserve quality

### Timing

- All times are in seconds from video start
- FPS is read from video metadata and used to map frame numbers to seconds
- If animation duration < video duration, animation holds on final frame

## Examples

### Example 1: Simple Gradient Animation

```python
import numpy as np

class GradientAnimator:
    def render_frame(self, time_sec: float, w: int, h: int) -> np.ndarray:
        frame = np.zeros((h, w, 4), dtype=np.uint8)
        progress = (time_sec / 10.0) % 1.0  # Loop every 10 seconds
        
        for y in range(h):
            alpha = int(255 * (y / h))
            r = int(255 * progress)
            frame[y, :] = [r, 100, 200, alpha]
        
        return frame
```

### Example 2: Text Overlay

```python
from PIL import Image, ImageDraw

class TextAnimator:
    def render_frame(self, time_sec: float, w: int, h: int) -> np.ndarray:
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        
        opacity = int(255 * abs(np.sin(time_sec)))
        draw.text((50, 50), "Hello Ground Plane!", fill=(255, 255, 255, opacity))
        
        return np.array(img)
```

## Performance

- Compositor processes frames sequentially
- Each frame requires: homography lookup, warp, blend (~10-50ms per frame)
- Use `scale < 1.0` for real-time preview during development
- Full render: ~5-10 min for 400 frames at 1280×720

## Common Issues

### Animation doesn't follow ground plane

**Cause**: Homography from tracking is incorrect
**Fix**: Verify tracking data with grid overlay video

### Animation appears distorted

**Cause**: Animation bounds don't match actual surface region
**Fix**: Adjust `plane_x, plane_y, plane_width, plane_height` using grid overlay as reference

### Alpha channel lost in output

**Cause**: Video codec doesn't support alpha (e.g., H.264)
**Fix**: Use PNG sequence export, which preserves full alpha channel

### Animation appears to shift or jump

**Cause**: Homography is unreliable on that frame (confidence < threshold)
**Fix**: Check metadata['unreliable_frames'] and handle gracefully

## Testing

```python
import pytest
from animation_utils import AnimationCompositor, AnimationParams

def dummy_animator(time_sec, w, h):
    """Simple test animator: solid color."""
    frame = np.zeros((h, w, 4), dtype=np.uint8)
    frame[:, :] = [255, 0, 0, 128]  # Semi-transparent red
    return frame

def test_composite_transparency():
    """Verify alpha blending works correctly."""
    params = AnimationParams(...)
    compositor = AnimationCompositor(dummy_animator, params, tracking_data)
    
    output = compositor.render_composite_video(...)
    # Verify output contains blended colors
```

## References

- Plane Tracking: `apps/animation_utils/src/animation_utils/tracking.py`
- Grid Visualization: `apps/animation_utils/src/animation_utils/grid_render.py`
- Sidewalk Vine Example: `animation_work/sidewalk_grid_test/vine_animation.py`
