import asyncio
import base64
import json
import os

import websockets

from cortex_core.contracts import local_pb2 as lp
from cortex_core.link import phone_link as pl
from cortex_core.link.owner_control import OwnerControl


class Rec:
    def __init__(self): self.calls = []
    def __getattr__(self, n): return lambda *a: self.calls.append((n, *a))


class Hooks:
    def __init__(self): self.tests, self.net, self.installed = [], True, []
    def internet_ok(self): return self.net
    def play_test(self, k): self.tests.append(k); return True
    def install_update(self, m): self.installed.append(m); return True
    def code_tail(self): return "4TXD"
    def claim_code(self): return "K7Q2-4TXD"


def cert_for(key) -> str:
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.x509.oid import NameOID
    n = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "d1")])
    now = datetime.now(timezone.utc)
    c = (x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(key.public_key())
         .serial_number(1).not_valid_before(now).not_valid_after(now + timedelta(days=30)).sign(key, hashes.SHA256()))
    return c.public_bytes(serialization.Encoding.PEM).decode()


def reply_for(link):
    from cortex_core.link import identity
    key = identity.load_or_create_key(os.path.join(link.dir, "device.key"))
    return {"device_id": "d1", "device_token": "tok", "device_cert_pem": cert_for(key), "command_public_key": "ab"}


REPLY = {"device_id": "d1", "device_token": "tok", "device_cert_pem": "CERT", "command_public_key": "ab"}
SECRET = b"s" * 32


def mk(tmp_path):
    rec = Rec()
    link = pl.PhoneLink(str(tmp_path), None, Hooks(), "wss://gw.example:8443/ws/device")
    link.control = OwnerControl(rec, link.paired)
    return link, rec


def req(rid, op, args=None, secret=None, nonce="n"):
    r = {"id": rid, "op": op, "args": args or {}}
    if secret:
        r["mac"] = pl.sign(secret, nonce, rid, op, r["args"])
    return json.dumps(r)


def provision(link, rid=1):
    return link.handle(req(rid, "provision", {"reply": reply_for(link), "link_secret": base64.b64encode(SECRET).decode(), "claim_code": "k7q2-4txd"}), "n", {})


def test_hello_gives_key_and_tail_and_is_unpaired(tmp_path):
    link, _ = mk(tmp_path)
    h = link.hello("n")["hello"]
    assert h["paired"] is False and h["box_tail"] == "4TXD" and base64.b64decode(h["public_key"])


def test_unpaired_refuses_commands(tmp_path):
    link, rec = mk(tmp_path)
    assert link.handle(req(1, "pause", {"confirmed": True}), "n", {})["error"] == "not paired" and rec.calls == []


def test_provision_once_then_locked(tmp_path):
    link, _ = mk(tmp_path)
    assert provision(link)["ok"] and link.paired()
    assert os.stat(tmp_path / "link.secret").st_mode & 0o777 == 0o600
    other = {"reply": reply_for(link), "link_secret": base64.b64encode(b"x" * 32).decode(), "claim_code": "K7Q2-4TXD"}
    assert link.handle(req(2, "provision", other), "n", {})["error"] == "already paired"


def test_bad_provision_is_rejected_and_stores_nothing(tmp_path):
    link, _ = mk(tmp_path)
    assert not link.handle(req(1, "provision", {"reply": REPLY, "link_secret": base64.b64encode(b"short").decode(), "claim_code": "K7Q24TXD"}), "n", {})["ok"]
    assert not link.paired()


def test_a_certificate_for_another_key_is_refused(tmp_path):
    link, _ = mk(tmp_path)
    from cryptography.hazmat.primitives.asymmetric import ec
    other = dict(reply_for(link), device_cert_pem=cert_for(ec.generate_private_key(ec.SECP256R1())))
    r = link.handle(req(1, "provision", {"reply": other, "link_secret": base64.b64encode(SECRET).decode(), "claim_code": "k7q2-4txd"}), "n", {})
    assert r["error"] == "certificate is not for this box" and not link.paired()


def test_wrong_or_missing_claim_code_is_refused(tmp_path):
    link, _ = mk(tmp_path)
    for code in ("ZZZZ-ZZZZ", None):
        a = {"reply": reply_for(link), "link_secret": base64.b64encode(SECRET).decode()}
        if code: a["claim_code"] = code
        assert link.handle(req(1, "provision", a), "n", {})["error"] == "wrong claim code"
    assert not link.paired()


def test_repeating_the_same_provision_is_fine_a_different_one_is_not(tmp_path):
    link, _ = mk(tmp_path)
    r = reply_for(link)
    a = {"reply": r, "link_secret": base64.b64encode(SECRET).decode(), "claim_code": "K7Q2-4TXD"}
    assert link.handle(req(1, "provision", a), "n", {})["ok"]
    assert link.handle(req(2, "provision", a), "n", {})["ok"]
    b = dict(a, link_secret=base64.b64encode(b"t" * 32).decode())
    assert link.handle(req(3, "provision", b), "n", {})["error"] == "already paired"


def test_a_failed_save_leaves_nothing_half_done(tmp_path, monkeypatch):
    link, _ = mk(tmp_path)
    monkeypatch.setattr(pl.provision, "save", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    a = {"reply": reply_for(link), "link_secret": base64.b64encode(SECRET).decode(), "claim_code": "K7Q2-4TXD"}
    assert link.handle(req(1, "provision", a), "n", {})["error"] == "box could not save"
    assert not os.path.exists(tmp_path / "link.secret")


def test_unsigned_or_wrongly_signed_commands_do_nothing(tmp_path):
    link, rec = mk(tmp_path)
    provision(link)
    st = {}
    assert link.handle(req(2, "pause", {"confirmed": True}), "n", st)["error"] == "bad signature"
    assert link.handle(req(2, "pause", {"confirmed": True}, secret=b"x" * 32), "n", st)["error"] == "bad signature"
    assert link.handle(req(2, "pause", {"confirmed": True}, secret=SECRET, nonce="other"), "n", st)["error"] == "bad signature"
    assert rec.calls == []


def test_pause_needs_confirmation_and_replay_is_refused(tmp_path):
    link, rec = mk(tmp_path)
    provision(link)
    st = {}
    assert link.handle(req(2, "pause", {}, SECRET), "n", st)["error"] == "user confirmation required"
    ok = link.handle(req(3, "pause", {"confirmed": True}, SECRET), "n", st)
    assert ok["ok"] and ok["paused"] and rec.calls == [("pause_assistant",)]
    assert link.handle(req(3, "pause", {"confirmed": True}, SECRET), "n", st)["error"] == "replayed request"
    assert link.handle(req(4, "status", {}, SECRET), "n", st)["paused"] is True
    assert link.handle(req(5, "resume", {}, SECRET), "n", st)["ok"]


def test_test_internet_install_ops(tmp_path):
    link, _ = mk(tmp_path)
    provision(link)
    st = {}
    assert link.handle(req(2, "test", {"kind": "sound"}, SECRET), "n", st)["ok"]
    assert not link.handle(req(3, "test", {"kind": "boom"}, SECRET), "n", st)["ok"]
    link.hooks.net = False
    assert link.handle(req(4, "internet", {}, SECRET), "n", st)["internet"] is False
    assert link.handle(req(5, "install", {"manifest": {"release_id": "r1"}}, SECRET), "n", st)["ok"]
    assert link.hooks.installed == [{"release_id": "r1"}]


def test_garbage_never_raises(tmp_path):
    link, _ = mk(tmp_path)
    for raw in ["", "{", "[]", '{"id":"x","op":1}', '{"id":1}']:
        assert link.handle(raw, "n", {})["ok"] is False


def test_over_a_real_socket(tmp_path):
    async def go():
        link, _ = mk(tmp_path)
        stop = asyncio.Event()
        srv = asyncio.create_task(link.serve("127.0.0.1", 18765, stop))
        await asyncio.sleep(0.2)
        async with websockets.connect("ws://127.0.0.1:18765") as ws:
            hello = json.loads(await ws.recv())["hello"]
            await ws.send(req(1, "provision", {"reply": reply_for(link), "link_secret": base64.b64encode(SECRET).decode(), "claim_code": "k7q2-4txd"}))
            assert json.loads(await ws.recv())["ok"]
            await ws.send(req(2, "status", {}, SECRET, hello["nonce"]))
            assert json.loads(await ws.recv())["internet"] is True
        stop.set()
        await srv
    asyncio.run(go())


def test_beacon_announces_the_port_without_secrets(tmp_path):
    import socket
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 18766))
    rx.settimeout(3)

    async def go():
        link, _ = mk(tmp_path)
        stop = asyncio.Event()
        srv = asyncio.create_task(link.serve("127.0.0.1", 18767, stop, 18766, "127.0.0.1"))
        data = await asyncio.to_thread(lambda: rx.recvfrom(512)[0])
        stop.set()
        await srv
        return json.loads(data)
    assert asyncio.run(go()) == {"cortex": 1, "port": 18767}


def test_file_controls_set_and_clear_flags(tmp_path):
    from cortex_core.link.phone_link import FileControls
    c = FileControls(str(tmp_path))
    c.pause_assistant()
    assert (tmp_path / "assistant.paused").exists()
    c.resume_assistant()
    assert not (tmp_path / "assistant.paused").exists()


def test_signature_vectors_shared_with_the_app():
    # apps/mobile/test/box_link_test.dart asserts the same strings; change both together.
    s = b"s" * 32
    assert pl.sign(s, "n", 2, "pause", {"confirmed": True}) == "C0GUpVRfHtxaaR7wwcwbuAkTC2kYH4SEvCkmahdjKH8="
    m = {"manifest": {"b": [1, {"z": 'é"', "a": None}], "a": 1.5}}
    assert pl.sign(s, "n", 3, "install", m) == "y3iE7zQCJ7qkRBNjs+XilTXBAe89c26sTR9P1dhSP6s="


def test_talk_button_from_the_app(tmp_path):
    """The app's big talk button is the glasses button: a signed op that writes a tap to the brain's pipe."""
    link, _ = mk(tmp_path)
    presses = []
    link.on_button = lambda kind: presses.append(kind)
    assert not link.handle(req(1, "button", {"kind": "tap"}), "n", {})["ok"]  # unpaired, unsigned: nothing
    provision(link)
    st = {}
    assert link.handle(req(2, "button", {"kind": "tap"}, SECRET), "n", st)["ok"]
    assert not link.handle(req(3, "button", {"kind": "boom"}, SECRET), "n", st)["ok"]
    assert presses == ["tap"]
    link.on_button = None
    assert not link.handle(req(4, "button", {"kind": "tap"}, SECRET), "n", st)["ok"]


def test_button_sink_writes_the_fifo(tmp_path):
    from cortex_core.link.__main__ import button_sink
    fifo = tmp_path / "button.fifo"
    os.mkfifo(fifo)
    r = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
    button_sink(str(fifo))("tap")
    assert os.read(r, 100).startswith(b"tap ")
    os.close(r)
    button_sink(str(tmp_path / "none.fifo"))("tap")  # brain not running: dropped, never raises


def test_fit_op_reads_and_sets_the_eye_height(tmp_path):
    """Setup asks the wearer's height; the app sends the eye height; safety reads the file (test_safety_fit.py)."""
    link, _ = mk(tmp_path)
    link.fit_path = str(tmp_path / "safety.json")
    assert not link.handle(req(1, "fit", {"action": "get"}), "n", {})["ok"]  # unpaired, unsigned: nothing
    provision(link)
    st = {}
    r = link.handle(req(2, "fit", {"action": "get"}, SECRET), "n", st)
    assert r["ok"] and r["eye_height_m"] == 1.6 and r["set"] is False
    assert link.handle(req(3, "fit", {"action": "set", "eye_height_m": 1.48}, SECRET), "n", st)["ok"]
    r = link.handle(req(4, "fit", {"action": "get"}, SECRET), "n", st)
    assert r["eye_height_m"] == 1.48 and r["set"] is True
    for bad in (0.5, 3, "1.5", None, True):
        r = link.handle(req(5 + [0.5, 3, "1.5", None, True].index(bad), "fit", {"action": "set", "eye_height_m": bad}, SECRET), "n", st)
        assert not r["ok"] and "height" in r["error"]
    assert not link.handle(req(20, "fit", {"action": "dance"}, SECRET), "n", st)["ok"]
    assert link.handle(req(21, "fit", {"action": "get"}, SECRET), "n", st)["eye_height_m"] == 1.48
    link.fit_path = None
    assert link.handle(req(22, "fit", {"action": "get"}, SECRET), "n", st)["error"] == "fit not available"


def test_beacon_on_windows_goes_to_every_adapters_broadcast_not_just_the_default_one():
    # Windows has no SO_BINDTODEVICE, and 255.255.255.255 leaves by one adapter only (here VirtualBox's), so the phone on
    # Wi-Fi never hears the box.
    nics = [("192.168.56.1", "255.255.255.0"), ("192.168.0.21", "255.255.255.0"), ("127.0.0.1", "255.0.0.0"),
            ("169.254.3.4", "255.255.0.0"), ("10.1.2.3", "255.255.254.0")]
    assert pl.beacon_dests("255.255.255.255", nics, windows=True) == [
        "255.255.255.255", "192.168.56.255", "192.168.0.255", "10.1.3.255"]
    assert pl.beacon_dests("255.255.255.255", nics, windows=False) == ["255.255.255.255"]   # the board pins the cable
    assert pl.beacon_dests("127.0.0.1", nics, windows=True) == ["127.0.0.1"]                # a test's own destination


def test_a_phone_that_vanishes_without_a_close_frame_is_a_quiet_disconnect(tmp_path):
    # the app going to the background or Wi-Fi dropping ends the socket abruptly; that is not a server error
    import websockets.exceptions

    class Gone:
        def __init__(self):
            self.sent = []

        async def send(self, m):
            self.sent.append(m)

        def __aiter__(self):
            return self

        async def __anext__(self):
            raise websockets.exceptions.ConnectionClosedError(None, None)

    async def go():
        link, _ = mk(tmp_path)
        ws = Gone()
        await link._conn(ws)           # must return, not raise
        return ws
    ws = asyncio.run(go())
    assert len(ws.sent) == 1 and "hello" in ws.sent[0]
