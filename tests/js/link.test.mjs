// Drive the REAL link-host script (`/l.js`) against a fake `location`, `history`, `sessionStorage`,
// DOM and fetch: how it takes the token (fragment first, else sessionStorage keyed by page id),
// when it keeps it (only after a pass worked), when it forgets it (any 404 of the pass or the
// batch), that it never writes it back to the address, never touches localStorage, marks a
// renewal, and that its reframe counter resets once a frame loads.
import fs from "node:fs";
const src = fs.readFileSync(process.argv[2], "utf8");

let fails = 0, passes = 0;
const ok = (c, m) => { c ? passes++ : (fails++, console.log("FAIL: " + m)); if (c) console.log("ok   " + m); };
const tick = async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setImmediate(r)); };
const ID = "a".repeat(26), KEY = "ream-link:" + ID;
const TOKEN = "T".repeat(24), OTHER = "O".repeat(24);
const FRAME = "https://" + ID + ".tenfourty.com/p/x/";

function run({ hash = "", stored = null, answers = [] }) {
  const store = new Map(); if (stored !== null) store.set(KEY, stored);
  const calls = [], posted = [], replaced = [], listeners = {};
  let n = 0;
  const win = { contentWindow: { postMessage: (m, o) => posted.push([m, o]) } };
  const iframe = Object.assign(win, { style: {}, setAttribute() {} });
  const el = () => ({ style: {}, appendChild() {}, set textContent(v) {} });
  const body = { style: {}, appendChild() {}, set textContent(v) { this.text = v; } };
  const g = {
    location: { pathname: "/l/" + ID, hash: hash ? "#" + hash : "" },
    history: { replaceState: (a, b, url) => replaced.push(url) },
    sessionStorage: {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k),
    },
    get localStorage() { throw new Error("localStorage touched"); },
    document: { body, createElement: (t) => (t === "iframe" ? iframe : el()) },
    URL, Date, JSON, Array, RegExp, Promise, Object, Math,
    fetch: (url, opts) => {
      calls.push({ url, headers: opts.headers });
      const a = answers[Math.min(n++, answers.length - 1)] || { status: 404 };
      return Promise.resolve({ ok: a.status === 200, status: a.status,
        json: () => Promise.resolve(a.body || null) });
    },
    addEventListener: (t, f) => { listeners[t] = f; },
  };
  g.window = g;
  new Function("window", "location", "history", "document", "localStorage", "sessionStorage",
    "URL", "Date", "JSON", "Array", "RegExp", "Promise", "Object", "Math", src)(
    g, g.location, g.history, g.document, undefined, g.sessionStorage,
    URL, Date, JSON, Array, RegExp, Promise, Object, Math);
  const send = (data) => listeners.message({ source: iframe.contentWindow, origin: "https://" + ID + ".tenfourty.com", data });
  return { store, calls, posted, replaced, body, send, iframe, g, listeners };
}
const PASS = { status: 200, body: { frame: FRAME, pass: "p1", level: "interact" } };

// fragment first; stored after a good pass; the address is cleared and not written back
let r = run({ hash: TOKEN, answers: [PASS] });
await tick();
ok(r.calls[0].headers["X-Ream-Link"] === TOKEN, "the fragment token is sent in the header");
ok(r.store.get(KEY) === TOKEN, "the token is stored after a successful pass");
ok(r.replaced.length === 1 && r.replaced[0] === "/l/" + ID, "the address is cleared to the bare path, never the token");

// a reload: no fragment, the stored token is used
r = run({ stored: TOKEN, answers: [PASS] });
await tick();
ok(r.calls.length === 1 && r.calls[0].headers["X-Ream-Link"] === TOKEN, "no fragment: the stored token is used");
ok(!r.calls[0].headers["X-Ream-Renew"], "a first pass is not marked a renewal");

// the fragment wins over the stored one
r = run({ hash: OTHER, stored: TOKEN, answers: [PASS] });
await tick();
ok(r.calls[0].headers["X-Ream-Link"] === OTHER, "the fragment wins over the stored token");

// nothing anywhere: no request at all
r = run({ answers: [PASS] });
await tick();
ok(r.calls.length === 0, "no fragment and nothing stored: no request");

// a stored value that is not token-shaped is ignored
r = run({ stored: "<script>", answers: [PASS] });
await tick();
ok(r.calls.length === 0, "a malformed stored value is never sent");

// a 404 forgets it; a failed fragment token is not stored
r = run({ hash: TOKEN, answers: [{ status: 404 }] });
await tick();
ok(!r.store.has(KEY), "a 404 pass stores nothing");
r = run({ stored: TOKEN, answers: [{ status: 404 }] });
await tick();
ok(!r.store.has(KEY), "a 404 pass deletes the stored token");
r = run({ stored: TOKEN, answers: [{ status: 500 }] });
await tick();
ok(r.store.get(KEY) === TOKEN, "a 500 does not delete the stored token");

// a renewal is marked; a 404 batch forgets the token
r = run({ stored: TOKEN, answers: [PASS, PASS, { status: 404 }] });
await tick();
r.send({ type: "artifact-view-renew" });
await tick();
ok(r.calls[1].headers["X-Ream-Renew"] === "1", "a renewal pass carries the renew flag");
r.send({ type: "artifact-db-write", id: "w1", ops: [], key: "k".repeat(12) });
await tick();
ok(r.calls[2].url === "/l/" + ID + "/db/batch" && !r.store.has(KEY), "a 404 batch deletes the stored token");

// the reframe counter is a loop stop only: a frame that loads resets it
r = run({ stored: TOKEN, answers: [PASS] });
await tick();
for (let round = 0; round < 3; round++) {
  for (let i = 0; i < 3; i++) { r.send({ type: "artifact-expired" }); await tick(); }
  r.send({ type: "artifact-state" });
}
ok(r.calls.length === 1 + 9, "after each loaded frame the next expiries are served again (10 passes)");
r = run({ stored: TOKEN, answers: [PASS] });
await tick();
for (let i = 0; i < 6; i++) { r.send({ type: "artifact-expired" }); await tick(); }
ok(r.calls.length === 1 + 3, "with no frame ever loading, reframes stop at 3");
ok(r.calls.slice(1).every((c) => c.headers["X-Ream-Renew"] === "1"), "a reframe is marked a renewal too");

// the part after # is the secret here: the frame never gets it, nor anything put there later
for (const hash of [TOKEN, "tab/one"]) {
  r = run({ hash, stored: TOKEN, answers: [PASS] });
  await tick();
  ok(r.iframe.src === FRAME, "the frame's address has no part after #: " + hash);
  r.g.location.hash = "#tab/two";
  if (r.listeners.hashchange) r.listeners.hashchange({});
  await tick();
  ok(r.iframe.src === FRAME, "nor after the address changes");
  r.send({ type: "artifact-expired" });
  await tick();
  ok(r.calls.length === 2 && r.iframe.src === FRAME, "nor when the frame is opened again");
  ok(!JSON.stringify(r.posted).includes(hash), "nor in a message");
}

console.log(`${passes} passed, ${fails} failed`);
process.exit(fails ? 1 : 0);
