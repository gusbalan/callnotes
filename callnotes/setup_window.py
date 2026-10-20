"""Janela da primeira execução: obtém os modelos de IA locais (uma única vez).

Se o instalador "offline" foi usado, os modelos já vêm junto e esta janela
nem aparece.
"""
from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
from tkinter import ttk
from typing import Callable

from .models import download_all, pending_downloads

log = logging.getLogger(__name__)

BG, FG, MUTED, ACCENT = "#1e2230", "#f2f4f8", "#9aa3b5", "#4f8cff"
FONT = "Segoe UI"


def _gb(n: int) -> str:
    return f"{n / 1e9:.2f} GB" if n >= 1e8 else f"{n / 1e6:.0f} MB"


class SetupWindow:
    def __init__(self, root: tk.Tk, cfg: dict, on_done: Callable[[], None],
                 on_cancel: Callable[[], None]):
        self.cfg, self.on_done, self.on_cancel = cfg, on_done, on_cancel
        self.files = pending_downloads(cfg)
        self.q: queue.Queue = queue.Queue()
        self.cancelled = False

        w = self.win = tk.Toplevel(root)
        w.title("CallNotes — preparando a IA local")
        w.configure(bg=BG)
        w.resizable(False, False)
        w.protocol("WM_DELETE_WINDOW", self._cancel)

        f = tk.Frame(w, bg=BG, padx=24, pady=20)
        f.pack(fill="both", expand=True)
        tk.Label(f, text="Preparando a IA do CallNotes", bg=BG, fg=FG,
                 font=(FONT, 13, "bold")).pack(anchor="w")
        tk.Label(f, text=("Vou baixar os modelos de transcrição e de linguagem (cerca de 3 GB).\n"
                          "Isso acontece só desta vez. Depois, tudo roda offline no seu computador:\n"
                          "nenhum áudio ou texto das suas calls sai da máquina."),
                 bg=BG, fg=MUTED, font=(FONT, 9), justify="left").pack(anchor="w", pady=(4, 14))

        self.file_lbl = tk.Label(f, text="Iniciando…", bg=BG, fg=FG, font=(FONT, 9), anchor="w")
        self.file_lbl.pack(fill="x")
        style = ttk.Style(w)
        style.theme_use("default")
        style.configure("CN.Horizontal.TProgressbar", troughcolor="#2a2f40", background=ACCENT,
                        bordercolor=BG, lightcolor=ACCENT, darkcolor=ACCENT)
        self.bar = ttk.Progressbar(f, length=460, mode="determinate", maximum=1000,
                                   style="CN.Horizontal.TProgressbar")
        self.bar.pack(fill="x", pady=(6, 4))
        self.size_lbl = tk.Label(f, text="", bg=BG, fg=MUTED, font=(FONT, 8), anchor="w")
        self.size_lbl.pack(fill="x")

        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=(14, 0))
        self.retry_btn = tk.Button(row, text="Tentar de novo", command=self._start, relief="flat",
                                   bg=ACCENT, fg="white", padx=12, pady=3, font=(FONT, 10))
        tk.Button(row, text="Cancelar", command=self._cancel, relief="flat", bg="#2a2f40", fg=FG,
                  padx=12, pady=3, font=(FONT, 10)).pack(side="right")

        w.update_idletasks()
        x = (w.winfo_screenwidth() - w.winfo_reqwidth()) // 2
        y = (w.winfo_screenheight() - w.winfo_reqheight()) // 3
        w.geometry(f"+{x}+{y}")
        w.lift()
        self._start()
        self._poll()

    def _start(self) -> None:
        self.retry_btn.pack_forget()
        self.files = pending_downloads(self.cfg)
        n = len(self.files)

        def progress(label, done, total):
            self.q.put(("progress", label, done, total))

        def work():
            try:
                for i, mf in enumerate(self.files, 1):
                    self.q.put(("file", f"({i}/{n}) {mf.label}"))
                    download_all([mf], progress, cancel=lambda: self.cancelled)
                self.q.put(("done",))
            except InterruptedError:
                pass
            except Exception as e:
                log.exception("Falha ao baixar modelos")
                self.q.put(("error", str(e)))

        threading.Thread(target=work, name="model-download", daemon=True).start()

    def _poll(self) -> None:
        try:
            while True:
                kind, *a = self.q.get_nowait()
                if kind == "file":
                    self.file_lbl.config(text=a[0])
                    self.bar["value"] = 0
                elif kind == "progress":
                    _label, done, total = a
                    if total:
                        self.bar["value"] = int(done * 1000 / total)
                        self.size_lbl.config(text=f"{_gb(done)} de {_gb(total)}")
                elif kind == "done":
                    self.win.destroy()
                    self.on_done()
                    return
                elif kind == "error":
                    self.file_lbl.config(text="Não consegui baixar. Verifique a internet ou o proxy "
                                              "da empresa (ou use o instalador offline).")
                    self.size_lbl.config(text=a[0][:120])
                    self.retry_btn.pack(side="right", padx=(8, 0))
        except queue.Empty:
            pass
        if self.win.winfo_exists():
            self.win.after(200, self._poll)

    def _cancel(self) -> None:
        self.cancelled = True
        self.win.destroy()
        self.on_cancel()
