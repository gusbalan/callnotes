"""Transcrição local com faster-whisper (o áudio não sai da máquina).

Inclui os filtros que evitam lixo na ata:
- alucinações típicas do Whisper em silêncio ("Legendas pela comunidade Amara.org", "[música]"...);
- frase "ouvida" num trecho praticamente mudo (RMS baixo);
- a mesma frase repetida em sequência;
- eco: sem fone, o microfone capta a voz dos participantes — o trecho do mic que repete,
  no mesmo momento, o que veio do áudio do sistema é descartado.
"""
from __future__ import annotations

import logging
import re
import threading
import time
import unicodedata
import wave
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

RATE = 16000
OTHERS_LABEL = "Participantes"
HALLUCINATIONS = ("amara.org", "obrigado por assistir", "legendas pela comunidade", "inscreva-se",
                  "thanks for watching", "subtítulos realizados", "[música]", "[music]",
                  "legendas por", "transcrição por")
SILENCE_RMS = 0.002      # frase "ouvida" num trecho com energia abaixo disso é alucinação


@dataclass
class Segment:
    start: float
    end: float
    channel: str      # mic (usuário) | system (participantes)
    text: str

    def to_dict(self) -> dict:
        d = asdict(self)
        d["start"], d["end"] = round(self.start, 2), round(self.end, 2)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Segment":
        return cls(float(d["start"]), float(d["end"]), d.get("channel", "system"), d["text"])


def fmt_ts(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^\w ]+", "", text).strip()


def is_hallucination(text: str) -> bool:
    t = text.lower().strip()
    if re.fullmatch(r"[\[\(].*[\]\)]\.?", t):      # "[Som de futebol]", "(música)"
        return True
    return any(h in t for h in HALLUCINATIONS) or not re.search(r"\w", t)


def segment_rms(audio: np.ndarray, t0: float, t1: float, rate: int = RATE) -> float:
    a = audio[max(0, int(t0 * rate)):max(int(t0 * rate) + 1, int(t1 * rate))]
    return float(np.sqrt(np.mean(np.square(a)))) if a.size else 0.0


def is_silent(audio: np.ndarray, threshold: float = 0.004) -> bool:
    return len(audio) == 0 or float(np.sqrt(np.mean(audio ** 2))) < threshold


def drop_repeats(segments: list[Segment], max_repeat: int = 2) -> list[Segment]:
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


def _is_echo(seg: Segment, others: list[Segment], threshold: float) -> bool:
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


def speaker_of(seg: Segment, me: str) -> str:
    return me if seg.channel == "mic" else OTHERS_LABEL


def transcript_to_text(segments: list[Segment], me: str = "Você", names: dict[int, str] | None = None) -> str:
    names = names or {}
    return "\n".join(f"[{fmt_ts(s.start)}] {names.get(i) or speaker_of(s, me)}: {s.text}"
                     for i, s in enumerate(segments))


def read_wav_16k(path: Path) -> np.ndarray:
    """WAV PCM 16 bits (qualquer taxa/canais) -> mono float32 16 kHz."""
    with wave.open(str(path)) as w:
        rate, channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        frames = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError(f"WAV com {8 * width} bits não suportado")
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    if rate != RATE and len(audio):
        n = int(round(len(audio) * RATE / rate))
        audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)
    return audio


class Transcriber:
    """faster-whisper carregado uma vez; seguro para uso em uma thread por vez (lock)."""

    def __init__(self, cfg: dict):
        self.full_cfg = cfg
        self.cfg = cfg["transcription"]
        self._model = None
        self._lock = threading.Lock()
        self.model_name = ""

    def _get_model(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            from .models import whisper_dir, whisper_name

            path = whisper_dir(self.full_cfg)
            if path is None:
                raise RuntimeError("Modelo de transcrição não encontrado. Abra o CallNotes para "
                                   "baixá-lo ou use o instalador offline.")
            self.model_name = whisper_name(self.full_cfg)
            threads = int(self.cfg.get("cpu_threads") or 0)
            if not threads:
                import psutil
                threads = psutil.cpu_count(logical=False) or 4
            log.info("Carregando modelo de transcrição %s (%d threads)", path, threads)
            self._model = WhisperModel(str(path), device=self.cfg.get("device", "cpu"),
                                       compute_type=self.cfg.get("compute_type", "int8"),
                                       cpu_threads=threads, local_files_only=True)
        return self._model

    def warm(self) -> None:
        with self._lock:
            self._get_model()

    def transcribe_array(self, audio: np.ndarray, channel: str, offset: float = 0.0) -> list[Segment]:
        if is_silent(audio):
            return []
        hotwords = ", ".join(self.full_cfg.get("vocabulary") or [])[:400] or None
        with self._lock:
            segments, _info = self._get_model().transcribe(
                audio, language=self.cfg.get("language") or None,
                beam_size=int(self.cfg.get("beam_size", 5)), vad_filter=True,
                condition_on_previous_text=False, hotwords=hotwords)
            raw = list(segments)
        out = []
        for s in raw:
            text = (s.text or "").strip()
            if not text or is_hallucination(text):
                continue
            if segment_rms(audio, s.start, s.end) < SILENCE_RMS:
                continue
            out.append(Segment(offset + s.start, offset + s.end, channel, text))
        return drop_repeats(out)

    def transcribe_file(self, path: Path | None, channel: str) -> list[Segment]:
        if not path or not Path(path).exists() or Path(path).stat().st_size < 32_000:
            return []
        t0 = time.monotonic()
        out = self.transcribe_array(read_wav_16k(Path(path)), channel)
        log.info("%s: %d trechos em %.1fs", Path(path).name, len(out), time.monotonic() - t0)
        return out

    def transcribe_call(self, paths: dict) -> list[Segment]:
        mic = self.transcribe_file(paths.get("mic"), "mic")
        system = self.transcribe_file(paths.get("system"), "system")
        return merge_channels(mic, system)
