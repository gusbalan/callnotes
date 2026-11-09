"""Detecção de calls no Windows.

Estratégia (a mesma usada por ferramentas como o Granola):
1. O Windows registra, em tempo real, quais apps estão usando o microfone em
   HKCU\\...\\CapabilityAccessManager\\ConsentStore\\microphone
   (LastUsedTimeStop == 0 significa "em uso agora").
2. Se o app for Teams / Zoom / Zoho Meeting (desktop) -> call detectada.
3. Se for um navegador, olha o título das janelas para descobrir se é
   Google Meet, Zoho Meeting, Teams web ou Zoom web.

Diagnóstico: `python -m callnotes detect` mostra o que está usando o microfone.
"""
from __future__ import annotations

import logging
import re
import sys
from dataclasses import dataclass

log = logging.getLogger(__name__)

if sys.platform == "win32":  # imports só existem no Windows
    import winreg

    import psutil
    import win32gui
    import win32process

MIC_STORE = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"

# Apps desktop (nome do executável em minúsculas -> plataforma)
DESKTOP_APPS = {
    "ms-teams.exe": "Microsoft Teams",      # Teams novo (quando aparece como NonPackaged)
    "teams.exe": "Microsoft Teams",         # Teams clássico
    "zoom.exe": "Zoom",
    "zohomeeting.exe": "Zoho Meeting",
    "zoho meeting.exe": "Zoho Meeting",
    "zohomeetingapp.exe": "Zoho Meeting",
}

# Apps empacotados (MSIX / Store) -> prefixo do nome do pacote
PACKAGED_PREFIXES = {
    "msteams": "Microsoft Teams",
    "microsoftteams": "Microsoft Teams",
    "zoom": "Zoom",
    "zohomeeting": "Zoho Meeting",
}

BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe",
            "opera.exe", "vivaldi.exe", "arc.exe"}

# Ordem importa: regras mais específicas primeiro
BROWSER_TITLE_RULES = [
    (re.compile(r"zoho\s*meeting|meeting\.zoho", re.I), "Zoho Meeting"),
    (re.compile(r"\bMeet\b|meet\.google\.com", re.I), "Google Meet"),
    (re.compile(r"Microsoft Teams|\|\s*Teams\b|teams\.microsoft", re.I), "Microsoft Teams (web)"),
    (re.compile(r"\bZoom\b", re.I), "Zoom (web)"),
]
BROWSER_FALLBACK_LABEL = "Call no navegador"


@dataclass(frozen=True)
class CallSignal:
    key: str        # identificador estável enquanto a call durar
    platform: str
    title: str = ""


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


def classify_browser_title(title: str) -> str | None:
    for rx, platform in BROWSER_TITLE_RULES:
        if rx.search(title):
            return platform
    return None


def _window_titles(exe: str) -> list[str]:
    pids = {p.pid for p in psutil.process_iter(["name"])
            if (p.info.get("name") or "").lower() == exe}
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

    def poll(self) -> dict[str, CallSignal]:
        found: dict[str, CallSignal] = {}
        try:
            entries = apps_using_microphone()
        except Exception:
            log.exception("Falha lendo o registro do microfone")
            return found

        for entry in entries:
            low = entry.lower()
            if "#" in low:  # NonPackaged: caminho com '#' no lugar de '\'
                exe = low.split("#")[-1]
                if exe in self.ignore:
                    continue
                if exe in DESKTOP_APPS:
                    platform = DESKTOP_APPS[exe]
                    found[platform] = CallSignal(platform, platform)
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
                    found[key] = CallSignal(key, platform, title)
            else:
                for prefix, platform in PACKAGED_PREFIXES.items():
                    if low.startswith(prefix):
                        found[platform] = CallSignal(platform, platform)
                        break
        return found


def diagnose_report(cfg: dict) -> str:
    lines = ["Diagnóstico de detecção do CallNotes", "",
             "Deixe uma call aberta e rode de novo se a lista estiver vazia.", "",
             "Apps usando o microfone agora:"]
    try:
        lines += [f"  - {e}" for e in apps_using_microphone()] or ["  (nenhum)"]
    except Exception as e:
        lines.append(f"  erro: {e}")
    lines += ["", "Calls reconhecidas:"]
    found = Detector(cfg).poll()
    lines += [f"  - {s.platform}  [{s.key}]  {s.title}" for s in found.values()] or ["  (nenhuma)"]
    return "\n".join(lines) + "\n"


def diagnose() -> None:
    from .config import load_settings as load_config
    print(diagnose_report(load_config()))
