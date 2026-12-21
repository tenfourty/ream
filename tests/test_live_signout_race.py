"""Live pages slice 2: a sign-out leaves no pass or view token behind, whatever was in flight; the
renewal route is limited; the runtime marker and the person id are given only where they belong."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from ream import frame_pass, owner, signin, store, viewlimits, viewtoken
from ream.app import create_gallery_app
from ream.content import create_content_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>hi</body></html>"
RULES = {"rules": [{"path": "", "read": "view", "write": "admin"}]}
SAME = {"origin": store.gallery_origin(), "sec-fetch-site": "same-origin"}
FRAMED = {"sec-fetch-dest": "iframe"}


@pytest.fixture(autouse=True)
def _fresh_limits():
    viewlimits.reset()
    yield
    viewlimits.reset()


@pytest.fixture(autouse=True)
def _owner_row(db):
    owner.check(db, "jeremy")  # the person row a deployment always has


@pytest.fixture()
def page(db):
    return store.publish(db, "seat", "t", PAGE, db_rules=RULES, agents_can_read=False)


class _Req:
    def __init__(self, token):
        self.cookies = {signin.SESSION_COOKIE: token}


def count(db, table):
    with db.connect() as conn:
        return conn.execute(f"select count(*) from {table}").fetchone()[0]  # noqa: S608


def test_sign_out_between_spend_and_mint_leaves_no_token(db, page):
    session = signin.open_session(db, "jeremy", datetime.now(UTC))
    token = frame_pass.mint(db, page.id, person="jeremy")
    spent = frame_pass.spend(db, token, page.id)
    assert spent is not None
    signin.sign_out(db, _Req(session))  # lands after the spend
    assert viewtoken.mint_from_pass(db, spent) is None
    assert count(db, "view_token") == 0


def test_sign_out_between_spend_and_mint_through_the_content_app(db, page, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    session = signin.open_session(db, "jeremy", datetime.now(UTC))
    real = frame_pass.spend

    def spend_then_sign_out(*a, **k):
        got = real(*a, **k)
        signin.sign_out(db, _Req(session))
        return got

    monkeypatch.setattr(frame_pass, "spend", spend_then_sign_out)
    c = TestClient(create_content_app(db))
    c.headers.update({"host": f"{page.id}.tenfourty.com"})
    html = c.get(
        f"/p/{frame_pass.mint(db, page.id, person='jeremy')}/", headers=FRAMED
    ).text
    assert count(db, "view_token") == 0
    assert '"t":' not in html


def test_sign_out_between_resolving_the_person_and_the_mint_stores_no_pass(db, page):
    session = signin.open_session(db, "jeremy", datetime.now(UTC))
    who = signin.session_person(db, session, datetime.now(UTC))
    assert who is not None and who.session
    signin.sign_out(db, _Req(session))
    with pytest.raises(frame_pass.SignedOut):
        frame_pass.mint(db, page.id, person=who.id, session=who.session)
    assert count(db, "frame_pass") == 0


def test_a_live_session_mints(db, page):
    session = signin.open_session(db, "jeremy", datetime.now(UTC))
    who = signin.session_person(db, session, datetime.now(UTC))
    assert frame_pass.mint(db, page.id, person=who.id, session=who.session)
    assert count(db, "frame_pass") == 1


def test_a_pass_minted_before_a_sign_out_cannot_be_spent_even_if_not_swept(db, page):
    token = frame_pass.mint(db, page.id, person="jeremy")
    with db.connect() as conn:
        conn.execute(
            "update person set signed_out_at = %s where id = %s",
            (datetime.now(UTC) + timedelta(seconds=1), "jeremy"),
        )
    assert frame_pass.spend(db, token, page.id) is None


def test_sign_out_after_the_session_expired_still_revokes(db, page):
    session = signin.open_session(db, "jeremy", datetime.now(UTC))
    token = frame_pass.mint(db, page.id, person="jeremy")
    spent = frame_pass.spend(db, token, page.id)
    minted = viewtoken.mint_from_pass(db, spent)
    assert minted is not None and viewtoken.check(db, minted.token, page.id)
    with db.connect() as conn:
        conn.execute(
            "update person_session set expires_at = %s",
            (datetime.now(UTC) - timedelta(hours=1),),
        )
    signin.sign_out(db, _Req(session))
    assert viewtoken.check(db, minted.token, page.id) is None


def test_the_view_pass_route_is_limited_per_person_and_page(db, page):
    web = TestClient(create_gallery_app(db))
    codes = [
        web.post(f"/a/{page.id}/view-pass", headers=SAME).status_code for _ in range(8)
    ]
    assert codes == [200] * viewlimits.PASSES_PER_MINUTE + [429, 429]
    assert count(db, "frame_pass") == viewlimits.PASSES_PER_MINUTE
    got = web.post(f"/a/{page.id}/view-pass", headers=SAME)
    assert int(got.headers["retry-after"]) >= 1


def test_the_view_pass_route_refuses_a_page_with_no_database(db):
    plain = store.publish(db, "seat", "p", PAGE, agents_can_read=False)
    web = TestClient(create_gallery_app(db))
    assert web.post(f"/a/{plain.id}/view-pass", headers=SAME).status_code == 404
    assert count(db, "frame_pass") == 0


def _frame_tag(html):
    found = re.search(r"<iframe id=\"artifact-frame\"[^>]*>", html)
    assert found
    return found.group(0)


def test_the_runtime_marker_is_on_the_live_frame_only(db, page):
    store.patch(db, "seat", page.id, PAGE.replace("hi", "hi two"), page.revision)
    web = TestClient(create_gallery_app(db))
    assert 'data-runtime="1"' in _frame_tag(web.get(f"/a/{page.id}").text)
    old = web.get(f"/a/{page.id}?version=1")
    assert old.status_code == 200 and "data-runtime" not in _frame_tag(old.text)
    marks = web.get(f"/a/{page.id}?marks=1")
    assert marks.status_code == 200 and "data-runtime" not in _frame_tag(marks.text)


def test_the_person_id_goes_only_to_a_page_with_a_database(db, page, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    plain = store.publish(db, "seat", "p", PAGE, agents_can_read=False)
    out = {}
    for name, target in (("db", page), ("plain", plain)):
        c = TestClient(create_content_app(db))
        c.headers.update({"host": f"{target.id}.tenfourty.com"})
        out[name] = c.get(
            f"/p/{frame_pass.mint(db, target.id, person='jeremy')}/", headers=FRAMED
        ).text
    assert '"user":{"id":"jeremy"' in out["db"].replace(" ", "")
    assert '"user":' not in out["plain"].replace(" ", "")


def test_a_pass_minted_just_before_the_session_ends_is_refused(db, page, monkeypatch):
    """The deep review's interleaving: a mint that finds the session still live, then the sign-out.
    The sign-out time is written after the session's delete, so it is never earlier than that pass."""
    session = signin.open_session(db, "jeremy", datetime.now(UTC))
    minted = []
    real_end = signin.end_session

    def mint_then_end(db_, token):
        minted.append(
            frame_pass.mint(
                db_, page.id, person="jeremy", session=signin._hash(session)
            )
        )
        real_end(db_, token)

    monkeypatch.setattr(signin, "end_session", mint_then_end)
    signin.sign_out(db, _Req(session))
    assert minted and minted[0]
    spent = frame_pass.spend(db, minted[0], page.id)
    assert spent is None or viewtoken.mint_from_pass(db, spent) is None
    assert count(db, "view_token") == 0
