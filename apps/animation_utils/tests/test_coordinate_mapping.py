from animation_utils.coordinate_mapping import PlaneRegionMapping
import numpy as np


def test_mapping_round_trip() -> None:
    m = PlaneRegionMapping(raw_x_min=0.08, raw_x_max=0.92, raw_y_near=1.1, raw_y_far=-2.8)
    x, y = 0.35, 1.9
    rx, ry = m.convention_to_raw(x, y)
    x2, y2 = m.raw_to_convention(rx, ry)
    assert abs(x2 - x) < 1e-9
    assert abs(y2 - y) < 1e-9


def test_bounds_and_aspect() -> None:
    m = PlaneRegionMapping(raw_x_min=0.08, raw_x_max=0.92, raw_y_near=1.1, raw_y_far=-2.8)
    x_min, y_min, w, h = m.raw_plane_bounds()
    assert abs(x_min - 0.08) < 1e-9
    assert abs(y_min - (-2.8)) < 1e-9
    assert abs(w - 0.84) < 1e-9
    assert abs(h - 3.9) < 1e-9
    assert abs(m.aspect_x_over_y - (0.84 / 3.9)) < 1e-12


def test_from_polygon_strip() -> None:
    # Rectangle polygon in raw plane space.
    poly = np.array([[0.0, -2.0], [4.0, -2.0], [4.0, 1.0], [0.0, 1.0]], dtype=np.float64)
    m = PlaneRegionMapping.from_polygon_strip(poly, raw_y_near=0.5, raw_y_far=-1.5)
    assert abs(m.raw_x_min - 0.0) < 1e-9
    assert abs(m.raw_x_max - 4.0) < 1e-9
    assert abs(m.length_y - 2.0) < 1e-9

