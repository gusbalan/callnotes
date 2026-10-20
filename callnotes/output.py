"""Salva a ata (Markdown + JSON + transcrição + rascunho do e-mail)."""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from pathlib import Path

from .transcriber import Segment, transcript_to_text

log = logging.getLogger(__name__)

CAT_TAG = {
    "Visão geral": "🧭 Visão geral",
    "Item de ação": "✅ Item de ação",
    "Próximo passo": "➡️ Próximo passo",
}


def slugify(text: str, max_len: int = 50) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^\w\s-]", "", text).strip().lower()
    return re.sub(r"[\s_-]+", "-", text)[:max_len].strip("-") or "call"


def _owner(item: dict) -> str:
    bits = []
    if item.get("responsavel"):
        bits.append(f"**{item['responsavel']}**")
    if item.get("prazo"):
        bits.append(f"prazo: {item['prazo']}")
    return f" — {' · '.join(bits)}" if bits else ""


def render_markdown(ata: dict, meta: dict, segments: list[Segment]) -> str:
    L: list[str] = [f"# {ata.get('titulo') or 'Reunião'}", ""]
    info = [f"**Data:** {meta.get('date', '')}",
            f"**Plataforma:** {meta.get('platform', '')}",
            f"**Duração:** {meta.get('duration_min', '?')} min"]
    if ata.get("participantes"):
        info.append(f"**Participantes:** {', '.join(ata['participantes'])}")
    L += [" · ".join(info), ""]

    L += ["## Visão geral", "", ata.get("visao_geral", ""), ""]

    L += ["## Itens de ação", ""]
    for it in ata.get("itens_de_acao") or []:
        L.append(f"- [ ] {it['descricao']}{_owner(it)} _(tópico: {it.get('topico', '-')})_")
    if not ata.get("itens_de_acao"):
        L.append("_Nenhum item de ação identificado._")
    L.append("")

    L += ["## Próximos passos", ""]
    for it in ata.get("proximos_passos") or []:
        L.append(f"- {it['descricao']}{_owner(it)} _(tópico: {it.get('topico', '-')})_")
    if not ata.get("proximos_passos"):
        L.append("_Nenhum próximo passo identificado._")
    L.append("")

    L += ["## Discussão por tópico", ""]
    for i, t in enumerate(ata.get("topicos") or [], 1):
        when = f" `{t['inicio']}`" if t.get("inicio") else ""
        L += [f"### {i}. {t['titulo']}{when}", "", t.get("resumo", ""), ""]
        for p in t.get("pontos") or []:
            tag = CAT_TAG.get(p.get("categoria"), p.get("categoria", ""))
            L.append(f"- **[{tag}]** {p['descricao']}{_owner(p)}")
        L.append("")

    if ata.get("assuntos_descartados"):
        L += ["_Conversas paralelas ignoradas: " + ", ".join(ata["assuntos_descartados"]) + "._", ""]

    L += render_email_section(ata.get("email") or {}).split("\n")

    L += ["## Transcrição completa", "", "<details><summary>Expandir</summary>", "",
          "```text", transcript_to_text(segments), "```", "", "</details>", ""]
    return "\n".join(L)


def meta_to_json(meta: dict) -> dict:
    return {"platform": meta.get("platform", ""), "window_title": meta.get("title", ""),
            "context": meta.get("context", ""), "started_at": meta["started_at"].isoformat(),
            "date": meta.get("date", ""), "duration_min": meta.get("duration_min")}


def save_note(ata: dict, meta: dict, segments: list[Segment], notes_dir: str | Path) -> Path:
    """Cada reunião fica numa pasta própria: ata.json (fonte da verdade, com
    `meta`), ata.md, transcricao.txt e email.txt."""
    stamp = meta["started_at"].strftime("%Y-%m-%d_%H%M")
    base = Path(notes_dir) / f"{stamp}_{slugify(ata.get('titulo') or meta.get('platform', 'call'))}"
    folder, n = base, 2
    while (folder / "ata.json").exists():          # nunca sobrescreve outra reunião
        folder = base.with_name(f"{base.name}-{n}")
        n += 1
    folder.mkdir(parents=True, exist_ok=True)
    ata["meta"] = meta_to_json(meta)
    (folder / "ata.md").write_text(render_markdown(ata, meta, segments), encoding="utf-8")
    (folder / "ata.json").write_text(json.dumps(ata, ensure_ascii=False, indent=2), encoding="utf-8")
    (folder / "transcricao.txt").write_text(transcript_to_text(segments), encoding="utf-8")
    _write_email_txt(folder, ata.get("email") or {})
    log.info("Ata salva em %s", folder)
    return folder


EMAIL_HEADER = "## E-mail de follow-up"


def render_email_section(email: dict) -> str:
    lines = [EMAIL_HEADER, ""]
    if email.get("para"):
        lines += [f"**Para:** {email['para']}  "]
    lines += [f"**Assunto:** {email.get('assunto', '')}", "",
              "```text", email.get("corpo", ""), "```", ""]
    return "\n".join(lines)


def _write_email_txt(folder: Path, email: dict) -> None:
    head = f"Para: {email['para']}\n" if email.get("para") else ""
    (folder / "email.txt").write_text(
        f"{head}Assunto: {email.get('assunto', '')}\n\n{email.get('corpo', '')}", encoding="utf-8")


def update_email(folder: str | Path, para: str, assunto: str, corpo: str) -> None:
    """Grava as edições do rascunho em ata.json, email.txt e na seção do ata.md."""
    folder = Path(folder)
    ata_path = folder / "ata.json"
    ata = json.loads(ata_path.read_text(encoding="utf-8"))
    email = {**(ata.get("email") or {}), "para": para, "assunto": assunto, "corpo": corpo}
    ata["email"] = email
    ata_path.write_text(json.dumps(ata, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_email_txt(folder, email)

    md_path = folder / "ata.md"
    if md_path.exists():
        md = md_path.read_text(encoding="utf-8")
        start = md.find(EMAIL_HEADER)
        end = md.find("\n## Transcrição completa", start)
        if start != -1:
            end = end + 1 if end != -1 else len(md)
            md = md[:start] + render_email_section(email) + "\n" + md[end:]
            md_path.write_text(md, encoding="utf-8")
