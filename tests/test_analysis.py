import copy
import json

from callnotes import analysis as an
from callnotes.config import DEFAULTS

CFG = copy.deepcopy(DEFAULTS)

SEGMENTS = [
    {"start": 3, "end": 5, "channel": "mic", "text": "Oi, Marina! Tá me ouvindo?"},
    {"start": 6, "end": 9, "channel": "system", "text": "Oi Gustavo, aqui é a Marina da Acme. Viu o jogo ontem?"},
    {"start": 10, "end": 12, "channel": "system", "text": "ok"},
    {"start": 45, "end": 58, "channel": "system", "text": "A Horizonte tem 300 contas privilegiadas e as senhas ficam numa planilha."},
    {"start": 62, "end": 70, "channel": "mic", "text": "Te mando o guia de instalação do PAM360 até sexta."},
    {"start": 80, "end": 90, "channel": "system", "text": "Ricardo aqui: o cliente compara com o CyberArk."},
]

TOPICS = {
    "topicos": [
        {"titulo": "Escopo da POC", "relevancia": "negocio", "inicio": "00:00:45", "resumo": "Cenário do cliente.",
         "pontos": [
             {"tipo": "dor", "descricao": "Senhas de administrador ficam em planilha", "responsavel": None, "prazo": None},
             {"tipo": "acao", "descricao": "Enviar guia de instalação do PAM360", "responsavel": "Gustavo", "prazo": "sexta"},
             {"tipo": "proximo_passo", "descricao": "Enviar o guia de instalação do PAM360", "responsavel": "Gustavo", "prazo": "sexta"},
             {"tipo": "qualquer", "descricao": "300 contas privilegiadas", "responsavel": "null"},
         ]},
        {"titulo": "escopo da POC", "relevancia": "negocio", "resumo": "Concorrência.",
         "pontos": [{"tipo": "insight", "descricao": "Cliente compara com o CyberArk", "responsavel": None}]},
        {"titulo": "Jogo de ontem", "relevancia": "fora_do_tema", "resumo": "", "pontos": []},
        {"titulo": "Licenças", "relevancia": "negocio", "pontos": []},
    ],
    "assuntos_descartados": ["Jogo de futebol", "jogo de futebol"],
}
HEAD = {
    "titulo": "POC PAM360 — Acme",
    "visao_geral": "Alinhamento da POC do PAM360 na Horizonte.",
    "partes": [
        {"nome": "Marina", "empresa": "Acme", "papel": None, "lado": "parceiro", "interesses": ["POC"], "contribuicoes": []},
        {"nome": "Ricardo", "empresa": "Acme", "lado": "Parceiro", "interesses": [], "contribuicoes": ["Compara com CyberArk"]},
        {"nome": "marina", "empresa": None, "papel": "Gerente de contas", "lado": "Parceiro"},
        {"nome": "Gustavo", "empresa": "ManageEngine", "lado": "ManageEngine"},
        {"nome": "Participantes"},
    ],
}


class FakeLLM:
    def __init__(self):
        self.calls = []

    def count_tokens(self, text):
        return int(len(text) / 3.6)

    def chat_json(self, system, user, schema=None, **kw):
        self.calls.append(("json", user, schema))
        return json.loads(json.dumps(HEAD if schema is an.HEAD_SCHEMA else TOPICS))

    def chat(self, system, user, **kw):
        self.calls.append(("text", user, None))
        if "N=Nome" in user:
            return "1=Marina\n5=Ricardo\n3=Fulano\nlixo\n99=Marina"
        return "Assunto: Próximos passos da POC\n\nOi, Marina!\n\nValeu pela conversa de hoje."


def test_analyze_builds_relevance_parties_speakers_and_email():
    llm = FakeLLM()
    stages = []
    out = an.analyze(llm, CFG, SEGMENTS, {"platform": "Teams"}, notes="", progress=stages.append)
    sent = llm.calls[0][1]
    assert llm.calls[0][2] is an.TOPICS_SCHEMA                                # JSON forçado por schema
    assert "[00:00:10] Participantes: ok" not in sent                          # falas vazias fora
    assert "Oi, Marina! Tá me ouvindo?" in sent
    assert "[00:00:45] Participantes: A Horizonte" in sent
    assert "PAM360" in llm.calls[0][1] and "ADAudit Plus" not in sent        # vocabulário vai no system
    assert [t["titulo"] for t in out["topicos"]] == ["Escopo da POC"]       # unidos; vazio e fora do tema descartados
    rel = out["relevancia"]
    assert [p["descricao"] for p in rel["dores"]] == ["Senhas de administrador ficam em planilha"]
    assert len(rel["itens_de_acao"]) == 1 and rel["proximos_passos"] == []  # sem duplicar entrega
    assert rel["insights"][0]["topico"] == "Escopo da POC"
    assert out["topicos"][0]["pontos"][3]["tipo"] == "informacao"
    assert [p["nome"] for p in out["partes"]] == ["Marina", "Ricardo", "Gustavo"]
    assert out["partes"][0]["papel"] == "Gerente de contas" and out["partes"][0]["lado"] == "Parceiro"
    assert out["partes"][2]["e_usuario"] is True
    # só falas com auto-identificação (e a fala seguinte, logo depois, da mesma pessoa)
    assert out["falantes"] == {"1": "Marina", "2": "Marina", "5": "Ricardo"}
    assert out["assuntos_descartados"] == ["Jogo de ontem", "Jogo de futebol"]
    assert out["email"]["assunto"] == "Próximos passos da POC"
    assert out["email"]["corpo"].endswith("Abraço,\nGustavo")
    assert out["itens_de_acao"] == rel["itens_de_acao"]                     # compatível com a v0.3
    assert stages == ["Analisando a conversa", "Identificando as partes envolvidas",
                      "Identificando quem falou", "Escrevendo o e-mail"]


def test_notes_are_sent_as_emphasis():
    llm = FakeLLM()
    an.analyze(llm, CFG, SEGMENTS, {}, notes="Prioridade: preço do PAM360 para 300 contas")
    assert "Prioridade: preço do PAM360" in llm.calls[0][1]
    assert "<anotacoes>" in llm.calls[1][1]


def test_long_transcripts_are_split():
    llm = FakeLLM()
    long = [{"start": i * 10, "end": i * 10 + 9, "channel": "system", "text": "fala sobre licenciamento " * 60}
            for i in range(60)]
    out = an.analyze(llm, CFG, long, {})
    topic_calls = [c for c in llm.calls if c[2] is an.TOPICS_SCHEMA]
    assert len(topic_calls) >= 3
    assert out["estatisticas"]["partes_llm"] == len(topic_calls)
    assert all(len(c[1]) < 2500 * 3.6 + 3000 for c in topic_calls)          # cada trecho ~2.500 tokens


def test_failed_part_is_split_in_half():
    class Flaky(FakeLLM):
        def chat_json(self, system, user, schema=None, **kw):
            if schema is an.TOPICS_SCHEMA and len(user) > 6000:
                self.calls.append(("fail", user, schema))
                raise RuntimeError("timeout")
            return super().chat_json(system, user, schema, **kw)

    llm = Flaky()
    segs = [{"start": i * 10, "end": i * 10 + 9, "channel": "system", "text": "fala sobre licenciamento " * 20}
            for i in range(20)]
    out = an.analyze(llm, CFG, segs, {})
    assert any(c[0] == "fail" for c in llm.calls)
    assert out["topicos"] and out["estatisticas"]["partes_llm"] >= 2


def test_part_that_always_fails_is_skipped():
    class Bad(FakeLLM):
        def chat_json(self, system, user, schema=None, **kw):
            if schema is an.TOPICS_SCHEMA and "PROBLEMA" in user:
                raise RuntimeError("timeout")
            return super().chat_json(system, user, schema, **kw)

    cfg = copy.deepcopy(CFG)
    cfg["llm"]["chunk_tokens"] = 400
    segs = [{"start": 0, "end": 5, "channel": "system", "text": "PROBLEMA " * 30},
            {"start": 600, "end": 605, "channel": "system", "text": "licenciamento " * 200}]
    out = an.analyze(Bad(), cfg, segs, {})
    assert out["topicos"] and out["estatisticas"]["trechos_nao_analisados"]


def test_empty_transcript_raises():
    try:
        an.analyze(FakeLLM(), CFG, [{"start": 0, "end": 1, "channel": "mic", "text": "ok"}], {})
        raise AssertionError("deveria falhar")
    except ValueError:
        pass


def test_parse_email_without_subject_and_markdown():
    e = an.parse_email("```\n**Oi, pessoal!**\n\nTexto.\n\nAbraço,\nGustavo\n```", "Resumo", "Abraço,\nGustavo")
    assert e["assunto"] == "Resumo" and e["corpo"].startswith("Oi, pessoal!")
    assert e["corpo"].count("Abraço") == 1


def test_schemas_are_strict():
    topic = an.TOPICS_SCHEMA["properties"]["topicos"]["items"]
    assert topic["properties"]["relevancia"]["enum"] == ["negocio", "fora_do_tema"]
    assert set(an.POINT_SCHEMA["properties"]["tipo"]["enum"]) == set(an.POINT_TYPES)
    assert an.PARTY_SCHEMA["properties"]["lado"]["enum"] == list(an.SIDES)
    assert "fora_do_tema" in an.system_prompt(CFG) and "informal mas corporativo" in an.email_system(CFG)


def test_speaker_guesses_need_evidence():
    segs = [{"start": 27, "end": 33, "channel": "system", "text": "Hoje tá comigo também o Ricardo, gerente de contas."},
            {"start": 34, "end": 36, "channel": "system", "text": "Oi, Gustavo, Ricardo aqui. Prazer."},
            {"start": 37, "end": 40, "channel": "mic", "text": "Prazer, Ricardo."},
            {"start": 45, "end": 58, "channel": "system", "text": "A Horizonte tem trezentas contas."},
            {"start": 60, "end": 62, "channel": "system", "text": "Isso mesmo."}]
    guessed = {0: "Ricardo", 1: "Ricardo", 3: "Ricardo", 4: "Ricardo"}
    assert an.verify_speakers(guessed, segs) == {1: "Ricardo"}      # citar alguém não é ser essa pessoa
    assert an.self_identifies("aqui é a Marina da Acme", "Marina") and not an.self_identifies("fala com a Marina", "Marina")


def test_point_cleanup():
    topics = an.clean_topics([{"titulo": "POC", "relevancia": "negocio", "inicio": "", "resumo": "", "pontos": [
        {"tipo": "acao", "descricao": "Enviar o guia até sexta (00:02:05)", "responsavel": "Gustavo", "prazo": "sexta"},
        {"tipo": "dor", "descricao": "Senhas em planilha", "responsavel": "Cliente (Horizonte)", "prazo": "hoje"},
        {"tipo": "proximo_passo", "descricao": "Kick-off", "responsavel": "Participantes", "prazo": "dia 3"}]}])
    p = topics[0]["pontos"]
    assert p[0]["descricao"] == "Enviar o guia até sexta" and p[0]["responsavel"] == "Gustavo"
    assert p[1]["responsavel"] is None and p[1]["prazo"] is None                 # dor não tem dono
    assert p[2]["responsavel"] is None and p[2]["prazo"] == "dia 3"
    assert an.dedupe(["fora_do_tema", "Futebol", "futebol"]) == ["Futebol"]


def test_filler_detection():
    assert an.is_filler("Tá me ouvindo?") and an.is_filler("ok")
    assert not an.is_filler("Sim, são 300 contas privilegiadas.")
