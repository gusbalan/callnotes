"""Gera o áudio de uma call simulada a partir de uma transcrição "[hh:mm:ss] Falante: texto".

Usa as vozes do Windows (SAPI): cada fala respeita o horário da transcrição (silêncio entre
elas) e o canal "Participantes" sai com outra entonação. Saída: WAV mono 16 kHz.

    python tests/e2e/make_call_audio.py tests/sample_call.txt saida.wav [--repeat N]
"""
from __future__ import annotations

import argparse
import re
import tempfile
import wave
from pathlib import Path

import numpy as np

LINE = re.compile(r"^\[(\d+):(\d{2}):(\d{2})\]\s*([^:]+):\s*(.*)$")


def speak(text: str, other: bool, rate: int = 16000) -> np.ndarray:
    import win32com.client

    voice = win32com.client.Dispatch("SAPI.SpVoice")
    for v in voice.GetVoices():
        if "pt-BR" in v.GetDescription() or "Portuguese" in v.GetDescription() or "Maria" in v.GetDescription():
            voice.Voice = v
            break
    fmt = win32com.client.Dispatch("SAPI.SpAudioFormat")
    fmt.Type = 18                                   # SAFT16kHz16BitMono
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "f.wav")
        stream = win32com.client.Dispatch("SAPI.SpFileStream")
        stream.Format = fmt
        stream.Open(path, 3)                        # SSFMCreateForWrite
        voice.AudioOutputStream = stream
        safe = text.replace("&", "e").replace("<", " ").replace(">", " ")
        xml = f'<pitch absmiddle="-6"><rate absspeed="1">{safe}</rate></pitch>' if other else safe
        voice.Speak(xml, 8)                         # SVSFIsXML
        stream.Close()
        with wave.open(path) as w:
            return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).copy()


def build(transcript: Path, me: str = "Gustavo", repeat: int = 1, rate: int = 16000) -> np.ndarray:
    lines = [m for m in (LINE.match(l.strip()) for l in transcript.read_text(encoding="utf-8").splitlines()) if m]
    pieces: list[np.ndarray] = []
    cursor = 0
    for r in range(repeat):
        base = r * (int(lines[-1].group(1)) * 3600 + int(lines[-1].group(2)) * 60 + int(lines[-1].group(3)) + 8)
        for m in lines:
            t = base + int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
            start = t * rate
            if start > cursor:
                pieces.append(np.zeros(start - cursor, np.int16))
                cursor = start
            audio = speak(m.group(5), other=m.group(4).strip() != me)
            pieces.append(audio)
            cursor += len(audio) + int(0.4 * rate)
            pieces.append(np.zeros(int(0.4 * rate), np.int16))
    return np.concatenate(pieces)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("transcript", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--repeat", type=int, default=1)
    a = p.parse_args()
    audio = build(a.transcript, repeat=a.repeat)
    with wave.open(str(a.out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(audio.tobytes())
    print(f"{a.out}: {len(audio) / 16000:.0f}s")


if __name__ == "__main__":
    main()
