"""PC simulation of the Cortex box (dev machines only; never part of a user build).

The Dragon Q8B's NPU engine (libcortex_engine.so) cannot run on a PC. This package stands in for it and for the box's
sensors, so the rest of the stack (brain, tools, nav, memory, phone link, safety, TUI) runs unchanged:

  engine.SimEngine    the same interface as cortex_core.engine.native.Engine, backed by a llama.cpp server running
                      the box's own model (LFM3-Omni-2B) on the PC's CPU/GPU; energy VAD for hands-free listening;
                      speech out through a Speaker (Windows SAPI, or the model's own voice)
  server.LlamaServer  starts and stops that llama-server
  speaker             where Cortex's voice comes out
  vad.EnergyVad       stand-in for the engine's Silero VAD
  sensors             simulated power/thermal numbers, ToF replay through the real safety service, GPS
  link                the phone link (PhoneLink) in-process, so the companion app can pair with the PC
  control             a localhost HTTP endpoint to poke the emulated box (button, GPS, safety scenario, power)
  __main__            python -m cortex_core.sim: the whole box on one PC

What is real: brain, tools, modes, nav, memory, safety, phone link, the model. What is emulated: NPU speed and the
engine's native timing (latency numbers mean nothing), ToF sensor, battery/thermal/power, glasses button, GPS,
the voice (SAPI is not the model's voice). Spec: core/AGENTS.md section 9, "PC simulation".
"""
