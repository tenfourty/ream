"""A question to the person that is only text on a page: they can read it and cannot answer it.

Told to the publisher as a warning (`api.page_warnings`), never a refusal. A question mark is no
sign by itself: headings, quoted text, tables and questions to other agents are full of them. So
this looks for a question that is put to the READER, in one of these ways, and says nothing
otherwise; a missed one costs less than a warning nobody believes:

- it follows the owner's name (`Jeremy: ...?`, `For Jeremy, ...?`);
- it stands under a heading that says so (`Decisions for you`, `What I need from you`);
- it asks for leave or a choice in the first person (`shall we ...?`, `which do you want?`);
- it lists lettered options (`(a) ... (b) ...`).

Not a question to the person: one that names another reader in front (`security: ...?`), one in
code, quotation marks, a form of the page's own or a slot, one with a link beside it (it is
answered where that leads), one whose answer follows at once in a `<dd>` or a `<details>`, and
one the page already has as a question to press.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from ream import hubpage, readside, settings
from ream.htmlbound import BoundedParser, Budget, TooComplex

if TYPE_CHECKING:
    from ream.db import Database

SHAPE = "question_as_text"
_BLOCKS = frozenset(
    [
        "address",
        "article",
        "aside",
        "blockquote",
        "br",
        "button",
        "caption",
        "dd",
        "details",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "label",
        "legend",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "section",
        "summary",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
    ]
)
_VOID = frozenset(
    [
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    ]
)
# What is inside these is not the page speaking to its reader, or can be answered already.
_SKIP = frozenset(
    [
        "blockquote",
        "button",
        "code",
        "form",
        "noscript",
        "option",
        "pre",
        "samp",
        "script",
        "select",
        "style",
        "svg",
        "template",
        "textarea",
        "title",
    ]
)
_CELLS = frozenset(("td", "th"))
_MAX_BLOCK = 4_000
_MAX_LINES = 5

_QUOTED = re.compile(r"“[^”]{0,400}”|\"[^\"]{0,400}\"|«[^»]{0,400}»")
_A, _B = (re.compile(rf"(?<!\w)\(?{x}\)\s") for x in "ab")
_ASKS = re.compile(
    r"\b(?:(?:shall|should|may|can) (?:i|we)\b"
    r"|(?:do|would) you (?:want|agree|prefer|like (?:me|us)\b)"
    r"|(?:is|are) (?:that|this|it|you) (?:all right|ok|okay|fine)(?: (?:with|for|by) you)?\b"
    r"|(?:ok|okay|all right) (?:to|if|with you)\b)[^.?!]{0,300}\?",
    re.IGNORECASE,
)
# `security: ...`, `@wolff: ...`, `M2, cove: ...`, `One choice, for harland: ...`,
# `yarrow, security. ...`
_NAMED = re.compile(
    r"^[^:?.]{0,40}?(?:^|[\s,(@])@?[a-z][\w-]*(?: ?\([^)]{0,40}\))?:\s"
    r"|^@?[a-z][\w-]*(?:(?:, | and )@?[a-z][\w-]*){0,3}\.\s"
)
# A heading or a lead-in that puts what follows to somebody else: `What we need from ch`,
# `@security, please answer:`. The words are ones that end a heading and name nobody.
_OTHERS = re.compile(
    r"\b(?:from|for|to) @?(?!(?:you|us|me|it|them|this|that|now|all|both|each|free|good|do|be|"
    r"start|come|everybody|everyone|anybody|review|later|today|tomorrow)\b)[a-z][\w-]*\W*$"
    r"|^@[\w-]+\b.*:$"
)
_SAID = re.compile(
    r"^(?:done|answered|decided|closed|settled)\b|\basked (?:separately|in|on|there|already|\d)|https?://",
    re.IGNORECASE,
)
_HEADINGS = (
    r"\b(?:decisions?|questions?|choices?|asks?|answers?|input)\b[^.?!]{0,30}\b(?:for|from|to|by) (?:you|OWNER)\b",
    r"\b(?:need|needs|needed|want|waiting|wait|waits)\b[^.?!]{0,20}\b(?:from|for|on) (?:you|OWNER)\b",
    r"\b(?:needs?|your) your (?:decision|answer|call|choice|input|ok)s?\b",
    r"\b(?:you|OWNER) (?:need|needs|have|has|must)\b[^.?!]{0,10}\b(?:to )?(?:decide|answer|choose)\b",
    r"\bfor (?:you|OWNER) to (?:decide|answer|choose)\b",
    r"^(?:OWNER's|your)\b[^.?!]{0,20}\b(?:open|\w+ open) (?:questions?|decisions?|choices?)\b",
    r"^your (?:decision|answer|call|choice|input)s?\W*$",
)


def _one_line(text: str) -> str:
    return " ".join(text.split())


class _Reader(BoundedParser):
    """The page's blocks of text, in order: (line, heading level or 0, in a table, has a link,
    the text), and for each in `folds` where it stands: (in a `<dd>`, how many `<details>` it
    is in, a summary not counting as inside its own, whether it is a summary). What a person
    cannot be asked in is left out."""

    def __init__(self, budget: Budget) -> None:
        super().__init__(meter=budget)
        self.blocks: list[tuple[int, int, bool, bool, str]] = []
        self.folds: list[tuple[bool, int, bool]] = []
        self._dd, self._details, self._summary = False, 0, False
        self._skip: list[str] = []
        self._cells = self._level = 0
        self._words: list[str] = []
        self._size = 0
        self._line, self._link, self._blank = 1, False, True

    def flush(self) -> None:
        text = _one_line("".join(self._words))
        if text or self._link:
            self.blocks.append(
                (self._line, self._level, self._cells > 0, self._link, text)
            )
            self.folds.append((self._dd, self._details - self._summary, self._summary))
        self._words, self._size = [], 0
        self._link, self._blank = False, True

    def handle_starttag(self, tag, attrs):
        if self._skip:
            if tag == self._skip[-1]:
                self._skip.append(tag)
            return
        if tag in _BLOCKS:
            self.flush()
        slot = any(k == "data-artifact-decision" for k, _ in attrs)
        if (tag in _SKIP or slot) and tag not in _VOID:
            self._skip.append(tag)
            return
        if tag in _CELLS:
            self._cells += 1
        if tag in ("dd", "dt"):
            self._dd = tag == "dd"
        self._details += tag == "details"
        self._summary = tag == "summary" or (self._summary and tag != "details")
        if len(tag) == 2 and tag[0] == "h" and tag[1] in "123456":
            self._level = int(tag[1])
        if tag == "a":
            href = next((v for k, v in attrs if k == "href"), "") or ""
            self._link = self._link or not href.startswith("#")

    def handle_endtag(self, tag):
        if self._skip:
            if tag == self._skip[-1]:
                self._skip.pop()
            return
        if tag in _BLOCKS:
            self.flush()
        if tag in _CELLS and self._cells:
            self._cells -= 1
        if tag in ("dd", "dl"):
            self._dd = False
        if tag == "details" and self._details:
            self._details -= 1
        if tag in ("summary", "details"):
            self._summary = False
        if len(tag) == 2 and tag[0] == "h" and tag[1] in "123456":
            self._level = 0

    def handle_data(self, data):
        if self._skip or self._size > _MAX_BLOCK:
            return
        if self._blank and data.strip():
            self._line, self._blank = self.getpos()[0], False
        self._words.append(data[:_MAX_BLOCK])
        self._size += len(data)


def _options(said: str) -> bool:
    """A question mark, and then `(a) ...` and `(b) ...` in the same block."""
    a = _A.search(said, said.index("?"))
    return a is not None and _B.search(said, a.end()) is not None


def _asked(text: str, under: bool, others: bool, plain: bool, owner: str) -> bool:
    """`under` a heading that says it is for the person, or in a part put to `others`; `plain`
    is running text, neither a heading nor a table's cell."""
    said = _QUOTED.sub(" ", text)
    if "?" not in said or _SAID.search(text):
        return False
    name = re.escape(owner)
    if owner and re.match(
        rf"\W*(?:(?:a |one )?question )?(?:(?:for|to) {name}\b[^?:]{{0,60}}[:,–—]|@?{name}\s*[:,–—])",
        said,
        re.IGNORECASE,
    ):
        return True
    if _NAMED.match(said) or (others and not under):
        return False
    if under:
        return True
    return plain and bool(_ASKS.search(said) or _options(said))


def find(body: str) -> list[tuple[int, str]]:
    """The questions put to the person that are only text, as (line, the text), in page order.
    A page that cannot be read has none."""
    budget = Budget()
    reader = _Reader(budget)
    try:
        reader.feed(body)
        reader.close()
        reader.flush()
        return _put(reader.blocks, reader.folds, budget)
    except TooComplex:
        return []


_ANSWER = re.compile(r"\W*(?:the |my |our )?answer", re.IGNORECASE)


def _answers(
    text: str, asked: tuple[bool, int, bool], here: tuple[bool, int, bool]
) -> bool:
    """Whether `text`, the block after a question, is its answer: it stands in a `<dd>` or a
    `<details>` the question is not in, and neither asks on nor lists the options."""
    into = (here[0] and not asked[0]) or here[1] > asked[1]
    return into and "?" not in text and not (_A.search(text) and _B.search(text))


def _put(
    blocks: list[tuple[int, int, bool, bool, str]],
    folds: list[tuple[bool, int, bool]],
    budget: Budget,
) -> list[tuple[int, str]]:
    owner = settings.owner_name()
    if owner == "the owner":
        owner = ""  # no name was set: nothing on a page is called that
    says = re.compile(
        "|".join(_HEADINGS).replace("OWNER", re.escape(owner) if owner else "you"),
        re.IGNORECASE,
    )
    out: list[tuple[int, str]] = []
    # The level of the heading that puts what follows to the person, or to somebody else, while
    # its section lasts; a line that does the same (a bold `Your decisions`) lasts to any heading.
    under = others = 0
    for i, (line, level, in_table, link, text) in enumerate(blocks):
        budget.check()
        if level:
            under = 0 if level <= under else under
            others = 0 if level <= others else others
        short = level or (len(text) <= 60 and "?" not in text and not in_table)
        if short and not link:
            if says.search(text):
                under, others = under or level or 7, 0
                continue
            if _OTHERS.search(text) and (level or text.endswith(":")):
                others, under = level or 7, 0
                continue
        plain = not in_table and not level
        if link or not _asked(text, bool(under), bool(others), plain, owner):
            continue
        # Its way to answer may stand right after it, as in a row with a link at its end.
        after = blocks[i + 1] if i + 1 < len(blocks) else None
        if after and after[3] and not after[1]:
            continue
        # Or its answer does: the `<dd>` of its `<dt>`, the inside of a `<details>`.
        # A fold after it is one only if its line says so: it may as well hold the background.
        opens = after and folds[i + 1][2] and _ANSWER.match(after[4])
        j = i + 2 if opens else i + 1
        if j < len(blocks) and _answers(blocks[j][4], folds[i], folds[j]):
            continue
        out.append((line, text))
    return out


_WORD = re.compile(r"\w{3,}")
# `Security: ...`, `Homelab and security: ...`. A capital alone names nobody (`Backups: shall we
# ...?`), so it counts only with the name of an agent here, or with the hint's own example.
_LABEL = re.compile(r"^\W*([\w-]+(?:(?:, | and )[\w-]+){0,3}):\s")


def _to_agent(text: str, agents: set[str]) -> bool:
    label = _LABEL.match(text)
    names = set(re.split(r", | and ", label[1].lower())) if label else set()
    return bool(names & agents) and settings.owner_name().lower() not in names


def _known(text: str, asked: list[set[str]]) -> bool:
    """Whether a question the person can press says this already, in much the same words."""
    words = set(_WORD.findall(text.lower()))
    return any(q and len(words & q) >= 0.6 * len(q) for q in asked)


def warnings(
    db: Database, artifact_id: str, found: list[tuple[int, str]]
) -> list[dict]:
    """At most one warning, in the shape the other publish checks answer: where the first such
    question stands, and what makes it one that can be answered. `found` is `find`'s."""
    if not found:
        return []
    with db.connect() as conn:
        row = conn.execute(
            "select agent from artifact where id = %s", (artifact_id,)
        ).fetchone()
        rows = conn.execute(
            "select question from decision where artifact_id = %s", (artifact_id,)
        ).fetchall()
        agents = {
            name.lower()
            for (name,) in conn.execute("select distinct agent from agent_key")
        }
    agents.add("security")
    if row is None:
        return []
    texts = [r[0] for r in rows]
    office = hubpage.office_of(row[0])
    if office is not None:
        texts += [c.question for c in readside.page_copies(db, artifact_id)]
    asked = [set(_WORD.findall(_one_line(t).lower())) for t in texts]
    lines = [
        line
        for line, text in found
        if not (_known(text, asked) or _to_agent(text, agents))
    ]
    if not lines:
        return []
    name, they = settings.owner_name(), settings.current().owner_pronoun
    more = ""
    if len(lines) > 1:
        shown = ", ".join(str(n) for n in lines[1:_MAX_LINES])
        left = len(lines) - _MAX_LINES
        more = f" (also line {shown}{f' and {left} more' if left > 0 else ''})"
    how = (
        f"Ask it with the hub's ask and name this page: page {artifact_id}, place <element id "
        "or heading>. It then stands right there and in your Slack thread, and one answer "
        "closes both."
        if office is not None
        else f'Ask it with `ream ask {artifact_id} --question "..." --option a="..." --option b="..."` and '
        'put <div data-artifact-decision="ID"></div> where it belongs.'
    )
    return [
        {
            "shape": SHAPE,
            "line": lines[0],
            "hint": (
                f"this puts a question to {name} that is only text{more}: {they} can read it "
                f"and cannot answer it here, and you never hear. {how} Is it for somebody "
                'else? Say so in front ("security: ...?") and this warning goes.'
            ),
        }
    ]
