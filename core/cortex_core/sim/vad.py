"""Energy VAD: the PC stand-in for the engine's Silero VAD (src/vad.cpp). Not as good (a loud fan or a TV counts as
speech), but it needs no weights. Feed it 16 kHz mono float chunks of any size; it returns events.

    vad = EnergyVad()
    for ev in vad.feed(chunk): ...   # ("start", at_ms) | ("end", at_ms, speech_ms) | ("drop", at_ms) too short

Threshold = max(on_dbfs, noise floor + margin_db). The floor follows quiet stretches slowly, so a room that gets
louder does not stay "speech" forever."""
from __future__ import annotations

import math
from typing import Iterator

import numpy as np

FRAME = 320  # 20 ms at 16 kHz


class EnergyVad:
    def __init__(self, on_dbfs: float = -36.0, margin_db: float = 12.0, onset_ms: int = 160, hangover_ms: int = 500,
                 min_speech_ms: int = 450, max_speech_s: float = 30.0):
        self.on_dbfs, self.margin_db = on_dbfs, margin_db
        self.onset = max(1, onset_ms // 20)
        self.hang = max(1, hangover_ms // 20)
        self.min_frames = max(1, min_speech_ms // 20)
        self.max_frames = int(max_speech_s * 50)
        self.floor = -70.0
        self.reset()

    def reset(self) -> None:
        self._buf = np.zeros(0, dtype=np.float32)
        self._n = 0            # frames seen since reset
        self._loud = 0         # consecutive loud frames while idle
        self._quiet = 0        # consecutive quiet frames while speaking
        self._speaking = False
        self._start_n = 0
        self._speech_frames = 0

    @property
    def speaking(self) -> bool:
        return self._speaking

    @property
    def speech_ms(self) -> int:
        """How long the current speech has run (0 when not speaking)."""
        return (self._speech_frames - self._quiet) * 20 if self._speaking else 0

    def threshold(self) -> float:
        return max(self.on_dbfs, self.floor + self.margin_db)

    @staticmethod
    def level(frame) -> float:
        rms = math.sqrt(float(np.mean(np.square(frame, dtype=np.float64)))) if len(frame) else 0.0
        return 20 * math.log10(rms) if rms > 1e-9 else -96.0

    def feed(self, pcm) -> Iterator[tuple]:
        self._buf = np.concatenate([self._buf, np.asarray(pcm, dtype=np.float32)])
        while len(self._buf) >= FRAME:
            f, self._buf = self._buf[:FRAME], self._buf[FRAME:]
            self._n += 1
            at_ms = self._n * 20
            db = self.level(f)
            loud = db > self.threshold()
            if not self._speaking:
                if not loud:  # the floor tracks quiet frames: down fast, up slowly
                    self.floor += (db - self.floor) * (0.2 if db < self.floor else 0.01)
                self._loud = self._loud + 1 if loud else 0
                if self._loud >= self.onset:
                    self._speaking, self._quiet = True, 0
                    self._start_n = self._n - self._loud + 1
                    self._speech_frames = self._loud
                    yield ("start", self._start_n * 20)
            else:
                self._speech_frames += 1
                self._quiet = 0 if loud else self._quiet + 1
                too_long = self._speech_frames >= self.max_frames
                if self._quiet >= self.hang or too_long:
                    spoken = self._speech_frames - self._quiet
                    self._speaking, self._loud = False, 0
                    if spoken < self.min_frames:
                        yield ("drop", at_ms)
                    else:
                        yield ("end", at_ms, spoken * 20)
