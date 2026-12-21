"""Scoring a benchmark run from its event log: what the user said, what Cortex heard and did, and whether the harness
broke a rule. Times are video seconds."""
from cortex_core.sim.bench_score import score

U = [(4.0, 6.0), (20.0, 22.0), (30.0, 32.0)]


def ev(t, kind, **kw):
    return {"t": t, "kind": kind, **kw}


def base():
    return [
        ev(7.0, "HEARD", text="Can you guide me to the door?"),
        ev(7.1, "TOOL", name="guide_to", args={"target": "door"}, result={"guiding": "door"}),
        ev(7.1, "GUIDE", state="SEARCH", target="door"),
        ev(7.1, "SAYS", text="Looking for the door. Turn slowly.", dur=2.0),
        ev(12.0, "GUIDE", state="TRACK", target="door"),
        ev(12.0, "SAYS", text="Door ahead.", dur=0.7),
    ]


def test_an_utterance_is_answered_with_the_tool_and_the_delay():
    r = score(base(), [(4.0, 6.0)], {"target": "door"})
    u = r["utterances"][0]
    assert u["status"] == "answered" and u["text"] == "Can you guide me to the door?"
    assert u["tools"] == ["guide_to"] and round(u["reply_s"], 1) == 1.1


def test_speech_thrown_away_while_cortex_talks_is_missed_not_ignored():
    events = base() + [ev(21.0, "DEAF", seconds=1.8, start=20.2)]
    r = score(events, U[:2], {"target": "door"})
    assert [u["status"] for u in r["utterances"]] == ["answered", "missed"]
    assert round(r["deaf_s"], 1) == 1.8
    assert not r["checks"]["heard everything"]["ok"]


def test_heard_but_nothing_done_is_no_reply():
    events = base() + [ev(23.0, "HEARD", text="Okay.")]
    r = score(events, U[:2], {"target": "door"})
    assert r["utterances"][1]["status"] == "no reply"


def test_restarting_the_same_search_is_a_failure():
    events = base() + [ev(25.0, "TOOL", name="guide_to", args={"target": "door"}, result={"guiding": "door"}),
                       ev(25.0, "GUIDE", state="SEARCH", target="door")]
    r = score(events, U[:1], {"target": "door"})
    assert r["guide"]["restarts"] == 1 and not r["checks"]["no restarted search"]["ok"]


def test_wrong_tool_replies_during_a_search_are_flagged():
    events = base() + [ev(31.0, "SAYS", text="Navigation isn't available right now.", dur=1.5)]
    r = score(events, U[:1], {"target": "door"})
    assert not r["checks"]["no wrong-tool replies"]["ok"]
    assert "Navigation isn't available" in r["checks"]["no wrong-tool replies"]["detail"]


def test_arrival_before_the_user_touches_it_is_a_false_arrival():
    events = base() + [ev(30.0, "SAYS", text="You're at the door.", dur=1.0)]
    r = score(events, U[:1], {"target": "door", "touch_at": 41.0})
    assert r["guide"]["arrivals"] == 1 and not r["checks"]["no false arrival"]["ok"]
    late = base() + [ev(41.5, "SAYS", text="You're at the door.", dur=1.0)]
    assert score(late, U[:1], {"target": "door", "touch_at": 41.0})["checks"]["no false arrival"]["ok"]


def test_arrival_with_no_touch_label_is_unverified_not_passed():
    events = base() + [ev(30.0, "SAYS", text="You're at the door.", dur=1.0)]
    c = score(events, U[:1], {"target": "door"})["checks"]["no false arrival"]
    assert c["ok"] is None and "unverified" in c["detail"]


def test_finding_time_is_measured_from_when_the_thing_came_into_view():
    labels = {"target": "door", "present": [[8.0, 20.0], [26.0, 40.0]]}
    events = base() + [ev(21.0, "GUIDE", state="SEARCH", target="door")]
    r = score(events, U[:1], labels)
    first, second = r["presence"]["intervals"]
    assert round(first["found_after_s"], 1) == 4.0 and second["found_after_s"] is None


def test_found_while_it_was_not_in_view_is_a_false_find():
    labels = {"target": "door", "present": [[30.0, 40.0]]}
    r = score(base(), U[:1], labels)
    assert r["presence"]["false_found"] == 1


def test_cue_length_and_talking_time():
    r = score(base(), U[:1], {"target": "door"})
    assert r["talk"]["cues"] == 2 and r["talk"]["max_words"] == 6
    assert round(r["talk"]["talk_s"], 1) == 2.7
    assert r["checks"]["short cues"]["ok"]
    long_ = base() + [ev(15.0, "SAYS", text="I can see the door to your left. I can't tell how far yet.", dur=4.0)]
    assert not score(long_, U[:1], {"target": "door"})["checks"]["short cues"]["ok"]


def test_losing_the_thing_is_not_a_restart():
    events = base() + [ev(21.0, "GUIDE", state="SEARCH", target="door")]
    r = score(events, U[:1], {"target": "door"})
    assert r["guide"]["restarts"] == 0 and r["guide"]["lost"] == 1


def test_a_follow_up_answered_from_the_search_is_not_a_restart():
    events = base() + [ev(25.0, "TOOL", name="guide_to", args={"target": "door"},
                          result={"guiding": "door", "status": "Door ahead. Go slowly."})]
    assert score(events, U[:1], {"target": "door"})["guide"]["restarts"] == 0


def test_a_heard_sentence_belongs_to_the_utterance_that_just_ended_not_an_earlier_missed_one():
    events = [ev(10.0, "DEAF", seconds=1.5, start=8.4), ev(15.0, "HEARD", text="Is that a handle?"),
              ev(15.1, "TOOL", name="set_mode", args={}, result={})]
    r = score(events, [(8.0, 10.0), (12.5, 14.5)], {})
    assert [u["status"] for u in r["utterances"]] == ["missed", "answered"]
    assert r["utterances"][1]["text"] == "Is that a handle?"
