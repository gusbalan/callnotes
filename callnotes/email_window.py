"""Janela de edição do rascunho de e-mail, dentro do próprio CallNotes.

Abre automaticamente ao fim da call. Você revisa/edita Para, Assunto e Corpo,
copia para colar no seu cliente de e-mail e salva as alterações junto da ata.
"""
from __future__ import annotations

import json
import logging
import os
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

from .output import update_email

log = logging.getLogger(__name__)

BG, PANEL, FG, MUTED, ACCENT, OK = "#1e2230", "#2a2f40", "#f2f4f8", "#9aa3b5", "#4f8cff", "#3fb27f"
FONT = "Segoe UI"


class EmailDraftWindow:
    def __init__(self, root: tk.Misc, folder: Path, ata: dict | None = None):
        self.folder = Path(folder)
        if ata is None:
            ata = json.loads((self.folder / "ata.json").read_text(encoding="utf-8"))
        self.ata = ata
        email = ata.get("email") or {}

        w = self.win = tk.Toplevel(root)
        w.title(f"Rascunho de e-mail — {ata.get('titulo', 'Reunião')}")
        w.configure(bg=BG)
        w.geometry("760x620")
        w.minsize(560, 420)

        body = tk.Frame(w, bg=BG, padx=18, pady=14)
        body.pack(fill="both", expand=True)

        tk.Label(body, text=ata.get("titulo", "Reunião"), bg=BG, fg=FG,
                 font=(FONT, 13, "bold")).pack(anchor="w")
        tk.Label(body, text="Revise e edite à vontade. Nada é enviado automaticamente.",
                 bg=BG, fg=MUTED, font=(FONT, 9)).pack(anchor="w", pady=(0, 10))

        self.to = self._field(body, "Para", email.get("para", ""))
        self.subject = self._field(body, "Assunto", email.get("assunto", ""))

        tk.Label(body, text="Mensagem", bg=BG, fg=MUTED, font=(FONT, 9)).pack(anchor="w", pady=(8, 2))
        box = tk.Frame(body, bg=PANEL)
        box.pack(fill="both", expand=True)
        scroll = tk.Scrollbar(box)
        scroll.pack(side="right", fill="y")
        self.text = tk.Text(box, wrap="word", undo=True, bg=PANEL, fg=FG, insertbackground=FG,
                            relief="flat", font=(FONT, 11), padx=12, pady=10,
                            yscrollcommand=scroll.set)
        self.text.pack(fill="both", expand=True)
        scroll.config(command=self.text.yview)
        self.text.insert("1.0", email.get("corpo", ""))
        self.text.edit_modified(False)

        bar = tk.Frame(body, bg=BG)
        bar.pack(fill="x", pady=(12, 0))
        self.status = tk.Label(bar, text="", bg=BG, fg=OK, font=(FONT, 9))
        self.status.pack(side="left")
        self._button(bar, "Fechar", self.close)
        self._button(bar, "Abrir ata", self.open_note)
        self._button(bar, "Copiar assunto", self.copy_subject)
        self._button(bar, "Salvar", self.save)
        self._button(bar, "Copiar e-mail", self.copy_body, primary=True)

        self._dirty = False
        for widget in (self.to, self.subject):
            widget.bind("<Key>", lambda _e: self._mark_dirty())
        self.text.bind("<<Modified>>", self._on_text_modified)
        w.bind("<Control-s>", lambda _e: self.save())
        w.protocol("WM_DELETE_WINDOW", self.close)

        w.attributes("-topmost", True)
        w.lift()
        w.focus_force()
        w.after(1500, lambda: w.attributes("-topmost", False))
        self.text.focus_set()

    # ------------------------------------------------------------- widgets
    def _field(self, parent, label: str, value: str) -> tk.Entry:
        tk.Label(parent, text=label, bg=BG, fg=MUTED, font=(FONT, 9)).pack(anchor="w", pady=(6, 2))
        e = tk.Entry(parent, bg=PANEL, fg=FG, insertbackground=FG, relief="flat", font=(FONT, 11))
        e.pack(fill="x", ipady=5)
        e.insert(0, value or "")
        return e

    def _button(self, parent, text: str, cmd, primary: bool = False) -> None:
        tk.Button(parent, text=text, command=cmd, relief="flat", cursor="hand2", padx=12, pady=4,
                  font=(FONT, 10, "bold" if primary else "normal"),
                  bg=ACCENT if primary else PANEL, fg="white" if primary else FG,
                  activebackground="#3d74db" if primary else "#343a4d",
                  activeforeground="white" if primary else FG).pack(side="right", padx=(8, 0))

    # -------------------------------------------------------------- estado
    def _mark_dirty(self) -> None:
        self._dirty = True
        self.status.config(text="")

    def _on_text_modified(self, _e=None) -> None:
        if self.text.edit_modified():
            self._mark_dirty()
            self.text.edit_modified(False)

    def _values(self) -> tuple[str, str, str]:
        return (self.to.get().strip(), self.subject.get().strip(),
                self.text.get("1.0", "end-1c").strip())

    def _flash(self, msg: str) -> None:
        self.status.config(text=msg)
        self.win.after(2500, lambda: self.status.config(text=""))

    # -------------------------------------------------------------- ações
    def save(self) -> None:
        para, assunto, corpo = self._values()
        try:
            update_email(self.folder, para=para, assunto=assunto, corpo=corpo)
            self._dirty = False
            self._flash("Salvo ✓")
        except Exception as e:
            log.exception("Falha ao salvar rascunho")
            messagebox.showerror("CallNotes", f"Não consegui salvar: {e}", parent=self.win)

    def _copy(self, text: str, msg: str) -> None:
        self.win.clipboard_clear()
        self.win.clipboard_append(text)
        self.win.update()
        self._flash(msg)

    def copy_body(self) -> None:
        self._copy(self._values()[2], "E-mail copiado ✓ — é só colar no seu cliente de e-mail")

    def copy_subject(self) -> None:
        self._copy(self._values()[1], "Assunto copiado ✓")

    def open_note(self) -> None:
        note = self.folder / "ata.md"
        if hasattr(os, "startfile") and note.exists():
            os.startfile(note)  # type: ignore[attr-defined]

    def close(self) -> None:
        if self._dirty:
            ans = messagebox.askyesnocancel("CallNotes", "Salvar as alterações no rascunho?",
                                            parent=self.win)
            if ans is None:
                return
            if ans:
                self.save()
        self.win.destroy()


def latest_note_folder(notes_dir: str | Path) -> Path | None:
    folders = [p.parent for p in Path(notes_dir).glob("*/ata.json")]
    return max(folders, key=lambda p: p.name) if folders else None


def open_standalone(folder: Path) -> None:
    """Abre só a janela do rascunho (usado pelo CLI)."""
    root = tk.Tk()
    root.withdraw()
    win = EmailDraftWindow(root, folder)
    win.win.bind("<Destroy>", lambda e: root.destroy() if e.widget is win.win else None)
    root.mainloop()
