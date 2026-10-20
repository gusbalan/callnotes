"""Notificações nativas do Windows (toast)."""
from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger(__name__)


def toast(title: str, msg: str, launch: str | Path | None = None) -> None:
    try:
        from winotify import Notification

        target = Path(launch).resolve().as_uri() if launch else ""
        Notification(app_id="CallNotes", title=title, msg=msg, launch=target).show()
    except Exception:
        log.info("[toast] %s — %s", title, msg)
