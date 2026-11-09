"""Autoteste do executável do agente (roda no build, em Windows)."""
from __future__ import annotations

import importlib
import tempfile
import traceback
from pathlib import Path

import numpy as np


def run(out: str | None) -> int:
    lines, failed = [], False
    progress = Path(out).with_suffix(".progress.txt") if out else None

    def check(name, fn):
        nonlocal failed
        if progress:   # registra antes de executar: se travar, sabemos onde
            with open(progress, "a", encoding="utf-8") as f:
                f.write(f"iniciando: {name}\n")
        try:
            info = fn()
            lines.append(f"OK    {name}" + (f" — {info}" if info else ""))
        except Exception as e:  # noqa: BLE001
            failed = True
            lines.append(f"FALHA {name}: {e!r}\n{traceback.format_exc()}")
        if progress:
            with open(progress, "a", encoding="utf-8") as f:
                f.write(lines[-1].splitlines()[0] + "\n")

    from .config import __version__
    check("versão", lambda: __version__)
    for mod in ("win32api", "win32event", "win32gui", "win32process", "winreg", "psutil", "pystray", "winotify",
                "requests", "PIL", "tkinter", "pyaudiowpatch"):
        check(mod, lambda m=mod: (importlib.import_module(m), "")[1])

    def audio():
        import pyaudiowpatch as pyaudio
        pa = pyaudio.PyAudio()
        try:
            return f"{pa.get_device_count()} dispositivos"
        finally:
            pa.terminate()
    check("áudio WASAPI", audio)

    def chunking():
        from .recorder import to_mono_16k, write_wav
        stereo = (np.sin(np.linspace(0, 200, 96000)) * 8000).astype(np.int16).repeat(2)
        mono = to_mono_16k(stereo.tobytes(), 48000, 2)
        assert len(mono) == 32000
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "00000_mic.wav"
            write_wav(p, mono)
            assert p.read_bytes()[:4] == b"RIFF"
        return "reamostragem 48k→16k e WAV"
    check("blocos de áudio", chunking)

    def detector():
        from .config import load_settings
        from .detector import diagnose_report
        return diagnose_report(load_settings()).splitlines()[0]
    check("detector", detector)

    def ui():
        import tkinter as tk
        from .ui import ConnectWindow, MeetingPopup
        root = tk.Tk()
        root.withdraw()
        p = MeetingPopup(root, "Microsoft Teams", "Reunião", timeout_s=5, consent=True,
                         on_start=lambda: None, on_dismiss=lambda: None, on_stop=lambda: None)
        p.to_recording()
        c = ConnectWindow(root, {"server": "https://x", "agent_key": ""}, lambda k, s: None, lambda: None)
        root.update()
        p.close()
        c.win.destroy()
        root.destroy()
        return "popup e tela de conexão"
    check("interface", ui)

    report = f"Agente selftest — {'FALHOU' if failed else 'OK'}\n\n" + "\n".join(lines) + "\n"
    if out:
        Path(out).write_text(report, encoding="utf-8")
    else:
        print(report)
    return 1 if failed else 0
