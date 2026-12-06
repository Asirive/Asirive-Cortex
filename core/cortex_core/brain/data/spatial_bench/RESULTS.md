# Spatial benchmark results (2026-12-06)

Model: `LFM3-Omni-2B-Q4_0.gguf` + `mmproj-LFM3-Omni-2B-Q8_0.gguf` (sha256 `6d2273a3…`, `8a25f9d1…`), llama.cpp tag b12679
`llama-server`, CPU only (cloud, 4 cores), greedy decoding, 303 questions on 48 images. Method and scoring: `README.md`.
Raw per-question replies (JSON) are in the project files, `cortex-spatial-bench/results/`. One pass per condition; with
n = 303 treat differences under about 5 points overall, or 10 points within a category, as noise.

## Headline

| condition | questions | accuracy | random guessing |
|---|---:|---:|---:|
| `full` (960 px photo) | 303 | **89.1 %** | 35.5 % |
| `box` (16:9, 480x270, like the simulated camera) | 303 | **77.2 %** | 35.5 % |
| `blank` (grey image, every 2nd question) | 152 | 30.3 % | 35.7 % |
| `mirror` (flipped photo, left/right questions without reading) | 43 | 97.7 % | 50 % |

The model really looks at the picture. With no picture it scores at or below chance (30 %), and flipping a photo
left-to-right flips its answers: it was right on both the photo and its mirror on 39 of 43 left/right questions (91 %).
It has a strong prior without a picture (it answers "left" to 30 of 40 left/right questions and "no" to 27 of 29
yes/no questions), so a model that guessed from wording would score well below 50 % on the balanced direction set.

## By category

| category | n | `box` | `full` | blank | chance |
|---|---:|---:|---:|---:|---:|
| direction (left/right/ahead) | 83 | 95 % | 95 % | 38 % | 50 % |
| hierarchy (on/under/behind/between) | 27 | 81 % | 100 % | 15 % | 46 % |
| obstacle (posts, drains, signal state, overhangs) | 31 | 97 % | 97 % | 44 % | 48 % |
| ordering (what you reach first) | 9 | 78 % | 89 % | 0 % | 50 % |
| scene (day/night, wet, colour, people) | 30 | 93 % | 97 % | 47 % | 46 % |
| distance (nearer/farther) | 24 | 92 % | 96 % | 90 %* | 48 % |
| counting | 18 | 72 % | 50 % | 20 % | 17 % |
| **sign_reading** | 81 | **41 %** | **80 %** | 5 % | 7 % |

By difficulty (`full` / `box`): easy 99 % / 96 %, medium 88 % / 73 %, hard 57 % / 30 %.
By place (`full` / `box`): bus interchange 93 / 89, bus stop 93 / 75, walkway 91 / 78, footbridge 89 / 84, crossing 88 / 79,
MRT station 82 / 68. Small samples (19 to 67 questions each).

\* **Distance is a leaky category: do not trust it.** Its blank-image score of 90 % shows the question wording gives the
answer away (I described the nearer object in more detail, or listed it first). Treat the 24 distance questions as
unproven. Ordering (n = 9) is too small to read.

## What this says

1. **Where things are on a clear photo: good.** Left/right/ahead 95 %, obstacles 97 %, containment 100 % at full
   resolution, and the flip test says it is geometry, not a language habit.
2. **Reading signs: not reliable, and it gets worse at the camera size.** 80 % at 960 px but 41 % at 480x270. At box
   resolution most failures are invented text, not "I can't read it": "Singapore", "Red Bull", "Skyway" for a station
   name or an advertisement. A blind user cannot tell an invented sign from a read one. Station codes, bus numbers
   and arrows on signs were the worst.
3. **The resolution gap is the biggest finding.** Direction, obstacle and scene barely move (0 to 4 points); hierarchy loses 19 (100 → 81 %), ordering 11, and
   sign reading 39. (Counting went up, 50 → 72 %, which on 18 questions is noise.) Whether the glasses' camera and the NPU encoder
   match the `box` condition here is untested. Read the `box` column as the realistic one, and it is still an upper
   bound (clean daylight photos, one photographer).
4. **Counting is poor (50 % at full, 72 % at box on 18 questions) and the truths are partly subjective** (benches,
   pillars, gates); do not build on it either way.
5. Easy questions are essentially solved (99 %); the errors are in medium and hard questions, which is where a
   street scene will be.

## Honest failure examples (full = 960 px unless noted)

| id | question | truth | model said |
|---|---|---|---|
| sg16-08 | Is anyone crossing the road on the zebra stripes? (empty crossing) | no | "Yes" |
| sg42-04 | Is the smaller sign (Woodlands North) on the left or the right? | right | "left" |
| sg22-04 | Is the yellow taxi on the left or the right side of the picture? | left | "right" |
| sg05-05 | Is the roof support post close to the path on the left or right? | right | "left" |
| sg08-03 | Which sign is nearer: the large MRT sign overhead or the small P sign far down the path? | large MRT sign | "small green sign with the P" |
| sg18-03 | Which way does the arrow on the Jalan Kayu sign point? | left | "right" |
| sg41-02 | The floor sign has two arrows: which directions? | left and ahead | "left and right" |
| sg04-02 | Station code on the Kallang sign? | EW10 | "Kallang" |
| sg31-01 | Number on the front of the bus? | 190 | "130" (box: "120") |
| sg11-04 | Brand on the round red sign? | Hitachi | "TENGC" (box: "Red Bull") |
| sg44-02 | First destination for Platform A? | Jurong East | "Aeroport East" (box: "Singapore") |
| sg23-02 | Street name on the small green sign? | Jelebu Rd | "Jelub Road" (box: "Bridge Road") |
| sg40-02 | How many gates show a green light? | 3 | "2" (box: "1") |

The first one matters most for Cortex: a confident "yes, someone is crossing" about an empty road.

## What I would do with this (suggestions, not decisions)

- Treat spatial layout answers as usable on clear scenes, but expect about 1 wrong side in 20 on direction questions, and weaker results in MRT stations (68 % overall at
  box resolution, against 78 % for walkways and 79 % for crossings).
- Route all sign, number and station-code reading through `read_text_or_identify` (a higher-resolution crop or the
  Gemini takeover) and never let the 2B model's own words stand for text it could not read. A guard that refuses
  to speak digits/names read at box resolution is the cheapest fix to test.
- Re-run this with frames from the real glasses camera before believing any box number. The `box` condition only
  approximates it.

## Known limits of this run

- The first pass (280 questions) had 29 "yes" answers against 1 "no" and a fixed option order; it scored 88.6 % at full
  resolution. I rebalanced (24 "no" questions added, option order shuffled per question) and re-ran everything; the
  old numbers are not used. That is the only change made after seeing results, and no wording was tuned.
- `blank` covers half the questions (every second one) to save time; on the same 152 questions `full` scores 90.1 % and
  `box` 78.9 %.
- Tags are mine (a model) from looking at each photo once; some truths (counts, "nearer") are judgement calls.
