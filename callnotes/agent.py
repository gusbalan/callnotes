"""Orquestrador do CallNotes: janela principal, ícone na bandeja, detecção de
calls, popup, gravação, processamento local e atualização automática.

Threads:
- principal (Tk): janela, popup e todas as chamadas de interface;
- detector: consulta o Windows a cada poucos segundos;
- pipeline: transcrição + IA de cada call (uma por vez);
- updater: consulta o GitHub Releases;
- show-event: recebe o pedido de "mostrar janela" de uma segunda instância.
As threads falam com a interface só pela fila `Agent.ui`.
"""
from __future__ import annotations

import itertools
import logging
import os
import queue
import shutil
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import __version__
from .config import APP_DIR, FROZEN, USER_CONFIG, load_config
from .detector import CallSignal, Detector
from .notify import toast

log = logging.getLogger("callnotes")
LOG_FILE = APP_DIR / "callnotes.log"
SHOW_EVENT = "Local\\CallNotesShowWindow"
MUTEX_NAME = "Local\\CallNotesAgent"


@dataclass
class ActiveCall:
    signal: CallSignal
    recorder: object
    started_at: datetime
    work_dir: Path
    manual: bool = False
    last_seen: float = field(default_factory=time.monotonic)


def _icon_image(state: str):
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    color = {"recording": (229, 72, 77), "processing": (224, 163, 58)}.get(state, (79, 140, 255))
    d.ellipse((4, 4, 60, 60), fill=color)
    d.rounded_rectangle((25, 14, 39, 38), radius=7, fill="white")
    d.arc((19, 24, 45, 46), start=0, end=180, fill="white", width=3)
    d.line((32, 46, 32, 52), fill="white", width=3)
    return img


class Agent:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.det = cfg["detection"]
        self.detector = Detector(cfg)
        self.lock = threading.RLock()
        self.pipeline_lock = threading.Lock()
        self.ui: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.active: ActiveCall | None = None
        self.ignored: set[str] = set()
        self.prompting: set[str] = set()
        self.popup = None
        self.jobs: dict[int, dict] = {}
        self._job_ids = itertools.count(1)
        self._transcriber = None
        self._llm = None
        self.update_info = None
        self.update_path: Path | None = None
        self.icon = None
        self.root = None
        self.window = None

    # ================================================================ início
    def run(self, background: bool = False) -> None:
        import tkinter as tk

        from .models import pending_downloads

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.report_callback_exception = lambda *exc: log.error(
            "Erro na interface:\n%s", "".join(traceback.format_exception(*exc)))
        if pending_downloads(self.cfg):
            from .setup_window import SetupWindow
            SetupWindow(self.root, self.cfg, on_done=lambda: self._start_services(show=True),
                        on_cancel=self.root.destroy)
        else:
            self._start_services(show=not background)
        self.root.mainloop()

    def _start_services(self, show: bool) -> None:
        from .main_window import MainWindow

        self.window = MainWindow(self.root, self, self.cfg["output"]["notes_dir"])
        if not show:
            self.window.hide()
        self._build_tray()
        for target, name in ((self._detect_loop, "detector"), (self._show_event_loop, "show-event"),
                             (self._update_loop, "updater")):
            threading.Thread(target=target, name=name, daemon=True).start()
        self.root.after(200, self._pump)
        self._sync_ui()
        if not show:
            toast("CallNotes ativo", "Vou avisar quando uma reunião começar.")

    # ============================================================== detecção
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
                self.prompting.discard(key)
                self.ui.put(("cancel_prompt", key))

            if self.active:
                if self.active.manual:
                    return
                if self.active.signal.key in keys:
                    self.active.last_seen = now
                elif now - self.active.last_seen >= float(self.det["end_grace_s"]):
                    log.info("Fim da reunião detectado (%s)", self.active.signal.platform)
                    self._finish_active()
                return

            for key, sig in signals.items():
                if key in self.ignored or key in self.prompting:
                    continue
                log.info("Reunião detectada: %s %s", sig.platform, sig.title)
                if self.det["auto_start"]:
                    if self._start(sig):
                        self.ui.put(("recording_popup",))
                else:
                    self.prompting.add(key)
                    self.ui.put(("prompt", sig))
                break

    # ======================================================= fila de interface
    def _pump(self) -> None:
        try:
            while True:
                kind, *args = self.ui.get_nowait()
                try:
                    self._handle(kind, *args)
                except Exception:
                    log.exception("Erro tratando evento de interface %s", kind)
                if kind == "quit":
                    return
        except queue.Empty:
            pass
        self.root.after(200, self._pump)

    def _handle(self, kind: str, *args) -> None:
        if kind == "prompt":
            self._show_prompt(args[0])
        elif kind == "cancel_prompt":
            if self.popup and self.popup.state == "prompt" and self.popup.signal.key == args[0]:
                self.popup.close()
                self.popup = None
        elif kind == "recording_popup":
            self._show_recording_popup()
        elif kind == "close_popup":
            if self.popup:
                self.popup.close()
                self.popup = None
        elif kind == "status":
            self._apply_status()
        elif kind == "show_main":
            if self.window:
                self.window.show(*args)
        elif kind == "meeting_ready":
            if self.window:
                self.window.show(args[0], "E-mail")
        elif kind == "update_ready":
            self.update_info, self.update_path = args
            if self.window:
                self.window.show_update(self.update_info.version)
            self._refresh_tray()
            toast("Atualização disponível",
                  f"CallNotes {self.update_info.version} está pronto para instalar.")
            if self.cfg["updates"].get("auto_install"):
                self.install_update(silent_if_busy=True)
        elif kind == "quit":
            self._quit()

    def _sync_ui(self) -> None:
        self.ui.put(("status",))

    def _status(self) -> tuple[str, str, list[dict]]:
        live: list[dict] = []
        with self.lock:
            active = self.active
            jobs = list(self.jobs.values())
        if active:
            since = active.started_at.strftime("%H:%M")
            live.append({"kind": "recording", "label": f"Gravando — {active.signal.platform}",
                         "detail": f"desde {since} · Encerrar gera a ata"})
        for j in jobs:
            live.append({"kind": "processing", "label": f"Processando — {j['label']}",
                         "detail": j["stage"]})
        if active:
            return f"Gravando {active.signal.platform}", "recording", live
        if jobs:
            return jobs[0]["stage"], "processing", live
        return "Aguardando reuniões", "idle", live

    def _apply_status(self) -> None:
        text, kind, live = self._status()
        if self.window:
            self.window.set_status(text, kind)
            self.window.set_live(live)
        self._refresh_tray()

    # ================================================================= popup
    def _show_prompt(self, sig: CallSignal) -> None:
        from .popup import MeetingPopup

        if self.popup or self.active:
            return
        self.popup = MeetingPopup(
            self.root, sig,
            timeout_s=int(self.det["popup_timeout_s"]),
            timeout_starts=self.det.get("popup_timeout_action") == "record",
            consent_reminder=bool(self.cfg["ui"].get("consent_reminder", True)),
            on_start=lambda: self._accept(sig),
            on_dismiss=lambda: self._dismiss(sig),
            on_stop=self._stop_recording)

    def _show_recording_popup(self) -> None:
        from .popup import MeetingPopup

        with self.lock:
            active = self.active
        if not active:
            return
        if self.popup:
            self.popup.close()
        self.popup = MeetingPopup(
            self.root, active.signal, timeout_s=0, timeout_starts=False, consent_reminder=False,
            on_start=lambda: None, on_dismiss=lambda: None, on_stop=self._stop_recording)
        self.popup.to_recording(active.started_at.timestamp())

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

    # =============================================================== gravação
    def _start(self, sig: CallSignal, manual: bool = False) -> bool:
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
            return False
        self.active = ActiveCall(sig, rec, started, work_dir, manual)
        log.info("Gravação iniciada (%s)", sig.platform)
        self._sync_ui()
        return True

    def toggle_recording(self) -> None:
        """Botão "Gravar agora / Encerrar gravação" da janela principal."""
        with self.lock:
            recording = self.active is not None
        if recording:
            self._stop_recording()
            return
        with self.lock:
            ok = self._start(CallSignal("manual", "Gravação manual"), manual=True)
        if ok:
            self._show_recording_popup()

    def _stop_recording(self) -> None:
        with self.lock:
            self._finish_active()
        self.popup = None

    def _finish_active(self) -> None:
        call, self.active = self.active, None
        if not call:
            return
        paths = call.recorder.stop()
        self.ignored.add(call.signal.key)
        self.ui.put(("close_popup",))
        job_id = next(self._job_ids)
        self.jobs[job_id] = {"label": f"{call.signal.platform} {call.started_at:%H:%M}",
                             "stage": "Na fila"}
        self._sync_ui()
        threading.Thread(target=self._process, args=(job_id, call, paths, call.recorder.duration_s),
                         name="pipeline").start()

    def _process(self, job_id: int, call: ActiveCall, paths: dict, duration_s: float) -> None:
        from .pipeline import NoSpeechError, build_meta, make_llm, run_pipeline
        from .transcriber import Transcriber

        def stage(msg: str) -> None:
            log.info(msg)
            with self.lock:
                if job_id in self.jobs:
                    self.jobs[job_id]["stage"] = msg
            self._sync_ui()

        try:
            meta = build_meta(call.signal.platform, call.signal.title, "", call.started_at, duration_s)
            with self.pipeline_lock:
                if self._transcriber is None:
                    self._transcriber = Transcriber(self.cfg)
                llm = None
                if self.cfg["llm"].get("keep_loaded"):
                    self._llm = self._llm or make_llm(self.cfg)
                    llm = self._llm
                folder, ata = run_pipeline(self.cfg, paths, meta, self._transcriber, llm, progress=stage)
            if self.cfg["recording"].get("keep_audio"):
                for p in paths.values():
                    if Path(p).exists():
                        shutil.move(str(p), folder / Path(p).name)
            shutil.rmtree(call.work_dir, ignore_errors=True)
            self.ui.put(("meeting_ready", folder))
            toast("Ata pronta ✅", f"{ata.get('titulo', 'Reunião')} — abra o CallNotes para revisar "
                                   "o resumo e o e-mail.")
            if self.cfg["output"].get("open_note_when_ready") and hasattr(os, "startfile"):
                os.startfile(folder / "ata.md")  # type: ignore[attr-defined]
        except NoSpeechError:
            shutil.rmtree(call.work_dir, ignore_errors=True)
            toast("CallNotes", "Nenhuma fala detectada — nada a registrar.")
        except Exception as e:
            log.exception("Falha no processamento")
            toast("Erro ao gerar a ata", f"{e}. O áudio foi preservado em {call.work_dir}")
        finally:
            with self.lock:
                self.jobs.pop(job_id, None)
            self._sync_ui()

    # ============================================================ atualização
    def _update_loop(self) -> None:
        from . import updater

        u = self.cfg["updates"]
        if not u.get("enabled", True) or not FROZEN:
            return
        if self.stop_event.wait(45):
            return
        dest = APP_DIR / "updates"
        while not self.stop_event.is_set():
            try:
                info = updater.check(u["repo"], __version__)
                if info and (self.update_info is None or self.update_info.version != info.version):
                    dest.mkdir(parents=True, exist_ok=True)
                    updater.cleanup(dest, keep=info.name)
                    path = updater.download(info, dest)
                    log.info("Atualização %s baixada", info.version)
                    self.ui.put(("update_ready", info, path))
                elif not info:
                    updater.cleanup(dest)
            except Exception:
                log.warning("Falha ao verificar atualizações", exc_info=True)
            self.stop_event.wait(float(u.get("check_interval_h", 6)) * 3600)

    def install_update(self, silent_if_busy: bool = False) -> None:
        from tkinter import messagebox

        from . import updater

        if not self.update_path or not Path(self.update_path).exists():
            if not silent_if_busy:
                messagebox.showinfo("CallNotes", f"Você já está na versão mais recente ({__version__}).")
            return
        with self.lock:
            busy = self.active is not None or bool(self.jobs)
        if busy:
            if not silent_if_busy:
                messagebox.showinfo("CallNotes", "Há uma reunião sendo gravada ou processada. "
                                                 "A atualização pode ser instalada quando ela terminar.")
            return
        log.info("Instalando atualização %s", self.update_info.version)
        updater.install(Path(self.update_path))
        self._quit()

    # ================================================================ bandeja
    def _build_tray(self) -> None:
        import pystray
        from pystray import Menu, MenuItem as Item

        notes_dir = Path(self.cfg["output"]["notes_dir"])
        notes_dir.mkdir(parents=True, exist_ok=True)
        self.icon = pystray.Icon(
            "CallNotes", _icon_image("idle"), "CallNotes",
            menu=Menu(
                Item("Abrir CallNotes", lambda: self.ui.put(("show_main",)), default=True),
                Item(lambda _i: self._status()[0], None, enabled=False),
                Menu.SEPARATOR,
                Item(lambda _i: "Encerrar gravação" if self.active else "Gravar agora",
                     lambda: self.root.after(0, self.toggle_recording)),
                Item(lambda _i: f"Atualizar para {self.update_info.version}" if self.update_info else "",
                     lambda: self.root.after(0, self.install_update),
                     visible=lambda _i: self.update_info is not None),
                Menu.SEPARATOR,
                Item("Abrir pasta de atas", lambda: os.startfile(notes_dir)),
                Item("Configurações", lambda: _open_text(USER_CONFIG)),
                Item("Diagnóstico de detecção", lambda: self._diagnose()),
                Item("Abrir log", lambda: os.startfile(LOG_FILE)),
                Menu.SEPARATOR,
                Item("Sair", lambda: self.ui.put(("quit",))),
            ),
        )
        self.icon.run_detached()

    def _refresh_tray(self) -> None:
        if not self.icon:
            return
        try:
            text, kind, _ = self._status()
            self.icon.icon = _icon_image(kind)
            self.icon.title = f"CallNotes — {text}"
            self.icon.update_menu()
        except Exception:
            log.debug("Falha atualizando ícone", exc_info=True)

    def _diagnose(self) -> None:
        from .detector import diagnose_report

        report = APP_DIR / "diagnostico.txt"
        report.write_text(diagnose_report(self.cfg), encoding="utf-8")
        _open_text(report)

    # ============================================================ 2ª instância
    def _show_event_loop(self) -> None:
        try:
            import win32event
        except ImportError:
            return
        ev = win32event.CreateEvent(None, False, False, SHOW_EVENT)
        while not self.stop_event.is_set():
            if win32event.WaitForSingleObject(ev, 1000) == win32event.WAIT_OBJECT_0:
                self.ui.put(("show_main",))

    def _quit(self) -> None:
        self.stop_event.set()
        with self.lock:
            if self.active:
                self._finish_active()   # gera a ata do que já foi gravado
        if self.popup:
            self.popup.close()
        if self.window:
            self.window.hide()
        if self.icon:
            self.icon.stop()
        if self._llm and not self.jobs:
            self._llm.close()
        self.root.destroy()


def _open_text(path: Path) -> None:
    """Abre no Bloco de Notas (o .yaml pode não ter programa associado)."""
    import subprocess

    if not Path(path).exists():
        Path(path).write_text("# Configurações do CallNotes\n", encoding="utf-8")
    subprocess.Popen(["notepad.exe", str(path)])


# ============================================================== bootstrap
_MUTEX = None


def _acquire_single_instance() -> bool:
    """True se esta é a primeira instância. Se já houver uma rodando, pede a ela
    para mostrar a janela principal (era isso que parecia "não abrir nada")."""
    global _MUTEX
    try:
        import win32api
        import win32event
        import winerror
    except ImportError:
        return True
    _MUTEX = win32event.CreateMutex(None, False, MUTEX_NAME)
    if win32api.GetLastError() != winerror.ERROR_ALREADY_EXISTS:
        return True
    try:
        ev = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, SHOW_EVENT)
        win32event.SetEvent(ev)
    except Exception:
        log.warning("Não consegui avisar a instância aberta", exc_info=True)
    return False


def setup_logging() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(LOG_FILE, maxBytes=2_000_000, backupCount=3, encoding="utf-8")]
    if sys.stderr is not None:   # o .exe sem console não tem stderr
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.excepthook = lambda *exc: log.critical(
        "Erro não tratado:\n%s", "".join(traceback.format_exception(*exc)))
    threading.excepthook = lambda a: log.critical(
        "Erro na thread %s:\n%s", a.thread.name if a.thread else "?",
        "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)))


def _fatal(msg: str) -> None:
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, msg, "CallNotes", 0x10)
    except Exception:
        print(msg, file=sys.stderr)


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    setup_logging()
    log.info("CallNotes %s iniciando (%s)", __version__, " ".join(argv) or "interativo")
    if not _acquire_single_instance():
        log.info("CallNotes já está aberto; janela trazida para frente")
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)   # nitidez em telas HiDPI
    except Exception:
        pass
    try:
        Agent(load_config()).run(background="--background" in argv)
    except Exception as e:
        log.critical("Falha ao iniciar:\n%s", traceback.format_exc())
        _fatal(f"O CallNotes não conseguiu iniciar:\n\n{e}\n\nDetalhes em:\n{LOG_FILE}")
