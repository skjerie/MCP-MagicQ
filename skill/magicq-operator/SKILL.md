---
name: magicq-operator
description: Operate ChamSys MagicQ (PC) through the `magicq` MCP server - select groups in order, call palettes with fade / fan times, record, read and copy cues, build shows to a track, standard FX, timecode markers, voice commands. Use whenever the user mentions MagicQ, ChamSys, Камсис, группы, палитры, позиция, веер, FX, эффект, кью, плейбек, таймкод, or asks to control the lighting console.
---

# MagicQ operator (MCP `magicq`)

Tools are named `mcp__magicq__<tool>`. If they are missing, the server is not loaded: `claude mcp list` must show `magicq`; then start a new session.
Console: MagicQ PC (tested on 1.9.9), web server on `127.0.0.1:8080`, OSC in 8000, feedback 9000.

## 0. Safety
- Only OSC / HTTP / the MagicQ window. Never read, write or patch show files (`*.shw`, `*.sbk`, `*.xhw`, `Documents\MagicQ\`, `Program Files\ChamSys Ltd\`).
- CREP 90 91 92 93 94 112 911 999 (save / load / import / shutdown / emergency) are refused by the server.
- Recording changes the show and needs `confirm=true`: `record_cue`, `record_palette`, `copy_cue`, `apply_look(record=...)`, `build_cue_list`, CREP 19-23, 200-203, 210-213. Record only when the user asked for it, only where they asked. Do not touch their other cues.
- CREP playback numbers act on the CURRENT playback page. Agree on the page and a free playback first. Suggest saving the show before the first recording.
- Do not activate a cue stack with an audio file from automation, and never poll `outputs.html?8=x`: both can crash MagicQ PC. Keep >= 0.8 s between CREP palette includes.

## 1. First session on a rig
Nothing is known about the rig. Read `notes/03_rig_geometry.md`, ask its questionnaire, compare the answers with `get_state("groups")`, and save the filled map in `notes/my_rig.md`. Read palette ids with `get_state("positions" | "colours" | "beams" | "intensities")`; never guess ids. Unnamed groups and palettes are real.

## 2. Workflow
1. `status`, then read ids.
2. Build the look: `apply_look(steps, plan_only=true)` when unsure, then run it.
3. Every cue starts from a CLEARED programmer and it is cleared after recording, otherwise heads of the previous look get into the cue. This is the default of `apply_look(record=...)`, `record_cue`, `build_cue_list`. Exception: "record what is there now" - clear only afterwards.
4. Verify by reading back (section 5); `ok: true` alone is not a proof.

Step keys of `apply_look`: `groups:[ids in selection order]`, `position|colour|beam|intensity_palette:<id>`, `time`, `intensity:0-100`, `attributes:{}`, `locate`, `fx_std:{effect, speed, size, width, xfade, direction, group_spread}`.
Example: `[{"groups":[1,2],"colour":2,"time":"2*+"},{"groups":[1,2],"position":5,"time":"1*"}]`

## 3. Palettes with time and fan ("offset")
- `apply_palette("colour", 2, groups=[1], time="5*+")` or step key `time`. Works for intensity, position, colour and beam palettes.
- `5` plain 5 s fade; `5*` first -> last; `5*/` last -> first; `5*+` edges into the centre; `5*-` centre out to the edges; `5*.` random; `10/2*+` 10 s total, 2 s per head.
- The fan follows the SELECTION ORDER; the "centre" is the middle of the selected list.
- Typed on the MagicQ keypad with window messages: no mouse, no focus. The window may be behind others at any size, but not minimized; panel mode Full.
- It touches only the selected heads. A CREP palette include (no `time`) hits EVERY head stored in the palette; the tool selects your groups again afterwards.
- Always pass `groups`: the tool then checks every group and retypes up to 3 times. Do not send an attribute a fixture does not have, and do not overlap groups in one look.
- A palette without a time keeps the time already in the programmer; type `0` to be explicit.
- MagicQ stores a fan as delays plus a fade, so the wave ends a little after the given time.

## 4. Cues
- `record_cue(pb, cue?, mode=new|replace|merge|remove, confirm)`: merge keeps Wait / Halt of a timecoded cue.
- `read_cue(q)`: values and times of every group; `q` = cue STORE number (Q12) from `get_state("cue_stack")`. Refuses while the programmer is in use.
- `copy_cue(q, pb, cue, mode, confirm)`: a finished look into another cue. Check the first copy with `read_cue`.
- Bump = cue 1: 100 % at once, cue 2: the same heads to 0 in 0.3 s. More: `notes/04_effect_recipes.md`.
- Show to a track: `notes/02_show_to_track.md`, template `show/show_template.py`.

## 5. Verification (read-only)
`get_state("cue_stack")` (the SELECTED playback), `read_cue`, web `prog.html?1=x` values, `?3=x` FX, `?4=x` times. `playbacks.html` can show another page than the console's current one. Say what was verified (contents) and what was not (light on stage).

## 6. Standard FX
`fx_standard(effect, speed, size, width, xfade, direction, group_spread)` acts on the selected heads and drives the MagicQ window with the REAL mouse and keyboard for ~10 s: ask the user first. `speed` = seconds per cycle. A dimmer FX is invisible on a base intensity of 100 %.

## 7. CREP essentials (`rpc_raw`, only if no tool fits)
`03H` deselect, `04,<g>H` select ONE group (replaces the selection), `05,<level>H` intensity, `09H` clear, `10/11/12,<id>H` include position / colour / beam palette, `13,<Q>H` include cue, `200/201/202/203,<pb>[,<cue>]H` record / replace / merge / remove, `<n>P` page. Full list: `notes/01_crep_commands.md`. `remote.html?ans=` takes only heads, groups and levels; `GP5@50` there means HEAD 5.

## 8. Reporting
Answer in the user's language. Say what was applied, where it was recorded, what was verified and how, and what is left in the programmer.
