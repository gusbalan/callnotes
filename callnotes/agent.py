"""Orquestrador do ManageEngine CallNotes.

Estados de uma conversa: gravando -> (pausada) -> processando -> pronta | erro | sem_fala.

Threads:
- principal: loop do pywebview (janela principal, popup "Reunião iniciada", pílula);
- detector: consulta o Windows a cada poucos segundos;
- ao vivo: transcrição em blocos de ~30 s durante a call;
- pipeline: análise de cada conversa (uma por vez, `pipeline_lock`);
- updater: consulta o GitHub Releases; show-event: 2ª instância pede para mostrar a janela.
A interface lê o estado por `Agent.status()` (a pílula e a janela consultam periodicamente)
e recebe avisos por `ui.push()`.
"""
from __future__ import annotations

import logging
import os
import shutil
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from . import __version__, output
from .config import APP_DIR, FROZEN, LOGS_DIR, load_config
from .convlog import ConvLog
from .detector import CallSignal, Detector
from .notify import toast

log = logging.getLogger("callnotes")
LOG_FILE = LOGS_DIR / "_app" / "callnotes.log"
SHOW_EVENT = "Local\\ManageEngineCallNotesShowWindow"
MUTEX_NAME = "Local\\ManageEngineCallNotesAgent"
END_ANSWER_TIMEOUT_S = 60      # sem resposta para "A reunião acabou?" -> encerra sozinho


@dataclass
class ActiveCall:
    signal: CallSignal
    recorder: object
    folder: Path
    work_dir: Path
    convlog: ConvLog
    started_at: datetime
    manual: bool = False
    live: object = None
    last_seen: float = field(default_factory=time.monotonic)
    ask_end_since: float | None = None        # pílula perguntando "A reunião acabou?"
    silence_notified_at: float = 0.0
    not_done_until: float = 0.0               # "Ainda não": não pergunta de novo por um tempo


@dataclass
class Notice:
    kind: str          # fim_detectado | silencio | erro_gravacao
    since: float = field(default_factory=time.monotonic)


class Agent:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.det = cfg["detection"]
        self.detector = Detector(cfg)
        self.lock = threading.RLock()
        self.pipeline_lock = threading.Lock()
        self.stop_event = threading.Event()
        self.active: ActiveCall | None = None
        self.notice: Notice | None = None
        self.prompt: CallSignal | None = None
        self.prompt_since = 0.0
        self.ignored: set[str] = set()
        self.jobs: dict[str, dict] = {}
        self._transcriber = None
        self._llm = None
        self.update_info = None
        self.update_path: Path | None = None
        self.downloads: dict = {"running": False, "label": "", "done": 0, "total": 0, "error": None}
        self.ui = None            # callnotes.ui.Ui
        self.icon = None

    # ================================================================ início
    def start_services(self) -> None:
        self._recover_interrupted()
        self._build_tray()
        for target, name in ((self._detect_loop, "detector"), (self._show_event_loop, "show-event"),
                             (self._update_loop, "updater")):
            threading.Thread(target=target, name=name, daemon=True).start()
        try:
            from .convlog import prune
            prune(keep_days=int(self.cfg["logs"].get("keep_days", 30)))
        except Exception:
            log.warning("Falha limpando logs antigos", exc_info=True)

    @property
    def notes_dir(self) -> Path:
        return Path(self.cfg["output"]["notes_dir"])

    def _recover_interrupted(self) -> None:
        """Conversas que ficaram "gravando/processando" porque o app fechou no meio."""
        from . import library

        for m in library.list_meetings(self.notes_dir):
            if m.status in ("gravando", "pausada", "processando"):
                output.update_ata(m.folder, status="erro", etapa="Interrompida",
                                  erro="O CallNotes foi fechado antes de terminar. Use Reprocessar.")

    def transcriber(self):
        if self._transcriber is None:
            from .transcriber import Transcriber
            self._transcriber = Transcriber(self.cfg)
        return self._transcriber

    # ============================================================== detecção
    def _detect_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                self._tick()
            except Exception:
                log.exception("Erro no loop de detecção")
            self.stop_event.wait(float(self.det["poll_interval_s"]))

    def _tick(self) -> None:
        now = time.monotonic()
        with self.lock:
            active = self.active
        if active:
            self._watch_active(active, now)
            return
        signals = self.detector.poll()
        keys = set(signals)
        with self.lock:
            if self.active:          # a gravação começou enquanto o detector consultava o Windows
                return
            self.ignored &= keys
            if self.prompt and self.prompt.key not in keys:
                log.info("Call sumiu antes da resposta ao popup (%s)", self.prompt.platform)
                self.prompt = None
                self._ui("popup_hide")
            if self.prompt:
                return
            for key, sig in signals.items():
                if key in self.ignored:
                    continue
                ev = next((e.to_dict() for e in self.detector.last_evidence if e.key == key), {})
                log.info("Reunião detectada: %s %s %s", sig.platform, sig.title, ev)
                if self.det["auto_start"]:
                    self.start_recording(sig)
                else:
                    self.prompt, self.prompt_since = sig, now
                    self._prompt_evidence = ev
                    self._ui("popup_show", sig.platform)
                break

    def _watch_active(self, call: ActiveCall, now: float) -> None:
        # silêncio prolongado
        live = call.live
        if live and not call.recorder.paused:
            limit = float(self.cfg["recording"].get("silence_alert_min", 3)) * 60
            quiet = call.recorder.elapsed - max(live.last_speech_at, 0)
            if limit and quiet > limit and now - call.silence_notified_at > limit and not self.notice:
                call.silence_notified_at = now
                self._set_notice("silencio")
        if call.manual:
            return
        signals = self.detector.poll()
        if call.signal.key in signals:
            call.last_seen = now
            if call.ask_end_since and self.notice and self.notice.kind == "fim_detectado":
                call.ask_end_since = None          # a call voltou: retira a pergunta
                self._set_notice(None)
            return
        if now - call.last_seen < float(self.det["end_grace_s"]) or now < call.not_done_until:
            return
        if call.ask_end_since is None:
            call.ask_end_since = now
            call.convlog.info("deteccao", "App da call liberou o microfone; perguntando se acabou")
            self._set_notice("fim_detectado")
        elif now - call.ask_end_since > END_ANSWER_TIMEOUT_S:
            call.convlog.info("deteccao", "Sem resposta: encerrando a gravação")
            self.stop_recording()

    # ================================================================= popup
    def popup_answer(self, start: bool, reason: str = "clique") -> None:
        self._ui("popup_hide")
        with self.lock:                       # limpar o popup e começar a gravar sem brecha para o detector
            sig, self.prompt = self.prompt, None
            if not sig:
                return
            log.info("Popup: %s (%s)", "iniciar" if start else "ignorar", reason)
            if start:
                self.start_recording(sig, evidence=getattr(self, "_prompt_evidence", None),
                                     popup={"resposta": "iniciar", "motivo": reason,
                                            "segundos": round(time.monotonic() - self.prompt_since, 1)})
            else:
                self.ignored.add(sig.key)

    # =============================================================== gravação
    def start_recording(self, sig: CallSignal, manual: bool = False, evidence: dict | None = None,
                        popup: dict | None = None) -> bool:
        from .live import LiveTranscriber
        from .recorder import Recorder

        with self.lock:
            if self.active:
                return False
            started = datetime.now()
            meta = output.build_meta(sig.platform, sig.title, started)
            folder = output.new_conversation(self.notes_dir, meta)
            work_dir = APP_DIR / "recordings" / folder.name
            output.update_ata(folder, meta={"audio_dir": str(work_dir)})
            clog = ConvLog(folder.name)
            rec = Recorder(work_dir)
            try:
                rec.start()
            except Exception as e:
                log.exception("Falha ao iniciar gravação")
                clog.error("gravacao", "Falha ao iniciar a gravação", e)
                clog.finish("erro")
                output.update_ata(folder, status="erro", etapa="Falha na gravação", erro=str(e))
                self.ignored.add(sig.key)
                toast("CallNotes", f"Não consegui iniciar a gravação: {e}")
                return False
            from . import hardware, models
            clog.environment(self.cfg, {
                "hardware": hardware.detect(str(models.llama_server_exe("vulkan") or "") or None).to_dict(),
                "modelo_transcricao": models.whisper_name(self.cfg), "modelo_texto": models.llm_name(self.cfg)})
            clog.info("deteccao", "Gravação iniciada", {"plataforma": sig.platform, "manual": manual,
                                                         "sinais": evidence, "popup": popup})
            clog.info("audio", "Dispositivos", rec.devices())
            call = ActiveCall(sig, rec, folder, work_dir, clog, started, manual)
            if self.cfg["live"].get("enabled", True):
                me = self.cfg["user"]["name"]
                call.live = LiveTranscriber(self.transcriber(), rec.buffers, self.cfg,
                                            on_segments=lambda _new, c=call: output.save_segments(
                                                c.folder, c.live.segments, me),
                                            convlog=clog)
                call.live.start()
            self.active = call
        log.info("Gravação iniciada (%s) em %s", sig.platform, folder.name)
        self._ui("recording_started", folder.name)
        self._refresh_tray()
        return True

    def record_now(self) -> bool:
        return self.start_recording(CallSignal("manual", "Gravação manual"), manual=True)

    def toggle_recording(self) -> None:
        if self.active:
            self.stop_recording()
        else:
            self.record_now()

    def pause(self) -> None:
        with self.lock:
            if self.active and not self.active.recorder.paused:
                self.active.recorder.pause()
                self.active.convlog.info("gravacao", "Pausada pelo usuário")
                output.update_ata(self.active.folder, status="pausada", etapa="Pausada")
        self._refresh_tray()

    def resume(self) -> None:
        with self.lock:
            if self.active and self.active.recorder.paused:
                self.active.recorder.resume()
                self.active.convlog.info("gravacao", "Retomada")
                output.update_ata(self.active.folder, status="gravando", etapa="Gravando")
        self._refresh_tray()

    def answer_notice(self, kind: str, answer: str) -> None:
        """Respostas da pílula: fim_detectado (encerrar|ainda_nao), silencio (encerrar|estou_aqui)."""
        with self.lock:
            call = self.active
            self._set_notice(None)
            if not call:
                return
            call.convlog.info("pilula", "Resposta ao aviso", {"aviso": kind, "resposta": answer})
            if answer == "ainda_nao":
                call.ask_end_since = None
                call.last_seen = time.monotonic()
                call.not_done_until = time.monotonic() + 10 * 60
        if answer == "encerrar":
            self.stop_recording()

    def stop_recording(self) -> None:
        with self.lock:
            call, self.active = self.active, None
            self._set_notice(None)
        if not call:
            return
        paths = call.recorder.stop()
        duration = call.recorder.duration_s
        self.ignored.add(call.signal.key)
        call.convlog.info("gravacao", "Gravação encerrada", {"duracao_s": round(duration, 1),
                                                             "pausas": call.recorder.pauses,
                                                             "dispositivos": call.recorder.devices()})
        output.update_ata(call.folder, status="processando", etapa="Na fila",
                          meta={"duration_s": round(duration), "duration_min": max(1, round(duration / 60))})
        with self.lock:
            self.jobs[call.folder.name] = {"label": f"{call.signal.platform} {call.started_at:%H:%M}",
                                           "stage": "Na fila"}
        self._ui("recording_stopped", call.folder.name)
        self._refresh_tray()
        threading.Thread(target=self._process, args=(call, paths), name="pipeline").start()

    # ============================================================ processamento
    def _process(self, call: ActiveCall, paths: dict) -> None:
        from .pipeline import NoSpeechError, run_pipeline

        clog, folder = call.convlog, call.folder

        def stage(msg: str) -> None:
            with self.lock:
                if folder.name in self.jobs:
                    self.jobs[folder.name]["stage"] = msg
            self._ui("conversation_changed", folder.name)
            self._refresh_tray()

        status = "erro"
        try:
            with self.pipeline_lock:
                segments = None
                if call.live:
                    stage("Finalizando a transcrição")
                    segments = call.live.finish()
                    if call.live.error:
                        clog.warn("transcricao", "Ao vivo falhou; transcrevendo o arquivo inteiro")
                        segments = None
                llm = None
                if self.cfg["llm"].get("keep_loaded"):
                    from .pipeline import make_llm
                    self._llm = self._llm or make_llm(self.cfg)
                    self._llm.convlog = clog
                    llm = self._llm
                ata = run_pipeline(self.cfg, folder, paths, segments, self.transcriber(), llm, clog, stage)
            self._store_audio(call, paths)
            status = "pronta"
            self._ui("conversation_ready", folder.name)
            toast("Ata pronta", f"{ata.get('titulo', 'Conversa')}: revise o resumo e o e-mail no CallNotes.")
        except NoSpeechError:
            status = "sem_fala"
            output.update_ata(folder, status="sem_fala", etapa="Nenhuma fala detectada")
            shutil.rmtree(call.work_dir, ignore_errors=True)
            toast("CallNotes", "Nenhuma fala detectada na gravação.")
        except Exception as e:
            log.exception("Falha no processamento")
            clog.error("processamento", "Falha ao gerar a ata", e)
            output.update_ata(folder, status="erro", etapa="Erro", erro=str(e))
            toast("Erro ao gerar a ata", f"{e}. O áudio foi preservado; use Reprocessar.")
        finally:
            clog.finish(status, {"plataforma": call.signal.platform})
            with self.lock:
                self.jobs.pop(folder.name, None)
            self._ui("conversation_changed", folder.name)
            self._refresh_tray()

    def _store_audio(self, call: ActiveCall, paths: dict) -> None:
        if self.cfg["recording"].get("keep_audio"):
            for p in paths.values():
                if Path(p).exists():
                    shutil.move(str(p), call.folder / Path(p).name)
        shutil.rmtree(call.work_dir, ignore_errors=True)

    def reprocess(self, folder: Path) -> None:
        from .pipeline import reprocess

        folder = Path(folder)
        with self.lock:
            if folder.name in self.jobs or (self.active and self.active.folder == folder):
                return
            self.jobs[folder.name] = {"label": folder.name, "stage": "Na fila"}
        output.update_ata(folder, status="processando", etapa="Na fila", erro=None)

        def run():
            clog = ConvLog(folder.name)
            clog.environment(self.cfg, {"motivo": "reprocessar"})

            def stage(msg):
                with self.lock:
                    if folder.name in self.jobs:
                        self.jobs[folder.name]["stage"] = msg
                self._ui("conversation_changed", folder.name)

            status = "erro"
            try:
                with self.pipeline_lock:
                    reprocess(self.cfg, folder, self.transcriber(), None, clog, stage)
                status = "pronta"
            except Exception as e:
                clog.error("processamento", "Falha ao reprocessar", e)
                output.update_ata(folder, status="erro", etapa="Erro", erro=str(e))
            finally:
                clog.finish(status)
                with self.lock:
                    self.jobs.pop(folder.name, None)
                self._ui("conversation_changed", folder.name)

        threading.Thread(target=run, name="reprocess").start()

    def regenerate_email(self, folder: Path) -> dict:
        from . import analysis
        from .pipeline import make_llm

        with self.pipeline_lock:
            llm = self._llm or make_llm(self.cfg)
            try:
                ata = output.read_ata(folder)
                email = analysis.regenerate_email(llm, self.cfg, ata)
            finally:
                if llm is not self._llm:
                    llm.close()
        email["para"] = (ata.get("email") or {}).get("para", "")
        output.update_email(folder, email["para"], email["assunto"], email["corpo"])
        return email

    # ================================================================ estado
    def _set_notice(self, kind: str | None) -> None:
        if (self.notice.kind if self.notice else None) == kind:
            return
        self.notice = Notice(kind) if kind else None
        self._ui("notice", kind)

    def status(self) -> dict:
        with self.lock:
            call = self.active
            jobs = [{"id": k, **v} for k, v in self.jobs.items()]
            notice = self.notice.kind if self.notice else None
            prompt = self.prompt.platform if self.prompt else None
        st = {"state": "idle", "jobs": jobs, "notice": notice, "prompt": prompt,
              "update": self.update_info.version if self.update_info else None,
              "downloads": dict(self.downloads)}
        if call:
            rec = call.recorder
            st.update({"state": "paused" if rec.paused else "recording", "platform": call.signal.platform,
                       "conversation": call.folder.name, "elapsed": round(rec.elapsed),
                       "levels": rec.levels(), "manual": call.manual,
                       "live_lag": round(call.live.lag_s) if call.live else None})
        elif jobs:
            st["state"] = "processing"
        return st

    def tray_text(self) -> str:
        st = self.status()
        if st["state"] in ("recording", "paused"):
            return f"{'Pausado' if st['state'] == 'paused' else 'Gravando'} {st['platform']}"
        if st["jobs"]:
            return st["jobs"][0]["stage"]
        return "Aguardando reuniões"

    def _ui(self, event: str, *args) -> None:
        if self.ui:
            try:
                self.ui.push(event, *args)
            except Exception:
                log.debug("Falha enviando evento à interface", exc_info=True)

    # ============================================================ modelos
    def start_downloads(self) -> None:
        from .models import download_all, pending_downloads

        if self.downloads.get("running"):
            return
        files = pending_downloads(self.cfg)
        self.downloads = {"running": True, "label": "", "done": 0, "total": 0, "error": None,
                          "files": len(files), "index": 0}

        def progress(label, done, total):
            self.downloads.update(label=label, done=done, total=total)

        def run():
            try:
                for i, f in enumerate(files, 1):
                    self.downloads["index"] = i
                    download_all([f], progress, self.stop_event.is_set)
                self.downloads.update(running=False, finished=True)
                self._ui("models_ready")
            except Exception as e:
                log.exception("Falha baixando modelos")
                self.downloads.update(running=False, error=str(e))

        threading.Thread(target=run, name="downloads", daemon=True).start()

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
                    self.update_info, self.update_path = info, path
                    self._ui("update_ready", info.version)
                    toast("Atualização disponível", f"CallNotes {info.version} está pronto para instalar.")
                    if u.get("auto_install"):
                        self.install_update(only_if_idle=True)
                elif not info:
                    updater.cleanup(dest)
            except Exception:
                log.warning("Falha ao verificar atualizações", exc_info=True)
            self.stop_event.wait(float(u.get("check_interval_h", 6)) * 3600)

    def install_update(self, only_if_idle: bool = False) -> str:
        from . import updater

        if not self.update_path or not Path(self.update_path).exists():
            return f"Você já está na versão mais recente ({__version__})."
        with self.lock:
            busy = self.active is not None or bool(self.jobs)
        if busy:
            return "Há uma conversa sendo gravada ou processada. Atualize quando ela terminar."
        log.info("Instalando atualização %s", self.update_info.version)
        updater.install(Path(self.update_path))
        self.quit()
        return "Instalando…"

    # ================================================================ bandeja
    def _build_tray(self) -> None:
        try:
            import pystray
            from pystray import Menu, MenuItem as Item
        except ImportError:
            return
        self.icon = pystray.Icon(
            "ManageEngineCallNotes", _icon_image("idle"), "ManageEngine CallNotes",
            menu=Menu(
                Item("Abrir CallNotes", lambda: self._ui("show_main"), default=True),
                Item(lambda _i: self.tray_text(), None, enabled=False),
                Menu.SEPARATOR,
                Item(lambda _i: "Encerrar gravação" if self.active else "Gravar agora",
                     lambda: self.toggle_recording()),
                Item(lambda _i: f"Atualizar para {self.update_info.version}" if self.update_info else "",
                     lambda: self.install_update(), visible=lambda _i: self.update_info is not None),
                Menu.SEPARATOR,
                Item("Abrir pasta de atas", lambda: _startfile(self.notes_dir)),
                Item("Diagnóstico de detecção", lambda: self._diagnose()),
                Item("Abrir logs", lambda: _startfile(LOGS_DIR)),
                Menu.SEPARATOR,
                Item("Sair", lambda: self.quit()),
            ),
        )
        self.icon.run_detached()

    def _refresh_tray(self) -> None:
        if not self.icon:
            return
        try:
            st = self.status()["state"]
            self.icon.icon = _icon_image(st)
            self.icon.title = f"ManageEngine CallNotes — {self.tray_text()}"[:120]
            self.icon.update_menu()
        except Exception:
            log.debug("Falha atualizando ícone", exc_info=True)

    def diagnose_text(self) -> str:
        from .detector import diagnose_report
        return diagnose_report(self.cfg)

    def _diagnose(self) -> None:
        report = APP_DIR / "diagnostico.txt"
        report.write_text(self.diagnose_text(), encoding="utf-8")
        _startfile(report)

    # ============================================================ 2ª instância
    def _show_event_loop(self) -> None:
        try:
            import win32event
        except ImportError:
            return
        ev = win32event.CreateEvent(None, False, False, SHOW_EVENT)
        while not self.stop_event.is_set():
            if win32event.WaitForSingleObject(ev, 1000) == win32event.WAIT_OBJECT_0:
                self._ui("show_main")

    def quit(self) -> None:
        self.stop_event.set()
        if self.active:
            self.stop_recording()      # gera a ata do que já foi gravado
        if self.icon:
            self.icon.stop()
        if self._llm and not self.jobs:
            self._llm.close()
        self._ui("quit")


def _icon_image(state: str):
    """Ícone da bandeja nas cores ManageEngine: azul (aguardando), vermelho (gravando),
    amarelo (processando), cinza (pausado)."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    color = {"recording": (202, 32, 49), "processing": (255, 205, 34), "paused": (138, 134, 135)}.get(
        state, (0, 120, 182))
    d.ellipse((4, 4, 60, 60), fill=color)
    ink = (35, 31, 32) if state == "processing" else (255, 255, 255)
    d.rounded_rectangle((25, 14, 39, 38), radius=7, fill=ink)
    d.arc((19, 24, 45, 46), start=0, end=180, fill=ink, width=3)
    d.line((32, 46, 32, 52), fill=ink, width=3)
    return img


def _startfile(path: Path) -> None:
    Path(path).mkdir(parents=True, exist_ok=True) if not Path(path).suffix else None
    if hasattr(os, "startfile"):
        os.startfile(path)  # type: ignore[attr-defined]


# ============================================================== bootstrap
_MUTEX = None


def _acquire_single_instance() -> bool:
    """True se esta é a primeira instância. Se já houver uma rodando, pede a ela para
    mostrar a janela principal."""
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
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        TimedRotatingFileHandler(LOG_FILE, when="midnight", backupCount=14, encoding="utf-8")]
    if sys.stderr is not None:   # o .exe sem console não tem stderr
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers, force=True,
                        format="%(asctime)s %(levelname)s %(threadName)s %(name)s: %(message)s")
    sys.excepthook = lambda *exc: log.critical("Erro não tratado:\n%s", "".join(traceback.format_exception(*exc)))
    threading.excepthook = lambda a: log.critical(
        "Erro na thread %s:\n%s", a.thread.name if a.thread else "?",
        "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)))


def _fatal(msg: str) -> None:
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, msg, "ManageEngine CallNotes", 0x10)
    except Exception:
        print(msg, file=sys.stderr)


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    setup_logging()
    log.info("ManageEngine CallNotes %s iniciando (%s)", __version__, " ".join(argv) or "interativo")
    if not _acquire_single_instance():
        log.info("CallNotes já está aberto; janela trazida para frente")
        return
    try:
        from .ui import Ui

        agent = Agent(load_config())
        Ui(agent).run(show=("--background" not in argv))
    except Exception as e:
        log.critical("Falha ao iniciar:\n%s", traceback.format_exc())
        _fatal(f"O CallNotes não conseguiu iniciar:\n\n{e}\n\nDetalhes em:\n{LOG_FILE}")
