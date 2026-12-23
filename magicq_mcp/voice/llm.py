"""LLM fallback planner: turns a free-form (Russian/English) request into Engine tool calls.

Providers
  anthropic   Claude Haiku 5.5 (default model 'claude-haiku-5-5'); credentials: ANTHROPIC_API_KEY or `ant auth login`
  openai      any OpenAI-compatible local server with tool calling (Ollama, LM Studio, llama.cpp): base_url + model
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

from ..engine import Engine
from .nlu import Plan

STEP_SCHEMA = {
    "type": "object",
    "properties": {
        "groups": {"type": "array", "items": {"type": "integer"}, "description": "group ids in selection order"},
        "position": {"type": "integer"}, "colour": {"type": "integer"}, "beam": {"type": "integer"},
        "intensity": {"type": "integer", "minimum": 0, "maximum": 100},
        "fade": {"type": "number"},
        "attributes": {"type": "object", "additionalProperties": {"type": "integer"}},
        "fx": {"type": "object", "properties": {
            "kind": {"type": "string", "description": "dim chase, circle, pan, tilt, square, diamond, figof8, figof8vert"},
            "direction": {"type": "string", "enum": ["out", "in", "forward", "bounce"]},
            "spread": {"type": "string", "enum": ["within", "groups", "all"]},
            "width": {"type": "integer", "minimum": 0, "maximum": 100},
            "bpm": {"type": "number"}, "speed_master": {"type": "integer"}},
            "required": ["kind"]},
    },
}
TOOLS: list[dict[str, Any]] = [
    {"name": "apply_look", "description": "Build a look in the lighting programmer. Several steps allowed (e.g. group 1 -> position 5, then groups 1 2 -> colour 12). Optionally record into a playback.",
     "input_schema": {"type": "object", "properties": {
         "steps": {"type": "array", "items": STEP_SCHEMA},
         "record": {"type": "object", "properties": {"pb": {"type": "integer"}, "cue": {"type": "string"},
                                                       "mode": {"type": "string", "enum": ["new", "replace", "merge", "remove"]}}, "required": ["pb"]},
         "clear_after": {"type": "boolean"}}, "required": ["steps"]}},
    {"name": "playback", "description": "Playback control on PB1..PB10.",
     "input_schema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["go", "back", "release", "activate", "level", "jump", "flash", "page"]},
         "pb": {"type": "integer"}, "level": {"type": "number"}, "cue": {"type": "string"}, "page": {"type": "integer"}},
         "required": ["action"]}},
    {"name": "set_bpm", "description": "Set tempo of a speed master.", "input_schema": {"type": "object", "properties": {"bpm": {"type": "number"}, "speed_master": {"type": "integer"}}, "required": ["bpm"]}},
    {"name": "blackout", "description": "Blackout on/off.", "input_schema": {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]}},
    {"name": "clear_programmer", "description": "Clear selection, programmer values and programmer FX.", "input_schema": {"type": "object", "properties": {}}},
    {"name": "record_cue", "description": "Record the current programmer into a playback cue (changes the show).",
     "input_schema": {"type": "object", "properties": {"pb": {"type": "integer"}, "cue": {"type": "string"}, "mode": {"type": "string", "enum": ["new", "replace", "merge", "remove"]}}, "required": ["pb"]}},
]
WRITE_TOOLS = {"record_cue"}

SYSTEM = """You translate spoken lighting-console requests (Russian or English, possibly with speech-recognition errors) into tool calls for a ChamSys MagicQ.
Rules:
- Use only ids that exist: the show context below lists groups and palettes with names. Map names to ids ("front wash" -> the group whose name contains it). If a number is given, trust it.
- Group order matters: keep the order the user spoke.
- Call apply_look for anything about groups / palettes / intensity / effects. One step per distinct group set.
- Only add `record` when the user clearly asks to record/save to a playback.
- If the request is unclear or unsafe, call no tool and reply with one short clarifying sentence.
- Never invent ids. Be terse."""


def build_context(engine: Engine, max_groups: int = 80, max_pal: int = 40) -> str:
    parts = []
    try:
        g = engine.get_state("groups")["items"][:max_groups]
        parts.append("Groups: " + "; ".join(f"{i['id']}={i['name'] or '-'}({i['heads']})" for i in g))
        for v, lab in (("positions", "Positions"), ("colours", "Colours"), ("beams", "Beams")):
            it = engine.get_state(v)["items"][:max_pal]
            parts.append(f"{lab}: " + "; ".join(f"{i['id']}={i['name']}" for i in it))
        pb = engine.get_state("playbacks", include_empty=True)["items"]
        parts.append("Playbacks: " + "; ".join(f"PB{i['pb']}={i['text'] or 'empty'}" for i in pb))
        fx = engine.list_fx()
        parts.append("FX kinds: " + ", ".join(fx.get("kinds", {}).keys()))
    except Exception as exc:  # noqa: BLE001
        parts.append(f"(show context unavailable: {exc})")
    return "\n".join(parts)


class LLMPlanner:
    def __init__(self, engine: Engine, provider: str = "anthropic", model: str | None = None,
                 base_url: str | None = None, api_key: str | None = None):
        self.engine = engine
        self.provider = provider
        self.model = model or ("claude-haiku-5-5" if provider == "anthropic" else "qwen2.5:7b-instruct")
        self.base_url = base_url or os.environ.get("OPENAI_BASE_URL", "http://localhost:11434/v1")
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "local")
        self._ctx = ("", 0.0)
        self._client = None

    def context(self) -> str:
        text, ts = self._ctx
        if time.time() - ts > 90:
            text = build_context(self.engine)
            self._ctx = (text, time.time())
        return text

    # ----------------------------------------------------------------
    def plan(self, utterance: str) -> Plan:
        try:
            calls, said = self._call_anthropic(utterance) if self.provider == "anthropic" else self._call_openai(utterance)
        except Exception as exc:  # noqa: BLE001
            return Plan(False, error=f"LLM unavailable: {exc}")
        if not calls:
            return Plan(False, error=said or "LLM returned no action")
        return Plan(True, calls, summary="LLM: " + ", ".join(c["tool"] for c in calls),
                    needs_confirm=any(c["tool"] in WRITE_TOOLS or c["args"].get("record") for c in calls))

    def _system(self) -> str:
        return SYSTEM + "\n\nShow context:\n" + self.context()

    def _call_anthropic(self, utterance: str) -> tuple[list[dict], str]:
        import anthropic

        if self._client is None:
            self._client = anthropic.Anthropic()  # ANTHROPIC_API_KEY or `ant auth login` credentials
        resp = self._client.messages.create(
            model=self.model, max_tokens=1024,
            system=[{"type": "text", "text": self._system(), "cache_control": {"type": "ephemeral"}}],
            tools=TOOLS, tool_choice={"type": "auto"},
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": utterance}],
        )
        calls, said = [], ""
        for block in resp.content:
            if block.type == "tool_use":
                calls.append({"tool": block.name, "args": dict(block.input)})
            elif block.type == "text":
                said += block.text
        return calls, said.strip()

    def _call_openai(self, utterance: str) -> tuple[list[dict], str]:
        import httpx

        body = {
            "model": self.model, "temperature": 0,
            "messages": [{"role": "system", "content": self._system()}, {"role": "user", "content": utterance}],
            "tools": [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}} for t in TOOLS],
        }
        r = httpx.post(f"{self.base_url.rstrip('/')}/chat/completions", json=body, timeout=60,
                       headers={"Authorization": f"Bearer {self.api_key}"})
        r.raise_for_status()
        msg = r.json()["choices"][0]["message"]
        calls = []
        for tc in msg.get("tool_calls") or []:
            args = tc["function"].get("arguments") or "{}"
            calls.append({"tool": tc["function"]["name"], "args": json.loads(args) if isinstance(args, str) else args})
        return calls, (msg.get("content") or "").strip()
