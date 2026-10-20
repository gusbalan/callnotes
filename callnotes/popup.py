"""Popup no canto inferior direito da tela quando uma call começa."""
from __future__ import annotations

import tkinter as tk
from typing import Callable

BG, FG, MUTED, ACCENT, BORDER = "#1e2230", "#f2f4f8", "#9aa3b5", "#4f8cff", "#343a4d"
FONT = "Segoe UI"


class CallPopup:
    def __init__(self, root: tk.Tk, signal, timeout_s: int, timeout_accepts: bool,
                 consent_reminder: bool, on_result: Callable[[bool, str], None]):
        self.on_result = on_result
        self.remaining = int(timeout_s)
        self.timeout_accepts = timeout_accepts
        self.done = False

        w = self.win = tk.Toplevel(root)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=BORDER)

        f = tk.Frame(w, bg=BG, padx=18, pady=14)
        f.pack(fill="both", expand=True, padx=1, pady=1)

        tk.Label(f, text=f"●  Call detectada — {signal.platform}", bg=BG, fg=FG,
                 font=(FONT, 11, "bold")).pack(anchor="w")
        if signal.title:
            tk.Label(f, text=signal.title[:64], bg=BG, fg=MUTED,
                     font=(FONT, 9)).pack(anchor="w")

        tk.Label(f, text="Com quem é a call? (opcional)", bg=BG, fg=MUTED,
                 font=(FONT, 9)).pack(anchor="w", pady=(10, 2))
        self.entry = tk.Entry(f, width=40, bg="#2a2f40", fg=FG, insertbackground=FG,
                              relief="flat", font=(FONT, 10))
        self.entry.pack(fill="x", ipady=4)

        if consent_reminder:
            tk.Label(f, text="Lembre de avisar os participantes que a call será transcrita.",
                     bg=BG, fg=MUTED, font=(FONT, 8)).pack(anchor="w", pady=(6, 0))

        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=(12, 0))
        self.countdown = tk.Label(row, bg=BG, fg=MUTED, font=(FONT, 8))
        self.countdown.pack(side="left")
        tk.Button(row, text="Transcrever", command=lambda: self._finish(True), bg=ACCENT,
                  fg="white", activebackground="#3d74db", activeforeground="white",
                  relief="flat", padx=14, pady=4, font=(FONT, 10, "bold"),
                  cursor="hand2").pack(side="right")
        tk.Button(row, text="Ignorar", command=lambda: self._finish(False), bg="#2a2f40",
                  fg=FG, activebackground="#343a4d", activeforeground=FG, relief="flat",
                  padx=12, pady=4, font=(FONT, 10), cursor="hand2").pack(side="right", padx=(0, 8))

        w.bind("<Return>", lambda _e: self._finish(True))
        w.bind("<Escape>", lambda _e: self._finish(False))

        w.update_idletasks()
        x = w.winfo_screenwidth() - w.winfo_reqwidth() - 24
        y = w.winfo_screenheight() - w.winfo_reqheight() - 80
        w.geometry(f"+{x}+{y}")
        w.lift()
        w.focus_force()
        self.entry.focus_set()
        self._tick()

    def _tick(self) -> None:
        if self.done:
            return
        if self.remaining <= 0:
            self._finish(self.timeout_accepts)
            return
        self.countdown.config(text=f"fecha em {self.remaining}s")
        self.remaining -= 1
        self.win.after(1000, self._tick)

    def _finish(self, accepted: bool) -> None:
        if self.done:
            return
        self.done = True
        ctx = self.entry.get().strip()
        self.win.destroy()
        self.on_result(accepted, ctx)

    def close(self) -> None:
        """Fecha sem resposta (ex.: a call acabou antes do clique)."""
        if not self.done:
            self.done = True
            self.win.destroy()
