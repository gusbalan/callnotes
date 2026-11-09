"""Análise da conversa com o LLM do QuickML.

Gera, a partir da transcrição completa:
- título e visão geral;
- tópicos (assuntos) com pontos classificados por tipo;
- "Tópicos de relevância": itens de ação, dores, insights, próximos passos,
  decisões, riscos/objeções e perguntas em aberto (derivados dos pontos, por código);
- "Partes envolvidas": quem participou, empresa, papel, lado e o que levou à call;
- quem disse cada fala do canal "Participantes", quando dá para inferir;
- assuntos fora do tema descartados (futebol, clima, vida pessoal...).
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Callable

from .version import APP_VERSION

POINT_TYPES = {
    "acao": "Item de ação",
    "dor": "Dor mencionada",
    "insight": "Insight",
    "proximo_passo": "Próximo passo",
    "decisao": "Decisão",
    "risco": "Risco / objeção",
    "pergunta": "Pergunta em aberto",
    "informacao": "Contexto",
}
RELEVANCE_GROUPS = [  # (chave no JSON, tipo do ponto)
    ("itens_de_acao", "acao"), ("dores", "dor"), ("insights", "insight"),
    ("proximos_passos", "proximo_passo"), ("decisoes", "decisao"),
    ("riscos_objecoes", "risco"), ("perguntas_em_aberto", "pergunta"),
]
SIDES = ("ManageEngine", "Parceiro", "Cliente", "Outro")

FILLER = re.compile(
    r"^(ok|okay|t[aá]|beleza|blz|uhum|aham|hum+|sim|n[aã]o|certo|isso|claro|perfeito|show|"
    r"bom dia|boa tarde|boa noite|tudo bem|tudo certo|tchau|valeu|obrigad[oa]|"
    r"(voc[eê] )?(t[aá] )?me ouvindo|consegue(m)? me ouvir|t[aá] me escutando|"
    r"deixa eu compartilhar( a| minha)*( tela)?|consegue(m)? ver (a )?minha tela|t[aá] travando|caiu|"
    r"(um )?minuto|s[oó] um (minuto|segundo)|pode falar)[\s.!?,]*$", re.I)

CHARS_PER_TOKEN = 3.6
SINGLE_PASS_TOKENS = 45000       # transcrições maiores vão em partes (map-reduce)
PART_TOKENS = 30000


def fmt_ts(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", (text or "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^\w ]+", "", text).strip()


def _clean(v) -> str | None:
    if v is None:
        return None
    v = str(v).strip()
    return None if _norm(v) in ("", "null", "none", "nenhum", "na", "nao informado", "nao mencionado", "desconhecido") else v


def is_filler(text: str) -> bool:
    t = (text or "").strip()
    return not t or (len(t) <= 40 and bool(FILLER.match(t)))


def speaker_label(channel: str, user_label: str) -> str:
    return user_label if channel == "mic" else ("Participantes" if channel == "system" else "Áudio")


def transcript_lines(segments: list[dict], user_label: str) -> list[tuple[int, str]]:
    """(índice do segmento, linha "[hh:mm:ss] Falante: texto") sem falas vazias."""
    out = []
    for i, s in enumerate(segments):
        if is_filler(s.get("text", "")):
            continue
        out.append((i, f"[{fmt_ts(s['start'])}] {speaker_label(s.get('channel', ''), user_label)}: {s['text']}"))
    return out


def split_parts(lines: list[str], max_tokens: int) -> list[str]:
    parts, cur, used = [], [], 0
    for line in lines:
        t = len(line) / CHARS_PER_TOKEN + 1
        if cur and used + t > max_tokens:
            parts.append("\n".join(cur))
            cur, used = [], 0
        cur.append(line)
        used += t
    if cur:
        parts.append("\n".join(cur))
    return parts


# --------------------------------------------------------------- prompts
def system_prompt(user_label: str) -> str:
    return f"""Você é o assistente de reuniões do ManageEngine CallNotes. Analisa transcrições de calls de
pré-vendas e parceria da ManageEngine (soluções de TI e segurança: IAM, PAM, SIEM, UEM, ITSM etc.).

Na transcrição, "{user_label}" é quem gravou a call (usuário do CallNotes, normalmente da ManageEngine)
e "Participantes" são as demais pessoas — pode ser mais de uma; use os nomes citados na conversa.

Regras:
- Responda SOMENTE com JSON válido, sem texto antes ou depois.
- Não invente nada. Campo que ninguém disse = null. Prazos exatamente como ditos ("sexta-feira", "dia 28").
- Filtre como um bom assistente de reuniões: conversa paralela (futebol, clima, trânsito, férias, família,
  piadas, comida, cumprimentos, problemas de áudio/tela) NÃO entra nos tópicos; só liste o assunto em
  "assuntos_descartados".
- Seja específico e conciso: produtos, números, quantidades, versões e nomes citados; cada ponto em uma frase
  de até 25 palavras.
- Escreva em português do Brasil."""


ANALYSIS_SCHEMA_TEXT = """{
  "titulo": "até 8 palavras; inclua cliente/parceiro se conhecido",
  "visao_geral": "3 a 5 frases: objetivo, principais pontos, resultado",
  "topicos": [
    {"titulo": "assunto", "inicio": "hh:mm:ss", "resumo": "1 a 2 frases",
     "pontos": [{"tipo": "acao|dor|insight|proximo_passo|decisao|risco|pergunta|informacao",
                 "descricao": "...", "responsavel": "nome ou null", "prazo": "como dito ou null",
                 "momento": "hh:mm:ss"}]}
  ],
  "partes": [
    {"nome": "nome da pessoa", "empresa": "ou null", "papel": "cargo/função ou null",
     "lado": "ManageEngine|Parceiro|Cliente|Outro", "interesses": ["o que essa pessoa buscou na call"],
     "contribuicoes": ["principais falas/compromissos dela"], "evidencia": "como foi identificada"}
  ],
  "assuntos_descartados": ["conversa paralela ignorada"]
}"""

TYPE_GUIDE = """Tipos de ponto:
- acao: tarefa concreta que alguém vai executar ("te mando o guia até sexta").
- dor: problema, dificuldade ou necessidade do cliente/parceiro ("senhas ficam numa planilha").
- insight: percepção útil para a venda/projeto (motivação, critério de decisão, sinal de compra, concorrente).
- proximo_passo: próxima etapa do processo (reunião, POC, demo, proposta, aprovação).
- decisao: algo decidido/acordado na call.
- risco: objeção, risco, bloqueio ou preocupação.
- pergunta: dúvida que ficou sem resposta.
- informacao: contexto relevante que não se encaixa nos anteriores."""


def analysis_prompt(transcript: str, meta: dict, part: tuple[int, int] | None = None) -> str:
    where = f" (parte {part[0]} de {part[1]})" if part else ""
    return f"""Analise a transcrição{where} e preencha este JSON:
{ANALYSIS_SCHEMA_TEXT}

{TYPE_GUIDE}

Dados da call: plataforma {meta.get('platform') or 'não informada'}; início {meta.get('started_at') or '?'}.

<transcricao>
{transcript}
</transcricao>"""


def merge_prompt(partials: list[dict], meta: dict) -> str:
    import json
    compact = [{"titulo": p.get("titulo"), "visao_geral": p.get("visao_geral"),
                "topicos": [t.get("titulo") for t in p.get("topicos") or []], "partes": p.get("partes")}
               for p in partials]
    return f"""Estas são análises parciais, em ordem, de uma mesma call. Consolide e responda só com JSON:
{{"titulo": "...", "visao_geral": "3 a 5 frases da call inteira",
  "partes": [mesmo formato, uma entrada por pessoa — una duplicadas]}}

Análises parciais:
{json.dumps(compact, ensure_ascii=False)}"""


def speakers_prompt(lines: list[str], people: list[str]) -> str:
    return f"""Pessoas na call (excluindo quem gravou): {', '.join(people)}.
Abaixo, falas do canal "Participantes" numeradas. Para cada fala em que dá para inferir com segurança quem
falou (pela apresentação, por ser chamado pelo nome, pela resposta a uma pergunta direta, pelo contexto),
responda uma linha "N=Nome". Omita as falas incertas. Responda só as linhas, nada mais.

{chr(10).join(lines)}"""


# --------------------------------------------------------------- pós-processamento
def clean_topics(raw) -> list[dict]:
    topics = []
    for t in raw or []:
        if not isinstance(t, dict):
            continue
        pontos = []
        for p in t.get("pontos") or []:
            if not isinstance(p, dict):
                continue
            desc = _clean(p.get("descricao"))
            if not desc:
                continue
            tipo = str(p.get("tipo") or "informacao").strip().lower()
            tipo = tipo if tipo in POINT_TYPES else "informacao"
            pontos.append({"tipo": tipo, "tipo_label": POINT_TYPES[tipo], "descricao": desc,
                           "responsavel": _clean(p.get("responsavel")), "prazo": _clean(p.get("prazo")),
                           "momento": _clean(p.get("momento"))})
        titulo = _clean(t.get("titulo"))
        if titulo and pontos:
            topics.append({"titulo": titulo, "inicio": _clean(t.get("inicio")) or "",
                           "resumo": _clean(t.get("resumo")) or "", "pontos": pontos})
    return topics


def _same(a: str, b: str, ratio: float = 0.8) -> bool:
    na, nb = _norm(a), _norm(b)
    return na == nb or (len(na) > 5 and (na in nb or nb in na)) or SequenceMatcher(None, na, nb).ratio() >= ratio


def merge_topics(topics: list[dict]) -> list[dict]:
    merged: list[dict] = []
    for t in topics:
        if merged and _same(merged[-1]["titulo"], t["titulo"]):
            merged[-1]["pontos"] += t["pontos"]
            if t["resumo"] and t["resumo"] not in merged[-1]["resumo"]:
                merged[-1]["resumo"] = f"{merged[-1]['resumo']} {t['resumo']}".strip()
        else:
            merged.append({**t, "pontos": list(t["pontos"])})
    return merged


def derive_relevance(topics: list[dict]) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {k: [] for k, _ in RELEVANCE_GROUPS}
    by_type = {tipo: key for key, tipo in RELEVANCE_GROUPS}
    for t in topics:
        for p in t["pontos"]:
            key = by_type.get(p["tipo"])
            if not key:
                continue
            if any(_same(p["descricao"], q["descricao"], 0.85) for q in groups[key]):
                continue
            groups[key].append({**p, "topico": t["titulo"]})
    # uma entrega não aparece como item de ação E próximo passo
    groups["proximos_passos"] = [p for p in groups["proximos_passos"]
                                 if not any(_same(p["descricao"], a["descricao"], 0.6) for a in groups["itens_de_acao"])]
    return groups


def clean_parties(raw, user_label: str) -> list[dict]:
    out: list[dict] = []
    for p in raw or []:
        if not isinstance(p, dict):
            continue
        nome = _clean(p.get("nome"))
        if not nome or _norm(nome) in ("participantes", "participante"):
            continue
        lado = _clean(p.get("lado")) or "Outro"
        lado = next((s for s in SIDES if _norm(s) == _norm(lado)), "Outro")
        item = {"nome": nome, "empresa": _clean(p.get("empresa")), "papel": _clean(p.get("papel")),
                "lado": lado, "interesses": [x for x in (p.get("interesses") or []) if _clean(x)][:6],
                "contribuicoes": [x for x in (p.get("contribuicoes") or []) if _clean(x)][:6],
                "evidencia": _clean(p.get("evidencia")), "e_usuario": _same(nome, user_label, 0.9)}
        dup = next((o for o in out if _same(o["nome"], nome, 0.85)), None)
        if dup:
            for k in ("empresa", "papel", "evidencia"):
                dup[k] = dup[k] or item[k]
            dup["interesses"] = (dup["interesses"] + item["interesses"])[:6]
            dup["contribuicoes"] = (dup["contribuicoes"] + item["contribuicoes"])[:6]
        else:
            out.append(item)
    return out


def parse_speaker_lines(text: str, valid: set[int], people: list[str]) -> dict[int, str]:
    out: dict[int, str] = {}
    for line in (text or "").splitlines():
        m = re.match(r"\s*(\d+)\s*[=:]\s*(.+?)\s*$", line)
        if not m:
            continue
        idx, name = int(m.group(1)), m.group(2).strip().strip('"')
        match = next((p for p in people if _same(p, name, 0.85)), None)
        if idx in valid and match:
            out[idx] = match
    return out


def dedupe(items: list[str]) -> list[str]:
    seen, out = set(), []
    for t in items:
        k = _norm(t)
        if k and k not in seen:
            seen.add(k)
            out.append(t)
    return out


# --------------------------------------------------------------- orquestração
def analyze(llm, segments: list[dict], meta: dict, user_label: str,
            progress: Callable[[str], None] = lambda _m: None) -> dict:
    numbered = transcript_lines(segments, user_label)
    lines = [l for _, l in numbered]
    total_tokens = sum(len(l) for l in lines) / CHARS_PER_TOKEN
    sys = system_prompt(user_label)

    if not lines:
        raise ValueError("A transcrição está vazia (nenhuma fala reconhecida).")

    if total_tokens <= SINGLE_PASS_TOKENS:
        progress("Analisando a conversa")
        data = llm.chat_json(sys, analysis_prompt("\n".join(lines), meta))
        partials = [data]
        head = data
    else:
        parts = split_parts(lines, PART_TOKENS)
        partials = []
        for i, part in enumerate(parts, 1):
            progress(f"Analisando a conversa ({i}/{len(parts)})")
            partials.append(llm.chat_json(sys, analysis_prompt(part, meta, (i, len(parts)))))
        progress("Consolidando a análise")
        head = llm.chat_json(sys, merge_prompt(partials, meta))

    topics = merge_topics([t for p in partials for t in clean_topics(p.get("topicos"))])
    parties = clean_parties(head.get("partes") or [x for p in partials for x in p.get("partes") or []], user_label)
    discarded = dedupe([d for p in partials for d in p.get("assuntos_descartados") or [] if _clean(d)])

    # quem disse cada fala do canal "Participantes"
    speaker_map: dict[int, str] = {}
    others = [p["nome"] for p in parties if not p["e_usuario"]]
    sys_lines = [(i, l) for i, l in numbered if segments[i].get("channel") == "system"]
    if len(others) >= 1 and sys_lines:
        progress("Identificando quem falou")
        for start in range(0, len(sys_lines), 250):
            batch = sys_lines[start:start + 250]
            try:
                text = llm.chat(sys.replace("Responda SOMENTE com JSON válido, sem texto antes ou depois.",
                                            "Siga exatamente o formato pedido."),
                                speakers_prompt([f"{i}. {l.split(': ', 1)[-1]}" for i, l in batch], others),
                                temperature=0.0, max_tokens=2000)
                speaker_map.update(parse_speaker_lines(text, {i for i, _ in batch}, others))
            except Exception:  # noqa: BLE001 — atribuição é opcional
                break

    relevance = derive_relevance(topics)
    return {
        "app_version": APP_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "titulo": _clean(head.get("titulo")) or f"Call {meta.get('platform') or ''}".strip(),
        "visao_geral": _clean(head.get("visao_geral")) or " ".join(t["resumo"] for t in topics[:4]),
        "topicos": topics,
        "relevancia": relevance,
        "relevancia_labels": {k: POINT_TYPES[t] for k, t in RELEVANCE_GROUPS},
        "partes": parties,
        "falantes": {str(k): v for k, v in speaker_map.items()},
        "assuntos_descartados": discarded,
        "estatisticas": {"segmentos": len(segments), "falas_analisadas": len(lines),
                         "tokens_estimados": int(total_tokens), "partes_llm": len(partials)},
    }
