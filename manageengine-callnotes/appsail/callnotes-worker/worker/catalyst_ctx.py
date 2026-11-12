"""Acesso ao Catalyst (SDK Python) a partir das threads do worker.

O SDK guarda as credenciais por thread. Cada job carrega os cabeçalhos x-zc-*
recebidos (injetados pelo Catalyst na função da API e repassados ao worker), e
a thread que processa o job inicializa o SDK com eles.
"""
from __future__ import annotations

import json
import logging
import os
from types import SimpleNamespace
from typing import Any

import zcatalyst_sdk

log = logging.getLogger(__name__)

DATA_BUCKET = os.environ.get("DATA_BUCKET", "callnotes-data")
LOG_BUCKET = os.environ.get("LOG_BUCKET", "logs-callnotes")
T_CONV = "Conversations"


FORWARD_PREFIX = "x-cn-fwd-"


def forwarded_headers(items) -> dict[str, str]:
    """Credenciais repassadas pela API (x-cn-fwd-*), com os nomes x-zc-* restaurados.

    Os cabeçalhos x-zc-* que chegam direto são o fallback (o gateway do AppSail
    pode reescrevê-los, por isso a API os envia com outro prefixo)."""
    direct, forwarded = {}, {}
    for k, v in items:
        key = k.lower()
        if key.startswith(FORWARD_PREFIX):
            forwarded["x-zc-" + key[len(FORWARD_PREFIX):]] = v
        elif key.startswith("x-zc-"):
            direct[key] = v
    return forwarded or direct


def init_app(headers: dict[str, str]):
    """Inicializa o SDK nesta thread com escopo de administrador do projeto."""
    req = SimpleNamespace(headers={k.lower(): v for k, v in headers.items()})
    return zcatalyst_sdk.initialize(req=req, scope="admin")


def _q(value: str) -> str:
    return str(value).replace("'", "''")


class Store:
    def __init__(self, app):
        self.app = app
        self.bucket = app.stratus().bucket(DATA_BUCKET)

    # ------------------------------------------------------------ Stratus
    def list_keys(self, prefix: str) -> list[str]:
        keys, token = [], None
        while True:
            page = self.bucket.list_paged_objects(max_keys=1000, prefix=prefix, next_token=token)
            for obj in page.get("contents") or []:
                key = getattr(obj, "_key", None) or (getattr(obj, "object_details", {}) or {}).get("key")
                if key:
                    keys.append(key)
            token = page.get("next_continuation_token")
            if not token or str(page.get("truncated")).lower() == "false":
                break
        return keys

    def get_bytes(self, key: str) -> bytes:
        data = self.bucket.get_object(key)
        if hasattr(data, "read"):
            return data.read()
        if hasattr(data, "content"):
            return data.content
        return bytes(data)

    def get_json(self, key: str) -> Any | None:
        try:
            return json.loads(self.get_bytes(key).decode("utf-8"))
        except Exception as e:  # noqa: BLE001 — inexistente ou ilegível
            if "not" in str(e).lower() or "404" in str(e) or "NO_SUCH" in str(e).upper():
                return None
            raise

    def put_json(self, key: str, data: Any) -> None:
        body = json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8")
        self.bucket.put_object(key, body, {"overwrite": "true", "content_type": "application/json"})

    def delete(self, keys: list[str]) -> None:
        for key in keys:
            try:
                self.bucket.delete_object(key)
            except Exception:  # noqa: BLE001
                log.warning("Não consegui apagar %s", key, exc_info=True)

    # ------------------------------------------------------------ Datastore
    def conversation(self, conv_id: str, owner_id: str) -> dict | None:
        res = self.app.zcql().execute_query(
            f"SELECT * FROM {T_CONV} WHERE conv_id = '{_q(conv_id)}' AND owner_id = '{_q(owner_id)}'")
        if not res:
            return None
        row = res[0]
        return row.get(T_CONV, row)

    def update_conversation(self, row_id: str, **fields) -> None:
        self.app.datastore().table(T_CONV).update_row({"ROWID": row_id, **fields})
