"""The `question_as_text` warning: a page that asks the person something they cannot press.
What it must find is how offices really wrote it; what it must leave alone matters as much,
because a warning that is often wrong is not read."""

import re
import shlex
import time

import pytest
from fastapi.testclient import TestClient
from test_client import key_file, live  # noqa: F401

from ream import asktext, client, decide, decisions, keys, settings, store
from ream.app import create_gallery_app

SEAT = "ops-seat"


def _page(inner: str) -> str:
    return f"<!doctype html><html><head><title>Who may?</title></head><body>\n{inner}\n</body></html>"


@pytest.mark.parametrize(
    "inner",
    [
        "<h2>For Jeremy to decide</h2><ul><li>May such a key delete the VMs it made?</li></ul>",
        "<h2>Decisions for you</h2><h3>1. The key</h3><p>Where should it live?</p>",
        "<h2>Questions still open for Jeremy</h2><p>A. Does a request survive a stop?</p>",
        "<h2>Your decision</h2><p>Nights or all day?</p>",
        "<h3>What I need from you</h3><p>Is the price right?</p>",
        "<h2>Access</h2><p><b>Jeremy's two open questions</b></p><p>Keeps or ends?</p>",
        "<p>Jeremy: is Thursday soon enough?</p>",
        "<p>For Jeremy, once it runs: is Thursday soon enough?</p>",
        "<p>The copy is ready. Shall I switch it on tonight?</p>",
        "<p>Which one do you want?</p><p>Or do you want both?</p>",
        "<li>Where does the key live? (a) In the house. (b) With the provider.</li>",
        "<p>Where does the key live? a) In the house b) With the provider</p>",
        # A list or a fold that holds the question, or its options, is no answer to it.
        "<dl><dt>For Jeremy: which one?</dt><dd>(a) This. (b) That.</dd></dl>",
        "<h2>Decisions for you</h2><dl><dt>The key</dt><dd>In the house?</dd><dd>Ann.</dd></dl>",
        "<details><summary>Questions for you</summary><p>Go?</p><p>It costs 3.</p></details>",
        "<details><summary>For Jeremy: go?</summary></details><p>It costs 3.</p>",
        "<p>For Jeremy: go?</p><details><summary>Background</summary>It costs 3.</details>",
    ],
)
def test_a_question_put_to_the_person_is_found(inner):
    assert asktext.find(_page(inner)), inner


@pytest.mark.parametrize(
    "inner",
    [
        "<h1>Multi-host code that nobody calls: needed, or can it go?</h1>",
        "<h2>Is it safe to take out?</h2><p>Yes.</p>",
        "<p>How long is the VM away? Only for the last part.</p>",
        "<li>security: shall we keep the check? (a) Yes. (b) No.</li>",
        "<p>@wolff: shall we do it?</p>",
        "<li>M2, cove: raw bytes? (a) Yes, by Upgrade. (b) A listener of its own.</li>",
        "<p>One choice, for harland: which list shall we copy?</p>",
        "<li>yarrow, security. May we write the texts?</li>",
        "<h2>What we need from ch</h2><p>Is that all right with you?</p>",
        "<p>@security, please answer:</p><ul><li>May we use the folder?</li></ul>",
        "<p>For Jeremy, asked separately: should others see it?</p>",
        '<p>The box asks "Shall I stop web?" and waits.</p>',
        "<p>The box asks “Do you want to stop?” and waits.</p>",
        "<table><tr><td>Would you like us to improve your ranking?</td></tr></table>",
        "<pre>Shall I go on? [y/N]</pre>",
        "<p>Run <code>ask 'shall we go?'</code> first.</p>",
        "<form data-artifact-form='x'><p>Shall we go?</p><button>Yes</button></form>",
        '<h2>Decisions for you</h2><p>Go? <a href="https://chat.example/1">Open</a></p>',
        (
            '<h2>Decisions for you</h2><div><p>Go?</p><p>18 h <a href="https://chat.example/1">'
            "Open the card</a></p></div>"
        ),
        "<h2>Decisions for you</h2><p>None today.</p><h2>Costs</h2><p>Why so much?</p>",
        '<h2>Decisions for you</h2><div data-artifact-decision="x">Go or not?</div>',
        "<script>const a = b ? shall : 'may we?'</script>",
        "<!-- Jeremy: shall we? -->",
        "<p>Jeremy answered 18 Sep: (a) delete them, they are backed up?</p>",
        "<h2>Your questions</h2><p>For Jeremy: go?</p><dl><dd>Yes, on Monday.</dd></dl>",
        "<dl><dt>For Jeremy: does it survive a stop?<dd>Yes.<dt>For Jeremy: a loss?<dd>No.</dl>",
        "<details><summary>For Jeremy: does it survive?</summary><p>Yes.</p></details>",
        "<details><summary>For Jeremy: does it survive?</summary>Yes.</details>",
        "<p>For Jeremy: does it survive?</p><details><summary>Answer</summary>Yes.</details>",
    ],
)
def test_everything_else_is_left_alone(inner):
    assert asktext.find(_page(inner)) == [], inner


def test_with_no_owner_name_set_nobody_is_called_the_owner():
    with settings.override(owner_name="the owner"):
        assert asktext.find(_page("<p>the owner: may it go away?</p>")) == []
        assert asktext.find(_page("<h2>Decisions for you</h2><p>Go?</p>"))


def test_a_hostile_page_costs_little():
    for inner in ("“" * 2_000_000, "<p>? a) " * 200_000, "<h2>for you " * 100_000):
        began = time.thread_time()
        asktext.find(_page(inner))
        assert time.thread_time() - began < 5, inner[:9]


# --- as a publisher meets it ----------------------------------------------------------


@pytest.fixture()
def web(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    monkeypatch.setenv("REAM_GALLERY_ORIGIN", "https://artifacts.tenfourty.site")
    return TestClient(create_gallery_app(db), base_url="https://testserver")


@pytest.fixture()
def head(db):
    return {"Authorization": f"Bearer {keys.mint(db, SEAT)[0]}"}


ASKS = _page(
    "<h2>Decisions for you</h2>\n<p>Where should the off-site key live?</p>\n"
    "<p>Nights only, or all day?</p>"
)


def _warned(answer) -> list[dict]:
    assert answer.status_code in (200, 201), answer.text
    return [w for w in answer.json()["warnings"] if w["shape"] == asktext.SHAPE]


def _publish(web, head):
    return web.post(
        "/api/v1/pages",
        json={"title": "Board", "body": ASKS, "comments": "on"},
        headers=head,
    )


def test_a_publish_says_where_and_how_to_ask_it(web, head):
    (warning,) = _warned(_publish(web, head))
    assert warning["line"] == 3 and "also line 4" in warning["hint"]
    assert "Jeremy" in warning["hint"] and "ream ask" in warning["hint"]
    assert "off-site" not in warning["hint"], "never the page's own words"


def test_the_command_prints_it_and_what_it_says_works(
    db, live, key_file, tmp_path, capsys
):
    path, _ = key_file
    file = tmp_path / "page.html"
    file.write_text(ASKS)
    given = ["--key-file", str(path), str(file), "--title", "Board"]
    assert client.main([*given, "--comments", "on"]) == 0
    said = capsys.readouterr().err
    assert "warning: question_as_text at line 3" in said
    ask = shlex.split(re.search(r"`ream (ask [^`]+)`", said).group(1))
    assert decide.main(["--key-file", str(path), *ask]) == 0


def test_an_agent_with_an_office_is_sent_to_the_hub(web, head, monkeypatch):
    monkeypatch.setattr(asktext.hubpage, "office_of", lambda agent: "ops")
    (warning,) = _warned(_publish(web, head))
    assert "hub's ask" in warning["hint"] and "ream ask" not in warning["hint"]


def test_once_it_can_be_pressed_the_warning_goes(db, web, head):
    page = _publish(web, head).json()
    for question in ("Where should the off-site key live?", "Nights only, or all day?"):
        decisions.ask(
            db,
            agent=SEAT,
            artifact_id=page["id"],
            question=question,
            options=[{"letter": "a", "label": "x"}, {"letter": "b", "label": "y"}],
        )
    live = store.get_owned(db, SEAT, page["id"])
    done = web.patch(
        f"/api/v1/pages/{page['id']}",
        json={"body": ASKS + "\n", "expected_revision": live.revision},
        headers=head,
    )
    assert _warned(done) == []


def test_a_capital_in_front_names_an_agent_of_this_service(web, head):
    """The hint says to write `security: ...?`; at the start of a line that gets a capital."""

    def warned(line):
        body = {"title": "B", "body": _page(f"<p>{line}</p>"), "comments": "on"}
        return bool(_warned(web.post("/api/v1/pages", json=body, headers=head)))

    assert not warned("Security: shall we keep the check?")
    assert not warned("Ops-seat and security: shall we keep the check?")
    assert warned("Backups: shall we keep the check?")
    assert warned("Jeremy, security: shall we keep the check?")
