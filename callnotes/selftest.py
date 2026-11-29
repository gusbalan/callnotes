"""Autoteste do executável (`CallNotes.exe selftest --out arquivo.txt`).

Roda logo depois do PyInstaller (e pode ser rodado pelo usuário) para garantir que o .exe
instalado abre: carrega cada biblioteca empacotada (CTranslate2, onnxruntime, PyAudioWPatch,
pycaw), sobe o llama-server e confere uma resposta JSON por schema (se houver modelo), e abre a
interface (WebView2) com uma conversa de exemplo.
"""
from __future__ import annotations

import json
import tempfile
import threading
import traceback
from datetime import datetime
from pathlib import Path

SAMPLE_ATA = {
    "titulo": "POC PAM360 — Acme", "participantes": ["Gustavo", "Marina"],
    "visao_geral": "Alinhamento da POC.",
    "topicos": [{"titulo": "POC", "inicio": "00:01:00", "resumo": "Escopo.",
                 "pontos": [{"tipo": "acao", "tipo_label": "Item de ação", "descricao": "Enviar guia",
                             "responsavel": "Gustavo", "prazo": "sexta"}]}],
    "relevancia": {"itens_de_acao": [{"descricao": "Enviar guia", "responsavel": "Gustavo", "prazo": "sexta",
                                      "topico": "POC"}], "proximos_passos": []},
    "partes": [{"nome": "Marina", "lado": "Parceiro", "empresa": "Acme", "papel": None, "interesses": [],
                "contribuicoes": [], "evidencia": None, "e_usuario": False}],
    "falantes": {}, "assuntos_descartados": ["Futebol"], "estatisticas": {},
    "email": {"assunto": "Resumo", "corpo": "Oi, Marina!\n\nAbraço,\nGustavo", "para": ""},
}


def run_selftest(out: Path | None) -> int:
    results: list[str] = []
    failed = False

    def check(name, fn, optional: bool = False):
        nonlocal failed
        try:
            info = fn()
            results.append(f"OK    {name}" + (f" — {info}" if info else ""))
        except Exception as e:
            if optional:
                results.append(f"AVISO {name}: {e}")
                return
            failed = True
            results.append(f"FALHA {name}: {e!r}\n{traceback.format_exc()}")

    from . import __version__
    from .config import load_config

    cfg = load_config()
    check("versão", lambda: __version__)

    def libs_windows():
        import importlib
        for mod in ("win32api", "win32event", "win32gui", "win32process", "win32job", "win32clipboard",
                    "winreg", "win32com.shell.shell", "win32com.shell.shellcon"):
            importlib.import_module(mod)
        return "pywin32"
    check("pywin32", libs_windows)
    check("Pillow", lambda: __import__("PIL").__version__)
    check("pystray", lambda: __import__("pystray").Icon.__module__)
    check("winotify", lambda: bool(__import__("winotify")) and "")
    check("PyYAML", lambda: __import__("yaml").__version__)
    check("numpy", lambda: __import__("numpy").__version__)

    def audio():
        import pyaudiowpatch as pyaudio
        pa = pyaudio.PyAudio()
        try:
            return f"{pa.get_device_count()} dispositivos de áudio"
        finally:
            pa.terminate()
    check("PyAudioWPatch", audio)
    check("pycaw", lambda: bool(__import__("pycaw.pycaw", fromlist=["x"]).AudioUtilities) and "")
    # sem dispositivo de saída de som (ex.: servidor de build) o Windows não tem sessões: só aviso
    check("pycaw (sessões de áudio)",
          lambda: f"{len(__import__('pycaw.pycaw', fromlist=['x']).AudioUtilities.GetAllSessions())} sessões",
          optional=True)

    def whisper():
        import ctranslate2
        import onnxruntime
        from faster_whisper.utils import get_assets_path
        if not list(Path(get_assets_path()).glob("*.onnx")):
            raise RuntimeError("modelo VAD (silero .onnx) não foi empacotado")
        return f"ctranslate2 {ctranslate2.__version__}, onnxruntime {onnxruntime.__version__}"
    check("faster-whisper", whisper)

    def llama_bins():
        from . import hardware, models
        cpu, vk = models.llama_server_exe("cpu"), models.llama_server_exe("vulkan")
        if not cpu:
            raise RuntimeError("bin\\llama\\cpu\\llama-server.exe ausente")
        gpus = hardware.list_vulkan_gpus(vk) if vk else []
        return f"cpu ok, vulkan {'ok' if vk else 'ausente'}; GPUs: {', '.join(g.name for g in gpus) or 'nenhuma'}"
    check("llama.cpp (binários)", llama_bins)

    def llm_json():
        from .models import llm_path
        from .pipeline import make_llm
        if not llm_path(cfg):
            raise RuntimeError("modelo de texto ainda não baixado")
        llm = make_llm(cfg)
        try:
            data = llm.chat("Responda em JSON.", 'Devolva {"ok": true}.',
                            schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
                            max_tokens=20)
            return f"{llm.backend}: {data}"
        finally:
            llm.close()
    check("modelo de texto (JSON por schema)", llm_json, optional=True)

    def detector():
        from .detector import diagnose_report
        return diagnose_report(cfg).splitlines()[5].strip() or "ok"
    check("detector", detector)

    def gui():
        import webview

        from . import output
        from .transcriber import Segment
        from .ui import UI_DIR, Api

        with tempfile.TemporaryDirectory() as tmp:
            meta = output.build_meta("Microsoft Teams", "", datetime(2026, 10, 20, 9, 30), 1800)
            folder = output.new_conversation(tmp, meta)
            output.save_analysis(folder, json.loads(json.dumps(SAMPLE_ATA)), [Segment(60, 62, "mic", "Bom dia")],
                                 "Gustavo")

            class FakeAgent:
                def __init__(self):
                    self.cfg = {**cfg, "output": {"notes_dir": tmp}}
                    self.jobs, self.active, self.det = {}, None, cfg["detection"]

                notes_dir = Path(tmp)

                def status(self):
                    return {"state": "idle", "jobs": [], "notice": None, "prompt": None, "update": None,
                            "downloads": {}}

            result: dict = {}
            api = Api(FakeAgent(), None)
            win = webview.create_window("selftest", (UI_DIR / "index.html").as_uri(), js_api=api, hidden=True)

            def probe():
                import time
                for _ in range(60):
                    time.sleep(0.5)
                    try:
                        n = win.evaluate_js("document.querySelectorAll('.conv').length")
                        title = win.evaluate_js("document.getElementById('convTitle').textContent")
                        if n and title:
                            result.update(n=n, title=title)
                            break
                    except Exception:
                        continue
                win.destroy()

            threading.Thread(target=probe, daemon=True).start()
            webview.start(gui="edgechromium", private_mode=True)
            if result.get("title") != SAMPLE_ATA["titulo"]:
                raise RuntimeError(f"a interface não renderizou a conversa ({result})")
            api.save_email(folder.name, "", "Resumo (editado)", "x")
            if not output.read_ata(folder)["email"]["assunto"].endswith("(editado)"):
                raise RuntimeError("edição do e-mail não foi salva")
        return f"WebView2 renderizou {result['n']} conversa(s); e-mail salvo"
    check("interface", gui)

    report = f"ManageEngine CallNotes selftest — {'FALHOU' if failed else 'OK'}\n\n" + "\n".join(results) + "\n"
    if out:
        Path(out).write_text(report, encoding="utf-8")
    else:
        print(report)
    return 1 if failed else 0
