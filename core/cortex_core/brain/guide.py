"""Guided search for an object ("guide me to the door"): the state machine code owns; the model only reads the camera.

    g = Guide("door")
    say(g.start())                      # "Looking for the door. Turn slowly."
    every view:  say(g.feed(parse_reading(model_answer_to(look_prompt("door")))))   # a sentence, or None
    g.beacon()                          # {"pan": -0.8..0.8, "rate_hz": 1..4} once found, else None (V3's audio beacon)

States: SEARCH (not found: ask the user to turn) -> TRACK (found: say which side, correct, count steps) -> REACHED.
Two ways in: feed() takes the model's SEEN / POS / DIST answer, and can never say arrived (a 2B model says "near" from
across the room); feed_boxes() takes verified boxes (brain.find) and says arrived only when two distance judges agree.
Losing sight of the thing is never arriving.
A 2B model answers one fixed question per frame (SEEN / POS / DIST), and nothing is believed on one frame: a find, a
side change and a loss each need agreeing frames. Speech is rate limited (V3 spoke at most every 3-5 s). The model
never plans the steps; it cannot, reliably.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

from cortex_core.brain import distance as D

CONFIRM_N = 2          # agreeing frames to believe a find, a side change, or being there
LOST_N = 3             # frames in a row without the target before it counts as lost
MIN_GAP_S = 3.0        # least time between two spoken updates (V3: 3-5 s)
REPEAT_S = 4.0         # a correction or a distance is repeated no sooner than this
SEARCH_REPEAT_S = 8.0  # while searching, the "turn slowly" prompt is repeated this often
STEPS = {"near": 2, "mid": 5, "far": 10}
RATE_HZ = {"near": 4.0, "mid": 2.0, "far": 1.0}
PAN = {"left": -0.8, "centre": 0.0, "right": 0.8}
SEARCH_SAY = "Turn slowly."
CLOSE_SAY = "Very close. Reach out slowly."  # never "you are there": only two agreeing distance judges say that

HIT_GAP_S = 0.5        # two boxes closer in time than this are one sighting
SAME_BOX = 0.3         # a box whose centre moved further than this (of the frame width) is another thing
SIDE_AT = 0.35         # a box centre left of this is left, right of 1 - this is right
SIDE_HYST = 0.05       # and must cross the line by this much to change side
STEP_M = 0.6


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
    def __init__(self, target: str, clock: Callable[[], float] = time.monotonic, camera: Optional[D.Camera] = None,
                 depth: Optional[Callable[[D.Box], Optional[float]]] = None,
                 hold: Callable[[], bool] = lambda: False):
        """camera: for floor-contact and known-size distance; depth: metres to a box, from a depth model;
        hold: true while the user is speaking: a repeated "turn slowly" waits for them (the mic is off while Cortex talks)."""
        self.camera, self.depth, self.hold = camera, depth, hold
        self.box: Optional[D.Box] = None
        self.metres: Optional[float] = None
        self._hits = 0
        self._hit_t = float("-inf")
        self._arrive_n = 0
        self._told_close = False  # "reach out" is said once per approach
        self.target = target.strip().lower() or "door"
        self.clock = clock
        self.state = "SEARCH"
        self.pos: str | None = None
        self.dist: str | None = None
        self.was: str | None = None   # the side it was on when last seen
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
        return self._said(f"Looking for {self.name}. {SEARCH_SAY}", search=True)

    # ------------------------------------------------------------------ one reading
    def feed(self, r: Reading | None) -> str | None:
        """A reading of the newest frame (None: unreadable or cut short, which changes nothing). Returns what to say."""
        if r is None or self.done:
            return None
        return self._search(r) if self.state == "SEARCH" else self._track(r)

    def _search(self, r: Reading) -> str | None:
        if r.seen:
            self._cand_n += 1
            if self._cand_n >= CONFIRM_N:
                self.state, self.pos, self.dist = "TRACK", r.pos, r.dist
                self._cand, self._cand_n, self._miss, self._near_n = None, 0, 0, 0
                return self._found()
            return None
        self._cand_n = 0
        return self._repeat_search()

    def _repeat_search(self) -> str | None:
        if self.clock() - self._last_search_say >= SEARCH_REPEAT_S and not self.hold():
            return self._said(SEARCH_SAY, search=True)
        return None

    def _track(self, r: Reading) -> str | None:
        now = self.clock()
        if not r.seen:
            self._miss += 1
            if self._miss < LOST_N:
                return None
            return self._lose()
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
        gap = now - self._last_say
        if not self._near_n:
            self._told_close = False
        elif self._near_n >= CONFIRM_N:  # nothing more to say while they stand at it
            if self._told_close or gap < REPEAT_S:
                return None
            self._told_close = True
            return self._said(CLOSE_SAY)
        if changed and gap >= MIN_GAP_S:
            return self._said("Straight ahead." if self.pos == "centre" else f"A bit {self.pos}.")
        if gap >= REPEAT_S:
            if self.pos == "centre":
                return self._said(f"{self._cap()} ahead, about {STEPS.get(r.dist or 'mid', 5)} steps.")
            return self._said(f"A bit {self.pos}.")
        return None

    def _found(self) -> str:
        return self._said(f"{self._cap()} {_where(self.pos)}.")

    def _lose(self) -> str:
        self.was = self.pos
        self.state, self.pos, self.dist, self.box, self.metres = "SEARCH", None, None, None, None
        self._cand, self._cand_n, self._hits, self._miss, self._arrive_n = None, 0, 0, 0, 0
        self._told_close = False
        return self._said(f"Lost {self.name}. {self._turn_back()}", search=True)

    def _turn_back(self) -> str:
        return f"Turn {self.was} slowly." if self.was in ("left", "right") else SEARCH_SAY

    def status(self) -> str:
        """The answer to "where is it / am I there?": what the looks show now. It never says arrived."""
        if self.state != "TRACK" or self.pos is None:
            return f"Can't see {self.name}{' yet' if self.was is None else ''}. {self._turn_back()}"
        if self.metres is None:
            return f"{self._cap()} {_where(self.pos)}. Go slowly."
        return f"{self._cap()} {_where(self.pos)}, about {max(1, round(self.metres / STEP_M))} steps."

    def in_view(self) -> str:
        """For the model's state line."""
        if self.state != "TRACK" or self.pos is None:
            return f"{self.target} not in view"
        return f"{self.target} in view " + ("ahead" if self.pos == "centre" else f"to your {self.pos}")

    # ------------------------------------------------------------------ one frame's verified boxes
    def feed_boxes(self, boxes: Sequence[D.Box], t: float) -> str | None:
        """Boxes of the thing on the newest frame, best first ([] : looked and it is not there). t: the frame's time."""
        if self.done:
            return None
        if self.camera is not None:
            boxes = [b for b in boxes if not D.wrong_size(b, self.camera, self.target)]
        box = next((b for b in boxes if self.box is None or abs(_cx(b) - _cx(self.box)) <= SAME_BOX), None)
        if box is None:
            return self._missed()
        self._miss, self.box = 0, box
        if t - self._hit_t >= HIT_GAP_S:
            self._hit_t, self._hits = t, self._hits + 1
            fresh = True
        else:
            fresh = False
        self.pos = _side(_cx(box), self.pos)
        judges = self._judges(box)
        self.metres = D.estimate(judges)
        self.dist = None if self.metres is None else "near" if self.metres <= 1.5 else "far" if self.metres > 4 else "mid"
        if self.state == "SEARCH":
            if self._hits >= CONFIRM_N:
                self.state = "TRACK"
                return self._found()
            return None
        if fresh:
            self._arrive_n = self._arrive_n + 1 if (self.pos == "centre" and D.arrived(judges)) else 0
        if self._arrive_n >= CONFIRM_N:
            self.state = "REACHED"
            return self._said(f"You're at {self.name}.")
        if self.clock() - self._last_say < REPEAT_S:
            return None
        if self.pos != "centre":
            return self._said(f"A bit {self.pos}.")
        if all(D.cut_off(box)):
            if self._told_close:
                return None
            self._told_close = True
            return self._said(CLOSE_SAY)
        self._told_close = False
        if self.metres is None:
            return self._said("Straight ahead.")
        return self._said(f"{self._cap()} ahead, about {max(1, round(self.metres / STEP_M))} steps.")

    def _judges(self, box: D.Box) -> list[Optional[float]]:
        judges: list[Optional[float]] = []
        if self.camera is not None:
            judges += [D.floor_contact(box, self.camera), D.known_size(box, self.camera, self.target)]
        if self.depth is not None:
            judges.append(self.depth(box))
        return judges

    def _missed(self) -> str | None:
        self._miss += 1
        self._arrive_n = 0
        if self.state == "TRACK":
            return self._lose() if self._miss >= LOST_N else None
        if self._miss >= 2:  # a sighting that did not last
            self.box, self.pos, self._hits = None, None, 0
        return self._repeat_search()

    # ------------------------------------------------------------------ the beacon
    def beacon(self) -> dict | None:
        """V3's audio beacon, as numbers: where to pan the ping and how fast. None until the target is found."""
        if self.state != "TRACK" or self.pos is None:
            return None
        return {"pan": PAN[self.pos], "rate_hz": RATE_HZ.get(self.dist or "mid", 2.0)}


def _where(pos: str | None) -> str:
    return "ahead" if pos in (None, "centre") else f"on your {pos}"


def _cx(box: D.Box) -> float:
    return (box[0] + box[2]) / 2


def _side(cx: float, was: Optional[str]) -> str:
    left = SIDE_AT + (SIDE_HYST if was == "left" else -SIDE_HYST if was else 0)
    right = 1 - SIDE_AT - (SIDE_HYST if was == "right" else -SIDE_HYST if was else 0)
    return "left" if cx < left else "right" if cx > right else "centre"
