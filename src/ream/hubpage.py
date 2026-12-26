"""A chat partner's question that stands on a page (`asked` with `page: {id, place}`).

The hub is the question's home; Ream shows a copy (`readside.Copy`). When the copy names a page
of the asking office, the page's own view shows it at its place: right under the element with
that id, or else under the heading with exactly that text. A place that is not there, now or in a
later version, is the top of the page. Nothing of the page's own content changes.

Which page belongs to which office is `REAM_PARTNER_OFFICES` (`agent=office` pairs). Unset, no
question of the partner's stands on any page, and `ream ask` works for every agent as it always
did. Set, it needs the gallery's own sign-in (`settings` refuses to start otherwise): the partner
takes an answer only with the id of the person who was signed in for that press.

An agent with an office asks in the hub, so that one question has one home (`refuse_ask`).
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from fastapi import HTTPException

from ream import readside, scanslots, settings, store
from ream.htmlbound import BoundedParser, Budget, TooComplex

if TYPE_CHECKING:
    from ream.db import Database

PAGE_ID = re.compile(r"[a-z2-7]{26}")
MAX_PLACE = 200
# How many of a page's questions are shown there, the newest first; the inbox has them all.
MAX_SHOWN = 50
# How long an answer may be on its way before the card says that it has not arrived.
CONFIRMED_WITHIN = timedelta(minutes=2)


def office_of(agent: str) -> str | None:
    """The office an agent is in the hub, or None."""
    return settings.current().partner_office_map().get(agent)


class AskInHub(HTTPException):
    """An agent with an office in the hub asked here: nothing is stored, and it is told where
    to ask. Answered with `"code": "ask_in_hub"` beside the sentence (`app.create_app`)."""

    code = "ask_in_hub"

    def __init__(self, page_id: str) -> None:
        super().__init__(
            409,
            f"Ask with the hub's ask and name this page: page {page_id}, place <element id "
            "or heading>. It then stands on the page and in your Slack thread, and one "
            "answer closes both. Nothing was stored here.",
        )


def refuse_ask(agent: str, page_id: str) -> None:
    if office_of(agent) is not None:
        raise AskInHub(page_id)


def _one_line(text: str) -> str:
    return " ".join(text.split())


class _Place(BoundedParser):
    def __init__(self, place: str) -> None:
        super().__init__(meter=Budget())
        self._want, self._text = place, _one_line(place)
        self._open: str | None = None
        self._words: list[str] = []
        self.found = False

    def handle_starttag(self, tag, attrs):
        if any(k == "id" and v == self._want for k, v in attrs):
            self.found = True
        if len(tag) == 2 and tag[0] == "h" and tag[1] in "123456":
            self._open, self._words = tag, []

    def handle_data(self, data):
        if self._open is not None:
            self._words.append(data)

    def handle_endtag(self, tag):
        if tag == self._open:
            self._open = None
            if self._text and _one_line("".join(self._words)) == self._text:
                self.found = True


def has_place(body: str, place: str | None) -> bool:
    """Whether the page has the place, as its author wrote it: an element id, or a heading's
    exact text. The browser finds it the same way (the page's shim, `content.py`); a page that builds itself
    with scripts may have it there and not here. A page that cannot be read has none."""
    if not place:
        return False
    try:
        with scanslots.slot(len(body)):
            parser = _Place(place)
            parser.feed(body)
            parser.close()
    except (TooComplex, scanslots.ScanBusy):
        return False
    return parser.found


def _page_agent(db: Database, page_id: str) -> str | None:
    """The agent of a page a question can stand on: not archived, not binned."""
    with db.connect() as conn:
        row = conn.execute(
            "select agent from artifact where id = %s and deleted_at is null"
            " and archived_at is null",
            (page_id,),
        ).fetchone()
    return row[0] if row else None


def placement(db: Database, page_id: str, place: str | None, asking_office: str) -> str:
    """Where a question stands: `place`, `top`, or `none` (only in the inbox): the page is not
    the asking office's, is closed, or is not there. The three are one answer, so an office
    learns nothing of a page that is not its own."""
    agent = _page_agent(db, page_id)
    if agent is None or office_of(agent) != asking_office:
        return "none"
    try:
        body = store.get_body(db, agent, page_id).body
    except store.NotFound:
        return "none"
    return "place" if has_place(body, place) else "top"


def questions(db: Database, page_id: str, agent: str) -> list[readside.Copy]:
    """The hub's questions that stand on this page of `agent`'s, the oldest first; a replaced
    one comes along, for what its successor changed."""
    office = office_of(agent)
    if office is None:
        return []
    found = [c for c in readside.page_copies(db, page_id) if c.asking_office == office]
    return found[-MAX_SHOWN:]


def signature(copies: list[readside.Copy]) -> str:
    """Moves when anything the page shows of its questions does."""
    seen = "|".join(state_of(c) for c in copies)
    return hashlib.sha256(seen.encode()).hexdigest()[:16]


def asked_as(copy: readside.Copy) -> str:
    """A name for what is asked, its words and its options: a letter means nothing without."""
    options = [[o["letter"], o["label"]] for o in copy.options]
    said = json.dumps([copy.title, options], ensure_ascii=True)
    return hashlib.sha256(said.encode()).hexdigest()[:16]


def still_asks(db: Database, qid: str, asked: str) -> bool:
    """Whether the open question `qid` is the one a form was drawn for. One that is not open
    is not judged here: whoever takes the answer refuses it."""
    copies = (c for c in readside.open_copies(db) if c.qid == qid)
    return all(asked_as(c) == asked for c in copies)


def late(copy: readside.Copy, now: datetime) -> bool:
    """An answer given here that the hub has not confirmed for a while."""
    if not copy.pending_answer or not copy.pending_at:
        return False
    sent = datetime.fromisoformat(copy.pending_at)
    return now - (sent if sent.tzinfo else sent.replace(tzinfo=UTC)) > CONFIRMED_WITHIN


def not_counted(copy: readside.Copy) -> dict | None:
    """The answer given here that the hub said did not count, while the question is still one
    to answer as far as is known here: {"answer", "text"}, what to put back into the form.
    None once anything else was said, or the hub told how the question stands."""
    if copy.state != "open" or copy.pending_answer or not copy.remarks:
        return None
    last = copy.remarks[-1]
    return last if last.get("counted") is False else None


def state_of(copy: readside.Copy) -> str:
    return (
        f"{copy.source} {copy.version} {copy.state} {copy.pending_answer or ''}"
        f" {len(copy.remarks)}{' late' if late(copy, datetime.now(UTC)) else ''}"
        f"{' back' if not_counted(copy) else ''}"
    )
