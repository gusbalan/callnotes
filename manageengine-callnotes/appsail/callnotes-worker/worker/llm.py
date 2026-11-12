"""Cliente do LLM do Catalyst QuickML (LLM Serving, ex.: GLM-4.7-Flash).

Configuração (variáveis de ambiente do AppSail):
  LLM_ENDPOINT_URL   Endpoint URL (QuickML > Endpoints > endpoint > Overview > Connection Details)
  LLM_ENDPOINT_KEY   x-quickml-endpoint-key (mesma tela, "Required Headers")
  LLM_ORG_ID   ID da organização (cabeçalho CATALYST-ORG)
  LLM_ENVIRONMENT      ambiente do projeto (cabeçalho Environment), padrão Development
  LLM_BODY_STYLE    "prompt" ({"prompt": ...}, formato do LLM Serving — padrão) | "chat" (messages)

Contrato do endpoint (console do Catalyst):
  POST <url>  {"prompt": "..."}  ->  {"data": [{"data": "<resposta>"}], "usage": {...}, "model": "..."}
Temperatura, máximo de tokens e instruções ficam na configuração salva do endpoint.

A autenticação usa o token de administrador do projeto que o SDK recebe.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time

from zcatalyst_sdk._http_client import AuthorizedHttpClient
from zcatalyst_sdk._constants import CredentialUser

log = logging.getLogger(__name__)

LLM_URL = os.environ.get("LLM_ENDPOINT_URL", "").strip()
LLM_KEY = os.environ.get("LLM_ENDPOINT_KEY", "").strip()
ORG_ID = os.environ.get("LLM_ORG_ID", "").strip()
LLM_ENVIRONMENT = os.environ.get("LLM_ENVIRONMENT", "Development").strip()
BODY_STYLE = os.environ.get("LLM_BODY_STYLE", "prompt").strip().lower()
MAX_TOKENS = int(os.environ.get("LLM_MAX_TOKENS", "4096"))
# Texto anexado ao fim de cada prompt (ex.: "/nothink" desliga o raciocínio de modelos GLM/Qwen).
PROMPT_SUFFIX = os.environ.get("LLM_PROMPT_SUFFIX", "")


class LLMError(RuntimeError):
    pass


def _strip_reasoning(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()


def _extract_text(data) -> str:
    """Aceita os formatos de resposta documentados (OpenAI-like e QuickML)."""
    if isinstance(data, str):
        return data
    if not isinstance(data, dict):
        return json.dumps(data, ensure_ascii=False)
    items = data.get("data")
    if isinstance(items, list) and items:          # formato do LLM Serving do QuickML
        first = items[0]
        if isinstance(first, dict) and isinstance(first.get("data"), str):
            return first["data"]
        if isinstance(first, str):
            return first
    for container in (data, data.get("data") if isinstance(data.get("data"), dict) else None):
        if not container:
            continue
        choices = container.get("choices")
        if choices:
            msg = choices[0].get("message") or {}
            return msg.get("content") or choices[0].get("text") or ""
        result = container.get("result")
        if isinstance(result, list) and result:
            item = result[0]
            return item.get("content") if isinstance(item, dict) else str(item)
        if isinstance(result, str):
            return result
        for k in ("response", "output", "content", "answer", "generated_text"):
            if isinstance(container.get(k), str):
                return container[k]
    raise LLMError(f"Formato de resposta do LLM não reconhecido: {json.dumps(data)[:500]}")


class LLMClient:
    def __init__(self, app, joblog=None):
        if not LLM_URL:
            raise LLMError("LLM_ENDPOINT_URL não configurada no AppSail (endpoint do LLM do QuickML).")
        self.http = AuthorizedHttpClient(app)
        self.joblog = joblog
        self.calls: list[dict] = []

    def _body(self, system: str, user: str, max_tokens: int, temperature: float, suffix: str | None = None) -> dict:
        suffix = PROMPT_SUFFIX if suffix is None else suffix
        if BODY_STYLE == "prompt":
            return {"prompt": f"{system}\n\n{user}" + (f"\n\n{suffix}" if suffix else "")}
        return {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "max_tokens": max_tokens, "temperature": temperature}

    def chat(self, system: str, user: str, *, max_tokens: int = MAX_TOKENS, temperature: float = 0.2,
             retries: int = 2, suffix: str | None = None) -> str:
        headers = {"Content-Type": "application/json"}
        if LLM_KEY:
            headers["X-QUICKML-ENDPOINT-KEY"] = LLM_KEY
        if ORG_ID:
            headers["CATALYST-ORG"] = ORG_ID
        if LLM_ENVIRONMENT:
            headers["Environment"] = LLM_ENVIRONMENT
        body = self._body(system, user, max_tokens, temperature, suffix)
        last: Exception | None = None
        for attempt in range(retries + 1):
            t0 = time.monotonic()
            try:
                resp = self.http.request("POST", url=LLM_URL, user=CredentialUser.ADMIN,
                                         catalyst_service=None, external=True, json=body,
                                         headers=dict(headers), timeout=300)
                payload = resp.response_json
                text = _strip_reasoning(_extract_text(payload))
                usage = payload.get("usage") if isinstance(payload, dict) else None
                self.calls.append({"seconds": round(time.monotonic() - t0, 1), "prompt_chars": len(user),
                                   "output_chars": len(text), "usage": usage})
                return text
            except Exception as e:  # noqa: BLE001
                last = e
                elapsed = time.monotonic() - t0
                if elapsed >= 45:
                    # o LLM Serving corta em ~60 s: repetir o mesmo pedido não adianta (quem chama divide o trecho)
                    if self.joblog:
                        self.joblog.warn(f"LLM excedeu o tempo ({elapsed:.0f} s)", {"error": str(e)[:500]})
                    raise LLMError(f"LLM excedeu o tempo limite ({elapsed:.0f} s): {e}") from e
                if self.joblog:
                    self.joblog.warn(f"Chamada ao LLM falhou (tentativa {attempt + 1})",
                                     {"error": str(e)[:1500], "style": BODY_STYLE})
                if attempt < retries:
                    time.sleep(5 * (attempt + 1))   # LLM_CALL_FAILED imediato costuma ser limite de taxa
        raise LLMError(f"LLM indisponível após {retries + 1} tentativas: {last}")

    def chat_json(self, system: str, user: str, **kw) -> dict | list:
        text = self.chat(system, user, **kw)
        try:
            return parse_json(text)
        except ValueError:
            fix = self.chat("Corrija para JSON válido. Responda só com o JSON, sem comentários.",
                            text[:12000], temperature=0.0, retries=kw.get("retries", 2))
            return parse_json(fix)


def parse_json(text: str):
    """Extrai o primeiro objeto/array JSON da resposta (tolera ```json e texto ao redor)."""
    t = re.sub(r"```(?:json)?", "", text or "").strip()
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
    raise ValueError("Nenhum JSON encontrado na resposta do LLM")
