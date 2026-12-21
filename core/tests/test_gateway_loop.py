"""The box's gateway connect loop, shared by the board's link service and the PC simulator: wait until paired, then dial
the gateway with what the claim stored, and stay connected until stopped."""
import asyncio

from cortex_core.link import gateway_loop
from cortex_core.link.provision import Provisioning

P = Provisioning("ALPHA-6024", "tok", "wss://infra.example/ws/device", "", "/d/device.key", "/d/device.crt", "/d/ca.pem")


class FakeClient:
    made = []

    def __init__(self, url, device_id, token, ssl_context, info, handlers, verifier=None):
        self.args = (url, device_id, token, ssl_context, info, handlers, verifier)
        self.ran = asyncio.Event()
        self.stopped = False
        FakeClient.made.append(self)

    async def run_forever(self):
        self.ran.set()
        await asyncio.sleep(3600)

    def stop(self):
        self.stopped = True


def run(coro):
    return asyncio.run(coro)


def test_it_waits_while_unpaired_then_connects_with_what_the_claim_stored():
    FakeClient.made = []
    state = {"p": None, "renewed": 0}

    async def go():
        stop = asyncio.Event()
        task = asyncio.create_task(gateway_loop.run(
            "/d", stop, telemetry=lambda: "hb", make_client=FakeClient, load=lambda d: state["p"],
            renew=lambda p: state.__setitem__("renewed", state["renewed"] + 1), ssl_context=lambda p: "ctx", poll_s=0.01))
        await asyncio.sleep(0.05)
        assert FakeClient.made == []                       # not paired: nothing dialled
        state["p"] = P
        await asyncio.wait_for(_until(lambda: FakeClient.made), 2)
        c = FakeClient.made[0]
        await asyncio.wait_for(c.ran.wait(), 2)
        stop.set()
        await asyncio.wait_for(task, 2)
        return c
    c = run(go())
    assert c.args[:4] == ("wss://infra.example/ws/device", "ALPHA-6024", "tok", "ctx")
    assert c.args[5].telemetry() == "hb" and c.args[6] is None   # production builds accept no commands
    assert state["renewed"] == 1 and c.stopped


def test_a_failed_renewal_does_not_stop_the_connection():
    FakeClient.made = []

    def boom(p):
        raise OSError("gateway unreachable")

    async def go():
        stop = asyncio.Event()
        task = asyncio.create_task(gateway_loop.run("/d", stop, telemetry=lambda: 0, make_client=FakeClient,
                                                    load=lambda d: P, renew=boom, ssl_context=lambda p: 1, poll_s=0.01))
        await asyncio.wait_for(_until(lambda: FakeClient.made), 2)
        stop.set()
        await asyncio.wait_for(task, 2)
    run(go())
    assert len(FakeClient.made) == 1


async def _until(cond):
    while not cond():
        await asyncio.sleep(0.01)
