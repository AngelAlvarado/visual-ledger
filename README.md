# Visual Ledger

[![CI](https://github.com/AngelAlvarado/visual-ledger/actions/workflows/ci.yml/badge.svg)](https://github.com/AngelAlvarado/visual-ledger/actions/workflows/ci.yml)

**Every claim Claude makes, as one line you can mark wrong in four words.**

Long replies hide the sentences that matter. A bad assumption buried in
paragraph three survives until it is already code. This pulls those sentences
out, numbers them, and puts them in a panel beside the chat.

![The review panel: five claims, one marked wrong and resolved](docs/panel.png)

```
C8  assumption  Chrome allows showDirectoryPicker on file:// pages
C17 open        Which attendance rule decides who gets flagged?
C23 risk        The gradeslam-api copy has no owner
```

`assumption` means Claude did not verify it. Those are the ones to attack.

---

## Why bother

- **You never leave the editor.** The review happens in a panel beside the
  chat, not in a browser tab. Switching to review is the moment you lose the
  thread you were holding.

![The panel, the Claude chat and the comment threads, all in one VS Code window](docs/vscode.png)

  *One window: the ledger panel on the left, Claude on the right, and every
  comment on `ledger.md` in VS Code's own Comments view along the bottom —
  so a thread is reachable from the editor as well as the panel.*

- **It goes both ways.** Your comments land in a file Claude reads and acts
  on; its replies land back on the same claim. Not a report you read — a
  conversation anchored to one line at a time.
- **It reuses the Claude conversation you already had.** Claims are written
  as the work happens, and the **Conversation** tab reads the live session
  transcript. Nothing is re-typed or copied into the repo.
- **Comments survive the claim being rewritten.** They anchor to `C14`, not
  to a line number, so Claude can fix a wrong claim in place and your
  comment still points at it.
- **The claims are committed markdown.** `ledger.md` goes in the repo, so
  the decisions and assumptions outlive the session and show up in a diff.
- **"Wrong" means something specific.** Claude is told to fix the claim in
  place and check what else depended on it — not to apologise and move on.

## Install

Straight from GitHub — nothing to clone:

```bash
claude plugin marketplace add AngelAlvarado/visual-ledger
claude plugin install visual-ledger@visual-ledger-marketplace
```

That gives Claude the workflow. For the review panel, install the VS Code
extension from the copy the plugin just fetched:

```bash
bash "$(find ~/.claude/plugins -name install-extension.sh -path '*visual-ledger*' | head -1)"
```

Then **`Developer: Reload Window`**, and `Cmd+Shift+P` → **Ledger: review**.

Two installs because they go through different systems: a Claude Code plugin
carries skills and hooks, not editor extensions. Neither can carry the other.

<details>
<summary>Working on it, rather than using it</summary>

Clone instead, so edits take effect without reinstalling:

```bash
git clone https://github.com/AngelAlvarado/visual-ledger.git ~/visual-ledger
claude --plugin-dir ~/visual-ledger              # reads the skill from the clone
bash ~/visual-ledger/scripts/install-extension.sh
```

`install-extension.sh` bakes the clone's `ledger.py` path into the extension,
so the panel renders from your working tree and Python edits are live. An
installed plugin is a *cached copy* — edits to a clone do not reach it until
`claude plugin update visual-ledger`.

</details>

If anything looks wrong, `ledger.py --where` prints the project it resolved,
where it looks, and what it found. It is the first thing to run.

## Use it

Say **"start a ledger for this"**. Claude writes claims as it works; you review
them in the panel.

1. `Cmd+Shift+P` → **Ledger: review**
2. Hover a claim, press **+**, type, pick a button.
3. Say **"read my comments"** in the chat.

| Button | Means | What Claude does |
|---|---|---|
| **Add note** | context or a correction | folds it in, replies |
| **Mark wrong** | the claim is false | fixes it, checks what depended on it |
| **Confirm** | it is right | nothing |
| **Park** | true, but not now | nothing; moves to Archive |
| **Dismiss** | not a concern | nothing, ever again; moves to Archive |

Claims live in `ledger.md`, your comments in `comments.md`. Neither process
writes the other's file, so a re-render can never eat a comment.

Two files, two owners. That is the whole trick.

## Updating

```bash
claude plugin marketplace update visual-ledger-marketplace
claude plugin update visual-ledger          # then restart Claude Code
```

That refreshes the skill. The panel is a separate install, so re-run the
extension installer and **`Developer: Reload Window`**:

```bash
bash "$(find ~/.claude/plugins -name install-extension.sh -path '*visual-ledger*' | head -1)"
```

An installed plugin is a cached copy keyed by the version in `plugin.json`,
so `plugin update` only pulls when that number has moved.

## Everything else

- **[Dictation](docs/dictation.md)** — speak your comments. Local
  (faster-whisper, no account) or hosted.
- **[Try it without installing](docs/demo.html)** — that same page, rendered.
  Download and open it in a browser; read-only, but it is the real thing.
- **[Tests](scripts/test.sh)** — `bash scripts/test.sh` runs all four suites.
  No dependencies; CI runs the same ones on 3.9 and 3.12.
- **[How this was built](docs/how-this-was-built.md)** — written entirely by
  Claude, and what was done to make that trustworthy.
- **[Reference](docs/reference.md)** — commands, where ledgers live, writing a
  claim, the artifact drift check, hooks, troubleshooting.

Three things worth knowing up front:

- **Hooks ship disabled.** An earlier version hung conversations and the cause
  was never found, so nothing fires automatically. You say *"start a ledger"*
  and *"read my comments"*. [Turning them on](docs/reference.md#the-hooks).
- **Paste a screenshot** into any comment. It is saved under the claim and
  renders inline.
- **Nothing is copied.** Claude's replies are read from the live session
  transcript, never duplicated into the repo.
