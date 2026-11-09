import http.server
import json
import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from me_agent.api import CallNotesApi  # noqa: E402
from me_agent.recorder import to_mono_16k, write_wav  # noqa: E402
from me_agent.uploader import Uploader, read_session, write_session  # noqa: E402


class FakeServer:
    """Imita a API do CallNotes: registra chamadas e falha nas primeiras N tentativas."""

    def __init__(self, fail_first=0, key="mecn_ok"):
        self.calls, self.fail_left, self.key = [], fail_first, key
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _reply(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                outer.calls.append((method, self.path, self.headers.get("X-CallNotes-Agent-Key"), body[:4]))
                if self.headers.get("X-CallNotes-Agent-Key") != outer.key:
                    return self._reply(401, {"error": {"message": "chave"}})
                if outer.fail_left > 0 and "/chunks/" in self.path:
                    outer.fail_left -= 1
                    return self._reply(503, {"error": {"message": "indisponível"}})
                if self.path.endswith("/conversations"):
                    return self._reply(201, {"conversation": {"id": "conv1"}})
                return self._reply(200, {"ok": True, "user": {"email": "g@x"}})

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def do_PUT(self):
                self._handle("PUT")

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}"


def _session(tmp: Path, chunks: int, finished: bool) -> Path:
    d = tmp / "outbox" / "20261109-140000"
    d.mkdir(parents=True)
    write_session(d, {"conv_id": None, "platform": "Microsoft Teams", "started_at": "2026-11-09T17:00:00+00:00",
                      "channels": ["system", "mic"], "finished": finished, "chunks": chunks, "duration_sec": 65})
    for seq in range(chunks):
        for ch in ("system", "mic"):
            write_wav(d / f"{seq:05d}_{ch}.wav", np.zeros(16000, dtype=np.int16))
    return d


def _wait(cond, timeout=15):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.1)
    return False


def test_uploader_creates_conversation_uploads_and_finishes(tmp_path):
    srv = FakeServer(fail_first=1)
    d = _session(tmp_path, chunks=3, finished=True)
    up = Uploader(tmp_path / "outbox", lambda: CallNotesApi(srv.url, "mecn_ok"))
    assert _wait(lambda: not d.exists(), 30)
    up.stop_event.set()
    paths = [(m, p.split("?")[0]) for m, p, _k, _b in srv.calls]
    assert paths[0] == ("POST", "/server/callnotes_api/conversations")
    puts = [p for m, p, _k, b in srv.calls if m == "PUT"]
    assert len(set(puts)) == 6 and all("expect=system%2Cmic" in p or "expect=system,mic" in p for p in puts)
    assert all(b == b"RIFF" for m, _p, _k, b in srv.calls if m == "PUT")
    assert ("POST", "/server/callnotes_api/conversations/conv1/finish") in paths
    assert paths.index(("POST", "/server/callnotes_api/conversations/conv1/finish")) > max(
        i for i, (m, _p) in enumerate(paths) if m == "PUT")


def test_unfinished_session_keeps_folder_and_auth_error_is_reported(tmp_path):
    srv = FakeServer(key="outra")
    d = _session(tmp_path, chunks=1, finished=False)
    flagged = threading.Event()
    up = Uploader(tmp_path / "outbox", lambda: CallNotesApi(srv.url, "mecn_ruim"), on_auth_error=flagged.set)
    assert flagged.wait(10)
    up.stop_event.set()
    assert d.exists() and len(list(d.glob("*.wav"))) == 2 and read_session(d)["conv_id"] is None


def test_to_mono_16k_and_wav(tmp_path):
    stereo = (np.sin(np.linspace(0, 300, 48000 * 2)) * 10000).astype(np.int16).repeat(2)
    mono = to_mono_16k(stereo.tobytes(), 48000, 2)
    assert mono.dtype == np.int16 and len(mono) == 32000
    p = tmp_path / "x.wav"
    write_wav(p, mono)
    with wave.open(str(p)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getnframes()) == (16000, 1, 32000)


@pytest.mark.parametrize("title", ["Meet - abc-defg-hij - Google Chrome", "Zoho Meeting - Reunião - Edge"])
def test_detector_reused(title):
    from me_agent.detector import classify_browser_title
    assert classify_browser_title(title)
