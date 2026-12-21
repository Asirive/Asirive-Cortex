"""Benchmark a video on the whole simulated box: the video is the camera, its sound is the mic.

    python -m cortex_core.sim.bench VIDEO.mp4 --out OUTDIR [--labels VIDEO.json] [--server http://127.0.0.1:8080]

Writes in OUTDIR:  <name>.mp4  the video with what you said (yellow), what Cortex said (green), the tools it ran and
the search state (white) and speech it threw away (red) burned in;  <name>.events.json  every event with its time;
<name>.report.json / <name>.md  the scores (sim/bench_score.py).  Needs ffmpeg and the model server running.
The labels file is optional: {"target": "door", "present": [[8, 20]], "touch_at": 41.5} (video seconds).

The box runs in real time, so a 45 s video takes about a minute. Nothing is thrown away between runs: --runs N repeats it
(the model is not deterministic) and the report is per run.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from cortex_core.sim.bench_score import score

LEAD_S = 4.0     # the box says "ready" and may read out problems first; the video starts after that
TAIL_S = 6.0     # time for the last answer
W, H, FPS = 1280, 720, 10


def _ff(*args: str) -> None:
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr[-600:])


def _duration(path: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    return float(r.stdout.strip())


def prepare(video: Path, work: Path) -> tuple[Path, Path, float]:
    """The camera file (lead-in, picture padded to 16:9, tail) and the mic file (lead-in silence, denoised voice, tail)."""
    work.mkdir(parents=True, exist_ok=True)
    dur = _duration(video)
    total = LEAD_S + dur + TAIL_S
    cam, mic = work / "camera.mp4", work / "mic.wav"
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,fps={FPS},setsar=1,"
          f"tpad=start_mode=clone:start_duration={LEAD_S}:stop_mode=clone:stop_duration={TAIL_S}")
    _ff("-i", str(video), "-an", "-vf", vf, "-t", f"{total}", "-pix_fmt", "yuv420p", str(cam))
    af = (f"highpass=f=120,afftdn=nr=25:nf=-35:tn=1,adelay={int(LEAD_S * 1000)}:all=1,apad=whole_dur={total}")
    _ff("-i", str(video), "-vn", "-af", af, "-ar", "16000", "-ac", "1", "-t", f"{total}", str(mic))
    return cam, mic, total


def speech_segments(wav: Path, min_s: float = 0.35, join_s: float = 0.7, above_floor_db: float = 10.0) -> list[tuple[float, float]]:
    """Where the user speaks in the recording (energy, 50 ms frames): the yardstick the scorer compares the box against."""
    import wave

    import numpy as np
    with wave.open(str(wav)) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    n = 800
    power = (x[: len(x) // n * n].reshape(-1, n) ** 2).mean(1)
    rms = np.sqrt(np.convolve(power, np.ones(3) / 3, "same"))
    level = 20 * np.log10(rms + 1e-9)
    live = level[level > -90]                      # the lead-in and tail are digital silence
    floor = float(np.percentile(live, 40)) if live.size else -60.0   # background noise: the video's own room
    voiced = level > floor + above_floor_db
    segs, start = [], None
    for i, v in enumerate(list(voiced) + [False]):
        if v and start is None:
            start = i
        if not v and start is not None:
            segs.append([start * 0.05, i * 0.05])
            start = None
    merged: list[list[float]] = []
    for a, b in segs:
        if merged and a - merged[-1][1] < join_s:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged if b - a >= min_s]


def run_box(cam: Path, mic: Path, seconds: float, server: str, home: Path, engine_config: Path | None = None) -> list[dict]:
    """Plays it through SimBox and returns the events: {"t", "kind", ...} in seconds since the box started."""
    import numpy as np
    from cortex_core.sim.box import BoxConfig, SimBox
    from cortex_core.sim.speaker import NullSpeaker

    shutil.rmtree(home, ignore_errors=True)
    events: list[dict] = []
    t0 = [time.monotonic()]

    def log(kind: str, **kw) -> None:
        events.append({"t": round(time.monotonic() - t0[0], 2), "kind": kind, **kw})

    class Voice(NullSpeaker):
        def _play(self, text: str) -> None:
            t = time.monotonic()
            super()._play(text)
            log("SAYS", text=text, dur=round(time.monotonic() - t, 2))

    cfg = BoxConfig(home=home, server_url=server, camera=f"file:{cam}", mic=f"file:{mic}", phone_port=0,
                    engine_config=engine_config)
    box = SimBox(cfg, speaker=Voice())
    t0[0] = time.monotonic()
    box.start()
    brain, eng = box.brain, box.engine
    inner_event = brain.on_event

    def on_event(kind: str, data: dict) -> None:
        if kind == "tool_run":
            log("TOOL", name=data["name"], args=data["args"], result=data["result"])
        elif kind == "guide":
            log("GUIDE", state=data["state"], target=data.get("target"))
        elif kind == "error":
            log("ERROR", what=str(data)[:200])
        inner_event(kind, data)
    brain.on_event = on_event

    emit, push = eng._emit, eng.push_audio
    deaf: list = [0.0, None]

    def emit_log(ev: dict) -> None:
        if ev.get("type") == "transcript":
            log("HEARD", text=ev["text"])
        emit(ev)

    def push_log(pcm) -> None:
        a = np.asarray(pcm, dtype=np.float32) / 32768
        muted = eng._talking or time.monotonic() < eng._mute_until
        loud = a.size and 20 * np.log10(float(np.sqrt(np.mean(a * a))) + 1e-9) > -36
        if muted and loud:
            deaf[0] += a.size / 16000
            deaf[1] = deaf[1] if deaf[1] is not None else time.monotonic() - t0[0]
        elif not muted and deaf[1] is not None:
            if deaf[0] > 0.4:
                log("DEAF", seconds=round(deaf[0], 2), start=round(deaf[1], 2))
            deaf[0], deaf[1] = 0.0, None
        push(pcm)

    eng._emit, eng.push_audio = emit_log, push_log
    try:
        box.ready.wait(30)
        box.session.button()                       # hands-free listening on, as the user would press the button once
        while time.monotonic() - t0[0] < seconds:
            time.sleep(0.2)
    finally:
        box.close()
    return events


# ----------------------------------------------------------------------------------------------------- the video
def _ts(t: float) -> str:
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


_HDR = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: You,Arial,30,&H0000FFFF,&H0,&H00000000,&H80000000,1,0,0,0,100,100,0,0,3,2,0,8,20,20,20,1
Style: Cortex,Arial,30,&H0000FF00,&H0,&H00000000,&H80000000,1,0,0,0,100,100,0,0,3,2,0,2,20,20,30,1
Style: Tool,Arial,22,&H00FFFFFF,&H0,&H00000000,&H80000000,0,0,0,0,100,100,0,0,3,2,0,2,20,20,90,1
Style: Deaf,Arial,22,&H004040FF,&H0,&H00000000,&H80000000,1,0,0,0,100,100,0,0,3,2,0,2,20,20,130,1
[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""


def captions(events: list[dict]) -> str:
    rows: list[str] = []

    def add(a: float, b: float, style: str, text: str) -> None:
        text = text.replace("{", "(").replace("}", ")")[:110]
        rows.append(f"Dialogue: 0,{_ts(a)},{_ts(b)},{style},,0,0,0,,{text}")

    ev = sorted(events, key=lambda e: e["t"])
    for i, e in enumerate(ev):
        t, k = e["t"], e["kind"]
        nxt = min([x["t"] for x in ev[i + 1:] if x["kind"] == k] + [t + 6])
        if k == "HEARD":
            add(t, max(t + 3, min(nxt, t + 7)), "You", "You: " + e["text"])
        elif k == "SAYS" and t > LEAD_S - 1:
            nxt_say = min([x["t"] - x.get("dur", 0) for x in ev[i + 1:] if x["kind"] == "SAYS"] + [t + 6])
            add(t - e.get("dur", 0), max(t, min(nxt_say - 0.05, t + 4)), "Cortex", "Cortex: " + e["text"])
        elif k == "TOOL":
            add(t, t + 4, "Tool", f"[tool] {e['name']} {json.dumps(e['args'], ensure_ascii=False)}")
        elif k == "GUIDE":
            add(t, t + 4, "Tool", f"[search] {e['state'].lower()} {e.get('target') or ''}")
        elif k == "DEAF":
            add(e["start"], e["start"] + max(2.5, e["seconds"]), "Deaf", f"[missed {e['seconds']:.1f} s of you: Cortex was talking]")
    return _HDR.format(w=W, h=H) + "\n".join(rows)


def render(cam: Path, mic: Path, events: list[dict], out: Path) -> None:
    ass = out.with_suffix(".ass")
    ass.write_text(captions(events), encoding="utf-8")
    # ffmpeg's filter parser wants forward slashes and an escaped drive colon
    p = str(ass.resolve()).replace("\\", "/").replace(":", "\\:")
    _ff("-i", str(cam), "-i", str(mic), "-vf", f"subtitles='{p}'", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-shortest", str(out))


# ----------------------------------------------------------------------------------------------------- the report
def markdown(name: str, r: dict) -> str:
    lines = [f"# {name}", ""]
    for k, c in r["checks"].items():
        mark = {True: "PASS", False: "FAIL", None: "?   "}[c["ok"]]
        lines.append(f"- {mark}  {k}" + (f" ({c['detail']})" if c["detail"] else ""))
    t, g = r["talk"], r["guide"]
    lines += ["", f"Cortex spoke {t['cues']} times, {t['talk_s']:.0f} s ({t['talk_frac'] * 100:.0f}% of the run), "
              f"longest {t['max_words']} words, mean {t['mean_words']:.1f}.",
              f"Search: found {g['found']}, lost {g['lost']}, restarted {g['restarts']}, said you're there {g['arrivals']} time(s).",
              f"Your speech thrown away while Cortex talked: {r['deaf_s']:.1f} s.", "", "| you said | status | tools | reply after |", "|---|---|---|---|"]
    for u in r["utterances"]:
        rep = "" if u["reply_s"] is None else f"{u['reply_s']:.1f} s"
        lines.append(f"| {u['text'] or '(not heard)'} @{u['t0']:.0f}s | {u['status']} | {', '.join(u['tools']) or '-'} | {rep} |")
    if "presence" in r:
        p = r["presence"]
        lines += ["", "In view -> found after: " + ", ".join(
            f"{i['start']:.0f}-{i['end']:.0f}s: " + ("never" if i["found_after_s"] is None else f"{i['found_after_s']:.1f} s")
            for i in p["intervals"])]
    return "\n".join(lines) + "\n"


def bench(video: Path, out: Path, labels: dict | None, server: str, runs: int = 1, engine_config: Path | None = None) -> list[dict]:
    out.mkdir(parents=True, exist_ok=True)
    name = video.stem
    work = out / f"{name}.work"
    cam, mic, total = prepare(video, work)
    # the user's speech by where the recording is loud; shifted already by LEAD_S because mic.wav carries the lead-in
    utt = speech_segments(mic)
    labels = dict(labels or {})
    for key in ("touch_at",):
        if key in labels:
            labels[key] = labels[key] + LEAD_S
    if "present" in labels:
        labels["present"] = [[a + LEAD_S, b + LEAD_S] for a, b in labels["present"]]
    results = []
    for i in range(runs):
        tag = f"{name}" if runs == 1 else f"{name}.run{i + 1}"
        events = run_box(cam, mic, total, server, work / f"box{i}", engine_config)
        (out / f"{tag}.events.json").write_text(json.dumps(events, ensure_ascii=False, indent=1), encoding="utf-8")
        r = score(events, utt, labels)
        (out / f"{tag}.report.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / f"{tag}.md").write_text(markdown(tag, r), encoding="utf-8")
        render(cam, mic, events, out / f"{tag}.mp4")
        print(markdown(tag, r))
        results.append(r)
    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--labels", type=Path, help="JSON next to the video by default (VIDEO.json) if it exists")
    ap.add_argument("--server", default="http://127.0.0.1:8080")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--engine-config", type=Path)
    a = ap.parse_args(argv)
    lab = a.labels or a.video.with_suffix(".json")
    labels = json.loads(lab.read_text(encoding="utf-8")) if lab.exists() else None
    bench(a.video, a.out, labels, a.server, a.runs, a.engine_config)
    return 0


if __name__ == "__main__":
    sys.exit(main())
