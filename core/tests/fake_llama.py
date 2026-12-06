"""A fake llama-server for the PC-simulation tests: /health, /props and a streaming /completion.

    with FakeLlama(lambda body: ["Hello", " there."]) as srv:
        SimEngine(cfg, srv.url)
        srv.requests[-1]   # the JSON body the engine sent

The responder gets the request body and returns the list of text pieces to stream, or a dict
{"pieces": [...], "top": [{"token": ..., "logprob": ...}, ...]} to also send first-token log-probs.
`delay` makes each piece take that long (to test cutting an answer)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MARKER = "<__media_test__>"


class FakeLlama:
    def __init__(self, responder, vision=True, delay=0.0):
        self.responder, self.vision, self.delay = responder, vision, delay
        self.requests: list[dict] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, obj, code=200):
                raw = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.path == "/health":
                    self._json({"status": "ok"})
                elif self.path == "/props":
                    self._json({"media_marker": MARKER, "modalities": {"vision": outer.vision, "audio": True}})
                else:
                    self._json({}, 404)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                outer.requests.append(body)
                out = outer.responder(body)
                top = None
                if isinstance(out, dict):
                    out, top = out["pieces"], out.get("top")
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                try:
                    for i, p in enumerate(out):
                        ch = {"content": p, "stop": False}
                        if i == 0 and top is not None:
                            ch["completion_probabilities"] = [{"top_logprobs": top}]
                        self.wfile.write(b"data: " + json.dumps(ch).encode() + b"\n\n")
                        self.wfile.flush()
                        if outer.delay:
                            threading.Event().wait(outer.delay)
                    self.wfile.write(b"data: " + json.dumps({"content": "", "stop": True}).encode() + b"\n\n")
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def prompt_of(self, i=-1) -> str:
        p = self.requests[i]["prompt"]
        return p["prompt_string"] if isinstance(p, dict) else p

    def media_of(self, i=-1) -> list:
        p = self.requests[i]["prompt"]
        return p.get("multimodal_data", []) if isinstance(p, dict) else []

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
