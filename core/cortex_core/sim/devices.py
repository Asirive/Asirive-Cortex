"""Windows webcams and microphones as ffmpeg's DirectShow lists them (the PC's stand-in for /dev/video* and ALSA cards).

    list_dshow()            -> {"video": ["Integrated Camera"], "audio": ["Microphone Array (Realtek)"]}
    pick(devs)              -> ("dshow:Integrated Camera", "dshow:Microphone Array (Realtek)")  (first of each)

`ffmpeg -list_devices true -f dshow -i dummy` prints to stderr, in two layouts: newer ffmpeg tags every line
`"Name" (video)` / `(audio)`; older ffmpeg has "DirectShow video devices" / "DirectShow audio devices" headings."""
from __future__ import annotations

import re
import subprocess
from typing import Optional

TAGGED = re.compile(r'\]\s+"(?P<name>[^"]+)"\s+\((?P<kind>[^)]*)\)')
PLAIN = re.compile(r'\]\s+"(?P<name>[^"]+)"\s*$')


def parse_dshow(text: str) -> dict:
    out: dict = {"video": [], "audio": []}
    section: Optional[str] = None
    for line in text.splitlines():
        low = line.lower()
        if "directshow video devices" in low:
            section = "video"
            continue
        if "directshow audio devices" in low:
            section = "audio"
            continue
        if "alternative name" in low:
            continue
        m = TAGGED.search(line)
        if m:
            kinds = [k.strip() for k in m.group("kind").split(",")]
            for kind in ("video", "audio"):
                if kind in kinds and m.group("name") not in out[kind]:
                    out[kind].append(m.group("name"))
            continue
        m = PLAIN.search(line)
        if m and section and m.group("name") not in out[section]:
            out[section].append(m.group("name"))
    return out


def list_dshow(ffmpeg: str = "ffmpeg", timeout: float = 15.0) -> dict:
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                           capture_output=True, text=True, timeout=timeout, errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return {"video": [], "audio": []}
    return parse_dshow(r.stderr + r.stdout)


def pick(devs: dict) -> tuple[Optional[str], Optional[str]]:
    v = next(iter(devs.get("video", [])), None)
    a = next(iter(devs.get("audio", [])), None)
    return (f"dshow:{v}" if v else None, f"dshow:{a}" if a else None)
