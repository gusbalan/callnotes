"""Gravação em dois canais: microfone (você) e áudio do sistema (os outros).

Usa WASAPI loopback via PyAudioWPatch, então funciona com qualquer app de reunião, sem bot
entrando na call. Cada canal vira:
- um WAV completo na taxa original (`mic.wav`, `system.wav`), para reprocessar depois;
- um `AudioBuffer` mono 16 kHz para a transcrição ao vivo.

Também mede o nível (dBFS) de cada canal para a forma de onda da pílula, preenche com
silêncio os buracos do loopback (que não entrega frames quando nada toca) para manter os
canais alinhados, grava silêncio durante a pausa e impede o Windows de suspender.
"""
from __future__ import annotations

import logging
import math
import threading
import time
import wave
from pathlib import Path

import numpy as np

from .live import AudioBuffer
from .transcriber import RATE

log = logging.getLogger(__name__)


class Resampler:
    """Converte blocos int16 (taxa original, 1–2 canais) para mono 16 kHz sem perder fase."""

    def __init__(self, rate: int, channels: int):
        self.rate, self.channels = rate, channels
        self.pos = 0.0           # posição fracionária na entrada (amostras)
        self.prev = np.zeros(0, np.float32)

    def __call__(self, data: bytes) -> np.ndarray:
        x = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
        if self.channels > 1:
            x = x.reshape(-1, self.channels).mean(axis=1)
        if self.rate == RATE:
            return x
        if self.rate % RATE == 0:            # 48 kHz -> fator inteiro, média simples (passa-baixas)
            k = self.rate // RATE
            x = np.concatenate([self.prev, x])
            n = len(x) // k
            self.prev = x[n * k:]
            return x[:n * k].reshape(n, k).mean(axis=1)
        step = self.rate / RATE              # 44,1 kHz etc.: interpolação linear contínua
        x = np.concatenate([self.prev, x])
        idx = np.arange(self.pos, len(x) - 1, step)
        out = np.interp(idx, np.arange(len(x)), x).astype(np.float32)
        nxt = self.pos + len(idx) * step
        keep = int(nxt)
        self.prev = x[keep:]
        self.pos = nxt - keep
        return out


def dbfs(samples: np.ndarray) -> float:
    if not samples.size:
        return -120.0
    rms = float(np.sqrt(np.mean(samples * samples)))
    return max(-120.0, 20 * math.log10(rms)) if rms > 0 else -120.0


class _ChannelWriter:
    def __init__(self, pa, pyaudio, device: dict, path: Path, t0: float, buffer: AudioBuffer,
                 is_paused):
        self.pyaudio = pyaudio
        self.path = path
        self.t0 = t0
        self.buffer = buffer
        self.is_paused = is_paused
        self.device_name = device["name"]
        self.channels = max(1, min(2, int(device["maxInputChannels"])))
        self.rate = int(device["defaultSampleRate"])
        self.bytes_per_frame = 2 * self.channels
        self.frames = 0
        self.gaps = 0
        self.resample = Resampler(self.rate, self.channels)

        self.wf = wave.open(str(path), "wb")
        self.wf.setnchannels(self.channels)
        self.wf.setsampwidth(2)
        self.wf.setframerate(self.rate)

        self.stream = pa.open(format=pyaudio.paInt16, channels=self.channels, rate=self.rate,
                              input=True, input_device_index=device["index"],
                              frames_per_buffer=2048, stream_callback=self._callback)
        log.info("Gravando %s de '%s' (%d Hz, %d ch)", path.name, device["name"], self.rate, self.channels)

    def _callback(self, in_data, frame_count, time_info, status):
        try:
            expected_before = int((time.monotonic() - self.t0) * self.rate) - frame_count
            gap = expected_before - self.frames
            if gap > self.rate // 5:
                self.wf.writeframes(b"\x00" * (gap * self.bytes_per_frame))
                self.frames += gap
                self.buffer.append_silence(int(gap * RATE / self.rate))
                self.gaps += 1
            if self.is_paused():
                in_data = b"\x00" * len(in_data)
            self.wf.writeframes(in_data)
            self.frames += frame_count
            mono = self.resample(in_data)
            self.buffer.append(mono)
            self.buffer.level_dbfs = dbfs(mono)
        except Exception:  # noqa: BLE001 — nunca derrubar o callback de áudio
            log.exception("Erro no callback de áudio (%s)", self.path.name)
        return (None, self.pyaudio.paContinue)

    def info(self) -> dict:
        return {"dispositivo": self.device_name, "taxa": self.rate, "canais": self.channels,
                "segundos": round(self.frames / self.rate, 1), "lacunas_preenchidas": self.gaps}

    def close(self) -> None:
        try:
            self.stream.stop_stream()
            self.stream.close()
        finally:
            self.wf.close()


class KeepAwake:
    """Impede a suspensão do Windows enquanto grava (SetThreadExecutionState numa thread própria)."""
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001

    def __init__(self):
        self._stop = threading.Event()
        self._t: threading.Thread | None = None

    def _run(self) -> None:
        try:
            import ctypes
            k = ctypes.windll.kernel32
            k.SetThreadExecutionState(self.ES_CONTINUOUS | self.ES_SYSTEM_REQUIRED)
            self._stop.wait()
            k.SetThreadExecutionState(self.ES_CONTINUOUS)
        except Exception:  # noqa: BLE001
            log.debug("SetThreadExecutionState indisponível", exc_info=True)

    def start(self) -> None:
        self._t = threading.Thread(target=self._run, name="keep-awake", daemon=True)
        self._t.start()

    def stop(self) -> None:
        self._stop.set()


class Recorder:
    def __init__(self, out_dir: Path):
        self.out_dir = Path(out_dir)
        self.writers: dict[str, _ChannelWriter] = {}
        self.buffers: dict[str, AudioBuffer] = {}
        self.pa = None
        self.started_at = 0.0
        self.duration_s = 0.0
        self.paused = False
        self.pauses: list[tuple[float, float | None]] = []
        self._awake = KeepAwake()
        self._t0 = 0.0

    def start(self) -> None:
        import pyaudiowpatch as pyaudio

        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.pa = pyaudio.PyAudio()
        wasapi = self.pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        self._t0 = t0 = time.monotonic()
        self.started_at = time.time()
        paused = lambda: self.paused  # noqa: E731

        for name, pick in (("system", lambda: self._loopback_device(wasapi)),
                           ("mic", lambda: self.pa.get_device_info_by_index(wasapi["defaultInputDevice"]))):
            try:
                buf = AudioBuffer()
                self.writers[name] = _ChannelWriter(self.pa, pyaudio, pick(), self.out_dir / f"{name}.wav",
                                                    t0, buf, paused)
                self.buffers[name] = buf
            except Exception:
                log.exception("Não consegui capturar o canal %s", name)

        if not self.writers:
            self.pa.terminate()
            raise RuntimeError("Nenhuma fonte de áudio disponível (microfone e saída de som)")
        self._awake.start()

    def _loopback_device(self, wasapi: dict) -> dict:
        speakers = self.pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
        if speakers.get("isLoopbackDevice"):
            return speakers
        for dev in self.pa.get_loopback_device_info_generator():
            if speakers["name"] in dev["name"]:
                return dev
        raise RuntimeError(f"Loopback não encontrado para '{speakers['name']}'")

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self._t0 if self._t0 else 0.0

    def levels(self) -> dict[str, float]:
        return {k: round(b.level_dbfs, 1) for k, b in self.buffers.items()}

    def pause(self) -> None:
        if not self.paused:
            self.paused = True
            self.pauses.append((self.elapsed, None))

    def resume(self) -> None:
        if self.paused:
            self.paused = False
            start, _ = self.pauses[-1]
            self.pauses[-1] = (start, self.elapsed)

    def devices(self) -> dict:
        return {k: w.info() for k, w in self.writers.items()}

    def stop(self) -> dict[str, Path]:
        paths: dict[str, Path] = {}
        for name, w in self.writers.items():
            try:
                w.close()
            except Exception:
                log.exception("Erro fechando canal %s", name)
            paths[name] = w.path
        if self.pa:
            self.pa.terminate()
        self._awake.stop()
        self.duration_s = time.time() - self.started_at
        return paths
