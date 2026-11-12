"""Teste ponta a ponta contra o CallNotes publicado no Catalyst.

Simula o agente do Windows: gera fala (espeak-ng, pt-BR) a partir de
tests/sample_call.txt — falas de "Gustavo" no canal mic, as demais no canal
system —, envia em blocos de 30 s, finaliza e espera a transcrição e a análise.

Uso: python run_e2e.py <servidor> <chave-do-agente> <pasta-de-saida>
"""
from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np
import requests

RATE = 16000
CHUNK = 30
HERE = Path(__file__).resolve().parent
SAMPLE = HERE.parent / "sample_call.txt"
LINE = re.compile(r"^\[(\d+):(\d+):(\d+)\]\s*([^:]+):\s*(.*)$")


def tts(text: str, voice: str) -> np.ndarray:
    with tempfile.NamedTemporaryFile(suffix=".wav") as f:
        subprocess.run(["espeak-ng", "-v", voice, "-s", "165", "-w", f.name, text], check=True)
        with wave.open(f.name) as w:
            rate = w.getframerate()
            audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
    n = int(len(audio) * RATE / rate)
    return np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)


def build_tracks() -> tuple[np.ndarray, np.ndarray, list[dict]]:
    utterances = []
    for line in SAMPLE.read_text(encoding="utf-8").splitlines():
        m = LINE.match(line.strip())
        if m:
            t = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])
            utterances.append({"t": t, "who": m[4].strip(), "text": m[5].strip()})
    pieces, cursor = [], 0.0
    for u in utterances:
        voice = "pt-br" if u["who"] == "Gustavo" else "pt-br+f3"
        audio = tts(u["text"], voice)
        start = max(float(u["t"]), cursor + 0.6)
        pieces.append((start, u["who"], audio))
        cursor = start + len(audio) / RATE
    total = int((cursor + 2) * RATE)
    mic, system = np.zeros(total, np.float32), np.zeros(total, np.float32)
    for start, who, audio in pieces:
        i = int(start * RATE)
        (mic if who == "Gustavo" else system)[i:i + len(audio)] += audio
    return mic, system, utterances


def wav_bytes(samples: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(np.clip(samples, -32768, 32767).astype(np.int16).tobytes())
    return buf.getvalue()


def main(server: str, key: str, out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    api = server.rstrip("/") + "/server/callnotes_api"
    s = requests.Session()
    s.headers["X-CallNotes-Agent-Key"] = key
    report = {"server": server, "steps": []}

    def step(name, **data):
        print(f"[{time.strftime('%H:%M:%S')}] {name} {json.dumps(data, ensure_ascii=False)[:300]}", flush=True)
        report["steps"].append({"t": time.time(), "step": name, **data})

    r = s.get(f"{api}/me", timeout=30)
    step("me", status=r.status_code, body=r.json())
    r.raise_for_status()

    mic, system, utt = build_tracks()
    seconds = len(mic) / RATE
    step("audio gerado", segundos=round(seconds, 1), falas=len(utt))

    r = s.post(f"{api}/conversations", json={"platform": "Teste automático (e2e)", "title": "",
                                              "client": "e2e", "client_version": "0.1.0"}, timeout=30)
    r.raise_for_status()
    conv = r.json()["conversation"]
    step("conversa criada", id=conv["id"])

    n = int(np.ceil(seconds / CHUNK))
    for seq in range(n):
        a, b = seq * CHUNK * RATE, (seq + 1) * CHUNK * RATE
        for ch, track in (("mic", mic), ("system", system)):
            r = s.put(f"{api}/conversations/{conv['id']}/chunks/{seq}", params={"channel": ch, "expect": "mic,system"},
                      data=wav_bytes(track[a:b]), headers={"Content-Type": "audio/wav"}, timeout=120)
            step(f"bloco {seq} {ch}", status=r.status_code)
            r.raise_for_status()
    r = s.post(f"{api}/conversations/{conv['id']}/finish", json={"chunks": n, "duration_sec": int(seconds),
                                                                  "channels": ["mic", "system"]}, timeout=30)
    step("finish", status=r.status_code)
    r.raise_for_status()

    t0, last = time.time(), None
    data = {}
    while time.time() - t0 < 30 * 60:
        data = s.get(f"{api}/conversations/{conv['id']}", timeout=60).json()
        c = data["conversation"]
        state = (c["status"], c.get("stage"), len(data.get("segments") or []))
        if state != last:
            step("estado", status=c["status"], etapa=c.get("stage"), segmentos=state[2],
                 decorrido=int(time.time() - t0), erro=c.get("error"))
            last = state
        if c["status"] in ("ready", "error"):
            break
        if state[2] == 0 and time.time() - t0 > 8 * 60:
            step("sem transcrição após 8 min; encerrando o teste")
            break
        time.sleep(15)

    (out / "conversation.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    report["result"] = data.get("conversation")
    report["elapsed_s"] = int(time.time() - t0)
    (out / "e2e.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = (data.get("conversation") or {}).get("status") == "ready" and bool(data.get("analysis"))
    print("RESULTADO:", "OK" if ok else "FALHOU")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], Path(sys.argv[3])))
