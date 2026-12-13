"""A PDF of any page the caller can read, on demand (runcove-5t3oj.159.3, slice 4).

`take` is what every surface calls (the HTTP route, the gallery, MCP and the CLI), as
`shots.take` is for a screenshot, and mirrors it: the page's body is read as a reader
(`as_reader=True`: a page the caller cannot read is "no such page", exactly as one that
is not there), stamped as a reader would see it, given its shared stylesheet inline, and
printed where a render would be made. Nothing is stored or cached, and a PDF is never a
page view (docs/agent/specs/2026-12-13-pdf-export-design.md).

With a renderer set (`REAM_RENDERER_URL`) the page goes to it (`renderwire.call_pdf`) and
no browser starts here; a renderer with no usable answer is 503 `renderer_unavailable`,
never a PDF made here instead. With none set the browser runs in this process
(`rendercore.print_pdf`), and with neither it is 501. A PDF counts against the same one
turn per agent as a screenshot (`shots.one_per_agent`): the two share a limit, a second
of either gets 429.

A refusal is a `PdfRefused` (status, detail, headers) the surface turns into its own
answer, except busy, which is `PdfBusy`: a `scanslots.ScanBusy`, so the app's and MCP's
existing busy handling answers it (503 with Retry-After).
"""

from __future__ import annotations

import contextlib
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

from ream import (
    access,
    fence,
    image_store,
    rendercore,
    renderwire,
    scanslots,
    settings,
    sharedinline,
    shots,
    stamp,
    store,
)

log = logging.getLogger("ream.pdfs")

NO_BROWSER = "this server has no browser: it cannot make PDFs"
BUSY = shots.BUSY
IN_FLIGHT = (
    "you already have a screenshot or a PDF being made: wait for it, then try again"
)
UNAVAILABLE = shots.UNAVAILABLE
FAILED = "the PDF failed on the server's side"

# The longest a download name's title part is, in characters (the ".pdf" is extra).
FILENAME_MAX_CHARS = 80


class PdfBusy(scanslots.ScanBusy):
    """Another render held the browser past the wait: 503 with Retry-After."""

    retry_after = rendercore.SHOT_SLOT_WAIT_SECONDS

    def __init__(self) -> None:
        Exception.__init__(self, BUSY)


class PdfRefused(Exception):
    """No PDF: `status` and `detail` are the answer; `headers` go with it."""

    def __init__(self, status: int, detail, headers: dict[str, str] | None = None):
        super().__init__(status)
        self.status = status
        self.detail = detail
        self.headers = headers

    @classmethod
    def of(cls, refused: shots.ShotRefused) -> PdfRefused:
        """The same refusal, as a PDF's."""
        return cls(refused.status, refused.detail, refused.headers)


@dataclass(frozen=True)
class Made:
    """A PDF and what the surface needs to answer with it. `filename` is ASCII and
    `filename_star` the UTF-8, percent-encoded one (RFC 5987), both safe to put in a
    header whatever the title held."""

    pdf: bytes
    pages: int
    version: int
    paper: str
    orientation: str
    theme: str
    filename: str
    filename_star: str

    @property
    def bytes(self) -> int:
        return len(self.pdf)

    @property
    def content_disposition(self) -> str:
        return (
            f'attachment; filename="{self.filename}"; '
            f"filename*=UTF-8''{self.filename_star}"
        )

    def __repr__(self) -> str:  # never the document's bytes
        return (
            f"Made(version={self.version}, pages={self.pages}, bytes={self.bytes}, "
            f"paper={self.paper!r}, orientation={self.orientation!r}, "
            f"theme={self.theme!r})"
        )


def available() -> bool:
    """A renderer is named or a browser is found: PDFs can be made here (what the
    gallery asks before it shows the menu item). The test `shots.take` makes."""
    return bool(settings.current().renderer_url) or rendercore.available()


def request_from(
    artifact_id: str,
    version: str | int | None,
    paper: str | None,
    orientation: str | None,
    theme: str | None,
) -> tuple[int | None, renderwire.PdfRequest]:
    """The checked (version, `PdfRequest`) for these parameters as a surface got them
    (text, or None when not given), or PdfRefused 422 naming the field. Checked before
    anything is read, so a bad request answers the same for every page."""
    if not isinstance(artifact_id, str) or not shots.ID_RE.fullmatch(artifact_id):
        raise PdfRefused(422, {"field": "id", "detail": "id is not a page id"})
    n = None
    if version is not None:
        text = str(version)
        if not shots.VERSION_RE.fullmatch(text) or int(text) < 1:
            raise PdfRefused(
                422, {"field": "version", "detail": "version is not a version number"}
            )
        n = int(text)
    try:
        request = renderwire.pdf_request(
            "a4" if paper is None else paper,
            "portrait" if orientation is None else orientation,
            "light" if theme is None else theme,
        )
    except renderwire.PdfRequestInvalid as exc:
        raise PdfRefused(422, {"field": exc.field, "detail": str(exc)}) from None
    return n, request


# What a download name must not hold: what a terminal must not be handed (`fence`), a
# tab or newline, and the invisible marks and spaces that reorder or hide text.
_UNSAFE = re.compile(
    "(?:" + fence.BODY_CONTROL.pattern + r")|[\t\n\u061c\u200b-\u200f\ufeff]"
)
# Quotes, slashes and backslashes end a quoted name or a path; the rest is what a file
# system or a header would treat as more than a name.
_PATH_AND_QUOTES = re.compile(r"[\"'`/\\]")
_ASCII_KEPT = re.compile(r"[^A-Za-z0-9 ._()+,&@!#-]")


def _clean(title: str) -> str:
    text = unicodedata.normalize("NFC", title if isinstance(title, str) else "")
    text = _UNSAFE.sub("", text)
    text = _PATH_AND_QUOTES.sub("", text)
    # Lone surrogates cannot be encoded; a title from the store has none.
    text = text.encode("utf-8", "ignore").decode("utf-8")
    text = " ".join(text.split())
    return text[:FILENAME_MAX_CHARS].strip(" .")


def filename_for(title: str, artifact_id: str, version: int) -> tuple[str, str]:
    """(an ASCII name, the UTF-8 name percent-encoded) for the download of this page's
    version, from its title: control characters, bidi marks, line separators, quotes,
    slashes and backslashes removed, white space folded, at most `FILENAME_MAX_CHARS`
    characters and no leading or trailing dot. A title that leaves nothing falls back to
    `ream-<id>-v<n>.pdf`, for both; a title with no ASCII letters keeps its own name in
    the UTF-8 one."""
    fallback = f"ream-{artifact_id}-v{version}.pdf"
    text = _clean(title)
    if not text:
        return fallback, quote(fallback, safe="")
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    ascii_text = " ".join(_ASCII_KEPT.sub("", ascii_text).split()).strip(" .")
    return (
        f"{ascii_text}.pdf" if ascii_text else fallback,
        quote(f"{text}.pdf", safe=""),
    )


@dataclass(frozen=True)
class Source:
    """What a reader was let read of a page, ready to print: the version's stored body,
    its number, the page's title and when that version was published."""

    body: str
    version: int
    title: str
    published_at: datetime

    def __repr__(self) -> str:  # never the page's body
        return f"Source(version={self.version}, bytes={len(self.body)})"


def read_as_agent(db, agent: str, artifact_id: str, version: int | None) -> Source:
    """The page as `agent` may read it (the current version unless `version` names
    another), or PdfRefused 404: a page it may not read answers exactly as "not there"."""
    try:
        if version is None:
            stored = store.get_body(db, agent, artifact_id, as_reader=True)
        else:
            stored = store.get_version_body(
                db, agent, artifact_id, version, as_reader=True
            )
        title, published_at = store.version_facts(
            db, agent, artifact_id, stored.version, as_reader=True
        )
    except store.NotFound:
        raise _not_found(version) from None
    return Source(stored.body, stored.version, title, published_at)


def read_as_person(db, person_id: str, artifact_id: str, version: int | None) -> Source:
    """The page as the gallery's `person_id` may read it (`access.person_may_read`, the
    one predicate the page view asks), or PdfRefused 404, the same for a page that is
    not there, one in the trash, one that person may not read and a version the page
    has not (a version the page view would not show: only a live one)."""
    with db.connect() as conn:
        row = conn.execute(
            "select title, current_version from artifact"
            " where id = %s and deleted_at is null",
            (artifact_id,),
        ).fetchone()
        if row is None or not access.person_may_read(conn, person_id, artifact_id):
            raise _not_found(version)
        title, current = row
        n = int(current) if version is None else version
        made = conn.execute(
            "select created_at from version where artifact_id = %s and n = %s"
            " and (status = 'live' or n = %s)",
            (artifact_id, n, int(current)),
        ).fetchone()
        if made is None:
            raise _not_found(version)
        body = store.version_bodies(conn, artifact_id, [n])[n]
    return Source(body, n, title, made[0])


def _not_found(version: int | None) -> PdfRefused:
    return PdfRefused(
        404, "no such page" if version is None else "no such page or version"
    )


def take(
    db,
    agent: str,
    artifact_id: str,
    version: int | None,
    request: renderwire.PdfRequest,
) -> Made:
    """The `Made` PDF of a page `agent` may read, or PdfRefused / PdfBusy. A page it
    may not read answers exactly as "not there". The version printed is the current one
    unless `version` names another; its stamp is that version's own publication time.
    The turn (`shots.one_per_agent`) is taken here, whoever wrote the page."""
    return make(
        read_as_agent(db, agent, artifact_id, version), artifact_id, agent, request
    )


def take_for_person(
    db,
    person_id: str,
    artifact_id: str,
    version: int | None,
    request: renderwire.PdfRequest,
) -> Made:
    """`take` for a gallery request: the page as the person may read it, and the turn
    held under `person:<id>` (so it is shared with that person's own other PDF and
    screenshot, never with an agent's, whose keys are agent names)."""
    return make(
        read_as_person(db, person_id, artifact_id, version),
        artifact_id,
        f"person:{person_id}",
        request,
    )


def make(
    source: Source, artifact_id: str, turn_key: str, request: renderwire.PdfRequest
) -> Made:
    """Print what a reader was let read. `turn_key` names whose one turn this is
    (`shots.one_per_agent`), shared with that key's screenshots."""
    stored = source
    url = settings.current().renderer_url
    binary = None
    if not url:
        binary = rendercore.browser_path()
        if binary is None:
            raise PdfRefused(501, {"renderer": False, "detail": NO_BROWSER})
    if rendercore.too_big_to_render(stored.body):
        raise PdfRefused.of(shots.page_too_big(stored.body))
    with contextlib.ExitStack() as turn:
        try:
            turn.enter_context(shots.one_per_agent(turn_key))
        except shots.ShotRefused as refused:
            raise PdfRefused(refused.status, IN_FLIGHT, refused.headers) from None
        # Stamped as a reader would see it: with when this version was published.
        html = stamp.apply(stored.body, stored.published_at)
        # A linked shared stylesheet is pasted in: a render has no origin to fetch it from.
        html = sharedinline.inline_shared_for_render(html)
        if url:
            try:
                pdf = renderwire.call_pdf(url, html, request)
            except renderwire.RenderUnavailable:
                log.warning("PDF not made: the renderer gave no usable answer")
                raise _unavailable() from None
            if pdf.outcome == "no_browser":
                # The renderer has no browser: the renderer is unusable, not this
                # server short of one.
                log.warning("PDF not made: the renderer has no browser")
                raise _unavailable()
        else:
            pdf = rendercore.print_pdf(binary, html, request)
    done = _taken(pdf, stored.body)
    filename, filename_star = filename_for(stored.title, artifact_id, stored.version)
    return Made(
        pdf=done.pdf,
        pages=done.pages,
        version=stored.version,
        paper=request.paper,
        orientation=request.orientation,
        theme=request.theme,
        filename=filename,
        filename_star=filename_star,
    )


def response_headers(made: Made) -> dict[str, str]:
    """The headers every surface that serves the PDF as a download sends: the stored
    answer's safe set, an attachment named from the title, never cached, and the
    document's facts under both header spellings (`x-ream-*` and the old `x-artifacts-*`)."""
    facts = {
        "x-ream-pdf-version": str(made.version),
        "x-ream-pdf-pages": str(made.pages),
        "x-ream-pdf-paper": made.paper,
        "x-ream-pdf-bytes": str(made.bytes),
    }
    return {
        **image_store.SERVE_HEADERS,
        "content-disposition": made.content_disposition,
        "cache-control": "private, no-store",
        **facts,
        **{k.replace("x-ream-", "x-artifacts-", 1): v for k, v in facts.items()},
    }


def _unavailable() -> PdfRefused:
    """The renderer gave no usable answer: 503, with no Retry-After (do not hammer it)."""
    return PdfRefused.of(shots.unavailable())


def _taken(pdf: renderwire.Pdf, body: str) -> renderwire.Pdf:
    """`pdf` if it is a document, else the refusal its outcome stands for."""
    outcome = pdf.outcome
    if outcome == "pdf":
        return pdf
    if outcome == "page_too_big":
        raise PdfRefused.of(shots.page_too_big(body))
    if outcome == "pdf_too_big":
        raise PdfRefused(
            413,
            {
                "field": "pdf",
                "limit": renderwire.PDF_MAX_BYTES,
                "detail": "the PDF is too large: it came to more than the limit",
            },
        )
    if outcome == "too_many_pages":
        raise PdfRefused(
            413,
            {
                "field": "pages",
                "limit": renderwire.PDF_MAX_PAGES,
                "detail": "the page prints on too many pages",
            },
        )
    if outcome == "timeout":
        raise PdfRefused(
            422,
            {
                "field": "page",
                "reason": "timeout",
                "detail": "the page took too long to render",
            },
        )
    if outcome == "memory":
        raise PdfRefused(
            422,
            {
                "field": "page",
                "reason": "memory",
                "detail": "the page used more memory than a render may",
            },
        )
    if outcome == "busy":
        raise PdfBusy()
    if outcome == "no_browser":
        raise PdfRefused(501, {"renderer": False, "detail": NO_BROWSER})
    raise PdfRefused(500, FAILED)
