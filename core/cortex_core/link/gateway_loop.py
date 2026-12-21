"""The box's connection to the fleet gateway: wait until the app has paired it, then dial the gateway over mTLS with what
the claim stored (device id, token, certificate) and stay connected, reconnecting by itself. One loop for the board's link
service (link/__main__.py) and the PC simulator (sim/box.py), so the simulator talks to the real gateway the same way."""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Callable, Optional

from cortex_core.link import identity, provision
from cortex_core.link.cmdverify import CommandVerifier
from cortex_core.link.session import DeviceInfo, GatewayClient, Handlers

log = logging.getLogger("cortex.link")


def _ssl(p: provision.Provisioning):
    return identity.ssl_context(p.key_path, p.cert_path, p.server_ca_path)


async def run(state_dir: str, stop: asyncio.Event, telemetry: Callable, info: Optional[DeviceInfo] = None,
              make_client: Callable = GatewayClient, load: Callable = provision.load,
              renew: Callable = provision.renew_if_due, ssl_context: Callable = _ssl, poll_s: float = 2.0) -> None:
    while not stop.is_set():
        p = load(state_dir)
        if p is None:                                    # not paired yet
            try:
                await asyncio.wait_for(stop.wait(), poll_s)
            except asyncio.TimeoutError:
                pass
            continue
        try:
            renew(p)
        except Exception as e:  # noqa: BLE001 - a failed renewal must not keep the box offline
            log.warning("certificate renewal failed: %s", e)
        verifier = None
        if p.command_public_key_hex and os.environ.get("CORTEX_ALPHA_BUILD") == "1":  # production builds never accept commands
            verifier = CommandVerifier(bytes.fromhex(p.command_public_key_hex), p.device_id)
        client = make_client(p.gateway_ws_url, p.device_id, p.token, ssl_context(p), info or DeviceInfo(),
                             Handlers(telemetry=telemetry), verifier=verifier)
        task = asyncio.create_task(client.run_forever())
        await stop.wait()
        client.stop()
        task.cancel()
