"""Simula um app de reunião para o detector do CallNotes.

Rode com uma cópia do python.exe renomeada para Zoom.exe: o Windows passa a registrar
"Zoom.exe" usando o microfone (ConsentStore), este processo toca o áudio da call no alto-falante
(sessão de saída ativa) e mantém um socket UDP aberto — exatamente os três sinais que o
detector combina. Ao fim do áudio, solta o microfone (fim da call).

    Zoom.exe tests/e2e/fake_meeting.py call.wav [--lead 5] [--tail 5]
"""
from __future__ import annotations

import argparse
import socket
import time
import wave


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("wav")
    p.add_argument("--lead", type=float, default=8, help="segundos com o mic aberto antes de começar a falar")
    p.add_argument("--tail", type=float, default=4)
    a = p.parse_args()

    import pyaudiowpatch as pyaudio

    pa = pyaudio.PyAudio()
    wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
    mic = pa.get_device_info_by_index(wasapi["defaultInputDevice"])
    spk = pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.bind(("0.0.0.0", 0))                       # "mídia" da call
    mic_stream = pa.open(format=pyaudio.paInt16, channels=1, rate=int(mic["defaultSampleRate"]), input=True,
                         input_device_index=mic["index"], frames_per_buffer=1024)
    with wave.open(a.wav) as w:
        rate, data = w.getframerate(), w.readframes(w.getnframes())
    out_rate = int(spk["defaultSampleRate"])
    import numpy as np
    x = np.frombuffer(data, dtype=np.int16).astype(np.float32)
    if rate != out_rate:
        n = int(len(x) * out_rate / rate)
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    ch = max(1, min(2, int(spk["maxOutputChannels"])))
    pcm = np.repeat(x.astype(np.int16)[:, None], ch, axis=1).tobytes()
    out = pa.open(format=pyaudio.paInt16, channels=ch, rate=out_rate, output=True,
                  output_device_index=spk["index"])
    silence = b"\x00" * (1024 * ch * 2)
    print(f"call simulada: microfone aberto, UDP {udp.getsockname()}, tocando {len(x) / out_rate:.0f}s", flush=True)
    t_end = time.monotonic() + a.lead
    while time.monotonic() < t_end:                 # "toque" de silêncio: sessão de saída ativa
        mic_stream.read(1024, exception_on_overflow=False)
        out.write(silence)
    step = 1024 * ch * 2
    for i in range(0, len(pcm), step):
        out.write(pcm[i:i + step])
        if mic_stream.get_read_available() >= 1024:
            mic_stream.read(1024, exception_on_overflow=False)
    t_end = time.monotonic() + a.tail
    while time.monotonic() < t_end:
        mic_stream.read(1024, exception_on_overflow=False)
        out.write(silence)
    mic_stream.close()
    out.close()
    pa.terminate()
    udp.close()
    print("call simulada encerrada", flush=True)


if __name__ == "__main__":
    main()
