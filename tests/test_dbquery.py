"""Filters, ordering and cursors of a page's database (docs/agent/specs/2026-12-21-live-pages-design.md,
"Queries"). Pure; no database."""

import base64
import json

import pytest

from ream import dbquery
from ream.dbquery import QueryError


def q(where=None, order=None) -> dbquery.Query:
    return dbquery.Query(dbquery.parse_filters(where), dbquery.parse_order(order))


def hit(doc, *filters) -> bool:
    return dbquery.matches(doc, dbquery.parse_filters(list(filters)))


# --- parsing ---------------------------------------------------------------------------------


def test_ten_filters_are_accepted_and_eleven_refused():
    ten = [["a", "==", i] for i in range(10)]
    assert len(dbquery.parse_filters(ten)) == 10
    with pytest.raises(QueryError, match="at most 10"):
        dbquery.parse_filters(ten + [["a", "==", 10]])


@pytest.mark.parametrize(
    "bad",
    [
        "a == 1",
        [["a", "==", 1], "x"],
        [["a", "=="]],
        [["a", "==", 1, 2]],
        [[1, "==", 1]],
        [["", "==", 1]],
        [["a..b", "==", 1]],
        [[".a", "==", 1]],
        [["a", "~=", 1]],
        [["a", 3, 1]],
        [["a", "in", 1]],
        [["a", "in", "abc"]],
        [["a", "==", float("nan")]],
        [["a", "==", [float("inf")]]],
        [["a", "==", object()]],
        [["x" * 257, "==", 1]],
    ],
)
def test_a_bad_filter_is_refused(bad):
    with pytest.raises(QueryError):
        dbquery.parse_filters(bad)


def test_a_refusal_names_the_filter_and_never_the_value():
    with pytest.raises(QueryError) as e:
        dbquery.parse_filters([["a", "==", 1], ["b", "??", "s3cret"]])
    assert "filter 1" in e.value.detail
    assert "s3cret" not in e.value.detail


@pytest.mark.parametrize("bad", [3, "", "-", "a..b", "-.a", ["a"]])
def test_a_bad_order_is_refused(bad):
    with pytest.raises(QueryError):
        dbquery.parse_order(bad)


def test_order_and_filters_parse_to_fields_and_direction():
    assert dbquery.parse_order(None) is None
    assert dbquery.parse_order("n") == dbquery.Order(("n",), False)
    assert dbquery.parse_order("-a.b") == dbquery.Order(("a", "b"), True)
    assert dbquery.parse_filters(None) == ()
    assert dbquery.parse_filters([["a.b", ">=", 2]]) == (
        dbquery.Filter(("a", "b"), ">=", 2),
    )


# --- comparisons -------------------------------------------------------------------------------


def test_comparisons_hold_between_values_of_the_same_type():
    d = {"n": 5, "f": 2.5, "s": "bob", "b": True, "z": None}
    assert hit(d, ["n", "==", 5])
    assert hit(d, ["n", "==", 5.0])
    assert hit(d, ["n", "!=", 6])
    assert hit(d, ["n", "<", 6]) and hit(d, ["n", "<=", 5])
    assert hit(d, ["n", ">", 4]) and hit(d, ["n", ">=", 5])
    assert not hit(d, ["n", ">", 5]) and not hit(d, ["n", "<", 5])
    assert hit(d, ["f", "<", 3])
    assert (
        hit(d, ["s", "<", "carl"])
        and hit(d, ["s", ">", "al"])
        and hit(d, ["s", "==", "bob"])
    )
    assert hit(d, ["b", "==", True]) and hit(d, ["b", "!=", False])
    assert hit(d, ["z", "==", None])
    assert not hit(d, ["z", "!=", None])


def test_values_of_different_types_never_compare():
    d = {"n": 1, "s": "1", "b": True, "z": None, "a": [1], "o": {"k": 1}}
    for op in dbquery.OPS[:6]:
        assert not hit(d, ["n", op, "1"])
        assert not hit(d, ["s", op, 1])
        assert not hit(d, ["n", op, True])
        assert not hit(d, ["b", op, 1])
        assert not hit(d, ["z", op, 0])
        assert not hit(d, ["z", op, False])
        assert not hit(d, ["a", op, 1])
        assert not hit(d, ["o", op, [1]])
    # A bool is not a number, whichever way it is written.
    assert not hit({"x": True}, ["x", "==", 1])
    assert not hit({"x": 1}, ["x", "==", True])
    assert not hit({"x": 0}, ["x", "==", False])


def test_ordering_ops_compare_nothing_that_has_no_order():
    d = {"z": None, "a": [1, 2], "o": {"k": 1}}
    for op in ("<", "<=", ">", ">="):
        assert not hit(d, ["z", op, None])
        assert not hit(d, ["a", op, [1, 2]])
        assert not hit(d, ["o", op, {"k": 1}])
    assert hit(d, ["a", "==", [1, 2]]) and hit(d, ["o", "==", {"k": 1}])
    assert not hit({"a": [True]}, ["a", "==", [1]])
    assert not hit({"o": {"k": True}}, ["o", "==", {"k": 1}])


def test_a_missing_field_never_matches():
    d = {"a": {"b": 1}, "s": "x"}
    for op in dbquery.OPS:
        value = [1] if op == "in" else 1
        assert not hit(d, ["nope", op, value])
        assert not hit(d, ["a.c", op, value])
        assert not hit(d, ["s.b", op, value])  # a string has no keys
    assert not hit(d, ["nope", "!=", 1])
    assert not hit({}, ["a", "==", None])
    assert hit({"a": None}, ["a", "==", None])


def test_a_dotted_field_reaches_nested_keys():
    d = {"user": {"name": "bo", "tags": ["x"], "age": 30}}
    assert hit(d, ["user.name", "==", "bo"])
    assert hit(d, ["user.age", ">", 18])
    assert hit(d, ["user", "==", d["user"]])
    assert not hit(d, ["user.name.first", "==", "b"])


def test_in_asks_whether_the_value_is_one_of_a_list():
    d = {"s": "b", "n": 2, "b": True}
    assert hit(d, ["s", "in", ["a", "b"]])
    assert not hit(d, ["s", "in", ["a", "c"]])
    assert not hit(d, ["s", "in", []])
    assert hit(d, ["n", "in", [1, 2.0]])
    assert not hit(d, ["n", "in", ["2"]])
    assert not hit(d, ["b", "in", [1]])
    assert hit(d, ["b", "in", [False, True]])


def test_contains_finds_a_substring_or_an_element():
    d = {"s": "hello world", "a": ["x", 2, {"k": 1}], "n": 5}
    assert hit(d, ["s", "contains", "lo wo"])
    assert not hit(d, ["s", "contains", "HELLO"])
    assert not hit(d, ["s", "contains", 5])
    assert hit(d, ["a", "contains", "x"])
    assert hit(d, ["a", "contains", 2])
    assert hit(d, ["a", "contains", {"k": 1}])
    assert not hit(d, ["a", "contains", "2"])
    assert not hit(d, ["a", "contains", True])
    assert not hit(d, ["n", "contains", 5])
    assert not hit({"a": [1]}, ["a", "contains", True])


def test_every_filter_must_pass():
    d = {"a": 1, "b": "x"}
    assert hit(d, ["a", "==", 1], ["b", "==", "x"])
    assert not hit(d, ["a", "==", 1], ["b", "==", "y"])
    assert dbquery.matches(d, ())


# --- order and paging ----------------------------------------------------------------------------


def rows(*docs):
    return [(f"c/{i:02d}", d) for i, d in enumerate(docs)]


def paths(items):
    return [p for p, _ in items]


def test_an_unordered_query_pages_by_path():
    data = rows(*({"n": i} for i in range(7)))
    items, nxt = dbquery.select(data, q(), 3)
    assert paths(items) == ["c/00", "c/01", "c/02"] and nxt == "c/02"
    items, nxt = dbquery.select(data, q(), 3, nxt)
    assert paths(items) == ["c/03", "c/04", "c/05"] and nxt == "c/05"
    items, nxt = dbquery.select(data, q(), 3, nxt)
    assert paths(items) == ["c/06"] and nxt is None
    items, nxt = dbquery.select(data, q(), 7)
    assert len(items) == 7 and nxt is None


def test_a_filtered_query_pages_over_what_passes():
    data = rows(*({"n": i} for i in range(10)))
    query = q([["n", ">=", 4], ["n", "<", 9]])
    items, nxt = dbquery.select(data, query, 2)
    assert [d["n"] for _, d in items] == [4, 5] and nxt == "c/05"
    items, nxt = dbquery.select(data, query, 2, nxt)
    assert [d["n"] for _, d in items] == [6, 7] and nxt == "c/07"
    items, nxt = dbquery.select(data, query, 2, nxt)
    assert [d["n"] for _, d in items] == [8] and nxt is None


def test_type_order_is_null_then_bool_then_number_then_string():
    data = rows(
        {"k": "a"},
        {"k": 3},
        {"k": True},
        {"k": None},
        {"k": False},
        {"k": -1},
        {"k": "B"},
        {"k": 2.5},
    )
    items, _ = dbquery.select(data, q(order="k"), 20)
    assert [d["k"] for _, d in items] == [None, False, True, -1, 2.5, 3, "B", "a"]
    items, _ = dbquery.select(data, q(order="-k"), 20)
    assert [d["k"] for _, d in items] == ["a", "B", 3, 2.5, -1, True, False, None]


def test_a_document_without_the_order_field_is_left_out():
    data = rows(
        {"k": 1}, {"j": 1}, {"k": None}, {}, {"k": [1]}, {"k": {"a": 1}}, {"k": 0}
    )
    items, nxt = dbquery.select(data, q(order="k"), 20)
    assert paths(items) == ["c/02", "c/06", "c/00"] and nxt is None


def test_ties_break_by_path_ascending_either_way():
    data = rows({"k": 1}, {"k": 2}, {"k": 1}, {"k": 2})
    items, _ = dbquery.select(data, q(order="k"), 9)
    assert paths(items) == ["c/00", "c/02", "c/01", "c/03"]
    items, _ = dbquery.select(data, q(order="-k"), 9)
    assert paths(items) == ["c/01", "c/03", "c/00", "c/02"]


def test_an_ordered_query_pages_with_the_cursor_value_in_both_directions():
    data = rows(*({"k": i % 4, "i": i} for i in range(11)))
    for order in ("k", "-k", "i", "-i"):
        query = q([["i", ">=", 1]], order)
        whole, _ = dbquery.select(data, query, 99)
        seen, after = [], None
        while True:
            items, after = dbquery.select(data, query, 3, after)
            seen += items
            assert len(items) <= 3
            if after is None:
                break
        assert seen == whole
        assert len(set(paths(seen))) == len(seen) == 10


def test_a_filter_and_the_order_may_name_different_fields():
    data = rows({"a": 1, "k": "z"}, {"a": 2, "k": "y"}, {"a": 1, "k": "x"})
    items, _ = dbquery.select(data, q([["a", "==", 1]], "k"), 9)
    assert paths(items) == ["c/02", "c/00"]


def test_a_limit_below_one_is_a_programming_error():
    with pytest.raises(ValueError, match="limit"):
        dbquery.select([], q(), 0)


# --- cursors -------------------------------------------------------------------------------------


def test_a_cursor_round_trips():
    query = q([["a", "==", 1]])
    token = dbquery.encode_cursor("c/05", query)
    assert dbquery.decode_cursor(token, query) == "c/05"
    assert "=" not in token and "+" not in token and "/" not in token
    ordered = q(None, "-k")
    for after in (
        ["x", "c/01"],
        [3, "c/01"],
        [None, "c/01"],
        [True, "c/01"],
        [2.5, "c/01"],
    ):
        t = dbquery.encode_cursor(after, ordered)
        assert dbquery.decode_cursor(t, ordered) == after


def test_a_cursor_is_base64url_of_after_and_q():
    token = dbquery.encode_cursor("c/05", q())
    body = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
    assert set(body) == {"after", "q"} and body["after"] == "c/05"


def test_a_cursor_from_a_different_query_is_refused():
    base = q([["a", "==", 1]], "k")
    token = dbquery.encode_cursor(["x", "c/01"], base)
    for other in (
        q([["a", "==", 2]], "k"),
        q([["a", "!=", 1]], "k"),
        q([["b", "==", 1]], "k"),
        q([["a", "==", 1]], "-k"),
        q([["a", "==", 1]], "j"),
        q([["a", "==", 1]]),
        q(None, "k"),
        q(),
    ):
        with pytest.raises(QueryError, match="another query"):
            dbquery.decode_cursor(token, other)
    assert dbquery.decode_cursor(token, q([["a", "==", 1]], "k")) == ["x", "c/01"]


def test_a_cursor_is_bound_to_its_scope():
    token = dbquery.encode_cursor("c/05", q(), scope="notes")
    assert dbquery.decode_cursor(token, q(), scope="notes") == "c/05"
    with pytest.raises(QueryError, match="another query"):
        dbquery.decode_cursor(token, q(), scope="tasks")
    with pytest.raises(QueryError, match="another query"):
        dbquery.decode_cursor(token, q())


def _forge(obj) -> str:
    raw = json.dumps(obj).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def test_a_malformed_cursor_is_refused():
    query = q(None, "k")
    good_q = dbquery.query_hash(query)
    for bad in (
        "",
        "!!!",
        "e30",  # {}
        _forge([]),
        _forge({"after": ["a", "p"]}),
        _forge({"after": ["a", "p"], "q": good_q, "x": 1}),
        _forge({"after": "p", "q": good_q}),  # an unordered cursor on an ordered query
        _forge({"after": [[1], "p"], "q": good_q}),
        _forge({"after": ["a", 1], "q": good_q}),
        _forge({"after": ["a"], "q": good_q}),
        "A" * 5000,
        base64.urlsafe_b64encode(b"\xff\xfe").decode(),
        base64.urlsafe_b64encode(b"not json").decode(),
    ):
        with pytest.raises(QueryError):
            dbquery.decode_cursor(bad, query)
    with pytest.raises(QueryError):
        dbquery.decode_cursor(
            _forge({"after": ["a", "p"], "q": dbquery.query_hash(q())}), q()
        )
    with pytest.raises(QueryError):
        dbquery.decode_cursor(None, q())  # type: ignore[arg-type]


def test_the_module_is_pure():
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(dbquery))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert imported <= {
        "__future__",
        "base64",
        "binascii",
        "hashlib",
        "json",
        "math",
        "collections",
        "dataclasses",
        "functools",
    }


def test_an_in_list_is_capped_at_thirty_values():
    dbquery.parse_filters([["n", "in", list(range(30))]])
    with pytest.raises(dbquery.QueryError, match="at most 30"):
        dbquery.parse_filters([["n", "in", list(range(31))]])


def test_a_filter_value_is_capped_in_size():
    dbquery.parse_filters([["s", "==", "x" * 4000]])
    with pytest.raises(dbquery.QueryError, match="longer than"):
        dbquery.parse_filters([["s", "==", "x" * 5000]])


def test_a_cursor_carrying_nan_is_refused():
    q = dbquery.Query(filters=(), order=dbquery.parse_order("n"))
    body = '{"after":[NaN,"a"],"q":' + json.dumps(dbquery.query_hash(q)) + "}"
    token = base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")
    with pytest.raises(dbquery.QueryError):
        dbquery.decode_cursor(token, q)
