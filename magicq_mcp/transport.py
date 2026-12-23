"""Low-level transport to a running MagicQ: OSC (UDP) for control, HTTP for reading state.

Everything that leaves this module is validated, logged to an audit file and can be
dry-run. Show files are never touched (see config.is_forbidden_path / project CLAUDE.md).
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pythonosc.udp_client import SimpleUDPClient

from .config import Config


class Blocked(Exception):
    """Raised when a command is refused by the safety layer."""


# CREP "H" programming commands that must never be sent (save/load/import/shutdown/emergency).
BLOCKED_H = {90, 91, 92, 93, 94, 112, 911, 999}
# CREP "H" commands that change show data -> need allow_write and an explicit confirm upstream.
WRITE_H = {19, 20, 21, 22, 23, 200, 201, 202, 203, 210, 211, 212, 213}

PLAYBACK_LETTERS = set("ARTUGSBFLJPIX")
_RPC_RE = re.compile(r"^(\d+(?:\.\d+)?(?:,-?\d+(?:\.\d+)?)*,?)([A-Za-z])$")

# Console-key OSC addresses that are plain UI keys.
CONSOLE_KEYS = {
    "/GRP", "/INT", "/FX", "/POS", "/COL", "/BEAM", "/NH", "/PV", "/LOC", "/HGH", "/SIN", "/ALL",
    "/L1", "/L2", "/L3", "/SET", "/INC", "/CLR", "/SHIFT",
}
# Console keys that change show data -> write-gated.
WRITE_KEYS = {"/UPD", "/REC", "/REM", "/MOVE", "/COPY"}

HTTP_PAGES = {
    "playbacks", "exec", "remote", "page", "macros", "wins", "patch", "outputs", "head_editor", "group",
    "intensity", "position", "colour", "beam", "palette_view", "prog", "cue", "cue_stack",
    "cue_stack_store", "cue_store", "fx", "fx_editor", "setup", "record_options", "media", "timeline",
    "help", "network", "index",
}


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class MagicQ:
    def __init__(self, cfg: Config | None = None):
        self.cfg = cfg or Config.load()
        self._client = SimpleUDPClient(self.cfg.host, self.cfg.osc_port)
        self._lock = threading.Lock()
        self.recent: deque[dict] = deque(maxlen=300)
        self._audit_path = Path(self.cfg.audit_log)
        self._last_send = 0.0

    # ------------------------------------------------------------------ audit
    def _audit(self, kind: str, detail: str, ok: bool = True, **extra: Any) -> dict:
        rec = {"ts": _utc(), "kind": kind, "detail": detail, "ok": ok, "dry_run": self.cfg.dry_run, **extra}
        self.recent.append(rec)
        try:
            self._audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self._audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return rec

    def _pace(self) -> None:
        wait = self.cfg.cmd_delay_s - (time.monotonic() - self._last_send)
        if wait > 0:
            time.sleep(wait)
        self._last_send = time.monotonic()

    # -------------------------------------------------------------------- OSC
    def _send(self, address: str, args: Any) -> None:
        with self._lock:
            self._pace()
            if not self.cfg.dry_run:
                self._client.send_message(address, args)

    def osc(self, address: str, *args: Any, allow_write: bool = False) -> dict:
        """Send an OSC message. Address is validated against known MagicQ addresses."""
        self._check_osc_address(address, allow_write)
        payload: Any = list(args) if args else []
        self._send(address, payload)
        return self._audit("osc", f"{address} {list(args)}" if args else address)

    def _check_osc_address(self, address: str, allow_write: bool) -> None:
        if not address.startswith("/") or len(address) > 120 or re.search(r"[\s#*?\[\]{}]", address):
            raise Blocked(f"bad OSC address: {address!r}")
        if address in WRITE_KEYS:
            if not (self.cfg.allow_write and allow_write):
                raise Blocked(f"{address} changes show data: needs allow_write and confirm")
            return
        if address in CONSOLE_KEYS or address in set(self.cfg.osc_custom):
            return
        if re.match(r"^/pb/\d{1,3}(/(go|flash|pause|release|\d+(\.\d+)?))?$", address):
            return
        if re.match(r"^/exec/(\d+|[^/]+)(/[^/]+)?$", address):
            return
        if address in ("/dbo", "/swap", "/rpc") or address.startswith("/feedback/") or address.startswith("/10Scene/"):
            return
        raise Blocked(f"OSC address not allowed: {address} (add it to osc_custom in data/config.json)")

    # -------------------------------------------------------------- CREP /rpc
    def classify_rpc(self, cmd: str) -> tuple[str, int | None]:
        """Return (letter, number-if-H). Raises Blocked on anything unsafe or malformed."""
        c = re.sub(r"[\s]", "", cmd)
        m = _RPC_RE.match(c)
        if not m:
            raise Blocked(f"not a single CREP command: {cmd!r}")
        letter = m.group(2).upper()
        if letter == "H":
            num = int(float(m.group(1).split(",")[0]))
            if num in BLOCKED_H:
                raise Blocked(f"CREP {num}H is never allowed (save/load/import/shutdown/emergency)")
            return "H", num
        if letter not in PLAYBACK_LETTERS:
            raise Blocked(f"unknown CREP command letter: {letter}")
        return letter, None

    def rpc(self, cmd: str, *, allow_write: bool = False) -> dict:
        """Send ONE ChamSys remote command through OSC /rpc (e.g. '04,1,H', '2G', '8,2,50J')."""
        letter, num = self.classify_rpc(cmd)
        if num in WRITE_H and not (self.cfg.allow_write and allow_write):
            raise Blocked(f"CREP {num}H writes into the show: needs allow_write and confirm=true")
        c = re.sub(r"\s", "", cmd)
        self._send("/rpc", [c])
        return self._audit("rpc", c, write=num in WRITE_H)

    # ----------------------------------------------------------- exec / pb
    def exec_item(self, page: int, item: int | str, action: str = "press", level: float | None = None) -> dict:
        """Execute-window item. press = no arg (clean tap/toggle). Never send 1 then 0 for tap buttons."""
        addr = f"/exec/{int(page)}/{item}"
        if action == "press":
            return self.osc(addr)
        if action == "on":
            return self.osc(addr, 1)
        if action == "off":
            return self.osc(addr, 0)
        if action == "level":
            if level is None or not 0 <= level <= 1:
                raise Blocked("level must be 0..1")
            return self.osc(addr, float(level))
        raise Blocked(f"unknown exec action {action!r}")

    # ------------------------------------------------------------------- HTTP
    SELECT_EXPR = re.compile(r"^GP\d{1,4}(\+\d{1,4}){0,40}$")

    def select_groups_expr(self, groups: list[int]) -> str:
        """Select several groups at once through the web remote command line ('GP1+2+3', in this order).
        Unlike CREP 04,g,H (which REPLACES the selection) this adds all groups. Raises ValueError if MagicQ rejects it."""
        expr = "GP" + "+".join(str(int(g)) for g in groups)
        if not self.SELECT_EXPR.match(expr) or len(expr) > 150:
            raise ValueError(f"bad group expression {expr!r}")
        if self.cfg.dry_run:
            self._audit("remote", expr)
            return expr
        self._pace()
        url = f"http://{self.cfg.host}:{self.cfg.http_port}/remote.html?ans=" + urllib.parse.quote(expr, safe="")
        try:
            with urllib.request.urlopen(url, timeout=self.cfg.http_timeout_s) as r:
                body = r.read().decode("latin-1", "replace")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            raise ConnectionError(f"remote.html unreachable: {exc}")
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", body))
        if "nvalid" in text or "Selected" not in text:
            self._audit("remote", expr, ok=False)
            raise ValueError(f"MagicQ rejected the selection {expr!r}: {text.strip()[:80]}")
        self._audit("remote", expr)
        return expr

    def http_get(self, page: str, params: dict | None = None) -> str:
        name = page.strip("/").removesuffix(".html")
        if name not in HTTP_PAGES:
            raise Blocked(f"HTTP page not allowed: {page}")
        if name == "exec" and params:
            raise Blocked("press Execute items through OSC (exec_item), not exec.html?N=x")
        url = f"http://{self.cfg.host}:{self.cfg.http_port}/{name}.html"
        if name == "network":
            url = f"http://{self.cfg.host}:{self.cfg.http_port}/network"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        try:
            with urllib.request.urlopen(url, timeout=self.cfg.http_timeout_s) as r:
                raw = r.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            self._audit("http", url, ok=False, error=str(exc))
            raise ConnectionError(f"MagicQ web server not reachable at {url}: {exc}") from exc
        return raw.decode("utf-8", errors="replace")

    def ping(self) -> dict:
        try:
            self.http_get("playbacks")
            return {"http": True, "host": self.cfg.host, "http_port": self.cfg.http_port}
        except ConnectionError as exc:
            return {"http": False, "error": str(exc)}
