"""How a detector and an image-text judge become the brain's finder (sim.judge), with both models faked."""
import numpy as np

from cortex_core.brain.find import Query
from cortex_core.sim import judge as J

RGB = np.zeros((100, 200, 3), np.uint8)


def test_each_box_is_judged_on_its_own_crop_against_the_look_alikes():
    crops, asked = [], []

    def detect(rgb, words):
        return [((0.0, 0.0, 0.5, 1.0), 0.7), ((0.5, 0.0, 1.0, 0.5), 0.3)]

    def score(crop, texts):
        crops.append(crop.shape)
        asked.append(texts)
        return [4.0] + [0.0] * (len(texts) - 1) if len(crops) == 1 else [0.0] + [4.0] * (len(texts) - 1)

    found = J.Finder(detect, score, lambda: RGB)(Query("door"))
    assert [c.box for c in found] == [(0.0, 0.0, 0.5, 1.0), (0.5, 0.0, 1.0, 0.5)]
    assert [c.det for c in found] == [0.7, 0.3]
    assert found[0].judge > 0.9 and found[1].judge < 0.1
    assert crops == [(100, 100, 3), (50, 100, 3)]
    assert asked[0][0] == "a photo of a door." and "a photo of storage drawers." in asked[0]


def test_without_a_judge_only_the_detector_scores():
    found = J.Finder(lambda rgb, words: [((0.0, 0.0, 1.0, 1.0), 0.6)], None, lambda: RGB)(Query("bed"))
    assert found[0].judge is None


def test_no_frame_means_it_could_not_look():
    assert J.Finder(lambda rgb, words: [], None, lambda: None)(Query("door")) is None


def test_a_box_too_thin_to_crop_is_dropped():
    found = J.Finder(lambda rgb, words: [((0.5, 0.5, 0.501, 0.9), 0.6)], lambda c, t: [0.0] * len(t), lambda: RGB)(Query("door"))
    assert found == []
