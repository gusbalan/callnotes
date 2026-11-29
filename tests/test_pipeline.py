import copy
from datetime import datetime

import pytest

from callnotes import output, pipeline
from callnotes.config import DEFAULTS
from callnotes.convlog import ConvLog, read_events
from callnotes.transcriber import Segment

from test_analysis import FakeLLM

CFG = copy.deepcopy(DEFAULTS)


class ClosingLLM(FakeLLM):
    def __init__(self):
        super().__init__()
        self.closed = False
        self.stats = [{"etapa": "topicos", "seconds": 1.0}]

    def close(self):
        self.closed = True


def test_pipeline_with_live_segments(tmp_path):
    folder = output.new_conversation(tmp_path / "notas", output.build_meta("Teams", "", datetime(2026, 11, 3, 10, 0)))
    output.save_notes(folder, "Prioridade: preço")
    segs = [Segment(45, 58, "system", "A Horizonte tem 300 contas privilegiadas."),
            Segment(62, 70, "mic", "Te mando o guia até sexta.")]
    lg = ConvLog(folder.name, tmp_path / "logs")
    stages = []
    llm = ClosingLLM()
    ata = pipeline.run_pipeline(CFG, folder, segments=segs, llm=llm, convlog=lg, progress=stages.append)
    assert ata["status"] == "pronta" and ata["titulo"] == "POC PAM360 — Acme"
    assert ata["estatisticas"]["chamadas_llm"] == llm.stats and not llm.closed   # quem passou o LLM fecha
    assert "Prioridade: preço" in llm.calls[0][1]
    assert stages[0] == "Carregando o modelo de IA" and stages[-1] == "Escrevendo o e-mail"
    assert (folder / "ata.md").exists() and output.load_segments(folder)[1].text == "Te mando o guia até sexta."
    assert {e["etapa"] for e in read_events(lg.dir)} >= {"transcricao", "etapa", "analise"}


def test_pipeline_without_speech(tmp_path):
    folder = output.new_conversation(tmp_path, output.build_meta("Zoom", "", datetime(2026, 11, 3, 11, 0)))
    with pytest.raises(pipeline.NoSpeechError):
        pipeline.run_pipeline(CFG, folder, segments=[], llm=ClosingLLM())


def test_reprocess_uses_saved_transcript(tmp_path):
    folder = output.new_conversation(tmp_path, output.build_meta("Zoom", "", datetime(2026, 11, 3, 12, 0)))
    output.save_segments(folder, [Segment(1, 3, "system", "Precisamos de 300 licenças do PAM360.")], "Gustavo")
    ata = pipeline.reprocess(CFG, folder, llm=ClosingLLM())
    assert ata["status"] == "pronta" and ata["relevancia"]["dores"]
