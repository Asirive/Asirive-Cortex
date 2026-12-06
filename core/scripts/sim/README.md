# Cortex box on a PC (simulation)

For when the box is not available. Runs the real brain, tools, nav, memory, safety service and phone link in one
process, with the box's model on llama.cpp instead of the NPU engine. Dev machines only.

## Windows (haziqpc)

1. `winget install Gyan.FFmpeg` (webcam and microphone), then a new terminal.
2. `powershell -ExecutionPolicy Bypass -File core\scripts\sim\setup_pc.ps1`
   (venv, llama.cpp b12679 Windows build, model, about 2 GB; `-Backend cpu|vulkan|cuda`, default picks CUDA if
   `nvidia-smi` exists, else Vulkan).
3. `powershell -File %LOCALAPPDATA%\cortex-sim\run-cortex-sim.ps1 --list-devices`, then without arguments to start
   (first devices are used), `--tui` for the screen, `--camera file:clip.mp4 --mic file:ask.wav --speaker none` for a
   scripted run.

Maps: put a nav bundle under `<root>\box\nav\bundles` (or `--nav-bundles DIR`). Without one there is no brain: it
answers about what it sees but has no tools, as on a box without a map.

## Poking it (http://127.0.0.1:8799)

`GET /status`; `POST /button`, `/ask {"text"}`, `/gps {"lat","lon","acc_m"}`, `/gps/replay {"path","speed"}`,
`/scenario {"name"}` (clear wall overhang overhang_left overhang_right pole covered dead error), `/power
{"battery_pct","charging","temp_c","load"}`, `/pause`, `/resume`, `/mute {"on"}`, `/quit`.

## Companion app

The phone link listens on :8765 and beacons on UDP 8766, like the box. The PC and the phone must be on the same
network. To pair, the box needs a claim code the gateway knows: start with `--claim-code CODE`. After a claim,
bus arrivals and the second opinion use the claimed identity. Pairing has not been tried against the real gateway.

## Tests (no model needed)

`cd core && python -m pytest tests/test_sim_*.py`
