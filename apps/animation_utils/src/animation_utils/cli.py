from __future__ import annotations

import argparse
from pathlib import Path

from .grid_render import render_grid_overlay_video, render_grid_preview_image
from .io import extract_frame, read_annotation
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
    raise ValueError(f"unknown command: {args.cmd}")
