from hashlib import sha256
import json
import sqlite3
from unittest.mock import Mock

import numpy as np
from PIL import Image
import pytest

from sentinel.agent.portable_worker import TOOL, mask_geometry, review_frame, run
from sentinel.vision.portable_sam3 import PortableSam3, Sam3CheckpointPin
from sentinel.vision.sam3_backend import Sam3BackendError, Sam3TrackedFrame, Sam3TrackedObject


MODEL = "e" * 64
REQUEST = {"tool": TOOL, "label": "printed cube"}


@pytest.fixture
def manifest(tmp_path):
    frames = []
    for i in range(3):
        name = f"f{i}.jpg"
        p = tmp_path / name
        Image.new("RGB", (32, 24), (i, 0, 0)).save(p)
        frames.append({"file": name, "sha256": sha256(p.read_bytes()).hexdigest()})
    p = tmp_path / "manifest.json"
    p.write_text(json.dumps({"version": 1, "job": "cube", "label": "printed cube",
                             "source_policy": "approved_public_inspection", "frames": frames}))
    return p


class FixtureBackend:
    checkpoint_digest = MODEL

    def __init__(self, changed=False, short=False):
        self.changed, self.short = changed, short

    def stream(self, directory, label):
        assert len(list(directory.glob("*.jpg"))) == 3
        for i in range(2 if self.short else 3):
            mask = np.zeros((1, 24, 32), bool)
            mask[0, 3:12, 4+i:14+i] = True
            if self.changed:
                mask[0, 0, 0] = True
            yield i, np.array([7]), mask


def test_mask_roundtrip_and_holes():
    mask = np.zeros((24, 32), bool)
    mask[2:18, 5:20] = True
    geom = mask_geometry(mask)
    assert geom["bbox_xyxy"] == [5, 2, 20, 18]
    assert geom["polygon"] is not None
    mask[5:8, 7:10] = False
    geom = mask_geometry(mask)
    assert geom["polygon"] is None
    counts = geom["mask"]["counts"]
    restored = np.repeat(np.arange(len(counts)) % 2, counts).reshape(mask.shape)
    assert np.array_equal(restored, mask)


def test_pause_then_replay(manifest):
    journal = manifest.parent / "run.db"
    calls = iter([False, True])
    result = run(manifest, journal, REQUEST, FixtureBackend, MODEL, stop=lambda: next(calls))
    assert result == {"state": "paused", "frames": 1, "saved_to_cvat": False}
    result = run(manifest, journal, REQUEST, FixtureBackend, MODEL)
    assert result["state"] == "preview_ready" and result["frames"] == 3
    with sqlite3.connect(journal) as db:
        entries = [json.loads(r[0]) for r in db.execute("SELECT result FROM portable_frames ORDER BY idx")]
    assert all(e["proposals"][0]["track_id"] == "sam3-7" for e in entries)
    assert all(e["state"] == "review_required" for e in entries)
    assert all(not e["coverage_verified"] for e in entries)
    factory = Mock()
    run(manifest, journal, REQUEST, factory, MODEL)
    factory.assert_not_called()


def test_divergent_replay_holds(manifest):
    journal = manifest.parent / "run.db"
    calls = iter([False, True])
    run(manifest, journal, REQUEST, FixtureBackend, MODEL, stop=lambda: next(calls))
    with pytest.raises(ValueError, match="Replay diverged"):
        run(manifest, journal, REQUEST, lambda: FixtureBackend(changed=True), MODEL)
    with pytest.raises(ValueError, match="Divergent replay"):
        run(manifest, journal, REQUEST, FixtureBackend, MODEL)


def test_missing_frame_never_ready(manifest):
    with pytest.raises(ValueError, match="every frame"):
        run(manifest, manifest.parent / "r.db", REQUEST, lambda: FixtureBackend(short=True), MODEL)


@pytest.mark.parametrize("request_data", [
    {"tool": "write_cvat", "label": "printed cube"},
    {"tool": TOOL, "label": "other"},
    {"tool": TOOL, "label": "printed cube", "path": "/tmp"},
])
def test_unapproved_tools_rejected(manifest, request_data):
    factory = Mock()
    with pytest.raises(ValueError):
        run(manifest, manifest.parent / "r.db", request_data, factory, MODEL)
    factory.assert_not_called()


def test_tampered_frame_refused(manifest):
    (manifest.parent / "f1.jpg").write_bytes(b"tampered")
    factory = Mock()
    with pytest.raises(ValueError, match="digest"):
        run(manifest, manifest.parent / "r.db", REQUEST, factory, MODEL)
    factory.assert_not_called()


def test_mask_contract_and_empty():
    empty = review_frame(0, np.array([], dtype=int), np.zeros((0, 24, 32), bool),
                         (32, 24), MODEL, "cube")
    assert empty["reason"] == "no_independent_coverage"
    with pytest.raises(ValueError):
        review_frame(0, np.array([1]), np.zeros((1, 32, 24), bool), (32, 24), MODEL, "cube")
    with pytest.raises(ValueError):
        review_frame(0, np.array([1, 1]), np.zeros((2, 24, 32), bool), (32, 24), MODEL, "cube")


def test_sam3_adapter_contract_and_close(tmp_path):
    Image.new("RGB", (32, 24)).save(tmp_path / "000000.jpg")
    backend = Mock()
    def stream(*args, **kwargs):
        yield Sam3TrackedFrame(0, (Sam3TrackedObject(7, (0,0,32,24), .9, np.ones((24,32), bool)),))
        yield Sam3TrackedFrame(1, ())
    backend.track_window.side_effect = stream
    result = list(PortableSam3(backend, MODEL).stream(tmp_path, "printed cube"))
    assert result[0][1].tolist() == [7]
    assert result[1][2].shape == (0,24,32)
    backend.close.assert_called_once()
    assert backend.track_window.call_args.kwargs == {"frame_count": 1, "text_prompt": "printed cube"}


def test_checkpoint_digest_before_cuda(tmp_path):
    model = tmp_path / "model.pt"
    model.write_bytes(b"bad")
    pin = Sam3CheckpointPin("sam3.1", "sam3.1", model, MODEL, "a"*40, "licence-1", True)
    with pytest.raises(Sam3BackendError, match="SHA-256"):
        PortableSam3.load(pin)


def test_exclusive_journal_lock(manifest):
    import fcntl
    journal = manifest.parent / "run.db"
    with journal.with_suffix(".db.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError, match="already owned"):
            run(manifest, journal, REQUEST, FixtureBackend, MODEL)
