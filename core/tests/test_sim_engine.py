"""SimEngine against a fake llama-server: the engine interface the brain and live session rely on."""
import base64
import time

import numpy as np
import pytest

from cortex_core.sim.engine import SimEngine, TOOL, wav_bytes
from cortex_core.sim.speaker import NullSpeaker
from tests.fake_llama import FakeLlama, MARKER

CFG = {"system_prompt": "You are Cortex.", "tools": "[]", "speak": False}


def frame(v=120):
    """A textured frame (a flat one has no signature to compare); v shifts brightness only."""
    base = np.random.default_rng(1).integers(0, 100, (36, 64, 3))
    return (base + v // 2).astype(np.uint8)


def drain(it):
    return list(it)


@pytest.fixture
def eng_with(request):
    made = []

    def make(responder, cfg=None, **kw):
        srv = FakeLlama(responder, **kw)
        eng = SimEngine({**CFG, **(cfg or {})}, srv.url)
        made.append((srv, eng))
        return srv, eng

    yield make
    for srv, eng in made:
        eng.close()
        srv.close()


def with_view(eng, v=120):
    eng.push_frame(frame(v), 1)
    eng.refresh()
    return eng.wait_view(2)


def test_marker_comes_from_props(eng_with):
    srv, eng = eng_with(lambda b: ["x"])
    assert eng.marker == MARKER


def test_no_vision_server_is_refused():
    with FakeLlama(lambda b: ["x"], vision=False) as srv:
        with pytest.raises(RuntimeError, match="mmproj"):
            SimEngine(CFG, srv.url)


def test_ask_with_view_streams_and_records_history(eng_with):
    srv, eng = eng_with(lambda b: ["A bus ", "stop."])
    ev = with_view(eng)
    assert ev["type"] == "view" and not ev["skipped"]
    out = drain(eng.ask("what is this"))
    assert [e["text"] for e in out if e["type"] == "token"] == ["A bus ", "stop."]
    done = out[-1]
    assert done["type"] == "done" and done["kind"] == "ask" and done["stop"] == "eos" and done["n_out"] == 2
    p = srv.prompt_of()
    assert p.startswith("<|im_start|>system\nYou are Cortex.")
    assert f"<|im_start|>user\n{MARKER}\nwhat is this<|im_end|>\n<|im_start|>assistant\n<think></think>" in p
    assert len(srv.media_of()) == 1 and base64.b64decode(srv.media_of()[0])[:2] == b"\xff\xd8"
    # second turn: the first is text history, only the newest turn carries the view
    drain(eng.ask("and now"))
    p2 = srv.prompt_of()
    assert "what is this" in p2 and "A bus stop." in p2 and MARKER + "\nwhat is this" not in p2
    assert len(srv.media_of()) == 1
    eng.reset_history()
    drain(eng.ask("fresh"))
    assert "A bus stop." not in srv.prompt_of()


def test_ask_without_view_sends_plain_prompt_and_state(eng_with):
    srv, eng = eng_with(lambda b: ["ok"])
    eng.set_state("mode=walk")
    drain(eng.ask("hi"))
    assert isinstance(srv.requests[-1]["prompt"], str)
    assert "<|im_start|>user\n[mode=walk]\nhi" in srv.prompt_of()
    assert srv.requests[-1]["logit_bias"] == [["<|audio_start|>", False], ["<|mixed_start|>", False]]


def test_still_scene_skips_the_view(eng_with):
    srv, eng = eng_with(lambda b: ["ok"])
    with_view(eng)
    eng.push_frame(frame(121), 2)
    eng.refresh()
    assert eng.wait_view(2)["skipped"] is True
    eng.push_frame(np.random.default_rng(9).integers(0, 255, (36, 64, 3)).astype(np.uint8), 3)
    eng.refresh()
    assert eng.wait_view(2)["skipped"] is False


def test_busy_is_refused_not_queued(eng_with):
    srv, eng = eng_with(lambda b: ["a", "b", "c"], delay=0.3)
    it = eng.ask("one")
    first = next(it)
    assert first["type"] == "token"
    out = drain(eng.ask("two"))
    assert out == [{"type": "error", "what": "busy"}]
    drain(it)


def test_tool_call_then_result(eng_with):
    calls = [['<tool_call>{"name":"bus_arrivals","arguments":{}}</tool_call>'], ["Bus 36 in 3 minutes."]]
    srv, eng = eng_with(lambda b: calls.pop(0))
    with_view(eng)
    out = drain(eng.ask("when is my bus"))
    kinds = [e["type"] for e in out]
    assert kinds[-2:] == ["tool_call", "done"] and "token" not in kinds
    assert out[-2]["text"].startswith(TOOL) and out[-1]["tool"] and out[-1]["stop"] == "tool"
    assert eng.status()["awaiting_tool"]
    res = drain(eng.tool_result('{"next": 3}'))
    assert "".join(e["text"] for e in res if e["type"] == "token") == "Bus 36 in 3 minutes."
    p = srv.prompt_of()
    assert p.count("<|im_start|>assistant") == 2
    assert "<tool_call>" in p and "<|im_start|>tool\n<tool_response>\n{\"next\": 3}\n</tool_response>" in p
    assert len(srv.media_of()) == 1  # the same view stays attached
    assert not eng.status()["awaiting_tool"]
    drain(eng.ask("thanks"))
    assert "Bus 36 in 3 minutes." in srv.prompt_of() and "bus_arrivals" in srv.prompt_of()


def test_tool_result_with_nothing_waiting_is_an_error(eng_with):
    srv, eng = eng_with(lambda b: ["x"])
    assert drain(eng.tool_result("r"))[0]["type"] == "error"


def test_tool_result_say_skips_the_model(eng_with):
    srv, eng = eng_with(lambda b: ['<tool_call>{"name":"x","arguments":{}}</tool_call>'])
    drain(eng.ask("q"))
    n = len(srv.requests)
    out = drain(eng.tool_result("r", say="Left at the lights."))
    assert out[-1]["type"] == "done" and out[-1]["kind"] == "tool_result"
    assert len(srv.requests) == n and "Left at the lights." in eng._hist[-1]


def test_ask_abandons_a_waiting_tool_call(eng_with):
    seq = [['<tool_call>{"name":"x","arguments":{}}</tool_call>'], ["fine"]]
    srv, eng = eng_with(lambda b: seq.pop(0))
    drain(eng.ask("q1"))
    assert eng.status()["awaiting_tool"]
    drain(eng.ask("q2"))
    assert not eng.status()["awaiting_tool"]


def test_peek_is_silent_and_leaves_no_history(eng_with):
    srv, eng = eng_with(lambda b: ["a red mug"])
    assert drain(eng.peek("what is here"))[0] == {"type": "error", "what": "no view"}
    with_view(eng)
    drain(eng.ask("earlier question"))
    out = drain(eng.peek("what is here", max_tokens=20))
    assert out[-1]["kind"] == "peek"
    p = srv.prompt_of()
    assert "earlier question" not in p
    assert srv.requests[-1]["n_predict"] == 20
    assert [t for t, _ in srv.requests[-1]["logit_bias"]].count(TOOL) == 1
    assert "what is here" not in eng._history()


def test_peek_has_no_state_line_like_the_box(eng_with):
    """lm.cpp peek sends only the question after the view. With "guiding=door" in front, the model says it sees a door
    on photos that have none (9/20 against 1/20 without, LFM3-Omni-2B, 2026-12-11)."""
    srv, eng = eng_with(lambda b: ["SEEN: no"])
    with_view(eng)
    eng.set_state("mode=INDOOR_NAV; guiding=door")
    drain(eng.peek("is there a door"))
    assert "guiding" not in srv.prompt_of()
    assert f"<|im_start|>user\n{MARKER}\nis there a door<|im_end|>" in srv.prompt_of()


def test_peek_is_cut_by_an_ask(eng_with):
    srv, eng = eng_with(lambda b: ["w"] * 50, delay=0.05)
    with_view(eng)
    it = eng.peek("scan")
    next(it)
    out = drain(eng.ask("real question"))
    assert out[-1]["type"] == "done" and out[-1]["kind"] == "ask"


def test_say_does_not_call_the_model(eng_with):
    srv, eng = eng_with(lambda b: ["x"])
    out = drain(eng.say("Cortex ready."))
    assert out[-1]["type"] == "done" and out[-1]["kind"] == "say" and not srv.requests


def test_tool_bias_overrides_the_first_token(eng_with):
    # greedy says text, but the tool gap + bias says call: the engine redoes it with the call forced
    top = [{"token": TOOL, "logprob": -1.0}, {"token": "Hi", "logprob": -0.5}]

    def responder(b):
        prompt = b["prompt"]["prompt_string"] if isinstance(b["prompt"], dict) else b["prompt"]
        if prompt.endswith(TOOL):
            return ['{"name":"x","arguments":{}}</tool_call>']
        return {"pieces": ["Hi there"], "top": top}

    srv, eng = eng_with(responder, cfg={"tool_bias": 1.0})
    out = drain(eng.ask("q"))
    assert [e["type"] for e in out][-2:] == ["tool_call", "done"]
    assert out[-2]["text"].startswith(TOOL)
    assert len(srv.requests) == 2


def speech(seconds, amp=0.3, rate=16000):
    t = np.arange(int(seconds * rate)) / rate
    return (np.sin(2 * np.pi * 220 * t) * amp * 32767).astype(np.int16)


def feed(eng, pcm, chunk=320):
    for i in range(0, len(pcm), chunk):
        eng.push_audio(pcm[i:i + chunk])


def test_voice_question_end_to_end(eng_with):
    srv, eng = eng_with(lambda b: ["It is a mug."])
    with_view(eng)
    eng.set_listening(True)
    feed(eng, np.zeros(16000, np.int16))
    feed(eng, speech(1.0))
    feed(eng, np.zeros(16000, np.int16))
    evs = []
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            evs.append(eng.next_voice(timeout=0.5))
        except Exception:
            continue
        if evs[-1]["type"] == "done":
            break
    kinds = [e["type"] for e in evs]
    assert kinds[:2] == ["speech_start", "speech_end"], kinds
    assert "token" in kinds and kinds[-1] == "done"
    assert all(e.get("voice") for e in evs if e["type"] in ("token", "done"))
    done = evs[-1]
    assert done["speech_ms"] > 500 and "end_to_first_ms" in done
    # the answer request; the transcript (display only) is a second, audio-only request that can land last
    i = next(i for i in range(len(srv.requests)) if "<|im_start|>assistant" in srv.prompt_of(i)
             and srv.prompt_of(i).count(MARKER) == 2)
    media = srv.media_of(i)
    assert len(media) == 2  # the view, then the spoken question
    assert base64.b64decode(media[1])[:4] == b"RIFF"
    assert "[spoken]" in eng._hist[-1]


def test_short_noise_is_dropped(eng_with):
    srv, eng = eng_with(lambda b: ["x"])
    eng.set_listening(True)
    feed(eng, np.zeros(8000, np.int16))
    feed(eng, speech(0.2))
    feed(eng, np.zeros(16000, np.int16))
    evs = []
    while True:
        try:
            evs.append(eng.next_voice(timeout=0.3))
        except Exception:
            break
    assert any(e.get("dropped") for e in evs) and not srv.requests


def test_audio_is_ignored_while_not_listening(eng_with):
    srv, eng = eng_with(lambda b: ["x"])
    feed(eng, speech(1.0))
    feed(eng, np.zeros(16000, np.int16))
    assert not srv.requests and eng._voice.empty()


def test_speaking_mutes_the_mic_and_barge_in_cuts(eng_with):
    srv, eng = eng_with(lambda b: ["w "] * 40, delay=0.05)
    eng.set_listening(True)
    feed(eng, np.zeros(8000, np.int16))
    it = eng.ask("tell me a long story")
    next(it)
    feed(eng, speech(0.5))        # the user talks over the answer
    out = drain(it)
    assert out[-1]["type"] == "done" and out[-1]["cancelled"] is True


def test_a_blip_does_not_cut_an_answer(eng_with):
    srv, eng = eng_with(lambda b: ["w "] * 40, delay=0.05)
    eng.set_listening(True)
    feed(eng, np.zeros(8000, np.int16))
    it = eng.ask("tell me a long story")
    next(it)
    feed(eng, speech(0.3))        # a cough, a click: shorter than barge_in_ms
    feed(eng, np.zeros(16000, np.int16))
    out = drain(it)
    assert out[-1]["type"] == "done" and not out[-1].get("cancelled")


def test_wav_bytes_roundtrip():
    import io, wave
    w = wave.open(io.BytesIO(wav_bytes(speech(0.1))))
    assert w.getframerate() == 16000 and w.getnchannels() == 1 and w.getnframes() == 1600


def test_server_gone_gives_an_error_event(eng_with):
    srv, eng = eng_with(lambda b: ["x"])
    srv.close()
    out = drain(eng.ask("q"))
    assert out[0]["type"] == "error" and "llama-server" in out[0]["what"]
    assert drain(eng.ask("again"))[0]["type"] == "error"  # not stuck busy after the failure


def test_user_active_is_true_while_speech_goes_on_and_just_after(engine_factory=None):
    pytest.importorskip("numpy")
    import numpy as np
    from cortex_core.sim.engine import SimEngine
    e = SimEngine.__new__(SimEngine)
    e._last_user_voice = 0.0
    assert not e.user_active()
    e._last_user_voice = time.monotonic()
    assert e.user_active()
    e._last_user_voice = time.monotonic() - 5
    assert not e.user_active(within_s=1.5)
