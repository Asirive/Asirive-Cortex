"""SimEngine: the PC stand-in for cortex_core.engine.native.Engine (libcortex_engine.so on the box).

Same methods, same events, so Brain, LiveSession, Memory and the TUIs run on it unchanged. Behind it is a llama.cpp
server running the box's own model (LFM3-Omni-2B). What differs from the box:

  * no NPU: the view is JPEG-encoded and sent with the question; nothing is read in the background, so the first
    answer after a new view is slower. Latency numbers from the sim mean nothing about the box.
  * the VAD is an energy VAD (sim/vad.py), the voice a Speaker (sim/speaker.py), not the model's own voice.
  * the conversation is text: earlier turns are sent as text, only the newest turn carries the view.
  * tool decision: the engine's rule (first token <tool_call>, tool_bias) on the server's first token.

The prompt layout is the engine's (lm.cpp): system + tools in the system turn, `[state]` line before each question,
`<think></think>` opens every answer, a tool result is a `tool` turn. llama-server adds <|startoftext|> itself.
"""
from __future__ import annotations

import base64
import collections
import io
import json
import queue
import re
import threading
import time
import urllib.error
import urllib.request
import wave
from typing import Callable, Iterator, Optional

import numpy as np

from cortex_core.engine.native import pcm16k_float, route_event
from cortex_core.sim.speaker import NullSpeaker, Speaker
from cortex_core.sim.vad import EnergyVad

MARKER = "<__media__>"  # the default; llama-server picks a random one and reports it in /props
TURN_END = "<|im_end|>\n"
OPEN = "<|im_end|>\n<|im_start|>assistant\n<think></think>"
BAN_SPEECH = ["<|audio_start|>", "<|mixed_start|>"]  # the engine's text sampler bans these (lm.cpp)
TOOL = "<tool_call>"
SPECIAL = re.compile(r"<\|[^>]*\|>|<think>|</think>")
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
HISTORY_CHARS = 3000


def wav_bytes(pcm16: np.ndarray, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.asarray(pcm16, dtype=np.int16).tobytes())
    return buf.getvalue()


def tool_gap(top: list[dict]) -> float:
    """lm.cpp decide_tool from the first token's log-probs: <tool_call> minus the best other token."""
    others = [t["logprob"] for t in top if t.get("token") != TOOL]
    tc = [t["logprob"] for t in top if t.get("token") == TOOL]
    best = max(others) if others else 0.0
    return (tc[0] - best) if tc else (min([t["logprob"] for t in top] or [0.0]) - best)


class Cancelled(Exception):
    pass


class SimEngine:
    can_peek = True

    def __init__(self, config: dict, url: str, speaker: Optional[Speaker] = None, vad: Optional[EnergyVad] = None,
                 timeout: float = 180.0):
        self.cfg = dict(config)
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.speaker = speaker or NullSpeaker()
        self.vad = vad or EnergyVad(hangover_ms=int(self.cfg.get("vad_hangover_ms", 500)))
        self.speak_on = bool(self.cfg.get("speak", True))
        self.max_tokens = int(self.cfg.get("max_tokens", 256))
        self.tool_bias = float(self.cfg.get("tool_bias", 0.0))
        self.skip_cos = float(self.cfg.get("skip_cos", 0.98))
        self.image_w, self.image_h = (int(x) for x in self.cfg.get("image_size", (480, 270)))
        self.barge_in_ms = int(self.cfg.get("barge_in_ms", 400))
        self.mute_tail_s = float(self.cfg.get("mute_tail_ms", 700)) / 1000
        self._views: queue.Queue = queue.Queue()
        self._answer: queue.Queue = queue.Queue()
        self._voice: queue.Queue = queue.Queue()
        self._asking = threading.Event()
        self._mu = threading.RLock()
        self._busy: Optional[str] = None       # "ask" | "voice" | "tool" | "say" | "peek" while a worker runs
        self._worker: Optional[threading.Thread] = None
        self._cancel = threading.Event()
        self._err = ""
        self._state = ""
        self._hist: list[str] = []             # finished turns as text (no views)
        self._tool_wait: Optional[dict] = None  # {"prefix": prompt up to and with the call, "media": [...], "turn": text}
        self._frame: Optional[tuple] = None    # (rgb, frame_id) newest pushed
        self._view: Optional[dict] = None      # {"jpeg", "frame_id", "t", "sig"}
        self._listening = False
        self._utt: list = []
        self._preroll: collections.deque = collections.deque(maxlen=12)
        self._utt_start_t = 0.0
        self._talking = False
        self._mute_until = 0.0
        self._last_user_voice = float("-inf")
        self._barged = False
        self._voice_now = False                # the running/last answer was a spoken question's
        self._t_open = time.monotonic()
        self._closed = False
        self.speaker.on_start = self._sound_start
        self.speaker.on_idle = self._sound_end
        self.marker = MARKER
        self._check_server()

    # ------------------------------------------------------------------ server
    def _check_server(self) -> None:
        try:
            with urllib.request.urlopen(self.url + "/health", timeout=5) as r:
                if r.status != 200:
                    raise RuntimeError(f"llama-server at {self.url} answered {r.status}")
            with urllib.request.urlopen(self.url + "/props", timeout=5) as r:
                props = json.loads(r.read())
            self.marker = props.get("media_marker") or MARKER
            if not props.get("modalities", {}).get("vision"):
                raise RuntimeError("llama-server was started without --mmproj: no vision")
        except (urllib.error.URLError, OSError) as e:
            raise RuntimeError(f"no llama-server at {self.url}: {e}") from e

    def _post_stream(self, body: dict) -> Iterator[dict]:
        req = urllib.request.Request(self.url + "/completion", data=json.dumps(body).encode(),
                                     headers={"content-type": "application/json"})
        resp = urllib.request.urlopen(req, timeout=self.timeout)
        try:
            for raw in resp:
                if self._cancel.is_set():
                    raise Cancelled()
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("data:"):
                    line = line[5:].strip()
                if not line or line == "[DONE]":
                    continue
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
        finally:
            resp.close()  # closing the connection makes llama-server stop generating

    # ------------------------------------------------------------------ events
    def _emit(self, ev: dict) -> None:
        where = route_event(ev, self._asking.is_set())
        {"voice": self._voice, "answer": self._answer, "views": self._views}[where].put(ev)

    def _ms(self) -> int:
        return int((time.monotonic() - self._t_open) * 1000)

    def _sound_start(self) -> None:
        self._talking = True
        ev = {"type": "sound_start", "at_ms": self._ms()}
        if self._voice_now:
            ev["voice"] = True
        self._emit(ev)

    def _sound_end(self, ms: float, cut: bool) -> None:
        self._talking = False
        self._mute_until = time.monotonic() + self.mute_tail_s
        ev = {"type": "sound_end", "at_ms": self._ms(), "sound_ms": int(ms), "gaps": 0, "cut": bool(cut)}
        if self._voice_now:
            ev["voice"] = True
        self._emit(ev)

    # ------------------------------------------------------------------ view
    def push_frame(self, rgb, frame_id: int) -> None:
        a = np.ascontiguousarray(rgb, dtype=np.uint8)
        if a.ndim != 3 or a.shape[2] != 3:
            raise ValueError(f"expected an [h, w, 3] RGB frame, got {a.shape}")
        self._frame = (a.copy(), frame_id)

    @staticmethod
    def _sig(rgb: np.ndarray) -> np.ndarray:
        h, w = rgb.shape[:2]
        sy, sx = max(1, h // 18), max(1, w // 32)
        v = rgb[::sy, ::sx].astype(np.float32).ravel()
        v -= v.mean()
        n = float(np.linalg.norm(v))
        return v / n if n > 1e-6 else v

    def _encode(self, rgb: np.ndarray) -> bytes:
        from cortex_core.engine import capture
        try:
            from PIL import Image
            img = Image.fromarray(rgb, "RGB").resize((self.image_w, self.image_h))
            rgb = np.asarray(img)
        except ImportError:  # no Pillow: nearest-neighbour by index
            ys = np.linspace(0, rgb.shape[0] - 1, self.image_h).astype(int)
            xs = np.linspace(0, rgb.shape[1] - 1, self.image_w).astype(int)
            rgb = rgb[ys][:, xs]
        return capture.jpeg(rgb, 85)

    def refresh(self) -> None:
        """Takes the newest pushed frame as the view, unless the scene is still (cosine >= skip_cos)."""
        f = self._frame
        if f is None:
            self._emit({"type": "error", "what": "no frame"})
            return
        rgb, fid = f
        t0 = time.perf_counter()
        sig = self._sig(rgb)
        old = self._view
        cos = float(np.dot(sig, old["sig"])) if old is not None and old["sig"].shape == sig.shape else 0.0
        if old is not None and cos >= self.skip_cos:
            old["t"] = time.monotonic()  # the scene is the same one: the old view is as fresh as a new one
            self._emit({"type": "view", "frame_id": fid, "skipped": True, "cos": round(cos, 3)})
            return
        jpg = self._encode(rgb)
        self._view = {"jpeg": jpg, "frame_id": fid, "t": time.monotonic(), "sig": sig}
        ms = (time.perf_counter() - t0) * 1000
        self._emit({"type": "view", "frame_id": fid, "skipped": False, "cos": round(cos, 3), "prep_ms": round(ms, 1),
                    "encode_ms": 0.0, "read_ms": 0.0})

    def wait_view(self, timeout: float = 30.0) -> dict:
        return self._views.get(timeout=timeout)

    # ------------------------------------------------------------------ prompt
    def _system(self) -> str:
        sp = self.cfg.get("system_prompt", "") or ""
        tools = self.cfg.get("tools", "") or ""
        if tools:
            sp += ("\n\n" if sp else "") + "<tools>\n" + tools + "\n</tools>"
        return f"<|im_start|>system\n{sp}{TURN_END}" if sp else ""

    def _state_prefix(self) -> str:
        return f"[{self._state}]\n" if self._state else ""

    def _history(self) -> str:
        out, n = [], 0
        for t in reversed(self._hist):
            n += len(t)
            if n > HISTORY_CHARS and out:
                break
            out.append(t)
        return "".join(reversed(out))

    def _turn_prompt(self, question: Optional[str], audio: bool, with_view: bool = True,
                     state: bool = True) -> tuple[str, list[str], str]:
        """(prompt, media, user turn text) for a new question; question None + audio = a spoken one."""
        media: list[str] = []
        user = "<|im_start|>user\n"
        if with_view and self._view is not None:
            user += self.marker + "\n"
            media.append(base64.b64encode(self._view["jpeg"]).decode())
        if state:
            user += self._state_prefix()
        if audio:
            user += self.marker
        else:
            user += question or ""
        return self._system() + self._history() + user + OPEN, media, user

    # ------------------------------------------------------------------ workers
    def _start(self, kind: str, fn: Callable[[], None]) -> int:
        with self._mu:
            if self._busy is not None:
                self._err = "busy"
                return -1
            self._busy = kind
            self._cancel.clear()

            def run() -> None:
                try:
                    fn()
                finally:
                    self._release()

            self._worker = threading.Thread(target=run, name=f"sim-{kind}", daemon=True)
            self._worker.start()
        return 0

    def _release(self) -> None:
        """The worker is done: free the engine. Called before the final `done` goes out, so a caller that asks again the
        moment it sees `done` is not told "busy"; and again when the worker ends (a no-op then, and never clearing a
        newer worker's claim)."""
        with self._mu:
            if self._worker is threading.current_thread():
                self._busy = None

    def _stop_peek(self) -> None:
        """A peek is cut by anything else that runs (the engine's rule)."""
        with self._mu:
            peeking = self._busy == "peek"
        if peeking:
            self._cancel.set()
            w = self._worker
            if w is not None:
                w.join(timeout=5)
        while True:  # the cut peek's own `done` is not the next call's
            try:
                self._answer.get_nowait()
            except queue.Empty:
                break

    def _generate(self, prompt: str, media: list[str], turn: str, *, voice: bool, kind: str, max_tokens: int,
                  t_ref: float, extra: Optional[dict] = None, silent: bool = False, ban_tool: bool = False,
                  forced_tool: bool = False, hist_prefix: Optional[str] = None) -> None:
        """One answer: streams tokens (or one tool call), speaks sentences, ends with done. t_ref: when the clock for
        end_to_first_ms started (question end). Appends the turn to the history when it is a final answer."""
        t0 = time.monotonic()
        extra = extra or {}
        speaking = self.speak_on and not silent and kind != "peek"
        body: dict = {"prompt": ({"prompt_string": prompt, "multimodal_data": media} if media else prompt),
                      "n_predict": max_tokens, "temperature": 0, "stream": True, "cache_prompt": True,
                      "logit_bias": [[t, False] for t in BAN_SPEECH + ([TOOL] if ban_tool else [])]}
        if self.tool_bias:
            body["n_probs"] = 100
        if forced_tool:
            body["prompt"] = ({"prompt_string": prompt + TOOL, "multimodal_data": media} if media else prompt + TOOL)
        done: dict = {"type": "done", "kind": kind, "view_frame_id": self._view["frame_id"] if self._view else -1}
        if self._view is not None:
            done["view_age_ms"] = int((t0 - self._view["t"]) * 1000)
        if voice:
            done["voice"] = True
        text, n_out, first_t, tool, pending, stop = "", 0, None, forced_tool, "", "eos"
        stream = None
        gap = None
        if speaking:
            self.speaker.begin()
        try:
            if forced_tool:
                first_t = time.monotonic()
                text = TOOL
            stream = self._post_stream(body)
            for ch in stream:
                piece = ch.get("content", "") or ""
                if first_t is None and (piece or ch.get("stop")):
                    first_t = time.monotonic()
                    if self.tool_bias and ch.get("completion_probabilities"):
                        gap = tool_gap(ch["completion_probabilities"][0].get("top_logprobs", []))
                        want = gap + self.tool_bias > 0
                        if want != piece.startswith(TOOL) and not forced_tool and kind != "peek":
                            # the engine's call differs from what greedy sampled: redo from the decision
                            raise _Redo(want)
                    tool = piece.startswith(TOOL) and kind != "peek"
                    if tool:
                        piece = piece[len(TOOL):]
                        text = TOOL
                if piece:
                    n_out += 1
                    text += piece
                    if not tool:
                        ev = {"type": "token", "text": piece}
                        if voice:
                            ev["voice"] = True
                        self._emit(ev)
                        if speaking:
                            pending += piece
                            parts = SENTENCE.split(pending)
                            if len(parts) > 1:
                                for p in parts[:-1]:
                                    self.speaker.speak(SPECIAL.sub("", p))
                                pending = parts[-1]
                if ch.get("stop"):
                    if ch.get("stopped_limit") or ch.get("truncated"):
                        stop = "max"
                    break
            if speaking and pending.strip():
                self.speaker.speak(SPECIAL.sub("", pending))
            done.update(ttft_ms=int(((first_t or t0) - t0) * 1000), total_ms=int((time.monotonic() - t0) * 1000),
                        n_out=n_out, stop="tool" if tool else stop, cancelled=False)
            if voice:
                done["end_to_first_ms"] = int(((first_t or t0) - t_ref) * 1000)
                done["wait_ms"] = 0
            done.update(extra)
            if tool:
                done["tool"] = True
                ev = {"type": "tool_call", "text": text}
                if gap is not None:
                    ev["gap"] = round(gap, 2)
                if voice:
                    ev["voice"] = True
                with self._mu:
                    self._tool_wait = {"prompt": prompt, "media": media, "call": text, "turn": turn}
                self._emit(ev)
            elif kind != "peek":
                self._tool_wait = None
                self._hist.append((hist_prefix if hist_prefix is not None else turn + OPEN)
                                  .replace(self.marker + "\n", "").replace(self.marker, "[spoken]") + text + TURN_END)
            if speaking:
                self.speaker.end()
            self._release()
            self._emit(done)
        except Cancelled:
            if stream is not None:
                stream.close()
            if speaking:
                self.speaker.cancel()
                self.speaker.end()
            done.update(cancelled=True, stop="cancel", n_out=n_out, total_ms=int((time.monotonic() - t0) * 1000))
            done.update(extra)
            self._release()
            self._emit(done)
        except _Redo as r:
            if stream is not None:
                stream.close()
            # restart with the engine's decision: forced <tool_call>, or text with <tool_call> banned
            if speaking:
                self.speaker.cancel()
                self.speaker.end()
            self._generate(prompt, media, turn, voice=voice, kind=kind, max_tokens=max_tokens, t_ref=t_ref,
                           extra=extra, silent=silent, ban_tool=not r.tool, forced_tool=r.tool,
                           hist_prefix=hist_prefix)
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            if speaking:
                self.speaker.cancel()
                self.speaker.end()
            self._release()
            self._emit({"type": "error", "what": f"llama-server: {e}"})
            done.update(stop="error", n_out=n_out, cancelled=False)
            self._emit(done)

    def _begin_voice_flag(self, voice: bool) -> None:
        self._voice_now = voice

    # ------------------------------------------------------------------ asking
    def _run(self, start: Callable[[], int], timeout: float) -> Iterator[dict]:
        while True:  # an error left by a refused call is not this call's
            try:
                self._answer.get_nowait()
            except queue.Empty:
                break
        self._asking.set()
        try:
            if start():
                yield {"type": "error", "what": self._err or "busy"}
                return
            while True:
                ev = self._answer.get(timeout=timeout)
                yield ev
                if ev["type"] in ("done", "error"):
                    if ev["type"] == "error":
                        try:
                            self._answer.get(timeout=timeout)
                        except queue.Empty:
                            pass
                    return
        finally:
            self._asking.clear()

    def ask(self, text: str, max_tokens: int = 0, timeout: float = 120.0) -> Iterator[dict]:
        def start() -> int:
            self._stop_peek()
            if self._tool_wait is not None:
                self._tool_wait = None  # an ask abandons a waiting call
            self.speaker.cancel()

            def work() -> None:
                self._voice_now = False
                prompt, media, turn = self._turn_prompt(text, audio=False)
                self._generate(prompt, media, turn, voice=False, kind="ask", max_tokens=max_tokens or self.max_tokens,
                               t_ref=time.monotonic())

            return self._start("ask", work)

        return self._run(start, timeout)

    def peek(self, text: str, max_tokens: int = 60, timeout: float = 120.0) -> Iterator[dict]:
        """A silent question about the current view (memory scans): not spoken, not in the conversation."""
        def start() -> int:
            if self._view is None:
                self._err = "no view"
                return -1

            def work() -> None:
                prompt, media, turn = self._turn_prompt(text, audio=False, state=False)  # as lm.cpp peek
                prompt = self._system() + turn + OPEN  # no history: the scan is about the view alone
                self._generate(prompt, media, turn, voice=False, kind="peek", max_tokens=max_tokens or 60,
                               t_ref=time.monotonic(), ban_tool=True)

            return self._start("peek", work)

        return self._run(start, timeout)

    def tool_result(self, result: str, say: Optional[str] = None, timeout: float = 120.0) -> Iterator[dict]:
        def start() -> int:
            tw = self._tool_wait
            if tw is None:
                self._err = "no tool call is waiting"
                return -1
            self._stop_peek()

            def work() -> None:
                self._voice_now = False
                tool_turn = (TURN_END + "<|im_start|>tool\n<tool_response>\n" + result + "\n</tool_response>" +
                             TURN_END + "<|im_start|>assistant\n<think></think>")
                prompt = tw["prompt"] + tw["call"] + tool_turn
                hist_prefix = tw["turn"] + OPEN + tw["call"] + tool_turn
                if say:
                    self._tool_wait = None
                    self._hist.append(hist_prefix.replace(self.marker + "\n", "").replace(self.marker, "[spoken]") + say +
                                      TURN_END)
                    self._speak_fixed(say, kind="tool_result", ask_t=time.monotonic())
                    return
                self._generate(prompt, tw["media"], tw["turn"], voice=False, kind="tool_result",
                               max_tokens=self.max_tokens, t_ref=time.monotonic(), hist_prefix=hist_prefix)

            return self._start("tool", work)

        return self._run(start, timeout)

    def say(self, text: str, timeout: float = 120.0) -> Iterator[dict]:
        def start() -> int:
            self._stop_peek()

            def work() -> None:
                self._voice_now = False
                self._speak_fixed(text, kind="say", ask_t=time.monotonic())

            return self._start("say", work)

        return self._run(start, timeout)

    def _speak_fixed(self, text: str, kind: str, ask_t: float) -> None:
        t0 = time.monotonic()
        if self.speak_on:
            self.speaker.begin()
            self.speaker.speak(SPECIAL.sub("", text))
            self.speaker.end()
            self.speaker.wait_idle(60)
        self._release()
        self._emit({"type": "done", "kind": kind, "stop": "eos", "n_out": 0, "ttft_ms": 0,
                    "total_ms": int((time.monotonic() - t0) * 1000), "cancelled": False,
                    "view_frame_id": self._view["frame_id"] if self._view else -1})

    def set_state(self, text: str) -> None:
        self._state = text or ""

    def reset_history(self) -> None:
        self._hist.clear()
        self._tool_wait = None

    def cancel(self) -> None:
        self._cancel.set()
        self.speaker.cancel()

    # ------------------------------------------------------------------ hands-free
    def set_listening(self, on: bool) -> None:
        with self._mu:
            self._listening = bool(on)
            self._utt.clear()
            self._preroll.clear()
        self.vad.reset()

    def push_audio(self, pcm) -> None:
        a = pcm16k_float(pcm)
        if not self._listening or not a.size:
            return
        if self._talking or time.monotonic() < self._mute_until:
            self.vad.reset()  # the mic is muted while Cortex talks (and a moment after): its own voice is not heard
            self._utt.clear()
            return
        evs = list(self.vad.feed(a))
        if self.vad.speech_ms > 0:
            self._last_user_voice = time.monotonic()
        for ev in evs:
            if ev[0] == "start":
                self._utt = list(self._preroll)
                self._on_speech_start(ev[1])
        if self._utt:
            self._utt.append(a)
        self._preroll.append(a)
        if self.vad.speech_ms >= self.barge_in_ms and not self._barged:
            self._barged = True  # a blip or a cough must not cut an answer: only speech that goes on does
            with self._mu:
                running = self._busy in ("ask", "voice", "tool", "peek")
            if running:
                self.cancel()
        for ev in evs:
            if ev[0] == "end":
                self._finish_utterance(ev[1], ev[2])
            elif ev[0] == "drop":  # too short to be a question (a click, a cough)
                self._utt = []
                self._emit({"type": "speech_end", "at_ms": ev[1], "speech_ms": 0, "dropped": True})

    def user_active(self, within_s: float = 1.5) -> bool:
        """The user is speaking, or stopped less than within_s ago: Cortex should not start a repeated cue now."""
        return time.monotonic() - self._last_user_voice < within_s

    def _on_speech_start(self, at_ms: int) -> None:
        self._barged = False  # barge-in is decided in push_audio once the speech has lasted barge_in_ms
        self._emit({"type": "speech_start", "at_ms": at_ms})

    def _finish_utterance(self, at_ms: int, speech_ms: int) -> None:
        audio = np.concatenate(self._utt) if self._utt else np.zeros(0, np.float32)
        self._utt = []
        self._emit({"type": "speech_end", "at_ms": at_ms, "speech_ms": speech_ms})
        t_end = time.monotonic()
        w = self._worker
        if w is not None and w.is_alive():
            self._cancel.set()
            w.join(timeout=10)
        pcm = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)

        threading.Thread(target=self._transcribe, args=(pcm, speech_ms), daemon=True, name="sim-transcript").start()

        def work() -> None:
            self._voice_now = True
            self._tool_wait = None
            prompt, media, turn = self._turn_prompt(None, audio=True)
            media.append(base64.b64encode(wav_bytes(pcm)).decode())
            self._generate(prompt, media, turn, voice=True, kind="ask", max_tokens=self.max_tokens, t_ref=t_end,
                           extra={"speech_ms": speech_ms})

        if self._start("voice", work):
            self._emit({"type": "error", "what": "voice: busy", "voice": True})

    def _transcribe(self, pcm, speech_ms: int) -> None:
        """What the model heard, for the screen only: the answer is made from the audio itself, not from this text.
        Runs beside the answer on another llama-server slot (about 0.1 s for a short question)."""
        prompt = ("<|im_start|>system\nTranscribe the speech word for word. Output only the words spoken.<|im_end|>\n"
                  "<|im_start|>user\n" + self.marker + "<|im_end|>\n<|im_start|>assistant\n<think></think>")
        body = {"prompt": {"prompt_string": prompt, "multimodal_data": [base64.b64encode(wav_bytes(pcm)).decode()]},
                "n_predict": 80, "temperature": 0}
        try:
            req = urllib.request.Request(self.url + "/completion", data=json.dumps(body).encode(),
                                         headers={"content-type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                text = str(json.loads(r.read()).get("content", "")).strip()
        except Exception:  # noqa: BLE001 - display only: a failed transcript must never touch the answer
            return
        if text:
            self._emit({"type": "transcript", "text": text, "speech_ms": speech_ms, "voice": True})

    def next_voice(self, timeout: Optional[float] = None) -> dict:
        return self._voice.get(timeout=timeout)

    # ------------------------------------------------------------------ misc
    def status(self) -> dict:
        return {"sim": True, "listening": self._listening, "talking": self._talking, "muted": self._talking,
                "speak": self.speak_on, "awaiting_tool": self._tool_wait is not None, "busy": self._busy or "",
                "has_view": self._view is not None, "n_ctx": self.cfg.get("n_ctx", 8192),
                "max_tokens": self.max_tokens, "backend": self.url}

    def close(self) -> None:
        self._closed = True
        self._cancel.set()
        self.speaker.close()

    def __enter__(self) -> "SimEngine":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class _Redo(Exception):
    def __init__(self, tool: bool):
        self.tool = tool
