"""Gera a ata e o e-mail 100% localmente, em etapas que cabem num modelo pequeno:

0. Falas vazias ("ok", "tá me ouvindo?", "deixa eu compartilhar") são removidas
   antes de ir para o modelo.
1. A transcrição é dividida em trechos (~2.500 tokens). Para cada trecho o modelo
   extrai tópicos e pontos categorizados (JSON forçado por gramática) e marca
   cada tópico como "negocio" ou "fora_do_tema" (futebol, clima, vida pessoal,
   piadas, problemas de áudio...). Tópicos fora do tema são descartados.
2. Tópicos vizinhos com o mesmo assunto são unidos; itens de ação e próximos
   passos são derivados dos pontos (consistência garantida por código).
3. O modelo escreve título + visão geral a partir dos tópicos.
4. O modelo escreve o e-mail de follow-up em texto livre.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from difflib import SequenceMatcher
from typing import Callable

from . import prompts

log = logging.getLogger(__name__)

CATEGORIAS = ["Visão geral", "Item de ação", "Próximo passo"]
# Códigos ASCII que o modelo escreve (mais confiável na gramática) -> rótulo exibido
CATEGORY_CODES = {"visao_geral": "Visão geral", "item_de_acao": "Item de ação",
                  "proximo_passo": "Próximo passo"}
_NSTR = {"type": ["string", "null"]}

CHUNK_SCHEMA = {
    "type": "object",
    "properties": {
        "topicos": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "titulo": {"type": "string"},
                    "tipo": {"type": "string", "enum": ["negocio", "fora_do_tema"]},
                    "inicio": {"type": "string"},
                    "resumo": {"type": "string"},
                    "pontos": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "descricao": {"type": "string"},
                                "categoria": {"type": "string", "enum": list(CATEGORY_CODES)},
                                "responsavel": _NSTR,
                                "prazo": _NSTR,
                            },
                            "required": ["descricao", "categoria", "responsavel", "prazo"],
                        },
                    },
                },
                "required": ["titulo", "tipo", "inicio", "resumo", "pontos"],
            },
        },
        "participantes": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["topicos", "participantes"],
}

OVERVIEW_SCHEMA = {
    "type": "object",
    "properties": {"titulo": {"type": "string"}, "visao_geral": {"type": "string"}},
    "required": ["titulo", "visao_geral"],
}


# --------------------------------------------------------------- utilidades
def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", (text or "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^\w ]+", "", text).strip()


def _clean_str(v) -> str | None:
    if v is None:
        return None
    v = str(v).strip()
    return None if _norm(v) in ("", "null", "none", "nenhum", "na", "nao informado", "nao mencionado") else v


FILLER = re.compile(
    r"^(ok|okay|t[aá]|beleza|blz|uhum|aham|hum+|sim|n[aã]o|certo|isso|claro|perfeito|show|"
    r"bom dia|boa tarde|boa noite|tudo bem|tudo certo|tchau|valeu|obrigad[oa]|"
    r"(voc[eê] )?(t[aá] )?me ouvindo|consegue(m)? me ouvir|t[aá] me escutando|"
    r"deixa eu compartilhar( a| minha)*( tela)?|consegue(m)? ver (a )?minha tela|t[aá] travando|caiu|"
    r"(um )?minuto|s[oó] um (minuto|segundo)|pode falar)[\s.!?,]*$", re.I)
_LINE = re.compile(r"^\[[\d:]+\]\s*[^:]+:\s*(.*)$")


def is_filler(line: str) -> bool:
    """Fala curta sem conteúdo (cumprimento, confirmação, problema de áudio)."""
    m = _LINE.match(line)
    text = (m.group(1) if m else line).strip()
    return not text or (len(text) <= 40 and bool(FILLER.match(text)))


def chunk_lines(lines: list[str], budget: int, count: Callable[[str], int]) -> list[str]:
    chunks: list[str] = []
    cur: list[str] = []
    used = 0
    for line in lines:
        t = count(line) + 1
        if cur and used + t > budget:
            chunks.append("\n".join(cur))
            cur, used = [], 0
        cur.append(line)
        used += t
    if cur:
        chunks.append("\n".join(cur))
    return chunks


def clean_topics(raw: list[dict] | None, discarded: list[str] | None = None) -> list[dict]:
    out = []
    for t in raw or []:
        if t.get("tipo") == "fora_do_tema":
            if discarded is not None and _clean_str(t.get("titulo")):
                discarded.append(t["titulo"].strip())
            continue
        pontos = []
        for p in t.get("pontos") or []:
            desc = _clean_str(p.get("descricao"))
            if not desc:
                continue
            raw_cat = p.get("categoria")
            cat = CATEGORY_CODES.get(raw_cat) or (raw_cat if raw_cat in CATEGORIAS else "Visão geral")
            pontos.append({"descricao": desc, "categoria": cat,
                           "responsavel": _clean_str(p.get("responsavel")),
                           "prazo": _clean_str(p.get("prazo"))})
        titulo = _clean_str(t.get("titulo"))
        if titulo and pontos:
            out.append({"titulo": titulo, "inicio": _clean_str(t.get("inicio")) or "",
                        "resumo": _clean_str(t.get("resumo")) or "", "pontos": pontos})
    return out


def _same_subject(a: str, b: str) -> bool:
    na, nb = _norm(a), _norm(b)
    return na == nb or (len(na) > 5 and (na in nb or nb in na)) or SequenceMatcher(None, na, nb).ratio() >= 0.8


def merge_topics(topics: list[dict]) -> list[dict]:
    """Une tópicos consecutivos sobre o mesmo assunto (ex.: cortados entre trechos)."""
    merged: list[dict] = []
    for t in topics:
        if merged and _same_subject(merged[-1]["titulo"], t["titulo"]):
            last = merged[-1]
            last["pontos"] += t["pontos"]
            if t["resumo"] and t["resumo"] not in last["resumo"]:
                last["resumo"] = f"{last['resumo']} {t['resumo']}".strip()
        else:
            merged.append({**t, "pontos": list(t["pontos"])})
    return merged


def derive_items(topics: list[dict]) -> tuple[list[dict], list[dict]]:
    acoes, passos = [], []
    for t in topics:
        for p in t["pontos"]:
            item = {"descricao": p["descricao"], "responsavel": p["responsavel"],
                    "prazo": p["prazo"], "topico": t["titulo"]}
            if p["categoria"] == "Item de ação":
                acoes.append(item)
            elif p["categoria"] == "Próximo passo":
                passos.append(item)
    # uma entrega não aparece duas vezes (como item de ação e como próximo passo)
    passos = [p for p in passos if not any(_similar(p["descricao"], a["descricao"]) for a in acoes)]
    return acoes, passos


def _similar(a: str, b: str) -> bool:
    return SequenceMatcher(None, _norm(a), _norm(b)).ratio() >= 0.6


def dedupe_people(names: list[str], me: str) -> list[str]:
    seen, out = set(), []
    for n in [me, *names]:
        n = (n or "").strip()
        key = _norm(n)
        if n and key not in seen and key != "participantes":
            seen.add(key)
            out.append(n)
    return out


def topics_to_text(topics: list[dict]) -> str:
    lines = []
    for i, t in enumerate(topics, 1):
        lines.append(f"{i}. {t['titulo']}: {t['resumo']}")
        for p in t["pontos"]:
            lines.append(f"   - [{p['categoria']}] {p['descricao']}")
    return "\n".join(lines)


def parse_email(text: str, fallback_subject: str, signoff: str) -> dict:
    text = re.sub(r"```\w*", "", text or "").replace("**", "").strip()
    subject = fallback_subject
    m = re.search(r"^\s*assunto\s*:\s*(.+)$", text, re.I | re.M)
    if m:
        subject = m.group(1).strip()
        text = text[m.end():].strip()
    first_signoff_line = signoff.strip().splitlines()[0] if signoff.strip() else ""
    if first_signoff_line and first_signoff_line not in text[-200:]:
        text = f"{text}\n\n{signoff.strip()}"
    return {"assunto": subject, "corpo": text}


# ------------------------------------------------------------------ resumo
class LocalSummarizer:
    def __init__(self, cfg: dict, llm, progress: Callable[[str], None] | None = None):
        self.cfg = cfg
        self.llm = llm
        self.progress = progress or (lambda _msg: None)

    def _json(self, system: str, user: str, schema: dict, max_tokens: int) -> dict | None:
        for temp in (None, 0.5):
            try:
                return self.llm.chat(system, user, schema=schema, max_tokens=max_tokens, temperature=temp)
            except ValueError:  # JSON cortado/inválido -> tenta de novo
                log.warning("Saída JSON inválida; tentando novamente", exc_info=True)
        return None

    def summarize(self, transcript: str, meta: dict) -> dict:
        me = self.cfg["user"]["name"]
        lines = [line for line in transcript.splitlines() if line.strip() and not is_filler(line)]
        chunks = chunk_lines(lines, int(self.cfg["llm"]["chunk_tokens"]), self.llm.count_tokens)

        topics: list[dict] = []
        people: list[str] = []
        discarded: list[str] = []
        for i, chunk in enumerate(chunks, 1):
            self.progress(f"Analisando a conversa ({i}/{len(chunks)})")
            data = self._json(prompts.chunk_system(self.cfg),
                              prompts.chunk_user(chunk, i, len(chunks), meta), CHUNK_SCHEMA, 1800)
            if not data:
                log.error("Trecho %d não pôde ser analisado", i)
                continue
            topics += clean_topics(data.get("topicos"), discarded)
            people += data.get("participantes") or []
        topics = merge_topics(topics)
        acoes, passos = derive_items(topics)
        topics_text = topics_to_text(topics)

        self.progress("Montando a visão geral")
        ov = self._json(prompts.OVERVIEW_SYSTEM, prompts.overview_user(topics_text, meta),
                        OVERVIEW_SCHEMA, 450) or {}
        titulo = _clean_str(ov.get("titulo")) or f"Call {meta.get('platform', '')} — {meta.get('date', '')}"
        visao = _clean_str(ov.get("visao_geral")) or " ".join(t["resumo"] for t in topics[:4])

        self.progress("Escrevendo o e-mail")
        raw_email = self.llm.chat(prompts.email_system(self.cfg),
                                  prompts.email_user(meta, titulo, visao, topics_text, acoes, passos),
                                  max_tokens=700, temperature=0.3)
        email = parse_email(raw_email, f"Resumo da nossa conversa — {titulo}",
                            self.cfg["user"]["email_signoff"])

        return {"titulo": titulo, "participantes": dedupe_people(people, me),
                "visao_geral": visao, "topicos": topics, "itens_de_acao": acoes,
                "proximos_passos": passos, "email": email,
                "assuntos_descartados": _dedupe_titles(discarded)}


def _dedupe_titles(titles: list[str]) -> list[str]:
    seen, out = set(), []
    for t in titles:
        k = _norm(t)
        if k and k not in seen:
            seen.add(k)
            out.append(t)
    return out
