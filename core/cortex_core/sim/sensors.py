"""Emulated glasses sensors and box power, for the PC simulation.

  TofWorld    a small 3-D scene (flat ground, boxes) and a walker: frame(t) is the 8x8 ToF grid + IMU the glasses would
              send at time t. Pure and deterministic given a seed, so tests drive it with a fake clock.
  SCENARIOS   named scenes: clear, wall (grounded: no warning), overhang, overhang_left, overhang_right, pole, covered, dead, error
  SimGlasses  the Sensor + Output the REAL SafetyService runs on: read() paces frames at 15 Hz from a TofWorld,
              haptic()/cue() are recorded (and passed on), button() is the glasses button.
  SimPower    battery / charging / temperature numbers you can set, drifting like a box would.

Not emulated: the ToF part's real behaviour (sub-zone edges, sun, glass, reflectance; the safety simulator in
tests/safety_sim.py models those) and the IMU's gait. The scene here exists to drive the safety service through its
paths (warn left / right / both, close, degraded, blind), not to measure it.
"""
from __future__ import annotations

import collections
import math
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from cortex_core.safety import config as SC
from cortex_core.safety.engine import Frame, SensorError
from cortex_core.safety.perceive import rotate, zone_dirs

HZ = 15.0
MAX_RANGE_M = 3.5


@dataclass
class Box:
    lo: tuple   # (x right, y forward, z up) metres, world frame, origin on the ground where the walk starts
    hi: tuple


@dataclass
class Scene:
    boxes: list = field(default_factory=list)
    speed: float = 1.2          # walking speed, m/s
    stop_before: float = 0.5    # the walker stops this far from the first thing in the way
    mode: str = "normal"        # normal | covered (lens blocked) | dead (no frames) | error (sensor faults)


def _front(boxes) -> Optional[float]:
    ys = [b.lo[1] for b in boxes if b.lo[0] <= 0.4 and b.hi[0] >= -0.4 and b.hi[2] >= 0.8]
    return min(ys) if ys else None


SCENARIOS: dict[str, Scene] = {
    "clear": Scene(),
    "wall": Scene([Box((-4, 6.0, 0), (4, 6.3, 3))], stop_before=1.0),  # to the ground: the cane's, no warning
    "overhang": Scene([Box((-0.3, 6.0, 1.0), (0.3, 6.6, 2.0))]),
    "overhang_left": Scene([Box((-0.6, 6.0, 1.0), (-0.22, 6.6, 2.0))]),
    "overhang_right": Scene([Box((0.22, 6.0, 1.0), (0.6, 6.6, 2.0))]),
    "pole": Scene([Box((-0.05, 6.0, 0), (0.05, 6.1, 2.4))], stop_before=1.0),  # likewise
    "covered": Scene(mode="covered"),
    "dead": Scene(mode="dead"),
    "error": Scene(mode="error"),
}


class TofWorld:
    def __init__(self, scene: Scene, cfg: Optional[dict] = None, pitch_deg: float = -8.0, seed: int = 0):
        self.cfg = SC.load(cfg)
        self.scene = scene
        self.dirs = zone_dirs(self.cfg["fov_deg"])
        self.pitch = math.radians(pitch_deg)
        self.h = self.cfg["sensor_height_m"]
        self.rng = random.Random(seed)
        stop = _front(scene.boxes)
        self.stop_y = None if stop is None else max(0.0, stop - scene.stop_before)

    def y(self, t: float) -> float:
        y = self.scene.speed * t
        return min(y, self.stop_y) if self.stop_y is not None else y

    def _hit(self, o, d) -> float:
        best = math.inf
        if d[2] < -1e-9:
            best = -o[2] / d[2]
        for b in self.scene.boxes:
            t0, t1 = -math.inf, math.inf
            for a in range(3):
                if abs(d[a]) < 1e-12:
                    if not (b.lo[a] <= o[a] <= b.hi[a]):
                        t0, t1 = 1.0, 0.0
                        break
                    continue
                u, v = (b.lo[a] - o[a]) / d[a], (b.hi[a] - o[a]) / d[a]
                t0, t1 = max(t0, min(u, v)), min(t1, max(u, v))
            if t0 <= t1 and t1 > 0:
                best = min(best, max(t0, 0.0))
        return best

    def frame(self, t: float) -> Frame:
        p, rng = self.pitch, self.rng
        accel = (rng.gauss(0, 0.01), math.sin(p) + rng.gauss(0, 0.01), math.cos(p) + rng.gauss(0, 0.01))
        dth = (rng.gauss(0, 1e-4), rng.gauss(0, 1e-4), rng.gauss(0, 1e-4))
        if self.scene.mode == "covered":
            return Frame(t, [rng.uniform(8, 25) for _ in self.dirs], accel, dth)
        o = (0.0, self.y(t), self.h)
        dist: list[Optional[float]] = []
        for d in self.dirs:
            w = rotate(d, p, 0.0)
            r = self._hit(o, w)
            dist.append(None if r > MAX_RANGE_M else max(41.0, r * 1000 + rng.gauss(0, 8) + 0.015 * r * 1000 * rng.gauss(0, 1)))
        return Frame(t, dist, accel, dth)


class SimGlasses:
    """Sensor + Output for SafetyService (and the glasses button). Frames come at HZ from the current scene."""

    def __init__(self, scene: str = "clear", cfg: Optional[dict] = None, hz: float = HZ,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 on_button: Optional[Callable[[], None]] = None, on_haptic: Optional[Callable[[str, str], None]] = None,
                 on_cue: Optional[Callable[[str], None]] = None):
        self.cfg, self.hz, self.clock, self.sleep = cfg, hz, clock, sleep
        self.on_button, self.on_haptic, self.on_cue = on_button, on_haptic, on_cue
        self.events: collections.deque = collections.deque(maxlen=200)   # (t, "haptic"|"cue", ...)
        self._mu = threading.Lock()
        self.scene_name = ""
        self.world: TofWorld
        self.set_scene(scene)

    # ---- scenarios
    def set_scene(self, name: str) -> None:
        if name not in SCENARIOS:
            raise KeyError(f"unknown scenario {name!r}; one of {', '.join(SCENARIOS)}")
        with self._mu:
            self.scene_name = name
            self.world = TofWorld(SCENARIOS[name], self.cfg)
            self._t0 = self.clock()
            self._next = self._t0

    def reconfigure(self, cfg: Optional[dict]) -> None:
        """A new fit (eye height): the scene is rebuilt around it, as if the wearer put the glasses on again."""
        self.cfg = cfg
        self.set_scene(self.scene_name)

    # ---- Sensor
    def read(self) -> Optional[Frame]:
        with self._mu:
            world, t0, nxt = self.world, self._t0, self._next
        wait = nxt - self.clock()
        if wait > 0:
            self.sleep(wait)
        with self._mu:
            self._next = max(self._next + 1.0 / self.hz, self.clock() - 1.0 / self.hz)
        if world.scene.mode == "dead":
            self.sleep(0.05)
            return None
        if world.scene.mode == "error":
            raise SensorError("simulated sensor fault")
        return world.frame(self.clock() - t0)

    # ---- Output
    def haptic(self, pattern: str, side: str = "both") -> None:
        self.events.append((self.clock(), "haptic", pattern, side))
        if self.on_haptic:
            self.on_haptic(pattern, side)

    def cue(self, cue_id: str) -> None:
        self.events.append((self.clock(), "cue", cue_id, ""))
        if self.on_cue:
            self.on_cue(cue_id)

    def haptics(self) -> list[tuple[str, str]]:
        return [(e[2], e[3]) for e in self.events if e[1] == "haptic"]

    # ---- the glasses button
    def press(self) -> None:
        if self.on_button:
            self.on_button()


@dataclass
class SimPower:
    """What the box's power and thermal telemetry would read. Set values by hand (the control endpoint) or let them drift:
    the battery drains while running and rises while charging, the SoC temperature follows the load."""
    battery_pct: float = 100.0
    charging: bool = False
    temp_c: float = 45.0
    load: float = 0.3          # 0..1, how hard the box works
    drain_pct_per_min: float = 0.25
    charge_pct_per_min: float = 0.6
    throttle_c: float = 80.0
    shutdown_c: float = 95.0

    def step(self, dt_s: float) -> None:
        d = dt_s / 60.0
        if self.charging:
            self.battery_pct = min(100.0, self.battery_pct + self.charge_pct_per_min * d)
        else:
            self.battery_pct = max(0.0, self.battery_pct - self.drain_pct_per_min * (0.5 + self.load) * d)
        target = 40.0 + 45.0 * self.load + (4.0 if self.charging else 0.0)
        self.temp_c += (target - self.temp_c) * min(1.0, dt_s / 60.0)

    @property
    def throttled(self) -> bool:
        return self.temp_c >= self.throttle_c

    def set(self, **kw) -> None:
        for k, v in kw.items():
            if k not in ("battery_pct", "charging", "temp_c", "load"):
                raise KeyError(k)
            setattr(self, k, bool(v) if k == "charging" else float(v))
        self.battery_pct = min(100.0, max(0.0, self.battery_pct))

    def status(self) -> dict:
        return {"battery_pct": round(self.battery_pct, 1), "charging": self.charging, "temp_c": round(self.temp_c, 1),
                "load": self.load, "throttled": self.throttled, "emulated": True}
