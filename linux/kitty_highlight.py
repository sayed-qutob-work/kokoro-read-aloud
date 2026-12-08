#!/usr/bin/env python3
"""Highlight the sentence and the word being read inside kitty, in place.

read_aloud.sh starts this after every read while kitty runs. It exits at
once unless a kitty window has the focus and the setting is on. Then it
follows the server's /now and has kitty recolour the words itself, with its
marks (`kitten @ create-marker`): kitty draws them, so they sit exactly on
the text and stay on it when it scrolls. It stops when the read ends, when
another read starts, or when a newer copy of itself starts.

What the marks need (AUDIT 2026-12-02):

- kitty's remote control on a socket. Omarchy turns it on for every kitty
  (/etc/xdg/kitty/kitty.conf: allow_remote_control socket-only, one
  listen_on socket per kitty process). The socket is read from
  KITTY_LISTEN_ON in the environment of the programs kitty runs, so any
  kitty set up that way works.
- A mark is a regex that kitty matches line by line, marking every match.
  Each pattern carries the characters around its target, grown until it
  matches that one place and nothing else in the window.
- Fullscreen programs such as Claude Code scroll by redrawing, and kitty
  keeps none of what scrolled away. After a scroll, a copy of the same text
  higher up can be the only match on screen. So the read is followed by
  position: the line of the last word found, moved by however far the screen
  scrolled. A word is only accepted there, and a duplicate never is.

Stdlib only, on the system python3, like kokoroctl.

    kitty_highlight.py [SERVER]      SERVER defaults to http://127.0.0.1:5111
"""

import bisect
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.request
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.dont_write_bytecode = True     # no __pycache__ next to the code, see paths.py
sys.path.insert(0, ROOT)
import paths                       # noqa: E402
import kokoro_settings as ks       # noqa: E402

RUN = (os.path.join(os.environ["XDG_RUNTIME_DIR"], "kokoro-read-aloud")
       if os.environ.get("XDG_RUNTIME_DIR") else paths.STATE)   # read_aloud.sh's $STATE
PIDFILE = os.path.join(RUN, "kitty-highlight.pid")
LOG = os.path.join(paths.STATE, "kitty-highlight.log")

POLL = 0.03          # s between /now polls while reading
RECHECK = 0.25       # s: re-find the current word this often, to follow a scroll
START_WAIT = 10.0    # s for the read to start sounding (a cold server is slow)
GIVE_UP = 25         # words never found: the read is not in this window
SENTENCE_SHARE = 0.45   # "both": the sentence at 45% of the word's strength, as paint.js

WORD = re.compile(r"[^\W_][\w'’-]*")    # paint.js's WORD, so both agree on words
LETTERS = re.compile(r"[A-Za-z]{3}")

# A sentence ends after . ! ? or … (and any closing quotes or brackets) and a
# space, at a blank line, or before a list item or heading. A lone line break
# is not an end: a copy from a terminal can break a sentence at every row.
END = re.compile(r"(?<=[.!?…])[\"'”’)\]]*\s+|\n[ \t]*\n\s*"
                 r"|\n(?=[ \t]*(?:[-*•⏺>#]|\d+[.)])\s)")
# paint.js's exceptions: never the end of a sentence
TITLE = re.compile(r"(?:^|\W)(?:mrs?|ms|dr|prof|sr|jr|st|mt|rev|gen|col|lt|sgt"
                   r"|capt|hon|vs|no|fig|approx)\.\s*$", re.I)
INITIAL = re.compile(r"(?:^|\W)[A-Z]\.\s*$")


def norm(s):
    return re.sub(r"[\W_]+", "", s.lower())


def log(msg):
    try:
        if os.path.getsize(LOG) > 262144:
            open(LOG, "w").close()
    except OSError:
        pass
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(time.strftime("%H:%M:%S ") + msg + "\n")


# ---- the text that was selected -------------------------------------------

def snapshot(text):
    """The words of `text` as [(norm, sentence number)], WORD order."""
    bounds, prev = [], 0
    for m in END.finditer(text):
        piece = text[prev:m.end()]
        if "\n" in m.group() or not (TITLE.search(piece) or INITIAL.search(piece)):
            bounds.append(m.end())
        prev = m.end()
    out = []
    for m in WORD.finditer(text):
        n = norm(m.group())
        if n:
            out.append((n, bisect.bisect_right(bounds, m.start())))
    return out


def map_chunk(snap, words, cursor):
    """paint.js's mapChunk: each spoken token's index in the snapshot, by a
    bounded forward scan from `cursor` (-1 for one not found, e.g. a URL
    the server reads as its host). Returns (indices, new cursor)."""
    out = []
    for w in words:
        n, found = norm(w), -1
        for i in range(cursor, min(cursor + 12, len(snap))) if n else ():
            if snap[i][0] == n:
                found = i
                break
        out.append(found)
        if found >= 0:
            cursor = found + 1
    return out, cursor


# ---- where it is on screen --------------------------------------------------

def tokens(lines):
    """Every word on screen as (norm, line, start, end)."""
    out = []
    for n, line in enumerate(lines):
        for m in WORD.finditer(line):
            w = norm(m.group())
            if w:
                out.append((w, n, m.start(), m.end()))
    return out


def shift(old, new, around, radius=40):
    """How many lines the text near line `around` of `old` moved in `new`
    (positive = down): each line with words in it votes for the offset that
    lines it up. None when too few agree, or two offsets tie (a repeated
    paragraph): no mark beats a mark on the copy."""
    where = {}
    for i, line in enumerate(new):
        if LETTERS.search(line):
            where.setdefault(line, []).append(i)
    votes = Counter()
    for o in range(max(0, around - radius), min(len(old), around + radius + 1)):
        for i in where.get(old[o], ())[:8]:
            votes[i - o] += 1
    top = votes.most_common(2)
    if not top or top[0][1] < 3 or (len(top) > 1 and top[1][1] == top[0][1]):
        return None
    return top[0][0]


def locate(snap, s, toks, ref=None, lines=None, span=4):
    """Index in `toks` of snapshot word s, or None.

    Without `ref` (the read's first word found): the occurrence whose
    neighbours agree best with the snapshot's, if it is a clear winner.
    With ref = (lines, line, s) of the last word found: only an occurrence
    where the read should be now, that line moved by the scroll."""
    need = min(3, len(snap) - 1)
    cands = []
    for j, t in enumerate(toks):
        if t[0] == snap[s][0]:
            score = sum(1 for d in range(-span, span + 1)
                        if d and 0 <= s + d < len(snap) and 0 <= j + d < len(toks)
                        and toks[j + d][0] == snap[s + d][0])
            if score >= need:
                cands.append((score, j))
    if ref is None:
        cands.sort(reverse=True)
        clear = cands and (len(cands) == 1 or cands[0][0] > cands[1][0])
        return cands[0][1] if clear else None
    d = shift(ref[0], lines, ref[1])
    if d is None:
        return None
    pred = ref[1] + d
    ahead = 6 + max(0, s - ref[2]) // 5      # lines the read can have moved on
    near = [(sc, -abs(toks[j][1] - pred), j) for sc, j in cands
            if pred - 1 <= toks[j][1] <= pred + ahead]
    return max(near)[2] if near else None


def sentence_span(snap, toks, s, j):
    """First and last screen token of word s's sentence, walking out from
    toks[j]; a token only on one side (a list number) is stepped over."""
    sid = snap[s][1]
    first = last = k = j
    t = s + 1
    while t < len(snap) and snap[t][1] == sid:
        for i in range(k + 1, min(k + 5, len(toks))):
            if toks[i][0] == snap[t][0]:
                k = last = i
                break
        t += 1
    k, t = j, s - 1
    while t >= 0 and snap[t][1] == sid:
        for i in range(k - 1, max(k - 5, -1), -1):
            if toks[i][0] == snap[t][0]:
                k = first = i
                break
        t -= 1
    return first, last


def unique(p, joined):
    it = re.finditer(p, joined)
    return next(it, None) is not None and next(it, None) is None


def pattern(line, joined, a, b):
    """A regex for characters a..b of `line` that matches nowhere else in
    the window (`joined`, every line), or None (identical lines). Context
    is literal, so the lookbehind stays fixed-width as Python's re needs."""
    for k in (4, 8, 12, 20, 32, 64, 200):
        pre, post = line[max(0, a - k):a].lstrip(), line[b:b + k].rstrip()
        p = ((f"(?<={re.escape(pre)})" if pre else "") + re.escape(line[a:b])
             + (f"(?={re.escape(post)})" if post else ""))
        if unique(p, joined):
            return p
        if a - k <= 0 and b + k >= len(line):
            break
    return None


def marker(lines, toks, snap, s, j, mode):
    """The create-marker arguments for word s at toks[j]: mark group 1 for
    the word, 2 for the rest of its sentence. None if nothing can be marked
    uniquely."""
    _, n, a, b = toks[j]
    pieces = []
    if mode in ("both", "sentence"):
        first, last = sentence_span(snap, toks, s, j)
        rows = {}
        for _, ln, ta, tb in toks[first:last + 1]:
            lo, hi = rows.get(ln, (ta, tb))
            rows[ln] = (min(lo, ta), max(hi, tb))
        end_ln = toks[last][1]
        lo, hi = rows[end_ln]
        while hi < len(lines[end_ln]) and lines[end_ln][hi] in ".,;:!?…\"')]”’":
            hi += 1                                   # the sentence's own full stop
        rows[end_ln] = (lo, hi)
        for ln, (lo, hi) in sorted(rows.items()):
            if mode == "both" and ln == n:
                pieces += [(2, ln, lo, a), (2, ln, b, hi)]
            else:
                pieces.append((2, ln, lo, hi))
    if mode in ("both", "word"):
        pieces.append((1, n, a, b))
    joined = "\n".join(lines)
    args = []
    for group, ln, lo, hi in pieces:
        if hi > lo and lines[ln][lo:hi].strip():
            p = pattern(lines[ln], joined, lo, hi)
            if p:
                args += [str(group), p]
    return ["regex"] + args if args else None


# ---- kitty -------------------------------------------------------------------

class Kitty:
    def __init__(self, socket, window):
        self.socket, self.window = socket, window

    def call(self, cmd, *args):
        return subprocess.run(["kitten", "@", "--to", self.socket, cmd,
                               "--match", f"id:{self.window}", *args],
                              capture_output=True, text=True, timeout=2)

    def lines(self):
        """Every line of the window, history included; a wrapped line as
        the rows kitty shows, since marks are matched per row."""
        # shortcut: reads and scans the whole history on every update. Claude
        # Code has none (80 lines); a shell with a long scrollback costs more.
        # Read --extent screen first if that is ever measured slow.
        r = self.call("get-text", "--extent", "all", "--add-wrap-markers")
        if r.returncode:
            raise OSError(r.stderr.strip()[:200] or "get-text failed")
        return re.split(r"\r\n?|\n", r.stdout)

    def theme(self):
        """The window's own colours, as get-colors gives them."""
        c = {}
        for line in self.call("get-colors").stdout.splitlines():
            name, _, val = line.strip().partition(" ")
            if re.fullmatch(r"#[0-9a-fA-F]{6}", val.strip()):
                c[name] = val.strip()
        return c

    def colours(self, theme, opts):
        self.call("set-colors", *(f"{k}={v}" for k, v in palette(theme, opts).items()))


def palette(theme, opts):
    """The mark colours, drawn the way the extension draws its boxes: the
    colour laid over the background at the strength, the sentence at 45% of
    it under the word in "both". kitty has no transparency, so the layers are
    mixed here. Text keeps whichever of the theme's two colours reads better
    on what is under it. In the "text" style a part's letters are the colour
    itself, on what is under it."""
    bg, fg = theme.get("background", "#000000"), theme.get("foreground", "#ffffff")
    color, a = opts["terminal_color"], opts["terminal_strength"] / 100
    both = opts["terminal_highlight"] == "both"
    sentence_text = opts["terminal_sentence_style"] == "text"
    band = bg if sentence_text else mix(bg, color, a * (SENTENCE_SHARE if both else 1))
    under = band if both else bg
    # coloured letters inside coloured letters can't be told apart: the word gets its box
    word_text = opts["terminal_style"] == "text" and not (both and sentence_text)
    word = under if word_text else mix(under, color, a)
    return {"mark1_foreground": color if word_text else ink(word, fg, bg),
            "mark1_background": word,
            "mark2_foreground": color if sentence_text else ink(band, fg, bg),
            "mark2_background": band}


def mix(a, b, t):
    """`t` of colour b over colour a, both #rrggbb."""
    x, y = int(a[1:], 16), int(b[1:], 16)
    return "#" + "".join(f"{round(((x >> s) & 255) * (1 - t) + ((y >> s) & 255) * t):02x}"
                         for s in (16, 8, 0))


def luminance(c):
    """WCAG relative luminance of #rrggbb."""
    x = int(c[1:], 16)
    lin = [(v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
           for v in (((x >> s) & 255) / 255 for s in (16, 8, 0))]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def ink(under, *choices):
    """The colour among `choices` with the most contrast on `under`."""
    lu = luminance(under)
    return max(choices, key=lambda c: (max(lu, luminance(c)) + 0.05)
                                      / (min(lu, luminance(c)) + 0.05))


def kitty_sockets():
    """The control sockets of the running kittys: KITTY_LISTEN_ON in the
    environment of the programs each one runs."""
    kittys, children = set(), {}
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            with open(f"/proc/{p}/stat", encoding="utf-8", errors="replace") as f:
                stat = f.read()
        except OSError:
            continue
        comm = stat[stat.find("(") + 1:stat.rfind(")")]
        ppid = int(stat[stat.rfind(")") + 2:].split()[1])
        if comm == "kitty":
            kittys.add(int(p))
        children.setdefault(ppid, []).append(int(p))
    out = []
    for k in sorted(kittys):
        for child in children.get(k, ()):
            try:
                with open(f"/proc/{child}/environ", "rb") as f:
                    env = f.read().split(b"\0")
            except OSError:
                continue
            sock = next((e[16:].decode(errors="replace") for e in env
                         if e.startswith(b"KITTY_LISTEN_ON=")), None)
            if sock:
                if sock not in out:
                    out.append(sock)
                break
    return out


def focused_window():
    """The kitty window holding the keyboard focus, or None."""
    for sock in kitty_sockets():
        try:
            r = subprocess.run(["kitten", "@", "--to", sock, "ls"],
                               capture_output=True, text=True, timeout=2)
            for osw in json.loads(r.stdout or "[]"):
                for tab in osw.get("tabs", ()):
                    for w in tab.get("windows", ()):
                        if w.get("is_focused"):
                            return Kitty(sock, w["id"])
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
    return None


# ---- the read ----------------------------------------------------------------

def take_over():
    """One copy at a time: stop an older one (it removes its marks as it
    goes) before this one marks anything."""
    os.makedirs(RUN, mode=0o700, exist_ok=True)
    try:
        with open(PIDFILE) as f:
            old = int(f.read())
        with open(f"/proc/{old}/cmdline", "rb") as f:
            if b"kitty_highlight" in f.read() and old != os.getpid():
                os.kill(old, signal.SIGTERM)
                for _ in range(50):
                    if not os.path.exists(f"/proc/{old}"):
                        break
                    time.sleep(0.01)
    except (OSError, ValueError):
        pass
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))


def stamp():
    try:
        return os.stat(paths.SETTINGS).st_mtime_ns
    except OSError:
        return None


def follow(k, server, opts, theme):
    def get(path):
        try:
            with urllib.request.urlopen(server + path, timeout=1) as r:
                return json.load(r)
        except (OSError, ValueError):
            return {}

    utt = chunk = ref = last = last_s = None
    snap, cmap, cursor, idle, checked = [], [], 0, 0, 0.0
    started = time.monotonic()
    stats = Counter()
    seen = stamp()
    while True:
        if stamp() != seen:                  # changed in the widget: show it now
            seen = stamp()
            opts = ks.terminal_settings(ks.load_settings())
            if opts["terminal_highlight"] == "off":
                break
            k.colours(theme, opts)
            last_s = None                    # re-mark at once, in the new mode
        d = get("/now")
        if not d.get("active"):
            if utt is None and time.monotonic() - started > START_WAIT:
                break
            if utt is not None:
                idle += 1
                if idle >= 3:
                    break
            time.sleep(0.1)
            continue
        idle = 0
        if utt is None:
            utt = d.get("utt")
            snap = snapshot(get("/utterance").get("text") or "")
        elif d.get("utt") != utt:
            break                            # another read: its own copy takes over
        if d.get("text") != chunk:
            chunk = d.get("text")
            cmap, cursor = map_chunk(snap, [w[0] for w in d.get("words") or ()], cursor)
        i = d.get("word", -1)
        s = cmap[i] if 0 <= i < len(cmap) else -1
        if s < 0 or (s == last_s and time.monotonic() - checked < RECHECK):
            time.sleep(POLL)
            continue
        new_word = s != last_s
        last_s, checked = s, time.monotonic()
        t0 = time.perf_counter()
        lines = k.lines()
        toks = tokens(lines)
        j = locate(snap, s, toks, ref, lines)
        spec = None
        if j is not None:
            ref = (lines, toks[j][1], s)
            spec = marker(lines, toks, snap, s, j, opts["terminal_highlight"])
        if spec != last:
            k.call("create-marker", *spec) if spec else k.call("remove-marker")
            last = spec
        if new_word:
            stats["marked" if spec else "missed"] += 1
            stats["ms"] += round((time.perf_counter() - t0) * 1000)
        if ref is None and stats["missed"] >= GIVE_UP:
            log(f"read {utt}: never found in kitty window {k.window}, gave up")
            break
        time.sleep(POLL)
    if utt is not None:
        n = stats["marked"] + stats["missed"]
        log(f"read {utt}: {len(snap)} words, marked {stats['marked']} of {n} spoken, "
            f"{stats['ms'] // max(1, n)} ms each, mode={opts['terminal_highlight']}")


def main(argv):
    paths.prepare()
    server = argv[1] if len(argv) > 1 else "http://127.0.0.1:5111"
    opts = ks.terminal_settings(ks.load_settings())
    if opts["terminal_highlight"] == "off":
        return 0
    take_over()
    k = focused_window()
    if k is None:
        return 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        theme = k.theme()
        k.colours(theme, opts)
        follow(k, server, opts, theme)
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"kitty window {k.window}: {e}")      # closed mid-read, socket gone
    finally:
        try:
            k.call("remove-marker")
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            with open(PIDFILE) as f:
                if int(f.read()) == os.getpid():
                    os.remove(PIDFILE)
        except (OSError, ValueError):
            pass
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Exception:              # detached, no stderr: the log is all there is
        import traceback
        log(traceback.format_exc().strip().replace("\n", " | "))
        sys.exit(1)
