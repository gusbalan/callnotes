"""Atualização automática pelo GitHub Releases.

O app consulta periodicamente as releases do repositório configurado
(updates.repo) e escolhe a de maior versão que tenha o instalador, baixa o instalador em segundo plano e, quando você clicar em
"Atualizar agora" (ou sozinho, com updates.auto_install), roda o instalador em
modo silencioso. O instalador fecha o CallNotes, atualiza e o reabre.

Só são consideradas releases publicadas (não rascunho/pré-release) com um
asset chamado CallNotes-Setup-<versão>.exe. Se a API informar o SHA-256 do
asset, o download é verificado antes de executar.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .models import ModelFile, download_file

log = logging.getLogger(__name__)

ASSET_RE = re.compile(r"^CallNotes-Setup-(\d+(?:\.\d+)*)\.exe$", re.I)


@dataclass
class UpdateInfo:
    version: str
    url: str
    name: str
    size: int
    sha256: str | None
    notes: str
    page: str


def parse_version(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", v or "")
    return tuple(int(n) for n in nums[:4]) or (0,)


def is_newer(candidate: str, current: str) -> bool:
    return parse_version(candidate) > parse_version(current)


def pick_update(release: dict, current: str) -> UpdateInfo | None:
    if release.get("draft") or release.get("prerelease"):
        return None
    version = (release.get("tag_name") or "").lstrip("vV")
    if not version or not is_newer(version, current):
        return None
    for a in release.get("assets") or []:
        if ASSET_RE.match(a.get("name", "")):
            digest = a.get("digest") or ""
            return UpdateInfo(version=version, url=a["browser_download_url"], name=a["name"],
                              size=int(a.get("size") or 0),
                              sha256=digest.split(":", 1)[1] if digest.startswith("sha256:") else None,
                              notes=release.get("body") or "", page=release.get("html_url") or "")
    return None


def pick_best(releases: list[dict], current: str) -> UpdateInfo | None:
    """Entre todas as releases, a de maior versão com um CallNotes-Setup-X.Y.Z.exe.

    Não usa a "última release" do GitHub porque o mesmo repositório publica outros pacotes
    (ex.: me-callnotes-agent-v0.1.0), que podem ficar marcados como "latest"."""
    best: UpdateInfo | None = None
    for release in releases or []:
        info = pick_update(release, current)
        if info and (best is None or is_newer(info.version, best.version)):
            best = info
    return best


def check(repo: str, current: str, timeout: int = 20) -> UpdateInfo | None:
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/releases?per_page=50",
        headers={"Accept": "application/vnd.github+json", "User-Agent": f"CallNotes/{current}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            releases = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:   # repositório inexistente ou privado
            log.info("Nenhuma release pública encontrada em %s", repo)
            return None
        raise
    return pick_best(releases, current)


def download(info: UpdateInfo, dest_dir: Path) -> Path:
    dest = Path(dest_dir) / info.name
    if not dest.exists():
        download_file(ModelFile(f"Atualização {info.version}", info.url, dest))
    if info.size and dest.stat().st_size != info.size:
        dest.unlink(missing_ok=True)
        raise RuntimeError("Download da atualização incompleto")
    if info.sha256:
        h = hashlib.sha256()
        with open(dest, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        if h.hexdigest().lower() != info.sha256.lower():
            dest.unlink(missing_ok=True)
            raise RuntimeError("Assinatura SHA-256 da atualização não confere")
    return dest


def install(installer: Path) -> None:
    """Roda o instalador em modo silencioso, desacoplado deste processo."""
    flags = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(installer), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                      "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"],
                     close_fds=True, creationflags=flags)


def cleanup(dest_dir: Path, keep: str | None = None) -> None:
    for p in Path(dest_dir).glob("CallNotes-Setup-*.exe*"):
        if p.name != keep:
            p.unlink(missing_ok=True)
