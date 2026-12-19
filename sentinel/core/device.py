"""Hardware tier probe: the same code must run honestly on any Windows device.

Probing is metadata-only (no model loads). Tiers:
T0 CPU-only, T1 DirectML iGPU, T2 CUDA 4-8 GB, T3 CUDA >= 16 GB.
"""

from __future__ import annotations

import platform
import shutil
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class DeviceProfile:
    tier: str
    cpu_count: int
    ram_gb: float
    disk_free_gb: float
    cuda: bool
    vram_gb: float
    directml: bool
    vlm_runtime: bool
    platform: str

    def as_dict(self) -> dict:
        return asdict(self)

    @property
    def max_tiles(self) -> int:
        return {"T0": 1, "T1": 2, "T2": 4, "T3": 4}[self.tier]

    @property
    def vlm_recommended(self) -> bool:
        return self.tier in ("T2", "T3") and self.vram_gb >= 3.0


def _ram_gb() -> float:
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(stat)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        return round(stat.ullTotalPhys / 1024**3, 1)
    except Exception:
        return 0.0


def _cuda_info() -> tuple[bool, float]:
    try:
        import torch

        if torch.cuda.is_available():
            return True, round(torch.cuda.get_device_properties(0).total_memory / 1024**3, 2)
    except Exception:
        pass
    return False, 0.0


def probe_device() -> DeviceProfile:
    cuda, vram = _cuda_info()
    try:
        import onnxruntime as ort

        directml = "DmlExecutionProvider" in ort.get_available_providers()
    except Exception:
        directml = False
    try:
        import importlib.util

        vlm_runtime = importlib.util.find_spec("ollama") is not None
    except Exception:
        vlm_runtime = False
    free_gb = shutil.disk_usage(".").free / 1024**3
    if cuda and vram >= 16:
        tier = "T3"
    elif cuda:
        tier = "T2"
    elif directml:
        tier = "T1"
    else:
        tier = "T0"
    return DeviceProfile(
        tier=tier,
        cpu_count=__import__("os").cpu_count() or 1,
        ram_gb=_ram_gb(),
        disk_free_gb=round(free_gb, 1),
        cuda=cuda,
        vram_gb=vram,
        directml=directml,
        vlm_runtime=vlm_runtime,
        platform=f"{platform.system()} {platform.release()}",
    )