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
    (
        "comments.py",
        "add",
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
        "readside.py",
        "answer_here",
        "store._check_secrets",
        "note",
    ): "decisions.MAX_NOTE_BYTES",
    ("receipts.py", "declare", "store._check_secrets", "body"): "receipts.MAX_NOTE",
    # A plug-in's own scanner, a callback handed in (`scanners.register(scan=...)`): not the
    # core scan, and it never takes a slot. It is given text the core scan has just cleared.
    ("scanners.py", "work", "?.scan", "text"): PLUGIN,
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
            return set(env.get(node.id, ()))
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


def _sites_in(
    file: str, module: str, tree: ast.Module, world: _World
) -> set[tuple[str, str, str, str]]:
    """Every place `tree` starts a scan: a call, however its name is spelled, and any other
    way of holding on to a scan function (passing it, storing it, `getattr` on its module)
    or calling one through a receiver nothing here can resolve."""
    env = world.envs[module]
    parent = {
        child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)
    }

    def enclosing(node: ast.AST) -> str:
        while node in parent:
            node = parent[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return node.name
        return "<module>"

    found = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.ImportFrom)
            and any(a.name == "*" for a in node.names)
            and _from_base(node, ".".join(module.split(".")[:-1]))
            in {"ream.scan", "ream.store"}
        ):
            found.add((file, enclosing(node), "star-import", "*"))
        if isinstance(node, (ast.Name, ast.Attribute)) and not isinstance(
            node.ctx, ast.Load
        ):
            continue
        if not isinstance(node, (ast.Name, ast.Attribute, ast.Call, ast.Subscript)):
            continue
        hit = world.resolve(node, env) & TARGETS
        up = parent.get(node)
        is_called = isinstance(up, ast.Call) and up.func is node
        if hit:
            name = _short(min(hit))
            if is_called:
                found.add((file, enclosing(node), name, _first_argument(up)))
            else:  # passed, stored, returned: it is called where nobody classified
                found.add((file, enclosing(node), name, "<reference>"))
        elif isinstance(node, ast.Call):
            func = node.func
            attr = func.attr if isinstance(func, ast.Attribute) else None
            attr = attr or (func.id if isinstance(func, ast.Name) else None)
            if attr in TARGET_ATTRS and not world.resolve(func, env):
                # a method or a name this walk cannot follow to where it is defined
                found.add((file, enclosing(node), f"?.{attr}", _first_argument(node)))
    return found


def _found() -> set[tuple[str, str, str, str]]:
    sources = _real_sources()
    world = _world(sources)
    found = set()
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC.parent).with_suffix("")
        parts = [p for p in rel.parts if p != "__init__"]
        module = ".".join(parts)
        found |= _sites_in(path.name, module, sources[module][1], world)
    return found


def _synthetic(
    source: str, module: str = "ream.synthetic"
) -> set[tuple[str, str, str, str]]:
    """The sites in `source` as if it were a module of `src/ream`."""
    sources = _real_sources()
    tree = ast.parse(source)
    sources[module] = ("ream", tree)
    world = _world(sources)
    return _sites_in("synthetic.py", module, tree, world)


def test_every_call_that_starts_a_scan_is_classified():
    found = _found()
    assert found, "the walk found no call site: it is broken, not the code clean"
    assert found - set(SITES) == set(), (
        "a new call that reaches the secret scan (or a new way to hold on to one): say in "
        "SITES whether it is the page body (may take a slot) or a field capped below "
        "SMALL_PAGE before its scan"
    )
    assert set(SITES) - found == set(), "a classified call site that no longer exists"


# Where each cap is enforced, when it is not in the calling function or a function of the same
# module that it calls: (file, function) of the check. Empty cells say nothing.
CAP_CHECKED_IN: dict[tuple[str, str, str, str], tuple[str, str]] = {
    # A form field's value is held to its own `maxlength` (`formanswer._one`, default
    # `DEFAULT_TEXT`), which `forms._build_form` refuses above `MAX_MAXLENGTH` when the page
    # is published; the answer side is not where the constant is read.
    ("formanswer.py", "relay", "store._check_secrets", "value"): (
        "forms.py",
        "_build_form",
    ),
    ("formanswer.py", "submit", "store._check_secrets", "v"): (
        "forms.py",
        "_build_form",
    ),
}


def _idents(nodes: list[ast.AST]) -> set[str]:
    """Every name or attribute read in `nodes` (not in a docstring or a comment)."""
    out = set()
    for root in nodes:
        for node in ast.walk(root):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                out.add(node.id)
            elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
                out.add(node.attr)
    return out


def _reads_in_function(tree: ast.Module, function: str, depth: int = 3) -> set[str]:
    """Names read by `function` and, to `depth` levels, by the functions of the same module it
    calls (by name, or as `self.x` / `cls.x`)."""
    defs: dict[str, list[ast.AST]] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defs.setdefault(node.name, []).append(node)
    seen: set[str] = set()
    frontier = [function]
    reads: set[str] = set()
    for _ in range(depth + 1):
        nxt = []
        for name in frontier:
            if name in seen or name not in defs:
                continue
            seen.add(name)
            reads |= _idents(defs[name])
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
    return reads


def _cap_missing(
    sites: dict[tuple[str, str, str, str], str],
    trees: dict[str, ast.Module],
    overrides: dict[tuple[str, str, str, str], tuple[str, str]],
) -> list[str]:
    """The classified sites whose named cap constant is never read where the value is bounded."""
    missing = []
    for key, cap in sorted(sites.items()):
        if cap in NOT_A_CAP:
            continue
        file, function, _call, _arg = key
        where_file, where_function = overrides.get(key, (file, function))
        constant = cap.split(".")[1]
        tree = trees.get(where_file)
        if tree is None or constant not in _reads_in_function(tree, where_function):
            missing.append(f"{key}: {cap} is not read in {where_file}:{where_function}")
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
    assert _cap_missing(sites, _trees_by_file(), CAP_CHECKED_IN) == []
    trees = _trees_by_file()
    for cap, (file, function) in sorted(ALSO_CAPPED.items()):
        assert cap.split(".")[1] in _reads_in_function(trees[file], function), cap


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
]


@pytest.mark.parametrize(
    "source", [s for _, s in _UNCLASSIFIED], ids=[n for n, _ in _UNCLASSIFIED]
)
def test_a_hidden_scan_call_is_found_and_unclassified(source):
    found = _synthetic(source)
    assert found, "the walk did not see it"
    assert found - set(SITES), "the walk saw it but it would pass as classified"


def test_an_alias_is_the_same_site_as_the_plain_call():
    plain = _synthetic("from ream import scan\ndef f(x):\n    scan.scan(x)\n")
    aliased = _synthetic("import ream.scan as sc\ndef f(x):\n    sc.scan(x)\n")
    assert plain == aliased == {("synthetic.py", "f", "scan.scan", "x")}


def test_unrelated_calls_are_not_flagged():
    assert (
        _synthetic(
            "import re\nfrom ream import text\n"
            "def f(x):\n    re.compile(x)\n    text.scan_words(x)\n    print(x)\n"
        )
        == set()
    )


def test_a_cap_that_is_not_enforced_is_caught():
    tree = ast.parse(
        "MAX = 10\n"
        "def checked(v):\n    if len(v) > MAX:\n        raise ValueError\n    scan(v)\n"
        "def via_helper(v):\n    _size(v)\n    scan(v)\n"
        "def _size(v):\n    assert len(v) <= MAX\n"
        "def unchecked(v):\n    scan(v)\n"
    )
    trees = {"m.py": tree}
    key = lambda fn: ("m.py", fn, "scan.scan", "v")
    sites = {
        key("checked"): "m.MAX",
        key("via_helper"): "m.MAX",
        key("unchecked"): "m.MAX",
    }
    missing = _cap_missing(sites, trees, {})
    assert len(missing) == 1 and "unchecked" in missing[0]
    assert (
        _cap_missing(
            {key("unchecked"): "m.MAX"}, trees, {key("unchecked"): ("m.py", "checked")}
        )
        == []
    )
    # a cap in a comment or a docstring is no cap
    doc = {"m.py": ast.parse('def f(v):\n    """MAX"""\n    # MAX\n    scan(v)\n')}
    assert _cap_missing({("m.py", "f", "scan.scan", "v"): "m.MAX"}, doc, {})
