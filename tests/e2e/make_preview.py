"""Monta uma prévia estática da interface (para conferir o visual num navegador comum).

Copia callnotes/ui para a pasta de saída e injeta um `window.pywebview.api` simulado com os
dados reais de uma pasta de atas (o que a Api do Python devolveria).

    python tests/e2e/make_preview.py <pasta de atas> <saída> [--recording]
"""
from __future__ import annotations

import argparse
import copy
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

MOCK = """
window.__DATA__ = %s;
window.pywebview = { api: new Proxy({}, { get: (_t, name) => async (...args) => {
  const D = window.__DATA__;
  switch (name) {
    case 'app_info': return D.info;
    case 'status': return D.status;
    case 'list_conversations': return D.list;
    case 'search': return D.list.filter((c) => c.title.toLowerCase().includes(String(args[0]).toLowerCase())).map((c) => c.id);
    case 'get_conversation': return D.details[args[0]];
    case 'get_settings': return D.settings;
    case 'diagnose': return 'Diagnóstico (prévia)';
    default: return true;
  }
} }) };
"""


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("notes", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--recording", action="store_true", help="simula a primeira conversa gravando")
    a = p.parse_args()

    from callnotes.config import DEFAULTS
    from callnotes.ui import UI_DIR, Api

    class Agent:
        cfg = copy.deepcopy(DEFAULTS)
        notes_dir = a.notes
        jobs: dict = {}
        active = None
        det = cfg["detection"]

        def status(self):
            return {}

    api = Api(Agent(), None)
    lst = api.list_conversations()
    details = {c["id"]: api.get_conversation(c["id"]) for c in lst}
    status = {"state": "idle", "jobs": [], "notice": None, "downloads": {}}
    if a.recording and lst:
        cid = lst[0]["id"]
        lst[0]["status"] = "gravando"
        details[cid]["conversation"]["status"] = "gravando"
        details[cid]["analysis"] = None
        status = {"state": "recording", "platform": "Zoom", "conversation": cid, "elapsed": 754,
                  "levels": {"mic": -28, "system": -18}, "jobs": [], "notice": None, "downloads": {}}
    info = {"version": "0.4.0", "user": "Gustavo", "notes_tab": True, "models_pending": [], "whisper": "large-v3-turbo",
            "llm": "qwen3-30b-a3b", "hardware": {"cpu": "Intel Xeon E5-2666 v3", "ram_gb": 31.9,
                                                 "gpus": [{"name": "AMD Radeon RX 6600M"}], "profile": "workstation"}}
    settings = {"name": "Gustavo", "role": "Pré-vendas", "company": "ManageEngine do Brasil",
                "email_signoff": "Abraço,\nGustavo", "default_to": "", "vocabulary": "PAM360\nADAudit Plus",
                "whisper": "auto", "llm": "auto", "auto_start": False, "keep_audio": False, "notes_tab": True}
    data = {"info": info, "status": status, "list": lst, "details": details, "settings": settings}
    if a.out.exists():
        shutil.rmtree(a.out)
    shutil.copytree(UI_DIR, a.out)
    (a.out / "mock.js").write_text(MOCK % json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
    for page in ("index.html", "popup.html", "pill.html"):
        html = (a.out / page).read_text(encoding="utf-8")
        html = html.replace("<head>", '<head>\n  <script src="mock.js"></script>', 1)
        (a.out / page).write_text(html, encoding="utf-8")
    print(f"Prévia em {a.out / 'index.html'} ({len(lst)} conversas)")


if __name__ == "__main__":
    main()
