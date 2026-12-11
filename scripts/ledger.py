#!/usr/bin/env python3
"""Render a conversation claim-ledger into an annotatable HTML page.

    python3 scripts/ledger/ledger.py <prd-name> <conversation-slug>

Reads   .claude-supporting-docs/prds/<prd>/conversations/<slug>/ledger.md
        .claude-supporting-docs/prds/<prd>/conversations/<slug>/comments.md  (optional)
Writes  .claude-supporting-docs/prds/<prd>/conversations/<slug>/index.html

TWO FILES, TWO OWNERS -- this is the point of the split:
  ledger.md    Claude appends claims. Claude owns it.
  comments.md  Angel appends comments from the browser. Angel owns it.
Neither side rewrites the other's file, so a re-render can never eat a comment
and a new comment can never eat a claim.

ledger.md grammar (append-only, hand-editable):

    ### C14 assumption
    Makeups get a row via `attendance_status_id = 3`.
    > why: the payload carries the status, so absences are already rows

  id     C<n>, stable forever -- comments anchor to it, never to line numbers
  kind   decision | assumption | finding | open | risk
  body   free markdown until the next '### '
  '> '   detail, folded behind a disclosure in the HTML

comments.md grammar (the browser appends this; also hand-editable):

    ### C14 angel 2026-09-10T10:40:00 wrong
    Makeups are a separate table, not a status on this one.

  status  ok | wrong | note | answered | resolved
"""
import html
import json
import pathlib
import re
import sys
import time

def _workspace():
    """The repo whose ledgers we manage -- NOT where this script lives.

    Hardcoding /app made this repo-specific. Walking up from __file__ then
    broke a second way once this shipped as a plugin: the plugin is its own
    git repo, living outside the user's project, so `__file__`'s git root is
    the plugin itself. Ledgers would be written into the tool.

    Order: $LEDGER_ROOT, then the project dir Claude Code exports, then the
    git root above the cwd, then the cwd. __file__ is deliberately not
    consulted -- where the code sits says nothing about which repo is in use.
    """
    import os
    env = os.environ.get("LEDGER_ROOT") or os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return pathlib.Path(env)
    cwd = pathlib.Path.cwd().resolve()
    for d in [cwd, *cwd.parents]:
        if (d / ".git").exists():
            return d
    return cwd


ROOT = _workspace()


def _layout(root):
    """Where ledgers live, and how deep. One source of truth for every caller.

    Hardcoding `.claude-supporting-docs/prds/<prd>/conversations/<slug>` made
    this workflow specific to the repo it was born in. A second repo has no
    such directory, so every ledger landed in the `unfiled/` fallback.

    Resolution order, first hit wins:
      1. $LEDGER_DIR (+ $LEDGER_MID) -- explicit override, no file needed.
      2. <root>/.claude/ledger.json -- {"base": ..., "mid": ..., "groups": [...]}
      3. an existing legacy `.claude-supporting-docs/prds/` -- keeps old repos
         working with no migration.
      4. `.claude/ledgers/<group>/<slug>/` -- the zero-config default. Flat,
         because a repo that has never heard of a PRD should not have to
         invent one to get a ledger.

    `mid` is the segment between group and slug ("conversations" in the legacy
    layout, empty in the default one). `groups` are directories consulted to
    decide whether the current branch names a real group.
    """
    import json as _json
    import os
    env = os.environ.get("LEDGER_DIR")
    if env:
        base = pathlib.Path(env)
        base = base if base.is_absolute() else root / base
        return base, os.environ.get("LEDGER_MID", ""), _DEFAULT_GROUPS

    cfg = root / ".claude" / "ledger.json"
    if cfg.exists():
        try:
            d = _json.loads(cfg.read_text())
            base = pathlib.Path(d.get("base", ".claude/ledgers"))
            base = base if base.is_absolute() else root / base
            return base, d.get("mid", ""), d.get("groups", _DEFAULT_GROUPS)
        except Exception:
            pass          # a broken config must not stop a ledger rendering

    legacy = root / ".claude-supporting-docs" / "prds"
    if legacy.is_dir():
        return legacy, "conversations", _DEFAULT_GROUPS

    return root / ".claude" / "ledgers", "", _DEFAULT_GROUPS


# Directories that mean "this name is a real unit of work". Checked in order
# when defaulting a new ledger's group to the current branch.
_DEFAULT_GROUPS = [".claude/epics", ".claude/prds", ".claude-supporting-docs/prds"]

PRDS, MID, GROUPS = _layout(ROOT)
# Every glob and every path build goes through these two, so the layout is
# stated once. MID empty collapses <group>/<mid>/<slug> to <group>/<slug>.
GLOB = f"*/{MID}/*/ledger.md" if MID else "*/*/ledger.md"


def conv_dir(group, slug, base=None):
    """The directory for one conversation, under the configured layout."""
    b = base or PRDS
    return (b / group / MID / slug) if MID else (b / group / slug)


def group_of(conv):
    """The group name for a conversation dir -- inverse of conv_dir."""
    return conv.parent.parent.name if MID else conv.parent.name


def self_cmd():
    """How to invoke this script, as the reader's shell would see it."""
    me = pathlib.Path(__file__).resolve()
    try:
        return f"python3 {me.relative_to(ROOT)}"
    except ValueError:
        return f"python3 {me}"


def layout_desc():
    seg = f"<group>/{MID}/<slug>" if MID else "<group>/<slug>"
    return f"{PRDS}/{seg}/ledger.md"

# Claude Code names a project directory after its workspace path, with the
# separators turned into dashes: /app -> -app, /workspace -> -workspace.
SESSION_DIR = (pathlib.Path.home() / ".claude" / "projects"
               / str(ROOT).replace("/", "-"))

KINDS = {
    "decision":   ("Decision",   "var(--dec)",  "A choice that closes off alternatives."),
    "assumption": ("Assumption", "var(--asm)",  "Believed, not verified. The dangerous ones."),
    "finding":    ("Finding",    "var(--fnd)",  "Measured against something real."),
    "open":       ("Open",       "var(--opn)",  "Unresolved. Needs an answer to proceed."),
    "risk":       ("Risk",       "var(--rsk)",  "Known way this goes wrong later."),
}
STATUSES = {
    "ok":       ("Confirmed", "var(--ok)"),
    "wrong":    ("Wrong",     "var(--crit)"),
    "note":     ("Note",      "var(--accent)"),
    "answered": ("Answered",  "var(--ok)"),
    "resolved": ("Resolved",  "var(--faint)"),
    "dismissed": ("Dismissed", "var(--faint)"),
    "parked": ("Parked", "var(--warn)"),
}

e = lambda s: html.escape(str(s), quote=True)

# ------------------------------------------------------------------ parsing
CLAIM_RE = re.compile(r"^###\s+(C\d+)\s+(\w+)\s*$")
CMT_RE = re.compile(r"^###\s+(C\d+)\s+(\S+)\s+(\S+)\s+(\w+)\s*$")


def _blocks(text, header_re):
    """Split a markdown file into (match, body-lines) on '### ' headers."""
    out, cur, buf = [], None, []
    for line in text.splitlines():
        m = header_re.match(line)
        if m:
            if cur:
                out.append((cur, buf))
            cur, buf = m, []
        elif cur is not None:
            buf.append(line)
    if cur:
        out.append((cur, buf))
    return out


def parse_ledger(path):
    if not path.exists():
        sys.exit(f"no ledger at {path}")
    meta, text = {}, path.read_text()
    if text.startswith("---\n"):
        fm, _, text = text[4:].partition("\n---\n")
        for line in fm.splitlines():
            k, _, v = line.partition(":")
            if k.strip():
                meta[k.strip()] = v.strip()
    claims = []
    for m, buf in _blocks(text, CLAIM_RE):
        cid, kind = m.group(1), m.group(2).lower()
        if kind not in KINDS:
            sys.exit(f"{path.name}: {cid} has unknown kind {kind!r} "
                     f"(expected one of {', '.join(KINDS)})")
        FIELDS = ("turn:", "context:", "tags:", "artifact:")
        body = [l for l in buf
                if not l.startswith("> ") and not l.startswith(FIELDS)]
        detail = [l[2:] for l in buf if l.startswith("> ")]

        def field(name):
            return next((l.split(":", 1)[1].strip()
                         for l in buf if l.startswith(name + ":")), "")

        claims.append({
            "id": cid, "kind": kind, "turn": field("turn"),
            "context": field("context"),
            # The file this claim governs. Resolving the claim without
            # touching it is the drift this renderer flags.
            "artifact": field("artifact"),
            "tags": [x for x in re.split(r"[,\s]+", field("tags")) if x],
            "text": "\n".join(body).strip(),
            "detail": "\n".join(detail).strip(),
        })
    ids = [c["id"] for c in claims]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        sys.exit(f"{path.name}: duplicate claim ids {sorted(dup)} -- comments would "
                 f"attach to whichever rendered last. Renumber before re-running.")
    return meta, claims


# ----------------------------------------------------------------- drift
# Resolving a claim usually MEANS editing something durable -- a spec, a task
# file, code. Nothing enforced that, so a claim could be marked resolved while
# the artifact kept saying the old thing, and the artifact is the one that
# becomes code. This compares the two dates at render time.
#
# Deliberately not a watcher or a timer: drift is not a function of elapsed
# time, it is a function of one event -- claim resolved, artifact untouched.
# Rendering already happens on every claim edit, every comment, and every
# panel open, so the check rides along on something that already runs.

# Only `resolved` counts. `answered` is usually "I answered your question",
# which carries no artifact obligation -- triggering on it would flag ordinary
# back-and-forth and teach everyone to ignore the badge.
ENCODING_STATUSES = {"resolved"}


def _utc(ts):
    """Parse a comment timestamp, which is UTC written without its marker.

    The panel stamps comments with `new Date().toISOString().slice(0,19)` --
    UTC with the trailing Z sliced off. Read naively that is local time, which
    on a machine at UTC-7 puts every reply seven hours in the future and makes
    every artifact look stale. So: attach UTC unless the string says otherwise.
    """
    import datetime
    s = (ts or "").strip()
    if not s:
        return None
    try:
        d = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.replace(tzinfo=datetime.timezone.utc) if d.tzinfo is None else d


def artifact_changed_at(path):
    """When the artifact last changed, as an aware datetime, or None.

    `git log` alone is wrong here. The normal state in this workflow is a
    tracked file with UNCOMMITTED edits -- Claude edits the spec and does not
    commit -- and git would report the last commit, which can be weeks old. A
    real case while building this: git said Sep 3, the file had been edited
    that minute. So: if git reports the path dirty, trust the working tree.
    """
    import datetime
    import subprocess
    p = (ROOT / path).resolve()
    if not p.exists():
        return None

    def mtime():
        return datetime.datetime.fromtimestamp(p.stat().st_mtime,
                                               datetime.timezone.utc)
    try:
        dirty = subprocess.run(
            ["git", "-C", str(ROOT), "status", "--porcelain", "--", str(p)],
            capture_output=True, text=True, timeout=5)
        if dirty.returncode != 0:
            return mtime()              # not a repo, or git unhappy
        if dirty.stdout.strip():
            return mtime()              # uncommitted edits: the tree is truth
        out = subprocess.run(
            ["git", "-C", str(ROOT), "log", "-1", "--format=%cI", "--", str(p)],
            capture_output=True, text=True, timeout=5)
        committed = _utc(out.stdout.strip()) if out.returncode == 0 else None
        return committed or mtime()     # untracked, or no commit touches it
    except Exception:
        return mtime()                  # git absent or timed out: fail soft


def drift(claims, comments):
    """{claim id: (state, detail)} for claims carrying an artifact.

    state is "ok" (artifact changed at or after the reply), "drift" (it did
    not), "missing" (the path does not resolve) or "open" (not resolved yet).
    Every failure path yields a state rather than an exception: a renderer
    that crashes on a bad path is worse than one that says nothing.
    """
    last = {}
    for c in comments:
        if c["author"].lower() == "claude" and c["status"] in ENCODING_STATUSES:
            last[c["claim"]] = c        # the most recent one wins
    out = {}
    for cl in claims:
        art = cl.get("artifact")
        if not art:
            continue                    # claims without `artifact:` owe nothing
        path = art.split("#", 1)[0].strip()
        rep = last.get(cl["id"])
        if not rep:
            out[cl["id"]] = ("open", path)
            continue
        when = _utc(rep["at"])
        changed = artifact_changed_at(path)
        if changed is None:
            out[cl["id"]] = ("missing", path)
        elif when is None or changed >= when:
            out[cl["id"]] = ("ok", path)
        else:
            out[cl["id"]] = ("drift", f"{path}|{rep['at']}|{changed.date()}")
    return out


# A screenshot is filed under the claim it belongs to -- C8/ab12cd.png --
# so the folder says what the picture is about without opening it. `images/`
# is the fallback for a batch reply, which belongs to several claims at once.
IMG_RE = re.compile(r"!\[[^\]]*\]\(((?:C\d+|images)/[A-Za-z0-9._-]+)\)")
IMG_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
             ".gif": "image/gif", ".webp": "image/webp"}
# A screenshot is the most useful thing to paste into a review comment and the
# most annoying to describe in words. They are inlined as data URIs rather
# than referenced by path because the page has to work in three places -- the
# VS Code webview, a file:// tab and `--serve` -- and only one of those can
# resolve a relative path to disk. index.html is generated and gitignored, so
# the size it costs is not carried anywhere.
IMG_BUDGET = 12 * 1024 * 1024      # total per page, beyond which refs stay text


def inline_images(comments, conv):
    """Replace `![](images/x.png)` in comment text with inline attachments."""
    import base64
    spent = 0
    for c in comments:
        shots = []

        def take(m):
            nonlocal spent
            rel = m.group(1)
            f = conv / rel
            mime = IMG_TYPES.get(f.suffix.lower())
            if not mime or not f.exists():
                return m.group(0)            # leave the text as written
            try:
                raw = f.read_bytes()
            except OSError:
                return m.group(0)
            if spent + len(raw) > IMG_BUDGET:
                return m.group(0)            # over budget: keep it as a path
            spent += len(raw)
            shots.append({"src": f"data:{mime};base64,"
                                 + base64.b64encode(raw).decode(),
                          "name": f.name})
            return ""
        c["text"] = IMG_RE.sub(take, c["text"]).strip()
        if shots:
            c["images"] = shots
    return comments


def parse_comments(path):
    if not path.exists():
        return []
    out = []
    for m, buf in _blocks(path.read_text(), CMT_RE):
        out.append({
            "claim": m.group(1), "author": m.group(2), "at": m.group(3),
            "status": m.group(4).lower() if m.group(4).lower() in STATUSES else "note",
            "text": "\n".join(buf).strip(),
        })
    return out


# ------------------------------------------------------------------ tiny md
def md(s):
    r"""Inline-only markdown: code, bold, links. Claims are one paragraph.

    Every quantifier here is BOUNDED and newline-anchored, which is not
    cosmetic. These ran as `[^\]]+` and friends, and on a transcript turn
    full of `[` with no matching `](` the link rule rescanned to the end
    from every start position: quadratic, and it hung the renderer for
    minutes on 45KB of text. A ledger.py was found pinning a core at 14.5GB
    because of this line.

    Inline markup never spans a newline and is never hundreds of characters
    long, so the bounds cost nothing real and remove the cliff.
    """
    s = e(s)
    s = re.sub(r"`([^`\n]{1,500})`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*\n]{1,500})\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"\[([^\]\n]{1,300})\]\(([^)\s]{1,500})\)", r'<a href="\2">\1</a>', s)
    return s.replace("\n\n", "<br><br>").replace("\n", " ")


# ------------------------------------------------------------------ turns
TURN_RE = re.compile(r"^##\s+(T\d+)\s+(\S+)\s+(\S+)\s*(.*)$")


def parse_turns(path):
    """turns.md -- the actual replies, kept beside the claims they produced.

    The claims are the distillation; without the turn itself the reasoning is
    gone and the ledger cannot be read back as a conversation.

        ## T3 claude 2026-09-10T23:05 Where lesson_order comes from
        <markdown body>
    """
    if not path.exists():
        return []
    out, cur = [], None
    for line in path.read_text().splitlines():
        m = TURN_RE.match(line)
        if m:
            cur = {"id": m.group(1), "author": m.group(2), "at": m.group(3),
                   "title": m.group(4).strip(), "body": []}
            out.append(cur)
        elif cur is not None:
            cur["body"].append(line)
    for c in out:
        c["text"] = "\n".join(c["body"]).strip()
    return out


# Strip the wrappers Claude Code injects, so a turn reads as the reply it was.
#
# The quantifier is BOUNDED on purpose. This was `.*?` with a backreference,
# and on a transcript containing an unclosed <system-reminder> inside a 1.2MB
# line the engine rescanned to end-of-string from every start position --
# quadratic, and in practice it never returned. A ledger.py was found pinning
# a core at 14.5GB RSS on exactly this. A real block is never anywhere near
# 200k characters, so bounding it costs nothing and removes the cliff.
NOISE = re.compile(r"<(system-reminder|ide_opened_file|ide_selection|local-command-[a-z]+|"
                   r"command-name|command-message|command-args)>[\s\S]{0,200000}?</\1>")

# A single reply this long is a paste, not prose, and the Conversation view
# shows 60 of them. Truncating keeps one outlier from dominating the page --
# and keeps the regex above off multi-megabyte strings entirely.
MAX_TURN_CHARS = 20000


def session_turns(session_id, conv, limit=60):
    """Read turns straight out of the session transcript, incrementally.

    Nothing is duplicated into the repo: the .jsonl is the record, it is
    already mounted, and it keeps growing while the session runs. Numbering
    is by position from the start, which is stable because the file is
    append-only -- a claim's `turn: T7` keeps pointing at the same reply.

    THE CACHE USED TO KEY ON SIZE AND MTIME, which meant it missed on every
    single render of a LIVE session: the transcript is being appended to the
    whole time. Each repaint then re-parsed the entire file, and the panel
    repaints on every write to ledger.md. On a 66MB transcript that is
    seconds of CPU and a lot of allocation per keystroke-ish event -- a
    python process was found pinning a core at 14.5GB RSS, which is what
    "the extension keeps breaking VS Code and Claude" actually was.

    Append-only means the work is incremental: remember the byte offset and
    the turn count, then parse only what is new. A render during an active
    session now costs the size of the last few replies rather than the size
    of the conversation.
    """
    src = SESSION_DIR / f"{session_id}.jsonl"
    if not src.exists():
        return []
    size = src.stat().st_size
    cache = conv / ".turns-cache.json"

    turns, start, counted = [], 0, 0
    try:
        blob = json.loads(cache.read_text())
        if (blob.get("session") == session_id and blob.get("limit") == limit
                and isinstance(blob.get("offset"), int)
                and blob["offset"] <= size):
            if blob["offset"] == size:
                return blob["turns"]            # nothing new
            turns = blob["turns"]
            start = blob["offset"]
            counted = blob.get("counted", len(turns))
    except Exception:
        pass                                     # unreadable or old format: full pass

    with src.open("rb") as fh:
        fh.seek(start)
        data = fh.read()
    # A partial last line is normal mid-write; leave it for the next render
    # rather than parsing half a JSON object.
    nl = data.rfind(b"\n")
    consumed = start + (nl + 1 if nl >= 0 else 0)
    for line in data[:nl + 1].decode("utf-8", "ignore").splitlines() if nl >= 0 else []:
        try:
            d = json.loads(line)
        except Exception:
            continue
        kind = d.get("type")
        if kind not in ("assistant", "user"):
            continue
        msg = d.get("message") or {}
        content = msg.get("content")
        text = ""
        if kind == "assistant" and isinstance(content, list):
            text = "\n\n".join(b.get("text", "") for b in content
                                if isinstance(b, dict) and b.get("type") == "text")
        elif kind == "user" and isinstance(content, str):
            text = content
        if not text.strip():
            continue
        if len(text) > MAX_TURN_CHARS:
            text = text[:MAX_TURN_CHARS] + "\n\n[... truncated]"
        text = NOISE.sub("", text).strip()
        if not text:
            continue
        counted += 1
        turns.append({"id": f"T{counted}",
                      "author": "claude" if kind == "assistant" else "angel",
                      "at": (d.get("timestamp") or "")[:19],
                      "title": "", "text": text})
    if limit:
        turns = turns[-limit:]
    try:
        cache.write_text(json.dumps({"session": session_id, "limit": limit,
                                     "offset": consumed, "counted": counted,
                                     "turns": turns}))
    except Exception:
        pass
    return turns


def read_turns(meta, conv):
    manual = parse_turns(conv / "turns.md")
    if manual:
        return manual
    sid = meta.get("session")
    return session_turns(sid, conv) if sid else []


def block_md(text):
    """Block-level markdown: headings, lists, tables, fenced code, quotes."""
    out, lines, i = [], text.split("\n"), 0
    while i < len(lines):
        l = lines[i]
        if l.startswith("```"):
            buf, i = [], i + 1
            while i < len(lines) and not lines[i].startswith("```"):
                buf.append(lines[i]); i += 1
            out.append(f'<pre class="cb"><code>{e(chr(10).join(buf))}</code></pre>'); i += 1
        elif re.match(r"^#{1,4} ", l):
            n = len(l) - len(l.lstrip("#"))
            h = min(n + 2, 5)
            out.append(f"<h{h}>{md(l[n + 1:])}</h{h}>"); i += 1
        elif l.startswith("|") and i + 1 < len(lines) and \
                set(lines[i + 1].replace("|", "").strip()) <= set("-: "):
            hdr = [c.strip() for c in l.strip("|").split("|")]
            i += 2
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                rows.append([c.strip() for c in lines[i].strip("|").split("|")]); i += 1
            th = "".join(f"<th>{md(c)}</th>" for c in hdr)
            tb = "".join("<tr>" + "".join(f"<td>{md(c)}</td>" for c in r) + "</tr>" for r in rows)
            out.append(f'<div class="tw"><table><thead><tr>{th}</tr></thead>'
                       f"<tbody>{tb}</tbody></table></div>")
        elif re.match(r"^\s*[-*] ", l) or re.match(r"^\s*\d+\. ", l):
            ordered = bool(re.match(r"^\s*\d+\. ", l))
            items = []
            while i < len(lines) and (re.match(r"^\s*[-*] ", lines[i])
                                      or re.match(r"^\s*\d+\. ", lines[i])):
                items.append(re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "", lines[i])); i += 1
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join(f"<li>{md(x)}</li>" for x in items) + f"</{tag}>")
        elif l.startswith("> "):
            buf = []
            while i < len(lines) and lines[i].startswith("> "):
                buf.append(lines[i][2:]); i += 1
            out.append(f"<blockquote>{md(' '.join(buf))}</blockquote>")
        elif not l.strip():
            i += 1
        else:
            buf = []
            while i < len(lines) and lines[i].strip() and not lines[i].startswith(("#", "|", "```", "> ")) \
                    and not re.match(r"^\s*(?:[-*]|\d+\.) ", lines[i]):
                buf.append(lines[i]); i += 1
            if not buf:
                # ALWAYS MAKE PROGRESS. This branch's guard skips lines
                # starting with # or |, but the rules above only claim them
                # in stricter forms -- a heading needs "# " with a space, a
                # table needs a separator on the next line. So "#11844" or a
                # lone "|" matched nothing, consumed nothing, and appended
                # <p></p> forever. That infinite loop is what ate 14.5GB and
                # pinned a core; it was reported as "the extension keeps
                # breaking VS Code and Claude". Taking the line as a plain
                # paragraph is both correct and terminating.
                buf = [lines[i]]
                i += 1
            out.append(f"<p>{md(' '.join(buf))}</p>")
    return "".join(out)


def turns_html(turns, claims):
    if not turns:
        return ('<p class="empty">No turns recorded yet. Claude writes them to '
                '<code>turns.md</code> beside the claims.</p>')
    by_turn = {}
    for c in claims:
        if c.get("turn"):
            by_turn.setdefault(c["turn"], []).append(c["id"])
    out = []
    for tn in turns:
        cids = "".join('<button class="fjump" data-goto="%s">%s</button>' % (e(i), e(i))
                       for i in by_turn.get(tn["id"], []))
        title = '<span class="ttitle">%s</span>' % e(tn["title"]) if tn["title"] else ""
        out.append(
            '<article class="turn-card" id="turn-%s"><div class="tmeta">'
            '<strong>%s</strong><span>%s</span>%s<span class="spacer"></span>%s</div>'
            '<div class="tbody">%s</div></article>'
            % (e(tn["id"]), e(tn["author"]), e(tn["at"].replace("T", " ")[:16]),
               title, cids, block_md(tn["text"])))
    return "".join(out)


# ------------------------------------------------------------------ styles
CSS = """
:root{--bg:#FBFCFD;--panel:#FFF;--ink:#141A1D;--muted:#5A676E;--faint:#8C979D;--line:#E2E7EA;
 --line2:#EDF1F3;--accent:#1F6F78;--code:#F3F6F8;--thread:#F7F9FA;
 --shadow:0 1px 2px rgba(20,26,29,.05),0 8px 24px -12px rgba(20,26,29,.14);
 --ok:#3F7A36;--warn:#9C6413;--crit:#A8283A;
 --dec:#1F6F78;--asm:#9C6413;--fnd:#3F7A36;--opn:#8244A0;--rsk:#A8283A}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0E1214;--panel:#161C1F;
 --ink:#E8EDEF;--muted:#9AA7AD;--faint:#6F7C82;--line:#242D31;--line2:#1D2528;--accent:#5FBFC7;
 --code:#111719;--thread:#12181A;--shadow:0 1px 2px rgba(0,0,0,.4),0 8px 24px -12px rgba(0,0,0,.6);
 --ok:#7FC471;--warn:#E0A44B;--crit:#E8798A;
 --dec:#5FBFC7;--asm:#E0A44B;--fnd:#7FC471;--opn:#C08FDB;--rsk:#E8798A}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font-size:15px;line-height:1.55;
 font-family:"IBM Plex Sans",ui-sans-serif,system-ui,sans-serif;-webkit-font-smoothing:antialiased}
code,.mono{font-family:"IBM Plex Mono",ui-monospace,Menlo,monospace}
code{background:var(--code);padding:1px 5px;border-radius:4px;font-size:.9em}
a{color:var(--accent)}
.wrap{max-width:940px;margin:0 auto;padding:0 24px}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
header.top{border-bottom:1px solid var(--line);padding:44px 0 26px;background:var(--panel)}
.eyebrow{font-size:11px;letter-spacing:.14em;text-transform:uppercase;color:var(--faint);
 font-weight:600;display:block;margin-bottom:12px}
h1{font-size:clamp(26px,3.6vw,36px);font-weight:600;letter-spacing:-.022em;line-height:1.1;margin:0}
.lede{color:var(--muted);max-width:66ch;margin:12px 0 0}

/* sticky control bar ------------------------------------------------ */
.bar{position:sticky;top:0;z-index:40;background:var(--panel);border-bottom:1px solid var(--line);
 padding:10px 0;box-shadow:var(--shadow)}
.barin{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.chip{border:1px solid var(--line);background:transparent;color:var(--muted);border-radius:999px;
 padding:5px 12px;font:inherit;font-size:12.5px;cursor:pointer;display:inline-flex;gap:7px;align-items:center}
.chip:hover{border-color:var(--accent);color:var(--ink)}
.chip[aria-pressed="true"]{background:var(--accent);border-color:var(--accent);color:#fff}
.chip i{width:7px;height:7px;border-radius:50%;background:var(--k);display:inline-block}
.chip b{font-variant-numeric:tabular-nums;font-weight:600}
.spacer{flex:1 1 auto}
.btn{border:1px solid var(--line);background:var(--panel);color:var(--ink);border-radius:7px;
 padding:6px 12px;font:inherit;font-size:13px;cursor:pointer}
.btn:hover{border-color:var(--accent)}
.btn.primary{background:var(--accent);border-color:var(--accent);color:#fff}
.btn:disabled{opacity:.45;cursor:not-allowed}
.sync{font-size:12px;color:var(--faint);display:inline-flex;align-items:center;gap:6px}
.sync b{color:var(--ink);font-weight:600}
.dot{width:8px;height:8px;border-radius:50%;background:var(--faint);flex:none}
.dot.live{background:var(--ok)}.dot.buffer{background:var(--warn)}

/* claims ------------------------------------------------------------ */
.claim{border:1px solid var(--line);border-radius:10px;background:var(--panel);margin:14px 0;
 box-shadow:var(--shadow);overflow:hidden}
.claim.hide{display:none}
.crow{display:grid;grid-template-columns:64px 1fr auto;gap:14px;padding:14px 16px;align-items:start}
.cid{font-size:12.5px;color:var(--faint);font-weight:600;padding-top:2px}
.ctext{min-width:0}
.kind{font-size:10.5px;letter-spacing:.09em;text-transform:uppercase;font-weight:600;color:var(--k);
 display:block;margin-bottom:3px}
.detail{margin-top:8px}
.detail summary{font-size:12.5px;color:var(--faint);cursor:pointer;list-style:none}
.detail summary::-webkit-details-marker{display:none}
.detail summary::before{content:"\\25B8 ";color:var(--faint)}
.detail[open] summary::before{content:"\\25BE "}
.detail p{margin:8px 0 0;color:var(--muted);font-size:14px;border-left:2px solid var(--line);padding-left:12px}
.ctx{margin:7px 0 0;font-size:12.5px;color:var(--faint);font-style:italic}
.cmeta2{margin-top:9px;display:flex;gap:6px;flex-wrap:wrap}
.tag{border:1px solid var(--line);background:transparent;color:var(--faint);border-radius:5px;
 padding:1px 8px;font:inherit;font-size:11px;cursor:pointer}
.tag:hover{border-color:var(--accent);color:var(--accent)}
.tag.src{border-style:dashed}
.tag.on{background:var(--accent);border-color:var(--accent);color:#fff}
.acts{display:flex;gap:5px;flex:none}
.addbtn{opacity:0;border:1px solid var(--line);background:var(--panel);color:var(--muted);
 border-radius:6px;width:28px;height:28px;font-size:16px;line-height:1;cursor:pointer;flex:none}
.claim:hover .addbtn,.addbtn:focus{opacity:1}
.xbtn:hover{border-color:var(--crit);color:var(--crit)}
.cact{display:flex;gap:8px;align-items:center;padding:10px 16px 12px 78px;
 background:var(--thread);border-top:1px solid var(--line2);font-size:12.5px;color:var(--accent)}
.cact .btn{padding:4px 12px;font-size:12.5px}
.cact .btn.send{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600}
.addbtn:hover{border-color:var(--accent);color:var(--accent)}
.claim.commented{border-left:3px solid var(--accent)}
.claim.wrongf{border-left:3px solid var(--crit)}
.turn{font-size:10px;letter-spacing:.07em;text-transform:uppercase;font-weight:600;color:var(--t);
 border:1px solid var(--t);border-radius:999px;padding:0 7px;margin-left:8px;white-space:nowrap}
.fback{font-size:12.5px;color:var(--accent);border:1px solid var(--accent);
 border-radius:999px;padding:1px 9px}
.claim.focus{border-left:3px solid var(--opn);box-shadow:0 0 0 1px var(--opn),var(--shadow)}
.claim.focus.flash{animation:flash 1.4s ease-out}
@keyframes flash{0%{box-shadow:0 0 0 4px var(--opn)}100%{box-shadow:0 0 0 1px var(--opn),var(--shadow)}}
.focusbar{background:var(--panel);border-bottom:1px solid var(--opn)}
.focusin{display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding-top:10px;padding-bottom:10px}
.focusbar strong{font-size:13px;color:var(--opn)}
.fdot{width:8px;height:8px;border-radius:50%;background:var(--opn);flex:none;
 box-shadow:0 0 0 4px color-mix(in srgb,var(--opn) 22%,transparent)}
.fnote{font-size:12.5px;color:var(--muted)}
.fjump{border:1px solid var(--opn);background:transparent;color:var(--opn);border-radius:6px;
 padding:3px 10px;font:inherit;font-size:12px;font-weight:600;cursor:pointer}
.fjump:hover{background:var(--opn);color:var(--bg)}
.claim.dim{opacity:.62;border-left:3px solid var(--faint)}
.claim.dim:hover{opacity:1}
.archive{margin:26px 0 10px;border-top:1px solid var(--line);padding-top:14px}
.archive[hidden]{display:none}
.archive > summary{cursor:pointer;font-size:12.5px;color:var(--faint);letter-spacing:.05em;
 text-transform:uppercase;font-weight:600;list-style:none}
.archive > summary::-webkit-details-marker{display:none}
.archive > summary::before{content:"▸ "}
.archive[open] > summary::before{content:"▾ "}
.archive > summary b{font-variant-numeric:tabular-nums;color:var(--muted)}
.arcnote{font-size:12px;color:var(--faint);margin:8px 0 0}

/* threads ----------------------------------------------------------- */
.thread{background:var(--thread);border-top:1px solid var(--line2);padding:0}
.cmt{padding:12px 16px 12px 78px;border-bottom:1px solid var(--line2)}
.cmt:last-child{border-bottom:0}
.cmeta{font-size:12px;color:var(--faint);margin-bottom:4px;display:flex;gap:8px;align-items:center}
.cmeta strong{color:var(--ink);font-weight:600}
.pill{font-size:10.5px;letter-spacing:.06em;text-transform:uppercase;font-weight:600;
 border:1px solid var(--p);color:var(--p);border-radius:999px;padding:1px 8px}
.cbody{font-size:14.2px;white-space:pre-wrap;overflow-x:auto}
.cbody.clip{max-height:9.5em;overflow:hidden;position:relative;
 -webkit-mask-image:linear-gradient(#000 60%,transparent);mask-image:linear-gradient(#000 60%,transparent)}
.more{margin-top:6px;border:1px solid var(--line);background:var(--panel);color:var(--muted);
 border-radius:6px;padding:3px 10px;font:inherit;font-size:11.5px;cursor:pointer}
.more:hover{border-color:var(--accent);color:var(--ink)}
.pend{font-size:10.5px;color:var(--warn);border:1px dashed var(--warn);border-radius:999px;padding:1px 7px}

/* composer ---------------------------------------------------------- */
.compose{padding:12px 16px 14px 78px;background:var(--thread);border-top:1px solid var(--line2)}
.compose.batch{padding:0 0 12px;background:transparent;border-top:0}
.sendbar{position:sticky;bottom:0;z-index:30;background:var(--panel);
 border-top:1px solid var(--accent);box-shadow:0 -8px 24px -14px rgba(0,0,0,.5)}
.sendbar[hidden]{display:none}
.sendin{display:flex;gap:14px;align-items:center;padding:13px 24px}
.sendtxt{font-size:13px;color:var(--muted)}
.sendtxt strong{color:var(--ink);display:block;font-size:14px}
.sendin .btn{padding:9px 18px;font-size:14px}
.sendin #copy2{margin-left:auto}
.btn.send{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600}
.btn.send:hover{filter:brightness(1.1)}
.turn-card{border:1px solid var(--line);border-radius:10px;background:var(--panel);
 margin:16px 0;box-shadow:var(--shadow);overflow:hidden}
.tmeta{display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:11px 18px;
 border-bottom:1px solid var(--line2);font-size:12px;color:var(--faint);background:var(--thread)}
.tmeta strong{color:var(--ink);font-size:13px}
.ttitle{color:var(--muted);font-weight:500}
.tbody{padding:6px 18px 18px}
.tbody h3,.tbody h4,.tbody h5{margin:20px 0 6px;font-size:15px;font-weight:600;letter-spacing:-.01em}
.tbody p{margin:9px 0;color:var(--muted)}
.tbody li{color:var(--muted);margin:3px 0}
.tbody blockquote{margin:10px 0;padding-left:13px;border-left:2px solid var(--line);color:var(--faint)}
.cb{background:var(--code);border:1px solid var(--line2);border-radius:8px;padding:12px 14px;
 overflow-x:auto;font-size:12.5px;margin:10px 0}
.tw{overflow-x:auto;border:1px solid var(--line);border-radius:8px;margin:10px 0}
.tw table{border-collapse:collapse;width:100%}
.tw th{font-size:11px;letter-spacing:.07em;text-transform:uppercase;color:var(--faint);
 text-align:left;padding:9px 13px;border-bottom:1px solid var(--line)}
.tw td{padding:9px 13px;border-bottom:1px solid var(--line2);font-size:13.5px;color:var(--muted)}
.tw tr:last-child td{border-bottom:0}
.compose textarea{width:100%;min-height:74px;resize:vertical;border:1px solid var(--line);
 border-radius:7px;background:var(--panel);color:var(--ink);font:inherit;font-size:14px;padding:9px 11px}
.compose textarea:focus{outline:2px solid var(--accent);outline-offset:-1px;border-color:var(--accent)}
/* Dictation. Three states, because a mic that does not visibly hear you is
   indistinguishable from a broken one: idle, connecting, listening.

   The button sits in the textarea's top-right corner rather than in the
   action row: it acts on the box, not on the claim, and the action row is
   already six buttons of decisions you have to read. A bare glyph there is
   recognised without being read. */
.tawrap{position:relative}
.tawrap textarea{padding-right:38px}     /* keep text clear of the glyph */
button.mic{position:absolute;top:7px;right:7px;width:26px;height:26px;padding:0;
  display:flex;align-items:center;justify-content:center;cursor:pointer;
  border:1px solid transparent;border-radius:7px;background:transparent;
  color:var(--faint);transition:color .15s,background .15s,border-color .15s}
button.mic:hover{background:var(--code);color:var(--muted)}
button.mic:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
button.mic .micico{flex:none;pointer-events:none}
button.mic[data-state="connecting"]{color:var(--warn);border-color:var(--warn)}
button.mic[data-state="connecting"] .micico{animation:micblink .8s infinite}
/* Live state is the accent -- the same colour as the primary action. Red
   reads as an error, and listening is not one. */
button.mic[data-state="listening"]{color:var(--accent);border-color:var(--accent);
  background:var(--code);animation:micpulse 1.4s infinite}
button.mic[disabled]{opacity:.35;cursor:default}
@keyframes micblink{0%,100%{opacity:1}50%{opacity:.25}}
@keyframes micpulse{0%{box-shadow:0 0 0 0 rgba(95,191,199,.5)}
                    70%{box-shadow:0 0 0 6px rgba(95,191,199,0)}
                    100%{box-shadow:0 0 0 0 rgba(95,191,199,0)}}
/* Interim text is not yours yet -- the service can still revise it, so it
   reads as provisional until an endpoint frame commits it into the textarea. */
.compose textarea.dictating{border-color:var(--accent)}
.interim{color:var(--faint);font-style:italic;padding:5px 2px 0;font-size:12px;min-height:1em}
.unclear{color:var(--warn);font-size:11.5px;padding:5px 2px 0;font-variant-numeric:tabular-nums}
.micerr{color:var(--crit);font-size:12px;padding:5px 2px 0;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
/* Artifact chip. Neutral while the claim is open, green once the file has
   moved, red when it has not -- the one state that is a to-do. */
/* Refresh. Quiet until the panel is actually behind -- a button that always
   looks urgent stops meaning anything. */
.chip.refresh{display:inline-flex;align-items:center;gap:5px}
.chip.refresh.stale{color:var(--warn);border-color:var(--warn);font-weight:600}
.chip.refresh.stale svg{animation:micblink 1.4s infinite}
/* Jumping between claims. They cross-reference constantly and the list can
   run to dozens, so both the box and the inline references land you on the
   card and say so with a flash -- scrolling silently leaves you unsure
   whether anything happened. */
.goto{width:104px;font:inherit;font-size:12.5px;padding:5px 9px;border-radius:999px;
  border:1px solid var(--line);background:var(--panel);color:var(--ink)}
.goto:focus{outline:2px solid var(--accent);outline-offset:-1px}
.cref{font:inherit;font-size:inherit;color:var(--accent);background:none;padding:0 1px;
  border:0;border-bottom:1px dashed currentColor;cursor:pointer}
.cref:hover{background:var(--code)}
@keyframes claimflash{0%{box-shadow:0 0 0 3px var(--accent)}100%{box-shadow:0 0 0 3px transparent}}
.claim.flash{animation:claimflash 1.1s ease-out}
.tag.art{border-style:dashed}
.tag.art.ok{color:var(--ok);border-color:var(--ok)}
.tag.art.drift{color:var(--crit);border-color:var(--crit);font-weight:600}
.tag.art.missing{color:var(--warn);border-color:var(--warn)}
/* Pasted screenshots. Capped in height so a tall one does not push the rest
   of the thread off the screen; click opens it at full size. */
.shot{display:block;max-width:100%;max-height:300px;margin:8px 0 2px;cursor:zoom-in;
  border:1px solid var(--line);border-radius:7px;background:var(--code)}
.shot.full{max-height:none;cursor:zoom-out}
.pasting{opacity:.6}
.crow2{display:flex;gap:8px;margin-top:9px;align-items:center;flex-wrap:wrap}
.hint{font-size:11.5px;color:var(--faint)}
.empty{color:var(--faint);text-align:center;padding:40px 0;font-size:14px}
.convs{background:var(--panel);border-bottom:1px solid var(--line)}
.convsin{display:flex;gap:6px;align-items:center;flex-wrap:wrap;padding-top:9px;padding-bottom:9px}
.convlbl{font-size:10.5px;letter-spacing:.13em;text-transform:uppercase;color:var(--faint);
 font-weight:600;margin-right:6px}
.ctab{border:1px solid var(--line);background:transparent;color:var(--muted);border-radius:7px;
 padding:5px 11px;font:inherit;font-size:12.5px;cursor:pointer;display:inline-flex;gap:8px;align-items:center}
.ctab:hover{border-color:var(--accent);color:var(--ink)}
.ctab.on{border-color:var(--accent);color:var(--ink);background:var(--thread);font-weight:600}
.cnt{font-size:11px;color:var(--faint);font-variant-numeric:tabular-nums}
.cnt.op{color:var(--opn)}.cnt.wr{color:var(--crit);font-weight:600}
.src{margin:14px 0 0;font-size:12.5px;color:var(--faint)}
.src .convname{color:var(--ink);font-weight:600}
.focusbar.dupe{--opn:var(--warn)}
.focusbar.dupe .fdot{background:var(--warn)}
.src a{color:var(--accent);text-decoration:none}.src a:hover{text-decoration:underline}
footer{border-top:1px solid var(--line);padding:26px 0 60px;color:var(--faint);font-size:12.5px}
@media(max-width:640px){.crow{grid-template-columns:44px 1fr auto;gap:9px}
 .cmt,.compose{padding-left:20px}.addbtn{opacity:1}}
"""


# ------------------------------------------------------------------ behavior
JS = r"""
const CLAIMS=__CLAIMS__, DISK=__COMMENTS__, DISK_MD=__DISKMD__;
const SLUG=__SLUG__, RENDER_ID=__RENDERID__, AUTHOR=__AUTHOR__;
const STATUSES=__STATUSES__, FOCUS=__FOCUS__, TAGS=__TAGS__;
/* Baked at render time, then recomputed after every comment: submitting adds to
   DISK client-side without re-running ledger.py, so a server-side snapshot goes
   stale the moment you comment -- the turn would never flip and the Send bar
   would never appear. Must mirror turns() in the python exactly. */
let TURNS=__TURNS__;
const CLOSERS=["dismissed","ok","parked"];
function computeTurns(){
  const last={}; all().forEach(c=>{last[c.claim]=c;});
  const out={};
  CLAIMS.forEach(cl=>{
    const c=last[cl.id];
    if(!c) out[cl.id]=(cl.kind==="open")?"you":"closed";
    else if(CLOSERS.indexOf(c.status)>=0) out[cl.id]="closed";
    else if(String(c.author).toLowerCase()==="claude") out[cl.id]=(cl.kind==="open")?"you":"closed";
    else out[cl.id]="claude";
  });
  /* Mirrors the python: an archived claim is closed, and focus cannot
     override that. Otherwise dismissing a focused card leaves the chip
     claiming it still needs you. */
  const arch=new Set(CLAIMS.filter(c=>{const l=last[c.id];
    return l&&(l.status==="dismissed"||l.status==="parked");}).map(c=>c.id));
  FOCUS.forEach(i=>{if(out[i]!=="claude"&&!arch.has(i)) out[i]="you";});
  arch.forEach(i=>{out[i]="closed";});
  return out;
}

/* Pending comments are keyed by RENDER_ID. When ledger.py re-renders, the id
   changes and any buffer from an older render is dropped -- by then those
   comments are in comments.md and rendering them again would double them. */
const PKEY = `ledger:${SLUG}:${RENDER_ID}`;
for(let i=localStorage.length-1;i>=0;i--){const k=localStorage.key(i);
  if(k.startsWith(`ledger:${SLUG}:`) && k!==PKEY) localStorage.removeItem(k);}
let pending=[];
try{pending=JSON.parse(localStorage.getItem(PKEY)||"[]");}catch(e){pending=[];}
const savePending=()=>{try{localStorage.setItem(PKEY,JSON.stringify(pending));}catch(e){}};

/* ---- disk layer -----------------------------------------------------
   Two hosts, both of which write to comments.md without asking permission:
     VSCODE  rendered by the extension -> postMessage, extension appends
     SERVED  ledger.py --serve          -> POST /api/comment
   Anything else (a file:// page, a preview tab) is read-only and says so.
   A third branch used to try the File System Access API. It was removed: it
   cannot work in Firefox at all, and its failure showed up as a bare
   "Folder not connected: TypeError". */
const SERVED = location.protocol==="http:" || location.protocol==="https:";
let VSC=null;
try{ if(typeof acquireVsCodeApi!=="undefined") VSC=acquireVsCodeApi(); }catch(err){ VSC=null; }
/* The webview store is shared: `conv` identifies the conversation for the
   extension, and saveUI() keeps the view state beside it. Each writes its
   own keys and preserves the other's -- an early version of saveUI replaced
   the whole object and silently dropped `conv`. */
function uiState(patch){
  if(!VSC) return {};
  let cur={}; try{ cur=VSC.getState()||{}; }catch(err){ cur={}; }
  if(!patch) return cur;
  try{ VSC.setState(Object.assign({},cur,patch)); }catch(err){}
  return cur;
}
if(VSC) uiState({conv:__CONVDIR__});
const MODE = VSC ? "vscode" : (SERVED ? "served" : "readonly");

async function post(c){
  const r=await fetch("api/comment",{method:"POST",
    headers:{"Content-Type":"application/json"},body:JSON.stringify(c)});
  if(!r.ok) throw new Error("HTTP "+r.status);
  return r.json();
}

function setStatus(msg,live){
  const d=document.getElementById("dot"), t=document.getElementById("stxt");
  d.className="dot"+(live?" live":(pending.length?" buffer":""));
  t.textContent=msg;
}
function statusLine(){
  const n=pending.length;
  if(MODE==="vscode") return ["VS Code panel - writing to comments.md",true];
  if(MODE==="served") return ["Served - writing to comments.md",true];
  return [n?`${n} comment${n>1?"s":""} held in this browser - use Copy`
           :"Read-only: open with 'Ledger: review' in VS Code to comment",false];
}

/* ---- rendering ---------------------------------------------------- */
const all=()=>DISK.concat(pending.map(p=>({...p,pending:true})));
/* Default to the open claims: they are why the page is open. Clicking the
   pressed chip clears it and shows everything. */
let tagFilter=null;
let filter=null, onlyUncommented=false, onlyClaude=false,
    onlyMine=CLAIMS.some(c=>TURNS[c.id]==="you");

/* ---- surviving a repaint -------------------------------------------
   Claude edits ledger.md while you are looking at the panel, and the
   extension answers by replacing webview.html wholesale. That destroys the
   DOM: a half-typed comment, the caret, the scroll position, which filter
   was on and which card you were reading all vanish, and cards can move to
   the Archive underneath you.

   Two defences. This is the backstop -- view state is mirrored into the
   webview's own store, which DOES survive an html replacement, and restored
   on load. The other is in the extension, which holds repaints back
   entirely while a composer has text in it, so the common case never gets
   this far. */
function saveUI(){
  if(!VSC) return;
  const c=document.querySelector(".compose");
  const ta=c&&c.querySelector("textarea");
  const card=c&&c.closest(".claim");
  uiState({
    scroll:window.scrollY||document.documentElement.scrollTop||0,
    filter,tagFilter,onlyUncommented,onlyClaude,onlyMine,
    draft: ta ? {id: card?card.id.replace("claim-",""):"__batch__",
                 text: ta.value, caret: ta.selectionStart} : null,
  });
}

function restoreUI(){
  if(!VSC) return;
  const st=uiState();
  if(!st || (st.draft===undefined && st.filter===undefined)) return;
  filter=st.filter??null; tagFilter=st.tagFilter??null;
  onlyUncommented=!!st.onlyUncommented; onlyClaude=!!st.onlyClaude;
  onlyMine=!!st.onlyMine;
  document.querySelectorAll(".chip[data-kind]").forEach(o=>
    o.setAttribute("aria-pressed",String(o.dataset.kind===filter)));
  [["unc",onlyUncommented],["mine",onlyMine],["tcl",onlyClaude]].forEach(([id,on])=>{
    const el=document.getElementById(id);
    if(el) el.setAttribute("aria-pressed",String(on));
  });
  render();
  /* Put the draft back only if its claim still exists -- Claude may have
     removed it, and restoring onto the wrong card would misfile the
     comment silently. */
  if(st.draft){
    const d=st.draft;
    if(d.id==="__batch__") openBatch();
    else if(document.getElementById("claim-"+d.id)) openComposer(d.id);
    const ta=document.querySelector(".compose textarea");
    if(ta){
      ta.value=d.text||"";
      const at=Math.min(d.caret??ta.value.length, ta.value.length);
      ta.selectionStart=ta.selectionEnd=at; ta.focus();
      setBusy(!!ta.value);
    }
  }
  if(st.scroll) window.scrollTo(0,st.scroll);
}

/* Which words the recogniser was least sure of. Not a score and not a
   coach -- just the words where what you said and what English expects
   diverged most, on speech you were producing anyway. Cheap, honest, and it
   disappears the moment you type. */
function showUnclear(box,list){
  if(!box) return;
  let el=box.querySelector(".unclear");
  if(!list || !list.length){ if(el) el.remove(); return; }
  if(!el){ el=document.createElement("div"); el.className="unclear"; box.appendChild(el); }
  el.textContent="Least clear: "+list
    .map(w=>`${w.word} ${Math.round(w.p*100)}%`).join(" \u00b7 ");
  el.title="How confident the recogniser was. Low usually means the audio was "
         +"poor, the word is unusual, or the sound did not land as English expects.";
}

/* Ask the extension to hold repaints while there is unsaved text. */
function setBusy(on){
  if(!VSC) return;
  try{ VSC.postMessage({type:"busy",busy:!!on}); }catch(err){}
}

const MAIN=document.getElementById("cardlist");
const ARC=document.getElementById("arcbody");

const ARCHIVED=new Set();

function render(){
  TURNS=computeTurns();
  ARCHIVED.clear();
  let nArc=0;
  const byClaim={};
  all().forEach(c=>{(byClaim[c.claim]=byClaim[c.claim]||[]).push(c);});
  let shown=0;
  CLAIMS.forEach(cl=>{
    const el=document.getElementById("claim-"+cl.id); if(!el) return;
    const cs=byClaim[cl.id]||[];
    /* Archived = the last word on it was Dismiss or Park. A later comment
       un-archives it, which is what makes this reversible rather than a delete. */
    const last=cs.length?cs[cs.length-1]:null;
    const archived=!!last&&(last.status==="dismissed"||last.status==="parked");
    const hit=(!filter||cl.kind===filter)&&(!onlyUncommented||!cs.length)
              &&(!onlyClaude||TURNS[cl.id]==="claude")
              &&(!onlyMine||TURNS[cl.id]==="you")
              &&(!tagFilter||(TAGS[cl.id]||[]).indexOf(tagFilter)>=0);
    el.classList.toggle("hide", archived ? false : !hit);
    if(hit && !archived) shown++;
    /* appendChild moves the node, so re-appending every claim in order keeps
       both lists correctly sorted without rebuilding any html. */
    const target=archived?ARC:MAIN;
    if(el.parentElement!==target) target.appendChild(el);
    if(archived){ nArc++; ARCHIVED.add(cl.id); }
    el.classList.toggle("commented",cs.length>0);
    el.classList.toggle("wrongf",cs.some(c=>c.status==="wrong"));
    el.classList.toggle("dim",archived);
    const tb=el.querySelector(".turn");
    if(tb){const L={you:["Your turn","var(--opn)"],claude:["Claude's turn","var(--accent)"],
                    closed:["Closed","var(--faint)"]}[TURNS[cl.id]];
      tb.textContent=L[0]; tb.style.setProperty("--t",L[1]);}
    const t=el.querySelector(".thread");
    t.innerHTML=cs.map(c=>{
      const st=STATUSES[c.status]||STATUSES.note;
      return `<div class="cmt"><div class="cmeta"><strong>${esc(c.author)}</strong>
        <span class="pill" style="--p:${st[1]}">${esc(st[0])}</span>
        <span>${esc(c.at.replace("T"," ").slice(0,16))}</span>
        ${c.pending?'<span class="pend">unsaved</span>':""}</div>
        <div class="cbody${c.text.length>420?" clip":""}">${esc(c.text)}</div>
        ${c.text.length>420?`<button class="more">Show all ${c.text.length.toLocaleString()} characters</button>`:""}
        ${(c.images||[]).map(im=>`<img class="shot" src="${im.src}" alt="${esc(im.name)}" title="${esc(im.name)} -- click to open full size">`).join("")}
        </div>`;}).join("");
    /* The page-bottom Send bar is easy to miss from a card halfway down, so
       the claim that needs sending carries its own button. */
    if(TURNS[cl.id]==="claude"){
      t.innerHTML+=`<div class="cact"><span>Waiting to reach Claude</span>
        <button class="btn send" data-act="send" data-claim="${cl.id}">Send</button>
        <button class="btn" data-act="copy" data-claim="${cl.id}">Copy</button></div>`;
    }
    t.style.display=cs.length?"":"none";
  });
  /* Filters combine with AND, so two reasonable-looking chips can intersect
     to nothing -- "Risk 3" and "Waiting on you 4" with no risk on your side
     shows zero cards while both counts say otherwise. The counts are each
     chip's own total, which is what makes the empty result look like a bug.
     So name the combination and offer the way out. */
  const emptyEl=document.getElementById("empty");
  emptyEl.style.display=shown?"none":"";
  if(!shown){
    const on=[];
    if(filter) on.push(KINDLABEL[filter]||filter);
    if(onlyMine) on.push("Waiting on you");
    if(onlyClaude) on.push("Back with Claude");
    if(onlyUncommented) on.push("No comment yet");
    if(tagFilter) on.push("#"+tagFilter);
    document.getElementById("emptytxt").textContent = on.length>1
      ? "No claim is all of: "+on.join(" + ")+". Filters combine."
      : on.length===1
        ? "No claim matches "+on[0]+"."
        : "Nothing to show.";
  }
  const arc=document.getElementById("archive");
  arc.hidden=!nArc; document.getElementById("arcn").textContent=nArc;
  const [msg,live]=statusLine(); setStatus(msg,live);
  /* Claude does not watch the filesystem: he sees comments on your next chat
     message. This bar makes that explicit instead of leaving you wondering. */
  const owed=CLAIMS.filter(c=>TURNS[c.id]==="claude").map(c=>c.id);
  const nyou=CLAIMS.filter(c=>TURNS[c.id]==="you").length;
  const mb=document.querySelector("#mine b"); if(mb) mb.textContent=nyou;
  /* Kind counts are rendered server-side and went stale the moment a card was
     archived. Recount the live list on every pass. */
  document.querySelectorAll(".chip[data-kind]").forEach(ch=>{
    const n=CLAIMS.filter(c=>c.kind===ch.dataset.kind&&!ARCHIVED.has(c.id)).length;
    const b=ch.querySelector("b"); if(b) b.textContent=n;
    ch.style.display=n?"":"none";});
  const cb=document.querySelector("#tcl b"); if(cb) cb.textContent=owed.length;
  const sb=document.getElementById("sendbar");
  if(sb){ sb.hidden=!owed.length;
    document.getElementById("sendn").textContent=
      owed.length===1?`1 reply on ${owed[0]}`:`${owed.length} replies: ${owed.join(", ")}`; }
  const n=pending.length;
  const cp=document.getElementById("copy");
  if(cp){ cp.style.display=(MODE==="readonly")?"":"none"; cp.disabled=!pending.length; }
}
const esc=s=>String(s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));

const DEFAULT_TEXT={dismissed:"Not a concern here.",parked:"Parked - revisit later.",
                    ok:"Confirmed."};

async function submitOne(id,st,text){
  const cm={claim:id,author:AUTHOR,at:new Date().toISOString().slice(0,19),status:st,text:text};
  if(VSC){VSC.postMessage({type:"comment",comment:cm});DISK.push(cm);
    setStatus("Saved to comments.md",true);return;}
  if(SERVED){
    try{await post(cm);DISK.push(cm);setStatus("Saved to comments.md",true);}
    catch(err){pending.push(cm);savePending();
      setStatus("Server unreachable ("+err.message+") - held in this browser.",false);}
    return;}
  pending.push(cm);savePending();          /* read-only host: Copy hands it over */
}

function jump(id){
  const el=document.getElementById("claim-"+id); if(!el) return;
  if(el.classList.contains("hide")){filter=null;onlyUncommented=false;tagFilter=null;
    onlyMine=false;onlyClaude=false;
    const mb=document.getElementById("mine"); if(mb) mb.setAttribute("aria-pressed","false");
    const cb=document.getElementById("tcl"); if(cb) cb.setAttribute("aria-pressed","false");
    render();}
  el.scrollIntoView({behavior:"smooth",block:"center"});
  el.classList.add("flash"); setTimeout(()=>el.classList.remove("flash"),1500);
}

/* ---- composer ------------------------------------------------------ */
function openComposer(id){
  const el=document.getElementById("claim-"+id);
  let c=el.querySelector(".compose");
  if(c){c.querySelector("textarea").focus();return;}
  c=document.createElement("div"); c.className="compose";
  c.innerHTML=`<div class="tawrap"><textarea placeholder="What's wrong with this, or what does it need?"></textarea></div>
    <div class="crow2">
      <button class="btn primary" data-s="note">Add note</button>
      <button class="btn" data-s="wrong">Mark wrong</button>
      <button class="btn" data-s="ok">Confirm</button>
      <button class="btn" data-s="parked">Park</button>
      <button class="btn" data-s="dismissed">Dismiss</button>
      <button class="btn" data-s="cancel">Cancel</button>
      <span class="hint">&#8984;/Ctrl + Enter to add a note</span></div>
    <div class="interim" hidden></div>
    `;
  el.appendChild(c);
  const ta=c.querySelector("textarea"); ta.focus();
  attachDictation(c,ta); attachPaste(c,ta,id);
  // Unsaved text is the thing a repaint destroys, so it is what holds
  // repaints off -- and it is mirrored every keystroke as a backstop.
  ta.addEventListener("input",()=>{ setBusy(!!ta.value); saveUI();
    const u=c.querySelector(".unclear"); if(u) u.remove(); });
  const submit=async st=>{
    const text=ta.value.trim();
    if(!text && st!=="ok" && st!=="dismissed" && st!=="parked"){ta.focus();return;}
    stopDictation(c);
    c.remove(); setBusy(false); saveUI();
    await submitOne(id,st,text||DEFAULT_TEXT[st]||"Confirmed.");
    render();
  };
  // Skip the mic ENTIRELY rather than guarding inside the handler: assigning
  // b.onclick here would clobber the one attachDictation just set, and the
  // button would silently do nothing.
  c.querySelectorAll("button").forEach(b=>{
    if(b.dataset.mic) return;
    b.onclick=()=>{
    const s=b.dataset.s;
    if(s==="cancel"){stopDictation(c);c.remove();setBusy(false);saveUI();return;} submit(s);};});
  ta.onkeydown=ev=>{if((ev.metaKey||ev.ctrlKey)&&ev.key==="Enter")submit("note");
                    if(ev.key==="Escape")c.remove();};
}

/* ---- dictation ------------------------------------------------------
   Typing a comment is the friction this whole panel exists to remove, so the
   composer can be spoken into instead.

   The page owns the INTERACTION only; it never touches a microphone or a
   network. It asks the extension to start a channel and renders what comes
   back. That split is deliberate: a webview cannot capture audio here, and
   keeping the transport behind one message boundary means the backend can be
   swapped -- today a fake, later a real transcriber -- without the page
   changing at all.

   Three visible states, because a mic that does not visibly hear you is
   indistinguishable from a broken one:
     idle        grey dot, "Dictate"
     connecting  amber blinking dot -- asked, nothing heard yet
     listening   red pulsing dot, red textarea border

   Interim text renders BELOW the box in grey italic rather than in it. The
   service revises interim results, and watching your own sentence rewrite
   itself under the cursor is unpleasant; only committed text lands in the
   textarea. */
const MIC_SVG='<svg class="micico" viewBox="0 0 24 24" width="15" height="15" '
 +'aria-hidden="true" focusable="false">'
 +'<rect x="9" y="2" width="6" height="11" rx="3" fill="currentColor"/>'
 +'<path d="M5 11a7 7 0 0 0 14 0" fill="none" stroke="currentColor" '
 +'stroke-width="2" stroke-linecap="round"/>'
 +'<path d="M12 18v3" fill="none" stroke="currentColor" stroke-width="2" '
 +'stroke-linecap="round"/></svg>';
const KINDLABEL=__KINDLABEL__;
const DICT={ch:null, box:null, ta:null, seq:0, base:"", said:""};

function micBtn(box){ return box.querySelector("button.mic"); }

function micState(box,state,err){
  const b=micBtn(box); if(!b) return;
  b.dataset.state=state;
  const label = state==="listening" ? "Stop dictating"
              : state==="connecting" ? "Starting dictation" : "Dictate (Alt+D)";
  b.title=label; b.setAttribute("aria-label",label);
  b.setAttribute("aria-pressed",String(state==="listening"));
  if(DICT.ta) DICT.ta.classList.toggle("dictating",state==="listening");
  const iv=box.querySelector(".interim");
  if(iv && state==="idle"){ iv.hidden=true; iv.textContent=""; }
  let e=box.querySelector(".micerr");
  if(err){
    if(!e){e=document.createElement("div");e.className="micerr";box.appendChild(e);}
    e.textContent="";
    e.appendChild(document.createTextNode(err+" "));
    /* Most dictation failures are "this backend is not set up here", and the
       fix is to pick another one. Offering it beside the error beats making
       Angel remember a command exists. */
    const b=document.createElement("button");
    b.className="btn"; b.type="button"; b.textContent="Change backend";
    b.onclick=()=>{ if(VSC) VSC.postMessage({type:"dictate:pick"}); };
    e.appendChild(b);
  }
  else if(e) e.remove();
}

/* Give a textarea a microphone. The button is BUILT here rather than written
   into each composer's template: it was copy-pasted into two of them, and the
   third text box someone adds would silently have no voice. One call is now
   the whole contract -- wrap the textarea in .tawrap and call this. */
function attachDictation(box,ta){
  if(!ta) return;
  let wrap=ta.parentElement;
  if(!wrap || !wrap.classList.contains("tawrap")) return;
  let b=wrap.querySelector("button.mic");
  if(!b){
    b=document.createElement("button");
    b.className="mic"; b.type="button";
    b.dataset.mic="1"; b.dataset.state="idle";
    b.title="Dictate (Alt+D)"; b.setAttribute("aria-label","Dictate");
    b.innerHTML=MIC_SVG;
    wrap.appendChild(b);
  }
  if(!VSC){            // file:// or a preview tab: no extension to ask
    b.disabled=true;
    b.title="Dictation needs the VS Code panel";
    b.setAttribute("aria-label",b.title);
    return;
  }
  b.onclick=()=>{ (DICT.box===box && DICT.ch) ? stopDictation(box) : startDictation(box,ta); };
  ta.addEventListener("keydown",ev=>{
    if(ev.altKey && (ev.key==="d"||ev.key==="D")){ev.preventDefault();b.onclick();}
  });
}

/* ---- pasting an image ------------------------------------------------
   A screenshot is the most useful thing to put in a review comment and the
   worst thing to describe in prose. Paste goes to the extension, which is
   the only side that can write a file; the page gets back a relative path
   and drops a markdown reference at the caret. The renderer inlines it on
   the next render.

   Read-only contexts (file://, a preview tab) have no extension to ask, so
   paste falls through to the browser's default and the image is dropped --
   the same limit that already applies to commenting there. */
const PASTE_MAX = 8 * 1024 * 1024;
let pasteSeq = 0;
const pasteWaiting = {};

function attachPaste(box,ta,claimId){
  if(!ta || !VSC) return;
  ta.addEventListener("paste",ev=>{
    const items=[...((ev.clipboardData||{}).items||[])];
    const img=items.find(i=>i.kind==="file" && /^image\//.test(i.type));
    if(!img) return;                       // ordinary text paste: leave it
    const file=img.getAsFile(); if(!file) return;
    ev.preventDefault();
    if(file.size>PASTE_MAX){
      micState(box,"idle","That image is "+(file.size/1048576).toFixed(1)
               +"MB; the limit is "+(PASTE_MAX/1048576)+"MB.");
      return;
    }
    const r=new FileReader();
    r.onload=()=>{
      const id="p"+(++pasteSeq);
      pasteWaiting[id]={ta,box};
      ta.classList.add("pasting");
      VSC.postMessage({type:"image:save",id,dataUrl:String(r.result),
                       mime:file.type,claim:claimId||""});
    };
    r.onerror=()=>micState(box,"idle","Could not read that image.");
    r.readAsDataURL(file);
  });
}

/* Drop the reference where the caret was, so a comment can mix prose and
   screenshots rather than collecting images at the end. */
function insertAtCaret(ta,text){
  const a=ta.selectionStart??ta.value.length, b=ta.selectionEnd??a;
  ta.value=ta.value.slice(0,a)+text+ta.value.slice(b);
  ta.selectionStart=ta.selectionEnd=a+text.length;
  ta.focus();
}

window.addEventListener("message",ev=>{
  const m=ev.data||{};
  if(m.type!=="image:saved" && m.type!=="image:failed") return;
  const w=pasteWaiting[m.id]; if(!w) return;
  delete pasteWaiting[m.id];
  w.ta.classList.remove("pasting");
  if(m.type==="image:failed"){ micState(w.box,"idle",m.error||"Could not save that image."); return; }
  const sep = w.ta.value && !/\s$/.test(w.ta.value) ? "\n" : "";
  insertAtCaret(w.ta, sep+"!["+(m.name||"screenshot")+"]("+m.path+")\n");
});

function startDictation(box,ta){
  if(DICT.ch) stopDictation(DICT.box);       // one mic, one composer
  DICT.ch="d"+(++DICT.seq); DICT.box=box; DICT.ta=ta;
  DICT.base=ta.value; DICT.said="";      // anything already typed is kept
  micState(box,"connecting");
  VSC.postMessage({type:"dictate:start",channel:DICT.ch});
}

function stopDictation(box){
  if(!DICT.ch || (box && DICT.box!==box)) return;
  VSC.postMessage({type:"dictate:stop",channel:DICT.ch});
  micState(DICT.box,"idle");
  DICT.ch=null; DICT.box=null; DICT.ta=null;
}

/* Commit dictated text into the textarea.

   Two backend shapes, and getting them confused is destructive. An
   INCREMENTAL backend sends each finished phrase once, so phrases accumulate.
   A CUMULATIVE one restates the entire transcript in every frame, so
   appending it would repeat everything that came before, growing
   quadratically. The real speech socket is cumulative and sends no
   per-phrase commit at all -- the commit point is when you press stop.

   DICT.base is whatever was already typed in the box before dictation
   started; it must survive either shape. */
function commitSpeech(text,cumulative){
  const ta=DICT.ta; if(!ta||!text) return;
  if(cumulative) DICT.said=text;
  else DICT.said = DICT.said ? DICT.said+" "+text : text;
  const base=DICT.base||"";
  ta.value = base && !/\s$/.test(base) ? base+" "+DICT.said : base+DICT.said;
  ta.selectionStart=ta.selectionEnd=ta.value.length;
}

window.addEventListener("message",ev=>{
  const m=ev.data||{};
  if(!m.type || m.type.indexOf("dictate:")!==0) return;
  if(m.channel && m.channel!==DICT.ch) return;      // a stale channel
  if(m.type==="dictate:state"){ micState(DICT.box,m.state,m.error); return; }
  if(m.type==="dictate:error"){
    micState(DICT.box,"idle",m.error||"Dictation failed.");
    DICT.ch=null; DICT.box=null; DICT.ta=null; return;
  }
  if(m.type==="dictate:text"){
    if(DICT.box) micState(DICT.box,"listening");
    const iv=DICT.box && DICT.box.querySelector(".interim");
    if(m.done){
      commitSpeech(m.text,m.cumulative);
      if(iv){iv.hidden=true;iv.textContent="";}
      showUnclear(DICT.box, m.unclear);
    }
    else if(iv){ iv.hidden=false; iv.textContent=m.text; }
  }
});

/* One action for every claim still on your side -- so finishing a turn does
   not mean typing the same thing into five composers. */
function openBatch(){
  const box=document.getElementById("batchbox");
  if(!box || box.firstChild){box.innerHTML="";return;}
  const ids=CLAIMS.filter(c=>TURNS[c.id]==="you").map(c=>c.id);
  if(!ids.length){return;}
  const d=document.createElement("div"); d.className="compose batch";
  d.innerHTML=`<div class="tawrap"><textarea placeholder="One reply for all ${ids.length}: ${ids.join(", ")}"></textarea></div>
    <div class="crow2">
      <button class="btn primary" data-s="note">Note on all ${ids.length}</button>
      <button class="btn" data-s="parked">Park all</button>
      <button class="btn" data-s="dismissed">Dismiss all</button>
      <button class="btn" data-s="cancel">Cancel</button>
      <span class="hint">Ends your turn on every one of them at once.</span></div>
    <div class="interim" hidden></div>`;
  box.appendChild(d);
  const ta=d.querySelector("textarea"); ta.focus();
  attachDictation(d,ta); attachPaste(d,ta,null);   // batch: shared bucket
  ta.addEventListener("input",()=>{ setBusy(!!ta.value); saveUI();
    const u=d.querySelector(".unclear"); if(u) u.remove(); });
  d.querySelectorAll("button").forEach(b=>{
    if(b.dataset.mic) return;            // see openComposer: never clobber it
    b.onclick=async()=>{
    const st=b.dataset.s;
    if(st==="cancel"){stopDictation(d);box.innerHTML="";setBusy(false);saveUI();return;}
    const text=ta.value.trim();
    if(!text && st==="note"){ta.focus();return;}
    for(const id of ids){
      await submitOne(id,st,text||DEFAULT_TEXT[st]||"Noted.");
    }
    box.innerHTML=""; setBusy(false); saveUI(); render();
  };});
}

/* ---- wiring -------------------------------------------------------- */
document.addEventListener("click",ev=>{
  const shot=ev.target.closest(".shot");
  if(shot){ shot.classList.toggle("full"); return; }
  const xb0=ev.target.closest("[data-dismiss]");
  if(xb0){ submitOne(xb0.dataset.dismiss,"dismissed",DEFAULT_TEXT.dismissed).then(render); return; }
  const a=ev.target.closest(".addbtn[data-id]"); if(a){openComposer(a.dataset.id);return;}
  /* A webview cannot follow a file:// link; ask the extension to open it. */
  const o=ev.target.closest("[data-open]");
  if(o && VSC){ev.preventDefault(); VSC.postMessage({type:"open",path:o.dataset.open});return;}
  const ac=ev.target.closest("[data-act]");
  if(ac){
    const ids=[ac.dataset.claim];
    const text=ac.dataset.act==="send"?pointerText(ids):fullText(ids);
    if(VSC) VSC.postMessage({type:ac.dataset.act,text:text});
    else if(navigator.clipboard) navigator.clipboard.writeText(text);
    ac.textContent=ac.dataset.act==="send"?"Handed over":"Copied";
    return;
  }
  const tg=ev.target.closest(".tag[data-tag]");
  if(tg){ tagFilter=(tagFilter===tg.dataset.tag)?null:tg.dataset.tag;
    onlyMine=false; document.getElementById("mine").setAttribute("aria-pressed","false");
    document.querySelectorAll(".tag[data-tag]").forEach(x=>
      x.classList.toggle("on",x.dataset.tag===tagFilter));
    render(); return; }
  const ts=ev.target.closest(".tag[data-turn]");
  if(ts){ const tv=document.getElementById("turnsview");
    tv.hidden=false; document.getElementById("claimsview").hidden=true;
    document.getElementById("vturns").setAttribute("aria-pressed","true");
    const el=document.getElementById("turn-"+ts.dataset.turn);
    if(el){el.scrollIntoView({behavior:"smooth",block:"start"});}
    return; }
  const mo=ev.target.closest(".more");
  if(mo){const b=mo.previousElementSibling;b.classList.toggle("clip");
    mo.textContent=b.classList.contains("clip")
      ?`Show all ${b.textContent.length.toLocaleString()} characters`:"Collapse";return;}
  const j=ev.target.closest("[data-goto]");
  if(j){ if(!document.getElementById("turnsview").hidden){
           document.getElementById("turnsview").hidden=true;
           document.getElementById("claimsview").hidden=false;
           document.getElementById("vturns").setAttribute("aria-pressed","false");}
         jump(j.dataset.goto);return;}
  const c=ev.target.closest(".ctab");
  if(c && !c.classList.contains("on")){
    if(VSC) VSC.postMessage({type:"switch",dir:c.dataset.conv});
    else location.href="../"+c.dataset.slug+"/index.html";
  }});
document.querySelectorAll(".chip[data-kind]").forEach(ch=>{
  ch.setAttribute("aria-pressed",String(ch.dataset.kind===filter));});
document.querySelectorAll(".chip[data-kind]").forEach(ch=>ch.onclick=()=>{
  const k=ch.dataset.kind; filter=(filter===k)?null:k;
  if(filter){onlyMine=false;document.getElementById("mine").setAttribute("aria-pressed","false");}
  document.querySelectorAll(".chip[data-kind]").forEach(o=>
    o.setAttribute("aria-pressed",String(o.dataset.kind===filter)));
  render(); saveUI();});
/* Repaints are held back while a composer has text (the extension does the
   holding), so the panel can legitimately be behind. This says so, and is
   the way back regardless -- a manual re-read that never loses a draft,
   because saveUI has already mirrored it. */
/* Land on a claim wherever it is. A filter may be hiding it and the Archive
   may be holding it, so clear what would hide it rather than scrolling to
   something invisible and looking broken. */
function gotoClaim(id){
  if(!id) return false;
  id=String(id).trim().toUpperCase();
  if(!/^C\d+$/.test(id)) id="C"+id.replace(/^C/,"");
  const el=document.getElementById("claim-"+id);
  if(!el) return false;
  if(el.classList.contains("hide")||ARCHIVED.has(id)){
    filter=null; tagFilter=null; onlyUncommented=false; onlyClaude=false; onlyMine=false;
    document.querySelectorAll(".chip[data-kind]").forEach(o=>o.setAttribute("aria-pressed","false"));
    ["unc","mine","tcl"].forEach(k=>{const b=document.getElementById(k);
      if(b) b.setAttribute("aria-pressed","false");});
    const arc=document.getElementById("archive");
    if(arc && ARCHIVED.has(id)) arc.open=true;
    render();
  }
  el.scrollIntoView({behavior:"smooth",block:"center"});
  el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
  saveUI();
  return true;
}

document.addEventListener("click",ev=>{
  const ref=ev.target.closest(".cref");
  if(ref){ ev.preventDefault(); gotoClaim(ref.dataset.goto); }
});

(function(){
  const box=document.getElementById("goto");
  if(!box) return;
  const go=()=>{ if(gotoClaim(box.value)) box.value=""; };
  box.addEventListener("change",go);
  box.addEventListener("keydown",ev=>{ if(ev.key==="Enter"){ev.preventDefault();go();} });
})();

document.getElementById("clearf").onclick=function(){
  filter=null; tagFilter=null; onlyUncommented=false; onlyClaude=false; onlyMine=false;
  document.querySelectorAll(".chip[data-kind]").forEach(o=>o.setAttribute("aria-pressed","false"));
  ["unc","mine","tcl"].forEach(id=>{const el=document.getElementById(id);
    if(el) el.setAttribute("aria-pressed","false");});
  render(); saveUI();
};
document.getElementById("refresh").onclick=function(){
  saveUI();
  if(VSC) VSC.postMessage({type:"reload"});
  this.classList.remove("stale");
  document.getElementById("rtxt").textContent="Refresh";
};
window.addEventListener("message",ev=>{
  const m=ev.data||{};
  if(m.type!=="stale") return;
  const b=document.getElementById("refresh"); if(!b) return;
  b.classList.toggle("stale",!!m.stale);
  document.getElementById("rtxt").textContent=m.stale?"Updated - refresh":"Refresh";
});
document.getElementById("unc").onclick=function(){
  onlyUncommented=!onlyUncommented; this.setAttribute("aria-pressed",String(onlyUncommented)); render();};
document.getElementById("mine").onclick=function(){
  onlyMine=!onlyMine; if(onlyMine){onlyClaude=false;
    document.getElementById("tcl").setAttribute("aria-pressed","false");}
  this.setAttribute("aria-pressed",String(onlyMine)); render();};
document.getElementById("tcl").onclick=function(){
  onlyClaude=!onlyClaude;
  if(onlyClaude){filter=null; onlyMine=false;
    document.getElementById("mine").setAttribute("aria-pressed","false");
    document.querySelectorAll(".chip[data-kind]").forEach(o=>o.setAttribute("aria-pressed","false"));}
  this.setAttribute("aria-pressed",String(onlyClaude)); render();};

/* Claims are the distillation; the turns are what produced them. Same page,
   two readings of the same conversation. */
document.getElementById("vturns").onclick=function(){
  const on=document.getElementById("turnsview").hidden;
  document.getElementById("turnsview").hidden=!on;
  document.getElementById("claimsview").hidden=on;
  this.setAttribute("aria-pressed",String(on));};
/* Two buttons on purpose: Copy is the one that always works, Send is the one
   that needs the extension patch. Guessing which you wanted was the mistake. */
function owedIds(){ return CLAIMS.filter(c=>TURNS[c.id]==="claude").map(c=>c.id); }

/* Send only needs a pointer -- Claude reads comments.md off disk. Copy has to
   carry the whole thing, because it is for pasting somewhere with no access to
   this repo: another tab, a ticket, a message. */
function pointerText(ids){
  ids=ids||owedIds();
  return `Read my ledger comments on ${SLUG}: ${ids.join(", ")}`;
}
function fullText(ids){
  ids=ids||owedIds();
  const byClaim={};
  all().forEach(c=>{(byClaim[c.claim]=byClaim[c.claim]||[]).push(c);});
  const parts=[`Ledger comments on ${SLUG}:`,""];
  ids.forEach(id=>{
    const cl=CLAIMS.find(c=>c.id===id)||{};
    const el=document.getElementById("claim-"+id);
    const claimText=el?el.querySelector(".ctext > div").textContent.trim():"";
    parts.push(`## ${id} (${cl.kind||""})`);
    if(claimText) parts.push(`> ${claimText}`);
    (byClaim[id]||[]).forEach(c=>{
      parts.push(`${c.author} [${(STATUSES[c.status]||["Note"])[0]}]: ${c.text}`);});
    parts.push("");
  });
  return parts.join("\n").trim();
}
const cp2=document.getElementById("copy2");
if(cp2) cp2.onclick=function(){
  const text=fullText();
  if(VSC) VSC.postMessage({type:"copy",text:text});
  else if(navigator.clipboard) navigator.clipboard.writeText(text);
  this.textContent="Copied in full"; setTimeout(()=>this.textContent="Copy",2200);};
const sd=document.getElementById("send");
if(sd) sd.onclick=function(){
  const text=pointerText();
  if(VSC) VSC.postMessage({type:"send",text:text});
  else if(navigator.clipboard) navigator.clipboard.writeText(text);
  this.textContent="Handed over"; setTimeout(()=>this.textContent="Send to Claude",2400);};
const bb=document.getElementById("batch"); if(bb) bb.onclick=openBatch;
document.getElementById("copy").onclick=async function(){
  const md=pending.map(c=>
    `### ${c.claim} ${c.author} ${c.at} ${c.status}\n${c.text}\n`).join("\n");
  try{await navigator.clipboard.writeText(md);}
  catch(e){const t=document.createElement("textarea");t.value=md;document.body.appendChild(t);
    t.select();document.execCommand("copy");t.remove();}
  this.textContent="Copied - paste into chat"; setTimeout(()=>this.textContent="Copy new comments",2200);};

render();
/* Restore whatever the last repaint destroyed. After render(), so the cards
   exist to scroll to and to reopen a composer on. */
restoreUI();
/* Scroll is cheap to lose and annoying to lose; mirror it lazily. */
let scrollSave=null;
window.addEventListener("scroll",()=>{
  clearTimeout(scrollSave); scrollSave=setTimeout(saveUI,250);
});
"""


# ------------------------------------------------------------------ assemble
SESSIONS = SESSION_DIR          # one definition; both derive from the workspace


def source_line(meta):
    """Point at the transcript in the volume rather than copying it.

    The .jsonl is live -- Claude appends to it while the session runs -- and it
    is already mounted here. Copying it into the repo would duplicate megabytes
    and go stale the moment the conversation continued.
    """
    sid = meta.get("session")
    if not sid:
        return ""
    f = SESSIONS / f"{sid}.jsonl"
    if not f.exists():
        return (f'<p class="src">Transcript <code>{e(sid[:8])}</code> is not in this '
                f'container\'s volume.</p>')
    mb = f.stat().st_size / 1048576
    nm = session_names(sid)
    # A bare uuid says nothing about which Claude Code tab this is, and two
    # ledgers on one long conversation look unrelated until it is named.
    name = (f'<b class="convname">{e(nm["label"])}</b> &middot; '
            if nm.get("label") else "")
    seen = nm.get("last") or nm.get("mtime")
    when = f' &middot; last active {e(ago(seen))}' if seen else ""
    return (f'<p class="src">Conversation: {name}'
            f'<a href="{e(f)}" data-open="{e(f)}">'
            f'<code>{e(sid[:8])}.jsonl</code></a> &middot; {mb:.1f} MB{when}</p>')


TURN = {"you": ("Your turn", "var(--opn)"),
        "claude": ("Claude's turn", "var(--accent)"),
        "closed": ("Closed", "var(--faint)")}


def turns(claims, comments, author):
    """Whose move it is on each claim, from the last comment on it.

    A ledger is a conversation, so a claim is never just open or shut -- it is
    waiting on one of us. Without this, a claim Angel answered looks identical
    to one nobody has touched, and his reply sits unanswered.
    """
    last = {}
    for c in comments:
        last[c["claim"]] = c          # comments.md is append-only, so last wins
    out = {}
    for cl in claims:
        c = last.get(cl["id"])
        if c is None:
            out[cl["id"]] = "you" if cl["kind"] == "open" else "closed"
        elif c["status"] in ("dismissed", "ok", "parked"):
            out[cl["id"]] = "closed"
        elif c["author"].lower() == "claude":
            # Claude replied: back to Angel only if the question is still live.
            out[cl["id"]] = "you" if cl["kind"] == "open" else "closed"
        else:
            out[cl["id"]] = "claude"   # Angel spoke last and wants something
    return out


def focus_ids(meta, claims, comments):
    """Which claims Claude is asking Angel to act on.

    Explicit `focus: C17, C23` in the frontmatter wins. With none set, every
    `open` claim that has no comment yet is implicitly waiting on him -- an
    open question nobody has answered IS the ask.
    """
    raw = meta.get("focus", "").replace(",", " ").split()
    ids = {c["id"] for c in claims}
    explicit = [i for i in raw if i in ids]
    if explicit:
        return explicit
    answered = {c["claim"] for c in comments}
    return [c["id"] for c in claims if c["kind"] == "open" and c["id"] not in answered]


def focus_banner(ids, meta, n_you=0, n_cl=0):
    if not (ids or n_cl):
        return ""
    note = meta.get("focus_note", "")
    chips = "".join(f'<button class="fjump" data-goto="{e(i)}">{e(i)}</button>' for i in ids)
    left = f'<span class="fdot"></span><strong>{len(ids)} waiting on you</strong>'
    if n_cl:
        left += f'<span class="fback">{n_cl} back with Claude</span>'
    return (f'<div class="focusbar"><div class="wrap focusin">{left}'
            f'{f"<span class=fnote>{md(note)}</span>" if note else ""}'
            f'<span class="spacer"></span>{chips}'
            f'<button class="btn" id="batch">Answer all</button>'
            f'</div><div class="wrap" id="batchbox"></div></div>')


def dupe_banner(meta, convdir):
    """Say so, in the page, when another ledger claims this conversation.

    Silent shadowing is the worst version of this: claims keep being written
    to one ledger while the person reviews the other, and both look healthy.
    """
    sid = meta.get("session")
    if not sid:
        return ""
    others = [d for d in duplicate_sessions().get(sid, [])
              if not convdir or str(d.resolve()) != str(pathlib.Path(convdir).resolve())]
    if not others:
        return ""
    names = "".join(f'<button class="fjump" data-conv="{e(str(d))}" '
                    f'data-slug="{e(d.name)}">{e(d.name)}</button>' for d in others)
    return ('<div class="focusbar dupe"><div class="wrap focusin">'
            '<span class="fdot"></span><strong>Two ledgers, one conversation</strong>'
            f'<span class="fnote">This conversation (<code>{e(sid[:8])}</code>) is also '
            'claimed by the ledger below. Only one of them will receive new claims. '
            'Unbind or delete the spare.</span>'
            f'<span class="spacer"></span>{names}</div></div>')


def siblings(conv):
    """Every conversation under the same PRD, for the switcher.

    A PRD is not one conversation -- sources, materialization and architecture
    were each their own session -- and a claim made in one is regularly the
    thing another one is about to contradict.
    """
    out = []
    for d in sorted(conv.parent.iterdir()):
        lg = d / "ledger.md"
        if not (d.is_dir() and lg.exists()):
            continue
        try:
            m, cl = parse_ledger(lg)
        except SystemExit:
            continue
        cs = parse_comments(d / "comments.md")
        nm = session_names(m["session"]) if m.get("session") else {}
        out.append({
            "slug": d.name, "title": m.get("title", d.name), "dir": str(d),
            "session": m.get("session", ""), "conv": nm.get("label", ""),
            "last": ago(nm.get("last") or nm.get("mtime")),
            "claims": len(cl),
            "open": sum(1 for c in cl if c["kind"] == "open"),
            "wrong": sum(1 for c in cs if c["status"] == "wrong"),
            "current": d.resolve() == conv.resolve(),
        })
    return out


def linkify(html, ids):
    """Make `C7` inside a claim's own prose a button that jumps to C7.

    Claims reference each other constantly -- "supersedes C15", "same trap as
    C18" -- and following one meant scrolling a list of 38 looking for a
    number. Only ids that actually exist are linked, so a stale reference
    stays plain text and reads as the dead end it is.

    Runs AFTER md(), i.e. on escaped HTML, and skips anything already inside
    a tag so it cannot corrupt an href or a code span.
    """
    if not ids:
        return html

    def sub(m):
        cid = m.group(0)
        if cid not in ids:
            return cid
        return (f'<button class="cref" data-goto="{cid}" '
                f'title="Jump to {cid}">{cid}</button>')

    out, i = [], 0
    for tag in re.finditer(r"<[^>]*>", html):
        out.append(re.sub(r"\bC\d+\b", sub, html[i:tag.start()]))
        out.append(tag.group(0))
        i = tag.end()
    out.append(re.sub(r"\bC\d+\b", sub, html[i:]))
    return "".join(out)


def claim_meta(c, dr=None):
    """Tag chips, the turn link, and the artifact this claim governs.

    A claim read cold is hard to judge: `context:` says what prompted it and
    `tags:` says what area it belongs to, which is what makes 60 claims
    navigable instead of a wall.
    """
    bits = "".join(f'<button class="tag" data-tag="{e(x)}">{e(x)}</button>' for x in c.get("tags", []))
    if c.get("turn"):
        bits += (f'<button class="tag src" data-turn="{e(c["turn"])}" '
                 f'title="Show the reply this came from">from {e(c["turn"])}</button>')
    art = c.get("artifact")
    if art:
        state = (dr or {}).get(c["id"], ("open", ""))[0]
        # The badge reports that the FILE changed, not that this claim's
        # section did -- the check is file-level and an anchor is only a jump
        # link. Worded so nobody reads the tick as "the right part was edited".
        label, title = {
            "ok":      ("file changed &#10003;",
                        "The artifact changed after the claim was resolved. "
                        "File-level: it does not verify which part changed."),
            "drift":   ("drift &#9888;",
                        "Resolved, but the artifact has not changed since. "
                        "Encode it, or reply saying why nothing needed to."),
            "missing": ("artifact missing",
                        "The path does not resolve from the workspace root."),
        }.get(state, ("governs", "The file this claim governs."))
        bits += (f'<button class="tag art {e(state)}" data-open="{e(art.split("#",1)[0])}" '
                 f'title="{title} &#183; {e(art)}">{label} &#183; '
                 f'{e(pathlib.Path(art.split("#",1)[0]).name)}</button>')
    return f'<div class="cmeta2">{bits}</div>' if bits else ""


def conv_nav(convs, prd):
    if len(convs) < 2:
        return ""
    tabs = []
    for c in convs:
        on = " on" if c["current"] else ""
        aria = ' aria-current="page"' if c["current"] else ""
        badges = f'<span class="cnt">{c["claims"]}</span>'
        if c["open"]:
            badges += f'<span class="cnt op">{c["open"]} open</span>'
        if c["wrong"]:
            badges += f'<span class="cnt wr" title="marked wrong">{c["wrong"]}</span>'
        # A pill used to say only what the ledger was called. Which Claude
        # Code tab it belongs to is the thing people cannot otherwise see.
        if c.get("conv"):
            hint = c["conv"] + (f' \u00b7 last active {c["last"]}' if c.get("last") else "")
        else:
            hint = "Not bound to a conversation"
        tabs.append(f'<button class="ctab{on}"{aria} data-conv="{e(c["dir"])}" '
                    f'data-slug="{e(c["slug"])}" title="{e(hint)}">'
                    f'{e(c["title"])}{badges}</button>')
    return ('<nav class="convs"><div class="wrap convsin">'
            f'<span class="convlbl">{e(prd)}</span>{"".join(tabs)}</div></nav>')


def build(meta, claims, comments, slug, disk_md, author, render_id, convs=None,
          turns_list=None, convdir=None):
    focus = focus_ids(meta, claims, comments)
    turn = turns(claims, comments, author)
    # Anything Claude has explicitly focused is Angel's move by definition --
    # unless Angel has archived it. Dismissing a claim has to beat Claude's
    # opinion that it needs attention, or the count says "1 waiting on you"
    # pointing at a card sitting in the Archive.
    last_status = {}
    for c in comments:
        last_status[c["claim"]] = c["status"]
    archived = {k for k, v in last_status.items() if v in ("dismissed", "parked")}
    for i in focus:
        if turn.get(i) != "claude" and i not in archived:
            turn[i] = "you"
    for i in archived:
        turn[i] = "closed"
    # The banner lists every claim on his side, focused or not -- a focus list
    # that is a subset of the count is what made the numbers disagree.
    mine = [c["id"] for c in claims if turn[c["id"]] == "you"]
    n_you = len(mine)
    n_cl = sum(1 for v in turn.values() if v == "claude")
    counts = {}
    for c in claims:
        counts[c["kind"]] = counts.get(c["kind"], 0) + 1
    chips = "".join(
        f'<button class="chip" data-kind="{k}" aria-pressed="false" style="--k:{col}" '
        f'title="{e(desc)}"><i></i>{e(label)}<b>{counts[k]}</b></button>'
        for k, (label, col, desc) in KINDS.items() if counts.get(k))

    dr = drift(claims, comments)
    claim_ids = {c["id"] for c in claims}
    idopts = "".join(
        f'<option value="{c["id"]}">{e(c["kind"])} - {e(c["text"][:60])}</option>'
        for c in claims)
    body = "".join(f'''<article class="claim{' focus' if c["id"] in focus else ''}" id="claim-{c["id"]}" data-kind="{c["kind"]}">
  <div class="crow">
    <div class="cid mono">{e(c["id"])}</div>
    <div class="ctext">
      <span class="kind" style="--k:{KINDS[c["kind"]][1]}">{e(KINDS[c["kind"]][0])}</span>
      <span class="turn" style="--t:{TURN[turn[c["id"]]][1]}">{e(TURN[turn[c["id"]]][0])}</span>
      <div>{linkify(md(c["text"]), claim_ids)}</div>
      {f'<p class="ctx">{linkify(md(c["context"]), claim_ids)}</p>' if c.get("context") else ""}
      {f'<details class="detail"><summary>why</summary><p>{linkify(md(c["detail"]), claim_ids)}</p></details>'
       if c["detail"] else ""}
      {claim_meta(c, dr)}
    </div>
    <div class="acts">
      <button class="addbtn" data-id="{c["id"]}" title="Comment on {e(c["id"])}"
              aria-label="Comment on {e(c["id"])}">+</button>
      <button class="addbtn xbtn" data-dismiss="{c["id"]}" title="Dismiss {e(c["id"])} - moves to Archive"
              aria-label="Dismiss {e(c["id"])}">&#10005;</button>
    </div>
  </div>
  <div class="thread" style="display:none"></div>
</article>''' for c in claims)

    title = meta.get("title", slug)
    js = (JS.replace("__KINDLABEL__", json.dumps({k: v[0] for k, v in KINDS.items()}))
            .replace("__CLAIMS__", json.dumps([{"id": c["id"], "kind": c["kind"]} for c in claims]))
            .replace("__COMMENTS__", json.dumps(comments))
            .replace("__DISKMD__", json.dumps(disk_md))
            .replace("__SLUG__", json.dumps(slug))
            .replace("__RENDERID__", json.dumps(render_id))
            .replace("__AUTHOR__", json.dumps(author))
            .replace("__STATUSES__", json.dumps(STATUSES))
            .replace("__FOCUS__", json.dumps(focus))
            .replace("__TURNS__", json.dumps(turn))
            .replace("__TAGS__", json.dumps({c["id"]: c.get("tags", []) for c in claims}))
            .replace("__CONVDIR__", json.dumps(convdir or "")))

    return f'''<!doctype html><html lang="en"><meta charset="utf-8">
<!-- GENERATED by scripts/ledger/ledger.py from ledger.md + comments.md. Do not hand-edit:
     comment in the browser (writes comments.md), or edit ledger.md and re-render. -->
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)} - claim ledger</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=IBM+Plex+Sans:wght@400;500;600;700&display=swap">
<style>{CSS}</style>
{conv_nav(convs or [], meta.get("project") or slug)}
{dupe_banner(meta, convdir)}
{focus_banner(mine, meta, n_you, n_cl)}
<header class="top"><div class="wrap">
  <span class="eyebrow">{e(meta.get("project", ""))}{" &middot; " if meta.get("project") else ""}claim ledger &middot; {len(claims)} claims</span>
  <h1>{e(title)}</h1>
  <p class="lede">{md(meta.get("lede", "Every statement from this conversation that could be wrong, one line each. "
      "Hover a claim and press + to comment. Wrong beats polite -- a bad assumption caught here "
      "costs a sentence; caught in code it costs a rebuild."))}</p>
  {source_line(meta)}
</div></header>

<div class="bar"><div class="wrap barin">
  {chips}
  <button class="chip" id="mine" aria-pressed="true" style="--k:var(--opn)">
    <i></i>Waiting on you<b>{n_you}</b></button>
  <button class="chip" id="unc" aria-pressed="false">No comment yet</button>

  <button class="chip" id="tcl" aria-pressed="false" style="--k:var(--accent)">
    <i></i>Back with Claude<b>{n_cl}</b></button>
  <button class="chip" id="vturns" aria-pressed="false">Conversation<b>{len(turns_list or [])}</b></button>
  <span class="spacer"></span>
  <input class="goto" id="goto" list="claimids" placeholder="Go to C..."
    aria-label="Jump to a claim by id" autocomplete="off" spellcheck="false">
  <datalist id="claimids">{idopts}</datalist>
  <button class="chip refresh" id="refresh" type="button"
    title="Re-read the ledger from disk">
    <svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true"
      fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
      <path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>
    </svg><span id="rtxt">Refresh</span></button>
  <span class="sync"><span class="dot" id="dot"></span><span id="stxt">&#8203;</span></span>
  <button class="btn" id="copy" disabled>Copy new comments</button>
</div></div>

<main class="wrap" id="claimsview"><div id="cardlist">{body}</div>
  <p class="empty" id="empty" style="display:none"><span id="emptytxt"></span>
    <button class="btn" id="clearf" type="button">Clear filters</button></p>
  <details class="archive" id="archive" hidden>
    <summary>Archive <b id="arcn">0</b></summary>
    <p class="arcnote">Dismissed and parked claims. Out of the way, not deleted --
      comment on one and it comes back.</p>
    <div id="arcbody"></div>
  </details>
</main>
<section class="wrap" id="turnsview" hidden>{turns_html(turns_list or [], claims)}</section>

<div class="sendbar" id="sendbar"><div class="wrap sendin">
  <div class="sendtxt"><strong id="sendn">0 replies</strong>
    <span>waiting to go back to Claude. He only reads them when you next write in the chat.</span></div>
  <button class="btn" id="copy2" title="Copy the claims and your replies in full, for pasting anywhere">Copy</button>
  <button class="btn send" id="send">Send to Claude</button>
</div></div>

<footer><div class="wrap">
  Generated by <code>scripts/ledger/ledger.py</code> from <code>ledger.md</code>.
  Claims are Claude's file; <code>comments.md</code> is yours -- neither rewrites the other.
</div></footer>
<script>{js}</script>
</html>'''


# ------------------------------------------------------------------ paths
def repo_root(start):
    p = start.resolve()
    for c in [p, *p.parents]:
        if (c / ".git").exists():
            return c
    return p


def resolve(target):
    """Accept a full path to a conversation dir, or <prd>/<slug>, or <prd>."""
    p = pathlib.Path(target)
    if p.is_dir() and (p / "ledger.md").exists():
        return p
    parts = target.strip("/").split("/")
    if len(parts) > 1:
        return conv_dir(parts[0], parts[1])
    base = (PRDS / parts[0] / MID) if MID else (PRDS / parts[0])
    cands = sorted(d for d in base.glob("*") if (d / "ledger.md").exists()) if base.is_dir() else []
    if not cands:
        sys.exit(f"no conversation ledger under {base}")
    if len(cands) > 1:
        sys.exit("several conversations here -- name one:\n  " +
                 "\n  ".join(c.name for c in cands))
    return cands[0]


def serve(conv, author, port):
    """Localhost server so a comment is on disk before the composer closes.

    Exists because the browser-side alternatives both fail for this user:
    Firefox has no File System Access API at all, and a download lands in
    ~/Downloads, which the container cannot read. A loopback POST has neither
    problem and works inside the VS Code Simple Browser.
    """
    import http.server
    import socketserver

    class H(http.server.BaseHTTPRequestHandler):
        def _send(self, code, body, ctype):
            b = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            if self.path.split("?")[0] not in ("/", "/index.html"):
                return self._send(404, "not found", "text/plain")
            render(conv, author, served=True)          # pick up hand edits
            self._send(200, (conv / "index.html").read_text(), "text/html; charset=utf-8")

        def do_POST(self):
            if self.path.rstrip("/") != "/api/comment":
                return self._send(404, "not found", "text/plain")
            try:
                n = int(self.headers.get("Content-Length", 0))
                c = json.loads(self.rfile.read(n))
                for k in ("claim", "author", "at", "status", "text"):
                    if not isinstance(c.get(k), str) or not c[k]:
                        raise ValueError(f"missing field {k}")
                if c["status"] not in STATUSES:
                    raise ValueError(f"bad status {c['status']}")
                if not re.fullmatch(r"C\d+", c["claim"]):
                    raise ValueError("bad claim id")
                # Append only -- the browser never rewrites this file, so a
                # comment typed here cannot clobber one you wrote by hand.
                p = conv / "comments.md"
                prev = p.read_text() if p.exists() else ""
                sep = "" if not prev.strip() else ("\n" if prev.endswith("\n") else "\n\n")
                with p.open("a") as f:
                    f.write(f"{sep}### {c['claim']} {c['author']} {c['at']} {c['status']}\n"
                            f"{c['text'].strip()}\n")
                print(f"  {c['claim']} {c['status']}: {c['text'].splitlines()[0][:60]}")
                self._send(200, json.dumps({"ok": True}), "application/json")
            except Exception as err:
                self._send(400, json.dumps({"error": str(err)}), "application/json")

        def log_message(self, *a):
            pass

    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("127.0.0.1", port), H) as srv:
        print(f"ledger: {conv.name}\n  http://localhost:{port}\n"
              f"  VS Code: Cmd+Shift+P -> 'Simple Browser: Show' -> that URL\n"
              f"  comments append to {conv / 'comments.md'}\nCtrl+C to stop.")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            print("\nstopped")


def render(conv, author, served=False, check=True):
    lpath, cpath = conv / "ledger.md", conv / "comments.md"
    meta, claims = parse_ledger(lpath)
    comments = inline_images(parse_comments(cpath), conv)
    disk_md = cpath.read_text() if cpath.exists() else ""
    # Render id = the ledger+comments state this page was built from. The page
    # drops any browser buffer stamped with a different one, which is what stops
    # a comment already written to disk from being appended a second time.
    tpath = conv / "turns.md"
    sid = meta.get("session", "")
    jl = SESSION_DIR / f"{sid}.jsonl"
    sig = f"{jl.stat().st_size}" if sid and jl.exists() else ""
    stamp = str(abs(hash((lpath.read_text(), disk_md,
                          tpath.read_text() if tpath.exists() else "", sig))) % (10 ** 12))
    out = conv / "index.html"
    out.write_text(build(meta, claims, comments, conv.name, disk_md, author, stamp,
                         siblings(conv), read_turns(meta, conv), str(conv.resolve())))
    # The page check spawns node and costs ~0.35s. It is a development
    # guard, and the VS Code panel renders on every file change -- paying it
    # there froze the editor rather than catching anything, because nobody
    # reads stderr from a webview repaint.
    if check:
        check_page(out)
    return out, claims, comments


def check_page(out):
    """Run the page's JavaScript in a shim DOM and complain if it is broken.

    Three regressions shipped in a row that were only visible by clicking --
    a deleted variable still referenced, a button shadowed by a CSS-class
    selector, and two functions deleted along with a block that still called
    them. Rendering without checking is what let each of them out.

    Never fatal: a broken harness must not stop a ledger from rendering.
    """
    import shutil
    import subprocess
    node = shutil.which("node")
    harness = pathlib.Path(__file__).with_name("test_page.js")
    if not node or not harness.exists():
        return
    try:
        r = subprocess.run([node, str(harness), str(out)],
                           capture_output=True, text=True, timeout=20)
    except Exception:
        return
    if r.returncode:
        print(f"  PAGE CHECK FAILED for {out.parent.name}:\n"
              + "\n".join("    " + l for l in (r.stdout + r.stderr).strip().splitlines()),
              file=sys.stderr)


def session_meta(sid):
    """Title and start date for a session, read from its transcript."""
    f = SESSION_DIR / f"{sid}.jsonl"
    if not f.exists():
        return None
    title, first_ts, first_prompt = None, None, None
    with f.open() as fh:
        for line in fh:
            if '"ai-title"' in line:
                try:
                    title = json.loads(line).get("aiTitle") or title
                except Exception:
                    pass
            elif first_ts is None and '"timestamp"' in line:
                try:
                    d = json.loads(line)
                    first_ts = (d.get("timestamp") or "")[:10] or None
                    if d.get("type") == "user" and isinstance(d.get("message"), dict):
                        c = d["message"].get("content")
                        if isinstance(c, str):
                            first_prompt = c
                except Exception:
                    pass
    return {"title": title or (first_prompt or sid)[:60],
            "date": first_ts or "0000-00-00"}


def session_names(sid, tail=1 << 20):
    """What a conversation is actually called, for labelling a panel.

    A transcript carries two names: `custom-title`, which is what the person
    typed on the tab, and `ai-title`, which is generated. Both are re-emitted
    throughout the file, so the tail is enough -- reading a 48 MB transcript
    end to end to print one label is not.

    Returns {} when the transcript is not in this container's volume.
    """
    f = SESSION_DIR / f"{sid}.jsonl"
    if not f.exists():
        return {}
    size = f.stat().st_size
    try:
        with f.open("rb") as fh:
            if size > tail:
                fh.seek(size - tail)
                fh.readline()            # drop the partial line at the seam
            blob = fh.read().decode("utf-8", "replace")
    except OSError:
        return {}
    got, last = {}, None
    for line in blob.splitlines():
        for mark, key, out in (('"custom-title"', "customTitle", "custom"),
                               ('"ai-title"', "aiTitle", "ai")):
            if mark in line:
                try:
                    v = json.loads(line).get(key)
                except Exception:
                    continue
                if v:
                    got[out] = str(v)
        if '"timestamp"' in line:
            try:
                ts = json.loads(line).get("timestamp")
            except Exception:
                ts = None
            if ts:
                last = ts
    got["label"] = got.get("custom") or got.get("ai") or sid[:8]
    # The file's mtime is not when the conversation was last spoken in --
    # a render, a cache write or a tool touching it all bump it, and a tab
    # idle since yesterday then reads as "1h ago". The last message's own
    # timestamp is what the person means by "last active".
    got["last"] = _utc(last) if last else None
    got["mtime"] = f.stat().st_mtime
    got["size"] = size
    return got


def ago(ts):
    """'21h ago' -- how stale a conversation is, in one short phrase.

    Takes an epoch float or a datetime, so a transcript timestamp and a
    file mtime can both be handed to it.
    """
    if not ts:
        return ""
    if hasattr(ts, "timestamp"):
        ts = ts.timestamp()
    d = max(0, time.time() - ts)
    for n, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if d >= n:
            return "%d%s ago" % (d // n, unit)
    return "just now"


def known_sessions():
    """session id -> conversation dir, for every ledger already on disk."""
    out = {}
    if not PRDS.exists():
        return out
    for lg in PRDS.glob(GLOB):
        m = re.search(r"^session:\s*(\S+)", lg.read_text(), re.M)
        if m:
            out[m.group(1)] = lg.parent
    return out


def duplicate_sessions():
    """session id -> the ledgers claiming it, where more than one does.

    One conversation, one ledger. `ensure()` upholds that, but it is the only
    caller of known_sessions(), and that dict is keyed by session id -- a
    second ledger on the same conversation silently overwrites the first, so
    whichever the glob yields last wins and the other stops receiving claims
    while still looking current in the panel. Detecting it is the only way
    anyone finds out.
    """
    seen = {}
    if not PRDS.exists():
        return {}
    for lg in sorted(PRDS.glob(GLOB)):
        try:
            m = re.search(r"^session:\s*(\S+)", lg.read_text(), re.M)
        except OSError:
            continue
        if m:
            seen.setdefault(m.group(1), []).append(lg.parent)
    return {k: v for k, v in seen.items() if len(v) > 1}


def current_prd():
    """Default group for a new ledger: the current branch, if it names one.

    "Names one" used to mean `PRDS/<branch>` existed, which is only true in a
    repo that already files ledgers by PRD. Any other repo fell straight to
    `unfiled/`, so every conversation piled into one bucket. Now the branch
    counts if ANY configured group directory knows it -- `.claude/epics/<b>`,
    `.claude/prds/<b>` or `<b>.md` in either -- which is how a repo that
    organises work its own way gets sensibly-filed ledgers for free.
    """
    import subprocess
    try:
        b = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--abbrev-ref", "HEAD"],
                           capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        b = ""
    # A branch may be `feature/x`; the group is one path segment.
    b = re.sub(r"[^A-Za-z0-9._-]+", "-", b.split("/")[-1]).strip("-")
    if b and b != MID:
        if (PRDS / b).is_dir():
            return b
        for g in GROUPS:
            d = ROOT / g
            if (d / b).is_dir() or (d / f"{b}.md").exists():
                return b
    # Never the MID segment: <group>/<mid>/<slug> would render mid/mid/slug.
    # The fallback fires whenever the branch names nothing, e.g. mid-switch.
    return "unfiled"


PLACEHOLDER_MARK = "Replace this with the first real claim"


def unbound_scaffolds():
    """Ledgers that name no session and still hold only the placeholders.

    Someone made these by hand -- `Ledger: new`, or `--new` -- and nothing
    tied them to a conversation. Without this, `--ensure` cannot see them,
    creates a second ledger for the same work, and the person ends up
    reviewing one while Claude writes to the other. That happened.
    """
    out = []
    if not PRDS.exists():
        return out
    for lg in sorted(PRDS.glob(GLOB)):
        try:
            text = lg.read_text()
        except OSError:
            continue
        if re.search(r"^session:\s*\S", text, re.M):
            continue                       # already bound to a conversation
        if PLACEHOLDER_MARK in text:
            out.append(lg)
    return out


def adopt(lg, sid, title=None):
    """Bind an empty hand-made ledger to a session, in place.

    Keeps its id, its path and anything already commented on it -- the point
    is that it IS the ledger the person is looking at, so replacing it would
    be the same mistake as making a second one.
    """
    text = lg.read_text()
    if text.startswith("---\n"):
        head, sep, rest = text[4:].partition("\n---\n")
        lines = [l for l in head.splitlines() if not l.startswith("session:")]
        if title and not any(l.startswith("title:") for l in lines):
            lines.insert(0, f"title: {title}")
        text = "---\n" + "\n".join(lines + [f"session: {sid}"]) + "\n---\n" + rest
    else:
        text = f"---\nsession: {sid}\n---\n\n" + text
    lg.write_text(text)
    return lg.parent


def ensure(sid, prd=None):
    """Give this session a ledger. Adopt an empty hand-made one if there is
    exactly one; only create when there is nothing to adopt. Idempotent."""
    have = known_sessions()
    if sid in have:
        return have[sid], False
    meta = session_meta(sid)
    if not meta:
        return None, False

    spare = unbound_scaffolds()
    if len(spare) == 1:
        return adopt(spare[0], sid, meta["title"]), False
    if len(spare) > 1:
        # Ambiguous: say so rather than guess, and rather than quietly add
        # a third ledger to the pile.
        print("  several unbound ledgers -- bind one by hand with "
              "`session: <id>`, or delete the spares:", file=sys.stderr)
        for lg in spare:
            print(f"    {lg}", file=sys.stderr)

    slug = re.sub(r"[^a-z0-9]+", "-", meta["title"].lower()).strip("-")[:48] or sid[:8]
    target = f"{prd or current_prd()}/{meta['date']}-{slug}"
    conv = conv_dir(target.split("/")[0], target.split("/", 1)[1])
    if (conv / "ledger.md").exists():
        return conv, False
    scaffold(target, sid, title=meta["title"])
    return conv, True


def scaffold(target, session=None, title=None):
    """Create a starter ledger so the panel has something to open.

    The empty state was a paragraph of instructions telling Angel to hand-write
    frontmatter -- which is exactly the kind of thing a command should do.
    """
    parts = target.strip("/").split("/")
    # One segment means "just name the topic" -- the group is the same default
    # --ensure uses (the branch, when it names a real unit of work). Demanding
    # <group>/<slug> made creating a ledger a thing you had to look up.
    if len(parts) == 1 and parts[0]:
        parts = [current_prd(), parts[0]]
    if len(parts) != 2 or not all(parts):
        sys.exit("usage: ledger.py --new [<group>/]<slug>")
    conv = conv_dir(parts[0], parts[1])
    lg = conv / "ledger.md"
    if lg.exists():
        sys.exit(f"already exists: {lg}")
    conv.mkdir(parents=True, exist_ok=True)
    sid = session or ""
    lg.write_text(
        "---\n"
        f"title: {title or parts[1].replace('-', ' ')}\n"
        f"project: {parts[0]}\n"
        + (f"session: {sid}\n" if sid else "")
        + "focus:\n"
        "focus_note:\n"
        "---\n\n"
        "### C1 decision\n"
        "Replace this with the first real claim.\n"
        "> The `> ` line is the reasoning, folded behind a disclosure in the panel.\n\n"
        "### C2 open\n"
        "An unanswered question shows up as waiting on you.\n"
        "> Kinds: decision | assumption | finding | open | risk.\n")
    print(f"created {lg}")
    return conv


def main(argv):
    if len(argv) < 2 or argv[1] in ("-h", "--help"):
        sys.exit(__doc__)
    if argv[1] == "--selftest":
        # Guards the one bug class that cannot be caught by looking at the
        # output: a block_md branch that consumes nothing loops forever and
        # grows the process until the machine suffers. Each input below took
        # a renderer down.
        import signal
        cases = ["#11844 touches `x.rb`, in the *clean* bucket.",
                 "| not a table", "|", "#", "#no-space", "```", "> ", "  ",
                 "#### real heading", "- a\n- b", "1. a\n2. b", "normal text"]
        signal.signal(signal.SIGALRM,
                      lambda *a: (_ for _ in ()).throw(TimeoutError()))
        bad = []
        for c in cases:
            signal.setitimer(signal.ITIMER_REAL, 3.0)
            try:
                block_md(c)
            except TimeoutError:
                bad.append(c)
            except Exception as ex:
                bad.append(f"{c!r} raised {ex!r}")
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0)
        if bad:
            for c in bad:
                print(f"  HANGS OR RAISES: {c!r}", file=sys.stderr)
            sys.exit(1)
        print(f"block_md: {len(cases)} inputs, none hang")
        return

    if argv[1] == "--config":
        # The hooks and the VS Code extension must agree with this script about
        # where ledgers live. They ask, rather than each re-deriving it.
        import json as _j
        print(_j.dumps({"root": str(ROOT), "base": str(PRDS), "mid": MID,
                        "glob": GLOB, "groups": GROUPS,
                        "script": str(pathlib.Path(__file__).resolve()),
                        "sessions": str(SESSION_DIR)}, indent=2))
        return
    if argv[1] == "--where":
        # The extension scans the VS Code workspace folder; this script resolves
        # the git root. When those differ, ledger.py writes somewhere the panel
        # never looks and you get "No ledger.md in this workspace".
        print(f"workspace root : {ROOT}")
        print(f"looks for      : {layout_desc()}")
        print(f"transcripts    : {SESSION_DIR}  (exists: {SESSION_DIR.exists()})")
        found = sorted(PRDS.glob(GLOB)) if PRDS.exists() else []
        print(f"ledgers found  : {len(found)}")
        for f in found:
            print(f"   {f}")
        if not found:
            print("\nnothing yet -- create one with:")
            print(f"   {self_cmd()} --new my-first-ledger")
        print("\nIn VS Code, check this matches the folder you have open:")
        print(f"   the extension scans {PRDS}")
        print(f"   if your workspace is not {ROOT}, set LEDGER_ROOT to it.")
        return
    if argv[1] in ("--ensure", "--ensure-all"):
        sids = ([argv[2]] if argv[1] == "--ensure" and len(argv) > 2
                else [f.stem for f in sorted(SESSION_DIR.glob("*.jsonl"))]
                if argv[1] == "--ensure-all" else [])
        if not sids:
            sys.exit("usage: ledger.py --ensure <session-id> | --ensure-all")
        made = 0
        for sid in sids:
            conv, created = ensure(sid, argv[3] if len(argv) > 3 else None)
            if created:
                render(conv, "angel")
                print(f"created {conv}")
                made += 1
        print(f"{made} new ledger(s); {len(sids) - made} already had one")
        return
    if argv[1] in ("--rm", "--delete"):
        # Deleting is the one operation here that destroys work, so it says
        # exactly what it is about to lose and refuses anything that looks
        # used unless told twice. A duplicate ledger is the common case and
        # is empty; a real one should take a deliberate --force.
        if len(argv) < 3:
            sys.exit("usage: ledger.py --rm <group>/<slug> [--force]")
        conv = resolve(argv[2])
        base = PRDS.resolve()
        here = conv.resolve()
        if base not in here.parents:
            sys.exit(f"refusing: {here} is not under {base}")
        meta, claims = parse_ledger(conv / "ledger.md")
        comments = parse_comments(conv / "comments.md")
        # An untouched scaffold still holds BOTH placeholder claims, and only
        # the first carries the marker -- counting per-claim called a fresh
        # ledger "1 real" and refused to delete it. The marker anywhere in the
        # file means nobody has written here yet.
        untouched = PLACEHOLDER_MARK in (conv / "ledger.md").read_text()
        real = [] if untouched else claims
        shots = [f for f in here.rglob("*") if f.suffix.lower() in IMG_TYPES]
        print(f"{here}\n  {len(claims)} claims ({len(real)} real), "
              f"{len(comments)} comments, {len(shots)} images")
        if (real or comments) and "--force" not in argv:
            sys.exit("  has real content -- re-run with --force to delete it anyway")
        import shutil
        shutil.rmtree(here)
        print("  deleted")
        return

    if argv[1] == "--new":
        if len(argv) < 3:
            sys.exit("usage: ledger.py --new [<group>/]<slug> [session-id]")
        sid = argv[3] if len(argv) > 3 else None
        # ensure() refuses to give a conversation a second ledger; --new went
        # straight to scaffold() and did not, so a session could end up owned
        # by two ledgers with only one of them receiving claims.
        if sid:
            owner = known_sessions().get(sid)
            if owner:
                sys.exit(f"  {sid[:8]} already has a ledger: {owner}\n"
                         "  one conversation, one ledger -- open that one, or "
                         "create this without a session id and bind it by hand")
        conv = scaffold(argv[2], sid)
        out, claims, _ = render(conv, "angel")
        print(f"wrote {out}  ({len(claims)} placeholder claims)")
        print("Open it with: Ledger: review")
        return
    args = [a for a in argv[1:] if not a.startswith("-")]
    flags = [a for a in argv[1:] if a.startswith("-")]
    if not args:
        # An unrecognised flag used to reach resolve(args[0]) and IndexError.
        sys.exit(f"unknown option {' '.join(flags)!r}\n\n"
                 "  ledger.py <prd>[/<slug>]        render\n"
                 "  ledger.py --new <prd>/<slug>    create a starter ledger\n"
                 "  ledger.py --where               show paths and find ledgers\n"
                 "  ledger.py --rm <prd>/<slug>     delete one (asks first)\n"
                 "  ledger.py --no-check            skip the node page check\n"
                 "  ledger.py --selftest            check block_md cannot hang\n"
                 "  ledger.py --serve               serve it on localhost")
    conv = resolve(args[0])
    author = args[1] if len(args) > 1 else "angel"
    out, claims, comments = render(conv, author, check="--no-check" not in flags)
    kinds = ", ".join(f"{sum(1 for c in claims if c['kind']==k)} {k}"
                      for k in KINDS if any(c["kind"] == k for c in claims))
    print(f"wrote {out}\n  {len(claims)} claims ({kinds}), {len(comments)} comments on disk")

    # Turn-end gate backstop (SKILL.md "Turn-end gate"): name every open claim
    # Angel has not commented on, focus first. Claude reads this right before
    # composing its reply — anything it is about to ask in chat must be on
    # this list (or become a claim first), and the chat line only points here.
    meta = parse_ledger(conv / "ledger.md")[0]
    answered = {c["claim"] for c in comments if c["author"].lower() != "claude"}
    waiting = [c["id"] for c in claims if c["kind"] == "open" and c["id"] not in answered]
    if waiting:
        focus = [f.strip() for f in meta.get("focus", "").split(",") if f.strip()]
        ordered = [c for c in focus if c in waiting] + [c for c in waiting if c not in focus]
        tag = f" (focus: {', '.join(f for f in focus if f in waiting)})" if any(f in waiting for f in focus) else ""
        print(f"  ⏳ waiting on Angel: {', '.join(ordered)}{tag} — the reply should point at the panel, not restate these")

    # Drift goes to the terminal as well as the panel: Claude reads this
    # output after every render, which is the point at which a forgotten
    # artifact edit is still cheap to make.
    for cid, (state, detail) in sorted(drift(claims, comments).items()):
        if state == "drift":
            path, at, changed = detail.split("|")
            print(f"  ⚠ drift: {cid} resolved {at}Z but {path} last changed "
                  f"{changed} -- encode it, or reply why not")
        elif state == "missing":
            print(f"  ⚠ {cid}: artifact {detail} not found from {ROOT}")

    port = 8787
    for f in flags:
        if f.startswith("--port="):
            port = int(f.split("=", 1)[1])
    if "--serve" in flags:
        serve(conv, author, port)
    else:
        print(f"  open: file://{out}\n"
              f"  or `--serve` to comment straight to disk (no browser permissions)")


if __name__ == "__main__":
    main(sys.argv)
