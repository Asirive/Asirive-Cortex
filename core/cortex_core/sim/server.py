"""Starts and stops the llama-server the SimEngine talks to (the box's own model, LFM3-Omni-2B, on the PC).

    srv = LlamaServer.find(root)        # root = where scripts/sim/setup_pc.ps1 put llama.cpp and the model
    srv.start(); srv.wait_ready(); ...; srv.stop()

Layout under the root (made by the setup script, found here):
    <root>/llama.cpp/<tag>/llama-server[.exe]
    <root>/models/LFM3-Omni-2B-Q4_0.gguf  and  <root>/models/mmproj-LFM3-Omni-2B-Q8_0.gguf
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

LLAMA_TAG = "b12679"  # the engine's pin (core/tools/cortex-engine); the model's server-side behaviour matches it
MODEL = "LFM3-Omni-2B-Q4_0.gguf"
MMPROJ = "mmproj-LFM3-Omni-2B-Q8_0.gguf"
PORT = 8080
EXE = "llama-server.exe" if sys.platform == "win32" else "llama-server"


def default_root() -> Path:
    env = os.environ.get("CORTEX_SIM_HOME")
    if env:
        return Path(env)
    base = os.environ.get("LOCALAPPDATA") if sys.platform == "win32" else None
    return Path(base or Path.home() / ".local" / "share") / "cortex-sim"


class SetupMissing(RuntimeError):
    pass


def find_exe(root: Path, tag: str = LLAMA_TAG) -> Path:
    """llama-server under <root>/llama.cpp/<tag> (the zip may unpack into a subfolder), else on PATH."""
    base = root / "llama.cpp" / tag
    if base.is_dir():
        for p in sorted(base.rglob(EXE)):
            return p
    from shutil import which
    w = which("llama-server")
    if w:
        return Path(w)
    raise SetupMissing(f"llama-server not found under {base} or on PATH: run scripts/sim/setup_pc.ps1")


def find_models(root: Path) -> tuple[Path, Path]:
    m, p = root / "models" / MODEL, root / "models" / MMPROJ
    for f in (m, p):
        if not f.is_file():
            raise SetupMissing(f"{f} is missing: run scripts/sim/setup_pc.ps1")
    return m, p


def command(exe: Path, model: Path, mmproj: Path, port: int = PORT, n_ctx: int = 8192, threads: int = 0,
            gpu_layers: int = 99, extra: Optional[list[str]] = None) -> list[str]:
    """The server's command line. No --jinja and no chat template: the SimEngine sends the engine's own prompt text raw
    to /completion. -ngl 99 puts it all on the GPU when the build has one (CPU builds ignore it)."""
    cmd = [str(exe), "-m", str(model), "--mmproj", str(mmproj), "--host", "127.0.0.1", "--port", str(port),
           "-c", str(n_ctx), "-ngl", str(gpu_layers), "--no-webui"]
    if threads:
        cmd += ["-t", str(threads)]
    return cmd + list(extra or [])


class LlamaServer:
    def __init__(self, cmd: list[str], port: int = PORT, log_path: Optional[Path] = None):
        self.cmd, self.port, self.log_path = cmd, port, log_path
        self.proc: Optional[subprocess.Popen] = None
        self._log = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @classmethod
    def find(cls, root: Optional[Path] = None, **kw) -> "LlamaServer":
        root = Path(root) if root else default_root()
        exe = find_exe(root)
        model, mmproj = find_models(root)
        port = kw.get("port", PORT)
        return cls(command(exe, model, mmproj, **kw), port, root / "llama-server.log")

    def healthy(self) -> bool:
        try:
            with urllib.request.urlopen(self.url + "/health", timeout=2) as r:
                return r.status == 200
        except (urllib.error.URLError, OSError):
            return False

    def start(self) -> None:
        if self.healthy():  # one is already up (a second run of the sim): use it, never stop it
            return
        out = subprocess.DEVNULL
        if self.log_path is not None:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log = open(self.log_path, "wb")
            out = self._log
        self.proc = subprocess.Popen(self.cmd, stdout=out, stderr=subprocess.STDOUT)

    def wait_ready(self, timeout: float = 300.0, poll: float = 0.5) -> None:
        """The model loads for tens of seconds. Raises if the process dies or the time runs out."""
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            if self.proc is not None and self.proc.poll() is not None:
                raise RuntimeError(f"llama-server exited with {self.proc.returncode} while loading"
                                   + (f" (see {self.log_path})" if self.log_path else ""))
            if self.healthy():
                return
            time.sleep(poll)
        raise TimeoutError(f"llama-server not ready after {timeout:.0f} s")

    def stop(self) -> None:
        p, self.proc = self.proc, None
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
        if self._log is not None:
            self._log.close()
            self._log = None

    def __enter__(self) -> "LlamaServer":
        self.start()
        self.wait_ready()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()
