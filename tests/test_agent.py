import copy
import threading
import time

import pytest

from callnotes import agent as agent_mod
from callnotes import output
from callnotes.config import DEFAULTS
from callnotes.detector import CallSignal


class FakeRecorder:
    def __init__(self, out_dir):
        self.out_dir = out_dir
        self.paused = False
        self.pauses = []
        self.buffers = {}
        self.duration_s = 0.0
        self.t0 = time.monotonic()

    def start(self):
        self.out_dir.mkdir(parents=True, exist_ok=True)

    @property
    def elapsed(self):
        return time.monotonic() - self.t0

    def levels(self):
        return {"mic": -30.0}

    def devices(self):
        return {}

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def stop(self):
        self.duration_s = self.elapsed
        return {}


class Ui:
    def __init__(self):
        self.events = []

    def push(self, event, *args):
        self.events.append((event, args))


@pytest.fixture
def agent(tmp_path, monkeypatch):
    cfg = copy.deepcopy(DEFAULTS)
    cfg["output"]["notes_dir"] = str(tmp_path / "atas")
    cfg["live"]["enabled"] = False
    cfg["detection"].update(end_grace_s=0, poll_interval_s=0.05)
    monkeypatch.setattr("callnotes.recorder.Recorder", FakeRecorder)
    from callnotes.hardware import Hardware
    monkeypatch.setattr("callnotes.hardware.detect", lambda *_a, **_k: Hardware("cpu", 4, 8, 16.0, []))

    def fake_pipeline(cfg, folder, paths, segments, transcriber, llm, convlog, progress):
        progress("Analisando a conversa")
        return output.update_ata(folder, status="pronta", titulo="Ata de teste")

    monkeypatch.setattr("callnotes.pipeline.run_pipeline", fake_pipeline)
    monkeypatch.setattr(agent_mod, "toast", lambda *a, **k: None)
    a = agent_mod.Agent(cfg)
    a.ui = Ui()
    a.transcriber = lambda: None
    return a


def test_popup_once_record_end_question_and_processing(agent):
    sig = CallSignal("Zoom", "Zoom")
    present = {"on": True}
    agent.detector.poll = lambda: {sig.key: sig} if present["on"] else {}

    agent._tick()
    agent._tick()                                     # call continua: não mostra o popup de novo
    assert [e for e, _ in agent.ui.events].count("popup_show") == 1
    agent.popup_answer(True)
    assert agent.active and agent.status()["state"] == "recording"
    agent._tick()
    assert [e for e, _ in agent.ui.events].count("popup_show") == 1   # nem depois de começar a gravar

    agent.pause()
    assert agent.status()["state"] == "paused"
    agent.resume()

    present["on"] = False                            # app da call soltou o microfone
    agent._tick()
    assert agent.status()["notice"] == "fim_detectado" and agent.active
    agent.answer_notice("fim_detectado", "ainda_nao")
    agent._tick()
    assert agent.status()["notice"] is None and agent.active          # "Ainda não" segura por 10 min

    agent.answer_notice("fim_detectado", "encerrar")
    for _ in range(100):
        if not agent.jobs:
            break
        time.sleep(0.05)
    folder = agent.notes_dir / next(iter(agent.notes_dir.iterdir())).name
    assert output.read_ata(folder)["status"] == "pronta"
    assert ("conversation_ready", (folder.name,)) in agent.ui.events


def test_ignored_call_is_not_asked_again(agent):
    sig = CallSignal("browser:chrome.exe", "Google Meet")
    agent.detector.poll = lambda: {sig.key: sig}
    agent._tick()
    agent.popup_answer(False, "clique")
    agent._tick()
    assert [e for e, _ in agent.ui.events].count("popup_show") == 1 and not agent.active


def test_interrupted_conversations_are_marked(agent):
    from datetime import datetime
    folder = output.new_conversation(agent.notes_dir, output.build_meta("Teams", "", datetime(2026, 11, 1, 9, 0)))
    agent._recover_interrupted()
    ata = output.read_ata(folder)
    assert ata["status"] == "erro" and "Reprocessar" in ata["erro"]
