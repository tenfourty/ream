"""A reader's choice of light or dark for pages (runcove-5t3oj.159).

Per person, in `human_pref`; set by a gallery form; carried to the frame by the pass the gallery
mints (no cookie on the content origin); written into the page as `data-theme` on its root; and
honoured by the shared floor and the install's theme. Auto, the default, changes nothing."""

import re

import pytest
from fastapi.testclient import TestClient

from ream import frame_pass, keys, pagetheme, sharedcss, store, templates, theme
from ream.app import create_gallery_app
from ream.content import create_content_app

PAGE = "<!doctype html><html><head><title>Board</title></head><body>hi</body></html>"
FRAMED = {"sec-fetch-dest": "iframe"}
SAME_ORIGIN = {"sec-fetch-site": "same-origin"}
ATTR = 'document.documentElement.setAttribute("data-theme","dark")'


@pytest.fixture()
def published(db):
    keys.mint(db, agent="ops-seat")
    return store.publish(db, "ops-seat", "Board", PAGE)


@pytest.fixture()
def content(db, published, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    c = TestClient(create_content_app(db))
    c.headers.update({"host": f"{published.id}.tenfourty.com"})
    return c


@pytest.fixture()
def gallery(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return TestClient(create_gallery_app(db=db))


def _pref(db, person="jeremy"):
    with db.connect() as conn:
        return conn.execute(
            "select value from human_pref where person = %s and key = 'page_theme'",
            (person,),
        ).fetchone()


def _frame(db, content, page, person):
    token = frame_pass.mint(db, page.id, person=person)
    return content.get(f"/p/{token}/", headers=FRAMED).text


def test_the_default_is_auto_and_adds_nothing_to_a_page(db, content, published):
    with db.connect() as conn:
        assert pagetheme.get(conn, "jeremy") == "auto"
        assert pagetheme.get(conn, None) == "auto"
    assert "data-theme" not in _frame(db, content, published, "jeremy")
    assert "data-theme" not in _frame(db, content, published, None)


def test_the_choice_is_per_person(db, content, published):
    with db.connect() as conn:
        pagetheme.put(conn, "jeremy", "dark")
        pagetheme.put(conn, "ann", "light")
    assert ATTR in _frame(db, content, published, "jeremy")
    assert 'setAttribute("data-theme","light")' in _frame(db, content, published, "ann")
    assert "data-theme" not in _frame(db, content, published, "bob")


def test_auto_removes_the_row(db):
    with db.connect() as conn:
        pagetheme.put(conn, "jeremy", "dark")
        pagetheme.put(conn, "jeremy", "auto")
    assert _pref(db) is None


def test_a_bad_value_is_refused_and_a_bad_stored_one_reads_as_auto(db):
    with db.connect() as conn:
        with pytest.raises(ValueError):
            pagetheme.put(conn, "jeremy", "sepia")
        conn.execute(
            "insert into human_pref (person, key, value) values ('jeremy','page_theme','sepia')"
        )
        assert pagetheme.get(conn, "jeremy") == "auto"


def test_an_inert_snapshot_gets_no_theme_script(db, content, published):
    """An older version and the changes view are inert: no theme script, whatever was chosen."""
    with db.connect() as conn:
        pagetheme.put(conn, "jeremy", "dark")
    token = frame_pass.mint(db, published.id, 1, person="jeremy")
    assert "data-theme" not in content.get(f"/p/{token}/", headers=FRAMED).text
    token = frame_pass.mint(db, published.id, 1, changes_from=1, person="jeremy")
    assert "data-theme" not in content.get(f"/p/{token}/", headers=FRAMED).text


def test_the_shim_comes_before_the_pages_own_script(db, content, published):
    with db.connect() as conn:
        pagetheme.put(conn, "jeremy", "dark")
    html = _frame(db, content, published, "jeremy")
    assert html.index(ATTR) < html.index("<title>")


def test_the_route_sets_it_for_the_person_and_cycles(db, gallery):
    for choice in ("dark", "light", "auto"):
        r = gallery.post(
            "/page-theme",
            data={"choice": choice},
            headers=SAME_ORIGIN,
            follow_redirects=False,
        )
        assert r.status_code == 303 and r.headers["location"] == "/"
        row = _pref(db)
        assert (row[0] if row else "auto") == choice


def test_the_route_refuses_a_bad_choice_and_a_cross_site_post(gallery):
    assert (
        gallery.post(
            "/page-theme", data={"choice": "red"}, headers=SAME_ORIGIN
        ).status_code
        == 422
    )
    assert gallery.post("/page-theme", data={"choice": "dark"}).status_code in (
        400,
        403,
    )


def test_the_route_returns_to_the_page(gallery):
    r = gallery.post(
        "/page-theme",
        data={"choice": "dark", "page": "abc123"},
        headers=SAME_ORIGIN,
        follow_redirects=False,
    )
    assert r.headers["location"] == "/a/abc123"


def test_the_page_menu_has_one_row_that_posts_the_next_choice(db, gallery, published):
    def row():
        html = gallery.get(f"/a/{published.id}").text
        return re.search(
            r'<form method="post" action="/page-theme">.*?</form>', html, re.DOTALL
        ).group(0)

    assert 'name="choice" value="light"' in row()
    gallery.post("/page-theme", data={"choice": "light"}, headers=SAME_ORIGIN)
    assert 'name="choice" value="dark"' in row()
    gallery.post("/page-theme", data={"choice": "dark"}, headers=SAME_ORIGIN)
    assert 'name="choice" value="auto"' in row()
    assert f'name="page" value="{published.id}"' in row()


# --- the stylesheets -------------------------------------------------------------------


def _raw():
    return sharedcss.CURRENT_FILE.read_text(encoding="utf-8")


def test_the_sheet_and_its_floor_honour_the_choice():
    raw = _raw()
    floor = sharedcss.floor(raw)
    for text in (raw, floor):
        assert (
            "@media (prefers-color-scheme:dark){\n    :root:not([data-theme=light]){"
            in text
        )
        assert ":root[data-theme=dark]{" in text
    # the two dark blocks carry the same values
    media = floor.split(":root:not([data-theme=light]){", 1)[1].split("\n    }\n", 1)[0]
    chosen = floor.split(":root[data-theme=dark]{", 1)[1].split("\n  }\n", 1)[0]
    norm = lambda s: [ln.strip() for ln in s.splitlines() if ln.strip()]
    assert norm(media) == norm(chosen)


def test_every_template_carries_the_choice_inline():
    for name in templates.names():
        assert ":root[data-theme=dark]{" in templates.raw(name), name


def test_a_theme_follows_the_same_selectors_so_it_wins_in_both_places():
    t = theme.parse(
        b'schema = 1\nname = "t"\n[light]\naccent = "#0a5cc2"\n[dark]\naccent = "#7fb2f5"\n'
    )
    css = t.css()
    assert ":root:not([data-theme=light]){" in css and ":root[data-theme=dark]{" in css
    assert css.count("#7fb2f5") == 2
