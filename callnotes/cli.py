"""Linha de comando: `CallNotes.exe <comando>` (ou `python -m callnotes <comando>`)

  detect                       mostra os sinais de detecção (microfone, saída de áudio, UDP)
  hardware                     mostra o perfil de hardware e os modelos escolhidos
  process --mic a.wav --system b.wav [--platform Teams]
                               gera a ata + e-mail a partir de áudios já gravados
  summarize-text arq.txt --out pasta [--llm qwen3-4b]
                               gera a ata a partir de uma transcrição "[hh:mm:ss] Falante: texto"
  bench [--audio a.wav] [--out pasta]
                               mede neste PC a transcrição e a análise (tempo por etapa)
  models download|status [--dest D] [--only whisper|llm]
                               baixa / verifica os modelos de IA
  selftest [--out arquivo]     confere bibliotecas, IA e interface (usado no build)
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
import time
from datetime import datetime
from pathlib import Path


def segments_from_text(text: str, me: str):
    from .library import _TS_LINE, _norm
    from .transcriber import Segment

    segs = []
    for line in text.splitlines():
        m = _TS_LINE.match(line.strip())
        if m:
            h, mi, s = (int(x) for x in m.group(1).split(":"))
            start = h * 3600 + mi * 60 + s
            channel = "mic" if _norm(m.group(2).strip()) == _norm(me) else "system"
            segs.append(Segment(start, start + 1, channel, m.group(3).strip()))
    for a, b in zip(segs, segs[1:]):
        a.end = max(a.start + 1, b.start - 0.2)
    return segs


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="CallNotes")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("agent")
    sub.add_parser("detect")
    sub.add_parser("hardware")
    pr = sub.add_parser("process")
    pr.add_argument("--mic", type=Path)
    pr.add_argument("--system", type=Path)
    pr.add_argument("--platform", default="Gravação importada")
    st = sub.add_parser("summarize-text")
    st.add_argument("file", type=Path)
    st.add_argument("--out", type=Path, required=True)
    st.add_argument("--llm")
    bn = sub.add_parser("bench")
    bn.add_argument("--audio", type=Path, help="WAV de uma call para medir a transcrição")
    bn.add_argument("--text", type=Path, help="transcrição para medir a análise (padrão: exemplo embutido)")
    bn.add_argument("--out", type=Path)
    bn.add_argument("--llm", action="append", help="modelo(s) de texto a medir")
    bn.add_argument("--whisper", action="append", help="modelo(s) de transcrição a medir")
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

    elif args.cmd == "hardware":
        from . import hardware, models
        cfg = load_config()
        hw = hardware.detect(str(models.llama_server_exe("vulkan") or "") or None)
        print(json.dumps(hw.to_dict(), ensure_ascii=False, indent=2))
        print("Transcrição:", models.whisper_name(cfg), "->", models.whisper_dir(cfg) or "não baixado")
        print("Texto:      ", models.llm_name(cfg), "->", models.llm_path(cfg) or "não baixado")
        print("llama-server:", models.llama_server_exe("vulkan") or "-", "|", models.llama_server_exe("cpu") or "-")

    elif args.cmd == "process":
        from . import output
        from .convlog import ConvLog
        from .pipeline import run_pipeline

        if not args.mic and not args.system:
            p.error("informe --mic e/ou --system")
        cfg = load_config()
        paths = {k: v for k, v in (("mic", args.mic), ("system", args.system)) if v}
        folder = output.new_conversation(cfg["output"]["notes_dir"],
                                         output.build_meta(args.platform, "", datetime.now()))
        run_pipeline(cfg, folder, paths, convlog=ConvLog(folder.name), progress=print)
        print(f"Ata gerada em: {folder}")

    elif args.cmd == "summarize-text":
        cfg = load_config()
        if args.llm:
            cfg["llm"]["model"] = args.llm
        sys.exit(summarize_text(cfg, args.file, args.out))

    elif args.cmd == "bench":
        sys.exit(bench(load_config(), args))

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


def sample_transcript() -> Path:
    from .config import PROJECT_DIR, RESOURCE_DIR
    for base in (RESOURCE_DIR, PROJECT_DIR):
        for rel in ("callnotes/ui/sample_call.txt", "tests/sample_call.txt"):
            if (base / rel).exists():
                return base / rel
    raise FileNotFoundError("sample_call.txt não encontrado")


def summarize_text(cfg: dict, file: Path, out: Path) -> int:
    """Roda só a parte de IA sobre uma transcrição pronta (usado na avaliação do build)."""
    from . import output
    from .convlog import ConvLog
    from .models import llm_name
    from .pipeline import make_llm, run_pipeline

    segments = segments_from_text(file.read_text(encoding="utf-8"), cfg["user"]["name"])
    duration = segments[-1].end if segments else 0
    cfg = copy.deepcopy(cfg)
    cfg["output"]["notes_dir"] = str(out)
    folder = output.new_conversation(out, output.build_meta("Microsoft Teams", "", datetime.now(), duration))
    clog = ConvLog(folder.name, out / "logs")
    llm = make_llm(cfg, clog)
    t0 = time.time()
    stages: list[str] = []
    try:
        ata = run_pipeline(cfg, folder, segments=segments, llm=llm, convlog=clog,
                           progress=lambda m: stages.append(f"{time.time() - t0:7.1f}s  {m}"))
    finally:
        llm.close()
    elapsed = time.time() - t0
    calls = [f"  {c['etapa']:9} prompt {c['prompt']:5d} tok · saída {c['output']:5d} tok · {c['seconds']:6.1f}s"
             f" · leitura {c['prompt_tps']:6.1f} tok/s · geração {c['gen_tps']:5.1f} tok/s" for c in llm.stats]
    report = (f"Modelo: {llm_name(cfg)} ({llm.backend})\nTempo total da IA: {elapsed:.1f}s\nPasta: {folder}\n\n"
              + "\n".join(stages) + "\n\nChamadas ao modelo:\n" + "\n".join(calls) + "\n")
    (out / f"eval-{llm_name(cfg)}.txt").write_text(report, encoding="utf-8")
    print(report)
    print(f"Título: {ata.get('titulo')}")
    return 0


def bench(cfg: dict, args) -> int:
    """Mede neste PC: transcrição (fator de tempo real) e análise (tempo por etapa)."""
    from . import hardware, models
    from .transcriber import Transcriber, read_wav_16k

    out = args.out or Path.cwd() / "bench"
    out.mkdir(parents=True, exist_ok=True)
    hw = hardware.detect(str(models.llama_server_exe("vulkan") or "") or None)
    lines = [f"Benchmark ManageEngine CallNotes — {datetime.now():%d/%m/%Y %H:%M}",
             f"CPU: {hw.cpu} ({hw.physical_cores} núcleos / {hw.logical_cores} threads) · RAM {hw.ram_gb} GB",
             f"GPU: {', '.join(f'{g.name} ({g.vram_mb} MB)' for g in hw.gpus) or 'nenhuma Vulkan'} · perfil {hardware.profile(hw)}", ""]
    if args.audio:
        audio = read_wav_16k(args.audio)
        dur = len(audio) / 16000
        for name in args.whisper or [models.whisper_name(cfg)]:
            c = copy.deepcopy(cfg)
            c["transcription"]["model"] = name
            tr = Transcriber(c)
            t0 = time.monotonic()
            tr.warm()
            load = time.monotonic() - t0
            t0 = time.monotonic()
            segs = tr.transcribe_array(audio, "system")
            secs = time.monotonic() - t0
            lines.append(f"Whisper {name}: {dur:.0f}s de áudio em {secs:.1f}s ({dur / secs:.1f}x tempo real; "
                         f"carregar {load:.1f}s; {len(segs)} trechos)")
            (out / f"transcricao-{name}.txt").write_text("\n".join(f"[{s.start:7.1f}] {s.text}" for s in segs),
                                                         encoding="utf-8")
    text = args.text or sample_transcript()
    for name in args.llm or [models.llm_name(cfg)]:
        c = copy.deepcopy(cfg)
        c["llm"]["model"] = name
        t0 = time.monotonic()
        summarize_text(c, text, out / name)
        lines.append(f"Análise {name}: {time.monotonic() - t0:.1f}s (detalhes em {out / name / f'eval-{name}.txt'})")
    report = "\n".join(lines) + "\n"
    (out / "bench.txt").write_text(report, encoding="utf-8")
    print(report)
    return 0
