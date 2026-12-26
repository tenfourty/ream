"""Comments are saved at once; GitGuardian checks agents' just after
(homelab-ij8.112). Jeremy's never wait on it."""

import logging
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from ream import comments, decisions, keys, plugin_api, review, scanners, store
from ream.app import create_gallery_app
from ream.scan import Finding

PAGE = "<!doctype html><html><head><title>B</title></head><body><p>x</p></body></html>"
AWS = "AKIA" + "IOSFODNN7EXAMPLE"


@pytest.fixture()
def client(db, monkeypatch):
    monkeypatch.setenv("REAM_CONTENT_DOMAIN", "tenfourty.com")
    monkeypatch.setenv("REAM_GALLERY_ORIGIN", "https://artifacts.tenfourty.site")
    return TestClient(create_gallery_app(db=db), base_url="https://testserver")


@pytest.fixture()
def auth(db):
    token, _ = keys.mint(db, agent="seat")
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def page(db):
    return store.publish(db, "seat", "Board", PAGE)


@pytest.fixture()
def gg(monkeypatch):
    """The `gitguardian` plug-in scanner, as a fake registered as the plug-in does. Counts
    calls; `gg.result` is what it answers, and None is no opinion (it raises, as the
    plug-in's `NoOpinion` does)."""

    class Relay:
        def __init__(self):
            self.calls: list[str] = []
            self.result: list | None = []

    relay = Relay()

    def scan(body):
        relay.calls.append(body)
        if relay.result is None:
            raise RuntimeError("no opinion")
        return relay.result

    monkeypatch.setattr(scanners, "_SCANNERS", [])
    monkeypatch.setattr(plugin_api, "_failures", {})
    scanners.register("house", "gitguardian", scan, "skip", 20.0)
    return relay


def _post(client, auth, page, body, **extra):
    return client.post(
        f"/api/v1/artifacts/{page.id}/comments",
        json={"body": body, **extra},
        headers=auth,
    )


def _events(db, kind):
    with db.connect() as conn:
        return conn.execute(
            "select agent, summary, ref_id, note from event where kind = %s", (kind,)
        ).fetchall()


def test_his_comment_never_waits_on_ggshield(client, db, page, gg):
    got = client.post(
        f"/c/{page.id}",
        data={"body": "fine"},
        headers={"Sec-Fetch-Site": "same-origin"},
        follow_redirects=False,
    )
    assert got.status_code == 303
    assert gg.calls == []
    refused = client.post(
        f"/c/{page.id}",
        data={"body": f"key {AWS}"},
        headers={"Sec-Fetch-Site": "same-origin"},
        follow_redirects=False,
    )
    assert refused.status_code != 303
    assert [r.body for r in comments.list_for_artifact(db, page.id)] == ["fine"]
    assert gg.calls == []


def test_an_agent_comment_is_saved_then_scanned(client, auth, page, gg):
    got = _post(client, auth, page, "hello there")
    assert got.status_code == 201
    assert gg.calls == ["hello there\n"]


def test_a_finding_withdraws_it_and_tells_the_agent(client, db, auth, page, gg, caplog):
    gg.result = [Finding(shape="ggshield_slack_bot_token", line=1)]
    caplog.set_level(logging.WARNING)
    got = _post(
        client,
        auth,
        page,
        "the token is hunter2",
        anchor={"kind": "range", "path": "p", "start": 0, "end": 1},
        quote="x",
    )
    assert got.status_code == 201
    cid = got.json()["id"]
    assert comments.list_for_artifact(db, page.id) == []
    assert comments.list_for_agent(db, "seat") == []
    assert comments.across_pages(db) == []
    assert comments.marks_for_page(db, page.id) == []
    assert (
        client.get(f"/api/v1/artifacts/{page.id}/comments", headers=auth).json() == []
    )
    rows = _events(db, "comment_withdrawn")
    assert rows == [
        (
            "seat",
            (
                "Your comment was withdrawn: it looked like a "
                "ggshield_slack_bot_token. Nothing of it was kept visible."
            ),
            cid,
            "",
        )
    ]
    with db.connect() as conn:
        stored = conn.execute(
            "select body, quote, withdrawn_kind from comment where id = %s", (cid,)
        ).fetchone()
    assert stored == ("", "", "ggshield_slack_bot_token")
    assert f"comment withdrawn: agent=seat artifact={page.id} comment={cid}" in (
        caplog.text
    )
    assert "hunter2" not in caplog.text


def test_a_scanner_with_no_opinion_keeps_it_and_logs(
    client, db, auth, page, gg, caplog
):
    gg.result = None
    caplog.set_level(logging.WARNING)
    assert _post(client, auth, page, "still here").status_code == 201
    assert [r.body for r in comments.list_for_artifact(db, page.id)] == ["still here"]
    assert "scanner gitguardian failed (skip)" in caplog.text
    assert "no opinion" not in caplog.text  # the type is logged, never the message
    assert _events(db, "comment_withdrawn") == []


def test_a_withdrawn_root_hides_its_replies_without_breaking(
    client, db, auth, page, gg
):
    root = comments.add(
        db, artifact_id=page.id, author_kind="agent", author="seat", body="root"
    )
    reply = comments.add(
        db,
        artifact_id=page.id,
        author_kind="human",
        author="jeremy",
        body="a reply",
        thread_root=root.id,
    )
    assert comments.withdraw(db, root.id, kind="ggshield_x") is True
    assert comments.withdraw(db, root.id, kind="ggshield_x") is False
    assert comments.withdraw(db, "nope", kind="ggshield_x") is False
    assert comments.list_for_artifact(db, page.id) == []
    assert comments.list_for_agent(db, "seat") == []
    assert comments.across_pages(db) == []
    for r in (root, reply):
        with pytest.raises(store.NotFound):
            comments.resolve(db, r.id, by="jeremy", agent=None)
    with pytest.raises(comments.NoSuchThread):
        comments.add(
            db,
            artifact_id=page.id,
            author_kind="human",
            author="jeremy",
            body="late",
            thread_root=root.id,
        )
    row = decisions.ask_review(db, agent="seat", artifact_id=page.id, mode="held")
    decisions.answer(db, row.id, letter="c", by="jeremy")
    message, view = review.render(db, row.id, agent="seat")
    assert "a reply" not in message + str(view)


def test_publish_still_waits_for_the_second_opinion(db, gg):
    store.publish(db, "seat", "Board", PAGE)
    assert len(gg.calls) == 1


# --- durable scanning ---------------------------------------------------------


def _age(db, cid, seconds=120):
    with db.connect() as conn:
        conn.execute(
            "update comment set created_at = %s where id = %s",
            (datetime.now(UTC) - timedelta(seconds=seconds), cid),
        )


def _stamped(db, cid):
    with db.connect() as conn:
        return conn.execute(
            "select gg_scanned_at is not null from comment where id = %s", (cid,)
        ).fetchone()[0]


def _agent_comment(db, page, body="hello", **kw):
    return comments.add(
        db,
        artifact_id=page.id,
        author_kind="agent",
        author="seat",
        body=body,
        **kw,
    )


def test_the_sweep_scans_an_old_unscanned_agent_comment_and_stamps_it(db, page, gg):
    row = _agent_comment(db, page)
    _age(db, row.id)
    assert comments.sweep_unscanned(db) == 1
    assert gg.calls == ["hello\n"]
    assert _stamped(db, row.id)
    assert comments.sweep_unscanned(db) == 0


def test_the_sweep_skips_what_it_should(db, page, gg):
    human = comments.add(
        db, artifact_id=page.id, author_kind="human", author="jeremy", body="h"
    )
    gone = _agent_comment(db, page, "gone")
    done = _agent_comment(db, page, "done")
    new = _agent_comment(db, page, "new")
    comments.withdraw(db, gone.id, kind="ggshield_x")
    with db.connect() as conn:
        conn.execute(
            "update comment set gg_scanned_at = %s where id = %s",
            (datetime.now(UTC), done.id),
        )
    for r in (human, gone, done):
        _age(db, r.id)
    assert comments.sweep_unscanned(db) == 0
    assert gg.calls == []
    assert not _stamped(db, new.id)


def test_no_opinion_leaves_it_unstamped_for_the_next_pass(db, page, gg):
    row = _agent_comment(db, page)
    _age(db, row.id)
    gg.result = None
    comments.sweep_unscanned(db)
    assert not _stamped(db, row.id)
    gg.result = []
    assert comments.sweep_unscanned(db) == 1
    assert _stamped(db, row.id)


def test_a_finding_in_the_quote_withdraws_it(db, page, gg):
    row = _agent_comment(
        db,
        page,
        "fine",
        anchor={"kind": "range", "path": "p", "start": 0, "end": 1},
        quote="secretish",
    )
    gg.result = [Finding(shape="ggshield_x", line=2)]
    comments.second_scan(db, row.id)
    assert gg.calls == ["fine\nsecretish"]
    assert comments.list_for_artifact(db, page.id) == []


def test_withdrawing_a_root_blanks_its_text_in_thread_resolved_events(db, page, gg):
    root = _agent_comment(db, page, "the secret body")
    comments.resolve(db, root.id, by="jeremy", agent=None)
    comments.withdraw(db, root.id, kind="ggshield_x")
    rows = _events(db, "thread_resolved")
    assert len(rows) == 1
    assert "secret body" not in rows[0][1] + (rows[0][3] or "")


def test_release_says_nothing_of_replies_under_a_withdrawn_root(db, page):
    from ream import holds

    root = _agent_comment(db, page, "root")
    decisions.ask_review(db, agent="seat", artifact_id=page.id, mode="held")
    comments.add(
        db,
        artifact_id=page.id,
        author_kind="human",
        author="jeremy",
        body="held reply",
        thread_root=root.id,
    )
    comments.withdraw(db, root.id, kind="ggshield_x")
    with db.connect() as conn, conn.transaction():
        holds.release(conn, page.id, "jeremy", emit=True, emissions=[])
    assert _events(db, "comment_added") == []


@pytest.mark.postgres_only  # reads information_schema
def test_a_fresh_agent_comment_is_unscanned_and_migrating_again_keeps_it_so(db, page):
    row = _agent_comment(db, page)
    assert not _stamped(db, row.id)
    db.migrate()
    assert not _stamped(db, row.id)
    with db.connect() as conn:
        default = conn.execute(
            "select column_default from information_schema.columns"
            " where table_name = 'comment' and column_name = 'gg_scanned_at'"
        ).fetchone()[0]
    assert default is None


def test_a_pass_stops_after_two_unavailable_answers_in_a_row(db, page, gg):
    for i in range(3):
        _age(db, _agent_comment(db, page, f"c{i}").id)
    gg.result = None
    assert comments.sweep_unscanned(db) == 0
    assert len(gg.calls) == 2


def test_a_withdrawal_waits_for_an_in_flight_reply(db, page, gg, monkeypatch):
    import threading

    from ream import events

    root = _agent_comment(db, page, "root")
    inside, go = threading.Event(), threading.Event()
    real = events.append

    def slow(*a, **kw):
        # Inside the reply's transaction, after its insert, before its commit.
        inside.set()
        assert go.wait(10)
        return real(*a, **kw)

    monkeypatch.setattr(events, "append", slow)
    out = {}

    def reply():
        out["reply"] = comments.add(
            db,
            artifact_id=page.id,
            author_kind="human",
            author="jeremy",
            body="r",
            thread_root=root.id,
        )

    t = threading.Thread(target=reply)
    t.start()
    assert inside.wait(10)
    w = threading.Thread(
        target=lambda: out.update(w=comments.withdraw(db, root.id, kind="ggshield_x"))
    )
    w.start()
    w.join(0.7)
    assert w.is_alive(), "the withdrawal must wait for the reply's transaction"
    go.set()
    t.join(10)
    w.join(10)
    assert out["w"] is True and out["reply"].thread_root == root.id


def test_a_withdrawal_leaves_migrate_working_and_blanks_reply_quotes(db, page, gg):
    hidden_quote = "AKIA-ish-quote-hidden_quote"
    root = _agent_comment(
        db,
        page,
        "root",
        anchor={"kind": "range", "path": "p", "start": 0, "end": 1},
        quote=hidden_quote,
    )
    comments.add(
        db,
        artifact_id=page.id,
        author_kind="human",
        author="jeremy",
        body="reply",
        thread_root=root.id,
    )
    comments.withdraw(db, root.id, kind="ggshield_x")
    db.migrate()  # what every pod start runs, with a comment_withdrawn row present
    with db.connect() as conn:
        held = conn.execute(
            "select count(*) from comment where quote = %s", (hidden_quote,)
        ).fetchone()[0]
    assert held == 0


def test_a_comment_it_never_answers_for_does_not_block_a_newer_one(
    db, page, monkeypatch
):
    old = _agent_comment(db, page, "old")
    new = _agent_comment(db, page, "new")
    _age(db, old.id, 300)
    _age(db, new.id, 200)
    seen = []

    def scan(body):
        seen.append(body.split("\n")[0])
        if body.startswith("old"):
            raise RuntimeError("no opinion")
        return []

    monkeypatch.setattr(scanners, "_SCANNERS", [])
    scanners.register("house", "gitguardian", scan)
    comments.sweep_unscanned(db)
    comments.sweep_unscanned(db)
    assert _stamped(db, new.id) and not _stamped(db, old.id)


def _body_state(db, cid):
    with db.connect() as conn:
        return conn.execute(
            "select body, withdrawn_at is not null, withdrawn_kind from comment"
            " where id = %s",
            (cid,),
        ).fetchone()


def _toy(monkeypatch, fn, on_error="skip"):
    monkeypatch.setattr(scanners, "_SCANNERS", [])
    scanners.register("toy", "toy", fn, on_error)


def _boom(text):
    raise RuntimeError("leaky detail")


def test_a_plugin_scanner_finding_withdraws_the_comment(db, page, monkeypatch):
    _toy(monkeypatch, lambda text: [Finding(shape="toy_x", line=1)])
    row = _agent_comment(db, page, "fine")
    assert comments.second_scan(db, row.id) == "withdrawn"
    assert comments.list_for_artifact(db, page.id) == []
    assert _body_state(db, row.id) == ("", True, "toy_x")


def test_a_failing_block_scanner_leaves_the_comment_intact_and_unscanned(
    db, page, monkeypatch, caplog
):
    _toy(monkeypatch, _boom, "block")
    row = _agent_comment(db, page, "fine")
    assert comments.second_scan(db, row.id) == "unavailable"
    # hidden reversibly: not listed, nothing blanked, still unscanned
    assert _body_state(db, row.id) == ("fine", True, "scan_blocked")
    assert comments.list_for_artifact(db, page.id) == []
    assert not _stamped(db, row.id)
    assert "leaky detail" not in caplog.text
    # the sweeper retries once the scanner works again, and the comment returns
    _age(db, row.id)
    scanners._SCANNERS[:] = []
    scanners.register("toy", "toy", lambda text: [])
    assert comments.sweep_unscanned(db) == 1
    assert _stamped(db, row.id)
    assert _body_state(db, row.id) == ("fine", False, None)
    assert [c.id for c in comments.list_for_artifact(db, page.id)] == [row.id]


def test_a_hidden_pending_comment_is_still_withdrawn_by_a_finding(
    db, page, monkeypatch
):
    _toy(monkeypatch, _boom, "block")
    row = _agent_comment(db, page, "fine")
    comments.second_scan(db, row.id)
    scanners._SCANNERS[:] = []
    scanners.register(
        "house", "gitguardian", lambda text: [Finding(shape="ggshield_x", line=1)]
    )
    assert comments.second_scan(db, row.id) == "withdrawn"
    assert _body_state(db, row.id) == ("", True, "ggshield_x")


def test_a_clean_plugin_answer_counts_as_scanned_when_no_gitguardian_is_registered(
    db, page, monkeypatch
):
    _toy(monkeypatch, lambda text: [])
    row = _agent_comment(db, page, "fine")
    assert comments.second_scan(db, row.id) == "scanned"
    assert _stamped(db, row.id)


def test_a_clean_plugin_answer_is_not_enough_when_gitguardian_is_down(db, page, gg):
    gg.result = None  # registered, but it gives no opinion
    scanners.register("toy", "toy", lambda text: [])
    row = _agent_comment(db, page, "fine")
    assert comments.second_scan(db, row.id) == "unavailable"
    assert not _stamped(db, row.id)
    assert [c.id for c in comments.list_for_artifact(db, page.id)] == [row.id]


def test_a_skipped_plugin_scanner_is_no_answer_when_no_gitguardian_is_registered(
    db, page, monkeypatch
):
    _toy(monkeypatch, _boom, "skip")
    row = _agent_comment(db, page, "fine")
    assert comments.second_scan(db, row.id) == "unavailable"
    assert not _stamped(db, row.id)
    assert _body_state(db, row.id) == ("fine", False, None)


def _event_count(db):
    with db.connect() as conn:
        return conn.execute("select count(*) from event").fetchone()[0]


def test_a_hold_emits_no_event(db, page, monkeypatch):
    _toy(monkeypatch, _boom, "block")
    row = _agent_comment(db, page, "fine")
    before = _event_count(db)
    assert comments.second_scan(db, row.id) == "unavailable"
    assert _body_state(db, row.id) == ("fine", True, "scan_blocked")
    assert _event_count(db) == before


def test_a_late_failing_scan_does_not_hide_a_comment_already_scanned(
    db, page, monkeypatch
):
    _toy(monkeypatch, lambda text: [])
    row = _agent_comment(db, page, "fine")
    assert comments.second_scan(db, row.id) == "scanned"
    assert _stamped(db, row.id)
    _toy(monkeypatch, _boom, "block")
    assert comments.second_scan(db, row.id) == "unavailable"
    assert _body_state(db, row.id) == ("fine", False, None)


def test_a_hold_nothing_can_clear_is_lifted(db, page, monkeypatch):
    _toy(monkeypatch, _boom, "block")
    row = _agent_comment(db, page, "fine")
    comments.second_scan(db, row.id)
    assert _body_state(db, row.id) == ("fine", True, "scan_blocked")
    scanners._SCANNERS[:] = []  # the blocking plug-in is gone, and no scanner is left
    assert comments.second_scan(db, row.id) == "unavailable"
    assert _body_state(db, row.id) == ("fine", False, None)
    assert not _stamped(db, row.id)


def _sweeper_threads():
    return [
        t for t in threading.enumerate() if t.name == "comment-sweep" and t.is_alive()
    ]


@pytest.fixture()
def passes(monkeypatch):
    """The sweeper's passes, stubbed: `passes.ran` is set by each one."""
    ran = threading.Event()

    def fake(db, *, limit=200):
        ran.set()
        return 0

    monkeypatch.setattr(comments, "sweep_unscanned", fake)
    fake.ran = ran
    return fake


def test_the_sweeper_stops_and_leaves_no_thread(db, passes):
    thread = comments.start_sweeper(db)
    assert passes.ran.wait(5)
    comments.stop_sweeper()
    assert not thread.is_alive()
    assert _sweeper_threads() == []


def test_stopping_a_sweeper_never_started_does_nothing(db):
    comments.stop_sweeper()
    comments.stop_sweeper()
    assert _sweeper_threads() == []


def test_stop_wakes_a_sweeper_waiting_between_passes(db, passes, monkeypatch):
    monkeypatch.setattr(comments, "SWEEP_EVERY_SECONDS", 600)
    thread = comments.start_sweeper(db)
    assert passes.ran.wait(5)  # now it waits out the interval
    time.sleep(0.05)
    began = time.monotonic()
    comments.stop_sweeper(timeout=5.0)
    assert time.monotonic() - began < 2
    assert not thread.is_alive()


def test_a_second_start_returns_the_running_sweeper(db, passes):
    first = comments.start_sweeper(db)
    assert comments.start_sweeper(db) is first
    assert _sweeper_threads() == [first]
    comments.stop_sweeper()
    second = comments.start_sweeper(db)
    assert second is not first
    comments.stop_sweeper()
    assert _sweeper_threads() == []


def test_a_pass_that_fails_does_not_end_the_sweeper(db, monkeypatch):
    monkeypatch.setattr(comments, "SWEEP_EVERY_SECONDS", 0.01)
    calls = []

    def boom(db, *, limit=200):
        calls.append(1)
        raise RuntimeError("down")

    monkeypatch.setattr(comments, "sweep_unscanned", boom)
    comments.start_sweeper(db)
    deadline = time.monotonic() + 5
    while len(calls) < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    comments.stop_sweeper()
    assert len(calls) >= 3
