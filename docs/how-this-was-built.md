# How this was built

Every line of this repository was written by Claude, in conversation with
Angel Alvarado, across roughly three months of sessions. Vibe-coded, in the
plain sense: nobody opened an editor and typed the implementation.

That is worth saying out loud, because it is usually a warning. It is not a
claim that the code is good. It is a statement about where to look when
something is wrong, and about what was and was not done to earn confidence
in it.

## What held it together

**A claim ledger, which is also what this tool is.** The design was argued
through the thing being designed. Decisions, assumptions and open questions
were written down one line at a time as they were made, and Angel marked
them wrong in the panel. Several were. `.claude/ledgers/` in the consuming
repo holds the record — including the assumptions that turned out to be
false and what replaced them.

**Measurement over assertion.** The repeated failure mode was Claude
reasoning confidently about a cause and being wrong. Three examples, all
real:

- The editor froze. Claude blamed a regex with a backreference, bounded it,
  and nothing changed. Then blamed a second regex, bounded that, and nothing
  changed. The actual cause was an infinite loop in `block_md` that appended
  to a list forever, found by timing the function per input under a SIGALRM
  until one 153-character line named itself. The memory growth had been
  visible from the first `ps` and should have ruled out backtracking
  immediately — a regex burns CPU, not gigabytes.
- The hosted dictation backend was written against a protocol read out of a
  bundle. One probe run disproved two assumptions in a minute: the
  transcript is cumulative, and there is no per-phrase commit at all.
- "It renders fine" was reported from a run that turned out to be a cache
  hit. The cold path had never executed.

**Tests for the bugs that reading cannot catch.** Each of these exists
because something shipped broken:

- `ledger.py --selftest` — inputs that hung the renderer.
- `scripts/test_page.js` — runs the page's JavaScript in a shim DOM, with a
  content-derived stub so transcript concatenation is actually checkable.
- `scripts/test_extension.js` — loads the extension against a stubbed editor
  and invokes every command, because `node --check` only parses and a
  function that is called but never defined is a runtime error. That one
  shipped twice.
- `tests/` — unit tests for the renderer and the dictation helper. Every
  case corresponds to a bug that shipped: the window-seam duplicate, the
  timezone that made every artifact look stale, the path traversal in an
  image reference, the layout resolution order.

`bash scripts/test.sh` runs all four.

Each was verified by mutation: break the fix, confirm the test fails.

## What this does not claim

Coverage is of the specific failures that occurred, not of the surface
area. There are 37 unit tests and four suites, and they exist because
something broke -- not because a number was being chased. Whole features
have no direct test: the dictation backends need a microphone, the panel's
interaction needs an editor, and neither is exercised by CI.

CI runs on every push and pull request (`.github/workflows/ci.yml`) across
Python 3.9 and 3.12, with no `pip install` or `npm install` in it. That
absence is deliberate: the day CI needs a dependency is the day the
"stdlib only" claim in the README has quietly stopped being true.

The hooks ship disabled because an early version hung conversations and the
cause was never found. The Anthropic dictation backend talks to an
undocumented endpoint and is not the default. Both are documented as
unproven rather than quietly carried.

Claude also got things wrong that review caught rather than tests: citing a
convention from files it had itself added, claiming a fix worked when it had
not been exercised, and more than once proposing a design before measuring
the problem. The commit messages record those corrections where they
happened; they are not tidied out.

## If you are evaluating this

Read the commit messages. They say what was measured, what was assumed, and
which earlier claim turned out to be wrong — that is where the real history
is, not here.
