"""Processamento pós-call, 100% local:

transcrição (já feita ao vivo, ou do WAV) -> análise com o modelo local -> arquivos da conversa.

Cada etapa é nomeada (aparece na interface) e registrada no log da conversa.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Callable

from . import analysis, output
from .transcriber import Segment, Transcriber

log = logging.getLogger(__name__)


class NoSpeechError(RuntimeError):
    pass


def make_llm(cfg: dict, convlog=None):
    from .llm_server import LlamaServer
    from .models import llm_name, llm_path

    path = llm_path(cfg)
    if path is None:
        raise RuntimeError("Modelo de linguagem não encontrado. Abra o CallNotes para baixá-lo "
                           "ou use o instalador offline.")
    return LlamaServer(cfg, path, model_key=llm_name(cfg), convlog=convlog)


def run_pipeline(cfg: dict, folder: Path, paths: dict[str, Path] | None = None,
                 segments: list[Segment] | None = None, transcriber: Transcriber | None = None,
                 llm=None, convlog=None, progress: Callable[[str], None] | None = None) -> dict:
    progress = progress or (lambda _m: None)
    me = cfg["user"]["name"]
    folder = Path(folder)

    def stage(msg: str) -> None:
        output.update_ata(folder, status="processando", etapa=msg)
        if convlog:
            convlog.info("etapa", msg)
        progress(msg)

    t0 = time.monotonic()
    if segments is None:
        stage("Transcrevendo o áudio")
        transcriber = transcriber or Transcriber(cfg)
        segments = transcriber.transcribe_call(paths or {})
    if convlog:
        convlog.info("transcricao", "Transcrição pronta", {
            "segmentos": len(segments), "mic": sum(s.channel == "mic" for s in segments),
            "sistema": sum(s.channel == "system" for s in segments),
            "segundos": round(time.monotonic() - t0, 1)})
    output.save_segments(folder, segments, me)
    if not segments:
        raise NoSpeechError("Nenhuma fala detectada na gravação")

    ata = output.read_ata(folder)
    meta = ata.get("meta") or {}
    own_llm = llm is None
    llm = llm or make_llm(cfg, convlog)
    t1 = time.monotonic()
    try:
        stage("Carregando o modelo de IA")
        if hasattr(llm, "start"):
            llm.start()
        result = analysis.analyze(llm, cfg, [s.to_dict() for s in segments], meta,
                                  notes=output.load_notes(folder), progress=stage)
    finally:
        if own_llm and not cfg["llm"].get("keep_loaded"):
            llm.close()
    result["estatisticas"]["segundos_ia"] = round(time.monotonic() - t1, 1)
    result["estatisticas"]["chamadas_llm"] = list(getattr(llm, "stats", []))
    result.setdefault("email", {})["para"] = cfg["email"].get("default_to", "")
    ata = output.save_analysis(folder, result, segments, me)
    if convlog:
        convlog.info("analise", "Análise pronta", {
            "topicos": len(result["topicos"]), "partes": len(result["partes"]),
            "itens_de_acao": len(result["relevancia"]["itens_de_acao"]),
            "descartados": len(result["assuntos_descartados"]),
            "segundos_ia": result["estatisticas"]["segundos_ia"]})
    return ata


def audio_paths(folder: Path) -> dict[str, Path]:
    """WAVs da conversa: guardados na pasta (keep_audio) ou ainda na pasta de gravação."""
    folder = Path(folder)
    dirs = [folder]
    try:
        audio_dir = (output.read_ata(folder).get("meta") or {}).get("audio_dir")
        if audio_dir:
            dirs.append(Path(audio_dir))
    except (OSError, ValueError):
        pass
    for d in dirs:
        found = {k: d / f"{k}.wav" for k in ("mic", "system") if (d / f"{k}.wav").exists()}
        if found:
            return found
    return {}


def reprocess(cfg: dict, folder: Path, transcriber: Transcriber | None = None, llm=None, convlog=None,
              progress: Callable[[str], None] | None = None) -> dict:
    """Refaz a análise. Se o áudio foi guardado e não há transcrição, transcreve de novo."""
    folder = Path(folder)
    segments = output.load_segments(folder)
    paths = audio_paths(folder)
    if not segments and paths:
        segments = None
    return run_pipeline(cfg, folder, paths, segments, transcriber, llm, convlog, progress)
