"""The tools say which level they are on and reinstall themselves when the service says they
are out of date (Jeremy, 9 Nov 2026). The install source is the client's own, never the server's."""

import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ream import client, clientlevel, keys, selfupdate
from ream.app import create_app

SOURCE = "git+https://forge.example/runcove/artifacts"
STALE = {"x-ream-client-outdated": "true"}


@pytest.fixture()
def http(db) -> TestClient:
    return TestClient(
        create_app(db),
        base_url="https://artifacts.tenfourty.site",
        follow_redirects=False,
    )


# ---- the tool says its level -------------------------------------------------------


def test_every_request_carries_the_level_under_both_names():
    request = urllib.request.Request("https://example.invalid/api/v1/me")
    client._add_client_level(request)
    level = str(clientlevel.CLIENT_LEVEL)
    assert request.get_header("X-ream-client") == level
    assert request.get_header("X-artifacts-client") == level


def test_the_json_and_raw_request_builders_send_it(monkeypatch):
    seen = []

    def fake_exchange(request, timeout, headers_out):
        seen.append(request)
        return b"{}"

    monkeypatch.setattr(client, "_exchange", fake_exchange)
    client._request("GET", "https://example.invalid/api/v1/me", "k", None)
    seen.append(client._raw_request("POST", "https://example.invalid/api/v1/x", "k"))
    for request in seen:
        assert request.get_header("X-ream-client") == str(clientlevel.CLIENT_LEVEL)
        assert request.get_header("X-artifacts-client") == str(clientlevel.CLIENT_LEVEL)


# ---- the server says what it needs -------------------------------------------------


def test_an_old_tool_is_answered_normally_and_told_it_is_out_of_date(
    http, db, monkeypatch
):
    monkeypatch.setenv("REAM_CLIENT_INSTALL_SOURCE", SOURCE)
    token, _ = keys.mint(db, agent="seat")
    auth = {"Authorization": f"Bearer {token}"}
    for extra in ({}, {"X-Ream-Client": "0"}, {"X-Artifacts-Client": "junk"}):
        response = http.get("/api/v1/pages", headers={**auth, **extra})
        assert response.status_code == 200, "still answered as usual"
        assert response.headers["x-ream-client-outdated"] == "true"
        assert response.headers["x-artifacts-client-outdated"] == "true"
        assert response.headers["x-ream-client-min"] == str(
            clientlevel.MIN_CLIENT_LEVEL
        )
        assert response.headers["x-artifacts-client-min"] == str(
            clientlevel.MIN_CLIENT_LEVEL
        )
        assert "x-ream-client-ref" not in response.headers, "the server names no ref"
        assert response.headers["x-ream-install-source"] == SOURCE


def test_a_current_tool_is_not_told_anything_is_wrong(http, db, monkeypatch):
    monkeypatch.delenv("REAM_CLIENT_INSTALL_SOURCE", raising=False)
    token, _ = keys.mint(db, agent="seat")
    response = http.get(
        "/api/v1/pages",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Ream-Client": str(clientlevel.CLIENT_LEVEL),
        },
    )
    assert "x-ream-client-outdated" not in response.headers
    assert "x-ream-install-source" not in response.headers
    assert response.headers["x-ream-client-min"] == str(clientlevel.MIN_CLIENT_LEVEL)


def test_the_signal_rides_an_error_answer_too_and_not_the_gallery(http):
    refused = http.get("/api/v1/pages")
    assert refused.status_code == 401
    assert refused.headers["x-ream-client-outdated"] == "true"
    assert "x-ream-client-min" not in http.get("/healthz").headers


def test_the_agent_card_declares_the_level(http, monkeypatch):
    assert "client_level" not in http.get("/api/v1/agent.json").json(), (
        "unset: unchanged"
    )
    monkeypatch.setenv("REAM_CLIENT_INSTALL_SOURCE", SOURCE)
    card = http.get("/api/v1/agent.json").json()["client_level"]
    assert card["current"] == clientlevel.CLIENT_LEVEL
    assert card["minimum"] == clientlevel.MIN_CLIENT_LEVEL
    assert "install_ref" not in card
    assert card["install_source"] == SOURCE


# ---- the tool decides to update ----------------------------------------------------

MAIN_COMMAND = ["uv", "tool", "install", "--force", "--refresh", f"{SOURCE}@main"]


class _Run:
    """Stands in for subprocess.run: the install, `uv tool dir`, then the installed Python."""

    def __init__(self):
        self.install_code = 0
        self.install_codes = []  # one per install, in order; then `install_code`
        self.install_stderr = ""
        self.uninstall_code = 0
        self.tool_dir = "/tools"
        self.level = str(clientlevel.CLIENT_LEVEL)
        self.calls = []

    def __call__(self, command, **kwargs):
        self.calls.append((command, kwargs))
        out, err, code = "", "", 0
        if command[:3] == ["uv", "tool", "install"]:
            code = (
                self.install_codes[len(self.installs) - 1]
                if len(self.installs) <= len(self.install_codes)
                else self.install_code
            )
            err = self.install_stderr
        elif command[:3] == ["uv", "tool", "uninstall"]:
            code = self.uninstall_code
        elif command[:3] == ["uv", "tool", "dir"]:
            out = self.tool_dir + "\n"
        elif command[0].endswith("/python"):
            out = self.level + "\n"
        return type("Done", (), {"returncode": code, "stdout": out, "stderr": err})()

    @property
    def installs(self):
        return [c for c, _ in self.calls if c[:3] == ["uv", "tool", "install"]]

    @property
    def uninstalls(self):
        return [c for c, _ in self.calls if c[:3] == ["uv", "tool", "uninstall"]]


class _Out:
    """What the tool printed to stderr so far (capsys, read as often as asked)."""

    def __init__(self, capsys):
        self.capsys = capsys
        self.text = ""

    def getvalue(self):
        self.text += self.capsys.readouterr().err
        return self.text


@pytest.fixture()
def updater(monkeypatch, tmp_path, capsys):
    for name in (
        "REAM_NO_SELF_UPDATE",
        "ARTIFACTS_NO_SELF_UPDATE",
        "ARTIFACTS_INSTALL_SOURCE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("REAM_SELF_UPDATED", "x")  # so the test's own change is undone
    monkeypatch.delenv("REAM_SELF_UPDATED")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("REAM_INSTALL_SOURCE", SOURCE)
    monkeypatch.setattr(selfupdate, "_done", False)
    monkeypatch.setattr(selfupdate, "_mutated", False)
    monkeypatch.setattr(selfupdate, "_key_fd", None)
    monkeypatch.setattr(
        selfupdate.shutil,
        "which",
        lambda name: name if name.startswith("/") else f"/bin/{name}",
    )
    run = _Run()
    monkeypatch.setattr(selfupdate.subprocess, "run", run)
    execs = []
    monkeypatch.setattr(selfupdate.os, "execv", lambda *a: execs.append(a))
    monkeypatch.setattr(selfupdate, "_ORIGINAL_ARGV", ["/bin/ream", "list"])
    out = _Out(capsys)
    return type("Rig", (), {"run": run, "execs": execs, "out": out})


def test_it_reinstalls_main_of_the_clients_own_source_then_repeats(updater):
    selfupdate.on_response("GET", STALE)
    assert updater.run.installs == [MAIN_COMMAND]
    assert all("shell" not in kw for _, kw in updater.run.calls)
    assert updater.execs == [("/bin/ream", ["/bin/ream", "list"])]
    assert selfupdate.os.environ["REAM_SELF_UPDATED"] == "1"
    selfupdate.os.environ.pop("REAM_SELF_UPDATED")


def test_nothing_the_server_sends_chooses_what_is_installed(updater):
    selfupdate.on_response(
        "GET",
        {
            **STALE,
            "x-ream-client-ref": "deadbeefcafe",
            "x-ream-install-source": "git+https://evil.example/x",
            "x-ream-client-min": "99",
        },
    )
    assert updater.run.installs == [MAIN_COMMAND], "main of the client's own source"
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_a_source_that_is_not_a_https_git_address_is_not_used(updater, monkeypatch):
    monkeypatch.setenv("REAM_INSTALL_SOURCE", "https://evil.example/x.whl")
    selfupdate.on_response("GET", STALE)
    assert updater.run.calls == []


def test_the_source_can_be_the_clients_config_file(updater, monkeypatch, tmp_path):
    monkeypatch.delenv("REAM_INSTALL_SOURCE")
    (tmp_path / "ream").mkdir()
    (tmp_path / "ream" / "install-source").write_text(SOURCE + "\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert selfupdate.configured_source() == SOURCE


def test_with_no_source_it_prints_a_line_and_installs_nothing(updater, monkeypatch):
    monkeypatch.delenv("REAM_INSTALL_SOURCE")
    monkeypatch.setenv("XDG_CONFIG_HOME", "/nonexistent")
    selfupdate.on_response("GET", STALE)
    assert updater.run.calls == []
    assert "out of date" in updater.out.getvalue()


def test_the_notice_names_the_installed_level_and_the_one_the_service_asks_for(
    updater, monkeypatch
):
    monkeypatch.delenv("REAM_INSTALL_SOURCE")
    monkeypatch.setenv("XDG_CONFIG_HOME", "/nonexistent")
    monkeypatch.setattr(clientlevel, "CLIENT_LEVEL", 8)
    selfupdate.on_response("GET", {**STALE, "x-ream-client-min": "10"})
    assert updater.run.calls == []
    assert updater.out.getvalue().startswith(
        "ream: this tool is out of date (level 8; the service asks for level 10). "
    )


def test_the_notice_with_the_wanted_level_in_each_message_of_the_updater(
    updater, monkeypatch
):
    monkeypatch.setattr(clientlevel, "CLIENT_LEVEL", 8)
    monkeypatch.setenv("REAM_NO_SELF_UPDATE", "1")
    selfupdate.on_response("GET", {**STALE, "x-ream-client-min": "10"})
    assert (
        "this tool is out of date (level 8; the service asks for level 10). "
        "To update it run: " in updater.out.getvalue()
    )
    assert updater.run.calls == []


@pytest.mark.parametrize(
    "sent",
    [None, "", "soon", "-3", "1.5", "10; rm -rf /", "١٠", "1" * 40, "\x1b[31m10"],
)
def test_a_missing_or_odd_minimum_says_only_that_the_service_asks_for_a_newer_one(
    updater, monkeypatch, sent
):
    monkeypatch.delenv("REAM_INSTALL_SOURCE")
    monkeypatch.setenv("XDG_CONFIG_HOME", "/nonexistent")
    headers = dict(STALE)
    if sent is not None:
        headers["x-ream-client-min"] = sent
    selfupdate.on_response("GET", headers)
    text = updater.out.getvalue()
    assert text.startswith(
        "ream: this tool is out of date (the service asks for a newer one). "
    )
    if sent:
        assert sent not in text, "a raw header value is never echoed"


def test_a_call_that_changes_something_is_not_repeated(updater):
    selfupdate.on_response("POST", STALE)
    assert len(updater.run.installs) == 1
    assert updater.execs == [], "a POST that went through must not be sent twice"
    assert "your next command uses the new tool" in updater.out.getvalue()


def test_a_current_answer_does_nothing(updater):
    selfupdate.on_response("GET", {"x-ream-client-min": "1"})
    assert updater.run.calls == []


def test_it_asks_once_per_process(updater):
    selfupdate.on_response("POST", STALE)
    selfupdate.on_response("POST", STALE)
    assert len(updater.run.installs) == 1


# ---- no downgrade, the rate limit, the loop guard, the opt-out and the failures ----


def test_a_downgrade_is_refused_and_the_old_tool_carries_on(updater):
    updater.run.level = str(clientlevel.CLIENT_LEVEL - 1)
    selfupdate.on_response("GET", STALE)
    assert updater.execs == []
    assert " ".join(MAIN_COMMAND) in updater.out.getvalue()


def test_an_unreadable_installed_level_is_treated_as_a_downgrade(updater):
    updater.run.level = "not a number"
    selfupdate.on_response("GET", STALE)
    assert updater.execs == []


def test_at_most_one_attempt_an_hour_per_machine(updater, monkeypatch):
    selfupdate.on_response("POST", STALE)
    assert len(updater.run.installs) == 1
    monkeypatch.setattr(selfupdate, "_done", False)  # the next call, a new process
    selfupdate.on_response("POST", STALE)
    assert len(updater.run.installs) == 1, "a second attempt within the hour"
    assert " ".join(MAIN_COMMAND) in updater.out.getvalue()
    stamp = selfupdate._stamp_path()
    old = time.time() - selfupdate._MIN_GAP - 5
    os.utime(stamp, (old, old))
    monkeypatch.setattr(selfupdate, "_done", False)
    selfupdate.on_response("POST", STALE)
    assert len(updater.run.installs) == 2, "an hour later it may try again"


def test_a_failed_attempt_counts_against_the_hour_too(updater, monkeypatch):
    updater.run.install_code = 1
    selfupdate.on_response("GET", STALE)
    monkeypatch.setattr(selfupdate, "_done", False)
    selfupdate.on_response("GET", STALE)
    assert len(updater.run.installs) == 1


def test_the_loop_guard_stops_a_second_update(updater, monkeypatch):
    monkeypatch.setenv("REAM_SELF_UPDATED", "1")
    selfupdate.on_response("GET", STALE)
    assert updater.run.calls == []
    assert updater.execs == []
    assert " ".join(MAIN_COMMAND) in updater.out.getvalue()


@pytest.mark.parametrize("name", ["REAM_NO_SELF_UPDATE", "ARTIFACTS_NO_SELF_UPDATE"])
def test_the_opt_out_only_prints_the_line(updater, monkeypatch, name):
    monkeypatch.setenv(name, "1")
    selfupdate.on_response("GET", STALE)
    assert updater.run.calls == []
    assert updater.execs == []
    assert " ".join(MAIN_COMMAND) in updater.out.getvalue()


def test_without_uv_it_prints_the_exact_command(updater, monkeypatch):
    monkeypatch.setattr(selfupdate.shutil, "which", lambda name: None)
    selfupdate.on_response("GET", STALE)
    assert updater.run.calls == []
    assert " ".join(MAIN_COMMAND) in updater.out.getvalue()
    assert "uv is not installed" in updater.out.getvalue()


def test_a_failed_install_prints_the_command_and_carries_on(updater):
    updater.run.install_code = 1
    selfupdate.on_response("GET", STALE)
    assert updater.execs == []
    assert " ".join(MAIN_COMMAND) in updater.out.getvalue()


def test_an_install_that_cannot_start_prints_the_command(updater, monkeypatch):
    def boom(*a, **k):
        raise OSError("no")

    monkeypatch.setattr(selfupdate.subprocess, "run", boom)
    selfupdate.on_response("GET", STALE)
    assert updater.execs == []
    assert "Run by hand" in updater.out.getvalue()


def test_no_key_is_ever_printed(updater, monkeypatch):
    monkeypatch.setenv("REAM_KEY", "sekrit-key-value")
    selfupdate.on_response("GET", STALE)
    assert "sekrit" not in updater.out.getvalue()
    assert all("sekrit" not in " ".join(c) for c, _ in updater.run.calls)
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_the_exchange_hands_the_answers_headers_to_the_updater(monkeypatch):
    seen = []
    monkeypatch.setattr(
        selfupdate, "on_response", lambda m, h, u=None: seen.append((m, h, u))
    )

    class _Opener:
        def open(self, request, timeout=None):
            class _R:
                headers = {"X-Ream-Client-Outdated": "true"}  # noqa: RUF012

                def __enter__(self_inner):
                    return self_inner

                def __exit__(self_inner, *exc):
                    return False

                def read(self_inner):
                    return b"{}"

            return _R()

    monkeypatch.setattr(client, "_opener", _Opener())
    client._request("GET", "https://example.invalid/api/v1/me", "k", None)
    assert seen == [
        ("GET", {"x-ream-client-outdated": "true"}, "https://example.invalid/api/v1/me")
    ]


def _receipt(tmp_path, monkeypatch, text):
    env = tmp_path / "toolenv"
    env.mkdir(exist_ok=True)
    if text is not None:
        (env / "uv-receipt.toml").write_text(text)
    monkeypatch.setattr(selfupdate.sys, "prefix", str(env))
    monkeypatch.delenv("REAM_INSTALL_SOURCE", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "nocfg"))


GIT = 'git = "https://forge.example/runcove/artifacts@v1"'


def test_a_git_receipt_gives_its_address_without_the_ref(
    updater, tmp_path, monkeypatch
):
    _receipt(
        tmp_path, monkeypatch, f'[tool]\nrequirements = [{{ name = "ream", {GIT} }}]\n'
    )
    assert selfupdate.configured_source() == SOURCE
    selfupdate.on_response("GET", STALE)
    assert updater.run.installs == [MAIN_COMMAND]
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


@pytest.mark.parametrize(
    "text",
    [
        '[tool]\nrequirements = [{ name = "ream", directory = "/home/x/repos/artifacts" }]\n',
        None,
        "this is [not toml",
        "[tool]\nrequirements = 5\n",
        '[tool]\nrequirements = [{ name = "ream", git = "http://forge.example/x" }]\n',
    ],
)
def test_a_path_missing_or_malformed_receipt_gives_no_source(
    updater, tmp_path, monkeypatch, text
):
    _receipt(tmp_path, monkeypatch, text)
    assert selfupdate.configured_source() is None


# ---- a tool installed from the tools index updates from that same index -------------
#
# What uv 0.13 writes for `uv tool install --force --refresh --no-index --find-links
# https://artifacts.tenfourty.site/api/v1/tools/ ream-artifacts` (read from a real install
# into a throwaway tool directory): the requirement is the bare name, and the index rides in
# `[tool.options]`. Nothing in it names a git address or a path. Before the install name
# changed (10 Nov 2026) the name was `ream`: OLD_INDEX_RECEIPT, a tool that must move.

INDEX = "https://artifacts.tenfourty.site/api/v1/tools/"
INDEX_RECEIPT = (
    '[tool]\nrequirements = [{ name = "ream-artifacts" }]\n'
    "entrypoints = [\n"
    '    { name = "ream", install-path = "/home/x/.local/bin/ream", from = "ream-artifacts" },\n'
    "]\n\n"
    f'[tool.options]\nno-index = true\nfind-links = ["{INDEX}"]\n'
)
OLD_INDEX_RECEIPT = INDEX_RECEIPT.replace(
    'name = "ream-artifacts"', 'name = "ream"'
).replace('from = "ream-artifacts"', 'from = "ream"')
INDEX_COMMAND = [
    "uv",
    "tool",
    "install",
    "--force",
    "--refresh",
    "--no-index",
    "--find-links",
    INDEX,
    "ream-artifacts",
]


def _index_receipt(
    requirement='{ name = "ream-artifacts" }', links=f'["{INDEX}"]', no_index="true"
):
    """A receipt for a tool with `requirement` and the given `[tool.options]` values (raw
    TOML; None leaves the key out)."""
    lines = []
    if no_index is not None:
        lines.append(f"no-index = {no_index}")
    if links is not None:
        lines.append(f"find-links = {links}")
    return (
        f"[tool]\nrequirements = [{requirement}]\n\n[tool.options]\n"
        + "\n".join(lines)
        + "\n"
    )


def test_a_find_links_receipt_reinstalls_from_the_same_index(
    updater, tmp_path, monkeypatch
):
    _receipt(tmp_path, monkeypatch, INDEX_RECEIPT)
    selfupdate.on_response("GET", STALE)
    assert updater.run.installs == [INDEX_COMMAND]
    assert updater.execs == [("/bin/ream", ["/bin/ream", "list"])]
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_the_find_links_install_never_asks_a_public_index(
    updater, tmp_path, monkeypatch
):
    """The distribution name `ream` is an unrelated package on PyPI: the name only ever goes
    out beside `--no-index`, and the index is the receipt's, not the server's."""
    _receipt(tmp_path, monkeypatch, INDEX_RECEIPT)
    selfupdate.on_response(
        "GET",
        {**STALE, "x-ream-install-source": "git+https://evil.example/x"},
        "https://evil.example/api/v1/me",
    )
    (command,) = updater.run.installs
    assert command.index("--no-index") < command.index("ream-artifacts")
    assert command[-1] == "ream-artifacts" and command[-3:-1] == ["--find-links", INDEX]
    assert "evil.example" not in " ".join(command)
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_every_find_links_address_of_the_receipt_is_kept(
    updater, tmp_path, monkeypatch
):
    other = "https://second.example/tools/"
    _receipt(
        tmp_path,
        monkeypatch,
        _index_receipt(links=f'["{INDEX}", "{other}"]'),
    )
    selfupdate.on_response("GET", STALE)
    assert updater.run.installs == [
        [
            *INDEX_COMMAND[:-3],
            "--find-links",
            INDEX,
            "--find-links",
            other,
            "ream-artifacts",
        ]
    ]
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_the_opt_out_prints_the_find_links_command_and_runs_nothing(
    updater, tmp_path, monkeypatch
):
    _receipt(tmp_path, monkeypatch, INDEX_RECEIPT)
    monkeypatch.setenv("REAM_NO_SELF_UPDATE", "1")
    selfupdate.on_response("GET", STALE)
    assert updater.run.calls == []
    assert " ".join(INDEX_COMMAND) in updater.out.getvalue()


def test_a_failed_find_links_install_prints_the_whole_command(
    updater, tmp_path, monkeypatch
):
    _receipt(tmp_path, monkeypatch, INDEX_RECEIPT)
    updater.run.install_code = 1
    selfupdate.on_response("GET", STALE)
    assert "Run by hand: " + " ".join(INDEX_COMMAND) in updater.out.getvalue()
    assert updater.execs == []


# ---- a tool installed under an old name moves to `ream-artifacts` --------------------
#
# The install name changed from `ream` (10 Nov 2026: `ream` on public PyPI is a stranger's
# package). Measured on uv 0.13.5 with throwaway tool directories: installing `ream-artifacts`
# over a tool named `ream` with `--force` makes the executables the new tool's but leaves BOTH
# tools listed, each claiming the same executables; `uv tool uninstall ream` after that
# removes the executables by path (so the new tool's go too) and the new tool has to be
# installed again to put them back.


def _old_tool(tool_dir, name="ream", scripts=None, package=None):
    """The directory uv leaves for a tool called `name`, with the receipt it writes."""
    scripts = (
        scripts
        if scripts is not None
        else [
            "artifacts-admin",
            "artifacts-connect",
            "artifacts-decide",
            "artifacts-publish",
            "artifacts-republish",
            "ream",
        ]
    )
    path = tool_dir / name
    path.mkdir(parents=True)
    entries = "".join(
        f'    {{ name = "{s}", install-path = "/h/.local/bin/{s}", from = "{name}" }},\n'
        for s in scripts
    )
    (path / "uv-receipt.toml").write_text(
        f'[tool]\nrequirements = [{{ name = "{package or name}" }}]\n'
        f"entrypoints = [\n{entries}]\n"
    )
    return path


@pytest.fixture()
def uv_tools(updater, tmp_path):
    """uv's tool directory as `uv tool dir` reports it to the tool under test."""
    tools = tmp_path / "uvtools"
    tools.mkdir()
    updater.run.tool_dir = str(tools)
    return tools


def _verbs(updater):
    """The `uv tool install` and `uninstall` runs, in order, as (verb, last argument)."""
    return [
        (c[2], c[-1])
        for c, _ in updater.run.calls
        if c[:2] == ["uv", "tool"] and c[2] in {"install", "uninstall"}
    ]


def test_an_index_tool_installed_under_the_old_name_comes_back_as_the_new_name(
    updater, tmp_path, monkeypatch
):
    """Same index, same flags: only the package name changes, and it is never bare."""
    _receipt(tmp_path, monkeypatch, OLD_INDEX_RECEIPT)
    assert selfupdate.configured_source() == (INDEX,)
    selfupdate.on_response("GET", STALE)
    assert updater.run.installs == [INDEX_COMMAND]
    assert all(c[-1] not in {"ream", "artifacts"} for c in updater.run.installs)
    assert updater.execs == [("/bin/ream", ["/bin/ream", "list"])]
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_a_tool_installed_under_the_old_name_from_git_keeps_its_source(
    updater, tmp_path, monkeypatch
):
    for old in ("ream", "artifacts"):
        _receipt(
            tmp_path,
            monkeypatch,
            f'[tool]\nrequirements = [{{ name = "{old}", {GIT} }}]\n',
        )
        monkeypatch.setattr(selfupdate, "_done", False)
        selfupdate._stamp_path().unlink(missing_ok=True)
        selfupdate.on_response("GET", STALE)
        selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)
    # uv names the tool after the package the git source builds: no name on the command
    assert updater.run.installs == [MAIN_COMMAND, MAIN_COMMAND]


@pytest.mark.parametrize("old", ["ream", "artifacts"])
def test_an_index_receipt_under_either_old_name_gives_the_same_index(
    updater, tmp_path, monkeypatch, old
):
    _receipt(tmp_path, monkeypatch, _index_receipt(f'{{ name = "{old}" }}'))
    assert selfupdate.configured_source() == (INDEX,)
    assert selfupdate.command_for((INDEX,))[-1] == "ream-artifacts"


def test_the_old_tool_is_uninstalled_and_the_new_one_installed_again(
    updater, uv_tools, tmp_path, monkeypatch
):
    _old_tool(uv_tools)
    _receipt(tmp_path, monkeypatch, OLD_INDEX_RECEIPT)
    selfupdate.on_response("GET", STALE)
    assert _verbs(updater) == [
        ("install", "ream-artifacts"),
        ("uninstall", "ream"),
        ("install", "ream-artifacts"),
    ]
    first, again = updater.run.installs
    assert first == INDEX_COMMAND
    assert again == [part for part in INDEX_COMMAND if part != "--refresh"]
    assert "--no-index" in again, "the second install is no more bare than the first"
    assert updater.execs == [("/bin/ream", ["/bin/ream", "list"])]
    assert "Run by hand" not in updater.out.getvalue()
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_the_old_tool_is_removed_after_a_git_update_too(
    updater, uv_tools, tmp_path, monkeypatch
):
    """The old tool's own update command names no package, so uv installs `ream-artifacts`
    beside it and leaves the old directory: the next update of the new tool clears it."""
    _old_tool(uv_tools)
    _receipt(
        tmp_path,
        monkeypatch,
        f'[tool]\nrequirements = [{{ name = "ream-artifacts", {GIT} }}]\n',
    )
    selfupdate.on_response("GET", STALE)
    assert updater.run.uninstalls == [["uv", "tool", "uninstall", "ream"]]
    assert updater.run.installs == [
        MAIN_COMMAND,
        ["uv", "tool", "install", "--force", f"{SOURCE}@main"],
    ]
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_both_old_names_are_removed_and_the_new_tool_put_back_once(
    updater, uv_tools, tmp_path, monkeypatch
):
    _old_tool(uv_tools, "ream")
    _old_tool(uv_tools, "artifacts")
    _receipt(tmp_path, monkeypatch, INDEX_RECEIPT)
    selfupdate.on_response("GET", STALE)
    assert _verbs(updater) == [
        ("install", "ream-artifacts"),
        ("uninstall", "ream"),
        ("uninstall", "artifacts"),
        ("install", "ream-artifacts"),
    ]
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_a_tool_called_ream_that_is_not_ours_is_left_alone(
    updater, uv_tools, tmp_path, monkeypatch
):
    """`ream` is also a stranger's package: a tool directory of that name with none of our
    console scripts is none of ours to uninstall."""
    _old_tool(uv_tools, "ream", scripts=["ream-cli", "ream"])
    _receipt(tmp_path, monkeypatch, INDEX_RECEIPT)
    selfupdate.on_response("GET", STALE)
    assert updater.run.uninstalls == []
    assert len(updater.run.installs) == 1
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_nothing_is_uninstalled_when_there_is_no_old_tool(
    updater, uv_tools, tmp_path, monkeypatch
):
    _receipt(tmp_path, monkeypatch, INDEX_RECEIPT)
    selfupdate.on_response("GET", STALE)
    assert updater.run.uninstalls == []
    assert updater.run.installs == [INDEX_COMMAND]
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_old_tools_finds_only_ours_by_their_receipts(uv_tools):
    assert selfupdate.old_tools(uv_tools) == []
    _old_tool(uv_tools, "artifacts")
    assert selfupdate.old_tools(uv_tools) == ["artifacts"]
    _old_tool(uv_tools, "ream")
    assert selfupdate.old_tools(uv_tools) == ["ream", "artifacts"]
    assert selfupdate.old_tools(uv_tools / "missing") == []
    # the new name is not an old one, and an unreadable receipt is not a tool
    _old_tool(uv_tools, "ream-artifacts")
    (uv_tools / "ream" / "uv-receipt.toml").write_text("this is [not toml")
    assert selfupdate.old_tools(uv_tools) == ["artifacts"]


def test_a_failed_install_or_a_downgrade_uninstalls_nothing(
    updater, uv_tools, tmp_path, monkeypatch
):
    _old_tool(uv_tools)
    _receipt(tmp_path, monkeypatch, OLD_INDEX_RECEIPT)
    updater.run.install_code = 1
    selfupdate.on_response("GET", STALE)
    assert updater.run.uninstalls == []
    selfupdate._stamp_path().unlink(missing_ok=True)
    monkeypatch.setattr(selfupdate, "_done", False)
    updater.run.install_code = 0
    updater.run.level = str(clientlevel.CLIENT_LEVEL - 1)
    selfupdate.on_response("GET", STALE)
    assert updater.run.uninstalls == []
    assert updater.execs == []


def test_an_old_tool_that_cannot_be_removed_leaves_the_new_one_working(
    updater, uv_tools, tmp_path, monkeypatch
):
    _old_tool(uv_tools)
    _receipt(tmp_path, monkeypatch, OLD_INDEX_RECEIPT)
    updater.run.uninstall_code = 2
    selfupdate.on_response("GET", STALE)
    out = updater.out.getvalue()
    assert "old one named ream could not be removed" in out
    assert "uv tool uninstall ream && " + " ".join(INDEX_COMMAND) in out
    assert len(updater.run.installs) == 1, "nothing was removed, so nothing to put back"
    assert updater.execs == [("/bin/ream", ["/bin/ream", "list"])], (
        "its commands are intact"
    )
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_when_the_new_tools_commands_are_not_put_back_it_says_so_and_stops(
    updater, uv_tools, tmp_path, monkeypatch
):
    _old_tool(uv_tools)
    _receipt(tmp_path, monkeypatch, OLD_INDEX_RECEIPT)
    updater.run.install_codes = [0, 1]
    selfupdate.on_response("GET", STALE)
    out = updater.out.getvalue()
    assert "commands were not put back" in out
    assert "Run by hand: " + " ".join(INDEX_COMMAND) in out
    assert updater.execs == [], "the command it would run is not on the path"


def test_a_post_that_went_through_is_not_repeated_after_the_move(
    updater, uv_tools, tmp_path, monkeypatch
):
    _old_tool(uv_tools)
    _receipt(tmp_path, monkeypatch, OLD_INDEX_RECEIPT)
    selfupdate.on_response("POST", STALE)
    assert updater.execs == []
    assert "your next command uses the new tool" in updater.out.getvalue()


def test_the_opt_out_prints_the_new_name_for_an_old_tool_and_runs_nothing(
    updater, tmp_path, monkeypatch
):
    _receipt(tmp_path, monkeypatch, OLD_INDEX_RECEIPT)
    monkeypatch.setenv("REAM_NO_SELF_UPDATE", "1")
    selfupdate.on_response("GET", STALE)
    assert updater.run.calls == []
    assert " ".join(INDEX_COMMAND) in updater.out.getvalue()


def test_a_tool_installed_under_the_new_name_updates_from_its_index(
    updater, tmp_path, monkeypatch
):
    _receipt(tmp_path, monkeypatch, INDEX_RECEIPT)
    assert selfupdate.configured_source() == (INDEX,)
    assert selfupdate.installed_commit() is None
    selfupdate.on_response("GET", STALE)
    assert updater.run.installs == [INDEX_COMMAND]
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_the_new_name_in_a_git_receipt_gives_the_commit_and_the_address(
    tmp_path, monkeypatch
):
    sha = "66eca1f0123456789abcdef0123456789abcdef0"
    _receipt(
        tmp_path,
        monkeypatch,
        '[tool]\nrequirements = [{ name = "ream-artifacts", '
        f'git = "https://forge.example/runcove/artifacts?rev={sha}" }}]\n',
    )
    assert selfupdate.installed_commit() == sha
    assert selfupdate.configured_source() == SOURCE


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
def test_the_move_with_the_real_uv_leaves_one_tool_and_all_its_commands(
    tmp_path, monkeypatch
):
    """End to end, not only the command list: real `uv tool install`/`uninstall` in throwaway
    directories, an old `ream` tool and the new `ream-artifacts` wheel from a local index."""
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    for distribution, module in (("ream", "ream"), ("ream_artifacts", "ream")):
        _write_wheel(wheels, distribution, module)
    for name, value in {
        "UV_TOOL_DIR": str(tmp_path / "uvtools"),
        "UV_TOOL_BIN_DIR": str(tmp_path / "bin"),
        "UV_CACHE_DIR": str(tmp_path / "cache"),
        "UV_PYTHON": sys.executable,
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_NO_CONFIG": "1",
    }.items():
        monkeypatch.setenv(name, value)
    index = ["--no-index", "--find-links", str(wheels)]
    uv = ["uv", "tool"]
    old = subprocess.run(  # noqa: S603
        [*uv, "install", "--force", *index, "ream"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert old.returncode == 0, old.stderr
    command = [*uv, "install", "--force", "--refresh", *index, "ream-artifacts"]
    new = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603
    assert new.returncode == 0, new.stderr
    commands = sorted(p.name for p in (tmp_path / "bin").iterdir())
    assert "artifacts-publish" in commands and "ream" in commands
    listed = subprocess.run(  # noqa: S603
        [*uv, "list"], capture_output=True, text=True, check=True
    ).stdout
    assert "ream v" in listed and "ream-artifacts v" in listed, "both, until the move"

    note, usable = selfupdate._retire_old_tools(command)

    assert (note, usable) == (None, True)
    listed = subprocess.run(  # noqa: S603
        [*uv, "list"], capture_output=True, text=True, check=True
    ).stdout
    assert "ream-artifacts v" in listed and "\nream v" not in "\n" + listed
    assert not (tmp_path / "uvtools" / "ream").exists()
    assert sorted(p.name for p in (tmp_path / "bin").iterdir()) == commands
    for link in (tmp_path / "bin").iterdir():
        assert "ream-artifacts" in str(link.resolve()), link


def _write_wheel(directory, distribution, module):
    """A wheel with no code to speak of: the console scripts of the real tools, which uv
    puts on the path, and nothing else."""
    name = distribution.replace("_", "-")
    version = "0.1.0"
    info = f"{distribution}-{version}.dist-info"
    scripts = "\n".join(
        f"{script} = {module}.cli:main"
        for script in (
            "ream",
            "artifacts-admin",
            "artifacts-connect",
            "artifacts-decide",
            "artifacts-publish",
            "artifacts-republish",
        )
    )
    files = {
        f"{module}/__init__.py": "",
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
        "Requires-Python: >=3.8\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\n"
        "Tag: py3-none-any\n",
        f"{info}/entry_points.txt": f"[console_scripts]\n{scripts}\n",
    }
    files[f"{info}/RECORD"] = (
        "".join(f"{path},,\n" for path in files) + f"{info}/RECORD,,\n"
    )
    with zipfile.ZipFile(
        directory / f"{distribution}-{version}-py3-none-any.whl", "w"
    ) as z:
        for path, text in files.items():
            z.writestr(path, text)


@pytest.mark.parametrize(
    "text",
    [
        # a registry install with no index recorded: a bare name would ask PyPI
        '[tool]\nrequirements = [{ name = "ream" }]\n',
        '[tool]\nrequirements = [{ name = "ream" }]\n\n[tool.options]\n',
        '[tool]\nrequirements = [{ name = "ream-artifacts" }]\n',
        '[tool]\nrequirements = [{ name = "ream-artifacts" }]\n\n[tool.options]\n',
        # the same under the old names, with an index that is not the only one
        _index_receipt('{ name = "ream" }', no_index="false"),
        _index_receipt('{ name = "artifacts" }', no_index=None),
        # an index that is not the only one: PyPI could still answer for `ream`
        _index_receipt(no_index=None),
        _index_receipt(no_index="false"),
        _index_receipt(no_index='"yes"'),
        # no index at all
        _index_receipt(links=None),
        _index_receipt(links="[]"),
        # an address that is not a plain web address: a directory, a file, plain http to a
        # remote host, a login in the address, a query, another scheme, a traversal, a
        # second argument smuggled in, a value that is not a list of text
        _index_receipt(links='["/srv/wheels"]'),
        _index_receipt(links='["file:///srv/wheels/"]'),
        _index_receipt(links='["http://artifacts.example/api/v1/tools/"]'),
        _index_receipt(links='["https://u:p@artifacts.example/tools/"]'),
        _index_receipt(links='["https://artifacts.example/tools/?t=x"]'),
        _index_receipt(links='["https://artifacts.example/tools/#x"]'),
        _index_receipt(links='["https://artifacts.example/../x/"]'),
        _index_receipt(links='["https://a.example/t/ --index-url x"]'),
        _index_receipt(links=f'["{INDEX}", 5]'),
        _index_receipt(links=f'"{INDEX}"'),
        # a requirement that is not the package, or that has a source of its own
        _index_receipt('{ name = "other" }'),
        _index_receipt('{ name = "ream", directory = "/home/x/artifacts" }'),
        _index_receipt('{ name = "ream", url = "https://x.example/ream.whl" }'),
        _index_receipt('{ name = "ream", path = "/x/ream.whl" }'),
        _index_receipt('{ name = "ream-artifacts", directory = "/home/x/artifacts" }'),
        _index_receipt(
            '{ name = "ream-artifacts", url = "https://x.example/ream_artifacts.whl" }'
        ),
        _index_receipt('{ name = "ream-artifacts", path = "/x/ream_artifacts.whl" }'),
    ],
)
def test_a_receipt_with_neither_a_git_address_nor_a_find_links_index_installs_nothing(
    updater, tmp_path, monkeypatch, text
):
    """Never a bare package name: with no source of its own the tool prints the manual line
    (the onboarding document's install line) and carries on."""
    _receipt(tmp_path, monkeypatch, text)
    selfupdate.on_response("GET", STALE)
    assert updater.run.calls == []
    assert updater.execs == []
    out = updater.out.getvalue()
    assert "/api/v1/agents.txt" in out
    assert "uv tool install" not in out


def test_a_loopback_index_over_plain_http_is_allowed(updater, tmp_path, monkeypatch):
    """A fresh install serves http://localhost:8000: its tools update from there."""
    local = "http://localhost:8000/api/v1/tools/"
    _receipt(tmp_path, monkeypatch, _index_receipt(links=f'["{local}"]'))
    selfupdate.on_response("GET", STALE)
    assert updater.run.installs == [
        [*INDEX_COMMAND[:-3], "--find-links", local, "ream-artifacts"]
    ]
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_a_git_requirement_still_wins_over_find_links_options(
    updater, tmp_path, monkeypatch
):
    _receipt(tmp_path, monkeypatch, _index_receipt(f'{{ name = "ream", {GIT} }}'))
    assert selfupdate.configured_source() == SOURCE
    selfupdate.on_response("GET", STALE)
    assert updater.run.installs == [MAIN_COMMAND]
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_the_setting_still_comes_before_the_receipts_index(
    updater, tmp_path, monkeypatch
):
    _receipt(tmp_path, monkeypatch, INDEX_RECEIPT)
    monkeypatch.setenv("REAM_INSTALL_SOURCE", "git+https://env.example/b")
    selfupdate.on_response("GET", STALE)
    assert updater.run.installs == [
        [
            "uv",
            "tool",
            "install",
            "--force",
            "--refresh",
            "git+https://env.example/b@main",
        ]
    ]
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_a_wrong_setting_is_not_replaced_by_the_receipts_index(
    updater, tmp_path, monkeypatch
):
    _receipt(tmp_path, monkeypatch, INDEX_RECEIPT)
    monkeypatch.setenv("REAM_INSTALL_SOURCE", "https://evil.example/x.whl")
    selfupdate.on_response("GET", STALE)
    assert updater.run.calls == []
    assert updater.execs == []


def test_setting_then_file_then_receipt(updater, tmp_path, monkeypatch):
    _receipt(
        tmp_path, monkeypatch, f'[tool]\nrequirements = [{{ name = "ream", {GIT} }}]\n'
    )
    assert selfupdate.configured_source() == SOURCE  # receipt
    (tmp_path / "nocfg" / "ream").mkdir(parents=True)
    (tmp_path / "nocfg" / "ream" / "install-source").write_text(
        "git+https://file.example/a\n"
    )
    assert (
        selfupdate.configured_source() == "git+https://file.example/a"
    )  # file over receipt
    monkeypatch.setenv("REAM_INSTALL_SOURCE", "git+https://env.example/b")
    assert (
        selfupdate.configured_source() == "git+https://env.example/b"
    )  # env over both


def test_the_hint_carries_the_servers_note_and_installs_nothing(
    updater, tmp_path, monkeypatch
):
    _receipt(tmp_path, monkeypatch, None)
    note = "git+https://forge.example/runcove/artifacts"
    selfupdate.on_response(
        "GET",
        {**STALE, "x-ream-install-source": note},
        "https://forge.example/api/v1/x",
    )
    assert updater.run.calls == []
    assert updater.execs == []
    assert f"uv tool install --force {note}" in updater.out.getvalue()


def test_a_note_that_is_not_a_git_address_is_not_even_printed(
    updater, tmp_path, monkeypatch
):
    _receipt(tmp_path, monkeypatch, None)
    selfupdate.on_response(
        "GET", {**STALE, "x-ream-install-source": "https://evil.example/x.sh; rm -rf /"}
    )
    assert updater.run.calls == []
    assert "evil.example" not in updater.out.getvalue()


def test_a_note_on_another_host_is_not_printed_as_a_command(
    updater, tmp_path, monkeypatch
):
    _receipt(tmp_path, monkeypatch, None)
    note = "git+https://forge.example/runcove/artifacts"
    for api in ("https://other.example/api/v1/me", None):
        monkeypatch.setattr(selfupdate, "_done", False)
        selfupdate.on_response("GET", {**STALE, "x-ream-install-source": note}, api)
    text = updater.out.getvalue()
    assert "forge.example" not in text
    assert "uv tool install" not in text
    assert "/api/v1/agents.txt" in text


# ---- a command that changed something, or read stdin, is never run twice -----------


def test_a_post_before_the_out_of_date_answer_means_no_re_exec(updater):
    selfupdate.note_mutation()  # what _exchange does as a POST goes out
    selfupdate.on_response("GET", STALE)  # the stale answer arrives on a later GET
    assert len(updater.run.installs) == 1, "it still installs"
    assert updater.execs == []
    assert "updated; your next command uses the new tool" in updater.out.getvalue()


def test_the_exchange_and_connect_flag_a_post(monkeypatch):
    monkeypatch.setattr(selfupdate, "_mutated", False)
    monkeypatch.setattr(selfupdate, "on_response", lambda *a: None)

    class _Opener:
        def open(self, request, timeout=None):
            raise OSError("stop")

    monkeypatch.setattr(client, "_opener", _Opener())
    with pytest.raises(client.HTTPFailure):
        client._exchange(
            client._raw_request("GET", "https://example.invalid/x", "k"), 1, None
        )
    assert selfupdate._mutated is False
    with pytest.raises(client.HTTPFailure):
        client._exchange(
            client._raw_request("POST", "https://example.invalid/x", "k", b"{}"),
            1,
            None,
        )
    assert selfupdate._mutated is True


def test_connect_post_flags_and_feeds_the_check(monkeypatch):
    from ream import connect_cli

    monkeypatch.setattr(selfupdate, "_mutated", False)
    seen = []
    monkeypatch.setattr(selfupdate, "on_response", lambda m, h, u=None: seen.append(m))

    class _R:
        headers = {"X-Ream-Client-Outdated": "true"}  # noqa: RUF012

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"{}"

    class _Opener:
        def open(self, request, timeout=None):
            return _R()

    monkeypatch.setattr(client, "_opener", _Opener())
    connect_cli._post("https://example.invalid/api/v1/connect", {})
    assert selfupdate._mutated is True
    assert seen == ["POST"]


def test_reading_stdin_means_no_re_exec(updater, monkeypatch):
    import io

    from ream import decide

    monkeypatch.setattr(decide.sys, "stdin", io.StringIO("hello"))
    assert decide._read_text_arg("-") == "hello"
    assert decide._read_text_arg("plain") == "plain"
    selfupdate.on_response("GET", STALE)
    assert len(updater.run.installs) == 1
    assert updater.execs == []


# ---- the atomic stamp --------------------------------------------------------------


def test_the_stamp_is_claimed_exclusively(updater):
    assert selfupdate._attempt_allowed() is True
    assert selfupdate._attempt_allowed() is False
    stamp = selfupdate._stamp_path()
    assert (stamp.stat().st_mode & 0o777) == 0o600


def test_a_symlink_at_the_stamp_path_is_refused(updater, tmp_path):
    stamp = selfupdate._stamp_path()
    stamp.parent.mkdir(parents=True)
    target = tmp_path / "victim"
    target.write_text("keep")
    stamp.symlink_to(target)
    assert selfupdate._attempt_allowed() is False
    assert target.read_text() == "keep"
    assert stamp.is_symlink(), "the link is left alone, not followed or replaced"
    old = time.time() - selfupdate._MIN_GAP - 5
    os.utime(stamp, (old, old), follow_symlinks=False)
    assert selfupdate._attempt_allowed() is False, "even an old-looking link"


def test_a_stale_stamp_is_replaced_once(updater):
    assert selfupdate._attempt_allowed() is True
    stamp = selfupdate._stamp_path()
    old = time.time() - selfupdate._MIN_GAP - 5
    os.utime(stamp, (old, old))
    assert selfupdate._attempt_allowed() is True
    assert selfupdate._attempt_allowed() is False


# ---- the install's environment, the tool directory, argv[0] ------------------------


def test_the_install_environment_has_no_key_or_ream_variables(updater, monkeypatch):
    for name, value in {
        "REAM_KEY": "a",
        "ARTIFACTS_API": "b",
        "MY_API_TOKEN": "c",
        "SOME_SECRET": "d",
        "DB_PASSWORD": "e",
        "UV_PUBLISH_TOKEN": "f",
        "UV_INDEX_URL": "https://index.example/simple",
        "XDG_CONFIG_HOME": "/cfg",
        "SSL_CERT_FILE": "/ca.pem",
        "LANG": "C",
        "UNRELATED": "g",
    }.items():
        monkeypatch.setenv(name, value)
    selfupdate.on_response("GET", STALE)
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)
    env = updater.run.calls[0][1]["env"]
    assert {
        "PATH",
        "HOME",
        "UV_INDEX_URL",
        "XDG_CONFIG_HOME",
        "SSL_CERT_FILE",
        "LANG",
    } <= set(env)
    for dropped in (
        "REAM_KEY",
        "ARTIFACTS_API",
        "MY_API_TOKEN",
        "SOME_SECRET",
        "DB_PASSWORD",
        "UV_PUBLISH_TOKEN",
        "UNRELATED",
    ):
        assert dropped not in env
    assert all("env" in kw for _, kw in updater.run.calls)


def test_the_installed_copy_is_asked_under_the_new_install_name(updater):
    """An update from any old name leaves the tool in a directory named `ream-artifacts`."""
    assert selfupdate._installed_level() == clientlevel.CLIENT_LEVEL
    python = [c[0] for c, _ in updater.run.calls if c[0].endswith("/python")]
    assert python == ["/tools/ream-artifacts/bin/python"]


def test_a_source_that_still_builds_the_old_name_is_asked_where_this_process_lives(
    updater, tmp_path, monkeypatch
):
    env = tmp_path / "tools" / "artifacts"
    env.mkdir(parents=True)
    monkeypatch.setattr(selfupdate.sys, "prefix", str(env))
    answers = iter(
        ["x", str(clientlevel.CLIENT_LEVEL)]
    )  # the first directory: no answer

    def run(command, **kwargs):
        done = updater.run(command, **kwargs)
        if command[0].endswith("/python"):
            done.stdout = next(answers) + "\n"
            done.returncode = 0 if done.stdout.strip() != "x" else 1
        return done

    monkeypatch.setattr(selfupdate.subprocess, "run", run)
    assert selfupdate._installed_level() == clientlevel.CLIENT_LEVEL
    python = [c[0] for c, _ in updater.run.calls if c[0].endswith("/python")]
    assert python == [
        "/tools/ream-artifacts/bin/python",
        "/tools/artifacts/bin/python",
    ]


def test_a_bare_argv0_is_looked_up_on_path_never_in_the_working_directory(
    updater, monkeypatch
):
    monkeypatch.setattr(selfupdate, "_ORIGINAL_ARGV", ["ream", "list"])
    selfupdate.on_response("GET", STALE)
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)
    assert updater.execs == [("/bin/ream", ["ream", "list"])]


def test_a_relative_or_unfindable_argv0_is_not_executed(updater, monkeypatch):
    for argv0 in ("./ream", "sub/ream"):
        selfupdate._stamp_path().unlink(missing_ok=True)
        monkeypatch.setattr(selfupdate, "_done", False)
        monkeypatch.setattr(selfupdate, "_ORIGINAL_ARGV", [argv0, "list"])
        selfupdate.on_response("GET", STALE)
    monkeypatch.setattr(selfupdate, "_done", False)
    monkeypatch.setattr(selfupdate, "_ORIGINAL_ARGV", ["ream", "list"])
    selfupdate._stamp_path().unlink(missing_ok=True)
    monkeypatch.setattr(
        selfupdate.shutil, "which", lambda n: None if n == "ream" else f"/bin/{n}"
    )
    selfupdate.on_response("GET", STALE)
    assert len(updater.run.installs) == 3, "each really installed"
    assert updater.execs == []
    assert selfupdate._GUARD not in selfupdate.os.environ


# ---- never wait on a prompt; say plainly when the source needs a login --------------


def test_the_install_never_waits_on_a_prompt(updater):
    selfupdate.on_response("GET", STALE)
    install = [kw for c, kw in updater.run.calls if c[:3] == ["uv", "tool", "install"]]
    assert install[0]["stdin"] is selfupdate.subprocess.DEVNULL
    assert install[0]["env"]["GIT_TERMINAL_PROMPT"] == "0"
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


@pytest.mark.parametrize(
    "stderr",
    [
        "fatal: could not read Username for 'https://forge.example': terminal prompts disabled",
        "remote: Authentication failed for 'https://forge.example/runcove/artifacts'",
        "error: HTTP status client error (401 Unauthorized) for url",
        "fatal: terminal prompts disabled",
    ],
)
def test_an_authentication_failure_says_the_source_needs_a_login(updater, stderr):
    updater.run.install_code = 1
    updater.run.install_stderr = stderr + " token=SEKRIT-CRED"
    selfupdate.on_response("GET", STALE)
    text = updater.out.getvalue()
    assert "needs a login on this machine" in text
    assert SOURCE in text
    assert " ".join(MAIN_COMMAND) in text
    assert "SEKRIT" not in text and "Username" not in text
    assert updater.execs == []


def test_another_failure_is_not_called_a_login_problem(updater):
    updater.run.install_code = 1
    updater.run.install_stderr = "error: no space left on device"
    selfupdate.on_response("GET", STALE)
    assert "login" not in updater.out.getvalue()
    assert "Run by hand" in updater.out.getvalue()


def test_a_login_failure_is_not_retried_within_the_hour(updater, monkeypatch):
    updater.run.install_code = 1
    updater.run.install_stderr = "fatal: could not read Username"
    selfupdate.on_response("GET", STALE)
    monkeypatch.setattr(selfupdate, "_done", False)
    selfupdate.on_response("GET", STALE)
    assert len(updater.run.installs) == 1


# ---- what is installed ----------------------------------------------------------------


def test_installed_commit_comes_from_the_receipt(tmp_path, monkeypatch):
    sha = "66eca1f0123456789abcdef0123456789abcdef0"
    _receipt(
        tmp_path,
        monkeypatch,
        '[tool]\nrequirements = [{ name = "ream", '
        f'git = "https://forge.example/runcove/artifacts?rev={sha}" }}]\n',
    )
    assert selfupdate.installed_commit() == sha
    _receipt(tmp_path, monkeypatch, None)
    (tmp_path / "toolenv" / "uv-receipt.toml").unlink(missing_ok=True)
    assert selfupdate.installed_commit() is None
    _receipt(
        tmp_path,
        monkeypatch,
        '[tool]\nrequirements = [{ name = "ream", directory = "/x" }]\n',
    )
    assert selfupdate.installed_commit() is None


@pytest.mark.parametrize("argv", [["--version"], ["version"]])
def test_ream_version_prints_version_level_and_commit(argv, monkeypatch, capsys):
    from ream import cli

    monkeypatch.setattr(selfupdate, "installed_commit", lambda: "abc1234def")
    monkeypatch.setattr(cli.plugin_cli, "load_or_exit", lambda: None)
    for name in ("REAM_KEY", "ARTIFACTS_KEY"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(SystemExit) as stop:
        cli.main(argv)
    assert stop.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("ream ")
    assert f"level {clientlevel.CLIENT_LEVEL}" in out
    assert "commit abc1234def" in out


def test_ream_version_without_a_known_commit(monkeypatch, capsys):
    from ream import cli

    monkeypatch.setattr(selfupdate, "installed_commit", lambda: None)
    monkeypatch.setattr(cli.plugin_cli, "load_or_exit", lambda: None)
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert "commit" not in capsys.readouterr().out


# ---- a tool installed with plug-in packages keeps them when it updates itself --------
#
# What uv 0.13.5 writes for `uv tool install --no-index --find-links <dir> --with X
# --with-executables-from X ream` (read from real installs into throwaway tool
# directories): `[tool].requirements` is the package first, then one entry per `--with`
# (`{ name = "X" }` for a name that resolves from the index, `{ name = "X", git = "<address>
# ?rev=<ref>" }` for a git address, `{ name = "X", path = "<file>" }` or `directory = ...` or
# `editable = "<dir>"` for a path); `--with-executables-from X` adds ANOTHER bare
# `{ name = "X" }` and puts X's console scripts in `entrypoints` with `from = "X"`; the index
# options (`no-index`, `find-links`) are the tool's, one set for all requirements.

PLUGIN = "https://forge.example/runcove/house-plugin"
SHA = "0123456789abcdef0123456789abcdef01234567"
HEAD = ["uv", "tool", "install", "--force", "--refresh"]
MAIN_REQ = f'{{ name = "ream", {GIT} }}'
INDEX_OPTIONS = f'no-index = true\nfind-links = ["{INDEX}"]'


def _tool_receipt(*extras, main=MAIN_REQ, executables_from=(), options=None):
    """A receipt for `main` and the given extra requirements (raw TOML tables), with console
    scripts from `executables_from` packages, and `[tool.options]` text when given."""
    requirements = ",\n".join(f"    {item}" for item in (main, *extras))
    scripts = [
        '    { name = "ream", install-path = "/h/.local/bin/ream", from = "ream" }'
    ]
    for package in executables_from:
        scripts.append(
            f'    {{ name = "{package}-cli", install-path = "/h/bin/{package}-cli", '
            f'from = "{package}" }}'
        )
    text = (
        f"[tool]\nrequirements = [\n{requirements},\n]\n"
        "entrypoints = [\n" + ",\n".join(scripts) + ",\n]\n"
    )
    if options:
        text += f"\n[tool.options]\n{options}\n"
    return text


def _update(updater, tmp_path, monkeypatch, text, headers=STALE):
    _receipt(tmp_path, monkeypatch, text)
    selfupdate.on_response("GET", headers)
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)
    return updater.run.installs


@pytest.mark.parametrize(
    "again",
    [
        (),
        ('{ name = "ream" }',),
        ('{ name = "artifacts" }',),
        ('{ name = "ream-artifacts" }',),
    ],
)
def test_a_tool_with_no_plugins_updates_exactly_as_before(
    updater, tmp_path, monkeypatch, again
):
    """The package alone, or named again (`--with-executables-from ream`): no extras."""
    installs = _update(updater, tmp_path, monkeypatch, _tool_receipt(*again))
    assert installs == [MAIN_COMMAND]


def test_an_unreadable_receipt_means_no_extras_and_the_update_goes_on(
    updater, tmp_path, monkeypatch
):
    _receipt(tmp_path, monkeypatch, "this is [not toml")
    monkeypatch.setenv("REAM_INSTALL_SOURCE", SOURCE)
    selfupdate.on_response("GET", STALE)
    assert updater.run.installs == [MAIN_COMMAND]
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


@pytest.mark.parametrize(
    "git, spec",
    [
        (f"{PLUGIN}?rev=main", f"git+{PLUGIN}@main"),
        (f"{PLUGIN}?rev={SHA}", f"git+{PLUGIN}@{SHA}"),
        (f"{PLUGIN}", f"git+{PLUGIN}"),
        (f"git+{PLUGIN}?rev=v2", f"git+{PLUGIN}@v2"),
        (f"{PLUGIN}?tag=v2", f"git+{PLUGIN}@v2"),
        (f"{PLUGIN}?branch=stable", f"git+{PLUGIN}@stable"),
    ],
)
def test_a_git_plugin_is_installed_again_from_its_recorded_address_and_ref(
    updater, tmp_path, monkeypatch, git, spec
):
    extra = f'{{ name = "house-plugin", git = "{git}" }}'
    installs = _update(updater, tmp_path, monkeypatch, _tool_receipt(extra))
    assert installs == [[*HEAD, "--with", spec, f"{SOURCE}@main"]]


def test_a_git_plugin_with_its_ref_in_a_key_of_its_own(updater, tmp_path, monkeypatch):
    extra = f'{{ name = "house-plugin", git = "{PLUGIN}", rev = "v3" }}'
    installs = _update(updater, tmp_path, monkeypatch, _tool_receipt(extra))
    assert installs == [[*HEAD, "--with", f"git+{PLUGIN}@v3", f"{SOURCE}@main"]]


def test_the_plugins_executables_are_asked_for_again(updater, tmp_path, monkeypatch):
    """`--with git+... --with-executables-from house-plugin`: uv records the package twice
    (the bare name from the second flag), and the console scripts `from = "house-plugin"`."""
    extras = (
        f'{{ name = "house-plugin", git = "{PLUGIN}?rev=main" }}',
        '{ name = "house-plugin" }',
    )
    installs = _update(
        updater,
        tmp_path,
        monkeypatch,
        _tool_receipt(*extras, executables_from=("house-plugin",)),
    )
    assert installs == [
        [
            *HEAD,
            "--with",
            f"git+{PLUGIN}@main",
            "--with-executables-from",
            "house-plugin",
            f"{SOURCE}@main",
        ]
    ]


def test_a_plugin_without_console_scripts_gets_no_executables_flag(
    updater, tmp_path, monkeypatch
):
    extra = f'{{ name = "house-plugin", git = "{PLUGIN}" }}'
    installs = _update(updater, tmp_path, monkeypatch, _tool_receipt(extra))
    assert installs and "--with-executables-from" not in installs[0]


@pytest.mark.parametrize("main", ["ream", "artifacts", "ream-artifacts"])
def test_a_plugin_from_the_tools_index_comes_from_the_same_index(
    updater, tmp_path, monkeypatch, main
):
    """Under an old name or the new one, the plug-ins go with the tool to `ream-artifacts`."""
    text = _tool_receipt(
        '{ name = "house-plugin" }',
        '{ name = "house-plugin" }',
        main=f'{{ name = "{main}" }}',
        executables_from=("house-plugin",),
        options=INDEX_OPTIONS,
    )
    installs = _update(updater, tmp_path, monkeypatch, text)
    assert installs == [
        [
            *INDEX_COMMAND[:-1],
            "--with",
            "house-plugin",
            "--with-executables-from",
            "house-plugin",
            "ream-artifacts",
        ]
    ]


def test_the_plugins_are_passed_back_again_when_the_old_tool_is_retired(
    updater, uv_tools, tmp_path, monkeypatch
):
    """The second install, the one that puts the commands back, is the first without
    `--refresh`: same plug-ins, same index, same name."""
    _old_tool(uv_tools)
    text = _tool_receipt(
        '{ name = "house-plugin" }',
        '{ name = "house-plugin" }',
        main='{ name = "ream" }',
        executables_from=("house-plugin",),
        options=INDEX_OPTIONS,
    )
    first, again = _update(updater, tmp_path, monkeypatch, text)
    assert "--with-executables-from" in again and "--with" in again
    assert again == [part for part in first if part != "--refresh"]
    assert again[-1] == "ream-artifacts" and "--no-index" in again


def test_a_plugin_that_cannot_be_repeated_still_stops_an_old_tool_from_moving(
    updater, uv_tools, tmp_path, monkeypatch
):
    """A plug-in from a local path stops the update, as before; nothing is uninstalled."""
    _old_tool(uv_tools)
    text = _tool_receipt(
        '{ name = "house-plugin", directory = "/home/x/house-plugin" }',
        main='{ name = "ream" }',
        options=INDEX_OPTIONS,
    )
    assert _update(updater, tmp_path, monkeypatch, text) == []
    assert updater.run.uninstalls == []


def test_a_plugins_version_and_extras_are_kept(updater, tmp_path, monkeypatch):
    text = _tool_receipt(
        '{ name = "house-plugin", specifier = ">=1.2,<2", extras = ["a", "b"] }',
        main='{ name = "ream" }',
        options=INDEX_OPTIONS,
    )
    installs = _update(updater, tmp_path, monkeypatch, text)
    assert installs == [
        [*INDEX_COMMAND[:-1], "--with", "house-plugin[a,b]>=1.2,<2", "ream-artifacts"]
    ]


def test_an_index_plugin_beside_a_git_package_keeps_the_receipts_index(
    updater, tmp_path, monkeypatch
):
    """The receipt says the install used `--no-index --find-links`, so the bare name has an
    index that is not PyPI; the new command keeps those options."""
    text = _tool_receipt('{ name = "house-plugin" }', options=INDEX_OPTIONS)
    installs = _update(updater, tmp_path, monkeypatch, text)
    assert installs == [
        [
            *HEAD,
            "--no-index",
            "--find-links",
            INDEX,
            "--with",
            "house-plugin",
            f"{SOURCE}@main",
        ]
    ]


@pytest.mark.parametrize("key", ["path", "directory", "editable"])
def test_a_plugin_from_a_local_path_stops_the_update(
    updater, tmp_path, monkeypatch, key
):
    """What is at a local path now is not what was installed: building it again would run
    code nobody chose. The tool prints the line to run by hand instead."""
    where = tmp_path / "house-plugin"
    where.mkdir()
    extra = f'{{ name = "house-plugin", {key} = "{where}" }}'
    installs = _update(updater, tmp_path, monkeypatch, _tool_receipt(extra))
    assert installs == []
    assert updater.run.calls == []
    assert "/api/v1/agents.txt" in updater.out.getvalue()


def test_several_plugins_keep_the_receipts_order(updater, tmp_path, monkeypatch):
    extras = (
        f'{{ name = "other", git = "{PLUGIN}-other?rev=v1" }}',
        f'{{ name = "house-plugin", git = "{PLUGIN}?rev=main" }}',
    )
    installs = _update(
        updater,
        tmp_path,
        monkeypatch,
        _tool_receipt(*extras, executables_from=("house-plugin", "other")),
    )
    assert installs == [
        [
            *HEAD,
            "--with",
            f"git+{PLUGIN}-other@v1",
            "--with",
            f"git+{PLUGIN}@main",
            "--with-executables-from",
            "other",
            "--with-executables-from",
            "house-plugin",
            f"{SOURCE}@main",
        ]
    ]


def test_the_setting_still_chooses_the_package_and_the_plugins_ride_along(
    updater, tmp_path, monkeypatch
):
    extra = f'{{ name = "house-plugin", git = "{PLUGIN}?rev=main" }}'
    _receipt(tmp_path, monkeypatch, _tool_receipt(extra))
    monkeypatch.setenv("REAM_INSTALL_SOURCE", "git+https://env.example/b")
    selfupdate.on_response("GET", STALE)
    assert updater.run.installs == [
        [*HEAD, "--with", f"git+{PLUGIN}@main", "git+https://env.example/b@main"]
    ]
    selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)


def test_the_opt_out_prints_the_whole_command_with_the_plugins(
    updater, tmp_path, monkeypatch
):
    extra = f'{{ name = "house-plugin", git = "{PLUGIN}?rev=main" }}'
    _receipt(tmp_path, monkeypatch, _tool_receipt(extra))
    monkeypatch.setenv("REAM_NO_SELF_UPDATE", "1")
    selfupdate.on_response("GET", STALE)
    assert updater.run.calls == []
    line = " ".join([*HEAD, "--with", f"git+{PLUGIN}@main", f"{SOURCE}@main"])
    assert line in updater.out.getvalue()


def test_a_failed_update_prints_the_whole_command_with_the_plugins(
    updater, tmp_path, monkeypatch
):
    extra = f'{{ name = "house-plugin", git = "{PLUGIN}?rev=main" }}'
    _receipt(tmp_path, monkeypatch, _tool_receipt(extra))
    updater.run.install_code = 1
    selfupdate.on_response("GET", STALE)
    line = " ".join([*HEAD, "--with", f"git+{PLUGIN}@main", f"{SOURCE}@main"])
    assert "Run by hand: " + line in updater.out.getvalue()
    assert updater.execs == []


@pytest.mark.parametrize(
    "extra, options",
    [
        # a name with no source of its own and no index of its own: a bare name would ask
        # the public index, where an unrelated package of the name may be
        ('{ name = "house-plugin" }', None),
        ('{ name = "house-plugin" }', "x = 1"),
        ('{ name = "house-plugin", specifier = ">=1" }', None),
        ('{ name = "house-plugin" }', f'find-links = ["{INDEX}"]'),
        ('{ name = "house-plugin" }', f'no-index = false\nfind-links = ["{INDEX}"]'),
        ('{ name = "house-plugin" }', "no-index = true"),
        ('{ name = "house-plugin" }', 'no-index = true\nfind-links = ["/srv/wheels"]'),
        (
            '{ name = "house-plugin" }',
            'no-index = true\nfind-links = ["http://remote.example/tools/"]',
        ),
        # a source that is not a plain https git address
        ('{ name = "house-plugin", git = "http://forge.example/x" }', None),
        ('{ name = "house-plugin", git = "ssh://git@forge.example/x" }', None),
        ('{ name = "house-plugin", git = "file:///srv/git/x" }', None),
        ('{ name = "house-plugin", git = "git://forge.example/x" }', None),
        ('{ name = "house-plugin", git = "https://u:p@forge.example/x" }', None),
        ('{ name = "house-plugin", git = "https://forge.example/../x" }', None),
        ('{ name = "house-plugin", git = "https://forge.example/x y" }', None),
        (f'{{ name = "house-plugin", git = "{PLUGIN}?rev=a b" }}', None),
        (f'{{ name = "house-plugin", git = "{PLUGIN}?rev=a&tag=b" }}', None),
        (f'{{ name = "house-plugin", git = "{PLUGIN}?rev=--evil" }}', None),
        (f'{{ name = "house-plugin", git = "{PLUGIN}?subdirectory=sub" }}', None),
        (f'{{ name = "house-plugin", git = "{PLUGIN}", subdirectory = "sub" }}', None),
        (f'{{ name = "house-plugin", git = "{PLUGIN}", lfs = true }}', None),
        (f'{{ name = "house-plugin", git = "{PLUGIN}#egg=x" }}', None),
        (f'{{ name = "house-plugin", git = "{PLUGIN}", rev = "a b" }}', None),
        # other sources, or keys this code does not know how to repeat
        ('{ name = "house-plugin", url = "https://x.example/p.whl" }', None),
        ('{ name = "house-plugin", index = "https://x.example/simple" }', None),
        ('{ name = "house-plugin", marker = "sys_platform == \'linux\'" }', None),
        ('{ name = "house-plugin", specifier = "@ https://evil.example/x.whl" }', None),
        ('{ name = "house-plugin", specifier = ">=1; os_name == \'nt\'" }', None),
        ('{ name = "house-plugin", extras = ["a b"] }', None),
        ('{ name = "house-plugin", extras = "a" }', None),
        ('{ name = "house plugin" }', None),
        ('{ name = "-evil" }', None),
        (f'{{ git = "{PLUGIN}" }}', None),
        ('"house-plugin"', None),
        # a local path, an editable directory, malformed or not: never built again
        ('{ name = "house-plugin", path = "relative/p.whl" }', None),
        ('{ name = "house-plugin", path = "--evil" }', None),
        ('{ name = "house-plugin", path = "/nonexistent/dir/p.whl" }', None),
        ('{ name = "house-plugin", directory = "/nonexistent/dir" }', None),
        ('{ name = "house-plugin", editable = "/nonexistent/dir" }', None),
        ('{ name = "house-plugin", path = "/tmp/../etc/x.whl" }', None),
        ('{ name = "house-plugin", path = 5 }', None),
        ('{ name = "house-plugin", editable = true }', None),
        # two sources for one package
        (
            (
                f'{{ name = "house-plugin", git = "{PLUGIN}" }},\n'
                f'    {{ name = "house-plugin", git = "{PLUGIN}-fork" }}'
            ),
            None,
        ),
    ],
)
def test_a_plugin_whose_source_cannot_be_repeated_safely_stops_the_update(
    updater, tmp_path, monkeypatch, extra, options
):
    """Not updating keeps the plug-in; a reinstall without it would lose its commands. The
    tool prints the line to run by hand and carries on as it is."""
    text = _tool_receipt(extra, options=options)
    installs = _update(updater, tmp_path, monkeypatch, text)
    assert installs == []
    assert updater.run.calls == []
    assert updater.execs == []
    out = updater.out.getvalue()
    assert "/api/v1/agents.txt" in out
    assert "uv tool install" not in out
    assert "evil" not in out


def test_one_bad_plugin_among_good_ones_stops_the_update(
    updater, tmp_path, monkeypatch
):
    extras = (
        f'{{ name = "good-one", git = "{PLUGIN}?rev=main" }}',
        '{ name = "bad-one", url = "https://x.example/p.whl" }',
    )
    installs = _update(updater, tmp_path, monkeypatch, _tool_receipt(*extras))
    assert installs == []
    assert updater.run.calls == []
    assert "bad-one" in updater.out.getvalue()


def test_the_line_for_a_plugin_that_cannot_be_repeated_names_it_and_says_to_add_it_back(
    updater, tmp_path, monkeypatch
):
    extra = '{ name = "house-plugin", url = "https://x.example/p.whl" }'
    _update(updater, tmp_path, monkeypatch, _tool_receipt(extra))
    out = updater.out.getvalue()
    assert "house-plugin" in out
    assert "--with" in out
    assert "/api/v1/agents.txt" in out


def test_a_plugin_that_cannot_be_repeated_stops_the_update_with_a_setting_too(
    updater, tmp_path, monkeypatch
):
    """The setting names the package's source; it says nothing about the plug-ins."""
    _receipt(
        tmp_path,
        monkeypatch,
        _tool_receipt('{ name = "house-plugin", url = "https://x.example/p.whl" }'),
    )
    monkeypatch.setenv("REAM_INSTALL_SOURCE", SOURCE)
    selfupdate.on_response("GET", STALE)
    assert updater.run.calls == []
    assert "house-plugin" in updater.out.getvalue()


def test_the_opt_out_with_a_plugin_that_cannot_be_repeated_runs_nothing(
    updater, tmp_path, monkeypatch
):
    _receipt(
        tmp_path,
        monkeypatch,
        _tool_receipt('{ name = "house-plugin", url = "https://x.example/p.whl" }'),
    )
    monkeypatch.setenv("REAM_NO_SELF_UPDATE", "1")
    selfupdate.on_response("GET", STALE)
    assert updater.run.calls == []
    assert "house-plugin" in updater.out.getvalue()


def test_the_servers_note_is_not_offered_to_a_tool_with_plugins(
    updater, tmp_path, monkeypatch
):
    """`uv tool install --force <note>` would drop the plug-ins: the manual line leaves it out."""
    note = "git+https://forge.example/runcove/artifacts"
    _receipt(
        tmp_path,
        monkeypatch,
        _tool_receipt(
            '{ name = "house-plugin", url = "https://x.example/p.whl" }',
            main='{ name = "ream", directory = "/home/x/artifacts" }',
        ),
    )
    selfupdate.on_response(
        "GET",
        {**STALE, "x-ream-install-source": note},
        "https://forge.example/api/v1/x",
    )
    assert updater.run.calls == []
    out = updater.out.getvalue()
    assert "forge.example/runcove" not in out
    assert "house-plugin" in out


# ---- a key that came on a descriptor survives the restart (runcove-5t3oj.224) ----

FD_KEY = "art_" + "D" * 40  # shape-valid dummy


def _spent_key_fd():
    """A descriptor whose key the client has already read, as at the moment of a restart."""
    read_fd, write_fd = os.pipe()
    os.write(write_fd, FD_KEY.encode())
    os.close(write_fd)
    assert client._read_key_fd(read_fd) == FD_KEY
    return read_fd


def test_the_restarted_command_can_read_the_key_from_the_same_descriptor(
    updater, monkeypatch
):
    fd = _spent_key_fd()
    read_again = []
    monkeypatch.setattr(
        selfupdate.os,
        "execv",
        lambda *a: read_again.append((os.get_inheritable(fd), os.read(fd, 1000))),
    )
    try:
        selfupdate.on_response("GET", STALE)
    finally:
        os.close(fd)
        selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)
    assert read_again == [(True, FD_KEY.encode())]


def test_a_key_that_cannot_be_handed_on_means_no_restart(updater, monkeypatch):
    fd = _spent_key_fd()

    def no_pipe():
        raise OSError("too many open files")

    monkeypatch.setattr(selfupdate.os, "pipe", no_pipe)
    try:
        selfupdate.on_response("GET", STALE)
    finally:
        os.close(fd)
        selfupdate.os.environ.pop("REAM_SELF_UPDATED", None)
    assert updater.execs == []
    said = updater.out.getvalue()
    assert "run the command again to use the new tool" in said
    assert FD_KEY not in said


_RESTARTS = """
import os, sys
from ream import client, clientlevel, selfupdate
key = client._read_key_fd(int(sys.argv[1]))
if not os.environ.get("REAM_SELF_UPDATED"):
    class Done:
        returncode, stdout, stderr = 0, "", ""
    selfupdate._run = lambda command: Done()
    selfupdate._installed_level = lambda: clientlevel.CLIENT_LEVEL
    selfupdate._retire_old_tools = lambda command: ("", True)
    selfupdate._ORIGINAL_ARGV = [sys.executable, *sys.argv]
    selfupdate.on_response("GET", {"x-ream-client-outdated": "true"})
    sys.exit("did not restart")
print("restarted with the key" if key == "art_" + "D" * 40 else "wrong key")
"""


def test_a_real_restart_keeps_the_key_from_the_wrappers_pipe(tmp_path):
    script = tmp_path / "tool.py"
    script.write_text(_RESTARTS)
    read_fd, write_fd = os.pipe()
    os.write(write_fd, FD_KEY.encode() + b"\n")
    os.close(write_fd)
    env = {
        "PATH": os.environ["PATH"],
        "PYTHONPATH": str(Path(client.__file__).parents[1]),
        "XDG_STATE_HOME": str(tmp_path),
        "REAM_INSTALL_SOURCE": SOURCE,
    }
    try:
        done = subprocess.run(  # noqa: S603 -- our own Python and script
            [sys.executable, str(script), str(read_fd)],
            pass_fds=[read_fd],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    finally:
        os.close(read_fd)
    assert done.stdout == "restarted with the key\n", done.stderr
    assert FD_KEY not in done.stderr
