import json
from datetime import datetime

from callnotes.detector import classify_browser_title
from callnotes.output import render_markdown, save_note, slugify, update_email
from callnotes.pipeline import build_meta
from callnotes.transcriber import Segment, is_hallucination, merge_channels, transcript_to_text

ATA = {
    "titulo": "Alinhamento PAM360 — Parceiro Acme",
    "participantes": ["Gustavo", "Marina (Acme)"],
    "visao_geral": "Call para alinhar a POC do PAM360 no cliente final.",
    "topicos": [{
        "titulo": "Escopo da POC", "inicio": "00:02:10", "resumo": "Definição do escopo.",
        "pontos": [
            {"descricao": "Cliente tem 300 contas privilegiadas", "categoria": "Visão geral"},
            {"descricao": "Enviar guia de instalação", "categoria": "Item de ação",
             "responsavel": "Gustavo", "prazo": "sexta"},
            {"descricao": "Kick-off da POC", "categoria": "Próximo passo",
             "responsavel": None, "prazo": "semana que vem"},
        ]}],
    "itens_de_acao": [{"descricao": "Enviar guia de instalação", "responsavel": "Gustavo",
                       "prazo": "sexta", "topico": "Escopo da POC"}],
    "proximos_passos": [{"descricao": "Kick-off da POC", "responsavel": None,
                         "prazo": "semana que vem", "topico": "Escopo da POC"}],
    "email": {"assunto": "Resumo da nossa conversa sobre a POC",
              "corpo": "Oi, Marina!\n\nValeu pela call.\n\nAbraço,\nGustavo"},
}


def test_echo_removed_and_order():
    system = [Segment(10, 14, "Participantes", "A gente precisa de 300 licenças até março")]
    mic = [Segment(10.4, 14.2, "Gustavo", "a gente precisa de 300 licenças ate marco"),
           Segment(2, 5, "Gustavo", "Bom dia, pessoal")]
    merged = merge_channels(mic, system)
    assert [s.text for s in merged] == ["Bom dia, pessoal", "A gente precisa de 300 licenças até março"]


def test_distinct_speech_kept():
    system = [Segment(10, 14, "Participantes", "Qual o prazo da proposta?")]
    mic = [Segment(14.5, 17, "Gustavo", "Envio a proposta até sexta-feira")]
    assert len(merge_channels(mic, system)) == 2


def test_hallucination_filter():
    assert is_hallucination("Legendas pela comunidade Amara.org")
    assert not is_hallucination("Vamos fechar a proposta")


def test_transcript_format():
    txt = transcript_to_text([Segment(3725, 3730, "Gustavo", "Oi")])
    assert txt == "[01:02:05] Gustavo: Oi"


def test_browser_titles():
    assert classify_browser_title("Meet - abc-defg-hij - Google Chrome") == "Google Meet"
    assert classify_browser_title("Zoho Meeting - Reunião semanal - Microsoft Edge") == "Zoho Meeting"
    assert classify_browser_title("Chamada | Microsoft Teams - Edge") == "Microsoft Teams (web)"
    assert classify_browser_title("Meeting notes - Google Docs") is None


def test_render_and_save(tmp_path):
    meta = build_meta("Microsoft Teams", "", "Acme", datetime(2026, 10, 20, 15, 30), 1800)
    segs = [Segment(0, 2, "Gustavo", "Oi Marina")]
    md = render_markdown(ATA, meta, segs)
    for section in ("## Visão geral", "## Itens de ação", "## Próximos passos",
                    "## Discussão por tópico", "## E-mail de follow-up", "## Transcrição completa"):
        assert section in md
    assert "✅ Item de ação" in md and "**Gustavo** · prazo: sexta" in md
    folder = save_note(ATA, meta, segs, tmp_path)
    assert folder.name.startswith("2026-10-20_1530_alinhamento-pam360")
    assert json.loads((folder / "ata.json").read_text(encoding="utf-8"))["titulo"] == ATA["titulo"]
    assert (folder / "email.txt").read_text(encoding="utf-8").startswith("Assunto:")


def test_update_email_persists_edits(tmp_path):
    meta = build_meta("Zoom", "", "", datetime(2026, 10, 20, 9, 0), 600)
    folder = save_note(ATA, meta, [Segment(0, 1, "Gustavo", "oi")], tmp_path)
    update_email(folder, para="marina@acme.com", assunto="Novo assunto", corpo="Texto editado")
    ata = json.loads((folder / "ata.json").read_text(encoding="utf-8"))
    assert ata["email"] == {"assunto": "Novo assunto", "corpo": "Texto editado", "para": "marina@acme.com"}
    md = (folder / "ata.md").read_text(encoding="utf-8")
    assert "Texto editado" in md and "Valeu pela call" not in md
    assert md.count("## E-mail de follow-up") == 1 and "## Transcrição completa" in md
    assert (folder / "email.txt").read_text(encoding="utf-8").startswith("Para: marina@acme.com")


def test_slugify():
    assert slugify("Reunião: PAM360 & ADAudit!") == "reuniao-pam360-adaudit"
