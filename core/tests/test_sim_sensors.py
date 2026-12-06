"""The emulated glasses through the real SafetyService, and the power numbers."""
import pytest

from cortex_core.safety.engine import SafetyService
from cortex_core.sim.sensors import SCENARIOS, SimGlasses, SimPower, TofWorld


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def drive(scene, seconds, cfg=None):
    """Run the scene through the real SafetyService on a fake clock, 15 Hz; returns (haptics, cues, service)."""
    clk = Clock()
    g = SimGlasses(scene, cfg, clock=clk, sleep=lambda s: None)
    svc = SafetyService(g, g, lambda: None, cfg, clock=clk)
    for _ in range(int(seconds * 15)):
        clk.t += 1 / 15
        svc.step()
    return g.haptics(), [e[2] for e in g.events if e[1] == "cue"], svc


def test_clear_scene_is_quiet():
    h, cues, svc = drive("clear", 12)
    assert h == [] and cues == [] and not svc.degraded


@pytest.mark.parametrize("scene,side", [("overhang", "both"), ("overhang_left", "left"), ("overhang_right", "right")])
def test_overhang_warns_on_the_right_side(scene, side):
    h, _, svc = drive(scene, 8)
    assert h, "no warning for an overhang"
    assert h[0][0] == "ahead" and h[0][1] == side
    assert any(p == "close" for p, _ in h) or h[0][0] == "ahead"
    assert not svc.degraded


@pytest.mark.parametrize("scene", ["wall", "pole"])
def test_things_standing_on_the_ground_are_left_to_the_cane(scene):
    h, _, _ = drive(scene, 10)
    assert h == []


def test_covered_lens_goes_degraded_with_the_cue():
    h, cues, svc = drive("covered", 4)
    assert svc.degraded and ("degraded", "both") in h and cues == ["safety_degraded"]


def test_dead_sensor_goes_degraded():
    h, cues, svc = drive("dead", 2)
    assert svc.degraded and cues and svc.reason == "no frames"


def test_sensor_error_goes_degraded():
    h, cues, svc = drive("error", 1)
    assert svc.degraded and svc.reason == "sensor error"


def test_changing_scene_recovers():
    clk = Clock()
    g = SimGlasses("dead", clock=clk, sleep=lambda s: None)
    svc = SafetyService(g, g, lambda: None, clock=clk)
    for _ in range(30):
        clk.t += 1 / 15
        svc.step()
    assert svc.degraded
    g.set_scene("clear")
    for _ in range(30):
        clk.t += 1 / 15
        svc.step()
    assert not svc.degraded


def test_fitted_eye_height_is_used():
    w = TofWorld(SCENARIOS["clear"], {"version": 1, "sensor_height_m": 1.8})
    assert w.h == 1.8
    g = SimGlasses("clear", {"version": 1, "sensor_height_m": 1.8})
    g.reconfigure({"version": 1, "sensor_height_m": 1.5})
    assert g.world.h == 1.5


def test_unknown_scene_is_refused():
    with pytest.raises(KeyError):
        SimGlasses("nope")


def test_button_and_callbacks():
    seen = []
    g = SimGlasses("clear", on_button=lambda: seen.append("tap"), on_haptic=lambda p, s: seen.append((p, s)),
                   on_cue=seen.append)
    g.press(); g.haptic("ahead", "left"); g.cue("x")
    assert seen == ["tap", ("ahead", "left"), "x"]


def test_power_drains_charges_and_heats():
    p = SimPower(battery_pct=50, load=1.0)
    for _ in range(600):
        p.step(1.0)
    assert p.battery_pct < 50 and p.temp_c > 70
    p.set(charging=True, load=0.0)
    b = p.battery_pct
    for _ in range(600):
        p.step(1.0)
    assert p.battery_pct > b and p.temp_c < 60
    p.set(temp_c=85)
    assert p.throttled and p.status()["emulated"]
    with pytest.raises(KeyError):
        p.set(bogus=1)
