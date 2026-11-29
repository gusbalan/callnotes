"""Detecção de calls no Windows por sinais combinados.

1. **Microfone em uso** (obrigatório) — o Windows registra em tempo real quais apps usam o
   microfone em HKCU\\...\\CapabilityAccessManager\\ConsentStore\\microphone
   (LastUsedTimeStop == 0 significa "em uso agora").
2. **Saída de áudio ativa** do mesmo app (sessão WASAPI via pycaw) — numa call o app de
   reunião mantém o áudio dos outros tocando; um ditado por voz ou gravador não.
3. **Sockets UDP** do app fora do loopback (psutil) — mídia de chamada usa UDP.

Regra: o sinal 1 precisa estar ativo; os sinais 2 e 3, quando disponíveis, não podem dizer
"inativo". Sinal indisponível conta como "desconhecido" e não bloqueia.
Navegadores: além disso, o título da janela diz se é Meet, Teams web, Zoom web ou Zoho.

Diagnóstico: `CallNotes.exe detect` mostra cada sinal.
"""
from __future__ import annotations

import logging
import re
import sys
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

if sys.platform == "win32":  # imports só existem no Windows
    import winreg

MIC_STORE = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"

# Apps desktop (nome do executável em minúsculas -> plataforma)
DESKTOP_APPS = {
    "ms-teams.exe": "Microsoft Teams",
    "teams.exe": "Microsoft Teams",
    "ms-teams_modulehost.exe": "Microsoft Teams",
    "zoom.exe": "Zoom",
    "zohomeeting.exe": "Zoho Meeting",
    "zoho meeting.exe": "Zoho Meeting",
    "zohomeetingapp.exe": "Zoho Meeting",
    "webex.exe": "Webex",
    "ciscocollabhost.exe": "Webex",
    "slack.exe": "Slack",
}
# Processos que tocam o áudio / abrem os sockets de cada plataforma
PLATFORM_PROCESSES = {
    "Microsoft Teams": {"ms-teams.exe", "teams.exe", "ms-teams_modulehost.exe", "msedgewebview2.exe"},
    "Zoom": {"zoom.exe", "cpthost.exe"},
    "Zoho Meeting": {"zohomeeting.exe", "zoho meeting.exe", "zohomeetingapp.exe"},
    "Webex": {"webex.exe", "ciscocollabhost.exe", "atmgr.exe"},
    "Slack": {"slack.exe"},
}

# Apps empacotados (MSIX / Store) -> prefixo do nome do pacote
PACKAGED_PREFIXES = {
    "msteams": "Microsoft Teams",
    "microsoftteams": "Microsoft Teams",
    "zoom": "Zoom",
    "zohomeeting": "Zoho Meeting",
}

BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "arc.exe"}

BROWSER_TITLE_RULES = [
    (re.compile(r"zoho\s*meeting|meeting\.zoho", re.I), "Zoho Meeting"),
    (re.compile(r"\bMeet\b|meet\.google\.com", re.I), "Google Meet"),
    (re.compile(r"Microsoft Teams|\|\s*Teams\b|teams\.microsoft", re.I), "Microsoft Teams (web)"),
    (re.compile(r"\bZoom\b", re.I), "Zoom (web)"),
    (re.compile(r"\bWebex\b", re.I), "Webex (web)"),
]
BROWSER_FALLBACK_LABEL = "Call no navegador"

ACTIVE, INACTIVE, UNKNOWN = "ativo", "inativo", "desconhecido"


@dataclass(frozen=True)
class CallSignal:
    key: str        # identificador estável enquanto a call durar
    platform: str
    title: str = ""


@dataclass
class Evidence:
    """Os três sinais de uma candidata a call (para log e diagnóstico)."""
    key: str
    platform: str
    title: str
    processes: set[str] = field(default_factory=set)
    mic: str = ACTIVE
    output: str = UNKNOWN
    udp: str = UNKNOWN

    @property
    def is_call(self) -> bool:
        return evaluate(self.mic, self.output, self.udp)

    def to_dict(self) -> dict:
        return {"plataforma": self.platform, "chave": self.key, "microfone": self.mic,
                "saida_de_audio": self.output, "udp": self.udp, "e_call": self.is_call}


def evaluate(mic: str, output: str, udp: str) -> bool:
    """Microfone obrigatório; os outros sinais só vetam quando dizem "inativo"."""
    return mic == ACTIVE and INACTIVE not in (output, udp)


def classify_browser_title(title: str) -> str | None:
    for rx, platform in BROWSER_TITLE_RULES:
        if rx.search(title):
            return platform
    return None


# ----------------------------------------------------------------- sinal 1: microfone
def apps_using_microphone() -> list[str]:
    """Entradas do ConsentStore com o microfone em uso agora."""
    active: list[str] = []

    def walk(subkey: str) -> None:
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey)
        except OSError:
            return
        with key:
            i = 0
            while True:
                try:
                    name = winreg.EnumKey(key, i)
                except OSError:
                    break
                i += 1
                if name == "NonPackaged":
                    walk(subkey + "\\NonPackaged")
                    continue
                try:
                    with winreg.OpenKey(key, name) as app:
                        start, _ = winreg.QueryValueEx(app, "LastUsedTimeStart")
                        stop, _ = winreg.QueryValueEx(app, "LastUsedTimeStop")
                except OSError:
                    continue
                if stop == 0 and start > 0:
                    active.append(name)

    walk(MIC_STORE)
    return active


# ----------------------------------------------------------------- sinal 2: saída de áudio
def active_output_processes() -> set[str] | None:
    """Executáveis (minúsculas) com sessão de reprodução ativa. None = indisponível."""
    try:
        from pycaw.pycaw import AudioUtilities

        names: set[str] = set()
        for s in AudioUtilities.GetAllSessions():
            if s.Process is not None and getattr(s, "State", 0) == 1:   # AudioSessionStateActive
                names.add(s.Process.name().lower())
        return names
    except Exception:
        log.debug("Sessões de áudio indisponíveis", exc_info=True)
        return None


# ----------------------------------------------------------------- sinal 3: UDP
def processes_with_udp(names: set[str]) -> set[str] | None:
    """Dos executáveis pedidos, quais têm socket UDP fora do loopback. None = indisponível."""
    try:
        import psutil

        found: set[str] = set()
        for p in psutil.process_iter(["name"]):
            n = (p.info.get("name") or "").lower()
            if n not in names or n in found:
                continue
            try:
                for c in p.net_connections(kind="udp"):
                    ip = c.laddr.ip if c.laddr else ""
                    if ip and not ip.startswith(("127.", "::1")) and c.laddr.port > 1024:
                        found.add(n)
                        break
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                continue
        return found
    except Exception:
        log.debug("Sockets UDP indisponíveis", exc_info=True)
        return None


def _window_titles(exe: str) -> list[str]:
    import psutil
    import win32gui
    import win32process

    pids = {p.pid for p in psutil.process_iter(["name"]) if (p.info.get("name") or "").lower() == exe}
    titles: list[str] = []

    def cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            text = win32gui.GetWindowText(hwnd)
            if text:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                if pid in pids:
                    titles.append(text)
        return True

    win32gui.EnumWindows(cb, None)
    return titles


class Detector:
    def __init__(self, cfg: dict):
        d = cfg["detection"]
        self.ignore = {p.lower() for p in d.get("ignore_processes", [])}
        self.browser_fallback = d.get("browser_fallback", True)
        self.use_audio = d.get("use_audio_sessions", True)
        self.use_udp = d.get("use_udp", True)
        self.last_evidence: list[Evidence] = []

    def candidates(self, entries: list[str]) -> list[Evidence]:
        """Sinal 1 + classificação por app/título (sem os sinais 2 e 3)."""
        found: dict[str, Evidence] = {}
        for entry in entries:
            low = entry.lower()
            if "#" in low:  # NonPackaged: caminho com '#' no lugar de '\'
                exe = low.split("#")[-1]
                if exe in self.ignore:
                    continue
                if exe in DESKTOP_APPS:
                    platform = DESKTOP_APPS[exe]
                    found.setdefault(platform, Evidence(platform, platform, "",
                                                        set(PLATFORM_PROCESSES.get(platform, {exe}))))
                elif exe in BROWSERS:
                    platform, title = None, ""
                    try:
                        for t in _window_titles(exe):
                            platform = classify_browser_title(t)
                            if platform:
                                title = t
                                break
                    except Exception:
                        log.exception("Falha lendo títulos de janela")
                    if not platform:
                        if not self.browser_fallback:
                            continue
                        platform = BROWSER_FALLBACK_LABEL
                    key = f"browser:{exe}"
                    found[key] = Evidence(key, platform, title, {exe})
            else:
                for prefix, platform in PACKAGED_PREFIXES.items():
                    if low.startswith(prefix):
                        found.setdefault(platform, Evidence(platform, platform, "",
                                                            set(PLATFORM_PROCESSES.get(platform, set()))))
                        break
        return list(found.values())

    def confirm(self, cands: list[Evidence], outputs: set[str] | None, udp: set[str] | None) -> list[Evidence]:
        for ev in cands:
            if outputs is not None and ev.processes:
                ev.output = ACTIVE if ev.processes & outputs else INACTIVE
            if udp is not None and ev.processes:
                ev.udp = ACTIVE if ev.processes & udp else INACTIVE
        return cands

    def poll(self) -> dict[str, CallSignal]:
        try:
            entries = apps_using_microphone()
        except Exception:
            log.exception("Falha lendo o registro do microfone")
            return {}
        cands = self.candidates(entries)
        if cands:
            procs = set().union(*(c.processes for c in cands))
            outputs = active_output_processes() if self.use_audio else None
            udp = processes_with_udp(procs) if self.use_udp else None
            self.confirm(cands, outputs, udp)
        self.last_evidence = cands
        return {ev.key: CallSignal(ev.key, ev.platform, ev.title) for ev in cands if ev.is_call}


def diagnose_report(cfg: dict) -> str:
    lines = ["Diagnóstico de detecção do ManageEngine CallNotes", "",
             "Deixe uma call aberta e rode de novo se a lista estiver vazia.", "",
             "Apps usando o microfone agora:"]
    try:
        lines += [f"  - {e}" for e in apps_using_microphone()] or ["  (nenhum)"]
    except Exception as e:
        lines.append(f"  erro: {e}")
    det = Detector(cfg)
    found = det.poll()
    lines += ["", "Candidatas e sinais (microfone / saída de áudio / UDP):"]
    lines += [f"  - {ev.platform}: {ev.mic} / {ev.output} / {ev.udp} -> {'CALL' if ev.is_call else 'ignorada'}"
              for ev in det.last_evidence] or ["  (nenhuma)"]
    outs = active_output_processes()
    lines += ["", "Processos tocando áudio: " + (", ".join(sorted(outs)) if outs else "(nenhum ou indisponível)")]
    lines += ["", "Calls reconhecidas:"]
    lines += [f"  - {s.platform}  [{s.key}]  {s.title}" for s in found.values()] or ["  (nenhuma)"]
    return "\n".join(lines) + "\n"


def diagnose() -> None:
    from .config import load_config
    print(diagnose_report(load_config()))
