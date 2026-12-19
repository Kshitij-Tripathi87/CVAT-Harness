from sentinel.eval.harness import box_iou, center_in_zone, evaluate_run, render_markdown


def frame(fid, objs, scenario="clear_eo", zones=(), idx=0):
    return {"frame_id": fid, "scenario": scenario, "frame_idx": idx, "objects": objs,
            "distractor_zones": list(zones)}


def obj(label="person", bbox=(10, 10, 20, 20), track="t1"):
    return {"label": label, "bbox": list(bbox), "track_id": track}


def test_box_iou_identity_and_disjoint():
    assert box_iou([0, 0, 10, 10], [0, 0, 10, 10]) == 1.0
    assert box_iou([0, 0, 10, 10], [20, 20, 30, 30]) == 0.0


def test_center_in_zone():
    assert center_in_zone([0, 0, 10, 10], [0, 0, 20, 20])
    assert not center_in_zone([50, 50, 60, 60], [0, 0, 20, 20])


def test_perfect_prediction():
    gt = {"frames": [frame("f0", [obj()])]}
    pred = {"frames": [frame("f0", [obj()])], "runtime_sec_per_frame": 0.1}
    r = evaluate_run(gt, pred)
    m = r["scenarios"]["clear_eo"]
    assert (m["precision_50"], m["recall_50"], m["f1_75_tight"]) == (1.0, 1.0, 1.0)
    assert m["distractor_fp"] == 0 and m["id_switches"] == 0


def test_loose_box_fails_tight_but_passes_50():
    gt = {"frames": [frame("f0", [obj(bbox=(10, 10, 30, 30))])]}
    pred = {"frames": [frame("f0", [obj(bbox=(10, 10, 24, 30))])]}  # IoU ~ 0.58
    m = evaluate_run(gt, pred)["scenarios"]["clear_eo"]
    assert m["precision_50"] == 1.0 and m["f1_75_tight"] == 0.0


def test_distractor_phantom_counted():
    gt = {"frames": [frame("f0", [], zones=[(0, 0, 100, 100)])]}
    pred = {"frames": [frame("f0", [obj(bbox=(10, 10, 20, 20))])]}
    assert evaluate_run(gt, pred)["scenarios"]["clear_eo"]["distractor_fp"] == 1


def test_id_switch_detected():
    gt = {"frames": [frame("f0", [obj(track="g1")], idx=0), frame("f1", [obj(track="g1")], idx=1)]}
    pred = {"frames": [frame("f0", [obj(track="p1")], idx=0), frame("f1", [obj(track="p2")], idx=1)]}
    assert evaluate_run(gt, pred)["scenarios"]["clear_eo"]["id_switches"] == 1


def test_class_mismatch_never_matches():
    gt = {"frames": [frame("f0", [obj(label="person")])]}
    pred = {"frames": [frame("f0", [obj(label="vessel")])]}
    m = evaluate_run(gt, pred)["scenarios"]["clear_eo"]
    assert m["precision_50"] == 0.0 and m["recall_50"] == 0.0


def test_markdown_renders():
    gt = {"frames": [frame("f0", [obj()])]}
    pred = {"frames": [frame("f0", [obj()])]}
    md = render_markdown({"baseline": evaluate_run(gt, pred)})
    assert "| baseline | clear_eo |" in md and "1.000" in md