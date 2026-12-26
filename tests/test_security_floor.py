"""The check that a change to a listed path has the security reviewer's approval
(.forgejo/scripts/security-floor.py), against a real HTTP server standing in for the forge and
real git repositories, and the workflow's own shell run as it is written."""

import importlib.util
import json
import os
import re
import subprocess
import sys
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".forgejo" / "scripts" / "security-floor.py"
WORKFLOW = ROOT / ".forgejo" / "workflows" / "security-floor.yml"
spec = importlib.util.spec_from_file_location("security_floor", SCRIPT)
floor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(floor)

LIST = b"# a comment\n\nsrc/keys.py\n**/*.pem\n.forgejo/**\n"
POLICY = "c" * 40


def _git(cwd, *args):
    return subprocess.run(  # noqa: S603 -- git, on this test's own repositories
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
        + ["-c", "commit.gpgsign=false", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class Forge:
    """`acme/hub` with one pull request, 7, from the branch `topic`, and the forge's answers."""

    def __init__(self, tmp_path):
        self.work = tmp_path / "work"
        self.work.mkdir()
        _git(self.work, "init", "-q", "-b", "main")
        self.commit("README", "one")
        _git(self.work, "switch", "-q", "-c", "topic")
        self.list, self.reviews, self.timeline = LIST, [], [{"id": 1}, {"id": 2}]
        self.pull, self.statuses, self.posts, self.asked = {}, {}, [], []
        self.down = ()  # paths answered with a 500
        self.flaky = 0  # how many answers fail before one works
        self.cut = 0  # how many answers end before their Content-Length
        forge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _answer(self, code, body=b"", **headers):
                self.send_response(code)
                for name, value in headers.items():
                    self.send_header(name, value)
                short = forge.cut > 0
                forge.cut -= short
                self.send_header("Content-Length", str(len(body) + short))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                forge.answer(self)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert self.headers["Authorization"] == "token job-token"
                sha = urlsplit(self.path).path.rsplit("/", 1)[1]
                forge.posts.append((sha, body))
                forge.statuses[sha] = body["state"]
                self._answer(201, b"{}")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(
            target=self.server.serve_forever, args=(0.02,), daemon=True
        ).start()

    def answer(self, h):
        url = urlsplit(h.path)
        path, query = url.path.removeprefix("/api/v1/repos/"), parse_qs(url.query)
        self.asked.append(path)
        if self.flaky:
            self.flaky -= 1
            return h._answer(502)
        if any(part in path for part in self.down):
            return h._answer(500)
        policy = path.startswith("acme/policy/")
        wants = "token floor-token" if policy else "token job-token"
        if h.headers["Authorization"] != wants:
            return h._answer(404)
        first = query.get("page", ["1"]) == ["1"]
        if path == "acme/policy/branches/main":
            body = {"commit": {"id": POLICY}}
        elif path == "acme/policy/raw/lists/hub.txt" and query["ref"] == [POLICY]:
            return h._answer(200, self.list)
        elif path == "acme/hub/pulls/7":
            body = self.row()
        elif path == "acme/hub/pulls":
            other = {**self.row(), "number": 8, "base": {"ref": "release"}}
            body = [self.row(), other] if first else []
        elif path == "acme/hub/pulls/7/reviews":
            body = self.reviews if first else []
        elif path == "acme/hub/issues/7/timeline":
            body = self.timeline
        elif path == f"acme/hub/commits/{self.head}/status":
            mine = {"context": floor.CONTEXT, "status": self.statuses.get(self.head)}
            rows = [{"context": "ci / test (push)", "status": "success"}]
            rows += [mine] if self.head in self.statuses else []
            body = {"statuses": rows if first else []}
        elif path == "acme/hub/moved":
            return h._answer(302, Location="/api/v1/repos/acme/hub/pulls/7")
        else:
            return h._answer(404)
        return h._answer(200, json.dumps(body).encode())

    def row(self):
        repo = {"full_name": "acme/hub"}
        return {
            "number": 7,
            "base": {"ref": "main", "repo": repo},
            "head": {"sha": self.head, "repo": repo},
            **self.pull,
        }

    def commit(self, path, text="x"):
        file = self.work / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        _git(self.work, "add", "-A")
        _git(self.work, "commit", "-q", "-m", path)

    @property
    def head(self):
        return _git(self.work, "rev-parse", "refs/heads/topic")

    def review(self, state="APPROVED", commit=None, login="reviewer", dismissed=False):
        self.reviews.append(
            {
                "id": len(self.reviews) + 1,
                "state": state,
                "commit_id": commit or self.head,
                "user": {"login": login},
                "dismissed": dismissed,
            }
        )

    def env(self, **over):
        return {
            "SERVER_URL": f"http://127.0.0.1:{self.server.server_port}",
            "REPO": "acme/hub",
            "PR": "7",
            "HEAD_SHA": self.head,
            "JOB_TOKEN": "job-token",
            "GIT_DIR": str(self.work / ".git"),
            "FLOOR_REPO": "acme/policy",
            "FLOOR_PATH": "lists/hub.txt",
            "FLOOR_TOKEN": "floor-token",
            "FLOOR_APPROVER": "reviewer",
            **over,
        }


@pytest.fixture
def forge(tmp_path, monkeypatch):
    monkeypatch.setattr(floor.time, "sleep", lambda s: None)
    f = Forge(tmp_path)
    # The heads are in the repository already; how they are fetched is the workflow test's.
    monkeypatch.setattr(floor, "fetch", lambda env, pr: None)
    yield f
    f.server.shutdown()


@pytest.fixture
def check(forge, capsys):
    """Runs the script as the workflow does: (exit code, what it printed)."""

    def run(mode="approval", **over):
        code = floor.main([mode], forge.env(**over))
        out = capsys.readouterr().out
        sys.stderr.write(out)  # so a failing test shows what the check said
        return code, out

    return run


def test_red_while_the_approval_is_missing(forge, check):
    forge.commit("src/keys.py")
    code, out = check()
    assert code == 1 and "reviewer must approve" in out and "src/keys.py" in out
    forge.review(login="somebody-else")
    assert check()[0] == 1


def test_green_for_a_change_that_touches_nothing_on_the_list(forge, check):
    forge.commit("src/other.py")
    code, out = check()
    assert code == 0 and "no changed path" in out
    assert not [p for p in forge.asked if p.endswith("/reviews")], "nobody is asked"


def test_a_late_approval_turns_it_green_without_a_push(forge, check):
    """The run on the push was red. The approval comes later, starts no run, and the next sweep
    posts the check's own status as passed, at that very head."""
    forge.commit("src/keys.py")
    assert check()[0] == 1
    forge.statuses[forge.head] = "failure"  # as the forge posts it for a red run
    assert check("sweep")[0] == 0 and forge.posts == [], "nothing new, nothing posted"
    forge.review()
    assert check("sweep")[0] == 0
    [(sha, body)] = forge.posts
    assert (sha, body["state"]) == (forge.head, "success")
    assert body["context"] == "security-floor / approval (pull_request_target)"
    assert check("sweep")[0] == 0 and len(forge.posts) == 1, "said once"
    assert check()[0] == 0, "and a run on the pull request agrees"


@pytest.mark.parametrize("down", ["policy/branches", "policy/raw", "hub/pulls/7"])
def test_red_when_the_forge_cannot_be_asked(forge, check, down):
    forge.commit("src/keys.py")
    forge.review()
    assert check()[0] == 0
    forge.down = (down,)
    code, out = check()
    assert code == 1 and "did not answer" in out


def test_red_when_nothing_answers_at_all(forge, check):
    forge.commit("src/other.py")
    code, out = check(SERVER_URL="http://127.0.0.1:1")
    assert code == 1 and "did not answer" in out


def test_one_bad_answer_is_asked_again(forge, check):
    forge.commit("src/other.py")
    forge.flaky = 2
    assert check()[0] == 0


def test_an_answer_cut_short_is_asked_again(forge, check):
    """`http.client.IncompleteRead` is not an OSError: it used to end the script, a sweep for
    every pull request after it too."""
    forge.commit("src/other.py")
    forge.cut = 2
    assert check()[0] == 0
    forge.cut = 1000
    code, out = check()
    assert code == 1 and "did not answer" in out


class _Git:
    """Stands in for `subprocess.run`: one git command ends with a code of its own `times` times."""

    def __init__(self, monkeypatch, command, code, times):
        self.left, self.real, self.runs = times, subprocess.run, 0

        def run(cmd, **kwargs):
            if "--git-dir" in cmd and command in cmd:
                self.runs += 1
                if self.left:
                    self.left -= 1
                    said = b"fatal: SAID-BY-GIT\n"
                    return subprocess.CompletedProcess(cmd, code, b"", said)
            return self.real(cmd, **kwargs)

        monkeypatch.setattr(floor.subprocess, "run", run)


@pytest.mark.parametrize("command", ["merge-base", "merge-tree", "diff"])
@pytest.mark.parametrize("code", [128, -9])
def test_git_failing_by_chance_is_tried_again_and_logged(
    forge, check, monkeypatch, command, code
):
    forge.commit("src/keys.py")
    forge.review()
    _Git(monkeypatch, command, code, 1)
    got, out = check()
    assert got == 0
    assert f"git {command} ended with {code}: 'fatal: SAID-BY-GIT'" in out


@pytest.mark.parametrize("command", ["merge-base", "merge-tree", "diff"])
def test_git_that_keeps_failing_is_red_also_in_a_sweep(
    forge, check, monkeypatch, command
):
    """Never left as it was: an old green must not outlive a change nobody can read."""
    forge.commit("src/keys.py")
    forge.review()
    forge.statuses[forge.head] = "success"
    git = _Git(monkeypatch, command, 128, 1000)
    code, out = check()
    assert code == 1 and f"git {command} failed 3 times (exit code 128)" in out
    assert git.runs == 3
    check("sweep")
    assert [body["state"] for _, body in forge.posts] == ["failure"]


def test_a_branch_that_shares_nothing_with_main_is_red_at_once(forge, check):
    _git(forge.work, "switch", "-q", "--orphan", "fresh")
    forge.commit("src/other.py")
    _git(forge.work, "branch", "-q", "-f", "topic", "fresh")
    code, out = check()
    assert code == 1 and "no commit in common with main" in out
    assert "ended with" not in out


@pytest.mark.parametrize("name", ["FLOOR_REPO", "FLOOR_TOKEN", "FLOOR_APPROVER"])
def test_red_while_a_setting_is_missing(forge, check, name):
    forge.commit("src/other.py")
    code, out = check(**{name: ""})
    assert code == 1 and name in out


def test_a_push_makes_the_approval_stale(forge, check):
    forge.commit("src/keys.py")
    forge.review()
    assert check()[0] == 0
    forge.commit("src/other.py")
    assert check()[0] == 1


@pytest.mark.parametrize("why", ["withdrawn", "dismissed"])
def test_an_approval_taken_back_turns_it_red_again(forge, check, why):
    forge.commit("src/keys.py")
    forge.review()
    check("sweep")
    if why == "withdrawn":
        forge.review("REQUEST_CHANGES")
    else:
        forge.reviews[0]["dismissed"] = True
    assert check()[0] == 1
    check("sweep")
    assert [body["state"] for _, body in forge.posts] == ["success", "failure"]


def test_a_dismissal_brings_no_older_approval_back(forge, check):
    forge.commit("src/keys.py")
    forge.review()
    forge.review("REQUEST_CHANGES", dismissed=True)
    assert check()[0] == 1


def test_the_sweep_leaves_what_it_cannot_judge_and_fails(forge, check):
    forge.commit("src/keys.py")
    forge.review()
    check("sweep")
    forge.down = ("/reviews",)
    code, out = check("sweep")
    assert code == 1 and "left as it is" in out
    assert len(forge.posts) == 1 and forge.statuses[forge.head] == "success"


def test_the_sweep_judges_only_pull_requests_into_main(forge, check):
    forge.commit("src/other.py")
    assert check("sweep")[0] == 0
    assert "acme/hub/pulls/8" not in forge.asked and len(forge.posts) == 1


def test_moving_a_listed_file_away_counts(forge, check):
    _git(forge.work, "switch", "-q", "main")
    forge.commit("src/keys.py", "a long enough text to be seen as a rename\n" * 5)
    _git(forge.work, "switch", "-q", "topic")
    _git(forge.work, "merge", "-q", "--ff-only", "main")
    _git(forge.work, "mv", "src/keys.py", "src/elsewhere.py")
    _git(forge.work, "commit", "-q", "-m", "move")
    code, out = check()
    assert code == 1 and "src/keys.py" in out


def test_a_pull_request_that_was_another_one_is_red(forge, check):
    forge.commit("src/keys.py")
    forge.review()
    forge.timeline = [{"id": 1}, {"id": 2, "type": "change_target_branch"}]
    assert check()[0] == 1
    forge.timeline = [{"id": 1}]  # cut short: it cannot show that nothing was changed
    assert check()[0] == 1


@pytest.mark.parametrize("case", ["fork", "another base", "a newer push"])
def test_only_a_branch_here_into_main_at_this_head(forge, check, case):
    forge.commit("src/other.py")
    repo = {"full_name": "acme/hub"}
    forge.pull = {
        "fork": {"head": {"sha": forge.head, "repo": {"full_name": "eve/hub"}}},
        "another base": {"base": {"ref": "release", "repo": repo}},
        "a newer push": {"head": {"sha": "d" * 40, "repo": repo}},
    }[case]
    assert check(HEAD_SHA=forge.head)[0] == 1


def test_a_conflict_with_main_is_red(forge, check):
    forge.commit("README", "theirs")
    _git(forge.work, "switch", "-q", "main")
    forge.commit("README", "ours")
    code, out = check()
    assert code == 1 and "conflicts with main" in out
    assert "ended with" not in out, "git's answer, not its trouble: asked once"


@pytest.mark.parametrize(
    "body", [b"", b"# only a comment\n", b"src/keys.py", b"\xef\xbb\xbfa\n", b"\xff\n"]
)
def test_a_list_that_cannot_be_trusted_is_red(forge, check, body):
    forge.commit("src/other.py")
    forge.list = body
    assert check()[0] == 1


def test_a_line_in_the_wrong_form_lists_every_path(forge, check):
    forge.commit("src/other.py")
    forge.list = b"src/keys.py\n!src/other.py\n"
    assert check()[0] == 1
    forge.review()
    assert check()[0] == 0


@pytest.mark.parametrize(
    "wrong", ["!private/zebra", "private//zebra", "a**zebra", "[z]ebra"]
)
def test_the_log_names_a_wrong_line_by_its_number_and_never_quotes_the_list(
    forge, check, wrong
):
    forge.commit("src/other.py")
    forge.list = f"# zebra\nzebra/fine\n\n{wrong}\nsrc/keys.py\n{wrong}\n".encode()
    code, said = check()[:2]
    assert code == 1 and "wrong form at line 4, 6," in said
    assert "zebra" not in said and "ebra" not in said


@pytest.mark.parametrize(
    ("glob", "path", "hit"),
    [
        ("a/b.py", "a/b.py", True),
        ("a/b.py", "x/a/b.py", False),
        ("a/*.py", "a/c/b.py", False),
        ("**/*.pem", "k.pem", True),
        ("**/*.pem", "a/b/k.pem", True),
        ("a/**", "a/b/c", True),
        ("a/", "ab", False),
        ("a?c", "a/c", False),
        ("a.c", "abc", False),
        ("a/**/z", "a/z", True),
        ("a", "a\n", False),
    ],
)
def test_a_glob_matches_as_documented(glob, path, hit):
    assert bool(floor.pattern(glob).match(path)) is hit


def test_a_token_follows_no_redirect(forge):
    with pytest.raises(floor.Unanswered, match="302"):
        floor.call(
            f"{forge.env()['SERVER_URL']}/api/v1/repos/acme/hub/moved", "job-token"
        )


# ---- the workflow


def _jobs():
    """The workflow's text before its jobs, and each job's (no YAML reader among the test tools)."""
    head, _, rest = WORKFLOW.read_text().partition("\njobs:\n")
    parts = re.split(r"(?m)^  (\w+):\n", rest)
    return head, dict(zip(parts[1::2], parts[2::2], strict=True))


def test_the_status_it_posts_is_the_one_the_job_has():
    head, jobs = _jobs()
    assert set(jobs) == {"approval", "sweep"}
    assert not re.search(r"(?m)^    name:", jobs["approval"])
    [name] = re.findall(r"(?m)^name: (.+)$", head)
    assert floor.CONTEXT == f"{name} / approval (pull_request_target)"
    assert re.search(r"(?m)^  pull_request_target:\n.*\n    branches: \[main\]$", head)
    assert re.search(r"(?m)^  schedule:$", head), (
        "a late approval needs a run nobody has to start"
    )


def test_only_the_sweep_may_write_and_no_newer_one_cancels_it():
    head, jobs = _jobs()
    assert "statuses: write" not in head + jobs["approval"]
    assert re.search(r"(?m)^permissions:\n  contents: read\n\n", head)
    assert (
        "    permissions:\n      contents: read\n      statuses: write\n"
        in jobs["sweep"]
    )
    [cancel] = re.findall(r"(?m)^  cancel-in-progress: (.+)$", head)
    assert cancel == "${{ github.event_name == 'pull_request_target' }}"


@pytest.mark.parametrize("mode", ["approval", "sweep"])
def test_the_workflow_runs_mains_copy_of_the_script(tmp_path, mode):
    """The step's own shell, against a repository on disk whose branch replaces the script: what
    runs is main's, and a run that is not main's is refused."""
    work = tmp_path / "acme" / "hub.git"
    work.mkdir(parents=True)
    _git(work, "init", "-q", "-b", "main")
    script = work / ".forgejo" / "scripts" / "security-floor.py"
    script.parent.mkdir(parents=True)
    script.write_text("import os,sys;print('main', sys.argv[1], os.environ['GIT_DIR'])")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "main")
    main = _git(work, "rev-parse", "HEAD")
    _git(work, "switch", "-q", "-c", "topic")
    script.write_text("print('the branch')")
    _git(work, "commit", "-q", "-am", "topic")
    topic = _git(work, "rev-parse", "HEAD")
    _git(work, "update-ref", "refs/pull/7/head", topic)
    shell = textwrap.dedent(_jobs()[1][mode].split("        run: |\n")[1])

    def run(**over):
        temp = tmp_path / f"runner{len(list(tmp_path.iterdir()))}"
        temp.mkdir()
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(temp),
            "RUNNER_TEMP": str(temp),
            "SERVER_URL": tmp_path.as_uri(),
            "REPO": "acme/hub",
            "PR": "7",
            "JOB_TOKEN": "job-token",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_SHA": main,
            **over,
        }
        done = subprocess.run(  # noqa: S603 -- the workflow's own step, as committed
            ["/bin/bash", "-c", shell],
            check=False,
            env=env,
            capture_output=True,
            text=True,
        )
        return done.returncode, done.stdout

    code, out = run()
    assert code == 0 and out.startswith(f"main {mode} "), out
    assert run(GITHUB_REF="refs/heads/topic")[0] == 1
    assert run(GITHUB_SHA=topic)[0] != 0
    assert run(SERVER_URL=(tmp_path / "nowhere").as_uri())[0] != 0


def test_the_sweep_fetches_a_head_as_data(tmp_path):
    work = tmp_path / "acme" / "hub.git"
    work.mkdir(parents=True)
    _git(work, "init", "-q", "-b", "main")
    _git(work, "commit", "-q", "--allow-empty", "-m", "one")
    head = _git(work, "rev-parse", "HEAD")
    _git(work, "update-ref", "refs/pull/7/head", head)
    bare = tmp_path / "bare.git"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    floor.fetch(
        {
            "GIT_DIR": str(bare),
            "SERVER_URL": tmp_path.as_uri(),
            "REPO": "acme/hub",
            "JOB_TOKEN": "job-token",
        },
        7,
    )
    assert _git(bare, "rev-parse", "refs/pull/7/head") == head
    assert "job-token" not in (bare / "config").read_text()
