"""Gravação em blocos de 30 s, dois canais: microfone (você) e áudio do PC (os outros).

WASAPI loopback via PyAudioWPatch: funciona com qualquer ferramenta de reunião
(Teams, Zoom, Meet, Zoho Meeting, Webex...), sem bot na call. Cada bloco vira
um WAV mono 16 kHz por canal em outbox/<sessão>/, e o uploader envia ao Catalyst.
Nenhuma IA roda aqui.
"""
from __future__ import annotations

import logging
import threading
import time
import wave
from pathlib import Path
from typing import Callable

import numpy as np

log = logging.getLogger(__name__)

CHUNK_SECONDS = 30
TARGET_RATE = 16000


def to_mono_16k(raw: bytes, rate: int, channels: int) -> np.ndarray:
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    if channels > 1 and len(audio):
        audio = audio[: len(audio) - len(audio) % channels].reshape(-1, channels).mean(axis=1)
    if rate != TARGET_RATE and len(audio):
        n = int(round(len(audio) * TARGET_RATE / rate))
        audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio)
    return np.clip(audio, -32768, 32767).astype(np.int16)


def write_wav(path: Path, samples: np.ndarray) -> None:
    tmp = path.with_suffix(".part")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(TARGET_RATE)
        w.writeframes(samples.tobytes())
    tmp.replace(path)


class _Channel:
    def __init__(self, pa, pyaudio, device: dict, name: str, t0: float):
        self.name, self.pyaudio, self.t0 = name, pyaudio, t0
        self.channels = max(1, min(2, int(device["maxInputChannels"])))
        self.rate = int(device["defaultSampleRate"])
        self.frame_bytes = 2 * self.channels
        self.frames = 0
        self.buf = bytearray()
        self.lock = threading.Lock()
        self.device_name = device["name"]
        self.stream = pa.open(format=pyaudio.paInt16, channels=self.channels, rate=self.rate, input=True,
                              input_device_index=device["index"], frames_per_buffer=2048,
                              stream_callback=self._callback)

    def _callback(self, in_data, frame_count, time_info, status):
        # O loopback não entrega quadros quando nada toca: completa com silêncio
        # para os dois canais ficarem alinhados no tempo.
        expected = int((time.monotonic() - self.t0) * self.rate) - frame_count
        gap = expected - self.frames
        with self.lock:
            if gap > self.rate // 5:
                self.buf += b"\x00" * (gap * self.frame_bytes)
                self.frames += gap
            self.buf += in_data
            self.frames += frame_count
        return (None, self.pyaudio.paContinue)

    def cut(self) -> bytes:
        # completa até "agora" antes de cortar (silêncio no fim do bloco)
        expected = int((time.monotonic() - self.t0) * self.rate)
        with self.lock:
            gap = expected - self.frames
            if gap > self.rate // 5:
                self.buf += b"\x00" * (gap * self.frame_bytes)
                self.frames += gap
            data, self.buf = bytes(self.buf), bytearray()
        return data

    def close(self) -> None:
        try:
            self.stream.stop_stream()
            self.stream.close()
        except Exception:  # noqa: BLE001
            log.debug("Erro fechando canal %s", self.name, exc_info=True)


class ChunkRecorder:
    def __init__(self, session_dir: Path, on_chunk: Callable[[int, list[str]], None]):
        self.dir = Path(session_dir)
        self.on_chunk = on_chunk
        self.channels: dict[str, _Channel] = {}
        self.seq = 0
        self.pa = None
        self.started_at = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.devices: dict[str, str] = {}

    def start(self) -> list[str]:
        import pyaudiowpatch as pyaudio

        self.dir.mkdir(parents=True, exist_ok=True)
        self.pa = pyaudio.PyAudio()
        wasapi = self.pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        t0 = time.monotonic()
        self.started_at = time.time()
        errors = []
        try:
            self.channels["system"] = _Channel(self.pa, pyaudio, self._loopback(wasapi), "system", t0)
        except Exception as e:  # noqa: BLE001
            errors.append(f"áudio do sistema: {e}")
            log.exception("Não consegui capturar o áudio do sistema")
        try:
            mic = self.pa.get_device_info_by_index(wasapi["defaultInputDevice"])
            self.channels["mic"] = _Channel(self.pa, pyaudio, mic, "mic", t0)
        except Exception as e:  # noqa: BLE001
            errors.append(f"microfone: {e}")
            log.exception("Não consegui capturar o microfone")
        if not self.channels:
            self.pa.terminate()
            raise RuntimeError("Nenhuma fonte de áudio disponível (" + "; ".join(errors) + ")")
        self.devices = {k: c.device_name for k, c in self.channels.items()}
        self._thread = threading.Thread(target=self._loop, name="chunker", daemon=True)
        self._thread.start()
        return list(self.channels)

    def _loopback(self, wasapi: dict) -> dict:
        speakers = self.pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
        if speakers.get("isLoopbackDevice"):
            return speakers
        for dev in self.pa.get_loopback_device_info_generator():
            if speakers["name"] in dev["name"]:
                return dev
        raise RuntimeError(f"Loopback não encontrado para '{speakers['name']}'")

    def _loop(self) -> None:
        while not self._stop.wait(CHUNK_SECONDS):
            self._flush()

    def _flush(self) -> None:
        seq = self.seq
        self.seq += 1
        names = list(self.channels)
        for name, ch in self.channels.items():
            samples = to_mono_16k(ch.cut(), ch.rate, ch.channels)
            write_wav(self.dir / f"{seq:05d}_{name}.wav", samples)
        try:
            self.on_chunk(seq, names)
        except Exception:  # noqa: BLE001
            log.exception("Falha ao notificar bloco %s", seq)

    def stop(self) -> dict:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        self._flush()   # último bloco (parcial)
        for ch in self.channels.values():
            ch.close()
        if self.pa:
            self.pa.terminate()
        return {"chunks": self.seq, "duration_sec": int(time.time() - self.started_at),
                "channels": list(self.channels), "devices": self.devices}
