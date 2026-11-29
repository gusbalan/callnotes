"""Análise da conversa com o modelo local (adaptada do worker da versão Catalyst).

Gera, a partir da transcrição:
- título e visão geral;
- tópicos (assuntos) com pontos classificados por tipo;
- "Tópicos de relevância": itens de ação, dores, insights, próximos passos, decisões,
  riscos/objeções e perguntas em aberto (derivados dos pontos, por código);
- "Partes envolvidas": quem participou, empresa, papel, lado e o que buscou na call;
- quem disse cada fala do canal "Participantes", quando dá para inferir;
- o e-mail de follow-up (texto livre, tom informal-corporativo);
- assuntos fora do tema descartados (futebol, clima, vida pessoal, áudio...).

Diferenças para o Catalyst: sem o limite de 60 s do LLM na nuvem, os trechos são maiores
(~2.500 tokens); a saída JSON é forçada por schema; as anotações do usuário durante a call
entram como ênfase.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Callable

from . import __version__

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
OTHERS_LABEL = "Participantes"

FILLER = re.compile(
    r"^(ok|okay|t[aá]|beleza|blz|uhum|aham|hum+|sim|n[aã]o|certo|isso|claro|perfeito|show|"
    r"bom dia|boa tarde|boa noite|tudo bem|tudo certo|tchau|valeu|obrigad[oa]|"
    r"(voc[eê] )?(t[aá] )?me ouvindo|consegue(m)? me ouvir|t[aá] me escutando|"
    r"deixa eu compartilhar( a| minha)*( tela)?|consegue(m)? ver (a )?minha tela|t[aá] travando|caiu|"
    r"(um )?minuto|s[oó] um (minuto|segundo)|pode falar)[\s.!?,]*$", re.I)

CHARS_PER_TOKEN = 3.6
MIN_PART_TOKENS = 300
OWNED_TYPES = {"acao", "proximo_passo"}          # só estes têm responsável e prazo
_TS_TAIL = re.compile(r"\s*[\(\[]?\b\d{1,2}:\d{2}(?::\d{2})?\b[\)\]]?\s*$")
_NOT_A_SUBJECT = {"fora do tema", "fora_do_tema", "negocio", "nenhum", "nenhuma"}

# ------------------------------------------------------------------ schemas
_NSTR = {"type": ["string", "null"]}
POINT_SCHEMA = {
    "type": "object",
    "properties": {
        "tipo": {"type": "string", "enum": list(POINT_TYPES)},
        "descricao": {"type": "string"},
        "responsavel": _NSTR, "prazo": _NSTR, "momento": _NSTR,
    },
    "required": ["tipo", "descricao", "responsavel", "prazo", "momento"],
}
TOPICS_SCHEMA = {
    "type": "object",
    "properties": {
        "topicos": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "titulo": {"type": "string"},
                "relevancia": {"type": "string", "enum": ["negocio", "fora_do_tema"]},
                "inicio": {"type": "string"},
                "resumo": {"type": "string"},
                "pontos": {"type": "array", "items": POINT_SCHEMA},
            },
            "required": ["titulo", "relevancia", "inicio", "resumo", "pontos"],
        }},
        "assuntos_descartados": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["topicos", "assuntos_descartados"],
}
PARTY_SCHEMA = {
    "type": "object",
    "properties": {
        "nome": {"type": "string"}, "empresa": _NSTR, "papel": _NSTR,
        "lado": {"type": "string", "enum": list(SIDES)},
        "interesses": {"type": "array", "items": {"type": "string"}},
        "contribuicoes": {"type": "array", "items": {"type": "string"}},
        "evidencia": _NSTR,
    },
    "required": ["nome", "empresa", "papel", "lado", "interesses", "contribuicoes", "evidencia"],
}
HEAD_SCHEMA = {
    "type": "object",
    "properties": {"titulo": {"type": "string"}, "visao_geral": {"type": "string"},
                   "partes": {"type": "array", "items": PARTY_SCHEMA}},
    "required": ["titulo", "visao_geral", "partes"],
}


# ------------------------------------------------------------------ utilidades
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
    return None if _norm(v) in ("", "null", "none", "nenhum", "na", "nao informado", "nao mencionado",
                                "desconhecido") else v


def is_filler(text: str) -> bool:
    t = (text or "").strip()
    return not t or (len(t) <= 40 and bool(FILLER.match(t)))


def speaker_label(channel: str, user_label: str) -> str:
    return user_label if channel == "mic" else (OTHERS_LABEL if channel == "system" else "Áudio")


def transcript_lines(segments: list[dict], user_label: str) -> list[tuple[int, str]]:
    """(índice do segmento, linha "[hh:mm:ss] Falante: texto") sem falas vazias."""
    out = []
    for i, s in enumerate(segments):
        if is_filler(s.get("text", "")):
            continue
        out.append((i, f"[{fmt_ts(s['start'])}] {speaker_label(s.get('channel', ''), user_label)}: {s['text']}"))
    return out


def split_parts(lines: list[str], max_tokens: int, count: Callable[[str], int] | None = None) -> list[str]:
    count = count or (lambda s: len(s) / CHARS_PER_TOKEN)
    parts, cur, used = [], [], 0.0
    for line in lines:
        t = count(line) + 1
        if cur and used + t > max_tokens:
            parts.append("\n".join(cur))
            cur, used = [], 0.0
        cur.append(line)
        used += t
    if cur:
        parts.append("\n".join(cur))
    return parts


# ------------------------------------------------------------------ prompts
def system_prompt(cfg: dict) -> str:
    u = cfg["user"]
    vocab = ", ".join(cfg.get("vocabulary") or [])
    return f"""Você é o assistente de reuniões do ManageEngine CallNotes. Analisa transcrições de calls de
pré-vendas e parceria da ManageEngine (soluções de TI e segurança: IAM, PAM, SIEM, UEM, ITSM etc.).

Na transcrição, "{u['name']}" é quem gravou a call ({u['role']} na {u['company']}) e "{OTHERS_LABEL}"
são as demais pessoas — pode ser mais de uma; use os nomes citados na conversa.
Produtos e termos que podem aparecer (a transcrição automática às vezes erra a grafia): {vocab}.
Lados das pessoas: "ManageEngine" = quem trabalha na ManageEngine/Zoho; "Parceiro" = revenda ou integrador
que leva a solução ao cliente (normalmente quem participa da call junto com a ManageEngine); "Cliente" = a
empresa usuária final que vai comprar/usar; "Outro" = qualquer outro caso.

Regras:
- Não invente nada. Campo que ninguém disse = null. Prazos exatamente como ditos ("sexta-feira", "dia 28"),
  sem acrescentar mês ou ano.
- Filtre como um bom assistente de reuniões: conversa paralela (futebol, clima, trânsito, férias, família,
  piadas, comida, cumprimentos, problemas de áudio/tela) NÃO entra nos pontos; marque o tópico como
  "fora_do_tema" ou só liste o assunto em "assuntos_descartados".
- Seja específico e conciso: produtos, números, quantidades, versões e nomes citados; cada ponto em uma frase
  de até 25 palavras.
- Escreva em português do Brasil."""


TYPE_GUIDE = """Tipos de ponto:
- acao: tarefa concreta que alguém vai executar ("te mando o guia até sexta").
- dor: problema, dificuldade ou necessidade do cliente/parceiro ("senhas ficam numa planilha").
- insight: percepção útil para a venda/projeto (motivação, critério de decisão, sinal de compra, concorrente).
- proximo_passo: próxima etapa do processo (reunião, POC, demo, proposta, aprovação).
- decisao: algo decidido/acordado na call.
- risco: objeção, risco, bloqueio ou preocupação.
- pergunta: dúvida que ficou sem resposta.
- informacao: contexto relevante que não se encaixa nos anteriores.
Uma mesma entrega é acao OU proximo_passo, nunca os dois."""


def _notes_block(notes: str) -> str:
    notes = (notes or "").strip()
    if not notes:
        return ""
    return ("\nAnotações que o usuário fez durante a call (são os pontos que ele considera mais importantes; "
            f"dê prioridade a eles se aparecerem neste trecho):\n<anotacoes>\n{notes[:3000]}\n</anotacoes>\n")


def topics_prompt(transcript: str, meta: dict, part: tuple[int, int] | None = None, notes: str = "") -> str:
    where = f" (trecho {part[0]} de {part[1]} da call)" if part and part[1] > 1 else ""
    return f"""Extraia os tópicos da transcrição{where}: no máximo 5 tópicos e 15 pontos no total.
Para cada tópico: título curto, relevância (negocio ou fora_do_tema), horário de início (hh:mm:ss da primeira
fala do assunto), resumo de 1 frase e os pontos discutidos. Em "momento" use o hh:mm:ss da fala do ponto.
Tópicos fora_do_tema: título curto, resumo vazio e nenhum ponto.

{TYPE_GUIDE}
{_notes_block(notes)}
Plataforma: {meta.get('platform') or 'não informada'}.

<transcricao>
{transcript}
</transcricao>"""


def head_prompt(topics: list[dict], intro: str, meta: dict, notes: str = "") -> str:
    compact = [{"titulo": t["titulo"], "resumo": t["resumo"],
                "pontos": [f"{p['tipo']}: {p['descricao']}" + (f" ({p['responsavel']})" if p.get("responsavel") else "")
                           for p in t["pontos"][:8]]} for t in topics]
    return f"""Com base nos tópicos já extraídos de uma call e no início da conversa (onde as pessoas se
apresentam), escreva:
- titulo: até 8 palavras; inclua cliente/parceiro se conhecido;
- visao_geral: 3 a 5 frases com objetivo, principais pontos e resultado da call. Datas e prazos exatamente
  como foram ditos ("segunda-feira, dia 3"): nunca acrescente mês ou ano que ninguém falou;
- partes: as pessoas citadas pelo nome ou que se apresentaram, inclusive quem gravou se o nome aparecer.
  Para cada uma: empresa, papel, lado (ManageEngine, Parceiro, Cliente ou Outro), até 3 interesses (o que
  buscou na call), até 3 contribuições (compromissos ou falas principais) e a evidência (como foi identificada).
{_notes_block(notes)}
Plataforma: {meta.get('platform') or 'não informada'}.

Tópicos:
{json.dumps(compact, ensure_ascii=False)}

<inicio_da_conversa>
{intro}
</inicio_da_conversa>"""


def speakers_prompt(lines: list[str], people: list[str]) -> str:
    return f"""Pessoas na call (excluindo quem gravou): {', '.join(people)}.
Abaixo, falas do canal "{OTHERS_LABEL}" numeradas. Para cada fala em que dá para inferir com segurança quem
falou (pela apresentação, por ser chamado pelo nome, pela resposta a uma pergunta direta, pelo contexto),
responda uma linha "N=Nome". Omita as falas incertas. Responda só as linhas, nada mais.

{chr(10).join(lines)}"""


def email_system(cfg: dict) -> str:
    u = cfg["user"]
    return f"""Você escreve, em nome de {u['name']} ({u['role']} na {u['company']}), o e-mail de
follow-up depois de uma call com parceiro ou cliente.

Tom: informal mas corporativo — próximo, cordial e profissional, como alguém de pré-vendas
escreve para um parceiro com quem tem boa relação. Evite "Prezados", "Segue abaixo",
"Conforme alinhado em reunião".

Estrutura: agradecimento rápido; recapitulação fluida do que foi discutido (parágrafos curtos);
o que ficou combinado — quem faz o quê e quando (aqui pode usar uma lista curta com hífens);
fechamento convidando a complementar algo que ficou de fora.
Trate a pessoa pelo primeiro nome se souber; senão use "Oi, pessoal".
Fale só dos assuntos de negócio listados; nada de conversas paralelas. Não invente prazos: datas
exatamente como estão na lista ("dia 3", "quinta-feira que vem"), sem acrescentar mês ou ano.
Escreva em primeira pessoa, como {u['name']} ("eu te envio", "vou preparar"); nunca se refira a
{u['name']} na terceira pessoa. Ao listar o que os outros vão fazer, use o nome deles.
No máximo 220 palavras no corpo. Português correto e natural.

Formato da resposta, em texto puro, sem markdown:
Assunto: <assunto curto>

<corpo do e-mail>

Termine o corpo exatamente com:
{u['email_signoff']}"""


def email_user(meta: dict, result: dict) -> str:
    rel = result["relevancia"]

    def lst(items):
        if not items:
            return "- (nenhum)"
        out = []
        for it in items:
            extra = ", ".join(x for x in (it.get("responsavel"), it.get("prazo")) if x)
            out.append(f"- {it['descricao']}{f' ({extra})' if extra else ''}")
        return "\n".join(out)

    people = [f"{p['nome']} ({p['lado']}{', ' + p['empresa'] if p.get('empresa') else ''})"
              for p in result["partes"] if not p.get("e_usuario")]
    topics = "\n".join(f"- {t['titulo']}: {t['resumo']}" for t in result["topicos"])
    return f"""Call: {result['titulo']}
Plataforma: {meta.get('platform') or 'não informada'}
Pessoas: {', '.join(people) or 'não identificadas'}
Visão geral: {result['visao_geral']}

Assuntos:
{topics or '- (nenhum)'}

Itens de ação:
{lst(rel['itens_de_acao'])}

Próximos passos:
{lst(rel['proximos_passos'])}

Decisões:
{lst(rel['decisoes'])}

Perguntas em aberto:
{lst(rel['perguntas_em_aberto'])}"""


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


# ------------------------------------------------------------------ pós-processamento
def clean_topics(raw, discarded: list[str] | None = None) -> list[dict]:
    topics = []
    for t in raw or []:
        if not isinstance(t, dict):
            continue
        if t.get("relevancia") == "fora_do_tema":
            if discarded is not None and _clean(t.get("titulo")):
                discarded.append(str(t["titulo"]).strip())
            continue
        pontos = []
        for p in t.get("pontos") or []:
            if not isinstance(p, dict):
                continue
            desc = _clean(_TS_TAIL.sub("", str(p.get("descricao") or "")))
            if not desc:
                continue
            tipo = str(p.get("tipo") or "informacao").strip().lower()
            tipo = tipo if tipo in POINT_TYPES else "informacao"
            owned = tipo in OWNED_TYPES
            owner = _clean(p.get("responsavel")) if owned else None
            if owner and (_norm(owner) in ("cliente", "todos", "ambos") or "participante" in _norm(owner)):
                owner = None
            pontos.append({"tipo": tipo, "tipo_label": POINT_TYPES[tipo], "descricao": desc,
                           "responsavel": owner, "prazo": _clean(p.get("prazo")) if owned else None,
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
    """Une tópicos consecutivos sobre o mesmo assunto (ex.: cortados entre trechos)."""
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


def self_identifies(text: str, name: str) -> bool:
    """A fala traz a pessoa se identificando ("Ricardo aqui", "aqui é a Marina", "sou o Ricardo")."""
    first = re.escape(_norm(name).split()[0]) if _norm(name) else ""
    if not first:
        return False
    t = _norm(text)
    return bool(re.search(rf"\b{first}\s+(aqui|falando)\b", t)
                or re.search(rf"\b(aqui e|sou|eu sou|quem fala e|meu nome e)\s+(o\s+|a\s+)?{first}\b", t))


def verify_speakers(mapping: dict[int, str], segments: list[dict], max_follow: int = 2,
                    gap_s: float = 4.0) -> dict[int, str]:
    """Modelos pequenos chutam o falante. Fica só a atribuição com pista na própria fala
    (auto-identificação) e, depois dela, até `max_follow` falas seguidas do mesmo canal
    "Participantes" com pausa curta (a mesma pessoa continuando)."""
    out: dict[int, str] = {}
    follow = (None, 0, -1.0)            # (nome, falas restantes, fim da última fala)
    for i, s in enumerate(segments):
        if s.get("channel") != "system":
            follow = (None, 0, -1.0)
            continue
        name = mapping.get(i)
        if name and self_identifies(s.get("text", ""), name):
            out[i] = name
            follow = (name, max_follow, float(s.get("end", s["start"])))
            continue
        fname, left, last_end = follow
        if fname and left > 0 and float(s["start"]) - last_end <= gap_s and name in (None, fname):
            out[i] = fname
            follow = (fname, left - 1, float(s.get("end", s["start"])))
        else:
            follow = (None, 0, -1.0)
    return out


def dedupe(items: list[str]) -> list[str]:
    seen, out = set(), []
    for t in items:
        k = _norm(t)
        if k and k not in seen and k.replace("_", " ") not in _NOT_A_SUBJECT:
            seen.add(k)
            out.append(t)
    return out


# ------------------------------------------------------------------ orquestração
def _topics_resilient(llm, sys: str, part: str, meta: dict, where: tuple[int, int], notes: str,
                      skipped: list[str]) -> list[dict]:
    """Extrai tópicos de um trecho. Se falhar, divide o trecho ao meio; um trecho mínimo que ainda
    falhar fica de fora (registrado em `trechos_nao_analisados`)."""
    try:
        return [llm.chat_json(sys, topics_prompt(part, meta, where, notes), schema=TOPICS_SCHEMA,
                              retries=1, max_tokens=2500, stage="topicos")]
    except Exception:  # noqa: BLE001
        part_lines = part.splitlines()
        if len(part) / CHARS_PER_TOKEN < MIN_PART_TOKENS * 2 or len(part_lines) < 2:
            skipped.append(part_lines[0][:12] if part_lines else "?")
            return []
        half = len(part_lines) // 2
        return (_topics_resilient(llm, sys, "\n".join(part_lines[:half]), meta, where, notes, skipped)
                + _topics_resilient(llm, sys, "\n".join(part_lines[half:]), meta, where, notes, skipped))


def analyze_topics(llm, cfg: dict, lines: list[str], meta: dict, notes: str = "",
                   progress: Callable[[str], None] = lambda _m: None,
                   count: Callable[[str], int] | None = None) -> tuple[list[dict], list[str], list[str], int]:
    """Passo 1 (map): tópicos de cada trecho. Devolve (tópicos, descartados, trechos pulados, nº de partes)."""
    sys = system_prompt(cfg)
    parts = split_parts(lines, int(cfg["llm"].get("chunk_tokens", 2500)), count)
    partials: list[dict] = []
    skipped: list[str] = []
    for i, part in enumerate(parts, 1):
        progress(f"Analisando a conversa ({i}/{len(parts)})" if len(parts) > 1 else "Analisando a conversa")
        partials.extend(_topics_resilient(llm, sys, part, meta, (i, len(parts)), notes, skipped))
    discarded: list[str] = []
    topics = merge_topics([t for p in partials for t in clean_topics(p.get("topicos"), discarded)])
    discarded += [d for p in partials for d in p.get("assuntos_descartados") or [] if _clean(d)]
    return topics, dedupe(discarded), skipped, len(partials)


def analyze(llm, cfg: dict, segments: list[dict], meta: dict, notes: str = "",
            progress: Callable[[str], None] = lambda _m: None) -> dict:
    user_label = cfg["user"]["name"]
    numbered = transcript_lines(segments, user_label)
    lines = [l for _, l in numbered]
    if not lines:
        raise ValueError("A transcrição está vazia (nenhuma fala reconhecida).")
    total_tokens = sum(len(l) for l in lines) / CHARS_PER_TOKEN
    sys = system_prompt(cfg)
    count = getattr(llm, "count_tokens", None)

    topics, discarded, skipped, n_parts = analyze_topics(llm, cfg, lines, meta, notes, progress, count)
    if not n_parts:
        raise RuntimeError("O modelo de IA não conseguiu analisar nenhum trecho da conversa.")

    progress("Identificando as partes envolvidas")
    intro = "\n".join(split_parts(lines, 600)[0].splitlines()[:50])
    head: dict = {}
    try:
        head = llm.chat_json(sys, head_prompt(topics, intro, meta, notes), schema=HEAD_SCHEMA,
                             retries=1, max_tokens=2000, stage="partes")
    except Exception:  # noqa: BLE001 — sem cabeçalho, segue com título e visão geral derivados
        head = {}
    parties = clean_parties(head.get("partes"), user_label)

    # quem disse cada fala do canal "Participantes"
    speaker_map: dict[int, str] = {}
    others = [p["nome"] for p in parties if not p["e_usuario"]]
    sys_lines = [(i, l) for i, l in numbered if segments[i].get("channel") == "system"]
    if others and sys_lines:
        progress("Identificando quem falou")
        for start in range(0, len(sys_lines), 60):
            batch = sys_lines[start:start + 60]
            try:
                text = llm.chat(sys, speakers_prompt([f"{i}. {l.split(': ', 1)[-1]}" for i, l in batch], others),
                                temperature=0.0, max_tokens=1500, stage="falantes")
                speaker_map.update(parse_speaker_lines(text, {i for i, _ in batch}, others))
            except Exception:  # noqa: BLE001 — atribuição é opcional
                break
        speaker_map = verify_speakers(speaker_map, segments)

    relevance = derive_relevance(topics)
    result = {
        "app_version": __version__,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "titulo": _clean(head.get("titulo")) or f"Call {meta.get('platform') or ''}".strip(),
        "visao_geral": _clean(head.get("visao_geral")) or " ".join(t["resumo"] for t in topics[:4]),
        "topicos": topics,
        "relevancia": relevance,
        "relevancia_labels": {k: POINT_TYPES[t] for k, t in RELEVANCE_GROUPS},
        "partes": parties,
        "participantes": [p["nome"] for p in parties] or [user_label],
        "falantes": {str(k): v for k, v in speaker_map.items()},
        "assuntos_descartados": discarded,
        "usuario_rotulo": user_label,
    }
    # campos da v0.3 (ata.md, leitores antigos)
    result["itens_de_acao"] = relevance["itens_de_acao"]
    result["proximos_passos"] = relevance["proximos_passos"]

    progress("Escrevendo o e-mail")
    try:
        raw = llm.chat(email_system(cfg), email_user(meta, result), max_tokens=900, temperature=0.3,
                       stage="email")
    except Exception:  # noqa: BLE001
        raw = ""
    result["email"] = parse_email(raw, f"Resumo da nossa conversa — {result['titulo']}",
                                  cfg["user"]["email_signoff"])
    result["estatisticas"] = {"segmentos": len(segments), "falas_analisadas": len(lines),
                              "tokens_estimados": int(total_tokens), "partes_llm": n_parts,
                              "trechos_nao_analisados": skipped}
    return result


def regenerate_email(llm, cfg: dict, ata: dict) -> dict:
    meta = ata.get("meta") or {}
    raw = llm.chat(email_system(cfg), email_user(meta, ata), max_tokens=900, temperature=0.5, stage="email")
    return parse_email(raw, f"Resumo da nossa conversa — {ata.get('titulo', '')}", cfg["user"]["email_signoff"])
