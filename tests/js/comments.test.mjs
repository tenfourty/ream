// Drive the REAL /comments.js against a minimal fake DOM (homelab-ij8.18,
// extended for page review step 1 / homelab-ij8.108): a selection reported by
// the page puts a three-action bar (Comment / Remove this / Looks good) under
// it. Comment fills the composer and opens the drawer, as before; Remove
// this/Looks good set kind and submit the mark on one tap when there is no
// note to add, and leave an in-progress note alone.
import fs from "node:fs";
const src = fs.readFileSync(process.argv[2], "utf8");
// /gallery.js, which runs before it on a page: its guard watches the panel and the writing card.
const gallerySrc = process.argv[3] ? fs.readFileSync(process.argv[3], "utf8") : "";
// /forms.js, whose bar and sheet the same guard watches.
const formsSrc = process.argv[4] ? fs.readFileSync(process.argv[4], "utf8") : "";
// One clock for the scripts, held still by the tests that set Date.now, and a frame drawn at once.
Object.defineProperty(performance, "now", { value: () => Date.now(), configurable: true });
globalThis.requestAnimationFrame = (fn) => { fn(); };
let fails = 0, passes = 0;
const ok = (c, m) => { c ? passes++ : (fails++, console.log("FAIL: " + m)); if (c) console.log("ok   " + m); };

function classes() {
  const set = new Set();
  return { set, add: (c) => set.add(c), remove: (c) => set.delete(c), contains: (c) => set.has(c),
           toggle(c, on) { if (on === undefined) on = !set.has(c); on ? set.add(c) : set.delete(c); return on; } };
}
function matches(n, sel) {
  const m = sel.match(/^(\w+)?(?:\.([\w-]+))?(?:\[name=(\w+)\])?$/);
  if (!m) return false;
  return (!m[1] || n.tag === m[1]) && (!m[2] || String(n.className || "").split(" ").includes(m[2])) && (!m[3] || n.name === m[3]);
}
function text(n) { return (n.textContent || "") + n.children.map(text).join(""); }
function el(tag) {
  return { tag, style: {}, hidden: false, children: [], attrs: {}, on: {}, value: "", textContent: "", dataset: {},
           classList: classes(),
           setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
           replaceChild(n, o) { const i = this.children.indexOf(o); if (i >= 0) this.children[i] = n; n.parentNode = this; o.parentNode = null; },
           contains(n) { while (n) { if (n === this) return true; n = n.parentNode; } return false; },
           appendChild(c) { this.children.push(c); c.parentNode = this; },
           insertBefore(c) { this.children.unshift(c); c.parentNode = this; },
           addEventListener(t, f) { this.on[t] = f; }, focus() { this.focused = true; },
           removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); c.parentNode = null; },
           scrollIntoView() { this.scrolled = true; },
           cloneNode(deep) { const n = el(this.tag);
             for (const k of ["className", "textContent", "name", "type", "value", "action"]) n[k] = this[k];
             n.requestSubmit = () => { n.submits = (n.submits || 0) + 1; };
             n.attrs = { ...this.attrs }; if (deep) this.children.forEach((c) => n.appendChild(c.cloneNode(true))); return n; },
           // "tag", ".cls", "tag.cls" or "input[name=x]", over descendants; "a b": b inside a.
           querySelectorAll(sel) { const out = [], [last, within] = sel.split(" ").reverse();
             const inside = (c) => { for (let p = c.parentNode; p; p = p.parentNode) if (matches(p, within)) return true; return false; };
             (function walk(n) { n.children.forEach((c) => { if (matches(c, last) && (!within || inside(c))) out.push(c); walk(c); }); })(this); return out; },
           querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
           closest(sel) {
             // A tag, or a class (".x"), or a comma list of either.
             const hit = (node) => sel.split(",").map((x) => x.trim()).some((x) =>
               x.startsWith(".") ? node.className === x.slice(1) : node.tag === x.replace(/^\W+/, ""));
             let node = this;
             while (node) { if (hit(node)) return node; node = node.parentNode; }
             return null;
           } };
}
// A fake clock, so the rest and the grace period are measured, not slept.
function clock() {
  let now = 0, id = 0; const due = new Map();
  return { setTimeout: (fn, ms) => { due.set(++id, [now + (ms || 0), fn]); return id; },
           clearTimeout: (k) => { due.delete(k); },
           advance(ms) { const end = now + ms;
             for (;;) { let next = null;
               for (const [k, [t]] of due) if (t <= end && (!next || t < due.get(next)[0])) next = k;
               if (!next) break; const [t, fn] = due.get(next); due.delete(next); now = t; fn(); }
             now = end; } };
}
const TPLS = new Map();
function build({ marks = "[]", fetchImpl = null, noForm = false, stored = undefined, storage = true, hash = "", noPanel = false, threads = [], page = "abc", seed = null, touch = false, offer = true, commentsDefault = null, frameAttr = null, guard = null } = {}) {
  // What the frame is told of the gallery's own state (is commenting offered, what is a card
  // open on) goes in `states`; everything it is asked or given in `framePosts`.
  const framePosts = [], states = [], STATE = ["artifact-comment-mode", "artifact-comment-card"];
  const frameWin = { postMessage: (m, o) => (STATE.includes(m.type) ? states : framePosts).push([m, o]) };
  const frameOn = {};
  const iframe = { src: "https://abc.tenfourty.com/p/x/", contentWindow: frameWin,
                   getAttribute: (k) => (k === "data-frame" ? frameAttr : null),
                   addEventListener: (t, fn) => ((frameOn[t] ||= []).push(fn)),
                   getBoundingClientRect: () => ({ top: 100, left: 20, width: 800, height: 3000 }) };
  // The page embeds its open marks as JSON (null: the page has no such block),
  // and renders an empty, hidden line the shim's report fills.
  const marksEl = marks === null ? null : { textContent: marks };
  const unplacedEl = el("p"); unplacedEl.hidden = true;
  const body = el("input"); body.name = "body";
  const form = el("form"); form.className = "cnew";
  form.appendChild(body); form.appendChild(el("button"));
  form.submits = 0;
  form.requestSubmit = () => { form.submits++; };
  form.querySelector = (q) => {
    if (q === "[name=body]") return body;
    if (q === ".cquote") return form.children.find((c) => c.className === "cquote") || null;
    const m = q.match(/input\[name=(\w+)\]/);
    return m ? form.children.find((c) => c.name === m[1]) || null : null;
  };
  const docBody = el("body");
  // The panel, its close link (a link to "#" as the server renders it) and
  // the bar's comments button.
  const panel = el("aside"); panel.id = "comments";
  const close = el("a"); close.className = "cclose"; close.textContent = "\u00d7";
  panel.appendChild(close);
  // The groups of the list: a new thread is filed into "With the agent" (`extra.sent`, or the one list here).
  panel.querySelector = (q) => (q === ".cclose" ? panel.children.find((c) => c.className === "cclose") || null
    : q === ".cg-sent" ? { querySelector: (x) => (x === "ul.threads" ? extra.sent || tlist : null) } : null);
  const tlist = el("ul"); tlist.className = "threads"; threads.forEach((t) => tlist.appendChild(t)); panel.appendChild(tlist);
  if (commentsDefault) panel.setAttribute("data-comments-default", commentsDefault);
  // The real list sits in a `.cpane-open` pane; insertBefore is the real one's (the stub above only prepends).
  tlist.insertBefore = (c, ref) => { const i = tlist.children.indexOf(c); if (i >= 0) tlist.children.splice(i, 1);
    const j = ref ? tlist.children.indexOf(ref) : -1; if (j >= 0) tlist.children.splice(j, 0, c); else tlist.children.push(c); c.parentNode = tlist; };
  panel.querySelectorAll = (q) => (q === "li.thread" || q === ".cpane-open li.thread" ? tlist.children.slice()
    : q === ".cpane-open ul.threads" ? [tlist] : []);
  const cbtn = el("a"); cbtn.className = "cbtn";
  const byId = { "artifact-frame": iframe, "artifact-marks": marksEl, "marks-unplaced": unplacedEl, comments: noPanel ? null : panel };
  const pagebtn = el("a"); pagebtn.className = "pagecbtn";
  // The select-text switch.
  const sw = el("input"); sw.id = "coffer"; sw.checked = true; byId.coffer = sw;
  const docOn = {}, extra = { ".cbtn": cbtn }, dispatched = [];
  const doc = { getElementById: (id) => byId[id] || null,
                createElement: (t) => { const n = el(t); if (t === "template") Object.defineProperty(n, "innerHTML", { set(h) { n.content = { firstElementChild: TPLS.get(h) || { html: h, getAttribute: () => null, classList: classes(), querySelector: () => null } }; } }); return n; },
                dispatchEvent: (ev) => { dispatched.push(ev); (docOn[ev.type] || []).forEach((fn) => fn(ev)); return true; },
                body: docBody,
                addEventListener: (t, f) => ((docOn[t] ||= []).push(f)),
                querySelector: (q) => (q === "form.cnew" ? (noForm ? null : form) : extra[q] || null) };
  const listeners = {}, capture = {};
  const store = new Map(seed || (stored === undefined ? [] : [["ream.comments.open:" + page, stored]]));
  const localStorage = storage ? { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)) }
    : { getItem() { throw new Error("denied"); }, setItem() { throw new Error("denied"); } };
  const session = new Map(), sessionStorage = { getItem: (k) => (session.has(k) ? session.get(k) : null), setItem: (k, v) => session.set(k, String(v)) };
  const history = { entries: 0, replaced: [], pushState() { this.entries++; }, replaceState(s, t, u) { this.replaced.push(u); } };
  const mqList = [];
  const matchMedia = (q) => ({ get matches() { return /pointer/.test(q) ? touch : 1000 >= 896; }, media: q, addEventListener: (t, fn) => mqList.push(fn) });
  const setTouch = (v) => { touch = v; mqList.forEach((fn) => fn({})); };
  const scrolls = [];
  const win = { matchMedia, scrollTo: (o) => scrolls.push(o), scrollX: 0, scrollY: 50, innerWidth: 1000, innerHeight: 700, localStorage, sessionStorage, history,
                addEventListener: (t, f, c) => (((c ? capture : listeners)[t] ||= []).push(f)) };
  const location = { hash, pathname: "/a/" + page, search: "" };
  const FD = function (f) { this.form = f; this.fields = []; };
  FD.prototype.append = function (k, v) { this.fields.push([k, v]); };
  const clk = clock();
  if (guard) { byId["artifact-sheet"] = el("div"); doc.documentElement = el("html"); doc.querySelectorAll = () => [];
    iframe.setAttribute = () => {}; guard({ panel, tlist, unplacedEl, docBody, doc });
    new Function("document", "window", "location", "URL", "localStorage", "setTimeout", "clearTimeout", gallerySrc)(
      doc, win, location, URL, localStorage, clk.setTimeout, clk.clearTimeout); }
  new Function("document", "window", "location", "URL", "fetch", "FormData", "setTimeout", "clearTimeout", src)(
    doc, win, location, URL, fetchImpl || undefined, FD, clk.setTimeout, clk.clearTimeout);
  const bar = docBody.children.find((c) => c.className === "wcard");
  const wform = bar && bar.querySelector("form");
  const field = (n) => { const x = wform && wform.querySelector(`input[name=${n}]`); return x ? x.value : undefined; };
  const send = (data, { source = frameWin, origin = "https://abc.tenfourty.com" } = {}) =>
    (listeners.message || []).forEach((fn) => fn({ source, origin, data }));
  const reload = () => (frameOn.load || []).forEach((fn) => fn({}));
  const submit = (fm, e = {}) => { const ev = { target: fm, prevented: false, preventDefault() { ev.prevented = true; }, ...e };
    (docOn.submit || []).forEach((fn) => fn(ev)); return ev; };
  const tap = (target) => { const ev = { target, prevented: false, preventDefault() { ev.prevented = true; } };
    (docOn.click || []).forEach((fn) => fn(ev)); return ev; };
  // One event through capture, then bubble; stopPropagation ends its trip.
  const key = (k, more = {}) => { const ev = { key: k, stopped: false, stopPropagation() { ev.stopped = true; }, ...more };
    for (const fn of (capture.keydown || []).concat(listeners.keydown || [], docOn.keydown || [])) { if (ev.stopped) break; fn(ev); }
    return ev; };
  const press = (target) => (docOn.pointerdown || []).forEach((fn) => fn({ target }));
  const fsChange = () => (docOn.fullscreenchange || []).forEach((fn) => fn({}));
  const isOpen = () => docBody.classList.contains("cpanel-open");
  const card = () => docBody.children.filter((c) => c.className === "hovercard");
  const scroll = () => (listeners.scroll || []).concat(capture.scroll || []).forEach((fn) => fn({}));
  return { scrolls, bar, wform, field, iframe, session, form, body, location, send, framePosts, states, unplacedEl, reload, submit, extra, doc,
           panel, cbtn, docBody, dispatched, store, history, tap, key, isOpen, clk, card, scroll, tlist, press, fsChange, pagebtn, win, docOn, winOn: listeners, winCapture: capture, sw, setTouch, matchMedia, mqList };
}
const SEL = { type: "artifact-selection", quote: "the plan", edge: 700,
              anchor: { kind: "range", path: "body>p:nth-of-type(1)", start: 4, end: 12 },
              rect: { top: 30, left: 10, width: 60, height: 18 } };

{ const g = build();
  ok(g.bar && g.bar.hidden === true, "a hidden writing card exists");
  ok(g.wform && g.wform !== g.form && g.wform.className === "cnew", "with its own copy of the panel's form");
  g.send(SEL);
  const text = g.wform.querySelector("[name=body]"), send = g.wform.querySelector("button");
  ok(g.bar.hidden === false, "a selection shows it");
  ok(g.bar.style.top === "208px" && g.bar.style.left === "30px", "under the words, in page coordinates: " + g.bar.style.top + " " + g.bar.style.left);
  ok(g.field("quote") === "the plan" && JSON.parse(g.field("anchor")).kind === "range" && g.field("kind") === "comment", "its form holds the quote, the anchor and the kind");
  ok(!text.focused && !g.isOpen() && g.history.entries === 0, "nothing takes the keyboard, and the panel stays as it is");
  ok(send.disabled === true, "Send waits for words");
  text.value = "why?"; text.on.input({}); ok(send.disabled === false, "and is on once there are some");
  text.value = " ";
  g.submit(g.wform, {}); ok(g.wform.dataset.busy !== "1", "an empty comment is never sent"); }
{ const g = build();                                  // beside the text where there is room
  g.send({ ...SEL, edge: 300 });
  ok(g.bar.style.left === "346px" && g.bar.style.top === "172px", "beside the passage's own block: " + g.bar.style.left + " " + g.bar.style.top); }
{ const g = build();
  g.send(SEL, { origin: "https://evil.example" });
  g.send(SEL, { source: {} });
  ok(g.bar.hidden === true, "another origin or window cannot show it"); }
{ const g = build();
  g.send(SEL); g.send({ type: "artifact-selection", quote: "" });
  ok(g.bar.hidden === true, "clearing the selection hides it");
  g.send({ ...SEL, rect: { top: "x", left: 1, height: 1 } });
  ok(g.bar.hidden === true, "a malformed rect is ignored"); }

// Marks on the page (page review step 1, Task 5): the embedded marks go into
// the frame once the page says it is there, once per load, only to the frame's
// own origin; its report of what it could not place becomes one line.
const MARKS = JSON.stringify([
  { id: "m1", kind: "remove", quote: "the plan", anchor: SEL.anchor },
  { id: "m2", kind: "comment", quote: "the rest", anchor: SEL.anchor }]);
const STATE = { type: "artifact-state", height: 400, slots: [] };
{ const g = build({ marks: MARKS });
  ok(g.framePosts.length === 0, "no marks are posted before the page reports it is there");
  g.send(STATE);
  ok(g.framePosts.length === 1, "the page's first state report sends the marks");
  const [msg, origin] = g.framePosts[0];
  ok(origin === "https://abc.tenfourty.com", "only to the frame's own origin, never '*'");
  ok(msg.type === "artifact-marks" && msg.marks.map((m) => m.id).join() === "m1,m2", "carrying the embedded marks");
  g.send(STATE); g.send(STATE);
  ok(g.framePosts.length === 1, "and only once per load, however often the page resizes");
  g.reload();
  ok(g.framePosts.length === 2, "a new load of the frame gets them again, at once, without waiting for a state report");
  g.send(STATE);
  ok(g.framePosts.length === 2, "and not a second time when that document then reports its state"); }
{ const g = build({ marks: MARKS });
  g.send(STATE, { origin: "https://evil.example" });
  g.send(STATE, { source: {} });
  ok(g.framePosts.length === 0, "another origin or window cannot ask for the marks"); }
{ for (const [marks, why] of [["[]", "no marks"], [null, "no marks block"], ["{not json", "a broken block"], ['{"a":1}', "a block that is not a list"]]) {
    const g = build({ marks });
    let threw = false;
    try { g.send(STATE); } catch (e) { threw = true; }
    ok(!threw && g.framePosts.length === 0, `nothing is posted for ${why}`);
  } }
{ const g = build({ marks: MARKS });
  g.send(STATE);
  g.send({ type: "artifact-marks-placed", placed: ["m2"], unplaced: ["m1"] });
  ok(g.unplacedEl.hidden === false && g.unplacedEl.textContent === "1 mark could not be placed on this version of the page.",
     "one unplaced mark is said, in the singular");
  g.send({ type: "artifact-marks-placed", placed: [], unplaced: ["m1", "m2", "m1", "invented", 7, null] });
  ok(g.unplacedEl.textContent === "2 marks could not be placed on this version of the page.",
     "the count is of this page's own marks, each once -- the page cannot inflate it");
  g.send({ type: "artifact-marks-placed", placed: ["m1", "m2"], unplaced: [] });
  ok(g.unplacedEl.hidden === true, "the line goes when every mark is placed");
  g.send({ type: "artifact-marks-placed", unplaced: ["m1"] }, { origin: "https://evil.example" });
  ok(g.unplacedEl.hidden === true, "another origin cannot write the line");
  let threw = false;
  try { g.send({ type: "artifact-marks-placed", unplaced: "m1" }); g.send({ type: "artifact-marks-placed" }); }
  catch (e) { threw = true; }
  ok(!threw && g.unplacedEl.hidden === true, "a malformed report is ignored"); }
// homelab-ij8.111, follow-up Item 2: the shim caps the unplaced ids it sends
// and reports the rest as a count, `overflow`. The line's own count must add
// that in, and must not trust it blindly -- a forged or nonsense value is
// never rendered as-is.
{ const g = build({ marks: MARKS });
  g.send(STATE);
  g.send({ type: "artifact-marks-placed", placed: [], unplaced: ["m1"], overflow: 3 });
  ok(g.unplacedEl.textContent === "4 marks could not be placed on this version of the page.",
     "the overflow count is added to the ids actually named");
  g.send({ type: "artifact-marks-placed", placed: ["m1", "m2"], unplaced: [], overflow: 0 });
  ok(g.unplacedEl.hidden === true, "an overflow of zero says nothing on its own");
  g.send({ type: "artifact-marks-placed", placed: [], unplaced: ["m1"], overflow: -5 });
  ok(g.unplacedEl.textContent === "1 mark could not be placed on this version of the page.",
     "a negative overflow is nonsense and ignored, not subtracted");
  g.send({ type: "artifact-marks-placed", placed: [], unplaced: ["m1"], overflow: 1.5 });
  ok(g.unplacedEl.textContent === "1 mark could not be placed on this version of the page.",
     "a non-integer overflow is ignored the same way");
  g.send({ type: "artifact-marks-placed", placed: [], unplaced: ["m1"], overflow: 1e15 });
  ok(g.unplacedEl.textContent === "100001 marks could not be placed on this version of the page.",
     "an absurd overflow from a forged message is capped sanely, not rendered verbatim"); }
{ const g = build({ marks: MARKS });
  g.send(SEL);
  ok(g.bar.hidden === false && g.framePosts.length === 0, "a selection still shows the bar and sends no marks"); }

// Posting in place: the submit is intercepted, sent with fetch as JSON, the
// thread is put in, the form clears, the marks are re-sent; any failure falls
// back to the plain submit.
const tick = () => new Promise((r) => setTimeout(r, 0));
const OKRESP = (marks) => ({ status: 201, json: async () => ({ html: "<li>t</li>", thread_root: "r1", marks }) });
{ let calls = [];
  const g = build({ marks: MARKS, fetchImpl: (url, o) => { calls.push([url, o]); return Promise.resolve(OKRESP([{ id: "n1", kind: "comment", quote: "q", anchor: SEL.anchor }])); } });
  const f = g.form; f.className = "cnew"; f.action = "/c/abc"; f.submitted = 0; f.submit = () => { f.submitted++; };
  const btn = { disabled: false }; f.querySelectorAll = () => [btn];
  const list = el("ul"); list.appended = []; list.appendChild = (c) => list.appended.push(c);
  g.extra.sent = list;
  g.body.value = "hello";
  g.send({ type: "artifact-state" });
  const before = g.framePosts.length;
  const ev = g.submit(f);
  ok(ev.prevented === true, "the submit is intercepted");
  ok(btn.disabled === true, "the form is disabled while the post is in flight");
  const ev2 = g.submit(f);
  ok(calls.length === 1 && ev2.prevented === true, "a second submit while in flight posts nothing more");
  ok(calls[0][0] === "/c/abc" && calls[0][1].method === "POST" && calls[0][1].headers.Accept === "application/json"
     && calls[0][1].credentials === "same-origin", "it posts JSON-accepting, same-origin, to the form's action");
  await tick(); await tick(); await tick();
  ok(list.appended.length === 1 && list.appended[0].html === "<li>t</li>", "a new root thread is appended to the ones with the agent");
  ok(g.body.value === "" && btn.disabled === false, "the input clears and the form is usable again");
  ok(f.submitted === 0, "no native submit on success");
  const last = g.framePosts[g.framePosts.length - 1][0];
  ok(g.framePosts.length === before + 1 && last.marks.length === 1 && last.marks[0].id === "n1",
     "the frame is sent the marks from the response"); }
{ for (const bad of [() => Promise.reject(new Error("net")), () => Promise.resolve({ status: 500, json: async () => ({}) })]) {
    const g = build({ fetchImpl: bad });
    const f = g.form; f.className = "creply"; f.action = "/c/abc"; f.submitted = 0; f.submit = () => { f.submitted++; };
    const btn = { disabled: false }; f.querySelectorAll = () => [btn];
    const sayEl = { textContent: "" }, base = f.querySelector; f.querySelector = (q) => (q === ".cpics-say" ? sayEl : base(q));
    g.body.value = "hello"; g.submit(f); await tick(); await tick(); await tick();
    ok(f.submitted === 0 && btn.disabled === false && g.body.value === "hello" && sayEl.textContent.startsWith("Not sent. The "),
       "a failed post is never sent again by itself: the words stay, with the reason"); } }

// "Unfinished" holds twenty. A page can open a card and put a key in it over and over, so an
// entry nobody typed in goes first, whatever its age; then the oldest.
{ const g = build(); g.doc.activeElement = g.iframe;
  const box = g.wform.querySelector("[name=body]"), at = (n) => ({ ...SEL, quote: "q" + n, anchor: { ...SEL.anchor, start: n, end: n + 2 } });
  const kept = () => JSON.parse(g.session.get("ream.comments.unsent:abc") || "[]").map((d) => d.text);
  const byHand = (n) => { g.send(at(n)); box.value = "mine " + n; box.on.input({}); g.key("Escape"); };
  const byPage = (n) => { g.send(at(n)); g.send({ type: "artifact-comment-type", key: "x" }); g.send({ type: "artifact-comment-press" }); };
  byHand(1); for (let n = 2; n < 60; n++) byPage(n);
  ok(kept().length === 20 && kept()[0] === "mine 1", "a page filling it never pushes out typed words: " + kept().join());
  for (let n = 60; n < 79; n++) byHand(n);
  byPage(90);
  ok(kept().length === 20 && kept().every((t) => t.startsWith("mine")) && kept()[0] === "mine 1", "nor does its next one: " + kept().join());
  byHand(91);
  ok(kept().length === 20 && kept()[0] === "mine 60" && kept()[19] === "mine 91", "then the oldest goes: " + kept().join()); }
// Pictures on a comment: chosen files are held (four at most, pictures only), each is
// staged with POST <action>/image when the comment is sent, and the comment names them in
// repeated `image` fields. A refusal is said on the form and the words are not sent
// without them; the plain submit is never the fallback for a comment that has pictures.
{ const pic = (n) => ({ type: "image/png", name: n + ".png", size: 10 });
  const rig = (fetchImpl) => {
    const calls = [];
    const g = build({ fetchImpl: (url, o) => { calls.push([url, o]); return fetchImpl(url, o, calls.length); } });
    const f = g.form; f.className = "cnew"; f.action = "/c/abc"; f.submitted = 0; f.submit = () => { f.submitted++; };
    const btn = { disabled: false }; f.querySelectorAll = () => [btn];
    const list = el("ul"); list.appended = []; list.appendChild = (c) => list.appended.push(c);
    g.extra.sent = list;
    const sayEl = { textContent: "" }, base = f.querySelector;
    f.querySelector = (q) => (q === ".cpics-say" ? sayEl : base(q));
    const choose = (files) => { const t = { files, value: "x", closest: (sel) => (sel.includes("input.cfile") ? t : sel.includes("form.cnew") ? f : null) };
      (g.docOn.change || []).forEach((fn) => fn({ target: t })); return t; };
    return { g, f, btn, sayEl, calls, choose };
  };
  { const r = rig((url, o, n) => Promise.resolve(n === 5 ? OKRESP([]) : { status: 201, json: async () => ({ image_id: "img" + n }) }));
    r.choose([pic("a"), { type: "text/plain", name: "n.txt" }, pic("b"), pic("c"), pic("d"), pic("e")]);
    ok(r.sayEl.textContent === "Four pictures at most on one comment.", "a fifth picture is refused with a line saying so");
    r.choose([pic("f")]);
    r.g.body.value = "see";
    r.g.submit(r.f); await tick(); await tick(); await tick(); await tick(); await tick(); await tick(); await tick(); await tick();
    ok(r.calls.length === 5 && r.calls.slice(0, 4).every((c) => c[0] === "/c/abc/image" && c[1].method === "POST"), "each picture is staged at the form's action plus /image, one by one");
    const sent = r.calls[4][1].body.fields.filter((x) => x[0] === "image").map((x) => x[1]);
    ok(r.calls[4][0] === "/c/abc" && sent.join() === "img1,img2,img3,img4", "the comment names the staged ids in order in repeated image fields: " + sent);
    ok(r.f.submitted === 0 && r.btn.disabled === false, "no native submit, and the form is usable again"); }
  // The server gives the same bytes the same id, and refuses a comment that names one twice.
  { const r = rig((url) => Promise.resolve(url.endsWith("/image") ? { status: 201, json: async () => ({ image_id: "same" }) } : OKRESP([])));
    r.choose([pic("a"), pic("a")]); r.g.submit(r.f); for (let i = 0; i < 8; i++) await tick();
    const last = r.calls[r.calls.length - 1], sent = last[1].body.fields.filter((x) => x[0] === "image").map((x) => x[1]);
    ok(last[0] === "/c/abc" && sent.join() === "same", "the same picture chosen twice goes along once: " + sent); }
  { const r = rig(() => Promise.resolve({ status: 422, json: async () => ({ detail: { field: "image", detail: "send PNG, JPEG or WebP" } }) }));
    r.choose([pic("a")]); r.g.submit(r.f); await tick(); await tick(); await tick(); await tick();
    ok(r.calls.length === 1 && r.sayEl.textContent === "Not sent. Send PNG, JPEG or WebP.", "a refused picture is said on the form: " + r.sayEl.textContent);
    ok(r.f.submitted === 0 && r.btn.disabled === false, "and the words are not sent without it"); }
  { const r = rig((url) => Promise.resolve(url.endsWith("/image") ? { status: 201, json: async () => ({ image_id: "img" }) } : { status: 422, json: async () => ({ detail: "not one of yours" }) }));
    r.choose([pic("a")]); r.g.submit(r.f); await tick(); await tick(); await tick(); await tick(); await tick(); await tick();
    ok(r.sayEl.textContent === "Not sent. Not one of yours." && r.f.submitted === 0, "a refused comment with pictures is told, never re-sent as a plain form"); }
  // A file's declared size is read from its header before anything is decoded.
  const header = (w, h) => { const b = new Uint8Array(33); b.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 13, 0x49, 0x48, 0x44, 0x52]);
    const v = new DataView(b.buffer); v.setUint32(16, w); v.setUint32(20, h); return b.buffer; };
  const sized = (n, w, h, size = 10) => ({ type: "image/png", name: n + ".png", size, slice: () => ({ arrayBuffer: async () => header(w, h) }) });
  { const seen = []; globalThis.createImageBitmap = (f, o) => { seen.push(o); return Promise.resolve({ width: 1, height: 1 }); };
    const r = rig(() => Promise.resolve({ status: 201, json: async () => ({ image_id: "i" }) }));
    r.choose([sized("huge", 1000, 1000, 26 * 1024 * 1024)]); await tick();
    ok(seen.length === 0 && /25 MB/.test(r.sayEl.textContent), "a file over 25 MB is refused before it is decoded, with a line saying so: " + r.sayEl.textContent);
    r.choose([sized("bomb", 30000, 30000)]); await tick(); await tick();
    ok(seen.length === 0 && /too large/.test(r.sayEl.textContent), "a picture declaring more than 300 megapixels is never decoded");
    r.choose([sized("big", 30000, 10000)]); await tick(); await tick();
    ok(seen.length === 1 && seen[0].resizeWidth === 4000 && seen[0].resizeHeight === 1333,
       "a big one is decoded already scaled to the limits: " + JSON.stringify(seen[0]));
    delete globalThis.createImageBitmap; }
  // Send pressed before the decode finishes: the upload waits for it.
  { let finish; globalThis.createImageBitmap = () => new Promise((res) => { finish = () => res({ width: 100, height: 100 }); });
    const r = rig((url) => Promise.resolve(url.endsWith("/image") ? { status: 201, json: async () => ({ image_id: "i" }) } : OKRESP([])));
    r.choose([sized("slow", 100, 100)]); await tick();
    r.g.submit(r.f); await tick(); await tick();
    ok(r.calls.length === 0, "nothing is uploaded while the picture is still being decoded");
    finish(); await tick(); await tick(); await tick(); await tick(); await tick();
    ok(r.calls.length === 2 && r.calls[0][0] === "/c/abc/image", "it goes once the decode is done");
    delete globalThis.createImageBitmap; }
}
{ const g = build({ fetchImpl: () => { throw new Error("must not"); } });
  const other = el("form"); other.className = "cresolve";
  const ev = g.submit(other);
  ok(ev.prevented === false, "resolving a thread keeps its reload"); }

// After a 201 the comment is saved: nothing that fails later may post it again.
{ const g = build({ fetchImpl: () => Promise.resolve(OKRESP([])) });
  const f = g.form; f.className = "cnew"; f.action = "/c/abc"; f.submitted = 0; f.submit = () => { f.submitted++; };
  const btn = { disabled: false }; f.querySelectorAll = () => [btn];
  g.doc.createElement = () => { throw new Error("boom"); };
  let reloads = 0; g.location.reload = () => { reloads++; };
  g.submit(f); await tick(); await tick(); await tick();
  ok(f.submitted === 0, "a failure after the 201 never submits the form again");
  ok(reloads === 1, "it reloads to show what was saved instead"); }
// A 201 that says reload (the server saved it but could not build the reply).
{ const g = build({ fetchImpl: () => Promise.resolve({ status: 201, json: async () => ({ reload: true }) }) });
  const f = g.form; f.className = "cnew"; f.action = "/c/abc"; f.submitted = 0; f.submit = () => { f.submitted++; };
  f.querySelectorAll = () => [];
  let reloads = 0; g.location.reload = () => { reloads++; };
  g.submit(f); await tick(); await tick(); await tick();
  ok(reloads === 1, "a 201 with reload reloads the page");
  ok(f.submitted === 0, "and never submits the form again"); }
// The all-pages view has no new-comment form, and replies still post in place.
// THE DOCKED PANEL. The bar's button and the close control toggle a class on
// <body>; nothing navigates, so no fragment, no history entry, no reflow of a
// tall page under a blurred backdrop. Escape closes it; the state is kept per
// viewer in localStorage and a broken or refused storage costs only the memory.
{ const g = build();
  ok(!g.isOpen(), "the panel starts closed for a viewer with no memory of it");
  ok(g.docBody.classList.contains("cjs"), "the script marks the page as scripted, so :target stops driving the panel");
  const btn = g.panel.children.find((c) => c.className === "cclose");
  ok(btn && btn.tag === "button" && btn.type === "button", "the close link becomes a real button");
  ok(btn.attrs["aria-label"] === "Close comments" && btn.textContent === "\u00d7", "keeping its name and its mark");
  let ev = g.tap(g.cbtn);
  ok(ev.prevented && g.isOpen(), "the comments button opens the panel without following its link");
  ok(g.location.hash === "" && g.history.entries === 0 && g.history.replaced.length === 0, "no fragment and no history entry");
  ok(g.cbtn.attrs["aria-expanded"] === "true", "the button says it is expanded");
  ok(g.store.get("ream.comments.open:abc") === "1", "open is remembered");
  ev = g.tap(g.cbtn);
  ok(ev.prevented && !g.isOpen() && g.cbtn.attrs["aria-expanded"] === "false", "pressing it again closes it");
  ok(g.store.get("ream.comments.open:abc") === "0", "and closed is remembered");
  g.tap(g.cbtn); g.cbtn.focused = false; ev = g.tap(btn);
  ok(ev.prevented && !g.isOpen(), "the close button closes it");
  ok(g.cbtn.focused === true, "and hands focus back to the comments button, not to <body>");
  const other = el("p"); other.closest = () => null;
  ev = g.tap(other);
  ok(!ev.prevented && !g.isOpen(), "a click anywhere else is left alone"); }
{ const g = build();
  g.tap(g.cbtn); g.key("Enter");
  ok(g.isOpen(), "a key other than Escape leaves it open");
  g.send(SEL); g.key("Escape");
  ok(g.isOpen() && g.bar.hidden, "Escape closes the writing card first and leaves the panel");
  g.key("Escape");
  ok(!g.isOpen() && g.store.get("ream.comments.open:abc") === "0", "a second Escape closes it, and that is remembered");
  g.extra[".dlg:target,details.menu[open]"] = el("div");
  g.tap(g.cbtn); g.key("Escape"); g.key("Escape");
  ok(g.isOpen(), "Escape with a dialog or menu open closes that first, not the panel"); }
{ const g = build({ stored: "1" });
  ok(g.isOpen() && g.cbtn.attrs["aria-expanded"] === "true", "a viewer who left it open finds it open"); }
{ const g = build({ stored: "0" });
  ok(!g.isOpen(), "and one who closed it finds it closed"); }
// Remembered per page, not across pages (Jeremy, 19 Oct 2026): open on one
// page is not open on the next.
{ const g = build({ page: "xyz", seed: [["ream.comments.open:abc", "1"]] });
  ok(!g.isOpen(), "a page left open does not open the next page's panel");
  g.tap(g.cbtn);
  ok(g.store.get("ream.comments.open:xyz") === "1" && g.store.get("ream.comments.open:abc") === "1",
     "each page keeps its own memory");
  g.tap(g.cbtn);
  ok(g.store.get("ream.comments.open:xyz") === "0" && g.store.get("ream.comments.open:abc") === "1",
     "and closing one leaves the other's alone"); }
{ const g = build({ stored: "0", hash: "#comments" });
  ok(g.isOpen(), "a link to #comments opens it, whatever was remembered");
  ok(g.store.get("ream.comments.open:abc") === "0", "without overwriting what the viewer chose");
  ok(g.history.entries === 0 && g.history.replaced.length === 1 && g.history.replaced[0] === "/a/abc",
     "and the fragment is dropped in place, so a reload obeys the memory rather than the old link"); }
{ let threw = false, g;
  try { g = build({ storage: false }); g.tap(g.cbtn); } catch (e) { threw = true; }
  ok(!threw && g.isOpen(), "storage that throws costs only the memory: the panel still opens"); }
{ let threw = false;
  try { build({ noPanel: true }); } catch (e) { threw = true; }
  ok(!threw, "a page with no panel is left alone"); }
{ const g = build();
  const link = (pathname, search) => { const a = el("a"); a.pathname = pathname; a.search = search;
    a.closest = (sel) => (sel === 'a[href$="#comments"]' ? a : null); return a; };
  let ev = g.tap(link("/a/abc", ""));
  ok(ev.prevented && g.isOpen(), "a #comments link to this very page opens the panel without navigating");
  g.key("Escape");
  ev = g.tap(link("/a/abc", "?comments=all"));
  ok(!ev.prevented && !g.isOpen(), "one to another scope still navigates");
  ev = g.tap(link("/a/other", ""));
  ok(!ev.prevented, "and so does one to another page"); }
{ const g = build();
  g.send(SEL); g.tap(g.cbtn);
  ok(g.bar.hidden === true, "toggling the panel hides a selection bar whose position the reflow just made wrong"); }

// Pointing at a thread lights its spot.
{ const g = build({ marks: JSON.stringify([{ id: "e1", kind: "comment", quote: "", anchor: { kind: "element", id: "plans" } }]),
                    threads: [threadLi("e1")] });
  g.send({ type: "artifact-marks-placed", placed: ["e1"], unplaced: [], rects: [{ id: "e1", top: 100, left: 10, width: 300, height: 50 }] });
  g.panel.on.mouseover({ target: g.tlist.children[0] });
  const o = g.docBody.children.find((c) => c.className === "pinout");
  ok(o && o.hidden === false, "pointing at a thread lights its spot"); }

// HOVER CARDS. The page says only WHICH mark the pointer rests on and WHERE;
// the card is the panel's own (already escaped) thread markup, cloned, drawn
// by the gallery beside the text. Nothing the page sends is ever rendered.
function threadLi(id, { note = "Move this up", kind = null, held = false, reply = true, settle = false, reopen = false, outdated = false } = {}) {
  const li = el("li"); li.className = "thread"; li.setAttribute("data-mark-id", id);
  if (kind) { const bq = el("blockquote"); bq.className = "cquote";
    const sp = el("span"); sp.className = "ckind ckind-" + kind; sp.textContent = kind === "remove" ? "Remove this" : "Looks good";
    bq.appendChild(sp); li.appendChild(bq); }
  const ul = el("ul"); ul.className = "bubbles";
  const cm = el("li"); cm.className = "cmt human";
  if (held) { const h = el("span"); h.className = "htag"; h.textContent = "held"; cm.appendChild(h); }
  const p = el("p"); p.textContent = note; cm.appendChild(p); ul.appendChild(cm); li.appendChild(ul);
  if (reply) { const f = el("form"); f.className = "creply"; f.action = "/c/abc";
    const i = el("input"); i.name = "body"; f.appendChild(i); li.appendChild(f); }
  for (const [flag, cls, act] of [[settle, "cresolve", "resolve"], [reopen, "creopen", "reopen"]]) if (flag) {
    const f = el("form"); f.className = cls; f.action = "/c/" + id + "/" + act; f.submitted = 0; f.submit = () => { f.submitted++; }; li.appendChild(f); }
  if (outdated) { li.setAttribute("data-outdated", "1");
    if (!li.querySelector(".cquote")) { const bq = el("blockquote"); bq.className = "cquote"; li.insertBefore(bq); } }
  return li;
}
const HMARKS = JSON.stringify([
  { id: "m1", kind: "remove", quote: "the plan", anchor: SEL.anchor },
  { id: "m2", kind: "comment", quote: "the rest", anchor: SEL.anchor },
  { id: "h1", kind: "", quote: "held one", anchor: SEL.anchor, held: true },
  { id: "m9", kind: "comment", quote: "no thread here", anchor: SEL.anchor }]);
{ const li = threadLi("o1"), g = build({ fetchImpl: () => Promise.resolve(OKRESP([])), noForm: true, threads: [li] });
  const f = li.querySelector("form.creply"); f.action = "/c/other"; f.submitted = 0; f.submit = () => { f.submitted++; };
  const ev = g.submit(f); await tick(); await tick(); await tick();
  ok(ev.prevented === true && g.tlist.children.length === 1 && g.tlist.children[0].html === "<li>t</li>" && f.submitted === 0,
     "a reply in the all-pages view is posted in place"); }
const hthreads = () => [threadLi("m1", { kind: "remove", note: "" }), threadLi("m2", { note: "Say more", settle: true }),
                        threadLi("h1", { held: true, note: "Parked for later" })];
const HOV = (id, rect = { top: 30, left: 10, width: 60, height: 18 }) => ({ type: "artifact-mark-hover", id, rect });
const LEAVE = { type: "artifact-mark-leave" };
const toastOf = (g) => g.docBody.children.find((c) => c.className === "newer ctoast");
const btnOf = (c, label) => c.querySelectorAll("button").find((b) => b.textContent === label);
{ const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(HOV("m2")); g.clk.advance(149);
  ok(g.card().length === 0, "no card before the pointer has rested 150 ms");
  g.clk.advance(1);
  const [c] = g.card();
  ok(c && g.card().length === 1, "a card after the rest");
  ok(c.getAttribute("data-mark-id") === "m2" && text(c).includes("Say more"), "showing that mark's note, from the panel's markup");
  ok(c.querySelector(".ckind") && c.querySelector(".ckind").textContent === "Comment", "labelled with its kind");
  ok(c.querySelector("form.creply") && !btnOf(c, "Open") && !btnOf(c, "Reply"), "with its reply box showing, and no Open");
  ok(c.style.left === "30px" && c.style.top === "154px", "beside the text: the frame's position plus the rect, just under it");
  ok(g.tlist.children[1].getAttribute("data-mark-id") === "m2" && text(g.tlist.children[1]).includes("Say more"),
     "the panel keeps its own thread: the card is a copy");
  ok(!JSON.stringify(g.framePosts).includes("Say more"), "and no note is ever posted to the frame");
  g.send(LEAVE); g.clk.advance(249);
  ok(g.card().length === 1, "leaving keeps it through the grace period");
  g.clk.advance(1);
  ok(g.card().length === 0, "and closes it after 250 ms"); }
{ const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(HOV("m2")); g.clk.advance(150); g.send(LEAVE); g.clk.advance(100);
  const [c] = g.card(); c.on.pointerenter({}); g.clk.advance(1000);
  ok(g.card().length === 1, "moving into the card inside the grace period keeps it");
  c.on.pointerleave({}); g.clk.advance(250);
  ok(g.card().length === 0, "and leaving the card closes it after the grace period"); }
{ const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(HOV("m2")); g.clk.advance(150);
  const [c] = g.card();
  const mine = c.querySelector("[name=body]"), panelBox = g.tlist.children[1].querySelector("[name=body]");
  ok(mine && mine !== panelBox && !g.isOpen(), "the card's reply box is its own copy, and the panel need not be open");
  mine.focused = true; g.doc.activeElement = mine;
  g.send(LEAVE); g.clk.advance(1000);
  ok(g.card().length === 1, "a card being typed in does not close when the pointer wanders off");
  ok(g.location.hash === "" && g.history.entries === 0, "without navigating"); }
{ const g = build({ marks: HMARKS, threads: hthreads() });
  g.tap(g.cbtn); g.send(HOV("m1")); g.clk.advance(150);
  ok(g.card().length === 1 && g.card()[0].querySelector(".ckind").textContent === "Remove this", "a remove mark says so");
  g.key("Escape");
  ok(g.card().length === 0 && g.isOpen(), "Escape closes the card first, and leaves the panel open");
  g.send(HOV("m1")); g.clk.advance(150); g.scroll();
  ok(g.card().length === 0, "scrolling closes it");
  g.send(HOV("m1")); g.clk.advance(150); g.tap(g.cbtn);
  ok(g.card().length === 0, "so does opening or closing the panel, which moves the page under it"); }
{ const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(HOV("h1")); g.clk.advance(150);
  ok(g.card().length === 1 && g.card()[0].querySelector(".htag").textContent === "held", "a held mark's card says held");
  g.send(HOV("m2")); 
  ok(g.card().length === 0, "a different mark puts the old card away at once");
  g.clk.advance(150);
  ok(g.card().length === 1 && g.card()[0].getAttribute("data-mark-id") === "m2", "and shows its own after the rest"); }
{ const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(HOV("m2"), { origin: "https://evil.example" }); g.send(HOV("m2"), { source: {} });
  g.send(HOV("invented")); g.send(HOV(7)); g.send({ type: "artifact-mark-hover", id: "m2" });
  for (const rect of [{ top: "x", left: 1, width: 1, height: 1 }, { top: NaN, left: 1, width: 1, height: 1 },
                      { top: 1, left: Infinity, width: 1, height: 1 }, { top: 1, left: 1 }, null, "1,2,3,4"]) g.send(HOV("m2", rect));
  g.clk.advance(1000);
  ok(g.card().length === 0, "another origin or window, an unknown id or a malformed rect shows nothing");
  let threw = false;
  try { g.send(HOV("m9")); g.clk.advance(1000); g.send(null); g.send("x"); g.send(LEAVE); g.clk.advance(1000); } catch (e) { threw = true; }
  ok(!threw && g.card().length === 0, "a known mark with no thread in the panel shows nothing, and nothing throws"); }
{ const inView = (c) => { const l = parseFloat(c.style.left), t = parseFloat(c.style.top); return l >= 8 && l <= 992 && t >= 8 && t <= 692; };
  const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(HOV("m2", { top: 1e9, left: 1e9, width: 1e9, height: 1e9 })); g.clk.advance(150);
  ok(g.card().length === 1 && inView(g.card()[0]), "a huge rect is clamped: the card stays in the window");
  g.send(LEAVE); g.clk.advance(250);
  g.send(HOV("m2", { top: -1e6, left: -1e6, width: -5, height: -5 })); g.clk.advance(150);
  ok(g.card().length === 1 && inView(g.card()[0]), "so is a negative one"); }
{ const g = build({ marks: HMARKS, threads: hthreads() });
  for (let i = 0; i < 40; i++) { g.send(HOV(i % 2 ? "m1" : "m2")); g.clk.advance(100); }
  ok(g.card().length === 0, "a flood that never rests never shows a card");
  for (let i = 0; i < 1000; i++) g.send(HOV("m1"));
  g.clk.advance(150);
  ok(g.card().length === 1, "and a flood of one mark shows exactly one"); }
{ const g = build({ marks: HMARKS, threads: hthreads(), fetchImpl: () => Promise.resolve(OKRESP([])) });
  g.send(HOV("m2")); g.clk.advance(150);
  const [c] = g.card(), fm = c.querySelector("form.creply");
  fm.querySelectorAll = () => []; fm.submit = () => { fm.submitted = true; };
  c.querySelector("[name=body]").value = "Sure";
  g.submit(fm); await tick(); await tick(); await tick();
  ok(g.tlist.children.length === 3 && g.tlist.children[1].html === "<li>t</li>", "a reply sent from the card replaces the panel's thread, not a new one");
  ok(g.card().length === 0 && !fm.submitted, "and the card is put away"); }

// Fix wave: the card's reply box is shown; a
// reply being written survives hover, leave, scroll and the panel; one Escape
// is the card's alone; a failed send falls back through the panel; the card
// never covers the panel; a tap outside closes it; full screen shows it.
{ const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(HOV("m2")); g.clk.advance(150);
  const [c] = g.card(), fm = c.querySelector("form.creply");
  ok(fm && fm.hidden !== true, "the card's reply box is showing without pressing anything");
  ok(c.querySelector(".hcact").children.map((b) => b.textContent).join(" · ") === "Resolve", "the card's actions are Resolve alone: no Open");
  const box = c.querySelector("[name=body]");
  g.doc.activeElement = box;
  g.send(HOV("m1")); g.clk.advance(1000);
  ok(g.card().length === 1 && g.card()[0] === c, "a reply being typed survives hovering another mark");
  g.send(LEAVE); g.clk.advance(1000); g.scroll();
  ok(g.card().length === 1, "and a leave, and a scroll (a phone's keyboard scrolls the window)");
  g.tap(g.cbtn);
  ok(g.card().length === 1 && g.isOpen(), "and the panel opening");
  g.doc.activeElement = null; box.value = "half a thought";
  g.send(HOV("m1")); g.clk.advance(1000); g.scroll();
  ok(g.card().length === 1, "text in the box keeps it even once the cursor has gone");
  g.press(box);
  ok(g.card().length === 1, "a press inside the card keeps it");
  const ev = g.key("Escape");
  ok(g.card().length === 0 && ev.stopped === true, "Escape closes it, and goes no further");
  ok(g.isOpen(), "so the same Escape does not also close the panel"); }
{ const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(HOV("m2")); g.clk.advance(150);
  g.press(el("div"));
  ok(g.card().length === 0, "a press outside the card closes it (a phone's tap)");
  g.send(HOV("m2")); g.clk.advance(150);
  const [c] = g.card(), box = c.querySelector("[name=body]");
  box.value = "typed"; g.press(el("div"));
  ok(g.card().length === 0, "even with a reply typed: a tap outside is a choice to leave"); }
{ let rejectIt; const g = build({ marks: HMARKS, threads: hthreads(), fetchImpl: () => new Promise((_, rej) => { rejectIt = rej; }) });
  g.send(HOV("m2")); g.clk.advance(150);
  const [c] = g.card(), fm = c.querySelector("form.creply");
  fm.submitted = 0; fm.submit = () => { fm.submitted++; };
  const pf = g.tlist.children[1].querySelector("form.creply"); pf.submitted = 0; pf.submit = () => { pf.submitted++; };
  c.querySelector("[name=body]").value = "Keep this";
  g.submit(fm); g.key("Escape");
  ok(g.card().length === 0, "the card can go while its reply is in flight");
  rejectIt(new Error("net")); await tick(); await tick(); await tick();
  ok(pf.submitted === 0 && fm.submitted === 0 && pf.querySelector("[name=body]").value === "Keep this" && !pf.dataset.busy,
     "a failed send from a card that is gone leaves its words in the list, sent by nobody"); }
{ const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(HOV("m2", { top: 30, left: 1e9, width: 10, height: 18 })); g.clk.advance(150);
  ok(parseFloat(g.card()[0].style.left) <= 812, "the card stops at the frame's right edge, clear of the docked panel"); }
{ const g = build({ marks: HMARKS, threads: hthreads() });
  const fs = el("div"); g.doc.fullscreenElement = fs; g.fsChange();
  g.send(HOV("m2")); g.clk.advance(150);
  ok(g.card().length === 0 && fs.children.filter((c) => c.className === "hovercard").length === 1,
     "in full screen the card goes inside the full-screen element, where it can be seen");
  g.fsChange();
  ok(fs.children.filter((c) => c.className === "hovercard").length === 0, "leaving or entering full screen puts it away");
  ok(g.bar.parentNode === fs, "the selection bar moves into the full-screen element too");
  g.send({ ...SEL, rect: { ...SEL.rect, top: 900, vt: 30, vl: 10 } });
  ok(g.bar.hidden === false && g.bar.style.position === "fixed" && g.bar.style.top === "158px" && g.bar.style.left === "30px",
     "and sits under the words as the frame shows them, since the frame scrolls itself there: " + g.bar.style.top);
  g.doc.fullscreenElement = null; g.fsChange();
  ok(g.bar.parentNode === g.docBody && g.bar.hidden === true, "back in the page when full screen ends");
  g.send(SEL);
  ok(g.bar.style.position === "" && g.bar.style.top === "208px", "placed in page coordinates again"); }

// ===== ELEMENT PINS (pinned comments) ========================================
// A pick the frame reports (its corner Comment button, drawn by the page's own shim)
// fills the composer; there is no pin mode, Pin button or C key here any more.
// Its line is drawn by the page's shim; the outline here, from the rectangles it reports. Everything the
// page sends goes in through textContent and numbers; nothing from it is markup.
const PIN = { type: "artifact-pin", quote: "Plan Price Pro $12 a month",
              anchor: { kind: "element", id: "plans", tag: "table", heading: "Costs", path: "body>table:nth-of-type(1)" },
              rect: { top: 60, left: 12, width: 300, height: 80, vt: 60, vl: 12 } };
const outlineOf = (g) => g.docBody.children.find((c) => c.className === "pinout");

// there is no pin mode left to turn on
{ ok(!/pinmodebtn|pinMode|pinOn|byHand|artifact-pin-(mode|toggle|exit|hover)/.test(src), "the gallery script has no pin mode: no button, state or message for it");
  const g = build();
  ok(g.extra[".pinmodebtn"] === undefined, "the page bar has no Pin button to find"); }

// THE COMMENT CONTROL: it opens the panel and closes it, and there is no mode to be in
{ const g = build();
  g.send(SEL);
  const ev = g.tap(g.cbtn);
  ok(ev.prevented, "the link's jump is replaced by the script");
  ok(g.isOpen() && g.cbtn.attrs["aria-expanded"] === "true", "the panel opens");
  ok(g.bar.hidden === true, "and the writing card goes");
  g.tap(g.cbtn);
  ok(!g.isOpen() && g.cbtn.attrs["aria-expanded"] === "false", "pressing it again closes the panel");
  ok(!/cmode|aria-pressed","true|chow/.test(src.slice(0, src.indexOf("// Full screen:"))), "there is no comment mode and no box of steps in the script"); }
// Escape pressed in the page: the frame says so, and what is open closes
{ const g = build(); g.send(SEL);
  g.send({ type: "artifact-comment-off" }, { origin: "https://evil.example" }); ok(!g.bar.hidden, "from another origin it is ignored");
  g.send({ type: "artifact-comment-off" }); ok(g.bar.hidden, "the writing card closes"); }
// THE SELECT-TEXT SWITCH: on by default, remembered
{ const g = build();
  ok(g.sw.checked === true, "the switch starts on");
  g.send(SEL); ok(g.bar.hidden === false, "so a selection offers the card");
  g.sw.checked = false; g.sw.on.change();
  ok(g.store.get("ream.comments.offer") === "0" && g.bar.hidden === true, "turning it off is remembered and closes the card");
  g.send(SEL); ok(g.bar.hidden === true, "and a selection then shows none");
  g.sw.checked = true; g.sw.on.change();
  ok(g.store.get("ream.comments.offer") === "1", "turning it on is remembered too");
  const h = build({ seed: [["ream.comments.offer", "0"]] });
  ok(h.sw.checked === false, "a stored off is read back");
  h.send(SEL); ok(h.bar.hidden === true, "and no card is offered");
  const d = build({ storage: false });
  ok(d.sw.checked === true, "with storage denied it stays on"); }
// A PAGE PUBLISHED WITH COMMENTS "off" starts with the switch off; his choice for that page wins
{ const g = build({ commentsDefault: "off" });
  ok(g.sw.checked === false, "an off page starts with the switch off");
  g.send(SEL); ok(g.bar.hidden === true, "and a selection shows no card");
  const on = build({ commentsDefault: "on" });
  ok(on.sw.checked === true, "a page marked on starts with the switch on");
  const h = build({ commentsDefault: "off", seed: [["ream.comments.offer:abc", "1"]] });
  ok(h.sw.checked === true, "his stored choice for the page beats the page's off");
  h.send(SEL); ok(h.bar.hidden === false, "so the card is offered");
  const k = build({ commentsDefault: "off", seed: [["ream.comments.offer:abc", "0"]] });
  ok(k.sw.checked === false, "a stored off for the page keeps it off");
  const m = build({ commentsDefault: "off" });
  m.tap(m.cbtn);
  ok(m.sw.checked === true && m.store.get("ream.comments.offer:abc") === "1", "pressing Comment on an off page turns commenting on for that page");
  ok(m.store.get("ream.comments.offer") === undefined, "and does not touch his global choice");
  m.send(SEL); ok(m.bar.hidden === false, "the card is then offered");
  const n = build({ commentsDefault: "off" });
  n.sw.checked = true; n.sw.on.change();
  ok(n.store.get("ream.comments.offer:abc") === "1" && n.store.get("ream.comments.offer") === undefined, "the switch on an off page is remembered for that page only");
  const q = build({ seed: [["ream.comments.offer", "0"]] });
  q.send(SEL); ok(q.bar.hidden === true, "the global switch still governs a page that is on"); }
// THE TOUCH RULE: the main pointer, not the screen size
{ const g = build({ touch: true });
  ok(g.docBody.classList.contains("ctouch"), "a coarse or hover-less main pointer gets the touch layout");
  g.setTouch(false);
  ok(!g.docBody.classList.contains("ctouch"), "and a mouse does not, however narrow the window");
  ok(/matchMedia\("\(pointer: coarse\), \(hover: none\)"\)/.test(src), "the query is the pointer one");
  const m = build({ touch: false }); ok(!m.docBody.classList.contains("ctouch"), "a mouse on any width gets the pointer layout"); }

// CTRL+SHIFT+M
const CHORD = { key: "M", ctrlKey: true, shiftKey: true };
const typing = (g) => !!g.wform.querySelector("[name=body]").focused;
{ const g = build(); g.send(SEL);
  g.key("M", { ...CHORD, preventDefault() {} });
  ok(typing(g) && !g.bar.hidden, "with words selected the chord puts the keyboard in the card");
  const h = build(); h.send(SEL); h.send({ type: "artifact-comment-key" });
  ok(typing(h), "and so does the frame forwarding it");
  const off = build({ seed: [["ream.comments.offer", "0"]] }); off.send(SEL);
  ok(off.bar.hidden, "(control) no card where selecting words offers none");
  off.key("M", { ...CHORD, preventDefault() {} });
  ok(!off.bar.hidden && typing(off) && off.field("quote") === "the plan", "where the chord opens it");
  const bad = build(); bad.send(SEL);
  bad.send({ type: "artifact-comment-key" }, { origin: "https://evil.example" });
  bad.send({ type: "artifact-comment-key" }, { source: {} });
  ok(!typing(bad), "a forward from another origin or window is ignored");
  const m = build(); m.send(SEL); m.key("m", { metaKey: true, shiftKey: true });
  ok(typing(m), "Cmd+Shift+M on a Mac");
  const n = build(); n.key("M", CHORD); n.send({ type: "artifact-comment-key" });
  ok(n.bar.hidden && !n.isOpen() && n.docBody.children.some((c) => c.className === "cchordhint"),
     "with nothing selected: a hint, and nothing else happens");
  const o2 = build(); o2.send(SEL);
  for (const k of ["m", "M"]) o2.key(k, {}); o2.key("M", { shiftKey: true }); o2.key("m", { ctrlKey: true }); o2.key("M", { ...CHORD, altKey: true });
  ok(!typing(o2), "no single letter and no other modifier mix"); }

// JUST TYPE: the first keys come from the page, which has the keyboard and is not trusted
{ const t = (g) => g.wform.querySelector("[name=body]"), k = (key) => ({ type: "artifact-comment-type", key });
  const g = build(); g.send(SEL); g.doc.activeElement = g.iframe;
  g.send(k("h")); g.send(k("i"));
  ok(t(g).value === "hi" && t(g).focused, "the keys go in the box and the box takes the keyboard");
  for (const x of ["a", "b", "c", "d"]) g.send(k(x));
  ok(t(g).value === "hiab", "four at most");
  const h = build(); h.send(SEL); h.doc.activeElement = h.iframe;
  for (const x of ["ab", "", " ", "\n", 7, null, {}]) h.send(k(x));
  ok(t(h).value === "" && !t(h).focused, "only a single visible character");
  const el2 = build(); el2.send(SEL); el2.doc.activeElement = el2.body;
  el2.send(k("x")); ok(t(el2).value === "" && !t(el2).focused, "nothing while the reader is typing somewhere else");
  const no = build(); no.doc.activeElement = no.iframe; no.send(k("x"));
  ok(no.bar.hidden && t(no).value === "", "and nothing with no card open");
  const w = build(); w.send(SEL); t(w).value = "mine"; w.doc.activeElement = w.iframe; w.send(k("x"));
  ok(t(w).value === "mine", "nor into words already typed"); }

// UNFINISHED: a card closed with words in it keeps them; while it has the keyboard the page cannot close it
{ const g = build(), t = g.wform.querySelector("[name=body]");
  g.send(SEL); t.value = "half"; g.doc.activeElement = t;
  g.send({ type: "artifact-comment-press" }); g.send(PIN); g.send({ type: "artifact-selection", quote: "" });
  ok(!g.bar.hidden && t.value === "half" && g.field("quote") === "the plan", "nothing the page says touches a card being written in");
  g.doc.activeElement = g.iframe; g.send({ type: "artifact-comment-press" });
  const box = g.panel.children.find((c) => c.className === "cdrafts"), row = box && box.children.find((c) => c.tag === "button");
  ok(g.bar.hidden && t.value === "" && row && text(row) === "the planhalf", "a press in the page closes it and lists what was typed");
  const kept = JSON.parse([...g.session.values()][0]);
  ok(kept.length === 1 && kept[0].text === "half" && kept[0].quote === "the plan", "for this tab only");
  row.on.click({});
  ok(!g.bar.hidden && t.value === "half" && box.hidden && g.session.get([...g.session.keys()][0]) === "[]", "pressing it opens the card again");
  const e = build(); e.send(SEL); e.send({ type: "artifact-comment-press" });
  ok(e.bar.hidden && !e.panel.children.some((c) => c.className === "cdrafts"), "an empty card leaves nothing behind"); }

// no single-letter key: C does nothing, here or from the frame
{ const g = build();
  g.key("c", { target: { nodeName: "BODY" } }); g.key("C", { target: { nodeName: "BODY" } });
  ok(g.framePosts.length === 0 && !g.isOpen() && g.bar.hidden, "the bare C key does nothing");
  g.send({ type: "artifact-pin-toggle" }); g.send({ type: "artifact-pin-exit" });
  g.send({ type: "artifact-pin-hover", rect: { top: 20, left: 8, width: 100, height: 30 }, tag: "p" });
  ok(g.framePosts.length === 0 && (!outlineOf(g) || outlineOf(g).hidden), "pin-mode messages from the frame are ignored: nothing is sent back, nothing outlined");
  g.panel.classList.add("cpanel-open"); g.docBody.classList.add("cpanel-open");
  g.key("Escape");
  ok(!g.isOpen(), "Escape closes the panel as it always did"); }

// a pick opens the card on the element
{ const g = build({ threads: [] });
  g.send(PIN);
  ok(g.field("quote") === "Plan Price Pro $12 a month" && JSON.parse(g.field("anchor")).id === "plans" && JSON.parse(g.field("anchor")).kind === "element"
     && g.field("kind") === "comment", "the quote and the anchor go into its form, as a plain comment");
  const about = g.bar.querySelector(".wabout");
  ok(!g.bar.hidden && about.textContent === "Plan Price Pro $12 a month" && g.bar.classList.contains("wnamed"), "the spot is named above the box, as text");
  ok(!typing(g) && g.framePosts.length === 0, "the page can send any message, so a pick alone does not take the keyboard");
  const c = build(); c.doc.activeElement = c.iframe; c.send(PIN);
  ok(typing(c), "it does when the reader was in the page");
  const x = build();
  x.send(PIN, { origin: "https://evil.example" }); x.send(PIN, { source: {} });
  ok(x.bar.hidden, "a pick from another origin or window is ignored"); }
{ const g = build();
  g.send({ ...PIN, quote: "", anchor: { kind: "element", tag: "img", ordinal: 2, heading: "Costs" } });
  ok(g.bar.querySelector(".wabout").textContent === "img", "an element with no words is named by its tag");
  const h = build();
  for (const bad of [{ ...PIN, anchor: { kind: "range", path: "p" } }, { ...PIN, anchor: null }, { ...PIN, quote: 5 },
                     { ...PIN, rect: null }, { ...PIN, anchor: { kind: "element", pad: "x".repeat(5000) } }]) {
    h.send(bad);
    ok(h.bar.hidden, "a malformed pick opens nothing: " + JSON.stringify(bad).slice(0, 50));
  }
  const long = build();
  long.send({ ...PIN, quote: "w".repeat(900) });
  ok(long.field("quote").length === 200, "a long quote is cut at 200"); }

// spots: where the frame says the pins are, for the outline a thread shows when pointed at
const EMARKS = JSON.stringify([
  { id: "t1", kind: "comment", quote: "some words", anchor: SEL.anchor },
  { id: "e1", kind: "comment", quote: "", anchor: { kind: "element", id: "plans" } },
  { id: "e2", kind: "comment", quote: "", anchor: { kind: "element", id: "chart" } }]);
const placed = (rects, extra = {}) => ({ type: "artifact-marks-placed", placed: ["t1", "e1", "e2"], unplaced: [], rects, ...extra });
{ const g = build({ marks: EMARKS, threads: [threadLi("e1")] }), t = g.tlist.children[0];
  g.send(placed([null, { id: "e1", top: "x", left: 1, width: 1, height: 1 }, { id: "zz", top: 1, left: 1, width: 1, height: 1 }]));
  g.panel.on.mouseover({ target: t });
  ok(!outlineOf(g) || outlineOf(g).hidden, "a malformed rectangle or an unknown id outlines nothing");
  g.send({ type: "artifact-pin-rects", rects: [{ id: "e1", top: 130, left: 10, width: 300, height: 50 }] });
  g.panel.on.mouseover({ target: t });
  ok(outlineOf(g).style.top === "280px", "a resize report moves it");
  ok(g.docBody.children.every((c) => c.className !== "pinbadge"), "no numbered badge is laid over the page"); }
{ const g = build({ marks: EMARKS, threads: [threadLi("e1")] });
  g.send(placed([{ id: "e1", top: 100, left: 10, width: 300, height: 50 }]));
  const t = g.tlist.children[0];
  g.panel.on.mouseover({ target: t });
  const o = outlineOf(g);
  ok(o && o.hidden === false && o.style.top === "250px" && o.style.width === "300px", "hovering a thread outlines its spot: " + (o && JSON.stringify(o.style)));
  g.panel.on.mouseout({ target: t });
  ok(outlineOf(g).hidden === true, "leaving it hides the outline");
  g.panel.on.focusin({ target: t });
  ok(outlineOf(g).hidden === false, "focus does the same");
}
// THE LINE AT THE EDGE: the frame draws it, the gallery says when and opens what it stands for
{ const g = build({ marks: HMARKS, threads: hthreads() }), OPEN = (id, x = {}) => ({ ...HOV(id), type: "artifact-mark-open", ...x });
  g.send({ type: "artifact-state" });
  const mode = () => g.states.filter(([m]) => m.type === "artifact-comment-mode").pop()[0], card = () => g.states.filter(([m]) => m.type === "artifact-comment-card").pop()[0];
  ok(mode().offer === true && !("on" in mode()) && typeof mode().touch === "boolean", "the frame is told that commenting is offered, and how the page is touched");
  g.sw.checked = false; g.sw.on.change();
  ok(mode().offer === false, "and when the switch is turned off");
  g.send(OPEN("nope")); g.send(OPEN("m1"), { origin: "https://evil.example" }); g.send(OPEN("m1", { rect: { top: "x" } }));
  ok(g.card().length === 0, "an unknown mark, another origin or a malformed rect opens nothing");
  g.send(OPEN("m1"));
  ok(g.card().length === 1 && card().read === "m1", "a press on a line opens its card at once, and the frame hears which");
  g.send({ type: "artifact-mark-leave" }); g.clk.advance(2000);
  ok(g.card().length === 1, "and it stays when the pointer moves away");
  g.send({ type: "artifact-comment-press", mark: true });
  ok(g.card().length === 1, "a press on marked words is theirs");
  g.send({ type: "artifact-comment-press" });
  ok(g.card().length === 0 && card().read === null, "a press elsewhere closes it");
  g.send(SEL); g.sw.checked = true; g.sw.on.change(); g.send(SEL);
  ok(card().write.quote === "the plan" && !JSON.stringify(g.states).includes("Say more"), "the frame hears what is being written about, never a word of a comment");
  g.send(HOV("m2")); g.clk.advance(500);
  ok(g.card().length === 0 && !g.bar.hidden, "passing over a mark shows nothing while a comment is being written");
  g.send(PIN); ok(card().write.anchor.id === "plans", "a part picked by its line"); }
// A CARD THAT HAS JUST COME UP takes no pointer's press for half a second, and says so. The
// page says when a card comes up, so its word that a line was pressed changes nothing.
{ const real = Date.now; let now = 1e6; Date.now = () => now;
  const two = () => [threadLi("m1", { settle: true }), threadLi("m2", { note: "Say more", settle: true })];
  const g = build({ marks: HMARKS, threads: two() }), OPEN = (id) => ({ ...HOV(id), type: "artifact-mark-open" });
  const said = () => { const h = g.extra[".cchordhint"] || g.docBody.children.find((c) => c.className === "cchordhint"); return h && !h.hidden ? h.textContent : ""; };
  // Whether a press on `b` got through; `up` where it is let go, `key` for one from the keyboard.
  const press = (b, { key = false, up = () => b } = {}) => { let through = true;
    if (!key) (g.docOn.pointerdown || []).forEach((fn) => fn({ target: b, button: 0, timeStamp: now }));
    const ev = { target: up(), detail: key ? 0 : 1, timeStamp: now, preventDefault() { through = false; }, stopImmediatePropagation() {} };
    for (const fn of g.docOn.click || []) { fn(ev); if (!through) break; }
    (g.docOn.pointerup || []).forEach((fn) => fn({}));
    return through; };
  const resolve = () => btnOf(g.card()[0], "Resolve");
  g.send(OPEN("m1")); now += 300;
  ok(!press(resolve()) && /just come up/.test(said()), "a press on Resolve just after it opened does nothing, and says so");
  ok(press(resolve(), { key: true }), "a key's press counts");
  ok(!press(btnOf(g.card()[0], "\u203a")), "nor does one on Next, when it was not the reader who stepped here");
  now += 201;
  ok(press(resolve()), "half a second after it opened it counts");
  g.send(OPEN("m2")); now += 100;
  ok(g.card()[0].getAttribute("data-mark-id") === "m2" && !press(resolve()), "another comment's card in its place starts again");
  now += 501;
  ok(!press(resolve(), { up: () => { g.send(OPEN("m1")); now += 501; return resolve(); } }), "a press that began on the card before is not for this one");
  g.dispatched.length = 0; g.send({ type: "artifact-comment-press" });
  ok(g.card().length === 0 && g.dispatched.some((e) => e.type === "ream-moved"), "the questions hear of a card that went away");
  g.send(OPEN("m1")); g.dispatched.length = 0; g.press(g.panel);
  ok(g.card().length === 0 && !g.dispatched.length, "but not when the reader's press beside it put it away");
  // Stepped to with Next: the arrows count at once, what settles something does not.
  g.send(OPEN("m1")); now += 600; btnOf(g.card()[0], "\u203a").on.click();
  const at = { type: "artifact-mark-at", id: "m2", rect: { top: 300, left: 10, width: 60, height: 18 } };
  g.send(at); g.clk.advance(200); g.send(at); now += 50;
  ok(g.card()[0]?.getAttribute("data-mark-id") === "m2", "Next brought the second comment's card");
  ok(!press(resolve()), "but Resolve on that card waits");
  ok(press(btnOf(g.card()[0], "\u2039")), "Back and Forward count at once on a card the reader stepped to");
  Date.now = real; }
// Drawn anew by a refresh: the same words in the same place are no change, others are.
{ const real = Date.now; let now = 1e6; Date.now = () => now;
  const lis = [threadLi("m2", { note: "Say more", settle: true })], g = build({ marks: HMARKS, threads: lis });
  const make = g.doc.createElement; let x = 0;
  g.doc.createElement = (t) => { const n = make(t); const left = x; n.getBoundingClientRect = () => ({ left, top: 0, width: 10, height: 10 });
    // As in a browser, a box's text is that of everything in it.
    if (t === "div") Object.defineProperty(n, "textContent", { get: () => n.children.map(text).join(""), set() {} });
    return n; };
  lis[0].querySelectorAll("form.creply").forEach((f) => f.parentNode.removeChild(f));
  const again = () => (g.docOn["ream-marks"] || []).forEach((fn) => fn({ detail: JSON.parse(HMARKS) }));
  const press = () => { let through = true; const b = btnOf(g.card()[0], "Resolve");
    (g.docOn.pointerdown || []).forEach((fn) => fn({ target: b, button: 0, timeStamp: now }));
    for (const fn of g.docOn.click || []) { fn({ target: b, detail: 1, timeStamp: now, preventDefault() { through = false; }, stopImmediatePropagation() {} }); if (!through) break; }
    (g.docOn.pointerup || []).forEach((fn) => fn({})); return through; };
  g.send({ ...HOV("m2"), type: "artifact-mark-open" }); now += 600;
  again(); ok(press(), "a card drawn anew as it was takes a press at once");
  x = 5; again(); ok(!press(), "one drawn elsewhere does not");
  now += 600; ok(press(), "until it has stood for half a second");
  lis[0].querySelector(".bubbles").appendChild(Object.assign(el("li"), { textContent: "A new word" }));
  again(); ok(!press(), "nor one with other words in it");
  Date.now = real; }

// THE PANEL AND WHAT THE PAGE MOVES IN IT, with /gallery.js running as well. Rows of 40 under one
// another, 60 more for one that is open, with a summary and a Resolve each; the clock is held still.
function guarded(ids = ["m1", "m2"], more = {}) {
  const real = Date.now, t = { now: 1e6, scrolled: 0, open: new Set() }; Date.now = () => t.now;
  const drawn = globalThis.requestAnimationFrame;
  t.done = () => { Date.now = real; globalThis.requestAnimationFrame = drawn; };
  // From here on nothing is drawn until `paint`: a busy thread, or a tab in the background.
  t.still = () => { let next = []; globalThis.requestAnimationFrame = (fn) => { next.push(fn); };
    t.paint = () => { for (let i = 0; i < 2; i++) { const now = next; next = []; now.forEach((fn) => fn()); } }; };
  const rows = ids.map((id) => threadLi(id, { settle: true })), ctl = (li, tag, cls, dy) => { const n = el(tag); n.tagName = tag.toUpperCase(); n.className = cls;
    n.closest = (q) => (q.split(",").includes("#comments") ? t.g.panel : q === "label" || q === "[data-decision-id]" ? null
      : q.split(",").some((x) => x === tag || (cls && x === "." + cls)) ? n : null);
    n.getBoundingClientRect = () => { let y = t.g_unplaced.hidden ? 0 : 20;
      for (const r of t.list.children) { if (r === li) break; y += t.open.has(r) ? 100 : 40; }
      return { left: 0, top: y + dy() - t.scrolled, width: 100, height: 30 }; };
    return n; };
  rows.forEach((li) => { li.crow = ctl(li, "summary", "crow", () => 0); li.resolve = ctl(li, "button", "", () => (t.open.has(li) ? 60 : 0)); });
  t.g = build({ ...more, marks: HMARKS, threads: rows, guard: ({ panel, tlist, unplacedEl }) => {
    t.list = tlist; t.g_unplaced = unplacedEl; panel.getBoundingClientRect = () => ({ left: 600, top: 48, width: 384, height: 600 });
    const was = panel.querySelectorAll; panel.querySelectorAll = (q) => (q.startsWith("label,button") ? tlist.children.flatMap((li) => [li.crow, li.resolve]) : was(q)); } });
  const fire = (type, ev) => { for (const fn of t.g.docOn[type] || []) { fn(ev); if (ev.stopped) return; } (t.g.winOn[type] || []).forEach((fn) => fn(ev)); };
  // Whether a press got through; `up` where it is let go, after `held` ms and `between`; `at` the
  // time its events carry, where that is not the time they are heard.
  t.press = (b, { key = false, up = b, held = 0, between = () => {}, at = null } = {}) => {
    if (!key) fire("pointerdown", { target: b, button: 0, timeStamp: at ?? t.now });
    t.now += held; between();
    const ev = { target: up, detail: key ? 0 : 1, timeStamp: at ?? t.now, preventDefault() { ev.stopped = true; }, stopImmediatePropagation() { ev.stopped = true; } };
    fire("click", ev); return !ev.stopped; };
  // The row opens once the click is over, as a browser does it.
  t.toggle = (li) => { const r = t.press(li.crow); if (r) t.open.has(li) ? t.open.delete(li) : t.open.add(li); return r; };
  t.order = (...order) => t.g.send({ type: "artifact-marks-placed", unplaced: [], order });
  t.said = () => { const h = t.g.docBody.children.find((c) => c.className === "cchordhint"); return h ? h.textContent : ""; };
  t.rows = rows; t.scroll = () => (t.g.winCapture.scroll || []).forEach((fn) => fn({}));
  return t;
}
{ const t = guarded(), [a, b] = t.rows;
  t.order("m1", "m2"); t.now += 600;
  ok(t.press(a.resolve), "a panel that stands takes a press");
  t.order("m1", "m2"); ok(t.press(a.resolve), "a report that moves nothing holds nothing back");
  t.order("m2", "m1");
  ok(t.list.children[0] === b && !t.press(b.resolve) && /just moved/.test(t.said()), "sorted again by the page, Resolve takes no press, and the gallery says so");
  t.now += 499; ok(!t.press(b.resolve), "for half a second");
  ok(!t.press(b.resolve, { held: 600 }), "nor when the finger is lifted later");
  ok(t.press(b.resolve, { key: true }), "a key's press counts");
  t.now += 1; ok(t.press(b.resolve), "then it takes one again");
  t.done(); }
{ const t = guarded(), [a, b] = t.rows; t.order("m1", "m2"); t.now += 600;
  ok(!t.press(a.resolve, { up: b.resolve, held: 600, between: () => t.order("m2", "m1") }), "a press ends on the button it began on");
  t.done(); }
{ const t = guarded(), [a] = t.rows; t.order("m1", "m2"); t.now += 600;
  t.g.send({ type: "artifact-marks-placed", unplaced: ["m1"], order: ["m1", "m2"] });
  ok(!t.g_unplaced.hidden && !t.press(a.resolve), "the line about marks not placed moves the list too");
  ok(t.press(a.crow), "opening a row changes nothing, so it never waits");
  t.done(); }
{ const t = guarded(), [a, b] = t.rows; t.order("m1", "m2"); t.now += 600;
  ok(t.toggle(a) && t.press(a.resolve), "a row opened by the reader: Resolve at once is not refused");
  t.toggle(b); t.g.send({ type: "artifact-mark-leave" });
  ok(t.press(b.resolve), "nor when the page says something in between");
  t.toggle(a); t.order("m1", "m2"); ok(t.press(b.resolve), "nor when it reports the order it had");
  t.scrolled = 30; t.scroll(); ok(t.press(b.resolve), "nor after scrolling the list");
  t.scrolled = 60; ok(t.press(b.resolve), "announced or not");
  t.done(); }
{ const t = guarded(), [a, b] = t.rows; t.order("m1", "m2"); t.now += 600;
  t.list.children.splice(t.list.children.indexOf(a), 1);
  (t.g.docOn["ream-marks"] || []).forEach((fn) => fn({ detail: JSON.parse(HMARKS) }));
  ok(!t.press(b.resolve), "a refresh that moved the list holds a press back");
  t.done(); }
{ const t = guarded(), [a] = t.rows; t.order("m1", "m2"); t.now += 600;
  let left = 100; const make = t.g.doc.createElement;
  t.g.doc.createElement = (x) => { const n = make(x); n.getBoundingClientRect = () => ({ left, top: 100, width: 300, height: 200 }); return n; };
  t.g.doc.querySelector = ((was) => (q) => (q === ".hovercard" ? t.g.card()[0] || null : was(q)))(t.g.doc.querySelector);
  t.g.send({ ...HOV("m1"), type: "artifact-mark-open" }); t.g.send({ type: "artifact-comment-press" });
  ok(t.press(a.resolve), "a card beside the panel that goes away uncovers nothing in it");
  left = 500; t.g.send({ ...HOV("m1"), type: "artifact-mark-open" }); t.g.send({ type: "artifact-comment-press" });
  ok(!t.press(a.resolve), "one that lay over it does");
  t.done(); }

// THE WRITING CARD. Opened again by the page with the words that were kept, its Send is on at
// once; it waits as the questions do. `height` is the card's own.
function writing() {
  const t = guarded(), bar = t.g.bar, send = t.g.wform.querySelector("button"), box = t.g.wform.querySelector("[name=body]");
  t.height = 90; const at = (dy, h) => () => bar.hidden ? { left: 0, top: 0, width: 0, height: 0 }
    : { left: parseFloat(bar.style.left) || 0, top: (parseFloat(bar.style.top) || 0) + dy() - t.scrolled, width: 100, height: h() };
  send.tagName = "BUTTON"; bar.getBoundingClientRect = at(() => 0, () => t.height); send.getBoundingClientRect = at(() => t.height - 30, () => 30);
  bar.querySelectorAll = () => [send];
  send.closest = (q) => (/^\.wcard|,\.wcard/.test(q) ? bar : q.split(",").includes("button") ? send : null);
  t.g.doc.querySelector = ((was) => (q) => (q === ".wcard" ? bar : q === ".wcard.wsheet" ? (bar.classList.contains("wsheet") ? bar : null) : was(q)))(t.g.doc.querySelector);
  t.write = (v) => { box.value = v; box.on.input({}); (t.g.winOn.input || []).forEach((fn) => fn({})); };
  t.wait = () => { t.g.clk.advance(0); t.now += 600; };
  t.g.send(SEL); t.wait();
  return Object.assign(t, { bar, send, box });
}
const REOPEN = { type: "artifact-draft-open", id: 0, rect: { top: 300, left: 10, width: 60, height: 18 }, edge: 700 };
{ const t = writing(); t.write("half a thought");
  ok(t.press(t.send), "words the reader typed: Send at once is not refused");
  t.g.send({ type: "artifact-comment-press" }); t.wait();
  ok(t.bar.hidden && t.box.value === "", "put by");
  t.g.send(REOPEN);
  ok(!t.bar.hidden && t.box.value === "half a thought" && !t.send.disabled, "the page opens it again, with its words and Send on");
  ok(!t.press(t.send) && /just moved/.test(t.said()), "Send takes no press, and the gallery says so");
  ok(t.box.value === "half a thought" && !t.bar.hidden, "and nothing typed is lost");
  ok(t.press(t.send, { key: true }), "a key's press counts");
  t.now += 499; ok(!t.press(t.send), "it waits half a second");
  t.now += 1; ok(t.press(t.send), "and no longer");
  t.g.send({ ...SEL, rect: { ...SEL.rect, top: 200 } }); t.now += 600;
  t.done(); }
{ const t = writing(); t.write("words");
  t.g.send({ ...SEL, rect: { ...SEL.rect, top: 200 } });
  ok(!t.press(t.send), "moved by the page, it waits again"); t.done(); }
{ const t = writing(); t.g.doc.activeElement = t.g.iframe;
  t.g.send({ type: "artifact-comment-type", key: "k" });
  ok(!t.send.disabled && !t.press(t.send), "a letter the page puts in turns Send on, and it waits"); t.done(); }
{ const t = writing(); t.write("words"); t.height = 130;
  t.g.wform.querySelector(".cpics-say") || t.g.wform.appendChild(Object.assign(el("p"), { className: "cpics-say" }));
  t.g.win.innerWidth = 1100; (t.g.winOn.resize || []).forEach((fn) => fn({})); t.wait();
  ok(t.press(t.send), "a change of the reader's own is not held against a press long after it");
  t.g.send({ type: "artifact-comment-press" }); t.wait();
  ok(t.press(t.rows[0].resolve), "nor is a card that went"); t.done(); }
{ const t = writing(); t.g.win.innerWidth = 390; t.g.send({ ...SEL, rect: { ...SEL.rect, top: 200 } }); t.wait();
  ok(t.press(t.rows[0].resolve), "on a phone the list under the card's sheet takes a press");
  t.g.send({ type: "artifact-comment-press" });
  ok(!t.press(t.rows[0].resolve), "but not just after the page put that sheet away"); t.done(); }

// A comment pressed in the panel takes the page to its anchor: the frame is told which
// mark, and its answer scrolls this page there.
{ const g = build({ marks: EMARKS, threads: [threadLi("e1")] });
  const t = g.tlist.children[0];
  const inside = { closest: (sel) => (sel === "#comments li.thread" ? t : sel.startsWith("a,") ? null : null) };
  g.framePosts.length = 0;
  g.tap(inside);
  ok(g.framePosts.length === 1 && g.framePosts[0][0].type === "artifact-mark-show" && g.framePosts[0][0].id === "e1"
     && g.framePosts[0][1] === "https://abc.tenfourty.com", "pressing a thread names its mark to the frame, on its origin");
  g.send({ type: "artifact-mark-at", id: "e1", rect: { top: 900, left: 10, width: 100, height: 20 } });
  ok(g.scrolls.length === 1 && g.scrolls[0].top === 50 + 100 + 900 - 700 / 3, "the frame's answer scrolls this page to it: " + JSON.stringify(g.scrolls));
  g.send({ type: "artifact-mark-at", id: "invented", rect: { top: 1, left: 0, width: 1, height: 1 } });
  g.send({ type: "artifact-mark-at", id: "e1", rect: { top: 5 } }, { origin: "https://evil.example" });
  ok(g.scrolls.length === 1, "an unknown mark, or another origin, scrolls nothing");
  g.framePosts.length = 0;
  g.tap({ closest: (sel) => (sel === "#comments li.thread" ? t : sel.startsWith("a,") ? {} : null) });
  ok(g.framePosts.length === 0, "a press on a link, field or button in the thread is left to it"); }

// A WINDOW-HIGH FRAME (16 Nov 2026: a page declares <meta name="ream-frame" content="viewport">,
// gallery.js sets data-frame="viewport" on the frame). It scrolls itself, as in full
// screen, so the pill goes by where the frame shows the words (vt/vl), in page
// coordinates because this page scrolls too; there are no pin badges; and jumping to a
// comment only brings the frame up under the bar.
{ const g = build({ frameAttr: "viewport" });
  g.send({ ...SEL, rect: { ...SEL.rect, top: 900, vt: 30, vl: 10 } });
  ok(g.bar.hidden === false && g.bar.style.position === "" && g.bar.style.top === "208px" && g.bar.style.left === "30px",
     "a window-high frame puts the card by where the frame shows the words, in page coordinates: " + g.bar.style.top + " " + g.bar.style.left);
}
{ const g = build({ frameAttr: "content" });
  g.send({ ...SEL, rect: { ...SEL.rect, top: 900, vt: 30, vl: 10 } });
  ok(g.bar.style.top === "648px", "(control) any other data-frame is the ordinary frame, placed by page offsets, kept in the window: " + g.bar.style.top); }
{ const g = build({ marks: EMARKS, threads: [threadLi("e1")], frameAttr: "viewport" });
  g.extra[".bar.bleed"] = { getBoundingClientRect: () => ({ height: 48 }) };
  const t = g.tlist.children[0];
  g.tap({ closest: (sel) => (sel === "#comments li.thread" ? t : null) });
  g.send({ type: "artifact-mark-at", id: "e1", rect: { top: 900, left: 10, width: 100, height: 20 } });
  ok(g.scrolls.length === 1 && g.scrolls[0].top === 50 + 100 - 48, "jumping to a comment only brings the window-high frame under the bar: " + JSON.stringify(g.scrolls)); }
{ const g = build({ marks: EMARKS, threads: [threadLi("e1")], frameAttr: "viewport" });
  const t = g.tlist.children[0];
  g.tap({ closest: (sel) => (sel === "#comments li.thread" ? t : null) });
  g.send({ type: "artifact-mark-at", id: "e1", rect: { top: 900, left: 10, width: 100, height: 20 } });
  ok(g.scrolls.length === 1 && g.scrolls[0].top === 150, "with no bar to measure it goes to the frame's own top: " + JSON.stringify(g.scrolls)); }

// Back and Forward on the card: the open comments in page order (the frame's `order`), settled ones
// skipped, greyed at the ends, a step closes the card, scrolls there and opens the next card.
const ORDER = { type: "artifact-marks-placed", placed: ["h1", "m2", "m9", "m1"], unplaced: [], order: ["h1", "m2", "m9", "m1"] };
const navOf = (c) => ({ prev: btnOf(c, "‹"), next: btnOf(c, "›"), count: c.querySelector(".hccount") });
const cardFor = (g, id) => { g.send(HOV(id)); g.clk.advance(150); return g.card()[0]; };
{ const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(STATE); g.send(ORDER);
  const c = cardFor(g, "m2"), n = navOf(c);
  ok(n.prev && n.next && n.prev.getAttribute("aria-label") === "Previous comment" && n.next.getAttribute("aria-label") === "Next comment",
     "the card has Previous and Next buttons with their labels");
  ok(n.count.textContent === "2 of 3", "N of M sits between them, and a mark with no thread in the panel (m9) is not counted");
  ok(!n.prev.disabled && !n.next.disabled, "both are live in the middle");
  ok(c.querySelector(".hchead") && c.querySelector(".hchead").children.includes(c.querySelector(".ckind")), "the arrows sit in the header beside the kind label");
  ok(c.querySelector(".hcact").children.map((b) => b.textContent).join(" · ") === "Resolve", "and the card's actions follow its thread");
  const before = g.framePosts.length;
  n.next.on.click({});
  ok(g.card().length === 0, "Next closes this card");
  const [msg, org] = g.framePosts[g.framePosts.length - 1];
  ok(g.framePosts.length === before + 1 && msg.type === "artifact-mark-show" && msg.id === "m1" && org === "https://abc.tenfourty.com",
     "and asks the frame to show the next open comment in page order (skipping m9), to its own origin");
  g.send({ type: "artifact-mark-at", id: "m1", rect: { top: 400, left: 5, width: 50, height: 10 } }, { origin: "https://evil.example" });
  g.send({ type: "artifact-mark-at", id: "m1", rect: { top: 400, left: 5, width: 50, height: 10 } }, { source: {} });
  ok(g.scrolls.length === 0, "an answer from another origin or window scrolls nothing");
  g.send({ type: "artifact-mark-at", id: "m1", rect: { top: 400, left: 5, width: 50, height: 10 } });
  ok(g.scrolls.length === 1 && g.card().length === 0, "the real answer scrolls the page there, the card waits for the scroll to settle");
  g.scroll(); g.clk.advance(100); g.scroll(); g.clk.advance(100);
  ok(g.card().length === 0 && g.framePosts.length === before + 1, "scroll events during the step neither close nor reopen anything");
  g.clk.advance(60);
  ok(g.framePosts.length === before + 2 && g.framePosts[before + 1][0].id === "m1", "once settled the frame is asked once more for where it is");
  g.send({ type: "artifact-mark-at", id: "m1", rect: { top: 80, left: 5, width: 50, height: 10 } });
  ok(g.card().length === 1 && g.card()[0].getAttribute("data-mark-id") === "m1", "and that comment's card opens");
  const n2 = navOf(g.card()[0]);
  ok(n2.count.textContent === "3 of 3" && n2.next.disabled === true && !n2.prev.disabled, "at the last, Next is greyed");
  ok(g.scrolls.length === 1, "the second answer does not scroll again"); }
{ const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(STATE); g.send(ORDER);
  const n = navOf(cardFor(g, "h1"));
  ok(n.count.textContent === "1 of 3" && n.prev.disabled === true && !n.next.disabled, "at the first, Previous is greyed");
  ok(n.prev.on.click === undefined && g.framePosts.every(([m]) => m.type !== "artifact-mark-show"), "and a greyed arrow has no action"); }
{ const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(STATE); g.send(ORDER);
  g.tlist.children[1].classList.add("settled");
  const c = cardFor(g, "h1"), n = navOf(c);
  ok(n.count.textContent === "1 of 2", "a settled comment is not counted: " + n.count.textContent);
  n.next.on.click({});
  ok(g.framePosts[g.framePosts.length - 1][0].id === "m1", "and Next skips it"); }
{ const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(STATE);
  const c = cardFor(g, "m2");
  ok(navOf(c).count.textContent === "2 of 3", "with no order from the page the arrows still show, over the panel's own open comments: " + navOf(c).count.textContent);
  g.send(LEAVE); g.clk.advance(300);
  g.send({ ...ORDER, order: ["m2", 7, null, "m1"] }, { origin: "https://evil.example" });
  ok(cardFor(g, "m2").querySelector(".hccount").textContent === "2 of 3", "an order from another origin is ignored");
  g.send({ ...ORDER, order: ["m2", 7, null, "m1"] });
  g.send(LEAVE); g.clk.advance(300);
  ok(cardFor(g, "m2").querySelector(".hccount").textContent === "1 of 2", "non-string ids in an order are dropped"); }
{ const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(STATE); g.send(ORDER);
  navOf(cardFor(g, "m2")).next.on.click({});
  g.press({}); g.send({ type: "artifact-mark-at", id: "m1", rect: { top: 80, left: 5, width: 50, height: 10 } });
  g.clk.advance(300); g.send({ type: "artifact-mark-at", id: "m1", rect: { top: 80, left: 5, width: 50, height: 10 } });
  ok(g.card().length === 0, "a press elsewhere during a step cancels the card that was coming"); }

{ // A window-high frame scrolls itself where this page cannot follow it, so a step opens no card
  // there, as in full screen: the frame shows the words, and this page only brings it under the bar.
  const g = build({ marks: HMARKS, threads: hthreads(), frameAttr: "viewport" });
  g.send(STATE); g.send(ORDER);
  const c = cardFor(g, "m2");
  ok(c && navOf(c).next, "(setup) a hover card with arrows opens on a window-high frame");
  navOf(c).next.on.click({});
  const before = g.framePosts.length;
  g.send({ type: "artifact-mark-at", id: "m1", rect: { top: 400, left: 5, width: 50, height: 10 } });
  ok(g.scrolls.length === 1 && g.scrolls[0].top === 150, "a step on a window-high frame brings the frame up: " + JSON.stringify(g.scrolls));
  g.clk.advance(300);
  ok(g.framePosts.length === before, "and never asks again where the mark is once settled");
  g.send({ type: "artifact-mark-at", id: "m1", rect: { top: 80, left: 5, width: 50, height: 10 } });
  ok(g.card().length === 0, "and opens no card there, whatever the frame answers later"); }

// THE PANEL IN PAGE ORDER: whole-page comments first, then the placed threads top to bottom, then the unplaced.
{ const whole = threadLi("w1");
  const g = build({ marks: HMARKS, threads: [threadLi("m1", { kind: "remove" }), threadLi("m2", { kind: "remove" }), threadLi("m9", { kind: "remove" }), whole, threadLi("h1", { kind: "remove" })] });
  const ids = () => g.tlist.children.map((c) => c.getAttribute("data-mark-id")).join();
  g.send(STATE);
  ok(ids() === "m1,m2,m9,w1,h1", "before the page reports, the panel is as the server sent it");
  g.send({ type: "artifact-marks-placed", placed: ["h1", "m2", "m1"], unplaced: ["m9"], order: ["h1", "m2", "m1"] });
  ok(ids() === "w1,h1,m2,m1,m9", "after the report: whole page first, placed ones in page order, the unplaced last: " + ids());
  g.send({ type: "artifact-marks-placed", placed: ["m1", "m2", "h1"], unplaced: ["m9"], order: ["m1", "m2", "h1"] }, { origin: "https://evil.example" });
  ok(ids() === "w1,h1,m2,m1,m9", "a report from another origin reorders nothing");
  g.send({ type: "artifact-marks-placed", placed: ["m1", "m2", "h1"], unplaced: ["m9"], order: ["m1", "m2", "h1"] });
  ok(ids() === "w1,m1,m2,h1,m9", "and each new report re-sorts: " + ids());
  const c = cardFor(g, "m2");
  ok(c.querySelector(".hccount").textContent === "2 of 3", "Back and Forward follow the same order"); }

// THE CARD DOES WHAT THE PANEL DOES (9 Nov 2026): reply in place, settle, reopen, no Open, an outdated
// comment that says so.
const REAL = (id, opts = {}) => { const li = threadLi(id, opts); li.html = "<li>real</li>"; TPLS.set("<li>real</li>", li); return li; };
{ const fetches = [];
  const g = build({ marks: HMARKS, threads: hthreads(), fetchImpl: (url, o) => { fetches.push([url, o]);
    return Promise.resolve({ status: 201, json: async () => ({ html: "<li>real</li>", thread_root: "m2",
      marks: [{ id: "m2", kind: "comment", quote: "the rest", anchor: SEL.anchor }] }) }); } });
  const repl = REAL("m2", { note: "Say more", settle: true });
  g.send(HOV("m2")); g.clk.advance(150);
  const [c] = g.card(), fm = c.querySelector("form.creply"), box = c.querySelector("[name=body]");
  box.value = "Here is my answer";
  g.submit(fm); await tick(); await tick(); await tick();
  ok(fetches.length === 1 && fetches[0][0] === "/c/abc" && fetches[0][1].method === "POST" && fetches[0][1].credentials === "same-origin",
     "a reply typed in the card is POSTed to the thread's own form action");
  ok(fetches[0][1].body.form === fm, "carrying the card's own form (its text and thread root)");
  ok(g.tlist.children[1] === repl, "the panel's thread is replaced by the server's");
  ok(g.card().length === 1 && g.card()[0] !== c && g.card()[0].getAttribute("data-mark-id") === "m2",
     "and the card is drawn again from it, still beside the words");
  ok(g.card()[0].style.left === "30px", "in the same place"); }
{ const fetches = [];
  const g = build({ marks: HMARKS, threads: hthreads(), fetchImpl: (url, o) => { fetches.push([url, o]); return Promise.resolve({ ok: false, type: "opaqueredirect", status: 0 }); } });
  g.docOn["ream-refresh"] = [(e) => { e.detail.handled = true; }];
  g.send(HOV("m2")); g.clk.advance(150);
  const [c] = g.card();
  ok(btnOf(c, "Resolve") && !btnOf(c, "Reopen"), "an open thread's card offers Resolve");
  c.querySelector("[name=body]").value = "half a reply";
  g.framePosts.length = 0;
  btnOf(c, "Resolve").on.click({}); await tick(); await tick();
  ok(fetches.length === 1 && fetches[0][0] === "/c/m2/resolve" && fetches[0][1].method === "POST" && fetches[0][1].redirect === "manual",
     "Resolve posts the panel's own resolve action, without following its redirect");
  ok(g.dispatched.filter((e) => e.type === "ream-refresh").length === 1, "then the panel is asked to refresh");
  ok(g.tlist.children.find((l) => l.getAttribute("data-mark-id") === "m2").querySelector("form.cresolve").submitted === 0, "no plain form submit on success");
  ok(g.card().length === 0 && g.framePosts.some(([m]) => m.type === "artifact-mark-show" && m.id === "h1"),
     "the card goes, and the page is asked for the next open comment");
  const t = toastOf(g);
  ok(t && t.children[0].textContent === "Resolved \u00b7" && t.children[1].textContent === "Undo", "a toast says Resolved and offers Undo");
  const swap = (li) => { const i = g.tlist.children.findIndex((l) => l.getAttribute("data-mark-id") === "m2"); g.tlist.children[i] = li; li.parentNode = g.tlist; };
  swap(threadLi("m2", { note: "Say more", reply: false, reopen: true }));
  g.docOn["ream-marks"].forEach((fn) => fn({ detail: JSON.parse(HMARKS).filter((m) => m.id !== "m2") }));
  t.children[1].on.click({}); await tick(); await tick();
  ok(fetches.length === 2 && fetches[1][0] === "/c/m2/reopen" && !toastOf(g), "Undo posts the reopen action and the toast goes");
  swap(threadLi("m2", { note: "Say more", settle: true }));
  g.docOn["ream-marks"].forEach((fn) => fn({ detail: JSON.parse(HMARKS) }));
  ok(g.tlist.children.find((l) => l.getAttribute("data-mark-id") === "m2").querySelector("[name=body]").value === "half a reply",
     "the half-typed reply is back with it");
  g.framePosts.length = 0;
  g.send({ type: "artifact-marks-placed", placed: ["m1", "m2"], unplaced: [], order: ["m1", "m2"], rects: [] });
  ok(g.framePosts.some(([m]) => m.type === "artifact-mark-show" && m.id === "m2"), "and once its mark is placed, its card is asked for again"); }
{ // The last open comment: the card closes and nothing else opens.
  const g = build({ marks: HMARKS, threads: [threadLi("m2", { note: "Say more", settle: true })], fetchImpl: () => Promise.resolve({ ok: false, type: "opaqueredirect", status: 0 }) });
  g.docOn["ream-refresh"] = [(e) => { e.detail.handled = true; }];
  g.send(HOV("m2")); g.clk.advance(150); g.framePosts.length = 0;
  btnOf(g.card()[0], "Resolve").on.click({}); await tick(); await tick();
  ok(g.card().length === 0 && !g.framePosts.some(([m]) => m.type === "artifact-mark-show"), "after the last open comment the card closes"); }
{ // Reopen on a resolved thread's card (it was resolved under an open card): redrawn in place.
  const g = build({ marks: HMARKS, threads: [threadLi("m2", { note: "Say more", reply: false, reopen: true })], fetchImpl: () => Promise.resolve({ ok: false, type: "opaqueredirect", status: 0 }) });
  g.docOn["ream-refresh"] = [(e) => { e.detail.handled = true; }];
  g.send(HOV("m2")); g.clk.advance(150);
  btnOf(g.card()[0], "Reopen").on.click({}); await tick(); await tick();
  const li = threadLi("m2", { note: "Say more", settle: true }); g.tlist.children[0] = li; li.parentNode = g.tlist;
  g.docOn["ream-marks"].forEach((fn) => fn({ detail: JSON.parse(HMARKS) }));
  ok(g.card().length === 1 && btnOf(g.card()[0], "Resolve") && !toastOf(g), "a reopened thread's card is redrawn with Resolve, and no toast"); }
{ // Pressed in the panel: in place too, and the keyboard lands on the next thread's button.
  const fetches = [];
  const g = build({ marks: HMARKS, threads: [threadLi("m1", { settle: true }), threadLi("m2", { settle: true })],
    fetchImpl: (url, o) => { fetches.push(url); return Promise.resolve({ ok: false, type: "opaqueredirect", status: 0 }); } });
  g.docOn["ream-refresh"] = [(e) => { e.detail.handled = true; }];
  const withButton = (li) => { const f = li.querySelector("form.cresolve"), b = el("button"); b.focused = 0; b.focus = () => { b.focused++; }; f.appendChild(b);
    const q = li.querySelector; li.querySelector = (x) => (/^form\.cresolve button/.test(x) ? b : q.call(li, x)); return b; };
  const b2 = withButton(g.tlist.children[1]);
  const first = g.tlist.children[0], pf = first.querySelector("form.cresolve"); pf.closest = (sel) => (sel === "li.thread" ? first : null);
  const ev = g.submit(pf); await tick(); await tick();
  ok(ev.prevented && fetches[0] === "/c/m1/resolve" && toastOf(g), "Resolve in the panel posts in place and offers Undo");
  g.tlist.children.shift(); g.docOn["ream-marks"].forEach((fn) => fn({ detail: JSON.parse(HMARKS).slice(1) }));
  ok(b2.focused === 1, "and the next open thread's Resolve has the keyboard"); }
{ // No live loop to answer the refresh: the page reloads, which is what the panel's form did.
  let reloaded = 0; const g = build({ marks: HMARKS, threads: hthreads(), fetchImpl: () => Promise.resolve({ ok: true, status: 200 }) });
  g.location.reload = () => { reloaded++; };
  g.docOn["ream-refresh"] = [];
  g.send(HOV("m2")); g.clk.advance(150);
  btnOf(g.card()[0], "Resolve").on.click({}); await tick(); await tick();
  ok(reloaded === 1, "with nothing answering ream-refresh the page reloads"); }
{ // A failed post falls back to the panel's own form submit, and the button comes back.
  const g = build({ marks: HMARKS, threads: hthreads(), fetchImpl: () => Promise.reject(new Error("net")) });
  g.send(HOV("m2")); g.clk.advance(150);
  const b = btnOf(g.card()[0], "Resolve"); b.on.click({}); await tick(); await tick();
  ok(g.tlist.children[1].querySelector("form.cresolve").submitted === 1 && b.disabled === false,
     "a failed post falls back to the panel's form, so nothing is lost"); }
{ // A reply being written is kept when the panel refreshes under the card (an agent's reply, say).
  const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(HOV("m2")); g.clk.advance(150);
  const [c] = g.card(), box = c.querySelector("[name=body]"); box.value = "half";
  g.docOn["ream-marks"].forEach((fn) => fn({ detail: JSON.parse(HMARKS) }));
  ok(g.card()[0] === c && c.querySelector("[name=body]").value === "half", "a refresh does not redraw a card with a reply in progress");
  box.value = "";
  g.docOn["ream-marks"].forEach((fn) => fn({ detail: JSON.parse(HMARKS) }));
  ok(g.card().length === 1 && g.card()[0] !== c, "an idle card is redrawn from the refreshed panel"); }
{ const g = build({ marks: HMARKS, threads: [threadLi("m1", { kind: "remove" }), threadLi("m2"), threadLi("h1"), threadLi("gone1", { outdated: true, note: "Old" })] });
  const li = g.tlist.children[3], hit = () => g.tap({ closest: (sel) => (sel === "#comments li.thread" ? li : null) });
  g.framePosts.length = 0; hit();
  const note = li.querySelector(".cgone");
  ok(note && note.tag === "p" && note.textContent === "The words this comment pointed at are no longer on the page." && note.getAttribute("role") === "status",
     "pressing an outdated comment says plainly, in a status line, that its words are no longer on the page");
  ok(g.framePosts.length === 0, "and sends the frame nothing");
  hit(); ok(li.querySelectorAll(".cgone").length === 1, "pressing it again does not say it twice");
  const plain = g.tlist.children[0]; g.tap({ closest: (sel) => (sel === "#comments li.thread" ? plain : null) });
  ok(!plain.querySelector(".cgone") && g.framePosts.length === 1, "a comment with a mark still goes to its passage, with no note"); }
{ // Back and Forward leave the keyboard in the card.
  const g = build({ marks: HMARKS, threads: hthreads() });
  g.send(STATE); g.send(ORDER);
  navOf(cardFor(g, "m2")).next.on.click({});
  g.send({ type: "artifact-mark-at", id: "m1", rect: { top: 30, left: 10, width: 60, height: 18 } }); g.clk.advance(150);
  g.send({ type: "artifact-mark-at", id: "m1", rect: { top: 30, left: 10, width: 60, height: 18 } });
  ok(g.card().length === 1 && g.card()[0].focused === true && g.card()[0].getAttribute("tabindex") === "-1", "a card reached by Back or Forward takes the keyboard's focus"); }

// A press on the body text of a LATER comment in a thread jumps, like a press on its quote: nothing in the
// thread's markup (list, bubbles, paragraphs) is a link, field, button, form or label.
{ const t = threadLi("e1", { kind: "remove" });
  const g = build({ marks: EMARKS, threads: [t] });
  const later = el("li"); later.className = "cmt agent"; const lp = el("p"); lp.textContent = "A reply"; later.appendChild(lp);
  t.querySelector(".bubbles").appendChild(later);
  g.framePosts.length = 0;
  g.tap({ closest: (sel) => (sel === "#comments li.thread" ? t : lp.closest(sel)) });
  ok(g.framePosts.length === 1 && g.framePosts[0][0].id === "e1", "a press on a later comment's text names the thread's mark"); }
// DELETING YOUR OWN COMMENT (9 Nov 2026): the Delete form in a bubble, in the panel or in the card's copy,
// is posted with fetch; a toast offers Undo for about fifteen seconds; the panel is refreshed.
const withDelete = (li, cid) => { const f = el("form"); f.className = "cdel"; f.setAttribute("action", "/c/" + cid + "/delete");
  li.querySelector(".cmt").appendChild(f); return f; };
{ const fetches = [];
  const g = build({ marks: HMARKS, threads: hthreads(), fetchImpl: (url, o) => { fetches.push([url, o]); return Promise.resolve({ ok: true, status: 200 }); } });
  g.docOn["ream-refresh"] = [(e) => { e.detail.handled = true; }];
  const fm = withDelete(g.tlist.children[1], "c9");
  const ev = g.submit(fm); await tick(); await tick();
  ok(ev.prevented && fetches.length === 1 && fetches[0][0] === "/c/c9/delete" && fetches[0][1].method === "POST"
     && fetches[0][1].headers.Accept === "application/json" && fetches[0][1].credentials === "same-origin",
     "Delete posts the comment's delete action as JSON, with the cookie");
  ok(g.dispatched.some((e) => e.type === "ream-refresh"), "then the panel is asked to refresh");
  const t = toastOf(g);
  ok(t && t.children[0].textContent === "Deleted \u00b7" && t.children[1].textContent === "Undo", "a toast says Deleted and offers Undo");
  g.clk.advance(14000); ok(toastOf(g) === t, "it is still there after fourteen seconds");
  g.clk.advance(1500); ok(!toastOf(g), "and gone after about fifteen");
  g.submit(fm); await tick(); await tick();
  g.dispatched.length = 0;
  toastOf(g).children[1].on.click({}); await tick(); await tick();
  ok(fetches[2][0] === "/c/c9/restore" && fetches[2][1].method === "POST", "Undo posts the restore action");
  ok(!toastOf(g) && g.dispatched.some((e) => e.type === "ream-refresh"), "the toast goes and the panel is refreshed again"); }
{ // From the card: the card's cloned form works the same, and a refused restore says so.
  const fetches = [];
  const g = build({ marks: HMARKS, threads: hthreads(), fetchImpl: (url, o) => { fetches.push(url);
    return Promise.resolve({ ok: !/restore/.test(url), status: /restore/.test(url) ? 409 : 200 }); } });
  g.docOn["ream-refresh"] = [(e) => { e.detail.handled = true; }];
  withDelete(g.tlist.children[1], "c9");
  g.send(HOV("m2")); g.clk.advance(150);
  const cf = g.card()[0].querySelector("form.cdel");
  ok(cf && cf.parentNode, "the card carries a copy of the Delete form");
  const ev = g.submit(cf); await tick(); await tick();
  ok(ev.prevented && fetches[0] === "/c/c9/delete" && toastOf(g), "deleting from the card posts it and shows the toast");
  toastOf(g).children[1].on.click({}); await tick(); await tick();
  ok(toastOf(g) && toastOf(g).children[0].textContent === "Could not undo \u00b7" && toastOf(g).children[1].disabled === false,
     "an Undo the server refuses says so and can be tried again"); }
{ // Its thread was sent without it meanwhile: Undo says that it would send the words, and asks.
  const fetches = [];
  const g = build({ marks: HMARKS, threads: hthreads(), fetchImpl: (url) => { fetches.push(url);
    return Promise.resolve(/restore$/.test(url) ? { ok: false, status: 409, json: () => Promise.resolve({ code: "never_sent" }) } : { ok: true, status: 200 }); } });
  g.docOn["ream-refresh"] = [(e) => { e.detail.handled = true; }];
  g.submit(withDelete(g.tlist.children[1], "c9")); await tick(); await tick();
  g.clk.advance(14000);
  toastOf(g).children[1].on.click({}); await tick(); await tick(); await tick();
  const t = toastOf(g);
  ok(t && t.children[0].textContent === "These words were never sent." && t.children[1].textContent === "Undo and send" && t.children[1].disabled === false
     && fetches.length === 2, "an Undo that would send words asks first");
  g.clk.advance(14000); ok(toastOf(g) === t, "and stands its full time again");
  t.children[1].on.click({}); await tick(); await tick();
  ok(fetches[2] === "/c/c9/restore?send=1" && !toastOf(g), "the second press sends them"); }
{ let reloaded = 0;
  const g = build({ marks: HMARKS, threads: hthreads(), fetchImpl: () => Promise.reject(new Error("net")) });
  g.location.reload = () => { reloaded++; };
  g.submit(withDelete(g.tlist.children[1], "c9")); await tick(); await tick();
  ok(reloaded === 1 && !toastOf(g), "a failed delete reloads the page and shows no toast");
  const other = el("form"); other.className = "cresolve";
  ok(!g.submit(other).prevented, "a form that is not a Delete is left alone"); }
// THE GALLERY'S OTHER BUTTONS on and over the page, its third group. `add` puts a button in the
// document under the selector it answers to; what the scripts make themselves is laid out too:
// a toast at the window's foot, a form's rows above one another there, its sheet, a card's.
function others(fetchImpl = null) {
  const t = guarded(undefined, { fetchImpl }), g = t.g, mk = g.doc.createElement, put = []; t.now += 600;
  const isBtn = (sel) => (q) => (q === "label" || q === "[data-decision-id]" ? null : q.split(",").some((x) => x === sel || x === "button"));
  const none = { left: 0, top: 0, width: 0, height: 0 }, box = (left, top, width, height) => ({ left, top, width, height });
  const find = (cls) => g.docBody.children.find((c) => String(c.className).split(" ").includes(cls)) || null;
  const inside = (n) => n.children.flatMap((c) => [c, ...inside(c)]);
  t.bar = el("div"); t.over = box(0, 300, 400, 400);
  const place = (n) => { const toast = find("ctoast"), sheet = find("fscrim");
    if (n.hidden) return none;
    if (toast && toast.contains(n)) return box(100, 660 - (parseFloat(toast.style.bottom) || 0), 60, 30);
    if (sheet && n === sheet) return box(0, 0, 1000, 700);
    if (sheet && sheet.contains(n)) return box(20 + 100 * n.parentNode.children.indexOf(n), 350 + 20 * inside(sheet).filter((c) => c.className === "ferr" && !c.hidden).length, 80, 30);
    if (t.bar.contains(n)) return box(20, 700 - 40 * (t.bar.children.length - t.bar.children.indexOf(n.parentNode)), 80, 30);
    return n.className === "hovercard" || n.className === "hovercard hsheet" ? t.over : none; };
  g.doc.createElement = (tag) => { const n = mk(tag); n.offsetHeight = 200; n.getBoundingClientRect = () => place(n);
    n.remove = () => n.parentNode && n.parentNode.removeChild(n);
    if (tag === "button") { n.tagName = "BUTTON"; const was = n.closest;
      n.closest = (q) => { const s = ownSel(n); return s ? (isBtn(s)(q) ? n : null) : was.call(n, q); }; }
    return n; };
  const ownSel = (n) => (find("ctoast")?.contains(n) ? ".newer:not(.senttoast) button" : find("fscrim")?.contains(n) ? ".fscrim button" : t.bar.contains(n) ? "#artifact-forms-bar button" : null);
  t.add = (sel, rect) => { const b = el("button"); b.tagName = "BUTTON"; b.closest = (q) => (isBtn(sel)(q) ? b : null);
    b.getBoundingClientRect = rect; put.push([sel, b]); return b; };
  g.doc.querySelectorAll = (q) => q.split(",").flatMap((sel) => put.filter(([s]) => s === sel).map(([, b]) => b).concat(
    [find("ctoast"), find("fscrim"), t.bar].flatMap((r) => (r ? inside(r) : [])).filter((n) => n.tag === "button" && ownSel(n) === sel)));
  g.doc.querySelector = ((was) => (q) => ([".hovercard", ".fscrim", ".ctoast"].includes(q) ? find(q.slice(1)) : was(q)))(g.doc.querySelector);
  t.scrolls = () => (g.winOn.scroll || []).concat(g.winCapture.scroll || []).forEach((fn) => fn({}));
  // What is there from the start is taken in when the document is ready.
  t.ready = () => { (g.docOn.DOMContentLoaded || []).forEach((fn) => fn({})); t.now += 600; g.clk.advance(0); };
  t.rest = () => { g.clk.advance(0); t.now += 600; };
  // The real /forms.js, which listens before /gallery.js does, as on a page.
  t.forms = (list, answer) => { const byId = g.doc.getElementById, on = g.winOn.message;
    const data = { textContent: JSON.stringify({ artifact_id: "abc", forms: list }) };
    g.doc.getElementById = (id) => (id === "artifact-forms-bar" ? t.bar : id === "artifact-forms" ? data : byId(id));
    g.iframe.getAttribute = (k) => (k === "src" ? g.iframe.src : null); g.doc.removeEventListener = () => {};
    new Function("document", "location", "URL", "fetch", "sessionStorage", "addEventListener", formsSrc)(
      g.doc, { href: "https://artifacts.example/a/abc" }, URL, answer, { getItem: () => null, setItem() {} }, (n, fn) => on.unshift(fn));
    t.ready(); };
  t.go = (i = 0) => t.bar.children[i].children[2];
  t.sheet = (i) => find("fscrim") && inside(find("fscrim")).filter((n) => n.tag === "button")[i];
  // The reader's press, and what it does once it got through.
  t.use = (b) => { const r = t.press(b); if (r) { b.on.click({ target: b }); (g.winOn.click || []).forEach((fn) => fn({ target: b })); } return r; };
  return t;
}
// Refused three times in a row, with no press that counted in between: say what helps.
{ const t = guarded(), [a, b] = t.rows; let turn = 0;
  const moved = () => (++turn % 2 ? t.order("m2", "m1") : t.order("m1", "m2"));
  // The newest line: this document gives none back, so each is a new one.
  const said = () => t.g.docBody.children.filter((c) => c.className === "cchordhint").pop().textContent;
  const no = () => { moved(); const r = t.press(b.resolve); return r ? "counted" : said(); };
  const yes = (o) => { t.now += 600; return t.press(b.resolve, o); };
  const plain = "This had just moved. Please press again.", help = "This page keeps moving. It works with a keyboard: Tab to the button, then Enter.";
  t.order("m1", "m2"); t.now += 600;
  ok(no() === plain && no() === plain, "two refusals say to press again");
  ok(no() === help, "the third says what helps, and promises nothing else: " + said());
  ok(no() === help, "and so does the next");
  ok(yes() && no() === plain && no() === plain, "after a press that counted it starts again");
  ok(yes({ key: true }) && no() === plain && no() === plain && no() === help, "after a key's press too");
  t.done(); }
// 1 and 3: in the page's flow, so a scroll of the window moves them as well as a move does.
for (const [name, sel] of [["Remove on words not sent", ".ask.off>button"], ["Hide here", ".chgstrip button"]]) {
  const t = others(); t.g.iframe.style = {};
  const b = t.add(sel, () => ({ left: 10, top: (t.g.iframe.style.height ? 240 : 200) - t.scrolled, width: 80, height: 30 })); t.ready();
  ok(t.press(b), name + ": one that stands takes a press");
  t.scrolled = 60; t.scrolls(); t.now += 300;
  ok(!t.press(b) && /just moved/.test(t.said()), name + " takes none just after the window scrolled, and the gallery says so");
  ok(t.press(b, { key: true }), name + ": a key's press counts");
  t.now += 51; ok(t.press(b), name + ": 350 ms after the last movement it takes one");
  t.scrolled = 120; ok(!t.press(b), name + ": a scroll not announced yet is found at the press");
  t.now += 600; t.g.send({ type: "artifact-state", height: 900, slots: [] });
  t.now += 499; ok(!t.press(b), name + " waits half a second after the page moved it");
  t.now += 1; ok(t.press(b), name + ": and no longer");
  t.now += 600; const other = t.add(sel, () => ({ left: 10, top: 500, width: 80, height: 30 })); t.ready();
  ok(!t.press(b, { up: other, held: 100 }), name + ": a press ends on the button it began on");
  t.done(); }
{ const t = others(), b = t.add(".ask.off>button", () => ({ left: 10, top: 200 + (t.opened ? 80 : 0), width: 80, height: 30 })); t.ready();
  const row = { tagName: "DETAILS" }, sum = { closest: (q) => (q === "summary" ? sum : null), parentNode: row };
  const toggle = () => (t.g.docOn.toggle || []).forEach((fn) => fn({ target: row }));
  t.g.winOn.click.forEach((fn) => fn({ target: sum })); t.opened = true; toggle();
  ok(t.press(b), "a row the reader opened above Remove: the next press is not refused");
  t.opened = false; toggle();
  ok(!t.press(b), "one that closed without the reader is a move");
  t.done(); }
// 4 and 5: a form's bar and its sheet.
const FORM = (form, over = {}) => ({ form, title: form, version: 1, complete: null, answered: null, fields: [{ name: "why", type: "text", label: "Why", options: [] }], ...over });
const values = (form, why) => ({ type: "artifact-form", form, values: { why } });
{ const t = others(); t.forms([FORM("a")], () => Promise.resolve({ ok: true, json: () => ({ forms: [FORM("b")] }) }));
  t.g.send(values("a", "x")); ok(t.press(t.go()), "typing in the form moves nothing: Submit at once is not refused");
  t.g.send(values("b", "x")); await tick(); await tick(); t.now += 499;
  ok(t.bar.children.length === 2 && !t.press(t.go(1)) && !t.press(t.go(0)), "a form the page named late moves the rows, and Submit takes no press");
  t.now += 1; ok(t.press(t.go(0)), "half a second after it came it does");
  t.done(); }
{ const t = others(); t.forms([FORM("a", { answered: { answered_at: "2026-12-01T00:00:00Z" } })]);
  t.g.send(values("a", "x")); t.now += 600; ok(t.go().hidden, "sent: no button");
  t.g.send({ type: "artifact-form-edit", form: "a" }); t.now += 499;
  ok(!t.go().hidden && !t.press(t.go()), "one the page brings up takes no press just then"); t.done(); }
{ let fail = true; const t = others(); t.forms([FORM("a")], () => (fail ? Promise.reject(new Error("x")) : Promise.resolve({ ok: true, json: () => ({}) })));
  t.g.send(values("a", "x")); t.now += 600;
  ok(t.use(t.go()) && t.sheet(1) && t.use(t.sheet(1)), "the sheet the reader opened: Confirm at once is not refused");
  await tick(); await tick(); await tick();
  ok(t.press(t.sheet(1)), "nor when the answer put a line above it");
  t.g.send({ ...HOV("m1"), type: "artifact-mark-open" }); t.now += 600;
  ok(t.g.card().length === 1, "a card of the page's stands over it");
  t.g.send({ type: "artifact-comment-press" });
  ok(!t.g.card().length && !t.press(t.sheet(1)), "put away by the page, Confirm under it takes no press");
  t.now += 600; t.g.send(values("a", "y"));
  ok(!t.sheet(1) && !t.press(t.go()), "changed values close the sheet: the bar under it takes no press");
  ok(!t.press(t.rows[0].resolve), "nor does the panel");
  t.now += 500; ok(t.press(t.go()) && t.press(t.rows[0].resolve), "half a second later both do"); t.done(); }
// 6: Undo on a toast.
{ const t = others(() => Promise.resolve({ ok: true, status: 200 })), g = t.g;
  g.docOn["ream-refresh"] = [(e) => { e.detail.handled = true; }]; t.ready();
  const undo = () => toastOf(g).children[1], del = withDelete(t.rows[0], "c9");
  const remove = t.add(".ask.off>button", () => ({ left: 10, top: 200, width: 80, height: 30 })); t.ready();
  g.submit(del); await tick(); await tick();
  ok(toastOf(g) && t.press(undo()) && t.press(remove), "a toast the reader's own act brought up refuses no press, on it or elsewhere");
  g.clk.advance(15000); ok(!toastOf(g) && t.press(remove), "nor when it has gone");
  g.submit(del); await tick(); await tick(); t.rest();
  g.win.innerWidth = 390; g.send({ ...HOV("m1"), type: "artifact-mark-open" });
  ok(toastOf(g).style.bottom === "210px" && !t.press(undo()), "lifted by a card the page opened, Undo takes no press");
  t.rest(); ok(t.press(undo()), "until it has stood");
  t.done(); }
// 7: "Show it", and what stood over it.
{ const t = others(), g = t.g, show = t.add(".newer:not(.senttoast) button", () => ({ left: 10, top: 640, width: 80, height: 30 })); t.ready();
  const card = () => { g.send({ ...HOV("m1"), type: "artifact-mark-open" }); t.rest(); };
  ok(t.press(show), "Show it takes a press"); card();
  g.send({ type: "artifact-comment-press" });
  ok(!t.press(show), "a card over it that the page put away: no press");
  t.rest(); card(); g.key("Escape");
  ok(!g.card().length && t.press(show), "one the reader closed refuses none");
  t.over = { left: 500, top: 0, width: 100, height: 100 }; card(); g.send({ type: "artifact-comment-press" });
  ok(t.press(show), "nor does a card that lay beside it");
  g.bar.getBoundingClientRect = () => (g.bar.hidden ? { left: 0, top: 0, width: 0, height: 0 } : { left: 0, top: 500, width: 400, height: 200 });
  g.doc.querySelector = ((was) => (q) => (q === ".wcard" ? g.bar : was(q)))(g.doc.querySelector);
  g.send(SEL); t.rest(); ok(t.press(show), "with the writing card over it");
  g.send({ type: "artifact-comment-press" });
  ok(g.bar.hidden && !t.press(show), "put away by the page: no press either"); t.done(); }

// 8. WHAT GOES BY A PRESS ON IT uncovers a button as well: the card's place is the page's choice,
// and the second click of a double click lands below. Not refused once half a second has passed.
const inTree = (n, cls) => n.className === cls ? n : n.children.map((c) => inTree(c, cls)).find(Boolean) || null;
const twice = (t, below, what) => { t.now += 120; ok(!t.press(below()), what + ": a press on what it uncovered does nothing at 120 ms");
  t.now += 480; ok(t.press(below()), what + ": and counts at 600 ms"); };
{ const t = others(), g = t.g, show = t.add(".newer:not(.senttoast) button", () => ({ left: 10, top: 640, width: 80, height: 30 })); t.ready();
  g.send({ ...HOV("m1"), type: "artifact-mark-open" }); t.rest();
  ok(t.use(inTree(g.card()[0], "hcx")) && !g.card().length, "the card's cross closes it"); twice(t, () => show, "the cross"); t.done(); }
{ let answer; const t = others(() => new Promise((r) => { answer = r; })), g = t.g; g.docOn["ream-refresh"] = [(e) => { e.detail.handled = true; }];
  const show = t.add(".newer:not(.senttoast) button", () => ({ left: 10, top: 640, width: 80, height: 30 })); t.ready();
  g.send({ ...HOV("m1"), type: "artifact-mark-open" }); t.rest();
  ok(t.use(btnOf(g.card()[0], "Resolve")) && g.card().length === 1, "Resolve keeps the card until the answer"); t.now += 2000;
  answer({ ok: true, status: 200 }); await tick(); await tick();
  ok(!g.card().length, "and then it goes"); twice(t, () => show, "Resolve answered late"); t.done(); }
{ const t = others(), g = t.g; t.forms([FORM("a")], () => Promise.resolve({ ok: true, status: 200, json: async () => ({}) }));
  g.send(values("a", "x")); t.now += 600;
  const scrim = () => g.docBody.children.find((c) => c.className === "fscrim");
  const open = () => { t.now += 600; ok(t.use(t.go()) && scrim(), "the sheet opens"); };
  open(); ok(t.use(t.sheet(0)) && !scrim(), "Back closes the sheet"); twice(t, () => t.go(), "Back");
  open(); ok(t.use(scrim()) && !scrim(), "so does a press beside it"); twice(t, () => t.go(), "beside the sheet");
  open(); for (const on of [g.docOn, g.winOn]) on.keydown.forEach((fn) => fn({ key: "Escape", preventDefault() {}, stopPropagation() {} }));
  ok(!scrim() && t.press(t.go()), "Escape makes nothing wait");
  open(); t.use(t.sheet(1)); await tick(); await tick(); await tick();
  ok(t.sheet(0).textContent === "Close" && t.use(t.sheet(0)) && !scrim(), "Close, once it was sent"); twice(t, () => t.rows[0].resolve, "Close"); t.done(); }
{ const t = others(() => Promise.resolve({ ok: true, status: 200 })), g = t.g; g.docOn["ream-refresh"] = [(e) => { e.detail.handled = true; }];
  const under = t.add(".ask.off>button", () => ({ left: 110, top: 650, width: 80, height: 30 })), del = withDelete(t.rows[0], "c9"); t.ready();
  g.submit(del); await tick(); await tick(); t.rest();
  g.dispatched.length = 0; g.clk.advance(15000);
  ok(!toastOf(g) && g.dispatched.some((e) => e.type === "ream-moved"), "a toast goes by its timer, and the questions hear of it"); twice(t, () => under, "the toast's timer");
  g.submit(del); await tick(); await tick(); t.rest();
  ok(t.use(toastOf(g).children[1]), "Undo"); await tick(); await tick();
  ok(!toastOf(g), "its answer takes the toast away"); twice(t, () => under, "Undo's answer"); t.done(); }
// 9. WHEN IT WAS PRESSED, AND WHEN THE MOVE WAS SEEN, for a button the page moves and for a card
// it opens. `act` is the page's; `what` gives the button.
const CASES = [["a moved button", () => { const t = others(); t.g.iframe.style = {}; let far = 200;
    const b = t.add(".ask.off>button", () => ({ left: 10, top: parseFloat(t.g.iframe.style.height) || 0, width: 80, height: 30 })); t.ready();
    return Object.assign(t, { what: () => b, act: () => { t.g.send({ type: "artifact-state", height: far += 40, slots: [] }); } }); }],
  ["a card that came up", () => { const t = others(); let n = 0; t.ready();
    return Object.assign(t, { what: () => btnOf(t.g.card()[0], "Resolve"), act: () => t.g.send({ ...HOV(n++ % 2 ? "m2" : "m1"), type: "artifact-mark-open" }) }); }]];
for (const [name, make] of CASES) {
  let t = make(); t.act(); let at = t.now + 100; t.now += 600;
  ok(!t.press(t.what(), { at }), name + ": pressed at 100 ms and heard at 600, it takes none");
  ok(!t.press(t.what(), { at: at + 150 }), name + ": nor the second click of that double click");
  t.now += 500; ok(t.press(t.what()), name + ": the next press counts"); t.done();
  t = make(); t.still(); t.act(); t.now += 600;
  ok(!t.press(t.what()), name + ": not drawn yet, it takes none after 600 ms");
  ok(t.press(t.what(), { key: true }), name + ": a key's press counts all the same");
  t.done(); t = make(); t.still(); t.act(); t.now += 600; t.paint(); t.now += 499; ok(!t.press(t.what()), name + ": the half second runs from when it was drawn");
  t.now += 1; ok(t.press(t.what()), name + ": and no longer");
  t.done();
  t = make(); t.still(); t.act(); t.now += 5000;
  ok(!t.press(t.what()), name + ": no frames: refused once");
  t.now += 499; ok(!t.press(t.what()), name + ": for half a second");
  t.now += 1; ok(t.press(t.what()), name + ": and then it takes one, frames or not");
  t.now += 5000; t.paint(); ok(!t.press(t.what()), name + ": drawn late, it waits from there");
  t.now += 500; ok(t.press(t.what()), name + ": once"); t.done();
  t = make(); t.act(); at = t.now + 100; t.now += 600; t.press(t.what(), { at }); t.now += 501;
  ok(!t.press(t.what(), { at: at + 150 }), name + ": pressed at 250 ms and heard half a second after a refused one, it takes none");
  ok(!t.press(t.what(), { at: t.now - 2 }), name + ": nor one made less than half a second after that one was heard");
  t.now += 2; ok(t.press(t.what()), name + ": but then it does"); t.done();
  t = make(); t.still(); t.act(); t.now += 600; t.press(t.what()); t.now += 900;
  ok(!t.press(t.what(), { at: t.now - 300 }), name + ": not drawn and heard late, it takes none");
  ok(t.press(t.what()), name + ": heard at once, it does"); t.done();
  for (const [clock, off] of [["of the epoch", 1.7e12], ["a quarter of an hour behind", -9e5], ["that says nothing", NaN]]) {
    t = make(); t.act(); t.now += 600; const press = () => t.press(t.what(), { at: t.now + off });
    ok(!press(), name + ", events with a clock " + clock + ": refused once");
    t.now += 500; ok(press(), "then it counts"); t.now += 5000; ok(press(), "and goes on counting");
    t.act(); t.now += 600; ok(!press(), "after the next move once more"); t.now += 500; ok(press(), "and no more than once"); t.done(); }
}

// THE WINDOW COMES BACK. `look` lets the one timer run, `t.now` alone is time in which it did not.
{ const make = () => { const t = guarded(), g = t.g; let has = true; g.doc.hasFocus = () => has; t.order("m1", "m2"); t.now += 600;
    t.leave = () => { has = false; }; t.come = () => { has = true; }; t.look = () => { t.now += 100; g.clk.advance(100); };
    // Into the page's frame: this window hears `blur` and still counts as the one with the focus.
    t.frame = () => { g.doc.activeElement = g.iframe; (g.winOn.blur || []).forEach((fn) => fn({})); };
    // A press gives this window the focus of its own, after its pointerdown, if the frame had it.
    // One that has it already hears no `focus` again (so in Chromium, Firefox and WebKit).
    t.hit = (b) => t.press(b, { between: () => { const f = g.doc.activeElement === g.iframe; g.doc.activeElement = b; if (f) (g.winOn.focus || []).forEach((fn) => fn({})); } });
    return t; };
  let t = make(), b = t.rows[0].resolve; t.now += 5000;
  ok(t.hit(b), "a page nobody used runs no timer, and a press counts however long that was");
  t.frame(); t.look(); ok(t.hit(b), "from the page to a button at once");
  t.frame(); t.look(); t.leave(); t.look(); t.look(); t.come();
  ok(!t.hit(b) && /a little early/.test(t.said()), "another window had the focus: no press, and it says so");
  t.now += 499; ok(!t.hit(b), "for half a second"); t.now += 1; ok(t.hit(b), "then it counts"); t.done();
  t = make(); b = t.rows[0].resolve; t.frame(); t.look(); t.now += 600;
  ok(!t.hit(b), "a thread too busy to look: refused, somebody may have been there");
  for (const i of [1, 2]) { t.now += 900; ok(t.hit(b), "but once, though there is still no look: " + i); } t.done();
  t = make(); b = t.rows[0].resolve; t.frame(); ok(!t.hit(b), "no look since the page took the focus: refused");
  t.now += 900; ok(t.hit(b), "once as well"); t.done();
  t = make(); b = t.rows[0].resolve; t.frame(); t.look(); t.now += 600; t.g.doc.activeElement = null; t.g.winOn.focus.forEach((fn) => fn({}));
  ok(!t.hit(b), "the page handing the focus back after a busy time is no way round it"); t.done();
  t = make(); b = t.rows[0].resolve; t.now += 5000; t.leave(); t.look(); t.come(); t.g.winOn.focus.forEach((fn) => fn({}));
  ok(!t.hit(b) && /a little early/.test(t.said()), "the window comes back and no blur was sent when it went: refused");
  t.now += 500; ok(t.hit(b), "and after the pause it counts"); t.done();
  t = make(); b = t.rows[0].resolve; t.leave(); ok(!t.hit(b), "a press while the window has no focus"); t.now += 500;
  ok(t.hit(b), "is refused once, should the browser never say it has"); t.done(); }

console.log(`\n${passes} passed, ${fails} failed`);
process.exit(fails ? 1 : 0);
