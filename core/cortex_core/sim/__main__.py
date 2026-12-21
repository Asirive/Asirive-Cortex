"""python -m cortex_core.sim: the Cortex box on this PC (dev machines only).

    python -m cortex_core.sim --list-devices
    python -m cortex_core.sim                       webcam + mic (first DirectShow devices), Windows voice, ToF scene "clear"
    python -m cortex_core.sim --camera file:walk.mp4 --mic file:ask.wav --speaker none
    python -m cortex_core.sim --tui                 with the live TUI instead of the console log

llama-server is started for you (scripts/sim/setup_pc.ps1 puts it and the model under %LOCALAPPDATA%\\cortex-sim), or
use --server-url for one already running. Poke the box with the control endpoint (see sim/control.py)."""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Mapping, Optional

REFUSAL = "The PC simulation is for developer machines only (set CORTEX_DEV_BUILD=1)."


def parser() -> argparse.ArgumentParser:
    from cortex_core.sim.server import PORT, default_root

    p = argparse.ArgumentParser(prog="python -m cortex_core.sim", description=__doc__.split("\n\n")[0])
    p.add_argument("--root", type=Path, default=None, help=f"where setup_pc.ps1 installed llama.cpp and the model (default {default_root()})")
    p.add_argument("--home", type=Path, default=None, help="the box's state dir (default <root>/box)")
    p.add_argument("--camera", default="auto", help='"auto" (first webcam), "dshow:<name>", "file:<path>", "none"')
    p.add_argument("--mic", default="auto", help='"auto" (first microphone), "dshow:<name>", "file:<path>", "none"')
    p.add_argument("--speaker", default="auto", help="auto (Windows voice) | none | sapi | cmd:<command line reading stdin>")
    p.add_argument("--list-devices", action="store_true", help="list webcams and microphones and exit")
    p.add_argument("--scene", default="clear", help="ToF scenario at start")
    p.add_argument("--server-url", default="", help="use a llama-server already running there instead of starting one")
    p.add_argument("--port", type=int, default=PORT, help="llama-server port when starting one")
    p.add_argument("--n-ctx", type=int, default=8192)
    p.add_argument("--threads", type=int, default=0, help="llama.cpp CPU threads (0 = its default)")
    p.add_argument("--gpu-layers", type=int, default=99, help="0 = CPU only")
    p.add_argument("--engine-config", type=Path, default=None, help="the box's engine.json (tool_bias, vad_hangover_ms...)")
    p.add_argument("--nav-bundles", type=Path, default=None, help="nav bundle dir (newest used); none = no brain, as on a box without a map")
    p.add_argument("--tools", default="")
    p.add_argument("--max-tokens", type=int, default=0)
    p.add_argument("--phone-port", type=int, default=8765, help="phone-link port for the companion app (0 = off)")
    p.add_argument("--claim-code", default="", help="the code printed for the box, so the app can claim it")
    p.add_argument("--control-port", type=int, default=8799, help="localhost control endpoint (0 = off)")
    p.add_argument("--no-safety", action="store_true")
    p.add_argument("--no-gateway", action="store_true", help="do not dial the fleet gateway after the app pairs the box")
    p.add_argument("--tui", action="store_true", help="the live TUI (Textual) instead of the console log")
    return p


def resolve_devices(a: argparse.Namespace) -> tuple[Optional[str], Optional[str]]:
    from cortex_core.sim import devices

    cam, mic = a.camera, a.mic
    if "auto" in (cam, mic):
        found = devices.pick(devices.list_dshow())
        if cam == "auto":
            cam = found[0]
        if mic == "auto":
            mic = found[1]
    return (None if cam in (None, "none") else cam), (None if mic in (None, "none") else mic)


def console_log(box, stop: threading.Event) -> None:
    """Prints what the TUI would show: finished conversation turns, the log lines, glasses warnings."""
    printed: set[int] = set()
    seen_log = seen_ev = 0
    while not stop.wait(0.4):
        with box.session.lock:
            turns, log = list(box.session.state.turns), list(box.session.state.log)
        for t in turns:
            if t.done and id(t) not in printed:
                printed.add(id(t))
                print(f"{'you   ' if t.who == 'you' else 'cortex'}: {t.text}" + (f"  [{t.note}]" if t.note else ""), flush=True)
        for line in log[seen_log:]:
            print(f"  . {line}", flush=True)
        seen_log = len(log)  # the log is a bounded deque: if it wrapped, new lines before this point are skipped
        ev = list(box.glasses.events)
        for e in ev[seen_ev:]:
            print(f"  ~ glasses {e[1]} {e[2]} {e[3]}".rstrip(), flush=True)
        seen_ev = len(ev)


def main(argv: Optional[list[str]] = None, env: Mapping[str, str] = os.environ) -> int:
    if env.get("CORTEX_DEV_BUILD") != "1":
        print(REFUSAL)
        return 2
    a = parser().parse_args(argv)
    from cortex_core.sim import devices
    from cortex_core.sim.server import LlamaServer, SetupMissing, default_root

    if a.list_devices:
        d = devices.list_dshow()
        print("cameras:    " + (", ".join(f'dshow:{n}' for n in d["video"]) or "none found (is ffmpeg on PATH?)"))
        print("microphones: " + (", ".join(f'dshow:{n}' for n in d["audio"]) or "none found"))
        return 0
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    root = a.root or default_root()
    srv = None
    url = a.server_url
    if not url:
        try:
            srv = LlamaServer.find(root, port=a.port, n_ctx=a.n_ctx, threads=a.threads, gpu_layers=a.gpu_layers)
        except SetupMissing as e:
            print(e)
            return 2
        url = srv.url
    from cortex_core.sim.box import BoxConfig, SimBox
    from cortex_core.sim.control import ControlServer

    cam, mic = resolve_devices(a)
    cfg = BoxConfig(home=a.home or root / "box", server_url=url, camera=cam, mic=mic, speaker=a.speaker, scene=a.scene,
                    engine_config=a.engine_config, nav_bundles=a.nav_bundles, tools=a.tools, max_tokens=a.max_tokens,
                    phone_port=a.phone_port, claim_code=a.claim_code, safety=not a.no_safety, gateway=not a.no_gateway)
    box = ctl = None
    try:
        if srv is not None:
            print(f"starting llama-server (the model takes a while to load) · log {srv.log_path}", flush=True)
            srv.start()
            srv.wait_ready()
        print(f"camera {cam or 'none'} · mic {mic or 'none'} · speaker {a.speaker} · scene {a.scene}", flush=True)
        box = SimBox(cfg).start()
        if a.control_port:
            ctl = ControlServer(box, a.control_port).start()
        print(f"Cortex is up. phone link :{box.phone_port or 'off'} · control http://127.0.0.1:{ctl.port if ctl else 'off'}/status"
              f" · {'brain on' if box.brain else 'no nav bundle: tools off'}", flush=True)
        if a.tui:
            from cortex_core.tui.live_app import LiveTUI
            from cortex_core.tui.state import Collector
            LiveTUI(box.session, Collector(cfg.home)).run()
        else:
            t = threading.Thread(target=console_log, args=(box, box.stop_event), daemon=True)
            t.start()
            print("Ctrl+C stops. Button: POST /button on the control endpoint (see sim/control.py).", flush=True)
            try:
                while not box.stop_event.wait(0.5):
                    pass
            except KeyboardInterrupt:
                pass
    finally:
        if ctl is not None:
            ctl.close()
        if box is not None:
            box.close()
        if srv is not None:
            srv.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
