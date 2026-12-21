"""SimBox: the whole box on one PC. The real brain, tools, nav, memory, safety service and phone link, in one process,
on a SimEngine and emulated sensors.

What each piece is (the box's service -> here):
  cortex-engine (libcortex_engine.so)   SimEngine over llama-server
  safety (glasses USB)                  the real SafetyService on SimGlasses, in a thread
  link (phone link)                     the real PhoneLink, in a thread; app GPS and button go straight in-process
                                        (no unix socket or FIFO: there are none on Windows)
  brain (headless)                      the real Headless host + LiveSession + Brain
  supervisor, systemd, watchdog         not run: this process is the supervisor

All state lives under `home` (default <sim root>/box): run/ (owner flags), identity/ (phone link), safety.json (the fit),
memory/memory.db, nav/ (saved places, bundles).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from cortex_core.sim import sensors as S
from cortex_core.sim.engine import SimEngine
from cortex_core.sim.speaker import Speaker, make as make_speaker


log = logging.getLogger("cortex.sim")


@dataclass
class BoxConfig:
    home: Path
    server_url: str = "http://127.0.0.1:8080"
    camera: Optional[str] = None           # "dshow:<name>", "file:<path>", or None: no camera
    mic: Optional[str] = None              # likewise
    speaker: str = "auto"                  # auto | none | sapi | cmd:<command line>
    scene: str = "clear"                   # the ToF scenario to start in
    engine_config: Optional[Path] = None   # the box's engine.json: tool_bias, vad_hangover_ms, ... (optional)
    nav_bundles: Optional[Path] = None     # default <home>/nav/bundles; no bundle = no brain, as on the box
    tools: str = ""
    max_tokens: int = 0
    phone_port: int = 8765                 # 0 = no phone link
    beacon_dest: str = "255.255.255.255"
    claim_code: str = ""                   # the code printed for the box: lets the app claim it (needs the gateway)
    safety: bool = True
    gateway: bool = False                  # dial the fleet gateway once the app has paired the box (the board always does)
    ready_say: bool = True
    extra: dict = field(default_factory=dict)

    def path(self, *p: str) -> Path:
        return self.home.joinpath(*p)


class SimControls:
    """FileControls with a power-off that ends the sim instead of calling systemctl."""

    def __init__(self, run_dir: str, on_power_off: Callable[[], None]):
        from cortex_core.link.phone_link import FileControls
        self._f = FileControls(run_dir)
        self._off = on_power_off

    def pause_assistant(self): self._f.pause_assistant()
    def resume_assistant(self): self._f.resume_assistant()
    def set_mic_muted(self, muted: bool): self._f.set_mic_muted(muted)
    def announce_shutdown(self): self._f.announce_shutdown()
    def power_off(self): self._off()


class SimHooks:
    """The phone link's view of the box: real internet check and claim code, test sounds on the PC."""

    def __init__(self, state_dir: str, box: "SimBox"):
        from cortex_core.link.phone_link import RuntimeHooks
        self._rt = RuntimeHooks(state_dir)
        self.box = box

    def internet_ok(self) -> bool: return self._rt.internet_ok()
    def claim_code(self): return self._rt.claim_code()
    def code_tail(self): return self._rt.code_tail()

    def play_test(self, kind: str) -> bool:
        b = self.box
        if kind == "vibrate":
            b.glasses.haptic("test", "both")
        else:
            b.speak("Test sound." if kind == "sound" else "This is Cortex.")
        return True

    def install_update(self, manifest: dict) -> bool:
        return False  # no OTA on a PC


class SimBox:
    def __init__(self, cfg: BoxConfig, engine=None, speaker: Optional[Speaker] = None):
        self.cfg = cfg
        self._t0 = time.monotonic()
        self.engine = engine
        self.speaker = speaker
        self.power = S.SimPower()
        self.glasses: S.SimGlasses
        self.session = None
        self.host = None
        self.brain = None
        self.phone = None
        self.phone_port = 0
        self.cam = self.mic = None
        self.stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._phone_stop: Optional[asyncio.Event] = None
        self._phone_ready = threading.Event()
        self._fix_log: list[dict] = []
        self.problems: list[str] = []
        self.started = False
        self.ready = threading.Event()  # set once the host has said "Cortex ready." and is running

    # ------------------------------------------------------------------ paths
    @property
    def run_dir(self) -> str: return str(self.cfg.path("run"))
    @property
    def identity_dir(self) -> str: return str(self.cfg.path("identity"))
    @property
    def fit_path(self) -> str: return str(self.cfg.path("safety.json"))

    # ------------------------------------------------------------------ start
    def start(self) -> "SimBox":
        from cortex_core.brain import prompt, tools as T
        from cortex_core.brain.headless import Headless, problems
        from cortex_core.engine import capture
        from cortex_core.nav import bundle as B
        from cortex_core.tui.live import LiveSession

        c = self.cfg
        for d in ("run", "identity", "memory", "nav"):
            c.path(d).mkdir(parents=True, exist_ok=True)
        if c.claim_code:
            c.path("identity", "claim_code").write_text(c.claim_code)
        if self.speaker is None:
            self.speaker = make_speaker(c.speaker)
        bundles = Path(c.nav_bundles) if c.nav_bundles else c.path("nav", "bundles")
        try:
            have_bundle = B.latest(str(bundles)) is not None
        except Exception:  # noqa: BLE001 - no map: Cortex still talks
            have_bundle = False
        reg = T.load(c.tools) if c.tools else T.load()  # the tools are on with or without a map (no map: no nav calls)
        if self.engine is None:
            base = json.loads(Path(c.engine_config).read_text()) if c.engine_config else {}
            self.engine = SimEngine(prompt.engine_config(base, reg), c.server_url, self.speaker)
        self.glasses = S.SimGlasses(c.scene, on_button=lambda: self.press_button(),
                                    on_cue=lambda cue: self.speak("Safety degraded." if cue == "safety_degraded" else cue))
        if c.camera:
            self.cam = capture.Camera(c.camera)
        if have_bundle:
            ns = type("A", (), dict(nav_bundles=str(bundles), saved_places=str(c.path("nav", "saved_places.json")),
                                    identity_dir=self.identity_dir, memory_db=str(c.path("memory", "memory.db")),
                                    tools=c.tools))()
            from cortex_core.tui.__main__ import make_brain
            self.brain = make_brain(self.engine, ns, self.cam)
        else:  # no map: the brain still runs (modes, camera, memory, guide_to); navigation calls say it is not running
            from cortex_core.brain.brain import Brain
            from cortex_core.memory.memory import Memory, engine_looker
            from cortex_core.memory.store import Store
            from cortex_core.tui.__main__ import gateway_takeover
            store = Store(str(c.path("memory", "memory.db")))
            store.purge()
            self.brain = Brain(self.engine, None, reg, memory=Memory(store, engine_looker(self.engine)),
                               takeover=gateway_takeover(self.identity_dir, self.cam))
        self.session = LiveSession(self.engine, self.cam, max_tokens=c.max_tokens, brain=self.brain)
        self.host = _SimHost(self.session, self.engine, run_dir=self.run_dir)
        self.host.on_ready = self.ready.set
        if c.mic:
            self.mic = capture.Mic(c.mic, self.host.on_mic)
        self.problems = problems(self.cam is not None and c.camera, self.mic is not None and c.mic, have_bundle)
        self.session.start()
        self._spawn("host", lambda: self.host.run(self.problems if c.ready_say else [], self.stop_event))
        if c.safety:
            self._spawn("safety", self._run_safety)
        if c.gateway:
            self._spawn("gateway", self._run_gateway)
        self._spawn("power", self._run_power)
        if c.phone_port:
            self._spawn("phone", self._run_phone)
            self._phone_ready.wait(5)
        self.started = True
        return self

    def _spawn(self, name: str, fn: Callable[[], None]) -> None:
        def run() -> None:
            try:
                fn()
            except Exception:  # noqa: BLE001 - one dead service must not take the sim down; it is shown in /status
                log.exception("%s stopped", name)
        t = threading.Thread(target=run, name=f"sim-{name}", daemon=True)
        t.start()
        self._threads.append(t)

    # ------------------------------------------------------------------ services
    def _run_safety(self) -> None:
        from cortex_core.safety.__main__ import FitWatcher
        from cortex_core.safety.engine import SafetyService
        watch = FitWatcher(self.fit_path)

        def reload():
            new = watch()
            if new is not None:
                self.glasses.reconfigure(new or None)
            return new

        self.safety = SafetyService(self.glasses, self.glasses, lambda: setattr(self, "safety_beat", time.monotonic()),
                                    watch(), reload=reload)
        self.safety.run(self.stop_event.is_set)

    def _run_power(self) -> None:
        last = time.monotonic()
        while not self.stop_event.wait(1.0):
            now = time.monotonic()
            self.power.step(now - last)
            last = now

    def heartbeat(self):
        """What the box tells the gateway every few seconds, from the simulated hardware (the board's is a placeholder)."""
        from cortex_core.contracts.gen.cortex.v1 import session_pb2 as pb
        s = self.status()
        pw = s.get("power") or {}
        degraded = (s.get("safety") or {}).get("degraded")
        return pb.Heartbeat(
            battery_pct=int(round(pw.get("battery_pct", 0))), charging=bool(pw.get("charging")),
            safety=pb.SafetyState.SAFETY_STATE_OK if degraded is False else pb.SafetyState.SAFETY_STATE_DEGRADED,
            brain=pb.BrainMode.BRAIN_MODE_LOCAL if s.get("brain") else pb.BrainMode.BRAIN_MODE_NONE,
            link=pb.LinkKind.LINK_KIND_USB_TETHER, uptime_s=int(time.monotonic() - self._t0),
            soc_temp_c=float(pw.get("temp_c", 0.0)), mic_muted=bool(s.get("mic_muted")), firmware_version="sim")

    def _run_gateway(self) -> None:
        from cortex_core.link import gateway_loop
        from cortex_core.link.session import DeviceInfo
        loop = asyncio.new_event_loop()
        stop = asyncio.Event()

        async def main() -> None:
            async def watch() -> None:
                while not self.stop_event.is_set():
                    await asyncio.sleep(0.2)
                stop.set()
            w = asyncio.create_task(watch())
            try:
                await gateway_loop.run(self.identity_dir, stop, self.heartbeat, DeviceInfo(firmware="sim", hardware="pc-sim"))
            finally:
                w.cancel()
        loop.run_until_complete(main())

    def _run_phone(self) -> None:
        import socket

        from cortex_core.link.owner_control import OwnerControl
        from cortex_core.link.phone_link import PhoneLink
        from cortex_core.memory.store import Store

        phone = PhoneLink(self.identity_dir, None, SimHooks(self.identity_dir, self))  # type: ignore[arg-type]
        phone.control = OwnerControl(SimControls(self.run_dir, self.stop_event.set), phone.paired)
        phone.on_location = self.on_fix
        phone.on_button = lambda kind: self.press_button()
        phone.fit_path = self.fit_path
        try:
            phone.memory = Store(str(self.cfg.path("memory", "memory.db")))
        except Exception:  # noqa: BLE001
            log.exception("memory store unavailable: the app cannot edit items")
        self.phone = phone
        port = self.cfg.phone_port
        if port < 0:  # a free port (tests)
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
        self.phone_port = port
        loop = asyncio.new_event_loop()
        self._loop = loop
        self._phone_stop = asyncio.Event()

        async def main() -> None:
            stop = asyncio.Event()
            self._phone_stop = stop
            self._phone_ready.set()

            async def watch() -> None:
                while not self.stop_event.is_set():
                    await asyncio.sleep(0.2)
                stop.set()

            w = asyncio.create_task(watch())
            try:
                await phone.serve(host="0.0.0.0" if self.cfg.beacon_dest == "255.255.255.255" else "127.0.0.1",
                                  port=port, stop=stop, beacon_dest=self.cfg.beacon_dest)
            finally:
                w.cancel()

        try:
            loop.run_until_complete(main())
        finally:
            self._phone_ready.set()
            loop.close()

    # ------------------------------------------------------------------ inputs (shared by the app, glasses, control)
    def press_button(self) -> str:
        return self.host.on_button_result("tap")

    def on_fix(self, fix: dict) -> None:
        self._fix_log.append(fix)
        del self._fix_log[:-50]
        self.session.on_fix(fix)

    def speak(self, text: str) -> None:
        def run() -> None:
            sp = self.speaker
            if sp is None:
                return
            sp.begin()
            sp.speak(text)
            sp.end()
        threading.Thread(target=run, name="sim-cue", daemon=True).start()

    # ------------------------------------------------------------------ status
    def status(self) -> dict:
        s = self.session.state if self.session else None
        st = {"started": self.started, "engine": self.engine.status() if self.engine else {},
              "scene": self.glasses.scene_name, "scenes": list(S.SCENARIOS), "power": self.power.status(),
              "problems": self.problems, "phone_port": self.phone_port,
              "paired": bool(self.phone and self.phone.paired()),
              "paused": os.path.exists(os.path.join(self.run_dir, "assistant.paused")),
              "mic_muted": os.path.exists(os.path.join(self.run_dir, "mic.muted")),
              "haptics": [list(e[2:]) for e in list(self.glasses.events)[-10:]],
              "safety": {"degraded": getattr(getattr(self, "safety", None), "degraded", None),
                         "reason": getattr(getattr(self, "safety", None), "reason", "")},
              "brain": bool(self.brain), "mode": s.mode if s else "", "last_fix": self._fix_log[-1] if self._fix_log else None}
        if s is not None:
            with self.session.lock:
                st.update(listening=s.listening, talking=s.talking, asking=s.asking,
                          turns=[{"who": t.who, "text": t.text, "done": t.done} for t in list(s.turns)[-8:]],
                          log=list(s.log)[-8:], last=dict(s.last))
        return st

    # ------------------------------------------------------------------ stop
    def close(self) -> None:
        self.stop_event.set()
        for t in self._threads:
            t.join(timeout=5)
        if self.host is not None:
            self.host.close()
        for x in (self.mic, self.cam):
            if x is not None:
                x.close()
        if self.session is not None:
            self.session.close()
        if self.engine is not None:
            self.engine.close()

    def __enter__(self) -> "SimBox":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()


def _make_host_class():
    from cortex_core.brain.headless import Headless

    class _SimHost(Headless):
        """Headless without the FIFO: button presses arrive as calls (glasses, app and control all end in on_button)."""

        def _make_fifo(self) -> None:
            os.makedirs(self.run_dir, exist_ok=True)

        def _read_buttons(self) -> None:
            self._stop.wait()

        def start(self, problems: list[str]) -> None:
            super().start(problems)
            cb = getattr(self, "on_ready", None)
            if cb:
                cb()

        def on_button_result(self, kind: str) -> str:
            with self._lock:
                if self.paused:
                    return "paused"
            return self.s.button() if kind == "tap" else "ignored"

    return _SimHost


class _LazyHost:
    """Defers the import of the brain package until a box is built (keeps `import cortex_core.sim` light)."""

    def __call__(self, *a, **kw):
        return _make_host_class()(*a, **kw)


_SimHost = _LazyHost()
