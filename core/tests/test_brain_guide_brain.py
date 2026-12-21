"""Guided search through the Brain: the guide_to tool, the look on each view, cuts, stops, mode."""
import json
import threading

import pytest

from cortex_core.brain.brain import Brain
from cortex_core.brain.distance import Camera
from cortex_core.brain.find import Candidate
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
    assert turn.said == "Looking for the door. Turn slowly."
    assert [s for k, _, s in eng.log if k == "tool_result"] == [turn.said]


def test_two_agreeing_views_find_the_door_and_say_which_side(bundle):
    looks = Looks(SEEN_L, SEEN_L)
    b, eng, _ = make(bundle, looks)
    b.ask("guide me to the door")
    view(b)
    assert "Door on your left." not in said(eng)  # one frame is not believed
    view(b)
    assert "Door on your left." in said(eng)
    assert "door" in looks.prompts[0] and "SEEN:" in looks.prompts[0]


def test_a_cut_or_unreadable_look_changes_nothing(bundle):
    b, eng, _ = make(bundle, Looks(None, "I think I see a door", SEEN_L, SEEN_L))
    b.ask("guide me to the door")
    for _ in range(4):
        view(b)
    assert "Door on your left." in said(eng)  # None and rambling did not reset the 2-frame count


def test_reached_ends_the_guide_and_the_mode(bundle):
    t = [1000.0]
    finder = lambda query: [Candidate((0.4, 0.0, 0.6, 0.94), 0.9, 0.9)]  # a door this close runs off the top
    cam = Camera(vfov_deg=60.0, height_m=1.4, pitch_deg=30.0)  # the box's bottom edge is 0.9 m away on the floor
    b, eng, events = make(bundle, Looks(), clock=lambda: t[0], finder=finder, camera=cam, depth=lambda box: 0.9)
    b.ask("guide me to the door")
    for _ in range(6):
        t[0] += 5  # past the speech gap each time
        if b.guide is not None:
            view(b)
    assert b.guide is None and b.mode == "IDLE"
    assert "You're at the door." in said(eng)
    assert any(k == "guide" and d.get("state") == "REACHED" for k, d in events)


def test_a_finder_replaces_the_models_look(bundle):
    t, asked = [1000.0], []
    looks = Looks()

    def finder(query):
        asked.append(query)
        return [Candidate((0.05, 0.3, 0.25, 0.8), 0.9, 0.9)]

    b, eng, _ = make(bundle, looks, clock=lambda: t[0], finder=finder)
    b.ask("guide me to the door")
    for _ in range(2):
        t[0] += 1
        view(b)
    assert "Door on your left." in said(eng)
    assert asked[0].words == "door" and looks.prompts == []


def test_a_finder_that_could_not_look_changes_nothing(bundle):
    t = [1000.0]
    answers = [[Candidate((0.4, 0.3, 0.6, 0.8), 0.9, 0.9)], None, None, None, [Candidate((0.4, 0.3, 0.6, 0.8), 0.9, 0.9)]]
    b, eng, _ = make(bundle, Looks(), clock=lambda: t[0], finder=lambda q: answers.pop(0))
    b.ask("guide me to the door")
    for _ in range(5):
        t[0] += 1
        view(b)
    assert "Door ahead." in said(eng)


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


# ---- a real conversation (Haziq's videos): follow-ups during a search, and "find my bed"
def talking(*turns):
    """The model makes these calls on successive questions, then answers in words."""
    queue = list(turns)
    return lambda k, t, s: calls(queue.pop(0)) if k == "ask" and queue else None


def test_finding_a_thing_that_is_not_a_saved_item_looks_for_it_with_the_camera(bundle):
    b, eng, _ = make(bundle, Looks(), script=talking(call("search_memory", item="bed")))
    turn = b.ask("can you find me my bed")
    assert b.guide is not None and b.guide.target == "bed"
    assert turn.said == "Looking for the bed. Turn slowly."


def test_asking_for_the_same_thing_again_reports_and_does_not_restart(bundle):
    door = call("guide_to", target="door")
    b, eng, events = make(bundle, Looks(SEEN_L, SEEN_L), script=talking(door, door))
    b.ask("guide me to the door")
    view(b), view(b)
    turn = b.ask("did you find the door? is it on my left or right?")
    assert turn.said == "Door on your left. Go slowly."
    assert b.guide.state == "TRACK"
    assert [d["state"] for k, d in events if k == "guide"].count("SEARCH") == 1


@pytest.mark.parametrize("name,args", [("start_navigation", {}), ("search_places", {"query": "home"}),
                                       ("set_mode", {"mode": "INDOOR_NAV"})])
def test_a_follow_up_during_a_search_is_answered_from_the_search(bundle, name, args):
    b, eng, _ = make(bundle, Looks(), script=talking(call("guide_to", target="door"), call(name, **args)))
    b.ask("guide me to the door")
    turn = b.ask("am I at the door now?")
    assert turn.said == "Can't see the door yet. Turn slowly."
    assert b.guide is not None and b.guide.target == "door" and b.mode == "INDOOR_NAV"


def test_stop_still_stops_a_search(bundle):
    b, eng, _ = make(bundle, Looks(), script=talking(call("guide_to", target="door"), call("stop_navigation")))
    b.ask("guide me to the door")
    b.ask("stop")
    assert b.guide is None


def test_the_model_is_told_whether_the_thing_is_in_view(bundle):
    b, eng, events = make(bundle, Looks(SEEN_L, SEEN_L))
    b.ask("guide me to the door")
    view(b), view(b)
    lines = [d["line"] for k, d in events if k == "state"]
    assert "guiding=door; door in view to your left" in lines[-1]



def test_the_brain_holds_repeat_cues_while_the_engine_hears_the_user(bundle):
    looks = Looks(NO, NO)
    b, eng, _ = make(bundle, looks)
    eng.user_active = lambda: True
    b.ask("guide me to the door")
    b.guide._last_search_say -= 20               # a repeat is due
    n = len(said(eng))
    view(b)
    assert len(said(eng)) == n
    eng.user_active = lambda: False
    view(b)
    assert said(eng)[-1] == "Turn slowly."
