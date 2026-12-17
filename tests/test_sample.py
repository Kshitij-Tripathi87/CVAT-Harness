import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from gateway.stages import ChromaSegmenter, ColourBaseline
from harness.sample import run


class Sample(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_300_frame_regression(self):
        first = run(self.root / "baseline", provider=ColourBaseline())
        second = run(self.root / "chroma")
        self.assertEqual(first["baseline"]["metrics"]["0.75"]["fn"], 16)
        self.assertEqual(first["review"], 549)
        self.assertEqual(first["source_plan"]["inputs"]["request"]["source_sha256"],
                         second["source_plan"]["inputs"]["request"]["source_sha256"])
        self.assertEqual(second["pixel_exact_predictions"], 565)
        self.assertEqual(second["review"], 565)
        self.assertEqual(second["baseline"]["metrics"]["0.75"]["fn"], 0)
        self.assertEqual(second["baseline"]["metrics"]["0.75"]["fp"], 0)
        self.assertEqual(second["auto_accepted"], 0)
        self.assertEqual(second["cvat_writes"], 0)
        xml = ET.parse(self.root / "chroma" / "annotations.xml")
        with ZipFile(self.root / "chroma" / "images.zip") as archive:
            self.assertEqual(archive.namelist(), [x.get("name") for x in xml.findall("image")])
        self.assertEqual(len(xml.findall("image/mask")), 565)

    def test_interrupted_resume(self):
        provider = ChromaSegmenter()
        original = provider.segment
        calls = 0

        def fail_on_fourth(image):
            nonlocal calls
            calls += 1
            if calls == 4:
                raise InterruptedError
            return original(image)

        with patch.object(provider, "segment", side_effect=fail_on_fourth):
            with self.assertRaises(InterruptedError):
                run(self.root, 10, provider)
        self.assertFalse((self.root / "report.json").exists())
        resumed = run(self.root, 10)
        self.assertEqual(resumed["checkpoint_hits"], 3)
        self.assertEqual(resumed["xml_sha256"], run(self.root / "fresh", 10)["xml_sha256"])
        self.assertEqual(run(self.root, 10)["checkpoint_hits"], 10)

    def test_existing_output_protected(self):
        path = self.root / "annotations.xml"
        path.write_bytes(b"existing")
        with self.assertRaises(ValueError):
            run(self.root, 2)
        self.assertEqual(path.read_bytes(), b"existing")

    def test_changed_frame_blocked(self):
        run(self.root, 2)
        (self.root / "images" / "000000.png").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            run(self.root, 2)

    def test_provider_revision_and_scope(self):
        run(self.root, 2)
        with self.assertRaises(ValueError):
            run(self.root, 2, ColourBaseline())
        profile = json.loads(Path("profiles/synthetic.example.json").read_text())
        profile["project"] = "other"
        local = self.root / "private.json"
        local.write_text(json.dumps(profile))
        with patch.dict("os.environ", PROFILE_PATH=str(local)):
            with self.assertRaises(ValueError):
                run(self.root, 2)
