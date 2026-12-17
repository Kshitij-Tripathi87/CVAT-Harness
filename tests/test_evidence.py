import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, Mock

from eval.baseline import evaluate, iou
from gateway.artifacts import verify
from harness.planning import load_profile
from spikes import cvat, gpu


def pairs():
    return json.loads(Path("tests/synthetic.json").read_text())


class Regression(TestCase):
    def test_frozen_example(self):
        report = evaluate(pairs())
        self.assertEqual(report["inputs_sha256"],
                         "544cb550d500bcbf446b8d80eb043375bd35692c37ca679ce1536c18c70aba0e")
        self.assertEqual(report["metrics"]["0.5"], {
            "tp": 2, "fp": 3, "fn": 2, "precision": 0.4, "recall": 0.5, "median_matched_iou": 0.8})
        self.assertEqual(report["metrics"]["0.75"], {
            "tp": 1, "fp": 4, "fn": 3, "precision": 0.2, "recall": 0.25, "median_matched_iou": 1.0})
        self.assertFalse(report["qualified_for_acceptance"])

    def test_denominators(self):
        self.assertIsNone(evaluate([pairs()[2]])["metrics"]["0.5"]["precision"])
        self.assertIsNone(evaluate([pairs()[3]])["metrics"]["0.5"]["recall"])

    def test_no_duplicate_frames(self):
        for invalid in ([], pairs() * 2):
            with self.assertRaises(ValueError):
                evaluate(invalid)

    def test_half_open(self):
        self.assertEqual(iou([0, 0, 1, 1], [1, 0, 2, 1]), 0)
        self.assertEqual(iou([0, 0, 1, 1], [0, 0, 1, 1]), 1)

    def test_bad_geometry(self):
        for box in ([0, 0, 33, 1], [1, 1, 1, 1], [0, 0, float("nan"), 1], [-1, 0, 1, 1]):
            data = pairs()
            data[0]["reference"][0]["xyxy"] = box
            with self.assertRaises(ValueError):
                evaluate(data)


class Probes(TestCase):
    def test_no_models(self):
        with self.assertRaises(ValueError):
            verify(load_profile(), Path("/weights"))

    def test_model_hash_and_symlink(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = load_profile().model_copy(update={"models": {"model": hashlib.sha256(b"x").hexdigest()}})
            path = root / "model"
            path.write_bytes(b"x")
            self.assertEqual(verify(profile, root)["verified_files"], 1)
            path.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                verify(profile, root)
            path.unlink()
            (root / "other").write_bytes(b"x")
            path.symlink_to(root / "other")
            with self.assertRaises(OSError):
                verify(profile, root)

    @patch("spikes.gpu.time.sleep")
    @patch("spikes.gpu.subprocess.run")
    def test_reserve(self, run, sleep):
        run.side_effect = [Mock(stdout="GPU, 1, 24576, 6000, 18576"),
                           Mock(stdout="GPU, 1, 24576, 23576, 1000")]
        report = gpu.profile(0, 2, 2048)
        self.assertFalse(report["reserve_preserved"])
        self.assertEqual(report["observed_peak_mib"], 23576)
        self.assertFalse(report["inference_verified"])

    @patch("spikes.cvat.HTTPConnection")
    def test_redirect_rejected(self, connection):
        conn = connection.return_value
        conn.getresponse.return_value.status = 302
        with self.assertRaises(ValueError):
            cvat.inventory()
        conn.request.assert_called_once_with("GET", "/api/server/about", headers={"Accept": "application/vnd.cvat+json"})
        conn.close.assert_called_once()

    @patch("spikes.cvat.HTTPConnection")
    def test_authenticated_media_type(self, connection):
        conn = connection.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"shapes":[]}'
        self.assertEqual(cvat.read("tasks/2/annotations/", "example"), {"shapes": []})
        conn.request.assert_called_once_with(
            "GET", "/api/tasks/2/annotations/",
            headers={"Accept": "application/vnd.cvat+json", "Authorization": "Token example"},
        )

    @patch("spikes.cvat.read")
    def test_redacted_inventory(self, read):
        read.side_effect = [{"version": "2.42.0"}, {"id": 1, "size": 2},
                            {"size": 2, "start_frame": 4, "stop_frame": 5},
                            {"tags": [], "tracks": [], "shapes": [{"label": "sensitive"}]}]
        with patch.dict(os.environ, CVAT_READ_TOKEN="sensitive"):
            report = cvat.inventory(1)
        self.assertNotIn("sensitive", json.dumps(report))
        self.assertFalse(report["writeback_tested"])
        self.assertEqual(report["counts"]["shapes"], 1)
