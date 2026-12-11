# Visual Ledger

**Every claim Claude makes, as one line you can mark wrong in four words.**

Long replies hide the sentences that matter. A bad assumption buried in
paragraph three survives until it is already code. This pulls those sentences
out, numbers them, and puts them in a panel beside the chat.

![The review panel: five claims, one marked wrong and resolved](docs/panel.png)

*Want to poke at it? [docs/demo.html](docs/demo.html) is that same page —
download and open it in a browser. Read-only there, but it is the real thing.*

```
C8  assumption  Chrome allows showDirectoryPicker on file:// pages
C17 open        Which attendance rule decides who gets flagged?
C23 risk        The gradeslam-api copy has no owner
```

`assumption` means Claude did not verify it. Those are the ones to attack.

---

## Install

```bash
git clone git@github.com:AngelAlvarado/visual-ledger.git ~/visual-ledger

claude plugin marketplace add ~/visual-ledger          # teaches Claude the workflow
claude plugin install visual-ledger@visual-ledger-marketplace

bash ~/visual-ledger/scripts/install-extension.sh      # builds + installs the panel
```

Then **`Developer: Reload Window`**.

Two installs because they go through different systems: the plugin carries the
skill, the panel is a VS Code extension. Neither can carry the other.

Check it with `python3 ~/visual-ledger/scripts/ledger.py --where`, which prints
the project it resolved and every ledger it found.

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

## Everything else

- **[Dictation](docs/dictation.md)** — speak your comments. Local
  (faster-whisper, no account) or hosted.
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
