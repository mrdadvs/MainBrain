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

## Artwork builders (`animation_utils.artwork`)

Hand-drawn chalk artwork built from independently drawable elements. Every element has an `element_id`, `kind`, `z_order`, `anchor_xy`, `parent_id`, `rotation_rad`, `scale`, and `render(shape) -> RGBA`.

Layers:

- `elements/`: individual builders
  - `paths.py`: `PathElement` (stems and branches share one class). `growth` in 0..1 draws a partial path by arc length. `stem_element`, `branch_elements`, `plan_branches`, `StemParams`, `BranchParams`.
  - `leaves.py`: `LeafElement` scales around its base. `plan_leaves`, `LeafParams` (`max_count`, `length_px`, `half_width_frac`, `palette`, ...).
  - `flowers.py`: `FlowerElement` scales around its centre. `plan_flowers`, `FlowerParams` (`petal_counts`, `base_radius_px`, `palette`, `center_color`, ...).
- `composites/vines.py`: `VineSpec` (seed, canvas size, stem, branches, optional leaves, flowers, chalk texture) and `build_vine_elements(spec) -> VineArtwork` (element list, not a flattened image).
- `composites/layers.py`: `compose`, `over_checkerboard` (flatten to BGR for OpenCV writers).
- `effects/growth.py`: `GrowthTiming`, `plan_windows`, `pose_elements`, `completion_time`, and easings `ease_out_cubic` and `ease_out_back`.

Presets: `approved_flowering_vine(seed=42)` is the approved design. `alternate_flowering_vine(seed=7)` is a variation. Stage presets (`stage1_stem_vine`, `stage2_leafy_vine`) are also available.

```python
from animation_utils.artwork.composites.vines import (
    approved_flowering_vine, build_vine_elements, render_vine, render_growth_frame, texture_edge_mask,
)
from animation_utils.artwork.effects.growth import GrowthTiming, plan_windows, completion_time

spec = approved_flowering_vine()
art = build_vine_elements(spec)                  # independent elements, z-ordered and parented
still = render_vine(spec, art.elements)          # fully assembled alpha-over RGBA (H, W, 4)

windows = plan_windows(art.elements, GrowthTiming())   # start times derived from attachment points
edge_mask = texture_edge_mask(spec, art.elements)       # keeps partial frames flicker-free
frame = render_growth_frame(spec, art.elements, windows, t=6.0, edge_mask=edge_mask)
assert completion_time(windows) <= 13.38
```

Notes:

- `render_vine(..., composite="replace")` reproduces approved stills exactly. Default `"over"` is true alpha compositing.
- `build_vine_elements` is deterministic for the same `VineSpec`. Variations never change the presets.
- Growth timing is derived from each element's arc-length attachment point on its parent path. Leaves scale up after their parent reaches them. Flowers use `ease_out_back` pop-in with about 7% overshoot.
- Texture is fixed in canvas coordinates. Pass the `edge_mask` from `texture_edge_mask` for every frame of an animation.
- Project-specific canvas size, placement, timing and output paths belong in the project folder, not in this package.
