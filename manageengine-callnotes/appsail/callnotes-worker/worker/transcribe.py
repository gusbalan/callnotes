"""Transcrição com Whisper (whisper.cpp via pywhispercpp), rodando no AppSail.

O modelo é baixado uma vez (Hugging Face, ggml quantizado) para MODELS_DIR e
fica em memória entre os jobs.
"""
from __future__ import annotations

import io
import logging
import os
import re
import threading
import unicodedata
import wave
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher

import numpy as np

log = logging.getLogger(__name__)

WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "small-q5_1")
WHISPER_LANGUAGE = os.environ.get("WHISPER_LANGUAGE", "pt")
MODELS_DIR = os.environ.get("MODELS_DIR", "/tmp/callnotes-models")

HALLUCINATIONS = ("amara.org", "obrigado por assistir", "legendas pela comunidade", "inscreva-se",
                  "thanks for watching", "subtítulos realizados", "[música]", "[music]")


@dataclass
class Segment:
    start: float
    end: float
    channel: str      # mic (usuário) | system (participantes) | mixed
    text: str

    def to_dict(self) -> dict:
        d = asdict(self)
        d["start"], d["end"] = round(self.start, 2), round(self.end, 2)
        return d


def wav_to_float32(data: bytes) -> tuple[np.ndarray, float]:
    """WAV PCM 16 bits (qualquer taxa/canais) -> mono float32 16 kHz."""
    with wave.open(io.BytesIO(data)) as w:
        rate, channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        frames = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError(f"WAV com {8 * width} bits não suportado (envie PCM 16 bits)")
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    if rate != 16000 and len(audio):
        n = int(round(len(audio) * 16000 / rate))
        audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)
    return audio, len(audio) / 16000.0


def is_silent(audio: np.ndarray, threshold: float = 0.004) -> bool:
    return len(audio) == 0 or float(np.sqrt(np.mean(audio ** 2))) < threshold


SILENCE_RMS = 0.002   # frase "ouvida" num trecho com energia abaixo disso é alucinação


def is_hallucination(text: str) -> bool:
    t = text.lower().strip()
    if re.fullmatch(r"[\[\(].*[\]\)]\.?", t):      # "[Som de futebol]", "(música)"
        return True
    return any(h in t for h in HALLUCINATIONS) or not re.search(r"\w", t)


def _segment_rms(audio: np.ndarray, t0: float, t1: float, rate: int = 16000) -> float:
    a = audio[max(0, int(t0 * rate)):max(int(t0 * rate) + 1, int(t1 * rate))]
    return float(np.sqrt(np.mean(np.square(a)))) if a.size else 0.0


def drop_repeats(segments: list["Segment"], max_repeat: int = 2) -> list["Segment"]:
    """O Whisper às vezes repete a mesma frase em sequência (ex.: em trechos quase silenciosos)."""
    out: list[Segment] = []
    run = 0
    for s in segments:
        if out and _norm(out[-1].text) == _norm(s.text):
            run += 1
            if run >= max_repeat - 1:
                continue
        else:
            run = 0
        out.append(s)
    return out


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^\w ]+", "", text).strip()


def _is_echo(seg: Segment, others: list[Segment], threshold: float) -> bool:
    """Sem fone, o microfone capta a voz dos participantes: descarta o trecho do
    mic que repete, no mesmo momento, o que veio do áudio do sistema."""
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


def merge_channels(mic: list[Segment], system: list[Segment], threshold: float = 0.6) -> list[Segment]:
    mic = [m for m in mic if not _is_echo(m, system, threshold)]
    return sorted(mic + system, key=lambda s: (s.start, s.end))


class Transcriber:
    def __init__(self):
        self._model = None
        self._lock = threading.Lock()
        self.model_name = WHISPER_MODEL

    def _get(self):
        with self._lock:
            if self._model is None:
                from pywhispercpp.model import Model

                os.makedirs(MODELS_DIR, exist_ok=True)
                threads = max(1, (os.cpu_count() or 2))
                log.info("Carregando Whisper %s (%d threads)", WHISPER_MODEL, threads)
                self._model = Model(WHISPER_MODEL, models_dir=MODELS_DIR, n_threads=threads,
                                    print_realtime=False, print_progress=False)
            return self._model

    def warm(self) -> None:
        self._get()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def transcribe(self, audio: np.ndarray, channel: str, offset: float) -> list[Segment]:
        if is_silent(audio):
            return []
        model = self._get()
        out: list[Segment] = []
        with self._lock:   # whisper.cpp não é reentrante
            segments = model.transcribe(audio, language=WHISPER_LANGUAGE or "auto",
                                        no_context=True, suppress_blank=True)
        for s in segments:
            text = (s.text or "").strip()
            if not text or is_hallucination(text):
                continue
            t0, t1 = s.t0 / 100.0, s.t1 / 100.0   # whisper.cpp: centésimos de segundo
            # frase "ouvida" num trecho praticamente mudo = alucinação
            if _segment_rms(audio, t0, t1) < SILENCE_RMS:
                continue
            out.append(Segment(offset + t0, offset + t1, channel, text))
        return drop_repeats(out)
