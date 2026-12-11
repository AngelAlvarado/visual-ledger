# Dictation

Speak a comment instead of typing it. The microphone sits in the top-right
corner of every composer; `Alt+D` also toggles it.

### Dictating a comment

Every composer has a **Dictate** button (or `Alt+D` in the textarea). The dot
tells you where you are: grey idle, amber connecting, red pulsing listening.
Interim words appear in grey under the box and only land in the textarea once
a phrase finishes, so your sentence never rewrites itself under the cursor.

**The default is a fake.** It emits scripted placeholder text and never
touches the microphone, so the interaction is real while the transcription
question stays open. `claudeLedger.dictation.backend: "off"` hides the button.

#### Local dictation (faster-whisper)

Runs on your machine. No token, nothing that expires, no undocumented
endpoint, works offline.

```bash
sudo apt install sox        # the `rec` recorder (brew install sox on macOS)
```

That is the only install. The Python side declares its dependencies inline
(PEP 723), so `uv run` fetches faster-whisper into its own cache on first
use -- nothing to pip-install, nothing in a system Python. You need
[uv](https://docs.astral.sh/uv/) on PATH.

Then pick the backend:

```
Cmd+Shift+P -> Ledger: choose dictation backend -> Local (faster-whisper)
```

No settings JSON. The same picker is offered beside any dictation error,
since most failures mean "this backend is not set up here".

Prefer your own interpreter? Set `dictation.runner` to `python` and
`dictation.python` to something with `faster-whisper` and `numpy`
installed. The first dictation downloads the model (~75 MB for
`small.en`) and is slow to start; after that it is local and quiet.

| Setting | Default | Notes |
|---|---|---|
| `dictation.model` | `small.en` | `tiny.en`, `base.en`, `distil-small.en`, or a local path |
| `dictation.device` | `cpu` | `cuda` if you have one |
| `dictation.computeType` | `int8` | `float16` on a GPU |
| `dictation.python` | `python3` | a venv's python, if that is where faster-whisper lives |

**It tells you which words were least clear.** After each dictation the
composer shows the handful of words the recogniser scored lowest, with the
percentage: *Least clear: particular 54% · successful 61%*. It is not a
score and not a coach -- just where what you said and what English expects
diverged most, on speech you were producing anyway. It clears the moment you
type. Tune the threshold with `--unclear-below` (default 0.65), and note
that words frozen out of the rolling window carry no confidence, since it
comes from the final pass.

**It corrects itself as you talk** -- the helper re-decodes the whole
utterance each interval rather than appending slices, so a word misheard in
isolation is fixed once the sentence around it exists. That is why its
output is cumulative.

Known limit: past 30 seconds the oldest audio is frozen out of the rolling
buffer. The cut can land mid-word; a seam de-duplicator catches the usual
double-word, but one long unbroken monologue is the weak case.

#### Anthropic's hosted socket

Works, but it is not the default and should not be a daily driver:

```json
"claudeLedger.dictation.backend": "anthropic",
"claudeLedger.dictation.tokenPath": "/absolute/path/to/a/file/holding/a/token"
```

The token is a **live claude.ai session credential**, not a scoped API key,
and it **expires in hours** -- there is no refresh flow, so the mic simply
stops and the panel reports a closed socket. The endpoint is undocumented,
so it can change without notice, and a third-party client using it may not
sit within Anthropic's terms. A *path* is used rather than the secret itself,
so the token never lands in a settings file that might sync.

Useful for comparison, or where the local model is too slow.

#### The interface is the stable part

Five backends, and the page cannot tell them apart:

| `backend` | What it is |
|---|---|
| `fake` | scripted placeholder text (default) |
| `local` | **faster-whisper on this machine** -- no token, nothing expires |
| `anthropic` | the hosted socket. Undocumented; the token expires in hours |
| `custom` | your own module, via `dictation.backendModule` |
| `off` | no button |

All of them satisfy one contract:

```js
start(channel, { onText, onState, onError }, opts) -> stop()

onText(text, done, cumulative)
   done=false      interim, may be revised
   done=true       commit into the textarea
   cumulative=true `text` is the WHOLE transcript so far, so the page
                   replaces rather than appends
onState("connecting" | "listening")
onError(message)
```

A backend touches nothing else -- not the panel, not the page, not
`dictation.js` if you use `custom`. The module is re-required per use, so
editing one needs no reinstall.

**Expect to need `cumulative: true`.** A streaming recogniser normally
restates the whole utterance as it refines it rather than emitting each word
once, and may send no per-phrase commit at all -- in which case commit on
stop. That is measured behaviour from the hosted socket, not a guess.
Appending cumulative text duplicates it quadratically; `test_page.js` has a
case for exactly that.

A **local** recogniser is the obvious next backend: no token, nothing that
expires, no undocumented endpoint to track. It needs no change to this
extension -- write the module, point `backendModule` at it.
