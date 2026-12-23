"""MCP server (stdio) for ChamSys MagicQ: documentation search + live control + programming + timecode.

Register:  claude mcp add magicq -s user -- <this folder>\\.venv\\Scripts\\python.exe <this folder>\\server.py
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Annotated, Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402
from pydantic import Field  # noqa: E402

from magicq_mcp.engine import Engine  # noqa: E402

logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="[magicq] %(message)s")

INSTRUCTIONS = (
    "Control and document ChamSys MagicQ (PC) over OSC/HTTP (+ a GUI driver for FX parameters). Start with `status`; call "
    "`search_docs('start here')` if unsure; the full operating guide is the Claude Code skill `magicq-operator` (skill/magicq-operator/SKILL.md). "
    "RULES: (1) read ids with `get_state` first - unnamed groups/palettes are real, never conclude 'does not exist' from the name list alone; "
    "(2) CREP playback numbers act on the CURRENT playback page - agree with the user on a free page and playback before recording; "
    "(3) build looks with `apply_look` (groups are selected in the order given; `plan_only=true` first when unsure); call a palette with `apply_palette` "
    "or a step {position|colour|beam: id}; palette with fade time / fan (user says offset, '5*+'): `apply_palette(..., time='5*+')` or step key time; (4) standard FX with speed/size/width/direction/group spread: `fx_standard` or step `fx_std` (drives the MagicQ window, ~10 s of mouse/keyboard); "
    "(5) NEVER combine a dimmer FX with base intensity 100% - it is invisible; (6) recording (`record_cue`, `record_palette`, `build_cue_list`, apply_look.record) "
    "needs confirm=true and changes the show - do not record over the user's playbacks or edit their cues; ALWAYS start every cue from a cleared programmer and clear after recording, so no foreign heads get into it; (7) verify via get_state / prog.html?3=x / outputs.html?8=x, do not trust ok=true alone. "
    "(8) the rig is unknown until the user describes it: read notes:03_rig_geometry.md and ask; "
    "including a palette (position/colour/beam) SELECTS all palette heads - select the wanted groups again afterwards; "
    "shows to a track: read notes:02_show_to_track.md. "
    "Show files are never touched; Save/Load/Shutdown are refused."
)

mcp = MCPServer("magicq", instructions=INSTRUCTIONS)
E = Engine()

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
LIVE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False)


# ============================================================ docs / state
@mcp.tool(annotations=READ)
def status() -> dict:
    """Connectivity (HTTP 8080), current Execute page, speed-master BPM, safety flags (dry_run, allow_write)."""
    return E.status()


@mcp.tool(annotations=READ)
def search_docs(query: Annotated[str, Field(description="Russian or English keywords")],
                scope: Annotated[str, Field(description="all | project | manual | notes")] = "all",
                limit: int = 6) -> dict:
    """Search the project's docs, the MagicQ 1.9.9 manual and curated notes (BM25). Returns snippets + ids for read_doc."""
    return E.search_docs(query, scope, limit)


@mcp.tool(annotations=READ)
def read_doc(doc_id: Annotated[str, Field(description="id from search_docs, e.g. 'notes:01_crep_commands.md#3'")] = "",
             manual_pages: Annotated[str | None, Field(description="manual page or range like '473-477' (max 7 pages)")] = None,
             max_chars: int = 8000) -> dict:
    """Read one doc chunk by id, or whole manual pages."""
    return E.read_doc(doc_id, manual_pages, max_chars)


@mcp.tool(annotations=READ)
def get_state(view: Annotated[str, Field(description="groups | positions | colours | beams | intensities | playbacks | exec | cue_stack | timeline | macros | setup | prog | help | patch")],
              query: Annotated[str | None, Field(description="case-insensitive name filter")] = None,
              include_empty: bool = False, limit: int = 300) -> dict:
    """Read the live show through MagicQ's web server (read-only): ids and names of groups, palettes, playbacks, exec buttons."""
    return E.get_state(view, query, include_empty, limit)


@mcp.tool(annotations=READ)
def list_fx() -> dict:
    """Words understood for standard MagicQ FX: kinds (circle, pan, dim chase ...), directions, spreads."""
    return E.list_fx()


@mcp.tool(annotations=READ)
def feedback_snapshot(seconds: float = 1.0) -> dict:
    """Ask MagicQ for the current playback/execute levels over OSC feedback (UDP 9000) and return them."""
    return E.feedback_snapshot(seconds)


@mcp.tool(annotations=READ)
def recent_actions(limit: int = 30) -> list[dict]:
    """The last commands this server sent (also persisted in data/audit.jsonl)."""
    return E.recent_actions(limit)


# ====================================================== programming (programmer)
Step = Annotated[list[dict[str, Any]], Field(description=(
    "Steps run in order. Each: {groups:[ids in selection order] | heads:{start,end}, position:id, colour:id, beam:id, "
    "intensity:0-100, fade:seconds, attributes:{name:value}, locate:bool, "
    "fx:{kind,direction(out|in|forward|bounce),spread(within|groups|all),width(0-100),bpm,speed_master}}"))]


@mcp.tool(annotations=LIVE)
def apply_look(steps: Step, plan_only: bool = False,
               record: Annotated[dict | None, Field(description="{pb, cue?, mode: new|replace|merge|remove} -> also record into a playback (needs confirm=true)")] = None,
               confirm: bool = False, clear_before: bool | None = None, clear_after: bool | None = None) -> dict:
    """Build a look in the programmer: select groups in order, include palettes, set intensity/attributes, add FX, optionally record to a playback.
    Step keys: groups:[ids in order], position:<palette id>, colour:<id>, beam:<id>, intensity:0-100, attributes:{name:value}, locate:bool,
    time:"5*+" (fade time / fan for the palettes of this step: 5 = 5 s fade, 5* = fan first->last, 5*/ = reverse, 5*+ = edges into centre, 5*- = centre out, 5*. = random, 10/2*+ = 10 s total, 2 s per head; background keypad, no mouse), intensity_palette:<id>,
    fx:{kind,direction,spread,width,bpm} or fx_std:{effect,speed,size,width,direction,group_spread}.
    With `record` the programmer is cleared BEFORE the look and AFTER the record by default, so no foreign heads get into the cue.
    Example: [{"groups":[1,2],"position":5}]  (= select groups 1,2 then include position palette 5)."""
    return E.apply_look(steps, plan_only, record, confirm, clear_after, clear_before)


@mcp.tool(annotations=LIVE)
def apply_palette(kind: Annotated[str, Field(description="position | colour | beam | intensity")], palette_id: Annotated[int, Field(description="palette number, e.g. 5")],
                  groups: Annotated[list[int] | None, Field(description="select these groups first (in this order); omit to use the current selection")] = None,
                  time: Annotated[str | None, Field(description="fade time / fan ('offset'): 5 = 5 s fade, 5* = fan first->last, 5*/ = reverse, 5*+ = edges into centre, 5*- = centre out, 5*. = random, 10/2*+ = 10 s total, 2 s per head")] = None) -> dict:
    """Call (include) a position / colour / beam / intensity palette (intensity ids: get_state("intensities")). Note: a palette include SELECTS every head stored in the palette and applies its values to all of them (they stay in the programmer); with `groups` the selection is set back to those groups afterwards, so a following intensity / FX / record only touches them. With `time` the palette is entered on the MagicQ keypad in the background (the user's mouse is not used): it then touches ONLY the selected heads and the time is stored in the programmer / recorded cue. Does not record anything."""
    k = kind.strip().lower()
    if k not in ("position", "colour", "color", "beam", "intensity"):
        return {"ok": False, "error": "kind must be position, colour, beam or intensity"}
    step: dict = {{"color": "colour", "intensity": "intensity_palette"}.get(k, k): palette_id}
    if groups:
        step["groups"] = groups
    if time:
        step["time"] = time
    return E.apply_look([step])


@mcp.tool(annotations=LIVE)
def apply_fx(groups: Annotated[list[int], Field(description="group ids in the exact selection order")],
             kind: Annotated[str, Field(description="dim chase, circle, pan, tilt, square, diamond, figof8, figof8vert (RU names work too)")],
             direction: str = "out", spread: str = "groups", width: int | None = None,
             bpm: float | None = None, speed_master: int = 3, plan_only: bool = False,
             exec_page: Annotated[int | None, Field(description="press this exact Execute button instead (see find_exec)")] = None,
             exec_item: int | None = None) -> dict:
    """Select groups (in order) and add one standard MagicQ FX (drives the MagicQ window with the real mouse/keyboard), or press an explicit exec_page/exec_item."""
    return E.apply_fx(groups, kind, direction, spread, width, bpm, speed_master, plan_only, exec_page, exec_item)


@mcp.tool(annotations=READ)
def find_exec(query: Annotated[str, Field(description="words that must all appear in the button name, e.g. 'circle'")], limit: int = 12) -> dict:
    """Find Execute buttons by name on the page currently shown in MagicQ; returns item numbers and OSC addresses."""
    return E.find_exec(query, limit)


@mcp.tool(annotations=LIVE)
def select_groups(groups: Annotated[list[int], Field(description="group ids in selection order")]) -> dict:
    """Deselect all heads, then select the given groups strictly in order."""
    return E.select_groups(groups)


@mcp.tool(annotations=LIVE)
def clear_programmer() -> dict:
    """Deselect all heads and clear the programmer (also removes programmer FX)."""
    return E.clear_programmer()


@mcp.tool(annotations=WRITE)
def record_cue(pb: Annotated[int, Field(description="playback 1..10 (0 = currently selected)")],
               cue: Annotated[str | None, Field(description="cue id, e.g. '3' or '2.5'; omit = next free cue")] = None,
               mode: Annotated[str, Field(description="new (append) | replace | merge | remove")] = "new",
               confirm: Annotated[bool, Field(description="must be true to actually record")] = False,
               clear_after: Annotated[bool, Field(description="clear the programmer after recording (default; keeps old heads out of the next cue)")] = True) -> dict:
    """Record the programmer (EVERYTHING in it) into a playback cue. CHANGES THE SHOW. Check get_state('playbacks') first. For several cues build each look from a clean programmer: prefer apply_look(record=...) or build_cue_list."""
    return E.record_cue(pb, cue, mode, confirm, clear_after)


@mcp.tool(annotations=LIVE)
def read_cue(q: Annotated[int, Field(description="cue STORE number from get_state('cue_stack'), e.g. 12 for Q12 (not the cue id in the stack)")]) -> dict:
    """What is inside a recorded cue: per group the intensity, position, colour / beam and their fade times. Loads the cue into the programmer and clears it again; refuses if the programmer is in use. Use it to verify recorded cues."""
    return E.read_cue(q)


@mcp.tool(annotations=WRITE)
def copy_cue(q: Annotated[int, Field(description="source cue STORE number, e.g. 12 for Q12")],
             pb: Annotated[int, Field(description="target playback 1..10 on the current page")],
             cue: Annotated[str | None, Field(description="target cue id in that stack, e.g. '3'; omit with mode=new")] = None,
             mode: Annotated[str, Field(description="merge (default) | replace | new")] = "merge",
             confirm: Annotated[bool, Field(description="must be true to actually record")] = False) -> dict:
    """Copy a finished look into another cue (include + record + clear) instead of building it again; the copy is independent. CHANGES THE SHOW. Verify the target with read_cue."""
    return E.copy_cue(q, pb, cue, mode, confirm)


@mcp.tool(annotations=WRITE)
def record_palette(kind: Annotated[str, Field(description="position | colour | beam")], palette_id: int,
                   confirm: bool = False) -> dict:
    """Record the programmer into a palette slot (overwrites it). CHANGES THE SHOW."""
    return E.record_palette(kind, palette_id, confirm)


# ================================================================= live control
@mcp.tool(annotations=LIVE)
def playback(action: Annotated[str, Field(description="go | back | pause | activate | release | test | untest | level | jump | flash | ffwd | fback | page")],
             pb: Annotated[int, Field(description="1..10")] = 1, level: Annotated[float | None, Field(description="0-100 for action=level")] = None,
             cue: Annotated[str | None, Field(description="cue id for action=jump, e.g. '2.5'")] = None,
             fade_s: float | None = None, page: int | None = None) -> dict:
    """Run a playback command (GO, back, release, fader level, jump to cue, flash, page change)."""
    return E.playback(action, pb, level, cue, fade_s, page)


@mcp.tool(annotations=LIVE)
def exec_item(page: int, item: int, action: Annotated[str, Field(description="press (clean tap/toggle) | on | off | level")] = "press",
              level: Annotated[float | None, Field(description="0..1 for action=level")] = None) -> dict:
    """Press an Execute-window button/fader by page and item number."""
    return E.exec_item(page, item, action, level)


@mcp.tool(annotations=LIVE)
def set_bpm(bpm: Annotated[float, Field(description="20..300")], speed_master: int = 3) -> dict:
    """Tap a Speed Master to the given BPM (tap targets: speed_taps in data/config.json) and report what MagicQ measured."""
    return E.set_bpm(bpm, speed_master)


@mcp.tool(annotations=LIVE)
def blackout(on: bool) -> dict:
    """Blackout on (true) / off (false)."""
    return E.blackout(on)


@mcp.tool(annotations=WRITE)
def rpc_raw(command: Annotated[str, Field(description="ONE CREP command, e.g. '04,1,H' or '2G'")], confirm: bool = False) -> dict:
    """Escape hatch: send one CREP command over /rpc. Save/Load/Import/Shutdown/Emergency are always refused; writes need confirm=true."""
    return E.rpc_raw(command, confirm)


@mcp.tool(annotations=WRITE)
def osc_raw(address: str, args: list[Any] | None = None, confirm: bool = False) -> dict:
    """Escape hatch: send an OSC message to a known MagicQ address (pb, exec, console keys, Automation addresses)."""
    return E.osc_raw(address, args, confirm)


# ================================================================== timecode
@mcp.tool(annotations=LIVE)
def timecode_markers_csv(markers: Annotated[list[dict[str, Any]], Field(description="[{time: seconds | 'mm:ss.x' | 'hh:mm:ss.cc', name, long?}]")],
                         name: str, fmt: Annotated[str, Field(description="simple | reaper | audacity")] = "simple") -> dict:
    """Write a marker CSV into ./out/timecode for MagicQ's importer (Timeline -> IMPORT TC TRACK / Cue Stack -> IMPORT TC TIMINGS)."""
    return E.timecode_csv(markers, name, fmt)


@mcp.tool(annotations=LIVE)
def beat_markers_csv(bpm: float, bars: int, name: str, beats_per_bar: int = 4, start_s: float = 0.0,
                     every_beats: int = 4, fmt: str = "simple") -> dict:
    """Generate a beat/bar grid of markers for a track (CSV in ./out/timecode)."""
    return E.beat_markers(bpm, bars, name, beats_per_bar, start_s, every_beats, fmt)


@mcp.tool(annotations=LIVE)
def schedule_playback(pb: int, times: Annotated[list[Any], Field(description="offsets from now: seconds or 'mm:ss.x'")],
                      action: str = "go", label: str = "") -> dict:
    """Fire a playback command (default GO) at given offsets in the background (e.g. 'Learn Timing' presses). Returns job_id."""
    return E.schedule_playback(pb, times, action, label)


@mcp.tool(annotations=LIVE)
def cancel_schedule(job_id: str) -> dict:
    """Cancel a schedule from schedule_playback."""
    return E.cancel_schedule(job_id)


@mcp.tool(annotations=READ)
def list_schedules() -> list[dict]:
    """Running / finished background schedules."""
    return E.schedules()




@mcp.tool(annotations=WRITE)
def build_cue_list(pb: Annotated[int, Field(description="playback 1..10")],
                   looks: Annotated[list[dict[str, Any]], Field(description="[{name, steps:[apply_look steps]}] - each look becomes a NEW cue on the playback, in order")],
                   confirm: bool = False, plan_only: bool = False) -> dict:
    """Record a whole sequence of looks as consecutive cues on one playback (CHANGES THE SHOW; cue names cannot be set remotely)."""
    return E.build_cue_list(pb, looks, confirm, plan_only=plan_only)


@mcp.tool(annotations=LIVE)
def analyze_audio(path: Annotated[str, Field(description="audio file: wav/mp3/flac/m4a/ogg")], name: str | None = None,
                  fmt: str = "simple", write_csv: bool = True) -> dict:
    """Estimate BPM, first beat, bar grid and loud/quiet sections of a track and write a marker CSV for MagicQ's timecode importer."""
    return E.analyze_audio(path, name, fmt, write_csv)


@mcp.tool(annotations=LIVE)
def transcribe_audio_markers(path: str, name: str | None = None, model: str = "small", language: str | None = None, fmt: str = "simple") -> dict:
    """Whisper a track and write one timecode marker per sung/spoken phrase (lyric cues). Local, offline."""
    return E.transcribe_audio_markers(path, name, model, language, fmt)



@mcp.tool(annotations=LIVE)
def fx_standard(effect: Annotated[str, Field(description="standard MagicQ FX: dim chase, dim ramp, flicker, circle, square, diamond, figof8, pan, tilt, ...")],
                speed: Annotated[float | None, Field(description="seconds per cycle, e.g. 0.5")] = None,
                size: float | None = None, width: Annotated[float | None, Field(description="percent, e.g. 10")] = None,
                xfade: float | None = None,
                direction: Annotated[str | None, Field(description="fwd, bkwd, centre in, centre out, fwd bounce, rnd, left/right, ...")] = None,
                group_spread: Annotated[str | None, Field(description="groups | all | within | grid h | grid v | grid all")] = None) -> dict:
    """Add a STANDARD MagicQ FX to the currently selected heads and set speed/size/width/direction/group spread.
    Drives the MagicQ PC window (the user's mouse/keyboard are used for ~10 s) and reads every value back from the web page.
    For dimmer FX do NOT set a base intensity of 100% - the FX would be invisible."""
    return E.fx_standard(effect, speed, size, width, xfade, direction, group_spread)


@mcp.tool(annotations=LIVE)
def notify_operator(message: Annotated[str, Field(description="short plain text for the operator's Telegram (no secrets)")]) -> dict:
    """Send a message to the operator's Telegram. Use only when blocked and an answer is needed, or when a long job is finished."""
    from magicq_mcp import notify
    return notify.send(message)

# ================================================================== voice text
@mcp.tool(annotations=LIVE)
def voice_command(text: Annotated[str, Field(description="a spoken-style command in Russian or English")],
                  execute: bool = False, confirm: bool = False) -> dict:
    """Parse a natural-language command with the offline grammar (same parser the voice app uses). execute=false only shows the plan."""
    from magicq_mcp.voice.nlu import parse

    plan = parse(text)
    out: dict[str, Any] = {"ok": plan.ok, "heard": text, "summary": plan.summary, "plan": plan.calls, "needs_confirm": plan.needs_confirm}
    if not plan.ok:
        out["error"] = plan.error
        return out
    if execute:
        out["results"] = E.run_plan(plan.calls, confirm=confirm)
    return out


# ================================================================== resources
@mcp.resource("magicq://start-here", mime_type="text/markdown")
def start_here() -> str:
    """Workflow and safety rules for agents."""
    return (Path(__file__).parent / "notes" / "00_start_here.md").read_text(encoding="utf-8")


@mcp.resource("magicq://crep", mime_type="text/markdown")
def crep() -> str:
    """CREP command table."""
    return (Path(__file__).parent / "notes" / "01_crep_commands.md").read_text(encoding="utf-8")


if __name__ == "__main__":
    mcp.run()
