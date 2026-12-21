// Drive the REAL runtime shim's write side (live pages slice 3, step 5) against a fake fetch,
// parent window and DOM: the queue (one batch at a time, 32 deep), `if_version` filled at send
// time, the local view (confirmed cache plus pending batches) for documents and queries,
// rollback, the error codes, the timeout retry, and which messages are believed.
import fs from "node:fs";
const src = fs.readFileSync(process.argv[2], "utf8");

let fails = 0, passes = 0;
const ok = (c, m) => { c ? passes++ : (fails++, console.log("FAIL: " + m)); if (c) console.log("ok   " + m); };
const tick = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r)); };
const G = "https://gallery.example";

async function build({ docs = {}, write = true } = {}) {
  const calls = [], sent = [], live = [], listeners = {};
  const store = { ...docs };
  const parent = { postMessage: (m, o) => sent.push({ m, o }) };
  const res = (j, status = 200) => Promise.resolve({ ok: status < 400, status, headers: { get: () => null }, json: () => Promise.resolve(j) });
  const fetchFn = (url, opts) => {
    calls.push(url);
    if (url.startsWith("/_db/live")) return new Promise((resolve, reject) => {
      live.push(resolve); opts.signal.addEventListener("abort", () => reject(new Error("abort"))); });
    const u = new URL(url, "http://x");
    if (u.pathname === "/_db/doc") {
      const d = store[u.searchParams.get("path")];
      return res(d ? { exists: true, path: u.searchParams.get("path"), data: d.data, version: d.version, cursor: 1, rv: 1 }
                   : { exists: false, path: u.searchParams.get("path"), cursor: 1, rv: 1 });
    }
    if (u.pathname === "/_db/query") {
      const c = u.searchParams.get("c");
      const items = Object.keys(store).filter((p) => p.split("/").slice(0, -1).join("/") === c)
        .sort().map((p) => ({ path: p, data: store[p].data, version: store[p].version }));
      return res({ items, cursor: 1, rv: 1 });
    }
    return res({}, 404);
  };
  const doc = { hidden: false, addEventListener() {} };
  const win = {};
  // The 15 s write timeout is 40 ms here.
  const timer = (f, ms) => setTimeout(f, ms === 15000 ? 40 : ms);
  new Function("document", "window", "parent", "fetch", "addEventListener", "removeEventListener", "setTimeout", "C", src)(
    doc, win, parent, fetchFn, (t, f) => (listeners[t] ||= []).push(f), () => {}, timer,
    { t: "tok", g: G, user: { id: "u1", owner: false, write } });
  const db = await win.runtime.use("db");
  const reply = async (id, status, body, { source = parent, origin = G } = {}) => {
    (listeners.message || []).forEach((f) => f({ source, origin, data: { type: "artifact-db-result", id, status, body } }));
    await tick();
  };
  const writes = () => sent.filter((s) => s.m.type === "artifact-db-write");
  return { db, win, sent, writes, reply, calls, store, live, parent };
}
const code = async (p) => { try { await p; return null; } catch (e) { return e; } };

// 1. a set shows at once as pending, and settles on the result; the next write follows its version
{
  const t = await build();
  const seen = [];
  t.db.doc("n/a").onSnapshot((s) => seen.push([s.exists, s.exists ? s.data().t : null, s.metadata.hasPendingWrites]));
  await tick();
  ok(seen.length === 1 && seen[0][0] === false, "first snapshot: absent");
  const p1 = t.db.doc("n/a").set({ t: "one" });
  ok(seen.length === 2 && seen[1][0] === true && seen[1][1] === "one" && seen[1][2] === true,
     "a set fires the listener at once with hasPendingWrites true");
  await tick();
  const w = t.writes()[0];
  ok(w && w.o === G && w.m.ops.length === 1 && w.m.ops[0].op === "set" && w.m.ops[0].path === "n/a"
     && !("if_version" in w.m.ops[0]), "posted to the parent at the gallery origin; absent: no if_version");
  ok(/^[A-Za-z0-9_-]{8,64}$/.test(w.m.key), "an idempotency key of the relay's safe pattern");
  await t.reply(w.m.id, 200, { results: [{ op: 0, path: "n/a", changed: true, deleted: false, version: 1 }], seq: 5 });
  await p1;
  ok(seen.length === 3 && seen[2][2] === false && seen[2][1] === "one", "the result settles: pending false, data kept");
  const p2 = t.db.doc("n/a").set({ t: "two" });
  await tick();
  ok(t.writes()[1].m.ops[0].if_version === 1, "the next write carries the version the last result confirmed");
  await t.reply(t.writes()[1].m.id, 200, { results: [{ path: "n/a", version: 2, deleted: false, changed: true }], seq: 6 });
  await p2;
}
// 2. an uncached path is read first, for its version
{
  const t = await build({ docs: { "n/b": { data: { t: "old" }, version: 7 } } });
  const p = t.db.doc("n/b").update({ extra: 1 });
  await tick();
  ok(t.calls.some((u) => u.startsWith("/_db/doc?path=n%2Fb")), "reads the document first");
  const w = t.writes()[0];
  ok(w.m.ops[0].op === "update" && w.m.ops[0].if_version === 7, "then sends if_version from that read");
  await t.reply(w.m.id, 200, { results: [{ path: "n/b", version: 8 }], seq: 1 });
  await p;
}
// 3. a refusal rolls back and rejects with invalid_argument / level
{
  const t = await build({ docs: { "n/a": { data: { t: "keep" }, version: 1 } } });
  const seen = [];
  t.db.doc("n/a").onSnapshot((s) => seen.push([s.data().t, s.metadata.hasPendingWrites]));
  await tick();
  const p = code(t.db.doc("n/a").set({ t: "nope" }));
  await tick();
  ok(seen.at(-1)[0] === "nope" && seen.at(-1)[1] === true, "optimistic view first");
  const before = t.calls.filter((u) => u.startsWith("/_db/doc")).length;
  await t.reply(t.writes()[0].m.id, 403, { code: "forbidden", op: 0, path: "n/a", detail: "SERVER TEXT" });
  const e = await p;
  ok(e && e.code === "invalid_argument" && e.reason === "level", "rejects invalid_argument with reason level");
  ok(e.message === "invalid_argument" && !JSON.stringify(e).includes("SERVER TEXT"), "no server text in the error");
  ok(seen.at(-1)[0] === "keep" && seen.at(-1)[1] === false, "the listener is rolled back to the confirmed data");
  ok(t.calls.filter((u) => u.startsWith("/_db/doc")).length > before, "and the path is refetched");
}
// 4. the other codes
{
  const cases = [[409, { code: "conflict", current_version: 9 }, "aborted"], [404, { code: "missing", op: 0 }, "not_found"],
    [404, { detail: "no such page" }, "revoked"], [401, {}, "revoked"], [429, { code: "resource_exhausted" }, "resource_exhausted"],
    [413, { code: "doc_too_large" }, "invalid_argument", "too_large"], [413, { code: "batch_too_large" }, "invalid_argument", "too_large"],
    [413, { code: "page_full" }, "resource_exhausted"], [413, { code: "too_many_docs" }, "resource_exhausted"], [422, { code: "secret_in_data" }, "invalid_argument", "secret"],
    [422, { code: "bad_ops" }, "invalid_argument", "ops"], [503, {}, "unavailable"]];
  for (const [status, body, c, reason] of cases) {
    const t = await build();
    const p = code(t.db.doc("n/x").set({ a: 1 }));
    await tick();
    await t.reply(t.writes()[0].m.id, status, body);
    const e = await p;
    ok(e && e.code === c && e.reason === reason && (c !== "aborted" || e.currentVersion === 9), `${status} ${JSON.stringify(body)} -> ${c}${reason ? "/" + reason : ""}`);
  }
}
// 5. one batch at a time, 32 deep, the rest resource_exhausted
{
  const t = await build();
  const ps = [];
  for (let i = 0; i < 34; i++) ps.push(code(t.db.doc("n/q" + i).set({ i })));
  await tick();
  ok(t.writes().length === 1, "only the first batch is sent while it is unanswered");
  const rejected = (await Promise.race([Promise.all(ps.slice(32)), tick().then(() => null)]));
  ok(rejected && rejected.every((e) => e && e.code === "resource_exhausted"), "the 33rd and 34th write reject resource_exhausted");
  await t.reply(t.writes()[0].m.id, 200, { results: [{ path: "n/q0", version: 1 }], seq: 1 });
  ok(t.writes().length === 2 && t.writes()[1].m.ops[0].path === "n/q1", "the next is sent only after the result");
}
// 6. timeout: one retry with the same key, then unavailable
{
  const t = await build();
  const p = code(t.db.doc("n/t").set({ a: 1 }));
  await new Promise((r) => setTimeout(r, 200));
  const ws = t.writes();
  ok(ws.length === 2 && ws[0].m.key === ws[1].m.key && ws[0].m.id !== ws[1].m.id, "retried once with the same key");
  const e = await p;
  ok(e && e.code === "unavailable", "then rejects unavailable");
}
// 6b. a relay that failed (status 0) is retried once with the same key
{
  const t = await build();
  const p = code(t.db.doc("n/f").set({ a: 1 }));
  await tick();
  await t.reply(t.writes()[0].m.id, 0, null);
  await tick();
  const ws = t.writes();
  ok(ws.length === 2 && ws[0].m.key === ws[1].m.key, "status 0 is retried once with the same key");
  await t.reply(ws[1].m.id, 200, { results: [{ path: "n/f", version: 1 }] });
  ok((await p) === null, "and the retry's answer settles it");
  const t2 = await build();
  const p2 = code(t2.db.doc("n/g").set({ a: 1 }));
  await tick();
  await t2.reply(t2.writes()[0].m.id, 0, null);
  await tick();
  await t2.reply(t2.writes()[1].m.id, 0, null);
  const e2 = await p2;
  ok(e2 && e2.code === "unavailable" && t2.writes().length === 2, "status 0 twice is unavailable");
}
// 6c. a result for a lower version never rolls the cache back
{
  const t = await build({ docs: { "n/v": { data: { t: "v4" }, version: 4 } } });
  const seen = [];
  t.db.doc("n/v").onSnapshot((s) => seen.push(s.data().t));
  await tick();
  const p = t.db.doc("n/v").set({ t: "mine" });
  await tick();
  t.live.shift()({ ok: true, status: 200, headers: { get: () => null }, json: () => Promise.resolve({ cursor: 3, changes: [{ path: "n/v", version: 6, exists: true, data: { t: "theirs" } }] }) });
  await tick();
  await t.reply(t.writes()[0].m.id, 200, { results: [{ path: "n/v", version: 5 }] });
  await p;
  await tick();
  ok(seen.at(-1) === "theirs", "a newer version cached before the answer is kept: the final snapshot is v6");
}
// 7. results are believed only from the parent at the gallery origin, by id
{
  const t = await build();
  let done = false;
  const p = t.db.doc("n/s").set({ a: 1 }).then(() => { done = true; });
  await tick();
  const id = t.writes()[0].m.id;
  const ok_ = { results: [{ path: "n/s", version: 1 }] };
  await t.reply(id, 200, ok_, { source: {} });
  await t.reply(id, 200, ok_, { origin: "https://evil.example" });
  await t.reply("other", 200, ok_);
  ok(!done, "a result from another source, another origin or another id is ignored");
  await t.reply(id, 200, ok_);
  await p;
  ok(done, "the right one settles it");
}
// 8. add, auto-ids, batch, merge, deleteField
{
  const t = await build();
  const ref = t.db.collection("posts").doc();
  ok(/^[A-Za-z0-9]{20}$/.test(ref.id) && ref.path === "posts/" + ref.id, "collection.doc() is a 20-char auto-id ref");
  const p = t.db.collection("posts").add({ a: 1 });
  await tick();
  const op = t.writes()[0].m.ops[0];
  ok(op.op === "set" && /^posts\/[A-Za-z0-9]{20}$/.test(op.path) && !("if_version" in op), "add is a set of a new id, that must not exist");
  ok(!t.calls.some((u) => u.startsWith("/_db/doc")), "and reads nothing first");
  await t.reply(t.writes()[0].m.id, 200, { results: [{ path: op.path, version: 1 }] });
  ok((await p).path === op.path, "add resolves with the new ref");
  ok(JSON.stringify(t.db.deleteField()) === '{"__delete__":true}', "deleteField is the server's marker");
  const q = t.db.doc("n/m").set({ a: t.db.deleteField(), b: 2 }, { merge: true });
  await tick();
  const m = t.writes()[1].m.ops[0];
  ok(m.op === "merge" && m.data.a.__delete__ === true, "set with merge sends a merge, marker intact");
  await t.reply(t.writes()[1].m.id, 200, { results: [{ path: "n/m", version: 1 }] });
  await q;
  const b = t.db.batch();
  for (let i = 0; i < 21; i++) b.set(t.db.doc("n/b" + i), { i });
  const e = await code(b.commit());
  ok(e && e.code === "invalid_argument" && e.reason === "ops", "a batch of more than 20 ops rejects invalid_argument/ops");
  const b2 = t.db.batch().set(t.db.doc("n/c1"), { a: 1 }).delete(t.db.doc("n/c2")).update(t.db.doc("n/c3"), { z: 1 });
  const p2 = b2.commit();
  await tick();
  const ops = t.writes().at(-1).m.ops;
  ok(ops.length === 3 && ops.map((o) => o.op).join() === "set,delete,update", "db.batch().commit() sends all its ops as one message");
  await t.reply(t.writes().at(-1).m.id, 200, { results: [] });
  await p2;
}
// 9. a query listener is patched locally (filter and order), rolled back on failure
{
  const t = await build({ docs: { "n/a": { data: { s: 1 }, version: 1 }, "n/b": { data: { s: 5 }, version: 1 } } });
  const seen = [];
  t.db.collection("n").where("s", ">", 2).orderBy("s", "desc").onSnapshot((s) => seen.push([s.docs.map((d) => d.id).join(), s.metadata.hasPendingWrites]));
  await tick();
  ok(seen.at(-1)[0] === "b", "initial query result");
  const p = code(t.db.doc("n/c").set({ s: 9 }));
  const p2 = code(t.db.doc("n/a").set({ s: 3 }));
  await tick();
  ok(seen.at(-1)[0] === "c,b,a" && seen.at(-1)[1] === true, "pending sets enter the result in order, flagged pending");
  await t.reply(t.writes()[0].m.id, 403, { code: "forbidden" });
  await p;
  ok(seen.at(-1)[0] === "b,a", "the failed batch drops out; the other stays pending");
}
// 10. a live change at or below the cached version is ignored
{
  const t = await build({ docs: { "n/a": { data: { t: "x" }, version: 1 } } });
  const seen = [];
  t.db.doc("n/a").onSnapshot((s) => seen.push(s.data().t));
  await tick();
  const p = t.db.doc("n/a").set({ t: "mine" });
  await tick();
  await t.reply(t.writes()[0].m.id, 200, { results: [{ path: "n/a", version: 2 }] });
  await p;
  const n = seen.length;
  t.live.shift()({ ok: true, status: 200, headers: { get: () => null }, json: () => Promise.resolve({ cursor: 3, changes: [{ path: "n/a", version: 2, exists: true, data: { t: "stale" } }] }) });
  await tick();
  ok(seen.length === n && seen.at(-1) === "mine", "a live change at the cached version is ignored");
  t.live.shift()({ ok: true, status: 200, headers: { get: () => null }, json: () => Promise.resolve({ cursor: 4, changes: [{ path: "n/a", version: 3, exists: true, data: { t: "newer" } }] }) });
  await tick();
  ok(seen.at(-1) === "newer", "a newer one is applied");
}
// 11. canEdit and can("data.write")
{
  const t = await build({ write: true });
  const u = await t.win.runtime.use("user");
  ok(u.canEdit() === true && u.can("data.write") === true && u.can("other") === false, "write true: canEdit and can('data.write')");
  const n = await build({ write: false });
  const v = await n.win.runtime.use("user");
  ok(v.canEdit() === false && v.can("data.write") === false, "write false: neither");
}
console.log(`${passes} passed, ${fails} failed`);
process.exit(fails ? 1 : 0);
