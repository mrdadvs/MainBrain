from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass
class Annotation:
    plane_corners_px: np.ndarray
    surface_polygon_px: np.ndarray | None


def to_serializable_matrix(matrix: np.ndarray) -> list[list[float]]:
    return [[float(v) for v in row] for row in matrix]


def parse_annotation(data: dict[str, Any]) -> Annotation:
    if "plane_corners_px" not in data:
        raise ValueError("annotation must include 'plane_corners_px'")
    corners = np.asarray(data["plane_corners_px"], dtype=np.float32)
    if corners.shape != (4, 2):
        raise ValueError("'plane_corners_px' must be shape [4,2]")

    polygon = None
    if "surface_polygon_px" in data and data["surface_polygon_px"] is not None:
        candidate = np.asarray(data["surface_polygon_px"], dtype=np.float32)
        if candidate.ndim != 2 or candidate.shape[1] != 2 or candidate.shape[0] < 3:
            raise ValueError("'surface_polygon_px' must be shape [N,2] with N >= 3")
        polygon = candidate

    return Annotation(plane_corners_px=corners, surface_polygon_px=polygon)
