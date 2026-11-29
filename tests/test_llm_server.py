import copy
import http.server
import json
import threading

import pytest

from callnotes.config import DEFAULTS
from callnotes.llm_server import LlamaServer, LLMError, gpu_layer_args, parse_json

CFG = copy.deepcopy(DEFAULTS)


class Handler(http.server.BaseHTTPRequestHandler):
    replies: list = []
    bodies: list = []

    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send({"status": "ok"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Handler.bodies.append((self.path, body))
        if self.path == "/tokenize":
            return self._send({"tokens": list(range(len(body["content"].split())))})
        content = Handler.replies.pop(0) if Handler.replies else "ok"
        self._send({"choices": [{"message": {"content": content}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                    "timings": {"prompt_per_second": 100.0, "predicted_per_second": 20.0}})


@pytest.fixture
def server(tmp_path):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Handler.replies, Handler.bodies = [], []
    llm = LlamaServer(CFG, tmp_path / "m.gguf", exe=tmp_path / "fake.exe", backend="cpu")
    llm.port = srv.server_port
    llm.start = lambda *a, **k: None            # o servidor falso já está de pé
    yield llm
    srv.shutdown()


def test_chat_with_schema_and_stats(server):
    Handler.replies = ['{"titulo": "X"}']
    schema = {"type": "object", "properties": {"titulo": {"type": "string"}}}
    assert server.chat("sys", "user", schema=schema, stage="partes") == {"titulo": "X"}
    path, body = Handler.bodies[-1]
    assert path == "/v1/chat/completions"
    assert body["response_format"]["json_schema"]["schema"] == schema
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    assert server.stats[-1] == {"etapa": "partes", "prompt": 10, "output": 5, "seconds": server.stats[-1]["seconds"],
                                "prompt_tps": 100.0, "gen_tps": 20.0}


def test_chat_json_retries_and_fails(server):
    Handler.replies = ["não é json", '{"a": 1}']
    assert server.chat_json("s", "u", schema={"type": "object"}, retries=1) == {"a": 1}
    Handler.replies = ["x", "y"]
    with pytest.raises(LLMError):
        server.chat_json("s", "u", schema={"type": "object"}, retries=1)


def test_text_and_tokens(server):
    Handler.replies = ["<think>hmm</think>Resposta final"]
    assert server.chat("s", "u") == "Resposta final"
    assert server.count_tokens("um dois três") == 3


def test_parse_json_tolerates_noise():
    assert parse_json('<think>x</think>```json\n{"a": "b}"}\n``` fim') == {"a": "b}"}
    assert parse_json("lixo [1, 2] fim") == [1, 2]
    with pytest.raises(ValueError):
        parse_json("sem json")


def test_gpu_layers(tmp_path):
    small = tmp_path / "small.gguf"
    small.write_bytes(b"x" * 1024)
    assert gpu_layer_args(small, "qwen3-4b", 8000, -1) == ["-ngl", "999"]
    assert gpu_layer_args(small, "qwen3-4b", None, -1) == ["-ngl", "0"]
    assert gpu_layer_args(small, "qwen3-4b", 8000, 20) == ["-ngl", "20"]
    big = tmp_path / "big.gguf"
    with open(big, "wb") as f:
        f.truncate(12 * 2**30)                  # arquivo esparso de 12 GB
    assert gpu_layer_args(big, "qwen3-30b-a3b", 8000, -1) == ["-ngl", "999", "--cpu-moe"]
    assert gpu_layer_args(big, "denso", 8000, -1)[0] == "-ngl"


def test_command_line(tmp_path):
    llm = LlamaServer(CFG, tmp_path / "m.gguf", exe=tmp_path / "llama-server.exe", backend="cpu")
    llm.port = 1234
    cmd = llm.command()
    assert cmd[0].endswith("llama-server.exe") and "--host" in cmd and cmd[cmd.index("--host") + 1] == "127.0.0.1"
    assert cmd[cmd.index("-ngl") + 1] == "0" and "--jinja" in cmd
