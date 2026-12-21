import json
import numpy as np

from cortex_core.brain import tool_eval as E
from cortex_core.brain import tools

CALL = "<tool_call>\n<function=bus_arrivals>\n<parameter=service>\n858\n</parameter>\n</function>\n</tool_call>"


def test_cases_load_and_name_real_tools():
    names = {t.name for t in tools.load().tools}
    cases = E.load_cases()
    assert len(cases) >= 40
    assert all(c["expect"] is None or c["expect"] in names for c in cases)
    assert sum(c["expect"] is None for c in cases) >= 6
    assert sum(bool(c.get("sg")) for c in cases) >= 10


def test_score_right_tool_and_args():
    r = E.score({"q": "x", "expect": "bus_arrivals", "args": {"service": "858"}}, CALL)
    assert r["tool_ok"] and r["args_ok"]


def test_score_wrong_arg():
    r = E.score({"q": "x", "expect": "bus_arrivals", "args": {"service": "969"}}, CALL)
    assert r["tool_ok"] and not r["args_ok"]


def test_score_chitchat():
    assert E.score({"q": "hi", "expect": None}, None)["args_ok"]
    r = E.score({"q": "hi", "expect": None}, CALL)
    assert not r["tool_ok"] and r["got"] == "bus_arrivals"


def test_summarize_gate():
    rows = [E.score({"q": "a", "expect": "bus_arrivals", "args": {"service": "858"}}, CALL)] * 9 + \
           [E.score({"q": "b", "expect": None}, None)]
    s = E.summarize(rows)
    assert s["tool"] == 1.0 and s["args"] == 1.0 and s["chitchat_calls"] == 0 and s["pass"]
    rows.append(E.score({"q": "c", "expect": None}, CALL))
    assert not E.summarize(rows)["pass"]


def test_resample_and_split():
    t = np.arange(24000) / 24000
    x = np.sin(2 * np.pi * 440 * t).astype(np.float32)
    y = E.resample_24k_to_16k(x)
    assert len(y) == 16000
    f = np.abs(np.fft.rfft(y)).argmax()
    assert abs(f - 440) <= 1
    clips = E.split_wav(np.arange(48000), [1000.0, 500.0])
    assert [len(c) for c in clips] == [24000, 12000]


def test_llama_server_backend_scores_structured_and_raw_calls():
    """run_server against a stand-in llama-server: OpenAI tool_calls and raw LFM XML in content both score."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen.append(req)
            q = req["messages"][-1]["content"]
            if "858" in q:
                msg = {"role": "assistant", "content": "", "tool_calls": [{"type": "function", "function": {
                    "name": "bus_arrivals", "arguments": json.dumps({"service": "858"})}}]}
            elif "Northpoint" in q:
                msg = {"role": "assistant", "content": "<tool_call>\n<function=search_places>\n<parameter=query>\n"
                       "Northpoint\n</parameter>\n</function>\n</tool_call>"}
            else:
                msg = {"role": "assistant", "content": "Hello!"}
            body = json.dumps({"choices": [{"message": msg}], "timings": {"prompt_ms": 5.0, "predicted_ms": 7.0}})
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cases = [{"q": "When is bus 858 coming?", "expect": "bus_arrivals", "args": {"service": "858"}},
                 {"q": "Take me to Northpoint", "expect": "search_places", "args": {"query": "northpoint"}},
                 {"q": "Good morning", "expect": None}]
        rep = E.run_server(cases, f"http://127.0.0.1:{srv.server_port}", model="stub")
    finally:
        srv.shutdown()
    s = rep["typed"]
    assert s["tool"] == 1.0 and s["args"] == 1.0 and s["chitchat_calls"] == 0 and s["pass"]
    assert rep["model"] == "stub" and rep["backend"].startswith("llama-server")
    req = seen[0]
    assert req["messages"][0] == {"role": "system", "content": E.prompt.SYSTEM}
    assert {t["function"]["name"] for t in req["tools"]} >= {"search_places", "bus_arrivals"}
    assert req["temperature"] == 0


def test_every_case_is_asked_in_a_mode_where_its_tool_is_allowed():
    """The brain refuses a tool outside its modes, so a case asked in the wrong mode tests a call nobody would run."""
    reg = {t.name: t for t in tools.load().tools}
    for c in E.load_cases():
        mode = c.get("mode", "IDLE")
        assert mode in tools.load().modes, c
        if c["expect"] is not None:
            assert reg[c["expect"]].allowed_in(mode), c


def test_cases_cover_read_text_or_identify_and_chitchat_while_navigating():
    cases = E.load_cases()
    assert sum(c["expect"] == "read_text_or_identify" for c in cases) >= 4
    assert any(c["expect"] is None and c.get("mode", "IDLE") != "IDLE" for c in cases)


def test_state_line_is_sent_like_the_engine_does():
    """The engine puts "[<state>]\\n" before every question (lm.cpp state_prefix); the eval must too."""
    assert E.user_text({"q": "Hi", "expect": None}) == "[mode=IDLE]\nHi"
    assert E.user_text({"q": "How far?", "expect": "nav_status", "mode": "OUTDOOR_NAV", "nav": "nav: walking"}) \
        == "[mode=OUTDOOR_NAV; nav: walking]\nHow far?"


def test_engine_rule_decides_on_the_first_token_like_lm_cpp():
    """--engine-rule: the engine's prompt via /completion; <tool_call> must beat the best other first token."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen = []

    def top(tool_lp, best=("I", -0.1)):
        t = [{"token": best[0], "logprob": best[1]}, {"token": "<|audio_start|>", "logprob": -0.5},
             {"token": "Okay", "logprob": -9.0}]
        if tool_lp is not None:
            t.append({"token": "<tool_call>", "logprob": tool_lp})
        return sorted(t, key=lambda x: -x["logprob"])

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen.append(req)
            p = req["prompt"].split("<|im_start|>user")[-1]  # the question only (the tool list names 858 too)
            if p.endswith("<tool_call>"):
                body = {"content": "\n<function=bus_arrivals>\n<parameter=service>\n858\n</parameter>\n</function>\n</tool_call>"}
            elif req.get("n_predict") == 1:
                if "858" in p:
                    t = top(-0.01, best=("Bus", -5.0))
                elif "camera" in p:
                    t = top(-0.3)  # beats "I"? no: -0.3 < -0.1, and the speech start -0.5 is below both
                else:
                    t = top(None)
                body = {"completion_probabilities": [{"top_logprobs": t}]}
            else:
                body = {"content": "Hello! <tool_call>" if "Hello" in p else "Okay."}
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cases = [{"q": "When is bus 858 coming?", "expect": "bus_arrivals", "args": {"service": "858"}},
                 {"q": "Turn off the camera.", "expect": "camera", "args": {"on": "false"}},
                 {"q": "Hello", "expect": None}]
        url = f"http://127.0.0.1:{srv.server_port}"
        rep = E.run_engine_rule(cases, url, model="stub")
        rep_b = E.run_engine_rule(cases[1:2], url, model="stub", bias=0.5)
    finally:
        srv.shutdown()
    rows = rep["typed"]["rows"]
    assert rows[0]["got"] == "bus_arrivals" and rows[0]["args_ok"] and rows[0]["gap"] == 0.49  # vs <|audio_start|>
    assert rows[0]["text_gap"] == 4.99  # vs "Bus", the best token the sampler could pick
    assert rows[1]["got"] is None and rows[1]["gap"] == -0.2  # lost to "I" by 0.2
    assert rows[2]["got"] is None and not rows[2]["gap_exact"] and rows[2]["late_call"]
    assert rep["typed"]["late_calls"] == 1
    assert rep_b["typed"]["rows"][0]["got"] == "bus_arrivals"  # tool_bias 0.5 turns the 0.2 loss into a call
    first = seen[0]
    assert first["prompt"].startswith("<|im_start|>system\n" + E.prompt.SYSTEM + "\n\n<tools>\n")
    assert first["prompt"].endswith("<|im_start|>user\n[mode=IDLE]\nWhen is bus 858 coming?<|im_end|>\n"
                                     "<|im_start|>assistant\n<think></think>")
    assert first["n_predict"] == 1 and first["temperature"] == 0


def test_state_line_camera_off_only_when_off():
    from cortex_core.brain import prompt
    assert prompt.state_line("IDLE") == "mode=IDLE"
    assert prompt.state_line("IDLE", "", camera=False) == "mode=IDLE; camera=off"
    assert prompt.state_line("OUTDOOR_NAV", "nav: walking", camera=False) == "mode=OUTDOOR_NAV; camera=off; nav: walking"
    assert E.user_text({"q": "Hi", "expect": None, "camera": False}) == "[mode=IDLE; camera=off]\nHi"


def test_says_any_is_scored_on_the_answer_text():
    case = {"q": "x", "expect": None, "says_any": ["camera is off", "can't see"]}
    assert E.score(case, None, said="Sorry, I can't see right now.")["said_ok"] is True
    assert E.score(case, None, said="You are in a bright park.")["said_ok"] is False
    assert E.score({"q": "x", "expect": None}, None, said="anything")["said_ok"] is True  # no requirement
    s = E.summarize([E.score(case, None, said="You are in a bright park."), E.score({"q": "y", "expect": None}, None, said="ok")])
    assert s["said_fail"] == 1 and not s["pass"]


def test_engine_rule_takes_a_system_prompt_to_try():
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen.append(req["prompt"])
            body = {"completion_probabilities": [{"top_logprobs": [{"token": "Hi", "logprob": -0.1}]}], "content": "Hi"}
            self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *a): pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        E.run_engine_rule([{"q": "Hello", "expect": None}], f"http://127.0.0.1:{srv.server_port}", system="MY PROMPT")
    finally:
        srv.shutdown()
    assert seen[0].startswith("<|im_start|>system\nMY PROMPT\n\n<tools>\n")


def test_a_case_can_accept_several_tools():
    case = {"q": "Did you find it?", "expect": "guide_to", "accept": ["guide_to", "start_navigation", "search_places"]}
    call = "<tool_call>\n<function=start_navigation>\n</function>\n</tool_call>"
    assert E.score(case, call)["tool_ok"]
    cam = "<tool_call>\n<function=camera>\n<parameter=on>\ntrue\n</parameter>\n</function>\n</tool_call>"
    assert not E.score(case, cam)["tool_ok"]
    assert not E.score({"q": "Thanks", "expect": None}, call)["tool_ok"]
