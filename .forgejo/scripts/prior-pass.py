#!/usr/bin/env python3
"""prior-pass.py: may a push to main skip the test jobs? (runcove-5t3oj.208)

    python3 -I .forgejo/scripts/prior-pass.py              the `prior-pass` job of ci.yml
    python3 -I .forgejo/scripts/prior-pass.py --selftest   offline, canned forge answers

We land on main by fast-forward, so main's push run tests exactly the tree a `ci/*` branch run
already tested. This asks the forge whether a run of this workflow on a `ci/*` branch passed the
full gate for a commit with the SAME GIT TREE as the one pushed (a rebase changes the sha, never
the tree). Only then it writes `skip=true` to $GITHUB_OUTPUT; ci.yml's test jobs skip on it and the
image and core-lock jobs run as before.

FAIL CLOSED: `skip=true` is written only on a positive, fully asserted match. Any error (no token,
network, timeout, HTTP status, unparseable or unexpected JSON, a missing field), anything that is
not a push to refs/heads/main, and any doubt writes `skip=false` (the full suite runs, as before).
The script never exits non-zero for an answer it could not get.

A run counts only when ALL of these hold: workflow ci.yml, event push, branch `ci/...` (never main,
so a skipped main run can never vouch for another), run status success, its commit's tree equal to
ours, and its jobs (latest attempt of each name) hold a `test` job (the gate) with status success,
`lint` success and at least one `suite (..)` and one `browser (..)`, every one of those success.

Environment: GITHUB_SERVER_URL, GITHUB_REPOSITORY, GITHUB_SHA, GITHUB_REF, GITHUB_EVENT_NAME,
GITHUB_TOKEN (the job's own token, read only), GITHUB_OUTPUT. The token goes in a header of
a request to GITHUB_SERVER_URL only, never on a command line.
"""

import json
import os
import re
import sys
import time
import urllib.request

WORKFLOW = "ci.yml"
PAGE = 50  # runs per page
MAX_PAGES = 4  # 200 runs back is far beyond a ci/ run that is still the one that vouches
MAX_CANDIDATES = 40  # commits whose tree is fetched
REQUEST_SECONDS = 20
TOTAL_SECONDS = 150
SHA = re.compile(r"[0-9a-f]{40}")


class Unsure(Exception):
    """Something could not be established: the answer is "run the tests"."""


def _jobs_list(doc):
    jobs = doc if isinstance(doc, list) else doc.get("jobs") if isinstance(doc, dict) else None
    if not isinstance(jobs, list):
        raise Unsure("jobs answer is not a list")
    return jobs


def gate_passed(doc):
    """True when the jobs of one run show the whole gate green; Unsure when the shape is unexpected."""
    latest = {}
    for j in _jobs_list(doc):
        if not isinstance(j, dict) or not isinstance(j.get("name"), str) or not isinstance(j.get("status"), str):
            raise Unsure("a job without name or status")
        attempt = j.get("attempt", 1)
        if not isinstance(attempt, int):
            raise Unsure("a job with a non-number attempt")
        if j["name"] not in latest or attempt > latest[j["name"]][0]:
            latest[j["name"]] = (attempt, j["status"])
    status = {n: s for n, (_, s) in latest.items()}
    if status.get("test") != "success":
        return False
    groups = {"lint": [], "suite": [], "browser": []}
    for name, s in status.items():
        head = name.split(" ", 1)[0]
        if head in groups and (name == head or name.startswith(head + " (")):
            groups[head].append(s)
    return all(v and all(s == "success" for s in v) for v in groups.values())


def decide(get, env):
    """(skip, reason). `get(path)` returns parsed JSON of an API path or raises."""
    if env.get("GITHUB_EVENT_NAME") != "push" or env.get("GITHUB_REF") != "refs/heads/main":
        return False, "not a push to main"
    sha = env.get("GITHUB_SHA", "")
    if not SHA.fullmatch(sha):
        return False, "GITHUB_SHA is not a full sha"
    repo = env.get("GITHUB_REPOSITORY", "")
    if not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", repo):
        return False, "GITHUB_REPOSITORY is not owner/name"
    base = f"/repos/{repo}"

    def tree_of(commit):
        c = get(f"{base}/git/commits/{commit}")
        tree = c["commit"]["tree"]["sha"]
        if not isinstance(tree, str) or not SHA.fullmatch(tree):
            raise Unsure("a commit with no tree sha")
        return tree

    ours = tree_of(sha)
    seen = {}
    checked = 0
    for page in range(1, MAX_PAGES + 1):
        doc = get(f"{base}/actions/runs?limit={PAGE}&page={page}")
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
            ):
                continue
            if rsha not in seen:
                if checked >= MAX_CANDIDATES:
                    continue
                checked += 1
                seen[rsha] = tree_of(rsha)
            if seen[rsha] != ours:
                continue
            if gate_passed(get(f"{base}/actions/runs/{r['id']}/jobs")):
                return True, f"tree {ours} passed the full gate on {ref} (run {r['id']}, commit {rsha})"
    return False, f"no passing ci/ run for tree {ours} ({checked} commits looked at)"


def make_get(env):
    server, token = env.get("GITHUB_SERVER_URL", ""), env.get("GITHUB_TOKEN", "")
    if not server.startswith("https://") or not token:
        raise Unsure("no https server url or no token")
    deadline = time.monotonic() + TOTAL_SECONDS

    def get(path):
        left = deadline - time.monotonic()
        if left <= 0:
            raise Unsure("out of time")
        req = urllib.request.Request(
            server.rstrip("/") + "/api/v1" + path,
            headers={"Authorization": "token " + token, "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=min(REQUEST_SECONDS, left)) as resp:  # noqa: S310
            if resp.status != 200:
                raise Unsure(f"HTTP {resp.status}")
            return json.loads(resp.read(8_000_000))

    return get


def main(env):
    try:
        skip, why = decide(make_get(env), env)
    except BaseException as e:  # fail closed on everything, a bug in this script included
        skip, why = False, f"could not tell ({type(e).__name__}: {str(e)[:120]})"
    print(f"prior-pass: skip={'true' if skip else 'false'}: {why}")
    out = env.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"skip={'true' if skip else 'false'}\n")
    return 0


# ---------------------------------------------------------------------------------------------- selftest

T1, T2 = "1" * 40, "2" * 40  # trees
C_MAIN, C_CI, C_OTHER = "a" * 40, "b" * 40, "c" * 40  # commits


def _jobs(**over):
    base = {"lint": "success", "suite (1)": "success", "suite (2)": "success", "browser (1)": "success", "test": "success", "image": "skipped"}
    base.update(over)
    return [{"name": n, "status": s, "attempt": 1} for n, s in base.items() if s is not None]


def _run(rid, sha, ref="ci/x", status="success", event="push", wf="ci.yml"):
    return {"id": rid, "commit_sha": sha, "prettyref": ref, "status": status, "event": event, "workflow_id": wf}


def _env(**over):
    e = {
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_SHA": C_MAIN,
        "GITHUB_REPOSITORY": "runcove/ream",
    }
    e.update(over)
    return e


def _fake(runs, jobs, trees, boom=None):
    def get(path):
        if boom and boom in path:
            raise OSError("boom")
        m = re.fullmatch(r"/repos/runcove/ream/git/commits/([0-9a-f]{40})", path)
        if m:
            return {"commit": {"tree": {"sha": trees[m.group(1)]}}}
        if "/actions/runs?" in path:
            return {"workflow_runs": runs if path.endswith("page=1") else []}
        m = re.fullmatch(r"/repos/runcove/ream/actions/runs/(\d+)/jobs", path)
        if m:
            return jobs[int(m.group(1))]
        raise AssertionError("unexpected path " + path)

    return get


def selftest():
    trees = {C_MAIN: T1, C_CI: T1, C_OTHER: T2}
    ok_jobs = {1: _jobs(), 2: _jobs(), 3: _jobs()}
    fails = []

    def case(name, want, runs, jobs=None, env=None, trees_=None, boom=None, getter=None):
        get = getter or _fake(runs, jobs or ok_jobs, trees_ or trees, boom)
        try:
            got, why = decide(get, env or _env())
        except BaseException as e:  # as main() does
            got, why = False, "raised " + type(e).__name__
        mark = "ok  " if got == want else "FAIL"
        print(f"  {mark} {name}: skip={got} ({why})")
        if got != want:
            fails.append(name)

    print("prior-pass selftest")
    case("tree match on a ci/ run -> skip", True, [_run(1, C_CI)])
    case("same sha -> skip", True, [_run(1, C_MAIN)])
    case("tree match found past a non-matching run", True, [_run(1, C_OTHER), _run(2, C_CI)])
    case("no run for the tree -> run", False, [_run(1, C_OTHER)])
    case("no runs at all -> run", False, [])
    case("run still running -> run", False, [_run(1, C_CI, status="running")])
    case("run failed -> run", False, [_run(1, C_CI, status="failure")])
    case("run on main ignored (a skipped main run cannot vouch)", False, [_run(1, C_CI, ref="main")])
    case("run on a branch not under ci/ ignored", False, [_run(1, C_CI, ref="sec/x")])
    case("run on ci-like name without the slash ignored", False, [_run(1, C_CI, ref="ci-x")])
    case("other workflow ignored", False, [_run(1, C_CI, wf="sec.yml")])
    case("pull_request event ignored", False, [_run(1, C_CI, event="pull_request")])
    case("gate job failed -> run", False, [_run(1, C_CI)], {1: _jobs(test="failure")})
    case("gate job skipped -> run", False, [_run(1, C_CI)], {1: _jobs(test="skipped")})
    case("gate job missing -> run", False, [_run(1, C_CI)], {1: _jobs(test=None)})
    case("run success but a suite shard failed -> run", False, [_run(1, C_CI)], {1: _jobs(**{"suite (2)": "failure"})})
    case("no browser job at all -> run", False, [_run(1, C_CI)], {1: _jobs(**{"browser (1)": None})})
    case("lint skipped -> run", False, [_run(1, C_CI)], {1: _jobs(lint="skipped")})
    case("first run's gate bad, a second run good -> skip", True, [_run(1, C_CI), _run(3, C_CI)], {1: _jobs(test="failure"), 3: _jobs()})
    case("rerun: latest attempt wins (failed then success)", True, [_run(1, C_CI)], {1: _jobs() + [{"name": "test", "status": "failure", "attempt": 0}]})
    case("rerun: latest attempt wins (success then failed)", False, [_run(1, C_CI)], {1: _jobs() + [{"name": "test", "status": "failure", "attempt": 2}]})
    case("jobs answer of the wrapped shape -> skip", True, [_run(1, C_CI)], {1: {"jobs": _jobs()}})
    case("jobs answer of an unexpected shape -> run", False, [_run(1, C_CI)], {1: {"nope": 1}})
    case("job with no status -> run", False, [_run(1, C_CI)], {1: [{"name": "test"}]})
    case("API error on the runs list -> run", False, [_run(1, C_CI)], boom="/actions/runs?")
    case("API error on a jobs list -> run", False, [_run(1, C_CI)], boom="/jobs")
    case("API error on our own commit -> run", False, [_run(1, C_CI)], boom=f"/git/commits/{C_MAIN}")
    case("API error on a candidate commit -> run", False, [_run(1, C_CI)], boom=f"/git/commits/{C_CI}")
    case("unparseable runs answer -> run", False, [], getter=lambda p: "garbage" if "actions/runs?" in p else {"commit": {"tree": {"sha": T1}}})
    case("commit answer with no tree -> run", False, [], getter=lambda p: {"commit": {}})
    case("tree that is not a sha -> run", False, [_run(1, C_CI)], trees_={C_MAIN: "nope", C_CI: "nope"})
    case("not a push (workflow_dispatch) -> run", False, [_run(1, C_CI)], env=_env(GITHUB_EVENT_NAME="workflow_dispatch"))
    case("a ci/ branch push never skips", False, [_run(1, C_CI)], env=_env(GITHUB_REF="refs/heads/ci/x"))
    case("a short sha -> run", False, [_run(1, C_CI)], env=_env(GITHUB_SHA="abc123"))
    case("a bad repository name -> run", False, [_run(1, C_CI)], env=_env(GITHUB_REPOSITORY="a/b/../c"))
    case("a non-dict run -> run", False, ["x"])

    # main(): fail closed at the edges, and what it writes.
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "out")
        for name, env, want in (
            ("main(): no token -> skip=false", _env(GITHUB_SERVER_URL="https://example.invalid", GITHUB_TOKEN="", GITHUB_OUTPUT=out), "skip=false"),
            ("main(): http server -> skip=false", _env(GITHUB_SERVER_URL="http://example.invalid", GITHUB_TOKEN="t", GITHUB_OUTPUT=out), "skip=false"),
            ("main(): ci branch -> skip=false", _env(GITHUB_REF="refs/heads/ci/x", GITHUB_OUTPUT=out), "skip=false"),
        ):
            open(out, "w").close()
            rc = main(env)
            got = open(out).read().strip()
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
