"""Telegram notifications to the operator (bot token + user id are read from an env file, never stored/printed).

Optional. Path: MAGICQ_NOTIFY_ENV, default data/notify.env
Keys: TELEGRAM_BOT_TOKEN, TELEGRAM_ADMIN_USER_ID
"""
from __future__ import annotations

import os
from pathlib import Path

import httpx

DEFAULT_ENV = Path(__file__).resolve().parent.parent / "data" / "notify.env"


def _load(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def send(text: str, env_path: str | None = None) -> dict:
    """Send `text` (<=3500 chars) to the operator. Returns {ok, error?}. The token never appears in the result."""
    path = Path(env_path or os.environ.get("MAGICQ_NOTIFY_ENV") or DEFAULT_ENV)
    try:
        cfg = _load(path)
        token, chat = cfg["TELEGRAM_BOT_TOKEN"], cfg["TELEGRAM_ADMIN_USER_ID"]
    except (OSError, KeyError) as exc:
        return {"ok": False, "error": f"notify config unavailable: {type(exc).__name__}"}
    try:
        r = httpx.post(f"https://api.telegram.org/bot{token}/sendMessage",
                       json={"chat_id": chat, "text": text[:3500]}, timeout=15)
        ok = r.status_code == 200 and r.json().get("ok", False)
        return {"ok": ok} if ok else {"ok": False, "error": f"telegram HTTP {r.status_code}"}
    except httpx.HTTPError as exc:
        return {"ok": False, "error": type(exc).__name__}
