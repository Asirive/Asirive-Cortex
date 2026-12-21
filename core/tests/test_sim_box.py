"""The whole simulated box (real brain host, safety service, phone link) on a fake llama-server."""
import asyncio
import base64
import json
import time
import urllib.request

import pytest
import websockets

from cortex_core.link import identity, phone_link as pl
from cortex_core.sim import sensors as S
from cortex_core.sim.box import BoxConfig, SimBox
from cortex_core.sim.control import ControlServer
from cortex_core.sim.speaker import NullSpeaker
from tests.fake_llama import FakeLlama
from tests.test_phone_link import cert_for


def wait(cond, timeout=8.0, step=0.05):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = cond()
        if v:
            return v
        time.sleep(step)
    raise AssertionError("timed out")


@pytest.fixture
def box(tmp_path):
    srv = FakeLlama(lambda b: ["Fine."])
    cfg = BoxConfig(home=tmp_path / "box", server_url=srv.url, speaker="none", phone_port=-1, beacon_dest="127.0.0.1",
                    claim_code="K7Q2-4TXD", ready_say=False)
    b = SimBox(cfg, speaker=NullSpeaker()).start()
    ctl = ControlServer(b, 0).start()
    b.ctl = ctl
    assert b.ready.wait(10)  # "Cortex ready." said
    wait(lambda: not b.status().get("talking"))
    yield b
    ctl.close()
    b.close()
    srv.close()


def call(box, path, body=None):
    url = f"http://127.0.0.1:{box.ctl.port}{path}"
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read())


def test_status_and_brain_without_a_map(box):
    st = call(box, "/status")
    assert st["started"] and st["brain"] is True and st["scene"] == "clear" and st["paired"] is False
    assert "overhang" in st["scenes"] and st["power"]["emulated"]
    assert any("map" in p for p in st["problems"])


def test_button_toggles_listening(box):
    assert call(box, "/button", {})["result"] == "listen"
    assert call(box, "/status")["listening"] is True
    assert call(box, "/button", {})["result"] == "stop listening"
    call(box, "/pause", {})
    wait(lambda: box.host.paused, timeout=5)  # the host reads the owner's flag every 2 s
    assert call(box, "/button", {})["result"] == "paused"
    call(box, "/resume", {})


def test_gps_fix_reaches_the_session(box):
    r = call(box, "/gps", {"lat": 1.35, "lon": 103.8, "acc_m": 5})
    assert r["ok"]
    assert call(box, "/status")["last_fix"]["lat"] == 1.35
    assert call(box, "/gps", {"lat": 999, "lon": 0, "acc_m": 5})["ok"] is False


def test_typed_question_gets_an_answer(box):
    call(box, "/ask", {"text": "hello"})
    st = wait(lambda: (lambda s: s if any(t["who"] == "cortex" and t["done"] for t in s["turns"]) else None)(call(box, "/status")))
    assert [t["text"] for t in st["turns"] if t["who"] == "cortex"][-1] == "Fine."


def test_scenario_drives_the_real_safety_service(box, monkeypatch):
    S.SCENARIOS["near"] = S.Scene([S.Box((-0.3, 2.2, 1.0), (0.3, 2.8, 2.0))])
    try:
        assert call(box, "/scenario", {"name": "near"})["scene"] == "near"
        st = wait(lambda: (lambda s: s if s["haptics"] else None)(call(box, "/status")), timeout=10)
        assert st["haptics"][0][:2] == ["haptic", "ahead"] or st["haptics"][0][0] == "ahead"
        call(box, "/scenario", {"name": "dead"})
        st = wait(lambda: (lambda s: s if s["safety"]["degraded"] else None)(call(box, "/status")), timeout=10)
        assert st["safety"]["reason"] == "no frames"
    finally:
        del S.SCENARIOS["near"]
    assert call(box, "/scenario", {"name": "nope"})["ok"] is False


def test_power_and_bad_pokes(box):
    assert call(box, "/power", {"battery_pct": 7, "charging": True})["power"]["battery_pct"] == 7
    assert call(box, "/power", {"bogus": 1})["ok"] is False
    assert call(box, "/nothing", {})["ok"] is False
    assert call(box, "/say", {})["ok"] is False


def test_the_app_pairs_and_presses_the_button_and_sends_gps(box):
    async def app():
        async with websockets.connect(f"ws://127.0.0.1:{box.phone_port}") as ws:
            hello = json.loads(await ws.recv())["hello"]
            assert hello["paired"] is False and hello["box_tail"] == "4TXD"
            nonce = hello["nonce"]
            key = identity.load_or_create_key(f"{box.identity_dir}/device.key")
            secret = b"s" * 32
            reply = {"device_id": "d1", "device_token": "tok", "device_cert_pem": cert_for(key), "command_public_key": "ab"}
            rid = 0

            async def send(op, args, signed=True):
                nonlocal rid
                rid += 1
                r = {"id": rid, "op": op, "args": args}
                if signed:
                    r["mac"] = pl.sign(secret, nonce, rid, op, args)
                await ws.send(json.dumps(r))
                return json.loads(await ws.recv())

            assert (await send("provision", {"reply": reply, "link_secret": base64.b64encode(secret).decode(),
                                             "claim_code": "k7q2-4txd", "gateway_ws_url": "wss://gw.example/ws"}, False))["ok"]
            assert (await send("button", {"kind": "tap"}))["ok"]
            assert (await send("location", {"lat": 1.3, "lon": 103.9, "acc_m": 8}))["ok"]
            assert (await send("test", {"kind": "vibrate"}))["ok"]
            assert (await send("fit", {"action": "set", "eye_height_m": 1.5}))["ok"]
            assert (await send("pause", {"confirmed": True}))["ok"]

    asyncio.run(app())
    st = call(box, "/status")
    assert st["paired"] and st["listening"] is True and st["last_fix"]["lon"] == 103.9
    assert ["test", "both"] in [h[:2] for h in st["haptics"]]
    assert st["paused"] is True
    assert json.loads(open(box.fit_path).read())["sensor_height_m"] == 1.5
    wait(lambda: box.glasses.world.h == 1.5, timeout=8)  # the safety service reloads it; the emulated wearer follows


def test_the_fit_changes_the_emulated_wearer(box):
    json.dump({"version": 1, "sensor_height_m": 1.9}, open(box.fit_path, "w"))
    wait(lambda: box.glasses.world.h == 1.9, timeout=8)


def test_brain_runs_tool_calls_on_the_sim_engine(tmp_path):
    """With a map the real Brain is on: the model's tool call runs the real nav tool and its result goes back."""
    import nav_city

    home = tmp_path / "box"
    nav_city.make(home / "nav" / "bundles")

    def lm(b):
        p = b["prompt"]["prompt_string"] if isinstance(b["prompt"], dict) else b["prompt"]
        if "<tool_response>" in p:
            return ["I found Northpoint."]
        return ['<tool_call>\n<function=search_places>\n<parameter=query>\nNorthpoint\n</parameter>\n</function>\n</tool_call>']

    srv = FakeLlama(lm)
    cfg = BoxConfig(home=home, server_url=srv.url, speaker="none", phone_port=0, ready_say=False)
    with SimBox(cfg, speaker=NullSpeaker()) as b:
        assert b.brain is not None
        assert b.ready.wait(10)
        b.session.ask("take me to Northpoint")
        try:
            wait(lambda: any(t.who == "cortex" and t.done and "Northpoint" in t.text for t in b.session.state.turns))
        except AssertionError:
            raise AssertionError(f"turns={[(t.who, t.text, t.done) for t in b.session.state.turns]} log={list(b.session.state.log)} "
                                 f"tools={list(b.session.state.tools)} status={b.status()['engine']}")
        assert "<tool_response>" in srv.prompt_of(-1)
        assert "search_places" in str(list(b.session.state.tools))
    srv.close()


def test_the_heartbeat_to_the_gateway_reports_the_simulated_box_not_a_placeholder(box):
    from cortex_core.contracts.gen.cortex.v1 import session_pb2 as pb
    hb = box.heartbeat()
    s = box.status()
    assert hb.battery_pct == round(s["power"]["battery_pct"]) and hb.charging == s["power"]["charging"]
    assert abs(hb.soc_temp_c - s["power"]["temp_c"]) < 0.1
    assert hb.safety == pb.SafetyState.SAFETY_STATE_OK and hb.brain == pb.BrainMode.BRAIN_MODE_LOCAL
    assert hb.mic_muted is False and hb.firmware_version == "sim"
    open(box.cfg.path("run", "mic.muted"), "w").close()
    assert box.heartbeat().mic_muted is True


def test_the_gateway_service_runs_only_when_asked(tmp_path):
    cfg = BoxConfig(home=tmp_path / "b", phone_port=-1, speaker="none")
    assert cfg.gateway is False
