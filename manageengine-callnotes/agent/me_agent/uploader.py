"""Envio dos blocos ao Catalyst, com fila em disco.

Cada sessão de gravação é uma pasta em outbox/ com session.json:
  {"conv_id": "...|null", "platform": "...", "started_at": "...", "channels": [...],
   "finished": false, "chunks": 0, "duration_sec": 0}
Os WAVs ficam lá até o envio dar certo; se a internet cair ou o PC reiniciar, o
envio continua de onde parou. Quando a sessão termina e não há mais WAVs, o
uploader chama /finish e apaga a pasta.
"""
from __future__ import annotations

import json
import logging
import shutil
import threading
import time
from pathlib import Path
from typing import Callable

from .api import ApiError, CallNotesApi

log = logging.getLogger(__name__)


def read_session(d: Path) -> dict:
    return json.loads((d / "session.json").read_text(encoding="utf-8"))


def write_session(d: Path, data: dict) -> None:
    tmp = d / "session.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(d / "session.json")


class Uploader:
    def __init__(self, outbox: Path, api_factory: Callable[[], CallNotesApi | None],
                 on_status: Callable[[str], None] = lambda _s: None,
                 on_auth_error: Callable[[], None] = lambda: None):
        self.outbox = Path(outbox)
        self.api_factory = api_factory
        self.on_status = on_status
        self.on_auth_error = on_auth_error
        self.wake = threading.Event()
        self.stop_event = threading.Event()
        self.pending_files = 0
        self.lock = threading.Lock()
        threading.Thread(target=self._loop, name="uploader", daemon=True).start()

    def notify(self) -> None:
        self.wake.set()

    def _loop(self) -> None:
        backoff = 2
        while not self.stop_event.is_set():
            self.wake.clear()
            try:
                busy = self._pass()
                backoff = 2
                if busy:
                    continue
            except ApiError as e:
                if e.status == 401:
                    self.on_auth_error()
                    backoff = 60
                else:
                    log.warning("Envio falhou (%s); nova tentativa em %ss", e, backoff)
                    backoff = min(backoff * 2, 120)
            except Exception as e:  # noqa: BLE001 — sem internet, Catalyst fora etc.
                log.warning("Envio falhou (%s); nova tentativa em %ss", e, backoff)
                backoff = min(backoff * 2, 120)
            self.wake.wait(backoff if self.pending_files else 30)

    def _pass(self) -> bool:
        api = self.api_factory()
        if api is None:
            return False
        sessions = sorted(p for p in self.outbox.glob("*") if (p / "session.json").exists())
        self.pending_files = sum(len(list(s.glob("*.wav"))) for s in sessions)
        did = False
        for d in sessions:
            with self.lock:
                s = read_session(d)
            if not s.get("conv_id"):
                conv = api.create_conversation(s.get("platform") or "Agente Windows", s.get("title") or "",
                                               s["started_at"])
                with self.lock:
                    s = read_session(d)
                    s["conv_id"] = conv["id"]
                    write_session(d, s)
                api.log(level="info", event="recording_started", conversation_id=conv["id"],
                        message=f"Gravação iniciada pelo agente ({s.get('platform')})",
                        details={"channels": s.get("channels"), "devices": s.get("devices")})
            for wav in sorted(d.glob("*.wav")):
                seq_str, channel = wav.stem.split("_", 1)
                try:
                    api.upload_chunk(s["conv_id"], int(seq_str), channel, wav.read_bytes(),
                                     s.get("channels") or [channel])
                except ApiError as e:
                    if e.status in (404, 409):   # conversa excluída ou já fechada
                        log.warning("Descartando %s: %s", wav.name, e)
                    else:
                        raise
                wav.unlink(missing_ok=True)
                self.pending_files = max(0, self.pending_files - 1)
                self.on_status(f"{self.pending_files} bloco(s) na fila de envio")
                did = True
            with self.lock:
                s = read_session(d)
            if s.get("finished") and not list(d.glob("*.wav")):
                try:
                    api.finish(s["conv_id"], int(s.get("chunks") or 0), int(s.get("duration_sec") or 0),
                               s.get("channels") or [])
                except ApiError as e:
                    if e.status != 404:
                        raise
                api.log(level="info", event="recording_finished", conversation_id=s["conv_id"],
                        message="Gravação enviada por completo", details={k: s.get(k) for k in
                                                                         ("chunks", "duration_sec", "channels")})
                shutil.rmtree(d, ignore_errors=True)
                did = True
        if not did:
            self.on_status("")
        return did
