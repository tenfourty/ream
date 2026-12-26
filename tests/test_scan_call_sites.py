"""Every place in `src/ream` that starts a secret scan is classified here, so that no scan
which can take a scan slot is reachable by accident.

A scan takes a slot only for a value longer than `scanslots.SMALL_PAGE`. Today that is the
page body alone. Every other scanned field is capped, before its scan, far below that. The
wall-clock backstop beside `scan.SCAN_CPU_SECONDS` is a slot-hold limit and is acceptable
only while a slot-taking scan needs a revocable credential; it must become a per-scan wall
bound if one becomes reachable without. A new call site fails this test until someone
says which kind it is.
"""

import ast
import collections
import functools
import importlib
import pathlib

import pytest

from ream import scanslots

SRC = pathlib.Path(__file__).resolve().parent.parent / "src" / "ream"

# The scan itself and the helpers that reach it, by the module they are defined in
# (`store._check_secrets` calls `scan.scan`; `_guard` and `check_body` call `_check_secrets`).
# A call is matched by what its name RESOLVES to, not by how it is spelled, so an alias
# (`from ream.scan import scan as s`, `import ream.scan as sc`, `x = scan.scan`) is the same
# site as the plain call.
TARGETS = {
    "ream.scan.scan",
    "ream.scan._scan",
    "ream.store._check_secrets",
    "ream.store._guard",
    "ream.store.check_body",
}
# A wrapper of a target (a new `def check(v): store._check_secrets(v, ...)`) is classified
# where it makes its call, but its own callers are not traced: add the wrapper to TARGETS by
# hand when one is written, so its callers are classified too.
# The modules the targets live in: reaching into one dynamically (`vars(scan)`) is flagged.
TARGET_MODULES = {t.rpartition(".")[0] for t in TARGETS}
# The bare names, for a call whose receiver cannot be resolved (`self.scan(x)`, `obj._guard(x)`).
TARGET_ATTRS = {t.rpartition(".")[2] for t in TARGETS}
# A first argument is found by position, or by these keywords when it is passed by name.
FIRST_PARAMS = ("text", "value", "body")

BODY = "page body (may take a slot)"
PLUGIN = "a plug-in scanner callback, not the core scan"

# (file, enclosing function, the call, its first argument) -> BODY, or the cap that holds
# before the scan, as "module.CONSTANT" (asserted below to be under SMALL_PAGE).
SITES: dict[tuple[str, str, str, str], str] = {
    ("api.py", "preview", "store.check_body", "body"): BODY,
    ("client.py", "_check_page", "scan.scan", "body"): BODY,
    ("scan.py", "scan", "scan._scan", "text"): "the helper itself",
    ("store.py", "_check_secrets", "scan.scan", "value"): "the helper itself",
    ("store.py", "check_body", "store._check_secrets", "body"): BODY,
    # A page database's writes: units of at most SCAN_UNIT_MAX (a long string is cut into
    # windows first), under one slot held for the whole batch.
    (
        "pagedb.py",
        "scan_writes",
        "store._check_secrets",
        "escaped",
    ): "pagedb.SCAN_UNIT_MAX",
    # `pagedb.scan_writes` is the one scan of a data write, so a caller of it (the gallery's
    # `db_batch`, the agent routes, `linkview._write`) adds no site here: the batch's units are
    # bounded in this entry, and each caller's body is capped before it (128 KiB for a reader
    # and a contributor link, `MAX_BATCH_BYTES` for an agent).
    # The one path segment a refused path names: a segment is within the path's cap.
    (
        "pagedb.py",
        "_segment_with_secret",
        "store._check_secrets",
        "seg",
    ): "dbrules.MAX_PATH_CHARS",
    # A database declaration, capped at RULES_JSON_MAX before parse and scan.
    (
        "store.py",
        "_db_rules_arg",
        "store._check_secrets",
        "json.dumps(normal, separators=(',', ':'), sort_keys=True)",
    ): "dbrules.RULES_JSON_MAX",
    ("store.py", "_guard", "store._check_secrets", "value"): "see its callers",
    # `_guard`'s callers: the page body, or a title of at most MAX_TITLE_BYTES.
    ("store.py", "publish", "store._guard", "body"): BODY,
    ("store.py", "publish", "store._guard", "title"): "store.MAX_TITLE_BYTES",
    (
        "store.py",
        "_check_folder",
        "store._guard",
        "folder_title",
    ): "store.MAX_TITLE_BYTES",
    (
        "store.py",
        "file_page_for_reader",
        "store._guard",
        "new_title",
    ): "store.MAX_TITLE_BYTES",
    (
        "store.py",
        "file_pages_for_reader",
        "store._guard",
        "new_title",
    ): "store.MAX_TITLE_BYTES",
    ("store.py", "rename", "store._guard", "title"): "store.MAX_TITLE_BYTES",
    ("store.py", "rename", "store._check_secrets", "title"): "store.MAX_TITLE_BYTES",
    ("store.py", "patch", "store._check_secrets", "body"): BODY,
    ("store.py", "patch", "store._check_secrets", "title"): "store.MAX_TITLE_BYTES",
    ("store.py", "touch", "store._check_secrets", "note"): "store.CHECK_NOTE_MAX",
    (
        "store.py",
        "page_note",
        "store._check_secrets",
        "cleaned",
    ): "store.SECTION_NOTE_MAX",
    (
        "store.py",
        "patch_section",
        "store._check_secrets",
        "stored_text",
    ): "store.SECTION_NOTE_MAX",
    # The words, and the labels of at most `decisions.MAX_OPTIONS` options, 200 bytes each.
    (
        "comments.py",
        "add",
        "store._check_secrets",
        "_with_labels(body, options)",
    ): "comments.MAX_COMMENT_BYTES",
    (
        "comments.py",
        "edit",
        "store._check_secrets",
        "body",
    ): "comments.MAX_COMMENT_BYTES",
    (
        "comments.py",
        "add",
        "store._check_secrets",
        "effective_quote",
    ): "comments.MAX_QUOTE_BYTES",
    (
        "decisions.py",
        "ask",
        "store._check_secrets",
        "question",
    ): "decisions.MAX_QUESTION_BYTES",
    (
        "decisions.py",
        "ask",
        "store._check_secrets",
        "option['label']",
    ): "decisions.MAX_LABEL_BYTES",
    (
        "decisions.py",
        "ask",
        "store._check_secrets",
        "option['preview']",
    ): "decisions.MAX_PREVIEW_BYTES",
    (
        "decisions.py",
        "ask",
        "store._check_secrets",
        "value",
    ): "decisions.MAX_CONTEXT_CHARS",
    (
        "decisions.py",
        "release_round",
        "store._check_secrets",
        "reason",
    ): "decisions.MAX_RELEASE_REASON_BYTES",
    (
        "decisions.py",
        "record_elsewhere",
        "store._check_secrets",
        "note",
    ): "decisions.MAX_NOTE_BYTES",
    (
        "decisions.py",
        "answer",
        "store._check_secrets",
        "note",
    ): "decisions.MAX_NOTE_BYTES",
    (
        "decisions.py",
        "record_outcome",
        "store._check_secrets",
        "body",
    ): "decisions.MAX_OUTCOME_BYTES",
    (
        "formanswer.py",
        "relay",
        "store._check_secrets",
        "note",
    ): "decisions.MAX_NOTE_BYTES",
    ("formanswer.py", "relay", "store._check_secrets", "value"): "forms.MAX_MAXLENGTH",
    ("formanswer.py", "submit", "store._check_secrets", "v"): "forms.MAX_MAXLENGTH",
    (
        "partner_in.py",
        "answer_here",
        "store._check_secrets",
        "note",
    ): "decisions.MAX_NOTE_BYTES",
    (
        "partner_in.py",
        "remark_here",
        "store._check_secrets",
        "text",
    ): "decisions.MAX_NOTE_BYTES",
    # An answer's note or a remark, on its way to a plug-in that holds the question.
    (
        "readside.py",
        "_ask_plugins",
        "store._check_secrets",
        "words",
    ): "decisions.MAX_NOTE_BYTES",
    ("receipts.py", "declare", "store._check_secrets", "body"): "receipts.MAX_NOTE",
    # A plug-in's own scanner, a callback handed in (`scanners.register(scan=...)`): not the
    # core scan, and it never takes a slot. It is given text the core scan has just cleared.
    ("scanners.py", "_call_bounded", "?.scan", "text"): PLUGIN,
    ("scanners.py", "run_named", "?.scan", "<reference>"): PLUGIN,
}
# Where one site holds two fields of different caps, the larger is the one named above;
# `decisions.ask` also scans `blocked_on` and the topic title through the `value` loop, whose
# caps (MAX_BLOCKED_ON_CHARS, MAX_TOPIC_TITLE_CHARS) are below MAX_CONTEXT_CHARS.
# `receipts.declare` scans a note (MAX_NOTE) and a link (MAX_LINK) through one call.
ALSO_CAPPED = {
    "decisions.MAX_BLOCKED_ON_CHARS": ("decisions.py", "ask"),
    "decisions.MAX_TOPIC_TITLE_CHARS": ("decisions.py", "ask"),
    "receipts.MAX_LINK": ("receipts.py", "declare"),
}
NOT_A_CAP = {BODY, PLUGIN, "the helper itself", "see its callers"}


def _short(dotted: str) -> str:
    return dotted.removeprefix("ream.")


def _norm(dotted: str) -> str:
    """`artifacts.X` is the module `ream.X` (the shim in `src/artifacts`)."""
    if dotted == "artifacts" or dotted.startswith("artifacts."):
        return "ream" + dotted[len("artifacts") :]
    return dotted


# module name -> local name -> every dotted name it may stand for (flow-insensitive: a name
# bound twice holds both, so a rebinding cannot hide a binding).
Env = dict[str, set[str]]


def _from_base(node: ast.ImportFrom, package: str) -> str:
    if not node.level:
        return _norm(node.module or "")
    parts = package.split(".")
    base = ".".join(parts[: len(parts) - (node.level - 1)])
    return f"{base}.{node.module}" if node.module else base


def _imports_and_defs(tree: ast.Module, module: str, package: str) -> Env:
    env: Env = {}

    def bind(name: str, target: str) -> None:
        env.setdefault(name, set()).add(target)

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bind(node.name, f"{module}.{node.name}")
    for node in ast.walk(tree):  # at any depth: a function-level import counts
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    bind(alias.asname, _norm(alias.name))
                else:  # `import ream.scan` binds `ream`
                    top = alias.name.split(".")[0]
                    bind(top, _norm(top))
        elif isinstance(node, ast.ImportFrom):
            base = _from_base(node, package)
            for alias in node.names:
                if alias.name != "*":
                    bind(alias.asname or alias.name, f"{base}.{alias.name}")
    return env


class _World:
    """Every module's names, so `a.b.c` can be followed through what `a.b` imported."""

    def __init__(self) -> None:
        self.envs: dict[str, Env] = {}

    def canon(self, dotted: str, depth: int = 4) -> set[str]:
        """`dotted` and, if its second part is a name a `ream` module imported (`comments.store`),
        what that stands for (`ream.store`)."""
        found = {dotted}
        parts = dotted.split(".")
        if depth and len(parts) >= 3 and parts[0] == "ream":
            for target in self.envs.get(f"ream.{parts[1]}", {}).get(parts[2], ()):
                if target != ".".join(parts[:3]):
                    found |= self.canon(".".join([target, *parts[3:]]), depth - 1)
        return found

    def resolve(self, node: ast.AST, env: Env) -> set[str]:
        """The dotted names an expression may stand for; empty when it is not a name or an
        attribute of one, or cannot be followed (a parameter, a call's result)."""
        if isinstance(node, ast.Name):
            out = set()
            for target in env.get(
                node.id, ()
            ):  # `from ream.x import f`: x may re-export f
                out |= self.canon(target)
            return out
        if isinstance(node, ast.Attribute):
            out: set[str] = set()
            for base in self.resolve(node.value, env):
                out |= self.canon(f"{base}.{node.attr}")
            return out
        if isinstance(node, ast.Call) and not node.keywords:
            name = ast.unparse(node.func)
            first = node.args[0] if node.args else None
            second = node.args[1] if len(node.args) > 1 else None
            if (
                name == "getattr"  # getattr(module, "name")
                and first is not None
                and isinstance(second, ast.Constant)
                and isinstance(second.value, str)
            ):
                out = set()
                for base in self.resolve(first, env):
                    out |= self.canon(f"{base}.{second.value}")
                return out
            if (
                name in {"importlib.import_module", "import_module", "__import__"}
                and isinstance(first, ast.Constant)
                and isinstance(first.value, str)
            ):
                return {_norm(first.value)}
        if (
            isinstance(node, ast.Subscript)
            and ast.unparse(node.value) == "sys.modules"
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, str)
        ):
            return {_norm(node.slice.value)}
        return set()

    def add_aliases(self, tree: ast.Module, env: Env) -> bool:
        """`x = <something that resolves>` (also tuple-wise, annotated, and `:=`): x stands for
        it too. Returns whether anything was added."""
        before = sum(len(v) for v in env.values())

        def assign(target: ast.AST, value: ast.AST) -> None:
            if isinstance(target, ast.Name):
                got = self.resolve(value, env)
                if got:
                    env.setdefault(target.id, set()).update(got)
            elif isinstance(target, (ast.Tuple, ast.List)) and isinstance(
                value, (ast.Tuple, ast.List)
            ):
                for t, v in zip(target.elts, value.elts, strict=False):
                    assign(t, v)

        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    assign(target, node.value)
            elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value:
                assign(node.target, node.value)
        return sum(len(v) for v in env.values()) != before


def _world(sources: dict[str, tuple[str, ast.Module]]) -> _World:
    """`sources`: module name -> (package, tree)."""
    world = _World()
    for module, (package, tree) in sources.items():
        world.envs[module] = _imports_and_defs(tree, module, package)
    changed = True
    while changed:
        changed = False
        for module, (_package, tree) in sources.items():
            changed |= world.add_aliases(tree, world.envs[module])
    return world


@functools.cache
def _parsed_sources() -> dict[str, tuple[str, ast.Module]]:
    sources = {}
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC.parent).with_suffix("")
        parts = list(rel.parts)
        package = ".".join(parts if parts[-1] == "__init__" else parts[:-1])
        if parts[-1] == "__init__":
            parts.pop()
        sources[".".join(parts)] = (package, ast.parse(path.read_text()))
    return sources


def _real_sources() -> dict[str, tuple[str, ast.Module]]:
    return dict(_parsed_sources())  # a copy: a test adds its synthetic module to it


def _first_argument(call: ast.Call) -> str:
    if call.args:
        first = call.args[0]
        return ("*" if isinstance(first, ast.Starred) else "") + ast.unparse(
            first.value if isinstance(first, ast.Starred) else first
        )
    for keyword in call.keywords:
        if keyword.arg in FIRST_PARAMS:
            return ast.unparse(keyword.value)
    return "<no first argument>"


Site = tuple[str, str, str, str]


def _sites_in(
    file: str, module: str, tree: ast.Module, world: _World
) -> collections.Counter[Site]:
    """Every place `tree` starts a scan, counted: a call, however its name is spelled, any
    other way of holding on to a scan function (passing it, storing it, `getattr` or
    `vars()` on its module), and a call or reference through a receiver nothing here can
    resolve to where it is defined. An unresolved site is keyed by the outermost function
    around it, so renaming a closure does not move it."""
    env = world.envs[module]
    parent = {
        child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)
    }

    def enclosing(node: ast.AST, outermost: bool = False) -> str:
        name = "<module>"
        while node in parent:
            node = parent[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = node.name
                if not outermost:
                    return name
        return name

    found: collections.Counter[Site] = collections.Counter()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.ImportFrom)
            and any(a.name == "*" for a in node.names)
            and _from_base(node, ".".join(module.split(".")[:-1])) in TARGET_MODULES
        ):
            found[(file, enclosing(node), "star-import", "*")] += 1
        # `vars(scan)` / `scan.__dict__` / `getattr(scan, name)` with a name read at run time
        if (
            isinstance(node, ast.Call)
            and ast.unparse(node.func) in {"vars", "getattr"}
            and node.args
            and world.resolve(node.args[0], env) & TARGET_MODULES
            and not (
                ast.unparse(node.func) == "getattr"
                and len(node.args) > 1
                and isinstance(node.args[1], ast.Constant)
            )
        ) or (
            isinstance(node, ast.Attribute)
            and node.attr == "__dict__"
            and world.resolve(node.value, env) & TARGET_MODULES
        ):
            found[(file, enclosing(node), "dynamic-module-access", "<reference>")] += 1
        if isinstance(node, (ast.Name, ast.Attribute)) and not isinstance(
            node.ctx, ast.Load
        ):
            continue
        if not isinstance(node, (ast.Name, ast.Attribute, ast.Call, ast.Subscript)):
            continue
        resolved = world.resolve(node, env)
        hit = resolved & TARGETS
        up = parent.get(node)
        is_called = isinstance(up, ast.Call) and up.func is node
        if hit:
            name = _short(min(hit))
            where = enclosing(node)
            found[
                (file, where, name, _first_argument(up) if is_called else "<reference>")
            ] += 1
            continue
        attr = node.attr if isinstance(node, ast.Attribute) else None
        if isinstance(node, ast.Name) and is_called:
            attr = node.id
        if attr not in TARGET_ATTRS:
            continue
        # The name is a scan function's, yet nothing resolves it to one: a method, a
        # parameter, a receiver this walk cannot follow, or a ream name that is not a target
        # (`from ream.comments import _check_secrets`, which is a re-export it cannot see).
        near = {r for r in resolved if r.startswith("ream.")}
        if not resolved or near:
            arg = _first_argument(up) if is_called else "<reference>"
            found[(file, enclosing(node, outermost=True), f"?.{attr}", arg)] += 1
    return found


def _found() -> collections.Counter[Site]:
    sources = _real_sources()
    world = _world(sources)
    found: collections.Counter[Site] = collections.Counter()
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC.parent).with_suffix("")
        parts = [p for p in rel.parts if p != "__init__"]
        module = ".".join(parts)
        found.update(_sites_in(path.name, module, sources[module][1], world))
    return found


def _synthetic(
    source: str, other_modules: dict[str, str] | None = None
) -> collections.Counter[Site]:
    """The sites in `source` as if it were a module of `src/ream` (`other_modules`: more
    modules, by name, for it to import from)."""
    sources = _real_sources()
    tree = ast.parse(source)
    sources["ream.synthetic"] = ("ream", tree)
    for name, text in (other_modules or {}).items():
        sources[name] = ("ream", ast.parse(text))
    world = _world(sources)
    return _sites_in("synthetic.py", "ream.synthetic", tree, world)


# How many times a classified site occurs, where it is not once: two identical calls in one
# function are two sites, and a second one must be classified too.
COUNTS: dict[Site, int] = {
    # `patch` scans the title once for a changed body and once when only the title changed.
    ("store.py", "patch", "store._check_secrets", "title"): 2,
}


def _count_problems(
    found: collections.Counter[Site], sites: dict[Site, str], counts: dict[Site, int]
) -> list[str]:
    problems = [f"unclassified: {k} x{n}" for k, n in found.items() if k not in sites]
    problems += [f"no longer exists: {k}" for k in sites if k not in found]
    problems += [
        f"{k}: found {found[k]}, classified {counts.get(k, 1)}"
        for k in sites
        if k in found and found[k] != counts.get(k, 1)
    ]
    return problems


def test_every_call_that_starts_a_scan_is_classified():
    found = _found()
    assert found, "the walk found no call site: it is broken, not the code clean"
    # A new call that reaches the secret scan (or a new way to hold on to one, or a second
    # identical call in a function): say in SITES (and COUNTS) whether it is the page body
    # (may take a slot) or a field capped below SMALL_PAGE before its scan.
    assert _count_problems(found, SITES, COUNTS) == []


# Where else a cap is enforced, when the calling function or the same-module functions it
# calls do not read the constant: every (file, function, name) listed must hold a check on the
# name, and a function in the site's own file must be reachable from the site's function.
CAP_CHECKED_IN: dict[Site, tuple[tuple[str, str, str], ...]] = {
    # A form field's value is held to its own `maxlength`: `formanswer._one` refuses a longer
    # one (`len(text) > cap`, `cap` defaulting to `DEFAULT_TEXT`), on his submit and on a
    # relay alike, and `forms._build_form` refuses a `maxlength` above `MAX_MAXLENGTH` when the
    # page is published.
    ("formanswer.py", "relay", "store._check_secrets", "value"): (
        ("forms.py", "_build_form", "MAX_MAXLENGTH"),
        ("formanswer.py", "_one", "cap"),
    ),
    ("formanswer.py", "submit", "store._check_secrets", "v"): (
        ("forms.py", "_build_form", "MAX_MAXLENGTH"),
        ("formanswer.py", "_one", "cap"),
    ),
}
# A call to one of these with the cap as an argument is a size check too: `store._check_size`
# and `store._guard(value, limit, ...)` refuse a value over the limit, `text.sanitize(value,
# limit)` cuts it down to it.
SIZE_HELPERS = ("check_size", "_check_size", "_guard", "sanitize")


def _reachable(tree: ast.Module, function: str, depth: int = 3) -> list[ast.AST]:
    """`function` and, to `depth` levels, the functions of the same module it calls (by name,
    or as `self.x` / `cls.x`): their definitions."""
    defs: dict[str, list[ast.AST]] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defs.setdefault(node.name, []).append(node)
    seen: set[str] = set()
    out: list[ast.AST] = []
    frontier = [function]
    for _ in range(depth + 1):
        nxt = []
        for name in frontier:
            if name in seen or name not in defs:
                continue
            seen.add(name)
            out += defs[name]
            for root in defs[name]:
                for node in ast.walk(root):
                    if isinstance(node, ast.Call):
                        f = node.func
                        if isinstance(f, ast.Name):
                            nxt.append(f.id)
                        elif isinstance(f, ast.Attribute) and ast.unparse(f.value) in {
                            "self",
                            "cls",
                        }:
                            nxt.append(f.attr)
        frontier = nxt
    return out


def _names_in(node: ast.AST) -> set[str]:
    return {
        n.id if isinstance(n, ast.Name) else n.attr
        for n in ast.walk(node)
        if isinstance(n, (ast.Name, ast.Attribute)) and isinstance(n.ctx, ast.Load)
    }


def _is_checked(defs: list[ast.AST], name: str) -> bool:
    """Whether `name` is compared (`len(v) > NAME`) or handed to a size-check helper in `defs`.
    A bare read, a docstring or a comment is no check."""
    for root in defs:
        for node in ast.walk(root):
            if isinstance(node, ast.Compare) and name in _names_in(node):
                return True
            if isinstance(node, ast.Call):
                callee = ast.unparse(node.func).rpartition(".")[2]
                if callee in SIZE_HELPERS and any(
                    name in _names_in(arg) for arg in node.args
                ):
                    return True
    return False


def _cap_missing(
    sites: dict[Site, str],
    trees: dict[str, ast.Module],
    overrides: dict[Site, tuple[tuple[str, str, str], ...]],
) -> list[str]:
    """The classified sites whose cap is not checked where the value is bounded."""
    missing = []
    for key, cap in sorted(sites.items()):
        if cap in NOT_A_CAP:
            continue
        file, function, _call, _arg = key
        wheres = overrides.get(key, ((file, function, cap.split(".")[1]),))
        for where_file, where_function, name in wheres:
            tree = trees.get(where_file)
            defs = _reachable(tree, where_function) if tree else []
            if not _is_checked(defs, name):
                missing.append(
                    f"{key}: no check on {name} in {where_file}:{where_function}"
                )
            elif (
                where_file == file
                and where_function != function
                and not any(
                    getattr(d, "name", "") == where_function
                    for d in _reachable(trees[file], function)
                )
            ):
                missing.append(
                    f"{key}: {where_function} is not reached from {function}"
                )
    return missing


def _trees_by_file() -> dict[str, ast.Module]:
    return {
        path.name: ast.parse(path.read_text()) for path in sorted(SRC.rglob("*.py"))
    }


@pytest.mark.parametrize(
    "cap", sorted({v for v in SITES.values() if v not in NOT_A_CAP} | set(ALSO_CAPPED))
)
def test_every_capped_field_is_capped_below_a_slot(cap):
    module, constant = cap.split(".")
    value = getattr(importlib.import_module(f"ream.{module}"), constant)
    assert value < scanslots.SMALL_PAGE, f"{cap} could take a scan slot"
    assert value <= 64 * 1024, f"{cap} is over 64 KiB"


def test_only_page_bodies_may_take_a_slot():
    bodies = {key for key, kind in SITES.items() if kind == BODY}
    assert {key[3] for key in bodies} == {"body"}


def test_every_classified_cap_is_enforced_where_the_value_is_scanned():
    sites = {k: v for k, v in SITES.items() if v not in NOT_A_CAP}
    assert sites, "no capped site: the check is broken, not the code clean"
    trees = _trees_by_file()
    assert _cap_missing(sites, trees, CAP_CHECKED_IN) == []
    for cap, (file, function) in sorted(ALSO_CAPPED.items()):
        assert _is_checked(_reachable(trees[file], function), cap.split(".")[1]), cap


# The walk is shown to fail: each source below is a scan call nobody classified, spelled a
# way the old walk (which matched `ast.unparse(node.func)` against a list of names) missed.
_UNCLASSIFIED = [
    ("alias_from_import", "from ream.scan import scan as s\ndef f(x):\n    s(x)\n"),
    ("alias_module", "import ream.scan as sc\ndef f(x):\n    sc.scan(x)\n"),
    ("alias_from_ream", "from ream import scan as z\ndef f(x):\n    z.scan(x)\n"),
    ("dotted", "import ream.scan\ndef f(x):\n    ream.scan.scan(x)\n"),
    ("relative", "from . import scan\ndef f(x):\n    scan.scan(x)\n"),
    ("relative_name", "from .scan import scan\ndef f(x):\n    scan(x)\n"),
    ("old_package_name", "import artifacts.scan as a\ndef f(x):\n    a.scan(x)\n"),
    (
        "alias_of_an_alias",
        "from ream import scan\nq = scan.scan\ndef f(x):\n    q(x)\n",
    ),
    (
        "tuple_alias",
        "from ream import scan\nq, r = scan.scan, 1\ndef f(x):\n    q(x)\n",
    ),
    (
        "function_level_import",
        "def f(x):\n    from ream.scan import scan\n    scan(x)\n",
    ),
    ("keyword_argument", "from ream import scan\ndef f(x):\n    scan.scan(text=x)\n"),
    (
        "through_a_helper_module",
        "from ream import comments\ndef f(x):\n    comments.store._check_secrets(x, 'f', agent='a', artifact_id=None)\n",
    ),
    (
        "store_helper_alias",
        "from ream.store import _guard as g\ndef f(x):\n    g(x, 1, 'title', agent='a', artifact_id=None)\n",
    ),
    ("getattr", "from ream import scan\ndef f(x):\n    getattr(scan, 'scan')(x)\n"),
    (
        "import_module",
        "import importlib\ndef f(x):\n    importlib.import_module('ream.scan').scan(x)\n",
    ),
    (
        "passed_not_called",
        "from ream import scan\ndef f(pool, x):\n    pool.submit(scan.scan, x)\n",
    ),
    ("method_on_an_unknown_object", "def f(self, x):\n    self.scan(x)\n"),
    ("unknown_receiver", "def f(mod, x):\n    mod._check_secrets(x)\n"),
    ("star_import", "from ream.scan import *\n"),
    # a reference, not a call, through a receiver nothing resolves
    ("unknown_receiver_passed", "def f(pool, o, x):\n    pool.submit(o.scan, x)\n"),
    (
        "unknown_receiver_partial",
        "import functools\ndef f(self):\n    return functools.partial(self._guard, 1)\n",
    ),
    # the module's own namespace
    (
        "vars_of_the_module",
        "from ream import scan\ndef f():\n    return vars(scan)['scan']\n",
    ),
    (
        "dict_of_the_module",
        "from ream import scan\ndef f():\n    return scan.__dict__['scan']\n",
    ),
    (
        "getattr_with_a_name_read_at_run_time",
        "from ream import scan\ndef f(n):\n    return getattr(scan, n)\n",
    ),
    # a ream name that looks like a scan function but cannot be followed to one
    (
        "near_miss_in_another_module",
        "from ream.comments import _check_secrets\ndef f(x):\n    _check_secrets(x)\n",
    ),
]
# Each of these needs another module to import from: a re-export of a scan function.
_REEXPORTED = {"ream.reexport": "from ream.store import _check_secrets, check_body\n"}
_UNCLASSIFIED_VIA_REEXPORT = [
    (
        "reexport",
        "from ream.reexport import _check_secrets\ndef f(x):\n    _check_secrets(x)\n",
    ),
    (
        "reexport_alias",
        "from ream.reexport import _check_secrets as c\ndef f(x):\n    c(x)\n",
    ),
    (
        "reexport_module_attr",
        "from ream import reexport\ndef f(x):\n    reexport.check_body(x)\n",
    ),
]


@pytest.mark.parametrize(
    "source", [s for _, s in _UNCLASSIFIED], ids=[n for n, _ in _UNCLASSIFIED]
)
def test_a_hidden_scan_call_is_found_and_unclassified(source):
    found = _synthetic(source)
    assert found, "the walk did not see it"
    assert set(found) - set(SITES), "the walk saw it but it would pass as classified"


@pytest.mark.parametrize(
    "source",
    [s for _, s in _UNCLASSIFIED_VIA_REEXPORT],
    ids=[n for n, _ in _UNCLASSIFIED_VIA_REEXPORT],
)
def test_a_scan_call_through_a_reexport_is_found_and_unclassified(source):
    found = _synthetic(source, _REEXPORTED)
    assert found, "the walk did not see it"
    assert set(found) - set(SITES), "the walk saw it but it would pass as classified"
    assert all(call.startswith("store.") for _f, _fn, call, _a in found), found


def test_an_alias_is_the_same_site_as_the_plain_call():
    plain = _synthetic("from ream import scan\ndef f(x):\n    scan.scan(x)\n")
    aliased = _synthetic("import ream.scan as sc\ndef f(x):\n    sc.scan(x)\n")
    assert plain == aliased == {("synthetic.py", "f", "scan.scan", "x"): 1}


def test_unrelated_calls_are_not_flagged():
    assert not _synthetic(
        "import re\nfrom ream import text\n"
        "def f(x):\n    re.compile(x)\n    text.scan_words(x)\n    print(x)\n"
        "    return re.scan\n"
    )


def test_a_second_identical_call_in_one_function_is_a_second_site():
    found = _synthetic(
        "from ream import scan\ndef f(x):\n    scan.scan(x)\n    scan.scan(x)\n"
    )
    key = ("synthetic.py", "f", "scan.scan", "x")
    assert found == {key: 2}
    assert _count_problems(found, {key: BODY}, {}) != []  # classified once: refused
    assert _count_problems(found, {key: BODY}, {key: 2}) == []


def test_an_unresolved_site_is_keyed_by_the_outermost_function():
    found = _synthetic(
        "def outer(f):\n    def inner(t):\n        return f.scan(t)\n    return inner\n"
    )
    assert found == {("synthetic.py", "outer", "?.scan", "t"): 1}


def _cap_sites(*names):
    return {("m.py", fn, "scan.scan", "v"): "m.MAX" for fn in names}


def test_a_cap_that_is_not_enforced_is_caught():
    trees = {
        "m.py": ast.parse(
            "MAX = 10\n"
            "def checked(v):\n    if len(v) > MAX:\n        raise ValueError\n    scan(v)\n"
            "def via_helper(v):\n    _size(v)\n    scan(v)\n"
            "def _size(v):\n    assert len(v) <= MAX\n"
            "def via_check_size(v):\n    _check_size(v, MAX, 'v')\n    scan(v)\n"
            "def via_guard(v):\n    _guard(v, MAX, 'v')\n    scan(v)\n"
            "def via_sanitize(v):\n    v = sanitize(v, MAX)\n    scan(v)\n"
            "def unchecked(v):\n    scan(v)\n"
            "def only_read(v):\n    limit = MAX\n    scan(v)\n"
            "def other_name(v):\n    if len(v) > OTHER:\n        raise ValueError\n    scan(v)\n"
        )
    }
    ok = _cap_sites(
        "checked", "via_helper", "via_check_size", "via_guard", "via_sanitize"
    )
    assert _cap_missing(ok, trees, {}) == []
    for bad in ("unchecked", "only_read", "other_name"):  # a bare read is not a check
        assert len(_cap_missing(_cap_sites(bad), trees, {})) == 1, bad
    # a check elsewhere, named for the site (in the same file it must be reached from it)
    elsewhere = {"n.py": trees["m.py"], **trees}
    where = {("m.py", "unchecked", "scan.scan", "v"): (("n.py", "checked", "MAX"),)}
    assert _cap_missing(_cap_sites("unchecked"), elsewhere, where) == []
    same_file = {("m.py", "unchecked", "scan.scan", "v"): (("m.py", "checked", "MAX"),)}
    assert _cap_missing(_cap_sites("unchecked"), trees, same_file)
    # a cap in a comment or a docstring is no cap
    doc = {"m.py": ast.parse('def f(v):\n    """MAX"""\n    # MAX\n    scan(v)\n')}
    assert _cap_missing(_cap_sites("f"), doc, {})


def test_the_form_field_length_check_is_required():
    key = ("formanswer.py", "relay", "store._check_secrets", "value")
    sites = {key: "forms.MAX_MAXLENGTH"}
    real = _trees_by_file()
    assert _cap_missing(sites, real, CAP_CHECKED_IN) == []
    # `formanswer._one` without its `len(text) > cap` comparison, or no longer reached from
    # the site: refused
    source = pathlib.Path(SRC / "formanswer.py").read_text()
    assert "if len(text) > cap:" in source
    without = ast.parse(source.replace("if len(text) > cap:", "if False:"))
    assert _cap_missing(sites, {**real, "formanswer.py": without}, CAP_CHECKED_IN)
    unreached = ast.parse(source.replace("_one(spec, value)", "_two(spec, value)"))
    assert _cap_missing(sites, {**real, "formanswer.py": unreached}, CAP_CHECKED_IN)
