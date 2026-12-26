"""All pages lists the newest conversations and leads to the older ones.

It read 500 comments, oldest first, so on a gallery with more than that the newest were
the ones left out, and nothing said so."""

import html
import re
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from ream import comments, store
from ream.app import create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body><p>x</p></body></html>"


def _say(db, page, body, root=None):
    return comments.add(
        db,
        artifact_id=page.id,
        author_kind="agent" if root else "human",
        author="seat" if root else "jeremy",
        body=body,
        thread_root=root.id if root else None,
        **({"agent": "seat"} if root else {}),
    )


@pytest.fixture
def web(db):
    return TestClient(create_gallery_app(db))


@pytest.fixture
def three(db):
    return [store.publish(db, "seat", f"Board {n}", PAGE) for n in "abc"]


def _words(panel):
    """The made-up comments in a panel; sets, as a failed look in the markup takes minutes to print."""
    return set(re.findall(r"word\d{3}(?=\.)", panel))


def _bodies(got):
    return [c.body for page in got for c in page.rows]


def test_more_than_five_hundred_comments_show_the_newest_first(db, three, web):
    """510 on three pages, walked through the links a reader has: each one once, newest first."""
    said = [_say(db, three[i % 3], f"word{i:03d}.") for i in range(510)]
    address = f"/a/{three[0].id}?comments=all"
    lots = []
    while address:
        text = web.get(address).text
        panel = text[text.index('<aside class="cpanel"') :]
        panel = panel[: panel.index("</aside>")]
        lots.append(_words(panel))
        link = re.search(r'<a href="([^"]*)" rel="next">Older ones</a>', panel)
        address = html.unescape(link[1]).split("#")[0] if link else None
        line = panel[panel.index('<p class="colder"') :].split("</p>")[0]
        assert ("These are the newest conversations." in line) == (len(lots) == 1)
        assert (">Newest</a>" in line) == (len(lots) > 1)
    assert "There are none before these." in line
    want = [f"word{i:03d}" for i in reversed(range(len(said)))]
    assert [len(lot) for lot in lots] == [200, 200, 110]
    assert lots == [set(want[:200]), set(want[200:400]), set(want[400:])]


def test_a_new_reply_brings_its_old_comment_along(db, three):
    old = _say(db, three[0], "the oldest")
    for n in range(4):
        _say(db, three[1], f"later {n}")
    _say(db, three[0], "a reply today", old)

    got = comments.across_pages(db, limit=2)

    assert [p.artifact_id for p in got] == [three[0].id, three[1].id]
    assert [c.body for c in got[0].rows] == ["the oldest", "a reply today"]
    assert [c.body for c in got[1].rows] == ["later 3"]
    rest = comments.across_pages(db, limit=2, older=got.older)
    assert _bodies(rest) == ["later 1", "later 2"]
    last = comments.across_pages(db, limit=2, older=rest.older)
    assert _bodies(last) == ["later 0"] and last.older == ""


def test_comments_of_the_same_moment_are_neither_lost_nor_shown_twice(db, three):
    made = {_say(db, three[0], f"n{n}").id for n in range(5)}
    with db.connect() as conn:
        conn.execute(
            "update comment set created_at = (select min(created_at) from comment)"
        )
    seen, older = [], ""
    while True:
        got = comments.across_pages(db, limit=2, older=older)
        seen += [c.id for page in got for c in page.rows]
        older = got.older
        if not older:
            break
    assert len(seen) == 5 and set(seen) == made


@pytest.mark.parametrize(
    "cursor",
    [
        "x",
        "|",
        "2026-01-01|a",
        "2026-01-01T00:00:00Z|",
        "2026-01-01T00:00:00Z|a\x00b",
        "2026-01-01T00:00:00Z|a b",
    ],
)
def test_an_address_that_was_cut_off_or_changed_shows_the_newest(
    db, three, web, cursor
):
    _say(db, three[0], "here it is")
    assert _bodies(comments.across_pages(db, older=cursor)) == ["here it is"]
    got = web.get(f"/a/{three[0].id}", params={"comments": "all", "older": cursor})
    assert got.status_code == 200 and "here it is" in got.text
    assert 'class="colder"' not in got.text


def test_the_panel_that_refreshes_itself_stays_at_the_older_ones(db, three, web):
    for n in range(202):
        _say(db, three[0], f"word{n:03d}.")
    page = three[0].id
    older = comments.across_pages(db, include_resolved=True).older
    for route in ("comments-live?", "live?csig=&"):
        got = web.get(f"/a/{page}/{route}comments=all&older={quote(older)}")
        panel = got.json()["panel"]
        assert _words(panel) == {"word000", "word001"}, route
        # The bar's number is all of this page's, not the two that are listed.
        assert 'data-open="202" data-you="0"' in panel[-3000:], route


def test_few_conversations_say_nothing_about_older_ones(db, three, web):
    _say(db, three[0], "one")
    text = web.get(f"/a/{three[0].id}?comments=all").text
    assert 'class="colder"' not in text
