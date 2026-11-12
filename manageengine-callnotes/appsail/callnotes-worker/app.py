"""ManageEngine CallNotes — worker de IA (Catalyst AppSail, Python).

POST /jobs     recebe pedidos da API (protegido por X-Worker-Secret)
GET  /health   estado do worker (fila, modelo carregado, configuração do LLM)
"""
from __future__ import annotations

import hmac
import logging
import os
import threading
import time

from flask import Flask, jsonify, request

from worker.catalyst_ctx import forwarded_headers
from worker.jobs import JobQueue
from worker.llm import BODY_STYLE, LLM_URL
from worker.version import APP_VERSION

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("callnotes.worker")

WORKER_SECRET = os.environ.get("WORKER_SECRET", "")
app = Flask(__name__)
jobs = JobQueue()



def _safe_warm() -> None:
    try:
        jobs.transcriber.warm()
        log.info("Whisper pronto")
    except Exception:  # noqa: BLE001
        log.exception("Falha ao carregar o Whisper")


def _self_keepalive() -> None:
    """O AppSail congela/recicla a instância minutos depois da última requisição recebida,
    mesmo com um job em andamento. Enquanto houver trabalho, o worker chama a própria URL
    pública (passa pelo gateway e conta como requisição)."""
    import urllib.request
    url = os.environ.get("WORKER_PUBLIC_URL", "").rstrip("/")
    if not url:
        return
    while True:
        time.sleep(30)
        if jobs.current or jobs.q.qsize():
            try:
                urllib.request.urlopen(f"{url}/health", timeout=10).read()
            except Exception:  # noqa: BLE001
                log.warning("Keepalive do worker falhou", exc_info=True)


threading.Thread(target=_self_keepalive, name="keepalive", daemon=True).start()

# Carrega o Whisper em segundo plano ao subir, para o 1º bloco não esperar o download.
if os.environ.get("WARM_WHISPER", "true").lower() == "true":
    threading.Thread(target=_safe_warm, name="warmup", daemon=True).start()


@app.get("/health")
def health():
    return jsonify({"ok": True, "app": "ManageEngine CallNotes worker", "version": APP_VERSION,
                    "llm_configured": bool(LLM_URL), "llm_body_style": BODY_STYLE,
                    "secret_configured": bool(WORKER_SECRET), **jobs.status()})


@app.post("/jobs")
def submit_job():
    if not WORKER_SECRET or not hmac.compare_digest(request.headers.get("X-Worker-Secret", ""), WORKER_SECRET):
        return jsonify({"error": "unauthorized"}), 401
    body = request.get_json(silent=True) or {}
    if body.get("action") not in ("chunk", "finalize", "diag_llm") or not body.get("conv_id") or not body.get("owner_id"):
        return jsonify({"error": "invalid job"}), 400
    headers = forwarded_headers(request.headers.items())
    if not headers.get("x-zc-admin-cred-token"):
        log.error("Pedido sem credencial de administrador; cabeçalhos recebidos: %s",
                  sorted(k.lower() for k, _ in request.headers.items()))
        return jsonify({"error": "missing catalyst credentials"}), 400
    log.info("Job %s recebido: credenciais %s, tipo admin=%r, tipo usuário=%r", body.get("action"),
             sorted(headers), headers.get("x-zc-admin-cred-type"), headers.get("x-zc-user-cred-type"))
    position = jobs.submit({**body, "headers": headers})
    return jsonify({"accepted": True, "queue_position": position}), 202


if __name__ == "__main__":
    port = int(os.environ.get("X_ZOHO_CATALYST_LISTEN_PORT", "9000"))
    app.run(host="0.0.0.0", port=port, threaded=True)
