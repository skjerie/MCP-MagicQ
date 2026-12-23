"""Speech-to-text with faster-whisper (local). Auto-picks GPU if it really works, else CPU int8."""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass

import numpy as np

SAMPLE_RATE = 16000

# Domain vocabulary nudges Whisper towards our command words and numbers.
DEFAULT_PROMPT = (
    "Команды управления светом MagicQ: выбери группы 1 2 3, позиция 5, цвет 12, яркость 80 процентов, "
    "круг наружу, ширина 50, скорость 120, запиши на плейбек 3, блэкаут, очисти. "
    "MagicQ light console: select groups 1 2 3, position 5, colour 12, circle outward, width 50, "
    "record to playback 3, go playback 2, blackout, clear."
)


def _add_cuda_dlls() -> None:
    """Make pip-installed CUDA runtime DLLs (nvidia-cublas-cu12 / nvidia-cudnn-cu12) visible to ctranslate2 on Windows."""
    import os
    import site

    if os.name != "nt":
        return
    roots = [os.path.join(sp, "nvidia") for sp in site.getsitepackages()]
    for root in roots:
        if not os.path.isdir(root):
            continue
        for sub in os.listdir(root):
            b = os.path.join(root, sub, "bin")
            if os.path.isdir(b):
                os.add_dll_directory(b)
                os.environ["PATH"] = b + os.pathsep + os.environ.get("PATH", "")


def load_audio(path: str) -> np.ndarray:
    """Any audio file -> mono float32 16 kHz. Uses PyAV directly (faster-whisper's helper breaks with some PyAV builds)."""
    import av

    out = []
    with av.open(path) as container:
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        for frame in container.decode(stream):
            for f in resampler.resample(frame):
                out.append(f.to_ndarray().reshape(-1))
        for f in resampler.resample(None):
            out.append(f.to_ndarray().reshape(-1))
    return np.concatenate(out).astype(np.float32) / 32768.0 if out else np.zeros(0, dtype=np.float32)


@dataclass
class Transcript:
    text: str
    language: str
    seconds: float
    device: str


class WhisperSTT:
    def __init__(self, model: str = "small", device: str = "auto", compute_type: str | None = None,
                 language: str | None = None, prompt: str = DEFAULT_PROMPT):
        self.model_name = model
        self.language = language
        self.prompt = prompt
        self.device = "cpu"
        self._model = None
        self._want_device = device
        self._compute = compute_type

    def load(self) -> "WhisperSTT":
        _add_cuda_dlls()
        from faster_whisper import WhisperModel

        attempts = []
        if self._want_device in ("auto", "cuda"):
            attempts.append(("cuda", self._compute or "float16"))
        if self._want_device in ("auto", "cpu"):
            attempts.append(("cpu", self._compute or "int8"))
        last: Exception | None = None
        for dev, comp in attempts:
            try:
                m = WhisperModel(self.model_name, device=dev, compute_type=comp,
                                 cpu_threads=8 if dev == "cpu" else 0)
                # a dummy run surfaces missing CUDA DLLs, which only fail at first use
                list(m.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32), language="en", beam_size=1)[0])
                self._model, self.device = m, dev
                return self
            except Exception as exc:  # noqa: BLE001
                last = exc
                print(f"[stt] {dev} unavailable ({str(exc)[:120]}); trying next", file=sys.stderr)
        raise RuntimeError(f"cannot load Whisper model {self.model_name!r}: {last}")

    def transcribe(self, audio: np.ndarray) -> Transcript:
        if self._model is None:
            self.load()
        if audio.dtype != np.float32:
            audio = audio.astype(np.float32)
        t0 = time.time()
        segs, info = self._model.transcribe(
            audio, language=self.language, beam_size=1, vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 300}, initial_prompt=self.prompt,
            condition_on_previous_text=False, temperature=0.0,
        )
        text = " ".join(s.text.strip() for s in segs).strip()
        return Transcript(text, info.language, time.time() - t0, self.device)

    def transcribe_file_segments(self, path: str) -> list[dict]:
        """For audio files (songs): timestamped segments -> usable as timecode markers."""
        if self._model is None:
            self.load()
        segs, _ = self._model.transcribe(load_audio(path), language=self.language, vad_filter=True, beam_size=1)
        return [{"time": s.start, "name": s.text.strip()[:60], "long": s.text.strip()} for s in segs if s.text.strip()]
