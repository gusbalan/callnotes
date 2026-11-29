"""Transcrição ao vivo em blocos de ~30 s durante a call.

O gravador entrega os dois canais (mic e sistema) já em mono 16 kHz num `AudioBuffer`.
Uma thread pega blocos alinhados dos dois canais, corta no ponto mais silencioso entre
`min_block_s` e `max_block_s` (para não partir palavras), transcreve com 1 s de sobreposição
e descarta o que já tinha sido transcrito no bloco anterior.

Ao encerrar a call, só falta transcrever o último bloco.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable

import numpy as np

from .transcriber import RATE, Segment, merge_channels

log = logging.getLogger(__name__)


class AudioBuffer:
    """Áudio mono 16 kHz (int16) que cresce enquanto a call acontece. Seguro entre threads."""

    def __init__(self):
        self._chunks: list[np.ndarray] = []
        self._len = 0
        self._lock = threading.Lock()
        self._cache: np.ndarray | None = None
        self.level_dbfs = -120.0

    def append(self, samples: np.ndarray) -> None:
        if samples.dtype != np.int16:
            samples = np.clip(samples * 32767, -32768, 32767).astype(np.int16)
        with self._lock:
            self._chunks.append(samples)
            self._len += len(samples)
            self._cache = None

    def append_silence(self, n: int) -> None:
        if n > 0:
            self.append(np.zeros(n, dtype=np.int16))

    @property
    def duration(self) -> float:
        return self._len / RATE

    def read(self, t0: float, t1: float) -> np.ndarray:
        with self._lock:
            if self._cache is None:
                self._cache = np.concatenate(self._chunks) if self._chunks else np.zeros(0, np.int16)
                self._chunks = [self._cache]
            data = self._cache
        a, b = max(0, int(t0 * RATE)), max(0, int(t1 * RATE))
        out = data[a:b].astype(np.float32) / 32768.0
        if len(out) < b - a:   # canal mais curto: completa com silêncio
            out = np.concatenate([out, np.zeros(b - a - len(out), np.float32)])
        return out


def find_cut(channels: list[np.ndarray], base: float, min_s: float, max_s: float,
             frame_s: float = 0.1) -> float:
    """Tempo (relativo a `base`) do trecho de 100 ms mais silencioso entre min_s e max_s,
    somando a energia dos canais. Empate: o mais tardio (blocos maiores)."""
    n = int(frame_s * RATE)
    lo, hi = int(min_s / frame_s), int(max_s / frame_s)
    best, best_e = max_s, None
    for k in range(lo, hi):
        e = 0.0
        for ch in channels:
            seg = ch[k * n:(k + 1) * n]
            if seg.size:
                e += float(np.mean(seg * seg))
        if best_e is None or e <= best_e:
            best, best_e = (k + 0.5) * frame_s, e
    return base + best


def keep_new(segments: list[Segment], cursor: float) -> list[Segment]:
    """Na sobreposição entre blocos, fica só o que começa a partir do corte anterior
    (pelo ponto médio, para não perder nem duplicar a frase na fronteira)."""
    return [s for s in segments if (s.start + s.end) / 2 >= cursor]


class LiveTranscriber:
    def __init__(self, transcriber, buffers: dict[str, AudioBuffer], cfg: dict,
                 on_segments: Callable[[list[Segment]], None], convlog=None):
        live = cfg["live"]
        self.tr = transcriber
        self.buffers = buffers
        self.min_s = float(live.get("min_block_s", 25))
        self.max_s = float(live.get("max_block_s", 35))
        self.overlap = float(live.get("overlap_s", 1.0))
        self.on_segments = on_segments
        self.convlog = convlog
        self.cursor = 0.0
        self.segments: list[Segment] = []
        self.last_speech_at = 0.0          # tempo (s da gravação) da última fala reconhecida
        self.blocks = 0
        self.busy_s = 0.0
        self._stop = threading.Event()
        self._final = threading.Event()
        self._thread: threading.Thread | None = None
        self.error: BaseException | None = None

    # ------------------------------------------------------------------ ciclo
    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="live-transcriber", daemon=True)
        self._thread.start()

    def available(self) -> float:
        return min(b.duration for b in self.buffers.values()) if self.buffers else 0.0

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                final = self._final.is_set()
                avail = self.available()
                if final:
                    while self.available() - self.cursor > 0.05:
                        self.process_block(final=True)
                    return
                if avail - self.cursor >= self.max_s:
                    self.process_block()
                    continue
            except Exception as e:  # noqa: BLE001 — a gravação continua; o fim refaz pelo WAV
                self.error = e
                log.exception("Falha na transcrição ao vivo")
                if self.convlog:
                    self.convlog.error("ao_vivo", "Falha na transcrição ao vivo", e)
                return
            self._stop.wait(1.0)

    def process_block(self, final: bool = False) -> list[Segment]:
        avail = self.available()
        if final:
            cut = avail
        else:
            probe = {k: b.read(self.cursor, self.cursor + self.max_s) for k, b in self.buffers.items()}
            cut = find_cut(list(probe.values()), self.cursor, self.min_s, self.max_s)
        start = max(0.0, self.cursor - self.overlap)
        t0 = time.monotonic()
        per_channel: dict[str, list[Segment]] = {}
        for ch, buf in self.buffers.items():
            audio = buf.read(start, cut)
            per_channel[ch] = keep_new(self.tr.transcribe_array(audio, ch, offset=start), self.cursor)
        new = merge_channels(per_channel.get("mic", []), per_channel.get("system", []))
        secs = time.monotonic() - t0
        self.busy_s += secs
        self.blocks += 1
        if new:
            self.last_speech_at = max(s.end for s in new)
            self.segments.extend(new)
            self.segments.sort(key=lambda s: (s.start, s.end))
        if self.convlog:
            self.convlog.info("ao_vivo", "Bloco transcrito", {
                "bloco": self.blocks, "inicio": round(self.cursor, 1), "fim": round(cut, 1),
                "segmentos": len(new), "segundos": round(secs, 1),
                "fator_tempo_real": round((cut - self.cursor) / secs, 1) if secs else None})
        self.cursor = cut
        if new:
            self.on_segments(new)
        return new

    def finish(self, timeout: float | None = None) -> list[Segment]:
        """Transcreve o que falta e para a thread. Devolve todos os segmentos."""
        self._final.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout)
        elif self.error is None:
            while self.available() - self.cursor > 0.05:
                self.process_block(final=True)
        return list(self.segments)

    def stop(self) -> None:
        self._stop.set()

    @property
    def lag_s(self) -> float:
        return max(0.0, self.available() - self.cursor)
