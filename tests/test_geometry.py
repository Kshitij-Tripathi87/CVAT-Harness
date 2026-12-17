from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np

from gateway.stages import gpu_slot
from harness.geometry import decode, encode, tight_box, validate_shape


class Geometry(TestCase):
    def test_disconnected_visible_extent(self):
        pixels = np.array([[1, 0, 0], [0, 0, 1]], dtype=bool)
        self.assertEqual(encode(pixels), [0, 1, 4, 1, 0, 0, 2, 1])
        self.assertEqual(tight_box(pixels), [0, 0, 3, 2])
        np.testing.assert_array_equal(decode(encode(pixels), 3, 2), pixels)

    def test_untrusted_rle(self):
        for points in ([0, 1e20, 0, 0, 0, 0], [0, 2, 0, 0, 0, 0],
                       [0, -1, 0, 0, 0, 0], [0, 0.5, 0, 0, 0, 0], [0, 1, 2, 0, 2, 0],
                       [0, True, 0, 0, 0, 0], [0, 0, 1, 0, 0, 0, 0]):
            with self.assertRaises(ValueError):
                decode(points, 2, 2)
        with self.assertRaises(ValueError):
            decode([0, 1, 0, 0, 0, 0], 10**6, 10**6)

    def test_empty_mask(self):
        with self.assertRaises(ValueError):
            encode(np.zeros((2, 2), dtype=bool))

    def test_polygon_topology(self):
        for points in ([0, 0, 2, 2, 0, 2, 2, 0], [0, 0, 2, 0, 1, 0, 1, 2],
                       [0, 0, 1, 1, 2, 2], [0, 0, 2, 1, 2, 3], [0, 0, 0, 0, 1, 1]):
            with self.assertRaises(ValueError):
                validate_shape("polygon", points, 2, 2)
        self.assertEqual(validate_shape("polygon", [0, 0, 2, 0, 1, 1, 2, 2, 0, 2], 2, 2),
                         [0, 0, 2, 2])

    def test_rectangle(self):
        for pts in ([0, 0, 0, 1], [0, 0, float("nan"), 1], [0, 0, 1, -1]):
            with self.assertRaises(ValueError):
                validate_shape("rectangle", pts, 1, 1)
        self.assertEqual(validate_shape("rectangle", [0, 0, 1, 1], 1, 1), [0, 0, 1, 1])


class Admission(TestCase):
    def test_exclusion_and_release_after_oom(self):
        path = Path(self.enterContext(TemporaryDirectory()))

        def slot(budget):
            return gpu_slot(path, 0, budget, lambda _: {"total_mib": 24576, "free_mib": 8192})

        with self.assertRaises(MemoryError):
            with slot(6200):
                self.fail("over budget")
        with self.assertRaisesRegex(MemoryError, "provider"):
            with slot(6144):
                with self.assertRaises(BlockingIOError):
                    with slot(100):
                        self.fail("double admission")
                raise MemoryError("provider")
        with slot(500):
            pass

    def test_larger_device_still_capped(self):
        path = Path(self.enterContext(TemporaryDirectory()))
        with self.assertRaises(MemoryError):
            with gpu_slot(path, 0, 24000, lambda _: {"total_mib": 49152, "free_mib": 49152}):
                self.fail("24 GiB cap ignored")
