"""Interface do CallNotes em HTML/CSS/JS dentro de janelas nativas (pywebview + WebView2).

Três janelas, todas carregando arquivos locais de `callnotes/ui/` (nada vem da internet):
- principal (`index.html`): barra lateral de conversas + abas; fechar = esconder;
- popup (`popup.html`): "Reunião iniciada" no canto superior direito, some em ~30 s;
- pílula (`pill.html`): sempre visível durante a gravação quando a janela principal não está
  em foco; onda de áudio, cronômetro, pausar/encerrar e avisos ("A reunião acabou?").

O JavaScript chama a classe `Api` (`window.pywebview.api.*`); o Python avisa o JavaScript com
`window.cn.onEvent(nome, dados)`.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
from pathlib import Path

from . import __version__, library, output
from .config import LOGS_DIR, RESOURCE_DIR, USER_CONFIG

log = logging.getLogger(__name__)

UI_DIR = (RESOURCE_DIR / "callnotes" / "ui") if (RESOURCE_DIR / "callnotes" / "ui").is_dir() \
    else Path(__file__).resolve().parent / "ui"

POPUP_SIZE = (380, 206)
PILL_SIZE = (340, 64)
PILL_EXPANDED = (380, 190)


def _uri(name: str) -> str:
    return (UI_DIR / name).as_uri()


class Api:
    """Métodos chamados pelo JavaScript. Exceções viram promessas rejeitadas no JS."""

    def __init__(self, agent, ui: "Ui"):
        self._agent = agent
        self._ui = ui

    # ---------------------------------------------------------- app
    def app_info(self) -> dict:
        from . import hardware, models

        cfg = self._agent.cfg
        try:
            hw = hardware.detect(str(models.llama_server_exe("vulkan") or "") or None).to_dict()
        except Exception:
            hw = {}
        return {"version": __version__, "user": cfg["user"]["name"], "notes_dir": str(self._agent.notes_dir),
                "notes_tab": bool(cfg["ui"].get("notes_tab", True)),
                "consent_reminder": bool(cfg["ui"].get("consent_reminder", True)),
                "models_pending": [f.label for f in models.pending_downloads(cfg)],
                "whisper": models.whisper_name(cfg), "llm": models.llm_name(cfg), "hardware": hw}

    def status(self) -> dict:
        return self._agent.status()

    # ---------------------------------------------------------- conversas
    def list_conversations(self) -> list[dict]:
        return [m.to_dict() for m in library.list_meetings(self._agent.notes_dir)]

    def search(self, query: str) -> list[str]:
        ms = library.filter_meetings(library.list_meetings(self._agent.notes_dir), query or "")
        return [m.key for m in ms]

    def _folder(self, conv_id: str) -> Path:
        return library.find(self._agent.notes_dir, conv_id)

    def get_conversation(self, conv_id: str) -> dict:
        folder = self._folder(conv_id)
        ata = library.load_ata(folder)
        meta = ata.get("meta") or {}
        st = ata.get("status") or "pronta"
        me = self._agent.cfg["user"]["name"]
        segs = [s.to_dict() for s in library.load_segments(folder, me)]
        job = self._agent.jobs.get(conv_id)
        conv = {"id": conv_id, "title": ata.get("titulo") or conv_id, "status": st,
                "stage": (job or {}).get("stage") or ata.get("etapa") or "", "error": ata.get("erro"),
                "platform": meta.get("platform", ""), "started_at": meta.get("started_at"),
                "duration_min": meta.get("duration_min"),
                "participants_count": len(ata.get("partes") or ata.get("participantes") or [])}
        has_analysis = bool(ata.get("topicos") is not None and ("relevancia" in ata or "itens_de_acao" in ata))
        if has_analysis and "relevancia" not in ata:     # ata da v0.3
            ata["relevancia"] = {"itens_de_acao": ata.get("itens_de_acao") or [],
                                 "proximos_passos": ata.get("proximos_passos") or []}
        return {"conversation": conv, "analysis": ata if has_analysis else None, "segments": segs,
                "notes": output.load_notes(folder), "email": ata.get("email") or {},
                "user_label": me, "active": bool(self._agent.active and self._agent.active.folder == folder)}

    def rename(self, conv_id: str, title: str) -> bool:
        title = (title or "").strip()[:200]
        if not title:
            return False
        output.update_ata(self._folder(conv_id), titulo=title, titulo_editado=True)
        return True

    def delete(self, conv_id: str) -> bool:
        folder = self._folder(conv_id)
        a = self._agent.active
        if (a and a.folder == folder) or conv_id in self._agent.jobs:
            raise RuntimeError("Esta conversa ainda está sendo gravada ou processada.")
        library.delete_meeting(folder)
        return True

    def reprocess(self, conv_id: str) -> bool:
        self._agent.reprocess(self._folder(conv_id))
        return True

    def save_email(self, conv_id: str, para: str, assunto: str, corpo: str) -> bool:
        output.update_email(self._folder(conv_id), para or "", assunto or "", corpo or "")
        return True

    def regenerate_email(self, conv_id: str) -> dict:
        return self._agent.regenerate_email(self._folder(conv_id))

    def save_notes(self, conv_id: str, text: str) -> bool:
        output.save_notes(self._folder(conv_id), text or "")
        return True

    def open_folder(self, conv_id: str) -> bool:
        os.startfile(self._folder(conv_id))  # type: ignore[attr-defined]
        return True

    def open_log(self, conv_id: str | None = None) -> bool:
        target = LOGS_DIR / conv_id if conv_id and (LOGS_DIR / conv_id).is_dir() else LOGS_DIR
        target.mkdir(parents=True, exist_ok=True)
        os.startfile(target)  # type: ignore[attr-defined]
        return True

    def copy_text(self, text: str) -> bool:
        """Área de transferência pelo Windows (o WebView com file:// nem sempre libera a do navegador)."""
        import win32clipboard

        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(text or "", win32clipboard.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()
        return True

    # ---------------------------------------------------------- gravação
    def record_now(self) -> bool:
        return self._agent.record_now()

    def stop_recording(self) -> bool:
        self._agent.stop_recording()
        return True

    def pause(self) -> bool:
        self._agent.pause()
        return True

    def resume(self) -> bool:
        self._agent.resume()
        return True

    def popup_answer(self, start: bool, reason: str = "clique") -> bool:
        self._agent.popup_answer(bool(start), reason)
        return True

    def popup_rendered(self) -> bool:
        log.info("Popup exibido na tela")
        return True

    def notice_answer(self, kind: str, answer: str) -> bool:
        self._agent.answer_notice(kind, answer)
        return True

    def main_focus(self, focused: bool) -> bool:
        """A janela principal avisa quando ganha/perde o foco (a pílula aparece fora dela)."""
        self._ui._set_focus(bool(focused))
        return True

    def pill_open_main(self) -> bool:
        self._ui.show_main()
        return True

    def pill_resize(self, expanded: bool) -> bool:
        self._ui.resize_pill(bool(expanded))
        return True

    # ---------------------------------------------------------- configurações e manutenção
    def get_settings(self) -> dict:
        c = self._agent.cfg
        return {"name": c["user"]["name"], "role": c["user"]["role"], "company": c["user"]["company"],
                "email_signoff": c["user"]["email_signoff"], "default_to": c["email"].get("default_to", ""),
                "vocabulary": "\n".join(c.get("vocabulary") or []),
                "whisper": c["transcription"].get("model", "auto"), "llm": c["llm"].get("model", "auto"),
                "auto_start": bool(c["detection"].get("auto_start")),
                "keep_audio": bool(c["recording"].get("keep_audio")),
                "notes_tab": bool(c["ui"].get("notes_tab", True)), "config_path": str(USER_CONFIG)}

    def save_settings(self, s: dict) -> bool:
        import yaml

        cur = yaml.safe_load(USER_CONFIG.read_text(encoding="utf-8")) if USER_CONFIG.exists() else {}
        cur = cur or {}
        cur.setdefault("user", {}).update({k: s[k] for k in ("name", "role", "company", "email_signoff") if k in s})
        cur.setdefault("email", {})["default_to"] = s.get("default_to", "")
        cur["vocabulary"] = [v.strip() for v in (s.get("vocabulary") or "").splitlines() if v.strip()]
        cur.setdefault("transcription", {})["model"] = s.get("whisper", "auto")
        cur.setdefault("llm", {})["model"] = s.get("llm", "auto")
        cur.setdefault("detection", {})["auto_start"] = bool(s.get("auto_start"))
        cur.setdefault("recording", {})["keep_audio"] = bool(s.get("keep_audio"))
        cur.setdefault("ui", {})["notes_tab"] = bool(s.get("notes_tab", True))
        USER_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        USER_CONFIG.write_text(yaml.safe_dump(cur, allow_unicode=True, sort_keys=False), encoding="utf-8")
        from .config import load_config
        new = load_config()
        self._agent.cfg.clear()
        self._agent.cfg.update(new)
        self._agent._transcriber = None if not self._agent.active else self._agent._transcriber
        return True

    def edit_config_file(self) -> bool:
        subprocess.Popen(["notepad.exe", str(USER_CONFIG)])
        return True

    def diagnose(self) -> str:
        return self._agent.diagnose_text()

    def start_downloads(self) -> bool:
        self._agent.start_downloads()
        return True

    def install_update(self) -> str:
        return self._agent.install_update()


class Ui:
    def __init__(self, agent):
        self.agent = agent
        agent.ui = self
        self.api = Api(agent, self)
        self.main = self.popup = self.pill = None
        self._pill_visible = False
        self._main_focused = True
        self._quitting = False
        self._lock = threading.Lock()

    # ---------------------------------------------------------- janelas
    def run(self, show: bool = True) -> None:
        import webview

        self.main = webview.create_window(
            "ManageEngine CallNotes", _uri("index.html"), js_api=self.api, width=1320, height=860,
            min_size=(980, 640), hidden=not show, background_color="#FFFFFF", text_select=True)
        self.main.events.closing += self._on_main_closing
        self.main.events.shown += lambda: self._set_focus(True)
        self.main.events.minimized += lambda: self._set_focus(False)
        self.main.events.restored += lambda: self._set_focus(True)
        x, y = self._corner(*POPUP_SIZE)
        self.popup = webview.create_window(
            "CallNotes — Reunião iniciada", _uri("popup.html"), js_api=self.api, width=POPUP_SIZE[0],
            height=POPUP_SIZE[1], x=x, y=y, frameless=True, on_top=True, resizable=False, hidden=True,
            focus=False, background_color="#231F20")
        px, py = self._corner(*PILL_SIZE, top=False)
        self.pill = webview.create_window(
            "CallNotes — Gravando", _uri("pill.html"), js_api=self.api, width=PILL_SIZE[0], height=PILL_SIZE[1],
            x=px, y=py, frameless=True, easy_drag=True, on_top=True, resizable=False, hidden=True,
            focus=False, background_color="#231F20")
        webview.start(self._started, gui="edgechromium", private_mode=False,
                      storage_path=str(LOGS_DIR.parent / "webview"))

    def _started(self) -> None:
        try:
            self.agent.start_services()
        except Exception:
            log.exception("Falha iniciando os serviços")

    @staticmethod
    def _corner(w: int, h: int, top: bool = True) -> tuple[int, int]:
        try:
            import webview
            s = webview.screens[0]
            return (s.width - w - 18, 18 if top else s.height - h - 64)
        except Exception:
            return (1500, 18 if top else 900)

    def _on_main_closing(self):
        if self._quitting:
            return True
        self.main.hide()                       # fechar = esconder; continua na bandeja
        self._set_focus(False)
        return False

    def _set_focus(self, focused: bool) -> None:
        self._main_focused = focused
        self._sync_pill()

    def show_main(self, conv_id: str | None = None, tab: str | None = None) -> None:
        if not self.main:
            return
        self.main.show()
        self.main.restore()
        self._set_focus(True)
        if conv_id:
            self._js(self.main, "open", {"id": conv_id, "tab": tab})

    def resize_pill(self, expanded: bool) -> None:
        if not self.pill:
            return
        w, h = PILL_EXPANDED if expanded else PILL_SIZE
        self.pill.resize(w, h)

    def _sync_pill(self) -> None:
        """Pílula aparece durante a gravação quando a janela principal não está à vista,
        ou sempre que houver um aviso (ex.: "A reunião acabou?")."""
        if not self.pill:
            return
        st = self.agent.status()
        recording = st["state"] in ("recording", "paused")
        want = recording and (not self._main_focused or bool(st.get("notice")))
        with self._lock:
            if want and not self._pill_visible:
                self.pill.show()
                self._pill_visible = True
            elif not want and self._pill_visible:
                self.pill.hide()
                self._pill_visible = False

    @staticmethod
    def _js(window, event: str, data=None) -> None:
        if window is None:
            return
        payload = json.dumps(data, ensure_ascii=False)
        window.evaluate_js(f"window.cn && window.cn.onEvent({json.dumps(event)}, {payload})")

    # ---------------------------------------------------------- eventos do agente
    def push(self, event: str, *args) -> None:
        if event == "popup_show":
            self._js(self.popup, "prompt", {"platform": args[0],
                                            "consent": self.agent.cfg["ui"].get("consent_reminder", True),
                                            "timeout": int(self.agent.det.get("popup_timeout_s", 30))})
            self.popup.show()
        elif event == "popup_hide":
            self.popup.hide()
        elif event == "show_main":
            self.show_main()
        elif event in ("recording_started", "recording_stopped", "conversation_changed", "conversation_ready",
                       "notice", "update_ready", "models_ready"):
            self._js(self.main, event, args[0] if args else None)
            self._js(self.pill, event, args[0] if args else None)
            if event == "recording_started":
                self.popup.hide()
            if event == "conversation_ready":
                self.show_main(args[0], "email")
            self._sync_pill()
        elif event == "quit":
            self._quitting = True
            for w in (self.pill, self.popup, self.main):
                try:
                    w.destroy()
                except Exception:
                    pass
