import copy
import http.server
import json
import threading

import pytest

from callnotes import models, prompts
from callnotes.config import DEFAULTS
from callnotes.summarizer import (CATEGORY_CODES, CHUNK_SCHEMA, OVERVIEW_SCHEMA, LocalSummarizer,
                                  chunk_lines, clean_topics, merge_topics, parse_email)

CFG = copy.deepcopy(DEFAULTS)

TRANSCRIPT = "\n".join([
    "[00:00:05] Gustavo: Bom dia, Marina! Tudo certo?",
    "[00:01:10] Participantes: Queremos testar o PAM360 com 300 contas privilegiadas.",
    "[00:02:30] Gustavo: Te mando o guia de instalação até sexta.",
    "[00:20:00] Participantes: Também precisamos falar do licenciamento do ADAudit Plus.",
    "[00:22:00] Gustavo: Agendamos o kick-off da POC na semana que vem.",
])


class FakeLLM:
    """Simula o modelo local: devolve respostas fixas e registra as chamadas."""

    def __init__(self):
        self.calls = []
        self.closed = False

    def count_tokens(self, text):
        return len(text.split())

    def chat(self, system, user, schema=None, max_tokens=0, temperature=None):
        self.calls.append(("json" if schema else "text", user))
        if schema is CHUNK_SCHEMA:
            if "PAM360" in user and len([c for c in self.calls if c[0] == "json"]) == 1:
                return {"participantes": ["Marina", "Acme"], "topicos": [{
                    "titulo": "POC do PAM360", "inicio": "00:01:10",
                    "resumo": "Cliente quer testar o PAM360.",
                    "pontos": [
                        {"descricao": "300 contas privilegiadas no escopo", "categoria": "visao_geral",
                         "responsavel": None, "prazo": None},
                        {"descricao": "Enviar guia de instalação", "categoria": "item_de_acao",
                         "responsavel": "Gustavo", "prazo": "sexta"}]}]}
            return {"participantes": ["marina"], "topicos": [
                {"titulo": "POC do PAM360", "inicio": "00:20:00", "resumo": "Kick-off definido.",
                 "pontos": [{"descricao": "Kick-off da POC", "categoria": "proximo_passo",
                             "responsavel": "null", "prazo": "semana que vem"}]},
                {"titulo": "Licenciamento ADAudit Plus", "inicio": "00:20:00", "resumo": "",
                 "pontos": [{"descricao": "Dúvida sobre licenças", "categoria": "visao_geral",
                             "responsavel": None, "prazo": None}]}]}
        if schema is OVERVIEW_SCHEMA:
            return {"titulo": "POC PAM360 — Acme", "visao_geral": "Alinhamos a POC do PAM360."}
        return "Assunto: Próximos passos da POC\n\nOi, Marina!\n\nValeu pela conversa de hoje."

    def close(self):
        self.closed = True


def test_local_summarizer_end_to_end():
    cfg = copy.deepcopy(CFG)
    cfg["llm"]["chunk_tokens"] = 30            # força 2 trechos
    llm, stages = FakeLLM(), []
    ata = LocalSummarizer(cfg, llm, stages.append).summarize(TRANSCRIPT, {"platform": "Teams"})

    assert ata["titulo"] == "POC PAM360 — Acme"
    assert [t["titulo"] for t in ata["topicos"]] == ["POC do PAM360", "Licenciamento ADAudit Plus"]
    assert len(ata["topicos"][0]["pontos"]) == 3                       # tópicos unidos entre trechos
    assert ata["itens_de_acao"] == [{"descricao": "Enviar guia de instalação", "responsavel": "Gustavo",
                                     "prazo": "sexta", "topico": "POC do PAM360"}]
    assert ata["proximos_passos"][0]["responsavel"] is None             # "null" textual vira None
    assert ata["participantes"] == ["Gustavo", "Marina", "Acme"]
    assert ata["email"]["assunto"] == "Próximos passos da POC"
    assert ata["email"]["corpo"].endswith("Abraço,\nGustavo")          # fechamento garantido
    assert stages[0].startswith("Analisando a conversa (1/2)") and stages[-1] == "Escrevendo o e-mail"


def test_category_codes_mapped_and_invalid_points_dropped():
    topics = clean_topics([{"titulo": "X", "inicio": "", "resumo": "", "pontos": [
        {"descricao": "a", "categoria": "item_de_acao"},
        {"descricao": "", "categoria": "visao_geral"},
        {"descricao": "b", "categoria": "qualquer"}]},
        {"titulo": "", "pontos": [{"descricao": "c", "categoria": "visao_geral"}]}])
    assert [(p["descricao"], p["categoria"]) for p in topics[0]["pontos"]] == [
        ("a", "Item de ação"), ("b", "Visão geral")]
    assert len(topics) == 1


def test_merge_only_adjacent_same_subject():
    t = lambda title: {"titulo": title, "inicio": "", "resumo": title, "pontos": [{"descricao": title}]}
    merged = merge_topics([t("Licenciamento"), t("licenciamento"), t("Demo"), t("Licenciamento")])
    assert [m["titulo"] for m in merged] == ["Licenciamento", "Demo", "Licenciamento"]


def test_chunking_respects_budget():
    lines = [f"linha {i} " + "x " * 8 for i in range(20)]
    chunks = chunk_lines(lines, 50, lambda s: len(s.split()))
    assert len(chunks) > 1 and "\n".join(chunks).splitlines() == lines


def test_parse_email_without_subject_and_markdown():
    e = parse_email("```\n**Oi, pessoal!**\n\nTexto.\n\nAbraço,\nGustavo\n```", "Resumo", "Abraço,\nGustavo")
    assert e["assunto"] == "Resumo" and e["corpo"].startswith("Oi, pessoal!")
    assert e["corpo"].count("Abraço") == 1


def test_prompts_use_category_codes():
    sp = prompts.chunk_system(CFG)
    for code in CATEGORY_CODES:
        assert code in sp
    assert "informal mas corporativo" in prompts.email_system(CFG)


def test_schemas_compile_to_llama_grammar():
    grammar = pytest.importorskip("llama_cpp.llama_grammar")
    for schema in (CHUNK_SCHEMA, OVERVIEW_SCHEMA):
        gbnf = grammar.json_schema_to_gbnf(json.dumps(schema))
        assert "root ::=" in gbnf


# ------------------------------------------------------------ modelos locais
@pytest.fixture
def file_server(tmp_path):
    payload = b"0123456789" * 50_000
    (tmp_path / "srv").mkdir()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.endswith("missing.json"):
                self.send_error(404)
                return
            start = 0
            rng = self.headers.get("Range")
            if rng:
                start = int(rng.split("=")[1].split("-")[0])
                self.send_response(206)
            else:
                self.send_response(200)
            self.send_header("Content-Length", str(len(payload) - start))
            self.end_headers()
            self.wfile.write(payload[start:])

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", payload
    srv.shutdown()


def test_download_with_resume_and_optional_404(tmp_path, file_server):
    base, payload = file_server
    dest = tmp_path / "m" / "model.bin"
    dest.parent.mkdir()
    (dest.parent / "model.bin.part").write_bytes(payload[:123_456])      # download interrompido
    seen = []
    assert models.download_file(models.ModelFile("m", f"{base}/model.bin", dest),
                                lambda _l, d, t: seen.append((d, t)))
    assert dest.read_bytes() == payload and seen[-1] == (len(payload), len(payload))
    assert not models.download_file(models.ModelFile("o", f"{base}/missing.json",
                                                     tmp_path / "x.json", optional=True))


def test_model_discovery_and_pending(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "search_dirs", lambda: [tmp_path / "models"])
    monkeypatch.setattr(models, "download_dir", lambda: tmp_path / "models")
    cfg = copy.deepcopy(CFG)
    pend = models.pending_downloads(cfg)
    assert any(f.dest.name == "model.bin" for f in pend)
    assert any(f.dest.suffix == ".gguf" for f in pend)
    assert all(f.url.startswith("https://huggingface.co/") for f in pend)

    wdir = tmp_path / "models" / "whisper" / "small"
    wdir.mkdir(parents=True)
    (wdir / "model.bin").write_bytes(b"x")
    gguf = tmp_path / "models" / "llm" / models.LLM_MODELS["qwen3-4b"]["file"]
    gguf.parent.mkdir(parents=True)
    gguf.write_bytes(b"x")
    assert models.whisper_dir(cfg) == wdir and models.llm_path(cfg) == gguf
    assert models.pending_downloads(cfg) == []


# ----------------------------------------------------- filtro de conversa paralela
def test_off_topic_topics_are_discarded_and_listed():
    from callnotes.summarizer import is_filler

    class OffTopicLLM(FakeLLM):
        def chat(self, system, user, schema=None, max_tokens=0, temperature=None):
            if schema is CHUNK_SCHEMA:
                self.calls.append(("json", user))
                return {"participantes": [], "topicos": [
                    {"titulo": "Jogo do Palmeiras", "tipo": "fora_do_tema", "inicio": "00:00:15",
                     "resumo": "", "pontos": [{"descricao": "Gol no fim", "categoria": "visao_geral",
                                               "responsavel": None, "prazo": None}]},
                    {"titulo": "POC PAM360", "tipo": "negocio", "inicio": "00:00:37", "resumo": "Escopo.",
                     "pontos": [{"descricao": "300 contas", "categoria": "visao_geral",
                                 "responsavel": None, "prazo": None}]}]}
            return super().chat(system, user, schema, max_tokens, temperature)

    llm = OffTopicLLM()
    ata = LocalSummarizer(copy.deepcopy(CFG), llm).summarize(TRANSCRIPT, {"platform": "Teams"})
    assert [t["titulo"] for t in ata["topicos"]] == ["POC PAM360"]
    assert ata["assuntos_descartados"] == ["Jogo do Palmeiras"]
    sent = llm.calls[0][1]
    assert "Tudo certo?" not in sent or "Bom dia, Marina!" in sent   # falas vazias filtradas
    assert is_filler("[00:00:01] Participantes: Tá me ouvindo?")
    assert not is_filler("[00:00:01] Participantes: Sim, são 300 contas privilegiadas.")


def test_chunk_schema_has_relevance_field():
    item = CHUNK_SCHEMA["properties"]["topicos"]["items"]
    assert item["properties"]["tipo"]["enum"] == ["negocio", "fora_do_tema"]
    assert "tipo" in item["required"]
    assert "fora_do_tema" in prompts.chunk_system(CFG)
