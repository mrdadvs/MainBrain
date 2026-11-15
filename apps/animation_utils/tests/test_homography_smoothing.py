import numpy as np

from animation_utils.homography_smoothing import SmoothingConfig, smooth_tracking_homographies


def _make_tracking_with_jitter(frame_count: int = 21) -> dict:
    plane_corners = [[100.0, 100.0], [220.0, 100.0], [220.0, 220.0], [100.0, 220.0]]
    surface_polygon = [[80.0, 80.0], [260.0, 80.0], [260.0, 260.0], [80.0, 260.0]]
    frames = []
    for i in range(frame_count):
        jitter = 2.0 * np.sin(i * 1.7) + 0.8 * np.cos(i * 0.9)
        tx = i * 1.2 + jitter
        ty = i * 0.5
        h = [[1.0, 0.0, tx], [0.0, 1.0, ty], [0.0, 0.0, 1.0]]
        reliable = not (9 <= i <= 10)
        frames.append(
            {
                "frame_index": i,
                "homography_plane_to_image": h,
                "confidence": {"reliable": reliable, "status": "ok" if reliable else "low_confidence"},
            }
        )
    return {
        "metadata": {
            "frame_count": frame_count,
            "frame_width": 320,
            "frame_height": 240,
            "reference_frame_index": 0,
            "unreliable_frames": [9, 10],
            "fps": 30.0,
        },
        "annotation": {"plane_corners_px": plane_corners, "surface_polygon_px": surface_polygon},
        "frames": frames,
    }


def test_smoothing_reduces_tx_jitter() -> None:
    tracking = _make_tracking_with_jitter()
    cfg = SmoothingConfig(window_size=5, method="moving_average", discontinuity_threshold_px=9999.0)
    out = smooth_tracking_homographies(tracking, cfg)
    raw_tx = np.array([f["homography_plane_to_image"][0][2] for f in tracking["frames"]], dtype=np.float64)
    sm_tx = np.array([f["homography_plane_to_image"][0][2] for f in out["frames"]], dtype=np.float64)
    # Ignore unreliable region for fair comparison.
    mask = np.ones_like(raw_tx, dtype=bool)
    mask[9:11] = False
    raw_diff_std = float(np.std(np.diff(raw_tx[mask])))
    sm_diff_std = float(np.std(np.diff(sm_tx[mask])))
    assert sm_diff_std < raw_diff_std


def test_unreliable_frames_not_smoothed() -> None:
    tracking = _make_tracking_with_jitter()
    cfg = SmoothingConfig(window_size=5, method="moving_average", discontinuity_threshold_px=9999.0)
    out = smooth_tracking_homographies(tracking, cfg)
    for i in [9, 10]:
        raw = np.array(tracking["frames"][i]["homography_plane_to_image"], dtype=np.float64)
        sm = np.array(out["frames"][i]["homography_plane_to_image"], dtype=np.float64)
        assert np.allclose(raw, sm)
        assert out["frames"][i]["confidence"]["smoothing_status"] == "raw_unmodified"


def test_savgol_path_supported() -> None:
    tracking = _make_tracking_with_jitter()
    cfg = SmoothingConfig(window_size=7, method="savitzky_golay", sg_poly_order=2, discontinuity_threshold_px=9999.0)
    out = smooth_tracking_homographies(tracking, cfg)
    meta = out["metadata"]["smoothing"]
    assert meta["method"] == "savitzky_golay"
    assert meta["window_size"] == 7

