"""Transcrição local com faster-whisper (o áudio não sai da máquina)."""
from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

log = logging.getLogger(__name__)

OTHERS_LABEL = "Participantes"

# Frases que o Whisper costuma "alucinar" em trechos de silêncio
HALLUCINATIONS = ("amara.org", "obrigado por assistir", "legendas pela comunidade",
                  "inscreva-se no canal", "thanks for watching")


@dataclass
class Segment:
    start: float
    end: float
    speaker: str
    text: str


def fmt_ts(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^\w ]+", "", text).strip()


def is_hallucination(text: str) -> bool:
    t = text.lower()
    return any(h in t for h in HALLUCINATIONS)


def _is_echo(seg: Segment, others: list[Segment], threshold: float) -> bool:
    """Sem fone de ouvido o microfone capta a voz dos outros. Descartamos o
    trecho do microfone que repete, no mesmo momento, o que veio do sistema."""
    a = _norm(seg.text)
    if not a:
        return True
    for o in others:
        if o.end < seg.start - 3 or o.start > seg.end + 3:
            continue
        b = _norm(o.text)
        if SequenceMatcher(None, a, b).ratio() >= threshold or (len(a) > 15 and a in b):
            return True
    return False


def merge_channels(mic: list[Segment], system: list[Segment],
                   threshold: float = 0.6) -> list[Segment]:
    mic = [m for m in mic if not _is_echo(m, system, threshold)]
    return sorted(mic + system, key=lambda s: (s.start, s.end))


def transcript_to_text(segments: list[Segment]) -> str:
    return "\n".join(f"[{fmt_ts(s.start)}] {s.speaker}: {s.text}" for s in segments)


class Transcriber:
    def __init__(self, cfg: dict):
        self.full_cfg = cfg
        self.cfg = cfg["transcription"]
        self._model = None

    def _get_model(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            from .models import whisper_dir

            path = whisper_dir(self.full_cfg)
            if path is None:
                raise RuntimeError("Modelo de transcrição não encontrado. Reabra o CallNotes "
                                   "para baixá-lo ou use o instalador offline.")
            log.info("Carregando modelo de transcrição em %s", path)
            self._model = WhisperModel(str(path), device=self.cfg["device"],
                                       compute_type=self.cfg["compute_type"],
                                       local_files_only=True)
        return self._model

    def transcribe_file(self, path: Path | None, speaker: str) -> list[Segment]:
        if not path or not Path(path).exists() or Path(path).stat().st_size < 32_000:
            return []
        segments, _info = self._get_model().transcribe(
            str(path),
            language=self.cfg.get("language") or None,
            beam_size=int(self.cfg.get("beam_size", 5)),
            vad_filter=True,
            condition_on_previous_text=False,
        )
        out = []
        for s in segments:
            text = s.text.strip()
            if text and not is_hallucination(text):
                out.append(Segment(s.start, s.end, speaker, text))
        log.info("%s: %d trechos transcritos", Path(path).name, len(out))
        return out

    def transcribe_call(self, paths: dict, me_name: str) -> list[Segment]:
        mic = self.transcribe_file(paths.get("mic"), me_name)
        system = self.transcribe_file(paths.get("system"), OTHERS_LABEL)
        return merge_channels(mic, system)
