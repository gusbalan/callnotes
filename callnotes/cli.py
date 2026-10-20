"""Linha de comando: `python -m callnotes <comando>`

  agent                      inicia o agente (o mesmo que run.pyw)
  detect                     mostra o que está usando o microfone / calls detectadas
  process --mic a.wav --system b.wav [--platform Teams] [--context "Parceiro X"]
                             gera ata + e-mail a partir de áudios já gravados
  draft [pasta]              abre o editor do rascunho (padrão: a ata mais recente)
  models download [--dest D] baixa os modelos de IA (usado no build do instalador offline)
"""
from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="callnotes")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("agent")
    sub.add_parser("detect")
    pr = sub.add_parser("process")
    pr.add_argument("--mic", type=Path)
    pr.add_argument("--system", type=Path)
    pr.add_argument("--platform", default="Gravação importada")
    pr.add_argument("--context", default="")
    pr.add_argument("--duration-min", type=float, default=0)
    pr.add_argument("--no-window", action="store_true", help="não abre o editor do rascunho")
    dr = sub.add_parser("draft")
    dr.add_argument("folder", nargs="?", type=Path)
    md = sub.add_parser("models")
    md.add_argument("action", choices=["download", "status"])
    md.add_argument("--dest", type=Path)
    args = p.parse_args(argv)

    if args.cmd == "agent":
        from .agent import main as agent_main
        agent_main()
    elif args.cmd == "detect":
        from .detector import diagnose
        diagnose()
    elif args.cmd == "process":
        from .agent import setup_logging
        from .config import load_config
        from .pipeline import build_meta, run_pipeline

        setup_logging()
        if not args.mic and not args.system:
            p.error("informe --mic e/ou --system")
        paths = {k: v for k, v in (("mic", args.mic), ("system", args.system)) if v}
        meta = build_meta(args.platform, "", args.context, datetime.now(), args.duration_min * 60)
        folder, _ = run_pipeline(load_config(), paths, meta)
        print(f"Ata gerada em: {folder}")
        if not args.no_window:
            from .email_window import open_standalone
            open_standalone(folder)
    elif args.cmd == "models":
        from .config import load_config
        from .models import download_all, llm_path, pending_downloads, whisper_dir

        cfg = load_config()
        if args.action == "status":
            print("Transcrição:", whisper_dir(cfg) or "não encontrado")
            print("Linguagem:  ", llm_path(cfg) or "não encontrado")
            return
        files = pending_downloads(cfg, dest_base=args.dest, force=bool(args.dest))
        last = {"pct": -1}

        def progress(label, done, total):
            pct = int(done * 100 / total) if total else 0
            if pct != last["pct"] and pct % 5 == 0:
                last["pct"] = pct
                print(f"{label}: {pct}%", flush=True)

        download_all(files, progress)
        print("Modelos prontos.")
    elif args.cmd == "draft":
        from .config import load_config
        from .email_window import latest_note_folder, open_standalone

        folder = args.folder or latest_note_folder(load_config()["output"]["notes_dir"])
        if not folder:
            p.error("nenhuma ata encontrada")
        open_standalone(folder)
