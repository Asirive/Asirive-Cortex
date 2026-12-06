"""Guided search for an object ("guide me to the door"): the state machine code owns; the model only reads the camera.

    g = Guide("door")
    say(g.start())                      # "Okay. Turn slowly from left to right."
    every view:  say(g.feed(parse_reading(model_answer_to(look_prompt("door")))))   # a sentence, or None
    g.beacon()                          # {"pan": -0.8..0.8, "rate_hz": 1..4} once found, else None (V3's audio beacon)

States: SEARCH (not found: ask the user to turn) -> TRACK (found: say which side, correct, count steps) -> REACHED.
A 2B model answers one fixed question per frame (SEEN / POS / DIST), and nothing is believed on one frame: a find, a
side change and a loss each need agreeing frames. Speech is rate limited (V3 spoke at most every 3-5 s). The model
never plans the steps; it cannot, reliably.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Callable

CONFIRM_N = 2          # agreeing frames to believe a find, a side change, or being there
LOST_N = 3             # frames in a row without the target before it counts as lost
MIN_GAP_S = 3.0        # least time between two spoken updates (V3: 3-5 s)
REPEAT_S = 4.0         # a correction or a distance is repeated no sooner than this
SEARCH_REPEAT_S = 8.0  # while searching, the "turn slowly" prompt is repeated this often
STEPS = {"near": 2, "mid": 5, "far": 10}
RATE_HZ = {"near": 4.0, "mid": 2.0, "far": 1.0}
PAN = {"left": -0.8, "centre": 0.0, "right": 0.8}
SEARCH_SAY = "Turn slowly from left to right."


@dataclass(frozen=True)
class Reading:
    seen: bool
    pos: str | None = None   # left | centre | right
    dist: str | None = None  # near | mid | far


def look_prompt(target: str) -> str:
    """The one constrained question put to the model on a frame."""
    return (f"Look at the image. Is there a {target} in view? Answer only in this exact format, nothing else:\n"
            f"SEEN: yes or no; POS: left or centre or right; DIST: near or mid or far\n"
            f"POS is where the {target} is in the picture. DIST is how far: near = within about 2 steps, "
            f"far = about 8 steps or more. If you cannot see a {target}, answer: SEEN: no")


_SEEN = re.compile(r"seen\s*[:=]\s*(yes|no)", re.I)
_POS = re.compile(r"pos\s*[:=]\s*(left|right|centre|center|middle|ahead|front)", re.I)
_DIST = re.compile(r"dist\s*[:=]\s*(near|mid|far)", re.I)


def parse_reading(text: str) -> Reading | None:
    """The model's answer, or None when it is not in the format (a rambling answer is no answer)."""
    m = _SEEN.search(text or "")
    if not m:
        return None
    if m.group(1).lower() == "no":
        return Reading(False)
    p = _POS.search(text)
    if not p:
        return None
    pos = p.group(1).lower()
    pos = pos if pos in ("left", "right") else "centre"
    d = _DIST.search(text)
    return Reading(True, pos, d.group(1).lower() if d else "mid")


class Guide:
    def __init__(self, target: str, clock: Callable[[], float] = time.monotonic):
        self.target = target.strip().lower() or "door"
        self.clock = clock
        self.state = "SEARCH"
        self.pos: str | None = None
        self.dist: str | None = None
        self._cand: str | None = None
        self._cand_n = 0
        self._miss = 0
        self._near_n = 0
        self._last_say = float("-inf")
        self._last_search_say = float("-inf")

    @property
    def done(self) -> bool:
        return self.state == "REACHED"

    @property
    def name(self) -> str:
        return f"the {self.target}"

    def _cap(self) -> str:
        return self.target[:1].upper() + self.target[1:]

    def _said(self, text: str, search: bool = False) -> str:
        now = self.clock()
        self._last_say = now
        if search:
            self._last_search_say = now
        return text

    def start(self) -> str:
        self.state = "SEARCH"
        return self._said(f"Okay, looking for {self.name}. {SEARCH_SAY}", search=True)

    # ------------------------------------------------------------------ one reading
    def feed(self, r: Reading | None) -> str | None:
        """A reading of the newest frame (None: unreadable or cut short, which changes nothing). Returns what to say."""
        if r is None or self.done:
            return None
        return self._search(r) if self.state == "SEARCH" else self._track(r)

    def _search(self, r: Reading) -> str | None:
        if r.seen:
            self._cand_n = self._cand_n + 1 if self._cand == r.pos else 1
            self._cand = r.pos
            if self._cand_n >= CONFIRM_N:
                self.state, self.pos, self.dist = "TRACK", r.pos, r.dist
                self._cand, self._cand_n, self._miss, self._near_n = None, 0, 0, 0
                where = "ahead" if r.pos == "centre" else f"to your {r.pos}"
                return self._said(f"The {self.target} is {where}.")
            return None
        self._cand, self._cand_n = None, 0
        if self.clock() - self._last_search_say >= SEARCH_REPEAT_S:
            return self._said(SEARCH_SAY, search=True)
        return None

    def _track(self, r: Reading) -> str | None:
        now = self.clock()
        if not r.seen:
            self._miss += 1
            if self._miss < LOST_N:
                return None
            if self.dist == "near":  # it filled the view and went out of it: the user is at it
                self.state = "REACHED"
                return self._said(f"You should be at {self.name}. Reach out in front of you.")
            self.state, self.pos, self.dist = "SEARCH", None, None
            self._cand, self._cand_n = None, 0
            return self._said(f"I lost {self.name}. {SEARCH_SAY}", search=True)
        self._miss = 0
        self.dist = r.dist
        changed = False
        if r.pos == self.pos:
            self._cand, self._cand_n = None, 0
        else:
            self._cand_n = self._cand_n + 1 if self._cand == r.pos else 1
            self._cand = r.pos
            if self._cand_n >= CONFIRM_N:
                self.pos, changed = r.pos, True
                self._cand, self._cand_n = None, 0
        self._near_n = self._near_n + 1 if (self.pos == "centre" and r.dist == "near") else 0
        if self._near_n >= CONFIRM_N:
            self.state = "REACHED"
            return self._said(f"You're at {self.name}.")
        gap = now - self._last_say
        if changed and gap >= MIN_GAP_S:
            return self._said("Straight ahead." if self.pos == "centre" else f"A bit more {self.pos}.")
        if gap >= REPEAT_S:
            if self.pos == "centre":
                return self._said(f"{self._cap()} ahead, about {STEPS.get(r.dist or 'mid', 5)} steps.")
            return self._said(f"A bit more {self.pos}.")
        return None

    # ------------------------------------------------------------------ the beacon
    def beacon(self) -> dict | None:
        """V3's audio beacon, as numbers: where to pan the ping and how fast. None until the target is found."""
        if self.state != "TRACK" or self.pos is None:
            return None
        return {"pan": PAN[self.pos], "rate_hz": RATE_HZ.get(self.dist or "mid", 2.0)}
