# Animation compositor API

`animation_utils.animation_compositor` provides reusable plane-space animation compositing.
`animation_utils.homography_smoothing` provides optional temporal smoothing for tracked homographies.

## Animation interface

Your animation module only needs:

```python
def render_frame(time_seconds: float, width: int, height: int) -> np.ndarray:
    # Return RGBA uint8 image of shape (height, width, 4)
```

The module should be deterministic for the same inputs.

## Core types

`AnimationParams`:

- `plane_x`, `plane_y`, `plane_width`, `plane_height`: region in tracked plane coordinates
- `duration_seconds`: animation duration
- `render_width`, `render_height`: top-down animation canvas size

`AnimationCompositor`:

- `render_composite_video(input_video, output_video, scale=1.0, output_size=None)`
- `render_transparent_png_sequence(output_dir, scale=1.0, output_size=None)`
- `render_transparent_overlay_video(output_video, png_sequence_dir, codec="prores_4444")`
- `verify_video_alpha(video_path) -> bool`
- `render_topdown_preview(output_image, frame_time_sec=0.0, background="transparent"|"checkerboard")`

## CLI

Use `mb-plane-render-animation`:

```bash
mb-plane-render-animation \
  --input INPUT.mp4 \
  --tracking-json TRACKING.json \
  --animation-module ANIM.py \
  --animation-symbol render_frame \
  --output-video PREVIEW.mp4 \
  --plane-x 0.15 --plane-y -0.3 --plane-width 0.7 --plane-height 1.8 \
  --duration-seconds 13.38 \
  --render-width 1280 --render-height 720 \
  --output-png-dir overlay_frames \
  --output-prores overlay_prores4444.mov
```

`--output-prores` requires `--output-png-dir` and encodes ProRes 4444 with alpha (`yuva444p10le`).

For exports at source-native dimensions (for example 3840x2160 when tracking was 1280x720),
use the Python API `output_size=(width,height)`. Homographies are scaled automatically.

## Temporal smoothing API

```python
from animation_utils import SmoothingConfig, smooth_tracking_homographies

cfg = SmoothingConfig(window_size=5, method="moving_average")
smoothed_tracking = smooth_tracking_homographies(raw_tracking, cfg)
```

Methods:
- `moving_average` (default)
- `savitzky_golay` (with `sg_poly_order`, typically 2)

Smoothing is done by projecting fixed plane control points into each frame, smoothing image-space point trajectories, then refitting per-frame homographies. Unreliable or discontinuous segments are isolated and not smoothed across.
