"""A localhost HTTP endpoint to poke the emulated box. JSON in, JSON out, 127.0.0.1 only.

  GET  /status                      everything: engine, safety, power, phone link, conversation tail
  POST /button                      the glasses button (listen on/off, or cut Cortex off while it talks)
  POST /ask      {"text": ...}      type a question (as in the TUI)
  POST /say      {"text": ...}      Cortex says this sentence
  POST /gps      {"lat","lon","acc_m"[,"speed","course"]}   one GPS fix, as the phone would send
  POST /gps/replay {"path": ..., "speed": 1}   replay a recorded walk (jsonl of fixes) in the background
  POST /scenario {"name": "overhang"}   ToF scene: clear wall overhang overhang_left overhang_right pole covered dead error
  POST /power    {"battery_pct","charging","temp_c","load"}   any of them
  POST /pause, /resume              the owner's pause (as from the app)
  POST /mute {"on": true}           the owner's mic mute
  POST /history/reset               clear the conversation history
  POST /quit                        stop the simulation
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

from cortex_core.link import gps


class ControlServer:
    def __init__(self, box, port: int = 8799):
        self.box = box
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj, code=200):
                raw = json.dumps(obj, default=str).encode()
                self.send_response(code)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.path.rstrip("/") == "/status":
                    self._send(outer.box.status())
                else:
                    self._send({"ok": False, "error": "not found"}, 404)

            def do_POST(self):
                try:
                    n = int(self.headers.get("content-length") or 0)
                    body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                    if not isinstance(body, dict):
                        raise ValueError("body must be an object")
                    self._send(outer.handle(self.path.rstrip("/"), body))
                except KeyError as e:
                    self._send({"ok": False, "error": f"unknown {e}"}, 404)
                except (ValueError, TypeError, gps.FixError) as e:
                    self._send({"ok": False, "error": str(e)}, 400)
                except Exception as e:  # noqa: BLE001 - a poke must never kill the sim
                    self._send({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self._th: Optional[threading.Thread] = None

    def handle(self, path: str, a: dict) -> dict:
        b = self.box
        if path == "/button":
            return {"ok": True, "result": b.press_button()}
        if path == "/ask":
            b.session.ask(str(a.get("text", "")))
            return {"ok": True}
        if path == "/say":
            b.speak(str(a["text"]))
            return {"ok": True}
        if path == "/gps":
            b.on_fix(gps.parse_fix(a))
            return {"ok": True}
        if path == "/gps/replay":
            fixes = list(gps.replay(a["path"], 0))
            speed = float(a.get("speed", 1))

            def run() -> None:
                prev = None
                for f in fixes:
                    if b.stop_event.is_set():
                        return
                    if prev is not None and speed > 0 and f["t"] > prev:
                        b.stop_event.wait((f["t"] - prev) / speed)
                    prev = f["t"]
                    b.on_fix(dict(f, t=__import__("time").time()))
            threading.Thread(target=run, name="gps-replay", daemon=True).start()
            return {"ok": True, "fixes": len(fixes)}
        if path == "/scenario":
            b.glasses.set_scene(str(a["name"]))
            return {"ok": True, "scene": b.glasses.scene_name}
        if path == "/power":
            b.power.set(**a)
            return {"ok": True, "power": b.power.status()}
        if path in ("/pause", "/resume", "/mute"):
            from cortex_core.link.phone_link import FileControls
            c = FileControls(b.run_dir)
            {"/pause": c.pause_assistant, "/resume": c.resume_assistant}.get(path, lambda: c.set_mic_muted(bool(a.get("on", True))))()
            return {"ok": True}
        if path == "/history/reset":
            b.session.reset_history()
            return {"ok": True}
        if path == "/quit":
            b.stop_event.set()
            return {"ok": True}
        raise KeyError(path)

    def start(self) -> "ControlServer":
        self._th = threading.Thread(target=self.httpd.serve_forever, name="sim-control", daemon=True)
        self._th.start()
        return self

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
