"""Voice controller: mic -> Whisper -> grammar (or LLM) -> Engine. Run via voice.py in the project root."""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import threading
import time
from typing import Any

from ..config import Config
from ..engine import Engine
from .nlu import Plan, parse

YES = re.compile(r"\b(да|подтверждаю|подтвердить|давай|ок|окей|yes|confirm|ok|okay|do it|go ahead|yep)\b", re.I)
NO = re.compile(r"\b(нет|отмена|отмени|не надо|стоп|no|cancel|abort|nope)\b", re.I)


def speak(text: str) -> None:
    """Fire-and-forget Windows TTS (System.Speech)."""
    safe = text.replace("'", " ").replace('"', " ")[:200]
    ps = f"Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('{safe}')"
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-Command", ps], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


class VoiceController:
    def __init__(self, engine: Engine, llm=None, wake: list[str] | None = None, tts: bool = False, confirm_timeout: float = 15.0,
                 allow_fx: bool = False):
        self.engine = engine
        self.llm = llm
        self.wake = [w.lower() for w in (wake or [])]
        self.tts = tts
        self.confirm_timeout = confirm_timeout
        self.pending: tuple[Plan, float] | None = None
        self.allow_fx = allow_fx      # FX by voice drive the MagicQ window (mouse/keyboard): off unless asked for

    # ------------------------------------------------------------------
    def _strip_wake(self, text: str) -> str | None:
        if not self.wake:
            return text
        low = text.lower().strip(" ,.!?")
        for w in self.wake:
            if low.startswith(w):
                return low[len(w):].lstrip(" ,.!?:-")
        return None  # not addressed to us

    def handle_text(self, text: str) -> dict[str, Any]:
        text = (text or "").strip()
        if not text:
            return {"ok": False, "status": "empty"}
        cmd = self._strip_wake(text)
        if cmd is None:
            return {"ok": False, "status": "ignored", "heard": text}

        if self.pending:
            plan, ts = self.pending
            self.pending = None
            if time.time() - ts <= self.confirm_timeout:
                if YES.search(cmd) and not NO.search(cmd):
                    return self._run(plan, confirm=True, heard=text)
                if NO.search(cmd):
                    return {"ok": True, "status": "cancelled", "heard": text, "say": "Отменено"}
            # anything else: treat as a fresh command

        plan = parse(cmd)
        if not plan.ok and self.llm is not None:
            plan = self.llm.plan(cmd)
        if plan.ok and not self.allow_fx and any("fx" in (st or {}) or "fx_std" in (st or {})
                                                 for c in plan.calls for st in (c.get("args", {}).get("steps") or [])):
            return {"ok": False, "status": "fx_disabled", "heard": text, "error": "эффекты голосом отключены",
                    "say": "Эффекты голосом отключены"}
        if not plan.ok:
            return {"ok": False, "status": "not_understood", "heard": text, "error": plan.error, "say": plan.error}
        if plan.needs_confirm:
            self.pending = (plan, time.time())
            return {"ok": True, "status": "needs_confirm", "heard": text, "summary": plan.summary, "plan": plan.calls,
                    "say": f"{plan.summary}. Подтвердить запись? Скажи да или нет."}
        return self._run(plan, confirm=False, heard=text)

    def _run(self, plan: Plan, confirm: bool, heard: str) -> dict[str, Any]:
        results = self.engine.run_plan(plan.calls, confirm=confirm)
        ok = all(r.get("ok", False) for r in results)
        err = next((r.get("error") for r in results if not r.get("ok", False)), None)
        return {"ok": ok, "status": "done" if ok else "failed", "heard": heard, "summary": plan.summary,
                "results": results, "error": err, "say": plan.summary if ok else f"Ошибка: {err}"}


def build_llm(args: argparse.Namespace, engine: Engine):
    if args.llm == "none":
        return None
    from .llm import LLMPlanner

    if args.llm == "haiku":
        return LLMPlanner(engine, "anthropic", args.llm_model)
    return LLMPlanner(engine, "openai", args.llm_model, args.base_url)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="magicq-voice", description="Voice control for ChamSys MagicQ")
    ap.add_argument("--mode", choices=["ptt", "vad", "text", "wav"], default="ptt",
                    help="ptt = hold a key and speak; vad = hands-free; text = type commands; wav = transcribe a file once")
    ap.add_argument("--key", default="f9", help="push-to-talk key (f9, space, ctrl_r ...)")
    ap.add_argument("--mic", default=None, help="input device name fragment or index")
    ap.add_argument("--model", default="auto", help="Whisper model: auto (GPU: large-v3-turbo, else CPU: small) / tiny / base / small / medium / large-v3-turbo / large-v3")
    ap.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    ap.add_argument("--lang", default=None, help="force language: ru / en (default: auto)")
    ap.add_argument("--llm", default="none", choices=["none", "haiku", "local"], help="fallback planner for free-form speech")
    ap.add_argument("--llm-model", default=None)
    ap.add_argument("--base-url", default=None, help="OpenAI-compatible URL for --llm local (default Ollama)")
    ap.add_argument("--wake", default=None, help="comma list of wake words (hands-free safety), e.g. 'свет,light'")
    ap.add_argument("--vad-threshold", type=float, default=0.015)
    ap.add_argument("--allow-fx", action="store_true", help="allow FX words by voice (drives the MagicQ window with mouse/keyboard)")
    ap.add_argument("--dry-run", action="store_true", help="print what would be sent, send nothing")
    ap.add_argument("--speak", action="store_true", help="speak replies (Windows TTS)")
    ap.add_argument("--wav", default=None, help="audio file for --mode wav")
    args = ap.parse_args(argv)

    cfg = Config.load()
    if args.dry_run:
        cfg.dry_run = True
    engine = Engine(cfg)
    vc = VoiceController(engine, build_llm(args, engine), [w.strip() for w in args.wake.split(",")] if args.wake else None, args.speak,
                         allow_fx=args.allow_fx)

    def show(res: dict) -> None:
        tag = {"done": "OK ", "failed": "ERR", "needs_confirm": "???", "cancelled": "-- ", "not_understood": "?? ", "ignored": "   "}.get(res.get("status"), "   ")
        print(f"[{tag}] «{res.get('heard', '')}» -> {res.get('summary') or res.get('error') or res.get('status')}", flush=True)
        for r in res.get("results", []):
            for line in r.get("plan", []) or r.get("executed", []):
                print(f"        {line}", flush=True)
        if args.speak and res.get("say"):
            speak(res["say"])

    print(f"[magicq-voice] target {cfg.host}:{cfg.osc_port}  dry_run={cfg.dry_run}  mode={args.mode}  llm={args.llm}")
    if args.mode == "text":
        print("Type commands (Ctrl+C to quit). Examples: 'группы 1 2 3 круг наружу ширина 50', 'запиши на плейбек 3'")
        try:
            while True:
                show(vc.handle_text(input("> ")))
        except (EOFError, KeyboardInterrupt):
            return 0

    from .stt import WhisperSTT

    print(f"[magicq-voice] loading Whisper '{args.model}' ...", flush=True)
    if args.model == "auto":
        try:
            stt = WhisperSTT("large-v3-turbo", "cuda", language=args.lang).load()
        except Exception:  # noqa: BLE001 - no usable GPU: fall back to a CPU-sized model
            stt = WhisperSTT("small", "cpu", language=args.lang).load()
    else:
        stt = WhisperSTT(args.model, args.device, language=args.lang).load()
    print(f"[magicq-voice] Whisper ready on {stt.device}", flush=True)

    if args.mode == "wav":
        from .stt import load_audio

        tr = stt.transcribe(load_audio(args.wav))
        print(f"[stt {tr.seconds:.1f}s {tr.language}] {tr.text}")
        show(vc.handle_text(tr.text))
        return 0

    from .mic import PushToTalk, VadListener

    src = PushToTalk(args.key, args.mic) if args.mode == "ptt" else VadListener(args.mic, args.vad_threshold)
    src.start()
    print(f"[magicq-voice] {'hold ' + args.key.upper() + ' and speak' if args.mode == 'ptt' else 'listening hands-free'} — Ctrl+C to quit", flush=True)
    try:
        while True:
            audio = src.get(timeout=0.5)
            if audio is None:
                continue
            if isinstance(src, VadListener):
                src.muted = True
            tr = stt.transcribe(audio)
            if tr.text:
                print(f"[stt {tr.seconds:.1f}s {tr.language}] {tr.text}", flush=True)
                show(vc.handle_text(tr.text))
            if isinstance(src, VadListener):
                src.muted = False
    except KeyboardInterrupt:
        pass
    finally:
        src.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
