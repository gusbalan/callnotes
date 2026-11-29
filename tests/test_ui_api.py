import copy
import json
from datetime import datetime
from pathlib import Path

import pytest

from callnotes import output
from callnotes.config import DEFAULTS
from callnotes.transcriber import Segment
from callnotes.ui import Api

from test_core import ATA


class FakeAgent:
    def __init__(self, notes_dir: Path):
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["output"]["notes_dir"] = str(notes_dir)
        self.notes_dir = notes_dir
        self.det = self.cfg["detection"]
        self.jobs, self.active = {}, None
        self.calls = []

    def status(self):
        return {"state": "idle", "jobs": [], "notice": None}

    def reprocess(self, folder):
        self.calls.append(("reprocess", folder.name))

    def record_now(self):
        self.calls.append(("record",))
        return True


@pytest.fixture
def api(tmp_path):
    agent = FakeAgent(tmp_path)
    return Api(agent, None), agent, tmp_path


def _conv(base, title="Demo"):
    folder = output.new_conversation(base, output.build_meta("Zoom", "", datetime(2026, 11, 2, 10, 0), 900))
    segs = [Segment(1, 3, "mic", "Oi Marina"), Segment(4, 6, "system", "Oi Gustavo, tudo bem?")]
    output.save_segments(folder, segs, "Gustavo")
    output.save_analysis(folder, {**json.loads(json.dumps(ATA)), "titulo": title}, segs, "Gustavo")
    return folder


def test_list_get_and_edit(api):
    a, agent, base = api
    folder = _conv(base)
    (item,) = a.list_conversations()
    assert item["id"] == folder.name and item["status"] == "pronta" and item["title"] == "Demo"
    d = a.get_conversation(folder.name)
    assert d["analysis"]["relevancia"]["itens_de_acao"] and len(d["segments"]) == 2
    assert d["conversation"]["platform"] == "Zoom" and d["user_label"] == "Gustavo" and not d["active"]

    assert a.rename(folder.name, "  Novo nome  ") and a.get_conversation(folder.name)["conversation"]["title"] == "Novo nome"
    a.save_email(folder.name, "x@acme.com", "Assunto", "Corpo")
    assert output.read_ata(folder)["email"]["para"] == "x@acme.com"
    a.save_notes(folder.name, "anotação")
    assert a.get_conversation(folder.name)["notes"] == "anotação"
    assert a.search("marina") == [folder.name] and a.search("inexistente") == []
    a.reprocess(folder.name)
    assert agent.calls == [("reprocess", folder.name)]


def test_live_conversation_without_analysis(api):
    a, _agent, base = api
    folder = output.new_conversation(base, output.build_meta("Teams", "", datetime(2026, 11, 2, 11, 0)))
    d = a.get_conversation(folder.name)
    assert d["analysis"] is None and d["conversation"]["status"] == "gravando" and d["segments"] == []


def test_v03_ata_is_adapted(api):
    a, _agent, base = api
    folder = base / "2026-09-01_1015_antiga"
    folder.mkdir()
    (folder / "ata.json").write_text(json.dumps({"titulo": "Antiga", "topicos": [], "itens_de_acao": [
        {"descricao": "Enviar proposta", "responsavel": "Gustavo", "prazo": None}], "proximos_passos": []}),
        encoding="utf-8")
    d = a.get_conversation(folder.name)
    assert d["analysis"]["relevancia"]["itens_de_acao"][0]["descricao"] == "Enviar proposta"


def test_rejects_paths_outside_notes_dir(api):
    a, _agent, _base = api
    with pytest.raises(FileNotFoundError):
        a.get_conversation("..")
    with pytest.raises(FileNotFoundError):
        a.delete("C:\\Windows")


def test_cannot_delete_while_processing(api):
    a, agent, base = api
    folder = _conv(base)
    agent.jobs[folder.name] = {"stage": "Analisando"}
    with pytest.raises(RuntimeError):
        a.delete(folder.name)
    agent.jobs.clear()
    assert a.delete(folder.name) and a.list_conversations() == []
