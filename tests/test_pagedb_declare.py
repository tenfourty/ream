"""Declaring a page's database (live pages slice 1, step 3): `store.publish(db_rules=)`,
`store.patch(db_rules=)`, the rules row in the version's transaction, carry-forward through every
writer, `duplicate`, the API's `db` field and the MCP `db` argument."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from ream import dbrules, keys, store
from ream.app import create_gallery_app

PAGE = "<!doctype html><html><head><title>t</title></head><body>{}</body></html>"
RULES = {"rules": [{"path": "data", "read": "view", "write": "interact"}]}
DEFAULT_STORED = dbrules.to_json(dbrules.parse({}))


def _rev(db, page_id):
    with db.connect() as conn:
        return conn.execute(
            "select v.revision from artifact a join version v"
            " on v.artifact_id = a.id and v.n = a.current_version where a.id = %s",
            (page_id,),
        ).fetchone()[0]


def _rows(db, page_id):
    with db.connect() as conn:
        return conn.execute(
            "select version_n, rules from page_db_rules where artifact_id = %s"
            " order by version_n",
            (page_id,),
        ).fetchall()


def _version(db, page_id):
    with db.connect() as conn:
        return conn.execute(
            "select current_version from artifact where id = %s", (page_id,)
        ).fetchone()[0]


def _patch(db, pg, body=None, **kw):
    return store.patch(
        db, "seat", pg.id, body or PAGE.format("<p>1</p>"), _rev(db, pg.id), **kw
    )


def test_publish_without_a_declaration_writes_no_row(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"))
    assert _rows(db, pg.id) == []
    assert store.db_rules_in_force(db, pg.id) is None


def test_publish_with_rules_stores_them_as_version_one(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=RULES)
    rows = _rows(db, pg.id)
    assert [r[0] for r in rows] == [1]
    assert store.db_rules_in_force(db, pg.id) == RULES


def test_empty_declaration_is_stored_expanded(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules={})
    assert store.db_rules_in_force(db, pg.id) == DEFAULT_STORED
    assert DEFAULT_STORED["rules"]


def test_a_bad_declaration_stores_no_page(db):
    with pytest.raises(dbrules.RulesError):
        store.publish(
            db,
            "seat",
            "t",
            PAGE.format("<p>1</p>"),
            db_rules={"rules": [{"path": "a b", "read": "view", "write": "view"}]},
        )
    with db.connect() as conn:
        assert conn.execute("select count(*) from artifact").fetchone()[0] == 0


def test_a_declaration_over_the_cap_is_refused(db):
    big = {
        "rules": [{"path": f"p{i}", "read": "view", "write": "view"} for i in range(5)]
    }
    big["pad"] = "x" * dbrules.RULES_JSON_MAX
    with pytest.raises(dbrules.RulesError, match="over"):
        store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=big)


def test_a_non_json_declaration_is_refused(db):
    with pytest.raises(dbrules.RulesError):
        store.publish(
            db, "seat", "t", PAGE.format("<p>1</p>"), db_rules={"rules": {1, 2}}
        )


def test_a_secret_in_a_declaration_is_refused(db):
    token = "AKIA" + "IOSFODNN7EXAMPLE"
    bad = {"rules": [{"path": token, "read": "view", "write": "view"}]}
    with pytest.raises(store.SecretFound) as found:
        store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=bad)
    assert found.value.field == "db"


def test_patch_keeps_the_rules_when_omitted(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=RULES)
    out = _patch(db, pg, PAGE.format("<p>2</p>"))
    assert out.version == 2
    assert store.db_rules_in_force(db, pg.id) == RULES
    assert [r[0] for r in _rows(db, pg.id)] == [1]


def test_a_changed_declaration_on_an_identical_body_mints_a_version(db):
    body = PAGE.format("<p>1</p>")
    pg = store.publish(db, "seat", "t", body, db_rules=RULES)
    out = _patch(db, pg, body, db_rules={})
    assert out.version == 2 and not out.unchanged
    assert store.db_rules_in_force(db, pg.id) == DEFAULT_STORED
    assert [r[0] for r in _rows(db, pg.id)] == [1, 2]


def test_the_same_declaration_on_an_identical_body_is_nothing(db):
    body = PAGE.format("<p>1</p>")
    pg = store.publish(db, "seat", "t", body, db_rules=RULES)
    out = _patch(db, pg, body, db_rules=RULES)
    assert out.unchanged and out.version == 1
    assert [r[0] for r in _rows(db, pg.id)] == [1]


def test_the_defaults_given_as_empty_equal_the_stored_defaults(db):
    body = PAGE.format("<p>1</p>")
    pg = store.publish(db, "seat", "t", body, db_rules={})
    assert _patch(db, pg, body, db_rules={}).unchanged


def test_none_removes_the_declaration_and_a_later_version_keeps_it_removed(db):
    body = PAGE.format("<p>1</p>")
    pg = store.publish(db, "seat", "t", body, db_rules=RULES)
    out = _patch(db, pg, body, db_rules=None)
    assert out.version == 2
    assert store.db_rules_in_force(db, pg.id) is None
    _patch(db, pg, PAGE.format("<p>3</p>"))
    assert store.db_rules_in_force(db, pg.id) is None
    # Removing what is not there is nothing.
    assert _patch(db, pg, PAGE.format("<p>3</p>"), db_rules=None).unchanged


def test_declaring_after_a_removal_is_a_new_row(db):
    body = PAGE.format("<p>1</p>")
    pg = store.publish(db, "seat", "t", body)
    _patch(db, pg, body, db_rules=RULES)
    assert store.db_rules_in_force(db, pg.id) == RULES
    assert [r[0] for r in _rows(db, pg.id)] == [2]


def test_a_bad_patch_declaration_changes_nothing(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=RULES)
    with pytest.raises(dbrules.RulesError):
        _patch(db, pg, PAGE.format("<p>2</p>"), db_rules={"rules": "no"})
    assert _version(db, pg.id) == 1


def test_a_stale_revision_writes_no_rules_row(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"))
    with pytest.raises(store.RevisionMismatch):
        store.patch(db, "seat", pg.id, PAGE.format("<p>2</p>"), "stale", db_rules=RULES)
    assert _rows(db, pg.id) == []


def test_the_lookup_is_newest_row_at_or_below_the_current_version(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=RULES)
    _patch(db, pg, PAGE.format("<p>2</p>"))
    _patch(db, pg, PAGE.format("<p>3</p>"), db_rules={})
    with db.connect() as conn:
        assert store.rules_json_at(conn, pg.id, 1) == RULES
        assert store.rules_json_at(conn, pg.id, 2) == RULES
        assert store.rules_json_at(conn, pg.id, 3) == DEFAULT_STORED
        assert store.rules_json_at(conn, pg.id, 99) == DEFAULT_STORED


def test_a_section_update_carries_the_rules_forward(db):
    body = PAGE.format('<div id="log"><p>x</p></div>')
    pg = store.publish(db, "seat", "t", body, db_rules=RULES)
    store.patch_section(db, "seat", pg.id, "log", "append", "<b>y</b>")
    assert _version(db, pg.id) == 2
    assert store.db_rules_in_force(db, pg.id) == RULES


def test_edits_carry_the_rules_forward(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>one</p>"), db_rules=RULES)
    store.patch_edits(db, "seat", pg.id, [("one", "two")])
    assert _version(db, pg.id) == 2
    assert store.db_rules_in_force(db, pg.id) == RULES


def test_restore_keeps_the_live_rules(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=RULES)
    _patch(db, pg, PAGE.format("<p>2</p>"), db_rules={})
    store.restore(db, "seat", pg.id, 1, _rev(db, pg.id), by="seat")
    assert _version(db, pg.id) == 3
    # Version 1 declared RULES; the live rules (the defaults) stay.
    assert store.db_rules_in_force(db, pg.id) == DEFAULT_STORED


def test_duplicate_copies_the_rules_as_version_one_and_no_data(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=RULES)
    _patch(db, pg, PAGE.format("<p>2</p>"), db_rules={})
    copy, _ = store.duplicate(db, pg.id, agent="seat")
    assert [r[0] for r in _rows(db, copy.id)] == [1]
    assert store.db_rules_in_force(db, copy.id) == DEFAULT_STORED


def test_duplicate_of_a_page_without_a_declaration_has_none(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"))
    copy, _ = store.duplicate(db, pg.id, agent="seat")
    assert _rows(db, copy.id) == []


def test_another_agent_cannot_patch_the_declaration(db):
    pg = store.publish(db, "seat", "t", PAGE.format("<p>1</p>"), db_rules=RULES)
    with pytest.raises(store.NotFound):
        store.patch(
            db, "other", pg.id, PAGE.format("<p>1</p>"), _rev(db, pg.id), db_rules={}
        )
    assert store.db_rules_in_force(db, pg.id) == RULES


# --- the API ---


@pytest.fixture()
def api(db):
    return TestClient(create_gallery_app(db), base_url="https://testserver")


@pytest.fixture()
def head(db):
    token, _ = keys.mint(db, agent="seat")
    return {"Authorization": f"Bearer {token}"}


def _publish(api, head, **extra):
    return api.post(
        "/api/v1/pages",
        headers=head,
        json={
            "title": "t",
            "body": PAGE.format("<p>1</p>"),
            "comments": "off",
            **extra,
        },
    )


def test_api_publish_echoes_db_only_when_sent(api, head):
    assert "db" not in _publish(api, head).json()
    assert _publish(api, head, db=None).json()["db"] is None
    assert _publish(api, head, db={}).json()["db"] == DEFAULT_STORED
    assert _publish(api, head, db=RULES).json()["db"] == RULES


def test_api_publish_bad_rules_is_422_naming_the_rule(api, head):
    bad = {
        "rules": [
            {"path": "ok", "read": "view", "write": "view"},
            {"path": "x", "read": "nope", "write": "view"},
        ]
    }
    r = _publish(api, head, db=bad)
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["field"] == "db" and detail["rule"] == 1 and detail["detail"]


def test_api_bad_declaration_as_a_whole_has_a_null_rule(api, head):
    r = _publish(api, head, db={"nope": 1})
    assert r.status_code == 422
    assert r.json()["detail"]["rule"] is None


def test_api_patch_omitted_keeps_empty_defaults_null_removes(api, head, db):
    pid = _publish(api, head, db=RULES).json()["id"]

    def update(**extra):
        return api.patch(
            f"/api/v1/pages/{pid}",
            headers=head,
            json={
                "body": PAGE.format("<p>1</p>"),
                "expected_revision": _rev(db, pid),
                **extra,
            },
        )

    r = update()
    assert r.status_code == 200 and "db" not in r.json() and r.json()["unchanged"]
    assert store.db_rules_in_force(db, pid) == RULES
    r = update(db={})
    assert r.json()["db"] == DEFAULT_STORED and r.json()["version"] == 2
    r = update(db=None)
    assert r.json()["db"] is None and r.json()["version"] == 3
    assert store.db_rules_in_force(db, pid) is None


def test_api_patch_with_db_and_edits_is_422(api, head, db):
    pid = _publish(api, head).json()["id"]
    r = api.patch(
        f"/api/v1/pages/{pid}",
        headers=head,
        json={"edits": [{"old_str": "1", "new_str": "2"}], "db": {}},
    )
    assert r.status_code == 422


def test_api_patch_bad_rules_is_422_and_changes_nothing(api, head, db):
    pid = _publish(api, head, db=RULES).json()["id"]
    r = api.patch(
        f"/api/v1/pages/{pid}",
        headers=head,
        json={
            "body": PAGE.format("<p>2</p>"),
            "expected_revision": _rev(db, pid),
            "db": {"rules": [{"path": "a", "read": "view"}]},
        },
    )
    assert r.status_code == 422 and r.json()["detail"]["field"] == "db"
    assert _version(db, pid) == 1


def test_api_secret_in_declaration_is_422_on_field_db(api, head):
    token = "AKIA" + "IOSFODNN7EXAMPLE"
    r = _publish(
        api, head, db={"rules": [{"path": token, "read": "view", "write": "view"}]}
    )
    assert r.status_code == 422
    assert json.dumps(r.json()).count(token) == 0


def test_the_older_word_serves_db_too(api, head):
    r = api.post(
        "/api/v1/artifacts",
        headers=head,
        json={
            "title": "t",
            "body": PAGE.format("<p>1</p>"),
            "comments": "off",
            "db": RULES,
        },
    )
    assert r.status_code == 201 and r.json()["db"] == RULES
