import copy
import http.server
import threading

import pytest
import yaml

from callnotes import config, convlog, hardware, models
from callnotes.config import DEFAULTS

CFG = copy.deepcopy(DEFAULTS)


def test_migrate_from_v03(tmp_path):
    legacy, new = tmp_path / "CallNotes", tmp_path / "ManageEngine CallNotes"
    (legacy / "models" / "whisper" / "small").mkdir(parents=True)
    (legacy / "models" / "whisper" / "small" / "model.bin").write_bytes(b"x")
    (legacy / "models" / "llm").mkdir()
    (legacy / "models" / "llm" / "a.gguf.part").write_bytes(b"x")
    (legacy / "config.yaml").write_text(yaml.safe_dump(
        {"user": {"name": "Gus"}, "transcription": {"model": "small", "language": "pt"},
         "llm": {"model": "qwen3-4b", "n_ctx": 8192}}), encoding="utf-8")
    done = config.migrate_legacy(new, legacy)
    assert "config.yaml" in done and (new / "models" / "whisper" / "small" / "model.bin").exists()
    assert not (new / "models" / "llm" / "a.gguf.part").exists()        # download pela metade fica para trás
    cfg = yaml.safe_load((new / "config.yaml").read_text(encoding="utf-8"))
    assert cfg["user"]["name"] == "Gus" and "model" not in cfg["transcription"] and cfg["llm"] == {}
    assert config.migrate_legacy(new, legacy) == []                       # só uma vez


def test_public_config_has_no_personal_data():
    pub = config.public_config({**CFG, "_config_path": "x"})
    assert "user" not in pub and "email" not in pub and "_config_path" not in pub and "llm" in pub


def test_hardware_profiles():
    text = "Available devices:\n  Vulkan0: AMD Radeon RX 6600M (8176 MiB, 7378 MiB free)\n"
    gpus = hardware.parse_vulkan_devices(text)
    assert gpus[0].name == "AMD Radeon RX 6600M" and gpus[0].vram_mb == 8176 and gpus[0].free_mb == 7378
    ws = hardware.Hardware("Xeon", 10, 20, 31.9, gpus)
    assert hardware.profile(ws) == "gpu"                                  # GPU vence (4B na GPU é mais rápido)
    assert hardware.profile(hardware.Hardware("Xeon", 10, 20, 31.9, [])) == "workstation"
    assert hardware.profile(hardware.Hardware("i5", 4, 8, 16, gpus)) == "gpu"
    assert hardware.profile(hardware.Hardware("i5", 4, 8, 16, [])) == "notebook"
    assert ws.to_dict()["profile"] == "gpu"


def test_model_resolution(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "search_dirs", lambda: [tmp_path / "models"])
    monkeypatch.setattr(models, "download_dir", lambda: tmp_path / "models")
    monkeypatch.setattr(models, "_profile_models", lambda cfg: hardware.PROFILE_MODELS["notebook"])
    cfg = copy.deepcopy(CFG)
    assert models.whisper_name(cfg) == "small" and models.llm_name(cfg) == "qwen3-4b"
    pend = models.pending_downloads(cfg)
    assert any(f.dest.name == "model.bin" for f in pend) and any(f.dest.suffix == ".gguf" for f in pend)
    assert all(f.url.startswith("https://huggingface.co/") for f in pend)
    wdir = tmp_path / "models" / "whisper" / "small"
    wdir.mkdir(parents=True)
    (wdir / "model.bin").write_bytes(b"x")
    gguf = tmp_path / "models" / "llm" / models.LLM_MODELS["qwen3-4b"]["file"]
    gguf.parent.mkdir(parents=True)
    gguf.write_bytes(b"x")
    assert models.whisper_dir(cfg) == wdir and models.llm_path(cfg) == gguf
    assert models.pending_downloads(cfg) == []
    cfg["transcription"]["model"] = "large-v3-turbo"                       # escolha explícita vence o perfil
    assert models.whisper_name(cfg) == "large-v3-turbo" and models.whisper_dir(cfg) is None


@pytest.fixture
def file_server():
    payload = b"0123456789" * 50_000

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
    (dest.parent / "model.bin.part").write_bytes(payload[:123_456])
    seen = []
    assert models.download_file(models.ModelFile("m", f"{base}/model.bin", dest), lambda _l, d, t: seen.append((d, t)))
    assert dest.read_bytes() == payload and seen[-1] == (len(payload), len(payload))
    assert not models.download_file(models.ModelFile("o", f"{base}/missing.json", tmp_path / "x.json", optional=True))


def test_conversation_log(tmp_path):
    lg = convlog.ConvLog("2026-10-20_1530_teams", tmp_path)
    lg.environment(CFG)
    lg.info("ao_vivo", "Bloco transcrito", {"segmentos": 3})
    lg.count("blocos")
    try:
        raise ValueError("falhou de propósito")
    except ValueError as e:
        lg.error("analise", "Falha", e)
    lg.rename("2026-10-20_1530_teams-2")
    summary = lg.finish("erro")
    events = convlog.read_events(lg.dir)
    assert lg.dir.name == "2026-10-20_1530_teams-2" and summary.parent == lg.dir
    assert [e["etapa"] for e in events] == ["ambiente", "ao_vivo", "analise"]
    assert "user" not in events[0]["detalhes"]["config"]
    assert "falhou de propósito" in events[-1]["detalhes"]["exception"]["traceback"]
    assert lg.has_error and lg.counters == {"blocos": 1}
