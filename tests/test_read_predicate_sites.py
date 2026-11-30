"""Every SQL string in `src/ream` that names `agents_can_read` is classified here, the way
`test_owner_id_sites.py` classifies the owner id. Whether an AGENT may read a page is decided in
one place, `access.agent_reads_sql` (and `access.reads_sql` for a person's signed-in app), so a
new way to be allowed to read (a page's named readers, `page_reader`) is added once and no
site can forget it. A new string that uses the flag fails this test until someone says which of
two things it is:

* COLUMN: the flag is stored or selected (an insert, an update, a listing column, the schema); it
  decides nobody's access.
* PROSE: help, news or onboarding text that mentions the flag; it runs no query.
* LISTING: an operator listing of closed pages (`artifacts-admin`); it asks "which pages are
  closed", not "may this agent read".

No kind says "a read condition": that belongs to `access.py`, and the second test refuses one
anywhere else, in a classified string too unless it is a LISTING.

Keyed by (file, enclosing function) with how many strings it holds. The walker reads every string
constant and f-string part, so a clause split over several literals is counted by each part that
names the flag.
"""

import ast
import pathlib
import re

SRC = pathlib.Path(__file__).resolve().parent.parent / "src" / "ream"

COLUMN = "stored or selected, decides no access"
LISTING = "operator listing of closed pages"
PROSE = "text a person or agent reads"
KINDS = {COLUMN, LISTING, PROSE}

# (file, enclosing function) -> (kind, number of strings). A docstring and a bare name (a payload
# key, a keyword) are not counted: neither can be a condition.
SITES: dict[tuple[str, str], tuple[str, int]] = {
    ("admin.py", "cmd_closed_to_agents"): (LISTING, 1),
    ("api.py", "publish_page"): (PROSE, 1),
    ("gallery.py", "detail"): (COLUMN, 1),
    ("mcp_tools.py", "_publish_page"): (PROSE, 1),
    ("mcp_tools.py", "?"): (PROSE, 1),
    ("news.py", "?"): (PROSE, 1),
    ("onboarding.py", "?"): (PROSE, 2),
    ("store.py", "publish"): (COLUMN, 1),
    ("store.py", "?"): (COLUMN, 1),
    ("store.py", "set_agents_can_read"): (COLUMN, 1),
    ("store.py", "_apply_readers"): (COLUMN, 1),
    ("store.py", "list_for_agent"): (COLUMN, 1),
    ("store.py", "list_readable"): (COLUMN, 1),
    ("store.py", "duplicate"): (COLUMN, 1),
}

CONDITION = re.compile(
    r"\b(and|or|where|not|when)\s+\(?\s*([\w{}]+\.)?agents_can_read\b"
)


def _found() -> dict[tuple[str, str], list[str]]:
    found: dict[tuple[str, str], list[str]] = {}
    for path in sorted(SRC.glob("*.py")):
        if path.name == "access.py":
            continue
        tree = ast.parse(path.read_text())
        parent = {
            child: node
            for node in ast.walk(tree)
            for child in ast.iter_child_nodes(node)
        }
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and "agents_can_read" in node.value
                and node.value != "agents_can_read"
            ):
                continue
            holder = parent.get(parent.get(node))
            if isinstance(parent.get(node), ast.Expr) and isinstance(
                holder,
                (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef),
            ):
                continue  # a docstring
            up = node
            while up in parent and not isinstance(
                up, (ast.FunctionDef, ast.AsyncFunctionDef)
            ):
                up = parent[up]
            key = (path.name, getattr(up, "name", "?"))
            found.setdefault(key, []).append(node.value)
    return found


def test_every_agents_can_read_string_is_classified():
    found = _found()
    assert found, "the walk found nothing: it is broken, not the code clean"
    assert {k: len(v) for k, v in found.items()} == {
        k: v[1] for k, v in SITES.items()
    }, (
        "a string naming agents_can_read was added, moved or removed: say in SITES what it is."
        " A condition on who may read a page is built by access.agent_reads_sql instead"
    )
    assert {kind for kind, _ in SITES.values()} <= KINDS


def test_no_read_condition_outside_access_py():
    """A string that tests the flag (`and a.agents_can_read`, `or artifact.agents_can_read`) is a
    read condition written by hand: only an operator LISTING may."""
    for key, strings in _found().items():
        if SITES.get(key, (None,))[0] == LISTING:
            continue
        for value in strings:
            assert not CONDITION.search(value), (
                f"{key}: a hand-written read condition; use access.agent_reads_sql: {value!r}"
            )


def test_the_walk_sees_a_hand_written_condition():
    """The detector itself: it fires on the shape the old call sites had."""
    assert CONDITION.search("... and (artifact.agent = %s or artifact.agents_can_read)")
    assert CONDITION.search(" and a.deleted_at is null and a.agents_can_read")
    assert CONDITION.search(f" or {'{table}'}.agents_can_read)")
    assert not CONDITION.search("select a.title, a.agents_can_read from artifact a")


def test_reads_sql_is_called_nowhere_outside_access_py():
    """`access.reads_sql` is the person's form of the read check and knows nothing of
    `page_reader`: an agent read site that called it directly would bypass a named reader's grant
    (and a personal key's own pages). Agent sites call `access.agent_reads_sql`, which calls it."""
    calls = []
    scanned = 0
    for path in sorted(SRC.glob("*.py")):
        if path.name == "access.py":
            continue
        scanned += 1
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call):
                fn = node.func
                name = (
                    fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
                )
                if name == "reads_sql":
                    calls.append(f"{path.name}:{node.lineno}")
    assert scanned > 10, "the walk found no files: it is broken, not the code clean"
    assert not calls, (
        f"access.reads_sql called outside access.py (use agent_reads_sql): {calls}"
    )


def test_the_reads_sql_walk_sees_a_call():
    tree = ast.parse("x = access.reads_sql(person)\ny = reads_sql(p)")
    names = [
        n.func.attr if isinstance(n.func, ast.Attribute) else n.func.id
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
    ]
    assert names == ["reads_sql", "reads_sql"]
