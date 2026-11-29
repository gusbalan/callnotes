"""Modelo de linguagem local via `llama-server.exe` (binário oficial do llama.cpp).

- Roda como processo filho, ouvindo só em 127.0.0.1 numa porta livre.
- Build Vulkan (GPU AMD/Intel/NVIDIA) quando há GPU; senão o build de CPU (AVX2).
- Saída JSON forçada por schema (`response_format.json_schema`).
- Se o processo travar ou morrer, é reiniciado; se o app fechar, morre junto (job object).

A interface (`chat`, `chat_json`, `count_tokens`, `close`, `stats`) é a mesma usada pelos
testes com um LLM simulado.
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import LOGS_DIR

log = logging.getLogger(__name__)

CHARS_PER_TOKEN = 3.6


class LLMError(RuntimeError):
    pass


def parse_json(text: str):
    """Extrai o primeiro objeto/array JSON da resposta (tolera ```json e texto ao redor)."""
    t = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    t = re.sub(r"```(?:json)?", "", t).strip()
    for opener, closer in (("{", "}"), ("[", "]")):
        start = t.find(opener)
        if start == -1:
            continue
        depth, in_str, esc = 0, False, False
        for i in range(start, len(t)):
            ch = t[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    return json.loads(t[start:i + 1])
    raise ValueError("Nenhum JSON encontrado na resposta do modelo")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def gpu_layer_args(model_path: Path, model_key: str, vram_mb: int | None, n_gpu_layers: int) -> list[str]:
    """Quantas camadas vão para a GPU.

    - modelo cabe em ~85% da VRAM: tudo na GPU;
    - MoE (ex.: Qwen3-30B-A3B) maior que a VRAM: atenção na GPU e especialistas na RAM
      (`--cpu-moe`), que é o arranjo mais rápido nesse caso;
    - denso maior que a VRAM: proporção das camadas.
    """
    if n_gpu_layers >= 0:
        return ["-ngl", str(n_gpu_layers)]
    if not vram_mb:
        return ["-ngl", "0"]
    size_mb = Path(model_path).stat().st_size / 2**20 if Path(model_path).exists() else 0
    if size_mb and size_mb < vram_mb * 0.85:
        return ["-ngl", "999"]
    if "a3b" in model_key.lower() or "moe" in model_key.lower():
        return ["-ngl", "999", "--cpu-moe"]
    frac = max(0.0, min(1.0, vram_mb * 0.8 / size_mb)) if size_mb else 0
    return ["-ngl", str(int(frac * 48))]


class LlamaServer:
    def __init__(self, cfg: dict, model_path: Path, model_key: str = "", exe: Path | None = None,
                 backend: str | None = None, vram_mb: int | None = None, convlog=None):
        self.cfg = cfg["llm"]
        self.model_path = Path(model_path)
        self.model_key = model_key or self.model_path.stem
        self.exe = exe
        self.backend = backend
        self.vram_mb = vram_mb
        self.convlog = convlog
        self.proc: subprocess.Popen | None = None
        self.port = 0
        self.stats: list[dict] = []
        self._lock = threading.Lock()
        self._job = None

    # --------------------------------------------------------------- processo
    def _resolve(self) -> None:
        from . import hardware, models

        if self.exe:
            return
        wanted = (self.cfg.get("backend") or "auto").lower()
        vulkan = models.llama_server_exe("vulkan")
        cpu = models.llama_server_exe("cpu")
        gpu = None
        if wanted in ("auto", "vulkan") and vulkan:
            gpu = hardware.detect(str(vulkan)).best_gpu
        if gpu and wanted != "cpu":
            self.exe, self.backend, self.vram_mb = vulkan, "vulkan", gpu.free_mb or gpu.vram_mb
        elif cpu:
            self.exe, self.backend, self.vram_mb = cpu, "cpu", None
        else:
            raise LLMError("llama-server.exe não encontrado (pasta bin\\llama). Reinstale o CallNotes.")

    def command(self) -> list[str]:
        import psutil

        threads = int(self.cfg.get("n_threads") or 0) or (psutil.cpu_count(logical=False) or 4)
        args = [str(self.exe), "-m", str(self.model_path), "--host", "127.0.0.1", "--port", str(self.port),
                "-c", str(int(self.cfg.get("n_ctx", 16384))), "-t", str(threads),
                "--threads-batch", str(os.cpu_count() or threads), "--parallel", "1",
                # medido no llama-server (RX 6600M, Vulkan): flash attention ligada é mais rápida
                # (leitura 263 x 175 tok/s, geração 55 x 39 tok/s); "auto" deixa o llama.cpp decidir
                "--jinja", "--no-webui", "-fa", str(self.cfg.get("flash_attn") or "auto")]
        if self.backend == "vulkan":
            args += gpu_layer_args(self.model_path, self.model_key, self.vram_mb,
                                   int(self.cfg.get("n_gpu_layers", -1)))
        else:
            args += ["-ngl", "0"]
        return args

    def _attach_job(self) -> None:
        """Garante que o llama-server morre se o CallNotes fechar ou travar."""
        try:
            import win32api
            import win32con
            import win32job

            self._job = win32job.CreateJobObject(None, "")
            info = win32job.QueryInformationJobObject(self._job, win32job.JobObjectExtendedLimitInformation)
            info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(self._job, win32job.JobObjectExtendedLimitInformation, info)
            h = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False,
                                     self.proc.pid)
            win32job.AssignProcessToJobObject(self._job, h)
        except Exception:
            log.debug("Job object indisponível", exc_info=True)

    def start(self, timeout_s: float = 600) -> None:
        with self._lock:
            if self.proc and self.proc.poll() is None:
                return
            self._resolve()
            self.port = _free_port()
            (LOGS_DIR / "_app").mkdir(parents=True, exist_ok=True)
            logf = open(LOGS_DIR / "_app" / "llama-server.log", "ab")
            cmd = self.command()
            log.info("Iniciando llama-server (%s): %s", self.backend, " ".join(cmd[1:]))
            t0 = time.monotonic()
            self.proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self._attach_job()
            while time.monotonic() - t0 < timeout_s:
                if self.proc.poll() is not None:
                    raise LLMError(f"llama-server encerrou ao carregar o modelo (código {self.proc.returncode}). "
                                   f"Veja logs\\_app\\llama-server.log")
                try:
                    with urllib.request.urlopen(f"{self.base}/health", timeout=5) as r:
                        if r.status == 200:
                            break
                except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
                    pass
                time.sleep(0.5)
            else:
                self._kill()
                raise LLMError("llama-server não ficou pronto a tempo")
            secs = round(time.monotonic() - t0, 1)
            log.info("Modelo carregado em %.1fs", secs)
            if self.convlog:
                self.convlog.info("llm", "Modelo carregado", {"backend": self.backend, "modelo": self.model_key,
                                                              "segundos": secs, "args": cmd[1:]})

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _kill(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None

    def close(self) -> None:
        with self._lock:
            self._kill()
            self._job = None

    # --------------------------------------------------------------- HTTP
    def _post(self, path: str, body: dict, timeout: float) -> dict:
        self.start()
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise LLMError(f"llama-server respondeu {e.code}: {e.read()[:500]!r}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            # travou ou morreu: reinicia para a próxima chamada
            log.warning("llama-server sem resposta (%s); reiniciando", e)
            self.close()
            raise LLMError(f"llama-server sem resposta: {e}") from e

    def count_tokens(self, text: str) -> int:
        try:
            return len(self._post("/tokenize", {"content": text}, 60).get("tokens") or [])
        except LLMError:
            return int(len(text) / CHARS_PER_TOKEN) + 1

    def chat(self, system: str, user: str, schema: dict | None = None, max_tokens: int = 1500,
             temperature: float | None = None, stage: str = "llm"):
        body = {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "max_tokens": max_tokens, "cache_prompt": True,
                "temperature": self.cfg.get("temperature", 0.2) if temperature is None else temperature}
        if schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "saida", "schema": schema}}
        t0 = time.monotonic()
        out = self._post("/v1/chat/completions", body, float(self.cfg.get("timeout_s", 600)))
        usage = out.get("usage") or {}
        timings = out.get("timings") or {}
        stat = {"etapa": stage, "prompt": usage.get("prompt_tokens", 0), "output": usage.get("completion_tokens", 0),
                "seconds": round(time.monotonic() - t0, 1),
                "prompt_tps": round(timings.get("prompt_per_second", 0), 1),
                "gen_tps": round(timings.get("predicted_per_second", 0), 1)}
        self.stats.append(stat)
        if self.convlog:
            self.convlog.info("llm", "Chamada ao modelo", stat)
        text = (out["choices"][0]["message"].get("content") or "").strip()
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        if schema:
            try:
                return json.loads(text)
            except ValueError as e:
                raise ValueError(f"JSON inválido do modelo: {text[:200]}") from e
        return text

    def chat_json(self, system: str, user: str, schema: dict | None = None, retries: int = 1,
                  max_tokens: int = 2000, stage: str = "llm", **_kw):
        last: Exception | None = None
        for attempt in range(retries + 1):
            try:
                if schema:
                    return self.chat(system, user, schema=schema, max_tokens=max_tokens,
                                     temperature=None if attempt == 0 else 0.5, stage=stage)
                return parse_json(self.chat(system, user, max_tokens=max_tokens, stage=stage))
            except (ValueError, LLMError) as e:
                last = e
                if self.convlog:
                    self.convlog.warn("llm", f"Tentativa {attempt + 1} falhou", {"erro": str(e)[:300]})
        raise LLMError(f"O modelo não devolveu JSON válido: {last}")
