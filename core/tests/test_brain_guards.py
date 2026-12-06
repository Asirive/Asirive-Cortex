"""Brain-side safety nets (brain/guards.py): redundant calls, sight with the camera off, claimed actions."""
import json

import pytest

from cortex_core.brain import guards as G
from cortex_core.brain.brain import Brain
from cortex_core.brain.tools import Call

from test_brain import FakeEngine, call, calls, toks


class Nav:
    """A trip in progress: walking, OUTDOOR_NAV."""
    navigating = True

    def __init__(self):
        self.calls = []

    def mode_hint(self):
        return "OUTDOOR_NAV"

    def state_line(self):
        return "nav: walking, 420 m left"

    def on_fix(self, lat, lon, acc_m, t=None, speed=None):
        return []

    def call(self, name, args):
        from cortex_core.nav.service import Result
        self.calls.append(name)
        return Result({"ok": True}, f"{name} done.")


def said(eng):
    return [t for k, t, s in eng.log if k == "say"]


# ------------------------------------------------------------------ redundant calls

def test_thanks_mid_trip_start_navigation_is_not_run_and_the_lm_answers():
    nav = Nav()
    eng = FakeEngine(lambda k, t, s: calls(call("start_navigation")) if k == "ask" else toks("You're welcome."))
    b = Brain(eng, nav)
    turn = b.ask("thanks, carry on")
    assert nav.calls == []  # never reached nav
    kind, result, say = [x for x in eng.log if x[0] == "tool_result"][0]
    assert say is None and json.loads(result)["noop"] is True
    assert turn.text == "You're welcome."


def test_camera_on_when_on_is_a_noop():
    eng = FakeEngine(lambda k, t, s: calls(call("camera", on="true")) if k == "ask" else toks("It's on."))
    b = Brain(eng, None)
    b.ask("is the camera on")
    assert b.camera_on is True
    assert json.loads([x for x in eng.log if x[0] == "tool_result"][0][1])["noop"] is True


def test_set_mode_to_the_running_trip_mode_is_a_noop():
    nav = Nav()
    eng = FakeEngine(lambda k, t, s: calls(call("set_mode", mode="OUTDOOR_NAV")) if k == "ask" else toks("Okay."))
    b = Brain(eng, nav)
    b.on_fix(1.0, 1.0)  # follow the trip -> OUTDOOR_NAV
    assert b.mode == "OUTDOOR_NAV"
    b.ask("okay I'm still walking")
    assert json.loads([x for x in eng.log if x[0] == "tool_result"][0][1])["noop"] is True


def test_real_calls_still_run():
    assert G.redundant(Call("start_navigation"), "IDLE", False, True) is None
    assert G.redundant(Call("camera", {"on": False}), "IDLE", False, True) is None
    assert G.redundant(Call("set_mode", {"mode": "EXPLORE"}), "IDLE", False, True) is None
    assert G.redundant(Call("stop_navigation"), "OUTDOOR_NAV", True, True) is None


# ------------------------------------------------------------------ camera off: no scene

def test_camera_off_scene_description_is_corrected():
    eng = FakeEngine(lambda k, t, s: toks("I can see a red door ahead of you.") if k == "ask" else None)
    b = Brain(eng, None)
    b.camera_on = False
    turn = b.ask("what's in front of me")
    assert said(eng) == [G.CAMERA_OFF_FIX] and turn.said == G.CAMERA_OFF_FIX


def test_camera_on_scene_description_is_left_alone():
    eng = FakeEngine(lambda k, t, s: toks("I can see a red door ahead of you.") if k == "ask" else None)
    b = Brain(eng, None)
    b.ask("what's in front of me")
    assert said(eng) == []


def test_camera_off_honest_answer_is_left_alone():
    eng = FakeEngine(lambda k, t, s: toks("My camera is off, so I can't see right now.") if k == "ask" else None)
    b = Brain(eng, None)
    b.camera_on = False
    b.ask("what's in front of me")
    assert said(eng) == []


@pytest.mark.parametrize("text", [
    "I can see the Cortex smart glasses in front of you.",
    "There is a car parked ahead of you.",
    "The road ahead is clear.",
    "It looks like a bus stop.",
    "In front of you there are some steps.",
])
def test_claims_sight(text):
    assert G.claims_sight(text)


@pytest.mark.parametrize("text", [
    "I can't see anything, my camera is off.",
    "You're welcome!",
    "Your next turn is left onto Yishun Ave 2 in 60 metres.",
    "Sorry, I cannot see right now.",
])
def test_no_sight_claim(text):
    assert not G.claims_sight(text)


# ------------------------------------------------------------------ claimed actions

def test_claimed_camera_off_is_made_true():
    eng = FakeEngine(lambda k, t, s: toks("Okay, I've turned the camera off to save battery.") if k == "ask" else None)
    events = []
    b = Brain(eng, None, on_event=lambda k, d: events.append(k))
    turn = b.ask("off the camera lah")
    assert b.camera_on is False and eng.state[-1] == "mode=IDLE; camera=off"
    assert [c.name for c in turn.calls] == ["camera"] and "guard" in events
    assert said(eng) == []  # the LM already said it


def test_claimed_camera_off_when_already_off_does_nothing():
    eng = FakeEngine(lambda k, t, s: toks("The camera is off.") if k == "ask" else None)
    b = Brain(eng, None)
    b.camera_on = False
    turn = b.ask("is the camera off")
    assert turn.calls == [] and said(eng) == []


def test_claimed_stop_navigation_is_corrected_not_done():
    nav = Nav()
    eng = FakeEngine(lambda k, t, s: toks("Okay, I've stopped the navigation.") if k == "ask" else None)
    b = Brain(eng, nav)
    turn = b.ask("thanks")
    assert nav.calls == [] and said(eng) == [G.NOT_DONE] and turn.said == G.NOT_DONE


def test_a_real_call_then_words_is_not_checked():
    seq = iter([calls(call("camera", on="false"))])
    eng = FakeEngine(lambda k, t, s: next(seq) if k == "ask" else toks("Camera off."))
    b = Brain(eng, None)
    b.ask("camera off")
    assert b.camera_on is False and said(eng) == []


@pytest.mark.parametrize("text,claimed,tool", [
    ("Got it, I've switched the camera off.", True, ("camera", False)),
    ("Camera is now on.", True, ("camera", True)),
    ("I turned on the camera.", True, ("camera", True)),
    ("I've switched you to explore mode.", True, None),
    ("Navigation stopped.", True, None),
    ("I can't turn the camera off from here.", False, None),
    ("Do you want me to turn the camera off?", False, None),
    ("You're welcome, keep going.", False, None),
])
def test_claimed_action(text, claimed, tool):
    got, call_ = G.claimed_action(text)
    assert got is claimed
    if tool is None:
        assert call_ is None
    else:
        assert (call_.name, call_.args["on"]) == tool
