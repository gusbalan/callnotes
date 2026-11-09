"""Janelas do agente: popup "Reunião iniciada" e tela de conexão (chave)."""
from __future__ import annotations

import time
import tkinter as tk
from typing import Callable

GRAPHITE, GRAPHITE_2, WHITE, MUTED = "#231F20", "#3A3536", "#FFFFFF", "#BDBDBD"
BLUE, BLUE_DEEP, RED, RED_DEEP, YELLOW = "#0078B6", "#005A8A", "#CA2031", "#A01A27", "#FFCD22"
FONT = "Segoe UI"


def _btn(parent, text, cmd, bg, hover, fg=WHITE):
    b = tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg, activebackground=hover, activeforeground=fg,
                  relief="flat", bd=0, padx=14, pady=6, font=(FONT, 10, "bold"), cursor="hand2")
    b.bind("<Enter>", lambda _e: b.config(bg=hover))
    b.bind("<Leave>", lambda _e: b.config(bg=bg))
    return b


class MeetingPopup:
    """Canto superior direito. "Reunião iniciada": [Iniciar transcrição] [Encerrar].
    Depois de iniciar: indicador com cronômetro e [Encerrar] (vermelho)."""

    def __init__(self, root, platform: str, detail: str, *, timeout_s: int, consent: bool,
                 on_start: Callable[[], None], on_dismiss: Callable[[], None], on_stop: Callable[[], None]):
        self.platform, self.detail = platform, detail
        self.on_start, self.on_dismiss, self.on_stop = on_start, on_dismiss, on_stop
        self.remaining = int(timeout_s)
        self.consent = consent
        self.state = "prompt"
        self.closed = False
        self.started_at = 0.0
        w = self.win = tk.Toplevel(root)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=YELLOW)                 # filete amarelo ME na borda
        self.body = tk.Frame(w, bg=GRAPHITE, padx=18, pady=14)
        self.body.pack(fill="both", expand=True, padx=(4, 0))
        self._prompt()
        self._place()
        self._tick()

    def _clear(self):
        for c in self.body.winfo_children():
            c.destroy()

    def _place(self):
        self.win.update_idletasks()
        x = self.win.winfo_screenwidth() - self.win.winfo_reqwidth() - 24
        self.win.geometry(f"+{x}+24")
        self.win.lift()

    def _prompt(self):
        self._clear()
        b = self.body
        tk.Label(b, text="Reunião iniciada", bg=GRAPHITE, fg=WHITE, font=(FONT, 12, "bold")).pack(anchor="w")
        sub = self.platform + (f" — {self.detail[:46]}" if self.detail else "")
        tk.Label(b, text=sub, bg=GRAPHITE, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
        if self.consent:
            tk.Label(b, text="Avise os participantes antes de transcrever.", bg=GRAPHITE, fg=MUTED,
                     font=(FONT, 8)).pack(anchor="w", pady=(6, 0))
        row = tk.Frame(b, bg=GRAPHITE)
        row.pack(fill="x", pady=(12, 0))
        _btn(row, "Iniciar transcrição", self._start, BLUE, BLUE_DEEP).pack(side="left")
        _btn(row, "Encerrar", self._dismiss, RED, RED_DEEP).pack(side="left", padx=(8, 0))
        self.countdown = tk.Label(b, text="", bg=GRAPHITE, fg=MUTED, font=(FONT, 8))
        self.countdown.pack(anchor="e", pady=(8, 0))

    def to_recording(self, started_at: float | None = None):
        if self.closed:
            return
        self.state = "recording"
        self.started_at = started_at or time.time()
        self._clear()
        b = self.body
        top = tk.Frame(b, bg=GRAPHITE)
        top.pack(fill="x")
        self.dot = tk.Label(top, text="●", bg=GRAPHITE, fg=RED, font=(FONT, 12))
        self.dot.pack(side="left")
        tk.Label(top, text="Transcrevendo no CallNotes", bg=GRAPHITE, fg=WHITE, font=(FONT, 11, "bold")).pack(side="left", padx=(4, 12))
        hide = tk.Label(top, text="–", bg=GRAPHITE, fg=MUTED, font=(FONT, 13, "bold"), cursor="hand2")
        hide.pack(side="right")
        hide.bind("<Button-1>", lambda _e: self.close())
        row = tk.Frame(b, bg=GRAPHITE)
        row.pack(fill="x", pady=(10, 0))
        self.timer = tk.Label(row, text="00:00", bg=GRAPHITE, fg=WHITE, font=(FONT, 14))
        self.timer.pack(side="left")
        _btn(row, "Encerrar", self._stop, RED, RED_DEEP).pack(side="right")
        self._place()

    def _tick(self):
        if self.closed:
            return
        if self.state == "prompt":
            if self.remaining <= 0:
                self._dismiss()
                return
            self.countdown.config(text=f"fecha em {self.remaining}s")
            self.remaining -= 1
        else:
            s = int(time.time() - self.started_at)
            self.timer.config(text=f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}")
            self.dot.config(fg=RED if s % 2 == 0 else GRAPHITE)
        self.win.after(1000, self._tick)

    def _start(self):
        if self.state == "prompt" and not self.closed:
            self.on_start()

    def _dismiss(self):
        if not self.closed:
            self.close()
            self.on_dismiss()

    def _stop(self):
        if not self.closed:
            self.close()
            self.on_stop()

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self.win.destroy()
            except tk.TclError:
                pass


class ConnectWindow:
    """Tela para colar a chave gerada no app web (Conectar agente do Windows)."""

    def __init__(self, root, settings: dict, on_save: Callable[[str, str], str | None], open_web: Callable[[], None]):
        self.on_save = on_save
        w = self.win = tk.Toplevel(root)
        w.title("ManageEngine CallNotes — conectar agente")
        w.configure(bg=WHITE)
        w.resizable(False, False)
        f = tk.Frame(w, bg=WHITE, padx=26, pady=22)
        f.pack(fill="both", expand=True)
        tk.Label(f, text="Conectar ao ManageEngine CallNotes", bg=WHITE, fg=GRAPHITE, font=(FONT, 13, "bold")).pack(anchor="w")
        tk.Label(f, bg=WHITE, fg="#5A5657", font=(FONT, 9), justify="left", text=(
            "1. Abra o CallNotes no navegador e clique em “Conectar agente do Windows”.\n"
            "2. Gere uma chave e cole abaixo.")).pack(anchor="w", pady=(6, 10))
        link = tk.Label(f, text="Abrir o CallNotes no navegador", bg=WHITE, fg=BLUE, cursor="hand2",
                        font=(FONT, 9, "underline"))
        link.pack(anchor="w", pady=(0, 12))
        link.bind("<Button-1>", lambda _e: open_web())
        tk.Label(f, text="Chave do agente", bg=WHITE, fg=GRAPHITE, font=(FONT, 9, "bold")).pack(anchor="w")
        self.key = tk.Entry(f, width=56, font=(FONT, 10), relief="solid", bd=1)
        self.key.pack(fill="x", ipady=5, pady=(2, 10))
        self.key.insert(0, settings.get("agent_key", ""))
        tk.Label(f, text="Endereço do CallNotes", bg=WHITE, fg=GRAPHITE, font=(FONT, 9, "bold")).pack(anchor="w")
        self.server = tk.Entry(f, width=56, font=(FONT, 9), relief="solid", bd=1, fg="#5A5657")
        self.server.pack(fill="x", ipady=4, pady=(2, 10))
        self.server.insert(0, settings.get("server", ""))
        self.msg = tk.Label(f, text="", bg=WHITE, fg=RED, font=(FONT, 9), wraplength=420, justify="left")
        self.msg.pack(anchor="w")
        row = tk.Frame(f, bg=WHITE)
        row.pack(fill="x", pady=(10, 0))
        _btn(row, "Conectar", self._save, BLUE, BLUE_DEEP).pack(side="right")
        w.update_idletasks()
        w.geometry(f"+{(w.winfo_screenwidth() - w.winfo_reqwidth()) // 2}+{(w.winfo_screenheight() - w.winfo_reqheight()) // 3}")
        w.lift()
        w.focus_force()
        self.key.focus_set()

    def _save(self):
        self.msg.config(text="Verificando…", fg="#5A5657")
        self.win.update()
        error = self.on_save(self.key.get().strip(), self.server.get().strip())
        if error:
            self.msg.config(text=error, fg=RED)
        else:
            self.win.destroy()
