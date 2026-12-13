"""A versioned address for the shared stylesheet: `/_shared.<digest>.css`.

A page that links it keeps the look it was made with; `/_shared.css` stays the latest. The digest
is of the raw file (before the deployment's words and theme), every version is archived under
`templates/_shared/<digest>.css`, and an old address is kept for good because published pages link
it. The install's theme is still appended at serve time, so the address is not `immutable`.
"""

import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ream import keys, sharedcss, store, templates, textvars, theme
from ream.content import create_content_app

PAGE = "<!doctype html><html><head><title>Board</title></head><body>hi</body></html>"
_THEME = b'schema = 1\nname = "acme"\n[light]\naccent = "#0a5cc2"\n[dark]\naccent = "#7fb2f5"\n'
_OLD = ":root{--accent:rebeccapurple}\n/* an older look for {{owner_name}} */\n"
REPO = Path(__file__).resolve().parent.parent


@pytest.fixture()
def published(db):
    keys.mint(db, agent="ops-seat")
    return store.publish(db, "ops-seat", "Board", PAGE)


@pytest.fixture()
def client(db, published, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    c = TestClient(create_content_app(db))
    c.headers.update({"host": f"{published.id}.tenfourty.com"})
    return c


@pytest.fixture()
def old_version(monkeypatch, tmp_path):
    """An archived older version, in a temporary archive directory."""
    d = sharedcss.digest(_OLD)
    (tmp_path / f"{d}.css").write_text(_OLD, encoding="utf-8")
    monkeypatch.setattr(sharedcss, "VERSIONS_DIR", tmp_path)
    return d


def test_every_archived_file_is_named_by_its_own_digest():
    files = sorted(sharedcss.VERSIONS_DIR.glob("*"))
    assert files, "the archive is empty"
    for f in files:
        assert f.suffix == ".css"
        assert f.stem == sharedcss.digest(f.read_text(encoding="utf-8")), f.name


def test_the_current_version_is_archived_byte_for_byte():
    archived = sharedcss.VERSIONS_DIR / f"{sharedcss.current()}.css"
    assert archived.read_bytes() == sharedcss.CURRENT_FILE.read_bytes()


def test_the_digest_is_of_the_raw_file_and_href_names_it():
    raw = sharedcss.CURRENT_FILE.read_text(encoding="utf-8")
    assert sharedcss.current() == sharedcss.digest(raw)
    assert len(sharedcss.current()) == 16
    assert sharedcss.href() == f"/_shared.{sharedcss.current()}.css"


def test_the_current_address_serves_the_same_body_as_the_latest(client):
    latest = client.get("/_shared.css")
    pinned = client.get(sharedcss.href())
    assert pinned.status_code == 200
    assert pinned.headers["content-type"].startswith("text/css")
    assert (
        pinned.text == latest.text and pinned.headers["etag"] == latest.headers["etag"]
    )
    assert pinned.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors" in pinned.headers["content-security-policy"]


def test_an_archived_older_version_serves_its_own_body(client, old_version):
    got = client.get(f"/_shared.{old_version}.css")
    assert got.status_code == 200
    assert got.text == textvars.render(_OLD) + theme.css()
    assert "rebeccapurple" in got.text
    assert got.text != client.get("/_shared.css").text
    assert templates.shared_css_version(old_version) is not None


def test_the_latest_address_is_unchanged_beside_the_versioned_one(client, old_version):
    assert client.get("/_shared.css").text == templates.shared_css()[0]


@pytest.mark.parametrize(
    "bad",
    [
        "0" * 16,  # well formed, no such version
        sharedcss.digest(_OLD),  # well formed, not archived (no old_version fixture)
        "E45E2FD8052E1D1A",  # uppercase
        "e45e2fd8052e1d1",  # 15
        "e45e2fd8052e1d1a0",  # 17
        "..",
        "....",
        "%2e%2e%2f%2e%2e",
        "..%2f..%2fpyproject",
        "x" * 16,
    ],
)
def test_an_unknown_or_malformed_digest_is_a_plain_404(client, bad):
    got = client.get(f"/_shared.{bad}.css", follow_redirects=False)
    assert got.status_code == 404
    if "%2f" not in bad.lower():
        # an encoded slash never reaches the route: the app's own 404 answers it
        assert got.headers["content-type"].startswith("text/plain")
    assert templates.shared_css_version(bad) is None


def test_raw_for_checks_the_digest_before_touching_the_filesystem(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("the filesystem was touched")

    monkeypatch.setattr(sharedcss, "_current_text", boom)
    for bad in ("..", "../x", "ABCDEF0123456789", "abc", "", "0" * 17):
        assert sharedcss.raw_for(bad) is None


def test_a_file_in_the_archive_under_the_wrong_name_is_not_served(
    client, monkeypatch, tmp_path
):
    wrong = "0" * 16
    (tmp_path / f"{wrong}.css").write_text(_OLD, encoding="utf-8")
    monkeypatch.setattr(sharedcss, "VERSIONS_DIR", tmp_path)
    assert client.get(f"/_shared.{wrong}.css").status_code == 404


def test_the_versioned_address_is_cached_a_day_and_not_immutable(client):
    got = client.get(sharedcss.href())
    assert got.headers["cache-control"] == "public, max-age=86400"
    assert "immutable" not in got.headers["cache-control"]
    assert client.get("/_shared.css").headers["cache-control"] == "public, max-age=300"


def test_a_matching_if_none_match_is_a_304(client, old_version):
    for path in (sharedcss.href(), f"/_shared.{old_version}.css"):
        first = client.get(path)
        again = client.get(path, headers={"if-none-match": first.headers["etag"]})
        assert again.status_code == 304 and again.content == b""
        assert again.headers["cache-control"] == "public, max-age=86400"
        assert again.headers["etag"] == first.headers["etag"]
        stale = client.get(path, headers={"if-none-match": '"0000000000000000"'})
        assert stale.status_code == 200


def test_the_install_theme_is_appended_to_a_pinned_version(client, old_version):
    active = theme.parse(_THEME)
    block = active.css()
    assert block
    with theme.override(None):
        plain = client.get(f"/_shared.{old_version}.css")
    with theme.override(active):
        themed = client.get(f"/_shared.{old_version}.css")
        current = client.get(sharedcss.href())
    assert themed.text == plain.text + block
    assert current.text.endswith(block)
    assert themed.headers["etag"] != plain.headers["etag"]
    # the address is the raw file's digest, so it does not move with the theme
    assert sharedcss.current() == sharedcss.digest(
        sharedcss.CURRENT_FILE.read_text(encoding="utf-8")
    )


def test_sync_templates_check_passes():
    """The checked-in archive is what `sync-templates.py` would write (no network needed)."""
    done = subprocess.run(  # noqa: S603 -- our own interpreter and a fixed script
        [sys.executable, str(REPO / "scripts" / "sync-templates.py"), "--check"],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )
    assert done.returncode == 0, done.stderr


def test_sync_templates_check_fails_when_the_archive_file_is_missing(tmp_path):
    """The check can fail: run the script's own `main` against an archive directory with the
    current version removed."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "sync_templates", REPO / "scripts" / "sync-templates.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.VERSIONS = tmp_path  # empty: the current version is not archived
    old_argv = sys.argv
    sys.argv = ["sync-templates.py", "--check"]
    try:
        assert mod.main() == 1
    finally:
        sys.argv = old_argv
    assert list(tmp_path.iterdir()) == [], "--check writes nothing"
