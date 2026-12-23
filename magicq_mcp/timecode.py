"""Timecode helpers: marker CSV for MagicQ's own importer, beat grids, timed GO scheduling.

We never write into MagicQ folders. CSVs go to ./out/timecode and the user imports them
in MagicQ (Timeline -> IMPORT TC TRACK, or Cue Stack -> View TC -> IMPORT TC TIMINGS).
"""
from __future__ import annotations

import csv
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from .config import OUT

FPS = 100  # MagicQ internal TC resolution is hundredths of a second in the simple CSV format


def parse_time(t: float | int | str) -> float:
    """Seconds from 12.5 | '12.5' | '1:02.5' | '00:01:02.50' | '1:02:03:12' (HH:MM:SS:FF @ FPS=25)."""
    if isinstance(t, (int, float)):
        return float(t)
    s = str(t).strip().replace(",", ".")
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return float(s)
    parts = s.split(":")
    try:
        if len(parts) == 4:
            h, m, sec, fr = parts
            return int(h) * 3600 + int(m) * 60 + int(sec) + int(fr) / 25.0
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
    except ValueError:
        pass
    raise ValueError(f"bad time {t!r}")


def fmt_tc(seconds: float) -> str:
    cs = int(round(seconds * FPS))
    h, rem = divmod(cs, 3600 * FPS)
    m, rem = divmod(rem, 60 * FPS)
    s, c = divmod(rem, FPS)
    return f"{h:02d}:{m:02d}:{s:02d}.{c:02d}"


def beat_grid(bpm: float, bars: int, beats_per_bar: int = 4, start_s: float = 0.0,
              every_beats: int = 4, name_prefix: str = "bar") -> list[dict]:
    """Markers every `every_beats` beats (default each bar) for `bars` bars."""
    if not 20 <= bpm <= 300:
        raise ValueError("bpm must be 20..300")
    beat = 60.0 / bpm
    total_beats = bars * beats_per_bar
    out = []
    for i in range(0, total_beats, every_beats):
        out.append({"time": start_s + i * beat, "name": f"{name_prefix}{i // beats_per_bar + 1}", "long": f"beat {i + 1}"})
    return out


def write_marker_csv(markers: list[dict], name: str, fmt: str = "simple") -> dict:
    """fmt: simple (`HH:MM:SS.cc,short,long`), reaper, audacity. Returns the path and the text."""
    if not markers:
        raise ValueError("no markers")
    rows = sorted(((parse_time(m["time"]), str(m.get("name", "")), str(m.get("long", ""))) for m in markers))
    safe = re.sub(r"[^\w\-]+", "_", name).strip("_") or "markers"
    folder = OUT / "timecode"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{safe}.{ 'csv' if fmt != 'audacity' else 'txt'}"
    lines: list[str] = []
    if fmt == "simple":
        for t, short, long_ in rows:
            lines.append(f"{fmt_tc(t)},{short.replace(',', ' ')},{long_.replace(',', ' ')}")
    elif fmt == "reaper":
        lines.append("#,Name,Start,End,Length,Colour")
        for i, (t, short, _l) in enumerate(rows, 1):
            h, rem = divmod(int(t), 3600)
            m, s = divmod(rem, 60)
            fr = int(round((t - int(t)) * 25))
            lines.append(f"M{i},{short.replace(',', ' ')},{h}:{m:02d}:{s:02d}:{fr:02d},,,FFF80A")
    elif fmt == "audacity":
        for t, short, _l in rows:
            lines.append(f"{t:.6f}\t{t:.6f}\t{short}")
    else:
        raise ValueError("fmt must be simple|reaper|audacity")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"path": str(path), "count": len(rows), "format": fmt, "preview": lines[:8]}


class Scheduler:
    """Fires callables at offsets from `start` (used for 'Learn Timing' GO presses). Cancellable."""

    def __init__(self) -> None:
        self._jobs: dict[str, dict] = {}

    def start(self, label: str, offsets_s: list[float], fn: Callable[[int, float], None]) -> str:
        jid = uuid.uuid4().hex[:8]
        stop = threading.Event()
        info = {"label": label, "count": len(offsets_s), "fired": 0, "stop": stop, "started": time.time(), "done": False}
        self._jobs[jid] = info

        def run() -> None:
            t0 = time.monotonic()
            for i, off in enumerate(sorted(offsets_s)):
                delay = off - (time.monotonic() - t0)
                if stop.wait(max(0.0, delay)):
                    break
                try:
                    fn(i, off)
                except Exception as exc:  # keep the schedule alive, record the error
                    info["error"] = str(exc)
                info["fired"] += 1
            info["done"] = True

        threading.Thread(target=run, daemon=True, name=f"sched-{jid}").start()
        return jid

    def cancel(self, jid: str) -> bool:
        j = self._jobs.get(jid)
        if not j:
            return False
        j["stop"].set()
        return True

    def list(self) -> list[dict]:
        return [{"id": k, **{x: v for x, v in j.items() if x != "stop"}} for k, j in self._jobs.items()]
