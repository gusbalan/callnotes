"""Popup no canto superior direito da tela.

Estado 1 — "Reunião iniciada": [Iniciar transcrição] (azul) e [Encerrar] (vermelho,
dispensa o popup sem transcrever).
Estado 2 — gravando: indicador "● Transcrevendo" com cronômetro e [Encerrar]
(vermelho, para a gravação e gera a ata). O "–" esconde o indicador; a gravação
continua e pode ser encerrada pela janela principal ou pela bandeja.
"""
from __future__ import annotations

import time
import tkinter as tk
from typing import Callable

BG, FG, MUTED, BORDER = "#1e2230", "#f2f4f8", "#9aa3b5", "#343a4d"
BLUE, BLUE_HOVER = "#4f8cff", "#3d74db"
RED, RED_HOVER = "#e5484d", "#c93b40"
FONT = "Segoe UI"


def _btn(parent, text, cmd, bg, hover, bold=True):
    b = tk.Button(parent, text=text, command=cmd, bg=bg, fg="white", activebackground=hover,
                  activeforeground="white", relief="flat", bd=0, padx=14, pady=6,
                  font=(FONT, 10, "bold" if bold else "normal"), cursor="hand2")
    b.bind("<Enter>", lambda _e: b.config(bg=hover))
    b.bind("<Leave>", lambda _e: b.config(bg=bg))
    return b


class MeetingPopup:
    def __init__(self, root: tk.Misc, signal, *, timeout_s: int, timeout_starts: bool,
                 consent_reminder: bool, on_start: Callable[[], None],
                 on_dismiss: Callable[[], None], on_stop: Callable[[], None]):
        self.signal = signal
        self.on_start, self.on_dismiss, self.on_stop = on_start, on_dismiss, on_stop
        self.remaining = int(timeout_s)
        self.timeout_starts = timeout_starts
        self.consent_reminder = consent_reminder
        self.state = "prompt"
        self.closed = False
        self.started_at = 0.0

        w = self.win = tk.Toplevel(root)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=BORDER)
        self.body = tk.Frame(w, bg=BG, padx=18, pady=14)
        self.body.pack(fill="both", expand=True, padx=1, pady=1)
        self._build_prompt()
        self._place()
        self._tick()

    # ---------------------------------------------------------------- layout
    def _clear(self) -> None:
        for child in self.body.winfo_children():
            child.destroy()

    def _place(self) -> None:
        w = self.win
        w.update_idletasks()
        x = w.winfo_screenwidth() - w.winfo_reqwidth() - 24
        w.geometry(f"+{x}+24")
        w.lift()

    def _build_prompt(self) -> None:
        self._clear()
        b = self.body
        tk.Label(b, text="Reunião iniciada", bg=BG, fg=FG, font=(FONT, 12, "bold")).pack(anchor="w")
        sub = self.signal.platform + (f" — {self.signal.title[:48]}" if self.signal.title else "")
        tk.Label(b, text=sub, bg=BG, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
        if self.consent_reminder:
            tk.Label(b, text="Avise os participantes antes de transcrever.", bg=BG, fg=MUTED,
                     font=(FONT, 8)).pack(anchor="w", pady=(6, 0))
        row = tk.Frame(b, bg=BG)
        row.pack(fill="x", pady=(12, 0))
        _btn(row, "Iniciar transcrição", self._start, BLUE, BLUE_HOVER).pack(side="left")
        _btn(row, "Encerrar", self._dismiss, RED, RED_HOVER).pack(side="left", padx=(8, 0))
        self.countdown = tk.Label(b, text="", bg=BG, fg=MUTED, font=(FONT, 8))
        self.countdown.pack(anchor="e", pady=(8, 0))

    def _build_recording(self) -> None:
        self._clear()
        b = self.body
        top = tk.Frame(b, bg=BG)
        top.pack(fill="x")
        self.dot = tk.Label(top, text="●", bg=BG, fg=RED, font=(FONT, 12))
        self.dot.pack(side="left")
        tk.Label(top, text="Transcrevendo", bg=BG, fg=FG, font=(FONT, 11, "bold")).pack(side="left", padx=(4, 0))
        hide = tk.Label(top, text="–", bg=BG, fg=MUTED, font=(FONT, 13, "bold"), cursor="hand2")
        hide.pack(side="right")
        hide.bind("<Button-1>", lambda _e: self.close())
        tk.Label(b, text=self.signal.platform, bg=BG, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
        row = tk.Frame(b, bg=BG)
        row.pack(fill="x", pady=(10, 0))
        self.timer = tk.Label(row, text="00:00", bg=BG, fg=FG, font=(FONT, 14))
        self.timer.pack(side="left")
        _btn(row, "Encerrar", self._stop, RED, RED_HOVER).pack(side="right")

    # ---------------------------------------------------------------- estados
    def to_recording(self, started_at: float | None = None) -> None:
        if self.closed:
            return
        self.state = "recording"
        self.started_at = started_at or time.time()
        self._build_recording()
        self._place()

    def _tick(self) -> None:
        if self.closed:
            return
        if self.state == "prompt":
            if self.remaining <= 0:
                self._start() if self.timeout_starts else self._dismiss()
                return
            self.countdown.config(text=f"fecha em {self.remaining}s")
            self.remaining -= 1
        else:
            secs = int(time.time() - self.started_at)
            h, m, s = secs // 3600, secs % 3600 // 60, secs % 60
            self.timer.config(text=f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}")
            self.dot.config(fg=RED if secs % 2 == 0 else BG)
        self.win.after(1000, self._tick)

    def _start(self) -> None:
        if self.state == "prompt" and not self.closed:
            self.on_start()   # o agente chama to_recording() se a gravação começar

    def _dismiss(self) -> None:
        if not self.closed:
            self.close()
            self.on_dismiss()

    def _stop(self) -> None:
        if not self.closed:
            self.close()
            self.on_stop()

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            try:
                self.win.destroy()
            except tk.TclError:
                pass
