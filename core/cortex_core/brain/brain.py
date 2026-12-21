"""The Brain: the engine (LFM3-Omni), the nav service and the modes, joined by the tool dispatcher.

    brain = Brain(engine, nav)          # engine: cortex_core.engine.native.Engine (or a fake with the same methods)
    brain.ask("when is bus 858 coming") # typed question: drives the answer through any tool calls; returns a Turn
    brain.voice_event(ev)               # every event from engine.next_voice(): spoken questions are driven the same way
    brain.on_fix(lat, lon, acc_m, t)    # GPS: follower cues are spoken, modes follow the trip, the state line updates
    brain.vision_s                      # camera cadence for the current mode (None: only when the user talks)
    brain.on_view(ev)                   # every view event: memory may scan it while idle (returns the scan thread)

on_event(kind, data): "token"/"done" (the LM's text after a tool result, and typed answers), "tool_call", "tool_run",
"mode", "state", "nav", "said", "camera", "memory", "error". Voice events the host fed in through voice_event are not echoed.

Dispatch (spec 6.2): parse -> validate -> mode check -> run. Tools taking longer than CHECKING_S get "Checking."
spoken first. spoken_by "template" results are spoken as a fixed sentence (ce_tool_result with say); "lm" results go
back to the LM, which answers or calls again (chains up to MAX_CHAIN calls). A malformed call gets one error result
so the LM can try again; a second one ends the turn with "Sorry, I couldn't do that."
Cues (nav events) wait for the running turn to end, except urgent ones (get off now, off route), which cut it.
Memory scans (cortex_core.memory) run only while idle, hold the turn lock, and are cut (engine.cancel) the moment the
user types or starts talking; a cut scan stores nothing. Cues wait for a scan like for a turn.
Gemini takeover (brain.takeover): the LM's silent read_text_or_identify call sends the fresh frame (camera on only) and the
question to Gemini through the gateway; sentences Gemini has finished are spoken as they stream in, the rest is the
template. Offline: "I'm not sure".
"""
from __future__ import annotations

import json
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Iterable

from cortex_core.brain import guards as G
from cortex_core.brain import find as F
from cortex_core.brain import guide as GD
from cortex_core.brain import prompt
from cortex_core.brain import tools as T
from cortex_core.brain.modes import ModeMachine
from cortex_core.memory.memory import engine_looker

CHECKING_S = 0.7
MAX_CHAIN = 4
SORRY = "Sorry, I couldn't do that."
URGENT = {"alight_now", "off_route"}
BRAIN_TOOLS = {"set_mode", "camera", "search_memory", "read_text_or_identify", "guide_to"}
TALK_STALE_S = 30.0  # a speech_start whose answer never came stops counting as "talking" after this


@dataclass
class ToolRun:
    name: str
    args: dict
    result: dict
    say: str | None
    ms: float
    checking: bool = False
    error: str | None = None


@dataclass
class Turn:
    text: str = ""
    calls: list[ToolRun] = field(default_factory=list)
    done: dict = field(default_factory=dict)
    voice: bool = False
    said: str | None = None  # a template sentence that ended the turn


class Brain:
    def __init__(self, engine, nav=None, registry: T.Registry | None = None,
                 on_event: Callable[[str, dict], None] | None = None, checking_s: float = CHECKING_S,
                 memory=None, takeover=None, looker=None, clock: Callable[[], float] = time.monotonic,
                 finder=None, arbiter=None, camera=None, depth=None):
        self.eng = engine
        # the engine's silent look (guided search); None: this engine cannot look silently, so guide_to says so
        self.looker = looker if looker is not None else engine_looker(engine)
        # finder(find.Query) -> [find.Candidate] | None: detector + judge on the newest frame; replaces the look.
        # arbiter(Candidate) -> bool | None: asked when they disagree. camera, depth: distance (brain.distance)
        self.finder, self.arbiter, self.camera, self.depth = finder, arbiter, camera, depth
        self.guide: GD.Guide | None = None
        self._clock = clock
        self.takeover = takeover  # brain.takeover.Takeover (None: no gateway, read_text_or_identify says "not sure")
        self.nav = nav
        self.memory = memory
        self._scanning = threading.Event()
        self._talking_since: float | None = None
        self.reg = registry or T.load()
        self.on_event = on_event or (lambda kind, data: None)
        self.checking_s = checking_s
        self.modes = ModeMachine(self._mode_changed)
        self.camera_on = True
        self.camera_since = 0.0  # monotonic time the camera was last turned on (0: on from the start)
        self.turn_lock = threading.RLock()
        self.cues: deque[str] = deque()
        self._state = None
        self._voice_call: str | None = None
        self._voice_turn: Turn | None = None
        self.last_turn: Turn | None = None
        self._update_state()

    # ------------------------------------------------------------------ modes and state
    @property
    def mode(self) -> str:
        return self.modes.mode

    def _mode_changed(self, old: str, new: str) -> None:
        self.on_event("mode", {"from": old, "to": new})
        self._update_state()

    def _update_state(self) -> None:
        nav = self.nav.state_line() if self.nav is not None else ""
        if self.guide is not None:
            nav = "; ".join(x for x in (nav, f"guiding={self.guide.target}", self.guide.in_view()) if x)
        line = prompt.state_line(self.mode, nav, self.camera_on)
        if line != self._state:
            self._state = line
            self.eng.set_state(line)
            self.on_event("state", {"line": line})

    def _follow_trip(self) -> None:
        """The mode the trip says (walking, at the stop, on board), or IDLE when it ended."""
        if self.nav is None or self.guide is not None:  # a guided search owns the mode until it ends
            return
        hint = self.nav.mode_hint()
        if hint is None:
            if self.mode in ("OUTDOOR_NAV", "BUS_WATCH", "TRANSIT"):
                self.modes.force("IDLE")
        elif not (self.mode == "INDOOR_NAV" and hint == "OUTDOOR_NAV"):  # inside a station: the user said so
            self.modes.force(hint)

    # ------------------------------------------------------------------ asking
    def _take_turn(self) -> None:
        """The turn lock; a memory scan holding it is cut so the user never waits for it."""
        while not self.turn_lock.acquire(timeout=0.02):
            if self._scanning.is_set():
                self.eng.cancel()

    def ask(self, text: str, max_tokens: int = 0) -> Turn:
        self._take_turn()
        try:
            t = Turn()
            self._drive(self.eng.ask(text, max_tokens), t)
            self._check_words(t)
            self.last_turn = t
        finally:
            self.turn_lock.release()
        self._flush_cues()
        return t

    def voice_event(self, ev: dict) -> Turn | None:
        """Feed every event from engine.next_voice(). Returns the Turn when a spoken question has been answered."""
        typ = ev.get("type")
        if typ == "speech_start":
            self._talking_since = time.monotonic()
            if self._scanning.is_set():  # the engine cuts a peek on speech start itself; this is the belt to it
                self.eng.cancel()
            return None
        if typ == "tool_call" and ev.get("voice"):
            self._voice_call = ev["text"]
            self.on_event("tool_call", {"text": ev["text"], "voice": True})
            return None
        if typ == "token" and ev.get("voice"):
            if self._voice_turn is None:
                self._voice_turn = Turn(voice=True)
            self._voice_turn.text += ev["text"]  # the host already has this event (it fed it in): no on_event
            return None
        if typ == "done" and ev.get("voice"):
            t = self._voice_turn or Turn(voice=True)
            self._voice_turn = None
            t.done = ev
            self._talking_since = None
            call, self._voice_call = self._voice_call, None
            self._take_turn()
            try:
                if call is not None:
                    malformed = [0]
                    nxt = self._handle_call(call, t, malformed)
                    self._drive(nxt, t, depth=1, malformed=malformed)
                self._check_words(t)
            finally:
                self.turn_lock.release()
            self.last_turn = t
            self._flush_cues()
            return t
        return None

    def _drive(self, it: Iterable[dict], t: Turn, depth: int = 0, malformed: list[int] | None = None) -> None:
        malformed = malformed if malformed is not None else [0]
        while True:
            call = None
            for ev in it:
                typ = ev.get("type")
                if typ == "token":
                    t.text += ev["text"]
                    self.on_event("token", ev)
                elif typ == "tool_call":
                    call = ev["text"]
                    self.on_event("tool_call", {"text": call})
                elif typ == "done":
                    t.done = ev
                    if not ev.get("tool"):
                        self.on_event("done", ev)
                elif typ == "error":
                    t.done = {"error": ev.get("what")}
                    self.on_event("error", ev)
            if call is None:
                return
            depth += 1
            if depth > MAX_CHAIN:
                t.said = SORRY
                it = self.eng.tool_result(json.dumps({"error": "too many tool calls"}), SORRY)
                continue
            it = self._handle_call(call, t, malformed)

    # ------------------------------------------------------------------ dispatch
    def _handle_call(self, text: str, t: Turn, malformed: list[int]) -> Iterable[dict]:
        """Runs one call; returns the engine's tool_result iterator (the LM's next step)."""
        calls = T.parse_calls(text)
        err = None
        call = None
        if not calls:
            err = "could not read the tool call"
        else:
            try:
                call = self.reg.validate(calls[0])
            except T.ToolError as e:
                err = str(e)
        if err is not None:
            malformed[0] += 1
            run = ToolRun(calls[0].name if calls else "?", calls[0].args if calls else {}, {"error": err}, None, 0.0,
                          error=err)
            t.calls.append(run)
            self.on_event("tool_run", run.__dict__)
            if malformed[0] >= 2:
                t.said = SORRY
                return self.eng.tool_result(json.dumps({"error": err}), SORRY)
            return self.eng.tool_result(json.dumps({"error": err + "; call the tool again correctly"}), None)
        tool = self.reg.get(call.name)
        if not tool.allowed_in(self.mode):
            res, say = {"error": f"{call.name} is not available in {self.mode} mode"}, None
            run = ToolRun(call.name, call.args, res, None, 0.0, error=res["error"])
            t.calls.append(run)
            self.on_event("tool_run", run.__dict__)
            return self.eng.tool_result(json.dumps(res), None)
        noop = G.redundant(call, self.mode, self.nav is not None and self.nav.navigating, self.camera_on)
        during = self._during_search(call)
        if during is not None:
            noop, run = None, ToolRun(call.name, call.args, during[0], during[1], 0.0)
        else:
            run = ToolRun(call.name, call.args, noop, _noop_say(call.name, noop), 0.0) if noop else self._run_tool(call)
        t.calls.append(run)
        self.on_event("tool_run", run.__dict__)
        self._follow_trip()
        self._update_state()
        started = isinstance(run.result, dict) and "guiding" in run.result
        say = run.say if (during is not None or started or tool.spoken_by == "template") and run.say else None
        if isinstance(run.result, dict) and run.result.get("noop") and not t.text.strip() and \
                sum(isinstance(c.result, dict) and bool(c.result.get("noop")) for c in t.calls) == 1:
            say = None  # a bare no-op call: let the LM answer. Already answered, or a repeat: the template (no loop)
        if say is not None:
            t.said = say
        return self.eng.tool_result(json.dumps(run.result, ensure_ascii=False, separators=(",", ":")), say)

    def _during_search(self, call: T.Call) -> tuple[dict, str] | None:
        """A spoken follow-up in the middle of a search ("is it on my left?", "am I there?") comes back from the 2B
        model as the same search again, or as GPS navigation or indoor mode. All of those mean: say where it is."""
        g = self.guide
        if g is None:
            return None
        n = call.name
        same = n == "guide_to" and F.parse_query(_target(str(call.args.get("target", "")))).words.lower() == g.target
        indoor = n == "set_mode" and str(call.args.get("mode", "")).strip().upper() != "IDLE"
        no_trip = self.nav is None or not self.nav.navigating
        if not (same or indoor or (n in ("start_navigation", "search_places") and no_trip)):
            return None
        return {"guiding": g.target, "status": g.status()}, g.status()

    def _check_words(self, t: Turn) -> None:
        """Safety nets on what the LM said (brain.guards), run with the turn lock held after the turn ends. Only a
        turn the LM answered in words with no tool run is checked: a call's result is real."""
        if t.calls or not t.text.strip() or t.done.get("cancelled") or t.done.get("error"):
            return
        if not self.camera_on and G.claims_sight(t.text):
            t.said = G.CAMERA_OFF_FIX
            self.on_event("guard", {"kind": "sight", "text": t.text})
            self._say(G.CAMERA_OFF_FIX)
            return
        claimed, call = G.claimed_action(t.text)
        if not claimed:
            return
        if call is not None and call.name == "camera":
            if bool(call.args["on"]) == self.camera_on:
                return  # true already: nothing claimed that isn't so
            self.on_event("guard", {"kind": "claim_done", "text": t.text, "tool": call.name, "args": call.args})
            res, _ = self._exec(call)
            t.calls.append(ToolRun(call.name, call.args, res, None, 0.0))
            return  # the LM already said it; now it is true
        self.on_event("guard", {"kind": "claim_undone", "text": t.text})
        t.said = G.NOT_DONE
        self._say(G.NOT_DONE)

    def _run_tool(self, call: T.Call) -> ToolRun:
        box: dict = {}
        early: queue.Queue = queue.Queue()  # sentences the tool has ready before it ends (a streamed answer)

        def work():
            try:
                box["r"] = self._exec(call, early.put)
            except Exception as e:  # noqa: BLE001 - a broken tool must not kill the turn
                box["r"] = ({"error": f"{call.name} failed: {e}"}, None)

        t0 = time.monotonic()
        th = threading.Thread(target=work, name=f"tool-{call.name}", daemon=True)
        th.start()
        th.join(self.checking_s)
        checking = th.is_alive()
        if checking:
            for _ in self.eng.say("Checking."):
                pass
        while th.is_alive() or not early.empty():  # the engine is spoken to from this thread only
            try:
                text = early.get(timeout=0.05)
            except queue.Empty:
                continue
            self._say(text)
        res, say = box["r"]
        return ToolRun(call.name, call.args, res, say, (time.monotonic() - t0) * 1000, checking,
                       res.get("error") if isinstance(res, dict) else None)

    def _exec(self, call: T.Call, early: Callable[[str], None] | None = None) -> tuple[dict, str | None]:
        if call.name == "set_mode":
            if str(call.args["mode"]).strip().upper() == "IDLE" == self.modes.mode:
                # small LMs call this on "hi": nothing to change, so the LM answers the user itself
                return {"mode": "IDLE", "changed": False, "noop": True, "note": "already idle; answer the user"}, "Okay."
            nav_on = self.nav is not None and self.nav.navigating
            ch = self.modes.request(call.args["mode"], nav_on, self.nav.mode_hint() if nav_on else None)
            r = {"mode": ch.mode, "changed": ch.ok}
            if not ch.ok:
                r["error"] = ch.reason
            return r, ch.say
        if call.name == "search_memory":
            item = str(call.args["item"])
            res, say = self.memory.search(item) if self.memory is not None else ({"error": "memory is not running"}, None)
            if "error" in res and (self.looker is not None or self.finder is not None) and self.camera_on:
                return self.start_guide(item)  # not a saved item ("my bed"): look for it with the camera
            return res, say
        if call.name == "read_text_or_identify":
            from cortex_core.brain.takeover import Takeover
            return (self.takeover or Takeover(None)).run(str(call.args["question"]), self.camera_on, self.camera_since,
                                                         say=early)
        if call.name == "guide_to":
            return self.start_guide(str(call.args["target"]))
        if call.name == "stop_navigation" and self.guide is not None:
            self._end_guide("stopped")
            return {"guiding": False}, "Okay, I've stopped guiding."
        if call.name == "camera":
            if bool(call.args["on"]) and not self.camera_on:
                self.camera_since = time.monotonic()
            self.camera_on = bool(call.args["on"])
            if not self.camera_on and self.guide is not None:
                self._end_guide("camera off")
            self.on_event("camera", {"on": self.camera_on})
            self._update_state()
            return {"camera": self.camera_on}, "Camera on." if self.camera_on else "Camera off."
        if self.nav is None:
            return {"error": "navigation is not running"}, "Navigation isn't available right now."
        r = self.nav.call(call.name, call.args)
        return r.data, r.say

    # ------------------------------------------------------------------ GPS and cues
    def on_fix(self, lat: float, lon: float, acc_m: float = 5.0, t: float | None = None,
               speed: float | None = None) -> list:
        if self.nav is None:
            return []
        evs = self.nav.on_fix(lat, lon, acc_m, t, speed)
        self._follow_trip()
        self._update_state()
        for e in evs:
            self.on_event("nav", {"type": e.type, "text": e.text})
            self.cue(e.text, urgent=e.type in URGENT)
        return evs

    def cue(self, text: str, urgent: bool = False) -> None:
        """Speak a nav cue now if nothing is being said, else after the running turn (urgent: cut it)."""
        if urgent and not self.turn_lock.acquire(blocking=False):
            self.eng.cancel()
            self.cues.appendleft(text)
            return
        if not urgent and not self.turn_lock.acquire(blocking=False):
            self.cues.append(text)
            return
        try:
            self._say(text)
        finally:
            self.turn_lock.release()
        self._flush_cues()

    def _flush_cues(self) -> None:
        while self.cues and self.turn_lock.acquire(blocking=False):
            try:
                text = self.cues.popleft()
                self._say(text)
            finally:
                self.turn_lock.release()

    def _say(self, text: str) -> None:
        for ev in self.eng.say(text):
            if ev.get("type") == "error":
                self.on_event("error", ev)
        self.on_event("said", {"text": text})

    # ------------------------------------------------------------------ vision
    @property
    def vision_s(self) -> float | None:
        """Seconds between camera views in this mode; None: only when the user talks (or the camera is off: never)."""
        return self.modes.vision_s if self.camera_on else None

    # ------------------------------------------------------------------ guided search
    def start_guide(self, target: str) -> tuple[dict, str | None]:
        """guide_to: look for `target` through the camera, one constrained question per view (brain.guide)."""
        target = _target(target)
        if not target:
            return {"error": "no target"}, "What should I look for?"
        if not self.camera_on:
            return {"error": "camera is off"}, "My camera is off. Say camera on, then ask me again."
        if self.looker is None and self.finder is None:
            return {"error": "cannot look"}, "Sorry, I can't look for things right now."
        query = F.parse_query(target)
        self.guide = GD.Guide(query.words, clock=self._clock, camera=self.camera, depth=self.depth, hold=self._user_active)
        self._query = query
        self.modes.force("INDOOR_NAV")
        self._update_state()
        self.on_event("guide", {"state": "SEARCH", "target": self.guide.target})
        return {"guiding": self.guide.target}, self.guide.start()

    def _end_guide(self, why: str) -> None:
        g, self.guide = self.guide, None
        if g is None:
            return
        self.on_event("guide", {"state": "ENDED", "target": g.target, "why": why})
        self.modes.force((self.nav.mode_hint() if self.nav is not None else None) or "IDLE")
        self._follow_trip()
        self._update_state()

    def _user_active(self) -> bool:
        """The user is mid-sentence (or just was): an engine that can tell says so; one that cannot never holds a cue."""
        f = getattr(self.eng, "user_active", None)
        try:
            return bool(f()) if f is not None else False
        except Exception:  # noqa: BLE001
            return False

    def _guide_look(self) -> None:
        """One look for the guide target on the newest view. Holds the turn lock like a memory scan, and is cut the
        same way (engine.cancel when the user speaks); a cut or unreadable look changes nothing."""
        seen = None
        g = self.guide
        try:
            if g is not None and self.turn_lock.acquire(blocking=False):
                try:
                    if self.finder is not None:
                        t = self._clock()  # the frame's time, not the time the models finished with it
                        found = self.finder(self._query)
                        if found is not None:
                            seen = (F.verify(found, self.arbiter), t)
                    else:
                        seen = self.looker(GD.look_prompt(g.target), 24)
                except Exception as e:  # noqa: BLE001 - a broken look must not take the brain down
                    self.on_event("error", {"type": "error", "what": f"guide: {e}"})
                finally:
                    self.turn_lock.release()
        finally:
            self._scanning.clear()
        if g is None or seen is None or self.guide is not g:
            return
        before = g.state
        say = g.feed_boxes(*seen) if self.finder is not None else g.feed(GD.parse_reading(seen))
        if g.state != before:
            self.on_event("guide", {"state": g.state, "target": g.target})
        beacon = g.beacon()
        if beacon is not None:
            self.on_event("beacon", beacon)
        if g.done:
            self._end_guide("reached")
        self._update_state()
        if say:
            self.cue(say)

    # ------------------------------------------------------------------ memory
    def _idle(self) -> bool:
        talking = self._talking_since is not None and time.monotonic() - self._talking_since < TALK_STALE_S
        if talking or self.cues or self._voice_turn is not None or self._voice_call is not None:
            return False
        if not self.turn_lock.acquire(blocking=False):
            return False
        self.turn_lock.release()
        return True

    def on_view(self, ev: dict) -> threading.Thread | None:
        """Every view event from the engine. Starts a memory scan on a thread when memory wants one and the brain
        is idle; returns that thread (None: no scan)."""
        if self.guide is not None:  # guided search: the view feeds the guide, and memory waits
            if self._scanning.is_set():
                return None
            self._scanning.set()
            th = threading.Thread(target=self._guide_look, name="guide-look", daemon=True)
            th.start()
            return th
        if self.memory is None or self._scanning.is_set() or not self.memory.wants_scan(ev, self._idle()):
            return None
        self._scanning.set()
        th = threading.Thread(target=self._scan, args=(ev,), name="memory-scan", daemon=True)
        th.start()
        return th

    def _scan(self, ev: dict) -> None:
        try:
            if not self.turn_lock.acquire(blocking=False):
                return
            try:
                seen = self.memory.scan(ev)
            except Exception as e:  # noqa: BLE001 - a broken scan must not take the brain down
                self.on_event("error", {"type": "error", "what": f"memory: {e}"})
                seen = []
            finally:
                self._scanning.clear()
                self.turn_lock.release()
            if seen:
                self.on_event("memory", {"seen": [s.__dict__ for s in seen]})
        finally:
            self._scanning.clear()
        self._flush_cues()


def _target(words: str) -> str:
    """"the door." -> "door": what guide_to looks for."""
    words = words.strip().rstrip(".?!")
    for lead in ("the ", "a ", "an ", "my "):
        if words.lower().startswith(lead):
            words = words[len(lead):]
    return words


def _noop_say(name: str, noop: dict) -> str:
    """The template for a no-op call when the LM already answered (or repeats it): what is true now."""
    if name == "start_navigation":
        return "We're already on the way."
    if name == "camera":
        return "The camera is already on." if noop.get("camera") else "The camera is already off."
    return "Okay."
