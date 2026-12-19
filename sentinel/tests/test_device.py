from sentinel.core.device import DeviceProfile, probe_device


def test_probe_returns_consistent_profile():
    p = probe_device()
    assert p.tier in ("T0", "T1", "T2", "T3")
    assert p.cpu_count >= 1
    assert p.disk_free_gb >= 0
    if p.tier == "T0":
        assert not p.cuda
    if p.tier == "T2":
        assert p.cuda and p.vram_gb < 16
    assert set(p.as_dict()) == {"tier", "cpu_count", "ram_gb", "disk_free_gb", "cuda",
                                "vram_gb", "directml", "vlm_runtime", "platform"}


def test_tier_capabilities():
    base = dict(cpu_count=8, ram_gb=16, disk_free_gb=100, cuda=False, vram_gb=0,
                directml=False, vlm_runtime=False, platform="Windows 11")
    cpu = DeviceProfile(tier="T0", **base)
    gpu = DeviceProfile(tier="T2", **{**base, "cuda": True, "vram_gb": 6})
    assert cpu.max_tiles == 1 and not cpu.vlm_recommended
    assert gpu.max_tiles == 4 and gpu.vlm_recommended
    tiny = DeviceProfile(tier="T2", **{**base, "cuda": True, "vram_gb": 2.5})
    assert not tiny.vlm_recommended  # below the 3 GB VLM floor