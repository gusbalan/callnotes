"""Modelo de linguagem local (llama.cpp via llama-cpp-python), roda na CPU."""
from __future__ import annotations

import gc
import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger(__name__)


class LocalLLM:
    def __init__(self, cfg: dict, model_path: Path):
        self.cfg = cfg["llm"]
        self.model_path = Path(model_path)
        self._llm = None
        self.stats: list[dict] = []   # tokens e tempo de cada chamada (para avaliação)

    @staticmethod
    def _threads(configured: int) -> tuple[int, int]:
        """Geração usa os núcleos físicos; leitura do prompt usa todos os lógicos."""
        logical = os.cpu_count() or 4
        if configured:
            return configured, max(configured, logical)
        try:
            import psutil
            physical = psutil.cpu_count(logical=False) or logical // 2
        except Exception:
            physical = logical // 2
        return max(1, physical), max(1, logical)

    def _get(self):
        if self._llm is None:
            from llama_cpp import Llama

            threads, threads_batch = self._threads(int(self.cfg["n_threads"]))
            log.info("Carregando modelo de linguagem %s (%d threads)", self.model_path.name, threads)
            self._llm = Llama(
                model_path=str(self.model_path),
                n_ctx=int(self.cfg["n_ctx"]),
                n_batch=512,
                n_threads=threads,
                n_threads_batch=threads_batch,
                n_gpu_layers=int(self.cfg["n_gpu_layers"]),
                flash_attn=True,
                verbose=False,
            )
        return self._llm

    def count_tokens(self, text: str) -> int:
        return len(self._get().tokenize(text.encode("utf-8"), add_bos=False))

    def chat(self, system: str, user: str, schema: dict | None = None,
             max_tokens: int = 1500, temperature: float | None = None):
        """Com `schema`, a saída é forçada por gramática a ser JSON válido."""
        kwargs = {}
        if schema:
            kwargs["response_format"] = {"type": "json_object", "schema": schema}
        llm = self._get()
        t0 = time.time()
        out = llm.create_chat_completion(
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            max_tokens=max_tokens,
            temperature=self.cfg["temperature"] if temperature is None else temperature,
            **kwargs,
        )
        usage = out.get("usage") or {}
        self.stats.append({"prompt": usage.get("prompt_tokens", 0),
                           "output": usage.get("completion_tokens", 0),
                           "seconds": round(time.time() - t0, 1)})
        text = out["choices"][0]["message"]["content"] or ""
        return json.loads(text) if schema else text.strip()

    def close(self) -> None:
        if self._llm is not None:
            try:
                self._llm.close()
            except Exception:
                pass
            self._llm = None
            gc.collect()
