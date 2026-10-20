"""Agente em segundo plano: ícone na bandeja, detecção de calls, popup,
gravação e geração automática da ata ao fim da call."""
from __future__ import annotations

import logging
import os
import queue
import shutil
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .config import APP_DIR, USER_CONFIG, load_config
from .detector import CallSignal, Detector
from .notify import toast

log = logging.getLogger("callnotes")
LOG_FILE = APP_DIR / "callnotes.log"


@dataclass
class ActiveCall:
    signal: CallSignal
    context: str
    recorder: object
    started_at: datetime
    work_dir: Path
    manual: bool = False
    last_seen: float = field(default_factory=time.monotonic)


def _icon_image(recording: bool):
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    color = (226, 68, 68) if recording else (79, 140, 255)
    d.ellipse((4, 4, 60, 60), fill=color)
    d.rounded_rectangle((25, 14, 39, 38), radius=7, fill="white")      # microfone
    d.arc((19, 24, 45, 46), start=0, end=180, fill="white", width=3)
    d.line((32, 46, 32, 52), fill="white", width=3)
    return img


class Agent:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.det = cfg["detection"]
        self.detector = Detector(cfg)
        self.lock = threading.RLock()
        self.pipeline_lock = threading.Lock()   # uma call processada por vez (RAM)
        self.ui: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.active: ActiveCall | None = None
        self.ignored: set[str] = set()     # ignoradas até o app soltar o microfone
        self.prompting: set[str] = set()
        self.popups: dict = {}
        self.processing = 0
        self.stage = ""
        self._transcriber = None
        self._llm = None
        self.icon = None
        self.root = None

    # ------------------------------------------------------------------ loop
    def run(self) -> None:
        import tkinter as tk

        from .models import pending_downloads

        self.root = tk.Tk()
        self.root.withdraw()
        if pending_downloads(self.cfg):
            from .setup_window import SetupWindow
            SetupWindow(self.root, self.cfg, on_done=self._start_services,
                        on_cancel=self.root.destroy)
        else:
            self._start_services()
        self.root.mainloop()

    def _start_services(self) -> None:
        self._build_tray()
        threading.Thread(target=self._detect_loop, name="detector", daemon=True).start()
        self.root.after(200, self._pump)
        toast("CallNotes ativo", "Vou te avisar quando uma call começar.")

    def _detect_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                self._tick()
            except Exception:
                log.exception("Erro no loop de detecção")
            self.stop_event.wait(float(self.det["poll_interval_s"]))

    def _tick(self) -> None:
        signals = self.detector.poll()
        keys = set(signals)
        now = time.monotonic()
        with self.lock:
            self.ignored &= keys
            for key in self.prompting - keys:
                self.ui.put(("cancel_prompt", key))

            if self.active:
                if self.active.manual:
                    return
                if self.active.signal.key in keys:
                    self.active.last_seen = now
                elif now - self.active.last_seen >= float(self.det["end_grace_s"]):
                    log.info("Fim da call detectado (%s)", self.active.signal.platform)
                    self._finish_active()
                return

            for key, sig in signals.items():
                if key in self.ignored or key in self.prompting:
                    continue
                log.info("Call detectada: %s %s", sig.platform, sig.title)
                if self.det["auto_start"]:
                    self._start(sig, "")
                else:
                    self.prompting.add(key)
                    self.ui.put(("prompt", sig))
                break

    # ---------------------------------------------------------- thread de UI
    def _pump(self) -> None:
        try:
            while True:
                kind, *args = self.ui.get_nowait()
                if kind == "prompt":
                    self._show_popup(args[0])
                elif kind == "cancel_prompt":
                    popup = self.popups.pop(args[0], None)
                    if popup:
                        popup.close()
                    with self.lock:
                        self.prompting.discard(args[0])
                elif kind == "show_draft":
                    self._show_draft(*args)
                elif kind == "quit":
                    self._quit()
                    return
        except queue.Empty:
            pass
        self.root.after(200, self._pump)

    def _show_popup(self, sig: CallSignal) -> None:
        from .popup import CallPopup

        def on_result(accepted: bool, ctx: str) -> None:
            self.popups.pop(sig.key, None)
            with self.lock:
                self.prompting.discard(sig.key)
                if accepted and self.active is None:
                    self._start(sig, ctx)
                elif not accepted:
                    self.ignored.add(sig.key)

        self.popups[sig.key] = CallPopup(
            self.root, sig,
            timeout_s=int(self.det["popup_timeout_s"]),
            timeout_accepts=self.det.get("popup_timeout_action") == "record",
            consent_reminder=bool(self.cfg["ui"].get("consent_reminder", True)),
            on_result=on_result,
        )

    def _show_draft(self, folder: Path | None, ata: dict | None = None) -> None:
        from .email_window import EmailDraftWindow, latest_note_folder

        folder = folder or latest_note_folder(self.cfg["output"]["notes_dir"])
        if not folder:
            toast("CallNotes", "Ainda não há nenhuma ata gerada.")
            return
        try:
            EmailDraftWindow(self.root, folder, ata)
        except Exception:
            log.exception("Falha ao abrir o rascunho")
            toast("CallNotes", f"Não consegui abrir o rascunho. O texto está em {folder / 'email.txt'}")

    # ------------------------------------------------------- gravação
    def _start(self, sig: CallSignal, ctx: str, manual: bool = False) -> None:
        from .recorder import Recorder

        started = datetime.now()
        work_dir = APP_DIR / "recordings" / started.strftime("%Y%m%d-%H%M%S")
        rec = Recorder(work_dir)
        try:
            rec.start()
        except Exception as e:
            log.exception("Falha ao iniciar gravação")
            toast("CallNotes", f"Não consegui iniciar a gravação: {e}")
            self.ignored.add(sig.key)
            return
        self.active = ActiveCall(sig, ctx, rec, started, work_dir, manual)
        self._refresh_tray()
        toast("Gravando call", f"{sig.platform}{' — ' + ctx if ctx else ''}. "
                               "A ata sai automaticamente quando a call terminar.")

    def _finish_active(self) -> None:
        call, self.active = self.active, None
        if not call:
            return
        paths = call.recorder.stop()
        self.ignored.add(call.signal.key)
        self._refresh_tray()
        threading.Thread(target=self._process, args=(call, paths, call.recorder.duration_s),
                         name="pipeline").start()

    def _process(self, call: ActiveCall, paths: dict, duration_s: float) -> None:
        from .pipeline import NoSpeechError, build_meta, make_llm, run_pipeline
        from .transcriber import Transcriber

        with self.lock:
            self.processing += 1
        self._refresh_tray()
        toast("Processando a call", "Transcrevendo e montando a ata no seu computador. "
                                    "Acompanhe pelo ícone da bandeja.")
        try:
            meta = build_meta(call.signal.platform, call.signal.title, call.context,
                              call.started_at, duration_s)
            with self.pipeline_lock:
                if self._transcriber is None:
                    self._transcriber = Transcriber(self.cfg)
                llm = None
                if self.cfg["llm"].get("keep_loaded"):
                    self._llm = self._llm or make_llm(self.cfg)
                    llm = self._llm
                folder, ata = run_pipeline(self.cfg, paths, meta, self._transcriber, llm,
                                           progress=self._set_stage)
            if self.cfg["recording"].get("keep_audio"):
                for p in paths.values():
                    if Path(p).exists():
                        shutil.move(str(p), folder / Path(p).name)
            shutil.rmtree(call.work_dir, ignore_errors=True)

            note = folder / "ata.md"
            self.ui.put(("show_draft", folder, ata))
            toast("Ata pronta ✅", f"{ata.get('titulo', 'Reunião')} — rascunho do e-mail aberto "
                                   "no CallNotes para revisão.", launch=note)
            if self.cfg["output"].get("open_note_when_ready") and hasattr(os, "startfile"):
                os.startfile(note)  # type: ignore[attr-defined]
        except NoSpeechError:
            shutil.rmtree(call.work_dir, ignore_errors=True)
            toast("CallNotes", "Nenhuma fala detectada — nada a registrar.")
        except Exception as e:
            log.exception("Falha no pipeline")
            toast("Erro ao gerar a ata", f"{e}. Áudio preservado em {call.work_dir}")
        finally:
            with self.lock:
                self.processing -= 1
            self.stage = ""
            self._refresh_tray()

    def _set_stage(self, msg: str) -> None:
        log.info(msg)
        self.stage = msg
        self._refresh_tray()

    # --------------------------------------------------------------- bandeja
    def _status(self) -> str:
        if self.active:
            mins = int((datetime.now() - self.active.started_at).total_seconds() // 60)
            return f"Gravando: {self.active.signal.platform} ({mins} min)"
        if self.processing:
            fila = f" (+{self.processing - 1} na fila)" if self.processing > 1 else ""
            return f"{self.stage or 'Processando'}…{fila}"
        return "Aguardando calls"

    def _build_tray(self) -> None:
        import pystray
        from pystray import Menu, MenuItem as Item

        notes_dir = Path(self.cfg["output"]["notes_dir"])
        notes_dir.mkdir(parents=True, exist_ok=True)
        self.icon = pystray.Icon(
            "CallNotes", _icon_image(False), "CallNotes",
            menu=Menu(
                Item(lambda _i: self._status(), None, enabled=False),
                Menu.SEPARATOR,
                Item("Iniciar gravação manual", lambda: self._manual_start(),
                     enabled=lambda _i: self.active is None),
                Item("Parar e gerar ata", lambda: self._manual_stop(),
                     enabled=lambda _i: self.active is not None),
                Menu.SEPARATOR,
                Item("Abrir último rascunho de e-mail", lambda: self.ui.put(("show_draft", None))),
                Item("Abrir pasta de atas", lambda: os.startfile(notes_dir)),
                Menu.SEPARATOR,
                Item("Configurações", lambda: _open_text(USER_CONFIG)),
                Item("Diagnóstico de detecção", lambda: self._diagnose()),
                Item("Abrir log", lambda: os.startfile(LOG_FILE)),
                Item("Sair", lambda: self.ui.put(("quit",))),
            ),
        )
        self.icon.run_detached()

    def _refresh_tray(self) -> None:
        if not self.icon:
            return
        try:
            self.icon.icon = _icon_image(self.active is not None)
            self.icon.title = f"CallNotes — {self._status()}"
            self.icon.update_menu()
        except Exception:
            log.debug("Falha atualizando ícone", exc_info=True)

    def _diagnose(self) -> None:
        from .detector import diagnose_report
        report = APP_DIR / "diagnostico.txt"
        report.write_text(diagnose_report(self.cfg), encoding="utf-8")
        _open_text(report)

    def _manual_start(self) -> None:
        with self.lock:
            if self.active is None:
                self._start(CallSignal("manual", "Gravação manual"), "", manual=True)

    def _manual_stop(self) -> None:
        with self.lock:
            self._finish_active()

    def _quit(self) -> None:
        self.stop_event.set()
        with self.lock:
            if self.active:
                self._finish_active()  # gera a ata do que já foi gravado
        if self.icon:
            self.icon.stop()
        if self._llm and not self.processing:
            self._llm.close()
        self.root.destroy()


def _open_text(path: Path) -> None:
    """Abre no Bloco de Notas (o .yaml pode não ter programa associado)."""
    import subprocess
    if not Path(path).exists():
        Path(path).write_text("# Configurações do CallNotes\n", encoding="utf-8")
    subprocess.Popen(["notepad.exe", str(path)])


# ---------------------------------------------------------------- bootstrap
_MUTEX = None


def _single_instance() -> bool:
    global _MUTEX
    try:
        import win32api
        import win32event
        import winerror
    except ImportError:
        return True
    _MUTEX = win32event.CreateMutex(None, False, "Local\\CallNotesAgent")
    return win32api.GetLastError() != winerror.ERROR_ALREADY_EXISTS


def setup_logging() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(LOG_FILE, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handlers: list[logging.Handler] = [handler]
    if sys.stderr is not None:  # o .exe sem console não tem stderr
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def main() -> None:
    setup_logging()
    if not _single_instance():
        log.info("CallNotes já está rodando")
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # popup nítido em telas HiDPI
    except Exception:
        pass
    Agent(load_config()).run()
