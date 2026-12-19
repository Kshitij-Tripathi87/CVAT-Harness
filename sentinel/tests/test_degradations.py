import numpy as np

from sentinel.eval.degradations import apply_ladder


def test_severity_monotonic():
    rng = np.random.default_rng(0)
    img = rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)
    prev_var = None
    for sev in (1, 2, 3, 4):
        out = apply_ladder(img, sev)
        assert out.shape == img.shape and out.dtype == np.uint8
        var = float(np.var(out))
        if prev_var is not None:
            assert var < prev_var + 1e-6  # degradation reduces variance
        prev_var = var


def test_deterministic_severity():
    img = np.full((32, 32, 3), 120, np.uint8)
    a = apply_ladder(img, 3)
    b = apply_ladder(img, 3)
    assert np.array_equal(a, b)