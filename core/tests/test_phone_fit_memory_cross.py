"""The phone app's real fitting and memory-screen code (Dart, apps/mobile/lib/box_link.dart) against the box's real
phone link, safety config writer and memory store: catches drift between the two sides of the `fit` and `memory` ops
(argument names, number encoding in the signature, error wording the app shows).

Needs Flutter (`flutter` on PATH or ~/.local/flutter). Without it the test is skipped, and says so."""
import asyncio
import base64
import os
import subprocess
import threading

import pytest

from cortex_core.memory.store import Store
from cortex_core.safety import config as sc

from tests.test_phone_gps_cross import APP, _flutter, _free_port
from tests.test_phone_link import SECRET, mk, provision


@pytest.mark.skipif(_flutter() is None, reason="Flutter not installed: the app side of fit/memory is not cross-checked")
def test_app_fit_and_memory_reach_the_box(tmp_path):
    link, _ = mk(tmp_path)
    assert provision(link)["ok"]
    link.fit_path = str(tmp_path / "safety.json")
    link.memory = Store(str(tmp_path / "memory.db"))
    link.memory.add_item("umbrella")  # added on the box; the app removes it

    port = _free_port()
    loop = asyncio.new_event_loop()
    stop = asyncio.Event()

    def run():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(link.serve("127.0.0.1", port, stop, beacon_port=_free_port(), beacon_dest="127.0.0.1"))

    th = threading.Thread(target=run, daemon=True)
    th.start()
    try:
        env = dict(os.environ, CORTEX_BOX_PORT=str(port), CORTEX_BOX_SECRET=base64.b64encode(SECRET).decode())
        r = subprocess.run([_flutter(), "test", "--reporter", "expanded", "test/real_box_fit_memory_test.dart"],
                           cwd=APP, env=env, capture_output=True, text=True, timeout=600)
        assert r.returncode == 0 and "CROSS-OK" in r.stdout, r.stdout[-3000:] + r.stderr[-2000:]
    finally:
        loop.call_soon_threadsafe(stop.set)
        th.join(5)

    assert sc.read_fit(link.fit_path) == (1.59, True)  # what safety will load
    assert [(i.name, i.details) for i in link.memory.user_items()] == [("water bottle", "blue metal")]
