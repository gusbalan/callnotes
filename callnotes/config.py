"""Configuração (YAML) com valores padrão e caminhos do app.

No executável instalado:
- arquivos do programa:   pasta de instalação (somente leitura)
- dados do usuário:       %LOCALAPPDATA%\\CallNotes (config.yaml, log, modelos baixados)
"""
from __future__ import annotations

import copy
import os
import shutil
import sys
from pathlib import Path

import yaml

FROZEN = bool(getattr(sys, "frozen", False))
# Pasta do programa: ao lado do CallNotes.exe (instalado) ou raiz do projeto (dev)
PROJECT_DIR = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent.parent
# Recursos empacotados (config.example.yaml, ícone)
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", PROJECT_DIR))
APP_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "CallNotes"
USER_CONFIG = APP_DIR / "config.yaml"

DEFAULTS: dict = {
    "user": {
        "name": "Gustavo",
        "role": "Consultor Técnico Sênior de Pré-Vendas",
        "company": "ManageEngine do Brasil",
        "email_signoff": "Abraço,\nGustavo",
    },
    "detection": {
        "poll_interval_s": 3,
        "end_grace_s": 25,
        "auto_start": False,
        "popup_timeout_s": 90,
        "popup_timeout_action": "ignore",
        "browser_fallback": True,
        "ignore_processes": ["python.exe", "pythonw.exe", "callnotes.exe"],
    },
    "recording": {"keep_audio": False},
    "transcription": {
        "model": "small",           # base | small | medium | large-v3
        "model_path": "",           # pasta de um modelo faster-whisper já baixado (opcional)
        "device": "cpu",
        "compute_type": "int8",
        "language": "pt",
        "beam_size": 5,
    },
    "llm": {
        "model": "qwen3-4b",        # chave de models.LLM_MODELS
        "model_path": "",           # caminho de um .gguf próprio (opcional)
        "n_ctx": 8192,
        "n_threads": 0,             # 0 = automático
        "n_gpu_layers": 0,          # >0 só com build GPU do llama.cpp
        "chunk_tokens": 2500,       # tamanho de cada trecho da transcrição analisado por vez
        "temperature": 0.2,
        "keep_loaded": False,       # True = mantém o modelo na RAM entre calls
    },
    "models": {"download_base": "https://huggingface.co"},
    "output": {
        "notes_dir": "~/Documents/CallNotes",
        "open_note_when_ready": False,
    },
    "email": {"default_to": ""},
    "ui": {"consent_reminder": True},
    "updates": {
        "enabled": True,
        "repo": "gusbalan/callnotes",   # GitHub Releases consultado pelo app
        "check_interval_h": 6,
        "auto_install": False,          # True = instala sozinho quando não houver call em andamento
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _ensure_user_config() -> None:
    """Na primeira execução copia o exemplo comentado para a pasta do usuário."""
    if USER_CONFIG.exists():
        return
    example = RESOURCE_DIR / "config.example.yaml"
    if example.exists():
        USER_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(example, USER_CONFIG)


def load_config(path: str | os.PathLike | None = None) -> dict:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    if FROZEN:
        _ensure_user_config()
    candidates = [path, os.environ.get("CALLNOTES_CONFIG"), USER_CONFIG,
                  PROJECT_DIR / "config.yaml"]
    cfg = copy.deepcopy(DEFAULTS)
    for c in candidates:
        if c and Path(c).expanduser().is_file():
            with open(Path(c).expanduser(), encoding="utf-8") as f:
                cfg = _deep_merge(cfg, yaml.safe_load(f) or {})
            cfg["_config_path"] = str(c)
            break
    notes = os.path.expandvars(cfg["output"]["notes_dir"])
    cfg["output"]["notes_dir"] = str(Path(notes).expanduser())
    return cfg
