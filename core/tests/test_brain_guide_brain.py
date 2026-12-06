"""Guided search through the Brain: the guide_to tool, the look on each view, cuts, stops, mode."""
import json
import threading

import pytest

from cortex_core.brain.brain import Brain
from test_brain import FakeEngine, call, calls, nav, bundle  # noqa: F401  (bundle is a fixture)

SEEN_L = "SEEN: yes; POS: left; DIST: far"
SEEN_C_NEAR = "SEEN: yes; POS: centre; DIST: near"
NO = "SEEN: no"


class Looks:
    """The engine's silent look, scripted: answers in order (None = cut short)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts = []
        self.gate = None

    def __call__(self, prompt, max_tokens):
        self.prompts.append(prompt)
        if self.gate is not None:
            self.gate.wait(5)
        return self.answers.pop(0) if self.answers else NO


def guide_turn(target="door"):
    return lambda k, t, s: calls(call("guide_to", target=target)) if k == "ask" else None


def make(bundle, looks, script=None, **kw):
    eng = FakeEngine(script or guide_turn())
    events = []
    b = Brain(eng, nav(bundle)[0], looker=looks, on_event=lambda k, d: events.append((k, d)), **kw)
    return b, eng, events


def view(b):
    th = b.on_view({"type": "view"})
    assert th is not None
    th.join(5)
    return th


def said(eng):
    return [t for k, t, _ in eng.log if k == "say"]


def test_guide_to_starts_indoor_nav_and_speaks_the_search_prompt(bundle):
    b, eng, _ = make(bundle, Looks())
    turn = b.ask("guide me to the door")
    assert b.mode == "INDOOR_NAV" and b.guide is not None and b.guide.target == "door"
    assert turn.said == "Okay, looking for the door. Turn slowly from left to right."
    assert [s for k, _, s in eng.log if k == "tool_result"] == [turn.said]


def test_two_agreeing_views_find_the_door_and_say_which_side(bundle):
    looks = Looks(SEEN_L, SEEN_L)
    b, eng, _ = make(bundle, looks)
    b.ask("guide me to the door")
    view(b)
    assert "The door is to your left." not in said(eng)  # one frame is not believed
    view(b)
    assert "The door is to your left." in said(eng)
    assert "door" in looks.prompts[0] and "SEEN:" in looks.prompts[0]


def test_a_cut_or_unreadable_look_changes_nothing(bundle):
    b, eng, _ = make(bundle, Looks(None, "I think I see a door", SEEN_L, SEEN_L))
    b.ask("guide me to the door")
    for _ in range(4):
        view(b)
    assert "The door is to your left." in said(eng)  # None and rambling did not reset the 2-frame count


def test_reached_ends_the_guide_and_the_mode(bundle):
    t = [1000.0]
    looks = Looks(SEEN_L, SEEN_L, SEEN_C_NEAR, SEEN_C_NEAR, SEEN_C_NEAR, SEEN_C_NEAR)
    b, eng, events = make(bundle, looks, clock=lambda: t[0])
    b.ask("guide me to the door")
    for _ in range(6):
        t[0] += 5  # past the speech gap each time
        if b.guide is not None:
            view(b)
    assert b.guide is None and b.mode == "IDLE"
    assert "You're at the door." in said(eng)
    assert any(k == "guide" and d.get("state") == "REACHED" for k, d in events)


def test_stop_navigation_while_guiding_stops_the_guide(bundle):
    script = lambda k, t, s: (calls(call("guide_to", target="door")) if t == "guide me to the door"
                              else calls(call("stop_navigation"))) if k == "ask" else None
    b, eng, _ = make(bundle, Looks(), script)
    b.ask("guide me to the door")
    b.ask("stop")
    assert b.guide is None and b.mode == "IDLE"
    assert [s for k, _, s in eng.log if k == "tool_result"][-1] == "Okay, I've stopped guiding."


def test_camera_off_refuses(bundle):
    b, eng, _ = make(bundle, Looks())
    b.camera_on = False
    turn = b.ask("guide me to the door")
    assert b.guide is None and b.mode == "IDLE"
    assert "camera" in (turn.said or "").lower()


def test_no_looker_refuses(bundle):
    eng = FakeEngine(guide_turn())  # no can_peek: the engine cannot look silently
    b = Brain(eng, nav(bundle)[0])
    turn = b.ask("guide me to the door")
    assert b.guide is None and "can't look" in (turn.said or "")


def test_turning_the_camera_off_stops_the_guide(bundle):
    script = lambda k, t, s: (calls(call("guide_to", target="door")) if t == "guide me to the door"
                              else calls(call("camera", on="false"))) if k == "ask" else None
    b, eng, _ = make(bundle, Looks(), script)
    b.ask("guide me to the door")
    b.ask("camera off")
    assert b.guide is None


def test_user_speech_cuts_a_running_look(bundle):
    looks = Looks(SEEN_L)
    looks.gate = threading.Event()
    b, eng, _ = make(bundle, looks)
    b.ask("guide me to the door")
    th = b.on_view({"type": "view"})
    for _ in range(100):
        if looks.prompts:
            break
        threading.Event().wait(0.01)
    b.voice_event({"type": "speech_start"})
    assert eng.cancelled >= 1
    looks.gate.set()
    th.join(5)


def test_memory_scans_pause_while_guiding(bundle):
    class Mem:
        def wants_scan(self, ev, idle):
            raise AssertionError("memory must not scan while guiding")

    b, eng, _ = make(bundle, Looks(NO), memory=Mem())
    b.ask("guide me to the door")
    view(b)


def test_beacon_event_once_found(bundle):
    b, eng, events = make(bundle, Looks(SEEN_L, SEEN_L))
    b.ask("guide me to the door")
    view(b)
    view(b)
    beacons = [d for k, d in events if k == "beacon"]
    assert beacons and beacons[-1]["pan"] < 0 and beacons[-1]["rate_hz"] == 1.0


def test_no_look_in_other_modes(bundle):
    b, eng, _ = make(bundle, Looks())
    assert b.on_view({"type": "view"}) is None
