# M0 tool-call eval: stand-in run on the server (2026-11-26)

**This is not the M0 gate.** The gate is LFM3-Omni-2B Q4_0 on the box through the Cortex engine, typed and spoken
(`python -m cortex_core.brain.tool_eval run --spoken ...`). The box was off (it hard-shuts down under sustained NPU
load and only comes back with a power cycle), so this run uses what the server has:

| | |
|:---|:---|
| Model | `LFM3-1.7B-Q4_K_M.gguf` (text-only LFM3; the box runs LFM3-Omni-2B, a different checkpoint) |
| Runtime | llama.cpp b12034 `llama-server --jinja -c 4096 --reasoning off`, i5-12400 CPU, 6 threads |
| Harness | `tool_eval run --llama-server URL`: the same system prompt (`brain/prompt.py`), tools (`contracts/tools/tools.json`), 43 cases and scoring as the box run; llama.cpp's own LFM chat template and tool-call parser instead of the engine's |
| Cases | typed only (35 tool cases, 8 chit-chat; 13 Singlish) |
| Gate | tool >= 90 %, args >= 85 %, 0 chit-chat calls |

## Results

| Run | Tool | Args | Chit-chat calls | Singlish tool | Median ms | Verdict |
|:---|---:|---:|---:|---:|---:|:---|
| Tools as committed before | 95.3 % | 85.7 % | 2 | 100 % | 2988 | FAIL (chit-chat) |
| `bus_arrivals` wording fixed (2 identical runs) | 95.3 % | **94.3 %** | 2 | 92.3 % | 3133 | FAIL (chit-chat) |

## What it found

- **The model left out the bus number.** "How long more for the 969?" became `bus_arrivals {}`.
  - The schema invited it: all arguments optional, and `service` said "empty = all services".
  - 5 of the 6 bus-number cases missed their argument.
  - Fixed in `contracts/tools/tools.json`: the tool says "when the user names a bus number, always pass it as service",
    and `service` says "leave out only if they named no bus". Now 4 of 6 pass.
  - Still failing: "Bus 167 reach already or not?" and "Is the 39 coming soon?".
- **Chit-chat calls.** "What is two plus two?" and "Wah today very hot hor." answer correctly in words, then *also*
  call `set_mode IDLE`.
  - Cortex is already IDLE, so nothing changes, but the user heard the answer and then "Okay.".
  - Brain since 2026-11-26: `set_mode IDLE` while IDLE is a no-op (`noop: true`). If the LM has said nothing yet,
    it gets no template and answers the user itself (a bare "hi" no longer gets just "Okay."); if it already
    answered, or repeats the call, the template ends the turn as before. The eval still counts these as
    chit-chat calls: the model behaviour is unchanged, only what the user hears.
  - A prompt line ("general questions and small talk need no tool") made the score *worse* (tool 88 %, 3 chit-chat
    calls), so it was reverted.
  - The first run also had "What day comes after Monday?" call `search_places home`. That one would be wrong to
    speak.
- **The output was not stable across runs.** The first run dropped "858" from the bus question, and later runs at
  temperature 0 did not.
- **Not tuned further** against these same 43 cases on a stand-in model, to avoid overfitting the eval.

## Still to do (box, with Haziq there)

1. Find the cause of the shutdowns first (`journalctl -b -1`; power vs heat: the CPU baseline hit 92 °C).
2. `tool_eval wavs`, then `tool_eval run --spoken`. Typed and spoken on LFM3-Omni-2B Q4_0 is the real gate.
3. If chit-chat calls remain:
   - LoRA (planned on the Windows PC), or
   - (done for IDLE -> IDLE, see above; other same-mode calls still speak "Already ...").

---

# Update 2026-12-05: the box's own model and decision rule, without the box

The box was still down (hard shutdowns under load), so this run reproduces the box's **typed** path in a cloud
container instead of using a stand-in model:

| | |
|:---|:---|
| Model | `LFM3-Omni-2B-Q4_0.gguf` from huggingface.co/LiquidAI/LFM3-Omni-2B-GGUF: the box's checkpoint and quant |
| Runtime | llama.cpp b12679 (the engine's pin) `llama-server -c 4096 --reasoning off -t 4`, 4 cloud CPU cores |
| Harness | new `tool_eval run --llama-server URL --engine-rule`: the engine's own prompt text (`engine_prompt`: system prompt, blank line, `<tools>` one per line, user turn with the state line, `<think></think>` opening) sent raw to `/completion`, and lm.cpp's `decide_tool` rule on the first token's log-probs (`<tool_call>` must beat the best other token; `tool_bias` added). A call is the greedy text after `<tool_call>`. |
| Not covered | the view (no image in context, as in the box's typed run), spoken questions, the NPU, timing |

## Two problems with the eval itself (fixed)

1. **No state line.** The brain sends `[mode=...; nav...]` before every question (`ce_set_state`), but the eval asked
   bare questions. Cases now carry `mode`/`nav`, and both the box run and the server runs send the line.
2. **Nav questions asked in IDLE.** `nav_status` is only allowed in nav modes, so the brain would have refused the
   "right" answer. The nav cases are now asked mid-trip (`OUTDOOR_NAV`, a walking state line); a test checks every
   case's tool is allowed in its mode.

Added: 5 `second_opinion` cases (it had none) and 2 chit-chat cases asked mid-trip. 53 cases now.

## Results (typed, temperature 0)

| Backend | Tool | Args | Chit-chat calls | Singlish tool | second_opinion |
|:---|---:|---:|---:|---:|---:|
| llama-server chat template, no state line | 81 % | 77 % | 0 | 81 % | 0/5 |
| llama-server chat template, with state line | 68 % | 65 % | 2 | 62 % | 0/5 |
| **engine rule (the box's prompt and decision)** | **79 %** | **79 %** | **2** | **75 %** | **0/5** |
| engine rule, 14 held-out questions (written before any tuning) | 79 % | 71 % | 1 | | 0/2 |

Gate: tool >= 90 %, args >= 85 %, 0 chit-chat calls. **FAIL.**

## What it found

- **The old chit-chat problem does not happen on the box.** The engine decides "call or answer" on the first
  token only, so "answer, then call `set_mode IDLE`" cannot happen. In IDLE every chit-chat question answered
  with a clear margin: the nearest was "Shiok, thanks ah." at -4.0, and the held-out ones were -3.6 or lower.
- **Chit-chat mid-trip does call tools.** "Thanks, carry on." (+5.3) and "Okay, I'm still walking ah." (+5.0)
  call `start_navigation`. On the held-out set, "Nice, thanks." did the same.
  - `start_navigation` used to restart the trip from its first leg. Mid-ride, that throws away where the user is.
  - Fixed in code: `NavService.start_navigation` while navigating now keeps the trip and says "We're already on
    the way to ...". Test: `test_start_while_navigating_keeps_the_trip_where_it_is`.
- **second_opinion is never chosen: 0/7.**
  - Reading tasks go to `camera {on: true}`, `search_memory` (milk, medicine box) or bus tools.
  - With no view in context, this is partly the eval: on the box there is usually a view.
  - Two wording tries (a concrete `second_opinion` description, `camera=on` in the state line) moved the score by
    1-3 cases either way. That is inside run-to-run noise, so they were not kept.
- **Answers from the state line.** "What's my next turn?" and "How far more to go?" answered from the walking
  line instead of calling `nav_status`.
  - The answers were right ("about 420 meters left in this leg"), so this is not harmful.
  - They are scored as misses.
- **A made-up scene.** With no view in context, "Describe everything around me continuously." described "a
  bright, open sky above, with a few scattered clouds". The model invents a view when it has none.
  - Typed only.
  - Worth a brain-side rule: no fresh view means no description.
- **"Off the camera lah, save battery."**
  - The model answered "I've switched Cortex to IDLE mode and saved your battery" (gap -0.4) and made no call.
  - It said it did something it did not do.
- **tool_bias.** 1.0 would flip 1-2 near-misses without adding a chit-chat call on these cases, and 1.5 added
  one on the held-out set. The effect is too small to claim, so it stays 0.
- **The llama-server chat template is not the engine's prompt.** With the same model it scores differently, and the
  state line makes it worse (68 %). Use `--engine-rule` for the box's model; plain `--llama-server` stays for other
  models.

## Found on the way: the brain never told the engine about its tools

`python -m cortex_core.tui --live --nav` and the headless brain opened the engine with the box's `engine.json` as
it is. That bench file has no `tools` and no brain system prompt, so the LM had no tools to call. Both now open the
engine through `prompt.engine_config` (the brain's prompt + the registry's tools; no tools when no brain runs).
Tests: `tests/test_engine_config.py`.

## Next

1. On the box: the same eval through the real engine, typed and spoken, with a camera view in context.
2. Brain-side rules that do not depend on the model:
   - no description without a fresh view;
   - a spoken claim of an action that was not called. (Hard to detect in general, so first count how often it
     happens on the box.)
3. A LoRA on the Windows PC for nav-mode chit-chat and `second_opinion`, if the box run looks like this one.

## 2026-12-06: tool renamed, prompt with examples, tool_bias 3.5, brain safety nets

The box's model (LFM3-Omni-2B Q4_0) on cloud CPU through `--engine-rule` (llama.cpp b12679), typed, no view.
Tuned on the main set (56 cases) only; the held-out set (40 cases, `--holdout`) judged once at the end.

What changed:

- **`second_opinion` is now `read_text_or_identify`.** The model decided to call a tool on reading tasks (gap +3 to
  +11) but then wrote a nearby name (`camera`, `search_memory`, `services_at_stop`). A clearer description changed
  nothing; a name that says what the tool is for did: reading cases 0/5 -> 5/5 with the prompt below. Gateway, app
  and the takeover code are untouched (only the name the LM sees and the brain dispatches on).
- **System prompt** (`prompt.SYSTEM`): the old prompt + rules (small talk needs no tool, reading goes to
  `read_text_or_identify`, camera=off means say you cannot see) + five worked examples.
- **`tool_bias` 3.5** (`prompt.TOOL_BIAS`, now set by `prompt.engine_config`): calls `nav_status`/`camera` where the
  model otherwise answered from the state line. The extra stray calls it causes are caught by the guards below.
- **Brain safety nets** (`brain/guards.py`, run on both typed and spoken turns; they read only the LM's call and
  words, since the brain never sees a spoken question's text):
  - a call that would change nothing (`start_navigation` mid-trip, `camera` to its current state, `set_mode` to the
    current mode) is not run; the LM gets a no-op result saying what is true and what to call instead, and answers
    or calls again. "Stop navigating." -> `start_navigation` -> no-op -> `stop_navigation`.
  - camera off and the answer describes a view: Cortex adds "Sorry, my camera is off, so I can't see...".
  - the answer claims an action it did not call: a camera claim is made true (the brain runs the camera tool);
    any other claim gets "Sorry, I didn't actually do that. Please ask me again."
- The eval now reports **guarded** next to typed: the same answers after the brain's nets (`with_guards`, which
  replays the no-op result to the model the way lm.cpp `tool_result` would).

| Set | Prompt / bias | Tool | Args | Chit-chat calls | Reading cases |
|:---|:---|---:|---:|---:|---:|
| main (56) | committed before (bias 0) | 79 % | 79 % | 3 | 0/5 |
| main (56) | new, typed only | 88 % | 86 % | 1 | 5/5 |
| main (56) | **new + guards** | **91 %** | **91 %** | **1** | **5/5** |
| held-out (40) | committed before (bias 0) | 70 % | | | |
| held-out (40) | new, typed only | 80 % | 88 % | 5 | 5/6 |
| held-out (40) | **new + guards** | **85 %** | **88 %** | **3** | **5/6** |

Gate (>= 90 % tool, >= 85 % args, 0 chit-chat calls): main passes tool and args but has 1 stray call; **held-out
FAILS** (85 %). The main set is tuned on, so the held-out number is the honest one.

Held-out misses with the guards on:
- "What's the capital of Japan?" -> `read_text_or_identify` (harmless: Gemini answers it, but it is a cloud call).
- "Got it, keep going." and "Anything blocking my way?" (camera off), mid-trip -> `start_navigation`/`camera`,
  no-op, then `nav_status` (speaks the trip status: wrong, not harmful).
- "Never mind, don't go there already." -> `set_mode INDOOR_NAV` (bias-induced; the trip keeps going).
- "I'm going into the shopping centre now." -> no call (gap -7.6).
- "Is this the 858 coming? I can hear a bus." -> `bus_arrivals 858` (defensible).

Main misses: `plan_trip` by a bare place id (searches it instead), "Which buses go from this stop?" ->
`nearby_bus_stops`, "I'm inside the mall now." (no call), "What's my next turn?" (answers correctly from the state
line after a no-op), "Is the road clear ahead?" with camera off -> `gps_accuracy`.

Run-to-run noise: the same configuration repeated gave +-1 case (llama-server prompt cache), so 1-2 point moves
are not signal.

What is left for 90 % on unseen questions: prompt wording on this 2B model has reached its limit. Next lever is a
small LoRA on the box's model for mode-aware small talk and `set_mode INDOOR_NAV`, or constraining the call's
function name in lm.cpp to the tools that make sense in the current state (needs a box or the PC sim to test).
