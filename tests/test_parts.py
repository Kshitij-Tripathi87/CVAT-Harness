"""CPU integration tests use newly optimized weights. No checkpoint or frames in git."""

from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np


@unittest.skipUnless(
    all(find_spec(m) for m in ("torch", "safetensors", "scipy", "cvat_sdk")),
    "requires deploy/model-requirements.txt",
)
class Learned(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from gateway.train_parts import train
        from gateway.parts import restore

        cls.folder = TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        target = Path(cls.folder.name) / "model"
        cls.record = train(target)
        cls.path = target / "parts.safetensors"
        cls.model = restore(cls.path, cls.record["sha256"])

    def test_optimization_and_integrity(self):
        from gateway.parts import restore

        history = self.record["validation_loss"]
        for key in ("mask", "box", "link"):
            self.assertLess(history[-1][key], history[0][key] * 0.2)
        with self.assertRaises(ValueError):
            restore(self.path, "0" * 64)

    def test_image_dependent(self):
        image = np.full((80, 100, 3), 45, np.uint8)
        self.assertEqual(self.model.predict(image), [])
        image[12:39, 22:50] = [36, 165, 219]
        (d,) = self.model.predict(image)
        self.assertEqual(d["label"], "insert")
        self.assertEqual(d["xyxy"], [22, 12, 50, 39])
        (shifted,) = self.model.predict(np.roll(image, 13, axis=1))
        self.assertEqual(shifted["xyxy"], [35, 12, 63, 39])
        self.assertNotEqual(d["points"], shifted["points"])

    def test_track_crossing_and_gap(self):
        from gateway.temporal import Tracker

        def box(x):
            return dict(label="washer", xyxy=[x, 0, x + 20, 20])

        tracker = Tracker(self.model)
        for frame in range(9):
            objects = [box(frame * 5), box(39 - frame * 5)]
            if frame % 2:
                objects.reverse()
            result = tracker.step(frame, objects)
            self.assertEqual(
                [d["track"] for d in result], [2, 1] if frame % 2 else [1, 2]
            )
        tracker.step(9, [])
        tracker.step(10, [])
        self.assertEqual(tracker.step(11, [box(55)])[0]["track"], 1)
        for i in range(12, 15):
            tracker.step(i, [])
        self.assertNotEqual(tracker.step(15, [box(75)])[0]["track"], 1)
        with self.assertRaises(ValueError):
            tracker.step(15, [])

    def test_disappearance_flags(self):
        from spikes.review_parts import proposals, verify

        data = [
            dict(
                frame=i,
                detections=[
                    dict(label="washer", track=1, points=None, xyxy=[1, 2, 5, 6])
                ]
                if i in (0, 2)
                else [],
            )
            for i in range(5)
        ]
        tracks = proposals(data, dict(washer=2))["tracks"]
        self.assertEqual(
            [(s["frame"], s["outside"]) for s in tracks[0]["shapes"]],
            [(0, False), (1, True), (2, False), (3, True)],
        )
        changed = dict(tracks[0], id=1, source="manual")
        with self.assertRaises(ValueError):
            verify(dict(tracks=[changed], shapes=[], tags=[]), "tracks", tracks)

    def test_frozen_sequence(self):
        from gateway.temporal import Tracker
        from harness.sample import scene
        from harness.geometry import encode
        from eval.parts import score

        tracker = Tracker(self.model)
        labels = {"1": "washer", "2": "insert"}
        reference = []
        predictions = []
        for i in range(300):
            rgb, masks = scene(i)
            detections = tracker.step(i, self.model.predict(rgb))
            predictions.append(dict(frame=i, detections=detections))
            for k, label in labels.items():
                if masks[label].any():
                    reference.append(
                        dict(
                            frame=i,
                            label_id=int(k),
                            points=encode(masks[label]),
                            type="mask",
                        )
                    )
        metrics = score(dict(labels=labels), predictions, dict(shapes=reference))
        self.assertEqual(metrics["reference_masks"], 565)
        self.assertGreaterEqual(metrics["boxes"]["0.75"]["tp"], 560)
        self.assertGreaterEqual(metrics["mean_mask_iou"], 0.995)
        self.assertEqual(metrics["tracks"], 13)
        self.assertEqual(metrics["proxy_idf1"], 1.0)
        # An identity split must reduce global IDF1 despite unchanged geometry.
        predictions[17]["detections"][0]["track"] = 9999
        changed = score(dict(labels=labels), predictions, dict(shapes=reference))
        self.assertLess(changed["proxy_idf1"], 1.0)
        self.assertEqual(len(changed["id_switches"]), 2)
