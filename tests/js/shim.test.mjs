// Drive the REAL page-side shim against a minimal fake DOM.
//
// The companion to tests/js/viewer.test.mjs, for the other end of the same
// conversation. The shim runs in the agent's own page, inside the frame, and
// never under pytest -- so without this, every test of it can only assert that
// certain bytes were served, which cannot tell an origin check that runs from
// one that is merely written down.
//
// Run by tests/test_shim_js.py, which takes the script from the running app.
import fs from "node:fs";
const src = fs.readFileSync(process.argv[2], "utf8");

let fails = 0, passes = 0;
const ok = (c, m) => { c ? passes++ : (fails++, console.log("FAIL: " + m)); if (c) console.log("ok   " + m); };

const GALLERY = "https://artifacts.tenfourty.site";

function el(attrs = {}, rect = { top: 40, left: 10, width: 300 }) {
  return { style: {}, _attrs: attrs, textContent: "", getBoundingClientRect: () => rect,
           getAttribute(k) { return this._attrs[k] ?? null; } };
}

function build(opts = {}) {
  const slot = el({ "data-artifact-decision": "dec1" });
  if (opts.slotText) slot.textContent = opts.slotText;
  const sheets = [];
  const listeners = {};
  const posted = [];
  const parent = { postMessage: (m, o) => posted.push([m, o]) };
  // documentElement.scrollHeight is deliberately LARGER than the body here:
  // that is the real situation this measures. The iframe has been sized to 1234
  // by a previous report, so the viewport is 1234, so documentElement's
  // scrollHeight is floored at 1234 even though the page is now only 800 tall.
  // Reporting documentElement would pin the frame at its high-water mark for
  // good, and the page could never shrink again.
  const doc = {
    documentElement: { scrollHeight: 1234, ...(opts.doc || {}) },
    body: {
      scrollHeight: 800, offsetHeight: 800,
      getBoundingClientRect: () => ({ bottom: 800 }),
    },
    querySelectorAll: () => [slot],
    getElementById: (id) => sheets.find((s) => s.id === id) || null,
    createElement: () => ({ textContent: "" }),
    head: { appendChild: (s) => sheets.push(s) },
    querySelector: (sel) => sel.includes('"dec1"') ? slot
      : sel === 'meta[name="ream-frame" i]' && opts.meta !== undefined
        ? { getAttribute: (k) => (k === "content" ? opts.meta : null) } : null,
  };
  const scope = {
    document: doc,
    parent,
    scrollX: 0, scrollY: 0,
    addEventListener: (t, fn) => (listeners[t] ||= []).push(fn),
    getComputedStyle: () => ({ marginBottom: "0px" }),
    Array, JSON, Math, CSS: undefined,
    ...(opts.scope || {}),
  };
  scope.window = scope;
  const names = Object.keys(scope);
  new Function(...names, src)(...names.map((n) => scope[n]));
  return {
    slot, posted, parent, sheets,
    fire: (t, e) => (listeners[t] || []).forEach((fn) => fn(e)),
    has: (t) => (listeners[t] || []).length > 0,
  };
}

const sized = (over = {}) => ({
  origin: GALLERY,
  data: { type: "artifact-slot-sizes", sizes: [{ id: "dec1", height: 96 }] },
  ...over,
});

// 1b. a page wider than its frame (10 Oct 2026: gg-ops's crew page, a 1060px
// image in a 1085px frame). Its horizontal scrollbar takes 15px off the frame's
// viewport, so a report of the body's height alone leaves a SECOND vertical
// scrollbar inside the frame that runs almost its full height -- what Jeremy saw.
// The report adds the scrollbar's thickness; the horizontal one stays, honestly.
{
  const g = build({
    doc: { scrollWidth: 1111, clientWidth: 1085, clientHeight: 1219 },
    scope: { innerHeight: 1234 },
  });
  g.fire("load", {});
  ok(g.posted[0][0].height === 815,
     "a page wider than its frame reports its height plus the horizontal " +
     "scrollbar (800 + 15), so no second vertical scrollbar appears");
}
{
  const g = build({ doc: { scrollWidth: 1085, clientWidth: 1085, clientHeight: 1234 },
                    scope: { innerHeight: 1234 } });
  g.fire("load", {});
  ok(g.posted[0][0].height === 800, "a page that fits its width reports exactly its height");
}

// 1. what it reports on load
{
  const g = build();
  ok(g.has("load") && g.has("resize"), "reports on load and on resize");
  g.fire("load", {});
  ok(g.posted.length === 1, "posts exactly one message per trigger");
  const [msg, origin] = g.posted[0];
  ok(origin === GALLERY, "posts only to the gallery's origin, never '*'");
  ok(msg.type === "artifact-state", "labels the message");
  ok(msg.height === 800,
     "reports the BODY's height (800), not documentElement's viewport-floored " +
     "1234 -- reporting the latter makes the frame a one-way ratchet that can " +
     "grow and never shrink, leaving dead space under every released slot");
  ok(JSON.stringify(msg.slots) === '[{"id":"dec1","top":40,"left":10,"width":300}]',
     "reports the marked slot's page-coordinate rectangle, and nothing of its contents");
}
// 1c. A page that asks for a frame the window's height (16 Nov 2026: a claude.ai
// artifact sized itself from innerHeight and the frame grew to the cap). It says so
// with <meta name="ream-frame" content="viewport">, read on every report; anything
// else, or no tag, is the default.
{
  const g = build();
  g.fire("load", {});
  ok(g.posted[0][0].frame === "content", "a page that declares nothing reports frame content");
  for (const [v, want] of [["viewport", "viewport"], ["  ViewPort ", "viewport"],
                           ["content", "content"], ["fill", "content"], [null, "content"]]) {
    const h = build({ meta: v });
    h.fire("resize", {});
    ok(h.posted[0][0].frame === want, `a ream-frame of ${JSON.stringify(v)} reports frame ${want}`);
  }
  const t = build({ meta: "viewport" });
  t.fire("load", {});
  ok(t.posted[0][0].frame === "viewport", "(control) the declared page reports viewport");
  const u = build({ meta: { toString() { throw new Error("hostile"); } } });
  u.fire("load", {});
  ok(u.posted.length === 1 && u.posted[0][0].frame === "content", "a content that throws when read reports the default and still reports");
}
// 2. the return leg reserves the room
{
  const g = build();
  g.fire("message", sized());
  ok(g.slot.style.minHeight === "96px", "reserves the room the gallery measured");
}
// 3. and only from the gallery
{
  const g = build();
  g.fire("message", sized({ origin: "https://evil.example" }));
  ok(g.slot.style.minHeight === undefined, "ignores a size message from another origin");
}
// 4. bounds and shapes. A refused height reserves nothing, which is "0px" and
// not "untouched": the message carries the complete set of filled slots, so a
// mark it says nothing usable about is a mark nothing fills.
{
  for (const [h, why] of [[-1, "negative"], [20001, "absurd"], ["96", "a string"], [NaN, "NaN"], [Infinity, "Infinity"]]) {
    const g = build();
    const m = sized(); m.data.sizes = [{ id: "dec1", height: h }];
    g.fire("message", m);
    ok(g.slot.style.minHeight === "0px", `reserves nothing for a height that is ${why}`);
  }
  const g = build();
  const m = sized(); m.data.sizes = [{ id: "nope", height: 96 }];
  g.fire("message", m);
  ok(g.slot.style.minHeight === "0px", "ignores a size for a slot the page never marked");
}
// 4b. a slot the gallery stops filling releases its room
{
  const g = build();
  g.fire("message", sized());
  ok(g.slot.style.minHeight === "96px", "reserves the room while the slot is filled");
  const gone = sized(); gone.data.sizes = [];
  g.fire("message", gone);
  ok(g.slot.style.minHeight === "0px",
     "releases it once nothing fills that slot -- an answered question leaves no gap");
}
// 5. hostile payloads must not throw
{
  for (const d of [null, "string", 42, [], { type: "other" },
                   { type: "artifact-slot-sizes" },
                   { type: "artifact-slot-sizes", sizes: "nope" },
                   { type: "artifact-slot-sizes", sizes: [null, 7, {}] },
                   { type: "artifact-slot-sizes", sizes: new Array(200).fill({ id: "dec1", height: 96 }) }]) {
    const g = build();
    let threw = false;
    try { g.fire("message", sized({ data: d })); } catch (e) { threw = true; }
    ok(!threw, "survives a hostile size payload: " + JSON.stringify(d).slice(0, 40));
  }
}
// 6. it touches nothing but that one property
{
  const g = build();
  g.fire("message", sized());
  ok(Object.keys(g.slot.style).join() === "minHeight", "sets min-height and no other style");
}

// 6b. a question that stands above the page (a phone): its empty place says so, through a
// stylesheet, so the page's own text and markup stay as they were
{
  const g = build();
  const up = (above) => { const m = sized(); m.data.sizes = []; m.data.above = above; return m; };
  g.fire("message", sized());
  ok(g.sheets.length === 0, "adds no stylesheet while nothing stands above");
  g.fire("message", up(["dec1"]));
  ok(g.sheets.length === 1 && g.sheets[0].textContent.startsWith('[data-artifact-decision="dec1"]::before{')
     && g.sheets[0].textContent.includes("This question stands above the page."), "says so at the empty place");
  ok(g.slot.textContent === "", "and writes nothing into the page");
  g.fire("message", sized());
  ok(g.sheets.length === 1 && g.sheets[0].textContent === "", "takes it back once the question stands there");
  const own = build({ slotText: "Ask me in the chat" });
  own.fire("message", up(["dec1"]));
  ok(own.sheets.length === 0, "leaves a place the agent filled itself alone");
  for (const bad of ['dec1"]{}*{display:none}[x="', "nope", 7, null, "x".repeat(65)]) {
    const h = build();
    h.fire("message", up([bad]));
    ok(h.sheets.length === 0, "refuses an id that is not one: " + JSON.stringify(bad).slice(0, 30));
  }
  const foreign = build();
  foreign.fire("message", { ...up(["dec1"]), origin: "https://evil.example" });
  ok(foreign.sheets.length === 0, "and any other origin");
}

// 7. the hello: the gallery's script may have started listening after this page
// reported, so it asks for one more report. Answered for the gallery, from the
// window that embeds the page, and from nobody else.
{
  const hello = (over = {}) => ({ origin: GALLERY, data: { type: "artifact-hello" }, ...over });
  const g = build();
  g.fire("message", hello({ source: g.parent }));
  ok(g.posted.length === 1 && g.posted[0][0].type === "artifact-state",
     "answers the gallery's hello from the parent with a state report");
  ok(g.posted[0][1] === GALLERY, "and posts it to the gallery's origin, never '*'");
  ok(g.posted[0][0].height === 800, "the report is the usual one");
  const wrongOrigin = build();
  wrongOrigin.fire("message", hello({ source: wrongOrigin.parent, origin: "https://evil.example" }));
  ok(wrongOrigin.posted.length === 0, "ignores a hello from another origin");
  const wrongSource = build();
  wrongSource.fire("message", hello({ source: { postMessage() {} } }));
  ok(wrongSource.posted.length === 0, "ignores a hello from the gallery's origin that is not the parent window");
  const noSource = build();
  noSource.fire("message", hello({}));
  ok(noSource.posted.length === 0, "ignores a hello with no source");
  const other = build();
  other.fire("message", { origin: GALLERY, source: other.parent, data: { type: "artifact-helloo" } });
  other.fire("message", { origin: GALLERY, source: other.parent, data: null });
  other.fire("message", { origin: GALLERY, source: other.parent, data: "artifact-hello" });
  ok(other.posted.length === 0, "a near miss, null or a bare string is not a hello");
  const sizing = build();
  sizing.fire("message", sized({ source: sizing.parent }));
  ok(sizing.slot.style.minHeight === "96px" && sizing.posted.length === 0,
     "the size leg is unchanged and sends nothing");
}

console.log(`\n${passes} passed, ${fails} failed`);
process.exit(fails ? 1 : 0);
