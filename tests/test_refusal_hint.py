"""A secret-shape refusal's 422 carries a `hint`: the honest way out, constant text per shape
found (`scan.refusal_hint`), never page content, and no verdict changes (runcove-5t3oj.139)."""

import pytest
from fastapi.testclient import TestClient

from ream import keys, scan
from ream.app import create_gallery_app

PAGE = "<!doctype html><html><head><title>Board</title></head><body>hi</body></html>"
VALUE = "Zq8Xv2" + "LmP9Rt"


@pytest.fixture()
def client(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return TestClient(create_gallery_app(db=db))


def _auth(db):
    token, _ = keys.mint(db, agent="ops-seat")
    return {"Authorization": f"Bearer {token}"}


def _publish(client, headers, body):
    return client.post(
        "/api/v1/pages", json={"title": "Board", "body": body}, headers=headers
    )


def test_a_password_assignment_refusal_names_the_placeholder_forms(client, db):
    response = _publish(client, _auth(db), PAGE + f"<p>password={VALUE}</p>")
    assert response.status_code == 422
    detail = response.json()["detail"]
    shapes = [r["shape"] for r in detail["refused"]]
    assert "password_assignment" in shapes
    assert detail["hint"] == scan.refusal_hint(shapes)
    assert detail["hint"].startswith(scan.EXCUSE_HINTS["password_assignment"])
    assert (
        detail["hint"].count("&lt;your-token&gt;") == 1
    )  # said once, not once a shape
    for form in ("&lt;your-token&gt;", "${VAR}", "{{VAR}}", "changeme", "redacted"):
        assert form in detail["hint"]
    assert "still refused" in detail["hint"]


def test_a_key_header_refusal_carries_the_no_excuse_hint(client, db):
    header = "-----BEGIN RSA " + "PRIVATE KEY-----"
    response = _publish(client, _auth(db), PAGE + f"<pre>{header}</pre>")
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert {r["shape"] for r in detail["refused"]} >= {"rsa_private_key_header"}
    assert detail["hint"] == scan.NO_EXCUSE_HINT
    assert "No placeholder excuses" in detail["hint"]


def test_the_hint_is_constant_text_with_no_part_of_the_page(client, db):
    body = PAGE + f"<p>zebrafish password={VALUE} and token={VALUE}</p>"
    response = _publish(client, _auth(db), body)
    assert response.status_code == 422
    detail = response.json()["detail"]
    shapes = [r["shape"] for r in detail["refused"]]
    assert scan.refusal_hint(shapes) == detail["hint"]
    for part in (VALUE, "zebrafish", "Board"):
        assert part not in detail["hint"]
    assert VALUE not in response.text


def test_the_hints_of_several_shapes_are_joined_once_in_shape_list_order():
    both = scan.refusal_hint(["secret_assignment", "password_assignment"])
    assert both == scan.refusal_hint(["password_assignment", "secret_assignment"])
    assert both == scan.EXCUSE_HINTS["password_assignment"]  # the same text, said once
    colon = scan.refusal_hint(["password_colon_value", "password_assignment"])
    assert colon == scan.EXCUSE_HINTS["password_assignment"]
    assert colon.count("&lt;your-token&gt;") == 1
    mixed = scan.refusal_hint(["rsa_private_key_header", "token_assignment"])
    assert mixed == scan.EXCUSE_HINTS["token_assignment"] + " " + scan.NO_EXCUSE_HINT
    assert scan.refusal_hint(["acme-plug-in-shape"]) == ""
    assert scan.refusal_hint([]) == ""


def test_the_refused_list_is_unchanged_by_the_hint(client, db):
    response = _publish(client, _auth(db), PAGE + f"<p>password={VALUE}</p>")
    refused = response.json()["detail"]["refused"]
    entry = next(r for r in refused if r["shape"] == "password_assignment")
    assert entry == {
        "field": "body",
        "shape": "password_assignment",
        "line": entry["line"],
        "near": "password=",
    }
    assert all(set(r) <= {"field", "shape", "line", "near"} for r in refused)


def test_every_shape_has_a_hint_or_is_listed_as_excused_by_nothing():
    names = {name for name, _ in scan.SHAPES}
    assert names <= set(scan.EXCUSE_HINTS) | scan.NO_EXCUSE_SHAPES
    assert not set(scan.EXCUSE_HINTS) & scan.NO_EXCUSE_SHAPES
    assert set(scan.EXCUSE_HINTS) | scan.NO_EXCUSE_SHAPES <= names
    assert scan._ASSIGNMENT_SHAPES <= set(scan.EXCUSE_HINTS)


@pytest.mark.parametrize(
    "form",
    [
        "&lt;your-token&gt;",
        "${VAR}",
        "{{VAR}}",
        "xxxx",
        "****",
        "changeme",
        "example",
        "REDACTED",
    ],
)
def test_each_form_the_hint_lists_is_in_fact_excused(form):
    assert scan.scan(f"<p>password={form}</p>") == []


def test_what_the_hint_says_is_still_refused_is_refused():
    key = "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC2dE4fG6hI8jK0l="
    after = scan.scan(f"<p>password=REDACTED,{key}</p>")
    assert "password_assignment" in {f.shape for f in after}
    unescaped = scan.scan(f"<p>password=<redacted>\n{VALUE}</p>")
    assert [f.shape for f in unescaped] == ["password_assignment"]
    assert scan.scan(f"<p>password=&lt;redacted&gt;\n{VALUE}</p>") == []
