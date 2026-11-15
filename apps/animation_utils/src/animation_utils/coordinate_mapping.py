from __future__ import annotations

from dataclasses import dataclass
import numpy as np


@dataclass(frozen=True)
class PlaneRegionMapping:
    """Maps a user-facing ground-plane convention to raw tracking plane coordinates.

    Convention:
      - X increases across the sidewalk.
      - Y=0 is the near end.
      - Y increases away from camera toward the far end.
    """

    raw_x_min: float
    raw_x_max: float
    raw_y_near: float
    raw_y_far: float

    @property
    def width_x(self) -> float:
        return self.raw_x_max - self.raw_x_min

    @property
    def length_y(self) -> float:
        return self.raw_y_near - self.raw_y_far

    @property
    def aspect_x_over_y(self) -> float:
        return self.width_x / self.length_y

    def convention_to_raw(self, x: float, y: float) -> tuple[float, float]:
        return (self.raw_x_min + x, self.raw_y_near - y)

    def raw_to_convention(self, raw_x: float, raw_y: float) -> tuple[float, float]:
        return (raw_x - self.raw_x_min, self.raw_y_near - raw_y)

    def raw_plane_bounds(self) -> tuple[float, float, float, float]:
        """Returns compositor bounds (x_min, y_min, width, height) in raw coordinates."""
        return (self.raw_x_min, self.raw_y_far, self.width_x, self.length_y)

    @staticmethod
    def from_polygon_strip(
        polygon_xy: np.ndarray,
        raw_y_near: float,
        raw_y_far: float,
        samples: int = 64,
    ) -> "PlaneRegionMapping":
        """Build an inscribed constant-width strip across a polygon over a Y range."""
        if polygon_xy.ndim != 2 or polygon_xy.shape[1] != 2 or polygon_xy.shape[0] < 3:
            raise ValueError("polygon_xy must be shape [N,2], N>=3")
        if raw_y_near <= raw_y_far:
            raise ValueError("raw_y_near must be > raw_y_far")
        ys = np.linspace(raw_y_far, raw_y_near, samples, dtype=np.float64)
        lefts: list[float] = []
        rights: list[float] = []
        n = polygon_xy.shape[0]
        for y in ys:
            xs: list[float] = []
            for i in range(n):
                x1, y1 = float(polygon_xy[i, 0]), float(polygon_xy[i, 1])
                x2, y2 = float(polygon_xy[(i + 1) % n, 0]), float(polygon_xy[(i + 1) % n, 1])
                if (y1 <= y < y2) or (y2 <= y < y1):
                    t = (y - y1) / (y2 - y1)
                    xs.append(x1 + t * (x2 - x1))
            if len(xs) >= 2:
                xs.sort()
                lefts.append(xs[0])
                rights.append(xs[-1])
        if not lefts or not rights:
            raise ValueError("could not intersect polygon for requested Y range")
        raw_x_min = float(max(lefts))
        raw_x_max = float(min(rights))
        if raw_x_max <= raw_x_min:
            raise ValueError("invalid strip width; choose different Y range")
        return PlaneRegionMapping(
            raw_x_min=raw_x_min,
            raw_x_max=raw_x_max,
            raw_y_near=float(raw_y_near),
            raw_y_far=float(raw_y_far),
        )

