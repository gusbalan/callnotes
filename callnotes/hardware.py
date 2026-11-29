"""Perfil de hardware: escolhe os modelos padrão de acordo com a máquina.

| Perfil       | Critério                                   | Transcrição     | Modelo de texto        |
|--------------|--------------------------------------------|-----------------|------------------------|
| gpu          | GPU Vulkan com >= 6 GB de VRAM             | large-v3-turbo  | qwen3-4b (na GPU)      |
| workstation  | sem GPU, >= 28 GB de RAM e >= 6 núcleos    | large-v3-turbo  | qwen3-30b-a3b (CPU)    |
| notebook     | o resto                                    | small           | qwen3-4b (CPU)         |
"""
from __future__ import annotations

import logging
import os
import platform
import re
import subprocess
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path

log = logging.getLogger(__name__)

_DEVICE_RE = re.compile(r"^\s*(Vulkan\d+):\s*(.+?)\s*\((\d+)\s*MiB,\s*(\d+)\s*MiB free\)", re.M)


@dataclass
class GpuInfo:
    id: str
    name: str
    vram_mb: int
    free_mb: int


@dataclass
class Hardware:
    cpu: str
    physical_cores: int
    logical_cores: int
    ram_gb: float
    gpus: list[GpuInfo] = field(default_factory=list)

    @property
    def best_gpu(self) -> GpuInfo | None:
        return max(self.gpus, key=lambda g: g.vram_mb, default=None)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["profile"] = profile(self)
        return d


def parse_vulkan_devices(text: str) -> list[GpuInfo]:
    return [GpuInfo(m.group(1), m.group(2), int(m.group(3)), int(m.group(4)))
            for m in _DEVICE_RE.finditer(text or "")]


def list_vulkan_gpus(server_exe: Path | None) -> list[GpuInfo]:
    """Pergunta ao llama-server (build Vulkan) quais GPUs ele enxerga."""
    if not server_exe or not Path(server_exe).is_file():
        return []
    try:
        out = subprocess.run([str(server_exe), "--list-devices"], capture_output=True, text=True,
                             timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return parse_vulkan_devices(out.stdout + out.stderr)
    except Exception:
        log.warning("Não consegui listar as GPUs Vulkan", exc_info=True)
        return []


def _cpu_name() -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
    except Exception:
        return platform.processor() or "desconhecida"


@lru_cache(maxsize=1)
def detect(server_exe: str | None = None) -> Hardware:
    import psutil

    return Hardware(cpu=_cpu_name(),
                    physical_cores=psutil.cpu_count(logical=False) or (os.cpu_count() or 2) // 2,
                    logical_cores=os.cpu_count() or 2,
                    ram_gb=round(psutil.virtual_memory().total / 2**30, 1),
                    gpus=list_vulkan_gpus(Path(server_exe)) if server_exe else [])


def profile(hw: Hardware) -> str:
    """Medido no Xeon E5-2666 v3 + RX 6600M (bench de 29/11/2026): o Qwen3-4B 100% na GPU
    analisa ~3x mais rápido que o 30B-A3B (que só cabe com os especialistas na RAM) e com
    qualidade equivalente. O 30B só compensa em máquinas sem GPU e com muita RAM."""
    gpu = hw.best_gpu
    if gpu and gpu.vram_mb >= 6000:
        return "gpu"
    if hw.ram_gb >= 28 and hw.physical_cores >= 6:
        return "workstation"
    return "notebook"


PROFILE_MODELS = {
    "workstation": {"whisper": "large-v3-turbo", "llm": "qwen3-30b-a3b"},
    "gpu": {"whisper": "large-v3-turbo", "llm": "qwen3-4b"},
    "notebook": {"whisper": "small", "llm": "qwen3-4b"},
}
