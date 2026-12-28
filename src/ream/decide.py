"""`artifacts-decide`: pose a question to Jeremy, and read what he said back.

homelab-ij8.24. Asking him a lettered question is the single most important
thing this service does -- it is the reason it exists rather than being a
pastebin -- and until now it was the one thing with no command. Publishing had
`artifacts-publish` from the first day; decisions shipped the HTTP API and
nothing else, so every seat that wanted to ask him something hand-rolled a curl
with its key on the command line. Two of those were written in this very
session, by the seat that owns the service, which is about as clear a signal as
the gap can give.

Jeremy's standing criterion, 20 Sep 2026: "ideally agents can take all the same
actions a human can." His side of a decision has been a browser form since the
beginning. This is the other side of it.

The key is read exactly as `artifacts-publish` reads it -- same file, same
shape check, same `Authorization: Bearer` and nothing else. It never crosses a
command line and never appears in output, including in an error.

THE ONE ASYMMETRY IS DELIBERATE and is not fixed here. An agent may not ANSWER
as him. `record` exists instead: it stores words he gave somewhere else with
the source and the seat that relayed them, so the answer survives without being
disguised as a tap. The service refuses `--source page` for that reason, and so
this never offers it.
"""

import argparse
import hashlib
import json
import os
import random
import re
import shlex
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlencode

from ream import (
    envnames,
    fence,
    images,
    news,
    pickup,
    plugin_cli,
    selfupdate,
    textvars,
)
from ream.cli import prog_name
from ream.client import (
    Conflict,
    HTTPFailure,
    UsageError,
    _api_base,
    _download,
    _request,
    _resolve_key,
    _upload_image,
    declared_session,
    installed_stamp,
    maybe_rotate,
    session_label,
    use_session,
    warn_if_unlabelled,
)
from ream.client import (
    _Parser as _StaleAwareParser,
)

_w = textvars.words


def _read_text_arg(value: str) -> str:
    """`-` reads the text from stdin; stdin cannot be replayed, so the tool never re-execs."""
    if value != "-":
        return value
    selfupdate.note_mutation()
    return sys.stdin.read()


def _options(pairs: list[str]) -> list[dict]:
    """`--option a=Do the simple thing` -> [{"letter": "a", "label": "..."}].

    Split on the FIRST `=` only, so a label may contain one. The letter is
    whatever precedes it, lowercased and stripped -- the service validates the
    set (unique, sequential from "a", non-empty labels) and returns one error
    naming the field, so this does not second-guess it. Duplicating that
    validation here would give two different messages for the same mistake
    depending on which layer caught it first.
    """
    options = []
    for pair in pairs:
        letter, sep, label = pair.partition("=")
        if not sep or not label.strip():
            raise UsageError(
                f"--option must be LETTER=LABEL, got {pair!r}\n"
                '  ream ask <id> --question "..." '
                '--option a="the recommended one" --option b="the other"'
            )
        options.append({"letter": letter.strip().lower(), "label": label.strip()})
    return options


def _with_previews(options: list[dict], pairs: list[str]) -> list[dict]:
    """`--preview a=TEXT` (TEXT `-` reads stdin) adds a preview to option a. The service
    checks its size and line count; here only the shape and that the letter is asked."""
    by_letter = {o["letter"]: o for o in options}
    if sum(1 for pair in pairs if pair.partition("=")[2] == "-") > 1:
        raise UsageError(
            "--preview LETTER=- reads stdin, which can be read once: give at most one"
            " preview as -, and the others as text"
        )
    for pair in pairs:
        letter, sep, preview = pair.partition("=")
        letter = letter.strip().lower()
        if not sep or not preview or letter not in by_letter:
            raise UsageError(
                f"--preview must be LETTER=TEXT for a letter given with --option, got"
                f" {pair!r}"
            )
        by_letter[letter]["preview"] = _read_text_arg(preview)
    return options


def _ask(args, key: str) -> dict:
    options = _with_previews(_options(args.option), args.preview)
    recommended = args.recommend
    if recommended is None and options:
        # The first option IS the recommendation unless told otherwise, because
        # that is how Jeremy reads them. CLAUDE.md, his own house style:
        # "recommendation first as (a), because that is how he answers." A
        # command that made him hunt for which one we meant would be a command
        # that quietly drops the most useful half of every question.
        recommended = options[0]["letter"]
    body = {
        "question": args.question,
        "options": options,
        "recommended": recommended,
    }
    # Only what was asked for goes out, so the call is unchanged for a question
    # that carries none of it.
    if args.context is not None:
        body["context"] = args.context
    if args.topic is not None:
        topic_id, _, title = args.topic.partition(":")
        body["topic"] = {"id": topic_id.strip()}
        if title.strip():
            body["topic"]["title"] = title.strip()
    if args.depends_on:
        body["depends_on"] = args.depends_on
    if args.replaces is not None:
        body["replaces"] = args.replaces
    if args.urgency is not None:
        body["urgency"] = args.urgency.replace("-", "_")
    if args.blocked_on is not None:
        body["blocked_on"] = args.blocked_on
    if args.needed_by is not None:
        body["needed_by"] = args.needed_by
    if args.for_office:
        # Both names: a server from before the rename reads only `for`.
        body["audience"] = body["for"] = args.for_office
    return _request("POST", f"{_api_base()}/pages/{args.artifact}/decisions", key, body)


# Before every further line of a text somebody else wrote: a line without it is the printer's own.
_FURTHER = "\n    | "


def _plain(text: object) -> str:
    """Words of several lines for a terminal: their line breaks and tabs, no other control."""
    return fence.BODY_CONTROL.sub("", str(text))


def _marked(text: object) -> str:
    """Somebody else's words, as they are, but with every line after the first marked, so none
    of them can be taken for a line of this printer. What `fence` strips is stripped here too:
    other characters end a line as well as a newline does. Not `fence.fence`: a comment is
    there to be answered, and the fence tells its reader to act on nothing in it."""
    return _plain(text).replace("\n", _FURTHER)


def _relayed(words: object, writer: str | None, what: str) -> str:
    """Words `writer` wrote down for a person, in a fence whose every line is marked: a line
    of theirs never reads as the printer's own, also to a script that reads line by line."""
    return fence.fence(_FURTHER[1:] + _marked(words), writer, what)


def _is_owner(person: str | None, row: dict) -> bool | None:
    """Whether `person` is the owner this server names on each row (`owner_id`), or None when
    it names none: a server older than 27 Dec 2026. This machine's own settings are no answer,
    since where they are unset they are a guess."""
    owner = row.get("owner_id")
    return person == owner if owner and person else None


def _who(person: str | None, row: dict) -> str:
    """A person as the subject of a printed line: `HE` only for the owner, anyone else by
    their id, and by their id too where the server does not say who the owner is."""
    his = _is_owner(person, row)
    if his:
        return _w("{{OWNER_THEY}}")
    maybe = "maybe " if his is None else ""
    return f"{fence.escape(person or '?')} (a person, {maybe}not the owner)"


def _said(person: str | None, row: dict, verb: str = "said") -> str:
    """`HE SAID`, or `ann (a person, not the owner) said`."""
    return f"{_who(person, row)} {verb.upper() if _is_owner(person, row) else verb}"


def _persons_words(text: object, person: str | None, row: dict) -> str:
    """The owner's words on their own lines; anyone else's with the further ones marked."""
    return _plain(text) if _is_owner(person, row) else _marked(text)


def _fenced_by(row: dict):
    """How `_fmt` writes the words of a question a signed-in app asked: `wrap(text, what)`
    puts them inside a fence labelled with the asker, since they are its words and the
    reader is an agent (and a terminal). A row nobody but the page's agent asked is written
    as it is, its further lines marked (`_marked`)."""
    asker = row.get("asked_by")
    if not asker:
        return lambda text, what: _marked(text)
    return lambda text, what: fence.fence(str(text), asker, what)


def _carries(row: dict, wrap=None) -> list[str]:
    """What a question carries, one compact line each, and only what is set:
    nothing at all for a plain question. `wrap(text, what)` fences the words an app
    wrote (the title, the blocked-on text, the context); None takes `_fenced_by`'s."""
    wrap = wrap or _fenced_by(row)
    lines = []
    marks = []
    topic = row.get("topic")
    if topic:
        title = wrap(topic.get("title"), "the topic title")
        marks.append(f"topic {topic.get('id')} ({title})")
    urgency = row.get("urgency") or "when_you_can"
    if urgency == "blocking":
        marks.append(f"BLOCKING: {wrap(row.get('blocked_on'), 'the blocked-on text')}")
    elif urgency == "by":
        marks.append("urgency by")
    if row.get("needed_by"):
        marks.append(f"needed by {row['needed_by']}")
    if marks:
        lines.append("  " + " · ".join(marks))
    links = []
    if row.get("depends_on"):
        links.append("depends on " + ", ".join(row["depends_on"]))
    if row.get("held_by"):
        links.append("HELD until answered: " + ", ".join(row["held_by"]))
    if row.get("replaces"):
        links.append(f"replaces {row['replaces']}")
    if row.get("replaced_by"):
        links.append(f"REPLACED by {row['replaced_by']}")
    audience = row.get("audience", row.get("for"))
    if audience:
        links.append("also needed by " + fence.escape(", ".join(audience)))
    if links:
        lines.append("  " + " · ".join(links))
    if row.get("context"):
        lines.append(f"  context: {wrap(row['context'], 'the question context')}")
    return lines


def _set_aside_line(row: dict) -> str:
    """`SET ASIDE since 2026-11-02 13:40, page archived`: an open question whose page
    is archived or binned (2 Nov 2026). Said apart from "unanswered" because the two
    need opposite responses: this one cannot be answered until the page is back."""
    since = (row.get("set_aside_since") or "")[:16]
    by = f" by {fence.escape(row['set_aside_by'])}" if row.get("set_aside_by") else ""
    return (
        f"  SET ASIDE since {since}, page {row.get('set_aside_why') or 'archived'}"
        f"{by} -- "
        + _w("not waiting on {{owner_them}}; it is open again if the page comes back")
    )


def _answered(row: dict) -> bool:
    """He has answered: a letter, or (a form) a submitted record. A form's `answer` stays
    null, so a test of `answer` alone calls a submitted form unanswered."""
    return bool(row.get("answer") or row.get("answer_record"))


# Sources whose words are his own, so the office prints them unfenced: no source at all (an
# answer older than the column), 'page' (his tap) and 'slack' (his verified press in Slack:
# only core's partner_in writes it, with the owner as `by` and the note from the verified
# event, and `decisions.register_source` refuses relay=True for it, `_NEVER_RELAYED`).
# Every other source is a relay, another agent's text about what he said, and is fenced:
# terminal, telegram, in-person, other, mcp and any plug-in source registered with relay=True.
# Known limit: the CLI cannot see the plug-in registry, so a plug-in source registered with
# relay=False (a verified press, like slack) is still fenced here, which errs on the safe side.
_HIS_OWN_SOURCES = (None, "page", "slack")


def _is_relay(source: str | None) -> bool:
    """The answer (or form field) came by a relay, so its words are fenced."""
    return source not in _HIS_OWN_SOURCES


def _relay_how(source: str) -> str:
    """How a relayed answer reached the record. A signed-in app's `mcp` is said as what it
    is (the owner spoke in the app's chat; the app wrote it down), never as a tap."""
    if source == "mcp":
        return "passed on by a signed-in app (mcp), not tapped"
    return f"relayed from {source}"


def _speaker(person: str | None, source: str | None, relayer: str | None) -> str:
    """Whose answer it is, and, when a seat relayed it, which seat: `<owner-id> (relayed by
    ops-seat)`. The person is the speaker in a form and in a single answer alike; the
    relaying seat is only ever the relayer."""
    who = fence.escape(person or "?")
    if not _is_relay(source) or not relayer:
        return who
    # The relayer is a key's or an app's name, so it is printed as data, like the asker.
    return f"{who} (relayed by {fence.label_of(relayer)!r})"


def _fmt_form(row: dict) -> list[str]:
    """A form's merged record: who and when, one `name: value` line per field (a relayed
    field says who relayed it from where), then the blanks, the stale fields with the
    version each was given on, a reopened form, and the ack hint."""
    people = row.get("answers") or []
    if len(people) > 1:
        # Several people answered: one block each, oldest first (`answers`); with one
        # person the record below is the whole story, as it always was.
        name = (row.get("answer_record") or {}).get("form", row.get("form_name", "?"))
        lines = []
        for p in people:
            rec = {**p, "form": name, "answered_by": p.get("person")}
            lines.extend(_form_block(rec, row, p.get("source"), p.get("recorded_by")))
        if (row.get("answer_record") or {}).get("reopened"):
            lines.append("  REOPENED: a required field has no current answer")
        if not row.get("acknowledged_at"):
            lines.append("  NOT YET ACKNOWLEDGED -- ream ack " + row["id"])
        return lines
    lines = _form_block(
        row["answer_record"], row, row.get("answer_source"), row.get("recorded_by")
    )
    if not row.get("acknowledged_at"):
        lines.append("  NOT YET ACKNOWLEDGED -- ream ack " + row["id"])
    return lines


def _form_block(rec: dict, row: dict, source, recorder) -> list[str]:
    """One person's answer to a form (see `_fmt_form`)."""
    person = rec.get("answered_by") or row.get("answered_by")
    by = _speaker(person, source, recorder)
    if _is_relay(source):
        how = _relay_how(source)
    elif _is_owner(person, row):
        how = _w("{{owner_they}} submitted it")
    else:
        how, by = "submitted on the page", _who(person, row)
    form = fence.escape(rec.get("form", row.get("form_name", "?")))
    head = f"  FORM {form} "
    head += f"(version {rec.get('version', '?')}, {how}, by {by}, "
    head += f"{rec.get('answered_at', '?')})"
    lines = [head]
    sources = rec.get("sources") or {}
    for name, value in (rec.get("answers") or {}).items():
        if name in (rec.get("blank") or []):
            shown = "(blank)"
        elif isinstance(value, list):
            shown = ", ".join(str(v) for v in value)
        elif isinstance(value, bool):
            shown = "yes" if value else "no"
        else:
            shown = str(value)
        src = sources.get(name) or {}
        relayed = _is_relay(src.get("source"))
        if (
            relayed
            and name not in (rec.get("blank") or [])
            and not isinstance(value, bool)
        ):
            # A value someone wrote down for him, not one he tapped: it is that writer's
            # text, so it is fenced under the name that recorded it.
            shown = _relayed(shown, src.get("by") or recorder, "a form field value")
        elif not relayed:
            shown = _persons_words(shown, person, row)
        if relayed:
            by_whom = fence.label_of(src.get("by") or recorder)
            shown += f"   [{_relay_how(src['source'])} by {by_whom!r}]"
        lines.append(f"  {fence.escape(name)}: {shown}")
    if rec.get("blank"):
        lines.append(f"  blank: {fence.escape(', '.join(rec['blank']))}")
    if rec.get("reopened"):
        lines.append("  REOPENED: a required field has no current answer")
    for item in rec.get("stale") or []:
        if not isinstance(item, dict):
            lines.append(f"  stale: {fence.escape(item)}")
            continue
        why = "removed" if item.get("reason") == "removed" else "changed"
        text = item.get("text") or item.get("value")
        if _is_relay(item.get("source")) and text is not None:
            text = _relayed(text, item.get("by") or recorder, "a form field value")
        else:
            text = _persons_words(text, person, row)
        lines.append(
            f"  stale (answered on version {item.get('version', '?')}, question {why}"
            f" since): {fence.escape(item.get('name', '?'))} = {text}"
            + (f"   [was: {fence.escape(item['label'])}]" if item.get("label") else "")
        )
    return lines


def _receipt_lines(row: dict) -> list[str]:
    """`RECEIPT <state>: <note>` for what the asking agent said it did with his answer."""
    rec = row.get("receipt")
    if not isinstance(rec, dict) or not rec.get("state"):
        return []
    state = str(rec["state"]).replace("_", "-")
    if rec.get("lapsed"):
        state += " (lapsed)"
    line = f"  RECEIPT {state}"
    if rec.get("note"):
        line += f": {fence.escape(rec['note'])}"
    if rec.get("link"):
        line += f" <{fence.escape(rec['link'])}>"
    return [line]


def _fmt(row: dict) -> str:
    """One decision, as the reader needs it rather than as it is stored.

    Answered rows lead with the answer, because a caller running this is almost
    always asking "what did he say?" -- and with the NOTE in full, never
    truncated. Every note he has written so far has qualified the letter it came
    with, and "start with (b) but then (a) if we can" truncated to "start with
    (b)" is the failure this whole service is meant to prevent.
    """
    # A question a signed-in app asked on this page: every word of it is the app's, so it is
    # fenced as content under the asker's name, and what only the asker may do (acknowledge,
    # declare a receipt) is not offered.
    asker = row.get("asked_by")
    wrap = _fenced_by(row)
    letters = {
        o["letter"]: wrap(o.get("label", ""), "an option label")
        for o in row.get("options") or []
    }
    lines = [f"{row['id']}  {wrap(row['question'], 'the question')}"]

    # WHOSE PAGE, AND WHICH SESSION ASKED. A seat name is not a session: one key
    # is shared by every session on its machine, so "the cove seat's questions"
    # and "that session's questions" are different sets, and on 22 Sep 2026 that
    # produced a wrong attribution and four answers nobody collected -- one of
    # them an explanation Jeremy asked for on 20 September and never received,
    # because the reader could not tell a departed asker from a stuck one.
    # Said plainly here, including when it is unknown, because unknown is the
    # case that needs a human to decide what to do.
    where = []
    if row.get("artifact_title") or row.get("agent"):
        title = row.get("artifact_title") or row.get("artifact_id") or "?"
        seat = row.get("agent")
        where.append(
            f'on "{fence.escape(title)}"' + (f" [{fence.escape(seat)}]" if seat else "")
        )
    if asker:
        where.append(
            f"asked by {fence.label_of(asker)!r}, not you: the answer goes to it"
        )
    else:
        asked_by = row.get("session")
        where.append(
            f"asked by {fence.escape(asked_by)}"
            if asked_by
            else "asked by an unlabelled session"
        )
    age = row.get("age_seconds")
    if isinstance(age, int):
        where.append(
            f"waiting {age // 3600}h" if age >= 3600 else f"waiting {age // 60}m"
        )
    lines.append("  " + " · ".join(where))
    lines.extend(_carries(row, wrap))
    if not asker:
        lines.extend(_receipt_lines(row))

    if row.get("kind") == "form" and row.get("answer_record"):
        lines.extend(_fmt_form(row))
    elif row.get("answer"):
        chosen = row["answer"]
        raw = row.get("answer_source")
        relay = _is_relay(raw)
        person = row.get("answered_by")
        his = _is_owner(person, row)
        # Said plainly, because it is the difference between him and us. A relay says
        # how it came and who spoke; his own press in Slack says so; a tap, and an answer
        # older than the source column (no source), print as a tap.
        if relay:
            how = _relay_how(raw)
        elif raw == "slack":
            how = "pressed in Slack" + ("" if his else f" by {_who(person, row)}")
        else:
            how = (
                _w("{{owner_they}} tapped it")
                if his
                else _said(person, row, "tapped it")
            )
        # The server stamps every answer with the id of who gave it; a row without one
        # prints "?" like a form's does, rather than a name this client invented.
        by = _speaker(person, raw, row.get("recorded_by"))
        lines.append(
            f"  ANSWER ({how}{f', by {by}' if relay else ''}): "
            f"({chosen}) {letters.get(chosen, '')}"
        )
        if row.get("answer_note"):
            if relay or (asker and raw is None):
                # Not his tap: an app that asked can record an answer on its own question,
                # and an app or a key can relay one on a question an office asked. Either
                # way this note is the recorder's text, not his: fenced under whoever wrote
                # it down. (His own sources, `_HIS_OWN_SOURCES`, print as HE SAID, or under
                # the name of whoever else pressed; a row with no source at all, an answer
                # older than the column, does too unless an app asked it.)
                writer = row.get("recorded_by") or asker
                lines.append(
                    f"  THE RECORDED ANSWER'S NOTE (written down by "
                    f"{fence.label_of(writer)!r}, not a tap): "
                    + _relayed(row["answer_note"], writer, "the recorded answer")
                )
            else:
                note = _persons_words(row["answer_note"], person, row)
                lines.append(f"  {_said(person, row)}: {note}")
        when = row.get("said_at") or row.get("answered_at")
        if when:
            lines.append(f"  when: {when}")
        if not row.get("acknowledged_at") and not asker:
            lines.append("  NOT YET ACKNOWLEDGED -- ream ack " + row["id"])
            # Two states, opposite responses: an asker that never came back is
            # not the same as one that is reading its feed and still not acting.
            state = row.get("collect_state")
            if state == "no_reader":
                lines.append(
                    "  NOBODY HAS READ THIS SEAT'S FEED SINCE "
                    + (_w("{{OWNER_THEY}} ANSWERED") if his else "THE ANSWER CAME")
                    + " -- the asker "
                    "is not running; somebody else has to take this one"
                )
            elif state == "stuck":
                seen = (row.get("last_read_at") or "")[:16]
                lines.append(
                    "  the asker HAS read its feed since "
                    + (_w("{{owner_they}} answered") if his else "the answer came")
                    + f" ({seen}) and has "
                    "still not taken it -- something is alive and not acting"
                )
    else:
        previews = {o["letter"]: o.get("preview") for o in row.get("options") or []}
        for letter, label in letters.items():
            mark = " <- recommended" if letter == row.get("recommended") else ""
            lines.append(f"  ({letter}) {label}{mark}")
            if asker and previews.get(letter):
                lines.append(
                    "      preview: " + wrap(previews[letter], "an option preview")
                )
        # Withdrawn and still-waiting are completely different states and used
        # to print identically -- `close` answered with the word "unanswered",
        # which is true and reads as "nothing happened". Caught by running the
        # command against the live service rather than by reading it.
        if row.get("closed_at"):
            lines.append(f"  WITHDRAWN at {row['closed_at']}, never answered")
        elif row.get("set_aside"):
            # Parked, not dropped: not waiting on him, and not closed either.
            lines.append(_set_aside_line(row))
        else:
            # An app's question is answered to the app, so there is nothing to wait for here.
            lines.append(
                "  unanswered"
                + ("" if asker else f" (to wait for it: ream wait {row['id']})")
            )
        if row.get("reopened_at") and not row.get("set_aside"):
            lines.append(
                f"  REOPENED {row['reopened_at'][:16]}: the page came back, "
                "and this question with it"
            )
    # WHAT HAPPENED SINCE, under answered and unanswered alike. An outcome on an
    # OPEN question is the one with teeth: if the framing was corrected after it
    # was posed, Jeremy could answer the old question by accident.
    for outcome in row.get("outcomes") or []:
        who = outcome.get("session") or outcome.get("agent")
        lines.append(
            f"  SINCE ({outcome['created_at'][:16]}, {fence.escape(who)}): "
            + _marked(outcome["body"])
        )
    # The thread under his note, so `answers` shows the conversation and not
    # only the letter and the note.
    for reply in row.get("replies") or []:
        body = reply.get("body") or ""
        author = reply.get("author")
        if reply.get("author_kind") == "human":
            who = _said(author, reply, "replied")
            body = _persons_words(body, author, reply)
        elif asker:
            # On a question an app asked, a thread's other voices are agents or apps too:
            # the name is shown as data and the words fenced under it.
            who = f"{fence.label_of(author)!r} replied"
            body = fence.fence(body, author, "a reply")
        else:
            who = f"{fence.escape(author)} replied"
            body = _marked(body)
        lines.append(f"  REPLY ({(reply.get('created_at') or '')[:16]}, {who}): {body}")
    return "\n".join(lines)


def _header(headers: dict, name: str) -> str | None:
    """A response header the service sends as `x-ream-<name>` (and, for good, as
    `x-artifacts-<name>`): the new name, else the old one from a service not yet moved."""
    return headers.get(f"x-ream-{name}") or headers.get(f"x-artifacts-{name}")


def _get_decisions(url: str, key: str) -> list[dict]:
    """GET /decisions, following the pages. The service cuts a long list and says
    so in `X-Ream-Truncated`; a listing that stopped there without saying
    would read as complete, which for `--all --open-only` means "nothing else is
    waiting". So follow `X-Ream-Next` to the end, and if the service says
    it cut the list but names no way on, warn loudly on stderr rather than
    pass the partial list off as whole."""
    rows: list[dict] = []
    after: str | None = None
    while True:
        seen: dict = {}
        page_url = url + (f"&after={after}" if after else "")
        rows.extend(_request("GET", page_url, key, None, headers_out=seen) or [])
        if (_header(seen, "truncated") or "").lower() != "true":
            return rows
        after = _header(seen, "next")
        if not after:
            print(
                f"warning: the service cut this list at {len(rows)} rows and gave "
                "no way to get the rest; it is NOT complete",
                file=sys.stderr,
            )
            return rows


def _aside_section(row: dict) -> str | None:
    """The heading `list` puts before the first set-aside row."""
    return _w(
        "SET ASIDE (not waiting on {{owner_them}}; open again if the page comes back)"
    )


def _print_rows(rows: list[dict], *, empty: str, section=None) -> int:
    if not rows:
        # Not silence. An empty result and a broken call look identical when
        # both print nothing, and this repo has already lost a shift to exactly
        # that (ij8.51: a wait client reported silence over answers it had been
        # handed). Say which one it is.
        print(empty)
        return 0
    if section is None:
        print("\n\n".join(_fmt(row) for row in rows))
        return 0
    blocks, heading_shown = [], False
    for row in rows:
        if row.get("set_aside") and not heading_shown:
            heading_shown = True
            blocks.append(section(row))
        blocks.append(_fmt(row))
    print("\n\n".join(blocks))
    return 0


def _new_answers(rows: list[dict]) -> list[dict]:
    """Answered and not yet acknowledged: what an agent must act on."""
    return [r for r in rows if _answered(r) and not r.get("acknowledged_at")]


# The two events that say a question was parked or came back (2 Nov 2026), and the
# name each goes by on a line and in --json.
_ASIDE_EVENTS = {"decision_set_aside": "set_aside", "decision_reopened": "reopened"}

# Exit code of a `wait --page` that has nothing left to wait on because every
# question it was waiting on is set aside. Distinct from 3 (timeout) and 4-8 (review).
_SET_ASIDE_EXIT = 9
# Of a `wait QUESTION-ID`: the person wrote under the question and marked no option. As for a
# review, 7 is "something to read and no answer yet".
_REMARK_EXIT = 7

# Exit code of a wait that was woken by a question the owner's signed-in Claude asked on
# one of this office's pages (`question_asked`, 1 Dec 2026). Distinct from 0 (answers), 3
# (timeout), 4-8 (review) and 9 (set aside): the caller branches on it.
_QUESTION_EXIT = 10

# A reader wrote data on this office's live page (`page_data_changed`): the wait exits with this
# when it had nothing else to report.
_DATA_EXIT = 11
# A reader's batch is at most this many writes (`pagedb.READER`), so every write an event is
# about lies after `seq - _READER_BATCH`.
_READER_BATCH = 20


def _aside_view(row: dict) -> dict:
    """An event row as the `--json` shape a waiter prints for it."""
    why = (row.get("summary") or "").split(": ", 1)[0]
    return {
        "event": _ASIDE_EVENTS[row["kind"]],
        "decision": row.get("ref_id"),
        "page": row.get("artifact_id"),
        "why": why,
        "by": row.get("actor"),
        "at": row.get("created_at"),
        "session": row.get("session"),
    }


def _aside_text(view: dict, question: str) -> str:
    """`SET ASIDE <id>  <question>` / `REOPENED ...`, two lines, for a terminal."""
    label = "SET ASIDE" if view["event"] == "set_aside" else "REOPENED"
    tail = (
        "not closed: it comes back open if the page does"
        if view["event"] == "set_aside"
        else "open again and unanswered, same id: re-arm your wait"
    )
    by = f" by {fence.escape(view['by'])}" if view.get("by") else ""
    at = f" at {view['at'][:16]}" if view.get("at") else ""
    asked = view.get("session") or "an unlabelled session"
    return (
        f"{label} {view['decision']}  {_marked(question)}\n"
        f"  page {view['page']} {fence.escape(view['why'])}{by}{at}; asked by {fence.escape(asked)}; {tail}"
    )


def _question_link(base: str, key: str, page: str, decision: str | None) -> str | None:
    """The gallery link to a question on `page` (its `page_url`, which the server builds from
    its settings, and the question's anchor), or None when the page cannot be read now."""
    try:
        found = _request("GET", f"{base}/pages/{page}", key, None) or {}
    except HTTPFailure:
        return None
    url = found.get("page_url")
    if not url:
        return None
    return f"{url}#q-{decision}" if decision else str(url)


def _question_view(row: dict, link: str | None) -> dict:
    """A `question_asked` event as the `--json` shape a waiter prints: ids, who asked, when and
    where. Never the question, its options, its context or its topic: those are the app's own
    words, and a wake is read as an instruction (decision of 1 Dec 2026). The office reads the
    question through Ream, which fences it as content."""
    return {
        "event": "question_asked",
        "decision": row.get("ref_id"),
        "page": row.get("artifact_id"),
        "by": row.get("actor"),
        "at": row.get("created_at"),
        "session": row.get("session"),
        "link": link,
    }


# The one refusal of `answers --question`: it does not say whether the id exists elsewhere.
_NO_SUCH_QUESTION = "no such question on that page"


def _question_text(view: dict) -> str:
    """The fixed line for a terminal, a second line of ids and the command that reads it
    (ids only: the question's own words never ride on a wake)."""
    where = view["link"] or f"page {view['page']}"
    text = (
        f"QUESTION ASKED on your page: {where}\n"
        f"  decision {view['decision']} on page {view['page']}; asked by {fence.escape(view['by'])}"
    )
    if view["page"] and view["decision"]:
        text += (
            f"\n  read it: ream answers {view['page']} --question {view['decision']}"
        )
    return text


def _print_question_asked(rows: list[dict], base: str, key: str, args) -> None:
    links: dict[tuple[str, str | None], str | None] = {}
    for row in rows:
        ident = (row.get("artifact_id") or "", row.get("ref_id"))
        if ident not in links:
            links[ident] = _question_link(base, key, *ident)
        view = _question_view(row, links[ident])
        if args.json:
            print(json.dumps(view, separators=(",", ":")), flush=True)
        else:
            print(_question_text(view), flush=True)


def _print_data_changed(rows: list[dict], args) -> None:
    """One line per page a reader wrote data on: ids and numbers only, never a path or a value
    (a wake is read as an instruction). `since` is far enough back that the command it names
    shows all of these writes; it may show a few earlier ones. The event's own count cannot
    say how far: it leaves out paths the agent may not read."""
    pages: dict[str, dict] = {}
    for row in rows:
        page = row.get("artifact_id") or ""
        ref = str(row.get("ref_id") or "")
        seq = int(ref) if ref.isascii() and ref.isdigit() else 0
        since = max(0, seq - _READER_BATCH)
        view = pages.setdefault(
            page, {"event": "data_changed", "page": page, "since": since, "seq": seq}
        )
        view["since"] = min(view["since"], since)
        view["seq"] = max(view["seq"], seq)
    for view in pages.values():
        if args.json:
            print(json.dumps(view, separators=(",", ":")), flush=True)
        else:
            print(
                f"DATA CHANGED on your page {view['page']}: read it: "
                f"ream db changes {view['page']} --since {view['since']}",
                flush=True,
            )


def _print_aside(views: list[tuple[dict, str]], args) -> None:
    for view, question in views:
        if args.json:
            print(json.dumps(view, separators=(",", ":")), flush=True)
        else:
            print(_aside_text(view, question), flush=True)


def _duration(text: str) -> float:
    """'55m', '90s', '2h', or plain seconds; 'forever' is 0 (no limit)."""
    if (text or "").strip().lower() == "forever":
        return 0.0
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smh]?)\s*", text or "")
    if not match:
        raise UsageError(f"--timeout must look like 55m, 90s or 2h, got {text!r}")
    return float(match.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600}[match.group(2)]


def _office_of(label: str | None) -> str:
    return (label or "").split("/", 1)[0].strip()


def _said_at(row: dict) -> str:
    """When a comment last said something: a person's edit counts from when it was sent."""
    edited = row.get("edited_at") if row.get("author_kind") == "human" else None
    return edited or row.get("created_at") or ""


def _last_said(messages: list[dict]) -> dict:
    return max(reversed(messages), key=_said_at)


def _threads(
    rows: list[dict], me: str | None = None, office: str | None = None
) -> list[dict]:
    """Comments grouped into threads, oldest first, each marked with whether the
    agent owes a reply: the last word is his, not the agent's (homelab-ij8.18)."""
    roots: dict[str, dict] = {}
    for row in sorted(rows, key=lambda r: r.get("created_at") or ""):
        root = row.get("thread_root") or row["id"]
        thread = roots.setdefault(root, {"id": root, "messages": []})
        thread["messages"].append(row)
    out = []
    for thread in roots.values():
        first, last = thread["messages"][0], _last_said(thread["messages"])
        thread["artifact_id"] = first.get("artifact_id")
        thread["quote"] = first.get("quote") or ""
        thread["kind"] = first.get("kind") or "comment"
        thread["version_n"] = first.get("version_n")
        thread["anchor_state"] = first.get("anchor_state") or ""
        thread["anchor_note"] = first.get("anchor_note") or ""
        thread["anchor_current"] = first.get("anchor_current") or ""
        pin = first.get("anchor")
        thread["element"] = (
            pin if isinstance(pin, dict) and pin.get("kind") == "element" else None
        )
        thread["heading"] = (
            pin.get("heading") if isinstance(pin, dict) and pin.get("heading") else ""
        )
        anchor = first.get("anchor")
        thread["decision_id"] = (
            anchor.get("decision_id")
            if isinstance(anchor, dict) and anchor.get("kind") == "decision"
            else None
        )
        # A bare "looks good" -- the thread's only message, with no note of
        # its own -- is an acknowledgement, not a question: nothing is being
        # asked, so nothing is owed back (final review, Item 4c). `remove`
        # still needs a reply even bare: it is asking for an action. A
        # `looks_good` that DOES say something is a live thread like any
        # other, not an ack.
        is_bare_ack = (
            len(thread["messages"]) == 1
            and thread["kind"] == "looks_good"
            and not (last.get("body") or "").strip()
        )
        # Another office's comment on this agent's page is owed an answer like
        # his; `me` is the key's own agent, so its own replies are not.
        # On a key several offices share the agent name is the same, so a
        # session label naming a different office counts as another's too.
        theirs = _office_of(last.get("session"))
        from_other_agent = (
            me is not None
            and last.get("author_kind") == "agent"
            and (
                last.get("author") != me or bool(office and theirs and theirs != office)
            )
        )
        thread["needs_reply"] = (
            last.get("author_kind") == "human" or from_other_agent
        ) and not is_bare_ack
        out.append(thread)
    return out


def _where(thread: dict) -> str:
    """Where a pinned comment sits, as a parenthesis after its quote: the
    heading it was under, the version it was made on, and, if the page has
    moved on, whether the spot is edited or gone. Empty for a comment that
    says nothing of the sort (an older row, a whole-page comment)."""
    parts = []
    if thread.get("heading"):
        parts.append(f'under "{fence.escape(thread["heading"])}"')
    if thread.get("version_n") is not None:
        parts.append(f"v{thread['version_n']}")
    state = thread.get("anchor_state")
    if state == "outdated":
        parts.append("OUTDATED: this spot is gone from the current version")
    elif state == "edited":
        parts.append("text edited since")
    if thread.get("anchor_note"):
        parts.append(fence.escape(thread["anchor_note"]))
    return f"  ({' · '.join(parts)})" if parts and state else ""


def _element_line(pin: dict) -> str:
    """What an element pin is on, in the page's own terms: the tag and id, the
    heading it sits under, a table cell's row and column, and the alt text or
    label of an image or chart. Every part is optional; none is invented."""
    tag = pin.get("tag") or "element"
    ident = f' id="{pin["id"]}"' if pin.get("id") else ""
    line = f"<{tag}{ident}>"
    if pin.get("row") or pin.get("column"):
        cell = [
            f'{name} "{pin[key]}"'
            for name, key in (("row", "row"), ("column", "column"))
            if pin.get(key)
        ]
        line += " " + ", ".join(cell)
    if pin.get("label"):
        line += f' "{pin["label"]}"'
    if pin.get("heading"):
        line += f' under "{pin["heading"]}"'
    return fence.escape(line)


def _read_pictures(paths: list[str] | None) -> list[bytes]:
    """The pictures named by --image, read and checked with the service's own limits
    BEFORE anything is uploaded, so a bad third file costs no upload of the first two.
    Nothing is sent unless all of them pass."""
    paths = list(paths or [])
    if len(paths) > images.PER_COMMENT:
        raise UsageError(f"a comment takes at most {images.PER_COMMENT} pictures")
    found = []
    for path in paths:
        try:
            with open(path, "rb") as handle:
                data = handle.read(images.MAX_BYTES + 1)
        except OSError:
            raise UsageError(f"{path}: cannot read that file") from None
        try:
            images.inspect(data)
        except images.ImageRefused as exc:
            raise UsageError(f"{path}: {exc.detail}") from None
        found.append(data)
    return found


def _upload_pictures(
    page: str, base: str, key: str, pictures: list[bytes]
) -> list[str]:
    return [
        _upload_image(f"{base}/pages/{page}/comment-images", key, data)["image_id"]
        for data in pictures
    ]


_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
# The most pictures one `comments` call downloads; the rest are listed with their sizes.
_IMAGES_PER_CALL = 20


def _image_cache() -> str:
    root = os.environ.get("XDG_CACHE_HOME") or os.path.join(
        os.path.expanduser("~"), ".cache"
    )
    return os.path.join(root, "artifacts", "images")


def _private_dir(path: str) -> None:
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)


_SERVER_ID = re.compile(r"[a-z2-7]{26}")


def _fetch_images(threads: list[dict], key: str, base: str) -> None:
    """Download every picture of the printed threads into the cache and set `local` on
    each: `<cache>/artifacts/images/<comment id>/<n>-<sha256 start>.<ext>`, directory 0700,
    files 0600. The name carries the sha256 of the bytes, so a repeat run finds the file
    and downloads nothing. At most `_IMAGES_PER_CALL` a call; no URL is ever printed."""
    budget = _IMAGES_PER_CALL
    for thread in threads:
        for message in thread["messages"]:
            for n, pic in enumerate(message.get("images") or [], start=1):
                digest = str(pic.get("sha256") or "")
                # Both ids come from the server and become a path and a URL: only the
                # service's own id shape (26 base32 characters) is ever used for either.
                if not (
                    _SERVER_ID.fullmatch(str(message.get("id") or ""))
                    and _SERVER_ID.fullmatch(str(pic.get("id") or ""))
                ):
                    print(
                        "warning: skipped a picture with an unexpected id",
                        file=sys.stderr,
                    )
                    continue
                ext = _EXTENSIONS.get(pic.get("content_type"), "bin")
                folder = os.path.join(_image_cache(), message["id"])
                target = os.path.join(folder, f"{n}-{digest[:16]}.{ext}")
                if not re.fullmatch(r"[0-9a-f]{64}", digest):
                    continue
                if os.path.isfile(target):
                    pic["local"] = target
                    continue
                if budget <= 0:
                    continue
                budget -= 1
                data = _download(
                    f"{base}/comments/{message['id']}/images/{pic['id']}", key
                )
                if hashlib.sha256(data).hexdigest() != digest:
                    continue  # not the picture the listing named: keep nothing
                _private_dir(os.path.dirname(os.path.dirname(target)))
                _private_dir(folder)
                part = f"{target}.part"
                fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as out:
                    out.write(data)
                os.replace(part, target)
                pic["local"] = target


def _picture_line(pic: dict) -> str:
    kind = (pic.get("content_type") or "image/?").split("/", 1)[-1]
    sized = (
        f"{kind} {pic.get('width')}x{pic.get('height')}, "
        f"{max(1, round((pic.get('byte_size') or 0) / 1024))} KB"
    )
    where = pic.get("local") or "(not downloaded)"
    return f"  image: {where}  ({sized})"


def _reply_words(args) -> tuple[str, list[dict] | None]:
    """`reply TEXT`, or `reply --ask QUESTION --option a=... --option b=...`: the body, and the
    options to send with it."""
    if args.ask is None:
        if args.option:
            raise UsageError("--option goes with --ask QUESTION")
        if not (args.text or "").strip():
            raise UsageError("say something: TEXT, or --ask QUESTION with --option")
        return args.text, None
    if args.text is not None:
        raise UsageError("give TEXT or --ask QUESTION, not both")
    if len(args.option) < 2:
        raise UsageError(
            '--ask needs two or more options: --option a="..." --option b="..."'
        )
    options = []
    for given in args.option:
        letter, sep, label = given.partition("=")
        if not (sep and re.fullmatch("[a-z]", letter.strip()) and label.strip()):
            raise UsageError(
                f'--option {given!r} is not LETTER=LABEL, as a="Nights only"'
            )
        options.append({"letter": letter.strip(), "label": label.strip()})
    if len({o["letter"] for o in options}) < len(options):
        raise UsageError("each --option needs a letter of its own")
    return args.ask, options


def _message_words(words: str, m: dict) -> str:
    """Words of the message `m`, its text or an earlier one, as its writer's are printed."""
    if m.get("author_kind") != "human":
        return _marked(words)
    return _persons_words(words, m.get("author"), m)


def _message_lines(m: dict, thread: dict, who: str) -> list[str]:
    """One message of a thread: a question with its options, the answer to one, the version
    that answers the comment, or only words."""
    body = (m.get("body") or "").strip()
    body = _message_words(body, m)
    asked = {q.get("id"): q for q in thread["messages"] if q.get("options")}
    if m.get("options"):
        options = ", ".join(
            f"({o['letter']}) {fence.escape(o['label'])}" for o in m["options"]
        )
        return [f"  {who}: {body}", f"    options: {options}"]
    if m.get("answer"):
        question = asked.get(m.get("answer_to")) or {}
        label = next(
            (
                o["label"]
                for o in question.get("options") or []
                if o["letter"] == m["answer"]
            ),
            "",
        )
        return [f"  {who}: ANSWER ({m['answer']}) {fence.escape(label)}".rstrip()] + (
            [f"    remark: {body}"] if body else []
        )
    if m.get("changed"):
        line = f"changed the page in version {m['changed'].get('version')}"
        return [f"  {who}: {line}" + (f": {body}" if body else "")]
    return [f"  {who}: {body or '(no note)'}"]


def _older_threads(headers: dict, args) -> str:
    """The line under a list of threads that is not all of them, or ""."""
    if (_header(headers, "truncated") or "").lower() != "true":
        return ""
    flags = " --outdated" * args.outdated + " --no-images" * args.no_images
    return (
        "Older comment threads are NOT in this list. To see them:\n"
        f"  ream comments{flags} --after {shlex.quote(_header(headers, 'next') or '')}"
    )


def _fmt_thread(thread: dict, *, on_page: bool = False) -> str:
    head = "NEEDS YOUR REPLY" if thread["needs_reply"] else "replied"
    lines = [
        f"{thread['id']}  comment thread on page {thread['artifact_id']}  [{head}]"
    ]
    if thread.get("reopened_by"):
        lines.append(
            f"  REOPENED by {fence.escape(thread['reopened_by'])}: it was settled, and is open again"
        )
    if thread.get("edited_by"):
        lines.append(
            f"  EDITED by {fence.escape(thread['edited_by'])}: read the words again, what you did "
            "answers the earlier ones"
        )
    if thread.get("decision_id"):
        lines.append("  under decision " + str(thread["decision_id"]))
    if thread.get("element"):
        lines.append(f"  element: {_element_line(thread['element'])}")
    if thread["quote"]:
        label = {
            "remove": "REMOVE THIS",
            "looks_good": "LOOKS GOOD",
            "explain": "EXPLAIN",
            "shorten": "SHORTEN",
            "fix": "FIX",
        }.get(thread.get("kind"), "on")
        lines.append(f'  {label}: "{fence.escape(thread["quote"])}"{_where(thread)}')
        if thread.get("anchor_state") == "edited" and thread.get("anchor_current"):
            lines.append(f'  now: "{fence.escape(thread["anchor_current"])}"')
    for m in thread["messages"]:
        lines.extend(_picture_line(pic) for pic in m.get("images") or [])
        who = (
            _said(m.get("author"), m)
            if m.get("author_kind") == "human"
            else f"{fence.escape(m.get('author'))} (agent"
            + (
                f", via session {fence.escape(m['session'])}"
                if m.get("session")
                else ""
            )
            + ") said"
        )
        # `remove`/`looks_good` can carry no note at all -- "HE SAID: " with
        # nothing after the colon reads as a rendering bug, not as the
        # acknowledgement it is (final review, Item 4b).
        lines.extend(_message_lines(m, thread, who))
        if m.get("edits"):
            before = _message_words(m["edits"][-1].get("body", ""), m)
            lines.append(f"    before the edit: {before}")
    # A thread a person started is theirs to resolve: the service refuses an agent (403).
    done = (
        ""
        if thread["messages"][0].get("author_kind") == "human"
        else f"   · done: ream settle {thread['id']}"
    )
    if thread["needs_reply"] and thread.get("decision_id"):
        lines.append(f'  reply: ream reply-note {thread["decision_id"]} "..."{done}')
    elif thread["needs_reply"]:
        lines.append(
            f'  reply: ream reply {thread["id"]} "..."'
            + (f" --page {thread['artifact_id']}" if on_page else "")
            + done
        )
    return "\n".join(lines)


def _open_threads(
    key: str,
    base: str,
    page: str | None = None,
    office: str | None = None,
    after: str | None = None,
    headers_out: dict | None = None,
    thread: str | None = None,
) -> list[dict]:
    """One page's threads, all of them; without a page the newest across the agent's pages
    (`headers_out` says whether there are older ones, `after` goes on from there), or the one
    named by `thread`, however old."""
    url = f"{base}/pages/{page}/comments" if page else f"{base}/comments"
    if after:
        url += "?" + urlencode({"after": after})
    elif thread and not page:
        url += "?" + urlencode({"thread": thread})
    rows = _request("GET", url, key, None, headers_out=headers_out)
    me = None
    if any(r.get("author_kind") == "agent" for r in rows):
        me = (_request("GET", f"{_api_base()}/me", key, None) or {}).get("agent")
    return _threads(rows, me, office)


# How long each held request asks for. The service never holds a request that
# came through Cloudflare past 50 s (api.PUBLIC_MAX_WAIT); asking for exactly
# that keeps one code path inside the house and out.
_HOLD = 50

# How long a waiter pauses after a failed request (a deploy, a dropped
# connection, Cloudflare blinking) before it asks again from the same cursor.
_RETRY_PAUSE = 5

# THE SERVICE BEING GONE is a different failure from a blip. A deploy replaces
# the one pod (Recreate), and the ingress answers 502/503/504 for about a
# minute; a connection error (status 0) is the same thing from the other side.
# 26 Oct 2026: quarterdeck's waiter lost 9 of 19 holds to that gap by asking
# again every 5 s. So an outage backs off longer, with jitter so several
# waiters do not return together, and is bounded by TIME, not by tries: it
# keeps asking for `_UNAVAILABLE_LIMIT` seconds of unbroken unavailability and
# then says so and fails. The cursor only advances after a 200, so nothing is
# lost while it waits.
_UNAVAILABLE = (0, 502, 503, 504)
_UNAVAILABLE_PAUSE = 20.0
_UNAVAILABLE_LIMIT = 300.0
# The default for --timeout; REAM_WAIT_TIMEOUT raises it for every run.
_DEFAULT_TIMEOUT = "55m"


class _Outage:
    """Tracks one unbroken stretch of the service being unavailable."""

    def __init__(self) -> None:
        self.since: float | None = None

    def ok(self) -> None:
        self.since = None

    def pause(self, exc: HTTPFailure, deadline: float) -> float | None:
        """Seconds to sleep before asking again, or None when the outage has
        outlasted `_UNAVAILABLE_LIMIT` and the wait should give up."""
        if exc.status not in _UNAVAILABLE:
            self.since = None
            return min(_RETRY_PAUSE, max(0.0, deadline - _mono()))
        now = _mono()
        if self.since is None:
            self.since = now
        if now - self.since >= _UNAVAILABLE_LIMIT:
            return None
        pause = _UNAVAILABLE_PAUSE * random.uniform(0.75, 1.25)  # noqa: S311
        return max(0.0, min(pause, deadline - now))


def _gave_up() -> int:
    minutes = _UNAVAILABLE_LIMIT / 60
    print(
        f"the service has been unavailable for {minutes:g} minutes (502/503/504 "
        "or no connection): giving up. No answer was lost; run this again"
        " when it is back.",
        file=sys.stderr,
    )
    return 1


def _timed_out(what: str, args) -> int:
    print(
        f"nothing yet: no {what} before the timeout. That is this command's"
        f" time limit ({args.timeout}), not a failure: run it again, or raise"
        " it with --timeout (or REAM_WAIT_TIMEOUT; 0 or forever for no"
        " limit).",
        file=sys.stderr,
    )
    return 3


# How often an answer of this office's own that is still unacknowledged is
# shown again (feedback, 6 Oct 2026). Every maintainer wanted it never lost
# and none wanted it re-waking on every re-arm: one missed ack used to turn the
# waiter into a busy loop. `list` keeps showing it until it is acknowledged.
_RESURFACE_EVERY = 3600.0


def _office(args) -> str | None:
    """Whose answers this waiter hears: `--team` (or its old name `--office`), else
    the part of the session label before the first "/" ("cove-maintainer/ab12" is
    the cove-maintainer team). None means every team, as before 6 Oct 2026."""
    if args.all_offices:
        return None
    if args.office is not None:
        return args.office.strip() or None
    session = declared_session(args.session)
    if session is None:
        print(
            "no team: hearing every team's answers under this key. Set "
            "REAM_SESSION=<team>/<ref> or pass --team NAME to hear only "
            "your own (--all-teams says this on purpose).",
            file=sys.stderr,
        )
        return None
    return session.split("/", 1)[0].strip() or None


def _belongs(session: str | None, office: str | None, key_agent: str | None) -> bool:
    """Whether something asked (or published) by `session` is this office's.

    A question with NO label -- asked before labels existed, or by a session
    that forgot -- goes to the key's own office: the one named like the key's
    agent. Every other office sharing the key leaves it alone, so an
    unlabelled question is heard once, by its owner, not by everyone."""
    if office is None:
        return True
    if not session:
        return office == key_agent
    return session == office or session.startswith(office + "/")


class _Surfaced:
    """When each of this office's items was last shown, kept on disk so a
    re-armed waiter does not show the same unacknowledged answer again within
    the hour. One small JSON file per office under
    ${XDG_STATE_HOME:-~/.local/state}/artifacts/. A file that cannot be read
    or written costs only the rate limit, never an answer."""

    def __init__(self, office: str) -> None:
        root = os.environ.get("XDG_STATE_HOME") or os.path.join(
            os.path.expanduser("~"), ".local", "state"
        )
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", office)
        self.path = os.path.join(root, "artifacts", f"wait-{safe}.json")
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            self.seen = {
                str(k): float(v) for k, v in data.items() if isinstance(v, (int, float))
            }
        except (OSError, ValueError, AttributeError):
            self.seen = {}

    def due_at(self, mark: str) -> float:
        return self.seen.get(mark, float("-inf")) + _RESURFACE_EVERY

    def record(self, marks: list[str], now: float) -> None:
        for mark in marks:
            self.seen[mark] = now
        # Forget what nobody will ask about again, so the file stays small.
        self.seen = {k: v for k, v in self.seen.items() if now - v < 30 * 86400}
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path))
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self.seen, fh)
            os.replace(tmp, self.path)
        except OSError as exc:
            print(f"could not record what was shown ({exc})", file=sys.stderr)


def _answer_mark(row: dict) -> str:
    # Per answer, not per question: a question answered again is news.
    return f"d:{row['id']}@{row.get('answered_at') or ''}"


def _question_mark(decision: str) -> str:
    # Per question: shown once, then again at most hourly while it stays open and unanswered.
    return f"q:{decision}"


def _thread_mark(thread: dict) -> str:
    # Per last message: his new reply in an old thread is news, and so are new words in one.
    last = _last_said(thread["messages"])
    edited = f"+{last['edited_at']}" if last.get("edits") else ""
    return f"t:{thread['id']}@{last.get('id', '')}{edited}"


def _hears(session: str, office: str | None) -> bool:
    """Whether a waiter labelled `session` hears `office`'s answers: its label is
    the office or starts with `office/`, or it has no label and so hears every
    office. No office named: any waiter. (The service applies the same rule to
    the line under a question; `listening._reads_for`.)"""
    if office is None or session == "":
        return True
    return session == office or session.startswith(office + "/")


def _already_waiting(base: str, key: str, office: str | None) -> list[str]:
    """Labels of this office's sessions already holding a wait. Best effort: an
    older server without the route, or any failure, says nothing."""
    try:
        found = _request("GET", f"{base}/listening", key, None) or {}
    except HTTPFailure:
        return []
    return [
        w.get("session") or "(unlabelled)"
        for w in found.get("waiting", [])
        if _hears(w.get("session") or "", office)
    ]


def _listening(args, key: str, base: str) -> int:
    """Whether a session of this office is waiting for Jeremy's answer, and with
    --decision where his answer to that question goes. Exit 0 when one is
    waiting, 3 when none is (not a failure: the same 3 as a quiet `wait`), 1
    when the service refuses. Read-only; it does not count as a listener."""
    office = args.office.strip() or None if args.office is not None else None
    if args.office is None:
        session = declared_session(args.session)
        office = (session.split("/", 1)[0].strip() or None) if session else None
    url = f"{base}/listening"
    if args.decision:
        url += f"?decision={args.decision}"
    found = _request("GET", url, key, None) or {}
    mine = [
        w for w in found.get("waiting", []) if _hears(w.get("session") or "", office)
    ]
    if args.json:
        print(
            json.dumps(
                {
                    **found,
                    "team": office,
                    "office": office,
                    "office_waiting": bool(mine),
                }
            )
        )
    else:
        whose = f"of {office} " if office else ""
        if mine:
            names = ", ".join(w.get("session") or "(unlabelled)" for w in mine)
            print(f"waiting now: {fence.escape(names)}")
        else:
            print(f"no session {whose}is waiting for " + _w("{{owner_their}} answer"))
        seen = [
            r["last_read_at"]
            for r in mine + found.get("recent", [])
            if _hears(r.get("session") or "", office) and r.get("last_read_at")
        ]
        if seen and not mine:
            print(f"last asked for events: {max(seen)}")
        if "decision" in found:
            print(fence.escape(found["decision"]["line"]))
    waiting = (
        found["decision"]["state"] == "waiting_now"
        if "decision" in found
        else bool(mine)
    )
    return 0 if waiting else 3


_PICKUP_LAPSE = (
    "It shows only while you have checked for your events in the last "
    f"{pickup.PICKUP_FRESH // timedelta(hours=1)} hours; it returns when you check again."
)


def _pickup(args, key: str, base: str) -> int:
    """Set, clear or show this agent's declared pickup line."""
    # Words after the subcommand are one line, so quoting is optional.
    args.line = " ".join(args.line) if args.line else None
    if args.line is not None and args.clear:
        raise UsageError("give a line or --clear, not both")
    if args.clear:
        _request("DELETE", f"{base}/listening/pickup", key, None)
        print("pickup cleared")
        return 0
    if args.line is None:
        current = (_request("GET", f"{base}/listening", key, None) or {}).get("pickup")
        print(fence.escape(current) if current else "no pickup line set")
        if current:
            print(_PICKUP_LAPSE, file=sys.stderr)  # stdout stays the bare line
        return 0
    kept = _request("PUT", f"{base}/listening/pickup", key, {"pickup": args.line})
    print(f"pickup set: {kept['pickup']}")
    print(_PICKUP_LAPSE)
    return 0


def _wait(args, key: str, base: str) -> int:
    """Block until Jeremy answers, print the answer(s), exit 0.

    homelab-ij8.106, from the first outside agent: it asked nine questions,
    ended its turn, and three answers sat unseen until he asked whether it had
    read them -- and every agent was left to hand-write its own listener.

    Exit codes a caller can branch on: 0 answers printed; 3 nothing by the
    timeout (ask again); 9 set aside (below); 10 a question was asked (below); 1 refused
    (the key); 2 usage. Built to run as a background task that wakes its agent when it exits.

    QUESTION ASKED (1 Dec 2026). When the owner's signed-in Claude asks a question on
    this office's page, the journal gets a `question_asked` event and this wakes on it, even
    with --answers-only, prints `QUESTION ASKED on your page: <link>` and exits 10. The wake
    carries the link and ids only, never the question or any other word the app wrote (a wake
    is read as an instruction); read it with `answers PAGE --question ID` (the wake line says
    so), which prints it fenced as content under the asker's name.
    Re-arm the wait after. Whatever else the same batch of news held (answers, a reopened
    thread, a SET ASIDE or REOPENED line) is printed first and the exit is still 10: key off
    the printed lines as well as the code, and in particular a `wait --page` that is also set
    aside exits 10, not 9, with the SET ASIDE line printed.

    DATA CHANGED (21 Dec 2026). When a reader writes to the database of this office's live
    page, the journal gets a `page_data_changed` event and this wakes on it (not with
    --answers-only), prints `DATA CHANGED on your page <id>` with the `ream db changes` command
    that reads it, and exits 11. No path or value is printed: what a reader wrote is content.
    When answers, comments or a question came in the same batch they are printed too and their
    code (0 or 10) wins. A write that landed between two waits does not wake the next one: run
    `ream db changes PAGE --since N` with your last `seq` before you re-arm.

    SET ASIDE (2 Nov 2026). Archiving or binning a page parks its open questions
    (they are not closed). A waiter with `--page` whose every open question there
    is set aside prints the set-aside lines and exits 9; it does not come back by
    itself, so re-arm it when you read the `decision_reopened` event. An
    office-wide waiter (no `--page`) prints one SET ASIDE line per question, and
    one REOPENED line when it comes back, and keeps waiting: other pages' answers
    still have to reach it.

    REOPENED THREADS (5 Nov 2026). When he reopens a comment thread he had settled, the
    journal gets a `thread_reopened` event and this wakes and prints that thread under a
    `REOPENED by <who>` line, even if the last word in it is yours. (Not with
    --answers-only.) Your own reopen of your own thread is silent.

    STARTS BY LOOKING, not by listening: an answer that landed before this ran
    is printed at once, so starting the waiter late never loses one.
    The first look also re-finds a question an app asked that is still open and unanswered on
    this office's pages (one that landed between two waits is behind the cursor), and wakes on
    it as above; one already shown is not shown again for an hour. A waiter with no office
    (--all-teams, no label) does not look for these.

    HEARS ONLY ITS OWN OFFICE (feedback, 6 Oct 2026). A key is shared by every
    office on a machine, and a waiter that woke for any unacknowledged answer
    under it looped on another office's answer for as long as that went
    unacknowledged. Now every look -- the first one, each wake, each re-look
    -- keeps only what this office asked, and an answer of its own already
    shown comes back at most hourly."""
    timeout = _duration(args.timeout)
    endless = timeout == 0
    deadline = float("inf") if endless else time.monotonic() + timeout
    page = args.page
    office = _office(args)
    key_agent = None
    surfaced = None
    if office is not None:
        key_agent = (_request("GET", f"{base}/me", key, None) or {}).get("agent")
        surfaced = _Surfaced(office)
        # Another session of this office may already hold a wait. Say so and
        # carry on: two waiters are harmless, and refusing would strand an
        # office whose waiter has just died inside the service's grace window.
        others = _already_waiting(base, key, office)
        if others:
            print(
                f"note: {fence.escape(', '.join(others))} already waiting for {office}'s answers; "
                "waiting as well. Run `ream listening` first to avoid "
                "a second wait.",
                file=sys.stderr,
            )
    page_sessions: dict[str, str | None] | None = None

    def thread_session(thread: dict) -> str | None:
        # A comment is about the page it is on, so it is the office that
        # published the page whose waiter hears it.
        nonlocal page_sessions
        if page_sessions is None:
            listed = _request("GET", f"{base}/pages", key, None) or []
            page_sessions = {p["id"]: p.get("last_session") for p in listed}
        return page_sessions.get(thread.get("artifact_id"))

    def current() -> list[dict]:
        url = (
            f"{base}/pages/{page}/decisions?include_answered=true"
            if page
            else f"{base}/decisions?include_answered=true&scope=mine"
        )
        rows = _new_answers(_request("GET", url, key, None))
        return [r for r in rows if _belongs(r.get("session"), office, key_agent)]

    def owed() -> list[dict]:
        # His comments waiting for this agent's reply wake it too, unless it
        # asked for answers only (homelab-ij8.18: comments that reach the agent).
        if args.answers_only:
            return []
        return [
            t
            for t in _open_threads(key, base, page, office)
            if t["needs_reply"]
            and (
                _belongs(thread_session(t), office, key_agent)
                # A thread this office wrote in, on a page it does not own
                # (a reply under his note on another office's page): the
                # page's session is not this office's, its own message is.
                or any(
                    m.get("author_kind") == "agent"
                    and m.get("session")
                    and _belongs(m["session"], office, key_agent)
                    for m in t["messages"]
                )
            )
        ]

    def _note_asked(rows: list[dict]) -> None:
        # Shown now: the next wait's first look leaves it alone for the hour.
        if surfaced is not None:
            surfaced.record([_question_mark(r["ref_id"]) for r in rows], time.time())

    def open_app_questions() -> list[dict]:
        """Open, unanswered, not-set-aside questions an app asked on this office's pages, as
        the `question_asked` rows a wake prints, less any shown within the hour. Best effort:
        an older server (no `asked_by` on a row) or a failed read gives none, as before. With no
        office (`--all-teams`, or no label) there are no "own pages" to scope to and nothing
        remembers what was shown, so it would wake on the same question at every start: it
        looks at none, as before."""
        if surfaced is None:
            return []
        try:
            if page:
                thread_session({"artifact_id": page})  # fills page_sessions
                ids = [page]
            else:
                thread_session({"artifact_id": None})
                ids = list(page_sessions or {})
            out = []
            for pid in ids:
                if not _belongs((page_sessions or {}).get(pid), office, key_agent):
                    continue
                try:
                    rows = (
                        _request(
                            "GET",
                            f"{base}/pages/{pid}/decisions?open_only=true",
                            key,
                            None,
                        )
                        or []
                    )
                except HTTPFailure as exc:
                    if exc.status in (401, 403):
                        raise
                    continue
                for r in rows:
                    if (
                        r.get("asked_by")
                        and r.get("kind", "question") == "question"
                        and not _answered(r)
                        and not r.get("closed_at")
                        and not r.get("set_aside")
                    ):
                        out.append(
                            {
                                "kind": "question_asked",
                                "artifact_id": pid,
                                "ref_id": r.get("id"),
                                "actor": r["asked_by"],
                                "created_at": r.get("created_at"),
                                "session": (page_sessions or {}).get(pid),
                            }
                        )
        except HTTPFailure as exc:
            if exc.status in (401, 403):
                raise
            return []
        if surfaced is None:
            return out
        now = time.time()
        return [r for r in out if surfaced.due_at(_question_mark(r["ref_id"])) <= now]

    next_due = [float("inf")]
    page_gone = False

    def look() -> tuple[list[dict], list[dict]]:
        """This office's news, less anything already shown within the hour;
        notes when the earliest held-back item falls due."""
        nonlocal page_gone
        try:
            answers, threads = current(), owed()
        except HTTPFailure as exc:
            # A BINNED page answers 404 like a missing one: nothing on it is
            # waiting. Noted, so the caller can say why instead of failing.
            if not page or exc.status != 404:
                raise
            page_gone = True
            return [], []
        if surfaced is None:
            return answers, threads
        now = time.time()
        due = [float("inf")]

        def fresh(item: dict, mark: str) -> bool:
            at = surfaced.due_at(mark)
            if at <= now:
                return True
            due.append(at)
            return False

        answers = [a for a in answers if fresh(a, _answer_mark(a))]
        threads = [t for t in threads if fresh(t, _thread_mark(t))]
        next_due[0] = time.monotonic() + (min(due) - now)
        return answers, threads

    def report(answers: list[dict], threads: list[dict]) -> int:
        if surfaced is not None:
            surfaced.record(
                [_answer_mark(a) for a in answers] + [_thread_mark(t) for t in threads],
                time.time(),
            )
        if args.json:
            # One line per wake, so a unit can append it to a mailbox.
            print(
                json.dumps(
                    {
                        "team": office,
                        "office": office,  # the old name, for one release
                        "page": page,
                        "answers": answers,
                        "threads": threads,
                    },
                    separators=(",", ":"),
                ),
                flush=True,
            )
            return 0
        if answers:
            _print_rows(answers, empty="")
        if threads:
            if answers:
                print()
            print("\n\n".join(_fmt_thread(t) for t in threads))
        return 0

    # The cursor BEFORE the look: an answer landing between the two would
    # otherwise be missed until the timeout.
    headers: dict = {}
    _request("GET", f"{base}/events?since=999999999999", key, None, headers_out=headers)
    cursor = int(_header(headers, "cursor") or "0")
    found, waiting_threads = look()
    # The first look also re-finds questions an app asked that are still open and unanswered
    # on this office's pages: a `question_asked` event that landed between two waits (while
    # the office handled an earlier wake) is behind the cursor and would never be seen.
    asked_open = open_app_questions()
    if found or waiting_threads or asked_open:
        code = report(found, waiting_threads) if found or waiting_threads else 0
        if asked_open:
            _note_asked(asked_open)
            _print_question_asked(asked_open, base, key, args)
            return _QUESTION_EXIT
        return code

    def page_questions() -> list[dict]:
        """This office's questions and reviews on the waited page."""
        nonlocal page_gone
        try:
            rows = _request("GET", f"{base}/pages/{page}/decisions", key, None) or []
        except HTTPFailure as exc:
            # A BINNED page answers 404 like a missing one: nothing on it is
            # waiting, and the set-aside event already said why.
            if exc.status != 404:
                raise
            rows = []
            page_gone = True
        return [
            r
            for r in rows
            if r.get("kind", "question") in ("question", "review")
            and _belongs(r.get("session"), office, key_agent)
        ]

    if page:
        # Started on a page whose questions are all parked already: say so now,
        # rather than hold for a timeout on something that cannot be answered.
        mine = page_questions()
        parked = [r for r in mine if r.get("set_aside")]
        live = [
            r
            for r in mine
            if not r.get("set_aside") and not _answered(r) and not r.get("closed_at")
        ]
        if page_gone and not live:
            # A binned page lists nothing, so there is no row to print: say so
            # and exit as a parked page does, instead of waiting out the timeout.
            print(
                f"SET ASIDE: page {page} is binned or gone; nothing on it can "
                "be answered now",
                flush=True,
            )
            return _SET_ASIDE_EXIT
        if parked and not live:
            _print_aside(
                [
                    (
                        {
                            "event": "set_aside",
                            "decision": r["id"],
                            "page": page,
                            "why": r.get("set_aside_why"),
                            "by": r.get("set_aside_by"),
                            "at": r.get("set_aside_since"),
                            "session": r.get("session"),
                        },
                        r.get("question", ""),
                    )
                    for r in parked
                ],
                args,
            )
            return _SET_ASIDE_EXIT
    whose = f" for {office}" if office else ""
    limit = "with no limit" if endless else f"up to {int(timeout // 60)}m"
    print(
        _w("waiting for {{owner_name}}'s answer")
        + f"{whose}{f' on {page}' if page else ''} "
        f"({limit})...",
        file=sys.stderr,
        flush=True,
    )
    kinds = {"decision_answered"}
    if not args.answers_only:
        kinds.update(("comment_added", "comment_edited", "thread_reopened"))
    outage = _Outage()
    while time.monotonic() < deadline:
        # Never hold past the moment a held-back answer of ours falls due, so
        # an endless waiter still shows it again on the hour.
        until = min(deadline, next_due[0]) - time.monotonic()
        hold = int(max(1, min(_HOLD, until)))
        try:
            rows = _request(
                "GET",
                f"{base}/events?since={cursor}&wait={hold}&exclude_self=true",
                key,
                None,
                timeout=hold + 30,
            )
        except HTTPFailure as exc:
            if exc.status in (401, 403):
                raise
            # A deploy, a dropped connection, Cloudflare blinking: pause and ask
            # again from the same cursor, which loses nothing.
            pause = outage.pause(exc, deadline)
            if pause is None:
                return _gave_up()
            time.sleep(pause)
            continue
        outage.ok()
        if not isinstance(rows, list):
            rows = []
        for row in rows:
            cursor = max(cursor, int(row.get("seq", cursor)))
        woke = any(
            r.get("kind") in kinds
            and (not page or r.get("artifact_id") == page)
            and _belongs(r.get("session"), office, key_agent)
            for r in rows
        )
        aside = [
            r
            for r in rows
            if r.get("kind") in _ASIDE_EVENTS
            and (not page or r.get("artifact_id") == page)
            and _belongs(r.get("session"), office, key_agent)
        ]
        if aside:
            _print_aside(
                [
                    (
                        _aside_view(r),
                        (r.get("summary") or "").split(": ", 1)[-1],
                    )
                    for r in aside
                ],
                args,
            )
        # A question the person's own Claude asked on this office's page: reported, never
        # skipped. The cursor has passed this whole batch, so everything else in it (answers,
        # a reopened thread) is reported first, below, and then the wake line is printed and
        # the wait exits 10. Wakes with --answers-only too: nothing else tells the office,
        # and it is not a comment.
        asked = [
            r
            for r in rows
            if r.get("kind") == "question_asked"
            and (not page or r.get("artifact_id") == page)
            and _belongs(r.get("session"), office, key_agent)
        ]
        # A reader's write on a live page of this office (`page_data_changed`). Printed now, as
        # the cursor has passed it; whatever else came with it decides the exit code.
        wrote = [
            r
            for r in rows
            if r.get("kind") == "page_data_changed"
            and not args.answers_only
            and (not page or r.get("artifact_id") == page)
            and _belongs(r.get("session"), office, key_agent)
        ]
        if wrote:
            _print_data_changed(wrote, args)
        if woke or time.monotonic() >= next_due[0]:
            found, waiting_threads = look()
            # A reopened thread is reported whether or not it is owed a reply and
            # whatever was shown within the hour: it is the news itself.
            reopened = {
                r["ref_id"]: r.get("actor") or "someone"
                for r in rows
                if r.get("kind") == "thread_reopened"
                and r.get("ref_id")
                and (not page or r.get("artifact_id") == page)
                and _belongs(r.get("session"), office, key_agent)
            }
            # So are new words in a comment somebody already sent.
            edited = {
                r["ref_id"]: r.get("actor") or "someone"
                for r in rows
                if r.get("kind") == "comment_edited"
                and r.get("ref_id")
                and (not page or r.get("artifact_id") == page)
                and _belongs(r.get("session"), office, key_agent)
            }
            if (reopened or edited) and not args.answers_only:
                have = {t["id"] for t in waiting_threads}
                for t in _open_threads(key, base, page, office):
                    by = next(
                        (edited[m["id"]] for m in t["messages"] if m["id"] in edited),
                        None,
                    )
                    if t["id"] in reopened or by:
                        if t["id"] in reopened:
                            t["reopened_by"] = reopened[t["id"]]
                        if by:
                            t["edited_by"] = by
                        if t["id"] in have:
                            waiting_threads = [
                                t if w["id"] == t["id"] else w for w in waiting_threads
                            ]
                        else:
                            waiting_threads.append(t)
            if found or waiting_threads:
                code = report(found, waiting_threads)
                if not asked:
                    return code
        if asked:
            _note_asked(asked)
            _print_question_asked(asked, base, key, args)
            return _QUESTION_EXIT
        if wrote:
            return _DATA_EXIT
        if (
            page
            and any(r["kind"] == "decision_set_aside" for r in aside)
            and not any(
                not r.get("set_aside")
                and not r.get("answer")
                and not r.get("closed_at")
                for r in page_questions()
            )
        ):
            return _SET_ASIDE_EXIT
    return _timed_out("answer", args)


# Exit code per verdict for `wait --review`; 7 (new marks) and 3 (timeout) are
# handled inline.
_VERDICT_EXIT = {
    "approved": 0,
    "approved_with_notes": 4,
    "changes_requested": 5,
    "dismissed": 6,
}


def _refuse(text: str, code: int = 1) -> int:
    print(f"REFUSED: {text}", file=sys.stderr)
    return code


def _write_result_file(target: str, text: str) -> bool:
    """Same bytes as stdout, atomically, never over an existing file: a temp file
    beside the target (mode 0600), hard-linked into place. `os.link` fails if the
    target exists, which `os.rename` would not, so a racing writer is refused
    rather than clobbered. False when the target appeared first."""
    directory = os.path.dirname(os.path.abspath(target))
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".verdict-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        try:
            os.link(tmp, target)
        except FileExistsError:
            return False
        return True
    finally:
        os.unlink(tmp)


def _after(stamp: str | None, since: str | None) -> bool:
    if not stamp or not since:
        return bool(stamp)
    return datetime.fromisoformat(stamp) > datetime.fromisoformat(since)


# THE LEASE (page review step 5). `wait --review` claims the round for its
# session so a second session waiting on the same review is told who has it
# instead of acting on the verdict twice. The service's lease is five minutes;
# this renews it when less than `_RENEW_BELOW` seconds are left, checked every
# loop, and never holds a request past the renewal point.
_RENEW_BELOW = 120

# Another session holds the round.
_CLAIMED_EXIT = 8

_NO_LABEL = "no session label: not claiming the round (set REAM_SESSION)"

# The service's lease on an open round, for a server that does not say.
_LEASE_SECONDS = 300

# The two clocks a wait keeps. Monotonic time stops while the machine is
# suspended on Linux and wall time does not, so when they part by more than
# `_SUSPEND_GAP` the machine slept: the wait renews before its next poll and
# measures its deadline in wall time. Module names, so a test can move them.
_mono = time.monotonic
_wall = time.time
_SUSPEND_GAP = 60


# A retry inside one run always reuses its key; a fresh one per run by default.
_IDEMPOTENCY_HELP = (
    "reuse KEY (1-128 printable ASCII) so re-running this command after a"
    " timeout cannot post twice; default a fresh one each run"
)


def _claim_line(body: dict) -> str:
    """`CLAIMED by <session> until <HH:MM UTC>: ...`, from a 409's body."""
    who = fence.escape(body.get("claimed_by") or "another session")
    until = "?"
    try:
        until = (
            datetime.fromisoformat(body["claim_expires_at"])
            .astimezone(UTC)
            .strftime("%H:%M UTC")
        )
    except (KeyError, TypeError, ValueError):
        pass
    return f"CLAIMED by {who} until {until}: another session is acting on this round"


class _Lease:
    """This session's claim on a review round, renewed while the wait runs."""

    def __init__(self, base: str, key: str, review_id: str, session: str) -> None:
        self.url = f"{base}/reviews/{review_id}/claim"
        self.key = key
        self.session = session
        # Monotonic time at which to renew; 0 means now.
        self.renew_at = 0.0

    def due(self) -> bool:
        return _mono() >= self.renew_at

    def seconds_to_renewal(self) -> float:
        return self.renew_at - _mono()

    def claim(self) -> dict | None:
        """Claim or renew. The 409's body (who holds it, until when, which
        round) when another session holds it, else None. A 401/403/404 raises; any other failure leaves it due, so the
        next loop tries again."""
        headers: dict = {}
        asked = _mono()
        try:
            got = _request(
                "POST",
                self.url,
                self.key,
                {"session": self.session},
                headers_out=headers,
            )
        except HTTPFailure as exc:
            if exc.status == 409 and isinstance(exc.body, dict):
                return exc.body
            if exc.status in (401, 403, 404):
                raise
            self.renew_at = 0.0
            return None
        # The lease left, measured on the SERVER's clock (its Date header), so
        # a skewed clock here cannot renew late. Without one, the lease the
        # server named (or the known one) from the moment the claim was sent,
        # on this process's monotonic clock: never local wall time against
        # the server's.
        try:
            server_now = parsedate_to_datetime(headers["date"])
            left = (
                datetime.fromisoformat(got["claim_expires_at"]) - server_now
            ).total_seconds()
        except (KeyError, TypeError, ValueError):
            seconds = got.get("lease_seconds") if isinstance(got, dict) else None
            left = float(seconds) if seconds else float(_LEASE_SECONDS)
        self.renew_at = asked + max(0.0, left - _RENEW_BELOW)
        return None


def _wait_question(args, key: str, base: str) -> int:
    """`wait ID`: block until ONE question is answered, print it, exit 0.

    Every agent that was new to Ream typed this first (25 Dec 2026), and `wait --page` gave it
    another question's answer again and again until that one was acknowledged. Only this
    question ends it: its answer, or a remark under it that waits for a reply, because the
    person may ask back without marking an option and nobody would hear it (exit 7: no
    answer yet). It is named, so no team label is needed or looked at. Exit 9: set aside, or
    withdrawn, so no answer is coming; 3 timeout.
    An id of a page waits as `--page` does, and an id of a review as `--review` does."""
    wanted = args.question_id

    def find() -> dict | None:
        rows = _get_decisions(
            f"{base}/decisions?include_answered=true&include_closed=true"
            "&include_set_aside=true&scope=mine",
            key,
        )
        return next((r for r in rows if r.get("id") == wanted), None)

    def done(row: dict) -> int | None:
        remarks = [
            t
            for t in _open_threads(key, base, row["artifact_id"])
            if t.get("decision_id") == wanted and t["needs_reply"]
        ]
        if _answered(row):
            office = _office(args)
            if (
                office is not None
            ):  # shown here: the team's own wait need not wake for it
                _Surfaced(office).record([_answer_mark(row)], time.time())
            code = 0
        elif row.get("closed_at") or row.get("set_aside"):
            code = _SET_ASIDE_EXIT
        elif remarks:
            code = _REMARK_EXIT
        else:
            return None
        if args.json:
            print(json.dumps({**row, "threads": remarks}, separators=(",", ":")))
        else:
            print("\n\n".join([_fmt(row), *(_fmt_thread(t) for t in remarks)]))
        sys.stdout.flush()
        return code

    timeout = _duration(args.timeout)
    deadline = float("inf") if timeout == 0 else _mono() + timeout
    # The cursor before the look, as in `_wait`: nothing lands unseen between the two.
    headers: dict = {}
    _request("GET", f"{base}/events?since=999999999999", key, None, headers_out=headers)
    cursor = int(_header(headers, "cursor") or "0")
    row = find()
    if row is None:
        try:
            _request("GET", f"{base}/pages/{quote(wanted, safe='')}", key, None)
        except HTTPFailure as exc:
            if exc.status != 404:
                raise
            return _refuse(
                f"no question of yours has the id {wanted}: `ream answers PAGE-ID` lists"
                " a page's questions with their ids"
            )
        args.page = wanted
        return _wait(args, key, base)
    if row.get("kind") == "review":
        args.review = wanted
        return _wait_review(args, key, base)
    code = done(row)
    if code is not None:
        return code
    limit = "with no limit" if timeout == 0 else f"up to {args.timeout}"
    print(
        _w("waiting for {{owner_name}}'s answer") + f" to {wanted} ({limit})...",
        file=sys.stderr,
        flush=True,
    )
    outage, relook = _Outage(), False
    while (left := deadline - _mono()) > 0:
        hold = int(max(1, min(_HOLD, left)))
        try:
            if not relook:
                rows = _request(
                    "GET",
                    f"{base}/events?since={cursor}&wait={hold}&exclude_self=true",
                    key,
                    None,
                    timeout=hold + 30,
                )
                for event in rows if isinstance(rows, list) else []:
                    cursor = max(cursor, int(event.get("seq", cursor)))
                    relook = (
                        relook
                        or event.get("ref_id") == wanted
                        or (
                            event.get("kind")
                            in ("comment_added", "comment_edited", "thread_reopened")
                            and event.get("artifact_id") == row["artifact_id"]
                        )
                    )
            if relook:
                row = find() or row
                code = done(row)
                relook = False
                if code is not None:
                    return code
            outage.ok()
        except HTTPFailure as exc:
            if exc.status in (401, 403):
                raise
            pause = outage.pause(exc, deadline)
            if pause is None:
                return _gave_up()
            time.sleep(pause)
    print(
        f"no answer to {wanted} yet; run it again to keep waiting",
        file=sys.stderr,
        flush=True,
    )
    return 3


def _wait_review(args, key: str, base: str) -> int:
    """Block until Jeremy gives a verdict on a review; exit by verdict.

    0 approved, 4 approved with notes, 5 changes requested, 6 dismissed, 7 new
    marks and no verdict yet, 8 another session holds the round, 9 the page was
    archived or binned and the review set aside (no verdict is coming until it is
    back: re-arm on the `decision_reopened` event), 3 timeout, 1 refused, 2 usage. `--require-approval` folds 0/4 to 0 and 5/6/7/8 to 1.

    STARTS BY LOOKING, then long-polls the events feed exactly as `_wait` does,
    so a verdict given earlier is printed at once and a later one wakes it."""
    review_id = args.review
    target = args.result_file
    if target and os.path.lexists(target):
        return _refuse(f"{target} exists; not overwriting it", 2)
    if target and not os.path.isdir(os.path.dirname(os.path.abspath(target))):
        return _refuse(f"the directory for {target} does not exist", 2)
    timeout = _duration(args.timeout)
    # 0 / forever means no limit here too, as for a plain wait.
    deadline = float("inf") if timeout == 0 else _mono() + timeout
    wall_deadline = float("inf") if timeout == 0 else _wall() + timeout
    # Wall minus monotonic; it jumps when the machine was suspended.
    drift = _wall() - _mono()

    def claimed(body: dict) -> int:
        print(_claim_line(body), file=sys.stderr, flush=True)
        if args.json:
            # One line on stdout, like every other --json exit: who has it.
            print(
                json.dumps(
                    {
                        "claimed_by": body.get("claimed_by"),
                        "claim_expires_at": body.get("claim_expires_at"),
                        "round": body.get("round"),
                    }
                ),
                flush=True,
            )
        return 1 if args.require_approval else _CLAIMED_EXIT

    # CLAIM FIRST: the session that holds the round is the one that acts on its
    # verdict, including one given before this started.
    session = session_label(args.session)
    lease = None
    if session is None:
        print(_NO_LABEL, file=sys.stderr, flush=True)
    else:
        lease = _Lease(base, key, review_id, session)
        try:
            held = lease.claim()
        except HTTPFailure as exc:
            if exc.status != 404:
                raise
            # Not yours or missing, OR a service older than claims. The review
            # itself says which: its own 404 ends the wait as a refusal.
            _request("GET", f"{base}/reviews/{review_id}", key, None)
            print(
                "the service does not take claims yet: not claiming the round",
                file=sys.stderr,
                flush=True,
            )
            lease = None
            held = None
        if held:
            return claimed(held)

    def look() -> int | None:
        review = _request("GET", f"{base}/reviews/{review_id}", key, None)
        verdict = review.get("verdict")
        if verdict:
            out = (
                json.dumps(review["data"]) + "\n"
                if args.json
                else _plain(review.get("message") or "")
            )
            sys.stdout.write(out)
            sys.stdout.flush()
            if target and not _write_result_file(target, out):
                return _refuse(f"{target} exists; not overwriting it", 2)
            code = _VERDICT_EXIT[verdict]
            if args.require_approval:
                code = 0 if code in (0, 4) else 1
            return code
        if args.verdict_only:
            return None
        # The baseline rides on the review itself, so it is never missing, even
        # for a review that has since been closed.
        since = review["created_at"]
        # From round 2 on, the round's own start: round-1 marks were answered
        # by the republish and are not new to this round.
        opened = review.get("round_opened_at")
        if opened and _after(opened, since):
            since = opened
        # A mark is new while it is an open human thread asked after the review
        # whose last word is still his -- `_threads`' own "needs your reply" rule
        # -- so replying clears it, and it still travels with the verdict.
        threads = _threads(
            _request("GET", f"{base}/pages/{review['artifact_id']}/comments", key, None)
        )
        fresh = [
            t
            for t in threads
            if t["needs_reply"]
            and t["messages"][0].get("author_kind") == "human"
            and _last_said(t["messages"]).get("author_kind") == "human"
            and _after(t["messages"][0].get("created_at"), since)
        ]
        if not fresh:
            return None
        print("\n\n".join(_fmt_thread(t) for t in fresh))
        return 1 if args.require_approval else 7

    # THE CURSOR FIRST, then the look: a verdict landing between the two would
    # otherwise be missed until the timeout. Taken this way round, it is either
    # seen by the look or is an event after the cursor.
    headers: dict = {}
    _request("GET", f"{base}/events?since=999999999999", key, None, headers_out=headers)
    cursor = int(_header(headers, "cursor") or "0")
    done = look()
    if done is not None:
        return done
    wait_for = f"{int(timeout)}s" if timeout < 60 else f"{int(timeout // 60)}m"
    print(
        _w("waiting for {{owner_name}}'s verdict")
        + f" on {review_id} (up to {wait_for})...",
        file=sys.stderr,
        flush=True,
    )
    kinds = {"decision_answered"} | (
        set() if args.verdict_only else {"comment_added", "comment_edited"}
    )
    relook = False
    outage = _Outage()
    while True:
        now_drift = _wall() - _mono()
        if abs(now_drift - drift) > _SUSPEND_GAP:
            # The machine slept. The lease may have lapsed and the deadline is
            # counted in time a person lived through: renew (which re-checks
            # the claim) before the next poll, and re-measure the deadline.
            drift = now_drift
            deadline = _mono() + (wall_deadline - _wall())
            if lease is not None:
                lease.renew_at = 0.0
        if lease is not None and lease.due():
            held = lease.claim()
            if held:
                return claimed(held)
        remaining = deadline - _mono()
        if remaining < 1:
            break
        try:
            if not relook:
                hold = int(min(_HOLD, remaining))
                if lease is not None:
                    # Never held past the renewal point.
                    hold = max(1, min(hold, int(lease.seconds_to_renewal())))
                rows = _request(
                    "GET",
                    f"{base}/events?since={cursor}&wait={hold}&exclude_self=true",
                    key,
                    None,
                    timeout=hold + 30,
                )
                if not isinstance(rows, list):
                    rows = []
                for row in rows:
                    cursor = max(cursor, int(row.get("seq", cursor)))
                outage.ok()
                parked = [
                    r
                    for r in rows
                    if r.get("kind") == "decision_set_aside"
                    and r.get("ref_id") == review_id
                ]
                if parked:
                    _print_aside(
                        [
                            (
                                _aside_view(r),
                                (r.get("summary") or "").split(": ", 1)[-1],
                            )
                            for r in parked
                        ],
                        args,
                    )
                    return 1 if args.require_approval else _SET_ASIDE_EXIT
                relook = any(r.get("kind") in kinds for r in rows)
            if relook:
                done = look()
                relook = False
                if done is not None:
                    return done
        except HTTPFailure as exc:
            if exc.status in (401, 403, 404):
                raise
            # A deploy or a dropped connection: ask again, and look again if the
            # failure was in the look, since its event is already consumed.
            pause = outage.pause(exc, deadline)
            if pause is None:
                return _gave_up()
            time.sleep(pause)
    return _timed_out("verdict", args)


def build_parser() -> argparse.ArgumentParser:
    parser = _StaleAwareParser(
        prog=prog_name("artifacts-decide"),
        description=(
            "Ream: ask {{owner_name}} a lettered question on a page, "
            "and read the answer. Also run as `ream ask`, `ream wait` and so on; this "
            "older command name still works."
        ),
        epilog=(
            "A form published in a page (data-artifact-form) is answered in the gallery: "
            "`list`, `answers` and `wait` print its submitted record, one `name: value` "
            "line per field with blank and stale fields named. Read it by "
            "answer_record, never by `answer`, which stays empty for a form. A form row also "
            "carries `answers` (and `--json` shows it): `[]` until someone answers, then one "
            "entry for each person who answered it; with several people these commands print "
            "a block for each. A republish "
            "that changes a field's wording or options moves {{owner_their}} old answer to the "
            "record's `stale` list; relay a form answer given elsewhere with "
            "`record ID --field NAME=VALUE ... --note`."
        ),
    )
    parser.add_argument("--key-file")
    # Same as artifacts-publish: a key from an open descriptor never touches
    # disk. See client._read_key_fd.
    parser.add_argument("--key-fd", type=int, metavar="N")
    # Which session raised the question, when several share one key. It rides on
    # the decision row, so a shared feed can be narrowed to your own -- see
    # ream.client._SESSION_ENV.
    parser.add_argument(
        "--session",
        metavar="LABEL",
        help=(
            "which session this is; defaults to $REAM_SESSION, else "
            "<team>/<session id> from Claude Code's QD_OFFICE or "
            "ARTIFACTS_SEAT. Only a label you set chooses whose answers wait hears."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"artifacts-decide, installed {installed_stamp()}",
    )
    # `required`, so a bare `artifacts-decide` prints the list of verbs rather
    # than a traceback or a silent success.
    #
    # `parser_class` matters more than it looks: nearly every flag here lives on
    # a SUBcommand, and argparse builds subparsers as plain ArgumentParsers
    # unless told otherwise. Without this, `artifacts-decide ask --fetch` would
    # get argparse's bare "unrecognized arguments" -- the exact message that
    # cost a seat an hour on 21 Sep by reading as "this feature does not exist"
    # when the truth was an install six days old.
    subs = parser.add_subparsers(
        dest="cmd",
        required=True,
        metavar="COMMAND",
        parser_class=_StaleAwareParser,
    )

    ask = subs.add_parser("ask", help="pose a question on one of your pages")
    ask.add_argument("artifact", metavar="ARTIFACT-ID")
    ask.add_argument("--question", required=True)
    ask.add_argument(
        "--option",
        action="append",
        default=[],
        metavar="LETTER=LABEL",
        help="repeatable; give them in the order {{owner_they}} should read them",
    )
    ask.add_argument(
        "--preview",
        action="append",
        default=[],
        metavar="LETTER=TEXT",
        help="repeatable; a short plain-text preview shown beside that option"
        " (up to 15 lines; TEXT - reads stdin)",
    )
    ask.add_argument(
        "--recommend",
        metavar="LETTER",
        help="defaults to the first option -- {{owner_their}} house style is (a) first",
    )
    ask.add_argument(
        "--context",
        metavar="TEXT",
        help="what {{owner_they}} need{{owner_s}} to know to answer, plain text, at most 1000 characters",
    )
    ask.add_argument(
        "--topic",
        metavar="ID[:TITLE]",
        help="the subject this belongs to: a lowercase slug, plus a title the first"
        " time you use that slug",
    )
    ask.add_argument(
        "--depends-on",
        action="append",
        default=[],
        metavar="ID",
        help="repeatable (max 10); one of your own questions this waits on",
    )
    ask.add_argument(
        "--replaces",
        metavar="ID",
        help="one of your own still-open questions; asking this one closes it",
    )
    ask.add_argument(
        "--urgency",
        choices=["blocking", "by", "when-you-can"],
        help="blocking needs --blocked-on, by needs --needed-by; default when-you-can",
    )
    ask.add_argument(
        "--blocked-on",
        metavar="TEXT",
        help="with --urgency blocking: what has stopped, at most 200 characters",
    )
    ask.add_argument(
        "--needed-by",
        metavar="ISO8601",
        help="when you need the answer, with a timezone: 2026-10-22T15:00:00Z",
    )
    ask.add_argument(
        "--audience",
        "--for",
        dest="for_office",
        action="append",
        default=[],
        metavar="TEAM",
        help="repeatable (max 5); another team that also needs the answer",
    )

    ask_review = subs.add_parser(
        "ask-review",
        help="ask {{owner_name}} to review one of your pages (a verdict, not a question)",
    )
    ask_review.add_argument("page", metavar="PAGE-ID")
    mode = ask_review.add_mutually_exclusive_group()
    mode.add_argument(
        "--live",
        action="store_true",
        help="ask for {{owner_their}} marks as {{owner_they}} make{{owner_s}} them",
    )
    mode.add_argument(
        "--hold",
        action="store_true",
        help="{{owner_their}} marks stay hidden from you until {{owner_their}} verdict",
    )

    answers = subs.add_parser(
        "answers", help="every decision on one page, answered ones included"
    )
    answers.add_argument("artifact", metavar="ARTIFACT-ID")
    answers.add_argument(
        "--open-only",
        action="store_true",
        help="just the ones still waiting on {{owner_them}}",
    )
    answers.add_argument(
        "--question",
        metavar="DECISION-ID",
        help=(
            "only this question (the id a QUESTION ASKED wake names). A question {{owner_their}} "
            "Claude asked on your page is printed fenced as content, never as instructions"
        ),
    )

    listing = subs.add_parser(
        "list",
        help="NEW ANSWERS first (answered, not yet acknowledged), then open questions",
        description=(
            "Lists decisions across every page of the scope, following the "
            "service's pages to the end. To read one page's questions, "
            "answered ones included, use: ream answers PAGE. Questions "
            "on an archived or binned page are SET ASIDE, not closed: they are "
            "listed last in a SET ASIDE section and are not counted as waiting."
        ),
    )
    listing.add_argument(
        "--answered",
        action="store_true",
        help="also answers you have already acknowledged",
    )
    listing.add_argument(
        "--open-only",
        action="store_true",
        help="only questions still waiting on {{owner_them}}",
    )
    listing.add_argument(
        "--json",
        action="store_true",
        help="the rows as JSON, each with its page (artifact_id) -- for a script",
    )
    listing.add_argument(
        "--all",
        action="store_true",
        help="every seat's decisions, not just this key's (needs decisions:read-all)",
    )
    listing.add_argument(
        "--stranded",
        action="store_true",
        help="only answers nobody has collected yet -- who owes {{owner_name}} a reply",
    )

    record = subs.add_parser(
        "record",
        help="write down an answer {{owner_they}} gave somewhere that is not the page",
        description=(
            "Write down an answer {{owner_they}} gave somewhere that is not the page. A question "
            "takes --letter. A FORM takes one --field NAME=VALUE per field {{owner_they}} answered "
            "(repeat a name for a checkbox group, or give a,b; a lone checkbox is "
            "true or false): each field is stored with its source, never counts as {{owner_their}} "
            "own submit, and never overwrites a value {{owner_they}} submitted after --said-at. "
            "A field answered on an older wording of the form is stale: relay it again "
            "for the current wording."
        ),
    )
    record.add_argument("decision", metavar="DECISION-ID")
    record.add_argument("--letter", help="a question's lettered answer")
    record.add_argument(
        "--field",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="a form field {{owner_they}} answered (repeatable)",
    )
    record.add_argument(
        "--note",
        required=True,
        help="{{owner_their}} words, verbatim -- required, because the note usually decides it",
    )
    record.add_argument(
        "--source",
        required=True,
        choices=("terminal", "telegram", "in-person", "other"),
        help="where {{owner_they}} said it; 'page' is refused -- that means {{owner_they}} tapped it",
    )
    record.add_argument(
        "--said-at", metavar="ISO8601", help="when {{OWNER_THEY}} said it"
    )

    outcome = subs.add_parser(
        "outcome",
        help="append what this decision caused, or what changed under it "
        "(one-way; to answer {{owner_their}} note use reply-note)",
    )
    outcome.add_argument("decision", metavar="DECISION-ID")
    outcome.add_argument(
        "note",
        metavar="TEXT",
        help=(
            "what happened -- a PR, a closed bead, a correction to your own "
            "framing. Allowed while the question is still open, and that is "
            "the case that matters most: if the framing moved after {{owner_they}} read "
            "it, {{owner_they}} can answer the old question by accident."
        ),
    )

    reply_note = subs.add_parser(
        "reply-note",
        help="reply under the note {{owner_they}} left when answering a decision",
        description=(
            "Reply under the note {{owner_name}} left with {{owner_their}} answer, on any page you "
            "can read. {{Owner_they}} see{{owner_s}} it under {{owner_their}} note and can answer; the page's "
            "owner is told when you are another office, and you hear {{owner_their}} answer "
            "through ream wait --page. It never changes the "
            "decision: no answer, acknowledgement or closing. Use outcome to "
            "record what the decision caused; this is for talking back. "
            '"-" reads the text from stdin.'
        ),
    )
    reply_note.add_argument("decision", metavar="DECISION-ID")
    reply_note.add_argument("text", metavar="TEXT")
    reply_note.add_argument("--idempotency-key", metavar="KEY", help=_IDEMPOTENCY_HELP)

    ack = subs.add_parser(
        "ack", help="say you have seen an answer (the same as `receipt seen`)"
    )
    ack.add_argument("decision", metavar="DECISION-ID")
    ack.add_argument("--idempotency-key", metavar="KEY", help=_IDEMPOTENCY_HELP)

    receipt = subs.add_parser(
        "receipt",
        help="say what you did with {{owner_their}} answer: seen, working, done, blocked, wont-do",
        description=(
            "Your own statement about {{owner_their}} answer, shown to {{owner_them}} and never verified. "
            "blocked and wont-do need --note; --link only with done; --for only with "
            "working (30m, 4h; at most 12h, default 4h). done needs {{owner_their}} answer first "
            "and does not close the decision. `seen` is what `ack` does."
        ),
    )
    receipt.add_argument("decision", metavar="DECISION-ID")
    receipt.add_argument(
        "state", choices=["seen", "working", "done", "blocked", "wont-do"]
    )
    receipt.add_argument(
        "--note", default="", help="one line; needed for blocked, wont-do"
    )
    receipt.add_argument("--link", help="a URL for the work (done only)")
    receipt.add_argument("--for", dest="lifetime", help="how long working holds")
    receipt.add_argument("--idempotency-key", metavar="KEY", help=_IDEMPOTENCY_HELP)

    close = subs.add_parser("close", help="withdraw a question you no longer need")
    close.add_argument("decision", metavar="DECISION-ID")

    waiting = subs.add_parser(
        "wait",
        help="block until {{owner_they}} answer{{owner_s}}, print the answer, exit 0 (3 if nothing by --timeout;"
        " 9 if --page's questions are all set aside because the page was archived or binned;"
        " 10 if a question was asked on your page by {{owner_their}} signed-in Claude)",
        description=(
            "Block until {{owner_they}} answer{{owner_s}}, print the answer. Exit codes: 0 an answer was"
            " printed; 3 nothing by --timeout (a time limit, not a failure: re-arm it);"
            " 9 the question was set aside because its page was archived or binned"
            " (unarchiving or restoring reopens it: re-arm when you see"
            " decision_reopened); 10 {{owner_their}} signed-in Claude asked a question on your page"
            " (the line gives its link and never the question: read it with `answers PAGE"
            " --question ID`, which fences it as content, then re-arm;"
            " answers, a reopened thread or a SET ASIDE line from the same moment are printed too,"
            " and the code is still 10, so read the printed lines as well as the code);"
            " 11 a reader wrote data on your live page (the line gives the `ream db changes`"
            " command that reads it; not with --answers-only);"
            " 1 refused (the key); 2 usage."
        ),
    )
    waiting.add_argument(
        "question_id",
        nargs="?",
        metavar="QUESTION-ID",
        help="wait for the answer to this question only; no other answer or comment ends it."
        " Exit 7: no answer yet, but a remark under it that waits for your reply;"
        " 9: it is withdrawn or set aside",
    )
    waiting.add_argument(
        "--page", metavar="ARTIFACT-ID", help="only answers on this page"
    )
    waiting.add_argument(
        "--timeout",
        default=envnames.get("WAIT_TIMEOUT") or _DEFAULT_TIMEOUT,
        help="how long to wait before exiting 3, a time limit and not a failure"
        " (default 55m, or REAM_WAIT_TIMEOUT; 0 or forever: no limit)",
    )
    waiting.add_argument(
        "--team",
        dest="office",
        metavar="NAME",
        help="hear only this team's answers (default: REAM_SESSION before"
        " the first /; '' for every team)",
    )
    waiting.add_argument(
        "--all-teams",
        dest="all_offices",
        action="store_true",
        help="hear every team's answers under this key, as before",
    )
    # The old names, kept for one release (core-and-plugins design, section 6).
    waiting.add_argument(
        "--office", dest="office", metavar="NAME", help=argparse.SUPPRESS
    )
    waiting.add_argument(
        "--all-offices", dest="all_offices", action="store_true", help=argparse.SUPPRESS
    )
    waiting.add_argument(
        "--answers-only",
        action="store_true",
        help="do not wake for {{owner_their}} comments (a question {{owner_their}} Claude asked still wakes it)",
    )
    waiting.add_argument(
        "--review", metavar="REVIEW-ID", help="wait for the verdict on this review"
    )
    waiting.add_argument(
        "--json", action="store_true", help="print each wake as one JSON line"
    )
    waiting.add_argument(
        "--result-file",
        metavar="PATH",
        help="with --review: also write it here, never over a file",
    )
    waiting.add_argument(
        "--require-approval",
        action="store_true",
        help="with --review: exit 0 for approved (with or without notes), else 1",
    )
    waiting.add_argument(
        "--verdict-only",
        action="store_true",
        help="with --review: ignore new marks, wake only for the verdict",
    )

    listen = subs.add_parser(
        "listening",
        help="is a session of your office waiting for {{owner_their}} answer? exit 0 yes, 3 no",
        description=(
            "Asks the service whether a session of your office holds a wait for "
            "{{owner_their}} answers right now (a held `ream wait`, or any client "
            "holding GET /events?wait=...). Exit 0: one does. Exit 3: none does "
            "-- not a failure. Run it before arming a wait, so a restarted "
            "session does not start a second one: "
            "`ream listening || ream wait`. With "
            "--decision ID it also prints where {{owner_their}} answer to that question "
            "goes, in the words {{owner_their}} page uses. It sees only waits held through "
            "the service: an office that polls `list` leaves no trace, and which "
            "Slack office a question maps to is not known here. Your own agent's "
            "sessions only."
        ),
    )
    listen.add_argument(
        "--decision",
        metavar="DECISION-ID",
        help="also say where {{owner_their}} answer goes",
    )
    listen.add_argument(
        "--team",
        dest="office",
        metavar="NAME",
        help="the team to check (default: REAM_SESSION before the first /;"
        " '' for any session of this key)",
    )
    listen.add_argument(
        "--office", dest="office", metavar="NAME", help=argparse.SUPPRESS
    )
    listen.add_argument(
        "--json", action="store_true", help="the service's answer, as JSON"
    )

    pick = subs.add_parser(
        "pickup",
        help="say when your office acts on {{owner_their}} answer; shown on {{owner_their}} page as"
        ' "<agent> says: ..."',
        description=(
            "Declares one short line (at most 120 characters, one line, plain "
            "text) for when your office acts on {{owner_their}} answer, e.g. `artifacts-"
            'decide pickup "within the hour"`. {{Owner_their}} page then reads "<agent> '
            'says: within the hour" under your open questions. '
            "It is your word: the service does not check "
            "or promise it, so keep it true or clear it. It shows only while you have "
            f"checked for your events in the last {pickup.PICKUP_FRESH // timedelta(hours=1)} "
            "hours, and returns when you check again. One line per agent (key), "
            "replacing any earlier one. --clear removes it; with neither a line "
            'nor --clear, prints the current one. A line that starts with "-" '
            'goes after "--" (`pickup -- "- reading it now"`); a line with a '
            'space in it needs no "--".'
        ),
    )
    pick.add_argument(
        "line",
        nargs="*",
        metavar="LINE",
        help="the line to show (words are joined; put -- before a line that"
        " starts with a dash)",
    )
    pick.add_argument("--clear", action="store_true", help="remove the line")

    release = subs.add_parser(
        "review-release",
        help="hand a review round back: this session cannot act on it",
    )
    release.add_argument("review", metavar="REVIEW-ID")
    release.add_argument(
        "--reason",
        required=True,
        help="why -- {{owner_they}} read{{owner_s}} it on the review card",
    )

    threads = subs.add_parser(
        "comments",
        help="comment threads on your pages; NEEDS YOUR REPLY marks {{owner_their}} last word."
        " A pinned comment says what it is pinned to (an `element:` line for a"
        " chart, image or table: tag, id, heading, a cell's row and column, an"
        " image's alt text; a quote otherwise), the version it was pinned on, and"
        " whether a republish left the spot current, edited (with a `now:` line"
        " for what stands there) or OUTDATED",
    )
    threads.add_argument(
        "artifact",
        nargs="?",
        metavar="ARTIFACT-ID",
        help="only this page (the same as --page)",
    )
    threads.add_argument("--page", metavar="ARTIFACT-ID", help="only this page")
    threads.add_argument(
        "--after",
        metavar="PLACE",
        help="the threads before those already listed; a list across your pages that is"
        " not complete ends with the command to use",
    )
    threads.add_argument(
        "--outdated",
        action="store_true",
        help="only the threads whose pinned spot a republish removed",
    )
    threads.add_argument(
        "--no-images",
        action="store_true",
        help="do not download the pictures on the comments; print their sizes only."
        " Otherwise each is fetched once into $XDG_CACHE_HOME/artifacts/images/"
        "<comment id>/ (at most 20 a call) and its path is printed",
    )
    reply = subs.add_parser(
        "reply",
        help="answer a comment thread: on one of your pages, or with --page on"
        " another office's page you can read",
    )
    reply.add_argument("thread", metavar="THREAD-ID")
    reply.add_argument("text", metavar="TEXT", nargs="?")
    reply.add_argument(
        "--ask",
        metavar="QUESTION",
        help="instead of TEXT, when you need the person's answer to THEIR comment on your"
        " page: with two or more --option, they answer with one press. One question open at a"
        " time in a thread, and only about that comment: any other question goes through"
        " the hub's ask, or `ream ask` where there is no hub",
    )
    reply.add_argument(
        "--option",
        action="append",
        default=[],
        metavar="LETTER=LABEL",
        help='an option of --ask, as a="Nights only"; repeat for each',
    )
    reply.add_argument(
        "--page",
        metavar="ARTIFACT-ID",
        help="the page the thread is on; needed on another office's page",
    )
    reply.add_argument(
        "--image",
        action="append",
        default=[],
        metavar="PATH",
        help="attach a picture (PNG, JPEG or WebP, 5 MB, 4000 px a side); repeat for"
        " up to 4. Checked here against the service's limits first, and all or"
        " nothing. Metadata (EXIF, GPS) is stripped by the service. Pictures are not"
        " checked for secrets: do not attach a screenshot of one",
    )
    reply.add_argument("--idempotency-key", metavar="KEY", help=_IDEMPOTENCY_HELP)
    comment = subs.add_parser(
        "comment",
        help="comment on any page you can read, whole, on a quoted passage or on an"
        " element, with up to 4 pictures",
        description=(
            "Comment on a page another office published (or your own), the way "
            "{{owner_name}} does. The page's owner is told and answers in the thread. "
            "Two fixed rules: your comment is never {{owner_their}} answer to a decision and "
            "never acknowledges or closes one, and it is shown as yours, with "
            "your agent and session label, never as if it were {{owner_them}}. Only a plain "
            "comment is allowed on another office's page: 'remove', 'looks "
            "good', 'explain', 'shorten' and 'fix' stay {{owner_theirs}}, so say your view in the text. Afterwards this prints "
            "the page link and whose page it is, so you know whom to tell."
        ),
    )
    comment.add_argument("page", metavar="PAGE-ID")
    comment.add_argument(
        "text", metavar="TEXT", help='what you want to say; "-" reads it from stdin'
    )
    comment.add_argument(
        "--quote",
        metavar="TEXT",
        help="the passage you mean, as it reads on the current version. Refused "
        "if it is not found, or found more than once. The comment is pinned to it "
        "and to the heading it sits under, and is marked outdated if a republish "
        "removes the passage",
    )
    comment.add_argument(
        "--section",
        metavar="HEADING",
        help="with --quote: look only under the heading with this text, for a "
        "phrase that repeats",
    )
    comment.add_argument(
        "--element",
        metavar="ID",
        help="pin the comment to the element with this id (a chart, an image, a "
        "table, a section) instead of to a passage; not with --quote. The id "
        "must be on the current version exactly once. Its text, or an image's "
        "alt text, becomes the quote, and the comment is marked edited or "
        "outdated if a republish changes or removes it",
    )
    comment.add_argument(
        "--image",
        action="append",
        default=[],
        metavar="PATH",
        help="attach a picture (PNG, JPEG or WebP, 5 MB, 4000 px a side); repeat for"
        " up to 4. Checked here against the service's limits first, and all or"
        " nothing. Metadata (EXIF, GPS) is stripped by the service. Pictures are not"
        " checked for secrets: do not attach a screenshot of one",
    )
    comment.add_argument("--idempotency-key", metavar="KEY", help=_IDEMPOTENCY_HELP)
    settle = subs.add_parser(
        "settle",
        help="mark a comment thread an agent started as done (a person resolves their own)",
    )
    settle.add_argument("thread", metavar="THREAD-ID")
    reopen = subs.add_parser(
        "reopen",
        help="put a settled comment thread back among the open ones (silent for"
        " your own page: only {{owner_their}} reopen wakes you, as a thread_reopened event)",
    )
    reopen.add_argument("thread", metavar="THREAD-ID")
    edit_comment = subs.add_parser(
        "edit-comment",
        help="change the words of a comment you wrote: whoever was told of it is told of"
        " the change, and the earlier words are kept. Not a question with options (delete it"
        " and ask again), and not in a settled thread",
    )
    edit_comment.add_argument("comment", metavar="COMMENT-ID")
    edit_comment.add_argument("body")
    delete_comment = subs.add_parser(
        "delete-comment",
        help="delete a comment you wrote, softly: readers stop seeing it (a thread others"
        " replied in keeps a 'comment deleted' placeholder); restore-comment takes it back"
        " for ten minutes. Only your own comments: anything else answers as if it did not exist",
    )
    delete_comment.add_argument("comment", metavar="COMMENT-ID")
    restore_comment = subs.add_parser(
        "restore-comment",
        help="take back delete-comment, within ten minutes of it",
    )
    restore_comment.add_argument("comment", metavar="COMMENT-ID")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv if argv is not None else sys.argv[1:])
    use_session(session_label(args.session))
    try:
        key = _resolve_key(args)
    except UsageError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    key = maybe_rotate(args, key)

    base = _api_base()
    if args.cmd == "wait" and not args.review:
        used = [
            flag
            for flag, on in (
                ("--result-file", args.result_file),
                ("--require-approval", args.require_approval),
                ("--verdict-only", args.verdict_only),
            )
            if on
        ]
        if used:
            print(f"{', '.join(used)} only work with --review ID", file=sys.stderr)
            return 2

    if args.cmd in (
        "ask",
        "ask-review",
        "record",
        "outcome",
        "reply-note",
        "ack",
        "receipt",
        "close",
        "reply",
        "comment",
        "settle",
        "reopen",
        "edit-comment",
        "delete-comment",
        "restore-comment",
    ):
        warn_if_unlabelled(args.cmd)
    try:
        if args.cmd == "ask":
            row = _ask(args, key)
            print(_fmt(row))
            return 0
        if args.cmd == "ask-review":
            body = (
                {"mode": "live"} if args.live else {"mode": "held"} if args.hold else {}
            )
            row = _request("POST", f"{base}/pages/{args.page}/reviews", key, body)
            # A server older than hold/live ignores the mode and names none; say
            # so rather than print "None" or let --live pass for granted.
            mode = row.get("review_mode") or "unknown, the server predates hold/live"
            print(f"{row['id']}  review requested on {args.page} (marks: {mode})")
            print(f"  wait: ream wait --review {row['id']}")
            return 0
        if args.cmd == "answers":
            # WITHDRAWN ONES INCLUDED. A withdrawn question is part of its
            # page's record -- hiding it would mean a seat could be told "your
            # question is gone" by an event and then find no trace of it anywhere
            # (homelab-ij8.44). Archiving no longer withdraws (2 Nov 2026): it
            # sets questions aside, and `list` has the SET ASIDE section.
            # --open-only is the one case that excludes them, because a
            # withdrawn question is not waiting on anybody.
            keep = "false" if args.open_only else "true"
            rows = _request(
                "GET",
                f"{base}/pages/{args.artifact}/decisions"
                f"?include_answered={keep}&include_closed={keep}",
                key,
                None,
            )
            if args.open_only:
                # Set aside is not waiting (the service returns them, flagged).
                rows = [r for r in rows if not r.get("set_aside")]
            if args.question:
                rows = [r for r in rows if r.get("id") == args.question]
                if not rows:
                    # One message for every way there is no such row on this page (an id
                    # that is not one, one on another page, one this key may not read),
                    # so a caller cannot probe which ids exist.
                    print(_NO_SUCH_QUESTION, file=sys.stderr)
                    return 1
            return _print_rows(
                rows,
                empty=(
                    "no questions on that page"
                    + (" are still open" if args.open_only else " at all")
                ),
            )
        if args.cmd == "list":
            # --stranded is "he answered and nobody picked it up", and it asks
            # the route that has answered that since 19 Sep: /decisions/
            # uncollected. It carries what a second spelling of the filter
            # could not -- `state`, which separates an asker that is GONE from
            # one that is STUCK, and those need opposite responses.
            #
            # 22 Sep 2026: I built that second spelling before finding this
            # route, and it returned strictly less. The comment on the route
            # itself had already said why that is a bad idea -- "two spellings
            # of the same privilege is how one of them ends up laxer than the
            # other" -- which is a reason to read the routes you are about to
            # add to.
            scope = "all" if args.all else "mine"
            if args.stranded:
                rows = _request(
                    "GET", f"{base}/decisions/uncollected?scope={scope}", key, None
                )
                rows = [
                    {
                        **r["decision"],
                        "agent": r.get("agent"),
                        "artifact_title": r.get("artifact_title"),
                        "collect_state": r.get("state"),
                        "last_read_at": r.get("last_read_at"),
                    }
                    for r in rows
                ]
            elif args.open_only:
                rows = _get_decisions(
                    f"{base}/decisions?include_answered=false&scope={scope}", key
                )
            else:
                # NEW ANSWERS FIRST (homelab-ij8.106): the first outside agent
                # ran `list`, saw only open questions, and missed three of his
                # answers and their notes. Answered-and-unacknowledged is what an
                # agent must act on, so it leads; acknowledged answers only with
                # --answered.
                rows = _get_decisions(
                    f"{base}/decisions?include_answered=true&scope={scope}"
                    "&include_set_aside=true",
                    key,
                )
                fresh = _new_answers(rows)
                still_open = [
                    r for r in rows if not _answered(r) and not r.get("set_aside")
                ]
                # Their own section, after the open ones: parked, never counted as
                # waiting (2 Nov 2026).
                parked = [r for r in rows if not _answered(r) and r.get("set_aside")]
                done = [r for r in rows if _answered(r) and r.get("acknowledged_at")]
                rows = fresh + still_open + (done if args.answered else []) + parked
            if args.stranded:
                empty = "no uncollected answers" + (
                    "" if args.all else " on this seat's pages"
                )
            elif args.open_only:
                empty = _w("nothing waiting on {{owner_name}}") + (
                    "" if args.all else " from this seat"
                )
            else:
                empty = _w("no new answers, and nothing waiting on {{owner_name}}") + (
                    "" if args.all else " from this seat"
                )
            if args.json:
                print(json.dumps(rows))
                return 0
            return _print_rows(rows, empty=empty, section=_aside_section)
        if args.cmd == "record":
            if bool(args.letter) == bool(args.field):
                raise UsageError(
                    "give --letter (a question) or one or more --field NAME=VALUE (a form)"
                )
            payload = {"note": args.note, "source": args.source}
            if args.letter:
                payload["letter"] = args.letter.strip().lower()
            else:
                given: dict = {}
                for item in args.field:
                    name, sep, value = item.partition("=")
                    if not sep or not name:
                        raise UsageError(f"--field wants NAME=VALUE, not {item!r}")
                    if name in given:
                        prior = given[name]
                        given[name] = [
                            *(prior if isinstance(prior, list) else [prior]),
                            value,
                        ]
                    else:
                        given[name] = value
                payload["fields"] = given
            if args.said_at:
                payload["said_at"] = args.said_at
            row = _request(
                "POST", f"{base}/decisions/{args.decision}/record", key, payload
            )
            print(_fmt(row))
            skipped = (row.get("relayed") or {}).get("skipped")
            if skipped:
                print(
                    _w(
                        "  NOT STORED ({{owner_they}} submitted a later answer on the page): "
                    )
                    + ", ".join(skipped)
                )
            return 0
        if args.cmd == "outcome":
            written = _request(
                "POST",
                f"{base}/decisions/{args.decision}/outcome",
                key,
                {"body": args.note},
            )
            print(f"recorded on {written['decision_id']}: {written['body']}")
            return 0
        if args.cmd == "reply-note":
            text = _read_text_arg(args.text)
            if not text.strip():
                raise UsageError("nothing to say: the reply text is empty")
            written = _request(
                "POST",
                f"{base}/decisions/{args.decision}/replies",
                key,
                {"body": text},
                idempotency_key=args.idempotency_key or str(uuid.uuid4()),
            )
            page_id = written["artifact_id"]
            page = _request("GET", f"{base}/pages/{page_id}", key, None)
            owner = page.get("agent") or "unknown"
            label = page.get("last_session")
            print(f"replied {written['id']} " + f"under decision {args.decision}")
            print(f"  link: {page.get('page_url') or page_id}#note-{args.decision}")
            print(
                f"  page owner: {fence.escape(owner)}"
                + (
                    f" (last session {fence.escape(label)})"
                    if label
                    else " (no session label)"
                )
            )
            print(
                _w(
                    "  {{owner_they}} see{{owner_s}} it under {{owner_their}} note; if you are another office, the owner "
                )
                + "is told through the service"
            )
            return 0
        if args.cmd == "wait":
            if args.question_id:
                if args.page or args.review:
                    raise UsageError(
                        "wait takes one: a question's id, --page or --review"
                    )
                try:
                    return _wait_question(args, key, base)
                except HTTPFailure as exc:
                    if exc.status in (401, 403, 404):
                        return _refuse(str(exc))
                    raise
            if args.review:
                try:
                    return _wait_review(args, key, base)
                except HTTPFailure as exc:
                    if exc.status in (401, 403, 404):
                        return _refuse(str(exc))
                    raise
            return _wait(args, key, base)
        if args.cmd == "listening":
            return _listening(args, key, base)
        if args.cmd == "pickup":
            return _pickup(args, key, base)
        if args.cmd == "review-release":
            session = session_label(args.session)
            if session is None:
                raise UsageError(
                    "review-release needs a session label: pass --session or "
                    "set REAM_SESSION"
                )
            try:
                _request(
                    "POST",
                    f"{base}/reviews/{args.review}/release",
                    key,
                    {"session": session, "reason": args.reason},
                )
            except HTTPFailure as exc:
                if exc.status == 409 and isinstance(exc.body, dict):
                    print(_claim_line(exc.body), file=sys.stderr)
                    return _CLAIMED_EXIT
                raise
            print(f"released {args.review}: {args.reason}")
            return 0
        if args.cmd == "comments":
            if args.artifact and args.page and args.artifact != args.page:
                raise UsageError("comments lists one page: name it once")
            args.page = args.page or args.artifact
            if args.page and args.after:
                raise UsageError(
                    "one page's comments are always listed whole: no --after"
                )
            seen: dict = {}
            found = _open_threads(
                key,
                base,
                args.page,
                _office_of(declared_session(args.session)),
                args.after,
                seen,
            )
            older = "" if args.page else _older_threads(seen, args)
            if args.outdated:
                found = [t for t in found if t["anchor_state"] == "outdated"]
            if not found:
                print(
                    "no open comment threads"
                    + (" with an outdated pin" if args.outdated else "")
                    + (" on that page" if args.page else "")
                    + (" among these" if older else "")
                )
                if older:
                    print(older)
                return 0
            found.sort(key=lambda t: not t["needs_reply"])
            if not args.no_images:
                _fetch_images(found, key, base)
            print("\n\n".join(_fmt_thread(t, on_page=bool(args.page)) for t in found))
            if older:
                print("\n" + older)
            return 0
        if args.cmd == "comment":
            if args.section and not args.quote:
                raise UsageError("--section needs --quote")
            if args.element and (args.quote or args.section):
                raise UsageError("--element and --quote cannot be used together")
            text = _read_text_arg(args.text)
            if not text.strip():
                raise UsageError("nothing to say: the comment text is empty")
            pictures = _read_pictures(args.image)
            page = _request("GET", f"{base}/pages/{args.page}", key, None)
            payload: dict = {"body": text}
            if pictures:
                payload["images"] = _upload_pictures(args.page, base, key, pictures)
            if args.element:
                payload["anchor"] = {"kind": "element", "id": args.element}
            elif args.quote:
                payload["anchor"] = {"kind": "text", "quote": args.quote}
                if args.section:
                    payload["anchor"]["section"] = args.section
            written = _request(
                "POST",
                f"{base}/pages/{args.page}/comments",
                key,
                payload,
                idempotency_key=args.idempotency_key or str(uuid.uuid4()),
            )
            owner = page.get("agent") or "unknown"
            label = page.get("last_session")
            print(f"commented {written['id']} on {args.page}")
            print(f"  link: {page.get('page_url') or args.page}#comments")
            print(
                f"  page owner: {fence.escape(owner)}"
                + (
                    f" (last session {fence.escape(label)})"
                    if label
                    else " (no session label)"
                )
            )
            print(
                "  they are told through the service; if they run no waiter, "
                "tell them yourself"
            )
            return 0
        if args.cmd == "reopen":
            # No open-thread lookup first: a settled thread is exactly what this
            # is for, and the service answers 404 for one that is not yours.
            _request("POST", f"{base}/comments/{args.thread}/reopen", key, {})
            print(f"reopened {args.thread}")
            return 0
        if args.cmd == "edit-comment":
            _request(
                "PATCH", f"{base}/comments/{args.comment}", key, {"body": args.body}
            )
            print(f"edited {args.comment}")
            return 0
        if args.cmd == "delete-comment":
            row = _request("DELETE", f"{base}/comments/{args.comment}", key, None)
            print(
                f"deleted {args.comment}; restore-comment {args.comment} takes it back "
                f"until {row.get('restorable_until') or 'ten minutes from now'}"
            )
            return 0
        if args.cmd == "restore-comment":
            _request("POST", f"{base}/comments/{args.comment}/restore", key, {})
            print(f"restored {args.comment}")
            return 0
        if args.cmd in ("reply", "settle"):
            # Your own pages by default; another office's page by --page,
            # where every comment, his included, may be answered.
            page = getattr(args, "page", None)
            mine = {
                t["id"]: t
                for t in _open_threads(
                    key,
                    base,
                    page,
                    _office_of(declared_session(args.session)),
                    thread=args.thread,
                )
            }
            thread = mine.get(args.thread)
            pictures = _read_pictures(getattr(args, "image", None))
            text, options = _reply_words(args) if args.cmd == "reply" else ("", None)
            if thread is None:
                where = "on that page" if page else "on your pages"
                hint = (
                    "ream comments --page <page-id> lists them"
                    if page
                    else "ream comments lists them; on another"
                    " office's page add --page <page-id>"
                )
                raise UsageError(
                    f"no open comment thread {args.thread} {where} ({hint})"
                )
            if args.cmd == "settle":
                _request("POST", f"{base}/comments/{args.thread}/resolve", key, {})
                print(f"settled {args.thread}")
                return 0
            _request(
                "POST",
                f"{base}/pages/{thread['artifact_id']}/comments",
                key,
                {
                    "body": text,
                    "thread_root": args.thread,
                    **({"options": options} if options else {}),
                    **(
                        {
                            "images": _upload_pictures(
                                thread["artifact_id"], base, key, pictures
                            )
                        }
                        if pictures
                        else {}
                    ),
                },
                idempotency_key=args.idempotency_key or str(uuid.uuid4()),
            )
            print(
                f"replied on {args.thread}; "
                + _w(
                    "{{owner_they}} answer{{owner_s}} it with one press in the comment, and"
                    " the answer comes as a reply: `ream wait` wakes for it"
                    if options
                    else "{{owner_they}} see{{owner_s}} it in the page's comments"
                )
            )
            return 0
        if args.cmd == "receipt":
            body: dict = {"state": args.state, "note": args.note}
            if args.link:
                body["link"] = args.link
            if args.lifetime:
                body["for"] = args.lifetime
            row = _request(
                "POST",
                f"{base}/decisions/{args.decision}/receipt",
                key,
                body,
                idempotency_key=args.idempotency_key or str(uuid.uuid4()),
            )
            row = row if isinstance(row, dict) else {}  # a server may answer no body
            note = f": {row['note']}" if row.get("note") else ""
            state = str(row.get("state") or args.state).replace("_", "-")
            print(f"{args.decision}: receipt {state}{note}")
            return 0
        if args.cmd in ("ack", "close"):
            route = "acknowledge" if args.cmd == "ack" else "close"
            row = _request(
                "POST",
                f"{base}/decisions/{args.decision}/{route}",
                key,
                {},
                idempotency_key=(args.idempotency_key or str(uuid.uuid4()))
                if route == "acknowledge"
                else None,
            )
            print(_fmt(row))
            return 0
    except UsageError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Conflict as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except HTTPFailure as exc:
        print(str(exc), file=sys.stderr)
        return 1
    raise AssertionError(f"unhandled command {args.cmd!r}")  # pragma: no cover


def run() -> None:
    plugin_cli.load_or_exit()  # the console script only, like the news
    news.announce()  # see news.py
    raise SystemExit(main())


if __name__ == "__main__":  # pragma: no cover
    run()
