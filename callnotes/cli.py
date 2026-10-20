"""Linha de comando: `CallNotes.exe <comando>` (ou `python -m callnotes <comando>`)

  detect                       mostra o que está usando o microfone / reuniões reconhecidas
  process --mic a.wav --system b.wav [--platform Teams]
                               gera ata + e-mail a partir de áudios já gravados
  summarize-text arq.txt --out pasta
                               gera ata + e-mail a partir de uma transcrição em texto
  draft [pasta]                abre o editor do rascunho (padrão: a reunião mais recente)
  models download|status [--dest D] [--only whisper|llm]
                               baixa / verifica os modelos de IA
  selftest [--out arquivo]     confere bibliotecas, IA e interface (usado no build)
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path


def _segments_from_text(text: str):
    from .library import _TS_LINE
    from .transcriber import Segment

    segs = []
    for line in text.splitlines():
        m = _TS_LINE.match(line.strip())
        if m:
            h, mi, s = (int(x) for x in m.group(1).split(":"))
            start = h * 3600 + mi * 60 + s
            segs.append(Segment(start, start + 1, m.group(2).strip(), m.group(3).strip()))
    return segs


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="CallNotes")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("agent")
    sub.add_parser("detect")
    pr = sub.add_parser("process")
    pr.add_argument("--mic", type=Path)
    pr.add_argument("--system", type=Path)
    pr.add_argument("--platform", default="Gravação importada")
    pr.add_argument("--duration-min", type=float, default=0)
    st = sub.add_parser("summarize-text")
    st.add_argument("file", type=Path)
    st.add_argument("--out", type=Path, required=True)
    dr = sub.add_parser("draft")
    dr.add_argument("folder", nargs="?", type=Path)
    md = sub.add_parser("models")
    md.add_argument("action", choices=["download", "status"])
    md.add_argument("--dest", type=Path)
    md.add_argument("--only", choices=["whisper", "llm"])
    sf = sub.add_parser("selftest")
    sf.add_argument("--out", type=Path)
    args = p.parse_args(argv)

    from .agent import setup_logging
    from .config import load_config

    if args.cmd == "agent":
        from .agent import main as agent_main
        agent_main([])
        return
    setup_logging()

    if args.cmd == "detect":
        from .detector import diagnose
        diagnose()

    elif args.cmd == "process":
        from .pipeline import build_meta, run_pipeline

        if not args.mic and not args.system:
            p.error("informe --mic e/ou --system")
        paths = {k: v for k, v in (("mic", args.mic), ("system", args.system)) if v}
        meta = build_meta(args.platform, "", "", datetime.now(), args.duration_min * 60)
        folder, _ = run_pipeline(load_config(), paths, meta)
        print(f"Ata gerada em: {folder}")

    elif args.cmd == "summarize-text":
        sys.exit(summarize_text(load_config(), args.file, args.out))

    elif args.cmd == "draft":
        from .email_window import latest_note_folder, open_standalone

        folder = args.folder or latest_note_folder(load_config()["output"]["notes_dir"])
        if not folder:
            p.error("nenhuma reunião encontrada")
        open_standalone(folder)

    elif args.cmd == "models":
        from .models import download_all, llm_path, pending_downloads, whisper_dir

        cfg = load_config()
        if args.action == "status":
            print("Transcrição:", whisper_dir(cfg) or "não encontrado")
            print("Linguagem:  ", llm_path(cfg) or "não encontrado")
            return
        files = pending_downloads(cfg, dest_base=args.dest, force=bool(args.dest))
        if args.only == "llm":
            files = [f for f in files if f.dest.suffix == ".gguf"]
        elif args.only == "whisper":
            files = [f for f in files if f.dest.suffix != ".gguf"]
        last = {"pct": -1}

        def progress(label, done, total):
            pct = int(done * 100 / total) if total else 0
            if pct != last["pct"] and pct % 10 == 0:
                last["pct"] = pct
                print(f"{label}: {pct}%", flush=True)

        download_all(files, progress)
        print("Modelos prontos.")

    elif args.cmd == "selftest":
        from .selftest import run_selftest
        sys.exit(run_selftest(args.out))


def summarize_text(cfg: dict, file: Path, out: Path) -> int:
    """Roda só a parte de IA sobre uma transcrição pronta (usado na avaliação do build)."""
    import logging

    from .output import save_note
    from .pipeline import build_meta, make_llm
    from .summarizer import LocalSummarizer

    log = logging.getLogger("callnotes.eval")
    text = file.read_text(encoding="utf-8")
    segments = _segments_from_text(text)
    duration = segments[-1].start if segments else 0
    meta = build_meta("Microsoft Teams", "", "", datetime.now(), duration)
    llm = make_llm(cfg)
    t0 = time.time()
    stages: list[str] = []

    def progress(msg: str) -> None:
        stages.append(f"{time.time() - t0:6.1f}s  {msg}")
        log.info(msg)

    try:
        ata = LocalSummarizer(cfg, llm, progress).summarize(text, meta)
    finally:
        llm.close()
    elapsed = time.time() - t0
    out.mkdir(parents=True, exist_ok=True)
    folder = save_note(ata, meta, segments, out)
    calls = [f"  prompt {c['prompt']:5d} tok · saída {c['output']:5d} tok · {c['seconds']:6.1f}s"
             f" · {c['output'] / c['seconds'] if c['seconds'] else 0:5.1f} tok/s" for c in llm.stats]
    (out / "eval.txt").write_text(
        f"Tempo total da IA: {elapsed:.1f}s\nPasta: {folder.name}\n\n" + "\n".join(stages)
        + "\n\nChamadas ao modelo:\n" + "\n".join(calls) + "\n", encoding="utf-8")
    print(f"Ata gerada em {folder} ({elapsed:.0f}s)")
    return 0
