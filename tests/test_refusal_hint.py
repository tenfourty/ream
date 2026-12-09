"""A secret-shape refusal's 422 carries a `hint`: the honest way out, constant text per shape
found (`scan.refusal_hint`), never page content, and no verdict changes (runcove-5t3oj.139)."""

import pytest
from fastapi.testclient import TestClient

from ream import api, keys, scan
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


def test_a_key_header_refusal_carries_the_block_hint(client, db):
    header = "-----BEGIN RSA " + "PRIVATE KEY-----"
    response = _publish(client, _auth(db), PAGE + f"<pre>{header}</pre>")
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert {r["shape"] for r in detail["refused"]} >= {"rsa_private_key_header"}
    assert detail["hint"] == scan.EXCUSE_HINTS["rsa_private_key_header"]
    assert "same label" in detail["hint"]


def test_a_key_format_refusal_carries_the_no_excuse_hint(client, db):
    key = "AKIA" + "ABCDEFGHIJKLMNOP"
    response = _publish(client, _auth(db), PAGE + f"<p>{key}</p>")
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert {r["shape"] for r in detail["refused"]} >= {"aws_access_key_id"}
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
    mixed = scan.refusal_hint(["aws_access_key_id", "token_assignment"])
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


# One line that makes each excusable shape fire when `{v}` is a real-looking value.
TEMPLATES = {
    "password_assignment": "password={v}",
    "passwd_assignment": "passwd={v}",
    "pass_assignment": "pass={v}",
    "token_assignment": "token={v}",
    "secret_assignment": "secret={v}",
    "private_key_field": "PrivateKey = {v}",
    "preshared_key_field": "PresharedKey = {v}",
    "key_field_fullwidth_equals": "PrivateKey\uff1d{v}",
    "password_colon_value": "password: {v}",
    "credential_field_value": "token := {v}",
    "credential_fullwidth_equals": "password\uff1d{v}",
    "url_inline_credentials": "http://user:{v}@host/",
    "url_query_secret": "http://host/p?key={v}",
}
# Every form the hint names, with the cases it says are all read the same.
FORMS = [
    "&lt;your-token&gt;",
    "&lt;your token.v1&gt;",
    "${VAR}",
    "{{VAR}}",
    "xxxx",
    "XXXX",
    "***",
    "****",
    "changeme",
    "Changeme",
    "example",
    "EXAMPLE",
    "redacted",
    "REDACTED",
    "value",
    "VALUE",
    "string",
    "removed",
    "hidden",
    "masked",
    "omitted",
    "...",
    "\u2026",
    "`value`",
]
KEY = "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC2dE4fG6hI8jK0l="


def _shapes(line):
    return {f.shape for f in scan.scan(f"<p>{line}</p>")}


def test_the_templates_cover_every_shape_a_value_excuses():
    assert set(TEMPLATES) == set(scan.EXCUSE_HINTS) - scan._BLOCK_SHAPES


@pytest.mark.parametrize("shape", sorted(TEMPLATES))
def test_each_template_fires_its_shape_on_a_real_value(shape):
    assert shape in _shapes(TEMPLATES[shape].format(v=VALUE))


@pytest.mark.parametrize("shape", sorted(TEMPLATES))
def test_every_excusable_shape_names_the_forms(shape):
    hint = scan.EXCUSE_HINTS[shape]
    for named in (
        "&lt;your-token&gt;",
        "${VAR}",
        "{{VAR}}",
        "xxxx",
        "****",
        "any case",
    ):
        assert named in hint
    for word in ("changeme", "example", "redacted"):
        assert word in hint
    for word in ("value", "string", "removed", "hidden", "masked", "omitted", "..."):
        assert word in hint


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("shape", sorted(TEMPLATES))
def test_each_form_the_hint_names_is_in_fact_excused_for_each_shape(shape, form):
    assert _shapes(TEMPLATES[shape].format(v=form)) == set()


@pytest.mark.parametrize("shape", sorted(scan._ASSIGNMENT_SHAPES))
def test_a_key_after_the_placeholder_on_its_line_is_still_refused(shape):
    assert "same line" in scan.EXCUSE_HINTS[shape]
    line = TEMPLATES[shape].format(v="REDACTED") + "," + KEY
    assert shape in _shapes(line)


def test_an_unescaped_placeholder_is_hidden_and_the_escaped_one_is_not():
    assert "<redacted>" in scan.EXCUSE_HINTS["password_assignment"]
    assert _shapes(f"password=<redacted>\n{VALUE}") == {"password_assignment"}
    assert _shapes(f"password=&lt;redacted&gt;\n{VALUE}") == set()


SETTING_WORDS = ["allowed", "true", "false", "none", "null", "nil", "placeholder"]


@pytest.mark.parametrize("word", SETTING_WORDS + [w.upper() for w in SETTING_WORDS])
def test_the_setting_words_the_hint_names_are_excused_for_token_only(word):
    assert word.lower() in scan.EXCUSE_HINTS["token_assignment"]
    assert _shapes(f"token={word}") == set()
    assert "secret_assignment" in _shapes(f"secret={word}")
    assert "password_assignment" in _shapes(f"password={word}")
    assert "token_assignment" in _shapes(f"token={word},{KEY}")


def test_the_url_placeholder_goes_between_the_colon_and_the_at_sign():
    assert "between the colon and the @" in scan.EXCUSE_HINTS["url_inline_credentials"]
    assert _shapes("http://user:${PASS}@host/") == set()
    assert "url_inline_credentials" in _shapes(f"http://user:{VALUE}@host/")


@pytest.mark.parametrize("name", [name for name, _ in scan.SHAPES])
def test_no_hint_carries_a_marker_from_the_page(name):
    marker = "zebrafish-marker-7f3"
    finding = scan.Finding(shape=name, line=4)
    object.__setattr__(
        finding, "near", marker
    )  # the one place the page's own text may ride
    detail = api._refused_detail("body", [finding])
    assert marker not in detail.get("hint", "")
    assert marker not in scan.refusal_hint([name])
    assert detail["refused"][0]["shape"] == name


def test_a_shape_in_neither_table_adds_no_hint_and_does_not_crash():
    finding = scan.Finding(shape="acme-plug-in-token", line=3)
    assert api._refused_detail("body", [finding]) == {
        "refused": [{"field": "body", "shape": "acme-plug-in-token", "line": 3}]
    }
    named = scan.Finding(shape="aws_access_key_id", line=1)
    both = api._refused_detail("body", [finding, named])
    assert both["hint"] == scan.NO_EXCUSE_HINT


BLOCK_WORDS = ["value", "string", "removed", "hidden", "masked", "omitted", "...", "…"]


@pytest.mark.parametrize("shape", sorted(scan._BLOCK_SHAPES))
def test_the_block_hint_is_true_for_each_header_shape(shape):
    hint = scan.EXCUSE_HINTS[shape]
    for word in BLOCK_WORDS:
        assert word in hint
    for claim in ("same label", "at most three lines", "Unicode dash", "second BEGIN"):
        assert claim in hint
    label = {
        "pgp_private_key_header": "PGP PRIVATE KEY BLOCK",
        "openssh_private_key_header": "OPENSSH PRIVATE KEY",
        "rsa_private_key_header": "RSA PRIVATE KEY",
        "ec_private_key_header": "EC PRIVATE KEY",
        "private_key_header": "PRIVATE KEY",
    }[shape]
    for word in BLOCK_WORDS:
        for body in (word, word.upper(), f"&lt;{word}&gt;", f'"{word}"', f"`{word}`"):
            text = f"<pre>-----BEGIN {label}-----\n{body}\n-----END {label}-----</pre>"
            assert not scan.scan(text), (shape, body)
    three = "\n\n" + BLOCK_WORDS[0] + "\n"
    assert not scan.scan(
        f"<pre>-----BEGIN {label}-----{three}-----END {label}-----</pre>"
    )
    four = "\n\n\n\n\n" + BLOCK_WORDS[0]
    assert scan.scan(f"<pre>-----BEGIN {label}-----{four}\n-----END {label}-----</pre>")
