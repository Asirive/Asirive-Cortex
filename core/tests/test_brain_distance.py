"""Distance from one box, without a distance sensor (brain.distance): two free judges that abstain when they can't see."""
import math

import pytest

from cortex_core.brain import distance as D

CAM = D.Camera(vfov_deg=60.0, height_m=1.4, pitch_deg=0.0)
F = 0.5 / math.tan(math.radians(30))  # focal length in image heights


def box(y1, y2, x1=0.4, x2=0.6):
    return (x1, y1, x2, y2)


def test_floor_contact_from_the_bottom_edge():
    d = 3.0
    v = 0.5 + F * (1.4 / d)  # where the floor 3 m away lands in a level camera
    assert D.floor_contact(box(0.3, v), CAM) == pytest.approx(3.0, rel=0.01)


def test_floor_contact_abstains_when_the_bottom_is_cut_off():
    assert D.floor_contact(box(0.2, 1.0), CAM) is None


def test_floor_contact_abstains_above_the_horizon():
    assert D.floor_contact(box(0.1, 0.45), CAM) is None


def test_floor_contact_needs_the_camera_height_and_tilt():
    assert D.floor_contact(box(0.3, 0.8), D.Camera(vfov_deg=60.0)) is None


def test_known_size_from_the_box_height():
    h = F * 2.0 / 4.0  # a 2 m door 4 m away
    assert D.known_size(box(0.3, 0.3 + h), CAM, "door") == pytest.approx(4.0, rel=0.01)


def test_known_size_abstains_when_cut_off_at_either_edge():
    assert D.known_size(box(0.0, 0.6), CAM, "door") is None
    assert D.known_size(box(0.4, 1.0), CAM, "door") is None


def test_known_size_abstains_for_a_thing_with_no_known_size():
    assert D.known_size(box(0.3, 0.6), CAM, "my keys") is None


def test_arrived_needs_two_judges_close_and_agreeing():
    assert D.arrived([0.6, 0.7])
    assert not D.arrived([0.6])             # one judge never decides
    assert not D.arrived([0.6, 2.5])        # they disagree
    assert not D.arrived([2.0, 2.1])        # agree, but not there
    assert not D.arrived([None, None, 0.5])


def test_best_estimate_is_the_median_or_none():
    assert D.estimate([None, 2.0, 4.0]) == pytest.approx(3.0)
    assert D.estimate([None, None]) is None
