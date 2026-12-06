"""Where Cortex's voice comes out on a PC. The box speaks in the model's own voice through its codec; a PC has no
NPU, so the simulation has three stand-ins:

  NullSpeaker      nothing is played (tests, headless servers). Answers are text only.
  SapiSpeaker      Windows' own voices (System.Speech through PowerShell). Not the model's voice.
  CommandSpeaker   any command that reads the sentence on stdin (macOS `say`, Linux `espeak-ng --stdin`).

A speaker plays sentences in order on its own thread. on_start fires when the first sentence of an answer begins,
on_idle when the queue has drained after the last one. cancel() cuts the sentence playing and drops the queue."""
from __future__ import annotations

import queue
import subprocess
import sys
import threading
import time
from typing import Callable, Optional


class Speaker:
    """Base: queue + thread. One answer = begin(), speak() per sentence, end(). on_start fires when the first
    sentence starts playing, on_idle(sound_ms, cut) once after end() when everything queued has played (or was cut),
    also when nothing was spoken (as the engine sends sound_end for every answer)."""

    def __init__(self) -> None:
        self.on_start: Optional[Callable[[], None]] = None
        self.on_idle: Optional[Callable[[float, bool], None]] = None
        self._q: "queue.Queue[Optional[str]]" = queue.Queue()
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._hold = False      # begin() .. end(): the answer is still being made
        self._open = False      # an answer is in flight (idle not yet reported)
        self._started = False
        self._cut = False
        self._t0 = 0.0
        self._pending = 0
        self._thread = threading.Thread(target=self._loop, name="speaker", daemon=True)
        self._thread.start()

    def begin(self) -> None:
        with self._lock:
            self._hold, self._open, self._started, self._cut = True, True, False, False
            self._t0 = time.monotonic()

    def speak(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        with self._lock:
            if self._cut:
                return
            self._pending += 1
        self._q.put(text)

    def end(self) -> None:
        with self._lock:
            self._hold = False
        self._maybe_idle()

    def cancel(self) -> None:
        with self._lock:
            self._cut = True
            while True:  # drop what has not started
                try:
                    self._q.get_nowait()
                    self._pending -= 1
                except queue.Empty:
                    break
            p = self._proc
        if p is not None and p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass
        self._maybe_idle()

    def talking(self) -> bool:
        with self._lock:
            return self._open and self._started

    def idle(self) -> bool:
        with self._lock:
            return not self._open

    def wait_idle(self, timeout: float = 120.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.idle():
                return True
            time.sleep(0.02)
        return False

    def close(self) -> None:
        self.cancel()
        self._q.put(None)

    def _maybe_idle(self) -> None:
        with self._lock:
            if not self._open or self._hold or self._pending > 0:
                return
            self._open = False
            ms, cut = (time.monotonic() - self._t0) * 1000 if self._started else 0.0, self._cut
        if self.on_idle:
            self.on_idle(ms, cut)

    def _loop(self) -> None:
        while True:
            text = self._q.get()
            if text is None:
                return
            with self._lock:
                first = not self._started and not self._cut
                if first:
                    self._started, self._t0 = True, time.monotonic()
            if first and self.on_start:
                self.on_start()
            try:
                self._play(text)
            except Exception:  # noqa: BLE001 - a broken voice must not stop the box
                pass
            with self._lock:
                self._pending -= 1
            self._maybe_idle()

    def _run(self, cmd: list[str], stdin: bytes) -> None:
        with self._lock:
            if self._cut:
                return
            self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL)
            p = self._proc
        try:
            p.communicate(stdin, timeout=120)
        except (subprocess.TimeoutExpired, OSError):
            p.kill()
        finally:
            with self._lock:
                self._proc = None

    def _play(self, text: str) -> None:
        # No voice: take about as long as speaking would, so sound events, the mic mute and cutting all behave.
        end = time.monotonic() + 0.06 * len(text)
        while time.monotonic() < end and not self._cut:
            time.sleep(0.02)


class NullSpeaker(Speaker):
    pass


_SAPI = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
         "$s.Rate = {rate}; $s.Speak([Console]::In.ReadToEnd())")


class SapiSpeaker(Speaker):
    def __init__(self, rate: int = 1) -> None:
        self.rate = rate
        super().__init__()

    def _play(self, text: str) -> None:
        self._run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SAPI.format(rate=self.rate)],
                  text.encode("utf-8"))


class CommandSpeaker(Speaker):
    def __init__(self, cmd: list[str]) -> None:
        self.cmd = cmd
        super().__init__()

    def _play(self, text: str) -> None:
        self._run(self.cmd, text.encode("utf-8"))


def make(kind: str) -> Speaker:
    """kind: "auto" (SAPI on Windows, else none), "none", "sapi", or "cmd:<command line>"."""
    if kind == "auto":
        kind = "sapi" if sys.platform == "win32" else "none"
    if kind == "none":
        return NullSpeaker()
    if kind == "sapi":
        return SapiSpeaker()
    if kind.startswith("cmd:"):
        import shlex
        return CommandSpeaker(shlex.split(kind[4:]))
    raise ValueError(f"unknown speaker {kind!r} (auto, none, sapi, cmd:...)")
