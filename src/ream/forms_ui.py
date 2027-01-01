"""The gallery's half of answering a form (docs/agent/specs/2026-10-29-form-controls-design.md
3.3): the data block the page carries, `/forms.js` (the Submit bar and the summary sheet)
and the route that takes the batch. Kept out of gallery.py, which registers it with one line.

The gallery draws everything the reader confirms. The page's own controls only report values
(content.py FORM_JS); the labels, options and limits shown here and checked at submit come from
the field list stored at publish, never from the page.
"""

from __future__ import annotations

import json
from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from ream import access, agents, decisions, formanswer, formrecord, forms, people, store
from ream.content import _script_json

_STYLE = (
    "<style>"
    "#artifact-forms-bar{position:fixed;left:0;right:0;bottom:0;z-index:30;display:flex;"
    "flex-direction:column;gap:1px}"
    "#artifact-forms-bar .fbar{display:flex;align-items:center;gap:.8rem;padding:.55rem 1rem;"
    "background:var(--card,#fff);color:var(--ink,#111);border-top:1px solid var(--line,rgba(127,127,127,.35));"
    "font:.9rem/1.3 system-ui,sans-serif}"
    "#artifact-forms-bar .ftitle{font-weight:600;flex:0 1 auto;overflow:hidden;text-overflow:ellipsis;"
    "white-space:nowrap}"
    "#artifact-forms-bar .fcount{flex:1 1 auto;opacity:.75}"
    "#artifact-forms-bar button,.fsheet button{font:inherit;padding:.35rem .9rem;border-radius:.4rem;"
    "border:1px solid rgba(127,127,127,.5);background:transparent;color:inherit;cursor:pointer}"
    "#artifact-forms-bar button.fgo,.fsheet button.fgo{background:var(--accent,#2a6df4);"
    "border-color:var(--accent,#2a6df4);color:var(--on-accent,#fff)}"
    "#artifact-forms-bar .fbar.fsent .fcount{opacity:1;color:var(--ok,#2f7a45);font-weight:600}"
    "#artifact-forms-bar button[disabled],.fsheet button[disabled]{opacity:.7;cursor:not-allowed;filter:grayscale(.5)}"
    ".fscrim{position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:40;display:flex;"
    "align-items:center;justify-content:center;padding:1rem}"
    ".fsheet{background:var(--card,#fff);color:var(--ink,#111);max-width:42rem;width:100%;"
    "max-height:85vh;overflow:auto;border-radius:.6rem;padding:1.2rem;font:.95rem/1.4 system-ui,sans-serif}"
    ".fsheet h2{margin:0 0 .8rem;font-size:1.1rem}"
    ".fsheet dl{margin:0 0 1rem}.fsheet dt{font-weight:600;margin-top:.6rem}"
    ".fsheet dd{margin:.1rem 0 0;white-space:pre-wrap;overflow-wrap:anywhere}"
    ".fsheet .fblank{opacity:.6;font-style:italic}"
    ".fsheet .fnote{opacity:.75;font-size:.85em;margin-top:.1rem}"
    "#artifact-forms-bar .fstale{padding:.35rem 1rem;background:var(--card,#fff);color:var(--ink,#111);"
    "border-top:1px solid var(--line,rgba(127,127,127,.35));font:.85rem/1.35 system-ui,sans-serif}"
    "#artifact-forms-bar .fstale p{margin:.2rem 0 0;opacity:.85}"
    ".fsheet .ferr{color:var(--danger,#c0392b);margin:0 0 .8rem}"
    ".fsheet .fok{color:var(--ok,#2f7a45);font-weight:600;margin:0 0 .8rem}"
    ".fsheet .fbtns{display:flex;gap:.6rem;justify-content:flex-end}"
    "body.fhas{padding-bottom:4.5rem}"
    "</style>"
)


def payload(db, artifact_id: str, person: str) -> dict:
    """The page's open forms as the bar draws them: the STORED field list at each
    form's latest version, which the script trusts over anything the page says, and
    `person`'s own record of each (`form_answer`: what one person submitted is theirs). Only the
    forms `person` may answer are drawn."""
    with db.connect() as conn:
        addressed = dict(
            conn.execute(
                "select id, addressed_to from decision"
                " where artifact_id = %s and kind = 'form'",
                (artifact_id,),
            ).fetchall()
        )
        page = conn.execute(
            "select agent from artifact where id = %s", (artifact_id,)
        ).fetchone()
        owners = agents.page_owners(conn, page[0]) if page else ()
    # A form addressed to someone else gets no submit bar here (`decisions.may_answer`).
    shown = [
        f
        for f in forms.for_page(db, artifact_id)
        if decisions.addressed_ok_owners(
            person, addressed.get(f["decision_id"]), owners
        )
    ]
    with db.connect() as conn:
        records = {
            did: formanswer.newest_record(person, row, decision_record)
            for did, row, decision_record in conn.execute(
                "select d.id, f.answer_record, d.answer_record from decision d"
                " left join form_answer f on f.decision_id = d.id and f.person = %s"
                " where d.artifact_id = %s and d.kind = 'form'",
                (person, artifact_id),
            ).fetchall()
        }
        # A record left on an older version (an older image republished and moved only the
        # decision's) is brought onto the latest the way a write does, before it is drawn.
        records = {
            f["decision_id"]: formanswer.on_latest(
                conn,
                f["decision_id"],
                records.get(f["decision_id"]),
                f["version"],
                f["fields"],
                f["complete"],
                strict=False,
            )
            for f in shown
        }
    return {
        "artifact_id": artifact_id,
        "forms": [
            {
                "form": f["form"],
                "title": f["title"],
                "version": f["version"],
                "complete": f["complete"],
                "fields": f["fields"],
                # answered (his own submit still standing, else None), carried (written
                # back into the page's controls), relayed and stale (shown, never
                # written into the page): formrecord.gallery_view.
                **formrecord.gallery_view(records.get(f["decision_id"]), f["fields"]),
            }
            for f in shown
        ],
    }


def block(db, artifact_id: str, person: str) -> str:
    """The `<style>`, mount point, JSON data block and script tag for a live page, drawn
    even when no form is open yet: a form that turns up while he reads (a new version, or
    one published meanwhile) is fetched from `/a/{id}/forms.json` by the script and gets
    its Submit bar without a reload."""
    return (
        _STYLE
        + '<div id="artifact-forms-bar"></div>'
        + '<script type="application/json" id="artifact-forms">'
        + _script_json(payload(db, artifact_id, person))
        + "</script>"
        + '<script src="/forms.js" defer></script>'
    )


_MAX_BODY = 1_000_000


def register(
    router: APIRouter,
    db,
    *,
    same_origin: Callable[[Request], None],
    headers: Callable[[], dict[str, str]],
) -> None:
    @router.get("/forms.js")
    def forms_script() -> Response:
        return Response(
            FORMS_JS,
            media_type="text/javascript; charset=utf-8",
            headers={**headers(), "cache-control": "no-cache"},
        )

    @router.get("/a/{artifact_id}/forms.json")
    def forms_data(
        artifact_id: str, person: people.Person = people.CURRENT
    ) -> JSONResponse:
        """The page's open forms, as the bar draws them: the same payload the page view
        carries, for a form that turned up after the page loaded. Display only, behind
        the same sign-in as the page; an archived, binned or unknown page is 404, as
        its view draws no bar."""
        access.require_page_read(db, person, artifact_id)
        with db.connect() as conn:
            row = conn.execute(
                "select archived_at, deleted_at from artifact where id = %s",
                (artifact_id,),
            ).fetchone()
        if row is None or row[0] is not None or row[1] is not None:
            raise HTTPException(404, "no such page")
        return JSONResponse(
            payload(db, artifact_id, person.id),
            headers={**headers(), "cache-control": "no-store"},
        )

    @router.post("/a/{artifact_id}/forms/{form}")
    async def submit_form(
        artifact_id: str,
        form: str,
        request: Request,
        person: people.Person = people.CURRENT,
    ):
        same_origin(request)
        access.require_page_read(db, person, artifact_id)
        ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise HTTPException(415, "send application/json")
        # Cap the body before parsing: a form's values are small, and a client
        # that streams without a Content-Length is cut off as it reads.
        declared = request.headers.get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > _MAX_BODY:
            raise HTTPException(413, "the submission is too large")
        raw = b""
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > _MAX_BODY:
                raise HTTPException(413, "the submission is too large")
        try:
            body = json.loads(raw)
        except ValueError:
            raise HTTPException(400, "not JSON") from None
        version = body.get("version") if isinstance(body, dict) else None
        if (
            not isinstance(body, dict)
            or isinstance(version, bool)
            or not isinstance(version, int)
        ):
            return JSONResponse(
                {"detail": "send {version, values}", "field": None}, status_code=422
            )

        def work():
            with db.connect() as conn:
                row = conn.execute(
                    "select id from decision where artifact_id = %s and kind = 'form'"
                    " and form_name = %s and closed_at is null",
                    (artifact_id, form),
                ).fetchone()
            if row is None:
                raise store.NotFound()
            return formanswer.submit(
                db,
                row[0],
                version=version,
                values=body.get("values"),
                person=person,
            )

        try:
            record = await run_in_threadpool(work)
        except formanswer.SubmitRefused as exc:
            return JSONResponse(
                {"detail": exc.detail, "field": exc.field}, status_code=exc.status
            )
        except store.NotFound:
            raise HTTPException(404, "no such form") from None
        except store.ScanFailed:
            raise HTTPException(
                503, "the secret check could not run; nothing was stored"
            ) from None
        total = len(record["answers"])
        return JSONResponse(
            {
                "ok": True,
                "answered": total - len(record["blank"]),
                "total": total,
                "blank": record["blank"],
                "answered_at": record["answered_at"],
            }
        )


FORMS_JS = r"""(function(){
"use strict";
var data=null,frame=document.getElementById("artifact-frame"),bar=document.getElementById("artifact-forms-bar");
try{data=JSON.parse(document.getElementById("artifact-forms").textContent)}catch(e){}
if(!data||!frame||!bar||!Array.isArray(data.forms))return;
var origin;try{origin=new URL(frame.getAttribute("src"),location.href).origin}catch(e){return}
var FMX=200,FMV=10000,by=Object.create(null);
// The draft is this tab's and one person's: with sign-in on their id is in its key.
var who=document.body.getAttribute("data-viewer");who=who?who+":":"";
function key(f){return"artifact-form:"+who+data.artifact_id+":"+f.form}
function isBlank(spec,v){
  if(spec.type==="checkbox"&&!(spec.options&&spec.options.length))return false;
  if(spec.type==="checkbox")return!Array.isArray(v)||!v.length;
  if(v===null||v===undefined)return true;
  if(typeof v==="string")return!v.trim();
  return false}
// Only the stored field names survive, with the same caps the page side applies.
function clean(f,raw){var out=Object.create(null),n=0;
  f.fields.forEach(function(spec){
    if(!Object.prototype.hasOwnProperty.call(raw,spec.name)||n>=FMX)return;
    var v=raw[spec.name];n++;
    if(typeof v==="string")v=v.slice(0,FMV);
    else if(Array.isArray(v))v=v.slice(0,FMX).filter(function(x){return typeof x==="string"}).map(function(x){return x.slice(0,FMV)});
    else if(typeof v!=="boolean"&&typeof v!=="number"&&v!==null)return;
    out[spec.name]=v});
  var o={};for(var k in out)o[k]=out[k];return o}
// A draft written against another version of the form never fills a field whose earlier
// answer went stale: the changed question starts empty (design 3.5).
function load(f){try{var s=sessionStorage.getItem(key(f));if(!s)return null;
  var d=JSON.parse(s);if(!d||typeof d!=="object")return null;
  d=clean(f,d);
  if(sessionStorage.getItem(key(f)+":v")!==String(f.version))(f.stale||[]).forEach(function(x){delete d[x.name]});
  return Object.keys(d).length?d:null}catch(e){return null}}
// Signing out deletes what this tab holds (`_ASKS_JS`), so nothing is written after it.
var over=false;document.addEventListener("ream-forget",function(){over=true});
// Every request says whom this page was drawn for: the server refuses it for anybody else (`signin.not_theirs`).
function asViewer(h){var v=document.body&&document.body.getAttribute&&document.body.getAttribute("data-viewer");if(v)h["X-Ream-Viewer"]=v;return h}
function save(f){if(over)return;try{sessionStorage.setItem(key(f),JSON.stringify(f.values));sessionStorage.setItem(key(f)+":v",String(f.version))}catch(e){}}
// What the page's controls are filled with on load: his own stored answers (carried over a
// republish included), and over them any non-blank value of the tab's draft. Relayed answers
// and stale ones are shown by the gallery but never written into the page.
function fillOf(f,draft){var o={},k,c=f.carried||{},have=false;
  for(k in c)if(Object.prototype.hasOwnProperty.call(c,k))o[k]=c[k];
  if(draft)f.fields.forEach(function(spec){
    if(Object.prototype.hasOwnProperty.call(draft,spec.name)&&!isBlank(spec,draft[spec.name]))o[spec.name]=draft[spec.name]});
  o=clean(f,o);for(k in o){have=true;break}
  return have?o:null}
function value(f,spec){return f.values?f.values[spec.name]:undefined}
function counts(f){var done=0,missing=false;
  f.fields.forEach(function(spec){
    if(isBlank(spec,value(f,spec))){if(spec.required||f.complete==="all")missing=true}else done++});
  return{done:done,total:f.fields.length,missing:missing}}
function el(tag,cls,text){var e=document.createElement(tag);if(cls)e.className=cls;
  if(text!==undefined)e.textContent=text;return e}
// Buttons here may have moved: /gallery.js measures, and holds a pointer's press back for `ms`
// (0: the reader's own act; nothing said: the page's, half a second).
function moved(ms){try{document.dispatchEvent(new CustomEvent("ream-look",{detail:ms}))}catch(x){}}
function refresh(f){var c=counts(f);
  // Once sent, the bar says so plainly and Submit becomes "Send again": a quiet
  // "last sent" suffix read as nothing having happened (Jeremy, 2 Nov 2026).
  f.count.textContent=(f.answered?"\u2713 Sent "+when(f.answered.answered_at)+" \u00b7 ":"")+c.done+" of "+c.total+" answered";
  f.row.className=f.answered?"fbar fsent":"fbar";
  f.go.textContent=f.answered?"Send again":"Submit";
  // Sent and not being changed: the page shows a read-only summary instead of the form, so
  // there is nothing to submit until he presses Change answers.
  f.go.hidden=summaryOn(f);
  f.go.disabled=!f.values||c.missing;
  f.go.title=c.missing?(f.complete==="all"?"Every field needs an answer":"A required field is blank"):""}
function summaryOn(f){return!!(f.answered&&!f.editing)}
// What he sent, one row per stored field, read from the answers on record.
function summaryOf(f){var rows=[],c=f.carried||{};
  f.fields.forEach(function(spec){
    var s=Object.prototype.hasOwnProperty.call(c,spec.name)?shown(spec,c[spec.name]):null;
    rows.push({label:spec.label||spec.name,text:s===null?"(no answer)":s})});
  return{title:f.title,when:f.answered?when(f.answered.answered_at):"",rows:rows}}
// Tell the page which of the two it shows. Posts only on a change (or when focus is wanted)
// and only once the page has reported, so a page that is not listening yet is never sent to.
function sync(f,focus){if(!f.ready)return;
  var on=summaryOn(f),s=on?summaryOf(f):null,key=on?JSON.stringify(s):"";
  if(key===f.shown&&!focus)return;f.shown=key;
  frame.contentWindow.postMessage({type:"artifact-form-summary",form:f.form,summary:s,focus:!!focus},origin)}
function when(iso){try{return new Date(iso).toLocaleString([],{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"})}catch(e){return""}}
function optLabel(spec,v){var o=(spec.options||[]).filter(function(x){return x.value===v})[0];
  return o?o.label:String(v)}
function shown(spec,v){
  if(isBlank(spec,v))return null;
  if(spec.type==="checkbox"&&!(spec.options&&spec.options.length))return v?"Yes":"No";
  if(Array.isArray(v))return v.map(function(x){return optLabel(spec,x)}).join(", ");
  if(spec.type==="radio"||spec.type==="select")return optLabel(spec,v);
  return String(v)}
// An earlier answer that was not carried: what he answered, on which version, and why it starts empty.
function staleLine(x,now){
  var why=x.reason==="removed"?"the question was removed":"the question changed"+(now&&x.label&&now!==x.label?" (it read: "+x.label+")":"");
  return"Earlier answer, version "+x.version+": "+(x.text||"")+" \u2014 not carried, "+why}
function body(f){var out=Object.create(null);
  f.fields.forEach(function(spec){var v=value(f,spec);
    if(spec.type==="radio"&&(v===undefined||v===""))v=null;
    if(v===undefined)return;
    if(Array.isArray(v)&&!v.length)return;
    if(typeof v==="string"&&!v.trim())return;
    if(v===null)return;out[spec.name]=v});
  var o={};for(var k in out)o[k]=out[k];return o}
function sheet(f){
  // What the sheet shows is exactly what Confirm posts: one frozen copy, taken now. A
  // later report from the page cannot swap it (see the message handler, which closes
  // the sheet if the values move while it is open).
  var sent=body(f),scrim=el("div","fscrim"),box=el("div","fsheet"),h=el("h2","",f.title+" — send these answers?"),
    dl=el("dl"),err=el("p","ferr"),btns=el("div","fbtns"),no=el("button","","Back"),go=el("button","fgo","Confirm and send");
  box.setAttribute("role","dialog");box.setAttribute("aria-modal","true");err.hidden=true;
  f.fields.forEach(function(spec){var dt=el("dt","",spec.label||spec.name),dd,s=shown(spec,sent[spec.name]),
      c=f.carried&&Object.prototype.hasOwnProperty.call(f.carried,spec.name)?shown(spec,f.carried[spec.name]):null,
      r=f.relayed&&Object.prototype.hasOwnProperty.call(f.relayed,spec.name)?f.relayed[spec.name]:null;
    dd=s===null?el("dd","fblank","(blank)"):el("dd","",s);dl.appendChild(dt);dl.appendChild(dd);
    if(c!==null&&c!==s)dl.appendChild(el("dd","fnote","On record from his last send: "+c));
    if(r&&r.text!==s)dl.appendChild(el("dd","fnote",(r.source==="mcp"?"On record, passed on by an app"+(r.by?" ("+r.by+")":""):"On record, relayed from "+r.source+(r.by?" by "+r.by:""))+": "+r.text));
    (f.stale||[]).forEach(function(x){if(x.name===spec.name)dl.appendChild(el("dd","fnote",staleLine(x,spec.label)))})});
  var names=Object.create(null);f.fields.forEach(function(spec){names[spec.name]=1});
  (f.stale||[]).forEach(function(x){if(names[x.name])return;
    dl.appendChild(el("dt","",(x.label||x.name)+" (no longer asked)"));
    dl.appendChild(el("dd","fnote",staleLine(x)))});
  no.type="button";go.type="button";btns.appendChild(no);btns.appendChild(go);
  [h,dl,err,btns].forEach(function(n){box.appendChild(n)});scrim.appendChild(box);
  function close(){scrim.remove();document.removeEventListener("keydown",esc,true);
    if(f.closeSheet===shut)f.closeSheet=null}
  // It uncovers what lay under it, at a moment or in a place the page may have chosen, so
  // /gallery.js holds a pointer's next press back; Escape makes nothing wait.
  function shut(){try{document.dispatchEvent(new CustomEvent("ream-moved"))}catch(x){}close()}
  f.closeSheet=shut;
  function esc(e){if(e.key==="Escape"){e.preventDefault();close()}}
  document.addEventListener("keydown",esc,true);
  no.addEventListener("click",shut);
  scrim.addEventListener("click",function(e){if(e.target===scrim)shut()});
  go.addEventListener("click",function(){go.disabled=true;err.hidden=true;
    fetch("/a/"+encodeURIComponent(data.artifact_id)+"/forms/"+encodeURIComponent(f.form),{
      method:"POST",credentials:"same-origin",headers:asViewer({"Content-Type":"application/json","Accept":"application/json"}),
      body:JSON.stringify({version:f.version,values:sent})})
    .then(function(r){return r.json().catch(function(){return{}}).then(function(j){return{r:r,j:j}})})
    .then(function(x){moved(350);
      if(x.r.ok){f.answered={answered_at:x.j.answered_at};f.carried=sent;f.editing=false;refresh(f);sync(f,false);
        // Say it was sent, in the sheet he is looking at, and leave it open until he closes it.
        h.textContent="\u2713 Sent \u2014 "+f.title;
        var okp=el("p","fok","Your answers were sent"+(x.j.answered_at?" at "+when(x.j.answered_at):"")+". Use Change answers on the page to edit them.");
        box.insertBefore(okp,dl);no.remove();go.remove();
        var done=el("button","fgo","Close");done.type="button";done.addEventListener("click",function(){shut();sync(f,true)});
        btns.appendChild(done);done.focus();return}
      var lab="";f.fields.forEach(function(s){if(s.name===x.j.field)lab=s.label||s.name});
      err.textContent=(lab?lab+": ":"")+(x.j.detail||("It was not sent ("+x.r.status+")"));
      err.hidden=false;go.disabled=false})
    .catch(function(){moved(350);err.textContent="It was not sent: the gallery could not be reached.";
      err.hidden=false;go.disabled=false})
    .then(function(){moved(0)})});
  document.body.appendChild(scrim);go.focus()}
// A form that turned up after the page loaded: the page's snapshot names a form this bar has
// no data for, so ask the gallery for the page's current open forms (stored fields, never the
// page's claim) and draw the bar for the ones not yet drawn. One ask in flight at a time.
var asking=false;
function addForm(f){
  if(by[f.form]||!f||typeof f.form!=="string"||!Array.isArray(f.fields))return false;
  document.body.classList.add("fhas");
  f.values=null;f.awaiting=false;f.editing=false;f.ready=false;f.shown="";by[f.form]=f;
  var row=el("div","fbar"),t=el("span","ftitle",f.title);f.row=row;
  f.count=el("span","fcount");f.go=el("button","fgo","Submit");f.go.type="button";
  f.go.addEventListener("click",function(){if(!f.go.disabled)sheet(f)});
  row.appendChild(t);row.appendChild(f.count);row.appendChild(f.go);bar.appendChild(row);refresh(f);
  if(f.stale&&f.stale.length){
    var box=el("details","fstale"),sum=el("summary","",f.title+": "+f.stale.length+" earlier answer"+(f.stale.length>1?"s":"")+" not carried");
    box.appendChild(sum);
    f.stale.forEach(function(x){box.appendChild(el("p","",(x.label||x.name)+" \u2014 "+staleLine(x)))});
    bar.appendChild(box)}
  return true}
data.forms.forEach(addForm);
function fetchForms(then){
  if(asking||typeof fetch!=="function")return;asking=true;
  fetch("/a/"+encodeURIComponent(data.artifact_id)+"/forms.json",{credentials:"same-origin",headers:asViewer({"Accept":"application/json"})})
  .then(function(r){return r.ok?r.json():null})
  .then(function(j){asking=false;var added=false;
    if(j&&Array.isArray(j.forms))j.forms.forEach(function(f){if(addForm(f))added=true});
    if(added){then();moved()}})
  .catch(function(){asking=false})}
addEventListener("message",function(e){
  if(e.source!==frame.contentWindow||e.origin!==origin)return;
  // Of any other message nothing here moves: it is not measured.
  var d=e.data;if(!d||typeof d.form!=="string"||!by[d.form]){handle(d,true);return}
  moved(350);handle(d,true);moved()});
function handle(d,again){
  if(!d||typeof d!=="object"||typeof d.form!=="string")return;
  if(d.type==="artifact-form-edit"){var g=by[d.form];
    if(g&&g.answered&&!g.editing){g.editing=true;refresh(g);sync(g,true)}return}
  if(d.type!=="artifact-form")return;
  if(!d.values||typeof d.values!=="object")return;
  var f=by[d.form];
  if(!f){if(again&&d.type==="artifact-form")fetchForms(function(){handle(d,false)});return}
  f.ready=true;if(d.load===true)f.shown="";
  if(d.load===true){var fill=fillOf(f,load(f));
    if(fill){f.awaiting=true;frame.contentWindow.postMessage({type:"artifact-form-fill",form:f.form,values:fill},origin);sync(f,false);return}}
  f.awaiting=false;
  var before=f.closeSheet?JSON.stringify(body(f)):null;
  f.values=clean(f,d.values);save(f);
  // The sheet is open on an earlier set of values: close it rather than let it say one
  // thing and send another; he reopens it to review the new ones.
  if(f.closeSheet&&JSON.stringify(body(f))!==before)f.closeSheet();
  refresh(f);sync(f,false)}
})();
"""
