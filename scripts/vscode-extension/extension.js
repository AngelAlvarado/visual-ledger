/**
 * Claim ledger -- review comments on ledger.md, native VS Code Comments API.
 *
 * Why an extension rather than the served HTML page: Simple Browser still hands
 * off to the host browser inside a devcontainer, so "review the ledger" meant a
 * context switch to Firefox. This puts the threads in the editor gutter, where
 * the file already is.
 *
 * Why a SEPARATE extension rather than patching anthropic.claude-code: that one
 * is proprietary and auto-updates -- a sed patch has to be re-applied after
 * every update (see the voice-dictation patch in the Dockerfile). This owns its
 * own files and survives updates.
 *
 * Contract, identical to ledger.py so both front ends interoperate:
 *   ledger.md    ### C14 assumption      <- Claude appends, owns the file
 *   comments.md  ### C14 angel <iso> wrong  <- appended here, never rewritten
 */
const vscode = require("vscode");
const fs = require("fs");
const path = require("path");
const { execFile: _execFile, execFileSync: _execFileSync } = require("child_process");
const dictation = require("./dictation");

/** Run ledger.py, always telling it which project it is working on.
 *
 *  ledger.py resolves the project from $LEDGER_ROOT, then $CLAUDE_PROJECT_DIR,
 *  then the git root above its cwd. Claude Code sets CLAUDE_PROJECT_DIR for
 *  hooks; nothing sets it for us, and the extension host's cwd is not the
 *  workspace -- so without this the script resolved to wherever VS Code
 *  happened to be started and reported no ledgers at all.
 *
 *  The extension is the one component that reliably knows the workspace, so
 *  it is the one that has to say. */
function runOpts(opts) {
  const root = workspaceRoot();
  return {
    cwd: root,
    timeout: 20000,
    ...opts,
    env: { ...process.env, LEDGER_ROOT: process.env.LEDGER_ROOT || root },
  };
}

/** Run ledger.py WITHOUT blocking.
 *
 *  This used to be execFileSync, and that was the bug behind "the extension
 *  keeps breaking VS Code and Claude". The extension host is a single thread
 *  shared by every extension in the window, so a synchronous child process
 *  freezes all of them -- the Claude panel included. A render measured 0.55s
 *  and the panel repaints on every write to ledger.md, so Claude writing a
 *  run of claims froze the editor once per claim.
 *
 *  Nothing here needs to be synchronous; it only ever was because that was
 *  less code. */
function run(cmd, args, opts) {
  return new Promise((resolve, reject) => {
    _execFile(cmd, args, runOpts(opts), (err, stdout, stderr) => {
      if (err) { err.stdout = stdout; err.stderr = stderr; reject(err); }
      else resolve(String(stdout || ""));
    });
  });
}

/** The one remaining synchronous caller: existence probes at activation,
 *  which are filesystem-only and cost microseconds. Kept separate so no
 *  future caller reaches for it by accident. */
function execFileSync(cmd, args, opts) {
  return _execFileSync(cmd, args, runOpts(opts));
}

/** Resolved from the open workspace, not hardcoded, so the extension works in
 *  any container without editing a path. */
function workspaceRoot() {
  const f = (vscode.workspace.workspaceFolders || [])[0];
  return f ? f.uri.fsPath : process.env.LEDGER_ROOT || process.cwd();
}

/** Where ledger.py lives. It has moved twice already (scripts/ledger ->
 *  .claude/skills/ledger/scripts -> a plugin), so look rather than assume.
 *  Relative to the workspace, for a copy that lives inside the repo. */
const SCRIPT_CANDIDATES = [
  ["scripts", "ledger.py"],
  [".claude", "skills", "ledger", "scripts", "ledger.py"],
  ["scripts", "ledger", "ledger.py"],
];

/** Installed as a plugin, the code is NOT in the workspace -- Claude Code
 *  fetches it into ~/.claude/plugins/. The extension is a separate install
 *  with no knowledge of which plugin dir won, so scan for the one that
 *  carries our script rather than hardcoding a name that may be versioned. */
/** Installed as a plugin the code is NOT in the workspace -- Claude Code
 *  keeps it under ~/.claude/plugins. The layout there is not contractual:
 *  a marketplace added from a local path may be read in place with nothing
 *  cached at all, and a cached one nests by marketplace and version. So
 *  scan rather than assume, and scan the sibling trees too. */
function pluginCandidates() {
  const home = require("os").homedir();
  const roots = [
    path.join(home, ".claude", "plugins"),
    path.join(home, ".claude", "skills"),
  ];
  const out = [];
  const walk = (dir, depth) => {
    if (depth > 5 || out.length) return;          // first hit is enough
    let entries = [];
    try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch (e) { return; }
    for (const d of entries.filter((x) => x.isDirectory())) {
      if (d.name === "node_modules" || d.name === ".git") continue;
      const here = path.join(dir, d.name);
      const hit = path.join(here, "scripts", "ledger.py");
      if (fs.existsSync(hit)) { out.push(hit); return; }
      walk(here, depth + 1);
    }
  };
  for (const r of roots) walk(r, 0);
  // A plain clone, which is how the README says to install it.
  for (const guess of ["visual-ledger", "src/visual-ledger", "code/visual-ledger"]) {
    const hit = path.join(home, guess, "scripts", "ledger.py");
    if (fs.existsSync(hit)) out.push(hit);
  }
  return out;
}

/** Absolute path to ledger.py, or "" when it genuinely cannot be found.
 *  Returning a GUESSED path was worse than returning nothing: the guess
 *  surfaced as a python ENOENT naming a file in the user's own project,
 *  which reads like the repo is broken rather than like the script is
 *  somewhere else. */
function RENDER() {
  const cfg = vscode.workspace.getConfiguration("claudeLedger").get("scriptPath");
  if (cfg && fs.existsSync(cfg)) return cfg;
  if (process.env.LEDGER_PY && fs.existsSync(process.env.LEDGER_PY)) return process.env.LEDGER_PY;
  const root = workspaceRoot();
  for (const parts of SCRIPT_CANDIDATES) {
    const p = path.join(root, ...parts);
    if (fs.existsSync(p)) return p;
  }
  return pluginCandidates()[0] || "";
}

/** Ask for it once, remember it, and get on with what was being done. */
async function locateScript() {
  const pick = await vscode.window.showWarningMessage(
    "Cannot find ledger.py. Point the panel at your visual-ledger clone.",
    "Locate ledger.py...", "Cancel");
  if (pick !== "Locate ledger.py...") return "";
  const sel = await vscode.window.showOpenDialog({
    title: "Select ledger.py",
    canSelectMany: false,
    filters: { "ledger.py": ["py"] },
  });
  const chosen = sel && sel[0] && sel[0].fsPath;
  if (!chosen) return "";
  if (path.basename(chosen) !== "ledger.py") {
    vscode.window.showErrorMessage("That is not ledger.py.");
    return "";
  }
  await vscode.workspace.getConfiguration("claudeLedger")
    .update("scriptPath", chosen, vscode.ConfigurationTarget.Global);
  vscode.window.showInformationMessage(`Ledger: using ${chosen}`);
  return chosen;
}

/** RENDER(), but asks rather than failing with a confusing path. */
async function requireScript() {
  return RENDER() || await locateScript();
}

/** Layout, straight from ledger.py so the panel and the renderer can never
 *  disagree about where ledgers are. Cached: this shells out. */
let _layout = null;
let _layoutWarm = null;

function fallbackLayout() {
  return { base: path.join(workspaceRoot(), ".claude", "ledgers"), mid: "" };
}

/** Ask ledger.py where ledgers live, once, off the hot path. Commands await
 *  this; findLedgers() reads the cached answer so it can stay synchronous. */
function ensureLayout() {
  if (_layout) return Promise.resolve(_layout);
  if (_layoutWarm) return _layoutWarm;
  const script = RENDER();
  if (!script) return Promise.resolve(fallbackLayout());
  _layoutWarm = run("python3", [script, "--config"], { timeout: 8000 })
    .then((out) => {
      const d = JSON.parse(out);
      _layout = { base: d.base, mid: d.mid || "" };
      return _layout;
    })
    .catch(() => { _layout = fallbackLayout(); return _layout; })
    .finally(() => { _layoutWarm = null; });
  return _layoutWarm;
}

function layout() { return _layout || fallbackLayout(); }

/** Ledgers live at a known depth, so read the directory levels directly.
 *  findFiles("**\/conversations/...") walked the whole workspace -- the repo
 *  plus every mounted sibling, node_modules and .venv -- and took seconds. */
function findLedgers() {
  const out = [];
  const { base, mid } = layout();
  {
    let prds = [];
    try { prds = fs.readdirSync(base, { withFileTypes: true }); } catch (e) { return out; }
    for (const prd of prds.filter((d) => d.isDirectory())) {
      const convs = mid ? path.join(base, prd.name, mid) : path.join(base, prd.name);
      let slugs = [];
      try { slugs = fs.readdirSync(convs, { withFileTypes: true }); } catch (e) { continue; }
      for (const slug of slugs.filter((d) => d.isDirectory())) {
        const dir = path.join(convs, slug.name);
        const lg = path.join(dir, "ledger.md");
        try {
          // The session id is what lets the picker say which ledger belongs
          // to the conversation you are in. Read from the head of the file:
          // frontmatter is the first thing in it.
          const m = /^session:\s*(\S+)/m.exec(
            fs.readFileSync(lg, "utf8").slice(0, 2000));
          out.push({ prd: prd.name, slug: slug.name, dir,
                     session: m ? m[1] : null,
                     at: fs.statSync(lg).mtimeMs });
        } catch (e) { /* no ledger.md here */ }
      }
    }
  }
  return out.sort((a, b) => b.at - a.at);   // most recently touched first
}

/** The session id of the conversation open right now, or "".
 *
 *  Claude Code names the project's transcript directory after the workspace
 *  path and appends to one .jsonl per conversation, so the most recently
 *  written file is the live one. Trusted only if touched within the hour: a
 *  stale transcript would label the WRONG ledger, which is worse than
 *  labelling none. */
function liveSession() {
  try {
    const dir = path.join(require("os").homedir(), ".claude", "projects",
                          workspaceRoot().replace(/\//g, "-"));
    const newest = fs.readdirSync(dir)
      .filter((f) => f.endsWith(".jsonl"))
      .map((f) => ({ id: f.slice(0, -6), at: fs.statSync(path.join(dir, f)).mtimeMs }))
      .sort((a, b) => b.at - a.at)[0];
    return newest && Date.now() - newest.at < 60 * 60 * 1000 ? newest.id : "";
  } catch (e) { return ""; }
}

function ago(ms) {
  const m = Math.round((Date.now() - ms) / 60000);
  if (m < 1) return "just now";
  if (m < 60) return `${m}m ago`;
  const h = Math.round(m / 60);
  return h < 36 ? `${h}h ago` : `${Math.round(h / 24)}d ago`;
}

/** What a conversation is actually called, and when it was last spoken in.
 *
 *  The picker listed bare slugs and the ledger.md mtime. Neither says which
 *  Claude Code tab a ledger belongs to, and the mtime is not when the
 *  conversation happened -- a checkout or a volume copy rewrites every one
 *  of them to the same instant, which is how three unrelated ledgers all
 *  came to read "edited 14d ago".
 *
 *  Reads only the tail: a long-running transcript is tens of megabytes and
 *  this runs on the extension host. Mirrors session_names() in ledger.py. */
function sessionName(sid, tailBytes = 1 << 20) {
  if (!sid) return {};
  try {
    const f = path.join(require("os").homedir(), ".claude", "projects",
                        workspaceRoot().replace(/\//g, "-"), `${sid}.jsonl`);
    const size = fs.statSync(f).size;
    const start = Math.max(0, size - tailBytes);
    const fd = fs.openSync(f, "r");
    const buf = Buffer.alloc(size - start);
    try { fs.readSync(fd, buf, 0, buf.length, start); } finally { fs.closeSync(fd); }
    let blob = buf.toString("utf8");
    if (start > 0) blob = blob.slice(blob.indexOf("\n") + 1);   // drop the partial line
    const got = {};
    for (const line of blob.split("\n")) {
      if (!line) continue;
      let d;
      try { d = JSON.parse(line); } catch (e) { continue; }
      if (d.customTitle) got.custom = String(d.customTitle);
      if (d.aiTitle) got.ai = String(d.aiTitle);
      if (d.timestamp) got.last = Date.parse(d.timestamp) || got.last;
    }
    got.label = got.custom || got.ai || "";
    return got;
  } catch (e) { return {}; }
}

async function pickLedger(placeHolder) {
  await ensureLayout();          // without this the base stays the fallback
  const found = findLedgers();
  if (!found.length) {
    // A fresh workspace genuinely has none, and with the hooks off nothing
    // creates one. Telling Angel that and stopping sent him to the CLI to
    // look up a command; offer the command instead.
    const pick = await vscode.window.showWarningMessage(
      "No ledger in this workspace yet.", "Create one");
    if (pick === "Create one") return await createLedger();
    return null;
  }
  if (found.length === 1) return found[0].dir;
  // Three similarly-named ledgers with no way to tell which belongs to the
  // conversation you are in is a real way to comment on the wrong one.
  const live = liveSession();
  // One conversation, one ledger. When two claim the same session only one
  // of them receives new claims, and the picker is where that is noticed.
  const claimed = {};
  for (const f of found) if (f.session) claimed[f.session] = (claimed[f.session] || 0) + 1;
  const items = found
    .map((f) => {
      const here = f.session && f.session === live;
      const nm = sessionName(f.session);
      const bits = [];
      if (nm.label) bits.push(nm.label);
      if (nm.last) bits.push(`last active ${ago(nm.last)}`);
      else if (!f.session) bits.push("not bound to a conversation");
      bits.push(f.prd);
      if (f.session && claimed[f.session] > 1) bits.push("\u26a0 another ledger claims this conversation");
      return {
        label: (here ? "$(comment-discussion) " : "") + f.slug,
        description: here ? "this conversation" : (nm.label || f.prd),
        detail: bits.join(" \u00b7 "),
        mine: here ? 0 : 1,
        at: nm.last || f.at,
        dir: f.dir,
      };
    })
    .sort((a, b) => a.mine - b.mine || b.at - a.at);
  const pick = await vscode.window.showQuickPick(items, { placeHolder });
  return pick ? pick.dir : null;
}

const CLAIM = /^###\s+(C\d+)\s+(\w+)\s*$/;
const CMT = /^###\s+(C\d+)\s+(\S+)\s+(\S+)\s+(\w+)\s*$/;
const AUTHOR = process.env.LEDGER_AUTHOR || "angel";
const LABEL = { wrong: "Wrong", ok: "Confirmed", note: "Note", answered: "Answered",
                resolved: "Resolved" };

const isLedger = (doc) => doc && path.basename(doc.uri.fsPath) === "ledger.md";
const commentsPath = (doc) => path.join(path.dirname(doc.uri.fsPath), "comments.md");

/** Claim id -> zero-based line of its `### C<n> <kind>` header. */
function claimLines(doc) {
  const out = new Map();
  for (let i = 0; i < doc.lineCount; i++) {
    const m = CLAIM.exec(doc.lineAt(i).text);
    if (m) out.set(m[1], { line: i, kind: m[2].toLowerCase() });
  }
  return out;
}

function readComments(file) {
  if (!fs.existsSync(file)) return [];
  const out = [];
  let cur = null;
  for (const line of fs.readFileSync(file, "utf8").split(/\r?\n/)) {
    const m = CMT.exec(line);
    if (m) {
      cur = { claim: m[1], author: m[2], at: m[3], status: m[4].toLowerCase(), body: [] };
      out.push(cur);
    } else if (cur) cur.body.push(line);
  }
  return out.map((c) => ({ ...c, text: c.body.join("\n").trim() }));
}

/** Append-only: a comment written here can never clobber one written by hand
 *  or by the served page. Same rule ledger.py's POST handler follows. */
function appendComment(file, c) {
  const prev = fs.existsSync(file) ? fs.readFileSync(file, "utf8") : "";
  const sep = !prev.trim() ? "" : prev.endsWith("\n") ? "\n" : "\n\n";
  fs.appendFileSync(file, `${sep}### ${c.claim} ${c.author} ${c.at} ${c.status}\n${c.text}\n`);
}

const stamp = () => new Date().toISOString().slice(0, 19);

/** Has patch-claude-extension.py been run? Cached: the bundle is ~3MB and this
 *  is only re-checked when the answer might have changed (a reload). */
let _patched = null;
function claudePatched() {
  if (_patched !== null) return _patched;
  _patched = false;
  const dir = path.join(require("os").homedir(), ".vscode-server", "extensions");
  try {
    for (const d of fs.readdirSync(dir)) {
      if (!d.startsWith("anthropic.claude-code-")) continue;
      const f = path.join(dir, d, "extension.js");
      if (fs.existsSync(f) && fs.readFileSync(f, "utf8").includes("/*ledger-patch*/")) {
        _patched = true;
        break;
      }
    }
  } catch (e) { /* no extensions dir; leave false */ }
  return _patched;
}

/** Render with ledger.py, then show index.html in a webview panel.
 *  Why a webview and not the served page: Simple Browser hands off to the host
 *  browser in a devcontainer, which is the context switch we are removing.
 *  Why not the markdown gutter: the page carries filters, kind colours and
 *  folded detail that markdown cannot. */
/** Create a ledger and return its directory, or null if cancelled.
 *  The group is left to ledger.py, which defaults it to the branch. */
async function createLedger() {
  const topic = await vscode.window.showInputBox({
    title: "New claim ledger",
    prompt: "What is this conversation about?",
    placeHolder: "intake schema import",
    validateInput: (v) => (v || "").trim() ? null : "Give it a topic.",
  });
  if (!topic) return null;
  if (!(await requireScript())) return null;
  // Bind it to the conversation that is open, or Claude will not find it and
  // will make a SECOND ledger for the same work -- the person then reviews
  // one while Claude writes to the other. Claude Code names the project's
  // transcript directory after the workspace path; the newest .jsonl in it is
  // the session you are in.
  const sessionId = (() => {
    try {
      const dir = path.join(require("os").homedir(), ".claude", "projects",
                            workspaceRoot().replace(/\//g, "-"));
      const newest = fs.readdirSync(dir)
        .filter((f) => f.endsWith(".jsonl"))
        .map((f) => ({ id: f.slice(0, -6), at: fs.statSync(path.join(dir, f)).mtimeMs }))
        .sort((a, b) => b.at - a.at)[0];
      // Only if it is plausibly the live one. A stale transcript would bind
      // the ledger to the wrong conversation, which is worse than none.
      return newest && Date.now() - newest.at < 60 * 60 * 1000 ? newest.id : "";
    } catch (e) { return ""; }
  })();

  const slug = new Date().toISOString().slice(0, 10) + "-"
    + topic.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 48);
  try {
    const args = [RENDER(), "--new", slug];
    if (sessionId) args.push(sessionId);
    await run("python3", args);
  } catch (err) {
    vscode.window.showErrorMessage(
      `Could not create the ledger: ${String(err.stderr || err.message).trim()}`);
    return null;
  }
  await ensureLayout();
  const made = findLedgers().find((l) => l.slug === slug);
  if (made && !sessionId) {
    vscode.window.showInformationMessage(
      "Ledger created, but not bound to a conversation - the Conversation tab "
      + "will be empty, and Claude may create its own. Ask Claude to adopt it.");
  }
  if (!made) {
    vscode.window.showErrorMessage(
      "Created the ledger, but the panel cannot see it. Run ledger.py --where.");
    return null;
  }
  return made.dir;
}

/** Choose the dictation backend without editing settings JSON.
 *  The descriptions carry what each one actually costs, because that is the
 *  whole basis for choosing and it is invisible from the names. */
const BACKENDS = [
  { id: "fake", label: "Fake",
    detail: "Scripted placeholder text. The microphone is never opened." },
  { id: "local", label: "Local (faster-whisper)",
    detail: "Runs on this machine. Needs uv (or faster-whisper) and sox. "
          + "No token, nothing expires, works offline." },
  { id: "anthropic", label: "Anthropic (hosted socket)",
    detail: "Works, but needs a claude.ai token that expires in hours, "
          + "against an undocumented endpoint." },
  { id: "custom", label: "Custom module",
    detail: "Your own module, named by dictation.backendModule." },
  { id: "off", label: "Off", detail: "No dictate button." },
];

async function pickBackend() {
  const cfg = vscode.workspace.getConfiguration("claudeLedger");
  const now = cfg.get("dictation.backend") || "fake";
  const choice = await vscode.window.showQuickPick(
    BACKENDS.map((b) => ({
      label: (b.id === now ? "$(check) " : "") + b.label,
      detail: b.detail,
      id: b.id,
    })),
    { title: "Dictation backend", placeHolder: `Currently: ${now}` });
  if (!choice || choice.id === now) return choice ? choice.id : null;
  await cfg.update("dictation.backend", choice.id, vscode.ConfigurationTarget.Global);

  if (choice.id === "local") {
    vscode.window.showInformationMessage(
      "Local dictation selected. The first use downloads the model, so it is "
      + "slow to start once. Needs `sox` for the microphone.");
  }
  if (choice.id === "anthropic" && !cfg.get("dictation.tokenPath")) {
    vscode.window.showWarningMessage(
      "Set claudeLedger.dictation.tokenPath to a file holding a claude.ai token.");
  }
  if (choice.id === "custom" && !cfg.get("dictation.backendModule")) {
    vscode.window.showWarningMessage(
      "Set claudeLedger.dictation.backendModule to a module exporting start().");
  }
  return choice.id;
}

function reviewPanel(context, conv, panels) {
  // One panel per PRD, not per conversation: the switcher moves between the
  // sibling ledgers inside it, so a project with five sessions is one tab.
  const key = path.dirname(conv);
  if (panels.has(key)) {
    const p = panels.get(key);
    p.current = conv; p.title = `Ledger: ${path.basename(conv)}`;
    p.reveal(); p.repaint();
    return p;
  }

  const panel = vscode.window.createWebviewPanel(
    "claudeLedger", `Ledger: ${path.basename(conv)}`,
    vscode.ViewColumn.Beside, { enableScripts: true, retainContextWhenHidden: true });
  return wirePanel(context, panel, conv, panels);
}

/** Attach behaviour to a panel -- newly created, or restored by VS Code after a
 *  window reload. Without this second path a reloaded window brought the tab
 *  back with no html and no listeners: a blank black panel. */
function wirePanel(context, panel, conv, panels) {
  const key = path.dirname(conv);
  panel.current = conv;
  panels.set(key, panel);
  panel.onDidDispose(() => panels.delete(key));

  // Dictation for the composer. Kept behind its own module so the transport
  // can be replaced without touching the panel: today it answers with a fake
  // transcriber, which is enough to build and judge the interaction.
  const dict = dictation.attach(vscode, panel);
  panel.onDidDispose(() => dict.dispose());

  // Repainting replaces webview.html, which destroys any open composer and the
  // scroll position. So only repaint when the underlying files actually differ
  // -- switching to the Claude tab and back must be a no-op.
  // Claude Code names its project dir after the workspace path: /app -> -app.
  const SESSIONS = path.join(require("os").homedir(), ".claude", "projects",
                             workspaceRoot().replace(/\//g, "-"));
  const sessionOf = (conv) => {
    try {
      const m = /^session:\s*(\S+)/m.exec(fs.readFileSync(path.join(conv, "ledger.md"), "utf8"));
      return m ? m[1] : null;
    } catch (e) { return null; }
  };
  const signature = (conv) => {
    const parts = ["ledger.md", "comments.md", "turns.md"].map((f) => {
      try { const s = fs.statSync(path.join(conv, f)); return `${f}:${s.mtimeMs}:${s.size}`; }
      catch (e) { return `${f}:none`; }
    });
    const sid = sessionOf(conv);
    if (sid) {
      try { parts.push(`jsonl:${fs.statSync(path.join(SESSIONS, sid + ".jsonl")).size}`); }
      catch (e) { /* transcript not in this container */ }
    }
    return parts.join("|");
  };
  let painted = null;
  // Set by the page whenever a composer holds unsaved text. Repainting
  // replaces webview.html, which destroys the DOM -- Angel lost a comment
  // mid-sentence to exactly this, with the focus and the scroll position
  // going with it. So a repaint waits for the composer to close. `force`
  // (the explicit Reload command) still goes through.
  let busy = false;
  let missed = false;

  let painting = false;
  let repaintQueued = false;

  const paint = async (force) => {
    const conv = panel.current;
    const sig = conv + "||" + signature(conv);
    if (!force && sig === painted) return;
    if (!force && busy) {
      // Remember that something changed, and show it the moment the
      // composer closes. Dropping it silently would leave a stale panel
      // with no sign of it, so the page is told to flag Refresh.
      missed = true;
      try { panel.webview.postMessage({ type: "stale", stale: true }); } catch (e) {}
      return;
    }
    // Renders are no longer synchronous, so two can overlap. Coalesce:
    // the second one only needs the final state, not its own pass.
    if (painting) { repaintQueued = true; return; }
    painting = true;
    painted = sig;
    try {
      const script = RENDER();
      if (!script) {
        panel.webview.html = `<body style="font-family:sans-serif;padding:24px">
          <h2>Cannot find ledger.py</h2>
          <p>Set <code>claudeLedger.scriptPath</code> to it, or run
          <b>Ledger: locate ledger.py</b>.</p></body>`;
        return;
      }
      try {
        // --no-check skips the node page-check, which is a development
        // guard costing ~0.35s per render. Nobody reads its stderr from a
        // webview repaint; it only ever made the editor stutter.
        await run("python3", [script, conv, "--no-check"]);
      } catch (err) {
        panel.webview.html = `<body style="font-family:sans-serif;padding:24px">
          <h2>ledger.py failed</h2><pre>${String(err.stderr || err.message)
            .replace(/[<&]/g, (c) => ({ "<": "&lt;", "&": "&amp;" }[c]))}</pre></body>`;
        return;
      }
      let html;
      try { html = fs.readFileSync(path.join(conv, "index.html"), "utf8"); }
      catch (e) { return; }
      // Webviews have no network: strip the Google Fonts links rather than let
      // them hang, and let the page fall back to the editor's own stack.
      html = html.replace(/<link rel="(preconnect|stylesheet)"[^>]*>/g, "");
      panel.webview.html = html;
    } finally {
      painting = false;
      if (repaintQueued) { repaintQueued = false; paint(false); }
    }
  };

  panel.repaint = () => paint(true);

  panel.webview.onDidReceiveMessage((msg) => {
    if (dict.handle(msg)) return;
    if (msg && msg.type === "reload") {
      // Explicit: the user asked. Their draft is already mirrored into the
      // webview store, so the repaint cannot cost them anything.
      busy = false; missed = false;
      paint(true);
      return;
    }
    if (msg && msg.type === "dictate:pick") {
      pickBackend();
      return;
    }
    if (msg && msg.type === "busy") {
      busy = !!msg.busy;
      if (!busy && missed) { missed = false; paint(false); }
      return;
    }
    if (msg && msg.type === "switch" && msg.dir) {
      panel.current = msg.dir;
      panel.title = `Ledger: ${path.basename(msg.dir)}`;
      paint();
    } else if (msg && msg.type === "comment" && msg.comment) {
      // Submitting is the end of the edit, whatever the page said last.
      busy = false;
      appendComment(path.join(panel.current, "comments.md"), msg.comment);
      painted = panel.current + "||" + signature(panel.current);
      vscode.workspace.textDocuments
        .filter((d) => path.dirname(d.uri.fsPath) === panel.current)
        .forEach((d) => vscode.commands.executeCommand("claudeLedger.reload"));
    } else if (msg && msg.type === "copy" && msg.text) {
      // Explicitly the manual route -- clipboard only, no command, no surprise.
      vscode.env.clipboard.writeText(msg.text).then(() =>
        vscode.window.showInformationMessage("Ledger: copied to clipboard."));
    } else if (msg && msg.type === "send" && msg.text) {
      // The Claude extension contributes no command that submits a prompt --
      // focus, insertAtMention and newConversation are the whole surface. So
      // the closest honest thing is: put it on the clipboard and focus the
      // input. One paste, rather than remembering what to type.
      // Only call focus when the patch is actually applied. Unpatched, that
      // command ignores the argument and focuses with the (usually empty)
      // editor selection -- so the button appeared to do nothing at all.
      // Better to copy and say so than to look broken.
      vscode.env.clipboard.writeText(msg.text).then(() => {
        if (!claudePatched()) {
          vscode.window.showInformationMessage(
            "Ledger: copied - paste into Claude. Run "
            + "scripts/ledger/patch-claude-extension.py to have Send fill the input directly.");
          return;
        }
        vscode.commands.executeCommand("claude-vscode.focus", msg.text).then(
          () => vscode.window.showInformationMessage(
            "Ledger: text is in the Claude input - press Enter. (Also copied.)"),
          () => vscode.window.showInformationMessage(
            "Ledger: comments copied - paste into Claude."));
      });
    } else if (msg && msg.type === "image:save" && msg.id) {
      // The page cannot write files, so pasted screenshots land here. Named
      // by content hash: pasting the same image twice costs one file, and
      // the name can never collide with another conversation's.
      try {
        const m = /^data:(image\/[a-z+]+);base64,(.+)$/i.exec(msg.dataUrl || "");
        if (!m) throw new Error("Not an image.");
        const EXT = { "image/png": "png", "image/jpeg": "jpg", "image/gif": "gif",
                      "image/webp": "webp" };
        const ext = EXT[m[1].toLowerCase()];
        if (!ext) throw new Error(`${m[1]} is not a supported image type.`);
        const buf = Buffer.from(m[2], "base64");
        const hash = require("crypto").createHash("sha1").update(buf)
          .digest("hex").slice(0, 12);
        // Filed under the claim it was pasted into, so the folder name says
        // what the screenshot is about. A batch reply belongs to several
        // claims at once and falls back to a shared bucket.
        const folder = /^C\d+$/.test(String(msg.claim || "")) ? msg.claim : "images";
        const dir = path.join(panel.current, folder);
        fs.mkdirSync(dir, { recursive: true });
        const name = `${hash}.${ext}`;
        const abs = path.join(dir, name);
        if (!fs.existsSync(abs)) fs.writeFileSync(abs, buf);
        panel.webview.postMessage({ type: "image:saved", id: msg.id,
                                    path: `${folder}/${name}`, name });
      } catch (err) {
        panel.webview.postMessage({ type: "image:failed", id: msg.id,
                                    error: String(err.message || err) });
      }
    } else if (msg && msg.type === "open" && msg.path) {
      vscode.window.showTextDocument(vscode.Uri.file(msg.path));
    }
  }, null, context.subscriptions);

  // Repaint when the tab is re-shown: ledger.md may have changed underneath it,
  // and a stale panel silently showing old claims is worse than a slow one.
  panel.onDidChangeViewState((ev) => { if (ev.webviewPanel.visible) paint(false); },
                             null, context.subscriptions);
  // Auto-refresh: Claude writes ledger.md while you are looking at the panel,
  // so the panel follows the file instead of waiting to be re-run. index.html
  // is deliberately NOT watched -- paint() writes it, which would loop.
  const watcher = vscode.workspace.createFileSystemWatcher(
    new vscode.RelativePattern(path.dirname(conv), "*/{ledger.md,comments.md,turns.md}"));
  let pending = null;
  const bump = (uri) => {
    if (path.dirname(uri.fsPath) !== panel.current) return;   // sibling: counts only
    clearTimeout(pending);
    pending = setTimeout(() => paint(false), 150);   // debounce: a save fires twice
  };
  watcher.onDidChange(bump); watcher.onDidCreate(bump);
  context.subscriptions.push(watcher);
  panel.onDidDispose(() => watcher.dispose());

  paint(true);
  return panel;
}

function activate(context) {
  const panels = new Map();
  // Warm the layout in the background so the first command does not wait on
  // a child process, and nothing on the hot path ever shells out.
  ensureLayout().catch(() => {});
  const ctrl = vscode.comments.createCommentController("claude-ledger", "Claim ledger");
  context.subscriptions.push(ctrl);

  // The "+" gutter affordance appears only on claim headers, so a comment can
  // never land somewhere that has no stable id to anchor to.
  ctrl.commentingRangeProvider = {
    provideCommentingRanges(doc) {
      if (!isLedger(doc)) return [];
      // Whole document rather than just the header lines: an empty Range on a
      // single line renders no gutter affordance, and demanding you hit the
      // exact header line is a bad target anyway. claimFor() snaps a comment
      // to the claim it sits inside.
      return [new vscode.Range(0, 0, Math.max(doc.lineCount - 1, 0), 0)];
    },
  };

  /** doc path -> threads, so a refresh disposes exactly what it created. */
  const threads = new Map();

  function refresh(doc) {
    if (!isLedger(doc)) return;
    const key = doc.uri.fsPath;
    (threads.get(key) || []).forEach((t) => t.dispose());
    threads.set(key, []);

    const claims = claimLines(doc);
    const byClaim = new Map();
    for (const c of readComments(commentsPath(doc))) {
      if (!claims.has(c.claim)) continue;   // claim deleted; comment stays on disk
      if (!byClaim.has(c.claim)) byClaim.set(c.claim, []);
      byClaim.get(c.claim).push(c);
    }

    for (const [id, list] of byClaim) {
      const { line } = claims.get(id);
      const thread = ctrl.createCommentThread(
        doc.uri, new vscode.Range(line, 0, line, 0),
        list.map((c) => ({
          body: new vscode.MarkdownString(c.text),
          mode: vscode.CommentMode.Preview,
          author: { name: c.author },
          label: LABEL[c.status] || c.status,
        })));
      thread.label = `${id} - ${list.length} comment${list.length > 1 ? "s" : ""}`;
      // An unaddressed "wrong" is the one thing worth expanding on open.
      const open = list.some((c) => c.status === "wrong") &&
                   !list.some((c) => c.status === "resolved");
      thread.collapsibleState = open
        ? vscode.CommentThreadCollapsibleState.Expanded
        : vscode.CommentThreadCollapsibleState.Collapsed;
      threads.get(key).push(thread);
    }
  }

  function claimFor(doc, line) {
    let best = null;
    for (const [id, c] of claimLines(doc)) if (c.line <= line) best = id;
    return best;   // null only above the first claim, e.g. in the frontmatter
  }

  function submit(reply, status, fallback) {
    const thread = reply.thread || reply;
    const doc = vscode.workspace.textDocuments.find(
      (d) => d.uri.fsPath === thread.uri.fsPath);
    if (!doc) return;
    const id = claimFor(doc, thread.range.start.line);
    if (!id) {
      vscode.window.showWarningMessage("That is above the first claim - comment on or below a ### C<n> line.");
      return;
    }
    const text = (reply.text || "").trim() || fallback;
    appendComment(commentsPath(doc), { claim: id, author: AUTHOR, at: stamp(), status, text });
    refresh(doc);
  }

  context.subscriptions.push(
    vscode.commands.registerCommand("claudeLedger.markWrong", (r) => submit(r, "wrong")),
    vscode.commands.registerCommand("claudeLedger.addNote", (r) => submit(r, "note")),
    vscode.commands.registerCommand("claudeLedger.confirm", (t) => submit(t, "ok", "Confirmed.")),
    vscode.commands.registerCommand("claudeLedger.reload", () => {
      vscode.workspace.textDocuments.forEach(refresh);
      vscode.window.showInformationMessage("Ledger comments reloaded.");
    }),
    vscode.commands.registerCommand("claudeLedger.review", async (arg) => {
      let conv = arg && arg.fsPath ? path.dirname(arg.fsPath) : null;
      const active = vscode.window.activeTextEditor;
      if (!conv && active && isLedger(active.document)) conv = path.dirname(active.document.uri.fsPath);
      if (!conv) conv = await pickLedger("Review which ledger?");
      if (!conv) return;
      reviewPanel(context, conv, panels);
    }),
    vscode.commands.registerCommand("claudeLedger.delete", async () => {
      const dir = await pickLedger("Delete which ledger?");
      if (!dir) return;
      const script = await requireScript();
      if (!script) return;
      // Dry run first: ledger.py refuses anything with real content and
      // reports what is there, so the confirmation can state the cost
      // instead of asking Angel to take it on trust.
      let report = "";
      let needsForce = false;
      try {
        report = await run("python3", [script, "--rm", dir]);
      } catch (err) {
        report = String(err.stdout || "") + String(err.stderr || "");
        needsForce = /--force/.test(report);
      }
      const summary = report.split("\n").filter(Boolean).slice(0, 2).join(" - ");
      const ok = await vscode.window.showWarningMessage(
        needsForce ? `This ledger has content. Delete it anyway?` : `Delete this ledger?`,
        { modal: true, detail: summary },
        "Delete");
      if (ok !== "Delete") return;
      try {
        await run("python3",
          needsForce ? [script, "--rm", dir, "--force"] : [script, "--rm", dir]);
        vscode.window.showInformationMessage("Ledger deleted.");
        const panel = panels.get(path.dirname(dir));
        if (panel && panel.current === dir) panel.dispose();
      } catch (err) {
        vscode.window.showErrorMessage(
          `Could not delete: ${String(err.stderr || err.message).trim()}`);
      }
    }),
    vscode.commands.registerCommand("claudeLedger.pickBackend", async () => {
      await pickBackend();
    }),
    vscode.commands.registerCommand("claudeLedger.locate", async () => {
      const found = RENDER();
      if (found) {
        const keep = await vscode.window.showInformationMessage(
          `Ledger is using ${found}`, "Pick a different one");
        if (keep !== "Pick a different one") return;
      }
      await locateScript();
    }),
    vscode.commands.registerCommand("claudeLedger.new", async () => {
      const dir = await createLedger();
      if (dir) reviewPanel(context, dir, panels);
    }),
    vscode.commands.registerCommand("claudeLedger.open", async () => {
      const dir = await pickLedger("Open a claim ledger");
      if (dir) vscode.window.showTextDocument(
        await vscode.workspace.openTextDocument(vscode.Uri.file(path.join(dir, "ledger.md"))));
    }),
    vscode.workspace.onDidOpenTextDocument(refresh),
    vscode.workspace.onDidSaveTextDocument(refresh),
    vscode.window.onDidChangeActiveTextEditor((e) => e && refresh(e.document)),
  );

  const status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
  status.command = "claudeLedger.review";
  context.subscriptions.push(status);
  function updateStatus(editor) {
    const doc = editor && editor.document;
    if (!isLedger(doc)) { status.hide(); return; }
    const n = readComments(commentsPath(doc)).length;
    status.text = `$(comment-discussion) Ledger: ${claimLines(doc).size} claims, ${n} comments`;
    status.tooltip = "Open the rich review panel";
    status.show();
  }
  context.subscriptions.push(
    vscode.window.onDidChangeActiveTextEditor(updateStatus),
    vscode.workspace.onDidSaveTextDocument(() => updateStatus(vscode.window.activeTextEditor)));
  updateStatus(vscode.window.activeTextEditor);

  // VS Code restores webview tabs after a window reload, but only rebuilds the
  // content if a serializer is registered. Without this the panel came back as
  // a blank black tab.
  if (vscode.window.registerWebviewPanelSerializer) {
    context.subscriptions.push(vscode.window.registerWebviewPanelSerializer("claudeLedger", {
      async deserializeWebviewPanel(panel, state) {
        const conv = state && state.conv;
        if (!conv || !fs.existsSync(path.join(conv, "ledger.md"))) {
          // The ledger moved or was deleted while the window was closed.
          panel.webview.html = `<body style="font-family:sans-serif;padding:24px;opacity:.7">
            <p>This ledger is no longer on disk.</p>
            <p>Run <b>Ledger: review</b> to pick another.</p></body>`;
          return;
        }
        panel.webview.options = { enableScripts: true };
        wirePanel(context, panel, conv, panels);
      },
    }));
  }

  vscode.workspace.textDocuments.forEach(refresh);
  console.log("claude-ledger activated");
}

function deactivate() {}
module.exports = { activate, deactivate };
