"""Scores one benchmark run from its event log (sim/bench.py writes the log).

    r = score(events, utterances, labels)

events: dicts with "t" (video seconds) and "kind":
    HEARD  text             what the box heard the user say
    SAYS   text, dur        what Cortex said, and about how long it took to say
    TOOL   name, args, result
    GUIDE  state, target    SEARCH | TRACK | ENDED
    DEAF   seconds, start   user speech thrown away because Cortex was talking (start .. t)
utterances: [(t0, t1)] where the user spoke (from the recording).
labels (all optional): {"target": "door", "present": [[from, to], ...] (target in view), "touch_at": seconds}

The checks are rules a blind user would notice: every sentence heard, no wrong-tool replies, no restarted search, no
"you're there" before they are, short cues, and (with labels) the thing found soon after it came into view.
"""
from __future__ import annotations

import re

MAX_WORDS = 10      # any spoken line during a search; the guide's own cues are held to 7 by tests/test_brain_guide_cues.py
FIND_WITHIN_S = 5.0
SEEN_LAG_S = 2.5    # a "found" may follow the thing leaving view by this much (two looks, a look takes a second)
BAD = re.compile(r"couldn't do that|navigation isn't available|navigation is off|indoor mode|sorry", re.I)
HEARD_LAG_S = 15.0   # the box answers after it has heard the whole sentence and read it: seconds after the user stops
REPLY_WINDOW_S = 12.0


def _words(text: str) -> int:
    return len(text.split())


def score(events: list[dict], utterances: list[tuple[float, float]], labels: dict | None = None) -> dict:
    labels = labels or {}
    ev = sorted(events, key=lambda e: e["t"])
    first_t0 = utterances[0][0] if utterances else 0.0
    heard = [e for e in ev if e["kind"] == "HEARD"]
    deaf = [(e.get("start", e["t"] - e["seconds"]), e["t"]) for e in ev if e["kind"] == "DEAF"]
    replies = [e for e in ev if e["kind"] in ("SAYS", "TOOL")]
    # each heard sentence belongs to the latest utterance that had ended (or begun) by then and is still unclaimed
    owner: dict[int, int] = {}
    for h, e in enumerate(heard):
        cands = [i for i, (t0, t1) in enumerate(utterances) if i not in owner and t0 <= e["t"] <= t1 + HEARD_LAG_S]
        if cands:
            owner[max(cands, key=lambda i: utterances[i][1])] = h
    out = []
    for i, (t0, t1) in enumerate(utterances):
        u = {"t0": t0, "t1": t1, "text": "", "tools": [], "reply_s": None}
        h = owner.get(i)
        if h is not None:
            ht = heard[h]["t"]
            u["text"] = heard[h]["text"]
            later = [x["t"] for k, x in enumerate(heard) if k > h]
            after = [e for e in replies if ht - 0.1 <= e["t"] <= min(ht + REPLY_WINDOW_S, later[0] if later else 1e9)]
            u["tools"] = [e["name"] for e in after if e["kind"] == "TOOL"]
            u["reply_s"] = (after[0]["t"] - t1) if after else None
            u["status"] = "answered" if after else "no reply"
        elif any(a < t1 and b > t0 for a, b in deaf):
            u["status"] = "missed"
        else:
            u["status"] = "dropped"
        out.append(u)

    guide = [e for e in ev if e["kind"] == "GUIDE"]
    tools = [e for e in ev if e["kind"] == "TOOL"]
    starts = [e for e in guide if e["state"] == "SEARCH"]
    guide_t0 = guide[0]["t"] if guide else None

    def active_at(t: float) -> bool:
        state = None
        for e in guide:
            if e["t"] < t:
                state = e["state"]
        return state in ("SEARCH", "TRACK")

    restarts = sum(1 for e in tools if e["name"] in ("guide_to", "search_memory") and isinstance(e["result"], dict)
                   and "guiding" in e["result"] and "status" not in e["result"] and active_at(e["t"] - 0.05))
    found = [e for e in guide if e["state"] == "TRACK"]
    lost, state = [], None
    for e in guide:
        if e["state"] == "SEARCH" and state == "TRACK" and not any(
                abs(x["t"] - e["t"]) < 0.5 and "guiding" in (x["result"] or {}) for x in tools if x["kind"] == "TOOL"):
            lost.append(e)
        state = e["state"]
    says = [e for e in ev if e["kind"] == "SAYS" and e["t"] >= first_t0]
    arrivals = [e for e in says if re.match(r"you'?re at\b", e["text"], re.I)]
    talk_s = sum(e.get("dur", 0.0) for e in says)
    span = max([e["t"] for e in ev] + [1.0]) - first_t0
    res = {
        "utterances": out,
        "deaf_s": sum(e["seconds"] for e in ev if e["kind"] == "DEAF"),
        "talk": {"cues": len(says), "max_words": max([_words(e["text"]) for e in says] + [0]),
                 "mean_words": (sum(_words(e["text"]) for e in says) / len(says)) if says else 0.0,
                 "talk_s": talk_s, "talk_frac": talk_s / span},
        "guide": {"starts": sum(1 for e in starts if not active_at(e["t"] - 0.05)) or len(starts) and 1,
                  "restarts": restarts, "found": len(found), "lost": len(lost), "arrivals": len(arrivals)},
    }
    checks: dict[str, dict] = {}

    def check(name: str, ok, detail: str = "") -> None:
        checks[name] = {"ok": ok, "detail": detail}

    bad = [e["text"] for e in says if BAD.search(e["text"]) and guide_t0 is not None and e["t"] >= guide_t0]
    missed = [u for u in out if u["status"] in ("missed", "dropped")]
    check("heard everything", not missed, f"{len(missed)} of {len(out)} sentences not heard" if missed else "")
    quiet = [u for u in out if u["status"] == "no reply"]
    check("answered everything it heard", not quiet, f"{len(quiet)} heard but not answered" if quiet else "")
    check("no restarted search", restarts == 0, f"{restarts} restarts" if restarts else "")
    check("no wrong-tool replies", not bad, "; ".join(dict.fromkeys(bad)))
    touch = labels.get("touch_at")
    if not arrivals:
        check("no false arrival", True)
    elif touch is None:
        check("no false arrival", None, f"{len(arrivals)} arrival(s) said, unverified (no touch_at label)")
    else:
        early = [e for e in arrivals if e["t"] < touch - 1.5]
        check("no false arrival", not early, f"said you're there {touch - early[0]['t']:.0f} s before you touched it" if early else "")
    long_ = [e["text"] for e in says if _words(e["text"]) > MAX_WORDS]
    check("short cues", not long_, f"longest {res['talk']['max_words']} words: {long_[0]!r}" if long_ else "")

    present = labels.get("present")
    if present is not None:
        intervals = []
        for a, b in present:
            a0 = max(a, guide_t0) if guide_t0 is not None else a
            if b <= a0:
                continue
            tracking = False
            for e in guide:
                if e["t"] <= a0:
                    tracking = e["state"] == "TRACK"
            hit = a0 if tracking else next((e["t"] for e in found if a0 <= e["t"] <= b), None)
            intervals.append({"start": a, "end": b, "found_after_s": None if hit is None else max(0.0, hit - a0)})
        false_found = [e for e in found if not any(a <= e["t"] and b >= e["t"] - SEEN_LAG_S for a, b in present)]
        lost_in_view = [e for e in lost if any(a <= e["t"] - 2 and e["t"] <= b for a, b in present)]
        res["presence"] = {"intervals": intervals, "false_found": len(false_found), "lost_while_present": len(lost_in_view)}
        slow = [i for i in intervals if i["found_after_s"] is None or i["found_after_s"] > FIND_WITHIN_S]
        check("found when in view", not slow, f"{len(slow)} of {len(intervals)} sightings not found within {FIND_WITHIN_S:.0f} s" if slow else "")
        check("no false find", not false_found, f"{len(false_found)} found while it was not in view" if false_found else "")
        check("no loss while in view", not lost_in_view, f"{len(lost_in_view)}" if lost_in_view else "")
    res["checks"] = checks
    return res
