"""Configuração (YAML) com valores padrão e caminhos do app.

No executável instalado:
- arquivos do programa:   pasta de instalação (somente leitura)
- dados do usuário:       %LOCALAPPDATA%\\ManageEngine CallNotes (config.yaml, logs, modelos)
- atas:                   Documentos\\CallNotes (uma pasta por conversa)

Na primeira execução da v0.4, o config.yaml e os modelos da v0.3
(%LOCALAPPDATA%\\CallNotes) são aproveitados (ver `migrate_legacy`).
"""
from __future__ import annotations

import copy
import logging
import os
import shutil
import sys
from pathlib import Path

import yaml

log = logging.getLogger(__name__)

FROZEN = bool(getattr(sys, "frozen", False))
# Pasta do programa: ao lado do CallNotes.exe (instalado) ou raiz do projeto (dev)
PROJECT_DIR = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent.parent
# Recursos empacotados (config.example.yaml, ui/, ícone)
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", PROJECT_DIR))
_LOCAL = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
APP_DIR = Path(os.environ.get("CALLNOTES_HOME") or _LOCAL / "ManageEngine CallNotes")
LEGACY_APP_DIR = _LOCAL / "CallNotes"          # v0.3
USER_CONFIG = APP_DIR / "config.yaml"
LOGS_DIR = APP_DIR / "logs"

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
        "popup_timeout_s": 30,
        "popup_timeout_action": "ignore",
        "browser_fallback": True,
        "use_audio_sessions": True,     # confirma pela sessão de áudio do processo (pycaw)
        "use_udp": True,                # reforço: sockets UDP do processo (psutil)
        "ignore_processes": ["python.exe", "pythonw.exe", "callnotes.exe"],
    },
    "recording": {
        "keep_audio": False,
        "silence_alert_min": 3,         # pílula pergunta "ainda está aí?" após N min sem fala
    },
    "live": {
        "enabled": True,                # transcrição ao vivo durante a call
        "block_s": 30,
        "min_block_s": 25,
        "max_block_s": 35,
        "overlap_s": 1.0,
    },
    "transcription": {
        "model": "auto",                # auto | small | medium | large-v3-turbo | large-v3
        "model_path": "",
        "device": "cpu",
        "compute_type": "int8",
        "language": "pt",
        "beam_size": 5,
        "cpu_threads": 0,               # 0 = automático
    },
    "llm": {
        "model": "auto",                # auto | qwen3-4b | qwen3-30b-a3b
        "model_path": "",
        "backend": "auto",              # auto | vulkan | cpu
        "n_ctx": 16384,
        "n_threads": 0,
        "n_gpu_layers": -1,             # -1 = automático
        "flash_attn": "auto",           # auto | on | off
        "chunk_tokens": 2500,
        "temperature": 0.2,
        "timeout_s": 600,               # tempo máximo de uma chamada
        "keep_loaded": False,
    },
    "vocabulary": [                     # ajuda o Whisper e a IA com nomes próprios
        "ManageEngine", "Zoho", "ADManager Plus", "ADAudit Plus", "ADSelfService Plus",
        "PAM360", "Password Manager Pro", "Endpoint Central", "Patch Manager Plus",
        "Log360", "EventLog Analyzer", "ServiceDesk Plus", "OpManager", "Applications Manager",
        "Identity360", "AD360", "Device Control Plus", "Vulnerability Manager Plus",
        "CyberArk", "BeyondTrust", "Delinea", "senhasegura", "Fortinet", "FortiGate", "POC",
    ],
    "models": {"download_base": "https://huggingface.co"},
    "output": {
        "notes_dir": "~/Documents/CallNotes",
    },
    "email": {"default_to": ""},
    "ui": {"consent_reminder": True, "notes_tab": True},
    "logs": {"debug_prompts": False, "keep_days": 30},
    "updates": {
        "enabled": True,
        "repo": "gusbalan/callnotes",
        "check_interval_h": 6,
        "auto_install": False,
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


# Valores da v0.3 que mudaram de significado na v0.4: voltam para "auto".
_LEGACY_RESET = {("transcription", "model"): {"small", "base"},
                 ("llm", "model"): {"qwen3-4b", "qwen2.5-7b"},
                 ("llm", "n_gpu_layers"): {0},
                 ("llm", "n_ctx"): {8192},
                 ("detection", "popup_timeout_s"): {90}}


def migrate_legacy(app_dir: Path = APP_DIR, legacy_dir: Path = LEGACY_APP_DIR) -> list[str]:
    """Importa config e modelos da v0.3 na primeira execução. Devolve o que foi feito."""
    done: list[str] = []
    marker = app_dir / ".migrado-v03"
    if marker.exists() or not legacy_dir.is_dir():
        return done
    app_dir.mkdir(parents=True, exist_ok=True)
    old_cfg = legacy_dir / "config.yaml"
    new_cfg = app_dir / "config.yaml"
    if old_cfg.is_file() and not new_cfg.exists():
        data = yaml.safe_load(old_cfg.read_text(encoding="utf-8")) or {}
        for (sec, key), values in _LEGACY_RESET.items():
            if isinstance(data.get(sec), dict) and data[sec].get(key) in values:
                data[sec].pop(key)
        new_cfg.write_text("# Importado da v0.3 do CallNotes\n"
                           + yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
        done.append("config.yaml")
    old_models = legacy_dir / "models"
    if old_models.is_dir():
        for f in old_models.rglob("*"):
            if f.is_file() and not f.name.endswith(".part"):
                dest = app_dir / "models" / f.relative_to(old_models)
                if not dest.exists():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        os.link(f, dest)             # mesmo disco: sem copiar gigabytes
                    except OSError:
                        shutil.copy2(f, dest)
                    done.append(str(f.relative_to(old_models)))
    marker.write_text("ok", encoding="utf-8")
    return done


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
        try:
            for item in migrate_legacy():
                log.info("Importado da v0.3: %s", item)
        except Exception:
            log.exception("Falha ao importar dados da v0.3")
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


def public_config(cfg: dict) -> dict:
    """Cópia da config sem dados pessoais (vai para os logs)."""
    out = copy.deepcopy({k: v for k, v in cfg.items() if not k.startswith("_")})
    out.pop("user", None)
    out.pop("email", None)
    out.pop("vocabulary", None)
    return out
