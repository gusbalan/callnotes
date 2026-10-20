"""Cores, fontes e componentes visuais compartilhados (tema escuro)."""
from __future__ import annotations

import tkinter as tk

FONT = "Segoe UI"

BG = "#14171f"          # fundo da janela
SIDEBAR = "#1a1e29"
PANEL = "#1f2430"       # área de conteúdo
INPUT = "#272d3b"
HOVER = "#262c3a"
SELECTED = "#2d3550"
BORDER = "#303748"
FG = "#eef1f6"
MUTED = "#9aa3b5"
FAINT = "#6b7385"
BLUE = "#4f8cff"
BLUE_HOVER = "#3d74db"
RED = "#e5484d"
RED_HOVER = "#c93b40"
GREEN = "#3fb27f"
AMBER = "#e0a33a"

CATEGORY_COLORS = {"Visão geral": "#7a8bb3", "Item de ação": GREEN, "Próximo passo": AMBER}


def button(parent: tk.Misc, text: str, command, *, primary: bool = False, danger: bool = False,
           small: bool = False) -> tk.Button:
    if danger:
        bg, hover, fg = RED, RED_HOVER, "white"
    elif primary:
        bg, hover, fg = BLUE, BLUE_HOVER, "white"
    else:
        bg, hover, fg = INPUT, BORDER, FG
    b = tk.Button(parent, text=text, command=command, bg=bg, fg=fg, activebackground=hover,
                  activeforeground=fg, relief="flat", bd=0, cursor="hand2",
                  padx=10 if small else 14, pady=3 if small else 6,
                  font=(FONT, 9 if small else 10, "bold" if (primary or danger) else "normal"))
    b.bind("<Enter>", lambda _e: b.config(bg=hover))
    b.bind("<Leave>", lambda _e: b.config(bg=bg))
    return b
