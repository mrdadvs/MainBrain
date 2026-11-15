from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path

from .animation_compositor import AnimationCompositor, AnimationParams, load_tracking_json
from .grid_render import render_grid_overlay_video, render_grid_preview_image
from .homography_smoothing import SmoothingConfig, smooth_tracking_homographies
from .io import extract_frame, read_annotation
from .io import write_json
from .tracking import track_plane_in_video


def _base_parser(description: str) -> argparse.ArgumentParser:
    return argparse.ArgumentParser(description=description)


def extract_frame_entry() -> None:
    parser = _base_parser("Extract a frame from video for planar annotation.")
    parser.add_argument("--input", required=True, type=Path, help="Input video path")
    parser.add_argument("--output", required=True, type=Path, help="Output image path")
    parser.add_argument("--frame-index", type=int, default=0, help="Frame index to extract")
    args = parser.parse_args()
    extract_frame(args.input, args.output, frame_index=args.frame_index)
    print(f"wrote frame {args.frame_index} -> {args.output}")


def track_plane_entry() -> None:
    parser = _base_parser("Track a planar surface and save per-frame homographies.")
    parser.add_argument("--input", required=True, type=Path, help="Input video path")
    parser.add_argument("--annotation", required=True, type=Path, help="Annotation JSON path")
    parser.add_argument("--output-json", required=True, type=Path, help="Tracking output JSON path")
    parser.add_argument("--reference-frame-index", type=int, default=0, help="Reference frame index")
    args = parser.parse_args()
    annotation = read_annotation(args.annotation)
    result = track_plane_in_video(
        args.input,
        annotation,
        args.output_json,
        reference_frame_index=args.reference_frame_index,
    )
    unreliable_count = len(result["metadata"]["unreliable_frames"])
    print(f"tracked {result['metadata']['frame_count']} frames; unreliable={unreliable_count}")
    print(f"wrote tracking -> {args.output_json}")


def preview_grid_entry() -> None:
    parser = _base_parser("Render a grid preview image on a single reference frame.")
    parser.add_argument("--input", required=True, type=Path, help="Input video path")
    parser.add_argument("--annotation", required=True, type=Path, help="Annotation JSON path")
    parser.add_argument("--output-image", required=True, type=Path, help="Output preview image path")
    parser.add_argument("--frame-index", type=int, default=0, help="Frame index for preview")
    parser.add_argument("--grid-x-min", type=float, default=-1.0)
    parser.add_argument("--grid-x-max", type=float, default=3.0)
    parser.add_argument("--grid-y-min", type=float, default=-1.0)
    parser.add_argument("--grid-y-max", type=float, default=3.0)
    parser.add_argument("--grid-spacing", type=float, default=0.25)
    args = parser.parse_args()
    annotation = read_annotation(args.annotation)
    render_grid_preview_image(
        input_video=args.input,
        annotation=annotation,
        output_image=args.output_image,
        frame_index=args.frame_index,
        grid_extent=(args.grid_x_min, args.grid_x_max, args.grid_y_min, args.grid_y_max),
        grid_spacing=args.grid_spacing,
    )
    print(f"wrote grid preview -> {args.output_image}")


def render_grid_entry() -> None:
    parser = _base_parser("Render diagnostic plane-aligned grid overlay video.")
    parser.add_argument("--input", required=True, type=Path, help="Input video path")
    parser.add_argument("--tracking-json", required=True, type=Path, help="Tracking JSON path")
    parser.add_argument("--output-video", required=True, type=Path, help="Output video path")
    parser.add_argument("--grid-x-min", type=float, default=-1.0)
    parser.add_argument("--grid-x-max", type=float, default=3.0)
    parser.add_argument("--grid-y-min", type=float, default=-1.0)
    parser.add_argument("--grid-y-max", type=float, default=3.0)
    parser.add_argument("--grid-spacing", type=float, default=0.25)
    args = parser.parse_args()
    render_grid_overlay_video(
        input_video=args.input,
        tracking_json=args.tracking_json,
        output_video=args.output_video,
        grid_extent=(args.grid_x_min, args.grid_x_max, args.grid_y_min, args.grid_y_max),
        grid_spacing=args.grid_spacing,
    )
    print(f"wrote diagnostic video -> {args.output_video}")


def _load_render_fn(module_path: Path, symbol: str):
    spec = importlib.util.spec_from_file_location("user_animation_module", module_path)
    if spec is None or spec.loader is None:
        raise ValueError(f"failed to load module: {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not hasattr(module, symbol):
        raise ValueError(f"module {module_path} has no symbol '{symbol}'")
    fn = getattr(module, symbol)
    if not callable(fn):
        raise ValueError(f"symbol '{symbol}' is not callable")
    return fn


def render_animation_entry() -> None:
    parser = _base_parser("Render a module-provided RGBA animation onto tracked plane footage.")
    parser.add_argument("--input", required=True, type=Path, help="Input video path")
    parser.add_argument("--tracking-json", required=True, type=Path, help="Tracking JSON path")
    parser.add_argument("--animation-module", required=True, type=Path, help="Path to .py animation module")
    parser.add_argument("--animation-symbol", default="render_frame", help="Callable symbol name")
    parser.add_argument("--output-video", required=True, type=Path, help="Output composited preview video")
    parser.add_argument("--plane-x", required=True, type=float)
    parser.add_argument("--plane-y", required=True, type=float)
    parser.add_argument("--plane-width", required=True, type=float)
    parser.add_argument("--plane-height", required=True, type=float)
    parser.add_argument("--duration-seconds", required=True, type=float)
    parser.add_argument("--render-width", default=1280, type=int)
    parser.add_argument("--render-height", default=720, type=int)
    parser.add_argument("--scale", default=1.0, type=float)
    parser.add_argument("--output-png-dir", type=Path, default=None)
    parser.add_argument("--output-prores", type=Path, default=None)
    args = parser.parse_args()

    render_fn = _load_render_fn(args.animation_module, args.animation_symbol)
    tracking = load_tracking_json(args.tracking_json)
    compositor = AnimationCompositor(
        render_frame_fn=render_fn,
        params=AnimationParams(
            plane_x=args.plane_x,
            plane_y=args.plane_y,
            plane_width=args.plane_width,
            plane_height=args.plane_height,
            duration_seconds=args.duration_seconds,
            render_width=args.render_width,
            render_height=args.render_height,
        ),
        tracking_data=tracking,
    )
    compositor.render_composite_video(args.input, args.output_video, scale=args.scale)
    print(f"wrote composited preview -> {args.output_video}")

    png_dir = args.output_png_dir
    if png_dir is not None:
        compositor.render_transparent_png_sequence(png_dir, scale=args.scale)
        print(f"wrote transparent PNG sequence -> {png_dir}")

    if args.output_prores is not None:
        if png_dir is None:
            raise ValueError("--output-prores requires --output-png-dir")
        compositor.render_transparent_overlay_video(args.output_prores, png_sequence_dir=png_dir)
        has_alpha = compositor.verify_video_alpha(args.output_prores)
        print(f"wrote transparent overlay -> {args.output_prores} alpha={has_alpha}")


def smooth_tracking_entry() -> None:
    parser = _base_parser("Smooth per-frame homographies using control-point temporal filtering.")
    parser.add_argument("--input-tracking-json", required=True, type=Path)
    parser.add_argument("--output-tracking-json", required=True, type=Path)
    parser.add_argument("--window-size", type=int, default=5, help="Odd temporal window (e.g. 5,7,9)")
    parser.add_argument(
        "--method",
        choices=["moving_average", "savitzky_golay"],
        default="moving_average",
    )
    parser.add_argument("--sg-poly-order", type=int, default=2)
    parser.add_argument("--grid-x-count", type=int, default=7)
    parser.add_argument("--grid-y-count", type=int, default=11)
    parser.add_argument("--discontinuity-threshold-px", type=float, default=35.0)
    parser.add_argument("--min-segment-length", type=int, default=5)
    args = parser.parse_args()

    tracking = load_tracking_json(args.input_tracking_json)
    cfg = SmoothingConfig(
        window_size=args.window_size,
        method=args.method,
        sg_poly_order=args.sg_poly_order,
        grid_x_count=args.grid_x_count,
        grid_y_count=args.grid_y_count,
        discontinuity_threshold_px=args.discontinuity_threshold_px,
        min_segment_length=args.min_segment_length,
    )
    smoothed = smooth_tracking_homographies(tracking, cfg)
    write_json(args.output_tracking_json, smoothed)
    segs = smoothed["metadata"].get("smoothing", {}).get("segments", [])
    print(
        f"wrote smoothed tracking -> {args.output_tracking_json} "
        f"method={args.method} window={args.window_size} segments={len(segs)}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Planar tracking utilities")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_extract = sub.add_parser("extract-frame", help="Extract a frame for annotation")
    p_extract.add_argument("--input", required=True, type=Path)
    p_extract.add_argument("--output", required=True, type=Path)
    p_extract.add_argument("--frame-index", type=int, default=0)

    p_track = sub.add_parser("track-plane", help="Track plane and save homographies")
    p_track.add_argument("--input", required=True, type=Path)
    p_track.add_argument("--annotation", required=True, type=Path)
    p_track.add_argument("--output-json", required=True, type=Path)
    p_track.add_argument("--reference-frame-index", type=int, default=0)

    p_preview = sub.add_parser("preview-grid", help="Render a single-frame grid preview image")
    p_preview.add_argument("--input", required=True, type=Path)
    p_preview.add_argument("--annotation", required=True, type=Path)
    p_preview.add_argument("--output-image", required=True, type=Path)
    p_preview.add_argument("--frame-index", type=int, default=0)
    p_preview.add_argument("--grid-x-min", type=float, default=-1.0)
    p_preview.add_argument("--grid-x-max", type=float, default=3.0)
    p_preview.add_argument("--grid-y-min", type=float, default=-1.0)
    p_preview.add_argument("--grid-y-max", type=float, default=3.0)
    p_preview.add_argument("--grid-spacing", type=float, default=0.25)

    p_render = sub.add_parser("render-grid", help="Render diagnostic grid overlay video")
    p_render.add_argument("--input", required=True, type=Path)
    p_render.add_argument("--tracking-json", required=True, type=Path)
    p_render.add_argument("--output-video", required=True, type=Path)
    p_render.add_argument("--grid-x-min", type=float, default=-1.0)
    p_render.add_argument("--grid-x-max", type=float, default=3.0)
    p_render.add_argument("--grid-y-min", type=float, default=-1.0)
    p_render.add_argument("--grid-y-max", type=float, default=3.0)
    p_render.add_argument("--grid-spacing", type=float, default=0.25)

    p_anim = sub.add_parser("render-animation", help="Render module animation onto tracked plane")
    p_anim.add_argument("--input", required=True, type=Path)
    p_anim.add_argument("--tracking-json", required=True, type=Path)
    p_anim.add_argument("--animation-module", required=True, type=Path)
    p_anim.add_argument("--animation-symbol", default="render_frame")
    p_anim.add_argument("--output-video", required=True, type=Path)
    p_anim.add_argument("--plane-x", required=True, type=float)
    p_anim.add_argument("--plane-y", required=True, type=float)
    p_anim.add_argument("--plane-width", required=True, type=float)
    p_anim.add_argument("--plane-height", required=True, type=float)
    p_anim.add_argument("--duration-seconds", required=True, type=float)
    p_anim.add_argument("--render-width", default=1280, type=int)
    p_anim.add_argument("--render-height", default=720, type=int)
    p_anim.add_argument("--scale", default=1.0, type=float)
    p_anim.add_argument("--output-png-dir", type=Path, default=None)
    p_anim.add_argument("--output-prores", type=Path, default=None)

    p_smooth = sub.add_parser("smooth-tracking", help="Temporal smoothing of tracking homographies")
    p_smooth.add_argument("--input-tracking-json", required=True, type=Path)
    p_smooth.add_argument("--output-tracking-json", required=True, type=Path)
    p_smooth.add_argument("--window-size", type=int, default=5)
    p_smooth.add_argument("--method", choices=["moving_average", "savitzky_golay"], default="moving_average")
    p_smooth.add_argument("--sg-poly-order", type=int, default=2)
    p_smooth.add_argument("--grid-x-count", type=int, default=7)
    p_smooth.add_argument("--grid-y-count", type=int, default=11)
    p_smooth.add_argument("--discontinuity-threshold-px", type=float, default=35.0)
    p_smooth.add_argument("--min-segment-length", type=int, default=5)

    args = parser.parse_args()
    if args.cmd == "extract-frame":
        extract_frame(args.input, args.output, frame_index=args.frame_index)
        print(f"wrote frame {args.frame_index} -> {args.output}")
        return
    if args.cmd == "track-plane":
        annotation = read_annotation(args.annotation)
        result = track_plane_in_video(
            args.input,
            annotation,
            args.output_json,
            reference_frame_index=args.reference_frame_index,
        )
        unreliable_count = len(result["metadata"]["unreliable_frames"])
        print(f"tracked {result['metadata']['frame_count']} frames; unreliable={unreliable_count}")
        print(f"wrote tracking -> {args.output_json}")
        return
    if args.cmd == "preview-grid":
        annotation = read_annotation(args.annotation)
        render_grid_preview_image(
            input_video=args.input,
            annotation=annotation,
            output_image=args.output_image,
            frame_index=args.frame_index,
            grid_extent=(args.grid_x_min, args.grid_x_max, args.grid_y_min, args.grid_y_max),
            grid_spacing=args.grid_spacing,
        )
        print(f"wrote grid preview -> {args.output_image}")
        return
    if args.cmd == "render-grid":
        render_grid_overlay_video(
            input_video=args.input,
            tracking_json=args.tracking_json,
            output_video=args.output_video,
            grid_extent=(args.grid_x_min, args.grid_x_max, args.grid_y_min, args.grid_y_max),
            grid_spacing=args.grid_spacing,
        )
        print(f"wrote diagnostic video -> {args.output_video}")
        return
    if args.cmd == "render-animation":
        render_fn = _load_render_fn(args.animation_module, args.animation_symbol)
        tracking = load_tracking_json(args.tracking_json)
        compositor = AnimationCompositor(
            render_frame_fn=render_fn,
            params=AnimationParams(
                plane_x=args.plane_x,
                plane_y=args.plane_y,
                plane_width=args.plane_width,
                plane_height=args.plane_height,
                duration_seconds=args.duration_seconds,
                render_width=args.render_width,
                render_height=args.render_height,
            ),
            tracking_data=tracking,
        )
        compositor.render_composite_video(args.input, args.output_video, scale=args.scale)
        print(f"wrote composited preview -> {args.output_video}")
        if args.output_png_dir is not None:
            compositor.render_transparent_png_sequence(args.output_png_dir, scale=args.scale)
            print(f"wrote transparent PNG sequence -> {args.output_png_dir}")
        if args.output_prores is not None:
            if args.output_png_dir is None:
                raise ValueError("--output-prores requires --output-png-dir")
            compositor.render_transparent_overlay_video(args.output_prores, png_sequence_dir=args.output_png_dir)
            has_alpha = compositor.verify_video_alpha(args.output_prores)
            print(f"wrote transparent overlay -> {args.output_prores} alpha={has_alpha}")
        return
    if args.cmd == "smooth-tracking":
        tracking = load_tracking_json(args.input_tracking_json)
        cfg = SmoothingConfig(
            window_size=args.window_size,
            method=args.method,
            sg_poly_order=args.sg_poly_order,
            grid_x_count=args.grid_x_count,
            grid_y_count=args.grid_y_count,
            discontinuity_threshold_px=args.discontinuity_threshold_px,
            min_segment_length=args.min_segment_length,
        )
        smoothed = smooth_tracking_homographies(tracking, cfg)
        write_json(args.output_tracking_json, smoothed)
        segs = smoothed["metadata"].get("smoothing", {}).get("segments", [])
        print(
            f"wrote smoothed tracking -> {args.output_tracking_json} "
            f"method={args.method} window={args.window_size} segments={len(segs)}"
        )
        return
    raise ValueError(f"unknown command: {args.cmd}")
