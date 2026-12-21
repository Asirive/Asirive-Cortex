"""Finding any named thing: a detector proposes boxes for the user's words, a judge says yes or no to each, and an
arbiter (the big model, on a crop) is asked only when those two disagree. Nothing agreeing means no answer.

The detector and the judge are whatever the caller plugs in: `finder(query) -> [Candidate] | None`."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from cortex_core.brain.distance import Box

DET_YES = 0.25    # the detector's own score
JUDGE_YES = 0.5   # the judge's share for the target against its look-alikes
LOOKALIKES = {
    "door": ("a cupboard", "storage drawers", "a window", "a wall"),
    "bed": ("a sofa", "a table", "a chair", "a floor"),
    "chair": ("a bed", "a table", "a bag"),
}
OTHERS = ("a wall", "a piece of furniture", "a floor")


@dataclass(frozen=True)
class Query:
    words: str
    personal: bool = False  # "my keys": any keys will not do


@dataclass(frozen=True)
class Candidate:
    box: Box
    det: float
    judge: Optional[float] = None


Arbiter = Callable[[Candidate], Optional[bool]]


def parse_query(target: str) -> Query:
    words = target.lower().split()
    personal = bool(words) and words[0] == "my"
    if words and words[0] in ("my", "the", "a", "an"):
        words = words[1:]
    return Query(" ".join(words) or "door", personal)


def lookalikes(words: str) -> tuple[str, ...]:
    return next((LOOKALIKES[w] for w in words.split() if w in LOOKALIKES), OTHERS)


def decide(c: Candidate, arbiter: Optional[Arbiter] = None) -> str:
    """"yes", "no" or "unsure"."""
    det = c.det >= DET_YES
    if c.judge is None or (c.judge >= JUDGE_YES) == det:
        return "yes" if det else "no"
    answer = arbiter(c) if arbiter is not None else None
    return "unsure" if answer is None else ("yes" if answer else "no")


def verify(candidates: list[Candidate], arbiter: Optional[Arbiter] = None) -> list[Box]:
    """The boxes that are the thing, best first."""
    ranked = sorted(candidates, key=lambda c: (c.judge if c.judge is not None else c.det, c.det), reverse=True)
    return [c.box for c in ranked if decide(c, arbiter) == "yes"]
