"""Modelo de linguagem local (llama.cpp via llama-cpp-python), roda na CPU."""
from __future__ import annotations

import gc
import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)


class LocalLLM:
    def __init__(self, cfg: dict, model_path: Path):
        self.cfg = cfg["llm"]
        self.model_path = Path(model_path)
        self._llm = None

    def _get(self):
        if self._llm is None:
            from llama_cpp import Llama

            log.info("Carregando modelo de linguagem %s", self.model_path.name)
            self._llm = Llama(
                model_path=str(self.model_path),
                n_ctx=int(self.cfg["n_ctx"]),
                n_threads=int(self.cfg["n_threads"]) or None,
                n_gpu_layers=int(self.cfg["n_gpu_layers"]),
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
        out = self._get().create_chat_completion(
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            max_tokens=max_tokens,
            temperature=self.cfg["temperature"] if temperature is None else temperature,
            **kwargs,
        )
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
