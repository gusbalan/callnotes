"""Fila de processamento do worker (uma thread, um job por vez).

Jobs:
- chunk:    transcreve um bloco de 30 s (canais mic/system) assim que ele chega,
            grava segments/<seq>.json e apaga o áudio — transcrição "ao vivo";
- finalize: depois que a gravação termina, garante que todos os blocos foram
            transcritos e roda a análise da IA (analysis.json), deixando a
            conversa "ready".
"""
from __future__ import annotations

import logging
import os
import queue
import threading
import time

from . import analysis as an
from .catalyst_ctx import Store, init_app
from .joblog import JobLog
from .llm import LLMClient
from .transcribe import Segment, Transcriber, merge_channels, wav_to_float32
from .version import CHUNK_SECONDS

log = logging.getLogger(__name__)
KEEP_AUDIO = os.environ.get("KEEP_AUDIO", "false").lower() == "true"


def _seq_from_key(key: str) -> tuple[int, str] | None:
    name = key.rsplit("/", 1)[-1]
    try:
        seq, rest = name.split("_", 1)
        return int(seq), rest.rsplit(".", 1)[0]
    except ValueError:
        return None


class JobQueue:
    def __init__(self):
        self.q: queue.Queue = queue.Queue()
        self.transcriber = Transcriber()
        self.current: dict | None = None
        self.processed = 0
        self.failed = 0
        self.finalize_failures: dict[str, int] = {}   # conv_id -> falhas de finalização nesta instância
        threading.Thread(target=self._loop, name="jobs", daemon=True).start()

    def submit(self, job: dict) -> int:
        self.q.put(job)
        return self.q.qsize()

    def status(self) -> dict:
        return {"queue": self.q.qsize(), "current": self.current, "processed": self.processed,
                "failed": self.failed, "whisper_model": self.transcriber.model_name,
                "whisper_loaded": self.transcriber.loaded}

    def _loop(self) -> None:
        while True:
            job = self.q.get()
            self.current = {k: job.get(k) for k in ("action", "conv_id", "seq")}
            try:
                if job["action"] == "finalize" and self.finalize_failures.get(job["conv_id"], 0) >= 3:
                    log.warning("Finalização de %s já falhou 3 vezes; ignorando novo pedido (use Reprocessar)",
                                job["conv_id"])
                    if not job.get("force"):
                        continue
                    self.finalize_failures.pop(job["conv_id"], None)
                self._run(job)
                self.processed += 1
            except Exception:  # noqa: BLE001
                self.failed += 1
                if job["action"] == "finalize":
                    self.finalize_failures[job["conv_id"]] = self.finalize_failures.get(job["conv_id"], 0) + 1
                log.exception("Job falhou: %s", self.current)
            finally:
                self.current = None
                self.q.task_done()

    # -------------------------------------------------------------- execução
    def _run(self, job: dict) -> None:
        jl = JobLog(job["action"] if job["action"] != "chunk" else f"chunk_{job.get('seq')}",
                    owner_email=job.get("owner_email", ""), owner_id=job["owner_id"],
                    conv_id=job["conv_id"], request_id=job.get("request_id", ""))
        app = None
        try:
            app = init_app(job["headers"])
            if job["action"] == "diag_llm":
                self._diag_llm(app, jl)
                return
            store = Store(app)
            conv = store.conversation(job["conv_id"], job["owner_id"])
            if not conv:
                jl.warn("Conversa não existe mais (excluída?) — job ignorado")
                return
            if job["action"] == "chunk":
                self._chunk(store, conv, job, jl)
            else:
                self._finalize(store, conv, job, jl)
        except Exception as e:  # noqa: BLE001
            jl.error("Falha no processamento", e, {"job": {k: v for k, v in job.items() if k != "headers"}})
            if app is not None:
                try:
                    conv = Store(app).conversation(job["conv_id"], job["owner_id"])
                    if conv and job["action"] == "finalize":
                        Store(app).update_conversation(conv["ROWID"], status="error", stage="Erro no processamento",
                                                       error=f"{type(e).__name__}: {e}"[:9000])
                except Exception:  # noqa: BLE001
                    log.exception("Não consegui marcar a conversa com erro")
            raise
        finally:
            # blocos sem erro não geram arquivo de log (seriam centenas por call)
            if jl.has_error or job["action"] != "chunk":
                jl.flush(app, {"worker_status": self.status()})

    def _diag_llm(self, app, jl: JobLog) -> None:
        """Mede a latência do LLM Serving com prompts de tamanhos crescentes."""
        llm = LLMClient(app, jl)
        from pathlib import Path
        real = (Path(__file__).with_name("diag_sample.txt")).read_text(encoding="utf-8")
        sys_p = an.system_prompt("Gustavo")
        tests = [("call real ~1250 tokens, sem sufixo", sys_p, an.topics_prompt(real, {}), ""),
                 ("call real ~1250 tokens, /nothink", sys_p, an.topics_prompt(real, {}), "/nothink"),
                 ("call real ~600 tokens, /nothink", sys_p, an.topics_prompt(real[:2200], {}), "/nothink"),
                 ("call real ~600 tokens, sem sufixo", sys_p, an.topics_prompt(real[:2200], {}), "")]
        for name, system, user, suffix in tests:
            t0 = time.monotonic()
            try:
                text = llm.chat(system, user, retries=0, suffix=suffix)
                jl.warn(f"Diagnóstico LLM [{name}]: ok em {time.monotonic() - t0:.1f} s",
                        {"chars_entrada": len(system) + len(user), "chars_saida": len(text), "inicio": text[:300],
                         "usage": llm.calls[-1].get("usage") if llm.calls else None})
            except Exception as e:  # noqa: BLE001
                jl.warn(f"Diagnóstico LLM [{name}]: falhou em {time.monotonic() - t0:.1f} s", {"erro": str(e)[:500]})

    def _transcribe_seq(self, store: Store, conv: dict, seq: int, channels: list[str], jl: JobLog) -> bool:
        prefix = f"{conv['owner_id']}/{conv['conv_id']}"
        seg_key = f"{prefix}/segments/{seq:05d}.json"
        if store.get_json(seg_key) is not None:
            return True
        audio_keys = {ch: f"{prefix}/audio/{seq:05d}_{ch}.wav" for ch in channels}
        existing = set(store.list_keys(f"{prefix}/audio/{seq:05d}_"))
        if not set(audio_keys.values()) <= existing:
            jl.info(f"Bloco {seq}: aguardando canais", {"esperados": channels, "presentes": sorted(existing)})
            return False
        t0 = time.monotonic()
        per_channel: dict[str, list[Segment]] = {}
        durations = {}
        for ch, key in audio_keys.items():
            audio, dur = wav_to_float32(store.get_bytes(key))
            durations[ch] = round(dur, 2)
            per_channel[ch] = self.transcriber.transcribe(audio, ch, offset=seq * CHUNK_SECONDS)
        if "mic" in per_channel and "system" in per_channel:
            merged = merge_channels(per_channel["mic"], per_channel["system"])
        else:
            merged = sorted([s for v in per_channel.values() for s in v], key=lambda s: (s.start, s.end))
        store.put_json(seg_key, {"seq": seq, "durations": durations, "segments": [s.to_dict() for s in merged],
                                 "whisper_model": self.transcriber.model_name})
        if not KEEP_AUDIO:
            store.delete(list(audio_keys.values()))
        jl.info(f"Bloco {seq} transcrito", {"segmentos": len(merged), "duracoes": durations,
                                             "segundos": round(time.monotonic() - t0, 1)})
        return True

    def _chunk(self, store: Store, conv: dict, job: dict, jl: JobLog) -> None:
        channels = job.get("channels") or ["mixed"]
        self._transcribe_seq(store, conv, int(job["seq"]), channels, jl)
        if conv.get("status") == "transcribing":   # gravação já terminou: talvez seja o último bloco
            self._finalize(store, conv, job, jl)

    def _finalize(self, store: Store, conv: dict, job: dict, jl: JobLog) -> None:
        prefix = f"{conv['owner_id']}/{conv['conv_id']}"
        if conv.get("status") == "ready" and not job.get("force"):
            return
        # blocos com áudio ainda não transcrito (ex.: canal chegou depois do gatilho)
        pending: dict[int, list[str]] = {}
        for key in store.list_keys(f"{prefix}/audio/"):
            parsed = _seq_from_key(key)
            if parsed:
                pending.setdefault(parsed[0], []).append(parsed[1])
        if pending:
            store.update_conversation(conv["ROWID"], stage=f"Transcrevendo os últimos {len(pending)} blocos")
        for seq, chans in sorted(pending.items()):
            self._transcribe_seq(store, conv, seq, sorted(chans), jl)

        seg_keys = sorted(store.list_keys(f"{prefix}/segments/"))
        expected = int(conv.get("chunks") or 0)
        if len(seg_keys) < expected and not job.get("force") and job["action"] != "finalize":
            return   # ainda faltam blocos; o próximo bloco dispara de novo
        if len(seg_keys) < expected:
            jl.warn("Alguns blocos de áudio não chegaram; analisando o que foi recebido",
                    {"esperados": expected, "transcritos": len(seg_keys)})

        segments: list[dict] = []
        for key in seg_keys:
            doc = store.get_json(key) or {}
            segments.extend(doc.get("segments") or [])
        segments.sort(key=lambda s: (s["start"], s["end"]))
        if not segments:
            store.update_conversation(conv["ROWID"], status="error", stage="Nenhuma fala reconhecida",
                                      error="Nenhuma fala foi reconhecida no áudio recebido.")
            jl.warn("Nenhuma fala reconhecida")
            return

        store.update_conversation(conv["ROWID"], status="analyzing", stage="Analisando com IA")
        llm = LLMClient(store.app, jl)
        user_label = (conv.get("owner_email") or "Você").split("@")[0].replace(".", " ").title() or "Você"
        meta = {"platform": conv.get("platform"), "started_at": conv.get("started_at")}

        def progress(msg: str) -> None:
            jl.info(msg)
            store.update_conversation(conv["ROWID"], stage=msg)

        try:
            result = an.analyze(llm, segments, meta, user_label, progress)
        except Exception as e:
            # marca o erro para a interface mostrar (e o keepalive não insistir); "Reprocessar" tenta de novo
            store.update_conversation(conv["ROWID"], status="error", stage="Erro na análise da IA",
                                      error=f"{type(e).__name__}: {e}"[:9000])
            raise
        result["usuario_rotulo"] = user_label
        result["llm_chamadas"] = llm.calls
        store.put_json(f"{prefix}/analysis.json", result)

        fields = {"status": "ready", "stage": "Pronta", "error": None,
                  "summary": (result.get("visao_geral") or "")[:9500],
                  "participants_count": len(result.get("partes") or [])}
        if not conv.get("title"):
            fields["title"] = (result.get("titulo") or "")[:250]
        if not int(conv.get("duration_sec") or 0):
            fields["duration_sec"] = int(segments[-1]["end"])
        store.update_conversation(conv["ROWID"], **fields)
        jl.info("Análise concluída", {"topicos": len(result["topicos"]), "partes": len(result["partes"]),
                                      "llm": llm.calls})
