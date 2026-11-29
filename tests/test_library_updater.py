import json
from datetime import date, datetime

import pytest

from callnotes import library, output, updater
from callnotes.transcriber import Segment


def _conv(tmp_path, platform, when, title, parts=()):
    folder = output.new_conversation(tmp_path, output.build_meta(platform, "", when, 2700))
    ata = {"titulo": title, "visao_geral": "POC do PAM360", "topicos": [{"titulo": "Licenciamento", "pontos": []}],
           "partes": [{"nome": n, "empresa": "Acme"} for n in parts], "participantes": list(parts),
           "relevancia": {}, "email": {"assunto": "a", "corpo": "b"}}
    output.save_analysis(folder, ata, [Segment(65, 66, "system", "olá"), Segment(70, 71, "mic", "tudo bem")],
                         "Gustavo")
    return folder


def test_conversations_listed_searched_and_deleted(tmp_path):
    f1 = _conv(tmp_path, "Zoom", datetime(2026, 10, 19, 9, 0), "Kickoff Acme")
    f2 = _conv(tmp_path, "Microsoft Teams", datetime(2026, 10, 20, 14, 30), "Demo ADAudit", ["Marina"])
    f3 = _conv(tmp_path, "Microsoft Teams", datetime(2026, 10, 20, 14, 30), "Demo ADAudit")
    assert len({f1, f2, f3}) == 3

    meetings = library.list_meetings(tmp_path)
    assert [m.title for m in meetings][:2] == ["Demo ADAudit", "Demo ADAudit"]
    assert meetings[0].platform == "Microsoft Teams" and meetings[0].duration_min == 45
    assert meetings[0].subtitle() == "14:30 · Microsoft Teams · 45 min" and meetings[0].status == "pronta"
    d = meetings[0].to_dict()
    assert d["id"] == meetings[0].folder.name and d["group"]

    assert [m.title for m in library.filter_meetings(meetings, "kickoff")] == ["Kickoff Acme"]
    assert len(library.filter_meetings(meetings, "marina licenciamento")) == 1     # busca nas partes
    assert [m.title for m in library.filter_meetings(meetings, "19/10")] == ["Kickoff Acme"]

    assert library.find(tmp_path, f2.name) == f2.resolve()
    with pytest.raises(FileNotFoundError):
        library.find(tmp_path, "..\\..\\Windows")

    library.delete_meeting(f1)
    assert len(library.list_meetings(tmp_path)) == 2


def test_v03_meetings_still_readable(tmp_path):
    folder = tmp_path / "2026-09-01_1015_antiga"
    folder.mkdir()
    (folder / "ata.json").write_text(json.dumps({"titulo": "Antiga", "participantes": ["Gustavo"]}), encoding="utf-8")
    (folder / "transcricao.txt").write_text("[00:01:05] Participantes: olá\n[00:01:10] Gustavo: tudo bem\n",
                                            encoding="utf-8")
    (m,) = library.list_meetings(tmp_path)
    assert m.started_at == datetime(2026, 9, 1, 10, 15) and m.status == "pronta"
    segs = library.load_segments(folder, "Gustavo")
    assert [(s.start, s.channel, s.text) for s in segs] == [(65, "system", "olá"), (70, "mic", "tudo bem")]


def test_group_labels():
    today = date(2026, 10, 22)  # quinta-feira
    assert library.group_label(date(2026, 10, 22), today) == "Hoje"
    assert library.group_label(date(2026, 10, 21), today) == "Ontem"
    assert library.group_label(date(2026, 10, 19), today) == "Esta semana"
    assert library.group_label(date(2026, 10, 2), today) == "Este mês"
    assert library.group_label(date(2026, 8, 2), today) == "Agosto de 2026"


def _release(tag, assets, **kw):
    return {"tag_name": tag, "draft": False, "prerelease": False, "html_url": "u", "body": "",
            "assets": assets, **kw}


def test_update_selection():
    asset = {"name": "CallNotes-Setup-0.4.0.exe", "browser_download_url": "https://x/s.exe",
             "size": 10, "digest": "sha256:abc"}
    info = updater.pick_update(_release("v0.4.0", [asset]), "0.3.0")
    assert info.version == "0.4.0" and info.sha256 == "abc" and info.url == "https://x/s.exe"
    assert updater.pick_update(_release("v0.3.0", [asset]), "0.3.0") is None
    assert updater.pick_update(_release("v0.4.0", [asset], prerelease=True), "0.3.0") is None
    offline = {"name": "CallNotes-Setup-Offline-0.4.0.exe", "browser_download_url": "x", "size": 1}
    assert updater.pick_update(_release("v0.4.0", [offline]), "0.3.0") is None
    assert updater.is_newer("0.10.0", "0.9.9") and not updater.is_newer("0.3", "0.3.0")


def test_best_release_ignores_other_packages():
    def setup(v):
        return {"name": f"CallNotes-Setup-{v}.exe", "browser_download_url": f"https://x/{v}.exe", "size": 1}

    releases = [   # ordem da API: mais recente primeiro
        _release("me-callnotes-agent-v0.2.0", [{"name": "ManageEngine-CallNotes-Agent-Setup-0.2.0.exe",
                                                "browser_download_url": "a", "size": 1}]),
        _release("v0.5.0-rc1", [setup("0.5.0")], prerelease=True),
        _release("v0.4.1", [setup("0.4.1")]),
        _release("v0.10.0", [{"name": "CallNotes-Setup-Offline-0.10.0.exe", "browser_download_url": "o", "size": 1}]),
        _release("v0.4.0", [setup("0.4.0")]),
        _release("v0.3.0", [setup("0.3.0")]),
    ]
    best = updater.pick_best(releases, "0.4.0")
    assert best.version == "0.4.1" and best.url == "https://x/0.4.1.exe"
    assert updater.pick_best(releases, "0.4.1") is None
    assert updater.pick_best([], "0.4.0") is None


def test_check_lists_all_releases(monkeypatch):
    import io
    import json as _json

    seen = {}

    def fake_urlopen(req, timeout=0):
        seen["url"] = req.full_url
        body = [_release("me-callnotes-agent-v0.1.0", []),
                _release("v0.4.2", [{"name": "CallNotes-Setup-0.4.2.exe", "browser_download_url": "u", "size": 1}])]
        return io.BytesIO(_json.dumps(body).encode())

    monkeypatch.setattr(updater.urllib.request, "urlopen", fake_urlopen)
    assert updater.check("gusbalan/callnotes", "0.4.0").version == "0.4.2"
    assert seen["url"].endswith("/repos/gusbalan/callnotes/releases?per_page=50")


def test_update_download_verifies_sha(tmp_path, monkeypatch):
    import hashlib

    payload = b"instalador"

    def fake_download(mf, *a, **k):
        mf.dest.write_bytes(payload)
        return True

    monkeypatch.setattr(updater, "download_file", fake_download)
    good = updater.UpdateInfo("0.4.0", "u", "CallNotes-Setup-0.4.0.exe", len(payload),
                              hashlib.sha256(payload).hexdigest(), "", "")
    assert updater.download(good, tmp_path).read_bytes() == payload
    bad = updater.UpdateInfo("0.5.0", "u", "CallNotes-Setup-0.5.0.exe", len(payload), "00", "", "")
    with pytest.raises(RuntimeError):
        updater.download(bad, tmp_path)
    assert not (tmp_path / bad.name).exists()
