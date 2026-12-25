#!/usr/bin/env bash
# scripts/guards/workflow-runner-guard.sh — refuse a Forgejo or GitHub workflow that could run a job in
# the PRIVATE staging copy of this repo, or put a public job onto the runners dedicated to it.
#
# WHY. The same code lives in the public repo runcove/ream and in a private
# copy, runcove-sec/artifacts-sec, which since 13 Dec 2026 is only a read-only staging place where an
# embargoed fix is pushed as a `sec/` branch to be read (docs/agent/runbooks/embargoed-fix.md); it has no
# CI and builds nothing. Its runners are still labelled runcove-sec and the private copy still has repo
# secrets, so no public job may run there or claim that label. The rules below keep it so:
#
#   1. every workflow file in .forgejo/workflows (ci.yml and any added later): every job has a job-level
#      `if:` with `github.repository == 'runcove/ream'` (FORGE_REPO below) as one of its top-level `&&`
#      conjuncts. No other name passes, and no `||` of names.
#      The guard keeps every gated job's `if:` in a form that both the server and the runner evaluate
#      to false outside the named repo, so these jobs do not run in the private staging copy. That holds only
#      for an `if:` the expression parser can read (an error is not a false), so the whole `if:` is read
#      with the evaluator's lexer (only space, tab, newline and carriage return are whitespace outside a
#      string literal; a word is letters, digits and _ - . *) and grammar, and one it cannot parse is refused.
#      A number is read as the lexer reads it: decimal `-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE]-?(0|[1-9][0-9]*))?` or
#      hex `-?0x(0|[1-9a-fA-F][0-9a-fA-F]*)` (no `+` sign, not even in an exponent, no `0X`, no leading zero), and, as
#      the parser reads it, an integer must fit 32 bits (-2147483648 to 2147483647, hex included) and a float must
#      be finite. Any control character (0x00-0x1F, 0x7F) other than tab, newline and carriage return is refused
#      anywhere in the value, a string literal included, and so is nesting deeper than 50 parentheses.
#      The gate is a conjunct, not just present: `gate || true`,
#      `!gate`, `(gate || x) && y` and the literal inside a string are all refused. And no job of
#      such a file has `runs-on` naming runcove-sec (or an expression, which could): the public
#      repo's jobs must not claim the dedicated runner.
#      The gate is also the FIRST top-level conjunct; the `if:` is read exactly as written (a value with
#      `${{` must be `${{ ... }}` with nothing before or after it, and a bare one has no leading or
#      trailing whitespace); and `[`, `]`, `{` or `}` outside a string literal is refused. The expression
#      evaluator reads those forms differently from this reader.
#      This repo's workflows only test; publishing has a repository of its own. So in .forgejo/workflows
#      the one secret is REAM_CI_REGISTRY_READ_TOKEN (CI_SECRET below), written `secrets.<name>`, and any other
#      use of the word `secrets` in a key or a value is refused (another name, an index, the context
#      passed whole; a shell comment in a `run:` counts, a YAML comment does not). The one exception is
#      FLOOR_READ_TOKEN, in security-floor.yml only (FILE_SECRET below): it reads the list of paths that need the
#      security reviewer's approval, which is kept outside this repo so that a pull request cannot change it. No job's `runs-on`
#      names deploy-docker, the deploy builder.
#   A job-level `if:` that is not a string (`if: false`) is refused too: write the gate and then
#   `&& false`. A job with a `uses:` (a called workflow) is refused: what it runs is not on this page.
#   2. .github/workflows (absent is fine): the same as rule 1, except that the gate is
#      `github.repository == 'tenfourty/ream'`, the public GitHub mirror that publish.yml runs on and
#      that PyPI's trusted publisher is pinned to (gating on runcove/ream would stop publishing
#      there). No file in it is special, none may name runcove-sec.
#      Forgejo reads this folder only when .forgejo/workflows does not exist, and a forge setting or
#      version change could change that; the gate keeps its jobs out of the private copy either way.
#
#   No file is special: a sec.yml, in either directory, is a public file like any other (the private
#   copy's own workflow, with its runner-label, order and supply-chain rules, was removed on 13 Dec 2026).
#
# FAIL CLOSED. Anything this cannot prove is a refusal: a missing .forgejo/workflows directory,
# one with no workflow in it, a file that does not parse, a workflow with a duplicate key, a merge
# key (<<), an anchor or alias, a second document, an explicit YAML tag (`!!str`, `!local`, `!`,
# on a key or a value), or a mapping key that is not a string (the plain `on` key aside, which
# PyYAML reads as true) (Forgejo's parser and this one must read it the same way), a symlink, or
# no jobs at all. A missing PyYAML is a failure, not a skip. Why the directory matters: Forgejo
# reads .github/workflows ONLY when .forgejo/workflows does not exist. This repo's
# .github/workflows/publish.yml (the GitHub mirror's PyPI release) is
# ignored while .forgejo/workflows exists; if that directory were ever renamed or emptied of its
# files, Forgejo would fall back to publish.yml. Rule 2 keeps it out of the private copy.
#
# HOW. Parsed with PyYAML (`python3` if it has it, else `uv run --with pyyaml`; CI's selftest step
# has uv), always through the one reader YAML_READER below. The `if:` is read
# by a small tokenizer for the expression syntax (single-quoted strings
# with '' as the escape, parentheses, && || ! == != < > <= >=), not by a regex: an `if:` that
# is wrapped in ${{ }} only as a whole is unwrapped, one that mixes ${{ }} with other text is refused.
# Workflow files are found recursively (*.yml, *.yaml in any letter case).
#
# Invocations:
#   scripts/guards/workflow-runner-guard.sh                       # the real tree: both workflow directories
#   scripts/guards/workflow-runner-guard.sh --dir <dir>           # another directory of Forgejo workflow files
#   scripts/guards/workflow-runner-guard.sh --github-dir <dir>    # another directory of GitHub workflow files
#   scripts/guards/workflow-runner-guard.sh --selftest
# One more mode: --install-uv <bin dir> puts the pinned uv there (the pins Dockerfile.ci repeats).
# The selftest runs from scripts/guards/run-selftests.sh (CI's `guard selftests` step in ci.yml).
# Run it before pushing a change to a workflow file.
#
# Exit codes: 0 ok, 1 refused (naming every file and job), 2 --selftest failed, 3 usage or cannot run.
set -uo pipefail
SELF="workflow-runner-guard"
FORGE_REPO="runcove/ream"       # the gate of .forgejo/workflows: this repo's one name on the forge
GITHUB_REPO="tenfourty/ream"    # the gate of .github/workflows: the public GitHub mirror (publish.yml)
USAGE="usage: $0 [--dir <dir> | --github-dir <dir> | --selftest | --install-uv <bin dir> | --help]"
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." >/dev/null 2>&1 && pwd)

PY=()
# pick_python — find a python3 that can import yaml; else uv with pyyaml. Sets PY, or returns 1.
pick_python() {
  if python3 -I -c 'import yaml' >/dev/null 2>&1; then
    PY=(python3 -I)
    return 0
  fi
  if command -v uv >/dev/null 2>&1 &&
    uv run --no-project --quiet --with 'pyyaml==6.0.3' python -I -c 'import yaml' >/dev/null 2>&1; then
    PY=(uv run --no-project --quiet --with 'pyyaml==6.0.3' python -I)
    return 0
  fi
  return 1
}

# The pinned uv (--install-uv): the release tarball of UV_VERSION for this machine's architecture,
# checked against the sha256 the release publishes beside it. Dockerfile.ci repeats these three
# values; scripts/guards/ci-image-pins-check.sh fails if the two differ.
UV_VERSION="0.13.5"
UV_SHA256_X86_64="f68d291c75783122dad58ab77def0e13f3233f358731db5d6d7e8715603b928f"
UV_SHA256_AARCH64="4bb69cf95ed13f23713bb7bc09f241896ea0c75b7c557e615a20604b82f9c403"

# verify_sha256 <file> <sum> — rc 0 only when <sum> is 64 hex digits and is the file's sha256.
verify_sha256() {
  case "$2" in *[!0-9a-f]* | "") return 1 ;; esac
  [ "${#2}" -eq 64 ] || return 1
  printf '%s  %s\n' "$2" "$1" | sha256sum -c --status -
}

# fetch_uv <dir> — download the pinned uv release for this machine into <dir>/uv (uv, uvx), checked
# against the sha256 above. rc 0 ok, 3 cannot.
fetch_uv() {
  local d=$1 arch sum
  case "$(uname -m)" in
    x86_64 | amd64) arch=x86_64 sum=$UV_SHA256_X86_64 ;;
    aarch64 | arm64) arch=aarch64 sum=$UV_SHA256_AARCH64 ;;
    *) echo "$SELF: REFUSED — no pinned uv for the architecture $(uname -m)" >&2; return 3 ;;
  esac
  if ! curl -fsSL --proto '=https' --tlsv1.2 --retry 3 -o "$d/uv.tar.gz" \
    "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-$arch-unknown-linux-gnu.tar.gz"; then
    echo "$SELF: REFUSED — could not download uv $UV_VERSION" >&2
    return 3
  fi
  if ! verify_sha256 "$d/uv.tar.gz" "$sum"; then
    echo "$SELF: REFUSED — the uv $UV_VERSION download does not match its pinned sha256" >&2
    return 3
  fi
  mkdir "$d/uv" && tar -xzf "$d/uv.tar.gz" -C "$d/uv" --strip-components=1 || return 3
}

# install_uv <bin dir> — put the pinned uv and uvx into <bin dir>.
install_uv() {
  local t
  [ -n "${1:-}" ] || { echo "$USAGE" >&2; return 3; }
  t=$(mktemp -d) || return 3
  if ! fetch_uv "$t"; then rm -rf "$t"; return 3; fi
  mkdir -p "$1" && install "$t/uv/uv" "$t/uv/uvx" "$1/"
  local rc=$?
  rm -rf "$t"
  return "$rc"
}

# YAML_READER — the one way this guard reads YAML, prepended to each embedded Python program below
# (check_dir), so every workflow and action file is read the same way.
# read_yaml(text) returns the list of documents, or raises Refused (a rule fired: the message names
# it) or yaml.YAMLError (the text does not parse cleanly). It refuses what a second parser could read
# differently: an anchor or alias, any explicit tag (`!!str`, `!!binary`, `!local`, `!`, on a key or a
# value, a scalar, a mapping or a sequence), a merge key (<<), a duplicate key, and any mapping key
# that does not load as a string (the plain key `on` aside, which PyYAML reads as true and the
# runner as the string "on").
read -r -d '' YAML_READER <<'PYEOF' || true
import yaml

MERGE_TAG = "tag:yaml.org,2002:merge"


class Refused(yaml.YAMLError):
    """A reading rule fired; the message says which ([rule: ...] where it has a name)."""


class Loader(yaml.SafeLoader):
    """SafeLoader that refuses what a second parser could read differently."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            if key_node.tag == MERGE_TAG:
                raise yaml.YAMLError("a merge key (<<) is not allowed")
            key = self.construct_object(key_node, deep=True)
            # Every mapping key must load as a string, so each rule that looks a key up by its name
            # sees every key. The one exception is the plain key `on` (see above).
            plain_on = (
                key is True and isinstance(key_node, yaml.ScalarNode)
                and key_node.value == "on" and key_node.style is None
            )
            if not isinstance(key, str) and not plain_on:
                raise Refused(
                    f"line {key_node.start_mark.line + 1}: a mapping key that is not a string "
                    f"(a {type(key).__name__}): workflow and action files may use only string mapping keys [rule: string keys]"
                )
            if key in seen:
                raise yaml.YAMLError(f"duplicate key {key!r}")
            seen.add(key)
        return super().construct_mapping(node, deep)


def read_yaml(text):
    for ev in yaml.parse(text, Loader=yaml.SafeLoader):
        if isinstance(ev, yaml.AliasEvent) or getattr(ev, "anchor", None):
            raise Refused("an anchor or alias: a parser could read it differently from Forgejo's")
        # PyYAML leaves `tag` None on every node written without an explicit tag.
        if getattr(ev, "tag", None) is not None:
            raise Refused(
                f"line {ev.start_mark.line + 1}: an explicit YAML tag ({str(ev.tag)[:80]}): "
                "workflow and action files may not use explicit YAML tags [rule: no explicit tags]"
            )
    return list(yaml.load_all(text, Loader=Loader))
PYEOF

# check_dir <dir> [forgejo|github] — prints a refusal per problem and a final count line; rc 0 clean,
# 1 refused, 3 cannot run (no PyYAML). forgejo (the default): the gate runcove/ream (FORGE_REPO),
# the directory must exist and hold a workflow. github: the gate tenfourty/ream, no special file,
# and a missing directory or one with no workflow is fine.
check_dir() {
  local kind=${2:-forgejo} repo
  case "$kind" in
    forgejo) repo=$FORGE_REPO ;;
    github) repo=$GITHUB_REPO ;;
    *) echo "$SELF: unknown kind $kind" >&2; return 3 ;;
  esac
  if [ "${#PY[@]}" -eq 0 ] && ! pick_python; then
    echo "$SELF: REFUSED — no PyYAML: neither python3 nor uv (with pyyaml) can parse the workflows, and an unchecked workflow is a refused one" >&2
    return 3
  fi
  { printf '%s\n' "$YAML_READER"; cat; } <<'PYEOF' | "${PY[@]}" - "$1" "$kind" "$repo"
import pathlib
import re
import sys

import yaml

SELF = "workflow-runner-guard"
KIND = sys.argv[2]  # "forgejo" or "github"
GATE_REPO = sys.argv[3]  # the one name a gate may test
DEPLOY_LABEL = "deploy-docker"  # the deploy builder's label: no job in .forgejo/workflows may name it
CI_SECRET = "REAM_CI_REGISTRY_READ_TOKEN"  # the one secret .forgejo/workflows may read
# The word `secrets` (context names are read in any letter case) not followed by exactly `.<CI_SECRET>`.
FILE_SECRET = {"security-floor.yml": "FLOOR_READ_TOKEN"}  # one more, in the one file of that exact path


def other_secret(rel):
    names = "|".join([CI_SECRET, *([FILE_SECRET[rel]] if rel in FILE_SECRET else [])])
    return re.compile(rf"(?<![A-Za-z0-9_])(?i:secrets)(?![A-Za-z0-9_])(?!\.(?:{names})(?![A-Za-z0-9_-]))")


SEC_LABEL = "runcove-sec"  # the label of the runners dedicated to the private repo: no public job may name it


def is_gate_term(c):
    """One equality `github.repository == '<GATE_REPO>'`, exactly (string compare, so a different
    case or a space inside the quotes is not the name)."""
    return (
        len(c) == 3
        and c[0] == ("w", "github.repository")
        and c[1] == ("op", "==")
        and c[2] == ("str", GATE_REPO)
    )

problems = []


def refuse(where, why):
    problems.append(f"{SELF}: REFUSED {where}: {why}")


# The expression lexer of the evaluator (actionlint's, which the forge reads the same way): outside a
# string literal only space, \t, \n and \r are whitespace, and a word is made of the characters below.
# Anything else (another Unicode space, `"`, `@`, `;`, `#`, `$`, ...) is not a token: the evaluator
# errors, and a job whose `if:` errors is sent to a runner (only a false result skips it).
# actionlint v1.7.12 expr_lexer.go lexNum/lexHexInt and expr_parser.go parseInt/parseFloat: a number is
# the two forms below; an integer (no fraction or exponent, hex included) must pass ParseInt(v, 0, 32),
# a float ParseFloat(v, 64) without overflow to infinity. The lexer has no `+`, no `0X`, no leading zero.
WORD_CHARS = re.compile(r"[A-Za-z0-9_.*-]+")
IDENT = r"[A-Za-z_][A-Za-z0-9_-]*"
WORD_PATH = re.compile(rf"{IDENT}(\.({IDENT}|\*))*")  # a context path, a function name, true/false/null
WORD_DEREF = re.compile(rf"(\.({IDENT}|\*))+")  # `.name` or `.*` after a call or a parenthesis
WORD_HEX = re.compile(r"-?0x(0|[1-9a-fA-F][0-9a-fA-F]*)")
WORD_DECIMAL = re.compile(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE]-?(0|[1-9][0-9]*))?")
INT32 = range(-(2**31), 2**31)
MAX_DEPTH = 50  # nested parentheses; the recursive reader below uses about ten frames a level


def number_problem(w):
    """None if w is a number the evaluator reads, else why not. Raises nothing."""
    if WORD_HEX.fullmatch(w):
        is_int = True
    elif WORD_DECIMAL.fullmatch(w):
        is_int = not any(c in w for c in ".eE")
    else:
        return f"{w!r} is not a number the evaluator's lexer reads"
    try:
        if is_int:
            if int(w, 0) not in INT32:
                return f"the integer {w!r} does not fit 32 bits"
        elif float(w) in (float("inf"), float("-inf")):
            return f"the number {w!r} is not finite"
    except ValueError:
        return f"the number {w!r} is out of range"
    return None


def tokenize(s):
    toks, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c in " \t\n\r":
            i += 1
            continue
        if c == "'":
            j, buf = i + 1, []
            while True:
                if j >= n:
                    raise ValueError("an unterminated string")
                if s[j] == "'":
                    if j + 1 < n and s[j + 1] == "'":
                        buf.append("'")
                        j += 2
                        continue
                    break
                buf.append(s[j])
                j += 1
            toks.append(("str", "".join(buf)))
            i = j + 1
            continue
        if s[i : i + 2] in ("&&", "||", "==", "!=", "<=", ">="):
            toks.append(("op", s[i : i + 2]))
            i += 2
            continue
        if c in "()!,<>":
            toks.append(("op", c))
            i += 1
            continue
        if c in "&|=":
            raise ValueError(f"a stray {c!r}")
        # Rule: no `[`, `]`, `{` or `}` outside a string literal (an index expression, or text the
        # evaluator would read around the `}}`, is not read here).
        if c in "[]{}":
            raise ValueError("a bracket or brace outside a string literal")
        m = WORD_CHARS.match(s, i)
        if not m:
            raise ValueError(f"the character {c!r} outside a string literal")
        toks.append(("w", m.group()))
        i = m.end()
    return toks


def check_grammar(toks):
    """Parse the whole token list as the evaluator's expression grammar (loosest to tightest: ||, &&,
    == !=, < <= > >=, !; operands: a string, a number, a context path, a call, a parenthesised
    expression), or raise ValueError. An `if:` the evaluator cannot parse is sent to a runner, so no
    conjunct after the gate may be one it would reject. Index brackets are refused by the tokenizer."""
    pos = 0

    def peek():
        return toks[pos] if pos < len(toks) else None

    def take():
        nonlocal pos
        t = peek()
        pos += 1
        return t

    def binary(ops, sub):
        sub()
        while peek() is not None and peek()[0] == "op" and peek()[1] in ops:
            take()
            sub()

    def expr():
        binary(("||",), and_)

    def and_():
        binary(("&&",), eq)

    def eq():
        binary(("==", "!="), cmp_)

    def cmp_():
        binary(("<", "<=", ">", ">="), unary)

    def unary():
        while peek() == ("op", "!"):
            take()
        operand()

    def deref():
        while peek() is not None and peek()[0] == "w" and WORD_DEREF.fullmatch(peek()[1]):
            take()

    def operand():
        t = take()
        if t is None:
            raise ValueError("the expression ends where an operand is expected")
        if t[0] == "str":
            return
        if t == ("op", "("):
            expr()
            if take() != ("op", ")"):
                raise ValueError("a missing )")
            deref()
        elif t[0] == "w":
            if WORD_HEX.fullmatch(t[1]) or WORD_DECIMAL.fullmatch(t[1]):
                why = number_problem(t[1])
                if why:
                    raise ValueError(why)
                return
            if not WORD_PATH.fullmatch(t[1]):
                raise ValueError(f"{t[1]!r} is not a name or a number")
            if peek() == ("op", "("):
                if "." in t[1]:
                    raise ValueError(f"{t[1]!r} is called but is not a function name")
                take()
                if peek() == ("op", ")"):
                    take()
                else:
                    while True:
                        expr()
                        u = take()
                        if u == ("op", ")"):
                            break
                        if u != ("op", ","):
                            raise ValueError("a call argument list is not closed")
                deref()
        else:
            raise ValueError(f"unexpected {t[1]!r}")

    expr()
    if pos != len(toks):
        raise ValueError(f"unexpected {toks[pos][1]!r} after a complete expression")


def split_top(toks, op):
    parts, depth = [[]], 0
    for t in toks:
        if t == ("op", "("):
            depth += 1
        elif t == ("op", ")"):
            depth -= 1
            if depth < 0:
                raise ValueError("unbalanced parentheses")
        if depth == 0 and t == ("op", op):
            parts.append([])
            continue
        parts[-1].append(t)
    if depth != 0:
        raise ValueError("unbalanced parentheses")
    return parts


def strip_parens(toks):
    while len(toks) >= 2 and toks[0] == ("op", "(") and toks[-1] == ("op", ")"):
        depth = 0
        for k, t in enumerate(toks):
            if t == ("op", "("):
                depth += 1
            elif t == ("op", ")"):
                depth -= 1
            if depth == 0 and k < len(toks) - 1:
                return toks  # the first ( closes before the end: not one wrapper
        toks = toks[1:-1]
    return toks


def conjuncts(toks):
    toks = strip_parens(toks)
    if len(split_top(toks, "||")) > 1:
        # a || group is one opaque conjunct: it must not be cut at the && inside one of its terms
        return [toks]
    parts = split_top(toks, "&&")
    if len(parts) == 1:
        return [toks]
    out = []
    for p in parts:
        out += conjuncts(p)
    return out


def gate_problem(expr):
    """None if expr has the gate as a top-level conjunct, else why not."""
    for c in expr:
        if (c < " " and c not in "\t\n\r") or c == "\x7f":
            return f"the `if:` holds the control character U+{ord(c):04X} [rule: control characters]"
    s = expr  # as written: no strip, so text or whitespace outside ${{ }} is seen
    if "${{" in s or "}}" in s:
        m = re.fullmatch(r"\$\{\{(.*)\}\}", s, re.S)
        if not m or "${{" in m.group(1) or "}}" in m.group(1):
            return "the `if:` mixes ${{ }} with other text"
        s = m.group(1)
    elif s != s.strip():
        return "the `if:` has whitespace or a newline before or after it"
    try:
        toks0 = tokenize(s)
        depth = 0
        for t in toks0:
            depth += (t == ("op", "(")) - (t == ("op", ")"))
            if depth > MAX_DEPTH:
                raise ValueError(f"nested too deep: more than {MAX_DEPTH} parentheses")
        check_grammar(toks0)
        toks = strip_parens(toks0)
        if len(split_top(toks, "||")) > 1:
            return "the `if:` has a top-level || (it could be true without the gate)"
        cs = conjuncts(toks)
    except ValueError as e:
        return f"the `if:` could not be read ({e})"
    except RecursionError:
        return "the `if:` could not be read (nested too deep)"
    ok = [is_gate_term(c) for c in cs]
    if not any(ok):
        return f"the `if:` has no top-level conjunct `github.repository == '{GATE_REPO}'`"
    if not ok[0]:
        return "the gate is not the first top-level conjunct of the `if:`"
    return None


def leaves(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, list):
        for x in v:
            yield from leaves(x)
    elif isinstance(v, dict):
        for x in v.values():
            yield from leaves(x)
    else:
        yield repr(v)


def strings(v):
    """Every string in a parsed document, mapping keys included."""
    if isinstance(v, str):
        yield v
    elif isinstance(v, list):
        for x in v:
            yield from strings(x)
    elif isinstance(v, dict):
        for k, x in v.items():
            yield from strings(k)
            yield from strings(x)


def check_file(path, rel):
    """Returns the number of jobs seen."""
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        refuse(rel, f"cannot be read as UTF-8 ({e})")
        return 0
    try:
        docs = read_yaml(text)
    except Refused as e:
        refuse(rel, str(e))
        return 0
    except (yaml.YAMLError, TypeError, ValueError) as e:
        refuse(rel, f"does not parse cleanly ({str(e).splitlines()[0] if str(e) else type(e).__name__})")
        return 0
    if len(docs) != 1:
        refuse(rel, f"{len(docs)} YAML documents (exactly one is read)")
        return 0
    doc = docs[0]
    if KIND == "forgejo":
        for text in strings(doc):
            for m in other_secret(rel).finditer(text):
                near = text[m.start() : m.start() + 60].splitlines()[0]
                refuse(rel, f"{near!r}: the only secret here is `secrets.{FILE_SECRET.get(rel, CI_SECRET)}` [rule: one secret]")
    jobs = doc.get("jobs") if isinstance(doc, dict) else None
    if not isinstance(jobs, dict) or not jobs:
        refuse(rel, "no `jobs:` mapping with a job in it")
        return 0
    for jid, job in jobs.items():
        where = f"{rel} job {jid!s}"
        if not isinstance(job, dict):
            refuse(where, "is not a mapping")
            continue
        if "uses" in job:
            refuse(where, "has a job-level `uses:` (a called workflow is not checked here)")
        ro = job.get("runs-on")
        for leaf in (leaves(ro) if "runs-on" in job else []):
            if SEC_LABEL in leaf.casefold():
                refuse(where, f"`runs-on` names {SEC_LABEL}, the dedicated runner's label, in a public workflow")
            if KIND == "forgejo" and DEPLOY_LABEL in leaf.casefold():
                refuse(where, f"`runs-on` names {DEPLOY_LABEL}, the deploy builder: publishing has its own repository")
            if "${{" in leaf:
                refuse(where, "`runs-on` is an expression, which could name the dedicated runner")
        cond = job.get("if")
        if "if" not in job:
            refuse(where, f"has no job-level `if:` (the private copy would run it: gate it with `github.repository == '{GATE_REPO}'`)")
        elif not isinstance(cond, str):
            refuse(where, f"`if:` is {cond!r}, not a string: write the gate, then `&& false`")
        else:
            why = gate_problem(cond)
            if why:
                refuse(where, why)
    return len(jobs)


def main():
    root = pathlib.Path(sys.argv[1])
    nfiles = njobs = 0
    if KIND == "github" and not root.exists() and not root.is_symlink():
        print(f"{SELF}: ok, {root} is absent: no GitHub workflow to hold")
        return 0
    if root.is_symlink():
        refuse(str(root), "is a symlink")
    elif not root.is_dir():
        refuse(str(root), "is not a directory" + (" (Forgejo would read .github/workflows instead)" if KIND == "forgejo" else ""))
    else:
        files = sorted(
            p for p in root.rglob("*") if p.suffix.lower() in (".yml", ".yaml") and not p.is_dir()
        )
        for p in root.rglob("*"):
            if p.is_symlink():
                refuse(p.relative_to(root).as_posix(), "is a symlink")
        for p in files:
            if p.is_symlink():
                continue
            nfiles += 1
            njobs += check_file(p, p.relative_to(root).as_posix())
        if nfiles == 0:
            if KIND == "forgejo":
                refuse(str(root), "holds no workflow file")
        elif njobs == 0:
            refuse(str(root), "holds no job")
    for line in problems:
        print(line)
    if problems:
        print(f"{SELF}: {len(problems)} refusal(s)")
        return 1
    if KIND == "forgejo":
        print(f"{SELF}: ok, {nfiles} workflow files, {njobs} jobs ({njobs} gated to {GATE_REPO}, "
              f"none on {SEC_LABEL})")
    else:
        print(f"{SELF}: ok, {nfiles} GitHub workflow files, {njobs} jobs ({njobs} gated to {GATE_REPO}, "
              f"none on {SEC_LABEL})")
    return 0


sys.exit(main())
PYEOF
}

# ---- the selftest: fixture workflow directories, pass and refuse cases ----
selftest() {
  local fail=0
  tmp=$(mktemp -d) # global, so the EXIT trap still sees it
  trap 'rm -rf "$tmp"' EXIT
  local G="github.repository == 'runcove/ream'"

  # pubwf <dir> <file> <raw job line>... — a workflow, one job per argument (j1, j2, ...) whose
  # extra line is the argument verbatim; "-" adds no line.
  pubwf() {
    local d=$1 f=$2 n=0 a
    shift 2
    mkdir -p "$d"
    {
      printf 'name: x\n"on": push\njobs:\n'
      for a in "$@"; do
        n=$((n + 1))
        printf '  j%s:\n    runs-on: docker-light\n' "$n"
        [ "$a" = "-" ] || printf '    %s\n' "$a"
        printf '    steps:\n      - run: echo hi\n'
      done
    } >"$d/$f"
  }
  local H="github.repository == 'tenfourty/ream'"
  # run_case <kind> <label> <want rc> <dir> [want text in the output]; case_ checks a Forgejo
  # directory, gcase_ a GitHub one
  run_case() {
    local out rc kind=$1
    shift
    out=$(check_dir "$3" "$kind" 2>&1)
    rc=$?
    if [ "$rc" != "$2" ]; then
      printf '  FAIL  %s (rc=%s, want %s)\n%s\n' "$1" "$rc" "$2" "$(printf '%s\n' "$out" | sed 's/^/        /')"
      fail=1
    elif [ -n "${4:-}" ] && ! grep -qF -- "$4" <<< "$out"; then
      printf '  FAIL  %s (rc ok, but the output lacks "%s")\n%s\n' "$1" "$4" "$(printf '%s\n' "$out" | sed 's/^/        /')"
      fail=1
    else
      printf '  ok    %s\n' "$1"
    fi
  }
  case_() { run_case forgejo "$@"; }
  gcase_() { run_case github "$@"; }

  # --- passes ---
  local d=$tmp/p1
  pubwf "$d" ci.yml "if: \"$G\""
  case_ "a gated public job" 0 "$d" "1 workflow files, 1 jobs (1 gated to runcove/ream, none on runcove-sec)"
  d=$tmp/p2
  pubwf "$d" ci.yml \
    "if: \"$G && !contains(github.event.head_commit.message, '[skip ci]')\"" \
    "if: \"$G && !contains(github.event.head_commit.message, '[skip ci]') && github.ref == 'refs/heads/main'\"" \
    "if: \"($G)\"" \
    "if: \"${G//==/ == }\"" \
    "if: \"\${{ $G && always() }}\"" \
    "if: \"$G && (github.ref == 'refs/heads/main' || github.event_name == 'push')\"" \
    "if: \"($G && success()) && needs.a.result == 'success'\"" \
    "if: \"$G && false\"" \
    "if: >-
      $G &&
      needs.image.outputs.core_ref != ''"
  case_ "gates written as a conjunct in many forms" 0 "$d" "9 jobs"
  d=$tmp/p3
  pubwf "$d" ci.yml "if: \"$G\""
  pubwf "$d" sec.yml "if: \"$G\""
  case_ "a sec.yml is an ordinary public file: gated, it passes" 0 "$d" "2 workflow files"
  d=$tmp/p4
  pubwf "$d" ci.yml "if: \"$G\""
  pubwf "$d" other.yaml "if: \"$G\""
  case_ "a second public file, .yaml" 0 "$d" "2 workflow files"
  d=$tmp/p5
  pubwf "$d" ci.yml "if: \"$G\""
  printf 'ignored: not a workflow\n' >"$d/notes.txt"
  case_ "a non-yaml file in the directory is not read" 0 "$d" "1 workflow files"

  # --- refusals: the directory ---
  case_ "a missing directory" 1 "$tmp/nope" "is not a directory"
  mkdir -p "$tmp/empty"
  case_ "a directory with no workflow" 1 "$tmp/empty" "holds no workflow file"
  d=$tmp/r_nojobs
  mkdir -p "$d"
  printf 'name: x\n"on": push\njobs: {}\n' >"$d/ci.yml"
  case_ "a workflow with no job" 1 "$d" "no \`jobs:\` mapping"
  d=$tmp/r_symlink
  pubwf "$d" ci.yml "if: \"$G\""
  ln -s ci.yml "$d/alias.yml"
  case_ "a symlink in the directory" 1 "$d" "is a symlink"

  # --- refusals: a public job's gate ---
  d=$tmp/r1
  pubwf "$d" ci.yml "if: \"$G\"" -
  case_ "a public job with no if" 1 "$d" "ci.yml job j2: has no job-level"
  d=$tmp/r2
  pubwf "$d" ci.yml "if: \"github.repository != 'runcove-sec/artifacts-sec'\""
  case_ "the old negative gate" 1 "$d" "no top-level conjunct"
  d=$tmp/r3
  pubwf "$d" ci.yml "if: \"$G || true\""
  case_ "gate || true" 1 "$d" "top-level ||"
  pubwf "$d" ci.yml "if: \"true || $G\""
  case_ "true || gate" 1 "$d" "top-level ||"
  pubwf "$d" ci.yml "if: \"$G && github.ref == 'refs/heads/main' || always()\""
  case_ "gate && x || y" 1 "$d" "top-level ||"
  pubwf "$d" ci.yml "if: \"($G || true) && github.ref == 'refs/heads/main'\""
  case_ "(gate || true) && x" 1 "$d" "no top-level conjunct"
  pubwf "$d" ci.yml "if: \"($G || true)\""
  case_ "(gate || true) alone" 1 "$d" "top-level ||"
  pubwf "$d" ci.yml "if: \"! $G\""
  case_ "the gate negated" 1 "$d" "no top-level conjunct"
  pubwf "$d" ci.yml "if: \"$G == false\""
  case_ "the gate compared to false" 1 "$d" "no top-level conjunct"
  pubwf "$d" ci.yml "if: \"github.repository == 'runcove/artifacts-sec'\""
  case_ "another repo name" 1 "$d" "no top-level conjunct"
  pubwf "$d" ci.yml "if: \"github.repository == 'runcove/ream-sec'\""
  case_ "another repo name that starts with this one's" 1 "$d" "no top-level conjunct"
  pubwf "$d" ci.yml "if: \"github.repository == 'Runcove/Ream'\""
  case_ "the gate in another letter case" 1 "$d" "no top-level conjunct"
  pubwf "$d" ci.yml "if: \"github.repository != 'runcove/ream'\""
  case_ "the gate with !=" 1 "$d" "no top-level conjunct"
  pubwf "$d" ci.yml "if: \"contains(github.event.head_commit.message, '${G//\'/\'\'}')\""
  case_ "the gate text inside a string" 1 "$d" "no top-level conjunct"
  pubwf "$d" ci.yml "if: \"github.event.repository.full_name == 'runcove/ream'\""
  case_ "a different context for the same name" 1 "$d" "no top-level conjunct"
  pubwf "$d" ci.yml "if: false"
  case_ "if: false (a boolean)" 1 "$d" "not a string"
  pubwf "$d" ci.yml "if: \"\""
  case_ "an empty if" 1 "$d" "could not be read"
  pubwf "$d" ci.yml "if: \"$G & true\""
  case_ "a stray single &" 1 "$d" "could not be read"
  pubwf "$d" ci.yml "if: \"($G && true\""
  case_ "unbalanced parentheses" 1 "$d" "could not be read"
  pubwf "$d" ci.yml "if: \"x \${{ $G }}\""
  case_ "\${{ }} mixed with other text" 1 "$d" "mixes"
  pubwf "$d" ci.yml "uses: ./.forgejo/workflows/x.yml" "if: \"$G\""
  case_ "a job-level uses" 1 "$d" "job-level \`uses:\`"
  # --- one name only: the repo's former name (runcove/artifacts) is no gate, alone or in a || ---
  local A="github.repository == 'runcove/artifacts'"
  d=$tmp/on_pass
  pubwf "$d" ci.yml \
    "if: \"$G\"" \
    "if: \"(  $G  )\"" \
    "if: \"($G) && github.ref == 'refs/heads/main' && false\"" \
    "if: \"\${{ ($G) && always() }}\""
  case_ "one name: the gate alone and in several positions" 0 "$d" "4 jobs"
  d=$tmp/on_r
  local one
  # an `if:` that is a || as a whole, whatever its terms are
  for one in \
    "($A || $G)" \
    "($G || $A)" \
    "(  $A  ||  $G  )" \
    "\${{ ($A || $G) }}" \
    "$A || $G" \
    "($G || $G)" \
    "($G || true)" \
    "($G || $A || true)" \
    "($G || 'x')" \
    "($G || github.repository == 'evil/x')" \
    "($G || github.repository == 'runcove/artifacts-sec')" \
    "($G || github.repository != 'runcove/ream')" \
    "($G || github.repository == 'runcove/Ream')" \
    "($G || github.event.repository.full_name == 'runcove/ream')" \
    "($G || ($G))" \
    "($G || !($G))" \
    "($G || $G && false)" \
    "($G || github.ref == 'refs/heads/main')" \
    "($G) || true" \
    "true || ($G)" \
    "($A || $G) || true" \
    "(github.ref == 'refs/heads/main' || $A || $G)" \
    "(x && $G || true)"; do
    pubwf "$d" ci.yml "if: \"$one\""
    case_ "one name: refuse the || [$one]" 1 "$d" "top-level ||"
  done
  # no top-level conjunct is the gate: the former name, a || group, or a near miss of the name
  for one in \
    "$A" \
    "($A)" \
    "$A && true" \
    "\${{ $A && always() }}" \
    "($A || $G) && !contains(github.event.head_commit.message, '[skip ci]')" \
    "($G || $A) && true" \
    "($G || $G) && true" \
    "\${{ ($A || $G) && always() }}" \
    "github.ref == 'refs/heads/main' && ($A || $G)" \
    "(github.ref == 'refs/heads/main' || $G) && true" \
    "($G && x || true) && y" \
    "($G && x || $A) && y" \
    "!($G)" \
    "!($A || $G)" \
    "($G) == false" \
    "$G != true" \
    "github.repository == 'runcove/Ream'" \
    "github.repository == 'RUNCOVE/ream'" \
    "github.repository == ' runcove/ream'" \
    "github.repository == 'runcove/ream '" \
    "github.repository == 'runcove/ream/'" \
    "github.repository == 'runcove/rea'" \
    "github.repository == 'runcove/artifacts,runcove/ream'" \
    "github.repository != 'runcove/ream'" \
    "GitHub.Repository == 'runcove/ream'"; do
    pubwf "$d" ci.yml "if: \"$one\""
    case_ "one name: no gate in [$one]" 1 "$d" "no top-level conjunct \`$G\`"
  done
  pubwf "$d" ci.yml "if: \"$G && true\"" "if: \"$A && true\""
  case_ "one name: one good job does not excuse one on the former name" 1 "$d" "ci.yml job j2: the \`if:\` has no top-level conjunct"
  pubwf "$d" ci.yml "if: \"$A && $G\""
  case_ "one name: the gate after the former name is not the first conjunct" 1 "$d" "not the first"
  # the GitHub mirror's gate is not widened: the forge's name does not pass there
  d=$tmp/on_gh
  pubwf "$d" publish.yml "if: \"($G || $A)\""
  gcase_ "the forge names in a || are no gate in .github/workflows" 1 "$d" "top-level ||"
  pubwf "$d" publish.yml "if: \"($H || $G)\""
  gcase_ "the mirror gate or the forge's is no gate in .github/workflows" 1 "$d" "top-level ||"

  # --- the three `if:` forms the expression evaluator reads differently from this reader ---
  # (1) a bracket outside a string literal
  d=$tmp/f1
  pubwf "$d" ci.yml "if: \"!github.event.x[true && ($G) && true]\""
  case_ "brackets: an index expression holding the gate" 1 "$d" "a bracket"
  pubwf "$d" ci.yml "if: \"$G && github.event.x[0]\""
  case_ "brackets: the gate first, then an index" 1 "$d" "a bracket"
  pubwf "$d" ci.yml "if: \"$G && github.event.x['y']\""
  case_ "brackets: the gate first, then a quoted index" 1 "$d" "a bracket"
  pubwf "$d" ci.yml "if: \"$G && github.event.x]\""
  case_ "brackets: a lone closing bracket" 1 "$d" "a bracket"
  pubwf "$d" ci.yml "if: \"$G && !contains(github.event.head_commit.message, '[skip ci]') && contains('a[0]', ']')\""
  case_ "brackets: only inside string literals is fine" 0 "$d"
  # (2) text outside ${{ }}, or whitespace around a bare expression
  d=$tmp/f2
  pubwf "$d" ci.yml "if: \" \${{ ($G) && true }}\""
  case_ "outside \${{ }}: a leading space" 1 "$d" "mixes"
  pubwf "$d" ci.yml "if: \"\\n\${{ ($G) && true }}\""
  case_ "outside \${{ }}: a leading newline" 1 "$d" "mixes"
  pubwf "$d" ci.yml "if: \"\${{ ($G) && true }}\\n\""
  case_ "outside \${{ }}: a trailing newline" 1 "$d" "mixes"
  pubwf "$d" ci.yml "if: \"\${{ ($G) && true }} \""
  case_ "outside \${{ }}: a trailing space" 1 "$d" "mixes"
  printf 'name: x\n"on": push\njobs:\n  a:\n    runs-on: docker-light\n    if: |\n      ${{ (%s) && true }}\n    steps:\n      - run: echo hi\n' "$G" >"$d/ci.yml"
  case_ "outside \${{ }}: a | block scalar (trailing newline)" 1 "$d" "mixes"
  pubwf "$d" ci.yml "if: \"$G\\n\""
  case_ "outside \${{ }}: a bare expression with a trailing newline" 1 "$d" "whitespace"
  pubwf "$d" ci.yml "if: \" $G\""
  case_ "outside \${{ }}: a bare expression with a leading space" 1 "$d" "whitespace"
  pubwf "$d" ci.yml "if: \"\\t$G\""
  case_ "outside \${{ }}: a bare expression with a leading tab" 1 "$d" "whitespace"
  pubwf "$d" ci.yml "if: \"\${{ ($G) && true }}\"" "if: \"\${{ $G }}\"" "if: \"\${{  $G && true  }}\"" "if: \"$G && true\""
  case_ "outside \${{ }}: exactly \${{ ... }} (space inside the braces is fine), or none" 0 "$d" "4 jobs"
  # a brace outside a string literal: text left after the first `}}` is read by the runner as text
  d=$tmp/f2b
  pubwf "$d" ci.yml "if: \"\${{ ($G) && true }}}\""
  case_ "braces: a stray } after the closing }} (quoted)" 1 "$d" "a bracket or brace"
  pubwf "$d" ci.yml "if: \${{ ($G) && true }}}"
  case_ "braces: a stray } after the closing }} (plain scalar)" 1 "$d" "a bracket or brace"
  pubwf "$d" ci.yml "if: \"\${{ $G && true }}}}\""
  case_ "braces: two stray } after the closing }}" 1 "$d" "mixes"
  pubwf "$d" ci.yml "if: \"$G && {true}\""
  case_ "braces: a { and } inside a bare expression" 1 "$d" "a bracket or brace"
  pubwf "$d" ci.yml "if: \"$G && x{\""
  case_ "braces: a lone { in a bare expression" 1 "$d" "a bracket or brace"
  pubwf "$d" ci.yml "if: \"\${{ $G && contains('}', 'x') && contains('{', 'y') }}\""
  case_ "braces: only inside string literals is fine" 0 "$d"
  # (3a) a conjunct the expression parser cannot read: the server errors on it and a job whose if: errors
  # is sent to a runner, so the guard reads the whole if: with the evaluator's lexer and grammar
  d=$tmp/f3a
  local probe
  for probe in "\${{ $G && \"x\" }}" "$G && true true" "$G && @" "$G && x;" "$G && ==x" "$G && !!" \
    "$G && $(printf '\u3000')true" "$G && $(printf '\u00a0')true" "$G && $(printf '\u2003')true" \
     "$G && x\$" "$G && contains(a,)" "$G &&" "$G && (a" "$G && a)" "$G && f.g(x)" "$G && 1.2.3" "$G && a b"; do
    pubwf "$d" ci.yml "if: $probe"
    case_ "unparseable conjunct refused: ${probe//[^ -~]/?}" 1 "$d" "could not be read"
  done
  pubwf "$d" ci.yml "if: $G && env.X" "if: $G && !contains(github.event.head_commit.message, 'a') && github.x.*.y == 1.5" \
    "if: \${{ $G && (a || b) && fromJSON('{}').x != -1 && 0x1F >= 2e3 && !!a }}" "if: $G && a<b"
  case_ "parseable later conjuncts stay accepted" 0 "$d" "4 jobs"
  # (3a') numbers and control characters, read as the expression lexer and parser read them (actionlint
  # v1.7.12 expr_lexer.go, expr_parser.go): one refusal row each
  for probe in "$G && +1 == 1" "$G && x == 1e+5" "$G && x == 0X1F" "$G && x == 01" "$G && x == 00.5" "$G && x == -01" \
    "$G && x == 1e05" "$G && x == 0x00" "$G && x == 2147483648" "$G && x == 0x80000000" "$G && x == 1e400" \
    "$G && x == -2147483649" "$G && x == 1e+05" "$G && x == 0x" "$G && x == 1." "$G && x == .5" "$G && x == 1_0"; do
    pubwf "$d" ci.yml "if: $probe"
    case_ "number refused: ${probe#"$G && "}" 1 "$d" "could not be read"
  done
  pubwf "$d" ci.yml "if: $G && x == 1" "if: $G && x == 0" "if: $G && x == -1" "if: $G && x == 1.5" "if: $G && x == 0.5" \
    "if: $G && x == 2e3" "if: $G && x == 1e-5" "if: $G && x == 0x1F" "if: $G && x == 0x0" "if: $G && x == 2147483647" \
    "if: $G && x == -2147483648" "if: $G && x == -0x80000000" "if: $G && x == 0x7fffffff" "if: $G && x == 1e0"
  case_ "numbers the lexer reads stay accepted (the int32 ends included)" 0 "$d" "14 jobs"
  # a control character anywhere in the value, a string literal included (a YAML double-quoted scalar carries it)
  for probe in 'a\0b' 'a\x01b' 'a\x1fb' 'a\x7fb' 'a\e' 'a\bb'; do
    pubwf "$d" ci.yml "if: \"$G && contains('$probe', 'x')\""
    case_ "control character refused in a string literal: $probe" 1 "$d" "control character"
  done
  pubwf "$d" ci.yml "if: \"$G && x\\0\""
  case_ "control character refused outside a string literal: NUL" 1 "$d" "control character"
  pubwf "$d" ci.yml "if: \"$G && contains('a\\tb\\nc\\rd', 'x')\""
  case_ "tab, newline and carriage return stay accepted inside a string literal" 0 "$d" "1 jobs"
  # nesting: the reader is recursive, so a bound with a named refusal (and RecursionError caught as well)
  local deep
  deep=$(printf '(%.0s' $(seq 400))a$(printf ')%.0s' $(seq 400))
  pubwf "$d" ci.yml "if: \"$G && $deep\""
  case_ "400 nested parentheses are refused by name" 1 "$d" "nested too deep"
  deep=$(printf '(%.0s' $(seq 50))a$(printf ')%.0s' $(seq 50))
  pubwf "$d" ci.yml "if: \"$G && $deep\""
  case_ "50 nested parentheses are accepted" 0 "$d" "1 jobs"
  deep=$(printf '(%.0s' $(seq 51))a$(printf ')%.0s' $(seq 51))
  pubwf "$d" ci.yml "if: \"$G && $deep\""
  case_ "51 nested parentheses are refused by the named limit" 1 "$d" "more than 50 parentheses"
  # (3) the gate must be the FIRST top-level conjunct
  d=$tmp/f3
  pubwf "$d" ci.yml "if: \"fromJSON('x') && ($G)\""
  case_ "gate position: a call before the gate" 1 "$d" "not the first"
  pubwf "$d" ci.yml "if: \"true && $G\""
  case_ "gate position: true before the gate" 1 "$d" "not the first"
  pubwf "$d" ci.yml "if: \"\${{ fromJSON('x') && $G }}\""
  case_ "gate position: a call before the gate, inside \${{ }}" 1 "$d" "not the first"
  pubwf "$d" ci.yml "if: \"a && b && $G\""
  case_ "gate position: second of three, third" 1 "$d" "not the first"
  pubwf "$d" ci.yml "if: \"!contains(github.event.head_commit.message, '[skip ci]') && $G\""
  case_ "gate position: a contains() before the gate" 1 "$d" "not the first"
  pubwf "$d" ci.yml "if: \"(github.ref == 'refs/heads/main' || github.event_name == 'push') && $G\""
  case_ "gate position: a parenthesised || before the gate" 1 "$d" "not the first"
  pubwf "$d" ci.yml "if: \"($G) && fromJSON('x')\"" "if: \"$G && a && b\"" "if: \"(($G) && a) && b\"" "if: \"\${{ ($G) && fromJSON('x') }}\""
  case_ "gate position: the gate first, a call after it" 0 "$d" "4 jobs"
  d=$tmp/r4
  mkdir -p "$d"
  printf 'name: x\n"on": push\njobs:\n  a:\n    runs-on: docker-light\n    # %s\n    steps:\n      - run: echo hi\n' "$G" >"$d/ci.yml"
  case_ "the gate only in a comment" 1 "$d" "has no job-level"

  # --- refusals: where a job runs ---
  d=$tmp/r5
  mkdir -p "$d"
  wfjob() { # wfjob <runs-on raw> <if raw or -> — a one-job public workflow on stdout
    printf 'name: x\n"on": push\njobs:\n  a:\n    runs-on: %s\n' "$1"
    [ "$2" = "-" ] || printf '    if: "%s"\n' "$2"
    printf '    steps:\n      - run: echo\n'
  }
  wfjob runcove-sec - >"$d/ci.yml"
  case_ "a public job (no if) on runcove-sec" 1 "$d" "names runcove-sec"
  wfjob runcove-sec "$G" >"$d/ci.yml"
  case_ "a gated public job on runcove-sec" 1 "$d" "names runcove-sec"
  wfjob runcove-sec-unpriv "$G" >"$d/ci.yml"
  case_ "a gated public job on runcove-sec-unpriv" 1 "$d" "names runcove-sec"
  wfjob "[docker-light, Runcove-SEC]" "$G" >"$d/ci.yml"
  case_ "runcove-sec in a list, other letter case" 1 "$d" "names runcove-sec"
  wfjob "\${{ matrix.runner }}" "$G" >"$d/ci.yml"
  case_ "a public runs-on expression" 1 "$d" "is an expression"
  wfjob docker-light "$G" >"$d/ci.yml"
  printf '    runs-on: runcove-sec\n' >>"$d/ci.yml"
  case_ "a duplicate runs-on key" 1 "$d" "does not parse"
  # --- refusals: the deploy builder, and any secret but the CI image's read token ---
  d=$tmp/deploy
  mkdir -p "$d"
  wfjob deploy-docker "$G" >"$d/ci.yml"
  case_ "a job on deploy-docker" 1 "$d" "names deploy-docker"
  wfjob "[docker-light, Deploy-Docker]" "$G" >"$d/ci.yml"
  case_ "deploy-docker in a list, other letter case" 1 "$d" "names deploy-docker"
  local one_secret="[rule: one secret]" ok_secret="secrets.REAM_CI_REGISTRY_READ_TOKEN" n=0 bad_secret
  d=$tmp/secret_ok
  pubwf "$d" ci.yml "env: {A: \"\${{ $ok_secret }}\"}
    if: \"$G\"" "env: {A: \"\${{$ok_secret}}\", B: my_secrets_file} # secrets.OTHER in a YAML comment
    if: \"$G\""
  case_ "the CI image's read token, and words that only contain the name" 0 "$d" "2 jobs"
  for bad_secret in "secrets.OTHER" "secrets.REAM_CI_REGISTRY_READ_TOKEN_2" "secrets.REAM_CI_REGISTRY_READ_TOKEN-x" \
    "SECRETS.OTHER" "secrets['OTHER']" "secrets [ 'OTHER' ]" "secrets . OTHER" "secrets.*" "toJSON(secrets)" "secrets" \
    "$ok_secret || secrets.OTHER"; do
    n=$((n + 1))
    d=$tmp/secret_$n
    pubwf "$d" ci.yml "env: {A: \"\${{ $bad_secret }}\"}
    if: \"$G\""
    case_ "secret refused: $bad_secret" 1 "$d" "$one_secret"
  done
  d=$tmp/secret_if
  pubwf "$d" ci.yml "if: \"$G && secrets.OTHER != ''\""
  case_ "secret refused: in a bare if" 1 "$d" "$one_secret"
  d=$tmp/secret_key
  pubwf "$d" ci.yml "secrets: inherit
    if: \"$G\""
  case_ "secret refused: a secrets key" 1 "$d" "$one_secret"
  d=$tmp/secret_escape
  pubwf "$d" ci.yml "env: {A: \"\${{ \\x73ecrets.OTHER }}\"}
    if: \"$G\""
  case_ "secret refused: written with a YAML escape" 1 "$d" "$one_secret"
  d=$tmp/secret_second
  pubwf "$d" ci.yml "if: \"$G\""
  pubwf "$d" other.yaml "env: {A: \"\${{ secrets.OTHER }}\"}
    if: \"$G\""
  case_ "secret refused: in a second workflow file" 1 "$d" "other.yaml: "
  local floor="env: {A: \"\${{ secrets.FLOOR_READ_TOKEN }}\"}
    if: \"$G\""
  d=$tmp/secret_floor
  pubwf "$d" security-floor.yml "$floor"
  case_ "the list's read token, in security-floor.yml" 0 "$d" "1 jobs"
  pubwf "$d" ci.yml "$floor"
  case_ "secret refused: the list's read token in another file" 1 "$d" "ci.yml: "
  d=$tmp/secret_floor_sub
  mkdir -p "$d/sub"
  pubwf "$d" ci.yml "if: \"$G\""
  pubwf "$d/sub" security-floor.yml "$floor"
  case_ "secret refused: a file of that name in a subfolder" 1 "$d" "$one_secret"
  d=$tmp/secret_floor_other
  pubwf "$d" security-floor.yml "env: {A: \"\${{ secrets.FLOOR_READ_TOKEN_2 }}\", B: \"\${{ secrets.OTHER }}\"}
    if: \"$G\""
  case_ "secret refused: any other in security-floor.yml" 1 "$d" "$one_secret"

  d=$tmp/r6
  pubwf "$d" ci.yml "if: \"$G\""
  wfjob runcove-sec-unpriv "$G" >"$d/sec.yml"
  case_ "a sec.yml is a public file: gated, on runcove-sec-unpriv" 1 "$d" "sec.yml job a: \`runs-on\` names runcove-sec"
  wfjob runcove-sec - >"$d/sec.yml"
  case_ "a sec.yml is a public file: no gate, on runcove-sec" 1 "$d" "sec.yml job a: \`runs-on\` names runcove-sec"
  rm "$d/sec.yml"
  d=$tmp/r8
  pubwf "$d" ci.yml "if: \"$G\""
  wfjob runcove-sec "$G" >"$d/x.yaml"
  case_ "a .yaml file on runcove-sec" 1 "$d" "x.yaml job a: \`runs-on\` names runcove-sec"

  # --- refusals: a file two parsers could read two ways ---
  d=$tmp/r9
  mkdir -p "$d"
  printf 'name: x\n"on": push\njobs:\n  a:\n    runs-on: docker-light\n    if: "%s"\n    if: "false"\n    steps:\n      - run: echo\n' "$G" >"$d/ci.yml"
  case_ "a duplicate if key" 1 "$d" "duplicate key"
  printf 'name: x\n"on": push\njobs:\n  a: &base\n    runs-on: docker-light\n    if: "%s"\n    steps:\n      - run: echo\n  b: *base\n' "$G" >"$d/ci.yml"
  case_ "an anchor and alias" 1 "$d" "anchor or alias"
  printf 'name: x\n"on": push\njobs:\n  a:\n    <<: {runs-on: runcove-sec}\n    if: "%s"\n    steps:\n      - run: echo\n' "$G" >"$d/ci.yml"
  case_ "a merge key" 1 "$d" "merge key"
  printf 'name: x\n"on": push\njobs:\n  a:\n    runs-on: docker-light\n    if: "%s"\n    steps:\n      - run: echo\n---\njobs:\n  b:\n    runs-on: docker-light\n' "$G" >"$d/ci.yml"
  case_ "a second YAML document" 1 "$d" "2 YAML documents"
  printf 'name: x\njobs:\n  a: [unclosed\n' >"$d/ci.yml"
  case_ "a file that does not parse" 1 "$d" "does not parse"
  printf '\xff\xfe not utf-8\n' >"$d/ci.yml"
  case_ "a file that is not UTF-8" 1 "$d" "UTF-8"
  d=$tmp/r10
  mkdir -p "$d"
  printf 'name: x\n"on": push\njobs:\n  a: not-a-mapping\n' >"$d/ci.yml"
  case_ "a job that is not a mapping" 1 "$d" "is not a mapping"

  # --- the GitHub workflows (.github/workflows): the gate is the mirror's name, not the forge's ---
  d=$tmp/g_absent
  gcase_ "a missing .github/workflows is fine" 0 "$d/nope" "is absent"
  mkdir -p "$d"
  gcase_ "an empty .github/workflows is fine" 0 "$d" "0 GitHub workflow files"
  d=$tmp/g_p1
  pubwf "$d" publish.yml "if: \"$H\"" "if: \"$H\""
  gcase_ "two jobs gated to the GitHub mirror" 0 "$d" "1 GitHub workflow files, 2 jobs (2 gated to tenfourty/ream"
  d=$tmp/g_p2
  pubwf "$d" publish.yml \
    "if: \"$H && github.ref == 'refs/heads/main'\"" \
    "if: \"$H && !contains(github.event.head_commit.message, '[skip ci]')\"" \
    "if: \"$H && (github.event_name == 'push' || github.event_name == 'workflow_dispatch')\"" \
    "if: \"\${{ $H && always() }}\"" \
    "if: >-
      $H &&
      needs.build.result == 'success'"
  pubwf "$d" other.yaml "if: \"$H && false\""
  gcase_ "gates written as a conjunct in many forms" 0 "$d" "2 GitHub workflow files, 6 jobs"
  d=$tmp/g_f
  pubwf "$d" publish.yml "if: \"\${{ ($H) && true }}}\""
  gcase_ "braces: a stray } after the closing }} (quoted), in .github" 1 "$d" "a bracket or brace"
  pubwf "$d" publish.yml "if: \${{ ($H) && true }}}"
  gcase_ "braces: a stray } after the closing }} (plain scalar), in .github" 1 "$d" "a bracket or brace"
  pubwf "$d" publish.yml "if: \"\${{ $H && contains('}', 'x') }}\""
  gcase_ "braces: a } inside a string literal is fine, in .github" 0 "$d"
  d=$tmp/g_r1
  pubwf "$d" publish.yml "if: \"$H\"" -
  gcase_ "a GitHub job with no if (the second of two)" 1 "$d" "publish.yml job j2: has no job-level"
  pubwf "$d" publish.yml "if: \"$G\""
  gcase_ "the forge's gate is not the mirror's" 1 "$d" "no top-level conjunct \`github.repository == 'tenfourty/ream'\`"
  pubwf "$d" publish.yml "if: \"$H && $G\""
  gcase_ "the mirror's gate and the forge's: gated to both, never true anywhere" 0 "$d" "1 jobs"
  pubwf "$d" publish.yml "if: \"$G && $H\""
  gcase_ "the mirror's gate second, after the forge's: not the first conjunct" 1 "$d" "not the first"
  pubwf "$d" publish.yml "if: \"github.repository != 'runcove-sec/artifacts-sec'\""
  gcase_ "a negative gate" 1 "$d" "no top-level conjunct"
  pubwf "$d" publish.yml "if: \"$H || true\""
  gcase_ "gate || true" 1 "$d" "top-level ||"
  pubwf "$d" publish.yml "if: \"true || $H\""
  gcase_ "true || gate" 1 "$d" "top-level ||"
  pubwf "$d" publish.yml "if: \"$H && github.ref == 'refs/heads/main' || always()\""
  gcase_ "gate && x || y" 1 "$d" "top-level ||"
  pubwf "$d" publish.yml "if: \"($H || true) && github.ref == 'refs/heads/main'\""
  gcase_ "(gate || true) && x" 1 "$d" "no top-level conjunct"
  pubwf "$d" publish.yml "if: \"! $H\""
  gcase_ "the gate negated" 1 "$d" "no top-level conjunct"
  pubwf "$d" publish.yml "if: \"github.repository == 'Tenfourty/Ream'\""
  gcase_ "the gate in another letter case" 1 "$d" "no top-level conjunct"
  pubwf "$d" publish.yml "if: \"github.repository == 'tenfourty/ream-sec'\""
  gcase_ "another repo name" 1 "$d" "no top-level conjunct"
  pubwf "$d" publish.yml "if: \"contains(github.event.head_commit.message, '${H//\'/\'\'}')\""
  gcase_ "the gate text inside a string" 1 "$d" "no top-level conjunct"
  pubwf "$d" publish.yml "if: false"
  gcase_ "if: false (a boolean)" 1 "$d" "not a string"
  pubwf "$d" publish.yml "uses: ./.github/workflows/x.yml" "if: \"$H\""
  gcase_ "a job-level uses" 1 "$d" "job-level \`uses:\`"
  d=$tmp/g_r2
  mkdir -p "$d"
  printf 'name: x\n"on": push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    # %s\n    steps:\n      - run: echo hi\n' "$H" >"$d/publish.yml"
  gcase_ "the gate only in a comment" 1 "$d" "has no job-level"
  d=$tmp/g_r3
  mkdir -p "$d"
  wfjob() { # wfjob <runs-on raw> <if raw or -> — a one-job workflow on stdout
    printf 'name: x\n"on": push\njobs:\n  a:\n    runs-on: %s\n' "$1"
    [ "$2" = "-" ] || printf '    if: "%s"\n' "$2"
    printf '    steps:\n      - run: echo\n'
  }
  wfjob runcove-sec "$H" >"$d/publish.yml"
  gcase_ "a gated GitHub job on runcove-sec" 1 "$d" "names runcove-sec"
  wfjob "[ubuntu-latest, Runcove-SEC]" "$H" >"$d/publish.yml"
  gcase_ "runcove-sec in a list, other letter case" 1 "$d" "names runcove-sec"
  wfjob "\${{ matrix.runner }}" "$H" >"$d/publish.yml"
  gcase_ "a runs-on expression" 1 "$d" "is an expression"
  wfjob runcove-sec - >"$d/sec.yml"
  rm "$d/publish.yml"
  gcase_ "a sec.yml in .github/workflows is a public file: no gate, on runcove-sec" 1 "$d" "sec.yml job a: has no job-level"
  d=$tmp/g_r4
  pubwf "$d" publish.yml "if: \"$H\""
  ln -s publish.yml "$d/alias.yml"
  gcase_ "a symlink in .github/workflows" 1 "$d" "is a symlink"
  d=$tmp/g_r5
  mkdir -p "$d"
  printf 'name: x\n"on": push\njobs: {}\n' >"$d/publish.yml"
  gcase_ "a GitHub workflow with no job" 1 "$d" "no \`jobs:\` mapping"
  printf 'name: x\n"on": push\njobs:\n  a: &base\n    runs-on: ubuntu-latest\n    if: "%s"\n    steps:\n      - run: echo\n  b: *base\n' "$H" >"$d/publish.yml"
  gcase_ "an anchor and alias" 1 "$d" "anchor or alias"
  printf 'name: x\n"on": push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    if: "%s"\n    if: "false"\n    steps:\n      - run: echo\n' "$H" >"$d/publish.yml"
  gcase_ "a duplicate if key" 1 "$d" "duplicate key"
  printf 'name: x\njobs:\n  a: [unclosed\n' >"$d/publish.yml"
  gcase_ "a file that does not parse" 1 "$d" "does not parse"
  printf 'not a directory\n' >"$tmp/g_file"
  gcase_ ".github/workflows that is a file" 1 "$tmp/g_file" "is not a directory"
  ln -s g_p1 "$tmp/g_link"
  gcase_ ".github/workflows that is a symlink" 1 "$tmp/g_link" "is a symlink"
  # the two directories hold different gates: the mirror's name does not pass in .forgejo/workflows
  d=$tmp/g_x
  pubwf "$d" ci.yml "if: \"$H\""
  case_ "the mirror's gate in a Forgejo workflow" 1 "$d" "no top-level conjunct \`github.repository == 'runcove/ream'\`"
  # --- refusals: explicit YAML tags and mapping keys that are not strings ---
  # Workflow files may not use explicit YAML tags (on a key or a value) or non-string mapping keys.
  # The base64 words below are built here from plain key names, so no opaque blob is pasted.
  local tg="[rule: no explicit tags]" sk_rule="[rule: string keys]"
  d=$tmp/tag_local
  pubwf "$d" ci.yml "if: !local \"$G\""
  case_ "tags: a !local tag on a value" 1 "$d" "$tg"
  d=$tmp/tag_str
  pubwf "$d" ci.yml "if: !!str \"$G\""
  case_ "tags: a !!str tag (any explicit tag is refused)" 1 "$d" "$tg"
  d=$tmp/tag_map
  pubwf "$d" ci.yml "if: \"$G\"" "env: !!map {A: b}"
  case_ "tags: a !!map tag on a mapping" 1 "$d" "$tg"
  d=$tmp/tag_bare
  pubwf "$d" ci.yml "if: ! \"$G\""
  case_ "tags: the bare ! tag" 1 "$d" "$tg"
  d=$tmp/tag_ghkey
  mkdir -p "$d"
  printf 'name: x\n"on": push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    if: "%s"\n    !!binary %s: [x]\n    steps:\n      - run: echo\n' "$H" "$(printf runs-on | base64)" >"$d/publish.yml"
  gcase_ "tags: a !!binary key in a GitHub workflow" 1 "$d" "$tg"
  d=$tmp/key_seq
  pubwf "$d" ci.yml "if: \"$G\"" "? [a]
    : x"
  case_ "keys: a sequence as a mapping key" 1 "$d" "$sk_rule"
  d=$tmp/key_int
  pubwf "$d" ci.yml "if: \"$G\"" "env: {1: x}"
  case_ "keys: an int mapping key" 1 "$d" "$sk_rule"
  d=$tmp/key_null
  pubwf "$d" ci.yml "if: \"$G\"" "~: x"
  case_ "keys: a null mapping key" 1 "$d" "$sk_rule"
  d=$tmp/key_true
  pubwf "$d" ci.yml "if: \"$G\"" "true: x"
  case_ "keys: a boolean key other than a plain on" 1 "$d" "$sk_rule"
  d=$tmp/key_on
  mkdir -p "$d"
  printf 'name: x\non: push\njobs:\n  a:\n    runs-on: docker-light\n    if: "%s"\n    env: {"1": x}\n    steps:\n      - run: echo\n' "$G" >"$d/ci.yml"
  case_ "keys: a plain on: and a quoted \"1\" key pass" 0 "$d" "1 workflow files"

  # The uv download check: the right sha256 passes; a wrong, short, upper-case or empty one, and a
  # changed file, refuse; the pins written above are each 64 hex digits.
  local u="$tmp/uvsum" good
  mkdir -p "$u"
  printf 'not a real tarball\n' >"$u/fake.tar.gz"
  good=$(sha256sum "$u/fake.tar.gz" | cut -d' ' -f1)
  usum_() { # usum_ <label> <want rc> <sum>
    local rc
    verify_sha256 "$u/fake.tar.gz" "$3"
    rc=$?
    if { [ "$2" -eq 0 ] && [ "$rc" -eq 0 ]; } || { [ "$2" -ne 0 ] && [ "$rc" -ne 0 ]; }; then
      echo "ok   $1"
    else
      echo "FAIL $1 (rc=$rc)"
      fail=1
    fi
  }
  usum_ "uv download: the right sha256 passes" 0 "$good"
  usum_ "uv download: a wrong sha256 refuses" 1 "$(printf '%064d' 0)"
  usum_ "uv download: a short sha256 refuses" 1 "${good%??}"
  usum_ "uv download: an upper-case sha256 refuses" 1 "$(printf '%s' "$good" | tr 'a-f' 'A-F')"
  usum_ "uv download: an empty sha256 refuses" 1 ""
  printf 'changed\n' >>"$u/fake.tar.gz"
  usum_ "uv download: a changed file refuses" 1 "$good"
  case "$UV_SHA256_X86_64$UV_SHA256_AARCH64" in
    *[!0-9a-f]*) echo "FAIL uv pins are not lower-case hex"; fail=1 ;;
    *) [ "${#UV_SHA256_X86_64}" -eq 64 ] && [ "${#UV_SHA256_AARCH64}" -eq 64 ] ||
      { echo "FAIL uv pins are not 64 digits"; fail=1; } ;;
  esac

  echo "----"
  if [ "$fail" -eq 0 ]; then
    echo "$SELF selftest: ALL PASS"
    return 0
  fi
  echo "$SELF selftest: FAILURES ABOVE"
  return 2
}

# run_checks — the real tree: both workflow directories.
run_checks() {
  local rc1 rc2
  check_dir "$ROOT/.forgejo/workflows" forgejo
  rc1=$?
  check_dir "$ROOT/.github/workflows" github
  rc2=$?
  [ "$rc1" -gt "$rc2" ] && return "$rc1"
  return "$rc2"
}

case "${1:-}" in
  --install-uv)
    install_uv "${2:-}"
    exit $?
    ;;
  --selftest)
    selftest
    exit $?
    ;;
  "")
    run_checks
    exit $?
    ;;
  --dir | --github-dir)
    [ -n "${2:-}" ] || {
      echo "$USAGE" >&2
      exit 3
    }
    if [ "$1" = "--dir" ]; then check_dir "$2" forgejo; else check_dir "$2" github; fi
    exit $?
    ;;
  -h | --help)
    sed -n '2,/^set -uo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'
    exit 0
    ;;
  *)
    echo "$USAGE" >&2
    exit 3
    ;;
esac
