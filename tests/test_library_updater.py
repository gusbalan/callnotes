import json
from datetime import date, datetime

from callnotes import library, updater
from callnotes.output import save_note
from callnotes.pipeline import build_meta
from callnotes.transcriber import Segment


def _ata(title):
    return {"titulo": title, "participantes": ["Gustavo", "Marina"], "visao_geral": "POC do PAM360",
            "topicos": [{"titulo": "Licenciamento", "pontos": []}], "itens_de_acao": [],
            "proximos_passos": [], "email": {"assunto": "a", "corpo": "b"}}


def test_each_meeting_is_stored_separately_and_listed(tmp_path):
    m1 = build_meta("Zoom", "", "", datetime(2026, 10, 19, 9, 0), 600)
    m2 = build_meta("Microsoft Teams", "", "", datetime(2026, 10, 20, 14, 30), 2700)
    f1 = save_note(_ata("Kickoff Acme"), m1, [Segment(0, 1, "Gustavo", "oi")], tmp_path)
    f2 = save_note(_ata("Demo ADAudit"), m2, [Segment(65, 66, "Participantes", "olá"),
                                             Segment(70, 71, "Gustavo", "tudo bem")], tmp_path)
    f3 = save_note(_ata("Demo ADAudit"), m2, [], tmp_path)          # mesmo título e horário
    assert len({f1, f2, f3}) == 3

    meetings = library.list_meetings(tmp_path)
    assert [m.title for m in meetings][:2] == ["Demo ADAudit", "Demo ADAudit"]
    assert meetings[0].platform == "Microsoft Teams" and meetings[0].duration_min == 45
    assert meetings[0].subtitle() == "14:30 · Microsoft Teams · 45 min"
    assert json.loads((f2 / "ata.json").read_text(encoding="utf-8"))["meta"]["started_at"].startswith("2026-10-20T14:30")

    assert [m.title for m in library.filter_meetings(meetings, "kickoff")] == ["Kickoff Acme"]
    assert len(library.filter_meetings(meetings, "marina licenciamento")) == 3
    assert [m.title for m in library.filter_meetings(meetings, "19/10")] == ["Kickoff Acme"]

    rows = library.load_transcript(f2)
    assert rows == [("00:01:05", "Participantes", "olá"), ("00:01:10", "Gustavo", "tudo bem")]

    library.delete_meeting(f1)
    assert len(library.list_meetings(tmp_path)) == 2


def test_group_labels():
    today = date(2026, 10, 22)  # quinta-feira
    assert library.group_label(date(2026, 10, 22), today) == "Hoje"
    assert library.group_label(date(2026, 10, 21), today) == "Ontem"
    assert library.group_label(date(2026, 10, 19), today) == "Esta semana"
    assert library.group_label(date(2026, 10, 2), today) == "Este mês"
    assert library.group_label(date(2026, 8, 2), today) == "Agosto de 2026"


def test_old_meetings_without_meta_still_listed(tmp_path):
    folder = tmp_path / "2026-09-01_1015_antiga"
    folder.mkdir()
    (folder / "ata.json").write_text(json.dumps({"titulo": "Antiga"}), encoding="utf-8")
    (m,) = library.list_meetings(tmp_path)
    assert m.started_at == datetime(2026, 9, 1, 10, 15)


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
    try:
        updater.download(bad, tmp_path)
        raise AssertionError("deveria falhar")
    except RuntimeError:
        assert not (tmp_path / bad.name).exists()
