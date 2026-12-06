"""The brain's hosts must give the engine the brain's system prompt and tool list: the LM can only call the tools
named in its own prompt (lm.cpp puts config "tools" there), and the box's engine.json is a bench file that
predates the brain. Found 2026-12-05: neither the live TUI (--nav) nor the headless brain added them."""
import json

import pytest

from cortex_core.brain import prompt, tools


class Opened(Exception):
    pass


def test_engine_config_adds_the_brains_prompt_and_tools():
    reg = tools.load()
    base = {"model": "m.gguf", "system_prompt": "an old bench prompt", "tool_bias": 0.5, "voice": "female"}
    cfg = prompt.engine_config(base, reg)
    assert cfg["system_prompt"] == prompt.SYSTEM and cfg["tools"] == reg.lfm_tools()
    assert cfg["tool_bias"] == prompt.TOOL_BIAS  # tuned with SYSTEM: the bench file's value would undo the tuning
    assert cfg["model"] == "m.gguf" and cfg["voice"] == "female"  # the rest of the box's config is kept
    assert base["system_prompt"] == "an old bench prompt"  # not changed in place


def test_without_a_brain_the_engine_gets_no_tools():
    """A call nobody answers leaves the engine awaiting a result forever."""
    cfg = prompt.engine_config({"model": "m", "tools": "{\"name\": \"x\"}", "system_prompt": "p"}, None)
    assert "tools" not in cfg and cfg["system_prompt"] == "p"


def _capture(monkeypatch, tmp_path):
    from cortex_core.engine import native
    from cortex_core.tui import __main__ as tui

    seen = []

    def fake_engine(lib, cfg):
        seen.append(cfg)
        raise Opened()

    monkeypatch.setattr(native, "Engine", fake_engine)
    monkeypatch.setattr(tui, "native_output_to", lambda p: None)
    lib = tmp_path / "lib.so"
    lib.write_bytes(b"")
    conf = tmp_path / "engine.json"
    conf.write_text(json.dumps({"model": "m.gguf"}))
    return seen, str(lib), str(conf)


@pytest.mark.parametrize("with_map", [True, False])
def test_headless_brain_opens_the_engine_with_the_tools(monkeypatch, tmp_path, with_map):
    from cortex_core.brain import headless
    from cortex_core.nav import bundle as B

    seen, lib, conf = _capture(monkeypatch, tmp_path)
    if with_map:
        monkeypatch.setattr(B, "latest", lambda d: str(tmp_path / "bundle"))
    with pytest.raises(Opened):
        headless.main(["--lib", lib, "--engine-config", conf, "--camera", "", "--mic", "",
                       "--nav-bundles", str(tmp_path / "none"), "--native-log", str(tmp_path / "n.log")])
    cfg = seen[0]
    assert cfg["model"] == "m.gguf"
    if with_map:  # a brain will run
        assert cfg["system_prompt"] == prompt.SYSTEM and cfg["tools"] == tools.load().lfm_tools()
    else:
        assert "tools" not in cfg


def test_live_tui_with_nav_opens_the_engine_with_the_tools(monkeypatch, tmp_path):
    pytest.importorskip("textual")
    from cortex_core.tui import __main__ as tui

    seen, lib, conf = _capture(monkeypatch, tmp_path)
    with pytest.raises(Opened):
        tui.main(["--live", "--nav", "--lib", lib, "--engine-config", conf, "--camera", "", "--mic", "",
                  "--native-log", str(tmp_path / "n.log")], env={"CORTEX_DEV_BUILD": "1"})
    assert seen[0]["tools"] == tools.load().lfm_tools() and seen[0]["system_prompt"] == prompt.SYSTEM
