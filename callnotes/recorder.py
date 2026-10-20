"""Gravação em dois canais: microfone (você) e áudio do sistema (os outros).

Usa WASAPI loopback via PyAudioWPatch, então funciona com qualquer app de
reunião, sem bot entrando na call. Cada canal vira um WAV separado, o que dá
de graça a separação "eu" x "participantes".
"""
from __future__ import annotations

import logging
import time
import wave
from pathlib import Path

log = logging.getLogger(__name__)


class _ChannelWriter:
    def __init__(self, pa, pyaudio, device: dict, path: Path, t0: float):
        self.pyaudio = pyaudio
        self.path = path
        self.t0 = t0
        self.channels = max(1, min(2, int(device["maxInputChannels"])))
        self.rate = int(device["defaultSampleRate"])
        self.bytes_per_frame = 2 * self.channels
        self.frames = 0

        self.wf = wave.open(str(path), "wb")
        self.wf.setnchannels(self.channels)
        self.wf.setsampwidth(2)
        self.wf.setframerate(self.rate)

        self.stream = pa.open(format=pyaudio.paInt16, channels=self.channels, rate=self.rate,
                              input=True, input_device_index=device["index"],
                              frames_per_buffer=2048, stream_callback=self._callback)
        log.info("Gravando %s de '%s' (%d Hz, %d ch)", path.name, device["name"],
                 self.rate, self.channels)

    def _callback(self, in_data, frame_count, time_info, status):
        # O loopback do WASAPI não entrega frames quando nada está tocando.
        # Preenchemos o buraco com silêncio para manter os dois canais
        # alinhados no tempo.
        expected_before = int((time.monotonic() - self.t0) * self.rate) - frame_count
        gap = expected_before - self.frames
        if gap > self.rate // 5:
            self.wf.writeframes(b"\x00" * (gap * self.bytes_per_frame))
            self.frames += gap
        self.wf.writeframes(in_data)
        self.frames += frame_count
        return (None, self.pyaudio.paContinue)

    def close(self) -> None:
        try:
            self.stream.stop_stream()
            self.stream.close()
        finally:
            self.wf.close()


class Recorder:
    def __init__(self, out_dir: Path):
        self.out_dir = Path(out_dir)
        self.writers: dict[str, _ChannelWriter] = {}
        self.pa = None
        self.started_at = 0.0
        self.duration_s = 0.0

    def start(self) -> None:
        import pyaudiowpatch as pyaudio

        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.pa = pyaudio.PyAudio()
        wasapi = self.pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        t0 = time.monotonic()
        self.started_at = time.time()

        try:
            dev = self._loopback_device(wasapi)
            self.writers["system"] = _ChannelWriter(self.pa, pyaudio, dev,
                                                    self.out_dir / "system.wav", t0)
        except Exception:
            log.exception("Não consegui capturar o áudio do sistema")

        try:
            mic = self.pa.get_device_info_by_index(wasapi["defaultInputDevice"])
            self.writers["mic"] = _ChannelWriter(self.pa, pyaudio, mic,
                                                 self.out_dir / "mic.wav", t0)
        except Exception:
            log.exception("Não consegui capturar o microfone")

        if not self.writers:
            self.pa.terminate()
            raise RuntimeError("Nenhuma fonte de áudio disponível")

    def _loopback_device(self, wasapi: dict) -> dict:
        speakers = self.pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
        if speakers.get("isLoopbackDevice"):
            return speakers
        for dev in self.pa.get_loopback_device_info_generator():
            if speakers["name"] in dev["name"]:
                return dev
        raise RuntimeError(f"Loopback não encontrado para '{speakers['name']}'")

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
        self.duration_s = time.time() - self.started_at
        return paths
