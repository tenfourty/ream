// Runs the REAL /inbox.js against a small fake document: a press on a question's option or
// Send waits once the window has the focus again, and nothing else in the Inbox does.
import fs from "node:fs";
const src = fs.readFileSync(process.argv[2], "utf8");
let fails = 0, passes = 0;
const ok = (c, m) => { c ? passes++ : fails++; console.log((c ? "ok   " : "FAIL: ") + m); };

function build() {
  // The clock moves only by `look` (the page's timer runs) or by hand (it does not).
  const t = { now: 1e6, has: true, timers: new Map() }; let ids = 0;
  const on = { win: {}, doc: {} };
  const listen = (where) => (n, fn) => (where[n] ||= []).push(fn);
  const line = { el: null }, card = { getBoundingClientRect: () => ({ top: 100, height: 300 }), addEventListener() {},
    querySelector: (q) => (q === ".lostpress" ? line.el : null), appendChild(p) { line.el = p; } };
  const form = {}, body = { tagName: "BODY" };
  // An element of the card: `inForm` for what stands in the answer's form.
  const el = (tag, inForm, more = {}) => { const e = { tagName: tag, ...more };
    e.closest = (q) => (q === ".ask" ? card : q === "form.choose" ? (inForm ? form : null)
      : q.split(",").includes(tag.toLowerCase()) ? e : null); return e; };
  t.send = el("BUTTON", true); t.radio = el("INPUT", true); t.label = el("LABEL", true, { control: t.radio });
  t.remark = el("TEXTAREA", true, { selectionStart: 0 }); t.link = el("A", false);
  const doc = { activeElement: body, hasFocus: () => t.has, addEventListener: listen(on.doc), dispatchEvent() {},
    createElement: () => ({ style: {}, setAttribute() {}, remove() { line.el = null; } }) };
  new Function("document", "window", "performance", "requestAnimationFrame", "setTimeout", "clearTimeout", src)(
    doc, { addEventListener: listen(on.win) }, { now: () => t.now }, (fn) => fn(),
    (fn, ms) => { t.timers.set(++ids, { fn, at: t.now + ms }); return ids; }, (id) => t.timers.delete(id));
  const fire = (where, n, e = {}) => {
    e = { timeStamp: t.now, stopped: false, prevented: false, ...e,
      preventDefault() { this.prevented = true; }, stopImmediatePropagation() { this.stopped = true; } };
    for (const fn of on[where][n] || []) { fn(e); if (e.stopped) break; }
    return e; };
  t.said = () => (line.el ? line.el.textContent : "");
  t.look = (ms = 100) => { for (const end = t.now + ms; t.now < end;) { t.now += 10;
    for (const [id, x] of [...t.timers]) if (x.at <= t.now && t.timers.delete(id)) x.fn(); } };
  t.leave = () => { t.has = false; fire("win", "blur"); };
  t.come = () => { t.has = true; fire("win", "focus"); };
  // Whether a press, or a key, did what it is for.
  t.press = (on_) => { fire("doc", "pointerdown", { target: on_ }); return !fire("doc", "click", { target: on_, detail: 1 }).prevented; };
  t.key = (on_, key, repeat = false) => !fire("win", "keydown", { target: on_, key, repeat }).prevented;
  t.up = (on_, key) => !fire("win", "keyup", { target: on_, key }).prevented;
  return t;
}

{ const t = build(); t.now += 5000;
  ok(t.timers.size === 0, "a page nobody left runs no timer");
  ok(t.press(t.label) && t.press(t.send) && t.key(t.send, "Enter"), "and an option, Send and a key count at once"); }
for (const [name, away] of [["a second", 1000], ["less than one look", 5]]) {
  const t = build(); t.leave(); t.look(away); t.come();
  ok(!t.press(t.send) && t.said() === "That was a little early. Please press again.", `away for ${name}: Send does nothing, and says so`);
  ok(!t.press(t.label), "an option neither");
  t.now += 499; ok(!t.press(t.send), "for half a second");
  t.now += 1; ok(t.press(t.send) && t.said() === "", "then it counts, and the line goes"); }
{ const t = build(); t.now += 5000; t.has = false; t.look(1000); t.come();
  ok(!t.press(t.send) && !t.key(t.send, "Enter"), "the window comes back and no blur was sent when it went: a press waits");
  t.now += 800; ok(t.press(t.send) && t.key(t.send, "Enter"), "and then it counts"); }
{ const t = build(); t.leave(); t.look(1000); t.has = true;
  ok(!t.press(t.send), "a press that comes before the window's own focus event waits too");
  t.now += 500; ok(t.press(t.send), "and the next one counts"); }
{ const t = build(); t.leave(); t.look(1000);
  ok(!t.press(t.send), "a press while the window has no focus");
  t.now += 500; ok(t.press(t.send), "is refused once, should the browser never say it has"); }
{ const t = build(); t.leave(); t.look(1000); t.come(); t.look(200);
  ok(t.timers.size === 0, "the timer ends once the window is back"); }
for (const key of ["Enter", " "]) { const t = build(), name = key === " " ? "Space" : key; t.leave(); t.look(1000); t.come();
  t.now += 700; ok(!t.key(t.send, key) && !t.up(t.send, key), name + ": no key's press for 0.8 s");
  t.now += 200; ok(!t.key(t.send, key, true), name + ": one held down goes on doing nothing");
  ok(t.key(t.send, key) && t.up(t.send, key), name + ": pressed anew, it counts"); }
{ const t = build(); t.leave(); t.look(1000); t.come();
  ok(t.press(t.link) && t.key(t.link, "Enter"), "a link changes nothing and never waits");
  ok(t.press(t.remark) && t.key(t.remark, " ") && t.key(t.remark, "x"), "nor does writing a remark");
  ok(t.key(t.send, "Tab") && t.key(t.radio, "ArrowDown") && t.said() === "", "nor moving about with the keyboard"); }

console.log(`\n${passes} passed, ${fails} failed`);
process.exit(fails ? 1 : 0);
