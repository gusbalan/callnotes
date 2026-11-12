"""Log de cada job do worker, gravado no bucket de logs (logs-callnotes) com o mesmo layout da API:

    logs/<usuario>/<conversa>/<AAAA-MM-DD>/<hora>_worker_<evento>_<id>.json

Contém todas as etapas, tempos, versões e o traceback completo em caso de erro.
"""
from __future__ import annotations

import json
import logging
import platform
import re
import secrets
import time
import traceback
from datetime import datetime, timezone

from .catalyst_ctx import LOG_BUCKET
from .version import APP_VERSION

log = logging.getLogger(__name__)


def safe_segment(value: str | None, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9@._-]+", "_", str(value or "").strip().lower())[:120]
    return s or fallback


class JobLog:
    def __init__(self, event: str, *, owner_email: str = "", owner_id: str = "", conv_id: str = "",
                 request_id: str = ""):
        self.event = event
        self.user = {"id": owner_id, "email": owner_email}
        self.conv_id = conv_id
        self.request_id = request_id
        self.job_id = secrets.token_hex(6)
        self.started = datetime.now(timezone.utc)
        self.t0 = time.monotonic()
        self.entries: list[dict] = []
        self.has_error = False

    def _push(self, level: str, message: str, details=None) -> None:
        entry = {"ts": datetime.now(timezone.utc).isoformat(), "t": round(time.monotonic() - self.t0, 2),
                 "level": level, "message": message}
        if details is not None:
            entry["details"] = details
        self.entries.append(entry)
        extra = "" if details is None or level == "info" else " " + json.dumps(details, ensure_ascii=False, default=str)[:2000]
        getattr(log, "error" if level == "error" else level if level == "warning" else "info")(
            "[%s %s] %s%s", self.conv_id, self.job_id, message, extra)

    def info(self, message: str, details=None) -> None:
        self._push("info", message, details)

    def warn(self, message: str, details=None) -> None:
        self._push("warning", message, details)

    def error(self, message: str, exc: BaseException | None = None, details=None) -> None:
        self.has_error = True
        d = dict(details or {})
        if exc is not None:
            d["exception"] = {"type": type(exc).__name__, "message": str(exc),
                              "traceback": "".join(traceback.format_exception(exc))}
        self._push("error", message, d or None)

    def key(self) -> str:
        user = safe_segment(self.user.get("email") or self.user.get("id"), "_anonimo")
        conv = safe_segment(self.conv_id, "_app")
        day = self.started.strftime("%Y-%m-%d")
        hour = self.started.strftime("%H%M%S%f")[:9]
        return f"{user}/{conv}/{day}/{hour}_worker_{safe_segment(self.event, 'job')}_{self.job_id}.json"

    def flush(self, app, extra: dict | None = None) -> None:
        if app is None:
            return
        doc = {
            "app": "ManageEngine CallNotes", "app_version": APP_VERSION, "component": "worker",
            "event": self.event, "job_id": self.job_id, "request_id": self.request_id,
            "user": self.user, "conversation_id": self.conv_id,
            "started_at": self.started.isoformat(), "duration_s": round(time.monotonic() - self.t0, 2),
            "has_error": self.has_error, "runtime": {"python": platform.python_version()},
            "entries": self.entries, **(extra or {}),
        }
        try:
            app.stratus().bucket(LOG_BUCKET).put_object(
                self.key(), json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8"),
                {"overwrite": "true", "content_type": "application/json"})
        except Exception:  # noqa: BLE001 — log nunca derruba o job
            log.exception("Falha ao gravar log do job no Stratus")
