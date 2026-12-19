from sentinel.eval.build_golden import build


def test_golden_is_deterministic():
    a = build("clear_eo")
    b = build("clear_eo")
    assert a == b
    assert len(a) == 64  # 4 seeds x 16 frames


def test_golden_frames_carry_distractor_zones():
    frames = build("infrared_thermal")
    assert all(len(f["distractor_zones"]) == 2 for f in frames)
    assert all(f["scenario"] == "infrared_thermal" for f in frames)


def test_golden_frame_ids_unique():
    frames = build("seasonal_shift")
    assert len({f["frame_id"] for f in frames}) == len(frames)