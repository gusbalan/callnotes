"""Janela principal do CallNotes.

┌──────────────┬──────────────────────────────────────────────┐
│ CallNotes    │  [faixa de atualização, quando houver]        │
│ ● status     │  Título da reunião                            │
│ [Gravar]     │  data · plataforma · duração · participantes  │
│ [buscar]     │  ┌Resumo┬Tópicos┬E-mail┬Transcrição┐          │
│ HOJE         │  │                                  │          │
│  Reunião A   │  │   conteúdo da aba                │          │
│  Reunião B   │  │                                  │          │
│ ONTEM …      │  └──────────────────────────────────┘          │
└──────────────┴──────────────────────────────────────────────┘

Fechar a janela só a esconde: o CallNotes continua na bandeja detectando calls.
"""
from __future__ import annotations

import logging
import os
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from . import __version__
from . import library
from . import theme as T
from .config import RESOURCE_DIR
from .email_window import EmailEditor

log = logging.getLogger(__name__)

TABS = ("Resumo", "Tópicos", "E-mail", "Transcrição")


def _style(root: tk.Misc) -> None:
    s = ttk.Style(root)
    try:
        s.theme_use("clam")
    except tk.TclError:
        pass
    s.configure("CN.TNotebook", background=T.PANEL, borderwidth=0, tabmargins=(16, 8, 16, 0))
    s.configure("CN.TNotebook.Tab", background=T.PANEL, foreground=T.MUTED, borderwidth=0,
                padding=(14, 7), font=(T.FONT, 10))
    s.map("CN.TNotebook.Tab", background=[("selected", T.INPUT), ("active", T.HOVER)],
          foreground=[("selected", T.FG), ("active", T.FG)])
    s.configure("CN.Vertical.TScrollbar", background=T.INPUT, troughcolor=T.SIDEBAR,
                bordercolor=T.SIDEBAR, arrowcolor=T.MUTED, gripcount=0, relief="flat")


def _readonly(text: tk.Text) -> None:
    """Permite selecionar e copiar (Ctrl+C / Ctrl+A), mas não editar."""
    def on_key(e):
        if e.state & 0x4 and e.keysym.lower() in ("c", "a"):
            return None
        if e.keysym in ("Up", "Down", "Left", "Right", "Prior", "Next", "Home", "End"):
            return None
        return "break"
    text.bind("<Key>", on_key)
    text.bind("<<Paste>>", lambda _e: "break")
    text.bind("<<Cut>>", lambda _e: "break")


def _rich_text(parent: tk.Misc) -> tk.Text:
    box = tk.Frame(parent, bg=T.PANEL)
    box.pack(fill="both", expand=True)
    sb = ttk.Scrollbar(box, orient="vertical", style="CN.Vertical.TScrollbar")
    sb.pack(side="right", fill="y")
    t = tk.Text(box, wrap="word", bg=T.PANEL, fg=T.FG, relief="flat", bd=0, padx=28, pady=18,
                font=(T.FONT, 11), spacing1=2, spacing3=2, cursor="arrow",
                selectbackground=T.BLUE, insertwidth=0, yscrollcommand=sb.set)
    t.pack(fill="both", expand=True)
    sb.config(command=t.yview)
    t.tag_configure("h", font=(T.FONT, 12, "bold"), foreground=T.FG, spacing1=14, spacing3=6)
    t.tag_configure("h1", font=(T.FONT, 12, "bold"), foreground=T.FG, spacing1=16, spacing3=2)
    t.tag_configure("body", foreground=T.FG, lmargin1=0, lmargin2=0)
    t.tag_configure("muted", foreground=T.MUTED)
    t.tag_configure("faint", foreground=T.FAINT, font=(T.FONT, 9))
    t.tag_configure("small", foreground=T.FAINT, font=(T.FONT, 9, "italic"), spacing1=14)
    t.tag_configure("item", lmargin1=6, lmargin2=28, spacing1=4)
    for cat, color in T.CATEGORY_COLORS.items():
        t.tag_configure(f"cat:{cat}", foreground=color, font=(T.FONT, 9, "bold"))
    t.tag_configure("me", foreground=T.BLUE, font=(T.FONT, 10, "bold"))
    t.tag_configure("other", foreground=T.GREEN, font=(T.FONT, 10, "bold"))
    _readonly(t)
    return t


def _owner(item: dict) -> str:
    bits = [b for b in (item.get("responsavel"), item.get("prazo")) if b]
    return f"  —  {' · '.join(bits)}" if bits else ""


class _ScrollList(tk.Frame):
    """Lista vertical rolável (Canvas + Frame) com rolagem pela roda do mouse."""

    def __init__(self, parent: tk.Misc):
        super().__init__(parent, bg=T.SIDEBAR)
        self.canvas = tk.Canvas(self, bg=T.SIDEBAR, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview,
                           style="CN.Vertical.TScrollbar")
        self.inner = tk.Frame(self.canvas, bg=T.SIDEBAR)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.inner.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.bind("<Enter>", lambda _e: self.bind_all("<MouseWheel>", self._wheel))
        self.bind("<Leave>", lambda _e: self.unbind_all("<MouseWheel>"))

    def _wheel(self, e) -> None:
        self.canvas.yview_scroll(int(-e.delta / 120) or (-1 if e.delta > 0 else 1), "units")

    def clear(self) -> None:
        for w in self.inner.winfo_children():
            w.destroy()
        self.canvas.yview_moveto(0)


class MainWindow:
    def __init__(self, root: tk.Misc, agent, notes_dir: str | Path):
        self.agent = agent
        self.notes_dir = Path(notes_dir)
        self.meetings: list[library.Meeting] = []
        self.selected: Path | None = None
        self.rows: dict[str, tk.Frame] = {}
        self.live: list[dict] = []
        self.editor: EmailEditor | None = None
        self.recording = False

        w = self.win = tk.Toplevel(root)
        w.title("CallNotes")
        w.configure(bg=T.BG)
        w.geometry("1180x760")
        w.minsize(880, 540)
        try:
            w.iconbitmap(default=str(RESOURCE_DIR / "icon.ico"))
        except Exception:
            pass
        w.protocol("WM_DELETE_WINDOW", self.hide)
        _style(w)

        w.grid_columnconfigure(1, weight=1)
        w.grid_rowconfigure(0, weight=1)
        self._build_sidebar()
        self._build_content()
        self.refresh()

    # ============================================================ barra lateral
    def _build_sidebar(self) -> None:
        sb = self.sidebar = tk.Frame(self.win, bg=T.SIDEBAR, width=310)
        sb.grid(row=0, column=0, sticky="nsew")
        sb.grid_propagate(False)
        sb.pack_propagate(False)

        brand = tk.Frame(sb, bg=T.SIDEBAR)
        brand.pack(fill="x", padx=18, pady=(18, 2))
        tk.Label(brand, text="CallNotes", bg=T.SIDEBAR, fg=T.FG, font=(T.FONT, 16, "bold")).pack(side="left")
        tk.Label(brand, text=f"v{__version__}", bg=T.SIDEBAR, fg=T.FAINT, font=(T.FONT, 8)).pack(
            side="left", padx=(6, 0), pady=(8, 0))

        st = tk.Frame(sb, bg=T.SIDEBAR)
        st.pack(fill="x", padx=18)
        self.status_dot = tk.Label(st, text="●", bg=T.SIDEBAR, fg=T.GREEN, font=(T.FONT, 9))
        self.status_dot.pack(side="left")
        self.status_lbl = tk.Label(st, text="Aguardando calls", bg=T.SIDEBAR, fg=T.MUTED,
                                   font=(T.FONT, 9), anchor="w")
        self.status_lbl.pack(side="left", padx=(4, 0), fill="x")

        self.rec_holder = tk.Frame(sb, bg=T.SIDEBAR)
        self.rec_holder.pack(fill="x", padx=18, pady=(14, 10))
        self._render_record_button()

        search = tk.Frame(sb, bg=T.INPUT)
        search.pack(fill="x", padx=18, pady=(0, 10))
        tk.Label(search, text="⌕", bg=T.INPUT, fg=T.FAINT, font=(T.FONT, 11)).pack(side="left", padx=(8, 0))
        self.search_var = tk.StringVar()
        self.search = tk.Entry(search, textvariable=self.search_var, bg=T.INPUT, fg=T.FG,
                               insertbackground=T.FG, relief="flat", font=(T.FONT, 10))
        self.search.pack(side="left", fill="x", expand=True, ipady=7, padx=(4, 8))
        self._placeholder(self.search, "Buscar reuniões, pessoas, assuntos")
        self.search_var.trace_add("write", lambda *_: self._render_list())

        self.list = _ScrollList(sb)
        self.list.pack(fill="both", expand=True, padx=(8, 0), pady=(0, 8))

    def _placeholder(self, entry: tk.Entry, text: str) -> None:
        # _ph é marcado ANTES de mexer no texto: a busca reage a cada alteração
        # e não pode filtrar a lista pelo texto do placeholder.
        def show(_e=None):
            if not self.search_var.get():
                entry._ph = True
                entry.config(fg=T.FAINT)
                entry.insert(0, text)
        def hide(_e=None):
            if getattr(entry, "_ph", False):
                entry.delete(0, "end")
                entry._ph = False
                entry.config(fg=T.FG)
        entry.bind("<FocusIn>", hide)
        entry.bind("<FocusOut>", show)
        show()

    def _query(self) -> str:
        return "" if getattr(self.search, "_ph", False) else self.search_var.get()

    def _render_record_button(self) -> None:
        for c in self.rec_holder.winfo_children():
            c.destroy()
        if self.recording:
            b = T.button(self.rec_holder, "■   Encerrar gravação", self.agent.toggle_recording, danger=True)
        else:
            b = T.button(self.rec_holder, "●   Gravar agora", self.agent.toggle_recording, primary=True)
        b.pack(fill="x")

    def _render_list(self) -> None:
        self.list.clear()
        self.rows = {}
        inner = self.list.inner

        for item in self.live:
            color = T.RED if item["kind"] == "recording" else T.AMBER
            f = tk.Frame(inner, bg=T.HOVER)
            f.pack(fill="x", padx=(2, 10), pady=(2, 4))
            tk.Frame(f, bg=color, width=3).pack(side="left", fill="y")
            body = tk.Frame(f, bg=T.HOVER)
            body.pack(side="left", fill="x", padx=10, pady=7)
            tk.Label(body, text=item["label"], bg=T.HOVER, fg=T.FG, font=(T.FONT, 10, "bold"),
                     anchor="w").pack(fill="x")
            tk.Label(body, text=item["detail"], bg=T.HOVER, fg=color, font=(T.FONT, 8),
                     anchor="w").pack(fill="x")

        shown = library.filter_meetings(self.meetings, self._query())
        if not shown:
            msg = ("Nenhuma reunião encontrada." if self.meetings
                   else "Nenhuma reunião ainda.\nQuando você entrar numa call, ela aparece aqui.")
            tk.Label(inner, text=msg, bg=T.SIDEBAR, fg=T.FAINT, font=(T.FONT, 9), justify="left",
                     anchor="w").pack(fill="x", padx=12, pady=12)
            return
        for label, items in library.grouped(shown):
            tk.Label(inner, text=label.upper(), bg=T.SIDEBAR, fg=T.FAINT, font=(T.FONT, 8, "bold"),
                     anchor="w").pack(fill="x", padx=12, pady=(12, 3))
            for m in items:
                self._row(inner, m)

    def _row(self, parent: tk.Misc, m: library.Meeting) -> None:
        sel = self.selected is not None and Path(m.folder) == Path(self.selected)
        bg = T.SELECTED if sel else T.SIDEBAR
        f = tk.Frame(parent, bg=bg, cursor="hand2")
        f.pack(fill="x", padx=(2, 10), pady=1)
        title = m.title if len(m.title) <= 38 else m.title[:37] + "…"
        t = tk.Label(f, text=title, bg=bg, fg=T.FG, font=(T.FONT, 10), anchor="w")
        t.pack(fill="x", padx=10, pady=(7, 0))
        s = tk.Label(f, text=m.subtitle(), bg=bg, fg=T.MUTED, font=(T.FONT, 8), anchor="w")
        s.pack(fill="x", padx=10, pady=(0, 7))
        widgets = (f, t, s)

        def paint(color):
            for w in widgets:
                w.config(bg=color)

        for w in widgets:
            w.bind("<Button-1>", lambda _e, folder=m.folder: self.select(folder))
            w.bind("<Enter>", lambda _e: None if self.selected == m.folder else paint(T.HOVER))
            w.bind("<Leave>", lambda _e: None if self.selected == m.folder else paint(T.SIDEBAR))
        self.rows[str(m.folder)] = f

    # =============================================================== conteúdo
    def _build_content(self) -> None:
        c = self.content = tk.Frame(self.win, bg=T.PANEL)
        c.grid(row=0, column=1, sticky="nsew")

        # A faixa de atualização vive num espaço fixo no topo (vazio quando não há atualização).
        self.banner_slot = tk.Frame(c, bg=T.PANEL)
        self.banner_slot.pack(fill="x", side="top")
        self.banner = tk.Frame(self.banner_slot, bg=T.BLUE)
        self.banner_lbl = tk.Label(self.banner, text="", bg=T.BLUE, fg="white", font=(T.FONT, 10))
        self.banner_lbl.pack(side="left", padx=16, pady=8)
        self.banner_btn = tk.Button(self.banner, text="Atualizar agora", relief="flat", bd=0,
                                    bg="white", fg=T.BLUE, font=(T.FONT, 9, "bold"), padx=12, pady=3,
                                    cursor="hand2", command=lambda: self.agent.install_update())
        self.banner_btn.pack(side="right", padx=16)

        self.empty = tk.Frame(c, bg=T.PANEL)
        tk.Label(self.empty, text="Suas reuniões aparecem aqui", bg=T.PANEL, fg=T.FG,
                 font=(T.FONT, 16, "bold")).pack(pady=(160, 8))
        tk.Label(self.empty, bg=T.PANEL, fg=T.MUTED, font=(T.FONT, 10), justify="center",
                 text=("Entre numa call no Teams, Zoom, Google Meet ou Zoho Meeting.\n"
                       "O CallNotes avisa no canto da tela — clique em “Iniciar transcrição”.\n"
                       "Ao encerrar, a ata e o e-mail de follow-up ficam prontos nesta janela.")).pack()

        self.detail = tk.Frame(c, bg=T.PANEL)
        head = tk.Frame(self.detail, bg=T.PANEL)
        head.pack(fill="x", padx=28, pady=(22, 6))
        actions = tk.Frame(head, bg=T.PANEL)
        actions.pack(side="right", anchor="n")
        T.button(actions, "Abrir pasta", self._open_folder, small=True).pack(side="left")
        T.button(actions, "Excluir", self._delete, danger=True, small=True).pack(side="left", padx=(8, 0))
        self.title_lbl = tk.Label(head, text="", bg=T.PANEL, fg=T.FG, font=(T.FONT, 17, "bold"),
                                  anchor="w", justify="left", wraplength=640)
        self.title_lbl.pack(fill="x")
        self.meta_lbl = tk.Label(head, text="", bg=T.PANEL, fg=T.MUTED, font=(T.FONT, 9),
                                 anchor="w", justify="left", wraplength=640)
        self.meta_lbl.pack(fill="x", pady=(4, 0))

        self.nb = ttk.Notebook(self.detail, style="CN.TNotebook")
        self.nb.pack(fill="both", expand=True)
        self.tabs: dict[str, tk.Frame] = {}
        for name in TABS:
            frame = tk.Frame(self.nb, bg=T.PANEL)
            self.nb.add(frame, text=name)
            self.tabs[name] = frame
        self.t_resumo = _rich_text(self.tabs["Resumo"])
        self.t_topicos = _rich_text(self.tabs["Tópicos"])
        self.t_transc = _rich_text(self.tabs["Transcrição"])
        self.detail.bind("<Configure>", lambda e: (self.title_lbl.config(wraplength=max(300, e.width - 260)),
                                                   self.meta_lbl.config(wraplength=max(300, e.width - 260))))
        self.empty.pack(fill="both", expand=True)

    def _fill(self, text: tk.Text, render) -> None:
        text.delete("1.0", "end")
        render(text)
        text.yview_moveto(0)

    def _render_resumo(self, t: tk.Text, ata: dict) -> None:
        t.insert("end", "Visão geral\n", "h")
        t.insert("end", (ata.get("visao_geral") or "—") + "\n", "body")
        t.insert("end", "Itens de ação\n", "h")
        for it in ata.get("itens_de_acao") or []:
            t.insert("end", "☐  ", ("item", "cat:Item de ação"))
            t.insert("end", it["descricao"], ("item", "body"))
            t.insert("end", _owner(it) + "\n", ("item", "muted"))
        if not ata.get("itens_de_acao"):
            t.insert("end", "Nenhum item de ação identificado.\n", "muted")
        t.insert("end", "Próximos passos\n", "h")
        for it in ata.get("proximos_passos") or []:
            t.insert("end", "→  ", ("item", "cat:Próximo passo"))
            t.insert("end", it["descricao"], ("item", "body"))
            t.insert("end", _owner(it) + "\n", ("item", "muted"))
        if not ata.get("proximos_passos"):
            t.insert("end", "Nenhum próximo passo identificado.\n", "muted")
        if ata.get("participantes"):
            t.insert("end", "Participantes\n", "h")
            t.insert("end", ", ".join(ata["participantes"]) + "\n", "body")
        if ata.get("assuntos_descartados"):
            t.insert("end", "Conversas paralelas ignoradas pela IA: "
                     + ", ".join(ata["assuntos_descartados"]) + "\n", "small")

    def _render_topicos(self, t: tk.Text, ata: dict) -> None:
        topics = ata.get("topicos") or []
        if not topics:
            t.insert("end", "Nenhum tópico identificado.\n", "muted")
        for i, tp in enumerate(topics, 1):
            t.insert("end", f"{i}. {tp['titulo']}", "h1")
            if tp.get("inicio"):
                t.insert("end", f"   {tp['inicio']}", ("h1", "faint"))
            t.insert("end", "\n")
            if tp.get("resumo"):
                t.insert("end", tp["resumo"] + "\n", "muted")
            for p in tp.get("pontos") or []:
                cat = p.get("categoria", "Visão geral")
                t.insert("end", f"{cat.upper()}  ", ("item", f"cat:{cat}"))
                t.insert("end", p["descricao"], ("item", "body"))
                t.insert("end", _owner(p) + "\n", ("item", "muted"))

    def _render_transcricao(self, t: tk.Text, folder: Path, me: str) -> None:
        rows = library.load_transcript(folder)
        if not rows:
            t.insert("end", "Transcrição não disponível.\n", "muted")
        for ts, speaker, text in rows:
            t.insert("end", f"{ts}  ", "faint")
            t.insert("end", speaker, "me" if speaker == me else "other")
            t.insert("end", f"\n{text}\n\n", "body")

    # ================================================================== ações
    def select(self, folder: Path | str | None, tab: str | None = None) -> None:
        if self.editor is not None:
            self.editor.flush()
            self.editor.destroy()
            self.editor = None
        prev = self.selected
        self.selected = Path(folder) if folder else None
        for key, row in self.rows.items():   # realça sem redesenhar a lista toda
            if Path(key) in (prev, self.selected):
                color = T.SELECTED if Path(key) == self.selected else T.SIDEBAR
                row.config(bg=color)
                for child in row.winfo_children():
                    child.config(bg=color)

        if not self.selected or not (self.selected / "ata.json").exists():
            self.selected = None
            self.detail.pack_forget()
            self.empty.pack(fill="both", expand=True)
            return
        try:
            ata = library.load_ata(self.selected)
        except Exception:
            log.exception("Falha ao abrir %s", self.selected)
            messagebox.showerror("CallNotes", "Não consegui abrir esta reunião.", parent=self.win)
            return
        meeting = next((m for m in self.meetings if Path(m.folder) == self.selected), None)
        meta = ata.get("meta") or {}
        when = meeting.started_at.strftime("%d/%m/%Y %H:%M") if meeting else meta.get("date", "")
        bits = [when, meta.get("platform") or "", f"{meta['duration_min']} min" if meta.get("duration_min") else ""]
        if ata.get("participantes"):
            bits.append(", ".join(ata["participantes"]))
        self.title_lbl.config(text=ata.get("titulo") or self.selected.name)
        self.meta_lbl.config(text="  ·  ".join(b for b in bits if b))

        me = self.agent.cfg["user"]["name"] if hasattr(self.agent, "cfg") else ""
        self._fill(self.t_resumo, lambda t: self._render_resumo(t, ata))
        self._fill(self.t_topicos, lambda t: self._render_topicos(t, ata))
        self._fill(self.t_transc, lambda t: self._render_transcricao(t, self.selected, me))
        self.editor = EmailEditor(self.tabs["E-mail"], self.selected, ata)
        self.editor.pack(fill="both", expand=True)

        self.empty.pack_forget()
        self.detail.pack(fill="both", expand=True)
        if tab in TABS:
            self.nb.select(TABS.index(tab))

    def refresh(self, select: Path | str | None = None, tab: str | None = None) -> None:
        self.meetings = library.list_meetings(self.notes_dir)
        target = Path(select) if select else self.selected
        if target and not any(Path(m.folder) == target for m in self.meetings):
            target = None
        self.selected = target
        self._render_list()
        if select or self.selected is None:
            self.select(target or (self.meetings[0].folder if self.meetings else None), tab)

    def _open_folder(self) -> None:
        if self.selected and hasattr(os, "startfile"):
            os.startfile(self.selected)  # type: ignore[attr-defined]

    def _delete(self) -> None:
        if not self.selected:
            return
        name = self.title_lbl.cget("text")
        if not messagebox.askyesno("Excluir reunião",
                                   f"Mover “{name}” para a Lixeira?\nA ata, a transcrição e o "
                                   "rascunho do e-mail desta reunião serão removidos.",
                                   parent=self.win, icon="warning"):
            return
        folder = self.selected
        if self.editor is not None:
            self.editor.destroy()
            self.editor = None
        self.selected = None
        try:
            library.delete_meeting(folder)
        except Exception:
            log.exception("Falha ao excluir %s", folder)
            messagebox.showerror("CallNotes", "Não consegui excluir esta reunião.", parent=self.win)
        self.refresh()

    # ===================================================== chamadas do agente
    def set_status(self, text: str, kind: str = "idle") -> None:
        color = {"idle": T.GREEN, "recording": T.RED, "processing": T.AMBER}.get(kind, T.MUTED)
        self.status_dot.config(fg=color)
        self.status_lbl.config(text=text)
        rec = kind == "recording"
        if rec != self.recording:
            self.recording = rec
            self._render_record_button()

    def set_live(self, items: list[dict]) -> None:
        if items != self.live:
            self.live = items
            self._render_list()

    def show_update(self, version: str | None) -> None:
        if version:
            self.banner_lbl.config(text=f"Nova versão do CallNotes disponível: {version}")
            self.banner.pack(fill="x")
        else:
            self.banner.pack_forget()

    def show(self, folder: Path | None = None, tab: str | None = None) -> None:
        self.win.deiconify()
        self.win.lift()
        self.win.attributes("-topmost", True)
        self.win.after(400, lambda: self.win.attributes("-topmost", False))
        self.win.focus_force()
        if folder:
            self.refresh(select=folder, tab=tab)

    def hide(self) -> None:
        if self.editor is not None:
            self.editor.flush()
        self.win.withdraw()
