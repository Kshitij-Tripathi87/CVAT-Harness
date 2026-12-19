import pytest

from sentinel.eval.manifest import SplitManifest, _assert_disjoint, build_manifest


def test_split_is_deterministic_and_disjoint():
    ids = [f"scene-{i:03d}" for i in range(20)]
    a = build_manifest(ids)
    b = build_manifest(list(reversed(ids)))
    assert a.to_json() == b.to_json()
    everything = sum(a.splits.values(), [])
    assert sorted(everything) == sorted(ids)
    assert a.digest() == b.digest()


def test_no_scene_crosses_splits():
    m = build_manifest([f"s{i}" for i in range(10)])
    seen = set()
    for split in m.splits.values():
        for s in split:
            assert s not in seen
            seen.add(s)


def test_leak_is_rejected():
    with pytest.raises(ValueError, match="leak"):
        _assert_disjoint({"train": ["a", "b"], "test": ["b", "c"]})


def test_duplicates_rejected():
    with pytest.raises(ValueError):
        build_manifest(["a", "a", "b"])


def test_roundtrip(tmp_path):
    m = build_manifest([f"s{i}" for i in range(6)])
    p = tmp_path / "manifest.json"
    m.save(p)
    assert SplitManifest.load(p).digest() == m.digest()