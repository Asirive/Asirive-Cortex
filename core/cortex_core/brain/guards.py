"""Brain-side safety nets: what the brain checks whatever the LM said.

The box's LM (LFM3-Omni-2B Q4_0) gets about 8 in 10 tool decisions right; these catch the wrong ones that matter
most. They read only the LM's call and the LM's own words, never the user's question, because a spoken question
goes into the LM as audio and the brain never sees its text.

    noop = redundant(call, mode, navigating, camera_on)  # a call that would change nothing: don't run it
    claims_sight(text)                                    # the answer describes a view (wrong when the camera is off)
    claimed_action(text)                                  # the answer says it did something it did not call

redundant: on "thanks" during a trip the LM tends to call start_navigation (or set_mode to the mode it is in). Such a
call changes nothing, so the brain answers it with a no-op result and lets the LM answer the user ("You're welcome").
The no-op result says what is true and what to call instead (the 2B model often writes start_navigation for "stop
navigating"), so the LM gets a second, informed choice.
claims_sight: with camera=off the LM has no view yet may still describe one. The brain then says CAMERA_OFF_FIX.
claimed_action: "Okay, camera off." with no camera call. A camera claim is made true (the brain runs the camera
tool: cheap, undoable, and what the user asked for in every case seen). Any other claim (navigation, mode) is
corrected with NOT_DONE, since doing it unasked (stop the trip on "thanks") would be worse than saying it.
"""
from __future__ import annotations

import re

from cortex_core.brain.tools import Call

CAMERA_OFF_FIX = "Sorry, my camera is off, so I can't see. Say camera on if you want me to look."
NOT_DONE = "Sorry, I didn't actually do that. Please ask me again."
NAV_ACTIVE = ("OUTDOOR_NAV", "BUS_WATCH", "TRANSIT", "INDOOR_NAV")


def redundant(call: Call, mode: str, navigating: bool, camera_on: bool) -> dict | None:
    """A no-op tool result for a call that would change nothing, or None (run it)."""
    n, a = call.name, call.args
    if n == "start_navigation" and navigating:
        return {"noop": True, "changed": False, "already": True, "note": "already guiding the user, nothing changed; if the user wants to stop, call stop_navigation, else just answer them"}
    if n == "camera" and bool(a.get("on")) == camera_on:
        return {"noop": True, "changed": False, "camera": camera_on, "note": f"the camera is already {'on' if camera_on else 'off'}; "
                                                           "answer the user"}
    if n == "set_mode" and str(a.get("mode", "")).strip().upper() == mode:
        return {"mode": mode, "changed": False, "noop": True, "note": f"already {mode.lower()}; answer the user"}
    return None


# "I can see ...", "I see a ...", "there is a car ahead", "in front of you is/are/there". Not "I can't see".
_SIGHT = re.compile(
    r"\b(i\s+(?:can\s+)?see\b(?!\s*(?:nothing|no\b))|i'm\s+seeing|i\s+notice|looks\s+like\s+(?:a|an|the)\b|"
    r"there\s+(?:is|are|'s)\s+(?:a|an|the|some|two|three|many|no\s+cars?)\b[^.?!]{0,40}\b(?:ahead|in\s+front|around|"
    r"near|on\s+your|to\s+your)|in\s+front\s+of\s+you\s+(?:is|are|there)|the\s+(?:road|path|way)\s+(?:ahead\s+)?"
    r"(?:is|looks)\s+(?:clear|empty|blocked|busy))", re.I)
_NO_SIGHT = re.compile(r"\b(can'?t|cannot|can\s+not|unable\s+to|don'?t)\s+see\b|camera\s+(?:is\s+)?off", re.I)


def claims_sight(text: str) -> bool:
    """The answer describes what is in view (and does not say it cannot see)."""
    t = " ".join(text.split())
    return bool(_SIGHT.search(t)) and not _NO_SIGHT.search(t)


_V_OFF = r"(?:turned|switched|shut|put|turning|switching|shutting)"
_CLAIMS: list[tuple[re.Pattern, Call | None]] = [
    (re.compile(rf"\b{_V_OFF}\s+(?:the\s+|your\s+)?camera\s+off\b|\b{_V_OFF}\s+off\s+(?:the\s+|your\s+)?camera\b|"
                r"\bcamera\s+(?:is\s+)?(?:now\s+)?off\b", re.I), Call("camera", {"on": False})),
    (re.compile(r"\b(?:turned|switched|turning|switching)\s+(?:the\s+|your\s+)?camera\s+(?:back\s+)?on\b|"
                r"\b(?:turned|switched|turning|switching)\s+on\s+(?:the\s+|your\s+)?camera\b|"
                r"\bcamera\s+(?:is\s+)?(?:now\s+)?(?:back\s+)?on\b", re.I), Call("camera", {"on": True})),
    (re.compile(r"\b(?:stopped|cancell?ed|ended|stopping|cancell?ing)\s+(?:the\s+|your\s+)?"
                r"(?:navigation|route|trip|guiding|directions)\b|\b(?:navigation|route|trip|directions)\s+"
                r"(?:is\s+|has\s+been\s+)?(?:stopped|cancell?ed|ended)\b", re.I), None),
    (re.compile(r"\b(?:started|starting)\s+(?:the\s+|your\s+)?(?:navigation|route|trip|guiding)\b|"
                r"\bnavigation\s+(?:is\s+|has\s+)?started\b", re.I), None),
    (re.compile(r"\b(?:switched|switching|changed|changing|moved|put)\s+(?:cortex\s+|you\s+|it\s+)?(?:to|into)\s+"
                r"(?:the\s+)?(?:explore|indoor|idle|outdoor)", re.I), None),
]
# a sentence that offers, asks or denies is not a claim: "Do you want me to turn the camera off?", "I can't..."
_NOT_CLAIM = re.compile(r"\?\s*$|n't\b|\b(?:not|cannot|unable|want\s+me|should\s+i|shall\s+i|can\s+i|say\b|"
                        r"tell\s+me|if\s+you|let\s+me\s+know|would\s+you|need\s+to|ask\s+me)\b", re.I)


def claimed_action(text: str) -> tuple[bool, Call | None]:
    """(claimed, call): the answer says an action was done. call is the tool call that makes the claim true when the
    brain should just do it (the camera), None when the claim must be corrected instead."""
    for sent in re.split(r"(?<=[.!?])\s+", " ".join(text.split())):
        if _NOT_CLAIM.search(sent):
            continue
        for pat, call in _CLAIMS:
            if pat.search(sent):
                return True, call
    return False, None
