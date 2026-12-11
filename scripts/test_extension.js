#!/usr/bin/env node
/** Load extension.js against a stub `vscode` and invoke every command.
 *
 *   node scripts/test_extension.js
 *
 * WHY THIS EXISTS
 *
 * `node --check` only parses. It cannot see that a function is called but
 * never defined, because that is a runtime ReferenceError. Twice now a
 * command shipped broken that way -- most recently "liveSession is not
 * defined", which only surfaced when Angel clicked the menu item.
 *
 * So: stub the editor, activate the extension, and actually run each
 * command. Anything referencing a name that does not exist throws here
 * instead of in a dialog.
 *
 * The stubs answer the minimum each command needs and record what was
 * asked for. This is a smoke test, not a behavioural one -- it proves the
 * code paths execute, not that they do the right thing.
 */
const path = require("path");
const fs = require("fs");
const os = require("os");
const Module = require("module");

/** A throwaway workspace with two ledgers -- one bound to a transcript
 *  written just now, one not -- so the picker's "this conversation" label
 *  is exercised against real files. Built here rather than in the shell
 *  runner: nested quoting in bash-inside-bash is its own bug source. */
function fixture() {
  const ws = fs.mkdtempSync(path.join(os.tmpdir(), "vl-test-"));
  const sid = "11111111-2222-3333-4444-555555555555";   // the live one
  const old = "99999999-8888-7777-6666-555555555555";   // an older conversation
  const mk = (slug, session) => {
    const d = path.join(ws, ".claude", "ledgers", "grp", slug);
    fs.mkdirSync(d, { recursive: true });
    fs.writeFileSync(path.join(d, "ledger.md"),
      `---\ntitle: ${slug}\n${session ? `session: ${session}\n` : ""}---\n\n`
      + `### C1 decision\nsomething\n`);
  };
  mk("bound", sid);
  mk("loose", null);
  // Two ledgers on one conversation, deliberately NOT the live one: the
  // "exactly one row says this conversation" check has to stay exact.
  mk("dup-a", old);
  mk("dup-b", old);
  const proj = path.join(os.homedir(), ".claude", "projects",
                         ws.replace(/\//g, "-"));
  fs.mkdirSync(proj, { recursive: true });
  // A real transcript names itself. custom-title is what the tab says;
  // ai-title is the generated one and must lose to it.
  const transcript = (title, hoursAgo) =>
    JSON.stringify({ type: "ai-title", aiTitle: "Form schema import" }) + "\n"
    + JSON.stringify({ type: "custom-title", customTitle: title }) + "\n"
    + JSON.stringify({ type: "assistant",
                       timestamp: new Date(Date.now() - hoursAgo * 3600e3).toISOString(),
                       message: { role: "assistant", content: [] } }) + "\n";
  const older = path.join(proj, `${old}.jsonl`);
  fs.writeFileSync(older, transcript("Old intake crawl", 300));
  // liveSession() takes the most recently written transcript, so the older
  // conversation must look older on disk too.
  const then = Date.now() / 1000 - 300 * 3600;
  fs.utimesSync(older, then, then);
  fs.writeFileSync(path.join(proj, `${sid}.jsonl`),
                   transcript("Architect: WaveForm", 2));
  return { ws, proj,
           cleanup: () => { for (const d of [ws, proj])
             try { fs.rmSync(d, { recursive: true, force: true }); } catch (e) {} } };
}

const FIX = fixture();
process.env.TEST_WS = FIX.ws;

const calls = { quickPick: 0, info: [], warn: [], error: [] };

function disposable() { return { dispose() {} }; }

const vscode = {
  Uri: { file: (p) => ({ fsPath: p, toString: () => `file://${p}` }) },
  Range: class { constructor(a, b, c, d) { Object.assign(this, { a, b, c, d }); } },
  Position: class { constructor(l, c) { Object.assign(this, { l, c }); } },
  MarkdownString: class { constructor(v) { this.value = v; } },
  CommentMode: { Preview: 1, Editing: 0 },
  CommentThreadCollapsibleState: { Collapsed: 0, Expanded: 1 },
  ViewColumn: { Beside: 2 },
  ConfigurationTarget: { Global: 1 },
  StatusBarAlignment: { Left: 1, Right: 2 },
  workspace: {
    workspaceFolders: [{ uri: { fsPath: process.env.TEST_WS } }],
    textDocuments: [],
    getConfiguration: () => ({ get: () => "", update: async () => {} }),
    createFileSystemWatcher: () => ({
      onDidChange() {}, onDidCreate() {}, onDidDelete() {}, dispose() {},
    }),
    onDidSaveTextDocument: () => disposable(),
    onDidOpenTextDocument: () => disposable(),
    onDidCloseTextDocument: () => disposable(),
  },
  window: {
    visibleTextEditors: [],
    activeTextEditor: undefined,
    createWebviewPanel: () => ({
      webview: { html: "", onDidReceiveMessage: () => disposable(),
                 postMessage: () => {}, options: {} },
      onDidDispose: () => disposable(),
      onDidChangeViewState: () => disposable(),
      reveal() {}, dispose() {}, title: "",
    }),
    createStatusBarItem: () => ({ show() {}, hide() {}, dispose() {}, text: "" }),
    onDidChangeActiveTextEditor: () => disposable(),
    // Cancel every prompt: a smoke test must not create or delete anything.
    // The items are kept, because what the picker OFFERS is itself a thing
    // worth asserting -- see the "this conversation" check below.
    showQuickPick: async (items) => {
      calls.quickPick += 1;
      calls.lastItems = await items;
      return undefined;
    },
    showInputBox: async () => undefined,
    showOpenDialog: async () => undefined,
    showInformationMessage: async (m) => { calls.info.push(m); return undefined; },
    showWarningMessage: async (m) => { calls.warn.push(m); return undefined; },
    showErrorMessage: async (m) => { calls.error.push(m); return undefined; },
    showTextDocument: async () => ({}),
  },
  commands: { registerCommand: (id, fn) => { registered.set(id, fn); return disposable(); },
              executeCommand: async () => {} },
  comments: { createCommentController: () => ({
    commentingRangeProvider: null, createCommentThread: () => ({ dispose() {} }),
    dispose() {},
  }) },
  env: { clipboard: { writeText: async () => {} }, remoteName: "dev-container" },
};

const registered = new Map();

// Hand the stub to `require("vscode")`, which does not exist outside the editor.
const realResolve = Module._resolveFilename;
Module._resolveFilename = function (request, ...rest) {
  if (request === "vscode") return "vscode";
  return realResolve.call(this, request, ...rest);
};
require.cache.vscode = { id: "vscode", filename: "vscode", loaded: true, exports: vscode };

const ext = require(path.resolve(__dirname, "vscode-extension/extension.js"));

const fail = [];
try {
  ext.activate({ subscriptions: [] });
} catch (e) {
  fail.push(`activate() threw: ${e.message}`);
}

console.log(`  registered ${registered.size} commands`);

(async () => {
  for (const [id, fn] of registered) {
    try {
      await fn();
    } catch (e) {
      // A ReferenceError means a name is used that was never defined --
      // exactly the class of bug this file exists for. Anything else is
      // usually the stub being thin, so report it but do not fail on it.
      const hard = e instanceof ReferenceError || e instanceof TypeError
                   && /is not a function/.test(e.message);
      (hard ? fail : []).push(`${id}: ${e.constructor.name}: ${e.message}`);
      if (!hard) console.log(`  (soft) ${id}: ${e.message}`);
    }
  }
  // The picker must mark the ledger bound to the live conversation. This
  // escaped twice: findLedgers simply never read the session line, so every
  // row read "not bound to a conversation" and the label was dead code.
  if (process.env.TEST_WS) {
    const items = calls.lastItems || [];
    const marked = items.filter((i) => /this conversation/.test(i.description || ""));
    if (!items.length) {
      fail.push("picker offered no ledgers -- fixture not found?");
    } else if (marked.length !== 1) {
      fail.push(`picker marked ${marked.length} ledgers as "this conversation", `
                + `expected exactly 1 (of ${items.length}): `
                + items.map((i) => `${i.label}=${i.description}`).join(" | "));
    } else {
      console.log(`  picker marked "${marked[0].label}" as this conversation`);
    }

    // The slug alone never said which Claude Code tab a ledger belonged to,
    // which is the whole reason two ledgers on one conversation went unseen.
    const named = items.filter((i) => /Architect: WaveForm/.test(i.detail || ""));
    if (named.length !== 1) {
      fail.push(`expected 1 row to name the conversation, got ${named.length}: `
                + items.map((i) => `${i.label}[${i.detail}]`).join(" | "));
    } else if (!/last active 2h ago/.test(named[0].detail)) {
      fail.push(`row should date from the transcript, not ledger.md mtime: ${named[0].detail}`);
    } else if (/Form schema import/.test(named[0].detail)) {
      fail.push(`ai-title beat custom-title: ${named[0].detail}`);
    } else {
      console.log(`  picker rows name the conversation: "${named[0].detail}"`);
    }

    const warned = items.filter((i) => /another ledger claims/.test(i.detail || ""));
    if (warned.length !== 2) {
      fail.push(`expected both duplicate rows flagged, got ${warned.length}`);
    } else {
      console.log("  picker flags the two ledgers sharing one conversation");
    }

    const unbound = items.filter((i) => /not bound to a conversation/.test(i.detail || ""));
    if (unbound.length !== 1) {
      fail.push(`expected 1 unbound row, got ${unbound.length}`);
    }
  }

  FIX.cleanup();
  if (fail.length) {
    console.error("FAIL");
    fail.forEach((f) => console.error("  - " + f));
    process.exit(1);
  }
  console.log(`  every command ran without a ReferenceError`);
})();
