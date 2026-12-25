import asyncio
import html as _html
import json
import math
import time
from collections.abc import Sequence
from datetime import datetime

from fastapi import FastAPI, Form, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
)
from starlette.concurrency import run_in_threadpool

from ream import (
    dbquery,
    dbrules,
    decisions,
    email_share,
    events,
    frame_pass,
    hosts,
    image_store,
    links,
    mail,
    pagedb,
    pagediff,
    pageframe,
    pagetheme,
    pageviews,
    settings,
    stamp,
    store,
    templates,
    textvars,
    viewlimits,
    viewtoken,
)
from ream.db import Database
from ream.store import (
    gallery_origin,  # re-exported: ream.content.gallery_origin still resolves
)
from ream.text import LEADING_DOCTYPE as _LEADING_DOCTYPE

_BASE_CSP = (
    "default-src 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'unsafe-inline'; font-src 'self' data:; form-action 'none'; "
    "base-uri 'none'; worker-src 'none'; webrtc 'block'; "
)


link_origin = (
    hosts.link_origin
)  # one function, with the link host app (`hosts.link_origin`)


def headers_for(live: bool, parent: str | None = None) -> dict[str, str]:
    """`parent` is the one origin allowed to frame the page: the gallery's, or for a link view
    the link origin only."""
    connect = "connect-src 'self'; " if live else "connect-src 'none'; "
    return {
        "content-security-policy": _BASE_CSP
        + connect
        + f"frame-ancestors {parent or gallery_origin()}",
        "referrer-policy": "no-referrer",
        "x-content-type-options": "nosniff",
        "x-dns-prefetch-control": "off",
        "cross-origin-opener-policy": "same-origin",
        "cross-origin-resource-policy": "same-origin",
        "permissions-policy": "geolocation=(), camera=(), microphone=(), payment=()",
        "cache-control": "no-store",
    }


SHIM = "<script>window.claude={use:async(n)=>null};</script>"  # replaced in Task 7

# An older version is inert, which is NOT the same as having no runtime. The
# design says every name RESOLVES null on a version path; a page written to the
# contract does `const db = await window.claude.use("db")` and branches on null,
# so removing window.claude entirely makes that page throw a TypeError instead
# of degrading. Serve the null shim there and let the page render read-only.
INERT_SHIM = (
    "<script>window.claude={use:async(n)=>null};window.storage=null;"
    "window.runtime={use:async()=>null};</script>"
)

# The changes view is served with the live headers but is not live for the runtime: no token.
NULL_RUNTIME = "<script>window.runtime={use:async()=>null};</script>"

# THE LIVE PAGE'S RUNTIME (live pages slice 2; spec `2026-12-21-live-pages-slice2-design.md`,
# "The runtime shim"). A constant: the per-view values (token, gallery origin, person) arrive as
# the one argument `C`, spliced by `runtime_shim` through `_script_json`. `window.claude` is
# the separate null stub and is not touched. Kept under `RUNTIME_MAX_BYTES`
# (`tests/test_runtime_shim.py`). The token is spliced into the inline script text, so a page's own
# script can read it (or wrap `fetch`) and use it, off the page too: it is the page's own read
# access, at the viewer's level, for at most 12 hours (spec, Known limits). It travels only in an
# `Authorization` header, never in a URL.
RUNTIME_MAX_BYTES = 12000
RUNTIME_JS = r"""var D=document,tok=C.t,rv=null,rs=0,rc=null,cur=null,gen=0,on=0,ctl=null,rn=null,lr=0,subs=[],K={},Q=[],bz=0,wn=0,W=Object.create(null),U=C.user,A="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
function E(c,m){var e=new Error(m||c);e.code=c;return e}
function nap(ms){return new Promise(function(f){setTimeout(f,ms)})}
function cp(v){return v===undefined?v:JSON.parse(JSON.stringify(v))}
function enc(s){return encodeURIComponent(s)}
function IE(r){var e=E("invalid_argument");e.reason=r;return e}
function iso(v){return v!==null&&typeof v==="object"&&!Array.isArray(v)}
function pr(p){return p.split("/").slice(0,-1).join("/")}
function mt(w){return{fromCache:false,hasPendingWrites:!!w}}
function mk(n){var a=new Uint8Array(32),s="",i;while(s.length<n){crypto.getRandomValues(a);for(i=0;i<32&&s.length<n;i++)if(a[i]<248)s+=A[a[i]%62]}return s}
function mg(a,b){var r=Object.assign({},a),k,v;for(k in b){v=b[k];if(iso(v)&&v.__delete__===true&&Object.keys(v).length===1)delete r[k];else r[k]=iso(v)?mg(iso(r[k])?r[k]:{},v):cp(v)}return r}
function ap(s,o){return o.k==="delete"?{x:0}:o.k==="set"?{x:1,d:cp(o.d)}:o.k==="update"&&!s.x?s:{x:1,d:mg(s.x?s.d:{},o.d)}}
function kf(p,j){var k=K[p];if(!j.exists)K[p]={x:0,v:0};else if(!k||!k.x||k.v<=j.version)K[p]={x:1,v:j.version,d:j.data}}
function vw(p,fb){var k=K[p],s=k?{x:k.x,d:k.d}:fb||{x:0},w=0;Q.forEach(function(b){b.o.forEach(function(o){if(o.p===p){s=ap(s,o);w=1}})});return{x:s.x,d:s.d,w:w}}
function ty(v){return v===null?0:typeof v==="boolean"?1:typeof v==="number"?2:typeof v==="string"?3:Array.isArray(v)?4:5}
function gf(d,f){var v=d;f.split(".").forEach(function(k){v=iso(v)&&Object.prototype.hasOwnProperty.call(v,k)?v[k]:undefined});return v}
function eq(a,b){return JSON.stringify(a)===JSON.stringify(b)}
function cm(a,b){return a<b?-1:a>b?1:0}
function ft(d,F){var v=gf(d,F[0]),o=F[1],x=F[2];if(v===undefined)return false;
if(o==="in")return Array.isArray(x)&&x.some(function(y){return ty(y)===ty(v)&&eq(y,v)});
if(o==="contains")return typeof v==="string"?typeof x==="string"&&v.indexOf(x)>=0:Array.isArray(v)&&v.some(function(y){return eq(y,x)});
if(ty(v)!==ty(x))return false;
if(o==="==")return eq(v,x);if(o==="!=")return !eq(v,x);
if(ty(v)>3)return false;
return o==="<"?v<x:o==="<="?v<=x:o===">"?v>x:v>=x}
function stop(){gen++;on=0;if(ctl)try{ctl.abort()}catch(e){}}
function fail(c){var l=subs;subs=[];stop();l.forEach(function(L){L.x=1;clearTimeout(L.t);if(L.eb)try{L.eb(E(c))}catch(e){}})}
function renew(){
if(rn)return rn;
if(Date.now()-lr<5000){fail("revoked");return Promise.reject(E("revoked"))}
lr=Date.now();
rn=new Promise(function(ok,no){
var t=setTimeout(function(){end(0)},10000);
function on_(e){var d=e.data;if(e.source===parent&&e.origin===C.g&&d&&d.type==="artifact-view-pass"&&typeof d.pass==="string")end(d.pass)}
function bad(){rn=null;fail("revoked");no(E("revoked"))}
function end(p){clearTimeout(t);removeEventListener("message",on_);
if(!p)return bad();
fetch("/_db/token",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({pass:p})})
.then(function(r){return r.ok?r.json():Promise.reject()})
.then(function(j){tok=j.token;if(U)U.write=!!j.write;rn=null;ok()},bad)}
addEventListener("message",on_);
try{parent.postMessage({type:"artifact-view-renew"},C.g)}catch(e){end(0)}
});
return rn}
async function api(u,again){
var r,j={};
try{r=await fetch(u,{headers:{authorization:"Bearer "+tok}})}catch(e){throw E("unavailable")}
if(r.status===401&&!again){await renew();return api(u,1)}
try{j=await r.json()}catch(e){}
if(!r.ok){var e=E(r.status===429?"resource_exhausted":r.status===401?"revoked":j.code||"unavailable");e.wait=+r.headers.get("retry-after")||1;throw e}
if(rv===null||rs)rv=j.rv;
return j}
function got(j){if(rs)rc=rc===null?j.cursor:Math.min(rc,j.cursor);else if(cur===null)cur=j.cursor}
function ds(id,ex,d,w){return{id:id,exists:!!ex,data:function(){return ex?cp(d):undefined},metadata:mt(w)}}
function qs(items,w){var docs=items.map(function(i){return ds(i.path.split("/").pop(),true,i.data)});
return{docs:docs,size:docs.length,empty:!docs.length,metadata:mt(w),forEach:function(f){docs.forEach(f)}}}
async function refetch(L,first){
try{
var j=await api(L.u());
if(L.x)return;
got(j);L.fill(j)
}catch(e){
if(L.x)return;
if(e.code==="resource_exhausted"){await nap(e.wait*1000);return refetch(L,first)}
L.x=1;subs=subs.filter(function(s){return s!==L});
if(L.eb)try{L.eb(e)}catch(z){}
return}
if(first)kick()}
function pq(L){
var B={},ps={},p,it=[],w=0,o=L.o||"",d=o[0]==="-",f=d?o.slice(1):o;
L.b.forEach(function(i){B[i.path]=i.data;ps[i.path]=1});
for(p in K)if(pr(p)===L.c)ps[p]=1;
Q.forEach(function(b){b.o.forEach(function(x){if(pr(x.p)===L.c)ps[x.p]=1})});
for(p in ps){var v=vw(p,B[p]!==undefined?{x:1,d:B[p]}:0);if(v.w)w=1;
if(v.x&&L.w.every(function(F){return ft(v.d,F)})){var y=f?gf(v.d,f):0;if(!f||(y!==undefined&&ty(y)<4))it.push({path:p,data:v.d,v:y})}}
it.sort(function(a,b){var x=f?ty(a.v)-ty(b.v)||cm(a.v,b.v):0;return x?(d?-x:x):cm(a.path,b.path)});
if(L.l)it=it.slice(0,L.l);
return qs(it,w)}
function fire(ps){subs.slice().forEach(function(L){if(L.x||!L.ok)return;
try{if(L.p!==undefined){if(ps.indexOf(L.p)>=0){var v=vw(L.p);L.cb(ds(L.p.split("/").pop(),v.x,v.d,v.w))}}
else if(ps.some(function(p){return pr(p)===L.c}))L.cb(pq(L))}catch(e){}})}
function kick(){if(on||!subs.length||cur===null||D.hidden)return;on=1;loop(++gen)}
async function all(){
rs=1;rc=null;
await Promise.all(subs.slice().map(function(L){return refetch(L)}));
rs=0;if(rc!==null)cur=rc}
async function loop(g){
while(g===gen){
var r,j;
try{
ctl=new AbortController();
r=await fetch("/_db/live?wait=25&cursor="+cur+(rv===null?"":"&rv="+rv),{headers:{authorization:"Bearer "+tok},signal:ctl.signal});
if(g!==gen)return;
if(r.status===401){await renew();continue}
if(r.status===429){await nap((+r.headers.get("retry-after")||1)*1000);continue}
if(!r.ok)throw 0;
j=await r.json()
}catch(e){if(g!==gen)return;await nap(3000);continue}
if(g!==gen)return;
if(j.reset){K={};await all();continue}
var tc=[];
(j.changes||[]).forEach(function(c){
var k=K[c.path],par=pr(c.path);
if(k&&(c.exists?k.x&&k.v>=c.version:!k.x))return;
K[c.path]=c.exists?{x:1,v:c.version,d:c.data}:{x:0,v:0};tc.push(c.path);
subs.slice().forEach(function(L){
if(!L.x&&L.c!==undefined&&L.c===par){clearTimeout(L.t);L.t=setTimeout(function(){refetch(L)},300)}
})});
if(tc.length)fire(tc);
cur=j.cursor}}
function sub(L,cb,eb){
if(subs.length>=64){var e=E("resource_exhausted","too many listeners");setTimeout(function(){if(eb)eb(e)});return function(){}}
L.cb=cb;L.eb=eb;subs.push(L);refetch(L,1);
return function(){L.x=1;clearTimeout(L.t);var i=subs.indexOf(L);if(i>=0)subs.splice(i,1);if(!subs.length)stop()}}
function doc(p){var id=p.split("/").pop();
return{id:id,path:p,get:function(){return api("/_db/doc?path="+enc(p)).then(function(j){kf(p,j);var v=vw(p);return ds(id,v.x,v.d,v.w)})},
set:function(d,o){return wr([{k:o&&o.merge?"merge":"set",p:p,d:d}])},
update:function(d){return wr([{k:"update",p:p,d:d}])},
delete:function(){return wr([{k:"delete",p:p}])},
onSnapshot:function(cb,eb){return sub({p:p,u:function(){return"/_db/doc?path="+enc(p)},
fill:function(j){kf(p,j);this.ok=1;var v=vw(p);this.cb(ds(id,v.x,v.d,v.w))}},cb,eb)}}}
function query(c,w,o,l){
var q={
where:function(f,op,v){return query(c,w.concat([[f,op,v]]),o,l)},
orderBy:function(f,d){return query(c,w,(d==="desc"?"-":"")+f,l)},
limit:function(n){return query(c,w,o,n)},
doc:function(id){return doc(c+"/"+(id||mk(20)))},
add:function(d){var p=c+"/"+mk(20);return wr([{k:"set",p:p,d:d,n:1}]).then(function(){return doc(p)})}};
function u(){return"/_db/query?c="+enc(c)+(w.length?"&where="+enc(JSON.stringify(w)):"")+(o?"&order="+enc(o):"")+(l?"&limit="+l:"")}
q.get=function(){return api(u()).then(function(j){return qs(j.items)})};
q.onSnapshot=function(cb,eb){return sub({c:c,w:w,o:o,l:l,u:u,fill:function(j){this.b=j.items;j.items.forEach(function(i){kf(i.path,{exists:true,version:i.version,data:i.data})});this.ok=1;this.cb(pq(this))}},cb,eb)};
return q}
function wr(os){return new Promise(function(ok,no){
var o;try{o=os.map(function(x){if(x.k!=="delete"&&!iso(x.d))throw 0;return{k:x.k,p:x.p,d:x.d===undefined?x.d:cp(x.d),n:x.n}})}catch(e){return no(IE("ops"))}
if(!o.length||o.length>20)return no(IE("ops"));
if(Q.length>=32)return no(E("resource_exhausted"));
Q.push({o:o,ok:ok,no:no,key:mk(24)});
fire(o.map(function(x){return x.p}));pump()})}
function rq(os,key){return new Promise(function(f){var id=""+ ++wn,t=setTimeout(function(){delete W[id];f(0)},15000);
W[id]=function(d){clearTimeout(t);f(d)};
try{parent.postMessage({type:"artifact-db-write",id:id,ops:os,key:key},C.g)}catch(e){clearTimeout(t);delete W[id];f(0)}})}
function we(r,b){var s=r.status,y=r.body||{},c=typeof y.code==="string"?y.code:"",e;
if(s===401||(s===404&&c!=="missing"))e=E("revoked");
else if(s===404)e=E("not_found");
else if(s===403)e=IE("level");
else if(s===409){e=E("aborted");if(typeof y.current_version==="number")e.currentVersion=y.current_version}
else if(s===413)e=c==="page_full"||c==="too_many_docs"?E("resource_exhausted"):IE("too_large");
else if(s===422)e=IE(c==="secret_in_data"?"secret":"ops");
else if(s===429)e=E("resource_exhausted");
else e=E("unavailable");
if(typeof y.op==="number"&&b.o[y.op]){e.op=y.op;e.path=b.o[y.op].p}
return e}
async function snd(b){
var os=[],i,o,w,j,r;
for(i=0;i<b.o.length;i++){o=b.o[i];w={op:o.k,path:o.p};
if(o.k!=="delete")w.data=o.d;
if(!o.n){
if(!K[o.p]){j=await api("/_db/doc?path="+enc(o.p));kf(o.p,j)}
if(K[o.p].x)w.if_version=K[o.p].v}
os.push(w)}
r=await rq(os,b.key);if(!r||!r.status)r=await rq(os,b.key);
if(!r||!r.status)throw E("unavailable");
if(r.status!==200||!r.body||!Array.isArray(r.body.results))throw we(r,b);
return r.body.results}
async function pump(){
if(bz||!Q.length)return;bz=1;
var b=Q[0],ps=b.o.map(function(x){return x.p}),rs=null,er=null;
try{rs=await snd(b)}catch(e){er=e.code?e:E("unavailable")}
if(!er){rs.forEach(function(r){var o=b.o.filter(function(x){return x.p===r.path})[0];if(!o)return;
var k=K[r.path];
if(typeof r.version!=="number"&&!r.deleted)delete K[r.path];
else if(r.deleted||o.k==="delete")K[r.path]={x:0,v:0};
else if(!k||!k.x||k.v<r.version)K[r.path]={x:1,v:r.version,d:ap(k||{x:0},o).d}})}
else ps.forEach(function(p){delete K[p]});
Q.shift();bz=0;
if(er){b.no(er);fire(ps);subs.slice().forEach(function(L){if(!L.x&&(ps.indexOf(L.p)>=0||(L.c!==undefined&&ps.some(function(p){return pr(p)===L.c}))))refetch(L)})}
else{b.ok();fire(ps)}
pump()}
addEventListener("message",function(e){var d=e.data,f;
if(e.source===parent&&e.origin===C.g&&d&&d.type==="artifact-db-result"&&typeof d.id==="string"&&typeof d.status==="number"&&W[d.id]){f=W[d.id];delete W[d.id];f(d)}});
var db={doc:doc,collection:function(c){return query(c,[],"",0)},deleteField:function(){return{__delete__:true}},
batch:function(){var os=[],b={commit:function(){return wr(os)}};
["set","update","delete"].forEach(function(n){b[n]=function(r,d,o){os.push({k:n==="set"&&o&&o.merge?"merge":n,p:r.path,d:d});return b}});return b}};
var user=U&&{id:function(){return U.id},isOwner:function(){return !!U.owner},canEdit:function(){return !!U.write},can:function(a){return a==="data.write"&&!!U.write}};
D.addEventListener("visibilitychange",function(){if(D.hidden)stop();else kick()});
window.runtime={use:async function(n){return n==="db"&&tok?db:n==="user"&&user?user:null}}"""


def runtime_shim(cfg: dict) -> str:
    """The runtime script for a live page: `cfg` is `{t?, g, user?: {id, owner}}`, `t` only when
    a view token was minted. Not for an inert page, which gets `INERT_SHIM`'s null runtime."""
    return f"<script>(function(C){{{RUNTIME_JS}}})({_script_json(cfg)});</script>"


# THE CHANGES VIEW'S STYLES (page review step 4). Beside the mark styles
# (`ar-mark-style`, added by the viewer script once marks arrive), but a plain
# <style> of its own, because the insertions and deletions must show on a page
# with no marks and with scripts off. Only the changes view carries it.
DIFF_STYLE = (
    '<style id="ar-diff-style">'
    "ins.ar-diff-ins{background:rgba(46,157,87,.22);text-decoration:none}"
    "del.ar-diff-del{background:rgba(192,57,43,.18);text-decoration:line-through;"
    "user-select:none;-webkit-user-select:none}"
    "span.ar-diff-chip{user-select:none;-webkit-user-select:none;display:inline-block;margin:0 .2em;padding:0 .4em;"
    "border-radius:.6em;background:rgba(127,127,127,.18);color:#666;"
    "font:600 .7em/1.6 system-ui,sans-serif;text-decoration:none;"
    "vertical-align:middle}"
    "</style>"
)


PIN_JS = r"""// ELEMENT COMMENTS (pinned comments): what a part of the page is, where a pin on
// one is now, and the message that reports a pick (`artifact-pin` {anchor, quote, rect}).
// The gallery opens its card on it and nothing is sent until the reader writes. How a part
// is picked is EDGE_JS, below. What leaves the page is capped evidence -- text 200, ids 128,
// 32 characters of words either side -- to the gallery's origin only.
var EP=[],rt=0,obTouch=0;
var TAGR=/^[a-z][a-z0-9-]{0,15}$/,BLK={IMG:1,SVG:1,CANVAS:1,VIDEO:1,PICTURE:1,IFRAME:1,OBJECT:1};
var VIS=["table","figure","svg","img","canvas","picture","video"];
function tn(e){return String(e&&e.nodeName||"").toLowerCase()}
function fixend(s){var c=s.charCodeAt(s.length-1);return c>=0xd800&&c<=0xdbff?s.slice(0,-1):s}
function clip(v){return fixend(String(v).replace(/\s+/g," ").trim().slice(0,200))}
function etext(el,n){var w=document.createTreeWalker(el,4),t,p,s="";
  while((t=w.nextNode())){p=t.parentNode;if(DX(t)||(p&&SK[String(p.nodeName).toUpperCase()]))continue;
    s+=t.nodeValue+" ";if(s.length>n*4)break}
  return clip(s)}
function elabel(el){var k=["alt","aria-label","title"],i,v,n=tn(el);
  for(i=0;i<3;i++){v=el.getAttribute?el.getAttribute(k[i]):null;if(v&&v.trim())return clip(v)}
  if(n==="svg"&&el.querySelector){var ti=el.querySelector("title");v=ti?ti.textContent:"";if(v&&v.trim())return clip(v)}
  if(n==="img"||n==="svg"||n==="canvas"||n==="picture"){
    var fg=el.closest?el.closest("figure"):null,fc=fg&&fg.querySelector?fg.querySelector("figcaption"):null;
    if(fc){v=etext(fc,200);if(v)return v}}
  return ""}
function cellOf(c){var n=tn(c);return n==="td"||n==="th"}
function cells(tr){return tr&&tr.children?Array.prototype.filter.call(tr.children,cellOf):[]}
function span(c){var v=c.getAttribute?parseInt(c.getAttribute("colspan"),10):1;return isFinite(v)&&v>1}
// A table cell's row and column names. Left out when they cannot be told
// (a spanning cell in the way, no header row): less descriptive, never wrong.
function cellNames(an,c){var tr=c.parentNode,row=cells(tr),at=row.indexOf(c),t=tr,v;
  if(at<0||!tr)return;
  if(at>0&&!span(c)){v=etext(row[0],200);if(v)an.row=v}
  while(t&&tn(t)!=="table")t=t.parentNode;
  if(!t||!t.querySelectorAll)return;
  var hr=t.querySelectorAll("tr")[0],hc=cells(hr);
  if(!hr||hr===tr||hc.length!==row.length||hc.some(span)||row.some(span))return;
  v=etext(hc[at],200);if(v)an.column=v}
function fits(el,q){var t=tight(etext(el,200)||elabel(el)),w=tight(q);return !w||t.indexOf(w)>=0}
function findHd(a){var h=null,hs,i,n=0,hit=null,want,t;
  if(typeof a.heading_id==="string"&&IDR.test(a.heading_id)){h=document.getElementById(a.heading_id);
    if(h&&/^H[1-6]$/.test(String(h.nodeName).toUpperCase()))return h}
  if(typeof a.heading!=="string"||!a.heading)return null;
  want=a.heading.replace(/\s+/g," ").trim().toLowerCase();hs=document.querySelectorAll("h1,h2,h3,h4,h5,h6");
  for(i=0;i<hs.length&&i<2000;i++){if(DX(hs[i]))continue;
    t=(hs[i].textContent||"").replace(/\s+/g," ").trim().toLowerCase().slice(0,200);
    if(t===want){n++;hit=hs[i]}}
  return n===1?hit:null}
// The elements with this tag under heading `hd` (to the next heading of its
// rank or higher), or on the whole page when there is none, in order.
function peers(tag,hd){var all=document.querySelectorAll(tag),out=[],i,x,h,end=null,hs;
  if(hd){var lv=+String(hd.nodeName).charAt(1);hs=document.querySelectorAll("h1,h2,h3,h4,h5,h6");
    for(i=0;i<hs.length&&i<2000;i++){h=hs[i];
      if(h!==hd&&!DX(h)&&!hd.contains(h)&&(hd.compareDocumentPosition(h)&4)&&+String(h.nodeName).charAt(1)<=lv){end=h;break}}}
  for(i=0;i<all.length&&i<5000;i++){x=all[i];if(DK(x))continue;
    if(hd&&!(hd.compareDocumentPosition(x)&4))continue;
    if(end&&!(end.compareDocumentPosition(x)&2))continue;
    out.push(x)}
  return out}
function byLabel(m){var q=tight(m.quote),a=m.anchor,l=document.querySelectorAll("[alt],[aria-label],[title]"),
    i,j,x,v,k=["alt","aria-label","title"],hit=null,n=0;
  if(!q)return null;
  for(i=0;i<l.length&&i<2000;i++){x=l[i];if(DK(x)||(typeof a.tag==="string"&&a.tag&&tn(x)!==a.tag))continue;
    for(j=0;j<3;j++){v=x.getAttribute(k[j]);if(v&&tight(v).indexOf(q)>=0){n++;hit=x;break}}}
  return n===1?hit:null}
// Where an element pin is now: by its id (present once), then by tag and
// ordinal under its heading, then by its alt text, then by its quote. A hit
// by position must still hold the quote it was made on; the DOM is not touched.
function placeEl(m,ix){var a=m.anchor,el=null,q=typeof m.quote==="string"?m.quote:"",l,hd=null,ps,hasH;
  if(typeof a.id==="string"&&IDR.test(a.id)){l=document.querySelectorAll('[id="'+a.id+'"]');if(l.length===1)el=l[0]}
  if(!el&&typeof a.tag==="string"&&TAGR.test(a.tag)&&isn(a.ordinal)&&a.ordinal>0){
    hasH=(typeof a.heading==="string"&&a.heading)||(typeof a.heading_id==="string"&&a.heading_id);
    hd=hasH?findHd(a):null;
    if(!hasH||hd){ps=peers(a.tag,hd);el=ps[a.ordinal-1]||null;if(el&&q&&!fits(el,q))el=null}}
  if(!el&&q&&typeof a.label==="string"&&a.label)el=byLabel(m);
  if(!el&&q)el=search(m,ix);
  if(!el&&q)el=byLabel(m);
  return el}
function rectsOf(){var out=[],i,b;
  for(i=0;i<EP.length&&i<200;i++){b=EP[i].e.getBoundingClientRect();
    out.push({id:EP[i].id,top:b.top+scrollY,left:b.left+scrollX,width:b.width,height:b.height})}
  return out}
function isBlock(e){var d;if(BLK[String(e.nodeName).toUpperCase()])return true;
  try{d=getComputedStyle(e).display}catch(x){return false}
  return typeof d==="string"&&d!==""&&d!=="none"&&d!=="contents"&&d.indexOf("inline")!==0}
function isWrap(e){var b=document.body,h=document.documentElement;if(!e||e===b||e===h)return true;
  var H=Math.max(b.scrollHeight||0,h.scrollHeight||0),W=Math.max(b.scrollWidth||0,h.scrollWidth||0),r;
  if(!H||!W)return false;r=e.getBoundingClientRect();return r.height>=H*.9&&r.width>=W*.9}
function area(e){var r=e.getBoundingClientRect();return r.width*r.height}
// The smallest block-level element under the pointer that is not a wrapper
// around the whole page; an ancestor with an id wins when it is not much bigger.
function pickEl(e){var p,i,a;
  while(e&&e.nodeType===1&&!isBlock(e))e=e.parentElement;
  if(!e||e.nodeType!==1||isWrap(e))return null;
  if(!IDR.test(e.id||"")){p=e.parentElement;
    for(i=0;i<3&&p&&!isWrap(p)&&isBlock(p);i++,p=p.parentElement){
      if(IDR.test(p.id||"")){a=area(e);if(a>0&&area(p)<=a*3)e=p;break}}}
  return e}
function crect(e){var b=e.getBoundingClientRect();
  return{top:b.top+scrollY,left:b.left+scrollX,width:b.width,height:b.height,vt:b.top,vl:b.left}}
function words(el,after){var w=document.createTreeWalker(document.body,4),t,p,s="",o;
  while((t=w.nextNode())){p=t.parentNode;if(DX(t)||(p&&SK[String(p.nodeName).toUpperCase()])||el.contains(t))continue;
    o=el.compareDocumentPosition(t);
    if(after){if(o&4){s+=t.nodeValue+" ";if(s.length>200)break}}
    else if(o&2)s=(s+t.nodeValue+" ").slice(-200)}
  return s.replace(/\s+/g," ")}
function pinMsg(c){var q=etext(c,200),lb="",n=tn(c),an={kind:"element"},b,pre,suf,ps;
  if(!q){lb=elabel(c);q=lb}
  if(IDR.test(c.id||""))an.id=c.id;
  if(TAGR.test(n))an.tag=n;
  ctx(an,c);delete an.el_id;
  an.path=pth(c);
  if(lb)an.label=lb;
  if(cellOf(c))cellNames(an,c);
  if(!an.id&&(n==="tr"||EGT[n.toUpperCase()]||(!etext(c,1)&&(n==="img"||n==="svg"||n==="canvas")))){
    ps=peers(n,hdOf(c));b=ps.indexOf(c);if(b>=0)an.ordinal=b+1}
  pre=words(c,0).replace(/\s+$/,"").slice(-32).replace(/^\s+/,"");
  suf=words(c,1).replace(/^\s+/,"").slice(0,32).replace(/\s+$/,"");
  if(pre.charCodeAt(0)>=0xdc00&&pre.charCodeAt(0)<=0xdfff)pre=pre.slice(1);
  suf=fixend(suf);
  if(pre)an.prefix=pre;if(suf)an.suffix=suf;
  // A spot nothing identifies (no id, no heading, no words, no label) cannot be
  // found again, and the service would refuse it: nothing is sent.
  if(!an.id&&!an.heading&&!q)return null;
  return{type:"artifact-pin",anchor:an,quote:q,rect:crect(c)}}
function pin(c){var m=pinMsg(c);if(m)parent.postMessage(m,__ORIGIN__)}
// A chart, table or picture, or something inside or around one. The element itself is
// chosen as a pick always was (the smallest block under
// the pointer, an ancestor with an id preferred), then kept only if it is one.
function visual(e){var i,v,a,n=String(e.nodeName).toUpperCase();
  for(i=0;i<VIS.length;i++){
    if(n===VIS[i].toUpperCase()||(e.closest&&e.closest(VIS[i])))return 1;
    // A box AROUND one counts only when it is little bigger than the thing
    // itself or a short card (a chart's frame, a figure with its caption). A section or the page's
    // column merely contains a table or picture: it is not one, and the button
    // would sit at the top of the column, far from what was pointed at.
    v=e.querySelector?e.querySelector(VIS[i]):null;
    if(v){a=area(v);if(a>0&&(area(e)<=a*3||e.getBoundingClientRect().height<=400))return 1}}
  return 0}
// Offered only where a comment can be kept: something to identify the spot by.
function sayable(c){return !!(IDR.test(c.id||"")||etext(c,1)||elabel(c)||hdOf(c))}
// Links, controls and what the reader types into are the page's own.
function ownClick(t){for(var e=t;e&&e.nodeType===1;e=e.parentNode){var n=String(e.nodeName).toUpperCase();
  if((n==="A"&&e.getAttribute&&e.getAttribute("href")!==null)||n==="BUTTON"||n==="INPUT"||n==="SELECT"||
     n==="TEXTAREA"||n==="SUMMARY"||n==="LABEL"||n==="AREA")return 1;
  if(e.getAttribute&&e.getAttribute("contenteditable")!==null)return 1}
  return 0}
// The first key pressed with words selected: the gallery puts it in its card, unless it was a
// shortcut of the page's own. The page has had its turn once the event is over, whichever way it
// listens; the selection is read before that, because a shortcut may change it.
addEventListener("keydown",function(e){try{
  if(!e||e.ctrlKey||e.metaKey||e.altKey||e.isComposing||typeof e.key!=="string"||e.key.length!==1||e.key===" ")return;
  if(e.target&&e.target.nodeType===1&&ownClick(e.target))return;
  var s=getSelection();if(!s||s.isCollapsed||!String(s).trim())return;
  setTimeout(function(){try{if(!e.defaultPrevented)
    parent.postMessage({type:"artifact-comment-type",key:e.key},__ORIGIN__)}catch(x){}},0)}catch(x){}},true);
// Ctrl+Shift+M (Cmd+Shift+M): comment on the selection, or with none on the part that has
// the keyboard (a chart or link the reader tabbed to). The gallery owns the card, so the
// page forwards the chord, type and nothing else, or the part as a pick.
addEventListener("keydown",function(e){try{
  if(!e||!(e.ctrlKey||e.metaKey)||!e.shiftKey||e.altKey||(e.key!=="M"&&e.key!=="m"&&e.code!=="KeyM"))return;
  e.preventDefault();var s=getSelection(),t=document.activeElement,b=null;
  if(!(s&&String(s).trim())&&t&&t!==document.body&&t!==egH)b=egBlock(t);
  if(b)pin(b);else parent.postMessage({type:"artifact-comment-key"},__ORIGIN__)}catch(x){}},true);
// Escape while a card is open and the keyboard is here: the gallery closes it.
addEventListener("keydown",function(e){try{
  if(e&&e.key==="Escape"&&(egP||egOn))parent.postMessage({type:"artifact-comment-off"},__ORIGIN__)}catch(x){}},true);
addEventListener("resize",function(){try{if(!EP.length)return;clearTimeout(rt);
  rt=setTimeout(function(){try{parent.postMessage({type:"artifact-pin-rects",rects:rectsOf()},__ORIGIN__)}catch(x){}},150)}catch(x){}});
"""

EDGE_JS = r"""// THE LINE AT THE EDGE (25 Dec 2026). Pointing at a paragraph, a table's row, a chart
// or a number shows a faint line at its right edge; pressing it starts a comment on that
// part (the same `artifact-pin` as above, and nothing is sent until the reader writes). A
// part with open comments keeps a line, with a number when there are several; pointing at
// it or pressing it shows them. With a finger, a tap on a part starts the comment.
// The line is amber where an agent wrote last, so the thread waits for the person; dotted
// where every comment is held in a review; dashed where there is only a comment begun and not
// sent (`artifact-comment-drafts`: its place, never its words).
// The lines are in ONE host element appended to the document element, outside the page's own
// content, with a closed shadow root and its own styles: they never change the page's layout
// or text, are never in a quote, a path or a selection, and the page's CSS cannot reach
// them. The host is fixed, letting every pointer event through but on the lines themselves. The
// gallery says whether comments are offered here (`artifact-comment-mode` {offer, touch})
// and what its card is open on (`artifact-comment-card` {write, read}).
var egH=null,egR=null,egF=null,egK=null,egG=[],egB=null,egP=null,egOn=null,egO=0,egT=0,egQ=0,egD=null,egZ=0,egL=0,egS={held:{},yours:{}},egU=[];
var EGT={P:1,LI:1,H1:1,H2:1,H3:1,H4:1,H5:1,H6:1,BLOCKQUOTE:1,PRE:1,DT:1,DD:1,FIGCAPTION:1};
function egBox(e){var r=e.getBoundingClientRect();return r&&(r.width>0||r.height>0)?r:null}
function egHas(e){var c=e.firstChild;
  for(;c;c=c.nextSibling){if(c.nodeType===3){if(/\S/.test(c.nodeValue))return 1}
    else if(c.nodeType===1&&!isBlock(c)&&etext(c,1))return 1}
  return 0}
// A label over its number is one part: short lines, one under the other, in a small box.
function egTile(e){var i,k,p,r,b;
  for(i=0;i<2;i++){p=e.parentElement;if(!p||EGT[p.nodeName]||isWrap(p)||!isBlock(p))break;
    r=p.getBoundingClientRect();if(r.height>200||etext(p,200).length>160)break;
    for(k=0,b=-1e9;k<p.children.length;k++){r=egBox(p.children[k]);if(!r)continue;
      if(r.top<b-2)return e;b=r.top+r.height}
    e=p}
  return e}
// The part of the page a line stands for: a table's row, a chart or picture, or the
// smallest block with words of its own. Questions and forms have their own way to answer.
function egBlock(e){var t,c;
  while(e&&e.nodeType===1&&!isBlock(e))e=e.parentElement;
  if(!e||e.nodeType!==1||(e.closest&&e.closest("[data-artifact-decision],[data-artifact-form]")))return null;
  t=e.closest?e.closest("tr"):null;
  if(t&&!isWrap(t)&&t.getBoundingClientRect().height<=400)return sayable(t)?t:null;
  if(isWrap(e))return null;
  if(visual(e)){c=pickEl(e);return c&&sayable(c)?c:null}
  if(EGT[String(e.nodeName).toUpperCase()])return sayable(e)?e:null;
  if(!egHas(e))return null;
  c=egTile(e);return sayable(c)?c:null}
function egPart(x){var n=x.startContainer||x;if(n.nodeType!==1)n=n.parentElement;return egBlock(n)||n}
function egMake(){if(egH)return egR;
  try{var h=document.createElement("ar-edge-host"),r=h.attachShadow({mode:"closed"}),st=document.createElement("style");
    st.textContent="button,span.k{all:initial;position:absolute;display:block;box-sizing:border-box;width:22px;border-radius:4px}"+
      "button{pointer-events:auto;cursor:pointer}[hidden]{display:none!important}"+
      "button::before,span.k::before{content:'';position:absolute;left:8px;top:1px;bottom:1px;width:3px;border-radius:2px;background:#14907f}"+
      "span.k::before,.on::before{left:7px;width:5px}"+
      ".f{width:34px}.f::before{background:rgba(127,127,127,.65)}.f svg{position:absolute;left:16px;top:2px;width:15px;height:15px;fill:#808080}"+
      ".f:hover::before{background:#14907f}.f:hover svg{fill:#14907f}"+
      ".yours::before{background:#b86e12}.yours b{background:#96590c}"+
      ".held::before{background:radial-gradient(circle,#808080 1.4px,transparent 1.7px) 0 0/100% 6px}"+
      ".draft::before{background:repeating-linear-gradient(#808080 0 4px,transparent 4px 8px)}"+
      "button b{all:initial;position:absolute;left:14px;top:0;min-width:16px;padding:0 4px;box-sizing:border-box;border-radius:8px;"+
      "background:#0f6f63;color:#fff;font:600 11px/16px system-ui,sans-serif;text-align:center;cursor:pointer}"+
      ".tight b{left:auto;right:4px;top:-17px}button:focus-visible{outline:2px solid #14907f;outline-offset:1px}";
    r.appendChild(st);
    egF=document.createElement("button");egF.type="button";egF.className="f";egF.hidden=true;egF.setAttribute("tabindex","-1");
    egF.setAttribute("aria-label","Comment on this part");egF.setAttribute("title","Comment");
    if(document.createElementNS){var N="http://www.w3.org/2000/svg",g=document.createElementNS(N,"svg"),p=document.createElementNS(N,"path");
      g.setAttribute("viewBox","0 0 16 16");g.setAttribute("aria-hidden","true");
      p.setAttribute("d","M3 2.5h10a1.5 1.5 0 0 1 1.5 1.5v6A1.5 1.5 0 0 1 13 11.5H7.9l-3 2.6a.5.5 0 0 1-.83-.38V11.5H3A1.5 1.5 0 0 1 1.5 10V4A1.5 1.5 0 0 1 3 2.5Zm0 1.2a.3.3 0 0 0-.3.3v6c0 .17.13.3.3.3h1.87c.33 0 .6.27.6.6v1.3l2.1-1.77a.6.6 0 0 1 .39-.14H13a.3.3 0 0 0 .3-.3V4a.3.3 0 0 0-.3-.3H3Z");
      g.appendChild(p);egF.appendChild(g)}
    egF.addEventListener("click",function(){try{var b=egB;egHov(null);if(b)pin(b)}catch(x){}});
    egK=document.createElement("span");egK.className="k";egK.hidden=true;
    r.appendChild(egF);r.appendChild(egK);
    h.style.cssText="all:initial!important;display:block!important;position:fixed!important;top:0!important;left:0!important;"+
      "width:0!important;height:0!important;z-index:2147483646!important;pointer-events:none!important";
    document.documentElement.appendChild(h);egH=h;egR=r;return r}catch(x){egH=null;return null}}
// Parts side by side (numbers in a row): there is no margin between them, so the line
// goes inside its own part.
function egBeside(e,r){var k=[e.previousElementSibling,e.nextElementSibling],i,q;
  if(e.nodeName==="TR")return 0;
  for(i=0;i<2;i++){q=k[i]?egBox(k[i]):null;if(q&&q.top<r.top+r.height-2&&q.top+q.height>r.top+2&&(q.left>=r.left+r.width-2||q.left+q.width<=r.left+2))return 1}
  return 0}
function egAt(n,part,t,b){var d=document.documentElement,W=d.clientWidth||window.innerWidth||0,
    e=String(part.nodeName).toUpperCase()==="TR"&&part.closest?part.closest("table")||part:part,r=egBox(e);
  if(!r||!(b>t)){n.hidden=true;return}
  var w=n===egF?34:22,x=egBeside(part,r)?r.left+r.width-w-2:r.left+r.width-2,m=W-(n===egF?32:20);
  n.hidden=false;n.style.left=Math.round(Math.max(0,Math.min(x,m)))+"px";n.egX=Math.min(x,m)+w;n.egT=x>m-20;
  n.style.top=Math.round(t)+"px";n.style.height=Math.round(Math.max(20,b-t))+"px"}
function egDraw(){egQ=0;try{
  var i,j,g,r,t,b;
  for(i=0;i<egG.length;i++){g=egG[i];t=1e9;b=-1e9;
    for(j=0;j<g.at.length;j++){r=egBox(g.at[j]);if(r){t=Math.min(t,r.top);b=Math.max(b,r.top+r.height)}}
    egAt(g.n,g.part,t,b);
    g.n.className=(g.draft?"draft":g.held?"held":g.yours?"yours":"")+(egOn&&g.ids.indexOf(egOn)>=0?" on":"")+(g.n.egT?" tight":"")}
  if(egF&&!egB)egF.hidden=true;else if(egB&&(r=egBox(egB)))egAt(egF,egB,r.top,r.top+r.height);
  if(egK&&!egP)egK.hidden=true;else if(egP&&egMake()&&(r=egBox(egP)))egAt(egK,egPart(egP),r.top,r.top+r.height)}catch(x){}}
function egSoon(){if(egQ||!egH)return;egQ=1;
  if(typeof requestAnimationFrame==="function")requestAnimationFrame(egDraw);else egDraw()}
function egSay(type,id,n){var m=mkAt(id),q;
  if(!m&&typeof id==="number"&&egU[id])m=egU[id].startContainer?{r:egU[id]}:{e:egU[id]};
  q=m&&(m.r?(m.r.getClientRects()[0]||m.r.getBoundingClientRect()):m.e.getBoundingClientRect());
  if(q)parent.postMessage({type:type,id:id,edge:n.egX,rect:{top:q.top,left:q.left,width:q.width,height:q.height}},__ORIGIN__)}
// The open comments and the unfinished ones, one line for each part of the page that has any.
// An unfinished one is known by its number in the gallery's list.
function egMarks(s){try{if(s)egS=s;var held=egS.held;
  egG.forEach(function(g){if(g.n.parentNode)g.n.parentNode.removeChild(g.n)});egG=[];
  var l=MR.map(function(x){return{id:x.id,at:x.r}}).concat(EP.map(function(x){return{id:x.id,at:x.e}}));
  egU.forEach(function(r,i){if(r)l.push({id:i,at:r,d:1})});
  if(!l.length||!egMake()){egDraw();return}
  l.forEach(function(x){var p=egPart(x.at),i,g=null;if(!p)return;
    for(i=0;i<egG.length;i++)if(egG[i].part===p)g=egG[i];
    if(!g){g={part:p,ids:[],at:[],held:1,draft:1,yours:0,k:-1,n:document.createElement("button")};egG.push(g)}
    g.ids.push(x.id);g.at.push(x.at);if(!x.d){g.draft=0;if(!held[x.id])g.held=0;if(egS.yours[x.id])g.yours=1}});
  egG.forEach(function(g){var n=g.n,c=g.ids.length;n.type="button";
    n.setAttribute("aria-label",g.draft?"Unfinished comment here":(c>1?c+" comments here":"Comment here")+(g.yours?", the agent wrote last":""));
    if(c>1){var b=document.createElement("b");b.textContent=String(c);n.appendChild(b)}
    n.addEventListener("click",function(){try{g.k=(g.k+1)%c;var x=g.ids[g.k];egSay(typeof x==="number"?"artifact-draft-open":"artifact-mark-open",x,n)}catch(x){}});
    n.addEventListener("pointerenter",function(e){try{if(e.pointerType!=="touch"&&!g.draft&&g.ids.indexOf(egOn)<0){g.k=-1;egSay("artifact-mark-hover",g.ids[0],n)}}catch(x){}});
    n.addEventListener("pointerleave",function(e){try{if(e.pointerType!=="touch")parent.postMessage({type:"artifact-mark-leave"},__ORIGIN__)}catch(x){}});
    egR.appendChild(n)});
  egDraw()}catch(x){}}
function egHov(b){clearTimeout(egL);egL=0;if(b&&egG.some(function(g){return g.part===b}))b=null;
  if(b===egB||(b&&!egMake()))return;egB=b;egDraw()}
function egLook(){try{
  if(!egO||egT||obTouch||egP||String(getSelection()||"").trim()){egHov(null);return}
  var e=document.elementFromPoint(px,py),b,r;if(e&&egH&&e===egH){clearTimeout(egL);egL=0;return}
  b=e?egBlock(e):null;
  // Level with the part and beside it: on the way to its line.
  if(!b&&egB){r=egBox(egB);if(r&&py>=r.top-4&&py<=r.top+r.height+4)return}
  egHov(b)}catch(x){}}
addEventListener("pointerout",function(e){try{if(e&&!e.relatedTarget&&egB&&!egL)egL=setTimeout(function(){egHov(null)},300)}catch(x){}});
addEventListener("message",function(m){try{
  if(m.origin!==__ORIGIN__)return;var d=m.data,w;if(!d||typeof d!=="object")return;
  if(d.type==="artifact-comment-mode"){egO=d.offer===true?1:0;egT=d.touch===true?1:0;if(!egO||egT)egHov(null);return}
  if(d.type==="artifact-comment-drafts"){if(!Array.isArray(d.drafts))return;
    egU=d.drafts.slice(0,20).map(function(w){try{
      return w&&typeof w.quote==="string"&&w.anchor&&typeof w.anchor==="object"?
        (w.anchor.kind==="element"?placeEl(w,{v:null}):place(w,{v:null})):null}catch(x){return null}});
    egMarks();return}
  if(d.type!=="artifact-comment-card")return;
  w=d.write;egP=null;egOn=typeof d.read==="string"?d.read:null;
  if(w&&typeof w==="object"&&typeof w.quote==="string"&&w.anchor&&typeof w.anchor==="object")
    egP=w.anchor.kind==="element"?placeEl(w,{v:null}):place(w,{v:null});
  if(egP)egB=null;egDraw()}catch(x){}});
// WITH A FINGER a tap on a part starts a comment on it. Counted here from the press and its
// release, because an iPhone makes no click on plain words. Links, controls, anything the
// page itself makes pressable, a swipe, a long press and a selection stay the page's own. A
// tap while a card is open closes it, and opens another only when it was on another part.
function egOwn(t){for(var e=t,i=0;e&&e.nodeType===1&&i<20;e=e.parentElement,i++){
    if(e.getAttribute&&(e.getAttribute("role")==="button"||e.getAttribute("onclick")!==null))return 1}
  try{return getComputedStyle(t).cursor==="pointer"?1:0}catch(x){return 0}}
addEventListener("pointerdown",function(e){egD=null;
  if(e&&e.pointerType==="touch"&&e.isPrimary!==false&&e.target&&e.target.nodeType===1&&e.target!==egH)
    egD={t:e.target,x:e.clientX,y:e.clientY,at:Date.now(),s:!!String(getSelection()||"").trim()}},true);
addEventListener("pointercancel",function(){egD=null},true);
addEventListener("pointerup",function(e){try{var d=egD,b,was;egD=null;
  if(!d||Math.abs(e.clientX-d.x)>9||Math.abs(e.clientY-d.y)>9||Date.now()-d.at>450)return;
  // The box may still have the keyboard, and the gallery lets nothing touch a card being
  // written in: this page takes the focus, as a click would, and reports a moment later.
  var on=!!hit();egZ=Date.now();was=egP;try{window.focus()}catch(x){}
  setTimeout(function(){try{egPost(on);if(b&&b!==was)pin(b)}catch(x){}},60);
  if(!egO||!egT||d.s||String(getSelection()||"").trim()||hit()||ownClick(d.t)||egOwn(d.t)||(was&&was.startContainer))return;
  b=egBlock(d.t)}catch(x){}},true);
// A press in the page closes a card the gallery has open; `mark` says it was on marked words,
// whose own card then stays. A press on a line says what it is itself.
function egPost(on){parent.postMessage({type:"artifact-comment-press",mark:on},__ORIGIN__)}
function egPress(e){if(egH&&e&&e.target===egH)return;at(e);egPost(!!hit())}
addEventListener("click",function(e){try{if(Date.now()-egZ>700)egPress(e)}catch(x){}},true);
addEventListener("scroll",egSoon,true);addEventListener("resize",egSoon);
if("ResizeObserver"in window)new ResizeObserver(egSoon).observe(document.documentElement);
"""


FORM_JS = r"""// FORM CONTROLS (forms slice 2). The page's own controls inside an element marked
// `data-artifact-form="<name>"` are reported to the gallery as ONE full snapshot
// (`artifact-form` {form, values}, `load: true` on the first) on load and after every input or change; the gallery
// draws the Submit bar and the summary sheet, the page never submits anything. radio =
// the checked value or null, a checkbox group = the list of checked values, a lone
// checkbox = true or false, every other control = its string. The gallery may write a
// draft back with `artifact-form-fill` {form, values}: property writes only, so no input
// event fires, at most 200 fields and 10000 characters a value. Both legs check the
// gallery's origin, and the report goes to that origin only, never a wildcard.
// Once he has sent a form the gallery may swap it for a read-only summary
// (`artifact-form-summary` {form, summary:{title,when,rows:[{label,text}]}|null, focus}):
// the form element is hidden (its controls stay, so the snapshot keeps reporting) and a
// plain-text summary with a "Change answers" button is drawn after it, every string through
// textContent. The button posts `artifact-form-edit` {form}; summary null brings the form
// back and, with focus true, puts the focus on its first control.
var FMX=200,FMV=10000;
function fcut(s){return fixend(String(s).slice(0,FMV))}
function fnm(f){return String(f.getAttribute("data-artifact-form")||"").slice(0,100)}
function ffrm(n){while(n&&n.nodeType===1){
  if(n.getAttribute&&n.getAttribute("data-artifact-form")!==null)return n;n=n.parentNode}return null}
function fctl(f){return Array.prototype.slice.call(f.querySelectorAll("input,select,textarea"))}
function ftype(e){return String(e.type||"").toLowerCase()}
function fsnap(f){var v=Object.create(null),cnt=Object.create(null),c=fctl(f),i,e,n,t,k=0;
  for(i=0;i<c.length;i++){e=c[i];n=e.name;
    if(n&&n!=="__proto__"&&ftype(e)==="checkbox")cnt[n]=(cnt[n]||0)+1}
  for(i=0;i<c.length;i++){e=c[i];n=e.name;if(!n||n==="__proto__")continue;t=ftype(e);
    if(!(n in v)&&k>=FMX)continue;
    if(t==="radio"){if(!(n in v)){v[n]=null;k++}if(e.checked)v[n]=fcut(e.value)}
    else if(t==="checkbox"){
      if(cnt[n]>1){if(!(n in v)){v[n]=[];k++}if(e.checked)v[n].push(fcut(e.value))}
      else{v[n]=!!e.checked;k++}}
    else{if(!(n in v))k++;v[n]=fcut(e.value)}}
  var o={};for(n in v)o[n]=v[n];return o}
function fpost(f,first){var n=fnm(f);if(!n)return;
  var m={type:"artifact-form",form:n,values:fsnap(f)};if(first)m.load=true;
  parent.postMessage(m,__ORIGIN__)}
function fedit(e){try{var f=ffrm(e&&e.target);if(f)fpost(f)}catch(x){}}
addEventListener("input",fedit,true);addEventListener("change",fedit,true);
addEventListener("load",function(){try{
  var a=document.querySelectorAll("[data-artifact-form]"),i;
  for(i=0;i<a.length&&i<20;i++)fpost(a[i],true)}catch(x){}});
function fel(t,c,s){var e=document.createElement(t);if(c)e.className=c;if(s!==undefined)e.textContent=s;return e}
function fsm(n){var a=document.querySelectorAll("[data-artifact-form-summary]"),i;
  for(i=0;i<a.length;i++)if(a[i].getAttribute("data-artifact-form-summary")===n)return a[i];return null}
function fshow(d){
  var a=document.querySelectorAll("[data-artifact-form]"),f=null,i,s=d.summary,old,sec,dl,b,was,c;
  for(i=0;i<a.length;i++)if(fnm(a[i])===d.form){f=a[i];break}
  if(!f)return;
  old=fsm(d.form);if(old&&old.parentNode)old.parentNode.removeChild(old);
  if(s===null){was=f.getAttribute("data-artifact-was");
    if(was!==null){f.style.display=was;f.removeAttribute("data-artifact-was")}
    if(d.focus===true){c=fctl(f);for(i=0;i<c.length;i++)if(ftype(c[i])!=="hidden"&&!c[i].disabled){c[i].focus();break}}
    return}
  if(!s||typeof s!=="object"||typeof s.title!=="string"||typeof s.when!=="string"||!Array.isArray(s.rows))return;
  if(f.getAttribute("data-artifact-was")===null)f.setAttribute("data-artifact-was",f.style.display||"");
  f.style.display="none";
  sec=fel("section");sec.setAttribute("data-artifact-form-summary",d.form);
  sec.setAttribute("role","group");sec.setAttribute("aria-label","Answers sent: "+fcut(s.title).slice(0,200));
  sec.style.cssText="border:1px solid rgba(127,127,127,.45);border-radius:.5rem;padding:.8rem 1rem;margin:1rem 0;font:inherit;color:inherit";
  sec.appendChild(fel("p","",fcut(s.title)+" \u2014 sent"+(s.when?" "+fcut(s.when):"")));
  dl=fel("dl");
  s.rows.slice(0,FMX).forEach(function(r){
    if(!r||typeof r.label!=="string"||typeof r.text!=="string")return;
    dl.appendChild(fel("dt","",fcut(r.label)));
    var dd=fel("dd","",fcut(r.text));dd.style.cssText="margin:.1rem 0 .6rem;white-space:pre-wrap;overflow-wrap:anywhere";dl.appendChild(dd)});
  sec.appendChild(dl);
  b=fel("button","","Change answers");b.type="button";
  b.style.cssText="font:inherit;padding:.35rem .9rem;border-radius:.4rem;border:1px solid rgba(127,127,127,.6);background:transparent;color:inherit;cursor:pointer";
  b.addEventListener("click",function(){try{parent.postMessage({type:"artifact-form-edit",form:d.form},__ORIGIN__)}catch(x){}});
  sec.appendChild(b);
  if(f.parentNode)f.parentNode.insertBefore(sec,f.nextSibling);
  if(d.focus===true)b.focus()}
addEventListener("message",function(m){try{
  if(m.origin!==__ORIGIN__)return;var d=m.data;
  if(d&&typeof d==="object"&&d.type==="artifact-form-summary"&&typeof d.form==="string"){fshow(d);return}
  if(!d||typeof d!=="object"||d.type!=="artifact-form-fill"||typeof d.form!=="string")return;
  if(!d.values||typeof d.values!=="object")return;
  var a=document.querySelectorAll("[data-artifact-form]"),f=null,i;
  for(i=0;i<a.length;i++)if(fnm(a[i])===d.form){f=a[i];break}
  if(!f)return;
  var ks=Object.keys(d.values).slice(0,FMX),want=Object.create(null),c=fctl(f),e,n,v,t;
  for(i=0;i<ks.length;i++)want[ks[i]]=1;
  for(i=0;i<c.length;i++){e=c[i];n=e.name;if(!n||!want[n])continue;v=d.values[n];t=ftype(e);
    if(t==="radio")e.checked=typeof v==="string"&&fcut(v)===e.value;
    else if(t==="checkbox")e.checked=Array.isArray(v)?v.slice(0,FMX).indexOf(e.value)>=0:v===true;
    else if(typeof v==="string"||typeof v==="number")e.value=fcut(v)}
  fpost(f)}catch(x){}});
"""


def _viewer_report(missing: Sequence[str] = ()) -> str:
    """The other half of what gets injected on a LIVE page -- unrelated to the
    `window.claude` contract above, so it is a separate `<script>`, concatenated onto
    `SHIM` only in `_serve` below, never folded into the `SHIM` constant itself: `SHIM`
    is asserted byte-for-byte in `inject()`'s own unit tests, and this half needs a
    value (`gallery_origin()`) that has to be read at CALL time, exactly like
    `headers_for` reads it -- a module-level constant computed once at import would go
    stale the moment a test (or a future config reload) changes
    REAM_GALLERY_ORIGIN afterwards.

    Reports two things in one message, on the same three triggers -- `load`, `resize`,
    and a `ResizeObserver` on `documentElement` (never a poll, per the design doc):

    - `height`: this document's own CONTENT height, so the gallery can size the iframe
      to it instead of leaving a second scrollbar inside the frame.

      Measured from `body`, never from `document.documentElement.scrollHeight`, and
      that is load-bearing: documentElement's scrollHeight is floored by the viewport
      (measured -- a 300px page in a 900px frame reports 900). The gallery sizes the
      iframe to whatever arrives, which makes the iframe the viewport, which makes the
      floor the iframe's current height. So the report becomes a ONE-WAY RATCHET: the
      frame can grow and can never shrink again. Every decision slot that releases its
      reserved room, and every section that collapses, leaves permanent dead space
      below the page -- which is exactly what Jeremy reported on 20 Sep 2026 ("a lot of
      empty scroll space at the bottom of the page"). body's scrollHeight has no such
      floor; the max() and the bottom margin cover a page whose body is positioned or
      has margins of its own, and erring a pixel LARGE is right, because a pixel short
      brings back the second scrollbar this is here to remove. A page wider than its
      frame adds its horizontal scrollbar's thickness for the same reason (10 Oct 2026:
      a 1060px image in a 1085px frame left an inner scrollbar the frame's full height).
    - `frame`: `"viewport"` when the page declares `<meta name="ream-frame"
      content="viewport">` (`pageframe`), else `"content"`. Read from the DOM on every
      report, so a page that adds or removes the tag while it runs is followed. The
      gallery then keeps the frame at the window's height and ignores `height`; the
      page can affect nothing but its own frame, which it sizes already.
    - `slots`: the page-coordinate rectangle (id, top, left, width) of every element the
      agent marked with `data-artifact-decision="<id>"` -- never the element's own
      contents. What a reported id is even allowed to mean is entirely the gallery's
      call: this shim has no idea which ids are real decisions and does not need to.

    Posts only to `parent`, and only to the gallery's own origin -- never `"*"`, or a
    page that also happens to load inside some OTHER frame could read it. Wrapped in one
    top-level try/catch: a browser old enough to lack `ResizeObserver` (or anything else
    here) must never throw into the page's own console, and must never stop
    `window.claude` (in `SHIM`, already run by the time this executes) from having been
    assigned.
    """
    origin = json.dumps(gallery_origin())
    frame_meta = json.dumps(f'meta[name="{pageframe.META_NAME}" i]')
    return (
        "<script>try{(function(){"
        + _missing_notes(missing)
        # PLACES (25 Dec 2026): a question whose home is the chat hub names where it stands by
        # an element's id or a heading's exact words, so the page holds no slot for it. The
        # gallery says which places in its hello; the card goes right under that element (under
        # the whole table for a part of one), and its room is that element's bottom margin.
        # Only `margin-bottom` is touched, and it goes back when the question leaves. The
        # words are compared, never used as a selector.
        + "var pl=[],sz={},rm=[];"
        'function w1(s){return String(s).replace(/\\s+/g," ").trim()}'
        "function pa(p){var e=document.getElementById(p),h,i,t=w1(p),r;"
        'if(!e&&t){h=document.querySelectorAll("h1,h2,h3,h4,h5,h6");'
        "for(i=0;i<h.length&&!e;i++)if(w1(h[i].textContent)===t)e=h[i]}"
        "if(!e)return null;if(e.ownerSVGElement)e=e.ownerSVGElement;"
        'e=(e.closest&&e.closest("table"))||e;'
        "while(e&&e!==document.body&&e!==document.documentElement&&"
        "/^(inline|contents|ruby)/.test(getComputedStyle(e).display)&&"
        'getComputedStyle(e).display!=="inline-block")e=e.parentElement;'
        "if(!e||e===document.body||e===document.documentElement)return null;"
        "r=e.getBoundingClientRect();return r.width>0?e:null}"
        # One pass: which element each place is, how far under it each card goes, and the room.
        "function pp(){var out=[],seen=[],i,j,e,k,r,h;"
        "for(i=0;i<pl.length;i++){e=pa(pl[i].place);if(!e)continue;"
        "for(j=0,k=null;j<seen.length;j++)if(seen[j].e===e)k=seen[j];"
        "if(!k){k={e:e,h:0};seen.push(k)}h=sz[pl[i].id]||0;"
        "out.push({id:pl[i].id,e:e,at:k.h+12,h:h});if(h)k.h+=h+12}"
        "rm=rm.filter(function(x){for(j=0;j<seen.length;j++)if(seen[j].e===x.e&&seen[j].h)return 1;"
        "x.e.style.marginBottom=x.was;return 0});"
        "seen.forEach(function(s){if(!s.h)return;var x=null,m;"
        "rm.forEach(function(y){if(y.e===s.e)x=y});"
        "if(!x){x={e:s.e,was:s.e.style.marginBottom,m:parseFloat(getComputedStyle(s.e).marginBottom)||0};rm.push(x)}"
        'm=Math.max(x.m,12)+s.h+"px";if(s.e.style.marginBottom!==m)s.e.style.marginBottom=m});'
        "return out.map(function(o){r=o.e.getBoundingClientRect();o.top=r.bottom+scrollY+o.at;"
        "o.left=r.left+scrollX;o.width=r.width;return o})}"
        "function ps(){try{return pl.length?pp():[]}catch(e){return []}}"
        "function b(e){var r=e.getBoundingClientRect();"
        'return{id:e.getAttribute("data-artifact-decision"),'
        "top:r.top+scrollY,left:r.left+scrollX,width:r.width}}"
        "function h(){var b=document.body,m=0,x=0,d=document.documentElement;"
        "if(!b)return d.scrollHeight;try{"
        "m=parseFloat(getComputedStyle(b).marginBottom)||0}catch(e){}"
        # A page wider than its frame has a horizontal scrollbar, which takes its
        # thickness off the frame's viewport; without adding it back the frame is
        # that much short and grows a SECOND vertical scrollbar (10 Oct 2026).
        "try{if(d.scrollWidth>d.clientWidth)"
        "x=Math.max(0,(window.innerHeight||0)-d.clientHeight)}catch(e){}"
        "return Math.ceil(Math.max(b.scrollHeight,b.offsetHeight,"
        "b.getBoundingClientRect().bottom+scrollY)+m+x)}"
        # `frame`: the page's own declaration (pageframe), checked on every report.
        f"function fm(){{try{{var m=document.querySelector({frame_meta});"
        'if(m&&String(m.getAttribute("content")||"").trim().toLowerCase()==='
        f"{json.dumps(pageframe.VIEWPORT)})return {json.dumps(pageframe.VIEWPORT)}}}catch(e){{}}"
        f"return {json.dumps(pageframe.CONTENT)}}}"
        # The places first: making room for them moves everything under them.
        "function sl(){var p=ps().map(function(o){"
        "return{id:o.id,top:o.top,left:o.left,width:o.width}});"
        'return Array.from(document.querySelectorAll("[data-artifact-decision]"),b).concat(p)}'
        'function send(){var s=sl();parent.postMessage({type:"artifact-state",'
        "height:h(),frame:fm(),"
        # `wide`: the page is wider than its frame. The gallery then leaves the frame
        # able to scroll, because turning scrolling off would cut the right of the
        # page off with no way to reach it (runcove-5t3oj.62).
        "wide:(function(){try{var d=document.documentElement;"
        "return d.scrollWidth>d.clientWidth}catch(e){return false}})(),"
        "slots:s},"
        f"{origin})}}"
        'addEventListener("load",send);addEventListener("resize",send);'
        'if("ResizeObserver"in window){'
        "new ResizeObserver(send).observe(document.documentElement)}"
        # The return leg. The gallery lifts the control out of the frame and places it
        # over the slot, so the page must be told how tall it turned out and reserve
        # that room -- otherwise the control sits on top of whatever came next and the
        # page reads as broken. Only `min-height` on the slot the page itself marked
        # is ever touched: no other property, no other element, and nothing at all is
        # read out of the message beyond an id and a number.
        'addEventListener("message",function(e){'
        f"if(e.origin!=={origin})return;"
        "var d=e.data;"
        # The hello (the gallery's half of the handshake): its script loads after the
        # frame and may not have been listening when the reports above were sent, so
        # it asks for one now. Answered only for the gallery origin (checked above)
        # AND the window that embeds this page; the reply is the one `send` already
        # makes, to the same origin. The one thing read out of the hello is `places`.
        'if(d&&d.type==="artifact-hello"){if(e.source===parent){'
        "if(Array.isArray(d.places))pl=d.places.slice(0,64).filter(function(p){"
        'return p&&typeof p.id==="string"&&typeof p.place==="string"&&p.place.length<=200});'
        "send()}return}"
        'if(!d||d.type!=="artifact-slot-sizes"||!Array.isArray(d.sizes))return;'
        # The message carries the COMPLETE set of slots the gallery filled, so a
        # mark the gallery said nothing about is one nothing fills any more -- a
        # withdrawn question, which stops being placeable. Its reserved room is
        # released here rather than left as a gap the page cannot explain. Every
        # marked element is reset first and then the reported ones are set, so a
        # slot that keeps its size is never momentarily collapsed.
        "var want={},big={};d.sizes.slice(0,64).forEach(function(s){"
        # `!s` first: a `sizes` array carrying a null throws on the property read,
        # and the top-level try/catch wraps this listener's REGISTRATION, not its
        # later invocations -- so an exception here would surface in the agent's own
        # page console. Found by executing the shim, not by reading it.
        'if(!s||typeof s.id!=="string"||typeof s.height!=="number")return;'
        "if(!(s.height>=0&&s.height<=20000))return;"
        "var el=document.querySelector("
        "'[data-artifact-decision=\"'+(window.CSS&&CSS.escape?CSS.escape(s.id):s.id)+'\"]');"
        "if(el)want[s.id]=s.height;"
        "else if(pl.some(function(p){return p.id===s.id}))big[s.id]=s.height});"
        # A card that has got its height, or lost it, moves what stands under it.
        "if(pl.length&&JSON.stringify(big)!==JSON.stringify(sz)){sz=big;setTimeout(send,0)}"
        "Array.prototype.forEach.call("
        'document.querySelectorAll("[data-artifact-decision]"),function(el){'
        'var id=el.getAttribute("data-artifact-decision");'
        'el.style.minHeight=(want[id]||0)+"px"});'
        # `above`: marked places whose question stands above the page instead (a phone
        # has no room beside the text). An EMPTY one says so, or a heading like "A question
        # for you" has nothing under it. Said by a stylesheet of the shim's own, never by
        # writing into the page: a comment's anchor counts the page's text.
        "var up=(Array.isArray(d.above)?d.above:[]).slice(0,64).filter(function(i){"
        'return typeof i==="string"&&/^[A-Za-z0-9_-]{1,64}$/.test(i)}).map(function(i){'
        "return '[data-artifact-decision=\"'+i+'\"]'}).filter(function(q){"
        "var el=document.querySelector(q);return el&&!el.textContent.trim()});"
        'var sa=document.getElementById("ar-above-style");'
        'if(!sa&&up.length){sa=document.createElement("style");sa.id="ar-above-style";'
        "(document.head||document.documentElement).appendChild(sa)}"
        'if(sa)sa.textContent=up.length?up.join("::before,")+'
        '"::before{content:\\"This question stands above the page.\\";display:block;'
        'opacity:.75;font-size:.875em}":""});'
        # A LOST PRESS (25 Dec 2026). A control lies over its slot, so no press can reach
        # the slot itself, unless the browser lost the control for the one below it, as an
        # iPhone once did. Then say so, and the gallery puts the controls above the page.
        # Touch only, a tap and not a swipe, and only inside the room a control fills.
        'var pd=null;addEventListener("pointerdown",function(e){pd=null;'
        "var t=e&&e.target,s=t&&t.closest?"
        't.closest("[data-artifact-decision]"):null;'
        'if(!e||e.pointerType==="mouse"||e.isPrimary===false)return;'
        # A place has no element of its own to be pressed: its room is where its card lies.
        "if(!s){ps().forEach(function(o){var y=e.clientY+scrollY-o.top,x=e.clientX+scrollX-o.left;"
        "if(o.h&&y>=0&&y<=o.h&&x>=0&&x<=o.width)pd={i:o.id,x:e.clientX,y:e.clientY}});return}"
        "var y=e.clientY-s.getBoundingClientRect().top;"
        "if(y>=0&&y<=(parseFloat(s.style.minHeight)||0))"
        'pd={i:s.getAttribute("data-artifact-decision"),x:e.clientX,y:e.clientY}},true);'
        'addEventListener("pointerup",function(e){var p=pd;pd=null;'
        "if(p&&Math.abs(e.clientX-p.x)<10&&Math.abs(e.clientY-p.y)<10)"
        'parent.postMessage({type:"artifact-slot-press",'
        "id:p.i},"
        f"{origin})}},true);"
        # MARKS ON THE PAGE (page review step 1, homelab-ij8.108). The gallery
        # posts the open marks -- id, kind, quote and anchor, NEVER the note
        # (comments.marks_for_page) -- and each is painted where its text is
        # through the CSS Custom Highlight API. THE AGENT'S DOM IS NOT CHANGED:
        # nothing is wrapped, moved, split or inserted around its content. The
        # single addition is one <style id="ar-mark-style"> holding the
        # ::highlight() rules -- a stylesheet, not content -- added once. No
        # Highlight API means paint nothing and report nothing.
        #
        # Placement never guesses. The stored anchor is tried first (element
        # path + offsets into that element's text, the same offsets the
        # selection leg computes, script text included, so both walks agree),
        # and accepted only if the text there still matches the quote. Failing
        # that, the quote is searched for in the page's VISIBLE text -- a
        # separate walk that skips <script>/<style>/<noscript>/<template>, so a
        # copy of the words inside a script neither makes a real quote
        # ambiguous nor gets painted -- with whitespace and case ignored,
        # because a selection's own toString() is rendered text and need not
        # match textContent byte for byte. More than one best match, even after
        # the prefix/suffix context, is unplaced. So is anything past 50 hits.
        "var mq=null,SK={SCRIPT:1,STYLE:1,NOSCRIPT:1,TEMPLATE:1};"
        # THE CHANGES VIEW (page review step 4) adds old words in
        # <del class="ar-diff-del"> and "removed" chips that are not on the
        # live page. Every walk below -- placing, searching, and the selection
        # leg's quote, offsets and path -- skips their text, and treats the
        # inserted words (<ins class="ar-diff-ins">) as the ordinary text they
        # are, so a mark made in either view is the same mark in both.
        "function DK(e){if(!e||e.nodeType!==1)return 0;var c=e.className;"
        'if(typeof c!=="string")return 0;var nm=String(e.nodeName).toUpperCase();'
        'return nm==="DEL"&&c==="ar-diff-del"?2:nm==="SPAN"&&c==="ar-diff-chip"?2:'
        'nm==="INS"&&c==="ar-diff-ins"?1:0}'
        "function DX(t){for(var e=t&&t.parentNode;e&&e.nodeType===1;e=e.parentNode)"
        "if(DK(e)===2)return 1;return 0}"
        'var LT="";'
        "function lo(c){var x=c.toLowerCase();return x.length===1?x:c}"
        'function tight(v){var r="",i,c;for(i=0;i<v.length;i++){c=v.charAt(i);'
        "if(!/\\s/.test(c))r+=lo(c)}return r}"
        'function isn(v){return typeof v==="number"&&v>=0&&v<=1e8&&v%1===0}'
        # `o+l>a` (strict) for the start: an offset exactly at the end of one
        # text node starts at 0 in the NEXT one, not at the tail of this one.
        # `LT` is the text the range covers, deleted text left out.
        "function rangeAt(el,a,z){var w=document.createTreeWalker(el,4),t,o=0,"
        'r=document.createRange(),s=0;LT="";while((t=w.nextNode())){if(DX(t))continue;'
        "var v=t.nodeValue,l=v.length;"
        "if(!s&&o+l>a){r.setStart(t,a-o);s=1;LT=v.slice(a-o,Math.min(l,z-o))}"
        "else if(s)LT+=v.slice(0,Math.min(l,z-o));"
        "if(s&&o+l>=z){r.setEnd(t,z-o);return r}o+=l}return null}"
        # The visible text, tightened, with where each kept character came
        # from. Built at most once per message, and only if a search is needed.
        'function index(){var b=document.body,x={s:"",n:[],k:[]};if(!b)return x;'
        "var w=document.createTreeWalker(b,4),t,v,i,c,p,s=[];"
        "while((t=w.nextNode())){p=t.parentNode;"
        "if(p&&SK[String(p.nodeName).toUpperCase()])continue;if(DX(t))continue;v=t.nodeValue;"
        "for(i=0;i<v.length;i++){c=v.charAt(i);if(/\\s/.test(c))continue;"
        's.push(lo(c));x.n.push(t);x.k.push(i)}}x.s=s.join("");return x}'
        "function search(m,ix){var q=tight(m.quote);if(!q)return null;"
        "if(!ix.v)ix.v=index();var x=ix.v,all=x.s,hits=[],i=all.indexOf(q);"
        "while(i>=0&&hits.length<51){hits.push(i);i=all.indexOf(q,i+1)}"
        "if(!hits.length||hits.length>50)return null;"
        'var a=m.anchor,pre=typeof a.prefix==="string"?tight(a.prefix.slice(-64)):"",'
        'suf=typeof a.suffix==="string"?tight(a.suffix.slice(0,64)):"",best=-1,bs=-1,tie=false;'
        "hits.forEach(function(h){var sc=0;"
        "if(pre&&all.slice(Math.max(0,h-pre.length),h)===pre)sc+=2;"
        "if(suf&&all.slice(h+q.length,h+q.length+suf.length)===suf)sc+=2;"
        "if(sc>bs){bs=sc;best=h;tie=false}else if(sc===bs)tie=true});"
        "if(tie)return null;"
        "var e=best+q.length-1,r=document.createRange();"
        "r.setStart(x.n[best],x.k[best]);r.setEnd(x.n[e],x.k[e]+1);return r}"
        # A quote at the 500-character cap the selection leg applies is only
        # the START of what was selected, so the stored range may be longer.
        # Only the part the quote verifies is painted: the range's end is
        # moved back to the character that completes the quote (counted the
        # way `tight` counts, one kept character per non-whitespace one), so
        # a tail past the cap -- which nothing checked, and which may have
        # been edited since -- is never painted. Painting the whole stored
        # range would be a partial guess.
        "function cut(el,r,n){var w=document.createTreeWalker(el,4),t,v,i,go=0,c=0;"
        "while((t=w.nextNode())){if(t===r.startContainer)go=1;if(!go||DX(t))continue;v=t.nodeValue;"
        "for(i=t===r.startContainer?r.startOffset:0;i<v.length;i++){"
        "if(/\\s/.test(v.charAt(i)))continue;if(++c===n){r.setEnd(t,i+1);return r}}}"
        "return null}"
        "function place(m,ix){var a=m.anchor,el=null;"
        "if(a.path){try{el=document.querySelector(a.path)}catch(x){el=null}}"
        "if(el&&isn(a.start)&&isn(a.end)&&a.end>a.start){var r=null;"
        "try{r=rangeAt(el,a.start,a.end)}catch(x){r=null}"
        "if(r){var got=tight(LT),want=tight(m.quote);"
        "if(want&&got===want)return r;"
        "if(want&&m.quote.length>=500&&got.indexOf(want)===0){"
        "try{r=cut(el,r,want.length)}catch(x){r=null}if(r)return r}}}"
        "return search(m,ix)}"
        # TEST-ONLY HOOK (page review step 1, Task 6). A page served for real is
        # never file://, so production never takes this branch -- it exists only
        # so a browser test can drive real placement (a real Range, a real
        # TreeWalker, real text search) without going through `postMessage`,
        # which a file:// page cannot send to satisfy the origin check just
        # above. It mirrors the same field checks `paint()` applies before ever
        # calling `place()`, so the hook cannot place a mark production's own
        # message handler would have refused. `typeof location` first: the
        # node fake-DOM harness in tests/js/marks.test.mjs runs this same
        # source with no `location` global at all, and a bare reference to an
        # undeclared name throws, not just reads as undefined.
        'if(typeof location!=="undefined"&&location.protocol==="file:"){'
        "window.__arPlace=function(m){"
        'if(!m||typeof m!=="object"||typeof m.quote!=="string"||!m.quote||'
        '!m.anchor||typeof m.anchor!=="object")'
        "return null;"
        "try{return place(m,{v:null})}catch(x){return null}}}"
        "function paint(list){var G={comment:new Highlight(),remove:new Highlight(),"
        "looks_good:new Highlight()},held=new Highlight(),yours=new Highlight(),"
        "placed=[],unplaced=[],ix={v:null},hr=[],er=[];"
        # Only the first 200 are ever placed or painted -- a real cost, worth
        # capping. Past that, a mark with a usable id is still reported
        # unplaced rather than vanishing: the gallery's list of open marks and
        # what the page actually painted must never quietly disagree (final
        # review, Item 3). A shape too broken to report at all (no string id)
        # is dropped exactly as it would be within the cap.
        "list.forEach(function(m,mi){"
        'if(!m||typeof m!=="object"||typeof m.id!=="string")return;'
        "if(mi>=200){unplaced.push(m.id);return}"
        "var r=null,pe=null;"
        'if(m.anchor&&typeof m.anchor==="object"){'
        'if(m.anchor.kind==="element"){try{pe=placeEl(m,ix)}catch(x){pe=null}}'
        'else if(typeof m.quote==="string"&&m.quote){try{r=place(m,ix)}catch(x){r=null}}}'
        # hasOwnProperty, not `G[m.kind]||`: a kind of "constructor" would
        # otherwise pick Object and throw on .add().
        # A held mark arrives with kind "" (the page never learns the kind)
        # and is drawn dotted, in a highlight of its own.
        # Plain words an agent answered last are amber; a request keeps its own look.
        'var g=m.held===true?held:m.yours===true&&m.kind==="comment"?yours:Object.prototype.hasOwnProperty.call(G,m.kind)?G[m.kind]:G.comment;'
        # An element pin paints nothing here: it has a line at its edge (EDGE_JS), and
        # the gallery outlines it from the rectangle reported below.
        "if(pe){placed.push(m.id);er.push({id:m.id,e:pe})}"
        "else if(r){g.add(r);placed.push(m.id);hr.push({id:m.id,r:r})}else unplaced.push(m.id)});"
        "MR=hr;EP=er;var hm={held:{},yours:{}};list.forEach(function(m){if(!m)return;"
        "if(m.held===true)hm.held[m.id]=1;if(m.yours===true)hm.yours[m.id]=1});egMarks(hm);"
        'CSS.highlights.set("ar-comment",G.comment);CSS.highlights.set("ar-remove",G.remove);'
        'CSS.highlights.set("ar-good",G.looks_good);CSS.highlights.set("ar-held",held);'
        'CSS.highlights.set("ar-yours",yours);'
        'if(!document.getElementById("ar-mark-style")){var st=document.createElement("style");'
        'st.id="ar-mark-style";st.textContent="::highlight(ar-comment){background:rgba(20,144,127,.2)}"'
        '+"::highlight(ar-yours){background:rgba(217,140,30,.3)}"'
        '+"::highlight(ar-remove){background:rgba(192,57,43,.22);text-decoration:line-through}"'
        '+"::highlight(ar-good){background:rgba(46,157,87,.22)}"'
        '+"::highlight(ar-held){text-decoration:underline dotted}";'
        "(document.head||document.documentElement).appendChild(st)}"
        # THE REPLY ITSELF IS CAPPED (final review, Item 3's own follow-up:
        # homelab-ij8.111, Item 2). `unplaced` can hold one id for every mark
        # in `list` -- unbounded by this function -- and Item 3 deliberately
        # keeps every one of them rather than dropping any. Sending all of
        # them back is a different cost from painting them: at most 200 ids
        # are named, and however many more there are is said as a count,
        # `overflow`, so the gallery's line can still say a true total without
        # this message growing without bound. `overflow` is present only when
        # it is greater than zero -- a page where nothing was cut says nothing
        # extra, exactly as before this existed.
        "var un=unplaced.length>200?unplaced.slice(0,200):unplaced,"
        "ov=unplaced.length>200?unplaced.length-200:0;"
        'var pm={type:"artifact-marks-placed",placed:placed,unplaced:un};'
        # PAGE ORDER, for Back and Forward on the gallery's comment card: the
        # placed marks' ids from the top of the page down (document order, then
        # the offset within one text node). Ids only; a failed sort sends none.
        "try{var oa=hr.map(function(x){return{id:x.id,n:x.r.startContainer,o:x.r.startOffset||0}})"
        ".concat(er.map(function(x){return{id:x.id,n:x.e.startContainer||x.e,o:-1}}));"
        "oa.sort(function(a,b){if(a.n===b.n)return a.o-b.o;var c=a.n.compareDocumentPosition(b.n);"
        "return c&4?-1:c&2?1:0});pm.order=oa.map(function(x){return x.id})}catch(x){}"
        "if(ov>0)pm.overflow=ov;"
        "if(er.length)pm.rects=rectsOf();"
        "parent.postMessage(pm,"
        f"{origin})}}"
        # The whole handler body is in a try: the top-level try/catch wraps
        # only the REGISTRATION, and nothing may throw into the page's console.
        # Marks that arrive before the page has loaded wait for it, or text
        # further down would be reported unplaced; the latest set wins.
        'addEventListener("message",function(e){try{'
        f"if(e.origin!=={origin})return;"
        "var d=e.data;"
        'if(!d||d.type!=="artifact-marks"||!Array.isArray(d.marks))return;'
        "if(!(window.CSS&&CSS.highlights&&window.Highlight))return;"
        'if(document.readyState==="complete"){mq=null;paint(d.marks);return}'
        'if(!mq)addEventListener("load",function(){try{var l=mq;mq=null;if(l)paint(l)}catch(x){}});'
        "mq=d.marks}catch(x){}});"
        # HOVERING A MARK (page view, Task 3). The gallery draws a card with the
        # comment beside marked text the pointer rests on; the card is the
        # gallery's, never this page's, so the page must never hold a note. It
        # says only WHICH mark (an id the gallery gave it) and WHERE (the client
        # rect of the line under the pointer): `artifact-mark-hover` on
        # entering, a bare `artifact-mark-leave` on leaving. No text, ever.
        # Hit-testing uses the very ranges painted above (`MR`), via
        # getClientRects -- nothing in the agent's DOM is touched or listened
        # to beyond window-level pointer events. At most one check per
        # animation frame, however fast the pointer moves; a touch tap is
        # checked at once. A hover is re-sent on the next move once the line
        # has moved (the gallery scrolled), so the card can come back. The
        # frame's OWN scroll (full screen, where it scrolls itself) moves the
        # text from under the pointer with no move at all: that is a leave,
        # and it clears what was last said, so the next move re-hovers.
        'var MR=[],hv=null,hk="",raf=0,px=-1,py=-1;'
        "function hit(){for(var i=0;i<MR.length;i++){var rs=MR[i].r.getClientRects();"
        "for(var j=0;j<rs.length;j++){var q=rs[j];"
        "if(px>=q.left&&px<=q.left+q.width&&py>=q.top&&py<=q.top+q.height)"
        "return{id:MR[i].id,rect:{top:q.top,left:q.left,width:q.width,height:q.height}}}}"
        "return null}"
        'function out(){if(hv){hv=null;hk="";'
        f'parent.postMessage({{type:"artifact-mark-leave"}},{origin})}}}}'
        "function look(){raf=0;egLook();try{var h=hit();if(!h){out();return}"
        'var k=h.id+"|"+h.rect.top+"|"+h.rect.left;if(k===hk)return;hv=h.id;hk=k;'
        'parent.postMessage({type:"artifact-mark-hover",id:h.id,rect:h.rect},'
        f"{origin})}}catch(x){{}}}}"
        'function at(e){if(!e||typeof e.clientX!=="number"||typeof e.clientY!=="number")return 0;'
        "px=e.clientX;py=e.clientY;return 1}"
        'addEventListener("pointermove",function(e){try{if(!at(e)||raf)return;obTouch=e.pointerType==="touch"?1:0;raf=1;'
        'if(typeof requestAnimationFrame==="function")requestAnimationFrame(look);else look()}catch(x){}});'
        'addEventListener("pointerdown",function(e){try{if(at(e)&&e.pointerType==="touch"){obTouch=1;look()}}catch(x){}});'
        'addEventListener("pointerout",function(e){try{if(e&&!e.relatedTarget){out()}}catch(x){}});'
        'addEventListener("scroll",function(){try{out();hk=""}catch(x){}});'
        # SHOW A MARK (clicking a comment in the gallery's panel). The gallery names
        # a mark by id (`artifact-mark-show`, from its origin only); the page
        # scrolls itself to it when it scrolls at all (full screen), flashes the
        # painted words for a moment through a highlight of their own (nothing in
        # the page's DOM is touched), and answers `artifact-mark-at` {id, rect}
        # so the gallery can scroll ITS page, which is what moves a frame that is
        # as tall as its content.
        "var FL=null,ft=0;"
        "function mkAt(id){var i;for(i=0;i<MR.length;i++)if(MR[i].id===id)return{r:MR[i].r,e:null};"
        "for(i=0;i<EP.length;i++)if(EP[i].id===id)return{r:null,e:EP[i].e};return null}"
        'addEventListener("message",function(e){try{'
        f"if(e.origin!=={origin})return;"
        "var d=e.data;"
        'if(!d||d.type!=="artifact-mark-show"||typeof d.id!=="string")return;'
        "var m=mkAt(d.id);if(!m)return;"
        "var q=m.r?(m.r.getClientRects()[0]||m.r.getBoundingClientRect()):m.e.getBoundingClientRect();"
        "if(!q||!(q.width>=0)||!(q.height>=0))return;"
        "var de=document.documentElement,H=window.innerHeight||de.clientHeight||0;"
        "if(de.scrollHeight>de.clientHeight+1&&H&&window.scrollTo)"
        'window.scrollTo({top:Math.max(0,window.scrollY+q.top-H/3),behavior:"smooth"});'
        "if(m.r&&window.CSS&&CSS.highlights&&window.Highlight){clearTimeout(ft);"
        'FL=new Highlight();FL.add(m.r);CSS.highlights.set("ar-flash",FL);'
        'if(!document.getElementById("ar-flash-style")){var fs=document.createElement("style");'
        'fs.id="ar-flash-style";fs.textContent="::highlight(ar-flash){background:rgba(255,140,0,.55)}";'
        "(document.head||document.documentElement).appendChild(fs)}"
        'ft=setTimeout(function(){try{CSS.highlights.delete("ar-flash")}catch(x){}},1600)}'
        'parent.postMessage({type:"artifact-mark-at",id:d.id,rect:'
        "{top:q.top,left:q.left,width:q.width,height:q.height}},"
        f"{origin})}}catch(x){{}}}});"
        # SHOW A CHANGED PART (the gallery's "Changed since you last looked" strip,
        # runcove-5t3oj.56). The gallery names a part by its id, or by its heading's words, or
        # as the top of the page (`artifact-part-show`, from the gallery window and its origin
        # only, a sequence number it will check in the answer). The page scrolls itself when it
        # scrolls at all, outlines the part for two seconds with an overlay it draws and
        # removes (the page's own markup is never touched), and answers `artifact-part-at`
        # {seq, rect} so the gallery can scroll ITS page. Nothing from the page goes back but
        # a rectangle: no text, no id.
        "var PO=null,pt=0;"
        'function pNorm(t){return String(t||"").replace(/\\s+/g," ").trim()}'
        "function pFind(d){var el=null,i,hs,w,lb,n;"
        'if(typeof d.id==="string"&&d.id&&d.id.length<=200){el=document.getElementById(d.id);if(el)return[el]}'
        "if(d.top===true){var b=document.body,k=b?b.firstElementChild:null;"
        "while(k&&/^(SCRIPT|STYLE|LINK|META|TEMPLATE)$/.test(k.tagName))k=k.nextElementSibling;return k?[k]:[]}"
        'lb=typeof d.label==="string"?pNorm(d.label).slice(0,100):"";if(!lb)return[];'
        'var cut=lb.slice(-1)==="\\u2026"?lb.slice(0,-1):null;'
        'hs=document.querySelectorAll("h1,h2,h3");'
        "for(i=0;i<hs.length&&i<2000;i++){n=pNorm(hs[i].textContent);"
        "if(n===lb||(cut!==null&&n.indexOf(cut)===0)){el=hs[i];break}}"
        "if(!el)return[];var out=[el],x=el.nextElementSibling;"
        "while(x&&out.length<200&&!/^H[1-3]$/.test(x.tagName)){out.push(x);x=x.nextElementSibling}"
        "return out}"
        "function pBox(els){var t=1e9,l=1e9,r=-1e9,b=-1e9,i,q;"
        "for(i=0;i<els.length;i++){q=els[i].getBoundingClientRect();"
        "if(!q||!(q.width>0||q.height>0))continue;"
        "t=Math.min(t,q.top);l=Math.min(l,q.left);r=Math.max(r,q.right);b=Math.max(b,q.bottom)}"
        "return r>l&&b>t?{top:t,left:l,width:r-l,height:b-t}:null}"
        "function pDraw(q){clearTimeout(pt);if(PO&&PO.parentNode)PO.parentNode.removeChild(PO);"
        'var de=document.documentElement,o=document.createElement("div");'
        'o.setAttribute("data-ream-outline","");'
        'o.style.cssText="position:absolute;z-index:2147483647;pointer-events:none;'
        "box-sizing:border-box;border:3px solid #ff8c00;border-radius:4px;"
        'box-shadow:0 0 0 4px rgba(255,140,0,.28);left:"+(q.left+(window.scrollX||0)-4)+"px;top:"'
        '+(q.top+(window.scrollY||0)-4)+"px;width:"+(q.width+8)+"px;height:"+(q.height+8)+"px";'
        "de.appendChild(o);PO=o;"
        "pt=setTimeout(function(){try{if(o.parentNode)o.parentNode.removeChild(o)}catch(x){}},2000)}"
        'addEventListener("message",function(e){try{'
        f"if(e.origin!=={origin}||e.source!==parent)return;"
        "var d=e.data;"
        'if(!d||d.type!=="artifact-part-show"||typeof d.seq!=="number"||!isFinite(d.seq))return;'
        "var els=pFind(d),q=els.length?pBox(els):null;"
        "if(!q){if(d.top===true&&window.scrollTo)window.scrollTo(0,0);"
        'parent.postMessage({type:"artifact-part-at",seq:d.seq,rect:null},'
        f"{origin});return}}"
        "var de=document.documentElement,H=window.innerHeight||de.clientHeight||0;"
        "if(de.scrollHeight>de.clientHeight+1&&H&&window.scrollTo)"
        'window.scrollTo({top:Math.max(0,(window.scrollY||0)+q.top-H/3),behavior:"smooth"});'
        "pDraw(q);"
        'parent.postMessage({type:"artifact-part-at",seq:d.seq,rect:q},'
        f"{origin})}}catch(x){{}}}});"
        # The element path a selection or a pin reports: a fast path only, as the
        # service verifies it against the quote before relying on it.
        "function pth(n){var p=[],e=n;while(e&&e!==document.body&&e.nodeType===1){"
        "var i=1,x=e;while((x=x.previousElementSibling))if(x.tagName===e.tagName&&!DK(x))i++;"
        'p.unshift(e.tagName.toLowerCase()+":nth-of-type("+i+")");e=e.parentElement}'
        'return("body"+(p.length?">"+p.join(">"):"")).slice(0,512)}'
        + PIN_JS.replace("__ORIGIN__", origin)
        + EDGE_JS.replace("__ORIGIN__", origin)
        + FORM_JS.replace("__ORIGIN__", origin)
        +
        # SELECTING TEXT TO COMMENT ON IT (homelab-ij8.18). The gallery cannot
        # read inside this cross-origin page, by design, so the page reports a
        # selection: the quoted text (capped), an anchor the service already
        # validates -- an element path plus character offsets within that
        # element's text -- and where it sits, so the gallery can put a Comment
        # button under it. Nothing else from the page is ever sent -- the heading
        # text and the ids below are the page's own words, capped -- and only to
        # the gallery's origin. An empty selection says so, so the button goes.
        # Where the selection sits, beside what it quotes: the nearest heading
        # at or above `n` (its text and id) and the id of `n` or its nearest
        # ancestor that has one. Evidence the service re-finds the spot by after
        # a republish; omitted when absent, never empty. Capped, and in the
        # charset the service accepts, so a stray id is left out rather than
        # refused.
        "var IDR=/^[A-Za-z0-9_.:-]{1,128}$/;"
        'function hdOf(n){var hs=document.querySelectorAll("h1,h2,h3,h4,h5,h6"),'
        "hd=null,i,h;for(i=0;i<hs.length&&i<2000;i++){h=hs[i];if(DX(h))continue;"
        "if(h===n||h.contains(n)||(h.compareDocumentPosition(n)&4))hd=h;else break}"
        "return hd}"
        "function ctx(an,n){try{var hd=hdOf(n);"
        'if(hd){var ht=(hd.textContent||"").replace(/\\s+/g," ").trim().slice(0,200);'
        "var lc=ht.charCodeAt(ht.length-1);if(lc>=0xd800&&lc<=0xdbff)ht=ht.slice(0,-1);"
        "if(ht.length)an.heading=ht;"
        'if(IDR.test(hd.id||""))an.heading_id=hd.id}'
        "var e=n;while(e&&e.nodeType===1&&e!==document.body){"
        'if(IDR.test(e.id||"")){an.el_id=e.id;break}e=e.parentElement}}catch(x){}'
        "return an}"
        "var st=0;function sel(){var s=getSelection(),"
        't=s&&s.rangeCount?String(s).trim():"";'
        'if(!t){parent.postMessage({type:"artifact-selection",quote:""},'
        f"{origin});return}}"
        "var r=s.getRangeAt(0),n=r.commonAncestorContainer;"
        "if(n.nodeType!==1)n=n.parentElement;while(n&&DK(n))n=n.parentElement;if(!n)return;"
        "var path=pth(n);"
        # Offsets into `n`'s text as the LIVE page has it: counted by one walk
        # that leaves deleted text out (on any other page, the same numbers
        # a Range's own toString would give). Where deleted text was inside
        # the selection, the quote is read from the live text too.
        'var LV="",LD=0,w=document.createTreeWalker(n,4),q;'
        "while((q=w.nextNode())){if(DX(q))LD=1;else LV+=q.nodeValue}"
        "function cnt(c,o){var k=0,res=-1;(function g(x){"
        "if(x.nodeType===3){if(x===c)res=k+(DX(x)?0:o);else if(!DX(x))k+=x.nodeValue.length;return}"
        "var ch=x.childNodes||[];for(var j=0;j<ch.length;j++){if(x===c&&j===o){res=k;return}"
        "g(ch[j]);if(res>=0)return}if(x===c)res=k})(n);return res}"
        "var a=cnt(r.startContainer,r.startOffset),z=cnt(r.endContainer,r.endOffset);"
        "if(a<0||z<=a)return;"
        "if(LD){t=LV.slice(a,z).trim();"
        'if(!t){parent.postMessage({type:"artifact-selection",quote:""},'
        f"{origin});return}}}}"
        # Text either side of the quote, so validate_anchor's text-quote-selector
        # can tell two identical quotes on the same page apart (homelab-ij8.108,
        # Task 2). `a`/`z` are already offsets into `n`'s own text, so
        # `n.textContent` -- not the range's stringified text -- is the right
        # string to slice, and `Math.max(0,...)` covers a selection near the
        # start of `n` without a negative `slice` start wrapping from the end.
        "var all=LV,prefix=all.slice(Math.max(0,a-32),a),"
        "suffix=all.slice(z,z+32);"
        # `slice` cuts UTF-16 code units, not characters: an astral character
        # (an emoji, say) straddling either boundary leaves a lone surrogate
        # half in `prefix` or `suffix` -- valid in a JS string, but not valid
        # UTF-8, and the server's `json` column raises on it (final review,
        # Item 1). Drop the half that has nothing to pair with rather than
        # send it; the 31-or-so characters either side of it are still
        # plenty of context.
        "if(prefix.charCodeAt(0)>=0xdc00&&prefix.charCodeAt(0)<=0xdfff)"
        "prefix=prefix.slice(1);"
        "if(suffix.charCodeAt(suffix.length-1)>=0xd800&&"
        "suffix.charCodeAt(suffix.length-1)<=0xdbff)suffix=suffix.slice(0,-1);"
        "var b=r.getBoundingClientRect();"
        # `edge`: where the passage's own block ends, so the card can stand beside it.
        "var eb=r.startContainer;if(eb.nodeType!==1)eb=eb.parentElement;"
        "while(eb&&eb!==document.body&&!isBlock(eb))eb=eb.parentElement;"
        'var et=eb&&eb.closest?eb.closest("table,figure"):null;eb=et||eb||n;'
        'parent.postMessage({type:"artifact-selection",quote:t.slice(0,500),'
        "edge:eb.getBoundingClientRect().right+scrollX,"
        'anchor:ctx({kind:"range",path:path,start:a,end:z,prefix:prefix,suffix:suffix},n),'
        # vt/vl: where the frame SHOWS it, for full screen, where the frame
        # scrolls itself and top/left (page offsets) cannot place the bar.
        "rect:{top:b.top+scrollY,left:b.left+scrollX,width:b.width,height:b.height,"
        "vt:b.top,vl:b.left}},"
        f"{origin})}}"
        # Guarded: registering this listener must never be what stops the rest
        # of the shim, whatever document it finds itself in.
        'if(document.addEventListener)document.addEventListener("selectionchange",function(){'
        "clearTimeout(st);st=setTimeout(function(){try{sel()}catch(e){}},350)});"
        "})()}catch(e){}</script>"
    )


def _runtime_config(spent: frame_pass.Spent, minted: viewtoken.Minted | None) -> dict:
    """What the runtime is told: the gallery's origin (where it asks for a fresh pass), the view
    token when one was minted, and the person the pass was minted for."""
    cfg: dict = {"g": gallery_origin()}
    if minted is not None:
        cfg["t"] = minted.token
    # The person id goes only to a page that declares a database (Decision 6): `minted` is set only
    # for one the person may read, elsewhere `use("user")` resolves null.
    if spent.person and minted is not None:
        cfg["user"] = {
            "id": spent.person,
            "owner": spent.person == settings.owner_id(),
            "write": minted.write,
        }
    return cfg


def _script_json(value: object) -> str:
    """JSON that is safe to splice into an inline `<script>`.

    `json.dumps` leaves `<`, `>` and `&` alone, and a slot id is the agent's
    own string -- `</script>` inside one would end the shim early and hand the
    rest of it to the HTML parser. `ensure_ascii` already covers U+2028/9.
    """
    return (
        json.dumps(value, ensure_ascii=True)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


# What a reader sees where the control should have been. Written for Jeremy,
# who read the blank version as "the service lost my choices" (homelab-ij8.50):
# so it says what is wrong, that nothing of his is gone, and whose fix it is.
_MISSING_BEFORE = "There should be a question here, but the page points to one that doesn\u2019t exist (\u201c"
_MISSING_AFTER = (
    "\u201d). Nothing has been lost; whoever published the page needs to fix it."
)


def _missing_notes(missing: Sequence[str]) -> str:
    """Shim code that writes a note into each slot naming no decision here.

    Empty -- not a no-op script -- when there are none, so an ordinary page is
    served exactly the bytes it was before this existed.

    The ids come from the SERVER, computed from the body at serve time
    (`decisions.unresolved_slots`), because only the server knows which ids are
    real: the shim deliberately has no idea, and the gallery only knows the
    OPEN ones, which would make an answered question -- correctly released --
    indistinguishable from one that never existed. Responses are `no-store`,
    so the list cannot outlive the state it was computed from.

    Only an EMPTY slot is written to. An agent that put its own fallback
    inside the element has already said something there, and overwriting the
    page's own words is not this shim's call. Styles go through `el.style`,
    the same CSSOM path the size leg already uses; `currentColor` and an
    opacity rather than a colour, so it reads on a dark page as well as a light
    one. Runs at DOMContentLoaded because the shim is injected right after the
    doctype, before any slot has been parsed.
    """
    if not missing:
        return ""
    return (
        f"var gone={_script_json(list(missing)[:64])};"
        'addEventListener("DOMContentLoaded",function(){try{'
        "gone.forEach(function(id){"
        "var el=document.querySelector("
        "'[data-artifact-decision=\"'+(window.CSS&&CSS.escape?CSS.escape(id):id)+'\"]');"
        "if(!el||el.textContent.trim())return;"
        f"el.textContent={_script_json(_MISSING_BEFORE)}+id+{_script_json(_MISSING_AFTER)};"
        'var s=el.style;s.display="block";s.padding=".75em 1em";'
        's.border="1px dashed currentColor";s.borderRadius="8px";'
        's.opacity=".75";s.fontSize=".875em";s.lineHeight="1.45"})'
        "}catch(e){}});"
    )


def inject(body: str, shim: str) -> str:
    """Put the shim immediately after the document's leading doctype (skipping an
    optional BOM, leading whitespace and any whole HTML comments before it), or at
    the very start of the document when there is no such doctype.

    The previous approach searched for `</head>`, which (a) ran the shim AFTER any
    classic head script that itself calls `window.claude`, (b) was captured by a
    `</head>` hidden inside an HTML comment, leaving the page with no runtime at
    all, and (c) could land INSIDE a `<script>` whose own text contains the literal
    string `</head>`, where the injected `</script>` closed that script early.
    Anchoring on the doctype instead runs the shim before any of the page's own
    script and is immune to a `</head>` anywhere in the document's content -- in a
    comment, in a string, or nowhere at all.
    """
    match = _LEADING_DOCTYPE.match(body)
    at = match.end() if match else 0
    return body[:at] + shim + body[at:]


def _artifact_id(request: Request) -> str | None:
    return hosts.artifact_id(hosts.normalise(hosts.first_host_header(request.scope)))


def expired_page(parent: str | None = None) -> HTMLResponse:
    """What a frame gets for a pass that is spent, expired, for another page, or
    unknown -- one answer for all four, so a pass cannot be used to learn which
    ids exist (homelab-ij8.101).

    The ordinary way to arrive here is not an attack but a browser restoring a
    frame's last URL: Firefox does it on reload, Chrome on back/forward, and a
    pass is good once. So the page tells the gallery, which asks its own origin
    for a fresh pass and re-points the frame (gallery.js, `artifact-expired`).
    It posts only to the gallery's origin and says nothing but its type. The
    words are for a browser with scripts off, and name what to do.

    `parent` is the framing origin when it is not the gallery's: a link view's (the link origin),
    which gets no link to the gallery and is framed by that origin only.
    """
    origin = json.dumps(parent or gallery_origin())
    where = (
        f'<a href="{_html.escape(gallery_origin())}" target="_top">the gallery</a>'
        if parent is None
        else "the link"
    )
    body = (
        "<!doctype html><meta charset=utf-8><title>Expired</title>"
        '<p style="font:15px/1.5 system-ui,sans-serif;margin:2em;opacity:.8">'
        f"This view of the page has expired. Open it again from {where}.</p>"
        '<script>try{parent.postMessage({type:"artifact-expired"},'
        f"{origin})}}catch(e){{}}</script>"
    )
    return HTMLResponse(body, status_code=403, headers=headers_for(False, parent))


def base_headers() -> dict[str, str]:
    """The minimum header set every content response carries, even one FastAPI or
    Starlette generates on its own rather than a route handler here (404/422/500).
    Read at call time, exactly like `headers_for` -- one function, so the middleware and
    the 500 handler (which sits OUTSIDE that middleware; see below) can never drift apart
    into two copies of the same literal."""
    return {
        "x-content-type-options": "nosniff",
        "referrer-policy": "no-referrer",
        "content-security-policy": f"default-src 'none'; frame-ancestors {gallery_origin()}",
    }


# The held read (`/_db/live`): how often it looks, and the longest it holds.
LIVE_POLL_SECONDS = 0.5
LIVE_MAX_WAIT = 25.0


def create_content_app(db: Database) -> FastAPI:
    app = FastAPI(
        docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False
    )

    @app.middleware("http")
    async def _base_headers(request: Request, call_next):
        """Every content response carries at least the minimum header set, not just
        the 200 page: FastAPI's own 404/405/422 and the router-adjacent responses
        below all pass through here too. A response that already carries the page's
        full CSP (`headers_for`) is left untouched -- this only fills the gap."""
        response = await call_next(request)
        if "content-security-policy" not in response.headers:
            for key, value in base_headers().items():
                response.headers[key] = value
        return response

    @app.exception_handler(RequestValidationError)
    async def _on_validation_error(
        _request: Request, _exc: RequestValidationError
    ) -> JSONResponse:
        """Never the submitted value, never its location -- a version path takes one
        int, so the only way to invalidate it is to send something that isn't one."""
        return JSONResponse(status_code=422, content={"detail": "invalid request"})

    @app.exception_handler(Exception)
    async def _on_unhandled_error(
        _request: Request, _exc: Exception
    ) -> PlainTextResponse:
        """Starlette's ServerErrorMiddleware sits OUTSIDE the `@app.middleware("http")`
        layer above, so a 500 never passes through `_base_headers` and must carry its own
        minimum header set directly, or an unhandled exception would be the one response
        this origin ever serves with no CSP at all."""
        return PlainTextResponse(
            "internal error", status_code=500, headers=base_headers()
        )

    def _load(artifact_id: str, n: int | None) -> tuple[str, int, datetime] | None:
        with db.connect() as conn:
            row = conn.execute(
                "select current_version from artifact"
                " where id = %s and deleted_at is null",
                (artifact_id,),
            ).fetchone()
            if row is None:
                return None
            wanted = n if n is not None else row[0]
            # `and status = 'live'` is a no-op today -- nothing in this arc writes a
            # 'pending' version row, because pending-on-widening (design D11) is deferred.
            # It is here so that the day D11 lands, the content server does not silently
            # begin serving bodies that were written precisely because they had NOT yet
            # been cleared to be served. A filter that costs nothing now and closes a hole
            # later beats a comment in the deferral list that a future task has to notice.
            # `created_at` comes back with the body because the page's own
            # "updated" stamp is THIS version's publication time, not the
            # artifact's latest -- an older version served at /v/N must say when
            # IT was published, or an inert snapshot would claim to be as fresh
            # as the live page.
            found = conn.execute(
                "select created_at from version"
                " where artifact_id = %s and n = %s and status = 'live'",
                (artifact_id, wanted),
            ).fetchone()
            if found is None:
                return None
            # The current version is plain in `body`; an older one is rebuilt from its
            # packed deltas (store.version_bodies).
            body = store.version_bodies(conn, artifact_id, [wanted])[wanted]
        return (body, wanted, found[0])

    def _serve_link(spent: frame_pass.Spent, artifact_id: str) -> Response:
        """A LINK's view of the live page (live pages slice 4), kept apart from the gallery's:
        framed by the link origin only, `cfg.g` is the link origin and there is no viewer report,
        page theme, comments or questions. Unset link host: refused, the expired page. The token
        comes from `mint_from_link_pass`, which asks `links.level_now` again in its own
        transaction, so a link withdrawn after the pass was minted serves the expired page."""
        origin = link_origin()
        if origin is None:
            return expired_page()
        if spent.version is not None or spent.changes_from is not None or spent.person:
            return expired_page(origin)
        minted = viewtoken.mint_from_link_pass(db, spent)
        if minted is None:
            return expired_page(origin)
        loaded = _load(artifact_id, None)
        if loaded is None:
            return Response("not found", status_code=404, media_type="text/plain")
        body = stamp.apply(loaded[0], loaded[2])
        cfg = {
            "g": origin,
            "t": minted.token,
            "user": {"id": None, "owner": False, "write": minted.write},
        }
        html = inject(body, SHIM + runtime_shim(cfg))
        return HTMLResponse(html, headers=headers_for(True, origin))

    def _serve(request: Request, token: str | None) -> Response:
        artifact_id = _artifact_id(request)
        if artifact_id is None:
            return Response("not found", status_code=404, media_type="text/plain")
        # Framed-only is asserted POSITIVELY. Denying just "document" serves the page to
        # any client that sends no Sec-Fetch-Dest at all -- curl, a script's fetch, an old
        # browser -- which is every client that is not a browser honouring the frame.
        # `frame` is the legacy <frame> value; nested iframes also send `iframe`. This
        # redirect never carries the token: its Location is the gallery's own address for
        # the artifact, not the tokenised one.
        if request.headers.get("sec-fetch-dest") not in ("iframe", "frame"):
            return RedirectResponse(
                f"{gallery_origin()}/a/{artifact_id}", status_code=303
            )
        # Spent only AFTER the framed-only check above: a pass opened as a page
        # of its own is redirected to the gallery with the pass still unused,
        # never burned by a request that was never going to be shown it.
        if token is None:
            return Response("not found", status_code=404, media_type="text/plain")
        spent = frame_pass.spend(db, token, artifact_id)
        if spent is None:
            return expired_page()
        if spent.link_ref:
            return _serve_link(spent, artifact_id)
        n = spent.version
        loaded = _load(artifact_id, n)
        if loaded is None:
            return Response("not found", status_code=404, media_type="text/plain")
        body, _served, published_at = loaded
        # THE CHANGES VIEW (page review step 4): the live page marked up against
        # the version he sent back. Diffed on the stored bodies (the stamp is
        # applied after), with the same call and so the same cache as the
        # gallery's card, which shows any fallback reason. Never stored.
        # A pass for a named older version (the gallery's History, runcove-5t3oj.56) is marked
        # the same way against the version before it, and stays inert: only the page's own
        # body is marked, and no runtime is added for it.
        diff_style = ""
        if spent.changes_from is not None:
            base = _load(artifact_id, spent.changes_from)
            if base is not None:
                body, _reason = pagediff.render_changes_safely(base[0], body)
                diff_style = DIFF_STYLE
        # The service fills in when this version was published, so no agent has
        # to write a time down (homelab-ij8.70). Done here rather than at store
        # time: the stored body is hashed to make `revision`, so folding a clock
        # into it would mint a new revision on every identical republish.
        body = stamp.apply(body, published_at)
        live = n is None
        # Only the LIVE page reports geometry to the gallery: an inert snapshot is
        # never framed by the gallery today (there is no route for it), and inert is
        # meant to mean "read-only", not "read-only except for a viewer channel".
        if live:
            missing = [
                slot
                for slot, _line in decisions.unresolved_slots(db, artifact_id, body)
            ]
            # THE RUNTIME (live pages slice 2): a view token only for a live pass with a person,
            # on a page with a database that person may read (`viewtoken.mint_from_pass` says
            # which); `window.runtime.use("db")` is null without one.
            shim = (
                SHIM
                + (
                    NULL_RUNTIME
                    if spent.changes_from is not None
                    else runtime_shim(
                        _runtime_config(spent, viewtoken.mint_from_pass(db, spent))
                    )
                )
                + _viewer_report(missing)
                + diff_style
            )
        else:
            shim = INERT_SHIM + diff_style
        # THE READER'S CHOICE OF LIGHT OR DARK (`pagetheme.py`): the pass names the person, the
        # choice is read here and written into the page as a root attribute, so it needs no cookie
        # on this origin. Auto adds nothing, and the bytes are as they were.
        # Only the live page: an inert snapshot (an older version, the changes view) is read-only
        # and gets no runtime beyond its own.
        if live:
            with db.connect() as conn:
                shim += pagetheme.shim(pagetheme.get(conn, spent.person))
        html = inject(body, shim)
        return HTMLResponse(html, headers=headers_for(live))

    # THE SHARED LOOK, AS A REAL STYLESHEET (homelab-ij8.21). Jeremy, 19 Sep:
    # serve it instead of 150 lines pasted into every page, while agents stay
    # free to design a page however they like. It is 7.9 KB -- 42% of the
    # project-status template -- and a page links it with one line:
    #
    #     <link rel="stylesheet" href="/_shared.css">
    #
    # ON THE PAGE'S OWN ORIGIN, which is the whole reason this route lives
    # here and not on the gallery: the page CSP is `style-src 'self'`, and
    # 'self' for a published page is <id>.tenfourty.com. A stylesheet served
    # from the gallery would be blocked, silently, in the way this service
    # exists to stop.
    #
    # NO TOKEN, and that is deliberate rather than an oversight: this is the
    # same constant on every page host, it says nothing about any page, and it
    # is fetched by the BROWSER as a subresource -- which arrives with
    # sec-fetch-dest: style and no capability token, because a <link> cannot
    # carry one. Making it token-only would mean no page could ever use it.
    #
    # RENDERS INLINE A LINKED SHEET: a thumbnail, preview or screenshot is handed an HTML string
    # with no origin to fetch from, so `sharedinline.inline_shared_for_render` pastes the sheet
    # these two routes would serve into the copy the renderer gets (thumbs.render_report,
    # shots.take). Only that copy: what is stored and what is served here keep the link.
    #
    # Not linking it stays a supported choice: every shipped template still
    # carries the block inline, because a template's own promise is that you
    # can open the file in a browser with nothing installed and see the page.
    #
    # A PINNED LOOK: `/_shared.<digest>.css`. The latest address changes under a page
    # whenever the look does, so a page that wants the look it was made with links the
    # versioned one. The digest is of the raw file (`sharedcss.digest`), every version is
    # archived (`templates/_shared/<digest>.css`) and an old address is kept for good,
    # because published pages link it. An unknown or malformed digest is a plain 404. Not
    # `immutable`: the install's theme is appended at serve time and may change, so the
    # body behind one address can too; a day of cache with revalidation is what is safe.
    def _css_response(request: Request, found, max_age: int) -> Response:
        css, etag = found
        # Revalidate rather than guess: the ETag is content-derived, so a pod
        # serving new CSS answers a stale conditional with 200 and every other
        # one with an empty 304. Five minutes of cache on top of that keeps a
        # reload from asking at all, which matters on a wall of framed pages.
        headers = {
            "content-type": "text/css; charset=utf-8",
            "etag": etag,
            "cache-control": f"public, max-age={max_age}",
            **base_headers(),
        }
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        return Response(css, media_type="text/css; charset=utf-8", headers=headers)

    @app.get("/_shared.css")
    def shared_css(request: Request) -> Response:
        return _css_response(request, templates.shared_css(), 300)

    @app.get("/_shared.{digest}.css")
    def shared_css_version(request: Request, digest: str) -> Response:
        found = templates.shared_css_version(digest)
        if found is None:
            return Response("not found", status_code=404, media_type="text/plain")
        return _css_response(request, found, 86400)

    # A PICTURE ON A COMMENT (pinned comments, slice 3). The only way a reader's
    # browser gets one: this page's own origin, which holds no session of his, never
    # the gallery's. The token is the gallery's capability, minted for a reader who may
    # read the page and signed over the picture id and an expiry (image_store.mint_token).
    # No token, a bad or expired one, another page's picture, a withdrawn comment's and
    # an unknown id all get the one 404.
    @app.get("/ci/{image_id}")
    def comment_image(request: Request, image_id: str, t: str = "") -> Response:
        artifact_id = _artifact_id(request)
        found = (
            image_store.for_origin(db, artifact_id, image_id)
            if artifact_id and image_store.token_valid(db, image_id, t)
            else None
        )
        if found is None:
            return Response("not found", status_code=404, media_type="text/plain")
        return Response(
            found[1],
            media_type=found[0],
            headers={
                **image_store.SERVE_HEADERS,
                "content-disposition": "inline",
                "cache-control": "private, max-age=3600",
                # The gallery's page embeds it from another origin; the token is the gate.
                "cross-origin-resource-policy": "cross-origin",
            },
        )

    # THE LIVE PAGE'S DATABASE, READ FROM THE FRAME (live pages slice 2). On the page's own
    # content host, with a view token in `Authorization: Bearer` and nowhere else (never a
    # query parameter, which would land in logs). No cookie, gallery session or owner
    # credential is read or set here: the token is the only credential, and `viewtoken.check`
    # works the level out again on every call. Every token failure is the one byte-identical
    # answer, and a document the viewer may not read is the answer of a missing one.
    def _db_json(status: int, body: dict, extra: dict | None = None) -> JSONResponse:
        return JSONResponse(
            body, status_code=status, headers={**headers_for(True), **(extra or {})}
        )

    def _db_invalid() -> JSONResponse:
        return _db_json(401, {"code": "token_invalid"})

    def _db_bad(message: str = "invalid argument") -> JSONResponse:
        return _db_json(400, {"code": "invalid_argument", "message": message})

    def _db_limited(retry_after: float) -> JSONResponse:
        return _db_json(
            429,
            {"code": "resource_exhausted"},
            {"retry-after": str(max(1, int(retry_after + 0.999)))},
        )

    def _bearer(request: Request) -> str | None:
        scheme, _, value = request.headers.get("authorization", "").partition(" ")
        value = value.strip()
        return value if scheme.lower() == "bearer" and value else None

    def _db_viewer(request: Request):
        """(token, viewer) for a good token on THIS host's page, else None."""
        artifact_id = _artifact_id(request)
        token = _bearer(request)
        if artifact_id is None or token is None:
            return None
        viewer = viewtoken.check(db, token, artifact_id)
        return None if viewer is None else (token, viewer)

    @app.get("/_db/doc")
    def db_doc(request: Request, path: str = "") -> Response:
        who = _db_viewer(request)
        if who is None:
            return _db_invalid()
        _token, viewer = who
        wait = viewlimits.hit_read(viewer.person, viewer.artifact_id)
        if wait:
            return _db_limited(wait)
        caller = dbrules.Caller(level=viewer.level, self_id=viewer.self_id)
        try:
            with db.connect() as conn:
                cursor = pagedb.snapshot_cursor(
                    conn, viewer.artifact_id, viewer.rules, caller
                )
                found = pagedb.get_at(
                    conn, viewer.rules, caller, viewer.artifact_id, path
                )
        except pagedb.BadOps:
            return _db_bad()
        if found is None:  # missing, or hidden: one answer
            return _db_json(
                200,
                {
                    "exists": False,
                    "path": path,
                    "cursor": cursor,
                    "rv": viewer.rules_version,
                },
            )
        return _db_json(
            200,
            {
                "exists": True,
                "path": found["path"],
                "version": found["version"],
                "data": found["data"],
                "cursor": cursor,
                "rv": viewer.rules_version,
            },
        )

    @app.get("/_db/query")
    def db_query(
        request: Request,
        c: str = "",
        where: str = "",
        order: str = "",
        limit: str = "",
    ) -> Response:
        who = _db_viewer(request)
        if who is None:
            return _db_invalid()
        _token, viewer = who
        wait = viewlimits.hit_read(viewer.person, viewer.artifact_id)
        if wait:
            return _db_limited(wait)
        try:
            filters = json.loads(where) if where else None
            n = int(limit) if limit else None
        except ValueError:
            return _db_bad()
        caller = dbrules.Caller(level=viewer.level, self_id=viewer.self_id)
        try:
            with db.connect() as conn:
                cursor = pagedb.snapshot_cursor(
                    conn, viewer.artifact_id, viewer.rules, caller
                )
                out = pagedb.query_at(
                    conn,
                    viewer.rules,
                    caller,
                    viewer.artifact_id,
                    c,
                    filters,
                    order or None,
                    n,
                )
        except (pagedb.BadOps, dbquery.QueryError):
            return _db_bad()
        return _db_json(
            200,
            {"items": out["items"], "cursor": cursor, "rv": viewer.rules_version},
        )

    @app.post("/_db/token")
    async def db_token(request: Request) -> Response:
        artifact_id = _artifact_id(request)
        raw = b""
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > 4096:
                return _db_bad()
        try:
            body = json.loads(raw)
        except ValueError:
            return _db_bad()
        if not isinstance(body, dict):
            return _db_bad()
        given = body.get("pass")
        if artifact_id is None or not isinstance(given, str):
            return _db_invalid()

        def spend_and_mint():
            spent = frame_pass.spend(db, given, artifact_id)
            if spent is not None and spent.link_ref:
                return viewtoken.mint_from_link_pass(db, spent)
            return viewtoken.mint_from_pass(db, spent)

        minted = await run_in_threadpool(spend_and_mint)
        if minted is None:
            return _db_invalid()
        return _db_json(
            200,
            {
                "token": minted.token,
                "expires_in": minted.expires_in,
                "level": minted.level,
                "write": minted.write,
            },
        )

    # THE HELD READ (live pages slice 2). Async so a held read costs a coroutine, not a pool
    # thread: the token is checked and every poll runs in the pool, the waiting is
    # `asyncio.sleep`. The answer NEVER carries `scanned_to` or any journal position but the
    # cursor of the last change the viewer may read, so a write the viewer may not read changes
    # nothing they can see, the deadline answer included (the same cursor, no changes).
    class _LinkGone(Exception):
        """A link's token is polled and its link is no longer live."""

    def _live_poll(
        viewer, cursor: int, scanned_from: int | None, gap_from: int | None = None
    ):
        caller = dbrules.Caller(level=viewer.level, self_id=viewer.self_id)
        with db.connect() as conn:
            # a link's viewer asks the link again on EVERY poll, on this connection, so a
            # withdrawn link ends the hold at its next look rather than at the next change
            if viewer.link_ref is not None and not links.level_now(
                conn, viewer.artifact_id, viewer.link_ref
            ):
                raise _LinkGone
            version = pagedb.rules_version(conn, viewer.artifact_id)
            changes = pagedb.changes_since(
                conn,
                viewer.artifact_id,
                viewer.rules,
                caller,
                cursor,
                scanned_from=scanned_from,
                gap_from=gap_from,
            )
        return version, changes

    def _db_reset(rules_version: int) -> JSONResponse:
        return _db_json(200, {"reset": True, "rv": rules_version})

    @app.get("/_db/live")
    async def db_live(
        request: Request,
        cursor: str = "0",
        wait: str = "25",
        rv: str = "",
    ) -> Response:
        who = await run_in_threadpool(_db_viewer, request)
        if who is None:
            return _db_invalid()
        token, viewer = who
        try:
            start = int(cursor)
            asked = float(wait)
            seen_rules = int(rv) if rv else None
            if start < 0 or not math.isfinite(asked):
                raise ValueError
            seconds = min(max(asked, 0.0), LIVE_MAX_WAIT)
        except ValueError:
            return _db_bad()
        # (person, page), not the token: one person's many tokens share one rate and one hold
        pkey = viewlimits.key(viewer.person, viewer.artifact_id)
        retry = viewlimits.hit_read(viewer.person, viewer.artifact_id)
        if retry:
            return _db_limited(retry)
        # The baseline is the rules version the token check read WITH the rules this read is
        # filtered by, never one read later: a `rv` the client holds that differs is a reset now.
        baseline = viewer.rules_version
        if seen_rules is not None and seen_rules != baseline:
            return _db_reset(baseline)
        held = viewlimits.try_hold(pkey, viewer.person)
        if held in (viewlimits.HOLD_TWICE, viewlimits.HOLD_PERSON):
            return _db_limited(1)
        # past the process cap: one look and an answer, which the shim then repeats (polling)
        holding = held == viewlimits.HOLD_OK
        try:
            deadline = time.monotonic() + (seconds if holding else 0.0)
            scanned: int | None = None
            gap: int | None = None
            while True:
                try:
                    version, changes = await run_in_threadpool(
                        _live_poll, viewer, start, scanned, gap
                    )
                except _LinkGone:
                    return _db_invalid()
                if changes.reset or version != baseline or changes.items:
                    # Something to say: the token is checked again first, and what is said is
                    # worked out with the fresh level and rules, so a reader who lost read or a
                    # revoked token gets the 401, never the change.
                    fresh = await run_in_threadpool(
                        viewtoken.check, db, token, viewer.artifact_id
                    )
                    if fresh is None:
                        return _db_invalid()
                    viewer = fresh
                    if fresh.rules_version != baseline:
                        return _db_reset(fresh.rules_version)
                    try:
                        version, changes = await run_in_threadpool(
                            _live_poll, viewer, start, scanned, gap
                        )
                    except _LinkGone:
                        return _db_invalid()
                    if changes.reset or version != baseline:
                        return _db_reset(viewer.rules_version)
                    if changes.items:
                        return _db_json(
                            200, {"changes": changes.items, "cursor": changes.cursor}
                        )
                scanned = changes.scanned_to
                gap = changes.gap_to
                if (
                    time.monotonic() >= deadline
                    or events.shutting_down()
                    or await request.is_disconnected()
                ):
                    return _db_json(200, {"changes": [], "cursor": start})
                await asyncio.sleep(LIVE_POLL_SECONDS)
                if events.shutting_down():
                    return _db_json(200, {"changes": [], "cursor": start})
        finally:
            if holding:
                viewlimits.release(pkey, viewer.person)

    @app.get("/")
    def bare(request: Request) -> Response:
        # The address an agent is handed (`Published.url`). Unframed, it is sent to the
        # gallery like any other unframed request; framed, it carries no token and so
        # opens nothing.
        return _serve(request, None)

    # A PAGE SHARED BY LINK (homelab-ij8.101, Jeremy's rulings): the latest
    # version, just the page, full screen -- a top-level document, so no
    # framed-only check. Still on the page's own origin, which holds no session
    # of his, and inert: no runtime, no questions, no viewer channel. Every
    # failure -- wrong token, withdrawn link, deleted page, no such page --
    # gets one answer, so a link cannot be probed for which pages exist.
    @app.get("/s/{token}/")
    def shared(request: Request, token: str) -> Response:
        artifact_id = _artifact_id(request)
        found = store.shared_page(db, artifact_id, token) if artifact_id else None
        if found is None:
            return PlainTextResponse(
                "This link isn't valid, or it has been withdrawn.",
                status_code=404,
                headers={**base_headers(), "cache-control": "no-store"},
            )
        origin = link_origin()
        if origin is not None:
            with db.connect() as conn:
                declared = pagedb.rules_in_force(conn, artifact_id) is not None
            if declared:
                # A page with a database follows live on the link host (slice 4): the token
                # moves to the fragment, which no server or log sees.
                return RedirectResponse(
                    f"{origin}/l/{artifact_id}#{token}",
                    status_code=303,
                    headers={
                        "cache-control": "no-store",
                        "referrer-policy": "no-referrer",
                    },
                )
        body, published_at = found
        # The anonymous link: a reader the page was served to (runcove-5t3oj.158.1).
        pageviews.record(db, artifact_id, pageviews.EXTERNAL, "")
        html = inject(stamp.apply(body, published_at), INERT_SHIM)
        return HTMLResponse(
            html,
            headers={**headers_for(False), "x-robots-tag": "noindex, nofollow"},
        )

    # SHARED WITH ONE PERSON BY EMAIL (homelab-ij8.16, Jeremy's (1a)). Their
    # personal link opens the page once this device has been confirmed with a
    # one-time code sent to their inbox; until then it shows the confirm step.
    # Every failure -- wrong link, withdrawn, page deleted -- is the same 404.
    _GONE = "This link isn't valid, or it has been withdrawn."

    def _gone() -> Response:
        return PlainTextResponse(
            _GONE,
            status_code=404,
            headers={**base_headers(), "cache-control": "no-store"},
        )

    def _small_page(title: str, inner: str, status: int = 200) -> HTMLResponse:
        body = (
            "<!doctype html><html lang=en><meta charset=utf-8>"
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{_html.escape(title)}</title>"
            "<style>body{font:16px/1.5 system-ui,sans-serif;max-width:32rem;margin:3rem auto;"
            "padding:0 1rem;color:#1f1f1f}input,button{font:inherit;padding:.55rem .7rem;"
            "border-radius:8px;border:1px solid #bbb}button{cursor:pointer;background:#1f1f1f;"
            "color:#fff;border-color:#1f1f1f}.err{color:#b42318}.muted{opacity:.7}</style>"
            f"{inner}</html>"
        )
        return HTMLResponse(
            body,
            status_code=status,
            headers={
                "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; "
                "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
                "referrer-policy": "no-referrer",
                "x-content-type-options": "nosniff",
                "cache-control": "no-store",
                "x-robots-tag": "noindex, nofollow",
            },
        )

    def _title(artifact_id: str) -> str:
        with db.connect() as conn:
            row = conn.execute(
                "select title from artifact where id = %s", (artifact_id,)
            ).fetchone()
        return row[0] if row else "a page"

    def _confirm_page(
        token: str, share, note: str = "", sent: bool = False
    ) -> HTMLResponse:
        title = _title(share.artifact_id)
        where = _html.escape(email_share.mask(share.email))
        err = f'<p class="err">{_html.escape(note)}</p>' if note else ""
        if sent:
            inner = (
                f"<h1>Enter your code</h1><p>We sent a six-digit code to {where}. "
                f"It works for {email_share.CODE_MINUTES} minutes.</p>{err}"
                f'<form method="post" action="/e/{_html.escape(token)}/verify">'
                '<input name="code" inputmode="numeric" autocomplete="one-time-code" '
                'maxlength="6" required autofocus> <button type="submit">Open the page</button>'
                "</form>"
                f'<form method="post" action="/e/{_html.escape(token)}/code">'
                '<p class="muted">No code? <button type="submit">Send another</button></p></form>'
            )
        else:
            inner = (
                f"<h1>{_html.escape(title)}</h1><p>"
                + textvars.render("{{Owner_name}} shared this page with ")
                + f"{where}. "
                "To open it on this device, confirm it's you: we'll email a code to that "
                f"address.</p>{err}"
                f'<form method="post" action="/e/{_html.escape(token)}/code">'
                '<button type="submit">Email me a code</button></form>'
            )
        return _small_page(title, inner)

    def _cookie_name(share) -> str:
        return f"artifacts_share_{share.id}"

    @app.get("/e/{token}/")
    def emailed(request: Request, token: str) -> Response:
        artifact_id = _artifact_id(request)
        share = email_share.find(db, artifact_id, token) if artifact_id else None
        if share is None:
            return _gone()
        if not email_share.device_ok(
            db, share, request.cookies.get(_cookie_name(share))
        ):
            return _confirm_page(token, share)
        found = store.shared_page_body(db, artifact_id)
        if found is None:
            return _gone()
        body, published_at = found
        email_share.record_open(db, share)
        html = inject(stamp.apply(body, published_at), INERT_SHIM)
        return HTMLResponse(
            html, headers={**headers_for(False), "x-robots-tag": "noindex, nofollow"}
        )

    @app.post("/e/{token}/code")
    def emailed_code(request: Request, token: str) -> Response:
        artifact_id = _artifact_id(request)
        share = email_share.find(db, artifact_id, token) if artifact_id else None
        if share is None:
            return _gone()
        try:
            code = email_share.new_code(db, share)
        except email_share.Refused as refused:
            return _confirm_page(token, share, note=str(refused))
        try:
            mail.send(
                share.email,
                f"Your code for \u201c{_title(share.artifact_id)}\u201d",
                f"Your code is {code}. It works for {email_share.CODE_MINUTES} minutes.\n\n"
                "If you did not ask for it, you can ignore this email.",
            )
        except mail.MailFailed:
            return _confirm_page(
                token,
                share,
                note="The code could not be sent just now. Try again shortly.",
            )
        return _confirm_page(token, share, sent=True)

    @app.post("/e/{token}/verify")
    def emailed_verify(request: Request, token: str, code: str = Form("")) -> Response:
        artifact_id = _artifact_id(request)
        share = email_share.find(db, artifact_id, token) if artifact_id else None
        if share is None:
            return _gone()
        cookie = email_share.check_code(db, share, code)
        if cookie is None:
            return _confirm_page(
                token,
                share,
                sent=True,
                note="That code didn't work. Check it, or send another.",
            )
        response = RedirectResponse(f"/e/{token}/", status_code=303)
        response.set_cookie(
            _cookie_name(share),
            cookie,
            max_age=email_share.DEVICE_DAYS * 24 * 3600,
            path=f"/e/{token}/",
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return response

    # The only way in to a page body (homelab-ij8.101). Which version the pass
    # reads is part of the pass, so there is no version path for a caller to
    # choose: the gallery decided that when it minted it.
    @app.get("/p/{token}/")
    def framed(request: Request, token: str) -> Response:
        return _serve(request, token)

    return app
