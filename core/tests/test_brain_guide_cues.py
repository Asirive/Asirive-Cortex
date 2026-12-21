"""What the guide says to a blind user with a cane: short, directional, in steps. The cane already finds the path, so the
words are the broad turn: left, right, ahead, how many steps."""
import re

import pytest

from cortex_core.brain.guide import Guide, Reading

MAX_WORDS = 7


def collect(feed_style):
    """Every sentence the guide says over a search that finds, corrects, gets close and loses the thing."""
    now = [0.0]
    g = Guide("door", clock=lambda: now[0])
    out = [g.start()]

    def step(r=None, box=None, dt=1.0):
        now[0] += dt
        say = g.feed(r) if box is None else g.feed_boxes(box, now[0])
        if say:
            out.append(say)
    for pos in ("left", "left", "centre", "centre", "right", "right", "centre", "centre"):
        step(Reading(True, pos, "mid"), dt=4)
    step(Reading(True, "centre", "near"), dt=4), step(Reading(True, "centre", "near"), dt=4)
    for _ in range(4):
        step(Reading(False), dt=4)
    out += [g.status()]
    return out, g


def test_every_cue_is_short_and_in_steps():
    out, g = collect("lfm")
    for s in out:
        assert len(s.split()) <= MAX_WORDS, s
        assert not re.search(r"\bmet(re|er)s?\b", s, re.I), s
    assert out[0] == "Looking for the door. Turn slowly."


def test_found_and_correction_cues_are_the_bare_direction():
    out, _ = collect("lfm")
    assert "Door on your left." in out
    assert "Straight ahead." in out
    assert any(s == "Door ahead, about 5 steps." for s in out)


def test_losing_it_says_which_way_to_turn_back():
    now = [0.0]
    g = Guide("door", clock=lambda: now[0])
    g.start()
    for _ in range(2):
        now[0] += 1
        g.feed(Reading(True, "left", "mid"))
    said = []
    for _ in range(3):
        now[0] += 4
        said.append(g.feed(Reading(False)))
    assert said[-1] == "Lost the door. Turn left slowly."
    assert g.status() == "Can't see the door. Turn left slowly."


def test_status_while_tracking_is_one_short_line():
    now = [0.0]
    g = Guide("door", clock=lambda: now[0])
    g.start()
    for _ in range(2):
        now[0] += 1
        g.feed(Reading(True, "right", "mid"))
    assert g.status() == "Door on your right. Go slowly."
    assert Guide("bed").status() == "Can't see the bed yet. Turn slowly."


def test_the_box_path_cues_are_short_too():
    now = [0.0]
    g = Guide("door", clock=lambda: now[0])
    out = [g.start()]
    box = (0.4, 0.0, 0.7, 1.0)  # centre, cut off top and bottom: very close
    for i in range(6):
        now[0] = i * 1.0
        s = g.feed_boxes([box], now[0])
        if s:
            out.append(s)
    assert "Very close. Reach out slowly." in out
    assert all(len(s.split()) <= MAX_WORDS for s in out), out
