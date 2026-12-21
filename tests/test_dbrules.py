"""The rules of a page's database (docs/agent/specs/2026-12-21-live-pages-design.md, "Rules"):
the grammar, the deepest rule winning, `{self}`, the levels. Pure; no database."""

import pytest

from ream import dbrules
from ream.dbrules import Caller, Rule, RulesError


def rule(path, read="view", write="admin"):
    return {"path": path, "read": read, "write": write}


def refusal(declared) -> RulesError:
    with pytest.raises(RulesError) as e:
        dbrules.parse(declared)
    return e.value


def seg(path):
    return tuple(path.split("/")) if path else ()


# --- the grammar ---------------------------------------------------------------------------


def test_an_empty_declaration_is_the_default_rules():
    rules = dbrules.parse({})
    assert rules == (Rule((), "view", "admin"),)
    assert dbrules.to_json(rules) == dbrules.DEFAULT


@pytest.mark.parametrize(
    ("declared", "index"),
    [
        ("rules", None),
        ([], None),
        ({"rule": []}, None),
        ({"rules": [], "extra": 1}, None),
        ({"rules": {}}, None),
        ({"rules": ["x"]}, 0),
        ({"rules": [rule("a"), {"path": "b", "read": "view"}]}, 1),
        ({"rules": [{**rule("a"), "extra": 1}]}, 0),
        ({"rules": [rule(1)]}, 0),
        ({"rules": [rule("a", read=3)]}, 0),
        ({"rules": [rule("a", read="root")]}, 0),
        ({"rules": [rule("a", write="Owner")]}, 0),
        ({"rules": [rule("a"), rule("b", write="nobody")]}, 1),
        ({"rules": [rule("a//b")]}, 0),
        ({"rules": [rule("/a")]}, 0),
        ({"rules": [rule("a/")]}, 0),
        ({"rules": [rule("a b")]}, 0),
        ({"rules": [rule("a/é")]}, 0),
        ({"rules": [rule("a\n")]}, 0),
        ({"rules": [rule("x" * 101)]}, 0),
        ({"rules": [rule("{Self}")]}, 0),
        ({"rules": [rule("a/{self}/{self}")]}, 0),
        ({"rules": [rule("a", read="self")]}, 0),
        ({"rules": [rule("a/b", write="self")]}, 0),
        ({"rules": [rule("a"), rule("b"), rule("a")]}, 2),
        ({"rules": [rule("{self}"), rule("{self}")]}, 1),
    ],
)
def test_every_grammar_refusal_names_its_rule_index(declared, index):
    err = refusal(declared)
    assert err.index == index
    assert err.detail
    assert str(err).endswith(err.detail)
    assert (str(err).startswith(f"rule {index}: ")) == (index is not None)


def test_a_path_of_17_segments_or_257_characters_is_refused():
    assert dbrules.parse({"rules": [rule("/".join("a" * 16))]})
    err = refusal({"rules": [rule("/".join("a" * 17))]})
    assert err.index == 0
    assert "segments" in err.detail
    long_ok = "/".join(["a" * 63] * 4)  # 63*4 + 3 = 255
    assert dbrules.parse({"rules": [rule(long_ok)]})
    err = refusal({"rules": [rule(long_ok + "bb")]})  # 257
    assert err.index == 0
    assert "characters" in err.detail


def test_64_rules_are_accepted_and_65_refused():
    ok = {"rules": [rule(f"p{i}") for i in range(64)]}
    assert len(dbrules.parse(ok)) == 64
    err = refusal({"rules": [rule(f"p{i}") for i in range(65)]})
    assert err.index == 64
    assert "64" in err.detail


def test_a_segment_may_be_a_literal_or_self_and_a_level_self_needs_it():
    rules = dbrules.parse(
        {"rules": [rule("data/users/{self}", read="view", write="self")]}
    )
    assert rules[0].segments == ("data", "users", "{self}")
    assert rules[0].write == "self"
    assert dbrules.parse({"rules": [rule("A_b.c-d/9")]})


def test_the_stored_form_round_trips():
    declared = {
        "rules": [
            rule(""),
            rule("data", "view", "interact"),
            rule("data/users/{self}", "self", "self"),
            rule("private", "admin", "owner"),
        ]
    }
    rules = dbrules.parse(declared)
    assert dbrules.to_json(rules) == declared
    assert dbrules.parse(dbrules.to_json(rules)) == rules
    assert dbrules.parse(dbrules.to_json(dbrules.parse({}))) == dbrules.parse({})


# --- which rule governs ---------------------------------------------------------------------


def test_the_deepest_matching_rule_wins():
    rules = dbrules.parse(
        {
            "rules": [
                rule("", "view", "admin"),
                rule("a", "view", "view"),
                rule("a/b", "owner", "owner"),
            ]
        }
    )
    assert dbrules.governing(rules, seg("x/y")).segments == ()
    assert dbrules.governing(rules, seg("a")).segments == ("a",)
    assert dbrules.governing(rules, seg("a/c/d")).segments == ("a",)
    assert dbrules.governing(rules, seg("a/b")).segments == ("a", "b")
    assert dbrules.governing(rules, seg("a/b/c/d")).segments == ("a", "b")
    # The order the rules are written in does not matter.
    assert dbrules.governing(tuple(reversed(rules)), seg("a/b/c")).segments == (
        "a",
        "b",
    )


def test_a_rule_longer_than_the_path_does_not_govern_it():
    rules = dbrules.parse({"rules": [rule("a/b/c", "owner", "owner")]})
    assert dbrules.governing(rules, seg("a/b")) is None
    assert dbrules.governing(rules, seg("a/x/c")) is None


def test_a_literal_segment_beats_self_at_the_same_depth():
    rules = dbrules.parse(
        {
            "rules": [
                rule("data/{self}", "self", "self"),
                rule("data/shared", "view", "interact"),
            ]
        }
    )
    assert dbrules.governing(rules, seg("data/shared/x")).segments == ("data", "shared")
    assert dbrules.governing(rules, seg("data/u1/x")).segments == ("data", "{self}")
    # The first differing segment from the left decides.
    rules = dbrules.parse(
        {
            "rules": [
                rule("{self}/b", "self", "self"),
                rule("a/{self}", "self", "self"),
            ]
        }
    )
    assert dbrules.governing(rules, seg("a/b")).segments == ("a", "{self}")


def test_self_matches_any_segment_when_choosing_a_rule_and_depth_still_counts():
    rules = dbrules.parse(
        {
            "rules": [
                rule("data", "view", "view"),
                rule("data/{self}", "self", "self"),
                rule("data/{self}/public", "view", "self"),
            ]
        }
    )
    assert dbrules.governing(rules, seg("data/u1/notes")).segments == ("data", "{self}")
    assert dbrules.governing(rules, seg("data/u1/public/x")).segments == (
        "data",
        "{self}",
        "public",
    )
    assert dbrules.governing(rules, seg("data")).segments == ("data",)


# --- who may ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("level", "read", "write"),
    [
        ("view", True, False),
        ("interact", True, False),
        ("admin", True, True),
        ("owner", True, True),
    ],
)
def test_the_default_rules_let_viewers_read_and_admins_write(level, read, write):
    rules = dbrules.parse({})
    caller = Caller(level)
    assert dbrules.allows(rules, seg("any/thing"), "read", caller) is read
    assert dbrules.allows(rules, seg("any/thing"), "write", caller) is write


def test_the_levels_are_ordered_view_interact_admin_owner():
    assert dbrules.LEVELS == ("view", "interact", "admin", "owner")
    for i, need in enumerate(dbrules.LEVELS[:-1]):
        rules = dbrules.parse({"rules": [rule("", need, need)]})
        for j, held in enumerate(dbrules.LEVELS):
            for action in ("read", "write"):
                assert dbrules.allows(rules, (), action, Caller(held)) is (j >= i)
    with pytest.raises(ValueError, match="level"):
        Caller("self")


def test_no_matching_rule_denies_everyone_but_the_owner():
    rules = dbrules.parse({"rules": [rule("a", "view", "view")]})
    for held in ("view", "interact", "admin"):
        for action in ("read", "write"):
            assert not dbrules.allows(rules, seg("b/c"), action, Caller(held))
    assert dbrules.allows(rules, seg("b/c"), "read", Caller("owner"))
    assert dbrules.allows(rules, seg("b/c"), "write", Caller("owner"))
    assert not dbrules.allows((), (), "read", Caller("admin"))
    assert dbrules.allows((), (), "write", Caller("owner"))


def test_self_denies_every_caller_with_no_self_id_but_the_owner():
    rules = dbrules.parse({"rules": [rule("data/users/{self}", "self", "self")]})
    target = seg("data/users/u1/profile")
    for held in ("view", "interact", "admin"):
        for action in ("read", "write"):
            assert not dbrules.allows(rules, target, action, Caller(held))
            assert not dbrules.allows(rules, target, action, Caller(held, self_id=None))
    assert dbrules.allows(rules, target, "read", Caller("owner"))
    assert dbrules.allows(rules, target, "write", Caller("owner"))


def test_self_is_met_by_the_caller_whose_self_id_is_that_segment():
    rules = dbrules.parse({"rules": [rule("data/users/{self}", "self", "self")]})
    me = Caller("view", self_id="u1")
    assert dbrules.allows(rules, seg("data/users/u1/profile"), "read", me)
    assert dbrules.allows(rules, seg("data/users/u1"), "write", me)
    assert not dbrules.allows(rules, seg("data/users/u2/profile"), "read", me)
    assert not dbrules.allows(rules, seg("data/users/u2"), "write", me)


def test_a_self_rule_governs_its_subtree_even_with_a_looser_parent():
    rules = dbrules.parse(
        {
            "rules": [
                rule("data", "view", "admin"),
                rule("data/users/{self}", "self", "self"),
            ]
        }
    )
    # The parent would let a viewer read; the {self} rule governs, so it does not.
    assert not dbrules.allows(rules, seg("data/users/u1/p"), "read", Caller("view"))
    assert dbrules.allows(rules, seg("data/other"), "read", Caller("view"))


def test_a_rule_with_self_for_one_action_and_a_level_for_the_other():
    rules = dbrules.parse({"rules": [rule("data/{self}", "view", "self")]})
    assert dbrules.allows(rules, seg("data/u1"), "read", Caller("view"))
    assert not dbrules.allows(rules, seg("data/u1"), "write", Caller("admin"))
    assert dbrules.allows(rules, seg("data/u1"), "write", Caller("view", self_id="u1"))


def test_an_unknown_action_is_a_programming_error():
    with pytest.raises(ValueError, match="action"):
        dbrules.allows(dbrules.parse({}), (), "delete", Caller("view"))  # type: ignore[arg-type]


# --- effective -------------------------------------------------------------------------------


def test_effective_only_ever_lowers_a_level():
    for held in dbrules.LEVELS:
        assert dbrules.effective(held, None) == held
        for as_ in dbrules.LEVELS:
            got = dbrules.effective(held, as_)
            assert dbrules.LEVELS.index(got) <= dbrules.LEVELS.index(held)
            assert got == min(held, as_, key=dbrules.LEVELS.index)
    assert dbrules.effective("admin", "view") == "view"
    assert dbrules.effective("view", "admin") == "view"
    assert dbrules.effective("view", "owner") == "view"


@pytest.mark.parametrize(
    ("held", "as_"), [("self", "view"), ("view", "self"), ("x", None), ("view", "x")]
)
def test_effective_refuses_a_level_it_does_not_know(held, as_):
    with pytest.raises(ValueError, match="level"):
        dbrules.effective(held, as_)


def test_the_module_is_pure():
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(dbrules))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert imported <= {"__future__", "re", "collections", "dataclasses", "typing"}


@pytest.mark.parametrize("path", [".", "..", "a/../b", "a/./b"])
def test_dot_segments_are_refused(path):
    with pytest.raises(dbrules.RulesError):
        dbrules.parse({"rules": [{"path": path, "read": "view", "write": "admin"}]})
