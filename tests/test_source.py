import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from harness.planning import load_profile
from spikes.source import fingerprint


class SourceInventory(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.profile = load_profile()
        self.data = self.root / self.profile.data_directory
        self.data.mkdir()
        (self.data / "one").write_bytes(b"1")
        (self.data / "two").write_bytes(b"2")

    def inventory(self, files, project="synthetic"):
        (self.data / "source.json").write_text(json.dumps({
            "organization": "local", "project": project, "files": files,
        }))
        return fingerprint(self.root, self.profile, "sequence", "rgb")

    def test_order_and_content_bound(self):
        request = self.inventory(["one", "two"])
        self.assertEqual(request.frame_count, 2)
        self.assertEqual(request, self.inventory(["one", "two"]))
        self.assertNotEqual(request, self.inventory(["two", "one"]))
        (self.data / "two").write_bytes(b"changed")
        self.assertNotEqual(request, self.inventory(["one", "two"]))
        self.assertNotIn("one", request.model_dump_json())

    def test_wrong_project_or_invalid_paths(self):
        with self.assertRaises(ValueError):
            self.inventory(["one"], "other")
        for files in ([], ["one", "one"], ["../one"], ["source.json"], ["/etc/passwd"]):
            with self.assertRaises(ValueError):
                self.inventory(files)

    def test_frame_symlink(self):
        (self.data / "link").symlink_to(self.data / "one")
        with self.assertRaises(OSError):
            self.inventory(["link"])
