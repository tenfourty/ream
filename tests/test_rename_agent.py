"""Renaming an agent, and merging one into another (6 Oct 2026).

Jeremy renamed every permanent agent from "seat" to "<area> maintainer". The
rule these tests hold: nothing already published breaks or changes owner, the
old key keeps working as the new name, and the old name still means the new
one wherever somebody types it.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from ream import (
    admin,
    agents,
    comments,
    decisions,
    events,
    keys,
    rename,
    store,
    watches,
)
from ream.app import create_gallery_app
from ream.db import jsonb

PAGE = "<!doctype html><html><head><title>t</title></head><body><p>x</p></body></html>"
OPTIONS = [{"letter": "a", "label": "yes"}, {"letter": "b", "label": "no"}]

# Every column a rename rewrites, as (table, column, extra where).
COLUMNS = [
    ("agent_key", "agent", ""),
    ("artifact", "agent", ""),
    ("version", "created_by", ""),
    ("comment", "author", " and author_kind = 'agent'"),
    ("comment", "resolved_by", ""),
    ("decision", "answered_by", ""),
    ("decision", "recorded_by", ""),
    ("decision", "acknowledged_by", ""),
    ("decision_outcome", "agent", ""),
    ("receipt", "agent", ""),
    ("event", "agent", ""),
    ("event", "actor", ""),
    ("connect_request", "agent", ""),
    ("seat_grant", "agent", ""),
    ("seat_read", "agent", ""),
    ("idempotency", "agent", ""),
    ("page_watch", "agent", ""),
    ("page_doc", "updated_by", ""),
    ("page_link", "created_by", ""),
    ("page_link", "withdrawn_by", ""),
]


def _under(db, name: str) -> dict[str, int]:
    out = {}
    with db.connect() as conn:
        for table, col, extra in COLUMNS:
            out[f"{table}.{col}"] = conn.execute(
                f"select count(*) from {table} where {col} = %s{extra}",  # noqa: S608
                (name,),
            ).fetchone()[0]
    return out


@pytest.fixture()
def api(db):
    return TestClient(create_gallery_app(db), base_url="https://testserver")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _populate(db, agent: str, *, session: str = "s1", scope: str = "x:one"):
    """One of everything that names `agent`. Returns (token, page id, decision id)."""
    token, _ = keys.mint(db, agent)
    page = store.publish(
        db, agent, f"{agent} board", PAGE, session=f"{agent}/{session}"
    )
    asked = decisions.ask(
        db, agent=agent, artifact_id=page.id, question="q?", options=OPTIONS
    )
    decisions.record_elsewhere(
        db, asked.id, letter="a", note="said so", source="terminal", recorded_by=agent
    )
    decisions.acknowledge(db, agent, asked.id)
    decisions.record_outcome(db, asked.id, agent=agent, body="done")
    root = comments.add(
        db, artifact_id=page.id, author_kind="human", author="jeremy", body="hm"
    )
    comments.add(
        db,
        artifact_id=page.id,
        author_kind="agent",
        author=agent,
        body="fixed",
        thread_root=root.id,
        agent=agent,
    )
    comments.resolve(db, root.id, by=agent)
    # No path writes an agent into answered_by today (only his page does, as
    # "jeremy"), but a rename that met one would move it.
    legacy = decisions.ask(
        db, agent=agent, artifact_id=page.id, question="old?", options=OPTIONS
    )
    with db.connect() as conn:
        conn.execute(
            "update decision set answer = 'b', answered_at = %s, answered_by = %s"
            " where id = %s",
            (datetime.now(UTC), agent, legacy.id),
        )
        conn.execute(
            "insert into seat_grant (agent, scope) values (%s, %s)", (agent, scope)
        )
        conn.execute(
            "insert into seat_read (agent, session, last_read_at) values (%s, %s, %s)",
            (agent, session, datetime.now(UTC) - timedelta(hours=1)),
        )
        conn.execute(
            "insert into idempotency (agent, route, key, body_sha256, status,"
            " response, expires_at) values (%s, 'r', 'k', 'h', 200, %s, %s)",
            (agent, jsonb({"from": agent}), datetime.now(UTC) + timedelta(hours=1)),
        )
        conn.execute(
            "insert into connect_request (id, code, poll_sha256, from_address,"
            " expires_at, approved_at, agent) values (%s, %s, %s, '1.2.3.4',"
            " %s, %s, %s)",
            (
                f"cr-{agent}",
                f"C-{agent}",
                f"p-{agent}",
                datetime.now(UTC) + timedelta(hours=1),
                datetime.now(UTC),
                agent,
            ),
        )
        conn.execute(
            "insert into page_doc (artifact_id, path, collection, body, bytes, version,"
            " updated_at, updated_by) values (%s, 'notes/n1', 'notes', '{}', 2, 1, %s, %s)",
            (page.id, datetime.now(UTC), agent),
        )
        # a link the agent made and withdrew (a later step lets an agent do both)
        conn.execute(
            "insert into page_link (id, artifact_id, token_sha256, level, created_by,"
            " created_at, withdrawn_at, withdrawn_by)"
            " values (%s, %s, %s, 'interact', %s, %s, %s, %s)",
            (
                f"l-{agent}"[:12],
                page.id,
                f"h-{agent}",
                agent,
                datetime.now(UTC),
                datetime.now(UTC),
                agent,
            ),
        )
    assert watches.watch(db, agent, page.id, session=f"{agent}/{session}")
    return token, page.id, asked.id


def test_a_plain_rename_moves_every_column_and_the_old_key_is_the_new_name(db, api):
    token, page_id, decision_id = _populate(db, "cove-seat")
    before = _under(db, "cove-seat")
    assert all(n > 0 for n in before.values()), before

    counts = rename.rename_agent(db, "cove-seat", "cove-maintainer", dry_run=False)

    assert set(_under(db, "cove-seat").values()) == {0}
    assert _under(db, "cove-maintainer") == before
    for column, n in before.items():
        assert counts[column] == n, column
    assert counts["agent_alias"] == 1

    mine = api.get("/api/v1/artifacts", headers=_auth(token))
    assert mine.status_code == 200
    assert [row["id"] for row in mine.json()] == [page_id]
    assert mine.json()[0]["agent"] == "cove-maintainer"
    asked = api.get(f"/api/v1/artifacts/{page_id}/decisions", headers=_auth(token))
    relayed = {d["id"]: d for d in asked.json()}[decision_id]
    assert relayed["answer"] == "a"
    assert relayed["recorded_by"] == "cove-maintainer"
    assert events.list_for_agent(db, "cove-maintainer") != []


def test_the_dry_run_reports_the_same_counts_and_changes_nothing(db):
    _populate(db, "warpgate-arc")
    before = _under(db, "warpgate-arc")

    dry = rename.rename_agent(db, "warpgate-arc", "warpgate-maintainer", dry_run=True)
    assert _under(db, "warpgate-arc") == before
    assert rename.resolve(db, "warpgate-arc") == "warpgate-arc"

    real = rename.rename_agent(db, "warpgate-arc", "warpgate-maintainer", dry_run=False)
    assert dry == real
    assert sum(real.values()) > 0


def test_running_it_again_changes_nothing_and_succeeds(db):
    _populate(db, "homelab-ops")
    rename.rename_agent(db, "homelab-ops", "homelab-maintainer", dry_run=False)
    after = _under(db, "homelab-maintainer")

    again = rename.rename_agent(db, "homelab-ops", "homelab-maintainer", dry_run=False)
    assert set(again.values()) == {0}
    assert _under(db, "homelab-maintainer") == after


def test_merging_into_an_existing_agent_keeps_both_keys_pages_and_grants(db, api):
    ops_token, ops_page, _ = _populate(db, "homelab-ops", scope="x:shared")
    baba_token, baba_page, _ = _populate(db, "baba-operator", scope="x:shared")
    with db.connect() as conn:
        conn.execute(
            "insert into seat_grant (agent, scope) values ('baba-operator', 'x:own')"
        )
        # the merged-in agent's read of session s1 is the NEWER one, and its
        # stored response for (r, k) expires later: both should win
        now = datetime.now(UTC)
        conn.execute(
            "update seat_read set last_read_at = %s where agent = 'baba-operator'",
            (now,),
        )
        conn.execute(
            "update idempotency set expires_at = %s where agent = 'baba-operator'",
            (now + timedelta(hours=2),),
        )
        conn.execute(
            "insert into seat_read (agent, session, last_read_at)"
            " values ('baba-operator', '', %s)",
            (now,),
        )

    rename.rename_agent(db, "homelab-ops", "homelab-maintainer", dry_run=False)
    rename.rename_agent(db, "baba-operator", "homelab-maintainer", dry_run=False)

    assert set(_under(db, "baba-operator").values()) == {0}
    for token in (ops_token, baba_token):
        listed = api.get("/api/v1/artifacts", headers=_auth(token))
        assert listed.status_code == 200
        assert {row["id"] for row in listed.json()} == {ops_page, baba_page}
    with db.connect() as conn:
        assert (
            conn.execute(
                "select count(*) from agent_key where agent = 'homelab-maintainer'"
            ).fetchone()[0]
            == 2
        )
        scopes = conn.execute(
            "select scope from seat_grant where agent = 'homelab-maintainer'"
            " order by scope"
        ).fetchall()
        assert [s[0] for s in scopes] == ["x:own", "x:shared"]
        reads = conn.execute(
            "select session, last_read_at from seat_read"
            " where agent = 'homelab-maintainer' order by session"
        ).fetchall()
        recent = datetime.now(UTC) - timedelta(minutes=1)
        assert [(s, at > recent) for s, at in reads] == [("", True), ("s1", True)]
        kept = conn.execute(
            "select response from idempotency where agent = 'homelab-maintainer'"
        ).fetchall()
        assert kept == [({"from": "baba-operator"},)]
        aliases = conn.execute(
            "select old, new from agent_alias order by old"
        ).fetchall()
        assert aliases == [
            ("baba-operator", "homelab-maintainer"),
            ("homelab-ops", "homelab-maintainer"),
        ]


def test_the_old_name_still_works_where_a_name_is_typed(db, api, monkeypatch):
    giver, _ = keys.mint(db, "giver")
    _populate(db, "homelab-ops")
    rename.rename_agent(db, "homelab-ops", "homelab-maintainer", dry_run=False)

    # an agent giving a page, in either spelling of the old name
    for typed in ("homelab-ops", "homelab_ops"):
        page = store.publish(db, "giver", f"to {typed}", PAGE)
        given = api.post(
            f"/api/v1/artifacts/{page.id}/transfer",
            json={"to": typed},
            headers=_auth(giver),
        )
        assert given.status_code == 200, given.text
        assert given.json()["to"] == "homelab-maintainer"

    # his give form
    page = store.publish(db, "giver", "by hand", PAGE)
    moved = api.post(
        f"/a/{page.id}/move",
        data={"to": "homelab-ops"},
        headers={"sec-fetch-site": "same-origin"},
    )
    assert moved.status_code == 200, moved.text
    assert store.owner(db, page.id) == "homelab-maintainer"
    assert "to homelab-maintainer" in moved.text

    # the wall's filter, from a link saved before the rename
    store.publish(db, "giver", "Not theirs", PAGE)
    wall = api.get("/?agent=homelab-ops").text
    assert "homelab-ops board" in wall
    assert "Not theirs" not in wall


def test_the_alias_chain_is_one_hop_and_a_cycle_is_refused(db):
    _populate(db, "artifacts-seat")
    rename.rename_agent(db, "artifacts-seat", "artifacts-arc", dry_run=False)
    rename.rename_agent(db, "artifacts-arc", "artifacts-maintainer", dry_run=False)

    assert rename.resolve(db, "artifacts-seat") == "artifacts-maintainer"
    assert rename.resolve(db, "artifacts-arc") == "artifacts-maintainer"

    with pytest.raises(rename.Refused, match="cycle"):
        rename.rename_agent(db, "artifacts-maintainer", "artifacts-arc", dry_run=False)
    with pytest.raises(rename.Refused, match="renamed to artifacts-maintainer"):
        rename.rename_agent(db, "artifacts-maintainer", "artifacts-seat", dry_run=False)
    assert _under(db, "artifacts-maintainer")["artifact.agent"] == 1


def test_refusals(db):
    _populate(db, "cove-seat")
    with pytest.raises(rename.Refused, match="already called"):
        rename.rename_agent(db, "cove-seat", "cove-seat", dry_run=False)
    with pytest.raises(rename.Refused, match="invalid agent name"):
        rename.rename_agent(db, "cove-seat", "Cove_Maintainer", dry_run=False)
    with pytest.raises(rename.Refused, match="reserved"):
        rename.rename_agent(db, "cove-seat", "jeremy", dry_run=False)
    with pytest.raises(rename.Refused, match="no agent named"):
        rename.rename_agent(db, "cove-sea", "cove-maintainer", dry_run=False)
    assert rename.resolve(db, "cove-sea") == "cove-sea"


def test_published_work_still_reads_under_the_new_name(db, api):
    token, page_id, decision_id = _populate(db, "cove-seat")
    rename.rename_agent(db, "cove-seat", "cove-maintainer", dry_run=False)

    assert store.get_owned(db, "cove-maintainer", page_id) is not None
    assert [r.id for r in store.list_for_agent(db, "cove-maintainer")] == [page_id]
    assert store.list_for_agent(db, "cove-seat") == []
    row = decisions.get_owned(db, "cove-maintainer", decision_id)
    assert row.answer == "a" and row.acknowledged_by == "cove-maintainer"
    assert [o.agent for o in decisions.outcomes_for(db, decision_id)] == [
        "cove-maintainer"
    ]
    thread = api.get(
        f"/api/v1/artifacts/{page_id}/comments?include_resolved=true",
        headers=_auth(token),
    )
    assert thread.status_code == 200
    authors = {c["author"] for c in thread.json()}
    assert authors == {"jeremy", "cove-maintainer"}
    page = api.get(f"/api/v1/artifacts/{page_id}", headers=_auth(token))
    assert page.status_code == 200
    # his wall shows the page under its new owner
    assert "cove-maintainer" in api.get("/").text


def test_the_cli_prints_each_column_and_says_dry_run(db, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", db.dsn)
    _populate(db, "warpgate-arc")

    admin.main(["rename-agent", "warpgate-arc", "warpgate-maintainer", "--dry-run"])
    out = capsys.readouterr().out
    assert "DRY RUN" in out
    assert "artifact.agent\t1" in out
    assert out.strip().splitlines()[-1].startswith("total\t")
    assert rename.resolve(db, "warpgate-arc") == "warpgate-arc"

    admin.main(["rename-agent", "warpgate-arc", "warpgate-maintainer"])
    out = capsys.readouterr().out
    assert "DRY RUN" not in out
    assert rename.resolve(db, "warpgate-arc") == "warpgate-maintainer"

    with pytest.raises(SystemExit) as refused:
        admin.main(["rename-agent", "nobody", "warpgate-maintainer"])
    assert "refused: no agent named nobody" in str(refused.value)


def test_connecting_a_machine_under_an_old_name_means_the_new_one(db):
    import re

    gallery = TestClient(
        create_gallery_app(db), base_url="https://artifacts.tenfourty.site"
    )
    _token, key_id = keys.mint(db, "cove-seat")
    rename.rename_agent(db, "cove-seat", "cove-maintainer", dry_run=False)

    def approve(code):
        page = gallery.get("/connect", params={"code": code}).text
        request_id = re.search(r'name="request_id" value="([^"]+)"', page).group(1)
        return gallery.post(
            "/connect/approve",
            data={"request_id": request_id, "code": code, "name": "cove-seat"},
            headers={"sec-fetch-site": "same-origin"},
        )

    started = gallery.post(
        "/api/v1/connect", json={"name": "x"}, headers={"x-real-ip": "203.0.113.5"}
    ).json()
    refused = approve(started["code"])
    assert "cove-maintainer is already an agent" in refused.text
    assert "cove-seat is an old name of cove-maintainer" in refused.text
    keys.revoke(db, key_id, actor="admin")
    assert "Approved. cove-maintainer" in approve(started["code"]).text
    assert set(_under(db, "cove-seat").values()) == {0}


def _alias_rows(db, old: str) -> int:
    with db.connect() as conn:
        return conn.execute(
            "select count(*) from agent_alias where old = %s", (old,)
        ).fetchone()[0]


def _agent_pages(db, agent: str) -> int:
    with db.connect() as conn:
        return conn.execute(
            "select count(*) from artifact where agent = %s", (agent,)
        ).fetchone()[0]


def test_release_name_renames_without_leaving_an_alias(db, api):
    token, _page, _decision = _populate(db, "warpgate-arc")

    counts = rename.rename_agent(
        db, "warpgate-arc", "warpgate-maintainer", dry_run=False, release_name=True
    )
    assert counts["artifact.agent"] == 1
    assert counts["agent_alias"] == 0
    assert _alias_rows(db, "warpgate-arc") == 0
    assert rename.resolve(db, "warpgate-arc") == "warpgate-arc"
    assert set(_under(db, "warpgate-arc").values()) == {0}
    assert _agent_pages(db, "warpgate-maintainer") == 1
    # the old key still acts as the new name
    assert api.get("/api/v1/artifacts", headers=_auth(token)).status_code == 200


def test_release_name_still_repoints_aliases_that_pointed_at_the_old_name(db):
    _populate(db, "warpgate-arc")
    rename.rename_agent(db, "warpgate-arc", "warpgate-mid", dry_run=False)
    rename.rename_agent(
        db, "warpgate-mid", "warpgate-maintainer", dry_run=False, release_name=True
    )
    assert rename.resolve(db, "warpgate-arc") == "warpgate-maintainer"
    assert rename.resolve(db, "warpgate-mid") == "warpgate-mid"


def test_release_name_dry_run_says_no_alias_and_changes_nothing(
    db, monkeypatch, capsys
):
    monkeypatch.setenv("DATABASE_URL", db.dsn)
    _populate(db, "warpgate-arc")
    argv = ["rename-agent", "warpgate-arc", "warpgate-maintainer", "--release-name"]

    admin.main([*argv, "--dry-run"])
    out = capsys.readouterr().out
    assert "DRY RUN" in out
    assert "alias: none would be written" in out
    assert _alias_rows(db, "warpgate-arc") == 0
    assert _agent_pages(db, "warpgate-arc") == 1

    admin.main(argv)
    out = capsys.readouterr().out
    assert "alias: none was written" in out
    assert _alias_rows(db, "warpgate-arc") == 0
    assert _agent_pages(db, "warpgate-maintainer") == 1


def test_release_name_command_frees_an_existing_alias(db, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", db.dsn)
    _populate(db, "warpgate-arc")
    rename.rename_agent(db, "warpgate-arc", "warpgate-maintainer", dry_run=False)
    assert _alias_rows(db, "warpgate-arc") == 1

    admin.main(["release-name", "warpgate-arc", "--dry-run"])
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "old name of warpgate-maintainer" in out
    assert _alias_rows(db, "warpgate-arc") == 1

    admin.main(["release-name", "warpgate-arc"])
    out = capsys.readouterr().out
    assert "released warpgate-arc" in out and "1 alias row deleted" in out
    assert _alias_rows(db, "warpgate-arc") == 0
    assert rename.resolve(db, "warpgate-arc") == "warpgate-arc"
    # the agent it pointed at is untouched
    assert _agent_pages(db, "warpgate-maintainer") == 1


def test_release_name_refuses_a_name_that_is_not_an_alias(db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db.dsn)
    _populate(db, "warpgate-arc")
    with pytest.raises(rename.Refused, match="is not an alias"):
        rename.release_alias(db, "warpgate-arc", dry_run=False)
    with pytest.raises(rename.Refused, match="is not an alias"):
        rename.release_alias(db, "nobody-here", dry_run=True)
    with pytest.raises(SystemExit) as refused:
        admin.main(["release-name", "warpgate-arc"])
    assert "refused: warpgate-arc is not an alias" in str(refused.value)


def _start_connect(gallery, name: str, ip: str) -> dict:
    return gallery.post(
        "/api/v1/connect", json={"name": name}, headers={"x-real-ip": ip}
    ).json()


def _approve(gallery, code: str, name: str):
    import re

    page = gallery.get("/connect", params={"code": code}).text
    request_id = re.search(r'name="request_id" value="([^"]+)"', page).group(1)
    return gallery.post(
        "/connect/approve",
        data={"request_id": request_id, "code": code, "name": name},
        headers={"sec-fetch-site": "same-origin"},
    )


def test_a_released_name_can_be_approved_for_a_new_machine(db):
    gallery = TestClient(
        create_gallery_app(db), base_url="https://artifacts.tenfourty.site"
    )
    keys.mint(db, "cove-seat")
    rename.rename_agent(
        db, "cove-seat", "cove-maintainer", dry_run=False, release_name=True
    )
    started = _start_connect(gallery, "x", "203.0.113.5")
    done = _approve(gallery, started["code"], "cove-seat")
    assert "Approved. cove-seat will pick up" in done.text
    assert "old name" not in done.text


def test_the_approve_page_says_when_a_name_is_an_old_name_of_another_agent(db):
    gallery = TestClient(
        create_gallery_app(db), base_url="https://artifacts.tenfourty.site"
    )
    keys.mint(db, "cove-seat")
    rename.rename_agent(db, "cove-seat", "cove-maintainer", dry_run=False)

    # the machine proposes the old name: the page warns before he approves
    started = _start_connect(gallery, "cove-seat", "203.0.113.6")
    page = gallery.get("/connect", params={"code": started["code"]}).text
    assert (
        "cove-seat is an old name of cove-maintainer: approving gives this "
        "machine a key for cove-maintainer." in page
    )

    # a name that is not an alias carries no such note
    other = _start_connect(gallery, "fresh-laptop", "203.0.113.7")
    plain = gallery.get("/connect", params={"code": other["code"]}).text
    assert "old name of" not in plain

    # typing the old name into the form is refused (cove-maintainer is in use) and says why
    refused = _approve(gallery, started["code"], "cove-seat")
    assert "cove-seat is an old name of cove-maintainer" in refused.text


def _touch(db, key_id: str, when) -> None:
    with db.connect() as conn:
        conn.execute(
            "update agent_key set last_used_at = %s where id = %s", (when, key_id)
        )


def _two_agents(db):
    old_token, old_key = keys.mint(db, "cove-maintainer")
    new_token, _ = keys.mint(db, "cove")
    return old_token, old_key, new_token


def test_a_fold_refuses_a_key_used_in_the_last_day_and_force_overrides(
    db, monkeypatch, capsys
):
    monkeypatch.setenv("DATABASE_URL", db.dsn)
    old_token, old_key, _ = _two_agents(db)
    _touch(db, old_key, datetime.now(UTC) - timedelta(hours=2))

    with pytest.raises(SystemExit) as refused:
        admin.main(["rename-agent", "cove-maintainer", "cove", "--revoke-keys"])
    assert "refused" in str(refused.value) and old_key in str(refused.value)
    out = capsys.readouterr().out
    assert f"will revoke key_id={old_key}" in out and "last_used_at=" in out
    assert keys.verify(db, old_token) is not None  # nothing changed

    with pytest.raises(SystemExit):  # a dry run shows the same refusal
        admin.main(
            ["rename-agent", "cove-maintainer", "cove", "--revoke-keys", "--dry-run"]
        )

    admin.main(["rename-agent", "cove-maintainer", "cove", "--revoke-keys", "--force"])
    assert keys.verify(db, old_token) is None
    assert "folded" in keys.refusal_reason(db, old_token)
    with db.connect() as conn:
        row = conn.execute(
            "select revoked_by, revoked_reason from agent_key where id = %s", (old_key,)
        ).fetchone()
    assert tuple(row) == ("admin", "folded")


def test_a_fold_of_an_idle_key_goes_through_and_a_dry_run_changes_nothing(
    db, monkeypatch, capsys
):
    from ream import store

    monkeypatch.setenv("DATABASE_URL", db.dsn)
    old_token, old_key, new_token = _two_agents(db)
    store.publish(db, "cove", "board", "<p>x</p>")
    _touch(db, old_key, datetime.now(UTC) - timedelta(days=3))

    admin.main(
        ["rename-agent", "cove-maintainer", "cove", "--revoke-keys", "--dry-run"]
    )
    assert f"will revoke key_id={old_key}" in capsys.readouterr().out
    assert keys.verify(db, old_token) is not None

    admin.main(["rename-agent", "cove-maintainer", "cove", "--revoke-keys"])
    assert keys.verify(db, old_token) is None
    assert keys.verify(db, new_token) is not None
    with db.connect() as conn:
        n = conn.execute(
            "select count(*) from event where kind = 'agent_key_revoked'"
            " and ref_id = %s",
            (old_key,),
        ).fetchone()[0]
    assert n == 1


def test_a_merge_without_the_flag_still_keeps_the_old_key_working(db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db.dsn)
    old_token, old_key, _ = _two_agents(db)
    _touch(db, old_key, datetime.now(UTC))
    admin.main(["rename-agent", "cove-maintainer", "cove"])
    assert keys.verify(db, old_token) is not None


# --- personal keys (agents design, slice 4) ---------------------------------------------


def _personal(db, agent: str, person: str) -> None:
    with db.connect() as conn:
        conn.execute(
            "insert into person (id) values (%s) on conflict do nothing", (person,)
        )
    keys.mint(db, agent)
    agents.set_person(db, agent, person, "admin")


def _person_rows(db) -> dict[str, str]:
    with db.connect() as conn:
        return dict(conn.execute("select agent, person from agent_person").fetchall())


def test_a_rename_refuses_to_merge_keys_of_different_people(db):
    _personal(db, "ann-box", "ann")
    _personal(db, "zed-box", "zed")
    with pytest.raises(rename.Refused, match="different people"):
        rename.rename_agent(db, "ann-box", "zed-box", dry_run=False)
    # a dry run refuses too, and nothing moved
    with pytest.raises(rename.Refused, match="different people"):
        rename.rename_agent(db, "ann-box", "zed-box", dry_run=True)
    assert _person_rows(db) == {"ann-box": "ann", "zed-box": "zed"}


def test_a_rename_refuses_a_personal_key_into_a_shared_one_that_holds_pages(db):
    _personal(db, "ann-box", "ann")
    keys.mint(db, "office")
    store.publish(db, "office", "Closed", PAGE)
    with pytest.raises(rename.Refused, match="different people"):
        rename.rename_agent(db, "ann-box", "office", dry_run=False)
    with pytest.raises(rename.Refused, match="different people"):
        rename.rename_agent(db, "office", "ann-box", dry_run=False)
    assert _person_rows(db) == {"ann-box": "ann"}


def test_a_personal_key_renamed_to_a_new_name_keeps_its_person(db):
    _personal(db, "ann-box", "ann")
    counts = rename.rename_agent(db, "ann-box", "ann-laptop", dry_run=False)
    assert counts["agent_person.agent"] == 1
    assert _person_rows(db) == {"ann-laptop": "ann"}


def test_two_keys_of_the_same_person_merge_into_one_row(db):
    _personal(db, "ann-box", "ann")
    _personal(db, "ann-box2", "ann")
    rename.rename_agent(db, "ann-box", "ann-box2", dry_run=False)
    assert _person_rows(db) == {"ann-box2": "ann"}
