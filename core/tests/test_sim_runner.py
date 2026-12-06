"""The launcher, the device lister and `python -m cortex_core.sim`."""
import json
import sys
import threading
import time
import urllib.request

import pytest

from cortex_core.sim import devices, server
from cortex_core.sim.__main__ import main
from tests.fake_llama import FakeLlama

NEW = '''[dshow @ 000001] DirectShow video devices (some may be both video and audio devices)
[dshow @ 000001]  "Integrated Camera" (video)
[dshow @ 000001]     Alternative name "@device_pnp_\\\\?\\usb#vid_04f2"
[dshow @ 000001]  "OBS Virtual Camera" (video)
[dshow @ 000001] DirectShow audio devices
[dshow @ 000001]  "Microphone Array (Realtek(R) Audio)" (audio)
[dshow @ 000001]     Alternative name "@device_cm_{33D9A762}"
[dshow @ 000001]  "Webcam Mic" (audio, video)
'''
OLD = '''[dshow @ 02] DirectShow video devices
[dshow @ 02]  "USB Camera"
[dshow @ 02]     Alternative name "@device_pnp"
[dshow @ 02] DirectShow audio devices
[dshow @ 02]  "Line In (Realtek)"
'''


def test_dshow_new_and_old_layouts():
    d = devices.parse_dshow(NEW)
    assert d["video"] == ["Integrated Camera", "OBS Virtual Camera", "Webcam Mic"]
    assert d["audio"] == ["Microphone Array (Realtek(R) Audio)", "Webcam Mic"]
    assert devices.pick(d) == ("dshow:Integrated Camera", "dshow:Microphone Array (Realtek(R) Audio)")
    o = devices.parse_dshow(OLD)
    assert o == {"video": ["USB Camera"], "audio": ["Line In (Realtek)"]}
    assert devices.pick({"video": [], "audio": []}) == (None, None)


def test_list_dshow_without_ffmpeg_is_empty():
    assert devices.list_dshow(ffmpeg="definitely-not-ffmpeg") == {"video": [], "audio": []}


def test_server_command_and_find(tmp_path):
    exe = tmp_path / "llama.cpp" / server.LLAMA_TAG / "sub" / server.EXE
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    (tmp_path / "models").mkdir()
    with pytest.raises(server.SetupMissing, match="setup_pc"):
        server.LlamaServer.find(tmp_path)
    for n in (server.MODEL, server.MMPROJ):
        (tmp_path / "models" / n).write_text("")
    s = server.LlamaServer.find(tmp_path, port=9001, n_ctx=4096, threads=6)
    c = s.cmd
    assert c[0] == str(exe) and c[c.index("--port") + 1] == "9001" and c[c.index("-c") + 1] == "4096"
    assert c[c.index("-t") + 1] == "6" and "--mmproj" in c and c[c.index("--host") + 1] == "127.0.0.1"
    assert s.url == "http://127.0.0.1:9001"


def test_server_starts_waits_and_stops(tmp_path):
    fake = tmp_path / "fake.py"
    fake.write_text("import http.server,sys\n"
                    "class H(http.server.BaseHTTPRequestHandler):\n"
                    "  def do_GET(s): s.send_response(200); s.end_headers(); s.wfile.write(b'ok')\n"
                    "  def log_message(s,*a): pass\n"
                    "http.server.HTTPServer(('127.0.0.1', int(sys.argv[1])), H).serve_forever()\n")
    import socket
    with socket.socket() as k:
        k.bind(("127.0.0.1", 0))
        port = k.getsockname()[1]
    s = server.LlamaServer([sys.executable, str(fake), str(port)], port, tmp_path / "log" / "s.log")
    assert not s.healthy()
    with s:
        assert s.healthy() and s.proc.poll() is None
        p = s.proc
    assert p.poll() is not None and not s.healthy()


def test_server_that_dies_while_loading_is_reported(tmp_path):
    s = server.LlamaServer([sys.executable, "-c", "raise SystemExit(3)"], 1, tmp_path / "s.log")
    s.start()
    with pytest.raises(RuntimeError, match="exited with 3"):
        s.wait_ready(timeout=10)


def test_an_existing_server_is_used_not_started(tmp_path):
    with FakeLlama(lambda b: ["x"]) as f:
        s = server.LlamaServer(["does-not-exist"], int(f.url.rsplit(":", 1)[1]))
        s.start()
        assert s.proc is None


def test_main_refuses_without_dev_build(capsys):
    assert main([], env={}) == 2


def test_main_runs_the_box_until_quit(tmp_path, capsys):
    with FakeLlama(lambda b: ["Fine."]) as f:
        out = {}

        def run():
            out["rc"] = main(["--server-url", f.url, "--home", str(tmp_path / "box"), "--camera", "none", "--mic", "none",
                              "--speaker", "none", "--phone-port", "0", "--control-port", "8797", "--root", str(tmp_path)],
                             env={"CORTEX_DEV_BUILD": "1"})

        t = threading.Thread(target=run)
        t.start()
        for _ in range(100):
            try:
                st = json.loads(urllib.request.urlopen("http://127.0.0.1:8797/status", timeout=1).read())
                if st["started"]:
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("never came up")
        urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8797/quit", data=b"{}", method="POST"), timeout=2)
        t.join(15)
        assert not t.is_alive() and out["rc"] == 0
    assert "Cortex is up" in capsys.readouterr().out


def test_main_without_setup_says_so(tmp_path, capsys):
    assert main(["--root", str(tmp_path / "none")], env={"CORTEX_DEV_BUILD": "1"}) == 2
    assert "setup_pc" in capsys.readouterr().out
