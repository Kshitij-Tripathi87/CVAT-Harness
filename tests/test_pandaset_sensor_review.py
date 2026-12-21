import gzip
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from eval.pandaset_sensor_review import review_frame, sweep_buffers, timestamps


class SensorReviewTests(unittest.TestCase):
    def test_timestamp_validation(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "timestamps.json"
            path.write_text("[3.25, 3.35]", encoding="utf-8")
            np.testing.assert_allclose(timestamps(path), [3.25, 3.35])
            for values in ([1], [3, 2], [1, 1], [1, float("nan")], [[1], [2]]):
                with self.subTest(values=values):
                    path.write_text(json.dumps(values), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        timestamps(path)

    def test_unrelated_pickle_is_rejected(self):
        with self.assertRaises(ValueError):
            sweep_buffers(gzip.compress(b"N."))

    def test_both_sensors_contribute_to_the_review(self):
        rgb = np.full((1080, 1920, 3), [32, 48, 70], dtype=np.uint8)
        fields = np.zeros((5, 3))
        fields[:2] = [[-10, 10, 55], [0, 0, 0]]
        image, counts = review_frame(rgb, fields, np.array([0, 1, 1]),
                                   np.array([0, 0]), 7, "003", -49.8)
        self.assertEqual(counts, [1, 2])
        np.testing.assert_array_equal(image[110, 30], [32, 48, 70])
        np.testing.assert_array_equal(image[275, 1043], [185, 198, 94])
        np.testing.assert_array_equal(image[275, 1115], [80, 156, 248])
