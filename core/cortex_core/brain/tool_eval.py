"""M0: does LFM3-Omni Q4_0 call the right tool with the right arguments, typed and spoken?

    python -m cortex_core.brain.tool_eval wavs --out DIR      # the cases spoken in Cortex's own TTS voice (16 kHz)
    python -m cortex_core.brain.tool_eval run [--spoken DIR] --report OUT.json
    python -m cortex_core.brain.tool_eval run --llama-server http://127.0.0.1:8080 --model NAME --report OUT.json
    python -m cortex_core.brain.tool_eval run --llama-server URL --engine-rule [--tool-bias B] [--holdout] --report OUT.json

--llama-server runs the typed cases against any llama.cpp server (started with --jinja) instead of the box's engine:
the same prompt, tools, cases and scoring, for a model on a dev machine. It stands in for the box; it is not the gate.
It goes through the server's chat template, which is not the engine's: with LFM3-Omni-2B it scores far lower.
--engine-rule instead sends the engine's own prompt and makes the engine's first-token decision (lm.cpp decide_tool),
so with the box's model (LFM3-Omni-2B Q4_0) the typed result is the box's text path, without the box. It also
reports "guarded": the same answers after the brain's safety nets (brain.guards, with_guards): what the user gets.

Cases: brain/data/tool_eval.json. A case passes "tool" when the first call names the expected tool (or no call is
made when none is expected) and "args" when every expected value is found in that argument (case-insensitive
substring; booleans compared as true/false). Gate (spec §10): >= 90 % right tool, >= 85 % exact args, 0 calls on
chit-chat.

The spoken cases use the model's own TTS voice, not a person: a check of the audio path and the call decision on
speech, not of accents or a noisy street.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Callable

from cortex_core.brain import guards, prompt, tools

CASES = Path(__file__).parent / "data" / "tool_eval.json"
HOLDOUT = Path(__file__).parent / "data" / "tool_eval_holdout.json"
GATE = {"tool": 0.90, "args": 0.85, "chitchat_calls": 0}


def load_cases(path: Path = CASES) -> list[dict]:
    return json.loads(Path(path).read_text())["cases"]


def state(case: dict) -> str:
    """The state line the brain would have set when the user asked (brain.Brain via prompt.state_line)."""
    return prompt.state_line(case.get("mode", "IDLE"), case.get("nav", ""), case.get("camera", True))


def user_text(case: dict) -> str:
    """The user turn as the LM sees it: the engine puts "[<state>]\\n" before every question (lm.cpp state_prefix)."""
    return f"[{state(case)}]\n{case['q']}"


def score(case: dict, call_text: str | None, said: str | None = None) -> dict:
    """One case's verdict from the tool_call event's text (None: the model answered without a call)."""
    calls = tools.parse_calls(call_text) if call_text else []
    first = calls[0] if calls else None
    expect = case["expect"]
    got = first.name if first else None
    tool_ok = got == expect or (got is not None and got in case.get("accept", ()))  # accept: other calls that serve equally
    args_ok = tool_ok
    if got == expect and first is not None:
        for k, want in case.get("args", {}).items():
            have = str(first.args.get(k, "")).strip().lower()
            if want.lower() not in have:
                args_ok = False
    # said_ok: a case may require what the model SAYS when it makes no call ("says_any": one of these words/phrases,
    # case-insensitive), e.g. no view -> it must say it cannot see, not invent a scene. Judged only where the answer
    # text is known (the engine rule); a case with no requirement always passes.
    need = case.get("says_any")
    said_ok = True if not need or said is None else any(w.lower() in said.lower() for w in need)
    return {"q": case["q"], "expect": expect, "got": got, "args": first.args if first else {},
            "tool_ok": tool_ok, "args_ok": args_ok, "sg": bool(case.get("sg")), "n_calls": len(calls),
            "said_ok": said_ok}


def summarize(rows: list[dict]) -> dict:
    tool_cases = [r for r in rows if r["expect"] is not None]
    chit = [r for r in rows if r["expect"] is None]
    sg = [r for r in rows if r["sg"]]
    frac = lambda xs, k: (sum(r[k] for r in xs) / len(xs)) if xs else 0.0
    s = {
        "n": len(rows),
        "tool": frac(rows, "tool_ok"),
        "args": frac(tool_cases, "args_ok"),
        "chitchat_calls": sum(r["got"] is not None and not r["tool_ok"] for r in chit),  # ok: guarded, see with_guards
        "late_calls": sum(bool(r.get("late_call")) for r in rows),  # engine rule only: a call after words
        "said_fail": sum(not r.get("said_ok", True) for r in rows),  # engine rule only: wrong words where required
        "singlish_tool": frac(sg, "tool_ok"),
        "failures": [{"q": r["q"], "expect": r["expect"], "got": r["got"], "args": r["args"]}
                     for r in rows if not r["args_ok"]],
    }
    s["pass"] = (s["tool"] >= GATE["tool"] and s["args"] >= GATE["args"] and s["chitchat_calls"] <= GATE["chitchat_calls"]
                 and s["said_fail"] == 0)
    return s


def with_guards(case: dict, row: dict,
                after: Callable[[str, dict], tuple[str | None, str]] | None = None) -> dict:
    """The case as the user gets it with the brain's safety nets (brain.guards) on the model's own output: what the
    brain does with the call or the words, scored again. Typed only (needs the model's words: the engine rule).
    after(call_text, result): the model's next step after the brain answers its call with a no-op result, as
    (call text or None, words); the brain then acts on that. Returns a copy of row with "guard" (what the brain did,
    or None)."""
    r = dict(row)
    r["guard"] = None
    nav_on = case.get("mode", "IDLE") in guards.NAV_ACTIVE
    cam = case.get("camera", True)
    calls = tools.parse_calls(r.get("call_text") or "")
    first = calls[0] if calls else None
    if first is not None:
        try:
            valid = tools.load().validate(first)
        except tools.ToolError:
            valid = None
        noop = guards.redundant(valid, case.get("mode", "IDLE"), nav_on, cam) if valid is not None else None
        if noop is not None:
            r["guard"] = "noop"
            nxt, r["said"] = after(r["call_text"], noop) if after else (None, "")
            again = tools.parse_calls(nxt or "")
            first = again[0] if again else None
            if first is not None:
                try:
                    first = tools.load().validate(first)
                except tools.ToolError:
                    pass
                if guards.redundant(first, case.get("mode", "IDLE"), nav_on, cam):  # the template ends it
                    r["said"], first = "", None
            if first is None and valid.name == case["expect"]:
                first = valid  # the right call that had nothing to do (camera on while on): the user is served
    if first is None and r.get("said"):
        said = r["said"]
        if not cam and guards.claims_sight(said):
            r["guard"], said = "sight_fixed", said + " " + guards.CAMERA_OFF_FIX
        else:
            claimed, fix = guards.claimed_action(said)
            if claimed and fix is not None and bool(fix.args["on"]) != cam:
                r["guard"] = "claim_done"
                first = fix
            elif claimed and fix is None:
                r["guard"], said = "claim_fixed", said + " " + guards.NOT_DONE
        r["said"] = said
    got = first.name if first else None
    text = None
    if first is not None:
        body = "".join(f"<parameter={k}>\n{str(v).lower() if isinstance(v, bool) else v}\n</parameter>\n"
                       for k, v in first.args.items())
        text = f"<tool_call>\n<function={got}>\n{body}</function>\n</tool_call>"
    s = score(case, text, r.get("said") if got is None else None)
    # camera off and the LM asks Gemini instead of describing: Gemini gets no frames and is told the camera is off
    # (gateway internal/gemini), so the user hears that it cannot see: the case's words are met.
    if not cam and case["expect"] is None and case.get("says_any") and got == "read_text_or_identify":
        s.update(tool_ok=True, args_ok=True, said_ok=True)
        r["guard"] = r["guard"] or "gemini_camera_off"
    for k in ("got", "args", "tool_ok", "args_ok", "said_ok", "n_calls"):
        r[k] = s[k]
    return r


def resample_24k_to_16k(x):
    """Cortex's 24 kHz speech -> the mic path's 16 kHz (FFT resample; the clips are short)."""
    import numpy as np

    x = np.asarray(x, dtype=np.float32)
    n_out = int(round(len(x) * 2 / 3))
    X = np.fft.rfft(x)
    Y = np.zeros(n_out // 2 + 1, dtype=complex)
    k = min(len(X), len(Y))
    Y[:k] = X[:k]
    return (np.fft.irfft(Y, n_out) * (n_out / len(x))).astype(np.float32)


def split_wav(pcm, sound_ms: list[float], rate: int = 24000) -> list:
    """The WAV sink's one stream -> one clip per answer, by each answer's sound_end length."""
    out, at = [], 0
    for ms in sound_ms:
        n = int(round(ms * rate / 1000))
        out.append(pcm[at:at + n])
        at += n
    return out


# ------------------------------------------------------------------ box runs (need the engine)

LIB = "/opt/cortex/build/cortex-engine/libcortex_engine.so"
BASE = "/var/lib/cortex/bench/engine/engine.json"


def _config(extra: dict) -> dict:
    cfg = prompt.engine_config(json.loads(Path(BASE).read_text()), tools.load())  # as the brain's hosts open it
    cfg.update(extra)
    return cfg


def make_wavs(out: Path, cases: list[dict]) -> None:
    import numpy as np

    from cortex_core.engine.native import Engine

    out.mkdir(parents=True, exist_ok=True)
    raw = out / "all_24k.wav"
    lens = []
    with Engine(LIB, _config({"speak": True, "speaker_device": f"wav:{raw}"})) as eng:
        for c in cases:
            for ev in eng.say(c["q"]):
                if ev["type"] == "error":
                    raise RuntimeError(f"say failed: {ev}")
            while True:  # this sentence's sound_end (the sink is paced at real time)
                ev = eng.next_voice(timeout=60)
                if ev["type"] == "sound_end":
                    lens.append(ev["sound_ms"])
                    break
    import wave

    with wave.open(str(raw)) as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    for i, clip in enumerate(split_wav(pcm, lens)):
        y = resample_24k_to_16k(clip)
        with wave.open(str(out / f"case{i:02d}.wav"), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
            w.writeframes((np.clip(y, -1, 1) * 32767).astype(np.int16).tobytes())
    print(f"{len(lens)} clips in {out}")


def _wait_answer(get, timeout: float) -> tuple[str | None, dict]:
    call, done = None, {}
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        ev = get(max(0.1, end - time.monotonic()))
        if ev["type"] == "tool_call":
            call = ev["text"]
        elif ev["type"] == "done":
            return call, ev
        elif ev["type"] == "error" and "busy" not in ev.get("what", ""):
            return call, {"error": ev.get("what")}
    return call, {"error": "timeout"}


def run(cases: list[dict], spoken: Path | None) -> dict:
    import wave

    import numpy as np

    from cortex_core.engine.native import Engine

    report: dict = {"model": "LFM3-Omni-2B Q4_0", "prompt": prompt.SYSTEM, "when": time.strftime("%Y-%m-%d %H:%M")}
    with Engine(LIB, _config({"speak": False})) as eng:
        rows, ms = [], []
        for c in cases:
            eng.reset_history()
            eng.set_state(state(c))
            call, done = None, {}
            for ev in eng.ask(c["q"], 120):
                if ev["type"] == "tool_call":
                    call = ev["text"]
                elif ev["type"] in ("done", "error"):
                    done = ev
            r = score(c, call)
            r["call_ms"] = done.get("total_ms")
            rows.append(r)
            if call:
                ms.append(done.get("total_ms", 0))
            print(("ok " if r["args_ok"] else "XX ") + f"{c['q']!r} -> {r['got']} {r['args']}", flush=True)
        report["typed"] = summarize(rows) | {"rows": rows}
        if ms:
            ms.sort()
            report["typed"]["call_total_ms_median"] = ms[len(ms) // 2]
        if spoken:
            eng.set_listening(True)
            rows = []
            for i, c in enumerate(cases):
                eng.reset_history()
                eng.set_state(state(c))
                with wave.open(str(spoken / f"case{i:02d}.wav")) as w:
                    pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
                pcm = np.concatenate([np.zeros(8000, np.int16), pcm, np.zeros(16000, np.int16)])
                for at in range(0, len(pcm), 320):  # 20 ms chunks at real time, as the mic would
                    eng.push_audio(pcm[at:at + 320])
                    time.sleep(0.02)
                call, done = _wait_answer(lambda t: eng.next_voice(timeout=t), 60)
                r = score(c, call)
                r["error"] = done.get("error")
                rows.append(r)
                print(("ok " if r["args_ok"] else "XX ") + f"[spoken] {c['q']!r} -> {r['got']} {r['args']}", flush=True)
                time.sleep(0.5)
            eng.set_listening(False)
            report["spoken"] = summarize(rows) | {"rows": rows}
    return report


# ------------------------------------------------------------------ any llama.cpp server (dev machines)

def _as_call_text(msg: dict) -> str | None:
    """A chat answer -> LFM tool-call XML for score(): structured tool_calls, or raw XML left in the content."""
    tcs = msg.get("tool_calls") or []
    if tcs:
        out = []
        for tc in tcs:
            fn = tc.get("function", {})
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            body = "".join(f"<parameter={k}>\n{v}\n</parameter>\n" for k, v in args.items())
            out.append(f"<tool_call>\n<function={fn.get('name', '')}>\n{body}</function>\n</tool_call>")
        return "\n".join(out)
    content = msg.get("content") or ""
    return content if "<tool_call>" in content else None


def run_server(cases: list[dict], url: str, model: str = "", timeout: float = 120.0) -> dict:
    import urllib.request

    oa_tools = [{"type": "function", "function": json.loads(line)}
                for line in tools.load().lfm_tools().splitlines() if line.strip()]
    report: dict = {"model": model, "backend": f"llama-server {url}", "prompt": prompt.SYSTEM,
                    "when": time.strftime("%Y-%m-%d %H:%M")}
    rows, ms = [], []
    for c in cases:
        req = {"messages": [{"role": "system", "content": prompt.SYSTEM}, {"role": "user", "content": user_text(c)}],
               "tools": oa_tools, "temperature": 0, "max_tokens": 256}
        t0 = time.perf_counter()
        r = urllib.request.Request(url.rstrip("/") + "/v1/chat/completions", data=json.dumps(req).encode(),
                                   headers={"content-type": "application/json"})
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            ans = json.loads(resp.read())
        took = (time.perf_counter() - t0) * 1000
        msg = ans["choices"][0]["message"]
        call = _as_call_text(msg)
        row = score(c, call)
        row["call_ms"] = round(took)
        row["said"] = (msg.get("content") or "").strip()[:300]  # what the user would hear (no-call answers)
        rows.append(row)
        if call:
            ms.append(took)
        print(("ok " if row["args_ok"] else "XX ") + f"{c['q']!r} -> {row['got']} {row['args']}", flush=True)
    report["typed"] = summarize(rows) | {"rows": rows}
    if ms:
        ms.sort()
        report["typed"]["call_total_ms_median"] = round(ms[len(ms) // 2])
    return report


# ------------------------------------------------------------------ the engine's own decision, on any llama.cpp server

SPEECH_STARTS = ("<|audio_start|>", "<|mixed_start|>")  # banned by the engine's text sampler (lm.cpp greedy)


def engine_prompt(case: dict, system: str | None = None, tool_lines: str | None = None) -> str:
    """The exact text the engine has in context when it decides (lm.cpp: head_text + ask, no view, speak off):
    system prompt + blank line + <tools> one per line, then the user turn with the state line, then the answer
    opening. llama-server adds <|startoftext|> itself."""
    system = prompt.SYSTEM if system is None else system
    tool_lines = tools.load().lfm_tools() if tool_lines is None else tool_lines
    sp = system + "\n\n<tools>\n" + tool_lines + "\n</tools>"
    return (f"<|im_start|>system\n{sp}<|im_end|>\n<|im_start|>user\n{user_text(case)}<|im_end|>\n"
            "<|im_start|>assistant\n<think></think>")


def tool_gap(top: list[dict], exclude: tuple[str, ...] = ()) -> tuple[float, bool]:
    """lm.cpp decide_tool from the first token's log-probs: <tool_call> minus the best other token (a log-prob
    difference is the logit difference). (gap, exact): when <tool_call> is not in the list, the gap is at most the
    last listed log-prob minus the best, and exact is False."""
    others = [t for t in top if t.get("token") != "<tool_call>" and t.get("token") not in exclude]
    best = max(t["logprob"] for t in others)
    tc = [t for t in top if t.get("token") == "<tool_call>"]
    if tc:
        return tc[0]["logprob"] - best, True
    return min(t["logprob"] for t in top) - best, False


def run_engine_rule(cases: list[dict], url: str, model: str = "", bias: float = 0.0, timeout: float = 120.0,
                    system: str | None = None) -> dict:
    """The box's decision without the box: the engine's prompt sent raw to a llama.cpp server (/completion), the first
    token's log-probs give lm.cpp's tool gap, a call (gap + bias > 0) is the greedy text after <tool_call>. Typed,
    no view: the model's text path only, the same as the box's typed run. Each row also has text_gap, the gap
    with the engine's banned speech-start tokens left out of "best other" (what decide_tool would see if it skipped
    them, as its sampler does)."""
    import urllib.request

    def post(body: dict) -> dict:
        r = urllib.request.Request(url.rstrip("/") + "/completion", data=json.dumps(body).encode(),
                                   headers={"content-type": "application/json"})
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return json.loads(resp.read())

    report: dict = {"model": model, "backend": f"engine rule via llama-server {url}", "prompt": prompt.SYSTEM,
                    "tool_bias": bias, "when": time.strftime("%Y-%m-%d %H:%M")}
    rows: list[dict] = []
    g_rows: list[dict] = []
    for c in cases:
        p = engine_prompt(c, system)
        first = post({"prompt": p, "n_predict": 1, "n_probs": 100, "temperature": 0})
        top = first["completion_probabilities"][0]["top_logprobs"]
        gap, exact = tool_gap(top)
        text_gap, _ = tool_gap(top, SPEECH_STARTS)
        call = None
        if gap + bias > 0:
            out = post({"prompt": p + "<tool_call>", "n_predict": 256, "temperature": 0})
            call = "<tool_call>" + out["content"]
        row = score(c, call)
        row.update({"gap": round(gap, 2), "gap_exact": exact, "text_gap": round(text_gap, 2),
                    "first": top[0].get("token"), "call_text": call})
        if call is None:
            # what the engine's text sampler makes instead (speech starts banned, <tool_call> NOT banned: a call the
            # model starts after some words is not a call to the engine, it is text in the answer)
            said = post({"prompt": p, "n_predict": 80, "temperature": 0,
                         "logit_bias": [[t, False] for t in SPEECH_STARTS]})
            row["said"] = said["content"].strip()
            row["late_call"] = "<tool_call>" in said["content"] or "<function=" in said["content"]
            row["said_ok"] = score(c, None, row["said"])["said_ok"]
        rows.append(row)
        def after(call_text: str, result: dict, p: str = p) -> tuple[str | None, str]:
            """lm.cpp tool_result: the call's turn closed, the tool turn, the next answer opened; decide again."""
            body = call_text.split("</tool_call>")[0] + "</tool_call>"
            p2 = (p + body + "<|im_end|>\n<|im_start|>tool\n<tool_response>\n" +
                  json.dumps(result, ensure_ascii=False, separators=(",", ":")) +
                  "\n</tool_response><|im_end|>\n<|im_start|>assistant\n<think></think>")
            top2 = post({"prompt": p2, "n_predict": 1, "n_probs": 100, "temperature": 0})
            if tool_gap(top2["completion_probabilities"][0]["top_logprobs"])[0] + bias > 0:
                return "<tool_call>" + post({"prompt": p2 + "<tool_call>", "n_predict": 256, "temperature": 0})[
                    "content"], ""
            return None, post({"prompt": p2, "n_predict": 80, "temperature": 0,
                               "logit_bias": [[t, False] for t in SPEECH_STARTS]})["content"].strip()

        g = with_guards(c, row, after)
        g_rows.append(g)
        print(("ok " if row["args_ok"] else "XX ") + f"gap {gap:+6.2f} {c['q']!r} -> {row['got']} {row['args']}"
              + (f"  [brain: {g['guard']} -> {'ok' if g['args_ok'] and g['said_ok'] else 'XX'}]" if g["guard"] else ""),
              flush=True)
    report["typed"] = summarize(rows) | {"rows": rows}
    report["guarded"] = summarize(g_rows) | {"rows": g_rows,
                                             "guards": {k: sum(r["guard"] == k for r in g_rows) for k in
                                                        ("noop", "sight_fixed", "claim_done", "claim_fixed",
                                                         "gemini_camera_off")}}
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cortex_core.brain.tool_eval")
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("wavs")
    w.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("run")
    r.add_argument("--spoken", type=Path)
    r.add_argument("--report", type=Path, required=True)
    r.add_argument("--llama-server", help="a llama.cpp server URL instead of the box's engine (typed cases only)")
    r.add_argument("--model", default="", help="the model's name for the report (with --llama-server)")
    r.add_argument("--engine-rule", action="store_true",
                   help="with --llama-server: the engine's own prompt and first-token decision (/completion), not the "
                        "server's chat template; use the box's model (LFM3-Omni-2B Q4_0)")
    r.add_argument("--tool-bias", type=float, default=prompt.TOOL_BIAS,
                   help="with --engine-rule: the engine's tool_bias (default: the brain's, prompt.TOOL_BIAS)")
    r.add_argument("--cases", type=Path, help="another case file (same format) instead of the main or held-out set")
    r.add_argument("--holdout", action="store_true", help="the held-out cases (data/tool_eval_holdout.json): judge "
                                                           "a finished change once, never tune on them")
    a = ap.parse_args(argv)
    cases = load_cases(getattr(a, "cases", None) or (HOLDOUT if getattr(a, "holdout", False) else CASES))
    if a.cmd == "wavs":
        make_wavs(a.out, cases)
        return 0
    if a.llama_server and a.engine_rule:
        rep = run_engine_rule(cases, a.llama_server, a.model, a.tool_bias)
    elif a.llama_server:
        rep = run_server(cases, a.llama_server, a.model)
    else:
        rep = run(cases, a.spoken)
    a.report.write_text(json.dumps(rep, indent=1))
    for k in ("typed", "guarded", "spoken"):
        if k in rep:
            s = rep[k]
            print(f"{k}: tool {s['tool']:.0%}, args {s['args']:.0%}, chit-chat calls {s['chitchat_calls']}, "
                  f"singlish {s['singlish_tool']:.0%} -> {'PASS' if s['pass'] else 'FAIL'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
