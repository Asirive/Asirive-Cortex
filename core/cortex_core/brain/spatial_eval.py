"""Spatial understanding benchmark on real Singapore scenes, for the box's vision model (LFM3-Omni-2B Q4_0).

    python -m cortex_core.brain.spatial_eval fetch --out DIR                 # download the images (not in git)
    python -m cortex_core.brain.spatial_eval run --llama-server URL --images DIR --report OUT.json [--condition C]
    python -m cortex_core.brain.spatial_eval summary OUT.json [--failures N]
    python -m cortex_core.brain.spatial_eval flip full.json mirror.json

Data: brain/data/spatial_bench/{questions.json, images.json}; method, tag schema and scoring: that folder's README.md.
The server is the same one the PC simulation uses: llama-server (tag b12679) with the model and its mmproj, no chat
template, the engine's prompt layout sent raw to /completion with the media marker read from /props
(sim/engine.py does the same). Temperature 0. This measures what the vision model answers about a picture; it is not
the tool-call gate (tool_eval) and it says nothing about the NPU path or the box's speed.

Conditions (--condition): full (the stored 960 px photo), box (centre-cropped to 16:9 and shrunk to 480x270 like the
simulation's camera), blank (a grey image of the same size: what the model answers from the wording alone),
mirror (the photo flipped left-right; only left/right questions that need no reading, answers swapped).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import re
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Optional

DATA = Path(__file__).parent / "data" / "spatial_bench"
QUESTIONS = DATA / "questions.json"
IMAGES = DATA / "images.json"
UA = "cortex-spatial-bench/0.1 (open research benchmark; github.com/Asirive/Asirive-Cortex)"
MARKER = "<__media__>"
TURN_END = "<|im_end|>\n"
OPEN = "<|im_end|>\n<|im_start|>assistant\n<think></think>"
BAN_SPEECH = ["<|audio_start|>", "<|mixed_start|>"]
SYSTEM = ("You are the eyes of a blind person walking in Singapore. Look at the picture and answer the question about "
          "it. Left and right are as seen from the camera, which is where the person stands. Answer as briefly as "
          "asked and nothing else.")
CONDITIONS = ("full", "box", "blank", "mirror")
NUMBER_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen".split())}


def load_questions(path: Path = QUESTIONS) -> list[dict]:
    return json.loads(Path(path).read_text())["questions"]


def load_images(path: Path = IMAGES) -> dict[str, dict]:
    return {i["id"]: i for i in json.loads(Path(path).read_text())["images"]}


def prompt_text(q: dict) -> str:
    """The user's words after the picture: the question and a one-line answer format."""
    if q["type"] == "choice":
        return f"{q['question']}\nAnswer with exactly one of: {', '.join(q['choices'])}."
    if q["type"] == "count":
        return f"{q['question']}\nAnswer with a single number."
    return f"{q['question']}\nAnswer in a few words."


def max_tokens(q: dict) -> int:
    return {"choice": 16, "count": 8, "text": 32}[q["type"]]


# ---------------------------------------------------------------------------------------------------- scoring
def _first_choice(reply: str, choices: list[str]) -> Optional[str]:
    """The choice the reply names first (word boundaries; on a tie at the same place the longer choice wins)."""
    low = reply.lower()
    best: Optional[tuple[int, int, str]] = None
    for c in choices:
        m = re.search(r"(?<![a-z])" + re.escape(c.lower()) + r"(?![a-z])", low)
        if m and (best is None or (m.start(), -len(c)) < (best[0], -best[1])):
            best = (m.start(), len(c), c)
    return best[2] if best else None


def parse_count(reply: str) -> Optional[int]:
    """The first whole number in the reply, digits or a number word; None if there is none."""
    low = reply.lower()
    best: Optional[tuple[int, int]] = None
    for m in re.finditer(r"\d+", low):
        best = (m.start(), int(m.group()))
        break
    for w, v in NUMBER_WORDS.items():
        m = re.search(r"(?<![a-z])" + w + r"(?![a-z])", low)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), v)
    return best[1] if best else None


def score(q: dict, reply: str, answer: Optional[str] = None) -> dict:
    """One verdict: {"ok": bool, "got": parsed answer or None}. `answer` overrides q["answer"] (mirror condition)."""
    want = q["answer"] if answer is None else answer
    if q["type"] == "choice":
        got = _first_choice(reply, q["choices"])
        return {"ok": got is not None and got.lower() == str(want).lower(), "got": got}
    if q["type"] == "count":
        got = parse_count(reply)
        return {"ok": got == want, "got": got, "near": got is not None and abs(got - want) <= 1}
    ok = re.search(q["accept"], reply.lower()) is not None
    return {"ok": ok, "got": reply.strip()[:60]}


def chance(q: dict) -> float:
    """The accuracy of picking at random: 1/choices for a choice, 0 for text, 1/6 for counts (the model's usual range)."""
    if q["type"] == "choice":
        return 1.0 / len(q["choices"])
    return 1 / 6 if q["type"] == "count" else 0.0


def mirrorable(q: dict) -> bool:
    """Left/right questions that do not need reading: flipping the photo swaps the answer."""
    return q["type"] == "choice" and q["choices"] == ["left", "right"] and q["category"] != "sign_reading"


def mirrored_answer(q: dict) -> str:
    return "right" if q["answer"] == "left" else "left"


def aggregate(rows: list[dict], key: str) -> dict[str, dict]:
    """Accuracy per value of `key` (category, difficulty, place, type): {value: {n, ok, acc, chance}}."""
    acc: dict[str, list] = defaultdict(lambda: [0, 0, 0.0])
    for r in rows:
        a = acc[r[key]]
        a[0] += 1
        a[1] += 1 if r["ok"] else 0
        a[2] += r["chance"]
    return {k: {"n": n, "ok": ok, "acc": ok / n, "chance": ch / n} for k, (n, ok, ch) in sorted(acc.items())}


# ---------------------------------------------------------------------------------------------------- images
def prepare_image(path: Path, condition: str) -> bytes:
    """The JPEG bytes sent to the server for a condition."""
    from PIL import Image, ImageOps

    im = Image.open(path).convert("RGB")
    if condition == "mirror":
        im = ImageOps.mirror(im)
    elif condition == "box":
        w, h = im.size
        th = int(w * 9 / 16)
        if th <= h:  # centre-crop to 16:9
            top = (h - th) // 2
            im = im.crop((0, top, w, top + th))
        else:
            tw = int(h * 16 / 9)
            left = (w - tw) // 2
            im = im.crop((left, 0, left + tw, h))
        im = im.resize((480, 270), Image.LANCZOS)
    elif condition == "blank":
        im = Image.new("RGB", im.size, (128, 128, 128))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fetch(out: Path, images: Optional[dict] = None, pause: float = 1.0) -> int:
    """Download every image in images.json to `out`, check its sha256 (a mismatch is a warning: Commons may have
    re-rendered the thumbnail; the licence and author stay valid). Returns the number of problems."""
    images = images or load_images()
    out.mkdir(parents=True, exist_ok=True)
    problems = 0
    for sid, m in images.items():
        dst = out / m["file"]
        if dst.exists() and sha256(dst) == m["sha256"]:
            continue
        for attempt in range(8):
            try:
                req = urllib.request.Request(m["fetch_url"], headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=60) as r:
                    dst.write_bytes(r.read())
                break
            except Exception as e:  # 429 from Commons: back off
                wait = 15 * (attempt + 1)
                print(f"{sid}: {e}; retrying in {wait}s", file=sys.stderr)
                time.sleep(wait)
        else:
            print(f"{sid}: gave up", file=sys.stderr)
            problems += 1
            continue
        if sha256(dst) != m["sha256"]:
            print(f"{sid}: checksum differs from the manifest (re-rendered thumbnail?)", file=sys.stderr)
            problems += 1
        time.sleep(pause)
    return problems


# ---------------------------------------------------------------------------------------------------- the model
class Server:
    def __init__(self, url: str):
        self.url = url.rstrip("/")
        with urllib.request.urlopen(self.url + "/props", timeout=10) as r:
            props = json.loads(r.read())
        if not props.get("modalities", {}).get("vision"):
            raise RuntimeError("llama-server was started without --mmproj: no vision")
        self.marker = props.get("media_marker") or MARKER

    def ask(self, jpeg: bytes, user_text: str, n_predict: int, system: str = SYSTEM) -> str:
        prompt = (f"<|im_start|>system\n{system}{TURN_END}<|im_start|>user\n{self.marker}\n{user_text}{OPEN}")
        body = {"prompt": {"prompt_string": prompt, "multimodal_data": [base64.b64encode(jpeg).decode()]},
                "n_predict": n_predict, "temperature": 0, "cache_prompt": True,
                "logit_bias": [[t, False] for t in BAN_SPEECH]}
        req = urllib.request.Request(self.url + "/completion", data=json.dumps(body).encode(),
                                     headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read()).get("content", "")


def run(server: Server, images_dir: Path, condition: str = "full", questions: Optional[list[dict]] = None,
        limit: Optional[int] = None, every: int = 1, log=print) -> dict:
    """Ask every question about its image under a condition; returns the report dict."""
    questions = questions if questions is not None else load_questions()
    if condition == "mirror":
        questions = [q for q in questions if mirrorable(q)]
    if every > 1:
        questions = questions[::every]
    if limit:
        questions = questions[:limit]
    rows: list[dict] = []
    cache: dict[str, bytes] = {}
    t0 = time.time()
    for i, q in enumerate(questions, 1):
        if q["image"] not in cache:
            cache = {q["image"]: prepare_image(images_dir / f"{q['image']}.jpg", condition)}
        reply = server.ask(cache[q["image"]], prompt_text(q), max_tokens(q))
        v = score(q, reply, mirrored_answer(q) if condition == "mirror" else None)
        rows.append({"id": q["id"], "image": q["image"], "category": q["category"], "difficulty": q["difficulty"],
                     "place": q["place"], "type": q["type"], "question": q["question"],
                     "answer": mirrored_answer(q) if condition == "mirror" else q["answer"],
                     "reply": reply.strip(), "got": v["got"], "ok": v["ok"], "near": v.get("near"),
                     "chance": chance(q)})
        if i % 20 == 0:
            log(f"  {i}/{len(questions)} ({time.time() - t0:.0f}s)")
    return report(rows, condition)


def report(rows: list[dict], condition: str) -> dict:
    n = len(rows)
    ok = sum(r["ok"] for r in rows)
    return {"condition": condition, "n": n, "ok": ok, "acc": ok / n if n else 0.0,
            "chance": sum(r["chance"] for r in rows) / n if n else 0.0,
            "by_category": aggregate(rows, "category"), "by_difficulty": aggregate(rows, "difficulty"),
            "by_place": aggregate(rows, "place"), "by_type": aggregate(rows, "type"), "rows": rows}


def flip_consistency(full: dict, mirror: dict) -> dict:
    """On the left/right questions asked in both runs: correct on the photo, on its mirror image, and on both.
    A model that always says "left" is right on half of each and on both for none of them."""
    a = {r["id"]: r["ok"] for r in full["rows"]}
    pairs = [(a[r["id"]], r["ok"]) for r in mirror["rows"] if r["id"] in a]
    n = len(pairs)
    return {"n": n, "photo": sum(p for p, _ in pairs) / n if n else 0.0, "mirror": sum(m for _, m in pairs) / n if n else 0.0,
            "both": sum(p and m for p, m in pairs) / n if n else 0.0}


def markdown(rep: dict, failures: int = 0) -> str:
    out = [f"### Condition `{rep['condition']}`: {rep['ok']}/{rep['n']} = {rep['acc']:.1%} "
           f"(random guessing ≈ {rep['chance']:.1%})", ""]
    for title, key in (("Category", "by_category"), ("Difficulty", "by_difficulty"), ("Place", "by_place"),
                       ("Answer type", "by_type")):
        out += [f"| {title} | n | correct | accuracy | chance |", "|---|---:|---:|---:|---:|"]
        out += [f"| {k} | {v['n']} | {v['ok']} | {v['acc']:.0%} | {v['chance']:.0%} |" for k, v in rep[key].items()]
        out.append("")
    if failures:
        out.append("Failures:")
        out += [f"- `{r['id']}` {r['question']} want **{r['answer']}**, model said “{r['reply'][:80]}”"
                for r in [r for r in rep["rows"] if not r["ok"]][:failures]]
    return "\n".join(out)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="spatial_eval")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--out", required=True)
    r = sub.add_parser("run")
    r.add_argument("--llama-server", required=True)
    r.add_argument("--images", required=True)
    r.add_argument("--report", required=True)
    r.add_argument("--condition", choices=CONDITIONS, default="full")
    r.add_argument("--limit", type=int)
    r.add_argument("--every", type=int, default=1, help="ask every Nth question only (a cheaper control run)")
    c = sub.add_parser("flip", help="flip consistency from a full and a mirror report")
    c.add_argument("full")
    c.add_argument("mirror")
    s = sub.add_parser("summary")
    s.add_argument("report")
    s.add_argument("--failures", type=int, default=0)
    a = ap.parse_args(argv)
    if a.cmd == "fetch":
        return 1 if fetch(Path(a.out)) else 0
    if a.cmd == "run":
        rep = run(Server(a.llama_server), Path(a.images), a.condition, limit=a.limit, every=a.every)
        Path(a.report).write_text(json.dumps(rep, indent=1))
        print(markdown(rep))
        return 0
    if a.cmd == "flip":
        print(json.dumps(flip_consistency(json.loads(Path(a.full).read_text()), json.loads(Path(a.mirror).read_text()))))
        return 0
    print(markdown(json.loads(Path(a.report).read_text()), a.failures))
    return 0


if __name__ == "__main__":
    sys.exit(main())
