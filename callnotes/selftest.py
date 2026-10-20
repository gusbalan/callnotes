"""Autoteste do executável (`CallNotes.exe selftest --out arquivo.txt`).

Roda no servidor Windows do build, logo depois do PyInstaller, para garantir
que o .exe instalado abre: carrega cada biblioteca empacotada (inclusive as
DLLs do llama.cpp e do CTranslate2), monta a janela principal e o popup com uma
reunião de exemplo e confere a gramática JSON da IA local.
"""
from __future__ import annotations

import json
import tempfile
import traceback
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

SAMPLE_ATA = {
    "titulo": "POC PAM360 — Acme", "participantes": ["Gustavo", "Marina"],
    "visao_geral": "Alinhamento da POC.",
    "topicos": [{"titulo": "POC", "inicio": "00:01:00", "resumo": "Escopo.",
                 "pontos": [{"descricao": "Enviar guia", "categoria": "Item de ação",
                             "responsavel": "Gustavo", "prazo": "sexta"}]}],
    "itens_de_acao": [{"descricao": "Enviar guia", "responsavel": "Gustavo", "prazo": "sexta",
                       "topico": "POC"}],
    "proximos_passos": [], "assuntos_descartados": ["Futebol"],
    "email": {"assunto": "Resumo", "corpo": "Oi, Marina!\n\nAbraço,\nGustavo", "para": ""},
}


def run_selftest(out: Path | None) -> int:
    results: list[str] = []
    failed = False

    def check(name, fn):
        nonlocal failed
        try:
            info = fn()
            results.append(f"OK    {name}" + (f" — {info}" if info else ""))
        except Exception as e:
            failed = True
            results.append(f"FALHA {name}: {e!r}\n{traceback.format_exc()}")

    from . import __version__
    from .config import load_config

    cfg = load_config()
    check("versão", lambda: __version__)

    def libs_windows():
        import importlib
        for mod in ("win32api", "win32event", "win32gui", "win32process", "winreg",
                    "win32com.shell.shell", "win32com.shell.shellcon"):
            importlib.import_module(mod)
        return "pywin32"
    check("pywin32", libs_windows)
    check("tkinter", lambda: __import__("tkinter").TkVersion)
    check("Pillow", lambda: __import__("PIL").__version__)
    check("pystray", lambda: __import__("pystray").Icon.__module__)
    check("winotify", lambda: bool(__import__("winotify")) and "")
    check("PyYAML", lambda: __import__("yaml").__version__)

    def audio():
        import pyaudiowpatch as pyaudio
        pa = pyaudio.PyAudio()
        try:
            return f"{pa.get_device_count()} dispositivos de áudio"
        finally:
            pa.terminate()
    check("PyAudioWPatch", audio)

    def whisper():
        import ctranslate2
        import onnxruntime
        from faster_whisper.utils import get_assets_path
        assets = list(Path(get_assets_path()).glob("*.onnx"))
        if not assets:
            raise RuntimeError("modelo VAD (silero .onnx) não foi empacotado")
        return f"ctranslate2 {ctranslate2.__version__}, onnxruntime {onnxruntime.__version__}"
    check("faster-whisper", whisper)

    def llama():
        import llama_cpp
        from llama_cpp import llama_cpp as lib
        lib.llama_backend_init()
        return f"llama-cpp-python {llama_cpp.__version__}, sistema: " \
               f"{lib.llama_print_system_info().decode(errors='ignore')[:120]}"
    check("llama.cpp", llama)

    def grammar():
        from llama_cpp.llama_grammar import LlamaGrammar, json_schema_to_gbnf
        from .summarizer import CHUNK_SCHEMA, OVERVIEW_SCHEMA
        for schema in (CHUNK_SCHEMA, OVERVIEW_SCHEMA):
            LlamaGrammar.from_string(json_schema_to_gbnf(json.dumps(schema)), verbose=False)
        return "esquemas compilados"
    check("gramática JSON", grammar)

    def detector():
        from .detector import diagnose_report
        return diagnose_report(cfg).splitlines()[4].strip() or "ok"
    check("detector", detector)

    def gui():
        import tkinter as tk

        from .main_window import MainWindow
        from .output import save_note
        from .pipeline import build_meta
        from .popup import MeetingPopup
        from .detector import CallSignal
        from .transcriber import Segment

        with tempfile.TemporaryDirectory() as tmp:
            meta = build_meta("Microsoft Teams", "", "", datetime(2026, 10, 20, 9, 30), 1800)
            folder = save_note(json.loads(json.dumps(SAMPLE_ATA)), meta,
                               [Segment(60, 62, "Gustavo", "Bom dia")], tmp)
            root = tk.Tk()
            root.withdraw()
            agent = SimpleNamespace(cfg=cfg, toggle_recording=lambda: None, install_update=lambda: None)
            win = MainWindow(root, agent, tmp)
            win.show(folder, "E-mail")
            win.set_status("Gravando Teams", "recording")
            win.set_live([{"kind": "processing", "label": "Processando — Teams", "detail": "Transcrevendo"}])
            win.show_update("9.9.9")
            win.editor.subject.insert("end", " (editado)")
            win.editor._changed()
            win.editor.flush()
            popup = MeetingPopup(root, CallSignal("t", "Microsoft Teams"), timeout_s=5,
                                 timeout_starts=False, consent_reminder=True,
                                 on_start=lambda: None, on_dismiss=lambda: None, on_stop=lambda: None)
            popup.to_recording()
            root.update()
            popup.close()
            win.hide()
            root.destroy()
            saved = json.loads((folder / "ata.json").read_text(encoding="utf-8"))
            if not saved["email"]["assunto"].endswith("(editado)"):
                raise RuntimeError("edição do e-mail não foi salva")
        return "janela principal, popup e editor"
    check("interface", gui)

    report = f"CallNotes selftest — {'FALHOU' if failed else 'OK'}\n\n" + "\n".join(results) + "\n"
    if out:
        Path(out).write_text(report, encoding="utf-8")
    else:
        print(report)
    return 1 if failed else 0
