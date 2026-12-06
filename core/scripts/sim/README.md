# Cortex box on a PC (simulation)

For when the box is not available. Runs the real brain, tools, nav, memory, safety service and phone link in one
process, with the box's model on llama.cpp instead of the NPU engine. Dev machines only.

## Windows (haziqpc)

1. `winget install Gyan.FFmpeg` (webcam and microphone), then a new terminal.
2. `powershell -ExecutionPolicy Bypass -File core\scripts\sim\setup_pc.ps1`
   (venv, llama.cpp b12679 Windows build, model, about 2 GB; `-Backend cpu|vulkan|cuda`, default picks CUDA if
   `nvidia-smi` exists, else Vulkan).
3. `& "$env:LOCALAPPDATA\cortex-sim\run-cortex-sim.ps1" --list-devices` (in PowerShell; from cmd use
   `%LOCALAPPDATA%`), then without arguments to start (first devices are used), `--tui` for the screen,
   `--camera file:clip.mp4 --mic file:ask.wav --speaker none` for a scripted run.
   Device names have spaces: quote them, e.g. `--camera "dshow:Logi C270 HD WebCam" --mic "dshow:Microphone (C270 HD WEBCAM)"`.
   The mic only listens after the button: press it in the TUI, or `Invoke-RestMethod -Method Post http://127.0.0.1:8799/button`.
   A typed question works without it: `Invoke-RestMethod -Method Post http://127.0.0.1:8799/ask -ContentType application/json -Body '{"text":"What is in front of me?"}'`.
   "Cortex is up" prints once the model has loaded (about 10 s with Vulkan on an RX 7600); the answer appears in the
   console, or in `GET /status` under `turns`.

Maps: put a nav bundle under `<root>\box\nav\bundles` (or `--nav-bundles DIR`). Without one there is no brain: it
answers about what it sees but has no tools, as on a box without a map.

Run from an app whose AppData is virtualized (the Claude desktop app is one)? Then `%LOCALAPPDATA%` is not where you see it: pass `-Root C:\Users\<you>\cortex-sim` to `setup_pc.ps1` and use `<Root>\run-cortex-sim.ps1`.

## Poking it (http://127.0.0.1:8799)

`GET /status`; `POST /button`, `/ask {"text"}`, `/gps {"lat","lon","acc_m"}`, `/gps/replay {"path","speed"}`,
`/scenario {"name"}` (clear wall overhang overhang_left overhang_right pole covered dead error), `/power
{"battery_pct","charging","temp_c","load"}`, `/pause`, `/resume`, `/mute {"on"}`, `/quit`.

## Companion app

The phone link listens on :8765 and beacons on UDP 8766, like the box. The PC and the phone must be on the same
network. To pair, the box needs a claim code the gateway knows: start with `--claim-code CODE`. After a claim,
bus arrivals and the second opinion use the claimed identity. Pairing has not been tried against the real gateway. 
Windows Firewall blocks the phone until an inbound rule exists: `setup_pc.ps1` adds it when run as administrator
(Private networks only), otherwise it prints the two commands to run in an admin PowerShell.

## Tests (no model needed)

From the repo's `core` folder, in PowerShell (it does not expand `*` for pytest, so list the files):

`$f = (Get-ChildItem tests\test_sim_*.py).FullName; & "$env:LOCALAPPDATA\cortex-sim\venv\Scripts\python.exe" -m pytest @f -q`
