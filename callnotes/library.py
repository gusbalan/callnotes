"""Repositório de conversas: cada conversa é uma pasta em notes_dir com ata.json.

Usado pela interface para listar, buscar, abrir, renomear e excluir conversas. Lê também as
atas da v0.3 (sem `status`, com `participantes` e `itens_de_acao`).
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from .transcriber import Segment

log = logging.getLogger(__name__)

MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
         "agosto", "setembro", "outubro", "novembro", "dezembro"]
_TS_LINE = re.compile(r"^\[(\d+:\d{2}:\d{2})\]\s*([^:]+):\s*(.*)$")


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in text if not unicodedata.combining(c))


@dataclass
class Meeting:
    folder: Path
    title: str
    started_at: datetime
    platform: str = ""
    duration_min: int | None = None
    status: str = "pronta"
    stage: str = ""
    search_blob: str = field(default="", repr=False)

    @property
    def key(self) -> str:
        return self.folder.name

    def subtitle(self) -> str:
        bits = [self.started_at.strftime("%H:%M")]
        if self.platform:
            bits.append(self.platform)
        if self.duration_min:
            bits.append(f"{self.duration_min} min")
        return " · ".join(bits)

    def to_dict(self) -> dict:
        return {"id": self.key, "title": self.title, "started_at": self.started_at.isoformat(timespec="seconds"),
                "platform": self.platform, "duration_min": self.duration_min, "status": self.status,
                "stage": self.stage, "group": group_label(self.started_at.date())}


def _started_at(folder: Path, meta: dict) -> datetime:
    try:
        return datetime.fromisoformat(meta["started_at"])
    except (KeyError, TypeError, ValueError):
        pass
    try:
        return datetime.strptime(folder.name[:15], "%Y-%m-%d_%H%M")
    except ValueError:
        return datetime.fromtimestamp(folder.stat().st_mtime)


def load_ata(folder: Path) -> dict:
    return json.loads((Path(folder) / "ata.json").read_text(encoding="utf-8"))


def _meeting_from(folder: Path, ata: dict) -> Meeting:
    meta = ata.get("meta") or {}
    parts = " ".join(f"{p.get('nome', '')} {p.get('empresa') or ''}" for p in ata.get("partes") or [])
    blob = " ".join([ata.get("titulo", ""), ata.get("visao_geral", ""), meta.get("platform", ""),
                     " ".join(ata.get("participantes") or []), parts,
                     " ".join(t.get("titulo", "") for t in ata.get("topicos") or [])])
    return Meeting(folder=folder, title=ata.get("titulo") or folder.name, started_at=_started_at(folder, meta),
                   platform=meta.get("platform", ""), duration_min=meta.get("duration_min"),
                   status=ata.get("status") or "pronta", stage=ata.get("etapa") or "",
                   search_blob=_norm(blob))


def list_meetings(notes_dir: str | Path) -> list[Meeting]:
    out = []
    for f in Path(notes_dir).glob("*/ata.json"):
        try:
            out.append(_meeting_from(f.parent, json.loads(f.read_text(encoding="utf-8"))))
        except Exception:
            log.warning("Ata ilegível em %s", f.parent, exc_info=True)
    return sorted(out, key=lambda m: m.started_at, reverse=True)


def filter_meetings(meetings: list[Meeting], query: str) -> list[Meeting]:
    terms = _norm(query).split()
    if not terms:
        return meetings
    return [m for m in meetings
            if all(t in m.search_blob or t in _norm(m.started_at.strftime("%d/%m/%Y")) for t in terms)]


def group_label(d: date, today: date | None = None) -> str:
    today = today or date.today()
    if d == today:
        return "Hoje"
    if d == today - timedelta(days=1):
        return "Ontem"
    if today - timedelta(days=today.weekday()) <= d < today:
        return "Esta semana"
    if (d.year, d.month) == (today.year, today.month):
        return "Este mês"
    return f"{MESES[d.month - 1].capitalize()} de {d.year}"


def grouped(meetings: list[Meeting], today: date | None = None) -> list[tuple[str, list[Meeting]]]:
    groups: list[tuple[str, list[Meeting]]] = []
    for m in meetings:
        label = group_label(m.started_at.date(), today)
        if groups and groups[-1][0] == label:
            groups[-1][1].append(m)
        else:
            groups.append((label, [m]))
    return groups


def load_segments(folder: Path, me: str = "") -> list[Segment]:
    """segments.json (v0.4) ou transcricao.txt (v0.3: "[hh:mm:ss] Falante: texto")."""
    folder = Path(folder)
    p = folder / "segments.json"
    if p.exists():
        return [Segment.from_dict(d) for d in json.loads(p.read_text(encoding="utf-8"))]
    out: list[Segment] = []
    path = folder / "transcricao.txt"
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _TS_LINE.match(line)
        if m:
            h, mi, s = (int(x) for x in m.group(1).split(":"))
            start = h * 3600 + mi * 60 + s
            speaker = m.group(2).strip()
            channel = "mic" if me and _norm(speaker) == _norm(me) else "system"
            out.append(Segment(start, start + 1, channel, m.group(3)))
        elif line.strip() and out:
            out[-1].text = f"{out[-1].text} {line.strip()}"
    return out


def find(notes_dir: str | Path, conv_id: str) -> Path:
    """Pasta da conversa pelo id (nome da pasta), sem permitir sair de notes_dir."""
    base = Path(notes_dir).resolve()
    folder = (base / conv_id).resolve()
    if folder.parent != base or not (folder / "ata.json").exists():
        raise FileNotFoundError(f"Conversa não encontrada: {conv_id}")
    return folder


def delete_meeting(folder: Path) -> None:
    """Manda a pasta para a Lixeira do Windows (recuperável); fora do Windows apaga."""
    folder = Path(folder)
    try:
        from win32com.shell import shell, shellcon

        flags = shellcon.FOF_ALLOWUNDO | shellcon.FOF_NOCONFIRMATION | shellcon.FOF_SILENT
        result, aborted = shell.SHFileOperation((0, shellcon.FO_DELETE, str(folder), None, flags, None, None))
        if result == 0 and not aborted:
            return
    except ImportError:
        pass
    shutil.rmtree(folder)
