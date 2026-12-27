// Drive the REAL /live.js (the page's ONE held read, on its version and its comments
// together: /a/{id}/live) against a minimal fake DOM: when it asks, when it does not,
// what it does with an answer. 9 Nov 2026: comments the agent added never reached an
// open page; 1 Dec 2026: two held reads per tab filled the proxy's HTTP/1.1 connections,
// so there is one, and none while the tab is hidden. The cases that matter are the
// renewal ones -- an answer, a quiet hold, an error, a hidden tab -- because a loop
// that quietly stops is the bug this replaces.
import fs from "node:fs";
const src = fs.readFileSync(process.argv[2], "utf8");

let fails = 0, passes = 0;
const ok = (c, m) => { c ? passes++ : (fails++, console.log("FAIL: " + m)); if (c) console.log("ok   " + m); };
const tick = () => new Promise((r) => setImmediate(r));

function el(tag, cls = "") {
  return { tag, className: cls, nodeType: 1, children: [], attrs: {}, parentNode: null, textContent: "", id: "",
    classList: { add() {}, remove() {} },
    setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
    querySelector() { return null; }, querySelectorAll() { return []; },
    insertBefore(c, ref) { c.parentNode = this; const i = ref ? this.children.indexOf(ref) : -1;
      if (i < 0) this.children.push(c); else this.children.splice(i, 0, c); },
    removeChild(c) { this.children = this.children.filter((x) => x !== c); c.parentNode = null; },
    appendChild(c) { this.insertBefore(c, null); } };
}

function build({ hidden = false, search = "", version = "3", comments = true } = {}) {
  const calls = [], pending = [], timers = [], events = [], docOn = {}, body = { children: [],
    appendChild(c) { c.parentNode = body; body.children.push(c); },
    removeChild(c) { body.children = body.children.filter((x) => x !== c); c.parentNode = null; } };
  const reloads = { n: 0 };
  const P = el("aside", "cpanel"); P.id = "comments";
  const head = el("div", "chead"), form = el("div", "cfoot"); form.id = "cwhole";
  P.children.push(head, form); head.parentNode = form.parentNode = P;
  const mk = el("script"); mk.id = "artifact-marks";
  const sheet = el("div"); sheet.attrs["data-csig"] = "s1"; sheet.attrs["data-version"] = version;
  const doc = {
    get hidden() { return hidden; }, activeElement: null,
    getElementById: (id) => (id === "comments" ? (comments ? P : null) : id === "artifact-marks" ? mk : id === "artifact-sheet" ? sheet : null),
    body, querySelector: () => null, querySelectorAll: () => [],
    createElement: (t) => {
      if (t !== "template") { const e = el(t); e.addEventListener = (n, fn) => { (e._on ||= {})[n] = fn; }; return e; }
      const tpl = el("template");
      Object.defineProperty(tpl, "innerHTML", { set(v) {
        const aside = el("aside"); const pane = el("div", "cpane"); pane.textContent = v; aside.children.push(pane);
        tpl.content = { firstElementChild: aside }; } });
      return tpl;
    },
    addEventListener: (t, fn) => (docOn[t] ||= []).push(fn),
    dispatchEvent: (e) => events.push(e),
  };
  const win = {
    AbortController,
    // Every fetch is one held request; an abort rejects it as a real fetch does.
    fetch(url, opts) {
      calls.push(url);
      return new Promise((resolve, reject) => {
        const r = { url, signal: opts && opts.signal,
          resolve: (p, okFlag = true) => resolve({ ok: okFlag, json: () => Promise.resolve(p) }), reject };
        if (r.signal) r.signal.addEventListener("abort", () => reject(new Error("aborted")));
        pending.push(r); }); },
    addEventListener() {},
  };
  const loc = { pathname: "/a/abc", search, reload() { reloads.n++; } };
  new Function("document", "window", "location", "setTimeout", "clearTimeout", "CustomEvent", "encodeURIComponent", "Date", "Math",
    "Array", "Object", "JSON", src)(
    doc, win, loc, (fn, ms) => { const t = { fn, ms }; timers.push(t); return t; }, () => {},
    class { constructor(n, o) { this.type = n; this.detail = o && o.detail; } }, encodeURIComponent, Date, Math, Array, Object, JSON);
  return { calls, pending, reloads, body, timers, events, P, mk, docOn,
    vshow: () => body.children.find((c) => c.className === "newer"),
    vpress: async (label) => { const b = body.children.find((c) => c.className === "newer").children.find((c) => c.textContent === label); b._on.click(); await tick(); },
    answer: async (p, okFlag = true) => { pending[pending.length - 1].resolve(p, okFlag); await tick(); await tick(); },
    fail: async () => { pending[pending.length - 1].reject(new Error("net")); await tick(); await tick(); },
    reveal: async () => { hidden = false; (docOn.visibilitychange || []).forEach((f) => f()); await tick(); },
    hide: async () => { hidden = true; (docOn.visibilitychange || []).forEach((f) => f()); await tick(); await tick(); } };
}

// 1. it asks ONCE, holding, about the version and the signature the page was drawn from
{
  const g = build();
  ok(g.calls.length === 1 && g.calls[0] === "/a/abc/live?since=3&wait=25&csig=s1",
     "asks once on load, holding, about the version and signature it was drawn from: " + g.calls[0]);
}
// 2. a change: the panel is swapped, the marks go out as an event, the next ask uses the new signature
{
  const g = build();
  await g.answer({ n: 3, sig: "s2", panel: "<aside>NEW</aside>", open: 2, marks: [{ id: "m1" }] });
  ok(g.P.children.some((c) => c.className === "cpane" && c.textContent.indexOf("NEW") >= 0), "the new lists are in the panel");
  ok(g.P.children.indexOf(g.P.children.find((c) => c.id === "cwhole")) === g.P.children.length - 1,
     "the foot with the new-comment form is kept, still last");
  ok(g.events.length === 1 && g.events[0].type === "ream-marks" && g.events[0].detail[0].id === "m1",
     "the marks are handed on for the frame");
  ok(g.mk.textContent === JSON.stringify([{ id: "m1" }]), "the marks block holds the new marks");
  ok(!g.vshow(), "a comments change at the same version offers no new version");
  g.timers[g.timers.length - 1].fn();
  ok(g.calls.length === 2 && g.calls[1] === "/a/abc/live?since=3&wait=25&csig=s2", "and it asks again about the new signature: " + g.calls[1]);
}
// 3. nothing new: renewed, after a pause only if it came straight back
{
  const g = build();
  await g.answer({ n: 3, same: true, sig: "s1" });
  ok(g.events.length === 0, "an unchanged answer touches nothing");
  ok(g.timers.length === 1 && g.timers[0].ms === 5000, "a hold that came straight back is renewed after a pause, not at once");
}
// 4. an error is retried with a backoff, and the loop survives it
{
  const g = build();
  await g.fail();
  ok(g.timers.length === 1 && g.timers[0].ms === 5000, "a dropped read is retried after 5 s");
  g.timers[0].fn();
  ok(g.calls.length === 2, "and the second ask goes out");
  await g.answer(null, false);
  ok(g.timers.length === 2 && g.timers[1].ms === 10000, "a non-200 backs off further");
}
// 5. a tab that starts hidden asks nothing, and asks ONCE, not holding, the moment it is shown
{
  const g = build({ hidden: true });
  ok(g.calls.length === 0, "a tab nobody is looking at asks nothing");
  await g.reveal();
  ok(g.calls.length === 1 && g.calls[0] === "/a/abc/live?since=3&wait=0&csig=s1",
     "and asks at once, without waiting, about what it last drew when shown: " + g.calls[0]);
  await g.answer({ n: 3, same: true, sig: "s1" });
  ok(g.timers.length === 1 && g.timers[0].ms === 0, "the quick answer is followed by the next ask at once");
  g.timers[0].fn();
  ok(g.calls.length === 2 && g.calls[1] === "/a/abc/live?since=3&wait=25&csig=s1", "which is the held read again: " + g.calls[1]);
}
// 6. the all-pages scope is kept
{
  const g = build({ search: "?comments=all" });
  ok(g.calls[0] === "/a/abc/live?since=3&wait=25&csig=s1&comments=all", "the scope he chose rides on the ask: " + g.calls[0]);
}

// 6b. and so is the older lot he paged to, or the first refresh would put the newest back
{
  const g = build({ search: "?comments=all&older=2026-12-01T10%3A00%3A00%2B00%3A00%7Cabc" });
  ok(g.calls[0].endsWith("&comments=all&older=2026-12-01T10%3A00%3A00%2B00%3A00%7Cabc"), "the older lot is asked for again: " + g.calls[0]);
}

// 7. the card over a mark asks for the panel now (it settled or reopened a thread): answered at once, not held
{
  const g = build();
  const ev = { detail: { handled: false } };
  (g.docOn["ream-refresh"] || []).forEach((f) => f(ev));
  ok(ev.detail.handled === true, "the refresh request is marked handled, so the card does not reload the page");
  ok(g.calls.length === 2 && g.calls[1] === "/a/abc/comments-live?since=&wait=0", "it reads the panel now, without holding: " + g.calls[1]);
  await g.answer({ sig: "s9", panel: "<aside>SETTLED</aside>", open: 1, marks: [{ id: "m2" }] });
  ok(g.events.length === 1 && g.events[0].type === "ream-marks" && g.events[0].detail[0].id === "m2", "the panel is swapped and the marks go out as for any change");
}

// 8. THE VERSION OFFER (runtime bug .99): a newer version is offered, never applied, from the same one read.
{
  const g = build({ version: "3" });
  await g.answer({ n: 4, same: true, sig: "s1" });
  const bar = g.vshow();
  ok(!!bar && bar.children[0].textContent.indexOf("newer version") >= 0, "a 200 with a newer version (n > told) puts the offer on the page");
  ok(g.reloads.n === 0, "and nothing reloads by itself");
  g.timers[g.timers.length - 1].fn();
  ok(g.calls[1] === "/a/abc/live?since=4&wait=25&csig=s1", "the next ask is about the version it has now been told: " + g.calls[1]);
  await g.vpress("Show it");
  ok(g.reloads.n === 1, "Show it is what reloads");
}
{
  const g = build({ version: "3" });
  await g.answer({ n: 4, same: true, sig: "s1" });
  await g.vpress("Not now");
  ok(!g.vshow(), "Not now takes the bar away");
  g.timers[g.timers.length - 1].fn();
  await g.answer({ n: 4, same: true, sig: "s1" });
  ok(!g.vshow(), "and the same version never asks twice");
  g.timers[g.timers.length - 1].fn();
  await g.answer({ n: 5, same: true, sig: "s1" });
  ok(!!g.vshow(), "but a newer one still speaks up");
}
{
  const g = build({ version: "3" });
  await g.answer({ n: 2, same: true, sig: "s1" });
  ok(!g.vshow(), "an older or equal n offers nothing");
}
// 9. a 503 backs off and does not ask again at once; the schedule doubles to a cap of 60 s
{
  const g = build({ version: "3" });
  await g.answer(null, false);
  ok(g.calls.length === 1, "a non-200 does not re-request immediately");
  ok(g.timers.length === 1 && g.timers[0].ms === 5000, "it retries after 5 s");
  ok(!g.vshow(), "and says nothing to him");
  g.timers[0].fn();
  ok(g.calls.length === 2, "the retry goes out");
  await g.answer(null, false);
  ok(g.timers[1].ms === 10000, "a second failure waits 10 s");
  for (let i = 0; i < 6; i++) { g.timers[g.timers.length - 1].fn(); await g.answer(null, false); }
  ok(g.timers[g.timers.length - 1].ms === 60000, "capped at 60 s");
}
// 10. a network rejection backs off and retries; the loop never dies
{
  const g = build({ version: "3" });
  await g.fail();
  ok(g.calls.length === 1 && g.timers.length === 1 && g.timers[0].ms === 5000, "a rejected read backs off 5 s, not at once");
  g.timers[0].fn();
  ok(g.calls.length === 2, "and retries");
  await g.answer({ n: 4, same: true, sig: "s1" });
  ok(!!g.vshow(), "and the recovered loop still offers a new version");
}
// 11. hiding the tab ABORTS the read in flight and holds nothing; showing asks once, not holding
{
  const g = build();
  ok(g.pending.length === 1 && g.pending[0].signal && !g.pending[0].signal.aborted, "a held read is in flight, with an abort signal");
  await g.hide();
  ok(g.pending[0].signal.aborted === true, "hiding the tab aborts the held read");
  ok(g.timers.length === 0, "the abort schedules no retry and is not counted as a failure");
  await g.hide();
  ok(g.calls.length === 1, "no fetch goes out while the tab is hidden");
  await g.reveal();
  ok(g.calls.length === 2 && g.calls[1] === "/a/abc/live?since=3&wait=0&csig=s1", "shown again, it asks once with wait=0: " + g.calls[1]);
  await g.answer({ n: 4, same: true, sig: "s1" });
  ok(!!g.vshow(), "and what it learns then is offered (a version published while it was hidden)");
}
{
  // a timer left over from before the tab was hidden does not ask while it is hidden
  const g = build();
  await g.answer({ n: 3, same: true, sig: "s1" });
  const t = g.timers[g.timers.length - 1];
  await g.hide();
  t.fn();
  ok(g.calls.length === 1, "a renewal timer that fires while hidden asks nothing");
}
// 12. a page with no comments panel: the same loop, version only (no csig)
{
  const g = build({ version: "3", comments: false });
  ok(g.calls.length === 1 && g.calls[0] === "/a/abc/live?since=3&wait=25", "no comments panel: one held read, version only, no csig: " + g.calls[0]);
  await g.answer({ n: 4 });
  ok(!!g.vshow(), "and it still offers a newer version");
  ok(g.events.map((e) => e.type + e.detail).join() === "ream-look350", "its place is taken in as it comes, so no later press finds it as news");
  ok(g.timers.length === 1, "no panel is touched, and the loop renews");
  g.timers[0].fn();
  ok(g.calls.length === 2 && g.calls[1] === "/a/abc/live?since=4&wait=25", "the renewal carries no csig either: " + g.calls[1]);
}

console.log(`\n${passes} passed, ${fails} failed`);
process.exit(fails ? 1 : 0);
