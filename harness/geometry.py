"""Visible pixels, half-open boxes, and CVAT's inclusive RLE endpoints."""
import math

import numpy as np

MAX_PIXELS = 16_777_216
MAX_RUNS = 262144


def dimensions(width, height):
    if (type(width) is not int or type(height) is not int
            or min(width, height) < 1 or width * height > MAX_PIXELS):
        raise ValueError("unsupported frame dimensions")


def tight_box(mask):
    if mask.ndim != 2 or mask.dtype != np.bool_:
        raise ValueError("expected 2D boolean mask")
    dimensions(mask.shape[1], mask.shape[0])
    rows = np.flatnonzero(mask.any(axis=1))
    cols = np.flatnonzero(mask.any(axis=0))
    if not len(rows):
        raise ValueError("no visible pixels")
    return [int(cols[0]), int(rows[0]), int(cols[-1])+1, int(rows[-1])+1]


def encode(mask):
    x, y, right, bottom = tight_box(mask)
    flat = mask[y:bottom, x:right].ravel()
    switches = flat[1:] != flat[:-1]
    if np.count_nonzero(switches) + 1 + int(flat[0]) > MAX_RUNS:
        raise ValueError("mask exceeds run budget")
    runs = np.diff(np.r_[0, np.flatnonzero(switches)+1, flat.size]).tolist()
    return ([0] if flat[0] else []) + runs + [x, y, right-1, bottom-1]


def decode(points, width, height):
    dimensions(width, height)
    if not 6 <= len(points) <= MAX_RUNS + 4:
        raise ValueError("invalid RLE length")
    if any(type(v) not in (int, float) or not 0 <= v <= MAX_PIXELS or int(v) != v for v in points):
        raise ValueError("invalid RLE integer")
    *runs, x, y, right, bottom = map(int, points)
    if not (x <= right < width and y <= bottom < height):
        raise ValueError("invalid crop")
    if 0 in runs[1:] or sum(runs) != (right-x+1) * (bottom-y+1):
        raise ValueError("invalid RLE span")
    mask = np.zeros((height, width), dtype=bool)
    crop = np.repeat(np.arange(len(runs)) % 2 == 1, runs)
    mask[y:bottom+1, x:right+1] = crop.reshape(bottom-y+1, right-x+1)
    return mask


def _cross(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])


def _intersect(a, b, c, d):
    for axis in (0, 1):
        if max(min(a[axis], b[axis]), min(c[axis], d[axis])) > min(
            max(a[axis], b[axis]), max(c[axis], d[axis])
        ):
            return False
    return (_cross(a, b, c)*_cross(a, b, d) <= 0
            and _cross(c, d, a)*_cross(c, d, b) <= 0)


def validate_shape(kind, points, width, height):
    dimensions(width, height)
    if kind == "mask":
        return tight_box(decode(points, width, height))
    if len(points) % 2 or not 4 <= len(points) <= 512:
        raise ValueError("invalid point count")
    for i, v in enumerate(points):
        if type(v) not in (int, float) or not 0 <= v <= (height if i % 2 else width):
            raise ValueError("coordinate outside frame")
    if kind == "rectangle":
        if len(points) != 4 or points[0] >= points[2] or points[1] >= points[3]:
            raise ValueError("invalid rectangle")
        return list(points)
    if kind != "polygon" or len(points) < 6:
        raise ValueError("unsupported geometry")
    vertices = list(zip(points[::2], points[1::2]))
    n = len(vertices)
    if len(set(vertices)) != n:
        raise ValueError("repeated vertex")
    for i, a in enumerate(vertices):
        b = vertices[(i+1) % n]
        prev = vertices[i-1]
        if _cross(prev, a, b) == 0 and sum((prev[k]-a[k])*(b[k]-a[k]) for k in (0, 1)) > 0:
            raise ValueError("backtracking edge")
        for j in range(i+2, n):
            if i == 0 and j == n-1:
                continue
            if _intersect(a, b, vertices[j], vertices[(j+1) % n]):
                raise ValueError("self intersection")
    if abs(math.fsum(_cross((0, 0), vertices[i-1], v) for i, v in enumerate(vertices))) < 1e-8:
        raise ValueError("degenerate polygon")
    x, y = zip(*vertices)
    return [min(x), min(y), max(x), max(y)]
