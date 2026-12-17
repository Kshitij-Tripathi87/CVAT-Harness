import numpy as np

from sentinel.synth.generator import CLASS_PROFILES, SCENARIO_IDS, generate_scene


def test_deterministic_for_same_seed():
    a = generate_scene("clear_eo", 7, length=5)
    b = generate_scene("clear_eo", 7, length=5)
    assert [f.digest() for f in a] == [f.digest() for f in b]


def test_different_scenarios_differ():
    clear = generate_scene("clear_eo", 1, length=3)[0]
    ir = generate_scene("infrared_thermal", 1, length=3)[0]
    assert clear.image.dtype == np.uint8
    assert ir.image.dtype == np.uint16


def test_objects_within_frame_bounds():
    for scenario in SCENARIO_IDS:
        for frame in generate_scene(scenario, 3, length=4):
            h, w = frame.image.shape[:2]
            for obj in frame.objects:
                x1, y1, x2, y2 = obj.bbox
                assert 0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h


def test_scene_id_is_stable_across_frames():
    frames = generate_scene("foggy_degraded", 5, length=6)
    assert len({f.scene_id for f in frames}) == 1


def test_bad_scenario_and_frame_length():
    import pytest

    with pytest.raises(ValueError):
        generate_scene("nope", 1)
    assert len(generate_scene("clear_eo", 1, length=12)) == 12


def test_class_profiles_are_separable_by_aspect_ratio():
    """Labels must be inferable from shape alone, else the eval is a coin flip."""
    means = {label: (sum(w) / 2) / (sum(h) / 2) for label, (w, h) in CLASS_PROFILES.items()}
    ordered = sorted(means.items(), key=lambda kv: kv[1])
    for (_, a), (_, b) in zip(ordered, ordered[1:]):
        assert b - a > 0.5, f"classes too close by aspect ratio: {ordered}"