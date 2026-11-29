"""Log por conversa, para rastrear erros sem acesso remoto.

    %LOCALAPPDATA%\\ManageEngine CallNotes\\logs\\<conversa>\\events.jsonl   (1 evento JSON por linha)
    %LOCALAPPDATA%\\ManageEngine CallNotes\\logs\\<conversa>\\summary.json   (resumo ao fim)

O texto da conversa não é gravado (só contagens e tempos), a não ser que
`logs.debug_prompts` esteja ligado.
"""
from __future__ import annotations

import json
import logging
import platform
import re
import shutil
import threading
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from .config import LOGS_DIR

log = logging.getLogger(__name__)


def safe_name(value: str, fallback: str = "conversa") -> str:
    s = re.sub(r"[^\w.@-]+", "_", str(value or "").strip())[:120].strip("_")
    return s or fallback


class ConvLog:
    def __init__(self, conv_id: str, base_dir: Path | None = None):
        self.conv_id = conv_id
        self.dir = Path(base_dir or LOGS_DIR) / safe_name(conv_id)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "events.jsonl"
        self.t0 = time.monotonic()
        self.started = datetime.now().astimezone()
        self.has_error = False
        self.counters: dict[str, float] = {}
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- eventos
    def _write(self, level: str, stage: str, message: str, details=None) -> None:
        entry = {"ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
                 "t": round(time.monotonic() - self.t0, 2), "nivel": level,
                 "etapa": stage, "mensagem": message}
        if details is not None:
            entry["detalhes"] = details
        line = json.dumps(entry, ensure_ascii=False, default=str)
        with self._lock:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        getattr(log, {"erro": "error", "aviso": "warning"}.get(level, "info"))(
            "[%s] %s: %s", self.conv_id, stage, message)

    def info(self, stage: str, message: str, details=None) -> None:
        self._write("info", stage, message, details)

    def warn(self, stage: str, message: str, details=None) -> None:
        self._write("aviso", stage, message, details)

    def error(self, stage: str, message: str, exc: BaseException | None = None, details=None) -> None:
        self.has_error = True
        d = dict(details or {})
        if exc is not None:
            d["exception"] = {"type": type(exc).__name__, "message": str(exc),
                              "traceback": "".join(traceback.format_exception(exc))}
        self._write("erro", stage, message, d or None)

    def count(self, key: str, value: float = 1) -> None:
        with self._lock:
            self.counters[key] = round(self.counters.get(key, 0) + value, 3)

    # ---------------------------------------------------------------- resumo
    def environment(self, cfg: dict, extra: dict | None = None) -> None:
        from . import __version__
        from .config import public_config

        self.info("ambiente", "Início da conversa", {
            "app_version": __version__, "windows": platform.platform(),
            "python": platform.python_version(), "config": public_config(cfg), **(extra or {})})

    def finish(self, status: str, extra: dict | None = None) -> Path:
        from . import __version__

        doc = {"conversa": self.conv_id, "app_version": __version__, "status": status,
               "inicio": self.started.isoformat(timespec="seconds"),
               "duracao_s": round(time.monotonic() - self.t0, 1), "tem_erro": self.has_error,
               "contadores": self.counters, **(extra or {})}
        out = self.dir / "summary.json"
        out.write_text(json.dumps(doc, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        return out

    def rename(self, new_id: str) -> None:
        """A pasta definitiva da ata só existe no fim: o log acompanha o nome."""
        target = self.dir.parent / safe_name(new_id)
        if target == self.dir:
            return
        with self._lock:
            if target.exists():
                target = target.with_name(f"{target.name}_{int(time.time())}")
            shutil.move(str(self.dir), target)
            self.dir, self.path, self.conv_id = target, target / "events.jsonl", new_id


def read_events(folder: Path) -> list[dict]:
    path = Path(folder) / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def prune(base_dir: Path | None = None, keep_days: int = 30) -> int:
    """Apaga logs de conversas mais antigos que `keep_days`."""
    base = Path(base_dir or LOGS_DIR)
    if not base.is_dir() or keep_days <= 0:
        return 0
    limit = time.time() - timedelta(days=keep_days).total_seconds()
    n = 0
    for d in base.iterdir():
        if d.is_dir() and d.name != "_app" and d.stat().st_mtime < limit:
            shutil.rmtree(d, ignore_errors=True)
            n += 1
    return n
