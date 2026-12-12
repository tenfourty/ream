"""What the wall sends (runcove-5t3oj.212): icons once, not once per tile; gzip for a reader
that accepts it; and nothing a tile showed is gone."""

import re

import pytest
from fastapi.testclient import TestClient

from ream import store
from ream.app import create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body><p>%s</p></body></html>"
N = 60


@pytest.fixture()
def client(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    for i in range(N):
        store.publish(db, f"seat{i % 5}", f"Page {i}", PAGE % ("words " * 40))
    return TestClient(create_gallery_app(db=db))


def test_a_tile_draws_its_icons_by_reference_to_one_sprite(client):
    html = client.get("/", headers={"accept-encoding": "identity"}).text
    tile = re.search(r'<li class="tile-wrap.*?</li>', html, re.DOTALL).group(0)
    assert (
        "<path"
        not in tile.replace('<span class="shot none">', "").split(
            '<form class="pinbtn'
        )[1]
    ), "the pin and the menu rows carry no inline paths"
    # one sprite, and every icon the tiles point at is defined in it
    assert html.count('<symbol id="i-pin"') == 1
    used = set(re.findall(r'<use href="#i-([a-z]+)"', html))
    assert used == {"pin", "rename", "copy", "link", "all", "archive", "trash"}
    for name in used:
        assert html.count(f'<symbol id="i-{name}"') == 1


def test_every_menu_row_is_still_there(client):
    html = client.get("/", headers={"accept-encoding": "identity"}).text
    menus = re.findall(r'<details class="menu tmenu".*?</details>', html, re.DOTALL)
    assert len(menus) == N
    for label in (
        "Pin to the front",
        "Rename",
        "Duplicate",
        "Copy link",
        "Move to folder",
        "Archive",
        "Delete",
    ):
        assert all(label in m for m in menus), label


def test_a_tile_stays_small(client):
    html = client.get("/", headers={"accept-encoding": "identity"}).text
    tiles = re.findall(r'<li class="tile-wrap.*?</li>', html, re.DOTALL)
    assert len(tiles) == N
    assert max(map(len, tiles)) < 2700, max(
        map(len, tiles)
    )  # was about 3,400 with icons inline


def test_the_wall_is_gzipped_for_a_reader_that_accepts_it(client):
    packed = client.get("/", headers={"accept-encoding": "gzip"})
    plain = client.get("/", headers={"accept-encoding": "identity"})
    assert packed.headers["content-encoding"] == "gzip"
    assert "content-encoding" not in plain.headers
    assert packed.headers["vary"] == "Accept-Encoding"
    assert packed.text == plain.text  # the client undid it: the same wall
    assert int(packed.headers["content-length"]) * 4 < len(plain.content)
    assert "content-security-policy" in packed.headers
