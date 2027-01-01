"""Updating one section of a page (6 Oct 2026).

The failure this fixes: a whole-page republish from a local copy that had
drifted from live silently dropped content outside the part being changed.
A section update applies one operation to one element of the LIVE page on the
server, and stores the whole result as a new version through the ordinary
path -- so every check a whole-page update runs, runs on the whole result.
"""

import json

import pytest
from fastapi.testclient import TestClient
from test_client import key_file, live  # noqa: F401 -- fixtures

from ream import client as cli
from ream import decisions, keys, sections, store
from ream.app import create_gallery_app

PAGE = (
    "<!doctype html><html><head><title>CI</title></head><body>"
    '<section id="running"><h2>Running now</h2>'
    '<ul id="rows"><li>build 1</li><li>build 2</li></ul></section>'
    '<p id="status" data-section-title="Status line">green</p>'
    '<div id="log">first</div>'
    "</body></html>"
)


@pytest.fixture()
def client(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    monkeypatch.setenv("REAM_DISPLAY_TZ", "Europe/Paris")
    return TestClient(create_gallery_app(db=db))


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def page(client, db):
    token, _ = keys.mint(db, agent="ci-seat")
    made = client.post(
        "/api/v1/artifacts", json={"title": "CI", "body": PAGE}, headers=auth(token)
    ).json()
    return made["id"], token


def body_of(db, artifact_id: str) -> str:
    return store.get_body(db, "ci-seat", artifact_id).body


def section(client, artifact_id, token, el, **payload):
    return client.patch(
        f"/api/v1/artifacts/{artifact_id}/sections/{el}",
        json=payload,
        headers=auth(token),
    )


# --- each operation ---------------------------------------------------------


def test_replace_swaps_the_content_and_keeps_the_tag_and_attributes(client, db, page):
    aid, token = page
    r = section(client, aid, token, "status", op="replace", html="amber")
    assert r.status_code == 200, r.text
    assert '<p id="status" data-section-title="Status line">amber</p>' in body_of(
        db, aid
    )


def test_append_adds_a_last_child(client, db, page):
    aid, token = page
    assert section(
        client, aid, token, "rows", op="append", html="<li>b3</li>"
    ).is_success
    assert "<li>build 2</li><li>b3</li></ul>" in body_of(db, aid)


def test_prepend_adds_a_first_child(client, db, page):
    aid, token = page
    assert section(
        client, aid, token, "rows", op="prepend", html="<li>b0</li>"
    ).is_success
    assert '<ul id="rows"><li>b0</li><li>build 1</li>' in body_of(db, aid)


def test_remove_removes_the_element_and_nothing_else(client, db, page):
    aid, token = page
    assert section(client, aid, token, "log", op="remove").is_success
    assert body_of(db, aid) == PAGE.replace('<div id="log">first</div>', "")


# --- addressing -------------------------------------------------------------


def test_an_unknown_id_is_refused_and_nothing_is_applied(client, db, page):
    aid, token = page
    r = section(client, aid, token, "nope", op="append", html="<li>x</li>")
    assert r.status_code == 422
    assert "no element with id 'nope'" in r.json()["detail"]["detail"]
    assert body_of(db, aid) == PAGE


def test_a_duplicated_id_is_refused(client, db):
    token, _ = keys.mint(db, agent="ci-seat")
    twice = PAGE.replace('<div id="log">', '<div id="rows">')
    aid = client.post(
        "/api/v1/artifacts", json={"title": "CI", "body": twice}, headers=auth(token)
    ).json()["id"]
    r = section(client, aid, token, "rows", op="replace", html="x")
    assert r.status_code == 422
    assert "2 elements have id 'rows'" in r.json()["detail"]["detail"]


def test_an_id_inside_a_comment_is_not_an_element():
    body = '<!-- <div id="x">old</div> --><div id="x">live</div>'
    assert sections.apply(body, "x", "replace", "new").body == (
        '<!-- <div id="x">old</div> --><div id="x">new</div>'
    )


@pytest.mark.parametrize("fragment", ["<div>open", "</ul><li>x", "<li>x<!-- cut"])
def test_an_unbalanced_fragment_is_refused(client, db, page, fragment):
    aid, token = page
    r = section(client, aid, token, "rows", op="append", html=fragment)
    assert r.status_code == 422, r.text
    assert body_of(db, aid) == PAGE


def test_a_self_closing_div_is_open_as_a_browser_reads_it():
    """`<div id="a"/>` is an OPEN div in HTML: a browser puts what follows
    inside it, so the section is everything up to its real end tag."""
    body = '<body><div id="a"/><p>inside</p></div><p id="b">after</p></body>'
    where = sections.locate(body, "a")
    assert where.inner(body) == "<p>inside</p>"
    assert not where.void
    assert sections.apply(body, "a", "replace", "new").body == (
        '<body><div id="a"/>new</div><p id="b">after</p></body>'
    )


def test_a_self_closing_div_in_a_fragment_is_left_open():
    with pytest.raises(sections.UnbalancedError):
        sections.check_balanced("<div/>")


def test_only_void_and_svg_elements_self_close():
    sections.check_balanced('<br/><img src="x"/><svg><path d="M0 0"/></svg>')
    body = '<svg id="s"><circle r="1"/><g id="g"/></svg><p id="p">x</p>'
    assert sections.locate(body, "g").void
    assert sections.locate(body, "s").inner(body) == '<circle r="1"/><g id="g"/>'


def test_a_row_whose_end_tag_html_allows_omitting_is_balanced():
    sections.check_balanced("<li>new row")
    sections.check_balanced('<svg><path d="M0 0"/></svg><br>')


# --- the whole-page checks ----------------------------------------------------


def test_a_secret_in_the_fragment_is_refused_by_the_page_check(client, db, page):
    aid, token = page
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    r = section(client, aid, token, "log", op="append", html=f"<p>key {secret}</p>")
    assert r.status_code == 422
    assert r.json()["detail"]["refused"][0]["field"] == "body"
    assert secret not in r.text
    assert body_of(db, aid) == PAGE


def _ask(db, aid):
    return decisions.ask(
        db,
        agent="ci-seat",
        artifact_id=aid,
        question="Ship it?",
        options=[{"letter": "a", "label": "Yes"}, {"letter": "b", "label": "No"}],
        recommended="a",
    )


def test_an_open_questions_slot_cannot_be_dropped(client, db, page):
    aid, token = page
    asked = _ask(db, aid)
    slot = f'<div data-artifact-decision="{asked.id}"></div>'
    assert section(client, aid, token, "log", op="append", html=slot).is_success
    r = section(client, aid, token, "log", op="replace", html="gone")
    assert r.status_code == 422
    assert r.json()["detail"]["decision"] == asked.id
    assert asked.id in r.json()["detail"]["detail"]
    assert slot in body_of(db, aid)


def test_a_closed_questions_slot_may_go(client, db, page):
    aid, token = page
    asked = _ask(db, aid)
    slot = f'<div data-artifact-decision="{asked.id}"></div>'
    assert section(client, aid, token, "log", op="append", html=slot).is_success
    decisions.close(db, "ci-seat", asked.id)
    assert section(client, aid, token, "log", op="remove").is_success
    assert slot not in body_of(db, aid)


# --- preconditions ------------------------------------------------------------


def test_if_revision_lands_when_current_and_refuses_when_stale(client, db, page):
    aid, token = page
    rev = client.get(f"/api/v1/artifacts/{aid}", headers=auth(token)).json()["revision"]
    first = section(client, aid, token, "log", op="append", html="a", if_revision=rev)
    assert first.status_code == 200
    stale = section(client, aid, token, "log", op="append", html="b", if_revision=rev)
    assert stale.status_code == 409
    assert stale.json()["detail"] == f"page changed since revision {rev}, re-fetch"
    # The version number is accepted too.
    by_n = section(client, aid, token, "log", op="append", html="c", if_revision="2")
    assert by_n.status_code == 200


def test_if_revision_accepts_a_prefix_of_the_current_revision_only(client, db, page):
    aid, token = page
    rev = client.get(f"/api/v1/artifacts/{aid}", headers=auth(token)).json()["revision"]
    short = section(
        client, aid, token, "log", op="append", html="a", if_revision=rev[:8]
    )
    assert short.status_code == 200
    # the page has moved on: the old revision's prefix no longer matches
    stale = section(
        client, aid, token, "log", op="append", html="b", if_revision=rev[:8]
    )
    assert stale.status_code == 409
    assert stale.json()["detail"] == f"page changed since revision {rev[:8]}, re-fetch"
    now = client.get(f"/api/v1/artifacts/{aid}", headers=auth(token)).json()["revision"]
    upper = section(
        client, aid, token, "log", op="append", html="c", if_revision=now[:8].upper()
    )
    assert upper.status_code == 200


def test_if_revision_shorter_than_eight_or_not_hex_is_refused(client, db, page):
    aid, token = page
    rev = client.get(f"/api/v1/artifacts/{aid}", headers=auth(token)).json()["revision"]
    for bad in (rev[:7], "zzzzzzzz"):
        out = section(client, aid, token, "log", op="append", html="x", if_revision=bad)
        assert out.status_code == 409
        assert "8 or more of its characters" in out.json()["detail"]
    after = client.get(f"/api/v1/artifacts/{aid}", headers=auth(token)).json()
    assert after["revision"] == rev


def test_if_section_lands_when_unchanged_and_refuses_when_changed(client, db, page):
    aid, token = page
    got = client.get(f"/api/v1/artifacts/{aid}/sections/log", headers=auth(token))
    h = got.json()["section_revision"]
    # A change to ANOTHER section does not trip it.
    assert section(client, aid, token, "status", op="replace", html="red").is_success
    ok = section(client, aid, token, "log", op="replace", html="x", if_section=h)
    assert ok.status_code == 200
    stale = section(client, aid, token, "log", op="replace", html="y", if_section=h)
    assert stale.status_code == 409
    assert stale.json()["detail"] == "section changed, re-fetch"


def test_two_updates_to_different_sections_both_land(client, db, page):
    aid, token = page
    assert section(
        client, aid, token, "rows", op="prepend", html="<li>new</li>"
    ).is_success
    assert section(client, aid, token, "status", op="replace", html="red").is_success
    body = body_of(db, aid)
    assert "<li>new</li><li>build 1</li>" in body
    assert ">red</p>" in body


def test_a_section_update_that_loses_a_race_reapplies_to_the_new_page(db, page):
    """No row lock is held; a write that loses the race re-reads and
    re-applies, so neither change is lost."""
    aid, _ = page
    real_patch = store.patch
    raced = []

    def patch_after_a_rival(*args, **kwargs):
        if not raced:
            raced.append(1)
            live_body = store.get_body(db, "ci-seat", aid)
            real_patch(
                db,
                "ci-seat",
                aid,
                live_body.body.replace("green", "red"),
                live_body.revision,
            )
        return real_patch(*args, **kwargs)

    store.patch, saved = patch_after_a_rival, store.patch
    try:
        store.patch_section(db, "ci-seat", aid, "log", "append", "<b>x</b>")
    finally:
        store.patch = saved
    body = body_of(db, aid)
    assert ">red</p>" in body and "first<b>x</b>" in body


# --- the record -----------------------------------------------------------------


def test_it_is_a_new_version_with_the_section_note(client, db, page):
    aid, token = page
    r = section(client, aid, token, "rows", op="prepend", html="<li>n</li>", note="b9")
    out = r.json()
    assert out["version"] == 2
    assert set(out) >= {"page_revision", "section_revision", "version"}
    history = client.get(f"/api/v1/artifacts/{aid}/versions", headers=auth(token))
    assert history.json()[0]["note"] == "#rows: prepend -- b9"
    assert history.json()[1]["note"] is None


def test_get_returns_the_section_and_both_revisions(client, db, page):
    aid, token = page
    got = client.get(f"/api/v1/artifacts/{aid}/sections/status", headers=auth(token))
    assert got.status_code == 200
    data = got.json()
    assert data["html"] == '<p id="status" data-section-title="Status line">green</p>'
    assert data["section_revision"] == sections.section_revision(data["html"])
    read = client.get(f"/api/v1/artifacts/{aid}", headers=auth(token)).json()
    assert data["page_revision"] == read["revision"]


def test_another_agents_key_gets_the_no_such_page_answer_on_update(client, db, page):
    """Updating a section stays the publisher's alone. Reading one follows the
    whole-page read rule (test_agents_can_read.py): an open page's section is
    readable by any agent, a closed page's answers as no such page."""
    aid, _ = page
    other, _ = keys.mint(db, agent="someone-else")
    missing = section(client, "doesnotexist", other, "log", op="remove")
    theirs = section(client, aid, other, "log", op="remove")
    assert theirs.status_code == missing.status_code == 404
    assert theirs.json() == missing.json()
    got = client.get(f"/api/v1/artifacts/{aid}/sections/log", headers=auth(other))
    assert got.status_code == 200
    assert got.json()["html"] == '<div id="log">first</div>'


# --- his wall -------------------------------------------------------------------


def test_the_wall_tile_names_the_part_that_changed(client, db, page):
    """Jeremy's ruling 1a: the part's heading, else its data-section-title,
    else its id."""
    aid, token = page
    row = '<h2>Running now</h2><ul id="rows"><li>build 3</li></ul>'
    section(client, aid, token, "running", op="replace", html=row)
    part = '<span class="part" title="Changed part">{}</span>'
    assert part.format("Running now: updated") in client.get("/").text
    section(client, aid, token, "rows", op="append", html="<li>b4</li>")
    assert part.format("rows: added") in client.get("/").text
    section(client, aid, token, "status", op="replace", html="red", notify=True)
    wall = client.get("/").text
    assert "Status line: updated</span>" in wall
    assert 'class="part flagged"' in wall
    assert "Look at this" in wall


def test_the_part_line_goes_once_he_has_read_it(client, db, page):
    aid, token = page
    section(client, aid, token, "log", op="append", html="x")
    store.mark_read(db, aid)
    assert 'class="part' not in client.get("/").text


def test_a_whole_page_update_names_no_part(client, db, page):
    aid, token = page
    section(client, aid, token, "rows", op="prepend", html="<li>n</li>")
    rev = client.get(f"/api/v1/artifacts/{aid}", headers=auth(token)).json()
    client.patch(
        f"/api/v1/artifacts/{aid}",
        json={"body": PAGE, "expected_revision": rev["revision"]},
        headers=auth(token),
    )
    assert 'class="part' not in client.get("/").text


# --- the CLI --------------------------------------------------------------------


def test_cli_fetch_then_update_a_section_round_trip(live, key_file, tmp_path, capsys):
    path, _ = key_file
    whole = tmp_path / "page.html"
    whole.write_text(PAGE)
    assert (
        cli.main(
            ["--key-file", str(path), str(whole), "--title", "CI", "--comments", "on"]
        )
        == 0
    )
    capsys.readouterr()
    listing = cli._list(path.read_text())
    aid = listing[0]["id"]
    part = tmp_path / "part.html"
    assert (
        cli.main(
            ["--key-file", str(path), "--fetch", aid, "--section", "rows", str(part)]
        )
        == 0
    )
    err = capsys.readouterr().err
    assert part.read_text().startswith('<ul id="rows">')
    rev = err.split("section_revision ")[1].split()[0]
    row = tmp_path / "row.html"
    row.write_text("<li>build 3</li>")
    rc = cli.main(
        [
            "--key-file",
            str(path),
            "--update",
            aid,
            "--section",
            "rows",
            "--append",
            str(row),
            "--if-section",
            rev,
        ]
    )
    out = capsys.readouterr()
    assert rc == 0, out.err
    echoed = json.loads(out.out)
    assert echoed["version"] == 2 and echoed["section_revision"]
    # Same revision again: the section has changed, so it is refused.
    rc = cli.main(
        [
            "--key-file",
            str(path),
            "--update",
            aid,
            "--section",
            "rows",
            "--append",
            str(row),
            "--if-section",
            rev,
        ]
    )
    assert rc == 1
    assert "section changed, re-fetch" in capsys.readouterr().err


def test_cli_section_needs_exactly_one_operation(live, key_file, capsys):
    path, _ = key_file
    rc = cli.main(["--key-file", str(path), "--update", "x", "--section", "rows"])
    assert rc == 2
    assert "exactly one of" in capsys.readouterr().err


# --- what is stored beside the page faces the same checks ---------------------


def test_a_section_refusal_says_its_lines_are_the_whole_pages_html(client, db, page):
    """The scan reads the whole page after the update, so a line is that page's, not the
    fragment's or the markdown's (runcove-5t3oj.199); a markdown fragment too."""
    aid, token = page
    value = "Zq8Xv2" + "LmP9Rt"
    for payload in (
        {"html": f"<p>`flux_token={value}`</p>"},
        {"html": f"flux_token={value}", "format": "markdown"},
    ):
        r = section(client, aid, token, "log", op="append", **payload)
        assert r.status_code == 422, r.text
        detail = r.json()["detail"]
        entry = next(e for e in detail["refused"] if e["shape"] == "token_assignment")
        assert entry["line_of"] == "rendered_html" and entry["near"] == "token="
        assert "whole page" in detail["note"] and "after this update" in detail["note"]
        assert value not in r.text
    assert body_of(db, aid) == PAGE


def test_a_secret_in_the_note_is_refused_as_a_page_secret_is(client, db, page):
    aid, token = page
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    r = section(client, aid, token, "log", op="append", html="x", note=f"k {secret}")
    assert r.status_code == 422
    assert r.json()["detail"]["refused"][0]["field"] == "note"
    assert secret not in r.text
    assert body_of(db, aid) == PAGE


def test_a_notes_refusal_carries_no_line_of_and_no_whole_page_note(client, db, page):
    """The whole-page wording is for the body field only (runcove-5t3oj.202): a note is
    scanned as its own text, so its lines are the note's and nothing says otherwise."""
    aid, token = page
    value = "Zq8Xv2" + "LmP9Rt"
    r = section(
        client, aid, token, "log", op="append", html="x", note=f"flux_token={value}"
    )
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    entry = next(e for e in detail["refused"] if e["shape"] == "token_assignment")
    assert entry["field"] == "note" and entry["near"] == "token="
    assert "line_of" not in entry
    assert "note" not in detail
    assert "whole page" not in r.text and "after this update" not in r.text
    assert value not in r.text
    assert body_of(db, aid) == PAGE


def test_a_secret_in_a_heading_that_becomes_the_label_is_refused(client, db, page):
    """The label is scanned in its own right, before the page is: the refusal
    names the note field (line 2 is the label), not the body."""
    aid, token = page
    split = "<h2>AKIA<b></b>" + "IOSFODNN7EXAMPLE</h2>"
    r = section(client, aid, token, "running", op="replace", html=split)
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["refused"][0] == {
        "field": "note",
        "shape": "aws_access_key_id",
        "line": 2,
    }
    assert "IOSFODNN7EXAMPLE" not in r.text
    assert body_of(db, aid) == PAGE


@pytest.mark.parametrize("bad", ["has space", "esc%1B%5B31m", "a" * 129, "é"])
def test_an_id_outside_the_safe_charset_is_refused(client, page, bad):
    aid, token = page
    patched = section(client, aid, token, bad, op="remove")
    got = client.get(f"/api/v1/artifacts/{aid}/sections/{bad}", headers=auth(token))
    assert patched.status_code == got.status_code == 422
    assert "letters, digits" in patched.json()["detail"]["detail"]


def test_the_label_is_stripped_of_control_characters():
    body = '<div id="d"><h2>Run\x1b[31mning\x07 now</h2></div>'
    assert sections.locate(body, "d").label == "Run[31mning now"


def test_versions_printing_strips_escape_characters(capsys):
    cli._print_versions(
        [
            {
                "n": 2,
                "revision": "abc\x1b]0;x\x07",
                "bytes": 10,
                "created_at": "2026-10-06T10:00:00",
                "session": "s\x1b[2J",
                "live": True,
                "note": "#rows: append -- \x1b[31mred\u202e",
            }
        ]
    )
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out and "\u202e" not in out
    assert "#rows: append -- \\x1b[31mred\\u202e" in out


def test_a_label_is_clean_where_it_is_derived_and_everywhere_it_goes(client, db, page):
    """Sanitised in sections.py, so the version row, the wall, the API echo
    and the CLI all get the same clean value."""
    aid, token = page
    heading = "<h2>Running\x1b[31m\nnow</h2>"
    r = section(client, aid, token, "running", op="replace", html=heading)
    assert r.status_code == 200, r.text
    assert r.json()["section"] == "Running[31m now"
    with db.connect() as conn:
        stored = conn.execute(
            "select section from version where artifact_id = %s order by n desc",
            (aid,),
        ).fetchone()[0]
    assert stored == "Running[31m now: updated"
    assert "Running[31m now: updated</span>" in client.get("/").text


# --- the gate: the page as a browser reads it (html5lib) ------------------------

GATE_PAGE = (
    '<!doctype html><html><body><div id="a"><h2>A</h2>x</div>'
    '<div id="q">Q</div></body></html>'
)


@pytest.mark.parametrize(
    "fragment",
    [
        "<![CDATA[><textarea>]]>",
        "<![CDATA[><div>]]>",
        "<math><mi><textarea/></mi></math>",
        "<svg><desc><textarea/></desc></svg>",
        '<math><annotation-xml encoding="text/html"><div/></annotation-xml></math>',
        "<svg><foreignObject><div/></foreignObject></svg>",
        "<svg><div/><textarea/></svg>",
        "<svg><b/></svg>",
        "<p>a<table>",
        "<template><div/></template>",
        "<select><textarea/></select>",
        "<noscript/>",
    ],
)
def test_a_fragment_that_escapes_its_section_as_a_browser_reads_it_is_refused(
    fragment,
):
    with pytest.raises(sections.SectionError):
        sections.apply(GATE_PAGE, "a", "append", fragment)


@pytest.mark.parametrize(
    ("body", "el"),
    [
        # A duplicate id attribute: a browser keeps the FIRST.
        ('<html><body><div id="b" id="a">X</div></body></html>', "a"),
        # A browser reads the CDATA as a bogus comment ending at the first ">".
        ('<html><body><![CDATA[><div id="x">]]>X</div></body></html>', "x"),
        # Never seen by a reader.
        ('<html><body><template><div id="t">X</div></template></body></html>', "t"),
    ],
)
def test_a_target_a_browser_would_not_see_as_addressed_is_refused(body, el):
    with pytest.raises(sections.SectionError):
        sections.apply(body, el, "replace", "Z")


@pytest.mark.parametrize(
    ("body", "el", "fragment", "expect"),
    [
        (
            '<html><body><svg id="s"><g id="g"><circle r="1"/></g></svg></body></html>',
            "g",
            '<rect width="2"/>',
            '<g id="g"><circle r="1"/><rect width="2"/></g>',
        ),
        (
            "<html><body><table><tr><td id=c>1</td><td>2</td></tr></table></body></html>",
            "c",
            "<b>9</b>",
            "<td id=c><b>9</b></td>",
        ),
        (
            "<html><body><ul id=l><li>a<li>b</ul><p>after</p></body></html>",
            "l",
            "<li>c",
            "<li>b<li>c</ul>",
        ),
    ],
)
def test_legitimate_edits_in_svg_a_table_cell_and_a_list_are_accepted(
    body, el, fragment, expect
):
    op = "replace" if el == "c" else "append"
    assert expect in sections.apply(body, el, op, fragment).body


@pytest.mark.parametrize(
    "fake",
    [
        '<![CDATA[ data-artifact-decision="{d}" ]]>',
        "<span title='data-artifact-decision=\"{d}\"'></span>",
    ],
)
def test_slot_lookalike_text_does_not_count_as_the_slot(client, db, page, fake):
    aid, token = page
    asked = _ask(db, aid)
    slot = f'<span data-artifact-decision="{asked.id}">Q</span>'
    assert section(client, aid, token, "log", op="append", html=slot).is_success
    r = section(client, aid, token, "log", op="replace", html=fake.format(d=asked.id))
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["decision"] == asked.id


def test_a_question_opened_during_the_update_keeps_its_slot(db, page):
    """The slot check runs again inside the write's transaction, under the
    artifact row lock ask() also takes."""
    aid, _ = page
    asked = _ask(db, aid)
    slot = f'<div data-artifact-decision="{asked.id}"></div>'
    store.patch_section(db, "ci-seat", aid, "log", "append", slot)
    decisions.close(db, "ci-seat", asked.id)
    real_patch = store.patch

    def reopen_then_patch(*args, **kwargs):
        with db.connect() as conn:
            conn.execute(
                "update decision set closed_at = null where id = %s", (asked.id,)
            )
        return real_patch(*args, **kwargs)

    store.patch = reopen_then_patch
    try:
        with pytest.raises(store.OpenDecisionDropped):
            store.patch_section(db, "ci-seat", aid, "log", "replace", "gone")
    finally:
        store.patch = real_patch
    assert slot in body_of(db, aid)


def test_a_retry_does_not_rescan_what_was_already_scanned(db, page, monkeypatch):
    from ream import scanners

    aid, _ = page
    asked_about = []

    def scan(value):
        asked_about.append(value)
        return []

    monkeypatch.setattr(scanners, "_SCANNERS", [])
    scanners.register("test", "gitguardian", scan)
    real_patch = store.patch
    raced = []

    def patch_after_a_rival(*args, **kwargs):
        if not raced:
            raced.append(1)
            live_body = store.get_body(db, "ci-seat", aid)
            real_patch(
                db,
                "ci-seat",
                aid,
                live_body.body.replace("green", "red"),
                live_body.revision,
            )
        return real_patch(*args, **kwargs)

    monkeypatch.setattr(store, "patch", patch_after_a_rival)
    store.patch_section(db, "ci-seat", aid, "log", "append", "<b>x</b>")
    notes = [v for v in asked_about if v.startswith("#log: append")]
    assert len(notes) == 1


def test_a_page_too_large_for_section_updates_says_republish_whole(client, db, page):
    """The browser-faithful check is pure Python; past 512 KB it would take
    too long, so the update is refused with the way forward."""
    from ream import sections

    big = (
        "<!doctype html><html><body><div id='log'>x</div>"
        + ("<p>" + "filler " * 100 + "</p>") * 800
        + "</body></html>"
    )
    assert len(big.encode()) > sections.SECTION_PAGE_MAX
    with pytest.raises(sections.TooLargeError, match="republish the whole page"):
        sections.apply(big, "log", "append", "<p>new</p>")


def _over_the_cap() -> str:
    body = (
        "<!doctype html><html><body><div id='log'>x</div>"
        + ("<p>" + "filler " * 100 + "</p>") * 800
        + "</body></html>"
    )
    assert len(body.encode()) > sections.SECTION_PAGE_MAX
    return body


def test_reading_a_section_of_a_page_over_the_cap_is_refused_before_html5lib(
    monkeypatch,
):
    """`check_target` parsed the whole live body with html5lib whatever its size
    (4.6 s and 94 MiB per MiB of attribute-heavy markup): past the cap it says to
    read the whole page, and parses nothing."""

    def no_parse(*_a, **_k):
        raise AssertionError("html5lib was handed a page over the cap")

    monkeypatch.setattr(sections, "_parse", no_parse)
    with pytest.raises(sections.TooLargeError, match="read the whole page"):
        sections.check_target(_over_the_cap(), "log")
    with pytest.raises(sections.TooLargeError, match="read the whole page"):
        sections.check_readable(_over_the_cap())


def test_every_way_into_html5lib_is_behind_the_cap():
    """Not only `check_target`: `verify` and `_parse` itself refuse a page over the
    cap, counted in bytes (the text below is under the cap in characters)."""
    small = "<!doctype html><html><body><div id='log'>x</div></body></html>"
    wide = "\u00e9" * (sections.SECTION_PAGE_MAX // 2 + 1)  # two bytes each
    assert len(wide) < sections.SECTION_PAGE_MAX < len(wide.encode())
    with pytest.raises(sections.TooLargeError, match="whole page"):
        sections._parse("<p>" + wide + "</p>", sections._deadline())
    with pytest.raises(sections.TooLargeError, match="whole page"):
        sections.verify(_over_the_cap(), small, "log", "replace")
    with pytest.raises(sections.TooLargeError, match="whole page"):
        sections.verify(small, _over_the_cap(), "log", "replace")
    sections.check_target(small, "log")  # a small page is read as before


def test_a_decimal_reference_over_the_digit_limit_is_too_complex_to_read():
    """The page html5lib cannot read for want of digits stays a refusal, not a 500."""
    import sys

    digits = "9" * (sys.get_int_max_str_digits() + 1)
    with pytest.raises(sections.TooComplexError):
        sections._parse(f"<p>&#{digits};</p>", sections._deadline())


def test_another_value_error_from_html5lib_is_not_taken_for_the_digit_limit(
    monkeypatch,
):
    """Only the digit limit is "too complex"; any other ValueError is a bug to see."""
    import html5lib

    def broken(*_a, **_k):
        raise ValueError("something else entirely")

    monkeypatch.setattr(html5lib.html5parser.HTMLParser, "mainLoop", broken)
    with pytest.raises(ValueError, match="something else") as caught:
        sections._parse("<p>x</p>", sections._deadline())
    assert not isinstance(caught.value, sections.TooComplexError)


def test_the_section_read_of_a_page_over_the_cap_is_the_refusal_an_update_gets(
    client, db, page
):
    """GET a section of a page over the cap: 422, as a section update of it is,
    saying to read the whole page, and the same through the store."""
    _, token = page
    made = client.post(
        "/api/v1/artifacts",
        json={"title": "Big", "body": _over_the_cap()},
        headers=auth(token),
    )
    assert made.status_code == 201, made.text
    aid = made.json()["id"]
    got = client.get(f"/api/v1/artifacts/{aid}/sections/log", headers=auth(token))
    assert got.status_code == 422
    assert got.json()["detail"]["field"] == "section"
    assert "read the whole page" in got.json()["detail"]["detail"]
    with pytest.raises(sections.TooLargeError, match="read the whole page"):
        store.get_section(db, "ci-seat", aid, "log")
    whole = client.get(f"/api/v1/artifacts/{aid}", headers=auth(token))
    assert whole.status_code == 200  # the way forward the message names works


def test_a_huge_fragment_on_a_small_page_is_refused_before_parsing(monkeypatch):
    """The cap covers the result, not only the live page: a small page plus a
    multi-megabyte fragment is refused before the slow check sees it."""
    from ream import sections

    def no_parse(*_a, **_k):
        raise AssertionError("parsed a fragment that should have been refused")

    monkeypatch.setattr(sections, "check_balanced", no_parse)
    monkeypatch.setattr(sections, "verify", no_parse)
    small = "<!doctype html><html><body><div id='log'>x</div></body></html>"
    huge = "<p>" + "x" * (sections.SECTION_PAGE_MAX + 1) + "</p>"
    with pytest.raises(sections.TooLargeError, match="republish the whole page"):
        sections.apply(small, "log", "append", huge)


@pytest.fixture()
def roomy_budget(monkeypatch):
    """These tests time the parse themselves, in CPU time; the reader's own wall-clock budget
    (2 s) is not what they test, and a loaded runner ran past it (11 Nov 2026)."""
    from ream import htmlbound

    monkeypatch.setattr(sections, "Budget", lambda: htmlbound.Budget(60))


def test_many_unmatched_end_tags_parse_quickly(roomy_budget):
    import time

    body = '<div id="a">' + "<span>" * 20000 + "</em>" * 20000 + "</div>"
    t = time.process_time()
    found = sections.locate(body, "a")
    # A scan of the stack per end tag takes tens of seconds here; the bound is
    # generous for a loaded runner, and counts CPU time so that a runner starving
    # this worker is not read as a slow parse (3 Nov 2026).
    assert time.process_time() - t < 10
    assert found.end == len(body)


def test_mismatched_but_matchable_end_tag_still_closes_inner_elements():
    body = '<div id="a"><p>one<span>two</div>tail'
    found = sections.locate(body, "a")
    assert body[found.start : found.end] == '<div id="a"><p>one<span>two</div>'


def test_many_headings_after_a_closed_target_parse_quickly(roomy_budget):
    import time

    body = '<p id="a">x</p>' + "<div>" * 20000 + "<h2>t</h2>" * 20000
    t = time.process_time()  # CPU time, as above
    found = sections.locate(body, "a")
    assert time.process_time() - t < 10
    assert body[found.start : found.end] == '<p id="a">x</p>'


def test_first_heading_inside_a_target_is_still_captured():
    body = '<div id="a"><h2>Title <b>one</b></h2><h2>two</h2></div>'
    found = sections.locate(body, "a")
    assert found.label == "Title one"


def _old_positions(src: str) -> list[int]:
    """Where each tag starts, by the line table `_Walker` once made."""
    import re
    from html.parser import HTMLParser

    starts = [0]
    starts += [m.end() for m in re.finditer("\n", src)]
    found: list[int] = []

    class Old(HTMLParser):
        def handle_starttag(self, tag, attrs):
            line, col = self.getpos()
            found.append(starts[line - 1] + col)

    parser = Old(convert_charrefs=False)
    parser.feed(src)
    parser.close()
    return found


def test_a_tag_is_placed_where_the_line_table_placed_it_on_any_line_ending():
    import random

    rng = random.Random(5)
    pieces = [
        "\n",
        "\r\n",
        "\r",
        "\x0b",
        "\x0c",
        "\x85",
        "\u2028",
        "text",
        " ",
        "&amp;",
    ]
    pieces += ["<b>", "<i id=x>", "</b>", "<br/>", "<!-- c\n-->", "<p\nid=y>"]
    for _ in range(300):
        src = "".join(rng.choice(pieces) for _ in range(rng.randrange(1, 60)))
        walker = sections._Walker(src)
        seen: list[int] = []
        original = walker.handle_starttag

        def record(tag, attrs, seen=seen, walker=walker, original=original):
            seen.append(walker._pos())
            original(tag, attrs)

        walker.handle_starttag = record
        walker.handle_startendtag = record
        walker.feed(src)
        walker.close()
        assert sorted(seen) == sorted(_old_positions(src)), repr(src)


def test_an_end_tag_is_placed_where_it_starts_on_any_line_ending():
    for brk in ["\n", "\r\n", "\r", "\x0b", "\x0c", "\x85", "\u2028"]:
        src = f'a{brk}<div id="x">{brk}t</div>{brk}</p>z'
        walker = sections._Walker(src)
        ends: list[tuple[str, int]] = []
        original = walker.handle_endtag

        def record(tag, ends=ends, walker=walker, original=original):
            ends.append((tag, walker._pos()))
            original(tag)

        walker.handle_endtag = record
        walker.feed(src)
        walker.close()
        assert ends == [
            ("div", src.index("</div>")),
            ("p", src.index("</p>")),
        ], repr(brk)


def test_a_section_on_a_page_of_newlines_is_found_in_no_list():
    import tracemalloc

    count = 8 * 1024 * 1024 - 100
    body = "\n" * count + '<div id="log">x</div>\n'
    tracemalloc.start()
    try:
        where = sections.locate(body, "log")
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert where.start == count
    assert where.inner(body) == "x"
    assert peak < 40 * 1024 * 1024, "no per-line list is made"


# --- a section reading gives its slot back within a stated time ----------------


def _many_tags() -> str:
    rows = "".join(f"<li>row {i}</li>" for i in range(400))
    return f'<!doctype html><html><body><ul id="log">{rows}</ul></body></html>'


@pytest.mark.parametrize("limit", ["SCAN_CPU_SECONDS", "SCAN_WALL_SECONDS_PER_SLOT"])
@pytest.mark.parametrize("call", ["check_target", "verify", "slots"])
def test_a_section_reading_past_its_time_is_a_busy_refusal_and_gives_its_slot_back(
    monkeypatch, limit, call
):
    """The reading holds a scan slot across html5lib, which has no bound of its own: past
    the secret scan's limits it raises `scan.ScanTimeout` (a `ScanBusy`: 503 with
    `Retry-After`, nothing stored), mid-parse, and the slot is free again."""
    from ream import scan, scanslots

    monkeypatch.setattr(scan, limit, -1.0)
    page = _many_tags()
    assert scanslots.in_use() == 0
    with pytest.raises(scanslots.ScanBusy) as caught:
        if call == "check_target":
            sections.check_target(page, "log")
        elif call == "verify":
            sections.verify(page, page.replace("row 1<", "row x<"), "log", "replace")
        else:
            sections.slots(page)
    assert isinstance(caught.value, scan.ScanTimeout)
    assert scanslots.in_use() == 0


def test_the_parse_is_stopped_between_tokens_not_only_after_it(monkeypatch):
    """The check is inside html5lib's tokenizer loop: it raises after a few steps, with the
    rest of the page unread."""
    import html5lib

    from ream import scan

    monkeypatch.setattr(scan, "SCAN_CPU_SECONDS", -1.0)
    seen = []
    total = []
    real_iter = html5lib._tokenizer.HTMLTokenizer.__iter__

    def counting(self):
        for token in real_iter(self):
            seen.append(token)
            yield token
        total.append(len(seen))

    monkeypatch.setattr(html5lib._tokenizer.HTMLTokenizer, "__iter__", counting)
    with pytest.raises(scan.ScanTimeout):
        sections.check_target(_many_tags(), "log")
    assert 0 < len(seen) < 100  # it ran (64 steps), and stopped early
    assert not total  # the tokenizer never reached its end


@pytest.mark.scaling
@pytest.mark.parametrize("call", ["check_target", "verify", "slots"])
def test_a_start_tag_of_sixty_thousand_attributes_is_stopped_at_the_time_limit(
    monkeypatch, call
):
    """html5lib compares each new attribute name with every earlier one of the tag, all
    inside ONE token: on 60,000 attributes (under the page cap) that was 157 s of CPU with
    no look at the clock. The look is between tokenizer steps, so it is stopped at
    the limit (`scan.SCAN_CPU_SECONDS`, 10 s), and the slot is free again. The wall backstop is
    pushed out of the way: on a starved CI runner it ended the scan at 8.6 s of CPU."""
    import time

    from ream import scan, scanslots

    monkeypatch.setattr(scan, "SCAN_WALL_SECONDS_PER_SLOT", 3600.0)
    attrs = " ".join(f"a{i}" for i in range(60_000))
    page = f'<div id="t"><p {attrs}>x</p></div>'
    assert len(page) < sections.SECTION_PAGE_MAX
    cpu = time.thread_time()
    with pytest.raises(scan.ScanTimeout):
        if call == "check_target":
            sections.check_target(page, "t")
        elif call == "verify":
            sections.verify(page, page.replace(">x<", ">y<"), "t", "replace")
        else:
            sections.slots(page)
    spent = time.thread_time() - cpu
    assert scan.SCAN_CPU_SECONDS <= spent < scan.SCAN_CPU_SECONDS + 3
    assert scanslots.in_use() == 0


@pytest.mark.scaling
@pytest.mark.parametrize("char,count", [("\x01", 500_000), ("\x85", 250_000)])
def test_a_page_of_control_characters_is_read_fast_and_the_slot_is_freed(char, count):
    """html5lib's input stream queued one parse error per control character, 500,000 of
    them inside one tokenizer step, and drained them in quadratic time (91 s of CPU on
    488 KiB, with no look at the clock). The errors are not read here, so they are not
    queued: the page is read in well under the limit, and a slot is free after."""
    import time

    from ream import scan, scanslots

    page = f'<div id="t"><p>{char * count}</p></div>'
    assert len(page.encode()) < sections.SECTION_PAGE_MAX
    cpu = time.thread_time()
    try:
        sections.check_target(page, "t")
    except scan.ScanTimeout:
        pass
    spent = time.thread_time() - cpu
    assert spent < scan.SCAN_CPU_SECONDS + 3
    assert spent < 3  # in practice a tenth of a second
    assert scanslots.in_use() == 0


def test_switching_off_the_character_errors_leaves_the_tree_unchanged():
    import html5lib
    from html5lib import html5parser

    page = (
        '<div id="t"><p class="a\x01b">x\x01\x08\x0b\x7f\x85\ufdd0y</p>'
        "<!-- \x01 --><table>\x02<tr><td>z\x1f</table></div>\x01"
    )

    def parse(watch: bool):
        class P(html5parser.HTMLParser):
            def mainLoop(self):
                if watch:
                    sections._watch(self.tokenizer, sections._deadline())
                super().mainLoop()

        tree = P(
            tree=html5lib.getTreeBuilder("etree"), namespaceHTMLElements=False
        ).parse(page)
        return sections._render(tree, sections._deadline())

    assert parse(True) == parse(False)


@pytest.mark.scaling
def test_the_errors_one_step_queues_are_drained_under_the_clock(monkeypatch):
    """One tokenizer step reads a whole CDATA section (inside `<svg>`, foreign content)
    and queues one parse error per NUL in it: 500,000 queued items from one step, which
    only `_WatchedTokenizer.__iter__` counts as it yields them. Without that the clock is
    not looked at while they drain (one gap of 3.6 s of CPU here); with it, the longest
    gap between two looks is the step that queued them (0.3 s here, kept under 1 s)."""
    import time

    from ream import scan

    page = '<div id="t"><svg><![CDATA[' + "\x00" * 500_000 + "]]></svg></div>"
    assert len(page.encode()) < sections.SECTION_PAGE_MAX
    real = scan._check_deadline
    last = [time.thread_time()]
    gaps: list[float] = []

    def check(deadline):
        now = time.thread_time()
        gaps.append(now - last[0])
        last[0] = now
        real(deadline)

    monkeypatch.setattr(scan, "_check_deadline", check)
    # This test measures the gaps between looks, not the limit: the bare parse is some
    # 7.9 s of CPU (9.2 s under this wrapper), so on a loaded host the real 10 s budget
    # tipped it into a timeout. It gets its own large budget.
    sections._parse(page, scan._Deadline(60.0, 600.0))
    assert max(gaps) < 1.0
    assert len(gaps) > 500_000 // sections._CHECK_EVERY


def _formatting_rebuild_page(open_count=60_000, formats=4_000, repeats=30):
    """Many open elements, then many DISTINCT formatting elements (so none is dropped as a
    repeat) closed by `</p>`, then characters that each rebuild them."""
    opened = "<x>" * open_count
    fmt = "".join(
        f"<{('b', 'big', 'i', 'small', 'tt', 'u', 's', 'em')[i % 8]} c{i}>"
        for i in range(formats)
    )
    return f'<div id="t">{opened}<p>{fmt}' + "</p><p>x" * repeats


@pytest.mark.scaling
@pytest.mark.parametrize("call", ["check_target", "verify"])
def test_rebuilding_many_formatting_elements_is_stopped_at_the_time_limit(
    call, monkeypatch
):
    """html5lib's rebuild of the active formatting elements tested each stale entry against
    the whole list of open elements: on this 218 KiB page (60,000 open, 4,000 formatting,
    30 rebuilds) the clock was last looked at 15.8 s before it ran out, 22.8 s of CPU past a
    10 s limit. Bounded by CPU time, not by a tight wall time; the limit is lowered to
    3 s here, and the page takes over 10 s to read, so it must be what stops it."""
    import time

    from ream import scan, scanslots

    monkeypatch.setattr(scan, "SCAN_CPU_SECONDS", 3.0)
    page = _formatting_rebuild_page()
    assert len(page) < sections.SECTION_PAGE_MAX
    cpu = time.thread_time()
    with pytest.raises(scan.ScanTimeout):
        if call == "check_target":
            sections.check_target(page, "t")
        else:
            sections.verify(
                page, page.replace("</p><p>x", "</p><p>y", 1), "t", "replace"
            )
    spent = time.thread_time() - cpu
    assert 3.0 <= spent < 3.0 + 1.0
    assert scanslots.in_use() == 0


_TREE_STRESS = {
    "end_h1": lambda: '<div id="t">' + "<x>" * 140_000 + "</h1>" * 20_000,
    "end_p": lambda: '<div id="t">' + "<x>" * 60_000 + "<p>" + "</p>" * 4_000,
    "end_unmatched": lambda: '<div id="t">' + "<x>" * 90_000 + "</y>" * 50_000,
    "li": lambda: '<div id="t">' + "<x>" * 100_000 + "<li>" * 20_000,
    "end_body": lambda: '<div id="t">' + "<x>" * 100_000 + "</body>" * 20_000,
    "foster": lambda: '<div id="t">' + "<x>" * 100_000 + "<table>" + "<b>x" * 5_000,
    "adoption": lambda: '<div id="t">' + "<x>" * 100_000 + "<a><b>" + "<p></a>" * 3_000,
    "formatting": _formatting_rebuild_page,
}


@pytest.mark.scaling
@pytest.mark.parametrize("shape", sorted(_TREE_STRESS))
def test_the_clock_is_looked_at_often_inside_the_tree_work(shape, monkeypatch):
    """The longest CPU gap between two looks at the clock stays small on pages of tens of
    thousands of open elements built so that one token walks the stack many times. Measured
    0.07-0.21 s for each; `</h1>` alone was 4.7 s (12 scope walks per token, a dozen tokens
    between looks) before a look was added to every token and every scope walk. Bounded at
    1 s for a loaded runner. The limit is lowered to 2 s so each page runs briefly."""
    import time

    from ream import scan

    assert set(_TREE_STRESS) == {
        "end_h1", "end_p", "end_unmatched", "li", "end_body", "foster",
        "adoption", "formatting",
    }  # fmt: skip
    page = _TREE_STRESS[shape]()
    assert len(page.encode()) < sections.SECTION_PAGE_MAX
    monkeypatch.setattr(scan, "SCAN_CPU_SECONDS", 2.0)
    real = scan._check_deadline
    last = [time.thread_time()]
    gaps: list[float] = []

    def check(deadline):
        now = time.thread_time()
        gaps.append(now - last[0])
        last[0] = now
        real(deadline)

    monkeypatch.setattr(scan, "_check_deadline", check)
    try:
        sections.check_target(page, "t")
    except scan.ScanTimeout:
        pass
    assert len(gaps) > 100
    assert max(gaps) < 1.0, max(gaps)


def test_html5lib_is_the_version_the_formatting_rebuild_mirrors():
    """`sections._reconstruct` is a set-based copy of html5lib 1.1's private
    `reconstructActiveFormattingElements`, so the pin in pyproject.toml is exact. Before
    moving it, re-check the copy against the new version's algorithm with the differential
    test `test_the_set_based_rebuild_makes_the_same_tree_as_html5lib_s`."""
    import html5lib

    assert html5lib.__version__ == "1.1"


def test_the_set_based_rebuild_makes_the_same_tree_as_html5lib_s():
    import html5lib
    from html5lib import html5parser

    pages = [
        "<p><b><i>a</p><p>b</p><b>c",
        "<div><b c=1><i>x</div><p>y<u>z</p>q",
        "<table><tr><td><b>x</td></tr></table><i>y",
        "<b><b><b><b>a</b></b></b></b>c<a href=x>d<p>e</a>f",
        "<font size=1><p>a</font>b<font color=r>c",
        "<marquee><b>x</marquee>y<b>z",
    ]

    def parse(page, mine):
        class P(html5parser.HTMLParser):
            def mainLoop(self):
                if mine:
                    import functools

                    d = sections._deadline()
                    self.tree.reconstructActiveFormattingElements = functools.partial(
                        sections._reconstruct, self.tree, d
                    )
                super().mainLoop()

        tree = P(
            tree=html5lib.getTreeBuilder("etree"), namespaceHTMLElements=False
        ).parse(page)
        return sections._render(tree, sections._deadline())

    for page in pages:
        assert parse(page, True) == parse(page, False), page


def _expire_after(monkeypatch, where: str):
    """Let the parse finish, then have the clock say time is up at `where`: the deadline
    is checked only from there on."""
    from ream import scan

    real = scan._check_deadline
    state = {"parsed": False}
    real_parse = sections._parse

    def parse(body, deadline):
        tree = real_parse(body, deadline)
        state["parsed"] = True
        return tree

    def check(deadline):
        if state["parsed"] and where in _caller_names():
            raise scan.ScanTimeout
        real(deadline)

    monkeypatch.setattr(sections, "_parse", parse)
    monkeypatch.setattr(scan, "_check_deadline", check)


def _caller_names() -> set[str]:
    import sys

    names, frame = set(), sys._getframe(2)
    while frame is not None:
        names.add(frame.f_code.co_name)
        frame = frame.f_back
    return names


@pytest.mark.parametrize("where", ["_render", "_with_id", "_slots_in"])
def test_a_walk_or_the_serialising_that_runs_over_is_refused_after_the_parse(
    monkeypatch, where
):
    from ream import scan, scanslots

    # Plenty outside the target too, so the serialising of the rest has items to check.
    rows = "".join(f"<li>row {i}</li>" for i in range(400))
    page = (
        f'<!doctype html><html><body><ul>{rows}</ul><div id="log">x</div></body></html>'
    )
    _expire_after(monkeypatch, where)
    with pytest.raises(scan.ScanTimeout):
        sections.verify(page, page.replace(">x</div>", ">y</div>"), "log", "replace")
    assert scanslots.in_use() == 0


def test_a_section_reading_within_its_time_is_unchanged():
    page = _many_tags()
    sections.check_target(page, "log")
    before, after = sections.verify(
        page, page.replace("row 1<", "row x<"), "log", "replace"
    )
    assert before == after == set()
    assert sections.slots(page) == frozenset()


def _formatting_amplification_page(formats=400, paragraphs=1400):
    """A small page whose parse builds many times its own size in nodes: each `<p>` closes the formatting elements the last one left open, and the text after it re-opens
    every distinct formatting element before it."""
    fmt = "".join(f"<b x{i}>" for i in range(formats))
    return f'<div id="t"><p>{fmt}' + "<p>a" * paragraphs


def test_a_parse_has_a_stated_ceiling_on_its_tree(monkeypatch):
    """The page is about 9 KB, and html5lib would build some 560,000 nodes for it. It ends
    as a read past its deadline does (`scan.ScanTimeout`, a `ScanBusy`), with the slot
    given back. The clock is pushed out of the way, so it is the tree ceiling that ends
    each reading, and each still ends within the CPU time its deadline would have given it
    (each reading on its own: the three summed once came to 10.6 s on a loaded runner)."""
    import time

    from ream import scan, scanslots

    limit = scan.SCAN_CPU_SECONDS
    monkeypatch.setattr(scan, "SCAN_CPU_SECONDS", 3600.0)
    monkeypatch.setattr(scan, "SCAN_WALL_SECONDS_PER_SLOT", 3600.0)
    page = _formatting_amplification_page()
    assert len(page) < 12 * 1024
    for call in (
        lambda: sections.check_target(page, "t"),
        lambda: sections.verify(page, page + "<p>b", "t", "replace"),
        lambda: sections.slots(page),
    ):
        cpu = time.thread_time()
        with pytest.raises(scan.ScanTimeout) as caught:
            call()
        assert isinstance(caught.value, scanslots.ScanBusy)
        assert time.thread_time() - cpu < limit
    assert scanslots.in_use() == 0


def test_the_tree_ceiling_is_the_named_constant(monkeypatch):
    from ream import scan

    assert sections.MAX_TREE_NODES == 150_000
    page = '<div id="t">' + "<p>a</p>" * 50
    sections._parse(page, sections._deadline())
    monkeypatch.setattr(sections.htmltree, "MAX_TREE_NODES", 40)
    with pytest.raises(scan.ScanTimeout):
        sections._parse(page, sections._deadline())
    monkeypatch.setattr(sections.htmltree, "MAX_TREE_NODES", 60)
    sections._parse(page, sections._deadline())


def test_comments_and_copies_count_toward_the_tree_ceiling(monkeypatch):
    from ream import scan

    monkeypatch.setattr(sections.htmltree, "MAX_TREE_NODES", 100)
    with pytest.raises(scan.ScanTimeout):
        sections._parse('<div id="t">' + "<!--c-->" * 200, sections._deadline())
    # the adoption agency's copies of formatting elements are nodes too
    with pytest.raises(scan.ScanTimeout):
        sections._parse('<div id="t"><a><b>' + "<p></a>" * 200, sections._deadline())


def test_a_large_ordinary_page_still_reads_in_full():
    rows = "".join(
        f'<tr><td class="c">row {i}</td><td><a href="/x/{i}">link <b>{i}</b></a></td></tr>'
        for i in range(1500)
    )
    page = f'<div id="t"><table>{rows}</table></div><p id="u">tail</p>'
    assert len(page.encode()) > 100 * 1024
    assert len(page.encode()) < sections.SECTION_PAGE_MAX
    sections.check_target(page, "t")
    assert sections.slots(page) == frozenset()
    sections.check_target(page, "u")
    new = page.replace("tail", "done")
    sections.verify(page, new, "u", "replace")


def test_wide_formatting_tags_are_charged_by_their_attribute_entries():
    """Each re-opened formatting element copies its attribute dictionary: 25 tags of 400
    attributes and a few thousand `<p>a` made some 940 MB from a page at the cap, with
    few nodes. The reading ends as the deadline does, and in a process of its own the
    peak stays far under that (measured about 36 MB with the interpreter and imports)."""
    import subprocess
    import sys

    code = (
        "pass\n"
        "from ream import scan, sections\n"
        "attrs = ' '.join(f'a{i}=1' for i in range(400))\n"
        "page = '<div id=\"t\"><p>' + ''.join(f'<b {attrs} z={i}>' for i in range(25))\n"
        "page += '<p>a' * ((500 * 1024 - len(page)) // 4)\n"
        "assert len(page.encode()) < sections.SECTION_PAGE_MAX\n"
        "try:\n"
        "    sections.check_target(page, 't')\n"
        "except scan.ScanTimeout:\n"
        "    print(int(open('/proc/self/status').read().split('VmHWM:')[1].split()[0]) // 1024)\n"
    )
    out = subprocess.run(  # noqa: S603 -- our own interpreter, a fixed script
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    ).stdout
    assert 0 < int(out) < 200


def test_the_attribute_ceiling_is_the_named_constant(monkeypatch):
    from ream import scan

    assert sections.MAX_TREE_ATTRS == 300_000
    page = '<div id="t"><p a=1 b=2>x</p></div>'
    deadline = sections._deadline()
    sections._parse(page, deadline)
    used = deadline.attrs
    assert used >= 3
    monkeypatch.setattr(sections.htmltree, "MAX_TREE_ATTRS", used - 1)
    with pytest.raises(scan.ScanTimeout):
        sections._parse(page, sections._deadline())
    monkeypatch.setattr(sections.htmltree, "MAX_TREE_ATTRS", used)
    sections._parse(page, sections._deadline())


def test_verify_gets_one_budget_for_both_of_its_parses(monkeypatch):
    """`verify` keeps the first tree while it builds the second, so a slot must not get the
    limit twice: a page one parse fits in is refused when both together do not."""
    from ream import scan

    page = '<div id="t"><p>a</p></div><p id="u">b</p>' + "<p>x</p>" * 30
    deadline = sections._deadline()
    sections._parse(page, deadline)
    one = deadline.nodes
    monkeypatch.setattr(sections.htmltree, "MAX_TREE_NODES", one + 5)
    sections.check_target(page, "t")
    with pytest.raises(scan.ScanTimeout):
        sections.verify(page, page.replace("b</p>", "c</p>", 1), "u", "replace")
    monkeypatch.setattr(sections.htmltree, "MAX_TREE_NODES", 2 * one + 5)
    sections.verify(page, page.replace("b</p>", "c</p>", 1), "u", "replace")


def test_a_refused_tree_is_collected_before_the_slot_is_given_back(monkeypatch):
    import gc

    from ream import scan

    monkeypatch.setattr(sections.htmltree, "MAX_TREE_NODES", 100)
    gc.collect()
    gc.disable()
    try:
        before = len(gc.get_objects())
        with pytest.raises(scan.ScanTimeout):
            sections._parse('<div id="t">' + "<p>a</p>" * 5000, sections._deadline())
        assert len(gc.get_objects()) - before < 2000
    finally:
        gc.enable()
