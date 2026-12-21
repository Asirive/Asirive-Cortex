"""Finding any named thing from boxes: the judge hook, and the track that holds the lock (brain.find, brain.guide)."""
from cortex_core.brain import distance as D
from cortex_core.brain import find as F
from cortex_core.brain import guide as G


def C(x1=0.4, y1=0.35, x2=0.6, y2=0.8, det=0.6, judge=0.9):
    return F.Candidate((x1, y1, x2, y2), det, judge)


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def make(target="door", **kw):
    c = Clock()
    g = G.Guide(target, clock=c, **kw)
    g.start()
    return g, c


def run(g, c, frames, step=1.0):
    out = []
    for boxes in frames:
        c.t += step
        out.append(g.feed_boxes(boxes, c.t))
    return out


# ---- the ask
def test_the_ask_becomes_words_and_whether_it_is_personal():
    assert F.parse_query("my blue water bottle") == F.Query("blue water bottle", True)
    assert F.parse_query("the door") == F.Query("door", False)


def test_look_alikes_are_known_for_a_door_and_generic_otherwise():
    assert "storage drawers" in F.lookalikes("door")
    assert F.lookalikes("umbrella")


# ---- detector and judge
def test_both_say_yes_is_a_yes_and_both_say_no_is_a_no():
    assert F.decide(C(det=0.6, judge=0.9)) == "yes"
    assert F.decide(C(det=0.05, judge=0.1)) == "no"


def test_disagreement_goes_to_the_arbiter_and_abstains_without_one():
    c = C(det=0.6, judge=0.1)
    assert F.decide(c) == "unsure"
    assert F.decide(c, lambda _: True) == "yes"
    assert F.decide(c, lambda _: False) == "no"
    assert F.decide(c, lambda _: None) == "unsure"


def test_the_arbiter_is_not_asked_when_they_agree():
    asked = []
    F.verify([C(det=0.6, judge=0.9), C(det=0.05, judge=0.1)], lambda c: asked.append(c))
    assert asked == []


def test_verify_keeps_only_yeses_best_first():
    low, high, no = C(det=0.4, judge=0.6), C(det=0.6, judge=0.95), C(det=0.6, judge=0.0)
    assert F.verify([low, no, high]) == [high.box, low.box]


def test_without_a_judge_the_detector_decides():
    assert F.decide(C(det=0.6, judge=None)) == "yes"
    assert F.decide(C(det=0.05, judge=None)) == "no"


# ---- the track
def test_one_box_is_not_believed_and_two_from_frames_apart_are():
    g, c = make()
    out = run(g, c, [[C().box]])
    assert out == [None] and g.state == "SEARCH"
    assert run(g, c, [[C().box]]) == ["Door ahead."]
    assert g.state == "TRACK"


def test_two_boxes_from_nearly_the_same_moment_count_once():
    g, c = make()
    run(g, c, [[C().box]] * 4, step=0.1)
    assert g.state == "SEARCH"


def test_side_comes_from_the_box():
    g, c = make()
    out = run(g, c, [[C(0.05, 0.3, 0.25, 0.8).box]] * 2)
    assert out[-1] == "Door on your left."
    assert g.beacon()["pan"] < 0


def test_a_box_near_the_boundary_does_not_flip_the_side():
    g, c = make()
    run(g, c, [[C(0.20, 0.3, 0.44, 0.8).box]] * 2)     # centre 0.32: left
    run(g, c, [[C(0.25, 0.3, 0.49, 0.8).box]] * 4, 2)  # centre 0.37: just over the line, still left
    assert g.pos == "left"


def test_another_box_elsewhere_does_not_steal_the_track():
    g, c = make()
    door, decoy = C(0.05, 0.3, 0.25, 0.8).box, C(0.75, 0.3, 0.95, 0.8).box
    run(g, c, [[door]] * 2)
    run(g, c, [[decoy, door]] * 4, 2)
    assert g.pos == "left"


def test_losing_it_is_never_arriving_even_when_it_filled_the_view():
    g, c = make()
    out = run(g, c, [[(0.0, 0.0, 1.0, 1.0)]] * 2 + [[]] * 3, 2)
    assert g.state == "SEARCH" and not g.done
    assert any(s and "Lost the door" in s for s in out)


def test_a_box_cut_off_top_and_bottom_says_reach_out_but_not_arrived():
    g, c = make()
    out = run(g, c, [[(0.3, 0.0, 0.7, 1.0)]] * 5, 2)
    assert any(s == "Very close. Reach out slowly." for s in out)
    assert not g.done


CAM = D.Camera(vfov_deg=60.0, height_m=1.4, pitch_deg=30.0)


def at(metres, height=2.0):
    """The box of an upright thing `metres` away, as CAM sees it."""
    import math
    down = math.radians(CAM.pitch_deg)
    bottom = 0.5 + CAM.focal * math.tan(math.atan(CAM.height_m / metres) - down)
    top = 0.5 + CAM.focal * math.tan(math.atan((CAM.height_m - height) / metres) - down)
    return (0.4, max(top, 0.0), 0.6, min(bottom, 1.0))


def test_drawers_are_the_wrong_height_for_a_door():
    g, c = make(camera=CAM)
    out = run(g, c, [[at(1.5, height=0.8)]] * 4)
    assert g.state == "SEARCH" and not any(s and "Door ahead" in s for s in out)


def test_arrived_when_two_distance_judges_agree():
    g, c = make(camera=CAM, depth=lambda box: 0.9)
    out = run(g, c, [[at(0.9)]] * 4, 2)
    assert "You're at the door." in out and g.done


def test_one_distance_judge_alone_never_says_arrived():
    g, c = make(depth=lambda box: 0.5)
    run(g, c, [[C().box]] * 6, 2)
    assert g.state == "TRACK"


def test_steps_come_from_the_judged_distance():
    g, c = make(camera=CAM, depth=lambda box: 3.0)
    out = run(g, c, [[at(3.0)]] * 5, 3)
    assert any(s == "Door ahead, about 5 steps." for s in out)


def test_standing_at_it_says_close_once_not_every_few_seconds():
    g, c = make()
    out = run(g, c, [[(0.3, 0.0, 0.7, 1.0)]] * 10, 5)
    assert out.count("Very close. Reach out slowly.") == 1
    near = G.Reading(True, "centre", "near")
    g2, c2 = make()
    said = []
    for _ in range(10):
        c2.t += 5
        said.append(g2.feed(near))
    assert said.count("Very close. Reach out slowly.") == 1
