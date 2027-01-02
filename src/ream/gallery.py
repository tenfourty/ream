"""Jeremy's view: a list of published pages and a detail page that frames each one, and
now the one place on that detail page he can act rather than just look: a plain
server-rendered form per open or answered decision.

No template engine: a handful of fields do not need Jinja, so every interpolation goes
through `escape()` explicitly. If this grows past a few fields, introducing Jinja with
`autoescape=True` is a contained change -- do that rather than adding yet another
hand-escaped field.

No in-app identity check: Authelia gates this host at the ingress. `/api/v1` does not
special-case a `Remote-User` header either -- it simply ignores one, since identity
there comes only from the verified key. Nothing in this module reads it either, which is
exactly why answering a decision takes `by=person.id` from `people.current` (see `answer_decision` below)
rather than trusting any identity header: Authelia admits exactly one subject to this
host, but nothing here proves the ingress strips an inbound copy of such a header before
a request reaches this app, so the one subject it ever admits is named outright instead
of read from something a request could forge.
"""

import difflib
import functools
import gzip
import hashlib
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, NamedTuple
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from markupsafe import escape
from starlette.concurrency import run_in_threadpool

from ream import (
    access,
    agents,
    changestrip,
    comments,
    connect,
    dbrules,
    decisions,
    design,
    email_share,
    events,
    folders,
    forms_ui,
    frame_pass,
    history,
    holds,
    hosts,
    hubpage,
    icons,
    idempotency,
    image_store,
    images,
    inbox,
    keys,
    links,
    listening,
    logo,
    mail,
    mcp_apps,
    oauth,
    packing,
    pagedb,
    pagediff,
    pagetheme,
    pageviews,
    partchanges,
    partner,
    pdfs,
    people,
    readside,
    rename,
    renderwire,
    settings,
    signin,
    sinks,
    stamp,
    store,
    textvars,
    theme,
    thumbs,
    viewlimits,
    walltile,
)
from ream import text as text_module
from ream.content import _script_json
from ream.db import Database, in_list
from ream.store import (
    content_domain,
    content_scheme,
    content_url,
    gallery_origin,
)

# Mirrors api.py's own wording for the identical fault: the scanner broke, the
# content did not -- 503, not 422, so Jeremy is not left resubmitting a note that was
# never the problem.
_SCAN_FAILED_DETAIL = (
    "the secret scanner failed -- this is a fault on our side, not yours. "
    "Nothing was saved. Tell the operator."
)


# How long the gallery will hold a "has this page changed" read, and how many
# it will hold at once. Twenty-five seconds sits under every proxy timeout in
# front of this service and under the browser's own patience; sixteen is the
# same bound the agent-facing waiter uses, and one person's open tabs will
# never approach it. Past it, the read answers immediately -- which is
# ordinary polling, and correct, just chattier.
_MAX_WATCH_SECONDS = 25.0
_MAX_WATCHERS = 16
_watchers = threading.BoundedSemaphore(_MAX_WATCHERS)
# A reader's write batch: the body is read only up to this (live pages slice 3).
DB_WRITE_BODY_MAX = 128 * 1024


def gallery_headers() -> dict[str, str]:
    """Built per call, because the content domain is read from the environment
    at call time (store.content_domain())."""
    return {
        "content-security-policy": (
            "default-src 'none'; style-src 'self' 'unsafe-inline'; "
            # Pictures on a comment are shown from the page's own content origin
            # (one host per page), never from here: this origin holds his session.
            f"img-src 'self' {content_scheme()}://*.{content_domain()}; "
            # script-src is 'self' ONLY -- no 'unsafe-inline', no CDN. gallery.js is
            # the one file this loads, served by this same router; the viewer script
            # moves and sizes the decisions block, it never becomes the thing that
            # submits one (the plain <form method="post"> below still does that on
            # its own, scripts on or off).
            "script-src 'self'; "
            # frame-src is the content domain only. `https:` would let any bug
            # that reaches this attribute frame anything on the internet,
            # inside the one page that IS logged in.
            f"frame-src {content_scheme()}://*.{content_domain()}; frame-ancestors 'none'; "
            # connect-src 'self' and nothing else: gallery.js asks THIS origin
            # whether the page in front of him has been republished
            # (homelab-ij8.74). It is the narrowest thing that lets the wall
            # notice, and it can reach nowhere but here.
            "connect-src 'self'; "
            "base-uri 'none'; form-action 'self'"
        ),
        "referrer-policy": "no-referrer",
        "x-content-type-options": "nosniff",
        # The sandboxed iframe below has no allow-top-navigation*, but it DOES
        # carry allow-popups-to-escape-sandbox (needed for a page to open a
        # normal, unsandboxed link) -- a popup it opens is no longer sandboxed
        # at all, and without this header that popup keeps a `window.opener`
        # back to THIS tab, letting it run `opener.top.location = "..."` and
        # navigate Jeremy's signed-in gallery out from under him even though
        # the iframe itself could never do that directly. COOP same-origin
        # severs that opener link (a cross-origin popup's `window.opener` is
        # null), which is what actually closes the gap the sandbox leaves
        # open -- without it, allow-popups-to-escape-sandbox would undo the
        # no-top-navigation restriction just by one extra hop.
        "cross-origin-opener-policy": "same-origin",
    }


def _saveable_headers() -> dict[str, str]:
    """`gallery_headers` for a page's own address, which a phone may save: its manifest from this
    origin, and its icon as `data:` (a picture cannot send anything anywhere)."""
    headers = gallery_headers()
    policy = headers["content-security-policy"]
    headers["content-security-policy"] = (
        policy.replace("img-src 'self' ", "img-src 'self' data: ", 1)
        + "; manifest-src 'self'"
    )
    return headers


# The gallery's own look. It carries the SAME token names as the page design
# system in src/ream/templates/_shared.css, so the chrome and the
# page it frames read as one document rather than two products -- Jeremy, 19 Sep
# 2026, on the first framed board: "page is ugly ... I don't see why questions are
# in the header and not on the page". Inline because the gallery CSP allows
# style-src 'self' 'unsafe-inline'; serving it as a file from 'self' is the next
# step (it is the same stylesheet an agent's page will be able to link). Every colour,
# font stack, recurring size and recurring spacing is a name from design.py, whose
# `:root` block the stylesheet starts from: a rule says var(--name), never the value.
_RULES = """
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--paper);color:var(--ink);
     font:16px/1.55 var(--sans)}
a{color:var(--accent-ink)}
/* 62rem, not 60. The CONTENT box wants to be 960px -- the reference's column
   exactly, 3 x 304 + 2 x 24 -- and `box-sizing:border-box` means max-width
   includes the 1rem padding either side. At 60rem the usable column was 928
   and every card came out 293 instead of 304. Measured by rendering this wall
   beside the reference at the same width; it reads as correct in the
   stylesheet and is out by eleven pixels a card.
   48px above the title is measured off it too -- the old 1rem put the heading
   hard against the top of the window and made the whole page feel cramped
   before a single card had been read. */
.wrap{max-width:62rem;margin:0 auto;padding:3rem var(--space-10) 3.5rem}
main{display:block}
@media (max-width:40rem){.wrap{padding-top:1.5rem}}
/* No rule under the title. Measured: the reference's header is a 48px row with
   no border beneath it -- the wall's own top edge is the separation, and a rule
   as well is one line too many on a page that is mostly cards. */
.bar{display:flex;align-items:center;gap:var(--space-7);flex-wrap:wrap;
     min-height:48px;padding:0;margin:0}
/* An ARTIFACT page's bar: across the window, white, pinned to the top, and no
   rule under it -- the white against the page colour is the separation, which
   is what the reference does and is one line fewer. Measured at 1240x48 with
   `padding: 0 12px 0 46px`. The page below it keeps its own column, because
   the pages this service frames are written for about 52rem and a full-width
   frame would stretch every one of them. */
.bar.bleed{position:sticky;top:0;z-index:40;background:var(--card);
  padding:0 var(--space-75);margin:0 0 1.25rem;min-height:48px;flex-wrap:nowrap;
  box-shadow:0 1px 0 var(--line)}
.bar .acts{display:flex;align-items:center;gap:.25rem;margin-left:auto}
.bar .acts + .profile{margin-left:0}
.sharebtn,.fsbtn{display:inline-flex;align-items:center;gap:var(--space-3);height:1.75rem;
  padding:0 var(--space-5);border:0;border-radius:.45rem;background:transparent;
  color:var(--muted);text-decoration:none;font:inherit;font-size:var(--text-sm);
  cursor:pointer}
.sharebtn:hover,.fsbtn:hover{background:var(--chip-hover);color:var(--ink)}
.fsbtn[hidden]{display:none}
.acts .mi{width:1rem;height:1rem;opacity:1}
@media (max-width:34rem){.sharebtn span{display:none}}
/* The PAGE view only (the wall and the lists keep .wrap as it was): the agent's
   page is flush under the bar at the window's full width, like claude.ai. The
   questions and the settled history keep a centred 52rem column, because they
   are prose and a full-width sentence is unreadable. */
.bar.bleed.flush{margin-bottom:0}
.wrap.full{max-width:none;margin:0;padding:0 0 3.5rem}
.col{max-width:52rem;margin:0 auto;padding:0 1rem}
.col.top{padding-top:1.25rem}
.full .sheet{border:0;border-radius:0;box-shadow:none}
.sheet:fullscreen iframe{height:100vh !important}
.bar.bleed h1{font:500 var(--text-md)/1.25rem var(--sans-system)}
/* 14px, not the reference's 13: every other control in this interface is 14,
   and a single 13 would be the only one. */
.bar.bleed .menu > summary{font-size:var(--text-md)}
/* On an artifact page this is a plain 28x28 icon button, as in the reference:
   a bordered pill beside a 14px title was the heaviest thing in a bar whose
   whole job is to stay out of the way. It keeps the label on the gallery
   index, where there is room and no title menu competing with it. */
.bar a.home{color:var(--ink);text-decoration:none;display:inline-flex;
  align-items:center;gap:var(--space-4);border:1px solid var(--line);background:var(--card);
  border-radius:999px;padding:.22rem .66rem;font-size:.8rem;white-space:nowrap}
.bar a.home:hover{border-color:var(--accent)}
.bar.bleed a.home{width:28px;height:28px;padding:0;justify-content:center;
  border:0;border-radius:7px;background:transparent;color:var(--muted)}
.bar.bleed a.home:hover{background:var(--chip);color:var(--ink)}
.bar.bleed a.home svg{width:1rem;height:1rem}
.bar a.home svg{width:.9em;height:.9em;fill:currentColor}
/* The Ream mark (logo.py). It is the way back where there is one, and sits beside the
   title on the wall, where there is none and the large drawing has room to read. */
.mark{display:block;flex:none}
.mark-lg{width:2rem;height:2rem}
.bar a.home svg.mark-sm{width:1.3em;height:1.3em}
.bar.bleed a.home svg.mark-sm{width:1.25rem;height:1.25rem}
/* 24px/32px at weight 500, measured off the reference's own h1. This was a
   clamp running up to 3.1rem, which on a page of 14px cards read as a magazine
   masthead over a filing cabinet. */
.bar h1{font:500 1.5rem/2rem var(--display);margin:0;letter-spacing:-.01em;
  flex:1 1 12rem}
.bar .meta{display:flex;align-items:center;gap:var(--space-6);margin-left:auto;
  font:var(--text-sm)/1.25rem var(--sans-system);
  color:var(--muted);white-space:nowrap}
/* What is waiting on him leads the header, and it is a link: one tap and he is
   at the first page asking. The only coloured thing in the bar, because on a
   wall whose whole purpose is decisions it is the only thing there that is
   about him rather than about the service. */
.bar .waiting{display:inline-flex;align-items:center;gap:var(--space-35);
  text-decoration:none;font-weight:600;color:var(--on-now);
  background:var(--now-solid);border-radius:999px;
  padding:var(--space-2) var(--space-6) var(--space-2) .62rem}
.bar .waiting::after{content:"→";font-weight:400}
.bar .waiting:hover{filter:brightness(.94)}
/* Landing on the tile should not put it under the top edge of the window. */

/* asks */
.asks{margin:0 0 1.3rem}
.asks h2{font:600 .74rem/1.4 var(--mono);letter-spacing:.14em;text-transform:uppercase;
  color:var(--accent);margin:0 0 .55rem}
.ask{background:var(--card);border:1px solid var(--line);border-left:3px solid var(--now);
  border-radius:.7rem;padding:.95rem 1.1rem;margin:0 0 var(--space-6);box-shadow:var(--shadow)}
.ask .q{margin:0 0 var(--space-75);font-size:1.04rem;font-weight:600}
.ask form{margin:0;display:flex;flex-wrap:wrap;gap:var(--space-45);align-items:center}
.ask button{font:inherit;font-size:.92rem;cursor:pointer;border-radius:.45rem;
  padding:.44rem .8rem;border:1px solid var(--line);background:transparent;color:var(--ink);
  text-align:left}
.ask button:hover{border-color:var(--accent);color:var(--accent-ink)}
/* AN OPTION IS MARKED, THEN SENT (25 Dec 2026): a press on one sends nothing, so there is
   time for a remark. Real radio buttons, so it all works with scripts off. */
.ask form.choose{display:block}
.opts{display:grid;gap:var(--space-45)}
.opt{display:flex;gap:var(--space-5);align-items:baseline;cursor:pointer;font-size:.92rem;
  padding:var(--space-5) var(--space-6);border:1px solid var(--line);border-radius:.45rem}
.opt > span{flex:1;min-width:0}
.opt input{margin:0;flex:none;accent-color:var(--accent);color-scheme:light dark;
  transform:translateY(.1em)}
.opt.chosen input{accent-color:var(--on-chosen)}
.opt:hover{border-color:var(--accent)}
.opt:has(input:checked){border-color:var(--accent);background:var(--accent-soft);
  box-shadow:inset 0 0 0 1px var(--accent)}
.opt:has(input:focus-visible){outline:2px solid var(--accent);outline-offset:2px}
.opt input:focus-visible{outline:none}
/* RECOMMENDED is a word, never a tint: tinted is what MARKED looks like. CHOSEN is the
   answer that was sent, and outranks both: solid. Jeremy once read a filled button as his
   selection -- "better but I can't change selection", 19 Sep. */
.opt.chosen,.opt.chosen:has(input:checked){background:var(--accent);
  border-color:var(--accent);color:var(--on-chosen);font-weight:600}
/* Sent: the options as a record. */
.opts.sent{margin:0 var(--space-35) var(--space-6)}
.opts.sent .opt{cursor:default}
.opts.sent .opt:not(.chosen){color:var(--muted)}
.opts.sent .opt:not(.chosen):hover{border-color:var(--line)}
/* Send stays in sight on a phone while the options scroll. */
.sendrow{display:flex;gap:var(--space-45);position:sticky;bottom:0;background:var(--card);
  padding:var(--space-6) 0 0}
.ask button.send{border-color:var(--accent);background:var(--accent);color:var(--on-accent);
  font-weight:500}
.ask button.send:hover{color:var(--on-accent);filter:brightness(.94)}
.ask button.send:disabled{opacity:.5;cursor:default;filter:none}
/* One line whatever it says: a card laid over the page must not grow under the reader. */
.unsent{margin:var(--space-3) 0 0;font-size:.82rem;line-height:1.4;min-height:1.4em;
  color:var(--muted)}
.unsent.on{color:var(--now);font-weight:600}
.rtag{font:600 .7rem var(--mono);text-transform:uppercase;letter-spacing:.06em;color:var(--accent)}
.rhint{font-size:.85rem;color:var(--muted);margin:var(--space-2) 0}
.htag{font:600 .7rem var(--mono);text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin-left:var(--space-5)}
.rmode{display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-5);font-size:.85rem;color:var(--muted);margin:var(--space-2) 0}
.rmode form{display:inline;margin:0}
.rmode .rheld{font:600 .7rem var(--mono);letter-spacing:.06em;color:var(--ink)}
.verdict{margin:var(--space-3) 0}
.rround{display:flex;flex-wrap:wrap;align-items:baseline;gap:var(--space-5);font-size:.85rem;color:var(--muted);margin:var(--space-2) 0}
.rround a{color:var(--accent)}
.chgstrip{display:flex;flex-wrap:wrap;align-items:baseline;gap:var(--space-2) var(--space-4);
  padding:var(--space-3) var(--space-6);border-bottom:1px solid var(--line);background:var(--accent-soft);
  font-size:.85rem;color:var(--ink)}
.chgstrip .chgtag{font-weight:600}
.chgstrip a{color:var(--accent);text-decoration:underline}
.chgstrip .chgremoved{color:var(--muted)}
.chgstrip .chgacts{margin-left:auto;display:flex;align-items:baseline;gap:var(--space-5)}
.chgstrip form{display:inline;margin:0}
.chgstrip .chgacts button{border:0;background:none;padding:0;font:inherit;color:var(--muted);
  text-decoration:underline;cursor:pointer}
.chgstrip.chground{border:0;background:transparent;padding:0;margin:var(--space-2) 0;color:var(--muted)}
.carried{font-size:.85rem;margin:var(--space-3) 0}
.carried ul{margin:var(--space-2) 0;padding-left:1.1rem}
.carried .cstate{font:600 .68rem var(--mono);text-transform:uppercase;letter-spacing:.05em;color:var(--muted);margin-right:var(--space-4)}
.carried .cstate.still{color:var(--accent)}
/* An option's preview: the agent's text, shown as text, small and scrollable. */
.opt .pv{display:block;margin-top:var(--space-3);padding:var(--space-3) var(--space-4);
  font:.78rem/1.4 var(--mono);white-space:pre-wrap;overflow-wrap:anywhere;max-height:14rem;
  overflow:auto;border:1px solid var(--line);border-radius:.3rem;background:var(--paper);
  color:var(--ink);font-weight:400}
.opt .tag{font:.68rem/1 var(--mono);letter-spacing:.08em;text-transform:uppercase;
  opacity:.8;margin-left:var(--space-45);white-space:nowrap}
.opt.chosen .tag{color:inherit;opacity:1}
.ask [name=note]{font:inherit;font-size:.9rem;flex:1 1 11rem;min-width:8rem;
  padding:.42rem var(--space-6);border:1px solid var(--line);border-radius:.45rem;
  background:var(--paper);color:var(--ink)}
body.ctouch .ask [name=note],body.ctouch .nreply textarea{font-size:1rem}
.ask .nthread{margin:0 0 var(--space-6)}
.ask .answered{margin:0 0 var(--space-7);font-size:.9rem;color:var(--ok);
  display:flex;gap:var(--space-4);align-items:baseline;flex-wrap:wrap}
.ask .answered b{font-weight:600}
.ask .answered .when{font:.72rem/1.4 var(--mono);color:var(--muted)}
/* A relayed answer is marked wherever it appears. Muted rather than loud: it is
   provenance, not an alarm -- but never absent, because an unmarked entry has
   to be readable as "he tapped this himself". */
.relayed{font:.68rem/1.4 var(--mono);letter-spacing:.06em;text-transform:uppercase;
  color:var(--now);border:1px solid currentColor;border-radius:.3rem;
  padding:.1rem .34rem;margin-left:var(--space-45);white-space:nowrap}
.relayed-note{font-size:.88rem;color:var(--muted);border-left:2px solid var(--now);
  padding-left:var(--space-7);margin:var(--space-2) 0 var(--space-6)}
.ask.held{border-left-color:var(--line);box-shadow:none;background:transparent}
.ask.held .q{font-weight:500;color:var(--muted);margin:0 0 var(--space-3)}
.ask.readonly{border-left-color:var(--line);box-shadow:none;background:transparent;
  color:var(--muted);cursor:default}
.ask.readonly .q{font-weight:500;color:var(--muted);margin:0 0 var(--space-3)}
.ask.readonly button,.ask.readonly form{display:none}
.byother{font:.68rem/1.4 var(--mono);letter-spacing:.06em;text-transform:uppercase;
  color:var(--muted);margin-left:var(--space-5)}
.ask .qsays{margin:0 0 .65rem;font-size:.82rem;color:var(--muted)}
.ask .qasker,.settled-body .qasker{margin:0 0 .65rem;font-size:.82rem;color:var(--muted)}
.ask .qctx{margin:0 0 var(--space-6);font-size:.9rem;color:var(--muted);white-space:pre-line}
.ask .qmeta{margin:0 0 .65rem;font:.74rem/1.5 var(--mono);color:var(--muted);
  display:flex;flex-wrap:wrap;gap:var(--space-2) var(--space-7)}
.ask .qmeta .urg-blocking,.openlist .urg-blocking,.ask .qmeta .over,.openlist .over{
  color:var(--now-solid)}
.openlist{margin:0 0 var(--space-10);padding:var(--space-7) 1.1rem;border:1px solid var(--line);
  border-radius:.7rem;background:var(--card)}
.openlist h2{font:600 .74rem/1.4 var(--mono);letter-spacing:.14em;text-transform:uppercase;
  color:var(--accent);margin:0 0 var(--space-4)}
.openlist ul{list-style:none;margin:0;padding:0}
.openlist li{margin:.15rem 0;font-size:.9rem}
.openlist .lmeta{font:.74rem/1.4 var(--mono);color:var(--muted);margin-left:var(--space-5)}
.bar .inboxlink{font-size:.84rem;color:var(--muted);text-decoration:none;
  border:1px solid var(--line);border-radius:999px;padding:.18rem var(--space-6)}
.bar .inboxlink.some{color:var(--on-now);background:var(--now-solid);
  border-color:var(--now-solid);font-weight:600}
.inbox{list-style:none;margin:0;padding:0}
.inbox>li{margin:0 0 .9rem}
.inbox .ihead{margin:0 0 var(--space-35);font:.74rem/1.5 var(--mono);color:var(--muted);
  display:flex;flex-wrap:wrap;gap:var(--space-2) var(--space-7)}
.inbox .ihead a{color:inherit}
.inbox .ibody{margin:0 0 var(--space-6);font-size:.92rem;white-space:pre-line}
.inbox .ilink{font-size:.84rem}
.ask.done{border-left-color:var(--ok)}
.ask.done .q{font-weight:500}
.hint{margin:.1rem 0 0;font-size:.8rem;color:var(--muted)}

/* Already decided: one quiet line each, newest first, opening to the full
   card. <details> so it works with scripts off. */
.settled-list h2{margin-top:0;display:inline}
/* The whole settled block is one collapsed line below the page. Four questions
   Jeremy had already answered took his entire first screen on 20 Sep 2026; the
   page they were attached to began underneath them. */
.settled-list{margin-top:1.8rem}
.settled-list > summary{cursor:pointer;list-style:none;padding:var(--space-45) 0;
  color:var(--muted)}
.settled-list > summary::-webkit-details-marker{display:none}
.settled-list > summary::before{content:"";margin-right:var(--space-5);display:inline-block;
  width:0;height:0;border:.3rem solid transparent;border-left-color:currentColor;
  vertical-align:.05em;transition:transform .12s}
.settled-list[open] > summary::before{transform:rotate(90deg)}
details.settled{border:1px solid var(--line);border-radius:.55rem;background:var(--card);
  margin:0 0 var(--space-35)}
details.settled > summary{cursor:pointer;list-style:none;padding:var(--space-5) .8rem;display:flex;
  gap:var(--space-6);align-items:baseline;flex-wrap:wrap;font-size:.92rem}
details.settled > summary::-webkit-details-marker{display:none}
details.settled > summary::before{content:"";display:inline-block;width:0;height:0;
  border:.28rem solid transparent;border-left-color:var(--muted);
  vertical-align:.05em;flex:0 0 auto;transition:transform .12s}
details.settled[open] > summary::before{transform:rotate(90deg)}
details.settled > summary:hover{border-color:var(--accent)}
.settled .sq{flex:1 1 14rem;color:var(--muted)}
.settled .sa{color:var(--ok);font-weight:600}
.settled .settled-body{padding:0 .55rem .55rem}
.settled .settled-body .ask{margin:0;border-left-color:var(--ok);box-shadow:none}
.settled .note{margin:var(--space-2) var(--space-35) var(--space-5);font-size:.9rem;white-space:pre-wrap}
/* Whether the agent has actually collected the answer. Shown in the summary line
   ONLY when it has not -- an answer that landed needs no announcement, and the one
   that did not is the whole reason this is on the page. */
.settled .unread{color:var(--now);font-size:.82rem;font-weight:600}
.part{display:block;font-size:.8rem;color:var(--now);white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis}
.part.flagged{font-weight:700}
.rmeta .part{display:inline}
.settled .rstrip.done{color:var(--ok)}
.settled .rstrip.blocked,.settled .rstrip.wont_do,.settled .rstrip.lapsed{color:var(--now);font-weight:600}
.settled .pickup{margin:var(--space-2) var(--space-35) var(--space-5);font-size:.82rem;color:var(--muted)}


/* the page itself */
/* position:relative -- gallery.js positions a moved decision block against THIS box,
   not the viewport, so its top/left are the iframe's own page coordinates unchanged.
   overflow:clip is for the iframe's rounded corners (hidden where clip is unknown), and
   unlike hidden it cannot be scrolled: the browser, going to #note by itself, scrolled this
   box as well as the window while a question hung over its end. A slot's rect is always
   inside the iframe's own content box (the height in the same message already sizes
   it), so it stays inside this box too -- there is no case where keeping it clips a
   block that is actually where the page said its slot was. */
.sheet{position:relative;border:1px solid var(--line);border-radius:.7rem;
  overflow:hidden;overflow:clip;background:var(--card);box-shadow:var(--shadow)}
/* height:78vh is the SCRIPT-OFF floor: a fixed-height scrolling frame, exactly
   today's behaviour. gallery.js overrides it with an inline style once the framed
   page reports its real height -- inline always wins over this rule's specificity,
   so scripts-on and scripts-off never fight over which height applies. */
.sheet iframe{display:block;width:100%;height:78vh;border:0;background:var(--card)}
/* A decision block gallery.js has moved onto the sheet, positioned by its own
   inline top/left/width. Un-positioned blocks (still inside .asks) are never
   affected by this rule at all.

   `transform:translateZ(0)` is NOT a cosmetic hint and must not be tidied away.
   It forces this block onto its own compositing layer. WebKit composites an
   iframe separately, and an overlay that shares a layer with the page behind it
   can lose HIT-TESTING to that iframe on iOS even while painting correctly on
   top of it -- the tap goes to the sandboxed page underneath, which does
   nothing at all. Jeremy, 20 Sep 2026, on his iPhone: "no feedback, nothing
   changed it was like my tap wasn't accepted", with the buttons plainly
   visible. Invisible on every desktop browser, which is all of them.

   z-index alone is not enough here: it orders PAINTING within a stacking
   context and does not decide which layer a touch is delivered to. */
/* What has happened to a question since it was asked (homelab-ij8.44).
   Set apart from the question above it and the buttons below, because on an
   OPEN card it is a warning -- something moved under this question and he must
   read it before choosing. The left rule is --now on an open card for the same
   reason the card itself carries one; on a settled card the parent is already
   --ok and this inherits the quieter treatment. */
/* THE CONVERSATION ON A PAGE (homelab-ij8.18). Quiet by construction: it sits
   after the page, it borrows the card surface rather than inventing one, and a
   settled thread folds into a <details> --
   out of the way must never become gone, so the count is on the summary.

   An agent bubble and a human bubble differ by a left rule and nothing else.
   Colouring whole bubbles would turn a two-line exchange into a decorated
   thing; the only question a reader has is "who said this", and the name
   answers it. */
/* The bar control, sized and shaped like the other bar buttons rather than
   like a new kind of thing. `.has` is the only state: there is something to
   read. A count with no unread is a number for its own sake. */
.cbtn{display:inline-flex;align-items:center;gap:var(--space-3);height:1.75rem;
  padding:0 var(--space-5);border-radius:.45rem;color:var(--muted);text-decoration:none}
.cbtn:hover{background:var(--chip-hover);color:var(--ink)}
.cbtn.has{color:var(--ink)}
.cn{font:600 var(--text-2xs)/1 var(--mono);color:var(--on-accent);
  background:var(--accent);border-radius:.6rem;padding:.1rem var(--space-3)}
.cn.you{background:var(--now);font:600 var(--text-xs)/1 var(--sans-short);padding:.22rem .45rem;white-space:nowrap}

/* A PANEL, opened from the bar -- the reference keeps the conversation beside
   the page rather than under it, and so does this: DOCKED on the right, below
   the 48px bar, and the page area narrows by exactly its width so nothing is
   covered and the frame reflows. It used to be a `:target` overlay with a
   blurred, dimmed backdrop over a page that can be tens of thousands of pixels
   tall, opened by navigating to #comments; both were slow. There is no
   backdrop, no dimming and no blur on it anywhere.

   With scripts, comments.js marks <body> `.cjs` and toggles `.cpanel-open`,
   so no click navigates. Without them the fragment still does the whole job:
   `:target` shows the same docked panel, and `:has()` narrows the page. */
.cpanel{display:none;position:fixed;top:48px;right:0;bottom:0;z-index:30;
  width:min(24rem,100%);background:var(--card);border-left:1px solid var(--line);
  flex-direction:column;overflow-y:auto;overscroll-behavior:contain}
.cpanel > *{flex:none}
body:not(.cjs) .cpanel:target,body.cpanel-open .cpanel{display:flex}
body.cpanel-open .wrap.full{margin-right:min(24rem,100%)}
body:not(.cjs) .wrap.full:has(.cpanel:target){margin-right:min(24rem,100%)}
/* The search on top and the box at the foot stay while the list between them scrolls. */
.chead{display:flex;align-items:center;justify-content:space-between;position:sticky;top:0;z-index:2;
  background:var(--card);gap:var(--space-5);padding:.7rem .8rem .5rem .95rem}
.chead h2{font:600 var(--text-md)/1.4 var(--sans-short);margin:0}
#cfind{flex:1 1 auto;min-width:0;height:2.1rem;box-sizing:border-box;padding:0 .65rem;border:1px solid var(--line);
  border-radius:.5rem;background:var(--paper);color:var(--ink);font:var(--text-md)/1.4 var(--sans-short)}
/* The browser's own clear cross is blue in the dark theme: this one has the text's colour. */
#cfind::-webkit-search-cancel-button{appearance:none;width:.8rem;height:.8rem;cursor:pointer;
  background:linear-gradient(45deg,transparent 44%,var(--muted) 44% 56%,transparent 56%),
    linear-gradient(-45deg,transparent 44%,var(--muted) 44% 56%,transparent 56%)}
body:not(.cjs) #cfind,body.cjs .chead h2{display:none}
body.ctouch #cfind{height:2.75rem;font-size:1rem}
body.ctouch .cclose{width:2.75rem;height:2.75rem}
.cfoot{position:sticky;bottom:0;z-index:2;margin-top:auto;padding:.6rem .8rem .7rem;background:var(--card);
  border-top:1px solid var(--line)}
.cfoot .cnew{margin:0}
.cunplaced{padding:0 .95rem}
.cunsent{margin:0 .95rem var(--space-6);padding:.7rem .8rem;border:1px solid var(--line);border-left:3px solid var(--now);border-radius:8px;font-size:var(--text-md);line-height:1.45}
.cunsent p{margin:0 0 .6rem}
.cunsent button{padding:var(--space-4) var(--space-7);border:1px solid var(--accent);border-radius:.45rem;background:var(--accent);
  color:var(--on-accent);font:600 var(--text-md) var(--sans-short);cursor:pointer}
body.ctouch .cunsent button{min-height:2.75rem}
.cmt p.clate{color:var(--muted);font-size:var(--text-sm)}
.cdrafts{padding:0 .95rem}
.cclose{display:inline-flex;align-items:center;justify-content:center;
  width:1.75rem;height:1.75rem;border:0;border-radius:.45rem;background:transparent;
  color:var(--muted);font:400 1.2rem/1 var(--sans-short);
  text-decoration:none;cursor:pointer}
.cclose:hover{background:var(--chip-hover);color:var(--ink)}
.cbtn[aria-expanded="true"]{background:var(--chip);color:var(--ink)}
/* ONE Comment control, with the count beside it: it opens and closes the panel. The touch
   layout (body.ctouch: the main pointer is a finger, whatever the screen's size) makes it
   a larger target. */
.cbtn .cw{font-size:var(--text-sm)}
body.ctouch .cbtn{height:2.5rem;padding:0 var(--space-7);gap:var(--space-4)}
/* The switch at the top of the panel. Script-only. */
body:not(.cjs) .coffer{display:none}
.coffer{display:flex;align-items:center;gap:var(--space-4);margin:.55rem 0 0;font-size:var(--text-sm);
  color:var(--muted);cursor:pointer}
body.ctouch .coffer{min-height:2.5rem}
body.ctouch .coffer input{width:1.25rem;height:1.25rem}
/* THE PANEL ON A PHONE: the whole window under the bar. The one place it may cover the
   page, because a 24rem column beside a 390px page is two columns of two-word lines.
   Pressing a comment closes it and shows the comment at its place. */
@media (max-width:40rem){
  .cpanel{left:0;width:auto;border-left:0;z-index:45;animation:cup .18s ease-out}
  body.cpanel-open .wrap.full,
  body:not(.cjs) .wrap.full:has(.cpanel:target){margin-right:0}
}
@keyframes cup{from{transform:translateY(100%)}}
@media (prefers-reduced-motion:reduce){.cpanel{animation:none}}
/* END THE PANEL ON A PHONE */
.cempty{font-size:var(--text-md);line-height:1.55;color:var(--muted);margin:.4rem .95rem .9rem}
/* This page / All pages. The wall's own .tab, so the two switches in this
   product read as one idea; only the spacing is local to the panel. */
.cscope{margin:.5rem 0 0}
/* Which page a conversation belongs to, in the all-pages view. Quieter than
   the thread itself: it is a label on the group, not the thing being read. */
.cpage{font:600 .7rem/1.4 var(--mono);letter-spacing:.1em;text-transform:uppercase;
  color:var(--muted);margin:1.1rem .95rem var(--space-5);display:flex;align-items:center;gap:var(--space-5)}
.cpage:first-of-type{margin-top:0}
.cpage a{color:var(--muted);text-decoration:none}
.cpage a:hover{color:var(--ink)}
.carch{font:500 .62rem/1 var(--sans-short);letter-spacing:.06em;
  color:var(--muted);background:var(--paper);border-radius:999px;
  padding:.16rem var(--space-4);box-shadow:inset 0 0 0 1px var(--line)}
.threads{list-style:none;margin:0;padding:0}
.threads > li{margin:0;padding:0;border-bottom:1px solid var(--line)}
.bubbles{list-style:none;margin:0;padding:0}
/* What a thread is ABOUT, above what was said about it -- the passage is the
   subject of the conversation, so it reads first, set apart and quieter. */
.thread .cquote{margin:0;padding:0;border:0;opacity:1;white-space:normal;font-size:var(--text-sm);line-height:1.5;
  color:var(--muted);overflow-wrap:anywhere}
/* Said plainly rather than in a warning colour: the comment is not wrong and
   nothing is broken -- the page moved on, and he is being told which version
   the words were on. */
.cmoved{display:block;margin-top:var(--space-3);font-style:normal;font-size:var(--text-xs);
  color:var(--muted)}
.cwhere{margin-right:var(--space-4)}
.cmt{padding:var(--space-35) 0;border-left:2px solid var(--line);padding-left:var(--space-7);
  margin:0 0 var(--space-35)}
.cmt.human{border-left-color:var(--accent)}
/* An agent's words are plainly not his: a dashed rule, a tinted ground, and the
   writer named with "(agent)". The office after "via session" is only what the
   session called itself; one key can be shared by several offices. */
.cmt.agent{border-left-style:dashed;border-left-color:var(--muted);
  background:var(--chip);padding-right:var(--space-5);border-radius:0 .35rem .35rem 0}
.cvia{margin-left:var(--space-5);font-size:var(--text-xs);color:var(--muted)}
.cwho{font:600 var(--text-sm)/1.4 var(--sans-short);color:var(--ink)}
.cwhen{margin-left:var(--space-5);font-size:var(--text-xs);color:var(--muted)}
.cmt p{margin:.15rem 0 0;font-size:var(--text-md);line-height:1.55;color:var(--ink);
  white-space:pre-wrap;overflow-wrap:anywhere}
.cnew,.creply,.nreply{display:flex;gap:var(--space-4);margin:var(--space-5) 0 0}
.cnew input,.creply input,.nreply textarea,.cnew textarea,.creply textarea{box-sizing:border-box;flex:1 1 auto;min-width:0;padding:var(--space-4) var(--space-6);
  border:1px solid var(--line);border-radius:.45rem;background:var(--paper);
  color:var(--ink);font:var(--text-md)/1.4 var(--sans-short)}
/* The box is one line high and grows with what is written in it (grow() in /comments.js). */
.cnew textarea,.creply textarea,.nreply textarea,.sendrow textarea{resize:none;max-height:9rem;overflow-y:auto}
.sendrow > button{align-self:flex-end}
.cnew > button,.creply > button,.nreply > button{align-self:flex-start}
.cnew button,.creply button,.nreply button,.cresolve button{padding:var(--space-4) var(--space-7);cursor:pointer;
  border:1px solid var(--line);border-radius:.45rem;background:var(--chip);
  color:var(--ink);font:var(--text-sm)/1.4 var(--sans-short)}
.cnew button{background:var(--accent);color:var(--on-accent);border-color:var(--accent)}
.cresolve{margin:var(--space-5) 0 0}
.cdel{display:inline;margin:0 0 0 var(--space-5)}
.cdel button{padding:0 var(--space-4);cursor:pointer;border:0;background:none;color:var(--muted);
  font:var(--text-sm)/1.4 var(--sans-system);text-decoration:underline}
.cmt.gone p{color:var(--muted);font-style:italic}
/* Edit stands in the comment's own line and "edited" at the end of its words; what they open
   takes the lines below. */
.cedit{display:inline-block;margin-left:var(--space-5)}
.cedit[open]{display:block;margin-left:0}
.cedit > summary,.cedited > summary{cursor:pointer;list-style:none;color:var(--muted);
  font:var(--text-sm)/1.4 var(--sans-system);text-decoration:underline}
.cedited > summary{font-size:var(--text-xs);text-decoration-style:dotted}
.cedit > summary::-webkit-details-marker,.cedited > summary::-webkit-details-marker{display:none}
.cedit[open] > summary,.cedit[open] ~ .cdel,.cedit[open] ~ p,.cedit[open] ~ .cwords{display:none}
/* One line height for the words and "edited", which stays at their end when its box opens. */
.cwords{margin:.15rem 0 0;font-size:var(--text-md);line-height:1.55}
.cmt .cwords > p,.cedited,.cedited > summary{display:inline}
.cedited > summary{margin-left:var(--space-5);line-height:inherit}
.cedform{margin:var(--space-4) 0 0}
.cedform textarea{display:block;box-sizing:border-box;width:100%;resize:none;max-height:14rem;overflow-y:auto;
  padding:var(--space-4) var(--space-6);border:1px solid var(--accent);border-radius:.45rem;background:var(--paper);
  color:var(--ink);font:var(--text-md)/1.55 var(--sans-short)}
.cedrow{display:flex;flex-wrap:wrap;gap:var(--space-4);align-items:center;margin-top:var(--space-4)}
.cedrow button{padding:var(--space-4) var(--space-7);cursor:pointer;border:1px solid var(--line);border-radius:.45rem;
  background:var(--chip);color:var(--ink);font:var(--text-sm)/1.4 var(--sans-short)}
.cedrow button[type=submit]{background:var(--accent);color:var(--on-accent);border-color:var(--accent)}
.cmt p.cedsay{flex:1 1 100%;margin:0;color:var(--now);font-size:var(--text-sm)}
.cedsay:empty{display:none}
.cmt p.cedstay{margin:var(--space-4) 0 0;color:var(--muted);font-size:var(--text-sm)}
body:not(.cjs) .cedno{display:none}
body.ctouch .cedform textarea{font-size:1rem}
body.ctouch .cedrow button{min-height:2.5rem}
.cnew,.creply{flex-wrap:wrap}
.creply > .opts,.creply > .unsent{flex:1 1 100%}
.creply > .opts{margin:0 0 var(--space-2)}
.creply .opt input{flex:none;width:auto;min-width:0;padding:0}
.creply > .unsent{order:1;margin:0}
.creply button:disabled{opacity:.55;cursor:default}
/* Send is green as soon as there is something to send. */
.creply:has([name=body]:not(:placeholder-shown)) > button[type=submit],
.creply:has(.opt input:checked) > button[type=submit]{background:var(--accent);color:var(--on-accent);
  border-color:var(--accent);font-weight:600}
.cattach{display:none;flex:1 1 100%;flex-wrap:wrap;align-items:center;gap:var(--space-4)}
.cpics-on .cattach{display:flex}
.cattach .cattachbtn{background:var(--chip);color:var(--ink);border-color:var(--line)}
.cnote{font-size:var(--text-xs);color:var(--muted)}
.cpics{display:flex;flex:1 1 100%;flex-wrap:wrap;gap:var(--space-4)}
.cpics:empty{display:none}
.cpic{position:relative;display:inline-block}
.cpic canvas,.cpic .cpicname{display:block;width:3.5rem;height:3.5rem;border:1px solid var(--line);
  border-radius:.35rem;background:var(--chip);font-size:.65rem;overflow:hidden;overflow-wrap:anywhere}
.cpic .cpicx{position:absolute;top:-.4rem;right:-.4rem;padding:0 var(--space-35);line-height:1.2;border-radius:1rem}
.cpics-say{flex:1 1 100%;margin:0;font-size:var(--text-xs);color:var(--now)}
.cpics-say:empty{display:none}
.cpicsrow{display:flex;flex-wrap:wrap;gap:var(--space-4);margin:var(--space-35) 0 0}
.cpicsrow .cimg{display:inline-block;line-height:0}
.cthumb{max-width:6rem;max-height:6rem;object-fit:cover;border:1px solid var(--line);
  border-radius:.35rem;cursor:zoom-in}
.cthumb.big{max-width:100%;max-height:none;object-fit:contain;cursor:zoom-out}
.cpicsrow .cimg.big{flex:1 1 100%}
.nthread{margin:var(--space-2) var(--space-35) var(--space-6)}
.cmt .lost{color:var(--muted);font-size:var(--text-sm)}
.nthread .nhead{font-size:var(--text-sm);color:var(--muted);margin:0 0 var(--space-3)}
.nthread .ntag{margin-left:var(--space-5);color:var(--now);font-weight:600}
/* ONE LIST. A row is what the comment is about and the last thing said, and opens in place to
   the thread. A row is a <details>, so it does all of this with scripts off as well. */
.cpanel [hidden]{display:none!important}
.cg{margin:0}
.cgh{display:flex;align-items:baseline;gap:var(--space-4);margin:.55rem 0 .2rem;padding:0 .95rem;
  font:600 var(--text-sm)/1.4 var(--sans-short);color:var(--muted)}
.cg-you > .cgh{color:var(--now)}
summary.cgh{cursor:pointer;padding-top:.35rem;padding-bottom:.35rem;list-style:none}
summary.cgh::-webkit-details-marker,.crow::-webkit-details-marker{display:none}
summary.cgh::after{content:"show";font-weight:400;font-size:var(--text-xs)}
details[open] > summary.cgh::after{content:"hide"}
.cgh .tn{font-weight:400}
.crow{display:block;box-sizing:border-box;width:100%;padding:.55rem .95rem .6rem;border:0;background:none;
  color:var(--ink);font:var(--text-md)/1.45 var(--sans-short);text-align:left;cursor:pointer;list-style:none}
.crow:hover{background:var(--chip)}
.crow:focus-visible,summary.cgh:focus-visible{outline:2px solid var(--accent);outline-offset:-2px}
.clast{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
.clast.unsent-row{color:var(--now)}
.cwhole,.cabout{display:block;color:var(--muted);font-size:var(--text-sm);overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap}
.cit:not([open]) .cquote.cquote{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.cit:not([open]) .cmoved{display:none}
.thread[data-outdated] .cq{text-decoration:line-through}
.cit[open]{background:var(--paper);box-shadow:inset 3px 0 0 var(--accent)}
.cit[open] > .crow:hover{background:none}
.cit[open] .clast{display:none}
.cbody{padding:0 .95rem .8rem}
.cstate{margin:0 0 var(--space-4);font-size:var(--text-sm);color:var(--muted)}
.yours .cstate{color:var(--now);font-weight:600}
.cwas{margin:var(--space-4) 0 0;padding:.5rem .65rem;border:1px solid var(--line);border-radius:.5rem;
  background:var(--card);font-size:var(--text-md);line-height:1.5;overflow-wrap:anywhere}
.cwas p{margin:0}
.cwas p:first-child{font-size:var(--text-xs);color:var(--muted)}
.cwas del{color:var(--danger);text-decoration-thickness:1px}
.cwas ins{color:var(--accent);text-decoration:none;font-weight:600}
.cmt .cwas p{font-size:var(--text-sm)}
.cmt .cwas p:first-child{font-size:var(--text-xs)}
.cwas a{color:inherit}
.cwas .all{display:block}
.cwas .all + .all{margin-top:.4rem}
.colder{margin:1rem .95rem;font-size:var(--text-md);color:var(--muted)}
.colder a{color:var(--accent-ink);margin-right:.6rem}
.cnone{margin:.4rem .95rem;color:var(--muted);font-size:var(--text-md)}
.cgroup + .cgroup{margin-top:1.1rem}
.cgroup > .cpage{margin-top:0}
.creopen{margin:var(--space-5) 0 0}
.creopen button{padding:var(--space-4) var(--space-7);cursor:pointer;border:1px solid var(--line);
  border-radius:.45rem;background:var(--chip);color:var(--ink);
  font:var(--text-sm)/1.4 var(--sans-short)}

/* What has happened to a question since it was asked: set apart from the card it
   sits on (--card) by the page's own ground, as the inputs on a card are. */
.since{margin:var(--space-5) 0 var(--space-75);padding:var(--space-45) var(--space-7);border-left:2px solid var(--line);
  background:var(--paper);border-radius:.3rem}
.since b{display:block;font:600 .7rem/1.5 var(--mono);letter-spacing:.1em;
  text-transform:uppercase;color:var(--muted)}
.since ul{margin:.25rem 0 0;padding-left:1.1rem}
.since li{font-size:var(--text-md);line-height:1.5;color:var(--ink)}
.since li + li{margin-top:var(--space-3)}

/* An answered question: plain inside its entry in the list, a card at its place in the
   page, with nothing in it that only the list needs. */
.settled .settled-body .ask.done{padding:0;border:0;background:none}
.settled-body .ask.done > .q{display:none}
.settled-body.own:not(:has(.ask))::after{content:"It stands at its place in the page.";
  display:block;margin:var(--space-35);font-size:.9rem;color:var(--muted)}
.sheet .ask.done{border-left-color:var(--ok)}
.sheet .ask.done > *{margin-left:0;margin-right:0}
.asks > .hint + .ask{margin-top:.8rem} /* one that came back from the page */
.ask .qsent{margin:0 0 var(--space-5);font-size:.9rem;color:var(--muted)}
.ask.off{border-left-color:var(--line);box-shadow:none}
.ask.off .q{font-weight:500;color:var(--muted)}
.ask.off .qsent{margin:0}
/* Laid over the card's upper edge and out of the flow: a line that took room would move the
   options and Send. */
.ask:has(> .lostpress){position:relative}
.lostpress{position:absolute;top:0;left:0;right:0;z-index:2;margin:0;padding:0 1.1rem;
  border-radius:.7rem;background:var(--card);color:var(--now);font-size:.78rem;line-height:.95rem;
  font-weight:600;pointer-events:none}
.sheet .ask{position:absolute;margin:0;z-index:1;
  transform:translateZ(0);isolation:isolate}

/* translateZ(0) above asks the compositor for a separate layer, so that a press lands on
   the control and not on the frame under it: on 20 Sep 2026 an iPhone painted the control
   and gave the press to the page, which did nothing. From 21 Sep to 25 Dec no control was
   lifted below 56rem at all, so a question stood above the page on a phone and not where
   the page asks it. Now it is lifted there too, with a net that does not depend on this
   rule: a press that reaches the page under a control is reported by the page's shim, and
   gallery.js then puts the controls above the page and says so (`missed`). */


/* MENUS: the title dropdown and the per-tile dots. Modelled on the claude.ai
   artifact bar Jeremy sent through — a compact bar whose title carries the
   actions, rather than controls parked at the bottom of the page.
   <details>, not script: everything else here works with scripts off.
   Every menu carries name="menu", one exclusive group, so opening one closes the
   last: the wall loads no script, and two folders' dots stayed open side by side
   (Jeremy, 3 Nov 2026). gallery.js still adds click-away on a page. */
.menu{position:relative;display:inline-block}
/* The agent filter. It borrows .menu wholesale -- same <details>, same panel,
   same rows as the tile dots -- so it is one mechanism rather than a second
   one that merely looks similar. Only the summary is dressed, and it is
   dressed to match the search box it stands beside rather than to stand out
   from it: same height, same radius, same hairline, no fill.

   When a filter IS on, the summary carries the ink colour and the accent rule
   instead of shouting with a background. Something is being hidden from the
   wall and that must be visible at a glance -- but it is a state, not an
   alarm. */
.pick > summary{display:inline-flex;align-items:center;gap:var(--space-35);
  height:1.75rem;padding:0 var(--space-5);border:1px solid var(--line);
  border-radius:.45rem;cursor:pointer;list-style:none;
  font:var(--text-sm)/1 var(--sans-system);
  color:var(--muted);max-width:10rem;overflow:hidden;white-space:nowrap}
.pick > summary::-webkit-details-marker{display:none}
.pick > summary:hover{color:var(--ink);border-color:var(--muted)}
.pick.on > summary{color:var(--ink);border-color:var(--accent)}
.pick .mpanel{right:auto;left:0;min-width:11rem}
.pick .mrow[aria-current]{color:var(--ink);font-weight:600}
@media (max-width:40rem){.pick{display:none}}
/* SANS, not the display serif. The page bar is chrome and the reference sets
   its title in the UI face; the serif here made a 14px control look like a
   heading that had been shrunk. The serif belongs to the gallery's own <h1>
   and to the pages this service frames, not to a toolbar. */
.menu > summary{cursor:pointer;list-style:none;display:inline-flex;align-items:center;
  gap:var(--space-35);border-radius:6px;padding:.22rem var(--space-5);
  font:400 var(--text-md)/1.25rem var(--sans);color:var(--ink);white-space:nowrap;
  max-width:min(60vw,26rem);overflow:hidden;text-overflow:ellipsis}
.menu > summary::-webkit-details-marker{display:none}
.menu > summary:hover{background:var(--accent-soft)}
.menu .chev{display:inline-block;width:0;height:0;flex:0 0 auto;
  border:.26rem solid transparent;border-top-color:currentColor;
  margin-top:.28em;opacity:.55}
.menu[open] > summary{background:var(--accent-soft)}
.mpanel{position:absolute;z-index:20;top:calc(100% + .35rem);left:0;min-width:16rem;
  background:var(--card);border:1px solid var(--line);border-radius:.6rem;
  box-shadow:var(--shadow-menu);
  padding:var(--space-35);text-align:left}
.mpanel.right{left:auto;right:0}
.mhead{padding:var(--space-5) var(--space-6) .55rem;border-bottom:1px solid var(--line);margin-bottom:var(--space-3)}
.mhead b{display:block;font-weight:600;font-size:.88rem}
.mhead span{font-size:.8rem;color:var(--muted)}
/* One row shape for links and submit buttons alike, so a form in the menu is
   indistinguishable from a link — the user should not be able to tell which
   actions happen to need a POST. */
/* Every row in every menu is this: icon, label, one line, one height.
   Rename and Copy link used to be inline forms with a text field, which made a
   four-item menu three different shapes -- they open a dialog now instead. */
.mrow{display:flex;align-items:center;gap:var(--space-6);width:100%;min-height:32px;
  font:inherit;font-size:.92rem;text-align:left;text-decoration:none;
  color:var(--ink);background:transparent;border:0;border-radius:.4rem;
  padding:.44rem var(--space-6);cursor:pointer}
.mrow:hover{background:var(--accent-soft);color:var(--accent-ink)}
.mi{width:1em;height:1em;flex:0 0 auto;fill:currentColor;opacity:.75}
.mpanel form{margin:0}

/* The per-tile dots. Sits over the tile rather than inside its link, because an
   interactive control nested in an <a> is invalid and behaves unpredictably. */
.tile-wrap{position:relative}
.selbtn{position:absolute;z-index:60;font:500 .8rem/1 var(--sans-short);
  padding:var(--space-45) var(--space-7);border-radius:8px;border:1px solid var(--accent);
  background:var(--card);color:var(--ink);box-shadow:var(--shadow-float);cursor:pointer}
/* THE WRITING CARD: beside the words, or a sheet at the bottom of a narrow window. */
.wcard{position:absolute;z-index:60;width:20rem;box-sizing:border-box;padding:.6rem;background:var(--card);
  border:1px solid var(--line);border-radius:.75rem;box-shadow:var(--shadow-float);font-size:.9rem;display:block}
.wcard .wabout{display:none;margin:.05rem .2rem .45rem;color:var(--muted);font-size:.82rem;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.wcard.wnamed .wabout,.wcard.wsheet .wabout{display:block}
.wcard .cnew{margin:0}
.wcard .cnew [name=body]{flex:1 1 7rem;width:7rem}
.wcard .cnew button[type=submit]:disabled{opacity:.5;cursor:default}
.wcard .cattach{display:flex;flex-wrap:wrap;align-items:center;gap:.35rem;width:100%;margin:0}
.wcard .cattach:not(:has(.cpics > *,.cpics-say:not(:empty))){display:none}
.wcard .cnote{display:none}
.wcard .cattach:has(.cpics > *) .cnote{display:block;order:9;width:100%}
.wcard .cattachbtn{display:none;align-items:center;margin:0;border:1px solid var(--line);border-radius:.45rem;background:none;color:var(--ink);
  padding:.3rem .6rem;font:500 .8rem/1.2 var(--sans-short);cursor:pointer}
.cpics-on .wcard .cattachbtn{display:flex}
.wcard .cattachbtn .mi{width:1.15rem;height:1.15rem}
.wcard .cattachbtn:hover{border-color:var(--accent);color:var(--accent-ink)}
.wcard.wsheet{position:fixed;left:0;right:0;bottom:0;top:auto;width:auto;border-radius:1rem 1rem 0 0;
  border-width:1px 0 0;padding-bottom:calc(.6rem + env(safe-area-inset-bottom))}
.wcard.wsheet [name=body]{font-size:1rem;min-height:2.6rem}
.wcard.wsheet button{min-height:2.75rem;padding:0 .95rem;font-size:.95rem}
/* On a touch screen the cross on a chosen picture stays small, so the picture can be seen;
   what a finger can press is wider than what is drawn, inwards only: beside it may be another
   picture, and the box is above it. The room around it is for the browser, which moves a press
   that lands just beside a button onto it. */
.wcard.wsheet .cpicx,body.ctouch .cpic .cpicx,body.ctouch .hovercard .creply .cpicx{box-sizing:border-box;
  width:1.5rem;height:1.5rem;min-height:0;padding:0;font-size:1rem}
.wcard.wsheet .cpicx::after,body.ctouch .cpicx::after{content:"";position:absolute;inset:0 0 -1.3rem -1.3rem}
.wcard.wsheet .cpics,body.ctouch .cpics{gap:1.2rem;margin-top:.8rem}
.cdrafts{margin:0 0 .9rem}
.cdrafts[hidden]{display:none}
.cdrafts p{margin:0 0 .3rem;color:var(--muted);font-size:.8rem}
.cdrafts button{display:block;width:100%;margin:0 0 .3rem;padding:.45rem .6rem;text-align:left;cursor:pointer;
  border:1px dashed var(--line);border-radius:.45rem;background:none;color:var(--ink);font:inherit;font-size:.88rem}
.cdrafts button:hover{border-color:var(--accent)}
.cdrafts span,.cdrafts b{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:400}
.cdrafts span{color:var(--muted);font-size:.8rem}
/* The author-origin `display:flex` above always beats the user-agent
   stylesheet's `[hidden]{display:none}` -- origin, not specificity, decides
   that fight, and author rules win it regardless of selector weight. Without
   this rule `bar.hidden=true` is a no-op in every real browser: the bar
   renders on every gallery page from the first paint and never goes away.
   The fake-DOM node harness (tests/js/comments.test.mjs) only ever reads the
   `hidden` property, never applies a stylesheet, so it cannot catch this --
   caught in review instead (page review step 1, homelab-ij8.108). */
.wcard[hidden]{display:none}
.cchordhint{pointer-events:none;position:fixed;left:50%;bottom:1.5rem;transform:translateX(-50%);z-index:70;
  padding:var(--space-5) .8rem;border-radius:.5rem;background:var(--ink);color:var(--paper);font-size:var(--text-sm)}
.cchordhint[hidden]{display:none}
/* The outline over the frame of the spot a thread is about: drawn here, over the
   page, never in it. It lets the pointer through, so the frame keeps hearing it. */
.pinout{position:absolute;z-index:60;box-sizing:border-box;pointer-events:none;
  border:2px solid var(--accent);background:var(--pin-fill);border-radius:.25rem}
.pinout[hidden]{display:none}
.cspot{margin-right:var(--space-4);font-style:normal;font-weight:600}
/* A HOVER CARD: the comment on marked text, beside it, drawn by the gallery
   (comments.js) from the panel's own thread. Tokens only, so it follows the
   theme; fixed, because a scroll closes it. */
.hovercard{position:fixed;z-index:70;max-width:22rem;min-width:14rem;
  background:var(--card);color:var(--ink);border:1px solid var(--line);
  border-radius:.6rem;box-shadow:var(--shadow);padding:var(--space-6) var(--space-75) .65rem;
  font-size:var(--text-md)}
.hovercard .ckind{display:block;margin:0 0 var(--space-3);color:var(--muted)}
.hovercard .hchead{display:flex;align-items:center;justify-content:space-between;gap:var(--space-4);margin:0 0 var(--space-3)}
.hovercard .hchead .ckind{margin:0}
.hovercard .hchead .cst{font:400 var(--text-sm) var(--sans-short);text-transform:none}
.hovercard .hchead .cyours{color:var(--now);font-weight:600}
.hcx{flex:none;width:1.75rem;height:1.75rem;margin:0 -.35rem 0 0;padding:0;cursor:pointer;border:0;border-radius:.4rem;
  background:none;color:var(--ink);font:400 1.15rem/1 var(--sans-short)}
.hcx:hover{background:var(--chip-hover)}
.hcx:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
body.ctouch .hcx{width:2.5rem;height:2.5rem;margin-right:-.6rem}
.hcnav + .hcx{margin-left:0}
.hcnav{margin-left:auto}
.hcnav{display:flex;align-items:center;gap:var(--space-3);color:var(--muted);font:500 var(--text-xs) var(--mono)}
.hcnav button{width:1.5rem;height:1.5rem;padding:0;cursor:pointer;border:1px solid var(--line);
  border-radius:.4rem;background:var(--card);color:var(--ink);font:600 .8rem/1 var(--sans-short)}
.hcnav button:hover:not(:disabled){background:var(--chip-hover)}
.hcnav button:disabled{opacity:.4;cursor:default}
.hcnav button:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
body.ctouch .hcnav button{width:2.5rem;height:2.5rem;font-size:1rem}
body.ctouch .hcact button,body.ctouch .hovercard .creply button{min-height:2.5rem;padding:0 var(--space-7)}
body.ctouch .hovercard .creply [name=body]{min-height:2.5rem;font-size:1rem}
.hovercard .ckind-remove{color:var(--danger)}
.hovercard .ckind-looks_good{color:var(--ok)}
.hovercard .ckind-explain,.hovercard .ckind-shorten,.hovercard .ckind-fix{color:var(--accent)}
.hovercard .bubbles{max-height:14rem;overflow-y:auto}
.hovercard .creply[hidden]{display:none}
.hovercard{max-height:calc(100vh - 1rem);overflow-y:auto}
.hovercard .creply{margin:var(--space-4) 0 0}
.hovercard .creply [name=body]{min-width:0}
.hovercard:focus{outline:none}
/* In a narrow window a comment is read in a sheet at the bottom, as it is written in one;
   a toast (Undo) stands above the sheet (lift() in /comments.js). */
.hovercard.hsheet{left:0;right:0;top:auto;bottom:0;max-width:none;max-height:60vh;border-width:1px 0 0;
  border-radius:1rem 1rem 0 0;padding:.9rem 1rem calc(.9rem + env(safe-area-inset-bottom));font-size:1rem}
.hovercard.hsheet .bubbles{max-height:30vh}
.cgone{margin:var(--space-3) 0;color:var(--muted);font-size:var(--text-xs)}
.hcact{display:flex;gap:var(--space-4);justify-content:flex-end;margin:var(--space-5) 0 0}
.hcact button{padding:var(--space-3) .65rem;cursor:pointer;border:1px solid var(--line);
  border-radius:.45rem;background:var(--card);color:var(--ink);font:500 .8rem/1 var(--sans-short)}
.hcact button:hover{background:var(--chip-hover)}
.cquote{margin:0 0 var(--space-4);padding:var(--space-3) var(--space-6);border-left:3px solid var(--accent);opacity:.85;
  font-size:.85rem;white-space:pre-wrap}
.ckind{font:600 var(--text-xs) var(--mono);text-transform:uppercase}
/* --danger already IS the interface's one red (see its own comment, :root
   above) -- a "Remove this" mark is exactly that meaning, so it reuses the
   token rather than invent a second, uncalibrated red with no dark-mode
   counterpart. --ok already covers "fine as it is" the same way. */
.ckind-remove{color:var(--danger)}
.ckind-looks_good{color:var(--ok)}
.ckind-explain,.ckind-shorten,.ckind-fix{color:var(--accent)}
.cunplaced{margin:0 0 var(--space-6);font-size:.8rem;opacity:.8}
.bar .profile{margin-left:auto}.bar .profile .mpanel{right:0;left:auto}
/* THE PAGE BAR ON A PHONE. The title menu is the one thing in the bar that may give
   way: it shrinks to an ellipsis rather than push the bar past the screen. When the
   bar was wider than a 390px phone, Safari zoomed the whole page out to fit it, and the
   framed page -- sized to the real screen -- filled only two thirds of what Jeremy saw
   (2 Nov 2026). Full screen is dropped there too: the phone is already all page. */
.bar.bleed > .menu:not(.profile){flex:1 1 auto;min-width:0}
.bar.bleed > .menu:not(.profile) > summary{max-width:100%}
/* THE TRAIL (Home > folder > ... > page). One row that gives way from the right: each
   folder shrinks to an ellipsis, the page's own menu takes what is left, and nothing
   clips the "..." list, which is why the <ol> has no overflow rule of its own. */
.bar.bleed > .crumbs{flex:1 1 auto;min-width:0}
.crumbs ol{display:flex;align-items:center;flex-wrap:nowrap;list-style:none;margin:0;
  padding:0;min-width:0;font:400 var(--text-md)/1.25rem var(--sans)}
.crumbs li{display:flex;align-items:center;min-width:0;flex:0 1 auto}
.crumbs li + li::before{content:"\\203A";color:var(--muted);padding:0 var(--space-3);
  flex:none}
.crumbs li.here{flex:1 1 auto}
.crumbs li.here > .menu{min-width:0;max-width:100%}
.crumbs li.here > .menu > summary{max-width:100%}
.crumbs li > a{color:var(--muted);text-decoration:none;border-radius:6px;
  padding:.22rem var(--space-5);white-space:nowrap;overflow:hidden;
  text-overflow:ellipsis;max-width:12rem}
.crumbs li > a:hover{background:var(--accent-soft);color:var(--ink)}
.crumbs .fold > .menu > summary{color:var(--muted);padding:.22rem var(--space-5)}
.crumbs .fold .mpanel{min-width:11rem;max-width:min(80vw,20rem)}
.crumbs .fold .mrow{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;display:block}
@media (max-width:34rem){.crumbs li > a{max-width:5rem}.crumbs .home-li{display:none}
  .crumbs .home-li + li::before{content:none}}
@media (max-width:34rem){.bar.bleed{gap:var(--space-4)}.bar.bleed .fsbtn{display:none}}
[data-unread] .t::before,[data-unread] .rt::before{content:"";display:inline-block;
  width:.55em;height:.55em;border-radius:50%;background:var(--accent);
  margin-right:.4em;vertical-align:.1em}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.tile-wrap .menu{position:absolute;top:12px;right:12px;z-index:5}
/* A pale chip, ALWAYS VISIBLE -- not revealed on hover. Jeremy reads this wall
   on a phone, where there is no hover at all, and a control that only appears
   under a pointer is a control he does not have. It used to fade in on
   :hover with a (hover:none) escape hatch; two rules that disagree about
   whether something exists is one rule too many. */
/* 32x32, radius 8, NO BORDER, on the paper colour -- measured off the
   reference's own "More options" button. This was a bordered white chip with
   padding-derived size, which is most of why it read as stuck on rather than
   part of the card. */
.tile-wrap .menu > summary{display:flex;align-items:center;justify-content:center;
  width:32px;height:32px;background:var(--chip);border:0;border-radius:8px;
  line-height:0;box-shadow:var(--shadow-chip);transition:background .12s}
.tile-wrap .menu > summary:hover,.tile-wrap .menu[open] > summary,
.tile-wrap .menu > summary:focus-visible{background:var(--chip-hover);
  box-shadow:var(--shadow-chip-hover)}
/* Three dots drawn in CSS rather than as a character: the unicode vertical
   ellipsis renders as a different width in every font on the box, and at this
   size the difference is the whole control. */
.dots,.dots::before,.dots::after{display:block;width:3px;height:3px;
  border-radius:50%;background:var(--muted)}
.dots{position:relative;margin:4px 1px}
.dots::before,.dots::after{content:"";position:absolute;left:0}
.dots::before{top:-5px} .dots::after{top:5px}
/* The panel must not be clipped by the tile, and must not sit under the tile
   next door. */
.tile-wrap .menu[open]{z-index:30}
/* The panel hangs left from the dots, so on the leftmost column it runs toward
   the edge of the screen. An <input> with no `size` is 20 characters wide by
   default -- two of them made this panel 340px, which at 390px viewport width
   pushed it off the left of the page with the rename field unreachable.
   Measured, not guessed: rendered at 390 and looked at.
   So: bounded by the viewport, and the inputs are told to shrink. */
.tmenu .mpanel{min-width:0;width:15rem;max-width:calc(100vw - 2rem)}
/* No special cases left in here: the two rows that needed a text field are
   dialogs now, so a menu panel is a plain stack of identical rows. */
.mlink{display:flex;align-items:center;gap:var(--space-5);margin:0}
.mlink input{font:inherit;font-size:.82rem;font-family:var(--mono);flex:1 1 auto;
  min-width:5rem;border:1px solid var(--line);border-radius:.4rem;
  padding:.24rem var(--space-4);background:var(--paper);color:var(--muted)}
.mcopy{font:inherit;font-size:.82rem;cursor:pointer;border-radius:.4rem;
  border:1px solid var(--line);background:var(--card);color:var(--ink);
  padding:.24rem var(--space-5);flex:0 0 auto}
.mcopy:hover{border-color:var(--accent);color:var(--accent-ink)}

/* index. Geometry measured off claude.ai's own gallery: a 304x234 card, of
   which the preview is 160 -- so the picture is 68% of the tile and its own
   aspect is 1.9:1, much wider than the 1.4:1 this used, and it shows more of
   the page's first screen. Columns are 304 with a 24px gap inside a 960px
   column, which is exactly 3 x 304 + 2 x 24. Kept responsive rather than
   fixed at 304, because this wall is also read on a phone. */
.tiles{list-style:none;margin:0;padding:0;display:grid;gap:1.5rem;
  grid-template-columns:repeat(auto-fill,minmax(17rem,1fr))}
.tiles li{margin:0}
/* THE FOLDER ROW (d_01M6F64DXRZ7YFFFJNDYFKQQVJ). Folders sit above the pages, as short
   one-line cards: a different shape from a page card, so a folder reads as a place
   and not as a page with its picture missing. It wraps rather than scrolls sideways
   on a phone (one to a row at 390px, three on a laptop): a folder hidden off the edge is the problem
   this fixes. A folder that holds a question gets a left rule as well as its badge,
   so the cue is never colour alone. Prior art: 2026-11-02-folder-row-prior-art.md. */
.wsec{font:600 .7rem var(--mono);text-transform:uppercase;letter-spacing:.08em;
  color:var(--muted);margin:0 0 var(--space-6)}
.folders + .wsec{margin-top:1.6rem}
.folders{list-style:none;margin:0;padding:0;display:grid;gap:var(--space-6);
  grid-template-columns:repeat(auto-fill,minmax(min(16rem,100%),1fr))}
.folders li{margin:0}
.folders > li > a{display:flex;align-items:center;gap:.65rem;min-height:3.4rem;
  padding:.55rem 2.6rem .55rem var(--space-7);background:var(--card);border:1px solid var(--line);
  border-radius:10px;text-decoration:none;color:var(--ink);transition:border-color .12s}
.folders > li > a:hover{border-color:var(--line-hover)}
.folders > li.asking > a{box-shadow:inset 3px 0 0 var(--accent)}
.folders .fic{flex:0 0 auto;display:inline-flex;align-items:center;justify-content:center;
  width:2rem;height:2rem;border-radius:.5rem;background:var(--accent-soft);color:var(--accent)}
.folders .fic .mi{width:1.15rem;height:1.15rem;fill:currentColor}
.folders .body{display:flex;flex-direction:column;min-width:0;flex:1 1 auto}
.folders .t{font-weight:600;font-size:.9rem;white-space:nowrap;overflow:hidden;
  text-overflow:ellipsis}
.folders .m{font-size:var(--text-xs);color:var(--muted);white-space:nowrap;overflow:hidden;
  text-overflow:ellipsis}
.folders .m .dot{margin:0 var(--space-3);opacity:.7}
.folders .wait{flex:0 0 auto;font:600 var(--text-2xs)/1rem var(--sans-system);color:var(--on-now);background:var(--now-solid);border-radius:.3rem;
  padding:var(--space-2) var(--space-45);white-space:nowrap}
.folders .tile-wrap .menu{top:50%;right:.5rem;transform:translateY(-50%)}
.folders .tile-wrap .menu[open]{transform:none;top:.6rem}
/* The card clips its own corners so the preview can bleed to three edges
   without needing a radius of its own -- that is how the reference does it, and
   it is why the picture never shows a seam.
   NO SHADOW. Measured: box-shadow on claude.ai's card is `none`, and the card
   is separated from the page by a 1px hairline at 10% ink and nothing else.
   This used a two-layer shadow, which is what made the old wall feel heavy. */
/* `.tiles > li > a`, NOT `.tiles a`. As a descendant selector this matched
   every anchor inside the wall, including the menu rows -- which is why
   Rename and Copy link rendered as bordered boxes with the icon stacked above
   the label while the <button> rows beside them were fine. Measured, not
   guessed: getComputedStyle on the rows showed flex-direction column and a 1px
   border on the anchors only. */
.tiles > li > a{display:flex;flex-direction:column;background:var(--card);
  border:1px solid var(--line);border-radius:12px;overflow:hidden;
  text-decoration:none;color:var(--ink);height:100%;
  transition:border-color .12s}
.tiles > li > a:hover{border-color:var(--line-hover)}
/* The picture. Cropped to the top of the page: a thumbnail is the part a
   reader recognises, not a squashed whole document. A fixed aspect box means
   the grid does not reflow as lazy images arrive.
   It fills the card's width outright now rather than escaping its padding with
   negative margins -- the text block below carries the padding instead, which
   is both the reference's structure and one fewer number to keep in step. */
.tiles .shot{display:block;width:100%;
  /* height:auto is load-bearing. The img carries width/height ATTRIBUTES so the
     grid does not reflow as lazy images arrive, and a height attribute makes the
     used height not-auto — which stops `aspect-ratio` computing anything at all.
     Measured: the box came out 299x640 against a 900x640 image, so `cover`
     scaled to the full height and cropped the sides, giving a hugely magnified
     slice of each page. Rendering it and measuring the box is what found this;
     it reads as correct in the stylesheet. */
  height:auto;aspect-ratio:304/160;object-fit:cover;object-position:top center;
  background:var(--paper);border-bottom:1px solid var(--line)}
/* The same box, with no picture in it. Shares every dimension with the real
   one so a wall of both is a grid rather than a ragged edge -- and it is not
   empty: it carries what the page SAYS it is about, which is the one thing a
   tile without a picture still has. The reference has no description on a tile
   at all, because its preview always renders; here a page published before
   thumbnails existed would otherwise be a blank rectangle with a name. */
.tiles .shot.none{display:block;padding:.85rem .95rem;overflow:hidden;
  background:linear-gradient(160deg,var(--paper),var(--card));
  border-bottom:1px solid var(--line)}
.tiles .shot.none .d{display:-webkit-box;-webkit-line-clamp:4;
  -webkit-box-orient:vertical;overflow:hidden;font-size:.82rem;line-height:1.5;
  color:var(--muted);margin:0}
.tiles .shot.none .mi{width:1.1rem;height:1.1rem;opacity:.25;display:block;
  margin:0 0 var(--space-4)}
/* Everything below the picture, in one padded column. 14px padding and an 8px
   gap are the reference's, measured. */
.tiles .body{display:flex;flex-direction:column;gap:var(--space-5);padding:14px;
  flex:1 1 auto}
/* The title is SANS at 14/20 and weight 500, not the serif display face. On a
   304px card the serif at 17px wrapped to three lines and fought the page's own
   title showing through the preview right above it.
   Up to TWO LINES. The reference clamps to one, which works because its titles
   are short; a homelab page is called "Warpgate: the gate Jeremy comes through"
   and one line would cut it mid-word.
   The second line is NOT reserved. It was, briefly, to keep every body the
   same height -- but the grid already equalises a row, and reserving a line
   that is usually empty added twenty pixels of nothing to every card. Seen
   only by putting this wall beside the reference at the same width: mine was
   visibly looser and that was most of the reason. What made rows ragged was
   the waiting badge sitting in the body, and that now rides the picture. */
.tiles .t{font:500 var(--text-md)/1.25rem var(--sans);
  overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;
  -webkit-box-orient:vertical}
/* Anything waiting on Jeremy is the one thing on a tile that should interrupt
   him, so it is the only coloured element and it sits above the metadata. */
/* The preview and anything sitting on top of it. */
.tiles .frame{position:relative;display:block}
/* The one thing on this wall that should be legible without reading. Solid, on
   the picture, bottom-left where the eye lands after the thumbnail -- and out
   of the body, so it cannot make its tile taller than the row.
   Solid rather than tinted BECAUSE it sits on a page render: a 10% wash over
   arbitrary content is legible on some pages and invisible on others, which is
   the one thing this badge may never be. */
.tiles .wait{position:absolute;left:.6rem;bottom:.6rem;z-index:1;
  font:600 var(--text-2xs)/1rem var(--sans-system);
  letter-spacing:.01em;color:var(--on-now);background:var(--now-solid);
  border-radius:.3rem;padding:.24rem var(--space-45);
  box-shadow:var(--shadow-badge)}
/* And the card says so at its edge, so a wall scanned at arm's length still
   sorts itself. One hairline, not a thick rule: it should register, not shout
   over the pinned tile next to it. */
.tiles > li.asking > a{border-color:var(--now)}
.tiles .m{display:flex;align-items:center;gap:var(--space-4);flex-wrap:wrap;
  font:var(--text-xs)/1rem var(--sans-system);
  color:var(--muted);margin:auto 0 0}
.tiles time{font:inherit;color:var(--muted);white-space:nowrap}
.tiles .dot{color:var(--muted);opacity:.6}
/* The pin marker ends the meta row, as in the reference. It FLOWS in the row
   rather than being positioned onto it: absolutely positioned at the tile's
   bottom-right it landed below the date's baseline and rendered as a speck of
   dirt on the screen -- rendering the wall and looking at it is what found
   that, and it read as correct in the stylesheet.
   It carries the word as well as the glyph: at this size a lone pin is not
   recognisable as a pin, and the word is also what a screen reader gets. */
/* The pin BUTTON on a tile -- the reference's 24x24, in the meta row. It is
   the indicator and the control at once: this wall used to show a "Pinned"
   label and hide the action in the menu, so pinning took two clicks and a
   read. A sibling of the tile's <a>, like the dots, because a button inside a
   link is invalid and the link swallows the click. */
.pinbtn{position:absolute;margin:0;line-height:0}
/* On a TILE it sits in the meta row; on a ROW it sits beside the dots. */
.tile-wrap > .pinbtn{right:.75rem;bottom:.7rem}
.row-wrap > .pinbtn{right:2.4rem;top:50%;transform:translateY(-50%)}
/* FULL OPACITY. This shipped at .5, which computes to 1.76:1 against a white
   card -- an icon wants 3:1 and that is below even the text-on-decorative bar.
   Jeremy's report was "I still don't see the pin", and he was right: it was
   not subtle, it was invisible. At 1 it is 3.59:1 light and 5.8:1 dark.
   Fading a control to hint that it is secondary only works while it can still
   be seen; past that it is just absent. */
.pinbtn button{display:flex;align-items:center;justify-content:center;
  width:24px;height:24px;padding:0;border:0;border-radius:6px;cursor:pointer;
  background:transparent;color:var(--muted);
  transition:background .12s,color .12s}
.pinbtn button:hover{background:var(--chip);color:var(--ink)}
.pinbtn button .mi{width:.9rem;height:.9rem;opacity:1}
/* Pinned: on, accented, and never faded -- it is state now, not an affordance
   waiting to be noticed. */
.pinbtn.on button{opacity:1;color:var(--accent);background:var(--accent-soft)}
.pinbtn.on button:hover{color:var(--accent-ink)}
/* The meta row leaves room for it rather than running underneath. */
.tiles .m{padding-right:1.9rem}

/* A pinned tile leads the wall; the accent edge says why, without shouting. */
.tiles > li.pinned > a{border-color:var(--accent)}
.empty{color:var(--muted);padding:2rem 0}
.foot{color:var(--muted);font-size:var(--text-sm);padding:2rem 0 var(--space-10)}

/* --- the rename dialog -------------------------------------------------------
   :target, not <dialog>. A real dialog needs showModal() and this gallery works
   with scripts off -- a rename that exists only when JavaScript ran is a rename
   that is missing on the day something else on the page threw. The fragment
   does the whole job and costs nothing in gallery.js, which has a size budget.
   Hidden by default and shown when the URL names it; the backdrop is a link
   back to the page, so clicking away closes it exactly as it should. */
.dlg{display:none}
.dlg:target{display:block;position:fixed;inset:0;z-index:100}
.dlg-back{position:absolute;inset:0;background:var(--backdrop);
  backdrop-filter:blur(2px)}
.dlg-card{position:relative;margin:12vh auto 0;max-width:26rem;
  width:calc(100% - 2rem);background:var(--card);border:1px solid var(--line);
  border-radius:12px;box-shadow:var(--shadow-dialog);
  padding:1.15rem 1.25rem var(--space-10)}
.dlg-card h2{margin:0 0 .8rem;font:500 1rem/1.4 var(--sans-system);color:var(--ink);letter-spacing:0;text-transform:none}
.dlg-card input{font:inherit;font-size:.95rem;width:100%;padding:var(--space-5) var(--space-6);
  border:1px solid var(--line);border-radius:.5rem;background:var(--paper);
  color:var(--ink)}
.dlg-card input:focus{outline:2px solid var(--accent);outline-offset:1px}
.dlg-actions{display:flex;justify-content:flex-end;gap:var(--space-5);margin:var(--space-10) 0 0}
.btn{font:inherit;font-size:var(--text-md);cursor:pointer;text-decoration:none;
  display:inline-flex;align-items:center;border:1px solid var(--line);
  border-radius:.5rem;padding:var(--space-4) .8rem;background:var(--card);color:var(--ink)}
.btn:hover{border-color:var(--line-hover)}
.btn.primary{background:var(--accent);border-color:var(--accent);
  color:var(--on-accent)}
.btn.primary:hover{filter:brightness(1.06)}
.empty a{color:var(--accent-ink)}
.older{margin:1.5rem 0;text-align:center}.older a{color:var(--accent-ink)}

/* --- the controls row -------------------------------------------------------
   Its own row beneath the title, 16px below it and 32px tall, which is the
   reference's rhythm measured: title row top 48 height 48, controls top 112
   height 32. They used to share the title's line, which is what made the
   header read as a toolbar someone had run out of room on. */
.controls{display:flex;align-items:center;gap:var(--space-10);flex-wrap:wrap;
  min-height:32px;margin:var(--space-10) 0 2rem}
.cright{display:flex;align-items:center;gap:var(--space-6);margin-left:auto}
.tabs{display:flex;align-items:center;gap:.15rem;flex-wrap:wrap}
.tab{display:inline-flex;align-items:center;gap:var(--space-4);height:32px;
  padding:0 var(--space-75);border-radius:8px;text-decoration:none;color:var(--muted);
  font:500 var(--text-md)/1.25rem var(--sans-system)}
.tab:hover{color:var(--ink);background:var(--card)}
.tab.on{color:var(--ink);background:var(--card);
  box-shadow:inset 0 0 0 1px var(--line)}
.tab .tn{font-size:var(--text-xs);color:var(--muted);background:var(--paper);
  border-radius:999px;padding:.05rem .36rem;box-shadow:inset 0 0 0 1px var(--line)}
.tab.on .tn{background:var(--paper)}

/* Search. A GET form, so a search is a URL he can keep. */
.find{display:flex;align-items:center;gap:var(--space-4);height:28px;margin:0;
  padding:0 var(--space-5);border:1px solid var(--line);border-radius:7px;
  background:var(--card)}
.find:focus-within{border-color:var(--accent)}
.find .mi{width:.85rem;height:.85rem;opacity:.55;flex:0 0 auto}
.find input[type=search]{font:inherit;font-size:var(--text-sm);border:0;outline:0;
  background:transparent;color:var(--ink);width:9rem;min-width:0;padding:0}
.find input[type=search]::-webkit-search-cancel-button{display:none}
.clearq{text-decoration:none;color:var(--muted);font-size:1rem;line-height:1;
  padding:0 .1rem}
.clearq:hover{color:var(--ink)}
@media (max-width:40rem){
  .find input[type=search]{width:6rem}
  .cright .count{display:none}
}

/* --- archived ---------------------------------------------------------------
   A tab of its own since 21 Sep, on Jeremy's word: it was a <details> fold at
   the foot of the wall, under everything else, which is where you put things
   you would rather were not read. The three states a page can be in -- on the
   wall, archived, deleted -- are three tabs in one row now.

   What survived the move is the SKIN. A page off the wall must not look like
   one on it, whichever tab reached it: the pictures recede, the type greys,
   and both come back on hover for anything he actually reaches for. */
.archived-body .shot,.archived-body .rshot{opacity:.55;filter:saturate(.65)}
.archived-body .t,.archived-body .rt{color:var(--muted)}
.archived-body .tiles > li > a,.archived-body .row{background:transparent}
.archived-body .tiles > li > a:hover .t,
.archived-body .row:hover .rt{color:var(--ink)}
.archived-body .tiles > li > a:hover .shot,
.archived-body .row:hover .rshot{opacity:1;filter:none}
.archived-body .daygroup:first-child{margin-top:0}

/* --- a newer version is ready ------------------------------------------------
   FIXED, not inserted into the flow: the page must not move under his cursor
   while he is reading it, and a button that slides as he reaches for it is the
   same fault as the refresh he rejected. Bottom centre, out of the way of the
   page bar and the comments drawer, and it only ever appears because something
   actually changed. */
.newer{position:fixed;left:50%;transform:translateX(-50%);bottom:1.1rem;z-index:40;
  display:flex;align-items:center;gap:var(--space-6);max-width:min(92vw,34rem);
  padding:.55rem var(--space-6) .55rem .9rem;border:1px solid var(--line);
  border-radius:.7rem;background:var(--card);color:var(--ink);
  box-shadow:var(--shadow-toast);
  font:var(--text-sm)/1.4 var(--sans-system)}
.newer button{padding:var(--space-35) .65rem;cursor:pointer;border-radius:.45rem;
  border:1px solid var(--accent);background:var(--accent);color:var(--on-accent);
  font:500 var(--text-sm)/1.25 var(--sans-system)}
.newer button.ghost{background:var(--chip);color:var(--ink);border-color:var(--line)}
/* Undo after Resolve or Delete: over the hover card, and on a phone above the comments
   panel (z-index 45), which would otherwise cover it. */
.ctoast{z-index:75;width:max-content}
.ctoast button{white-space:nowrap}
@media (max-width:40rem){body.cpanel-open .ctoast{bottom:9.5rem}}

/* --- the list view ---------------------------------------------------------
   Measured off the reference's own list: a 12px/17px weight-500 muted heading
   with 6px 12px padding, and a 40px row whose title is 14/20 at weight 400 --
   LIGHTER than the card title, because in a list the title is the only thing
   and does not need to win against anything. */
.daygroup{font:500 var(--text-xs)/1.0625rem var(--sans-system);color:var(--muted);margin:1.3rem 0 .15rem;padding:.375rem var(--space-75)}
.daygroup:first-child{margin-top:0}
.rows{list-style:none;margin:0;padding:0}
.row-wrap{position:relative;margin:0}
/* 52px, measured off the reference's own row -- the 40 this used came from an
   inner element of theirs, not the row. Room on the right for the pin and the
   dots, which sit over it as siblings of the link. */
.row{display:flex;align-items:center;gap:var(--space-75);min-height:52px;
  padding:.25rem 4.6rem .25rem var(--space-5);border-radius:.6rem;
  text-decoration:none;color:var(--ink)}
.row:hover{background:var(--card)}
/* The type-icon slot. Types do not exist yet, so it carries the page's own
   thumbnail -- already rendered, and more use than a generic glyph. */
.rshot{flex:0 0 auto;width:36px;height:36px;border-radius:.45rem;
  object-fit:cover;object-position:top center;background:var(--paper);
  border:1px solid var(--line)}
.rshot.none{display:flex;align-items:center;justify-content:center}
.rshot.none .mi{width:1rem;height:1rem;opacity:.3}
.rt{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap;font:400 var(--text-md)/1.25rem var(--sans-system)}
.rmeta{flex:0 1 auto;display:flex;align-items:center;gap:.55rem;
  font:var(--text-xs)/1rem var(--sans-system);
  color:var(--muted);white-space:nowrap}
/* In a row the badge is inline rather than laid over a picture, so it goes
   back to being tinted -- there is no arbitrary page render underneath it to
   be illegible against. */
.rows .wait{position:static;box-shadow:none;background:transparent;
  color:var(--now);border:1px solid currentColor;padding:.1rem .36rem}
.rows .setaside{color:var(--muted);font-size:.7rem;margin-left:var(--space-4)}
.row-wrap .menu{position:absolute;top:50%;right:.35rem;transform:translateY(-50%);
  z-index:5}
.row-wrap .menu > summary{display:flex;align-items:center;justify-content:center;
  width:32px;height:32px;background:transparent;border:0;border-radius:8px;
  line-height:0}
.row-wrap .menu > summary:hover,.row-wrap .menu[open] > summary{
  background:var(--chip)}
.row-wrap .menu[open]{z-index:30}
.row-wrap.asking .row{box-shadow:inset 2px 0 0 var(--now-solid)}
/* SELECT MODE (folders design 3.3): a checkbox per page on the corner where the dots were,
   inside one form; the bar is stuck to the foot of the screen so it is under his thumb.
   It is .pickbar, never .selbar: that is the comment bar's class, this is the same
   stylesheet, and sharing it once made the comment bar sticky and off screen
   (tests/test_css_layout_clash.py). */
.sel-pick{position:absolute;z-index:6;margin:0;display:flex;align-items:center;
  justify-content:center;cursor:pointer}
.sel-pick input{width:22px;height:22px;margin:0;accent-color:var(--accent)}
.tile-wrap > .sel-pick{top:10px;left:10px;width:40px;height:40px;background:var(--chip);
  border-radius:8px}
.row-wrap > .sel-pick{top:50%;left:0;width:44px;height:44px;transform:translateY(-50%)}
.row-wrap.sel .row{padding-left:2.9rem}
.pickbar{position:sticky;bottom:0;z-index:50;display:flex;flex-wrap:wrap;gap:var(--space-5);
  align-items:center;padding:var(--space-6) var(--space-75);margin-top:var(--space-10);background:var(--card);
  border:1px solid var(--line);border-radius:12px;box-shadow:var(--shadow-dock)}
.pickbar .btn{min-height:40px}
.selnote{margin:var(--space-5) 0;color:var(--muted);font-size:var(--text-md)}
/* WHAT GOES FIRST WHEN THERE IS NO ROOM. A list is scanned for titles, so the
   title wins and the metadata yields -- in order: the agent, then the waiting
   badge (the amber edge on the row still says a question is there), then the
   time. Rendered at 390px, where the badge had pushed one row's title out
   COMPLETELY: a row with no title is not a row.
   `.rmeta` may also shrink now; it was flex:0 0 auto, which is what let it
   take the whole width and leave the title nothing. */
.rmeta{min-width:0}
/* WHICH SESSION, and the brief for it was "make it subtle in the design and
   look good" (Jeremy, 21 Sep). So: the monospace face, because it is an
   identifier and reads as one; a step smaller than the meta row it sits in;
   and --muted, the token the meta row already uses, NOT something fainter.
   Hierarchy here comes from size and face, never from dropping contrast: I
   made the pin invisible on this same wall by taking --muted to .5 opacity,
   which measures 1.76:1, and called it "subtle". Subtle is a smaller,
   different-looking thing you can still read. No border, no chip, no fill.

   NO SEPARATOR OF ITS OWN. The meta row already joins its parts with _SEP,
   and the ::before middot I first wrote here both duplicated that and was
   malformed -- the escape for U+00B7 with no terminating space, so CSS swallowed the next
   characters and every tile rendered a literal glyph-and-"b7". Invisible to
   the whole suite; obvious the moment the wall was rendered and looked at. */
.sess{font:var(--text-2xs)/1 var(--mono);color:var(--muted);letter-spacing:.02em}
/* First to go when the row narrows: the seat name answers "whose" and this
   only answers "which of theirs", which is the finer question and the one a
   phone has no room for. */
@media (max-width:52rem){.rmeta .sess{display:none}}
@media (max-width:46rem){.rmeta .who{display:none}}
@media (max-width:34rem){
  .rows .wait{display:none}
  .rmeta time{display:none}
}

/* The view toggle. Sized to the reference's 28px control. */
.vtoggle{display:inline-flex;align-items:center;justify-content:center;
  width:28px;height:28px;border-radius:7px;border:1px solid var(--line);
  color:var(--ink);background:var(--card);text-decoration:none}
.vtoggle:hover{border-color:var(--accent);color:var(--accent-ink);
  background:var(--chip-hover)}
.vtoggle .mi{width:.95rem;height:.95rem;opacity:.85}

/* --- deleted, and the way back ---------------------------------------------
   Its own view, not a fold under the wall: the wall answers "what is there",
   this answers "what am I about to lose", and a deleted page sitting anywhere
   near the live ones is how "deleted" stops meaning anything. */
.binnote{color:var(--muted);font-size:var(--text-sm);margin:0 0 var(--space-10);max-width:40rem}
.rows.bin .rshot.none .mi{opacity:.4}
.left{font-variant-numeric:tabular-nums}
/* The one about to go says so. Counted DOWN, not up: "deleted 4 days ago" is a
   fact about the past, and this list is read for a decision about the future. */
.left.soon{color:var(--now-solid);font-weight:600}
.restore{display:inline-flex;align-items:center;gap:var(--space-3);font:inherit;
  font-size:var(--text-xs);cursor:pointer;border:1px solid var(--line);border-radius:.4rem;
  background:var(--card);color:var(--ink);padding:var(--space-2) var(--space-45)}
.restore:hover{border-color:var(--accent);color:var(--accent-ink)}
.restore .mi{width:.8rem;height:.8rem}
.rows.bin form{margin:0}

/* Destroy. The only red in the interface, and the only control that asks you
   to type something -- not because a second click is meaningful, he clicks
   through those, but because this is the one operation in the service that can
   lose something he said, and the words have to be in front of him at the
   moment he commits to it. */
.mdanger{border-top:1px solid var(--line);margin-top:var(--space-3);padding-top:var(--space-3)}
.mrow.danger{color:var(--danger)}
.mrow.danger:hover{background:var(--danger-soft);color:var(--danger)}
.destroyform{padding:var(--space-6);display:flex;flex-direction:column;gap:var(--space-5)}
.destroyform p{margin:0;font-size:var(--text-sm);color:var(--muted);line-height:1.45}
.destroyform input{font:inherit;font-size:var(--text-sm);padding:var(--space-3) var(--space-45);
  border:1px solid var(--line);border-radius:.4rem;background:var(--paper);
  color:var(--ink);width:100%}
.destroyform .danger{font:inherit;font-size:var(--text-sm);font-weight:600;
  cursor:pointer;border:1px solid var(--danger);border-radius:.4rem;
  background:transparent;color:var(--danger);padding:var(--space-3) var(--space-5)}
.destroyform .danger:hover{background:var(--danger);color:var(--on-danger)}
"""
# The standard look's stylesheet. What a page carries is `_css()`: this, with the install's
# theme block between the standard `:root` and the rules (so a themed value wins, and the
# rules still read `var(--name)`).
_CSS = design.ROOT_CSS + _RULES
_themed: tuple[object, str] | None = None


def _css() -> str:
    """The gallery's stylesheet for the theme in force: `design.ROOT_CSS + theme.css() +
    _RULES`. With no theme it is `_CSS`, byte for byte. Rebuilt only when the theme object
    in force changes (compared by identity: a Theme holds dicts and has no hash)."""
    global _themed
    active = theme.active()
    if active is None:
        return _CSS
    held = _themed
    if held is None or held[0] is not active:
        held = _themed = (active, design.ROOT_CSS + active.css() + _RULES)
    return held[1]


# On every page `_shell` makes, whatever else it loads: the menus close on a click away
# (`_MENUS_JS`), so a page cannot have a menu that does not.
_MENUS_TAG = '<script src="/menus.js" defer></script>'

# HOW LONG A MOVE HOLDS A POINTER'S PRESS BACK, for /gallery.js and /comments.js alike (`g` is one
# thing that waits: `until`, and `own`, see below). A page can move a button and then keep this
# window's one thread busy with a huge message. Two things follow. A press waits in the queue
# meanwhile, so it is judged by when it was made (`timeStamp`), not by when it is heard. And the
# reader sees the move only once it is drawn, so the pause runs again from there: the second
# animation frame after it (`asked` until then).
#
# Neither may leave a button waiting for good. A tab in the background gets no frames, and on some
# machines events carry another clock (an older browser's epoch times, a clock that ran on in
# sleep). So where our clock says the wait is over, but the move is not drawn or the press's own
# time is too early or cannot be read, that press is refused and the pause runs once more (`own`):
# one press too many, never a button that cannot be pressed. No timer.
#
# After that refusal a press counts when it was made half a second later. `own` is that moment on
# the events' clock: the refused press's own time, how long it had waited in the queue (over ten
# seconds is another clock, not a queue), and the pause. By our clock alone, presses made just
# after a move counted when a slow machine took half a second to work through the queue. And as
# long as the move is not drawn, a press that waited in the queue does not count: the thread was
# busy, so the reader still sees the old place.
_WAIT_JS = """function now(){return performance.now()}
function wait(g,ms){
  function start(){g.until=Math.max(g.until,now()+g.ms);g.own=false}
  g.ms=Math.max(g.ms||0,ms);start();
  if(g.asked||typeof requestAnimationFrame!=="function")return;g.asked=true;
  requestAnimationFrame(function(){requestAnimationFrame(function(){
    g.asked=false;start();g.ms=0})})}
function early(g,e){var t=now(),at=e.timeStamp||NaN,d=t-at;d=d>0&&d<1e4?d:0;
  if(t<g.until)return true;
  if(g.own)return at<g.own||g.asked&&d>50;
  if(!g.asked&&at>=g.until&&at<=t+100)return false;
  g.own=at+d+500||true;g.until=t+500;return true}
"""

# What /gallery.js and /inbox.js say in a question's card when a press did not count.
_AGAIN_JS = """// The line takes no room (`.lostpress`), so it moves nothing. In a card whose upper edge is
// out of sight it stands where the card comes into sight, under the gallery's bar.
function again(el,words){
  var p=el.querySelector(".lostpress"),r=el.getBoundingClientRect();
  if(!p){p=document.createElement("p");p.className="lostpress";p.setAttribute("role","status");
    el.appendChild(p);el.addEventListener("input",function(){p.remove()},{once:true})}
  p.textContent=words;
  p.style.top=Math.max(0,Math.min(56-r.top,r.height-24))+"px";
}
"""

# A press waits once the window has the focus again, for /gallery.js and /inbox.js alike: "THE WINDOW
# COMES BACK" above `_GALLERY_JS`. Around it each has `iframe` (the page's frame, or nothing), `press`,
# `STILL` (the pause), `PARTS`, `asked` (a press's question) and `group` (what a press is for; under 0:
# nothing that waits).
_BACK_JS = """// THE WINDOW COMES BACK: see above this script.
var back={until:0,own:true},keys={until:0,own:true},away=!focused(),blind=false,ticked=true,tick=now(),ticks=0,bad=false;
function pause(){bad=true;press=null;wait(back,STILL);wait(keys,800)}
function focused(){return !document.hasFocus||document.hasFocus()}
// `n`: 1 a press, 2 the watch, 3 the focus.
function here(n){var t=now(),h=focused();
  if(h?ticks&&(ticked?t-tick>STILL&&(n===3||document.activeElement===iframe):n&1):!blind)away=true;
  if(h)blind=false;
  if(n)ticked=true;
  if(ticked)tick=t;
  if(away&&(h||n===1)){away=false;blind=!h;pause()}
  return h}
function beat(ms){clearTimeout(ticks);ticks=setTimeout(function(){
  if(here(2)&&ms&&document.activeElement!==iframe)ticks=0;else beat(100)},ms)}
if(document.activeElement===iframe)beat(0);
window.addEventListener("blur",function(){ticked=false;beat(0)});
window.addEventListener("focus",function(){if(!ticks)away=true;if(focused())here(3)});
document.addEventListener("ream-wait",pause);
["keydown","keyup"].forEach(function(n){window.addEventListener(n,function(e){var t=e.target,d=n==="keydown";
  if(d){here(1);if(!e.repeat)bad=early(keys,e)}
  if(!bad||(e.key===" "?typeof t.selectionStart==="number":e.key!=="Enter")||group(t,1)<0)return;
  if(d)stop(e,EARLY);else e.preventDefault()},true)});
// The button a press is on: a label and its field are one.
function pressed(t){var l=t&&t.closest?t.closest("label"):null;
  return l?l.control||l:t&&t.closest?t.closest(PARTS):null}
var EARLY="That was a little early. Please press again.";
function stop(e,say){var el=asked(e.target);e.preventDefault();e.stopImmediatePropagation();
  if(el)again(el,say);else document.dispatchEvent(new CustomEvent("ream-say",{detail:say}))}
"""

# Served from 'self' at /gallery.js (script-src 'self' above; no inline script, no
# CDN, no framework, no dependency). One file, single-digit KB, so the CSP change
# stays a one-liner and there is nothing to bundle.
#
# What it does, and no more:
#  - Reads the iframe's OWN `src` for the content origin to check incoming messages
#    against -- never trusts a hostname the page reports, only the one the gallery
#    itself already put in that `src` attribute (`content_url`, in `detail()` below).
#  - Accepts a message only from `iframe.contentWindow` at that exact origin: both
#    `event.source` and `event.origin`, not either alone.
#  - Sizes the iframe to a reported height, but ONLY when it is a finite number
#    at least 200 and at most 100000 (clamped, not dropped, above that; below 200
#    the scripts-off floor stands) -- anything else is ignored and the last good height (or
#    the CSS default, .sheet iframe{height:78vh}, before the first one ever arrives)
#    stands. A page that reports a billion pixels gets nothing.
#  - Moves an already-rendered `[data-decision-id]` block onto the sheet, absolutely
#    positioned at a reported slot's rect, but ONLY when that id is already one of
#    the elements the gallery rendered from the decisions IT loaded for this artifact
#    -- a `Map` built once from the DOM, never a lookup keyed on the reported value.
#    A slot for an id not in that map, or a second slot for an id already placed this
#    message, is silently ignored -- first one wins, same as the id check.
#  - A decision never reported drops out of this loop entirely and stays exactly
#    where the server rendered it, in the block above the page: the default, not a
#    failure. One already positioned, whose slot then stops being reported, is left
#    where it last was rather than snapped back -- nothing here ever un-positions a
#    block.
#  - The whole handler is one try/catch: a malformed message must never throw into
#    Jeremy's own signed-in tab, whatever an agent's page sends.
#  - Asks this origin every twenty seconds whether the page in front of him has
#    been republished, and if it has, OFFERS the new one (homelab-ij8.74).
#
#    His own ruling, 19 Sep, choosing (b) over refreshing under him: tell him a
#    newer version exists and wait for him to say when. A page that changes
#    mid-sentence is worse than a stale one, and much worse with a question on
#    it. So nothing here ever reloads by itself; the bar is `position:fixed`,
#    so the page never moves under the cursor while he is reaching for a
#    button; and `told` remembers what has been offered, so dismissing is final
#    for that version while a newer one still speaks up.
#
#    It does not poll while the tab is hidden -- a wall of forgotten tabs
#    polling in the background is exactly the "hard enough to matter" the bead
#    rules out -- and the route it asks returns one integer from one indexed
#    row, no body and no join.
#  - Lifts a control ONLY where the stylesheet leaves it positioned, and asks
#    that question with `matchMedia("(min-width:56rem)")` -- the stylesheet's
#    own query, in the stylesheet's own unit.
#
#    22 Sep 2026, and it cost Jeremy two answerable questions. This script used
#    to compare `window.innerWidth>=896` against a stylesheet that un-lifts
#    below `56rem`, on the strength of "56rem = 896px" -- true only while the
#    root font size is 16px. Chrome's own "Font size: Large" is 20px, which puts
#    that breakpoint at 1120px, and for every window width in the band between
#    the two the script lifted a control that the stylesheet immediately forced
#    back to `position:static;width:auto`. The block fell out below the framed
#    page, and the height measured for it was still reported, so the page
#    reserved exactly that much room in the slot: a control-sized hole with the
#    control somewhere else. On the operator's board he saw a question, its
#    "asked at" line, and then blank white space where the buttons belong --
#    and a question whose buttons silently do not appear is worse than one that
#    says it cannot show them.
#
#    Two rules now, and they cannot drift apart: the query above, and a
#    stylesheet media query at `max-width:55.99rem` that is its exact
#    complement, so the boundary width belongs to one of them and not both.
#  - Lifts NOTHING while the frame is not showing the whole page, and clamps an
#    over-tall page instead of refusing its height outright.
#
#    22 Sep 2026, the second half of the same morning's fault and the one that
#    actually bit the operator's board. A lifted control is positioned at the
#    slot's PAGE coordinate, inside `.sheet`, which is `overflow:hidden`. That is
#    sound only while the frame is as tall as the page -- which is the normal
#    case, because this handler sizes it to the height the page reports. It used
#    to refuse any height over 20000px outright: the frame then kept its
#    scripts-off `78vh` floor and became a small scrolling window, every slot
#    coordinate below it pointed outside the sheet's box, and the controls were
#    clipped away -- while their measured heights were still reported, so the
#    page reserved a hole for each one. Jeremy saw a question with an empty
#    six-hundred-pixel void under it, and an INNER SCROLLBAR on the frame, which
#    is the tell: this handler sizes the frame so the outer page scrolls, so a
#    scrollbar inside it means the height was refused. The operator's board is
#    about 25,000px of aggregated decisions, and the ceiling was 20,000.
#
#    So: clamp rather than refuse (more of the page is visible either way), and
#    carry `fits` into the lift, because coordinates past the clamp point at
#    nothing. When it does not fit, the controls stay above the page where the
#    scripts-off layout keeps them -- readable, answerable, and no hole.
#  - And a net under that coupling: a block that reports `position:static` once
#    it is on the sheet was un-lifted by some rule anyway, so it goes back to
#    the parent it came from and NO size is reported for it. A control in the
#    wrong place is readable and answerable; an invisible one over a reserved
#    hole is the failure this whole arc exists to prevent.
#  - A window narrowed after the page loaded (a phone turned to portrait) puts every
#    lifted block back where it came from and sends an empty size list, so the
#    page's slot stops holding room open. Without that the block stayed at the foot
#    of the sheet, under a frame with a blank hole where it had been.
#  - A frame whose pass is spent says so (`content.expired_page`), and this asks
#    the gallery's own origin for a fresh one and re-points the frame
#    (homelab-ij8.101). A pass is good once, and browsers re-request a frame's
#    last URL on reload (Firefox) and back/forward (Chrome), so this is the
#    ordinary path, not an error path. Capped at three in a row -- reset by the
#    first real state message -- so a pass that can never work (a deleted page,
#    a clock gone wrong) cannot turn into a loop against the server; the frame
#    then shows the expired page's own words, which name what to do. The new
#    src must be on the SAME content origin the frame already has, so nothing
#    this fetch returns can point the frame anywhere else.
# `frameScroll`: on an iPhone a swipe over the frame went to the frame's own
# scroller, which had nothing to scroll, so the gallery page did not move and
# Jeremy could scroll a page only from below it (2 Nov 2026, runcove-5t3oj.62).
# Once the frame holds the whole page it is told it has nothing to scroll
# (`scrolling="no"`), and the swipe scrolls the gallery. It keeps scrolling when
# it does not hold the whole page: before the first height arrives (the 78vh
# floor), past the cap, when the page is wider than its frame (the right of it
# would be unreachable; the shim reports `wide`), and in fullscreen (100vh).
# `vp`: a page that declares `<meta name="ream-frame" content="viewport">` (the shim
# reports `frame:"viewport"`, `pageframe`) sizes itself from the window, so sizing the
# frame to it fed back until the cap (16 Nov 2026, a claude.ai artifact: a blurry
# canvas, its text far below, fixed buttons off-screen). For it the frame is the
# window's height less the gallery bar's, follows the window, scrolls itself, and the
# page's height reports are ignored; it carries `data-frame="viewport"` so
# /comments.js treats it as it treats full screen. Decision controls are not lifted
# onto it (page coordinates move as it scrolls): they stay above the page, and the
# page is told to reserve no room. Full screen still wins (100vh, !important).
# On a touch screen or a narrow one (`touchy`: a coarse pointer, or below the lifting
# breakpoint) the frame leaves up to 96px of that to what the gallery has above and below
# it (`strip`), so wherever the gallery is scrolled a strip of it shows beside the frame: an
# iPhone sends a swipe over a frame that scrolls to the frame, and it does not pass the
# swipe on, so with nothing but frame under the bar the questions above it could be reached
# only from the 48px bar. Only what stands in the page's flow counts (a question, the strip
# of changes, the settled questions); the comments panel, the cards and the toasts lie over
# the window and need no swipe. With less than 96px of it the strip is as high as that, and
# with nothing there is no strip and the frame ends where the window ends (2 Jan 2027: the
# strip was there always, and empty on most pages). The room the gallery keeps at its own
# foot, and above questions that are not there, then goes as well. A form's Submit bar is
# fixed to the window's foot, so the frame ends above it and not under it. With something below
# the page the bar lies over the strip, so the higher of the two counts. The frame is never under
# 200px: in a window too low for that and a tall bar, a scroll brings its end out from under it.
#
# A question, a form or a line can come and go while the page is open: the sizes of <main> and
# of the Submit bar are watched. What is measured is never the frame's own height, so the
# new height gives the same answer again and there is no loop.
#
# `land`: after Send, or by a link to a question, the card has only now got its place, and
# the page still grows for a moment, so one jump would end short of it. The view goes along
# for five seconds at most, and no longer once the reader has scrolled or is typing. Only
# the window is scrolled: `scrollIntoView` also scrolls the inside of the sheet, as long as the
# question hangs over its end, and when that snaps back the browser moves the window along,
# which looked like the reader's hand. A page that gets shorter takes the view with it too.
#
# The heights sent back (`place`):
# Tell the page how tall each control it asked for actually turned out,
# so its slot can reserve exactly that room. Without this the control is
# positioned over content that never moved aside and the page reads as
# broken. This is the COMPLETE set of slots filled this round, not just
# the ones whose number moved: a slot the page still marks but nothing
# fills any more -- a withdrawn question, which is no longer anchorable --
# must collapse rather than leave a reserved gap, and the page can only
# know that from a list it can diff against its own marks.
#
# Sent only when the whole set differs from the last one sent, which is
# what keeps this from oscillating with the watcher on the page's side:
# the page reserves room, its height changes, it reports again, the
# controls measure the same, the set is identical, nothing is sent.
# What the third refused press in a row says (`say`): a key's press always counts, and a question
# the reader has to answer (it has an id and a form, and is not done) stands in the Inbox too,
# where no page can move it; that is what helps with only a phone. A review, a settled question
# and the gallery's other buttons have no second place, so nothing is promised for them. A
# reload brings the same page back, so nobody is told to try one.
#
# NO POINTER'S PRESS ON WHAT HAS JUST MOVED. The page says where the questions stand and wrote
# their words, so it could put a button under the pointer as the reader presses. Where every
# card, option and button stands on the screen, and how large it is, is measured before and
# after a report is applied, in one turn. More than half a pixel is a move: less is rounding,
# and it is taken from where the thing stood last, so small steps add up. A move of one is a
# move of all, because a card that leaves uncovers what is under it. For a moment after it a
# pointer's press on a question does nothing and says so; a key's press goes where the focus
# is, and counts. What the reader's own press or typing changes is no move (`look(0)`).
#
# THE WINDOW'S SCROLLING IS A MOVE TOO, whoever did it: a script in the frame can scroll its own
# element into view, and the browser takes this window along and does not say who asked. A
# reader scrolls all day, so the pause after it is as short as is safe: a hand already on its
# way to a button can be held back only when the eye has seen the change about a quarter of a
# second before, a little more for some; with a screen's and a touch's own delay that makes
# 350 ms from the last movement. A scroll not yet announced is found by measuring at the press.
#
# THE WINDOW COMES BACK (`back`, `here`). Another window can lie over a button and close at the first
# press on it; the second press of a double click then lands on the button. So after the window
# got the focus back every press waits as after a move, a key's too: it goes to whichever window
# has the focus. A press that finds the window still without the focus is refused, once, and the wait
# begins there (`blind`: never twice in a row, should a browser always say it has none).
#
# No event tells of it. While the page's own frame has the focus, this window hears nothing when
# another one takes it and nothing when it comes back; `focus` comes after the pointerdown (measured in
# Chromium, Firefox and WebKit). Only `document.hasFocus()` tells the page's frame (true) from another
# window (false). So it is asked every 100 ms, but only from this window's `blur` until something of
# its own has the focus again (`beat`); that asks the server nothing. A look that came more than half a
# second late (`tick`), or not at all between `blur` and `focus` (`ticked`), says that this thread was
# kept busy meanwhile: that counts as having been away. Never judged inside `blur` itself: there
# Firefox says false on the way to the frame as well.
#
# A `focus` while nothing is asked (`ticks` is 0) had no `blur` before it, so nobody saw the window
# go: that counts as having been away too. In a trial with real windows Chromium sent no `blur` when
# the page's first other window opened, though `hasFocus()` was false. From the page's frame to
# this window it never comes to that: the asking runs as long as the frame has the focus.
#
# A late look counts against a press only while the page's frame is the active element. Once a press
# has given this window the focus of its own, `blur` and `focus` tell of every other window, and a
# press refused for a late look must not be refused again for the next one: with a busy thread the
# button would never work. For the same reason a press settles a `blur` nobody had looked at yet.
# So no refusal starts the wait again by itself; what still can is a drawing that comes late
# (`_WAIT_JS`), once.
#
# A key held down goes on in this window, so a repeat fares as the key's first press did (`bad`).
# Its first repeat comes 510 to 600 ms after the window is back, and not every browser marks it as
# one, so keys wait 800 ms (`keys`).
#
# `ream-wait` starts the same wait where a button that stays in its place comes to send (`undoToast`
# in /comments.js).
#
# Judged by where it began: a press that began on this button, when it had stood long enough,
# was meant for it.
#
# The groups that are watched (`watch`), beside the questions:
# The card a comment is written in counts with the questions, since it stands over the page like
# them, and with the panel where it is a sheet over that.
# The comments panel: the page's order of marks sorts it again, and its reports put lines and
# unfinished comments in it. The window's scrolling does not move it, so it waits only for what
# the page or a refresh did (`least`): /comments.js says so in the same turn (`ream-look`). Any
# other change in it is the reader's own (a row opened, the list scrolled) and is taken in
# without a pause.
# The gallery's other buttons on and over the page (`REST`): Remove on words not sent, Hide here,
# a form's Submit and its sheet, a toast's Undo, Show it. They stand in the page's flow or at the
# window's edge, so scrolling counts, and so does a card that lay over one. The script that brings
# one up for something the reader did says so with a pause of 0.
#
# Only what is drawn is measured (`checkVisibility` in `spots`): nobody can press what is in a
# closed row, and to measure it the browser lays out every closed row. With 200 comments that
# took seconds as the page came up, and a good part of one for each key typed.
#
# A message that changed nothing is not measured (`same`). A page can send a thousand a second,
# and measuring every button several times for each kept this window too busy to draw or to hear a
# press, on a page with 200 comments for any message. A message can move something here only by
# changing the document (a MutationObserver's records, read in the same turn), by scrolling the
# window or the panel, or by moving the focus; if none of that happened there is no move of the
# page's to find. Reading how far a thing is scrolled makes the browser look at its layout, and at a
# thousand messages a second that too left no time to spare. So before a message that no script
# here acts on (not one of the gallery's kind, `artifact-...`, or a press for a question that does
# not stand on the page) only what costs nothing is asked: the records, the focus, and whether the
# window was resized; and nothing after it. A scroll not yet announced is then left for whoever looks
# next: its own event, a press, or, before it is acted on, a message that is. A new kind of message that
# moves something here must be called `artifact-...`. A press and everything else the reader does
# is always measured, so a change that came without any of these (a picture that finished
# loading) is found there at the latest.
#
# THE HUB'S QUESTIONS (25 Dec 2026). They are answered, changed and withdrawn elsewhere while
# the page is open, so /live.js hands over their cards whenever one moved. A card that says
# what it said is left alone, with what is marked and typed in it; a new one goes where its
# place is, or above the page; one that is no longer served (changed: its successor is here)
# goes. Words typed under a question that has just been answered stay, as a remark to send.
#
# `missed`: the page can send this whenever it likes, so it does one thing, once, and only for a
# control that is on the screen: the controls go above the page, and the view goes along.
# Moving the element keeps what is marked and typed in it.
#
# THE PART AFTER # (`/a/<id>#tab`). It never reaches the server, and the frame is already loading
# when this script runs, so at opening the frame is pointed at a fresh pass that carries it: only
# then does the page find it in its own `location.hash` while it loads. A later change moves
# the loaded frame without a load (same address, another fragment; `#` when it is gone, since an
# address with no fragment at all would load again, with a spent pass), and by `replace`, so
# Back has the gallery's entry only. It is a stranger's text: only ever the `hash` of an address the
# gallery made, and dropped unless it is 1 to 200 letters, digits and `._/-`. Only from `/a/<id>`:
# on a share link (`linkview.py`) the part after # is the secret that lets somebody in, and the
# framed page never sees it. What the gallery itself uses (`OURS`, or the id of
# anything on it) stays here and leaves the frame as it is. `/frame` knows no `?marks=`: such a
# view opens without it, rather than lose its marks.
_GALLERY_JS = (
    """(function(){
"use strict";
/*WAIT*/
// Every request says whom this page was drawn for: the server refuses it for anybody else (`signin.not_theirs`).
function asViewer(h){var v=document.body&&document.body.getAttribute&&document.body.getAttribute("data-viewer");if(v)h["X-Ream-Viewer"]=v;return h}
var iframe=document.getElementById("artifact-frame");
var sheet=document.getElementById("artifact-sheet");
if(!iframe||!sheet)return;
var contentOrigin;
try{contentOrigin=new URL(iframe.src).origin}catch(e){return}
var decisionEls=new Map();var lastSent="";
var asksSection=document.getElementById("open-asks");
var othersSection=document.getElementById("other-asks");
var openList=document.getElementById("open-list");
document.querySelectorAll("[data-decision-id]").forEach(function(el){
  decisionEls.set(el.getAttribute("data-decision-id"),el);
});
function isNum(v){return typeof v==="number"&&isFinite(v)}
var homes=new Map();var fits=true,since=0,stood=null,slots=[];
// A press on a control reached the page under it (`artifact-slot-press`): on this page the
// controls stand above it from now on, and in this browser for a month.
var LOST="ream-lost:"+location.pathname,lost=false;
try{lost=Date.now()-(+localStorage.getItem(LOST)||0)<2592e6}catch(e){}
function down(el){var h=homes.get(el);
  if(h&&h!==sheet&&el.parentNode===sheet)h.appendChild(el);
  el.style.top=el.style.left=el.style.width=""}
/*AGAIN*/
// NO POINTER'S PRESS ON WHAT HAS JUST MOVED, the window's scrolling included: see above this
// script. What the reader's own press or typing changes is no move (`look(0)`).
// FREE changes nothing and never waits.
var STILL=500,SCROLLED=350,PARTS="label,button,a,summary,input,select,textarea",
  FREE="a,summary,textarea,.crow,#cfind,.cclose,.cattachbtn,.cdrafts button",
  REST=".ask.off>button,.chgstrip button,#artifact-forms-bar button,.fscrim button,.newer:not(.senttoast) button",
  press=null,row=null,refused=0;
function questions(){var a=[document.querySelector(".wcard")];decisionEls.forEach(function(el){a.push(el)});return a}
function panel(){return [document.getElementById("comments"),document.querySelector(".wcard.wsheet")]}
function over(a,b){if(!a||!b||!a.getBoundingClientRect||!b.getBoundingClientRect)return false;
  a=a.getBoundingClientRect();b=b.getBoundingClientRect();
  return a.left<b.left+b.width&&b.left<a.left+a.width&&a.top<b.top+b.height&&b.top<a.top+a.height}
function rest(){var a=Array.prototype.slice.call(document.querySelectorAll(REST)),c=document.querySelector(".wcard");
  if(a.some(function(n){return over(c,n)}))a.push(c);return a}
var watch=[{of:questions,least:1},{of:panel,least:STILL},{of:rest,least:1}];
watch.forEach(function(g){g.stands=spots(g);g.until=0;g.own=true});
function spots(g){
  var all=new Map();
  g.of().forEach(function(el){if(!el)return;
    [el].concat(el.querySelectorAll?Array.prototype.slice.call(el.querySelectorAll(PARTS)):[]).forEach(function(n){
      if(typeof n.getBoundingClientRect!=="function"||n.checkVisibility&&!n.checkVisibility())return;
      var r=n.getBoundingClientRect();all.set(n,[r.left,r.top,r.width,r.height])})});
  return all;
}
var news=true,last,seen=typeof MutationObserver==="function"?new MutationObserver(function(){news=true}):null;
if(seen)seen.observe(document,{subtree:true,childList:true,attributes:true,characterData:true});
window.addEventListener("resize",function(){news=true});
function same(quick){if(seen&&seen.takeRecords().length)news=true;
  if(quick&&seen&&!news&&document.activeElement===last[5])return true;
  var c=document.getElementById("comments"),
  k=[window.scrollX,window.scrollY,window.innerWidth,window.innerHeight,c&&c.scrollTop,document.activeElement],
  s=seen&&!news&&k.every(function(v,i){return v===last[i]});
  news=false;last=k;return s}
// `page`: after or before a message of the page's (`same`, above); 2: one nobody acts on.
function look(pause,page){if(same(page===2)&&page)return;watch.forEach(function(g){
  var now=spots(g),moved=now.size!==g.stands.size;
  now.forEach(function(r,n){var b=g.stands.get(n);
    if(!b||r.some(function(v,i){return Math.abs(v-b[i])>.5}))moved=true});
  if(!moved)return;
  g.stands=now;if(pause>=g.least)wait(g,pause);
})}
function watched(act){look(SCROLLED,1);try{act()}finally{look(STILL,1)}}
["pointerdown","click","input","change","keydown"].forEach(function(n){
  document.addEventListener(n,function(){look(SCROLLED)},true);
  window.addEventListener(n,function(){look(0)})});
// A row the reader opens does so once the click is over.
window.addEventListener("click",function(e){var t=e&&e.target;row=t&&t.closest?t.closest("summary"):null});
document.addEventListener("toggle",function(e){if(row&&row.parentNode===e.target)look(0);row=null},true);
document.addEventListener("DOMContentLoaded",function(){look(SCROLLED)});
window.addEventListener("scroll",function(){look(SCROLLED)},{capture:true,passive:true});
// Before /comments.js acts on a message, what the reader changed is taken in; after it, the rest
// is the page's.
window.addEventListener("message",function(e){var d=e.data,t=d&&d.type;here();
  look(SCROLLED,typeof t!=="string"||t.indexOf("artifact-")||t==="artifact-slot-press"&&!lifted(d.id)?2:1)});
document.addEventListener("ream-look",function(e){var p=e.detail==null;look(p?STILL:e.detail,p)});
// A comment's card, a toast (/comments.js) or a form's sheet (/forms.js) is about to go: the
// questions wait, and so does each other group it lay over.
document.addEventListener("ream-moved",function(){wait(watch[0],STILL);
  [".hovercard",".fscrim",".ctoast"].forEach(function(q){var c=document.querySelector(q);
    if(c)watch.slice(1).forEach(function(g){if(g.of().some(function(n){return !c.contains(n)&&over(c,n)}))wait(g,STILL)})})});
/*BACK*/
document.addEventListener("pointerdown",function(e){
  here(1);press={back:early(back,e),early:watch.map(function(g){return early(g,e)}),on:pressed(e.target)}},true);
function asked(t){return t&&t.closest?t.closest("[data-decision-id]"):null}
// Which of `watch` a press is for; 3: a comment's card (/comments.js); -1: none.
function group(t,key){var el=asked(t),p=pressed(t),area=t&&t.tagName==="TEXTAREA",
    i=el||p&&p.closest(".wcard")?0:p&&p.closest(REST)?2:p&&p.closest(".hovercard")?3:1;
  return !t||area&&!key||!el&&(!p||i===1&&!p.closest("#comments")||p.closest(FREE)&&!area)?-1:i}
document.addEventListener("click",function(e){
  var t=e.target,el=asked(t),p=pressed(t),i=group(t);
  if(i<0)return;
  if(e.detail&&press?press.back:early(back,e)){stop(e,EARLY);return}
  if(i===3)return;
  if(!e.detail||(press?!press.early[i]&&(!p||press.on===p):!early(watch[i],e))){
    refused=0;p=e.detail&&el&&el.querySelector(".lostpress");if(p)p.remove();return}
  stop(e,++refused>2?"This page keeps moving. "+
    (el&&el.id&&!el.hasAttribute("data-done")&&el.querySelector("form")?
      "You can answer in your Inbox, on the start page, or with":"It works with")+
    " a keyboard: Tab to the button, then Enter.":
    (el?"This question":"This")+" had just moved. Please press again.");
},true);
function lifted(id){var el=!lost&&typeof id==="string"&&decisionEls.get(id);return el&&el.parentNode===sheet?el:null}
function missed(el){
  var top=el.getBoundingClientRect().top,had=document.activeElement;
  if(top>window.innerHeight||top+el.offsetHeight<0)return;
  lost=true;try{localStorage.setItem(LOST,String(Date.now()))}catch(e){}
  if(!el.contains(had))had=null;
  place();
  for(var d=el;d;d=d.parentElement)if(d.tagName==="DETAILS")d.open=true;
  again(el,"Your press didn\u2019t arrive. Please press again.");
  window.scrollBy(0,el.getBoundingClientRect().top-top);
  if(had)had.focus({preventScroll:true});
}
var sized=false,wide=false,vp=false;
function frameScroll(){try{iframe.setAttribute("scrolling",sized&&fits&&!wide&&!vp&&!document.fullscreenElement?"no":"auto")}catch(e){}}
document.addEventListener("fullscreenchange",frameScroll);
function tall(n){try{var h=n?n.getBoundingClientRect().height:0;return isNum(h)&&h>0?h:0}catch(e){return 0}}
// Something of the gallery that stands in the page's flow and can be seen.
function stands(n){return Array.prototype.some.call(/(^| )col( |$)/.test(n.className)?n.children:[n],function(c){
  return tall(c)>0&&!/fixed|absolute/.test(window.getComputedStyle(c).position)})}
// What a touch screen's frame leaves of the window under the bar: see above this script.
function strip(bh){
  var on=vp&&touchy(),main=sheet.parentNode,wrap=main&&main.parentNode,below=false,past=false,foot=0,s;
  if(!wrap)return 0;
  Array.prototype.forEach.call(main.children,function(n){
    if(n===sheet){past=true;return}
    var full=stands(n);
    if(past)below=below||full;
    else n.style.paddingTop=on&&!full?"0":""});
  if(on)foot=tall(formsBar);
  wrap.style.paddingBottom=on&&!below?"0":"";
  document.body.style.paddingBottom=foot&&!below?foot+"px":"";
  if(!on)return 0;
  s=sheet.getBoundingClientRect();
  s=Math.min(96,Math.max(0,s.top+window.scrollY-bh+(below?wrap.getBoundingClientRect().bottom-s.bottom:0)));
  return below?Math.max(foot,s):foot+s}
function vpHeight(){var bh=tall(document.querySelector(".bar.bleed"));
  return Math.max(200,Math.floor((window.innerHeight||0)-bh-strip(bh)))+"px"}
function fitVp(){if(vp)iframe.style.height=vpHeight()}
// In the next frame, so that a new height is never set while sizes are being told.
var formsBar=document.getElementById("artifact-forms-bar");
if(typeof ResizeObserver==="function"&&sheet.parentNode){
  var resized=new ResizeObserver(function(){requestAnimationFrame(function(){
    if(vp&&vpHeight()!==iframe.style.height)watched(fitVp)})});
  resized.observe(sheet.parentNode);if(formsBar)resized.observe(formsBar)}
function touchy(){try{if(window.matchMedia)return window.matchMedia("(pointer:coarse)").matches||!roomy()}catch(e){}return !roomy()}
window.addEventListener("resize",fitVp);
function roomy(){try{if(window.matchMedia)return window.matchMedia("(min-width:56rem)").matches}catch(e){}return window.innerWidth>=896}
function isStatic(el){try{return window.getComputedStyle(el).position==="static"}catch(e){return false}}
var renewals=0;
function renew(){
  if(++renewals>3)return;
  window.fetch(location.pathname+"/frame"+location.search,{credentials:"same-origin",headers:asViewer({})})
    .then(function(r){return r.ok?r.json():null})
    .then(function(d){if(d&&typeof d.src==="string"&&new URL(d.src).origin===contentOrigin){at=d.src;if(tail)aim();else iframe.src=at}})
    .catch(function(){});
}
// THE PART AFTER # (see above this script): the page's own, unless it is one of the gallery's.
var at=iframe.src,tail="",OURS=/^#(_|comments|sent-.*|q-qd-.*|(note|q|thread)-[a-z0-9]{26})$/;
function part(){var h=location.hash||"";
  return location.pathname.indexOf("/a/")||!/^#[A-Za-z0-9._/-]{1,200}$/.test(h)||OURS.test(h)||
    document.getElementById(h.slice(1))?"":h}
function aim(){var u=new URL(at);u.hash=tail||"#";
  try{iframe.contentWindow.location.replace(u.href)}catch(e){iframe.src=u.href}}
window.addEventListener("hashchange",function(){var h=part();
  if(h===tail||(!h&&location.hash))return;
  tail=h;aim()});
if(!/[?&]marks=/.test(location.search)&&(tail=part()))renew();
// The frame's runtime asks for a fresh LIVE pass to renew its view token (live pages slice 2):
// a bare pass, posted back to the content origin the frame already has, never to the frame's
// own say-so (only `iframe.contentWindow` from `contentOrigin` is believed, above).
// A page script can send the message as often as it likes, so: only a frame the server marked as
// showing the live page (data-runtime), one request at a time, and at most 3 a minute.
var passBusy=false,passTimes=[];
function viewPass(){
  if(passBusy||iframe.getAttribute("data-runtime")!=="1")return;
  var now=Date.now();
  passTimes=passTimes.filter(function(t){return now-t<60000});
  if(passTimes.length>=3)return;
  passTimes.push(now);passBusy=true;
  window.fetch(location.pathname+"/view-pass",{method:"POST",credentials:"same-origin",headers:asViewer({})})
    .then(function(r){return r.ok?r.json():null})
    .then(function(d){if(d&&typeof d.pass==="string"&&iframe.contentWindow)iframe.contentWindow.postMessage({type:"artifact-view-pass",pass:d.pass},contentOrigin)})
    .catch(function(){})
    .then(function(){passBusy=false});
}
// THE WRITE RELAY (live pages slice 3, step 5). The runtime in a live frame holds nothing that can
// write: it posts `artifact-db-write` here, and this page, which holds the session, forwards the
// batch to this page's own `/db/batch` (the page id is the address of THIS page, never a field of
// the message; no other URL is ever fetched) and posts the answer back to that one frame. The
// source and origin checks above are the first gate, then: a frame the server marked live
// (data-runtime), a short request id, an ops array and an idempotency key of a safe pattern; at
// most 32 relays at once per view, the rest answered 429 `resource_exhausted` at once.
var dbBusy=0;
function dbWrite(data){
  if(iframe.getAttribute("data-runtime")!=="1")return;
  if(typeof data.id!=="string"||data.id.length>32||!Array.isArray(data.ops))return;
  if(typeof data.key!=="string"||!/^[A-Za-z0-9_-]{8,64}$/.test(data.key))return;
  var win=iframe.contentWindow,id=data.id,body;
  function back(status,b){try{win.postMessage({type:"artifact-db-result",id:id,status:status,body:b},contentOrigin)}catch(e){}}
  if(dbBusy>=32){back(429,{code:"resource_exhausted"});return}
  try{body=JSON.stringify({ops:data.ops})}catch(e){return}
  dbBusy++;
  window.fetch(location.pathname+"/db/batch",{method:"POST",credentials:"same-origin",
    headers:asViewer({"Content-Type":"application/json","Idempotency-Key":data.key}),body:body})
    .then(function(r){return r.json().catch(function(){return null}).then(function(b){back(r.status,b)})})
    .catch(function(){back(0,null)})
    .then(function(){dbBusy--});
}
window.addEventListener("message",function(event){
  try{
    if(event.source!==iframe.contentWindow||event.origin!==contentOrigin)return;
    var data=event.data;
    if(data&&data.type==="artifact-expired"){renew();return}
    if(data&&data.type==="artifact-view-renew"){viewPass();return}
    if(data&&data.type==="artifact-db-write"){dbWrite(data);return}
    if(data&&data.type==="artifact-slot-press"){var el=lifted(data.id);if(el)watched(function(){missed(el)});return}
    if(!data||typeof data!=="object"||data.type!=="artifact-state")return;
    watched(function(){report(data)});
  }catch(e){}
});
function report(data){
  renewals=0;
  if((data.frame==="viewport")!==vp){vp=!vp;
    try{if(vp)iframe.setAttribute("data-frame","viewport");else iframe.removeAttribute("data-frame")}catch(e){}
    if(!vp)strip(0)}
  if(vp){fits=true;sized=true;fitVp();frameScroll()}
  else if(isNum(data.height)&&data.height>0){
    fits=data.height<=100000;
    if(data.height>=200){iframe.style.height=(fits?data.height:100000)+"px";sized=true}
    wide=data.wide===true;frameScroll();
  }
  if(Array.isArray(data.slots)&&data.slots.length<=64){slots=data.slots;place()}
}
function land(){
  if(since<0)return;
  var goal=location.hash&&document.getElementById(location.hash.slice(1)),up=goal,on=document.activeElement,r;
  while(up&&up!==sheet)up=up.parentNode;
  if(!since)since=Date.now();
  if(Date.now()-since>5000||(stood!==null&&Math.abs(window.scrollY-Math.min(stood,document.documentElement.scrollHeight-window.innerHeight))>2)
    ||(on&&/^(INPUT|TEXTAREA)$/.test(on.tagName))){since=-1;return}
  if(up){r=goal.getBoundingClientRect();window.scrollBy(0,r.top+(r.height-window.innerHeight)/2);stood=window.scrollY}
}
function place(){
      var seen=new Set();var sizes=[];
      // `fits`: a slot coordinate points nowhere while the frame is clipped.
      // Never onto a frame that scrolls itself: page coordinates move under it (`vp`, and
      // on a narrow screen a page wider than the frame, which is swiped sideways in it).
      var narrow=!roomy(),lifting=fits&&!vp&&!lost&&!(narrow&&wide);
      if(!lifting)homes.forEach(function(h,e){down(e)});
      if(lifting)slots.forEach(function(slot){
        if(!slot||typeof slot.id!=="string"||seen.has(slot.id))return;
        seen.add(slot.id);
        var el=decisionEls.get(slot.id);
        if(!el||!isNum(slot.top)||!isNum(slot.left)||!isNum(slot.width))return;
        // Too narrow to read a question in (a column of a table on a phone).
        if(narrow&&slot.width<240){down(el);return}
        if(!homes.has(el))homes.set(el,el.parentNode);
        if(el.parentNode!==sheet)sheet.appendChild(el);
        // Inside the frame, whatever the page says: never over the gallery's own controls.
        var W=iframe.clientWidth,H=iframe.clientHeight,w=slot.width,x=slot.left;
        if(isNum(W)){w=Math.max(0,Math.min(w,W));x=Math.max(0,Math.min(x,W-w))}
        el.style.left=x+"px";
        el.style.width=w+"px";
        el.style.top=(isNum(H)&&isNum(el.offsetHeight)?Math.max(0,Math.min(slot.top,H-el.offsetHeight)):slot.top)+"px";
        // Un-lifted by some rule anyway: put it back, report no size.
        if(isStatic(el)){down(el);return}
        var h=el.offsetHeight;if(isNum(h))sizes.push({id:slot.id,height:h});
      });
      // A hub question that no longer stands at a place comes back from the page.
      if(lifting)homes.forEach(function(h,e){
        if(e.hasAttribute("data-hub")&&!seen.has(e.getAttribute("data-decision-id")))down(e)});
      if(lifting)land();
      // The heights, for the page's slots: see the comment above this script.
      //
      // `above`: slots whose question stays in the block above the page (a phone), so
      // the page can say so at the empty place.
      var above=[];
      seen.clear();
      slots.forEach(function(slot){
        var el=slot&&typeof slot.id==="string"&&!seen.has(slot.id)&&decisionEls.get(slot.id);
        if(el&&el.parentNode!==sheet&&!el.hasAttribute("data-done")){seen.add(slot.id);above.push(slot.id)}
      });
      var payload=JSON.stringify([sizes,above]);
      if(payload!==lastSent){
        lastSent=payload;
        iframe.contentWindow.postMessage(
          {type:"artifact-slot-sizes",sizes:sizes,above:above},contentOrigin);
      }
      // The list at the top names only the questions that stand further down.
      if(openList){
        var some=false;
        openList.querySelectorAll("[data-for]").forEach(function(li){
          var el=decisionEls.get(li.getAttribute("data-for"));
          li.hidden=!(el&&el.parentNode===sheet);some=some||!li.hidden;
        });
        openList.hidden=!some;
      }
      // A heading with nothing under it reads as a fault. When every open
      // question has been lifted into the page, the section they came from is
      // an empty "Waiting on you" and its hint, stranded above the frame.
      [asksSection,othersSection].forEach(function(sec){
        if(sec){
          sec.style.display =
            sec.querySelector("[data-decision-id]") ? "" : "none";
        }
      });
}
// THE HUB'S QUESTIONS: see above this script.
document.addEventListener("ream-asks",function(e){try{watched(function(){
  var now=new Set();
  (e.detail||[]).forEach(function(html){
    var t=document.createElement("template");t.innerHTML=html;
    var el=t.content.firstElementChild,id=el&&el.getAttribute("data-decision-id");
    if(!id||id.indexOf("qd:")!==0)return;
    now.add(id);
    var old=decisionEls.get(id);
    if(old&&old.getAttribute("data-hub")===el.getAttribute("data-hub"))return;
    if(old){
      var a=old.querySelector('[name="note"]'),b=el.querySelector('[name="note"]');
      if(a&&b&&a.value)b.value=a.value;
      if(homes.has(old)){homes.set(el,homes.get(old));homes.delete(old)}
      el.style.cssText=old.style.cssText;
      old.parentNode.replaceChild(el,old);
    }else if(asksSection){
      asksSection.hidden=false;
      asksSection.insertBefore(el,asksSection.querySelector(":scope > .hint"));
    }
    decisionEls.set(id,el);
  });
  decisionEls.forEach(function(el,id){
    if(el.hasAttribute("data-hub")&&!now.has(id)){el.remove();homes.delete(el);decisionEls.delete(id)}
  });
  document.dispatchEvent(new CustomEvent("ream-asked"));
  place();hello();
})}catch(x){}});
// Where the page is asked to make room for them: an element id or a heading's words, which
// the page's own shim looks for and reports back as a slot like any other.
function places(){
  var out=[];
  decisionEls.forEach(function(el,id){
    var p=el.getAttribute("data-place");if(p&&out.length<64)out.push({id:id,place:p})});
  return out;
}
// The hello (the other half of the shim's reports). This file is `defer`red and
// served `no-cache`, so on a slow fetch every size report the shim sends on the
// page's load can arrive before the listener above exists, and
// the shim never sends again unless the page's size changes: the frame then
// stays at its 78vh default. So say hello now that someone is listening, and
// again when the frame loads (a renewed or reloaded frame is a fresh shim); the
// shim answers with one report. To the content origin only, never "*".
function hello(){
  try{if(iframe.contentWindow)iframe.contentWindow.postMessage({type:"artifact-hello",places:places()},contentOrigin)}catch(e){}
}
hello();
try{iframe.addEventListener("load",hello)}catch(e){}
})();
""".replace("/*WAIT*/\n", _WAIT_JS)
    .replace("/*AGAIN*/\n", _AGAIN_JS)
    .replace("/*BACK*/\n", _BACK_JS)
)

# The Inbox's script, served from 'self' at /inbox.js and loaded by the Inbox alone. The questions
# there are the same forms as on a page (`_answer_form`), so a press on one waits in the same way
# once the window has the focus again, by the same code (`_BACK_JS`; why and how: above
# `_GALLERY_JS`, "THE WINDOW COMES BACK"). The Inbox frames no page, so `iframe` is nothing and
# everything about the frame's focus never applies: every `blur` here is another window's.
# So is every `focus`: here each one means that the window comes back, also after a `blur` during
# which `document.hasFocus()` never said false, which in the gallery is the way to the frame.
# What waits is an option and Send. The links in a card change nothing and never wait, and nor
# does putting the cursor in the remark's box.
_INBOX_JS = (
    """(function(){
"use strict";
/*WAIT*/
/*AGAIN*/
var iframe,press=null,STILL=500,PARTS="label,button,input,textarea";
// This window's `focus` always means it comes back, whatever was seen before it.
window.addEventListener("focus",function(){away=true});
/*BACK*/
function asked(t){return t&&t.closest?t.closest(".ask"):null}
// What a press is for: 0 an option or Send, -1 anything else (`group` in /gallery.js).
function group(t,key){var p=pressed(t);
  return p&&p.closest("form.choose")&&(key||p.tagName!=="TEXTAREA")?0:-1}
document.addEventListener("pointerdown",function(e){here(1);press={back:early(back,e)}},true);
document.addEventListener("click",function(e){if(group(e.target)<0)return;
  if(e.detail&&press?press.back:early(back,e)){stop(e,EARLY);return}
  var p=asked(e.target).querySelector(".lostpress");if(p)p.remove();
},true);
})();
""".replace("/*WAIT*/\n", _WAIT_JS)
    .replace("/*AGAIN*/\n", _AGAIN_JS)
    .replace("/*BACK*/\n", _BACK_JS)
)

# The menus' script, served from 'self' at /menus.js and loaded by EVERY gallery page
# (`_shell` adds it, so a new page gets it without anyone remembering to). It used to
# live in gallery.js, which only a page's detail view loads: on the wall, a folder and
# the other lists a menu opened by its button and shut only by that same button
# (runcove-5t3oj.204). All of it works with scripts off already -- the menus are
# <details name="menu">, the forms submit, the link sits in a selectable input.
#
# ONE document-level mechanism for every `details.menu` (page, card, folder, agent
# filter, profile, destroy): a click or press anywhere outside the open menu shuts it
# (a press inside the panel, on a non-action area, does not); Escape shuts it and puts
# focus back on its button; opening one shuts any other; and focus moving into an
# iframe (a click in the framed page never reaches this document) shuts it too.
_MENUS_JS = """(function(){
"use strict";
// Inside a menu is its button or its open panel, not the rest of the <details> box:
// the page's title menu stretches across the bar, and blank bar beside the title is
// "elsewhere on the page" to the reader.
function inside(d,t){
  var s=d.querySelector("summary"),p=d.querySelector(".mpanel");
  return !!((s&&s.contains(t))||(p&&p.contains(t)));
}
function shut(e,focus){document.querySelectorAll("details.menu[open]").forEach(function(d){
  if(e&&inside(d,e.target))return;
  d.open=false;
  var b=d.querySelector(".mcopy");if(b)b.textContent="Copy";
  var s=d.querySelector("summary");
  if(focus&&s&&s.focus)s.focus();
})}
// Click away shuts. A press is used too, as well as the click: a tap on a bare area
// of a touch screen does not always make a click. Pressing another menu's button is
// a press outside this one, so "only one open at a time" comes free with it.
document.addEventListener("pointerdown",shut,true);
document.addEventListener("click",shut);
// A framed page takes focus without any event reaching this document but the
// window's blur, and by then the iframe is the active element.
window.addEventListener("blur",function(){
  var a=document.activeElement;
  if(a&&a.tagName==="IFRAME")shut(null,false);
});
// Opening one by keyboard or by the name="menu" group's own rule: any menu that
// opens shuts the others, in browsers that do not do the group themselves.
document.addEventListener("toggle",function(e){
  var d=e.target;
  if(d&&d.matches&&d.matches("details.menu[open]"))
    document.querySelectorAll("details.menu[open]").forEach(function(o){if(o!==d)o.open=false});
},true);
document.addEventListener("keydown",function(e){
  if(e.key!=="Escape")return;
  shut(null,true);
  // The rename dialog is a :target, so closing it is a navigation. Replace
  // rather than push, or Escape leaves a history entry that Back reopens.
  var d=document.querySelector(".dlg:target");
  if(d)history.replaceState(null,"",location.pathname+location.search);
  if(d)d.id="";
});
// A copy button only where the clipboard exists: one that silently fails is
// worse than none, because the reader believes it. The input underneath is
// the fallback either way, and is what a scriptless reader gets.
document.querySelectorAll(".mlink input").forEach(function(i){
  i.addEventListener("focus",function(){i.select()});
  if(!navigator.clipboard)return;
  var b=document.createElement("button");
  b.type="button";b.className="mcopy";b.textContent="Copy";
  b.addEventListener("click",function(){navigator.clipboard.writeText(i.value).then(
    function(){b.textContent="Copied"},function(){i.focus();i.select()})});
  i.parentNode.appendChild(b);
});
})();
"""


# The answer forms' script (`_answer_form`), served with the menus' one because a question can
# stand on a page and in the inbox. Everything works without it; it adds: the unsent choice
# is kept in this browser and said to be unsent, a letter marks its option, Ctrl/Cmd+Enter
# sends, Enter on an option marks it instead of sending, and Send is grey until one is marked.
# WORDS KEPT HERE GO FOR ONE REASON ONLY: the page shows that the server holds exactly these,
# sent from here (`data-has`, `_stored`). Not because a save looked fine, a question was
# answered or gone, or another draft exists: then they are moved or shown. Otherwise only the
# person takes them away (empties the box, presses Remove, signs out), or 30 days do. A mark
# without words is dropped when the answer is no longer the one it was made against.
_ASKS_JS = """(function(){
"use strict";
var P="ream-answer:",DAY=864e5;
function get(k){try{return JSON.parse(localStorage.getItem(k))}catch(e){return null}}
function drop(k){try{localStorage.removeItem(k)}catch(e){}}
try{Object.keys(localStorage).forEach(function(k){
  if(k.indexOf(P)===0){var d=get(k);if(!d||!(Date.now()-d.t<30*DAY))drop(k)}})}catch(e){}
// UNSENT WORDS ARE ONE PERSON'S. With sign-in on the page says who is signed in, and what this
// browser holds for anybody else goes: choices carry their person in the key, the comments'
// unfinished words (/comments.js) and a form's (/forms.js), a tab's own, by who last used it. Signing out
// deletes all of it, in every open tab; somebody else signing in clears the tabs drawn for the
// one before (what that person had begun in this browser went with the new page).
var U="ream.comments.unsent:",WHO="ream.viewer",OUT="ream-signed-out",IN="ream-signed-in",
  viewer=document.body.getAttribute("data-viewer");
function wipe(name,start,not){try{var s=window[name];Object.keys(s).forEach(function(k){
  if(k.indexOf(start)===0&&!(not&&k.indexOf(not)===0))s.removeItem(k)})}catch(e){}}
function tab(){[U,"artifact-form:"].forEach(function(k){wipe("sessionStorage",k)})}
if(viewer){
  wipe("localStorage",P,P+viewer+":");
  try{if(sessionStorage.getItem(WHO)!==viewer){tab();sessionStorage.setItem(WHO,viewer)}}catch(e){}
  try{localStorage.setItem(IN,viewer)}catch(e){}
}
function forget(next){
  document.querySelectorAll("form").forEach(function(f){HTMLFormElement.prototype.reset.call(f)});
  document.dispatchEvent(new Event("ream-forget"));
  if(!next)wipe("localStorage",P);tab();wipe("sessionStorage",WHO);
}
document.addEventListener("submit",function(e){
  if(e.target.getAttribute("action")!=="/signout")return;forget();
  try{localStorage.setItem(OUT,String(Date.now()));localStorage.removeItem(OUT);localStorage.removeItem(IN)}catch(x){}});
window.addEventListener("storage",function(e){if(e.key===OUT&&e.newValue)forget();
  if(viewer&&e.key===IN&&e.newValue&&e.newValue!==viewer)forget(true)});
// A remark's box is one line high and grows with its words. Enter is a new line in it: only
// Send sends (or Ctrl+Enter). Measured again when its width changes, as when its question is
// put in its place on the page.
function box(t){return t&&t.tagName==="TEXTAREA"&&(t.name==="note"||!!t.closest(".nreply"))}
function grow(t){t.style.height="";var h=t.scrollHeight+t.offsetHeight-t.clientHeight;
  if(t.value&&h>t.offsetHeight)t.style.height=h+"px"}
var wide=typeof ResizeObserver==="function"?new ResizeObserver(function(es){es.forEach(function(e){
  var t=e.target;if(t.reamW!==t.offsetWidth){t.reamW=t.offsetWidth;grow(t)}})}):null;
function boxes(){document.querySelectorAll(".sendrow textarea,.nreply textarea").forEach(function(t){
  if(t.reamBox)return;t.reamBox=true;grow(t);if(wide)wide.observe(t)})}
document.addEventListener("input",function(e){if(box(e.target))grow(e.target)});
document.addEventListener("keydown",function(e){var t=e.target;
  if(e.key!=="Enter"||!(e.ctrlKey||e.metaKey)||e.isComposing||e.defaultPrevented||!box(t))return;
  e.preventDefault();t.form.requestSubmit()});
// Pressing the marked option again takes the mark back (a comment's options too).
var pressed=null;
document.addEventListener("pointerdown",function(e){
  var l=e.target.closest&&e.target.closest("label.opt"),r=l&&l.querySelector('input[name="letter"]');
  pressed=r&&r.checked&&!r.disabled?r:null},true);
document.addEventListener("click",function(e){
  if(!pressed||e.target!==pressed)return;pressed=null;e.target.checked=false;
  e.target.dispatchEvent(new Event("change",{bubbles:true}))});
function words(d){return d?String(d.n||"").trim():""}
function still(d){return (d.l?" Your mark is gone, your":" Your")+" words are still here."}
// Words that join others go below them.
function below(d,b){return words(d)?String(d.n).replace(/\\s+$/,"")+"\\n"+b.n:b.n}
function put(k,d){try{localStorage.setItem(k,JSON.stringify(d));return true}catch(e){return false}}
// What the server holds, as [draft, letter, words]; no letter named: whichever it was.
function arrived(){document.querySelectorAll("[data-has]").forEach(function(e){
  JSON.parse(e.getAttribute("data-has")).forEach(function(h){var d=get(P+h[0]);
    if(d&&d.sent&&(h[1]===null||(d.l||"")===h[1])&&words(d)===h[2].trim())drop(P+h[0])})})}
// The box for a remark under an answer: its words are kept like an unsent choice.
function hold(f){
  if(f.reamHeld)return;f.reamHeld=true;
  var key=P+f.getAttribute("data-draft"),t=f.querySelector("textarea"),d=get(key),sent=false;
  // An answer begun here when the question was answered elsewhere: its mark is gone, its words
  // wait as a remark, below one already begun.
  var from=key.replace(":remark:",":"),b=from!==key&&get(from);
  if(b&&!words(b))drop(from);
  else if(b){
    d={n:below(d,b),p:at,t:Date.now()};if(put(key,d))drop(from);
    var p=document.createElement("p");p.className="unsent on";p.setAttribute("role","status");
    p.textContent="This question was answered."+still(b);f.after(p)}
  function keep(){if(sent&&!t.value.trim())return;if(!t.value.trim()){drop(key);return}
    put(key,{n:t.value,p:at,sent:sent?1:0,t:Date.now()})}
  if(d&&!t.value)t.value=String(d.n||"");
  // Another tab added words to these: here too, or the next key pressed here would take them away.
  window.addEventListener("storage",function(e){var x=e.key===key&&e.newValue&&!sent&&get(key);
    if(x&&!x.sent){t.value=String(x.n||"");grow(t)}});
  f.addEventListener("input",keep);
  f.addEventListener("submit",function(e){if(sent){e.preventDefault();return}sent=true;keep()});
  window.addEventListener("pageshow",function(e){if(e.persisted&&sent)location.reload()});
}
function wire(f){
  if(f.reamWired)return;f.reamWired=true;
  var key=P+f.getAttribute("data-draft"),was=f.getAttribute("data-answer")||"";
  var radios=Array.prototype.slice.call(f.querySelectorAll('input[name="letter"]'));
  var note=f.querySelector('[name="note"]'),send=f.querySelector(".send"),say=f.querySelector(".unsent");
  var idle=say.textContent,sent=false,alone=f.hasAttribute("data-alone");
  function on(){return radios.filter(function(x){return x.checked})[0]}
  function marked(){var r=on();return r?r.value:""}
  // The option's own words, without its tags: a letter alone may be another option by now.
  function label(r){var s=r&&r.parentNode.querySelector("span");return s&&s.firstChild?s.firstChild.nodeValue:""}
  function show(){
    var l=marked(),n=note.value.trim(),mark=l&&l!==was?"("+l+")":"";
    var text=mark&&n?mark+" and your remark are not sent yet.":mark?mark+" is not sent yet.":
      n?"Your remark is not sent yet."+(l?"":alone?" You can mark an option too.":" Mark an option first."):"";
    if(say.textContent!==(text||idle))say.textContent=text||idle;
    say.classList.toggle("on",!!text);
    send.disabled=!(l||alone&&n)||!!was&&!text;
    return !!text;
  }
  function changed(){
    if(sent)return;  // leaving the box after Ctrl+Enter: a change event, once it is on its way
    if(!show()){drop(key);return}
    put(key,{l:marked(),o:label(on()),q:asked(),p:at||d&&d.p,n:note.value,was:was,t:Date.now()});
  }
  function mark(r){r.checked=true;r.focus();changed()}
  // What the form asks, where the server gives it a name: another question has another.
  function asked(){var h=f.querySelector('input[name="asked"]');return h?h.value:""}
  var d=get(key),from=f.getAttribute("data-before"),e=from&&get(P+from);
  // This question took the place of one he had begun to answer: the words come along.
  if(e&&!words(e))drop(P+from);
  else if(e){d=d?Object.assign(d,{n:below(d,e),sent:0}):Object.assign(e,{q:"-",was:was,sent:0});
    if(put(key,d))drop(P+from)}
  // A mark comes back only to the option it was put on, the words always.
  var moved=false;
  if(d){
    var m=radios.filter(function(r){return !!d.l&&r.value===d.l&&label(r)===d.o&&asked()===(d.q||"")})[0];
    moved=d.was!==was||!!d.l&&!m;
    if(m&&!moved)m.checked=true;
    if(moved&&!words(d))drop(key);else note.value=String(d.n||"");
  }
  if(show()&&moved)say.textContent="This question was answered or has changed."+still(d);
  f.addEventListener("change",changed);
  f.addEventListener("input",changed);
  f.addEventListener("reset",function(){setTimeout(show)});
  f.addEventListener("submit",function(e){
    if(sent){e.preventDefault();return}
    sent=true;
    var x=get(key);if(x){x.sent=1;put(key,x)}
  });
  // Back to a page the browser kept whole: it still shows the choice as unsent. Ask again.
  window.addEventListener("pageshow",function(e){if(e.persisted&&sent)location.reload()});
  f.addEventListener("keydown",function(e){
    if(e.isComposing)return;
    if(e.key==="Enter"&&(e.ctrlKey||e.metaKey)){e.preventDefault();if(!send.disabled)f.requestSubmit(send);return}
    if(radios.indexOf(e.target)<0||e.ctrlKey||e.metaKey||e.altKey)return;
    if(e.key==="Enter"){e.preventDefault();mark(e.target);return}
    var r=radios.filter(function(x){return x.value.toLowerCase()===e.key.toLowerCase()})[0];
    if(r){e.preventDefault();mark(r)}
  });
}
function wireAll(){arrived();document.querySelectorAll("form.choose").forEach(wire);
  document.querySelectorAll(".nreply[data-draft]").forEach(hold);boxes();left()}
// Words begun for a question that no longer stands on this page: withdrawn, or gone with a new
// version. They are shown until he removes them.
var at=(location.pathname.match(/^[/]a[/][a-z0-9]+/)||[""])[0],told=Object.create(null);
function left(){if(!at)return;var here=Object.create(null);
  document.querySelectorAll("form[data-draft]").forEach(function(f){here[P+f.getAttribute("data-draft")]=1});
  try{Object.keys(localStorage).forEach(function(k){
    if(k.indexOf(P)!==0||here[k]||told[k])return;var d=get(k),n=words(d);
    if(!n||d.p!==at)return;
    var s=document.getElementById("artifact-sheet"),c=document.createElement("div"),
      a=document.createElement("p"),q=document.createElement("p"),b=document.createElement("button");
    if(!s)return;told[k]=1;
    c.className="ask off";c.setAttribute("role","status");a.className="qsent";q.className="ctext";
    a.textContent="A question you had begun to answer is no longer on this page. "+
      (d.sent?"The agent may not have got these words:":"These words were not sent:");
    q.textContent=n;b.type="button";b.className="ghost";b.textContent="Remove";
    b.addEventListener("click",function(){drop(k);c.remove()});
    c.appendChild(a);c.appendChild(q);c.appendChild(b);s.parentNode.insertBefore(c,s)})}catch(e){}}
wireAll();
// A question asked, or changed, while the page is open (gallery.js has put its card in).
document.addEventListener("ream-asked",wireAll);
// Sent: the card is gone from its place, so say it once, with the way to a remark.
var m=/^#sent-([a-z0-9]{1,64})$/.exec(location.hash);
if(m){
  var to=document.querySelector("#note-"+m[1]+" .nreply");
  try{history.replaceState(null,"",location.pathname+location.search+(to?"#note-"+m[1]:""))}catch(e){}
  var t=document.createElement("div"),w=document.createElement("span");
  t.className="newer senttoast";t.setAttribute("role","status");w.textContent="Sent.";t.appendChild(w);
  if(to){
    var b=document.createElement("button");b.type="button";b.className="ghost";b.textContent="Add a remark";
    b.addEventListener("click",function(){
      for(var p=to;p;p=p.parentElement)if(p.tagName==="DETAILS")p.open=true;
      t.remove();to.scrollIntoView({block:"center"});
      var i=to.querySelector('[name="body"]');if(i)i.focus({preventScroll:true});
    });t.appendChild(b)}
  document.body.appendChild(t);
  setTimeout(function(){if(t.contains(document.activeElement))return;t.remove()},15000);
}
})();
"""


# Menu icons, inline and tiny. Stroke-based so one set works on both themes:
# `currentColor` inherits the row's colour, including the red of a destructive
# row, without a second copy of each path.
_ICON = {
    "rename": '<path d="M2 11.5V14h2.5l7.4-7.4-2.5-2.5L2 11.5Zm11.8-6.9a.7.7 0 0 0 0-1L12.4 2.2a.7.7 0 0 0-1 0l-1.2 1.2 2.5 2.5 1.1-1.3Z"/>',
    "archive": '<path d="M1.5 3.2h13v2.6h-13V3.2Zm1 3.9h11v6.2a.7.7 0 0 1-.7.7H3.2a.7.7 0 0 1-.7-.7V7.1Zm3.2 2v1.3h4.6V9.1H5.7Z"/>',
    "unarchive": '<path d="M8 2.2 3.4 6.8h2.8v4.6h3.6V6.8h2.8L8 2.2ZM2.5 12.8h11v1.3h-11v-1.3Z"/>',
    "open": '<path d="M9.4 1.6v1.3h2.8L6.5 8.6l.9.9 5.7-5.7v2.8h1.3V1.6H9.4ZM2.8 3.3h3.9v1.3H3.3v8.1h8.1V9.3h1.3v4a.7.7 0 0 1-.7.7H2.8a.7.7 0 0 1-.7-.7V4a.7.7 0 0 1 .7-.7Z"/>',
    "all": '<path d="M2 2.5h5v5H2v-5Zm7 0h5v5H9v-5Zm-7 6h5v5H2v-5Zm7 0h5v5H9v-5Z"/>',
    "folder": '<path d="M1.5 3.6c0-.6.5-1.1 1.1-1.1h3.5c.3 0 .6.1.8.3l1.2 1.2h5.3c.6 0 1.1.5 1.1 1.1v7.3c0 .6-.5 1.1-1.1 1.1H2.6c-.6 0-1.1-.5-1.1-1.1V3.6Z"/>',
    "lock": '<path d="M4.5 7V5a3.5 3.5 0 0 1 7 0v2h.7c.4 0 .8.4.8.8v6.4c0 .4-.4.8-.8.8H3.8a.8.8 0 0 1-.8-.8V7.8c0-.4.4-.8.8-.8h.7Zm1.4 0h4.2V5a2.1 2.1 0 0 0-4.2 0v2Z"/>',
    "trash": '<path d="M6.4 1.6h3.2a.8.8 0 0 1 .8.8v.8h2.8a.65.65 0 0 1 0 1.3h-.5l-.7 8.2a1.6 1.6 0 0 1-1.6 1.5H5.6a1.6 1.6 0 0 1-1.6-1.5l-.7-8.2h-.5a.65.65 0 0 1 0-1.3h2.8v-.8a.8.8 0 0 1 .8-.8Zm.5 1.6h2.2v-.3H6.9v.3ZM4.6 4.5l.7 8.1a.3.3 0 0 0 .3.3h4.8a.3.3 0 0 0 .3-.3l.7-8.1H4.6Zm2 1.5h1.2v5.4H6.6V6Zm2.6 0h1.2v5.4H9.2V6Z"/>',
    "restore": '<path d="M8 2.4a5.6 5.6 0 1 0 5.4 7.1.7.7 0 0 0-1.34-.38A4.2 4.2 0 1 1 8 3.8c1.1 0 2.1.42 2.85 1.1l-1.6.02a.65.65 0 0 0 .01 1.3l3.2-.04a.65.65 0 0 0 .64-.66l-.04-3.2a.65.65 0 1 0-1.3.02l.01 1.35A5.58 5.58 0 0 0 8 2.4Z"/>',
    "copy": '<path d="M5.5 1.6h6.3a1.6 1.6 0 0 1 1.6 1.6v6.3h-1.3V3.2a.3.3 0 0 0-.3-.3H5.5V1.6ZM3.2 4.1h6.4a1.6 1.6 0 0 1 1.6 1.6v6.4a1.6 1.6 0 0 1-1.6 1.6H3.2a1.6 1.6 0 0 1-1.6-1.6V5.7a1.6 1.6 0 0 1 1.6-1.6Zm0 1.3a.3.3 0 0 0-.3.3v6.4c0 .17.13.3.3.3h6.4a.3.3 0 0 0 .3-.3V5.7a.3.3 0 0 0-.3-.3H3.2Z"/>',
    "pin": '<path d="M9.6 1.3 8.5 2.4l.4.4-3 2.2-1.6-.3-1.1 1.1 3 3L2 13l3.2-4.2 3 3 1.1-1.1-.3-1.6 2.2-3 .4.4 1.1-1.1-3.1-3.1Z"/>',
    "find": '<path d="M7.1 2.2a4.9 4.9 0 1 0 2.96 8.8l3 3a.7.7 0 0 0 1-1l-3-3A4.9 4.9 0 0 0 7.1 2.2Zm0 1.4a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7Z"/>',
    "list": '<path d="M2 3.2h1.9v1.9H2V3.2Zm3.4 .35h8.6v1.2H5.4V3.55ZM2 7.05h1.9v1.9H2v-1.9Zm3.4 .35h8.6v1.2H5.4V7.4ZM2 10.9h1.9v1.9H2v-1.9Zm3.4 .35h8.6v1.2H5.4v-1.2Z"/>',
    # An eye: an almond with a round hole and a pupil in it (even-odd, so the
    # hole and the pupil need no reversed winding), for "Readers".
    "eye": '<path fill-rule="evenodd" d="M8 3c3.1 0 5.5 2.1 6.7 5-1.2 2.9-3.6 5-6.7 5S2.5 10.9 1.3 8C2.5 5.1 4.9 3 8 3Zm0 2.4a2.6 2.6 0 1 0 0 5.2 2.6 2.6 0 0 0 0-5.2Zm0 1.3a1.3 1.3 0 1 1 0 2.6 1.3 1.3 0 0 1 0-2.6Z"/>',
    "grid": '<path d="M2.2 2.2h5v5h-5v-5Zm6.6 0h5v5h-5v-5Zm-6.6 6.6h5v5h-5v-5Zm6.6 0h5v5h-5v-5Z"/>',
    # A speech bubble with a tail, at the same 16-square weight as the rest of
    # the set -- the reference uses one here too; its own glyph is a sprite we
    # cannot lift, so this is drawn to match our own icons rather than theirs.
    "comment": '<path d="M3 2.5h10a1.5 1.5 0 0 1 1.5 1.5v6A1.5 1.5 0 0 1 13 11.5H7.9l-3 2.6a.5.5 0 0 1-.83-.38V11.5H3A1.5 1.5 0 0 1 1.5 10V4A1.5 1.5 0 0 1 3 2.5Zm0 1.2a.3.3 0 0 0-.3.3v6c0 .17.13.3.3.3h1.87c.33 0 .6.27.6.6v1.3l2.1-1.77a.6.6 0 0 1 .39-.14H13a.3.3 0 0 0 .3-.3V4a.3.3 0 0 0-.3-.3H3Z"/>',
    "page": '<path d="M4 1.5h5l3 3v10a.5.5 0 0 1-.5.5h-7a.5.5 0 0 1-.5-.5v-13a.5.5 0 0 1 .5-.5Zm4.6 1.4v2.1h2.1L8.6 2.9ZM5.4 7.4h5.2v1H5.4v-1Zm0 2.3h5.2v1H5.4v-1Zm0 2.3h3.4v1H5.4v-1Z"/>',
    "download": '<path d="M7.3 2h1.4v6.1l2-2 1 1L8 11 3.3 7.1l1-1 2 2V2ZM2.5 12.8h11v1.3h-11v-1.3Z"/>',
    "link": '<path d="M6.9 9.1a2.9 2.9 0 0 0 4.3.3l1.7-1.7a2.9 2.9 0 0 0-4.1-4.1l-1 1 .9.9 1-1a1.6 1.6 0 0 1 2.3 2.3L10.3 8.5a1.6 1.6 0 0 1-2.4-.2l-1 .8Zm2.2-2.2a2.9 2.9 0 0 0-4.3-.3L3.1 8.3a2.9 2.9 0 0 0 4.1 4.1l1-1-.9-.9-1 1a1.6 1.6 0 0 1-2.3-2.3l1.7-1.7a1.6 1.6 0 0 1 2.4.2l1-.8Z"/>',
}


def _icon(name: str) -> str:
    return f'<svg class="mi" viewBox="0 0 16 16" aria-hidden="true">{_ICON[name]}</svg>'


# The icons a wall draws once per tile (the pin and the tile menu's rows), sent ONCE as a
# hidden sprite and referenced with `<use>` (runcove-5t3oj.212): 200 tiles x nine inline
# paths were two thirds of the wall's bytes. `_icon_ref` is `_icon` for those names.
_TILE_ICONS = (
    "pin",
    "rename",
    "copy",
    "link",
    "all",
    "unarchive",
    "archive",
    "trash",
)


def _icon_ref(name: str) -> str:
    return f'<svg class="mi" aria-hidden="true"><use href="#i-{name}"/></svg>'


def _icon_sprite() -> str:
    """The `<symbol>` set `_icon_ref` points at; once on any page that draws a tile."""
    return (
        '<svg width="0" height="0" style="position:absolute" aria-hidden="true">'
        + "".join(
            f'<symbol id="i-{n}" viewBox="0 0 16 16">{_ICON[n]}</symbol>'
            for n in _TILE_ICONS
        )
        + "</svg>"
    )


# The unread marker (homelab-ij8.103): an ATTRIBUTE on the tile or row, drawn
# as a dot before the title by the stylesheet, and a word for a screen reader
# in the meta line. Not markup inside the title: other readers of this page
# (and its tests) take the title text as it is, and a marker spliced into it
# would change every page's name as far as they are concerned.
#
# No `title` on it (Jeremy, 14 Oct): the attribute sits on the whole tile, so the
# browser's tooltip covered it, and a click that opened the page left the tooltip
# standing over the page's frame until the pointer reached the gallery's own bar
# (the frame takes the mouse events that would have dismissed it). The dot says
# "changed" to the eye and _UNREAD_WORD says it to a screen reader.
_UNREAD_ATTR = ' data-unread="1"'
_UNREAD_WORD = '<span class="sr">Unread. </span>'

# A REPLY HE HAS NOT SEEN: the newest live agent comment under a thread in which
# he wrote an earlier message, made after he last opened the page. Without it a
# reply to him leaves a read page looking read. Yields who wrote it (the session
# label when there is one, so the tile can name the office, else the author).
# `pr` and `pp` are the request person's `page_read` and `page_pin` rows, left-joined to the
# page (`_PERSON_JOINS`, three parameters, the person each); every wall query carries them.
# The rule itself lives in `comments.unseen_reply` so his inbox asks the same
# question the wall does.
_WALL_REPLIED_BY = (
    "(select coalesce(nullif(c.session, ''), c.author) from comment c"  # noqa: S608
    f"  where c.artifact_id = a.id and {comments.unseen_reply('pr.read_at')}"
    "  order by c.created_at desc, c.id desc limit 1)"
)
_WALL_UNREAD = (
    "(a.current_version > coalesce(pr.read_version, 0)"
    f"  or {_WALL_REPLIED_BY} is not null)"
)
# The joins `pr`, `pp` and `me` need, one `%s` each: the request person's id, three times. They come right
# after `from artifact a`, so their parameters precede the where clause's.
_PERSON_JOINS = (
    " left join page_read pr on pr.artifact_id = a.id and pr.person = %s"
    " left join page_pin pp on pp.artifact_id = a.id and pp.person = %s"
    + comments.ME_JOIN
)


def _reply_line(replied_by: str | None) -> str:
    """ "Reply from <office>" on a tile or row, in the style of `_part_line`."""
    if not replied_by:
        return ""
    who = comments.office_of(replied_by) or replied_by
    return f'<span class="part" title="Reply">Reply from {escape(who)}</span>'


def _part_line(part: str, flagged: bool) -> str:
    """Which part of the page changed, on its tile or row: "Running now:
    added". Jeremy's ruling 1a (6 Oct 2026) -- the wall marks a page updated and
    says WHICH PART, so one moved row does not read as the whole page
    redrawn. `flagged` is the publisher's `notify`: the same line, louder."""
    cls = "part flagged" if flagged else "part"
    return f'<span class="{cls}" title="Changed part">{escape(part)}</span>'


def _pin_button(artifact_id: str, pinned: bool) -> str:
    """The pin, on a tile or on a row. The indicator AND the control.

    One function for both, because the two views must not drift into offering
    different actions -- and because this is the control Jeremy noticed was
    missing, twice: first from the card, then from the row.

    A SIBLING of the tile's or row's link, never inside it: a button nested in
    an <a> is invalid and the link swallows the click.
    """
    ident = escape(artifact_id)
    label = "Unpin this page" if pinned else "Pin this page"
    hint = "Pinned — click to unpin" if pinned else "Pin to the front"
    return (
        f'<form class="pinbtn{" on" if pinned else ""}" method="post"'
        f' action="/a/{ident}/pin">'
        f'<input type="hidden" name="pinned" value="{"0" if pinned else "1"}">'
        f'<button type="submit" aria-label="{label}" title="{hint}">'
        f"{_icon_ref('pin')}</button></form>"
    )


def _act(
    action: str,
    icon: str,
    label: str,
    hidden: dict | None = None,
    danger: bool = False,
    icon_of=_icon,
) -> str:
    """One menu row that POSTs. Uniform with `_go` below -- same height, same
    padding, same icon slot. `danger` is the red one, and there is only ever
    one of those in a menu."""
    fields = "".join(
        f'<input type="hidden" name="{k}" value="{v}">'
        for k, v in (hidden or {}).items()
    )
    cls = "mrow danger" if danger else "mrow"
    return (
        f'<form method="post" action="{action}">{fields}'
        f'<button class="{cls}" type="submit">{icon_of(icon)}{label}</button></form>'
    )


def _go(href: str, icon: str, label: str, extra: str = "", icon_of=_icon) -> str:
    """One menu row that navigates."""
    return f'<a class="mrow{extra}" href="{href}">{icon_of(icon)}{label}</a>'


def _tile_menu(
    artifact_id: str,
    title: str,
    pinned: bool,
    origin: str,
    archived: bool = False,
    folder_id: str | None = None,
) -> str:
    """The dots on a tile: the three things worth doing without opening a page.

    Deliberately SHORTER than the page's own title menu. A menu on a wall of
    twenty tiles is a thing you glance at, and the reference Jeremy sent has
    this same split -- Pin, Rename, Copy link here, everything else once you
    are on the page.

    The caller must render this as a SIBLING of the tile's <a>, never inside
    it: an interactive control nested in a link is invalid HTML and behaves
    unpredictably -- on some engines the link swallows the click, which on a
    phone means a menu that simply never opens.
    """
    ident = escape(artifact_id)
    # EVERY ROW IS THE SAME SHAPE: icon, label, one line. Rename and Copy link
    # used to be inline mini-forms -- an input plus a button on its own row --
    # which made a four-item menu three different visual weights and twice the
    # height it needed. Jeremy's word for it was janky and he was right.
    #
    # The two that need a text field now open a dialog on the page instead
    # (`#rename`, `#link`), which is the same :target mechanism the reference's
    # own rename modal uses and needs no script. A menu is a list of actions;
    # anything that needs typing is not a menu item.
    act = functools.partial(_act, icon_of=_icon_ref)
    go = functools.partial(_go, icon_of=_icon_ref)
    rows = [
        act(
            f"/a/{ident}/pin",
            "pin",
            "Unpin" if pinned else "Pin to the front",
            {"pinned": "0" if pinned else "1"},
        ),
        go(f"/a/{ident}#rename", "rename", "Rename"),
        act(f"/a/{ident}/duplicate", "copy", "Duplicate"),
        go(f"/a/{ident}#link", "link", "Copy link"),
        # Folders (docs/agent/specs/2026-11-02-folders-design.md 3.3). "Move to folder" opens
        # a page of choices (`/a/{id}/folder`), never a list drawn into every tile of a wall.
        # Inside a folder the same menu can take the page straight out.
        go(f"/a/{ident}/folder", "all", "Move to folder"),
        *(
            [
                act(
                    f"/a/{ident}/folder",
                    "unarchive",
                    "Take out of folder",
                    {"folder": ""},
                )
            ]
            if folder_id
            else []
        ),
        # ARCHIVE BELONGS HERE. It was left off on the grounds that the tile
        # menu should be the short one -- which is true, and was the wrong
        # conclusion: archiving is a WALL action. Its whole purpose is to take
        # a page off the wall, so needing to open the page to do it is
        # backwards, and Jeremy said so. (Kept out of the short list for about
        # an hour, with a test asserting its absence. The test is now the
        # other way round.)
        act(
            f"/a/{ident}/archive",
            "unarchive" if archived else "archive",
            "Unarchive" if archived else "Archive",
            {"archived": "0" if archived else "1"},
        ),
        (
            '<div class="mdanger">'
            + act(f"/a/{ident}/delete", "trash", "Delete", danger=True)
            + "</div>"
        ),
    ]
    return (
        '<details class="menu tmenu" name="menu"><summary aria-label="Actions for '
        f'{escape(title)}"><span class="dots" aria-hidden="true"></span></summary>'
        f'<div class="mpanel right">{"".join(rows)}</div></details>'
    )


def _folder_menu(folder_id: str, title: str, archived: bool = False) -> str:
    """The dots on a folder's tile or row: rename it, archive it, or (in the Archived tab) bring
    it back. Same shape as a page's menu, and a SIBLING of the tile's link for the same reason.
    Both entries lead to a page of their own: a name has to be typed, and archiving asks first."""
    ident = escape(folder_id)
    rows = (
        [_act(f"/f/{ident}/archive", "unarchive", "Unarchive", {"archived": "0"})]
        if archived
        else [
            _go(f"/f/{ident}/rename", "rename", "Rename folder"),
            _go(f"/f/{ident}/archive", "archive", "Archive folder"),
        ]
    )
    return (
        '<details class="menu tmenu" name="menu"><summary aria-label="Actions for folder '
        f'{escape(title)}"><span class="dots" aria-hidden="true"></span></summary>'
        f'<div class="mpanel right">{"".join(rows)}</div></details>'
    )


def _link_dialog(artifact_id: str) -> str:
    """The page's address, selectable, behind the menu's "Copy link".

    A dialog rather than an input wedged into the menu: there is no clipboard
    without script, so the honest scriptless answer is to show the text -- but
    showing it INSIDE the menu made a four-item list two different shapes. Here
    it has room to be read in full, which a 15rem menu panel never gave it.

    gallery.js adds a real Copy button when navigator.clipboard exists. The
    field underneath is what a scriptless reader gets, and is what the button
    falls back to when the clipboard refuses.
    """
    ident = escape(artifact_id)
    return (
        '<div class="dlg" id="link">'
        f'<a class="dlg-back" href="/a/{ident}" aria-label="Close"></a>'
        '<div class="dlg-card"><h2>Link to this page</h2>'
        '<div class="mlink">'
        f'<input readonly value="{escape(gallery_origin())}/a/{ident}"'
        ' aria-label="Link to this page">'
        "</div>"
        f'<p class="dlg-actions"><a class="btn" href="/a/{ident}">Close</a></p>'
        "</div></div>"
    )


def _rename_dialog(artifact_id: str, title: str) -> str:
    """The rename dialog the reference has: dimmed background, the current name
    ready to edit, Cancel and Save.

    :target, not a <dialog>. A real dialog needs `showModal()` to open, and this
    gallery works with scripts off -- a rename that only exists when JavaScript
    ran is a rename that is missing on the day something else on the page threw.
    The fragment does the whole job: the panel appears when the URL matches,
    the backdrop is a link back to the page so clicking away closes it, and
    Cancel is the same link. It costs nothing in gallery.js, which has a size
    budget and better things to spend it on.

    What :target does not give is Escape-to-close, so gallery.js adds that one
    line as an upgrade rather than a requirement.

    `autofocus` puts the cursor in the field when it opens. Not `select()` --
    that needs script; the field is small enough that a reader can select it,
    and the common edit is appending or fixing a word rather than replacing the
    whole name.
    """
    ident = escape(artifact_id)
    return (
        f'<div class="dlg" id="rename">'
        f'<a class="dlg-back" href="/a/{ident}" aria-label="Cancel"></a>'
        f'<form class="dlg-card" method="post" action="/a/{ident}/rename">'
        "<h2>Rename page</h2>"
        f'<input name="title" value="{escape(title)}" aria-label="Page name"'
        ' autofocus autocomplete="off">'
        '<p class="dlg-actions">'
        f'<a class="btn" href="/a/{ident}">Cancel</a>'
        '<button class="btn primary" type="submit">Save</button>'
        "</p></form></div>"
    )


# The connect page's own look: a narrow column of plain cards. Inline because
# the gallery CSP allows style 'unsafe-inline' and nothing else uses it.
_CONNECT_CSS = (
    "<style>.cx{max-width:40rem;margin:1.5rem auto;display:grid;gap:1.25rem;grid-template-columns:minmax(0,1fr)}"
    ".cx section{border:1px solid var(--line);border-radius:12px;padding:1.1rem 1.25rem}"
    ".cx h2{margin:0 0 .5rem;font-size:1.05rem}.cx p{margin:.4rem 0;line-height:1.5}"
    ".cx input{font:inherit;padding:.5rem .6rem;border:1px solid var(--line);"
    "border-radius:8px;width:100%;box-sizing:border-box;margin:.35rem 0 .75rem;"
    "background:var(--card);color:var(--ink)}"
    ".cx .code{font:600 1.4rem/1.2 var(--mono-short);letter-spacing:.12em;text-transform:uppercase}"
    ".cx pre{white-space:pre-wrap;background:var(--well);padding:.75rem;border-radius:8px;"
    "font-size:.9rem;user-select:all;overflow-wrap:anywhere;overflow-x:auto;max-width:100%;box-sizing:border-box}.cx .err{color:var(--connect-err)}.cx .ok{color:var(--connect-ok)}"
    ".cx dl{display:grid;grid-template-columns:auto 1fr;gap:.25rem .75rem;margin:.5rem 0}"
    ".cx dt{opacity:.7}.cx .row{display:flex;gap:.5rem;flex-wrap:wrap}"
    # A box to tick stands beside its own name, on one line, never at a text field's width.
    ".cx .pick{display:flex;align-items:center;gap:.6rem;min-height:2.25rem;cursor:pointer;"
    "overflow-wrap:anywhere}.cx .pick input{flex:none;width:1.1rem;height:1.1rem;margin:0}"
    ".cx .pick+.row{margin-top:.75rem}"
    ".cx .boxes{display:flex;gap:.35rem;align-items:center;margin:.35rem 0 .9rem}"
    ".cx .boxes input{width:2.4rem;min-width:0;height:2.9rem;margin:0;padding:0;text-align:center;"
    "font:600 1.35rem var(--mono-short);text-transform:uppercase}"
    ".cx .boxes .dash{padding:0 .2rem;opacity:.5}</style>"
)


# One box per character on the connect page, advancing as he types and
# accepting a paste of the whole code anywhere (Jeremy, 23 Sep 2026; he chose
# that a full code continues on its own -- approving still needs a press).
# PROGRESSIVE: the page is a plain one-field form, and this only swaps the
# field for boxes, so with scripts off it works exactly as before. The boxes
# write back into that same field, so the server sees one value either way.
_CONNECT_JS = """(function(){
"use strict";
var prompt=document.querySelector("pre.prompt");
if(prompt&&navigator.clipboard){var c=document.createElement("button");
  c.type="button";c.className="btn";c.textContent="Copy";
  c.addEventListener("click",function(){
    navigator.clipboard.writeText(prompt.textContent).then(function(){
      c.textContent="Copied";setTimeout(function(){c.textContent="Copy"},2000)},
      function(){c.textContent="Select the text and copy it"})});
  prompt.parentNode.insertBefore(c,prompt.nextSibling)}
var form=document.querySelector("form.code-form");if(!form)return;
var single=form.querySelector("input[name=code]");if(!single)return;
var wrap=document.createElement("div");wrap.className="boxes";var boxes=[];var sent=false;
function clean(t){return String(t||"").toUpperCase().replace(/[^0-9A-Z]/g,"")}
function sync(){var v=boxes.map(function(b){return b.value}).join("");
  single.value=v.length===8?v.slice(0,4)+"-"+v.slice(4):v;
  if(v.length===8&&!sent){sent=true;form.submit()}}
function fill(from,text){var t=clean(text);var i=from;
  for(;i<8&&t;i++){boxes[i].value=t.charAt(0);t=t.slice(1)}
  boxes[Math.min(i,7)].focus();sync()}
function make(i){var b=document.createElement("input");
  b.type="text";b.maxLength=1;b.autocomplete="off";b.className="box";
  b.setAttribute("autocapitalize","characters");b.setAttribute("inputmode","text");
  b.setAttribute("aria-label","Character "+(i+1)+" of 8");
  b.addEventListener("focus",function(){b.select&&b.select()});
  b.addEventListener("input",function(){var v=clean(b.value);
    if(v.length>1){b.value="";fill(i,v);return}
    b.value=v;if(v&&i<7)boxes[i+1].focus();sync()});
  b.addEventListener("keydown",function(e){
    if(e.key==="Backspace"&&!b.value&&i>0){e.preventDefault();boxes[i-1].value="";boxes[i-1].focus();sent=false}
    else if(e.key==="ArrowLeft"&&i>0)boxes[i-1].focus();
    else if(e.key==="ArrowRight"&&i<7)boxes[i+1].focus()});
  b.addEventListener("paste",function(e){var d=e.clipboardData||window.clipboardData;
    if(!d)return;e.preventDefault();fill(0,d.getData("text"))});
  return b}
for(var i=0;i<8;i++){var b=make(i);boxes.push(b);wrap.appendChild(b);
  if(i===3){var s=document.createElement("span");s.className="dash";s.textContent="-";wrap.appendChild(s)}}
var pre=clean(single.value);single.type="hidden";single.parentNode.insertBefore(wrap,single);
for(var j=0;j<pre.length&&j<8;j++)boxes[j].value=pre.charAt(j);
boxes[Math.min(pre.length,7)].focus();
})();
"""


_APP_WORDS = {
    "read": "read pages, comments and questions",
    "write": "publish, comment and ask",
    "relay": "pass on your answers",
}


def _app_line(app, host: str) -> str:
    """An app of the signed-in person on `host`, as the via line (`agents.app_shown`). The
    machines page is the owner's, so the name is the owner's."""
    return agents.app_shown(app.agent, app.person, None, host).text()


def _apps_section(apps, confirm_app: str = "") -> str:
    """The "Connected apps" section (spec 10): one row per live app, Revoke asking once
    more, and the lapsed and revoked ones folded away. Never a token or a hash: the page
    reads only the consent row."""
    now = datetime.now(UTC)
    live = [a for a in apps if a.state(now) == "live"]
    gone = [a for a in apps if a.state(now) != "live"]
    parts = [
        (
            "<section><h2>Connected apps</h2>"
            f"<p>{len(live)} signed in as {escape(settings.owner_name())}.</p></section>"
        )
    ]
    for item in live:
        a = item.app
        ident = escape(a.id)
        shown = _app_line(a, item.host) if item.host else a.agent
        words = ", ".join(_APP_WORDS.get(p, p) for p in a.permissions) or "none"
        used = _ago(a.last_used_at) if a.last_used_at else "not since it connected"
        lapses = min(a.idle_expires_at, a.expires_at).strftime("%-d %b %Y")
        facts = [
            f"<dt>Permissions</dt><dd>{escape(words)}</dd>",
            f"<dt>Connected</dt><dd>{escape(_ago(a.created_at) or 'just now')}</dd>",
            f"<dt>Last used</dt><dd>{escape(used)}</dd>",
            f"<dt>Lapses on</dt><dd>{lapses}</dd>",
        ]
        if item.name:
            facts.insert(0, f"<dt>Calls itself</dt><dd>{escape(item.name)}</dd>")
        if confirm_app == a.id:
            action = (
                f'<p class="err">Revoke {escape(shown)}? It stops at its next call, and '
                "signing in from it again asks you once more. Its pages stay.</p>"
                f'<form method="post" action="/machines/apps/{ident}/revoke" class="row">'
                '<button class="btn primary" type="submit">Revoke</button>'
                '<a class="btn" href="/machines">Cancel</a></form>'
            )
        else:
            action = (
                '<form class="row" method="get" action="/machines">'
                f'<input type="hidden" name="revoke_app" value="{ident}">'
                '<button class="btn" type="submit">Revoke</button></form>'
            )
        parts.append(
            f"<section><h3>{escape(shown)}</h3><dl>{''.join(facts)}</dl>{action}</section>"
        )
    if gone:
        rows = []
        for i in gone:
            who = _app_line(i.app, i.host) if i.host else i.app.agent
            what = (
                f"revoked {_ago(i.app.revoked_at) or 'just now'}"
                if i.state(now) == "ended"
                else "lapsed"
            )
            rows.append(f"<li>{escape(who)} &middot; {escape(what)}</li>")
        parts.append(
            f"<section><details><summary>Revoked or lapsed ({len(gone)})</summary>"
            f"<ul>{''.join(rows)}</ul></details></section>"
        )
    return "".join(parts)


def _machine_people(db) -> tuple[list[tuple[str, str]], dict[str, str]]:
    """The people a machine can be marked for (id, shown name) and which agent is whose
    (`agent_person`), for the Machines page."""
    with db.connect() as conn:
        found = conn.execute("select id, name from person order by id").fetchall()
        mine = dict(conn.execute("select agent, person from agent_person").fetchall())
    return [(r[0], agents.person_label(r[0], r[1])) for r in found], mine


def _machine_page_people(db) -> dict:
    rows, mine = _machine_people(db)
    return {"people_rows": rows, "mine": mine}


def _belongs_form(ident: str, agent: str, people_rows, mine) -> str:
    """The control that marks a machine as one person's, or shared again. A personal machine reads
    what its person reads and still changes only its own pages."""
    if not people_rows:
        return ""
    current = mine.get(agent, "")
    options = [
        f'<option value=""{" selected" if not current else ""}>Shared (the house’s)</option>'
    ] + [
        f'<option value="{escape(pid)}"{" selected" if pid == current else ""}>'
        f"{escape(label)}"
        f"{'' if people.can_sign_in(pid) else ' (cannot sign in yet)'}</option>"
        for pid, label in people_rows
    ]
    return (
        f'<form method="post" action="/machines/{ident}/belongs" class="mx-row">'
        '<label>Belongs to <select name="belongs_to">' + "".join(options) + "</select>"
        '</label><button class="btn primary" type="submit">Save</button></form>'
        '<p class="mx-muted">A personal machine reads what its person reads, pages closed to '
        "agents included for the owner. It still changes only its own pages.</p>"
    )


class _KeyState(NamedTuple):
    """How a machine's key reads at a glance: `css` picks the badge colour, `attn` puts the
    machine under "Needs attention", `bad` makes that red rather than amber."""

    css: str
    text: str
    attn: bool = False
    bad: bool = False
    why: str = ""
    expired: bool = False


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _machine_state(m, now: datetime) -> _KeyState:
    """The key's state, worked out from what the page already has (there is no stored expiry):
    revoked; never used; idle over 14 days; a weekly key more than 7 days old (its swap is
    overdue); a weekly key in its last two days (renews soon); otherwise live."""
    if m.revoked_at is not None:
        return _KeyState("off", "Revoked")

    def age(moment: datetime) -> timedelta:
        return now - (moment if moment.tzinfo else moment.replace(tzinfo=UTC))

    issued = age(m.created_at)
    # The server refuses a weekly key older than ROTATING_MAX_AGE (keys.verify), whether
    # or not it was ever used: it no longer works, so it is not "a working key".
    if m.rotating and issued > keys.ROTATING_MAX_AGE:
        return _KeyState(
            "bad",
            "Expired",
            True,
            True,
            "Its key expired and is refused; connect it again",
            expired=True,
        )
    if m.last_used_at is None:
        return _KeyState(
            "warn", "Never used", True, False, "Not used since it connected"
        )
    idle = age(m.last_used_at)
    if idle > timedelta(days=14):
        return _KeyState(
            "warn", "Idle", True, False, f"Not seen for {_plural(idle.days, 'day')}"
        )
    if m.rotating and issued > timedelta(days=7):
        late = issued.days - 7
        return _KeyState(
            "bad",
            "Swap overdue",
            True,
            True,
            f"Weekly swap is {_plural(late, 'day')} late"
            if late > 0
            else "Weekly swap is due now",
        )
    if m.rotating and issued >= timedelta(days=5):
        return _KeyState("warn", "Key renews soon")
    return _KeyState("ok", "Live")


# The house's mark: a fixed drawing, no value of the page in it.
_HOUSE_ICON = (
    '<svg viewBox="0 0 16 16" aria-hidden="true">'
    '<path d="M8 2 1.5 7.5h2V13h3.5V9.5h2V13h3.5V7.5h2z"/></svg>'
)

_MACHINE_FILTERS = (
    ("all", "All"),
    ("shared", "Shared"),
    ("personal", "Personal"),
    ("attention", "Needs attention"),
)

# The Machines page's own look: one card per machine, built only from the named values in
# design.py. The filter is radio buttons and :has(), not script (the gallery's pages stay
# usable with scripts off), and every class here is prefixed so none can clash with the
# wall's own (.row, .btn, .bar).
_MACHINES_CSS = (
    "<style>.mx{margin:var(--space-10) 0 0}"
    ".mx-note{display:flex;align-items:center;border:1px solid var(--line);"
    "border-radius:.6rem;padding:var(--space-5) var(--space-75);margin:0 0 var(--space-10);"
    "font-size:var(--text-md);background:var(--accent-soft);color:var(--accent-ink)}"
    ".mx-head{display:flex;align-items:center;gap:var(--space-7);flex-wrap:wrap;"
    "margin:0 0 var(--space-6)}"
    ".mx-head h2{font:600 1.05rem/1.4 var(--sans);margin:0;flex:1 1 auto}"
    ".mx-head h2 span{font-weight:400;color:var(--muted);font-size:var(--text-md);"
    "margin-left:var(--space-5)}"
    ".mx-filters{display:flex;gap:var(--space-4);flex-wrap:wrap;margin:0 0 1.1rem}"
    ".mx-fr{position:absolute;opacity:0;width:1px;height:1px;pointer-events:none}"
    ".mx-filters label{cursor:pointer;border:1px solid var(--line);border-radius:999px;"
    "padding:var(--space-2) .7rem;font-size:var(--text-sm);color:var(--muted)}"
    ".mx-filters label:hover{border-color:var(--line-hover);color:var(--ink)}"
    ".mx-fr:checked+label{background:var(--accent-soft);border-color:transparent;"
    "color:var(--accent-ink);font-weight:600}"
    ".mx-fr:focus-visible+label{outline:2px solid var(--accent);outline-offset:2px}"
    ".mx-filters .mx-n{font-variant-numeric:tabular-nums;opacity:.75;"
    "margin-left:var(--space-3);font-weight:400}"
    ".mx:has(#mx-f-shared:checked) .mx-card[data-who=personal]{display:none}"
    ".mx:has(#mx-f-personal:checked) .mx-card[data-who=shared]{display:none}"
    ".mx:has(#mx-f-attention:checked) .mx-card:not([data-attn]){display:none}"
    ".mx:not(:has(#mx-f-all:checked)) .mx-gone{display:none}"
    ".mx-empty{display:none;border:1px dashed var(--line);border-radius:.7rem;"
    "padding:1.4rem;text-align:center;color:var(--muted);grid-column:1/-1}"
    ".mx:has(#mx-f-all:checked) .mx-empty[data-for=all],"
    ".mx:has(#mx-f-shared:checked) .mx-empty[data-for=shared],"
    ".mx:has(#mx-f-personal:checked) .mx-empty[data-for=personal],"
    ".mx:has(#mx-f-attention:checked) .mx-empty[data-for=attention]{display:block}"
    ".mx-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:var(--space-10);"
    "align-items:stretch}"
    "@media (max-width:46rem){.mx-grid{grid-template-columns:minmax(0,1fr)}}"
    ".mx-card{background:var(--card);border:1px solid var(--line);border-radius:.7rem;"
    "padding:.95rem 1.1rem .5rem;box-shadow:var(--shadow);display:flex;flex-direction:column;"
    "min-width:0}"
    ".mx-card[data-attn]{border-left:3px solid var(--now)}"
    ".mx-card[data-attn=bad]{border-left-color:var(--danger)}"
    ".mx-card.mx-off{box-shadow:none;background:transparent}"
    ".mx-card.mx-off .mx-name{color:var(--muted)}"
    ".mx-top{display:flex;align-items:flex-start;gap:var(--space-6);justify-content:space-between}"
    ".mx-name{font:600 1.05rem/1.35 var(--sans);margin:0;overflow-wrap:anywhere}"
    ".mx-sub{display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-2) var(--space-6);"
    "margin:var(--space-3) 0 0;font-size:var(--text-sm);color:var(--muted)}"
    ".mx-sub code,.mx-sess code{font-family:var(--mono);font-size:.92em}"
    ".mx-badge{display:inline-flex;align-items:center;gap:var(--space-35);white-space:nowrap;"
    "flex:none;font:600 var(--text-2xs)/1.2 var(--sans-system);letter-spacing:.03em;"
    "text-transform:uppercase;border-radius:999px;padding:.22rem .55rem .22rem .45rem;"
    "margin-top:.1rem}"
    '.mx-badge::before{content:"";width:.45rem;height:.45rem;border-radius:50%;'
    "background:currentColor}"
    ".mx-badge.ok{color:var(--ok);background:color-mix(in srgb,var(--ok) 14%,transparent)}"
    ".mx-badge.warn{color:var(--now-solid);"
    "background:color-mix(in srgb,var(--now) 16%,transparent)}"
    ".mx-badge.bad{color:var(--danger);background:var(--danger-soft)}"
    ".mx-badge.off{color:var(--muted);background:var(--well);border:1px solid var(--line)}"
    ".mx-owner{display:inline-flex;align-items:center;gap:var(--space-35);color:var(--ink)}"
    ".mx-av{display:inline-grid;place-items:center;width:1.2rem;height:1.2rem;"
    "border-radius:50%;background:var(--accent-soft);color:var(--accent-ink);"
    "font:600 .65rem/1 var(--sans-system)}"
    ".mx-av.house{background:var(--well);color:var(--muted);border:1px solid var(--line)}"
    ".mx-av svg{width:.75rem;height:.75rem;fill:currentColor}"
    ".mx-facts{display:grid;grid-template-columns:5rem minmax(0,1fr);"
    "gap:var(--space-2) var(--space-6);margin:.75rem 0 0;font-size:var(--text-sm)}"
    ".mx-facts dt{color:var(--muted)}"
    ".mx-facts dd{margin:0;overflow-wrap:anywhere}"
    ".mx-facts .mx-why{color:var(--now-solid)}"
    ".mx-facts .mx-why.bad{color:var(--danger)}"
    ".mx-sess{margin:.8rem 0 .7rem;padding:.65rem 0 0;border-top:1px solid var(--line)}"
    ".mx-sess h4{margin:0 0 var(--space-3);font:600 var(--text-xs)/1.4 var(--sans-system);"
    "color:var(--muted);letter-spacing:.04em;text-transform:uppercase}"
    ".mx-sess ul{list-style:none;margin:0;padding:0}"
    ".mx-sess li{font-size:var(--text-sm);padding:var(--space-2) 0;overflow-wrap:anywhere}"
    '.mx-sess li::before{content:"";display:inline-block;width:.35rem;height:.35rem;'
    "border-radius:50%;background:var(--line-hover);margin:0 .55rem .12rem 0}"
    ".mx-sess .mx-none{color:var(--muted);font-size:var(--text-sm);margin:0}"
    ".mx-more>summary{cursor:pointer;list-style:none;font-size:var(--text-sm);"
    "color:var(--accent-ink);margin:var(--space-3) 0 0}"
    ".mx-more>summary::-webkit-details-marker{display:none}"
    ".mx-more>summary:hover{text-decoration:underline}"
    ".mx-more .mx-less,.mx-more[open] .mx-all{display:none}"
    ".mx-more[open] .mx-less{display:inline}"
    ".mx-ctl{display:flex;align-items:flex-start;gap:var(--space-2);margin:auto -.45rem 0;"
    "padding:.35rem .45rem .45rem;border-top:1px solid var(--line);flex-wrap:wrap}"
    ".mx-ctl details{min-width:0}"
    ".mx-ctl details[open]{flex:1 1 100%}"
    ".mx-q{border:0;background:transparent;cursor:pointer;color:var(--muted);"
    "font-size:var(--text-sm);padding:var(--space-2) var(--space-5);border-radius:.4rem;"
    "text-decoration:none;list-style:none;display:inline-block}"
    ".mx-q::-webkit-details-marker{display:none}"
    ".mx-q:hover{background:var(--chip);color:var(--ink)}"
    ".mx-ctl details[open]>.mx-q{color:var(--ink);font-weight:600}"
    ".mx-q.mx-warn{margin-left:auto}"
    ".mx-q.mx-warn:hover{background:var(--danger-soft);color:var(--danger)}"
    ".mx-ctl form{padding:var(--space-3) var(--space-5) var(--space-5)}"
    ".mx-panel{margin:auto 0 0;padding:.75rem 0 .7rem;border-top:1px solid var(--line)}"
    ".mx-panel p{margin:0 0 .6rem;font-size:var(--text-sm)}"
    ".mx-panel.mx-confirm p{color:var(--danger)}"
    ".mx-row{display:flex;gap:var(--space-5);flex-wrap:wrap;align-items:center}"
    ".mx-row label{display:flex;gap:var(--space-5);align-items:center;flex-wrap:wrap;"
    "font-size:var(--text-sm);color:var(--muted)}"
    ".mx-row select,.mx-row input{font:inherit;font-size:var(--text-md);"
    "padding:var(--space-4) var(--space-6);border:1px solid var(--line);border-radius:.5rem;"
    "background:var(--paper);color:var(--ink);min-width:0;flex:1 1 9rem;max-width:16rem}"
    ".mx-row .btn{padding:var(--space-3) .7rem;font-size:var(--text-sm)}"
    ".mx .btn.danger{background:var(--danger-soft);border-color:var(--danger);"
    "color:var(--danger)}"
    ".mx-muted{color:var(--muted);margin:.6rem 0 0;font-size:var(--text-sm)}"
    ".mx-fold{margin:1.6rem 0 0}"
    ".mx-fold>summary{cursor:pointer;color:var(--muted);font-size:var(--text-md);"
    "padding:var(--space-3) 0}"
    ".mx-fold>summary:hover{color:var(--ink)}"
    ".mx-fold .mx-grid{margin-top:.7rem}"
    ".mx-apps{max-width:none;margin:2.2rem 0 0}</style>"
)


def _is_personal(m, mine) -> bool:
    return bool(mine) and m.agent in mine


def _machine_owner(m, people_rows, mine) -> str:
    """Whose the machine is: a person (their initial and name) or the house (shared)."""
    if not _is_personal(m, mine):
        return (
            '<span class="mx-owner"><span class="mx-av house" aria-hidden="true">'
            f"{_HOUSE_ICON}</span>Shared</span>"
        )
    shown = dict(people_rows).get(mine[m.agent], mine[m.agent])
    initial = (shown[:1] or "?").upper()
    return (
        f'<span class="mx-owner"><span class="mx-av" aria-hidden="true">{escape(initial)}</span>'
        f"{escape(shown)}’s</span>"
    )


def _machine_card(
    m, state: _KeyState, owner: str, confirm: str, people_rows, mine
) -> str:
    """One machine as a card: name and key-state badge, whose it is, its facts, its sessions as
    a short list and its controls. Every value of the machine goes through `escape`; the f-strings
    stay plain (an `escape()` is Markup, and `str + Markup` would escape the tags on the left)."""
    ident = escape(m.id)
    gone = m.revoked_at is not None
    used = _ago(m.last_used_at) if m.last_used_at else ""
    if gone:
        facts = [
            f"<dt>Revoked</dt><dd>{escape(_ago(m.revoked_at) or 'just now')}</dd>",
            f"<dt>Last used</dt><dd>{escape(used or 'not since it connected')}</dd>",
            f"<dt>Pages</dt><dd>{m.pages} (they stay)</dd>",
        ]
    else:
        facts = [
            f"<dt>Last seen</dt><dd>{escape(used or 'not since it connected')}</dd>",
            (
                "<dt>Key</dt><dd>renews itself weekly; this one issued "
                f"{escape(_ago(m.created_at) or 'just now')}</dd>"
                if m.rotating
                else f"<dt>Connected</dt><dd>{escape(_ago(m.created_at) or 'just now')}</dd>"
            ),
            f"<dt>Pages</dt><dd>{m.pages}</dd>",
        ]
        if state.why:
            facts.append(
                f'<dt>Check</dt><dd class="mx-why{" bad" if state.bad else ""}">'
                f"{escape(state.why)}</dd>"
            )
    sub = owner
    if m.label and m.label != m.agent:
        sub += f"<span>files pages as <code>{escape(m.agent)}</code></span>"
    body = ""
    if not gone:
        if m.sessions:
            items = [f"<li><code>{escape(s)}</code></li>" for s in m.sessions]
            more = ""
            if len(items) > 3:
                more = (
                    '<details class="mx-more"><summary>'
                    f'<span class="mx-all">Show all {len(items)}</span>'
                    '<span class="mx-less">Show fewer</span></summary>'
                    f"<ul>{''.join(items[3:])}</ul></details>"
                )
            listed = f"<ul>{''.join(items[:3])}</ul>{more}"
        else:
            listed = '<p class="mx-none">None labelled yet</p>'
        body = f'<div class="mx-sess"><h4>Recent sessions</h4>{listed}</div>'
        if confirm == m.id:
            body += (
                '<div class="mx-panel mx-confirm">'
                f"<p>Revoke {escape(m.name)}? Its key stops working at once, "
                "for every agent on that machine. Its pages stay. It can connect again "
                "later with a new code.</p>"
                f'<form method="post" action="/machines/{ident}/revoke" class="mx-row">'
                '<button class="btn danger" type="submit">Revoke</button>'
                '<a class="btn" href="/machines">Cancel</a></form></div>'
            )
        else:
            belongs = _belongs_form(ident, m.agent, people_rows, mine)
            belongs_ctl = (
                f'<details><summary class="mx-q">Belongs to…</summary>{belongs}</details>'
                if belongs
                else ""
            )
            body += (
                '<div class="mx-ctl">'
                '<details><summary class="mx-q">Rename</summary>'
                f'<form method="post" action="/machines/{ident}/rename" class="mx-row">'
                f'<input name="label" value="{escape(m.name)}" aria-label="Name" '
                'autocomplete="off"><button class="btn primary" type="submit">Save</button>'
                f"</form></details>{belongs_ctl}"
                f'<a class="mx-q mx-warn" href="/machines?revoke={ident}">Revoke</a></div>'
            )
    attrs = f' data-who="{"personal" if _is_personal(m, mine) else "shared"}"'
    if state.attn:
        attrs += f' data-attn="{"bad" if state.bad else "warn"}"'
    return (
        f'<article class="mx-card{" mx-off" if gone else ""}"{attrs}>'
        f'<div class="mx-top"><h3 class="mx-name">{escape(m.name)}</h3>'
        f'<span class="mx-badge {state.css}">{escape(state.text)}</span></div>'
        f'<p class="mx-sub">{sub}</p><dl class="mx-facts">{"".join(facts)}</dl>{body}</article>'
    )


def _connect_claude_section() -> str:
    """The "Connect your Claude" section (runcove-5t3oj.92 piece 3): the one address to paste into Claude.ai
    and three plain steps. Shown only while the sign-in door is open (`REAM_MCP_SIGN_IN` on and
    `/mcp` served through `REAM_MCP_PUBLIC_URL`); otherwise nothing, so the page is as it was.
    The address is `oauth.resource()`, built from settings and never from the request's Host or
    headers, and the section holds no token, key, client secret or cookie: read-only help text,
    so it has no `/api/v1` twin."""
    if not settings.current().mcp_signs_in():
        return ""
    address = escape(oauth.resource())
    return (
        '<div class="cx mx-connect"><section><h2>Connect your Claude</h2>'
        "<p>Add Ream to Claude.ai, so you can ask Claude about your pages and answer "
        "questions from a chat. Paste this address:</p>"
        f"<pre>{address}</pre>"
        "<ol>"
        "<li>In Claude.ai, add a custom connector and paste the address above.</li>"
        "<li>Sign in and approve on Ream's consent screen.</li>"
        '<li>Ask Claude something, such as "what is waiting on me".</li>'
        "</ol></section></div>"
    )


def _machines_page(
    machines,
    confirm: str = "",
    note: str = "",
    apps=(),
    confirm_app: str = "",
    people_rows=(),
    mine=None,
) -> str:
    """Every connected machine as a card (the owner's approved mock-up, 27-28 Nov 2026): its
    name, whose it is, the key's state as a badge, when it was last seen, its recent sessions and
    its controls (rename, belongs to, revoke, which asks once more before it acts,
    homelab-ij8.103), under a filter. All of it is worked out from the machines already read:
    no query per machine."""
    mine = mine or {}
    now = datetime.now(UTC)
    parts = [_CONNECT_CSS, _MACHINES_CSS, '<div class="mx">']
    if note:
        parts.append(f'<p class="mx-note" role="status">{escape(note)}</p>')
    working = [m for m in machines if m.revoked_at is None]
    states = {m.id: _machine_state(m, now) for m in machines}
    live = [m for m in working if not states[m.id].expired]
    gone = [m for m in machines if m.revoked_at is not None]
    parts.append(
        f'<div class="mx-head"><h2>Connected machines <span>{len(live)} with a working key'
        '</span></h2><a class="btn" href="/connect">Connect another machine</a></div>'
    )

    def matches(m, which: str) -> bool:
        if which == "shared":
            return not _is_personal(m, mine)
        if which == "personal":
            return _is_personal(m, mine)
        if which == "attention":
            return states[m.id].attn
        return True

    counts = {
        key: sum(1 for m in working if matches(m, key)) for key, _ in _MACHINE_FILTERS
    }
    pills = "".join(
        f'<input class="mx-fr" type="radio" name="mx-filter" id="mx-f-{key}"'
        f"{' checked' if key == 'all' else ''}>"
        f'<label for="mx-f-{key}">{label}<span class="mx-n">{counts[key]}</span></label>'
        for key, label in _MACHINE_FILTERS
    )
    parts.append(
        f'<div class="mx-filters" role="group" aria-label="Filter machines">{pills}</div>'
    )
    empties = "".join(
        f'<p class="mx-empty" data-for="{key}">'
        + (
            "Nothing needs attention. Every working key is live."
            if key == "attention"
            else "No machines here."
        )
        + "</p>"
        for key, _ in _MACHINE_FILTERS
        if not counts[key]
    )
    cards = "".join(
        _machine_card(
            m,
            states[m.id],
            _machine_owner(m, people_rows, mine),
            confirm,
            people_rows,
            mine,
        )
        for m in working
    )
    parts.append(f'<div class="mx-grid">{cards}{empties}</div>')
    if gone:
        cards = "".join(
            _machine_card(
                m,
                states[m.id],
                _machine_owner(m, people_rows, mine),
                "",
                people_rows,
                mine,
            )
            for m in gone
        )
        parts.append(
            f'<details class="mx-fold mx-gone"><summary>Revoked ({len(gone)})</summary>'
            f'<div class="mx-grid">{cards}</div></details>'
        )
    parts.append("</div>")
    parts.append(_connect_claude_section())
    if apps:
        parts.append(
            f'<div class="cx mx-apps">{_apps_section(apps, confirm_app)}</div>'
        )
    return "".join(parts)


_READERS_CSS = (
    "<style>.cx .rk{color:var(--muted)}"
    ".cx .tot{display:flex;gap:1.5rem;flex-wrap:wrap;margin:.5rem 0}"
    ".cx .tot>span{display:flex;align-items:baseline;gap:var(--space-5)}"
    ".cx .tot b{font-size:var(--text-md)}"
    ".cx .chart{display:flex;align-items:flex-end;gap:2px;height:3.5rem;margin:.35rem 0 var(--space-3);"
    "border-bottom:1px solid var(--line)}"
    ".cx .bar{flex:1;min-height:1px;background:var(--accent);opacity:.85;border-radius:2px 2px 0 0}"
    ".cx .bar.nil{background:var(--line);opacity:1}"
    ".cx table{width:100%;border-collapse:collapse;font-size:var(--text-sm)}"
    ".cx th,.cx td{text-align:left;padding:var(--space-4) var(--space-5);"
    "border-bottom:1px solid var(--line)}"
    # The table's first and last cells carry no side padding, and the Back button's form
    # sheds the wall's `.row` left padding (it is the wall's row rule, leaking in by its
    # class name), so the headings, the table's text and the button share one left edge.
    ".cx .row{padding-left:0}"
    ".cx th:first-child,.cx td:first-child{padding-left:0}"
    ".cx th:last-child,.cx td:last-child{padding-right:0}"
    ".cx .muted{color:var(--muted)}"
    ".cx .scale{display:flex;justify-content:space-between;gap:var(--space-5);"
    "margin:0 0 .9rem;font-size:var(--text-xs);"
    "color:var(--muted)}</style>"
)

_KIND_LABELS = (
    ("owner", "You"),
    ("external", "People with a link"),
    ("agent", "Other agents"),
)


def _opened_times(n: int) -> str:
    """ " &middot; opened 3 times", or nothing for a link nobody has opened."""
    return f" &middot; opened {n} time{'' if n == 1 else 's'}" if n else ""


def _short_day(day: str) -> str:
    """ "2026-11-21" as "21 Nov" (the gallery's own short date, as in "Updated 23 Nov")."""
    d = datetime.fromisoformat(day)
    return f"{d.day} {d:%b}"


def _bar(day: str, n: int, peak: int) -> str:
    """One day's bar: a box whose height is a share of the peak (an integer computed
    here), with its date and count as the hover text and for a screen reader."""
    words = f"{_short_day(day)}: {n} view{'' if n == 1 else 's'}"
    height = max(3, round(100 * n / peak)) if n else 1
    return (
        f'<i class="bar{"" if n else " nil"}" style="height:{height}%" role="img" '
        f'title="{words}" aria-label="{words}"></i>'
    )


def _readers_page(report: dict, title: str) -> str:
    """The owner's twin of `GET /pages/{id}/stats` (runcove-5t3oj.158.1): the same
    `pageviews.report()` drawn for a person, server-rendered with no script. Every
    string from outside (a recipient's email, the title) goes through `escape`; the
    bars are CSS boxes whose heights are integers computed here."""
    ident = escape(report["artifact_id"])
    totals = report["totals"]
    parts = [
        _CONNECT_CSS,
        _READERS_CSS,
        f'<div class="cx"><section><h2>Readers of {escape(title)}</h2>',
    ]
    if report["since"]:
        parts.append(
            f'<p class="muted">First view counted on {escape(report["since"])} (UTC). '
            "Views before then were not kept, so read a zero there as unknown.</p>"
        )
    if not any(totals.values()):
        parts.append("<p>Nobody has read this page yet.</p>")
    parts.append(
        '<div class="tot">'
        + "".join(
            f'<span><span class="rk">{label}</span><b>{int(totals[kind])}</b></span>'
            for kind, label in _KIND_LABELS
        )
        + "</div>"
    )
    days = report["days"]
    for kind, label in _KIND_LABELS:
        peak = max((d[kind] for d in days), default=0)
        bars = "".join(_bar(d["day"], int(d[kind]), peak) for d in days)
        total = sum(d[kind] for d in days)
        # The chart is a group whose bars are each an image with their own words,
        # because the children of an `img` are presentational and a screen reader
        # would skip them. The peak and the first and last day size the bars for
        # a reader who has no pointer to hover them.
        parts.append(
            f"<h3>{label}, last {len(days)} days</h3>"
            f'<div class="chart" data-kind="{kind}" role="group" '
            f'aria-label="{label}: {total} views in {len(days)} days">'
            f"{bars}</div>"
            + (
                f'<div class="scale"><span>{_short_day(days[0]["day"])}</span>'
                f"<span>{f'Peak {peak} a day' if peak else 'No views'}</span>"
                f"<span>{_short_day(days[-1]['day'])}</span></div>"
                if days
                else ""
            )
        )
    shares = report["shares"]
    if shares:
        rows = "".join(
            f"<tr><td>{escape(s['email'])}"
            + (' <span class="muted">(withdrawn)</span>' if s["withdrawn"] else "")
            + f"</td><td>{int(s['opens'])}</td><td>"
            + (
                str(escape(_ago(datetime.fromisoformat(s["last_opened_at"]))))
                if s["last_opened_at"]
                else "not opened yet"
            )
            + "</td></tr>"
            for s in shares
        )
        parts.append(
            "<h3>People you shared it with</h3><table><thead><tr><th>Person</th>"
            f"<th>Opens</th><th>Last opened</th></tr></thead><tbody>{rows}</tbody></table>"
        )
    parts.append(
        f'<form class="row"><a class="btn" href="/a/{ident}">Back to the page</a></form>'
        "</section></div>"
    )
    return "".join(parts)


def _people_section(
    artifact_id: str, people: list, mail_on: bool, opens: dict[str, int] | None = None
) -> str:
    """Sharing with one person by email (homelab-ij8.16, his (1a)): their own
    link, confirmed on each new device by a code sent to their inbox; he sees
    who has access and withdraws each person separately."""
    ident = escape(artifact_id)
    rows = "".join(
        f"<li>{escape(p.email)} &middot; shared {escape(_ago(p.created_at) or 'just now')}"
        + (
            f" &middot; last opened {escape(_ago(p.last_opened_at))}"
            if p.last_opened_at
            else " &middot; not opened yet"
        )
        + _opened_times((opens or {}).get(p.email, 0))
        + f'<form method="post" action="/a/{ident}/share/email/{escape(p.id)}/withdraw" '
        'style="display:inline"> <button class="btn" type="submit">Withdraw</button></form></li>'
        for p in people
    )
    listing = f"<ul>{rows}</ul>" if people else "<p>Nobody yet.</p>"
    if not mail_on:
        form = '<p class="err">Email isn\'t set up on this service yet, so nobody can be added.</p>'
    else:
        form = (
            f'<form method="post" action="/a/{ident}/share/email" class="row">'
            '<input name="email" type="email" placeholder="name@example.com" '
            'aria-label="Email address" required autocomplete="email">'
            '<button class="btn primary" type="submit">Send them a link</button></form>'
        )
    return (
        "<section><h2>Share with a person</h2>"
        "<p>They get their own link by email. The first time they open it on a "
        "device, they press \u201cEmail me a code\u201d and confirm with the code "
        "then sent to the same address, so forwarding the email doesn't let "
        "anyone else in.</p>"
        f"{form}<h2>Who has access</h2>{listing}</section>"
    )


def _links_section(
    artifact_id: str,
    share_live: bool,
    links_list: list[dict],
    origin: str | None,
    has_db: bool,
    minted: tuple[str, str] | None = None,
) -> str:
    """The Share sheet's part for a live page's links (live pages slice 4): the share link's row
    and the contributor links, owner only. Hidden, with one line saying why, when no link host is
    set or the page declares no database. `minted` is `(label, address)` of a link just made: shown
    here once, on the answer to the POST, and never stored."""
    ident = escape(artifact_id)
    if origin is None or not has_db:
        why = (
            "no link host is set on this service"
            if origin is None
            else "this page declares no database"
        )
        return (
            f"<section><h2>Contributor links</h2><p>Not available: {why}.</p></section>"
        )
    state_now = "live" if share_live else "not live"
    out = [
        f"<section><h2>Links to a live page</h2><p>Share link: <b>view</b>, {state_now}.</p>"
    ]
    if minted is not None:
        label, address = minted
        out.append(
            f'<p class="ok">Contributor link {escape(label) or "(no label)"} made. '
            "This address is shown once: copy it now, it cannot be shown again.</p>"
            f'<pre class="prompt">{escape(address)}</pre>'
        )
    rows = []
    for ln in links_list:
        live = ln["withdrawn_at"] is None
        state = (
            "live"
            if live
            else f"withdrawn {escape(_ago(ln['withdrawn_at']) or 'just now')}"
        )
        last = (
            escape(_ago(ln["last_write_at"]) or "just now")
            if ln["last_write_at"]
            else "never"
        )
        form = (
            f'<form method="post" action="/a/{ident}/share/links/{escape(ln["id"])}/withdraw"'
            ' style="display:inline"> <button class="btn" type="submit">Withdraw</button></form>'
            if live
            else ""
        )
        rows.append(
            f"<li><b>{escape(ln['label']) or '(no label)'}</b> &middot; {escape(ln['level'])}"
            f" &middot; {state} &middot; {int(ln['writes'])} writes"
            f" &middot; {int(ln['docs_written'])} documents written"
            f" &middot; last write {last} &middot; made by {escape(ln['created_by'])}{form}</li>"
        )
    out.append(
        f"<ul>{''.join(rows)}</ul>" if rows else "<p>No contributor links yet.</p>"
    )
    out.append(
        f'<form method="post" action="/a/{ident}/share/links" class="row">'
        '<input name="label" maxlength="60" placeholder="Label, for example Tuesday group" '
        'aria-label="Label">'
        '<button class="btn primary" type="submit">New contributor link</button></form>'
        "<p>A contributor link lets whoever holds it read the page and write to its "
        "database. At most 4 can be live at once.</p></section>"
    )
    return "".join(out)


def _share_page(
    artifact_id: str,
    title: str,
    token: str | None,
    note: str = "",
    people: list | None = None,
    mail_on: bool = False,
    opens: dict[str, int] | None = None,
    links_html: str = "",
) -> str:
    """Sharing one page with people outside his space (homelab-ij8.101). The
    link shows the latest version, just the page; he can stop it at any time.
    The link sits in a `pre.prompt` so /connect.js gives it the same Copy
    button as the starter prompt."""
    ident = escape(artifact_id)
    parts = [_CONNECT_CSS, '<div class="cx">']
    if note:
        parts.append(f'<section><p class="ok">{escape(note)}</p></section>')
    if token:
        parts.append(
            f"<section><h2>{escape(title)} is shared</h2>"
            "<p>Anyone with this link can read the page, always its latest version. "
            "They see just the page: not your questions, not your answers, not the "
            "gallery.</p>"
            f'<pre class="prompt">{escape(store.share_url(artifact_id, token))}</pre>'
            f'<form method="post" action="/a/{ident}/share/stop" class="row">'
            '<button class="btn" type="submit">Stop sharing</button></form>'
            "<p>Stopping kills this link at once. Sharing again makes a new one.</p>"
            "</section>"
        )
    else:
        parts.append(
            f"<section><h2>Share {escape(title)}</h2>"
            "<p>Create a link anyone can open without logging in. It shows the "
            "latest version of this page, and nothing else from your space. You can "
            "stop it at any time.</p>"
            f'<form method="post" action="/a/{ident}/share" class="row">'
            '<button class="btn primary" type="submit">Create link</button>'
            f'<a class="btn" href="/a/{ident}">Cancel</a></form></section>'
        )
    parts.append(_people_section(artifact_id, people or [], mail_on, opens))
    parts.append(links_html)
    parts.append("</div>")
    return "".join(parts)


# SELECT TEXT, THEN COMMENT ON IT (homelab-ij8.18). The page reports a
# selection (content._viewer_report); this puts a Comment button under it and,
# pressed, opens the comments drawer with the quote shown and the anchor ready
# to save with the comment. Its own file, not gallery.js, which is at its size
# budget. Only its own frame, on its own origin, is listened to, and nothing
# the page sends is ever put into the document as markup: the quote goes in via
# textContent, the anchor into a hidden field the service validates.
#
# MARKS ON THE PAGE (page review step 1, homelab-ij8.108). The page embeds its
# open marks (comments.marks_for_page: id, kind, quote, anchor -- never a note)
# as JSON; once the frame reports its state they are posted into it, once per
# load of the frame and only to its own origin, and the shim paints them. A new
# document in the frame is sent them on its `load` too, without waiting for a
# state report it may already have sent; repainting is idempotent. Its
# reply names the marks it could not place, and that becomes one line in the
# comments drawer -- counted against this page's OWN mark ids, each once, so a
# page cannot make the line say anything but a true count of Jeremy's marks.
_COMMENTS_JS = """(function(){
"use strict";
/*WAIT*/
// Every request says whom this page was drawn for: the server refuses it for anybody else (`signin.not_theirs`).
function asViewer(h){var v=document.body&&document.body.getAttribute&&document.body.getAttribute("data-viewer");if(v)h["X-Ream-Viewer"]=v;return h}
var f=document.getElementById("artifact-frame");if(!f)return;
var o;try{o=new URL(f.src).origin}catch(e){return}
// The frame scrolls itself: in full screen, or for a page that asked for a frame the
// window's height (gallery.js sets data-frame). Page offsets then point at nothing.
function vpf(){try{return f.getAttribute("data-frame")==="viewport"}catch(x){return false}}
function own(){return !!document.fullscreenElement||vpf()}
function barH(){try{var b=document.querySelector(".bar.bleed"),h=b?b.getBoundingClientRect().height:0;
  return typeof h==="number"&&isFinite(h)&&h>0?h:0}catch(x){return 0}}
var mk=document.getElementById("artifact-marks"),marks=[],known=Object.create(null),sent=false;
try{marks=JSON.parse(mk?mk.textContent:"[]");if(!Array.isArray(marks))marks=[]}catch(e){marks=[]}
marks.forEach(function(m){if(m&&typeof m.id==="string")known[m.id]=1});
function sendMarks(){if(sent||!marks.length)return;sent=true;
  try{f.contentWindow.postMessage({type:"artifact-marks",marks:marks},o)}catch(e){}}
// LIVE (/live.js): the marks changed under an open page -- an agent's new, settled or
// reopened thread. Unlike the first send, an EMPTY set is sent too, so the frame
// un-paints what is no longer open; the frame answers with `artifact-marks-placed`,
// which refreshes the unplaced line and the Back/Forward order.
if(document.addEventListener)document.addEventListener("ream-marks",function(e){
  var m=e&&e.detail;if(!Array.isArray(m))return;
  marks=m.filter(function(x){return x&&typeof x.id==="string"});known=Object.create(null);
  marks.forEach(function(x){known[x.id]=1});sent=true;list();landed();sortPanel();resync();shifted();
  try{f.contentWindow.postMessage({type:"artifact-marks",marks:marks},o)}catch(x){}});
function unplacedLine(ids,overflow){var p=document.getElementById("marks-unplaced");if(!p)return;
  var n=0,seen=Object.create(null);
  ids.slice(0,200).forEach(function(id){if(typeof id==="string"&&known[id]&&!seen[id]){seen[id]=1;n++}});
  // The shim itself caps how many unplaced ids it names and folds the rest
  // into `overflow` (homelab-ij8.111, follow-up Item 2), so the true count
  // this line says is the ids actually given PLUS that number -- never just
  // the ids, or a page with many unplaced marks would undercount its own
  // line. `overflow` is untrusted the same way `ids` already is: only a
  // finite non-negative integer is ever added, and even a genuine one from a
  // huge page is capped, so a forged message cannot make this line print an
  // arbitrary number.
  if(typeof overflow==="number"&&isFinite(overflow)&&overflow>0&&overflow===Math.floor(overflow))
    n+=Math.min(overflow,100000);
  p.textContent=n?n+(n===1?" mark":" marks")+" could not be placed on this version of the page.":"";p.hidden=!n}
if(f.addEventListener)f.addEventListener("load",function(){sent=false;sendMarks()});
window.addEventListener("message",function(e){try{
  if(e.source!==f.contentWindow||e.origin!==o)return;var d=e.data;
  if(!d||typeof d!=="object")return;
  if(d.type==="artifact-state")sendMarks();
  else if(d.type==="artifact-marks-placed"&&Array.isArray(d.unplaced)){
    order=Array.isArray(d.order)?d.order.slice(0,200).filter(function(id){return typeof id==="string"}):[];unplacedLine(d.unplaced,d.overflow);sortPanel();shifted();spots(d.rects);
    if(back&&order.indexOf(back)>=0){var bk=back;back=null;go(bk)}}
}catch(x){}});
// Something of the page's, or a refresh, may have moved what is pressed here: no pointer's press
// on it for a moment (/gallery.js measures whether it did).
function shifted(ms){try{document.dispatchEvent(new CustomEvent("ream-look",{detail:ms}))}catch(x){}}
// The writing card changed or went, and not always in a press: an answer came, a picture was
// read. Looked at once this turn is over, so that nobody's later press finds it as news.
function later(){setTimeout(function(){shifted(350)},0)}
// What the reader's own press brought up, once its answer came: taken in, and nothing waits for it.
function ownAct(act){shifted(350);try{act()}finally{shifted(0)}}
document.addEventListener("ream-say",function(e){var t=String(e.detail||"");hint(t,t.length>60?7000:0)});
// THE DOCKED PANEL. Opened and closed by a class on <body>, never by the
// fragment: no navigation, no history entry, nothing laid over the page. The
// bar's button and the close control are intercepted; Escape closes; the
// state is this viewer's and this page's, in localStorage under a key per
// page id (open on one page is not open on the next), and storage that
// throws or is missing costs only the memory. `.cjs` hands the panel from :target to this.
// A link to #comments (the scope tabs, a scriptless redirect) opens it for
// this visit only -- it is not written to the memory -- and the fragment is
// replaced away so a reload obeys the memory rather than the old link.
var P=document.getElementById("comments"),B=document.body,bar=null,
  seg=String(location.pathname||"").split("/"),K="ream.comments.open:"+(seg[1]==="a"&&seg[2]?seg[2]:seg.join("/"));
var openBtn=null,escHook=null,shutCard=null;
function isOpen(){return !!(B&&B.classList.contains("cpanel-open"))}
function panel(on,keep){if(!P)return;B.classList.toggle("cpanel-open",on);
  var c=document.querySelector(".cbtn");if(c)c.setAttribute("aria-expanded",on?"true":"false");
  // The frame reflows to its new width and reports its height on `resize`;
  // a writing card placed against the old layout would point at nothing.
  if(shutCard)shutCard();if(!busy())hide();
  if(!keep)try{window.localStorage.setItem(K,on?"1":"0")}catch(x){}}
// THE LIST. One row for each comment, in the group it belongs in (the server's markup); the
// page's questions have a row each too, made here from their cards, which leads to the card.
// `list()` puts all of that right after anything changed: the questions' rows, what the
// search hides, which groups have anything to show, and the number on the bar's button.
var find=P&&P.querySelector?P.querySelector("#cfind"):null,wasOpen=null;
function all(q,r){return Array.prototype.slice.call((r||P).querySelectorAll(q))}
function box(li){return li&&li.querySelector?li.querySelector("details.cit"):null}
function text(e){return e?String(e.textContent||"").replace(/\\s+/g," ").trim():""}
// The groups of the page being looked at: with all pages listed, those under its name.
function here(){return P.querySelector('.cgroup[data-page="'+P.getAttribute("data-page")+'"]')||
  (P.querySelector(".cgroup")?null:P)}
function file(li,at){var r=at||here();if(!r)return false;
  var g=r.querySelector(li.classList.contains("settled")?".cpane-resolved":li.classList.contains("yours")?".cg-you":".cg-sent"),
    ul=g&&g.querySelector("ul.threads");
  // A refresh may have brought the same thread while this answer was on its way.
  var id=li.getAttribute("data-mark-id");
  if(id)all("li.thread").forEach(function(x){if(x!==li&&x.getAttribute("data-mark-id")===id)drop(x)});
  if(!ul)return false;if(li.parentNode!==ul)ul.appendChild(li);return true}
function asked(){var r=here(),seen=Object.create(null);if(!r)return;
  all("li.cask").forEach(function(li){if(document.activeElement&&li.contains(document.activeElement))seen.focus=li.getAttribute("data-ask");li.remove()});
  var rows=[];
  document.querySelectorAll("[data-decision-id]").forEach(function(el){
    var id=el.getAttribute("data-decision-id"),q=el.querySelector(".q");
    if(!q||seen["q "+id]||el.closest("#comments"))return;seen["q "+id]=1;
    var fm=el.querySelector("form.choose"),off=el.classList.contains("off"),
      done=off||!fm||!!fm.getAttribute("data-answer"),un=el.querySelector(".unsent.on"),
      ch=el.querySelector(".opt.chosen"),tag=ch&&ch.querySelector(".tag"),
      th=el.querySelectorAll(".nthread .cmt"),mine=th.length&&th[th.length-1].classList.contains("human");
    var li=document.createElement("li"),b=document.createElement("button"),a=document.createElement("span"),t=document.createElement("span");
    li.className="cask"+(done?" settled":mine?"":" yours");li.setAttribute("data-ask",id);
    b.type="button";b.className="crow";a.className="cabout";a.textContent=text(q);
    t.className="clast"+(un?" unsent-row":"");
    t.textContent=off?"Withdrawn by the agent.":un?text(un):done?"Your answer: "+(ch?text(ch).slice(0,text(ch).length-text(tag).length).trim():""):
      mine?"Your remark is with the agent. The question is still open.":"The agent asks. Answer it on the page.";
    b.addEventListener("click",function(){
      if((window.innerWidth||0)<640)panel(false);
      for(var p=el;p;p=p.parentElement)if(p.tagName==="DETAILS")p.open=true;
      el.scrollIntoView({block:"center",behavior:"smooth"});
      var f1=el.querySelector('input[type="radio"]:checked:enabled,input[type="radio"]:enabled');if(f1)f1.focus({preventScroll:true})});
    b.appendChild(a);b.appendChild(t);li.appendChild(b);li.card=el;rows.push(li)});
  // Before the comments of the same group, in the order they stand on the page.
  rows.reverse().forEach(function(li){if(!file(li))return;var ul=li.parentNode;ul.insertBefore(li,ul.firstChild);
    if(seen.focus===li.getAttribute("data-ask"))li.firstChild.focus({preventScroll:true})})}
// A reply begun and not sent shows on its row.
function begun(li){var d=box(li),t=li.querySelector(".clast"),w=wip[li.getAttribute("data-mark-id")];if(!d||!t)return;
  if(li.said===undefined)li.said=t.textContent;
  var v=w&&li.querySelector(".creply [name=body]")?(w.o+" "+w.t).trim()||(w.p.length?"a picture":""):"";
  var x=v?"":editing(li);
  t.textContent=v?(w.sent?"Sending: ":"Not sent yet: ")+v:x?"Edit not sent yet: "+x:li.said;t.classList.toggle("unsent-row",!!(v||x))}
function sift(){var w=find?find.value.trim().toLowerCase():"",any=0;
  function hit(e){var t=e.card?text(e)+" "+text(e.card):e.classList.contains("thread")?
      all(".cquote,.cwhole,.cmt p,.cwas,.clast",e).map(text).join(" "):text(e);
    var on=!w||t.toLowerCase().indexOf(w)>=0;e.hidden=!on;if(on)any++;return on}
  all("li.thread,li.cask,.cdrafts button").forEach(hit);
  all(".cg,.cgroup,.cdrafts").forEach(function(g){g.hidden=!g.querySelector(".threads > li:not([hidden]),.cdrafts > button:not([hidden])")});
  all(".cpane-resolved").forEach(function(d){var n=d.querySelector(".tn");if(n)n.textContent=String(d.querySelectorAll(".threads > li:not([hidden])").length);
    // Looking for something looks in the resolved ones too; afterwards the fold is as it was.
    if(w){if(d.was===undefined)d.was=d.open;d.open=true}else if(d.was!==undefined){d.open=d.was;delete d.was}});
  var no=P.querySelector(".cnone");
  if(w&&!any){if(!no){no=document.createElement("p");no.className="cnone";no.setAttribute("role","status");P.insertBefore(no,P.querySelector(".cfoot"))}
    no.textContent="No comment "+(P.querySelector(".colder")?"listed here ":"")+"has \u201c"+find.value.trim()+"\u201d in it."}
  else if(no)no.remove();
  var em=P.querySelector(".cempty");if(em)em.hidden=!!w||!!P.querySelector("li.thread,li.cask")}
function count(){var r=here(),c=document.querySelector(".cbtn"),o=P.querySelector(".colder");if(!r&&!o||!c)return;
  // Where not everything is listed the server says how many this page has; its questions are rows made here.
  function num(q,k){return o?Number(o.getAttribute(k))+all(q+" .threads > li.cask").length:r.querySelectorAll(q+" .threads > li").length}
  var y=num(".cg-you","data-you"),n=o?Number(o.getAttribute("data-open"))+all(".cg-you li.cask,.cg-sent li.cask").length:y+num(".cg-sent",""),s=c.querySelector(".cn");
  if(!n){if(s)s.remove();c.classList.remove("has");return}
  if(!s){s=document.createElement("span");c.appendChild(s)}
  c.classList.add("has");s.className=y?"cn you":"cn";s.textContent=y?y+" for you":String(n)}
function list(){Object.keys(wip).forEach(settle);Object.keys(eds).forEach(edShow);if(P)edRead(P);if(!P||!P.querySelectorAll||!P.querySelector(".cg"))return;asked();all("form.creply").forEach(asks);all("li.thread").forEach(begun);sift();count()}
if(P&&B&&B.classList){
  B.classList.add("cjs");
  var x0=P.querySelector(".cclose");
  if(x0&&x0.parentNode){var xb=document.createElement("button");xb.type="button";xb.className="cclose";
    xb.setAttribute("aria-label","Close comments");xb.textContent=x0.textContent;x0.parentNode.replaceChild(xb,x0)}
  var st=null;try{st=window.localStorage.getItem(K)}catch(x){}
  var linked=location.hash==="#comments";
  if(linked)try{window.history.replaceState(null,"",location.pathname+location.search)}catch(x){}
  panel(linked||st==="1",true);
  document.addEventListener("click",function(e){
    var t=e.target&&e.target.closest?e.target.closest(".cbtn,.cclose"):null;
    if(t){e.preventDefault();var shut=t.className==="cclose";
      if(!shut&&openBtn&&String(t.className).indexOf("cbtn")>=0){openBtn();return}
      panel(!shut&&!isOpen());
      // The close button is inside what just hid: keyboard focus would fall
      // to <body>, so it goes back to the control that opens the panel.
      if(shut){var c=document.querySelector(".cbtn");if(c&&c.focus)c.focus()}return}
    // A #comments link to THIS page (the scope tab already on, this page's
    // group in all-pages) would push a history entry for nothing: open instead.
    var a=e.target&&e.target.closest?e.target.closest('a[href$="#comments"]'):null;
    if(a&&a.pathname===location.pathname&&a.search===location.search){e.preventDefault();panel(true);
      // Words the agent never got (under a hub question): into the box for the whole page, with
      // the question they were about. Nothing is sent.
      var lost=a.className==="lostgo"&&a.closest("li"),b=lost&&document.querySelector("#cwhole textarea");
      if(b){var q=a.closest(".ask").querySelector(".q").textContent,
        w="On \u201c"+q+"\u201d: "+lost.querySelector("p").textContent;
        if(b.value.indexOf(w)<0)b.value=b.value.trim()?b.value.trim()+"\\n\\n"+w:w;
        b.dispatchEvent(new Event("input",{bubbles:true}));b.focus()}}});
  // Capture, so this runs before gallery.js: an open dialog or menu is what
  // Escape closes first, and the panel only when nothing else is open.
  window.addEventListener("keydown",function(e){
    if(edEscape(e))return;
    if(e.key==="Escape"&&hc){hide(true);if(e.stopPropagation)e.stopPropagation();return}
    if(e.key==="Escape"&&escHook&&!document.querySelector(".dlg:target,details.menu[open]")&&escHook()){
      if(e.stopPropagation)e.stopPropagation();return}
    if(e.key!=="Escape"||!isOpen()||document.querySelector(".dlg:target,details.menu[open]"))return;
    // The search is emptied first; the panel stays until the next one.
    if(find&&find.value&&document.activeElement===find){e.preventDefault();find.value="";sift();return}
    var back=P.contains(document.activeElement);panel(false);
    if(back){var c=document.querySelector(".cbtn");if(c&&c.focus)c.focus()}},true)}
// HOVER CARDS. When the pointer rests 150 ms on marked text, the page says
// WHICH mark and WHERE -- `artifact-mark-hover` {id, rect}, nothing else -- and
// a card with that comment appears beside it. The card is drawn HERE, in
// Jeremy's origin, never in the agent's page, and it is a COPY of the panel's
// own thread (the server-escaped markup, found by `data-mark-id`): nothing the
// page sends is ever rendered. Only its own frame at its own origin is heard;
// an id that is not one of this page's marks is ignored; the rect must be four
// finite numbers and is clamped into the frame, and the card into the window.
// A flood cannot show a card that has not rested: a new id restarts the rest.
// `artifact-mark-open` is a press on the line at the edge of a part with comments: the card
// comes at once and stays until a press elsewhere, Escape or a scroll. It goes otherwise
// on `artifact-mark-leave` after a 250 ms grace (so the pointer can
// reach it), on leaving the card, on scroll, and when the panel moves the
// page. It does what the panel does for that thread (9 Nov 2026): the whole thread, a
// reply box, Resolve or Reopen (a plain POST to the panel's own form action, then
// the panel is refreshed; after Resolve the card goes to the next open comment, after
// Reopen it is redrawn), and Back and Forward. There is
// no Open: the panel is for scanning. A reply being written (the box has the cursor, or
// text) is never thrown away by any of those -- on a phone, the keyboard coming up
// scrolls the window -- so the card then goes only on Escape (which is the card's alone)
// or a press outside it. A sent reply redraws the card from the thread as the server
// returns it. In full screen it lives inside the full-screen element, the one part of
// the page that is drawn.
var hc=null,hid=null,stay=false,hr=null,want=null,ht=0,hg=0,pend=null;
// A PRESS ON THE CARD IS NEVER REDRAWN FROM UNDER THE FINGER (runcove-5t3oj.178): a click is a
// press and a release on the same element, so a live swap of the panel (`resync`) that rebuilt
// the card between the two lost the click. `pr` is true from a pointer press inside the card to
// its release; a resync then waits (`rs`) and runs once the click has been delivered.
var pr=false,rs=false;
function host(){return document.fullscreenElement||document.body}
function busy(){var i=hc&&hc.querySelector?hc.querySelector(".creply [name=body]"):null;
  return !!(i&&(document.activeElement===i||i.value||pick(hc)||begunHere(hid)))||!!(hc&&hc.querySelector&&hc.querySelector(".cedit[open]"))}
// A REPLY BEGUN is one record for each thread: its words, its mark with the question it belongs
// to, its pictures, why it was not sent, and whether it is on its way. The card at the words and
// the list's row only show it. So closing one, a refresh or a failure cannot lose a part of it,
// a mark never moves to another question, and while it is on its way neither place can send or
// change it.
var wip=Object.create(null),eds=Object.create(null);
function root(fm){if(!fm||!/(^|\\s)creply(\\s|$)/.test(fm.className||""))return "";
  var n=fm;while(n&&!(n.getAttribute&&n.getAttribute("data-mark-id")))n=n.parentNode;
  return n?n.getAttribute("data-mark-id"):""}
function reply(id){return wip[id]||(wip[id]={t:"",l:"",q:"",o:"",p:[],why:"",sent:false,about:null})}
function begunHere(id){var w=id&&wip[id];return !!w&&(w.sent||!!w.l||!!w.t.trim()||w.p.length>0)}
function words(fm){return fm.querySelector("[name=body]")}
function asking(fm){var h=fm.querySelector("input[name=answer_to]");return h?h.value:""}
function views(id){var li=thread(id);return [li&&li.querySelector("form.creply"),hc&&hid===id?hc.querySelector("form.creply"):null].filter(Boolean)}
// What was typed or marked in one place goes into the record, and from there to the other.
function take(fm){var id=root(fm),i=id&&words(fm);if(!i)return;
  var w=reply(id),r=radios(fm.parentNode).filter(function(x){return x.checked})[0];
  if(w.sent){fill(fm);return}
  // A box that was just replaced still reports its last change.
  if(views(id).indexOf(fm)<0||w.t===i.value&&w.l===(r?r.value:""))return;
  w.t=i.value;w.l=r?r.value:"";w.q=r?asking(fm):"";w.o=r?text(r.parentNode):"";w.why="";place0(id,w);
  views(id).forEach(function(x){if(x!==fm)fill(x)});tell(fm,"");asks(fm);var li=thread(id);if(li)begun(li)}
// Where its thread points, for the day the thread is gone.
function place0(id,w){var m=marks.filter(function(x){return x.id===id})[0],li=thread(id),q=li&&li.querySelector(".cquote");
  if(m)w.about={quote:String(m.quote||""),anchor:m.anchor,rect:hid===id?hr:null,name:q?String(q.textContent||"").trim():""}}
function fill(fm){var id=root(fm),w=wip[id]||{t:"",l:"",p:[],why:"",sent:false},i=words(fm),rs=radios(fm.parentNode);if(!id||!i)return;
  function same(r){return !!w.l&&r.value===w.l&&w.q===asking(fm)}
  if(w.l&&!w.sent&&!rs.some(same)){w.l=w.q=w.o="";
    w.why=(w.why||"The question has changed.")+(w.t.trim()||w.p.length?" Your mark is gone, your words are still here.":" Your mark is gone.")}
  if(i.value!==w.t){i.value=w.t;grow(i)}
  rs.forEach(function(r){r.checked=same(r)});
  if((fm.dataset.busy==="1")!==w.sent)lock(fm,w.sent);
  tell(fm,w.why);show1(fm);asks(fm)}
// After anything was drawn anew: both places show the record, or its thread is gone.
function settle(id){var w=wip[id];if(!w)return;
  if(!begunHere(id)&&!w.why){delete wip[id];return}
  if(thread(id))views(id).forEach(fill);else if(!w.sent)orphan(id)}
// A reply with no thread left waits as an unfinished comment on the same words; one about the
// whole page, in the box at the end of the list.
function orphan(id,no){var w=wip[id],m=w.about;if(!ds||!form||!m&&form.dataset.busy)return;delete wip[id];
  var t=(w.l?"("+w.l+") ":"")+w.t;if(!t.trim()&&!w.p.length)return;
  no=no||"The comment you were answering is gone. ";
  if(m){keep({quote:m.quote,anchor:m.anchor,rect:m.rect,name:m.name,text:t,p:w.p,hand:1});
    hint(no+"Your reply is under Unfinished in the comments.",9000);return}
  var i=words(form);i.value=(i.value.trim()?i.value+"\\n":"")+t;grow(i);w.p.forEach(function(p){pics(form).push(p)});paint(form);
  hint(no+"Your reply is in the box at the end of the comments.",9000)}
// AN AGENT'S QUESTION WITH OPTIONS stands on top of the thread's reply box. Marking one sends
// nothing; pressing the marked one again takes it back; Send sends it with the remark, and a
// remark alone is a plain reply.
function radios(n){return n&&n.querySelectorAll?Array.prototype.slice.call(n.querySelectorAll(".creply input[name=letter]")):[]}
function pick(n){var r=radios(n).filter(function(x){return x.checked})[0];return r?r.value:""}
function asks(fm){var s=fm&&fm.querySelector?fm.querySelector(".unsent"):null;if(!s)return;
  var l=pick(fm.parentNode),v=!!fm.querySelector("[name=body]").value.trim(),b=fm.querySelector("button[type=submit]"),p=pics(fm).length>0;
  s.textContent=l?v?"("+l+") and your remark are not sent yet.":"("+l+") is not sent yet.":v?"Not sent yet. You can mark an option too.":"";
  s.classList.toggle("on",!!s.textContent);if(b&&!(fm.dataset&&fm.dataset.busy))b.disabled=!l&&!v&&!p}
if(document.addEventListener){
  ["input","change"].forEach(function(n){document.addEventListener(n,function(e){
    var fm=e.target.closest?e.target.closest("form.creply"):null;if(fm&&e.target.type!=="file"){take(fm);asks(fm)}})});
  document.addEventListener("keydown",function(e){var r=e.target,fm=r&&r.type==="radio"&&r.closest?r.closest("form.creply"):null;
    if(!fm||e.isComposing||e.ctrlKey&&e.key!=="Enter"||e.altKey||e.metaKey&&e.key!=="Enter")return;
    var x=e.key==="Enter"&&!(e.ctrlKey||e.metaKey)?r:radios(fm.parentNode).filter(function(y){return y.value===e.key.toLowerCase()})[0];
    if(e.key==="Enter"&&(e.ctrlKey||e.metaKey)){e.preventDefault();fm.requestSubmit(fm.querySelector("button[type=submit]"));return}
    if(x){e.preventDefault();x.checked=true;x.focus();x.dispatchEvent(new Event("change",{bubbles:true}))}})}
function thread(id){if(!P||!P.querySelectorAll)return null;var ls=P.querySelectorAll("li.thread");
  for(var i=0;i<ls.length;i++)if(ls[i].getAttribute("data-mark-id")===id)return ls[i];return null}
function fin(v){return typeof v==="number"&&isFinite(v)}
// A SHEET at the bottom of a narrow window: a toast stands above it, and what the sheet is
// about is brought up out from under it. With no sheet, the toast has its own place back.
// Drawn anew and lower than before (`low`, where the toast stood), it leaves the toast in its
// place: Undo does not go from under a finger on its way.
function lift(e,q,low){var h=e?e.offsetHeight||0:0,H=window.innerHeight||0,T=document.querySelector(".ctoast");
  if(T&&T.style){T.style.bottom=e?Math.max(h+10,low||0)+"px":"";later()}
  if(!e||!q||own())return;
  var t=f.getBoundingClientRect().top+q.top,b=t+q.height,d=Math.min(b-(H-h-16),t-barH()-16);
  if(d>0&&window.scrollBy)window.scrollBy({top:d,behavior:"auto"})}
// The box grows with its words; Enter sends, Shift+Enter is a new line. On a phone's
// keyboard, which has no Shift+Enter, Enter is the new line and the button sends.
function grow(t){if(!t||!t.style)return;t.style.height="";
  var h=(t.scrollHeight||0)+(t.offsetHeight||0)-(t.clientHeight||0);
  if(t.value&&h>(t.offsetHeight||0))t.style.height=h+"px"}
function ours(t){return t&&t.name==="body"&&t.tagName==="TEXTAREA"&&t.form&&/(^|\\s)(cnew|creply|cedform)(\\s|$)/.test(t.form.className||"")}
if(document.addEventListener){
  document.addEventListener("input",function(e){if(ours(e.target))grow(e.target)});
  document.addEventListener("keydown",function(e){var t=e.target;
    if(e.key!=="Enter"||e.shiftKey||e.isComposing||touch||!ours(t))return;
    e.preventDefault();var b=t.form.querySelector("button[type=submit]");
    if(e.repeat||(b&&b.disabled)||(!t.value.trim()&&!pics(t.form).length&&!pick(t.form.parentNode)))return;
    if(t.form.requestSubmit)t.form.requestSubmit(b||undefined);else t.form.submit()})}
// A card that goes uncovers what was under it, so the questions take no press just after
// (`ream-moved`, in /gallery.js). The page chose the card's place, so a press on its own cross or
// Resolve counts too: a second one would land below. Not Escape or a press beside it (`own`).
function uncovers(){try{document.dispatchEvent(new CustomEvent("ream-moved"))}catch(x){}}
function hide(own){clearTimeout(hg);hg=0;stay=false;if(hc){
  if(own!==true)uncovers();
  var li=thread(hid),fm=hc.querySelector("form.creply");if(fm&&!fm.dataset.busy)take(fm);drop(hc);hc=null;hid=null;if(li)begun(li);tellCard();lift(null)}pr=false;rs=false}
// The frame is told what the cards are open on, so it can draw that part's line thicker.
var told="";
function tellCard(){var w=bar&&!bar.hidden&&last?{quote:last.quote,anchor:last.anchor}:null,
    m={type:"artifact-comment-card",write:w,read:hid},k=JSON.stringify(m);
  if(k===told||(!told&&!w&&!hid))return;told=k;try{f.contentWindow.postMessage(m,o)}catch(x){}}
function grace(){clearTimeout(hg);if(stay)return;hg=setTimeout(function(){hg=0;if(!busy()&&!(hc&&hc.matches&&hc.matches(":hover")))hide()},250)}
// BACK AND FORWARD. The frame lists the placed marks top to bottom (`order` on
// `artifact-marks-placed`); the sequence is those still open in the panel. Going
// to one closes this card, scrolls the page there (the same `artifact-mark-show` /
// `artifact-mark-at` as pressing a comment), and once the scroll has settled asks
// again for the rect and opens that mark's card.
var order=[],nav=null,navT=0;
// RESOLVING. `foc` is the thread whose button takes the keyboard once the refreshed panel is
// in ("" for none left), `back` the one whose card opens again after an Undo, once the frame
// has placed its mark. A reply half typed when its thread was resolved comes back with it.
var foc=null,back=null;
function next(id){var s=seq(),i=s.indexOf(id);if(i<0)return null;s=s.slice(i+1).concat(s.slice(0,i));return s.length?s[0]:null}
// Which thread follows this one in the panel's own open list, for a press made there.
function below(id){var ls=P&&P.querySelectorAll?P.querySelectorAll(".cpane-open li.thread"):[],ids=[];
  for(var i=0;i<ls.length;i++)ids.push(ls[i].getAttribute("data-mark-id"));
  var at=ids.indexOf(id);ids=ids.slice(at+1).concat(ids.slice(0,Math.max(0,at)));return at>=0&&ids.length?ids[0]:""}
function landed(){if(foc!==null){var id=foc;foc=null;var li=id?thread(id):null,b=li&&li.querySelector?li.querySelector("form.cresolve button,form.creopen button"):null;
    if(b&&box(li))box(li).open=true;
    if(!b)b=document.querySelector(".cbtn");if(b&&b.focus)b.focus({preventScroll:true})}}
function isOpenThread(li){return !!li&&!(li.classList&&li.classList.contains("settled"))&&
  !(li.closest&&li.closest(".cpane-resolved"))}
// THE PANEL IN PAGE ORDER. The server lists threads oldest first and cannot know where
// a passage sits; the frame can (`order`). Each Open list is reordered here: comments on
// the whole page (no quote, no mark) first, then the placed ones top to bottom, then
// those the page could not place, in the order they came. Run on every report of the
// frame and after a live swap of the panel. Never while a reply is being typed in it.
function sortPanel(){try{if(!P||!P.querySelectorAll)return;var ae=document.activeElement;
  if(ae&&P.contains&&P.contains(ae)&&ae.closest&&ae.closest("li.thread"))return;
  var rank=Object.create(null);order.forEach(function(id,i){if(!(id in rank))rank[id]=i});
  Array.prototype.forEach.call(P.querySelectorAll(".cpane-open ul.threads"),function(ul){
    var lis=Array.prototype.filter.call(ul.children,function(c){return c.getAttribute&&c.getAttribute("data-mark-id")!==null});
    var keyed=lis.map(function(li,i){var id=li.getAttribute("data-mark-id"),k;
      if(id in rank)k=rank[id];else if(!known[id]&&!li.querySelector(".cquote"))k=-1;else k=1e6;
      return{li:li,k:k,i:i}});
    keyed.sort(function(a,b){return a.k-b.k||a.i-b.i});
    if(keyed.every(function(x,j){return x.li===lis[j]}))return;
    var after=lis.length?lis[lis.length-1].nextSibling:null;
    keyed.forEach(function(x){ul.insertBefore(x.li,after)})})}catch(x){}}
// The sequence Back and Forward step through: the open comments in page order. With no
// report from the page (yet, or a sort that failed there) it is the panel's own order,
// which sortPanel keeps in page order once the report has come.
function seq(){var ids=order.length?order:Array.prototype.map.call(
    P&&P.querySelectorAll?P.querySelectorAll(".cpane-open li.thread"):[],function(li){return li.getAttribute("data-mark-id")});
  return ids.filter(function(id){return known[id]&&isOpenThread(thread(id))})}
function askMark(id){try{f.contentWindow.postMessage({type:"artifact-mark-show",id:id},o)}catch(x){}}
function navSettle(){clearTimeout(navT);navT=setTimeout(function(){navT=0;if(nav){nav.ph=2;askMark(nav.id)}},150)}
function go(id){hide();clearTimeout(ht);ht=0;pend=null;var mine=nav={id:id,ph:0};askMark(id);
  // A mark the page cannot show never answers: do not hold the hover cards off for it. The
  // page may only be slow, so an answer that comes later still opens the card, unless something
  // else was pressed or shown meanwhile.
  setTimeout(function(){if(nav===mine&&mine.ph===0)mine.late=true},1500)}
function going(){return !!nav&&!nav.late}
// NO POINTER'S PRESS ON A CARD THAT HAS JUST OPENED. The page says when a card opens, where and
// on which comment, so for half a second after it opened, went to another comment or was drawn
// anew with other words or in another place, a pointer's press in it does nothing and says so.
// Also after a press on the page's own line: only the page tells of that one. Of a card the
// reader stepped to (`go`), Back and Forward count at once: they settle nothing. As for the
// questions, a press counts by where and when it began, and a key's press always.
var CTL="button,a,summary,input,select,textarea",deaf={until:0,own:true},stepped=false,down=null;
function hit(t){var l=t&&t.closest?t.closest("label"):null;return l?l.control||l:t&&t.closest?t.closest(CTL):null}
function stood(c){try{return JSON.stringify([c.textContent].concat([c].concat(Array.prototype.slice.call(
  c.querySelectorAll("label,"+CTL))).map(function(n){var r=n.getBoundingClientRect();return[r.left,r.top,r.width,r.height]})))}catch(x){return ""}}
function opened(was){if(was&&was===stood(hc))return;wait(deaf,500);stepped=false}
if(document.addEventListener){
  document.addEventListener("pointerdown",function(e){down={early:early(deaf,e),on:hit(e.target)}},true);
  document.addEventListener("click",function(e){var t=e.target,b;
    if(!e.detail||!hc||!hc.contains||!hc.contains(t)||t.tagName==="TEXTAREA")return;
    b=hit(t);if(stepped&&b&&b.parentNode&&b.parentNode.className==="hcnav")return;
    if(down?!down.early&&(!b||down.on===b):!early(deaf,e))return;
    e.preventDefault();e.stopImmediatePropagation();
    if(b)hint("This comment had just come up. Please press again.")},true)}
function show(id,r,fo){var li=thread(id);if(!li)return;var was=hc&&hid===id?stood(hc):"",low=was&&tt?parseFloat(tt.style.bottom):0;hide();hr=r;
  var c=document.createElement("div");c.className="hovercard";c.setAttribute("role","dialog");
  c.setAttribute("aria-label","Comment");c.setAttribute("data-mark-id",id);
  var k=li.querySelector(".ckind"),lab=document.createElement("span");
  var sl=li.querySelector(".cstate"),yo=li.classList&&li.classList.contains("yours");
  lab.className=k?k.className:yo?"ckind cst cyours":"ckind cst";lab.textContent=k?k.textContent:sl?sl.textContent:"Comment";
  var hd=document.createElement("div");hd.className="hchead";hd.appendChild(lab);c.appendChild(hd);
  var sq=seq(),ix=sq.indexOf(id);
  if(ix>=0){var nv=document.createElement("span");nv.className="hcnav";
    var arrow=function(txt,label,to){var b=document.createElement("button");b.type="button";b.textContent=txt;
      b.setAttribute("aria-label",label);
      if(to<0||to>=sq.length)b.disabled=true;else b.addEventListener("click",function(){go(sq[to])});
      nv.appendChild(b)};
    arrow("\\u2039","Previous comment",ix-1);
    var cnt=document.createElement("span");cnt.className="hccount";cnt.textContent=(ix+1)+" of "+sq.length;nv.appendChild(cnt);
    arrow("\\u203a","Next comment",ix+1);hd.appendChild(nv)}
  var xb=document.createElement("button");xb.type="button";xb.className="hcx";xb.textContent="\\u00d7";
  xb.setAttribute("aria-label","Close");hd.appendChild(xb);
  xb.addEventListener("click",function(){hide();var cb=document.querySelector(".cbtn");if(cb&&cb.focus)cb.focus({preventScroll:true})});
  var bu=li.querySelector(".bubbles");if(bu)c.appendChild(bu.cloneNode(true));
  var cw=li.querySelector(".cbody > .cwas");if(cw)c.appendChild(cw.cloneNode(true));
  var rf=li.querySelector("form.creply");if(rf)c.appendChild(rf.cloneNode(true));
  var row=document.createElement("div");row.className="hcact";
  function btn(t,fn){var b=document.createElement("button");b.type="button";b.textContent=t;
    b.addEventListener("click",function(){fn(b)});row.appendChild(b)}
  if(li.querySelector("form.cresolve"))btn("Resolve",function(b){act(id,"cresolve",b)});
  if(li.querySelector("form.creopen"))btn("Reopen",function(b){act(id,"creopen",b)});
  if(row.children.length)c.appendChild(row);
  c.addEventListener("pointerenter",function(){clearTimeout(hg);hg=0});
  // A finger lifted is not a pointer gone elsewhere: the card stays, and Undo above it.
  c.addEventListener("pointerleave",function(e){if(e.pointerType!=="touch")grace()});
  host().appendChild(c);hc=c;hid=id;tellCard();if(rf)fill(c.querySelector("form.creply"));edRead(c);edForms(c).forEach(function(x){edShow(edId(x))});
  // Stepped to by Back or Forward: focus lands on the card, so Tab goes to its own
  // controls rather than out into the page.
  if(fo&&c.focus){c.setAttribute("tabindex","-1");c.focus()}
  var fr=f.getBoundingClientRect(),FW=fin(fr.width)?fr.width:0,FH=fin(fr.height)?fr.height:0,
    W=window.innerWidth||0,H=window.innerHeight||0,cw=c.offsetWidth||0,ch=c.offsetHeight||0,
    l=Math.max(0,Math.min(r.left,FW)),t=Math.max(0,Math.min(r.top,FH)),
    h=Math.max(0,Math.min(r.height,200,FH-t)),x=fr.left+l,y=fr.top+t+h+6;
  if(W<640){c.classList.add("hsheet");lift(c,r,low);opened(was);return}
  if(y+ch>H-8)y=fr.top+t-ch-6;
  // Opened from the line at a part's edge: beside it, where there is room.
  if(fin(r.edge)&&r.edge>0&&fr.left+r.edge+cw+16<=Math.min(W,fr.left+FW)){x=fr.left+r.edge+6;y=fr.top+t-8}
  // Never past the frame's right edge: the docked panel is on the other side.
  c.style.left=Math.max(8,Math.min(x,Math.min(W,fr.left+FW)-cw-8))+"px";c.style.top=Math.max(8,Math.min(y,H-ch-8))+"px";opened(was)}
// RESOLVING AND REOPENING, from the card and from the panel: the panel's own form for that
// thread, posted with fetch (its answer is a redirect, not read). The panel is then
// refreshed (`ream-refresh`, answered by /live.js). After Resolve a toast offers Undo and the
// next open comment comes up: its card when the press was on a card, its button when it was
// in the panel; after the last one the card closes. After Reopen the card is redrawn once
// the new panel is in (`resync`, run when the marks arrive). Any failure, or a page with no
// live loop, falls back to what the panel's own form does: a plain submit.
function plain(af){if(af&&af.submit)af.submit();else location.reload()}
function act(id,cls,b){var li=thread(id),af=li&&li.querySelector?li.querySelector("form."+cls):null;
  if(!af)return;
  if(typeof fetch!=="function"){plain(af);return}
  var card=!!hc&&hid===id,done=cls==="cresolve",to=done?(card?next(id):below(id)):id;
  if(b)b.disabled=true;
  fetch(af.action,{method:"POST",headers:asViewer({}),redirect:"manual",credentials:"same-origin"})
  .then(function(r){
    if(r&&r.status===409){if(b)b.disabled=false;want=null;return refusal(r,"Not saved.").then(function(m){hint(m,9000)})}
    if(!(r&&(r.ok||r.type==="opaqueredirect"||r.status===303)))throw new Error("status");
    if(!done){if(!card)foc=id;refreshPanel(card?id:null);return}
    // The card goes first: the toast comes up where nothing covers it, so Undo counts at once.
    var gone=card&&hid===id;if(gone){dropToast();hide()}
    undoToast("Resolved","/c/"+id+"/reopen",function(){if(card)back=id;else foc=id;refreshPanel(null)});
    if(gone){if(to)go(to);else{var cb=document.querySelector(".cbtn");if(cb&&cb.focus)cb.focus({preventScroll:true})}}
    else if(!card)foc=to;
    refreshPanel(null)})
  .catch(function(){if(b)b.disabled=false;want=null;plain(af)})}
// The panel was swapped (an action here, a reply by the agent): redraw the open card from
// it, keeping a reply being written. A card with a draft is left alone unless it asked for the
// refresh itself, or the question it shows is no longer the thread's.
function resync(){try{if(!hc||!hid||!hr)return;if(pr){rs=true;return}var id=hid,li=thread(id),a=hc.querySelector("form.creply"),
    b=li&&li.querySelector("form.creply"),i=a&&words(a),fo=!!i&&document.activeElement===i,at=fo?[i.selectionStart,i.selectionEnd]:null,st=stay;
  if(!li){hide();return}
  if(want!==id&&(i&&(fo||i.value||pick(hc)||begunHere(id))&&(!b||asking(a)===asking(b))||hc.querySelector(".cedit[open]")))return;want=null;
  show(id,hr);stay=st;var n=hc&&hc.querySelector("form.creply")&&words(hc.querySelector("form.creply"));
  if(n&&fo&&n.focus){n.focus();if(n.setSelectionRange)n.setSelectionRange(at[0],at[1])}}catch(x){}}
window.addEventListener("message",function(e){try{
  if(e.source!==f.contentWindow||e.origin!==o)return;var d=e.data;
  if(!d||typeof d!=="object")return;
  var op=d.type==="artifact-mark-open";
  if(!op&&d.type!=="artifact-mark-leave"&&d.type!=="artifact-mark-hover"||busy()||going())return;
  // Nothing is shown over a comment being written because the pointer passed a mark.
  if(!op&&d.type==="artifact-mark-hover"&&bar&&!bar.hidden)return;
  if(d.type==="artifact-mark-leave"){clearTimeout(ht);ht=0;pend=null;if(hc)grace();return}
  if(typeof d.id!=="string"||!known[d.id])return;
  var q=d.rect;if(!q||typeof q!=="object"||!fin(q.top)||!fin(q.left)||!fin(q.width)||!fin(q.height))return;
  clearTimeout(hg);hg=0;q={top:q.top,left:q.left,width:q.width,height:q.height,edge:d.edge};
  if(op){clearTimeout(ht);ht=0;pend=null;if(bar&&mineNow())return;if(shutCard)shutCard();
    if(!hc||hid!==d.id)show(d.id,q,document.activeElement===f);stay=true;return}
  if(hc&&hid===d.id)return;
  if(pend&&pend.id===d.id){pend.r=q;return}
  nav=null;hide();pend={id:d.id,r:q};clearTimeout(ht);
  ht=setTimeout(function(){ht=0;var p=pend;pend=null;if(p)show(p.id,p.r)},150)
}catch(x){}});
window.addEventListener("scroll",function(){if(going()){if(nav.ph===1)navSettle();return}if(busy()||(hc&&hc.classList&&hc.classList.contains("hsheet")))return;clearTimeout(ht);ht=0;pend=null;hide()});
if(document.addEventListener){
  document.addEventListener("pointerdown",function(e){if(nav){nav=null;clearTimeout(navT)}
    // Not for a press on the notice: it stands above a sheet and would move away under the finger.
    if(hc&&!(hc.contains&&hc.contains(e.target))&&!(tt&&tt.contains&&tt.contains(e.target)))hide(true);
    else if(hc&&e.button===0)pr=true});
  var unpress=function(){if(!pr)return;pr=false;
    if(rs){rs=false;setTimeout(function(){if(!pr&&want===null)resync()},0)}};
  document.addEventListener("pointerup",unpress,true);document.addEventListener("pointercancel",unpress,true);
  // The card and the selection bar move with full screen: outside the
  // full-screen element nothing is drawn. The bar's old place is wrong now.
  document.addEventListener("fullscreenchange",function(){
    if(hc){if(busy())host().appendChild(hc);else hide()}
    if(bar){shutCard();host().appendChild(bar)}})}
var form=document.querySelector("form.cnew");
// POSTING IN PLACE. A comment or reply is sent with fetch and the thread it
// comes back in is put where it belongs; the page, the open drawer and the
// scroll position are not touched. Delegated on the document because a reply
// form arrives with an in-place thread. A failure says why and keeps everything
// (`refused`), and the form is disabled while a
// post is in flight so a fast Enter plus a click cannot post twice.
// PICTURES ON A COMMENT. Up to four, pasted, dropped or chosen; a removable
// thumbnail for each; sent to POST /c/{id}/image one at a time when the comment
// is sent, and the comment then names them in repeated `image` fields. The
// thumbnails are canvases, not <img>: the gallery's img-src allows only itself
// and the content origin, so a local preview is drawn, never loaded. A picture
// over 4000 px a side, 16 megapixels or 5 MB is shrunk here when it can be; the
// server holds the same limits and says so if not. Everything the user or the
// server supplies goes in by textContent. With scripts off the form is the
// plain one: the control stays hidden (.cpics-on is set below).
var MAXN=4,MAXB=5*1024*1024,MAXF=25*1024*1024,MAXS=4000,MAXP=16000000,MAXD=300000000,held=typeof WeakMap==="function"?new WeakMap():null;
function pics(fm){var id=root(fm);if(id)return reply(id).p;var a=held&&held.get(fm);if(!a){a=[];if(held)held.set(fm,a)}return a}
function tell(fm,t){var p=fm.querySelector?fm.querySelector(".cpics-say"):null;if(p&&p.textContent!==(t||"")){p.textContent=t||"";later()}}
function say(fm,t){var id=root(fm);if(id){reply(id).why=t||"";views(id).forEach(function(x){tell(x,t)})}tell(fm,t)}
function paint(fm){var id=root(fm);(id&&views(id).length?views(id):[fm]).forEach(function(x){show1(x);if(id)asks(x)});
  var li=id&&thread(id);if(li)begun(li);later()}
function show1(fm){var s=fm.querySelector?fm.querySelector(".cpics"):null;if(!s)return;
  while(s.firstChild)s.removeChild(s.firstChild);
  pics(fm).forEach(function(p,i){
    var w=document.createElement("span");w.className="cpic";var t;
    if(p.bmp){t=document.createElement("canvas");t.width=56;t.height=56;
      var x=t.getContext?t.getContext("2d"):null;
      if(x){var k=Math.max(56/p.bmp.width,56/p.bmp.height);
        x.drawImage(p.bmp,(56-p.bmp.width*k)/2,(56-p.bmp.height*k)/2,p.bmp.width*k,p.bmp.height*k)}
      t.setAttribute("role","img");t.setAttribute("aria-label",p.file.name||"Picture")}
    else{t=document.createElement("span");t.className="cpicname";t.textContent=p.file.name||"Picture"}
    var b=document.createElement("button");b.type="button";b.className="cpicx";
    b.disabled=!!(fm.dataset&&fm.dataset.busy);
    b.setAttribute("aria-label","Remove picture");b.textContent="\u00d7";
    b.addEventListener("click",function(){var l=pics(fm),j=l.indexOf(p);if(j>=0)l.splice(j,1);say(fm,"");paint(fm)});
    w.appendChild(t);w.appendChild(b);s.appendChild(w)})}
function add(fm,files){
  if(fm.dataset&&fm.dataset.busy)return;
  var l=pics(fm),over=false,odd=false,big=false;
  Array.prototype.forEach.call(files||[],function(f){
    if(!f||String(f.type||"").indexOf("image/")!==0){odd=true;return}
    if(l.length>=MAXN){over=true;return}
    if(f.size>MAXF){big=true;return}
    var p={file:f,bmp:null,id:null,ready:null};l.push(p);
    p.ready=decode(fm,p)});
  var id=root(fm);if(id&&l.length)place0(id,reply(id));
  say(fm,big?"A picture over 25 MB is too large to attach (5 MB at most).":over?"Four pictures at most on one comment.":odd?"Only pictures can be attached.":"");paint(fm)}
// The size a picture declares, read from its first megabyte (PNG, JPEG, WebP); null when
// it cannot be told. A file is decoded only once this is known, and then at no more than
// the limits: a 30000 x 30000 PNG is never decoded at full size.
async function dims(f){
  var u=new Uint8Array(await f.slice(0,1048576).arrayBuffer()),v=new DataView(u.buffer),n=u.length;
  if(n>24&&u[0]===0x89&&u[1]===0x50)return[v.getUint32(16),v.getUint32(20)];
  if(n>3&&u[0]===0xFF&&u[1]===0xD8){var i=2;
    while(i+9<n){if(u[i]!==0xFF){i++;continue}
      var m=u[i+1];if(m===0xFF){i++;continue}
      if(m>=0xC0&&m<=0xCF&&m!==0xC4&&m!==0xC8&&m!==0xCC)return[v.getUint16(i+7),v.getUint16(i+5)];
      if(m===0xD8||m===0x01||(m>=0xD0&&m<=0xD7)){i+=2;continue}
      i+=2+v.getUint16(i+2)}
    return null}
  if(n>30&&u[0]===0x52&&u[8]===0x57){var k=String.fromCharCode(u[12],u[13],u[14],u[15]);
    if(k==="VP8X")return[1+(u[24]|u[25]<<8|u[26]<<16),1+(u[27]|u[28]<<8|u[29]<<16)];
    if(k==="VP8L")return[1+(((u[22]&63)<<8)|u[21]),1+(((u[24]&15)<<10)|(u[23]<<2)|((u[22]&192)>>6))];
    if(k==="VP8 ")return[v.getUint16(26,true)&16383,v.getUint16(28,true)&16383]}
  return null}
function decode(fm,p){
  if(typeof createImageBitmap!=="function")return Promise.resolve();
  return (async function(){
    var d=await dims(p.file);if(!d||!d[0]||!d[1])return;
    if(d[0]*d[1]>MAXD){var l=pics(fm),j=l.indexOf(p);if(j>=0)l.splice(j,1);
      say(fm,"That picture is too large to attach.");paint(fm);return}
    var s=Math.min(1,MAXS/Math.max(d[0],d[1]),Math.sqrt(MAXP/(d[0]*d[1])));
    p.scaled=s<1;
    p.bmp=await createImageBitmap(p.file,s<1?{resizeWidth:Math.max(1,Math.floor(d[0]*s)),resizeHeight:Math.max(1,Math.floor(d[1]*s)),resizeQuality:"high"}:undefined)
  })().catch(function(){}).then(function(){paint(fm)})}
function clearPics(fm){pics(fm).length=0;say(fm,"");paint(fm)}
function enc(c,type,q){return new Promise(function(ok){c.toBlob(ok,type,q)})}
async function shrink(p){
  var f=p.file;if(p.ready)await p.ready;
  var b=p.bmp;if(!b)return f;
  var s=Math.min(1,MAXS/Math.max(b.width,b.height),Math.sqrt(MAXP/(b.width*b.height)));
  if(s>=1&&f.size<=MAXB&&!p.scaled)return f;
  var png=f.type==="image/png";
  for(var k=0;k<5;k++){
    var c=document.createElement("canvas");c.width=Math.max(1,Math.floor(b.width*s));c.height=Math.max(1,Math.floor(b.height*s));
    var x=c.getContext("2d");if(!x)return f;
    if(!png||k>0){x.fillStyle="#fff";x.fillRect(0,0,c.width,c.height)}
    x.drawImage(b,0,0,c.width,c.height);
    var out=await enc(c,png&&k===0?"image/png":"image/jpeg",0.88);
    if(out&&out.size<=MAXB)return out;
    s*=0.75}
  return f}
async function refusal(r,plain){var m="";
  try{var e=await r.json(),d=e&&e.detail;m=typeof d==="string"?d:(d&&typeof d.detail==="string"?d.detail:"")}catch(x){}
  return m||plain||"The picture was not accepted."}
async function upload(fm,list){
  var ids=[];
  for(var i=0;i<list.length;i++){var p=list[i];
    if(!p.id){var d=new FormData();d.append("file",await shrink(p),"picture");
      var r=await fetch("/c/"+fm.action.split("/c/")[1].split("?")[0]+"/image",{method:"POST",body:d,headers:asViewer({"Accept":"application/json"}),credentials:"same-origin"});
      if(r.status!==201)throw new Error(await refusal(r));
      var j=await r.json();if(!j||typeof j.image_id!=="string")throw new Error("The picture was not accepted.");
      p.id=j.image_id}
    if(ids.indexOf(p.id)<0)ids.push(p.id)}
  return ids}
try{if(document.documentElement&&document.documentElement.classList&&typeof Promise==="function"&&typeof FormData==="function"&&typeof fetch==="function")
  document.documentElement.classList.add("cpics-on")}catch(x){}
function formOf(n){return n&&n.closest?n.closest("form.cnew,form.creply"):null}
if(document.addEventListener){
  document.addEventListener("click",function(e){
    var t=e.target;if(!t||!t.closest)return;
    var bt=t.closest(".cattachbtn");
    if(bt){var fm=formOf(bt),inp=fm&&fm.querySelector("input.cfile");if(inp&&inp.click)inp.click();return}
    var im=t.closest(".cimg");
    if(im&&im.classList){e.preventDefault();var on=!im.classList.contains("big");
      im.classList.toggle("big",on);var th=im.querySelector?im.querySelector(".cthumb"):null;if(th&&th.classList)th.classList.toggle("big",on)}});
  document.addEventListener("change",function(e){
    var t=e.target;if(!t||!t.closest||!t.closest("input.cfile"))return;
    var fm=formOf(t);if(fm)add(fm,t.files);t.value=""});
  document.addEventListener("paste",function(e){
    var fm=formOf(e.target),cd=e.clipboardData;if(!fm||!cd||!cd.files||!cd.files.length)return;
    e.preventDefault();add(fm,cd.files)});
  document.addEventListener("dragover",function(e){
    var fm=formOf(e.target);if(fm&&e.dataTransfer&&e.dataTransfer.types&&Array.prototype.indexOf.call(e.dataTransfer.types,"Files")>=0)e.preventDefault()});
  document.addEventListener("drop",function(e){
    var fm=formOf(e.target);if(!fm||!e.dataTransfer||!e.dataTransfer.files||!e.dataTransfer.files.length)return;
    e.preventDefault();add(fm,e.dataTransfer.files)})}
function controls(fm){return fm.querySelectorAll?fm.querySelectorAll("button,input[type=submit]"):[]}
// On its way the form takes nothing more: what is typed or attached then could not be told from
// what is being sent, and would go with it.
// Which sign-in it was begun under: a sign-out, in any tab, starts the next.
var era=0;
function lock(fm,on){fm.dataset.busy=on?"1":"";if(on)fm.dataset.era=era;
  var b=fm.querySelector?fm.querySelector("[name=body]"):null;if(b)b.readOnly=on;
  Array.prototype.forEach.call(controls(fm),function(c){c.disabled=on});if(!on)asks(fm)}
function setBusy(fm,on){var id=root(fm),li=id&&thread(id);if(!id){lock(fm,on);return}
  var w=reply(id);w.sent=on;if(on)w.era=era;views(id).concat(fm).forEach(function(x){lock(x,on)});if(li)begun(li)}
function drop(x){if(x&&x.parentNode&&x.parentNode.removeChild)x.parentNode.removeChild(x)}
function place(fm,html){
  var t=document.createElement("template");t.innerHTML=html;
  var li=t.content&&t.content.firstElementChild;if(!li)throw new Error("no thread");
  var id=root(fm),inCard=!!(hc&&fm.closest&&fm.closest(".hovercard")===hc),old=id?thread(id):null;
  if(id&&!old)throw new Error("gone");
  // A new thread goes to the end of its list, a known one stays with its page.
  if(!old){file(li);list();return}
  var od=box(old),nd=box(li),g=old.closest?old.closest(".cgroup"):null;
  old.parentNode.replaceChild(li,old);if(od&&nd)nd.open=od.open;file(li,g);list();sortPanel();shifted();
  // A card open on it is drawn again from the thread as it now is.
  if(hc&&hid===id){var r=hr,st=stay;hide();show(id,r);stay=st;
    var ni=inCard&&hc?hc.querySelector(".creply [name=body]"):null;if(ni&&!touch&&ni.focus)ni.focus()}}
function cleared(fm){
  var b=fm.querySelector("[name=body]");if(b){b.value="";grow(b)}clearPics(fm);
  if(fm===wf){last=null;bar.hidden=true;later();hint("Sent to the agent.")}}
// NOT SENT. Nothing is ever posted a second time by itself, and the page is not left: the words,
// the mark and the pictures stay where they are and the reason stands with them. If their card
// has been closed, a new comment is under "Unfinished" and a reply is in the list.
function refused(fm,why){var id=root(fm),no="Not sent. "+why.charAt(0).toUpperCase()+why.slice(1)+(/[.!?]$/.test(why)?"":".");
  // Signed out while it was on its way: it is not kept for whoever comes next.
  if((id?reply(id).era:Number(fm.dataset.era))!==era){
    if(!id){var b=words(fm);if(b)b.value="";clearPics(fm);if(fm===wf)last=null}
    setBusy(fm,false);if(id)delete wip[id];return}
  setBusy(fm,false);
  if(id){var li=thread(id);reply(id).why=no;
    if(!li){orphan(id,no+" ");return}
    fill(fm);list();if(!(hc&&hid===id)&&!(isOpen()&&box(li)&&box(li).open))hint(no+" Your reply is in the comments.",9000);
    fresh();return}
  if(fm===wf&&bar.hidden){putBy();hint(no+" It is under Unfinished in the comments.",9000);return}
  say(fm,no);if(fm!==wf)fresh()}
var LOST="The answer did not come back. If it is not in the comments, send it again.";
if(document.addEventListener)document.addEventListener("submit",function(e){
  var fm=e.target;
  if(!fm||!/(^|\\s)(cnew|creply)(\\s|$)/.test(fm.className||"")||typeof fetch!=="function"||typeof FormData!=="function")return;
  e.preventDefault();var id=root(fm);if(fm.dataset&&fm.dataset.busy||id&&wip[id]&&wip[id].sent)return;
  if(fm===wf&&!wi.value.trim())return;
  if(id)take(fm);
  // What is sent is what the form says now, whatever is drawn before the pictures are up.
  var mine=pics(fm).slice(),saved=false,body=new FormData(fm);setBusy(fm,true);
  function go(ids){
    ids.forEach(function(i){body.append("image",i)});
    fetch(fm.action,{method:"POST",body:body,headers:asViewer({"Accept":"application/json"}),credentials:"same-origin"})
    .then(function(r){
      if(r.status===201){saved=true;return r.json()}
      if(r.redirected||r.status===401)return "You are signed out. Sign in in another tab, then send it again.";
      return refusal(r,r.status<500?"The server did not take it.":"The server could not save it. Try again in a moment.")})
    .then(function(d){
      if(!saved){mine.forEach(function(p){p.id=null});refused(fm,d);return}
      if(d&&d.reload){location.reload();return}
      if(!d||typeof d.html!=="string"||!Array.isArray(d.marks))throw new Error("shape");
      if(id)delete wip[id];
      place(fm,d.html);
      // In the all-pages view a reply may belong to another page: the frame's
      // marks are this page's, so they are only replaced where this page is.
      if(form){marks=d.marks;known=Object.create(null);
        marks.forEach(function(m){if(m&&typeof m.id==="string")known[m.id]=1});
        sent=false}
      if(!id){cleared(fm);setBusy(fm,false)}sendMarks()})
    .catch(function(){
      // Once the server has said 201 the comment IS saved: never post it again.
      if(saved){if(id){delete wip[id];views(id).forEach(fill)}else{cleared(fm);setBusy(fm,false)}
        if(!fresh())location.reload();return}
      mine.forEach(function(p){p.id=null});refused(fm,LOST)})}
  if(!mine.length){go([]);return}
  upload(fm,mine).then(go,function(err){
    // A TypeError is the connection's; its words are the browser's own, not for a reader.
    refused(fm,err&&!(err instanceof TypeError)&&err.message||"The picture was not sent.")})});
// CHANGING YOUR OWN COMMENT. One record for each comment being changed, as for a reply begun:
// its box is in the list and in the card, both show the record, and a refresh, a closed card or
// a failure loses nothing. It goes when it is sent or given up, or at a sign-out.
function edForms(n){return n&&n.querySelectorAll?Array.prototype.slice.call(n.querySelectorAll("form.cedform")):[]}
// "edited" opened to before and now stays open when the list or the card is drawn anew.
var red={};
function edRead(n){if(n.querySelectorAll)Array.prototype.forEach.call(n.querySelectorAll(".cedited"),function(d){if(red[d.getAttribute("data-c")])d.open=true})}
function edNote(d,on){var c=d.getAttribute("data-c");if(on)red[c]=1;else delete red[c]}
function edId(fm){return (fm.getAttribute("action")||"").split("/")[2]||""}
function edViews(id){return edForms(document).filter(function(x){return edId(x)===id})}
function editing(li){var v="";edForms(li).forEach(function(x){var w=eds[edId(x)];if(w&&!v&&w.t!==w.was)v=w.t.trim()||"no words"});return v}
function edShow(id){var w=eds[id];edViews(id).forEach(function(x){var i=words(x),d=x.parentNode;if(!w)return;
  if(i.value!==w.t)i.value=w.t;if(!d.open)d.open=true;grow(i);lock(x,w.sent);x.querySelector(".cedsay").textContent=w.why})}
function edOpen(d){var x=d.querySelector("form.cedform"),id=edId(x),i=words(x);if(eds[id]){edShow(id);return}
  eds[id]={t:i.value,was:i.value,seen:x.querySelector("[name=seen]").value,why:"",sent:false,era:era};edShow(id);
  i.focus();if(i.setSelectionRange)i.setSelectionRange(i.value.length,i.value.length)}
function edShut(id,x){var w=eds[id];delete eds[id];
  edViews(id).forEach(function(y){var i=words(y),d=y.parentNode;lock(y,false);if(w)i.value=w.was;y.querySelector(".cedsay").textContent="";d.open=false;
    var li=d.closest("li.thread");if(li&&P&&P.contains(li))begun(li);
    if(y===x)d.querySelector("summary").focus({preventScroll:true})})}
// Escape gives up a change nothing was typed for, and nothing else with it (the list and the
// card ask here first); one with words in it stays, as a reply does.
function edEscape(e){var x=e.key==="Escape"&&e.target&&e.target.form,w=x&&/(^|\\s)cedform(\\s|$)/.test(x.className||"")&&eds[edId(x)];
  if(!w||w.sent||w.t!==w.was)return false;e.preventDefault();e.stopImmediatePropagation();edShut(edId(x),x);return true}
if(document.addEventListener){
  // At the click: the browser tells of a toggle a moment later, and the list may be drawn anew
  // in between, which would lose the press.
  document.addEventListener("click",function(e){var s=e.target&&e.target.closest?e.target.closest("summary"):null,d=s&&s.parentNode;
    if(!d||!d.classList||e.defaultPrevented)return;
    if(d.classList.contains("cedited"))edNote(d,!d.open);
    else if(d.classList.contains("cedit")&&!d.open){e.preventDefault();edOpen(d)}});
  document.addEventListener("toggle",function(e){var d=e.target;
    if(d&&d.classList&&d.classList.contains("cedited")){if(d.isConnected)edNote(d,d.open)}
    if(d&&d.classList&&d.classList.contains("cedit")&&d.open&&d.isConnected)edOpen(d)},true);
  document.addEventListener("input",function(e){var x=e.target.form,id=x&&/(^|\\s)cedform(\\s|$)/.test(x.className||"")?edId(x):"",w=id&&eds[id];
    if(!w||w.sent)return;w.t=e.target.value;w.why="";edShow(id);edViews(id).forEach(function(y){var li=y.closest("li.thread");if(li)begun(li)})});
  document.addEventListener("click",function(e){var b=e.target&&e.target.closest?e.target.closest(".cedno"):null;if(b)edShut(edId(b.form),b.form)});
  window.addEventListener("keydown",edEscape,true);
  document.addEventListener("submit",function(e){var x=e.target;
    if(!x||!/(^|\\s)cedform(\\s|$)/.test(x.className||"")||typeof fetch!=="function"||typeof FormData!=="function")return;
    e.preventDefault();var id=edId(x),w=eds[id];if(!w||w.sent)return;
    if(w.t===w.was){edShut(id,x);return}
    var li=x.closest("li.thread,.hovercard"),tid=li?li.getAttribute("data-mark-id"):null,body=new FormData(),done=false;
    body.append("body",w.t);if(w.seen!==null)body.append("seen",w.seen);
    w.sent=true;w.why="";w.era=era;edShow(id);
    fetch(x.action,{method:"POST",body:body,headers:asViewer({Accept:"application/json"}),credentials:"same-origin"})
    .then(function(r){
      if(r.ok&&!r.redirected){done=true;return ""}
      if(r.redirected||r.status===401)return "You are signed out. Sign in in another tab, then send it again.";
      if(r.status===404)return "This comment is gone.";
      // Changed in another window: what it says there is what a second press replaces.
      var c=r.clone();return c.json().catch(function(){return null}).then(function(j){
        if(j&&j.code==="changed"){w.seen=null;return "You changed this comment in another window. Send again to replace that."}
        return refusal(r,"The server could not save it. Try again in a moment.")})})
    .catch(function(){return "The answer did not come back. Send it again."})
    .then(function(why){
      if(eds[id]!==w)return;
      if(done){delete eds[id];edViews(id).forEach(function(y){lock(y,false);y.parentNode.open=false});
        // Under a question the thread is part of the page, not of the list.
        if(!tid){location.reload();return}
        refreshPanel(tid);return}
      w.sent=false;w.why="Not sent. "+why.charAt(0).toUpperCase()+why.slice(1)+(/[.!?]$/.test(why)?"":".");edShow(id);
      if(!edViews(id).some(function(y){return y.getClientRects().length}))hint(w.why+" Your words are in the comments.",9000)})})}
// DELETING YOUR OWN COMMENT: the Delete form in a bubble (the panel's, or the card's copy of
// it) is posted with fetch, then the panel is refreshed like a settle; a toast offers Undo
// for a few seconds (the server allows ten minutes). Any failure falls back to a plain submit.
var tt=null,tm=0;
function dropToast(){clearTimeout(tm);tm=0;if(tt&&tt.parentNode){uncovers();ownAct(function(){tt.parentNode.removeChild(tt)})}tt=null}
function fresh(){var ev={detail:{handled:false}};
  try{ev=new CustomEvent("ream-refresh",{detail:{handled:false}});document.dispatchEvent(ev)}catch(x){}
  return !!(ev.detail&&ev.detail.handled)}
function refreshPanel(tid){want=tid;if(!fresh())location.reload()}
function undoToast(did,url,then){dropToast();
  var t=document.createElement("div");t.className="newer ctoast";t.setAttribute("role","status");
  var s=document.createElement("span");s.textContent=did+" \\u00b7";t.appendChild(s);
  var u=document.createElement("button");u.type="button";u.textContent="Undo";
  u.addEventListener("click",function(){u.disabled=true;
    fetch(url,{method:"POST",headers:asViewer({Accept:"application/json"}),redirect:"manual",credentials:"same-origin"})
    .then(function(r){if(r&&(r.ok||r.type==="opaqueredirect"||r.status===303)){dropToast();then();return}
      if(!r||r.status!==409||!r.json)throw new Error("status");
      return r.json().then(function(j){if(!j||j.code!=="never_sent"||/send=1$/.test(url))throw new Error("status");
        url+="?send=1";ownAct(function(){s.textContent="These words were never sent.";u.textContent="Undo and send"});u.disabled=false;
        // Now it sends, in the same place: no press meant for Undo may count (`ream-wait`, /gallery.js).
        document.dispatchEvent(new CustomEvent("ream-wait"));
        if(tt===t){clearTimeout(tm);tm=setTimeout(dropToast,15000)}})})
    .catch(function(){u.disabled=false;ownAct(function(){s.textContent="Could not undo \\u00b7"})})});
  // Above a sheet at once, not only when that is drawn anew.
  if(hc&&hc.classList.contains("hsheet"))t.style.bottom=hc.offsetHeight+10+"px";
  t.appendChild(u);ownAct(function(){host().appendChild(t)});tt=t;tm=setTimeout(dropToast,15000)}
if(document.addEventListener)document.addEventListener("submit",function(e){
  var fm=e.target;if(!fm||!/(^|\\s)cdel(\\s|$)/.test(fm.className||"")||typeof fetch!=="function")return;
  var cid=(fm.getAttribute("action")||"").split("/")[2];if(!cid)return;
  e.preventDefault();
  var th=fm,tid=null;while(th&&!(th.getAttribute&&th.getAttribute("data-mark-id")))th=th.parentNode;
  if(th)tid=th.getAttribute("data-mark-id");
  fetch("/c/"+cid+"/delete",{method:"POST",headers:asViewer({Accept:"application/json"}),credentials:"same-origin"})
  .then(function(r){if(!r.ok)throw new Error("status");undoToast("Deleted","/c/"+cid+"/restore",function(){refreshPanel(tid)});refreshPanel(tid)})
  .catch(function(){location.reload()})});
// Resolve and Reopen pressed in the panel stay in place too.
if(document.addEventListener)document.addEventListener("submit",function(e){
  var fm=e.target,m=/(^|\\s)(cresolve|creopen)(\\s|$)/.exec(fm&&fm.className||"");if(!m||typeof fetch!=="function")return;
  var li=fm.closest?fm.closest("li.thread"):null,id=li?li.getAttribute("data-mark-id"):null;if(!id||!thread(id))return;
  e.preventDefault();var b=fm.querySelector("button");if(b&&b.disabled)return;act(id,m[2],b)});
if(P&&P.querySelectorAll){
  if(find){find.addEventListener("input",sift)}
  P.addEventListener("input",function(e){var li=e.target.closest?e.target.closest("li.thread"):null;if(li)begun(li)});
  // Marking an option or writing a remark under a question shows on the question's row.
  ["input","change"].forEach(function(n){document.addEventListener(n,function(e){
    if(e.target.closest&&e.target.closest("form.choose"))setTimeout(list,0)})});
  document.addEventListener("ream-asked",list);
  list()}
if(!form)return;
// THE WRITING CARD (25 Dec 2026, in place of the pill and the box in the panel). Selected
// words, or a picked chart, open it beside them: a box to write in, a picture button and Send. Its form is
// a copy of the panel's own, so pictures, posting in place and failures are the same code. On
// a narrow window it is a sheet at the bottom.
var wf=form.cloneNode(true),last=null,held2=null;
bar=document.createElement("div");bar.className="wcard";bar.hidden=true;
bar.setAttribute("role","group");bar.setAttribute("aria-label","New comment");
var about=document.createElement("p");about.className="wabout";
if(wf.removeAttribute)wf.removeAttribute("id");
var wi=wf.querySelector("[name=body]"),wb=wf.querySelector("button");
// The picture button stands in the box's own line, as a sign with its name to be read out.
var wp=wf.querySelector(".cattachbtn");
if(wp){wp.innerHTML='<svg class="mi" viewBox="0 0 16 16" aria-hidden="true"><path fill-rule="evenodd" d="M1.5 3h13v10h-13V3Zm1.4 1.4v6l3-3.2 2.5 2.6 1.6-1.6 3.1 3V4.4H2.9ZM10.6 5.4a1.1 1.1 0 1 1 0 2.2 1.1 1.1 0 0 1 0-2.2Z"/></svg>';
  wp.setAttribute("aria-label","Add a picture");wp.title="Add a picture";if(wb&&wb.parentNode===wf)wf.insertBefore(wp,wb)}
bar.appendChild(about);bar.appendChild(wf);host().appendChild(bar);
function num(v){return typeof v==="number"&&isFinite(v)}
// The page can send any message at any time. While the keyboard is in the card nothing it
// says touches the card, and it is given the keyboard only from the page itself, never from
// a reply being typed elsewhere.
function mineNow(){return !bar.hidden&&document.activeElement===wi}
function fromPage(){return document.activeElement===f}
function field(n,v){var x=wf.querySelector("input[name="+n+"]");
  if(!x){x=document.createElement("input");x.type="hidden";x.name=n;wf.appendChild(x)}x.value=v}
function wsync(){if(wb&&!(wf.dataset&&wf.dataset.busy))wb.disabled=!wi.value.trim()}
wi.addEventListener("input",function(){if(last)last.hand=1;wsync()});
function hint(t,ms){var h=document.querySelector(".cchordhint");
  if(!h){h=document.createElement("div");h.className="cchordhint";h.setAttribute("role","status")}
  // Above a sheet at the bottom of the window, not over its buttons.
  h.style.bottom=hc&&hc.classList.contains("hsheet")?hc.offsetHeight+10+"px":"";
  host().appendChild(h);h.textContent=t;h.hidden=false;clearTimeout(hint.t);hint.t=setTimeout(function(){h.hidden=true},ms||3000)}
function onWay(){if(!wf.dataset||!wf.dataset.busy)return false;
  if(bar.hidden)hint("Your last comment is still being sent.");return true}
// UNFINISHED: words typed in a card that was closed are kept in this tab, listed at the top
// of the panel, and pressing one opens its card again. Pictures only until a reload.
var UK="ream.comments.unsent:"+K.slice(K.indexOf(":")+1),ds=[],dbox=null;
try{ds=JSON.parse(window.sessionStorage.getItem(UK)||"[]");if(!Array.isArray(ds))ds=[]}catch(x){ds=[]}
// The frame draws a dashed line where they are: it is told the place, never the words.
var dtold=0;
function tellDrafts(){if(!ds.length&&!dtold)return;dtold=1;try{f.contentWindow.postMessage({type:"artifact-comment-drafts",
  drafts:ds.slice(0,20).map(function(d){return{quote:d.quote,anchor:d.anchor}})},o)}catch(x){}}
function resume(d){var i=ds.indexOf(d);if(i<0||onWay())return;ds.splice(i,1);drafted();
  if((window.innerWidth||0)<896)panel(false);
  d.kept=1;if(rectOk(d.rect)&&!own()){var y=f.getBoundingClientRect().top+d.rect.top;
    if(y<56||y>(window.innerHeight||0)*.8)window.scrollTo({top:Math.max(0,y+window.scrollY-(window.innerHeight||0)*.28)})}
  card(d,true)}
function drafted(){tellDrafts();
  try{window.sessionStorage.setItem(UK,JSON.stringify(ds.filter(function(d){return String(d.text||"").trim()}).map(function(d){
    return{quote:d.quote,anchor:d.anchor,rect:d.rect,edge:d.edge,el:d.el,name:d.name,text:d.text,hand:d.hand}})))}catch(x){}
  if(!P)return;
  if(!dbox){if(!ds.length)return;dbox=document.createElement("div");dbox.className="cdrafts";
    P.insertBefore(dbox,P.querySelector(".cpane-open")||P.querySelector(".cfoot"))}
  dbox.textContent="";dbox.hidden=!ds.length;
  var h=document.createElement("p");h.textContent="Unfinished";dbox.appendChild(h);
  ds.forEach(function(d){var b=document.createElement("button"),q=document.createElement("span");
    b.type="button";q.textContent=String(d.name||d.quote||"");b.appendChild(q);
    var t=document.createElement("b");t.textContent=String(d.text||"");b.appendChild(t);
    b.addEventListener("click",function(){resume(d)});
    dbox.appendChild(b)});
  sift()}
// The page can open a card and put a key in it, over and over: twenty are kept, and one
// nobody typed in goes before one somebody did.
function keep(d){ds.push(d);
  while(ds.length>20){var i=ds.findIndex(function(x){return !x.hand});ds.splice(Math.max(i,0),1);
    if(i<0)hint("Only the newest 20 unfinished comments are kept.")}
  drafted()}
function putBy(){
  var p=pics(wf).slice();
  if(last&&(wi.value.trim()||p.length)){last.text=wi.value;last.p=p;if(p.length)last.hand=1;keep(last)}
  wi.value="";clearPics(wf);last=null}
// Signed out, in this tab or another (/menus.js): nothing typed or attached here is kept, nor
// what is on its way if it comes back.
document.addEventListener("ream-forget",function(){ds=[];era++;Object.keys(eds).forEach(function(id){edShut(id)});
  Object.keys(wip).forEach(function(id){var w=wip[id],li=thread(id);w.t=w.l=w.q=w.o=w.why="";w.p=[];w.about=null;
    views(id).forEach(fill);if(!w.sent)delete wip[id];if(li)begun(li)});
  if(!(wf.dataset&&wf.dataset.busy)){wi.value="";clearPics(wf)}
  last=null;shutCard();drafted()});
// Closes the card. What was typed is kept, never sent and never lost; a card whose comment
// is on its way only goes out of sight.
shutCard=function(){if(bar.hidden)return false;bar.hidden=true;later();tellCard();if(!hc)lift(null);
  if(wf.dataset&&wf.dataset.busy)return true;
  putBy();return true};
function card(w,fo){
  if(onWay())return;
  shutCard();if(!busy())hide();last=w;held2=null;
  field("quote",w.quote);field("anchor",JSON.stringify(w.anchor));field("kind","comment");
  about.textContent=w.name||w.quote;bar.classList.toggle("wnamed",!!(w.el||w.kept));
  wi.value=w.text||"";
  wi.placeholder=w.el||w.kept||touch?"Comment":"Just type to comment";
  (w.p||[]).forEach(function(x){pics(wf).push(x)});w.p=null;paint(wf);
  bar.hidden=false;grow(wi);wsync();put(true);tellCard();if(fo&&wi.focus)wi.focus({preventScroll:true})}
// Beside the text where there is room, else under the words, or over them near the bottom of
// the window. Where the frame scrolls itself the words are where the frame shows them (vt/vl).
function put(up){var w=last;if(!w||bar.hidden||!rectOk(w.rect))return;
  var W=window.innerWidth||0,H=window.innerHeight||0,q=w.rect,st=bar.style,r=f.getBoundingClientRect(),
    fx=!!document.fullscreenElement,fs=own()&&num(q.vt)&&num(q.vl),sx=fx?0:window.scrollX,sy=fx?0:window.scrollY,
    cw=bar.offsetWidth||320,ch=bar.offsetHeight||90,R=Math.min(W,r.left+r.width),
    x=r.left+(fs?q.vl:q.left),y=r.top+(fs?q.vt:q.top),
    eg=num(w.edge)?r.left+w.edge+(fs?q.vl-q.left:0):x+q.width,left,top;
  bar.classList.toggle("wsheet",W<640);
  if(W<640){st.position=st.top=st.left="";lift(bar,up?q:null);return}
  lift(null);
  if(R-eg>=cw+42){left=eg+26;top=y-8}
  else{left=x;top=y+q.height+10;if(top+ch>H-12&&y-ch-10>barH()+4)top=y-ch-10}
  top=Math.max(barH()+8,Math.min(top,H-ch-12));left=Math.max(8,Math.min(left,R-cw-8));
  st.position=fx?"fixed":"";st.top=(top+sy)+"px";st.left=(left+sx)+"px"}
window.addEventListener("resize",function(){put();later()});
// Touch or pointer: how the page is being touched, not how wide the screen is. A
// finger as the main pointer gets the touch layout at any size; a mouse or
// trackpad gets the pointer layout, a touchscreen laptop included. Kept current.
var touch=false,mq=null;
try{mq=window.matchMedia?window.matchMedia("(pointer: coarse), (hover: none)"):null}catch(x){}
function touchNow(){touch=!!(mq&&mq.matches);if(B&&B.classList)B.classList.toggle("ctouch",touch);tellFrame()}
if(mq){if(mq.addEventListener)mq.addEventListener("change",touchNow);else if(mq.addListener)mq.addListener(touchNow)}
// OFFER COMMENTS WHEN I SELECT TEXT: on unless he turned it off, remembered here. A page its
// agent published with comments "off" starts with it off (data-comments-default on the
// panel); his choice FOR THAT PAGE (pressing Comment, or the switch) is remembered under the
// page's id and wins over the page's setting. His global choice still applies to every page
// that is on.
var offer=true,OK="ream.comments.offer",sw=document.getElementById("coffer"),
  cp=document.getElementById("comments"),
  offPage=!!(cp&&cp.getAttribute&&cp.getAttribute("data-comments-default")==="off"),
  PK=OK+":"+K.slice(K.indexOf(":")+1),mine=null;
try{offer=window.localStorage.getItem(OK)!=="0"}catch(x){}
try{mine=window.localStorage.getItem(PK)}catch(x){}
if(mine==="1"||mine==="0")offer=mine==="1";else if(offPage)offer=false;
function chooseHere(on){offer=!!on;if(offPage||mine!==null){mine=offer?"1":"0";
  try{window.localStorage.setItem(PK,mine)}catch(x){}}
  else{try{window.localStorage.setItem(OK,offer?"1":"0")}catch(x){}}
  if(sw)sw.checked=offer}
if(sw){sw.checked=offer;sw.addEventListener("change",function(){
  chooseHere(!!sw.checked);
  if(!offer)shutCard();tellFrame()})}
window.addEventListener("message",function(e){
  if(e.source!==f.contentWindow||e.origin!==o)return;var d=e.data;
  if(!d||typeof d!=="object"||d.type!=="artifact-selection")return;
  var ok=typeof d.quote==="string"&&d.quote&&d.anchor&&typeof d.anchor==="object"&&rectOk(d.rect);
  if(mineNow())return;
  if(!ok){held2=null;if(last&&last.sel)shutCard();return}
  var w={quote:d.quote.slice(0,500),anchor:d.anchor,rect:d.rect,edge:d.edge,sel:JSON.stringify(d.anchor)};
  if(w.sel.length>4000)return;
  if(!offer){held2=w;return}
  if(last&&last.sel===w.sel){last.rect=w.rect;last.edge=w.edge;put();return}
  card(w)});
// JUST TYPE: the first keys pressed with words selected arrive from the frame, which has the
// keyboard. The page can say this too, so at most four characters are taken, only into an
// open card nobody has typed in, and nothing is sent; from then on the box has the keyboard.
function typedKey(d){var k=d.key,w=last;
  if(!w||!w.sel||bar.hidden||wi.readOnly||typeof k!=="string"||k.length!==1||k<"!"||(w.k=(w.k||0)+1)>4)return;
  if(w.at?Date.now()-w.at>400:wi.value||!fromPage())return;
  // It turns Send on, and the page chose when.
  if(!w.at){w.at=Date.now();uncovers()}
  wi.value+=k;wi.placeholder="Comment";wsync();wi.focus({preventScroll:true})}
// CTRL+SHIFT+M (Cmd+Shift+M on a Mac) is the one keyboard shortcut: with words
// selected it puts the keyboard in the card (and opens it where selecting words offers none).
// It arrives either as a
// key here or as `artifact-comment-key` from the frame, where focus usually is.
// Nothing selected: a short hint, nothing else. No single letter does this.
function chord(){
  if(last&&!bar.hidden){wi.focus({preventScroll:true});return}
  if(held2){card(held2,true);return}
  hint("Select some words on the page first, then press Ctrl+Shift+M to comment on them.")}
document.addEventListener("keydown",function(e){try{
  if(!e||!(e.ctrlKey||e.metaKey)||!e.shiftKey||e.altKey||(e.key!=="M"&&e.key!=="m"&&e.code!=="KeyM"))return;
  if(e.preventDefault)e.preventDefault();chord()}catch(x){}});
window.addEventListener("message",function(e){try{
  if(e.source!==f.contentWindow||e.origin!==o)return;var d=e.data;
  if(d&&typeof d==="object"&&d.type==="artifact-comment-key")chord()}catch(x){}});
// ELEMENT PINS (pinned comments). A part of the page has a line at its edge, drawn by
// the page's own shim; pressing it reports the element (`artifact-pin`), which opens
// the writing card on it, as selected words do. Parts already commented on keep their
// line, and a thread hovered outlines its spot (an outline drawn HERE over the frame,
// from the rectangles the frame reports). Nothing the page sends is markup: it arrives as text and numbers,
// is checked, and is drawn with textContent and style. The page can send any
// message, so a pick it reports opens the card and nothing more.
var po=null,prects=Object.create(null);
function outline(r){
  if(!r){if(po)po.hidden=true;return}
  if(!po){po=document.createElement("div");po.className="pinout";po.hidden=true;host().appendChild(po)}
  var fr=f.getBoundingClientRect();
  if(document.fullscreenElement&&num(r.vt)&&num(r.vl)){po.style.position="fixed";
    po.style.top=(fr.top+r.vt)+"px";po.style.left=(fr.left+r.vl)+"px"}
  else{po.style.position="";po.style.top=(fr.top+window.scrollY+r.top)+"px";po.style.left=(fr.left+window.scrollX+r.left)+"px"}
  po.style.width=Math.max(0,r.width)+"px";po.style.height=Math.max(0,r.height)+"px";po.hidden=false}
function rectOk(r){return !!r&&typeof r==="object"&&num(r.top)&&num(r.left)&&num(r.width)&&num(r.height)}
function takePin(d){
  var a=d.anchor;
  if(!a||typeof a!=="object"||a.kind!=="element"||typeof d.quote!=="string"||!rectOk(d.rect))return;
  var js;try{js=JSON.stringify(a)}catch(e){return}
  if(js.length>4000)return;
  var q=d.quote.slice(0,200);
  if(!mineNow())card({quote:q,anchor:a,rect:d.rect,el:1,
    name:q||(typeof a.tag==="string"&&a.tag?a.tag:"element")},fromPage()&&!touch)}
function spots(rs){
  if(!bar)return;prects=Object.create(null);
  if(!Array.isArray(rs)||own())return;
  rs.slice(0,200).forEach(function(r){if(rectOk(r)&&typeof r.id==="string"&&known[r.id])prects[r.id]=r})}
// A thread hovered or focused outlines its spot on the page.
function spot(e,on){try{var li=e.target&&e.target.closest?e.target.closest(".thread"):null,
  id=li?li.getAttribute("data-mark-id"):null;outline(on&&id&&prects[id]?prects[id]:null)}catch(x){}}
if(P&&P.addEventListener){
  P.addEventListener("mouseover",function(e){spot(e,true)});P.addEventListener("focusin",function(e){spot(e,true)});
  P.addEventListener("mouseout",function(e){spot(e,false)});P.addEventListener("focusout",function(e){spot(e,false)})}
// A comment pressed in the panel takes the page to where it is anchored: the frame is
// told which mark (`artifact-mark-show`), flashes it, and answers where it is
// (`artifact-mark-at`); this page scrolls to that. Links, fields and buttons in the
// thread keep their own meaning. A comment whose words are no longer on the page has no
// mark to go to: it says so, once, right under its quote (a status line, textContent only).
function gone(li){if(li.querySelector(".cgone"))return;
  var p=document.createElement("p");p.className="cgone";p.setAttribute("role","status");
  p.textContent="The words this comment pointed at are no longer on the page.";
  var q=li.querySelector(".cquote");
  if(q&&q.parentNode)q.parentNode.insertBefore(p,q.nextSibling);else li.appendChild(p)}
if(P&&document.addEventListener)document.addEventListener("click",function(e){try{
  var t=e.target,li=t&&t.closest?t.closest("#comments li.thread"):null,id,row=t&&t.closest?t.closest(".crow"):null;
  if(!li||!row&&t.closest("a,button,input,textarea,select,form,summary,label"))return;
  id=li.getAttribute("data-mark-id");if(!id||row&&box(li).open)return;
  // On a phone the list covers the page: it closes, and the comment opens at its place.
  if(row&&(window.innerWidth||0)<640&&known[id]&&order.indexOf(id)>=0){e.preventDefault();panel(false);go(id);return}
  if(!known[id]){if(li.getAttribute("data-outdated")==="1")gone(li);return}
  f.contentWindow.postMessage({type:"artifact-mark-show",id:id},o)}catch(x){}});
window.addEventListener("message",function(e){try{
  if(e.source!==f.contentWindow||e.origin!==o)return;var d=e.data;
  if(!d||d.type!=="artifact-mark-at"||typeof d.id!=="string"||!known[d.id])return;
  var q=d.rect;if(!q||typeof q!=="object"||!fin(q.top)||document.fullscreenElement)return;
  // A window-high frame scrolls itself, out of this page's sight, so a step by Back or
  // Forward opens no card there, as in full screen: the frame shows the words, this
  // page only brings the frame up under the bar.
  if(vpf()){if(nav&&nav.id===d.id)nav=null}
  else{if(nav&&nav.id===d.id&&nav.ph===2){var n2=nav;nav=null;
    if(fin(q.left)&&fin(q.width)&&fin(q.height))show(n2.id,{top:q.top,left:q.left,width:q.width,height:q.height},true);stepped=true;return}
  if(nav&&nav.id===d.id&&nav.ph===0){nav.ph=1;nav.late=false;navSettle()}}
  var fr=f.getBoundingClientRect(),y=window.scrollY+fr.top+(vpf()?-barH():q.top-(window.innerHeight||0)/3);
  if(window.scrollTo)window.scrollTo({top:Math.max(0,y),behavior:"smooth"})}catch(x){}});
// THE CHANGED-SINCE STRIP (runcove-5t3oj.56). A part's name in the strip, or in a review
// round's list, asks the frame to go to that part: the frame is told which one (an id, the
// words of its heading, or the top of the page) and a sequence number, scrolls itself when it
// scrolls at all, outlines the part for two seconds with its own script, and answers where it
// is (`artifact-part-at`); this page then scrolls to that. Only the answer to the LAST ask
// counts, and only from this frame and its origin.
var pseq=0,ppend=false,ptm=0;
if(document.addEventListener)document.addEventListener("click",function(e){try{
  var a=e.target&&e.target.closest?e.target.closest("a.chgpart"):null;if(!a)return;
  e.preventDefault();ppend=true;clearTimeout(ptm);ptm=setTimeout(function(){ppend=false},3000);
  var m={type:"artifact-part-show",seq:++pseq},
    id=a.getAttribute("data-part-id"),lb=a.getAttribute("data-part-label");
  if(id)m.id=id;if(a.getAttribute("data-part-top")==="1")m.top=true;if(lb)m.label=lb;
  f.contentWindow.postMessage(m,o)}catch(x){}});
window.addEventListener("message",function(e){try{
  if(e.source!==f.contentWindow||e.origin!==o)return;var d=e.data;
  if(!d||d.type!=="artifact-part-at"||!fin(d.seq)||!ppend||d.seq!==pseq)return;
  ppend=false;clearTimeout(ptm);
  var q=d.rect;if(!q||typeof q!=="object"||!fin(q.top)||Math.abs(q.top)>1e7||document.fullscreenElement)return;
  var fr=f.getBoundingClientRect(),y=window.scrollY+fr.top+(vpf()?-barH():q.top-(window.innerHeight||0)/3);
  if(window.scrollTo)window.scrollTo({top:Math.max(0,y),behavior:"smooth"})}catch(x){}});
// THE COMMENT CONTROL opens the panel on Open, and closes it. Without scripts it is a link
// to the panel. The frame is told, whenever it loads and on every change, whether comments
// are offered on this page and whether it is touched with a finger.
function tellFrame(){try{f.contentWindow.postMessage({type:"artifact-comment-mode",offer:offer,touch:touch},o)}catch(e){}}
openBtn=function(){
  if(isOpen()){panel(false);return}
  shutCard();
  // On a page that starts with commenting off, pressing Comment turns it fully on for this
  // page, and that is remembered for this page only.
  if(offPage&&(!offer||mine!=="1")){chooseHere(true);tellFrame()}
  panel(true)};
// Escape: the card first; the panel stays until the next Escape.
escHook=function(){return shutCard()};
touchNow();drafted();
document.addEventListener("fullscreenchange",function(){drop(po);po=null});
window.addEventListener("message",function(e){try{
  if(e.source!==f.contentWindow||e.origin!==o)return;var d=e.data;
  if(!d||typeof d!=="object")return;
  if(d.type==="artifact-pin-rects")spots(d.rects);
  else if(d.type==="artifact-pin")takePin(d);
  else if(d.type==="artifact-state"){told="";tellFrame();tellCard();tellDrafts()}
  // The dashed line was pressed: that comment again, where the frame says its words are now.
  else if(d.type==="artifact-draft-open"){var w=num(d.id)&&ds[d.id];if(!w||mineNow())return;
    if(rectOk(d.rect)){w.rect=d.rect;w.edge=d.edge}resume(w)}
  else if(d.type==="artifact-comment-off"){if(!mineNow()&&!shutCard()&&!busy())hide()}
  else if(d.type==="artifact-comment-press"){if(!mineNow())shutCard();if(d.mark!==true&&!busy())hide()}
  else if(d.type==="artifact-comment-type")typedKey(d);
}catch(x){}});
// The last one to hear a message: whatever it did here is done.
window.addEventListener("message",function(e){var t=e.source===f.contentWindow&&e.data&&e.data.type;
  // On another message no script acts, and after a press /gallery.js looks itself.
  if(typeof t==="string"&&!t.indexOf("artifact-")&&t!=="artifact-slot-press")shifted()});
})();
// Full screen: the sheet, not the page, so the bar's own chrome drops away and
// the framed page has the whole window. Shown only where the API exists.
(function(){
"use strict";
var b=document.querySelector(".fsbtn"),s=document.getElementById("artifact-sheet");
if(!b||!s||!document.fullscreenEnabled||!s.requestFullscreen)return;
b.hidden=false;
function paint(){var on=document.fullscreenElement===s;
  var t=b.getAttribute(on?"data-on":"data-off");
  b.setAttribute("aria-label",t);b.title=t;b.setAttribute("aria-pressed",on?"true":"false")}
b.addEventListener("click",function(){
  try{if(document.fullscreenElement)document.exitFullscreen();else s.requestFullscreen()}catch(e){}});
document.addEventListener("fullscreenchange",paint);paint();
})();
""".replace("/*WAIT*/\n", _WAIT_JS)


# LIVE COMMENTS (9 Nov 2026). The page's agent adds, answers and settles comments
# while Jeremy has the page open, and until now none of it reached him without a
# reload: the only live fact was the page's version (`/current`, watched in /live.js), and
# a comment is not a new version. So this holds a read on
# `/a/{id}/comments-live`, which answers the moment the page's comment signature
# moves, with the server-rendered panel, the open count and the marks. Since
# 1 Dec 2026 the tab asks `/a/{id}/live` instead, one held read for the version AND
# the comments (two held reads per tab filled Chrome's six HTTP/1.1 connections
# at three tabs); the older two routes stay for cached scripts.
#
#  - No timer and no tight loop: the server holds up to 25 s; a hold that came
#    back with nothing is renewed after a pause, an error backs off (5 s, then
#    doubling to 60 s), and a tab that is hidden aborts its read and asks again,
#    at once (wait=0, then held), when it is shown -- which is also how a hidden tab catches up.
#  - The panel is NOT replaced wholesale: its header, the "offer comments" switch,
#    the scope tabs, the unplaced line and the new-comment form stay (a half-typed
#    comment, an attached picture are all state in them).
#    The tab bar and the two lists are swapped for the server's, the selected tab
#    kept, and a reply Jeremy is typing under a thread is carried into the new
#    copy of that thread with its focus.
#  - The marks go to comments.js as a `ream-marks` event; it posts them into the
#    frame (empty included, so a settled mark is un-painted), and the frame's
#    answer refreshes the Back/Forward order.
_LIVE_JS = """(function(){
"use strict";
// Every request says whom this page was drawn for: the server refuses it for anybody else (`signin.not_theirs`).
function asViewer(h){var v=document.body&&document.body.getAttribute&&document.body.getAttribute("data-viewer");if(v)h["X-Ream-Viewer"]=v;return h}
// THE VERSION WATCH (moved here from gallery.js, which holds no timer; runtime
// bug .99). A newer version is OFFERED and never applied. It shares the one held read
// below with the comments: a read that came back with nothing is renewed, a non-200
// answer and a network error both back off 5 s doubling to 60 s and the watch never
// stops for good, and a hidden tab holds nothing until it is shown. It runs
// whether or not the comments panel is on the page.
var sh=document.getElementById("artifact-sheet");
if(!sh||!window.fetch)return;
var told=+sh.getAttribute("data-version")||0,bar=null;
var offer=function(){
  if(bar&&bar.parentNode)bar.parentNode.removeChild(bar);
  bar=document.createElement("div");bar.className="newer";
  var t=document.createElement("span");
  t.textContent="A newer version of this page has been published.";
  var go=document.createElement("button");go.type="button";
  go.textContent="Show it";
  go.addEventListener("click",function(){location.reload()});
  var no=document.createElement("button");no.type="button";
  no.className="ghost";no.textContent="Not now";
  no.addEventListener("click",function(){
    if(bar&&bar.parentNode)bar.parentNode.removeChild(bar);bar=null});
  bar.appendChild(t);bar.appendChild(go);bar.appendChild(no);
  document.body.appendChild(bar);
  // It came by itself: /gallery.js takes its place in now, so that no later press finds it as news.
  document.dispatchEvent(new CustomEvent("ream-look",{detail:350}))};
var P=document.getElementById("comments"),mk=document.getElementById("artifact-marks");
var HAS=!!(P&&mk);
var qsig=sh.getAttribute("data-qsig");
var sig=sh.getAttribute("data-csig")||"",busy=false,fails=0,timer=0,ctl=null;
var KEEP=/(^|\\s)(chead|cunplaced|cfoot|cdrafts)(\\s|$)/;
function kept(el){return el.nodeType===1&&KEEP.test(el.className||"")}
// The reply or the change being written in the list: /comments.js has its words, this keeps the
// cursor (`f`: the form of a change, which /comments.js opens again).
function cursor(){var i=document.activeElement,li=i&&i.name==="body"&&P.contains(i)&&i.closest("li.thread");
  return li?{id:li.id,a:i.selectionStart,b:i.selectionEnd,f:i.form.className==="cedform"?i.form.getAttribute("action"):""}:null}
// A press in the list is never drawn away from under the finger, as on the card: a click is a
// press and a release on the same element. What came meanwhile is drawn once it is over, or
// after a second, should the release never be told.
var down=false,held=null,limit=0;
function up(){clearTimeout(limit);limit=0;if(!down)return;down=false;
  // Also when the next press has begun by then: it is held back again, never dropped.
  setTimeout(function(){var d=held;held=null;if(d)apply(d)},0)}
if(HAS&&P.addEventListener)P.addEventListener("pointerdown",function(e){clearTimeout(limit);limit=0;down=e.button===0});
["pointerup","pointercancel"].forEach(function(n){window.addEventListener(n,up,true)});
function apply(d){
  if(down){held=d;if(!limit)limit=setTimeout(up,1000);return}held=null;
  var t=document.createElement("template");t.innerHTML=d.panel;
  var na=t.content&&t.content.firstElementChild;if(!na)return;
  // What is open in the list stays open.
  var at=cursor(),open=Array.prototype.map.call(P.querySelectorAll("li.thread details[open]"),function(d){return d.parentNode.id}),
    done=Array.prototype.map.call(P.querySelectorAll(".cpane-resolved"),function(d){return d.open});
  var foot=null;
  Array.prototype.slice.call(P.children).forEach(function(c){
    if((c.className||"")==="cfoot")foot=c;
    if(!kept(c))P.removeChild(c)});
  Array.prototype.slice.call(na.children).forEach(function(c){
    if(kept(c))return;P.insertBefore(c,foot)});
  open.forEach(function(id){var li=document.getElementById(id),x=li&&li.querySelector("details");if(x)x.open=true});
  Array.prototype.forEach.call(P.querySelectorAll(".cpane-resolved"),function(x,i){if(done[i])x.open=true});
  var li=at&&document.getElementById(at.id),i=li&&li.querySelector(at.f?'form[action="'+at.f+'"] [name=body]':".creply [name=body]");
  if(i&&i.focus&&!at.f)i.focus();
  mk.textContent=JSON.stringify(d.marks||[]);
  document.dispatchEvent(new CustomEvent("ream-marks",{detail:d.marks||[]}));
  if(i&&at.f)i.focus({preventScroll:true});
  if(i&&i.setSelectionRange)i.setSelectionRange(at.a,at.b)}
// With all pages listed the panel asks for the same lot again, the newest or an older one.
var scope=/(^|[?&])comments=all/.test(location.search)?"&comments=all"+((/[?&]older=[^&]*/.exec(location.search)||[""])[0].replace("?","&")):"";
function again(ms){clearTimeout(timer);timer=setTimeout(ask,ms)}
// THE ONE HELD READ (1 Dec 2026): `/a/{id}/live` waits on the page's version and its
// comments together and answers when either moves, so a tab holds one connection, not
// two (the proxy is HTTP/1.1; six per host fill at three tabs). A hidden tab holds none:
// hiding aborts the read in flight, and showing asks once without waiting, then resumes.
function ask(w){
  if(busy||document.hidden)return;busy=true;var t0=Date.now();
  var wait=w===0?0:25,me=ctl=window.AbortController?new AbortController():null;
  window.fetch(location.pathname+"/live?since="+told+"&wait="+wait+
      (HAS?"&csig="+encodeURIComponent(sig)+scope:"")+
      (qsig!==null?"&qsig="+encodeURIComponent(qsig):""),
      {credentials:"same-origin",headers:asViewer({}),signal:me&&me.signal})
    .then(function(r){if(!r.ok)throw new Error("status");return r.json()})
    .then(function(d){
      busy=false;fails=0;
      if(d&&typeof d.n==="number"&&d.n>told){told=d.n;offer()}
      if(d&&d.asks&&typeof d.asks.sig==="string"){qsig=d.asks.sig;
        document.dispatchEvent(new CustomEvent("ream-asks",{detail:d.asks.cards||[]}))}
      if(HAS&&d&&typeof d.sig==="string"){
        if(!d.same&&typeof d.panel==="string"){try{apply(d)}catch(e){}}
        sig=d.sig}
      // A hold that came straight back (the server is full of watchers) is not
      // answered with an instant new one.
      again(wait&&Date.now()-t0<1000?5000:0)})
    .catch(function(){
      if(me&&me.signal.aborted)return;
      busy=false;fails++;again(Math.min(60000,5000*Math.pow(2,fails-1)))})}
// The card over a mark asked for the panel now (it settled or reopened a thread): one read
// that does not wait, applied the same way. `handled` tells it this loop is here to answer.
document.addEventListener("ream-refresh",function(e){
  if(e&&e.detail)e.detail.handled=true;
  window.fetch(location.pathname+"/comments-live?since=&wait=0"+scope,{credentials:"same-origin",headers:asViewer({})})
    .then(function(r){if(!r.ok)throw new Error("status");return r.json()})
    .then(function(d){if(d&&typeof d.sig==="string"&&typeof d.panel==="string"){try{apply(d)}catch(x){}sig=d.sig}})
    .catch(function(){})});
document.addEventListener("visibilitychange",function(){
  if(document.hidden){clearTimeout(timer);if(ctl)ctl.abort();ctl=null;busy=false}
  else{fails=0;clearTimeout(timer);ask(0)}});
if(window.addEventListener)window.addEventListener("online",function(){fails=0;again(0)});
ask();
})();
"""


def starter_prompt() -> str:
    """What he pastes into a new agent. It carries NO secret -- only where to
    read and what to tell him -- so it is safe in any chat and any transcript
    (homelab-ij8.102)."""
    return (
        "Connect this machine to my Ream, so you can publish pages "
        "for me and ask me questions on them. Read "
        f"{gallery_origin().rstrip('/')}/api/v1/agents.txt and follow it. When it "
        "gives you a code, tell me the code and wait while I approve it. Never "
        "show me or anyone the key it saves."
    )


def _alias_note(typed: str | None, resolved: str | None) -> str:
    """Said plainly when a name he is about to approve is an old name of another agent."""
    if typed and resolved and typed != resolved:
        return (
            f"{typed} is an old name of {resolved}: approving gives this machine a "
            f"key for {resolved}."
        )
    return ""


def _taken_belongs_to(db, taken: str) -> str:
    """The shown name of the person the existing agent `taken` was marked for
    (`agent_person`, slice 4), or "" for a shared agent."""
    if not taken:
        return ""
    with db.connect() as conn:
        row = conn.execute(
            "select k.person, p.name from agent_person k"
            " left join person p on p.id = k.person where k.agent = %s",
            (taken,),
        ).fetchone()
    return "" if row is None else agents.person_label(row[0], row[1])


def _connect_choice(taken: str, name: str, pending, belongs: str = "") -> str:
    """The two ways to approve a request whose name belongs to an existing agent.
    "New agent" comes first in the form so Enter in the name box never picks the
    move; "Same agent" needs its own deliberate press. An agent marked as one
    person's says so: a new machine given to it reads what that person reads."""
    return (
        f'<p class="err">{escape(taken)} is already an agent. Is this its new machine, '
        "or a different agent?</p>"
        "<label>New agent: a different name"
        f'<input name="name" value="{escape(name)}" autocomplete="off"'
        ' placeholder="e.g. laptop-2"></label>'
        '<div class="row"><button class="btn" type="submit" name="choice" value="new">'
        "New agent</button></div>"
        f"<p>Or give the machine to {escape(taken)} itself: its pages, comments and "
        "decisions stay with it. Its earlier keys keep working until this machine's "
        "key is first used, then they stop.</p>"
        + (
            f'<p class="belongs-note"><strong>{escape(taken)} belongs to {escape(belongs)}: '
            f"this machine will read what {escape(belongs)} reads.</strong></p>"
            if belongs
            else ""
        )
        + '<div class="row"><button class="btn primary" type="submit" name="choice" '
        'value="same">Same agent, new machine</button>'
        '<button class="btn" type="submit" formaction="/connect/deny">Deny</button>'
        '<a class="btn" href="/connect">Cancel</a></div>'
    )


def _connect_page(
    typed: str = "",
    pending=None,
    message: str = "",
    ok: str = "",
    name: str = "",
    alias_note: str = "",
    taken: str = "",
    belongs: str = "",
) -> str:
    """The page he approves a machine on. Step one asks for the code his agent
    is showing; step two shows that one request, lets him name the machine,
    and approves or denies it. He TYPES the code rather than picking from a
    list: anyone can create a request, so only the code in front of him is
    trustworthy."""
    parts = [_CONNECT_CSS, '<div class="cx">']
    if ok:
        parts.append(f'<section><p class="ok">{escape(ok)}</p></section>')
    if pending is None:
        parts.append(
            "<section><h2>Connect a machine</h2>"
            "<p>Type the code your agent is showing you.</p>"
            + (f'<p class="err">{escape(message)}</p>' if message else "")
            + '<form class="code-form" method="get" action="/connect">'
            f'<input class="code" name="code" value="{escape(typed)}" autocomplete="off"'
            ' autocapitalize="characters" placeholder="ABCD-EFGH" aria-label="Code" autofocus>'
            '<button class="btn primary" type="submit">Continue</button></form></section>'
            "<section><h2>Starting a new agent?</h2>"
            "<p>Paste this into it. It holds no key, so it is safe in any chat.</p>"
            f'<pre class="prompt">{escape(starter_prompt())}</pre></section>'
        )
    else:
        suggested = name or pending.suggested_name or ""
        parts.append(
            f"<section><h2>Approve this machine?</h2>"
            f'<p class="code">{escape(pending.code)}</p>'
            "<dl>"
            f"<dt>It calls itself</dt><dd>{escape(pending.suggested_name or 'nothing')}</dd>"
            f"<dt>Asked from</dt><dd>{escape(pending.from_address)}</dd>"
            f"<dt>Asked at</dt><dd>{escape(_when(str(pending.created_at)))}</dd>"
            "</dl>"
            "<p>Only approve if this is the code your own agent showed you. The machine "
            "gets its key directly; you will not see it.</p>"
            + (f'<p class="err">{escape(message)}</p>' if message else "")
            + (
                f'<p class="err alias-note">{escape(alias_note)}</p>'
                if alias_note
                else ""
            )
            + '<form method="post" action="/connect/approve">'
            f'<input type="hidden" name="request_id" value="{escape(pending.id)}">'
            f'<input type="hidden" name="code" value="{escape(pending.code)}">'
            + (
                _connect_choice(taken, name, pending, belongs)
                if taken
                else (
                    "<label>Name this machine"
                    f'<input name="name" value="{escape(suggested)}" autocomplete="off"'
                    ' placeholder="e.g. laptop" required></label>'
                    '<div class="row"><button class="btn primary" type="submit">Approve</button>'
                    '<button class="btn" type="submit" formaction="/connect/deny">Deny</button>'
                    '<a class="btn" href="/connect">Cancel</a></div>'
                )
            )
            + "</form></section>"
        )
    parts.append("</div>")
    return "".join(parts)


# Between the parts of the menu header's second line: a span, so `.mhead span` mutes it
# like the parts (a bare text node would take the ink colour), and hidden from a screen
# reader, which gets the parts as separate phrases.
_MHEAD_SEP = '<span aria-hidden="true"> &middot; </span>'


def _pdf_refused(
    artifact_id: str, status: int, detail, headers: dict[str, str] | None
) -> HTMLResponse:
    """The gallery's small answer to a PDF that could not be made: the reason in words, a
    way back, and the refusal's own status and headers (a Retry-After on busy)."""
    text = detail.get("detail") if isinstance(detail, dict) else detail
    body = (
        '<div class="cx"><section><h2>No PDF</h2>'
        f"<p>{escape(str(text))}</p>"
        f'<p><a href="/a/{escape(artifact_id)}">Back to the page</a></p>'
        "</section></div>"
    )
    return HTMLResponse(
        _shell("No PDF", _CONNECT_CSS + body),
        status_code=status,
        headers={**gallery_headers(), "cache-control": "no-store", **(headers or {})},
    )


def _page_menu(
    artifact_id: str,
    title: str,
    agent: str,
    archived: bool,
    updated: str,
    agents_can_read: bool = True,
    shared: bool = False,
    readers: tuple[str, ...] = (),
    changes: tuple[bool, bool] | None = None,
    page_theme: str | None = None,
    pdf_href: str | None = None,
) -> str:
    """The title's dropdown: what this page is, and what can be done to it.

    A <details>, not a script. Everything else in this gallery works with
    scripts off and this is no exception -- a menu that needs JavaScript to open
    is a menu that is missing on the one day something else on the page has
    thrown.

    Rename lives INSIDE the menu as a real input rather than opening a dialog,
    because a dialog would need script and a second round trip to do what one
    form already does.
    """
    ident = escape(artifact_id)
    rows = [
        (
            '<div class="mhead">'
            f"<b>Page by {escape(agent)}</b>"
            + _MHEAD_SEP.join(
                [
                    f"<span>Updated {escape(updated)}</span>",
                    # Who else can read it, said where he looks for what a page is
                    # (homelab-ij8.105).
                    (
                        "<span>All your agents can read it</span>"
                        if agents_can_read
                        else f"<span>Only you and {escape(agent)} can read it</span>"
                        if not readers
                        else (
                            f"<span>Only you, {escape(agent)} and "
                            f"{escape(', '.join(readers))} can read it</span>"
                        )
                    ),
                    *(["<span>Shared by link</span>"] if shared else []),
                ]
            )
            + "</div>"
        ),
        (f'<a class="mrow" href="#rename">{_icon("rename")}Rename</a>'),
    ]
    if archived:
        rows.append(
            f'<form method="post" action="/a/{ident}/archive">'
            '<input type="hidden" name="archived" value="0">'
            f'<button class="mrow" type="submit">{_icon("unarchive")}'
            "Unarchive</button></form>"
        )
    else:
        rows.append(
            f'<form method="post" action="/a/{ident}/archive">'
            '<input type="hidden" name="archived" value="1">'
            f'<button class="mrow" type="submit">{_icon("archive")}'
            "Archive</button></form>"
        )
    rows.append(
        f'<a class="mrow" href="/a/{ident}/move">{_icon("copy")}Move to another agent</a>'
    )
    rows.append(f'<a class="mrow" href="/a/{ident}/stats">{_icon("eye")}Readers</a>')
    rows.append(
        f'<a class="mrow" href="/a/{ident}/share">{_icon("open")}'
        + ("Shared by link" if shared else "Share a link")
        + "</a>"
    )
    rows.append(
        f'<a class="mrow" href="/a/{ident}/readers">{_icon("lock")}Choose which agents can read</a>'
    )
    rows.append(
        f'<form method="post" action="/a/{ident}/agents">'
        f'<input type="hidden" name="can_read" value="{"0" if agents_can_read else "1"}">'
        f'<button class="mrow" type="submit">{_icon("lock")}'
        + (
            f"Close to just you and {escape(agent)}"
            if agents_can_read
            else "Let all your agents read it"
        )
        + "</button></form>"
    )
    rows.append(
        f'<form method="post" action="/a/{ident}/duplicate">'
        f'<button class="mrow" type="submit">{_icon("copy")}'
        "Duplicate</button></form>"
    )
    # History is never switched off: it is a page of its own, not a thing drawn on this one.
    rows.append(
        f'<a class="mrow" href="/a/{ident}/history">{_icon("restore")}History</a>'
    )
    if changes is not None:
        # (the strip is drawn on this page for him, the wall's switch): his own two switches.
        rows.extend(
            changestrip.menu_rows(
                artifact_id,
                shown=changes[0],
                wall_is_on=changes[1],
                icon_off=_icon("archive"),
                icon_on=_icon("open"),
            )
        )
    if page_theme is not None:
        # How pages are drawn for him (light, dark, or the device's own): one row that cycles.
        rows.append(pagetheme.menu_row(artifact_id, page_theme, _icon("open")))
    if pdf_href is not None:
        # A plain link, so it downloads with scripts off; shown only where PDFs can be made.
        rows.append(
            f'<a class="mrow" href="{escape(pdf_href)}">{_icon("download")}'
            "Download PDF</a>"
        )
    rows.append(
        f'<a class="mrow" href="/a/{ident}" target="_blank" rel="noopener">'
        f"{_icon('open')}Open in a new tab</a>"
    )
    rows.append(f'<a class="mrow" href="/">{_icon("all")}All pages</a>')
    # Last, under a divider, and the only red thing in the menu -- as in the
    # reference, and for the reason the reference has it there: it is the one
    # entry whose misfire costs something.
    rows.append(
        f'<form class="mdanger" method="post" action="/a/{ident}/delete">'
        f'<button class="mrow danger" type="submit">{_icon("trash")}'
        "Delete</button></form>"
    )
    return (
        '<details class="menu" name="menu">'
        f'<summary aria-label="Page actions" title="{escape(title)}">'
        f'{escape(title)}<span class="chev" aria-hidden="true"></span></summary>'
        f'<div class="mpanel">{"".join(rows)}</div></details>'
    )


def _folder_trail(
    conn, person_id: str, artifact_id: str, folder_id: str | None
) -> list[tuple[str, str]]:
    """The folder levels a page's trail names, `(id, title)`, for `_crumbs`. A folder is named
    only to a person who may read the page (`access.person_may_read`, over the one read
    predicate): it is shown through its page, as on the wall. The owner reads all."""
    if not folder_id or not access.person_may_read(conn, person_id, artifact_id):
        return []
    home = folders.get(conn, folder_id)
    return [(home[0], home[3])] if home else []


# More folder levels than this fold their middle into one "..." control.
CRUMB_MAX_FOLDERS = 3


def _crumbs(
    levels: list[tuple[str, str]],
    last_html: str,
    *,
    page: tuple[str, str] | None = None,
) -> str:
    """The trail in a page's top bar: Home > folder > ... > the page (`last_html`, which is
    the page's title menu, built by the caller with its own escaping).

    A sub-page of a page (share, readers, move ...) passes `page=(id, title)`: the page is
    then a link before `last_html`, which names the sub-page, and the trail is drawn even for
    a page in no folder, so the way back to the page is always in the bar.

    `levels` is the folders from the outermost down, each `(id, title)`, already filtered to
    what the request's person may see; an empty list means no trail and `last_html` is
    returned as it was. Folders are flat today (one level), but this takes a list so a nested
    tree needs no new component. Past `CRUMB_MAX_FOLDERS` levels the first and the last stay
    and the middle ones go into a `<details class="menu">` listing them. A folder name is
    user text and is escaped here, in the link text and the title attribute alike."""
    if not levels and page is None:
        return last_html

    def href(fid: str) -> str:
        return f"/f/{escape(quote(fid, safe=''))}"

    def link(fid: str, name: str) -> str:
        return f'<a href="{href(fid)}" title="{escape(name)}">{escape(name)}</a>'

    items = ['<li class="home-li"><a href="/">Home</a></li>']
    if len(levels) > CRUMB_MAX_FOLDERS:
        hidden = levels[1:-1]
        rows = "".join(
            f'<a class="mrow" href="{href(fid)}">{escape(name)}</a>'
            for fid, name in hidden
        )
        items.append(f"<li>{link(*levels[0])}</li>")
        items.append(
            '<li class="fold"><details class="menu" name="menu">'
            f'<summary aria-label="Show {len(hidden)} more folders" '
            'title="Show hidden folders">&hellip;</summary>'
            f'<div class="mpanel">{rows}</div></details></li>'
        )
        items.append(f"<li>{link(*levels[-1])}</li>")
    else:
        items.extend(f"<li>{link(*f)}</li>" for f in levels)
    if page is not None:
        pid, name = page
        items.append(
            f'<li><a href="/a/{escape(quote(pid, safe=""))}" title="{escape(name)}">'
            f"{escape(name)}</a></li>"
        )
    items.append(f'<li class="here" aria-current="page">{last_html}</li>')
    return (
        f'<nav class="crumbs" aria-label="Breadcrumb"><ol>{"".join(items)}</ol></nav>'
    )


class _FolderItem(NamedTuple):
    """A folder as one item on the wall. Index 2 is the newest page's time, where a page row
    keeps its own, so the day headings of the list view group both the same way."""

    id: str
    title: str
    newest: datetime | None
    agents: list
    count: int
    waiting: int
    pinned: int
    unread: bool


# A chat app can glue the punctuation that follows a link onto it (a Markdown `*`, a closing
# bracket or quote, a full stop), and the reader opens `/a/<id>*` and gets a 404.
# The id is `ids.new_id()`'s: 26 characters of a-z and 2-7. The path parameter arrives already
# percent-decoded, so `%2A` and `%E2%80%99` are `*` and the right single quote here.
_LINK_JUNK = re.compile(r"([a-z2-7]{26})[*).,;:\]>'\"\u2019\u201d!?]+")


def _link_with_junk(artifact_id: str, request: Request) -> RedirectResponse | None:
    """308 to the page's own address when the path is a well-formed id plus only trailing
    punctuation, query kept; None for anything else. Decided on syntax alone, before any
    lookup, so a missing or not-yours id redirects exactly as a real one does and answers
    what it always did on the other side. Only the bare `/a/<id>` address: a sub-path
    (`/a/<id>/share*`) is not a link anyone is handed."""
    found = _LINK_JUNK.fullmatch(artifact_id)
    if found is None:
        return None
    query = request.scope.get("query_string", b"").decode("latin-1")
    return RedirectResponse(
        f"/a/{found.group(1)}" + (f"?{query}" if query else ""), status_code=308
    )


def _search_words(needle: str) -> list[str]:
    """The words of a search: split on whitespace, at most eight."""
    return needle.split()[:8]


# Letters and digits SQL can compare the same on both databases (ASCII, lower-cased).
_SQL_RUN = re.compile(r"[a-z0-9]+")
# Most batches of `_WALL_PAGE` rows one search reads: 10,000 pages.
_SEARCH_BATCHES = 50
# Each later batch of a search reads this many times the one before, up to its square.
_SEARCH_GROWTH = 4


# Most body clauses one search's prefilter may carry, over all its words: each re-reads and
# lower-cases the body on every row of every batch. A word that would pass it is asked of the
# SQL as its longest run of letters and digits (one clause), which never drops a match.
_BODY_CLAUSES = 16


def _prefilter_words(needle: str) -> list[tuple[tuple[str, ...], tuple[str, ...]]]:
    """Per search word that the SQL can narrow on: (what a title, agent or id must hold,
    the spellings a body may hold it in).

    The whole word, in every stored spelling (`text_module.raw_spellings`: `it's` is `it's`,
    `it&#39;s` or `it&amp;#39;s` in a body; a title, agent or id is raw). A word whose
    spellings cannot be listed, or do not fit what is left of `_BODY_CLAUSES` once each later
    word has kept one clause, falls back to its longest run of ASCII letters and digits as a
    plain substring (whatever the word check accepts holds it in the raw text); a word with no
    such run, an em dash or a CJK word, is left to `_matches` alone.
    """
    words = _search_words(needle)
    budget = _BODY_CLAUSES
    out = []
    for i, word in enumerate(words):
        spellings = text_module.raw_spellings(word)
        if spellings is not None and len(spellings) <= budget - (len(words) - i - 1):
            plain = (word,)
        else:
            run = max(_SQL_RUN.findall(word), key=len, default="")
            if not run:
                continue
            spellings = plain = (run,)
        budget -= len(spellings)
        out.append((plain, spellings))
    return out


def _like(fragment: str) -> str:
    """`fragment` as a `like` pattern that finds it anywhere (`escape '!'` on the clause)."""
    return "%" + re.sub(r"([!%_])", r"!\1", fragment) + "%"


def _starts_a_word(word: str, text: str) -> bool:
    """`word` begins a word of `text` (`icon` finds `icons`, not `silicon` or `favicon`)."""
    return re.search(r"(?<!\w)" + re.escape(word), text) is not None


def _matches(row, needle: str) -> bool:
    """Does this page match? EVERY word of the search must begin a word in the title, the
    owning agent, the page id or the page's own words (any order, not necessarily the same
    field), compared lower-cased.

    A word is matched at its start, so `icon` finds `icons` and `iconography` but not
    `silicon`, `favicon` or `disable_icon_download`. The agent is in there because on a
    wall with a dozen seats "what has warpgate-arc published" is a question worth asking.
    The page's words are `text.searchable` (script, style, svg and templates dropped, so a
    query never matches a class name or a path), not `describe`, which says "" for most pages.
    """
    artifact_id, title, _updated, agent, _v, _w, body, *_rest = row
    words = _search_words(needle)
    named = " ".join((title or "", agent or "", artifact_id or "")).lower()
    left = [w for w in words if not _starts_a_word(w, named)]
    if not left:
        return True
    prose = text_module.searchable(body or "")
    return all(_starts_a_word(w, prose) for w in left)


def _title_first(rows, needle: str) -> list:
    """Pages whose title (or agent) hold every search word ahead of those found only in
    their body, each group in the wall's own order."""
    words = _search_words(needle)

    def key(row) -> int:
        named = f"{row[1] or ''} {row[3] or ''}".lower()
        return 0 if all(_starts_a_word(w, named) for w in words) else 1

    return sorted(rows, key=key)


def _search_box(query: str, view: str, base: str = "/") -> str:
    """A GET form whose result is the same gallery, filtered -- so a search is a
    URL he can keep, and it works with scripts off.

    The view travels with it in a hidden field. Without that, searching would
    silently throw him back to the grid, which reads as the search having done
    something odd rather than as a control losing state."""
    value = escape(query)
    clear = (
        f'<a class="clearq" href="{base}?view={view}" aria-label="Clear the search">'
        "&times;</a>"
        if query
        else ""
    )
    return (
        f'<form class="find" method="get" action="{base}" role="search">'
        f'<input type="hidden" name="view" value="{escape(view)}">'
        f"{_icon('find')}"
        f'<input type="search" name="q" value="{value}" placeholder="Search"'
        ' aria-label="Search pages">'
        f"{clear}</form>"
    )


def _view_toggle(view: str, base: str = "/") -> str:
    """The grid/list switch. The icon shows the view you would SWITCH TO, which
    is what the reference does and what every such control does -- an icon
    showing the state you are already in reads as a label and gets ignored.

    A link, not a button: it changes what you are looking at, not the world, so
    it should be shareable, bookmarkable and reachable with scripts off."""
    to_list = view != "list"
    target = "list" if to_list else "grid"
    label = "Show as a list" if to_list else "Show as a grid"
    return (
        f'<a class="vtoggle" href="{base}?view={target}" title="{label}"'
        f' aria-label="{label}">{_icon("list" if to_list else "grid")}</a>'
    )


def _left(deleted_at: datetime | None) -> str:
    """How long is left on a deleted page, in his words.

    Counted down rather than up: "deleted 4 days ago" is a fact about the past
    and this list is read for a decision about the future. The one that matters
    is the one about to go, and it should say so in the words that make that
    obvious.
    """
    if deleted_at is None:
        return ""
    if deleted_at.tzinfo is None:
        deleted_at = deleted_at.replace(tzinfo=UTC)
    left = (deleted_at + store.DELETE_WINDOW) - datetime.now(UTC)
    days = left.days
    if left.total_seconds() <= 0:
        # Past the window and not yet swept. Honest about which of the two it
        # is: the row is still recoverable until something actually removes it,
        # and saying "gone" about a page that is still here would be wrong.
        return "due to be destroyed"
    if days == 0:
        return "less than a day left"
    if days == 1:
        return "1 day left"
    return f"{days} days left"


def _deleted_view(rows) -> str:
    """The recycle bin: what is deleted, how long it has, and the way back.

    Its own view rather than a fold at the bottom of the wall, because it is
    read for a different reason -- the wall answers "what is there", this
    answers "what am I about to lose" -- and because a deleted page appearing
    anywhere near the live ones is how "deleted" stops meaning anything.
    """
    if not rows:
        return (
            '<p class="empty">Nothing is deleted. Anything you delete waits '
            "here for thirty days before it goes for good.</p>"
        )
    out = [
        (
            '<p class="binnote">Deleted pages keep their address, their history '
            "and every answer on them. They are destroyed thirty days after "
            "deletion, soonest first.</p>"
        ),
        '<ul class="rows bin">',
    ]
    for row in rows:
        ident = escape(row.id)
        remaining = _left(row.deleted_at)
        # Questions set aside while the page sits in the bin, said quietly: they
        # are not waiting on him, and they come back if he restores the page.
        asking = (
            f'<span class="setaside">{row.open_questions} question'
            f"{'' if row.open_questions == 1 else 's'} set aside</span>"
            if getattr(row, "open_questions", 0)
            else ""
        )
        urgent = " soon" if remaining in ("less than a day left", "1 day left") else ""
        out.append(
            f'<li class="row-wrap"><span class="row">'
            f'<span class="rshot none">{_icon("trash")}</span>'
            f'<span class="rt">{escape(row.title)}</span>'
            f'<span class="rmeta">{asking}'
            f'<span class="who">{escape(row.agent)}</span>'
            f'<span class="left{urgent}">{escape(remaining)}</span>'
            f'<form method="post" action="/a/{ident}/restore">'
            f'<button class="restore" type="submit">{_icon("restore")}'
            "Put back</button></form>"
            '<details class="menu tmenu" name="menu"><summary aria-label="Destroy this page">'
            '<span class="dots" aria-hidden="true"></span></summary>'
            '<div class="mpanel right">'
            f'<form class="mdanger destroyform" method="post" '
            f'action="/a/{ident}/destroy">'
            "<p>Destroy for good? Its versions and every answer on it go too. "
            "This cannot be undone.</p>"
            '<input name="confirm" placeholder="type destroy" '
            'aria-label="Type destroy to confirm" autocomplete="off">'
            '<button class="danger" type="submit">Destroy</button>'
            "</form></div></details>"
            "</span></span></li>"
        )
    out.append("</ul>")
    return "".join(out)


def _tabs(
    active: str,
    waiting: int,
    pinned: int,
    deleted: int = 0,
    archived: int = 0,
    base: str = "/",
    folder_title: str = "",
) -> str:
    """All / Waiting on you / Pinned / Archived / Deleted.

    INSIDE A FOLDER (`folder_title` set) the first tab reads "All in <folder>", and when it is
    the only tab there is no tab row at all: "All" there is already on and reloads the same
    view, a button that does nothing (Jeremy, 5 Nov 2026; docs/decisions.md).

    The reference's tabs are All / Yours / Shared with you, which do not map:
    every page here is his. These are the questions actually worth asking of
    this wall, and the second one is the reason the service exists.

    A tab appears only once it has something in it. A "Pinned" tab that is
    always empty teaches him to ignore the row it sits in, and that row is also
    where search lives.

    ARCHIVED IS A TAB, not a fold at the foot of the wall. It was a
    <details> under everything else until 21 Sep, when Jeremy asked for it up
    here with the others. The three states a page can be in -- on the wall,
    archived, deleted -- now read as three tabs in one row rather than as one
    row plus something you scroll to, and the count keeps doing the job the
    fold's count did: "out of the way" never becomes "lost"."""
    out = []
    all_label = f"All in {escape(folder_title)}" if folder_title else "All"
    for key, label, count in (
        ("all", all_label, 0),
        ("waiting", "Waiting on you", waiting),
        ("pinned", "Pinned", pinned),
        ("archived", "Archived", archived),
        ("deleted", "Deleted", deleted),
    ):
        if key != "all" and not count:
            continue
        cls = "tab on" if key == active else "tab"
        suffix = f'<span class="tn">{count}</span>' if count else ""
        href = base if key == "all" else f"{base}?filter={key}"
        out.append(f'<a class="{cls}" href="{href}">{label}{suffix}</a>')
    if folder_title and len(out) == 1:
        return ""
    return f'<nav class="tabs">{"".join(out)}</nav>'


def _agent_pick(
    agents: list[str], chosen: str, view: str, query: str, base: str = "/"
) -> str:
    """Filter the wall by who published. Jeremy, 21 Sep: "ideally we can filter
    on the gallery by agent as well as search", and then "make it subtle in the
    design and look good".

    SO: NOTHING NEW WHEN THERE IS NOTHING TO CHOOSE. One seat on the wall means
    no control at all -- a dropdown whose only entry is the answer you already
    have is furniture, and this wall is read by one person who will see it every
    day.

    A <details> menu, which is how every other menu here works and therefore
    needs no script: the tile dots, the page bar and the rename dialog are all
    the same mechanism. It is also the shape the reference uses for its "All
    types" filter, in the same slot beside the search.

    LINKS, not a form. Changing what you are looking at should be shareable and
    bookmarkable, and a GET form with a <select> needs either a submit button
    beside it -- two controls where one will do -- or a script, and this wall
    works with scripts off.

    Every link carries the CURRENT view and search, so filtering does not
    silently drop the other two things the reader has set.
    """
    if len(agents) < 2:
        return ""

    def link(value: str, label: str) -> str:
        bits = []
        if value:
            bits.append(f"agent={quote(value)}")
        if query:
            bits.append(f"q={quote(query)}")
        if view and view != "grid":
            bits.append(f"view={quote(view)}")
        href = f"{base}?" + "&amp;".join(bits) if bits else base
        mark = ' aria-current="true"' if value == chosen else ""
        return f'<a class="mrow" href="{href}"{mark}>{escape(label)}</a>'

    rows = link("", "Everyone") + "".join(link(a, a) for a in agents)
    summary = escape(chosen) if chosen else "Everyone"
    return (
        f'<details class="menu pick{" on" if chosen else ""}" name="menu">'
        f'<summary title="Filter by who published">{summary}'
        '<span class="chev" aria-hidden="true"></span></summary>'
        f'<div class="mpanel">{rows}</div></details>'
    )


_WALL_PAGE = 200


# The wall's "has an open question" test, spelled once: it orders the wall and it is one
# of the keys the "Older pages" cursor compares.
def _wall_open() -> str:
    """How many open questions a page holds for the reader (`me.person` is in every wall
    query): only a question they may answer counts (`decisions.addressed_sql`), and one SET
    ASIDE (its page archived or binned) is not waiting."""
    return (
        "(select count(*) from decision d"  # noqa: S608 -- the fragment is fixed text
        "   where d.artifact_id = a.id"
        "     and d.answer is null and d.kind <> 'form'"
        "     and a.archived_at is null and a.deleted_at is null"
        f"     and {decisions.addressed_sql('d.addressed_to', 'me.person', 'a.agent')}"
        "     and d.closed_at is null)"
    )


def _wall_waiting(person: str) -> str:
    """The wall's "has an open question for `person`" test."""
    return f"({_wall_open()} > 0)"


class _WallRows(list):
    """The rows of one wall page, plus whether older pages follow and the cursor for them."""

    more: bool = False
    cursor: str = ""


@dataclass(frozen=True)
class _WallTotals:
    """What a whole view of the wall holds: its pages, the open questions on them, how many
    are pinned, and the agents that publish them."""

    pages: int
    waiting: int
    pinned: int
    agents: set[str]


def _wall_cursor(row) -> str:
    """The sort key of a wall row, as the `older` query parameter: pinned_at, waiting,
    unread, updated_at, id. Keyset, not OFFSET, so a page published meanwhile does not
    shift the rows under the reader."""
    pinned = row[8].isoformat() if row[8] else ""
    return "|".join(
        [
            pinned,
            str(int(bool(row[5]))),
            str(int(bool(row[10]))),
            row[2].isoformat(),
            row[0],
        ]
    )


def _after_cursor(cursor: str, person: str) -> tuple[str, tuple]:
    """The where-clause fragment (and its parameters) for the rows that sort after
    `cursor` in the wall's order, or ("", ()) when the cursor is not one of ours."""
    try:
        pinned, waiting, unread, updated, ident = cursor.split("|", 4)
        pin_at = datetime.fromisoformat(pinned) if pinned else None
        at = datetime.fromisoformat(updated)
    except ValueError:
        return "", ()
    if not ident.isalnum() or waiting not in ("0", "1") or unread not in ("0", "1"):
        return "", ()
    tail = "(a.updated_at < %s or (a.updated_at = %s and a.id < %s))"
    params: list = [at, at, ident]
    after = tail
    # Each flag sorts true first: past a true one comes false, or the same flag and what
    # follows it; past a false one only false.
    after = (
        f"(not {_WALL_UNREAD} or ({_WALL_UNREAD} and {after}))"
        if unread == "1"
        else f"(not {_WALL_UNREAD} and {after})"
    )
    waits = _wall_waiting(person)
    after = (
        f"(not {waits} or ({waits} and {after}))"
        if waiting == "1"
        else f"(not {waits} and {after})"
    )
    # The flags' text repeats once per use, so the parameters are laid out in text order:
    # only `tail` carries any, and it sits innermost, once.
    if pin_at is not None:
        after = (
            "(pp.pinned_at is null or pp.pinned_at < %s"
            f" or (pp.pinned_at = %s and {after}))"
        )
        params = [pin_at, pin_at, *params]
    else:
        after = f"(pp.pinned_at is null and {after})"
    return " and " + after, tuple(params)


def _pick(artifact_id: str, title: str) -> str:
    """The tick on a page's tile or row in select mode. The value is the page id, the label
    names the page for a screen reader; a label, so the whole corner is the target."""
    return (
        '<label class="sel-pick"><input type="checkbox" name="page" '
        f'value="{escape(artifact_id)}" aria-label="Select {escape(title)}"></label>'
    )


def _select_toggle(request: Request, selecting: bool, active: str) -> str:
    """ "Select" (or "Done") beside the view toggle: a plain link to the same wall with
    `select=1` added or removed, so select mode is a URL and works with scripts off."""
    if active == "deleted":
        return ""
    params = [
        (k, v)
        for k, v in request.query_params.multi_items()
        if k not in ("select", "done", "n")
    ]
    if not selecting:
        params.append(("select", "1"))
    href = request.url.path + ("?" + urlencode(params) if params else "")
    return (
        f'<a class="vtoggle selecttoggle" href="{escape(href)}"'
        ' style="width:auto;padding:0 .6rem;font-size:.8125rem">'
        f"{'Done' if selecting else 'Select'}</a>"
    )


_SELECT_DONE = {
    "moved": "Moved {pages} into the folder.",
    "new": "Moved {pages} into a new folder.",
    "out": "Moved {pages} out of their folders.",
    "none": "Tick at least one page first.",
}


def _select_message(code: str, n: str) -> str:
    """The result line for `?done=<code>&n=<count>`. Only a known code shows anything, and the
    count is an integer clamped to 0..200, so a crafted link cannot put its own words on the wall."""
    template = _SELECT_DONE.get(code)
    if template is None:
        return ""
    count = int(n) if n.isascii() and n.isdigit() and len(n) <= 6 else 0
    count = min(count, 200)
    return template.format(pages=f"{count} page" if count == 1 else f"{count} pages")


def _select_form(main: str, back: str, note: str = "") -> str:
    """The wall's tiles inside ONE form, and the action bar under them. Both buttons post the
    ticked pages to /select: "Move to folder" opens a page of choices (nothing moves yet),
    "Take out of folder" moves at once. Folder tiles carry no tick."""
    shown = f'<p class="selnote" role="status">{escape(note)}</p>' if note else ""
    return (
        '<form method="post" action="/select" class="selectform">'
        f'<input type="hidden" name="back" value="{escape(back)}">'
        f'{shown}<p class="selnote">Tick pages, then choose what to do with them '
        "(at most 200 at once).</p>"
        f"{main}"
        '<div class="pickbar">'
        '<button class="btn primary" type="submit" name="do" value="choose">'
        "Move to folder</button>"
        '<button class="btn" type="submit" name="do" value="out">Take out of folder</button>'
        f'<a class="btn" href="{escape(back)}">Done</a>'
        "</div></form>"
    )


def _controls_row(
    view: str,
    query: str,
    active: str,
    waiting: int,
    pinned: int,
    pages: int,
    deleted: int = 0,
    agents: list[str] | None = None,
    agent: str = "",
    archived: int = 0,
    base: str = "/",
    select_html: str = "",
    folder_title: str = "",
    at_least: bool = False,
) -> str:
    """The row under the title: WHAT to show on the left, how to find it and how
    to see it on the right. `at_least`: a search found more than `pages`, and how many more is
    not known without reading them."""
    pages_text = (
        f"{pages}+ pages"
        if at_least
        else f"{pages} page"
        if pages == 1
        else f"{pages} pages"
    )
    return (
        '<div class="controls">'
        f"{_tabs(active, waiting, pinned, deleted, archived, base, folder_title)}"
        '<div class="cright">'
        f"{_agent_pick(agents or [], agent, view, query, base)}"
        f"{_search_box(query, view, base)}"
        f'<span class="count">{pages_text}</span>'
        f"{_view_toggle(view, base)}"
        f"{select_html}"
        "</div></div>"
    )


def _session_tag(session: str | None) -> str:
    """Which session, as quietly as it can be said and still be there.

    Jeremy asked for this on every tile (21 Sep, choosing (b) over my
    recommendation of the page only) and then: "make it subtle in the design
    and look good." So it is the SHORT half of the label and nothing else --
    the agent name is already in the slot beside it, and repeating
    "artifacts-seat" next to "artifacts-seat" is noise rather than information.
    The full label is one hover away in the title attribute.

    A label is "<seat>/<short id>" by convention, so the part after the slash
    is the part that distinguishes two sessions of the same seat, which is the
    entire question this answers. With no slash, the whole thing, bounded --
    a caller is free to send anything and a wall must not be pushed about by it.

    Empty for a page with no session, which is every page published before
    21 Sep and any publish by a caller that declared nothing. No placeholder,
    no "unknown": a tile that says nothing is correct, and a column of
    "unknown" would be a column of noise on a wall that is mostly history.
    """
    if not session:
        return ""
    # Six characters. Long enough to tell two of a seat's sessions apart on a
    # wall that holds a dozen pages, short enough that the meta row stays on
    # ONE line in a 304px card -- at eight it wrapped, which made those tiles
    # taller than the rest and the grid ragged. Subtle has a width.
    short = session.rsplit("/", 1)[-1][:6] or session[:6]
    return f'<span class="sess" title="{escape(session)}">{escape(short)}</span>'


def _inbox_link(count: int | str) -> str:
    """The way into his inbox, always there, with how many items it holds."""
    some = " some" if str(count) != "0" else ""
    return f'<a class="inboxlink{some}" href="/inbox">Inbox ({escape(str(count))})</a>'


def _wall_meta(waiting: int, inbox_count: int | str = 0) -> str:
    """What sits beside the title, and it is only ever one thing.

    "5 pages" is a fact about the service and belongs in the controls row below.
    "3 questions waiting on you" is a fact about his afternoon, and it is the
    whole reason this service exists -- his brief was to be able to "interact on
    decisions and not just visualise progress". So the title row carries that
    and nothing else, and carries nothing at all when nothing is waiting.

    It links to the FILTER rather than to an anchor. With three pages asking,
    jumping to the first answers "where is it"; the useful question is "show me
    them", and the filtered wall answers both.
    """
    out = _inbox_link(inbox_count)
    if waiting:
        noun = "question" if waiting == 1 else "questions"
        out += (
            f'<a class="waiting" href="/?filter=waiting">'
            f"{waiting} {noun} waiting on you</a>"
        )
    return out


_ATTACH = (
    # Hidden until /comments.js says it can do the work (a `cpics-on` class on <html>);
    # without scripts the form is the plain one. The note is the whole privacy warning.
    '<div class="cattach"><button type="button" class="cattachbtn">Attach pictures</button>'
    '<input type="file" class="cfile" accept="image/png,image/jpeg,image/webp" multiple hidden>'
    '<span class="cnote">Images are not checked for secrets.</span>'
    '<div class="cpics"></div><p class="cpics-say" role="alert"></p></div>'
)


def _pictures(row, tokens: dict[str, str] | None) -> str:
    """The pictures on a comment, as thumbnails that open larger in place. Each `src` is
    the page's content origin with a one-hour token minted here for this reader; the
    gallery origin never serves a byte of them. Without scripts the thumbnail is a plain
    link to the same picture."""
    shown = getattr(row, "images", None)
    if not shown or not tokens:
        return ""
    out = []
    for n, pic in enumerate(shown, start=1):
        if pic["id"] not in tokens:
            continue
        url = image_store.origin_url(row.artifact_id, pic["id"], tokens[pic["id"]])
        out.append(
            f'<a class="cimg" href="{escape(url)}" target="_blank" rel="noopener noreferrer">'
            f'<img class="cthumb" src="{escape(url)}" loading="lazy" decoding="async"'
            f' alt="Picture {n} on this comment" width="{int(pic["width"])}"'
            f' height="{int(pic["height"])}"></a>'
        )
    return f'<div class="cpicsrow">{"".join(out)}</div>'


def _said_in(row, options: list | None) -> str:
    """The words of a message, after the option it chose (`(b) All day. Not on Friday`)."""
    chose = comments.label_of(options, getattr(row, "answer", None))
    body = row.body.strip()
    if chose and body:
        chose += " " if chose[-1] in ".!?" else ". "
    return chose + body


def _version_block(row) -> str:
    """On a reply that says which version answers the thread: the way to that version with what
    it changed marked, and the words at the spot before and after."""
    done = getattr(row, "changed", None)
    if not done:
        return ""
    n = int(done["version"])
    words = (
        f"<p>{_before_after(done['was'], done['now'])}</p>" if done.get("was") else ""
    )
    return (
        f'<div class="cwas"><p><a href="/a/{escape(row.artifact_id)}?version={n}">'
        f"Changed in version {n}</a></p>{words}</div>"
    )


def _edited(row) -> str:
    """Beside the time of a comment its writer changed: "edited", which opens to what went and
    what came. Of several changes, the last."""
    edits = getattr(row, "edits", None)
    if not edits:
        return ""
    return (
        f'<details class="cedited" data-c="{escape(row.id)}">'
        '<summary>edited</summary><div class="cwas">'
        f"<p>Before and now</p><p>{_before_after(edits[-1]['body'], row.body)}</p>"
        "</div></details>"
    )


def _edit_form(row) -> str:
    """The reader's own comment as a box in its own place. A <details>, so it opens with
    scripts off too; /comments.js posts it in place and keeps what is typed."""
    held = getattr(row, "held", False)
    seen = row.edited_at or "first"
    # A comment nobody has got yet keeps no earlier words.
    stay = (
        ""
        if held
        else '<p class="cedstay">Everyone can still see the earlier words. '
        "To remove them, delete the comment.</p>"
    )
    return (
        '<details class="cedit"><summary>Edit</summary>'
        f'<form class="cedform" method="post" action="/c/{escape(row.id)}/edit">'
        f'<input type="hidden" name="seen" value="{escape(seen)}">'
        f'<textarea name="body" rows="1" aria-label="Your comment">\n{escape(row.body)}</textarea>'
        f'<div class="cedrow"><button type="submit">{"Save" if held else "Send"}</button>'
        '<button type="button" class="cedno">Cancel</button>'
        f'<p class="cedsay" role="status"></p></div>{stay}</form></details>'
    )


def _bubble(
    row,
    tokens: dict[str, str] | None = None,
    options: list | None = None,
    reader: str | None = None,
    left: bool = False,
    name: str | None = None,
    late: str = "",
    resolved: bool = False,
) -> str:
    """One message in a thread: who, via which session, when, and what. With `tokens` (one
    per picture id, minted together by the caller), the pictures it carries. `options` are
    those of the question it answers, if it chose one. `reader` (the owner when not named) is
    who may delete it, if they wrote it; `left`: held, and no verdict of theirs will send it. `name` is the
    person who wrote it, when that is not the owner; `late` says why the answer in it no longer
    counts as one; a `resolved` thread's comments are not edited."""
    who = (
        escape(name or "Jeremy")
        if row.author_kind == "human"
        else escape(row.author) + " (agent)"
    )
    # The office is the part of the caller's session label before the first
    # "/", and only what the caller said: a key several offices share cannot
    # tell them apart, so it reads "via session", never as a fact.
    label = (getattr(row, "session", None) or "").strip()
    via = (
        f'<span class="cvia" title="{escape(label)}">'
        f"via session {escape(label.split('/', 1)[0] or label)}</span>"
        if row.author_kind != "human" and label
        else ""
    )
    # CommentRow.created_at is an ISO STRING, not a datetime -- `_ago` takes
    # the latter, and handing it the former raises on .tzinfo. Caught by
    # rendering the page; the whole comment section would have 500'd on
    # first use.
    when = _ago(datetime.fromisoformat(row.created_at)) if row.created_at else ""
    # Agent-written text landing in Jeremy's own signed-in origin, so it is
    # escaped here like everything else that crosses that boundary.
    #
    # `remove`/`looks_good` carry no note of their own (comments.add()
    # allows an empty body for those two kinds) -- an empty `<p></p>` is
    # not a rendering of anything anyone said, so a bodiless mark gets no
    # paragraph at all; what it IS is already the tag on its quote, in
    # `quoted()` below (final review, Item 4a).
    said = escape(_said_in(row, options))
    note = f"<p>{said}</p>" if said else ""
    if note and (edited := _edited(row)):
        note = f'<div class="cwords">{note}{edited}</div>'
    waits = getattr(row, "edit_waits", False)
    held = (
        f'<span class="htag">{"edit " if waits else ""}{"not sent" if left else "held"}</span>'
        if waits or getattr(row, "held", False)
        else ""
    )
    if getattr(row, "deleted_at", None):
        # Its author took it back out; replies under it keep the thread whole. No words,
        # no pictures, no actions.
        return (
            f'<li class="cmt gone {escape(row.author_kind)}">'
            "<p>Comment deleted</p></li>"
        )
    # Delete is the reader's own comments only (the route answers 404 to anything else).
    # An answer is final once it is sent, so it has none; one that no verdict will send has.
    own = (
        row.author_kind == "human"
        and row.author == (reader or settings.owner_id())
        and (left or not getattr(row, "answer", None))
    )
    delete = (
        f'<form class="cdel" method="post" action="/c/{escape(row.id)}/delete">'
        '<button type="submit">Delete</button></form>'
        if own
        else ""
    )
    # An answer's words are part of the answer: they stay, or go with it.
    if own and row.body and not getattr(row, "answer", None) and not resolved:
        delete = _edit_form(row) + delete
    return (
        f'<li class="cmt {escape(row.author_kind)}">'
        f'<span class="cwho">{who}</span>'
        f"{via}"
        f'<span class="cwhen">{escape(when)}</span>'
        f"{held}{delete}"
        f"{note}{f'<p class="clate">{escape(late)}</p>' if late else ''}"
        f"{_version_block(row)}{_pictures(row, tokens)}</li>"
    )


def _whole(old: list[str], new: list[str]) -> str:
    return f'<del class="all">{escape(" ".join(old))}</del>' + (
        f'<ins class="all">{escape(" ".join(new))}</ins>' if new else ""
    )


def _before_after(was: str, now: str) -> str:
    """The words that went and the words that came, marked in one line and escaped. Two
    passages that share little are shown whole, one after the other."""
    old, new = was.split()[:400], now.split()[:400]
    # Comparing takes up to the square of the length, so only what differs is compared, and
    # a passage that only grew or only shrank needs no comparing.
    n = min(len(old), len(new))
    head = next((i for i in range(n) if old[i] != new[i]), n)
    tail = next((i for i in range(n - head) if old[-1 - i] != new[-1 - i]), n - head)
    left, right = old[head : len(old) - tail], new[head : len(new) - tail]
    if left and right and max(len(left), len(right)) > 120:
        return _whole(old, new)
    same = head + tail
    out = [escape(" ".join(old[:head]))] if head else []
    matcher = difflib.SequenceMatcher(None, left, right, autojunk=False)
    for op, a, b, c, d in matcher.get_opcodes():
        gone, come = escape(" ".join(left[a:b])), escape(" ".join(right[c:d]))
        if op == "equal":
            same += b - a
            out.append(gone)
            continue
        out += [f"<del>{gone}</del>"] if gone else []
        out += [f"<ins>{come}</ins>"] if come else []
    out += [escape(" ".join(old[len(old) - tail :]))] if tail else []
    return " ".join(out) if same >= 0.6 * max(1, len(old)) else _whole(old, new)


# Why comments wait for their writer to send them (`holds.why_unsent`), by reason.
_UNSENT_WHY = {
    "theirs": "The review on this page is somebody else\u2019s, so its verdict will not send"
    " what you write.",
    "ended": "The review ended before you sent them.",
    "live": "The review now sends comments as they are written; these are from before.",
}


def _unsent_note(artifact_id: str, count: int, why: str) -> str:
    """Above the list: how many of the reader's own comments are not sent, why, and the button
    that sends them."""
    one = count == 1
    return (
        '<div class="cunsent"><p><b>'
        f"{count} comment{'' if one else 's'} of yours {'is' if one else 'are'} not sent."
        f"</b> {_UNSENT_WHY[why]} Only you see {'it' if one else 'them'}.</p>"
        f'<form method="post" action="/a/{escape(artifact_id)}/comments/send">'
        f'<button type="submit">Send {"it" if one else "them"} now</button></form></div>'
    )


def _render_comments(
    rows: list,
    artifact_id: str,
    everywhere: list | None = None,
    only_thread: str | None = None,
    db: Database | None = None,
    comments_default: str | None = None,
    reader: str | None = None,
) -> str:
    """The conversation on a page: threads, replies, and a box to start one --
    and, with `everywhere`, every page's conversations in the same drawer.

    homelab-ij8.18. Jeremy wanted the conversation with the agent to happen on
    the page rather than in a terminal. The storage and the agent's side of it
    have existed since 19 Sep; this is the half he uses.

    ORDERED OLDEST FIRST, unlike the wall. A conversation is read forwards --
    newest-first is right for a list of pages, where you want what changed, and
    wrong for a thread, where you want what was said.

    ONE LIST, in groups (25 Dec 2026, in place of the Open and Resolved tabs): what
    waits for the person, what is with the agent, and what is resolved, folded with its
    count, so "out of the way" never becomes "gone". A resolved thread carries a Reopen
    button, the twin of Resolve.

    Always renders the composer, even with nothing to show -- an empty section
    with a box is an invitation; an empty section with no box is a fault.

    `only_thread` (a root id) returns just that one thread's <li>, rendered by
    the very same helper the drawer uses, for the in-place post.

    `reader` is whom it is drawn for (the owner when not named): the comments they may
    delete, and what they still have to send.
    """
    roots = [r for r in rows if r.thread_root is None]
    replies: dict[str, list] = {}
    for row in rows:
        if row.thread_root:
            replies.setdefault(row.thread_root, []).append(row)

    # Every picture's token in one go, on one connection: a panel can show up to 40.
    tokens: dict[str, str] = {}
    if db is not None:
        shown = list(rows) + [r for page in everywhere or [] for r in page.rows]
        tokens = image_store.mint_tokens(
            db, [p["id"] for r in shown for p in getattr(r, "images", None) or []]
        )

    asked = {r.id: r.options for r in rows if getattr(r, "options", None)}
    for page in everywhere or []:
        asked.update({r.id: r.options for r in page.rows if r.options})

    def options_of(row) -> list | None:
        return asked.get(getattr(row, "answer_to", None))

    # Why the reader's unsent comments on a page wait for them, "" when they do not.
    why: dict[str, str] = {}
    if db is not None and reader is not None:
        waiting_on = {
            r.artifact_id
            for r in [*rows, *(r for page in everywhere or [] for r in page.rows)]
            if (r.held or r.edit_waits) and not r.deleted_at
        }
        if waiting_on:
            with db.connect() as conn:
                why = {
                    page: holds.why_unsent(conn, page, reader) for page in waiting_on
                }

    def left(row) -> bool:
        return bool(
            (getattr(row, "held", False) or getattr(row, "edit_waits", False))
            and why.get(row.artifact_id)
        )

    # The people but the owner who wrote here, by the name each is shown under.
    others = {
        r.author
        for r in [*rows, *(r for page in everywhere or [] for r in page.rows)]
        if r.author_kind == "human" and r.author != settings.owner_id()
    }
    names: dict[str, str] = {}
    if others:
        names = {who: agents.person_label(who, None) for who in others}
        if db is not None:
            with db.connect() as conn:
                found = conn.execute(
                    f"select id, name from person where id in {in_list(others)}",  # noqa: S608 -- placeholders only
                    tuple(others),
                ).fetchall()
            names |= {r[0]: agents.person_label(r[0], r[1]) for r in found}

    def late(row) -> str:
        """Why an answer that is not sent yet will go as a remark: somebody else ended the
        question first, or the agent took it back (`holds.release` is the rule), or ""."""
        if not getattr(row, "held", False) or not getattr(row, "answer", None):
            return ""
        first = next(
            (
                r
                for r in replies.get(row.thread_root, [])
                if r.answer_to == row.answer_to and not r.held and not r.deleted_at
            ),
            None,
        )
        if first is not None:
            who = names.get(first.author) or settings.owner_name()
            did = "answered" if first.answer else "wrote under"
            return f"{who} {did} this question first, so yours goes as a remark."
        if options_of(row) is None:
            return "The agent took this question back, so yours goes as a remark."
        return ""

    settled_ids = {
        r.id
        for r in [*rows, *(r for page in everywhere or [] for r in page.rows)]
        if r.thread_root is None and r.resolved_at is not None
    }

    def bubble(row) -> str:
        return _bubble(
            row,
            tokens,
            options_of(row),
            reader,
            left(row),
            names.get(row.author) if row.author_kind == "human" else None,
            late(row),
            (row.thread_root or row.id) in settled_ids,
        )

    def question(root):
        """The question with options that waits in this thread, or None: the person's next
        reply ends it (`comments.open_question` is the rule, on the rows)."""
        said = replies.get(root.id, [])
        ended = {
            r.answer_to
            for r in said
            if getattr(r, "answer_to", None) and not getattr(r, "deleted_at", None)
        }
        return next(
            (
                r
                for r in reversed(said)
                if getattr(r, "options", None) and r.id not in ended
            ),
            None,
        )

    def asks_reader(root) -> bool:
        """Whether the reader is the person a question in this thread is put to
        (`comments.NotAsked`): whoever wrote the comment it stands under."""
        return root.author == (reader or settings.owner_id())

    def element_spot(pin: dict) -> str:
        """What an element pin is on, in the page's terms and escaped: a cell by
        its row and column, an image or chart by its alt text or label, else
        the tag and id."""
        if pin.get("kind") != "element":
            return ""
        tag = pin.get("tag") or "element"
        cell = []
        if pin.get("row"):
            cell.append(f"Row {pin['row']}")
        if pin.get("column"):
            cell.append(f"{'column' if cell else 'Column'} {pin['column']}")
        if cell:
            return escape(", ".join(cell))
        if pin.get("label"):
            kind = {"img": "Image", "picture": "Image", "svg": "Chart"}.get(
                tag, "Chart" if tag == "canvas" else "Element"
            )
            return escape(f"{kind}: {pin['label']}")
        return escape(f"{tag}#{pin['id']}" if pin.get("id") else tag)

    def pin_note(root) -> str:
        """Where the pin is on the page as it is now: said plainly, never
        hidden, and never re-attached to words it was not about. `anchor_state`
        is the server's reading of the pin's evidence (quote, heading, id);
        `quote_state` is the older quote-only reading, used when the pin's
        state is not known."""
        version = int(root.version_n)
        state = getattr(root, "anchor_state", "")
        pin = root.anchor or {}
        parts = []
        if pin.get("heading"):
            parts.append(f"under {escape(pin['heading'])}")
        if pin.get("kind") in ("range", "quote", "element") and state != "outdated":
            parts.append(f"Pinned on version {version}")
        where = "".join(f'<span class="cwhere">{p}</span>' for p in parts)
        if state == "outdated" or (not state and root.quote_state == "changed"):
            what = (
                "Outdated: this spot is gone from the current version &mdash; "
                f"it was there in version {version}."
            )
        elif state == "edited":
            what = f"Text edited since version {version}."
        else:
            what = ""
        moved = getattr(root, "anchor_note", "")
        extra = f" {escape(moved)}." if moved else ""
        if not (what or extra):
            return f'<span class="cmoved">{where}</span>' if where else ""
        cls = " coutdated" if state == "outdated" or not state else ""
        return f'<span class="cmoved{cls}">{where}{" " if where else ""}{what}{extra}</span>'

    def changed(root) -> str:
        """Before and after, where the page now says something else at this spot."""
        now = getattr(root, "anchor_current", "")
        if getattr(root, "anchor_state", "") != "edited" or not (now and root.quote):
            return ""
        # Said already, by the reply that names the version.
        if any(
            (getattr(r, "changed", None) or {}).get("now") == now
            for r in replies.get(root.id, [])
        ):
            return ""
        return (
            f'<div class="cwas"><p>Changed since version {int(root.version_n)}</p>'
            f"<p>{_before_after(root.quote, now)}</p></div>"
        )

    def quoted(root) -> str:
        """What the thread is about, when it is about a particular passage.

        The drawer used to show only the reply, so an agent that anchored a
        comment to a sentence sent Jeremy a remark with no subject. And a page
        is republished constantly here -- this one has had forty-odd versions
        in two days -- so the quoted words can be gone while the comment sits
        there looking like it is about whatever now occupies that spot. When
        they are gone the thread says so and names the version it was made on,
        rather than silently re-attaching to text it was never about
        (homelab-ij8.18's re-anchoring rule).
        """
        pin = root.anchor or {}
        if not root.quote and pin.get("kind") != "element":
            return ""
        note = pin_note(root)
        label = comments.LABEL.get(getattr(root, "kind", "comment"), "")
        tag = (
            f'<span class="ckind ckind-{escape(root.kind)}">{label}</span> '
            if label
            else ""
        )
        spot = element_spot(pin)
        shown = escape(root.quote) if root.quote else spot
        # What the quote is OF, for a pin on something that is not a passage.
        of = (
            f'<span class="cspot">{spot}</span> '
            if spot and root.quote and pin.get("kind") == "element"
            else ""
        )
        return (
            f'<blockquote class="cquote">{tag}{of}<span class="cq">{shown}</span>'
            f"{note}</blockquote>"
        )

    def messages(root) -> list:
        said = [r for r in [root, *replies.get(root.id, [])]]
        return [r for r in said if not getattr(r, "deleted_at", None)] or said[:1]

    def last_said(root):
        """What was said last: a comment edited since the agent's reply is with the agent
        again (`comments.marks_for_page` reads the same)."""
        return max(
            enumerate(messages(root)),
            key=lambda x: (
                (
                    x[1].edited_at
                    if x[1].author_kind == "human" and not x[1].edit_waits
                    else None
                )
                or x[1].created_at,
                x[0],
            ),
        )[1]

    def waits(root) -> bool:
        """An agent wrote last or asks something, or something in it is theirs to send: it
        waits for the person."""
        return (
            last_said(root).author_kind != "human"
            or (question(root) is not None and asks_reader(root))
            or any(left(r) for r in messages(root))
        )

    def choices(asks, theirs: bool) -> str:
        """The options, on top of the thread's own reply box: marking one sends nothing, Send
        sends it with the remark. A remark alone is a plain reply. Only to be read by anybody
        the question is not put to, as the server takes no choice of theirs."""
        if not theirs:
            shown = "".join(_option(o, None, None, "disabled") for o in asks.options)
            return f'<div class="opts">{shown}</div>'
        rows_ = "".join(_option(o, None, None) for o in asks.options)
        return (
            f'<input type="hidden" name="answer_to" value="{escape(asks.id)}">'
            f'<div class="opts" role="radiogroup" aria-label="{escape(asks.body[:200])}">'
            f"{rows_}</div>"
        )

    def thread(root) -> str:
        """A row of the list: what it is about and the last thing said. It opens in place
        (a <details>, so it does with scripts off too) to the whole thread."""
        kids = "".join(bubble(r) for r in replies.get(root.id, []))
        resolved = root.resolved_at is not None
        yours = not resolved and waits(root)
        last = last_said(root)
        ask = comments.LABEL.get(getattr(last, "kind", "comment"), "")
        done = getattr(last, "changed", None)
        words = (
            "Comment deleted"
            if getattr(last, "deleted_at", None)
            else _said_in(last, options_of(last))
            or (f"Changed in version {int(done['version'])}" if done else "")
        )
        line = escape(words or ask or "A picture")
        waiting = None if resolved else question(root)
        theirs = waiting is not None and asks_reader(root)
        state_line = (
            "Resolved"
            if resolved
            else "Not sent yet"
            if any(left(r) for r in messages(root))
            else "Needs your answer"
            if theirs
            else f"Waits for {escape(names.get(root.author) or settings.owner_name())}"
            if waiting
            else "The agent answered"
            if yours
            else "With the agent"
        )
        action = (
            f'<form class="creopen" method="post" action="/c/{escape(root.id)}/reopen">'
            '<button type="submit">Reopen</button></form>'
            if resolved
            else (
                f'<form class="cresolve" method="post" action="/c/{escape(root.id)}/resolve">'
                '<button type="submit">Resolve</button></form>'
            )
        )
        prompt = "Add a remark (optional)" if theirs else "Reply"
        reply = (
            ""
            if resolved
            # The thread's OWN page, not the page being looked at. They are
            # the same in the ordinary case and they are NOT in the
            # all-pages view, where a reply typed under one page's heading
            # must not land on another page.
            else (
                f'<form class="creply" method="post" action="/c/{escape(root.artifact_id)}">'
                f'<input type="hidden" name="thread_root" value="{escape(root.id)}">'
                + (choices(waiting, theirs) if waiting else "")
                + f'<textarea name="body" rows="1" placeholder="{prompt}"'
                f' aria-label="{prompt}"></textarea>'
                f'<button type="submit">Send</button>{_ATTACH}'
                + ('<p class="unsent" role="status"></p>' if theirs else "")
                + "</form>"
            )
        )
        state = getattr(root, "anchor_state", "")
        gone = (
            ' data-outdated="1"'
            if state == "outdated" or (not state and root.quote_state == "changed")
            else ""
        )
        return (
            # `data-mark-id` is what a hover card is copied by: the page names
            # a mark, and comments.js clones THIS escaped markup for it.
            f'<li class="thread{" settled" if resolved else ""}{" yours" if yours else ""}"'
            f' data-mark-id="{escape(root.id)}" id="thread-{escape(root.id)}"{gone}>'
            f'<details class="cit" name="cit"><summary class="crow">'
            f"{quoted(root) or '<span class=cwhole>The whole page</span>'}"
            f'<span class="clast">{line}</span></summary>'
            f'<div class="cbody"><p class="cstate">{state_line}</p>'
            f'<ul class="bubbles">{bubble(root)}{kids}</ul>{changed(root)}{reply}{action}'
            "</div></details></li>"
        )

    def lists(open_: list, settled_: list, page: str = "") -> str:
        """The one list, in its groups: what waits for the person, what is with the agent,
        and what is resolved, folded. An empty group is there and hidden, so that a
        comment sent in place, or a question's row, has somewhere to go (/comments.js)."""

        def group(cls: str, head: str, rows_: list) -> str:
            return (
                f'<section class="cg {cls}"{"" if rows_ else " hidden"}>'
                f'<h3 class="cgh">{head}</h3><ul class="threads">'
                f"{''.join(thread(r) for r in rows_)}</ul></section>"
            )

        def ident_of(name: str) -> str:
            return "" if page else f' id="cpane-{name}"'

        return (
            f'<div class="cpane cpane-open"{ident_of("open")}>'
            + group("cg-you", "For you", [r for r in open_ if waits(r)])
            + group("cg-sent", "With the agent", [r for r in open_ if not waits(r)])
            + f'</div><details class="cpane cpane-resolved cg"{ident_of("resolved")}'
            f'{"" if settled_ else " hidden"}><summary class="cgh">Resolved'
            f'<span class="tn">{len(settled_)}</span></summary><ul class="threads">'
            f"{''.join(thread(r) for r in settled_)}</ul></details>"
        )

    if only_thread is not None:
        return "".join(thread(r) for r in roots if r.id == only_thread)

    open_roots = [r for r in roots if r.resolved_at is None]
    settled = [r for r in roots if r.resolved_at is not None]

    ident = escape(artifact_id)
    # THIS PAGE / ALL PAGES, the filter the reference's comments panel carries
    # ("This page / All pages", plus a Show resolved checkbox -- which this
    # drawer has always had as the Settled fold, so it is not repeated here).
    # Links, not a script and not a checkbox: the same two-state switch the
    # wall's tabs are, wearing the same .tab class so it reads as one idea, and
    # the `#comments` fragment on both keeps the drawer open across the round
    # trip.
    on_all = everywhere is not None
    scope = (
        f'<nav class="tabs cscope">'
        f'<a class="tab{"" if on_all else " on"}" href="/a/{ident}#comments">This page</a>'
        f'<a class="tab{" on" if on_all else ""}"'
        f' href="/a/{ident}?comments=all#comments">All pages</a>'
        f"</nav>"
    )
    # A PANEL OPENED FROM THE BAR, which is the shape the reference uses: its
    # page bar carries a ButtonGroup labelled "Comments" holding a Comment
    # toggle and a "More comment options" menu, and the conversation lives in
    # a panel rather than in the document flow. Read off the saved claude.ai
    # HTML Jeremy gave us, not guessed from the screenshots.
    #
    # DOCKED BESIDE THE PAGE, not laid over it (see the .cpanel CSS). With
    # scripts, comments.js opens and closes it by toggling a class, so nothing
    # navigates. Without them `:target` still does the whole job: the bar link
    # is href="#comments", the panel is #comments, and the close control is a
    # link to "#_" (a fragment nothing has, so the page does not scroll to its
    # top the way "#" would), which drops the target. comments.js swaps it for a
    # real button. No backdrop link: there is no backdrop.
    out = [
        (
            '<aside class="cpanel" id="comments" aria-label="Comments"'
            f' data-page="{ident}"'
            + (' data-comments-default="off"' if comments_default == "off" else "")
            + ">"
            '<div class="chead"><h2>Comments</h2>'
            # Script-only: it hides the rows that do not have the words in them.
            '<input type="search" id="cfind" placeholder="Find a comment"'
            ' aria-label="Find a comment" autocomplete="off">'
            '<a class="cclose" href="#_" aria-label="Close comments">\u00d7</a></div>'
            # Filled by /comments.js from the page's own report of the marks
            # it could not place; empty and hidden until then.
            '<p class="cunplaced" id="marks-unplaced" hidden></p>'
        )
    ]
    if why.get(artifact_id):
        mine_left = sum(1 for r in rows if left(r) and not r.deleted_at)
        out.append(_unsent_note(artifact_id, mine_left, why[artifact_id]))
    # Whether this page offers a comment on what is selected or pointed at
    # (/comments.js; remembered in the browser).
    offer = (
        '<label class="coffer"><input type="checkbox" id="coffer" checked>'
        "<span>Offer a comment when I select words</span></label>"
    )
    if on_all:
        # Grouped by page, most recently active first, each group naming the
        # page it belongs to and linking to it -- a remark with no page is as
        # unreadable as the anchored comment with no quote was.
        # Taken now, as `replies` is about to hold other pages'.
        mine, for_me = len(open_roots), sum(1 for r in open_roots if waits(r))
        for page in everywhere:
            page_roots = [r for r in page.rows if r.thread_root is None]
            # REBUILT per page, never appended to. `replies` was already filled
            # from the page being looked at, and that page is in this list too,
            # so appending showed every one of its replies twice. Invisible to
            # the tests, obvious in the render.
            replies.clear()
            for child in page.rows:
                if child.thread_root:
                    replies.setdefault(child.thread_root, []).append(child)
            page_open = [r for r in page_roots if r.resolved_at is None]
            page_settled = [r for r in page_roots if r.resolved_at is not None]
            flag = '<span class="carch">archived</span>' if page.archived else ""
            out.append(
                f'<section class="cgroup" data-page="{escape(page.artifact_id)}">'
                f'<h3 class="cpage"><a href="/a/{escape(page.artifact_id)}#comments">'
                f"{escape(page.artifact_title)}</a>{flag}</h3>"
                + lists(page_open, page_settled, page.artifact_id)
                + "</section>"
            )
        further, older = everywhere.older, not everywhere.newest
        if further or older:
            here = f"/a/{ident}?comments=all"
            out.append(
                # This page's own numbers, for the bar: some of its rows are not listed.
                f'<p class="colder" data-open="{mine}" data-you="{for_me}">'
                + ("Older conversations. " if older else "")
                + (f'<a href="{here}#comments">Newest</a> ' if older else "")
                + (
                    f"{'' if older else 'These are the newest conversations. '}"
                    f'<a href="{here}&amp;older={quote(further)}#comments" rel="next">'
                    "Older ones</a>"
                    if further
                    else "There are none before these."
                )
                + "</p>"
            )
        elif not everywhere:
            out.append(
                '<p class="cempty">No conversations on any page yet. Open a page '
                "and say something; the agent that published it will read it.</p>"
            )
        out.append(f'<div class="cfoot">{offer}{scope}</div>')
        out.append("</aside>")
        return "".join(out)
    out.append(lists(open_roots, settled))
    if not roots:
        out.append(
            '<p class="cempty">Nothing yet. Select words on the page, or point at a '
            "part and press the line beside it. The agent that published the page reads "
            "what you write.</p>"
        )
    out.append(
        f'<div class="cfoot"><form class="cnew" id="cwhole" method="post" action="/c/{ident}">'
        '<textarea name="body" rows="1" placeholder="Comment on the whole page" '
        'aria-label="Comment on the whole page"></textarea>'
        f'<button type="submit">Send</button>{_ATTACH}</form>{offer}{scope}</div>'
    )
    out.append("</aside>")
    return "".join(out)


def _comments_button(artifact_id: str, open_count: int, yours: int = 0) -> str:
    """The bar control. The reference groups a Comment toggle and a menu under
    an aria-label of "Comments" in the page bar; this is the half that has
    something to open, and it carries the count because a control that does not
    say whether there is anything behind it gets pressed once and then never
    again. What waits for the person comes first; /comments.js adds the questions."""
    count = (
        f'<span class="cn you">{yours} for you</span>'
        if yours
        else f'<span class="cn">{open_count}</span>'
        if open_count
        else ""
    )
    return (
        f'<a class="cbtn{" has" if open_count else ""}" href="#comments"'
        f' aria-controls="comments" aria-label="Comments">{_icon("comment")}'
        f'<span class="cw">Comments</span>{count}</a>'
    )


def _share_button(artifact_id: str) -> str:
    """The bar's direct Share: the same route the menu row opens."""
    return (
        f'<a class="sharebtn" aria-label="Share" href="/a/{escape(artifact_id)}/share">'
        f"{_icon('link')}<span>Share</span></a>"
    )


# Hidden until comments.js finds the Fullscreen API; with scripts off it stays so.
_FS_BUTTON = (
    '<button type="button" class="fsbtn" hidden aria-label="Full screen"'
    ' data-on="Exit full screen" data-off="Full screen">'
    '<svg class="mi" viewBox="0 0 16 16" aria-hidden="true"><path d="M2 2h4v1.3H3.3V6H2V2Zm8 0h4v4h-1.3V3.3H10V2ZM2 10h1.3v2.7H6V14H2v-4Zm10.7 0H14v4h-4v-1.3h2.7V10Z"/></svg>'
    "</button>"
)


# His menu, top right on every gallery page (homelab-ij8.103, his ask: "a little
# profile area on the top right for my user"). A <details>, like the page menu,
# so it opens with scripts off. Named outright: Authelia admits exactly one
# subject here, and the app does not trust an identity header it cannot prove
# was set by the ingress (see the module docstring).
_PROFILE = (
    '<details class="menu profile" name="menu"><summary aria-label="Your account">Jeremy'
    '<span class="chev" aria-hidden="true"></span></summary><div class="mpanel">'
    '<a class="mrow" href="/machines">Machines and keys</a>'
    '<a class="mrow" href="/connect">Connect a machine</a>'
    "</div></details>"
)


def _profile() -> str:
    """The profile menu. With gallery sign-in on it also holds the Sign out form (a POST to
    `/signout`, answered 200: the CSP's `form-action 'self'` blocks a redirect out of a form
    post); with it off, exactly `_PROFILE`, byte for byte."""
    if not settings.current().gallery_signs_in():
        return _PROFILE
    out = (
        '<form method="post" action="/signout">'
        '<button class="mrow" type="submit">Sign out</button></form>'
    )
    return _PROFILE.replace("</div></details>", out + "</div></details>")


_POST_FORM = re.compile(r'<form\b[^>]*\smethod="post"[^>]*>')
_POST_TO = re.compile(r'\saction="(?!/signout")[^"]*')


def _for_viewer(markup: str) -> str:
    """Our own `markup`, every form in it that writes carrying whom it was drawn for (`?viewer=`),
    so that it cannot write as somebody who signed in since (`signin.not_theirs`; the scripts
    send a header). Unchanged with sign-in off. Anything an agent or a person wrote is escaped
    in it, so no form of theirs is ever matched."""
    viewer = people.VIEWER.get()
    if not viewer:
        return markup

    def carry(found: re.Match[str]) -> str:
        return f"{found[0]}{'&amp;' if '?' in found[0] else '?'}viewer={viewer}"

    markup = _POST_FORM.sub(lambda form: _POST_TO.sub(carry, form[0]), markup)
    return re.sub(r'\sformaction="[^"]*', carry, markup)


def _fragment(request: Request, markup: str) -> str:
    """`markup` for a page that is open already: `_for_viewer` when the request said whom that
    page was drawn for (the gate let it through, so it is who is signed in). One that did not
    say gets forms that do not either, and the gate refuses what they send."""
    return _for_viewer(markup) if signin.VIEWER_HEADER in request.headers else markup


def _shell(
    title: str,
    body: str,
    meta: str = "",
    home: bool = True,
    scripts: str = "",
    title_html: str = "",
    meta_html: str = "",
    controls: str = "",
    bleed: bool = False,
    full: bool = False,
    actions: str = "",
    profile: bool = True,
    head: str = "",
) -> str:
    """Every gallery page, wrapped the same way: one narrow bar carrying the way
    back, the title and a timestamp, then the body. Deliberately quiet -- the
    agent's page is the thing being read, and chrome that shouts competes with
    it. `scripts` (default empty) is raw `<script src=...>` tag markup, never inline
    -- only `detail()` passes one, for the one page that has an iframe to size and
    decisions to place; it lands right before `</body>`, after everything it acts on
    already exists in the DOM. `head` is raw markup for the document's head (`icons.head_html`);
    a tab icon in it takes the place of Ream's own."""
    # The way back is an ICON on a page, a labelled pill on the index. On a
    # page the title carries the actions and the bar has to stay narrow.
    back = (
        f'<a class="home" href="/" aria-label="All pages">{logo.small()}</a>'
        if home and title_html
        else f'<a class="home" href="/">{logo.small()} Gallery</a>'
        if home
        else logo.large()
    )
    # `meta` is TEXT and is escaped; `meta_html` is markup the caller built
    # itself and is not. Two parameters rather than one that sometimes escapes:
    # a single field whose safety depends on what a caller happens to pass is
    # how escaping gets dropped by accident, and this one carries a page title
    # via the wall's counts. Same split as `title`/`title_html` above.
    meta_block = meta_html or (f"{escape(meta)}" if meta else "")
    meta_block = f'<span class="meta">{meta_block}</span>' if meta_block else ""
    heading = title_html or f"<h1>{escape(title)}</h1>"
    # `bleed` puts the bar across the whole window with the body in a column
    # beneath it, which is how the reference does an ARTIFACT page: the bar is
    # chrome and should read as chrome. The gallery index keeps its header
    # inside the column, which is also what the reference does there -- the two
    # are different on purpose, and both were measured off the saved pages.
    menu = _profile() if profile else ""
    if bleed:
        top = (
            f'<header class="bar bleed{" flush" if full else ""}">{back}{heading}'
            f"{meta_block}{actions}{menu}</header>"
            f'<div class="wrap{" full" if full else ""}">'
        )
    else:
        top = (
            f'<div class="wrap"><header class="bar">{back}{heading}'
            f"{meta_block}{menu}</header>"
        )
    # The product's name, where a reader first meets it: the wall is "Ream",
    # every other page "<what it is> · Ream", and the foot says what it was.
    tab = "Ream" if title == "Ream" else f"{title} · Ream"
    foot = "" if bleed else '<footer class="foot">Ream</footer>'
    # Whose unsent words this browser may keep (`_ASKS_JS`). Not on "Signed out", which has no
    # account menu: that request still came in with a session.
    viewer = people.VIEWER.get() if profile else None
    whose = f' data-viewer="{escape(viewer)}"' if viewer else ""
    if ' rel="icon"' not in head:
        head += '<link rel="icon" type="image/svg+xml" sizes="any" href="/favicon.svg">'
    return _for_viewer(
        '<!doctype html><html lang="en-GB"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(tab)}</title>"
        f"{head}<style>{_css()}{logo.PAGE_CSS}</style></head><body{whose}>"
        f"{top}"
        # The controls are their OWN row beneath the title, as the reference
        # has it: a 48px title row, 16px, then a 32px row of controls. They
        # used to share one line with the title, which is what made the header
        # feel like a toolbar someone had run out of room on.
        f"{controls}"
        # <main>. The reference has one and this had none, which a structural
        # diff of the two documents found rather than any amount of looking at
        # them: without it there is no landmark to skip to, so a screen-reader
        # user arrives at the top of the chrome every time and walks the header
        # again on every page. The controls row stays OUTSIDE it -- tabs and
        # search are navigation, not the content they filter.
        f"<main>{body}</main>{foot}</div>{_MENUS_TAG}{scripts}</body></html>"
    )


def _compressed_html(request: Request, document: str) -> Response:
    """The wall's document, gzipped when the reader accepts it (runcove-5t3oj.212).

    Two hundred tiles repeat the same markup and compress about fifteen to one. Only the
    wall is compressed: it holds no secret a reader of the bytes could guess at (page ids,
    titles and the viewer's own search words), where a page's share token would make
    compression-length games (BREACH) a question. `Vary` always, so a cache never serves
    the packed bytes to a reader who did not ask for them.

    Never pass a document that holds a capability (a read token, share token, image token,
    csig or nonce): a capability on the wall takes the wall out of compression first, as a
    page view is (security, 12 Dec 2026; `tests/test_wall_size.py` fails if one appears)."""
    headers = {**gallery_headers(), "vary": "Accept-Encoding"}
    raw = document.encode("utf-8")
    accepted = {
        part.split(";")[0].strip().lower()
        for part in request.headers.get("accept-encoding", "").split(",")
    }
    if "gzip" in accepted and len(raw) > 1024:
        headers["content-encoding"] = "gzip"
        raw = gzip.compress(raw, compresslevel=6, mtime=0)
    return Response(raw, media_type="text/html; charset=utf-8", headers=headers)


def _same_origin_write(request: Request) -> None:
    """The one CSRF guard this app needs, and (per the MVP's "no JavaScript, no CSP
    change" rule) the only kind it CAN have: there is no script here to mint or check
    a token, so the browser's own same-origin signals have to do the job instead.

    `Sec-Fetch-Site` is the primary signal when the browser sends it. The browser
    sets it from the request's initiator, page script cannot forge it, and -- unlike
    `Origin` -- it is not derived from the referrer policy. `same-origin` means this
    request was started by a document on this very origin, which is exactly and only
    what this route permits.

    `Origin` CANNOT be required alongside it. Firefox derives the `Origin` header
    from `Referrer-Policy`, and `gallery_headers()` sends `no-referrer` (it has to:
    that is what keeps a page's capability token out of a `Referer`). So a genuine
    click on this app's own form arrives from Firefox with `Origin: null`, and an
    equality check refuses the one user the whole page exists for -- observed live,
    2026-09-19, on the first real answer Jeremy tried to give. When `Sec-Fetch-Site`
    has already proved same-origin, `Origin` is therefore accepted as the gallery
    origin, as absent, or as the literal `null`, and refused for any OTHER value,
    which would mean the two headers disagree.

    When `Sec-Fetch-Site` is absent entirely (an older browser, a non-browser client)
    there is no Fetch Metadata to judge on, and the guard falls back to the strict
    `Origin` equality check -- where "missing" and "wrong" both fail, because both
    mean the one thing this guard looks for is not there.

    A non-browser client can of course send either header freely. That is not what
    this guard defends against: CSRF needs a victim's browser to attach Jeremy's
    Authelia session cookie automatically, and a client writing its own headers has
    no such cookie unless it already stole one.
    """
    refusal = HTTPException(403, "cross-origin form submissions are refused")
    sec_fetch_site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")

    if sec_fetch_site is not None:
        if sec_fetch_site != "same-origin":
            raise refusal
        if origin is not None and origin not in (store.gallery_origin(), "null"):
            raise refusal
        return

    if origin != store.gallery_origin():
        raise refusal


def _when(iso: str) -> str:
    """An ISO timestamp is a machine's format. Jeremy reads "19 Sep, 15:28".

    Falls back to the raw string if it will not parse: a stamp that looks odd is a
    cosmetic problem, an exception here would take down the whole page."""
    try:
        moment = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    return moment.strftime("%-d %b, %H:%M")


# The middot between meta items, as its own element so it can be dimmed.
_SEP = '<span class="dot">&middot;</span>'

# How long the chosen view is remembered. A display preference, so a long life
# and nothing to clean up; it carries no identity and no state beyond "list".
_VIEW_COOKIE = "artifacts_view"
_VIEW_MAX_AGE = 60 * 60 * 24 * 365


def _date_group(moment: datetime | None) -> str:
    """The heading a page sits under in the list: Today, Yesterday, a day, or a
    month.

    Grouped in HIS day, not UTC. A page published at 00:40 CEST is 22:40 the
    previous day in UTC, so grouping on the raw timestamp would file this
    morning's work under yesterday -- the same class of error as the 08:53 UTC
    stamp he caught on a board, and harder to spot because a heading looks
    authoritative.
    """
    if moment is None:
        return "Undated"
    zone = stamp.display_timezone()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    local = moment.astimezone(zone) if zone else moment
    today = datetime.now(zone or UTC).date()
    day = local.date()
    if day == today:
        return "Today"
    if (today - day).days == 1:
        return "Yesterday"
    if day.year == today.year:
        return local.strftime("%-d %b")
    return local.strftime("%B %Y")


def _ago(moment: datetime | None) -> str:
    """ "Edited 5h ago", the way the reference says it -- and the way a person
    reads a wall.

    A tile is glanced at, and "20 September 2026, 17:48 CEST" answers a question
    nobody asked of a thumbnail: the useful fact is whether this moved today or
    last week. The exact time is still one click away on the page itself, which
    is where somebody who wants it is going anyway.

    Hours up to a day, then days, then the date. Never "0h ago": under an hour
    says "just now", because a wall that claims a page changed zero hours ago
    reads as broken rather than as recent.
    """
    if moment is None:
        return ""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    seconds = (datetime.now(UTC) - moment).total_seconds()
    if seconds < 0:
        # A clock disagreement, not the future. Say nothing rather than
        # "in 3 hours", which would look like a bug in the service.
        return "just now"
    if seconds < 3600:
        return "just now"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    days = int(seconds // 86400)
    if days == 1:
        return "yesterday"
    if days < 7:
        return f"{days}d ago"
    return moment.strftime("%-d %b")


def _passed_on(row, hosts: dict[str, agents.Shown] | None) -> tuple[str, str]:
    """For an answer a signed-in app passed on (source `mcp`, MCP design 11.5): where he said
    it ("claude.ai", the app's host) and who recorded it ("Jeremy, via claude.ai"). Both
    escaped; the host comes from the app, never a literal."""
    found = (hosts or {}).get(row.recorded_by or "")
    if found is None or found.via is None:
        found = agents.unknown_app()
    return escape(found.via), escape(found.text())


def _asker_line(
    row, hosts: dict[str, agents.Shown] | None, reader: str | None = None
) -> str:
    """For a question a signed-in app put on a page that is not its own (MCP design 11.4):
    who asked, so it is never read as the page's agent speaking. Escaped; the host comes from
    the app's own record, and an agent that is not (or is no longer) an app is shown by its
    stored name. "your Claude" is true only for the reader the app belongs to; for anyone else
    it is "<person name>'s Claude" (via line rule 7)."""
    asker = getattr(row, "asked_by", None)
    if not asker:
        return ""
    found = (hosts or {}).get(asker)
    if found is not None and found.via and found.person not in (None, reader):
        who = f"{found.person_name}\u2019s Claude ({found.via})"
    else:
        who = f"your Claude ({(found.via if found is not None else None) or asker})"
    return (
        f'<p class="qasker">From {escape(who)}, not this page\u2019s agent. '
        "Your answer goes back to it.</p>"
    )


def _provenance(row, hosts: dict[str, agents.Shown] | None = None) -> str:
    """Who wrote a relayed answer down, from where, and when he said it.

    Empty for a tap: the ordinary case needs no explanation, and a badge on
    every entry would make the exceptional one invisible, which is the whole
    point of marking it.
    """
    if not row.answer_source or row.answer_source == "page":
        return ""
    if row.answer_source == decisions.MCP_SOURCE:
        where, recorder = _passed_on(row, hosts)
        said = f" ({escape(_when(row.said_at))})" if row.said_at else ""
        # A form has no single letter: its fields say what was relayed.
        letter = f" ({escape(row.answer)})" if row.answer else ""
        return (
            f'<p class="relayed-note">{escape(settings.owner_name())} said'
            f"{letter} in {where}{said}. Recorded by {recorder}, "
            "not tapped on this page. If that is not what you meant, answer it "
            "again here.</p>"
        )
    if row.answer_source == "slack":
        return (
            f'<p class="relayed-note">You answered this in {_partner()}, verified by '
            f"{_sink_name()}. If that is not what you meant, say so in a remark.</p>"
        )
    where = escape(row.answer_source)
    if not decisions.is_known_source(row.answer_source):
        # A plug-in's source whose plug-in is not here: show the stored value and
        # claim nothing about how it got there (core-and-plugins design, section 5).
        return (
            f'<p class="relayed-note">Answered via {where}, not on the page. If '
            "that is not what you meant, answer it again here.</p>"
        )
    who = escape(row.recorded_by or "an agent")
    said = f" You said it {escape(_when(row.said_at))}." if row.said_at else ""
    return (
        f'<p class="relayed-note">You answered this on {where}, not on the page.'
        f"{said} {who} wrote it down. If that is not what you meant, say so and "
        "it will be corrected.</p>"
    )


def _left_lying(answered_at: str | None, now: datetime) -> bool:
    """Whether an answer nobody has picked up is old enough to say so: after a day.
    Before that nothing is wrong, and the page says nothing."""
    answered = _moment(answered_at)
    return answered is not None and now - answered > timedelta(days=1)


def _option(
    option: dict,
    recommended: str | None,
    chosen: str | None,
    state: str = "",
    group: str = "",
    yours: bool = True,
) -> str:
    """One option, carrying two independent marks whose ORDER matters.

    `group` is the question's id where no form stands around its options: radios with one
    name and no form are one group on the whole page, and only one of them can be marked.

    "You chose this" is what Jeremy is looking for when he comes back to a page, so
    it takes the solid fill and is the only tag shown when both apply. The first
    version filled the RECOMMENDED button instead, and he read that filled button as
    his own selection -- "better but I can't change selection", 19 Sep 2026, on a
    decision he had in fact already answered with a different letter.

    `yours` is False for an answer somebody else gave in the chat hub.
    """
    letter = escape(option["letter"])
    is_chosen = option["letter"] == chosen
    is_recommended = option["letter"] == recommended
    classes = "opt" + (" rec" if is_recommended else "")
    classes += " chosen" if is_chosen else ""
    if is_chosen:
        tag = f'<span class="tag">&check; {"your" if yours else "the"} answer</span>'
    elif is_recommended:
        tag = '<span class="tag">recommended</span>'
    else:
        tag = ""
    # The agent's preview of this choice, beside its label: always escaped text in a
    # monospace block, never rendered as markup (it is the agent's, as the label is).
    preview = option.get("preview")
    shown = (
        f'<span class="pv">{escape(preview)}</span>' if isinstance(preview, str) else ""
    )
    return (
        f'<label class="{classes}"><input type="radio"'
        f' name="letter{"-" + escape(group) if group else ""}" value="{letter}"'
        f"{' ' + state if state else ''}{' checked' if is_chosen else ''}>"
        f"<span>({letter}) {escape(option['label'])}{tag}{shown}</span></label>"
    )


def _answer_form(
    action: str,
    options: list[dict],
    *,
    question: str,
    draft: str,
    recommended: str | None = None,
    chosen: str | None = None,
    hidden: str = "",
    remark_alone: bool = False,
    typed: dict | None = None,
    before: str = "",
) -> str:
    """The one form every question is answered with: mark an option, add a remark, Send.

    Pressing an option sends nothing. The options are radio buttons and Send is the only
    submit button, so a browser without scripts does the same. With nothing marked it
    refuses to send, unless `remark_alone`: then the remark goes to the agent and the
    question stays open. `draft` names the unsent choice `_ASKS_JS` keeps in this browser: the
    person, the question and, for a review, its round.
    `typed` is an answer that did not count ({"answer", "text"}): marked and written again,
    and not sent. `before` names the draft of the question this one took the place of.
    """
    state = "" if remark_alone else "required"
    typed = typed or {}
    rows = "".join(
        _option(
            o,
            recommended,
            chosen,
            f"{state}{' checked' if o['letter'] == typed.get('answer') else ''}".strip(),
        )
        for o in options
    )
    said = "" if chosen else "Nothing is sent until you press Send."
    return (
        f'<form class="choose" method="post" action="{escape(action)}"'
        f' autocomplete="off" data-draft="{escape(draft)}"'
        + (f' data-before="{escape(before)}"' if before else "")
        + f' data-answer="{escape(chosen or "")}"'
        f"{' data-alone' if remark_alone else ''}>{hidden}"
        f'<div class="opts" role="radiogroup" aria-label="{escape(question)}">'
        f"{rows}</div>"
        '<div class="sendrow"><textarea name="note" rows="1" placeholder="Remark (optional)"'
        f' aria-label="Remark (optional)">{escape(typed.get("text") or "")}</textarea>'
        '<button type="submit" class="send">Send</button></div>'
        f'<p class="unsent" role="status">{said}</p></form>'
    )


_moment = inbox.moment
_is_overdue = inbox.is_overdue


def _inbox_key(row: decisions.DecisionRow, now: datetime) -> tuple:
    """Inbox order for a question (see `inbox`); the page's open list uses it too."""
    return inbox.key(row, now)


def _question_meta(row: decisions.DecisionRow, now: datetime) -> list[str]:
    """The compact facts about a question, each already escaped: topic, urgency
    (with what it is blocking and by when), overdue, and who else needs the answer."""
    parts = []
    if row.topic:
        parts.append(
            f'<span class="qtopic">{escape(row.topic["title"] or row.topic["id"])}</span>'
        )
    when = f"{escape(_when(row.needed_by))} UTC" if row.needed_by else ""
    if row.urgency == "blocking":
        label = "blocking" + (f": {escape(row.blocked_on)}" if row.blocked_on else "")
        if when:
            label += f", needed by {when}"
    elif row.urgency == "by":
        label = f"needed by {when}" if when else "needed by a set time"
    else:
        label = "when you can" + (f", wanted by {when}" if when else "")
    cls = "urg-blocking" if row.urgency == "blocking" else "urg"
    parts.append(f'<span class="{cls}">{label}</span>')
    if _is_overdue(row, now):
        parts.append('<span class="over">overdue</span>')
    if row.for_offices:
        parts.append(
            "<span>also needed by "
            + ", ".join(escape(o) for o in row.for_offices)
            + "</span>"
        )
    return parts


def _since_block(row: decisions.DecisionRow, mine: list) -> str:
    """The outcomes on a decision, the one markup the page card and the inbox card
    share: shown above the buttons, so he sees what moved before he chooses."""
    if not mine:
        return ""
    items = "".join(f"<li>{escape(o.body)}</li>" for o in mine)
    label = "Since you were asked" if row.answer is None else "What it led to"
    return f'<div class="since"><b>{label}</b><ul>{items}</ul></div>'


def _receipt_strip(receipt: dict, now: datetime) -> str:
    """The current receipt of a settled decision as one line under its card: the state,
    the agent and session, the note and, on a done, its link. `lapsed` was computed by
    `receipts.is_lapsed`, the same rule the API reports. The tooltip says it is the
    agent's own word."""
    key = listening.receipt_state(receipt)
    link = receipt.get("link")
    anchor = (
        f' <a href="{escape(link)}" rel="noopener noreferrer">{escape(link)}</a>'
        if link and receipt.get("state") == "done"
        else ""
    )
    text = listening.receipt_line(receipt, _when(receipt.get("at") or ""), now)
    return (
        f'<p class="pickup rstrip {escape(key)}"'
        f' title="{escape(listening.RECEIPT_TITLE)}">{escape(text)}{anchor}</p>'
    )


def _partner() -> str:
    """The partner's name in a sentence: the label its answer source registered
    (`slack` is core's until the Slack plug-in moves out), escaped."""
    return escape(decisions.source_label(listening.PARTNER_SOURCE))


def _sink_name() -> str:
    """The partner sink's label ("quarterdeck"), escaped."""
    return escape(sinks.label_of("partner"))


def _slack_link(copy) -> str:
    """The link to the partner. Only an http(s) link was ever stored (partner_in)."""
    if not copy.link:
        return f"Asked in {_partner()}"
    return (
        f'<a href="{escape(copy.link)}" rel="noopener noreferrer">'
        f"Open in {_partner()}</a>"
    )


def _slack_head(copy, label: str = "Question") -> str:
    return (
        f'<p class="ihead"><span>{label}</span>'
        f'<span class="from-slack">from {_partner()}</span>'
        f"<span>from {escape(copy.asking_office)}</span></p>"
    )


# Never "you may not": the hub does not say why, and it may only have been too late.
_NOT_COUNTED = "This answer did not count. What you chose and wrote is still here."


def _hub_asked(copy) -> str:
    """Which question the form was drawn for: an answer to another wording is not taken."""
    return f'<input type="hidden" name="asked" value="{hubpage.asked_as(copy)}">'


def _has(stored: list) -> str:
    """The attribute that tells `_ASKS_JS` what the server holds of this reader's words, as
    [draft, letter, words]; the one thing that lets it drop words it kept."""
    lines = [[k, letter, text.replace("\r\n", "\n")] for k, letter, text in stored]
    return f' data-has="{escape(json.dumps(lines))}"' if lines else ""


def _stored(rows: list, threads: dict | None, rounds: dict | None, person: str) -> list:
    """For `_has`: this reader's own answers to these questions, and what they wrote last under
    each. Never anybody else's words: a closed question is not on the page, and this is in its
    source. A review's letter may have been settled on the way in (marks ask for changes), so
    none is named."""
    out = []
    for r in rows:
        key, review = f"{person}:{r.id}", getattr(r, "kind", "question") == "review"
        if review and (rounds or {}).get(r.id) is not None:
            key += f":{int(rounds[r.id])}"
        if r.answer is not None and r.answered_by == person:
            out.append((key, None if review else r.answer, r.answer_note or ""))
        if last := _last_remark((threads or {}).get(r.id) or [], person):
            out += [(key, "", last), (f"{person}:remark:{r.id}", "", last)]
    return out


def _hub_stored(c, person: str) -> list:
    """`_stored` for a question from the hub. An answer the hub did not take is not held."""
    key = f"{person}:pq:{c.qid}"
    said = [(c.answer, c.answer_note), (c.pending_answer, c.pending_note)]
    out = [(key, letter, note or "") for letter, note in said if letter]
    out += [
        (key, r.get("answer") or "", r["text"])
        for r in c.remarks
        if r.get("counted") is not False
    ]
    if last := _hub_last(c):
        out.append((f"{person}:remark:pq:{c.qid}", "", last))
    return out


def _hub_before(copy, person: str) -> str:
    """The draft of the question this one replaced: its words come along, its mark does not."""
    return f"{person}:pq:{copy.replaces.rpartition(':')[2]}" if copy.replaces else ""


def _render_slack_question(copy, now: datetime, person: str = "") -> str:
    meta = " &middot; ".join(_question_meta(copy, now))
    ctx = f'<p class="qctx">{escape(copy.context)}</p>' if copy.context else ""
    form = _answer_form(
        f"/pq/{copy.qid}/answer",
        copy.options,
        question=copy.title,
        draft=f"{person}:pq:{copy.qid}",
        recommended=copy.recommended,
        hidden='<input type="hidden" name="next" value="inbox">' + _hub_asked(copy),
        typed=(back := hubpage.not_counted(copy)),
        before=_hub_before(copy, person),
    )
    if back:
        ctx += f'<p class="qsent">{_NOT_COUNTED}</p>'
    return (
        f'<li class="ask" id="i-{escape(copy.id)}"{_has(_hub_stored(copy, person))}>'
        f"{_slack_head(copy)}"
        f'<p class="q">{escape(copy.title)}</p>{ctx}'
        f'<p class="qmeta">{meta}</p>'
        f"{form}"
        f'<p class="ilink">{_slack_link(copy)}</p></li>'
    )


def _hub_changed(copy, copies: list) -> str:
    """What the question this one took the place of said, when the page showed that one: the
    one wording that moved, or only that it changed. "" for a question that replaced none."""
    if not copy.replaces:
        return ""
    when = escape(_when(copy.created_at.isoformat()))
    was = next(
        (
            c
            for c in copies
            if copy.replaces in (c.source, c.qid)
            or c.replaced_by in (copy.source, copy.qid)
        ),
        None,
    )
    if was is not None:
        if was.title != copy.title:
            return (
                f"The agent changed the question on {when}. It was "
                f"\u201c{escape(was.title)}\u201d. "
            )
        old = {o["letter"]: o["label"] for o in was.options}
        new = {o["letter"]: o["label"] for o in copy.options}
        moved = [k for k in new if old.get(k) != new[k]]
        if len(moved) == 1 and old.keys() == new.keys():
            return (
                f"The agent changed option {escape(moved[0])} on {when}. It was "
                f"\u201c{escape(old[moved[0]])}\u201d. "
            )
    return f"The agent changed this question on {when}. "


def _hub_thread(copy) -> str:
    """`Slack, in the thread about the backups`, the first word a link to the card there."""
    link = (
        f'<a href="{escape(copy.link)}" rel="noopener noreferrer" target="_blank">'
        f"{_partner()}</a>"
        if copy.link
        else _partner()
    )
    title = (copy.topic or {}).get("title")
    return f"{link}, in the thread about {escape(title)}" if title else link


def _hub_yours(copy) -> bool:
    """Whether the reader gave the answer, here or in the hub; an answer without a name counts
    as theirs, as the hub lets only the people it names press."""
    return copy.answer_source == "page" or copy.answered_by in (
        None,
        "",
        settings.owner_name(),
    )


def _hub_said(copy, copies: list, now: datetime) -> str:
    """The line under a hub question: where else it stands, or what became of it."""
    partner_ = _partner()
    if copy.state == "withdrawn":
        when = escape(_when(copy.updated_at or ""))
        why = f" {escape(copy.reason)}" if copy.reason else ""
        return f"Withdrawn by the agent on {when}, here and in {partner_}.{why}"
    change = " If you change your mind, say so in a remark."
    if copy.state == "answered":
        if copy.answer_source == "page":
            return f"Sent. The question in {partner_} is closed too.{change}"
        who = "You" if _hub_yours(copy) else escape(copy.answered_by)
        when = f" on {escape(_when(copy.answered_at))}" if copy.answered_at else ""
        return f"{who} answered in {partner_}{when}.{change}"
    if copy.pending_answer:
        if hubpage.late(copy, now):
            return (
                f"Sent on {escape(_when(copy.pending_at))}, but {partner_} has not "
                f"confirmed it yet. If it stays like this, answer in {_hub_thread(copy)}."
            )
        return f"Sent. The question in {partner_} closes in a moment.{change}"
    if hubpage.not_counted(copy):
        return f"{_NOT_COUNTED} The question is also in {_hub_thread(copy)}."
    if copy.remarks:
        return "Your remark is with the agent. The question is still open."
    return (
        f"{_hub_changed(copy, copies)}It is also in {_hub_thread(copy)}. "
        "Answer in either place."
    )


def _hub_waits(copy) -> bool:
    return copy.state == "open" and not copy.pending_answer


def _hub_anchored(copies: list) -> set[str]:
    """Which of a page's hub questions take the place they name: every open one, and of the
    settled ones only the last at a place with none open, or answers of weeks would pile up
    under one heading. A withdrawn one leaves after a week."""
    open_at = {c.place for c in copies if _hub_waits(c)}
    out, taken = set(), set()
    for c in reversed(copies):
        if not c.place:
            continue
        if _hub_waits(c):
            out.add(c.source)
        elif c.state != "replaced" and c.place not in open_at | taken:
            taken.add(c.place)
            gone = _moment(c.updated_at)
            if c.state != "withdrawn" or (
                gone is not None and datetime.now(UTC) - gone < timedelta(days=7)
            ):
                out.add(c.source)
    return out


def _hub_cards(copies: list, page_id: str, now: datetime, person: str) -> list:
    """(copy, its card) for each of the hub's questions on a page, but the replaced ones."""
    anchored = _hub_anchored(copies)
    out = []
    for c in copies:
        if c.state == "replaced":
            continue
        cls, inner = _hub_inner(c, copies, page_id, now, person)
        place = f' data-place="{escape(c.place)}"' if c.source in anchored else ""
        # With what it holds of the question it took the place of, whose words come along.
        was = [b for b in copies if c.replaces and c.replaces in (b.source, b.qid)]
        held = _has([x for b in (*was, c) for x in _hub_stored(b, person)])
        card = (
            f'<div class="{cls}" id="q-qd-{escape(c.qid)}"'
            f"{'' if _hub_waits(c) else ' data-done'}"
            f' data-decision-id="{escape(c.source)}"{place}{held}'
            f' data-hub="{escape(hubpage.state_of(c))}">'
            f'<p class="q">{escape(c.title)}</p>{inner}</div>'
        )
        out.append((c, card))
    return out


def _hub_remarks(copy) -> list:
    """What to show of the reader's remarks: words sent again after a refusal, and taken then,
    stand once, as the ones the agent got."""
    kept = [r for r in copy.remarks if r["text"].strip()]
    return [
        r
        for i, r in enumerate(kept)
        if r.get("counted") is not False
        or not any(
            s["text"].strip() == r["text"].strip()
            and (s.get("counted") is not False or j > i)
            for j, s in enumerate(kept)
            if j != i
        )
    ]


def _hub_remark(r: dict) -> str:
    """One remark the reader wrote under a hub question. Words sent with an answer that did not
    count never reached the agent (the hub refuses the whole event), so they say it, with the
    way out: a comment on the page (`/comments.js` opens the box with the words in it)."""
    lost = r.get("counted") is False
    return (
        '<li class="cmt human"><span class="cwho">You</span>'
        f'<span class="cwhen">{escape(_when(str(r.get("at") or "")))}'
        f"{', with an answer that did not count' if lost else ''}"
        f"</span><p>{escape(r['text'])}</p>"
        + (
            '<p class="lost">The agent did not get this. '
            '<a class="lostgo" href="#comments">Write it as a comment.</a></p>'
            if lost
            else ""
        )
        + "</li>"
    )


def _hub_last(c) -> str:
    """The remark the person wrote last under a hub question, without an answer or after one."""
    return next((r["text"] for r in reversed(c.remarks) if not r.get("answer")), "")


def _hub_inner(c, copies: list, page_id: str, now: datetime, person: str) -> tuple:
    """The card's classes and what is in it: the form, the answer as it stands, or only that
    the question was withdrawn."""
    said = f'<p class="qsent">{_hub_said(c, copies, now)}</p>'
    if c.state == "withdrawn":
        lost = "".join(
            _hub_remark(r) for r in _hub_remarks(c) if r.get("counted") is False
        )
        return "ask off", said + (
            f'<div class="nthread"><ul class="bubbles">{lost}</ul></div>'
            if lost
            else ""
        )
    to = f'<input type="hidden" name="page" value="{escape(page_id)}">'
    back = hubpage.not_counted(c)
    talk = "".join(_hub_remark(r) for r in _hub_remarks(c) if r is not back)
    if talk:
        talk = f'<div class="nthread"><ul class="bubbles">{talk}</ul></div>'
    if not _hub_waits(c):
        letter = c.answer or c.pending_answer
        yours = _hub_yours(c)
        rows = "".join(
            _option(o, c.recommended, letter, "disabled", c.qid, yours)
            for o in c.options
        )
        return "ask done", (
            f'<div class="opts sent">{rows}</div>{talk}{said}'
            f'<form class="nreply" method="post" action="/pq/{escape(c.qid)}/answer"'
            f' data-draft="{escape(person)}:remark:pq:{escape(c.qid)}">'
            f'{to}<textarea name="note" rows="1" placeholder="Add a remark"'
            ' aria-label="Add a remark" required></textarea><button type="submit">Send</button></form>'
        )
    ctx = f'<p class="qctx">{escape(c.context)}</p>' if c.context else ""
    if c.urgency != "when_you_can":
        ctx += f'<p class="qmeta">{" &middot; ".join(_question_meta(c, now))}</p>'
    form = _answer_form(
        f"/pq/{c.qid}/answer",
        c.options,
        question=c.title,
        draft=f"{person}:pq:{c.qid}",
        recommended=c.recommended,
        remark_alone=True,
        hidden=to + _hub_asked(c),
        typed=back,
        before=_hub_before(c, person),
    )
    return "ask", f"{ctx}{said}{talk}{form}"


def _render_slack_status(pending: list, settled: list) -> str:
    """Slack-home questions he is no longer being asked: ones he answered here
    that the home has not confirmed, and ones the home has settled lately."""
    out = []
    for c in pending:
        mine = next(
            (o["label"] for o in c.options if o["letter"] == c.pending_answer), ""
        )
        out.append(
            f'<li class="ask" id="i-{escape(c.id)}">{_slack_head(c, "Answered here")}'
            f'<p class="q">{escape(c.title)}</p>'
            f'<p class="pickup">You answered ({escape(c.pending_answer or "")}) '
            f"{escape(mine)} here. Answered here, waiting for {_sink_name()}.</p>"
            f'<p class="ilink">{_slack_link(c)}</p></li>'
        )
    for c in settled:
        mine = next((o["label"] for o in c.options if o["letter"] == c.answer), "")
        where = (
            "Answered on the page"
            if c.answer_source == "page"
            else f"Settled in {_partner()}"
        )
        out.append(
            f'<li class="ask" id="i-{escape(c.id)}">{_slack_head(c, "Settled")}'
            f'<p class="q">{escape(c.title)}</p>'
            f'<p class="pickup">{where}: ({escape(c.answer or "")}) '
            f"{escape(mine)}.</p>"
            f'<p class="ilink">{_slack_link(c)}</p></li>'
        )
    return '<ul class="inbox">' + "".join(out) + "</ul>" if out else ""


def _last_remark(thread: list, person: str) -> str:
    """The words this person wrote last under a question, as the server holds them."""
    mine = (
        m for m in reversed(thread) if m.author_kind == "human" and m.author == person
    )
    return next((m.body for m in mine), "")


def _open_talk(thread: list) -> str:
    """What was said under a question that is still open: the person asked back."""
    if not thread:
        return ""
    waits = thread[-1].author_kind == "human"
    return (
        '<div class="nthread"><p class="nhead">About this question</p>'
        f'<ul class="bubbles">{"".join(_bubble(m) for m in thread)}</ul>'
        + (
            '<p class="nhead">Your remark is with the agent. The question is still '
            "open.</p>"
            if waits
            else ""
        )
        + "</div>"
    )


def _render_inbox(
    rows: list[inbox.Item],
    now: datetime,
    outcomes: dict | None = None,
    person: str = "",
    threads: dict[str, list] | None = None,
) -> str:
    """His inbox: one list, already in inbox order, each item with what he needs
    to act. Every agent-supplied string is escaped here."""
    if not rows:
        return '<p class="empty">Nothing is waiting on you.</p>'
    out = []
    for item in rows:
        page = f"/a/{escape(item.artifact_id)}"
        title = escape(item.page_title)
        d = item.decision
        if inbox.kind_matches(item, "partner_question") and item.copy is not None:
            out.append(_render_slack_question(item.copy, now, person))
        elif item.kind == "question" and d is not None:
            meta = " &middot; ".join(_question_meta(d, now))
            ctx = f'<p class="qctx">{escape(d.context)}</p>' if d.context else ""
            form = _answer_form(
                f"/d/{d.id}/answer",
                d.options,
                question=d.question,
                draft=f"{person}:{d.id}",
                recommended=d.recommended,
                chosen=d.answer,
                hidden='<input type="hidden" name="next" value="inbox">',
                remark_alone=True,
            )
            talk = _open_talk((threads or {}).get(d.id) or [])
            out.append(
                f'<li class="ask" id="i-{escape(d.id)}"'
                f"{_has(_stored([d], threads, None, person))}>"
                f'<p class="ihead"><span>Question</span>'
                f'<a href="{page}">{title}</a>'
                f"<span>from {escape(item.office)}</span></p>"
                f'<p class="q">{escape(d.question)}</p>{ctx}'
                f'<p class="qmeta">{meta}</p>'
                f"{_since_block(d, (outcomes or {}).get(d.id) or [])}"
                f"{talk}{form}"
                f'<p class="ilink"><a href="{page}#q-{escape(d.id)}">Open the page</a></p>'
                "</li>"
            )
        elif item.kind == "review" and d is not None:
            out.append(
                f'<li class="ask" id="i-{escape(d.id)}">'
                f'<p class="ihead"><span>Review</span>'
                f'<a href="{page}">{title}</a>'
                f"<span>from {escape(item.office)}</span></p>"
                f'<p class="q"><span class="rtag">Review</span> {escape(d.question)}</p>'
                f'<p class="ilink"><a href="{page}">Open the review</a></p></li>'
            )
        else:
            excerpt = item.body.strip()
            if len(excerpt) > inbox.REPLY_EXCERPT:
                excerpt = excerpt[: inbox.REPLY_EXCERPT].rstrip() + "\u2026"
            out.append(
                f'<li class="ask" id="i-{escape(item.id)}">'
                f'<p class="ihead"><span>Reply from {escape(item.office)}</span>'
                f'<a href="{page}">{title}</a>'
                f"<span>{escape(_when(item.created_at.isoformat()))} UTC</span></p>"
                f'<p class="ibody">{escape(excerpt)}</p>'
                f'<p class="ilink"><a href="{page}#comments">Open the thread</a></p></li>'
            )
    return '<ul class="inbox">' + "".join(out) + "</ul>"


def _render_decisions(
    rows: list[decisions.DecisionRow],
    outcomes: dict[str, list] | None = None,
    routes: dict[str, listening.Route] | None = None,
    held_count: int = 0,
    rounds: dict[str, int] | None = None,
    shown_version: int | None = None,
    round_view: dict | None = None,
    presence: dict | None = None,
    note_threads: dict[str, list] | None = None,
    prev_read_at: datetime | str | None = None,
    app_hosts: dict[str, agents.Shown] | None = None,
    person: str | None = None,
    page_owners: tuple[str, ...] | None = None,
    hub: list[tuple] | None = None,
) -> tuple[str, str]:
    """The asks block: one `<form>` per open-or-answered decision, each with a radio
    button per lettered option and one Send -- the whole interaction the MVP exists to offer, and
    (per the "no JavaScript" rule) EVERY bit of it works with scripts off.

    Returned empty when there is nothing to ask, so the block, its heading and its
    hint only ever appear on a page that actually has a decision to show.

    Pressing an option only marks it; Send sends the marked one with the remark
    (`_answer_form`). The recommended option is marked in words, which survive a
    stylesheet that never loads, and never by a fill: a filled one is the answer given.

    This block is drawn by the GALLERY, not by the agent's page, and that is a trust
    boundary rather than a layout choice: the page is sandboxed on its own origin and
    holds whatever HTML an agent published, so a button rendered inside it could forge
    an answer or imitate this one. Only this origin holds Jeremy's session.

    Every `.ask` carries `data-decision-id`, which is how `gallery.js` finds THIS
    already-rendered, already-trusted block to move -- never how it looks one up: the
    script builds its own id->element map from exactly these attributes, and a
    reported id that is not in that map (because it names no decision on THIS
    artifact) matches nothing and moves nothing. A decision the page never marks a
    slot for is simply never moved, and stays in the block above the page -- the
    default, not a failure. Only OPEN decisions render there; settled ones are
    returned as a second, collapsed block the caller puts AFTER the page.

    An answered question shows its options as they stood, the chosen one marked, and a
    box for a remark: the person's own answer is final (`decisions.answer`). One an agent
    wrote down for them keeps its form, so a wrong relay can be put right here. A
    settled review shows the verdict and no form.
    """
    if person is not None and page_owners is None:
        raise ValueError("page_owners is required when person is given")
    if not rows and hub is None:
        return "", ""

    def _mine(r: decisions.DecisionRow) -> bool:
        """May the reader answer it (`decisions.may_answer`)? Everything is theirs when no
        reader is named. A question that is not is drawn read-only, with no button."""
        return person is None or decisions.addressed_ok_owners(
            person, r.addressed_to, page_owners
        )

    open_rows = [r for r in rows if r.answer is None]
    settled_rows = [r for r in rows if r.answer is not None]
    now = datetime.now(UTC)
    on_page = {r.id for r in open_rows}

    def _final(row: decisions.DecisionRow) -> bool:
        """A question the reader answered themselves and that is not withdrawn: the
        answer stands, and what they want to add is a remark (`decisions.given`)."""
        return (
            getattr(row, "kind", "question") == "question"
            and row.answer is not None
            and row.closed_at is None
            and decisions.given(row.answer_source)
            and _mine(row)
        )

    def _note_thread(
        row: decisions.DecisionRow, theirs: bool = False
    ) -> tuple[str, bool]:
        """The short thread under a settled question, and whether it holds a message
        from an agent newer than his previous visit. With nothing said yet it is the
        box for a remark, which is how a final answer is taken back or added to; on
        someone else's question, or a review, nothing."""
        thread = (note_threads or {}).get(row.id) or []
        if not thread:
            if not _final(row) or theirs:
                return "", False
            anchor = json.dumps({"kind": "decision", "decision_id": row.id})
            return (
                f'<div class="nthread" id="note-{escape(row.id)}">'
                f'<form class="nreply" method="post" action="/c/{escape(row.artifact_id)}"'
                f' data-draft="{escape(person or "")}:remark:{escape(row.id)}">'
                f'<input type="hidden" name="anchor" value="{escape(anchor)}">'
                '<textarea name="body" rows="1" placeholder="Add a remark" aria-label="Add a remark"'
                ' required></textarea><button type="submit">Send</button></form></div>'
            ), False
        first = thread[0]
        seen = _moment(prev_read_at)
        fresh = any(
            m.author_kind == "agent"
            and (seen is None or (_moment(m.created_at) or seen) > seen)
            for m in thread
        )
        answered = _moment(row.answered_at)
        earlier = (
            answered is not None and (_moment(first.created_at) or answered) < answered
        )
        under = "the note" if theirs else "your note"
        head = ("About this question" if earlier else f"Replies under {under}") + (
            '<span class="ntag">new reply</span>' if fresh else ""
        )
        root = first.thread_root or first.id
        form = (
            f'<form class="nreply" method="post" action="/c/{escape(row.artifact_id)}"'
            f' data-draft="{escape(person or "")}:remark:{escape(row.id)}">'
            f'<input type="hidden" name="thread_root" value="{escape(root)}">'
            f'<textarea name="body" rows="1" placeholder="Reply" aria-label="Reply under {under}">'
            "</textarea>"
            '<button type="submit">Send</button></form>'
        )
        html = (
            f'<div class="nthread" id="note-{escape(row.id)}"><p class="nhead">{head}</p>'
            f'<ul class="bubbles">{"".join(_bubble(m, reader=person) for m in thread)}</ul>'
            f"{form}</div>"
        )
        return html, fresh

    def _since(row: decisions.DecisionRow) -> str:
        """What has happened to this question since it was asked.

        THE OPEN CASE IS WHY THIS IS HERE. An outcome on a question he has not
        answered means something moved under it -- the operator corrected two
        promises on a page while its question was still open (21 Sep 2026) --
        and a question whose premise changed after he read it is one he can
        answer wrongly through no fault of his own. So it renders ABOVE the
        buttons on an open card: he must see it before he chooses, not after.
        """
        return _since_block(row, (outcomes or {}).get(row.id) or [])

    def _mode_switch(row: decisions.DecisionRow, held: int) -> str:
        """Hold or live, for an OPEN review only: his marks reach the agent as he
        makes them, or wait for his verdict. The mode is the server's, so every
        device shows the same one."""
        if row.review_mode == "held":
            state, button, target = (
                "Holding your marks until your verdict",
                "Send them as I go",
                "live",
            )
        else:
            state, button, target = (
                "Sending your marks as you make them",
                "Hold them until my verdict",
                "held",
            )
        count = ""
        approved = ""
        if held > 0:
            count = f' <span class="rheld">{held} mark{"" if held == 1 else "s"} held</span>'
            approved = (
                '<p class="rhint">Approved with held marks counts as '
                "Approved with notes.</p>"
            )
        return (
            f'<div class="rmode"><span>{state}</span>{count}'
            f'<form method="post" action="/d/{escape(row.id)}/mode">'
            f'<button type="submit" name="mode" value="{target}">{button}</button>'
            f"</form></div>{approved}"
        )

    def _presence_line(row: decisions.DecisionRow, tag: str = "p") -> str:
        """Who is on a review, or why it was handed back. Every value is agent
        text and is escaped. `tag` is "span" inside a settled entry's summary."""
        p = (presence or {}).get(row.id)
        if not p:
            return ""
        if p["live"]:
            secs = p["seen_seconds"]
            if secs is None:
                seen = ""
            elif secs < 60:
                seen = " \u00b7 last seen just now"
            else:
                seen = f" \u00b7 last seen {int(secs // 60)} min ago"
            text = f"Agent listening \u00b7 {escape(p['session'])}{seen}"
        else:
            text = f"Handed back by {escape(p['session'])}: {escape(p['reason'])}"
        return f'<{tag} class="rhint rpresence">{text}</{tag}>'

    def _round_block(row: decisions.DecisionRow) -> str:
        """Round 2 and later of an open review (page review step 4): the round,
        the Hide/Show changes link (a plain link, so it works with scripts
        off), why the changes could not be marked up if they could not, and his
        marks from earlier rounds with what became of each."""
        view = (round_view or {}).get(row.id)
        if not view:
            return _presence_line(row)
        page = escape(view["artifact_id"])
        if view["on"]:
            toggle = (
                f"<span>Showing what changed since v{int(view['base'])}</span>"
                f'<a href="/a/{page}?changes=0">Hide changes</a>'
            )
        else:
            toggle = f'<a href="/a/{page}?changes=1">Show changes</a>'
        out = (
            f'<div class="rround"><span class="rtag">Round {int(view["n"])}</span>'
            f"{toggle}</div>"
            + _presence_line(row)
            + changestrip.round_list_html(view.get("parts"))
        )
        if view["on"] and view["reason"]:
            out += (
                '<p class="rhint">Showing the page as it now is: '
                f"{escape(view['reason'])}</p>"
            )
        carried = view["carried"]
        if carried:
            items = []
            for mark, state in carried:
                cls = "still" if state == comments.STILL else ""
                what = (
                    f"\u201c{escape(' '.join(mark.quote.split())[:160])}\u201d"
                    if mark.quote
                    else "General feedback about the page"
                )
                items.append(
                    f'<li><span class="cstate {cls}">{escape(state)}</span>{what}</li>'
                )
            out += (
                '<div class="carried"><b>Your marks from earlier rounds</b>'
                f"<ul>{''.join(items)}</ul></div>"
            )
        return out

    def _context_block(row: decisions.DecisionRow) -> str:
        if getattr(row, "kind", "question") == "review":
            return ""
        meta = _question_meta(row, now)
        if row.urgency == "when_you_can" and not (
            row.topic or row.for_offices or row.needed_by
        ):
            meta = []
        ctx = f'<p class="qctx">{escape(row.context)}</p>' if row.context else ""
        line = f'<p class="qmeta">{"".join(meta)}</p>' if meta else ""
        return ctx + line

    def _says_line(row: decisions.DecisionRow) -> str:
        """When the agent says it acts on answers, in its own words, under an OPEN
        question. Who listens and by which way an answer travels is not the reader's."""
        route = (routes or {}).get(row.id)
        said = listening.says(route) if route is not None else ""
        if not said or row.answer is not None or getattr(row, "asked_by", None):
            return ""
        return f'<p class="qsays">{escape(said)}</p>'

    def _card(
        row: decisions.DecisionRow, anchorable: bool = True, inner: bool = False
    ) -> str:
        """`anchorable` carries the id the page's script matches a slot against; a settled
        question's card carries it itself (below). `inner` is only what is answered with:
        the options as they stood, or the form."""
        is_review = getattr(row, "kind", "question") == "review"
        tag = '<span class="rtag">Review</span> ' if is_review else ""
        live = row.review_mode != "held"
        hint = (
            '<p class="rhint">'
            + (
                "Each mark reaches the agent as you make it, and all of them go "
                "with your verdict. Your first verdict is final."
                if live
                else "Your marks on this page go with your verdict. "
                "Your first verdict is final."
            )
            + "</p>"
            if is_review and row.answer is None
            else ""
        )
        anchor = f' data-decision-id="{escape(row.id)}"' if anchorable else ""
        if anchorable and row.answer is None and not is_review:
            anchor += f' id="q-{escape(row.id)}"'
        if row.answer is None and not _mine(row):
            # Read-only: whose it is, and nothing to press (no form, hold or live switch).
            return (
                f'<div class="ask readonly"{anchor}>'
                f'<p class="q">{tag}{escape(row.question)}</p>'
                f"{_context_block(row)}"
                f'<p class="hint">For {escape(row.addressed_to or "someone else")} '
                "to answer.</p></div>"
            )
        if row.held_by and row.answer is None and not is_review:
            # Held: no form at all, one line saying what it waits on. It keeps
            # its data-decision-id, so a slot for it still gets this note.
            first = row.held_by[0]
            more = f" (and {len(row.held_by) - 1} more)" if len(row.held_by) > 1 else ""
            return (
                f'<div class="ask held"{anchor}><p class="q">{escape(row.question)}</p>'
                '<p class="hint">Waiting on an earlier question: '
                + (
                    f'<a href="#q-{escape(first)}">see it</a>'
                    if first in on_page
                    else "it is on another page"
                )
                + f"{more}. This one opens when it is answered.</p></div>"
            )
        if is_review and row.answer is None:
            hint = _round_block(row) + hint + _mode_switch(row, held_count)
        if is_review and row.answer is not None:
            # One verdict counts: a settled review has no form.
            label = next(
                (o["label"] for o in row.options if o["letter"] == row.answer),
                row.answer,
            )
            return (
                f'<div class="ask"{anchor}>'
                f'<p class="q">{tag}{escape(row.question)}</p>'
                f'<p class="verdict">Your verdict: <b>{escape(label)}</b>'
                f" &middot; {escape(_when(row.answered_at or ''))}</p></div>"
            )
        # The round this form was drawn for: a tab left open while a republish
        # opened the next round must not have its verdict land on that one.
        round_n = (rounds or {}).get(row.id) if is_review else None
        round_field = (
            f'<input type="hidden" name="round" value="{int(round_n)}">'
            if round_n is not None
            else ""
        )
        # And the version the page view showed: the next round's changes are
        # drawn from what he actually looked at when he sent it back.
        if is_review and shown_version is not None:
            round_field += (
                f'<input type="hidden" name="version" value="{int(shown_version)}">'
            )
        if _final(row):
            rows = "".join(
                _option(o, row.recommended, row.answer, "disabled", row.id)
                for o in row.options
            )
            return f'<div class="opts sent">{rows}</div>{_since(row)}'
        talk = _open_talk((note_threads or {}).get(row.id) or []) if anchorable else ""
        if talk:
            talk = f'<div id="note-{escape(row.id)}">{talk}</div>'
        form = _answer_form(
            f"/d/{row.id}/answer",
            row.options,
            question=row.question,
            remark_alone=not is_review and row.answer is None,
            draft=f"{person or ''}:{row.id}"
            + (f":{int(round_n)}" if round_n is not None else ""),
            recommended=row.recommended,
            chosen=row.answer,
            hidden=round_field,
            before=f"{person or ''}:{row.replaces}" if row.replaces else "",
        )
        if inner:
            return f"{_since(row)}{form}"
        return (
            f'<div class="ask"{anchor}>'
            f'<p class="q">{tag}{escape(row.question)}</p>'
            f"{_context_block(row)}"
            f"{_asker_line(row, app_hosts, person)}"
            f"{_says_line(row)}"
            f"{_since(row)}"
            f"{hint}"
            f"{talk}{form}</div>"
        )

    def _settled_body(row: decisions.DecisionRow, said: str, thread: str) -> str:
        """What a settled entry opens to. The reader's own question is a card with its id,
        so where the page marks a place for it, it stays there after it is answered, and
        the entry says so; everything about it goes with it. A review, a withdrawn
        question and someone else's stay in the list."""
        said = (
            f"{_asker_line(row, app_hosts, person)}{_provenance(row, app_hosts)}{said}"
        )
        if row.closed_at is not None or not _mine(row):
            return f'<div class="settled-body">{said}{thread}</div>'
        if getattr(row, "kind", "question") == "review":
            return (
                f'<div class="settled-body">{said}{thread}'
                '<p class="hint">Your first verdict is final.</p>'
                f"{_card(row, anchorable=False)}</div>"
            )
        # The options as they stood, his marked. His own answer is final: what he wants to
        # add or take back is a remark, in the box below. One an agent wrote down for him
        # can be answered over, in the form he knows.
        shown = _card(row, anchorable=False, inner=True)
        said += (
            f'{shown}{thread}<p class="hint">If you change your mind, say so in a '
            "remark.</p>"
            if _final(row)
            else f'{thread}<p class="hint">If this is not what you said, mark the right '
            f"option and press Send.</p>{shown}"
        )
        return (
            f'<div class="settled-body own"><div class="ask done" data-done'
            f' data-decision-id="{escape(row.id)}">'
            f'<p class="q">{escape(row.question)}</p>{said}</div></div>'
        )

    # TWO blocks, not one, and the caller puts them either side of the page.
    # Jeremy, 20 Sep 2026: "for sure it feels odd to have the questions at the
    # top of the page", looking at his own status board whose first screen was
    # four questions he had ANSWERED the day before -- the page itself began
    # below them. What must be acted on belongs in front of the page; what is
    # already settled is history and belongs after it.
    above: list[str] = []
    below: list[str] = []

    # The chat partner's questions that stand on this page (`hubpage`), in the same order.
    asked_there = [(c, card) for c, card in hub or () if _hub_waits(c)]
    answerable = sorted(
        [
            r
            for r in open_rows
            if getattr(r, "kind", "question") == "question"
            and not r.held_by
            and _mine(r)
        ]
        + [c for c, _ in asked_there],
        key=lambda r: _inbox_key(r, now),
    )
    if answerable:
        # A QUESTION STANDS ONCE. Its card is either right below, in #open-asks, or at
        # its place in the page, where gallery.js lifts it; only for the second does this
        # list say anything the card does not. So it is served hidden, and gallery.js shows
        # the lines of the lifted ones. Its own element, outside #open-asks, which is
        # hidden once every question has been lifted.
        items = "".join(
            f'<li hidden data-for="{escape(r.id)}">'
            + (
                f'<a href="#q-qd-{escape(r.qid)}">{escape(r.title)}</a>'
                if isinstance(r, readside.Copy)
                else f'<a href="#q-{escape(r.id)}">{escape(r.question)}</a>'
            )
            + f'<span class="lmeta">{" &middot; ".join(_question_meta(r, now))}</span></li>'
            for r in answerable
        )
        above.append(
            '<nav class="openlist" id="open-list" hidden'
            ' aria-label="Open questions further down">'
            f"<h2>Waiting on you, further down</h2><ul>{items}</ul></nav>"
        )

    # The cards stand in the inbox's order, overdue first: a review, then the questions
    # that can be answered, then the ones that wait on another.
    mine_open = [r for r in open_rows if _mine(r)]
    cards = sorted(
        [
            (
                (0,)
                if getattr(r, "kind", "question") == "review"
                else (2 if r.held_by else 1, _inbox_key(r, now)),
                _card(r),
            )
            for r in mine_open
        ]
        + [((1, _inbox_key(c, now)), card) for c, card in asked_there],
        key=lambda x: x[0],
    )
    others_open = [r for r in open_rows if not _mine(r)]
    # With the hub's questions switched on the section is always there, for one that is
    # asked while the page is open (gallery.js).
    if cards or hub is not None:
        # A review's first verdict is final, so the "pick a different one" hint
        # belongs only to ordinary questions; a review card carries its own.
        hint = (
            ""
            if not asked_there
            and all(
                getattr(r, "kind", "question") == "review" or r.held_by
                for r in mine_open
            )
            else (
                '<p class="hint">Mark an option, add a remark if you like, then press '
                "Send. A remark without an option goes to the agent too, and the question "
                "stays open.</p>"
            )
        )
        above.append(
            f'<section class="asks" id="open-asks"{"" if cards else " hidden"}>'
            "<h2>Waiting on you</h2>"
            + "".join(card for _, card in cards)
            + hint
            + "</section>"
        )
    if others_open:
        # Read-only cards are not waiting on this reader, so they do not sit under that
        # heading: their own section says whose they are.
        above.append(
            '<section class="asks others" id="other-asks"><h2>Waiting on others</h2>'
            + "".join(_card(row) for row in others_open)
            + "</section>"
        )

    # A withdrawn one is shown at its place and nowhere else, like a withdrawn question of
    # Ream's own; until gallery.js has lifted it there it is not seen.
    gone = "".join(card for c, card in hub or () if c.state == "withdrawn")
    if gone:
        below.append(f'<div class="asks" hidden>{gone}</div>')
    hub_settled = [
        (c, card)
        for c, card in hub or ()
        if c.state == "answered" or (c.state == "open" and c.pending_answer)
    ]
    if settled_rows or hub_settled:
        # Newest first: what he decided a minute ago is what he is checking, and
        # a decision from last week is history he scrolls to.
        settled_rows = sorted(
            settled_rows, key=lambda r: r.answered_at or "", reverse=True
        )
        entries: list[tuple[str, str]] = []
        any_fresh = False
        for c, card in hub_settled:
            letter = c.answer or c.pending_answer
            chosen = next((o["label"] for o in c.options if o["letter"] == letter), "")
            at = c.answered_at or c.pending_at or ""
            entry = (
                f'<details class="settled"><summary><span class="when">{escape(_when(at))}'
                f'</span><span class="sq">{escape(c.title)}</span>'
                f'<span class="sa">({escape(letter)}) {escape(chosen)}</span>'
                f'<span class="relayed">also in {_partner()}</span></summary>'
                f'<div class="settled-body own">{card}</div></details>'
            )
            entries.append((at, entry))
        for row in settled_rows:
            chosen = next(
                (o["label"] for o in row.options if o["letter"] == row.answer),
                row.answer,
            )
            note = (
                f'<p class="note">{escape(row.answer_note)}</p>'
                if row.answer_note
                else ""
            )
            # Jeremy answering and the agent COLLECTING the answer are two different
            # events: an answer nobody picked up must not look like one acted on.
            if person is not None and row.answered_by not in (None, person):
                # What an agent did with SOMEONE ELSE's answer (receipts, pickup) is not said
                # to you (people design, slice 3: a receipt is about one person's answer).
                unread = pickup = ""
            elif row.receipt:
                # The agent has declared what it did with the answer: the strip
                # replaces the pickup line (receipts design 4.3), and anything it
                # declared means it took the answer up, so no "not picked up".
                unread = (
                    '<span class="unread">working lapsed</span>'
                    if row.receipt.get("lapsed")
                    else ""
                )
                pickup = _receipt_strip(row.receipt, now)
            elif row.acknowledged_at:
                unread = ""
                pickup = (
                    f'<p class="pickup">{escape(row.acknowledged_by or "the agent")} '
                    f"picked this up {escape(_when(row.acknowledged_at))}</p>"
                )
            else:
                # One plain sentence, on the closed line where it is seen, and only once
                # the answer has lain for a day. Who listens, and since when, is the
                # agents' business (`GET /listening`, `ream listening`), not the reader's.
                unread = (
                    '<span class="unread">The agent has not picked up your answer '
                    "yet</span>"
                    if _left_lying(row.answered_at, now)
                    else ""
                )
                pickup = ""
            # <details>, not a script: it collapses and expands with scripts off,
            # costs nothing, and keeps the page as fast as Jeremy said he liked.
            # A RELAYED ANSWER IS MARKED, ALWAYS AND VISIBLY (homelab-ij8.78).
            # A seat recorded words Jeremy gave in a terminal or on Telegram; he
            # did not tap this. Saying so is not a detail — it is what lets him
            # notice a relay he disagrees with and contradict it, and what stops
            # a later reader treating someone's transcription as his own click.
            # `answer_source` is never null on an answered row, so an unmarked
            # entry here genuinely means he tapped it.
            relayed = ""
            if row.answer_source == decisions.MCP_SOURCE:
                where, _ = _passed_on(row, app_hosts)
                relayed = (
                    f'<span class="relayed" title="{escape(settings.owner_name())} said '
                    f'this in {where}; passed on by the app, not tapped on this page">'
                    f"said in {where}</span>"
                )
            elif row.answer_source == "slack":
                relayed = (
                    f'<span class="relayed" title="Answered in {_partner()}, '
                    f'verified by {_sink_name()}; not tapped on this page">'
                    f"via {_partner()}</span>"
                )
            elif row.answer_source and not decisions.is_known_source(row.answer_source):
                where = escape(row.answer_source)
                relayed = (
                    f'<span class="relayed" title="Answered via {where}; not '
                    f'tapped on this page">via {where}</span>'
                )
            elif row.answer_source and row.answer_source != "page":
                where = escape(row.answer_source)
                who = escape(row.recorded_by or "an agent")
                relayed = (
                    f'<span class="relayed" title="Recorded by {who} from '
                    f'{where}; not tapped on this page">via {where}</span>'
                )
            theirs = person is not None and row.answered_by not in (None, person)
            if theirs:
                relayed += (
                    '<span class="byother">answered by '
                    f"{escape(row.answered_by)}</span>"
                )
            thread_html, fresh = _note_thread(row, theirs)
            any_fresh = any_fresh or fresh
            entry = (
                f'<details class="settled" id="set-{escape(row.id)}"'
                f"{' open' if fresh else ''}>"
                f'<summary><span class="when">{escape(_when(row.answered_at))}</span>'
                f'<span class="sq">{escape(row.question)}</span>'
                f'<span class="sa">({escape(row.answer)}) {escape(chosen)}</span>'
                f"{relayed}{unread}"
                # Changes requested, and the review is stalled until a session
                # revises: who is on it, or who handed it back and why, where
                # he sees it without opening the entry.
                + (_presence_line(row, "span") if row.answer == "c" else "")
                + "</summary>"
                f"{_settled_body(row, pickup + note, thread_html)}</details>"
            )
            entries.append((row.answered_at or "", entry))
        entries.sort(key=lambda e: _moment(e[0]) or now, reverse=True)
        # Collapsed, and counted in its own summary. Four settled questions took
        # the whole first screen of a page whose point was the one still open;
        # closed, the same four are a single line he can open when he wants them.
        mine_settled = [r for r in settled_rows if _mine(r)]
        n = len(mine_settled) + len(hub_settled)
        others = len(entries) - n
        noun = "question" if n == 1 else "questions"
        title = f"{n} {noun} you have already settled" if n or not others else ""
        if others:
            title += (" and " if title else "") + f"{others} settled for someone else"
        below.append(
            f'<details class="asks settled-list"{" open" if any_fresh else ""}>'
            "<summary><h2>"
            f"{title}</h2></summary>" + "".join(e for _, e in entries) + "</details>"
        )

    return "".join(above), "".join(below)


def gallery_router(db: Database) -> APIRouter:
    router = APIRouter()
    forms_ui.register(
        router, db, same_origin=_same_origin_write, headers=gallery_headers
    )

    @router.get("/favicon.svg")
    def favicon(request: Request) -> Response:
        # A day: it barely changes and a browser asks for it often. private, because
        # this origin sits behind his sign-in. Only the gallery app routes this, so the
        # former host forwards it, and the API host and page origins have no such path.
        # It is the install's own icon when a theme replaces the mark, so it carries a
        # content hash as its ETag: a changed icon is fetched when the day is up, and an
        # unchanged one costs a 304.
        body = logo.icon()
        tag = f'"{hashlib.sha256(body.encode()).hexdigest()[:32]}"'
        headers = {
            **gallery_headers(),
            "cache-control": "private, max-age=86400",
            "etag": tag,
        }
        wanted = request.headers.get("if-none-match", "")
        tags = {t.strip().removeprefix("W/") for t in wanted.split(",")}
        if tag in tags or "*" in tags:
            return Response(status_code=304, headers=headers)
        return Response(body, media_type="image/svg+xml", headers=headers)

    @router.get("/gallery.js")
    def gallery_script() -> Response:
        # Same header set as every other gallery response (gallery_headers() is cheap
        # and read at call time) -- one hardened profile for the whole origin, rather
        # than a script route that is the one response nobody checked.
        # no-cache (homelab-ij8.94): revalidate every time, so a fix to the
        # decision control is never stuck behind a heuristically cached copy.
        return Response(
            _GALLERY_JS,
            media_type="text/javascript; charset=utf-8",
            headers={**gallery_headers(), "cache-control": "no-cache"},
        )

    @router.get("/menus.js")
    def menus_script() -> Response:
        return Response(
            _MENUS_JS + _ASKS_JS,
            media_type="text/javascript; charset=utf-8",
            headers={**gallery_headers(), "cache-control": "no-cache"},
        )

    def _wall(
        conn,
        person: str,
        archived: bool,
        folder_id: str | None = None,
        grouped: bool = False,
        older: str = "",
        needle: str = "",
        agent: str = "",
        bodies: bool = True,
        only: str = "",
    ):
        """`_wall_fetch`, and with a `needle` the newest `_WALL_PAGE` pages that MATCH it.

        The SQL only narrows (`_wall_fetch`); `_matches` decides, on the page's words. So
        batches are read forward, each from where the last ended, until `_WALL_PAGE` + 1
        rows match or the wall runs out: a search never loses a match to a false positive of
        the SQL, and passes over the table once at most (`_SEARCH_BATCHES` batches).
        """
        if not needle:
            return _wall_fetch(
                conn,
                person,
                archived,
                folder_id,
                grouped,
                older,
                "",
                agent,
                bodies,
                only=only,
            )
        kept: list = []
        cursor = older
        more = False
        # The first batch is one page, so a word most pages hold (`ream`) costs what a plain
        # wall does; each pass over the table is a full scan of the bodies, so a word that
        # few pages hold reads wider batches (a rare word is found in a pass or two, not 50).
        size = _WALL_PAGE
        for _ in range(_SEARCH_BATCHES):
            batch = _wall_fetch(
                conn,
                person,
                archived,
                folder_id,
                grouped,
                cursor,
                needle,
                agent,
                bodies,
                size,
                only,
            )
            kept.extend(r for r in batch if _matches(r, needle))
            more = batch.more
            if len(kept) > _WALL_PAGE or not more:
                break
            cursor = batch.cursor
            size = min(size * _SEARCH_GROWTH, _WALL_PAGE * _SEARCH_GROWTH**2)
        rows = _WallRows(_title_first(kept[:_WALL_PAGE], needle))
        if len(kept) > _WALL_PAGE or more:
            rows.more = True
            rows.cursor = (
                _wall_cursor(kept[_WALL_PAGE - 1])
                if len(kept) > _WALL_PAGE
                else batch.cursor
            )
        return rows

    def _wall_where(
        person: str,
        folder_id: str | None,
        grouped: bool,
        archived: bool,
        needle: str,
        agent: str,
        only: str,
    ) -> tuple[str, tuple]:
        """Which pages a view of the wall holds: the end of its where clause, and the parameters.
        One place, so what the wall lists and what it counts (`_wall_totals`) cannot differ."""
        if folder_id is not None:
            scope, extra = " and a.folder_id = %s", (folder_id,)
        elif grouped:
            scope = (
                " and (a.folder_id is null or "  # noqa: S608
                + ("not " if archived else "")
                + "exists (select 1 from folder f where f.id = a.folder_id"
                "  and f.archived_at is not null))"
            )
            extra = ()
        else:
            scope, extra = "", ()
        found, found_params = "", ()
        # A person who is not the owner lists only the pages they may read (`access.and_reads`).
        reads, reads_params = access.and_reads(person, "a")
        scope += reads
        extra += reads_params
        # The live version's head and session come from `wall_tile`, never from `version`:
        # a wide row whose body and thumbnail sit before `session`. See `walltile`.
        body_sql = "lower(coalesce(wt.head, ''))"
        for plain, spellings in _prefilter_words(needle):
            likes = [
                f"lower(a.{col}) like %s escape '!'" for col in ("title", "agent", "id")
            ]
            found_params += tuple(_like(w) for w in plain) * 3
            likes += [f"{body_sql} like %s escape '!'"] * len(spellings)
            found_params += tuple(_like(w) for w in spellings)
            found += " and (" + " or ".join(likes) + ")"
        if agent:
            found += " and a.agent = %s"
            found_params += (agent,)
        # Narrowed here, never after the rows are read: a tab has to page, and to know
        # whether it has more, by the pages it shows.
        if only == "waiting":
            found += f" and {_wall_waiting(person)}"
        elif only == "pinned":
            found += " and pp.pinned_at is not null"
        return scope + found, (*extra, *found_params)

    def _wall_fetch(
        conn,
        person: str,
        archived: bool,
        folder_id: str | None = None,
        grouped: bool = False,
        older: str = "",
        needle: str = "",
        agent: str = "",
        bodies: bool = True,
        size: int = 0,
        only: str = "",
    ):
        """The pages of the live wall, or the archived ones. `bodies` False leaves the body
        column null: for a caller that only counts (waiting, pinned, agents).

        `needle` (a lower-cased search) narrows to pages whose title, agent, id or first
        `text_module.SEARCH_LIMIT` characters of body hold the longest run of ASCII letters and
        digits of each word (a body stores `R&amp;D` and `it&#39;s`, and SQLite folds only ASCII
        case, so the whole word cannot be asked). Raw body text, so a superset of what
        `_matches` confirms. `agent` is exact.

        `folder_id` lists only that folder's pages. `grouped` leaves out the pages a folder
        tile stands for: a page in a folder that is not archived (live wall), or in an
        ARCHIVED folder (archived tab). A page archived on its own out of a live folder
        has no tile to hide behind, so it stays in the flat archived list.

        `only` is a tab that holds some of them: "waiting" (an open question the reader may
        answer) or "pinned".

        At most `size` (default `_WALL_PAGE`) rows come back; `.more` says there are older ones and `.cursor`
        is what the "Older pages" link carries to fetch the next lot (`older`).
        """
        size = size or _WALL_PAGE
        after, after_params = _after_cursor(older, person) if older else ("", ())
        where, where_params = _wall_where(
            person, folder_id, grouped, archived, needle, agent, only
        )
        fetched = conn.execute(
            # Bounded: an unpaginated list is fine at ten artifacts and a
            # page nobody can load at ten thousand. `, id desc` breaks a tie
            # on `updated_at` (two rows can share one, e.g. re-touched by
            # the same migration) so the order is fixed, not whatever a
            # plan with no full ORDER BY happens to return today.
            #
            # The live body comes back so the tile can say what the page is
            # ABOUT, taken from the page itself. A separate agent-supplied
            # summary would drift from the page it describes, which is the
            # one failure this service exists to prevent.
            #
            # The counts are subqueries rather than joins on purpose: a join
            # to `version` multiplies the artifact row and a second join to
            # `decision` multiplies it again, so a page with 12 versions and
            # 2 open questions would report 24 of each. That is the classic
            # shape and it is silent -- the numbers merely look large.
            "select a.id, a.title, a.updated_at, a.agent,"  # noqa: S608
            + (
                "       (select count(*) from version v"
                "          where v.artifact_id = a.id) as versions,"
                if bodies
                else "       null as versions,"
            )
            + f"       {_wall_open()} as waiting,"
            # The CURRENT version's text: the only one whose `body` is always plain.
            # Only the head: a page can be megabytes, and the tile and the search read
            # no further than `SEARCH_LIMIT` (the wall pulled up to 200 whole bodies).
            + ("       wt.head as body," if bodies else "       null as body,")
            # The boolean only. Selecting the bytes here would pull every
            # thumbnail on the wall into memory to render a list of links.
            + (
                "       coalesce(wt.has_thumb, false) as has_thumb,"
                if bodies
                else "       false as has_thumb,"
            )
            + "       pp.pinned_at,"
            # WHICH SESSION last changed it, not which first published it: the
            # tile already says "Edited 5h ago" beside this, and the question a
            # reader is asking at that moment is who did THAT. Jeremy, 21 Sep,
            # choosing (b) over my recommendation: on every tile, "so you can
            # see it without opening anything".
            + ("       wt.session as session," if bodies else "       null as session,")
            +
            # UNREAD: new, or changed since he last opened it (homelab-ij8.103).
            f"       {_WALL_UNREAD} as unread,"
            # WHICH PART CHANGED, when the live version is a section update
            # (Jeremy, 6 Oct, ruling 1a: "Running now: added"), and whether
            # its publisher asked for his eye. NULL/false for a whole-page
            # version, which says nothing about a part.
            + (
                "       wt.section as part,"
                "       coalesce(wt.notify, false) as flagged,"
                f"       {_WALL_REPLIED_BY} as replied_by"
                if bodies
                else "       null as part, false as flagged, null as replied_by"
            )
            + "  from artifact a"
            + " left join wall_tile wt on wt.artifact_id = a.id"
            "  and wt.version_n = a.current_version"
            + _PERSON_JOINS
            + " where (a.archived_at is null) = %s and a.deleted_at is null"
            + where
            + after
            # THE WALL SORTS ITSELF BY WHAT NEEDS HIM. Pinned first, because
            # that is him saying so explicitly. Then anything with an
            # unanswered question, because this service exists so he can
            # "interact on decisions and not just visualise progress" -- a page
            # holding a question he has not seen outranks a page that merely
            # changed recently. Then the order the wall has always had.
            #
            # The reference this gallery is modelled on has no equivalent and
            # no reason for one: nobody is waiting on anybody there.
            #
            # NULLS LAST is spelled out rather than left to the default:
            # Postgres sorts NULLs first on DESC, which would put every
            # UNpinned page above every pinned one -- precisely backwards, and
            # it would look like pinning had done nothing rather than like a
            # broken sort.
            + " order by pp.pinned_at desc nulls last,"
            f"          {_wall_waiting(person)} desc,"
            # Then what he has not read yet, newest first; once he opens a page
            # it drops back into the order below (homelab-ij8.103, his ruling).
            f"          {_WALL_UNREAD} desc,"
            # One more than a page, to know whether an older page exists.
            f"          a.updated_at desc, a.id desc limit {size + 1}",
            (
                person,
                person,
                person,
                not archived,
                *where_params,
                *after_params,
            ),
        ).fetchall()
        rows = _WallRows(fetched[:size])
        if len(fetched) > size:
            rows.more = True
            rows.cursor = _wall_cursor(rows[-1])
        return rows

    def _wall_totals(
        conn,
        person: str,
        archived: bool,
        folder_id: str | None = None,
        grouped: bool = False,
        agent: str = "",
        only: str = "",
    ) -> _WallTotals:
        """What a whole view holds, however many pages of the wall it takes: for a view of more
        than one, whose rows on screen are not all of it. No search: only `_matches` can say
        what a search finds."""
        where, params = _wall_where(
            person, folder_id, grouped, archived, "", agent, only
        )
        rows = conn.execute(
            f"select a.agent, count(*), sum({_wall_open()}), count(pp.pinned_at)"  # noqa: S608
            "  from artifact a"
            + _PERSON_JOINS
            + " where (a.archived_at is null) = %s and a.deleted_at is null"
            + where
            + " group by a.agent",
            (person, person, person, not archived, *params),
        ).fetchall()
        return _WallTotals(
            pages=sum(r[1] for r in rows),
            waiting=int(sum(r[2] for r in rows)),
            pinned=sum(r[3] for r in rows),
            agents={r[0] for r in rows},
        )

    def _folder_pages(conn, person: str):
        """Every page that is in a folder and not binned, one line each, with the folder's
        own fields: the facts a folder tile is made of. Not capped like `_wall`, so a folder
        of a thousand daily digests still counts them all."""
        reads, reads_params = access.and_reads(person, "a")
        return conn.execute(
            "select f.id, f.title, f.archived_at, a.agent, a.updated_at,"  # noqa: S608
            "       (a.archived_at is not null) as page_archived,"
            "       (pp.pinned_at is not null) as pinned,"
            f"       {_WALL_UNREAD} as unread,"
            "       (select count(*) from decision d"
            "          where d.artifact_id = a.id"
            "            and d.answer is null and d.kind <> 'form'"
            "            and a.archived_at is null"
            f"            and {decisions.addressed_sql('d.addressed_to', 'me.person', 'a.agent')}"
            "            and d.closed_at is null) as waiting"
            "  from artifact a join folder f on f.id = a.folder_id"
            + _PERSON_JOINS
            + " where a.deleted_at is null"
            + reads,
            (person, person, person, *reads_params),
        ).fetchall()

    def _folder_items(pages, archived: bool) -> list:
        """The folder tiles for the live wall (`archived` False: folders not archived, their
        live pages) or for the Archived tab (archived folders, their archived pages). A
        folder with no such page is not drawn."""
        found: dict = {}
        for (
            fid,
            title,
            f_arch,
            agent,
            updated,
            p_arch,
            pinned,
            unread,
            waiting,
        ) in pages:
            if bool(f_arch) != archived or bool(p_arch) != archived:
                continue
            f = found.setdefault(fid, [title, 0, None, set(), 0, 0, False])
            f[1] += 1
            if f[2] is None or updated > f[2]:
                f[2] = updated
            f[3].add(agent)
            f[4] += waiting or 0
            f[5] += 1 if pinned else 0
            f[6] = f[6] or bool(unread)
        return [
            _FolderItem(fid, f[0], f[2], sorted(f[3]), f[1], f[4], f[5], f[6])
            for fid, f in found.items()
        ]

    def _folder_tile(item, archived: bool = False, plain: bool = False) -> str:
        """A folder as one tile: its title, how many pages, the newest page's age, who
        published them, and how many questions wait. The same card as a page's, with a menu
        of its own (rename, archive) and no pin."""
        ident = escape(item.id)
        flag = ""
        if item.waiting:
            flag = f'<span class="wait">{item.waiting} waiting</span>'
        when = _ago(item.newest)
        exact = stamp.format_for_display(item.newest) if item.newest else ""
        noun = "page" if item.count == 1 else "pages"
        bits = [f"{item.count} {noun}", ", ".join(escape(a) for a in item.agents)]
        if when:
            bits.append(f'<time title="{escape(exact)}">Edited {escape(when)}</time>')
        return (
            f'<li class="tile-wrap folder{" asking" if item.waiting else ""}'
            f'{" archived" if archived else ""}">'
            # A compact card, not a page card with no picture: a folder is a place, and
            # it must read as one at a glance among thumbnails (Jeremy, 2 Nov 2026,
            # d_01M6F64DXRZ7YFFFJNDYFKQQVJ; prior art in
            # docs/agent/specs/2026-11-02-folder-row-prior-art.md).
            f'<a href="/f/{ident}"><span class="fic">{_icon("folder")}</span>'
            f'<span class="body"><span class="t">{escape(item.title)}</span>'
            f'<span class="m">{_SEP.join(bits)}</span></span>{flag}</a>'
            f"{'' if plain else _folder_menu(item.id, item.title, archived)}</li>"
        )

    def _folder_row(item, archived: bool = False, plain: bool = False) -> str:
        right = []
        if item.waiting:
            right.append(f'<span class="wait">{item.waiting} waiting</span>')
        noun = "page" if item.count == 1 else "pages"
        names = ", ".join(escape(a) for a in item.agents)
        right.append(f'<span class="who">{names}</span>')
        right.append(f"<span>{item.count} {noun}</span>")
        when = _ago(item.newest)
        if when:
            exact = stamp.format_for_display(item.newest) if item.newest else ""
            right.append(f'<time title="{escape(exact)}">Edited {escape(when)}</time>')
        return (
            f'<li class="row-wrap folder{" asking" if item.waiting else ""}">'
            f'<a class="row" href="/f/{escape(item.id)}">'
            f'<span class="rshot none">{_icon("all")}</span>'
            f'<span class="rt">{escape(item.title)}</span>'
            f'<span class="rmeta">{"".join(right)}</span></a>'
            f"{'' if plain else _folder_menu(item.id, item.title, archived)}</li>"
        )

    def _row_view(
        row,
        archived: bool = False,
        folder_id: str | None = None,
        select: bool = False,
        origin: str = "",
    ) -> str:
        """One page as a line, for the list view.

        The same facts as a tile in a quarter of the height: the point of the
        list is that twenty pages fit on a screen, so anything that does not
        earn its width is left to the tile.
        """
        (
            artifact_id,
            title,
            updated,
            agent,
            _versions,
            waiting,
            _body,
            has_thumb,
            pinned_at,
            session,
            unread,
            part,
            flagged,
            replied_by,
        ) = row
        ident = escape(artifact_id)
        # The reference puts a coloured per-type icon here. Types do not exist
        # yet (homelab-ij8.83), so the slot carries the page's own thumbnail
        # instead -- which is more use than a generic glyph would be, and is
        # already rendered. A page without one falls back to the glyph.
        if has_thumb:
            badge = (
                f'<img class="rshot" src="/thumb/{ident}.png" alt=""'
                f' loading="lazy" width="{thumbs.WIDTH}" height="{thumbs.HEIGHT}">'
            )
        else:
            badge = f'<span class="rshot none">{_icon("page")}</span>'

        right = []
        if waiting:
            word = "question" if waiting == 1 else "questions"
            right.append(f'<span class="wait">{waiting} {word} for you</span>')
        if unread:
            right.insert(0, _UNREAD_WORD)
            if part:
                right.append(_part_line(part, flagged))
            if replied_by:
                right.append(_reply_line(replied_by))
        right.append(f'<span class="who">{escape(agent)}</span>')
        right.append(_session_tag(session))
        when = _ago(updated)
        if when:
            exact = stamp.format_for_display(updated) if updated else ""
            right.append(f'<time title="{escape(exact)}">Edited {escape(when)}</time>')

        # The same pin button the tile has -- the reference's row carries one
        # too (24x24, and always visible where the CARD's fades in on hover).
        # This row had only a "Pinned" label, so the list was the one view
        # where pinning meant opening a menu.
        return (
            f'<li class="row-wrap{" sel" if select else ""}{" asking" if waiting else ""}"'
            f"{_UNREAD_ATTR if unread else ''}>"
            f"{_pick(artifact_id, title) if select else ''}"
            f'<a class="row" href="/a/{ident}">'
            f'{badge}<span class="rt">{escape(title)}</span>'
            f'<span class="rmeta">{"".join(right)}</span></a>'
            + (
                ""
                if select
                else f"{_pin_button(artifact_id, bool(pinned_at))}"
                f"{_tile_menu(artifact_id, title, bool(pinned_at), origin, archived, folder_id)}"
            )
            + "</li>"
        )

    @router.get("/", response_class=HTMLResponse)
    def index(request: Request, person: people.Person = people.CURRENT) -> HTMLResponse:
        return _wall_page(request, person.id, is_owner=person.is_owner)

    @router.get("/f/{folder_id}", response_class=HTMLResponse)
    def open_folder(
        folder_id: str, request: Request, person: people.Person = people.CURRENT
    ) -> HTMLResponse:
        # The opaque id, never the slug: a slug is only unique per owner.
        return _wall_page(request, person.id, folder_id, is_owner=person.is_owner)

    def _folder_readable(conn, person: str, folder_id: str) -> bool:
        """Whether `person` may read any page (live or archived) in the folder."""
        reads, reads_params = access.and_reads(person, "a")
        return (
            conn.execute(
                "select 1 from artifact a where a.folder_id = %s"  # noqa: S608 -- `reads` is access.and_reads' fixed text
                " and a.deleted_at is null" + reads + " limit 1",
                (folder_id, *reads_params),
            ).fetchone()
            is not None
        )

    def _wall_page(
        request: Request,
        person: str,
        folder_id: str | None = None,
        is_owner: bool = False,
    ) -> HTMLResponse:
        query = (request.query_params.get("q") or "").strip()
        needle = query.lower()
        origin = gallery_origin()  # once, not once per tile
        chosen_agent = (request.query_params.get("agent") or "").strip()
        if chosen_agent:
            # A link saved before an agent was renamed still finds its pages.
            chosen_agent = rename.resolve(db, chosen_agent)
        chosen = request.query_params.get("filter")
        # THE WALL GROUPS, A SEARCH DOES NOT. A page in a folder is hidden behind its folder
        # tile only while he is looking at the plain wall (or the plain Archived tab). Any
        # question put to the wall -- a search, an agent, "Waiting on you", "Pinned" -- is
        # about pages, and a folder tile cannot answer it: those list the matching pages
        # flat, folders or not.
        flat = bool(query or chosen_agent or chosen in ("waiting", "pinned"))
        # SELECT MODE: `?select=1` renders the same wall with a checkbox per page inside one
        # form (below). A GET that only draws; the move itself is the POST at /select.
        selecting = request.query_params.get("select") == "1" and chosen != "deleted"
        folder_items: list = []
        in_folder = None
        # "Older pages": the sort key of the last row of the page before. It pages the tab on
        # screen; the other tab keeps its first page.
        older = (request.query_params.get("older") or "").strip()
        # The two tabs that hold some of the live wall's pages: read as such, so they page
        # and count by what they show.
        only = chosen if chosen in ("waiting", "pinned") else ""

        def pages_in(conn, first, archived: bool, **view) -> tuple[int, bool]:
            """How many pages a view holds, and whether that is only "at least". `first` is
            its first page, which is all of it unless there is more."""
            if not getattr(first, "more", False):
                return len(first), False
            if needle:
                return len(first), True
            return _wall_totals(conn, person, archived, folder_id, **view).pages, False

        with db.connect() as conn:
            # Once per wall request (every `_wall_fetch` below reads `wall_tile`).
            walltile.ensure(conn)
            if folder_id is not None:
                in_folder = conn.execute(
                    "select id, title, archived_at from folder where id = %s",
                    (folder_id,),
                ).fetchone()
                if in_folder is None:
                    raise HTTPException(404, "no such folder")
                if not is_owner and not _folder_readable(conn, person, folder_id):
                    # A folder none of whose pages the person may read says nothing: its
                    # title is the owner's, and this is the answer of a folder not there.
                    raise HTTPException(404, "no such folder")
                shelved = in_folder[2] is not None
                # A shelved folder lists its archived pages; a live one its live pages.
                on_archived = shelved
                grouped = False
                rows = (
                    []
                    if shelved
                    else _wall(
                        conn,
                        person,
                        False,
                        folder_id,
                        older=older,
                        needle=needle,
                        agent=chosen_agent,
                        only=only,
                    )
                )
                archived_rows = (
                    _wall(
                        conn,
                        person,
                        True,
                        folder_id,
                        older=older,
                        needle=needle,
                        agent=chosen_agent,
                        only=only,
                    )
                    if shelved
                    else []
                )
                pages = []
            else:
                on_archived = chosen == "archived"
                grouped = not flat
                rows = _wall(
                    conn,
                    person,
                    False,
                    grouped=grouped,
                    older="" if on_archived else older,
                    needle=needle,
                    agent=chosen_agent,
                    only=only,
                )
                # Drawn only on its own tab; elsewhere it is a count and "is there one", which
                # needs no page text unless a search has to read it to decide.
                archived_rows = _wall(
                    conn,
                    person,
                    True,
                    grouped=grouped,
                    older=older if on_archived else "",
                    needle=needle,
                    agent=chosen_agent,
                    bodies=on_archived or bool(needle),
                )
                pages = [] if flat else _folder_pages(conn, person)
            # On a later page the header counts still describe the first page, so they do
            # not change under the reader as they page. The counts and the agent picker take
            # the whole wall, whatever is searched for or picked; only the Archived total
            # follows the search (the fold must count the archived hit it offers).
            narrow = only if in_folder else ""
            first_rows, first_archived = rows, archived_rows
            if older and not on_archived:
                first_rows = _wall(
                    conn,
                    person,
                    False,
                    folder_id,
                    grouped=grouped,
                    needle=needle,
                    agent=chosen_agent,
                    bodies=bool(needle),
                    only=only,
                )
            if older and on_archived:
                first_archived = _wall(
                    conn,
                    person,
                    True,
                    folder_id,
                    grouped=grouped,
                    needle=needle,
                    agent=chosen_agent,
                    only=narrow,
                )
            count_rows = first_rows
            if needle or chosen_agent or only:
                count_rows = _wall(
                    conn, person, False, folder_id, grouped=grouped, bodies=False
                )
            # Past one page the rows in hand are not the whole view: ask for its totals.
            live_pages, live_at_least = pages_in(
                conn, first_rows, False, grouped=grouped, agent=chosen_agent, only=only
            )
            shelf_pages, shelf_at_least = pages_in(
                conn,
                first_archived,
                True,
                grouped=grouped,
                agent=chosen_agent,
                only=narrow,
            )
            whole = (
                _wall_totals(conn, person, False, folder_id, grouped)
                if getattr(count_rows, "more", False)
                else None
            )
        later = bool(older)
        paged = (
            archived_rows if on_archived else rows
        )  # before any filter drops the marks
        # Before grouping: what is waiting on him and what is pinned count the pages in
        # folders too, so the header never says fewer than there are.
        in_live = [] if flat else _folder_items(pages, False)
        in_archived = [] if flat else _folder_items(pages, True)
        folder_waiting = sum(f.waiting for f in in_live)
        folder_pinned = sum(f.pinned for f in in_live)
        folder_agents = sorted({a for f in in_live for a in f.agents})
        folder_pages = sum(f.count for f in in_live)
        archived_folder_pages = sum(f.count for f in in_archived)
        # Folder tiles belong to the first page only: they are not part of the paged
        # query, so repeating them on every later page would draw them again and again.
        folder_items = [] if later else in_live
        if later:
            in_archived_shown = []
        else:
            in_archived_shown = in_archived

        # A tile per page rather than a line per page: a wall Jeremy recognises
        # the board he wants in. Jeremy chose a real rendered thumbnail (19 Sep)
        # and qualified it -- "start with (b) but then (a) if we can" -- so this
        # is (b): everything a tile can say without a browser. The thumbnail is
        # tracked separately and needs a decision about where the renderer runs,
        # because the gallery must never load an agent's HTML into this origin.
        def tile(row, archived: bool = False) -> str:
            (
                artifact_id,
                title,
                updated,
                agent,
                versions,
                waiting,
                body,
                has_thumb,
                pinned_at,
                session,
                unread,
                part,
                flagged,
                replied_by,
            ) = row
            # Every one of these is agent-controlled text reaching the gallery
            # origin, so every one is escaped here. `describe` strips tags but
            # makes no claim to produce safe markup -- it returns plain text and
            # escaping is this caller's job, as it is for the title.
            about = "" if has_thumb else text_module.describe(body or "")
            # The picture leads when there is one, because recognising a board
            # by its shape is the whole reason he asked for a wall. Everything
            # below it stays: a thumbnail at tile size is recognisable, not
            # readable, and the words are what make it identifiable.
            #
            # `loading="lazy"` so a wall of twenty does not fetch twenty images
            # before the first tile paints, and fixed dimensions so the grid does
            # not reflow as they arrive.
            if has_thumb:
                shot = (
                    f'<img class="shot" src="/thumb/{escape(artifact_id)}.png" '
                    f'alt="" loading="lazy" width="{thumbs.WIDTH}" '
                    f'height="{thumbs.HEIGHT}">'
                )
            else:
                # Every card has a preview area, even when there is nothing to
                # put in it. Without this a row mixing pages with and without a
                # picture came out visibly ragged -- the thumbnail-less tiles
                # stretch to the row's height with their text stranded at the
                # top and a hand's width of nothing under it. Seen only by
                # rendering the LIVE wall: pages published before thumbnails
                # existed have none, and no test fixture had that mixture.
                #
                # A placeholder, not a blank: it says "no picture of this one
                # yet", which is true and temporary -- a page gets one on its
                # next publish.
                # Not an empty box: it carries what the page says it is
                # about. The reference never needs this because its preview
                # always renders; here a page published before thumbnails
                # existed would otherwise be a blank rectangle with a name.
                inner = f'<span class="d">{escape(about)}</span>' if about else ""
                shot = f'<span class="shot none">{_icon("page")}{inner}</span>'
            # The <li> wraps BOTH the link and the menu; the menu is the link's
            # sibling, never its child. See _tile_menu.
            # Anything waiting on Jeremy rides ON the picture, not in the
            # body below it. Two reasons, and the second is the real one:
            # a badge in the body made that tile taller than its neighbours and
            # the grid equalised the whole row to match, which is what left
            # every other card with a hand's width of nothing in it. And a
            # question for him is the one thing on this wall that should be
            # legible without reading -- the reference has no equivalent,
            # because nobody is waiting on anybody there.
            flag = ""
            if waiting:
                word = "question" if waiting == 1 else "questions"
                flag = f'<span class="wait">{waiting} {word} for you</span>'
            if unread and flagged and not waiting:
                # The publisher asked for his eye (`notify`). On the picture,
                # where a question rides, because it is the same kind of fact:
                # something to look at without reading the tile.
                flag = '<span class="wait look">Look at this</span>'

            bits = [
                (
                    f'<li class="tile-wrap{" pinned" if pinned_at else ""}'
                    f'{" asking" if waiting else ""}"{_UNREAD_ATTR if unread else ""}>'
                ),
                _pick(artifact_id, title) if selecting else "",
                f'<a href="/a/{escape(artifact_id)}">',
                f'<span class="frame">{shot}{flag}</span>',
                '<span class="body">',
                f'<span class="t">{escape(title)}</span>',
            ]
            # Changed since he opened it, by a section update: name the part
            # (ruling 1a). Gone once he has read it -- then it is history.
            if unread and part:
                bits.append(_part_line(part, flagged))
            if unread and replied_by:
                bits.append(_reply_line(replied_by))
            # No description under the title of a tile that HAS a picture: the
            # picture is the description, which is why the reference carries no
            # tile description at all. Dropping it is what takes a card from
            # ~350px to ~234px, so nine fit where three did.
            # (the waiting badge is rendered onto the preview, above)
            # The time a reader can act on, in the reader's zone -- the same rule
            # as the page stamp (homelab-ij8.70). This used to print the raw
            # database value sliced to 16 characters, which is UTC and looked
            # like a local time: exactly the failure Jeremy caught on a page
            # ("your status time is back to UTC"), still live on the index.
            # Relative on the face of it, exact in the attribute. "5h ago"
            # is what a wall is read for, and it is also zone-free, which is
            # the failure `stamp` exists to prevent (Jeremy read 08:53 UTC at
            # 10:53 on his own clock). The precise, zone-correct moment stays
            # one hover or long-press away rather than being thrown out.
            when = _ago(updated)
            exact = stamp.format_for_display(updated) if updated else ""
            # One meta row, as the reference has, but carrying what differs
            # BETWEEN pages here. The reference shows a padlock on every card
            # because some of its artifacts are shared; every page on this
            # service is private, so a padlock on all twenty says nothing at
            # all. Who published it does differ -- there are a dozen seats on
            # this machine -- so the agent keeps the slot the padlock has
            # there, and the pin glyph ends the row exactly as it does in the
            # reference.
            meta_bits = [escape(agent)]
            tag = _session_tag(session)
            if tag:
                meta_bits.append(tag)
            if versions and versions > 1:
                # "v1" on nearly every tile is a column of noise; a version
                # COUNT only says something once there is more than one.
                meta_bits.append(f"v{versions}")
            # A PIN BUTTON, not a label. The reference has one on every card
            # (24x24, in the meta row) and this had only the menu entry, so
            # pinning took two clicks and a read. It is the indicator AND the
            # control: filled and accented when pinned, quiet when not.
            #
            # Always visible, where the reference fades it in on hover. Same
            # argument as the dots: he reads this wall on a phone, where there
            # is no hover and an invisible control is an absent one.
            #
            # A SIBLING of the tile's <a>, like the dots -- a button inside a
            # link is invalid and the link swallows the click.
            pin_button = _pin_button(artifact_id, bool(pinned_at))
            bits.append(
                # The marker rides the AGENT line, not the date line. On the
                # date line it stole enough width to wrap "CEST" onto a second
                # row, making every pinned tile taller than its neighbours --
                # visible the moment the wall was rendered, invisible in the
                # markup. The agent line is short and has the room.
                f'<span class="m">{_UNREAD_WORD if unread else ""}{_SEP.join(meta_bits)}'
                + (
                    f'{_SEP}<time title="{escape(exact)}">Edited {escape(when)}</time>'
                    if when
                    else ""
                )
                + "</span>"
                "</span></a>"
                + (
                    ""
                    if selecting
                    else f"{pin_button}"
                    f"{_tile_menu(artifact_id, title, bool(pinned_at), origin, archived, folder_id)}"
                )
                + "</li>"
            )
            return "".join(bits)

        # Which view. The query parameter wins so a link is shareable and
        # says what it shows; the cookie only supplies the default, so the view
        # he last chose is the one he gets next time without it having to be in
        # every URL.
        # Counted BEFORE filtering: the tabs have to say how many there ARE,
        # not how many survived the tab you are already on -- otherwise the
        # number on a tab changes when you press it, and stops meaning anything.
        waiting_total = folder_waiting + (
            whole.waiting if whole else sum(r[5] for r in count_rows)
        )
        pinned_total = folder_pinned + (
            whole.pinned if whole else sum(1 for r in count_rows if r[8])
        )

        shown = (
            ("waiting", "pinned")
            if in_folder
            else (
                "waiting",
                "pinned",
                "deleted",
                "archived",
            )
        )
        if not is_owner:
            shown = tuple(t for t in shown if t != "deleted")
        active = chosen if chosen in shown else "all"
        # The bin is the owner's alone.
        deleted_rows = [] if in_folder or not is_owner else store.list_deleted(db)

        # WHO published, as a filter. The list of choices is taken from the
        # LIVE wall before any filtering, so picking a seat never empties the
        # menu you picked it from -- a control that removes its own other
        # options is a control you cannot get out of without editing the URL.
        # Archived pages do not add names of their own: a seat whose only pages
        # are archived is not somebody you filter the wall by.
        agents = sorted(
            (whole.agents if whole else {r[3] for r in count_rows}) | set(folder_agents)
        )
        # The search and the agent were applied where the rows were read (`_wall`), to both
        # walls: searching only the live one would hide the archived hit AND still count it
        # in the fold's total, which reads as the search having missed something.

        asked = request.query_params.get("view")
        view = (
            asked
            if asked in ("grid", "list")
            else (
                request.cookies.get(_VIEW_COOKIE)
                if request.cookies.get(_VIEW_COOKIE) in ("grid", "list")
                else "grid"
            )
        )

        def listing(these, archived: bool = False) -> str:
            """The rows, under a heading per day. The headings come from the
            data rather than from a fixed set of buckets, so a wall with a
            three-month gap in it has no empty months in the middle."""
            out, current = [], None
            for row in these:
                group = _date_group(row[2])
                if group != current:
                    if current is not None:
                        out.append("</ul>")
                    out.append(
                        f'<h2 class="daygroup">{escape(group)}</h2><ul class="rows">'
                    )
                    current = group
                out.append(
                    _folder_row(row, archived, selecting)
                    if isinstance(row, _FolderItem)
                    else _row_view(row, archived, folder_id, selecting, origin)
                )
            if current is not None:
                out.append("</ul>")
            return "".join(out)

        def render(these, archived: bool = False) -> str:
            # FOLDERS FIRST, IN THEIR OWN ROW, BY NAME (Jeremy, 2 Nov 2026,
            # d_01M6F64DXRZ7YFFFJNDYFKQQVJ). Mixed in among the pages by the page
            # order, a folder landed wherever its newest page would and was hard to
            # find. The pages below keep their own order. The labels appear only
            # when both kinds are there, so a wall with no folders reads as before.
            folders_here = sorted(
                (r for r in these if isinstance(r, _FolderItem)),
                key=lambda f: (f.title.casefold(), f.id),
            )
            pages_here = [r for r in these if not isinstance(r, _FolderItem)]
            both = bool(folders_here and pages_here)
            out = []
            if folders_here:
                if both:
                    out.append('<h2 class="wsec">Folders</h2>')
                if view == "list":
                    out.append(
                        '<ul class="rows">'
                        + "".join(
                            _folder_row(f, archived, selecting) for f in folders_here
                        )
                        + "</ul>"
                    )
                else:
                    out.append(
                        '<ul class="folders">'
                        + "".join(
                            _folder_tile(f, archived, selecting) for f in folders_here
                        )
                        + "</ul>"
                    )
            if pages_here:
                if both:
                    out.append('<h2 class="wsec">Pages</h2>')
                if view == "list":
                    out.append(listing(pages_here, archived))
                else:
                    out.append(
                        '<ul class="tiles">'
                        + "".join(tile(r, archived) for r in pages_here)
                        + "</ul>"
                    )
            return "".join(out)

        # The pages keep the wall's order: pinned first, then whatever waits on him,
        # then what he has not read, then newest. Folders are drawn apart, first and
        # by name (render, above); the folder arm of this key is kept so a mixed
        # list still sorts without error. Inside a folder there are no unread bumps:
        # newest publish first, with pinned and waiting above.
        def rank(r):
            if isinstance(r, _FolderItem):
                return (0, 0, bool(r.waiting), r.unread, r.newest, r.id)
            pinned = (1, r[8]) if r[8] else (0, 0)
            return (
                *pinned,
                bool(r[5]),
                False if in_folder else bool(r[10]),
                r[2],
                r[0],
            )

        base = f"/f/{folder_id}" if in_folder else "/"
        archived_shown = (
            sorted([*archived_rows, *in_archived_shown], key=rank, reverse=True)
            if in_archived_shown
            else archived_rows
        )
        archived_pages = shelf_pages + archived_folder_pages
        if folder_items or in_folder:
            rows = sorted([*rows, *folder_items], key=rank, reverse=True)

        # Archived pages are their own tab (Jeremy, 21 Sep: put it up with the
        # others). Still rendered in the archived skin -- dimmed thumbnails,
        # quieter titles -- so a page that is off the wall never looks like one
        # that is on it, whichever tab you reached it through.
        if active == "archived" or (in_folder and archived_shown):
            main = (
                f'<div class="archived-body">{render(archived_shown, archived=True)}</div>'
                if archived_shown
                else (
                    f'<p class="empty">Nothing archived matches <b>{escape(query)}</b>. '
                    f'<a href="/?filter=archived&view={view}">Show everything '
                    "archived</a>.</p>"
                    if query
                    else '<p class="empty">Nothing is archived.</p>'
                )
            )
        elif active == "deleted":
            main = _deleted_view(deleted_rows)
        elif rows:
            main = render(rows)
        elif query:
            # Never a bare empty wall: with a query in the box that looks
            # exactly like everything having been deleted. Say what was
            # searched for, and give him the way back in the same breath.
            found_archived = (
                " It is not in the archived pages either."
                if not archived_rows
                else (
                    f' There <a href="{base}?filter=archived&q='
                    + quote(query)
                    + f'&view={view}">is a match in the archived pages</a>.'
                )
            )
            main = (
                f'<p class="empty">Nothing here matches '
                f"<b>{escape(query)}</b>.{found_archived} "
                f'<a href="{base}?view={view}">Show everything</a>.</p>'
            )
        elif only or chosen_agent:
            # A tab or an agent that holds nothing says so, never that the wall is empty: he
            # has just answered the last question, or taken off the last pin.
            who = f" from {escape(chosen_agent)}" if chosen_agent else ""
            what = {
                "waiting": f"No page{who} here has a question waiting for you.",
                "pinned": f"No page{who} here is pinned.",
            }.get(only, f"Nothing here{who}.")
            main = (
                f'<p class="empty">{what} '
                f'<a href="{base}?view={view}">Show everything</a>.</p>'
            )
        elif archived_shown:
            main = (
                '<p class="empty">Nothing on the wall. '
                f'<a href="/?filter=archived&view={view}">'
                f"{archived_pages} archived</a>.</p>"
            )
        elif in_folder:
            main = '<p class="empty">Nothing in this folder.</p>'
        else:
            main = '<p class="empty">No pages published yet.</p>'
        # OLDER PAGES (Jeremy, 4 Nov 2026, d_01M6… option a): the wall holds 200 pages at a
        # time; when the tab on screen has more, a link under it shows the next 200 in the
        # same view (same search, filters, folder and tab), as the cursor of the last row
        # shown. Never on the Deleted tab, which is not paged.
        if active != "deleted" and getattr(paged, "more", False):
            keep = [
                (k, v) for k, v in request.query_params.multi_items() if k != "older"
            ]
            href = base + "?" + urlencode([*keep, ("older", paged.cursor)])
            main += f'<p class="older"><a href="{escape(href)}" rel="next">Older pages</a></p>'
        # The sprite the tiles' `<use>` icons point at, once, when any tile drew one.
        body = _icon_sprite() + main if 'href="#i-' in main else main
        if selecting:
            keep = {
                k: v
                for k, v in request.query_params.items()
                if k in ("view", "q", "agent", "filter")
            }
            back = (f"/f/{folder_id}" if in_folder else "/") + (
                "?" + urlencode(keep) if keep else ""
            )
            body = _select_form(
                main,
                back,
                _select_message(
                    request.query_params.get("done", ""),
                    request.query_params.get("n", ""),
                ),
            )
        # "N pages" counts pages, not tiles: a folder tile stands for all of its pages.
        # It is the whole view's number, the same on every page of it.
        if active == "deleted":
            visible, at_least = len(deleted_rows), False
        elif active == "archived" or (in_folder and archived_shown):
            visible, at_least = archived_pages, shelf_at_least
        else:
            visible, at_least = live_pages + folder_pages, live_at_least
        document = _shell(
            in_folder[1] if in_folder else "Ream",
            body,
            meta_html=_wall_meta(
                waiting_total, inbox.label(*inbox.count(db, person=person))
            ),
            controls=_controls_row(
                view,
                query,
                active,
                waiting_total,
                pinned_total,
                visible,
                len(deleted_rows),
                agents,
                chosen_agent,
                0 if in_folder else archived_pages,
                base,
                _select_toggle(request, selecting, active),
                in_folder[1] if in_folder else "",
                at_least,
            ),
            # Inside a folder the way back is the labelled pill every other index
            # page has: "All" there means all of THIS folder, and is no way out
            # (Jeremy, 3 Nov 2026: "no real obvious way to get back").
            home=bool(in_folder),
        )
        response = _compressed_html(request, document)
        # Remember the choice only when he MADE one. Writing the cookie on
        # every load would mean the first visit silently pins a default, and a
        # shared link carrying ?view=list would change what the recipient sees
        # everywhere afterwards rather than just on that page.
        if asked in ("grid", "list"):
            response.set_cookie(
                _VIEW_COOKIE,
                asked,
                max_age=_VIEW_MAX_AGE,
                httponly=True,
                samesite="lax",
                secure=True,
                path="/",
            )
        return response

    @router.get("/inbox", response_class=HTMLResponse)
    def inbox_page(person: people.Person = people.CURRENT) -> HTMLResponse:
        rows, capped = inbox.gather(db, person=person.id)
        if capped:
            meta = (
                f"{inbox.label(len(rows), True)} items waiting on you; "
                "showing the oldest of each kind"
            )
        else:
            noun = "item" if len(rows) == 1 else "items"
            meta = f"{len(rows)} {noun} waiting on you"
        outcomes = decisions.outcomes_for_decisions(
            db, [i.id for i in rows if i.kind == "question"]
        )
        # Partner (Slack) questions are the owner's alone: their answer route is owner-only.
        slack_status = (
            _render_slack_status(
                readside.open_copies(db, waiting_on_him=False),
                readside.settled_copies(db, datetime.now(UTC) - timedelta(days=7)),
            )
            if person.is_owner
            else ""
        )
        return HTMLResponse(
            _shell(
                "Inbox",
                _render_inbox(
                    rows,
                    datetime.now(UTC),
                    outcomes,
                    person.id,
                    comments.note_threads(
                        db,
                        *{i.artifact_id for i in rows if i.kind == "question"},
                    ),
                )
                + slack_status,
                meta=meta,
                scripts='<script src="/inbox.js" defer></script>',
            ),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.get("/thumb/{artifact_id}.png")
    def thumbnail(artifact_id: str, person: people.Person = people.CURRENT) -> Response:
        """The picture of the version currently being served, or a 404.

        On the GALLERY origin, behind Jeremy's login like everything else here —
        a page's content is only readable with a capability token, and a picture
        OF that content must not be an easier way to the same thing.

        404 rather than a placeholder image when there is none: the wall's text
        tile is already a complete tile, and a broken-image icon would read as
        the page being broken rather than the picture being absent.

        Cached for a minute and no longer. A thumbnail belongs to a version, so
        it never changes for a given one — but the URL names the PAGE, and the
        page's live version moves. A long cache would show Jeremy last week's
        picture of a board he republished this morning, which is the exact drift
        this service exists to prevent.
        """
        access.require_page_read(db, person, artifact_id)
        png = store.live_thumbnail(db, artifact_id)
        if png is None:
            raise HTTPException(404, "no thumbnail for that page")
        return Response(
            png,
            media_type="image/png",
            headers={**gallery_headers(), "cache-control": "private, max-age=60"},
        )

    @router.post("/a/{artifact_id}/archive")
    def archive_page(
        artifact_id: str,
        request: Request,
        archived: str = Form("1"),
        _person: people.Person = people.REQUIRE_OWNER,
    ):
        """Take a page off the wall, or put it back.

        Jeremy, 20 Sep 2026: "I would also like the ability to archive so that
        they don't appear in my gallery." Not deletion, and reversible: the
        address keeps working, the versions stay, and every decision and answer
        on it stays readable. A page whose work is done should stop competing
        for his attention without the record of it being destroyed.

        Behind the same same-origin guard as answering, for the same reason —
        this is a state change made with his session, so a form on someone
        else's page must not be able to make it.
        """
        _same_origin_write(request)
        if not store.set_archived(db, artifact_id, archived == "1", agent=None):
            raise HTTPException(404, "no such page")
        # Archiving is "put this away", so it lands back on the wall, not on
        # the page just put away (Jeremy, 28 Sep 2026: staying on the page read
        # as if nothing had happened). Un-archiving opens the page again.
        if archived == "1":
            return RedirectResponse("/", status_code=303)
        return RedirectResponse(f"/a/{artifact_id}", status_code=303)

    @router.post("/a/{artifact_id}/agents")
    def agents_page(
        artifact_id: str,
        request: Request,
        can_read: str = Form("1"),
        _person: people.Person = people.REQUIRE_OWNER,
    ):
        """Open a page to every agent in his space, or close it to him and its
        publisher (homelab-ij8.105, his ruling). Same guard as every other state
        change made with his session."""
        _same_origin_write(request)
        if not store.set_agents_can_read(db, artifact_id, can_read == "1", agent=None):
            raise HTTPException(404, "no such page")
        return RedirectResponse(f"/a/{artifact_id}", status_code=303)

    @router.post("/a/{artifact_id}/pin")
    def pin_page(
        artifact_id: str,
        request: Request,
        pinned: str = Form("1"),
        person: people.Person = people.REQUIRE_OWNER,
    ):
        """Pin a page to the front of the wall, or unpin it.

        Behind the same same-origin guard as the rest, for the same reason: a
        state change made with his session.

        Redirects BACK TO THE WALL, not to the page -- unlike archive and
        rename, which are usually done while looking at the page itself. Pinning
        is a statement about the wall's order, and the answer to "did that
        work?" is the wall, reordered, with the page now leading it.
        """
        _same_origin_write(request)
        if not store.set_pinned(
            db, artifact_id, pinned == "1", agent=None, person=person.id
        ):
            raise HTTPException(404, "no such page")
        return RedirectResponse("/", status_code=303)

    @router.post("/a/{artifact_id}/changes-strip")
    def changes_strip_page(
        artifact_id: str,
        request: Request,
        state: str = Form(..., pattern="^(show|hide)$"),
        person: people.Person = people.CURRENT,
    ):
        """Hide the changed-since strip on this page, or bring it back (his own choice for this
        page, which wins over the wall's switch). A person's own state: no agent twin."""
        _same_origin_write(request)
        access.require_page_read(db, person, artifact_id)
        with db.connect() as conn:
            if (
                conn.execute(
                    "select 1 from artifact where id = %s and deleted_at is null",
                    (artifact_id,),
                ).fetchone()
                is None
            ):
                raise HTTPException(404, "no such page")
            changestrip.set_page(conn, person.id, artifact_id, state == "show")
        return RedirectResponse(f"/a/{artifact_id}", status_code=303)

    @router.post("/page-theme")
    def page_theme_set(
        request: Request,
        choice: str = Form(..., pattern="^(auto|light|dark)$"),
        page: str = Form("", max_length=64, pattern="^[A-Za-z0-9_-]*$"),
        person: people.Person = people.CURRENT,
    ):
        """How pages are drawn for this person: light, dark, or auto (the device's own, the
        default). Kept between visits and read by the content app from the frame's pass; a
        person's own state, so no agent twin. Back to the page he was on."""
        _same_origin_write(request)
        with db.connect() as conn:
            pagetheme.put(conn, person.id, choice)
        return RedirectResponse(f"/a/{page}" if page else "/", status_code=303)

    @router.post("/changes-strip")
    def changes_strip_wall(
        request: Request,
        state: str = Form(..., pattern="^(on|off)$"),
        page: str = Form("", max_length=64, pattern="^[A-Za-z0-9_-]*$"),
        person: people.Person = people.CURRENT,
    ):
        """The wall-wide switch for the strip, kept between visits. Back to the page he was on
        (a plain id, never a free address)."""
        _same_origin_write(request)
        with db.connect() as conn:
            changestrip.set_wall(conn, person.id, state == "on")
        return RedirectResponse(f"/a/{page}" if page else "/", status_code=303)

    @router.post("/a/{artifact_id}/duplicate")
    def duplicate_page(
        artifact_id: str,
        request: Request,
        _person: people.Person = people.REQUIRE_OWNER,
    ):
        """Copy a page, and go straight to the copy.

        Straight to it, not back to the wall: the only reason to duplicate a
        page is to change the copy, so the next thing he wants is the copy in
        front of him. Archive redirects to the page and pin to the wall for
        the same kind of reason -- where the answer to "did that work?" is.
        """
        _same_origin_write(request)
        try:
            copy, body = store.duplicate(db, artifact_id, agent=None)
        except store.NotFound as exc:
            raise HTTPException(404, "no such page") from exc
        thumbs.render_in_background(db, copy.id, copy.version, body)
        return RedirectResponse(f"/a/{copy.id}", status_code=303)

    @router.post("/a/{artifact_id}/delete")
    def delete_page(
        artifact_id: str,
        request: Request,
        _person: people.Person = people.REQUIRE_OWNER,
    ):
        """Delete a page. Recoverable for thirty days.

        Destroys nothing: the body, every version and every decision with his
        answers and his notes are all still there. Redirects to the wall,
        because the page he was looking at is no longer somewhere to be.
        """
        _same_origin_write(request)
        if not store.set_deleted(db, artifact_id, True, agent=None):
            raise HTTPException(404, "no such page")
        return RedirectResponse("/?filter=deleted", status_code=303)

    @router.post("/a/{artifact_id}/restore")
    def restore_page(
        artifact_id: str,
        request: Request,
        _person: people.Person = people.REQUIRE_OWNER,
    ):
        """Put a deleted page back, with its address and its history intact."""
        _same_origin_write(request)
        if not store.set_deleted(db, artifact_id, False, agent=None):
            raise HTTPException(404, "no such page")
        return RedirectResponse(f"/a/{artifact_id}", status_code=303)

    @router.post("/a/{artifact_id}/destroy")
    def destroy_page(
        artifact_id: str,
        request: Request,
        confirm: str = Form(""),
        _person: people.Person = people.REQUIRE_OWNER,
    ):
        """Remove a page and everything under it, for good.

        Takes a typed confirmation. Not because a second click is meaningful --
        he clicks through those -- but because this is the ONE operation in the
        service that can lose something he said, and the words have to be in
        front of him at the moment he commits to it. The form asks for the
        word "destroy"; anything else is refused without doing anything.
        """
        _same_origin_write(request)
        if confirm.strip().lower() != "destroy":
            raise HTTPException(400, "type destroy to confirm")
        if not store.destroy(db, artifact_id, agent=None):
            raise HTTPException(404, "no such page")
        return RedirectResponse("/?filter=deleted", status_code=303)

    @router.post("/a/{artifact_id}/rename")
    def rename_page(
        artifact_id: str,
        request: Request,
        title: str = Form(...),
        _person: people.Person = people.REQUIRE_OWNER,
    ):
        """Give a page a different name, without republishing it.

        Renaming has only ever been possible by sending the whole body again
        with --title, which is fine for an agent holding the file and impossible
        for Jeremy in a browser. What a page is FOR is often clear only after a
        few revisions, and a name that turned out wrong should never be a reason
        to abandon an address people already have.
        """
        _same_origin_write(request)
        cleaned = title.strip()
        if not cleaned:
            raise HTTPException(422, "a page needs a name")
        try:
            found = store.rename(db, artifact_id, cleaned, agent=None)
        except (store.BodyTooLarge, store.InvalidText):
            raise HTTPException(422, "that name is too long") from None
        except store.SecretFound:
            raise HTTPException(
                422, "that name looks like it contains a secret"
            ) from None
        if not found:
            raise HTTPException(404, "no such page")
        icons.ready(db, artifact_id)  # its letter may be another now
        return RedirectResponse(f"/a/{artifact_id}", status_code=303)

    # ---- Folder controls (docs/agent/specs/2026-11-02-folders-design.md 3.3). His, so unscoped,
    # and behind the same same-origin guard as pin and archive. Each has an agent twin on the
    # /api/v1 folder routes; none of them is reachable with an agent key.

    def _text_refused(exc: Exception) -> HTTPException:
        if isinstance(exc, store.SecretFound):
            return HTTPException(422, "that name looks like it contains a secret")
        return HTTPException(422, "that name is too long")

    def _subpage_shell(
        artifact_id: str,
        person: people.Person,
        page_title: str,
        tab: str,
        here: str,
        body: str,
        scripts: str = "",
    ) -> str:
        """A sub-page of one page (share, readers, move, folder, stats) in the page view's own
        bar: Home > [folder >] the page, linked back to `/a/<id>`, > `here`. The page's name is
        agent-written text and `_crumbs` escapes it. `tab` is the browser tab's title."""
        with db.connect() as conn:
            found = conn.execute(
                "select folder_id from artifact where id = %s", (artifact_id,)
            ).fetchone()
            trail = _folder_trail(
                conn, person.id, artifact_id, found[0] if found else None
            )
        return _shell(
            tab,
            body,
            scripts=scripts,
            title_html=_crumbs(
                trail,
                f"<h1>{escape(here)}</h1>",
                page=(artifact_id, page_title),
            ),
            bleed=True,
        )

    @router.get("/a/{artifact_id}/folder", response_class=HTMLResponse)
    def folder_choices(
        artifact_id: str, person: people.Person = people.REQUIRE_OWNER
    ) -> HTMLResponse:
        """Where a page can go: his folders (any agent's page fits), the page's own agent's
        folders, or a new folder he names here. No script: every choice is a button."""
        found = store.folders_for_page(db, artifact_id)
        if found is None:
            raise HTTPException(404, "no such page")
        agent, current, choices = found
        with db.connect() as conn:
            row = conn.execute(
                "select title from artifact where id = %s", (artifact_id,)
            ).fetchone()
        ident = escape(artifact_id)
        buttons = "".join(
            f'<form method="post" action="/a/{ident}/folder" class="row">'
            f'<input type="hidden" name="folder" value="{escape(fid)}">'
            f'<button class="btn{" primary" if fid == current else ""}" type="submit">'
            f"{escape(title)}{' (here)' if fid == current else ''}</button>"
            f'<span class="who">{"yours" if mine else escape(agent + "'s")}</span></form>'
            for fid, title, mine in choices
        )
        out = (
            f'<form method="post" action="/a/{ident}/folder" class="row">'
            '<input type="hidden" name="folder" value="">'
            '<button class="btn" type="submit">Take out of folder</button></form>'
            if current
            else ""
        )
        body = (
            _CONNECT_CSS
            + '<div class="cx">'
            + f"<section><h2>Move {escape(row[0])} to a folder</h2>"
            + (buttons or "<p>There is no folder to move it to yet.</p>")
            + out
            + "</section>"
            + "<section><h2>New folder</h2>"
            f'<form method="post" action="/a/{ident}/folder" class="row">'
            '<input name="new_title" aria-label="Folder name" autocomplete="off"'
            ' placeholder="Folder name" required>'
            '<button class="btn primary" type="submit">Make it and move the page</button>'
            "</form></section>"
            f'<p><a class="btn" href="/a/{ident}">Cancel</a></p></div>'
        )
        return HTMLResponse(
            _subpage_shell(
                artifact_id, person, row[0], "Move to folder", "Move to a folder", body
            ),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.post("/a/{artifact_id}/folder")
    def folder_page(
        artifact_id: str,
        request: Request,
        folder: str = Form(""),
        new_title: str = Form(""),
        _person: people.Person = people.REQUIRE_OWNER,
    ):
        """File a page in a folder, make a new folder for it, or take it out (`folder` empty).
        Lands on the wall: the answer to "did that work?" is the page gone behind its folder."""
        _same_origin_write(request)
        name = new_title.strip()
        if new_title and not name:
            raise HTTPException(422, "a folder needs a name")
        try:
            done = store.file_page_for_reader(
                db, artifact_id, None if name else (folder or None), name or None
            )
        except (store.BodyTooLarge, store.InvalidText, store.SecretFound) as exc:
            raise _text_refused(exc) from None
        except store.NotFound:
            raise HTTPException(404, "no such folder for that page") from None
        except folders.FolderArchived:
            raise HTTPException(
                409, "that folder is archived: unarchive it first"
            ) from None
        if not done:
            raise HTTPException(404, "no such page")
        return RedirectResponse("/", status_code=303)

    # ---- Multi-select (docs/agent/specs/2026-11-02-folders-design.md 3.3, 8.3b). The wall's
    # `?select=1` draws a tick per page inside one form; this is where it lands. Agent twin:
    # POST /api/v1/artifacts/move. Same guard, same store rules, one transaction per batch.

    def _back_url(back: str) -> str:
        """Where to return to: only this wall (`/` or `/f/<id>`, with a plain query), never a
        caller-chosen address."""
        if re.fullmatch(
            r"/(f/[A-Za-z0-9_-]{1,64})?(\?[A-Za-z0-9_=&.%+-]{0,300})?", back
        ):
            return back
        return "/"

    def _select_back(back: str, done: str, n: int = 0) -> RedirectResponse:
        """Back to the wall in select mode with a result code (never free text), so he can
        keep going."""
        base, _, query = _back_url(back).partition("?")
        params = [
            p
            for p in query.split("&")
            if p and p.split("=")[0] not in ("select", "done", "n")
        ]
        params += ["select=1", f"done={done}", f"n={n}"]
        return RedirectResponse(f"{base}?{'&'.join(params)}", status_code=303)

    def _noun(n: int) -> str:
        return f"{n} page" if n == 1 else f"{n} pages"

    @router.post("/select")
    def select_pages(
        request: Request,
        page: Annotated[list[str] | None, Form()] = None,
        do: str = Form("choose"),
        folder: str = Form(""),
        new_title: str = Form(""),
        back: str = Form("/"),
        _person: people.Person = people.REQUIRE_OWNER,
    ):
        """What the ticked pages do. `do=choose` draws a page of choices and changes nothing;
        `do=out` takes them out of their folders; `do=move` files them in `folder` or in a
        new folder called `new_title`. All of the pages move or none."""
        _same_origin_write(request)
        pages = list(dict.fromkeys(p for p in (page or []) if p))
        if not pages:
            return _select_back(back, "none")
        if len(pages) > store.MAX_FILE_BATCH:
            raise HTTPException(
                422, f"at most {store.MAX_FILE_BATCH} pages can be moved at once"
            )
        if do == "choose":
            found = store.folders_for_pages(db, pages)
            if found is None:
                raise HTTPException(404, "one of those pages is gone")
            agents, choices = found
            return _select_choices(pages, agents, choices, back)
        if do not in ("out", "move"):
            raise HTTPException(422, "unknown action")
        # `out` never creates or chooses a folder, whatever else was posted with it.
        name = new_title.strip() if do == "move" else ""
        if do == "move" and new_title and not name:
            raise HTTPException(422, "a folder needs a name")
        if do == "move" and not name and not folder:
            raise HTTPException(422, "choose a folder")
        try:
            moved = store.file_pages_for_reader(
                db,
                pages,
                None if (do == "out" or name) else folder,
                name or None,
            )
        except store.BatchTooLarge:
            raise HTTPException(
                422, f"at most {store.MAX_FILE_BATCH} pages can be moved at once"
            ) from None
        except (store.BodyTooLarge, store.InvalidText, store.SecretFound) as exc:
            raise _text_refused(exc) from None
        except store.NotFound:
            raise HTTPException(
                404, "a page or folder is gone, or that folder is not for all of them"
            ) from None
        except folders.FolderArchived:
            raise HTTPException(
                409, "that folder is archived: unarchive it first"
            ) from None
        return _select_back(
            back, "out" if do == "out" else ("new" if name else "moved"), moved
        )

    def _select_choices(
        pages: list[str], agents: list[str], choices: list, back: str
    ) -> HTMLResponse:
        """Where a batch can go: his folders, and the one agent's when all the pages are that
        agent's (agents' folders stay one agent each), or a new folder named here."""

        def hidden() -> str:
            return (
                "".join(
                    f'<input type="hidden" name="page" value="{escape(p)}">'
                    for p in pages
                )
                + f'<input type="hidden" name="back" value="{escape(_back_url(back))}">'
            )

        buttons = "".join(
            '<form method="post" action="/select" class="row">'
            f'{hidden()}<input type="hidden" name="do" value="move">'
            f'<input type="hidden" name="folder" value="{escape(fid)}">'
            f'<button class="btn" type="submit">{escape(title)}</button>'
            f'<span class="who">{"yours" if mine else escape(agents[0] + "'s")}</span></form>'
            for fid, title, mine in choices
        )
        body = (
            _CONNECT_CSS
            + '<div class="cx">'
            + f"<section><h2>Move {_noun(len(pages))} to a folder</h2>"
            + (buttons or "<p>There is no folder to move them to yet.</p>")
            + (
                ""
                if len(agents) == 1
                else "<p>These pages are from several agents, so only your own folders "
                "are offered.</p>"
            )
            + "</section><section><h2>New folder</h2>"
            '<form method="post" action="/select" class="row">'
            f'{hidden()}<input type="hidden" name="do" value="move">'
            '<input name="new_title" aria-label="Folder name" autocomplete="off"'
            ' placeholder="Folder name" required>'
            '<button class="btn primary" type="submit">Make it and move them</button>'
            "</form></section>"
            f'<p><a class="btn" href="{escape(_back_url(back))}">Cancel</a></p></div>'
        )
        return HTMLResponse(
            _shell("Move to folder", body),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    def _folder_or_404(folder_id: str):
        row = store.folder_by_id(db, folder_id)
        if row is None:
            raise HTTPException(404, "no such folder")
        return row

    @router.get("/f/{folder_id}/rename", response_class=HTMLResponse)
    def folder_rename_form(
        folder_id: str, _person: people.Person = people.REQUIRE_OWNER
    ) -> HTMLResponse:
        _fid, _owner, _slug, title, _archived = _folder_or_404(folder_id)
        ident = escape(folder_id)
        body = (
            _CONNECT_CSS + '<div class="cx"><section><h2>Rename folder</h2>'
            f'<form method="post" action="/f/{ident}/rename" class="row">'
            f'<input name="title" value="{escape(title)}" aria-label="Folder name"'
            ' autofocus autocomplete="off" required>'
            '<button class="btn primary" type="submit">Save</button>'
            f'<a class="btn" href="/f/{ident}">Cancel</a></form>'
            "</section></div>"
        )
        return HTMLResponse(
            _shell("Rename folder", body),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.post("/f/{folder_id}/rename")
    def folder_rename(
        folder_id: str,
        request: Request,
        title: str = Form(...),
        _person: people.Person = people.REQUIRE_OWNER,
    ):
        """Rename a folder's title. The slug, which agents type, is left alone."""
        _same_origin_write(request)
        _fid, owner, slug, _title, _archived = _folder_or_404(folder_id)
        cleaned = title.strip()
        if not cleaned:
            raise HTTPException(422, "a folder needs a name")
        try:
            store.rename_folder(db, owner, slug, None, cleaned)
        except (store.BodyTooLarge, store.InvalidText, store.SecretFound) as exc:
            raise _text_refused(exc) from None
        return RedirectResponse(f"/f/{folder_id}", status_code=303)

    @router.get("/f/{folder_id}/archive", response_class=HTMLResponse)
    def folder_archive_sheet(
        folder_id: str, person: people.Person = people.REQUIRE_OWNER
    ):
        """Archive folder asks first: the page count and the questions it will set aside, from
        the same preview the agent API uses. Nothing changes until the Archive button."""
        _fid, owner, slug, title, archived = _folder_or_404(folder_id)
        ident = escape(folder_id)
        if archived is not None:
            return RedirectResponse(f"/f/{folder_id}", status_code=303)
        preview = store.set_folder_archived(
            db, owner, slug, True, confirm=False, actor=person.id
        )
        if preview is None:
            raise HTTPException(404, "no such folder")
        pages = preview["would_archive"]["pages"]
        asked = preview["would_archive"]["questions_set_aside"]
        text = f"{pages} {'page goes' if pages == 1 else 'pages go'} to Archived. "
        if asked:
            text += (
                f"{asked} {'question' if asked == 1 else 'questions'} waiting for an answer will "
                "be set aside, and the agents that asked are told; they come back when "
                "you unarchive."
            )
        else:
            text += "No questions are waiting for an answer. Unarchive brings the pages back."
        body = (
            _CONNECT_CSS + '<div class="cx"><section class="archive-sheet">'
            f"<h2>Archive &lsquo;{escape(title)}&rsquo;?</h2><p>{escape(text)}</p>"
            f'<form method="post" action="/f/{ident}/archive" class="row">'
            '<input type="hidden" name="archived" value="1">'
            '<input type="hidden" name="confirm" value="1">'
            '<button class="btn primary" type="submit">Archive</button>'
            f'<a class="btn" href="/f/{ident}">Cancel</a></form>'
            "</section></div>"
        )
        return HTMLResponse(
            _shell("Archive folder", body),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.post("/f/{folder_id}/archive")
    def folder_archive(
        folder_id: str,
        request: Request,
        archived: str = Form("1"),
        confirm: str = Form(""),
        person: people.Person = people.REQUIRE_OWNER,
    ):
        """Archive a folder and its pages (questions set aside, agents told), or unarchive it.
        Archiving without `confirm` changes nothing and sends him to the sheet."""
        _same_origin_write(request)
        _fid, owner, slug, _title, _archived = _folder_or_404(folder_id)
        if archived == "1" and confirm != "1":
            return RedirectResponse(f"/f/{folder_id}/archive", status_code=303)
        store.set_folder_archived(
            db, owner, slug, archived == "1", confirm=True, actor=person.id
        )
        return RedirectResponse("/", status_code=303)

    def _hub_questions(artifact_id: str, agent: str, person: people.Person):
        """The hub's questions on this page for this reader, or None when none can stand on
        it for them: they are the owner's, and need whoever answers to be signed in."""
        if not person.is_owner or people.verified_id(person) is None:
            return None
        if hubpage.office_of(agent) is None:
            return None
        return hubpage.questions(db, artifact_id, agent)

    def conn_current(artifact_id: str):
        with db.connect() as conn:
            return conn.execute(
                "select current_version from artifact"
                " where id = %s and deleted_at is null",
                (artifact_id,),
            ).fetchone()

    @router.get("/a/{artifact_id}/current")
    def current_version(
        artifact_id: str,
        since: int = -1,
        wait: float = Query(0, ge=0, le=_MAX_WATCH_SECONDS),
        person: people.Person = people.CURRENT,
    ) -> dict:
        """Which version of this page is live, HELD until it is not `since`.

        homelab-ij8.74, Jeremy's own ruling on 19 Sep: a page republished while
        he is reading it should TELL him and wait, not refresh under him. This
        is the fact his open tab watches; the offer, and the waiting for his
        word, are gallery.js's.

        A HELD REQUEST, not a poll, and the bead says so: "the event feed
        already carries a held request that answers the moment something
        changes, and this is a reader-side use of the same machinery agents
        use". A tab therefore learns within a second of a republish while
        costing one row read every half second it is actually open, and
        gallery.js keeps its own rule of having no timer in it at all.

        Returns as soon as the version differs, when the hold runs out (the
        caller simply asks again), or the instant the pod is asked to stop --
        a rollout must never wait out somebody's browser.

        Bounded like the agent-facing waiter: past `_MAX_WATCHERS` held reads
        this answers at once rather than queueing, because an answer now is
        always better than a thread later.
        """
        access.require_page_read(db, person, artifact_id)
        row = conn_current(artifact_id)
        if row is None:
            raise HTTPException(404, "no such page")
        if wait <= 0 or int(row[0]) != since or not _watchers.acquire(blocking=False):
            return {"n": int(row[0])}
        try:
            deadline = time.monotonic() + wait
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or events.wait_for_shutdown(min(0.5, remaining)):
                    break
                row = conn_current(artifact_id)
                if row is None or int(row[0]) != since:
                    break
        finally:
            _watchers.release()
        return {"n": int(row[0]) if row else since}

    @router.get("/a/{artifact_id}/comments-live")
    def comments_live(
        request: Request,
        artifact_id: str,
        since: str = "",
        wait: float = Query(0, ge=0, le=_MAX_WATCH_SECONDS),
        comments_scope: str = Query("this", alias="comments", pattern="^(this|all)$"),
        comments_older: str = Query("", alias="older", max_length=100),
        person: people.Person = people.CURRENT,
    ) -> dict:
        """The comments panel as it is now, HELD until it is not what `since` says.

        9 Nov 2026, Jeremy: an agent's new threads, replies and settles did not
        appear on a page he had open. Only a republish was watched (`/current`),
        and a comment change is not a new version, so the panel, its count and
        the marks painted in the frame stayed as the page first drew them until
        he reloaded. This is the same held read for the comments: it answers the
        moment `comments.signature` moves, with the server-rendered panel, the
        count and the marks, so the page does no rendering of its own and a
        thread looks exactly as it does after a reload. `{"same": true}` when the
        hold runs out with nothing new (the caller asks again)."""
        access.require_page_read(db, person, artifact_id)
        with db.connect() as conn:
            row = conn.execute(
                "select comments_default from artifact"
                " where id = %s and deleted_at is null",
                (artifact_id,),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "no such page")
        sig = comments.signature(db, artifact_id, unsent_of=person.id)
        if since and wait > 0 and sig == since and _watchers.acquire(blocking=False):
            try:
                deadline = time.monotonic() + wait
                while sig == since:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or events.wait_for_shutdown(min(1.0, remaining)):
                        break
                    sig = comments.signature(db, artifact_id, unsent_of=person.id)
            finally:
                _watchers.release()
        if since and sig == since:
            return {"same": True, "sig": sig}
        return _comments_payload(
            request, artifact_id, row[0], comments_scope, comments_older, sig, person
        )

    @router.get("/a/{artifact_id}/live")
    def page_live(
        request: Request,
        artifact_id: str,
        since: int = -1,
        csig: str | None = None,
        qsig: str | None = None,
        wait: float = Query(0, ge=0, le=_MAX_WATCH_SECONDS),
        comments_scope: str = Query("this", alias="comments", pattern="^(this|all)$"),
        comments_older: str = Query("", alias="older", max_length=100),
        person: people.Person = people.CURRENT,
    ) -> dict:
        """ONE held read for an open tab: the page's version AND its comments.

        1 Dec 2026, Jeremy: pages loaded very slowly. Every open tab held two 25 s
        reads (`/current` and `/comments-live`) on the gallery host, and the
        proxy speaks HTTP/1.1 only, so Chrome's six connections per host were all
        taken by three tabs and a new page waited up to 25 s for a free one. This
        answers the moment EITHER moves: `n` is always the live version; with
        `csig` given (the comment signature the tab drew; "" means "send me the
        panel now") the comment half is watched too and, when it differs, the
        reply carries what `/comments-live` carries (`sig`, `panel`, `open`,
        `marks`); `same: true` otherwise. Without `csig` only the version is
        watched (a page with no comments panel). With `qsig` the hub's questions on
        the page are watched as well, and `asks` carries their cards when they differ.
        The two older routes stay as they were, for cached scripts and agents."""
        access.require_page_read(db, person, artifact_id)
        row = conn_current(artifact_id)
        if row is None:
            raise HTTPException(404, "no such page")
        n = int(row[0])
        sig = (
            comments.signature(db, artifact_id, unsent_of=person.id)
            if csig is not None
            else ""
        )
        if qsig is not None:
            with db.connect() as conn:
                its = conn.execute(
                    "select agent from artifact"
                    " where id = %s and archived_at is null and deleted_at is null",
                    (artifact_id,),
                ).fetchone()
            agent = its[0] if its else ""

        def asked():
            return (
                _hub_questions(artifact_id, agent, person) if qsig is not None else None
            )

        hub = asked()

        def moved() -> bool:
            # "" is "the panel now", never held
            return (
                n != since
                or (csig is not None and (not csig or sig != csig))
                or (hub is not None and hubpage.signature(hub) != qsig)
            )

        if wait > 0 and not moved() and _watchers.acquire(blocking=False):
            try:
                deadline = time.monotonic() + wait
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or events.wait_for_shutdown(min(0.5, remaining)):
                        break
                    cur = conn_current(artifact_id)
                    if cur is None:
                        break
                    n = int(cur[0])
                    if csig is not None:
                        sig = comments.signature(db, artifact_id, unsent_of=person.id)
                    hub = asked()
                    if moved():
                        break
            finally:
                _watchers.release()
        out: dict = {"n": n}
        if hub is not None and hubpage.signature(hub) != qsig:
            out["asks"] = {
                "sig": hubpage.signature(hub),
                "cards": [
                    _fragment(request, card)
                    for _, card in _hub_cards(
                        hub, artifact_id, datetime.now(UTC), person.id
                    )
                ],
            }
        if csig is None:
            return out
        if csig and sig == csig:
            return {**out, "same": True, "sig": sig}
        with db.connect() as conn:
            drow = conn.execute(
                "select comments_default from artifact"
                " where id = %s and deleted_at is null",
                (artifact_id,),
            ).fetchone()
        if drow is None:
            raise HTTPException(404, "no such page")
        return {
            **out,
            **_comments_payload(
                request,
                artifact_id,
                drow[0],
                comments_scope,
                comments_older,
                sig,
                person,
            ),
        }

    def _comments_payload(
        request: Request,
        artifact_id: str,
        comments_default,
        comments_scope: str,
        comments_older: str,
        sig: str,
        person: people.Person,
    ) -> dict:
        rows = _page_comment_rows(artifact_id, person)
        everywhere = (
            comments.across_pages(
                db,
                include_resolved=True,
                older=comments_older,
                read_clause=access.page_read_clause(person),
                unsent_of=person.id,
            )
            if comments_scope == "all"
            else None
        )
        return {
            "sig": sig,
            "panel": _fragment(
                request,
                _render_comments(
                    rows,
                    artifact_id,
                    everywhere,
                    db=db,
                    comments_default=comments_default,
                    reader=person.id,
                ),
            ),
            "open": sum(
                1 for c in rows if c.thread_root is None and c.resolved_at is None
            ),
            "marks": comments.marks_for_page(db, artifact_id, unsent_of=person.id),
        }

    def _page_comment_rows(artifact_id: str, person: people.Person) -> list:
        # The drawer is about the page: a thread under a decision's note lives
        # under that decision, never in the drawer or its count.
        return [
            c
            for c in comments.list_for_artifact(
                db, artifact_id, include_resolved=True, unsent_of=person.id
            )
            if (c.anchor or {}).get("kind") != "decision"
        ]

    def _open_round(artifact_id: str, changes: str):
        """The open review's round when it is round 2 or later, and the base
        version the frame's changes view is drawn against (None when he turned
        the changes off, or there is nothing to draw them against).

        (review, round, changes_from), or (None, None, None)."""
        with db.connect() as conn:
            found = conn.execute(
                "select id from decision where artifact_id = %s and kind = 'review'"
                " and answer is null and closed_at is null"
                " order by created_at desc limit 1",
                (artifact_id,),
            ).fetchone()
            rnd = decisions.current_round(conn, found[0]) if found else None
        if rnd is None or rnd.n < 2:
            return None, None, None
        base = rnd.base_version if changes != "0" else None
        return found[0], rnd, base

    def _version_view(
        artifact_id: str, version: int, live_n: int
    ) -> tuple[int | None, int | None] | None:
        """The frame pass for the page view of ONE version from History (runcove-5t3oj.56):
        `(version to pin, version to mark against)`, or None for a version the page does not
        have. The live version is the live page (no pin), so it keeps its runtime; an older one
        is pinned and served inert. Marked against the version before it, when there is one."""
        with db.connect() as conn:
            have = {
                n
                for (n,) in conn.execute(
                    "select n from version where artifact_id = %s and n in (%s, %s)"
                    " and status = 'live'",
                    (artifact_id, version, max(version - 1, 1)),
                ).fetchall()
            }
        if version not in have:
            return None
        base = version - 1 if version > 1 and version - 1 in have else None
        return (None if version == live_n else version), base

    def _bodies(artifact_id: str, ns: list[int]) -> dict[int, str]:
        with db.connect() as conn:
            live = {
                n
                for (n,) in conn.execute(
                    "select n from version where artifact_id = %s"  # noqa: S608 -- placeholders only
                    f" and n in {in_list(ns)} and status = 'live'",
                    (artifact_id, *ns),
                ).fetchall()
            }
            return store.version_bodies(conn, artifact_id, sorted(live))

    @router.head("/a/{artifact_id}", include_in_schema=False)
    def detail_head(artifact_id: str, request: Request) -> Response:
        # Only a mangled link is answered: a HEAD of a clean address was a 405 (this route
        # serves GET) and stays one, so a HEAD tells nothing about whether the id exists.
        moved = _link_with_junk(artifact_id, request)
        if moved is None:
            raise HTTPException(405, "Method Not Allowed", headers={"Allow": "GET"})
        return moved

    @router.get("/a/{artifact_id}", response_class=HTMLResponse)
    def detail(
        artifact_id: str,
        request: Request,
        # "This page" or "All pages" in the comments drawer (homelab-ij8.18).
        # A query parameter rather than a separate route, because it is a
        # filter on a panel that is already open: the fragment #comments keeps
        # the drawer open across the round trip, and the result is a URL he can
        # keep, which a script-driven toggle would not be.
        comments_scope: str = Query("this", alias="comments", pattern="^(this|all)$"),
        # With all pages listed: which lot of conversations (`comments.across_pages`).
        comments_older: str = Query("", alias="older", max_length=100),
        # Round 2 and later open on what changed; "0" is his Hide changes.
        changes: str = Query("1", pattern="^(0|1)$"),
        # "Show marks" on the changed-since strip: the marks view (underline and strike-through)
        # of the span from this version to the live one, on any page, not only in a round.
        marks: int | None = Query(None, ge=1, le=10**9),
        # One version of the page, with its changes marked against the version before it: the
        # link on each row of History (runcove-5t3oj.56, slice 7).
        version: int | None = Query(None, ge=1, le=10**9),
        person: people.Person = people.CURRENT,
    ) -> Response:
        # A link a chat app glued punctuation onto: on syntax alone, before any lookup.
        moved = _link_with_junk(artifact_id, request)
        if moved is not None:
            return moved
        access.require_page_read(db, person, artifact_id)
        # Look the artifact up rather than framing whatever the URL said: an
        # unchecked id renders a frame pointing at an invented subdomain, and
        # the title is wanted on the page anyway.
        with db.connect() as conn:
            row = conn.execute(
                "select title, read_token, agent, archived_at, updated_at,"
                " current_version, agents_can_read, deleted_at, comments_default,"
                " folder_id from artifact where id = %s",
                (artifact_id,),
            ).fetchone()
            trail = _folder_trail(conn, person.id, artifact_id, row[9]) if row else []
        if row is None:
            raise HTTPException(404, "no such page")
        # A version from History: the page must be one this person may read (the one
        # predicate, as History is) and the version one it has; either is the same 404.
        seen_version = None
        if version is not None:
            with db.connect() as conn:
                may = row[7] is None and access.person_may_read(
                    conn, person.id, artifact_id
                )
            seen_version = (
                _version_view(artifact_id, version, int(row[5])) if may else None
            )
            if seen_version is None:
                raise HTTPException(404, "no such page")
        # He has opened it: the wall stops calling it unread, and its agent can
        # see that he has (homelab-ij8.103).
        # What he had seen before this visit: a reply under his note is "new"
        # against it, and mark_read is about to move it.
        with db.connect() as conn:
            prev = conn.execute(
                "select read_at, read_version from page_read"
                " where artifact_id = %s and person = %s",
                (artifact_id, person.id),
            ).fetchone()
            page_theme_choice = pagetheme.get(conn, person.id)
            strip_on = changestrip.wanted(conn, person.id, artifact_id)
            wall_is_on = changestrip.wall_on(conn, person.id)
        prev_read_at = prev[0] if prev else None
        # The VERSION he had read before this visit, kept before mark_read moves it: the strip
        # says what changed since then.
        prev_read_version = prev[1] if prev else None
        # Looking at an OLDER version in History is not reading the page as it is now: it
        # records no read and counts no view.
        older = seen_version is not None and seen_version[0] is not None
        if not older:
            store.mark_read(db, artifact_id, person.id)
        # A reader of the page (runcove-5t3oj.158.1): this request's own connections are
        # closed here, and the route is sync, as `pageviews.record` asks. Not a deleted page.
        if row[7] is None and not older:
            pageviews.record(db, artifact_id, pageviews.OWNER, "")
        # Open or answered-but-not-closed decisions: a closed one is the agent
        # saying it no longer needs an answer, so it has nothing left to show
        # here -- unless he left a note and a thread grew under it, which is a
        # conversation and stays readable.
        every_row = decisions.list_for_artifact(
            db, artifact_id, include_answered=True, include_closed=True
        )
        # A form decision is not drawn until the gallery can submit it (forms, slice 2).
        every_row = [r for r in every_row if r.kind != "form"]
        # SET ASIDE (open, the page archived): no card while the page is away; he
        # cannot answer it, and it comes back on unarchive. Answered ones still show.
        decision_rows = [
            r for r in every_row if r.closed_at is None and not r.set_aside
        ]
        note_threads = comments.note_threads(db, artifact_id)
        shown_rows = decision_rows + [
            r
            for r in every_row
            if r.closed_at is not None and r.answer and r.id in note_threads
        ]
        # Read BEFORE the rows: a change landing between the two is then seen by
        # /live.js as newer than what the page drew, never missed.
        csig = comments.signature(db, artifact_id, unsent_of=person.id)
        comment_rows = _page_comment_rows(artifact_id, person)
        # ROUND 2 AND LATER (page review step 4): the frame opens on what
        # changed since the version he sent back, and the card says the round,
        # offers Hide/Show changes and lists his earlier marks. The fallback
        # reason is read here, with the same cached call the frame makes, so
        # it is on the card with scripts off.
        review_id, rnd, changes_from = _open_round(artifact_id, changes)
        round_view = None
        asked = None
        if rnd is not None:
            live_n = int(row[5])
            wanted = [live_n] + ([changes_from] if changes_from is not None else [])
            bodies = _bodies(artifact_id, wanted)
            reason = None
            if changes_from is not None and changes_from in bodies:
                _doc, reason = pagediff.render_changes_safely(
                    bodies[changes_from], bodies.get(live_n, "")
                )
            else:
                changes_from = None
            # The same list of parts as the strip, for the round's own span.
            round_parts = (
                changestrip.span(db, artifact_id, rnd.base_version, live_n)
                if rnd.base_version is not None
                else None
            )
            asked = next(
                (r.created_at for r in decision_rows if r.id == review_id), None
            )
        # A review that closed between the two reads has no round view.
        if rnd is not None and asked is not None:
            round_view = {
                review_id: {
                    "artifact_id": artifact_id,
                    "n": rnd.n,
                    "on": changes_from is not None,
                    "base": changes_from,
                    "reason": reason,
                    "parts": round_parts,
                    "carried": comments.carried_marks(
                        comment_rows, rnd.n, asked, bodies.get(live_n, "")
                    ),
                }
            }
        # A version from History is marked against the version before it, whatever a review's
        # own toggle says: the round's changes are then not what the frame shows.
        if seen_version is not None:
            changes_from = seen_version[1]
            for shown_round in (round_view or {}).values():
                shown_round["on"], shown_round["base"] = False, None
        # THE STRIP (runcove-5t3oj.56, slice 5): what changed since the version he had read
        # before this visit, from the same part diff `/changes` gives agents. A marks view he
        # asked for ("Show marks") is the span from that version, and the strip then stays to
        # turn it off. A page in a round that is already showing its changes keeps those.
        strip_html = ""
        live_now = int(row[5]) if row[5] is not None else None
        if seen_version is not None:
            base = seen_version[1]
            strip_html = history.strip_html(
                artifact_id,
                version,
                live_now,
                base,
                changestrip.span(db, artifact_id, base, version)
                if base is not None
                else None,
            )
        marks_view = (
            changestrip.span(db, artifact_id, marks, live_now)
            if row[7] is None
            and live_now is not None
            and changes_from is None
            and marks is not None
            and seen_version is None
            else None
        )
        if marks_view is not None:
            changes_from = marks
            strip_html = changestrip.strip_html(artifact_id, marks_view, marks_on=True)
        if (
            not strip_html
            and seen_version is None
            and changes_from is None
            and strip_on
            and row[7] is None
            and live_now is not None
            and prev_read_version is not None
            and prev_read_version < live_now
        ):
            shown_view = changestrip.span(
                db, artifact_id, int(prev_read_version), live_now
            )
            if changestrip.worth_showing(shown_view):
                strip_html = changestrip.strip_html(
                    artifact_id, shown_view, marks_on=False
                )
        # THE DATA'S AGE (live pages, data sets): when a data set behind this page last changed,
        # for the viewer's own read of it. Written by an agent through `datasets/<name>`.
        with db.connect() as data_conn:
            data_changed = pagedb.datasets_changed(data_conn, artifact_id)
        if data_changed:
            strip_html += (
                '<div class="col top"><p class="data-updated" id="artifact-data-updated">'
                f"Data updated {escape(_when(data_changed))}</p></div>"
            )
        presence = {
            r.id: found
            for r in decision_rows
            if getattr(r, "kind", "") == "review"
            and r.answer in (None, "c")
            and r.closed_at is None
            and (found := decisions.round_presence(db, row[2], r.id)) is not None
        }
        with db.connect() as conn:
            page_owners = agents.page_owners(conn, row[2])
            app_hosts = {
                who: found
                for r in shown_rows
                for who in (
                    r.recorded_by if r.answer_source == decisions.MCP_SOURCE else None,
                    r.asked_by,
                )
                if who and (found := agents.shown(conn, who)).via is not None
            }
        hub_copies = (
            _hub_questions(artifact_id, row[2], person)
            if row[3] is None and row[7] is None
            else None
        )
        rounds = decisions.current_round_numbers(
            db, [r.id for r in every_row if getattr(r, "kind", "") == "review"]
        )
        asks_above, settled_below = _render_decisions(
            shown_rows,
            hub=_hub_cards(hub_copies, artifact_id, datetime.now(UTC), person.id)
            if hub_copies is not None
            else None,
            person=person.id,
            note_threads=note_threads,
            prev_read_at=prev_read_at,
            round_view=round_view,
            presence=presence,
            page_owners=page_owners,
            app_hosts=app_hosts,
            routes=listening.for_decisions(
                db,
                row[2],
                [
                    r.id
                    for r in shown_rows
                    if getattr(r, "kind", "question") == "question" and r.answer is None
                ],
            ),
            outcomes=decisions.outcomes_for_artifact(db, artifact_id),
            held_count=(
                holds.held_count(db, artifact_id, person.id)
                if any(
                    getattr(r, "kind", "") == "review"
                    and r.answer is None
                    and r.closed_at is None
                    for r in decision_rows
                )
                else 0
            ),
            shown_version=row[5],
            rounds=rounds,
        )
        # A fresh pass per view, good once and for minutes (homelab-ij8.101), minted only
        # on a page Jeremy's Authelia session can load. It travels in the iframe's src, and
        # the CONTENT app's Referrer-Policy: no-referrer keeps it out of a Referer; spent on
        # first load, it is worthless afterwards anyway. The response is no-store (below):
        # an HTML page carrying a single-use pass must never be replayed from a cache.
        # The frame shows the LIVE page (no version, no changes view) only then does it carry the
        # runtime marker gallery.js needs before it answers a renewal: a page script cannot get a
        # live pass out of a frame that is showing a round, `?marks=` or an older version.
        runtime_marker = (
            ' data-runtime="1"'
            if (seen_version[0] if seen_version else None) is None
            and changes_from is None
            else ""
        )
        src = escape(
            content_url(
                artifact_id,
                frame_pass.mint(
                    db,
                    artifact_id,
                    version=seen_version[0] if seen_version else None,
                    changes_from=changes_from,
                    person=person.id,
                    session=person.session,
                ),
            )
        )
        # Sandboxed with no allow-top-navigation*, no allow-forms, no allow-modals: an agent's
        # page must never be able to navigate Jeremy's signed-in gallery tab out from under him
        # (e.g. to a fake sign-in page) or pop a dialog over it. allow-same-origin is safe here
        # because the frame is cross-origin to the gallery (its own <id>.<domain> origin), and it
        # needs its own origin for the content app's `connect-src 'self'`.
        sandbox = "allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox"
        # The title carries the actions now, in a menu, the way the reference
        # does. The previous version put a "Rename or archive" fold at the
        # bottom of the page with unstyled form controls in it, which is what
        # Jeremy meant by "wow that ux is ugly" -- raw browser widgets beside a
        # page that had been designed.
        archived = row[3] is not None
        open_threads = sum(
            1 for c in comment_rows if c.thread_root is None and c.resolved_at is None
        )
        last_by = {
            c.thread_root or c.id: c.author_kind
            for c in comment_rows
            if not c.deleted_at
        }
        # Threads with something in them the reader still has to send (as the list says).
        to_send = {c.thread_root or c.id for c in comment_rows if c.held}
        if to_send:
            with db.connect() as conn:
                if not holds.why_unsent(conn, artifact_id, person.id):
                    to_send = set()
        for_him = sum(
            1
            for c in comment_rows
            if c.thread_root is None
            and c.resolved_at is None
            and (last_by.get(c.id) == "agent" or c.id in to_send)
        )
        # Only when he asks for it. `across_pages` reads the CURRENT BODY of
        # every page that has a quoting comment, to say whether each quote is
        # still there, and doing that on every page view to render a drawer
        # nobody opened would be a real cost for no answer.
        everywhere = (
            comments.across_pages(
                db,
                include_resolved=True,
                older=comments_older,
                read_clause=access.page_read_clause(person),
                unsent_of=person.id,
            )
            if comments_scope == "all"
            else None
        )
        menu = _page_menu(
            artifact_id,
            row[0],
            row[2],
            archived,
            _when(str(row[4])) if row[4] else "just now",
            agents_can_read=row[6],
            shared=store.share_token(db, artifact_id) is not None,
            readers=tuple(store.readers_of(db, artifact_id)) if not row[6] else (),
            changes=(strip_on, wall_is_on),
            page_theme=page_theme_choice,
            pdf_href=(
                f"/a/{artifact_id}/pdf"
                + (f"?version={seen_version[0]}" if older else "")
                if pdfs.available()
                else None
            ),
        )
        qsig = (
            f' data-qsig="{hubpage.signature(hub_copies)}"'
            if hub_copies is not None
            else ""
        )
        return HTMLResponse(
            _shell(
                row[0],
                f"{strip_html}"
                f"{f'''<div class="col top">{asks_above}</div>''' if asks_above else ''}"
                f'<div class="sheet" id="artifact-sheet"'
                # WHICH VERSION IS IN FRONT OF HIM. gallery.js compares this
                # with what the server says is current and offers the new one
                # rather than swapping it (homelab-ij8.74, his own ruling).
                f' data-version="{int(row[5])}" data-csig="{csig}"'
                f"{_has(_stored(every_row, note_threads, rounds, person.id))}"
                f'{qsig}><iframe id="artifact-frame"'
                f"{runtime_marker}"
                f' src="{src}" sandbox="{sandbox}" title="{escape(row[0])}"></iframe></div>'
                f"{f'''<div class="col">{settled_below}</div>''' if settled_below else ''}"
                # No Submit bar on a page that is archived or binned: nothing there can
                # take an answer.
                f"{'' if row[3] is not None or row[7] is not None else forms_ui.block(db, artifact_id, person.id)}"
                # AFTER the page, with the settled decisions. A conversation
                # about a page is read once you have read the page; putting it
                # above would be the mistake Jeremy already named about the
                # questions -- "it feels odd to have the questions at the top".
                f"{_render_comments(comment_rows, artifact_id, everywhere, db=db, comments_default=row[8], reader=person.id)}"
                f"{_rename_dialog(artifact_id, row[0])}"
                f"{_link_dialog(artifact_id)}"
                # The open marks /comments.js posts into the frame to be
                # painted: quote and anchor only, never the note, escaped for
                # an inline script so a quote cannot end the block. A JSON DATA
                # block, never executed (so the CSP's script-src does not apply
                # to it), and outside the comments panel, which stays
                # script-free markup.
                '<script type="application/json" id="artifact-marks">'
                f"{_script_json(comments.marks_for_page(db, artifact_id, unsent_of=person.id))}</script>",
                # gallery.js reads the content origin straight off this iframe's own
                # `src` -- fixed ids, not a class selector, so a future second iframe
                # on this page could never be mistaken for this one.
                scripts=(
                    '<script src="/gallery.js" defer></script>'
                    '<script src="/comments.js" defer></script>'
                    '<script src="/live.js" defer></script>'
                ),
                # The bar carries the title menu AND the comments control, which
                # is how the reference groups them: its page bar holds the title
                # with its chevron on the left and a ButtonGroup labelled
                # "Comments" among the controls on the right.
                title_html=_crumbs(trail, menu),
                # Right side, in the reference's order: comments, share, full
                # screen (revealed by script), then the profile.
                actions=(
                    '<span class="acts">'
                    + _comments_button(artifact_id, open_threads, for_him)
                    + _share_button(artifact_id)
                    + _FS_BUTTON
                    + "</span>"
                ),
                bleed=True,
                full=True,
                head=icons.head_html(db, artifact_id),
            ),
            headers={**_saveable_headers(), "cache-control": "no-store"},
        )

    @router.get("/a/{artifact_id}/manifest.json")
    def page_manifest(
        artifact_id: str, person: people.Person = people.CURRENT
    ) -> Response:
        """What a phone reads to save this page as an app: for a reader of the page only."""
        access.require_page_read(db, person, artifact_id)
        body = icons.manifest(db, artifact_id)
        if body is None:
            raise HTTPException(404, "no such page")
        return Response(
            body,
            media_type="application/manifest+json",
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    def _share_response(
        artifact_id: str,
        person: people.Person,
        note: str = "",
        minted: tuple[str, str] | None = None,
    ) -> HTMLResponse:
        with db.connect() as conn:
            row = conn.execute(
                "select title from artifact where id = %s and deleted_at is null",
                (artifact_id,),
            ).fetchone()
            has_db = row is not None and (
                pagedb.rules_in_force(conn, artifact_id) is not None
            )
        if row is None:
            raise HTTPException(404, "no such page")
        share = store.share_token(db, artifact_id)
        return HTMLResponse(
            _subpage_shell(
                artifact_id,
                person,
                row[0],
                "Share a page",
                "Share",
                _share_page(
                    artifact_id,
                    row[0],
                    store.share_token(db, artifact_id),
                    note,
                    people=email_share.people(db, artifact_id),
                    mail_on=mail.enabled(),
                    opens={
                        s["email"]: s["opens"]
                        for s in pageviews.report(db, artifact_id, 1)["shares"]
                    },
                    links_html=_links_section(
                        artifact_id,
                        share is not None,
                        links.listing(db, artifact_id) if has_db else [],
                        hosts.link_origin(),
                        has_db,
                        minted,
                    ),
                ),
                scripts='<script src="/connect.js" defer></script>',
            ),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.get("/a/{artifact_id}/history", response_class=HTMLResponse)
    def history_page(
        artifact_id: str, person: people.Person = people.CURRENT
    ) -> HTMLResponse:
        """Each version of a page, newest first: when, who, the note and the parts it changed,
        and a link to see that version with its changes marked (runcove-5t3oj.56, slice 7). A
        page this person may not read is the same 404 as one that is not there. Never switched
        off; read-only; the agent's twin is `GET /api/v1/pages/{id}/versions`."""
        with db.connect() as conn:
            row = conn.execute(
                "select title from artifact where id = %s and deleted_at is null",
                (artifact_id,),
            ).fetchone()
            may = row is not None and access.person_may_read(
                conn, person.id, artifact_id
            )
        if row is None or not may:
            raise HTTPException(404, "no such page")
        try:
            rows = store.history_versions(db, artifact_id)
        except store.NotFound as exc:
            raise HTTPException(404, "no such page") from exc
        return HTMLResponse(
            _subpage_shell(
                artifact_id,
                person,
                row[0],
                "History",
                "History",
                history.page_html(
                    artifact_id, row[0], rows, can_restore=person.is_owner
                ),
            ),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.post("/a/{artifact_id}/restore-version")
    def history_restore(
        artifact_id: str,
        request: Request,
        version: int = Form(..., ge=1),
        if_revision: str = Form(..., max_length=200),
        person: people.Person = people.REQUIRE_OWNER,
    ):
        """Bring an older version back as a NEW version of the page (the owner's, any page): the
        twin of `POST /api/v1/pages/{id}/restore-version`, over the same `store.restore`. The page keeps
        its agent, who is told with a `page_restored` event. The revision is the one the History
        view was drawn with: a page that moved on since is refused, not overwritten."""
        _same_origin_write(request)
        access.require_page_read(db, person, artifact_id)
        try:
            published = store.restore(
                db,
                None,
                artifact_id,
                version,
                if_revision,
                session=f"{person.id}/gallery",
                by=person.id,
            )
        except store.NotFound as exc:
            raise HTTPException(404, "no such page or version") from exc
        except store.RestoreLive as exc:
            raise HTTPException(
                422,
                f"version {version} is the live version, or reads exactly as it: nothing to restore",
            ) from exc
        except store.RevisionMismatch as exc:
            raise HTTPException(
                409, "the page moved on since this list was drawn; reload it"
            ) from exc
        except (
            store.SecretFound,
            store.ScanFailed,
            store.BodyTooLarge,
            store.NotAPage,
            store.InvalidText,
        ) as exc:
            raise HTTPException(
                422, "that version can no longer be stored as a new version"
            ) from exc
        except packing.PackError as exc:
            raise HTTPException(
                500, f"version {version} cannot be rebuilt from storage"
            ) from exc
        if not published.unchanged:
            with db.connect() as conn:
                body = store.version_bodies(conn, artifact_id, [published.version])[
                    published.version
                ]
            thumbs.render_in_background(db, published.id, published.version, body)
            partchanges.in_background(db, published.id, published.version)
        return RedirectResponse(f"/a/{artifact_id}", status_code=303)

    @router.get("/a/{artifact_id}/pdf")
    def pdf_download(
        artifact_id: str,
        version: str | None = None,
        paper: str | None = None,
        orientation: str | None = None,
        theme: str | None = None,
        person: people.Person = people.CURRENT,
    ) -> Response:
        """A PDF of a page this person may read, as the page view shows it: the twin of
        `GET /api/v1/pages/{id}/pdf`, over the same `pdfs` (runcove-5t3oj.159.3). The
        parameters are checked before anything is read; a theme not asked for is the
        person's own page theme (`pagetheme`), light when they follow the device. A page
        this person may not read is the same 404 as one that is not there. Made on
        demand, kept nowhere, never a view; the turn is shared with this person's own
        screenshots. A plain link, so it works with scripts off."""
        try:
            n, request = pdfs.request_from(
                artifact_id, version, paper, orientation, theme
            )
            # The person's read, here as on every gallery page route (the guard in
            # tests/test_gallery_person_read.py looks for it); `pdfs` checks it again.
            access.require_page_read(db, person, artifact_id)
            if theme is None:
                with db.connect() as conn:
                    chosen = pagetheme.get(conn, person.id)
                if chosen == "dark":
                    request = renderwire.pdf_request(
                        request.paper, request.orientation, chosen
                    )
            made = pdfs.take_for_person(db, person.id, artifact_id, n, request)
        except pdfs.PdfRefused as exc:
            if exc.status == 404:
                raise HTTPException(404, "no such page") from None
            return _pdf_refused(artifact_id, exc.status, exc.detail, exc.headers)
        except pdfs.PdfBusy as exc:
            return _pdf_refused(
                artifact_id, 503, str(exc), {"retry-after": str(exc.retry_after)}
            )
        return Response(
            made.pdf,
            media_type="application/pdf",
            headers=pdfs.response_headers(made),
        )

    @router.get("/a/{artifact_id}/stats", response_class=HTMLResponse)
    def readers_page(
        artifact_id: str, person: people.Person = people.REQUIRE_OWNER
    ) -> HTMLResponse:
        """Who has read a page: the owner's twin of the agent's stats route. Unscoped (the
        gallery is his); one query path, `pageviews.report`."""
        with db.connect() as conn:
            row = conn.execute(
                "select title from artifact where id = %s and deleted_at is null",
                (artifact_id,),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "no such page")
        return HTMLResponse(
            _subpage_shell(
                artifact_id,
                person,
                row[0],
                "Readers",
                "Readers",
                _readers_page(pageviews.report(db, artifact_id, 30), row[0]),
            ),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.get("/a/{artifact_id}/share", response_class=HTMLResponse)
    def share_page(
        artifact_id: str, person: people.Person = people.REQUIRE_OWNER
    ) -> HTMLResponse:
        return _share_response(artifact_id, person)

    @router.post("/a/{artifact_id}/share", response_class=HTMLResponse)
    def share_start(
        artifact_id: str,
        request: Request,
        person: people.Person = people.REQUIRE_OWNER,
    ) -> HTMLResponse:
        """His deliberate act, and only his: there is no agent route for it."""
        _same_origin_write(request)
        if store.start_sharing(db, artifact_id) is None:
            raise HTTPException(404, "no such page")
        return _share_response(
            artifact_id,
            person,
            note="Link created. Copy it and send it to whoever should read the page.",
        )

    @router.post("/a/{artifact_id}/share/email", response_class=HTMLResponse)
    def share_email(
        artifact_id: str,
        request: Request,
        email: str = Form(""),
        person: people.Person = people.REQUIRE_OWNER,
    ) -> HTMLResponse:
        """His act only: send one person their own link (homelab-ij8.16)."""
        _same_origin_write(request)
        address = email_share.clean_email(email)
        if address is None:
            return _share_response(
                artifact_id, person, note="That doesn't look like an email address."
            )
        with db.connect() as conn:
            row = conn.execute(
                "select title from artifact where id = %s and deleted_at is null",
                (artifact_id,),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "no such page")
        if not mail.enabled():
            return _share_response(artifact_id, person, note="Email isn't set up yet.")
        share, token = email_share.create(db, artifact_id, address)
        link = store.email_share_url(artifact_id, token)
        try:
            mail.send(
                address,
                textvars.render("{{Owner_name}} shared \u201c")
                + f"{row[0]}\u201d with you",
                textvars.render("{{Owner_name}} has shared a page with you: ")
                + f"{row[0]}\n\n"
                + f"Open it here: {link}\n\n"
                "The first time you open it on a device:\n"
                "1. Open the link above.\n"
                '2. Press "Email me a code".\n'
                "3. Type the code from the second email. It works for "
                f"{email_share.CODE_MINUTES} minutes.\n\n"
                "The link is yours: forwarding this email won't let anyone else "
                "open it.",
            )
        except mail.MailFailed:
            email_share.withdraw(db, artifact_id, share.id)
            return _share_response(
                artifact_id,
                person,
                note="The email could not be sent, so nothing was shared. Try again.",
            )
        return _share_response(
            artifact_id, person, note=f"Sent. {address} has their own link now."
        )

    @router.post(
        "/a/{artifact_id}/share/email/{share_id}/withdraw", response_class=HTMLResponse
    )
    def share_email_withdraw(
        artifact_id: str,
        share_id: str,
        request: Request,
        person: people.Person = people.REQUIRE_OWNER,
    ) -> HTMLResponse:
        _same_origin_write(request)
        done = email_share.withdraw(db, artifact_id, share_id)
        return _share_response(
            artifact_id,
            person,
            note=(
                "Withdrawn. Their link and every device they confirmed stop working now."
                if done
                else "They no longer had access."
            ),
        )

    @router.post("/a/{artifact_id}/share/links", response_class=HTMLResponse)
    def share_link_new(
        artifact_id: str,
        request: Request,
        label: str = Form("", max_length=200),
        person: people.Person = people.REQUIRE_OWNER,
    ) -> HTMLResponse:
        """A new contributor link (owner only). The address is on THIS answer and nowhere else:
        only the token's hash is stored, so a reload of the sheet cannot show it again."""
        _same_origin_write(request)
        origin = hosts.link_origin()
        if origin is None:
            return _share_response(
                artifact_id, person, note="No link host is set on this service."
            )
        try:
            _link_id, token = links.mint(db, artifact_id, label, person.id)
        except links.Refused as exc:
            if exc.status == 404:
                raise HTTPException(404, "no such page") from exc
            return _share_response(artifact_id, person, note=str(exc))
        return _share_response(
            artifact_id,
            person,
            minted=(label.strip(), f"{origin}/l/{artifact_id}#{token}"),
        )

    @router.post(
        "/a/{artifact_id}/share/links/{link_id}/withdraw", response_class=HTMLResponse
    )
    def share_link_withdraw(
        artifact_id: str,
        link_id: str,
        request: Request,
        person: people.Person = people.REQUIRE_OWNER,
    ):
        _same_origin_write(request)
        links.withdraw(db, artifact_id, link_id, person.id)
        return RedirectResponse(f"/a/{artifact_id}/share", status_code=303)

    @router.post("/a/{artifact_id}/share/stop", response_class=HTMLResponse)
    def share_stop(
        artifact_id: str,
        request: Request,
        person: people.Person = people.REQUIRE_OWNER,
    ) -> HTMLResponse:
        _same_origin_write(request)
        stopped = store.stop_sharing(db, artifact_id)
        return _share_response(
            artifact_id,
            person,
            note="Stopped. The link no longer works."
            if stopped
            else "It was not shared.",
        )

    def _readers_choice(
        artifact_id: str, person: people.Person, note: str = ""
    ) -> HTMLResponse:
        """His checklist of the agents that may read a page closed to agents: the twin of
        `PUT /api/v1/pages/{id}/readers`, over the same `store.set_readers`."""
        with db.connect() as conn:
            row = conn.execute(
                "select title, agent from artifact where id = %s and deleted_at is null",
                (artifact_id,),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "no such page")
        title, publisher = row
        chosen = set(store.readers_of(db, artifact_id))
        names = sorted(store.reader_candidates(db, publisher) | chosen)
        ident = escape(artifact_id)
        boxes = "".join(
            f'<label class="pick"><input type="checkbox" name="reader"'
            f' value="{escape(n)}"{" checked" if n in chosen else ""}><span>{escape(n)}</span></label>'
            for n in names
        )
        body = (
            _CONNECT_CSS
            + '<div class="cx">'
            + (f'<section><p class="ok">{escape(note)}</p></section>' if note else "")
            + f"<section><h2>Who can read {escape(title)}</h2>"
            f"<p>{escape(publisher)} publishes it and always reads it, and so do you. "
            "Ticking an agent closes the page to your other agents and lets that agent "
            "read it and comment; it cannot change the page. Each agent you add is told "
            f"it was shared with it, and {escape(publisher)} is told of the change.</p>"
            + (
                f'<form method="post" action="/a/{ident}/readers">{boxes}'
                '<div class="row"><button class="btn primary" type="submit">Save</button>'
                f'<a class="btn" href="/a/{ident}">Cancel</a></div></form>'
                if names
                else "<p>There is no other connected agent to choose.</p>"
            )
            + "</section></div>"
        )
        return HTMLResponse(
            _subpage_shell(
                artifact_id, person, title, "Who can read a page", "Who can read", body
            ),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.get("/a/{artifact_id}/readers", response_class=HTMLResponse)
    def readers_choice(
        artifact_id: str, person: people.Person = people.REQUIRE_OWNER
    ) -> HTMLResponse:
        return _readers_choice(artifact_id, person)

    @router.post("/a/{artifact_id}/readers", response_class=HTMLResponse)
    def readers_choice_do(
        artifact_id: str,
        request: Request,
        reader: Annotated[list[str], Form()] = [],  # noqa: B006 -- never mutated
        person: people.Person = people.REQUIRE_OWNER,
    ) -> HTMLResponse:
        """His wall, any page: the same replace-the-whole-list operation the publisher has."""
        _same_origin_write(request)
        if len(reader) > store.READERS_LIST_MAX or any(
            len(n) > store.READER_NAME_MAX for n in reader
        ):
            return _readers_choice(
                artifact_id,
                person,
                note=f"Not saved: at most {store.READERS_LIST_MAX} names, "
                f"each up to {store.READER_NAME_MAX} characters.",
            )
        try:
            stored = store.set_readers(db, artifact_id, reader, agent=None)
        except store.BadReaders as exc:
            return _readers_choice(artifact_id, person, note=f"Not saved: {exc}.")
        if stored is None:
            raise HTTPException(404, "no such page")
        return _readers_choice(
            artifact_id,
            person,
            note="Saved: "
            + (", ".join(stored) if stored else "no named readers")
            + ".",
        )

    def _move_page(
        artifact_id: str, person: people.Person, note: str = ""
    ) -> HTMLResponse:
        with db.connect() as conn:
            row = conn.execute(
                "select title, agent from artifact where id = %s and deleted_at is null",
                (artifact_id,),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "no such page")
        title, owner = row
        names = sorted(
            {m.agent for m in keys.machines(db) if m.revoked_at is None} - {owner}
        )
        ident = escape(artifact_id)
        options = "".join(
            f'<option value="{escape(n)}">{escape(n)}</option>' for n in names
        )
        body = (
            _CONNECT_CSS
            + '<div class="cx">'
            + (f'<section><p class="ok">{escape(note)}</p></section>' if note else "")
            + f"<section><h2>Move {escape(title)}</h2>"
            f"<p>It belongs to {escape(owner)}. Moving it keeps its address, its "
            "versions, its questions and its comments; the new agent is woken about "
            "it from now on and the old one stops being. Who wrote each version is "
            "kept as it was.</p>"
            + (
                f'<form method="post" action="/a/{ident}/move" class="row">'
                f'<select name="to" aria-label="Agent">{options}</select>'
                '<button class="btn primary" type="submit">Move it</button>'
                f'<a class="btn" href="/a/{ident}">Cancel</a></form>'
                if names
                else "<p>There is no other connected agent to move it to.</p>"
            )
            + "</section></div>"
        )
        return HTMLResponse(
            _subpage_shell(artifact_id, person, title, "Move a page", "Move", body),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.get("/a/{artifact_id}/move", response_class=HTMLResponse)
    def move_page(
        artifact_id: str, person: people.Person = people.REQUIRE_OWNER
    ) -> HTMLResponse:
        return _move_page(artifact_id, person)

    @router.post("/a/{artifact_id}/move", response_class=HTMLResponse)
    def move_page_do(
        artifact_id: str,
        request: Request,
        to: str = Form(""),
        person: people.Person = people.REQUIRE_OWNER,
    ) -> HTMLResponse:
        """His wall, any page (homelab-ij8.87): same operation the agents have."""
        _same_origin_write(request)
        try:
            old = store.transfer(db, artifact_id, to.strip(), agent=None)
        except store.NoSuchAgent:
            return _move_page(
                artifact_id, person, note=f"{to} is not a connected agent."
            )
        if old is None:
            raise HTTPException(404, "no such page")
        return _move_page(
            artifact_id,
            person,
            note=f"Moved from {old} to {store.owner(db, artifact_id)}.",
        )

    @router.get("/machines", response_class=HTMLResponse)
    def machines_page(
        revoke: str = "",
        revoke_app: str = "",
        person: people.Person = people.REQUIRE_OWNER,
    ) -> HTMLResponse:
        return HTMLResponse(
            _shell(
                "Machines and keys",
                _machines_page(
                    keys.machines(db),
                    confirm=revoke,
                    apps=mcp_apps.listed(db, person.id),
                    confirm_app=revoke_app,
                    **_machine_page_people(db),
                ),
            ),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.post("/machines/{key_id}/rename")
    def machine_rename(
        key_id: str,
        request: Request,
        label: str = Form(""),
        _person: people.Person = people.REQUIRE_OWNER,
    ):
        _same_origin_write(request)
        cleaned = " ".join(label.split())[:60]
        if not keys.set_label(db, key_id, cleaned):
            raise HTTPException(404, "no such machine")
        return RedirectResponse("/machines", status_code=303)

    @router.post("/machines/{key_id}/belongs", response_class=HTMLResponse)
    def machine_belongs(
        key_id: str,
        request: Request,
        belongs_to: str = Form(""),
        person: people.Person = people.REQUIRE_OWNER,
    ) -> HTMLResponse:
        """Mark a machine as one person's, or shared again (agents design, slice 4). The owner's
        alone, as the page is; no /api/v1 or MCP route does this."""
        _same_origin_write(request)
        with db.connect() as conn:
            row = conn.execute(
                "select agent from agent_key where id = %s and revoked_at is null",
                (key_id,),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "no such machine")
        try:
            if belongs_to:
                done = agents.set_person(db, row[0], belongs_to, person.id)
                note = (
                    f"{row[0]} now belongs to {belongs_to}." if done else "No change."
                )
                if not people.can_sign_in(belongs_to):
                    note += (
                        f" {belongs_to} cannot sign in yet: this machine's pages and"
                        " questions are theirs, and wait for an answer until they can."
                    )
            else:
                agents.clear_person(db, row[0])
                note = f"{row[0]} is shared."
        except agents.Refused as exc:
            note = f"Not changed: {exc}."
        return HTMLResponse(
            _shell(
                "Machines and keys",
                _machines_page(
                    keys.machines(db), note=note, **_machine_page_people(db)
                ),
            ),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.post("/machines/{key_id}/revoke", response_class=HTMLResponse)
    def machine_revoke(
        key_id: str,
        request: Request,
        person: people.Person = people.REQUIRE_OWNER,
    ) -> HTMLResponse:
        """Immediate and permanent for that key; the machine can connect again
        with a new code. His pages and its pages are untouched."""
        _same_origin_write(request)
        done = keys.revoke(
            db, key_id, actor=person.id, reason="revoked on the Machines page"
        )
        note = (
            "Revoked. That key no longer works."
            if done
            else "That key was already revoked."
        )
        return HTMLResponse(
            _shell(
                "Machines and keys",
                _machines_page(
                    keys.machines(db), note=note, **_machine_page_people(db)
                ),
            ),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.post("/machines/apps/{app_id}/revoke", response_class=HTMLResponse)
    def machine_app_revoke(
        app_id: str,
        request: Request,
        person: people.Person = people.REQUIRE_OWNER,
    ) -> HTMLResponse:
        """Ends the app at once: its tokens go, so its next call fails, and its
        remembered consent goes with it. Only the owner's own apps."""
        _same_origin_write(request)
        found = mcp_apps.app(db, app_id)
        if found is None or found.person != person.id:
            raise HTTPException(404, "no such app")
        if found.revoked_at is None:
            oauth.end_app(db, app_id, "owner", datetime.now(UTC))
            note = "Revoked. That app stops at its next call."
        else:
            note = "That app was already revoked."
        return HTMLResponse(
            _shell(
                "Machines and keys",
                _machines_page(
                    keys.machines(db),
                    note=note,
                    apps=mcp_apps.listed(db, person.id),
                ),
            ),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.get("/inbox.js")
    def inbox_script() -> Response:
        return Response(
            _INBOX_JS,
            media_type="text/javascript; charset=utf-8",
            headers={**gallery_headers(), "cache-control": "no-cache"},
        )

    @router.get("/live.js")
    def live_script() -> Response:
        return Response(
            _LIVE_JS,
            media_type="text/javascript; charset=utf-8",
            headers={**gallery_headers(), "cache-control": "no-cache"},
        )

    @router.get("/comments.js")
    def comments_script() -> Response:
        return Response(
            _COMMENTS_JS,
            media_type="text/javascript; charset=utf-8",
            headers={**gallery_headers(), "cache-control": "no-cache"},
        )

    @router.get("/connect.js")
    def connect_script() -> Response:
        return Response(
            _CONNECT_JS,
            media_type="text/javascript; charset=utf-8",
            headers={**gallery_headers(), "cache-control": "no-cache"},
        )

    @router.get("/connect", response_class=HTMLResponse)
    def connect_page(
        code: str = "", _person: people.Person = people.REQUIRE_OWNER
    ) -> HTMLResponse:
        """Step one (no code) and step two (a code he typed). homelab-ij8.102."""
        pending, message, alias_note, taken = None, "", "", ""
        if code.strip():
            pending = connect.find(db, code)
            if pending is None:
                message = (
                    "No machine is waiting with that code. Check it against your "
                    "agent's screen; codes expire after 15 minutes."
                )
            else:
                suggested = connect.clean_name(pending.suggested_name or "")
                if suggested is not None:
                    alias_note = _alias_note(suggested, rename.resolve(db, suggested))
                taken = connect.existing_agent(db, pending.suggested_name) or ""
        belongs = _taken_belongs_to(db, taken)
        return HTMLResponse(
            _shell(
                "Connect a machine",
                _connect_page(
                    code,
                    pending,
                    message,
                    alias_note=alias_note,
                    taken=taken,
                    belongs=belongs,
                ),
                scripts='<script src="/connect.js" defer></script>'
                if pending is None
                else "",
            ),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.post("/connect/approve", response_class=HTMLResponse)
    def connect_approve(
        request_id: str = Form(...),
        code: str = Form(...),
        name: str = Form(""),
        choice: str = Form(""),
        _guard: None = Depends(_same_origin_write),
        _person: people.Person = people.REQUIRE_OWNER,
    ) -> HTMLResponse:
        pending = connect.find(db, code)
        if pending is None or pending.id != request_id:
            body = _connect_page(
                code, None, "That request has expired or was already decided."
            )
        elif choice == "same":
            # Only his tap on the page reaches here (the same-origin guard), and the
            # agent is the one the REQUEST named, never what a form field says.
            taken = connect.existing_agent(db, pending.suggested_name)
            if taken is None:
                body = _connect_page(
                    code,
                    pending,
                    "That name no longer belongs to an agent. Name this machine below.",
                    name=name,
                )
            elif connect.approve(db, pending.id, taken, move=True):
                body = _connect_page(
                    ok=f"Approved as {taken}'s new machine. It will pick up its key in "
                    "a few seconds; the earlier keys stop working once it has used its own."
                )
            else:
                body = _connect_page(
                    code, None, "That request has expired or was already decided."
                )
        else:
            taken = connect.existing_agent(db, pending.suggested_name) or ""
            belongs = _taken_belongs_to(db, taken)
            agent = connect.clean_name(name)
            typed_name, alias_note = agent, ""
            if agent is not None:
                # A renamed agent's old name means the agent it became, so
                # typing it can never quietly bring the old name back.
                agent = rename.resolve(db, agent)
                alias_note = _alias_note(typed_name, agent)
            if agent is None:
                body = _connect_page(
                    code,
                    pending,
                    "Use 2 to 40 letters, digits or hyphens for the name.",
                    name=name,
                    alias_note=alias_note,
                    taken=taken,
                    belongs=belongs,
                )
            elif keys.is_reserved_agent_name(agent):
                body = _connect_page(
                    code,
                    pending,
                    f"{agent} is {keys.RESERVED_REASON}. Pick another.",
                    name=name,
                    alias_note=alias_note,
                    taken=taken,
                    belongs=belongs,
                )
            elif connect.app_agent_name(db, agent):
                body = _connect_page(
                    code,
                    pending,
                    f"{agent} is {keys.APP_AGENT_REASON}. Pick another.",
                    name=name,
                    alias_note=alias_note,
                    taken=taken,
                    belongs=belongs,
                )
            elif connect.name_in_use(db, agent):
                body = _connect_page(
                    code,
                    pending,
                    f"{agent} is already an agent. Pick another name"
                    + (
                        ", or choose same agent, new machine."
                        if taken
                        else ". To add a machine to it, have that machine ask to "
                        f"connect as {agent}."
                    ),
                    name=name,
                    alias_note=alias_note,
                    taken=taken,
                    belongs=belongs,
                )
            elif connect.approve(db, pending.id, agent):
                body = _connect_page(
                    ok=f"Approved. {agent} will pick up its key in a few seconds; "
                    "your agent will say when it has."
                    + (f" ({alias_note})" if alias_note else "")
                )
            else:
                body = _connect_page(
                    code, None, "That request has expired or was already decided."
                )
        return HTMLResponse(
            _shell("Connect a machine", body),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.post("/connect/deny", response_class=HTMLResponse)
    def connect_deny(
        request_id: str = Form(...),
        code: str = Form(...),
        _guard: None = Depends(_same_origin_write),
        _person: people.Person = people.REQUIRE_OWNER,
    ) -> HTMLResponse:
        pending = connect.find(db, code)
        if pending is not None and pending.id == request_id:
            connect.deny(db, pending.id)
        return HTMLResponse(
            _shell(
                "Connect a machine",
                _connect_page(ok="Denied. That machine gets nothing."),
            ),
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.get("/a/{artifact_id}/frame")
    def fresh_frame(
        artifact_id: str,
        changes: str = Query("1", pattern="^(0|1)$"),
        version: int | None = Query(None, ge=1, le=10**9),
        person: people.Person = people.CURRENT,
    ) -> Response:
        """A new pass for the page in front of him, for gallery.js to re-point a
        frame whose pass was spent (homelab-ij8.101). Behind Authelia like every
        gallery route, and JSON a cross-origin page cannot read. A deleted or
        unknown page gets 404 and no pass. The page view of one version (History) asks again
        for that version, marked as before."""
        with db.connect() as conn:
            row = conn.execute(
                "select current_version from artifact where id = %s and deleted_at is null",
                (artifact_id,),
            ).fetchone()
            # The same read predicate as the page view: a page this person may not read
            # gets the same 404 as no page, and no pass, for any version.
            may = row is not None and access.person_may_read(
                conn, person.id, artifact_id
            )
        if row is None or not may:
            raise HTTPException(404, "no such page")
        pinned, changes_from = None, _open_round(artifact_id, changes)[2]
        if version is not None:
            seen = _version_view(artifact_id, version, int(row[0]))
            if seen is None:
                raise HTTPException(404, "no such page")
            pinned, changes_from = seen
        return Response(
            json.dumps(
                {
                    "src": content_url(
                        artifact_id,
                        frame_pass.mint(
                            db,
                            artifact_id,
                            version=pinned,
                            changes_from=changes_from,
                            person=person.id,
                            session=person.session,
                        ),
                    )
                }
            ),
            media_type="application/json",
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.post("/a/{artifact_id}/view-pass")
    def view_pass(
        artifact_id: str,
        _guard: None = Depends(_same_origin_write),
        person: people.Person = people.CURRENT,
    ) -> Response:
        """A bare LIVE frame pass for the page the person is reading, for the runtime in the
        frame to renew its view token (live pages slice 2: gallery.js answers the frame's
        `artifact-view-renew` with it; the frame spends it at its own origin's `/_db/token`).
        The page view's read rule: a page the person may not read, or no page, is one 404."""
        with db.connect() as conn:
            row = conn.execute(
                "select 1 from artifact where id = %s and deleted_at is null",
                (artifact_id,),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "no such page")
        access.require_page_read(db, person, artifact_id)
        # Only a page that declares a database has a runtime to renew for; anything else is a
        # script asking for passes it can never use.
        with db.connect() as conn:
            declared = pagedb.rules_in_force(conn, artifact_id) is not None
        if not declared:
            raise HTTPException(404, "no such page")
        wait = viewlimits.hit_pass(person.id, artifact_id)
        if wait:
            raise HTTPException(
                429, "too many renewals", headers={"Retry-After": str(int(wait) + 1)}
            )
        minted = frame_pass.mint(
            db, artifact_id, person=person.id, session=person.session
        )
        return Response(
            json.dumps({"pass": minted}),
            media_type="application/json",
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    def _db_write_refusal(exc: Exception) -> Response:
        """A reader's write refusal: JSON codes and positions, never a word of the batch's text
        (the route's answer reaches page script)."""
        if isinstance(exc, pagedb.NotFound):
            raise HTTPException(404, "no such page")
        refused = pagedb.refusal(exc)
        if refused is None:
            raise exc
        status, body = refused
        return JSONResponse(
            body,
            status_code=status,
            headers={**gallery_headers(), "cache-control": "no-store"},
        )

    @router.post("/a/{artifact_id}/db/batch")
    async def db_batch(
        artifact_id: str,
        request: Request,
        _guard: None = Depends(_same_origin_write),
        person: people.Person = people.CURRENT,
    ) -> Response:
        """A signed-in reader's batch of writes into a live page's database, relayed by the
        gallery page for the runtime in its frame (live pages slice 3, section 2). Authenticated
        by the gallery session (or the proxy) alone: `Authorization` is never read, so a view
        token can never write. The owner writes at `admin`, anyone else at `interact`; the
        rules in force and the person's read are met again under the page's lock."""
        declared_length = request.headers.get("content-length")
        if declared_length is not None and not declared_length.isdigit():
            raise HTTPException(400, "bad content-length")
        if declared_length is not None and int(declared_length) > DB_WRITE_BODY_MAX:
            raise HTTPException(413, "too large")
        is_json = (
            request.headers.get("content-type", "")
            .lower()
            .startswith("application/json")
        )
        # Counted as it arrives, so a chunked body with no Content-Length stops at the cap
        # (413) instead of being read whole first (the way `bodycap.cap` counts).
        chunks: list[bytes] = []
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > DB_WRITE_BODY_MAX:
                raise HTTPException(413, "too large")
            chunks.append(chunk)
        raw = b"".join(chunks)
        idempotency_key = request.headers.get("idempotency-key")

        def run() -> Response:
            access.require_page_read(db, person, artifact_id)
            with db.connect() as conn:
                declared = (
                    conn.execute(
                        "select 1 from artifact where id = %s and deleted_at is null",
                        (artifact_id,),
                    ).fetchone()
                    is not None
                    and pagedb.rules_in_force(conn, artifact_id) is not None
                )
            if not declared:
                raise HTTPException(404, "no such page")
            if not is_json:
                raise HTTPException(415, "send application/json")
            level = dbrules.person_level(person.is_owner)
            caller = dbrules.Caller(level, self_id=person.id)
            try:
                payload = json.loads(raw)
            except (ValueError, RecursionError):  # a deeply nested body is a bad one
                payload = None
            if not isinstance(payload, dict) or set(payload) - {"ops"}:
                return _db_write_refusal(pagedb.BadOps(None, "a body is {ops}"))
            try:
                ops = pagedb.check_ops(payload.get("ops"), limits=pagedb.READER)
                wait = viewlimits.take_write(person.id, artifact_id, len(raw))
                if wait:
                    return JSONResponse(
                        {"code": "resource_exhausted"},
                        status_code=429,
                        headers={
                            **gallery_headers(),
                            "cache-control": "no-store",
                            "Retry-After": str(int(wait) + 1),
                        },
                    )
                with db.connect() as conn:
                    rules, _ = pagedb.gate_level(conn, artifact_id, level, None)
                prepared = pagedb.prepare_at(rules, caller, ops, limits=pagedb.READER)
                writer = f"person:{person.id}"
                pagedb.scan_writes(prepared, agent=writer, artifact_id=artifact_id)

                def gate(conn):
                    # Under the page lock: the page's current rules, and the person's read.
                    if not person.is_owner and not access.person_may_read(
                        conn, person.id, artifact_id
                    ):
                        raise pagedb.NotFound()
                    return pagedb.gate_level(conn, artifact_id, level, None)[0], caller

                emissions: list = []
                answer = idempotency.run(
                    db,
                    writer,
                    f"gallery-db-batch:{artifact_id}",
                    idempotency_key,
                    {"ops": payload.get("ops")},
                    lambda conn: (
                        200,
                        pagedb.apply_at(
                            db,
                            conn,
                            artifact_id,
                            ops,
                            gate=gate,
                            writer=writer,
                            limits=pagedb.READER,
                            emissions=emissions,
                        ),
                    ),
                )
            except pagedb.PageDbError as exc:
                return _db_write_refusal(exc)
            for emission in emissions:
                emission.fire()
            answer.headers["cache-control"] = "no-store"
            for name, value in gallery_headers().items():
                answer.headers.setdefault(name, value)
            return answer

        return await run_in_threadpool(run)

    def _already_decided_page(exc: decisions.AlreadyDecided) -> HTMLResponse:
        row, named, current = exc.row, exc.round, exc.current
        if (
            row.closed_at is None
            and named is not None
            and named.verdict is None
            and named.closed_at is None
        ):
            # The round asked for is not one that has a verdict: a forged or
            # future number. Name the round the review is actually in.
            return HTMLResponse(
                _shell(
                    "Already decided",
                    "<p>That verdict was not for the round this review is in. "
                    f"It is now in round {named.n}. "
                    f'<a href="/a/{escape(row.artifact_id)}">Back to the page</a></p>',
                ),
                status_code=409,
                headers=gallery_headers(),
            )
        if named is not None and named.verdict is not None:
            # Rounds: name the round whose verdict counted, and, when a
            # republish has since opened a later one, say so.
            letter = next(
                (k for k, v in decisions.VERDICTS.items() if v == named.verdict),
                None,
            )
            label = next(
                (o["label"] for o in row.options if o["letter"] == letter),
                named.verdict,
            )
            later = (
                f" The page has since been revised and is now in round {current.n}."
                if current is not None and current.n != named.n
                else ""
            )
            return HTMLResponse(
                _shell(
                    "Already decided",
                    f"<p>This review already has a verdict for round {named.n}: "
                    f"<b>{escape(label)}</b>, given "
                    f"{escape(_when(named.closed_at or ''))}. That is the one "
                    f"that counts.{later} "
                    f'<a href="/a/{escape(row.artifact_id)}">Back to the page</a></p>',
                ),
                status_code=409,
                headers=gallery_headers(),
            )
        if row.answer is None:
            # Closed by the agent: there is no verdict to name.
            return HTMLResponse(
                _shell(
                    "Already decided",
                    "<p>The agent closed this review, so there is nothing left "
                    f'to switch. <a href="/a/{escape(row.artifact_id)}">'
                    "Back to the page</a></p>",
                ),
                status_code=409,
                headers=gallery_headers(),
            )
        label = next(
            (o["label"] for o in row.options if o["letter"] == row.answer),
            row.answer,
        )
        if row.kind == "question":
            return HTMLResponse(
                _shell(
                    "Already answered",
                    f"<p>You have answered this question: <b>({escape(row.answer)}) "
                    f"{escape(label)}</b>, {escape(_when(row.answered_at or ''))}. That "
                    "answer stands. If you have changed your mind, "
                    f'<a href="/a/{escape(row.artifact_id)}#note-{escape(row.id)}">'
                    "say so in a remark</a>.</p>",
                ),
                status_code=409,
                headers=gallery_headers(),
            )
        return HTMLResponse(
            _shell(
                "Already decided",
                f"<p>This review already has a verdict: <b>{escape(label)}</b>, "
                f"given {escape(_when(row.answered_at or ''))}. That is the "
                f'one that counts. <a href="/a/{escape(row.artifact_id)}">'
                "Back to the page</a></p>",
            ),
            status_code=409,
            headers=gallery_headers(),
        )

    @router.post("/d/{decision_id}/mode")
    def review_mode(
        decision_id: str,
        mode: str = Form(...),
        _guard: None = Depends(_same_origin_write),
        person: people.Person = people.REQUIRE_OWNER,
    ):
        try:
            artifact_id, _released = holds.set_review_mode(
                db, decision_id, mode, person.id, person_id=people.verified_id(person)
            )
        except ValueError as exc:
            raise HTTPException(422, "mode is held or live") from exc
        except decisions.AlreadyDecided as exc:
            return _already_decided_page(exc)
        except store.NotFound as exc:
            raise HTTPException(404, "no such open review") from exc
        return RedirectResponse(f"/a/{artifact_id}", status_code=303)

    @router.post("/d/{decision_id}/answer")
    def answer_decision(
        request: Request,
        decision_id: str,
        # Empty: only the remark was sent, and it goes to the agent as one.
        letter: str = Form(""),
        note: str = Form(""),
        round_field: str = Form("", alias="round"),
        version_field: str = Form("", alias="version"),
        # "inbox" when the form was drawn on his inbox: he goes back there. Any
        # other value is ignored, so this is never an open redirect.
        next_field: str = Form("", alias="next"),
        person: people.Person = people.CURRENT,
        _guard: None = Depends(_same_origin_write),
    ):
        # The round the form was drawn for. A form with none was drawn before
        # rounds existed, when every review was in round 1; a question's form
        # has none either, and a question ignores it.
        note = note.replace("\r\n", "\n")
        access.require_row_read(db, person, "decision", decision_id)
        try:
            asked_round = int(round_field) if round_field else 1
            shown_version = int(version_field) if version_field else None
        except ValueError as exc:
            raise HTTPException(422, "round and version are numbers") from exc
        if not letter:
            try:
                with db.connect() as conn:
                    found = decisions.raw_in(conn, decision_id)
                    asked = decisions.get_in(conn, decision_id) if found else None
            except store.NotFound:
                asked = None
            if asked is None:
                raise HTTPException(404, "no such open decision")
            if asked.kind != "question" or not note.strip():
                raise HTTPException(422, "mark one of the options")
            said = add_comment(
                request,
                asked.artifact_id,
                body=note,
                thread_root="",
                quote="",
                anchor=json.dumps({"kind": "decision", "decision_id": decision_id}),
                kind="comment",
                image=None,
                person=person,
                _guard=None,
            )
            if next_field == "inbox":
                return RedirectResponse(f"/inbox#i-{decision_id}", status_code=303)
            return said
        # `by=person.id` (today always the owner's id) is not read from any header -- see the module
        # docstring for why: Authelia admits exactly one subject to this host, and
        # nothing here proves the ingress strips an inbound copy of an identity
        # header before this app ever sees the request.
        try:
            row = decisions.answer(
                db,
                decision_id,
                letter=letter,
                note=note,
                by=person.id,
                round=asked_round,
                version=shown_version,
                person=person,
            )
        except store.BodyTooLarge as exc:
            raise HTTPException(413, f"{exc.field} exceeds the size limit") from exc
        except store.InvalidText as exc:
            raise HTTPException(422, f"{exc.field} is not valid UTF-8") from exc
        except store.SecretFound as exc:
            raise HTTPException(
                422, f"{exc.field} looks like it contains a secret"
            ) from exc
        except store.ScanFailed as exc:
            raise HTTPException(503, _SCAN_FAILED_DETAIL) from exc
        except decisions.InvalidAnswer as exc:
            raise HTTPException(422, "not one of this decision's options") from exc
        except decisions.Held as exc:
            raise HTTPException(
                409,
                "this question waits on an earlier one that is not answered yet "
                f"({', '.join(exc.by)}); answer that first, then reload the page",
            ) from exc
        except decisions.AlreadyDecided as exc:
            return _already_decided_page(exc)
        except store.NotFound as exc:
            raise HTTPException(404, "no such open decision") from exc
        except partner.InboundHeld as exc:
            # Core's partner stage refused and the answer rolled back (step 9e-4):
            # a page for a person, the same status and wait as the JSON routes.
            return HTMLResponse(
                _shell(
                    "Answer not saved",
                    f"<p>{escape(partner.inbound_held_detail(exc.owner))} "
                    'Go back and try again, or <a href="/">return to the wall</a>.</p>',
                ),
                status_code=503,
                headers={
                    **gallery_headers(),
                    "Retry-After": str(partner.INBOUND_HELD_RETRY_AFTER),
                },
            )
        except decisions.AnswerHookFailed as exc:
            # A plug-in's hook failed and the answer was rolled back: say so to a
            # person, on a page, naming the plug-in and nothing of the failure.
            return HTMLResponse(
                _shell(
                    "Answer not saved",
                    f"<p>{escape(decisions.answer_hook_failed_detail(exc.plugin))} "
                    'Go back and try again, or <a href="/">return to the wall</a>.</p>',
                ),
                status_code=503,
                headers=gallery_headers(),
            )
        if next_field == "inbox":
            return RedirectResponse(f"/inbox#sent-{row.id}", status_code=303)
        return RedirectResponse(f"/a/{row.artifact_id}#sent-{row.id}", status_code=303)

    @router.post("/pq/{question_id}/answer")
    def answer_slack_question(
        question_id: str,
        letter: str = Form(""),
        note: str = Form(""),
        page: str = Form(""),
        asked: str = Form(""),
        _guard: None = Depends(_same_origin_write),
        person: people.Person = people.REQUIRE_OWNER,
    ):
        """He answers a question whose home is the partner. The answer is
        recorded as PENDING and sent to the home; it settles when the home says
        so (partner_in.answer_here). A remark with no letter answers nothing and goes to
        the home as one, from a person who is signed in. `page` is the page the card stands
        on: he comes back to the card there, whatever has become of the question meanwhile.
        `asked` is the question as his form showed it: if the home has asked something else
        under the same id since, nothing is sent and he is shown what it asks now."""
        note = note.replace("\r\n", "\n")
        who = people.verified_id(person)
        on_page = hubpage.PAGE_ID.fullmatch(page) is not None
        if not letter and not note.strip():
            raise HTTPException(422, "mark an option, or write a remark")
        if not letter and who is None:
            raise HTTPException(403, "a remark needs you to be signed in to Ream")
        if letter and asked and not hubpage.still_asks(db, question_id, asked):
            return RedirectResponse(
                f"/a/{page}#q-qd-{question_id}" if on_page else "/inbox",
                status_code=303,
            )
        try:
            if letter:
                readside.answer_here(
                    db, question_id, letter=letter, note=note, person_id=who
                )
            else:
                readside.remark_here(db, question_id, text=note, person_id=who)
        except store.BodyTooLarge as exc:
            raise HTTPException(413, f"{exc.field} exceeds the size limit") from exc
        except store.InvalidText as exc:
            raise HTTPException(422, f"{exc.field} is not valid UTF-8") from exc
        except store.SecretFound as exc:
            raise HTTPException(
                422, f"{exc.field} looks like it contains a secret"
            ) from exc
        except store.ScanFailed as exc:
            raise HTTPException(503, _SCAN_FAILED_DETAIL) from exc
        except decisions.InvalidAnswer as exc:
            raise HTTPException(422, "not one of this question's options") from exc
        except store.NotFound as exc:
            # Answered in the other place, changed or withdrawn a moment ago: the card says so.
            if not on_page:
                raise HTTPException(404, "no such open question") from exc
        except readside.AnswerFailed as exc:
            # A plug-in's read side failed: not a missing question, so 503.
            return HTMLResponse(
                _shell(
                    "Answer not saved",
                    f"<p>{escape(decisions.answer_hook_failed_detail(exc.plugin))} "
                    'Go back and try again, or <a href="/">return to the wall</a>.</p>',
                ),
                status_code=503,
                headers=gallery_headers(),
            )
        if on_page:
            return RedirectResponse(f"/a/{page}#q-qd-{question_id}", status_code=303)
        return RedirectResponse("/inbox", status_code=303)

    # --- comments: the conversation happens on the page --------------------
    #
    # homelab-ij8.18. Jeremy, 19 Sep, after reading the first status page: he
    # wants the conversation with the agent to happen ON the page rather than
    # in a terminal. The storage and the agent-facing API have existed since
    # then; what did not exist is any way for HIM to write one, which made
    # "agents read the comments and reply" a loop with no beginning.
    #
    # THIS IS THE HALF THAT NEEDS NO REFERENCE DESIGN: a thread against the
    # page as a whole. Selecting text and anchoring a comment to it is the
    # other half, it is what he actually described, and the bead says to ask
    # him for the claude.ai screenshots before building that UI -- so it is
    # asked for rather than guessed at.
    #
    # Same shape as the answer form above and for the same reasons: a plain
    # POST with the same-origin guard, `author=person.id` (the owner's id today) rather than
    # read from any header, and a 303 back to the page so a refresh does not
    # repost.
    @router.post("/c/{artifact_id}")
    def add_comment(
        request: Request,
        artifact_id: str,
        # Default "": a mark ("remove"/"looks_good") needs no note, and it is
        # `kind`, not the form itself, that decides whether an empty body is
        # allowed -- see the check below.
        body: str = Form(""),
        thread_root: str = Form(""),
        # Set by /comments.js when he commented on selected text (homelab-ij8.18).
        quote: str = Form(""),
        anchor: str = Form(""),
        kind: str = Form("comment"),
        # Pictures staged through POST /c/{id}/image, one repeated field each.
        image: Annotated[list[str] | None, Form()] = None,
        # An option marked under the agent's question in this thread (`_render_comments`).
        letter: str = Form(""),
        answer_to: str = Form(""),
        person: people.Person = people.CURRENT,
        _guard: None = Depends(_same_origin_write),
    ):
        # A form's line breaks arrive as CR LF; agents and the page read plain ones.
        body = body.replace("\r\n", "\n")
        # A reply is always talk (comments.add forces its kind to `comment`), so
        # it needs words whatever kind the form named.
        access.require_page_read(db, person, artifact_id)
        answer = (answer_to, letter) if thread_root and answer_to and letter else None
        if (kind == "comment" or thread_root) and not body.strip() and not answer:
            raise HTTPException(422, "a comment needs some words")
        parsed_anchor = None
        if anchor:
            try:
                parsed_anchor = json.loads(anchor)
            except ValueError:
                raise HTTPException(422, "not a valid anchor") from None
        try:
            row = comments.add(
                db,
                artifact_id=artifact_id,
                author_kind="human",
                author=person.id,
                body=body,
                thread_root=thread_root or None,
                quote=quote[:500],
                anchor=parsed_anchor,
                kind=kind,
                image_ids=image,
                answer=answer,
                person_id=people.verified_id(person),
            )
        except comments.QuestionGone as exc:
            raise HTTPException(
                409,
                "this question no longer waits for an answer: somebody answered it or "
                "wrote under it already, or the agent took it back.",
            ) from exc
        except comments.NotAsked as exc:
            raise HTTPException(
                403,
                "this question is put to the person who wrote the comment: only they choose"
                " an option. You can write a reply without one.",
            ) from exc
        except decisions.InvalidAnswer as exc:
            raise HTTPException(422, "not one of this question's options") from exc
        except store.BodyTooLarge as exc:
            raise HTTPException(413, f"{exc.field} exceeds the size limit") from exc
        except store.InvalidText as exc:
            raise HTTPException(422, f"{exc.field} is not valid UTF-8") from exc
        except store.SecretFound as exc:
            raise HTTPException(
                422, f"{exc.field} looks like it contains a secret"
            ) from exc
        except store.ScanFailed as exc:
            raise HTTPException(503, _SCAN_FAILED_DETAIL) from exc
        except images.ImageRefused as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        except comments.InvalidAnchor:
            raise HTTPException(422, "not a valid anchor") from None
        except comments.InvalidKind:
            raise HTTPException(
                422,
                "kind must be comment, remove, looks_good, explain, shorten or fix, "
                "with a quoted range for all but comment",
            ) from None
        except comments.NoSuchDecision:
            raise HTTPException(404, "no such decision") from None
        except comments.NoSuchThread:
            raise HTTPException(404, "no such comment") from None
        except store.NotFound as exc:
            raise HTTPException(404, "no such page") from exc
        note_decision = (
            row.anchor.get("decision_id")
            if isinstance(row.anchor, dict) and row.anchor.get("kind") == "decision"
            else None
        )
        if note_decision:
            # A reply under his note lives under that decision, not in the
            # drawer: back to the note (or, in place, reload to draw it).
            if "application/json" in request.headers.get("accept", ""):
                return JSONResponse({"reload": True}, status_code=201)
            return RedirectResponse(
                f"/a/{artifact_id}#note-{note_decision}", status_code=303
            )
        if "application/json" in request.headers.get("accept", ""):
            # The in-place post: the thread as the drawer renders it, and the
            # marks the frame should now paint.
            try:
                root = row.thread_root or row.id
                rows = comments.list_for_artifact(
                    db, artifact_id, include_resolved=True, unsent_of=person.id
                )
                payload = {
                    "html": _for_viewer(
                        _render_comments(
                            rows, artifact_id, only_thread=root, db=db, reader=person.id
                        )
                    ),
                    "thread_root": root,
                    "marks": comments.marks_for_page(
                        db, artifact_id, unsent_of=person.id
                    ),
                }
            except Exception:
                # The comment IS saved. A 500 here would make the script post it
                # again, so say so and let the page reload.
                logging.getLogger("ream.gallery").exception(
                    "in-place reply failed after the save: comment=%s", row.id
                )
                return JSONResponse({"reload": True}, status_code=201)
            return JSONResponse(payload, status_code=201)
        return RedirectResponse(f"/a/{artifact_id}#comments", status_code=303)

    @router.post("/c/{artifact_id}/image", status_code=201)
    async def add_comment_image(
        artifact_id: str,
        request: Request,
        person: people.Person = people.CURRENT,
        _guard: None = Depends(_same_origin_write),
    ):
        """Stage one picture for a comment he is writing on this page: multipart, one
        file in the field `file`, the same limits and answers as the agent route
        (`api.upload_comment_image`). Returns `{image_id, ...}`; the comment form names
        the id in a repeated `image` field. Pictures are not checked for secrets."""
        await run_in_threadpool(access.require_page_read, db, person, artifact_id)
        if not await run_in_threadpool(store.exists, db, artifact_id):
            raise HTTPException(404, "no such page")
        try:
            return await image_store.stage_upload(request, db, artifact_id, person.id)
        except images.ImageRefused as exc:
            raise HTTPException(
                exc.status, {"field": exc.field, "detail": exc.detail}
            ) from exc

    @router.post("/c/{comment_id}/resolve")
    def resolve_comment(
        comment_id: str,
        person: people.Person = people.CURRENT,
        _guard: None = Depends(_same_origin_write),
    ):
        access.require_row_read(db, person, "comment", comment_id)
        try:
            # agent=None: the gallery owns nothing in the `agent` column's
            # sense, and Jeremy owns everything in the sense that matters. Same
            # call `add` already makes for writing.
            row = comments.resolve(db, comment_id, by=person.id, agent=None)
        except store.NotFound as exc:
            raise HTTPException(404, "no such comment") from exc
        return RedirectResponse(f"/a/{row.artifact_id}#comments", status_code=303)

    @router.post("/a/{artifact_id}/comments/send")
    def send_comments(
        artifact_id: str,
        person: people.Person = people.CURRENT,
        _guard: None = Depends(_same_origin_write),
    ):
        """The reader sends their own comments still held on this page (`holds.send`)."""
        access.require_page_read(db, person, artifact_id)
        holds.send(db, artifact_id, person.id, person_id=people.verified_id(person))
        return RedirectResponse(f"/a/{artifact_id}#comments", status_code=303)

    @router.post("/c/{comment_id}/reopen")
    def reopen_comment(
        comment_id: str,
        person: people.Person = people.CURRENT,
        _guard: None = Depends(_same_origin_write),
    ):
        access.require_row_read(db, person, "comment", comment_id)
        try:
            # agent=None, as for resolve: the gallery acts for Jeremy.
            row = comments.reopen(db, comment_id, agent=None, by=person.id)
        except store.NotFound as exc:
            raise HTTPException(404, "no such comment") from exc
        return RedirectResponse(f"/a/{row.artifact_id}#comments", status_code=303)

    def _delete_answer(request: Request, row):
        if "application/json" in request.headers.get("accept", ""):
            return {"id": row.id, "deleted": row.deleted_at is not None}
        return RedirectResponse(f"/a/{row.artifact_id}#comments", status_code=303)

    @router.post("/c/{comment_id}/delete")
    def delete_comment(
        request: Request,
        comment_id: str,
        person: people.Person = people.CURRENT,
        _guard: None = Depends(_same_origin_write),
    ):
        access.require_row_read(db, person, "comment", comment_id)
        try:
            row = comments.delete(db, comment_id, author_kind="human", author=person.id)
        except store.NotFound as exc:
            raise HTTPException(404, "no such comment") from exc
        except comments.AnswerFinal as exc:
            raise HTTPException(
                409, "an answer stays: write a reply if it has changed"
            ) from exc
        return _delete_answer(request, row)

    @router.post("/c/{comment_id}/edit")
    def edit_comment(
        request: Request,
        comment_id: str,
        body: str = Form(""),
        seen: str | None = Form(None),
        person: people.Person = people.CURRENT,
        _guard: None = Depends(_same_origin_write),
    ):
        """The reader changes the words of their own comment (`comments.edit`)."""
        access.require_row_read(db, person, "comment", comment_id)
        try:
            row = comments.edit(
                db,
                comment_id,
                body.replace("\r\n", "\n"),
                author_kind="human",
                author=person.id,
                seen=seen,
                person_id=people.verified_id(person),
            )
        except store.NotFound as exc:
            raise HTTPException(404, "no such comment") from exc
        except comments.AnswerFinal as exc:
            raise HTTPException(
                409, "an answer stays: write a reply if it has changed"
            ) from exc
        except comments.EditRefused as exc:
            return JSONResponse(
                {"code": exc.code, "detail": exc.detail}, status_code=409
            )
        except store.BodyTooLarge as exc:
            raise HTTPException(413, f"{exc.field} exceeds the size limit") from exc
        except store.InvalidText as exc:
            raise HTTPException(422, f"{exc.field} is not valid UTF-8") from exc
        except store.SecretFound as exc:
            raise HTTPException(
                422, f"{exc.field} looks like it contains a secret"
            ) from exc
        except store.ScanFailed as exc:
            raise HTTPException(503, _SCAN_FAILED_DETAIL) from exc
        if "application/json" in request.headers.get("accept", ""):
            return {"id": row.id, "edited": bool(row.edits), "waits": row.edit_waits}
        note = (row.anchor or {}).get("decision_id")
        return RedirectResponse(
            f"/a/{row.artifact_id}#{f'note-{note}' if note else 'comments'}",
            status_code=303,
        )

    @router.post("/c/{comment_id}/restore")
    def restore_comment(
        request: Request,
        comment_id: str,
        send: bool = False,
        person: people.Person = people.CURRENT,
        _guard: None = Depends(_same_origin_write),
    ):
        access.require_row_read(db, person, "comment", comment_id)
        try:
            row = comments.restore(
                db,
                comment_id,
                author_kind="human",
                author=person.id,
                send=send,
                person_id=people.verified_id(person),
            )
        except comments.NeverSent:
            # The page asks, and sends `send=1` with the second press.
            return JSONResponse({"code": "never_sent"}, status_code=409)
        except store.NotFound as exc:
            raise HTTPException(404, "no such comment") from exc
        except comments.RestoreExpired as exc:
            raise HTTPException(409, "too late to restore this comment") from exc
        return _delete_answer(request, row)

    return router
