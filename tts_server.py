r"""
Local read-aloud server.  POST text, it speaks.

    env\Scripts\python.exe tts_server.py

Endpoints:
    POST /speak    {"text": "..."}
    POST /stop     {}
    POST /config   {"voice":..., "model_speed":..., "playback_speed":..., "pause":...}
    GET  /config
    POST /devices  {}   re-scan the output devices; GET only lists them
    GET  /now, GET /utterance

Only local programs may call it: every POST must be application/json, and
requests from web pages are refused (see _only_local_programs).
"""

import json
import os
import re
import socket
import struct
import sys
import time
import queue
import threading
import unicodedata
from collections import deque

import numpy as np
import sounddevice as sd
from flask import Flask, request, jsonify

sys.dont_write_bytecode = True     # no __pycache__ next to the code, see paths.py
import paths                       # noqa: E402
import model_files                 # noqa: E402

_ROOT = os.path.dirname(os.path.abspath(__file__))

# ======================= TUNE THESE =======================
ENGINE = "auto"           # "auto" = Kokoro on the GPU when torch sees one,
                          # else Paradee-8M. Kokoro no longer runs on the CPU:
                          # Paradee does that ~10x faster (AUDIT 2026-11-01).
                          # "paradee" = Paradee-8M on the CPU: 40x RT on one
                          # thread of the i5-12400F, Kokoro 4.6x on all six.
                          # Four voices.
                          # "torch" = kokoro (PyTorch), wherever torch puts it
                          # "onnx"  = kokoro-onnx: 3.89x RT vs torch's 4.03x,
                          # on the ORIGINAL desktop (AUDIT 4); never faster.
                          # The KOKORO_ENGINE environment variable overrides
                          # this for one run (a systemd drop-in, like CPU mode).

ONNX_MODEL  = os.path.join(_ROOT, "kokoro-v1.0.onnx")
ONNX_VOICES = os.path.join(_ROOT, "voices-v1.0.bin")

KOKORO_VOICE = "af_heart"

OUTPUT_DEVICE = None      # None = follow the Windows default output device.
                          # Otherwise "<hostapi>|<device name>", e.g.
                          # "MME|Headphones (Realtek(R) Audio)". Set from the
                          # tray Settings panel; stored in settings.json.

MODEL_SPEED = 1.15        # what Kokoro itself is asked for. KEEP <= 1.3.
# Past ~1.3 Kokoro cannot articulate: garbled onsets and endings (AUDIT S6).
# Enforced on every way in: settings.json at boot and POST /config.
MODEL_SPEED_MIN, MODEL_SPEED_MAX = 0.5, 1.3
PLAYBACK_SPEED = 1.8      # WSOLA time-stretch after synthesis. Pitch-preserving.
                          # Real speed = MODEL_SPEED * PLAYBACK_SPEED

SENTENCE_PAUSE = 0.1      # silence after a real sentence end (never stretched)
CUT_PAUSE = 0.03          # silence after a mid-sentence chunk cut. Kokoro pads
                          # every synthesis with ~280ms leading / ~450ms trailing
                          # silence (measured); it is trimmed off and replaced
                          # with one of these two, so boundaries stay tight.

FIRST_CHUNK_AUDIO = 2.0   # seconds of audio in the opening chunk. This sets
                          # START latency: ~104ms + 248ms per second of audio.
                          # Sized in audio seconds, not chars, because density
                          # swings 4x between texts (same lesson as the ramp).
CHUNK_CHARS = 240         # ceiling on any chunk (speech-weighted chars).
MIN_CHUNK_CHARS = 25      # floor, so a tight budget can't produce 3-word chunks.
SAFETY = 0.7              # spend only this fraction of the playback budget on
                          # the next chunk. Lower = fewer gaps, choppier ramp.

VERBOSE = True            # log synth speed, targets, gaps

HOST, PORT = "127.0.0.1", 5111
PREFETCH = 2
# ==========================================================
# There is NO chunk-ramp multiplier any more. Chunk size is derived at runtime
# from how much unplayed audio is banked, using density (seconds of audio per
# character) and throughput (x realtime) measured live from this machine.
# Both are learned; neither is assumed.
#
# American English 'a'  af_heart af_bella af_nicole af_aoede af_kore af_sarah
#                       af_nova af_sky af_alloy af_jessica af_river
#                       am_michael am_fenrir am_puck am_echo am_eric am_liam
#                       am_onyx am_adam
# British English  'b'  bf_emma bf_isabella bf_alice bf_lily
#                       bm_george bm_fable bm_lewis bm_daniel


SETTINGS_FILE = paths.SETTINGS
CALIB_FILE = paths.CALIBRATION


def load_user_settings():
    """Apply settings.json (written by tray.py) over the constants above.

    /config alone is in-memory, so before this existed every restart silently
    reverted the user's tuning to whatever a past session hardcoded. The tray
    panel is the UI for these; this is what makes them stick."""
    global KOKORO_VOICE, MODEL_SPEED, PLAYBACK_SPEED
    global SENTENCE_PAUSE, FIRST_CHUNK_AUDIO, OUTPUT_DEVICE
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return
    except Exception as e:
        print("settings.json unreadable, using defaults:", e, flush=True)
        return
    try:
        KOKORO_VOICE = str(d.get("voice", KOKORO_VOICE))
        MODEL_SPEED = min(MODEL_SPEED_MAX, max(MODEL_SPEED_MIN,
                                              float(d.get("model_speed", MODEL_SPEED))))
        PLAYBACK_SPEED = max(0.3, float(d.get("playback_speed", PLAYBACK_SPEED)))
        SENTENCE_PAUSE = max(0.0, float(d.get("pause", SENTENCE_PAUSE)))
        FIRST_CHUNK_AUDIO = max(0.3, float(d.get("first_chunk_audio",
                                                 FIRST_CHUNK_AUDIO)))
        OUTPUT_DEVICE = d.get("output_device", OUTPUT_DEVICE) or None
        print(f"settings.json: voice={KOKORO_VOICE} "
              f"speed={MODEL_SPEED}x{PLAYBACK_SPEED} "
              f"pause={SENTENCE_PAUSE} first={FIRST_CHUNK_AUDIO} "
              f"out={OUTPUT_DEVICE or 'system default'}", flush=True)
    except Exception as e:
        print("settings.json has a bad value, using defaults:", e, flush=True)


def list_output_devices():
    """Every device that can play audio, with a stable spec string.

    The same physical output shows up once per host API (MME, DirectSound,
    WASAPI, WDM-KS), so the host API is part of the identity, not noise."""
    try:
        default_idx = sd.default.device[1]
    except Exception:
        default_idx = None
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d.get("max_output_channels", 0) <= 0:
            continue
        try:
            api = sd.query_hostapis(d["hostapi"])["name"]
        except Exception:
            api = "?"
        out.append({"index": i, "name": d["name"], "hostapi": api,
                    "spec": f"{api}|{d['name']}",
                    "channels": d["max_output_channels"],
                    "is_default": i == default_idx})
    return out


def resolve_device(spec):
    """Device INDEX for a stored spec, or None to follow the Windows default.

    Specs are stored as "<hostapi>|<name>", never as an index. PortAudio
    indices shift whenever a device appears or disappears -- which on a laptop
    is every time headphones are plugged in, i.e. exactly the situation this
    setting exists to survive. A spec that no longer resolves falls back to
    the system default rather than failing to speak at all."""
    if not spec or str(spec).strip().lower() in ("default", "none", ""):
        return None
    api, sep, name = str(spec).partition("|")
    if not sep:
        api, name = "", api
    devs = list_output_devices()
    for d in devs:
        if d["hostapi"] == api and d["name"] == name:
            return d["index"]
    for d in devs:
        if d["name"] == name:
            return d["index"]
    # MME truncates device names to 31 characters ("DELL U2422HE (HD Audio
    # Driver f"), so an exact match can legitimately fail across host APIs.
    for d in devs:
        if d["name"][:31] == name[:31]:
            return d["index"]
    print(f"output device {spec!r} not found -- using system default",
          flush=True)
    return None


def load_calibration(device):
    """Last session's learned (density, rt) on `device`, or (None, None).

    These are MEASURED properties of this machine, not preferences, and they
    take ~10 chunks of EMA to converge. Starting every boot from a hardcoded
    guess is what made the first read of a session mis-plan: the old default
    was 4.0x RT, measured on a 6-core desktop, while this laptop does ~1.7x.
    An rt guessed too HIGH over-fills chunks and starves playback, so a stale
    value is clamped rather than trusted outright.

    Kept per device since 2026-10-07, when `linux/kokoroctl cpu` made the
    device switchable: the same desktop measures ~66x RT on its GPU and
    ~4.6x on its CPU, so one shared value seeds every switch with the other
    device's speed. A file from before that has no `by_device` and is read
    as it always was."""
    try:
        with open(CALIB_FILE, encoding="utf-8") as f:
            d = json.load(f)
        if "by_device" in d:
            d = d["by_device"].get(device)
            if not d:
                return None, None
        return float(d["density"]), float(d["rt"])
    except Exception:
        return None, None


def save_calibration(density, rt, device):
    try:
        try:
            with open(CALIB_FILE, encoding="utf-8") as f:
                per = json.load(f).get("by_device") or {}
        except Exception:
            per = {}
        per[device] = {"density": round(density, 5), "rt": round(rt, 3),
                       "saved": time.strftime("%Y-%m-%d %H:%M:%S")}
        tmp = CALIB_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"by_device": per}, f, indent=1)
        os.replace(tmp, CALIB_FILE)
    except Exception:
        pass


_CLAUSE = re.compile(r"[,;:]\s")

# Words a chunk must not end on when cut at a bare word boundary. Kokoro
# treats any cut as a sentence end and lengthens the final word 2-4x
# (measured 2026-07-17: "the" 0.087s whole -> 0.350s cut); a drawn-out
# stranded function word is the worst-sounding case, so the cut backs up
# past these.
_STOP_TAIL = {"a", "an", "the", "of", "to", "in", "on", "at", "for", "and",
              "or", "but", "nor", "with", "that", "as", "by", "from", "is",
              "are", "was", "were", "be", "been", "his", "her", "its",
              "their", "this", "these", "those", "my", "your", "our", "he",
              "she", "it", "they", "we", "i", "you", "not", "so", "if",
              "than", "then", "when", "while", "which", "who", "whose"}

# Digits and currency symbols expand ~5-7x when read aloud ("2024" ->
# "twenty twenty four", "%" -> "percent"). This is the main source of the
# 4x audio-per-char swing, so all chunk sizing uses weighted chars.
_CHAR_WEIGHT = {c: 5 for c in "0123456789"}
_CHAR_WEIGHT.update({c: 7 for c in "$%€£"})


def wlen(text):
    """Length in speech-weighted characters."""
    return sum(_CHAR_WEIGHT.get(c, 1) for c in text)


def windex(text, wlimit):
    """Index where cumulative speech weight exceeds wlimit."""
    acc = 0
    for i, c in enumerate(text):
        acc += _CHAR_WEIGHT.get(c, 1)
        if acc > wlimit:
            return i
    return len(text)


def cut_point(text, limit):
    """Where to slice an oversized sentence: the last clause boundary in the
    back half of the window if there is one, else the last space. Kokoro
    treats a cut as a sentence end and drops pitch, which is least damaging
    at a natural pause."""
    best = -1
    for m in _CLAUSE.finditer(text, 0, limit):
        best = m.end() - 1
    if best >= limit // 2:
        return best
    cut = text.rfind(" ", 0, limit)
    while cut > limit // 4:
        prev = text.rfind(" ", 0, cut)
        if text[prev + 1:cut].lower().strip("\"'(),;:") not in _STOP_TAIL:
            break
        cut = prev
    return cut


_NON_ASCII = re.compile(r"[^\x00-\x7F]+")
# CJK and fullwidth punctuation and the ideographic space. misaki is silent
# on all of it (measured), so dropping it changes no audio; left behind by
# the letters it punctuated, it would make a chunk of nothing.
_CJK_PUNCT = re.compile("[\u3000-\u303F\u30FB\uFF01-\uFF0F\uFF1A-\uFF20"
                        "\uFF3B-\uFF40\uFF5B-\uFF65]+")


def _script(ch):
    """The script a letter is read as: "latin", or the first word of its
    Unicode name ("GREEK", "CYRILLIC", "CJK", "HIRAGANA"...). Judged on the
    NFKC form, so styled maths letters, ligatures and fullwidth Latin count
    as Latin, and misaki does read those as plain text. The spacing
    modifiers (U+02B0-02FF: ʼ ʻ ˈ) count as Latin too."""
    nf = unicodedata.normalize("NFKC", ch)
    if nf.isascii() or "\u02B0" <= ch <= "\u02FF":
        return "latin"
    name = unicodedata.name(nf[0], "")
    return "latin" if "LATIN" in name else name.split(" ")[0]


def skip_unreadable(text):
    """Drop what the English pipeline would spell out instead of reading.

    Every text goes through the American English pipeline, which reads
    other scripts letter by letter: Unicode names ("hebrew shin hebrew
    lamed"), "Japanese letter" per kana, or eSpeak's language markers spoken
    aloud for Hindi and Korean (AUDIT 2026-10-17). So the letters of every
    script but Latin are skipped, with their combining marks, generalizing
    the Arabic rule of 2026-10-11 (a Piper Arabic voice was tried and
    rejected by ear). So is the punctuation of a script that was skipped:
    "DEVANAGARI DANDA" is read as "danda", "HEBREW PUNCTUATION MAQAF" as
    "hebrew makaf". Digits stay: misaki reads Arabic-Indic ones as numbers.

    A lone Greek letter stays. It is read as its name ("alpha", "pi",
    "delta"), which in English text is what it means; Greek words go.
    Per-language pipelines that read these properly are planned for v0.3.0.
    """
    dropped = set()

    def letters(m):
        groups = []                     # [script, [chars], letter count]
        for ch in m.group():
            cat = unicodedata.category(ch)
            if cat[0] == "M" and groups:
                groups[-1][1].append(ch)    # a mark goes with its letter
                continue
            script = _script(ch) if cat[0] == "L" else None
            if groups and groups[-1][0] == script:
                groups[-1][1].append(ch)    # += on a str in a list copies it: quadratic
                groups[-1][2] += 1
            else:
                groups.append([script, [ch], 1])
        out = []
        for script, chars, n in groups:
            if script in (None, "latin") or (script == "GREEK" and n == 1):
                out.append("".join(chars))
            else:
                dropped.add(script)
                out.append(" ")
        return "".join(out)

    def punctuation(m):
        return "".join(
            " " if unicodedata.category(ch)[0] in "PS"
            and unicodedata.name(ch, "").split(" ")[0] in dropped else ch
            for ch in m.group())

    text = _NON_ASCII.sub(letters, text)
    if dropped:
        text = _NON_ASCII.sub(punctuation, text)
    return _CJK_PUNCT.sub(" ", text)


# Emoji are read by name ("red heart", "grinning face"), so they are skipped
# too. Python has no Emoji property, so: the emoji blocks (pictographs,
# emoticons, flags, Misc Symbols, Dingbats, arrows and stars), the emoji
# scattered elsewhere, and any other non-ASCII symbol that U+FE0F turns into
# an emoji -- except (c) (r) (tm), which stay read as words, like degrees,
# fractions and lone Greek letters.
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF"
                    "\u231A\u231B\u2328\u23CF\u23E9-\u23F3\u23F8-\u23FA"
                    "\u24C2\u25AA\u25AB\u25B6\u25C0\u25FB-\u25FE"
                    "\u2934\u2935\u203C\u2049\u3297\u3299]"
                    "|[^\x00-\x7F\u00A9\u00AE\u2122]\uFE0F")
# What is left of an emoji sequence: presentation selector, keycap frame and
# flag tags, removed outright so the 1 of a keycap 1 still reads; and the
# zero-width joiner, which becomes a space, as misaki already read it.
_EMOJI_GLUE = re.compile("[\uFE0F\u20E3\U000E0020-\U000E007F]")


def skip_emoji(text):
    return _EMOJI_GLUE.sub("", _EMOJI.sub(" ", text)).replace("\u200d", " ")


# A URL is read as its host alone: "https://www.github.com/a/b?c=1" says
# "github dot com". misaki spells a whole URL out ("H T T P S colon slash
# slash github, com slash ..."): 155 phonemes for one GitHub link, 194 for a
# search URL, and it swallows the full stop after one (AUDIT 2026-11-14).
# A URL is anything with a scheme, anything starting "www.", or a bare host
# under one of these top-level domains ("github.com/a/b", "Booking.com").
# The list leaves out the ones that are also file extensions (.sh, .md,
# .app) or English words (.me, .be, .us), and a bare host must not follow
# a word, "@", "/" or ".", so emails (which misaki already reads as "at"
# and "dot") and file paths are left as they are.
_TLDS = "com|org|net|edu|gov|io|dev|ai|co|uk"
_URL_CHAR = r"[^\s<>\"'`]"
_URL = re.compile(
    r"(?P<lt><)?(?P<url>"
    r"(?<!\w)(?i:https?|ftp)://" + _URL_CHAR + "+"
    r"|(?<![\w./@-])(?i:www\.[a-z0-9])" + _URL_CHAR + "*"
    r"|(?<![\w./@:-])(?i:(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+)"
    r"(?:" + _TLDS + r")(?![\w-])(?::\d+)?(?:[/?#]" + _URL_CHAR + "*)?"
    r")(?(lt)>)")
# A markdown link or image to a URL is read as its text. misaki drops the
# target too, but not one with brackets in it (Wikipedia's
# ".../Python_(language)"), and the caption strip shows the text as sent.
# The text holds no bracket, so in a badge, [![alt](image)](link), the image
# goes first and the link on a second pass.
_MD_LINK = re.compile(r"!?\[([^\[\]\n]+)\]\(\s*<?(?:(?:https?|ftp)://|www\.)"
                      r"[^\s()<>]*(?:\([^\s()<>]*\)[^\s()<>]*)*>?"
                      r"(?:\s+\"[^\"\n]*\")?\s*\)", re.I)
_CLOSES = {")": "(", "]": "[", "}": "{"}


def _url_end(url):
    """Split what the URL pattern matched (up to the next space) into the
    URL and the punctuation after it, which belongs to the sentence: "see
    https://x.com/a." ends a sentence. A closing bracket stays in the URL
    only if the URL opened it."""
    # An opening bracket stops the trim, so only the closers' counts change:
    # kept as a running count, since recounting per character was quadratic.
    excess = {c: url.count(c) - url.count(o) for c, o in _CLOSES.items()}
    end = len(url)
    while end:
        c = url[end - 1]
        if excess.get(c, 0) > 0:
            excess[c] -= 1
        elif c not in ".,;:!?*_~":
            break
        end -= 1
    return url[:end], url[end:]


def _host_words(url):
    """The host of a URL, as it is read: no scheme, login, port or www.,
    lower case (misaki spells out a word in capitals), "dot" for each dot
    (misaki reads a dot inside a word as a full stop: "github. com")."""
    host = re.sub(r"^[a-z]+://", "", url, flags=re.I)
    host = re.split(r"[/?#]", host, maxsplit=1)[0].rpartition("@")[2]
    host = re.sub(r":\d*$", "", host).lower()
    host = re.sub(r"^www\.", "", host)
    return " dot ".join(p for p in host.split(".") if p)


def say_urls(text):
    def one(m):
        url, tail = _url_end(m.group("url"))
        return _host_words(url) + tail
    for _ in range(2):
        text = _MD_LINK.sub(r"\1", text)
    return _URL.sub(one, text)


def sanitize(text):
    """Strip markdown/TUI noise before synthesis. Inline **bold** and `code`
    are inert to Kokoro (measured - identical audio), but list markers add
    real pauses and box-drawing/table chars come along with terminal text.
    URLs go first: the inline-markdown rule below would split one at its
    underscores and tildes, leaving the halves to be read as words."""
    text = say_urls(text)
    # list markers; the indent must not cross a newline, which made every
    # line start rescan the rest of the text (AUDIT 2026-12-03)
    text = re.sub(r"^(?:[^\S\n]|>)*[-*+•●○▪‣]+\s+", " ", text, flags=re.M)
    text = re.sub(r"^#{1,6}\s+", " ", text, flags=re.M)             # md headers
    text = re.sub(r"[*_`~|]+", " ", text)                           # inline md, table pipes
    text = re.sub(r"[─-▟→←↑↓✔✖✅❌]", " ", text)           # box drawing, arrows
    text = skip_unreadable(text)
    text = skip_emoji(text)
    text = re.sub(r"\(\s*\)|\[\s*\]|«\s*»", " ", text)              # brackets it emptied
    return text


def _says_something(atom):
    """False for an atom of bare punctuation, which is all a skipped script
    leaves of a clause ("Привет, мир" -> ","). Symbols count: ©, € and +
    are read aloud."""
    return any(ch.isalnum() or unicodedata.category(ch)[0] == "S"
               for ch in atom)


def split_atoms(text):
    """Clauses are the packing unit: sentences are split at , ; : as well as
    sentence ends, so chunk boundaries only ever land where the voice would
    pause anyway. A bare mid-clause cut lengthens the cut word 2-4x
    (measured) - user-audible as random slowing - so it is reserved for
    single clauses that alone exceed CHUNK_CHARS. Atoms are rejoined before
    synthesis (clauses keep their punctuation), so Kokoro still sees whole
    sentences and joins stay free."""
    text = re.sub(r"\s+", " ", sanitize(text)).strip()
    if not text:
        return []
    atoms = []
    for p in re.split(r"(?<=[.!?])\s+", text):
        for c in re.split(r"(?<=[,;:])\s+", p.strip()):
            c = c.strip()
            # Every char weighs >= 1, so a cut lies in the next CHUNK_CHARS + 1
            # chars: weighing and slicing that window, never the whole rest,
            # keeps a long clause linear (was quadratic, AUDIT 2026-12-03).
            i = 0
            while True:
                w = c[i:i + CHUNK_CHARS + 1]
                limit = windex(w, CHUNK_CHARS)
                if limit == len(w):
                    break
                cut = cut_point(w, limit)
                if cut <= 0:
                    cut = limit
                atoms.append(w[:cut].strip())
                i += cut
                i += c.startswith(" ", i)   # what .strip() dropped: \s+ is one space by now
            c = c[i:]
            if c:
                atoms.append(c)
    return [a for a in atoms if _says_something(a)]


def trim_silence(x, sr, thresh=0.01, keep_ms=50):
    """Cut Kokoro's leading/trailing silence padding, keeping keep_ms of
    natural breath on each side. Boundary pauses are then controlled by
    SENTENCE_PAUSE / CUT_PAUSE alone. Returns (audio, lead_seconds); lead
    is what was cut from the front, needed to keep word timestamps aligned."""
    idx = np.where(np.abs(x) > thresh)[0]
    if len(idx) == 0:
        return x, 0.0
    keep = int(keep_ms / 1000 * sr)
    a = max(0, idx[0] - keep)
    return x[a:min(len(x), idx[-1] + keep)], a / sr


def time_stretch(x, sr, factor):
    """WSOLA. factor > 1 = faster, pitch preserved."""
    if abs(factor - 1.0) < 0.02 or len(x) < sr // 20:
        return x
    N = int(0.030 * sr)
    Hs = N // 2
    Ha = int(round(Hs * factor))
    delta = int(0.010 * sr)
    win = np.hanning(N).astype(np.float32)

    target = int(len(x) / factor)
    out_len = target + N
    xp = np.concatenate([np.zeros(delta, np.float32),
                         x.astype(np.float32),
                         np.zeros(N + Ha + 2 * delta, np.float32)])
    y = np.zeros(out_len + N, np.float32)
    wsum = np.zeros(out_len + N, np.float32)

    a, s, tail = delta, 0, None
    while s + N < out_len and a + N + delta < len(xp):
        if tail is None:
            best = a
        else:
            lo = max(0, a - delta)
            seg = xp[lo:a + delta + N]
            if len(seg) < N:
                break
            best = lo + int(np.argmax(np.correlate(seg, tail, mode="valid")))
        y[s:s + N] += xp[best:best + N] * win
        wsum[s:s + N] += win
        tail = xp[best + Hs:best + Hs + N]
        if len(tail) < N:
            break
        s += Hs
        a += Ha
    wsum[wsum < 1e-6] = 1.0
    return (y[:target] / wsum[:target]).astype(np.float32)


def _xjoin(a, b, sr, ms=4):
    """Concatenate with a short crossfade so splices can't click."""
    n = min(int(ms * sr // 1000), len(a), len(b))
    if n <= 0:
        return np.concatenate([a, b])
    f = np.linspace(0.0, 1.0, n, dtype=np.float32)
    return np.concatenate([a[:-n], a[-n:] * (1 - f) + b[:n] * f, b[n:]])


def compress_final_word(audio, sr, words):
    """A bare mid-sentence cut makes Kokoro lengthen the chunk's last word
    2-4x, as if the sentence ended there (measured 2026-07-17; clause cuts
    at , ; : are clean). Compress that word back to the chunk's own
    per-phoneme rate so cuts don't sound like the voice randomly slowing.
    words = [(text, n_phonemes, start_ts, end_ts)] in raw-synthesis time.
    Returns (audio, words) with the final word's end_ts updated to match."""
    if len(words) < 4:
        return audio, words
    *rest, (wtext, nph, t0, t1) = words
    rates = [(b - a) / n for _, n, a, b in rest if n and b > a]
    if not rates or not nph or t1 <= t0:
        return audio, words
    factor = (t1 - t0) / max(float(np.median(rates)) * nph, 1e-3)
    if factor < 1.3:
        return audio, words
    factor = min(factor, 2.5)
    i0, i1 = int(t0 * sr), min(int(t1 * sr), len(audio))
    if i1 - i0 < sr // 20:
        return audio, words
    if VERBOSE:
        print(f"cutfix '{wtext}' {t1 - t0:.2f}s / {factor:.2f}", flush=True)
    seg = time_stretch(audio[i0:i1], sr, factor)
    audio = _xjoin(_xjoin(audio[:i0], seg, sr), audio[i1:], sr)
    return audio, rest + [(wtext, nph, t0, t0 + (t1 - t0) / factor)]


class KokoroEngine:
    name = "kokoro"

    def __init__(self):
        self.pipes = {}
        self.voice = KOKORO_VOICE
        self.voices = [n[len("voices/"):-len(".pt")] for n, _size, _sha in model_files.FILES
                       if n.startswith("voices/")]
        self.model_speed = MODEL_SPEED
        # With model_files.py's verified files all in place, the model and
        # the voices load by path, and HF_HUB_OFFLINE stops anything else
        # reaching the network. huggingface_hub reads it once, on import,
        # so it is set before kokoro is imported. Without the files, kokoro
        # downloads into the Hugging Face cache as it always has.
        self.offline = model_files.complete()
        if self.offline:
            os.environ["HF_HUB_OFFLINE"] = "1"
        import torch
        from kokoro import KModel
        # "cuda" when torch sees a GPU, as KPipeline decided it. An empty
        # CUDA_VISIBLE_DEVICES (kokoroctl's CPU mode) is what makes it cpu.
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        files = {}
        if self.offline:
            files = {"config": model_files.path("config.json"),
                     "model": model_files.path("kokoro-v1_0.pth")}
        # One model for every pipeline. KPipeline(model=True) built its own,
        # so a switch between an American and a British voice loaded a second
        # copy (+326 MiB of VRAM, AUDIT 2026-10-17).
        self.model = KModel(repo_id=model_files.REPO, **files).to(self.device).eval()
        print("[kokoro] model: " + (model_files.DIR if self.offline else
                                    "Hugging Face cache (online)"), flush=True)
        self._pipe_for(self.voice)

    def _pipe_for(self, voice):
        code = "b" if voice.startswith("b") else "a"
        if code not in self.pipes:
            from kokoro import KPipeline
            self.pipes[code] = KPipeline(lang_code=code, repo_id=model_files.REPO,
                                         model=self.model)
        return self.pipes[code]

    def reading_voice(self):
        return self.voice

    def _voice_ref(self):
        """The voice by path when its file is here, else by name, which
        kokoro looks up on Hugging Face."""
        return (self.offline and model_files.voice(self.voice)) or self.voice

    def synth(self, sentence):
        """Returns (audio, sr, words); words carry per-word timestamps
        (text, n_phonemes, start_ts, end_ts) in raw-synthesis time."""
        pipe = self._pipe_for(self.voice)
        parts, words, offset = [], [], 0.0
        for r in pipe(sentence, voice=self._voice_ref(), speed=self.model_speed):
            if r.audio is None:
                continue
            a = np.asarray(r.audio, dtype=np.float32)
            words += _spoken_words(r.tokens, offset)
            offset += len(a) / 24000
            parts.append(a)
        if not parts:
            return None, 24000, []
        return np.concatenate(parts), 24000, words


def _spoken_words(tokens, offset):
    """(text, n_phonemes, start_ts, end_ts) for each timed token that is a
    word, shifted `offset` seconds into the sentence's audio."""
    return [(t.text, len(t.phonemes or ""), offset + t.start_ts, offset + t.end_ts)
            for t in (tokens or [])
            if t.start_ts is not None and t.end_ts is not None
            and any(c.isalnum() for c in t.text)]


def _onnx_with_output(model, name):
    """`model` (the bytes of an ONNX file) with one more graph output: the
    float tensor called `name`.

    An ONNX file is a protobuf: ModelProto.graph is field 7, and the graph's
    outputs are its repeated field 12. So one ValueInfoProto is appended to
    the graph and the graph's length prefix rewritten; every other byte is
    left as it was. This is what onnx.helper would do, without needing the
    onnx package at runtime."""
    def varint(n):
        out = bytearray()
        while True:
            out.append((n & 0x7F) | (0x80 if n > 0x7F else 0))
            n >>= 7
            if not n:
                return bytes(out)

    def read_varint(i):
        n = shift = 0
        while True:
            b = model[i]
            i += 1
            n |= (b & 0x7F) << shift
            shift += 7
            if b < 0x80:
                return n, i

    def field(num, payload):            # a length-delimited field
        return varint(num << 3 | 2) + varint(len(payload)) + payload

    i = 0
    while i < len(model):
        start = i
        key, i = read_varint(i)
        kind = key & 7
        if kind == 0:
            _, i = read_varint(i)
        elif kind == 1:
            i += 8
        elif kind == 5:
            i += 4
        elif kind == 2:
            n, body = read_varint(i)
            i = body + n
            if key >> 3 == 7:
                # ValueInfoProto{name, type: TypeProto{tensor_type: {elem_type: FLOAT}}}
                info = field(1, name.encode()) + field(2, field(1, b"\x08\x01"))
                return model[:start] + field(7, model[body:i] + field(12, info)) + model[i:]
        else:
            break
    raise ValueError("no graph found in the ONNX model")


class ParadeeEngine:
    """Paradee-8M v1.2 (AUDIT 2026-11-01): Kokoro distilled to 7.9M
    parameters, run on the CPU by onnxruntime. It reads Kokoro's own misaki
    phonemes and vocabulary, through english_g2p: KPipeline's English path
    without the kokoro package, so neither imports torch.

    The published graph returns only the waveform, but it still holds
    Kokoro's duration predictor: `/Clip_output_0` is the rounded frames per
    phoneme, Kokoro's pred_dur (frames x 600 = samples, exactly, on every
    text measured). Exposing it gives per-word timestamps through Kokoro's
    own join_timestamps, so the caption strip and the highlighter work
    unchanged."""
    name = "paradee"
    calib_key = "paradee"      # its own rt, ~10x Kokoro's on the same CPU
    DURATIONS = "/Clip_output_0"

    def __init__(self):
        import onnxruntime as ort
        folder = model_files.PARADEE_DIR
        if not model_files.complete(folder, model_files.PARADEE_FILES):
            # 8 MB, pinned and SHA-256-checked. Setup fetches them; this is
            # for an install that never ran it (Windows, or one from before
            # Paradee). The CPU build has no Kokoro to fall back to.
            print("[paradee] downloading the model files (8 MB)", flush=True)
            model_files.fetch(models=[model_files.PARADEE])
        with open(model_files.path("config.json", folder), encoding="utf-8") as f:
            cfg = json.load(f)
        self.vocab, self.voices = cfg["vocab"], cfg["voices"]
        with open(model_files.path("onnx/paradee_int8.onnx", folder), "rb") as f:
            graph = _onnx_with_output(f.read(), self.DURATIONS)
        self.session = ort.InferenceSession(graph, providers=["CPUExecutionProvider"])
        self.pipes = {}
        self.voice = KOKORO_VOICE
        self.model_speed = MODEL_SPEED
        self.device = "cpu"
        self._told = set()
        print(f"[paradee] model: {folder}", flush=True)
        self._pipe_for(self.voices[self._voice_id()])

    def _voice_id(self):
        """The voice's index in the model. Paradee has one voice per accent
        and gender (af_heart, am_puck, bf_isabella, bm_fable), so any other
        Kokoro voice is read by the one of its kind."""
        if self.voice in self.voices:
            return self.voices.index(self.voice)
        kind = [v for v in self.voices if v[:2] == self.voice[:2]] or self.voices[:1]
        if self.voice not in self._told:
            self._told.add(self.voice)
            print(f"[paradee] has no {self.voice}, reading with {kind[0]}", flush=True)
        return self.voices.index(kind[0])

    def reading_voice(self):
        return self.voices[self._voice_id()]

    def _pipe_for(self, voice):
        british = voice.startswith("b")
        if british not in self.pipes:
            from english_g2p import EnglishG2P
            self.pipes[british] = EnglishG2P(british=british)
        return self.pipes[british]

    def synth(self, sentence):
        """Same contract as KokoroEngine.synth."""
        from english_g2p import join_timestamps
        vid = self._voice_id()
        pipe = self._pipe_for(self.voices[vid])
        feed = {"speed": np.array([self.model_speed], np.float32),
                "voice": np.array([vid], np.int64)}
        parts, words, offset = [], [], 0.0
        for phonemes, tokens in pipe(sentence):
            ids = [self.vocab[p] for p in phonemes if p in self.vocab]
            if not ids:
                continue
            feed["input_ids"] = np.array([[0, *ids, 0]], np.int64)
            wav, dur = self.session.run(None, feed)
            a = wav.reshape(-1).astype(np.float32)
            join_timestamps(tokens, np.rint(dur.reshape(-1)).astype(np.int64))
            words += _spoken_words(tokens, offset)
            offset += len(a) / 24000
            parts.append(a)
        if not parts:
            return None, 24000, []
        return np.concatenate(parts), 24000, words


class KokoroOnnxEngine:
    name = "kokoro-onnx"

    def __init__(self):
        from kokoro_onnx import Kokoro
        self.k = Kokoro(ONNX_MODEL, ONNX_VOICES)
        self.voice = KOKORO_VOICE
        self.model_speed = MODEL_SPEED
        self.device = "cpu"

    def synth(self, sentence):
        lang = "en-gb" if self.voice.startswith("b") else "en-us"
        samples, sr = self.k.create(sentence, voice=self.voice,
                                    speed=self.model_speed, lang=lang)
        return np.asarray(samples, dtype=np.float32), sr, []


class Player:
    def __init__(self, engine):
        self.engine = engine
        self.pending = deque()               # (gen, atom)
        self.audio_q = queue.Queue(maxsize=PREFETCH)
        self.gen = 0
        self.t_speak = time.perf_counter()

        # --- the two numbers that replace CHUNK_RAMP, both learned live ---
        self.play_until = 0.0                # wallclock when banked audio ends
        # Both are learned live, but seeded from the last session's measured
        # values: the EMA needs ~10 chunks to converge, and until it does the
        # chunk planner is working from a guess. The old hardcoded 4.0 was the
        # OLD desktop's throughput (6-core, measured 4.03x RT) and is ~2.3x
        # optimistic on this laptop. Over-estimating rt over-fills chunks and
        # starves playback, so a missing/absurd value falls back LOW, which
        # only costs a slightly choppier ramp.
        # per device for Kokoro; Paradee keeps its own (calib_key)
        self.calib_key = getattr(engine, "calib_key", engine.device)
        dens, rt = load_calibration(self.calib_key)
        self.density = dens if dens else 0.075
        self.rt = min(rt, 8.0) if rt else 2.0
        # False while rt is the hardcoded seed, so /config consumers don't
        # present 2.0 as a measurement of this machine
        self.rt_known = rt is not None
        self._calib_n = 0
        self.now = None                      # chunk being played, for /now
        self.source = ""                     # original text of the utterance
        self.source_gen = 0
        # chunk text/ends_sentence in synthesis order, for the caption strip's
        # prev/next context (RELEASE_PLAN §3.1/3.2). Reset per gen; appended
        # in _synth_loop, walked by position in _play_loop. Same race
        # tolerance as the rest of this class: a stale-gen entry can slip in
        # between the check and the append, self-corrects next chunk.
        self.chunk_seq = []
        self.play_pos = -1

        self.lock = threading.Lock()
        self.cv = threading.Condition()
        # PortAudio is NOT thread-safe: abort() during write() can hang it.
        # Built before the stream, because opening one now takes this lock.
        self.audio_lock = threading.Lock()
        self.device_spec = OUTPUT_DEVICE
        self.device_index = None
        self.device_name = ""
        self.stream = None
        with self.audio_lock:
            self._open_stream_locked()
        threading.Thread(target=self._synth_loop, daemon=True).start()
        threading.Thread(target=self._play_loop, daemon=True).start()

    def _open_stream_locked(self):
        """Open the output stream on the configured device.

        Caller must hold audio_lock. _play_loop re-reads self.stream on every
        block *inside* that lock, so swapping the object here is safe."""
        idx = resolve_device(self.device_spec)
        self.device_index = idx
        try:
            probe = idx if idx is not None else sd.default.device[1]
            self.device_name = sd.query_devices(probe)["name"]
        except Exception:
            self.device_name = "?"
        self.stream = sd.OutputStream(samplerate=24000, channels=1,
                                      dtype="float32", blocksize=1024,
                                      latency="low", device=idx)
        self.stream.start()
        print(f"audio out: {self.device_name!r}"
              f"{' (system default)' if idx is None else ''}", flush=True)

    def _hard_reinit_locked(self):
        """Tear PortAudio down and bring it back, then reopen the stream.

        PortAudio enumerates devices ONCE at initialization, so a headset
        plugged in after the server started is invisible -- and a headset
        unplugged and replugged can come back as a different index behind the
        same name. Nothing short of re-initializing sees that. Caller holds
        audio_lock."""
        try:
            sd._terminate()
            sd._initialize()
        except Exception as e:
            print("portaudio reinit failed:", e, flush=True)
        self._open_stream_locked()

    def _reset_audio(self):
        """Called before every utterance. Escalates: cheap abort/start, then
        a fresh stream, then a full PortAudio re-init.

        The last rung is what recovers from a device replug: the old handle is
        bound to a device index that may no longer mean the same thing, and
        re-opening alone still reads a stale device list."""
        with self.audio_lock:
            try:
                self.stream.abort()
                self.stream.start()
                return
            except Exception as e:
                print("audio reset failed:", e, flush=True)
            try:
                self.stream.close()
            except Exception:
                pass
            try:
                self._open_stream_locked()
                print("audio stream recreated ok", flush=True)
                return
            except Exception as e:
                print("audio stream recreate failed:", e, flush=True)
            try:
                self._hard_reinit_locked()
                print("audio recovered after portaudio reinit", flush=True)
            except Exception as e:
                print("portaudio reinit recovery failed:", e, flush=True)

    def _ensure_default_device(self):
        """When following the system default, notice that Windows has switched
        output (headphones pulled, monitor speakers taking over) and move the
        stream with it.

        Honest limitation: this reads PortAudio's *cached* default, and that
        cache is only rebuilt by a re-init, so it catches the case where the
        default flips while the device list is otherwise unchanged and can
        miss a genuine unplug. The tray's "Reconnect audio device" does the
        unconditional re-init and remains the guaranteed path."""
        if self.device_spec is not None:
            return
        try:
            current = sd.query_devices(kind="output")["name"]
        except Exception:
            return
        if current and current != self.device_name:
            print(f"default output changed: {self.device_name!r} -> "
                  f"{current!r} -- reopening", flush=True)
            with self.audio_lock:
                try:
                    self.stream.close()
                except Exception:
                    pass
                try:
                    self._hard_reinit_locked()
                except Exception as e:
                    print("reopen on default change failed:", e, flush=True)

    def set_device(self, spec):
        """Switch output device (spec, or None to follow the Windows default).

        Goes through the full re-init so a device plugged in *since* startup
        can be selected -- otherwise it would not be in PortAudio's list to
        resolve against."""
        with self.lock:
            self.gen += 1              # stop playback before the swap
        self._drain(self.audio_q)
        with self.cv:
            self.pending.clear()
            self.play_until = 0.0
        with self.audio_lock:
            try:
                self.stream.close()
            except Exception:
                pass
            self.device_spec = spec or None
            self._hard_reinit_locked()
        return self.device_name

    def refresh_devices(self):
        """Re-enumerate without changing the selection (settings panel opens
        and the tray's Reconnect action)."""
        return self.set_device(self.device_spec)

    @staticmethod
    def _drain(q):
        while True:
            try:
                q.get_nowait()
            except queue.Empty:
                return

    def speak(self, text):
        """Queue `text`, replacing whatever is playing. Returns the number of
        atoms queued: 0 when nothing in it is readable (skip_unreadable)."""
        atoms = split_atoms(text)
        if not atoms:
            print(f"nothing readable in {len(text)} chars -- skipped",
                  flush=True)
        with self.lock:
            self.gen += 1
            gen = self.gen
            self.t_speak = time.perf_counter()
            self.source = text          # original, pre-sanitize: /utterance
            self.source_gen = gen
            self.chunk_seq = []
            self.play_pos = -1
        self._ensure_default_device()
        self._reset_audio()
        self._drain(self.audio_q)
        with self.cv:
            self.pending.clear()
            for a in atoms:
                self.pending.append((gen, a))
            self.play_until = 0.0
            self.cv.notify_all()
        return len(atoms)

    def stop(self):
        with self.lock:
            self.gen += 1
            self.chunk_seq = []
            self.play_pos = -1
        self.now = None
        self._reset_audio()
        self._drain(self.audio_q)
        with self.cv:
            self.pending.clear()
            self.play_until = 0.0

    def _target_chars(self):
        """How many characters can we afford to synthesize right now?
        Nothing playing -> start small. Otherwise spend SAFETY of the banked
        playback time, converted to chars via the density we've measured."""
        budget = self.play_until - time.perf_counter()
        if budget <= 0.05:
            # nothing banked: buy FIRST_CHUNK_AUDIO seconds at the learned
            # density, so START is constant regardless of how dense the text is
            return int(max(15, min(CHUNK_CHARS,
                           FIRST_CHUNK_AUDIO / max(self.density, 1e-4))))
        audio_affordable = budget * SAFETY * self.rt
        return int(max(MIN_CHUNK_CHARS,
                       min(CHUNK_CHARS, audio_affordable / max(self.density, 1e-4))))

    def _take(self):
        """Pack whole clause atoms up to the current budget. Atoms are never
        sliced here: a chunk boundary inside a clause costs audible prosody,
        an overshoot only costs START/bank time. An underfilled chunk (below
        half target) also takes the next atom whole - a tiny chunk banks so
        little audio that the following one can't be synthesized in time.
        The audit calls this "the 2.24x constraint", but 2.24 was never a
        property of this algorithm: it is rt / PLAYBACK_SPEED on the ORIGINAL
        desktop (4.03 / 1.8). The real constraint is that ratio on whatever
        machine is running, and it must stay above 1.0 or no packing strategy
        helps - see the 2026-08-11 entry in AUDIT §8.
        Returns (gen, buf, target, final) - final marks the utterance end."""
        with self.cv:
            while not self.pending:
                self.cv.wait()
            gen = self.pending[0][0]
            target = self._target_chars()
            buf = ""
            while self.pending and self.pending[0][0] == gen:
                atom = self.pending[0][1]
                if (buf and wlen(buf) >= target // 2
                        and wlen(buf) + wlen(atom) + 1 > target):
                    break
                self.pending.popleft()
                buf = (buf + " " + atom).strip() if buf else atom
            final = not (self.pending and self.pending[0][0] == gen)
            return gen, buf, target, final

    def _synth_loop(self):
        while True:
            gen, buf, target, final = self._take()
            if not buf or gen != self.gen:
                continue
            try:
                t0 = time.perf_counter()
                audio, sr, words = self.engine.synth(buf)
                dt = time.perf_counter() - t0
            except Exception as e:
                print("synth failed:", e, flush=True)
                continue
            if audio is None or gen != self.gen:
                continue

            d_raw = len(audio) / sr
            audio, lead = trim_silence(audio, sr)
            d = len(audio) / sr
            words = [(t, n, min(max(s - lead, 0.0), d),
                            min(max(e - lead, 0.0), d))
                     for t, n, s, e in words]
            # learn from what actually happened. density is SPEECH seconds
            # per weighted char - Kokoro's fixed ~0.7s silence padding used
            # to be counted, which inflated density after every short read
            # and shrank all later chunks. rt stays on raw audio (the §4 fit).
            w = wlen(buf)
            self.density = 0.7 * self.density + 0.3 * (d / max(w, 1))
            self.rt = 0.7 * self.rt + 0.3 * (d_raw / max(dt, 1e-6))
            self.rt_known = True
            # persist so the NEXT boot starts calibrated. Early chunks are
            # written too: a session that only ever does short reads would
            # otherwise never reach the periodic save, and boot from the
            # conservative seed forever.
            self._calib_n += 1
            if self._calib_n <= 3 or self._calib_n % 20 == 0:
                save_calibration(self.density, self.rt, self.calib_key)
            if VERBOSE:
                print(f"synth {len(buf):3d}ch {w:3d}w -> {d:5.1f}s audio in "
                      f"{dt*1000:6.0f}ms ({d_raw/max(dt,1e-6):5.1f}x RT) "
                      f"[want {target:3d}w, dens {self.density:.3f}]", flush=True)

            # only a bare mid-clause cut (rare: oversized clause) needs the
            # final-word repair; a chunk that ends the utterance keeps its
            # natural final lengthening even without punctuation
            last = buf.rstrip('"\')')[-1:]
            if not final and last not in ".!?…,;:":
                audio, words = compress_final_word(audio, sr, words)
            audio = time_stretch(audio, sr, PLAYBACK_SPEED)
            # word times in playback coordinates, for the /now endpoint
            wordmap = [(t, round(s / PLAYBACK_SPEED, 3),
                           round(e / PLAYBACK_SPEED, 3))
                       for t, _, s, e in words]
            # a real sentence end - or the end of the whole selection - earns
            # a real pause; clause boundaries and cuts get almost none
            ends_sentence = final or last in ".!?…"
            pause = SENTENCE_PAUSE if ends_sentence else CUT_PAUSE
            if pause > 0:
                audio = np.concatenate(
                    [audio, np.zeros(int(pause * sr), np.float32)])
            now = time.perf_counter()
            with self.lock:
                # a /speak that arrived after the gen check above must not
                # inherit this chunk's playback time as its budget
                if gen != self.gen:
                    continue
                self.play_until = max(self.play_until, now) + len(audio) / sr
                # caption context (RELEASE_PLAN §3.1/3.2): index this chunk
                # by synthesis order, walked positionally in _play_loop
                self.chunk_seq.append({"text": buf, "ends_sentence": ends_sentence})
            self.audio_q.put((gen, audio, sr, buf, wordmap))

    def _play_loop(self):
        last_gen = None
        while True:
            starved = self.audio_q.empty()
            t0 = time.perf_counter()
            gen, audio, sr, buf, wordmap = self.audio_q.get()
            waited = time.perf_counter() - t0
            if gen != self.gen:
                continue
            self.play_pos += 1
            # what /now reports; replaced whole so reads stay consistent
            self.now = {"gen": gen, "t0": time.perf_counter(),
                        "dur": len(audio) / sr, "text": buf, "words": wordmap}
            if gen != last_gen:
                last_gen = gen
                if VERBOSE:
                    lat = (time.perf_counter() - self.t_speak) * 1000
                    print(f"START  first sound {lat:6.0f}ms after hotkey", flush=True)
            elif VERBOSE and starved and waited > 0.05:
                print(f"GAP    {waited*1000:6.0f}ms mid-stream", flush=True)
            try:
                for i in range(0, len(audio), 2048):
                    if gen != self.gen:
                        break
                    with self.audio_lock:
                        if gen != self.gen:
                            break
                        self.stream.write(audio[i:i + 2048])
            except Exception as e:
                print("playback error:", e, flush=True)


app = Flask(__name__)
player = None

# ---- who may talk to this server
# The server listens on 127.0.0.1, but so can every web page in every browser
# tab: a page may SEND a "simple" request anywhere (it just can't read the
# answer), and with DNS rebinding it can even read the answer. Measured in a
# real Chromium (AUDIT 2026-10-18): a page made this server speak, changed its
# settings, and read /utterance -- the text being read aloud.
# Every real client is a local program or the Chromium extension's worker:
# read_aloud.sh (curl), read_aloud.ahk (WinHTTP), kokoroctl, tray.py,
# overlay.py, highlighter.py (urllib), the Omarchy widget (QML XHR). None of
# them sends an Origin or a cross-site Sec-Fetch-Site, and every POST of
# theirs is application/json. So:
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
# Browser extensions may read (GET). Chromium's worker in fact sends no Origin
# at all for a host it has permission for; a Firefox port would send this.
EXTENSION_ORIGINS = ("chrome-extension://", "moz-extension://")

# Another account on this machine is not one of those local programs.
# 127.0.0.1 is the same address for every account, and a program another
# user runs sends the same headers as ours, so it could read /utterance, the
# text being read (marketplace review, AUDIT 2026-11-14). The kernel records
# which account opened each socket. sock_diag, the netlink interface `ss`
# uses, looks up the client's end of this one connection and returns its
# uid: 0.004 ms. /proc/net/tcp lists the same and is the fallback: 0.96 ms,
# mostly reading the TIME_WAIT sockets that /now polls leave (measured).
# Linux only: on Windows a program of any account is still let in.
CHECK_ACCOUNT = sys.platform.startswith("linux")
MY_UID = os.getuid() if CHECK_ACCOUNT else None


def _socket_uid_netlink(local, remote):
    """uid of the IPv4 TCP socket bound to `local` and connected to
    `remote` ((ip, port) pairs), or None if the kernel does not say."""
    def addr(ip):
        return socket.inet_aton(ip).ljust(16, b"\0")
    # struct inet_diag_req_v2: family, protocol, ext, pad, states, then the
    # inet_diag_sockid: ports and addresses big-endian, interface 0, and
    # INET_DIAG_NOCOOKIE. Without NLM_F_DUMP this is one exact lookup.
    req = struct.pack("=BBBxI", socket.AF_INET, socket.IPPROTO_TCP, 0, 0xFFFFFFFF)
    req += struct.pack("!HH16s16s", local[1], remote[1], addr(local[0]), addr(remote[0]))
    req += struct.pack("=III", 0, 0xFFFFFFFF, 0xFFFFFFFF)
    SOCK_DIAG_BY_FAMILY, NLM_F_REQUEST, NETLINK_SOCK_DIAG = 20, 1, 4
    try:
        with socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM,
                           NETLINK_SOCK_DIAG) as s:
            s.settimeout(1)
            s.send(struct.pack("=IHHII", 16 + len(req), SOCK_DIAG_BY_FAMILY,
                               NLM_F_REQUEST, 1, 0) + req)
            r = s.recv(4096)
    except OSError:
        return None
    # the answer: nlmsghdr (16 bytes), then inet_diag_msg: family, state,
    # timer, retrans (4), the sockid (48), expires, rqueue, wqueue, uid.
    # Anything else (NLMSG_ERROR: no such socket, or no inet_diag) is None.
    if len(r) < 84 or struct.unpack_from("=H", r, 4)[0] != SOCK_DIAG_BY_FAMILY:
        return None
    return struct.unpack_from("=I", r, 16 + 4 + 48 + 12)[0]


def _socket_uid_proc(local, remote, table="/proc/net/tcp"):
    """The same, read from the kernel's socket table."""
    def hexaddr(ip, port):
        # the kernel prints the address as one native-endian word
        return "%08X:%04X" % (struct.unpack("=I", socket.inet_aton(ip))[0], port)
    key = f"{hexaddr(*local)} {hexaddr(*remote)} "
    try:
        with open(table) as f:
            for line in f:
                i = line.find(key)
                if i < 0:
                    continue
                # local rem st tx:rx tr:when retrnsmt uid
                fields = line[i:].split()
                if fields[2] != "06":      # TIME_WAIT: no owner left (uid 0)
                    return int(fields[6])
    except (OSError, ValueError, IndexError):
        pass
    return None


def _peer_uid():
    """The account that opened the client's end of this request's
    connection, or None if that cannot be told."""
    conn = request.environ.get("werkzeug.socket")
    try:
        here, there = conn.getsockname(), conn.getpeername()
    except (AttributeError, OSError):
        return None
    uid = _socket_uid_netlink(there, here)
    return uid if uid is not None else _socket_uid_proc(there, here)


def _refusal():
    """Why this request must be refused, or None. It reads only the request
    and, through _peer_uid, the kernel, so tests stub that and call it."""
    if CHECK_ACCOUNT:
        uid = _peer_uid()
        if uid != MY_UID:
            # fails closed: a connection whose owner the kernel does not
            # report is refused too ("uid None" in the log)
            return 403, f"another account (uid {uid})"
    origin = request.headers.get("Origin")
    if request.headers.get("Host", "") not in ALLOWED_HOSTS:
        # DNS rebinding: the page's own hostname now resolves to 127.0.0.1,
        # so the browser calls it same-origin and lets the page read replies.
        # Only the Host header still carries the attacker's name.
        return 403, "host"
    if origin is not None and not origin.startswith(EXTENSION_ORIGINS):
        # a web page (a sandboxed one sends "null"); this also refuses every
        # CORS preflight, so the browser never sends the request behind it
        return 403, "origin"
    if request.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
        # the browser's own statement that another site started this request
        return 403, "sec-fetch-site"
    if origin is not None and request.method != "GET":
        return 403, "extensions may only read"
    if request.method == "POST" and request.mimetype != "application/json":
        # A page can send text/plain, form or multipart data without asking.
        # application/json needs a CORS preflight first, and nothing here
        # ever grants one: no Access-Control-* header is sent, anywhere.
        return 415, "content-type"
    return None


@app.before_request
def _only_local_programs():
    r = _refusal()
    if r:
        status, why = r
        print(f"refused ({why}): {request.method} {request.path} "
              f"host={request.headers.get('Host')!r} "
              f"origin={request.headers.get('Origin')!r} "
              f"site={request.headers.get('Sec-Fetch-Site')!r} "
              f"type={request.mimetype!r}", flush=True)
        return jsonify(ok=False, error=f"refused: {why}"), status

# the overlay polls /now up to 12x/s all day; keep it out of server.log
import logging
logging.getLogger("werkzeug").addFilter(lambda r: "/now" not in r.getMessage())


@app.post("/speak")
def speak():
    text = (request.get_json(silent=True) or {}).get("text", "")
    if not text.strip():
        return jsonify(ok=False, error="empty"), 400
    atoms = player.speak(text)
    return jsonify(ok=True, chars=len(text), atoms=atoms)


@app.post("/stop")
def stop():
    player.stop()
    return jsonify(ok=True)


# end of sentence = terminal punctuation (plus any closing quote/bracket)
# followed by whitespace. Sentence ends land in the MIDDLE of chunks, so
# this runs over the text, never over chunk boundaries - see below.
_SENTENCE_END = re.compile(r"(?<=[.!?…])[\"')\]]*\s+")


def _word_char_span(text, words, idx):
    """(start, end) char offsets of word `idx` inside `text`.

    `words` carries only the spoken tokens; punctuation and spacing live
    in `text`, so the tokens are walked forward through it the same way
    the caption strip used to map them."""
    p = 0
    for i, (w, _a, _b) in enumerate(words):
        j = text.find(w, p)
        if j < 0:
            if i == idx:
                return p, p
            continue
        if i == idx:
            return j, j + len(w)
        p = j + len(w)
    return len(text), len(text)


def _word_char_end(text, words, idx):
    """Char offset in `text` just past the word at `idx`."""
    if idx < 0:
        return 0
    return _word_char_span(text, words, idx)[1]


def _reading_offset(text, words, idx, t):
    """Where the voice is INSIDE the chunk, interpolated between word
    timings so it advances smoothly rather than a word at a time.

    The continuously-scrolling teleprompter is driven from this: stepping
    per word (or per sentence) is what made the motion look like jumps."""
    if idx < 0 or idx >= len(words):
        return 0.0
    a, b = _word_char_span(text, words, idx)
    _w, t0, t1 = words[idx]
    f = 0.0 if t1 <= t0 else min(1.0, max(0.0, (t - t0) / (t1 - t0)))
    return a + (b - a) * f


def _sentence_context(seq, pos, within=None, reading=None):
    """Describe where the voice is, for the caption strip. Returns a dict:

        prev/sentence/next  the sentence being spoken and one either side
        full                every chunk synthesized so far, joined
        span                [start, end] of `sentence` inside `full`
        cursor              where the voice is inside `full`, interpolated
                            between word timings (drives continuous scroll)

    The three sentences drive the fixed-rows layout; `full` + `span` drive
    the teleprompter, which scrolls the whole passage past a fixed line and
    so needs more than one sentence of context in each direction.

    `within` is how many characters of the chunk at `pos` have actually
    been spoken (from the word timings). Without it the whole chunk
    counts as played, and since one chunk here can hold several whole
    sentences, the highlight would jump straight to the last sentence of
    the chunk and sit there while the earlier ones are still being read.

    Two things this deliberately does NOT do, each a bug that shipped:

    - It does not take context from the neighbouring CHUNKS. Chunks cut
      mid-sentence, so the chunk before `pos` is usually part of the very
      sentence being highlighted, and the strip painted it twice: once
      dimmed as "already spoken", once inside the highlight.
    - It does not group by each chunk's `ends_sentence` flag either. That
      flag only reports whether a chunk's LAST character is terminal
      punctuation (_synth_loop), but chunks are packed to a character
      budget and routinely swallow several sentence ends mid-chunk. On a
      fast machine the chunks are large enough that no boundary is found
      until the utterance ends, and the whole passage highlights as one
      "sentence".

    So sentences are found by splitting the reconstructed text, and the
    current one is truncated at the chunk actually being played - that
    truncation is what makes it the sentence "so far".

    `seq` runs ahead of `pos` (synthesis leads playback), which is what
    makes the upcoming text available at all."""
    if not (0 <= pos < len(seq)):
        return {"prev": "", "sentence": "", "next": "", "full": "",
                "span": [0, 0], "cursor": 0}
    texts = [c["text"] for c in seq]
    full = " ".join(texts)
    chunk_head = (len(" ".join(texts[:pos])) + 1) if pos else 0
    if within is None:
        played_end = len(" ".join(texts[:pos + 1]))
    else:
        played_end = chunk_head + within
    cursor = chunk_head + (reading if reading is not None else 0.0)

    # sentence boundaries as offsets into `full`
    bounds = [0] + [m.end() for m in _SENTENCE_END.finditer(full)] + [len(full)]
    i = next((k for k in range(len(bounds) - 1)
              if bounds[k] < played_end <= bounds[k + 1]), len(bounds) - 2)

    start, end = bounds[i], bounds[i + 1]
    # the WHOLE current sentence highlights, not just the spoken part of
    # it: the strip is meant to be read slightly ahead of the voice, and
    # a highlight that grew word by word reflowed the text constantly.
    # `within` decides WHICH sentence is current, nothing more.
    prev_text = full[bounds[i - 1]:start] if i > 0 else ""
    nend = bounds[i + 2] if i + 2 < len(bounds) else len(full)
    sentence = full[start:end]
    # span is reported against `full` UNSTRIPPED, so the teleprompter can
    # locate the sentence inside the passage it renders
    return {"prev": prev_text.strip(), "sentence": sentence.strip(),
            "next": full[end:nend].strip(), "full": full,
            "span": [start, start + len(sentence.rstrip())],
            "cursor": round(cursor, 2)}


@app.get("/now")
def now():
    """What is being spoken right now, for the caption overlay: the chunk
    text, its word timings, which word is sounding, and the sentence
    being spoken with one sentence of context on either side
    (RELEASE_PLAN 3.1/3.2). The strip renders `sentence` directly - it
    does no chunk merging of its own."""
    s = player.now
    if not s or s["gen"] != player.gen:
        return jsonify(active=False)
    t = time.perf_counter() - s["t0"]
    if t > s["dur"] + 0.3:
        return jsonify(active=False)
    idx = -1
    for i, (_, a, _b) in enumerate(s["words"]):
        if a <= t:
            idx = i
        else:
            break
    seq, pos = player.chunk_seq, player.play_pos
    # how far into THIS chunk the voice has actually got, so a chunk
    # holding several sentences still highlights the right one. Only
    # trustworthy while chunk_seq[pos] is the chunk /now is describing -
    # the two are written by different threads.
    aligned = 0 <= pos < len(seq) and seq[pos]["text"] == s["text"]
    within = _word_char_end(s["text"], s["words"], idx) if aligned else None
    reading = (_reading_offset(s["text"], s["words"], idx, t)
               if aligned else None)
    ctx = _sentence_context(seq, pos, within, reading)
    ends_sentence = seq[pos]["ends_sentence"] if 0 <= pos < len(seq) else False
    return jsonify(active=True, text=s["text"], words=s["words"],
                   word=idx, t=round(t, 3), utt=s["gen"],
                   ends_sentence=ends_sentence, **ctx)


@app.get("/utterance")
def utterance():
    """Original (pre-sanitize) text of the current utterance, so the native
    highlighter can anchor it inside the source document via UI Automation."""
    return jsonify(utt=player.source_gen, text=player.source)


@app.route("/config", methods=["GET", "POST"])
def config():
    global SENTENCE_PAUSE, PLAYBACK_SPEED, FIRST_CHUNK_AUDIO
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        if "voice" in d:
            player.engine.voice = d["voice"]
        if "model_speed" in d:
            player.engine.model_speed = min(MODEL_SPEED_MAX, max(
                MODEL_SPEED_MIN, float(d["model_speed"])))
        if "playback_speed" in d:
            PLAYBACK_SPEED = float(d["playback_speed"])
        if "pause" in d:
            SENTENCE_PAUSE = float(d["pause"])
        if "first_chunk_audio" in d:
            FIRST_CHUNK_AUDIO = float(d["first_chunk_audio"])
        if "output_device" in d:
            # reopens the stream (and re-enumerates), so only touch it when
            # the value actually changed -- the tray pushes the whole config
            # on every slider drag
            want = d["output_device"] or None
            if want != player.device_spec:
                player.set_device(want)
    e = player.engine
    return jsonify(voice=e.voice,
                   # what is read: Paradee reads a voice it lacks with the
                   # one of its kind. The panels show this, and save `voice`.
                   reading_voice=e.reading_voice() if hasattr(e, "reading_voice") else e.voice,
                   voices=getattr(e, "voices", None),
                   engine=player.engine.name,
                   device=player.engine.device,
                   model_speed=player.engine.model_speed,
                   playback_speed=PLAYBACK_SPEED,
                   effective_speed=round(player.engine.model_speed * PLAYBACK_SPEED, 2),
                   pause=SENTENCE_PAUSE,
                   first_chunk_audio=FIRST_CHUNK_AUDIO,
                   output_device=player.device_spec,
                   output_device_name=player.device_name,
                   measured_density=round(player.density, 4),
                   measured_rt=round(player.rt, 2),
                   rt_known=player.rt_known)


@app.route("/devices", methods=["GET", "POST"])
def devices():
    """List output devices. POST re-initializes PortAudio first, which is
    the only way a device plugged in since startup appears. GET never
    changes anything (there used to be a ?refresh=1)."""
    if request.method == "POST":
        player.refresh_devices()
    return jsonify(devices=list_output_devices(),
                   current=player.device_spec,
                   current_name=player.device_name)


if __name__ == "__main__":
    paths.prepare()
    # before the engine: it reads KOKORO_VOICE and MODEL_SPEED at construction
    load_user_settings()
    which = os.environ.get("KOKORO_ENGINE") or ENGINE
    engine = None
    if which == "auto":
        try:
            import torch           # absent from the CPU build: Paradee only
        except ImportError:
            torch = None
        # An empty CUDA_VISIBLE_DEVICES (kokoroctl's CPU mode) answers False
        if torch is None or not torch.cuda.is_available():
            try:
                engine = ParadeeEngine()
            except Exception as e:
                if torch is None:
                    raise
                # a GPU install from before Paradee (no onnxruntime), or
                # offline with its files missing: Kokoro reads on the CPU
                print(f"[paradee] cannot load ({e}); Kokoro reads on the CPU",
                      flush=True)
        which = "torch"            # the GPU, or Kokoro when Paradee failed
    if engine is None:
        engine = (ParadeeEngine() if which == "paradee" else
                  KokoroOnnxEngine() if which == "onnx" else KokoroEngine())
    # the first synth after model load runs 2-3x slower than steady state
    # (measured: 2.4-3.1x RT vs 4.0x warm). Pay that cost now, not on the
    # first hotkey press of the day.
    t0 = time.perf_counter()
    engine.synth("Warm up.")
    print(f"[{engine.name}] warmed up in "
          f"{(time.perf_counter() - t0) * 1000:.0f}ms on {engine.device}",
          flush=True)
    player = Player(engine)
    print(f"[{engine.name}] ready on http://{HOST}:{PORT}", flush=True)
    app.run(host=HOST, port=PORT, threaded=True)
