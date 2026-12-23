#!/usr/bin/env python3
"""prior-pass.py: may a push to main skip the test jobs? (runcove-5t3oj.208)

    python3 -I .forgejo/scripts/prior-pass.py              the `prior-pass` job of ci.yml
    python3 -I .forgejo/scripts/prior-pass.py --selftest   offline, canned forge answers

A branch that is up to date with main merges to its own tree, so main's push run tests exactly the
tree a `ci/*` branch run already tested. This asks the forge whether a run of this workflow on a `ci/*` branch passed the
full gate for a commit with the SAME GIT TREE as the one pushed (a rebase changes the sha, never
the tree). Only then it writes `skip=true` to $GITHUB_OUTPUT; ci.yml's test jobs skip on it and the
`test` and `fast-gate` jobs accept that.

THE TREE. Forgejo answers `/git/commits/<sha>` with the COMMIT sha as `tree.sha` (and `/git/trees/<commit>` with
the commit sha as `sha`), so those fields are no tree digest. The tree id is computed here from the root tree's
entries (`/git/trees/<commit>`: path, mode, type and sha of each, which are real content hashes) the way git
hashes a tree, and for the pushed commit it must equal `git rev-parse <sha>^{tree}` from the job's checkout
(env PRIOR_LOCAL_TREE), else the answer is "run": that proves the reconstruction on every real call.

FAIL CLOSED: `skip=true` is written only on a positive, fully asserted match. Any error (no token,
network, timeout, HTTP status, unparseable or unexpected JSON, a missing field), anything that is
not a push to refs/heads/main, and any doubt writes `skip=false` (the full suite runs, as before).
The script never exits non-zero for an answer it could not get.

A run counts only when ALL of these hold: workflow ci.yml, event push, branch `ci/...` (never main,
so a skipped main run can never vouch for another), run status success, its commit's tree equal to
ours, and its jobs (latest attempt of each name) hold a `test` job (the gate) with status success,
at least one `lint (..)` (a leg of its matrix: `lint (ggshield)`, `lint (runner-guard)`, `lint (rest)`), one
`scaling (..)`, one `postgres (..)`, one `sqlite (..)` (the suite's three kinds, `scaling (1)` to `scaling (3)`, `postgres (1)` to
`postgres (3)`, `sqlite (1)` to `sqlite (3)`), one `browser (..)` (`browser (1)` to `browser (7)`), and the `smoke` and `fast-gate` jobs, every one of those success:
one failed, skipped or cancelled leg anywhere, or a whole group absent, and the answer is "run".

Environment: GITHUB_SERVER_URL, GITHUB_REPOSITORY, GITHUB_SHA, GITHUB_REF, GITHUB_EVENT_NAME, PRIOR_LOCAL_TREE,
GITHUB_TOKEN (the job's own token: NOT read only, Forgejo's actions token may write; this script only
sends GETs), GITHUB_OUTPUT. The token goes in a header of a request to GITHUB_SERVER_URL only, never on
a command line, and a redirect is never followed (urllib would copy the header to the new address).

A run older than 7 days (its `created` date; missing or unparseable: too old) does not count. A failed
lookup of one candidate's commit skips that candidate; a failed lookup of the pushed commit, the runs
list or a matching run's jobs ends the search with `skip=false`.
"""

import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

WORKFLOW = "ci.yml"
PAGE = 50  # runs per page
MAX_PAGES = (
    4  # 200 runs back is far beyond a ci/ run that is still the one that vouches
)
MAX_CANDIDATES = 40  # commits whose tree is fetched
MAX_AGE = timedelta(days=7)  # a vouching run older than this does not count
REQUEST_SECONDS = 20
TOTAL_SECONDS = 150
SHA = re.compile(r"[0-9a-f]{40}")
TREE_PAGE = 1000  # entries per page of a tree listing
TREE_PAGES = 5
MODES = {
    "40000",
    "100644",
    "100755",
    "120000",
    "160000",
}  # git's, written as git stores them


class Unsure(Exception):
    """Something could not be established: the answer is "run the tests"."""


def _jobs_list(doc):
    jobs = (
        doc
        if isinstance(doc, list)
        else doc.get("jobs")
        if isinstance(doc, dict)
        else None
    )
    if not isinstance(jobs, list):
        raise Unsure("jobs answer is not a list")
    return jobs


# The job groups a full pass needs, each a matrix of legs named `<group> (<leg>)` in ci.yml (the `suite` job
# was cut into the three kinds, runcove-5t3oj.208). A group in ci.yml but not here would be skipped by a
# ci/ run's vouching; `suite-shards.sh check-ci` ties the three kinds' legs to ci.yml, not this list.
GROUPS = ("lint", "smoke", "fast-gate", "scaling", "postgres", "sqlite", "browser")


def gate_passed(doc):
    """True when the jobs of one run show the whole gate green; Unsure when the shape is unexpected."""
    latest = {}
    for j in _jobs_list(doc):
        if (
            not isinstance(j, dict)
            or not isinstance(j.get("name"), str)
            or not isinstance(j.get("status"), str)
        ):
            raise Unsure("a job without name or status")
        attempt = j.get("attempt", 1)
        if not isinstance(attempt, int):
            raise Unsure("a job with a non-number attempt")
        if j["name"] not in latest or attempt > latest[j["name"]][0]:
            latest[j["name"]] = (attempt, j["status"])
    status = {n: s for n, (_, s) in latest.items()}
    if status.get("test") != "success":
        return False
    groups = {k: [] for k in GROUPS}
    for name, s in status.items():
        head = name.split(" ", 1)[0]
        if head in groups and (name == head or name.startswith(head + " (")):
            groups[head].append(s)
    return all(v and all(s == "success" for s in v) for v in groups.values())


def _fresh(r, now):
    try:
        t = datetime.fromisoformat(
            str(r.get("created"))
        )  # Python 3.11+ reads a trailing Z
    except ValueError:
        return False
    if t.tzinfo is None:
        return False
    return timedelta(0) <= now - t <= MAX_AGE


def tree_id(get, base, commit):
    """The git tree id of a commit, computed from its root tree's entries as git hashes a tree.

    The forge's own `tree.sha` of a commit is the commit's sha (see the module docstring), so it is not read."""
    entries = []
    total = None
    for page in range(1, TREE_PAGES + 1):
        d = get(f"{base}/git/trees/{commit}?page={page}&per_page={TREE_PAGE}")
        tree = d.get("tree") if isinstance(d, dict) else None
        if not isinstance(tree, list) or d.get("truncated") not in (False, True):
            raise Unsure("a tree listing of an unexpected shape")
        if not isinstance(d.get("total_count"), int) or (
            total is not None and d["total_count"] != total
        ):
            raise Unsure("a tree listing with no consistent total")
        total = d["total_count"]
        entries += tree
        if len(entries) >= total:
            break
        if not tree:
            raise Unsure("a tree listing that ends short")
    if total is None or len(entries) != total or total < 1:
        raise Unsure("a tree listing cut or empty")
    rows = []
    for e in entries:
        path, mode, kind, sha = (
            (e.get(k) if isinstance(e, dict) else None)
            for k in ("path", "mode", "type", "sha")
        )
        if (
            not isinstance(path, str)
            or not path
            or "/" in path
            or "\0" in path
            or "\ufffd"
            in path  # Go's JSON turns an invalid UTF-8 byte of a name into this: the name is unknown
            or not isinstance(mode, str)
            or not re.fullmatch(r"[0-7]{5,6}", mode)
            or not isinstance(kind, str)
            or not isinstance(sha, str)
            or not SHA.fullmatch(sha)
        ):
            raise Unsure("a tree entry of an unexpected shape")
        m = format(int(mode, 8), "o")
        if m not in MODES or (m == "40000") != (kind == "tree"):
            raise Unsure("a tree entry with an unknown mode")
        name = path.encode()
        # git sorts a directory as if its name ended in "/"
        rows.append((name + (b"/" if kind == "tree" else b""), name, m, sha))
    rows.sort()
    if len({r[1] for r in rows}) != len(rows):
        raise Unsure("a tree with a repeated name")
    body = b"".join(
        m.encode() + b" " + n + b"\0" + bytes.fromhex(h) for _, n, m, h in rows
    )
    return hashlib.sha1(b"tree %d\0" % len(body) + body).hexdigest()  # noqa: S324 -- git's own object id, not a security hash


def decide(get, env, now=None):
    """(skip, reason). `get(path)` returns parsed JSON of an API path or raises."""
    if (
        env.get("GITHUB_EVENT_NAME") != "push"
        or env.get("GITHUB_REF") != "refs/heads/main"
    ):
        return False, "not a push to main"
    sha = env.get("GITHUB_SHA", "")
    if not SHA.fullmatch(sha):
        return False, "GITHUB_SHA is not a full sha"
    repo = env.get("GITHUB_REPOSITORY", "")
    if not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", repo):
        return False, "GITHUB_REPOSITORY is not owner/name"
    base = f"/repos/{repo}"

    now = now or datetime.now(UTC)
    ours = tree_id(get, base, sha)
    if ours != env.get("PRIOR_LOCAL_TREE", ""):
        # also when the job's checkout could not say: the reconstruction is unproven, so is the match
        raise Unsure("the forge's tree for this commit is not the checkout's")
    seen = {}
    checked = 0
    for page in range(1, MAX_PAGES + 1):
        doc = get(
            f"{base}/actions/runs?limit={PAGE}&page={page}&status=success&event=push&workflow_id={WORKFLOW}"
        )
        runs = doc["workflow_runs"]
        if not isinstance(runs, list):
            raise Unsure("runs answer is not a list")
        if not runs:
            break
        for r in runs:
            ref, rsha = r.get("prettyref"), r.get("commit_sha")
            if (
                r.get("workflow_id") != WORKFLOW
                or r.get("event") != "push"
                or not isinstance(ref, str)
                or not ref.startswith("ci/")
                or r.get("status") != "success"
                or not isinstance(rsha, str)
                or not SHA.fullmatch(rsha)
                or not _fresh(r, now)
            ):
                continue
            if rsha not in seen:
                if checked >= MAX_CANDIDATES:
                    continue
                checked += 1
                try:
                    seen[rsha] = tree_id(get, base, rsha)
                except Exception:  # noqa: BLE001 -- this candidate is unknown, not a reason to stop looking at the others
                    seen[rsha] = None
            if seen[rsha] != ours:
                continue
            if gate_passed(get(f"{base}/actions/runs/{r['id']}/jobs")):
                return (
                    True,
                    f"tree {ours} passed the full gate on {ref} (run {r['id']}, commit {rsha})",
                )
    return False, f"no passing ci/ run for tree {ours} ({checked} commits looked at)"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib copies the Authorization header to a redirect's address, whatever host or scheme: refuse."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def make_get(env, _allow_http=False):
    server, token = env.get("GITHUB_SERVER_URL", ""), env.get("GITHUB_TOKEN", "")
    if (
        not (
            server.startswith("https://")
            or (_allow_http and server.startswith("http://127.0.0.1"))
        )
        or not token
    ):
        raise Unsure("no https server url or no token")
    deadline = time.monotonic() + TOTAL_SECONDS
    opener = urllib.request.build_opener(_NoRedirect)

    def get(path):
        left = deadline - time.monotonic()
        if left <= 0:
            raise Unsure("out of time")
        req = urllib.request.Request(  # noqa: S310 -- the server url is checked to be https (or the selftest's loopback) in make_get
            server.rstrip("/") + "/api/v1" + path,
            headers={"Authorization": "token " + token, "Accept": "application/json"},
        )
        with opener.open(req, timeout=min(REQUEST_SECONDS, left)) as resp:
            if resp.status != 200:
                raise Unsure(f"HTTP {resp.status}")
            return json.loads(resp.read(8_000_000))

    return get


def main(env):
    try:
        skip, why = decide(make_get(env), env)
    except BaseException as e:  # noqa: BLE001 -- fail closed on everything, a bug in this script included
        skip, why = False, f"could not tell ({type(e).__name__}: {str(e)[:120]})"
    print(f"prior-pass: skip={'true' if skip else 'false'}: {why}")
    out = env.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"skip={'true' if skip else 'false'}\n")
    return 0


# ---------------------------------------------------------------------------------------------- selftest

T1, T2 = (
    "1" * 40,
    "2" * 40,
)  # seeds of two root trees (the one entry of each: a file with this blob id)
C_MAIN, C_CI, C_OTHER = "a" * 40, "b" * 40, "c" * 40  # commits


def _listing(seed, page=1):
    return {
        "sha": "9"
        * 40,  # the forge answers with the commit's sha here, never the tree's
        "page": page,
        "total_count": 1,
        "truncated": False,
        "tree": [
            {"path": "f", "mode": "100644", "type": "blob", "size": 1, "sha": seed}
        ]
        if page == 1
        else [],
    }


def _id_of(seed):
    return tree_id(lambda path: _listing(seed), "/r", "0" * 40)


ID1, ID2 = _id_of(T1), _id_of(T2)


def _jobs(**over):
    base = {
        "lint (ggshield)": "success",
        "lint (runner-guard)": "success",
        "lint (rest)": "success",
        "smoke": "success",
        "fast-gate": "success",
        **{f"scaling ({i})": "success" for i in range(1, 4)},
        **{f"postgres ({i})": "success" for i in range(1, 4)},
        **{f"sqlite ({i})": "success" for i in range(1, 4)},
        **{f"browser ({i})": "success" for i in range(1, 8)},
        "test": "success",
        "another-job": "skipped",
    }
    base.update(over)
    return [
        {"name": n, "status": s, "attempt": 1} for n, s in base.items() if s is not None
    ]


NOW = datetime(2026, 12, 8, 20, 0, tzinfo=UTC)


def _run(
    rid,
    sha,
    ref="ci/x",
    status="success",
    event="push",
    wf="ci.yml",
    created="2026-12-08T18:48:31Z",
):
    return {
        "id": rid,
        "commit_sha": sha,
        "prettyref": ref,
        "status": status,
        "event": event,
        "workflow_id": wf,
        "created": created,
    }


def _env(**over):
    e = {
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_SHA": C_MAIN,
        "GITHUB_REPOSITORY": "runcove/ream",
        "PRIOR_LOCAL_TREE": ID1,
    }
    e.update(over)
    return e


def _fake(runs, jobs, trees, boom=None, pages=None):
    def get(path):
        if boom and boom in path:
            raise OSError("boom")
        m = re.fullmatch(
            r"/repos/runcove/ream/git/trees/([0-9a-f]{40})\?page=(\d+)&per_page=1000",
            path,
        )
        if m:
            return _listing(trees[m.group(1)], int(m.group(2)))
        if "/actions/runs?" in path:
            assert (  # noqa: S101 -- selftest fake, not a runtime check
                "status=success" in path
                and "event=push" in path
                and "workflow_id=ci.yml" in path
            ), path
            n = int(re.search(r"page=(\d+)", path).group(1))
            return {"workflow_runs": (pages or {1: runs}).get(n, [])}
        m = re.fullmatch(r"/repos/runcove/ream/actions/runs/(\d+)/jobs", path)
        if m:
            return jobs[int(m.group(1))]
        raise AssertionError("unexpected path " + path)

    return get


def selftest():
    trees = {C_MAIN: T1, C_CI: T1, C_OTHER: T2}
    ok_jobs = {1: _jobs(), 2: _jobs(), 3: _jobs()}
    fails = []

    def case(
        name,
        want,
        runs,
        jobs=None,
        env=None,
        trees_=None,
        boom=None,
        getter=None,
        pages=None,
    ):
        get = getter or _fake(runs, jobs or ok_jobs, trees_ or trees, boom, pages)
        try:
            got, why = decide(get, env or _env(), NOW)
        except BaseException as e:  # noqa: BLE001 -- as main() does
            got, why = False, "raised " + type(e).__name__
        mark = "ok  " if got == want else "FAIL"
        print(f"  {mark} {name}: skip={got} ({why})")
        if got != want:
            fails.append(name)

    print("prior-pass selftest")
    case("tree match on a ci/ run -> skip", True, [_run(1, C_CI)])
    case("same sha -> skip", True, [_run(1, C_MAIN)])
    case(
        "tree match found past a non-matching run",
        True,
        [_run(1, C_OTHER), _run(2, C_CI)],
    )
    case("no run for the tree -> run", False, [_run(1, C_OTHER)])
    case("no runs at all -> run", False, [])
    case("run still running -> run", False, [_run(1, C_CI, status="running")])
    case("run failed -> run", False, [_run(1, C_CI, status="failure")])
    case(
        "run on main ignored (a skipped main run cannot vouch)",
        False,
        [_run(1, C_CI, ref="main")],
    )
    case("run on a branch not under ci/ ignored", False, [_run(1, C_CI, ref="sec/x")])
    case(
        "run on ci-like name without the slash ignored",
        False,
        [_run(1, C_CI, ref="ci-x")],
    )
    case("other workflow ignored", False, [_run(1, C_CI, wf="other.yml")])
    case("pull_request event ignored", False, [_run(1, C_CI, event="pull_request")])
    case("gate job failed -> run", False, [_run(1, C_CI)], {1: _jobs(test="failure")})
    case("gate job skipped -> run", False, [_run(1, C_CI)], {1: _jobs(test="skipped")})
    case("gate job missing -> run", False, [_run(1, C_CI)], {1: _jobs(test=None)})
    for job in ("smoke", "fast-gate"):
        case(f"{job} job missing (a run from before the fast gate) -> run", False, [_run(1, C_CI)], {1: _jobs(**{job: None})})
        case(f"{job} job failed -> run", False, [_run(1, C_CI)], {1: _jobs(**{job: "failure"})})
    for leg in ("scaling (3)", "postgres (3)", "postgres (1)", "sqlite (3)"):
        for bad in ("failure", "skipped", "cancelled"):
            case(
                f"{leg} {bad}, the rest green -> run",
                False,
                [_run(1, C_CI)],
                {1: _jobs(**{leg: bad})},
            )
    for group, n in (("scaling", 3), ("postgres", 3), ("sqlite", 3)):
        case(
            f"no {group} job at all, the rest green -> run",
            False,
            [_run(1, C_CI)],
            {1: _jobs(**{f"{group} ({i})": None for i in range(1, n + 1)})},
        )
    case(
        "the old `suite` job instead of the three kinds -> run",
        False,
        [_run(1, C_CI)],
        {
            1: _jobs(
                **{
                    f"{g} ({i})": None
                    for g, n in (("scaling", 3), ("postgres", 3), ("sqlite", 3))
                    for i in range(1, n + 1)
                }
            )
            + [
                {"name": f"suite ({i})", "status": "success", "attempt": 1}
                for i in range(1, 5)
            ]
        },
    )
    case(
        "no browser job at all -> run",
        False,
        [_run(1, C_CI)],
        {1: _jobs(**{f"browser ({i})": None for i in range(1, 8)})},
    )
    for leg in ("ggshield", "runner-guard", "rest"):
        for bad in ("failure", "skipped", "cancelled"):
            case(
                f"lint ({leg}) {bad}, the other legs green -> run",
                False,
                [_run(1, C_CI)],
                {1: _jobs(**{f"lint ({leg})": bad})},
            )
    case(
        "no lint job at all -> run",
        False,
        [_run(1, C_CI)],
        {
            1: _jobs(
                **{
                    "lint (ggshield)": None,
                    "lint (runner-guard)": None,
                    "lint (rest)": None,
                }
            )
        },
    )
    for shard in (1, 4, 7):
        case(
            f"browser ({shard}) failed, the other shards green -> run",
            False,
            [_run(1, C_CI)],
            {1: _jobs(**{f"browser ({shard})": "failure"})},
        )
    case(
        "first run's gate bad, a second run good -> skip",
        True,
        [_run(1, C_CI), _run(3, C_CI)],
        {1: _jobs(test="failure"), 3: _jobs()},
    )
    case(
        "rerun: latest attempt wins (failed then success)",
        True,
        [_run(1, C_CI)],
        {1: _jobs() + [{"name": "test", "status": "failure", "attempt": 0}]},
    )
    case(
        "rerun: latest attempt wins (success then failed)",
        False,
        [_run(1, C_CI)],
        {1: _jobs() + [{"name": "test", "status": "failure", "attempt": 2}]},
    )
    case(
        "jobs answer of the wrapped shape -> skip",
        True,
        [_run(1, C_CI)],
        {1: {"jobs": _jobs()}},
    )
    case(
        "jobs answer of an unexpected shape -> run",
        False,
        [_run(1, C_CI)],
        {1: {"nope": 1}},
    )
    case("job with no status -> run", False, [_run(1, C_CI)], {1: [{"name": "test"}]})
    case(
        "API error on the runs list -> run",
        False,
        [_run(1, C_CI)],
        boom="/actions/runs?",
    )
    case("API error on a jobs list -> run", False, [_run(1, C_CI)], boom="/jobs")
    case(
        "API error on our own commit -> run",
        False,
        [_run(1, C_CI)],
        boom=f"/git/trees/{C_MAIN}",
    )
    case(
        "API error on the only candidate commit -> run",
        False,
        [_run(1, C_CI)],
        boom=f"/git/trees/{C_CI}",
    )
    case(
        "API error on one candidate, a later one matches -> skip",
        True,
        [_run(1, C_OTHER), _run(2, C_CI)],
        boom=f"/git/trees/{C_OTHER}",
    )
    case(
        "match on page 2 -> skip",
        True,
        [],
        pages={1: [_run(1, C_OTHER)], 2: [_run(2, C_CI)]},
    )
    case(
        "run 8 days old -> run", False, [_run(1, C_CI, created="2026-11-30T19:00:00Z")]
    )
    case(
        "run just under 7 days old -> skip",
        True,
        [_run(1, C_CI, created="2026-12-01T20:30:00Z")],
    )
    case(
        "run with no date -> run",
        False,
        [{k: v for k, v in _run(1, C_CI).items() if k != "created"}],
    )
    case(
        "run with an unparseable date -> run",
        False,
        [_run(1, C_CI, created="yesterday")],
    )
    case(
        "run with a date and no zone -> run",
        False,
        [_run(1, C_CI, created="2026-12-08T18:00:00")],
    )
    case(
        "run dated in the future -> run",
        False,
        [_run(1, C_CI, created="2027-01-01T00:00:00Z")],
    )
    case(
        "unparseable runs answer -> run",
        False,
        [],
        getter=lambda p: "garbage" if "actions/runs?" in p else _listing(T1),
    )
    case(
        "tree answer with no entries -> run", False, [], getter=lambda p: {"commit": {}}
    )
    case(
        "tree that is not a sha -> run",
        False,
        [_run(1, C_CI)],
        trees_={C_MAIN: "nope", C_CI: "nope"},
    )
    case(
        "not a push (workflow_dispatch) -> run",
        False,
        [_run(1, C_CI)],
        env=_env(GITHUB_EVENT_NAME="workflow_dispatch"),
    )
    case(
        "a ci/ branch push never skips",
        False,
        [_run(1, C_CI)],
        env=_env(GITHUB_REF="refs/heads/ci/x"),
    )
    case("a short sha -> run", False, [_run(1, C_CI)], env=_env(GITHUB_SHA="abc123"))
    case(
        "a bad repository name -> run",
        False,
        [_run(1, C_CI)],
        env=_env(GITHUB_REPOSITORY="a/b/../c"),
    )
    case("a non-dict run -> run", False, ["x"])

    # The tree is the real one, computed from the entries, and the checkout's must agree.
    case(
        "the checkout's tree is another -> run",
        False,
        [_run(1, C_CI)],
        env=_env(PRIOR_LOCAL_TREE=ID2),
    )
    case(
        "no checkout tree given -> run",
        False,
        [_run(1, C_CI)],
        env=_env(PRIOR_LOCAL_TREE=""),
    )
    case(
        "commits of different content do not match, though the forge's `sha` field is the same for all",
        False,
        [_run(1, C_OTHER)],
    )
    e1 = {
        "path": "a.b",
        "mode": "100644",
        "type": "blob",
        "sha": "587be6b4c3f93f93c489c0111bba5596147a26cb",
    }
    e2 = {
        "path": "a",
        "mode": "040000",
        "type": "tree",
        "sha": "c28890d4c14d201d6f9021ee2951bdb4954826d4",
    }
    e3 = {**e1, "path": "a0", "mode": "100755"}
    e4 = {**e1, "path": "lnk", "mode": "120000"}
    want_tree = "33fd1efa1e607dce6887084651c71ef1eb5ae934"  # git mktree of these four, `a.b` before the dir `a`
    for name, order, listing_pages in (
        (
            "git's own id for four entries incl. a dir sorting after a.b (as listed)",
            [e1, e2, e3, e4],
            1,
        ),
        ("the same id from another listing order", [e4, e3, e2, e1], 1),
        ("the same id from a listing in two pages", [e2, e1, e4, e3], 2),
    ):

        def pages_get(path, raw=False, order=order, listing_pages=listing_pages):
            page = int(re.search(r"page=(\d+)", path).group(1))
            size = -(-len(order) // listing_pages)
            return {
                "sha": "9" * 40,
                "truncated": False,
                "total_count": len(order),
                "tree": order[(page - 1) * size : page * size],
            }

        got = tree_id(pages_get, "/r", "0" * 40)
        print(f"  {'ok  ' if got == want_tree else 'FAIL'} {name}: {got}")
        if got != want_tree:
            fails.append(name)
    for name, doc in (
        ("a listing cut short", {"truncated": True, "total_count": 5, "tree": [e1]}),
        ("a listing with no total", {"truncated": False, "tree": [e1]}),
        (
            "an entry with no sha",
            {"truncated": False, "total_count": 1, "tree": [{**e1, "sha": None}]},
        ),
        (
            "a tree entry in a blob's mode",
            {"truncated": False, "total_count": 1, "tree": [{**e2, "mode": "100644"}]},
        ),
        (
            "an unknown mode",
            {"truncated": False, "total_count": 1, "tree": [{**e1, "mode": "100666"}]},
        ),
        ("a repeated name", {"truncated": False, "total_count": 2, "tree": [e1, e1]}),
        ("an empty tree", {"truncated": False, "total_count": 0, "tree": []}),
        (
            "a name with a slash",
            {"truncated": False, "total_count": 1, "tree": [{**e1, "path": "a/b"}]},
        ),
        (
            "a name holding U+FFFD (an invalid byte the forge could not show)",
            {"truncated": False, "total_count": 1, "tree": [{**e1, "path": "a\ufffd"}]},
        ),
    ):
        try:
            tree_id(lambda path, raw=False, doc=doc: doc, "/r", "0" * 40)
            ok = False
        except Unsure:
            ok = True
        print(f"  {'ok  ' if ok else 'FAIL'} tree_id refuses {name}")
        if not ok:
            fails.append("tree_id " + name)

    # The candidate cap: the matching run is the third commit looked at, the cap is two.
    global MAX_CANDIDATES
    saved, MAX_CANDIDATES = MAX_CANDIDATES, 2
    try:
        extra = "d" * 40
        t3 = {**trees, extra: T2, "e" * 40: T2}
        case(
            "cap of candidates reached before the match -> run",
            False,
            [_run(1, extra), _run(2, "e" * 40), _run(3, C_CI)],
            trees_=t3,
        )
        case(
            "a match within the cap -> skip",
            True,
            [_run(1, extra), _run(2, C_CI)],
            trees_=t3,
        )
    finally:
        MAX_CANDIDATES = saved

    # A redirect is refused, so the token is never sent anywhere else (a real local server).
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    hits = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append((self.path, self.headers.get("Authorization")))
            if self.path.startswith("/api/v1/"):
                self.send_response(302)
                self.send_header(
                    "Location", f"http://127.0.0.1:{self.server.server_port}/elsewhere"
                )
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        g = make_get(
            {
                "GITHUB_SERVER_URL": f"http://127.0.0.1:{srv.server_port}",
                "GITHUB_TOKEN": "tok",
            },
            _allow_http=True,
        )
        try:
            g("/x")
            refused = False
        except urllib.error.HTTPError as e:
            refused = e.code == 302
    finally:
        srv.shutdown()
    ok = refused and [h[0] for h in hits] == ["/api/v1/x"] and hits[0][1] == "token tok"
    print(
        f"  {'ok  ' if ok else 'FAIL'} a redirect is refused, the target never asked: {hits}"
    )
    if not ok:
        fails.append("redirect")
    try:
        make_get({"GITHUB_SERVER_URL": "http://127.0.0.1:1", "GITHUB_TOKEN": "t"})
        ok = False
    except Unsure:
        ok = True
    print(f"  {'ok  ' if ok else 'FAIL'} plain http is refused outside the selftest")
    if not ok:
        fails.append("http")

    # main(): fail closed at the edges, and what it writes.
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "out")
        for name, env, want in (
            (
                "main(): no token -> skip=false",
                _env(
                    GITHUB_SERVER_URL="https://example.invalid",
                    GITHUB_TOKEN="",
                    GITHUB_OUTPUT=out,
                ),
                "skip=false",
            ),
            (
                "main(): http server -> skip=false",
                _env(
                    GITHUB_SERVER_URL="http://example.invalid",
                    GITHUB_TOKEN="t",  # noqa: S106 -- a selftest fake token
                    GITHUB_OUTPUT=out,
                ),
                "skip=false",
            ),
            (
                "main(): ci branch (with a server and token, the ref decides) -> skip=false",
                _env(
                    GITHUB_REF="refs/heads/ci/x",
                    GITHUB_SERVER_URL="https://example.invalid",
                    GITHUB_TOKEN="t",  # noqa: S106 -- a selftest fake token
                    GITHUB_OUTPUT=out,
                ),
                "skip=false",
            ),
        ):
            open(out, "w").close()
            rc = main(env)
            got = Path(out).read_text().strip()
            ok = rc == 0 and got == want
            print(f"  {'ok  ' if ok else 'FAIL'} {name}: exit {rc}, wrote {got!r}")
            if not ok:
                fails.append(name)
    if fails:
        print(f"prior-pass selftest FAILED: {len(fails)}: {fails}")
        return 1
    print("prior-pass selftest passed")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        sys.exit(selftest())
    if len(sys.argv) > 1:
        sys.exit("usage: prior-pass.py [--selftest]")
    sys.exit(main(dict(os.environ)))
