r"""Tests for linux/kitty_highlight.py, the in-place highlighting in kitty
(AUDIT 2026-12-02).

    python3 -B tests/test_kitty_highlight.py

Stdlib only, no kitty: kitty's side is simulated the way kitty's marks.py
does it, one alternation of every pattern, matched line by line, so a test
sees exactly the characters kitty would paint.
"""

import os
import re
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "linux"))
import kitty_highlight as kh  # noqa: E402


def kitty_marks(lines, spec):
    """What kitty paints for create-marker `spec`: (group, line, text)."""
    pairs = list(zip(spec[1::2], spec[2::2]))
    expr = "|".join(f"(?P<g{i}>{p})" for i, (_, p) in enumerate(pairs))
    group = {f"g{i}": int(g) for i, (g, _) in enumerate(pairs)}
    return [(group[m.lastgroup], n, m.group())
            for n, line in enumerate(lines) for m in re.finditer(expr, line)]


def index_of(snap, word, nth=0):
    hits = [i for i, (w, _) in enumerate(snap) if w == word]
    return hits[nth]


SCREEN = [
    "⏺ The three picks are below. Each has a buy link to the store,",
    "  the old price and what it works with. The store is open.",
    "",
    "  Each has a buy link to the store, the old price too.",
    "  something else entirely, with words in it",
    "  and one more line of words here",
]
SELECTED = SCREEN[0][2:] + " " + SCREEN[1][2:]


class Sentences(unittest.TestCase):
    def ids(self, text):
        return [sid for _, sid in kh.snapshot(text)]

    def test_titles_and_initials_do_not_end_one(self):
        self.assertEqual(self.ids("Dr. Smith met J. Doe today. He left."),
                         [0, 0, 0, 0, 0, 0, 1, 1])

    def test_a_wrapped_row_does_not_end_one(self):
        self.assertEqual(self.ids("This sentence is\nwrapped by the terminal. Next one."),
                         [0, 0, 0, 0, 0, 0, 0, 1, 1])

    def test_list_items_and_paragraphs_do(self):
        self.assertEqual(self.ids("Intro line\n- first item\n- second item\n\nNew paragraph"),
                         [0, 0, 1, 1, 2, 2, 3, 3])


class Marks(unittest.TestCase):
    def setUp(self):
        self.snap = kh.snapshot(SELECTED)
        self.toks = kh.tokens(SCREEN)

    def test_sentence_and_word_land_on_the_selection(self):
        s = index_of(self.snap, "store")
        j = kh.locate(self.snap, s, self.toks)
        self.assertEqual(self.toks[j][1], 0)     # not the copy on line 3
        spec = kh.marker(SCREEN, self.toks, self.snap, s, j, "both")
        self.assertEqual(sorted(kitty_marks(SCREEN, spec)), [
            (1, 0, "store"),
            (2, 0, "Each has a buy link to the "),
            (2, 1, "the old price and what it works with."),
        ])

    def test_word_only_and_sentence_only(self):
        s = index_of(self.snap, "price")
        j = kh.locate(self.snap, s, self.toks)
        self.assertEqual(kitty_marks(SCREEN, kh.marker(SCREEN, self.toks, self.snap, s, j, "word")),
                         [(1, 1, "price")])
        groups = {g for g, _, _ in kitty_marks(SCREEN, kh.marker(SCREEN, self.toks, self.snap, s, j, "sentence"))}
        self.assertEqual(groups, {2})

    def test_a_repeated_word_gets_context(self):
        line = "the cat and the dog and the bird"
        p = kh.pattern(line, line, 12, 15)            # the second "the"
        self.assertEqual([m.span() for m in re.finditer(p, line)], [(12, 15)])

    def test_identical_lines_get_no_pattern(self):
        lines = ["same line here", "same line here"]
        self.assertIsNone(kh.pattern(lines[0], "\n".join(lines), 5, 9))


class Scrolling(unittest.TestCase):
    """Claude Code scrolls by redrawing; kitty keeps no history of it."""

    para = ["The 3 picks: BlackShark V2 X for 180 at Ibrahem PC, Logitech G432",
            "for 130 at WatanImall and Roccat Elo Air Wireless for 199."]

    def setUp(self):
        self.screen = (["header line with words"] + self.para
                       + [f"filler line number {i} here" for i in range(5)] + self.para
                       + [f"after line {i} words" for i in range(4)] + ["footer prompt box"])
        self.snap = kh.snapshot(" ".join(self.para))
        self.ref = (self.screen, 8, 3)         # the read is the LOWER copy, line 8

    def test_two_identical_copies_at_the_start_get_no_mark(self):
        self.assertIsNone(kh.locate(self.snap, 3, kh.tokens(self.screen)))

    def test_the_mark_follows_a_scroll(self):
        scrolled = ["more", "new", "lines"] + self.screen[:-3]
        toks = kh.tokens(scrolled)
        j = kh.locate(self.snap, 4, toks, self.ref, scrolled)
        self.assertEqual(toks[j][1], 11)

    def test_the_copy_above_is_never_marked(self):
        # the user's case: the read scrolled out of view, a copy stayed in it
        gone = ["x y z words"] * 6 + self.screen[:4]
        self.assertIsNone(kh.locate(self.snap, 4, kh.tokens(gone), self.ref, gone))

    def test_a_tied_shift_is_no_shift(self):
        old = ["alpha beta gamma"] * 3 + ["delta epsilon zeta"] * 3
        new = old + old
        self.assertIsNone(kh.shift(old, new, 2))


class Chunks(unittest.TestCase):
    def test_spoken_words_not_in_the_text_are_skipped(self):
        # the server reads a URL as its host: "github dot com"
        snap = kh.snapshot("See github.com for the code.")
        idx, cursor = kh.map_chunk(snap, ["See", "github", "dot", "com", "for", "the", "code"], 0)
        self.assertEqual([snap[i][0] if i >= 0 else None for i in idx],
                         ["see", "github", None, "com", "for", "the", "code"])
        self.assertEqual(cursor, len(snap))


class Colours(unittest.TestCase):
    DARK = {"background": "#13131d", "foreground": "#c8c8c8"}

    def opts(self, **kw):
        return kh.ks.terminal_settings(kw)

    def test_mix(self):
        self.assertEqual(kh.mix("#000000", "#ffffff", 0.5), "#808080")
        self.assertEqual(kh.mix("#13131d", "#c8c8c8", 0.0), "#13131d")

    def test_layers_like_the_extension(self):
        # the sentence at 45% of the strength; the word over it in "both"
        p = kh.palette(self.DARK, self.opts(terminal_color="#3d5afe", terminal_strength=40))
        band = kh.mix("#13131d", "#3d5afe", 0.4 * 0.45)
        self.assertEqual(p["mark2_background"], band)
        self.assertEqual(p["mark1_background"], kh.mix(band, "#3d5afe", 0.4))
        self.assertEqual(p["mark1_foreground"], "#c8c8c8")   # light text on dark blue

    def test_text_stays_readable_on_a_strong_light_colour(self):
        p = kh.palette(self.DARK, self.opts(terminal_color="#ffd400", terminal_strength=70))
        self.assertEqual(p["mark1_foreground"], "#13131d")   # dark text on yellow

    def test_the_text_style_colours_the_letters(self):
        p = kh.palette(self.DARK, self.opts(terminal_highlight="word", terminal_style="text",
                                            terminal_color="#00c853"))
        self.assertEqual((p["mark1_foreground"], p["mark1_background"]), ("#00c853", "#13131d"))

    def test_the_sentence_alone_takes_the_full_strength(self):
        # as paint.js: the 45% share is only for the sentence under a word
        p = kh.palette(self.DARK, self.opts(terminal_highlight="sentence",
                                            terminal_color="#00c853", terminal_strength=10))
        self.assertEqual(p["mark2_background"], kh.mix("#13131d", "#00c853", 0.1))

    def test_the_sentence_text_style_colours_its_letters(self):
        for mode in ("sentence", "both"):
            p = kh.palette(self.DARK, self.opts(terminal_highlight=mode,
                                                terminal_sentence_style="text",
                                                terminal_color="#00c853", terminal_strength=40))
            self.assertEqual((p["mark2_foreground"], p["mark2_background"]),
                             ("#00c853", "#13131d"), mode)

    def test_a_text_word_in_a_text_sentence_gets_its_box(self):
        # the same coloured letters in both could not be told apart
        p = kh.palette(self.DARK, self.opts(terminal_sentence_style="text", terminal_style="text",
                                            terminal_color="#3d5afe", terminal_strength=40))
        self.assertEqual(p["mark1_background"], kh.mix("#13131d", "#3d5afe", 0.4))
        self.assertEqual(p["mark1_foreground"], "#c8c8c8")

    def test_bad_settings_fall_back_and_good_ones_are_cleaned(self):
        o = self.opts(terminal_color="red", terminal_strength=500, terminal_style="bold",
                      terminal_sentence_style="italic")
        self.assertEqual((o["terminal_color"], o["terminal_strength"], o["terminal_style"],
                          o["terminal_sentence_style"]),
                         ("#3d5afe", 70, "background", "background"))
        self.assertEqual(kh.ks.check_terminal("terminal_color", "#ABCDEF"), "#abcdef")
        for bad in ("nan", "inf", None):
            with self.assertRaises(ValueError):
                kh.ks.check_terminal("terminal_strength", bad)


if __name__ == "__main__":
    unittest.main()
