# animation_utils

Lightweight planar tracking utilities for CPU-only video diagnostics.

This package is independent from `video_pipeline` and exposes CLI tools for:

1. extracting an annotation frame,
2. tracking a planar surface through a video,
3. rendering a perspective-correct diagnostic grid overlay.
4. compositing module-provided RGBA animations onto tracked plane footage.
5. temporally smoothing tracked homographies (optional post-process).

## Install

From `apps/animation_utils`:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
```

## Annotation JSON format

```json
{
  "plane_corners_px": [[x0, y0], [x1, y1], [x2, y2], [x3, y3]],
  "surface_polygon_px": [[x0, y0], [x1, y1], [x2, y2], [x3, y3]]
}
```

- `plane_corners_px` is required and must be four corners of a real planar rectangle in image pixel coordinates.
- `surface_polygon_px` is optional and should bound the larger plane region where feature tracking should happen.

## CLI usage

### 1) Extract annotation frame

```bash
mb-plane-extract-frame \
  --input ~/animation_work/sidewalk.mp4 \
  --output ~/animation_work/sidewalk_frame0.png
```

### 2) Track plane

```bash
mb-plane-track \
  --input ~/animation_work/sidewalk.mp4 \
  --annotation ~/animation_work/sidewalk_annotation.json \
  --output-json ~/animation_work/sidewalk_tracking.json \
  --reference-frame-index 180
```

### 3) Render diagnostic grid overlay

```bash
mb-plane-render-grid \
  --input ~/animation_work/sidewalk.mp4 \
  --tracking-json ~/animation_work/sidewalk_tracking.json \
  --output-video ~/animation_work/sidewalk_grid.mp4 \
  --grid-x-min 0.0 --grid-x-max 1.0 \
  --grid-y-min -6.0 --grid-y-max 2.0
```

### 4) Render a single-frame grid preview

```bash
mb-plane-preview-grid \
  --input ~/animation_work/sidewalk.mp4 \
  --annotation ~/animation_work/sidewalk_annotation.json \
  --frame-index 180 \
  --output-image ~/animation_work/sidewalk_grid_preview.png \
  --grid-x-min -1.5 --grid-x-max 6.0 \
  --grid-y-min -1.0 --grid-y-max 8.0 \
  --grid-spacing 0.5
```

### 5) Render generic RGBA animation module onto tracked plane

Animation module interface:

```python
def render_frame(time_seconds: float, width: int, height: int) -> np.ndarray:
    # return RGBA uint8 image (height, width, 4)
```

CLI:

```bash
mb-plane-render-animation \
  --input ~/animation_work/sidewalk_grid_test/GX011383_720p.mp4 \
  --tracking-json ~/animation_work/sidewalk_grid_test/GX011383_tracking_frame180_720p.json \
  --animation-module ~/animation_work/sidewalk_grid_test/my_animation.py \
  --animation-symbol render_frame \
  --output-video ~/animation_work/sidewalk_grid_test/animation_preview.mp4 \
  --plane-x 0.15 --plane-y -0.3 --plane-width 0.7 --plane-height 1.8 \
  --duration-seconds 13.38 --render-width 1280 --render-height 720 \
  --output-png-dir ~/animation_work/sidewalk_grid_test/animation_frames \
  --output-prores ~/animation_work/sidewalk_grid_test/animation_overlay_prores4444.mov
```

`--output-prores` uses FFmpeg ProRes 4444 (`yuva444p10le`) and verifies alpha channel presence.

### 6) Smooth tracked homographies (optional)

Keeps raw tracking JSON untouched and writes a separate smoothed tracking JSON.

```bash
mb-plane-smooth-tracking \
  --input-tracking-json ~/animation_work/sidewalk_grid_test/GX011383_tracking_frame180_720p.json \
  --output-tracking-json ~/animation_work/sidewalk_grid_test/GX011383_tracking_frame180_720p_smooth_w5.json \
  --window-size 5 \
  --method moving_average
```

Savitzky–Golay example:

```bash
mb-plane-smooth-tracking \
  --input-tracking-json tracking.json \
  --output-tracking-json tracking_smooth_sg7.json \
  --window-size 7 \
  --method savitzky_golay \
  --sg-poly-order 2
```

Smoothing is segment-aware and does not smooth across unreliable/discontinuous frame ranges.

## Output JSON

Tracking output contains:

- per-frame homography (`plane -> image`),
- inlier count/ratio,
- reprojection error,
- tracked point count,
- reliability flag and status text.

Frames with unreliable tracking are marked in output metadata and highlighted in the diagnostic video.

## Synthetic test workflow

Run tests from `apps/animation_utils`:

```bash
pytest -q
```

The synthetic test generates perspective-warped footage from a textured plane and verifies that recovered homographies project test points close to ground-truth image positions.

## Real sidewalk test workflow

1. Put source video in `~/animation_work`.
2. Extract frame 0:
   - `mb-plane-extract-frame --input ~/animation_work/sidewalk.mp4 --output ~/animation_work/sidewalk_frame0.png`
3. Create `~/animation_work/sidewalk_annotation.json` with `plane_corners_px` and optional `surface_polygon_px`.
4. Track:
   - `mb-plane-track --input ~/animation_work/sidewalk.mp4 --annotation ~/animation_work/sidewalk_annotation.json --output-json ~/animation_work/sidewalk_tracking.json`
5. Render diagnostics:
   - `mb-plane-render-grid --input ~/animation_work/sidewalk.mp4 --tracking-json ~/animation_work/sidewalk_tracking.json --output-video ~/animation_work/sidewalk_grid.mp4`
6. Review output for red `UNRELIABLE` frame markers and visible grid drift.
