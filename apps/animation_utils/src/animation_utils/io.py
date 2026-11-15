from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .types import Annotation, parse_annotation


def ensure_parent_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def read_frame(video_path: Path, frame_index: int = 0) -> np.ndarray:
    if frame_index < 0:
        raise ValueError("frame_index must be >= 0")
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise ValueError(f"failed to open video: {video_path}")
    cap.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
    ok, frame = cap.read()
    cap.release()
    if not ok or frame is None:
        raise ValueError(f"failed to read frame {frame_index} from {video_path}")
    return frame


def extract_frame(video_path: Path, output_path: Path, frame_index: int = 0) -> Path:
    frame = read_frame(video_path, frame_index=frame_index)
    ensure_parent_dir(output_path)
    if not cv2.imwrite(str(output_path), frame):
        raise ValueError(f"failed to write frame image: {output_path}")
    return output_path


def read_annotation(path: Path) -> Annotation:
    data = json.loads(path.read_text(encoding="utf-8"))
    return parse_annotation(data)


def write_json(path: Path, payload: dict[str, Any]) -> None:
    ensure_parent_dir(path)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def read_tracking_result(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def iter_video_frames(video_path: Path) -> tuple[dict[str, float], list[np.ndarray]]:
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise ValueError(f"failed to open video: {video_path}")
    fps = float(cap.get(cv2.CAP_PROP_FPS))
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    frames: list[np.ndarray] = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()
    if not frames:
        raise ValueError(f"video has no frames: {video_path}")
    return {"fps": fps, "width": width, "height": height}, frames
