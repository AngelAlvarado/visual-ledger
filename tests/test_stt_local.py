#!/usr/bin/env python3
"""Unit tests for the local dictation helper's pure logic.

    python3 -m unittest discover -s tests

Only the parts that need no model and no microphone. The streaming loop is
covered by the stub harness described in docs/how-this-was-built.md.
"""
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load():
    """stt_local.py imports numpy and faster-whisper lazily, inside main()
    and load_model(), so the module itself imports with neither installed."""
    spec = importlib.util.spec_from_file_location(
        "stt_local", ROOT / "scripts" / "stt_local.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Join(unittest.TestCase):
    """Freezing audio out of the rolling window cuts mid-word, so the same
    word is decoded at the end of the frozen chunk AND the start of what
    remains. Measured before the fix: "w3 w3", "w5 w5"."""

    @classmethod
    def setUpClass(cls):
        cls.stt = load()

    def test_trims_the_overlapping_word(self):
        self.assertEqual(self.stt.join("w1 w2 w3", "w3 w4"), "w1 w2 w3 w4")

    def test_trims_a_multi_word_overlap(self):
        self.assertEqual(self.stt.join("a b c", "b c d e"), "a b c d e")

    def test_keeps_genuine_repetition(self):
        # "very very" is speech, not a seam, and must survive.
        self.assertEqual(self.stt.join("", "very very good"), "very very good")

    def test_ignores_punctuation_and_case_at_the_seam(self):
        self.assertEqual(self.stt.join("one Two.", "two three"), "one Two. three")

    def test_empty_sides(self):
        self.assertEqual(self.stt.join("", "a"), "a")
        self.assertEqual(self.stt.join("a", ""), "a")

    def test_no_overlap_is_a_plain_concatenation(self):
        self.assertEqual(self.stt.join("a b", "c d"), "a b c d")


if __name__ == "__main__":
    unittest.main(verbosity=2)
