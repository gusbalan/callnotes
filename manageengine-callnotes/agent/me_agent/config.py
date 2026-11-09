"""Configurações do agente (JSON em %LOCALAPPDATA%\\ManageEngine CallNotes)."""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

__version__ = "0.1.0"

FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "ManageEngine CallNotes"
SETTINGS_FILE = APP_DIR / "settings.json"
OUTBOX = APP_DIR / "outbox"           # blocos de áudio aguardando envio
LOG_FILE = APP_DIR / "agent.log"
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))

DEFAULT_SERVER = "https://project-rainfall-60095414362.development.catalystserverless.in"

DEFAULTS: dict = {
    "server": DEFAULT_SERVER,
    "agent_key": "",
    "detection": {
        "poll_interval_s": 3,
        "end_grace_s": 25,
        "auto_start": False,
        "popup_timeout_s": 90,
        "browser_fallback": True,
        "ignore_processes": ["python.exe", "pythonw.exe", "callnotesagent.exe"],
    },
    "consent_reminder": True,
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_settings() -> dict:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    data = {}
    if SETTINGS_FILE.exists():
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
    return _merge(DEFAULTS, data)


def save_settings(settings: dict) -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(SETTINGS_FILE)


def web_url(settings: dict) -> str:
    return settings["server"].rstrip("/") + "/app/index.html"
