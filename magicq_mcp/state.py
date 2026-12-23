"""Read-only parsing of MagicQ web pages (group/palette/playback/exec windows)."""
from __future__ import annotations

import html as _html
import re

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<(br|/tr|/p|/caption)[^>]*>", "\n", raw)
    raw = _TAG.sub(" ", raw)
    lines = [_WS.sub(" ", _html.unescape(ln)).strip() for ln in raw.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def td_cells(raw: str) -> list[str]:
    cells = re.split(r"(?i)<TD[^>]*>", raw)[1:]
    out = []
    for c in cells:
        c = re.split(r"(?i)<TR|</TABLE", c)[0]
        out.append(_WS.sub(" ", _html.unescape(_TAG.sub(" ", c))).strip())
    return out


def groups(raw: str) -> list[dict]:
    out = []
    for c in td_cells(raw):
        m = re.match(r"^G(\d+)(?:\s+(.*))?$", c)
        if not m:
            continue
        rest = (m.group(2) or "").strip()
        count = None
        name = rest
        mm = re.match(r"^(.*?)(?:\s+)?(\d+)$", rest)
        if mm:
            name, count = mm.group(1).strip(), int(mm.group(2))
        out.append({"id": int(m.group(1)), "name": name, "heads": count, "empty": not rest})
    return out


def palettes(raw: str, prefix: str) -> list[dict]:
    out = []
    for c in td_cells(raw):
        m = re.match(rf"^{prefix}(\d+)(?:\s+(.*))?$", c)
        if m:
            out.append({"id": int(m.group(1)), "name": (m.group(2) or "").strip(), "empty": not m.group(2)})
    return out


def playbacks(raw: str) -> list[dict]:
    out = []
    for c in td_cells(raw):
        m = re.match(r"^PB(\d+)(?:\s+(.*))?$", c)
        if m:
            out.append({"pb": int(m.group(1)), "text": (m.group(2) or "").strip(), "empty": not m.group(2)})
    return out


def exec_buttons(raw: str) -> dict:
    title = re.search(r"<CAPTION><EM>(.*?)</EM>", raw, re.I | re.S)
    buttons = []
    for m in re.finditer(r'<INPUT[^>]*name="(\d+)"[^>]*value="([^"]*)"([^>]*)>', raw, re.I):
        style = re.search(r'background-color:(\w+)', m.group(3) or "")
        buttons.append({"item": int(m.group(1)), "name": _html.unescape(m.group(2)).strip(),
                        "color": style.group(1) if style else None})
    return {"title": _WS.sub(" ", title.group(1)).strip() if title else None, "buttons": buttons}


_BPM_RE = re.compile(r"Tap\s+SP(\d+)\s+([\d.]+)\s*BPM", re.I)


def speed_masters(raw: str) -> dict[int, float]:
    """BPM per speed master visible as 'Tap SPn 128.2 BPM' buttons on the current Execute page."""
    return {int(m.group(1)): float(m.group(2)) for m in _BPM_RE.finditer(_html.unescape(raw))}
