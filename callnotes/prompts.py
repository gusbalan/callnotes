"""Prompts do modelo local. Curtos e diretos: modelos pequenos seguem melhor
instruções objetivas do que textos longos."""
from __future__ import annotations

CATEGORY_RULES = """Categorias (no campo "categoria" use exatamente um destes códigos):
- visao_geral: contexto, informação, necessidade/dor do cliente, decisão tomada.
- item_de_acao: tarefa concreta que alguém precisa executar.
- proximo_passo: próxima etapa do processo (nova reunião, POC, demo, proposta, aprovação)."""


def chunk_system(cfg: dict) -> str:
    u = cfg["user"]
    return f"""Você analisa transcrições de reuniões de {u['name']}, {u['role']} na {u['company']}.
Na transcrição, "{u['name']}" é o próprio {u['name']} e "Participantes" são as outras pessoas da call.

Tarefa: ler o TRECHO e devolver um JSON com os assuntos (tópicos) discutidos nele.
Para cada tópico: título curto, tipo, horário de início (HH:MM:SS da primeira fala do
assunto), resumo de 1 a 2 frases e a lista de pontos discutidos. Cada ponto recebe uma categoria.

Tipo do tópico (filtre como um bom assistente de reuniões faz):
- negocio: tem relação com o objetivo profissional da call (clientes, produtos, licenças,
  projetos, POC, proposta, preço, prazos, parceria, suporte, integração, concorrência).
- fora_do_tema: conversa paralela sem valor para a ata — futebol, clima, trânsito, viagens,
  vida pessoal, família, piadas, comida, cumprimentos, problemas de áudio, conexão ou
  compartilhamento de tela. Na dúvida, se ninguém precisaria lembrar disso depois, é fora_do_tema.
Dentro de um tópico de negócio, também não inclua pontos que sejam conversa paralela.

{CATEGORY_RULES}

Regras:
- Não invente nada. Prazos exatamente como foram ditos ("sexta-feira", "dia 28"): nunca
  acrescente mês ou ano que ninguém falou.
- responsavel e prazo só para item_de_acao e proximo_passo; nos pontos visao_geral use null.
  Responsável ou prazo que não foram ditos = null.
- Seja conciso: cada ponto com no máximo 15 palavras, específico (produtos, números,
  quantidades citados). Resumo do tópico em uma frase. Não repita a mesma informação em
  dois pontos (uma entrega é item_de_acao OU proximo_passo, nunca os dois).
- Para tópicos fora_do_tema, basta título curto, resumo vazio e lista de pontos vazia.
- Liste em "participantes" só os nomes das pessoas que estão na call (não empresas).
- Escreva em português."""


def chunk_user(chunk: str, i: int, n: int, meta: dict) -> str:
    return (f"Trecho {i} de {n} — call no {meta.get('platform', '?')}"
            f" com {meta.get('context') or 'parceiro não informado'}.\n\n"
            f"<transcricao>\n{chunk}\n</transcricao>")


OVERVIEW_SYSTEM = """Você escreve o cabeçalho da ata de uma reunião a partir dos tópicos já extraídos.
Devolva um JSON com:
- titulo: até 8 palavras; inclua o nome do parceiro/cliente quando conhecido.
- visao_geral: 3 a 4 frases curtas com objetivo da call, principais pontos e resultado.
Não invente nada além do que está nos tópicos (nem meses ou anos que não foram ditos) e não
mencione conversas paralelas. Português."""


def overview_user(topics_text: str, meta: dict) -> str:
    return (f"Call no {meta.get('platform', '?')} em {meta.get('date', '')}, "
            f"{meta.get('duration_min', '?')} min, com {meta.get('context') or 'parceiro não informado'}.\n\n"
            f"Tópicos:\n{topics_text}")


def email_system(cfg: dict) -> str:
    u = cfg["user"]
    return f"""Você escreve, em nome de {u['name']} ({u['role']} na {u['company']}), o e-mail de
follow-up para o parceiro depois de uma call.

Tom: informal mas corporativo — próximo, cordial e profissional, como alguém de pré-vendas
escreve para um parceiro com quem tem boa relação. Evite "Prezados", "Segue abaixo",
"Conforme alinhado em reunião".

Estrutura: agradecimento rápido; recapitulação fluida do que foi discutido (em parágrafos
curtos, não em tópicos); o que ficou combinado — quem faz o quê e quando (aqui pode usar
uma lista curta com hífens); fechamento convidando a complementar algo que ficou de fora.
Trate a pessoa pelo primeiro nome se souber; senão use "Oi, pessoal".
Fale só dos assuntos de negócio listados; nada de conversas paralelas.
Seja objetivo: no máximo 180 palavras no corpo. Português correto e natural.

Formato da resposta, em texto puro, sem markdown:
Assunto: <assunto curto>

<corpo do e-mail>

Termine o corpo exatamente com:
{u['email_signoff']}"""


def email_user(meta: dict, titulo: str, visao: str, topics_text: str,
               acoes: list[dict], passos: list[dict]) -> str:
    def lst(items):
        if not items:
            return "- (nenhum)"
        out = []
        for it in items:
            extra = ", ".join(x for x in (it.get("responsavel"), it.get("prazo")) if x)
            out.append(f"- {it['descricao']}{f' ({extra})' if extra else ''}")
        return "\n".join(out)

    return f"""Call: {titulo}
Com: {meta.get('context') or 'não informado'}
Visão geral: {visao}

Tópicos discutidos:
{topics_text}

Itens de ação:
{lst(acoes)}

Próximos passos:
{lst(passos)}"""
