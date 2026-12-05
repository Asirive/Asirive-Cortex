"""The wearer's eye height, set from the app at fitting: saved by the link, picked up by safety while it runs."""
import json
import os

import pytest

from cortex_core.safety import config as C
from cortex_core.safety.engine import SafetyService


def test_save_fit_writes_a_versioned_file_safety_accepts(tmp_path):
    p = tmp_path / "safety.json"
    C.save_fit(str(p), 1.52)
    cfg = json.loads(p.read_text())
    assert cfg == {"version": 1, "sensor_height_m": 1.52}
    assert C.load(cfg)["sensor_height_m"] == 1.52
    assert C.read_fit(str(p)) == (1.52, True)


def test_read_fit_without_a_file_is_the_default_and_not_set(tmp_path):
    assert C.read_fit(str(tmp_path / "none.json")) == (C.DEFAULTS["sensor_height_m"], False)
    (tmp_path / "bad.json").write_text("{nope")
    assert C.read_fit(str(tmp_path / "bad.json")) == (C.DEFAULTS["sensor_height_m"], False)


@pytest.mark.parametrize("h", [0.99, 2.11, float("nan"), float("inf"), True, "1.6", None])
def test_save_fit_refuses_impossible_heights_and_leaves_the_file(tmp_path, h):
    p = tmp_path / "safety.json"
    C.save_fit(str(p), 1.7)
    with pytest.raises(ValueError):
        C.save_fit(str(p), h)
    assert C.read_fit(str(p)) == (1.7, True)


def test_save_fit_keeps_other_valid_tuning(tmp_path):
    p = tmp_path / "safety.json"
    p.write_text(json.dumps({"version": 1, "cooldown_s": 3.0, "sensor_height_m": 1.6}))
    C.save_fit(str(p), 1.8)
    assert json.loads(p.read_text()) == {"version": 1, "cooldown_s": 3.0, "sensor_height_m": 1.8}
    p.write_text(json.dumps({"version": 99, "cooldown_s": 3.0}))  # a file safety would ignore: replaced whole
    C.save_fit(str(p), 1.8)
    assert json.loads(p.read_text()) == {"version": 1, "sensor_height_m": 1.8}
    assert not [f for f in os.listdir(tmp_path) if f != "safety.json"]  # no temp files left behind


class _Quiet:
    def read(self):
        return None


class _Out:
    def haptic(self, *a): ...
    def cue(self, *a): ...


def test_safety_picks_up_a_new_fit_without_a_restart():
    t = [0.0]
    cfgs = [None]
    s = SafetyService(_Quiet(), _Out(), lambda: None, {"version": 1, "sensor_height_m": 1.6},
                      clock=lambda: t[0], reload=lambda: cfgs.pop() if cfgs else None)
    s.perc.h_n = 12  # it had learned the ground already
    cfgs[:] = [{"version": 1, "sensor_height_m": 1.45}]
    s.step()  # too soon: not checked yet
    assert s.perc.h == 1.6
    t[0] = C.RELOAD_S + 0.1
    s.step()
    assert s.cfg["sensor_height_m"] == 1.45 and s.perc.h == 1.45 and s.perc.h_n == 0
    cfgs[:] = [{"version": 7}]  # a broken file later: the defaults, never off
    t[0] = 2 * C.RELOAD_S + 0.2
    s.step()
    assert s.cfg == C.DEFAULTS


def test_reload_that_raises_never_stops_safety():
    t = [0.0]

    def boom():
        raise OSError("disk")
    s = SafetyService(_Quiet(), _Out(), lambda: None, None, clock=lambda: t[0], reload=boom)
    t[0] = C.RELOAD_S + 0.1
    s.step()
    assert s.cfg == C.DEFAULTS


def test_file_watcher_reports_only_changes(tmp_path):
    from cortex_core.safety.__main__ import FitWatcher
    p = tmp_path / "safety.json"
    w = FitWatcher(str(p))
    assert w() is None  # no file yet
    C.save_fit(str(p), 1.55)
    assert w() == {"version": 1, "sensor_height_m": 1.55}
    assert w() is None  # unchanged
    os.remove(p)
    assert w() == {}  # removed: back to defaults ({} has no version, so config.load gives the defaults)
