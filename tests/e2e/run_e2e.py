"""Teste ponta a ponta do CallNotes com uma call simulada, neste PC (Windows).

1. Gera o áudio da call (vozes do Windows) a partir de tests/sample_call.txt.
2. Copia o python.exe como Zoom.exe e roda tests/e2e/fake_meeting.py com ele: microfone aberto,
   áudio tocando no alto-falante e socket UDP — os três sinais do detector.
3. Sobe o Agent real do CallNotes (sem janelas): detecção -> popup ("Iniciar transcrição" é
   clicado pelo teste) -> gravação + transcrição ao vivo -> fim detectado ("A reunião acabou?"
   respondido "Encerrar") -> análise com o modelo local -> arquivos.
4. Confere o que a interface mostraria em cada aba (via Api.get_conversation) e grava um relatório.

    .venv\\Scripts\\python.exe tests\\e2e\\run_e2e.py [--out pasta] [--repeat N] [--llm qwen3-4b]
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


class FakeUi:
    def __init__(self, agent):
        self.agent = agent
        self.events: list[tuple[float, str, tuple]] = []
        self.t0 = time.monotonic()

    def push(self, event, *args):
        t = round(time.monotonic() - self.t0, 1)
        self.events.append((t, event, args))
        print(f"[{t:7.1f}s] interface <- {event} {args}", flush=True)
        if event == "popup_show":
            threading.Timer(2.0, lambda: self.agent.popup_answer(True, "clique (teste)")).start()
        if event == "notice" and args and args[0] == "fim_detectado":
            threading.Timer(2.0, lambda: self.agent.answer_notice("fim_detectado", "encerrar")).start()


def fake_zoom_exe(dest: Path) -> Path:
    base = Path(sys.base_prefix)
    dest.mkdir(parents=True, exist_ok=True)
    for f in base.glob("*.dll"):
        shutil.copy2(f, dest / f.name)
    exe = dest / "Zoom.exe"
    shutil.copy2(base / "python.exe", exe)
    return exe


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, default=ROOT / "bench" / "e2e")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--llm")
    p.add_argument("--whisper")
    a = p.parse_args()
    out = a.out
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    from callnotes import library
    from callnotes.agent import Agent, setup_logging
    from callnotes.config import DEFAULTS, load_config
    from callnotes.ui import Api

    setup_logging()
    wav = out / "call.wav"
    subprocess.run([sys.executable, str(ROOT / "tests" / "e2e" / "make_call_audio.py"),
                    str(ROOT / "tests" / "sample_call.txt"), str(wav), "--repeat", str(a.repeat)], check=True)

    cfg = load_config()
    cfg = {**copy.deepcopy(DEFAULTS), **cfg}
    cfg["output"]["notes_dir"] = str(out / "atas")
    cfg["detection"].update(poll_interval_s=2, end_grace_s=8, popup_timeout_s=60, auto_start=False)
    cfg["updates"]["enabled"] = False
    if a.llm:
        cfg["llm"]["model"] = a.llm
    if a.whisper:
        cfg["transcription"]["model"] = a.whisper
    agent = Agent(cfg)
    ui = FakeUi(agent)
    agent.ui = ui
    threading.Thread(target=agent._detect_loop, name="detector", daemon=True).start()

    exe = fake_zoom_exe(Path(os.environ.get("TEMP", "C:/Temp")) / "cn-e2e")
    env = {**os.environ, "PYTHONHOME": sys.base_prefix,
           "PYTHONPATH": os.pathsep.join([str(Path(sys.prefix) / "Lib" / "site-packages"), str(ROOT)])}
    t_call = time.monotonic()
    meeting = subprocess.Popen([str(exe), str(ROOT / "tests" / "e2e" / "fake_meeting.py"), str(wav)], env=env)

    deadline = time.monotonic() + 3600
    folder = None
    while time.monotonic() < deadline:
        time.sleep(2)
        ms = library.list_meetings(cfg["output"]["notes_dir"])
        if ms and ms[0].status in ("pronta", "erro", "sem_fala") and not agent.jobs and not agent.active:
            folder = ms[0].folder
            break
    meeting.wait(30)
    t_total = time.monotonic() - t_call
    agent.stop_event.set()

    lines = ["# Teste ponta a ponta — call simulada (Zoom.exe falso)", ""]
    ok = True

    def check(name, cond, detail=""):
        nonlocal ok
        ok &= bool(cond)
        lines.append(f"- {'OK   ' if cond else 'FALHA'} {name}{f' — {detail}' if detail else ''}")

    ev = {e: t for t, e, _ in reversed(ui.events)}
    check("detecção + popup", "popup_show" in ev, f"popup em {ev.get('popup_show')}s após a call começar")
    check("gravação iniciada", "recording_started" in ev, f"{ev.get('recording_started')}s")
    check("fim detectado (pílula: 'A reunião acabou?')", any(e == "notice" and a_ == ("fim_detectado",)
                                                            for _, e, a_ in ui.events))
    check("conversa processada", folder is not None)
    if folder:
        api = Api(agent, None)
        d = api.get_conversation(folder.name)
        an = d["analysis"] or {}
        rel = an.get("relevancia") or {}
        check("status", d["conversation"]["status"] == "pronta", d["conversation"]["status"])
        check("aba Transcrição full", len(d["segments"]) >= 10, f"{len(d['segments'])} trechos")
        check("aba Tópicos de relevância", an.get("visao_geral") and an.get("topicos"),
              f"{len(an.get('topicos') or [])} tópicos, {len(rel.get('itens_de_acao') or [])} itens de ação")
        check("aba Partes envolvidas", an.get("partes"), ", ".join(p["nome"] for p in an.get("partes") or []))
        check("aba E-mail", (d["email"] or {}).get("corpo"), (d["email"] or {}).get("assunto", ""))
        check("conversa paralela descartada", an.get("assuntos_descartados"), "; ".join(an.get("assuntos_descartados") or []))
        logdir = Path(cfg["output"]["notes_dir"]).parent  # noqa: F841
        from callnotes.config import LOGS_DIR
        summary = LOGS_DIR / folder.name / "summary.json"
        check("log da conversa", summary.exists(), str(summary))
        events = [json.loads(l) for l in (LOGS_DIR / folder.name / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        blocks = [e for e in events if e["mensagem"] == "Bloco transcrito"]
        stop = next((e for e in events if e["mensagem"] == "Gravação encerrada"), None)
        done = next((e for e in events if e["mensagem"] == "Análise pronta"), None)
        lines += ["", "## Tempos", "",
                  f"- duração da call: {stop['detalhes']['duracao_s'] if stop else '?'} s",
                  f"- blocos ao vivo: {len(blocks)}; fator de tempo real médio: "
                  f"{(sum(b['detalhes']['fator_tempo_real'] or 0 for b in blocks) / len(blocks)) if blocks else 0:.1f}x",
                  f"- espera depois de encerrar até a ata: {done['t'] - stop['t']:.0f} s" if stop and done else "- espera: ?",
                  f"- total (início da call simulada até a ata): {t_total:.0f} s", "",
                  "## Resultado", "", f"**{an.get('titulo')}**", "", an.get("visao_geral", ""), ""]
        for key, label in (("itens_de_acao", "Itens de ação"), ("proximos_passos", "Próximos passos"),
                           ("dores", "Dores"), ("insights", "Insights"), ("decisoes", "Decisões"),
                           ("riscos_objecoes", "Riscos"), ("perguntas_em_aberto", "Perguntas")):
            for it in rel.get(key) or []:
                extra = ", ".join(x for x in (it.get("responsavel"), it.get("prazo")) if x)
                lines.append(f"- [{label}] {it['descricao']}{f' ({extra})' if extra else ''}")
        lines += ["", "## E-mail", "", f"Assunto: {d['email'].get('assunto')}", "", d["email"].get("corpo", "")]
        shutil.copytree(LOGS_DIR / folder.name, out / "log")
    lines += ["", "## Eventos da interface", ""] + [f"- {t}s {e} {list(a_)}" for t, e, a_ in ui.events]
    (out / "e2e-report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
