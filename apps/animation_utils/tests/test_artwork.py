"""Tests for reusable vine artwork: determinism, preset isolation, growth timing and partial drawing."""

import dataclasses

import numpy as np
import pytest

from animation_utils.artwork.composites.vines import (
    alternate_flowering_vine,
    approved_flowering_vine,
    build_vine_elements,
    render_vine,
    texture_edge_mask,
)
from animation_utils.artwork.effects.growth import (
    GrowthTiming,
    completion_time,
    ease_out_back,
    plan_windows,
    pose_elements,
)
from animation_utils.artwork.elements.paths import PathElement, arc_fraction


def _alpha_pixels(rgba: np.ndarray) -> int:
    return int(np.count_nonzero(rgba[:, :, 3]))


def test_build_and_render_are_deterministic():
    spec = approved_flowering_vine()
    first = render_vine(spec, build_vine_elements(spec).elements)
    second = render_vine(spec, build_vine_elements(spec).elements)
    assert np.array_equal(first, second)


def test_variation_does_not_change_approved_preset():
    before = build_vine_elements(approved_flowering_vine()).elements
    build_vine_elements(alternate_flowering_vine())
    after = build_vine_elements(approved_flowering_vine()).elements
    assert [e.element_id for e in before] == [e.element_id for e in after]
    assert np.array_equal(render_vine(approved_flowering_vine(), before), render_vine(approved_flowering_vine(), after))


def test_children_start_when_parent_path_reaches_attachment():
    timing = GrowthTiming()
    art = build_vine_elements(approved_flowering_vine())
    windows = plan_windows(art.elements, timing)
    by_id = {e.element_id: e for e in art.elements}
    for e in art.elements:
        if e.parent_id is None:
            continue
        assert windows[e.element_id].start_s >= windows[e.parent_id].start_s
    fraction = arc_fraction(by_id["stem"].points, by_id["branch_01"].anchor_xy)
    reach = timing.stem_start_s + fraction * timing.stem_duration_s
    assert windows["branch_01"].start_s == pytest.approx(reach + timing.branch_delay_s, abs=1e-6)


def test_timing_scales_with_stem_duration():
    art = build_vine_elements(approved_flowering_vine())
    short = plan_windows(art.elements, GrowthTiming(stem_duration_s=5.0))
    long = plan_windows(art.elements, GrowthTiming(stem_duration_s=10.0))
    assert long["branch_05"].start_s - long["stem"].start_s == pytest.approx(
        2.0 * (short["branch_05"].start_s - short["stem"].start_s), rel=1e-3
    )


def test_elements_are_invisible_before_start_and_stationary_after_completion():
    art = build_vine_elements(approved_flowering_vine())
    windows = plan_windows(art.elements, GrowthTiming())
    end = completion_time(windows)
    shape = (art.spec.canvas_height, art.spec.canvas_width)
    for e in art.elements:
        start = windows[e.element_id].start_s
        before = pose_elements([e], windows, start - 0.01)[0]
        assert _alpha_pixels(before.render(shape)) == 0
    final = pose_elements(art.elements, windows, end)
    later = pose_elements(art.elements, windows, end + 3.0)
    assert np.array_equal(render_vine(art.spec, final), render_vine(art.spec, later))


def test_partial_path_draws_fraction_of_arc_length():
    path = PathElement(
        element_id="line", kind="branch", z_order=1, anchor_xy=(10.0, 50.0),
        points=np.array([(10.0, 50.0), (210.0, 50.0)]),
        core_widths=[1], soft_widths=[1],
        soft_color=(0, 255, 0, 255), core_color=(0, 255, 0, 255),
        growth=0.5,
    )
    rgba = path.render((100, 300))
    cols = np.nonzero(rgba[:, :, 3].any(axis=0))[0]
    assert cols.max() == pytest.approx(110, abs=2)


def test_zero_scale_leaf_and_flower_render_nothing():
    art = build_vine_elements(approved_flowering_vine())
    shape = (art.spec.canvas_height, art.spec.canvas_width)
    for e in art.elements:
        if e.kind in ("leaf", "flower"):
            assert _alpha_pixels(dataclasses.replace(e, scale=0.0).render(shape)) == 0


def test_flower_pop_in_overshoots_then_settles_exactly():
    peak = max(ease_out_back(p) for p in np.linspace(0.0, 1.0, 2001))
    assert 1.03 < peak < 1.10
    assert ease_out_back(1.0) == pytest.approx(1.0, abs=1e-12)


def test_texture_edge_mask_keeps_partial_frames_consistent_with_final_frame():
    spec = approved_flowering_vine()
    art = build_vine_elements(spec)
    mask = texture_edge_mask(spec, art.elements)
    default = render_vine(spec, art.elements)
    assert np.array_equal(render_vine(spec, art.elements, edge_mask=mask), default)
