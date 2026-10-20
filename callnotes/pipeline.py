"""Pipeline pós-call, 100% local:
áudio -> transcrição (faster-whisper) -> ata + e-mail (LLM local) -> arquivos.

O rascunho é exibido e editado na janela do próprio CallNotes (email_window.py)."""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Callable

from .output import save_note
from .transcriber import Transcriber, transcript_to_text

log = logging.getLogger(__name__)


class NoSpeechError(RuntimeError):
    pass


def build_meta(platform: str, title: str, context: str,
               started_at: datetime, duration_s: float) -> dict:
    return {
        "platform": platform,
        "title": title,
        "context": context,
        "started_at": started_at,
        "date": started_at.strftime("%d/%m/%Y %H:%M"),
        "duration_min": max(1, round(duration_s / 60)),
    }


def make_llm(cfg: dict):
    from .llm import LocalLLM
    from .models import llm_path

    path = llm_path(cfg)
    if path is None:
        raise RuntimeError("Modelo de linguagem não encontrado. Reabra o CallNotes para "
                           "baixá-lo ou use o instalador offline.")
    return LocalLLM(cfg, path)


def run_pipeline(cfg: dict, paths: dict[str, Path], meta: dict,
                 transcriber: Transcriber | None = None, llm=None,
                 progress: Callable[[str], None] | None = None) -> tuple[Path, dict]:
    from .summarizer import LocalSummarizer

    progress = progress or (lambda _m: None)
    transcriber = transcriber or Transcriber(cfg)

    progress("Transcrevendo o áudio")
    segments = transcriber.transcribe_call(paths, me_name=cfg["user"]["name"])
    if not segments:
        raise NoSpeechError("Nenhuma fala detectada na gravação")

    own_llm = llm is None
    llm = llm or make_llm(cfg)
    try:
        ata = LocalSummarizer(cfg, llm, progress).summarize(transcript_to_text(segments), meta)
    finally:
        if own_llm or not cfg["llm"].get("keep_loaded"):
            llm.close()

    ata.setdefault("email", {})["para"] = cfg["email"].get("default_to", "")
    folder = save_note(ata, meta, segments, cfg["output"]["notes_dir"])
    return folder, ata
