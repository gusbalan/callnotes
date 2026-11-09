"""Cliente da API do CallNotes no Catalyst (autenticado pela chave do agente)."""
from __future__ import annotations

import logging
import platform
import socket

import requests

from .config import __version__

log = logging.getLogger(__name__)
API_PATH = "/server/callnotes_api"


class ApiError(RuntimeError):
    def __init__(self, status: int, message: str, request_id: str = ""):
        super().__init__(f"{status}: {message}")
        self.status = status
        self.request_id = request_id


class CallNotesApi:
    def __init__(self, server: str, agent_key: str, timeout: int = 60):
        self.base = server.rstrip("/") + API_PATH
        self.session = requests.Session()
        self.session.headers.update({"X-CallNotes-Agent-Key": agent_key,
                                     "User-Agent": f"ManageEngine-CallNotes-Agent/{__version__}"})
        self.timeout = timeout

    def _call(self, method: str, path: str, **kw):
        resp = self.session.request(method, self.base + path, timeout=kw.pop("timeout", self.timeout), **kw)
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code >= 400:
            err = data.get("error") or {}
            raise ApiError(resp.status_code, err.get("message") or resp.text[:200], err.get("request_id", ""))
        return data

    def me(self) -> dict:
        return self._call("GET", "/me", timeout=20)

    def create_conversation(self, platform_name: str, title: str, started_at: str) -> dict:
        return self._call("POST", "/conversations", json={
            "platform": platform_name, "title": title or None, "started_at": started_at,
            "client": "agent", "client_version": __version__})["conversation"]

    def upload_chunk(self, conv_id: str, seq: int, channel: str, data: bytes, expect: list[str]) -> None:
        self._call("PUT", f"/conversations/{conv_id}/chunks/{seq}",
                   params={"channel": channel, "expect": ",".join(expect)},
                   data=data, headers={"Content-Type": "audio/wav"}, timeout=120)

    def finish(self, conv_id: str, chunks: int, duration_sec: int, channels: list[str]) -> None:
        self._call("POST", f"/conversations/{conv_id}/finish",
                   json={"chunks": chunks, "duration_sec": duration_sec, "channels": channels})

    def log(self, *, level: str, event: str, message: str, details: dict | None = None,
            conversation_id: str | None = None) -> None:
        """Envia um log para a pasta logs/<usuário>/<conversa> no Catalyst (melhor esforço)."""
        try:
            self._call("POST", "/logs", timeout=15, json={
                "component": "agent", "level": level, "event": event, "message": message,
                "details": details or {}, "conversation_id": conversation_id,
                "client": {"agent_version": __version__, "os": platform.platform(),
                           "python": platform.python_version(), "host": socket.gethostname()}})
        except Exception:  # noqa: BLE001
            log.debug("Falha ao enviar log remoto", exc_info=True)
