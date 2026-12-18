import pytest

from sentinel.vision.tracker import Tracker
import numpy as np


def det(x, y, w=10, h=10, label="person"):
    return {"label": label, "xyxy": (x, y, x + w, y + h)}


def emb(x):
    v = np.zeros(8)
    v[x] = 1.0
    return v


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
    # With the lost pool disabled, a gap past max_gap ends the identity.
    t = Tracker(max_gap=1, lost_pool=0)
    tid = t.step(0, [det(10, 10)])[0]["track_id"]
    t.step(1, [])
    t.step(2, [])
    new = t.step(3, [det(10, 10)])
    assert new[0]["track_id"] != tid


def test_gap_recovered_but_different_appearance_is_not():
    # The pool keeps the identity across the gap, but a conflicting
    # appearance is not forced onto the old track.
    t = Tracker(max_gap=1, lost_pool=8)
    tid = t.step(0, [dict(det(10, 10), embedding=emb(0))])[0]["track_id"]
    for f in (1, 2):
        t.step(f, [])
    other = t.step(3, [dict(det(10, 10), embedding=emb(7))])[0]["track_id"]
    assert other != tid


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


# Appearance + mask re-identification -------------------------------------
def test_appearance_decides_identity_at_crossing():
    """Same-class objects cross; only appearance tells them apart."""
    t = Tracker()
    a = t.step(0, [dict(det(10, 10), embedding=emb(0)), dict(det(90, 10), embedding=emb(1))])
    # after crossing, positions swapped: appearance must keep identities
    b = t.step(1, [dict(det(90, 10), embedding=emb(1)), dict(det(10, 10), embedding=emb(0))])
    pair0 = next(o for o in b if o["xyxy"] == (10, 10, 20, 20))
    pair1 = next(o for o in b if o["xyxy"] == (90, 10, 100, 20))
    first0 = next(o for o in a if o["xyxy"] == (10, 10, 20, 20))
    first1 = next(o for o in a if o["xyxy"] == (90, 10, 100, 20))
    assert pair0["track_id"] == first0["track_id"]
    assert pair1["track_id"] == first1["track_id"]


def test_recovery_from_lost_pool_after_gap():
    t = Tracker(max_gap=1, lost_pool=8)
    tid = t.step(0, [dict(det(10, 10), embedding=emb(0))])[0]["track_id"]
    for f in (1, 2, 3):  # longer than max_gap: track moves to the lost pool
        t.step(f, [])
    back = t.step(4, [dict(det(10, 10), embedding=emb(0))])
    assert back[0]["track_id"] == tid  # identity recovered, not a new id


def test_lost_pool_is_bounded():
    t = Tracker(max_gap=0, lost_pool=2)
    for i in range(5):
        t.step(i, [dict(det(i * 100, 10), embedding=emb(i))])
    assert len(t.lost) <= 2


def test_ambiguous_reappearance_is_flagged_for_review():
    t = Tracker()
    t.step(0, [dict(det(10, 10), embedding=emb(0)), dict(det(30, 10), embedding=emb(0))])
    t.step(1, [])
    t.step(2, [])
    out = t.step(3, [dict(det(20, 10), embedding=emb(0))])  # equidistant twins
    assert out[0].get("ambiguous") is True


def test_mask_overlap_contributes_to_assignment():
    t = Tracker()
    mask_a = np.zeros((40, 40), bool)
    mask_a[5:15, 5:15] = True
    mask_b = np.zeros((40, 40), bool)
    mask_b[5:15, 25:35] = True
    t.step(0, [dict(det(5, 5), mask=mask_a), dict(det(25, 5), mask=mask_b)])
    # candidates swap positions but masks follow the objects
    out = t.step(1, [dict(det(25, 5), mask=mask_b), dict(det(5, 5), mask=mask_a)])
    assert {o["track_id"] for o in out} == {"t1", "t2"}


def test_motion_only_behavior_is_unchanged_without_extras():
    t = Tracker()
    assert [o["track_id"] for o in t.step(0, [det(10, 10)])] == ["t1"]
    assert [o["track_id"] for o in t.step(1, [det(12, 12)])] == ["t1"]
    assert "ambiguous" not in t.step(2, [det(14, 14)])[0]