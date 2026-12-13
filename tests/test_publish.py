import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from ream import keys, scan, store
from ream.app import create_gallery_app

PAGE = "<!doctype html><html><head><title>Board</title></head><body>hi</body></html>"


@pytest.fixture()
def client(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    return TestClient(create_gallery_app(db=db))


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _padded_body(total_bytes: int) -> str:
    """PAGE followed by ASCII filler, sized to `total_bytes` UTF-8 bytes exactly."""
    filler = total_bytes - len(PAGE.encode("utf-8"))
    assert filler >= 0
    return PAGE + ("a" * filler)


def _post_raw_json(client, url, payload, headers):
    """Send `payload` as a body httpx's own `json=` kwarg cannot carry.

    httpx encodes `json=` with `ensure_ascii=False` and immediately UTF-8-encodes
    the result, so a lone surrogate (`"\\udc80"`) raises `UnicodeEncodeError`
    client-side, before any request is built -- it never reaches the server that
    way. Building the body ourselves with `ensure_ascii=True` escapes the
    surrogate as literal ASCII text (`\\udc80`), which travels as plain bytes
    and is only reconstituted into a real Python surrogate by the server's own
    `json.loads` -- exactly what a real misbehaving client would send.
    """
    body = json.dumps(payload, ensure_ascii=True).encode("ascii")
    return client.post(
        url, content=body, headers={**headers, "content-type": "application/json"}
    )


def _patch_raw_json(client, url, payload, headers):
    body = json.dumps(payload, ensure_ascii=True).encode("ascii")
    return client.patch(
        url, content=body, headers={**headers, "content-type": "application/json"}
    )


def _boom(_value):
    """A stand-in for a broken `scan.scan` -- the crash class this used to
    be reachable through (`&#` plus a long decimal digit run) is fixed at
    the source (task 5 fix round 2, item 5), so `store.ScanFailed`'s tests
    now inject a failure directly rather than depend on a specific bug."""
    raise ValueError("scanner exploded")


def test_publishing_returns_a_one_label_url(client, db):
    token, _ = keys.mint(db, agent="ops-seat")
    response = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    )
    assert response.status_code == 201
    body = response.json()
    assert body["url"] == f"https://{body['id']}.tenfourty.com/"
    assert body["id"].isalnum() and body["id"].islower() and len(body["id"]) == 26


def test_patching_keeps_the_same_url_and_advances_the_version(client, db):
    token, _ = keys.mint(db, agent="ops-seat")
    first = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    ).json()
    second = client.patch(
        f"/api/v1/artifacts/{first['id']}",
        json={
            "body": PAGE.replace("hi", "hello"),
            "expected_revision": first["revision"],
        },
        headers=auth(token),
    )
    assert second.status_code == 200
    assert second.json()["url"] == first["url"]
    assert second.json()["version"] == first["version"] + 1


def test_a_stale_revision_is_refused(client, db):
    token, _ = keys.mint(db, agent="ops-seat")
    first = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    ).json()
    # The first patch must CHANGE the body. This used to send PAGE again and
    # relied on an identical republish still minting a version to move the
    # revision on -- which stopped being true when identical republishes became
    # no-ops (homelab-ij8.41), and then the second call was holding a revision
    # that was still current, so 200 was the right answer. The intent here is
    # "someone else moved the page on", so the setup has to actually move it.
    client.patch(
        f"/api/v1/artifacts/{first['id']}",
        json={
            "body": PAGE + "<!--someone else-->",
            "expected_revision": first["revision"],
        },
        headers=auth(token),
    )
    stale = client.patch(
        f"/api/v1/artifacts/{first['id']}",
        json={"body": PAGE, "expected_revision": first["revision"]},
        headers=auth(token),
    )
    assert stale.status_code == 409


def test_a_body_with_a_secret_is_refused_and_says_where_not_what(client, db):
    token, _ = keys.mint(db, agent="ops-seat")
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    response = client.post(
        "/api/v1/artifacts",
        json={"title": "Leaky", "body": PAGE + secret},
        headers=auth(token),
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail == {
        "refused": [{"field": "body", "shape": "aws_access_key_id", "line": 1}],
        "hint": scan.refusal_hint(["aws_access_key_id"]),
    }
    assert secret not in response.text


def test_another_agents_key_cannot_read_or_patch(client, db):
    token_a, _ = keys.mint(db, agent="seat-a")
    token_b, _ = keys.mint(db, agent="seat-b")
    mine = client.post(
        "/api/v1/artifacts",
        json={"title": "Board", "body": PAGE},
        headers=auth(token_a),
    ).json()
    store.set_agents_can_read(
        db, mine["id"], False, agent=None
    )  # closed to other agents: homelab-ij8.105 made pages readable by default
    assert (
        client.get(f"/api/v1/artifacts/{mine['id']}", headers=auth(token_b)).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/artifacts/{mine['id']}",
            json={"body": PAGE, "expected_revision": mine["revision"]},
            headers=auth(token_b),
        ).status_code
        == 404
    )
    assert mine["id"] not in client.get("/api/v1/artifacts", headers=auth(token_b)).text


def test_patching_another_agents_artifact_over_the_cap_still_returns_413(client, db):
    """The size cap runs before ownership, so it applies to a foreign artifact too --
    but it never distinguishes "foreign" from "yours": either way the caller only
    ever sees 413, never a hint that the id belongs to someone else."""
    token_a, _ = keys.mint(db, agent="seat-a")
    token_b, _ = keys.mint(db, agent="seat-b")
    mine = client.post(
        "/api/v1/artifacts",
        json={"title": "Board", "body": PAGE},
        headers=auth(token_a),
    ).json()
    body = _padded_body(store.MAX_BODY_BYTES + 1)
    response = client.patch(
        f"/api/v1/artifacts/{mine['id']}",
        json={"body": body, "expected_revision": mine["revision"]},
        headers=auth(token_b),
    )
    assert response.status_code == 413


def test_patching_another_agents_artifact_with_a_secret_returns_404_not_422(client, db):
    """Pins the ordering: ownership is checked before the scanner ever runs, so a
    secret-laden body under the cap gets the same 404 as any other field would --
    never a 422 that would confirm the artifact exists and belongs to someone else."""
    token_a, _ = keys.mint(db, agent="seat-a")
    token_b, _ = keys.mint(db, agent="seat-b")
    mine = client.post(
        "/api/v1/artifacts",
        json={"title": "Board", "body": PAGE},
        headers=auth(token_a),
    ).json()
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    response = client.patch(
        f"/api/v1/artifacts/{mine['id']}",
        json={"body": PAGE + secret, "expected_revision": mine["revision"]},
        headers=auth(token_b),
    )
    assert response.status_code == 404


def test_no_key_and_a_forged_identity_header_are_both_refused(client, db):
    assert (
        client.post("/api/v1/artifacts", json={"title": "x", "body": PAGE}).status_code
        == 401
    )
    forged = client.post(
        "/api/v1/artifacts",
        json={"title": "x", "body": PAGE},
        headers={"Remote-User": "jeremy", "Remote-Groups": "admins"},
    )
    assert forged.status_code == 401


def test_a_key_in_a_query_parameter_is_refused(client, db):
    token, _ = keys.mint(db, agent="ops-seat")
    response = client.post(
        f"/api/v1/artifacts?key={token}", json={"title": "x", "body": PAGE}
    )
    assert response.status_code == 401


def test_the_auth_scheme_is_case_insensitive(client, db):
    token, _ = keys.mint(db, agent="ops-seat")
    response = client.post(
        "/api/v1/artifacts",
        json={"title": "Board", "body": PAGE},
        headers={"Authorization": f"bEaReR {token}"},
    )
    assert response.status_code == 201


@pytest.mark.slow(reason="a real 3 MiB body through JSON parsing and the secret scan")
def test_a_body_at_the_exact_size_cap_is_accepted(client, db):
    token, _ = keys.mint(db, agent="ops-seat")
    body = _padded_body(store.MAX_BODY_BYTES)
    response = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": body}, headers=auth(token)
    )
    assert response.status_code == 201


def test_a_body_one_byte_over_the_cap_is_refused_with_413(client, db):
    token, _ = keys.mint(db, agent="ops-seat")
    body = _padded_body(store.MAX_BODY_BYTES + 1)
    response = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": body}, headers=auth(token)
    )
    assert response.status_code == 413


def test_a_secret_in_the_title_is_refused_even_with_a_clean_body(client, db):
    token, _ = keys.mint(db, agent="ops-seat")
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    response = client.post(
        "/api/v1/artifacts",
        json={"title": f"rotate {secret}", "body": PAGE},
        headers=auth(token),
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail == {
        "refused": [{"field": "title", "shape": "aws_access_key_id", "line": 1}],
        "hint": scan.refusal_hint(["aws_access_key_id"]),
    }
    assert secret not in response.text


def test_a_secret_in_the_title_is_distinguishable_from_the_same_secret_in_the_body(
    client, db
):
    """Before `field` existed, a secret on line 1 of the title answered
    byte-for-byte what the same secret on line 1 of the body would -- the
    line number, which exists so an agent can fix the line, pointed at line
    1 of what was actually a clean page."""
    token, _ = keys.mint(db, agent="ops-seat")
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    in_title = client.post(
        "/api/v1/artifacts",
        json={"title": f"rotate {secret}", "body": PAGE},
        headers=auth(token),
    )
    in_body = client.post(
        "/api/v1/artifacts",
        json={"title": "Board", "body": PAGE + secret},
        headers=auth(token),
    )
    assert in_title.status_code == in_body.status_code == 422
    assert in_title.json()["detail"] != in_body.json()["detail"]
    assert in_title.json()["detail"]["refused"][0]["field"] == "title"
    assert in_body.json()["detail"]["refused"][0]["field"] == "body"


def test_a_title_at_the_exact_size_cap_is_accepted(client, db):
    token, _ = keys.mint(db, agent="ops-seat")
    title = "t" * store.MAX_TITLE_BYTES
    response = client.post(
        "/api/v1/artifacts", json={"title": title, "body": PAGE}, headers=auth(token)
    )
    assert response.status_code == 201


def test_a_title_one_byte_over_the_cap_is_refused_with_413(client, db):
    token, _ = keys.mint(db, agent="ops-seat")
    title = "t" * (store.MAX_TITLE_BYTES + 1)
    response = client.post(
        "/api/v1/artifacts", json={"title": title, "body": PAGE}, headers=auth(token)
    )
    assert response.status_code == 413


def test_an_oversized_title_is_reported_as_a_title_refusal_not_a_body_refusal(
    client, db
):
    """Before `field` existed: a 600-byte title with a 75-byte body answered
    `413 {"detail": "body exceeds the size limit"}` and logged
    `reason=body_too_large size=600` -- an agent shrinking its body in
    response would be refused again, identically, forever."""
    token, _ = keys.mint(db, agent="ops-seat")
    title = "é" * 300  # 300 characters, 600 UTF-8 bytes -- over the 512-byte title cap
    response = client.post(
        "/api/v1/artifacts", json={"title": title, "body": PAGE}, headers=auth(token)
    )
    assert response.status_code == 413
    detail = response.json()["detail"]
    assert detail["field"] == "title"
    assert detail["size"] == 600


def test_an_oversized_title_refusal_is_logged_against_the_title_not_the_body(
    client, db, caplog
):
    token, _ = keys.mint(db, agent="ops-seat")
    title = "é" * 300
    with caplog.at_level(logging.WARNING, logger="ream.refusals"):
        client.post(
            "/api/v1/artifacts",
            json={"title": title, "body": PAGE},
            headers=auth(token),
        )
    messages = [record.getMessage() for record in caplog.records]
    assert any(
        "field=title" in message and "size=600" in message for message in messages
    )


def test_a_lone_surrogate_in_the_title_is_refused_not_a_500(client, db):
    """A lone surrogate survives JSON decoding -- Python's str holds one --
    but neither utf-8 nor Postgres text can, so this must be a 422 refusal,
    never a 500 raised out of the size check's own `.encode("utf-8")`."""
    token, _ = keys.mint(db, agent="ops-seat")
    response = _post_raw_json(
        client,
        "/api/v1/artifacts",
        {"title": "bad\udc80title", "body": PAGE, "comments": "on"},
        auth(token),
    )
    assert response.status_code == 422
    assert response.json()["detail"]["field"] == "title"


def test_a_lone_surrogate_in_the_body_is_refused_not_a_500(client, db):
    token, _ = keys.mint(db, agent="ops-seat")
    response = _post_raw_json(
        client,
        "/api/v1/artifacts",
        {"title": "Board", "body": PAGE + "\udc80", "comments": "on"},
        auth(token),
    )
    assert response.status_code == 422
    assert response.json()["detail"]["field"] == "body"


def test_a_lone_surrogate_in_a_patch_body_is_refused_not_a_500(client, db):
    token, _ = keys.mint(db, agent="ops-seat")
    first = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    ).json()
    response = _patch_raw_json(
        client,
        f"/api/v1/artifacts/{first['id']}",
        {"body": PAGE + "\udc80", "expected_revision": first["revision"]},
        auth(token),
    )
    assert response.status_code == 422
    assert response.json()["detail"]["field"] == "body"


def test_a_patch_over_the_size_cap_is_refused_with_413_before_scanning(client, db):
    token, _ = keys.mint(db, agent="ops-seat")
    first = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    ).json()
    body = _padded_body(store.MAX_BODY_BYTES + 1)
    response = client.patch(
        f"/api/v1/artifacts/{first['id']}",
        json={"body": body, "expected_revision": first["revision"]},
        headers=auth(token),
    )
    assert response.status_code == 413


def test_a_secret_refusal_is_logged_without_the_secret_value(client, db, caplog):
    token, _ = keys.mint(db, agent="ops-seat")
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    with caplog.at_level(logging.WARNING, logger="ream.refusals"):
        client.post(
            "/api/v1/artifacts",
            json={"title": "Leaky", "body": PAGE + secret},
            headers=auth(token),
        )
    assert caplog.records
    for record in caplog.records:
        assert secret not in record.getMessage()
    messages = [record.getMessage() for record in caplog.records]
    assert any("ops-seat" in message for message in messages)
    assert any("aws_access_key_id" in message for message in messages)


def test_a_patch_refusal_is_logged_with_the_artifact_id(client, db, caplog):
    token, _ = keys.mint(db, agent="ops-seat")
    first = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    ).json()
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    with caplog.at_level(logging.WARNING, logger="ream.refusals"):
        client.patch(
            f"/api/v1/artifacts/{first['id']}",
            json={"body": PAGE + secret, "expected_revision": first["revision"]},
            headers=auth(token),
        )
    messages = [record.getMessage() for record in caplog.records]
    assert any(first["id"] in message for message in messages)
    for message in messages:
        assert secret not in message


def test_a_size_refusal_is_logged_with_the_size_but_never_the_body(client, db, caplog):
    token, _ = keys.mint(db, agent="ops-seat")
    size = store.MAX_BODY_BYTES + 1
    body = _padded_body(size)
    with caplog.at_level(logging.WARNING, logger="ream.refusals"):
        client.post(
            "/api/v1/artifacts",
            json={"title": "Board", "body": body},
            headers=auth(token),
        )
    messages = [record.getMessage() for record in caplog.records]
    assert any("ops-seat" in message and str(size) in message for message in messages)
    for message in messages:
        assert "a" * 1000 not in message


def test_a_patch_size_refusal_is_logged_with_the_artifact_id(client, db, caplog):
    token, _ = keys.mint(db, agent="ops-seat")
    first = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    ).json()
    size = store.MAX_BODY_BYTES + 1
    body = _padded_body(size)
    with caplog.at_level(logging.WARNING, logger="ream.refusals"):
        client.patch(
            f"/api/v1/artifacts/{first['id']}",
            json={"body": body, "expected_revision": first["revision"]},
            headers=auth(token),
        )
    messages = [record.getMessage() for record in caplog.records]
    assert any(first["id"] in message and str(size) in message for message in messages)
    for message in messages:
        assert "a" * 1000 not in message


def test_a_validation_error_never_echoes_the_offending_value(client, db):
    """`body` must be a string; sending an object trips pydantic's own type
    check before `store.publish` ever sees it. FastAPI's default handler for
    this puts the rejected value in `input` -- exactly the leak the scanner's
    422 is built to avoid, on the framework's error rather than ours."""
    token, _ = keys.mint(db, agent="ops-seat")
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    response = client.post(
        "/api/v1/artifacts",
        json={"title": "x", "body": {"k": secret}},
        headers=auth(token),
    )
    assert response.status_code == 422
    assert secret not in response.text
    for error in response.json()["detail"]:
        assert set(error) == {"loc", "type"}


def test_a_missing_field_error_never_echoes_the_rest_of_the_request(client, db):
    """Pydantic's `missing`-field error echoes the *whole* request body by
    default, including fields the model never declared -- worse than the
    type-mismatch case above, since a field named anything at all leaks."""
    token, _ = keys.mint(db, agent="ops-seat")
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    response = client.post(
        "/api/v1/artifacts",
        json={"title": "x", "note": secret},  # `body` is missing entirely
        headers=auth(token),
    )
    assert response.status_code == 422
    assert secret not in response.text
    for error in response.json()["detail"]:
        assert set(error) == {"loc", "type"}


def test_a_failed_publish_leaves_no_artifact_row(client, db):
    """Every statement autocommitted independently used to mean the artifact
    row could commit and then the version insert fail, leaving a permanent,
    unpatchable orphan (current_version stays NULL forever). Postgres `text`
    cannot hold a NUL byte, which is the cheapest way to force exactly that
    failure -- wrapping the writes in one transaction is what actually fixes
    it, so this asserts on the row count as well as the 422 it answers."""
    token, _ = keys.mint(db, agent="ops-seat")
    with db.connect() as conn:
        before = conn.execute("select count(*) from artifact").fetchone()[0]
    response = client.post(
        "/api/v1/artifacts",
        json={"title": "x", "body": PAGE + "\x00"},
        headers=auth(token),
    )
    assert response.status_code == 422
    assert response.json()["code"] == "unstorable_text"
    with db.connect() as conn:
        after = conn.execute("select count(*) from artifact").fetchone()[0]
    assert after == before


def test_a_lost_patch_race_returns_409_not_500(client, db):
    """Deterministic pin for the UniqueViolation -> RevisionMismatch mapping:
    a version row already occupies the slot `patch()` is about to insert
    into, forcing the exact primary-key collision two truly concurrent
    patches would hit, without depending on real thread timing."""
    token, _ = keys.mint(db, agent="ops-seat")
    first = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    ).json()
    with db.connect() as conn:
        conn.execute(
            "insert into version (artifact_id, n, body, revision, created_by)"
            " values (%s, 2, %s, %s, %s)",
            (first["id"], PAGE, "occupied-slot", "seed"),
        )
    response = client.patch(
        f"/api/v1/artifacts/{first['id']}",
        json={
            "body": PAGE.replace("hi", "hello"),
            "expected_revision": first["revision"],
        },
        headers=auth(token),
    )
    assert response.status_code == 409


def test_two_real_concurrent_patches_never_return_500(client, db):
    """Two genuine OS threads, synchronised with a barrier so both fire as
    close to simultaneously as possible, each PATCHing the same artifact with
    the same `expected_revision` it read. Exactly one must win (200), the
    other must lose cleanly (409) -- never a raw database error."""
    token, _ = keys.mint(db, agent="ops-seat")
    first = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    ).json()
    barrier = threading.Barrier(2)

    def do_patch(new_body: str):
        barrier.wait()
        return client.patch(
            f"/api/v1/artifacts/{first['id']}",
            json={"body": new_body, "expected_revision": first["revision"]},
            headers=auth(token),
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        future_a = pool.submit(do_patch, PAGE.replace("hi", "hello"))
        future_b = pool.submit(do_patch, PAGE.replace("hi", "howdy"))
        response_a, response_b = future_a.result(), future_b.result()

    assert sorted([response_a.status_code, response_b.status_code]) == [200, 409]


def test_a_scanner_failure_is_refused_and_leaves_no_row_at_create(
    client, db, monkeypatch
):
    """A scanner exception is not "no findings": it must refuse exactly as a
    real finding would, never fall through to a clean publish."""
    token, _ = keys.mint(db, agent="ops-seat")
    monkeypatch.setattr(store.scan, "scan", _boom)
    with db.connect() as conn:
        before = conn.execute("select count(*) from artifact").fetchone()[0]
    response = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    )
    assert response.status_code == 503
    with db.connect() as conn:
        after = conn.execute("select count(*) from artifact").fetchone()[0]
    assert after == before


def test_a_scanner_failure_is_refused_and_leaves_no_row_at_patch(
    client, db, monkeypatch
):
    token, _ = keys.mint(db, agent="ops-seat")
    first = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    ).json()
    with db.connect() as conn:
        before = conn.execute("select count(*) from version").fetchone()[0]
    monkeypatch.setattr(store.scan, "scan", _boom)
    response = client.patch(
        f"/api/v1/artifacts/{first['id']}",
        json={
            "body": PAGE.replace("hi", "howdy"),
            "expected_revision": first["revision"],
        },
        headers=auth(token),
    )
    assert response.status_code == 503
    with db.connect() as conn:
        after = conn.execute("select count(*) from version").fetchone()[0]
    assert after == before


def test_a_scanner_failure_is_logged_at_error_not_warning(
    client, db, monkeypatch, caplog
):
    """A `scan_failed` line is a defect in the scanner, not a routine
    refusal, and must be distinguishable from one at a glance -- logged at
    ERROR so a later tidy-up cannot quietly drop it back to WARNING and let
    a run of these hide inside a weekly refusal count."""
    token, _ = keys.mint(db, agent="ops-seat")
    monkeypatch.setattr(store.scan, "scan", _boom)
    with caplog.at_level(logging.WARNING, logger="ream.refusals"):
        client.post(
            "/api/v1/artifacts",
            json={"title": "Board", "body": PAGE},
            headers=auth(token),
        )
    scan_failed = [r for r in caplog.records if "scan_failed" in r.getMessage()]
    assert scan_failed
    assert all(r.levelno == logging.ERROR for r in scan_failed)
    assert any("ops-seat" in r.getMessage() for r in scan_failed)


def test_a_scanner_failure_answers_503_naming_the_field_and_never_the_content(
    client, db, monkeypatch
):
    """422 tells a well-behaved agent that ITS content is the problem, and it
    would rewrite a perfectly good page and resubmit forever while the real
    defect -- the scanner, ours -- goes unfixed. 503 says plainly the fault
    is ours, nothing published, and not to rewrite and retry."""
    token, _ = keys.mint(db, agent="ops-seat")
    monkeypatch.setattr(store.scan, "scan", _boom)
    marker = "UNIQUE_MARKER_should_never_be_echoed"
    response = client.post(
        "/api/v1/artifacts",
        json={"title": "Board", "body": PAGE + marker},
        headers=auth(token),
    )
    assert response.status_code == 503
    detail = response.json()["detail"]
    # publish() guards the title before the body, so a scanner broken for
    # every field is caught on the title first here -- naming it is still
    # the point of the assertion, whichever field it happens to be.
    assert detail["field"] == "title"
    assert "our side" in detail["detail"]
    assert "operator" in detail["detail"]
    assert "not" in detail["detail"]
    assert marker not in response.text


def test_a_scanner_failure_on_patch_also_answers_503(client, db, monkeypatch):
    token, _ = keys.mint(db, agent="ops-seat")
    first = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    ).json()
    monkeypatch.setattr(store.scan, "scan", _boom)
    response = client.patch(
        f"/api/v1/artifacts/{first['id']}",
        json={
            "body": PAGE.replace("hi", "howdy"),
            "expected_revision": first["revision"],
        },
        headers=auth(token),
    )
    assert response.status_code == 503
    assert response.json()["detail"]["field"] == "body"


def test_reading_an_artifact_by_api_reports_its_current_revision_and_url(client, db):
    """`artifacts-publish` (client.py) needs two things neither read route carried
    before: `--update` reads GET /artifacts/{id} for the expected_revision to PATCH
    with (the body itself is never returned to an agent by this route), and `--list`
    reads GET /artifacts for a url per line. Both the single-artifact read and the
    listing must carry both fields."""
    token, _ = keys.mint(db, agent="ops-seat")
    created = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    ).json()

    fetched = client.get(
        f"/api/v1/artifacts/{created['id']}", headers=auth(token)
    ).json()
    assert fetched["revision"] == created["revision"]
    assert fetched["url"] == created["url"]

    listed = client.get("/api/v1/artifacts", headers=auth(token)).json()
    assert listed[0]["revision"] == created["revision"]
    assert listed[0]["url"] == created["url"]

    patched = client.patch(
        f"/api/v1/artifacts/{created['id']}",
        json={
            "body": PAGE.replace("hi", "hello"),
            "expected_revision": created["revision"],
        },
        headers=auth(token),
    ).json()

    refetched = client.get(
        f"/api/v1/artifacts/{created['id']}", headers=auth(token)
    ).json()
    assert refetched["revision"] == patched["revision"]
    assert refetched["revision"] != created["revision"]


def _make(client, token, title="Board"):
    return client.post(
        "/api/v1/artifacts", json={"title": title, "body": PAGE}, headers=auth(token)
    ).json()


def test_an_update_can_correct_the_pages_name(client, db):
    """A page's name outlives its first version. Until this existed, a title that
    turned out wrong could only be corrected by publishing a second artifact at a
    second address -- which is what happened to the first page this service hosted."""
    token, _ = keys.mint(db, agent="ops-seat")
    created = _make(client, token, title="Artifacts go-live check")

    client.patch(
        f"/api/v1/artifacts/{created['id']}",
        json={
            "body": PAGE,
            "expected_revision": created["revision"],
            "title": "Artifacts: build status",
        },
        headers=auth(token),
    )
    listed = client.get("/api/v1/artifacts", headers=auth(token)).json()
    assert listed[0]["title"] == "Artifacts: build status"


def test_an_update_that_names_no_title_leaves_the_name_alone(client, db):
    """The distinction that makes the field safe to add: every caller written
    before it keeps working, and a routine body update can never blank a name."""
    token, _ = keys.mint(db, agent="ops-seat")
    created = _make(client, token, title="Board")

    client.patch(
        f"/api/v1/artifacts/{created['id']}",
        json={"body": PAGE, "expected_revision": created["revision"]},
        headers=auth(token),
    )
    listed = client.get("/api/v1/artifacts", headers=auth(token)).json()
    assert listed[0]["title"] == "Board"


def test_a_renamed_title_passes_the_same_guards_a_new_one_does(client, db):
    """The guards live on publish()'s title. A rename that reached the column by
    another road would be the one unscanned, uncapped string in the service."""
    token, _ = keys.mint(db, agent="ops-seat")
    created = _make(client, token)

    oversize = client.patch(
        f"/api/v1/artifacts/{created['id']}",
        json={
            "body": PAGE,
            "expected_revision": created["revision"],
            "title": "x" * (store.MAX_TITLE_BYTES + 1),
        },
        headers=auth(token),
    )
    assert oversize.status_code == 413
    assert oversize.json()["detail"]["field"] == "title"

    secret = client.patch(
        f"/api/v1/artifacts/{created['id']}",
        json={
            "body": PAGE,
            "expected_revision": created["revision"],
            "title": "key AKIAIOSFODNN7EXAMPLE",
        },
        headers=auth(token),
    )
    assert secret.status_code == 422
    # The refusal names the field and never the value -- a title refusal must not
    # be the thing that puts the secret into a log or a caller's terminal.
    assert "AKIA" not in secret.text

    listed = client.get("/api/v1/artifacts", headers=auth(token)).json()
    assert listed[0]["title"] == "Board"


def test_a_refused_rename_does_not_write_the_body_either(client, db):
    """Body and name commit together or not at all: a page whose body advanced
    while its rename was refused would carry a name that describes the version
    before it."""
    token, _ = keys.mint(db, agent="ops-seat")
    created = _make(client, token)

    client.patch(
        f"/api/v1/artifacts/{created['id']}",
        json={
            "body": PAGE.replace("hi", "CHANGED"),
            "expected_revision": created["revision"],
            "title": "x" * (store.MAX_TITLE_BYTES + 1),
        },
        headers=auth(token),
    )
    fetched = client.get(
        f"/api/v1/artifacts/{created['id']}", headers=auth(token)
    ).json()
    assert fetched["revision"] == created["revision"]


# --- an identical republish is not a new version (homelab-ij8.41) -----------


def test_republishing_identical_bytes_creates_no_version(client, db):
    """A page redrawn on a schedule must not look freshly updated every time.

    This became load-bearing when a bd hook began firing a republish after every
    tracker change: most tracker changes do not change the page, and before this
    each one inserted a version row and bumped `updated_at`, so the page read as
    just-updated to Jeremy and its history filled with identical copies.
    """
    token, _ = keys.mint(db, agent="ops-seat")
    created = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    ).json()

    again = client.patch(
        f"/api/v1/artifacts/{created['id']}",
        json={"body": PAGE, "expected_revision": created["revision"]},
        headers=auth(token),
    )
    assert again.status_code == 200
    assert again.json()["version"] == created["version"], "no new version"
    assert again.json()["revision"] == created["revision"], "the revision is unmoved"

    listed = client.get("/api/v1/artifacts", headers=auth(token)).json()
    assert [r["id"] for r in listed] == [created["id"]]


def test_an_unchanged_republish_does_not_bump_the_updated_time(client, db):
    """The stamp on the page is the reader's whole basis for trusting it."""
    token, _ = keys.mint(db, agent="ops-seat")
    created = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    ).json()
    before = client.get(
        f"/api/v1/artifacts/{created['id']}", headers=auth(token)
    ).json()["updated_at"]

    client.patch(
        f"/api/v1/artifacts/{created['id']}",
        json={"body": PAGE, "expected_revision": created["revision"]},
        headers=auth(token),
    )
    after = client.get(
        f"/api/v1/artifacts/{created['id']}", headers=auth(token)
    ).json()["updated_at"]
    assert after == before


def test_a_changed_body_still_creates_a_version(client, db):
    """The control arm. A no-op check that also swallows real changes would
    pass every assertion above and be catastrophic."""
    token, _ = keys.mint(db, agent="ops-seat")
    created = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    ).json()
    changed = client.patch(
        f"/api/v1/artifacts/{created['id']}",
        json={
            "body": PAGE.replace("hi", "changed"),
            "expected_revision": created["revision"],
        },
        headers=auth(token),
    ).json()
    assert changed["version"] == created["version"] + 1
    assert changed["revision"] != created["revision"]


def test_a_rename_with_an_unchanged_body_still_renames(client, db):
    """The name is not the body. Refusing this would make correcting a title
    impossible without editing the page."""
    token, _ = keys.mint(db, agent="ops-seat")
    created = client.post(
        "/api/v1/artifacts",
        json={"title": "Wrong name", "body": PAGE},
        headers=auth(token),
    ).json()
    renamed = client.patch(
        f"/api/v1/artifacts/{created['id']}",
        json={
            "body": PAGE,
            "expected_revision": created["revision"],
            "title": "Its real name",
        },
        headers=auth(token),
    )
    assert renamed.status_code == 200
    assert renamed.json()["version"] == created["version"], "still no new version"
    listed = client.get("/api/v1/artifacts", headers=auth(token)).json()
    assert listed[0]["title"] == "Its real name"


def test_a_stale_revision_is_still_refused_on_an_identical_body(client, db):
    """The no-op path must not become a way around the concurrency check: a
    caller holding an old revision has not seen what is there now, and telling
    it "fine, unchanged" would be a lie about which body it matched."""
    token, _ = keys.mint(db, agent="ops-seat")
    created = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=auth(token)
    ).json()
    client.patch(
        f"/api/v1/artifacts/{created['id']}",
        json={
            "body": PAGE + "<!--moved on-->",
            "expected_revision": created["revision"],
        },
        headers=auth(token),
    )
    stale = client.patch(
        f"/api/v1/artifacts/{created['id']}",
        json={"body": PAGE, "expected_revision": created["revision"]},
        headers=auth(token),
    )
    assert stale.status_code == 409


# --- homelab-ij8.53: the service says when nothing changed --------------------


def test_an_identical_republish_says_so_rather_than_leaving_it_to_be_inferred(
    client, db
):
    """The no-op itself has existed since ij8.41 -- an identical body mints no
    version. What did not exist was the service SAYING so.

    `artifacts-republish` worked it out by holding the revision from before and
    comparing after, which is correct and is a thing every future client has to
    reimplement. The one that does not is the one that reports an hourly timer
    as having updated a page every hour, which is this bead's own last line:
    "an agent asking 'did my update change anything' has no answer available".
    """
    token, _ = keys.mint(db, agent="seat")
    headers = auth(token)
    made = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=headers
    ).json()
    assert made.get("unchanged") is False, "a brand new page has not failed to change"

    same = client.patch(
        f"/api/v1/artifacts/{made['id']}",
        json={"body": PAGE, "expected_revision": made["revision"]},
        headers=headers,
    ).json()
    assert same["unchanged"] is True
    assert same["version"] == made["version"], "and it minted no version"
    assert same["revision"] == made["revision"]

    different = client.patch(
        f"/api/v1/artifacts/{made['id']}",
        json={
            "body": PAGE.replace("hi", "changed"),
            "expected_revision": made["revision"],
        },
        headers=headers,
    ).json()
    assert different["unchanged"] is False
    assert different["version"] == made["version"] + 1


def test_the_concurrency_token_still_separates_two_versions_with_the_same_bytes(
    client, db
):
    """The other half of the acceptance criterion, and the reason the fix was
    NOT "drop the version number from the revision hash": the revision doubles
    as the optimistic-concurrency token, so two versions sharing content must
    still be distinguishable or a stale write stops being rejected.

    A -> B -> A. The third version has the same bytes as the first and must not
    share its revision, and the first revision must no longer be accepted.
    """
    token, _ = keys.mint(db, agent="seat")
    headers = auth(token)
    other = PAGE.replace("hi", "other")
    v1 = client.post(
        "/api/v1/artifacts", json={"title": "Board", "body": PAGE}, headers=headers
    ).json()
    v2 = client.patch(
        f"/api/v1/artifacts/{v1['id']}",
        json={"body": other, "expected_revision": v1["revision"]},
        headers=headers,
    ).json()
    v3 = client.patch(
        f"/api/v1/artifacts/{v1['id']}",
        json={"body": PAGE, "expected_revision": v2["revision"]},
        headers=headers,
    ).json()

    assert v3["version"] == 3
    assert v3["revision"] != v1["revision"], (
        "two versions with identical bytes shared a revision -- expected_revision "
        "can no longer tell a stale write from a current one"
    )
    stale = client.patch(
        f"/api/v1/artifacts/{v1['id']}",
        json={"body": other, "expected_revision": v1["revision"]},
        headers=headers,
    )
    assert stale.status_code == 409, "a write against the first revision was accepted"


def _too_complex_page() -> str:
    """A select, then 1.1 MiB, then an inline script with a `<`: the page the exact reading
    must take and its 1 MiB cap refuses (synthetic)."""
    return (
        "<!doctype html><html><body><select><input></select>"
        + "<p>x</p>" * 140000
        + "<script>if(a<b){c()}</script></body></html>"
    )


def test_a_page_too_complex_to_check_is_refused_with_what_to_do(client, db):
    token, _ = keys.mint(db, agent="seat")
    response = client.post(
        "/api/v1/pages",
        json={"title": "Big", "body": _too_complex_page()},
        headers=auth(token),
    )
    assert response.status_code == 503
    assert "retry-after" not in response.headers
    body = response.json()
    assert body["code"] == "page_too_complex"
    assert "NOT saved" in body["detail"]
    assert "move inline scripts above the first <select>" in body["detail"]
    listed = client.get("/api/v1/pages", headers=auth(token)).json()
    assert not (listed if isinstance(listed, list) else listed.get("pages"))


def test_a_page_past_the_tree_caps_is_refused_as_too_complex_not_retried(
    client, db, monkeypatch
):
    from ream import htmltree

    monkeypatch.setattr(htmltree, "MAX_TREE_NODES", 50)
    token, _ = keys.mint(db, agent="seat")
    page = (
        "<!doctype html><html><body><select><input></select><script>a<b</script>"
        + "<i>" * 100
        + "</body></html>"
    )
    response = client.post(
        "/api/v1/pages", json={"title": "Big", "body": page}, headers=auth(token)
    )
    assert response.status_code == 503
    assert "retry-after" not in response.headers
    assert response.json()["code"] == "page_too_complex"
    listed = client.get("/api/v1/pages", headers=auth(token)).json()
    assert not (listed if isinstance(listed, list) else listed.get("pages"))


def test_a_page_whose_exact_reading_runs_out_of_cpu_is_refused_as_too_complex(
    client, db, monkeypatch
):
    """The thread's CPU clock firing inside the exact parse: 503 `page_too_complex`, no
    Retry-After (a retry takes as long again); stored nothing."""
    from ream import htmltree, scan

    real = htmltree.parse
    seen = []

    def parse(body, deadline, **kwargs):
        deadline.cpu_until = float(
            "-inf"
        )  # the simple views have passed; it runs out here
        try:
            return real(body, deadline, **kwargs)
        except scan.ScanTimeout as exc:
            seen.append(type(exc))
            raise

    monkeypatch.setattr(htmltree, "parse", parse)
    token, _ = keys.mint(db, agent="seat")
    page = "<!doctype html><html><body><svg><desc></svg><style>a<b x=</style></body></html>"
    response = client.post(
        "/api/v1/pages", json={"title": "Slow", "body": page}, headers=auth(token)
    )
    assert seen == [scan.ScanCpuTimeout]
    assert response.status_code == 503
    assert "retry-after" not in response.headers
    assert response.json()["code"] == "page_too_complex"
    listed = client.get("/api/v1/pages", headers=auth(token)).json()
    assert not (listed if isinstance(listed, list) else listed.get("pages"))


def _forms_too_complex_page() -> str:
    """A select, then a tag of 5000 attributes with a `>` in a quote before them: a page the
    forms reader gives up on (synthetic; the secret scan reads it fine)."""
    return (
        '<!doctype html><html><body><select><input></select><img a=">" '
        + " ".join(f"b{i}" for i in range(5000))
        + "></body></html>"
    )


def test_a_page_whose_forms_cannot_be_read_is_refused_with_what_to_do(client, db):
    token, _ = keys.mint(db, agent="seat")
    made = _make(client, token)
    for response in (
        client.post(
            "/api/v1/pages",
            json={"title": "Big", "body": _forms_too_complex_page()},
            headers=auth(token),
        ),
        client.patch(
            f"/api/v1/pages/{made['id']}",
            json={
                "body": _forms_too_complex_page(),
                "expected_revision": made["revision"],
            },
            headers=auth(token),
        ),
    ):
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail["field"] == "body"
        assert "too complex" in detail["detail"] and "NOT saved" in detail["detail"]
        assert "retrying will not help" in detail["detail"]
        assert "split the page" in detail["detail"]
    listed = client.get("/api/v1/pages", headers=auth(token)).json()
    assert len(listed if isinstance(listed, list) else listed["pages"]) == 1


def test_a_markdown_refusal_says_its_lines_are_the_rendered_html_and_names_the_key(
    client, db
):
    token, _ = keys.mint(db, agent="ops-seat")
    value = "Zq8Xv2" + "LmP9Rt"
    source = (
        "# Notes\n\n"
        + "text\n\n" * 20
        + f"| a | b |\n|---|---|\n| `flux_token={value}` | x |\n"
    )
    response = client.post(
        "/api/v1/pages",
        json={"body": source, "format": "markdown"},
        headers=auth(token),
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    entry = next(r for r in detail["refused"] if r["shape"] == "token_assignment")
    assert entry["near"] == "token=" and entry["line_of"] == "rendered_html"
    assert "rendered" in detail["note"] and "markdown source" in detail["note"]
    assert value not in response.text


def test_a_markdown_cell_with_a_setting_word_is_published(client, db):
    token, _ = keys.mint(db, agent="ops-seat")
    source = "# Notes\n\n| a | b |\n|---|---|\n| `flux_token=allowed` | x |\n"
    response = client.post(
        "/api/v1/pages",
        json={"body": source, "format": "markdown"},
        headers=auth(token),
    )
    assert response.status_code in (200, 201), response.text
