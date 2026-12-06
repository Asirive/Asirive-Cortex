"""The brain's system prompt for the local LM. Short on purpose: every token is read at open and kept in H."""
from __future__ import annotations

SYSTEM = (
    "You are Cortex, smart glasses that guide a blind person around Singapore. Answer in one or two short spoken "
    "sentences, no lists or markdown. Use a tool when the user asks about places, routes, buses, navigation, GPS, "
    "the camera, Cortex's mode or where they left their things. If you are not sure what you see or what the answer "
    "is, call second_opinion instead of guessing. Otherwise just answer. The user may speak Singlish."
)


def state_line(mode: str, nav: str = "", camera: bool = True) -> str:
    """The line put before every question (ce_set_state): what the LM must know right now. The camera appears only
    when it is off: on is the normal case and costs no tokens, off means the LM cannot see and must not describe."""
    return f"mode={mode}" + ("" if camera else "; camera=off") + (f"; {nav}" if nav else "")

def engine_config(base: dict, reg=None) -> dict:
    """The engine config a brain host opens the engine with: the box's engine.json (model, cores, voice...) plus this
    prompt and the registry's tools (lm.cpp writes them into the LM's system prompt; a tool not listed there is never
    called). No brain (reg None): no tools, since a call nobody answers would leave the engine waiting forever."""
    cfg = dict(base)
    if reg is None:
        cfg.pop("tools", None)
        return cfg
    cfg["system_prompt"] = SYSTEM
    cfg["tools"] = reg.lfm_tools()
    return cfg
