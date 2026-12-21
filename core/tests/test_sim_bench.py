"""The pieces of the benchmark that need no model: finding the user's speech in a recording, and the caption file."""
import wave

import numpy as np

from cortex_core.sim.bench import captions, speech_segments


def _wav(path, parts):
    x = np.concatenate([np.random.RandomState(0).randn(int(16000 * d)) * a for d, a in parts])
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes((x * 32767).clip(-32768, 32767).astype(np.int16).tobytes())


def test_speech_is_found_where_the_recording_is_loud_and_short_gaps_are_joined(tmp_path):
    _wav(tmp_path / "a.wav", [(2, 0.0005), (1.0, 0.1), (0.4, 0.0005), (0.8, 0.1), (3, 0.0005), (0.2, 0.1), (2, 0.0005), (1.5, 0.1)])
    segs = speech_segments(tmp_path / "a.wav")
    assert len(segs) == 2
    assert abs(segs[0][0] - 2.0) < 0.2 and abs(segs[0][1] - 4.2) < 0.2     # 1.0 s, 0.4 s gap, 0.8 s: one sentence
    assert abs(segs[1][0] - 9.4) < 0.2                                     # the 0.2 s blip in between is not speech


def test_captions_show_you_cortex_tools_and_missed_speech():
    ev = [{"t": 8.5, "kind": "HEARD", "text": "Can you guide me to the door?"},
          {"t": 8.6, "kind": "TOOL", "name": "guide_to", "args": {"target": "door"}, "result": {}},
          {"t": 10.0, "kind": "SAYS", "text": "Looking for the door. Turn slowly.", "dur": 1.8},
          {"t": 12.0, "kind": "DEAF", "seconds": 1.4, "start": 10.6}]
    ass = captions(ev)
    assert "You: Can you guide me to the door?" in ass and "Cortex: Looking for the door. Turn slowly." in ass
    assert "[tool] guide_to" in ass and "[missed 1.4 s" in ass
    assert ass.count("Dialogue:") == 4


def test_a_cortex_caption_ends_when_the_next_one_starts():
    ev = [{"t": 30.0, "kind": "SAYS", "text": "Can't see the door. Turn slowly.", "dur": 2.0},
          {"t": 32.5, "kind": "SAYS", "text": "Door ahead.", "dur": 0.7}]
    rows = [r for r in captions(ev).splitlines() if r.startswith("Dialogue")]
    first_end = rows[0].split(",")[2]
    next_start = rows[1].split(",")[1]
    assert first_end <= next_start
