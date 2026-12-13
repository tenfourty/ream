"""`ream pdf` (runcove-5t3oj.159.3, slice 8): the PDF route from the command line.

Against the real app over real HTTP (the `live` server of `tests/test_client.py`), with the
browser faked as in `tests/test_pdf_api.py`; the refusals and retry rules against a scripted
opener, as `tests/test_screenshot_cli.py` does for pictures.
"""

import io
import json
import os
import stat
import urllib.error

import pytest
from test_client import (  # noqa: F401
    _BareServer,
    _recording_target,
    _redirector,
    key_file,
    live,
)
from test_pdf_api import a_pdf, browser  # noqa: F401
from test_renderwire_pdf import make_pdf

from ream import cli, client, clientlevel, keys, pdfs, renderwire, shots, store

TITLE = "Quarterly Secrets Board"
PAGE = (
    f"<!doctype html><html><head><title>{TITLE}</title></head><body>one</body></html>"
)
FAKE_KEY = "art_" + "k" * 30


@pytest.fixture()
def page(db, key_file):
    first = store.publish(db, "ops-seat", TITLE, PAGE)
    store.patch(db, "ops-seat", first.id, PAGE.replace("one", "two"), first.revision)
    return first.id


def run(path, *args) -> int:
    return client.pdf_main(["--key-file", str(path), *args])


# --- against the service ----------------------------------------------------------------


def test_it_saves_the_pdf_and_prints_only_its_numbers(
    live, key_file, page, browser, tmp_path, capsys
):
    path, _ = key_file
    out = tmp_path / "page.pdf"
    browser.answer = a_pdf(3)
    assert run(path, page, "--out", str(out)) == 0
    assert out.read_bytes() == make_pdf(3)
    said = capsys.readouterr()
    assert said.out == f"3 pages, {len(make_pdf(3))} bytes, v2, a4\n"
    assert said.err == ""
    assert browser.calls[-1][2] == renderwire.pdf_request("a4", "portrait", "light")
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_no_filename_or_title_is_printed(
    live, key_file, page, browser, tmp_path, capsys
):
    path, _ = key_file
    out = tmp_path / "chosen-name.pdf"
    assert run(path, page, "--out", str(out)) == 0
    said = capsys.readouterr()
    shown = said.out + said.err
    assert "Quarterly" not in shown and "Secrets" not in shown
    assert "chosen-name" not in shown and ".pdf" not in shown
    assert shown == f"2 pages, {len(make_pdf(2))} bytes, v2, a4\n"


def test_the_flags_reach_the_browser(live, key_file, page, browser, tmp_path, capsys):
    path, _ = key_file
    out = str(tmp_path / "p.pdf")
    browser.answer = renderwire.Pdf("pdf", make_pdf(1), pages=1)
    args = ["--version", "1", "--paper", "letter", "--orientation", "landscape"]
    assert run(path, page, *args, "--theme", "dark", "--out", out) == 0
    assert capsys.readouterr().out == f"1 pages, {len(make_pdf(1))} bytes, v1, letter\n"
    _, html, request = browser.calls[-1]
    assert "one" in html and "two" not in html
    assert request == renderwire.pdf_request("letter", "landscape", "dark")


def test_ream_pdf_runs_it(live, key_file, page, browser, tmp_path, monkeypatch):
    monkeypatch.setattr("sys.argv", ["ream"])  # `cli.main` rewrites it: restored after
    path, _ = key_file
    out = tmp_path / "p.pdf"
    with pytest.raises(SystemExit) as stop:
        cli.main(["pdf", page, "--key-file", str(path), "--out", str(out)])
    assert stop.value.code == 0
    assert out.read_bytes() == make_pdf(2)
    assert " pdf " in cli._help()


def test_another_agents_open_page_is_written(live, db, page, browser, tmp_path):
    token, _ = keys.mint(db, agent="other")
    other = tmp_path / "other-key"
    other.write_text(token)
    other.chmod(0o600)
    out = tmp_path / "p.pdf"
    assert run(other, page, "--out", str(out)) == 0
    assert out.read_bytes() == make_pdf(2)


def test_a_page_closed_to_agents_prints_the_refusal_and_writes_nothing(
    live, db, page, browser, tmp_path, capsys
):
    store.set_agents_can_read(db, page, False, agent="ops-seat")
    token, _ = keys.mint(db, agent="other")
    other = tmp_path / "other-key"
    other.write_text(token)
    other.chmod(0o600)
    out = tmp_path / "p.pdf"
    out.write_bytes(b"before")
    assert run(other, page, "--out", str(out)) == 1
    assert capsys.readouterr().err.strip() == "404 no such page"
    assert out.read_bytes() == b"before"
    assert browser.calls == []


def test_a_version_that_is_not_there_is_a_404_and_writes_nothing(
    live, key_file, page, browser, tmp_path, capsys
):
    path, _ = key_file
    out = tmp_path / "p.pdf"
    assert run(path, page, "--version", "99", "--out", str(out)) == 1
    assert capsys.readouterr().err.startswith("404 ")
    assert not out.exists() and browser.calls == []


@pytest.mark.parametrize(
    "args",
    [
        ["--paper", "a3"],
        ["--orientation", "diagonal"],
        ["--theme", "sepia"],
        ["--version", "x"],
        [],  # no --out
    ],
)
def test_bad_flags_are_usage_errors(tmp_path, args):
    out = [] if not args else ["--out", str(tmp_path / "p.pdf")]
    with pytest.raises(SystemExit) as stop:
        client.pdf_main(["page", *args, *out])
    assert stop.value.code == 2


def test_out_is_required(tmp_path, capsys):
    with pytest.raises(SystemExit) as stop:
        client.pdf_main(["page"])
    assert stop.value.code == 2
    assert "--out" in capsys.readouterr().err


# --- refusals and retries, against a scripted opener ----------------------------------------


class _Script:
    """Answers each open with the next `(status, headers, body)`."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.timeouts = []
        self.requests = []

    def open(self, request, timeout=None):
        self.timeouts.append(timeout)
        self.requests.append(request)
        status, headers, body = self.answers.pop(0)
        if status != 200:
            raise urllib.error.HTTPError(
                request.full_url, status, "no", headers, io.BytesIO(body)
            )

        class _R:
            def __init__(self):
                self.status = 200
                self.headers = headers

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return body

        return _R()


DOC = make_pdf(2)
OK = (
    200,
    {
        "x-ream-pdf-version": "7",
        "x-ream-pdf-pages": "2",
        "x-ream-pdf-paper": "letter",
        "x-ream-pdf-bytes": str(len(DOC)),
        "content-disposition": 'attachment; filename="Secret Title.pdf"',
    },
    DOC,
)
BUSY = (503, {"retry-after": "5"}, json.dumps({"detail": shots.BUSY}).encode())
UNAVAILABLE = (
    503,
    {},
    json.dumps(
        {"detail": {"renderer": True, "reason": "renderer_unavailable"}}
    ).encode(),
)


def refusal(status, detail):
    return (status, {}, json.dumps({"detail": detail}).encode())


@pytest.fixture()
def scripted(monkeypatch, tmp_path):
    monkeypatch.setenv("REAM_API", "https://example.invalid/api/v1")
    slept = []
    monkeypatch.setattr(client.time, "sleep", slept.append)
    key = tmp_path / "key"
    key.write_text(FAKE_KEY)
    key.chmod(0o600)

    def use(*answers):
        opener = _Script(*answers)
        monkeypatch.setattr(client, "_opener", opener)
        return opener

    return key, slept, use


def test_the_facts_come_from_the_headers_and_no_name_is_printed(
    scripted, tmp_path, capsys
):
    key, _, use = scripted
    use(OK)
    out = tmp_path / "mine.pdf"
    assert run(key, "abc", "--out", str(out)) == 0
    assert out.read_bytes() == DOC
    said = capsys.readouterr()
    assert said.out == f"2 pages, {len(DOC)} bytes, v7, letter\n"
    assert "Secret" not in said.out + said.err and "mine" not in said.out + said.err


def test_odd_header_values_print_as_a_question_mark(scripted, tmp_path, capsys):
    key, _, use = scripted
    hostile = {
        "x-ream-pdf-version": "\x1b[31m7",
        "x-ream-pdf-pages": "two",
        "x-ream-pdf-paper": "Secret Title",
    }
    use((200, hostile, DOC))
    assert run(key, "abc", "--out", str(tmp_path / "p.pdf")) == 0
    assert capsys.readouterr().out == "? pages, ? bytes, v?, ?\n"


@pytest.mark.parametrize(
    ("status", "detail"),
    [
        (404, "no such page"),
        (413, "the PDF came to more than 5 MiB"),
        (422, {"field": "paper", "detail": "paper is not a4 or letter"}),
        (429, pdfs.IN_FLIGHT),
        (501, {"renderer": False, "detail": pdfs.NO_BROWSER}),
    ],
)
def test_each_refusal_is_printed_and_nothing_is_written(
    scripted, tmp_path, capsys, status, detail
):
    key, slept, use = scripted
    opener = use(refusal(status, detail), OK)
    out = tmp_path / "p.pdf"
    assert run(key, "abc", "--out", str(out)) == 1
    said, _, rest = capsys.readouterr().err.strip().partition(" ")
    assert said == str(status)
    assert (rest == detail) if isinstance(detail, str) else (json.loads(rest) == detail)
    assert len(opener.timeouts) == 1 and slept == []
    assert not out.exists()


def test_a_busy_503_is_waited_out_as_retry_after_says(scripted, tmp_path, capsys):
    key, slept, use = scripted
    opener = use(BUSY, BUSY, OK)
    out = tmp_path / "p.pdf"
    assert run(key, "abc", "--out", str(out)) == 0
    assert slept == [5, 5]
    assert opener.timeouts == [45, 45, 45]
    assert out.read_bytes() == DOC
    said = capsys.readouterr()
    assert said.out == f"2 pages, {len(DOC)} bytes, v7, letter\n"
    assert said.err.count("trying again in 5 s") == 2


def test_busy_is_tried_three_more_times_then_reported(scripted, tmp_path, capsys):
    key, slept, use = scripted
    opener = use(BUSY, BUSY, BUSY, BUSY)
    assert run(key, "abc", "--out", str(tmp_path / "p.pdf")) == 1
    assert len(opener.timeouts) == 4 and slept == [5, 5, 5]
    assert capsys.readouterr().err.strip().endswith(f"503 {shots.BUSY}")
    assert not (tmp_path / "p.pdf").exists()


def test_a_503_without_retry_after_is_not_retried(scripted, tmp_path, capsys):
    key, slept, use = scripted
    opener = use(UNAVAILABLE, OK)
    assert run(key, "abc", "--out", str(tmp_path / "p.pdf")) == 1
    assert len(opener.timeouts) == 1 and slept == []
    status, _, detail = capsys.readouterr().err.strip().partition(" ")
    assert status == "503"
    assert json.loads(detail)["reason"] == "renderer_unavailable"
    assert not (tmp_path / "p.pdf").exists()


def test_a_200_that_is_not_a_pdf_writes_nothing(scripted, tmp_path, capsys):
    key, _, use = scripted
    out = tmp_path / "p.pdf"
    out.write_bytes(b"before")
    use((200, OK[1], b"<html>proxy page</html>"))
    assert run(key, "abc", "--out", str(out)) == 1
    said = capsys.readouterr()
    assert "not a PDF" in said.err and said.out == ""
    assert out.read_bytes() == b"before"
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_a_long_retry_after_is_waited_as_30_seconds(scripted, tmp_path):
    key, slept, use = scripted
    use((503, {"retry-after": "3600"}, BUSY[2]), OK)
    assert run(key, "abc", "--out", str(tmp_path / "p.pdf")) == 0
    assert slept == [30]


def test_the_get_uses_pages_and_carries_the_key_levels_and_session(scripted, tmp_path):
    key, _, use = scripted
    opener = use(OK)
    out = str(tmp_path / "p.pdf")
    args = ["--session", "ops-seat/1234", "--version", "3", "--paper", "letter"]
    assert run(key, "abc", *args, "--orientation", "landscape", "--out", out) == 0
    (request,) = opener.requests
    assert request.get_method() == "GET"
    assert request.full_url == (
        "https://example.invalid/api/v1/pages/abc/pdf"
        "?paper=letter&orientation=landscape&theme=light&version=3"
    )
    sent = {name.lower(): value for name, value in request.header_items()}
    level = str(clientlevel.CLIENT_LEVEL)
    assert sent["authorization"] == f"Bearer {FAKE_KEY}"
    assert sent["x-ream-client"] == level
    assert sent["x-artifacts-client"] == level
    assert sent["x-ream-session"] == "ops-seat/1234"
    assert sent["x-artifacts-session"] == "ops-seat/1234"
    assert FAKE_KEY not in request.full_url


def test_a_redirect_is_refused_and_nothing_is_written(tmp_path, monkeypatch, capsys):
    received: list = []
    target = _BareServer("127.0.0.2", _recording_target(received))
    redirector = _BareServer(
        "127.0.0.1", _redirector(302, f"{target.start()}/elsewhere")
    )
    try:
        monkeypatch.setenv("REAM_API", f"{redirector.start()}/api/v1")
        key = tmp_path / "key"
        key.write_text(FAKE_KEY)
        key.chmod(0o600)
        out = tmp_path / "p.pdf"
        assert run(key, "abc", "--out", str(out)) == 1
    finally:
        target.stop()
        redirector.stop()
    assert received == []
    assert "302 refused a redirect" in capsys.readouterr().err
    assert not out.exists()


def test_a_failed_rename_leaves_no_temporary_file(scripted, tmp_path, capsys):
    key, _, use = scripted
    use(OK)
    out = tmp_path / "docs"
    out.mkdir()
    assert run(key, "abc", "--out", str(out)) == 1
    err = capsys.readouterr().err
    assert err.startswith(f"could not write {out}: ") and "None" not in err
    assert out.is_dir() and list(out.iterdir()) == []
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_the_pdf_is_owner_only_and_replaces_a_symlink(scripted, tmp_path):
    key, _, use = scripted
    use(OK)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_bytes(b"untouched")
    out = tmp_path / "p.pdf"
    out.symlink_to(elsewhere)
    assert run(key, "abc", "--out", str(out)) == 0
    assert not out.is_symlink()
    assert out.read_bytes() == DOC
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o600
    assert elsewhere.read_bytes() == b"untouched"
    help_text = " ".join(client.build_pdf_parser().format_help().split())
    assert "mode 600" in help_text and "never written through" in help_text
