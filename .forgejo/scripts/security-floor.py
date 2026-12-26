"""Does a pull request that changes a listed path have the security reviewer's approval, at its exact head?

    security-floor.py approval    # judge one pull request (PR, HEAD_SHA); exit 0 when the rule holds, 1 with the reason
    security-floor.py sweep       # judge every open pull request into main, and post the answer where it has changed

Run by .forgejo/workflows/security-floor.yml from `main`'s copy, never the pull request's.

**The list** (the "floor") lives in another repository, so a pull request here cannot change it, and there is one copy
of it: whatever builds or releases this repository reads the same file. One glob per line: `*` and `?` stay inside a
path segment, `**` as a whole segment crosses them, a trailing `/` means everything below, `#` starts a comment line.
There is no negation. A list with a line in the wrong form lists every path; the log names that line by its number
only, because the list is private and the log is not.

**The approval** is the reviewer's newest verdict: a live approval of the head. A push makes it stale, and a dismissal
never brings an older one back. A pull request whose target branch was changed is refused: its approval stays, though
it was given for another diff.

**The sweep** is there because the forge starts no run of this check when a review is given or withdrawn. It posts the
same status the check itself posts, so a late approval turns it green without a push, and a withdrawn one turns it red.
What the forge does not answer it leaves as it is, and fails.

Whatever cannot be read is a refusal.

Environment: SERVER_URL, REPO, JOB_TOKEN, GIT_DIR (a bare clone holding refs/heads/main, and for `approval` the head),
FLOOR_REPO, FLOOR_PATH, FLOOR_TOKEN (may read that repository), FLOOR_APPROVER (a login); for `approval` also PR and
HEAD_SHA. Standard library only.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

CONTEXT = "security-floor / approval (pull_request_target)"  # the name the forge gives the `approval` job's status
SHA = re.compile(r"[0-9a-f]{40}")
PAGE = 50
PAGES = 20  # always all of them: 1000 rows
TRIES = 3
STATUSES = "ACDMRTUX"  # git's name-status letters; R and C carry two paths


class Refused(Exception):
    """The rule does not hold; the message is the reason a person reads."""


class Unanswered(Refused):
    """The forge gave no usable answer."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # a token is sent to the forge and nowhere else
        return None


def call(url, token, body=None):
    headers = {"Authorization": f"token {token}", "Content-Type": "application/json"}
    path = urllib.parse.urlsplit(url).path
    for attempt in range(1, TRIES + 1):
        try:
            # S310: the server is the job's own FORGEJO/GITHUB_SERVER_URL, not input of a pull request.
            request = urllib.request.Request(  # noqa: S310
                url, headers=headers,
                data=None if body is None else json.dumps(body).encode(),
            )
            with urllib.request.build_opener(NoRedirect).open(request, timeout=60) as answer:
                return answer.read()
        except (OSError, http.client.HTTPException) as err:  # the second: an answer cut short, or not HTTP
            code = err.code if isinstance(err, urllib.error.HTTPError) else None
            if attempt == TRIES or (code is not None and code < 500):
                raise Unanswered(f"the forge did not answer {path} ({code or type(err).__name__})") from None
        time.sleep(2 * attempt)


def get_json(url, token):
    try:
        return json.loads(call(url, token).decode("utf-8"))
    except ValueError:
        raise Unanswered(f"{urllib.parse.urlsplit(url).path} is not JSON") from None


# ---- the list


def pattern(glob):
    """The regular expression for one glob; ValueError, which never quotes it, when it is not in the form above."""
    if glob.startswith("!") or glob != glob.strip(" \t") or re.search(r"[\0\r\\\[\]{}]", glob):
        raise ValueError("a character that has no meaning here")
    for segment in glob.removesuffix("/").split("/"):
        if segment in ("", ".", "..") or ("**" in segment and segment != "**"):
            raise ValueError("a segment in the wrong form")
    if glob.endswith("/"):
        glob += "**"
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif glob.startswith("**", i):
            out, i = out + ".*", i + 2
        elif glob[i] in "*?":
            out, i = out + ("[^/]*" if glob[i] == "*" else "[^/]"), i + 1
        else:
            out, i = out + re.escape(glob[i]), i + 1
    return re.compile(out + r"\Z", re.DOTALL)


def patterns(body):
    """The compiled list. Refuses a file that may be cut short or is not text; a malformed line lists every path."""
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("the floor list is not UTF-8") from None
    if text.startswith("\ufeff") or not text.endswith("\n"):
        raise Refused("the floor list starts with a byte order mark or has no final line end")
    out, wrong = [], []
    for number, line in enumerate(text.split("\n"), 1):
        if line.strip(" ") and not line.startswith("#"):
            try:
                out.append(pattern(line))
            except ValueError:
                wrong.append(str(number))
    if wrong:  # numbers only: the list is private, this log is not
        print(f"the floor list is in the wrong form at line {', '.join(wrong)}, so every path counts as listed")
        return [re.compile(".*", re.DOTALL)]
    if not out:
        raise Refused("the floor list holds no pattern")
    return out


def read_list(env):
    """The list at the commit the repository's `main` branch points to; read by commit, since a tag may be named main."""
    where, token = f"{env['SERVER_URL']}/api/v1/repos/{env['FLOOR_REPO']}", env["FLOOR_TOKEN"]
    try:
        sha = get_json(f"{where}/branches/main", token)["commit"]["id"]
    except (KeyError, TypeError):
        raise Refused("the floor list's repository names no main") from None
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise Refused("the floor list's repository names no main")
    return patterns(call(f"{where}/raw/{urllib.parse.quote(env['FLOOR_PATH'])}?ref={sha}", token))


# ---- the change


def git(git_dir, *args, no=None, **env):
    """What git prints. `no` is what its exit code 1 means, where that is an answer: refused at once. Any other failure is
    git's own trouble (every command here can be run again), so it is tried again like the forge, and then refused too.
    Each one is in the log with git's exit code and words: a check that is red by chance must say why."""
    for attempt in range(1, TRIES + 1):
        done = subprocess.run(  # noqa: S603 -- a fixed command, no shell; the names are git's own ids
            ["git", "--git-dir", git_dir, "-c", "core.quotePath=false", *args],  # noqa: S607 -- the image's own git
            check=False,  # judged below
            capture_output=True,
            stdin=subprocess.DEVNULL,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **env},
        )
        if done.returncode == 0:
            return done.stdout
        if done.returncode == 1 and no:
            raise Refused(no)
        print(f"git {args[0]} ended with {done.returncode}: {done.stderr.decode('utf-8', 'replace').strip()[-300:]!a}")
        if attempt < TRIES:
            time.sleep(2 * attempt)
    raise Refused(f"git {args[0]} failed {TRIES} times (exit code {done.returncode}), so the change cannot be read")


def parse_name_status(raw):
    """The paths in `git diff --name-status -z` output."""
    try:
        fields = raw.decode("utf-8").split("\0")
    except UnicodeDecodeError:
        raise Refused("a changed path is not UTF-8") from None
    if fields.pop() != "":
        raise Refused("git's list of changed paths is cut short")
    paths, i = [], 0
    while i < len(fields):
        if fields[i][:1] not in tuple(STATUSES):
            raise Refused("git's list of changed paths has an unknown status")
        count = 2 if fields[i][0] in "RC" else 1
        got = fields[i + 1 : i + 1 + count]
        if len(got) != count or not all(got):
            raise Refused("git's list of changed paths has a record without its path")
        paths += got
        i += 1 + count
    if any(re.search(r"[\x00-\x1f\x7f-\x9f]", path) for path in paths):
        raise Refused("a changed path holds a control character")
    return paths


def changed_paths(git_dir, head):
    """What the branch changed since it left main, and what merging it would change on main: a path in either counts."""
    main = "refs/heads/main"
    bases = git(git_dir, "merge-base", "--all", main, head, no="the branch has no commit in common with main").split()
    if len(bases) != 1:
        raise Refused(f"main and the head have {len(bases)} merge bases, not one: merge main into the branch")
    clash = "the change conflicts with main: merge main into the branch"
    tree = git(git_dir, "merge-tree", "--write-tree", main, head, no=clash).split(b"\n", 1)[0].decode("ascii", "replace")
    if not SHA.fullmatch(tree):
        raise Refused("the merge with main cannot be computed")
    diff = ("diff", "--name-status", "-z", "--no-renames", "--ignore-submodules=none")
    return set(parse_name_status(git(git_dir, *diff, f"{main}...{head}"))) | set(
        parse_name_status(git(git_dir, *diff, main, tree))
    )


def check_pull(pull, repo, head):
    """The pull request is from a branch of this repository into its main, and still at the head being judged."""
    try:
        base, source = pull["base"], pull["head"]
        if base["ref"] != "main" or base["repo"]["full_name"] != repo:
            raise Refused("the pull request does not target main")
        if source["repo"]["full_name"] != repo:
            raise Refused("the branch is in a fork: open the pull request from a branch of this repository")
        if source["sha"] != head:
            raise Refused("the pull request has moved on; the newer push's run decides")
    except (KeyError, TypeError):
        raise Refused("the pull request cannot be read") from None


# ---- the approval


def read_all(url, token):
    """Every row of a paged list, by id. The forge leaves out rows this token may not see after it has cut the pages, so
    an empty page is not the end: every page up to PAGES is read, and a list that reaches the last one is refused."""
    out = {}
    for page in range(1, PAGES + 1):
        rows = get_json(f"{url}?limit={PAGE}&page={page}", token)
        try:
            if not isinstance(rows, list):
                raise TypeError
            out.update({row["id"]: row for row in rows})
        except (KeyError, TypeError):
            raise Refused(f"{urllib.parse.urlsplit(url).path} cannot be read") from None
    if rows:
        raise Refused(f"{urllib.parse.urlsplit(url).path} is too long to read: open a new pull request")
    return list(out.values())


def check_timeline(url, token):
    """Refuses an approved pull request whose target branch was ever changed: the head stays the same then and the forge
    keeps the approvals, though they were given to another diff.

    Pages cannot show that they are all: a row the forge leaves out still takes its place on one, so enough of them would
    hide a later row. Asked for no page, the forge gives every row at once, whatever the limit. `limit=1` shows whether it
    did: a first push and an approval are two rows at least, so fewer means a cut list."""
    rows = get_json(f"{url}?limit=1", token)
    if not isinstance(rows, list) or not all(isinstance(row, dict) and "id" in row for row in rows):
        raise Refused(f"{urllib.parse.urlsplit(url).path} cannot be read")
    if any(row.get("type") == "change_target_branch" for row in rows):
        raise Refused("the pull request's target branch was changed, so an approval may be for another diff: open a new pull request")
    if len(rows) < 2:
        raise Refused("the forge shows fewer than two rows of an approved pull request's timeline, so it cut the list")


def approved(reviews, approver, head):
    """The approver's newest verdict must be a live approval of the head. A dismissed verdict still counts as the
    newest, so a dismissal never brings an older approval back."""
    try:
        verdicts = [
            r
            for r in reviews
            if (r["user"] or {}).get("login") == approver and r["state"] in ("APPROVED", "REQUEST_CHANGES")
        ]
        if not verdicts:
            return False
        newest = max(verdicts, key=lambda r: r["id"])
        return newest["state"] == "APPROVED" and newest["dismissed"] is False and newest["commit_id"] == head
    except (KeyError, TypeError, AttributeError):
        raise Refused("the reviews cannot be read") from None


def judge(env, pr, head, listed):
    """Why the pull request may merge; Refused when it may not."""
    here, token, reviewer = f"{env['SERVER_URL']}/api/v1/repos/{env['REPO']}", env["JOB_TOKEN"], env["FLOOR_APPROVER"]
    check_pull(get_json(f"{here}/pulls/{pr}", token), env["REPO"], head)
    hits = sorted(p for p in changed_paths(env["GIT_DIR"], head) if any(x.match(p) for x in listed))
    if not hits:
        return "no changed path is on the security list"
    if not approved(read_all(f"{here}/pulls/{pr}/reviews", token), reviewer, head):
        named = ", ".join(ascii(p) for p in hits[:10]) + (" and more" if len(hits) > 10 else "")
        raise Refused(f"{reviewer} must approve {head[:12]}, because it changes: {named}")
    check_timeline(f"{here}/issues/{pr}/timeline", token)
    return f"{len(hits)} listed path(s), approved by {reviewer} at {head[:12]}"


# ---- the sweep


def fetch(env, pr):
    """Brings the pull request's head into GIT_DIR, as data. The token goes through git's environment, never a command line."""
    basic = base64.b64encode(f"x-access-token:{env['JOB_TOKEN']}".encode()).decode()
    git(
        env["GIT_DIR"],
        "fetch",
        "-q",
        "--no-tags",
        f"{env['SERVER_URL']}/{env['REPO']}.git",
        f"+refs/pull/{pr}/head:refs/pull/{pr}/head",
        GIT_CONFIG_COUNT="1",
        GIT_CONFIG_KEY_0="http.extraHeader",
        GIT_CONFIG_VALUE_0=f"AUTHORIZATION: basic {basic}",
    )


def open_pulls(here, token):
    """(number, head) of every open pull request into main."""
    out = {}
    for page in range(1, PAGES + 1):
        rows = get_json(f"{here}/pulls?state=open&limit={PAGE}&page={page}", token)
        try:
            if not rows:
                return sorted(out.items())
            out.update({int(p["number"]): p["head"]["sha"] for p in rows if p["base"]["ref"] == "main"})
        except (KeyError, TypeError, ValueError):
            break
    raise Unanswered("the open pull requests cannot be read")


def posted(here, token, head):
    """The state this check's status has at the head now, None when it has none. The forge gives the newest of each name."""
    for page in range(1, PAGES + 1):
        try:
            rows = get_json(f"{here}/commits/{head}/status?limit={PAGE}&page={page}", token)["statuses"]
            if not rows:
                return None
            for row in rows:
                if row["context"] == CONTEXT:
                    return row["status"]
        except (KeyError, TypeError):
            break
    raise Unanswered(f"the statuses of {head[:12]} cannot be read")


def sweep(env):
    """Posts the answer for each open pull request whose status says something else. The number it could not judge."""
    here, token = f"{env['SERVER_URL']}/api/v1/repos/{env['REPO']}", env["JOB_TOKEN"]
    listed, failed = read_list(env), 0
    for pr, head in open_pulls(here, token):
        try:
            if not isinstance(head, str) or not SHA.fullmatch(head):
                raise Unanswered("its head cannot be read")
            fetch(env, pr)
            try:
                state, why = "success", judge(env, pr, head, listed)
            except Unanswered:
                raise
            except Refused as err:
                state, why = "failure", str(err)
            before = posted(here, token, head)
            if before != state:
                body = {"context": CONTEXT, "state": state, "description": why[:140], "target_url": env.get("RUN_URL", "")}
                call(f"{here}/statuses/{head}", token, body)
            print(f"pull request {pr} at {head[:12]}: {before} -> {state}: {why}")
        except Refused as err:
            failed += 1
            print(f"::error::pull request {pr} is left as it is: {err}")
    return failed


def main(argv, env):
    if argv not in (["approval"], ["sweep"]):
        print("usage: security-floor.py approval|sweep", file=sys.stderr)
        return 2
    needs = ["SERVER_URL", "REPO", "JOB_TOKEN", "GIT_DIR", "FLOOR_REPO", "FLOOR_PATH", "FLOOR_TOKEN", "FLOOR_APPROVER"]
    try:
        missing = [name for name in needs + (["PR", "HEAD_SHA"] if argv == ["approval"] else []) if not env.get(name)]
        if missing:
            raise Refused(f"not set: {', '.join(missing)}")
        if argv == ["sweep"]:
            return 1 if sweep(env) else 0
        if not SHA.fullmatch(env["HEAD_SHA"]) or not re.fullmatch(r"[1-9][0-9]{0,8}", env["PR"]):
            raise Refused("the event names no pull request")
        print(judge(env, env["PR"], env["HEAD_SHA"], read_list(env)))
    except Refused as err:
        print(f"::error::{err}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ))
