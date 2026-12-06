"""Spatial benchmark: dataset is well formed, answers are parsed and scored as documented. No model, no images."""
import json
import re
from pathlib import Path

from cortex_core.brain import spatial_eval as S


def test_dataset_is_consistent():
    qs, imgs = S.load_questions(), S.load_images()
    ids = [q["id"] for q in qs]
    assert len(ids) == len(set(ids))
    for q in qs:
        assert q["image"] in imgs, q["id"]
        assert q["type"] in ("choice", "count", "text")
        assert q["difficulty"] in ("easy", "medium", "hard")
        if q["type"] == "choice":
            assert q["answer"] in q["choices"] and len(set(q["choices"])) == len(q["choices"]), q["id"]
        elif q["type"] == "count":
            assert isinstance(q["answer"], int)
        else:
            assert re.search(q["accept"], q["answer"].lower()), q["id"]
    for m in imgs.values():
        assert m["license"].startswith("CC"), m["id"]
        assert m["author"] and m["commons_page"].startswith("https://commons.wikimedia.org/")
        assert re.fullmatch(r"[0-9a-f]{64}", m["sha256"])
    assert {q["image"] for q in qs} == set(imgs)


def test_choice_parsing():
    q = {"type": "choice", "choices": ["left", "right"], "answer": "left"}
    assert S.score(q, "The sign is on the left, not the right.")["ok"]
    assert not S.score(q, "Right.")["ok"]
    assert S.score(q, "nothing useful")["got"] is None
    q2 = {"type": "choice", "choices": ["left and ahead", "left", "ahead"], "answer": "left and ahead"}
    assert S.score(q2, "Left and ahead")["ok"]
    assert S.score({"type": "choice", "choices": ["yes", "no"], "answer": "no"}, "No, I cannot see any.")["ok"]
    # word boundaries: "leftover" is not "left"
    assert S.score(q, "leftover")["got"] is None


def test_count_and_text():
    c = {"type": "count", "answer": 3}
    assert S.score(c, "3")["ok"] and S.score(c, "There are three.")["ok"]
    assert not S.score(c, "4")["ok"] and S.score(c, "4")["near"]
    assert S.parse_count("none") is None
    t = {"type": "text", "accept": r"dismount", "answer": "x"}
    assert S.score(t, "Dismount and Push")["ok"] and not S.score(t, "No cycling")["ok"]


def test_mirror():
    qs = S.load_questions()
    m = [q for q in qs if S.mirrorable(q)]
    assert len(m) > 30 and all(q["category"] != "sign_reading" for q in m)
    assert S.mirrored_answer({"answer": "left"}) == "right"


def test_prompt_and_aggregate():
    q = {"type": "choice", "question": "Q?", "choices": ["a", "b"]}
    assert "exactly one of: a, b" in S.prompt_text(q)
    rows = [{"k": "x", "ok": True, "chance": 0.5}, {"k": "x", "ok": False, "chance": 0.5}]
    assert S.aggregate(rows, "k")["x"] == {"n": 2, "ok": 1, "acc": 0.5, "chance": 0.5}


def test_prepare_image_box_is_16_9(tmp_path):
    from PIL import Image
    import io
    p = tmp_path / "a.jpg"
    Image.new("RGB", (960, 720), (200, 10, 10)).save(p)
    assert Image.open(io.BytesIO(S.prepare_image(p, "box"))).size == (480, 270)
    assert Image.open(io.BytesIO(S.prepare_image(p, "full"))).size == (960, 720)
    px = Image.open(io.BytesIO(S.prepare_image(p, "blank"))).getpixel((5, 5))
    assert abs(px[0] - 128) < 6


def test_flip_consistency():
    full = {"rows": [{"id": "a", "ok": True}, {"id": "b", "ok": True}, {"id": "c", "ok": False}]}
    mirror = {"rows": [{"id": "a", "ok": True}, {"id": "b", "ok": False}, {"id": "c", "ok": True}]}
    f = S.flip_consistency(full, mirror)
    assert f["n"] == 3 and f["both"] == 1 / 3 and f["photo"] == 2 / 3
