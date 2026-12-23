"""Configuration: defaults < data/config.json < MAGICQ_* environment variables."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, fields
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = ROOT / "out"

# Hard guard rails: never read or write these.
FORBIDDEN_SUFFIXES = {".shw", ".sbk", ".xhw", ".wve"}
FORBIDDEN_PART_SUBSTR: tuple[str, ...] = ()  # add lower-case words here to put matching folders / files off limits
FORBIDDEN_PARTS_EXACT = {".git", ".venv", "node_modules", "__pycache__", "backuparchive"}
FORBIDDEN_PATH_FRAGMENTS = ("documents\\magicq", "documents/magicq", "program files\\chamsys", "program files/chamsys")


def is_forbidden_path(path: str | Path) -> bool:
    p = Path(path)
    low = str(p).lower()
    if any(frag in low for frag in FORBIDDEN_PATH_FRAGMENTS):
        return True
    if p.suffix.lower() in FORBIDDEN_SUFFIXES:
        return True
    for part in p.parts:
        pl = part.lower()
        if pl in FORBIDDEN_PARTS_EXACT or any(s in pl for s in FORBIDDEN_PART_SUBSTR):
            return True
    return False


@dataclass
class Config:
    host: str = "127.0.0.1"
    osc_port: int = 8000
    http_port: int = 8080
    feedback_port: int = 9000
    cmd_delay_s: float = 0.04          # pause between UDP commands (UDP has no ack, keeps order)
    http_timeout_s: float = 4.0
    dry_run: bool = False               # when true nothing is sent, ops are only logged
    standard_fx: bool = True            # FX words (circle, dim chase...) -> standard MagicQ FX via GUI
    allow_gui: bool = True              # drive the MagicQ PC window (mouse/keyboard) for things OSC/HTTP cannot do
    allow_write: bool = True            # Record / Update / palette record (still needs confirm=true per call)
    docs_roots: list[str] = field(default_factory=lambda: [str(ROOT / "docs")])
    manual_pdf: str = str(DATA / "manual.pdf")   # put the MagicQ manual here for search_docs
    manual_txt: str = str(DATA / "manual.txt")
    audit_log: str = str(DATA / "audit.jsonl")
    # How to tap tempo for each Speed Master, e.g. {"3": {"osc": "/sp3"}} (Automation rule) or {"3": {"exec": [page, item]}}
    speed_taps: dict = field(default_factory=dict)
    # Extra OSC addresses (Automation rules) that osc_raw may use, besides built-ins.
    osc_custom: list[str] = field(default_factory=list)
    max_groups_per_call: int = 64

    @classmethod
    def load(cls) -> "Config":
        cfg = cls()
        cfile = DATA / "config.json"
        if cfile.exists():
            try:
                raw = json.loads(cfile.read_text(encoding="utf-8"))
                for f in fields(cls):
                    if f.name in raw:
                        setattr(cfg, f.name, raw[f.name])
            except Exception as exc:  # broken config must not kill the server
                print(f"[magicq] bad config.json ignored: {exc}")
        env = os.environ
        mapping = {
            "MAGICQ_HOST": ("host", str), "MAGICQ_OSC_PORT": ("osc_port", int),
            "MAGICQ_HTTP_PORT": ("http_port", int), "MAGICQ_FEEDBACK_PORT": ("feedback_port", int),
            "MAGICQ_CMD_DELAY": ("cmd_delay_s", float),
            "MAGICQ_DRY_RUN": ("dry_run", lambda v: v.lower() in ("1", "true", "yes")),
            "MAGICQ_ALLOW_WRITE": ("allow_write", lambda v: v.lower() in ("1", "true", "yes")),
            "MAGICQ_STANDARD_FX": ("standard_fx", lambda v: v.lower() in ("1", "true", "yes")),
            "MAGICQ_ALLOW_GUI": ("allow_gui", lambda v: v.lower() in ("1", "true", "yes")),
            "MAGICQ_MANUAL_PDF": ("manual_pdf", str),
        }
        for key, (attr, conv) in mapping.items():
            if key in env and env[key] != "":
                setattr(cfg, attr, conv(env[key]))
        return cfg
