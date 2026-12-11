#!/usr/bin/env python3
"""Unit tests for ledger.py. Python stdlib only, like the thing it tests.

    python3 -m unittest discover -s tests -v

Every case here corresponds to a bug that actually shipped. That is the
selection rule: this is not coverage for its own sake, it is a regression
net under the specific mistakes this codebase has already made. The commit
that fixed each one explains it in more detail.
"""
import datetime
import importlib.util
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load_ledger(project):
    """Import ledger.py fresh, rooted at `project`.

    ROOT and the layout are resolved at import time, so each test that cares
    about paths needs its own module instance pointed at its own tmpdir.
    """
    os.environ["LEDGER_ROOT"] = str(project)
    spec = importlib.util.spec_from_file_location(
        f"ledger_{abs(hash(str(project)))}", ROOT / "scripts" / "ledger.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Pure(unittest.TestCase):
    """Functions with no filesystem in them."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.led = load_ledger(pathlib.Path(cls.tmp.name))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    # block_md consumed nothing on a line starting with # or | that matched
    # no rule, and appended <p></p> forever. 14.5GB RSS, one core pinned.
    def test_block_md_always_terminates(self):
        for case in ["#11844 touches `x.rb`", "| not a table", "|", "#",
                     "#no-space", "```", "> ", "   ", "#### heading",
                     "- a\n- b", "1. a\n2. b", "plain", ""]:
            with self.subTest(case=case):
                self.assertIsInstance(self.led.block_md(case), str)

    def test_block_md_keeps_the_text(self):
        self.assertIn("#11844", self.led.block_md("#11844 touches x"))
        self.assertIn("<h5>", self.led.block_md("#### heading"))
        self.assertIn("<li>", self.led.block_md("- one\n- two"))

    # md()'s quantifiers are bounded so a pathological line cannot stall it.
    def test_md_inline_markup(self):
        self.assertIn("<code>x</code>", self.led.md("`x`"))
        self.assertIn("<strong>x</strong>", self.led.md("**x**"))
        self.assertIn('<a href="u">t</a>', self.led.md("[t](u)"))

    def test_md_escapes_html(self):
        self.assertNotIn("<script>", self.led.md("<script>alert(1)</script>"))

    def test_md_is_fast_on_adversarial_input(self):
        import time
        hostile = "[" * 4000 + "](" * 400
        start = time.time()
        self.led.md(hostile)
        self.assertLess(time.time() - start, 2.0, "md() is backtracking again")

    # Comment timestamps are UTC with the Z sliced off. Read as local time
    # they land hours in the future and every artifact looks stale.
    def test_utc_assumes_utc_when_unmarked(self):
        d = self.led._utc("2026-09-27T23:58:35")
        self.assertEqual(d.tzinfo, datetime.timezone.utc)
        self.assertEqual(d.hour, 23)

    def test_utc_respects_an_explicit_offset(self):
        d = self.led._utc("2026-09-27T15:50:22-07:00")
        self.assertEqual(d.astimezone(datetime.timezone.utc).hour, 22)

    def test_utc_tolerates_rubbish(self):
        self.assertIsNone(self.led._utc("not a date"))
        self.assertIsNone(self.led._utc(""))

    # linkify must only link ids that exist, and must not corrupt markup.
    def test_linkify_only_links_known_ids(self):
        out = self.led.linkify("see C1 and C99", {"C1"})
        self.assertIn('data-goto="C1"', out)
        self.assertNotIn('data-goto="C99"', out)
        self.assertIn("C99", out)

    def test_linkify_leaves_attributes_alone(self):
        out = self.led.linkify('<a href="C1.html">C1</a>', {"C1"})
        self.assertIn('href="C1.html"', out)


class Layout(unittest.TestCase):
    """Where ledgers live, resolved rather than assumed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = pathlib.Path(self.tmp.name)

    def tearDown(self):
        os.environ.pop("LEDGER_DIR", None)
        self.tmp.cleanup()

    def test_default_layout_is_flat(self):
        led = load_ledger(self.project)
        self.assertEqual(led.PRDS, self.project / ".claude" / "ledgers")
        self.assertEqual(led.MID, "")

    def test_legacy_layout_is_detected(self):
        (self.project / ".claude-supporting-docs" / "prds").mkdir(parents=True)
        led = load_ledger(self.project)
        self.assertEqual(led.MID, "conversations")

    def test_config_file_wins_over_default(self):
        cfg = self.project / ".claude"
        cfg.mkdir()
        (cfg / "ledger.json").write_text('{"base": "docs/led", "mid": "convos"}')
        led = load_ledger(self.project)
        self.assertEqual(led.PRDS, self.project / "docs" / "led")
        self.assertEqual(led.MID, "convos")

    def test_env_wins_over_config(self):
        cfg = self.project / ".claude"
        cfg.mkdir()
        (cfg / "ledger.json").write_text('{"base": "docs/led"}')
        os.environ["LEDGER_DIR"] = "elsewhere"
        led = load_ledger(self.project)
        self.assertEqual(led.PRDS, self.project / "elsewhere")


class Images(unittest.TestCase):
    """Pasted screenshots: inlined, and never read outside the conversation."""

    PNG = bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
        "890000000d4944415478da63fccfc0500f0004850181b0f2d4b40000000049454e44ae426082")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = pathlib.Path(self.tmp.name)
        self.led = load_ledger(self.project)
        self.conv = self.project / "conv"
        (self.conv / "C1").mkdir(parents=True)
        (self.conv / "C1" / "shot.png").write_bytes(self.PNG)

    def tearDown(self):
        self.tmp.cleanup()

    def test_image_is_inlined_and_removed_from_the_text(self):
        out = self.led.inline_images(
            [{"text": "look: ![s](C1/shot.png) ok"}], self.conv)
        self.assertNotIn("C1/shot.png", out[0]["text"])
        self.assertTrue(out[0]["images"][0]["src"].startswith("data:image/png;base64,"))

    def test_missing_file_stays_literal_text(self):
        out = self.led.inline_images([{"text": "![x](C1/nope.png)"}], self.conv)
        self.assertIn("C1/nope.png", out[0]["text"])
        self.assertNotIn("images", out[0])

    def test_path_traversal_is_not_read(self):
        out = self.led.inline_images(
            [{"text": "![x](../../etc/passwd)"}], self.conv)
        self.assertIn("../../etc/passwd", out[0]["text"])
        self.assertNotIn("images", out[0])


class Drift(unittest.TestCase):
    """A claim resolved without touching the file it governs."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = pathlib.Path(self.tmp.name)
        self.led = load_ledger(self.project)
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        for k, v in (("user.email", "t@t"), ("user.name", "t")):
            subprocess.run(["git", "-C", str(self.project), "config", k, v], check=True)
        self.spec = self.project / "spec.md"
        self.spec.write_text("# spec\n")
        subprocess.run(["git", "-C", str(self.project), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.project), "commit", "-qm", "init"],
                       check=True, env={**os.environ,
                                        "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+00:00",
                                        "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+00:00"})

    def tearDown(self):
        self.tmp.cleanup()

    def _resolved_now(self):
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()[:19]
        return [{"claim": "C1", "author": "claude", "at": now,
                 "status": "resolved", "text": "done"}]

    def test_stale_artifact_is_flagged(self):
        claims = [{"id": "C1", "kind": "decision", "text": "x", "artifact": "spec.md"}]
        state, _ = self.led.drift(claims, self._resolved_now())["C1"]
        self.assertEqual(state, "drift")

    def test_uncommitted_edit_counts_as_changed(self):
        # git log alone reports the last COMMIT, which here is January.
        self.spec.write_text("# spec\nedited\n")
        claims = [{"id": "C1", "kind": "decision", "text": "x", "artifact": "spec.md"}]
        state, _ = self.led.drift(claims, self._resolved_now())["C1"]
        self.assertEqual(state, "ok")

    def test_claim_without_artifact_is_never_flagged(self):
        claims = [{"id": "C1", "kind": "finding", "text": "x", "artifact": ""}]
        self.assertNotIn("C1", self.led.drift(claims, self._resolved_now()))

    def test_missing_artifact_reports_rather_than_raising(self):
        claims = [{"id": "C1", "kind": "decision", "text": "x", "artifact": "ghost.md"}]
        state, _ = self.led.drift(claims, self._resolved_now())["C1"]
        self.assertEqual(state, "missing")

    def test_answered_does_not_trigger(self):
        # Only `resolved` means "I changed something".
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()[:19]
        comments = [{"claim": "C1", "author": "claude", "at": now,
                     "status": "answered", "text": "replied"}]
        claims = [{"id": "C1", "kind": "decision", "text": "x", "artifact": "spec.md"}]
        state, _ = self.led.drift(claims, comments)["C1"]
        self.assertEqual(state, "open")


class Transcripts(unittest.TestCase):
    """Turn extraction is incremental; a live transcript is appended to."""

    SID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = pathlib.Path(self.tmp.name)
        self.led = load_ledger(self.project)
        self.led.SESSION_DIR.mkdir(parents=True, exist_ok=True)
        self.jsonl = self.led.SESSION_DIR / f"{self.SID}.jsonl"
        self.conv = self.project / "conv"
        self.conv.mkdir()
        self._write(1, 4)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.led.SESSION_DIR, ignore_errors=True)
        self.tmp.cleanup()

    def _write(self, lo, hi, mode="w"):
        import json
        with self.jsonl.open(mode) as fh:
            for i in range(lo, hi):
                fh.write(json.dumps({
                    "type": "assistant", "timestamp": "2026-11-06T10:00:00Z",
                    "message": {"role": "assistant",
                                "content": [{"type": "text", "text": f"reply {i}"}]},
                }) + "\n")

    def test_reads_turns(self):
        turns = self.led.session_turns(self.SID, self.conv)
        self.assertEqual([t["id"] for t in turns], ["T1", "T2", "T3"])

    def test_appending_keeps_numbering(self):
        self.led.session_turns(self.SID, self.conv)
        self._write(4, 5, mode="a")
        turns = self.led.session_turns(self.SID, self.conv)
        self.assertEqual(turns[-1]["id"], "T4")
        self.assertIn("reply 4", turns[-1]["text"])

    def test_no_duplicates_across_reads(self):
        self.led.session_turns(self.SID, self.conv)
        self._write(4, 6, mode="a")
        turns = self.led.session_turns(self.SID, self.conv)
        self.assertEqual(len(turns), len({t["id"] for t in turns}))

    def test_partial_trailing_line_is_left_for_next_time(self):
        with self.jsonl.open("a") as fh:
            fh.write('{"type":"assistant","mess')      # mid-write
        turns = self.led.session_turns(self.SID, self.conv)
        self.assertEqual(turns[-1]["id"], "T3")

    def test_missing_transcript_is_empty_not_an_error(self):
        self.assertEqual(self.led.session_turns("nope", self.conv), [])


class Adoption(unittest.TestCase):
    """One conversation, one ledger."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = pathlib.Path(self.tmp.name)
        self.led = load_ledger(self.project)
        self.conv = self.led.PRDS / "grp" / "slug"
        self.conv.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _scaffold(self, extra=""):
        (self.conv / "ledger.md").write_text(
            "---\ntitle: t\n---\n\n### C1 decision\n"
            + self.led.PLACEHOLDER_MARK + ".\n" + extra)

    def test_untouched_scaffold_is_adoptable(self):
        self._scaffold()
        self.assertEqual(len(self.led.unbound_scaffolds()), 1)

    def test_a_used_ledger_is_not_adoptable(self):
        (self.conv / "ledger.md").write_text(
            "---\ntitle: t\n---\n\n### C1 decision\nA real claim.\n")
        self.assertEqual(self.led.unbound_scaffolds(), [])

    def test_a_bound_ledger_is_not_adoptable(self):
        self._scaffold()
        p = self.conv / "ledger.md"
        p.write_text(p.read_text().replace("title: t", "title: t\nsession: abc"))
        self.assertEqual(self.led.unbound_scaffolds(), [])

    def test_adopt_writes_the_session_and_keeps_the_path(self):
        self._scaffold()
        got = self.led.adopt(self.conv / "ledger.md", "sid-123")
        self.assertEqual(got, self.conv)
        self.assertIn("session: sid-123", (self.conv / "ledger.md").read_text())


class Conversations(unittest.TestCase):
    """A ledger names the conversation it belongs to, and only one does.

    Two ledgers ended up on one four-month session. known_sessions() is keyed
    by session id, so the second silently shadowed the first: the 42-claim
    ledger stopped being the one ensure() resolved to, and nothing anywhere
    said so because the panel showed a bare uuid.
    """

    SID = "9400fd2b-ab4c-4779-8125-f6cbec4bc128"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = pathlib.Path(self.tmp.name)
        self.led = load_ledger(self.project)
        self.led.SESSION_DIR.mkdir(parents=True, exist_ok=True)
        self.jsonl = self.led.SESSION_DIR / f"{self.SID}.jsonl"

    def tearDown(self):
        import shutil
        shutil.rmtree(self.led.SESSION_DIR, ignore_errors=True)
        self.tmp.cleanup()

    def _transcript(self, *records, pad=0):
        import json
        with self.jsonl.open("w") as fh:
            for _ in range(pad):
                fh.write(json.dumps({"type": "assistant", "message": {}}) + "\n")
            for r in records:
                fh.write(json.dumps(r) + "\n")

    def _ledger(self, group, slug, session=None):
        d = self.led.PRDS / group / slug
        d.mkdir(parents=True)
        fm = "---\ntitle: %s\n%s---\n\n### C1 decision\nA real claim.\n" % (
            slug, f"session: {session}\n" if session else "")
        (d / "ledger.md").write_text(fm)
        return d

    # -- naming ------------------------------------------------------
    def test_custom_title_wins_over_ai_title(self):
        self._transcript({"type": "ai-title", "aiTitle": "Form schema import"},
                         {"type": "custom-title", "customTitle": "Architect: WaveForm"})
        nm = self.led.session_names(self.SID)
        self.assertEqual(nm["label"], "Architect: WaveForm")
        self.assertEqual(nm["ai"], "Form schema import")

    def test_ai_title_used_when_the_tab_was_never_renamed(self):
        self._transcript({"type": "ai-title", "aiTitle": "Form schema import"})
        self.assertEqual(self.led.session_names(self.SID)["label"], "Form schema import")

    def test_falls_back_to_the_short_id(self):
        self._transcript({"type": "assistant", "message": {}})
        self.assertEqual(self.led.session_names(self.SID)["label"], self.SID[:8])

    def test_missing_transcript_is_empty_not_an_error(self):
        self.assertEqual(self.led.session_names("nope"), {})

    def test_title_is_found_without_reading_the_whole_file(self):
        """The real transcript is 48 MB; only the tail may be read."""
        self._transcript({"type": "custom-title", "customTitle": "Architect: WaveForm"},
                         pad=20000)
        nm = self.led.session_names(self.SID, tail=4096)
        self.assertEqual(nm["label"], "Architect: WaveForm")

    def test_a_title_only_near_the_head_is_not_claimed_to_be_known(self):
        """Guards the seam: a tail read must not mislabel, only under-label."""
        import json
        with self.jsonl.open("w") as fh:
            fh.write(json.dumps({"type": "custom-title",
                                 "customTitle": "Architect: WaveForm"}) + "\n")
            for _ in range(20000):
                fh.write(json.dumps({"type": "assistant", "message": {}}) + "\n")
        self.assertEqual(self.led.session_names(self.SID, tail=4096)["label"],
                         self.SID[:8])

    # -- one conversation, one ledger --------------------------------
    def test_no_duplicates_when_each_session_has_one_ledger(self):
        self._ledger("unfiled", "a", self.SID)
        self._ledger("unfiled", "b", "other-sid")
        self.assertEqual(self.led.duplicate_sessions(), {})

    def test_two_ledgers_on_one_session_are_reported(self):
        a = self._ledger("unfiled", "2026-08-16-intake", self.SID)
        b = self._ledger("unfiled", "2026-12-11-architect-waveform", self.SID)
        dupes = self.led.duplicate_sessions()
        self.assertEqual(sorted(d.name for d in dupes[self.SID]),
                         sorted([a.name, b.name]))

    def test_known_sessions_silently_collapses_the_duplicate(self):
        """Why duplicate_sessions() has to exist: this is the shadowing."""
        self._ledger("unfiled", "2026-08-16-intake", self.SID)
        self._ledger("unfiled", "2026-12-11-architect-waveform", self.SID)
        self.assertEqual(len(self.led.known_sessions()), 1)

    def test_unbound_ledgers_are_never_duplicates_of_each_other(self):
        self._ledger("unfiled", "a")
        self._ledger("unfiled", "b")
        self.assertEqual(self.led.duplicate_sessions(), {})

    def test_banner_names_the_other_ledger(self):
        a = self._ledger("unfiled", "2026-08-16-intake", self.SID)
        self._ledger("unfiled", "2026-12-11-architect-waveform", self.SID)
        html = self.led.dupe_banner({"session": self.SID}, str(a))
        self.assertIn("2026-12-11-architect-waveform", html)
        self.assertNotIn("2026-08-16-intake", html)

    def test_no_banner_when_the_conversation_is_uniquely_claimed(self):
        a = self._ledger("unfiled", "2026-08-16-intake", self.SID)
        self.assertEqual(self.led.dupe_banner({"session": self.SID}, str(a)), "")

    def test_new_refuses_a_session_that_already_has_a_ledger(self):
        self._ledger("unfiled", "2026-08-16-intake", self.SID)
        r = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "ledger.py"),
             "--new", "unfiled/second", self.SID],
            capture_output=True, text=True,
            env={**os.environ, "LEDGER_ROOT": str(self.project)})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("already has a ledger", r.stdout + r.stderr)
        self.assertFalse((self.led.PRDS / "unfiled" / "second").exists())

    def test_new_still_works_for_a_fresh_session(self):
        r = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "ledger.py"),
             "--new", "unfiled/first", self.SID],
            capture_output=True, text=True,
            env={**os.environ, "LEDGER_ROOT": str(self.project)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"session: {self.SID}",
                      (self.led.PRDS / "unfiled" / "first" / "ledger.md").read_text())


if __name__ == "__main__":
    unittest.main(verbosity=2)
