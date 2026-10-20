"""Editor do rascunho de e-mail (componente usado na aba "E-mail" da janela
principal; também abre sozinho pelo CLI). Nada é enviado: você edita, copia e
cola no seu cliente de e-mail. As edições são salvas automaticamente."""
from __future__ import annotations

import logging
import tkinter as tk
from pathlib import Path

from . import theme as T
from .library import load_ata
from .output import update_email

log = logging.getLogger(__name__)


class EmailEditor(tk.Frame):
    def __init__(self, parent: tk.Misc, folder: Path, ata: dict | None = None):
        super().__init__(parent, bg=T.PANEL)
        self.folder = Path(folder)
        email = (ata if ata is not None else load_ata(self.folder)).get("email") or {}
        self._dirty = False
        self._autosave_job = None

        tk.Label(self, text="Revise e edite à vontade. Nada é enviado automaticamente — "
                            "copie e cole no seu e-mail.", bg=T.PANEL, fg=T.MUTED,
                 font=(T.FONT, 9)).pack(anchor="w", padx=20, pady=(16, 6))
        self.to = self._field("Para", email.get("para", ""))
        self.subject = self._field("Assunto", email.get("assunto", ""))

        tk.Label(self, text="Mensagem", bg=T.PANEL, fg=T.MUTED, font=(T.FONT, 9)).pack(
            anchor="w", padx=20, pady=(10, 2))
        box = tk.Frame(self, bg=T.INPUT)
        box.pack(fill="both", expand=True, padx=20)
        scroll = tk.Scrollbar(box)
        scroll.pack(side="right", fill="y")
        self.text = tk.Text(box, wrap="word", undo=True, bg=T.INPUT, fg=T.FG,
                            insertbackground=T.FG, relief="flat", font=(T.FONT, 11),
                            padx=14, pady=12, yscrollcommand=scroll.set,
                            selectbackground=T.BLUE)
        self.text.pack(fill="both", expand=True)
        scroll.config(command=self.text.yview)
        self.text.insert("1.0", email.get("corpo", ""))
        self.text.edit_modified(False)
        self.text.edit_reset()

        bar = tk.Frame(self, bg=T.PANEL)
        bar.pack(fill="x", padx=20, pady=(10, 16))
        self.status = tk.Label(bar, text="", bg=T.PANEL, fg=T.GREEN, font=(T.FONT, 9))
        self.status.pack(side="left")
        T.button(bar, "Copiar e-mail", self.copy_body, primary=True).pack(side="right")
        T.button(bar, "Copiar assunto", self.copy_subject).pack(side="right", padx=(0, 8))

        for widget in (self.to, self.subject):
            widget.bind("<KeyRelease>", lambda _e: self._changed())
        self.text.bind("<<Modified>>", self._on_text_modified)
        for widget in (self.to, self.subject, self.text):
            widget.bind("<Control-s>", lambda _e: (self.flush(), "break")[1])

    def _field(self, label: str, value: str) -> tk.Entry:
        tk.Label(self, text=label, bg=T.PANEL, fg=T.MUTED, font=(T.FONT, 9)).pack(
            anchor="w", padx=20, pady=(6, 2))
        e = tk.Entry(self, bg=T.INPUT, fg=T.FG, insertbackground=T.FG, relief="flat",
                     font=(T.FONT, 11), selectbackground=T.BLUE)
        e.pack(fill="x", padx=20, ipady=6)
        e.insert(0, value or "")
        return e

    # ---------------------------------------------------------------- salvar
    def _on_text_modified(self, _e=None) -> None:
        if self.text.edit_modified():
            self.text.edit_modified(False)
            self._changed()

    def _changed(self) -> None:
        self._dirty = True
        self.status.config(text="Editando…", fg=T.MUTED)
        if self._autosave_job:
            self.after_cancel(self._autosave_job)
        self._autosave_job = self.after(1200, self.flush)

    def values(self) -> tuple[str, str, str]:
        return (self.to.get().strip(), self.subject.get().strip(),
                self.text.get("1.0", "end-1c").strip())

    def flush(self) -> None:
        """Grava se houver alterações (chamado no autosave, ao trocar de reunião e ao fechar)."""
        if self._autosave_job:
            try:
                self.after_cancel(self._autosave_job)
            except tk.TclError:
                pass
            self._autosave_job = None
        if not self._dirty:
            return
        try:
            update_email(self.folder, *self.values())
            self._dirty = False
            if self.winfo_exists():
                self.status.config(text="Salvo ✓", fg=T.GREEN)
        except Exception:
            log.exception("Falha ao salvar o rascunho")
            if self.winfo_exists():
                self.status.config(text="Não consegui salvar (veja o log)", fg=T.RED)

    # ---------------------------------------------------------------- copiar
    def _copy(self, text: str, msg: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()
        self.status.config(text=msg, fg=T.GREEN)

    def copy_body(self) -> None:
        self._copy(self.values()[2], "E-mail copiado ✓ — cole no seu cliente de e-mail")

    def copy_subject(self) -> None:
        self._copy(self.values()[1], "Assunto copiado ✓")


def latest_note_folder(notes_dir: str | Path) -> Path | None:
    folders = [p.parent for p in Path(notes_dir).glob("*/ata.json")]
    return max(folders, key=lambda p: p.name) if folders else None


def open_standalone(folder: Path) -> None:
    """Abre só o editor (usado pelo CLI: `CallNotes.exe draft`)."""
    root = tk.Tk()
    root.title("Rascunho de e-mail — CallNotes")
    root.configure(bg=T.PANEL)
    root.geometry("760x620")
    editor = EmailEditor(root, folder)
    editor.pack(fill="both", expand=True)

    def close():
        editor.flush()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    root.mainloop()
