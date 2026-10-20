"""Modelos de IA locais: quais são, onde ficam e como obtê-los.

Ordem de busca:
1. caminho explícito no config (transcription.model_path / llm.model_path)
2. <pasta do programa>\\models   (instalador "offline", modelos já embutidos)
3. %LOCALAPPDATA%\\CallNotes\\models   (baixados na primeira execução)

Depois que os modelos estão no disco, nada mais sai do computador.
"""
from __future__ import annotations

import logging
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .config import APP_DIR, PROJECT_DIR

log = logging.getLogger(__name__)

# Transcrição (CTranslate2 / faster-whisper)
WHISPER_REPOS = {
    "base": "Systran/faster-whisper-base",
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
    "large-v3": "Systran/faster-whisper-large-v3",
}
WHISPER_REQUIRED = ["config.json", "model.bin", "tokenizer.json"]
WHISPER_OPTIONAL = ["vocabulary.txt", "vocabulary.json", "preprocessor_config.json"]

# Modelo de linguagem (GGUF / llama.cpp) — instrução em PT-BR, roda em CPU
LLM_MODELS = {
    "qwen3-4b": {   # ~2,5 GB, 8 GB de RAM bastam. Padrão.
        "repo": "unsloth/Qwen3-4B-Instruct-2507-GGUF",
        "file": "Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
    },
    "qwen2.5-7b": {  # ~4,7 GB, melhor texto, pede 16 GB de RAM e é ~2x mais lento
        "repo": "bartowski/Qwen2.5-7B-Instruct-GGUF",
        "file": "Qwen2.5-7B-Instruct-Q4_K_M.gguf",
    },
}

ProgressFn = Callable[[str, int, int], None]  # (rótulo, bytes baixados, total)


@dataclass
class ModelFile:
    label: str
    url: str
    dest: Path
    optional: bool = False


def search_dirs() -> list[Path]:
    return [PROJECT_DIR / "models", APP_DIR / "models"]


def download_dir() -> Path:
    return APP_DIR / "models"


def whisper_dir(cfg: dict) -> Path | None:
    t = cfg["transcription"]
    if t.get("model_path") and (Path(t["model_path"]) / "model.bin").exists():
        return Path(t["model_path"])
    for base in search_dirs():
        d = base / "whisper" / t["model"]
        if (d / "model.bin").exists():
            return d
    return None


def llm_path(cfg: dict) -> Path | None:
    l = cfg["llm"]
    if l.get("model_path") and Path(l["model_path"]).is_file():
        return Path(l["model_path"])
    spec = LLM_MODELS.get(l["model"])
    if not spec:
        return None
    for base in search_dirs():
        p = base / "llm" / spec["file"]
        if p.is_file():
            return p
    return None


def pending_downloads(cfg: dict, dest_base: Path | None = None, force: bool = False) -> list[ModelFile]:
    base_url = cfg["models"]["download_base"].rstrip("/")
    dest_base = Path(dest_base or download_dir())
    files: list[ModelFile] = []

    if force or whisper_dir(cfg) is None:
        name = cfg["transcription"]["model"]
        repo = WHISPER_REPOS[name]
        for fname in WHISPER_REQUIRED + WHISPER_OPTIONAL:
            files.append(ModelFile(f"Transcrição ({name}) — {fname}",
                                   f"{base_url}/{repo}/resolve/main/{fname}",
                                   dest_base / "whisper" / name / fname,
                                   optional=fname in WHISPER_OPTIONAL))

    if force or llm_path(cfg) is None:
        spec = LLM_MODELS[cfg["llm"]["model"]]
        files.append(ModelFile(f"Modelo de linguagem — {spec['file']}",
                               f"{base_url}/{spec['repo']}/resolve/main/{spec['file']}",
                               dest_base / "llm" / spec["file"]))
    return [f for f in files if force or not f.dest.exists()]


def download_file(mf: ModelFile, progress: ProgressFn | None = None,
                  cancel: Callable[[], bool] | None = None, timeout: int = 60) -> bool:
    """Baixa com retomada (.part). Retorna False se o arquivo opcional não existe."""
    mf.dest.parent.mkdir(parents=True, exist_ok=True)
    part = mf.dest.with_name(mf.dest.name + ".part")
    start = part.stat().st_size if part.exists() else 0
    headers = {"User-Agent": "CallNotes/0.2"}
    if start:
        headers["Range"] = f"bytes={start}-"
    try:
        resp = urllib.request.urlopen(urllib.request.Request(mf.url, headers=headers), timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code == 404 and mf.optional:
            return False
        if e.code == 416 and start:   # .part já está completo
            part.replace(mf.dest)
            return True
        raise
    with resp:
        resumed = start and resp.status == 206
        done = start if resumed else 0
        total = int(resp.headers.get("Content-Length") or 0) + done
        with open(part, "ab" if resumed else "wb") as f:
            while True:
                if cancel and cancel():
                    raise InterruptedError("Download cancelado")
                buf = resp.read(1 << 20)
                if not buf:
                    break
                f.write(buf)
                done += len(buf)
                if progress:
                    progress(mf.label, done, total)
    part.replace(mf.dest)
    return True


def download_all(files: list[ModelFile], progress: ProgressFn | None = None,
                 cancel: Callable[[], bool] | None = None) -> None:
    for mf in files:
        log.info("Baixando %s", mf.url)
        download_file(mf, progress, cancel)
