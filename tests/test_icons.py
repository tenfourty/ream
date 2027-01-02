"""A page saved to a phone's home screen has an icon of its own (`ream.icons`): which icon, what
the page's own address and its manifest carry, and that nobody who may not read the page learns
anything from either. A real browser draws one in `tests/test_browser_session_cookie.py`."""

import base64
import hashlib
import html
import json
import re
import threading
import time
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from test_comment_images import png
from test_datasets import mcp_client, tool  # noqa: F401 -- mcp_client is a fixture
from test_gallery_sign_in import provider, sign_in, web  # noqa: F401 -- fixtures

from ream import client as cli
from ream import db as dbmod
from ream import frame_pass, icons, keys, people, renderwire, store, thumbs
from ream.app import create_content_app, create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>hello</body></html>"
ASTRONAUT = "\U0001f469\U0001f3fd\u200d\U0001f680"
SPROUT = "\U0001f331"
PICTURE = png(200, 200)
SHA = hashlib.sha256(PICTURE).hexdigest()


def b64(data):
    return base64.b64encode(data).decode()


@pytest.fixture(autouse=True)
def drawn(monkeypatch):
    """A renderer that draws everything; the looks asked for, in order."""
    asked = []

    def render(markup, width, height):
        drawn = re.search(
            r'<span>(.*?)</span>|src="data:image/png;base64,(.*?)"', markup
        )
        asked.append((drawn[1] or drawn[2], width, height))
        return b"PNG %d" % width, []

    monkeypatch.setattr(thumbs, "render_report", render)
    for kept in (icons._failed, icons._waiting, icons._tries, icons._later):
        kept.clear()
    return asked


@pytest.fixture()
def gallery(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return TestClient(create_gallery_app(db=db))


@pytest.fixture()
def auth(db):
    return {"Authorization": f"Bearer {keys.mint(db, agent='seat')[0]}"}


def _stored(db, page_id):
    with db.connect() as conn:
        return tuple(
            conn.execute(
                "select icon, icon_colour from artifact where id = %s", (page_id,)
            ).fetchone()
        )


def _draw(db, page_id):
    with db.connect() as conn:
        row = conn.execute(
            "select title, icon, icon_colour from artifact where id = %s", (page_id,)
        ).fetchone()
        sha = conn.execute(
            "select sha256 from icon_picture where artifact_id = %s", (page_id,)
        ).fetchone()
    icons.draw(db, icons.looks(page_id, *row, *(sha or ())))


# --- which icon -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "first"),
    [
        ("Budget", "B"),
        ("budget", "B"),
        ("2027 plan", "2"),
        ('"Quoted"', "Q"),
        ("<b>x</b>", "B"),
        ("e\u0301lan", "\u00c9"),
        ("\u00dfharp", "\u00df"),  # its capital is two letters
        ("\u0645\u064a\u0632\u0627\u0646\u064a\u0629", "\u0645"),
        (f"{SPROUT} Garden", SPROUT),
        (f"{ASTRONAUT} Crew", ASTRONAUT),
        ("?!", icons.BLANK),
        ("", icons.BLANK),
    ],
)
def test_without_a_choice_the_icon_comes_from_the_title(title, first):
    assert icons.looks("p", title, None, None)[0][0] == first


def test_the_colour_follows_the_page_and_not_its_title():
    one = icons.looks("p1", "A", None, None)
    assert one[0][1] == icons.looks("p1", "B", "", "")[0][1]
    assert len({icons.looks(f"p{i}", "A", None, None)[0][1] for i in range(99)}) == 8


def test_a_choice_wins_and_the_letter_stands_behind_it():
    assert icons.looks("p", "Budget", SPROUT, "#102030") == (
        (SPROUT, "#102030"),
        ("B", "#102030"),
        (icons.BLANK, "#102030"),
    )


def test_every_icon_can_be_read_on_its_colour():
    for colour in icons.COLOURS:
        assert icons.contrast("#ffffff", colour) >= 4.5, colour
    for colour, ink in (("#ffd400", "#000000"), ("#102030", "#ffffff")):
        assert f"color:{ink}" in icons._html(("B", colour))


@pytest.mark.parametrize(
    "emoji",
    [SPROUT, ASTRONAUT, "\U0001f1e9\U0001f1ea", "1\ufe0f\u20e3", "\u2764\ufe0f"],
)
def test_one_emoji_is_taken(emoji):
    assert icons.clean_icon(f" {emoji} ") == emoji


@pytest.mark.parametrize("bad", ["B", SPROUT * 2, f"{SPROUT}x", "<b>", "\u200d", "1"])
def test_anything_else_is_no_icon(bad):
    with pytest.raises(ValueError):
        icons.clean_icon(bad)


@pytest.mark.parametrize("bad", ["red", "#fff", "#12345g", "#123456;x"])
def test_a_colour_is_six_hex_digits(bad):
    with pytest.raises(ValueError):
        icons.clean_colour(bad)


# --- choosing one -----------------------------------------------------------------------------


def test_an_agent_chooses_over_http_and_an_update_keeps_it(gallery, db, auth):
    made = gallery.post(
        "/api/v1/pages",
        json={"title": "T", "body": PAGE, "icon": SPROUT, "icon_colour": "#AABBCC"},
        headers=auth,
    ).json()
    assert _stored(db, made["id"]) == (SPROUT, "#aabbcc")

    def patch(**fields):
        now = gallery.get(f"/api/v1/pages/{made['id']}", headers=auth).json()
        got = gallery.patch(
            f"/api/v1/pages/{made['id']}",
            json={"expected_revision": now["revision"], **fields},
            headers=auth,
        )
        assert got.status_code == 200, got.text

    patch(body=PAGE + "<!-- 2 -->", title="Other")
    patch(edits=[{"old_str": "hello", "new_str": "bye"}])
    assert _stored(db, made["id"]) == (SPROUT, "#aabbcc")
    same = PAGE.replace("hello", "bye") + "<!-- 2 -->"
    patch(body=same, icon=ASTRONAUT)  # an unchanged page still takes it
    assert _stored(db, made["id"]) == (ASTRONAUT, "#aabbcc")
    patch(edits=[{"old_str": "bye", "new_str": "hi"}], icon="", icon_colour="")
    assert _stored(db, made["id"]) == ("", "")


@pytest.mark.parametrize("field", [{"icon": "AB"}, {"icon_colour": "red"}])
def test_a_bad_choice_is_refused_and_stores_nothing(gallery, db, auth, field):
    got = gallery.post(
        "/api/v1/pages", json={"title": "T", "body": PAGE, **field}, headers=auth
    )
    assert got.status_code == 422 and next(iter(field)) in got.text
    assert store.list_for_agent(db, "seat") == []


def test_an_agent_chooses_over_mcp(db, mcp_client):
    key = keys.mint(db, agent="seat")[0]
    new = {"title": "T", "body": PAGE, "comments": "on"}
    error, page = tool(mcp_client, key, "publish_page", **new, icon=SPROUT)
    assert not error and _stored(db, page["id"]) == (SPROUT, None)
    edit = {"edits": [{"old_str": "hello", "new_str": "x"}], "icon_colour": "#112233"}
    error, _ = tool(mcp_client, key, "update_page", page_id=page["id"], **edit)
    assert not error and _stored(db, page["id"]) == (SPROUT, "#112233")
    error, said = tool(mcp_client, key, "publish_page", **new, icon="no")
    assert error and "icon is one emoji" in said


def test_the_command_line_sends_what_was_given_and_only_that(monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr(cli, "_resolve_key", lambda args: "k")
    monkeypatch.setattr(cli, "maybe_rotate", lambda args, key: key)
    monkeypatch.setattr(cli, "_report_render", lambda *a: None)

    def request(method, url, key, payload):
        sent.append((method, payload))
        return {"id": "p", "revision": "r", "version": 1, "unchanged": True}

    monkeypatch.setattr(cli, "_request", request)
    page = tmp_path / "p.html"
    page.write_text(PAGE)
    new = [str(page), "--title", "T", "--comments", "on"]
    cli.main([*new, "--icon", SPROUT, "--icon-colour", "#112233"])
    cli.main([*new])
    cli.main([str(page), "--update", "p", "--icon", ""])
    posts = [p for m, p in sent if m != "GET"]
    assert (posts[0]["icon"], posts[0]["icon_colour"]) == (SPROUT, "#112233")
    assert "icon" not in posts[1] and "icon_colour" not in posts[1]
    assert posts[2]["icon"] == "" and "icon_colour" not in posts[2]
    assert cli.main(["--icon", SPROUT]) == 2  # no page


def test_the_command_line_sends_a_picture_and_an_icon_alone(monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr(cli, "_resolve_key", lambda args: "k")
    monkeypatch.setattr(cli, "maybe_rotate", lambda args, key: key)
    monkeypatch.setattr(cli, "_report_render", lambda *a: None)

    def request(method, url, key, payload):
        sent.append((method, url.rsplit("/pages", 1)[1], payload))
        return {"id": "p", "revision": "r", "version": 1, "unchanged": True}

    monkeypatch.setattr(cli, "_request", request)
    page, picture = tmp_path / "p.html", tmp_path / "logo.png"
    page.write_text(PAGE)
    picture.write_bytes(PICTURE)
    new = [str(page), "--title", "T", "--comments", "on"]
    assert cli.main([*new, "--icon-picture", str(picture)]) == 0
    assert sent.pop()[2]["icon_picture"] == b64(PICTURE)
    alone = ["--update", "p", "--icon-picture"]
    assert cli.main([*alone, str(picture)]) == 0
    assert cli.main([*alone, ""]) == 0
    assert sent == [
        ("POST", "/p/icon", {"icon_picture": b64(PICTURE)}),
        ("POST", "/p/icon", {"icon_picture": ""}),
    ]
    assert cli.main([*alone, str(tmp_path / "none.png")]) == 2
    (tmp_path / "empty.png").touch()
    assert cli.main([*alone, str(tmp_path / "empty.png")]) == 2
    assert cli.main([*alone, str(picture), "--comments", "on"]) == 2
    assert len(sent) == 2


NOT_WITH_AN_ICON_ALONE = [
    ("--title", "T"),
    ("--title", ""),
    ("--list",),
    ("--folder", "plans"),
    ("--move", "q"),
    ("--folder-title", "Plans"),
    ("--rename-folder", "plans"),
    ("--archive-folder", "plans"),
    ("--unarchive-folder", "plans"),
    ("--confirm",),
    ("--no-folder",),
    ("--folders",),
    ("--all",),
    ("--check", "p.html"),
    ("--preview", "p.png"),
    ("--width", "500"),
    ("--archive", "q"),
    ("--unarchive", "q"),
    ("--rename", "q"),
    ("--touch", "q"),
    ("--status", "ok"),
    ("--refresh-every", "30m"),
    ("--no-refresh",),
    ("--comments", "on"),
    ("--pin", "q"),
    ("--unpin", "q"),
    ("--duplicate", "q"),
    ("--delete", "q"),
    ("--restore", "q"),
    ("--deleted",),
    ("--give", "q"),
    ("--to", "other"),
    ("--closed-to-agents",),
    ("--readers", "other"),
    ("--db", "{}"),
    ("--close-to-agents", "q"),
    ("--open-to-agents", "q"),
    ("--versions", "q"),
    ("--changes", "q"),
    ("--from", "1"),
    ("--changes-to", "2"),
    ("--at-version", "1"),
    ("--matches", "q"),
    ("--fetch", "q"),
    ("--section", "s"),
    ("--replace", "s.html"),
    ("--append", "s.html"),
    ("--prepend", "s.html"),
    ("--remove",),
    ("--if-revision", "1"),
    ("--if-section", "abc"),
    ("--notify",),
    ("--note", "why"),
    ("--answers", "c1"),
]


@pytest.fixture()
def calls(monkeypatch):
    """Every call the command line makes, the one for a new key included."""
    made = []

    def call(name, answer):
        return lambda *args, **kwargs: made.append((name, *args)) or answer

    monkeypatch.setattr(cli, "_resolve_key", lambda args: "k")
    monkeypatch.setattr(cli, "maybe_rotate", call("rotate", "k"))
    monkeypatch.setattr(cli, "_request", call("request", {"id": "p"}))
    return made


@pytest.mark.parametrize("option", NOT_WITH_AN_ICON_ALONE, ids=" ".join)
def test_an_icon_alone_refuses_an_option_it_would_not_send(calls, capsys, option):
    assert cli.main(["--update", "p", "--icon", SPROUT, *option]) == 2
    said = capsys.readouterr().err
    assert f"does not go with {option[0]};" in said and "no FILE" in said
    assert calls == []


def test_an_icon_alone_takes_only_what_says_who_is_asking(calls):
    who = {"--session": "s", "--key-file": "k", "--key-fd": "3"}
    given = [word for pair in who.items() for word in pair]
    assert cli.main(["--update", "p", "--icon-colour", "#112233", *given]) == 0
    assert [call[0] for call in calls] == ["rotate", "request"]
    known = {
        a.option_strings[0] for a in cli.build_parser()._actions if a.dest != "file"
    }
    icon = {"--update", "--icon", "--icon-colour", "--icon-picture"}
    refused = {option[0] for option in NOT_WITH_AN_ICON_ALONE}
    assert known - {"-h", "--version"} - icon - set(who) == refused


# --- a picture --------------------------------------------------------------------------------


def _picture(db, page_id):
    with db.connect() as conn:
        row = conn.execute(
            "select sha256, png from icon_picture where artifact_id = %s", (page_id,)
        ).fetchone()
    return row and (row[0], bytes(row[1]))


@pytest.mark.parametrize("side", [180, 1024])
def test_a_square_png_is_taken(side):
    assert icons.clean_picture(b64(png(side, side))) == png(side, side)
    assert icons.clean_picture("") == b""


@pytest.mark.parametrize(
    ("bad", "why"),
    [
        ("https://example.com/logo.png", "a PNG in base64"),
        (b64(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"), "not one"),
        (b64(b"\xff\xd8\xff\xe0" + bytes(40)), "not one"),
        (b64(png(200, 201)), "this one is 200 x 201"),
        (b64(png(179, 179)), "180 to 1024 pixels"),
        (b64(png(1025, 1025)), "180 to 1024 pixels"),
        (b64(PICTURE[:-12]), "broken PNG"),
        (b64(png(200, 200, idat=bytes(300 * 1024))), "at most 300 KB"),
    ],
)
def test_any_other_picture_is_refused_in_words_and_stores_nothing(
    gallery, db, auth, bad, why
):
    new = {"title": "T", "body": PAGE, "icon_picture": bad}
    got = gallery.post("/api/v1/pages", json=new, headers=auth)
    assert got.status_code == 422
    said = got.json()["detail"]
    assert said["field"] == "icon_picture" and why in said["detail"]
    assert store.list_for_agent(db, "seat") == []


def test_a_picture_is_kept_by_an_update_that_does_not_name_it(gallery, db, auth):
    new = {"title": "T", "body": PAGE, "icon": SPROUT, "icon_picture": b64(PICTURE)}
    page = gallery.post("/api/v1/pages", json=new, headers=auth).json()["id"]
    assert _picture(db, page) == (SHA, PICTURE)

    def patch(**fields):
        now = gallery.get(f"/api/v1/pages/{page}", headers=auth).json()
        sent = {"expected_revision": now["revision"], **fields}
        got = gallery.patch(f"/api/v1/pages/{page}", json=sent, headers=auth)
        assert got.status_code == 200, got.text

    patch(body=PAGE)
    patch(body=PAGE + "<!-- 2 -->")
    patch(edits=[{"old_str": "hello", "new_str": "bye"}], icon_colour="#112233")
    assert _picture(db, page) == (SHA, PICTURE)
    other = png(300, 300)
    patch(edits=[{"old_str": "bye", "new_str": "hi"}], icon_picture=b64(other))
    assert _picture(db, page)[1] == other
    patch(body=PAGE, icon_picture="")
    assert _picture(db, page) is None and _stored(db, page) == (SPROUT, "#112233")


def test_the_icon_alone_can_be_set_by_the_pages_own_agent(gallery, db, auth):
    page = store.publish(db, "seat", "T", PAGE)
    where = f"/api/v1/pages/{page.id}/icon"
    got = gallery.post(where, json={"icon_picture": b64(PICTURE)}, headers=auth)
    assert got.status_code == 200 and _picture(db, page.id) == (SHA, PICTURE)
    assert gallery.post(where, json={"icon": SPROUT}, headers=auth).status_code == 200
    assert _picture(db, page.id) and _stored(db, page.id) == (SPROUT, None)
    assert store.get_body(db, "seat", page.id).version == 1
    other = {"Authorization": f"Bearer {keys.mint(db, agent='other')[0]}"}
    missing = "/api/v1/pages/nopage000000/icon"
    for path, who in ((where, other), (missing, auth)):
        got = gallery.post(path, json={"icon_picture": ""}, headers=who)
        assert got.status_code == 404 and got.json() == {"detail": "no such page"}
    assert _picture(db, page.id)
    assert gallery.post(where, json={"icon_picture": ""}, headers=auth).is_success
    assert _picture(db, page.id) is None


def test_the_letter_stands_in_until_the_picture_is_drawn(gallery, db, drawn):
    page = store.publish(db, "seat", "Budget", PAGE).id
    _draw(db, page)
    store.set_icon(db, page, None, None, PICTURE, agent="seat")
    before = icons.manifest(db, page)
    assert len(json.loads(before)["icons"]) == 2  # the letter's
    _draw(db, page)
    assert drawn[3:] == [(b64(PICTURE), s, s) for s in icons.SIZES]
    with db.connect() as conn:
        looks = {look for (look,) in conn.execute("select look from icon_image")}
    assert f"picture {SHA}" in looks and len(looks) == 2
    assert b64(PICTURE) not in gallery.get(f"/a/{page}").text + icons.manifest(db, page)


def test_a_picture_that_cannot_be_drawn_or_is_gone_gives_way(db, monkeypatch):
    def broken(markup, width, height):
        return b"PNG", ["line 1: Uncaught Error"] if "<img" in markup else []

    monkeypatch.setattr(thumbs, "render_report", broken)
    for picture in (PICTURE, None):
        icons._failed.clear()
        page = store.publish(db, "seat", "Budget", PAGE, icon_picture=picture).id
        wanted = icons.looks(page, "Budget", None, None, SHA)
        assert icons.draw(db, wanted) is True
        with db.connect() as conn:
            assert icons._stored(conn, wanted)[0] == 1
        store.set_deleted(db, page, True, agent="seat")


def _drawn_pictures(db):
    with db.connect() as conn:
        rows = conn.execute("select look from icon_image").fetchall()
    return {look for (look,) in rows if look.startswith("picture ")}


def _purge(db, page):
    store.set_deleted(db, page, True, agent="seat")
    assert store.purge_expired(db, window=timedelta(seconds=-1)) == [page]


WAYS_TO_LOSE_A_PICTURE = {
    "destroyed": lambda db, page: store.destroy(db, page, agent="seat"),
    "past the thirty days": _purge,
    "taken away": lambda db, page: store.set_icon(
        db, page, None, None, b"", agent="seat"
    ),
    "replaced": lambda db, page: store.set_icon(
        db, page, None, None, png(300, 300), agent="seat"
    ),
}


@pytest.mark.parametrize("way", WAYS_TO_LOSE_A_PICTURE)
def test_what_was_drawn_goes_with_the_last_page_that_has_the_picture(db, way):
    lose = WAYS_TO_LOSE_A_PICTURE[way]
    page = store.publish(db, "seat", "Budget", PAGE, icon_picture=PICTURE).id
    copy = store.duplicate(db, page, agent="seat")[0].id
    _draw(db, page)
    lose(db, page)
    assert _drawn_pictures(db) == {f"picture {SHA}"}  # the copy's
    lose(db, copy)
    assert _drawn_pictures(db) == set()


@pytest.mark.parametrize("way", WAYS_TO_LOSE_A_PICTURE)
def test_a_picture_lost_while_it_is_drawn_is_not_put_back(db, monkeypatch, way):
    page = store.publish(db, "seat", "Budget", PAGE, icon_picture=PICTURE).id

    def render(markup, width, height):
        if "<img" in markup and width == icons.SIZES[-1]:
            WAYS_TO_LOSE_A_PICTURE[way](db, page)
        return b"PNG", []

    monkeypatch.setattr(thumbs, "render_report", render)
    icons.draw(db, icons.looks(page, "Budget", None, None, SHA))
    assert _drawn_pictures(db) == set()


def test_two_pages_that_lose_one_picture_at_once_leave_nothing_drawn(db):
    page = store.publish(db, "seat", "Budget", PAGE, icon_picture=PICTURE).id
    copy = store.duplicate(db, page, agent="seat")[0].id
    _draw(db, page)
    other = threading.Thread(
        target=store.destroy, args=(db, copy), kwargs={"agent": None}
    )
    with db.connect() as conn, conn.transaction():
        store._write_icon(conn, page, None, None, b"")
        other.start()
        other.join(0.5)  # it waits: this page's picture is not gone yet
    other.join(60)
    assert not other.is_alive()
    assert _drawn_pictures(db) == set()


@pytest.mark.parametrize("emoji", [None, SPROUT])
def test_a_picture_with_no_answer_gives_way_and_is_tried_again(db, monkeypatch, emoji):
    asked, down = [], [True]

    def render(markup, width, height):
        picture = "<img" in markup
        asked.append(PICTURE if picture else re.search("<span>(.*?)<", markup)[1])
        if picture and down[0]:
            return None, None
        return b"PNG", ["no colour emoji"] if SPROUT in markup else []

    monkeypatch.setattr(thumbs, "render_report", render)
    page = store.publish(db, "seat", "Budget", PAGE, icon_picture=PICTURE).id
    wanted = icons.looks(page, "Budget", emoji, None, SHA)
    instead = [emoji] if emoji else []
    for _ in range(2):  # the second time is too soon to ask for the picture again
        assert icons.draw(db, wanted) is False
        assert asked == [PICTURE, *instead, "B", "B", "B"]
        with db.connect() as conn:
            assert icons._stored(conn, wanted)[0] == len(instead) + 1  # the letter
    down[0] = False
    monkeypatch.setattr(icons, "RETRY_SECONDS", 0.0)
    assert icons.draw(db, wanted) is True
    with db.connect() as conn:
        assert icons._stored(conn, wanted)[0] == 0


# --- drawing ----------------------------------------------------------------------------------


def test_an_icon_is_drawn_once_in_each_size(db, drawn):
    wanted = icons.looks("p", "Budget", None, None)
    icons.draw(db, wanted)
    icons.draw(db, wanted)
    assert drawn == [("B", s, s) for s in (180, 192, 512)]


def test_what_cannot_be_drawn_gives_way_and_is_not_tried_at_once_again(db, monkeypatch):
    tried = []

    def no_emoji(markup, width, height):
        tried.append(width)
        broken = SPROUT in markup
        return b"PNG", ["line 7: Uncaught Error: no colour emoji"] if broken else []

    monkeypatch.setattr(thumbs, "render_report", no_emoji)
    wanted = icons.looks("p", "Budget", SPROUT, None)
    icons.draw(db, wanted)
    icons.draw(db, wanted)
    assert len(tried) == 1 + 3
    with db.connect() as conn:
        assert icons._stored(conn, wanted)[0] == 1  # the letter


def test_a_renderer_of_its_own_takes_every_size():
    for size in icons.SIZES:
        got = renderwire.parse_request_query(f"w={size}&h={size}&check=1")
        assert got == (size, size, True)


@pytest.mark.parametrize("symbol", ["B", SPROUT])
def test_a_renderer_that_gave_no_answer_is_asked_for_the_same_look_again(
    db, monkeypatch, symbol
):
    asked, answers = [], [(None, None)]

    def render(markup, width, height):
        asked.append(re.search(r"<span>(.*?)</span>", markup)[1])
        return answers.pop() if answers else (b"PNG", [])

    monkeypatch.setattr(thumbs, "render_report", render)
    wanted = icons.looks("p", "Budget", symbol if symbol == SPROUT else None, None)
    assert icons.draw(db, wanted) is False
    assert icons.draw(db, wanted) is False  # too soon: not asked, and no other look
    assert asked == [symbol]
    with db.connect() as conn:
        assert icons._stored(conn, wanted) is None
    monkeypatch.setattr(icons, "RETRY_SECONDS", 0.0)
    assert icons.draw(db, wanted) is True
    assert asked == [symbol] * 4
    with db.connect() as conn:
        assert icons._stored(conn, wanted)[0] == 0


def test_what_was_not_drawn_is_forgotten_after_a_while(monkeypatch):
    icons._not_drawn("old", True)
    icons._not_drawn("new", True)
    assert set(icons._failed) == {"old", "new"}
    icons._failed["old"] = (time.monotonic() - icons.RETRY_SECONDS, True)
    icons._not_drawn("newer", False)
    assert set(icons._failed) == {"new", "newer"}


def _wait_for_the_drawing_thread():
    for thread in threading.enumerate():
        if thread.name == "page-icons":
            thread.join(60)
            assert not thread.is_alive()


@pytest.mark.parametrize("down", [3, 10**6])
def test_the_start_up_pass_asks_again_but_not_for_ever(db, monkeypatch, down):
    for title in ("One", "Two"):
        store.publish(db, "seat", title, PAGE)
    asked, threads = [], set()

    def render(markup, width, height):
        asked.append(width)
        threads.add(threading.current_thread())
        return (None, None) if len(asked) <= down else (b"PNG", [])

    monkeypatch.setattr(thumbs, "available", lambda: True)
    monkeypatch.setattr(thumbs, "render_report", render)
    monkeypatch.setattr(icons, "RETRY_SECONDS", 0.2)
    icons.draw_every_page(db)
    _wait_for_the_drawing_thread()
    assert len(threads) == 1 and not icons._working
    assert not (icons._waiting or icons._tries or icons._later)
    with db.connect() as conn:
        drawn = {look[0] for (look,) in conn.execute("select look from icon_image")}
    if down == 3:
        assert drawn == {"O", "T"} and len(asked) == 3 + 2 * 3
    else:
        assert not drawn and len(asked) == 2 * icons.START_TRIES


def test_with_no_thread_to_be_had_the_next_call_starts_one(db, monkeypatch):
    monkeypatch.setattr(thumbs, "available", lambda: True)
    start = threading.Thread.start

    def refuse(thread):
        raise RuntimeError("can't start new thread")

    wanted = icons.looks("p", "Budget", None, None)
    monkeypatch.setattr(threading.Thread, "start", refuse)
    icons.draw_in_background(db, wanted)
    assert not icons._working
    monkeypatch.setattr(threading.Thread, "start", start)
    icons.draw_in_background(db, wanted)
    _wait_for_the_drawing_thread()
    with db.connect() as conn:
        assert icons._stored(conn, wanted)[0] == 0


@pytest.mark.parametrize("broken", ["_stored", "draw_in_background"])
def test_an_icon_that_fails_never_fails_what_is_stored_or_read(
    gallery, db, auth, monkeypatch, caplog, broken
):
    def fail(*args):
        raise RuntimeError("icons are broken")

    monkeypatch.setattr(icons, broken, fail)

    def logged(got, status=200):
        assert got.status_code == status, got.text
        assert "icons are broken" in caplog.text
        caplog.clear()
        return got

    new = {"title": "T", "body": PAGE}
    page = logged(gallery.post("/api/v1/pages", json=new, headers=auth), 201).json()
    for change in (
        {"body": PAGE + "<!-- 2 -->"},
        {"edits": [{"old_str": "hello", "new_str": "bye"}]},
    ):
        now = gallery.get(f"/api/v1/pages/{page['id']}", headers=auth).json()
        sent = {"expected_revision": now["revision"], **change}
        logged(gallery.patch(f"/api/v1/pages/{page['id']}", json=sent, headers=auth))
    name = f"/api/v1/pages/{page['id']}/rename"
    logged(gallery.post(name, json={"title": "Other"}, headers=auth))
    form = {"data": {"title": "Third"}, "headers": {"sec-fetch-site": "same-origin"}}
    logged(gallery.post(f"/a/{page['id']}/rename", follow_redirects=False, **form), 303)
    assert "Third" in logged(gallery.get(f"/a/{page['id']}")).text


def test_every_page_from_before_gets_one(db, monkeypatch):
    for title in ("One", "Two"):
        store.publish(db, "seat", title, PAGE)
    asked = []
    monkeypatch.setattr(icons, "draw_in_background", lambda db, w: asked.append(w[0]))
    icons.draw_every_page(db)
    assert sorted(symbol for symbol, _ in asked) == ["O", "T"]


# --- what the page and its manifest carry -----------------------------------------------------


@pytest.mark.parametrize(
    "title",
    [
        "Budget 2027",
        "\"Quotes\" & 'more' </script><b>bold</b>",
        f"{SPROUT} Garden",
        "\u0645\u064a\u0632\u0627\u0646\u064a\u0629 2027",
        " ",
    ],
)
def test_a_page_can_be_saved_with_its_own_name_and_icon(gallery, db, title):
    page = store.publish(db, "seat", title, PAGE).id
    _draw(db, page)
    shown = gallery.get(f"/a/{page}")
    head = shown.text.split("<style>")[0]
    png = "data:image/png;base64," + base64.b64encode(b"PNG 180").decode()
    assert f'<link rel="apple-touch-icon" sizes="180x180" href="{png}">' in head
    assert head.count('rel="icon"') == 1 and "/favicon.svg" not in head
    name = " ".join(title.split()) or "Page"
    told = re.search(r'name="apple-mobile-web-app-title" content="([^"]*)"', head)[1]
    assert html.unescape(told) == name and "<" not in told
    link = f'<link rel="manifest" href="/a/{page}/manifest.json" crossorigin="use-credentials">'
    assert shown.text.count('rel="manifest"') == 1 and link in head
    policy = shown.headers["content-security-policy"]
    assert "manifest-src 'self'" in policy and "img-src 'self' data: " in policy

    got = gallery.get(f"/a/{page}/manifest.json")
    assert got.headers["content-type"].startswith("application/manifest+json")
    assert "no-store" in got.headers["cache-control"]
    said = got.json()
    assert said["name"] == said["short_name"] == name
    assert said["id"] == said["start_url"] == said["scope"] == f"/a/{page}"
    assert said["display"] == "standalone"
    assert [(i["sizes"], i["type"]) for i in said["icons"]] == [
        ("192x192", "image/png"),
        ("512x512", "image/png"),
    ]
    assert all(i["src"].startswith("data:image/png;base64,") for i in said["icons"])


def test_until_it_is_drawn_the_page_opens_as_ever_and_asks_for_it(
    gallery, db, monkeypatch
):
    page = store.publish(db, "seat", "Budget", PAGE).id
    asked = []
    monkeypatch.setattr(icons, "draw_in_background", lambda db, w: asked.append(w[0]))
    shown = gallery.get(f"/a/{page}").text
    assert "apple-touch-icon" not in shown and "/favicon.svg" in shown
    assert 'rel="manifest"' in shown
    assert gallery.get(f"/a/{page}/manifest.json").json()["icons"] == []
    assert [symbol for symbol, _ in asked] == ["B", "B"]


def test_the_page_in_the_frame_and_the_pages_about_it_have_no_manifest(db, gallery):
    page = store.publish(db, "seat", "Budget", PAGE).id
    framed = TestClient(create_content_app(db)).get(
        f"/p/{frame_pass.mint(db, page)}/",
        headers={"host": f"{page}.tenfourty.com", "sec-fetch-dest": "iframe"},
    )
    assert "hello" in framed.text and "manifest" not in framed.text
    for path in ("/", f"/a/{page}/history", f"/a/{page}/share"):
        assert 'rel="manifest"' not in gallery.get(path).text, path


# --- who may not read it ----------------------------------------------------------------------


def test_who_may_not_read_the_page_gets_the_answer_of_a_missing_one(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    page = store.publish(db, "seat", "Secret plan", PAGE, agents_can_read=False).id
    _draw(db, page)
    app = create_gallery_app(db=db)
    app.dependency_overrides[people.current] = lambda: people.Person(
        id="ann", name="Ann", is_owner=False
    )
    ann = TestClient(app)
    for path in ("", "/manifest.json"):
        closed = ann.get(f"/a/{page}{path}")
        missing = ann.get(f"/a/{'a' * 26}{path}")
        assert closed.status_code == missing.status_code == 404
        assert closed.content == missing.content


def test_a_deleted_page_has_no_manifest(gallery, db):
    page = store.publish(db, "seat", "Budget", PAGE).id
    store.set_deleted(db, page, True, agent="seat")
    assert gallery.get(f"/a/{page}/manifest.json").status_code == 404


def test_with_no_session_nothing_is_said_and_sign_in_returns_to_the_page(
    web,
    provider,
    db,
):
    page = store.publish(db, "seat", "Secret plan", PAGE).id
    asked = web.get(f"/a/{page}/manifest.json", headers={"sec-fetch-mode": "cors"})
    assert asked.status_code == 401 and asked.json() == {"detail": "sign in required"}
    # The app opens with cookies of its own: redirects in the same window, and back.
    first = web.get(f"/a/{page}")
    assert first.status_code == 303
    assert first.headers["location"] == f"/signin?next=%2Fa%2F{page}"
    back = sign_in(web, provider, next_=f"/a/{page}")
    assert back.status_code == 303 and back.headers["location"] == f"/a/{page}"
    assert "Secret plan" in web.get(f"/a/{page}").text
    assert json.loads(web.get(f"/a/{page}/manifest.json").text)["name"] == "Secret plan"


# --- a database from before -------------------------------------------------------------------


@pytest.mark.usefixtures("fresh_schema")
def test_a_database_from_before_keeps_its_pages_and_they_get_an_icon(db):
    page = store.publish(db, "seat", "Old", PAGE).id
    with db.connect() as conn:
        conn.execute("drop table icon_image")
        conn.execute("drop table icon_picture")
        conn.execute("alter table artifact drop column icon")
        conn.execute("alter table artifact drop column icon_colour")
        if db.sqlite:
            conn.execute("pragma user_version = 54")
    db.migrate()
    db.migrate()
    assert dbmod.SQLITE_SCHEMA_VERSION >= 56
    assert _stored(db, page) == (None, None)
    _draw(db, page)
    assert json.loads(icons.manifest(db, page))["icons"]
