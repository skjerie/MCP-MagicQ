"""High-level programming of MagicQ: groups, palettes, FX, playbacks, recording.

Everything is expressed as a list of `Op`s first (so it can be previewed / dry-run) and
executed afterwards by `Console.run`. All traffic is OSC /rpc (CREP) + OSC /exec, as proven
on MagicQ PC 1.9.9.x (see the project docs/MAGICQ_REMOTE_CONTROL_REFERENCE.md).
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from . import state
from .fxwords import DIR_INFO, KIND_INFO, lookup, norm
from .transport import Blocked, MagicQ

ATTR = {
    "intensity": 0, "mode": 1, "shutter": 2, "strobe": 2, "iris": 3, "pan": 4, "tilt": 5,
    "col1": 6, "colour1": 6, "col2": 7, "colour2": 7, "gobo1": 8, "gobo2": 9, "rotate1": 10, "rotate2": 11,
    "focus": 12, "zoom": 13, "fx1": 14, "fx2": 15, "cyan": 16, "magenta": 17, "yellow": 18, "colmix": 19,
    "col3": 26, "col4": 27, "gobo3": 28, "gobo4": 29, "frost1": 32, "frost2": 33,
    "pos1": 46, "pos2": 47, "pos3": 48, "pos4": 49, "pos5": 50, "pos6": 51,
}
PALETTE_CMD = {"position": 10, "colour": 11, "color": 11, "beam": 12}
RECORD_PALETTE_CMD = {"position": 20, "colour": 21, "color": 21, "beam": 22}
RECORD_MODE_CMD = {"new": 200, "replace": 201, "merge": 202, "remove": 203}


@dataclass
class Op:
    kind: str                     # rpc | exec | osc | sleep | bpm
    args: tuple = ()
    note: str = ""
    write: bool = False

    def text(self) -> str:
        if self.kind == "rpc":
            return f"/rpc {self.args[0]}"
        if self.kind == "exec":
            return f"/exec/{self.args[0]}/{self.args[1]} [{self.args[2]}]"
        if self.kind == "osc":
            return " ".join(str(a) for a in self.args)
        if self.kind == "select":
            return "remote GP" + "+".join(str(a) for a in self.args)
        if self.kind == "sleep":
            return f"sleep {self.args[0]}s"
        if self.kind == "bpm":
            return f"tap SP{self.args[0]} -> {self.args[1]} BPM"
        return str(self)


def _int(v: Any, lo: int, hi: int, what: str) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be an integer, got {v!r}")
    if not lo <= n <= hi:
        raise ValueError(f"{what} must be {lo}..{hi}, got {n}")
    return n


def _cue_arg(cue: Any) -> str | None:
    if cue in (None, "", 0):
        return None
    s = str(cue).strip()
    if not re.match(r"^\d+(\.\d+)?$", s):
        raise ValueError(f"bad cue id {cue!r}")
    return s


class Console:
    def __init__(self, mq: MagicQ):
        self.mq = mq

    # ======================================================== op builders
    def ops_select_groups(self, groups: list[int], keep_programmer: bool = True) -> list[Op]:
        """Deselect everything then select the groups strictly in the given order (order matters for FX spread)."""
        if not groups:
            raise ValueError("groups list is empty")
        if len(groups) > self.mq.cfg.max_groups_per_call:
            raise ValueError(f"too many groups ({len(groups)})")
        ids = [_int(g, 1, 9999, "group") for g in groups]
        ops = [Op("rpc", ("03H",), "deselect all heads")]
        if not keep_programmer:
            ops.append(Op("rpc", ("09H",), "clear programmer"))
        # CREP 04,g,H REPLACES the selection (3 sends -> only the last group). The web remote
        # command line 'GP1+2+3' adds every group, in the given order, without touching console settings.
        ops.append(Op("select", tuple(ids), "select groups " + "+".join(map(str, ids))))
        return ops

    def ops_step(self, step: dict) -> list[Op]:
        """One programming step: select -> palettes -> intensity -> attributes -> FX.

        step keys: groups [ints in selection order] | heads {start,end} | position|colour|beam palette id,
        intensity 0..100, fade (s), attributes {name: value}, locate bool,
        fx {kind, direction, spread, width, bpm, speed_master}
        """
        ops: list[Op] = []
        if step.get("groups"):
            ops += self.ops_select_groups([int(g) for g in step["groups"]])
        elif step.get("heads"):
            h = step["heads"]
            s = _int(h["start"], 1, 100000, "head start")
            e = h.get("end")
            ops.append(Op("rpc", ("03H",), "deselect all heads"))
            ops.append(Op("rpc", (f"01,{s},{_int(e, s, 100000, 'head end')}H" if e else f"01,{s}H",), "select heads"))
        included = False
        for kind in ("position", "colour", "beam"):
            key = kind if kind in step else ("color" if kind == "colour" and "color" in step else None)
            if key and step[key] not in (None, ""):
                pid = _int(step[key], 1, 1024, f"{kind} palette")
                ops.append(Op("rpc", (f"{PALETTE_CMD[kind]},{pid}H",), f"include {kind} palette {pid}"))
                included = True
        if included and step.get("groups"):
            # Including a palette (CREP 10/11/12) SELECTS every head stored in the palette. Select the requested groups again so that intensity / attributes / FX
            # below hit only them. The palette values stay in the programmer for the other heads.
            ops += self.ops_select_groups([int(g) for g in step["groups"]])
        elif included and step.get("_reselect"):
            # no groups given: restore the heads that were selected before the palette include widened the selection
            ops.append(Op("rpc", ("03H",), "deselect all heads"))
            for a, b in step["_reselect"]:
                ops.append(Op("rpc", (f"01,{a},{b}H" if b != a else f"01,{a}H",), f"re-select heads {a}-{b}"))
        if step.get("intensity") is not None:
            lvl = _int(step["intensity"], 0, 100, "intensity")
            fade = step.get("fade")
            cmd = f"05,{lvl},{_int(fade, 0, 3600, 'fade')}H" if fade else f"05,{lvl}H"
            ops.append(Op("rpc", (cmd,), f"intensity {lvl}%"))
        for name, value in (step.get("attributes") or {}).items():
            num = ATTR.get(str(name).lower()) if not str(name).isdigit() else int(name)
            if num is None:
                raise ValueError(f"unknown attribute {name!r}; known: {', '.join(sorted(ATTR))}")
            ops.append(Op("rpc", (f"06,{num},{_int(value, 0, 65535, name)}H",), f"attribute {name}={value}"))
        if step.get("locate"):
            ops.append(Op("rpc", ("40H",), "locate"))
        if step.get("fx"):
            ops += self.ops_fx(step["fx"])
        if not ops:
            raise ValueError("empty step")
        return ops

    # ------------------------------------------------------------------ FX
    def _live_exec(self) -> tuple[int, list[dict]]:
        ex = state.exec_buttons(self.mq.http_get("exec"))
        m = re.search(r"PAGE\s+(\d+)", ex["title"] or "", re.I)
        return (int(m.group(1)) if m else 1), [b for b in ex["buttons"] if b["name"]]

    def match_exec(self, kind: str, direction: str | None = None, spread: str | None = None,
                   query: str | None = None, limit: int = 8) -> tuple[int, list[tuple[int, dict]]]:
        """Rank the live Execute page buttons by name against an FX request. Returns (page, [(score, button)])."""
        page, buttons = self._live_exec()
        words: list[str] = []
        if query:
            words = [w for w in re.split(r"\W+", query.lower()) if len(w) >= 2]
        else:
            k = lookup(KIND_INFO, kind, "FX kind")
            words = [norm(a) for a in KIND_INFO[k] if len(a) >= 3] + [k]
        dir_key = None
        if direction:
            try:
                dir_key = lookup(DIR_INFO, direction, "direction")
            except ValueError:
                dir_key = None
        hints = {"centre out": ["out"], "centre in": ["in"], "fwd": ["fwd", "forward"], "fwd bounce": ["bounce"]}
        scored = []
        for b in buttons:
            n = norm(b["name"])
            if re.search(r"\b(enable|tap|inc|dec|sp\d)\b", n) and not query:
                continue
            s = sum(10 for w in words if w and w in n)
            if not s:
                continue
            toks = set(n.split())
            if dir_key and any(h in toks for h in hints[dir_key]):
                s += 3
            if spread and norm(spread) in ("all", "по всем") and "all" in toks:
                s += 2
            scored.append((s, b))
        scored.sort(key=lambda x: (-x[0], x[1]["item"]))
        return page, scored[:limit]

    def ops_fx(self, fx: dict) -> list[Op]:
        ops: list[Op] = []
        if fx.get("bpm"):
            ops.append(Op("bpm", (int(fx.get("speed_master", 3)), float(fx["bpm"])), "set tempo before FX"))
        if fx.get("exec_item"):  # explicit: {"page":1,"item":100}
            pg, it = int(fx["exec_item"]["page"]), int(fx["exec_item"]["item"])
            ops.append(Op("exec", (pg, it, "press"), f"FX exec {pg}/{it}"))
            return ops
        # GUI driver switched off: use the best-named button on the live Execute page.
        page, ranked = self.match_exec(fx.get("kind", "dim"), fx.get("direction"), fx.get("spread"))
        if not ranked:
            raise LookupError(
                f"no button on Execute page {page} "
                f"looks like {fx.get('kind')!r}. Use find_exec to look, or pass fx.exec_item {{page,item}}.")
        best = ranked[0][1]
        note = f"FX '{best['name']}' (live Execute page {page}, item {best['item']}; matched by name, "
        note += "width/direction are whatever that button was programmed with)"
        ops.append(Op("exec", (page, best["item"], "press"), note))
        return ops

    def ops_record_cue(self, pb: int, cue: Any = None, mode: str = "new") -> list[Op]:
        if mode not in RECORD_MODE_CMD:
            raise ValueError(f"mode must be one of {list(RECORD_MODE_CMD)}")
        pbn = _int(pb, 0, 202, "playback")
        c = _cue_arg(cue)
        cmd = f"{RECORD_MODE_CMD[mode]},{pbn}" + (f",{c}" if c else "") + "H"
        return [Op("rpc", (cmd,), f"record programmer -> PB{pbn} cue {c or 'next free'} ({mode})", write=True)]

    def ops_record_palette(self, kind: str, palette_id: int) -> list[Op]:
        k = kind.lower()
        if k not in RECORD_PALETTE_CMD:
            raise ValueError("kind must be position|colour|beam")
        pid = _int(palette_id, 1, 1024, "palette id")
        return [Op("rpc", (f"{RECORD_PALETTE_CMD[k]},{pid}H",), f"record {k} palette {pid}", write=True)]

    # -------------------------------------------------------- playback ops
    def ops_playback(self, action: str, pb: int, level: float | None = None, cue: Any = None,
                     fade_s: float | None = None, page: int | None = None) -> list[Op]:
        a = action.lower()
        if a == "page":
            return [Op("rpc", (f"{_int(page, 0, 500, 'page')}P",), f"page {page}")]
        n = _int(pb, 1, 10, "playback (MagicQ PC controls PB1..PB10)")
        simple = {"activate": "A", "go": "G", "back": "S", "stop": "S", "pause": "S", "test": "T", "untest": "U",
                  "ffwd": "F", "fback": "B"}
        if a in simple:
            return [Op("rpc", (f"{n}{simple[a]}",), f"PB{n} {a}")]
        if a == "release":
            return [Op("rpc", (f"{n},{_int(fade_s, 0, 3600, 'fade')}R" if fade_s else f"{n}R",), f"PB{n} release")]
        if a == "level":
            return [Op("rpc", (f"{n},{_int(level, 0, 100, 'level')}L",), f"PB{n} level {level}%")]
        if a == "jump":
            c = _cue_arg(cue)
            if not c:
                raise ValueError("jump needs cue")
            whole, _, frac = c.partition(".")
            dec = int((frac + "00")[:2]) if frac else 0
            return [Op("rpc", (f"{n},{int(whole)},{dec}J",), f"PB{n} jump to cue {c}")]
        if a == "flash":
            return [Op("osc", (f"/pb/{n}/flash", 1), f"PB{n} flash on"), Op("sleep", (0.25,)),
                    Op("osc", (f"/pb/{n}/flash", 0), f"PB{n} flash off")]
        raise ValueError(f"unknown playback action {action!r}")

    # =========================================================== executor
    def preview(self, ops: list[Op]) -> list[str]:
        return [f"{op.text()}   # {op.note}" if op.note else op.text() for op in ops]

    def run(self, ops: list[Op], allow_write: bool = False) -> dict:
        done: list[str] = []
        try:
            for op in ops:
                if op.write and not (self.mq.cfg.allow_write and allow_write):
                    raise Blocked(f"write operation needs confirm=true: {op.text()}")
                self._exec(op, allow_write)
                done.append(op.text())
        except (Blocked, ConnectionError, ValueError, LookupError) as exc:
            return {"ok": False, "error": str(exc), "executed": done, "failed_at": len(done), "total": len(ops)}
        return {"ok": True, "executed": done, "total": len(ops), "dry_run": self.mq.cfg.dry_run}

    def _exec(self, op: Op, allow_write: bool) -> None:
        if op.kind == "rpc":
            self.mq.rpc(op.args[0], allow_write=allow_write)
        elif op.kind == "exec":
            self.mq.exec_item(op.args[0], op.args[1], op.args[2])
        elif op.kind == "osc":
            self.mq.osc(op.args[0], *op.args[1:], allow_write=allow_write)
        elif op.kind == "select":
            self.mq.select_groups_expr(list(op.args))
        elif op.kind == "sleep":
            time.sleep(float(op.args[0]))
        elif op.kind == "bpm":
            self.set_bpm(int(op.args[0]), float(op.args[1]))
        else:
            raise ValueError(f"unknown op {op.kind}")

    # ============================================================== tempo
    def set_bpm(self, speed_master: int, bpm: float, taps: int = 6) -> dict:
        if not 20 <= bpm <= 300:
            raise ValueError("bpm must be 20..300")
        target = self.mq.cfg.speed_taps.get(str(speed_master))
        if not target:
            raise LookupError(f"no tap target for SP{speed_master}; add speed_taps['{speed_master}'] in data/config.json")
        interval = 60.0 / bpm
        for i in range(taps):
            if "osc" in target:
                self.mq.osc(target["osc"])
            else:
                self.mq.exec_item(target["exec"][0], target["exec"][1], "press")
            if i < taps - 1:
                time.sleep(interval)
        measured = None
        try:
            measured = state.speed_masters(self.mq.http_get("exec")).get(speed_master)
        except Exception:
            pass
        return {"requested": bpm, "measured_on_current_exec_page": measured}

    def read_bpm(self) -> dict:
        return state.speed_masters(self.mq.http_get("exec"))

    # =========================================================== helpers
    def blackout(self, on: bool) -> dict:
        # MagicQ /dbo: 0 turns blackout ON, non-zero turns it OFF
        return self.mq.osc("/dbo", 0 if on else 1)

    def clear(self, programmer: bool = True) -> dict:
        self.mq.rpc("03H")
        if programmer:
            self.mq.rpc("09H")
        return {"ok": True}

    def playbacks_state(self) -> list[dict]:
        return state.playbacks(self.mq.http_get("playbacks"))
