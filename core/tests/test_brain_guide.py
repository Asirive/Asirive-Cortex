"""The guide state machine (search -> track -> approach -> reached) with scripted model readings and a fake clock."""
from cortex_core.brain import guide as G


def R(seen=True, pos="centre", dist="mid"):
    return G.Reading(seen, pos if seen else None, dist if seen else None)


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t

    def tick(self, s=1.0):
        self.t += s


def make(target="door"):
    c = Clock()
    return G.Guide(target, clock=c), c


def run(g, c, readings, step=1.0):
    out = []
    for r in readings:
        c.tick(step)
        out.append(g.feed(r))
    return out


# ---- the constrained answer
def test_parse_reading_accepts_the_fixed_format():
    assert G.parse_reading("SEEN: yes; POS: left; DIST: near") == G.Reading(True, "left", "near")
    assert G.parse_reading("seen: no") == G.Reading(False, None, None)
    assert G.parse_reading("SEEN: yes; POS: middle; DIST: far").pos == "centre"


def test_parse_reading_rejects_rambling():
    assert G.parse_reading("I can see a door on the left side of the room") is None
    assert G.parse_reading("") is None
    assert G.parse_reading("SEEN: yes") is None  # seen with no position is not usable


def test_look_prompt_names_the_target_and_the_format():
    p = G.look_prompt("chair")
    assert "chair" in p and "SEEN:" in p and "POS:" in p and "DIST:" in p


# ---- search
def test_start_says_turn_slowly():
    g, _ = make()
    assert g.start() == "Looking for the door. Turn slowly."
    assert g.state == "SEARCH"


def test_search_repeats_the_prompt_only_every_few_seconds():
    g, c = make()
    g.start()
    out = run(g, c, [R(False)] * 12)
    said = [s for s in out if s]
    assert said and all("Turn slowly" in s for s in said)
    assert len(said) <= 2  # not every second


def test_one_frame_is_not_believed():
    g, c = make()
    g.start()
    out = run(g, c, [R(True, "left"), R(False), R(False)])
    assert g.state == "SEARCH"
    assert not any(s and "on your" in s for s in out)


def test_two_agreeing_frames_find_it():
    g, c = make()
    g.start()
    out = run(g, c, [R(True, "left"), R(True, "left")])
    assert out[0] is None
    assert out[1] == "Door on your left."
    assert g.state == "TRACK"


def test_one_sighting_then_nothing_does_not_find_it():
    g, c = make()
    g.start()
    out = run(g, c, [R(True, "left"), R(False), R(True, "right")])
    assert g.state == "SEARCH" and not any(out)


def test_unreadable_frames_change_nothing():
    g, c = make()
    g.start()
    run(g, c, [R(True, "right")])
    out = run(g, c, [None])
    assert out == [None]
    out = run(g, c, [R(True, "right")])
    assert out == ["Door on your right."]


def test_any_object_name_is_spoken():
    g, c = make("chair")
    assert "chair" in g.start()
    out = run(g, c, [R(True, "centre"), R(True, "centre")])
    assert out[-1] == "Chair ahead."


# ---- track and approach
def found(pos="left", dist="far"):
    g, c = make()
    g.start()
    run(g, c, [R(True, pos, dist)] * 2)
    return g, c


def test_corrects_toward_the_target_then_goes_ahead():
    g, c = found("left")
    out = run(g, c, [R(True, "left", "far")] * 3, step=1.5)
    assert any(s == "A bit left." for s in out)
    out = run(g, c, [R(True, "centre", "far")] * 2, step=1.5)
    assert any(s and s.startswith("Straight ahead") for s in out)


def test_does_not_flip_direction_on_one_bad_frame():
    g, c = found("left")
    out = run(g, c, [R(True, "right", "far")], step=4.0)
    assert "right" not in (out[0] or "")


def test_speech_is_rate_limited():
    g, c = found("centre", "far")
    out = run(g, c, [R(True, "centre", "far")] * 10, step=0.5)  # 5 seconds
    assert len([s for s in out if s]) <= 2


def test_approach_gives_steps_from_the_distance_word():
    g, c = found("centre", "far")
    out = run(g, c, [R(True, "centre", "far")] * 4, step=2.0)
    assert any(s and "about 10 steps" in s for s in out)
    out = run(g, c, [R(True, "centre", "mid")] * 4, step=2.0)
    assert any(s and "about 5 steps" in s for s in out)


def test_the_models_word_for_near_never_says_arrived():
    g, c = found("centre", "mid")
    out = run(g, c, [R(True, "centre", "near")] * 4, step=5.0)
    assert "Very close. Reach out slowly." in out
    assert not any(s and "at the door" in s for s in out)
    assert not g.done


def test_near_but_off_to_the_side_is_not_called_close():
    g, c = found("left", "near")
    out = run(g, c, [R(True, "left", "near")] * 3, step=5.0)
    assert g.state == "TRACK" and not any(s and "Very close" in s for s in out)


def test_lost_after_three_misses_goes_back_to_search():
    g, c = found("centre", "far")
    out = run(g, c, [R(False)] * 3, step=2.0)
    assert g.state == "SEARCH"
    assert any(s and "Lost the door" in s and "Turn" in s for s in out)


def test_vanishing_while_near_is_lost_not_arrived():
    g, c = found("centre", "near")
    run(g, c, [R(True, "centre", "near")], step=0.2)
    out = run(g, c, [R(False)] * 3, step=2.0)
    assert g.state == "SEARCH" and not g.done
    assert any(s and "Lost the door" in s for s in out)


# ---- the beacon (pan and rate, as V3's audio beacon)
def test_beacon_pans_to_the_target_and_speeds_up_when_close():
    g, c = found("left", "far")
    far = g.beacon()
    g2, c2 = found("left", "near")
    near = g2.beacon()
    assert far["pan"] < 0 and near["pan"] < 0
    assert near["rate_hz"] > far["rate_hz"]
    g3, _ = make()
    assert g3.beacon() is None  # not found yet: no ping


def _turning_guide():
    from cortex_core.brain.guide import Guide, Reading
    now = [0.0]
    g = Guide("door", clock=lambda: now[0])
    g.start()

    def look(seen, pos=None, t=None):
        now[0] = now[0] + 1 if t is None else t
        return g.feed(Reading(seen, pos, "near" if seen else None))
    return g, look


def test_two_sightings_in_a_row_count_even_while_the_user_is_turning():
    g, look = _turning_guide()
    assert look(True, "centre") is None
    assert look(True, "right") == "Door on your right."


def test_losing_it_says_which_side_it_was_on():
    g, look = _turning_guide()
    look(True, "left"), look(True, "left")
    look(False), look(False)
    assert look(False) == "Lost the door. Turn left slowly."
    assert g.status() == "Can't see the door. Turn left slowly."


def test_status_never_claims_arrival():
    g, look = _turning_guide()
    look(True, "centre"), look(True, "centre")
    assert g.status() == "Door ahead. Go slowly."


def test_a_repeated_turn_cue_waits_while_the_user_is_talking():
    now = [0.0]
    talking = [True]
    g = G.Guide("door", clock=lambda: now[0], hold=lambda: talking[0])
    g.start()
    now[0] += 10
    assert g.feed(G.Reading(False)) is None          # it would repeat now, but they are mid-sentence
    now[0] += 3
    assert g.feed(G.Reading(False)) is None
    talking[0] = False
    now[0] += 0.5
    assert g.feed(G.Reading(False)) == "Turn slowly."  # and says it the moment they stop, not 8 s later
