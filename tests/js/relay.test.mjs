// Drive the REAL gallery script's write relay (live pages slice 3, step 5) against a minimal fake
// DOM and fetch: it forwards a batch to this page's own /db/batch only for its own live frame on
// its own origin, and answers that frame alone.
import fs from "node:fs";
const src = fs.readFileSync(process.argv[2], "utf8");

let fails = 0, passes = 0;
const ok = (c, m) => { c ? passes++ : (fails++, console.log("FAIL: " + m)); if (c) console.log("ok   " + m); };
const tick = () => new Promise((r) => setImmediate(r));
const ORIGIN = "https://abc.tenfourty.com";

function build({ runtime = "1" } = {}) {
  const fetches = [], posted = [], held = [], listeners = {};
  let hold = false, reply = { status: 200, body: { results: [], seq: 1 } };
  const sheet = { getAttribute: () => null, style: {} };
  // the gallery also says hello to its frame; only results are of interest here
  const win_ = { postMessage: (m, o) => { if (m.type === "artifact-db-result") posted.push([m, o]); } };
  const iframe = { src: ORIGIN + "/p/first/", style: {}, contentWindow: win_,
                   getAttribute: (k) => (k === "data-runtime" ? runtime : null) };
  const doc = {
    hidden: true, body: { appendChild() {}, removeChild() {} },
    getElementById: (id) => (id === "artifact-frame" ? iframe : id === "artifact-sheet" ? sheet : null),
    querySelectorAll: () => [], querySelector: () => null, addEventListener() {},
    createElement: () => ({ style: {}, appendChild() {}, addEventListener() {} }),
  };
  const win = {
    innerWidth: 1280,
    addEventListener: (t, fn) => (listeners[t] ||= []).push(fn),
    fetch(url, opts) {
      fetches.push({ url, opts });
      return new Promise((resolve) => {
        const done = () => resolve({ status: reply.status, json: () => Promise.resolve(reply.body) });
        if (hold) held.push(done); else done();
      });
    },
  };
  new Function("document", "window", "URL", "Map", "Set", "isFinite", "navigator",
               "history", "location", src)(
    doc, win, URL, Map, Set, isFinite, {}, { replaceState() {} },
    { pathname: "/a/abc", search: "", reload() {} });
  const send = async (data, { source = win_, origin = ORIGIN } = {}) => {
    (listeners.message || []).forEach((f) => f({ source, origin, data }));
    await tick(); await tick(); await tick();
  };
  return { fetches, posted, held, send, win_, setHold: (h) => { hold = h; }, setReply: (r) => { reply = r; } };
}
const msg = (o = {}) => ({ type: "artifact-db-write", id: "1", key: "k".repeat(24),
                           ops: [{ op: "set", path: "a/b", data: { x: 1 } }], ...o });

{
  const g = build();
  await g.send(msg());
  const f = g.fetches[0];
  ok(g.fetches.length === 1 && f.url === "/a/abc/db/batch", "forwards to this page's own /db/batch only");
  ok(f.opts.method === "POST" && f.opts.credentials === "same-origin", "POST with same-origin credentials");
  ok(f.opts.headers["Content-Type"] === "application/json" && f.opts.headers["Idempotency-Key"] === "k".repeat(24),
     "JSON content type and the idempotency key");
  ok(f.opts.body === JSON.stringify({ ops: msg().ops }), "the body is exactly {ops}");
  const p = g.posted[0];
  ok(p && p[0].type === "artifact-db-result" && p[0].id === "1" && p[0].status === 200 && p[0].body.seq === 1,
     "answers {type,id,status,body}");
  ok(p[1] === ORIGIN, "to the frame's content origin, never '*'");
}
{
  const g = build();
  await g.send(msg(), { source: {} });
  await g.send(msg(), { origin: "https://evil.example" });
  ok(g.fetches.length === 0 && g.posted.length === 0, "another window or origin is ignored");
}
{
  const g = build({ runtime: null });
  await g.send(msg());
  ok(g.fetches.length === 0, "a frame not marked data-runtime=1 is ignored");
}
{
  const g = build();
  await g.send(msg({ id: 7 }));
  await g.send(msg({ id: "x".repeat(33) }));
  await g.send(msg({ ops: "no" }));
  await g.send(msg({ ops: undefined }));
  await g.send(msg({ key: "short" }));
  await g.send(msg({ key: "bad key with spaces and ./ chars" }));
  await g.send(msg({ key: 5 }));
  ok(g.fetches.length === 0, "a bad id, ops or key is ignored");
}
{
  const g = build();
  await g.send(msg({ url: "https://evil.example/x", path: "/elsewhere", pageId: "other" }));
  ok(g.fetches.length === 1 && g.fetches[0].url === "/a/abc/db/batch", "no field of the message names a URL or a page");
}
{
  const g = build();
  g.setHold(true);
  for (let i = 0; i < 35; i++) await g.send(msg({ id: "r" + i }));
  ok(g.fetches.length === 32, "32 relays in flight, no more fetched");
  const refused = g.posted.filter((p) => p[0].status === 429 && p[0].body.code === "resource_exhausted");
  ok(refused.length === 3 && refused[0][0].id === "r32", "the rest are answered resource_exhausted");
  g.held.splice(0).forEach((d) => d());
  await tick(); await tick(); await tick();
  await g.send(msg({ id: "late" }));
  ok(g.fetches.length === 33, "a finished relay frees its place");
}
{
  const g = build();
  g.setReply({ status: 409, body: { code: "conflict", op: 0, path: "a/b", current_version: 4 } });
  await g.send(msg());
  ok(g.posted[0][0].status === 409 && g.posted[0][0].body.current_version === 4, "a refusal is passed through");
}
console.log(`${passes} passed, ${fails} failed`);
process.exit(fails ? 1 : 0);
