"""A page's own icon, for a phone's home screen and the browser's tab: the picture its agent
uploaded, else the emoji and colour it chose, else the emoji, letter or digit its title begins
with, on a colour from the page's id.

Drawn as PNG (iOS takes no SVG) in the background by the browser that draws thumbnails, and kept
in `icon_image` by what is drawn. The page and its manifest carry it as `data:`, never an address:
a phone may fetch an icon without the reader's cookies, and an address that answers without them
would tell a stranger about the page (docs/decisions.md, 1 Jan 2027).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import re
import struct
import threading
import time
import unicodedata
from html import escape

from ream import renderwire, store, thumbs

log = logging.getLogger("ream.icons")

SIZES = (180, 192, 512)  # iOS, then the two Android asks for
RETRY_SECONDS = 600.0
START_TRIES = 6  # how often the start-up pass asks a renderer that gives no answer

# One emoji: a flag, a keycap, or a picture with its skin tone and joined parts. A little wider
# than Unicode's list on purpose: the renderer says what it cannot draw.
_PICTURE = (
    "[\U0001f000-\U0001f1e5\U0001f200-\U0001faff\u00a9\u00ae\u203c\u2049\u2122\u2139"
    "\u2194-\u21aa\u231a-\u23fa\u25aa\u25ab\u25b6\u25c0\u25fb-\u25fe\u2600-\u27bf\u2934\u2935\u2b05-\u2b55"
    "\u3030\u303d\u3297\u3299]\ufe0f?[\U0001f3fb-\U0001f3ff]?[\U000e0020-\U000e007f]*"
)
EMOJI = re.compile(
    "[\U0001f1e6-\U0001f1ff]{2}|[0-9#*]\ufe0f?\u20e3"
    f"|{_PICTURE}(?:\u200d{_PICTURE}){{0,5}}"
)
_COLOUR = re.compile(r"#[0-9a-f]{6}")
# Each at least 4.5:1 against white (tests/test_icons.py).
COLOURS = (
    "#b42318",
    "#b54708",
    "#4d7c0f",
    "#15803d",
    "#0f766e",
    "#1d4ed8",
    "#7e22ce",
    "#be185d",
)
BLANK = "\u25cf"  # a title with no letter the renderer can draw

PICTURE_MAX_BYTES = 300 * 1024
PICTURE_SIDE = (180, 1024)
PICTURE = "picture"  # a look's symbol when it is a picture: beside it stands the sha256

# What is drawn: a symbol and the colour behind it, or PICTURE and the picture's sha256.
Look = tuple[str, str]


def clean_icon(value: str) -> str:
    """One emoji, or "" for none (the icon then follows the title)."""
    value = value.strip()
    if value and not (len(value) <= 32 and EMOJI.fullmatch(value)):
        raise ValueError("icon is one emoji")
    return value


def clean_colour(value: str) -> str:
    """`#rrggbb`, or "" for none (the colour then follows the page's id)."""
    value = value.strip().lower()
    if value and not _COLOUR.fullmatch(value):
        raise ValueError("icon_colour is #rrggbb")
    return value


def clean_picture(value: str) -> bytes:
    """The PNG in base64 `value`, or b"" for none. It is only ever drawn again, never served."""
    value = "".join(value.split())
    if len(value) > 4 * (PICTURE_MAX_BYTES // 3):
        raise ValueError(f"icon_picture is at most {PICTURE_MAX_BYTES // 1024} KB")
    try:
        png = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("icon_picture is a PNG in base64") from exc
    if not png:
        return b""
    if len(png) < 24 or png[:8] != b"\x89PNG\r\n\x1a\n" or png[12:16] != b"IHDR":
        raise ValueError("icon_picture is a PNG, and this is not one")
    width, height = struct.unpack(">II", png[16:24])
    low, high = PICTURE_SIDE
    if width != height or not low <= width <= high:
        raise ValueError(
            f"icon_picture is square, {low} to {high} pixels a side;"
            f" this one is {width} x {height}"
        )
    try:
        return renderwire.validate_png(png, width, height)
    except renderwire.RenderAnswerInvalid as exc:
        raise ValueError(f"icon_picture is a broken PNG: {exc}") from exc


def looks(
    artifact_id: str,
    title: str,
    icon: str | None,
    colour: str | None,
    picture: str | None = None,
) -> tuple[Look, ...]:
    """What this page's icon may be, best first: a later one stands in while an earlier one is
    not drawn yet, or cannot be (a renderer with no emoji font)."""
    own = COLOURS[hashlib.sha256(artifact_id.encode()).digest()[0] % len(COLOURS)]
    title = unicodedata.normalize("NFC", title).strip()
    begins = EMOJI.match(title)
    emoji = icon or (begins[0] if begins else "")
    letter = next((c for c in title if c.isalnum()), "")
    letter = letter.upper() if len(letter.upper()) == 1 else letter
    found = [(PICTURE, picture)] if picture else []
    found += [(emoji, colour or _pale(own))] if emoji else []
    found += [(s, colour or own) for s in (letter, BLANK) if s]
    return tuple(found)


def _rgb(colour: str) -> tuple[int, ...]:
    return tuple(bytes.fromhex(colour[1:]))


def _pale(colour: str) -> str:
    return "#" + bytes(255 - (255 - c) // 5 for c in _rgb(colour)).hex()


def contrast(one: str, other: str) -> float:
    """WCAG's contrast ratio of two `#rrggbb` colours."""
    low, high = sorted(
        sum(
            w * (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4)
            for w, p in zip(
                (0.2126, 0.7152, 0.0722), (c / 255 for c in _rgb(colour)), strict=True
            )
        )
        for colour in (one, other)
    )
    return (high + 0.05) / (low + 0.05)


# Draws the symbol again on a canvas and throws when the renderer has no glyph for it (it looks
# like a character nothing has) or no colour emoji: a box must never become a page's icon.
_CHECK = """
function ink(s){var c=document.createElement("canvas").getContext("2d",{willReadFrequently:true});
c.font="700 40px "+getComputedStyle(document.body).fontFamily;c.fillText(s,10,50);
return c.getImageData(0,0,80,80).data}
function same(a,b){return a.every(function(v,i){return v===b[i]})}
var d=ink(document.querySelector("span").textContent);
if(same(d,ink("\\u{10fffe}")))throw Error("no glyph");
if(EMOJI&&!d.some(function(v,i){return i%4<3&&v>40}))throw Error("no colour emoji");
"""


# Throws when the renderer could not read the picture, or nothing in it can be seen.
_SEEN = """
function seen(i){var c=document.createElement("canvas").getContext("2d");
c.drawImage(i,0,0,80,80);
if(!c.getImageData(0,0,80,80).data.some(Boolean))throw Error("nothing in the picture")}
"""


def _picture_html(png: bytes) -> str:
    """The picture over the whole square; what it leaves open is white."""
    return (
        '<!doctype html><html><head><meta charset="utf-8"><style>'
        "body{margin:0;background:#fff;overflow:hidden}"
        f"img{{display:block;width:100vw;height:100vh}}</style><script>{_SEEN}</script></head>"
        f'<body><img onload="seen(this)" onerror="seen(this)" src="{_data(png)}"></body></html>'
    )


def _html(look: Look) -> str:
    symbol, behind = look
    emoji = EMOJI.fullmatch(symbol) is not None
    ink = max("#ffffff", "#000000", key=lambda c: contrast(c, behind))
    family = '"Noto Color Emoji",emoji' if emoji else '"DejaVu Sans",sans-serif'
    # Inside the middle 80 %, which is what a phone that cuts the icon round always shows.
    return (
        '<!doctype html><html><head><meta charset="utf-8"><style>'
        f"body{{margin:0;height:100vh;display:grid;place-items:center;background:{behind};"
        f"color:{ink};font:700 {52 if emoji else 58}vw/1 {family};overflow:hidden}}</style></head>"
        f"<body><span>{escape(symbol)}</span><script>"
        f"{_CHECK.replace('EMOJI', str(emoji).lower())}</script></body></html>"
    )


def _stored(conn, wanted: tuple[Look, ...]) -> tuple[int, tuple[bytes, ...]] | None:
    """(how far down `wanted`, the PNGs in the order of SIZES) of the best one drawn."""
    for at, look in enumerate(wanted):
        row = conn.execute(
            "select png_180, png_192, png_512 from icon_image where look = %s",
            (" ".join(look),),
        ).fetchone()
        if row is not None:
            return at, tuple(bytes(png) for png in row)
    return None


# When a look was last not drawn, and whether its own check threw (`_CHECK`).
_failed: dict[str, tuple[float, bool]] = {}


def _not_drawn(key: str, threw: bool) -> None:
    now = time.monotonic()
    for old in [k for k, (at, _) in _failed.items() if now - at >= RETRY_SECONDS]:
        del _failed[old]
    _failed[key] = (now, threw)


def draw(db, wanted: tuple[Look, ...]) -> bool:
    """Draw and keep the first of `wanted` the renderer can draw, unless it is there already.

    A look whose own check threw gives way to the next. False: the renderer gave no answer
    (down, busy, too slow) for a look, which is for later. An emoji or a letter then waits; a
    picture, which may itself be what the renderer fails on, lets the next look stand in."""
    answered = True
    for look in wanted:
        key = " ".join(look)
        with db.connect() as conn:
            if _stored(conn, (look,)):
                return answered
        at, threw = _failed.get(key, (-RETRY_SECONDS, False))
        if time.monotonic() - at < RETRY_SECONDS:
            if threw:
                continue
            answered = False
            if look[0] == PICTURE:
                continue
            return False
        if look[0] == PICTURE:
            with db.connect() as conn:
                row = conn.execute(
                    "select png from icon_picture where sha256 = %s limit 1", (look[1],)
                ).fetchone()
            if row is None:  # taken back since
                continue
            markup = _picture_html(bytes(row[0]))
        else:
            markup = _html(look)
        pngs = []
        for size in SIZES:
            png, errors = thumbs.render_report(markup, size, size)
            if png is None or errors:
                _not_drawn(key, threw=bool(errors))
                log.warning("icon not drawn: %s", errors or "no picture")
                if not errors:
                    answered = False
                    if look[0] != PICTURE:
                        return False
                break
            pngs.append(png)
        else:
            _failed.pop(key, None)
            if _keep(db, look, pngs):
                return answered
    return answered


def _keep(db, look: Look, pngs: list[bytes]) -> bool:
    """Store a drawn look. False for a picture no page has any more: it was taken away while
    it was drawn, and `store._forget_unused_pictures` has been and gone."""
    with db.connect() as conn, conn.transaction():
        if look[0] == PICTURE:
            conn.advisory_lock(store.PICTURES_LOCK_KEY)
            used = conn.execute(
                "select 1 from icon_picture where sha256 = %s limit 1", (look[1],)
            ).fetchone()
            if used is None:
                return False
        conn.execute(
            "insert into icon_image (look, png_180, png_192, png_512)"
            " values (%s, %s, %s, %s) on conflict (look) do nothing",
            (" ".join(look), *pngs),
        )
    return True


_waiting: dict[tuple[Look, ...], object] = {}
# The start-up pass: the tries each of its icons has left, and when the next one is due.
_tries: dict[tuple[Look, ...], int] = {}
_later: dict[tuple[Look, ...], tuple[float, object]] = {}
_lock = threading.Condition()
_working = False


def draw_in_background(db, wanted: tuple[Look, ...]) -> None:
    """`draw`, one at a time on one daemon thread: nobody waits for a browser."""
    global _working
    if not thumbs.available():
        return
    with _lock:
        if wanted in _later:  # asked for again when it is due
            return
        _waiting[wanted] = db
        if _working:
            _lock.notify()
            return
        try:
            threading.Thread(target=_work, name="page-icons", daemon=True).start()
            _working = True
        except RuntimeError:  # no thread to be had: the next call tries again
            log.warning("icon not drawn now: no thread")


def _work() -> None:
    global _working
    while True:
        with _lock:
            now = time.monotonic()
            for wanted in [w for w, (due, _) in _later.items() if due <= now]:
                _waiting[wanted] = _later.pop(wanted)[1]
            if not _waiting:
                if not _later:
                    _working = False
                    return
                _lock.wait(min(due for due, _ in _later.values()) - now)
                continue
            wanted = next(iter(_waiting))
            db = _waiting.pop(wanted)
        done = False
        try:
            done = draw(db, wanted)
        except Exception:
            log.exception("icon could not be drawn or stored")
        with _lock:
            left = _tries.pop(wanted, 1) - 1
            if left and not done:
                _tries[wanted] = left
                _later[wanted] = (time.monotonic() + RETRY_SECONDS, db)


def ready(db, artifact_id: str) -> None:
    """Ask for a page's icon once the page is stored. Never raises: the page is there."""
    try:
        _page(db, artifact_id)
    except Exception:
        log.exception("icon could not be asked for")


def _page(db, artifact_id: str) -> tuple[str, tuple[bytes, ...] | None] | None:
    """(title, the PNGs or None while none is drawn) of a live page, asking for a drawing when
    its best look has none. None: no such page. The CALLER has checked who may read it."""
    with db.connect() as conn:
        row = conn.execute(
            "select a.title, a.icon, a.icon_colour, p.sha256 from artifact a"
            " left join icon_picture p on p.artifact_id = a.id"
            " where a.id = %s and a.deleted_at is null",
            (artifact_id,),
        ).fetchone()
        if row is None:
            return None
        wanted = looks(artifact_id, *row)
        found = _stored(conn, wanted)
    if found is None or found[0] > 0:
        draw_in_background(db, wanted)
    return row[0], found[1] if found else None


def draw_every_page(db) -> None:
    """At start-up: the icons of pages from before there were any, so that the first reader of
    an old page finds one. One the renderer gives no answer for is asked for again every
    RETRY_SECONDS, START_TRIES times in all, by the one thread that draws."""
    with db.connect() as conn:
        rows = conn.execute(
            "select a.id, a.title, a.icon, a.icon_colour, p.sha256 from artifact a"
            " left join icon_picture p on p.artifact_id = a.id"
            " where a.deleted_at is null"
        ).fetchall()
    for row in rows:
        wanted = looks(*row)
        with _lock:
            _tries[wanted] = START_TRIES
        draw_in_background(db, wanted)


def _data(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode()


def _name(title: str) -> str:
    return " ".join(title.split()) or "Page"


def head_html(db, artifact_id: str) -> str:
    """What the page's own address carries in its head, or "" for a page that is gone. Never
    raises: a page opens without its icon."""
    try:
        page = _page(db, artifact_id)
    except Exception:
        log.exception("icon could not be read")
        return ""
    if page is None:
        return ""
    title, pngs = page
    # use-credentials: a manifest is fetched without cookies otherwise, and the gate refuses it.
    out = (
        f'<link rel="manifest" href="/a/{artifact_id}/manifest.json"'
        ' crossorigin="use-credentials">'
        f'<meta name="apple-mobile-web-app-title" content="{escape(_name(title))}">'
    )
    if pngs:
        src = _data(pngs[0])
        out += (
            f'<link rel="icon" type="image/png" sizes="180x180" href="{src}">'
            f'<link rel="apple-touch-icon" sizes="180x180" href="{src}">'
        )
    return out


def manifest(db, artifact_id: str) -> str | None:
    """The page's web app manifest, or None for a page that is gone.

    The scope is the page's own address and what is under it, never the whole gallery: Android
    takes an installed page for any address in its scope, so with "/" a second page could not
    be saved beside the first."""
    page = _page(db, artifact_id)
    if page is None:
        return None
    title, pngs = page
    address = f"/a/{artifact_id}"
    return json.dumps(
        {
            "id": address,
            "name": _name(title),
            "short_name": _name(title),
            "start_url": address,
            "scope": address,
            "display": "standalone",
            "icons": [
                {
                    "src": _data(png),
                    "sizes": f"{size}x{size}",
                    "type": "image/png",
                    "purpose": "any maskable",
                }
                for size, png in zip(SIZES[1:], (pngs or ())[1:], strict=False)
            ],
        }
    )
