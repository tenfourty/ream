# Live links: share links that follow live, contributor links that write (REAM_LINK_HOST)

Design: `docs/agent/specs/2026-12-21-live-pages-slice4-design.md`. A link is a bearer address for a
reader with no person. It opens a page that declares a database on its own host, so the credential
never sits on a host that holds a session or a key.

## What to set

`REAM_LINK_HOST=<host name>` (also `ARTIFACTS_LINK_HOST`): a bare host name, no scheme, port or path.
The homelab's is `live.tenfourty.com`. Start-up refuses a value equal to the gallery host,
`REAM_API_HOST`, `REAM_FORMER_HOST`, the content host itself (`REAM_CONTENT_DOMAIN` without its port) or a
page origin (`<26 characters of a-z2-7>.<content host>`), naming the variable. Unset, nothing changes: a
share link serves today's inert copy and contributor links cannot be made (409 `link_host_unset`).

Link addresses are `https://<link host>/l/<page id>#<token>`; the host is always https.

## DNS and the front door

Point the name where the content domain's wildcard already points: it reaches the same service on the same
port, and the router (`app.create_app`) tells it apart by `Host`. The link host is matched BEFORE the
content host, so `live.<content domain>` is never read as a page origin. It needs its own certificate if
the wildcard on the content domain does not cover it (`live.tenfourty.com` is one label under
`tenfourty.com`, so a `*.tenfourty.com` certificate does). It must NOT sit behind sign-in: the link is the
credential, and the front door must pass `X-Ream-Link`, `Idempotency-Key` and `Origin` through and strip no
cookie it did not set. Do not add CORS headers there; the writes rely on the missing preflight.

## What it serves

Only `GET /l/<id>`, `GET /l.js`, `POST /l/<id>/pass` and `POST /l/<id>/db/batch` (`linkview.py`, which holds
no gallery, API, content or MCP app). Everything else on that host is a 404. No cookie is set or read.

A contributor link's write is `POST /l/<id>/db/batch` with `X-Ream-Link`, `Idempotency-Key` and an `Origin` equal to the link origin: at most 128 KiB, `interact` level only, 60 batches and 512 KiB a minute per link, 600 batches a minute for the whole process. It is stored as `link:<id>`, and the page's agent hears `contributor link <id> changed N documents`, never the label.

On the page's own origin `/s/<share token>/` answers a 303 to the link address when the link host is set and
the page declares a database; otherwise the inert copy, as before.

## Withdrawing

- A contributor link: the owner's Share sheet, or `links.withdraw(db, page, link_id, by)` (it also revokes
  the link's view tokens in the same transaction). Re-sharing mints a new token; the old one never works again.
- The share link: stop sharing the page (`store.stop_sharing`), or start it again for a new token.

Both take effect at the next check: a pass or a token mint at once, a live read at its next poll (about a
second), a write under the page's lock. Every refused call is the same 404 with `{"code": "not_found"}`.

## Making and withdrawing links (the owner), and what an agent sees

On the page's Share sheet (`/a/<id>/share`, owner only) a live page with a database shows, under "Links to a
live page", the share link (`view`, live or not) and the contributor links: label, `interact`, live or
withdrawn (and when), writes, documents written, last write and who made it. "New contributor link" takes a
label (60 printable characters) and answers with `https://<REAM_LINK_HOST>/l/<page id>#<token>` **once**, on
that answer page; only the token's hash is stored, so a lost address means a new link. At most 4 links are
live at once (the sheet says so when a fifth is refused). "Withdraw" on a live link stops it at once and
revokes its view tokens. The part is replaced by one line saying why when no link host is set or the page
declares no database. Stopping the share link (`Stop sharing`) also revokes the share link's view tokens.

An agent sees its own pages' links and can withdraw one, never make one: `ream links PAGE` (labels fenced,
`--raw` for JSON), `ream links PAGE --withdraw ID`, `GET /api/v1/pages/<id>/links`,
`POST /api/v1/pages/<id>/links/<link id>/withdraw`, MCP `page_links` and `withdraw_link`. No answer carries an
address, token or hash. To get a link an agent asks the owner on the page.

## Reloads, limits and popups

- A reload of the open screen keeps working: after a pass succeeds the token is held in the tab's
  `sessionStorage` (key `ream-link:<page id>`, link origin only), so no fragment is needed again. A
  withdrawn link deletes it on the next 404. Closing the tab, or opening the address in another tab, needs
  the full link again.
- A client address that fails 30 credential checks in a minute (`/pass` or `/db/batch`) gets 429 until the
  window clears, a good token included; the address is the one `REAM_TRUSTED_IP_HEADER` names. A renewing
  screen sends `X-Ream-Renew: 1` and adds no view to the page's count.
- The link page sends `cross-origin-opener-policy: same-origin`: a link the page opens still opens, in a new
  tab with no opener, so it cannot move the room screen.
- `REAM_LINK_HOST` must not equal `REAM_PARTNER_INBOUND_HOST` (start-up refuses).

## Checking it works

1. Open a share link: the address bar ends at `/l/<id>` with no fragment, and the board draws.
2. Change a document as the page's agent: the open screen follows without a reload.
3. Withdraw: the screen stops following within a few seconds, and a reload says the link is not valid.
4. Reload the screen: it draws again with no fragment in the address.
