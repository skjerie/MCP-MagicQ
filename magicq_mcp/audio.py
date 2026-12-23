"""Light audio analysis (numpy only): tempo, beat grid, loud/quiet sections -> timecode markers.

Good enough to lay a bar grid and section markers under a track for MagicQ's timecode importer.
It is an estimator, not a transcription: check the first beat / BPM by ear before trusting it.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .config import is_forbidden_path

SR = 16000
HOP = 160           # 10 ms
N_FFT = 512
AUDIO_EXT = {".wav", ".mp3", ".flac", ".m4a", ".ogg", ".aac", ".wma", ".opus"}


def _allowed_files() -> set[str]:
    """Exact audio files the user explicitly allowed although they live in a protected folder
    (data/audio_allow.txt, one full path per line, or env MAGICQ_AUDIO_ALLOW separated by ';'). Never a whole directory."""
    import os
    items = [x for x in os.environ.get("MAGICQ_AUDIO_ALLOW", "").split(";") if x.strip()]
    f = Path(__file__).resolve().parent.parent / "data" / "audio_allow.txt"
    if f.exists():
        items += [ln.strip() for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
    return {os.path.normcase(os.path.abspath(x)) for x in items}


def safe_audio_path(path: str) -> Path:
    import os
    p = Path(path).expanduser()
    explicit = os.path.normcase(os.path.abspath(str(p))) in _allowed_files() and p.suffix.lower() in AUDIO_EXT
    if is_forbidden_path(p) and not explicit:
        raise PermissionError(f"path not allowed: {p}")
    if p.suffix.lower() not in AUDIO_EXT:
        raise ValueError(f"not an audio file: {p.suffix}")
    if not p.exists():
        raise FileNotFoundError(str(p))
    return p


def _onset_envelope(y: np.ndarray) -> np.ndarray:
    if len(y) < N_FFT * 4:
        return np.zeros(1)
    n = 1 + (len(y) - N_FFT) // HOP
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n)[:, None]
    frames = y[idx] * np.hanning(N_FFT)
    mag = np.log1p(10 * np.abs(np.fft.rfft(frames, axis=1)))
    flux = np.maximum(mag[1:] - mag[:-1], 0).sum(axis=1)
    flux = np.concatenate([[0.0], flux])
    # remove slow trend
    k = 50
    trend = np.convolve(flux, np.ones(k) / k, mode="same")
    return np.maximum(flux - trend, 0)


def estimate_tempo(env: np.ndarray, lo: float = 70.0, hi: float = 180.0) -> float:
    fps = SR / HOP
    x = env - env.mean()
    if len(x) < fps * 4 or not np.any(x):
        return 0.0
    ac = np.correlate(x, x, mode="full")[len(x) - 1:]
    lags = np.arange(len(ac))
    bpm = np.where(lags > 0, 60.0 * fps / np.maximum(lags, 1), 0)
    mask = (bpm >= lo) & (bpm <= hi)
    if not mask.any():
        return 0.0
    # mild preference for 100-140 BPM to avoid octave errors
    w = np.where((bpm >= 95) & (bpm <= 150), 1.15, 1.0)
    best = np.argmax(np.where(mask, ac * w, -np.inf))
    if 1 <= best < len(ac) - 1:  # parabolic refinement
        a, b, c = ac[best - 1], ac[best], ac[best + 1]
        denom = a - 2 * b + c
        shift = 0.5 * (a - c) / denom if denom else 0.0
        best = best + shift
    return float(60.0 * fps / best)


def first_beat(env: np.ndarray, bpm: float) -> float:
    fps = SR / HOP
    period = 60.0 / bpm * fps
    best, best_score = 0.0, -1.0
    for off in np.arange(0, period, 0.5):
        pos = np.arange(off, len(env) - 1, period).astype(int)
        score = env[pos].sum()
        if score > best_score:
            best, best_score = off, score
    return float(best / fps)


def sections(y: np.ndarray, min_gap_s: float = 8.0, win_s: float = 3.0) -> list[dict]:
    fps = 10  # energy at 10 Hz
    step = SR // fps
    n = len(y) // step
    if n < fps * 12:
        return []
    rms = np.sqrt(np.mean(y[: n * step].reshape(n, step) ** 2, axis=1))
    w = int(win_s * fps)
    csum = np.concatenate([[0], np.cumsum(rms)])
    out, last = [], -1e9
    nov = []
    for i in range(w, n - w):
        before = (csum[i] - csum[i - w]) / w
        after = (csum[i + w] - csum[i]) / w
        nov.append((abs(after - before) / (max(before, after) + 1e-6), i))
    thr = max(0.25, float(np.percentile([v for v, _ in nov], 92)))
    for val, i in sorted(nov, reverse=True):
        t = i / fps
        if val < thr or any(abs(t - s["time"]) < min_gap_s for s in out):
            continue
        before = (csum[i] - csum[i - w]) / w
        after = (csum[i + w] - csum[i]) / w
        out.append({"time": round(t, 2), "kind": "up" if after > before else "down", "strength": round(float(val), 2)})
    return sorted(out, key=lambda s: s["time"])


def analyze(path: str, beats_per_bar: int = 4, max_markers: int = 400) -> dict:
    from .voice.stt import load_audio

    p = safe_audio_path(path)
    y = load_audio(str(p))
    dur = len(y) / SR
    env = _onset_envelope(y)
    bpm = estimate_tempo(env)
    res: dict = {"file": p.name, "duration_s": round(dur, 2), "bpm": round(bpm, 1) if bpm else None}
    if bpm:
        t0 = first_beat(env, bpm)
        beat = 60.0 / bpm
        res["first_beat_s"] = round(t0, 3)
        res["bars"] = int((dur - t0) // (beat * beats_per_bar))
    secs = sections(y)
    res["sections"] = secs
    res["note"] = "estimates: verify BPM and first beat by ear before importing"
    markers = []
    if bpm:
        bar = 60.0 / bpm * beats_per_bar
        t, i = res["first_beat_s"], 1
        while t < dur and len(markers) < max_markers:
            markers.append({"time": round(t, 3), "name": f"bar{i}", "long": f"bar {i}"})
            t += bar; i += 1
    for k, s in enumerate(secs, 1):
        markers.append({"time": s["time"], "name": f"SEC{k} {s['kind']}", "long": f"section {k} energy {s['kind']}"})
    res["markers"] = markers
    return res
