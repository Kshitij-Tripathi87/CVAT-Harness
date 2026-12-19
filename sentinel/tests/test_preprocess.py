import numpy as np

from sentinel.vision.preprocess import route_and_preprocess


def test_raw_frame_never_mutated():
    rng = np.random.default_rng(0)
    raw = rng.integers(0, 255, (48, 64, 3), dtype=np.uint8)
    snapshot = raw.copy()
    out, meta = route_and_preprocess(raw)
    assert np.array_equal(raw, snapshot)
    assert out is not raw and meta.orig_hw == (48, 64)


def test_thermal_uint16_detected_and_converted():
    raw = (np.arange(32 * 32, dtype=np.uint16).reshape(32, 32) * 60)
    out, meta = route_and_preprocess(raw)
    assert meta.detected_scenario == "infrared_thermal"
    assert meta.preprocess_used == "thermal_percentile_stretch"
    assert out.dtype == np.uint8 and out.shape == (32, 32, 3)


def test_foggy_route_by_forced_scenario():
    raw = np.full((32, 32, 3), 200, np.uint8)
    out, meta = route_and_preprocess(raw, forced_scenario="foggy_degraded")
    assert meta.preprocess_used == "clahe_dehaze"
    assert out.shape == raw.shape


def test_constant_frame_does_not_crash_thermal():
    raw = np.full((16, 16), 7, np.uint16)
    out, _ = route_and_preprocess(raw)
    assert out.shape == (16, 16, 3)


def test_invalid_ndim_rejected():
    import pytest

    with pytest.raises(ValueError):
        route_and_preprocess(np.zeros((3, 3, 3, 3), np.uint8))