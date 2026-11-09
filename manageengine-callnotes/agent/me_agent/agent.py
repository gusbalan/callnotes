"""Agente do Windows do ManageEngine CallNotes.

Fica na bandeja, detecta reuniões em qualquer ferramenta, mostra o popup
"Reunião iniciada" e, se você iniciar a transcrição, grava o áudio em blocos e
envia ao Catalyst — onde acontecem a transcrição e a análise. Nada de IA roda
no computador.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import sys
import threading
import time
import traceback
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .api import ApiError, CallNotesApi
from .config import APP_DIR, LOG_FILE, OUTBOX, __version__, load_settings, save_settings, web_url
from .detector import CallSignal, Detector
from .uploader import Uploader, read_session, write_session

log = logging.getLogger("me_agent")
SHOW_EVENT = "Local\\MECallNotesAgentShow"
MUTEX = "Local\\MECallNotesAgent"


@dataclass
class Active:
    signal: CallSignal
    recorder: object
    session_dir: Path
    started: float
    manual: bool = False
    last_seen: float = field(default_factory=time.monotonic)


def _icon(state: str):
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, 62, 62), radius=14, fill=(35, 31, 32))
    arcs = [(202, 32, 49), (0, 154, 80), (0, 120, 182), (255, 205, 34)]
    if state == "recording":
        d.ellipse((18, 18, 46, 46), fill=(202, 32, 49))
    else:
        for i, color in enumerate(arcs):
            r = 14 + i * 7
            d.arc((50 - r, 54 - r, 50 + r, 54 + r), start=180, end=270, fill=color, width=5)
    if state == "offline":
        d.ellipse((44, 44, 60, 60), fill=(189, 189, 189))
    return img


class Agent:
    def __init__(self):
        self.settings = load_settings()
        self.det = self.settings["detection"]
        self.detector = Detector(self.settings)
        self.lock = threading.RLock()
        self.ui: queue.Queue = queue.Queue()
        self.stop = threading.Event()
        self.active: Active | None = None
        self.ignored: set[str] = set()
        self.prompting: set[str] = set()
        self.popup = None
        self.connect_win = None
        self.upload_status = ""
        self.auth_ok = bool(self.settings.get("agent_key"))
        self.icon = None
        self.root = None
        OUTBOX.mkdir(parents=True, exist_ok=True)
        self.uploader = Uploader(OUTBOX, self._api, self._on_upload_status, self._on_auth_error)

    # ------------------------------------------------------------ API
    def _api(self) -> CallNotesApi | None:
        key = self.settings.get("agent_key")
        return CallNotesApi(self.settings["server"], key) if key else None

    def remote_log(self, level: str, event: str, message: str, details: dict | None = None,
                   conversation_id: str | None = None) -> None:
        api = self._api()
        if api:
            threading.Thread(target=api.log, kwargs=dict(level=level, event=event, message=message,
                             details=details, conversation_id=conversation_id), daemon=True).start()

    def _on_upload_status(self, text: str) -> None:
        self.upload_status = text
        self._refresh_tray()

    def _on_auth_error(self) -> None:
        if self.auth_ok:
            self.auth_ok = False
            self.ui.put(("connect",))
        self._refresh_tray()

    # ------------------------------------------------------------ início
    def run(self) -> None:
        import tkinter as tk

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.report_callback_exception = lambda *exc: self._fatal_ui(exc)
        self._build_tray()
        for target, name in ((self._detect_loop, "detector"), (self._show_loop, "show-event")):
            threading.Thread(target=target, name=name, daemon=True).start()
        if not self.settings.get("agent_key"):
            self.ui.put(("connect",))
        else:
            threading.Thread(target=self._check_key, daemon=True).start()
        self.root.after(200, self._pump)
        self.root.mainloop()

    def _check_key(self) -> None:
        try:
            me = self._api().me()
            self.auth_ok = True
            log.info("Conectado como %s", me.get("user", {}).get("email"))
        except ApiError as e:
            if e.status == 401:
                self._on_auth_error()
        except Exception:  # noqa: BLE001
            log.warning("CallNotes inacessível agora; os blocos ficam na fila", exc_info=True)
        self._refresh_tray()

    def _fatal_ui(self, exc) -> None:
        text = "".join(traceback.format_exception(*exc))
        log.error("Erro na interface:\n%s", text)
        self.remote_log("error", "agent_ui_error", "Erro na interface do agente", {"traceback": text})

    # ------------------------------------------------------------ detecção
    def _detect_loop(self) -> None:
        while not self.stop.is_set():
            try:
                self._tick()
            except Exception as e:  # noqa: BLE001
                log.exception("Erro na detecção")
                self.remote_log("error", "agent_detection_error", str(e), {"traceback": traceback.format_exc()})
            self.stop.wait(float(self.det["poll_interval_s"]))

    def _tick(self) -> None:
        signals = self.detector.poll()
        keys = set(signals)
        with self.lock:
            self.ignored &= keys
            for k in self.prompting - keys:
                self.prompting.discard(k)
                self.ui.put(("cancel_prompt", k))
            if self.active:
                if self.active.manual:
                    return
                if self.active.signal.key in keys:
                    self.active.last_seen = time.monotonic()
                elif time.monotonic() - self.active.last_seen >= float(self.det["end_grace_s"]):
                    log.info("Fim da reunião detectado")
                    self._finish()
                return
            for k, sig in signals.items():
                if k in self.ignored or k in self.prompting:
                    continue
                log.info("Reunião detectada: %s %s", sig.platform, sig.title)
                if self.det.get("auto_start"):
                    if self._start(sig):
                        self.ui.put(("recording_popup",))
                else:
                    self.prompting.add(k)
                    self.ui.put(("prompt", sig))
                break

    # ------------------------------------------------------------ fila de UI
    def _pump(self) -> None:
        try:
            while True:
                kind, *args = self.ui.get_nowait()
                try:
                    self._handle(kind, *args)
                except Exception:  # noqa: BLE001
                    log.exception("Erro no evento de interface %s", kind)
                if kind == "quit":
                    return
        except queue.Empty:
            pass
        self.root.after(200, self._pump)

    def _handle(self, kind: str, *args) -> None:
        from .ui import ConnectWindow, MeetingPopup

        if kind == "prompt":
            sig = args[0]
            if self.popup or self.active:
                return
            self.popup = MeetingPopup(
                self.root, sig.platform, sig.title, timeout_s=int(self.det["popup_timeout_s"]),
                consent=bool(self.settings.get("consent_reminder", True)),
                on_start=lambda: self._accept(sig), on_dismiss=lambda: self._dismiss(sig),
                on_stop=self._stop_recording)
        elif kind == "cancel_prompt":
            if self.popup and self.popup.state == "prompt":
                self.popup.close()
                self.popup = None
        elif kind == "recording_popup":
            with self.lock:
                active = self.active
            if active:
                if self.popup:
                    self.popup.close()
                self.popup = MeetingPopup(self.root, active.signal.platform, "", timeout_s=0, consent=False,
                                          on_start=lambda: None, on_dismiss=lambda: None,
                                          on_stop=self._stop_recording)
                self.popup.to_recording(active.started)
        elif kind == "close_popup":
            if self.popup:
                self.popup.close()
                self.popup = None
        elif kind == "connect":
            if self.connect_win and self.connect_win.win.winfo_exists():
                self.connect_win.win.lift()
                return
            self.connect_win = ConnectWindow(self.root, self.settings, self._save_key, self.open_web)
        elif kind == "quit":
            self._quit()

    # ------------------------------------------------------------ ações
    def _save_key(self, key: str, server: str) -> str | None:
        if not key.startswith("mecn_"):
            return "Chave inválida. Gere uma em “Conectar agente do Windows” no CallNotes."
        server = (server or self.settings["server"]).rstrip("/")
        try:
            me = CallNotesApi(server, key).me()
        except ApiError as e:
            return "Chave recusada pelo CallNotes." if e.status == 401 else f"Erro do servidor: {e}"
        except Exception as e:  # noqa: BLE001
            return f"Não consegui acessar o CallNotes ({e}). Verifique a internet ou o endereço."
        self.settings["agent_key"], self.settings["server"] = key, server
        save_settings(self.settings)
        self.auth_ok = True
        self.uploader.notify()
        self._refresh_tray()
        self.remote_log("info", "agent_connected", "Agente conectado", {"user": me.get("user")})
        _toast("CallNotes conectado", f"Pronto para transcrever as reuniões de {me['user'].get('email', '')}.")
        return None

    def open_web(self) -> None:
        webbrowser.open(web_url(self.settings))

    def _accept(self, sig: CallSignal) -> None:
        with self.lock:
            self.prompting.discard(sig.key)
            ok = self.active is None and self._start(sig)
        if ok and self.popup:
            self.popup.to_recording(time.time())
        elif self.popup:
            self.popup.close()
            self.popup = None

    def _dismiss(self, sig: CallSignal) -> None:
        with self.lock:
            self.prompting.discard(sig.key)
            self.ignored.add(sig.key)
        self.popup = None

    def _start(self, sig: CallSignal, manual: bool = False) -> bool:
        from .recorder import ChunkRecorder

        if not self.settings.get("agent_key"):
            self.ui.put(("connect",))
            return False
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        d = OUTBOX / stamp
        d.mkdir(parents=True, exist_ok=True)
        session = {"conv_id": None, "platform": sig.platform, "title": "", "finished": False,
                   "started_at": datetime.now(timezone.utc).isoformat(), "channels": [], "chunks": 0}
        write_session(d, session)
        rec = ChunkRecorder(d, on_chunk=lambda seq, chans: self.uploader.notify())
        try:
            channels = rec.start()
        except Exception as e:  # noqa: BLE001
            log.exception("Falha ao iniciar a gravação")
            self.remote_log("error", "agent_recording_failed", str(e), {"traceback": traceback.format_exc(),
                                                                         "platform": sig.platform})
            _toast("CallNotes", f"Não consegui gravar: {e}")
            import shutil
            shutil.rmtree(d, ignore_errors=True)
            self.ignored.add(sig.key)
            return False
        session.update(channels=channels, devices=rec.devices)
        write_session(d, session)
        self.active = Active(sig, rec, d, time.time(), manual)
        self.uploader.notify()
        self._refresh_tray()
        log.info("Gravando %s (%s)", sig.platform, channels)
        return True

    def _stop_recording(self) -> None:
        with self.lock:
            self._finish()
        self.popup = None

    def _finish(self) -> None:
        a, self.active = self.active, None
        if not a:
            return
        info = a.recorder.stop()
        s = read_session(a.session_dir)
        s.update(finished=True, chunks=info["chunks"], duration_sec=info["duration_sec"], channels=info["channels"])
        write_session(a.session_dir, s)
        self.ignored.add(a.signal.key)
        self.ui.put(("close_popup",))
        self.uploader.notify()
        self._refresh_tray()
        _toast("Gravação encerrada", "O áudio está sendo enviado. A análise aparece no CallNotes em alguns minutos.",
               web_url(self.settings))

    def toggle_recording(self) -> None:
        with self.lock:
            if self.active:
                self._finish()
                return
            ok = self._start(CallSignal("manual", "Gravação manual"), manual=True)
        if ok:
            self.ui.put(("recording_popup",))

    # ------------------------------------------------------------ bandeja
    def _status_text(self) -> str:
        if not self.settings.get("agent_key") or not self.auth_ok:
            return "Não conectado — clique em Conectar"
        if self.active:
            return f"Gravando: {self.active.signal.platform}"
        return self.upload_status or "Aguardando reuniões"

    def _build_tray(self) -> None:
        import pystray
        from pystray import Menu, MenuItem as Item

        self.icon = pystray.Icon(
            "MECallNotes", _icon("idle"), "ManageEngine CallNotes",
            menu=Menu(
                Item("Abrir o CallNotes", lambda: self.open_web(), default=True),
                Item(lambda _i: self._status_text(), None, enabled=False),
                Menu.SEPARATOR,
                Item(lambda _i: "Encerrar gravação" if self.active else "Gravar agora",
                     lambda: self.root.after(0, self.toggle_recording)),
                Item("Conectar / trocar chave", lambda: self.ui.put(("connect",))),
                Menu.SEPARATOR,
                Item("Diagnóstico de detecção", lambda: self._diagnose()),
                Item("Abrir log do agente", lambda: os.startfile(LOG_FILE)),
                Item(f"Versão {__version__}", None, enabled=False),
                Item("Sair", lambda: self.ui.put(("quit",))),
            ))
        self.icon.run_detached()

    def _refresh_tray(self) -> None:
        if not self.icon:
            return
        try:
            state = "recording" if self.active else ("offline" if not self.auth_ok else "idle")
            self.icon.icon = _icon(state)
            self.icon.title = f"ManageEngine CallNotes — {self._status_text()}"[:120]
            self.icon.update_menu()
        except Exception:  # noqa: BLE001
            log.debug("Falha atualizando ícone", exc_info=True)

    def _diagnose(self) -> None:
        import subprocess

        from .detector import diagnose_report

        path = APP_DIR / "diagnostico.txt"
        report = diagnose_report(self.settings)
        path.write_text(report, encoding="utf-8")
        self.remote_log("info", "agent_diagnostics", "Diagnóstico de detecção", {"report": report})
        subprocess.Popen(["notepad.exe", str(path)])

    def _show_loop(self) -> None:
        try:
            import win32event
        except ImportError:
            return
        ev = win32event.CreateEvent(None, False, False, SHOW_EVENT)
        while not self.stop.is_set():
            if win32event.WaitForSingleObject(ev, 1000) == win32event.WAIT_OBJECT_0:
                self.ui.put(("connect",) if not self.settings.get("agent_key") else ("noop",))
                self.open_web()

    def _quit(self) -> None:
        self.stop.set()
        with self.lock:
            if self.active:
                self._finish()
        if self.popup:
            self.popup.close()
        if self.icon:
            self.icon.stop()
        self.root.destroy()


def _toast(title: str, msg: str, launch: str = "") -> None:
    try:
        from winotify import Notification
        Notification(app_id="ManageEngine CallNotes", title=title, msg=msg, launch=launch).show()
    except Exception:  # noqa: BLE001
        log.info("[aviso] %s — %s", title, msg)


def setup_logging() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [RotatingFileHandler(LOG_FILE, maxBytes=2_000_000, backupCount=3, encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.excepthook = lambda *exc: log.critical("Erro não tratado:\n%s", "".join(traceback.format_exception(*exc)))


_MUTEX_HANDLE = None


def _single_instance() -> bool:
    global _MUTEX_HANDLE
    try:
        import win32api
        import win32event
        import winerror
    except ImportError:
        return True
    _MUTEX_HANDLE = win32event.CreateMutex(None, False, MUTEX)
    if win32api.GetLastError() != winerror.ERROR_ALREADY_EXISTS:
        return True
    try:
        win32event.SetEvent(win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, SHOW_EVENT))
    except Exception:  # noqa: BLE001
        pass
    return False


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    setup_logging()
    if argv and argv[0] == "selftest":
        try:
            from .selftest import run
            code = run(argv[1] if len(argv) > 1 else None)
        except BaseException:  # noqa: BLE001 — nunca abrir caixa de erro em execução automática
            out = Path(argv[1] if len(argv) > 1 else "selftest.txt")
            out.write_text("Agente selftest — FALHOU\n\n" + traceback.format_exc(), encoding="utf-8")
            code = 1
        sys.exit(code)
    log.info("Agente %s iniciando", __version__)
    if not _single_instance():
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        pass
    try:
        Agent().run()
    except Exception as e:  # noqa: BLE001
        log.critical("Falha ao iniciar:\n%s", traceback.format_exc())
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, f"O agente do CallNotes não conseguiu iniciar:\n\n{e}\n\nLog: {LOG_FILE}",
                                             "ManageEngine CallNotes", 0x10)
        except Exception:  # noqa: BLE001
            print(e, file=sys.stderr)
