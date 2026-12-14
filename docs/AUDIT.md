# Local Read-Aloud (Kokoro TTS) — Session Audit & Handoff

**Status:** Working, user-accepted 2026-07-16 (perceived start ~200–300ms, flow judged
smooth and seamless in daily use). **2026-07-17, two rounds:** (1) fixed "random slow
words" via final-word compression (§5 item 6) + word-highlight caption overlay
(`overlay.py` + `/now`, §8). (2) User reported reads after the first were choppy
(fast/slow churn, stalls, worst on small texts) and mandated **steady flow — chunk
boundaries only at commas/periods**. Root causes found and fixed (§5 item 7):
stopword-backup shrank chunks past the 2.24x gap constraint; density learned from
raw audio was inflated by Kokoro's fixed ~0.7s padding after every short read;
the compressor fired on unpunctuated text ends. Chunking now packs whole CLAUSE
atoms — verified live, zero gaps/cutfixes across long, short, unpunctuated and
interrupted reads. Also added in-page browser-extension highlighting (§8).
Earlier (2026-07-16) changes:
budget chunking verified (0 gaps); START cut to ~500–600ms server-side via
audio-budgeted first chunk + speech-weighted chars + boot warmup; boundary stalls
killed via silence trimming + CUT_PAUSE; markdown/TUI sanitizing; terminal reading via
clipboard path (window-aware Ctrl+Alt+R, new Ctrl+Alt+T); VS Code `copyOnSelection`
enabled.

**Machines, in order** (a number is only valid for the machine it was measured on):
- **ORIGINAL desktop, through 2026-08-08:** Windows 11, Intel i5-12400F
  (6 P-cores), RTX 4060 Ti 8GB, 16GB DDR4, with Kokoro on the **CPU**.
  §4 was fitted here.
- **Laptop, from ~2026-08-09:** Intel **i7-11370H (4 cores / 8 threads)**,
  **GTX 1650 4GB** + Intel Iris Xe, 16GB. Windows 11, on the GPU from
  2026-08-11; dual-booted into Fedora 44 (GNOME) from 2026-08-18.
- **Omarchy desktop, from 2026-10-06:** Omarchy 4.0.4 (Arch, Hyprland) on
  an i5-12400F + RTX 4060 Ti 8GB + 16GB, the ORIGINAL desktop's CPU and
  GPU, with Kokoro on the **GPU** (CPU mode on demand). The entries from
  2026-10-06 on were measured here.
- **Windows VM on the Omarchy desktop, 2026-10-19:** Windows 11 (build
  26200) under KVM, 8 vCPUs, 6.3 GB, **no GPU**. Only the Windows retest
  in §8 was measured here.

**Most numbers in §4 do not transfer to either later machine** — each one's
values are in §8: 2026-08-11 (laptop, Windows), 2026-08-18 (laptop, Fedora),
2026-10-06/07 (Omarchy desktop).
**Root:** `C:\kokoro\`

---

## 1. What this is

A hotkey-driven read-aloud system. Select text anywhere → **Ctrl+Alt+R** reads it aloud
→ **Ctrl+Alt+S** stops. Ctrl+Alt+R is **window-aware** (details in §8): terminals never
get a simulated Ctrl+C (that means "interrupt" there); their selection is read through
UI Automation (Windows Terminal, 2026-10-19), else from a clipboard changed < 10s ago; inside
VS Code, clipboard *freshness* tells terminal selections from editor/markdown-preview
selections, so `.md` files read correctly too. **Ctrl+Alt+T** reads the clipboard
as-is anywhere. Fully local, no network, no clipboard polling (everything fires only
on an explicit hotkey).

**Why it exists:** the original goal was a read-aloud tool for long text. Piper TTS was
tried first but had two problems: mediocre pronunciation, and the wrapper around it
polled the clipboard and read *anything* that got copied. Both are solved.

### Architecture

```
[G Hub mouse macro OR keyboard]
        │  Ctrl+Alt+R
        ▼
  read_aloud.ahk          AutoHotkey v2. Saves clipboard → sends Ctrl+C →
        │                 restores clipboard → POSTs text over localhost.
        │  HTTP POST      Clipboard is never left modified.
        ▼
  tts_server.py           Flask on 127.0.0.1:5111. Model resident in memory.
        │                 Splits text → synthesizes → time-stretches → plays.
        ▼
  [speakers]
```

Two processes, both background, talking over localhost. The server holds the model
so there is no per-invocation load cost.

---

## 2. Files

| Path | Purpose |
|---|---|
| `C:\kokoro\tts_server.py` | The server. All tuning lives in its config block. |
| `C:\kokoro\read_aloud.ahk` | Hotkey front-end (AutoHotkey **v2**). |
| `C:\kokoro\highlighter.py` | **In-place** word highlighter for native apps (UIA + layered window). |
| `C:\kokoro\extension\` | Browser extension: in-page word highlighting (load unpacked). |
| `C:\kokoro\overlay.py` | Caption strip (retired from autostart — user wants no bottom transcript). |
| `C:\kokoro\start_tts.vbs` | Launches all three, hidden, logs to `server.log`. |
| `C:\kokoro\server.log` | Server output when started via the `.vbs`. **Read this first on any failure.** |
| `C:\kokoro\highlighter.log` | Highlighter diagnostics (on since 2026-07-21). Rotated to `.log.1` at each start. |
| `C:\kokoro\highlighter.err` | Highlighter stderr — where an import/COM-init crash lands. Empty = healthy. |
| `C:\kokoro\env\` | The virtualenv (not in git; rebuild via `requirements.txt`). |
| `C:\kokoro\README.md` | Fresh-machine setup guide. |
| `C:\kokoro\requirements.txt` | Pinned deps from the known-good venv. |

2026-07-17 cleanup: deleted the unused ONNX model+voices (~340MB, rejected engine §6),
the `*.bak` server backups, `kokoro.rar` (manual backup of the same scripts), and the
day-one test files (`test_kokoro.py`, `test_0.wav`, `debug_read_aloud.ahk`). **Git is
the safety net now** — repo: https://github.com/sayed-qutob-work/kokoro-read-aloud

**Dependencies outside the venv:**
- **eSpeak NG** — `C:\Program Files\eSpeak NG`, on PATH. Required for phonemization.
- **AutoHotkey v2** — `%LOCALAPPDATA%\Programs\AutoHotkey\v2\AutoHotkey64.exe`
  (**per-user install** — this is why `assoc .ahk` reports nothing; that's normal).

**Autostart:** shortcut to `start_tts.vbs` in `shell:startup` (Win+R → `shell:startup`).

**Linux, from 2026-10-17:** none of the runtime files above are next to the code.
`paths.py` puts `settings.json` in `~/.config/kokoro-read-aloud/`, and the logs and
`calibration.json` in `~/.local/state/kokoro-read-aloud/` (§8, 2026-10-17).

---

## 3. Current config (in `tts_server.py`)

```python
ENGINE = "torch"          # kokoro via PyTorch. "onnx" exists but is slower — see §6.
KOKORO_VOICE = "af_heart"
MODEL_SPEED = 1.15        # asked of Kokoro itself. KEEP <= 1.3.
PLAYBACK_SPEED = 1.8      # WSOLA time-stretch after synthesis, pitch-preserving.
SENTENCE_PAUSE = 0.1      # absolute seconds after real sentence ends; NOT stretched.
CUT_PAUSE = 0.03          # after mid-sentence chunk cuts (see §5 item 4).
FIRST_CHUNK_AUDIO = 2.0   # SECONDS of audio in the opening chunk — sets START.
                          # START ≈ 104ms + 248ms × this. Live-tunable via /config.
CHUNK_CHARS = 240         # ceiling on any chunk (speech-weighted chars).
MIN_CHUNK_CHARS = 25
SAFETY = 0.7              # fraction of playback budget spent per chunk.
VERBOSE = True
PREFETCH = 2
```

Effective reading speed = `MODEL_SPEED × PLAYBACK_SPEED` = **2.07x**.

**Why speed is split into two knobs:** Kokoro's `speed` parameter rescales its duration
predictor, so at 3x the model physically cannot articulate and garbles onsets and
sentence endings. Keeping the model at ~1.15 and doing the rest with WSOLA
time-stretching after synthesis gives the same speed with none of the mush.
**Do not raise `MODEL_SPEED` above ~1.3.**

Live tuning without restarting (restart = model reload):

```powershell
Invoke-RestMethod -Uri http://127.0.0.1:5111/config -Method Post -ContentType "application/json" -Body '{"playback_speed":2.0}'
Invoke-RestMethod -Uri http://127.0.0.1:5111/config     # also reports measured_density / measured_rt
```

Changes via `/config` are in-memory only — write them into the file to persist.

---

## 4. Measured facts (do not re-guess these)

All fitted from this machine's own logs. **Every estimate made without measuring during
this session was wrong, and always optimistic.** Trust only these.

> ⚠️ **SCOPE, added 2026-08-11: this table is a property of the ORIGINAL
> desktop, not of the project.** The laptop it moved to on 2026-08-09
> synthesizes on its CPU at **~1.7x realtime, not 4.03x**, and that single
> difference invalidates the
> throughput row, the gap-constraint row, the synthesis-cost fit, the START
> figures and the thread count. The rule "measure, don't estimate" was always
> the point; what this section got wrong was implying the *results* were
> portable. **Numbers below marked (ORIGINAL) have been superseded — the
> laptop's values are in the 2026-08-11 §8 entry, the Omarchy desktop's in
> 2026-10-06/07.** Anything
> describing Kokoro's *behaviour* rather than this hardware's *speed*
> (silence padding, markdown inertness, cut lengthening, per-word timestamps)
> is model-level and does still transfer.

| Fact | Value | Evidence |
|---|---|---|
| Kokoro synthesis cost (torch) | `synth_ms = 104 + 247.8 × audio_seconds` | R²=0.995, n=15 |
| Throughput (torch) | **4.03x realtime** | same fit |
| Throughput (kokoro-onnx) | **3.89x realtime** — *slower* | R²=0.997, n=8 |
| `torch.get_num_threads()` | **6** — all P-cores, already maxed | direct check |
| START latency | ≈ chunk-0 synth time + ~5ms | START−synth = 3–10ms across ~15 blocks |
| Audio per character | **0.074 – 0.295 s/char** — varies 4x | observed; this is why fixed char ramps fail |
| WSOLA time-stretch cost | ~15ms on 14s of audio | negligible, ruled out |
| Gap constraint | chunk-1 audio must be < **2.24x** chunk-0 audio | predicted 15/16 real gaps |
| First synth after model load | **2.4–3.1x RT** vs 4.0x warm (~350ms penalty) | 3 cold starts observed |
| Boot warmup synth ("Warm up.") | **534ms**, paid before "ready" | 2026-07-16 log |
| Digit expansion when spoken | "In 2024, revenue grew 34.7%" = 30ch → **4.3s** (0.143 s/char) | 2026-07-16 log |
| Density per *weighted* char | **0.064–0.070, stable across prose AND numeric text** | 2026-07-16, both test blocks |
| START after latency fix | **507–599ms**, prose and dense alike | 2026-07-16, matches 104+248×audio fit |
| Kokoro silence padding | **~280ms leading, ~400–500ms trailing, EVERY synthesis** | measured via silence-run analysis |
| Inline markdown (`**` `` ` ``) | **inert** — byte-identical audio | same analysis; do NOT re-suspect it |
| Markdown list markers (`- `) | real pauses (752ms vs 432ms) and +2s audio on a 2-bullet text | same analysis |
| Bare word-boundary cut | final word lengthened **2–4x** ("the" 0.087→0.350s, "jumps" 0.300→0.550s, "and" 0.113→0.425s) | 2026-07-17 token-timestamp test |
| Clause-boundary cut (`, ; :`) | **no** artificial lengthening ("dog" 0.600→0.525s) | same test; comma cuts are benign |
| Per-word timestamps | KPipeline `Result.tokens` carry `start_ts`/`end_ts` per word, aligned with the audio buffer | verified in installed pkg, used by cutfix |

Current measured behaviour: **START ≈ 500–600ms**, steady-state playback clean, no gaps.

---

## 5. The chunking design (the non-obvious part)

Naive approach — split text into equal chunks — fails two ways at once:

1. **Big first chunk** → long wait before any sound (110 chars ≈ 2.4s on this machine).
2. **Small first chunk** → it plays for so little time that the *next* chunk can't be
   synthesized before playback runs dry → gap right after the first sentence.

A fixed `CHUNK_RAMP` multiplier was tried and **failed**, because it ramps *characters*
while the real constraint is *audio seconds*, and the conversion between them swings 4x.
A "1.6x" char ramp produced a **3.85x** audio ramp on real text. It also ramped from the
previous *target* rather than the previous *actual*, so a short first sentence
(15 chars vs a 40 target) meant chunk 1 jumped **4.3x**.

**Current design — budget-driven, self-calibrating:**

- `play_until` — wallclock when banked audio runs out. This is the real budget.
- `density` — seconds of audio per character, EMA, **learned live**.
- `rt` — throughput, EMA, **learned live**.

Before each chunk: `affordable_audio = budget × SAFETY × rt`, converted to chars via
`density`. No fixed multiplier anywhere.

Sentences are the packing unit, and atoms are **rejoined before synthesis** — Kokoro sees
the same text it would have anyway, so joins are free. Only chunk *boundaries* cost
prosody. A sentence is sliced only if it alone blows the budget with nothing buffered.

**Added 2026-07-16 — three refinements, all measured:**

1. **Speech-weighted characters.** Digits weigh 5, `$%€£` weigh 7, everything else 1
   (`wlen()` in the code). "2024" → "twenty twenty four" is why raw char counts swung
   4x; weighting collapsed measured density to a stable 0.064–0.070 s/weighted-char
   across prose and dense numeric text alike. All sizing (`CHUNK_CHARS`, targets,
   density) is in weighted units now.
2. **First chunk budgeted in audio seconds** (`FIRST_CHUNK_AUDIO = 2.0`), converted to
   weighted chars via the learned density. START is now ~constant regardless of text:
   507ms (dense) / 586ms (prose), vs 1103–1461ms before.
3. **Clause-boundary cuts** (`cut_point()`): when a sentence must be sliced, prefer the
   last `, ; :` boundary in the back half of the window over a bare word boundary —
   Kokoro drops pitch at a cut as if the sentence ended, least damaging at a comma.
4. **Silence trimming at boundaries** (`trim_silence()`): Kokoro pads every synthesis
   with ~280ms leading + ~400–500ms trailing silence. Untrimmed, every chunk boundary
   was **~0.5s of dead air** (trailing + SENTENCE_PAUSE + leading) — heard as
   "stops for half a second after a word", worst with the small early chunks of the
   START fix. Now trimmed to 50ms breath each side, then a controlled pause is added:
   `SENTENCE_PAUSE` (0.1s) after real sentence ends, `CUT_PAUSE` (0.03s) after
   mid-sentence slices. Boundary dead air: ~0.8s → ~0.13s mid-sentence.
5. **Input sanitizing** (`sanitize()`): markdown list markers, headers, table pipes,
   box-drawing chars and arrows are stripped before chunking (terminal text is full
   of them). Inline `**`/backticks are inert to Kokoro (measured) but stripped anyway.

**Added 2026-07-17 — the "random slow words" fix (user-reported):**

6. **Bare-cut final-word compression** (`compress_final_word()` + `_STOP_TAIL` in
   `cut_point()`). User heard the voice "slowing down on some words" arrhythmically.
   Measured cause: Kokoro treats ANY cut as an utterance end and lengthens the final
   word 2–4x (§4). Clause cuts at `, ; :` are clean; **bare word-boundary cuts** (the
   `cut_point` fallback, common in the small early chunks of the START ramp) each
   produced one drawn-out word. Two-part fix, both verified live: (a) bare cuts back
   up past trailing function words (a 4x-stretched "the" was the worst case), so cuts
   end on content words; (b) the chunk's per-word timestamps (`Result.tokens`) locate
   the final word, and if its duration exceeds ~1.3x the chunk's own median
   per-phoneme rate it is WSOLA-compressed back to it (factor clamped ≤2.5, crossfaded
   splices), *before* the global time-stretch. Logged as `cutfix 'word' 0.60s / 1.92`.
   Live test 2026-07-17: 5/5 bare cuts caught, 0 gaps. The remaining word-to-word
   pacing variation is Kokoro's natural prosody (stressed/content words are longer),
   which the 2.07x speed makes more noticeable — that part is the model, not a bug.

**Added 2026-07-17 later — clause-atom rewrite (supersedes how often item 6 fires):**

7. **Chunk boundaries only at `, ; : . ! ?` — user-mandated steady flow.** After
   item 6 shipped, real use showed reads after the first were choppy: (a) the
   `_STOP_TAIL` backup shrank sliced chunks below the audio the budget planned,
   violating the 2.24x gap constraint (§4) → stalls; (b) `density` was learned
   from RAW audio including Kokoro's fixed ~0.7s silence padding — negligible on
   long chunks, dominant on short ones, so every small read inflated density and
   shrank all later chunks (matches "the smaller the text, the worse");
   (c) `compress_final_word` fired on selections without ending punctuation,
   speeding up natural endings. Fixes, all deployed + verified live:
   - `split_atoms` splits sentences into **clause atoms** at `[,;:]\s` (clauses
     keep their punctuation, so rejoining reconstructs the exact sentence —
     joins stay free). Bare cuts only remain for a single clause > CHUNK_CHARS.
   - `_take` never slices: first atom is always taken whole; an underfilled buf
     (< target/2) also takes the next atom whole (a tiny chunk banks too little
     audio for the 2.24x constraint). Returns a `final` flag.
   - density = SPEECH seconds per wchar (trim now happens BEFORE stretch and
     before learning); `rt` stays on raw audio, matching the §4 synth fit.
   - compression skipped when `final` or chunk ends in any of `.!?…,;:`;
     the utterance's last chunk gets SENTENCE_PAUSE even unpunctuated.
   - `play_until` update is gen-guarded under `self.lock`: a `/speak` racing a
     finishing synth could inherit ~2–14s of stale budget → monster first chunk.
   **Cost, measured:** START on a clause-poor opening is now the whole first
   clause: observed 1332ms on a 76-char opening clause (was ~500–600ms). This is
   the user's explicit trade: flow > start latency. `FIRST_CHUNK_AUDIO` is now a
   packing target, not a cap. Supersedes §9's START figure.

**Known limit:** a chunk whose density is far off the running average still gaps *once*,
then adapts (weighting has removed the *predictable* part of that variance). The fixed
ramp gapped *every* time.

---

## 6. Rejected — do not redo

| Option | Verdict | Why |
|---|---|---|
| **Piper TTS** | Rejected | Quality ceiling. VITS optimized for Raspberry Pi realtime; espeak-ng phonemizes *everything*. Kokoro uses espeak only as OOD fallback. |
| **Speaking Arabic (Piper `ar_JO-kareem`, MMS-TTS `mms-tts-ara`)** | **Tried, rejected by ear — 2026-10-11** | Kokoro 0.9.4 has no Arabic: its English G2P spells each letter's Unicode name (`دفا` → "arabic dal, arabic fa, arabic alif", measured). Both engines were fast enough (Piper 5.9 s audio in 144 ms on CPU; MMS 6.8 s in 55 ms, 246 MiB VRAM), and Piper was wired in for Arabic runs inside English text. The user judged the result unusable and asked for it reverted. **Shipped instead:** `sanitize()` strips Arabic script (and any `()`/`[]`/`«»` left empty), so it is silent; an all-Arabic selection says nothing. |
| **kokoro-onnx** | **Tested, rejected** | 3.89x vs torch's 4.03x. Worse on both the marginal rate (+3.8%) and fixed cost (130ms vs 104ms). Model files deleted 2026-07-17; the `ENGINE="onnx"` code path remains but needs `pip install kokoro-onnx` + re-downloading the files. |
| **torch thread tuning** | No headroom | Already 6/6 P-cores. |
| **`MODEL_SPEED` > 1.3** | Rejected | Garbles onsets/endings. Use `PLAYBACK_SPEED` instead. |
| **Trimming AHK `Sleep`/`KeyWait`** | Pointless | AHK contributes ~0 to START. Measured. |
| **In-place highlighting in VS Code's integrated terminal, via the terminal's OWN TextPattern** | **Impossible — proven 2026-07-18, still true. NOT true of Windows Terminal (measured 2026-10-19, §8): its `TermControl` reports real on-screen rects and highlights in place.** This row was written "in a terminal" from an xterm.js-only probe. | xterm.js (VS Code's integrated terminal) paints text to a canvas and exposes it to accessibility through a hidden off-screen DOM mirror. Probed live: terminal text reports rects at `x=-11571` and `x=-14907`, height `58557`, for a window occupying `x=-1928..8`. UIA gives the text but no usable geometry and nothing bridges the two. Reading terminal text still works (that is `copyOnSelection`, unrelated). **Narrowed 2026-07-21** — the *ancestor* path is a different story, see §8. |
| **Solaar for remapping the Logitech G Pro Wireless's buttons (Linux)** | **Tested, rejected — 2026-08-18** | Solaar's button remapping needs the HID++ `REPROG CONTROLS` feature (`0x1B00`/`0x1B04`). The G Pro Wireless exposes `MOUSE BUTTON SPY` (`0x8110`) and `ONBOARD PROFILES` (`0x8100`) instead — it's a gaming mouse, profile-programmed via G HUB's protocol on Windows, not the productivity-line reprogrammable-controls feature MX-series mice expose. `solaar show` confirms the feature is simply absent. Used `input-remapper` (evdev/uinput-level, Wayland-safe) instead — see 2026-08-18 §8 entry. |

### GPU — **TESTED AND ADOPTED 2026-08-11 on the GTX 1650 laptop.** See the
### 2026-08-11 entry in §8 for the measurements. Result: **25.03x RT** (from
### 1.77x on the laptop's CPU), **348MB VRAM** — not the 1–2GB estimated
### below. The rest of this section is the ORIGINAL desktop's reasoning and
### is kept because that verdict was correct *for that machine*; both of its
### quantitative claims (VRAM cost, and the CPU-bound 104ms floor, actually
### 35ms on GPU) turned out to be over-estimates.

### GPU on the ORIGINAL desktop — the one open option, **untested there**

Kokoro auto-detects CUDA. Installing a CUDA torch (`--index-url .../cu124`, ~2.5GB)
into the venv would **silently** enable it.

- **Estimated** gain: chunk-0 synth ~2400ms → ~200ms. **This is an estimate and estimates
  in this session have been consistently wrong. Measure before believing.**
- **Cost:** ~1–2GB VRAM held permanently, on an 8GB card shared with other everyday
  GPU workloads (local LLMs, games). The server autostarts and runs all day.
- **Floor:** the 104ms fixed cost is phonemization + Python — CPU-bound. GPU can't touch it.
- **Verdict:** declined on this machine. Reconsider if the RTX 3090 (24GB) upgrade happens —
  2GB of 24 is noise.

---

## 7. Operating procedures

### The one discipline that matters

**Editing `tts_server.py` does nothing to a running process.** Python reads source once at
startup. If a server is already on 5111, launching another fails with "address already in
use" and dies — silently, because the `.vbs` hides the console. The old one keeps serving.
Everything looks fine and your edits appear to be ignored.

**Always: kill → verify port empty → start.**

```powershell
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -like '*tts_server.py*' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

Get-NetTCPConnection -LocalPort 5111 -State Listen -ErrorAction SilentlyContinue
# ^ MUST print nothing before starting

cd C:\kokoro
env\Scripts\python.exe tts_server.py
```

cmd equivalent of the kill: `taskkill /F /IM python.exe` (blunter — kills all Python).

### Error decoder

| Symptom | Meaning |
|---|---|
| `Unable to connect` / `0x80072EFD` | Nothing listening. Server isn't running. |
| `404 Not Found` | Server running, but **old code**. Kill and restart. |
| `400` on `/speak` | Empty text — the G Hub macro fired with nothing selected. By design. |
| MsgBox "cannot reach tts_server.py" | AHK is fine, Python side is down. |
| `BadZipFile` | Corrupt download (`curl` without `-L` on a GitHub release). |
| `ModuleNotFoundError` | Wrong interpreter. Use `env\Scripts\python.exe -m pip`, never bare `pip`. |
| `ImportError: DLL load failed ... An Application Control policy has blocked this file` | **Smart App Control (SAC) turned ON.** It blocks unsigned compiled `.pyd`s — here spaCy's `transition_system.cp312-win_amd64.pyd`, imported via `misaki → spacy` at server startup. Confirm: `Get-WinEvent -LogName Microsoft-Windows-CodeIntegrity/Operational` shows an event **3077/3033** naming the blocked file; `HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy\VerifiedAndReputablePolicyState` = `1` (On), `0` (Off). **Fix (2026-07-25):** turn SAC Off in Windows Security → App & browser control → Smart App Control settings, then **reboot** (policy loads at boot). SAC has **no per-app exceptions** and turning it Off is **one-way** (can't re-enable without resetting Windows). Not caused by uninstalling an app — SAC just switched on. |

### Shell traps hit this session

- **PowerShell vs cmd.** `Invoke-RestMethod`/`$vars` are PS-only. `curl`/`taskkill` are cmd-friendly.
- **`pip install kokoro>=0.9.4`** — in PowerShell `>` is a *redirect*. It silently created
  a file named `=0.9.4` and installed nothing. **Always quote:** `pip install "kokoro>=0.9.4"`.
- **`curl` in PowerShell** is an alias for `Invoke-WebRequest`. Use `curl.exe`, and `--%`
  to stop PS parsing, or just use `Invoke-RestMethod`.
- **`curl -L`** is mandatory for GitHub release URLs (they redirect to a CDN).
- **`env\Scripts\python.exe -m pip`** — never bare `pip`. Guarantees the right interpreter.
- **The venv must be Python 3.12 — `py -3.12 -m venv env`, never `python -m venv env`.**
  `kokoro` declares `Requires-Python >=3.10,<3.13`. On a 3.13+ venv pip filters out
  every 0.8.x/0.9.x wheel and reports `No matching distribution found for kokoro==0.9.4`,
  listing only the ancient 0.7.x line as available. The *first* line of that error
  (`Ignored the following versions that require a different python version`) is the
  real message; the rest reads like a network failure and isn't one. Hit 2026-08-05:
  the venv had been rebuilt from 3.14.6 (the only interpreter then installed, at
  `%LocalAppData%\Python\pythoncore-3.14-64`) and every dependency install failed.
  Fixed by `py install 3.12` (3.12.10) → delete `env` → `py -3.12 -m venv C:\kokoro\env`
  → reinstall `requirements.txt`. Rebuild **in place** at `C:\kokoro\env` so the
  hardcoded `env\Scripts\python.exe` paths in `start_tts.vbs` stay valid. Do not
  "fix" this by unpinning to a 0.7.x `kokoro` — different model/voice API generation,
  and every number in §4 was measured on the pinned set.
- **`Get-Content -Raw | ConvertTo-Json` sends garbage to `/speak`.** `Get-Content`
  returns a String *decorated with note properties* (`PSPath`, `PSDrive`, `PSProvider`…),
  and `ConvertTo-Json` serializes all of them — so `@{text=$t} | ConvertTo-Json`
  produces `{"text": {"value": "...", "PSPath": ...}}` and the server dies with
  `AttributeError: 'dict' object has no attribute 'strip'` (a 500, not a 400).
  **Cast it:** `$t = [string](Get-Content $f -Raw)`. Hit 2026-07-25 while scripting a
  highlighter test.
- **Linux: `python3` in a shell here is the repo venv (3.12), not the system
  interpreter.** The venv auto-activates from the profile, so anything that
  imports system packages built for **3.14** — `evdev`, `inputremapper` —
  fails, and confusingly: a bare `import evdev` gives `ModuleNotFoundError`,
  while forcing the path onto `sys.path` gives
  `cannot import name '_input' from partially initialized module 'evdev'
  (most likely due to a circular import)`. That is **not** a circular import,
  it is a 3.14 `.so` refusing to load in a 3.12 interpreter. Use
  **`/usr/bin/python3`** explicitly for anything touching system site-packages.
  Hit 2026-08-19 while validating input-remapper macros.
- **Windows 11 suppresses `TrayTip`.** All AHK errors now use `MsgBox`. Do not revert.
- **AHK tray icon hides** behind the `^` arrow. Settings → Personalization → Taskbar →
  Other system tray icons → toggle AutoHotkey on.

### Fresh-machine setup — MEASURED 2026-08-05, corrects two long-standing claims

A clean clone + rebuild on this box (everything outside the repo was gone: no
Python 3.12, no venv contents, no eSpeak, no AHK, no HF cache). Four findings,
all verified end to end by a real `/speak`, not by reading code:

- **eSpeak NG is NOT a required install any more.** This file and the README
  both said it must be on PATH. Wrong with the pinned versions: `misaki[en]`
  pulls in **`espeakng-loader`**, which ships `espeak-ng.dll` + `espeak-ng-data`
  *inside the venv* (`env\Lib\site-packages\espeakng_loader\`). Proof, on a box
  with no eSpeak anywhere and nothing on PATH: `misaki.espeak.EspeakFallback`
  phonemized `zzyzx` → `zˈizˈɪzks` and `supercalifragilistic` →
  `sˌupəɹkˌælɪfɹˌæʤɪlˈɪstɪk`, and a full `/speak` produced real audio for both
  (`/now` word timings: `zzyzx` 0.743→1.173, i.e. 430ms of actual sound).
  Out-of-dictionary words are the *only* path that reaches eSpeak, so this is
  the decisive test. Don't reinstate the `.msi` prerequisite without re-measuring.
- **`start_tts.vbs` assumed a per-user AutoHotkey install and silently launched
  nothing on a machine-wide one.** The installer offers both; line 13 hardcoded
  `%LOCALAPPDATA%\Programs\AutoHotkey\v2\`, and `sh.Run` on a missing .exe
  raises nothing. Symptom: hotkeys dead, no error, no log, server perfectly
  healthy — indistinguishable from an AHK bug. Now checks `%LOCALAPPDATA%` then
  `%ProgramFiles%` and MsgBoxes if neither exists.
- **`misaki` self-downloads `en_core_web_sm` (~13MB spaCy model)** the first
  time it phonemizes — a network step nothing documented. It prints pip-style
  progress from inside the server; that output in `server.log` is expected, not
  a failure.
- **First-run model fetch goes through `hf-xet`, not plain HTTP.** The blob sits
  at 0 bytes as `….incomplete` for the whole transfer, so "cache is 0.0 MB"
  mid-download means nothing. Progress lives in
  `~\.cache\huggingface\xet\logs\xet_*.log`; look for
  `File reconstruction completed successfully … total_bytes_scheduled:327212226`.

### Server-side gotchas encoded in the code — don't undo them

- **PortAudio is not thread-safe.** `stream.abort()` from Flask while `_play_loop` is inside
  `stream.write()` can hang the audio system. All stream ops go through `audio_lock`.
  This caused a real freeze when interrupting playback mid-read.
- **`sd.play()` re-opens the audio device every call** (~50–150ms). One persistent
  `OutputStream` is held instead.
- **Kokoro's `synth()` must collect all yielded chunks.** An earlier version `return`ed the
  first and silently dropped text.
- **lang_code is derived from the voice prefix** (`af_`→'a', `bf_`→'b') automatically.
- **`SENTENCE_PAUSE` is appended after time-stretch**, so it stays absolute. At 1.8x this
  makes it feel ~1.8x longer than at 1x — that's why it's 0.1, not 0.25.

---

## 8. OPEN items (updated 2026-07-16)

### RESOLVED: budget chunking verified

Three real blocks (~15 chunks) on 2026-07-16: **zero GAP lines** (baseline: 5 gaps in
16 blocks). `dens` adapts as designed. Closed.

### RESOLVED: START latency (was ~1–1.5s, now ~0.5–0.6s)

Deployed and measured same day — see §5 additions and §4 new rows. (The `.bak`
restore points were deleted in the 2026-07-17 cleanup; git history is the safety
net now.) Live knob:

```powershell
Invoke-RestMethod -Uri http://127.0.0.1:5111/config -Method Post -ContentType "application/json" -Body '{"first_chunk_audio":1.5}'
```

`1.5` → START ≈ 475ms, `1.0` → ≈ 350ms, at increasing risk of a choppier opening
(shorter first phrase). 2.0 is the deployed default. **Not yet judged by ear** — the
first cut now lands at a clause boundary; user should confirm it sounds fine.

### RESOLVED: "hotkey doesn't work" after the 2026-07-16 reboot — it was terminals

Diagnosis chain (each step verified): autostart was fine, server was fine, AHK was
firing — the AHK line-trace showed `ClipWait` timing out: **Ctrl+C was copying
nothing**. Browser text worked; **terminal text (VS Code integrated terminal running
Claude Code) never did**, because:

1. In a terminal, **Ctrl+C means "interrupt"**, not copy — it only copies if a
   selection still exists when it arrives.
2. **TUI apps like Claude Code redraw constantly, and every redraw clears the
   terminal selection** — it is usually gone before the simulated ^c lands (~150ms
   after the hotkey). The ^c then hits the shell as a real interrupt.

**Fix (deployed):**
- `terminal.integrated.copyOnSelection: true` in VS Code user settings — terminal
  selections hit the clipboard at mouse-up, no keystroke involved.
- New **Ctrl+Alt+T** hotkey in the `.ahk`: speaks the clipboard **as-is**, no ^c
  dance. Terminal flow: select → Ctrl+Alt+T. Fires only on explicit keypress — this
  is NOT the hated clipboard polling.
- Ctrl+Alt+R kept as-is for everything else, plus: retries ^c once in event mode,
  and on total failure shows a 2.5s ToolTip pointing at Ctrl+Alt+T (was: silent).

**Superseded same day, twice:** Ctrl+Alt+R is now window-aware, so the one G Hub
mouse button works everywhere:

- **Pure terminals** (WindowsTerminal, conhost, …): clipboard path, no ^c ever sent
  (^c = interrupt there). Needs copy-on-select in that terminal (Windows Terminal:
  `"copyOnSelect": true`). **Superseded 2026-10-19:** the selection is now read
  through UIA, so Windows Terminal needs no setting, and a stale clipboard is no
  longer read as the selection (§8, 2026-10-19).
- **VS Code (Code.exe)** is both terminal and editor, disambiguated by **clipboard
  freshness** (`OnClipboardChange` timestamp in the `.ahk`): clipboard changed
  externally < 3s ago → that IS the terminal selection (copyOnSelection fires at
  mouse-up) → speak it, send nothing. Stale → focus is the editor / markdown
  preview → normal ^c dance (plain copy there); if the dance yields nothing, fall
  back to the saved clipboard. This fixed "reading `.md` files speaks the last
  copied thing". `ClipBusy` masks the dance's own clipboard churn from the
  freshness timestamp — don't remove it.
- **Everything else**: the classic copy dance.

Residual quirks, accepted: pressing the hotkey in a terminal with nothing selected
re-reads the last clipboard; selecting in the VS Code *editor* within 3s of an
external clipboard change speaks the clipboard instead of the selection. Both are
misfire-shaped and stoppable with Ctrl+Alt+S. Ctrl+Alt+T = explicit clipboard read.

### Note on process listing (don't re-diagnose this)

`env\Scripts\python.exe` on Windows is a **venv launcher** that spawns the base
`Python312\python.exe` as a child. Two `python.exe` processes for one server, and the
**child** owns port 5111, is NORMAL — not a duplicate server.

### Remaining from before

Done 2026-07-17 — ONNX files deleted with the rest of the cleanup (§2).

### DEPLOYED 2026-07-17: word-by-word highlighting (Speechify-style), user-requested

User chose the **overlay caption window** form (the only universal one — other
apps' windows cannot be painted into; a browser extension would be web-only and
remains a possible phase 2). How it works:

- `synth()` returns per-word `(text, n_phonemes, start_ts, end_ts)` from
  KPipeline tokens (§4). `_synth_loop` maps them through every audio transform:
  `compress_final_word` updates the final word's end, `time_stretch` divides by
  `PLAYBACK_SPEED`, `trim_silence` now returns the leading-trim offset which is
  subtracted. `_play_loop` stamps wallclock at chunk start.
- **`GET /now`** returns `{active, text, words:[[w,start,end]...], word: idx, t}`
  — which word is sounding at this instant. Werkzeug logging for `/now` is
  filtered out of `server.log` (12 polls/s all day would bloat it).
- `overlay.py` — tkinter strip, frameless, topmost, bottom-center, launched by
  `start_tts.vbs` via `pythonw.exe` (so: TWO `pythonw.exe` processes = one
  overlay, same venv-launcher pattern as the server, don't re-diagnose). Polls
  80ms while visible / 500ms hidden; shows the current chunk, dims spoken words,
  blue-highlights the sounding word; hides ~0.7s after playback ends.
  **Drag to move, right-click to close.** Server never knows it exists; killing
  the overlay changes nothing else.

Verified 2026-07-17: `/now` word index tracks reading order across chunks
(sampled live), goes inactive after `/stop`, screenshot confirmed the rendered
strip mid-playback ("into the" dimmed, "quiet" highlighted). Not yet judged by
eye at real reading speed — highlight lag vs audio, if any, is bounded by the
output-stream latency (~tens of ms) + ≤80ms poll; if it feels late, lower
POLL_MS or subtract a fixed offset in overlay.py.

**Round 2 (same day): in-page highlighting** — user wants the highlight ON the
word in the page (Speechify proper), not a strip underneath. Built as a browser
extension in `C:\kokoro\extension\` (the only way to paint inside a page):

- `content.js` snapshots the selection as one DOM Range per word on
  `selectionchange`, polls `/now` through `background.js` (MV3 content scripts
  are CORS-bound; the service worker fetches with `host_permissions`), aligns
  spoken tokens to the snapshot in reading order (normalized match, bounded
  forward scan), and paints via the **CSS Custom Highlight API** — zero DOM
  mutation, cannot break page layout.
- Install: browser → extensions page → Developer mode → **Load unpacked** →
  `C:\kokoro\extension` (works in Chrome/Edge/Brave/Vivaldi).
- Limits: DOM text only — no PDFs in the built-in viewer, no Google Docs
  (canvas). Non-web sources never match; the overlay covers those. The overlay
  and extension coexist; right-click the overlay to close it, or remove its
  line from `start_tts.vbs` to stop autostarting it.
- **NOT yet verified in a real browser** (built blind); the server side it
  depends on (`/now`) is verified. First-run check: select a paragraph, hit
  Ctrl+Alt+R, watch for the blue word marker following the voice.

**Round 3 (same day): highlight the ORIGINAL text, everywhere — deployed.**
User clarified: no transcript anywhere, the source text itself must light up —
browser, Notepad, `.md` files, wherever. Windows cannot restyle another
process's rendered text, but `highlighter.py` achieves the same look:

- Per utterance it anchors the spoken text in the focused app via **UI
  Automation TextPattern**: the live selection if the app kept it (editors do
  after ^C), else `FindText` of the utterance head in the document (terminals
  drop selections). New `GET /utterance` serves the original pre-sanitize text;
  `/now` gained an `utt` counter to detect utterance changes.
- Each spoken token is located with `FindText` inside the not-yet-spoken
  remainder (self-aligning; tolerant of markdown that `sanitize()` stripped,
  so `**bold**` in an `.md` still matches its inner word). Bounding rects are
  re-queried every 80ms, so scrolling moves the marker.
- The marker is a tiny **per-pixel-alpha layered window** (`UpdateLayeredWindow`,
  premultiplied BGRA, `WS_EX_TRANSPARENT` = click-through, `NOACTIVATE`,
  PerMonitorV2 DPI-aware — ctypes prototypes matter, handles truncate to 32-bit
  without them) that jumps word to word, tinting the word `#3d5afe` at ~43%.
- **Verified end-to-end 2026-07-17 in Notepad**: scripted select-all + `/speak`,
  screenshot mid-read shows the word "pine" tinted in place at the moment it
  was spoken. Known cosmetic: the marker is line-height tall (UIA reports full
  line rects), so it can poke above short glyphs.
- Apps with no TextPattern (or Chromium with accessibility off) simply get no
  marker — the browser extension covers web pages properly. `overlay.py` was
  removed from `start_tts.vbs` per the user's explicit "no bottom transcript";
  the file stays for anyone who wants it back.
- Needs `comtypes` (added to requirements.txt). Highlighter is a third hidden
  `pythonw.exe` pair at startup; killing it affects nothing else.

**Round 4 (2026-07-18): multi-app support finished; verified by the user.**
Round 3 worked only in Notepad. Each remaining app failed for its own reason;
all diagnosed from live UIA probes and a debug log, none by guessing.

- **Firefox** — the TextPattern is not on the focused element but on a
  *document ancestor* of it, and the accessibility engine warms up **lazily**
  (the first queries after startup return empty selections and zero rects).
  Fix: `candidate_patterns()` yields the focused element, then up to 8
  ancestors, then the first TextPattern descendant; anchoring retries for
  `ANCHOR_WINDOW` (6s) instead of giving up on the first miss, and `locate()`
  no longer caches misses.
- **VS Code editor (`.md`)** — needs `"editor.accessibilitySupport": "on"` in
  user settings, *and* `FindText` ranges report **zero rects** until the range
  is `Select()`-ed: VS Code only materializes geometry near its accessibility
  "page", and selecting moves the page. Fix: on empty rects, `Select()` once
  per word, harvest rects, then collapse to a bare caret so VS Code stops
  painting its own selection block over the word.
- **The paragraph-boundary anchoring bug** (this is the one that made the
  browser feel random). The server flattens the selection into one line,
  joining a heading to the paragraph beneath it with whitespace; in the
  document those are separate text runs, so `FindText` of a 60-char head
  matched *nothing*. With a live selection the anchor came from the selection
  and worked; the moment the user clicked away and cleared it, the FindText
  fallback failed on every passage spanning a heading — i.e. most real ones.
  Fix: `head_candidates()` returns progressively shorter search strings,
  longest first, splitting on runs of 2+ spaces (the tell that flattening
  happened) so a bare heading is tried. Longest-first matters: a short
  fragment can match a nav item and anchor the whole read in the wrong place.
- **First word of a read was never highlighted** — not a highlighting bug.
  `POLL_IDLE` was 0.5s, so up to half a second passed before the highlighter
  even noticed a read had started, by which time the voice was a word or two
  in. Continuation chunks always started at word 0; only an utterance's first
  chunk lost words — that asymmetry is what identified it. Now 0.12s.
- **Debug logging**: set `KOKORO_HL_DEBUG=<path>` before launching
  `highlighter.py` and it appends timestamped anchor decisions (which document
  it locked onto, via selection or which search string) and per-token rects.
  Off unless the variable is set. This is how Round 4 was diagnosed — every
  earlier attempt guessed and was wrong. Use it before theorising.
- **Verified by the user 2026-07-18**: `.md` in VS Code — every word, correct
  positions. Firefox — repeated reads with the selection cleared between them,
  including heading-spanning passages, all correct; first word included.
- **Known cosmetic (accepted by the user):** in VS Code, the `Select()` needed
  to materialize geometry moves the caret into the word, and VS Code's own
  `editor.occurrencesHighlight` then faintly tints every other instance of
  that word. It cannot be suppressed from outside the editor. Optional user
  fix, scoped so code files keep the feature:
  `"[markdown]": {"editor.occurrencesHighlight": "off", "editor.selectionHighlight": false}`.
- **Deliberately NOT changed:** `Anchor.__init__` accepts the first non-empty
  selection without checking it matches the text being spoken, so a stale
  selection elsewhere could in principle hijack the anchor. Logged as a latent
  risk, not a fix — the debug log showed the selection path anchoring to the
  correct document every single time, and this is the path everything relies
  on. Do not "fix" it without evidence it actually bites.

### DEPLOYED 2026-07-21: highlighter instrumentation + crash-proofing (`plan.md` Phases 0 & 1)

User reports three symptoms in daily use: (A) some reads never highlight,
(B) some glitch, (C) some start dark and begin working two–three lines in.
`plan.md` maps them to ten code-verified root causes (RC1–RC10). Nothing about
*frequency* is known yet, so this deployment **changes no timing and no
control flow** — it only makes the log answer the ranking question. Anything
that alters behavior (retry cadence, the 6s give-up, the wipe grace period,
the 0.15s HTTP timeout) is Phase 2+ and deliberately untouched.

- **Logging is on by default now.** `start_tts.vbs` sets
  `KOKORO_HL_DEBUG=C:\kokoro\highlighter.log`, and the highlighter rotates the
  previous log to `highlighter.log.1` at startup (rotate, not truncate: if it
  died and was relaunched, the traceback that killed it survives).
- **The launcher no longer uses `pythonw.exe`.** It runs `python.exe` inside a
  hidden `cmd` with `> highlighter.err 2>&1`, the same pattern as the server.
  Reason: `pythonw` has *no stderr at all*, so an import or COM-init failure —
  which happens before `main()`, before any guard, before dlog exists — left
  literally no trace. That is RC5's worst form: dead all session, invisible.
  Verified by launching a module that fails to import; the traceback landed in
  the `.err` file. **So the highlighter is now a `python.exe` pair, not a
  `pythonw.exe` pair** (two processes is still normal — venv launcher + child).
- **New log lines**, each tied to the RC it proves or kills:
  `START` (proof of life) · `UTT n begins` · `ANCHOR try#k +Δs` (RC1: count the
  rounds before success) · `ANCHOR ok/FAILED` with the head candidates (RC3) ·
  `GIVEUP … RC2` when the 6s window expires unanchored · `WIPE utt=…` on every
  `active:false` · **`RESUME utt=… after Δs dark — RC6`** when the *same* gen
  reappears within 5s of a wipe, which is the signature of a mid-read state
  wipe rather than a finished read · `FETCH fail/ok` (RC9; first failure of a
  run always logged, a continuing outage collapses to one line per 10s) ·
  `POLL ERROR` / `FATAL` with tracebacks.
- **Crash-proofing (Phase 1):** the whole poll body is now
  catch-log-continue with an escalating sleep (0.25s → 2s cap) so a repeating
  fault can't spin the CPU or the log; `main()` itself is wrapped in a
  restart-after-2s loop; `Marker.draw` checks `CreateDIBSection`/`bits` for
  NULL (`from_address(None)` was a real process-killer) and releases its DC +
  bitmap in a `finally` — the old straight-line path leaked a DC per raised
  exception, and GDI exhaustion is what makes `CreateDIBSection` start
  returning NULL in the first place. `d["text"]` → `d.get("text") or ""`.
- **Verified live 2026-07-21** (Notepad, warm): `ANCHOR acquired on try#1,
  0.01s after utt start`, every token from idx=0 logged with rects, `WIPE` at
  end of read. Fault injection (raise every 15th poll) confirmed the loop
  guard: 6 `POLL ERROR` tracebacks logged, process alive, highlighting
  continued throughout.
- **Not done, and it's the user's step:** ranking RC1–RC10 by observed
  frequency needs a day or two of real reads. Read `highlighter.log` then —
  count `GIVEUP` (A), `RESUME` (B/C), `ANCHOR try#` depth (C), and `FETCH
  fail` clustering at chunk boundaries (B) before starting Phase 2. Two
  filters that keep the count honest: **count `RESUME`, never `WIPE`** —
  `WIPE` fires at the end of every normal read and is pure noise, only a
  `WIPE`→`RESUME` pair is an RC6 event; and for RC9 read the exception type —
  `timeout`/`TimeoutError` clustering mid-read is RC9, `URLError` (connection
  refused) just means the server wasn't running.

### OBSERVED 2026-07-21, hours after the logging went in: the VS Code terminal partly highlights — §6 was too broad

User read Claude Code's output in the VS Code integrated terminal and saw the
highlight track it — "the last maybe four lines, not 100% accurate but a good
amount". Nothing was changed to make that happen; it has presumably worked
since Round 4 and nobody noticed. The log says exactly why:

```
cand[0] how=None doc='Terminal 5, ✳ Implement Phase 0 and Phase 1 loggin'
cand[1] how=findtext['Two smaller things in th'] doc='… File Edit Selection View Go Run Terminal'
ANCHOR ok via=findtext['Two smaller things in th'] cand=1
```

`cand[0]` **is** the terminal element and it is as useless as §6 says — no
selection, FindText miss. The anchor came from `cand[1]`: an **ancestor, the
whole VS Code window's document**, reached by the 8-level parent walk that
Round 4 added for *Firefox*. Ranges found there report sane geometry —
17px-tall lines at real screen coordinates — not the `h=58557` garbage the
terminal's own pattern hands out. So §6's verdict is correct about the
mechanism it tested and wrong as a blanket claim.

**Measured, same reads** (154 unique tokens across 4 utterances):

- **83 of 154 tokens (54%) ever got a rect.** The rest never did.
- Every hit landed on one of **6 distinct line tops** (y = 425, 1141, 1158,
  1175, 1209, 1345) — i.e. the highlight worked on a handful of lines and was
  dark everywhere else, which is precisely "the last four lines". Why those
  lines materialize geometry and the others don't is **not yet diagnosed** —
  the obvious suspect is the same viewport/accessibility-page effect that
  forces the `Select()` fallback in the VS Code editor, but that is a guess
  and this project's guesses have a 0% hit rate. Instrument first.
- **Added the same evening** (still behavior-preserving), because both gaps
  showed up while reading the numbers above:
  - `cand[]` lines now carry
    `who=<image.exe> '<Name>' [<ClassName>]` — e.g.
    `who=Notepad.exe 'Text editor' [RichEditD2DPT]`. Process name is resolved
    via `QueryFullProcessImageNameW` and cached per pid; the whole `_ident()`
    path is skipped unless `KOKORO_HL_DEBUG` is set, since each property read
    is a cross-process COM call.
  - Per-token lines now carry **`found=` and `sel=`**. This split matters:
    `found=0` means FindText could not locate the token in the remainder (an
    alignment / anchoring failure) while `found=1 rects=[]` means it was
    located but the app materializes no geometry for it (the viewport /
    accessibility-page effect). **Both used to log as `rects=[]`**, so the
    "54% of tokens" figure above cannot distinguish them — treat it as a
    ceiling on one cause, not a measurement of either. `sel=1` marks the poll
    where the `Select()` fallback ran.

**Also confirmed in the same 60 seconds: RC6 is real, in the wild.**
`RESUME utt=15 after 0.12s dark` and `RESUME utt=17 after 0.37s dark` — two
mid-read state wipes in one minute of normal use, each one a re-anchor plus a
cursor reset to the utterance head. That is `plan.md` Phase 4's evidence gate,
met on day one.

### MEASURED 2026-07-21 evening: the Phase 0 ranking. RC6 is the whole problem; RC1/RC2/RC9 never fired

19 real user reads (utt 9–28, ~22:40–23:04, `highlighter.log` + `.log.1`).
Counts are structural — parse on the `HH:MM:SS ` prefix + keyword, **never
`"RESUME" in line`**: the user reads this project's own prose aloud, so token
lines contain the words `RESUME`, `GIVEUP`, `ANCHOR try#`. The first pass at
this analysis reported 89 RC6 events; the real number was 1. Don't repeat it.

| RC | What the log says | Verdict |
|---|---|---|
| **RC6** wipe on transient `active:false` | **5 events / 19 reads ≈ 26%.** Dark gaps 0.12, 0.37, 0.49, 0.61, 0.74s | **Confirmed, dominant, worse than predicted — fix this** |
| RC1/RC2 slow or abandoned anchor | **0.** Every one of the 19 anchored on `try#1`, 0.01–0.03s. Zero `GIVEUP` | Not observed — Phase 2 is unjustified |
| RC9 HTTP timeout | **0** `FETCH fail` in ~25 min of polling at 12/s | Not observed — leave the 0.15s timeout alone |
| RC5 crash | 0 `POLL ERROR`, 0 `FATAL`, 1 `START`, empty `.err` | No crash since the guards; window too short to claim they were needed |

**RC6 costs more than `plan.md` predicted.** The plan expected "0.5s dark gap
+ backwards jumps". Observed on utt 26 (markdown preview of `plan.md`, live
selection, anchored on try#1, painting correctly):

```
23:02:38 WIPE utt=26 anchored=True chunk='3. Optional hardening:'
23:02:39 RESUME utt=26 after 0.61s dark -- RC6
23:02:39   cand[0] how=None who=Code.exe 'plan.md - kokoro - Visual Studio Code - ' []
23:02:40   cand[0] how=None who=Code.exe 'Terminal 5, …' [xterm-helper-textarea]
         … 6 attempts, all ANCHOR FAILED, rest of the read dark
```

The preview element that had the selection **was no longer among the
candidates** — in those 0.61s the focus moved (by try#3 the candidates are
the terminal). The discarded anchor was still a perfectly valid UIA range;
nothing about it had gone stale. So the real cost of RC6 is not a gap, it's
**losing the whole remainder of a read**, because re-anchoring depends on
focus and focus is a moving target. That is the argument for Phase 4's grace
period: never re-derive an anchor that still works. All five observed gaps
are ≤0.74s, so the plan's ~2s grace covers them with room to spare.

**Not concluded, deliberately:** VS Code tokens located at 2% (7/321) looks
alarming but 2 of those 3 reads were *terminal* reads (§6: unsupported), and
the third is utt 26, which worked until RC6 killed it. Notepad was 16/16 =
100%. There is no Firefox or `.md`-editor read in this sample — i.e. **no
data yet on the surfaces the highlighter is actually for.** Get some before
theorising about VS Code.

### DEPLOYED 2026-07-21: Phase 4 — the anchor survives a transient `active:false`

The fix the measurements above justified. `/now` going inactive no longer
destroys anything: the marker still hides immediately (nothing is sounding),
but `anchor`, `utt_seen`, `chunk_seen` and the resolved-token cursor are held
for `GRACE = 2.0s`. If the same `utt` comes back inside that window the read
continues untouched — no `candidate_patterns()` re-run, no cursor reset to the
utterance head, no backwards jumps. Only a genuine end (>2s) or a different
`utt` releases the anchor.

Why holding beats re-deriving: the anchor is a UIA range that never went
stale — but rebuilding it depends on *focus*, and focus moves. Utt 26 is the
proof (§8 above): 0.61s of silence, and by the third retry the candidate list
was the terminal instead of the markdown preview that had the selection.

New log vocabulary: `IDLE` (inactive, anchor held) → either `HELD after Xs
idle — RC6 avoided` or `DROP … read is over`. `RESUME` now means something
sharper than before: a same-`utt` read reappearing *after* the grace already
expired, i.e. **GRACE was too short** — if those start showing up, raise it.

**Verified 2026-07-21, both paths:**

- Real read, Notepad, 131 tokens: 131/131 located and painted (100%),
  `IDLE` → `DROP utt=39 idle 2.09s` at the end. No behavior change to a
  normal read.
- Forced RC6, deterministic: a mock `/now` on port 5112 (scratch, deleted)
  served active → `active:false` for 0.7s → active again with the same `utt`
  and an advanced word index. Log: `IDLE` → `HELD after 0.77s idle (utt=1
  prev=1) -- RC6 avoided, no re-anchor`, and the tokens continue *forward*
  across the gap — idx=17 at x=-1118 before, idx=20 at x=-1006 after, same
  line, same anchor. Pre-fix this is precisely where the read went dark or
  jumped backwards.

**Also added (instrumentation, not a fix):** on `found=0` the token line now
carries `rem=` — the first 30 chars of the search cursor's remaining range.
Every observed all-miss read (terminal 0%, Firefox 4%) located a few tokens
and then missed *every* subsequent one, which smells like `remaining` having
collapsed to nothing or been dragged past the text by one bad `FindText` hit.
`rem=''` would confirm collapse; `rem=` showing text far past the spoken word
would confirm the jump. **Not yet diagnosed — read this field before
theorising.** That is the next open question, and it is worth more than the
remaining phases: it is what stands between a 4% Firefox read and a 98% one.

### DIAGNOSED 2026-07-21 (late): the two remaining bugs, both named by the log

The `rem=` field paid for itself on the first read. Both all-miss failures
have concrete mechanisms now; neither is fixed yet.

**Bug A — cursor runaway.** `locate()` only ever moves `remaining` forward,
and `FindText` has no word-boundary concept, so **one bad hit is permanent**.
Utt 40 (terminal read, anchored on the VS Code *window* document):

```
idx=0 tok='So'     found=1 rects=[(-1279,886,16,17)]      <- correct
idx=1 tok='.md'    found=1 sel=1 rects=[]                 <- matched the "AUDIT.md" TAB LABEL
idx=2 tok='worked' found=1 sel=1 rects=[]
idx=4 tok='first'  found=0 rem='￼ ￼ Terminal 5, ✳ Implement Ph'
... every later token: found=0, same rem
```

`rem=` shows the cursor parked in VS Code's *chrome* — tab labels, the
terminal's a11y label — miles past the prose being read. Another read shows
`rem='d Succeeded '` (the status bar). The text the next token needs is now
*behind* the cursor, so nothing matches again, ever. This is why terminal /
window-anchored reads score 0–2% while the same code scores 98–100% elsewhere.
Two composing fixes, both in `plan.md` Phase 5's spirit: (1) verify word
boundaries after a `FindText` hit — that alone rejects `.md` inside
`AUDIT.md`; (2) a recovery rule — after K consecutive misses, reset
`remaining` to the anchor's original range instead of staying lost forever.
A hit yielding no rects while earlier hits had them is also a strong
wrong-match tell, but the VS Code editor legitimately needs `Select()` first,
so don't use rect-emptiness alone as the reject signal.

**Bug B — the anchor can't reach the page document in Firefox.** Utt 38 and
43 never anchored (12 tries, `GIVEUP`, read dark). The only candidate offered
was `who=firefox.exe 'Not impossible, but "hardware-free" and…'` whose whole
document *is* that one paragraph — a fragment of the page, not the page.
The ancestor walk surfaced the real page document on utt 37 and 42
(`'WiFi-based through-wall person detection'`) but not on 38 and 43, in the
same browser minutes apart. When it does surface, Firefox is excellent:
**utt 42 = 94/94 tokens, 100%.** So Firefox isn't broken — reaching the right
element is. Needs a wider net than "focused element + 8 ancestors" (e.g. the
foreground window's element via `ElementFromHandle`), which is Phase 3.

**Correction to the ranking above:** the earlier entry says Phase 2 (anchor
retry cadence) is "unjustified by the data". That sample contained **no
Firefox reads**. With them, anchoring took **3, 7 and 12+ attempts** — at
`ANCHOR_RETRY = 0.5s` that is 1.1s, 3.2s and never. Firefox's lazy
accessibility engine is exactly the cold-start case Phase 2 was written for,
so **Phase 2 is justified for Firefox specifically**; it remains pointless for
Notepad/VS Code, which anchor on try #1 every time. Phase 6 (HTTP timeout)
is still unjustified: zero `FETCH fail` across every read so far.

### DEPLOYED 2026-07-21: Bug A fixed — word-bounded matching + a cursor that can rewind

Two changes in `Anchor`, addressing the runaway diagnosed above:

1. **`_word_bounded()`** — after a `FindText` hit, expand one character each
   way (`MoveEndpointByUnit(…Character, ±1)`) and reject the hit if either
   neighbour is alphanumeric. `Anchor._find()` then skips up to
   `FIND_RETRIES = 4` bogus hits before giving up on a token for that poll.
   Punctuation neighbours stay legal, so markdown tolerance survives
   (`bold` inside `**bold**` still matches).
2. **`MISS_RESET = 8`** consecutive `locate()` failures rewind `remaining`
   to `last_good` — the cursor position after the last *verified* hit.
   Previously the cursor only moved forward, so being wrong once meant being
   wrong for the rest of the read.

**Found while testing, and it is the subtler bug of the two:** a fruitless
`FindText` sometimes returns a **NULL COM pointer rather than `None`**.
`if found is not None` is therefore true for a hit that raises on every use.
The old code cached that NULL as a located range (`found=1 rects=[]`, cursor
stuck); with `_word_bounded` in front of it the NULL would have been *treated
as a valid hit*, since the boundary check can't inspect it and fails open.
Both call sites now test `if found:` / `if not r:`. Don't revert these to
`is not None`.

**Verified 2026-07-21, three ways:**

- Scripted against live Notepad holding `The raining season ended. It rains
  in the evening.` — raw `FindText('in')` returns 5 hits in order; the
  boundary check rejects hits 1, 2, 3 and 5 (inside `raining`, `rains`,
  `evening`) and accepts only hit 4, the standalone word. `_find('in')`
  picks hit 4.
- End-to-end at 1.2 words/s (mock `/now`, so the poll dwells on the short
  word): `tok='in'` painted at **x=-1606 w=16**, sitting exactly between
  `rains` (ends -1614) and `the` (starts -1582). Pre-fix this bound inside
  `rains`.
- No regression: the same rig still logs `HELD after 0.63s idle -- RC6
  avoided`, and a full Notepad read stays 100%. 0 `POLL ERROR`, 0 `FATAL`,
  empty `.err`.

**Still open: Bug B** (Firefox anchor reach) and the Phase 2 retry cadence
that Bug B's data justified. Nothing about Bug A's fix touches those.

### DEPLOYED 2026-07-21: Bug B — and the real reason Firefox reads died

Bug B turned out to be two mechanisms, and the second one was invisible until
the `rem=` field printed the exception instead of swallowing it.

**B1 — the anchor could not reach the page document.** Firefox sometimes
gives focus to a single message block whose document *is* that block, with no
TextPattern ancestor above it; those reads never anchored (12 tries, `GIVEUP`,
dark — utt 38, 43, 57). `candidate_patterns()` now ends with the **foreground
window** (`GetForegroundWindow` → `ElementFromHandle`) and a subtree search
for the first TextPattern under it. Measured cost of that search: **9.9ms on
VS Code, 9.8ms on Firefox, 3.3ms on Notepad** — cheap, but it is deliberately
*last* so the common path never pays for it.

**B2 — the anchored range dies mid-read. This is the one that mattered.**
Firefox rebuilds its accessibility tree as a page re-renders, and every range
into the old tree starts raising. Signature in the log:

```
idx=4 tok='and' found=0 rects=[] rem='<err>'      ... and every token after it
CURSOR rewind x194
```

`locate()` could not tell "no match here" from "this range is dead", so it
rewound 194 times to a `last_good` that was equally dead, and the read stayed
dark to the end. Now `_find()` counts *consecutive COM failures* separately
from misses; `DEAD_ERRORS = 3` flips `Anchor.broken`, and the main loop
rebuilds the anchor mid-read (re-arming the retry window, since the
utterance's original one has usually expired). **This is not a violation of
Phase 4** — Phase 4 says don't discard a *working* anchor during a transient
silence; a range that raises on every call is provably not working.

**Selection validation, finally added** (the latent risk from round 4).
Widening the net to the whole foreground window made "take the first
non-empty selection" genuinely dangerous, so `_selection_matches()` now
compares normalized text (lowercase, alphanumerics only, first 20 chars,
either may be the longer). Mismatch logs `stale selection ignored` and falls
through to the FindText heads.

**Verified 2026-07-21:**

- Dead-range handling, forced for real: anchored and painting in Notepad
  (idx=11 `moves`, real rect), then Notepad was killed mid-read. Log:
  `rem="<err COMError: (-2147220991, 'An event was unable to invoke any of
  the subscribers')"` → `ANCHOR DEAD utt=1 (COMError…) -- re-anchoring
  mid-read`, and **CURSOR rewinds: 0** (was 194). `-2147220991` is
  `UIA_E_ELEMENTNOTAVAILABLE` — exactly what a rebuilt Firefox tree yields.
- Selection validation unit-checked: exact match / longer selection / short
  selection all accepted, unrelated clipboard text rejected, empty rejected.
- No regression: full Notepad read **48/48 painted (100%)**, anchor on try#1
  in 0.02s, zero stale-selection rejections, zero rewinds, zero `POLL ERROR`.

**Still open:** the Phase 2 retry cadence (Firefox needed 2–12 attempts at
0.5s apart; the first attempt almost always fails there because the a11y
engine is cold). And **VS Code terminal reads remain ~0-2%** — but the log
now shows why, and it is not a bug to fix: the window-level document
interleaves the terminal's text with chrome (`rem=' Analyze and plan
highlight sy'` = the tab title), so token order does not follow reading
order. That is §6's "terminals are impossible" reasserting itself one level
up. The 2026-07-21 22:45 batch that painted 6 lines was luck, not support.

### DEPLOYED 2026-07-21 (late): why some pages worked and Gmail never did

User report: "some pages work, claude.ai works sometimes, Gmail not at all."
Both causes found by probing the live a11y tree, not by reasoning.

**1. The foreground-window fallback was finding the URL bar.**
`FindFirst(Descendants, IsTextPatternAvailable)` returns the *first* pattern
in tree order, and in a browser that is browser chrome:

```
cand[1] who=firefox.exe 'Search with Google or enter address' [urlbar-input]
        doc='mail.google.com/mail/u/1/#inbox/FMfcgzQhVWxSxlLJPm'
```

Fixed by searching for `ControlType == Document` **and** TextPattern, and
offering up to `WINDOW_DOCS = 6` of them (`window_candidates()`, factored out
so it can be probed directly with a window handle). On the user's Firefox
that yields all five open pages — including Gmail — with the URL bar demoted
to last resort. Cost: 53ms Firefox, 20ms VS Code.

**2. Gmail's head never matched, because of a mention chip.** The Gmail
document *does* contain the text; the heads the anchor tried did not match it:

```
'My Cousin @Ryan H. was tasked with'  miss
'My Cousin @Ryan H.'                  miss
'My Cousin @Ryan'                     HIT  (rects=1)
```

`@Ryan H.` is its own text run, so any head spanning it fails contiguous
`FindText`. The old ladder bottomed out at *four words* and never got below
the chip. `head_candidates()` now descends 60ch → 30ch → 6 → 4 → 3 → **2
words**, and falls back to the raw first line when the ≥8-char rule would
otherwise return an empty list (short first lines like `Hello.` used to yield
*nothing*). Any inline element — mention, link, `<b>`, emoji — splits a line
the same way, so this is general, not a Gmail quirk.

**Cost of the longer ladder, measured on the pathological case** (text that
matches nowhere, so every candidate × every head is tried): **238ms on VS
Code** (12 FindText over its huge flattened UI document), **69ms on Firefox**
(42 FindText). Inside the 0.5s retry budget, and only paid by reads that were
previously dark anyway. **Note for Phase 2:** if the retry cadence is ever
tightened to ~0.15s, schedule the next attempt *after the previous finishes*
rather than on a fixed timer, or attempts will overlap.

**Verified:** Gmail's exact failed read re-probed against the live document —
the new ladder reaches a hit with a real rect. Regression: Notepad read
**47/47 painted (100%)**, anchor try#1 in 0.02s, `IDLE`→`DROP` clean, empty
`.err`.

### DEPLOYED 2026-07-22: Outlook/Hotmail — it was a tab-count bug, not a site quirk

User: "Gmail and claude.ai now work 100%, Hotmail doesn't — is this
site-specific? We can't tune per site." Correct instinct, wrong culprit. The
log shows the Outlook read offering 8 candidates, and **the Outlook document
is not among them**:

```
cand[1..6]  = the OTHER six tabs (Anikai, VibePlayer, claude.ai, YouTube, Gmail, Anikai)
cand[7]     = urlbar-input, doc='outlook.live.com/mail/0/inbox/id/AQQkADAwATY0MDABL'
ANCHOR FAILED
```

The URL bar proves Outlook was the active tab. It was missing because
`WINDOW_DOCS` was **6** and a browser window exposes **one Document per open
tab** — the 7th tab silently fell off the list. Nothing to do with Outlook;
any site would fail as tab 7. Cap raised to 12.

**Tab ordering, and why it is a correctness fix.** Documents now sort
`IsOffscreen == False` first (stable, so tree order survives within groups).
Measured with Firefox in the foreground: exactly one document reports
`offscreen=0` — the active tab — while background tabs report `offscreen=1`.
The trap: with the window focused, background tabs report **plausible
on-screen rects** (`50,40,2510,1352`), *not* the parked `-31942` they show
when the window is occluded. So anchoring to a background tab whose text
happens to match would paint a marker at a real but wrong position — a
"glitchy highlight", not an absent one. `IsOffscreen` discriminates; rect
coordinates do not. Do not swap this test for a rect check.

**Answering the architectural question, with the evidence to date:** none of
the four fixes contains a site name or a per-site branch, and each one was a
*class* of failure:

| Symptom | Actual mechanism | Scope |
|---|---|---|
| Gmail never highlighted | inline mention chip = its own text run, so contiguous `FindText` of the head missed | any link/bold/emoji/mention, any site |
| claude.ai worked sometimes | Firefox rebuilds the a11y tree on re-render, killing the anchored range | any dynamic/SPA page |
| Hotmail never highlighted | 7th tab dropped by a hardcoded cap | any site, any tab beyond the cap |
| VS Code terminal reads ~0% | window document interleaves chrome with content, so token order ≠ reading order | structural, see §6 — not fixable |

The remaining hard limit is text that never reaches the accessibility tree at
all (canvas-rendered: Google Docs, VS Code's terminal — Windows Terminal is
*not* in this class, §8 2026-10-19). That is a wall, not a
tuning problem, and no amount of per-site work would move it.

**CORRECTION, 2026-07-22, same night.** The claim above that Hotmail "was a
tab-count bug, not a site quirk" was stated with more confidence than the
evidence carried, and the user's next session disproved it: with the cap
raised to 12, Outlook **still fails most of the time — "sometimes works but
rarely."** What was actually proven is only that the cap dropped candidates
on a 7-tab window. Whether Outlook's document was among the dropped ones was
never established; it simply was not in the list.

**The intermittency is the clue, and it points away from a site quirk.**
"Rarely works" is the signature of a *lazily built* accessibility tree — the
same shape as Firefox's engine warm-up in §8 round 4, where the first queries
after a cold start return nothing and later ones succeed. If OWA's document
only materializes sometimes, the fix is retry persistence (Phase 2/D3), not
anything Outlook-specific.

**Diagnostic to run next time it fails — one question, one answer:** read the
`cand[]` lines of that utterance and check whether **any** candidate's
`who=`/`doc=` mentions `outlook.live.com`.
- Present but head missed → run-boundary problem, extend the head ladder.
- Present only on later `try#` numbers → lazy tree, Phase 2 fixes it.
- Absent from every attempt → OWA does not expose its content as a Document
  control type at all, and needs a different condition (probe what control
  type it *does* use before writing code).
Do not guess between these three.

### DEPLOYED 2026-07-25: P0/P0b/P1/P2 — the Select() fallback was killing anchors, and the cursor rewind never worked

User reported highlighting problems after two days of daily use. Diagnosis in
`plan.md` → "2026-07-25 — Re-diagnosis from real daily use"; the four items
below are its Track 1, deployed together. **Read that section before
changing anything here** — in particular §0, which explains why the sample
behind it is 16 minutes and not two days.

**The sample:** 7 real reads, **62 of 654 tokens painted (9%)**. One read was
98% correct until it died. 4 of the 7 were VS Code integrated-terminal reads
(§6, impossible). Two facts the user supplied, which set the scope:
highlighting is **on the right word when it works** (so the `t0`-at-dequeue
audio lead in `plan.md` Phase 4 item 3 is a non-issue — dropped, don't
revisit), and daily reading is **roughly half Firefox pages, half Claude Code
/ terminal output** (so the caption box D1 is now a first-class item, not a
someday one).

**P1 — `Select()` was firing on every surface and is the best candidate for
"a read that was working suddenly stops."** It exists for one thing: the VS
Code *editor* materializes geometry only near its accessibility "page", and
selecting a range moves the page onto it. On a window-level document or a
live browser page the same call moves **the app's real selection**, forcing a
scroll and a re-render — and Firefox rebuilds its a11y tree on re-render,
killing every range into the old one. Measured across the 7 reads:

- **10 `Select()` calls. Geometry produced: 0.** It has never once worked in
  this sample.
- **8 of the 10 were followed within 1–3 polls by `found=0` or `ANCHOR DEAD`.**
- The clean case, utt 5: 117 consecutive painting polls in Firefox → one
  `Select()` → the very next poll returns `-2147220995` (`Object is not
  connected to server`) → `ANCHOR DEAD` → 9 failed re-anchors → dark tail.

Now gated by `Anchor.can_select` to anchors whose **route is
`GetFocusedElement()` itself**. **Gate on the route, never on `cand[0]`** —
the focused element is offered first only when it *has* a TextPattern, so
`cand[0]` is frequently already an ancestor or a window document, which is
exactly the dangerous case. After a legal `Select()`, `Anchor.resync()`
re-derives the cursor from `orig` rather than trusting a range the selection
may have moved.

**Caveat, stated because this project's rule is to state them:** `sel=1`
fires *only* on a hit that already had no rects, so it also *marks* an
already-suspect match — the correlation is not proof of causation. The gate
is itself the experiment: if utt-5-style deaths stop, P1 was causal. The
downside is nil, since the fallback produced geometry 0/10 times.

**P2 — the cursor rewind added 2026-07-21 could not recover, by
construction.** `locate()` assigned `last_good` **after** the advance, so
when the advance was what destroyed the cursor, the rewind target was equally
destroyed. **All 245 rewinds in the sample were futile** — one read rewound
112 times while `rem=''` on 639 consecutive polls. This was also a regression
against `plan.md` Phase 5's own text, which said reset to *the anchor's
original range*; the implementation substituted `last_good` and the original
was never retained. Four changes:

- `Anchor.orig` — the range as acquired, kept for the whole read.
- `last_good` is promoted **only by `confirm()`**, i.e. only from a hit that
  actually produced rectangles. A hit that matched but painted nothing is
  precisely the wrong-document hit that drags the cursor into app chrome;
  enshrining it as the rewind target is what made recovery impossible.
- `_degenerate()` — a collapsed range is detected via `CompareEndpoints`, and
  `locate()` **refuses to adopt** a collapsing advance instead of discovering
  the damage 8 misses later.
- Rewind **ladder** `last_good → orig → stuck`, capped at `REWIND_CAP = 6`.
  Past a handful, rewinding is a symptom, not a strategy — and `stuck` stops
  the read paying a `FindText` per token.

**The cap is per CHUNK, not per read, and that is deliberate.** `stuck` is a
new way for a read to go dark: before, a lost cursor kept trying every poll
and could self-heal on a long unambiguous token. Making it permanent would
convert "mostly dark with occasional hits" into "guaranteed dark from here",
which is worse for the user than what it replaced. `Anchor.new_chunk()`
therefore clears `stuck` at every chunk boundary (a few seconds apart):
wasted COM calls stay bounded *within* a chunk, and a temporarily confused
cursor still gets to recover. `rewinds` stays cumulative for `SUMMARY` while
`chunk_rewinds` carries the budget. **Permanently abandoning a bad anchor is
P3's job** — it will have the paint rate to decide it properly, which this
does not.

**P0 — the evidence pipeline, and why it is listed as a fix.** The log kept
**one** generation, so every restart (and the SAC outage that filled a whole
log with `FETCH fail`) destroyed the reads before it. That is why two days of
reported problems left 16 minutes of evidence. Now `LOG_KEEP = 5`
generations, plus **one `SUMMARY` line per read** at `DROP`:

```
SUMMARY utt=42 end painted=7/10 (70%) located=9 missed=1 route=focus cand=0
        tries=1 anchor=try#1/0.02s sel=0 rewinds=3 stuck=1 dead=0 who=Notepad.exe…
```

Ranking a day of use is now `Select-String SUMMARY`, not a purpose-written
parser — which is the actual reason nobody had ranked it.

**P0b — candidates carry provenance and identity.** `candidate_patterns()` /
`window_candidates()` now yield `(tp, el, route, rid)` with `route` one of
`focus / ancestor / focus-sub / window / window-doc / window-sub`. P1 needs
the route; the pending P5 dedup needs `rid` (a read was measured offering
`cand[0..2]` all resolving to the same Firefox document, each paying a full
head ladder); the pending P3 demotion needs the list labelled.

**Verified 2026-07-25:**

- **Unit** (8 checks): rotation keeps 5 generations with `.1` = previous run;
  `SUMMARY` counts and idempotence; `can_select` true for `focus` only across
  all 6 routes; the ladder `last_good → orig → stuck`; **a degenerate
  `last_good` correctly falls through to `orig`** (the exact 2026-07-25 bug);
  both-targets-dead → stuck immediately; the cap firing at 6.
- **Live against Notepad's real UIA document** (anchored from an explicit
  hwnd via `window_candidates`, so no focus needed): **52/52 tokens painted,
  0 rewinds, not stuck**, rects sequential on one line. `_find('in')` picks
  the standalone word (context `'ed in th'`), not the `in` inside `raining`.
  `_degenerate` returns True on a real collapsed range and False on a healthy
  one. `can_select` False on a `window-doc` route.
  **Note the route:** this probe exercised the **window** path
  (`route=window-doc`, `can_select=False`). A *focused* Notepad or VS Code
  read takes `GetFocusedElement()` → `route=focus` → `can_select=True`, which
  is a different branch and is covered only by the outstanding user
  verification below. It should be inert on Notepad (rects come back
  non-empty, so the `elif` never fires) — but that is reasoning, not a
  measurement.
- Highlighter restarted on the new code: `START … keep=5`, log rotated
  correctly, `highlighter.err` empty, `SUMMARY` emitted on a real read.

**NOT yet verified, and it needs the user's hands** (a scripted test could
not take the foreground while the machine was in use — `SetForegroundWindow`
is blocked for a background process, and the ALT-tap workaround did not
help):

1. A **Firefox** read of a long article — the case P1 exists for. Expect
   `sel=0` and no `ANCHOR DEAD` in its `SUMMARY`.
2. A **`.md` file in the VS Code editor** — the one case `Select()`
   legitimately serves, and the one thing P1's gate could plausibly break.
   Expect `route=focus`, `sel>0`, and a high `painted=`. **If that read is
   dark, the gate is too tight and that is the first thing to look at.**

---

### DIAGNOSED & FIXED 2026-08-10: silent total audio failure — stale PortAudio/MME stream handle

Symptom reported by user: Ctrl+Alt+R "does nothing" — no sound, no visible
error. It was **not** a hotkey/server-not-running problem: `server.log`
showed the AHK hotkey was reaching the server fine (`POST /speak` 200 on
every press) and Kokoro was synthesizing normally. The actual failure was
100% reproducible on every single request at the time:

```
audio reset failed: Error starting stream: Unanticipated host error
[PaErrorCode -9999]: 'There is no driver installed on your system.' [MME error 6]
...
playback error: Stream is stopped [PaErrorCode -9983]
```

Root cause: `Player._reset_audio()` (`tts_server.py`) calls
`stream.abort()` then `stream.start()` on the **same long-lived
`sd.OutputStream` handle** on every `/speak`. After the server had been
running a while (exact trigger unconfirmed — candidates: sleep/wake, a
Windows audio-endpoint change, or just age; not worth chasing further since
the fix is defensive regardless), that handle's `start()` began failing
every time with MME error 6. Once `start()` fails the stream stays
inactive, so every subsequent `stream.write()` in `_play_loop` throws
`-9983` and no audio ever plays — silently; the exception was only ever
printed to `server.log`, never surfaced to the user or AHK.

Confirmed device 3 (`Headphones (Realtek(R) Audio)`, MME, `sd.default.device
== [1, 3]`) opened fine in a **fresh** Python process at the same time the
running server's handle was failing — the device/driver itself was never
broken, only the server's already-open handle.

**Fix deployed:** `_reset_audio()` now falls back to closing and
**recreating** the `OutputStream` object (not just retrying `start()` on the
same handle) when `abort()+start()` fails, so the server self-heals instead
of going permanently silent until a manual restart. Killing and restarting
the server (standard restart discipline, §7) also clears the immediate
symptom on its own — the code fix is for when this recurs unattended (e.g.
overnight) rather than something already proven to fire in production,
since a fresh restart didn't reproduce the original failure to retest
against.

**If "hotkey does nothing, no sound" recurs:** check `server.log` first for
`audio reset failed` / `playback error: Stream is stopped` before assuming
the hotkey or server process itself is the problem — both were fine here.

---

### DIAGNOSED & PARTLY FIXED 2026-08-11: the machine changed, and the audio pipeline has been running below break-even ever since

User report: "the tool is getting worse not better since I changed to this
laptop — reading .md docs it keeps jumping and scrolling from one section to
another, the highlighting is glitching, the rhythm/speed is getting worse,
and sometimes it stops for 1–1.5 seconds for no reason." Three symptoms, two
independent causes, both measured.

#### Cause 1 — synthesis is slower than playback. The stalls are arithmetic, not a bug.

| | ORIGINAL desktop | THIS laptop |
|---|---|---|
| CPU | i5-12400F, 6 P-cores | i7-11370H, **4 cores** |
| `torch.get_num_threads()` | 6 | **4** |
| torch build | CPU | **CPU** (`2.13.0+cpu`) on a box with an unused GTX 1650 |
| Synthesis throughput | **4.03x** RT | **1.44–1.77x** RT (`/config measured_rt`, live) |
| `PLAYBACK_SPEED` | 1.8 | 1.8 |
| Headroom (`rt ÷ playback`) | **2.24x** | **0.98x** |

The pipeline is a race: playback drains `PLAYBACK_SPEED` seconds of audio per
wallclock second, synthesis produces `rt`. **Sustaining a read requires
`rt > PLAYBACK_SPEED`.** At 1.77 vs 1.8 this machine produces less than it
consumes, so every read falls progressively behind until the buffer empties —
and no chunking strategy can fix a deficit, only postpone it. Evidence in
`server.log` at the time of the report: **24 `GAP` lines**, including 5655ms,
2545ms, 1882ms, 1060ms, 1027ms; `START first sound 2884ms`.

It also self-amplifies. Starvation drives `_target_chars()` to its
`MIN_CHUNK_CHARS` floor (`want 25w` repeatedly in the log), and small chunks
synthesize *worse* than large ones because the ~104ms fixed cost stops being
amortized — measured the same evening: **12ch → 1.3x RT, 187ch → 1.8x RT.**
So the response to falling behind made it fall behind faster.

**§4's "2.24x gap constraint" was never a law of the chunking design — it was
this ratio on the old machine** (4.03 ÷ 1.8 = 2.24). It was recorded as a
property of the algorithm and inherited as one. On this machine the
equivalent number is 0.98, and the code comment in `_take()` still cites 2.24.

**`Player.__init__` also hardcoded `self.rt = 4.0`** — the old desktop's
throughput as the opening assumption of every boot, ~2.3x optimistic here,
which is why the first read after each restart mis-planned worst.

Fixes deployed:

- **Stopgap, applied live:** `playback_speed` 1.8 → 1.4 (effective 2.07x →
  1.61x). No restart, no file edit — `/config` only.
- **`settings.json`** — the server now loads it at startup (`load_user_settings()`,
  called before the engine is built since the engine reads voice/model_speed at
  construction). `/config` was in-memory only, so **every restart silently
  reverted the user's tuning**; that is why hand-tuning never stuck.
- **`calibration.json`** — `density` and `rt` are persisted every 20 chunks and
  reloaded at boot, so a session starts calibrated instead of guessing. Absent
  or absurd values fall back **low** (2.0, clamped ≤8.0): over-estimating `rt`
  over-fills chunks and starves playback, under-estimating only costs a
  slightly choppier ramp. Wrong-direction asymmetry, chosen deliberately.
- **`tray.py`** — user-requested tray icon (right-click: Settings, Stop
  speaking, restarts, folder, Quit) with a settings panel over `/config`.
  It shows the machine's measured throughput and the resulting **sustainable
  speed ceiling**, and warns when the chosen speed crosses it. The point is
  not a preferences dialog: the correct reading speed is now a per-machine
  physical limit, so the UI has to show the limit, not just the knob.

#### RESOLVED same day — GPU, measured. §6's "untested" row is now tested.

`torch 2.13.0+cu126` installed into the venv (same version, so no API drift
for `kokoro`). The GPU was idle at 0/4096MiB. **Measured, not estimated:**

| Fact | ORIGINAL desktop (CPU) | This laptop, CPU | This laptop, **GTX 1650** |
|---|---|---|---|
| Throughput | 4.03x RT | 1.44–1.77x RT | **25.03x RT** |
| Synthesis cost fit | `104 + 247.8 × audio_s` | — | **`35 + 37.0 × audio_s`** |
| Headroom vs `PLAYBACK_SPEED` 1.8 | 2.24x | **0.98x** | **13.9x** |

- `sm_75` (the 1650's compute capability) **is** in this build's arch list
  (`sm_50…sm_90`) — worth checking on any future card, since PyTorch drops
  old architectures over time.
- **VRAM: 333MB allocated, 348MB reserved.** §6 estimated "~1–2GB held
  permanently" and declined partly on that basis. The estimate was ~4x too
  pessimistic — Kokoro is an 82M-parameter model. On a 4GB laptop card this
  is a non-issue, which is the opposite of the conclusion the estimate
  supported. Another entry for §4's "every unmeasured estimate was wrong".
- Model load ~29s cold (HF cache check) then fast; warmup synth 1408ms.

**Live verification, real reads through the full pipeline:**

- `PLAYBACK_SPEED` restored to **1.8** (effective 2.07x — the user's original).
- **0 GAP lines** (was 24, including a 5655ms stall).
- **START 385ms**, then 292–369ms on later reads (was **2884ms**).
- Per-chunk throughput 9.0 → 17.6 → 24.4 → 25.1 → 24.1x RT.
- Chunks now request `want 240w` — the `CHUNK_CHARS` **ceiling** — where
  before they sat pinned at the `MIN_CHUNK_CHARS` floor of 25. Fewer chunk
  boundaries is also fewer prosody cuts, so this should sound better, not
  merely smoother.

**§6's GPU row is superseded for this machine.** Its reasoning still holds
for the original desktop (2.24x headroom, an 8GB card shared with games and
local LLMs). Here the CPU was *below break-even* and the GPU is otherwise
idle — the "new information" §9 requires before reopening a settled call.
The 104ms→35ms fixed cost also shows the old "phonemization is CPU-bound and
GPU can't touch it" floor was itself an over-estimate.

#### Cause 2 — the `Select()` gate was wrong in both directions. This is the scrolling.

The 2026-07-25 P1 fix gated the `Select()` geometry fallback on
`route == HOW_FOCUS`. `SUMMARY` lines since show that test is not the one
anyone wanted:

- **Too loose.** `route=focus` only means "the focused element happened to
  expose a TextPattern", which is routine in **Firefox**. Real read, 08-11:
  `painted=5/14 route=focus sel=4 who=firefox.exe` — four `Select()` calls
  into a live page, each moving the app's **real selection and scrolling it**.
  That is the user's "jumping from one section to another", and it is the
  exact harm the `can_select` docstring already predicted, waved through by
  the test written to prevent it. Cursor runaway (`rewinds=3`, and up to 11 on
  other reads) means some of those scrolls land on the *wrong* section.
- **Too tight.** The VS Code **editor** is frequently reached via `ancestor`,
  not `focus`. Those reads (08-10) logged `painted=0/13`, `0/12`, `0/6`, `0/4`
  with tokens **located but never painted** — the gate blocked the one case
  `Select()` exists for. §8's 2026-07-25 entry called this outstanding
  verification item exactly right: *"If that read is dark, the gate is too
  tight and that is the first thing to look at."*

Now gated on the **owning application** (`SELECT_APPS`, VS Code family) and
never from a window-level route. Naming the app is not per-app tuning drift:
`Select()` *is* an app-specific workaround, so the honest gate names the app
it was written for. Two supporting details:

- `Anchor.app` is resolved via `_app_of()`, a **separate one-property call**,
  not `_ident()` — `_ident()` is DEBUG-only, so gating behaviour on it would
  have made the highlighter behave differently with logging off.
- **One probe per anchor.** If a `Select()` yields no geometry, `select_dead`
  disables it for that read. Worst case is now a single scroll instead of one
  per token, and it is self-calibrating rather than a guess about the surface.

Verified: 12/12 truth-table cases (VS Code via focus/ancestor/focus-sub →
allowed; Firefox via any route, window routes, Notepad, unresolved app,
post-probe → refused).

**CONFIRMED BY THE USER, 2026-08-11: "the jumping stopped."** That closes the
loop the 2026-07-25 entry left open, and it settles the causation caveat
recorded there — the P1 note said the `sel=1` correlation "is not proof of
causation" and that gating would itself be the experiment. It was: gate on the
app, and the symptom goes away. So the mechanism was real, and the 2026-07-25
gate was simply keyed on the wrong property (route, which is a fact about
where a TextPattern was *found*, not about which program owns it).

#### Cause 3 — replugging headphones sent audio nowhere (fixed same day)

User: "when I unplugged my headphones and plugged them again it won't put the
output through them." Same root as the 2026-08-10 stale-handle entry, one
level deeper. The server opens **one long-lived `sd.OutputStream` at startup**
and keeps it for the process lifetime, and **PortAudio enumerates devices
exactly once, at initialization**. So after a replug:

- the stream is still bound to a device *index*, and indices shift whenever a
  device appears or disappears — index 3 need not still be the headphones;
- re-opening the stream does not help on its own, because the device list it
  resolves against is the stale one cached at startup;
- if the handle does not actually error, nothing triggers the existing
  recovery path at all, so it fails **silently** — which is what the user saw.

Fixed in three parts:

- **`output_device` setting**, stored as **`"<hostapi>|<name>"`, never an
  index** (`resolve_device()`), precisely because indices are unstable across
  a replug. Falls back to the system default if the saved device is gone
  rather than refusing to speak. `None` = follow the Windows default.
  The same physical output appears once per host API (MME / DirectSound /
  WASAPI / WDM-KS — 15 entries for 3 real outputs on this laptop), so the
  host API is part of the identity, and the tray labels it.
- **`_reset_audio()` now escalates**: `abort()+start()` → fresh stream →
  **full `sd._terminate()` / `sd._initialize()`**. The last rung is the only
  thing that re-reads the device list, and it runs before every utterance's
  recovery path.
- **`GET/POST /devices`** lists outputs; POST (or `?refresh=1`) re-initializes
  PortAudio first, which is the only way a device plugged in *after* the
  server started becomes visible. Surfaced as the panel's **Rescan** button
  and a **Reconnect audio device** item in the tray menu, so recovery does not
  require opening settings.

**Verified live:** switched default → `MME|Speakers`, back to default, then a
POST rescan (full PortAudio re-init), then a real read — correct
`audio out:` line at each step, 0 errors, playback intact.

**Also fixed while here (real fragility, found by the panel test):** the tray
marshalled worker results onto the UI with `root.after()` *from the worker
thread*. That calls into Tcl from the calling thread and only works while the
mainloop happens to be spinning — it raised `RuntimeError: main thread is not
in main loop` the moment it was exercised outside one. Replaced with a
`queue.Queue` drained by a main-thread poller (`App.ui()` / `_pump_ui`). Every
HTTP call in the tray runs on a worker, so this was on every result path.

#### Also observed, not yet fixed

- **15 reads on 08-10 logged `anchor=NEVER route=None cand=-1 who=?`** — zero
  candidates offered at all (F8). Distinct from anchoring to the wrong
  document; undiagnosed.
- **Startup fetch storm:** 131 `FETCH fail` in 36.8s while the highlighter
  waited for a server that was still booting (F9). Harmless, noisy, cheap to
  fix with a backoff.

---

### DIAGNOSED & FIXED 2026-08-12: `.md` highlighting was landing on the wrong words — UIA `FindText` lies on Chromium providers

User report: "there is an issue with the highlighting within .md files."
**The whole locating mechanism was broken on the apps `.md` is read in, and
the log had been reporting it as partial success for weeks.**

#### Where `.md` is actually read (this had changed and nothing recorded it)

`SUMMARY` lines say **Obsidian** (`who=Obsidian.exe [cm-content
cm-lineWrapping]`, i.e. CodeMirror 6) plus VS Code. Both are
**Electron/Chromium**. Firefox — the surface every earlier round was tuned
against — is Gecko, and it is the one that still works. §8's earlier entries
assume the `.md` case is "VS Code editor"; Obsidian is now the common one.

#### The measurement

`FindText` is asked for a word taken from the provider's **own `GetText`**,
and the returned range is read back to see whether it contains that word:

| Surface | range holds the searched word |
|---|---|
| Obsidian `cm-content` (what `.md` reads anchor to) | **1 / 20** |
| Obsidian window document | **0 / 20** |
| VS Code window / preview documents | **0–1 / 20** |
| Firefox page documents (4 of them) | **20 / 20 each** |

Not the wrong *occurrence* of the word — a range that does not contain the
word **at all**. It comes back the right LENGTH at the wrong OFFSET, and the
error grows with depth into the document (measured deltas +64, +69, +88, +96
characters at increasing offsets in one Obsidian doc; VS Code ±350–700).

Consequences, both of them user-visible:

- The marker painted a **real rectangle on an arbitrary word** — the
  "glitching / jumping" report.
- The cursor advanced to a position unrelated to the text being read, so
  everything after it missed. This is the true source of the `rem=` cursor
  runaway chased since 2026-07-21 as "Bug A", of the 245 futile rewinds
  behind P2, and of `found=0` on tokens plainly sitting two characters ahead
  of the cursor (`tok='give' rem=', give it the exact same start'`).

**`painted=` was never a correctness measure and this is the case that
proves it.** Obsidian reads logging `painted=57%`, `62%`, `95%` were painting
wrong words; `plan.md` §1 flagged exactly this caveat ("painted is a ceiling
on success, not a measure of it") and it was never load-bearing until now.
**Do not rank highlighter health by `painted=` again.**

#### The fix (deployed)

1. **`_holds(r, token)` — every hit is read back before it is trusted.** One
   extra `GetText` per hit; a range that does not contain the token is a
   miss, never a paint and never a cursor advance. This alone stops
   wrong-word highlighting everywhere, including surfaces nobody has probed.
2. **`_range_at()` + `_search_word()` — an offset-based alternative.** The
   token is found in the anchor's own text in Python (exact word boundaries,
   markdown-tolerant), and the range is built by character movement.
   Measured: character offsets agree with `GetText` on Chromium **20/20**,
   and disagree on Firefox — the mirror image of `FindText`. **Neither
   primitive is portable, so neither is hardcoded.**
3. **`_pick_mode()` — the surface is asked, not named.** Eight words sampled
   across the anchor's text, both primitives tried, majority wins (ties keep
   `findtext`, the status quo).
   **Sampling at depth is load-bearing:** the displacement is ~0 at the start
   of a document, so deciding on the *first* token picks `FindText` on
   exactly the surfaces it fails on (observed: Obsidian locked to findtext
   and located 17/80; sampled at depth it picks offset and locates 77/80).
   Eight rather than four or five because **these documents mutate while
   they are probed** — a CodeMirror/Monaco viewport re-renders under the
   walk, and one surface measured 0/5 vs 1/5 and then 0/30 vs 8/30 moments
   later. For the same reason the decision is not final: the first rewind on
   an anchor with fewer than `MODE_PROOF = 3` painted tokens re-measures
   once (`MODE switch …`). Three, not "has it ever painted" — one lucky rect
   is not evidence, and it was measured suppressing the retry on a read that
   located 1 token of 80.
3b. **The anchor head is verified too.** Anchoring used a bare `FindText`,
   so on Chromium the anchor itself could be established at the wrong place
   and every token then measured from a wrong base — observed live on a
   head-anchored Obsidian read where both primitives then scored 1/5. The
   head now falls back to `_head_range()`, the same offset technique, and
   the log records which was used (`ANCHOR ok via=offset[…]`).
4. **`LOOKAHEAD = 400` bounds the search in offset mode.** `FindText` scans
   to the end of the range, which is *how* one bad hit lands in another
   section permanently. Tokens arrive in reading order over the text the
   anchor spans, so the honest gap is a few characters — wide enough here to
   cross a stripped heading/list marker/table row, too narrow for a far-away
   homograph. Cursor runaway is now prevented rather than recovered from.
5. **Verified drift correction.** Python offsets and UIA character units
   drift slightly around zero-width chars and embedded objects, which
   markdown editors are full of (measured over a whole Obsidian document:
   303 words exact, 27 off by **+2**, nothing else within ±2). The last
   working drift is tried first, then a tight window — and every candidate
   still has to pass `_holds`, so a correction can add hits but never a
   wrong one. Kept tight deliberately: widen it and it starts finding the
   same word somewhere else.
6. Offset mode gets its own rewind ladder (`pos_good` → anchor start →
   stuck, integers instead of ranges, dropping the text snapshot on the way
   because a run of misses in a virtualized editor usually means the exposed
   text moved), and `resync()` re-derives the integer cursor after a
   `Select()` moves VS Code's accessibility page.

New log vocabulary: **`MODE <mode> (findtext k/5, offset k/5 …)`** once per
anchor, `m=` on every token line, and `mode=` in `SUMMARY`.

#### Measured after the fix — same live documents, same walk

| Surface | before | after |
|---|---|---|
| Obsidian `cm-content`, viewport-resident selection | wrong-word paints | **157/162 correct, 157 painted, 0 wrong, 0 rewinds** |
| Obsidian `cm-content`, 80-token walk | 17/80 located | **77/80 located, 0 wrong** |
| VS Code window document | 1/80 located | **75/80 located, 75 painted, 0 wrong** |
| Firefox (regression check) | 80/80 | **80/80 correct, 0 wrong, `mode=findtext`** |

Firefox picks `findtext` and is untouched — that was the thing most at risk.
Also unit-tested: `_search_word` boundaries/markdown tolerance/bounded scan
(13 cases), and the offset rewind ladder + the one-shot re-probe including
the cap and `new_chunk()` forgiveness (25 cases).

**The VS Code *window-level* document stays dark (1/80, both primitives ~0
on it) and that is the right outcome, not an unfixed bug.** §6 and the
2026-07-21 entry already establish that anchor as structurally wrong —
it interleaves tab labels, the status bar and terminal chrome with content,
so token order is not reading order. What changed is that it now *misses*
instead of painting confident, wrong rectangles.

#### Two honest caveats

- **Not yet verified through a real hotkey read.** Anchoring goes through
  `GetFocusedElement()` and a background process cannot take the foreground
  (same obstacle as the 2026-07-25 entry), so every measurement above drives
  `Anchor` directly against the live document instead of through `/speak`.
  **The user's check: read a `.md` passage in Obsidian and one in the VS
  Code editor, then `Select-String SUMMARY` — expect `mode=offset` and
  `WRONG`-free tracking.** If a `.md` read logs `mode=findtext`, `_pick_mode`
  sampled a document too small or too uniform to tell the two apart.
- **`mode=` legitimately varies between reads on the same app, and that is
  the design, not instability.** The probe measures *the range this anchor
  actually holds*, and the displacement grows with range length: a normal
  selection-shaped anchor in Obsidian is short enough that `FindText` is
  still exact there (observed live — `MODE findtext (findtext 5/5, offset
  4/5)`, read finished `painted=19/19`), while a whole-document or
  head-to-end anchor in the same app is not (`findtext 0/30, offset 8/30`).
  Repeated harness runs over a document the user was **actively editing**
  swung between `mode=offset located=78/80` and `mode=findtext located=38/80`
  — the document mutates under the probe. What did **not** vary, across
  every run on every app: **`WRONG=0`**. That is the guarantee `_holds`
  buys, and it is the one to check first if this is ever revisited.
- **The paint rate is bounded by the viewport, not by this code.** A
  virtualized editor reports rectangles only for rendered lines — mapped on
  the live Obsidian document: 52% of words had geometry, in one contiguous
  span of 1726 characters (the viewport) plus small islands. Text scrolled
  out of view has no rectangle to paint, which is correct behaviour, not a
  miss. Judge reads by whether the marker is on the **right** word, and by
  `WRONG`/`rewinds`, not by `painted=`.

---

### DEPLOYED 2026-08-18: Linux (Fedora) install stood up — RELEASE_PLAN §1 spike passes, GPU already working, hotkeys wired

Same laptop (i7-11370H + GTX 1650), now dual-booted into **Fedora 44
Workstation, GNOME on Wayland** (`XDG_SESSION_TYPE=wayland`,
`XDG_CURRENT_DESKTOP=GNOME` — confirmed, this is `docs/RELEASE_PLAN.md`
open question 1, answered). This is the ground-truth session for
`RELEASE_PLAN.md` §4 (Phase 4). Record of what was actually done and
measured, not assumed.

#### RELEASE_PLAN §1 spike: PASS — the cheap option works

Ran the exact test §1 prescribed: a bare `tkinter` window with
`overrideredirect(True)` + `-topmost` + `-alpha`, the same technique
`overlay.py` already uses. It rendered on top of other windows and did
**not** steal keyboard focus — confirmed visually by the user watching
their own screen (I have no screenshot capability here; GNOME's
`org.gnome.Shell.Screenshot` D-Bus call refuses non-interactive callers
with `AccessDenied`, so this had to be eyeballed, not captured).

**This resolves §1 in favor of option 1 (cheapest): no GNOME Shell
extension, no KDE session, no `wlr-layer-shell` needed.** The caption
strip can ship on Fedora/GNOME/Wayland using `overlay.py` close to
unchanged. Phase 3/4 caption-strip work can proceed on that basis.

#### GPU: already solved, just needed measuring (§4.2)

The NVIDIA proprietary driver was **already installed** on this Fedora
image (`nvidia-smi` → driver 610.57.04, GTX 1650 visible, RPM Fusion
`akmod-nvidia` presumably done at OS-install time, not by this session).
`requirements-cuda.txt` installs unmodified on Linux — PyTorch's `cu126`
wheel index serves Linux wheels from the same URL, `torch==2.13.0+cu126`
resolved and installed cleanly, `torch.cuda.is_available()` → `True`.

**Measured, not carried over from Windows** (RELEASE_PLAN explicitly
warns not to):

| | Windows, this laptop, GTX 1650 (2026-08-11) | Fedora, this laptop, GTX 1650 (2026-08-18) |
|---|---|---|
| Throughput | 25.03x RT | **13.29x RT** |
| Model warmup | not recorded | 3098ms |

Lower than Windows, but headroom vs `playback_speed` 1.8 is still **~7.4x**
— nowhere near break-even risk. Driver/OS stack legitimately changes the
number; do not assume Linux inherits the Windows figure on other hardware.
Not yet root-caused (different cuDNN build, different kernel driver
version, first-run vs warm state — unmeasured, low priority since it's
still far above the floor).

#### Python / install: same constraint as Windows, different fix

System Python is 3.14 (too new — same `kokoro` `<3.13` ceiling as the
Windows venv note). Fedora ships 3.12 in repos but not installed by
default: `sudo dnf install python3.12 python3.12-devel python3-tkinter
python3.12-tkinter`, then `python3.12 -m venv env` (POSIX layout —
`env/bin/python`, not `env/Scripts/python.exe`). `requirements-base.txt`'s
`comtypes ; sys_platform == "win32"` marker correctly no-ops on Linux, no
edits needed there. `portaudio` and `espeak-ng` were already present as
Fedora system packages — no DLL-bundling step like Windows'
`espeakng-loader` dance was needed, `misaki[en]` just used the system
`espeak-ng`. `tts_server.py` needed **zero code changes** to run on Linux
— the location-independence work in Phase 1 (`v0.1.0-beta` hygiene) paid
off exactly as intended.

**Correction 2026-10-17: misaki never used the system `espeak-ng`.** On
import, `misaki/espeak.py:8-10` (misaki 0.9.4) points phonemizer at
`espeakng_loader.get_library_path()` and `get_data_path()`, and both return
the copy inside the wheel on every OS. So this Fedora install ran the
bundled library, like Windows and Omarchy. That copy links only
`libstdc++`, `libm`, `libgcc_s` and `libc` (`ldd`, on Omarchy), and the
Omarchy desktop has no system eSpeak package installed. The `espeak-ng` in
the README's Fedora `dnf` line is therefore unused. It stays until a
Fedora clean install confirms it can go.

`sudo` has no TTY in this environment (agent-run shell); `pkexec <cmd>`
worked instead, popping a graphical polkit prompt — use that for any
future package install here rather than assuming `sudo` works.

#### Hotkeys (§4.3): `read_aloud.sh` (already committed) wired to GNOME custom shortcuts

`read_aloud.sh` (added same day, prior commit) needed no changes. Bound
via `gsettings` — GNOME's custom-keybinding path is a `dconf` list, not a
config file, so this is scriptable, not GUI-only:

```
gsettings set org.gnome.settings-daemon.plugins.media-keys custom-keybindings \
  "[...existing..., '.../custom3/', '.../custom4/', '.../custom5/']"
# then per index: name / command / binding on
# org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:<path>
```

Bound: **Ctrl+Alt+R** → `read_aloud.sh selection`, **Ctrl+Alt+T** →
`read_aloud.sh clipboard`, **Ctrl+Alt+S** → `read_aloud.sh stop` — same
chords as Windows, for muscle memory. Confirmed working end to end
(`wl-paste --primary` → `/speak`).

#### Mouse macro (§4.3, "Linux is arguably better here" — partly true, partly harder)

Hardware: **Logitech G Pro Wireless**, via a Lightspeed receiver
(`046d:c539`). **Solaar cannot remap this mouse's buttons** — see the new
§6 row. Used **`input-remapper`** instead (`dnf install input-remapper`,
`pkexec systemctl enable --now input-remapper` — it's a system service,
not per-user), which works at the evdev/uinput level and is Wayland-safe
(grabs the physical device, re-emits a virtual one, unmapped events
including relative motion pass through untouched).

The user wanted the same trick the Windows G HUB macro used (§8,
2026-07-xx: "click-down → on release, click-up + Ctrl+Alt+R") — one
button does double duty as the left mouse button (for drag-select) *and*
the read trigger (on release), rather than needing left-click *and* a
separate macro button. `input-remapper`'s macro language supports this
directly via `hold()`, which holds a simulated key/button down for
exactly as long as the physical trigger is held
(`injection/macros/tasks/hold.py`):

```
hold(BTN_LEFT).wait(60).modify(KEY_LEFTCTRL, modify(KEY_LEFTALT, key(KEY_R)))
```

Bound to the mouse's side button. Real left-click is untouched (separate
physical button, passed through unmapped).

**Bug found and fixed the same session:** interrupting a playing read by
selecting new text sometimes re-spoke the **old** (still-playing) text.
Confirmed **not** a server bug — `/speak` (`tts_server.py:773-779`) takes
exactly the POSTed text and `player.speak()` bumps `self.gen` fresh every
call (`tts_server.py:598-614`), nothing is cached server-side. Root cause
was a client-side race: the macro originally chained straight from the
`BTN_LEFT` release into the `Ctrl+Alt+R` send with no gap, and
occasionally fired before the target app's toolkit finished claiming
PRIMARY-selection ownership from the just-completed drag — so
`wl-paste --primary` in `read_aloud.sh` read the *previous* selection.
**Fixed by adding `wait(60)` between the release and the hotkey** (in the
macro above). General lesson for this platform: **PRIMARY-selection
ownership transfer is not synchronous with the mouse-up event** — any
future same-button select-and-trigger design needs a settle gap.

#### Free side effect: tray dependency already satisfied

`dnf install solaar` pulled in `gnome-shell-extension-appindicator` as a
dependency — this is exactly the package RELEASE_PLAN §4.4 flagged as
required friction for the Linux tray (GNOME dropped the legacy
`StatusNotifier`/tray API; `pystray` needs the AppIndicator extension to
show anything). It's installed but unverified — `tray.py` itself hasn't
been touched yet (still hardcodes `env/Scripts/python.exe` and
`Get-CimInstance`, RELEASE_PLAN §4.5).

#### Caption strip built (RELEASE_PLAN Phase 3 core) — and two bugs found by watching `/now`, not the screen

Built on Linux first (user's call, reversing the plan's Windows-first
order): Linux is the simpler case because there is no in-place
highlighter to arbitrate against, so the strip is always on.

`/now` gained `sentence`, `prev`, `next` (§3.1) and `ends_sentence`
(§3.2); `overlay.py` renders dimmed / highlighted / upcoming with three
selectable themes (`caption_style` in settings.json — `underline`,
`terminal`, `rail`, from a design pass where all three were kept rather
than one chosen for the user).

**Bug 1 — the strip painted the same text twice**, reported by the user
as "text repeated when it goes from one sentence to another". Cause was
a granularity mismatch introduced in the first cut: `/now` returned the
previous/next **chunk** while the strip highlighted an accumulated
**sentence**, so whenever a sentence spanned several chunks the earlier
chunk appeared both dimmed and inside the highlight. Fixed by making the
context sentence-aligned server-side and deleting the strip's own
chunk-merging state machine — the merge was being done twice, in two
different units.

**Bug 2 — found while verifying bug 1, and the more serious of the
two.** With the context now grouped by each chunk's `ends_sentence`
flag, a 3-sentence read highlighted **all 340 characters as one
"sentence"**. `ends_sentence` only reports whether a chunk's LAST
character is terminal punctuation (`_synth_loop`), but chunks are packed
to a character budget and routinely swallow sentence ends mid-chunk. On
this GPU chunks are large (200+ chars, ~13s of audio), so no boundary is
detected until the utterance ends. **Chunk boundaries cannot express
sentences on a fast machine, and the faster the machine the worse it
gets** — the feature would have looked fine on the old CPU-bound desktop
and broken here. Fixed by splitting the reconstructed text on terminal
punctuation instead (`_SENTENCE_END`), independent of chunking.

Fixing that exposed the last piece: with several sentences inside one
chunk, chunk-level position put the highlight on the chunk's LAST
sentence immediately and left it there for the whole ~13s. `/now`
already had per-word timings, so `_word_char_end()` converts the
sounding word index into a character offset and that picks the current
sentence. The whole sentence highlights (not a word-by-word reveal —
that reflowed the text on every word and fought reading ahead).

Verified by polling `/now` across real reads and asserting no overlap
between the dimmed and highlighted regions, plus a walk of the voice
through a single multi-sentence chunk (3 stable states, one per
sentence). **`painted=`-style "it looked right" was deliberately not
used as the check** — same reasoning as the 2026-08-12 entry.

#### Two follow-ups from using it: a moving anchor, and the wrong monitor

**The highlighted sentence moved on every advance.** User: "it is hard
to focus ... each sentence changes position going from the previous to
the next." The three regions were flowed as ONE paragraph, so the
highlight began wherever the previous sentence happened to end, landing
somewhere different each time. Fixed by painting three fixed ROWS with
the context rows **clamped to exactly one display line** (`_clip_line`,
trimming with an ellipsis — previous keeps its tail, upcoming keeps its
head). The clamp is the load-bearing part: a two-line neighbour would
push the sentence to a different height and undo the whole thing. Rows
stay present when empty for the same reason.

**A second layout, since this is taste, not correctness**
(`caption_layout`: `rows` | `teleprompter`). Teleprompter pins the
current sentence to a fixed ROW (`TELE_ANCHOR`) with history scrolling
up through it — text is pre-wrapped in `_wrap()` so the lines can be
counted, and the widget is set `wrap="none"` so it cannot re-wrap on
top of that. Verified by asserting the `now` tag starts on the same row
across every state of a read.

**The strip opened on the seam between two monitors.** `winfo_screenwidth()`
returns the union of every monitor — measured **3840x1080** here — so
centring on it put the strip at x=1470, straddling both screens.
`_primary_monitor()` probes **xrandr** (absent on this Fedora install)
then **Mutter's `org.gnome.Mutter.DisplayConfig`** over `gdbus`, falling
back to the union. Note the logical-monitor record carries no size: the
primary's connector must be resolved to its `is-current` mode. Measured
primary = `1920x1080+0+0`, so the strip now opens at x=510. The union
fallback stays correct on a single-monitor desktop and on Windows, where
Tk reports the primary monitor anyway.

#### Tray ported (RELEASE_PLAN §4.4/§4.5) — and there is deliberately NO tray icon on Linux

`tray.py` could not even be **imported** on Linux: it built ctypes
structures against `ctypes.wintypes` at module scope. The Win32 icon
(`Shell_NotifyIcon`, the hidden message window, `make_icon`) is now
`tray_win32.py`, imported only when `sys.platform == "win32"`. It talks
to nothing but the `app` object it is handed — the menu used to call
`api()`/`restart_server()`/`os.startfile()` directly, and those became
`app.stop_speaking()`, `app.restart_server_async()`, `app.open_folder()`
and friends. **The Windows path is unchanged in behaviour but is
UNTESTED on Windows from here** — the extraction was mechanical (the
block was copied verbatim, not retyped) but someone should click the
tray menu once on Windows before shipping.

**Why Linux gets no icon — this is a dead end, not a to-do.** GNOME
removed the notification area. An indicator needs the third-party
AppIndicator shell extension (present on this Fedora but **not
enabled**) *and* PyGObject. Fedora builds `gi` only for the system
Python — measured, `/usr/lib64/python3.14/site-packages/gi/_gi.cpython-**314**-...so`
— while this venv must be **3.12** (kokoro requires `<3.13`), so the
venv can never import the system `gi`. Getting an icon means compiling
PyGObject from source into the venv and depending on an extension the
user must keep enabled. Declined with the user 2026-08-18 in favour of
RELEASE_PLAN §4.4's own planned fallback:

- `linux/install-desktop.sh` writes a per-user `.desktop` entry, so the
  panel is in the app grid as **"Kokoro Settings"** (paths baked in at
  install time from the script's location — re-run it after moving the
  folder).
- `tray.py --settings` opens the panel directly from a terminal.
- `App.start()` opens the panel by itself when there is no icon, since
  otherwise a launch would put nothing on screen at all.

Also platform-split: `PY` (`env/Scripts/python.exe` vs `env/bin/python`),
`spawn_hidden` (`CREATE_NO_WINDOW|DETACHED_PROCESS` vs
`start_new_session=True`), `kill_script`, and `open_folder`
(`os.startfile` vs `xdg-open`).

**`pgrep -f` needs a guard that `Get-CimInstance` did not.** `-f`
matches the whole command line, which also matches any SHELL whose
command line happens to quote the script name — including the harness
shell running the command. That killed this session's own shell twice
before `_pids_posix` started checking `/proc/<pid>/comm` for a real
`python` executable. The Windows version filters on `Name='python.exe'`
and never had the problem.

**Caption settings are now in the panel** (`caption_style`,
`caption_layout`). They had to be added to `DEFAULTS` or
`load_settings`/`save_settings` would silently drop them — the trap
RELEASE_PLAN §3.4 already warned about. They are the only settings the
**server never sees**: `push()` filters them out of `/config`, because
`overlay.py` reads them off disk at startup. Save therefore restarts the
strip when either changed, and nothing else applies them.

#### The "teleprompter" layout was not one — and multi-monitor placement is now a setting

**User: "the teleprompter is the same as the other option (or am I
imagining it)". They were not imagining it.** The first version showed
one sentence of context on each side and re-rendered per sentence, which
is very nearly what the rows layout does. A teleprompter's defining
behaviour is that **the text moves**. The layout now wraps the WHOLE
passage once and picks the window onto it so the current sentence starts
on row `TELE_ANCHOR`; as the read advances that window slides down, so
the text scrolls up line by line past a stationary reading line.

That needed more than one sentence from the server, so
`_sentence_context()` now also returns `full` (every chunk joined) and
`span` (the sentence's offsets inside it), and `/now` passes them
through. Rows still uses `prev`/`sentence`/`next`; only the teleprompter
reads `full`/`span`.

Highlighting is by **character range, not by line**: wrapped lines do not
align with sentences, so tagging whole lines swept up the start of the
next sentence when it shared a line. Verified by asserting the tagged
text equals the sentence exactly across a five-sentence passage.

**Multi-monitor placement is now user-controllable** (`caption_monitor`,
`caption_position`), both in the panel. `_primary_monitor()` became
`list_monitors()` returning every monitor, which the tray reads directly
so the dropdown can never offer something the strip does not understand.

**One parser bug worth remembering: `gdbus` prints a GVariant type tag
only on the FIRST tuple of an array.** The logical-monitor list came back
as `(0, 0, 1.0, uint32 0, true, ...)` then `(1920, 0, 1.0, 0, true, ...)`
— no `uint32` on the second — so a regex requiring the tag found exactly
one monitor on a two-monitor desktop and silently looked correct. The
prefix has to be optional. Measured after the fix: `eDP-1 1920x1080+0+0`
and `DP-1 1920x1080+1920+0`.

#### Smooth scrolling — the teleprompter now animates between reading positions

Requested after the layout landed. The strip re-sliced its content on
every advance, so motion could only ever be a one-line snap. Now the
whole passage is inserted into the widget ONCE (cached on `full`,
padded above/below so the first and last lines can still reach the
anchor row) and the WIDGET is scrolled, which is what makes the motion
animatable at all.

- **Tk text widgets do pixel scrolling**: `yview_scroll(n, "pixels")`,
  verified on Tk 8.6.17 here (7px vs 19px gave a 12px shift). Absolute
  positioning is `yview_moveto(0)` then one pixel scroll, which avoids
  the drift of accumulating deltas.
- Line height is **measured** from `dlineinfo` of two consecutive lines
  (24px here), not derived from font metrics — tag spacing and widget
  padding both feed into it.
- Ease-out cubic over `SCROLL_MS` (280ms) at the 16ms tick, so the text
  decelerates into place; the show/hide fade got a smoothstep at the
  same time. Verified by sampling `_scroll_pos` mid-flight: 0.17, 0.31,
  0.44, 0.55, 0.65, 0.73, 0.80, 0.85, 0.90.
- **`caption_smooth` (on/off) exists because motion is not universally
  welcome** — vestibular sensitivity, and taste. Off restores the
  instant jump; the code path is the same, it just places the target
  directly.

Tagging moved to the whole passage rather than the visible window (tags
are cheap and only re-applied when the sentence changes, not per poll).

**Then: "the next sentence shifts slightly to the left".** Correct, and
the cause is worth remembering. The `underline` theme's `now` tag
applies a **bold** font, but the teleprompter pre-wraps the passage with
the REGULAR font and then scrolls those fixed lines. Measured: the same
sentence is **714px regular, 728px bold**. So as a sentence stopped
being current it lost bold, got 14px narrower, and dragged whatever
followed it on that same wrapped line leftwards.

**Rule for this layout: the highlight may only use metric-neutral
attributes.** Foreground, background and underline are safe; font weight,
family and size are not. `now_font` is therefore the base font in
teleprompter mode and stays bold in rows (where the sentence owns its
own line, so nothing shares it). The terminal theme's inserted `▌` caret
was dropped there for the same reason — it shifted the line it sat on,
and a caret is redundant when the reading row is already fixed.

Verified by tracking one character's x pixel through `text.bbox()` across
five sentence advances: **677px every time.**

#### Continuous scrolling — the teleprompter now creeps, and is the default

Even easing between line positions still meant the text held still and
then moved; a real prompter never stops. The scroll is now driven by the
READING POSITION rather than by sentence changes:

- `/now` gained **`cursor`** — the voice's character offset in `full`,
  interpolated *between* word timings (`_reading_offset`), so it advances
  smoothly instead of a word at a time. Measured over a real read:
  ~30 chars/s, **0 stalled samples** across 100 polls.
- The strip converts that to a FRACTIONAL wrapped-line position
  (`_line_pos`), so crossing a line creeps the view by that same
  fraction. `_tick_scroll` runs at ~60fps and eases toward the last
  polled target, which is what covers the 80ms gaps between polls — the
  poll rate is not the frame rate.
- A gap over 6 lines is treated as a new utterance or a seek and placed
  directly, so a fresh read does not scroll backwards through the old one.

`caption_smooth` (on/off) was replaced by **`caption_scroll`:
`continuous` | `line` | `off`** — one setting instead of two interacting
ones. `off` still exists because scrolling motion is a real vestibular
trigger, not just a preference.

**Defaults changed at the user's request: `caption_layout` is now
`teleprompter` and `caption_scroll` is `continuous`.** `rows` remains
for anyone who wants a static strip.

#### "It works but it is really rigid" — chase replaced by a velocity model

Two causes, both real:

1. The ticker eased toward the LAST POLLED target, which goes stale for
   80ms. Exponential easing into a static point decelerates to a near
   stop, so the motion stalled and restarted ~12x a second.
2. The underlying reading rate is genuinely uneven — word durations vary,
   and the cursor moved **5.8-15.7 chars per sample** over one measured
   read. Chasing it directly reproduces that jitter.

Now the strip estimates the reading **pace** (`_set_reading_point`,
EMA at `VEL_SMOOTH=0.88`), EXTRAPOLATES the reading point at that pace on
every frame, and follows the extrapolation. Frames between polls keep
advancing instead of waiting, and the heavy smoothing absorbs the word-
level unevenness. Simulated against the measured rate profile:
per-frame jerk (stdev/mean) **0.31 -> 0.19**.

**The remaining floor is pixel quantization, and it is a floor.** At
reading pace the view moves ~7.6 px/s, while `yview_scroll` takes whole
pixels — so the screen genuinely steps 1px about 8 times a second, and Tk
cannot render text at fractional offsets. What the fix actually buys is
that those steps are now EVENLY spaced: measured gap between 1px steps
**121ms +/-20ms -> 125ms +/-11ms** (evenness 0.17 -> 0.09). Even cadence
reads as creep; uneven cadence reads as rigid. Do not expect to remove
the stepping itself without a different toolkit.

### DIAGNOSED & FIXED 2026-08-19: nothing came back after a reboot — two independent autostart gaps, neither of them a bug in the app

Symptom as reported: after rebooting, read-aloud "didn't work", and the
mouse-button binding didn't either. Both were **missing autostart**, not
breakage — every component was fine once started by hand. They are listed
separately because they had nothing to do with each other and were fixed
in different places.

**Gap 1 — the server never started.** `start_tts.vbs` is Windows-only and
`linux/install-desktop.sh` only ever installed the app-grid *settings*
launcher, so on Linux nothing brought up `tts_server.py` at login. This was
already recorded as open in this section ("`systemd --user` units … not
done"). Confirmed by `ps` (only `tray.py --settings` and `overlay.py` were
alive) and `curl /config` refusing. The GNOME custom shortcuts survived the
reboot intact — `Ctrl+Alt+R/T/S` were still bound to `read_aloud.sh`, which
is why the failure looked like a dead hotkey rather than a dead server.

Fixed by building the units §4.5 called for: `linux/kokoro-server.service.in`,
`linux/kokoro-overlay.service.in` and `linux/install-systemd.sh` (same
`@ROOT@`-substitution pattern as the `.desktop` installer, so nothing
hardcodes a path). `StandardOutput=truncate:` keeps the Windows contract that
`server.log` is truncated at each start and is the first thing to read on a
failure. **The server unit is enabled; the overlay unit is installed but
deliberately NOT enabled** — the caption strip stays opt-in on both
platforms, per §9. Verified: `systemctl --user is-enabled` → `enabled`, and a
`POST /speak` after the unit came up logged `START first sound 142ms`.

**Gap 2 — the mouse button.** `input-remapper` was running and the G Pro
preset existed and was correct (`BTN_SIDE` → `hold(BTN_LEFT).wait(10).modify(CTRL, modify(ALT, R))`), but `~/.config/input-remapper-2/config.json`
had **`"autoload": {}`**. A preset that is merely saved is not a preset that
loads: input-remapper injects at boot only for devices listed under
`autoload`. The service log said so outright — `ERROR: No presets configured
to autoload`. Fixed by mapping the device name to the preset name
(`{"Logitech G Pro ": "new preset"}` — note the **trailing space**, that is
genuinely part of the evdev name) and re-running `--command autoload`, which
then logged `Starting injecting the preset`.

**Trap for next time, do not re-diagnose it:** this mouse enumerates under
*two different names* depending on whether it is awake when the machine
boots — `Logitech G Pro Wireless Gaming Mouse` at 08:11:51, `Logitech G Pro `
at 09:38 once it reconnected. Only the latter has a preset directory.
Autoload re-fires on hotplug, so the binding does arrive when the mouse
wakes, but it can be **absent for the first stretch after a cold boot** with
the mouse asleep. If the button is dead right after booting, wake the mouse
before assuming the config broke again.

### DIAGNOSED & FIXED 2026-08-19: the first terminal read spoke the PREVIOUS selection (or "nothing selected") — wl-paste steals focus at the exact instant VTE claims PRIMARY

Symptom as reported: reading from the terminal, "the first read always
either says nothing selected or repeats the last selected text, but the
second time it works normally". Nowhere else — browsers, editors, PDFs
were all fine on the first press.

**Measured, not guessed.** `WAYLAND_DEBUG=1 wl-paste --primary` on this
session (Fedora 44, GNOME/mutter 50, wl-clipboard 2.2.1) binds
`wl_compositor`, `wl_seat`, `xdg_activation_v1`, `gtk_shell1`,
`zwp_primary_selection_device_manager_v1` — and **no data-control
manager** (neither `zwlr_` nor `ext_`). mutter does not implement it, and
`wl-paste --watch` says so outright: *"Watch mode requires a compositor
that supports the data-control protocol"*. Consequences, both load-bearing:

1. A selection offer is only delivered to the client that holds keyboard
   focus, so **every `wl-paste` run briefly steals focus** (that is what
   `xdg_activation_v1`/`gtk_shell1` are for). Cost measured: **~40ms per
   run**, 3/3 runs.
2. There is **no passive way to watch PRIMARY** on this desktop. Any
   monitor would itself have to steal focus, so `--watch`-based designs
   are off the table — don't re-propose one.

The race: `~/.config/input-remapper-2/presets/Logitech G Pro /*.json` maps
the side button to `hold(BTN_LEFT).wait(10).modify(CTRL, modify(ALT, R))`
— the read fires **10ms after the left button is released**. Apps that
republish PRIMARY on every drag motion (browsers, Electron/VS Code) are
already committed by then. **VTE claims PRIMARY only on button-release**,
which is precisely when `wl-paste` takes focus away — the terminal's claim
lands unfocused and is deferred, so the read sees the *previous* PRIMARY,
or an empty one. Focus returns when `wl-paste` exits, the claim flushes,
and the second press works. GNOME's own window introspection is not
available to confirm the focused app from the script
(`org.gnome.Shell.Introspect.GetWindows` → `AccessDenied`), so the fix
cannot be made terminal-specific by asking who has focus.

**Fix — the settle loop in `read_aloud.sh`** (selection mode only): re-read
PRIMARY up to `KOKORO_SETTLE_TRIES` (5) times, 60ms apart, until the value
is non-blank **and** is not the digest of the text spoken last (kept in
`$XDG_RUNTIME_DIR/kokoro-read-aloud/last-spoken`). It is self-healing under
the mechanism above: the first read's own focus-return is what makes the
deferred claim flush, so try #1 sees the real selection. Measured on this
machine: fresh selection **96ms total, first try accepted — no added
latency** on the normal path; stale first read 533ms worst case; genuinely
empty PRIMARY 400ms before the "nothing selected" notification. Clipboard
mode (Ctrl+Alt+T) deliberately does **not** settle — re-reading the same
clipboard on purpose is normal.

Known limit, accepted: staleness is inferred by comparing against the last
*spoken* text, since nothing else distinguishes "not committed yet" from
"the user really did re-select the same words". Deliberately re-reading the
same selection therefore costs the full ~530ms budget and then reads it
anyway (correct, just late), and a stale value the user selected but never
read is not detectable at all.

`read_aloud.log` (next to the script, truncated past 256KB, disable with
`KOKORO_READ_LOG=`) records per-try `rc/len/sha/blank/stale` plus a 48-char
excerpt. **Diagnose from it, don't guess**: `try=0 … stale=1` followed by
`try=1 … stale=0` with different text *is* this race; all tries identical
means something else.

#### Still open (next Linux-porting session)

- Caption strip itself: the §1 spike only proves the *rendering
  technique* works. The strip's content/trigger logic (RELEASE_PLAN
  Phase 2/3 — P3 anchor-scoring, `/highlight_state`, `/now` `prev`/`next`
  chunk fields) is unbuilt on both platforms; Linux inherits it once
  built, per the plan (`highlight_ok` always `false` on Linux → Auto
  resolves to "on").
- **Verify `tray_win32.py` on Windows** — the split is mechanical and
  unexercised there (see the tray entry above).
- ~~`systemd --user` units to replace `start_tts.vbs` (§4.5)~~ — **DONE
  2026-08-19**, see the entry above. `kokoro-server` is enabled;
  `kokoro-overlay` is installed but opt-in (the installer still leaves it
  disabled; **on this machine it was enabled by hand 2026-08-25**, so the
  caption strip now comes up at login here); the tray/settings panel is
  still on-demand from the app grid and is not a unit.
- Folder restructure (§4.6) — deliberately still deferred, per the plan's
  own sequencing.

---

### DIAGNOSED & FIXED 2026-08-19: the mouse side button can't be split in software — the right-side button IS `BTN_SIDE`. Tap/hold on one code is the fix

Symptom as reported: "I put the shortcut for the read command on the right
side button of my mouse, but when I did that the left side button (used to
go backwards) now functions to do the read command." Wanted: read on the
right-side button, back **and** forward still working on the left pair.

**The mouse is a `G Pro Wireless Gaming Mouse`, not a G Pro X Superlight**
(`solaar show`: WPID 4079, HID++ 4.2, Lightspeed receiver 046d:C539). It is
the ambidextrous model with *two removable side panels*, and the user has
**both** installed. Logitech ships both panels programmed identically
(Back/Forward) because you are meant to fit only one, for your handedness.

**Measured, not guessed.** No `evtest` on this box, but the user is in the
`input` group, so raw 24-byte `struct input_event` reads off
`/dev/input/event10` (`usb-Logitech_USB_Receiver-if02-event-mouse`) work
fine — see the snippet at the end. Two captures, injection stopped:

- 90s free-form: the mouse emits **only three codes, ever** — `272`
  `BTN_LEFT`, `275` `BTN_SIDE`, `276` `BTN_EXTRA`. No fourth code exists.
- 40s pressing **only the right-side button**: 44/44 presses came out as
  **`275` `BTN_SIDE`** — byte-identical to the left-side *back* button.

So the right-side button and the left-side back button are **the same code**.
input-remapper sees one button, not two. Any mapping on `275` necessarily
fires for both and steals "back" from both. **This was never a config bug**
and no input-remapper/GNOME/libinput setting can fix it — the distinction
does not survive the mouse's firmware.

**Why per-button firmware remapping was dropped.** `solaar show` lists
`ONBOARD PROFILES {8100}` with `Device Mode: On-Board`, `Profile 1`, and
**no `REPROG CONTROLS {1B04}`** — button assignments live in the mouse's
onboard profile, so separating the panels means rewriting that profile with
G HUB (Windows) or `libratbag`/`piper` (`libratbag-ratbagd` + `piper`,
in Fedora 44 repos, **not installed**). Prepared, then abandoned: the
tap/hold macro below gets the same result with no package install and no
write to onboard memory. Don't install those unless the tap/hold approach
is ever rejected.

**Fix — one code, two gestures**, in
`~/.config/input-remapper-2/presets/Logitech G Pro /new preset.json`
(mapping `type:1 code:275`, target `keyboard + mouse`):

```
parallel(
  hold_keys(BTN_LEFT),
  if_tap(
    key(BTN_SIDE),
    hold().wait(10).modify(KEY_LEFTCTRL, modify(KEY_LEFTALT, key(KEY_R))),
    200))
```

- `parallel` runs both branches at once, so `hold_keys(BTN_LEFT)` puts the
  left button down at **t=0** — drag-select starts from the exact pixel
  pressed, with **no lead-in delay** — and lifts it on trigger release.
- `if_tap(then, else, timeout)`: released **< 200ms** → `then` → `key(BTN_SIDE)`,
  i.e. ordinary back navigation. Still held at 200ms → `else` fires
  *immediately at the 200ms mark*, so `hold()` **with no argument** is
  needed there: it is the "wait for trigger release" primitive, and it is
  what defers Ctrl+Alt+R to release instead of to the timeout.
- `276` `BTN_EXTRA` (left-side forward) is left **unmapped** — untouched.

Net: tap either 275 button = back; hold either = select-by-drag then read.
Forward keeps working. Nothing lost.

**A first attempt used the reverse ordering** —
`if_tap(key(BTN_SIDE), hold(BTN_LEFT).wait(10).modify(...), 300)`, with the
left button pressed only *inside* the else-branch. Correct, but rejected by
the user on feel: the click only began at the 300ms mark, so the first 300ms
of the drag was lost and the selection started wherever the cursor had
drifted to. Don't re-propose it as-is.

**Accepted trade-off (user informed, explicitly fine with it).** Because
`BTN_LEFT` now goes down unconditionally at t=0, a quick "back" tap also
emits a **real left click** at the cursor — down and up, ~150ms apart. It
cannot be retracted, since the tap/hold verdict only exists at release.
Harmless over empty page area (which is where the cursor almost always is
when reaching for back), but over a link or checkbox it activates it *and*
goes back. If that ever bites, the dial is a lead-in:
`parallel(wait(80).hold_keys(BTN_LEFT), if_tap(...))` — taps faster than
80ms then emit no click at all, at the cost of 80ms of drag.

**This supersedes the macro quoted in the wl-paste/settle-loop entry above**
(`hold(BTN_LEFT).wait(10).modify(CTRL, modify(ALT, R))`). That entry's
*reasoning is unaffected*: `hold_keys` still releases `BTN_LEFT` on trigger
release and the read still fires **10ms after release**, so the VTE
claims-PRIMARY-on-button-release race, and the settle loop that fixes it,
are unchanged.

#### Operating notes (Linux, input-remapper 2.2.1)

- Editing a preset JSON does nothing to the running injection. Reload with
  `input-remapper-control --command stop-all`, then
  `--command autoload` (sleep ~1s between). Autoload lives in
  `~/.config/input-remapper-2/config.json`; with it set, the mapping
  survives login.
- **While diagnosing, stop the injection first** — input-remapper
  `EVIOCGRAB`s the device and creates a second `Logitech G Pro` event node
  (`Phys=input-remapper/...`), so reading the raw device while it runs gives
  you the wrong picture.
- Validate a macro *before* deploying it — the injector fails quietly:
  ```
  /usr/bin/python3 -c "from inputremapper.injection.macros.parse import Parser; \
    Parser.parse('<macro>', None); print('OK')"
  ```
- Raw button capture without `evtest` (24-byte `llHHi` per event, `type==1`
  is `EV_KEY`, `value` 1=down 0=up 2=autorepeat):
  ```python
  import struct; f=open('/dev/input/event10','rb',buffering=0)
  while True:
      _s,_us,t,c,v = struct.unpack('llHHi', f.read(24))
      if t==1: print(c,v)
  ```

---

### DIAGNOSED & FIXED 2026-09-16: the side button worked "some sessions, not others" — the mouse has TWO device names, and only one was in the autoload map

Symptom as reported: "the side mouse button sometimes works and sometimes
doesn't, it depends on the session, so I think there is an issue with auto
loading the shortcut on the startup."

**Autostart was not the bug.** `/etc/xdg/autostart/input-remapper-autoload.desktop`
(generated into `app-input\x2dremapper\x2dautoload@autostart.service`) ran
correctly, and `input-remapper.service` is enabled and was up the whole time.

**The real cause: the G Pro Wireless enumerates as two completely different
USB devices, with two different evdev names, and the autoload map only listed
one of them.**

| Connection | USB ID | evdev name (= input-remapper group key) |
|---|---|---|
| Lightspeed receiver (on battery) | `046d:c539` receiver → HID++ child `046d:4079` | `"Logitech G Pro "` (**trailing space**) |
| USB cable plugged into the mouse | `046d:c088` direct | `"Logitech G Pro Wireless Gaming Mouse"` |

`config.json` had only `"Logitech G Pro ": "new preset"`. So plugging the
mouse in to charge silently killed the hotkey, and unplugging it silently
restored it. That is the whole "depends on the session" pattern — it tracks
the charging cable, not the login.

**Read straight out of the journal, not guessed** (`journalctl -u input-remapper.service -b`):

```
10:13:08  Autoloading for all devices
10:13:08  Found "Sleep Button", ... (no Logitech at all — receiver not up yet)
10:13:52  kernel: usb 3-4: idProduct=c539 ... input: Logitech G Pro
10:13:53  Request to autoload for "Logitech G Pro "
10:13:53  Autoloading for "Logitech G Pro "  → injecting        ← WORKS
10:14:06  usb 3-4: USB disconnect            (cable plugged in)
10:14:09  usb 3-4: idProduct=c088  Product: G Pro Wireless Gaming Mouse
10:14:10  Request to autoload for "Logitech G Pro Wireless Gaming Mouse"
          (no "Autoloading for", no "start injecting" — no entry, silent no-op)
                                                                 ← DEAD ~3h
13:07:54  USB disconnect (cable out)
13:07:58  Request to autoload for "Logitech G Pro "
13:07:59  Autoloading → injecting                                ← WORKS again
```

The dead window was 10:14:10 → 13:07:54. A missing autoload entry produces
**no error line at all**, which is why this never looked like a failure.

**Secondary, real but self-healing:** the login-time autoload at 10:13:08 ran
~44s *before* the receiver enumerated, so it found no Logitech. input-remapper's
udev hotplug listener re-autoloads on device appearance and covered it. So
ordering costs a few seconds after login but is not the bug — do not "fix" the
autostart unit's ordering, it isn't what broke.

**The fix.** Added a second preset + autoload entry for the wired identity:

```
~/.config/input-remapper-2/presets/Logitech G Pro Wireless Gaming Mouse/new preset.json
~/.config/input-remapper-2/config.json:
  "autoload": {
      "Logitech G Pro ": "new preset",
      "Logitech G Pro Wireless Gaming Mouse": "new preset"
  }
```

The preset is the same tap/hold macro as the wireless one (§8 2026-08-19) with
**`origin_hash` deliberately omitted**. `origin_hash` is
`md5(str(device.capabilities(absinfo=False)) + device.name)`
(`inputremapper/utils.py:get_device_hash`), so it differs between the two
enumerations and a copied hash would be stale. It is `Optional`, and
`Injector._find_input_device_fallback()` re-resolves any unmatched
`input_combination` to whichever device in the group actually exposes the code
(ranked keyboard > gamepad > mouse) and rewrites the hash at injection time.
Omitting it is therefore both correct and more robust than pinning it.

**Gotchas for next time:**

- The group key is the **shortest** name among the grouped evdev nodes
  (`groups.py`, `sorted(names, key=len)[0]`), which is why the wireless one is
  the truncated `"Logitech G Pro "` *with a trailing space*. Quote it and keep
  the space.
- A preset for a device name that never appears is a **silent** no-op. Check
  `Request to autoload for "X"` is followed by `Autoloading for "X"` — if it
  isn't, `X` is missing from `config.json`.
- `presets/Logitech G Pro /new preset 2.json` is **0 bytes** (abandoned) and
  `presets/Logitech G Pro Wireless Gaming Mouse/new preset 2.json` maps
  `BTN_MIDDLE`→`hold(BTN_LEFT)` — neither is autoloaded; unrelated leftovers.
- Editing `config.json` by hand is fine, but the input-remapper **GUI rewrites
  it on save** — if the hotkey regresses after using the GUI, re-check that both
  keys are still in `autoload`.
- Verify wired mode by plugging the cable in and watching for
  `Autoloading for "Logitech G Pro Wireless Gaming Mouse"`.

### DIAGNOSED & FIXED 2026-09-30: every read posted `"wl-clipboard" is ready`, took seconds, and spoke the PREVIOUS selection — mutter 50.5 stopped granting wl-paste focus

Symptom as reported: each hotkey press popped a GNOME notification
*io.github.bugaevc.wl-clipboard — "wl-clipboard" is ready*, and reads were
slow or repeated old text.

**Measured.** `read_aloud.log` `try=0` timing was **37–91ms** on every read
up to 2026-09-29 and **1.7–4.3s** from the 2026-09-30 07:02 boot on (one
press waited 70s), with the settle loop exhausting all 5 tries on
`stale=1`. `rpm -q --last`: `mutter`/`gnome-shell` **50.4 → 50.5** at
2026-09-30 00:52, so this is the first boot on 50.5. wl-clipboard (2.2.1)
has not changed since April. A bare `wl-paste --primary` now takes **1.0–2.2s**, 3/3 runs.
`WAYLAND_DEBUG=1`: wl-paste maps its 1×1 `io.github.bugaevc.wl-clipboard`
toplevel with `gtk_surface1.present(0)` and **no `xdg_activation` token**,
then gets **no `wl_keyboard.enter` and no selection offer**. mutter's
focus-stealing prevention now refuses that window. gnome-shell turns the
refused activation into the "is ready" notification. With no focus there is no offer
(§8 2026-08-19 point 1), so wl-paste ends up with stale or no data.

**Fix: read through Xwayland instead** (`linux/xselection.py`, called
first by `grab()` in `read_aloud.sh`). mutter bridges the Wayland selections
to X11 and answers `ConvertSelection` for any X client. X11 has no focus
rule, so the reader maps nothing and takes nothing. It uses raw
python-xlib under **`/usr/bin/python3`** (installed with input-remapper; the
venv has no Xlib) and requests `UTF8_STRING`, with INCR handled.
Measured: helper **~50ms**, full `read_aloud.sh selection` → `/speak`
**68ms**, first try accepted. A UTF-8 payload (`— 日本語 🙂`, quotes,
backslash, newline) round-trips **byte-exact**. Exit codes: `0` text, `1`
nothing/unowned/non-text, `2` X unavailable. **Only `2` falls back to
wl-paste.** Falling back on `1` would bring the stall back on every
empty read. The log now records the route as `via=x11|wl`.

Rejected on the way: Tk `selection_get` (fast, but Tk 8.6 mangled the em dash
and CJK to `?`); xclip/xsel (not installed, needs sudo).

Also fixed: `text=$(grab …)` ran `grab` in a subshell, so `GRAB_RC`/`GRAB_ERR`
never reached the log (**every** line said `rc=0`). `grab` now sets
`GRAB_OUT` instead.

Open: the settle loop existed because wl-paste's focus steal deferred VTE's
button-release PRIMARY claim (§8 2026-08-19). The X route steals no focus,
so the loop is probably moot now. It is harmless (a fresh read is accepted on
try 0) and stays until a terminal read is measured with `via=x11`.
**Follow-up, same day: "works everywhere except the terminal" was Claude
Code, not Ptyxis.** Browser and VS Code reads went `try=0 … stale=0` at
~70ms. Terminal reads went stale through all 5 tries (07:15:42, 07:17:00,
07:19:55, 07:20:02). A passive XFixes PRIMARY-owner watcher (no focus
taken) logged VS Code drags within ms but **no owner change at all** for
those terminal selections, even after a 3s wait. The selections were made
**inside the Claude Code CLI TUI** running in Ptyxis. That app captures the
mouse, so VTE never selects and never claims PRIMARY. Claude Code draws its
own selection and publishes it by spawning `wl-copy` and
`wl-copy --primary`. The live processes carried `_=~/.local/bin/claude` and
`CLAUDE_CODE_ENTRYPOINT=cli`. Those `wl-copy` runs hit the **same mutter
50.5 focus refusal**, and the user-visible `"wl-clipboard" is ready` on
terminal selection was *theirs*, not ours. When a `wl-copy` finally got
focus (07:25:42–59), the watcher saw the owner change and the next reads
were `try=0 stale=0`. **Not fixable from this repo**: the copy belongs to
Claude Code. Workaround (standard VTE behaviour, not yet measured here): **Shift+drag** in the TUI bypasses its mouse
capture, so VTE makes a native selection and claims PRIMARY itself,
with no wl-copy involved. Don't re-diagnose "terminal reads are stale" without
first checking whether the selection was made inside a mouse-capturing TUI.

### DEPLOYED 2026-10-06: Omarchy (Arch + Hyprland 0.56.2) install — second Linux machine, two caption-strip fixes

Machine: Omarchy 4.0.4 (Arch), Hyprland 0.56.2 (Lua config) with Xwayland,
RTX 4060 Ti on driver 610.57, and two monitors: DP-2 1920×1080 at 0,0 and
DP-3 2560×1440 at 1920,0. System Python is 3.14.

**Python and Tk.** mise's precompiled 3.12 (python-build-standalone) bundles
Tk 9.0 **built without Xft**. `::tk::pkgconfig get fontsystem` returns `x11`,
and `font families` returns only `fixed`, so the strip and the settings
panel both rendered in a tiny bitmap font. The fix was
`pacman -S tk` (8.6.16), then
`MISE_PYTHON_COMPILE=1 mise install python@3.12.15`. The result reports
fontsystem `xft` and 596 families. The venv is built from that interpreter
and symlinks into its mise install dir, so `mise uninstall`/`prune` of
3.12.15 breaks it. **Superseded 2026-10-17:** the panel and the strip now
run on the system Python, so the venv's Tk no longer matters (§8,
2026-10-17).

**GPU and eSpeak.** `requirements-cuda.txt` installed unchanged, and the
cu126 wheels run on the 610 driver. `measured_rt` was 21.77 on the first
reads, and the settings panel later showed 50.59x. No system eSpeak was
needed: `espeakng-loader` ships a working library on Linux too, and the
warm-up phonemizes with it.

**Hotkeys.** First bound by hand with `o.bind` in
`~/.config/hypr/bindings.lua`. None of the three were bound before. The
same day this moved into **`linux/install-hyprland.sh`**, and the hand
binds were removed. The script renders `linux/kokoro-hyprland.lua.in` to
`~/.config/hypr/kokoro.lua`, using plain `hl.bind`/`hl.window_rule`, since
`o.bind` is only a wrapper. It then appends one `dofile` line to
`hyprland.lua`, with a backup, reloads Hyprland and fails on
`configerrors`. It warns about leftover hand binds, which would fire every
press twice. Checks: one bind per key, a re-run left one `dofile` line, and
the exec string run through `/bin/sh -c` spoke. **`wtype` cannot test the
binds**: Hyprland does not route virtual-keyboard-protocol keys to global
binds, so a wtype Ctrl+Alt+T never ran the script. input-remapper's uinput
device does reach them.
`/usr/bin/python3` has no python-xlib, so `xselection.py` exits 2 and reads
go `via=wl`. Hyprland implements ext-data-control, so wl-paste needs no
focus here and the mutter problem above does not apply. The clipboard read
took **16ms**, and the clipboard path is verified end to end. **PRIMARY
works with real selections.** The hand tests are 5/5 in `read_aloud.log`,
covering both the keyboard hotkey and the side button: `try=0 via=wl rc=0
stale=0`, a read of **18–19ms**, and `/speak` returned by **26–77ms**. Two
synthetic owners had both read back empty beforehand:
- `wl-copy --primary` gave
  `ext_data_control_device_v1.primary_selection(nil)`;
- a Tk `selection_own` through Xwayland gave wl-paste "Nothing is copied"
  and `xselection.py` rc=1.

That was the test method, not Hyprland. Don't use either one to diagnose
PRIMARY here. **Corrected 2026-10-25:** `wl-copy --primary` now does set
PRIMARY here (read back by `wl-paste --primary` and seen by a
`--watch`), and Claude Code relies on it (§8 2026-10-25).

**Strip monitor enumeration.** Neither xrandr nor mutter exists here, so
the strip fell back to the 4480×1440 union and centred itself across the
seam. Added `_monitors_from_hyprctl` (`hyprctl monitors -j`; logical size =
mode / scale, axes swapped on odd transforms). Hyprland has no primary
monitor, so the first entry, DP-2, becomes primary.

**Strip position.** Hyprland moves an override-redirect Tk 8.6 window
mapped from withdrawn onto the *focused* monitor and keeps the
monitor-relative offset. It asked for +510+732 and landed at +2430+732.
The X geometry confirmed that, with `override_redirect=1`. It does not
happen on every map:
- a one-shot `after_idle` re-place after `deiconify` passed 2/2 runs and
  then failed 5/5;
- binding `<Map>` failed 2/2.

The fix: `_pos` records where the strip belongs (a drag updates it), and a
`<Configure>` handler puts the window back whenever it is anywhere else.
That gave 4/4 show/hide cycles at +510+732 with the cursor on DP-3. The
one observed Tk 9 run landed correctly, but the move is racy, so this does
not show the bug is version-specific. Don't remove the handler without
re-measuring.

**Settings panel.** Its Tk class is the generic `Toplevel`, and it opened
at 0,0 under the bar. A window rule matching the title
`^Kokoro read-aloud - settings$` applies float + center. It is now part of
the generated `kokoro.lua`, and the panel opened centred on the focused
monitor when re-checked after the move.

**Autostart.** `linux/install-systemd.sh` works unchanged under uwsm:
`graphical-session.target` is active, and `DISPLAY`, `WAYLAND_DISPLAY` and
`HYPRLAND_INSTANCE_SIGNATURE` are in the user environment.

**Mouse side button.** This is the same G Pro and the same tap/hold macro
as 2026-08-19, carried over unchanged:
- **Package:** AUR `input-remapper` 2.2.1 (PKGBUILD reviewed; source is the
  GitHub tag, pinned by sha256). Built with `makepkg`; the repo deps and
  `pacman -U` + `systemctl enable --now input-remapper` went through
  `pkexec`.
- **Python 3.14 risk, cleared.** input-remapper imports `pydantic.v1`, which
  pydantic says is unsupported on 3.14. Tested before installing, in a
  scratch venv on Arch's 3.14.7 + pydantic 2.13.5: the macro parses and the
  `Mapping` model validates, with no warnings.
- **Preset:** written with input-remapper's own `Preset`/`GlobalConfig`, so
  the format is this version's own. It is `presets/<group>/read-aloud.json`
  for **both** `Logitech G Pro ` (trailing space, receiver) and
  `Logitech G Pro Wireless Gaming Mouse` (cable), each with autoload
  (2026-09-16 lesson). There is no `origin_hash`: the injector's
  `_update_preset` picks the sub-device that has `BTN_SIDE`.
- **Running:** `input-remapper-control --command autoload` created the
  `input-remapper keyboard + mouse` virtual device and Hyprland lists it.
- **Login:** uwsm runs XDG autostart (`xdg-desktop-autostart.target` is
  active), so `/etc/xdg/autostart/input-remapper-autoload.desktop` is
  generated as a user unit and reloads the preset at each login.
- **Keyboard layout:** `us` only, so the injected `KEY_R` matches the
  Hyprland bind.
- **Hand test:** passed. The user confirmed that hold-and-drag reads the
  selection, and those reads log as `try=0 stale=0`, the same as the
  keyboard hotkey.

### DEPLOYED 2026-10-07: free the VRAM on demand: `linux/kokoroctl`, CPU mode, and an Omarchy bar widget

User request: the server runs 24/7, and for gaming or local AI work they
want its VRAM back without editing anything. They asked for a top-bar icon
like Proton VPN's, with free memory, restart and similar actions, in the
Omarchy theme. Machine: the 2026-10-06 Omarchy desktop (i5-12400F, RTX 4060
Ti 8 GB, 16 GB RAM).

**Measured cost of leaving it running** (`nvidia-smi --query-compute-apps`,
`/proc/<pid>/status`):
- **1636 MiB VRAM** after ~35 min with a dozen reads;
- **768 MiB** right after a restart, so the PyTorch caching allocator grows
  with use;
- RSS 2.0–2.3 GB on the GPU and 1.5–1.8 GB on the CPU.

A CUDA context lives as long as its process, so the only complete way to
free that memory is to end the process. `torch.cuda.empty_cache()` after
each read might keep idle VRAM nearer 768 MiB without a restart.
**Not measured.** Measure it before building on it.

**CPU mode was measured, then built.** The scratch benchmark ran a separate
process with `CUDA_VISIBLE_DEVICES=` (empty), no audio, torch at 6 threads.
`torch.cuda.is_available()` returned False, and the model loaded in 1.4s. It
synthesized at **4.40–5.19x RT** on 145–204-char texts. A live CPU-mode
server measured:
- **5.2–5.3x RT**;
- START **346 and 494ms**, against 64–99ms on the GPU;
- **one 380ms GAP**: the opening was a 26-char single clause (1.2s of
  audio), and chunk 2 (3.6s of audio) synthesized at 3.8x RT. This is the
  §5 small-first-chunk gap. At 5x RT, CPU mode has little headroom over the
  1.8x drain for it. The 2-read sample had no other gap.

So CPU mode is viable against the default 1.8x playback, with a slower
start and occasional gaps. The panel's hint says so.

**`linux/kokoroctl`** (stdlib, system python3, `status` takes ~110ms):
- `gpu|cpu|off|restart|stop|clipboard|captions|settings|log|status`.
- **CPU mode is a runtime drop-in**,
  `$XDG_RUNTIME_DIR/systemd/user/kokoro-server.service.d/50-kokoro-cpu.conf`,
  with `Environment=CUDA_VISIBLE_DEVICES=`, followed by `daemon-reload` and a
  restart. `systemctl --user show -p DropInPaths,Environment` confirmed that
  systemd reads it. The runtime dir is wiped at logout, so the next login is
  back on the GPU. `off` is `systemctl --user stop`, and the unit stays
  enabled, so the next login starts it again.
- Without the unit it kills and spawns `tts_server.py` like `tray.py` does.
  That fallback is **not exercised here**, since this machine has the unit.
- Measured: `off` returns in **145ms**, and the Kokoro PID then leaves
  nvidia-smi entirely. A cold start until `/config` answers takes **~6.06s**
  on both GPU and CPU (status polled every 250ms).
- `status` reads the device from `/config`. While the model is still
  loading, it reads it from `/proc/<pid>/environ` instead.

**Server changes:**
- `engine.device` (`model.device.type`), with `device` in `GET /config` and
  in the "warmed up … on cuda" log line.
- **Calibration is kept per device**, as `{"by_device": {"cuda": …, "cpu": …}}`.
  One shared value would seed every switch with the other device's speed,
  since 66x and 5x differ by an order of magnitude. A legacy file with no
  `by_device` is read as before. A `by_device` file with no entry for the
  current device seeds the conservative 2.0.
- Seen once during the switch-over: the CPU session wrote the first
  `by_device` file, so the next GPU boot had no `cuda` entry and started at
  2.0. After one read, both entries exist (cpu 5.35, cuda 22.5, still
  converging up).
- **`rt_known`** in `/config`. It is False while `rt` is still the 2.0 seed.
  The widget first showed "2.0× realtime" on a fresh GPU boot, which was the
  seed and not a measurement. It now hides the figure until it is known.

**Other fixes found on the way:**
- **`read_aloud.sh`** checks `systemctl --user is-active kokoro-server` when
  `/speak` fails. `inactive` gives "Kokoro is off … turn it back on from the
  bar", and `active|activating` gives "still loading". It deliberately
  **does not start the server**: the mouse macro is a held side button, and
  games use side buttons, so a held button mid-game would load 0.8–1.6 GB into
  VRAM. Verified: `NOTE Kokoro is off` in `read_aloud.log`.
- **`tray.py` lingered after its panel closed on Linux.** With no tray icon,
  closing destroyed the window and left the Tk root running, invisible, so
  every launcher click leaked a process. `_close` now quits when
  `self.tray is None`. Verified: the process exits after a window close.
- **Hyprland 0.56's Lua config rejects old-style dispatchers.**
  `hyprctl dispatch focuswindow title:…` prints a Lua parse error, so
  `kokoroctl settings` claimed "focused" and did nothing. Use
  `hyprctl dispatch 'hl.dsp.focus({ window = "address:0x…" })'`. It prints
  `ok`, and kokoroctl falls back to the legacy form on anything else, the
  same as `omarchy-launch-or-focus`. **Any future Hyprland dispatch from
  this repo needs the Lua form.**

**The widget** is `linux/omarchy/`, plugin id
`io.github.sayed-qutob-work.kokoro-read-aloud`:
- **Files.** `Panel.qml` is the bar button and popup. `Service.qml` holds
  state, polls `kokoroctl status` (2.5s while open, 15s closed, 0.7s while a
  switch settles) and polls `/now` by XHR (1s closed, 250ms open; no process
  spawns). `KokoroIcon.qml` is five rounded bars that dance while reading,
  sweep while loading, and lie flat as dots when off.
- **Kit.** It is built from the shell's own components (`Panel`,
  `KeyboardPanel`, `PanelHero`, `Button`, `PanelSectionHeader`), so it
  follows the theme.
- **Panel.** GPU / CPU / Off selector, a memory bar (Kokoro's VRAM over
  every other process's), RAM, voice/speed/output/uptime, a "now reading"
  card with the spoken part of the sentence bright, and six actions.
- **Mouse.** Right click toggles off/on, middle click stops the read.
- **Install.** `install-omarchy.sh` **copies** the plugin (it builds in a
  staging dir, runs `omarchy plugin validate`, then swaps it in). It does not
  symlink, because the validator rejects symlinks. It renders `Paths.js`
  with the repo root and enables the widget `--after omarchy.tray`.
- **Logs.** `qs log -p $OMARCHY_PATH/shell` shows QML errors. The many
  "Handler was registered but will not be used" lines there are normal: one
  bar per monitor, each registering every widget's IPC target.

**Verified** with grim screenshots of DP-2:
- the bar icon at rest and as dim dots when off;
- the panel ready, loading (CPU button spinning, bars sweeping), on CPU
  (no VRAM, the others' memory only), reading (karaoke text, rotating hero
  phrase), and off ("OFF · 0.8 GB VRAM FREED" after GPU → off).

Verified by other means:
- IPC `gpu`/`cpu`/`off`/`status`/`open`/`close`;
- `wtype` j/j/l moving the cursor to "Read clipboard", and Esc closing the
  panel. Unlike Hyprland global binds (2026-10-06), wtype keys do reach the
  focused layer surface;
- captions on/off through the `kokoro-overlay` unit;
- the settings panel focus/open path.

**Not hand-tested:** real mouse clicks on the icon. Left, right and middle
use the same `onPressed(buttonCode)` mapping as the first-party Dropbox
widget.

**User-confirmed, same evening:** "everything seems to work perfectly". The
journal shows them switching modes by hand at 21:41, and they left the
server on CPU. Which clicks they tried was not itemised.

#### Audit pass, same day: what the first round got wrong

- **The shell's plugin hot-reload does not load new QML.** After a
  re-install, the panel still showed the *old* CPU-hint text, although
  `cmp` showed the installed `Panel.qml` was new.
  `omarchy-shell shell rescanPlugins` did not fix it either, and an
  `omarchy restart shell` did. Cause: `shell.qml`'s reload calls
  `Qt.clearComponentCache()` only `if (typeof … === "function")`. That
  global doesn't exist in Quickshell 0.3.1, so the cache is never cleared
  and the widget is rebuilt from the cached compiled type. "Local plugin
  changed, reloading" in `qs log` therefore **does not mean** the new code
  runs.
  - Correction to the round above: the CPU-hint rewording and the
    `rt_known` handling in `Service.qml` were not running when the earlier
    screenshots were taken. They first ran after the shell restart, and the
    new hint was confirmed by screenshot then.
  - `install-omarchy.sh` now runs `omarchy restart shell` when the widget is
    already enabled. A first install doesn't need the restart, because no
    type is cached yet.
- **`read_aloud.sh` misreported a missing unit.**
  `systemctl --user is-active <unit>` prints `inactive` (exit 4) for a unit
  that **does not exist**. A Linux install without `install-systemd.sh`
  therefore said "Kokoro is off … VRAM was freed" whenever the server simply
  wasn't running. It now checks `systemctl --user cat` first.
- **`install-omarchy.sh` could delete the plugins directory.** `DEST` is
  `rm -rf`'d, and an empty id from `jq` would have made it
  `~/.config/omarchy/plugins/`. The id is now validated against the
  validator's own regex before use.
- **Known, accepted:** the bar is instantiated once per monitor, so each
  instance runs its own `Service`. That is two `kokoroctl status` processes
  per 15 s and two `/now` XHRs per second. The cost is negligible, so
  nothing was changed.

**README rewritten** for someone landing on the repo:
- What-you-get first, then install, then a new **Omarchy bar widget**
  section with two screenshots and the mode-cost table. The screenshots are
  `docs/img/omarchy-widget.png`, the panel mid-read on GPU, and
  `docs/img/omarchy-bar-states.png`, the icon ready / reading / off. Both
  were cropped from grim captures, so the pixels are real and not mocked up.
  For the shots the server was switched to GPU, then put back on the user's
  CPU choice.
- Stale facts fixed:
  - "nothing autostarts" the caption strip (the `kokoro-overlay` unit does,
    opt-in);
  - a "~60ms macro gap" (the 2026-08-19 tap/hold macro reads 10ms after
    release, and the settle loop covers the rest);
  - Fedora's package list lacked **`python3-xlib`**, which
    `linux/xselection.py` has needed on GNOME since mutter 50.5 (2026-09-30).
    That entry noted it came in with input-remapper, so a fresh install
    without input-remapper would have fallen back to the stalling `wl-paste`.
    The package name is **not verified on Fedora** from this machine.
- The dev-only "restart discipline" note moved out of Settings into
  Troubleshooting. The process table moved to the end, as "How it works".

### MEASURED 2026-10-17: every language is read through the American English pipeline. v0.2.0 skips what it cannot read; per-language routing is planned for v0.3.0

Question, before advertising multilingual support: which pipeline does
the server use for non-English text, and what would the right one
produce? Machine: the Omarchy desktop, on the RTX 4060 Ti.

**Method.** A scratch script imported `tts_server` and drove the server's
own `KokoroEngine` and `split_atoms()`, so "today" is the shipped code
path, not an imitation of it. Each language got one sentence with the same
meaning ("Good morning, my name is … and I live in a small town near the
sea"), run three ways:
- **today:** the engine's voice `af_heart`, lang_code `a`;
- **today with the native voice:** what a user who set e.g. `ff_siwis`
  through `/config` gets;
- **own pipeline:** `KPipeline(<lang>)` sharing the engine's model, with
  the native voice.

The phonemes were compared and raw WAVs written for listening. Nothing was
played, and nothing was installed into `env/`. The Japanese and Chinese
extras went into a scratch directory.

**Today every language goes through the American English G2P.**
`_pipe_for()` picks `b` for a `b…` voice and `a` for anything else
(`tts_server.py:413`), and the Settings panel lists only `a`/`b` voices.
The native voice changes the timbre only: its phonemes were identical to
`af_heart`'s for all seven non-English languages.

| Language | Today (`a` pipeline) | Audio today | Own pipeline | Audio | Extra packages |
|---|---|---|---|---|---|
| Spanish, French, Italian, Portuguese | English rules: French *je* → `ʤˈi`, Portuguese *é* → `ˌiəkjˈut` ("e acute") | 4.9–5.2 s | correct | 3.9–4.5 s | none; eSpeak NG's own rules, bundled |
| Hindi | eSpeak switches to Hindi by itself, but its `(hi)…(An-us)` switch markers stay in the phonemes and are spoken around every word | 14.45 s | correct | 6.1 s | none |
| Japanese | Kana read as "Japanese letter" (`ʤˈæpənizlˌɛTəɹ`, 19×), kanji as "Chinese letter" (8×) | 23.7 s | correct | 5.5 s | `misaki[ja]`, see below |
| Mandarin | "Chinese letter" (`ʧˈInizlˌɛTəɹ`), 18× | 15.0 s | correct | 5.0 s | `misaki[zh]`: 155 MB, pure Python, 17 s install |

Scripts with no Kokoro language fail the same way through the `a`
pipeline (G2P only, no audio). Russian, Greek, Hebrew and Thai come out as
letter names ("kappa alpha lambda…", "hebrew shin…", "Thai letter…").
Korean gets Hindi's spoken markers (`(kɔ)…(An-us)`). German gets English
rules. Until now only Arabic was handled (§6, `sanitize()`).

**Other measurements:**
- **Word timestamps exist only for English.** `join_timestamps` runs only
  in the `lang_code in 'ab'` branch (`kokoro/pipeline.py:374`), and every
  other pipeline returned 0 timed tokens. With no words, `/now` keeps
  `word` at −1, `within` is 0 and `cursor` sits at the chunk head. So the
  caption strip's highlight and scroll would freeze for the length of
  every non-English chunk.
- **Speed does not depend on the language.** All nine own pipelines
  synthesized their sentence at 89–103x RT (median of three warm runs).
- **VRAM: share the model.** `KPipeline(lang, model=<KModel>)` added
  0 MiB. A pipeline with its own model added 326 MiB (process 476 →
  802 MiB, torch allocated 318 → 636 MiB). The server already pays this:
  `_pipe_for()` builds `KPipeline(lang_code=code)` with the default
  `model=True`, so switching between an American and a British voice loads
  a second model and keeps it until a restart.
- **Audio per character depends on the script** (untrimmed audio over
  characters, this sentence): 0.056–0.059 s for the Latin-script
  languages, 0.085 s Hindi, 0.182 s Japanese, 0.238 s Mandarin. `wlen()`
  weights none of these, so the chunk planner's density would be ~3–4x off
  on Chinese and Japanese.
- **Japanese needs no compiler.** misaki's `ja.py` imports `pyopenjtalk`
  at module level, and pyopenjtalk 0.4.1 is source-only on PyPI. The
  Japanese install, which builds it, took 58 s here: pip's build isolation
  fetched cmake, but a C/C++ compiler is required, which on Windows means
  MSVC Build Tools. Kokoro
  builds `ja.JAG2P()` with the default `version='cutlet'`, which never
  calls it. `ja.py:278` is the only call, on the `pyopenjtalk` path. With
  a four-line stub module in its place, six test sentences gave identical
  phonemes. fugashi and mojimoji have cp312 wheels for Linux and Windows,
  and jaconv is pure Python.
- **Japanese dictionary: `unidic-lite`, not `unidic`.** `misaki[ja]`
  names `unidic`, whose dictionary is a separate `python -m unidic
  download`: a 526 MB zip that unpacks to 775 MB. `unidic-lite` installs
  from pip alone: 249 MB, an sdist with no compiled code.
  - Over six sentences, five were identical apart from punctuation.
  - Full UniDic reads 十七日 better (*jūshichi-nichi*, not *jūnana-nichi*).
  - But it **drops 、 and 。 from the phonemes**, so Japanese loses its
    pauses: 5.1 s against 5.47 s on the test sentence.
  - Both read 私 as *watakushi*.
- **Chinese:** jieba builds its prefix dictionary on first use (0.44 s)
  and caches it in `/tmp/jieba.cache`.
- **Kokoro's own voice grades** (`VOICES.md`, revision `f3ff357`) are
  lower outside English:
  - `af_heart` A, `ff_siwis` B-, `jf_alpha` C+;
  - Hindi and Italian C, every Mandarin voice D;
  - Spanish and Portuguese ungraded.

  `ff_siwis` and four of the Japanese voices were trained on CC BY data
  (SIWIS, koniwa). Credit them if they become defaults.
- **misaki is not pinned.** `kokoro==0.9.4` requires
  `misaki[en]>=0.9.4`, so a later misaki would reach fresh installs. 0.9.4
  is still the latest. Pin it, all the more if the Japanese stub ships,
  because the stub depends on misaki 0.9.4's code.

**Decision (user, 2026-10-17).**
- **v0.2.0: skip instead of spelling out.** `sanitize()` drops every
  script the English pipeline cannot read, generalizing the Arabic rule.
  Latin-script languages keep today's English reading.
- **v0.3.0: route each sentence to its own pipeline.**
  1. Detect per sentence, not per clause or chunk. A language change
     forces a chunk boundary, which always falls at a sentence end.
  2. Detect the script first: kana → `j`, Han → `z`, Devanagari → `h`,
     and no Kokoro language → skip. Latin script goes through a detector
     limited to en/es/fr/it/pt that falls back to English unless it is
     confident. Gate: measure `lingua` and `py3langid` on sentence-length
     samples before choosing.
  3. One shared `KModel`, which also fixes the a↔b double model.
  4. A voice per language. English keeps the user's voice.
  5. Approximate word times for non-English chunks, spreading the speech
     over the words (characters for CJK), so the caption strip keeps
     moving.
  6. Weight CJK characters in `wlen()`.
  7. Packages: Spanish, French, Italian, Portuguese and Hindi need nothing
     new. Chinese and Japanese become opt-in extras. Japanese is fugashi,
     jaconv, mojimoji, unidic-lite and the stub.
  8. Not solved: Arabic stays silent (§6), a sentence mixing two languages
     takes one of them, and the speaker changes between languages.

### DEPLOYED 2026-10-17: on Linux nothing is written next to the code any more (plugin packaging, step 3a)

**Why.** The read was of `/usr/bin/omarchy-plugin-*` and the shell's
`PluginRegistry.qml` (Omarchy 4.0.4).

- `omarchy plugin add <repo>` clones the whole repo and validates its root:
  - `manifest.json` must be there, with `schemaVersion` 1;
  - entry points are relative and may sit in subfolders;
  - **no symlinks anywhere** except under `.git`.

  Then it moves the clone to `~/.config/omarchy/plugins/<id>/`.
- `update` fetches, fast-forwards and validates again. `remove` deletes the
  folder.
- The shell runs `inotifywait -m -r` on the plugins folder. Any create,
  write, delete or move inside a plugin folder (hidden entries and `.git`
  excepted) triggers `reloadPlugins()` 150 ms later. That unloads every
  panel, plugin service and widget, then rescans.

So once the repo is the plugin (step 3d), every file the app writes next to
its code reloads the whole bar. Five things did that:
- `server.log` (systemd);
- `read_aloud.log` (every hotkey press);
- `settings.json`;
- `calibration.json`;
- `__pycache__/` (the tray importing `overlay.py`).

`overlay.log`, `overlay.err` and `tray.log` joined them whenever their code
paths ran. The venv can't live in the plugin folder either, because it is
full of symlinks.

**What changed:**
- **`paths.py` names every runtime file.** It is stdlib only and imported by
  the server, `tray.py`, `overlay.py` and `kokoroctl`. The XDG variables are
  honoured.
  - Linux: `settings.json` in `~/.config/kokoro-read-aloud/`. `server.log`,
    `read_aloud.log`, `overlay.log`, `overlay.err`, `tray.log` and
    `calibration.json` in `~/.local/state/kokoro-read-aloud/`.
  - Windows: unchanged, next to the code. Checked by importing `paths.py`
    with `sys.platform` patched to `win32`; not run on Windows.
- **`paths.prepare()`** creates both folders. If `settings.json` or
  `calibration.json` exists in the code folder and not yet in its new
  place, it moves the file once. Every entry point calls it.
  - Four processes racing it in a fake root moved each file exactly once,
    with its contents intact.
  - Old logs stay where they are; they are not state.
- **Every Python entry point sets `sys.dont_write_bytecode`** before
  importing a local module.
  - For the server this applies to the venv too. **Step 3c must therefore
    install a precompiled venv** (`uv sync --compile-bytecode`), or every
    start recompiles whatever was left uncompiled.
  - pip compiles at install time, so `env/` was already complete.
- **`read_aloud.sh` repeats the state path in bash.** Starting a Python per
  hotkey press would cost more than the read itself.
- **The systemd units now take `@STATE@`, rendered by
  `install-systemd.sh`**, which also creates the folder. `kokoroctl`
  recreates it on every call.
  - `StateDirectory=` can't create it. Systemd 261 opens the
    `StandardOutput=truncate:` file first: a transient unit with both
    failed with **exit 209/STDOUT** and created no folder.

**Verified on the Omarchy desktop:**
- **The upgrade path works.** The bar widget's next `kokoroctl status` poll
  ran the new code and moved both files before anything was restarted. The
  first entry point to run does the migration.
- **The server reads both files from their new places.** After
  `install-systemd.sh` and `kokoroctl restart`:
  - it loaded `playback_speed=1.743` from the new `settings.json`;
  - it loaded `rt` from the new `calibration.json`: 72.8 saved, clamped to
    8.0 at boot as designed. A missing file shows as 2.0 with
    `rt_known=false`.
- **The other writers use the state folder.**
  - `read_aloud.sh stop` logged to the new `read_aloud.log`.
  - A spawned caption strip wrote its `overlay.log` and `overlay.err` there.
- **The readers find the new `settings.json`.** The tray and the strip read
  it under both 3.12 and 3.14.
- **The code folder stays clean.** After the stale logs and `__pycache__`
  were removed, `git status --ignored` lists only `env/`.

### DEPLOYED 2026-10-17: on Linux the settings panel and caption strip run on the system Python (step 3a)

**Why.** The uv-based setup planned for step 3 gets Python 3.12 from uv,
which uses python-build-standalone, the same family of prebuilt builds as
mise's 3.12. Measured with one script on this desktop, counting distinct
`font families`:

| Interpreter | Tk | `fontsystem` | Font families |
|---|---|---|---|
| uv 0.13.1's Python 3.12.15 | 9.0.4, bundled | `x11` | 1 (`fixed`) |
| `env/` (mise-compiled 3.12.15) | 8.6.16, Arch's | `xft` | 267 |
| System Python 3.14.7 | 8.6.16, Arch's | `xft` | 267 |

uv's 3.12 has the same Tk problem that made 2026-10-06 compile Python.
`tray.py` and `overlay.py`, however, import only the stdlib and tkinter,
so any Python 3 runs them. Only the server needs 3.12.

**What changed:**
- **`paths.GUI_PYTHON` is `/usr/bin/python3` on Linux** and the venv's
  `python.exe` on Windows, as before. It is not `python3` from PATH: under
  systemd here, PATH puts mise's shims ahead of `/usr/bin`.
- **Everything that starts a window uses it:**
  - `kokoroctl settings` and `captions`;
  - `tray.py`'s strip restart;
  - the `kokoro-overlay` unit;
  - the desktop entry.
- **`kokoroctl settings` sends the panel's output to `tray.err`** in the
  state folder. Before, it went to `/dev/null`, which would have hidden a
  missing tkinter.
- **`install-desktop.sh` refuses to install without a system tkinter.**
  - Arch: `tk`, already in the README's pacman line.
  - Fedora: `python3-tkinter`, already in the dnf line.

**Verified on the Omarchy desktop:**
- `kokoroctl captions on` started the strip as `/usr/bin/python3.14`.
  It stayed up with an empty `overlay.err`, and `kokoroctl status`
  reported `captions: true`.
- `kokoroctl settings` opened the panel as `/usr/bin/python3`.
- Tk reports the same screen under both interpreters (4480×1440, the two
  monitors' bounding box) and the same scaling (1.334).

**Supersedes:** the 2026-10-06 reason for compiling Python. The venv's Tk
no longer matters, so a prebuilt 3.12 should run the server. The uv setup
(step 3b/3c) will be the test of that.

### FIXED 2026-10-17: under Hyprland the settings panel opened off-screen on a two-monitor desk

**Found while verifying step 3a.** This desktop has two monitors: DP-2
(1920×1080 at 0,0) and DP-3 (2560×1440 at 1920,0).
- **`kokoroctl settings` opened the panel at x=-594.** It was 568 px wide,
  so it sat wholly left of DP-2 and could not be seen.
- **It predates 3a.** The venv's Python put it at the same `[-594, 480]`.

**Cause.** After mapping, `tray.py` positioned the panel itself, at
`winfo_screenwidth()/2 - width/2` across and `winfo_screenheight()/3`
down. Under Xwayland, Tk's screen is the bounding box of both monitors
(4480×1440), so it asked for `+1956+480`. The window rule had already
floated the window on the focused monitor, and Hyprland then placed it at
x=-594.

**Test.** A bare Tk window with the panel's title and size:
- with that call, it landed at `[-604, 480]`;
- without it, it landed at `[676, 101]`, centred in DP-2's work area by the
  `center` rule.

**Fix.** Skip the call when `HYPRLAND_INSTANCE_SIGNATURE` is set. Both the
systemd user environment and the bar shell's environment carry it. GNOME
and Windows keep the call.

**After the fix:**
- the panel opened at `[2926, 281]`, centred on DP-3, which had focus by
  then;
- a screenshot showed Xft-rendered text on the system Python.

**Seen in the same screenshot:** the output device's default entry said
"Default (follow Windows)" on Linux too.
- Fixed the same day: Linux now says "System default".
- It is PortAudio's ALSA `default` device, so it plays to the sound
  server's default output.
- Whether it follows a change of that default while playing is not
  measured, so the label does not claim it.
- Measured 2026-10-18: it does follow, idle and mid-read. See "voice and
  speed in the Omarchy widget" below.

### DEPLOYED 2026-10-17: v0.2.0 skips what the English pipeline would spell out

The decision of the language entry above, option (c), built and measured.
`skip_unreadable()` in `sanitize()` replaces the Arabic-only regex.

**Measured first.** misaki's English G2P was run on each kind of
character, without the model:
- **Read as spelling or noise:**
  - words in Greek, Cyrillic, Hebrew or Thai come out as letter names;
  - kana and Han come out as "Japanese letter" and "Chinese letter";
  - Korean and Hindi come out with eSpeak's `(kɔ)` and `(hi)…(An-us)`
    markers spoken;
  - so does some punctuation: `।` "danda", `॥`, `־` "hebrew makaf", and
    the Armenian full stop.
- **Read well:**
  - a lone Greek letter: "alpha", "pie", "delta-t", "mew";
  - accented Latin, ß, Æø and fullwidth Latin;
  - styled maths letters (𝗯𝗼𝗹𝗱) and ligatures (ﬁ);
  - letter-like symbols (Ω, ℓ, the Kelvin sign);
  - © ™ °C € ½ x²;
  - Arabic-Indic digits, read as numbers.
- **Silent:** Arabic punctuation, and all CJK and fullwidth punctuation.
- **Read as names: emoji** ("red heart", "grinning face"). They are not a
  script, so they are left alone pending a decision.

**The rule:**
- **Letters of every script but Latin are dropped,** with their combining
  marks.
  - Latin is judged on the NFKC form, so 𝗯𝗼𝗹𝗱, ﬁ and ＡＢＣ stay. The
    spacing modifiers U+02B0–02FF count as Latin.
  - **A lone Greek letter stays;** Greek words go.
- **Punctuation of a script that was dropped goes too,** matched on the
  first word of its Unicode name.
- **CJK and fullwidth punctuation always goes.** It is silent, but would be
  left as chunks of nothing.
- **`split_atoms()` drops atoms of bare punctuation.** All-Cyrillic text
  uses ASCII commas and would otherwise leave `,`. Symbols such as ©, € and
  emoji still count as readable.

**Measured after:**
- every all-foreign sample comes out as 0 atoms: Greek, Cyrillic, Hebrew,
  Thai, Korean, Japanese, Chinese, Hindi with dandas, Arabic;
- mixed text keeps its English: "Tokyo (東京) is the capital." → "Tokyo is
  the capital.";
- the 25 test cases with nothing to drop give identical phonemes before
  and after: Latin, symbols, lone Greek letters, digits and silent
  punctuation;
- 2.2 ms for 53 KB of text.

**Behaviour:**
- `POST /speak` returns `atoms`. At 0 the server logs `nothing readable in
  N chars -- skipped` and plays nothing.
- A new request still stops the current read.
- `read_aloud.sh` notifies "Nothing it can read". Tested end to end through
  the clipboard path, with the clipboard restored afterwards.
- AutoHotkey ignores the reply, so Windows stays silent.

**Accepted edge cases:**
- A danda or maqaf with no letters of its script around it is still read.
- ℏ is read as "letter 210F": its NFKC form is Latin.
- Seen in passing, both already the case before this change:
  - `donʼt` written with U+02BC is spelled out;
  - a zero-width space adds a stray phoneme.

**Emoji: decided the same day to skip them,** with no setting.
`skip_emoji()` runs after `skip_unreadable()`. Python has no Emoji
property, so it drops by range:
- the emoji blocks: U+1F000–1FAFF, Misc Symbols, Dingbats, and
  U+2B00–2BFF;
- the emoji scattered elsewhere (⌚ ⏰ ▶ ‼ ⁉ …);
- any other non-ASCII symbol followed by U+FE0F.

© ® ™ are exempt from that last rule, so "©️" stays "©". The leftovers go
too:
- U+FE0F, the keycap frame and flag tags are removed outright, so "1️⃣"
  reads "one";
- U+200D becomes a space, which is how misaki already read it. Removing it
  joined "and‍joiner" into one word, a regression this check caught.

Against the committed `sanitize()`, 13 of 53 cases change: the 11 emoji
cases (one sentence appears twice) and the joiner case. "π ≈ 3.14 and x² ½
°C €5 © ™" is unchanged.

### BUILT 2026-10-17: `pyproject.toml` + `uv.lock` (plugin packaging, step 3b)

**The tool.** uv 0.12.24: the version Fedora 44 ships, verified against
Astral's published SHA-256. 0.13.x was under ten days old. Python is
CPython 3.12.15 from uv (python-build-standalone):
- installed with `--install-dir ~/.local/share/kokoro-read-aloud/python
  --no-bin`, so nothing went to `~/.local/bin` (checked);
- found by uv through `UV_PYTHON_PREFERENCE=only-managed` with downloads
  off.

**Variants.** Two extras that conflict with each other, `cpu` and `cuda`.
Each maps torch to PyTorch's own index (`whl/cpu`, `whl/cu126`):
- CPU: `torch 2.13.0+cpu`, with no NVIDIA or CUDA package;
- CUDA: `torch 2.13.0+cu126` plus 18 NVIDIA/CUDA packages, the set
  `requirements-cuda.txt` installs.

Both variants are resolved for Linux x86_64 and Windows AMD64; the
`environments` setting excludes macOS and ARM. **Trap:** kokoro itself
requires torch, so a bare `uv sync` installs a PyPI torch (2.9.1 on Linux,
2.14.1 on Windows). uv rejects a CPU-index fallback for that case
("conflicting indexes for package torch"). So setup always passes an
extra, and `pyproject.toml` says so.

**Reproducing `env/`.** Left free, the lock differed from the measured
venv on 13 packages:
- notably `huggingface-hub` 1.33.0 → 2.2.0, a major version;
- and `transformers` 5.18.0 → 5.20.1.

`exclude-newer` set to the venv's build date was worse. uv took the newest
hub from before that date (2.1.1) and dropped transformers to 4.12.2 to
satisfy it. Instead, the 13 are held at the venv's versions in
`constraint-dependencies`. The Linux CUDA export now equals
`pip freeze` of `env/`: **115/115 packages, same versions.**

**Install.** `uv sync --frozen --extra cuda --compile-bytecode` into
`~/.local/share/kokoro-read-aloud/venv` took 69 s.
- `--compile-bytecode` is required, because the server writes none.
- Real disk use:
  - `du` says venv 6.6 GB plus uv cache 6.4 GB, but on btrfs uv reflinks
    from its cache; `btrfs filesystem du` shows 5.05 GiB shared;
  - so the real total is about 5.3 GiB, plus 111 MB for the Python.
- **For step 3c:** give uv its own cache inside the data folder, so
  uninstall can remove it without touching other uv projects.

**Same behaviour as `env/`.** The engine was run in both venvs with the
torch seed fixed. The audio of an American and a British sentence was
**bit-identical**, and so was the uv venv against itself.

Unseeded, two runs differ by up to 0.23 in sample value, run to run. That
is the vocoder's random noise, not the environment, so audio comparisons
need a seed.

**The CPU variant, installed as well.** `uv sync --frozen --extra cpu
--compile-bytecode` went into a throwaway venv:
- 96 packages in 10 s, with no NVIDIA package;
- 1.4 GB on disk, against 6.6 GB for CUDA.

It ran in the no-network namespace with `CUDA_VISIBLE_DEVICES=` empty:
- `torch 2.13.0+cpu` on the `cpu` device, model loaded by path in 3.2 s;
- a 3.8 s sentence synthesized at 3.4x realtime, with word timestamps.

The throwaway venv was deleted afterwards.

### DEPLOYED 2026-10-17: `kokoroctl setup` (plugin packaging, step 3c)

`linux/kokoro_setup.py` (stdlib, system Python) runs five steps. Each
writes `setup.json` in the state folder, which `kokoroctl status` returns
as `setup`, next to an `installed` flag. Steps:

1. **System packages.** Checks Tk for `/usr/bin/python3`, PortAudio,
   wl-paste, jq, curl, notify-send and a systemd user session; on GNOME,
   python-xlib too. Setup cannot install anything (no root), so it prints
   the one `pacman` or `dnf` command for whatever is missing. It also
   checks free space before a first install: 8 GiB for CUDA, 3 GiB for CPU.
2. **uv.** The system's uv if it is at least 0.12.10, else 0.12.24 from
   GitHub into `bin/`, checked against a SHA-256 pinned in the code.
   - Only the binary is read out of the tarball, under a name we choose.
   - 0.12.10 is the floor because it is what Arch ships: its `uv lock
     --locked` passes on this lock, and its `uv sync --frozen --extra cpu`
     installed exactly the lock's 96 CPU packages.
3. **Python and packages.** `uv python install 3.12 --no-bin`, then
   `uv sync --frozen --extra cuda|cpu --compile-bytecode`.
   - CUDA when `nvidia-smi -L` works, otherwise CPU; `--cpu` and `--cuda`
     override.
   - Every uv call gets its own cache (`UV_CACHE_DIR`), its own Python
     folder, the venv path, only-managed Pythons and `UV_NO_CONFIG`, so a
     user's `uv.toml` cannot change what is installed.
   - Progress is completed MiB over announced MiB. uv announces every
     large download before the first one finishes.
   - **Then it checks the torch build that actually came out:** `+cu126` or
     `+cpu`, and with CUDA, whether it sees the GPU.
4. **Model.** `model_files.verify()`, then `fetch` for anything missing or
   wrong.
5. **Services.** The existing installers: systemd units, launcher entry,
   and the Hyprland hotkeys under Hyprland. A server that was already
   running is restarted, because it still has the old Python. Then setup
   waits for `/config`. On GNOME it prints the hotkey commands to bind.

The unit template takes `@PYTHON@`. `paths.SERVER_PYTHON` and both
installers choose setup's venv, or else a hand-made `env/`.

**Verified on the Omarchy desktop:**
- **The repair run took 9.2 s.** It downloaded uv, kept Python and the 115
  packages, and verified the model. It moved the server unit to
  `~/.local/share/kokoro-read-aloud/venv`. The server's executable is now
  the uv-managed Python 3.12.15, loading the model by path.
- **Zero writes to the code folder.** `inotifywait -m -r`, the shell's own
  mechanism, watched the repo through the whole run and saw nothing.
- **Failure, then repair.** One voice moved away and HTTPS sent through a
  dead proxy:
  - setup stopped at step 4 with "could not download the model from
    huggingface.co (… Connection refused). Check the connection, then run
    setup again";
  - status showed `failed` and `installed: false`;
  - the running server was untouched.

  The next run fetched only the missing file.
- **`--background`:**
  - runs as the transient unit `kokoro-setup`;
  - a second call answers "setup is already running";
  - status reported steps 3 → 4 → 5 → done;
  - systemd collected the unit, and the log went to `setup.log`.

**Not done by setup:** binding GNOME shortcuts (it prints them), and
installing the bar widget, which `omarchy plugin add` does (step 3d).

### DEPLOYED 2026-10-17: `kokoroctl uninstall`, and a full uninstall → setup round trip

`kokoroctl uninstall [--yes] [--purge]` undoes setup, in this order:
1. Stops a running setup, then disables and stops the server and the
   caption strip.
2. Removes the unit files, but only ones whose text contains "Kokoro
   read-aloud", and the CPU-mode drop-in. Then `daemon-reload`.
3. Ends any server, caption strip or panel process started from this code
   folder.
4. Removes the launcher entry.
5. Removes `kokoro.lua` and what `install-hyprland.sh` added to
   `hyprland.lua`, after backing that file up, then reloads Hyprland.
6. Deletes the data folder (venv, Python, model, uv and its cache) and
   the state folder (logs, calibration).

**Settings are kept** unless you answer yes, or pass `--purge`. It asks
before doing anything; without a terminal it needs `--yes`. **Never
touched:** the code folder, and the shared Hugging Face cache, which it
only reports.

**`kokoroctl status` no longer runs `paths.prepare()`.** The widget polls
it, so it would have recreated the folders right after an uninstall.

**Removing the Hyprland lines.** They are matched as whole lines: the
comment, the `dofile` line, and the blank line before them if it is still
there. Tested in a sandbox (`XDG_CONFIG_HOME` pointing at a copy) on three
layouts, each restored byte for byte:
- the installer's own output;
- the user's own lines after the block;
- the blank line removed by hand.

The first version replaced an optional newline with `\n`. It returned one
byte too many, and with the blank line removed it would have joined two of
the user's lines.

**Round trip on the Omarchy desktop:**
- **`uninstall --yes`, 1.4 s.**
  - Units, processes and port 5111 were gone; Hyprland reported no config
    errors.
  - `hyprland.lua` differed only by the three Kokoro lines.
  - Data and state were gone; `settings.json` was unchanged
    (SHA-256 checked).
  - The code folder saw zero inotify events.
- **Fresh `setup`, 1 min 46 s.**
  - It downloaded uv, Python, and 3,523 MiB of CUDA packages
    ("Prepared 115 packages in 58.02s") into its own cache, then the
    326 MiB model.
  - The server was back on the new venv with the user's settings.
  - Zero inotify events again.
- **Disk use:** `btrfs filesystem du` reports the data folder as 13.15 GiB
  in total but 4.74 GiB shared, about 5.4 GiB on disk. uv reflinks the
  venv from its own cache.

**Correction to a check made during the round trip.** "No hotkeys bound"
had been checked with `hyprctl binds -j | grep read_aloud`. That could
never match: Lua binds list as dispatcher `__lua` with an index. Re-checked
by bind description against the live Hyprland:
- three "…aloud" binds before;
- none after `_unhook_hyprland`, with no config errors;
- three again after `install-hyprland.sh`.

**Hugging Face cache layout.** huggingface_hub 1.33 keeps a model's files
as symlinks, from both `snapshots/` and `blobs/`, into a shared
`hub/blobs/`. A size that follows the links must count each file once.
Kokoro's entry is 315 MiB, and the server no longer reads it.

**What a round trip changes in `hyprland.lua`.** The Kokoro block comes
back at the end of the file. When the user had added lines after it, the
content is the same in a different order. For the test, the original file
was restored and the three backups the test made were deleted.

### FIXED 2026-10-17: `requirements.txt` installs a CPU torch on Linux too

PyPI's torch 2.13.0 for Linux is a CUDA 13 build: it pulled in the CUDA 13
libraries, about 6 GB. So `requirements.txt`, the "CPU install", was not
one on Linux. It now takes `torch==2.13.0+cpu` from
`download.pytorch.org/whl/cpu`, as `requirements-cuda.txt` does with
cu126. That index has the cp312 wheel for Linux x86_64 and for Windows.

**Checked** with `pip install --dry-run --report` in a throwaway 3.12 venv:
98 packages, `torch 2.13.0+cpu`, and no NVIDIA or CUDA package.

**Open.** pip resolves indirect dependencies freely. It picks
huggingface-hub 2.2.0, transformers 5.20.1, tokenizers 0.23.3 and pydantic
2.14.1, where the measured venv has 1.33.0, 5.18.0, 0.23.2 and 2.13.5.
`uv.lock` holds the measured set.

The lock's pins cannot simply be copied into `requirements-base.txt`:
`cuda-bindings` exists only for Linux CUDA. The fix is the uv-based Windows
setup planned after v0.2.0, or a few platform-neutral pins.

### FIXED 2026-10-17: the pip files are exported from `uv.lock`, pinned and hash-checked

This closes the "Open" item above. `tools/export-requirements.sh` writes
`requirements.txt` (`--extra cpu`) and `requirements-cuda.txt`
(`--extra cuda`) with `uv export`. Every package carries its locked version
and SHA-256, so pip runs in hash-checking mode. `requirements-base.txt` is
gone. Each line keeps its platform marker, so the same file is valid on
Linux and Windows.

**Two traps found by testing:**
1. **The PyTorch index line.** `uv export --emit-index-url` writes only
   PyPI's URL: `pyproject.toml` ties the PyTorch index to torch alone,
   which a requirements file cannot express. So the script writes both
   index lines itself.
2. **Their order.** In a requirements file `--index-url` *replaces* the
   index list, including an `--extra-index-url` read before it. With PyPI's
   line second, pip saw only PyPI and failed: "No matching distribution
   found for torch==2.13.0+cpu". PyPI's line now comes first.

**Checks:**
- **pip on Linux.** `pip install --dry-run --report` in a throwaway 3.12
  venv resolved exactly the lock's set:
  - CPU: 96 packages, `torch 2.13.0+cpu`;
  - CUDA: 115 packages, `torch 2.13.0+cu126`;
  - `huggingface-hub` 1.33.0 in both, with no hash errors.

  The PyTorch index also hosts other packages, but hash-checking kept pip
  on the locked files.
- **Windows, simulated.** The lines that apply to Windows were extracted
  and resolved with `uv pip compile --python-platform x86_64-pc-windows-msvc`:
  99 pins per file, all resolved as Windows packages, at identical
  versions.
  - The simulation needs the markers stripped. Every line says
    `platform_machine == 'AMD64'`, which is what CPython reports on real
    64-bit Windows, and with the markers left in uv's simulated platform
    resolved nothing.
- **Torch hashes.** The SHA-256 that `download.pytorch.org` lists for the
  `win_amd64` wheels of `2.13.0+cpu` and `2.13.0+cu126` is in the
  respective file.

**Not tested:** an actual install on Windows.

### DEPLOYED 2026-10-17: the repo is the Omarchy plugin, with a first-run "Set up" view (step 3d)

**The plugin layout:**
- `manifest.json` moved from `linux/omarchy/` to the repo root, now
  version 0.2.0, with entry point `linux/omarchy/Panel.qml`. `omarchy
  plugin validate .` passes on the working tree:
  - subfolder entry points are allowed;
  - the repo holds no symlinks now that `env/` is gone.
- `Paths.js` is gone. The shell builds an entry point's URL as
  `file://<plugin folder>/<entryPoint>` (`PluginRegistry.entryPointUrl`),
  so `Service.qml` finds the CLI with `Qt.resolvedUrl("../kokoroctl")`.
- `linux/install-omarchy.sh` is now a developer deploy. It copies the
  working tree's tracked and new, non-ignored files into the plugin folder,
  validates them in a staging folder and swaps them in. Users run
  `omarchy plugin add`.

**The first-run view.** `Service.qml` reads `installed` and `setup` from
`kokoroctl status`. While `installed` is false, or a setup is running,
the panel shows a setup column instead of the usual one. It has three
states:
- **Not set up:** what gets installed and where, the size for the GPU that
  was found, and **Set up**. The sizes are measured: CUDA is 3,524 MiB of
  packages, matching uv's announced 3,523, plus the model, Python and uv,
  about 3.9 GB in all; CPU is about 0.7 GB.
- **Running:** the step's title, one bar for the whole run (finished steps
  plus the current step's fraction), and uv's or the model's latest line.
- **Failed:** the error in the urgent colour, **Try again**, and **Copy
  install command** when the error names a `pacman` or `dnf` command.

**Behaviour around it:**
- While set-up is needed, a right-click opens the panel instead of toggling
  the model, and Enter starts setup.
- IPC `setup` calls the same `runSetup()` as the button.
- A setup killed mid-run left `setup.json` saying "running" for good. It is
  now reported as interrupted once nobody holds `setup.lock` and the file
  has been quiet for 15 s.
- A background setup sends a desktop notification when it ends, success or
  failure.
- `kokoroctl log setup` opens the setup log.

**Verified on the Omarchy desktop:**
- **Install:** the widget deployed into the new layout loaded with no QML
  errors.
- **Not-set-up and running views:** with the model folder moved aside,
  the panel showed the not-set-up view. IPC `setup` then ran the whole
  install; frames showed "SETTING UP · STEP 4 OF 5", "Downloading the
  model" and "kokoro-v1_0.pth: 109 of 326 MiB". It ended `done` with
  `installed: true`.
- **Failed view:** shown from a staged `setup.json` with a missing-packages
  error. The regex extracts `sudo pacman -S --needed tk portaudio` and
  `sudo dnf install jq`, and nothing from a network error.
- **The panel sometimes closed during a run, and setup is not the cause.**
  - With the panel open, `systemctl daemon-reload`,
    `update-desktop-database`, `hyprctl reload`, each probe of step 1 and
    `uv sync` each left it open.
  - So did 20 fake progress updates, in two runs.
  - A control run, with no setup at all, closed after 0.6 s. The user was
    at the machine, and the panel closes on outside input like any
    first-party one.

  The notification covers the case where nobody is watching the panel.

**Side effect, and the fix for development.** Setup started from the
widget runs the plugin folder's `kokoroctl`, so it points the units and
hotkeys at the plugin folder. That is right for users. On this desktop
`linux/kokoroctl setup` from the repo pointed them back.

### DOCUMENTED 2026-10-17: install, update and remove instructions in the README (step 3e)

The README's Install section now follows the setup path.

**Omarchy:**
- `sudo pacman -S --needed tk portaudio wl-clipboard jq curl libnotify`;
- then `omarchy plugin add <repo> --enable`;
- then **Set up** in the bar, or `kokoroctl setup` from the plugin folder.

`base-devel`, mise and the compiled Python are gone.

**Fedora:** the dnf line, `git clone`, `linux/kokoroctl setup`, and the
GNOME shortcuts by hand. The dnf line drops `python3.12*` and `espeak-ng`;
§7 showed misaki never used the system eSpeak. The README says plainly
that setup has not run on Fedora yet.

A shared **"What setup does"** section gives:
- the five steps;
- download and disk sizes: NVIDIA about 3.9 GB to download and 7 GB on
  disk, CPU about 0.7 GB and 2 GB;
- the measured 1 min 46 s fresh NVIDIA install;
- the three XDG folders.

**Windows keeps pip.** The notes that apply only to pip moved there: Python
3.12 exactly, one requirements file, and `model_files.py fetch` for offline
use (untested on Windows).

**New sections:**
- **Updating** per platform. On Omarchy it is `omarchy plugin update`, then
  `omarchy restart shell` (the shell caches compiled QML), then `kokoroctl
  setup` (new packages and a server restart).
- **Removing** per platform:
  - Omarchy: `kokoroctl uninstall`, then `omarchy plugin remove`.
  - Windows: `hf cache rm model/hexgrad/Kokoro-82M` first. Deleting the
    model's folder in the HF cache would leave the data behind in the
    shared `hub/blobs/`.

**Credits:**
- added uv (MIT or Apache-2.0) and CPython from python-build-standalone
  (PSF-2.0 plus its bundled libraries; the build scripts themselves are
  MPL-2.0);
- PyTorch comes from its own index;
- `en_core_web_sm` comes from spaCy's GitHub releases.

**Checked:**
- all 11 in-page anchor links resolve;
- the setup notification the README promises was observed on D-Bus: app
  "Kokoro read aloud", summary "Kokoro is ready";
- `omarchy plugin add` from a local clone of the repo was tested in step
  3d. The GitHub URL in the README works once `main` is pushed.

### TESTED 2026-10-18: clean install as a fresh user, from the GitHub URL (step 4)

**Method.** A root script run through `pkexec`:
- **The user.** It created a fresh user, `kokorotest`. `useradd -m`
  copies Omarchy's `/etc/skel`, so the user had the Hypr config and web
  apps, like a new Omarchy account. Linger gave it a systemd user manager.
- **The environment.** It ran the README's Omarchy lines in order, with
  `env -i`: only `HOME`, `PATH=/usr/local/bin:/usr/bin`, `XDG_RUNTIME_DIR`
  and the D-Bus address. No session variables, no mise.
- **The measurement.** Setup ran as a transient system unit with
  `IPAccounting=yes`, so the journal records its traffic.
- **The end.** The README's remove steps, then `userdel -r`.
- **This desktop's server was off** for the whole run. Every user shares
  port 5111, so setup's `/config` check would have reached that server
  instead.

**Results:**
- **README line 1 (pacman).** All six packages were already installed here.
  On a fresh Omarchy only **`tk`** would be missing: it is in no Omarchy
  package list, and was installed here by hand on 2026-10-06. PortAudio
  comes in with xournalpp, curl with git, and libnotify with several base
  apps.
- **README line 2 (`omarchy plugin add <GitHub URL> --enable`).**
  - **The trust prompt.** Without a terminal it refuses. Omarchy warns that
    plugins run unsandboxed inside the shell and asks for confirmation
    (`--yes`); a person in a terminal answers it, then a gum prompt for
    the bar section.
  - The README did not mention either prompt, and now does.
  - The clone took 1.3 s and was 1.7 MB, history included.
  - Enabling failed only because the test user had no shell session
    (`OMARCHY_PATH` unset).
- **Setup, the terminal route: success, on the CUDA variant.** From the
  journal: **31 min 31.6 s of wall time, 1 min 23 s CPU, 3.8 GiB received**
  (about 4.1 GB), 49 MiB sent.
  - uv: "Prepared 115 packages in 30m 43s". The line ran at about 2 MB/s
    that day; on 2026-10-17 the same install took 1 min 46 s.
  - The server came up enabled and active, loaded the model by path, and
    warmed up on CUDA in 1129 ms, holding 768 MiB of VRAM. Status said
    `installed: true`.
  - The plugin folder's `git status` was clean.
  - Disk: 13.15 GiB in total, 4.68 GiB shared, as in the 3c round trip.
- **Remove.** `kokoroctl uninstall` (answered y, then Enter) removed:
  - the units;
  - the launcher entry;
  - the data and state folders.

  **It kept an empty `~/.config/kokoro-read-aloud`, reported as "your
  settings"; fixed.** `omarchy plugin remove` failed only for the missing
  session. A 108 KB `~/.cache` was not inspected before the user was
  deleted.
- **Cleanup.** The user and their home are gone.

**The widget half, in the real session:**
- **Reinstalled from GitHub.** The widget was removed and re-added from the
  GitHub URL (origin GitHub, `0042ef8`) and put back after the tray.
- **Not-set-up state.** With the model folder hidden, IPC `status` said "not
  set up yet: click to set up".
- **Setup through the widget.** IPC `setup`, the button's `runSetup()`, went
  through steps 3 (packages present), 4 (the model, 31 s) and 5, and was
  done in 40 s. The server ran from the plugin folder;
  `linux/kokoroctl setup` from the repo pointed it back.
- **Two mistakes, recorded so they are not repeated:**
  - a `wtype` Enter meant for the panel went to the user's browser, because
    the panel had not opened. Send synthetic keys only after confirming the
    panel's layer, and not at all while the user is at the machine;
  - a panel screenshot caught the browser instead, because the panel had
    already been dismissed. It was deleted.

**Where a stranger stumbles:**
1. The trust and section prompts of `omarchy plugin add`. README updated.
2. Install time on a slow line. The README now gives both measurements, and
   both it and the widget say "about 4 GB", not 3.9.
3. **The terminal route's path is long:**
   `~/.config/omarchy/plugins/io.github.sayed-qutob-work.kokoro-read-aloud/linux/kokoroctl`.
   **Done the same day:**
   - setup's step 5 makes `~/.local/bin/kokoroctl`, a symlink to the code
     folder's `linux/kokoroctl`. kokoroctl finds its repo by `realpath`, so
     the link works;
   - it replaces only a link that already points at a `linux/kokoroctl`,
     dangling or not, and leaves anything else there alone;
   - uninstall removes it on the same terms.

   Tested on four cases: fresh, again, a foreign file, and a dangling link.
   Only the first-run commands in the README still need the long path.
4. The empty settings folder after uninstall. Fixed.
5. `tk` is missing on a fresh Omarchy. The README's pacman line covers it.

### DEPLOYED 2026-10-18: the setup view offers both builds, and the CPU build is respected afterwards

On an NVIDIA machine the first-run view now offers two buttons:
- **GPU build · about 4 GB**, the default, which Enter picks;
- **CPU build · about 0.7 GB.**

Each has a note: first sound about 0.1 s against 0.4 s (the RTX 4060 Ti
/ i5-12400F rows of 2026-10-07), the disk size, and for the CPU build
that it cannot use the GPU and that a slower CPU may need a lower reading
speed. Without NVIDIA only the CPU build is offered. Arrow keys move
between them.

**The sizes:**
- **CPU download, 0.74 GB.** The lock's wheel sizes, the torch wheels'
  `Content-Length` (the PyTorch index gives no size: 805 MiB for cu126,
  183 MiB for cpu), uv 16.5 MiB, Python 32.7 MiB and the model 326 MiB.
- **That method checked against a real download.** The same sum for CUDA
  gives 3.82 GiB, and the fresh-user install received 3.8 GiB.
- **CPU disk, about 2 GB.** In a sandbox (XDG folders pointed at a
  throwaway folder, steps 1–4 only) `setup --cpu` installed `torch
  2.13.0+cpu` and 96 packages in 49 s. That is 2.9 GB of files, which
  btrfs stores in about 1.3 GiB, or about 1.9 GB where the cache is
  hard-linked.

**Why the CPU build needs handling afterwards.** On an NVIDIA machine, the
panel's GPU mode would have restarted a CPU-only torch and waited 90 s for
a GPU that never came. So:
- `kokoroctl status` reports `build`, read from the venv's
  `torch/version.py` (`cuda = '12.6'` or `None`) without importing torch;
- the panel greys out GPU on the CPU build, with a tooltip naming
  `kokoroctl setup --cuda`, and right-click "on" picks the CPU;
- `kokoroctl gpu` refuses there, with the same message.

Tested on fake `version.py` files for both builds, a missing venv, and
the sandbox's real CPU venv. The QML loaded without errors, but nobody has
looked at the view yet: no screenshots while the user is at the machine.

### DEPLOYED 2026-10-18: voice and speed in the Omarchy widget; the settings rules are shared with the Tk panel

The widget's read-only Voice / Speed / Output lines are now controls:
- a voice list;
- a speed slider with a ▶ sample button;
- the Output line.

The "Settings" action is renamed "More settings" and still opens the Tk
panel, which keeps everything else and stays the only UI on Windows.

**Measured first: the output follows Omarchy's audio panel.** That panel
sets Quickshell's `Pipewire.preferredDefaultAudioSink`, PipeWire's
configured default sink. `pactl set-default-sink` sets the same default,
so the test used it with two null sinks (`module-null-sink`).
Kokoro's stream is `alsa_playback.python3.12`, opened once at startup on
PortAudio's ALSA `default`.
- **Idle:** the stream moved to the new default.
- **Mid-read:** it moved too, `/now`'s cursor kept advancing through the
  switch, and `server.log` showed no error.

So the Output line says "System default (set in Omarchy's audio panel)",
and picking one specific device stays in the Tk panel. With a device set
there, the line names it, "(chosen in More settings)".

**The split: Python decides, QML draws.**
- **`kokoro_settings.py` (new, stdlib, no Tk)** holds what `tray.py` had
  inline:
  - the voices, `DEFAULTS`, the speed range;
  - `load_settings`/`save_settings`;
  - `split` (effective speed → model + playback, model capped at 1.3);
  - `sustain_ceiling`/`sustain_level`.
- **`tray.py` imports it.** No behaviour change: old (`HEAD`) against new
  `tray.py` on 320 cases (split, the warning texts, the sustain line, load
  and save, the log lines) gave 0 mismatches. The one intended difference:
  **`am_santa` was missing from the Tk list** and is now in it.
  `model_files.py` already shipped its voice file, and a sample read with
  it plays.
- **`kokoroctl` gets three commands for the widget:**
  - `settings --json`: voice, speed, the voice catalog, the speed range,
    `sustain {rt, ceiling, level}` and `output`. The values are live when
    the server runs and saved when it does not. `rt` is reported only when
    `rt_known`, never the 2.0 boot seed.
  - `set voice=NAME speed=X [--no-save]` validates the values, POSTs
    `/config` if the server is up and saves through `kokoro_settings`. It
    splits the speed the Tk way, keeping the current `model_speed`. A wrong
    voice, a non-number or another key exits 2 with a message. Speed is
    clamped to 0.8–3.0.
  - `sample` reads the Tk panel's sample sentence.
- **The widget** (`Service.qml`, `Panel.qml`) runs one `set` at a time.
  Requests made meanwhile merge into one pending request: the newest value
  per key, and it saves if any of them would. Tested in node on six
  sequences (drag steps, drag then release, release then a new drag,
  voice + drag in both orders, two voices).

**Rules the user chose:** changes apply and save at once. The slider
applies live while dragging (`--no-save`) and saves on release.

**Voices: all 28, grouped American / British × female / male.** ★ =
graded B- or better in Kokoro's `VOICES.md` at `f3ff357`: af_heart (A),
af_bella (A-), af_nicole (B-) and bf_emma (B-). No male voice reaches
it, the best are C+. All 28 grades were checked against that file.
Added the same day at the user's request: the male voices with the best
male grade are labelled "best male": am_michael, am_fenrir and am_puck,
all C+. The grade is computed from the table, not hardcoded.

**Tested on the Omarchy desktop** (panel on DP-2, screenshots):
- **IPC `voice bf_emma`:** live and saved changed, and the list showed
  "British female · Emma ★".
- **A real click on the list, then on "American male · Santa":** live and
  saved became `am_santa`. A sample read with it on a null sink.
- **A slider drag with real pointer motion:**
  - while pressed, live went 2.3 → 2.23 → 2.15 → 2.08 and the saved
    `playback_speed` stayed 2.078;
  - on release it saved 1.809, which is 2.08 / 1.15.
- **Model turned off:** the rows show the saved values, ▶ is dimmed and
  the Up line is hidden. Turned back on, the panel reloads its settings by
  itself and ▶ comes back.
- **The sustain line** reads "This machine keeps up to about N×" (`model ×
  rt × 0.85`). It warns in the urgent colour when the speed is over or
  close to the limit, and says "measured during the first reads" while
  `rt` is still the seed.

**A test-harness trap.** A `hyprctl` cursor warp sends no motion event to
the client until the next real input. A drag made of warps therefore
showed no live update during the drag, only a jump at release.
`ydotool mousemove` relative steps do deliver motion. Test drags with them.

**Layout:** the panel's height cap went from 640 to 820. The ★ legend is
in the list's label, not on a line of its own.

**Not verified:**
- **The keyboard on the new rows:** Left/Right on the speed row step it by
  0.05 and save; Enter on the voice row opens the list; Enter on the speed
  row plays the sample. No synthetic keys were sent while the user was at
  the machine, so this is not in the README yet.
- **The Tk panel and the widget open at the same time.** The Tk panel loads
  `settings.json` when it opens, and its Save writes its own voice and
  speed back. The last Save wins.

### FIXED 2026-10-18: any web page could make the server speak, change its settings, and read what it was reading

**Found while writing the README's privacy section.** The server listened
only on 127.0.0.1, but a web page in any browser tab can reach 127.0.0.1
too. It accepted any request: `get_json(force=True)` parsed any content
type, nothing looked at `Origin`, `Host` or `Sec-Fetch-Site`, and
`GET /devices?refresh=1` changed state.

**Measured in a real browser.** A throwaway headless Chromium 152 ran with
its own profile and the extension loaded, driven over the DevTools protocol.
`--host-resolver-rules` mapped `evil.test` to 127.0.0.1. An ordinary page
was served at `http://evil.test:8765`, and output went to a null sink.

| Attack | What the browser sent | Before | After |
|---|---|---|---|
| 1. Cross-site "simple" POST: `fetch(..., {mode: "no-cors"})` to `/speak` and `/config` | `Origin: http://evil.test:8765`, `Sec-Fetch-Site: cross-site`, `Content-Type: text/plain;charset=UTF-8` | Started a read; changed `pause` 0.1 → 0.15 | Refused (`origin`), nothing spoken, `pause` unchanged |
| 2. POST with `application/json` (needs a CORS preflight) | `OPTIONS` with the same Origin; the POST itself never left the browser | Blocked by the browser: no `Access-Control-Allow-*` header came back | Same, and the `OPTIONS` itself is now refused too |
| 2b. Cross-origin GET `/utterance` | Same Origin, `cross-site` | Browser blocked the read (no CORS grant) | Refused before the browser even gets to decide |
| 3. DNS rebinding: the page sits at `http://evil.test:5111` and `evil.test` resolves to 127.0.0.1, so `/utterance` is same-origin | `Host: evil.test:5111`, **no Origin and no Sec-Fetch-\*** (Chromium sends those only to trustworthy URLs, and plain http to `evil.test` is not) | `200`, the text being read: `{"text":"A web page made this machine speak."}` | `403 refused: host` |
| The extension's own worker, `fetch(".../now")` | **No Origin**, `Sec-Fetch-Site: none` | 200 | 200 |

So:
- **Attack 1 is the one browsers do not stop.** A page cannot read the reply
  to a "simple" request, but it can send one anywhere.
- **Attack 2 shows the browser's own defence working.** A request a page
  could not send without asking first (a preflight) stays blocked, as long
  as the server never says yes.
- **Attack 3 gets around that defence.** Only the `Host` header still carries
  the attacker's name, so a `Sec-Fetch-Site` check alone would not catch it.

**The fix** is `_only_local_programs`, a `before_request` guard in
`tts_server.py`. It refuses, in this order:
1. a `Host` other than `127.0.0.1:5111` or `localhost:5111` (403 `host`);
2. any `Origin` that is not `chrome-extension://` or `moz-extension://`,
   which includes `null` from sandboxed pages and every preflight (403
   `origin`);
3. `Sec-Fetch-Site: cross-site` or `same-site` (403);
4. a non-GET request from an extension origin (403);
5. a POST that is not `application/json` (415). A page can send
   text/plain, form or multipart data without a preflight, but not JSON.

Also:
- **No `Access-Control-*` header is sent, anywhere, ever.** The extension
  needs none, because `host_permissions` exempt its worker from CORS.
- **`GET /devices?refresh=1` is gone:** re-scanning is POST only, and no GET
  changes state.
- **Refusals are logged:** `refused (<reason>): METHOD /path host=…
  origin=… site=… type=…` in `server.log`.

**Clients changed:** two of them sent something the guard refuses.
- `read_aloud.sh stop` POSTed with no body or type; it now sends JSON `{}`.
- The Tk panel's Rescan used `GET /devices?refresh=1`; it is now a POST.

**Every client checked against the restarted server**, on a null sink. 0
refusals in `server.log` during the run.
- **`read_aloud.sh selection`:** PRIMARY was set to a test sentence. It read.
- **`read_aloud.sh stop`:** it stopped.
- **The Omarchy widget:** the `/now` poll (QML XHR GET) worked, since its
  tooltip said "reading" during a read. Its stop (XHR POST) stopped.
- **`kokoroctl status`, `set --no-save`, `sample` and `stop`:** checked from
  both the repo and the plugin folder's copy.
- **The Tk panel's calls through `tray.api`:** GET `/config`, POST
  `/config`, POST `/devices` (27 devices) and POST `/stop`.
- **The extension:** the Chromium worker got 200 for `/now`, as in the table.
- **AutoHotkey, by reading its code:** `Post()` sends `Content-Type:
  application/json; charset=utf-8` through WinHTTP, with no Origin and no
  Sec-Fetch-\*, to `127.0.0.1:5111`. That is allowed, and so is
  `highlighter.py`'s urllib GET. Untested on Windows.

**Permanent tests: `tests/test_server.py`** (stdlib unittest, server venv,
`-B`).
- **`GuardTests`** (17) run Flask's test client against a stand-in player,
  with no model and no audio. They cover:
  - every attack above, with the exact headers Chromium sent;
  - `Origin: null`, form and multipart bodies, and `Sec-Fetch-Site` on its
    own;
  - extensions limited to reads, and "a GET changes nothing";
  - each client's own header set;
  - "no `Access-Control-Allow-Origin` on any response".
- **`LiveServerTests`** (2) send the attacks over a real socket to the
  running server. They are skipped when it is down, and carry empty text so
  that even a wrongly accepting server would stay silent.
- All 19 pass.

**Still true, by design:** any *local program* can drive the server; there
is no token. That is the same trust as any process run as you.

**Not covered:** Chrome's own Local Network Access prompt would also stop a
public site from reaching 127.0.0.1. Firefox-based browsers have no such
prompt, and the guard does not depend on it either way.

**Same day, separate commit: `POST /config` caps `model_speed` to 0.5–1.3**
(`MODEL_SPEED_MIN/MAX`), as the boot path always did. Both settings UIs
already stayed under 1.3, but a hand-made POST of 2.0 was taken as is and
made Kokoro garble (§6). Live: a POST of 2.0 now reads back 1.3. Tested by
`ConfigTests`, which brings the suite to 20.

**The widget's plugin folder** is the GitHub clone at `187236c`. Its
`tray.py` still sends `GET /devices?refresh=1`, which now lists devices
without re-scanning, until the plugin is updated after a push.

### DOCUMENTED 2026-10-18: the README restructured, details moved into `docs/` guides (step 5)

The README went from 629 to about 275 lines. It follows "cognitive funneling"
(art-of-readme; its GitHub repo is gone, read from archive.org's June 2026
copy), makeareadme.com and zoxide's layout:
1. name, one-liner, link row, three badges, demo GIF;
2. "Why this one", then the limits and a test-status table;
3. install per platform, in `<details>`, with Omarchy open;
4. usage, privacy and security, settings, update and uninstall,
   troubleshooting;
5. how it works, related projects, credits, contributing, license.

**The long material moved into seven guides:** `install.md`, `omarchy.md`,
`windows.md`, `settings.md`, `troubleshooting.md`, `how-it-works.md` and
`licenses.md`. `docs/README.md` indexes them and the engineering docs.

**Claims checked while writing,** and corrected where the old README went
too far:
- **The caption strip's current version has never run on Windows.** It was
  rebuilt on Fedora from 2026-08-18; the old "works on both platforms" was
  unverified. The docs say so.
- **Windows was last tested in mid-August 2026, around v0.1.0-beta, and
  Fedora last ran 2026-09-30.** Both are stated in the test-status table, and
  Windows is labelled "retest pending" wherever it is offered.
- **uv refuses a package whose hash differs from `uv.lock`.** Measured: a
  scratch project's lock for `six` was tampered by one hex digit, and `uv sync
  --frozen` (0.12.24) failed with "Expected … Computed …". Only then does the
  privacy section say packages are hash-checked.
- **`setup.log` holds only background runs.** That is setup from the bar, or
  with `--background`; a terminal run prints to the terminal.
- **The model_speed range and the request guard** are described as they are
  after `cbcbdca` and `c90370f`.
- **Every relative link and anchor resolves** (script), except the
  `docs/img/demo.gif` placeholder, which waits for a recording.
- **Every external link returns 200.**

**Related projects.** At least seven Omarchy tools started between August
and October 2026 read the selection or clipboard aloud with Kokoro:
- omatalk;
- Say It;
- Read Aloud (remigius-labs);
- kokoro-tts-omarchy;
- omarchy-tts;
- omarchy-speak;
- Omarchy Talks.

Several have what this project lacks: nine languages, a word-highlighting
player, AMD and Intel GPUs. Each gets one line, described from its own README.

**Still to do:**
- ~~**Record the demo GIF.**~~ Done 2026-10-20, see the entry below.
- ~~**Re-shoot `docs/img/omarchy-widget.png`.**~~ Done 2026-10-20 by the
  user: the panel at rest on the GPU, with the voice list and speed slider.
  Its alt text in `omarchy.md` describes the new shot.
- **The "latest release" badge shows "no releases"** until v0.2.0 is
  published as a GitHub Release: `v0.1.0-beta` is only a tag.

### DEPLOYED 2026-10-17: the model is pinned and loaded by path, and the server runs offline (step 3b)

**`model_files.py` pins 30 files** at revision `f3ff357…`:
- `config.json`, `kokoro-v1_0.pth` and the 28 English voices, 341,870,408
  bytes (326 MiB);
- the sizes and SHA-256 come from the Hugging Face API at that revision.

The pins were checked two ways:
- `config.json` is not in LFS, so its SHA-256 was computed from a
  download. That download hashes to the API's git object ID, `14a726ed`.
- The 7 files already in the HF cache match.

The module is stdlib only, so setup can run it on the system Python
before the venv exists.

**Download and checks:**
- `fetch` downloaded all 30 in 33.5 s. A download goes to `<name>.part`
  and is renamed only once its size and SHA-256 match.
- A file corrupted on disk at the same size is reported by `verify` and
  re-fetched on its own.
- A pin that cannot match raises an error and leaves nothing under the real
  name.
- `complete()` checks sizes only, because it runs at every server start;
  the hashes are checked when files are fetched or verified.

**The server** (`KokoroEngine`):
- **When the files are complete,** it builds one `KModel` from
  `config.json` and the `.pth` by path, and loads voices by `.pt` path.
- **`HF_HUB_OFFLINE=1`** is set before kokoro is imported, because
  huggingface_hub reads it only once.
- **Without the files,** it does what it did before: the HF cache, which
  is checked online at each start.
- **Either way, all pipelines share that one model.** `KPipeline(model=True)`
  had loaded a second copy on an American ↔ British switch.

**Verified on the Omarchy desktop:**
- **With no network at all,** in an `unshare -rn` namespace that has only
  a loopback that is down, both venvs (uv and `env/`):
  - load in 3.6–3.7 s;
  - synthesize on CUDA with word timestamps.
- **The British switch now shares the model:** torch's allocation went
  from 555 to 557 MiB, against +326 MiB before.
- **The deployed server, still on `env/`:**
  - its log shows the model's path and no Hugging Face lines (before: "You
    are sending unauthenticated requests to the HF Hub" and "Defaulting
    repo_id");
  - its only socket is the 127.0.0.1:5111 listener.

**So the start-up check measured earlier today is gone** once the files
are fetched. That check was one DNS lookup and one connection to
huggingface.co per start. The README's "Nothing leaves the machine"
was false before this and now reads "Your text never leaves the
machine".

**Windows:** `paths.DATA` is the code folder, so the files go to
`models\Kokoro-82M` (gitignored). Untested.

### TESTED 2026-10-19: Windows 11 retest, in a VM on the Omarchy desktop (CPU only)

The retest of [windows-test-checklist.md](windows-test-checklist.md), on a
fresh Windows rather than a PC that had run Kokoro before.

**Method:**
- **The VM.** `omarchy-windows-vm` (dockur/windows under KVM): Windows 11
  build 26200, 8 vCPUs of the i5-12400F, 6417 MiB of RAM, **no GPU**. The
  12400F has no integrated graphics, so passing the 4060 Ti through would
  take the host's only display.
- **Viewed over RDP** (`omarchy-windows-vm launch`, xfreerdp3 with `/sound
  /clipboard`). The web viewer on `127.0.0.1:8006` has neither sound nor
  clipboard; the first steps were run there by mistake.
- **The host's Ctrl+Alt+R/T/S** were turned off for the test (the
  `dofile` line in `~/.config/hypr/hyprland.lua` commented out). Hyprland
  takes its binds before the RDP window sees them.
- **The code:** a fresh clone from GitHub, whose `main` was `5efd1c1`
  (the commit was not recorded in the VM). Python 3.12.10, AutoHotkey v2
  and the Visual C++ runtime from winget.

**Results, by checklist item:**
- **1, install.** `requirements-cuda.txt`, the README's first line, in a VM
  with no GPU. pip's hash-checked install went through, and that torch runs
  on the CPU. The README's inline `# NVIDIA GPU` comment broke the line in
  Command Prompt, where `#` is not a comment (fixed, below).
- **3, server: failed on the fresh Windows, then passed.**
  - The first start stopped at `import torch`: `OSError: [WinError 126]
    ... torch\lib\c10.dll or one of its dependencies`, after torch's own
    warning "Microsoft Visual C++ Redistributable is not installed".
  - `winget install Microsoft.VCRedist.2015+.x64` fixed it, with no
    reinstall of the venv.
  - The earlier Windows machines already had that runtime, which games and
    many apps install; no doc listed it. Now a stated requirement.
  - Then: `warmed up in 2047ms on cpu`, `audio out: 'Remote Audio' (system
    default)`, ready. This first start loaded from the Hugging Face cache
    online, because item 2 had been skipped.
- **2, model files offline: passed, the first Windows run.** After
  `model_files.py fetch` and `verify`, the server logged `[kokoro] model:
  C:\Users\docker\kokoro-read-aloud\models\Kokoro-82M`, no Hugging Face
  line, and `warmed up in 395ms on cpu`.
- **A direct `/speak`** from `curl.exe` returned `{"atoms":1,"chars":19,
  "ok":true}` and was heard on the host through RDP's Remote Audio.
- **4, the request checks: passed.** `Ran 20 tests`, `OK`; the two
  `LiveServerTests` ran against the live server.
- **5, hotkeys: passed** (Ctrl+Alt+R in Notepad, Ctrl+Alt+T, Ctrl+Alt+S),
  as reported by the tester. The clipboard-restore check was not reported
  separately.
- **6, AutoHotkey passes the request checks: passed.** The server logged
  `POST /speak ... 200` for each press and `POST /stop ... 200`, and no
  `refused (` line came from AutoHotkey. Until now this rested on reading
  the code.
- **7, the settings panel: passed.** It measured `This machine synthesizes
  at 3.23x realtime, so it sustains about 3.16x reading speed`, showed
  `Currently playing through: Remote Audio`, and Save answered `Saved -
  these settings now survive a restart.`
- **9, the caption strip: passed, its first run on Windows.** Teleprompter
  layout with the underline look, following the voice.
- **11, in-place highlighting: reported working.** `highlighter.log` was
  not collected.
- **Not run:** 8 (the tray menu), 10 (Firefox), 12 (start at login), 13
  (uninstall), the Chromium extension. The GPU path on Windows was last
  tested in August (§8, 2026-08-11).

**Speed, in this VM** (8 vCPUs, the CUDA build of torch running on the CPU):
- **Synthesis:** 2.8–3.7x RT per chunk; the panel's measured rt was 3.23x.
  For comparison, on the same CPU: 5.2–5.3x on Linux with 12 threads
  (2026-10-07), 4.03x on the original Windows install (§4).
- **START:** 430–814 ms after the hotkey. The panel's Test took 1100 and
  1384 ms on 30-character samples (cause not examined).
- **One `GAP 163ms mid-stream`,** after a 13-character first chunk (0.8 s
  of audio): the small-first-chunk gap of CPU mode (2026-10-07).

**Found, not fixed: a terminal selection without copy-on-select reads the
old clipboard, silently.** In Windows Terminal, whose `copyOnSelect` is off
by default, Ctrl+Alt+R spoke the last copied text instead of the selection.
That is the designed terminal path (read the clipboard, never send Ctrl+C,
which interrupts there), and install.md lists copy-on-select under
"Optional extras". But nothing tells the user. Proposed: in terminals, speak
the clipboard only if it changed recently, as the VS Code path already does
(`LastClipTick`), and otherwise show a tooltip. **Fixed the same day,
better than proposed: the next entry reads the selection through UIA.**

**A tester incident, now in troubleshooting.md.** `env\Scripts\python.exe`
was emptied to 0 bytes twice ("This app can't run on your PC", then
`Access is denied.`). `doskey /history` showed why: console lines were
pasted back in with their prompt, `C:\...\kokoro-read-aloud>env\Scripts\
python.exe tts_server.py`, and cmd took the `>` as a redirection into
`python.exe`. In conhost a right-click pastes at once. `py -3.12 -m venv
--upgrade env` restores the launcher and keeps the packages.

**Docs changed from this test:**
- **README and install.md** list the Visual C++ runtime, and their Windows
  commands no longer carry `#` comments, so they run in Command Prompt as
  well as PowerShell.
- **troubleshooting.md:** `WinError 126` loading `c10.dll`, and the emptied
  `python.exe`.
- **The checklist:** item 0 installs the runtime; item 3 names the error.

### DEPLOYED 2026-10-19: terminal selections are read through UI Automation; Windows Terminal highlights in place

Measured in the same Windows 11 VM as the retest above, the same day.
Nothing below is a timing number.

**The bug.** In pure terminals Ctrl+Alt+R read the clipboard, which only
held the selection with copy-on-select on. Windows Terminal ships with it
off, and then the hotkey **silently read whatever old text was on the
clipboard**.

**The change (`read_aloud.ahk`).** For the `TERMINALS` processes,
`FocusedSelection()` asks UIA for the selection:
`GetFocusedElement` → `GetCurrentPatternAs(TextPattern)` → `GetSelection`
→ `GetText`, as raw `ComCall` vtable calls (AutoHotkey has no UIA wrapper).
If UIA gives nothing, the clipboard is used **only if it changed < 10 s
ago** (`TERM_CLIP_FRESH_MS`); otherwise a "no selection found" tooltip.
Still no ^c is ever sent there.

**Hotkey checks** (`"copyOnSelect": false`, confirmed in WT's
`settings.json`), all reported passing by the user:

| Check | Result |
|---|---|
| Copy "OLD CLIPBOARD TEXT", wait 15 s, select one WT line, Ctrl+Alt+R | reads the line, not the clipboard |
| Several lines in WT | all read |
| `ping -t`, click to clear the selection, Ctrl+Alt+R | tooltip, nothing read, ping keeps running |
| Notepad selection | read; clipboard restored (unchanged path) |
| conhost.exe | reported passing; whether via UIA or the tooltip was not recorded |

**The surprise: the highlighter worked in Windows Terminal.** §6 said
in-place terminal highlighting was impossible, but that was proven only on
xterm.js (VS Code), whose accessible text sits off-screen. Windows
Terminal's `TermControl` is a different implementation. Probed with UIA
(`GetVisibleRanges` → per-line/word `GetBoundingRectangles`), window at
`x=-7..1267 y=0..678`:

- lines at `x=9`, `y=49, 68, …` (19 px rows), all inside the window;
- the word `Windows ` at `(9, 49, 72×19)` = 8 cells of 9 px.

**The highlighter log** (`KOKORO_HL_DEBUG` on, 6 reads, utt 40–45):

- every read anchored on `cand[0] … who=WindowsTerminal.exe [TermControl]`,
  `route=focus`, on try #1, ≤ 0.05 s after the utterance began; 5 by
  `via=selection`, 1 by `findtext` of the head;
- `MODE findtext (findtext 8/8, offset 5/8 | 0/8)`: **WT is a `findtext`
  surface**; `offset` is unreliable there;
- **the rects are geometrically exact**: every width is the token's length ×
  9 px (`ItemNotFoundException` 189, `Microsoft` 81, `PowerShell` 90,
  `SetLocationCommand` 162), consecutive tokens are contiguous with one 9 px
  separator (`Microsoft` 396+81 → `.` → `PowerShell` 486), and a read that
  wraps moves to the next row (`y=372` → `y=391`, `x=63`);
- no `WRONG`, `stuck=0 dead=0`; `rewinds=0` on 5 reads. **One miss:**
  utt 43, a one-token read of `env\`, logged `found=0 rewinds=1`; not
  diagnosed.

**Not measured:** scrolling during a read (no read in the log scrolled),
long prose (the longest read was 10 tokens), conhost/OpenConsole
highlighting, and the user's visual confirmation for this logged run (the
first, unlogged run was reported as "the highlighter worked on the
terminal"). `painted=` was 100% on 5 reads, which by itself proves nothing
(§8, 2026-08-12); the width arithmetic above is the evidence.

**Docs updated:** §1, §6 (narrowed to xterm.js), §9, the 2026-07-16 and
2026-07-22 entries, `highlighter.py`'s docstring, `docs/windows.md`,
`docs/install.md`, `docs/windows-test-checklist.md`, the README, CLAUDE.md.

**`highlighter.py`'s docstring had been garbled since `ca750c3`**
(2026-08-18): its "The point" paragraph was spliced into fragments ("Ton't
let one process…", "gets ahe point…"). It is restored word for word from
`ca750c3~1`. The lines that commit removed elsewhere (overlay, server)
read as a deliberate rewrite, not splices, on a read-through.

### RECORDED 2026-10-20: the README's demo GIF

**The take.** The user recorded it by hand on Omarchy: a real drag over the
first two sentences of Wikipedia's "Speech synthesis" article, then the real
Ctrl+Alt+R, with the caption strip on the Samsung (DP-2). The recording is
a region of the screen (1452×1126, 60 fps, 11.8 s), so the bar is not in it.
The README's alt text said the bar icon animates. It now describes what the
GIF shows.

**The encoding.** The first GIF export painted Wikipedia's near-black
background `#002400`, a dark green, with heavy dithering. Re-encoded from
the source MP4 with ffmpeg: 15 fps, 1100 px wide (GitHub shows the README
at about 880), one palette made from the whole clip
(`palettegen=stats_mode=full`), `paletteuse=dither=bayer:bayer_scale=5`.
The background now samples `#0f1216`. 2.0 MB.

**Before that, automating the take failed:**
- **Selection.** Chromium drags sent over CDP (`Input.dispatchMouseEvent`)
  stopped extending the selection once the pointer crossed a link. They
  worked with `a { pointer-events: none }`, then failed again in the next
  run.
- **PRIMARY.** A selection made that way never reached Wayland's PRIMARY:
  `wl-paste --primary` kept the old content. The compositor only accepts a
  selection backed by a real input event.

  A recording of the hotkey therefore needs a real hand.

**Found on the way, not fixed: on Hyprland, `caption_monitor: "primary"`
now means DP-3.** `_monitors_from_hyprctl()` promotes the first monitor that
`hyprctl monitors -j` lists. On this desktop that is now DP-3 (the
GS27QXA, id 1); the 2026-10-06 entry found DP-2. So the strip opened on the
other screen. For the take it ran with `KOKORO_CAPTION_MONITOR=DP-2`. A
better rule (the focused monitor, or the one under the selection) is open.

### DEPLOYED 2026-10-25: a terminal read spoke another window's old selection — the owner wait (Hyprland)

**Symptom (user report).** "The first time in the terminal it reads the last
thing copied, not the selected text; it happens again each time I come back
to the terminal." It came back after leaving the PC idle for an hour. The
terminal is foot 1.28.0. Each one runs Claude Code 2.1.303 (Omarchy,
Hyprland 0.56.2).

**Mechanism, measured.**
- **foot is not the cause.** Under `WAYLAND_DEBUG=1`, foot sends
  `zwp_primary_selection_device_v1.set_selection` in the same millisecond
  as the button release. The first read got it, `try=0 stale=0`.
- **Claude Code captures the mouse**, so foot never selects. Claude Code
  draws its own selection, and after the release its copy-on-select
  awaits `wl-copy` (the clipboard), then runs `wl-copy --primary`. Found in
  the binary, and seen by `wl-paste --watch`: CLIPBOARD, CLIPBOARD (its
  OSC 52 through foot), then PRIMARY, about 14ms apart.
- **The side-button macro sends Ctrl+Alt+R 10ms after the release**
  (`wait(10)`), and the read takes 18ms. With the new wait in place,
  real reads saw Claude Code's PRIMARY land **22ms after the hotkey**, on a
  warm system (22:03:09 and 22:03:36; see Checks below).
- **The settle loop misses it.** It retries only when the read matches
  `last-spoken`. An old PRIMARY from another window that was never spoken
  passes on try 0.

**Caught in normal use.** At 21:57:01 the side button over text in one Claude
Code terminal spoke `replies were too slow. The findings are in
~/voice-latency-report.md…`. That was an earlier selection in the *other*
Claude Code terminal, never spoken. Omarchy's
`~/.local/state/omarchy/clipboard-history.json` saved the real selection at
21:57:01.825, after the read. The same pattern followed every new Claude
session that day: 14:45:27 then 14:45:29, 16:30:10 (`stale=1`, saved by
try=1 at +94ms), 19:58:24 then 19:58:27. The delay is longer after idle or
in a new session. It could not be reproduced on a warm system, where the
write lands inside the 28ms. **The slow delay itself is not measured**: the
two fresh-session reproductions were cancelled.

**Fix: the owner wait.**
- **The watcher.** A new unit, `kokoro-selection`
  (`linux/kokoro-selection.service.in`, installed and enabled by
  `install-hyprland.sh`), runs `read_aloud.sh watch`, which execs
  `wl-paste --primary --watch read_aloud.sh primary-changed`. Data-control,
  so no focus is taken. On every change it writes `<hyprctl activewindow
  address> <wl-paste pid>` to `$XDG_RUNTIME_DIR/kokoro-read-aloud/primary-owner`.
- **The wait.** A selection read compares that window with the focused one.
  If they differ, it polls the file every 20ms, for up to **300ms**
  (`KOKORO_OWNER_TRIES`/`_SLEEP`), until the focused window owns PRIMARY,
  and then runs the settle loop as before. If the timeout passes, it reads
  what is there, so selecting in the browser and then pressing the hotkey
  over a terminal still reads the browser text, 300ms late.
- **Why 300ms.** It is a ceiling, not a delay: a wait ends as soon as the
  selection lands (22ms in both real waits). The full cost is paid only when
  nothing new comes, which focus-follows-mouse makes common. The only slow
  case measured, 16:30:10, landed within 94ms of the hotkey, so 300ms gives
  about 3× that. The first version had 1.5s, an unmeasured guess, and the
  user rightly called it too long. `owner never arrived` in the log means a
  timeout; if those show up with the right text arriving later, raise it.
  After a timeout whose text is also `last-spoken`, the settle loop adds its
  own ~320ms, so the worst case is about 650ms.
- **When it does nothing.** A dead watcher (`kill -0` on the pid) or a
  non-Hyprland session gives no wait. On GNOME, `watch` exits 0 at once.

**Checks.**
- **No sound, faked owner** (closed server port, stub `notify-send`):
  - foreign owner, then a selection 300ms later: waited, arrived at +339ms,
    read the new text;
  - foreign owner, nothing new: gave up at +321ms and read the old text
    (+1554ms with the first 1.5s cap); a selection 100ms late was read at
    +149ms;
  - same window: no wait, read at +21ms (18ms before the change; the 3ms
    is `hyprctl`);
  - dead watcher pid: logged `watcher 999999 is not running`, no wait.
- **By hand, 3/3 right:** browser read, a read in another terminal (waited
  22ms), a Ctrl+Alt+R in the same terminal (no wait). `NRestarts=0`.
- `uninstall` removes the unit: `kokoro-selection.service` was added to
  `SERVICES`, and its Description contains "Kokoro read-aloud".

**Not covered.** A Claude Code selection that replaces an *unspoken* one
in the **same** window, read before the copy lands, still reads the old
one: the owner is the same window. Not seen yet.

### MEASURED & BUILT 2026-11-01: Paradee-8M, Kokoro distilled to 7.9M parameters — ten times Kokoro's speed on the CPU (step 1 of the CPU-model plan)

**What it is.** [Paradee-8M](https://github.com/sahilmahendrakar/paradee)
v1.2 (Apache 2.0, one author; v1.2 published 2026-10-28) is Kokoro-82M distilled
to 7.88M parameters: Kokoro's own code at smaller widths, trained on
Kokoro's audio, the text side and the decoder each against the frozen
teacher. Same misaki phonemes, same 178-symbol vocabulary, 24 kHz, at most
512 tokens per call (510 phonemes, as Kokoro). One int8 ONNX file, 8.5 MB
(Kokoro: 326 MB), holds its **four voices**: af_heart, am_puck,
bf_isabella, bm_fable. Its card reports UTMOS 4.40 vs Kokoro 4.52 on
af_heart, 4.06 vs 4.41 on bf_isabella (the furthest from its teacher), with
the same WER. Not measured here.

**Listened, by the user, at 2.01x effective:** "almost indistinguishable".
Four text pairs, Kokoro then Paradee, af_heart, through the server's own
`time_stretch` at 1.748 over model speed 1.15. **That was through speakers.
On IEMs Paradee is clearly worse: see the correction entry below
("Paradee sounds worse on IEMs").**

**Speed, measured (Omarchy desktop, i5-12400F, no GPU):** same four texts,
same misaki phonemes, model speed 1.15, median of 5 runs.

| | Kokoro, torch CPU, 6 threads | Paradee, onnxruntime, 1 thread | Paradee, 6 threads |
|---|---|---|---|
| x realtime (median of texts) | **4.6x** | **39.9x** | **79.6x** |
| 98 chars, 5.7s audio | 1369 ms | 145 ms | 79 ms |
| 174 chars, 10.4s audio | 2196 ms | 260 ms | 115 ms |

misaki's G2P: 2–3 ms a sentence, warm. So Paradee on the CPU is faster
than Kokoro on the RTX 4060 Ti (calibrated 44x).

**Word timestamps survive.** The published graph outputs only `waveform`,
but Kokoro's duration predictor is still in it: `/Clip_output_0` is the
rounded frames per phoneme (Kokoro's `pred_dur`; Round → Clip, then cast).
Exposed as a second output, **frames x 600 = samples exactly** on all four
texts, and Kokoro's own `KPipeline.join_timestamps` gives per-word times
close to Kokoro's ("brown" 0.525–0.850s vs 0.525–0.887s). The server adds
the output itself (`_onnx_with_output`: a stdlib protobuf edit, appending
one ValueInfoProto to GraphProto field 12). Its durations are identical to
an `onnx.helper` edit of the same file.

**Built (behind `KOKORO_ENGINE=paradee`; the default is unchanged):**
- `ParadeeEngine` in `tts_server.py`. KPipeline with `model=False` does the
  G2P and the 510-phoneme split, and onnxruntime synthesizes. A voice
  Paradee lacks falls back to the one of its kind (`af_` → af_heart,
  `bf_` → bf_isabella...), logged once per voice. Calibration is saved
  under its own key, `paradee`, so Kokoro's `cpu` value is untouched.
  `GET /config` now reports `engine`.
- `model_files.py` pins Paradee too: revision `ed2934d`, `config.json` and
  `onnx/paradee_int8.onnx`, with SHA-256, in
  `~/.local/share/kokoro-read-aloud/models/Paradee-8M-v1.2`. `fetch`
  and `verify` cover both models (+8.1 MiB); `complete()` is still
  Kokoro's alone, so `kokoroctl status`'s `installed` means what it did.
- `onnxruntime==1.31.1` in `pyproject.toml`. The relock added only it,
  flatbuffers and protobuf, and moved nothing else. The lock has both
  wheels (manylinux x86_64, win_amd64), and the requirements were
  re-exported.

**Live, measured: the Paradee server (drop-in in `$XDG_RUNTIME_DIR`, then
removed).**

| | Kokoro on the GPU (before) | Paradee on the CPU |
|---|---|---|
| VRAM | **2222 MiB** (grown since its restart) | **0** (not in `nvidia-smi`) |
| RSS | 2.4 GB | 1.0 GB (torch and spaCy still imported, by kokoro) |
| Warm-up | — | 25 ms |
| START | 64–99 ms (2026-10-07) | **31, 33, 37 ms** |
| Synthesis | — | **53–72x RT** on 16–238-char chunks |
| GAP | — | **none**, on 47-, 157- and 655-char reads |

`/now` advanced word by word during a read ("two" → "four" → "five", −1
between chunks, "eight" → … → "twelve"), so the caption strip's timing
works.

**Not covered yet.**
- **cutfix** never fired: every chunk ended at a clause. Whether Paradee
  lengthens a cut chunk's last word as Kokoro does (§4) is unmeasured.
- **British voices** were not tried live. Only af_heart was.
- **The panels** still list 28 voices, which fall back silently.
- **The highlighter on Windows** was not run against Paradee.
- **torch is still loaded**, because KPipeline comes from the `kokoro`
  package. A torch-free install needs the G2P without it (misaki[en]
  declares torch through spacy-curated-transformers, though
  `misaki/en.py` never imports it).

### DEPLOYED 2026-11-01: CPU mode is Paradee — Kokoro no longer runs on the CPU (step 2)

**The rule.** `ENGINE = "auto"`: a server whose torch sees a GPU runs
Kokoro there, and one that does not runs Paradee. Kokoro's CPU mode is
gone because Paradee does the same job ~10x faster with the same timing
pipeline. `kokoroctl cpu` is unchanged, since its drop-in (empty
`CUDA_VISIBLE_DEVICES`) is exactly "torch sees no GPU", and so is the CPU
build of torch. `KOKORO_ENGINE=torch` still forces Kokoro anywhere.

**Fail-safe, tested.** If Paradee cannot load, auto falls back to Kokoro
on the CPU and logs `[paradee] cannot load (...)`. This happens on an
install from before 2026-11-01 (no onnxruntime, or no Paradee files until
`model_files.py fetch`), and on Windows, whose install never ran `fetch`.
Tested by hiding the model folder and running `kokoroctl cpu`: the log line
appeared, then `engine: kokoro`, `device: cpu`, 28 voices. With the folder
back, `kokoroctl restart` came up on Paradee. An explicit
`KOKORO_ENGINE=paradee` still fails loudly.

**Voices in the panels.** `GET /config` adds `voices` (what the engine
reads: Kokoro's 28 pinned files, Paradee's four) and `reading_voice`. Both
panels offer only `voices` and show `reading_voice`, but **save `voice`**,
the user's choice. Otherwise the whole-config save would turn a GPU choice
of af_bella into af_heart after one speed drag on the CPU.
- **`kokoroctl settings --json`** (the widget): `voice_catalog(voices)`,
  plus `voice` = `reading_voice`.
- **Tk panel:** `_show_voices` on its 4s `/config` poll, so the list
  follows a mode switch while it is open. `_voice` holds the choice, set
  only when the user picks one.
- **Checked:** on a stand-in for all four cases, and live
  (`kokoroctl set voice=bf_emma --no-save` → the widget showed bf_isabella;
  `settings.json`'s hash was unchanged across the run).

**Live, measured (i5-12400F / RTX 4060 Ti, af_heart unless named).**

| | Paradee (CPU mode) | Kokoro (GPU) |
|---|---|---|
| `kokoroctl restart` to `/config` answering | 4.2 s | — |
| RSS | 962 MiB | — |
| First read in a British voice (bf_emma → bf_isabella), START | 586 ms | 508 ms |
| Comma-free 400-char sentence, START | 206 ms | 222 ms |
| cutfix on that sentence's bare cut | `'has' 0.48s / 2.39` | `'has' 0.46s / 2.16` |

- **The British START is the pipeline, not the model.** Its first synth
  ran at 3.9x (Paradee) and 4.5x (Kokoro), the next ones at 62–67x. The 'b'
  KPipeline and misaki's British dictionary are built on first use, by
  both engines. Building it when the voice changes would remove it. Not
  done.
- **Paradee lengthens a cut chunk's last word as Kokoro does** (§4: "Bare
  word-boundary cut"), and cutfix compresses it the same way. That closes
  the step-1 open item.
- The 206/222 ms START is the clause packing (§5 item 7): a sentence with
  no comma is one atom, so the first chunk was 232 chars.

**Wording.** The widget's GPU hint no longer says "Fastest". In this
setup Paradee's START (31–37 ms) is lower than the GPU's (64–99 ms).
It says what the GPU still gives: Kokoro and its 28 voices. The setup
notes, README, `install.md`, `omarchy.md`, `settings.md`,
`how-it-works.md` and `licenses.md` (Paradee and ONNX Runtime, both
Apache-2.0/MIT) were updated with these numbers.

**Not covered.**
- **The widget's QML text change** was not viewed: it needs
  `install-omarchy.sh`, which restarts the shell.
- **Paradee on the GTX 1650 laptop** and on Windows was not tried.
- **torch is still imported** in CPU mode (step 3).

### DEPLOYED 2026-11-01: the CPU build is Paradee alone — no torch, 0.2 GB instead of 0.74 (step 3)

**Why torch was there.** Two paths, both now cut:
- **kokoro.** The Paradee engine used `KPipeline(model=False)` for the G2P,
  and `import kokoro` imports torch.
- **misaki[en].** That extra adds spacy-curated-transformers, which needs
  torch. It serves only `trf=True`, and KPipeline passes `trf=False`
  (spaCy's small model).

Even inside the full venv, `english_g2p` alone loads torch: spaCy picks up
the installed curated-transformers plugin. That is where the ~1 GB RSS of
the step-1/2 Paradee server came from.

**`english_g2p.py`** is KPipeline's English path, without kokoro: the misaki
G2P with its eSpeak fallback, `en_tokenize`'s 510-phoneme split with
`waterfall_last`, and `join_timestamps`. It is adapted from kokoro 0.9.4,
Apache-2.0, with the notice in the file. **Identical to KPipeline,
measured:** same phonemes, tokens and chunks on 7 texts in both accents,
including an 856-phoneme text split in two. Word times matched on random
durations too. `tests/test_english_g2p.py` keeps that check: it compares
where kokoro is installed, and checks the limits everywhere.

**Packaging.**
- **pyproject:** base deps = misaki (no extra) plus its English packages
  pinned one by one (num2words 0.5.14, spacy 3.8.16, phonemizer-fork
  3.3.2, espeakng-loader 0.2.4, the lock's versions), and onnxruntime.
- **Extras:** `cpu = []`, `cuda = [kokoro, misaki[en], torch]`. The
  PyTorch CPU index is gone.
- **Relock:** the CUDA export is **identical**, 121/121 packages at the same
  versions. The CPU set went from 102 to 84, with 18 removed (torch,
  kokoro, transformers, huggingface-hub, curated-*, sympy...) and none
  added or moved.
- **Live venv:** `uv sync --extra cuda --dry-run` against it: "Would make no
  changes".
- **`requirements.txt`** has no PyTorch index any more.

**Setup.**
- **Which build:** with no flag, setup keeps the installed one
  (`installed_build()`, moved from kokoroctl; no torch = cpu). A new
  install gets cpu, as the plan agreed. Without this, a repair run of
  `kokoroctl setup` on a GPU install would have stripped torch.
- **Check after sync:** for cpu, onnxruntime and *no* torch.
- **Models:** step 4 fetches only Paradee's for cpu
  (`model_files.fetch(models=)`, CLI `fetch paradee`).
- **Space:** `NEED_GIB["cpu"]` 3 → 1.
- **kokoroctl:** `installed` = the venv plus that build's model files.
  Kokoro's alone would leave a light install on the first-run view forever.
- **Widget:** the setup view lists the CPU build first (the default
  button and `setup` IPC), with the measured sizes.

**A fresh light install, measured** with setup's own steps 1–4 and empty
caches, into a separate XDG tree. Step 5 was skipped (units).

| | Light CPU build | CPU build before | GPU build |
|---|---|---|---|
| Received | **187–200 MiB** (incl. Python 3.12) | 0.74 GB | 4.1 GB |
| On disk | **600 MB** (uv cache 427, Python 107, models 8; the venv hard-links the cache) | ~2 GB | ~7 GB |
| Steps 1–4 | 7 s and 38 s (two runs) | — | 1 min 46 s |

**The light server, live** (the unit stopped, the light venv on port 5111):
- **Loaded:** `torch` mapped 0 times, onnxruntime 10.
- **RSS:** 353 MB after warm-up, 695 MB after three reads. The Paradee
  server inside the full venv had ~1 GB at idle.
- **START:** 29, 35, 38 ms. **Synthesis:** 53–67x, no GAP. The same as
  Paradee in the full venv: identical code and model.

**Found on the way: eSpeak NG drops a data path of 160+ characters.**
- **Symptom:** the first light install, in the scratchpad (data path 196
  chars), died at warm-up with only `Error processing file
  '/home/runner/work/espeakng-loader/.../phontab'`, the folder the library
  was built in.
- **Measured:** `espeak_Initialize` through ctypes with copies of the same
  data folder at 150 and 159 chars returns 22050. At 160, 161, 170 and 180
  it fails and `exit()`s the process, so Python's buffered output is lost.
- **Not the light build:** the full venv fails the same at that length.
  A symlink does not help, since phonemizer `resolve()`s the path.
- **Real installs:** the path is `$HOME` + 96 chars, 106 here. It
  bites only with a home or `XDG_DATA_HOME` of ~60+ chars, which
  `troubleshooting.md` now says.

**Mistakes during the test, for the record.** These were in my test
commands, not the code.
- **A `pkill -f` pattern matched its own shell.** The command died before
  restarting the unit, which was then started by hand.
- **`setsid` forked**, so the saved PID was a parent that exited at once.
  Reads went out before the server was up, and a `systemctl start` then
  collided on port 5111 (the unit's server restart-looped until the light
  one was stopped).
- **The reader was down for about 3 minutes in all.** It is on Kokoro GPU
  again (one process).

**Not covered.**
- **Windows:** the light build was not run there, including whether it still
  needs the Visual C++ runtime without torch.
- **The widget's new setup view** was not viewed. It shows only on a machine
  without an install.
- **No full end-to-end `kokoroctl setup --cpu`** with step 5: that would
  re-point this desktop's units.

### DOCUMENTED 2026-11-01: the README leads with the light build (step 4)

The intro and "Why this one" now open with the CPU build. Each number
traces to the entries above, on the i5-12400F:

| README claim | Source |
|---|---|
| 0.2 GB download | the fresh light install: 187–200 MiB |
| 0.6 GB on disk | the same install |
| 0.35–0.7 GB RAM | the light server: 353 MB idle, 695 MB after reads |
| "starts speaking about 30 ms after it gets the text" | START 29–38 ms. START is measured from the server's receipt of the POST (§9), so the README does not say "after the hotkey" |
| "50 to 70 times faster than it plays" | 53–72x over both live runs |
| 8.5 MB model | `paradee_int8.onnx` is 8,462,119 bytes |

The GPU build is described as being for Kokoro's 28 voices, not speed.

**Windows:** the 2026-10-19 retest predates Paradee. The README and the
platform table say the new CPU build is untested there, instead of letting
the old date cover it. The Omarchy row adds what was run today: the CPU
build's steps 1–4 and live reads, not a full `kokoroctl setup --cpu`.

---

### CORRECTED 2026-11-01: Paradee sounds worse on IEMs — measured as noisier voicing above 4 kHz

**The user, on IEMs:** "When I used my IEMs it is obviously worse, not too
bad, but saying it is the same is not accurate. It has a hissing kind of
sound and the quality is worse overall." Through speakers the difference
was audible but small. **Refined by the user the same day:** "it's more of a
noise than hiss". **User-facing text says only "slightly lower quality"**
and names no artifact: telling listeners what to hear would prime them to
hear it (a placebo effect). **Their verdict:** still the right choice on the CPU
(delay × quality), and that decision stands. **Judge voice quality on IEMs**,
not speakers.

**Measured** with Kokoro and Paradee on the same phonemes (af_heart, speed
1.0) and four texts, one of them full of sibilants. Kokoro was run on the
CPU with the GPU hidden.

| Measure | Kokoro | Paradee | Reading |
|---|---|---|---|
| Energy 4–8 kHz / 8–12 kHz, share of total | −18.7 / −17.5 dB | −18.5 / −17.7 dB | **same**: not more treble overall |
| Floor in the leading silence | −91.4 dBFS | −92.2 dBFS | **same**: no noise in the silences |
| HNR of voiced frames, median | 8.6 dB | 8.6 dB | same (low frequencies dominate it) |
| **Spectral flatness 4–8 kHz in voiced frames**, median per text | 0.089 0.077 0.104 0.069 | **0.117 0.123 0.127 0.138** | **noisier on every text** |
| Spectral flatness 2–4 kHz, voiced | 0.171 0.145 0.168 0.199 | 0.239 0.186 0.158 0.252 | noisier on 3 of 4 |

So the noise rides on voiced sound: the upper harmonics are partly replaced by
noise, in a band IEMs reproduce clearly and speakers soften. That fits
Paradee's v1.1+ decoder head, "sine waves at the pitch and its multiples,
plus shaped noise for everything else", but the cause is not established. Its
card's buzz measure (2–4 kHz) and UTMOS do not capture this. Flatness is a
proxy, not a perceptual score.

**Docs corrected:** README, `how-it-works.md`, `omarchy.md`, `install.md`, and
the widget's hints and setup notes. The GPU build is for "28 voices and a
better sound quality", and Paradee has "slightly lower sound quality". A
first wording, "a slight hiss on headphones", was replaced the same day, for
the reason above.

**Upstream:** the duration output became
[sahilmahendrakar/paradee#8](https://github.com/sahilmahendrakar/paradee/pull/8),
`with_timestamps()` in Paradee's Python API. The loader adds `/Clip_output_0`
as an output. Checked on all six released files (int8 and fp32 of 1.0, 1.1
and 1.2), every voice: frames × 600 = samples, and word times identical to
Kokoro's `join_timestamps`. Merged 2026-11-03 (`7628433`) and released the
same day as v1.2.1, with only a version bump on top. The release notes report
word starts a median of 40 ms from Whisper's across the four voices (the
maintainer's measurement, not ours). This server is unaffected: it keeps its
own `_onnx_with_output` and loads the pinned ONNX file directly, never the
`paradee` package.


### DEPLOYED 2026-11-11: the Chromium extension moved to `extension/chromium/` — the marketplace allows one manifest

**Symptom:** the Omarchy plugin marketplace submission
([omacom/omarchy-plugin-marketplace#14706](https://github.com/omacom/omarchy-plugin-marketplace/issues/14706))
failed validation with "New submissions require one plugin with
`manifest.json` in the repository root", although `manifest.json` is at the
root and `omarchy plugin validate` passes.

**Cause (read in the marketplace's code, `scripts/build-catalog.mjs`,
`inspectPluginManifests`):** it lists every blob matching
`^(?:[^/]+\/)?manifest\.json$`, so the root and one folder down, and a new
submission must have exactly one, at the root. The Chromium extension's
`extension/manifest.json` was the second. `omarchy plugin validate` does not
apply this rule.

**Fix:** the extension's three files moved to `extension/chromium/`, two
folders deep, which the pattern does not reach. Chromium needs the file to be
called `manifest.json`, so renaming it was not an option. The files refer to
each other by bare name, so nothing inside them changed. User docs
(`windows.md`, `how-it-works.md`, `windows-test-checklist.md`) give the new
folder; the dated plans (`plan.md`, `RELEASE_PLAN.md`) keep the old one as
history. **A Windows install that loaded the old folder unpacked has to load
`extension/chromium` again after pulling.**

### FIXED 2026-11-13: the Chromium extension showed any page every read — it now answers only the page whose selection is being read

**Report:** a marketplace maintainer's review of #14706
([comment](https://github.com/omacom/omarchy-plugin-marketplace/issues/14706#issuecomment-6857181473)),
rated Low, with the label `needs-fixes`: "the optional Chromium extension
maps global read-aloud words onto a retained page selection and exposes the
matching ranges through CSS.highlights. A malicious page with such a
selection can observe matching words, their order and reading activity when
private text is subsequently spoken from another application."

**Mechanism:** `content.js` runs in every frame of every page
(`<all_urls>`, `all_frames`) and snapshots whatever selection the page
holds, including one the page made itself on hidden text. The background
worker relayed `/now` of **every** read to **every** frame that asked, so a
read from a terminal or a password manager's clipboard was mapped onto that
snapshot. Matching words were painted through `CSS.highlights`, which the
page's own scripts share: `CSS.highlights.get("kokoro-word")` returns the
Range, and the page reads its text.

**Measured:** headless Chromium 155, throwaway profile, the extension copied
with its URL pointed at a mock `/now` + `/utterance` on port 5199 (no model,
no audio, the real server untouched), pages at `http://evil.test:8765`
(`--host-resolver-rules`). Each page polled `CSS.highlights` every 5 ms and
logged what it found.

| Scenario | Before | After |
|---|---|---|
| A. The page selects an off-screen list of digit words; another program's text is read: "The code is four eight two one" | page logged `four, eight, two, one` | nothing |
| B. The page's own selected paragraph is read | all 13 words | all 13 words |
| C. Same, with a `user-select:none` "Copy" label inside the selection | all 23 words | all 23 words |
| D. Own selection, the read differs by one word in 23 | – | 22 words (the missing one skipped) |
| E. The page's bait is a guess one word off the 7-word read | – | nothing |
| `/now` requests from a frame with no selection | 5 per 2 s | 0 |

Probe, same browser: `Selection.toString()` and a copy (`execCommand`,
clipboard read back) agree except that **the copy adds images' alt text**.
Both leave out `user-select:none` and `display:none` text. That is why the
check below tolerates a few words.

**Fix (extension 1.1):**
- `content.js` sends its selection's text (`toString()`) with each poll, and
  a frame with no selection does not poll at all.
- `background.js` fetches `/utterance` once per read (`utt`, which `/now`
  shares) and answers with the chunk only if the selection's words and the
  read's words agree, in order, on at least 90% of the longer of the two.
  It uses the same bounded forward scan as `content.js`. Otherwise it answers
  `{active: false}`. If a new read starts between the two requests, the
  `utt` values differ and the frame gets `{active: false}` until the next
  poll.
- It relays only `active`, `text`, `words` and `word`, not the sentence
  context.

The check runs in the extension's process, so the text of another program's
read never reaches the page's renderer at all.

**What is still true:** a page whose own selection is read learns that it is
being read and which word is current; that is the feature. To see anything of
another read, a page must already know nine words in ten of it, in order.

**Tests:** `node tests/test_extension.mjs` runs `background.js` in a Node vm
with stand-ins for `chrome.runtime` and `fetch`: cases A, B, D and E, plus a
whitespace/case case and the error paths. 9 pass; the previous
`background.js` fails all of them.

**Not tested:** a real read through the hotkey (PRIMARY on Linux, the
clipboard on Windows) with the extension loaded in a desktop browser.
**After pulling, reload the extension** in `chrome://extensions`: Chromium
does not reload an unpacked extension on its own.

**Tested by the user the same day** in Chromium on Omarchy: a real hotkey
read of a page's selection highlighted in place. This is the first Linux use
of the extension. Their verdict: it works, but the highlight is "very tight,
vertically and horizontally".

### DEPLOYED 2026-11-13: extension 1.2 — a padded highlight, sentence mode, and a settings popup

**Request (user, after trying 1.1):** a roomier highlight, sentences as
well as words, and settings in the extension itself for size, colour and
word-or-sentence.

**Why the drawing changed:** `::highlight()` takes colour properties only.
It has no padding, margin, outline or border-radius, so it can only paint the
glyphs' own box. That box is the tightness. `paint.js` now draws the
highlight itself:
- Translucent boxes in a fixed, click-through host element with a **closed
  shadow root**, at the top z-index. The page's own elements are never moved
  or restyled.
- One box per line, padded in proportion to the text height (size 0–10) and
  rounded.
- Each layer is one group with the layer's opacity, so the boxes of a
  sentence don't darken where they overlap.
- Redrawn at each poll (60 ms) and on any scroll (capture listener, one per
  frame), so the boxes follow reflow and scrolling containers.

**Sentences:** `Intl.Segmenter` (ICU) splits the text of the selection's
nodes, with a line break wherever the block element changes, so a heading or
list item never runs into the next one. Measured in Node, ICU splits after
"Dr." and "Mr." but not after "U.S.", "p.m." or "e.g.". A short list of
titles and single initials never ends a sentence. This runs once per read,
not per selection change, since it reads computed styles. "Both" draws the
sentence at 45% of the word's strength, under the word.

**The selection colour is off during a read** (replaced 2026-12-04: the selection is now cleared). The rendered pages showed the
browser's blue selection under the new blue highlight, which hid the word.
While a read is on, an adopted stylesheet sets
`::selection{background-color:transparent}`. The selection itself stays and
is painted again when the read ends (measured: the sheet is gone and the
selection shows).

**Settings:** the toolbar popup (`popup.html`, also the options page) has
word / sentence / both, five colours plus a custom picker, strength 10–70%
(default 35) and size 0–10 (default 3), with a live preview drawn by the same
`paint.js`. The popup writes `chrome.storage.local` `highlight` and pages
apply it at once through `storage.onChanged`. It uses `local`, not `sync`:
an unpacked extension's ID comes from its folder, so `sync` would not follow
it to another machine, and `local` has no write quota to trip while a slider
is dragged. `Kokoro.settings()` validates whatever storage holds. New
permission: `storage` (no install warning).

**Measured** (headless Chromium 155, the mock server, light and dark pages,
screenshots at 2x):
- Word, sentence and both all render as intended.
- The sentence numbering of "Dr. Smith opened the letter. It said … from J.
  Lee. She sighed …" is 0 / 1 / 2, with the link and bold words inside
  their sentence.
- When the read ends, the boxes clear and the selection shows again.
- The popup renders in light and dark.

**Fixed on the way (own commit):** a selection inside **one text node**, such
as a few words of a plain paragraph, gave the snapshot **0 words**: the
TreeWalker never returns its root, and that text node was the root. Measured:
0 words in 1.1, 2 in 1.2. Selections across elements (a whole paragraph, or
one with a link) were unaffected, which is likely what the user's test used.

**Tests:** `node tests/test_extension.mjs` now also checks the settings
validation (12 pass).

**Not tested:** 1.2 in the user's desktop Chromium, with a real read.

### FIXED 2026-11-14: extension 1.3 — a page is told about a read only if it is its own selection word for word, and it has the focus

**Report:** the same reviewer, on the pushed fix
([comment](https://github.com/omacom/omarchy-plugin-marketplace/issues/14706#issuecomment-6858050147)),
still Low, `needs-fixes` kept: "The unrelated-selection case is fixed, but
Low remains at 8937ef0 (extension/chromium/background.js:55–58;
content.js:87–104): a 90% word-overlap check can still forward another
application's read to page-visible highlights. With the optional extension
installed and a malicious page already knowing most of that utterance, the
highlights can reveal which matching candidate private words are spoken and
their timing."

**Mechanism:** 90% of the longer of the two word lists is a margin a page
can spend. A page that knows a 50-word message except its code selects the
message with "three seven nine" where the code goes: 50 of 52 words agree
(need 46.8), the relay answers, and `content.js` maps "seven" onto the
page's "seven". In 1.1 the page read it from `CSS.highlights`. In 1.2 the
page cannot see the boxes (closed shadow root), but the private word still
reached the page's renderer in `words`, and the page saw the read start and
end: `<kokoro-highlight>` added, and the adopted `::selection` sheet, which
the page's `document.adoptedStyleSheets` lists (measured).

**Measured first: what each read path hands the server.** Headless Chromium
155, a trusted mouse drag (CDP `Input.dispatchMouseEvent`) over each section
of a test page. PRIMARY is read back by a middle-click into a textarea
(headless keeps it in an in-memory clipboard), the copy by Ctrl+C then
Ctrl+V.

| Selection | `toString()` | PRIMARY (Linux hotkey) | Copy (Windows hotkey) |
|---|---|---|---|
| Two plain paragraphs | text | same | same |
| After a `user-select:none` label | label left out | same | same |
| An `<img alt>` mid-sentence | nothing for the image | U+FFFC | **the alt text, in place** |
| `display:none` and `visibility:hidden` spans | left out | same | same |
| `::before` content, list markers | left out | same | same |

So the read's words are `toString()`'s words, plus alt text on the copy
path. U+FFFC is not a word (`\p{L}\p{N}`). That one difference is what the
90% margin was for, and it can be produced exactly instead. A
`user-select:none` label must be skipped by a backward drag: a drag that
starts on it selects nothing.

**Fix (extension 1.3):**
- `content.js` sends `selection: [toString()]`. When the selection holds an
  `<img>` with alt text it also sends `toString()` with that alt text put in
  where the image sits. The position comes from walking the range's text
  nodes against `toString()`, whitespace aside; nodes it left out (hidden,
  unselectable) do not advance the walk. There is no walk without an image.
- `background.js` answers only if the read's words equal one of those
  texts' words, one for one. No margin.
- **One verdict per tab and read.** The first frame of a tab to ask while
  it holds the keyboard focus (`sender.tab.active`, and `focused` from the
  content script) is let in if its words match, or refused, and that
  verdict holds for the whole tab until the read (`utt`) ends. Frames that
  ask without the focus are turned away without using up the verdict.
- A frame let in keeps the read when the focus leaves, so a read begun in
  the browser keeps its highlight when you switch away. If it changes its
  selection, it is refused at once (its words no longer equal the read).
- `focused` is `holdsFocus()`: `document.hasFocus()`, and `activeElement`
  (through open or closed shadow roots, `chrome.dom.openOrClosedShadowRoot`)
  is not an `iframe`/`frame`/`object`/`embed`. `hasFocus()` alone is also
  true in every frame above the focused one (measured below). A parent
  holding an old selection could then take the tab's verdict and lock out
  the frame being read.
- Version 1.3.

**Measured** (headless Chromium 155, same mock `/now` + `/utterance`, pages at
`evil.test`/`own.test`, each page logging what its scripts can see: added
elements, `adoptedStyleSheets`, `CSS.highlights`; the content script's state
read in its isolated world):

| Scenario | 1.1 (8937ef0, reviewed) | 1.2 (dab1522) | 1.3 |
|---|---|---|---|
| R. The reviewer's case: 50-word message, the page selects it with "three seven nine" for "seven" | page logged the words as read, **seven** included | content script lit **seven**; page saw the overlay added and a sheet adopted, then dropped | nothing |
| A. Off-screen digit list; "The code is four eight two one" read | nothing | nothing | nothing |
| E. A guess one word off | nothing | nothing | nothing |
| The page holds the read word for word, window minimized | – | lit | nothing |
| Same, page focused | – | – | told: it learns nothing it did not have |
| B. Own two paragraphs, PRIMARY text | lit | lit | lit |
| C. Own sentence after a `user-select:none` label | nothing (one-text-node bug) | lit | lit |
| Own sentence with an image, PRIMARY text | lit | lit | lit |
| Same, copy text (alt added) | **nothing** (5 of 9 words) | **nothing** | lit |
| Own selection, another tab in front | lit | lit | nothing |
| Own selection, window minimized | lit | lit | nothing |
| Own selection, another tab brought to front 1.2 s into the read | kept | kept | kept |

"Lit" = the content script highlighted the words as they were read. At the
mock's 0.15 s a word, the first word passes before the first poll.

Headless has no OS focus between windows: a second window does not clear
`document.hasFocus()`, while another tab or a minimized window does
(measured). A minimized window stands in for "a terminal is focused".

**Tightened the same day, before pushing: one verdict per tab and read.**
The first cut of 1.3 (f01d261) judged a frame again at every poll until one
matched. A focused page could swap in a new guess of the whole read between
polls, one guess per idle poll (400 ms). For a short read, such as a code
read from the clipboard with Ctrl+Alt+T, guessing the whole read is
guessing the code. The user asked whether the reviewer would accept that,
and the verdict is now kept per tab (above). Measured the same way:

| Scenario | 1.3 first cut (f01d261) | 1.3 |
|---|---|---|
| G. A focused page selects a new guess of the whole read every 450 ms, 8 guesses round and round; "The code is four eight two one" read at 0.7 s a word | **let in** at the right guess: overlay added, sheet adopted | nothing |
| I. The page holds an old selection of its own; the selection read is in a same-origin iframe | lit | lit |

In I, after the drag inside the iframe, `document.hasFocus()` is true in
**both** documents, and the parent still holds its selection.
`holdsFocus()` is false in the parent and true in the iframe. All the
scenarios of the first table give the same results with the tab lock.

**What is still true:** a page with the focus can test **one** guess of the
whole text, word for word, per read (per tab: another tab gets its own
verdict once you bring it to the front). That applies while something else
is read with the browser in front, for example the clipboard with
Ctrl+Alt+T, or when you switch to the browser while a read from another
program plays. A read started in another program with the browser behind it
reaches no page. A page whose own selection is read learns that it is being
read and which word is current: that is the feature.

**Tests:** `node tests/test_extension.mjs`, 26 pass. New cases: the
reviewer's case, one word missing, the alt-text text, U+FFFC, no focus, a
background tab, a frame let in keeps the read, no other frame of its tab
gets in (focus or not), the next read needs the focus again, a refused
guess locks the tab for the read, the next read is judged afresh, a frame
without the focus does not use up the verdict, another tab is judged on its
own, no tab, and a frame that changes its selection is refused.

**Not tested:** a real desktop. Two things only a desktop shows:
- that `document.hasFocus()` is false while a terminal has the focus
  (Wayland/Hyprland, and Windows). If it were not, a read from another
  program would still need the page to hold its exact text, and the page
  would still get one guess per read;
- that real reads (PRIMARY on Linux, the copy on Windows) still highlight.

**Tested on the desktop since (Omarchy/Hyprland, the user's Chromium, 1.3):**
the second point on 2026-11-14 (a hotkey read of a page's own selection
highlights; see the DIAGNOSED entry below), the first on 2026-11-16: the
same text shown on a page and selected in a terminal, Ctrl+Alt+T with the
terminal focused, and the page showed no highlight. Both halves are still
untested on Windows.

The harness (mock server, pages, CDP driver) was in the session scratchpad,
not the repo.

### FIXED 2026-11-14: another account on the machine could read what was being read, or be sent the next selection; the logs were readable by other accounts

**Report:** the same reviewer, on the pushed 1.3
([issue](https://github.com/omacom/omarchy-plugin-marketplace/issues/14706)):
"The extension findings are fixed at `e23c753`; Medium remains in
`tts_server.py:1134–1169,1344–1348` and `read_aloud.sh:183–191`: another
local account sharing the host network can read full private utterances
through the unauthenticated loopback API, or receive the next hotkey
selection/clipboard text by occupying port 5111 while the server is
stopped. Separate Low in `read_aloud.sh:42,62–68,110,146–166`: the default
log persists 48-character private excerpts readable by another account when
a new log inherits umask `022` and its ancestors are searchable."

**Mechanism.** 127.0.0.1 is one address for every account on the machine.
The guard of 2026-10-18 tells web pages from local programs by their
headers, and a program another user runs sends the same headers as ours.
So it could `GET /utterance` (the text being read) and `/now`. And while
Kokoro is off (`kokoroctl off` frees the VRAM for a game, AUDIT
2026-10-07), the port is free: another account can listen on it, and
`read_aloud.sh` POSTed the next selection to whoever answered.

**A second account without root.** `unshare --user --map-auto --setuid 0
--setgid 0` makes a user namespace whose root is the first of this
account's subordinate uids (`/etc/subuid`: `mrsp:100000:65536`) and keeps
the host's network. The kernel lists that process's sockets as uid 100000,
not 1000 (measured: its listener showed `0100007F:B19F uid 100000` in
`/proc/net/tcp`), so to the server it is another account.

**Measured before the fix** (e23c753). The real Flask app and guard on a
test port (15111), with the tests' stand-in player (no model, no audio);
`read_aloud.sh` copied next to a stand-in `linux/xselection.py` that
returns "The code is four eight two one", `notify-send` stubbed:

| Attack | Before |
|---|---|
| uid 100000: `curl 127.0.0.1:15111/utterance` | `200 {"text":"the private text being read"}`, the same as you get |
| uid 100000 listens on the port, the hotkey reads the clipboard | the listener got `{"text": "The code is four eight two one"}`; the script logged `SPOKE`, exited 0, no notification |

**Fix 1, the server: refuse another account's connection.** The kernel
records which account opened each socket. `_peer_uid()` takes the request's
connection (`werkzeug.socket`, both ends), looks up the client's end, and
`_refusal()` refuses with 403 `another account (uid N)` unless it is the
server's own uid. That check runs first, for every route.
- **Lookup: sock_diag**, the netlink interface `ss` uses: one exact lookup
  of the 4-tuple, **0.004 ms**. **Fallback: `/proc/net/tcp`**, **0.96 ms**
  on this desktop (624 lines, 593 of them TIME_WAIT, mostly left by `/now`
  polls; each poll is a new connection). TIME_WAIT lines have no owner (uid
  0) and are skipped.
- **Fails closed:** a connection the kernel reports no owner for is refused
  (`uid None`).
- **Linux only** (`CHECK_ACCOUNT`). On Windows a program of any account is
  still let in.

No client needed a change: the hotkey script, `kokoroctl`, the Tk panel, the
caption strip, the bar widget and the browser all run as you. Not run after
the change: the caption strip (inactive; its GET is urllib, like
`LiveServerTests`), the extension and the widget's `/now` poll during a
real read (the user's desktop check).

**Fix 2, the hotkey: send only to a server this account runs.** Before the
POST, `read_aloud.sh` lists the listeners on the server's port in
`/proc/net/tcp` and `/proc/net/tcp6` (state `0A`, uid in column 8). IPv6
counts, because a `[::]` socket also takes connections to 127.0.0.1.
- Another uid among them: nothing is sent. It notifies "Kokoro: nothing was
  sent. Another account on this computer is using Kokoro's port (5111), so
  Kokoro cannot start until it is free.", and logs `port held by uid N`.
- Nobody listening: nothing is sent either, and the usual "off / still
  loading / not running" message follows. Without that, a port that was
  free at the check could be taken before curl connects.
- Only when `KOKORO_SERVER` is local (`127.0.0.1`, `localhost`, `[::1]`).
- Cost: about 5 ms per hotkey (log timestamps, awk and sort included).
- What is left: if our own server ends in the few ms between the check and
  the POST, another account could bind the port in that gap.

**Fix 3, the logs: this account's alone.**
- `paths.prepare()` makes the state folder 0700 and each file in it 0600
  (`paths.private()`; never through a symlink). Every entry point calls it:
  the server, the panel, the caption strip, `kokoroctl` (not `status`).
- `read_aloud.sh` sets `umask 077`.
- The server and caption-strip units set `UMask=0077`. Measured with a
  transient unit: systemd then creates its `StandardOutput=truncate:` file
  0600 (and 0644 without it). `install-systemd.sh` also does `chmod 700` on
  the folder.
- Existing logs keep their mode when truncated, so the server's unit alone
  would not have fixed them: `prepare()` does.
- `read_aloud.sh` kept `last-spoken` and `primary-owner` in `/tmp` when
  `XDG_RUNTIME_DIR` was unset. Another account could create that folder
  first, read the digest of the last read, and plant links where the
  script writes. The fallback is now the state folder.

What the logs hold: `read_aloud.log` a 48-character excerpt of each read;
`server.log` a word now and then (`cutfix '<word>'`). On this desktop the
home folder is 0700, so no other account could reach them even before. On
a distribution that makes home folders 0755, they could.

**Measured after**, the same harness, then on the deployed server:

| Case | After |
|---|---|
| uid 100000 `GET /utterance` (test port) | 403 |
| uid 100000 `GET /utterance`, **the live server on 5111** | `403 {"error":"refused: another account (uid 100000)"}`; you: 200 |
| uid 100000 listens on the port (IPv4), hotkey | listener: nothing arrived; exit 1; the notification |
| uid 100000 listens on `[::]` only, hotkey | the same |
| **live: server stopped, uid 100000 on 5111**, hotkey | the same |
| Your own server, hotkey | read as before (`POST /speak` arrived, exit 0, no notification) |
| Nobody listening, hotkey | nothing sent, "server not running" |
| The state folder after the restart | 0755 → 0700; its ten files 0644 → 0600 |
| Real clients after the restart | `kokoroctl status`, `settings --json`, the bar widget's status polls (`GET /config`), `LiveServerTests`: all 200; the only refusals in `server.log` were the six attacks `LiveServerTests` sends |

**Tests: `tests/test_server.py`, 30 pass** (were 20).
- `AccountTests` (3): another uid, or an unknown one, is refused on every
  route, and nothing is spoken or changed. Your own uid is let in.
- `LookupTests` (3): both lookups find the client's end of a real
  connection, find nothing for a connection that does not exist, and the
  `/proc` reader skips TIME_WAIT.
- `OtherAccountTests` (4), with a real uid 100000: it cannot read
  `/utterance`, you can; the hotkey sends nothing to a port it holds, and
  still reads with your own server. Skipped without `unshare --map-auto` or
  `curl`. Run against the old `read_aloud.sh`, the hotkey test fails: the
  listener got the text.

**Not covered:**
- **Windows.** The server lets in any account's programs, `read_aloud.ahk`
  does not check who listens, and the logs sit next to the code. The
  equivalent there would be `GetExtendedTcpTable` (owner PID) and the
  process token's SID; not built, nothing measured.
- **Holding the port is still possible.** Another account that holds 5111
  keeps Kokoro from starting. The hotkey now says so instead of sending.
- An account with root can read anything of yours anyway.

### DIAGNOSED 2026-11-14: after an update, the extension did not highlight — Chromium restarted with 1.3's content scripts and 1.1's service worker

**Symptom (user, after the fix above):** in Chromium, no highlighting on a
hotkey read of a page's selection. The two Wikipedia reads (11:02:27 and
11:03:01) played 4.4 s each.

**Measured, not guessed:**
- `server.log`: no `refused` line from the browser, no traceback, and **no
  `GET /utterance`** during either read. `background.js` fetches it once per
  read as soon as any frame holding a selection polls while `/now` is
  active, before the focus check. So no request of the extension's got as
  far as the server's guard.
- A throwaway profile, Arch's Chromium 155 headless, the repo's extension,
  the live Wikipedia main page: the content script was injected, snapshot
  33 words, `selTexts` set, and the worker answered the content script's
  message from `/now`. 1.3 works.
- The user's profile (`Preferences`, read only):
  `service_worker_registration_info: {"version":"1.1"}`, and
  `last_update_time` 2026-11-13 17:44, when 1.1 was loaded. Chromium had
  been restarted at 11:01 with 1.3 on disk.

**Cause.** At a browser restart Chromium reads an unpacked extension's
content scripts from disk again, but it keeps the service worker it has
registered. So 1.3's `content.js` sent `selection: [texts]` to 1.1's
`relay()`, whose first line is `if (typeof selection !== "string") return
idle;`. Every poll got "idle", nothing was fetched, nothing showed, and
nothing logged an error.

**Fix:** the reload button in `chrome://extensions`, then a reload of open
tabs (their content scripts are cut off from the reloaded extension).
After it: registration `1.3`, a `GET /utterance` after each read, and the
user confirmed the highlight.

**Docs:** `troubleshooting.md` has the entry, and `windows.md` says that a
browser restart is not enough. Not built: a version check between
`content.js` and `background.js`. It would not have caught this case,
because the stale worker is the old code, but it would catch the next one.

### RELEASED 2026-11-14: v0.3.0 — the light CPU build, extension 1.3, two security fixes

**Context.** The Omarchy marketplace published the plugin on 2026-11-14 at
10:13 UTC ([#14706](https://github.com/omacom/omarchy-plugin-marketplace/issues/14706),
`approved-and-verified` at `c20f2fc`, "maintainer-reviewed"). The GitHub
release was still v0.2.0 (2026-10-20), 35 commits behind.

**What v0.3.0 holds**, each with its entry above:
- the light CPU build, Paradee alone (2026-11-01, steps 1–4) and the
  "slightly lower quality" wording (2026-11-01, corrected);
- the Hyprland owner wait (2026-10-25);
- extension 1.2 (2026-11-13) and 1.3 (2026-11-14);
- the two security fixes: the extension's relay to every page
  (2026-11-13, present since extension 1.0, so in v0.2.0) and other
  accounts (2026-11-14, also in v0.2.0).

**Why 0.3.0, not 0.2.1.** These are new features (a new engine and a new
default build, the extension's settings), not fixes alone. The 2026-10-17
entry planned per-language routing for v0.3.0; it moves to the next minor
version.

**The bump.** `manifest.json`, `pyproject.toml` and the lock's own entry,
nothing else. The version appears nowhere else in the code.
- **`uv lock --offline` with the system uv failed:** spaCy's
  `en_core_web_sm` is a URL wheel that only setup's cache holds. Run it
  with setup's uv and cache:
  `UV_NO_CONFIG=1 UV_CACHE_DIR=~/.local/share/kokoro-read-aloud/cache
  ~/.local/share/kokoro-read-aloud/bin/uv lock --offline`.
- **Measured:** "Updated kokoro-read-aloud v0.2.0 -> v0.3.0", a one-line
  diff in `uv.lock`, and `tools/export-requirements.sh` rewrote both
  requirements files byte-identical (84 and 121 packages).
- `omarchy plugin validate .` passes.

**The marketplace after a push** (read in its `VERIFICATION.md`): its
verification is bound to the exact commit. Once `main` moves past
`c20f2fc`, the detail page shows "Update unverified" and the card shows
"Unverified", until a "Verify and publish a newer upstream commit" request
(the plugin verification issue form) for the new HEAD is approved by a
maintainer. Its install command clones the current HEAD either way, so users
get the new code at once. **Push nothing else to `main` while that request
is pending**: it names one exact SHA.

**Tested, as the release notes state it:**
- **Omarchy:** clean GPU install 2026-10-18 (Omarchy 4.0.4); the CPU
  build's steps 1–4 and live reads 2026-11-01; extension 1.3 and the
  account checks 2026-11-14 (Omarchy 4.5.0, Hyprland 0.56.2).
- **Fedora:** last run 2026-09-30, setup never run there.
- **Windows:** the 2026-10-19 VM retest predates Paradee. **The CPU build
  that `requirements.txt` now installs has never run on Windows.**
  Updating a v0.2.0 CPU install there with `pip install -r` again leaves
  torch in place, since pip removes nothing. The server then still picks
  Paradee (torch sees no GPU). Neither path has been measured.

### DEPLOYED 2026-11-14: a URL is read as its host — "github dot com"

**The report.** "The tool reads URLs": the user asked to skip them, or read
only the main part.

**Measured first**, misaki's English G2P on each kind of link, no model:
- **A URL is spelled out whole.** "https://" is "H T T P S colon slash
  slash", then every path segment, "slash" between each. A GitHub link to
  `docs/AUDIT.md` is 155 phonemes, a Google search URL 194, a
  `localhost:5111` one reads the port as "five thousand one hundred
  eleven".
- **The full stop after a URL is swallowed.** misaki takes it as part of
  the URL, so "Watch https://youtu.be/x. Then stop." was one sentence.
- **A dot inside a bare host is a full stop:** "github.com" is `ɡˈɪthʌb.kˈɑm`,
  "github. com", with no "dot".
- **A markdown link `[text](url)` was already read as its text.** misaki
  takes `[text](target)` as its own markup and drops any target that is not
  a number or a phoneme string. It fails on a target with a bracket in it
  (Wikipedia's `.../Python_(programming_language)`): the link ends at the
  first `)`.
- **Emails are already read well** ("someone at example dot com", through
  eSpeak).

**Decision: the host, not silence.** In prose a skipped URL leaves a broken
sentence ("See for details."), while the host keeps it whole and says where
the link goes ("See github dot com for details."). No setting, as for emoji.

**The rule**, `say_urls()`, first in `sanitize()`: the inline-markdown rule
would split a URL at its underscores and tildes and leave the halves to be
read as words.
- **What counts as a URL:**
  - a scheme (`http`, `https`, `ftp`, any case);
  - `www.` followed by a host;
  - a bare host under one of `com org net edu gov io dev ai co uk`, with or
    without a path ("github.com/a/b", "Booking.com"). The TLD must be lower
    case. The list leaves out TLDs that are also file extensions (`.sh`,
    `.md`, `.app`) or words (`.me`, `.be`, `.us`). A bare host must not
    follow a word character, `@`, `/` or `.`, so emails and file paths stay.
- **What is read:** the host, without scheme, login, port or `www.`, lower
  case (misaki spells out a word in capitals), with "dot" for each dot.
- **Punctuation at the end of a URL** goes back to the sentence: `.,;:!?*_~`,
  and a closing bracket the URL did not open.
- **`<url>` autolinks** lose their brackets.
- **A markdown link or image whose target is a URL** becomes its text. This
  takes two passes, so a badge `[![alt](image)](link)` reads as "alt".
  Relative targets are left to misaki.

**Measured after:**
- **The 27 samples** in phonemes: the GitHub link 155 → 34, the search URL
  194 → 16, `localhost:5111/config` 106 → 35 ("localhost").
- **Audio,** Paradee at model speed 1.0, before the playback stretch:

  | Sample | Before | After |
  |---|---|---|
  | GitHub link sentence | 11.4 s | 2.5 s |
  | nytimes sentence | 11.4 s | 2.9 s |
  | Google search URL | 13.4 s | 1.7 s |
  | `github.com/user/repo` sentence | 5.3 s | 2.6 s |
  | `localhost` sentence | 7.8 s | 2.5 s |
  | youtu.be + next sentence | 8.6 s | 2.6 s |

- **No false positives.** Every rewrite was listed over 1,416 paragraphs of
  the repo's docs (163 rewrites) and 980 of its code (`os.path.join`,
  `node.js`, `install-hyprland.sh`...). Each one was a real URL or host.
- **Cost:** 41 ms for the 284 KB AUDIT.md. Adversarial inputs (50,000
  dotted labels, a 100 KB path, 30,000 brackets) take 2–17 ms, linear.
- **Tests:** `tests/test_sanitize.py` (7 tests: rewrites, untouched
  look-alikes, the sentence split after a URL) passes. `test_server.py` (30)
  and `test_english_g2p.py` (5) still pass.

**Highlighting, reasoned from the code, not measured on a page:**
- **The caption strip** shows the chunk as sent: "github dot com".
- **The Chromium extension** matches spoken words to the page's words in a
  12-word forward window. "github" and "com" find the URL's own words;
  "dot" finds none and keeps the highlight where it was. The path's words
  are then skipped, as before.
- **A pre-existing limit, not made worse:** a URL whose path holds more
  than about 10 words (a long query string) can push the next spoken word
  past that window. The read's highlight is then lost on the page. Before
  this change the whole URL was one unmatched token and the window had to
  cross the scheme and host words too.
- **Windows:** the highlighter's FindText can claim a later "dot" in the
  selection for the spoken "dot". This is the same risk as any spoken word
  missing from the screen. Untested on Windows.

**Deploy:** `systemctl --user restart kokoro-server`. **The restart cut off a
read in progress:** the command printed `/now` (`active: true`) and
restarted without checking it. Check `/now` first and stop if it is active.

### CHANGED 2026-11-16 (not released): Tk is optional on Omarchy, so a stock Omarchy needs no root step

**Why.** The marketplace listing carries `manual-setup` ("Standard install
cannot produce a functioning plugin"), added by hand at approval with no
reason given (#14706), so the catalog shows "Manual setup" with no install
command. OmaPicks takes only plugins the marketplace marks installable, so
it left Kokoro out of the `read-aloud` category it made at our request
(BVisagie/omapicks#44). Peers with a setup step are "Available": hikari112's
TTS sets itself up from its widget, as ours does, and calebhat's Read Aloud
and OmaYap run a `bin/setup` from a terminal. What our README showed first
was `sudo pacman -S --needed tk portaudio …`, and setup did stop without
Tk. Asked on #14997 whether this change is enough to drop the label; no
answer yet.

**Measured: Tk is the one package a stock Omarchy lacks.** `pactree -u -l`
over every package in Omarchy 4.5.0's `omarchy-base.packages` and
`omarchy-x86_64-only.packages` (162; 160 installed here, and the other two,
`fcitx5-table-extra` and `superwhisper-bin`, do not depend on Tk) gives 896
packages. Of setup's checks, portaudio (through ffmpeg → libopenmpt, among
others), wl-clipboard, jq, curl, libnotify, python and systemd are in it;
`tk` is not, and nothing installed here requires it (`Required By: None`).
Only the settings window (`tray.py`) and the caption strip (`overlay.py`)
use it.

**Change.**
- `kokoro_setup.check_system`: Tk is required only when `omarchy-shell` is
  not found (`omarchy()`). Everywhere else the Tk panel is the only
  settings window, so it stays required. Omarchy 4 has `omarchy-shell` in
  `/usr/bin` as well as `$OMARCHY_PATH/bin` (package `omarchy` 4.5.0).
- `install_services`: without Tk, no launcher entry (it opens the Tk panel),
  and the final message, which the "ready" notification shows, ends with
  "Captions and More settings also need Tk: sudo pacman -S --needed tk".
- `kokoroctl captions on` and `kokoroctl settings`: without Tk they print
  "The caption strip / The settings window needs Tk, which is not
  installed: <command>" to stderr and exit 1, instead of starting a Tk
  process that dies. The widget shows a failed command's stderr in its
  error line. More settings runs detached and the panel closes, so it also
  sends a notification. `captions off` and `settings --json` need no Tk.
  The check runs at each click, so installing Tk takes effect without a
  restart.
- README, `install.md`: the Omarchy install is `omarchy plugin add` alone,
  with Tk as an optional extra. `troubleshooting.md` has the message.

**Measured after**, in a `bwrap` mount namespace with `/dev/null` bound over
`/usr/lib/libtk8.6.so` (`import tkinter` → `ImportError: libtk8.6.so: cannot
open shared object file`, as without the package), the real probes, no mocks:
- the old `check_system` (HEAD): `SetupError: missing: Tk for the settings
  panel and caption strip. Install them with: sudo pacman -S --needed tk`;
- the new one: `has_tk False omarchy True`, passes;
- the new one with `/usr/bin/omarchy-shell` hidden too: the old error, Tk
  still required;
- `linux/kokoroctl captions on`: the message, exit 1, no `overlay.py`
  started (`kokoroctl status` `captions: false`);
- `linux/kokoroctl settings`: the message, exit 1, no `tray.py` started, and
  `notify-send` (a recording stand-in on `PATH`) got
  `-a|Kokoro read aloud|Tk is missing|The settings window needs Tk, …`.

A first try at the process check used `pgrep -f overlay.py` and reported
"running": it matched the shell whose own command line held that text.
`pgrep -f '[o]verlay\.py'` and `status` showed nothing ran.

**Tests:** `tests/test_setup.py`, 12 pass (system Python, everything
probed is replaced): Omarchy without Tk passes, elsewhere it does not,
Omarchy still requires the rest, the launcher is skipped and the message
names Tk, and kokoroctl's refusals, notification and unchanged paths.
`tests/test_server.py` still passes.

**Not tested:** a full setup on a machine without Tk (step 5 for real), and
the widget showing the refusal: its error line with this long message, and
the notification on the desktop. Both need Tk removed from a real session
(`sudo pacman -R tk`, then reinstall) or a fresh Omarchy.

---

### FIXED 2026-11-20 (not released): a selection's owner could stall the hotkey and grow its memory

**The finding** (HANCORE-linux, omacom/omarchy-plugin-marketplace#14997,
2026-11-19 22:32 UTC, review blocked at `c789c47`), Medium: "The Xwayland
selection reader retains every chunk and resets its wait on each
iteration, without a total byte or time limit (`linux/xselection.py:79–95`)."
The owner of a selection is whichever app set it last, and on X11 that is
any client.

**Verified in the code, and wider than reported.** In `xselection.py`:
- **INCR** (the transfer for large selections): the one-second deadline was
  reset before each chunk and every chunk was kept, so an owner sending a
  chunk a second for ever kept the read going for ever and the helper
  growing;
- **events**: `next_event` only looked at the clock while nothing was
  pending, and any client may change a property on our window, so a flood
  of unrelated PropertyNotify events kept it in the loop without a timeout;
- **one-shot properties**: `get_full_property` fetched the whole property,
  whatever its size.

Not in the report, the same class on the Wayland side, **which every read
on Omarchy takes** (`via=wl`, no python-xlib there):
- `grab()` ran `out=$(wl-paste ...)`, which copies until the owner closes
  the pipe, into a shell variable, with no time or byte limit;
- the watcher's `primary-changed` drained the selection with
  `cat >/dev/null`, waiting just as long, before it noted the window.

**Change.** The same two limits everywhere, so a read ends and holds a
bounded amount, whatever the owner does:
- `xselection.py`: one deadline for the whole INCR transfer
  (`TRANSFER` = 2 s, after `TIMEOUT` = 1 s for the answer); the deadline is
  checked before every event, pending or not; every property read asks for
  at most `MAX_BYTES` (1 MiB) and the INCR loop stops there. Text past it is
  cut at a character boundary (`utf8_prefix`: an incremental decoder holds
  back a half sequence; bytes that are not UTF-8 pass unchanged) and stderr
  says `xselection: cut at N bytes`, which the log shows as `err=`.
- `read_aloud.sh`: `timeout -k 1 $GRAB_SECS wl-paste ... | head -c $GRAB_BYTES`
  (3 s, `KOKORO_GRAB_SECS`; 1 MiB). After a timeout nothing is kept and the
  error says `wl-paste: no end after 3s`. The drain is `timeout -k 1 1 cat`.
- 1 MiB is 145 times the largest read in `read_aloud.log` (7,234
  characters, 2026-11-20), so no real read is affected. A selection past it
  is cut, not refused.

**Measured.**
- `tests/test_xselection.py` (stdlib, no X: a fake Xlib plays the owner,
  with a fake clock). The fix passes 11 of 11. The code before it
  (`XSELECTION=<copy of c789c47>`), on the same owners: an endless INCR was
  still being read past 64 MiB; ten bytes every 0.9 s were still being read
  after 600 fake seconds; an event flood had used 200,000 events and 200
  fake seconds without ending; a 2 MiB property came back whole. Ordinary
  reads (small, INCR in three chunks, unowned, refused) pass on both.
- `tests/test_read_aloud.py` (the real script, stand-ins on PATH, nothing
  sent to a server). The fix passes 4 of 4: an endless owner is cut at
  1,048,576 characters in under a second; an owner that never finishes ends
  after 1 s (`KOKORO_GRAB_SECS=1`) with nothing kept and "nothing selected";
  the watcher notes the window within 3 s while `yes` is still writing. The
  script before it (`READ_ALOUD=<copy>`) passes only the ordinary read: the
  other three were still running when killed at 15 s.
- The real `wl-paste` on this Omarchy desktop, through the new pipeline
  (byte count only): 17 bytes, rc 0, 2–3 ms, five runs.

**Not tested:** `xselection.py` against a real X server. This desktop has
no python-xlib, and it is the path GNOME takes (Fedora, input-remapper), so
it was checked only against the fake. What exit status the real `wl-paste`
gives when `head` closes its pipe was not measured either (the comment says
only that it stops). A hotkey read through the deployed script waits for
the user's next read: the binds and the watcher run `read_aloud.sh` from
this folder, so the change is live there.

**Next:** the fix is a new commit, so it needs its own update request; it
will also carry the five local commits (URL reading, Tk optional).

---

### DEPLOYED 2026-11-30: the extension runs in Zen (Firefox), signed by Mozilla as unlisted

**Measured in Zen 1.24b (Firefox 159), Omarchy, as a temporary add-on**
(`about:debugging`): word highlighting followed the voice on Wikipedia, the
popup opened, the page's selection colour went off during the read and came
back after (so `document.adoptedStyleSheets` from a content script works under
Firefox's Xrays), and `server.log` had **0** `refused` lines: the server
already let `moz-extension://` origins GET (`EXTENSION_ORIGINS`). PRIMARY
from Zen matched the page's selection word for word on the first try
(`read_aloud.log`, `via=wl`, 2428 chars).

**What the port took** (one manifest for both browsers, no second copy):
- `"background": {"scripts": [...]}` next to `service_worker`. Firefox runs
  MV3 background code only from `scripts`; Chromium 121+ ignores `scripts`
  when `service_worker` is present.
- `holdsFocus()` also tries `Element.openOrClosedShadowRoot()`, Firefox's
  content-script equivalent of `chrome.dom.openOrClosedShadowRoot`. Syntax
  checked only; no closed-shadow-root page was tried.
- `browser_specific_settings.gecko`: ID
  `kokoro-read-aloud@sayed-qutob-work.github.io` and
  `data_collection_permissions: {required: ["none"]}`, required for new
  add-ons since 2025-11-03; it only talks to 127.0.0.1. AMO accepted the key.
- 1.4: icons (PNG from `linux/kokoro.svg`, Chromium takes no SVG).

`web-ext lint` (10.8.0): 0 errors, 2 expected warnings
(`service_worker` ignored by Firefox; `chrome.dom.openOrClosedShadowRoot`
not in Firefox, guarded by `?.`).

**Zen enforces signing.** An unsigned `.xpi` was refused ("could not be
installed because it has not been verified") although Zen's defaults set
`xpinstall.signatures.required` to false and the profile does not override
it. So the pref is ignored, as in Firefox release builds. **Signed as
unlisted** on the maintainer's AMO account with
`npx web-ext@10.8.0 sign -s extension/chromium --channel=unlisted`
(keys in `~/.config/amo-api.env` as `WEB_EXT_API_KEY`/`WEB_EXT_API_SECRET`,
mode 600, never on the command line); approval took ~2 min each for 1.3 and
1.4. The signed 1.3 survived a Zen restart and still highlighted. Every
signed version needs a new `version`; an unlisted add-on does not
auto-update. `web-ext` leaves `extension/chromium/.amo-upload-uuid`
(gitignored; no secret in it).

**Not measured:** whether Firefox fills `sender.documentId` in `background.js`.
If not, the verdict key is `frameId/undefined`: still one frame per tab and
read, still a word-for-word match, but a frame that navigates mid-read keeps
its predecessor's verdict. Firefox itself (not Zen) was not tried. **On
Windows, do not install it in Firefox**: Firefox is highlighted through UIA
there already, so it would get two highlights.

### DEPLOYED 2026-12-02: in-place highlighting in kitty (Claude Code), the sentence and the word

**Why kitty.** The user reads about 99% of the time in a terminal (Claude
Code) or in Zen. Zen has had the extension since 2026-11-30. For the
terminal, kitty's *marks* recolour the characters themselves:
`kitten @ create-marker regex 1 PAT 2 PAT …` matches each pattern line by
line and paints every match with `markN_foreground`/`markN_background`. kitty
draws the marks in the same pass as the text, so they cannot lag or drift
off it.

**Measured (i5-12400F + RTX 4060 Ti desktop, Omarchy, kitty, Claude Code):**
- A `create-marker` round trip takes 14 ms. A whole per-word update
  (`get-text`, locate, mark) takes about 44 ms.
- The user ran the prototype in Claude Code. Every word was highlighted
  correctly, with no lag, and the highlight stayed on the right words
  through a scroll.
- **The first prototype followed the text, and that was wrong.** Claude Code
  runs in kitty's alternate screen and scrolls by redrawing, so kitty keeps
  no history of what scrolled away. After a scroll, a copy of the same words
  higher up was the only match on screen, and it got the highlight
  (user-reported).
  - The fix follows position instead. Each line with letters in it votes for
    the offset that lines the old screen up with the new one, and the shift
    needs 3 or more votes and a strict winner.
  - A word is then accepted only near the line of the last word found, moved
    by that shift, with a few lines of slack ahead for the read moving on.
  - The user confirmed the fix.
- **Not tried live yet:** the sentence band, the two word styles and the
  widget's menus. They were written after the user's test, and kitty was
  closed by then.

**How it runs.**
- `read_aloud.sh` starts `linux/kitty_highlight.py` (system python3, stdlib,
  detached) after every `/speak` that queued something, if kitty is running.
- It exits unless `terminal_highlight` is not `off` and a kitty window has
  the focus. kitty's `is_focused` is false while another app has the focus,
  so a read in Zen starts nothing.
- The socket is `KITTY_LISTEN_ON`, read from the environment of kitty's
  children in `/proc`. Omarchy's `/etc/xdg/kitty/kitty.conf` sets
  `allow_remote_control socket-only` and a `listen_on` per kitty.
- It polls `/now` every 30 ms. It maps the spoken words to the selection's
  words the way the extension's `mapChunk` does, and re-locates on each new
  word and every 0.25 s, to follow a scroll.
- It stops when the read ends (3 idle polls), when another read starts
  (`utt`), when a newer copy of itself starts (pidfile), or after 25 words
  never found. Its marks go with it.
- Its log, `kitty-highlight.log`, holds counts only, never text.

**One match only.** A mark is a regex, and kitty marks every match. Each
pattern is the target text with literal context on both sides, grown from 4
to 200 characters until it matches one place in the window's whole text.
The context is fixed-width, so Python's `re` (which kitty compiles marks
with) accepts the lookbehind. A row that appears twice identically gets no
pattern and no mark.

**Sentences.**
- They are split on the selected text (`/utterance`), not on the screen:
  - after `.!?…` plus any closing quotes and a space;
  - at a blank line;
  - before a list item or a heading.
- A lone line break never ends one, because a copy from a terminal breaks at
  every row. `paint.js`'s title and initial exceptions apply.
- The sentence's span on screen is found by walking out from the word's
  token, matching the selection's words one at a time.

**Colours** are set per read with `set-colors`, from the window's
`get-colors`:
- the sentence band: 16% of the foreground over the background;
- the word, style "background": `selection_foreground`/`selection_background`;
- the word, style "text": `color11` (else `color3`) over the band.

**Known limits:**
- A paragraph fully on screen twice when a read starts gets no highlight. It
  is a tie, and the helper never guesses.
- It works in kitty only. With another terminal focused it exits.
- `get-text --extent all` reads the whole scrollback on every update. That is
  cheap in Claude Code, which has none. It is unmeasured with a long shell
  scrollback, and a `shortcut:` comment marks it.

**The widget.**
- A row of two menus under the speed:
  - "Highlight in kitty": Sentence and word / Word / Sentence / Off.
  - "Word style": Background / Coloured text, greyed out unless a word is
    highlighted.
- They go through `kokoroctl set terminal_highlight=… terminal_style=…`,
  which only saves. The server never sees these keys.
- To keep the panel's height, the "Up" row moved into the Kokoro memory line
  ("… · up 3 h").
- Verified: after the shell restart the QML loaded with no error of its own,
  and the IPC call `highlight both` wrote both keys to `settings.json`. Not
  yet looked at on screen.

**`install-omarchy.sh` follows a link.** On this desktop the plugin folder
is a link into the user's dotfiles repo. The script's `rm -rf DEST` and
`mv STAGE DEST` would have replaced the link with a plain folder, so it now
resolves the link and deploys into the folder it names. Verified: the link
survived the deploy.

**The OCR route: researched first, deferred, not rejected.** For apps with
no text interface (Obsidian), the plan was OCR of the screen around the
selection. RapidOCR PP-OCRv5 on this desktop:

| 1600×900 frame | GPU | CPU |
|---|---|---|
| Detection | 54 ms | 589 ms |
| Detection + recognition | 160 ms | 1980 ms |
| Word boxes | +17 ms | — |

- An 800×450 crop: detection took 35 ms on the GPU and 394 ms on the CPU.
- Word boxes from the recogniser's character positions put the right word
  under 612 of 612 synthetic words.
- It was not built, because kitty and the extension cover where the user
  reads. **Obsidian is the open case.**

### CHANGED 2026-12-02: kitty's highlight colour is the user's choice

**The user tried the sentence and word marks live: they apply and work.**
But they found the colours poor, "especially with this theme". The colours
came from the theme:
- the word in the theme's selection colours;
- the "text" style in `color11`;
- the band at 16% of the foreground.

In the theme in use, the selection background is its foreground grey
(`#c8c8c8`) and `color11` is pink, so the word was a solid grey block.

**Now one colour and a strength, the extension's model** (`paint.js`):
- `terminal_color`: any `#rrggbb`, default `#3d5afe`.
- `terminal_strength`: 10–70 %, default 35.
- The word gets the colour laid over the background at the strength. The
  sentence gets it at 45% of the strength, and in "both" the word is laid
  over the sentence's band. kitty has no transparency, so `palette()` mixes
  the layers.
- The letters keep whichever of the theme's foreground and background has
  the higher WCAG contrast on the result, so strong light colours get dark
  text.
- In the "text" style the word's letters are the colour itself, and the
  contrast is the user's to pick.
- The theme only supplies the background and foreground.

**A change applies mid-read.** The helper checks `settings.json`'s mtime on
each poll and re-applies the colours and the mode, so a colour can be tuned
during a long read. Verified:
- unit tests for the colour layering and the contrast choice;
- the widget's IPC `highlightColor`/`highlightStrength` wrote
  `settings.json`.

Not yet seen in kitty.

**The widget.** Kitty's settings fold under one line, "Highlight in kitty ·
<mode>" with a dot of the colour, so the closed panel is shorter than with
the two menus. Opened, it shows:
- the two menus;
- seven swatches (Blue, Purple, Pink, Orange, Yellow, Green, Teal);
- a colour set by hand, shown as an extra "Custom" swatch;
- the strength slider.

Keyboard rows: 3 is the line (Enter opens it), then 4 the menus, 5 the
swatches and 6 the strength (Left/Right). Rows 4–6 are skipped while the
line is closed. The QML loaded with no error; the opened view has not been
looked at on screen.

### FIXED 2026-12-03 (not released): text could take minutes of CPU before it was read

**The finding** (HANCORE-linux, #14997, 2026-12-03 18:48 UTC, reviewing
`92dec7e`), Medium: "`tts_server.py:418–432` repeatedly rescans a URL
while trimming delimiters. Reading long selected text can consume quadratic
CPU before playback despite the clipboard byte limit."

**Verified, and wider than reported.** `_url_end` recounted the URL's
brackets for every character it trimmed: 256 KB of `)` after a URL took
21 s, and 4× the length took 16× the time, so about 6 minutes at the 1 MiB
read cap. A sweep of `split_atoms` (everything `/speak` does before the
model) over 1 MiB of 35 hostile patterns found three more, each over 15 s:
- **a long clause** (letters with no space or punctuation): every 240-char
  cut re-weighed the whole rest (`wlen(c)`) and copied it (`c[cut:]`);
- **blank lines**: the list-marker rule `^[\s>]*` let `\s` cross newlines,
  so every line start scanned the rest of the text;
- **a run of emoji or one other script**: `letters()` grew each run with
  `+=` on a string held in a list, which CPython copies every time.

**Change.** `_url_end` keeps each closer's excess over its opener as a
running count (an opening bracket stops the trim, so only closers change).
`split_atoms` weighs and slices only the next `CHUNK_CHARS + 1` characters,
the most a cut can need since every character weighs at least 1. The
list-marker indent is `(?:[^\S\n]|>)*`, one line only. `letters()` collects
lists and joins them once.

**Measured.**
- All 35 patterns at 1 MiB: 0.15–0.7 s each. Chunking 1 and 4 MiB: 0.2 and
  0.8 s (linear).
- Same output as before: `_url_end` on 200,000 random URLs, `split_atoms`
  on 3,000 random texts without list markers. With list markers, one
  difference (59 of 3,000): a quote line holding only `>` right above a
  list item kept its `>`, which the old rule's newline crossing dropped by
  accident; a `>` above ordinary text was always kept. misaki gives `>` no
  phonemes (measured), so nothing new is heard. A text of nothing but `>`
  and list markers now gives `atoms=1`, not 0.
- `tests/test_sanitize.py`: the four shapes at 1 MiB each, under 5 s
  (0.2–0.4 s here); the old code did not finish within 90 s.

### FIXED 2026-12-04 (extension 1.5, signed unlisted): the next text could not be selected mid-read

**The report** (user, Zen): while a read was going, selecting the next text
did not work; the old selection came back when the read ended, and they did
not want it kept at all. `read_aloud.log` shows it: during a read of 521
characters (19:56:04) the hotkey found PRIMARY empty (19:56:17), then the old
text again (19:56:25, `stale=1`).

**Why** (from the code; the browser itself was not instrumented): 1.4 did not
clear the selection during a read, it only made `::selection` transparent
(2026-11-13). So a new selection was invisible until the read ended, and the
old one was still there, unseen: a drag that starts inside a selection drags
the text away instead of selecting. And `selectionchange` was ignored while
active, so even a new selection that took was never the next read's snapshot;
the relay, judging that read against the old text, refused the tab.

**Now** (`content.js`):
- when a read starts in a frame, that frame's selection is cleared
  (`removeAllRanges()`); the snapshot holds its own Ranges, so the highlight
  is unaffected. The `::selection` sheet is gone and nothing is restored.
- a selection made mid-read becomes the snapshot at once and ends the
  current read's highlight; the voice goes on, and the next hotkey read is
  highlighted. Keeping both (old highlight until the new read starts) would
  need the relay to say which text matched, more than
  `active`/`text`/`words`/`word`, so it was not done.
- an answer to a poll sent before the selection changed is dropped, or it
  would clear the new selection.

`node tests/test_extension.mjs`: three new cases run `content.js` in a vm
with a stand-in page; the third fails with the guard removed (checked).
1.5 signed as unlisted the same day (approval ~5 min). AMO first refused
the upload with a 403 until the account owner accepted the new Distribution
Agreement at `addons.mozilla.org/…/developers/addon/api/key/`: if signing
fails that way again, it needs the user, not a new key. The signed `.xpi`'s
scripts are byte-identical to the commit (AMO only reformats
`manifest.json`). **Confirmed in Zen by the user** (1.5 installed from the
signed `.xpi`, 2026-12-04): the next text can be selected mid-read and is
read with its highlight.

### CHANGED 2026-12-08: kitty's sentence has its own style, and its full strength alone

**The user's report:** "the terminal no longer highlights", especially in
Claude Code. They mostly read with the whole sentence's text coloured, and
"suddenly I can't".

**What the log and the live colours showed** (not a guess):
- `kitty-highlight.log`: every read was still marked (20:30: 5 of 6 words).
- The settings, saved 2026-12-07 17:51 from the widget: `sentence`, the
  `text` style, `#00c853` green, strength **10**.
- The style was the word's only, so in "Sentence" mode it coloured no
  letters: the sentence only ever had a band.
- That band was at 45% of the strength even with no word over it, so 4.5%
  green. `get-colors` read `mark2_background #1d2630` on `#1e1e2e`.
- `paint.js` draws a sentence alone at the full strength. The 45% is only
  for the sentence under a word, so kitty disagreed with it.

**The change:**
- New key `terminal_sentence_style`, `background` | `text` (default
  `background`, so nothing changes for anyone who doesn't set it).
- `text` = the sentence's letters in the colour, on the terminal background.
- A sentence alone takes the full strength, as `paint.js` does.
- In "both" with the two styles `text`, the word gets its box with the
  contrasting letters: coloured letters inside coloured letters can't be
  told apart.
- Widget: "Highlight" now fills its own row (4), with "Word style" and
  "Sentence style" side by side under it (5). Swatches moved to row 6,
  strength to 7. Each style is greyed out when its part isn't marked.
- IPC `sentenceStyle`; kokoroctl accepts the key.

**Verified:**
- unit tests: the sentence alone at full strength, sentence text, text in
  text, bad values;
- `kokoroctl set terminal_sentence_style=bold` is refused;
- the shell restarted with no QML error from the plugin;
- the widget's IPC `sentenceStyle` answered and wrote `settings.json`, so
  the new QML is the loaded one.

Not yet seen in kitty or in the opened panel.

### FIXED 2026-12-12 (not released): the hotkey checked the port, then sent on another connection, through any proxy

**The finding** (HANCORE-linux, #14997, reviewing `4d8ccb4`), Medium: "the
URL-trimming fix is confirmed. Read-aloud checks the listening account
before opening a separate request, so it can still send selected text to a
different peer or an environment proxy. Please verify the connected
loopback peer before sending the selection and disable proxies on that
route." (`read_aloud.sh:201–235`). It was written as an **edit** of the
reviewer's 2026-12-03 18:48 comment, at 23:11, after our 20:11 reply; an
edit sends no notification, so it went unanswered and the request was
closed as not planned on 2026-12-12 02:42 UTC after seven days.

**Mechanism.** The 2026-11-14 fix listed the port's listeners in
`/proc/net/tcp`, then curl opened its own connection. Two holes:
- between the two, our server could end and another account bind the port
  (the gap that entry already named as left);
- curl honours `http_proxy`/`HTTPS_PROXY`/`ALL_PROXY`, so with a proxy in
  the environment the selection went to the proxy, never to the server.

**Measured before** (`HEAD:read_aloud.sh`, stand-in `wl-paste` returning
"The code is four eight two one", `http_proxy` = a listener on another
port): the proxy received `POST http://127.0.0.1:<port>/speak` with
`{"text": "The code is four eight two one"}`; our server received nothing.

**Change.**
- New `loopback.py` (stdlib, system Python). `post()` connects to
  127.0.0.1, looks up the uid of the server's end of **that** connection
  (sock_diag, `/proc/net/tcp` as fallback: the two lookups moved here from
  `tts_server.py`, which now imports them), and sends on the same socket
  only if it is ours. `http.client`, so no proxy is ever consulted.
- Exit 3 = another uid, 4 = the kernel does not say: nothing sent, the old
  notifications. `localhost` is connected as 127.0.0.1 (it may resolve to
  `::1`, which another account could hold) with `Host: localhost:<port>`
  kept. Other hosts are refused (2): the server answers only 127.0.0.1.
- `read_aloud.sh` pipes the JSON to it instead of curl; `port_owners` and
  the `/proc/net/tcp` precheck are gone. `/stop` (no text) keeps curl with
  `--noproxy '*'`.
- Another account's listener now sees a connection (we must connect to ask
  whose it is) but not one byte.

**Measured after.**
- The same proxy run: the proxy received nothing; the server got the text.
- One lookup right after `connect()` finds our server's end every time:
  0 misses in 20,000 (lookup 0.014 ms median), 0 in 50,000, and 0 in
  20,000 with all 12 cores busy (p99 1.7 ms). A first run showed 10 misses
  in 20,000 as uid 0, but that test's server closed each connection at
  once; a closed socket has no owner. With a server that keeps the
  connection open, as Flask does, none. So there is no retry.
- The live server (old code still running) took `/stop` through
  `loopback.py`, via 127.0.0.1 and via `localhost` with a dead proxy set.

**Tests.** `tests/test_loopback.py`: our server gets the body and the
answer, `Host` kept for `localhost`, a proxy in the environment is never
contacted, 300 sends in a row never refused, nothing listening = 1, a
non-127.0.0.1 URL = 2, and another account's listener (`unshare
--map-auto`, uid 100000) = 3 and **0 bytes received**.
`tests/test_read_aloud.py` `Sending`: the real script, with a proxy set,
reaches our server and not the proxy; against the old script it fails
(server got `[]`). `tests/test_server.py`: the hotkey's squatter test now
allows an empty connection and still forbids any byte. All suites pass.

**Not changed.** The Python clients (`kokoroctl`, `tray.py`, `overlay.py`,
`linux/kitty_highlight.py`) use `urllib`, which also honours an environment
proxy for 127.0.0.1 (measured: `proxy_bypass("127.0.0.1")` is False with
`http_proxy` set and no `no_proxy`). The caption strip and kitty's
highlighter GET `/now` and `/utterance`, the text being read. The reviewer
named only the hotkey's route.

### ADDED 2026-12-14: one-step Windows setup (`windows/setup.ps1`)

Tested in the Windows 11 Pro VM (build 26200, KVM, no GPU, Smart App
Control in evaluation mode), with a zip of the working tree (`KOKORO_ZIP`)
and the script run as `irm | iex` runs it (`Get-Content -Raw | iex`):
- **Run 1** (old AutoHotkey and VC++ runtime present): installed in 152 s,
  the server answered about 45 s after `start_tts.vbs`. CPU build:
  **Paradee on Windows, `measured_rt` 25.5**, 45-59x RT per chunk. Sizes:
  `env\` 0.36 GB, `.uv\` 0.40 GB (Measure-Object counts hardlinks twice),
  `models\` 0.01 GB.
- **Run 2** (machine-wide AutoHotkey and the VC++ runtime removed first):
  VC++ downloaded, signature valid, installed through one UAC prompt (both
  registry views then `Installed=1`); AutoHotkey from the pinned zip,
  started per-user by `start_tts.vbs`; the re-run over the existing
  install took 15 s.
- **Hotkey**, pressed inside Windows (Ctrl+Alt+R typed on the Omarchy host
  goes to the host's own Kokoro): first sound 54 ms after the hotkey,
  Notepad painted 13/13 words. The user saw the highlight.
- **Uninstall** from Settings > Apps: no folder, AutoHotkey, Apps entry or
  shortcuts left.

Found on the way: the runtime is now listed as "Microsoft Visual C++ v14
Redistributable (x64)", not "2015-2022". `AutoHotkey64.exe` 2.0.34 is
**NotSigned**; its pinned zip's SHA-256 is the one on the GitHub release and
matches autohotkey.com's. Not tested: the GPU build through setup, and Smart
App Control fully on (setup stops before installing anything).

## 9. Accepted trade-offs (settled — reopen only with new information)

- **Bottom caption strip — NARROWLY REOPENED 2026-07-22.** "No bottom
  transcript" (2026-07-17) still stands for everything the in-place
  highlighter can reach. The user has since asked for a caption box **as a
  fallback for the surfaces it cannot reach** — VS Code's terminal (§6, proven
  impossible; Windows Terminal is reachable, §8 2026-10-19) and pages where
  anchoring fails: a few lines of text at the
  bottom of the screen with the **sentence** being read highlighted. Deferred,
  not started; the requirements and the open design questions are in
  `plan.md` → "Deferred work" → D1. The load-bearing constraint: it must
  appear *only* when in-place highlighting is not working, or it silently
  becomes the transcript that was rejected.

- **START — superseded 2026-07-17 (§5 item 7):** now = synthesis of the whole first
  clause (observed 1332ms on a 76-char clause; short clauses still ~500–600ms). The
  user explicitly traded start latency for steady flow. Historical figure below:
- **START ≈ 500–600ms** (re-opened and improved 2026-07-16; was 640–800ms nominal,
  1103–1461ms observed on real text). It is ~100% chunk-0 synthesis: 104ms fixed +
  248ms per second of first-chunk audio. `FIRST_CHUNK_AUDIO` is the knob; the CPU
  floor for a usable opening (~1s of audio) is ~350ms. Going materially below that
  needs a GPU (§6 — reconsider on an RTX 3090).
- **G Hub macro** (mouse button: click-down → on release, click-up + Ctrl+Alt+R) works.
  Its ~50ms keystroke delay was tuned out but is **invisible to `START`**, which is
  measured server-side from when Flask receives the POST. Measuring it would require
  timestamping in AHK and sending it with the text.
- **AHK sends Ctrl+C internally.** Windows has no other way to read a selection. The
  clipboard is saved and restored, and it only fires on the hotkey.
- **`KeyWait` + `Sleep(40)` in the AHK** are load-bearing: G Hub releases Ctrl+Alt a few ms
  *after* the handler starts, so without the wait the app receives Ctrl+Alt+C and never
  copies. Do not remove.

---

## 10. How to open the next session

Attach this file and `C:\kokoro\tts_server.py`, then say:

> Continuing a local Kokoro TTS read-aloud project on Windows 11. Full audit attached.
> The budget-driven chunking rewrite in §8 is deployed but unverified — I'm starting there.
> Please read §4 (measured facts) and §6 (rejected options) before suggesting anything.

**Ask the new session to honour §4.** The single largest source of wasted time here was
confident performance estimates that turned out wrong — 20x RT (actual: 4.03x), GPU saving
200ms (actual implication: ~2000ms), kokoro-onnx 2–3x faster (actual: 4% slower). The
instrumentation exists so nothing has to be guessed. Every number in §4 came from this
machine and should be treated as fact; anything not in §4 should be measured, not assumed.
