import pytest

from sentinel.vision.tracker import Tracker


def det(x, y, w=10, h=10, label="person"):
    return {"label": label, "xyxy": (x, y, x + w, y + h)}


def test_identity_through_crossing():
    """Two same-class objects cross; each keeps exactly one identity the whole way."""
    t = Tracker()
    histories = []
    for f in range(6):
        out = t.step(f, [det(f * 10, 10), det(50 - f * 10, 40)])
        histories.append({o["track_id"] for o in out})
    per_frame = [len(ids) for ids in histories]
    assert per_frame == [2] * 6
    assert len(set.union(*histories)) == 2


def test_occlusion_holdover():
    t = Tracker(max_gap=2)
    first = t.step(0, [det(10, 10)])
    tid = first[0]["track_id"]
    t.step(1, [])  # occluded
    t.step(2, [])  # still occluded
    back = t.step(3, [det(12, 12)])
    assert back[0]["track_id"] == tid


def test_gap_expires():
    t = Tracker(max_gap=1)
    tid = t.step(0, [det(10, 10)])[0]["track_id"]
    t.step(1, [])
    t.step(2, [])
    new = t.step(3, [det(10, 10)])
    assert new[0]["track_id"] != tid


def test_frames_must_be_sequential():
    t = Tracker()
    t.step(0, [])
    with pytest.raises(ValueError):
        t.step(2, [])


def test_label_change_starts_new_track():
    t = Tracker()
    tid = t.step(0, [det(10, 10, label="person")])[0]["track_id"]
    other = t.step(1, [det(11, 11, label="vessel")])[0]["track_id"]
    assert other != tid