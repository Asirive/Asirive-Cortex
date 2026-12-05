# apps/ — AGENTS.md

**Domain:** user-facing surfaces (device CLI today, companion app and web
dashboard next).
**Owner:** app domain agent. Languages: Python (CLI), Dart/Flutter (companion
app, greenfield), TypeScript (web dashboard, greenfield).
**RULE: every new file, module or behavior change in apps/ MUST update this
AGENTS.md in the same change. No exceptions. This file is the first thing the
domain agent reads and the last thing it writes.**

Reference architecture: `docs/architecture/V4-ECOSYSTEM.md`.

---

## What lives here today

| Path | Role | Status |
|:---|:---|:---|
| `cortex/` | Device CLI + Textual TUI launcher (`python -m apps.cortex all`) | Active dev tooling |
| `cortex/__main__.py` | Command router: all, test, test-live, layer0, camera, audio, status, tui | Active |
| `cortex/cli/` | Rich logging setup, command implementations, live TUI | Active |
| `cortex/cli/boxsync.py` | `python cortex.py sync ...`: push `core/` to the box over SSH (key login, tarball streamed over ssh stdin so Dropbear works), plus venv install and remote tests. Settings via `CORTEX_BOX_HOST/USER/PORT/PATH` | Active dev tooling, used against the Q8B |
| `mobile/` | Flutter companion app (owner and companion sides, calls, helper setup). See `mobile/README.md` | Built, untested on device; USB link missing |
| `laptop_dashboard/` | V3 FastAPI/WebSocket browser dashboard + GPU layer-1 service | DEPRECATED: replaced by the companion app + web dashboard. Keep only as message-shape reference |

Root entry wrappers `cortex.py`, `cortex`, `cortex.bat` call into this package.

## The companion app (greenfield, Flutter)

One application, iOS first (majority of blind users are on iOS/VoiceOver),
Android in scope. Two modes:

- **User mode.** Device pairing (QR code in person or remote invite link, USB
  claim), settings, beta opt-in, feedback submission, per-companion permission
  grants (friends, family, certified medical professionals; the user selects
  exactly who sees what), mic controls.
- **Companion mode.** User location (30-day TTL, consented per companion) and
  WhatsApp-style voice calls. NEVER a live camera feed. NEVER stored photos
  or video.

App responsibilities beyond UI: relay (phone GPS over USB to the compute
module, internet via tether), VoIP (WebRTC), provisioning, OTA delivery
(download -> USB -> compute module -> glasses MCU).

Login: Apple ID + email. iOS "Always" location + background navigation mode
while tethered. GPS is used outdoor only.

## The web dashboard (greenfield)

React/Svelte frontend against the Go fleet gateway API: fleet view, update
rings, feedback tab. Dev/alpha on the self-host server, VPS at beta.

## Hard rules

1. Accessibility is the product: VoiceOver/TalkBack support, screen-reader
   labels, no color-only states. The user may be totally blind, partially
   sighted, or a sighted companion.
2. Privacy surfaces: location and calls only for companions; no live feed
   anywhere in the UI; no media in feedback.
3. Keep `python -m apps.cortex` as the stable device CLI contract; document
   any new subcommand here.
4. Motion (`mobile/lib/motion.dart`, one token set: `Mo`): every animation
   ends on its own (it costs battery, and tests rely on `pumpAndSettle`).
   Decorative loops play a few cycles and rest (`CxLoop(times: n)`); the only
   open-ended loops show a live state (ringing, scanning for a code, your live
   position, a check running) and stop the moment it ends. The phone's
   "remove animations" setting turns all of it off: every duration goes
   through `Mo.of(context, …)` and controllers check `Mo.reduced`. Fades keep
   their semantics, and content on its way out is excluded from semantics so
   a screen reader only hears the new screen.

## How to run and check

```bash
python -m apps.cortex all        # full system
python -m apps.cortex status     # env / config / layers
python -m apps.cortex test-live  # Gemini Live probe
py -3 -m compileall apps         # syntax gate after changes
```

## Change log (append one line per meaningful change)

- 2026-10-12: AGENTS.md created. laptop_dashboard marked deprecated; Flutter
  app and web dashboard defined as greenfield targets.
- 2026-10-30: `mobile/` Flutter app added and every screen matched to the mockups; tests rewritten (49 pass). USB link, push and device testing still open.
- 2026-10-30: `mobile/lib/box_link.dart` added: real `DeviceLink` over the USB tether network (see `docs/architecture/PHONE-BOX-LINK.md`). `DeviceLink.handOver` now takes the whole claim reply.
- 2026-10-30: `mobile/lib/push.dart` added: the app registers its FCM/APNs address with the gateway after sign-in and clears it on sign-out. Off without Firebase config files; see mobile/README.md for the accounts needed.
- 2026-10-30: "Extra contrast" now really brightens secondary text and outlines (`Cx.high`, the `...C` colours in theme.dart), not just bold text.
- 2026-10-30: review fixes: pairing needs the box's key first and keeps the link secret before sending; sign-out clears push more reliably (`session.dart`).
- 2026-11-12: mobile/android: Android Gradle Plugin 9.1.0 -> 9.1.1 (Flutter 3.50 requires at least 9.1.1); needs NDK 28.2.13676358 installed in the SDK. Debug APK builds with --dart-define GATEWAY_URL=https://infra.asirive.com and DEVICE_WS_URL=wss://209.25.142.16:2613/ws/device. Not yet installed or run on a phone (USB install blocked by the phone's own setting).
- 2026-11-23: mobile: motion + sizing pass on every screen. New `lib/motion.dart` (one curve family; shared-axis page transitions; CxPress tap scale + haptic; staggered screen entrance; CxSwitcher/CxAppear/CxCount/CxPulse/CxLoop). `theme.dart` gained `Cx.measure` (scales mockup sizes to the phone, clamped 0.84-1.12), one spacing scale (4/8/12/16/24/32) and a 560 max content width. Fixed heights became minimum heights; all raw GestureDetectors now press with feedback; maps fill the screen with a pulsing dot (CxMap); calls pulse while ringing and names stay on one line. Pull to refresh on Home/People/Following/Settings. Reduced motion is honoured and looping animations are off under tests. New `test/layout_test.dart` renders the main flows at 320/360/430 wide and 1.3x text and fails on any overflow (it found and fixed overflows in intro, settings and the Home battery). 81/81 tests pass. Debug APK installed on the phone and Home checked by screenshot; other screens not yet checked on the device.
- 2026-11-23: mobile: real maps and live location. Added flutter_map + latlong2; `lib/map.dart` (CxLiveMap: OpenStreetMap's keyless tiles darkened with flutter_map's darkModeTileBuilder — CARTO's dark tiles now return an "API key required" image; tile.openstreetmap.org is for light use only, so move to a hosted or paid tile source before many users, accuracy ring, pulsing dot, place pin, credit shown on screen), `lib/places.dart` (Nominatim search/reverse-address, only on an explicit search press; distance and direction words). `LocationSource` gained `watch()` (GPS stream, LocationOff with reason), `granted()` and `openSettings()`. New `screens/map.dart` replaces the placeholder MyMapScreen: follows the GPS, shows the street address, shares to PUT /v1/me/location only while someone has the location grant (first fix, then every 30 s or 25 m), search with results, "Walk there" opens walking directions, "Say where I am" speaks the address. Home quietly refreshes the shared position on load if permission was already given (never prompts). Companion "Where they are" uses the same map, refreshes every 20 s, shows their address and "Go to them". Fixed: Home hid "Find a place" once glasses were paired (stray else); the arrow ring on Home tiles was clipped. 85/85 tests pass. Installed on the phone; the map screen itself was not opened on the device (phone blocks USB taps); tile and search servers verified reachable.
- 2026-11-27: launcher icon is the Asirive mark (was Flutter's default): Android legacy mipmaps + adaptive/monochrome vector (`res/drawable/ic_launcher_foreground.xml`, marks inside the 66dp safe circle), iOS AppIcon set. Generated from `docs/design/asirive-logo.svg`; the in-app `CxLogo` already drew it.
- 2026-11-27: Install link is now https://infra.asirive.com/app/cortex.apk, signed with the permanent Cortex key by the gateway server (infra/deploy/apk_signer.py). The GitHub release holds only `cortex-ci.apk` (throwaway-signed, not for phones); the repo-secrets signing step is gone.
- 2026-11-27: motion for the starting pages (`motion.dart`: `Reveal`, `PopIn`, `CxPageTransitions`): the logo builds itself on the loading screen, root screens cross-fade, the intro steps slide in the direction you go (swipe works too) with self-drawing illustrations (route, warnings, typing dots before the answer, contacts), and Welcome and the sign-in pages arrive in a short stagger. Buttons squish when pressed. Android gets the custom page transition; iOS keeps Cupertino for swipe-back. Rule 4 added. Tests: `test/motion_test.dart`.
- 2026-12-03: merged the two motion passes (2026-11-23 every-screen pass + 2026-11-27 starting pages) into one system on `Mo`. Kept: the stagger on every screen, CxPress, CxSwitcher, maps and sizing (11-23); the self-building logo (now also the loading screen), Reveal/PopIn, the intro swipe and self-drawing illustrations, Cupertino transitions on iOS/macOS (11-27). Fixed on the way: rising and switching content is now read by a screen reader at once and outgoing content is hidden from it; 29 implicit animations ignored "remove animations" (all now `Mo.of`); the splash pulse, hero float, Home safety wave and set-up nudge looped forever (splash/hero now play once, wave and nudge 3 times). Rule 4 updated. 110 tests pass (motion_test 16).
- 2026-12-05: mobile: helper setup gained step 4 of 6, "How tall is the owner?" (`eyeHeightFromCm`: 0.936 x height, 110-220 cm; sent as phone-link op `fit`; skippable, the box then guesses 1.60 m eye height). New `screens/memory.dart`: Settings > Things Cortex remembers (list built-in and own items, add with what it looks like, remove, forget all places; the box's own refusal is shown). `DeviceLink` gained `setEyeHeight`, `memoryItems`, `addMemoryItem`, `removeMemoryItem`, `forgetMemory`. Layout tests now cover the helper flow and memory screen; they found and fixed two overflows (helper top bar with back + step + Stop on 360-wide phones: the step moves under; the internet check status line). `test/real_box_fit_memory_test.dart` is driven by `core/tests/test_phone_fit_memory_cross.py`. 125 tests pass, 2 skipped (the real-box ones, run from core). Not run on a phone.
