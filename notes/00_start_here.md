# Start here (workflow for an AI agent)

You control a running MagicQ PC over OSC (UDP 8000) and read it over HTTP (8080). Show files are never touched.

1. `status`; then `get_state("groups" | "positions" | "colours" | "beams" | "intensities")` - never guess ids.
2. The rig is unknown until the user describes it: `notes/03_rig_geometry.md`.
3. Programmer = the look being built. `apply_look` selects groups in the given order and applies palettes; fans follow that order.
4. `record_cue` / `apply_look(record=...)` put the programmer into a playback cue (needs `confirm=true`).
5. One console = one programmer: never run two builders at once, and ask the user not to touch MagicQ while cues are recorded.
6. Verify with `read_cue` and `get_state("cue_stack")`.

Digits / ENTER / @ cannot be typed over `/rpc`; palettes with time go through the on-screen keypad (`time="5*+"`).
Do not toggle `/feedback/off`: MagicQ then stops answering `/feedback/pb+exec` for a long time.
