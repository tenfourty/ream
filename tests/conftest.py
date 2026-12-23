"""A real Postgres for every test, one database per xdist worker.

`uv run pytest -q -n auto` runs the suite in parallel; plain `uv run pytest -q`
still runs it serially (the worker id is then "master"). Each worker gets
its own database, `artifacts_test_<worker_id>`, built once per session. Between
tests the `db` fixture empties every table instead of rebuilding the schema:
DELETE with every sequence restarted (~10 ms; one TRUNCATE, ~25 ms, without
superuser) instead of ~105 ms, and the result is the same: every table empty,
every owned sequence restarted.

A test that changes the schema itself (drops a column, drops the schema, calls
`reset()`) must request `fresh_schema`, which rebuilds the schema after it and
re-reads the table list, so the next test on that worker gets the real schema.
Any other test that changes the schema's column or table count fails with a
message saying so, and the schema is rebuilt behind it.

The throwaway server belongs to the xdist controller (or the only process,
when serial), never to a worker, so a worker killed mid-run cannot orphan it.
Servers orphaned by a killed controller are reaped at the next start.

REAM_TEST_DB=sqlite runs the same suite on SQLite instead (the SQLite
switch, slice 5): each worker gets its own database file, no server is
started, and a test marked `postgres_only` (it reads Postgres's catalogue or
its own SQL is Postgres's) is skipped. CI runs the suite both ways.
"""

import contextlib
import ipaddress
import json
import os
import re
import shutil
import signal
import socket
import sys
import tempfile
import threading
import time
import uuid
import warnings
from collections import OrderedDict
from dataclasses import fields
from pathlib import Path
from typing import ClassVar
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import pgserver
import psutil
import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from ream import db as _dbmod
from ream import events
from ream.db import Database

_REAL_WAIT_FOR_AGENT = events.wait_for_agent
SQLITE = os.environ.get("REAM_TEST_DB") == "sqlite"
# Every SQLite database a test makes is a throwaway file, so no commit waits on
# an fsync -- the same trade the Postgres pass makes (_no_durability, measured
# 29 Sep 2026). With FULL, a lease test on CI's throttled runner saw single
# commits take over 6 s (runcove-5t3oj.20.10). The service keeps FULL.
if SQLITE:
    _dbmod.SQLITE_SYNCHRONOUS = "off"
# No nightly backup-and-purge thread in a test that builds the real app.
os.environ["REAM_MAINTENANCE"] = "off"
# Our deployment's owner, as its manifest sets them (core-and-plugins design 3.2): the suite
# stores and reads "jeremy". A test of another owner uses `settings.override(...)`.
os.environ["REAM_OWNER_ID"] = "jeremy"
os.environ["REAM_OWNER_NAME"] = "Jeremy"
os.environ["REAM_OWNER_PRONOUN"] = "he"
# ...and its origins and proxy header, as the manifest sets them (design 3.3, slice 2): the
# service has no house default for any of them. A test of another deployment, or of a fresh
# install, uses `settings.override(...)` or monkeypatch.
os.environ["REAM_GALLERY_ORIGIN"] = "https://artifacts.tenfourty.site"
os.environ["REAM_CONTENT_DOMAIN"] = "tenfourty.com"
os.environ["REAM_TRUSTED_IP_HEADER"] = "X-Real-IP"
# ...and its served-text settings (design 3.4, slice 3).
os.environ["REAM_FOOTER"] = "Published from BABA through the homelab artifacts service."
os.environ["REAM_HOST_LABEL"] = "BABA"
os.environ["REAM_PROXY_NOTES_FILE"] = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "fixtures", "house_proxy_notes.txt"
)


# --- no test reaches a real host ----------------------------------------------------------
#
# One test once called the live service on every CI run, and passed: the code it drove logs a
# failed call and carries on. So the whole suite, collection included, may connect only to
# this machine (loopback and unix sockets).
#
# An audit hook, because Python raises these events inside the socket module itself: urllib,
# http.client, httpx, asyncio and uvicorn all pass here, and a test that patches
# `socket.getaddrinfo` or `socket.socket.connect` cannot switch it off.
#
# NOT covered: what does its networking outside this Python. libpq (psycopg) connects in C, so
# the database of PG_TEST_DSN needs only its name let through below. A child process has no
# hook: the ones the tests start are node on local scripts, git on local repositories, uv with
# --no-index, a headless browser, renderd, and our own Python on fixed code; several run with
# `-I` or an environment of their own, so there is no one place to install it in them all.


class RealHostRefused(RuntimeError):
    """Not an OSError on purpose: code that handles "the network is down" must not handle this."""


_REFUSED: list[str] = []  # what the guard refused, for `_refuse_real_hosts` to report


def _is_this_machine(host: str | None) -> bool:
    if host in (None, "", "localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return False
    return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback


def _is_ip_address(host: str | None) -> bool:
    try:
        ipaddress.ip_address((host or "").split("%")[0])
    except ValueError:
        return False
    return True


def _database_hosts() -> set[str]:
    """The host names in PG_TEST_DSN: psycopg looks them up in Python, then libpq connects."""
    dsn = os.environ.get("PG_TEST_DSN")
    return set(str(conninfo_to_dict(dsn).get("host", "")).split(",")) if dsn else set()


_DATABASE_HOSTS = _database_hosts()


def _network_guard(event: str, args: tuple) -> None:
    if not event.startswith("socket."):
        return
    if event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        sock, address = args
        if sock.family not in (socket.AF_INET, socket.AF_INET6) or address is None:
            return
        host, what = address[0], "connection"
    elif event in ("socket.getaddrinfo", "socket.gethostbyname"):
        host, what = args[0], "name lookup"
    elif event == "socket.gethostbyaddr":
        host, what = args[0], "reverse lookup"
    elif event == "socket.getnameinfo":
        host, what = args[0][0], "reverse lookup"
    else:
        return
    if isinstance(host, (bytes, bytearray)):
        host = host.decode("ascii", "replace")
    # Looking up a numeric address sends nothing; connecting to it is refused.
    if what == "name lookup" and (_is_ip_address(host) or host in _DATABASE_HOSTS):
        return
    if _is_this_machine(host):
        return
    message = (
        f"a test tried to reach a real host: {what} for {host!r} refused, nothing was sent"
        f" ({os.environ.get('PYTEST_CURRENT_TEST', 'outside any test')},"
        f" thread {threading.current_thread().name}). Use the `live` server, a loopback"
        " address, or a stub."
    )
    _REFUSED.append(message)
    raise RealHostRefused(message)


sys.addaudithook(_network_guard)


def fail_if_refused(refused: list[str]) -> None:
    if refused:
        pytest.fail("\n".join(refused), pytrace=False)


@pytest.fixture()
def real_hosts_refused() -> list[str]:
    """What the guard has refused in this test. Only the guard's own tests empty it."""
    return _REFUSED


@pytest.fixture(autouse=True)
def _refuse_real_hosts():
    """Fail a test that tried, even when the code under test swallowed the refusal. The first
    autouse fixture here, so it reports after the others have stopped their servers."""
    yield
    refused = list(_REFUSED)
    _REFUSED.clear()
    fail_if_refused(refused)


def _share_fastapi_type_adapters() -> None:
    """Build each FastAPI parameter validator once per process, not once per app.

    Almost every test builds its own app, and building one is ~0.13 s of CPU:
    FastAPI makes a fresh pydantic `TypeAdapter` for every parameter of every
    route (~200 per app), although the same `str`/`int`/`Query(...)` shapes
    recur in every build. Sharing an adapter across equal fields halves the
    build and takes about a minute of CPU off a full run. An adapter is a pure
    function of what is keyed here -- the annotation, its metadata, the field's
    attributes and the config, exactly what `ModelField.__post_init__` reads --
    so a shared one validates identically. Bounded, because models defined
    inside a router are new classes on every build and never hit.

    Tests only; the service builds its one app once and gains nothing. If
    FastAPI's internals move, this quietly stands down and tests are just
    slower."""
    try:
        from fastapi._compat import v2
        from pydantic.fields import FieldInfo
    except ImportError:
        return
    if not (hasattr(v2, "asdict") and hasattr(v2.ModelField, "__post_init__")):
        warnings.warn(
            "fastapi internals moved: TypeAdapter sharing is off", stacklevel=1
        )
        return
    # Checked against this FastAPI only: the cache key below is what 0.141's
    # __post_init__ READS, and a new version could read more. Stand down on any
    # other version until someone re-checks it (final review, 29 Sep 2026).
    import fastapi

    if fastapi.__version__ != "0.141.1":
        warnings.warn(
            f"fastapi {fastapi.__version__} is not the checked 0.141.1:"
            " TypeAdapter sharing is off",
            stacklevel=1,
        )
        return
    build = v2.ModelField.__post_init__
    # Share only while building a field sets exactly one attribute, the
    # adapter. A FastAPI that starts setting more would have them silently
    # skipped on a cache hit, so stand down (loudly) instead.
    probe = v2.ModelField(field_info=FieldInfo(annotation=int), name="probe")
    set_by_build = set(vars(probe)) - {f.name for f in fields(v2.ModelField)}
    if set_by_build != {"_type_adapter"}:
        warnings.warn(
            f"fastapi's ModelField now sets {sorted(set_by_build)}:"
            " TypeAdapter sharing is off",
            stacklevel=1,
        )
        return
    cache: OrderedDict = OrderedDict()

    def frozen(value):
        try:
            hash(value)
            return value
        except TypeError:
            return ("unhashable", type(value), repr(value))

    def post_init(self) -> None:
        parts = v2.asdict(self.field_info)
        try:
            key = (
                parts["annotation"],
                tuple(frozen(m) for m in parts["metadata"]),
                tuple(sorted((k, frozen(v)) for k, v in parts["attributes"].items())),
                repr(self.config),
            )
            hash(key)
        except TypeError:
            build(self)
            return
        adapter = cache.get(key)
        if adapter is None:
            build(self)
            cache[key] = self._type_adapter
            if len(cache) > 2048:
                cache.popitem(last=False)
        else:
            cache.move_to_end(key)
            self._type_adapter = adapter

    v2.ModelField.__post_init__ = post_init


_share_fastapi_type_adapters()


class _TestsDatabase:
    """What a reused app's routes hold instead of a `Database`: the one
    the CURRENT test asked for its app with, looked up on every use. So a test
    that patches its own `db` (`monkeypatch.setattr(db, "connect", ...)`) still
    reaches the app, exactly as it would with an app built for it."""

    def __init__(self, target: Database) -> None:
        self.target = target

    def __getattr__(self, name: str):
        return getattr(self.target, name)


def _route_paths(app) -> set:
    if not hasattr(
        app, "router"
    ):  # `create_app`'s host dispatcher: no routes of its own
        return set()
    # A mounted router is one entry with no path of its own: name it by its object.
    return {getattr(r, "path", None) or f"<router {id(r)}>" for r in app.router.routes}


class _ReusedApps:
    """One app per worker and database from each of `create_gallery_app(db)`
    and `create_app(db)`, handed to one test at a time.

    Building a gallery app is ~40 ms of CPU on an idle box and `create_app`
    (gallery, API and content apps behind the host router) ~75 ms, and FastAPI
    builds each route's state a second time on an app's first request. Almost
    every API test builds one, so measured 30 Sep 2026 that was about a fifth
    of the whole suite's CPU.

    What a build makes that could carry anything from one test to the next is
    exactly two things -- read out of both factories and the routers they
    mount: the failed-key limiter (`create_app` makes one and shares it between
    its gallery and API faces), which is re-initialised to a new one's state
    on every hand-out, and the `db` the routes close over, which is
    `_TestsDatabase` pointed at the asking test's `db`. Everything else a build
    makes is constants and route definitions; module-level state is shared by
    every app either way.

    Only the plain calls are reused: a real `Database`, and for the gallery app
    no limiter of the caller's own. A test asking a factory for a second app
    gets a freshly built one, so two apps in one test are never the same
    object. `REAM_TEST_FRESH_APPS=1` turns reuse off entirely, to rule it
    out when a test misbehaves."""

    real_gallery = None
    real_app = None
    entries: ClassVar[dict] = {}
    handed: ClassVar[set] = set()
    routes: ClassVar[dict] = {}  # key -> the route paths the app had when built

    @classmethod
    def install(cls) -> None:
        if os.environ.get("REAM_TEST_FRESH_APPS") == "1":
            return
        from ream import app as app_module

        cls.real_gallery = app_module.create_gallery_app
        cls.real_app = app_module.create_app
        app_module.create_gallery_app = cls.create_gallery_app
        app_module.create_app = cls.create_app

    @classmethod
    def _hand_out(cls, key, db, build):
        """The app for `key`, built once by `build(held_db)` -> (app, limiters),
        pointed at `db` and with every limiter it holds as good as new."""
        from ream import ratelimit

        entry = cls.entries.get(key)
        if entry is None:
            held = _TestsDatabase(db)
            entry = cls.entries[key] = (*build(held), held)
            cls.routes[key] = _route_paths(entry[0])
        app, limiters, held = entry
        assert limiters, "a reused app must have its limiter to reset"
        held.target = db
        # A dependency override a test put on it (`dependency_overrides[people.current]`, a
        # person other than the owner) would otherwise be every later test's too: the
        # owner's wall acting as someone else (runcove-5t3oj.56, CI run 160206). `create_app`'s
        # app is the host router (a plain ASGI callable), which has none of its own.
        overrides = getattr(app, "dependency_overrides", None)
        if overrides is not None:
            overrides.clear()
        for limiter in limiters:
            # A new limiter's state, whatever subclass recorded it.
            ratelimit.FailedAuthLimiter.__init__(limiter)
        cls.handed.add(key)
        return app

    @classmethod
    def check_routes_unchanged(cls) -> None:
        """A reused app is every later test's app: a test that adds a route to one
        (`@app.get(...)`) leaks it into them. Such a test builds its own app (a
        `limiter=` of its own makes the factory build afresh)."""
        for key in cls.handed:
            added = _route_paths(cls.entries[key][0]) - cls.routes[key]
            assert not added, (
                f"a test added routes {sorted(added)} to a reused app, which every later "
                "test on this worker would then see: build its own app (pass "
                "limiter=ratelimit.FailedAuthLimiter())"
            )

    @classmethod
    def create_gallery_app(cls, db=None, limiter=None):
        key = ("gallery", getattr(db, "dsn", None))
        if limiter is not None or type(db) is not Database or key in cls.handed:
            return cls.real_gallery(db, limiter)
        from ream import ratelimit

        def build(held):
            fresh = ratelimit.FailedAuthLimiter()
            return cls.real_gallery(held, fresh), [fresh]

        return cls._hand_out(key, db, build)

    @classmethod
    def create_app(cls, db, *args, **kwargs):
        key = ("app", getattr(db, "dsn", None))
        # An app with a partner endpoint is its own build, never a shared one.
        if args or kwargs or type(db) is not Database or key in cls.handed:
            return cls.real_app(db, *args, **kwargs)
        from ream import ratelimit

        def build(held):
            # `create_app` makes its limiter itself; note it as it is made.
            made = []
            real = ratelimit.FailedAuthLimiter

            class Noted(real):
                def __init__(self, *args, **kwargs):
                    super().__init__(*args, **kwargs)
                    made.append(self)

            ratelimit.FailedAuthLimiter = Noted
            try:
                app = cls.real_app(held)
            finally:
                ratelimit.FailedAuthLimiter = real
            return app, made

        return cls._hand_out(key, db, build)


_ReusedApps.install()


@pytest.fixture(autouse=True)
def _apps_hand_out_afresh():
    """A reused app goes to at most one caller per test."""
    _ReusedApps.handed.clear()
    yield
    try:
        _ReusedApps.check_routes_unchanged()
    finally:
        _ReusedApps.handed.clear()


# How the controller hands its server to the xdist workers it spawns.
_URI_ENV = "REAM_TEST_PG_URI"
_PGDATA_PREFIX = "artifacts-pgtest-"


def _with_dbname(dsn: str, dbname: str) -> str:
    """The same server, another database. Keeps URI DSNs as URIs, because
    `Database` appends `?connect_timeout=` to anything without one. A `dbname`
    in the query string would override the path, so it is dropped."""
    if "://" in dsn:
        parts = urlsplit(dsn)
        query = [(k, v) for k, v in parse_qsl(parts.query) if k != "dbname"]
        return urlunsplit(
            parts._replace(
                path=f"/{dbname}", query=urlencode(query, safe="/", quote_via=quote)
            )
        )
    return make_conninfo(dsn, dbname=dbname, connect_timeout="5")


def _stop_postmaster(pgdata: Path) -> bool:
    """Stop the server running in `pgdata`, by the pid in its postmaster.pid,
    and only if that pid really is a postgres for this directory. True when
    nothing is left running there, False when it declined to touch a process
    it could not prove was that server -- the caller then keeps the directory."""
    try:
        pid = int((pgdata / "postmaster.pid").read_text().splitlines()[0])
    except (OSError, ValueError, IndexError):
        return True  # no pid file: no server there
    try:
        proc = psutil.Process(pid)
        if "postgres" not in proc.name() or str(pgdata) not in proc.cmdline():
            return False
        proc.send_signal(signal.SIGINT)  # postgres: fast shutdown
        proc.wait(timeout=10)
    except psutil.NoSuchProcess:
        return True
    except psutil.TimeoutExpired:
        proc.kill()
    except (OSError, psutil.Error):
        return False
    return True


def _reap_orphans() -> None:
    """Stop and remove every throwaway test server whose clients are all dead:
    a run killed with SIGKILL never reached its own cleanup. pgserver lists its
    client pids in .handle_pids.json and never prunes a dead one."""
    for pgdata in Path(tempfile.gettempdir()).glob(f"{_PGDATA_PREFIX}*"):
        try:
            pids = json.loads((pgdata / ".handle_pids.json").read_text())
        except FileNotFoundError:
            # No client ever registered: a start-up in progress, or one that
            # died before registering. Leave a young one alone.
            try:
                if time.time() - pgdata.stat().st_mtime < 300:
                    continue
            except OSError:
                continue
            pids = []
        except (OSError, ValueError):
            continue
        if any(psutil.pid_exists(pid) for pid in pids):
            continue
        if _stop_postmaster(pgdata):
            shutil.rmtree(pgdata, ignore_errors=True)


def _no_durability(uri: str) -> None:
    """The throwaway server need not survive a crash: every write it takes is
    thrown away at the end of the run. Turning off the flushes that make a
    commit durable changes nothing a test can observe -- locks, isolation and
    the rows themselves are the same -- and stops every commit, TRUNCATE and
    CREATE DATABASE from waiting on an fsync. All three settings take effect
    on a reload. Only for the server this run starts, or a PG_TEST_DSN the
    environment has declared a throwaway (see `_declared_throwaway`)."""
    with psycopg.connect(uri, autocommit=True) as conn:
        for setting in ("fsync", "synchronous_commit", "full_page_writes"):
            conn.execute(
                sql.SQL("alter system set {} = off").format(sql.Identifier(setting))
            )
        conn.execute("select pg_reload_conf()")


class _Server:
    """The throwaway pgserver, owned by exactly one process: the xdist
    controller (or the only process, when serial). Workers never hold it, so
    a worker that crashes cannot leave it running.

    One shared server, not one per worker: pgserver serialises start-up behind
    one machine-wide lock, so eight servers start one after another (~1.5 s
    each) and cost eight ~59 MB data directories in a RAM-backed /tmp. One
    server plus a CREATE DATABASE per worker (~0.06 s) costs one start-up."""

    server = None
    pgdata: Path | None = None

    @classmethod
    def ensure(cls) -> str:
        if cls.server is None:
            _reap_orphans()
            cls.pgdata = Path(tempfile.gettempdir()) / (
                f"{_PGDATA_PREFIX}{uuid.uuid4().hex}"
            )
            cls.pgdata.mkdir()
            # cleanup_mode="delete" (not the default "stop"): "stop" leaves the
            # ~59 MB pgdata directory behind. /tmp here is RAM-backed, and 116
            # leftover directories once filled it to its quota, failing later
            # suites at initdb with "Disk quota exceeded".
            cls.server = pgserver.get_server(cls.pgdata, cleanup_mode="delete")
            _no_durability(cls.server.get_uri())
        return cls.server.get_uri()

    @classmethod
    def stop(cls) -> None:
        if cls.server is None:
            return
        cls.server.cleanup()
        # Belt and braces, in case cleanup ever stops short of both.
        _stop_postmaster(cls.pgdata)
        shutil.rmtree(cls.pgdata, ignore_errors=True)
        cls.server = None


def _is_worker(config) -> bool:
    return hasattr(config, "workerinput")


def _declared_throwaway(env) -> str | None:
    """PG_TEST_DSN, but only when the environment also declares that server a
    throwaway (REAM_TEST_PG_THROWAWAY=1, which CI's own service container
    sets). A developer's PG_TEST_DSN may point at a database that matters, so
    durability is never touched on the DSN alone."""
    uri = env.get("PG_TEST_DSN")
    if uri and env.get("REAM_TEST_PG_THROWAWAY") == "1":
        return uri
    return None


def pytest_sessionstart(session) -> None:
    """CI sets REAM_REQUIRE_BROWSER=1: a run with no headless browser is then
    a failure, not a pile of skips. The browser tests (comments panel, hover cards,
    thumbnails) skip when `thumbs.available()` is false, and for a long time CI had
    no browser, so they passed only on a maintainer's machine (runcove-5t3oj.81).
    Checked once, in the controller, before any test patches `thumbs.available`."""
    if os.environ.get("REAM_REQUIRE_BROWSER") != "1" or _is_worker(session.config):
        return
    from ream import thumbs

    if not thumbs.available():
        pytest.exit(
            "REAM_REQUIRE_BROWSER=1 but there is no headless browser "
            f"(REAM_BROWSER={os.environ.get('REAM_BROWSER')!r}, "
            "else chrome-headless-shell/chromium on PATH): the browser tests would "
            "skip, and in CI a skip is a failure",
            returncode=1,
        )


def pytest_configure(config) -> None:
    """Under -n the controller starts the server before it spawns workers,
    and they inherit its address. Serially it starts on first use instead.

    CI's service Postgres gets the same no-durability settings as the local
    throwaway one when it is declared a throwaway: measured 29 Sep 2026, the
    database-heavy stretches of the suite ran ~7x slower on the forge runner
    than the rest, with every commit waiting on a flush on a throttled host."""
    throwaway = None if _is_worker(config) else _declared_throwaway(os.environ)
    if throwaway:
        try:
            _no_durability(throwaway)
        except psycopg.Error as exc:  # not a superuser: run durable, just slower
            warnings.warn(f"could not relax durability: {exc}", stacklevel=1)
    parallel = config.getoption("dist", "no") != "no"
    if SQLITE or _is_worker(config) or not parallel or os.environ.get("PG_TEST_DSN"):
        return
    if config.getoption("collectonly") or config.getoption("help"):
        return
    os.environ[_URI_ENV] = _Server.ensure()


def _skip_scaling_under_xdist(config, items) -> None:
    """A test marked `scaling` compares two timings, which mean nothing while other
    workers load the machine: under xdist it skips, saying where it runs (CI's serial
    `scaling tests` step, or `pytest -n0 -m scaling`)."""
    if not hasattr(config, "workerinput"):  # set only in an xdist worker
        return
    skip = pytest.mark.skip(reason="timings: runs serially (-n0 -m scaling)")
    for item in items:
        if "scaling" in item.keywords:
            item.add_marker(skip)


# Seconds in the serial `scaling` step (`REAM_TEST_SHARD_BY=time`), for the balanced split below.
# From runs 141459 (a loaded runner) and 140754 (a quiet one), 9 Dec 2026, which each listed their 30 slowest
# tests per shard: ITEM_SECONDS is every test either run listed, at the smaller of its two timings (the
# difference is mostly the runner's load: the loaded run's first shard took 851 s against 430 s quiet, with
# the same tests). FILE_SECONDS is what each file takes in all: its listed tests plus the unlisted ones at
# what the quiet run's remainder gave them (about 1-2 s each). A test not listed takes an even share of what
# its file has left (its FILE_SECONDS minus its listed tests, at least MIN_ITEM_SECONDS each); a file missing
# from FILE_SECONDS shares DEFAULT_FILE_SECONDS the same way. A key of `None` is a test with no parameter.
# Rough on purpose: only the order and the rough ratios matter.
# Refresh both from a newer log when the split drifts.
FILE_SECONDS = {
    "tests/test_htmlbound.py": 835,
    "tests/test_csp_scan.py": 119,
    "tests/test_sections.py": 57,
    "tests/test_traps.py": 56,
    "tests/test_render_findings.py": 41,
    "tests/test_parse_budget.py": 18,
    "tests/test_embedded_fonts.py": 10,
    "tests/test_scan.py": 2,
}
DEFAULT_FILE_SECONDS = 60
MIN_ITEM_SECONDS = 0.5

# Each test function's listed parameters: {nodeid without its [param]: {param: seconds}}.
_ITEM_TABLE = {
    "tests/test_htmlbound.py::test_the_time_of_every_other_long_match_grows_with_the_page": {
        "BoundedParser-<<< flood": 29.91,
        "BoundedParser-& before each tag": 24.83,
        "scan.scan-textarea, &a flood": 23.33,
        "scan.scan-title, </titl flood": 19.01,
        "scan.scan-&a flood": 15.23,
        "scan.scan-unclosed <?": 13.0,
        "scan.scan-& before each tag": 12.64,
        "scan.scan-&#x and hex digits": 10.86,
        "text._Visible-& before each tag": 10.83,
        "scan.scan-& flood": 9.64,
        "scan.scan-<! flood": 9.48,
        "scan.scan-textarea, &amp; flood": 9.22,
        "scan.scan-<!- flood": 9.01,
        "scan.scan-comments opened over and over": 8.72,
        "scan.scan-<? flood": 8.56,
        "scan.scan--- > flood in a comment": 8.53,
        'scan.scan-<a x=" flood': 8.4,
        "scan.scan-<![ flood": 8.34,
        "scan.scan-CDATA of ] only": 8.34,
        "text._Visible-textarea, &a flood": 7.94,
        "scan.scan-CDATA closed over and over": 7.85,
        "scan.scan-textarea, & and a long name": 7.76,
        "scan.scan-plaintext, then x": 7.68,
        "scan.scan-<!x flood": 7.66,
        "scan.scan-unclosed CDATA": 7.66,
        "BoundedParser-&a flood": 7.41,
        "scan.scan-& with spaces": 7.19,
        "scan.scan-textarea, &# flood": 7.17,
        "scan.scan---!- flood in a comment": 7.13,
        "scan.scan-long end tag name, no >": 7.0,
        "scan.scan---! flood in a comment": 6.97,
        "scan.scan-script, <!-- flood": 6.94,
        "scan.scan-</ x flood": 6.89,
        "scan.scan-textarea, &#x flood": 6.88,
        "BoundedParser-textarea, &a flood": 6.87,
        "scan.scan-unclosed comment": 6.82,
        "BoundedParser-&amp; flood": 6.79,
        "scan.scan-comment of dashes": 6.75,
        "BoundedParser-textarea, &amp; flood": 6.63,
        "scan.scan-long tag name, no >": 6.55,
        "scan.scan-&amp; flood": 6.49,
        "scan.scan-plaintext, then &": 6.49,
        "scan.scan-textarea, & flood": 6.49,
        "text._Visible-&a flood": 6.47,
        "scan.scan-unclosed <!x": 6.42,
        "text._Visible-textarea, &amp; flood": 6.38,
        "BoundedParser-<![endif]> flood": 6.35,
        "text._Visible-many tags with long names": 6.17,
        "scan.scan-<!--> flood": 6.12,
        "BoundedParser-<!--> flood": 5.95,
        "scan.scan-<<< flood": 5.86,
        "scan.scan-textarea, </textare flood": 5.82,
        "scan.scan-one & and a long name": 5.78,
        "text._Visible-&amp; flood": 5.77,
        "scan.scan-<?x ? flood": 5.76,
        "scan.scan-doctypes opened over and over": 5.72,
        "BoundedParser-many tags with long names": 5.43,
        'scan.scan-<a x=" unclosed': 5.41,
        "scan.scan-plaintext, then its end tag": 5.37,
        'scan.scan-<a x=" long value, then >': 5.32,
        "scan.scan-script, </script x flood": 5.26,
        "text._Visible-<![endif]> flood": 5.21,
        "scan.scan-<a x=' unclosed": 5.18,
        "scan.scan-many tags with long names": 5.15,
        "scan.scan-long tag name": 5.04,
        "text._Visible-<<< flood": 5.04,
        "text._Visible-<!--> flood": 5.0,
        "scan.scan-long end tag name": 4.92,
        "scan.scan-<![if unclosed": 4.76,
        "BoundedParser-CDATA closed over and over": 4.75,
        "scan.scan-<a< flood": 4.74,
        "scan.scan-unclosed doctype": 4.74,
        "scan.scan-&#x flood": 4.61,
        "scan.scan-plaintext, then <a": 4.59,
        "scan.scan-script, </scrip flood": 4.59,
        "scan.scan-long tag name with a quote": 4.55,
        "text._Visible-CDATA closed over and over": 4.52,
        "scan.scan-style, </styl flood": 4.5,
        "scan.scan-unclosed </ x": 4.5,
        "scan.scan-style, </style x flood": 4.46,
        "scan.scan-textarea, &#x and hex digits": 4.45,
    },
    "tests/test_csp_scan.py::test_the_scaling_check_fails_the_old_patterns_on_the_pages_they_were_slow_on": {
        "unclosed links (was slow)": 15.14,
        "an import of one long word (was slow)": 13.2,
        "unclosed scripts (was slow)": 12.22,
        "imports (was slow)": 10.57,
    },
    "tests/test_sections.py::test_a_start_tag_of_sixty_thousand_attributes_is_stopped_at_the_time_limit": {
        "check_target": 12.02,
        "slots": 10.72,
        "verify": 10.47,
    },
    "tests/test_traps.py::test_eight_times_the_page_costs_about_eight_times_the_time": {
        "a link to the gallery, then other links": 10.44,
        "links to the gallery with a target": 7.69,
        "comments": 7.39,
        "links to the gallery with no target": 5.14,
    },
    "tests/test_csp_scan.py::test_eight_times_the_page_costs_about_eight_times_the_time": {
        "abrupt comments": 8.82,
        "comments": 8.19,
        "forms with data-artifact-form": 4.92,
    },
    "tests/test_sections.py::test_the_errors_one_step_queues_are_drained_under_the_clock": {
        None: 5.81,
    },
    "tests/test_render_findings.py::test_eight_times_the_page_costs_about_eight_times_the_time": {
        "loads_live_data-unclosed script tags": 4.9,
    },
}
ITEM_SECONDS = {
    (fn if param is None else f"{fn}[{param}]"): seconds
    for fn, params in _ITEM_TABLE.items()
    for param, seconds in params.items()
}


def _weights(
    nodeids: list[str], files: dict[str, float], known: dict[str, float]
) -> dict[str, float]:
    """Each distinct id's seconds: its `known` entry, else an even share of what its file has
    left (the file's `files` seconds, `DEFAULT_FILE_SECONDS` when missing, minus its known
    ones; at least `MIN_ITEM_SECONDS`). Depends on the set of ids, never their order."""
    by_file: dict[str, list[str]] = {}
    for n in set(nodeids):
        by_file.setdefault(n.split("::", 1)[0], []).append(n)
    weight = {}
    for f, ids in by_file.items():
        rest = [n for n in ids if n not in known]
        weight.update({n: known[n] for n in ids if n in known})
        if rest:
            left = files.get(f, DEFAULT_FILE_SECONDS) - sum(
                known[n] for n in ids if n in known
            )
            weight.update(dict.fromkeys(rest, max(left / len(rest), MIN_ITEM_SECONDS)))
    return weight


def shard_of(
    nodeids: list[str],
    index: int,
    count: int,
    by: str = "item",
    seconds: dict[str, float] | None = None,
    known: dict[str, float] | None = None,
) -> list[bool]:
    """Which of `nodeids` shard `index` of `count` (1-based) runs; the shards partition them.

    `by="item"`: ids sorted, every `count`-th one, so the members of one parametrized
    family spread over the shards. `by="time"`: for tests that cost very different seconds
    (the `scaling` step, run serially), each test dealt out longest first to the shard with
    the least seconds so far, ties by id (`_weights`; `seconds` is the file table, default
    `FILE_SECONDS`, `known` the test table, default `ITEM_SECONDS`).
    Deterministic and independent of collection order, so every xdist worker keeps the same
    items."""
    if count < 1 or not 1 <= index <= count:
        raise ValueError(f"shard {index}/{count} is not a shard")
    if by == "time":
        weight = _weights(
            nodeids,
            FILE_SECONDS if seconds is None else seconds,
            ITEM_SECONDS if known is None else known,
        )
        load = [0.0] * count
        mine = set()
        for n in sorted(weight, key=lambda n: (-weight[n], n)):
            k = load.index(min(load))
            load[k] += weight[n]
            if k == index - 1:
                mine.add(n)
        return [n in mine for n in nodeids]
    if by != "item":
        raise ValueError(f"REAM_TEST_SHARD_BY is 'item' or 'time', not {by!r}")
    rank = {n: k for k, n in enumerate(sorted(set(nodeids)))}
    return [rank[n] % count == index - 1 for n in nodeids]


def _select_shard(config, items) -> None:
    """CI splits one suite over several jobs (runcove-5t3oj.208): `REAM_TEST_SHARD=i/n`
    keeps shard i of n (env, not an option, so xdist workers and any rootdir read it the
    same); `REAM_TEST_SHARD_BY=time` balances the seconds. Unset: nothing changes. The summary line
    says which shard ran, so a log shows the split."""
    spec = os.environ.get("REAM_TEST_SHARD", "")
    if not spec:
        return
    index, _, count = spec.partition("/")
    # REAM_TEST_SHARD_MARK=scaling: rank only the tests with that mark (the step that
    # runs `-m scaling` keeps no others), so its few files spread over the shards.
    mark = os.environ.get("REAM_TEST_SHARD_MARK", "")
    pool = [i for i in items if not mark or mark in i.keywords]
    kept = {
        i.nodeid
        for i, k in zip(
            pool,
            shard_of(
                [i.nodeid for i in pool],
                int(index),
                int(count),
                os.environ.get("REAM_TEST_SHARD_BY", "item"),
            ),
            strict=True,
        )
        if k
    }
    pooled = {i.nodeid for i in pool}
    keep = [i.nodeid in kept or i.nodeid not in pooled for i in items]
    gone = [i for i, k in zip(items, keep, strict=True) if not k]
    if gone:
        config.hook.pytest_deselected(items=gone)
    items[:] = [i for i, k in zip(items, keep, strict=True) if k]


def pytest_report_header(config) -> str | None:
    spec = os.environ.get("REAM_TEST_SHARD", "")
    return (
        f"shard: {spec} by {os.environ.get('REAM_TEST_SHARD_BY', 'item')}"
        if spec
        else None
    )


def pytest_xdist_auto_num_workers(config) -> int | None:
    """`-n auto` means one worker per CPU the process may run on, not one per
    physical core (xdist's default, with psutil installed). Most of a test's
    time here is spent waiting -- on Postgres, on a live server thread, on a
    subprocess -- so a second worker per core fills the gaps: measured on the management machine
    (4 cores, 8 threads) 30 Sep 2026, 8 workers averaged 43 s over three runs
    where 4 averaged 48 s, alternated under the same load. `--maxprocesses`
    still caps it (CI passes 5), and
    PYTEST_XDIST_AUTO_NUM_WORKERS still overrides it, as it does in xdist."""
    env = os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS")
    if env:
        return None  # xdist's own hook reads it
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:  # not Linux
        return None


def pytest_collection_modifyitems(config, items) -> None:
    """Under xdist, start each worker on one of the `slow` tests.

    The worksteal scheduler (pyproject's addopts) hands each worker one
    contiguous run of the collection, and idle workers steal from the others'
    tails. So a slow test is placed at the head of a worker's run, where it
    starts at once and overlaps the rest, instead of wherever its file sorts
    -- one that happens to start in the last seconds becomes the run's tail
    on its own. Serially, and in every test's own terms, nothing changes: the
    same tests, the same fixtures; only the order across files. Every worker
    computes the same order, as xdist requires. Tests marked `scaling` skip there
    first (`_skip_scaling_under_xdist`). A CI shard (`REAM_TEST_SHARD`) is cut first."""
    _select_shard(config, items)
    _skip_scaling_under_xdist(config, items)
    workers = getattr(config, "workerinput", {}).get("workercount")
    if not workers or workers < 2:
        return
    slow = [item for item in items if item.get_closest_marker("slow")]
    if not slow:
        return
    rest = [item for item in items if not item.get_closest_marker("slow")]
    segment = max(len(items) // workers, 1)
    ordered = list(rest)
    # Insert from the back so earlier insertion points do not shift.
    placed = [
        (n % workers * segment + n // workers, item) for n, item in enumerate(slow)
    ]
    for at, item in sorted(placed, key=lambda p: p[0], reverse=True):
        ordered.insert(min(at, len(ordered)), item)
    items[:] = ordered


def pytest_unconfigure(config) -> None:
    if not _is_worker(config):
        _Server.stop()
        os.environ.pop(_URI_ENV, None)


@pytest.fixture(autouse=True)
def _patient_changes_view(monkeypatch):
    """The changes view waits 2 s for its worker in production; tests that
    expect a marked-up result wait 15 s, so a loaded CI box cannot flip them.
    Tests about the timeout itself pass their own short `timeout`."""
    from ream import pagediff

    monkeypatch.setattr(pagediff, "TIMEOUT_SECONDS", 15.0)
    # The matcher's own budget (1.5 s in production) too: on a starved box
    # (6 Oct 2026, five workers on one CPU) it ran out and a speed test saw
    # the page come back unmarked. Workers are separate processes and keep
    # the production value.
    monkeypatch.setattr(pagediff, "MAX_MATCH_SECONDS", 15.0)


@pytest.fixture(autouse=True)
def _no_background_thumbnails(request, monkeypatch):
    """The service in a test has no renderer, as it has none in CI.

    With a headless browser on the machine (REAM_BROWSER), every publish
    through the app started a real Chromium in the background, and every
    `artifacts-publish` then waited up to 10 s for that render to report:
    measured 30 Sep 2026, the largest single cost of a local run (a ~1 s wait
    on each of hundreds of publishes, and the CPU of every browser). No test
    outside the thumbnail files asserts anything about those renders, and CI,
    with no browser, never ran them. So `thumbs.available()` says no and the
    background render is a no-op, unless the test is marked
    `background_thumbnails` (the thumbnail files are, module wide). A test
    that wants a renderer still says so itself, as the preview tests do, by
    setting `thumbs.available`. Also keeps a render thread from writing into
    the database after its test has ended.

    Collection-time checks (`skipif(not thumbs.available())` in the browser
    tests) run before this and still see the real browser."""
    if request.node.get_closest_marker("background_thumbnails"):
        return
    from ream import thumbs

    def not_in_this_test(db, artifact_id: str, version_n: int, html: str) -> None:
        return None

    monkeypatch.setattr(thumbs, "available", lambda: False)
    monkeypatch.setattr(thumbs, "render_in_background", not_in_this_test)
    # Nor the changed-parts round (a thread that would write after its test ended): the route
    # computes it on first ask, and the tests of the module call `partchanges.record` themselves.
    from ream import partchanges

    monkeypatch.setattr(partchanges, "in_background", lambda db, artifact_id, n: None)


@pytest.fixture(autouse=True)
def _no_inherited_office(monkeypatch, tmp_path):
    """`artifacts-decide wait` takes its office from REAM_SESSION and keeps
    what it has shown under XDG_STATE_HOME. Neither may leak in from the shell
    running the suite: a maintainer's own label would filter every wait test,
    and its state file would hold answers back. A test that wants either sets it."""
    for name in ("REAM_SESSION", "ARTIFACTS_SESSION"):
        monkeypatch.delenv(name, raising=False)
    # Nor the agent tool's own markers, from which the CLIs build a default
    # label (runcove-5t3oj.25): a suite run inside Claude Code would label
    # every "unlabelled" request.
    for name in ("CLAUDE_CODE_SESSION_ID", "QD_OFFICE", "REAM_SEAT", "ARTIFACTS_SEAT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))


@pytest.fixture(autouse=True)
def _prompt_event_looks(monkeypatch):
    """A held wait looks for new events every half second in production, so a
    test that waits on one idled up to 0.5 s per wake. Tests look every 20 ms;
    a test that needs a particular interval still sets its own."""
    monkeypatch.setattr(events, "_LOOK_EVERY", 0.02)


@pytest.fixture()
def brief_holds(monkeypatch):
    """Cap every held `/events` read the server makes at 0.2 s.

    The CLI waiters ask the server to hold for whole seconds (at least one),
    so a test that expects "nothing before the timeout" used to sit through
    one or more full seconds of an empty hold. With the server's side capped,
    a short timeout (`wait --timeout 0.1s`, `wait --review --timeout 1.1s`)
    still runs the client's real loop -- look, listen once, give up at the
    deadline -- in about a quarter of a second."""
    real = events.wait_for_agent

    def brief(db, agent, *, seconds, **kwargs):
        return real(db, agent, seconds=min(seconds, 0.2), **kwargs)

    monkeypatch.setattr(events, "wait_for_agent", brief)


class _Listener:
    """What `on_first_listen` (or `on_listen`) armed: the thread that acts, and
    how many held requests the waiter made (counted across every action armed
    in the same test)."""

    def __init__(self, thread: threading.Thread, counts: list[int]) -> None:
        self.thread = thread
        self._counts = counts

    @property
    def held(self) -> int:
        return self._counts[0]

    def woke_the_first_hold(self) -> None:
        """Join the action and assert the waiter made exactly ONE held request:
        the action woke that hold early. A hold that never wakes early would
        run to its deadline, and the answer would only be found by a second
        request -- which is exactly what this refuses."""
        self.thread.join(10)
        assert not self.thread.is_alive(), "the action never finished"
        assert self.held == 1, f"{self.held} held requests: the first did not wake"


@pytest.fixture()
def on_listen(monkeypatch):
    """`arm(n, action)`: run `action` in a thread the moment an `artifacts-decide`
    waiter asks the server to HOLD for the n-th time -- i.e. once it is
    listening again -- instead of after a guessed sleep. Call it once per
    action; each call returns a `_Listener` whose `held` counts every held
    request the waiter made.

    Refuses to arm under `brief_holds`: with the server's hold capped, a hold
    that never wakes early still "passes", because the next request finds the
    event."""
    from ream import decide

    real = decide._request
    counts = [0]
    actions: dict[int, _Listener] = {}

    def listening(method, url, *args, **kwargs):
        if "&wait=" in url:
            counts[0] += 1
            armed = actions.get(counts[0])
            if armed is not None:
                armed.thread.start()
        return real(method, url, *args, **kwargs)

    def arm(n, action):
        assert events.wait_for_agent is _REAL_WAIT_FOR_AGENT, (
            "a wake test must not use brief_holds: capped holds hide a hold"
            " that never wakes"
        )
        assert n not in actions, f"hold {n} is armed already"

        def go():
            time.sleep(0.05)  # let the held request reach the server first
            action()

        listener = actions[n] = _Listener(
            threading.Thread(target=go, daemon=True), counts
        )
        monkeypatch.setattr(decide, "_request", listening)
        return listener

    return arm


@pytest.fixture()
def on_first_listen(on_listen):
    """`arm(action)`: `on_listen`'s `arm(1, action)` -- run `action` the moment
    the waiter first asks the server to HOLD. Call `woke_the_first_hold()` on
    the returned `_Listener` after the waiter returns."""
    return lambda action: on_listen(1, action)


@pytest.fixture()
def first_look(monkeypatch):
    """Set once a held wait has made its first look and found nothing, i.e.
    it has settled into waiting. Waiting on this instead of a fixed sleep
    means the test proceeds the moment the condition is true, under any load."""
    real = events.list_for_agent
    looked = threading.Event()

    def look(*args, **kwargs):
        rows = real(*args, **kwargs)
        if not rows:
            looked.set()
        return rows

    monkeypatch.setattr(events, "list_for_agent", look)
    return looked


@pytest.fixture(scope="session")
def _pg_server() -> str:
    """PG_TEST_DSN (CI's one service), else the controller's throwaway server."""
    if SQLITE:
        return ""
    return os.environ.get("PG_TEST_DSN") or os.environ.get(_URI_ENV) or _Server.ensure()


def _worker_id() -> str:
    """xdist's worker id ("gw0", ...), or "master" when serial or without xdist."""
    worker = os.environ.get("PYTEST_XDIST_WORKER", "master")
    assert re.fullmatch(r"\w+", worker), worker
    return worker


@pytest.fixture(scope="session")
def dsn(_pg_server: str) -> str:
    """This worker's own database, created fresh (dropped first if a crashed run
    left it behind) and dropped again at the end of the session."""
    name = f"artifacts_test_{_worker_id()}"
    if SQLITE:
        folder = tempfile.mkdtemp(prefix=f"{name}-")
        try:
            yield f"sqlite:///{folder}/{name}.db"
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        return
    drop = sql.SQL("drop database if exists {} with (force)").format(
        sql.Identifier(name)
    )
    with psycopg.connect(_pg_server, autocommit=True) as conn:
        conn.execute(drop)
        conn.execute(sql.SQL("create database {}").format(sql.Identifier(name)))
    try:
        yield _with_dbname(_pg_server, name)
    finally:
        with psycopg.connect(_pg_server, autocommit=True) as conn:
            conn.execute(drop)


class _Schema:
    """The worker's schema, built once, and the list of tables `empty` clears."""

    def __init__(self, dsn: str) -> None:
        self.database = Database(dsn)
        self.tables: list[str] = []
        self._conn: psycopg.Connection | None = None
        self.rebuild()

    @contextlib.contextmanager
    def _held(self):
        """The fixture's own connection, opened once per worker and reused by
        `empty` and `fingerprint` before and after every test. A new connection
        is a new Postgres backend, ~7 ms on this machine (measured 30 Sep
        2026), and these two opened one each per test. Autocommit, and nothing
        is prepared (`prepare_threshold=None`), so a schema rebuilt under it
        cannot leave it holding a stale plan. A connection a test broke (by
        terminating backends, say) is replaced, never reused."""
        conn = self._conn
        if conn is None or conn.closed or conn.broken:
            conn = self._conn = psycopg.connect(
                self.database.dsn, autocommit=True, prepare_threshold=None
            )
            # A connection a previous test leaked with a lock held would block
            # `empty` forever; fail loudly instead.
            conn.execute("set lock_timeout = '10s'")
        try:
            yield conn
        except psycopg.OperationalError:
            conn.close()
            self._conn = None
            raise

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def rebuild(self) -> None:
        self.database.reset()
        with self.database.connect() as conn:
            rows = conn.execute(
                "select tablename from pg_tables where schemaname = current_schema()"
                " order by tablename"
            ).fetchall()
            self.sequences = [
                row[0]
                for row in conn.execute(
                    "select sequencename from pg_sequences"
                    " where schemaname = current_schema() order by sequencename"
                ).fetchall()
            ]
            (self.superuser,) = conn.execute(
                "select rolsuper from pg_roles where rolname = current_user"
            ).fetchone()
        self.tables = [row[0] for row in rows]
        assert self.tables, "the schema built no tables"
        self.built = self.fingerprint()

    def fingerprint(self) -> tuple[int, int]:
        """Cheap evidence the schema is still the one built: its column and
        table counts. Catches a test that altered the schema without asking
        for `fresh_schema`, before it poisons the next test on this worker."""
        with self._held() as conn:
            # pg_catalog rather than information_schema.columns: the same
            # counts for tables, in ~0.7 ms instead of ~2.4 ms per test.
            return conn.execute(
                "select count(*) filter (where a.attnum > 0), count(distinct c.oid)"
                " from pg_class c join pg_attribute a"
                "   on a.attrelid = c.oid and not a.attisdropped"
                " where c.relnamespace = current_schema()::regnamespace"
                "   and c.relkind in ('r', 'p')"
            ).fetchone()

    def empty(self) -> None:
        """Every table empty, every sequence restarted.

        DELETE rather than TRUNCATE when it can: on tables holding a test's
        handful of rows, TRUNCATE's new files per table cost ~25 ms a test and
        DELETE ~9 ms (measured 29 Sep 2026). Foreign-key triggers are switched
        off for the one transaction (`session_replication_role`, superuser
        only), which is safe because every table is emptied in it. Without
        superuser it falls back to TRUNCATE, which gives the same result."""
        if self.superuser:
            statements = (
                [sql.SQL("set local session_replication_role = replica")]
                + [
                    sql.SQL("delete from {}").format(sql.Identifier(t))
                    for t in self.tables
                ]
                + [
                    sql.SQL("alter sequence {} restart").format(sql.Identifier(q))
                    for q in self.sequences
                ]
            )
        else:
            statements = [
                sql.SQL("truncate {} restart identity cascade").format(
                    sql.SQL(", ").join(sql.Identifier(t) for t in self.tables)
                )
            ]
        with self._held() as conn, conn.transaction():
            conn.execute(sql.SQL("; ").join(statements))


class _SqliteSchema:
    """`_Schema`'s contract on SQLite: build once, empty between tests (every
    table, and the AUTOINCREMENT counters), and a fingerprint of column and
    table counts."""

    def __init__(self, dsn: str) -> None:
        self.database = Database(dsn)
        self.rebuild()

    def close(self) -> None:
        return None

    def rebuild(self) -> None:
        self.database.reset()
        self.database.migrate()
        with self.database.connect() as conn:
            self.tables = [
                row[0]
                for row in conn.execute(
                    "select name from sqlite_master where type = 'table'"
                    " and name not like 'sqlite_%' order by name"
                ).fetchall()
            ]
        assert self.tables, "the schema built no tables"
        self.built = self.fingerprint()

    def fingerprint(self) -> tuple[int, int]:
        with self.database.connect() as conn:
            tables = [
                row[0]
                for row in conn.execute(
                    "select name from sqlite_master where type = 'table'"
                    " and name not like 'sqlite_%'"
                ).fetchall()
            ]
            columns = sum(
                len(conn.execute(f'pragma table_info("{t}")').fetchall())
                for t in tables
            )
        return columns, len(tables)

    def empty(self) -> None:
        with self.database.connect() as conn:
            conn.execute("pragma foreign_keys = off")
            with conn.transaction():
                for table in self.tables:
                    conn.execute(f'delete from "{table}"')  # noqa: S608 -- table names from sqlite_master
                conn.execute("delete from sqlite_sequence")


@pytest.fixture(scope="session")
def _schema(dsn: str):
    schema = _SqliteSchema(dsn) if SQLITE else _Schema(dsn)
    try:
        yield schema
    finally:
        schema.close()  # before `dsn` drops the database under it


@pytest.fixture()
def fresh_schema(_schema: _Schema):
    """For a test that alters the schema: rebuild it afterwards, so the next
    test on this worker is not poisoned by what this one changed."""
    yield
    _schema.rebuild()


@pytest.fixture(autouse=True)
def _plugin_loader_env(request, monkeypatch):
    """A test marked `plugin_loader` fakes entry points and expects the loader to read
    them, so it runs with REAM_PLUGINS unset even in the core-bare CI job, where the
    variable is `none` for the rest of the suite."""
    if request.node.get_closest_marker("plugin_loader"):
        monkeypatch.delenv("REAM_PLUGINS", raising=False)
        monkeypatch.delenv("ARTIFACTS_PLUGINS", raising=False)


@pytest.fixture(autouse=True)
def _unbound_shared_state():
    """`serve.app_from_env` binds the shared breaker state and failure counts to its
    database, and starts the core outbox sender on it; no test may inherit that (or
    leave its own) binding, sender or comment sweeper. A sender left running polls this worker's
    database and delivers the next test's rows behind its back (runcove-5t3oj.127:
    a row asserted untouched was marked delivered between two lines), so every
    test starts and ends with none, whoever started it."""
    from ream import comments, sinks

    def no_sender() -> None:
        sinks.stop()  # also unbinds and stops the failure-count writer
        comments.stop_sweeper()
        alive = [
            t
            for t in threading.enumerate()
            if t.name == "outbox-sender" and t.is_alive()
        ]
        assert not alive, f"an outbox sender did not stop: {alive}"
        swept = [
            t
            for t in threading.enumerate()
            if t.name == "comment-sweep" and t.is_alive()
        ]
        assert not swept, f"a comment sweeper did not stop: {swept}"

    no_sender()
    yield
    no_sender()


# The kinds a doorbell plug-in rings for (the house one's `ALERTNAMES`). Core carries no
# doorbell since step 9d; what it owes one is the after-commit event with these fields.
DOORBELL_KINDS = (
    "decision_answered",
    "comment_added",
    "thread_resolved",
    "thread_reopened",
    "question_asked",
)


def ring_fields(event) -> dict:
    """What an after-commit doorbell sink reads off one event, as the house plug-in does:
    the journal row's seq as `event_id`, and `nudge_note` (when the producer set it) as the
    note in place of the journal row's."""
    data = event.data
    return {
        "kind": event.kind,
        "artifact_id": event.artifact_id,
        "title": data.get("title", ""),
        "agent": event.agent,
        "summary": event.summary,
        "event_id": event.id or "",
        "note": data.get("nudge_note", event.note),
        "letter": data.get("letter"),
        "recommended": data.get("recommended"),
    }


@pytest.fixture()
def ring_sink(monkeypatch):
    """Install an after-commit sink for DOORBELL_KINDS, beside core's own, that calls
    `fn(**ring_fields(event))`; removed after the test."""
    from ream import sinks

    def install(fn) -> None:
        sinks.registered()  # core's own sinks first, so the swap below is undone cleanly
        monkeypatch.setitem(
            sinks._sinks,
            "test-doorbell",
            sinks.Sink(
                "test-doorbell",
                DOORBELL_KINDS,
                deliver=lambda event: fn(**ring_fields(event)),
                delivery="after_commit",
            ),
        )

    return install


@pytest.fixture()
def rings(ring_sink):
    """The rings a doorbell sink was handed, each `ring_fields` of one event, in order."""
    seen: list[dict] = []
    ring_sink(lambda **kw: seen.append(kw))
    return seen


@pytest.fixture(autouse=True)
def _postgres_only(request):
    """A test marked `postgres_only` is skipped on SQLite."""
    if SQLITE and request.node.get_closest_marker("postgres_only"):
        pytest.skip("Postgres only")


@pytest.fixture()
def db(_schema: _Schema, dsn: str, request):
    _schema.empty()  # every table empty, every sequence restarted
    database = Database(dsn)
    # A started service has recorded its owner (`owner.check`), and the SQL rule for a question
    # with no `addressed_to` (`agents.owner_sql`) reads that record. A test of a database no
    # service has started (test_owner.py) clears it first.
    with database.connect() as conn:
        conn.execute(
            "insert into service_meta (key, value) values ('owner_id', 'jeremy')"
        )
    yield database
    database.close()  # its reused SQLite connections, not left to the collector
    if "fresh_schema" in request.fixturenames:
        return  # it rebuilds anyway
    now = _schema.fingerprint()
    if now != _schema.built:
        _schema.rebuild()  # so the tests after it are not poisoned
        pytest.fail(
            f"{request.node.nodeid} changed the schema (columns, tables:"
            f" {_schema.built} -> {now}) without requesting `fresh_schema`."
            " Add @pytest.mark.usefixtures('fresh_schema') to it.",
            pytrace=False,
        )


@pytest.fixture(autouse=True)
def _new_pages_say_comments(request, monkeypatch):
    """The service refuses a NEW page that does not say whether commenting starts on or off
    (9 Nov 2026). Most tests publish through the HTTP API to get a page, not to test that, so
    the test client adds `comments: "on"` to a publish (POST /pages or /artifacts, or the MCP
    publish_page tool) that does not carry the key. A test that sends the key itself, even as
    null, is left as it sends it; `no_default_comments` leaves a whole test alone."""
    if request.node.get_closest_marker("no_default_comments"):
        return
    from starlette.testclient import TestClient

    real = TestClient.request

    def request_with_comments(self, method, url, *args, **kwargs):
        payload = kwargs.get("json")
        if method.upper() == "POST" and isinstance(payload, dict):
            path = str(url).split("?")[0]
            if path.endswith(("/api/v1/artifacts", "/api/v1/pages")) and (
                "body" in payload and "comments" not in payload
            ):
                kwargs["json"] = {**payload, "comments": "on"}
            elif path.endswith("/mcp") and payload.get("method") == "tools/call":
                params = payload.get("params") or {}
                arguments = params.get("arguments")
                if (
                    params.get("name") == "publish_page"
                    and isinstance(arguments, dict)
                    and "comments" not in arguments
                ):
                    kwargs["json"] = {
                        **payload,
                        "params": {
                            **params,
                            "arguments": {**arguments, "comments": "on"},
                        },
                    }
        return real(self, method, url, *args, **kwargs)

    monkeypatch.setattr(TestClient, "request", request_with_comments)


# --- the renderer as its own process (ream.renderd) -------------------------------------


_RENDERD_LISTENING = re.compile(r"Uvicorn running on http://127\.0\.0\.1:(\d+) ")


RENDERD_STDERR: list[list[str]] = []  # [the live renderd's stderr lines], when one runs


@contextlib.contextmanager
def _renderd_process():
    """`python -m ream.renderd` on loopback, on a port it picks itself (`--port 0`, read
    from its start-up line), with only what it takes in its environment. Yields its
    `http://127.0.0.1:<port>`."""
    import queue
    import subprocess
    import sys

    from ream import rendercore

    short = Path(
        tempfile.mkdtemp(prefix="rd", dir="/tmp")
    )  # renderd.WORK_ROOT_MAX_CHARS
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/"),
        "REAM_BROWSER": rendercore.browser_path() or "",
    }
    proc = subprocess.Popen(  # noqa: S603 -- argv list, no shell
        [sys.executable, "-m", "ream.renderd", "--dev", "--port", "0"]
        + ["--work-dir", str(short / "w")],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    lines: list[str] = []
    RENDERD_STDERR[:] = [lines]  # a test that fails shows what renderd said
    seen: queue.Queue = queue.Queue()

    def read():
        for line in proc.stderr:
            lines.append(line)
            seen.put(line)
        seen.put(None)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        port = None
        while port is None:
            line = seen.get(timeout=30)
            assert line is not None, f"renderd ended before listening: {lines}"
            if m := _RENDERD_LISTENING.search(line):
                port = int(m.group(1))
        yield f"http://127.0.0.1:{port}"
        assert proc.poll() is None, f"renderd ended during the tests: {lines}"
    finally:
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        reader.join(15)
        shutil.rmtree(short, ignore_errors=True)


@pytest.fixture(scope="module")
def _renderd_url():
    with _renderd_process() as url:
        yield url


@pytest.fixture(params=["inprocess", "remote"])
def render_mode(request):
    """Run the test with the browser in this process, then again with renderd as its
    own process and REAM_RENDERER_URL pointing at it."""
    if request.param == "remote":
        from ream import settings

        url = request.getfixturevalue("_renderd_url")
        with settings.override(renderer_url=url):
            yield "remote"
    else:
        yield "inprocess"


class StubRenderer:
    """A tiny HTTP server standing in for a renderer. `answer(handler)` writes the
    response; the requests it got are in `requests` as `(path, headers, body)`."""

    def __init__(self) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        stub = self
        self.requests: list[tuple[str, dict, bytes]] = []
        self.answer = None

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length)
                stub.requests.append((self.path, dict(self.headers), body))
                try:
                    stub.answer(self)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.block_on_close = (
            False  # a handler still sleeping never holds a test
        )
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def stub_renderer():
    stub = StubRenderer()
    try:
        yield stub
    finally:
        stub.close()
