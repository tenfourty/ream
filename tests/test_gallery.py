import contextlib
import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from ream import decisions, keys, store
from ream.app import create_gallery_app
from ream.content import create_content_app
from ream.db import in_list

XSS = '"><img src=x onerror=alert(1)>'

_PAGE = "<!doctype html><html><head></head><body>x</body></html>"

_OPTIONS = [{"letter": "a", "label": "yes"}, {"letter": "b", "label": "no"}]


def _publish_and_ask(db, question: str = "ship it?", options=None) -> tuple:
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    row = decisions.ask(
        db,
        agent="ops-seat",
        artifact_id=published.id,
        question=question,
        options=options or _OPTIONS,
    )
    return published, row


def test_the_list_escapes_a_hostile_title(db):
    store.publish(
        db, "ops-seat", XSS, "<!doctype html><html><head></head><body>x</body></html>"
    )
    page = (
        TestClient(create_gallery_app(db))
        .get("/", headers={"Remote-User": "jeremy"})
        .text
    )
    assert "<img src=x" not in page
    assert "&lt;img src=x" in page or "&#" in page


def test_the_detail_page_frames_the_content_origin_and_inlines_nothing(db):
    published = store.publish(
        db,
        "ops-seat",
        "Board",
        "<!doctype html><html><head></head><body>secret-body</body></html>",
    )
    page = (
        TestClient(create_gallery_app(db))
        .get(f"/a/{published.id}", headers={"Remote-User": "jeremy"})
        .text
    )
    # A fresh single-use pass, never the page's permanent token (homelab-ij8.101).
    assert re.search(
        rf'src="https://{published.id}\.[^/"]+/p/[A-Za-z0-9_-]{{43}}/"', page
    )
    assert store.read_token(db, published.id) not in page
    assert "secret-body" not in page


@pytest.mark.parametrize("which", ["list", "detail"])
def test_the_gallery_sets_its_own_strict_headers(db, which):
    """Both routes must carry the same strict header set -- `/a/{id}` is the one page that
    ever holds the capability token, so it is checked exactly as strictly as `/`, not on the
    strength of `/` alone."""
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    path = "/" if which == "list" else f"/a/{published.id}"
    response = TestClient(create_gallery_app(db)).get(
        path, headers={"Remote-User": "jeremy"}
    )
    csp = response.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp
    assert "frame-src https://*.tenfourty.com" in csp
    assert "frame-src https:;" not in csp
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cross-origin-opener-policy"] == "same-origin"


def test_an_unknown_artifact_gets_a_404_not_a_frame(db):
    """An unchecked id renders a frame pointing at an invented subdomain."""
    response = TestClient(create_gallery_app(db)).get(
        "/a/aaaaaaaaaaaaaaaaaaaaaaaaaa", headers={"Remote-User": "jeremy"}
    )
    assert response.status_code == 404
    assert "<iframe" not in response.text


# --- a chat app glued punctuation onto a page link (runcove-5t3oj.177) ------------------

_GONE = "aaaaaaaaaaaaaaaaaaaaaaaaaa"  # well formed, no such page
_HIM = {"Remote-User": "jeremy"}
_GLUED = [
    ("*", "%2A"),
    (")", "%29"),
    (".", "%2E"),
    (",", "%2C"),
    (";", "%3B"),
    (":", "%3A"),
    ("]", "%5D"),
    (">", "%3E"),
    ("'", "%27"),
    ('"', "%22"),
    ("\u2019", "%E2%80%99"),
    ("\u201d", "%E2%80%9D"),
    ("!", "%21"),
    ("?", "%3F"),
]


def _gallery(db) -> TestClient:
    return TestClient(create_gallery_app(db), follow_redirects=False)


# A raw `?` starts the query, so only its encoded form is a character of the path.
@pytest.mark.parametrize(
    "junk", [raw for raw, _ in _GLUED if raw != "?"] + [enc for _, enc in _GLUED]
)
@pytest.mark.parametrize("method", ["get", "head"])
def test_a_link_with_trailing_punctuation_redirects_to_the_clean_page(db, junk, method):
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    response = getattr(_gallery(db), method)(f"/a/{published.id}{junk}", headers=_HIM)
    assert response.status_code == 308
    assert response.headers["location"] == f"/a/{published.id}"


def test_the_redirect_keeps_the_query_string_exactly(db):
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    response = _gallery(db).get(
        f"/a/{published.id}*?comments=all&changes=0", headers=_HIM
    )
    assert response.status_code == 308
    assert response.headers["location"] == f"/a/{published.id}?comments=all&changes=0"


def test_several_glued_characters_redirect_too(db):
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    response = _gallery(db).get(f"/a/{published.id}*)%2E", headers=_HIM)
    assert response.status_code == 308
    assert response.headers["location"] == f"/a/{published.id}"


def test_the_clean_link_still_opens_the_page_after_the_redirect(db):
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    client = TestClient(create_gallery_app(db))
    response = client.get(f"/a/{published.id}*", headers=_HIM)
    assert response.status_code == 200
    assert str(response.url).endswith(f"/a/{published.id}")


@pytest.mark.parametrize(
    "path",
    [
        "/a/short*",
        "/a/aaaaaaaaaaaaaaaaaaaaaaaaaaa*",  # 27 characters
        "/a/AAAAAAAAAAAAAAAAAAAAAAAAAA*",  # not the id alphabet
        "/a/aaaaaaaaaaaaaaaaaaaaaaaaa1*",  # 1 is not in the alphabet
        "/a/aaaaaaaaaaaaaaaaaaaaaaaaaa-",  # a character outside the set
        "/a/aaaaaaaaaaaaaaaaaaaaaaaaaa*x",  # not only punctuation
        "/a/*aaaaaaaaaaaaaaaaaaaaaaaaaa",  # leading, not trailing
        "/a/aaaaaaaaaaaaaaaaaaaaaaaaaa/stats*",  # a sub-path is not rewritten
    ],
)
def test_anything_but_an_id_and_only_that_punctuation_is_not_redirected(db, path):
    response = _gallery(db).get(path, headers=_HIM)
    assert response.status_code == 404
    assert "location" not in response.headers


def test_a_clean_link_to_a_missing_page_still_404s(db):
    response = _gallery(db).get(f"/a/{_GONE}", headers=_HIM)
    assert response.status_code == 404
    assert "location" not in response.headers


def test_a_clean_head_is_still_not_allowed(db):
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    for ident in (published.id, _GONE):
        response = _gallery(db).head(f"/a/{ident}", headers=_HIM)
        assert response.status_code == 405


def test_a_missing_page_and_a_real_one_redirect_identically_then_404_as_before(db):
    """It redirects on syntax, before any lookup: the id's existence is not told."""
    published = store.publish(db, "other-seat", "Theirs", _PAGE)
    client = _gallery(db)
    real = client.get(f"/a/{published.id}*?changes=0")
    gone = client.get(f"/a/{_GONE}*?changes=0")
    assert real.status_code == gone.status_code == 308
    assert real.headers["location"].replace(published.id, "ID") == gone.headers[
        "location"
    ].replace(_GONE, "ID")
    assert set(real.headers) == set(gone.headers)
    assert real.content == gone.content
    # Followed, the missing one is what it always was.
    assert client.get(gone.headers["location"]).status_code == 404


def test_the_content_domain_does_not_redirect_a_glued_link(db):
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    client = TestClient(
        create_content_app(db),
        base_url=f"https://{published.id}.tenfourty.com",
        follow_redirects=False,
    )
    for path in (f"/a/{published.id}*", f"/{published.id}*", "/*"):
        response = client.get(path)
        assert response.status_code != 308, path
        assert "location" not in response.headers, path


def test_the_api_does_not_redirect_a_glued_link(db):
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    token, _ = keys.mint(db, agent="ops-seat")
    client = _gallery(db)
    for word in ("pages", "artifacts"):
        response = client.get(
            f"/api/v1/{word}/{published.id}*",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 404, word
        assert "location" not in response.headers, word


def test_the_detail_page_escapes_the_title_it_now_shows(db):
    published = store.publish(
        db, "ops-seat", XSS, "<!doctype html><html><head></head><body>x</body></html>"
    )
    page = (
        TestClient(create_gallery_app(db))
        .get(f"/a/{published.id}", headers={"Remote-User": "jeremy"})
        .text
    )
    assert "<img src=x" not in page


def test_the_detail_iframe_is_sandboxed_against_navigation_and_forms(db):
    """No allow-top-navigation*, no allow-forms, no allow-modals: an agent's page must never
    be able to navigate Jeremy's signed-in gallery tab, e.g. to a fake sign-in page. Asserting
    set equality (not just "contains") means adding a token back later fails this test too."""
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    page = (
        TestClient(create_gallery_app(db))
        .get(f"/a/{published.id}", headers={"Remote-User": "jeremy"})
        .text
    )
    match = re.search(r'<iframe[^>]*\bsandbox="([^"]*)"', page)
    assert match is not None, "detail page has no sandboxed iframe"
    assert set(match.group(1).split()) == {
        "allow-scripts",
        "allow-same-origin",
        "allow-popups",
        "allow-popups-to-escape-sandbox",
    }


def _ids_in_order(page: str) -> list[str]:
    return re.findall(r'href="/a/([a-z2-7]{26})"', page)


def test_the_list_is_capped_at_two_hundred_rows(db, monkeypatch):
    # The real publish, 201 times, over ONE connection: a fresh connection per
    # publish was most of this test's ~3 s.
    with db.connect() as conn, monkeypatch.context() as m:
        m.setattr(db, "connect", contextlib.contextmanager(lambda: (yield conn)))
        for i in range(201):
            store.publish(db, "ops-seat", f"page {i}", _PAGE)
    page = (
        TestClient(create_gallery_app(db))
        .get("/", headers={"Remote-User": "jeremy"})
        .text
    )
    assert len(_ids_in_order(page)) == 200


def test_the_list_orders_newest_first(db):
    older = store.publish(db, "ops-seat", "older", _PAGE)
    with db.connect() as conn:
        conn.execute(
            "update artifact set updated_at = %s where id = %s",
            (datetime.now(UTC) - timedelta(hours=1), older.id),
        )
    newer = store.publish(db, "ops-seat", "newer", _PAGE)
    page = (
        TestClient(create_gallery_app(db))
        .get("/", headers={"Remote-User": "jeremy"})
        .text
    )
    order = _ids_in_order(page)
    assert order.index(newer.id) < order.index(older.id)


def test_the_list_includes_every_agents_pages(db):
    """The gallery is Jeremy's view of everything -- unlike the agent API, its query carries
    no `where agent = ...`."""
    one = store.publish(db, "ops-seat", "one", _PAGE)
    two = store.publish(db, "other-seat", "two", _PAGE)
    page = (
        TestClient(create_gallery_app(db))
        .get("/", headers={"Remote-User": "jeremy"})
        .text
    )
    ids = _ids_in_order(page)
    assert one.id in ids
    assert two.id in ids


def test_the_list_breaks_updated_at_ties_by_id(db):
    """Every row with the identical updated_at must still come back in one fixed order, not
    whatever a `select` with no full ORDER BY happens to return today. Ten rows, not two: with
    only two, insertion order coincidentally matches id-desc about half the time (measured: a
    mutant that removes `, id desc` was only caught 4 times in 12 runs), so a two-row sample
    gives almost no assurance the ORDER BY clause is doing anything. Ten rows landing in
    id-desc order by chance alone is astronomically unlikely."""
    ids = [store.publish(db, "ops-seat", f"page {i}", _PAGE).id for i in range(10)]
    with db.connect() as conn:
        conn.execute(
            "update artifact set updated_at = %s"  # noqa: S608 -- placeholders only
            f" where id in {in_list(ids)}",
            (datetime(2026, 1, 1, tzinfo=UTC), *ids),
        )
    page = (
        TestClient(create_gallery_app(db))
        .get("/", headers={"Remote-User": "jeremy"})
        .text
    )
    order = [i for i in _ids_in_order(page) if i in ids]
    assert order == sorted(ids, reverse=True)


def test_store_module_docstring_is_encodable():
    """A literal `\\ud800` escape in a non-raw docstring becomes a real lone surrogate in
    `__doc__`; harmless import on 3.12, but a bare `import ream.store` crashes on 3.14."""
    import ream.store as store_module

    store_module.__doc__.encode("utf-8")


# ---------------------------------------------------------------------------
# Decisions: the one place on the detail page Jeremy can act, not just look.
# ---------------------------------------------------------------------------


def test_the_detail_page_renders_a_form_per_decision(db):
    published, row = _publish_and_ask(db)
    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    assert f'action="/d/{row.id}/answer"' in page
    assert "(a) yes" in page
    assert "(b) no" in page


def test_the_decisions_block_marks_the_recommended_option(db):
    published, _row = _publish_and_ask(db)
    decisions.ask(
        db,
        agent="ops-seat",
        artifact_id=published.id,
        question="proceed?",
        options=_OPTIONS,
        recommended="a",
    )
    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    # In words, so it still reads correctly with no stylesheet.
    assert '(a) yes<span class="tag">recommended</span>' in page
    assert '(b) no<span class="tag">recommended</span>' not in page
    assert '<label class="opt rec"><input type="radio" name="letter" value="a"' in page
    assert (
        '<label class="opt rec"><input type="radio" name="letter" value="b"' not in page
    )


def test_a_page_with_no_decisions_shows_no_decisions_block(db):
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    assert "Decisions" not in page
    # The ANSWER form specifically. "<form" alone also matches the rename and
    # archive controls, which are page housekeeping and have nothing to do with
    # decisions — the third time today a broad substring over a rendered page
    # has caught the page's own furniture.
    assert "/answer" not in page


def test_the_decisions_block_escapes_a_hostile_question(db):
    published, _row = _publish_and_ask(db, question="<script>alert(1)</script>")
    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


def test_an_option_is_marked_and_only_send_sends(db):
    """The form with scripts off: radio buttons, required, and one submit button. Enter in
    the remark used to send whichever option came first."""
    published, row = _publish_and_ask(db)
    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    form = page[page.index(f'action="/d/{row.id}/answer"') :]
    form = form[: form.index("</form>")]
    assert form.count('type="radio" name="letter"') == 2
    # Neither is required: a remark can go without an option (the route asks for words).
    assert " required" not in form and " checked" not in form
    assert form.count("<button") == 1
    assert '<button type="submit" class="send">Send</button>' in form
    assert "Nothing is sent until you press Send." in form
    assert f'data-draft="jeremy:{row.id}"' in form


def test_an_answered_decision_shows_every_option_and_takes_no_second_answer(db):
    """The answer is final: the options stay to be read, off, his marked."""
    published, row = _publish_and_ask(db)
    decisions.answer(db, row.id, letter="a", note="go ahead", by="jeremy")
    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    # An answered decision now lives in the "Already decided" timeline: one quiet
    # collapsed line carrying the answer, opening to the full card.
    assert f'<details class="settled" id="set-{row.id}">' in page
    assert '<span class="sa">(a) yes</span>' in page
    # The mark that says WHICH one is his, distinct from the recommendation:
    # the chosen button is solid and tagged, and no other button is.
    assert (
        f'<label class="opt chosen"><input type="radio" name="letter-{row.id}" value="a"'
        " disabled checked>" in page
    )
    assert "&check; your answer" in page
    assert page.count("&check; your answer") == 1
    assert "go ahead" in page
    assert f'action="/d/{row.id}/answer"' not in page
    assert "(a) yes" in page
    assert "(b) no" in page


def test_answering_with_no_origin_is_refused(db):
    published, row = _publish_and_ask(db)
    response = TestClient(create_gallery_app(db)).post(
        f"/d/{row.id}/answer", data={"letter": "a"}
    )
    assert response.status_code == 403
    assert (
        decisions.list_for_artifact(db, published.id, include_answered=True)[0].answer
        is None
    )


def test_answering_with_a_foreign_origin_is_refused(db):
    _published, row = _publish_and_ask(db)
    response = TestClient(create_gallery_app(db)).post(
        f"/d/{row.id}/answer",
        data={"letter": "a"},
        headers={"origin": "https://evil.example"},
    )
    assert response.status_code == 403


def test_answering_with_cross_site_sec_fetch_site_is_refused(db):
    _published, row = _publish_and_ask(db)
    response = TestClient(create_gallery_app(db)).post(
        f"/d/{row.id}/answer",
        data={"letter": "a"},
        headers={"origin": store.gallery_origin(), "sec-fetch-site": "cross-site"},
    )
    assert response.status_code == 403


def test_answering_with_the_right_signals_redirects_and_stores_the_answer(db):
    published, row = _publish_and_ask(db)
    response = TestClient(create_gallery_app(db)).post(
        f"/d/{row.id}/answer",
        data={"letter": "a", "note": "go ahead"},
        headers={"origin": store.gallery_origin(), "sec-fetch-site": "same-origin"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == f"/a/{published.id}#sent-{row.id}"
    updated = decisions.list_for_artifact(db, published.id, include_answered=True)[0]
    assert updated.answer == "a"
    assert updated.answer_note == "go ahead"


def test_answering_works_with_no_sec_fetch_site_header_at_all(db):
    """Sec-Fetch-Site is checked only when present -- a client that never sends it is
    judged on Origin alone, not refused for silence on a header it never had."""
    _published, row = _publish_and_ask(db)
    response = TestClient(create_gallery_app(db)).post(
        f"/d/{row.id}/answer",
        data={"letter": "a"},
        headers={"origin": store.gallery_origin()},
        follow_redirects=False,
    )
    assert response.status_code == 303


def test_the_framed_page_and_its_tokenised_src_are_unchanged_by_decisions(db):
    published, _row = _publish_and_ask(db)
    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    assert re.search(
        rf'src="https://{published.id}\.[^/"]+/p/[A-Za-z0-9_-]{{43}}/"', page
    )


def test_firefoxs_null_origin_is_accepted_when_fetch_metadata_proves_same_origin(db):
    """The bug that refused Jeremy's first real answer, 19 Sep 2026.

    Firefox derives the `Origin` header from `Referrer-Policy`, and this app sends
    `no-referrer` (that is what keeps a page's capability token out of a `Referer`).
    So a genuine click on this app's own form arrives from Firefox carrying
    `Origin: null`, and an equality check on `Origin` refuses the one person the
    whole page exists for. `Sec-Fetch-Site: same-origin` is what actually proves the
    request came from this origin -- the browser sets it, page script cannot forge
    it, and no referrer policy touches it.
    """
    published, row = _publish_and_ask(db)
    response = TestClient(create_gallery_app(db)).post(
        f"/d/{row.id}/answer",
        data={"letter": "a"},
        headers={"origin": "null", "sec-fetch-site": "same-origin"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert (
        decisions.list_for_artifact(db, published.id, include_answered=True)[0].answer
        == "a"
    )


def test_a_missing_origin_is_accepted_only_when_fetch_metadata_proves_same_origin(db):
    """Absent `Origin` is the same case as `null` -- it is what the referrer policy
    leaves behind -- so it turns on `Sec-Fetch-Site` alone, and nothing else."""
    published, row = _publish_and_ask(db)
    client = TestClient(create_gallery_app(db))

    refused = client.post(
        f"/d/{row.id}/answer",
        data={"letter": "a"},
        headers={"sec-fetch-site": "cross-site"},
    )
    assert refused.status_code == 403

    accepted = client.post(
        f"/d/{row.id}/answer",
        data={"letter": "a"},
        headers={"sec-fetch-site": "same-origin"},
        follow_redirects=False,
    )
    assert accepted.status_code == 303
    assert (
        decisions.list_for_artifact(db, published.id, include_answered=True)[0].answer
        == "a"
    )


def test_headers_that_disagree_are_refused(db):
    """`Sec-Fetch-Site` saying same-origin does not license ANY `Origin`: a value
    that is neither this origin nor the referrer-policy's `null` means the two
    headers disagree, and a disagreement is refused rather than resolved."""
    published, row = _publish_and_ask(db)
    response = TestClient(create_gallery_app(db)).post(
        f"/d/{row.id}/answer",
        data={"letter": "a"},
        headers={"origin": "https://evil.example", "sec-fetch-site": "same-origin"},
    )
    assert response.status_code == 403
    assert (
        decisions.list_for_artifact(db, published.id, include_answered=True)[0].answer
        is None
    )


def test_without_fetch_metadata_a_missing_origin_is_still_refused(db):
    """The fallback path is unchanged: no `Sec-Fetch-Site` at all means there is no
    Fetch Metadata to judge on, and `Origin` must then match exactly -- so the
    `null`/absent leniency above can never be reached by simply omitting both."""
    published, row = _publish_and_ask(db)
    client = TestClient(create_gallery_app(db))
    for headers in ({}, {"origin": "null"}):
        response = client.post(
            f"/d/{row.id}/answer", data={"letter": "a"}, headers=headers
        )
        assert response.status_code == 403
    assert (
        decisions.list_for_artifact(db, published.id, include_answered=True)[0].answer
        is None
    )


def test_the_chosen_option_outranks_the_recommended_one(db):
    """The bug Jeremy hit on 19 Sep 2026: he had answered (b), but (a) was the
    recommendation and the recommendation was the filled button -- so the page
    showed his answer in words while the strongest visual mark sat on a different
    letter, and he read it as "I can't change selection".

    Selection is a fact and recommendation is a hint, so when they disagree the
    fact takes the solid style and the only tag.
    """
    published, row = _publish_and_ask(db)
    decisions.ask(
        db,
        agent="ops-seat",
        artifact_id=published.id,
        question="which way?",
        options=_OPTIONS,
        recommended="a",
    )
    decisions.answer(db, row.id, letter="b", by="jeremy")
    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text

    # The answered decision: (b) is his, and it is the solid one.
    assert (
        f'<label class="opt chosen"><input type="radio" name="letter-{row.id}" value="b"'
        in page
    )
    # The still-open decision keeps its recommendation as a hint, NOT as a
    # selection -- it must never carry the chosen class or the chosen tag.
    assert '<label class="opt rec"><input type="radio" name="letter" value="a"' in page
    assert 'class="opt rec chosen"' not in page
    assert page.count("&check; your answer") == 1


# ---------------------------------------------------------------------------
# The viewer shim: one scrollbar, and a decision that appears where the page
# puts it -- gallery.js, its CSP, and the ids/attributes it acts on.
# ---------------------------------------------------------------------------


def test_gallery_js_is_served_from_self_with_no_dependency(db):
    response = TestClient(create_gallery_app(db)).get("/gallery.js")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/javascript")
    text = response.text
    # single-digit KB, per the design's own budget -- and a ratchet well inside
    # it, not some looser number that would let a regression through unnoticed.
    # Moved deliberately, each time with its reason: 4096 when the file only
    # sized the frame (3050 bytes), 5120 once it also drove the tile menus
    # (4530), and 7168 on 21 Sep when it began telling him a page had been
    # republished under him (7003) -- homelab-ij8.74, which he ruled on
    # himself. That last move paid for its bytes twice over by keeping the
    # PROSE out of the served file: the argument for the feature lives in the
    # Python comment above `_GALLERY_JS`, which no browser ever downloads.
    # Moving it is a decision to be argued for in a commit, which is the whole
    # point of having it; what it must never become is a number that follows
    # the file upwards.
    #
    # 7680 on 22 Sep 2026 (7459): the lift threshold stopped being a pixel
    # number of the script's own and became the stylesheet's own media query,
    # plus a net that puts a block back where it came from if some rule
    # un-lifts it anyway. Two of Jeremy's questions rendered as blank white
    # space because those two numbers had drifted apart; 291 bytes is what it
    # costs to make them one number and to make the failure visible if it ever
    # happens again. The argument for it lives in the Python comment above
    # `_GALLERY_JS`, which no browser downloads.
    #
    # 8192 on 23 Sep 2026 (8000): a page's frame is now opened with a pass that
    # works once (homelab-ij8.101, Jeremy's ruling that a private page needs his
    # login to read), and browsers re-request a frame's last URL on reload and
    # back/forward. 396 bytes ask the gallery for a fresh pass when the frame
    # says its pass is spent -- without them, every reload in Firefox would
    # leave a page reading "expired". The argument lives above `_GALLERY_JS`.
    #
    # 8448 on 2 Nov 2026 (8290): on an iPhone a page scrolled only from below its
    # frame, because the frame kept every swipe over the page (runcove-5t3oj.62).
    # 274 bytes tell a frame that holds the whole page that it has nothing to
    # scroll, and give it its scrollbar back when it does not. The argument
    # lives above `_GALLERY_JS`.
    #
    # 8704 on 9 Nov 2026 (8448): a window narrowed after the page loaded left the
    # question at the foot of the sheet under a blank frame (runcove-5t3oj.93).
    # About 230 bytes put every lifted block back and let the page's slot collapse. The
    # argument lives above `_GALLERY_JS`.
    #
    # 9472 on 21 Dec 2026 (8704): live pages (runcove-5t3oj.211.3 and .4). The frame's token is
    # renewed through the gallery (`artifact-view-renew`), and a page's data writes are relayed
    # by it (`artifact-db-write`), each behind the source, origin and `data-runtime` checks and
    # a queue cap; the frame holds nothing that can write, so the relay has to live here.
    #
    # 10240 on 25 Dec 2026 (9472): a question stands once. About 630 bytes show the list's line
    # for a lifted question only, and tell the page which questions stand above it.
    #
    # 11776 on 25 Dec 2026 (10240): questions stand at their place on a phone too. About 1200
    # bytes notice a press the page got instead, put the cards above it, and say so.
    #
    # 12288 on 25 Dec 2026 (11776): about 200 bytes scroll to the question the address names
    # once it has got its place in the page; the browser had scrolled to where it was before.
    #
    # 14336 on 25 Dec 2026 (12288): the chat hub's questions stand on the page. About 1900 bytes
    # put in, change and take out their cards while the page is open, and tell the page which
    # places to make room at.
    #
    # 18432 on 27 Dec 2026 (14336): no pointer's press counts on what has just moved. About 3700
    # bytes measure the questions, wait half a second after a move and 350 ms after a scroll,
    # hold a press to the button it began on, and say so. The argument lives above `_GALLERY_JS`.
    #
    # 22016 on 27 Dec 2026 (18432): the same guard watches the comments panel, the writing card
    # and the gallery's other buttons on and over the page, each group on its own. About 3750
    # bytes, over a third of them the comments that say what counts as a move, and whose; 500 judge
    # a press by when it was made and start the pause again once the move is drawn (`_WAIT_JS`).
    # Unchanged on 28 Dec 2026, when a press came to wait for its window as well: about 1900 bytes,
    # paid for by moving two of the script's comments above `_GALLERY_JS`.
    #
    # 22784 on 2 Jan 2027 (22016): the part after # in a page's address reaches the page. About
    # 750 bytes keep the gallery's own parts and anything unusual back, open the frame with the
    # rest and follow a later change without a load. The argument lives above `_GALLERY_JS`.
    #
    # 24576 on 2 Jan 2027 (22784): a window-high frame leaves a strip of a phone's window only
    # where the gallery has something beside it. About 1500 bytes measure what stands above and
    # below and the Submit bar, and follow a change. The argument lives above `_GALLERY_JS`.
    assert len(text.encode()) < 24576
    assert "http://" not in text and "https://" not in text  # no CDN, nothing fetched
    assert "eval(" not in text
    assert "new Function(" not in text


def test_gallery_js_checks_both_source_and_origin_before_trusting_a_message(db):
    text = TestClient(create_gallery_app(db)).get("/gallery.js").text
    assert "event.source" in text and "event.origin" in text
    assert "iframe.contentWindow" in text
    # the content origin comes from the iframe's OWN src, never a value the
    # message itself carries
    assert "new URL(iframe.src)" in text


def test_gallery_js_clamps_height_to_the_documented_range(db):
    text = TestClient(create_gallery_app(db)).get("/gallery.js").text
    assert "200" in text
    # 100000, not 20000, since 22 Sep 2026: the operator's board is roughly
    # 25,000px of aggregated decisions, and REFUSING its height left the frame
    # at its 78vh floor -- a small scrolling window, with every lifted control
    # clipped outside the sheet and a reserved hole where each should have been.
    # It is clamped now rather than refused, and `fits` stops the lift when the
    # clamp bites, because a page coordinate past the clamp points at nothing.
    assert "100000" in text
    assert "fits" in text
    assert "isFinite" in text


def test_gallery_js_stops_the_frame_scrolling_once_it_holds_the_whole_page(db):
    """On an iPhone a swipe over the frame went to the frame's own scroller, which had
    nothing to scroll, so the page around it never moved (runcove-5t3oj.62). Once the
    frame is sized to the whole page it is told it has nothing to scroll -- but never
    before a height arrives, past the cap, for a page wider than its frame, or in
    fullscreen, where the frame still needs its own scrollbar."""
    text = TestClient(create_gallery_app(db)).get("/gallery.js").text
    assert (
        'setAttribute("scrolling",sized&&fits&&!wide&&!vp&&!document.fullscreenElement?"no":"auto")'
        in text
    )
    assert "wide=data.wide===true" in text
    assert 'addEventListener("fullscreenchange",frameScroll)' in text


def test_gallery_js_never_polls(db):
    """No timer that asks the server anything, still. The "has this page been republished" watch
    added on 21 Sep (homelab-ij8.74) is a HELD request -- the server waits, so
    the browser does not have to wake up and ask, and a hidden tab stops asking
    until it is looked at again. A `setInterval` here would be the "poll hard
    enough to matter" the bead rules out, arriving by the back door."""
    text = TestClient(create_gallery_app(db)).get("/gallery.js").text
    # One observer, since 2 Jan 2027, and it asks nobody anything: what stands beside a
    # window-high frame can come and go (`strip`). The page's own lives in the content shim.
    assert text.count("new ResizeObserver(") == 1
    assert "setInterval" not in text
    # One timer, since 28 Dec 2026, and it asks nobody anything: while the page's frame has the
    # focus, whether this window still has it can only be looked up (`beat`, `_GALLERY_JS`).
    assert text.count("setTimeout") == 1
    beat = text[text.index("function beat(") : text.index("beat(0);\n")]
    assert "setTimeout" in beat and "fetch" not in beat and "ticks=0" in beat
    # It starts when this window loses the focus (or had lost it to the frame before this script
    # ran), never in a page nobody uses, and ends once something of this window's own has it.
    assert text.count("beat(") == 4  # itself, its next round, and the two starts
    assert "\nif(document.activeElement===iframe)beat(0);\n" in text
    assert 'addEventListener("blur",function(){ticked=false;beat(0)})' in text
    assert (
        "if(here(2)&&ms&&document.activeElement!==iframe)ticks=0;else beat(100)" in beat
    )
    # The republish watch moved to /live.js (runtime bug .99): this file holds no timer
    # and so cannot back a failed read off. The watch is in the other script now.
    assert "/current" not in text
    live = TestClient(create_gallery_app(db)).get("/live.js").text
    assert "/live?since=" in live and "0:25" in live
    assert "visibilitychange" in live, "and resumes on an event, not a timer"


@pytest.mark.parametrize("which", ["list", "detail"])
def test_the_gallery_csp_allows_only_self_scripts(db, which):
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    path = "/" if which == "list" else f"/a/{published.id}"
    csp = (
        TestClient(create_gallery_app(db)).get(path).headers["content-security-policy"]
    )
    directives = {p.strip() for p in csp.split(";") if p.strip()}
    assert "script-src 'self'" in directives
    assert not any(
        d.startswith("script-src") and "unsafe-inline" in d for d in directives
    )


def test_the_detail_page_loads_gallery_js_and_inlines_no_script(db):
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    assert '<script src="/gallery.js" defer></script>' in page
    # every <script> tag on this page carries a src -- none is inline, which the CSP
    # (script-src 'self', no 'unsafe-inline') would refuse to run anyway. The one
    # exception is the marks DATA block (page review step 1), which a browser
    # never executes: exactly one, and exactly that non-executable type. The forms
    # DATA block is the same kind and is on every live page.
    assert (
        re.search(
            r"<script(?![^>]*\bsrc=)(?! type=\"application/json\" id=\"artifact-(?:marks|forms)\">)[^>]*>",
            page,
        )
        is None
    )
    assert page.count('<script type="application/json" id="artifact-marks">') == 1


def test_the_detail_page_ids_the_frame_and_sheet_gallery_js_looks_for(db):
    published = store.publish(db, "ops-seat", "Board", _PAGE)
    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    assert '<div class="sheet" id="artifact-sheet"' in page
    assert 'data-version="1"' in page, (
        "and says which version is in front of him, which is what the watcher "
        "compares against (homelab-ij8.74)"
    )
    assert 'id="artifact-frame"' in page


def test_the_list_page_never_loads_gallery_js(db):
    """No iframe, nothing to size or place -- the list page has no reason to pay
    for the script at all. (The shared stylesheet's own comments happen to name
    gallery.js in prose, so this checks for the <script> tag specifically, not the
    bare substring.)"""
    store.publish(db, "ops-seat", "Board", _PAGE)
    page = TestClient(create_gallery_app(db)).get("/").text
    # Only the menus' script, which every gallery page carries (runcove-5t3oj.204).
    assert page.count("<script") == 1
    assert '<script src="/menus.js" defer></script>' in page


def test_every_gallery_page_closes_its_menus_on_a_click_away(db):
    """One script for every page `_shell` makes: the wall, a page, a folder."""
    page_id = store.publish(db, "ops-seat", "Board", _PAGE).id
    client = TestClient(create_gallery_app(db))
    for path in ("/", f"/a/{page_id}"):
        page = client.get(path).text
        assert '<script src="/menus.js" defer></script>' in page, path
    js = client.get("/menus.js")
    assert js.status_code == 200
    assert "javascript" in js.headers["content-type"]
    assert "details.menu[open]" in js.text
    assert "Escape" in js.text
    # And the detail script no longer carries a second copy.
    assert "details.menu[open]" not in client.get("/gallery.js").text


def test_each_decision_carries_the_id_gallery_js_matches_slots_against(db):
    published, row = _publish_and_ask(db)
    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    assert f'data-decision-id="{row.id}"' in page


def test_two_decisions_get_two_distinct_data_decision_ids(db):
    published, first = _publish_and_ask(db, question="ship it?")
    second = decisions.ask(
        db,
        agent="ops-seat",
        artifact_id=published.id,
        question="which way?",
        options=_OPTIONS,
    )
    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    assert f'data-decision-id="{first.id}"' in page
    assert f'data-decision-id="{second.id}"' in page
    assert first.id != second.id


def test_the_decisions_block_escapes_a_hostile_id_bearing_attribute(db):
    """`row.id` is a fixed base32 shape from ids.py, never agent content -- escaped
    anyway, on the same principle as every other field this module renders."""
    published, row = _publish_and_ask(db, question=XSS)
    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    assert f'data-decision-id="{row.id}"' in page
    assert "<img src=x" not in page


def test_the_whole_answer_path_still_works_with_gallery_js_never_fetched(db):
    """The promise this task makes: the ANSWER PATH keeps working with scripts off.
    This test never requests /gallery.js at all -- exactly what a script-blocked
    browser does -- and still completes the full round trip: render, plain POST,
    redirect, and the answer showing as chosen on the next render."""
    published, row = _publish_and_ask(db)
    client = TestClient(create_gallery_app(db))

    first = client.get(f"/a/{published.id}").text
    assert f'action="/d/{row.id}/answer"' in first

    response = client.post(
        f"/d/{row.id}/answer",
        data={"letter": "a", "note": "go ahead"},
        headers={"origin": store.gallery_origin(), "sec-fetch-site": "same-origin"},
        follow_redirects=False,
    )
    assert response.status_code == 303

    second = client.get(f"/a/{published.id}").text
    assert (
        f'<label class="opt chosen"><input type="radio" name="letter-{row.id}" value="a"'
        in second
    )
    assert "go ahead" in second


def _answered_days_ago(db, row, days):
    decisions.answer(db, row.id, letter="a", by="jeremy")
    with db.connect() as conn:
        conn.execute(
            "update decision set answered_at = %s where id = %s",
            (datetime.now(UTC) - timedelta(days=days), row.id),
        )


def test_an_answer_nobody_collected_for_a_day_says_so_and_no_other_does(db):
    """Answering is the end of the person's part; collecting the answer is the end of the
    round trip, and an uncollected answer must not look like one that was acted on. But
    only once it has lain for a day: before that nothing is wrong. And in one plain
    sentence, on the closed line, with nothing about sessions or who is listening."""
    left = "The agent has not picked up your answer yet"
    published, row = _publish_and_ask(db)
    client = TestClient(create_gallery_app(db))
    decisions.answer(db, row.id, letter="a", by="jeremy")
    assert left not in client.get(f"/a/{published.id}").text

    _answered_days_ago(db, row, 2)
    page = client.get(f"/a/{published.id}").text
    line = page[page.index('<details class="settled"') :]
    assert left in line[: line.index("</summary>")]
    assert "not running" not in page and "No session" not in page

    decisions.acknowledge(db, "ops-seat", row.id)
    page = client.get(f"/a/{published.id}").text
    assert left not in page
    assert "ops-seat picked this up" in page


def test_a_decision_still_waiting_on_him_carries_no_collection_mark(db):
    """The mark is about an answer's onward journey. A decision he has not
    answered has no answer to collect, and a "not picked up" beside one
    would read as a reproach for something he has not done yet."""
    published, _row = _publish_and_ask(db)
    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    assert "not picked up" not in page
    assert "picked this up" not in page


def test_settled_questions_sit_below_the_page_and_open_ones_above(db):
    """Jeremy, 20 Sep 2026: "for sure it feels odd to have the questions at the
    top of the page". He was looking at his own status board, whose first screen
    was four questions he had ANSWERED the day before -- the page itself started
    underneath them, and the one question still open was below all of it.

    What must be acted on goes in front of the page; what is settled is history
    and goes after it.
    """
    published, settled = _publish_and_ask(db, question="Settled already?")
    decisions.answer(db, settled.id, letter="a", by="jeremy")
    decisions.ask(
        db,
        agent="ops-seat",
        artifact_id=published.id,
        question="Still open?",
        options=_OPTIONS,
    )

    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    frame = page.index("artifact-frame")
    assert page.index("Still open?") < frame, "an open question belongs above the page"
    assert page.index("Settled already?") > frame, "a settled one belongs below it"


def test_the_settled_block_is_collapsed_and_says_how_many(db):
    published, first = _publish_and_ask(db, question="Q one?")
    decisions.answer(db, first.id, letter="a", by="jeremy")
    second = decisions.ask(
        db,
        agent="ops-seat",
        artifact_id=published.id,
        question="Q two?",
        options=_OPTIONS,
    )
    decisions.answer(db, second.id, letter="a", by="jeremy")

    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    assert "2 questions you have already settled" in page
    # <details> with no `open`: closed until he asks for it.
    assert '<details class="asks settled-list"><summary>' in page
    assert '<details class="asks settled-list" open' not in page


def test_the_page_has_a_main_landmark(db):
    """Found by diffing the two documents' STRUCTURE rather than their pixels:
    the reference has a <main> and this had none. Without one there is nothing
    to skip to, so a screen-reader user arrives at the top of the chrome on
    every page and walks the header again before reaching a single tile.

    The controls row stays outside it on purpose -- tabs and search are
    navigation, not the content they filter."""
    client = TestClient(create_gallery_app(db))
    page = client.get("/").text
    assert page.count("<main>") == 1
    assert page.count("</main>") == 1
    # The wall is inside it; the header and the filter tabs are not.
    before, inside = page.split("<main>", 1)
    assert "<h1>" in before, "the title is chrome"
    assert 'class="tabs"' in before, "so are the tabs"
    assert 'class="tiles"' in inside or 'class="empty"' in inside


def _unnamed_controls(html: str) -> list[str]:
    """Every <button> and <summary> must carry visible text or an aria-label."""
    import re

    out = []
    for m in re.finditer(r"<(button|summary)\b([^>]*)>(.*?)</\1>", html, re.DOTALL):
        attrs, inner = m.group(2), m.group(3)
        text = re.sub(r"<[^>]+>", "", inner).strip()
        if not text and "aria-label" not in attrs:
            out.append(m.group(0)[:70])
    return out


def test_every_view_names_its_controls_not_just_the_wall(db):
    """The first version of this checked the grid alone, which is the view I
    happened to be looking at. An icon-only control with no label is announced
    as "button", and every view here has some -- so every view is checked."""
    keys.mint(db, agent="seat")
    published = store.publish(
        db,
        "seat",
        "Board",
        "<!doctype html><html><head><title>B</title></head><body><p>x</p></body></html>",
    )
    client = TestClient(create_gallery_app(db))

    views = {
        "grid": client.get("/").text,
        "list": client.get("/?view=list").text,
        "page": client.get(f"/a/{published.id}").text,
    }
    store.set_deleted(db, published.id, True, agent=None)
    views["bin"] = client.get("/?filter=deleted").text

    bad = {name: _unnamed_controls(html) for name, html in views.items()}
    bad = {name: found for name, found in bad.items() if found}
    assert bad == {}, f"controls with no accessible name: {bad}"


def test_a_settled_card_says_where_a_change_of_mind_goes(db):
    """Said where the hand is, inside the opened card: his own answer takes a remark, one
    an agent wrote down for him takes a new answer."""
    published, mine = _publish_and_ask(db, question="Settled already?")
    relayed = decisions.ask(
        db,
        agent="ops-seat",
        artifact_id=published.id,
        question="Said in a terminal?",
        options=mine.options,
    )
    decisions.answer(db, mine.id, letter="a", by="jeremy")
    decisions.record_elsewhere(
        db, relayed.id, letter="a", note="", source="terminal", recorded_by="ops"
    )
    page = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text

    def card(row):
        body = page[page.index(f'id="set-{row.id}"') :]
        return body[: body.index("</details>")]

    assert "If you change your mind, say so in a remark." in card(mine)
    assert f'action="/d/{mine.id}/answer"' not in card(mine)
    assert "mark the right option and press Send" in card(relayed)
    assert f'action="/d/{relayed.id}/answer"' in card(relayed)
    assert "nothing here is locked" not in page


def _detail(db, title="Board"):
    published = store.publish(db, "ops-seat", title, _PAGE)
    html = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    return published, html


def test_the_page_view_is_full_width_and_the_wall_is_not(db):
    """On a page the sheet is flush under the bar; the other views keep their column."""
    _, html = _detail(db)
    assert '<div class="wrap full">' in html
    assert '<div class="sheet" id="artifact-sheet"' in html
    css = html.split("<style>", 1)[1].split("</style>", 1)[0]
    assert ".wrap.full{max-width:none" in css
    assert ".full .sheet{border:0;border-radius:0;box-shadow:none" in css
    wall = TestClient(create_gallery_app(db)).get("/").text
    assert "wrap full" not in wall


def test_questions_and_history_sit_in_a_centred_column(db):
    published, html = _detail(db)
    css = html.split("<style>", 1)[1].split("</style>", 1)[0]
    assert ".col{max-width:52rem;margin:0 auto;padding:0 1rem}" in css
    decisions.ask(
        db,
        agent="ops-seat",
        artifact_id=published.id,
        question="Ship it?",
        options=[{"letter": "a", "label": "yes"}, {"letter": "b", "label": "no"}],
    )
    html = TestClient(create_gallery_app(db)).get(f"/a/{published.id}").text
    col = html.split('<div class="col', 1)[1]
    assert 'id="open-asks"' in col.split('id="artifact-sheet"', 1)[0]


def test_the_bar_order_is_home_title_comments_share_fullscreen_profile(db):
    published, html = _detail(db, "Zed & Co")
    bar = html.split('<header class="bar bleed flush">', 1)[1].split("</header>", 1)[0]
    marks = [
        'class="home"',
        'class="menu',
        'class="cbtn',
        'class="sharebtn"',
        'class="fsbtn"',
        'class="menu profile"',
    ]
    at = [bar.index(m) for m in marks]
    assert at == sorted(at), at
    assert re.search(
        rf'<a class="sharebtn" aria-label="Share" href="/a/{published.id}/share"', bar
    )
    assert "hidden" in bar.split('class="fsbtn"', 1)[1].split(">", 1)[0]
    assert "Full screen" in bar and "Exit full screen" in html


def test_the_fullscreen_toggle_is_wired_by_script_where_the_api_exists(db):
    from ream import gallery

    js = gallery._COMMENTS_JS
    assert "fullscreenEnabled" in js and "requestFullscreen" in js
    assert "exitFullscreen" in js
