import json
from datetime import datetime

import numpy as np

from callnotes import detector as det
from callnotes import output
from callnotes.transcriber import (Segment, drop_repeats, is_hallucination, merge_channels, segment_rms,
                                   transcript_to_text)

ATA = {
    "titulo": "Alinhamento PAM360 — Parceiro Acme",
    "participantes": ["Gustavo", "Marina"],
    "visao_geral": "Call para alinhar a POC do PAM360 no cliente final.",
    "topicos": [{"titulo": "Escopo da POC", "inicio": "00:02:10", "resumo": "Definição do escopo.",
                 "pontos": [{"tipo": "acao", "tipo_label": "Item de ação", "descricao": "Enviar guia de instalação",
                             "responsavel": "Gustavo", "prazo": "sexta"}]}],
    "relevancia": {"itens_de_acao": [{"descricao": "Enviar guia de instalação", "responsavel": "Gustavo",
                                      "prazo": "sexta", "topico": "Escopo da POC"}],
                   "dores": [{"descricao": "Senhas em planilha", "responsavel": None, "prazo": None}]},
    "partes": [{"nome": "Marina", "lado": "Parceiro", "empresa": "Acme", "papel": None}],
    "falantes": {"1": "Marina"},
    "email": {"assunto": "Resumo da nossa conversa sobre a POC",
              "corpo": "Oi, Marina!\n\nValeu pela call.\n\nAbraço,\nGustavo"},
    "estatisticas": {},
}


def test_echo_removed_and_order():
    system = [Segment(10, 14, "system", "A gente precisa de 300 licenças até março")]
    mic = [Segment(10.4, 14.2, "mic", "a gente precisa de 300 licenças ate marco"),
           Segment(2, 5, "mic", "Bom dia, pessoal")]
    assert [s.text for s in merge_channels(mic, system)] == ["Bom dia, pessoal",
                                                            "A gente precisa de 300 licenças até março"]


def test_distinct_speech_kept():
    system = [Segment(10, 14, "system", "Qual o prazo da proposta?")]
    mic = [Segment(14.5, 17, "mic", "Envio a proposta até sexta-feira")]
    assert len(merge_channels(mic, system)) == 2


def test_hallucination_filters():
    assert is_hallucination("Legendas pela comunidade Amara.org")
    assert is_hallucination("[Som de futebol]") and is_hallucination("(música)")
    assert not is_hallucination("Vamos falar do [PAM360] amanhã")
    segs = [Segment(i, i + 1, "system", "Eu vou te dar um abraço.") for i in range(5)] + [Segment(6, 7, "system", "Oi")]
    assert [s.text for s in drop_repeats(segs)] == ["Eu vou te dar um abraço.", "Oi"]
    audio = np.zeros(32000, np.float32)
    audio[16000:] = 0.2
    assert segment_rms(audio, 0, 1) == 0.0 and segment_rms(audio, 1, 2) > 0.1


def test_transcript_format_with_names():
    segs = [Segment(3725, 3730, "mic", "Oi"), Segment(3731, 3733, "system", "Olá")]
    assert transcript_to_text(segs, "Gustavo") == "[01:02:05] Gustavo: Oi\n[01:02:11] Participantes: Olá"
    assert transcript_to_text(segs, "Gustavo", {1: "Marina"}).endswith("Marina: Olá")


def test_browser_titles():
    assert det.classify_browser_title("Meet - abc-defg-hij - Google Chrome") == "Google Meet"
    assert det.classify_browser_title("Zoho Meeting - Reunião semanal - Microsoft Edge") == "Zoho Meeting"
    assert det.classify_browser_title("Chamada | Microsoft Teams - Edge") == "Microsoft Teams (web)"
    assert det.classify_browser_title("Meeting notes - Google Docs") is None


def test_signal_combination():
    A, I, U = det.ACTIVE, det.INACTIVE, det.UNKNOWN
    assert det.evaluate(A, A, A) and det.evaluate(A, U, U) and det.evaluate(A, A, U)
    assert not det.evaluate(A, I, A)        # ditado por voz: mic sem áudio tocando
    assert not det.evaluate(A, A, I)        # gravador local: sem UDP
    assert not det.evaluate(I, A, A)        # microfone é obrigatório


def test_detector_candidates_and_confirmation():
    d = det.Detector({"detection": {"ignore_processes": ["callnotes.exe"]}})
    entries = [r"C:#Users#x#AppData#Local#Microsoft#Teams#ms-teams.exe", r"C:#Program Files#CallNotes#callnotes.exe",
               "MSTeams_8wekyb3d8bbwe", "Zoom.Zoom_xyz"]
    cands = d.candidates(entries)
    assert sorted(c.platform for c in cands) == ["Microsoft Teams", "Zoom"]
    d.confirm(cands, outputs={"ms-teams.exe"}, udp={"ms-teams.exe", "zoom.exe"})
    by = {c.platform: c for c in cands}
    assert by["Microsoft Teams"].is_call and not by["Zoom"].is_call      # Zoom sem áudio tocando
    assert by["Zoom"].to_dict()["saida_de_audio"] == det.INACTIVE
    unknown = d.confirm(d.candidates(entries), outputs=None, udp=None)  # sinais indisponíveis não bloqueiam
    assert all(c.is_call for c in unknown)


def test_conversation_lifecycle(tmp_path):
    meta = output.build_meta("Microsoft Teams", "", datetime(2026, 10, 20, 15, 30), 1800)
    folder = output.new_conversation(tmp_path, meta)
    again = output.new_conversation(tmp_path, meta)
    assert folder.name == "2026-10-20_1530_microsoft-teams" and again.name.endswith("-2")
    assert output.read_ata(folder)["status"] == "gravando"

    segs = [Segment(0, 2, "mic", "Oi Marina"), Segment(3, 5, "system", "Oi Gustavo")]
    output.save_segments(folder, segs, "Gustavo")
    output.save_notes(folder, "preço!")
    output.update_ata(folder, titulo="Novo título", titulo_editado=True)
    ata = output.save_analysis(folder, json.loads(json.dumps(ATA)), segs, "Gustavo")
    assert ata["status"] == "pronta" and ata["titulo"] == "Novo título"     # renomeado pelo usuário vence
    assert ata["meta"]["platform"] == "Microsoft Teams"
    md = (folder / "ata.md").read_text(encoding="utf-8")
    for section in ("## Visão geral", "## Itens de ação", "## Dores mencionadas", "## Partes envolvidas",
                    "## Assuntos da conversa", "## E-mail de follow-up", "## Transcrição completa"):
        assert section in md
    assert "**Gustavo** · prazo: sexta" in md and "Marina: Oi Gustavo" in md
    assert output.load_notes(folder) == "preço!"
    assert [s.text for s in output.load_segments(folder)] == ["Oi Marina", "Oi Gustavo"]


def test_update_email_persists_edits(tmp_path):
    meta = output.build_meta("Zoom", "", datetime(2026, 10, 20, 9, 0), 600)
    folder = output.new_conversation(tmp_path, meta)
    output.save_analysis(folder, json.loads(json.dumps(ATA)), [Segment(0, 1, "mic", "oi")], "Gustavo")
    output.update_email(folder, para="marina@acme.com", assunto="Novo assunto", corpo="Texto editado")
    ata = output.read_ata(folder)
    assert ata["email"] == {"assunto": "Novo assunto", "corpo": "Texto editado", "para": "marina@acme.com"}
    md = (folder / "ata.md").read_text(encoding="utf-8")
    assert "Texto editado" in md and "Valeu pela call" not in md
    assert md.count("## E-mail de follow-up") == 1 and "## Transcrição completa" in md
    assert (folder / "email.txt").read_text(encoding="utf-8").startswith("Para: marina@acme.com")


def test_slugify():
    assert output.slugify("Reunião: PAM360 & ADAudit!") == "reuniao-pam360-adaudit"
