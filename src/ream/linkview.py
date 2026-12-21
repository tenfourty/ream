"""The link host's app: a live page opened through a share link or a contributor link (live pages
slice 4; docs/agent/specs/2026-12-21-live-pages-slice4-design.md, sections 1 and 4).

`REAM_LINK_HOST` names a host that serves ONLY this app. Like `internal_port.py` it holds no
gallery, API, content or MCP app: an allow-list of routes and a 404 for everything else, so the
host that carries a bearer link in its address never holds a session or a key. The router
(`app.create_app`) sends the host here before it considers a content host.

* `GET /l/{id}`: a constant page. The token is in the address's fragment, which never reaches
  a server; the page holds no secret and its only script is `/l.js`.
* `GET /l.js`: reads the fragment and clears it, asks `/l/{id}/pass` for a pass (the token goes
  in the `X-Ream-Link` header, never a URL), creates the page's iframe itself, renews the frame's
  view token and, for a contributor link, relays its writes.
* `POST /l/{id}/pass`: the pass. Every failure is the same 404.
* `POST /l/{id}/db/batch`: a contributor link's write (`batch`, below).

The link is the credential, so nothing here sets or reads a cookie."""

from __future__ import annotations

import hmac
import json
import re
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from starlette.concurrency import run_in_threadpool

from ream import (
    dbrules,
    frame_pass,
    hosts,
    idempotency,
    links,
    pagedb,
    pageviews,
    ratelimit,
    viewlimits,
)
from ream.db import Database
from ream.store import content_base, content_domain, content_scheme

_ID = re.compile(r"[a-z2-7]{26}")
_TOKEN_MAX = 128
BODY_MAX = 128 * 1024  # the same cap as the gallery relay (`gallery.DB_WRITE_BODY_MAX`)

_COMMON = {
    "cache-control": "no-store",
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
    "x-robots-tag": "noindex, nofollow",
}

_PAGE = (
    "<!doctype html><html lang=en><meta charset=utf-8>"
    '<meta name=viewport content="width=device-width, initial-scale=1">'
    '<meta name=robots content="noindex"><meta name=referrer content="no-referrer">'
    "<title>Live page</title><body>"
    '<script src="/l.js"></script></html>'
)

# The one script. Every number and string the server decides is in the pass answer; nothing here
# is built from the address except the page id, matched against the id alphabet.
LINK_JS = r"""(function(){
"use strict";
var m=/^\/l\/([a-z2-7]{26})\/?$/.exec(location.pathname);
var TOKEN_RE=/^[A-Za-z0-9_-]{16,128}$/;
var token=location.hash.slice(1);
try{history.replaceState(null,"",location.pathname)}catch(e){}
// The token survives a reload in this origin's sessionStorage, keyed by page id: stored only after
// a pass succeeded, dropped on any 404, never written back to the address, never a persistent store.
var skey=m?"ream-link:"+m[1]:"";
function stored(){try{var v=window.sessionStorage.getItem(skey);return TOKEN_RE.test(v||"")?v:""}catch(e){return ""}}
function keep(){try{window.sessionStorage.setItem(skey,token)}catch(e){}}
function forget(){try{window.sessionStorage.removeItem(skey)}catch(e){}}
if(m&&!TOKEN_RE.test(token))token=stored();
var b=document.body;b.style.margin="0";b.style.font="16px/1.5 system-ui,sans-serif";
function say(t){var p=document.createElement("p");p.textContent=t;p.style.margin="3rem auto";
  p.style.maxWidth="32rem";p.style.padding="0 1rem";b.textContent="";b.appendChild(p)}
if(!m||!TOKEN_RE.test(token)){say("This link isn't valid, or it has been withdrawn.");return}
var id=m[1],iframe=null,origin="",level="view",busy=false,times=[],relays=0,reframes=0;
// `renewing` tells the server this is not a new page load, so it counts no view.
function ask(renewing){
  var h={"X-Ream-Link":token};if(renewing)h["X-Ream-Renew"]="1";
  return window.fetch("/l/"+id+"/pass",{method:"POST",credentials:"omit",cache:"no-store",
    referrerPolicy:"no-referrer",headers:h})
    .then(function(r){if(r.status===404)forget();else if(r.ok)keep();return r.ok?r.json():null})
    .catch(function(){return null});
}
function frame(d){
  if(!d||typeof d.frame!=="string")return false;
  var u;try{u=new URL(d.frame)}catch(e){return false}
  origin=u.origin;level=d.level;
  if(!iframe){
    iframe=document.createElement("iframe");
    iframe.setAttribute("sandbox","allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox");
    iframe.setAttribute("referrerpolicy","no-referrer");
    iframe.setAttribute("title","Live page");
    iframe.style.cssText="border:0;width:100%;height:100vh;display:block";
    b.textContent="";b.appendChild(iframe);
  }
  iframe.src=d.frame;return true;
}
// The frame asks for a fresh pass to renew its view token: at most 3 a minute, one at a time.
function renew(){
  if(busy)return;var now=Date.now();
  times=times.filter(function(t){return now-t<60000});if(times.length>=3)return;
  times.push(now);busy=true;
  ask(true).then(function(d){
    if(d&&typeof d.pass==="string"&&iframe&&iframe.contentWindow){
      reframes=0;
      iframe.contentWindow.postMessage({type:"artifact-view-pass",pass:d.pass},origin);
    }
  }).then(function(){busy=false});
}
// A pass the frame could not spend (it ran out, or the link is gone): ask again. The count only
// stops a tight loop, as the gallery's `renewals` does: a frame that loads (`artifact-state`) or a
// renewal that works resets it.
function reframe(){
  if(++reframes>3)return;
  ask(true).then(function(d){if(!frame(d)&&iframe)say("This link isn't valid, or it has been withdrawn.")});
}
// A contributor link's write: the same checks as the gallery's relay, and only this page's own
// `/db/batch` is ever fetched. A share link answers 403 here and never reaches the network.
function write(data){
  if(typeof data.id!=="string"||data.id.length>32||!Array.isArray(data.ops))return;
  if(typeof data.key!=="string"||!/^[A-Za-z0-9_-]{8,64}$/.test(data.key))return;
  var win=iframe.contentWindow,rid=data.id,body;
  function back(status,v){try{win.postMessage({type:"artifact-db-result",id:rid,status:status,body:v},origin)}catch(e){}}
  if(level!=="interact"){back(403,{code:"forbidden"});return}
  if(relays>=32){back(429,{code:"resource_exhausted"});return}
  try{body=JSON.stringify({ops:data.ops})}catch(e){return}
  relays++;
  window.fetch("/l/"+id+"/db/batch",{method:"POST",credentials:"omit",referrerPolicy:"no-referrer",
    headers:{"Content-Type":"application/json","Idempotency-Key":data.key,"X-Ream-Link":token},body:body})
    .then(function(r){if(r.status===404)forget();return r.json().catch(function(){return null}).then(function(v){back(r.status,v)})})
    .catch(function(){back(0,null)})
    .then(function(){relays--});
}
window.addEventListener("message",function(e){
  try{
    if(!iframe||e.source!==iframe.contentWindow||e.origin!==origin)return;
    var d=e.data;if(!d||typeof d!=="object")return;
    if(d.type==="artifact-state")reframes=0;
    else if(d.type==="artifact-view-renew")renew();
    else if(d.type==="artifact-expired")reframe();
    else if(d.type==="artifact-db-write")write(d);
  }catch(x){}
});
ask().then(function(d){if(!frame(d))say("This link isn't valid, or it has been withdrawn.")});
})();
"""


def _page_headers(artifact_id: str) -> dict[str, str]:
    frame_src = f"{content_scheme()}://{artifact_id}.{content_domain()}"
    return {
        **_COMMON,
        # The frame's sandbox allows popups that escape it; without this a popup keeps
        # `window.opener` and could run `opener.top.location = ...`, navigating this screen away
        # (the gallery's `cross-origin-opener-policy`, gallery.py). A link the page opens still
        # opens; it just has no opener.
        "cross-origin-opener-policy": "same-origin",
        "content-security-policy": (
            "default-src 'none'; script-src 'self'; connect-src 'self'; "
            f"frame-src {frame_src}; base-uri 'none'; form-action 'none'; "
            "frame-ancestors 'none'"
        ),
    }


def link_origin() -> str:
    return hosts.link_origin() or ""


def _client(request: Request) -> str:
    peer = request.client.host if request.client else None
    return ratelimit.client_address(request.headers, peer)


def _failed(client: str) -> JSONResponse:
    """A failed credential check. Only failures are limited: a valid link is checked first and is
    never refused for its address's failures, so one guesser behind a shared address (a room's NAT,
    or every client when no trusted IP header is set) cannot lock out the links that work. Past
    the limit a failure answers 429 instead of the 404, which slows guessing."""
    blocked = _too_many_failures(client)
    if blocked is not None:
        return blocked
    viewlimits.note_failed(client)
    return _gone()


def _too_many_failures(client: str) -> JSONResponse | None:
    """429 for a client address that has failed too many credential checks this minute."""
    wait = viewlimits.failed_wait(client)
    if not wait:
        return None
    return JSONResponse(
        {"code": "resource_exhausted"},
        status_code=429,
        headers={**_COMMON, "retry-after": str(int(wait) + 1)},
    )


def _gone() -> JSONResponse:
    """The one answer to every refused link call."""
    return JSONResponse({"code": "not_found"}, status_code=404, headers=_COMMON)


def link_ref_for(conn, artifact_id: str, token: str | None) -> str | None:
    """The `link_ref` a presented token stands for on this page, or None: a contributor link's
    token matches `page_link.token_sha256`, a share token the page's current `artifact_share`
    token. Liveness is `links.level_now`'s, asked separately."""
    if not token or len(token) > _TOKEN_MAX or not _ID.fullmatch(artifact_id):
        return None
    row = conn.execute(
        "select id from page_link where artifact_id = %s and token_sha256 = %s",
        (artifact_id, links.token_hash(token)),
    ).fetchone()
    if row:
        return f"link:{row[0]}"
    row = conn.execute(
        "select token from artifact_share where artifact_id = %s", (artifact_id,)
    ).fetchone()
    if row and hmac.compare_digest(row[0].encode(), token.encode()):
        return links.share_ref(row[0])
    return None


def create_link_app(db: Database) -> FastAPI:
    app = FastAPI(
        docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False
    )

    from ream import app as core  # at call time: `ream.app` imports this module

    core._refuse_unstorable_text(app)
    core._scrub_validation_errors(app)
    core._refuse_busy_scans(app)

    @app.middleware("http")
    async def _headers(request: Request, call_next):
        response = await call_next(request)
        for key, value in _COMMON.items():
            response.headers.setdefault(key, value)
        return response

    @app.get("/l.js")
    def script() -> Response:
        return Response(LINK_JS, media_type="text/javascript", headers={**_COMMON})

    @app.get("/l/{artifact_id}")
    def page(artifact_id: str) -> Response:
        if not _ID.fullmatch(artifact_id):
            return PlainTextResponse("not found", status_code=404, headers=_COMMON)
        return Response(
            _PAGE, media_type="text/html", headers=_page_headers(artifact_id)
        )

    @app.post("/l/{artifact_id}/pass")
    def pass_(artifact_id: str, request: Request) -> Response:
        token = request.headers.get("x-ream-link")
        with db.connect() as conn:
            ref = link_ref_for(conn, artifact_id, token)
            level = links.level_now(conn, artifact_id, ref)
        if ref is None or level is None:
            return _failed(_client(request))
        principal = links.principal(ref)
        wait = viewlimits.hit_pass(principal, artifact_id)
        if wait:
            return JSONResponse(
                {"code": "resource_exhausted"},
                status_code=429,
                headers={**_COMMON, "retry-after": str(int(wait) + 1)},
            )
        minted = frame_pass.mint(db, artifact_id, link_ref=ref)
        # a renewal or a re-pointed frame is the same page load: only the first pass is a view
        if request.headers.get("x-ream-renew") != "1":
            pageviews.record(db, artifact_id, pageviews.EXTERNAL, "")
        return JSONResponse(
            {
                "frame": f"{content_base(artifact_id)}/p/{minted}/",
                "pass": minted,
                "level": level,
            },
            headers=_COMMON,
        )

    @app.post("/l/{artifact_id}/db/batch")
    async def batch(artifact_id: str, request: Request) -> Response:
        """A contributor link's batch of writes (design section 4). The credential is the
        `X-Ream-Link` header: the custom header forces a preflight this host never answers, and
        `Origin` must be the link origin as well. No cookie is read, and `Authorization` never."""
        if request.headers.get("origin") != link_origin():
            return _gone()
        # the credential first (header), then the body: a bad token reads nothing
        credential = await run_in_threadpool(
            _credential, artifact_id, request.headers.get("x-ream-link")
        )
        if credential is None:
            return _failed(_client(request))
        ref, level = credential
        is_json = (
            request.headers.get("content-type", "")
            .lower()
            .startswith("application/json")
        )
        if not is_json:
            return JSONResponse(
                {"code": "unsupported_media_type"}, 415, headers=_COMMON
            )
        declared = request.headers.get("content-length")
        if declared is not None and not declared.isdigit():
            return JSONResponse({"code": "bad_request"}, 400, headers=_COMMON)
        if declared is not None and int(declared) > BODY_MAX:
            return JSONResponse({"code": "too_large"}, 413, headers=_COMMON)
        # Counted as it arrives, so a chunked body with no Content-Length stops at the cap.
        chunks: list[bytes] = []
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > BODY_MAX:
                return JSONResponse({"code": "too_large"}, 413, headers=_COMMON)
            chunks.append(chunk)
        raw = b"".join(chunks)
        return await run_in_threadpool(
            _write,
            artifact_id,
            ref,
            level,
            raw,
            request.headers.get("idempotency-key"),
        )

    def _credential(artifact_id: str, token: str | None) -> tuple[str, str] | None:
        """(ref, level) of a live CONTRIBUTOR link's token, else None. A share token is `share:`,
        which never writes: the same answer as an unknown one."""
        with db.connect() as conn:
            ref = link_ref_for(conn, artifact_id, token)
            level = (
                links.level_now(conn, artifact_id, ref)
                if ref and ref.startswith("link:")
                else None
            )
        if ref is None or level != dbrules.link_level("contributor"):
            return None
        return ref, level

    def _write(
        artifact_id: str, ref: str, level: str, raw: bytes, key: str | None
    ) -> Response:
        link_id = ref.removeprefix("link:")
        caller = dbrules.Caller("interact", self_id=None)
        try:
            payload = json.loads(raw)
        except (ValueError, RecursionError):  # a deeply nested body is a bad one
            payload = None
        try:
            if not isinstance(payload, dict) or set(payload) - {"ops"}:
                raise pagedb.BadOps(None, "a body is {ops}")
            ops = pagedb.check_ops(payload.get("ops"), limits=pagedb.READER)
            wait = viewlimits.take_link_write(
                links.principal(ref), artifact_id, len(raw)
            )
            if wait:
                return JSONResponse(
                    {"code": "resource_exhausted"},
                    429,
                    headers={**_COMMON, "retry-after": str(int(wait) + 1)},
                )
            with db.connect() as conn:
                rules, _ = pagedb.gate_level(conn, artifact_id, level, None)
            prepared = pagedb.prepare_at(rules, caller, ops, limits=pagedb.READER)
            writer = f"link:{link_id}"
            pagedb.scan_writes(prepared, agent=writer, artifact_id=artifact_id)

            def gate(conn):
                # Under the page's lock: a withdrawal that committed first refuses the write.
                now = links.level_now(conn, artifact_id, ref)
                if now != level:
                    raise pagedb.NotFound()
                return pagedb.gate_level(conn, artifact_id, now, None)[0], caller

            emissions: list = []

            def work(conn):
                out = pagedb.apply_at(
                    db,
                    conn,
                    artifact_id,
                    ops,
                    gate=gate,
                    writer=writer,
                    limits=pagedb.READER,
                    emissions=emissions,
                )
                # in the same transaction as the write
                conn.execute(
                    "update page_link set writes = writes + 1,"
                    " docs_written = docs_written + %s, last_write_at = %s"
                    " where id = %s and artifact_id = %s",
                    (len(ops), datetime.now(UTC), link_id, artifact_id),
                )
                return 200, out

            def action(conn):
                if conn is not None:
                    return work(conn)
                with db.connect() as own, own.transaction():
                    return work(own)

            answer = idempotency.run(
                db,
                writer,
                f"link-db-batch:{artifact_id}",
                key,
                {"ops": payload.get("ops")},
                action,
            )
        except pagedb.NotFound:
            return _gone()
        except pagedb.PageDbError as exc:
            refused = pagedb.refusal(exc)
            if refused is None:
                raise
            return JSONResponse(refused[1], refused[0], headers=_COMMON)
        for emission in emissions:
            emission.fire()
        for name, value in _COMMON.items():
            answer.headers[name] = value
        return answer

    return app
