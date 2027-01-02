// Drive the REAL gallery script against a minimal fake DOM and assert what it
// DOES, not what its source text contains.
//
// Why this file exists: the slice that added the script shipped 18 tests, and
// every one of them was a string assertion on the served bytes -- "the file
// contains `event.origin`" proves nothing about whether the check runs, or
// which way round it is. The repo has no JS runtime in its dev dependencies,
// which is how that gap opened. It needs no dependency: node plus ~40 lines of
// fake DOM is enough to execute the thing and watch what it touches.
//
// Run by tests/test_viewer_js.py, which skips when node is absent, and takes
// the script from the running app rather than a copy -- a copy would drift.
import fs from "node:fs";
const src = fs.readFileSync(process.argv[2], "utf8");
// The menus' script is its own file (/menus.js, runcove-5t3oj.204): run against the
// same fake document, after the frame script.
const menusSrc = fs.readFileSync(process.argv[3], "utf8");

// One clock for the scripts, held still by the tests that set Date.now, and a frame drawn at once.
Object.defineProperty(performance, "now", { value: () => Date.now(), configurable: true });
globalThis.requestAnimationFrame = (fn) => { fn(); };
let fails = 0, passes = 0;
// Swapped per-case by the clipboard tests below. node's own global `navigator`
// has no `clipboard`, so passing it explicitly is what lets both arms be
// driven -- present and absent -- rather than only the one this runtime has.
let navigatorStub = {};
const ok = (c, m) => { c ? passes++ : (fails++, console.log("FAIL: " + m)); if (c) console.log("ok   " + m); };

function el(attrs = {}, offsetHeight = 88) {
  return { style: {}, parentNode: null, _attrs: attrs, offsetHeight,
           getAttribute(k) { return this._attrs[k] ?? null; },
           hasAttribute(k) { return k in this._attrs; } };
}

// `innerWidth` defaults to a desktop width because every case written before
// 21 Sep assumed one implicitly. The script now refuses to lift a control onto
// the frame below 896, so a stub with no innerWidth would silently turn every
// placement case into a narrow-screen case and pass for the wrong reason.
// `media` and `position` are how the two halves of the 22 Sep 2026 fault are
// driven: the stylesheet's breakpoint is in `rem`, so at any root font size
// above 16px it sits at a different pixel width than `innerWidth` -- a fake DOM
// can only show that by letting the media query and the pixel width disagree.
// `position` is what `getComputedStyle` reports for a block once it is on the
// sheet, which is how the script notices a rule un-lifted it anyway.
function build(innerWidth = 1280, { media = null, position = "absolute", innerHeight = 800, barHeight = null, noWindow = false, above = null, below = 0 } = {}) {
  const iframe = el(); iframe.src = "https://abc.tenfourty.com/";
  iframe.setAttribute = (k, v) => { iframe._attrs[k] = String(v); };
  iframe.removeAttribute = (k) => { delete iframe._attrs[k]; };
  // The page view's sticky bar, or none (null).
  const bar = barHeight === null ? null : { getBoundingClientRect: () => ({ height: barHeight }) };
  const resizers = [];
  const posted = [];
  // The hello the script sends when it starts listening and again on the frame's
  // `load` is counted apart, so the size-message cases below keep counting only
  // what they always counted.
  const hellos = [];
  const frameLoads = [];
  iframe.addEventListener = (t, fn) => { if (t === "load") frameLoads.push(fn); };
  iframe.contentWindow = { NAME: "frame",
    postMessage: (m, o) => (m && m.type === "artifact-hello" ? hellos : posted).push([m, o]) };
  if (noWindow) iframe.contentWindow = null;
  const sheet = el(); sheet.appendChild = function (c) { c.parentNode = sheet; };
  // What stands in the gallery's flow above and below the page, in px; `above` null: the
  // sheet stands alone, as in every case that does not ask. `_position` is a neighbour's own.
  const body = { style: {} };
  const near = { above: null, below: null };
  if (above !== null) {
    const part = (h) => ({ className: "", style: {}, _position: "static", height: h,
      getBoundingClientRect() { return { height: this.height }; } });
    near.above = part(above); near.below = part(below);
    const top = () => (barHeight || 0) + near.above.height;
    const bottom = () => top() + parseFloat(iframe.style.height || "0");
    sheet.getBoundingClientRect = () => ({ top: top(), bottom: bottom() });
    sheet.parentNode = { children: [near.above, sheet, near.below],
      parentNode: { style: {}, getBoundingClientRect: () => ({ bottom: bottom() + near.below.height }) } };
  }
  const d1 = el({ "data-decision-id": "dec1" });
  // A real original parent, so "put it back where it came from" is observable
  // rather than silently doing nothing against a null.
  const home = el(); home.appendChild = function (c) { c.parentNode = home; };
  d1.parentNode = home;
  const d2 = el({ "data-decision-id": "dec2" });
  const listeners = [];
  const asks = el();
  asks._empty = false;
  asks.querySelector = function () { return this._empty ? null : d1; };
  // --- the menus: two tiles, each with a dots <details> and a link input ----
  const docListeners = {};
  const menus = [0, 1].map(() => {
    const copy = { textContent: "Copy" };
    const menu = { open: false, _inside: [], _copy: null,
      contains(t) { return t === menu || menu._inside.includes(t); },
      // The panel holds the link input; the summary holds nothing the cases click.
      querySelector(sel) {
        return sel === ".mcopy" ? menu._copy
          : sel === ".mpanel" ? { contains: (t) => menu._inside.includes(t) }
          : sel === "summary" ? { contains: (t) => t === menu.summary, focus() {} } : null;
      } };
    const input = { value: "https://artifacts.tenfourty.site/a/abc",
      _selected: 0, _focused: 0, _on: {},
      addEventListener(t, fn) { this._on[t] = fn; },
      select() { this._selected++; }, focus() { this._focused++; } };
    input.parentNode = { appendChild(b) { menu._copy = b; input._button = b; } };
    menu._inside.push(input);
    menu._copyTemplate = copy; menu.summary = { id: "summary" };
    return { menu, input };
  });
  // The open rename dialog, or nothing. `el` is null when it is closed, which
  // is what `.dlg:target` returns in a real document.
  const dlg = { el: null, replaced: 0, pushed: 0 };
  const doc = {
    body,
    getElementById: (id) => id === "artifact-frame" ? iframe
      : id === "artifact-sheet" ? sheet : id === "open-asks" ? asks : null,
    // Selector-aware, because the script now asks for three different things
    // and a querySelectorAll that ignores its argument would let a wrong
    // selector pass this file untouched -- the exact class of bug it exists
    // to catch.
    querySelectorAll(sel) {
      if (sel === "details.menu[open]") return menus.map((m) => m.menu).filter((m) => m.open);
      if (sel === ".mlink input") return menus.map((m) => m.input);
      return [d1, d2];
    },
    addEventListener(t, fn) { (docListeners[t] ||= []).push(fn); },
    // The rename dialog is a :target, so closing it is a navigation. Only the
    // one selector the script asks for; anything else returns null, so a wrong
    // selector shows up here rather than silently matching.
    querySelector(sel) { return sel === ".dlg:target" ? dlg.el : sel === ".bar.bleed" ? bar : null; },
    createElement: () => ({ addEventListener(t, fn) { this._on = fn; },
                            textContent: "", type: "", className: "" }),
  };
  const queried = [], winListeners = {};
  const win = { innerWidth, innerHeight, scrollY: 0,
                addEventListener: (t, fn) => t === "message" ? listeners.push(fn) : t === "resize" ? resizers.push(fn) : (winListeners[t] ||= []).push(fn),
                getComputedStyle: (n) => ({ position: n && n._position || position }) };
  // `media === null` means "this browser has no matchMedia", which is the
  // fallback path; otherwise it is the answer the stylesheet's own query gives.
  if (media !== null) {
    win.matchMedia = (q) => { queried.push(q); return { matches: typeof media === "function" ? media(q) : media }; };
  }
  const fetches = [];
  win.fetch = (u, o) => { fetches.push([u, o]); return Promise.resolve({ ok: true, json: () => ({ pass: "p" }) }); };
  const history = {
    replaceState() { dlg.replaced++; },
    pushState() { dlg.pushed++; },
  };
  const location = { pathname: "/a/abc", search: "" };
  new Function(
    "document", "window", "URL", "Map", "Set", "isFinite", "navigator",
    "history", "location", src,
  )(doc, win, URL, Map, Set, isFinite, navigatorStub, history, location);
  new Function(
    "document", "window", "URL", "Map", "Set", "isFinite", "navigator",
    "history", "location", menusSrc,
  )(doc, win, URL, Map, Set, isFinite, navigatorStub, history, location);
  const send = (e) => listeners.forEach((fn) => fn(e));
  const fire = (t, e) => (docListeners[t] || []).forEach((fn) => fn(e));
  const winFire = (t, e) => (winListeners[t] || []).forEach((fn) => fn(e));
  const resize = (h) => { win.innerHeight = h; resizers.forEach((fn) => fn({})); };
  return { fetches, iframe, sheet, d1, d2, send, posted, hellos, frameLoads, asks, menus, fire, dlg, queried, home, resize, winFire, doc, near };
}

const good = (over = {}) => ({
  source: undefined, origin: "https://abc.tenfourty.com",
  data: { type: "artifact-state", height: 1200, slots: [{ id: "dec1", top: 40, left: 10, width: 300 }] },
  ...over,
});

// 1. happy path
{
  const g = build();
  g.send(good({ source: g.iframe.contentWindow }));
  ok(g.iframe.style.height === "1200px", "sizes the frame to the reported height");
  ok(g.d1.parentNode === g.sheet, "moves the marked decision onto the sheet");
  ok(g.d1.style.top === "40px" && g.d1.style.left === "10px" && g.d1.style.width === "300px", "positions it where the page said");
  ok(g.d2.parentNode === null, "leaves an unmarked decision where it was");
}
// 1b. A SLOT STAYS INSIDE THE FRAME, and a control the page has just moved takes no press.
{
  const g = build(); g.iframe.clientWidth = 900; g.iframe.clientHeight = 1200;
  const put = (slot) => {
    const m = good({ source: g.iframe.contentWindow });
    m.data.slots = [{ id: "dec1", ...slot }]; g.send(m);
    return [g.d1.style.top, g.d1.style.left, g.d1.style.width].join(" ");
  };
  ok(put({ top: -500, left: -40, width: 300 }) === "0px 0px 300px", "a slot above or left of the frame is brought in");
  ok(put({ top: 5000, left: 5000, width: 300 }) === "1112px 600px 300px", "one below or right of it too, with its height");
  ok(put({ top: 40, left: 10, width: 9000 }) === "40px 0px 900px", "no wider than the frame");
}
// A question laid out as a browser would: two options and Send under one another, the first
// option's label on two lines in a card narrower than 300, and a line put in front of the form
// pushes them down. The clock is held still (`t.now`), and `t.scrolled` is the window's.
function laidOut() {
  const g = build(); g.iframe.clientWidth = 900; g.iframe.clientHeight = 1200;
  const real = Date.now, t = { g, now: 1e6, scrolled: 0, off: 0, line: 24 }; Date.now = () => t.now;
  t.done = () => { Date.now = real; };
  const px = (v) => parseFloat(v) || 0, card = g.d1, wide = () => px(card.style.width);
  const top = () => px(card.style.top) - t.scrolled + t.off, kids = [];
  const above = () => kids.indexOf(form) * t.line, two = () => (wide() < 300 ? t.line : 0);
  const box = (y, h) => () => ({ left: px(card.style.left), top: top() + y(), width: wide(), height: h() });
  const control = (tag, y, h) => { const c = { tagName: tag, getBoundingClientRect: box(y, h), contains: (x) => x === c };
    c.closest = (q) => (q === "[data-decision-id]" ? card : q.split(",").includes(tag.toLowerCase()) ? c : null); return c; };
  const form = { tagName: "FORM", parentNode: card };
  t.first = control("LABEL", () => above(), () => t.line + two());
  t.second = control("LABEL", () => above() + t.line + two(), () => t.line);
  t.send = control("BUTTON", () => above() + 2 * t.line + two(), () => t.line);
  kids.push(form);
  card.getBoundingClientRect = box(() => 0, () => above() + 3 * t.line + two());
  card.contains = (x) => [t.first, t.second, t.send].includes(x);
  card.querySelectorAll = () => [t.first, t.second, t.send];
  t.said = () => kids.find((k) => k.className === "lostpress")?.textContent ?? null;
  card.querySelector = (q) => (q === "form" ? form : q === ".lostpress" ? kids.find((k) => k.className === "lostpress") ?? null : null);
  card.appendChild = (n) => kids.push(n);
  card.insertBefore = (n, ref) => kids.splice(kids.indexOf(ref), 0, n);
  card.addEventListener = () => {};
  g.doc.createElement = () => { const n = { style: {}, setAttribute() {}, remove() { if (kids.includes(n)) kids.splice(kids.indexOf(n), 1); } }; return n; };
  t.put = (slot) => { const m = good({ source: g.iframe.contentWindow });
    m.data.slots = [{ id: "dec1", top: 40, left: 10, width: 300, ...slot }]; g.send(m); };
  // Whether the press got through; `held` ms between down and up, `up` where it is let go.
  t.press = (on, { key = false, held = 0, up = on } = {}) => { let through = true;
    if (!key) g.fire("pointerdown", { target: on, timeStamp: t.now }); t.now += held;
    g.fire("click", { target: up, detail: key ? 0 : 1, timeStamp: t.now, preventDefault() { through = false; }, stopImmediatePropagation() {} });
    return through; };
  return t;
}
{
  const t = laidOut();
  t.put({}); t.now += 600;
  ok(t.press(t.first), "a control that stands takes a press");
  t.put({ top: 400 }); t.now += 100;
  ok(!t.press(t.first) && /had just moved/.test(t.said()), "one the page has just moved takes none, and says so");
  ok(!t.press(t.first, { held: 600 }), "nor when the finger is lifted later");
  ok(t.press(t.first, { key: true }), "a key's press counts");
  t.put({}); t.now += 501;
  ok(t.press(t.first), "half a second later it takes one again");
  for (const top of [41, 42, 43]) t.put({ top });
  ok(!t.press(t.first), "small steps add up");
  t.done();
}
// 1b2. THE THIRD REFUSAL IN A ROW SAYS WHAT HELPS: the Inbox only for a question that stands there.
for (const [name, id, done, inbox] of [["an open question", "q-dec1", false, true], ["a review", "", false, false], ["a settled one", "q-dec1", true, false]]) {
  const t = laidOut(), card = t.g.d1, has = card.hasAttribute; card.id = id;
  card.hasAttribute = (k) => (k === "data-done" ? done : has ? has.call(card, k) : false);
  let top = 40; const no = () => { t.put({ top: (top += 50) }); return t.press(t.first) ? "counted" : t.said(); };
  t.put({}); t.now += 600;
  ok([no(), no()].every((s) => s === "This question had just moved. Please press again."), name + ": two refusals say to press again");
  ok(no() === "This page keeps moving. " + (inbox ? "You can answer in your Inbox, on the start page, or with" : "It works with") + " a keyboard: Tab to the button, then Enter.", name + ": the third says what helps: " + t.said());
  t.now += 600; ok(t.press(t.first) && t.said() === null && no() === "This question had just moved. Please press again.", name + ": a press that counts starts the count again");
  t.done();
}
// 1c. WHAT IS SAID ABOUT A REFUSED PRESS MOVES NO BUTTON.
{
  const t = laidOut();
  t.put({}); t.now += 600; t.put({ top: 400 }); t.now += 100;
  const at = () => [t.first, t.second, t.send].map((c) => c.getBoundingClientRect().top).join();
  const was = at();
  ok(!t.press(t.first) && t.said() && at() === was, "the options and Send stand where they stood: " + was + " / " + at());
  t.done();
}
// 1d. HEIGHT, WRAPPING AND EACH OPTION'S OWN PLACE COUNT; a rounding does not.
{
  const t = laidOut(), fresh = (slot) => { t.put(slot); t.now += 600; };
  fresh({});
  ok(t.press(t.second), "it stands");
  t.put({ width: 299 });
  ok(!t.press(t.second), "a card one pixel narrower, whose label now takes two lines, takes none");
  t.now += 501;
  ok(t.press(t.second), "until it has stood for half a second");
  fresh({}); t.put({ width: 301 });
  ok(!t.press(t.second), "one pixel wider either");
  t.now += 600; t.line = 25; t.put({ width: 301 });
  ok(!t.press(t.send), "options that grew in a card that stayed where it was");
  t.now += 600; t.put({ width: 301 });
  for (let i = 0; i < 40; i++) { t.off = i % 2 ? 0.4 : -0.05; t.put({ width: 301 }); }
  ok(t.press(t.first), "a page that stands still but for a rounding is not dead");
  for (let i = 0; i < 4; i++) { t.off += 0.3; t.put({ width: 301 }); }
  ok(!t.press(t.first), "parts of a pixel in one direction add up");
  t.done();
}
{
  const t = laidOut(); t.put({}); t.now += 600;
  ok(!t.press(t.first, { up: t.send }), "a press that ends on another button than it began on");
  t.now += 600;
  t.g.fire("pointerdown", { target: t.first, timeStamp: t.now }); t.put({ top: 300 });
  let through = true; t.g.fire("click", { target: t.first, detail: 1, preventDefault() { through = false; }, stopImmediatePropagation() {} });
  ok(through, "one that began on this button, while it stood, counts");
  t.done();
}
{ // What the reader's own press changes is no move.
  const t = laidOut(); t.put({}); t.now += 600;
  t.press(t.first); t.line = 30; t.g.winFire("click", {}); t.now += 20;
  ok(t.press(t.send), "an option marked, a line more, and Send at once");
  t.done();
}
// 1e. THE WINDOW'S SCROLLING COUNTS AS A MOVE, whoever did it, with a shorter pause.
{
  const t = laidOut(); t.put({}); t.now += 600;
  const scroll = (by) => { t.scrolled += by; t.g.winFire("scroll", {}); };
  scroll(48); t.now += 300;
  ok(!t.press(t.first) && t.said(), "a press three tenths of a second after a scroll takes none, and says so");
  ok(t.press(t.first, { key: true }), "a key's press counts");
  t.now += 51;
  ok(t.press(t.first), "a moment later it does");
  t.now += 600; t.scrolled += 48;
  ok(!t.press(t.first), "a scroll the browser has not announced yet is found at the press");
  t.now += 600; t.scrolled += 48; t.put({}); t.now += 100;
  ok(!t.press(t.first), "or when the page reports");
  t.now += 600; scroll(0); scroll(0.3);
  ok(t.press(t.first), "a scroll that moved nothing is none");
  t.put({ top: 300 }); t.now += 100; scroll(1); t.now += 360;
  ok(!t.press(t.first), "a scroll does not cut short the pause after a move");
  t.done();
}
// 1f. A comment's card that lay over a question went away: what it uncovers takes no press yet.
{
  const t = laidOut(); t.put({}); t.now += 600;
  t.g.fire("ream-moved", {}); t.now += 400;
  ok(!t.press(t.first), "a press where the card was does nothing");
  t.now += 101;
  ok(t.press(t.first), "half a second after it went it counts");
  t.done();
}
// 2. wrong source window
{
  const g = build();
  g.send(good({ source: { NAME: "evil" } }));
  ok(g.iframe.style.height === undefined && g.d1.parentNode === g.home, "ignores a message from another window");
}
// 3. wrong origin
{
  const g = build();
  g.send(good({ source: g.iframe.contentWindow, origin: "https://evil.example" }));
  ok(g.iframe.style.height === undefined && g.d1.parentNode === g.home, "ignores a message from another origin");
}
// 4. height clamp
{
  for (const [h, why] of [[10, "absurdly short"], ["900", "a string"], [NaN, "NaN"], [Infinity, "Infinity"]]) {
    const g = build();
    const m = good({ source: g.iframe.contentWindow });
    m.data.height = h;
    g.send(m);
    ok(g.iframe.style.height === undefined, `refuses a height that is ${why}`);
  }
  const g = build(); const m = good({ source: g.iframe.contentWindow });
  m.data.height = 20000; g.send(m);
  ok(g.iframe.style.height === "20000px", "sizes the frame to a tall page");
}
// 4a. A PAGE TALLER THAN THE CLAMP (22 Sep 2026, the operator's board).
// A lifted control is positioned at the slot's PAGE coordinate inside a sheet
// that is overflow:hidden. Refusing an over-tall page's height left the frame
// at its 78vh floor -- a small scrolling window -- so every slot coordinate
// below it pointed outside the box and the control was clipped away, while its
// measured height was still reported and the page reserved a hole for it.
// Jeremy saw a question with an empty void under it and an inner scrollbar on
// the frame, which is the tell: this handler sizes the frame so the OUTER page
// scrolls, so a scrollbar inside it means the height was refused.
{
  const g = build();
  const m = good({ source: g.iframe.contentWindow });
  m.data.height = 250000;
  g.send(m);
  ok(g.iframe.style.height === "100000px", "clamps an over-tall page instead of refusing its height");
  ok(g.d1.parentNode === g.home, "lifts nothing while the frame cannot show the whole page");
  ok(g.posted.length === 1 && JSON.stringify(g.posted[0][0].sizes) === "[]",
     "and reserves no room for a control it did not place");
}
{
  // Just inside the clamp, everything works as before.
  const g = build();
  const m = good({ source: g.iframe.contentWindow });
  m.data.height = 100000;
  g.send(m);
  ok(g.iframe.style.height === "100000px", "accepts the top of the allowed range");
  ok(g.d1.parentNode === g.sheet, "and still lifts there");
}
// 5. unknown / duplicate / malformed slots
{
  const g = build();
  const m = good({ source: g.iframe.contentWindow });
  m.data.slots = [{ id: "nope", top: 1, left: 1, width: 1 },
                  { id: "dec1", top: 40, left: 10, width: 300 },
                  { id: "dec1", top: 999, left: 999, width: 999 },
                  { id: "dec2", top: "x", left: 1, width: 1 }];
  g.send(m);
  ok(g.d1.style.top === "40px", "a repeated slot does not move the control again");
  ok(g.d2.parentNode === null, "a slot with a non-numeric position is ignored");
}
// 6. hostile shapes must not throw
{
  for (const d of [null, "string", 42, [], { type: "other" }, { type: "artifact-state", slots: "nope" },
                   { type: "artifact-state", slots: new Array(65).fill({ id: "dec1", top: 1, left: 1, width: 1 }) }]) {
    const g = build();
    let threw = false;
    try { g.send(good({ source: g.iframe.contentWindow, data: d })); } catch (e) { threw = true; }
    ok(!threw, "survives a hostile payload: " + JSON.stringify(d).slice(0, 40));
  }
}
// 7. the return leg: the page is told how tall the placed control turned out
{
  const g = build();
  g.send(good({ source: g.iframe.contentWindow }));
  ok(g.posted.length === 1, "tells the page the size of the control it placed");
  ok(g.posted[0][1] === "https://abc.tenfourty.com", "addresses the size message to the content origin, never '*'");
  ok(g.posted[0][0].type === "artifact-slot-sizes", "labels the size message");
  ok(JSON.stringify(g.posted[0][0].sizes) === '[{"id":"dec1","height":88}]', "reports the measured height for that slot");
  // The page reserves the room, its height changes, and it reports again. The
  // control has not changed size, so nothing new is sent -- otherwise this and
  // the page's ResizeObserver would drive each other forever.
  g.send(good({ source: g.iframe.contentWindow }));
  ok(g.posted.length === 1, "does not repeat a size that has not changed");
  g.d1.offsetHeight = 120;
  g.send(good({ source: g.iframe.contentWindow }));
  ok(g.posted.length === 2 && g.posted[1][0].sizes[0].height === 120, "reports a size that genuinely changed");
}
// 8. an empty set is still sent, so the page can collapse a slot nothing fills
{
  const g = build();
  const m = good({ source: g.iframe.contentWindow });
  m.data.slots = [{ id: "nope", top: 1, left: 1, width: 1 }];
  g.send(m);
  ok(g.posted.length === 1 && g.posted[0][0].sizes.length === 0,
     "sends an empty set when nothing was placed, so a stale slot collapses");
  g.send(m);
  ok(g.posted.length === 1, "but does not repeat that empty set");
}
// 8b. a slot that stops being filled is reported as gone
{
  const g = build();
  const full = good({ source: g.iframe.contentWindow });
  full.data.slots = [{ id: "dec1", top: 40, left: 10, width: 300 },
                     { id: "dec2", top: 200, left: 10, width: 300 }];
  g.send(full);
  ok(g.posted[0][0].sizes.length === 2, "reports both filled slots");
  const one = good({ source: g.iframe.contentWindow });
  one.data.slots = [{ id: "dec1", top: 40, left: 10, width: 300 }];
  g.send(one);
  ok(g.posted.length === 2 && g.posted[1][0].sizes.length === 1,
     "reports the smaller set when one slot is no longer filled");
}
// 8c. the stranded heading
{
  const g = build();
  g.send(good({ source: g.iframe.contentWindow }));
  ok(g.asks.style.display === "", "keeps the open section while a question is still in it");
  g.asks._empty = true;
  g.send(good({ source: g.iframe.contentWindow, data: { type: "artifact-state", height: 1201, slots: [] } }));
  ok(g.asks.style.display === "none", "hides the section once every question has been placed");
}
// 9. an unmeasurable control is not reported
{
  const g = build();
  g.d1.offsetHeight = undefined;
  g.send(good({ source: g.iframe.contentWindow }));
  ok(g.d1.parentNode === g.sheet, "still places a control it cannot measure");
  ok(g.posted.length === 1 && g.posted[0][0].sizes.length === 0,
     "but reports no height for it, so the page reserves nothing");
}

// --- the tile menus -------------------------------------------------------
// Everything below is an upgrade to markup that already works with scripts
// off, so what is asserted is that the upgrade behaves -- not that it exists.

// 10. a click outside closes an open menu, and one inside does not
{
  const g = build();
  const [a, b] = g.menus;
  a.menu.open = true;
  g.fire("click", { target: a.input });
  ok(a.menu.open === true, "a click inside a menu leaves it open");
  g.fire("click", { target: b.menu });
  ok(a.menu.open === false, "a click outside closes it");
}
// 11. opening another tile's menu closes the first, without a rule for it
{
  const g = build();
  const [a, b] = g.menus;
  a.menu.open = true; b.menu.open = true;
  g.fire("click", { target: b.menu.summary });
  ok(a.menu.open === false && b.menu.open === true,
     "clicking one tile's dots is a click away from every other tile's");
}
// 12. Escape closes every open menu
{
  const g = build();
  g.menus.forEach((m) => (m.menu.open = true));
  g.fire("keydown", { key: "a" });
  ok(g.menus.every((m) => m.menu.open), "an ordinary key closes nothing");
  g.fire("keydown", { key: "Escape" });
  ok(g.menus.every((m) => !m.menu.open), "Escape closes them all");
}
// 13. the link selects itself on focus, so one gesture copies it by hand
{
  const g = build();
  g.menus[0].input._on.focus();
  ok(g.menus[0].input._selected === 1, "focusing the link selects the whole address");
}
// 14. NO copy button where there is no clipboard
{
  navigatorStub = {};
  const g = build();
  ok(g.menus[0].input._button === undefined,
     "no button on an origin with no clipboard -- one that silently fails is worse than none");
}
// 15. the copy button copies, and says so
{
  let copied = null;
  navigatorStub = { clipboard: { writeText: (v) => { copied = v; return Promise.resolve(); } } };
  const g = build();
  const button = g.menus[0].input._button;
  ok(button !== undefined, "a button where the clipboard exists");
  button._on();
  await Promise.resolve();
  ok(copied === g.menus[0].input.value, "copies the page's address, not something else");
  await Promise.resolve();
  ok(button.textContent === "Copied", "and says so");
  // The label resets when the menu is closed, not on a timer: this script
  // must never contain one (tests/test_gallery.py asserts that), because a
  // timer here is indistinguishable from polling.
  g.menus[0].menu.open = true;
  g.fire("click", { target: g.menus[1].menu });
  ok(button.textContent === "Copy", "the label resets when the menu closes");
}
// 16. a refused clipboard falls back rather than lying
{
  navigatorStub = { clipboard: { writeText: () => Promise.reject(new Error("denied")) } };
  const g = build();
  const input = g.menus[0].input;
  input._button._on();
  await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
  ok(input._selected === 1 && input._focused === 1,
     "selects the text for the reader instead of claiming it copied");
  ok(input._button.textContent === "Copy", "and never says Copied");
}
navigatorStub = {};

// 17. Escape closes the rename dialog WITHOUT leaving a history entry
{
  const g = build();
  g.dlg.el = { id: "rename" };
  g.fire("keydown", { key: "Escape" });
  ok(g.dlg.el.id === "", "Escape closes the dialog");
  ok(g.dlg.replaced === 1 && g.dlg.pushed === 0,
     "by REPLACING the history entry, so Back does not reopen it");
}
// 18. and does nothing at all when no dialog is open
{
  const g = build();
  g.fire("keydown", { key: "Escape" });
  ok(g.dlg.replaced === 0, "no navigation when there is nothing to close");
}
// 19. the dialog needs no script to exist -- this is an upgrade, not a
//     requirement. Asserted in tests/test_gallery.py against the served HTML,
//     because it is a fact about the markup rather than about this file.

// 20. NARROW SCREEN: the control stands at its place there too (25 Dec 2026).
//
//     On 20 Sep an iPhone painted a lifted control and gave the tap to the page beneath
//     it, and from 21 Sep nothing was lifted on a narrow screen. Now it is, and a tap the
//     page gets instead is reported and puts the controls above the page: that half needs
//     a real layout and is driven in tests/test_answer_browser.py.
{
  for (const w of [390, 852, 895]) {
    const g = build(w, { media: false });
    g.send(good({ source: g.iframe.contentWindow }));
    ok(g.d1.parentNode === g.sheet, `at ${w}px the control is at its place`);
    ok(g.d1.style.top === "40px" && g.d1.style.width === "300px", `at ${w}px it takes the place's box`);
  }
}
// 21. but not in a place too narrow to read it in, nor on a page the reader swipes sideways
//     inside its frame; and the page is then told to reserve nothing.
{
  const at = (over) => {
    const g = build(390, { media: false }), m = good({ source: g.iframe.contentWindow });
    Object.assign(m.data, over); g.send(m); return g;
  };
  const slot = (width) => ({ slots: [{ id: "dec1", top: 40, left: 10, width }] });
  for (const [g, why] of [[at(slot(239)), "a column 239px wide"], [at({ wide: true }), "a page wider than its frame"]]) {
    ok(g.d1.parentNode === g.home && g.d1.style.top === undefined || g.d1.style.top === "", `not on ${why}`);
    ok(JSON.stringify(g.posted[0][0].sizes) === "[]", "and the page reserves nothing");
    ok(JSON.stringify(g.posted[0][0].above) === '["dec1"]', "and says where the question is");
    ok(g.iframe.style.height === "1200px", "the frame is still sized -- only the lift is skipped");
    ok(g.asks.style.display === "", "\"Waiting on you\" stays visible");
  }
  ok(at(slot(240)).d1.parentNode.width === undefined && at(slot(240)).d1.style.width === "240px", "240px is enough");
}


// 12. THE BREAKPOINT IS ASKED IN REM (22 Sep 2026), never in pixels alone: at a 20px root
// font size 56rem is 1120px. It decides what counts as narrow, here with a 200px column.
{
  const col = (g) => { const m = good({ source: g.iframe.contentWindow }); m.data.slots[0].width = 200; g.send(m); return g; };
  const g = col(build(1000, { media: false }));
  ok(g.d1.parentNode === g.home, "narrow when the query says so, whatever innerWidth says");
  ok(g.queried.some((q) => q.indexOf("56rem") !== -1), "asks the breakpoint in rem");
  const w = col(build(400, { media: true }));
  ok(w.d1.parentNode === w.sheet, "wide when the query says so, at any pixel width");
  const old = col(build(1280, { media: null })), small = col(build(500, { media: null }));
  ok(old.d1.parentNode === old.sheet && small.d1.parentNode === small.home,
     "falls back to innerWidth where matchMedia is absent");
}
// 13. THE NET UNDER IT: if some rule un-lifts the block anyway, put it back and
// reserve nothing. A visible control in the wrong place beats an invisible one,
// and a reserved hole with nothing in it is worse than both.
{
  const g = build(1280, { media: true, position: "static" });
  g.send(good({ source: g.iframe.contentWindow }));
  ok(g.d1.parentNode === g.home, "returns a block the stylesheet un-positioned to where it came from");
  ok(g.d1.style.top === "" && g.d1.style.left === "" && g.d1.style.width === "",
     "and drops the inline position it had been given");
  ok(g.posted.length === 1 && JSON.stringify(g.posted[0][0].sizes) === "[]",
     "and tells the page to reserve nothing for it");
}

// 14. A FULL-WIDTH sheet, then one that narrows by 384px (24rem: what the
// docked comments panel does). The page re-reports its slots for the width it
// now has; the block must follow that width, never stay at the old one.
{
  const g = build(1400, { media: true });
  g.sheet.width = 1400;
  const at = (w) => good({ source: g.iframe.contentWindow, data: { type: "artifact-state",
    height: 1200, slots: [{ id: "dec1", top: 40, left: 10, width: w - 20 }] } });
  g.send(at(g.sheet.width));
  ok(g.d1.parentNode === g.sheet && g.d1.style.left === "10px" && g.d1.style.width === "1380px",
     "lifts onto a 1400px full-width sheet at the width the page reported");
  g.sheet.width -= 384;
  g.send(at(g.sheet.width));
  ok(g.d1.style.width === "996px" && g.d1.style.left === "10px",
     "follows the sheet when it narrows by 384px, not stuck at 1380px");
  g.sheet.width += 384;
  g.send(at(g.sheet.width));
  ok(g.d1.style.width === "1380px", "and follows it back out when the panel closes");
}

// 15. A PAGE THAT ASKS FOR A FRAME THE WINDOW'S HEIGHT (16 Nov 2026). A page that
// sizes itself from its window fed back through the reported height until the
// cap. Declared (`frame: "viewport"`), the frame is the window less the bar,
// follows the window, scrolls itself, and every height report is ignored.
{
  const g = build(1280, { innerHeight: 800, barHeight: 48 });
  const vp = (over = {}) => good({ source: g.iframe.contentWindow,
    data: { type: "artifact-state", height: 1200, frame: "viewport",
            slots: [{ id: "dec1", top: 40, left: 10, width: 300 }], ...over } });
  g.send(vp());
  ok(g.iframe.style.height === "752px", "a declared page's frame is the window less the bar: " + g.iframe.style.height);
  ok(g.iframe.getAttribute("scrolling") === "auto", "and it scrolls itself");
  ok(g.iframe.getAttribute("data-frame") === "viewport", "and says so for the comments script");
  g.send(vp({ height: 2400 })); g.send(vp({ height: 99999 }));
  ok(g.iframe.style.height === "752px", "its height reports are ignored, however they grow");
  ok(g.d1.parentNode === g.home, "no control is lifted onto a frame whose page scrolls under it");
  ok(g.posted.length === 1 && JSON.stringify(g.posted[0][0].sizes) === "[]",
     "and the page is told to reserve no room for one");
  g.resize(600);
  ok(g.iframe.style.height === "552px", "it follows the window");
  g.resize(100);
  ok(g.iframe.style.height === "200px", "never below the 200px floor");
  // The page drops the tag: back to sizing by its height, and lifting.
  g.send(good({ source: g.iframe.contentWindow }));
  ok(g.iframe.style.height === "1200px" && g.iframe.getAttribute("data-frame") === null,
     "a page that stops declaring it is sized by its height again");
  ok(g.iframe.getAttribute("scrolling") === "no", "and the frame stops scrolling itself");
  ok(g.d1.parentNode === g.sheet, "and its control is lifted again");
  g.resize(900);
  ok(g.iframe.style.height === "1200px", "a resize no longer moves a frame sized by its page");
}
{
  const g = build(1280, { innerHeight: 700 });
  g.send(good({ source: g.iframe.contentWindow, data: { type: "artifact-state", height: 900, frame: "viewport", slots: [] } }));
  ok(g.iframe.style.height === "700px", "with no bar to measure, the whole window");
  for (const f of ["Viewport", "fill", 1, null]) {
    const h = build();
    h.send(good({ source: h.iframe.contentWindow, data: { type: "artifact-state", height: 900, frame: f, slots: [] } }));
    ok(h.iframe.style.height === "900px" && h.iframe.getAttribute("data-frame") === null,
       "only the exact word turns it on, not " + JSON.stringify(f));
  }
  const e = build();
  e.send(good({ source: { NAME: "evil" }, data: { type: "artifact-state", height: 900, frame: "viewport", slots: [] } }));
  ok(e.iframe.getAttribute("data-frame") === null, "another window cannot turn it on");
}

// 16. ON A PHONE THE FRAME LEAVES A STRIP OF THE GALLERY (17 Nov 2026). An iPhone sends a
// swipe over a frame that scrolls to the frame and never on to the gallery, so a frame
// filling everything under the bar left the questions above it reachable only from the
// bar. On a coarse pointer or a narrow window the frame is 96px shorter, where the gallery
// has that much above or below it (2 Jan 2027: with nothing there the strip was empty).
{
  const vpMsg = (g) => good({ source: g.iframe.contentWindow,
    data: { type: "artifact-state", height: 1200, frame: "viewport", slots: [] } });
  const phone = build(390, { innerHeight: 800, barHeight: 48, above: 300 });
  phone.send(vpMsg(phone));
  ok(phone.iframe.style.height === "656px", "a narrow window leaves a 96px strip of the gallery: " + phone.iframe.style.height);
  phone.resize(600);
  ok(phone.iframe.style.height === "456px", "and keeps it as the window changes: " + phone.iframe.style.height);
  const tablet = build(1280, { innerHeight: 800, barHeight: 48, below: 300, above: 0, media: (q) => q === "(pointer:coarse)" || q === "(min-width:56rem)" });
  tablet.send(vpMsg(tablet));
  ok(tablet.iframe.style.height === "656px", "a wide touch screen leaves it too: " + tablet.iframe.style.height);
  ok(tablet.queried.includes("(pointer:coarse)"), "asked by the pointer media query");
  const desk = build(1280, { innerHeight: 800, barHeight: 48, above: 300, media: (q) => q === "(min-width:56rem)" });
  desk.send(vpMsg(desk));
  ok(desk.iframe.style.height === "752px", "a wide window with a mouse fills everything under the bar: " + desk.iframe.style.height);
  const narrowMouse = build(1280, { innerHeight: 800, barHeight: 48, above: 300, media: () => false });
  narrowMouse.send(vpMsg(narrowMouse));
  ok(narrowMouse.iframe.style.height === "656px", "a window below the breakpoint by the stylesheet's own query leaves the strip: " + narrowMouse.iframe.style.height);
  const alone = build(390, { innerHeight: 800, barHeight: 48, above: 0 });
  alone.send(vpMsg(alone));
  ok(alone.iframe.style.height === "752px", "with nothing beside it the frame ends where the window ends: " + alone.iframe.style.height);
  const line = build(390, { innerHeight: 800, barHeight: 48, above: 40 });
  line.send(vpMsg(line));
  ok(line.iframe.style.height === "712px", "less than 96px beside it gets its own height: " + line.iframe.style.height);
  line.near.above.height = 0; line.resize(800);
  ok(line.iframe.style.height === "752px", "and nothing once it has gone: " + line.iframe.style.height);
  const over = build(390, { innerHeight: 800, barHeight: 48, above: 0, below: 300 });
  over.near.below._position = "fixed";
  over.send(vpMsg(over));
  ok(over.iframe.style.height === "752px", "what lies over the window keeps no strip: " + over.iframe.style.height);
  const tiny = build(390, { innerHeight: 250, barHeight: 48, above: 300 });
  tiny.send(vpMsg(tiny));
  ok(tiny.iframe.style.height === "200px", "never below the 200px floor");
}

// The hello: the script loads after the frame, so the frame's reports may have come
// before it was listening; it asks the shim to report again.
{
  const g = build();
  ok(g.hellos.length === 1, "says hello to the frame as soon as it is listening");
  ok(g.hellos[0][0].type === "artifact-hello" && Object.keys(g.hellos[0][0]).join() === "type,places"
     && g.hellos[0][0].places.length === 0,
     "the hello carries its type and the places to make room at, here none");
  ok(g.hellos[0][1] === "https://abc.tenfourty.com", "addressed to the content origin, never '*'");
  ok(g.frameLoads.length === 1, "listens for the frame's load");
  g.frameLoads.forEach((fn) => fn({}));
  ok(g.hellos.length === 2, "says hello again when the frame loads");
  ok(g.posted.length === 0, "and sends no other message of its own");
  // The hello leaves the size leg as it was: a state report is still handled.
  g.send(good({ source: g.iframe.contentWindow }));
  ok(g.iframe.style.height === "1200px", "a report after the hello still sizes the frame");
}
{
  // No frame window yet (or none at all): nothing is thrown and nothing is sent.
  const g = build(1280, { noWindow: true });
  ok(g.hellos.length === 0, "no contentWindow: no hello, no throw");
}

// view-pass renewal (live pages slice 2): only a frame the server marked as showing the live
// page, one in flight, at most 3 a minute -- a page script can send the message as often as it likes
{
  const renew = (g) => g.send(good({ source: g.iframe.contentWindow, data: { type: "artifact-view-renew" } }));
  const g = build();
  renew(g);
  ok(g.fetches.length === 0, "no renewal for a frame without the runtime marker (round, marks, older version)");
  const m = build();
  m.iframe.setAttribute("data-runtime", "1");
  renew(m); renew(m);
  ok(m.fetches.length === 1, "one renewal in flight at a time");
  await new Promise((r) => setTimeout(r, 0));
  ok(m.posted.length === 1 && m.posted[0][0].type === "artifact-view-pass", "the pass goes back to the frame");
  renew(m); await new Promise((r) => setTimeout(r, 0));
  renew(m); await new Promise((r) => setTimeout(r, 0));
  renew(m); await new Promise((r) => setTimeout(r, 0));
  ok(m.fetches.length === 3, "at most 3 renewals in a minute");
}

console.log(`\n${passes} passed, ${fails} failed`);
process.exit(fails ? 1 : 0);
