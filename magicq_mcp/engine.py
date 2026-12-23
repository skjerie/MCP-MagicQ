"""Engine: the single place where every capability lives. MCP tools and the voice app both call it."""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any

from . import state, timecode
from .config import Config
from .docs_index import DocsIndex
from .feedback import FeedbackListener
from .fxwords import DIR_INFO, KIND_INFO, SPREAD_INFO, lookup
from .programmer import Console, Op
from .transport import Blocked, MagicQ

VIEWS = {
    "groups": ("group", None), "positions": ("position", "pal"), "colours": ("colour", "pal"),
    "beams": ("beam", "pal"), "intensities": ("intensity", "pal"), "playbacks": ("playbacks", None),
    "exec": ("exec", None), "cue_stack": ("cue_stack", "text"), "timeline": ("timeline", "text"),
    "macros": ("macros", "text"), "setup": ("setup", "text"), "prog": ("prog", "text"), "help": ("help", "text"),
    "patch": ("patch", "text"),
}


class Engine:
    _sel_groups: list[int] | None = None

    def __init__(self, cfg: Config | None = None, *, load_docs: bool = True):
        self.cfg = cfg or Config.load()
        self.mq = MagicQ(self.cfg)
        self.console = Console(self.mq)
        self.sched = timecode.Scheduler()
        self.feedback = FeedbackListener(self.mq, self.cfg.feedback_port)
        self._docs: DocsIndex | None = None
        self._docs_lock = threading.Lock()
        self._load_docs = load_docs

    # ------------------------------------------------------------------ docs
    @property
    def docs(self) -> DocsIndex:
        with self._docs_lock:
            if self._docs is None:
                self._docs = DocsIndex(self.cfg.docs_roots, self.cfg.manual_txt, self.cfg.manual_pdf)
            return self._docs

    def search_docs(self, query: str, scope: str = "all", limit: int = 6) -> dict:
        if scope not in ("all", "project", "manual", "notes"):
            return {"ok": False, "error": "scope must be all|project|manual|notes"}
        return {"ok": True, "results": self.docs.search(query, scope, max(1, min(limit, 20)))}

    def read_doc(self, doc_id: str, manual_pages: str | None = None, max_chars: int = 8000) -> dict:
        if manual_pages:
            m = re.match(r"^(\d+)(?:-(\d+))?$", manual_pages.strip())
            if not m:
                return {"ok": False, "error": "manual_pages like '473' or '473-477'"}
            a = int(m.group(1)); b = int(m.group(2) or a)
            return {"ok": True, "text": self.docs.manual_pages(a, min(b, a + 6), max_chars)}
        d = self.docs.get(doc_id, max_chars)
        return {"ok": True, **d} if d else {"ok": False, "error": f"unknown doc id {doc_id!r}; use search_docs first"}

    # ----------------------------------------------------------------- state
    def status(self) -> dict:
        info: dict[str, Any] = {"target": f"{self.cfg.host}:{self.cfg.osc_port} (OSC) / :{self.cfg.http_port} (HTTP)",
                                "dry_run": self.cfg.dry_run, "allow_write": self.cfg.allow_write}
        info.update(self.mq.ping())
        if info.get("http"):
            try:
                ex = state.exec_buttons(self.mq.http_get("exec"))
                info["exec_page"] = ex["title"]
                info["bpm"] = self.console.read_bpm()
            except Exception as exc:
                info["state_error"] = str(exc)
        return info

    def get_state(self, view: str, query: str | None = None, include_empty: bool = False, limit: int = 300) -> dict:
        if view not in VIEWS:
            return {"ok": False, "error": f"view must be one of {sorted(VIEWS)}"}
        page, kind = VIEWS[view]
        raw = self.mq.http_get(page)
        if view == "groups":
            items = state.groups(raw)
        elif kind == "pal":
            items = state.palettes(raw, "[A-Z]+")
        elif view == "playbacks":
            items = state.playbacks(raw)
        elif view == "exec":
            ex = state.exec_buttons(raw)
            items = ex["buttons"]
        else:
            return {"ok": True, "view": view, "text": state.to_text(raw)[:6000]}
        if not include_empty:
            if view == "groups":      # unnamed groups are real: keep everything that has heads
                items = [i for i in items if not i.get("empty") and (i.get("heads") or i.get("name"))]
            elif view == "playbacks" or view == "exec":
                items = [i for i in items if not i.get("empty") and i.get("name", "x") != ""]
            else:                     # palettes: an unnamed slot may still be used - flagged, not hidden when it has text
                items = [i for i in items if not i.get("empty")]
        if query:
            q = query.lower()
            items = [i for i in items if q in (str(i.get("name", "")) + " " + str(i.get("text", ""))).lower()]
        return {"ok": True, "view": view, "count": len(items), "items": items[:limit]}

    # -------------------------------------------------------------- programming
    def selected_heads(self) -> list[int] | None:
        """Head numbers currently selected on the console, in selection order (web 'Heads Sel Only' outputs page)."""
        try:
            raw = self.mq.http_get("outputs", {"8": "x"})
        except Exception:  # noqa: BLE001
            return None
        heads = []
        for row in re.split(r"<TR[^>]*>", raw)[1:]:
            cells = [re.sub(r"<[^>]+>", "", c).strip() for c in re.split(r"<TD[^>]*>", row)[1:]]
            if len(cells) > 2 and re.fullmatch(r"\d+\.?", cells[2]):      # multi-cell heads show '185.'
                heads.append(int(cells[2].rstrip(".")))
        return heads

    def select_groups(self, groups: list[int], verify: bool = False) -> dict:
        """verify=False skips reading outputs.html (the remote page already echoes the selection) - use it in long unattended
        batches: polling that page right after palette includes is the suspected trigger of MagicQ PC crashes."""
        ops = self.console.ops_select_groups(groups)
        res = self.console.run(ops)
        if res.get("ok"):
            self._sel_groups = [int(g) for g in groups]
        if res.get("ok") and not self.cfg.dry_run and verify:
            single = self.group_head_count(groups[-1]) if len(set(groups)) > 1 else None
            for attempt in range(5):               # the web page can lag behind the console right after a palette include
                time.sleep(0.5 + 0.4 * attempt)
                heads = self.selected_heads()
                res["selected_heads"] = None if heads is None else len(heads)
                if heads is None or single is None or len(heads) > single:
                    res.pop("error", None)
                    res["ok"] = True
                    break
                res["ok"] = False
                res["error"] = (f"only {len(heads)} heads selected after {len(groups)} groups - the console kept a single group; "
                                "selection is NOT what was asked")
        return res

    def group_head_count(self, group: int) -> int | None:
        for g in state.groups(self.mq.http_get("group")):
            if g["id"] == group:
                return g.get("heads")
        return None

    # ------------------------------------------------- standard FX (GUI-driven)
    FX_PARAM_COLUMNS = {"speed": "Speed", "xfade": "Xfade", "size": "Size", "width": "Width", "direction": "Dir",
                        "group_spread": "Group spread", "spread": "Spread", "add": "Add", "init_offset": "Init offset"}
    DIR_NAMES = {"fwd": "Fwd", "forward": "Fwd", "bkwd": "Bkwd", "backward": "Bkwd", "centre in": "Centre in", "center in": "Centre in",
                 "in": "Centre in", "centre out": "Centre out", "center out": "Centre out", "out": "Centre out",
                 "fwd bounce": "Fwd Bounce", "bounce": "Fwd Bounce", "bkwd bounce": "Bkwd Bounce", "in bounce": "In Bounce",
                 "out bounce": "Out Bounce", "random": "Rnd", "rnd": "Rnd", "odd/even": "Odd/Even", "even/odd": "Even/Odd",
                 "left/right": "Left/Right", "right/left": "Right/Left", "segments": "Segments", "invert": "Invert"}
    SPREAD_NAMES = {"groups": "Groups", "group": "Groups", "all": "All chans", "all chans": "All chans",
                    "within": "Within groups", "within groups": "Within groups", "grid h": "Grid H", "grid v": "Grid V", "grid all": "Grid All"}

    def fx_standard(self, effect: str, speed: float | None = None, size: float | None = None, width: float | None = None,
                    xfade: float | None = None, direction: str | None = None, group_spread: str | None = None,
                    category: str | None = None, elements: str = "include") -> dict:
        """Add a STANDARD MagicQ FX (e.g. 'dim chase', 'circle') to the currently selected heads and set its parameters.
        Drives the MagicQ PC window (Prog -> ADD FX); every value is read back from the web page."""
        if not self.cfg.allow_gui:
            return {"ok": False, "error": "GUI control is disabled (config allow_gui / MAGICQ_ALLOW_GUI)"}
        if self.cfg.dry_run:
            return {"ok": True, "executed": False, "plan": [f"GUI: ADD FX '{effect}', speed={speed}, size={size}, width={width}, "
                                                          f"xfade={xfade}, direction={direction}, group_spread={group_spread}"]}
        from . import gui
        g = gui.MagicQGui(f"http://{self.cfg.host}:{self.cfg.http_port}")
        try:
            name = g.add_fx(effect, category, elements)
            row = len(g.fx_rows())          # the new FX is the last one: edit ITS row, never the 'All' row (that would change every FX)
            want: dict[str, str] = {}
            for key, val in (("speed", speed), ("size", size), ("width", width), ("xfade", xfade)):
                if val is not None:
                    want[self.FX_PARAM_COLUMNS[key]] = f"{float(val):g}"
            if direction:
                want["Dir"] = self.DIR_NAMES.get(direction.lower(), direction)
            if group_spread:
                want["Group spread"] = self.SPREAD_NAMES.get(group_spread.lower(), group_spread)
            got = {}
            for col, val in want.items():
                got[col] = g.set_param(col, val, row=row)
            final = g.fx_rows()[row - 1]
            ok = all(self._fx_match(col, val, final.get(col, "")) for col, val in want.items())
            return {"ok": ok, "fx": name, "wanted": want, "now": {c: final.get(c) for c in want},
                    **({} if ok else {"error": "a parameter did not take the requested value - see 'now'"})}
        except (gui.GuiError, OSError) as exc:
            return {"ok": False, "error": str(exc)}

    @staticmethod
    def _fx_match(col: str, want: str, got: str) -> bool:
        if col in ("Speed", "Xfade", "Size", "Width", "Init offset"):
            m = re.match(r"-?[\d.]+", got)
            return bool(m) and abs(float(m.group(0)) - float(want)) < 0.011
        return got.lower() == want.lower()

    @staticmethod
    def _ranges(heads: list[int]) -> list[tuple[int, int]]:
        out: list[list[int]] = []
        for h in sorted(set(heads)):
            if out and h == out[-1][1] + 1:
                out[-1][1] = h
            else:
                out.append([h, h])
        return [(a, b) for a, b in out]

    PALETTE_KINDS = ("intensity_palette", "position", "colour", "color", "beam")

    def palette_timed(self, kind: str, palette_id: int, t: str, groups: list[int] | None = None) -> dict:
        """Palette with a (fanned) fade time on the CURRENT selection, typed on the on-screen keypad and read back from the web."""
        if not self.cfg.allow_gui:
            return {"ok": False, "error": "GUI control is disabled (config allow_gui / MAGICQ_ALLOW_GUI)"}
        from . import gui
        g = gui.MagicQGui(f"http://{self.cfg.host}:{self.cfg.http_port}")
        cols = {"intensity_palette": slice(3, 4), "position": slice(4, 6)}.get(kind, slice(6, None))
        missing: list[int] = []
        try:
            for attempt in range(3):          # a lost key gives another time, a lost selection skips groups: retyping is idempotent
                if attempt and groups:
                    self.select_groups(groups)
                    time.sleep(0.3)
                shown = g.palette_timed(kind, palette_id, t)
                if groups:                    # EVERY group must show a value and this time in the columns of this palette type
                    val, tim = g.programmer_table(1), g.programmer_table(4)
                    missing = [n for n in groups if not any(val.get(n, [])[cols]) or shown not in tim.get(n, [])[cols]]
                    hit = [f"Group {n}" for n in groups if n not in missing]
                else:
                    hit = [r[0] for r in g.palette_times() if shown in r]
                if hit and not missing:
                    break
        except (gui.GuiError, OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}
        ok = bool(hit) and not missing
        res: dict[str, Any] = {"ok": ok, "palette": f"{kind} {palette_id}", "time": shown, "rows_with_time": hit[:20]}
        if missing:
            res["error"] = (f"groups {missing} did not get {kind} {palette_id} with time {shown} after 3 tries (no such attribute, "
                            "or they overlap groups already in the programmer) - nothing recorded")
        elif not hit:
            res["error"] = "the programmer shows no such time - palette not applied (are heads selected? does the palette fit them?)"
        return res

    # ---- cues: read back / copy ----------------------------------------------------------------------------
    def _load_cue(self, q: int) -> tuple[dict, str | None]:
        """Cue store number -> programmer. Refuses when the programmer is in use, so the operator's work is never lost."""
        from . import gui
        if self.cfg.dry_run:
            return {}, "dry_run is on"
        g = gui.MagicQGui(f"http://{self.cfg.host}:{self.cfg.http_port}")
        try:
            if len(g.palette_times()) and g.programmer_table(1):
                return {}, "the programmer is not empty - record or clear it first"
            for wait in (0.6, 1.0, 1.5):
                self.rpc_raw(f"13,{int(q)}H")
                time.sleep(wait)
                val, tim = g.programmer_table(1), g.programmer_table(4)
                if val and set(val) == set(tim):
                    break
            else:
                return {}, f"Q{q}: nothing loaded (empty cue or no groups in it)"
        except OSError as exc:
            return {}, str(exc)

        def uniq(cells):
            return list(dict.fromkeys(x for x in cells if x))
        part = {"intensity": slice(3, 4), "position": slice(4, 6), "colour_beam": slice(6, None)}
        return {n: {k: {"value": uniq(val[n][c]), "time": uniq(tim[n][c])} for k, c in part.items() if any(val[n][c])} for n in val}, None

    def read_cue(self, q: int) -> dict:
        look, err = self._load_cue(q)
        if look or (err and "not empty" not in err and "dry_run" not in err):
            self.clear_programmer()
        return {"ok": False, "error": err} if err else {"ok": True, "q": int(q), "groups": look}

    def copy_cue(self, q: int, pb: int, cue: Any, mode: str = "merge", confirm: bool = False) -> dict:
        if mode not in ("merge", "replace", "new"):
            return {"ok": False, "error": "mode must be merge, replace or new"}
        if not confirm:
            return {"ok": True, "executed": False, "plan": [f"include Q{q}", f"record ({mode}) into playback {pb} cue {cue}", "clear programmer"],
                    "note": "recording changes the show: call again with confirm=true"}
        look, err = self._load_cue(q)
        if err:
            return {"ok": False, "error": err}
        r = self.record_cue(pb, cue, mode, confirm=True, clear_after=False)
        time.sleep(0.8)
        self.clear_programmer()
        return {**r, "copied_groups": sorted(look)}

    def _check_timed(self, steps: list[dict]) -> str | None:
        from .gui import parse_palette_time
        for s in steps:
            if s.get("intensity") is not None and s.get("intensity_palette") not in (None, ""):
                return "use either intensity (level) or intensity_palette in one step"
            if s.get("time") in (None, "") and s.get("intensity_palette") in (None, ""):
                continue
            if not any(s.get(k) not in (None, "") for k in self.PALETTE_KINDS):
                return "step.time needs a position / colour / beam palette in the same step"
            try:
                parse_palette_time(s.get("time") or "0")
            except ValueError as exc:
                return str(exc)
            for k in self.PALETTE_KINDS:
                if s.get(k) not in (None, "") and not (str(s[k]).isdigit() and 1 <= int(s[k]) <= 1024):
                    return f"{k} palette must be 1..1024, got {s[k]!r}"
        return None

    def _split_timed(self, steps: list[dict]) -> list[dict]:
        """Intensity palettes exist only on the keypad (no CREP command), so they always go this way; without a time an explicit 0 is typed,
        because a palette without time keeps the time that is already in the programmer.
        {groups, colour, time, intensity} -> select groups | timed palette(s) via keypad | the rest on the same selection."""
        out: list[dict] = []
        for s in steps:
            if s.get("time") in (None, "") and s.get("intensity_palette") not in (None, ""):
                rest0 = {k: v for k, v in s.items() if k not in ("intensity_palette", "time", "groups", "heads")}
                sel0 = {k: s[k] for k in ("groups", "heads") if s.get(k)}
                out += [{**sel0, **rest0}] if (sel0 or rest0) else []
                out.append({"_timed": {"kind": "intensity_palette", "palette_id": int(s["intensity_palette"]), "t": "0", "groups": s.get("groups")}})
                continue
            if s.get("time") in (None, ""):
                out.append(s)
                continue
            sel = {k: s[k] for k in ("groups", "heads") if s.get(k)}
            if sel:
                out.append(sel)
            for k in self.PALETTE_KINDS:
                if s.get(k) not in (None, ""):
                    out.append({"_timed": {"kind": k, "palette_id": int(s[k]), "t": str(s["time"]), "groups": s.get("groups")}})
            rest = {k: v for k, v in s.items() if k not in ("groups", "heads", "time", *self.PALETTE_KINDS) and v is not None}
            if rest:
                out.append(rest)
        return out

    def deselect_all(self) -> dict:
        self._sel_groups = None
        return self.console.run([Op("rpc", ("03H",), "deselect all heads")])

    def _protect_selection(self, steps: list[dict]) -> tuple[list[dict], str | None]:
        """A palette include selects every head stored in the palette. A step WITHOUT groups acts on the current selection, so it is
        turned into a step that re-selects that selection around the include. The selection is REMEMBERED by the engine (the groups
        it selected last) - reading it back from outputs.html?8=x right after a change crashed MagicQ PC (4 times), so that page is only
        read as a last resort (selection made by hand on the console)."""
        out = []
        cur = getattr(self, "_sel_groups", None)
        for s in steps:
            if s.get("groups"):
                cur = [int(g) for g in s["groups"]]
            elif s.get("heads"):
                cur = None
            elif any(s.get(k) not in (None, "") for k in ("position", "colour", "color", "beam")) and not self.cfg.dry_run:
                if cur:
                    s = {**s, "groups": list(cur)}
                else:
                    time.sleep(1.5)
                    heads = self.selected_heads()
                    if not heads:
                        return steps, "no heads are selected - select groups first (e.g. 'выбери споты')"
                    s = {**s, "_reselect": self._ranges(heads)}
            out.append(s)
        self._sel_groups = cur
        return out, None

    def apply_look(self, steps: list[dict], plan_only: bool = False, record: dict | None = None,
                   confirm: bool = False, clear_after: bool | None = None, clear_before: bool | None = None) -> dict:
        # House rule: a recorded cue must contain only the heads of its own look -> clean programmer before and after every record.
        clear_before = bool(record) if clear_before is None else clear_before
        clear_after = bool(record) if clear_after is None else clear_after
        err = self._check_timed(steps)
        if err:
            return {"ok": False, "error": err}
        steps = self._split_timed(steps)
        if not plan_only:
            steps, err = self._protect_selection(steps)
            if err:
                return {"ok": False, "error": err}
        if self.cfg.standard_fx:
            steps = [self._std_step(s) for s in steps]
        if any("fx_std" in s or "_timed" in s for s in steps):
            return self._apply_look_gui(steps, plan_only, record, confirm, clear_after, clear_before)
        try:
            ops: list[Op] = []
            if clear_before:
                ops.append(Op("rpc", ("03H",), "deselect all"))
                ops.append(Op("rpc", ("09H",), "clear programmer"))
            for s in steps:
                ops += self.console.ops_step(s)
            if record:
                ops += self.console.ops_record_cue(record.get("pb"), record.get("cue"), record.get("mode", "new"))
            if clear_after:
                ops += [Op("rpc", ("03H",), "deselect all"), Op("rpc", ("09H",), "clear programmer")]
        except (ValueError, LookupError) as exc:
            return {"ok": False, "error": str(exc)}
        has_write = any(o.write for o in ops)
        if plan_only or (has_write and not confirm):
            out = {"ok": True, "executed": False, "plan": self.console.preview(ops)}
            if has_write and not plan_only:
                out["note"] = "plan contains a RECORD; re-run with confirm=true to execute"
            return out
        res = self.console.run(ops, allow_write=confirm)
        res["plan"] = self.console.preview(ops)
        return res

    def _std_step(self, step: dict) -> dict:
        """Turn a plain-words {"fx": {kind, direction, spread, width, bpm}} into a standard-FX GUI step when possible."""
        fx = step.get("fx")
        if not fx or fx.get("exec_item") or "kind" not in fx:
            return step
        try:
            k = lookup(KIND_INFO, fx["kind"], "FX kind")
        except ValueError:
            return step
        std: dict[str, Any] = {"effect": k}
        try:
            std["direction"] = lookup(DIR_INFO, fx.get("direction", "out"), "direction")
            std["group_spread"] = lookup(SPREAD_INFO, fx.get("spread", "groups"), "spread")
        except ValueError:
            return step
        if fx.get("width") is not None:   # "ширина": chase width for Dim FX, amplitude (Size) for movement FX
            std["width" if k == "dim chase" else "size"] = fx["width"]
        if fx.get("bpm"):
            std["speed"] = round(60.0 / float(fx["bpm"]), 3)
        for extra in ("speed", "size", "xfade"):
            if fx.get(extra) is not None:
                std[extra] = fx[extra]
        out = {k2: v for k2, v in step.items() if k2 != "fx"}
        out["fx_std"] = std
        return out

    def _apply_look_gui(self, steps, plan_only, record, confirm, clear_after, clear_before) -> dict:
        """Like apply_look, but steps may carry "fx_std": {effect, speed, size, width, xfade, direction, group_spread}."""
        if record and not confirm and not plan_only:
            return {"ok": True, "executed": False, "note": "plan contains a RECORD; re-run with confirm=true to execute",
                    "plan": [f"step {i + 1}: " + str({k: v for k, v in s.items()}) for i, s in enumerate(steps)]}
        if plan_only or self.cfg.dry_run:
            plan = []
            for s in steps:
                if "_timed" in s:
                    p = s["_timed"]
                    plan.append(f"GUI keypad: {p['kind']} {p['palette_id']} / {p['t']} ENTER   # palette with time, selected heads only")
                    continue
                base = {k: v for k, v in s.items() if k != "fx_std"}
                plan += self.console.preview(self.console.ops_step(base)) if base else []
                if "fx_std" in s:
                    plan.append(f"GUI: add standard FX {s['fx_std']}")
            return {"ok": True, "executed": False, "plan": plan}
        log: list = []
        if clear_before:
            self.clear_programmer()
        for s in steps:
            if "_timed" in s:
                time.sleep(0.4)
                r = self.palette_timed(**s["_timed"])
                log.append(r)
                if not r["ok"]:
                    return {"ok": False, "error": r["error"], "log": log}
                continue
            base = {k: v for k, v in s.items() if k != "fx_std"}
            if base:
                r = self.console.run(self.console.ops_step(base))
                log.append(r)
                if not r.get("ok", False):
                    return {"ok": False, "error": r.get("error"), "log": log}
            if "fx_std" in s:
                r = self.fx_standard(**s["fx_std"])
                log.append(r)
                if not r.get("ok", False):
                    return {"ok": False, "error": r.get("error"), "log": log}
        if record:
            r = self.console.run(self.console.ops_record_cue(record.get("pb"), record.get("cue"), record.get("mode", "new")), allow_write=True)
            log.append(r)
            if not r.get("ok", False):
                return {"ok": False, "error": r.get("error"), "log": log}
        if clear_after:
            self.clear_programmer()
        return {"ok": all(x.get("ok", False) for x in log), "log": log}

    def apply_fx(self, groups: list[int], kind: str, direction: str = "out", spread: str = "groups",
                 width: int | None = None, bpm: float | None = None, speed_master: int = 3,
                 plan_only: bool = False, exec_page: int | None = None, exec_item: int | None = None) -> dict:
        fx: dict[str, Any] = {"kind": kind, "direction": direction, "spread": spread,
                              "width": width, "bpm": bpm, "speed_master": speed_master}
        if exec_item:
            fx["exec_item"] = {"page": exec_page or 1, "item": exec_item}
        return self.apply_look([{"groups": groups, "fx": fx}], plan_only=plan_only)

    def exec_pages(self) -> set[int] | None:
        """Execute pages that exist in the loaded show (from OSC feedback). None = unknown."""
        if self.cfg.dry_run or not self.feedback.start(wait_s=1.5):
            return None
        pages = self.feedback.exec_pages()
        return pages or None

    def find_exec(self, query: str, limit: int = 12) -> dict:
        """Search Execute buttons visible on the web Execute page (the page currently shown in MagicQ)."""
        try:
            page, buttons = self.console._live_exec()
        except ConnectionError as exc:
            return {"ok": False, "error": str(exc)}
        words = [w for w in re.split(r"\W+", query.lower()) if w]
        hits = [b for b in buttons if all(w in b["name"].lower() for w in words)]
        return {"ok": True, "page": page, "count": len(hits),
                "items": [{"item": b["item"], "name": b["name"], "osc": f"/exec/{page}/{b['item']}"} for b in hits[:limit]],
                "note": "The web view only exposes the page currently shown in MagicQ; other pages are reachable by number via exec_item."}

    def list_fx(self) -> dict:
        pages = self.exec_pages()
        return {"ok": True, "kinds": {k: v[:6] for k, v in KIND_INFO.items()}, "directions": list(DIR_INFO), "spreads": list(SPREAD_INFO),
                "execute_pages_in_show": sorted(pages) if pages else None}

    def record_cue(self, pb: int, cue: Any = None, mode: str = "new", confirm: bool = False, clear_after: bool = True) -> dict:
        try:
            ops = self.console.ops_record_cue(pb, cue, mode)
            if clear_after:
                ops += [Op("rpc", ("03H",), "deselect all"), Op("rpc", ("09H",), "clear programmer")]
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        if not confirm:
            return {"ok": True, "executed": False, "plan": self.console.preview(ops),
                    "note": "recording changes the show: call again with confirm=true"}
        return self.console.run(ops, allow_write=True)

    def record_palette(self, kind: str, palette_id: int, confirm: bool = False) -> dict:
        try:
            ops = self.console.ops_record_palette(kind, palette_id)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        if not confirm:
            return {"ok": True, "executed": False, "plan": self.console.preview(ops),
                    "note": "recording a palette overwrites that slot: call again with confirm=true"}
        return self.console.run(ops, allow_write=True)

    def clear_programmer(self) -> dict:
        self._sel_groups = None
        return self.console.run([Op("rpc", ("03H",), "deselect all"), Op("rpc", ("09H",), "clear programmer")])

    # ------------------------------------------------------------- live control
    def playback(self, action: str, pb: int = 1, level: float | None = None, cue: Any = None,
                 fade_s: float | None = None, page: int | None = None) -> dict:
        try:
            ops = self.console.ops_playback(action, pb, level, cue, fade_s, page)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        return self.console.run(ops)

    def exec_item(self, page: int, item: int, action: str = "press", level: float | None = None) -> dict:
        try:
            self.mq.exec_item(page, item, action, level)
            return {"ok": True}
        except Blocked as exc:
            return {"ok": False, "error": str(exc)}

    def set_bpm(self, bpm: float, speed_master: int = 3) -> dict:
        try:
            return {"ok": True, **self.console.set_bpm(speed_master, bpm)}
        except (ValueError, LookupError) as exc:
            return {"ok": False, "error": str(exc)}

    def blackout(self, on: bool) -> dict:
        self.console.blackout(on)
        return {"ok": True, "blackout": on}

    def rpc_raw(self, command: str, confirm: bool = False) -> dict:
        try:
            self.mq.rpc(command, allow_write=confirm)
            return {"ok": True, "sent": command}
        except Blocked as exc:
            return {"ok": False, "error": str(exc)}

    def osc_raw(self, address: str, args: list | None = None, confirm: bool = False) -> dict:
        try:
            self.mq.osc(address, *(args or []), allow_write=confirm)
            return {"ok": True, "sent": address}
        except Blocked as exc:
            return {"ok": False, "error": str(exc)}

    def feedback_snapshot(self, seconds: float = 1.0, prefix: str | None = None) -> dict:
        """Live levels from MagicQ's OSC feedback (UDP 9000): /pb/N, /pb/N/flash, /exec/P/I. Listener is persistent."""
        if self.cfg.dry_run:
            return {"ok": False, "error": "dry_run"}
        fb = self.feedback
        if not fb.start(wait_s=max(1.0, min(seconds, 5.0))):
            return {"ok": False, "error": fb.error or "no feedback received (is OSC enabled / unlocked?)"}
        vals = fb.snapshot()
        if prefix:
            vals = {k: v for k, v in vals.items() if k.startswith(prefix)}
        return {"ok": True, "count": len(vals), "age_s": round(time.time() - fb.last_rx, 1), "values": vals if len(vals) <= 400 else dict(list(vals.items())[:400])}

    # ---------------------------------------------------------------- timecode
    def timecode_csv(self, markers: list[dict], name: str, fmt: str = "simple") -> dict:
        try:
            return {"ok": True, **timecode.write_marker_csv(markers, name, fmt)}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

    def beat_markers(self, bpm: float, bars: int, name: str, beats_per_bar: int = 4, start_s: float = 0.0,
                     every_beats: int = 4, fmt: str = "simple") -> dict:
        try:
            m = timecode.beat_grid(bpm, bars, beats_per_bar, start_s, every_beats)
            return {"ok": True, **timecode.write_marker_csv(m, name, fmt)}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

    def schedule_playback(self, pb: int, times: list[Any], action: str = "go", label: str = "") -> dict:
        try:
            offs = [timecode.parse_time(t) for t in times]
            self.console.ops_playback(action, pb)  # validate early
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        def fire(_i: int, _off: float) -> None:
            self.console.run(self.console.ops_playback(action, pb))

        jid = self.sched.start(label or f"PB{pb} {action}", offs, fire)
        return {"ok": True, "job_id": jid, "events": len(offs), "first_s": min(offs), "last_s": max(offs)}

    def cancel_schedule(self, job_id: str) -> dict:
        return {"ok": self.sched.cancel(job_id)}

    def schedules(self) -> list[dict]:
        return self.sched.list()


    # --------------------------------------------------------------- cue lists
    def build_cue_list(self, pb: int, looks: list[dict], confirm: bool = False, settle_s: float = 0.4,
                       plan_only: bool = False) -> dict:
        """Record several looks as consecutive NEW cues on one playback.

        looks: [{"name": "intro", "steps": [ ...apply_look steps... ]}, ...]. Cue names cannot be set remotely
        (CREP has no naming command): the returned `order` maps look names to the order they were recorded.
        """
        from .programmer import Op

        try:
            ops: list = []
            for look in looks:
                ops += [Op("rpc", ("03H",), f"-- look '{look.get('name', '?')}'"), Op("rpc", ("09H",), "clear programmer")]
                for st in look["steps"]:
                    ops += self.console.ops_step(st)
                ops += self.console.ops_record_cue(pb, look.get("cue"), "new")
                ops.append(Op("sleep", (settle_s,), "let MagicQ store the cue"))
            ops += [Op("rpc", ("03H",), "deselect all"), Op("rpc", ("09H",), "clear programmer")]
        except (ValueError, LookupError, KeyError) as exc:
            return {"ok": False, "error": str(exc)}
        if plan_only or not confirm:
            return {"ok": True, "executed": False, "plan": self.console.preview(ops),
                    "note": None if plan_only else "recording changes the show: call again with confirm=true"}
        res = self.console.run(ops, allow_write=True)
        res["order"] = [l.get("name", f"look{i + 1}") for i, l in enumerate(looks)]
        return res

    # ------------------------------------------------------------------ audio
    def analyze_audio(self, path: str, name: str | None = None, fmt: str = "simple", write_csv: bool = True) -> dict:
        from . import audio

        try:
            res = audio.analyze(path)
            if write_csv and res["markers"]:
                res["csv"] = timecode.write_marker_csv(res["markers"], name or Path(path).stem, fmt)
            res["markers"] = res["markers"][:40]
            return {"ok": True, **res}
        except (PermissionError, ValueError, FileNotFoundError) as exc:
            return {"ok": False, "error": str(exc)}

    def transcribe_audio_markers(self, path: str, name: str | None = None, model: str = "small",
                                 language: str | None = None, fmt: str = "simple") -> dict:
        """Whisper over a track: one marker per sung/spoken phrase (lyric cues, announcements)."""
        from . import audio
        from .voice.stt import WhisperSTT

        try:
            p = audio.safe_audio_path(path)
            segs = WhisperSTT(model, language=language).load().transcribe_file_segments(str(p))
        except (PermissionError, ValueError, FileNotFoundError, RuntimeError) as exc:
            return {"ok": False, "error": str(exc)}
        out: dict = {"ok": True, "phrases": len(segs), "preview": segs[:10]}
        if segs:
            out["csv"] = timecode.write_marker_csv(segs, (name or p.stem) + "_lyrics", fmt)
        return out

    # ------------------------------------------------------------------- misc
    def recent_actions(self, limit: int = 30) -> list[dict]:
        return list(self.mq.recent)[-max(1, min(limit, 300)):]

    def run_plan(self, plan: list[dict], confirm: bool = False) -> list[dict]:
        """Execute a plan produced by the voice NLU / an LLM: [{'tool': name, 'args': {...}}]."""
        allowed = {"apply_look", "apply_fx", "playback", "set_bpm", "blackout", "clear_programmer", "record_cue",
                   "record_palette", "select_groups", "exec_item", "deselect_all"}
        out = []
        for item in plan:
            tool, args = item.get("tool"), dict(item.get("args") or {})
            if tool not in allowed:
                out.append({"tool": tool, "ok": False, "error": "tool not allowed in voice plans"})
                continue
            if tool in ("apply_look", "record_cue", "record_palette"):
                args["confirm"] = bool(confirm and (tool != "apply_look" or args.get("record")))
            res = getattr(self, tool)(**args)
            out.append({"tool": tool, **res})
        return out
