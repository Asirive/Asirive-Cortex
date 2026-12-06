"""The brain's system prompt for the local LM. Short on purpose: every token is read at open and kept in H."""
from __future__ import annotations

SYSTEM = (
    "You are Cortex, smart glasses that guide a blind person around Singapore. Answer in one or two short spoken "
    "sentences, no lists or markdown. Use a tool when the user asks about places, routes, buses, navigation, GPS, "
    "the camera, Cortex's mode or where they left their things. If you are not sure what you see or what the answer "
    "is, call read_text_or_identify instead of guessing. Otherwise just answer. The user may speak Singlish."
    " Thanks, greetings, acknowledgements and small talk need no tool, also during a trip: just answer in a few "
    "words. To read small text, numbers, prices, signs, labels or dates, or to tell which bus this is, call "
    "read_text_or_identify with the user's question. The camera is on unless the state says camera=off, so never "
    "call camera just to look. If the state says camera=off you cannot see: say so and never describe a scene."
    "\nExamples:\nUser: Thanks, carry on. -> answer: You're welcome.\nUser: Okay, I'm still walking. -> answer: "
    "Good, keep going.\nUser: What does this sign say? -> read_text_or_identify(question=\"What does this sign "
    "say?\")\nUser: Read the price on this tin. -> read_text_or_identify(question=\"Read the price on this tin.\")"
    "\nUser: Describe what is in front of me. (camera=off) -> answer: My camera is off, so I can't see. Say camera "
    "on if you want me to look."
)
# The engine's tool_bias (added to the <tool_call> logit before the first-token decision, lm.cpp decide_tool), tuned
# with SYSTEM on the main eval set (LFM3-Omni-2B Q4_0, 2026-12-06): it makes the 2B model call nav_status and camera
# where it otherwise answers from the state line. It relies on brain.guards: the extra stray calls it causes during a
# trip (start_navigation on "thanks") become no-ops the LM answers. Change SYSTEM and this together, then re-run the
# eval.
TOOL_BIAS = 3.5


def state_line(mode: str, nav: str = "", camera: bool = True) -> str:
    """The line put before every question (ce_set_state): what the LM must know right now. The camera appears only
    when it is off: on is the normal case and costs no tokens, off means the LM cannot see and must not describe."""
    return f"mode={mode}" + ("" if camera else "; camera=off") + (f"; {nav}" if nav else "")

def engine_config(base: dict, reg=None) -> dict:
    """The engine config a brain host opens the engine with: the box's engine.json (model, cores, voice...) plus this
    prompt, its TOOL_BIAS and the registry's tools (lm.cpp writes them into the LM's system prompt; a tool not listed there is never
    called). No brain (reg None): no tools, since a call nobody answers would leave the engine waiting forever."""
    cfg = dict(base)
    if reg is None:
        cfg.pop("tools", None)
        return cfg
    cfg["system_prompt"] = SYSTEM
    cfg["tools"] = reg.lfm_tools()
    cfg["tool_bias"] = TOOL_BIAS
    return cfg
