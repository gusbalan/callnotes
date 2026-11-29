"""Grava cada conversa numa pasta própria em Documentos\\CallNotes:

    ata.json         fonte da verdade: meta, status, análise, e-mail, notas
    segments.json    transcrição estruturada (início, fim, canal, texto)
    transcricao.txt  transcrição legível
    ata.md           ata em Markdown (para abrir fora do app)
    email.txt        rascunho do e-mail (nunca é enviado)
    notas.md         anotações livres feitas durante a call

A pasta é criada quando a gravação começa (status "gravando"), assim a transcrição ao vivo
e as notas ficam salvas mesmo que o app feche no meio da call.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import unicodedata
from datetime import datetime
from pathlib import Path

from .transcriber import Segment, fmt_ts, transcript_to_text

log = logging.getLogger(__name__)
_LOCK = threading.RLock()

REL_SECTIONS = [("itens_de_acao", "Itens de ação"), ("dores", "Dores mencionadas"), ("insights", "Insights"),
                ("proximos_passos", "Próximos passos"), ("decisoes", "Decisões"),
                ("riscos_objecoes", "Riscos e objeções"), ("perguntas_em_aberto", "Perguntas em aberto")]


def slugify(text: str, max_len: int = 50) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^\w\s-]", "", text).strip().lower()
    return re.sub(r"[\s_-]+", "-", text)[:max_len].strip("-") or "call"


def _write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def write_json(path: Path, data) -> None:
    _write(path, json.dumps(data, ensure_ascii=False, indent=2, default=str))


def read_ata(folder: Path) -> dict:
    return json.loads((Path(folder) / "ata.json").read_text(encoding="utf-8"))


def _owner(item: dict) -> str:
    bits = []
    if item.get("responsavel"):
        bits.append(f"**{item['responsavel']}**")
    if item.get("prazo"):
        bits.append(f"prazo: {item['prazo']}")
    return f" — {' · '.join(bits)}" if bits else ""


# --------------------------------------------------------------- ciclo da conversa
def build_meta(platform: str, title: str, started_at: datetime, duration_s: float = 0) -> dict:
    return {"platform": platform, "window_title": title, "started_at": started_at.isoformat(timespec="seconds"),
            "date": started_at.strftime("%d/%m/%Y %H:%M"), "duration_min": max(0, round(duration_s / 60)),
            "duration_s": round(duration_s)}


def new_conversation(notes_dir: str | Path, meta: dict) -> Path:
    started = datetime.fromisoformat(meta["started_at"])
    base = Path(notes_dir) / f"{started:%Y-%m-%d_%H%M}_{slugify(meta.get('platform') or 'call')}"
    with _LOCK:
        folder, n = base, 2
        while folder.exists():                        # nunca sobrescreve outra conversa
            folder = base.with_name(f"{base.name}-{n}")
            n += 1
        folder.mkdir(parents=True)
        write_json(folder / "ata.json", {"titulo": f"Call {meta.get('platform') or ''} — {started:%H:%M}".strip(),
                                         "status": "gravando", "etapa": "Gravando", "meta": meta})
        write_json(folder / "segments.json", [])
    return folder


def update_ata(folder: Path, **fields) -> dict:
    with _LOCK:
        ata = read_ata(folder)
        meta = fields.pop("meta", None)
        if meta:
            ata["meta"] = {**(ata.get("meta") or {}), **meta}
        ata.update(fields)
        write_json(Path(folder) / "ata.json", ata)
        return ata


def save_segments(folder: Path, segments: list[Segment], me: str = "Você") -> None:
    with _LOCK:
        write_json(Path(folder) / "segments.json", [s.to_dict() for s in segments])
        _write(Path(folder) / "transcricao.txt", transcript_to_text(segments, me))


def load_segments(folder: Path) -> list[Segment]:
    path = Path(folder) / "segments.json"
    if path.exists():
        return [Segment.from_dict(d) for d in json.loads(path.read_text(encoding="utf-8"))]
    return []


def save_notes(folder: Path, text: str) -> None:
    with _LOCK:
        _write(Path(folder) / "notas.md", text or "")


def load_notes(folder: Path) -> str:
    p = Path(folder) / "notas.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def save_analysis(folder: Path, result: dict, segments: list[Segment], me: str) -> dict:
    """Grava o resultado da análise mantendo meta, notas e status."""
    with _LOCK:
        ata = read_ata(folder)
        keep = {k: ata[k] for k in ("meta", "titulo_editado") if k in ata}
        if ata.get("titulo_editado"):
            result = {**result, "titulo": ata["titulo"]}
        ata = {**result, **keep, "status": "pronta", "etapa": "Pronta", "erro": None}
        ata.setdefault("email", {}).setdefault("para", "")
        write_json(Path(folder) / "ata.json", ata)
        names = {int(k): v for k, v in (ata.get("falantes") or {}).items()}
        _write(Path(folder) / "transcricao.txt", transcript_to_text(segments, me, names))
        _write(Path(folder) / "ata.md", render_markdown(ata, segments, me))
        _write_email_txt(Path(folder), ata["email"])
        return ata


# --------------------------------------------------------------- Markdown
def render_markdown(ata: dict, segments: list[Segment], me: str = "Você") -> str:
    meta = ata.get("meta") or {}
    L: list[str] = [f"# {ata.get('titulo') or 'Conversa'}", ""]
    info = [f"**Data:** {meta.get('date', '')}", f"**Plataforma:** {meta.get('platform', '')}",
            f"**Duração:** {meta.get('duration_min', '?')} min"]
    if ata.get("participantes"):
        info.append(f"**Participantes:** {', '.join(ata['participantes'])}")
    L += [" · ".join(info), "", "## Visão geral", "", ata.get("visao_geral", ""), ""]

    rel = ata.get("relevancia") or {}
    for key, label in REL_SECTIONS:
        items = rel.get(key) or []
        if not items:
            continue
        L += [f"## {label}", ""]
        box = "- [ ] " if key == "itens_de_acao" else "- "
        L += [f"{box}{it['descricao']}{_owner(it)}" for it in items]
        L.append("")

    if ata.get("partes"):
        L += ["## Partes envolvidas", ""]
        for p in ata["partes"]:
            role = ", ".join(x for x in (p.get("papel"), p.get("empresa")) if x)
            L.append(f"- **{p['nome']}** ({p.get('lado', 'Outro')}){f' — {role}' if role else ''}")
        L.append("")

    L += ["## Assuntos da conversa", ""]
    for i, t in enumerate(ata.get("topicos") or [], 1):
        when = f" `{t['inicio']}`" if t.get("inicio") else ""
        L += [f"### {i}. {t['titulo']}{when}", "", t.get("resumo", ""), ""]
        for p in t.get("pontos") or []:
            L.append(f"- **[{p.get('tipo_label') or p.get('tipo', '')}]** {p['descricao']}{_owner(p)}")
        L.append("")
    if ata.get("assuntos_descartados"):
        L += ["_Conversas paralelas ignoradas: " + "; ".join(ata["assuntos_descartados"]) + "._", ""]

    L += render_email_section(ata.get("email") or {}).split("\n")
    names = {int(k): v for k, v in (ata.get("falantes") or {}).items()}
    L += ["## Transcrição completa", "", "<details><summary>Expandir</summary>", "", "```text",
          transcript_to_text(segments, me, names), "```", "", "</details>", ""]
    return "\n".join(L)


EMAIL_HEADER = "## E-mail de follow-up"


def render_email_section(email: dict) -> str:
    lines = [EMAIL_HEADER, ""]
    if email.get("para"):
        lines += [f"**Para:** {email['para']}  "]
    lines += [f"**Assunto:** {email.get('assunto', '')}", "", "```text", email.get("corpo", ""), "```", ""]
    return "\n".join(lines)


def _write_email_txt(folder: Path, email: dict) -> None:
    head = f"Para: {email['para']}\n" if email.get("para") else ""
    _write(folder / "email.txt", f"{head}Assunto: {email.get('assunto', '')}\n\n{email.get('corpo', '')}")


def update_email(folder: str | Path, para: str, assunto: str, corpo: str) -> None:
    """Grava as edições do rascunho em ata.json, email.txt e na seção do ata.md."""
    folder = Path(folder)
    with _LOCK:
        ata = read_ata(folder)
        email = {**(ata.get("email") or {}), "para": para, "assunto": assunto, "corpo": corpo}
        ata["email"] = email
        write_json(folder / "ata.json", ata)
        _write_email_txt(folder, email)
        md_path = folder / "ata.md"
        if md_path.exists():
            md = md_path.read_text(encoding="utf-8")
            start = md.find(EMAIL_HEADER)
            end = md.find("\n## Transcrição completa", start)
            if start != -1:
                end = end + 1 if end != -1 else len(md)
                md = md[:start] + render_email_section(email) + "\n" + md[end:]
                _write(md_path, md)


def transcript_text_ts(segments: list[Segment]) -> str:
    return "\n".join(f"[{fmt_ts(s.start)}] {s.text}" for s in segments)
