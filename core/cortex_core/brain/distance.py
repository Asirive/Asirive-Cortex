"""Distance from one box in one camera, with no distance sensor. Each judge returns metres or None when it cannot see
what it needs; arrival is only ever said when two judges agree."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Sequence

Box = tuple[float, float, float, float]  # x1, y1, x2, y2 as fractions of the frame

EDGE = 0.02                # a box this close to the frame's top or bottom is cut off there
ARRIVE_M = 1.0
AGREE = 0.35               # two judges agree when they differ by at most this fraction of the smaller
SIZE_TOLERANCE = 0.4       # a thing whose implied height is further than this from usual is not that thing
HEIGHTS_M = {"door": 2.0, "chair": 0.9, "person": 1.6, "fridge": 1.7, "car": 1.5}  # upright things with a usual height


@dataclass(frozen=True)
class Camera:
    vfov_deg: float
    height_m: Optional[float] = None   # above the floor
    pitch_deg: Optional[float] = None  # positive: tilted down

    @property
    def focal(self) -> float:
        """In image heights."""
        return 0.5 / math.tan(math.radians(self.vfov_deg) / 2)


def usual_height(words: str) -> Optional[float]:
    return next((HEIGHTS_M[w] for w in words.lower().split() if w in HEIGHTS_M), None)


def cut_off(box: Box) -> tuple[bool, bool]:
    """(top, bottom) cut off by the frame."""
    return box[1] <= EDGE, box[3] >= 1 - EDGE


def floor_contact(box: Box, cam: Camera) -> Optional[float]:
    """Where the box's bottom edge meets the floor."""
    if cam.height_m is None or cam.pitch_deg is None or cut_off(box)[1]:
        return None
    angle = math.radians(cam.pitch_deg) + math.atan((box[3] - 0.5) / cam.focal)  # below the horizon
    return cam.height_m / math.tan(angle) if angle > 0.02 else None


def known_size(box: Box, cam: Camera, words: str) -> Optional[float]:
    height = usual_height(words)
    if height is None or any(cut_off(box)):
        return None
    return cam.focal * height / (box[3] - box[1])


def wrong_size(box: Box, cam: Camera, words: str) -> bool:
    """True when the floor says how far it is and at that distance it is the wrong height (drawers for a door)."""
    height, d = usual_height(words), floor_contact(box, cam)
    if height is None or d is None or cut_off(box)[0]:
        return False
    implied = d * (box[3] - box[1]) / cam.focal
    return abs(implied - height) > SIZE_TOLERANCE * height


def estimate(judges: Sequence[Optional[float]]) -> Optional[float]:
    seen = sorted(j for j in judges if j is not None)
    if not seen:
        return None
    mid = len(seen) // 2
    return seen[mid] if len(seen) % 2 else (seen[mid - 1] + seen[mid]) / 2


def arrived(judges: Sequence[Optional[float]]) -> bool:
    near = sorted(j for j in judges if j is not None and j <= ARRIVE_M)
    return any(b - a <= AGREE * a for a, b in zip(near, near[1:]))
