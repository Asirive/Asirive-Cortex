<div align="center">
  <img src="https://capsule-render.vercel.app/api?type=waving&color=000000&height=260&section=header&text=ASIRIVE%20CORTEX&fontSize=84&fontColor=EAFF00&animation=fadeIn&fontAlignY=35&desc=V4%20%C2%B7%20THE%20WHOLE%20BRAIN%20FITS%20ON%20YOUR%20HIP&descAlignY=56&descSize=16" width="100%" />

  <img src="miscellaneous/IVP_Slides/Pictures/asirive%20logo.svg" width="56" alt="Asirive logo" />

  <br/>

  <img src="https://img.shields.io/badge/V4-ALPHA%2C%20BUILDING-EAFF00?style=for-the-badge&labelColor=000000" alt="V4 alpha, building" />
  <img src="https://img.shields.io/badge/BRAIN-ON%20DEVICE-EAFF00?style=for-the-badge&labelColor=000000" alt="Brain runs on the device" />
  <img src="https://img.shields.io/badge/ENGINE-CORTEX--EMBD-EAFF00?style=for-the-badge&labelColor=000000" alt="Engine: Cortex-EmbD" />
  <img src="https://img.shields.io/badge/FIRST%20SOUND-~0.6%20S-EAFF00?style=for-the-badge&labelColor=000000" alt="First sound about 0.6 s after you stop talking" />
  <img src="https://img.shields.io/badge/V3-ARCHIVED-555555?style=for-the-badge&labelColor=000000" alt="V3 archived" />
  <img src="https://img.shields.io/badge/LICENSE-GPLv3-EAFF00?style=for-the-badge&labelColor=000000" alt="License GPL v3" />

  <br/><br/>

  <b>DOOR TO DOOR. ON YOUR OWN.</b><br/>
  <sub>Smart glasses and a pocket computer for blind and low-vision people in Singapore, used <i>with</i> the white cane, not instead of it.</sub>
</div>

<br/>

<img src="miscellaneous/IVP_Slides/Pictures/Asirive%20Cortex%20Standalone.png" width="720" alt="Asirive Cortex glasses and compute module connected by USB-C" />

---

> [!NOTE]
> **This README describes V4**, a ground-up rebuild. V3 proved the idea and is now [archived](#v3-archived-).
> Every claim below is tagged with how real it is: **measured** on the box, **tested** on the dev server, or **designed**.
> Nothing is called done until it has run.

<table>
<tr>
<td><a href="#00-the-one-line-version">00 One line</a></td>
<td><a href="#01-the-shape-of-v4">01 Shape</a></td>
<td><a href="#02-cortex-embd-our-parallel-inference-engine">02 Cortex-EmbD</a></td>
<td><a href="#03-two-clocks">03 Clocks</a></td>
<td><a href="#04-a-question-from-mouth-to-ear">04 Question</a></td>
<td><a href="#05-the-cane-and-the-head">05 Safety</a></td>
</tr>
<tr>
<td><a href="#06-modes-who-decides">06 Modes</a></td>
<td><a href="#07-when-cortex-is-not-sure">07 Not sure</a></td>
<td><a href="#08-tools">08 Tools</a></td>
<td><a href="#09-the-ecosystem">09 Ecosystem</a></td>
<td><a href="#10-what-is-real-today">10 Status</a></td>
<td><a href="#11-repo-map">11 Repo</a></td>
</tr>
<tr>
<td><a href="#12-run-it">12 Run it</a></td>
<td><a href="#13-privacy">13 Privacy</a></td>
<td><a href="#v3-archived-">V3 archive</a></td>
<td colspan="3"><a href="#about">About</a></td>
</tr>
</table>

---

## 00 THE ONE-LINE VERSION

**V3 sent the world to the cloud and waited. V4 thinks on the device with our own engine, Cortex-EmbD, starts speaking about 0.6 s after you stop, and calls the cloud only when it is not sure.**

| | V3 (archived) | V4 |
|:---|:---|:---|
| Brain | Gemini Live in the cloud, five Python layers | **LFM3-Omni-2B on Cortex-EmbD**, our parallel inference engine: one model that hears, sees, speaks and calls tools |
| Offline | Degraded | **Full**: offline Singapore map, walking routes, buses, MRT |
| Safety | Mixed into the AI stack | **Its own process on its own core**, no model, no network |
| Vision | Frames streamed out | **Encoded on the NPU**, never leave the box unless you ask something it can't answer |
| Cloud | Required | **Optional**: live bus times and a Gemini second opinion, through our own gateway |
| Updates | Manual | Signed A/B OTA with rings and automatic rollback |

---

## 01 THE SHAPE OF V4

Three bodies, one rule: **anything that keeps you safe never depends on anything further right on this diagram.**

```mermaid
flowchart LR
  subgraph G["👓 GLASSES · ESP32-S3"]
    direction TB
    TOF["VL53L7CX<br/>8×8 ToF, 15 Hz"]
    IMU["LSM6DSO IMU"]
    CAM["OV5640 camera"]
    AUD["2 mics · speaker"]
    HAP["2 vibration motors<br/>button"]
  end

  subgraph B["🧠 BOX · Dragon Q8B"]
    direction TB
    SAFE["safety<br/>cpu0, real-time"]
    BRAIN["brain<br/>Cortex-EmbD engine<br/>LFM3-Omni + NPU vision<br/>voice in · speech out · tools"]
    NAV["nav<br/>offline SG bundle"]
    MEM["memory<br/>SQLite, text only"]
    LINK["link<br/>mTLS · phone · GPS"]
    SUP["supervisor<br/>watchdog · OTA A/B"]
  end

  subgraph P["📱 PHONE"]
    APP["Flutter app<br/>GPS · pairing · companions"]
  end

  subgraph C["☁️ CLOUD · optional"]
    GW["Go gateway"]
    LTA["LTA DataMall"]
    GEM["Gemini"]
  end

  G == "one USB-C<br/>UVC + UAC2 + CDC" ==> B
  SAFE -. "vibrate" .-> HAP
  BRAIN <--> NAV
  BRAIN <--> MEM
  LINK <-->|"USB tether"| APP
  LINK <-->|"device mTLS"| GW
  GW --> LTA
  GW --> GEM

  classDef hot fill:#EAFF00,stroke:#000,color:#000,font-weight:bold
  classDef box fill:#111,stroke:#EAFF00,color:#fff
  class SAFE hot
  class BRAIN,NAV,MEM,LINK,SUP box
```

One process per failure domain. `brain` is deliberately **one** process (voice, vision, agent) so the path from your last word to Cortex's first word has no hand-offs. `safety` is deliberately **another**, so nothing the AI does can stall a warning.

---

## 02 CORTEX-EMBD: OUR PARALLEL INFERENCE ENGINE

A plain pipeline does one thing at a time: listen, *then* look, *then* think, *then* speak. A blind user waiting in silence can't tell a slow device from a broken one. So we wrote our own.

**Cortex-EmbD** is one native process (C++ on llama.cpp + Qualcomm QNN, `libcortex_engine.so`) that runs LFM3-Omni-2B and **sees, listens, thinks and speaks at the same time**. Every job lives on the silicon that suits it, and jobs pass work through queues and memory slots instead of waiting on each other.

<img src="docs/assets/readme/core-map.svg" width="100%" alt="Core map: cpu0 safety only; cpu1-3 voice encoder, codec and speaker; cpu4-7 the language model; Hexagon NPU the vision encoder" />

<img src="docs/assets/readme/embd-lanes.svg" width="100%" alt="Thread lanes over one question: while the user talks the view is refreshed and speech is encoded and read into the conversation; after the end of speech the LM writes text and audio frames while the codec and speaker play and the next view is encoded" />

### Four memory slots: never read anything twice

LFM3 is a hybrid (conv + attention) model. Its state can be **copied** but not **rewound**, so Cortex-EmbD keeps four slots and only ever copies or clears them.

```mermaid
flowchart LR
  H["<b>H</b><br/>system prompt +<br/>finished turns"] -->|"copy + read image<br/>(background)"| V2["<b>V′</b><br/>next view,<br/>being built"]
  V2 -->|"swap when done"| V["<b>V</b><br/>current view,<br/>ready before you ask"]
  V -->|"copy, 0.13 ms<br/>+ read only the question"| S["<b>S</b><br/>this conversation<br/>about this view"]
  S -.->|"turn finished"| H
  classDef y fill:#EAFF00,stroke:#000,color:#000
  class V y
```

That one trick took time-to-first-token from **1.23 s to 115 ms**: an ask no longer re-reads the picture.

### The rules that keep it parallel

| Rule | What it does |
|:---|:---|
| **Big-cores gate** | An answer owns cpu4-7. A vision island that arrives mid-answer doesn't wait. It moves to cpu1-2 |
| **Preemption** | A background view read aborts mid-graph the moment you ask (~20 ms); the old view stays valid |
| **Scene-skip** | Frames whose features match the last view (cosine ≥ 0.98) are dropped: no LM read, no power |
| **Speak while writing** | The LM writes 6 text tokens, then 12 audio frames (80 ms each). The codec turns frame *n* into sound while the LM writes *n+1* |
| **Never hears itself** | The mic is muted from answer start until the measured echo lag + 300 ms after the sound ends |
| **cpu0 is off-limits** | Cortex-EmbD never schedules on the safety core |

### Numbers (on the box)

| | |
|:---|---:|
| Question with the view ready → first token | **115 ms** |
| End of speech → first token | 108–306 ms (median ~150) |
| End of speech → first sound | **600–641 ms** |
| Vision encode, NPU + islands | 282 ms (CPU only: 1190 ms, **4.2×** slower) |
| View refresh, end to end | 1.42 s |
| LM decode | ~24 tokens/s |
| Answers right on the 12 test views | 12/12, text and spoken |
| Engine tests | 85/85 |

<sub>Rejected after measuring: flash attention (no gain), Vulkan GPU (slower, unstable), more than 4 LM threads (slower), Q4_K_M (half the prefill speed).<br/>Known limits: speech is ~8 % slower than real time (rare 1 s pause), no voice barge-in yet (the button cuts Cortex off), a 500 ms end-of-speech wait. Full write-up: <a href="docs/architecture/CORTEX-ENGINE.md"><code>docs/architecture/CORTEX-ENGINE.md</code></a></sub>

---

## 03 TWO CLOCKS

Cortex runs on two clocks that never wait for each other.

<img src="docs/assets/readme/timeline.svg" width="100%" alt="Obstacle path about 111 ms to the skin; question path about 150 ms to first token and 0.6 s to first sound; budget 1 second" />

| Path | Budget | Result | How real |
|:---|:---:|:---:|:---|
| You stop talking → first answer token | 400 ms | **~150 ms** median | measured, box |
| You stop talking → first sound | 1 s | **600–641 ms** | measured, box |
| Question with the view ready → first token | 400 ms | **115 ms** | measured, box |
| Refresh what the camera sees | 1.4 s | 1.42 s (missed by 20 ms) | measured, box |
| Obstacle frame → vibration | — | ~111 ms (66 + 5 + 40) | simulated sensor |
| Route across Singapore | — | 68 ms median | measured, dev server |

---

## 04 A QUESTION, FROM MOUTH TO EAR

```mermaid
sequenceDiagram
  autonumber
  actor U as You
  participant GL as Glasses
  participant E as Engine (C++)
  participant BR as Brain (Python)
  participant T as Tool

  Note over E: NPU has already read the newest view into the LM
  U->>GL: press button, "when is the 858 coming?"
  GL->>E: 16 kHz audio (UAC2)
  E->>E: Silero VAD finds the end of speech
  E-->>BR: first token is a tool call (silent)
  BR->>T: bus_arrivals(service="858")
  Note over BR: "Checking." only if it takes > 0.7 s
  T-->>BR: {858: 2 and 11 min, live}
  BR->>E: tool result
  E->>GL: speech, played while it is still being written
  GL->>U: "The 858 is in 2 minutes, then 11."
  U-->>GL: presses the button
  GL->>E: cut: sound stops at once
```

A tool call is **never spoken**. The model decides silently, so a wrong guess is never half-said before the right answer arrives.

---

## 05 THE CANE AND THE HEAD

> **The cane owns the ground. Cortex owns head-height and things that move in silence.**

```mermaid
flowchart TB
  F["ToF 8×8 + IMU<br/>every 66 ms"] --> L["level the frame<br/>(head tilt)"]
  L --> BAND{"in the head/body band<br/>of a sector?"}
  BAND -- no --> Q["stay quiet"]
  BAND -- yes --> GROUND{"grounded?<br/>the cane would hit it"}
  GROUND -- yes --> Q
  GROUND -- no --> TTC{"time to contact<br/>short enough?"}
  TTC -- no --> Q
  TTC -- yes --> SPAM{"warned for this<br/>already? head swinging?"}
  SPAM -- yes --> Q
  SPAM -- no --> V["VIBRATE<br/>left · right · both"]
  classDef warn fill:#EAFF00,stroke:#000,color:#000,font-weight:bold
  class V warn
```

Built from scratch for V4 (the V3 safety layer is not used) and tested against an independent simulator: 100 seeds × 26 scenes.

| Scene | Must | Passed |
|:---|:---:|:---:|
| Branch ahead · signboard · pipe at head height | warn | **100/100** |
| Low door header | warn | 99/100 |
| Wall, pole, standing person (the cane's job) | stay quiet | 94–98/100 |
| Branch in direct sunlight | warn | **70/100**, a known weakness |

<sub><b>simulated</b> · results and failure seeds in <code>docs/measurements/2026-11-safety-sim.md</code> · not yet tuned on the real sensor</sub>

---

## 06 MODES: WHO DECIDES

**Code owns the mode. The model may only ask.** A trip moves Cortex through modes automatically; how often it looks depends on where you are.

```mermaid
stateDiagram-v2
  direction LR
  [*] --> IDLE
  IDLE --> OUTDOOR_NAV: start_navigation
  OUTDOOR_NAV --> BUS_WATCH: at the stop
  BUS_WATCH --> TRANSIT: boarded
  TRANSIT --> OUTDOOR_NAV: alighted
  OUTDOOR_NAV --> INDOOR_NAV: "I'm inside"
  INDOOR_NAV --> OUTDOOR_NAV: "I'm outside"
  IDLE --> EXPLORE: "describe around me"
  EXPLORE --> IDLE: "stop"
  OUTDOOR_NAV --> IDLE: arrived
```

| Mode | Looks every | Speaks up about |
|:---|:---:|:---|
| IDLE | only when you talk | nothing |
| OUTDOOR_NAV | 2 s | turns, arrival |
| BUS_WATCH | 1 s | your bus coming, arrived |
| TRANSIT | off | next stop, get off now |
| INDOOR_NAV | 1 s | indoor cues |
| EXPLORE | 1 s | what is around, until told to stop |

---

## 07 WHEN CORTEX IS NOT SURE

The cloud is a **second opinion, not a crutch**. It is used only when *both* are true:

```mermaid
flowchart LR
  Q["question"] --> LM{"local model<br/>sure?"}
  LM -- yes --> A["answers itself<br/>offline"]
  LM -- "no: silent<br/>read_text_or_identify call" --> NET{"gateway<br/>reachable in 3 s?"}
  NET -- no --> NS["'I'm not sure, and I can't<br/>check online right now.'"]
  NET -- yes --> CAM{"camera on?"}
  CAM -- yes --> J["question + video<br/>last 4 s, 1 frame/s"]
  CAM -- no --> T["question only"]
  J & T --> GW["gateway (mTLS)<br/>server-side key<br/>6/min · 100/day"]
  GW --> GEM["Gemini 3.8 Live<br/>extended thinking, LOW"] --> S["spoken in Cortex's voice"]
  classDef y fill:#EAFF00,stroke:#000,color:#000
  class A,S y
```

Gemini gets a **short video, not a photo**: one frame a second from the last few seconds, so it can reason about motion and layout ("bus 858, moving to your left; the pole is on your left"). Only frames taken while the camera is on are sent, never ones from before it was switched back on. No API key ever lives on the glasses or the box. Frames and questions are passed through, never stored or logged.

<sub><b>tested</b> through the real gateway against the real Gemini 3.8 Live (synthetic frames only): 7–8 s from asking to the full answer, while "Checking." plays. Not yet tried with real camera frames or on the box.</sub>

---

## 08 TOOLS

One registry, [`contracts/tools/tools.json`](contracts/tools/tools.json), shared by the local model and the cloud.

```
 PLACES & ROUTES        TRANSIT                 CORTEX ITSELF
 ───────────────        ───────                 ─────────────
 search_places          nearby_bus_stops        set_mode
 plan_trip              services_at_stop        camera
 start_navigation       bus_arrivals            gps_accuracy
 stop_navigation                                search_memory   ← "where did I leave my keys?"
 nav_status                                     read_text_or_identify  ← reading, or when unsure
```

Each tool declares the modes it is allowed in and whether its result is spoken by a **template** (fixed sentence, instant) or by the **model** (phrased for you).

---

## 09 THE ECOSYSTEM

```mermaid
flowchart LR
  subgraph DEV["Box"]
    OTA["OTA agent<br/>A/B slots · trial boot<br/>auto rollback"]
  end
  subgraph CLOUD["Gateway (Go)"]
    REG["registry · claims<br/>device CA"]
    RINGS["rings"]
    DASH["web dashboard"]
  end
  APP["App"] -- "claim code" --> REG
  REG -- "device cert" --> OTA
  RINGS --> A1["ALPHA<br/>dev team"] --> B1["BETA<br/>opt-in"] --> S1["STABLE<br/>everyone"]
  S1 -. "signed artifact" .-> OTA
```

- **Shipped devices are updatable, never remotely breakable.** Signed artifacts, anti-rollback counter, a power cut at any write point leaves a bootable slot (tested).
- **The phone is a data pipe**: GPS, pairing, companion permissions. It never powers the box.

---

## 10 WHAT IS REAL TODAY

<table>
<tr><th>Part</th><th>State</th><th>Evidence</th></tr>
<tr><td>Cortex-EmbD engine (NPU vision + LFM3-Omni, voice in, speech out, tool calls)</td><td>🟢 measured on the box</td><td><code>docs/measurements/2026-11-engine-core.md</code></td></tr>
<tr><td>NPU vision encoder</td><td>🟢 measured on the box</td><td><code>2026-11-npu-vision.md</code></td></tr>
<tr><td>Offline Singapore nav bundle (walk, bus, MRT/LRT, 100k places)</td><td>🟢 measured on the dev server</td><td><code>2026-11-nav-bundle.md</code></td></tr>
<tr><td>Brain: modes, tool dispatch, nav cues</td><td>🟡 tested, scripted engine</td><td><code>core/tests/test_brain.py</code>, trips simulated end to end</td></tr>
<tr><td>Safety (ToF warner)</td><td>🟡 tested in simulation</td><td><code>2026-11-safety-sim.md</code></td></tr>
<tr><td>Memory ("where are my keys")</td><td>🟡 recalls; <code>ce_peek</code> written, learning not yet run on the box</td><td><code>core/tests/test_memory*.py</code></td></tr>
<tr><td>Gemini takeover (Live video), live bus arrivals</td><td>🟡 tested through the real gateway with real LTA and Gemini keys, on the server; not on the box yet</td><td><code>core/tests/test_gateway_session.py</code></td></tr>
<tr><td>Gateway, OTA, supervisor, phone link</td><td>🟡 tested, not on a real device</td><td><code>infra/AGENTS.md</code>, <code>core/AGENTS.md</code></td></tr>
<tr><td>Glasses firmware (UVC + UAC2 + CDC, haptics, fail-safe)</td><td>🟠 written, host-tested, not built on hardware</td><td><code>docs/architecture/GLASSES-USB.md</code></td></tr>
<tr><td>Tool choice by the real model</td><td>🟠 95 % on a stand-in, box run pending</td><td><code>2026-11-tool-eval.md</code></td></tr>
<tr><td>Detector cross-check (<code>check</code>), Gemini Live voice mode</td><td>⚪ not started</td><td></td></tr>
</table>

The honest, line-by-line version lives in [`core/AGENTS.md` §9](core/AGENTS.md).

---

## 11 REPO MAP

```
Asirive-Cortex/
├── core/                 V4 box runtime (Python + C++ engine)
│   ├── cortex_core/
│   │   ├── brain/        modes, tools, dispatcher, Gemini takeover
│   │   ├── engine/       native engine binding, camera/mic capture
│   │   ├── safety/       ToF warner (its own process)
│   │   ├── nav/          offline routing and trip following
│   │   ├── memory/       object memory
│   │   ├── link/         gateway mTLS, phone link, GPS
│   │   ├── ota/ supervisor/ tui/
│   ├── tools/cortex-engine/   Cortex-EmbD, libcortex_engine.so (llama.cpp + QNN)
│   └── AGENTS.md         rules + honest build status, read first
├── firmware/glasses/     ESP32-S3 firmware (ESP-IDF, TinyUSB)
├── infra/gateway/        Go fleet gateway, OTA signing, LTA + Gemini proxies
├── infra/navbundle/      builds the Singapore nav bundle from OSM + LTA
├── apps/mobile/          Flutter companion app
├── contracts/            protobuf, OpenAPI, the tool registry
├── docs/                 architecture/, superpowers/specs/, measurements/
└── v3_core/              🗄️ V3, archived and frozen
```

Every domain folder has an `AGENTS.md` that changes in the same commit as its code.

---

## 12 RUN IT

```bash
git clone https://github.com/Asirive/Asirive-Cortex.git && cd Asirive-Cortex

# box runtime tests (dev machine, no hardware)
python3 -m pytest core

# gateway
cd infra/gateway && go test ./... && cd -

# on the Dragon Q8B: build the engine, then talk to it with the real camera and mic
sh core/scripts/engine/box_build.sh
sh /opt/cortex/scripts/engine/live_tui.sh
```

Keys (LTA, Gemini) live only on the gateway, in `chmod 600` files named by `CORTEX_LTA_KEY_FILE` / `CORTEX_GEMINI_KEY_FILE`. Never in the repo, never on the device.

---

## 13 PRIVACY

| Data | Policy |
|:---|:---|
| Images and video | **Never stored**, on the box or on our servers. With the camera off, no frame leaves the box |
| Memory | Text only ("keys, black, on the table at home"), never pictures. GPS dropped after 30 days |
| Location | Shared per companion, only with your consent |
| Companions | Location and calls. No live camera feed, ever |

---

## V3 (ARCHIVED) 🗄️

<details>
<summary><b>V3, the proof (2025–2026)</b>: open to read what it was and what we kept</summary>

<br/>

<div align="center">
  <img src="miscellaneous/IVP_Slides/Pictures/Irfan%20Wearing%20Cortex%20V3.png" width="340" alt="Cortex V3 worn during field testing" />
</div>

V3 was a Raspberry Pi prototype with a five-layer brain (L0 Guardian, L1 Learner with YOLO-World, L2 Thinker on Gemini Live, L3 Guide, L4 Memory), trialled with the Singapore Association for the Visually Handicapped and a finalist at the Tan Kah Kee Young Inventors' Award 2026.

**What V4 kept (ideas only):** a tool-based agent harness, and modes that set how proactive Cortex is.

**What V4 dropped:** the code, all of it. Several V3 layers only half worked, and V3 safety and memory are not used even as reference designs. `v3_core/` is frozen: bug fixes only, never imported by V4.

| V3 figure | Value |
|:---|:---|
| Intent routing accuracy | 97.7 % |
| Prototype BOM | ~USD 156 |
| Commercial alternatives | USD 2,500+ |

<sub>Measured on V3 hardware; not V4 numbers.</sub>

</details>

---

## ABOUT

Built by **Asirive**: Haziq Shah (lead engineering), Muhammad Irfan Nuafal and Eryna Natasha. Designed with and for the visually impaired community in Singapore.

*Asir* (Arabic: difficult) + *-ive*. Making the difficult navigable.

[asirive.com/cortex](https://www.asirive.com/cortex) · [github.com/Asirive](https://github.com/Asirive)

<div align="center">
  <img src="https://capsule-render.vercel.app/api?type=rect&color=000000&height=80&section=footer&text=DOOR%20TO%20DOOR.%20ON%20YOUR%20OWN.&fontSize=22&fontColor=EAFF00" width="100%" />
</div>
