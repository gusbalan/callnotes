import io
import json
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "appsail" / "callnotes-worker"))

from worker import analysis as an  # noqa: E402
from worker.llm import _extract_text, parse_json, _strip_reasoning  # noqa: E402
from worker.transcribe import Segment, merge_channels, wav_to_float32, is_hallucination  # noqa: E402

SEGMENTS = [
    {"start": 3, "end": 5, "channel": "mic", "text": "Oi, Marina! Tá me ouvindo?"},
    {"start": 6, "end": 9, "channel": "system", "text": "Oi Gustavo, aqui é a Marina da Acme. Viu o jogo ontem?"},
    {"start": 10, "end": 12, "channel": "system", "text": "ok"},
    {"start": 45, "end": 58, "channel": "system", "text": "A Horizonte tem 300 contas privilegiadas e as senhas ficam numa planilha."},
    {"start": 62, "end": 70, "channel": "mic", "text": "Te mando o guia de instalação do PAM360 até sexta."},
    {"start": 80, "end": 90, "channel": "system", "text": "Ricardo aqui: o cliente compara com o CyberArk."},
]

ANALYSIS = {
    "titulo": "POC PAM360 — Acme",
    "visao_geral": "Alinhamento da POC do PAM360 na Horizonte.",
    "topicos": [
        {"titulo": "Escopo da POC", "inicio": "00:00:45", "resumo": "Cenário do cliente.",
         "pontos": [
             {"tipo": "dor", "descricao": "Senhas de administrador ficam em planilha", "responsavel": None, "prazo": None},
             {"tipo": "acao", "descricao": "Enviar guia de instalação do PAM360", "responsavel": "Gustavo", "prazo": "sexta"},
             {"tipo": "proximo_passo", "descricao": "Enviar o guia de instalação do PAM360", "responsavel": "Gustavo", "prazo": "sexta"},
             {"tipo": "qualquer", "descricao": "300 contas privilegiadas", "responsavel": "null"},
         ]},
        {"titulo": "escopo da POC", "resumo": "Concorrência.",
         "pontos": [{"tipo": "insight", "descricao": "Cliente compara com o CyberArk", "responsavel": None}]},
        {"titulo": "Licenças", "pontos": []},
    ],
    "partes": [
        {"nome": "Marina", "empresa": "Acme", "papel": None, "lado": "parceiro", "interesses": ["POC"], "contribuicoes": []},
        {"nome": "Ricardo", "empresa": "Acme", "lado": "Parceiro", "interesses": [], "contribuicoes": ["Compara com CyberArk"]},
        {"nome": "marina", "empresa": None, "papel": "Gerente de contas", "lado": "Parceiro"},
        {"nome": "Gustavo", "empresa": "ManageEngine", "lado": "ManageEngine"},
        {"nome": "Participantes"},
    ],
    "assuntos_descartados": ["Jogo de futebol", "jogo de futebol"],
}


class FakeLLM:
    def __init__(self):
        self.calls = []

    def chat_json(self, system, user, **kw):
        self.calls.append(("json", user))
        return json.loads(json.dumps(ANALYSIS))

    def chat(self, system, user, **kw):
        self.calls.append(("text", user))
        return "1=Marina\n5=Ricardo\n3=Fulano\nlixo\n99=Marina"


def test_analyze_builds_relevance_parties_and_speakers():
    llm = FakeLLM()
    stages = []
    out = an.analyze(llm, SEGMENTS, {"platform": "Teams"}, "Gustavo", stages.append)
    sent = llm.calls[0][1]
    assert "[00:00:10] Participantes: ok" not in sent                          # falas vazias fora
    assert "Oi, Marina! Tá me ouvindo?" in sent                                  # cumprimento com nome fica
    assert "[00:00:45] Participantes: A Horizonte" in sent
    assert [t["titulo"] for t in out["topicos"]] == ["Escopo da POC"]       # unidos; vazio descartado
    rel = out["relevancia"]
    assert [p["descricao"] for p in rel["dores"]] == ["Senhas de administrador ficam em planilha"]
    assert len(rel["itens_de_acao"]) == 1 and rel["proximos_passos"] == []  # sem duplicar entrega
    assert rel["insights"][0]["topico"] == "Escopo da POC"
    assert out["topicos"][0]["pontos"][3]["tipo"] == "informacao"
    names = [p["nome"] for p in out["partes"]]
    assert names == ["Marina", "Ricardo", "Gustavo"]
    assert out["partes"][0]["papel"] == "Gerente de contas" and out["partes"][0]["lado"] == "Parceiro"
    assert out["partes"][2]["e_usuario"] is True
    assert out["falantes"] == {"1": "Marina", "5": "Ricardo"}               # só índices válidos do canal system
    assert out["assuntos_descartados"] == ["Jogo de futebol"]
    assert stages == ["Analisando a conversa", "Identificando as partes envolvidas", "Identificando quem falou"]


def test_long_transcripts_are_split():
    llm = FakeLLM()
    long = [{"start": i * 10, "end": i * 10 + 9, "channel": "system", "text": "fala sobre licenciamento " * 60}
            for i in range(60)]
    out = an.analyze(llm, long, {}, "Gustavo")
    json_calls = [c for c in llm.calls if c[0] == "json"]
    assert len(json_calls) >= 3 and "Com base nos tópicos" in json_calls[-1][1]
    assert out["estatisticas"]["partes_llm"] == len(json_calls) - 1
    # cada trecho cabe no limite de tempo do LLM Serving
    assert all(len(c[1]) < 12000 for c in json_calls[:-1])


def test_trecho_que_falha_e_dividido_ao_meio():
    class Flaky(FakeLLM):
        def chat_json(self, system, user, **kw):
            if "Extraia" in user and len(user) > 3000:
                self.calls.append(("fail", user))
                raise RuntimeError("500 INTERNAL_SERVER_ERROR")
            return super().chat_json(system, user, **kw)
    llm = Flaky()
    segs = [{"start": i * 10, "end": i * 10 + 9, "channel": "system", "text": "fala sobre licenciamento " * 20}
            for i in range(12)]
    out = an.analyze(llm, segs, {}, "Gustavo")
    assert any(c[0] == "fail" for c in llm.calls)
    assert out["topicos"] and out["estatisticas"]["partes_llm"] >= 2


def test_llm_response_parsing():
    assert parse_json('<think>x</think>```json\n{"a": "b}"}\n``` fim') == {"a": "b}"}
    assert _strip_reasoning("<think>raciocínio</think>Resposta") == "Resposta"
    assert _extract_text({"choices": [{"message": {"content": "ok"}}]}) == "ok"
    assert _extract_text({"status": "success", "result": [{"content": "ok2"}]}) == "ok2"
    assert _extract_text({"data": {"result": [{"content": "ok3"}]}}) == "ok3"
    sample = {"data": [{"data": "<think>x</think>{\"titulo\": \"T\"}"}], "usage": {"prompt_tokens": 11},
              "model": "crm-di-glm47b_30b_it"}                      # resposta real do console
    assert parse_json(_strip_reasoning(_extract_text(sample))) == {"titulo": "T"}


def _wav(samples: np.ndarray, rate: int, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((samples * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


def test_wav_conversion_resamples_and_downmixes():
    stereo = np.tile(np.sin(np.linspace(0, 100, 48000)), 2).reshape(2, -1).T.ravel() * 0.5
    audio, dur = wav_to_float32(_wav(stereo, 48000, channels=2))
    assert abs(dur - 1.0) < 0.01 and audio.dtype == np.float32 and len(audio) == 16000


def test_echo_removed_and_hallucinations():
    system = [Segment(10, 14, "system", "A gente precisa de 300 licenças até março")]
    mic = [Segment(10.4, 14.2, "mic", "a gente precisa de 300 licenças ate marco"),
           Segment(2, 5, "mic", "Bom dia, pessoal")]
    assert [s.text for s in merge_channels(mic, system)] == ["Bom dia, pessoal", "A gente precisa de 300 licenças até março"]
    assert is_hallucination("Legendas pela comunidade Amara.org") and not is_hallucination("Vamos fechar")


def test_forwarded_headers_restaura_credenciais():
    from worker.catalyst_ctx import forwarded_headers
    items = [("X-Cn-Fwd-Admin-Cred-Token", "tok"), ("X-Cn-Fwd-Admin-Cred-Type", "token"),
             ("X-Zc-Admin-Cred-Token", "reescrito-pelo-gateway"), ("Content-Type", "application/json")]
    h = forwarded_headers(items)
    assert h == {"x-zc-admin-cred-token": "tok", "x-zc-admin-cred-type": "token"}
    assert forwarded_headers([("X-ZC-ProjectId", "1")]) == {"x-zc-projectid": "1"}


def test_trecho_minimo_que_sempre_falha_fica_de_fora():
    class Bad(FakeLLM):
        def chat_json(self, system, user, **kw):
            if "Extraia" in user and "PROBLEMA" in user:
                raise RuntimeError("timeout")
            return super().chat_json(system, user, **kw)
    llm = Bad()
    segs = [{"start": 0, "end": 5, "channel": "system", "text": "PROBLEMA " * 30},
            {"start": 600, "end": 605, "channel": "system", "text": "licenciamento " * 400}]
    out = an.analyze(llm, segs, {}, "Gustavo")
    assert out["topicos"] and out["estatisticas"]["trechos_nao_analisados"]


def test_filtros_de_alucinacao():
    from worker.transcribe import drop_repeats, _segment_rms
    assert is_hallucination("[Som de futebol]") and is_hallucination("(música)")
    assert not is_hallucination("Vamos falar do [PAM360] amanhã")
    segs = [Segment(i, i + 1, "system", "Eu vou te dar um abraço.") for i in range(5)] + [Segment(6, 7, "system", "Oi")]
    assert [s.text for s in drop_repeats(segs)] == ["Eu vou te dar um abraço.", "Oi"]
    audio = np.zeros(32000, np.float32); audio[16000:] = 0.2
    assert _segment_rms(audio, 0, 1) == 0.0 and _segment_rms(audio, 1, 2) > 0.1
