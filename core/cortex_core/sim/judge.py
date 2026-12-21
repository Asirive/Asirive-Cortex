"""The simulator's finder: an open-vocabulary detector (YOLOE or YOLO-World) boxes the user's words, SigLIP2 scores
each crop against them and their look-alikes. Weights live outside git, in one folder:

    yoloe-26s-seg.pt, mobileclip2_b.ts, yolov8s-worldv2.pt, ViT-B-32.pt, siglip2-base-patch16-224/

The model libraries are imported only when a model is built, so the brain and its tests run without them.
YOLOE, YOLO-World and Ultralytics are AGPL-3.0: for testing, not for a closed product."""
from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from cortex_core.brain import find as F

MIN_CONF = 0.05   # boxes below this are not even candidates
MIN_PX = 8
MAX_BOXES = 5

Detect = Callable[[np.ndarray, str], list]            # (rgb, words) -> [(box as fractions, score)]
Score = Callable[[np.ndarray, list], list]            # (crop, texts) -> one logit per text


def phrase(words: str) -> str:
    article = "" if words.startswith(("a ", "an ")) or words.endswith("s") else "an " if words[0] in "aeiou" else "a "
    return f"a photo of {article}{words}."


class Finder:
    """finder(query) -> [find.Candidate], or None when there is no frame."""

    def __init__(self, detect: Detect, score: Optional[Score], frame: Callable[[], Optional[np.ndarray]]):
        self.detect, self.score, self.frame = detect, score, frame

    def __call__(self, query: F.Query) -> Optional[list[F.Candidate]]:
        rgb = self.frame()
        if rgb is None:
            return None
        h, w = rgb.shape[:2]
        found = []
        for box, det in self.detect(rgb, query.words)[:MAX_BOXES]:
            x1, y1, x2, y2 = (round(box[0] * w), round(box[1] * h), round(box[2] * w), round(box[3] * h))
            if x2 - x1 < MIN_PX or y2 - y1 < MIN_PX:
                continue
            judge = None
            if self.score is not None:
                texts = [phrase(t.removeprefix("a ").removeprefix("an ")) for t in (query.words, *F.lookalikes(query.words))]
                logits = self.score(rgb[y1:y2, x1:x2], texts)
                top = max(logits)
                judge = math.exp(logits[0] - top) / sum(math.exp(v - top) for v in logits)
            found.append(F.Candidate(tuple(box), det, judge))
        return found


def _offline(folder: Path) -> None:
    """Ultralytics must not fetch or install anything by itself: every file was put there on purpose."""
    os.environ.update(YOLO_OFFLINE="True", YOLO_AUTOINSTALL="False", YOLO_CONFIG_DIR=str(folder / "ultralytics"),
                      HF_HUB_OFFLINE="1")


def detector(folder: Path, kind: str = "yoloe", device: str = "cpu") -> Detect:
    _offline(folder)
    from ultralytics import YOLOE, YOLOWorld, settings
    settings.update({"sync": False, "weights_dir": str(folder)})
    os.chdir(folder)  # the text encoders are looked for beside the weights
    if kind == "yoloe":
        model = YOLOE(str(folder / "yoloe-26s-seg.pt"))
    else:
        cache = folder / "clip" / "ViT-B-32.pt"  # where Ultralytics looks (weights_dir/clip): without it, it downloads
        if not cache.exists():
            cache.parent.mkdir(parents=True, exist_ok=True)
            os.link(folder / "ViT-B-32.pt", cache)
        model = YOLOWorld(str(folder / "yolov8s-worldv2.pt"))
    now: list = [None]

    def detect(rgb: np.ndarray, words: str) -> list:
        if now[0] != words:
            model.set_classes([words])
            model.predictor = None
            now[0] = words
        r = model.predict(rgb[:, :, ::-1].copy(), conf=MIN_CONF, device=device, verbose=False)[0]  # it expects BGR
        boxes = [(tuple(float(v) for v in b), float(c)) for b, c in zip(r.boxes.xyxyn, r.boxes.conf)]
        return sorted(boxes, key=lambda x: -x[1])

    return detect


def scorer(folder: Path, device: str = "cpu") -> Score:
    _offline(folder)
    import torch
    from transformers import AutoModel, AutoProcessor
    path = folder / "siglip2-base-patch16-224"
    model = AutoModel.from_pretrained(path).eval().to(device)
    proc = AutoProcessor.from_pretrained(path)
    texts_seen: dict = {}  # a text is encoded once per ask

    def score(crop: np.ndarray, texts: list) -> list:
        key = tuple(texts)
        with torch.no_grad():
            if key not in texts_seen:
                t = proc(text=list(texts), padding="max_length", max_length=64, truncation=True, return_tensors="pt")
                e = model.get_text_features(**t.to(device))
                e = getattr(e, "pooler_output", e)
                texts_seen[key] = e / e.norm(dim=-1, keepdim=True)
            px = proc(images=np.ascontiguousarray(crop), return_tensors="pt").to(device)
            v = model.get_image_features(**px)
            v = getattr(v, "pooler_output", v)
            v = v / v.norm(dim=-1, keepdim=True)
            logits = (v @ texts_seen[key].T)[0] * model.logit_scale.exp() + model.logit_bias
        return logits.tolist()

    return score
