"""Theming, slice 1 (docs/agent/specs/2026-12-08-theming-design.md): a theme file is
validated and held, and nothing reads it yet. The value grammar is the security core, since a
value ends up inside a `<style>`; the corpus below is every way found to leave a declaration."""

import re

import pytest

from ream import admin, design, envnames, settings, theme

OK = 'schema = 1\nname = "acme"\n'

COLOURS_OK = {
    "#0a5cc2": "#0a5cc2",
    "#0A5CC2": "#0a5cc2",
    "#abc": "#aabbcc",
    "#0a5cc2ff": "#0a5cc2",
    "#0a5cc280": "rgba(10,92,194,0.502)",
    "rgb(10, 92, 194)": "#0a5cc2",
    "rgba(10,92,194,.5)": "rgba(10,92,194,0.5)",
    "rgba(10,92,194,0.25)": "rgba(10,92,194,0.25)",
    "rgba(10,92,194,1)": "#0a5cc2",
    "rgb(10,92,194,0.5)": "rgba(10,92,194,0.5)",
}

COLOURS_BAD = [
    "red",
    "transparent",
    "inherit",
    "var(--ink)",
    "#12",
    "#12345",
    "#1234567",
    "#ggg",
    "rgb(256,0,0)",
    "rgb(1,2)",
    "rgb(1,2,3,4)",
    "rgb(-1,2,3)",
    "rgb(1.5,2,3)",
    "rgb(10%,2,3)",
    "hsl(1,2%,3%)",
    "rgba(1,2,3,.5) !important",
    "#fff;",
    "#fff\n",
    "",
    " #fff",
    "#fff ",
    "rgb(1 2 3)",
    "calc(1+1)",
    5,
    True,
    ["#fff"],
]

# Each is a way to end the declaration, the rule or the style element, or to fetch or run.
INJECTION = [
    "#fff;}body{display:none}",
    "#fff}</style><script>alert(1)</script>",
    "#fff;background:url(https://evil.example/x)",
    "url(https://evil.example/x)",
    "#fff;@import 'https://evil.example/x.css'",
    "@import url(x)",
    "#fff\\3b }",
    "\\72 ed",
    "#fff\nbody{display:none}",
    "#fff\r\nbody{}",
    "expression(alert(1))",
    "rgb(1,2,3);}",
    "rgb(1,2,3)/*",
    "#fff/**/",
    "Inter;}body{display:none}",
    "Inter}</style>",
    "Inter, url(x)",
    "Inter, @import",
    "Inter\\",
    "Inter\nsans-serif",
    "Inter: x",
    "Inter<b>",
    "'Inter\"",
    "\"Inter';}",
    "expression(alert(1))",
    "Inter, serif; --x:1",
    "a/b",
    "Inter\x00",
    "Inter" + chr(0x202E),
    "Intér",
    "Inter, , serif",
    ",",
    "'' ",
    "inherit",
    "serif, initial",
]


def _file(**tables: dict) -> bytes:
    """A theme file from tables of key = value; values are written as TOML strings."""
    out = OK
    for table, items in tables.items():
        out += f"[{table}]\n"
        for key, value in items.items():
            out += f"{key} = {_toml(value)}\n"
    return out.encode()


def _toml(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, list):
        return "[" + ",".join(_toml(v) for v in value) + "]"
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )
    escaped = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", escaped)
    return f'"{escaped}"'


def _problems(data: bytes) -> list[str]:
    found, problems = theme.check(data)
    assert (found is None) == bool(problems)
    return problems


# --- the design table marks the allowlist -------------------------------------------


def test_the_themable_names_are_the_ones_the_spec_lists():
    colours = {v.name for v in design.VALUES if v.kind == design.COLOUR}
    fonts = {v.name for v in design.VALUES if v.kind == design.FONT}
    assert colours == {
        *("paper", "ink", "muted", "card", "well", "line", "line-hover"),
        *("accent", "accent-soft", "accent-ink", "on-accent", "on-chosen"),
        *("chip", "chip-hover", "mark-ink", "mark-lift"),
    }
    assert fonts == {"sans", "display", "mono"}
    locked = {v.name for v in design.VALUES if v.kind == design.LOCKED}
    assert {
        *("ok", "now", "now-solid", "on-now", "danger", "danger-soft"),
        *("on-danger", "connect-err", "connect-ok", "backdrop", "pin-fill"),
    } <= locked
    assert {"sans-system", "sans-short", "mono-short"} <= locked
    assert all(
        n.startswith(("shadow", "text-", "space-")) or n in locked for n in locked
    )
    assert all(v.dark is not None for v in design.VALUES if v.kind == design.COLOUR)
    assert theme.COLOUR_KEYS[-1] == "bar"


def test_a_value_is_locked_unless_marked():
    assert design.Value("x", "#fff", None, "y").kind == design.LOCKED


# --- the grammar --------------------------------------------------------------------


@pytest.mark.parametrize(("given", "canonical"), COLOURS_OK.items())
def test_a_colour_of_the_grammar_is_accepted_and_rebuilt(given, canonical):
    found, problems = theme.check(_file(light={"accent": given}))
    assert problems == [] or all(p.startswith("contrast") for p in problems), problems
    assert theme.colour(given) == canonical
    if found:
        assert found.light["accent"] == canonical


@pytest.mark.parametrize("given", COLOURS_BAD)
def test_anything_else_is_not_a_colour(given):
    assert theme.colour(given) is None
    problems = _problems(_file(light={"paper": given}))
    assert any("[light] paper: not a colour" in p for p in problems)


@pytest.mark.parametrize(
    ("given", "canonical"),
    [
        ("Inter, system-ui, sans-serif", '"Inter",system-ui,sans-serif'),
        ("'Inter', \"Segoe UI\", sans-serif", '"Inter","Segoe UI",sans-serif'),
        ("Source Serif 4, Georgia, SERIF", '"Source Serif 4","Georgia",serif'),
        (
            "-apple-system, BlinkMacSystemFont, ui-sans-serif",
            '-apple-system,"BlinkMacSystemFont",ui-sans-serif',
        ),
        ("Fira_Code-Retina,monospace", '"Fira_Code-Retina",monospace'),
        ("monospace", "monospace"),
    ],
)
def test_a_font_stack_of_the_grammar_is_accepted_and_rebuilt(given, canonical):
    found, problems = theme.check(_file(fonts={"sans": given}))
    assert problems == [], problems
    assert found.fonts == {"sans": canonical}


def test_a_font_stack_over_the_length_cap_is_refused():
    assert theme.font_stack("a," * 99 + "a") is not None  # 199 characters
    assert theme.font_stack("a," * 100 + "a") is None  # 201


@pytest.mark.parametrize("given", INJECTION)
def test_the_injection_corpus_is_refused_as_a_colour_and_as_a_font(given):
    assert theme.colour(given) is None
    assert theme.font_stack(given) is None
    for table, key in (("light", "accent"), ("dark", "paper"), ("fonts", "mono")):
        if "\x00" in given:
            continue  # TOML cannot carry it: the file itself is refused
        problems = _problems(_file(**{table: {key: given}}))
        assert problems, (table, given)
        assert not any(len(given) > 4 and given in p for p in problems), (
            "a problem echoes a value"
        )


def test_what_is_emitted_is_built_from_the_parse_and_holds_no_such_character():
    data = _file(
        light={"accent": "rgb( 10 , 92 ,194 )", "ink": "#000"},
        dark={"accent": "#7fb2f5", "paper": "#101216"},
        fonts={
            "sans": "Inter, 'Segoe UI', sans-serif",
            "mono": "JetBrains Mono, monospace",
        },
    )
    found, problems = theme.check(data)
    assert problems == []
    out = found.css()
    for hazard in ("<", ">", "\\", "url", "@import", "expression", "/*", "'", "\n\n"):
        assert hazard not in out
    assert out.count("{") == out.count("}")
    # every line of the blocks is one `--name:value;`
    body = [ln for ln in out.splitlines() if ln.startswith("  --")]
    assert body and all(re.fullmatch(r"  --[a-z0-9-]+:[^;{}]+;", ln) for ln in body)


def test_a_key_that_is_an_injection_is_unknown_and_never_emitted():
    key = "accent:red;}</style><script>"
    data = f'schema = 1\n[light]\n"{key}" = "#fff"\n'.encode()
    found, problems = theme.check(data)
    assert found is None
    assert len(problems) == 1 and "is not a theme key" in problems[0]
    assert "</style>" not in problems[0] and "accent:red" not in problems[0]


# --- keys ---------------------------------------------------------------------------


def test_an_unknown_key_names_the_nearest_one():
    problems = _problems(_file(light={"acent": "#0a5cc2"}))
    assert problems == ["[light] 'acent' is not a theme key; nearest: accent"]
    problems = _problems(_file(fonts={"snas": "serif"}))
    assert problems == ["[fonts] 'snas' is not a theme key; nearest: sans"]


@pytest.mark.parametrize(
    "name",
    [
        "ok",
        "now",
        "now-solid",
        "on-now",
        "danger",
        "danger-soft",
        "on-danger",
        "connect-err",
        "connect-ok",
        "backdrop",
        "pin-fill",
        "shadow",
        "text-sm",
        "space-4",
        "wait",
        "rule",
        "bar-soft",
    ],
)
def test_a_locked_key_is_refused_as_locked(name):
    for table in ("light", "dark"):
        problems = _problems(_file(**{table: {name: "#0a5cc2"}}))
        assert problems == [f"[{table}] {name!r} is locked: a theme may not change it"]


@pytest.mark.parametrize("name", ["sans-system", "sans-short", "mono-short", "text-md"])
def test_a_variant_font_or_size_is_locked_under_fonts(name):
    assert _problems(_file(fonts={name: "serif"})) == [
        f"[fonts] {name!r} is locked: a theme may not change it"
    ]


def test_a_key_in_the_wrong_table_says_where_it_goes():
    assert _problems(_file(light={"sans": "serif"})) == [
        "[light] 'sans' is a font: set it under [fonts]"
    ]
    assert _problems(_file(fonts={"accent": "serif"})) == [
        "[fonts] 'accent' is a colour: set it under [light] and [dark]"
    ]


def test_the_mark_is_refused_until_it_is_built():
    problems = _problems(OK.encode() + b'[mark]\nfile = "acme-mark.svg"\n')
    assert len(problems) == 1 and "'mark' is not supported yet" in problems[0]


def test_unknown_top_level_schema_and_name_are_refused():
    assert any("'colours'" in p for p in _problems(OK.encode() + b"colours = 1\n"))
    for head in (b"", b"schema = 2\n", b'schema = "1"\n', b"schema = true\n"):
        assert "schema must be the whole number 1" in _problems(head + b'name = "a"\n')
    assert any("name must be" in p for p in _problems(b'schema = 1\nname = "a;}"\n'))
    assert any("name must be" in p for p in _problems(b"schema = 1\nname = 5\n"))
    assert _problems(b"schema = 1\nlight = 5\n") == ["[light] must be a table"]
    found, problems = theme.check(b"schema = 1\n")
    assert problems == [] and found.name == ""


def test_schema_is_the_integer_one_and_nothing_that_equals_it():
    for head in (b"schema = 1.0\n", b"schema = 1e0\n", b"schema = true\n"):
        assert "schema must be the whole number 1" in _problems(head + b'name = "a"\n')
    assert _problems(b"schema = 1\n") == []


def test_a_toml_error_says_where_never_what_the_file_held():
    marker = "hunter2zz"
    pattern = re.compile(r"the file is not valid TOML( at line [0-9]+, column [0-9]+)?")
    for data in (
        f'schema = 1\nname = "{marker}\n'.encode(),
        f"schema = 1\n{marker} = = 3\n".encode(),
        f"schema = {marker}\n".encode(),
        b"schema = 1\nschema = 1\n",
    ):
        (problem,) = _problems(data)
        assert pattern.fullmatch(problem), problem  # older Pythons give no position


def test_the_file_is_toml_utf8_and_small():
    assert "not valid TOML" in _problems(b"schema = ")[0]
    assert _problems(b"schema = 1\nschema = 1\n")[0].startswith(
        "the file is not valid TOML"
    )
    assert _problems(b'schema = 1\nname = "\xff"\n') == ["the file is not UTF-8"]
    big = OK.encode() + b"# " + b"x" * theme.MAX_BYTES + b"\n"
    assert _problems(big) == ["the file is larger than 32 KiB"]
    ok = OK.encode() + b"#" * (theme.MAX_BYTES - len(OK) - 1) + b"\n"
    assert len(ok) == theme.MAX_BYTES and _problems(ok) == []


def test_every_problem_is_listed_at_once():
    problems = _problems(
        b'schema = 2\nname = "a;"\n[light]\nacent = "#fff"\nink = "red"\nok = "#000"\n'
        b'[dark]\npaper = "url(x)"\n[fonts]\nsans = "a;b"\n[mark]\nfile = "x"\n'
    )
    assert len(problems) == 8, problems


# --- contrast -----------------------------------------------------------------------


def test_the_standard_look_passes_its_own_floors():
    rows = theme.contrasts(theme.Theme())
    assert len(rows) == 2 * len(theme.CHECKS)
    assert [r for r in rows if not r.ok] == []
    by = {(r.scheme, r.fg, r.bg): r.ratio for r in rows}
    # the one thin margin: the standard muted was 3.5:1 on paper; question 1 (a) raised it
    # to AA, so it is the least darkening that clears 4.5:1 on paper and card
    for scheme in ("light", "dark"):
        for surface in ("paper", "card"):
            assert by[scheme, "muted", surface] >= 4.5
    assert by["light", "muted", "paper"] < 4.6
    assert theme.check(OK.encode())[1] == []


def test_a_theme_of_low_contrast_is_refused_per_scheme_naming_the_pair():
    problems = _problems(_file(light={"ink": "#cccccc"}))
    assert [p.split(" is ")[0] for p in problems] == [
        "contrast: light ink on paper",
        "contrast: light ink on card",
    ]
    assert "below the 4.5:1 floor" in problems[0]
    # dark is judged on its own values: a light-only change leaves it standard
    assert not any("dark" in p for p in problems)
    problems = _problems(_file(dark={"muted": "#1c1f23"}))
    assert [p.split(" is ")[0] for p in problems] == [
        "contrast: dark muted on paper",
        "contrast: dark muted on card",
    ]
    assert "below the 4.5:1 floor" in problems[0]


def test_the_floors_hold_for_each_pair():
    for fg, bg, _floor in theme.CHECKS:
        # white on white, for the one colour the pair turns on
        data = _file(light={bg if bg == "accent" else fg: "#ffffff"})
        problems = [p for p in _problems(data) if f"light {fg} on {bg} " in p]
        assert problems, (fg, bg)


def test_alpha_is_composited_over_the_surface():
    # solid black ink passes; the same ink at 30% over the paper does not
    assert _problems(_file(light={"ink": "rgba(0,0,0,1)"})) == []
    assert any(
        "light ink on paper" in p
        for p in _problems(_file(light={"ink": "rgba(0,0,0,.3)"}))
    )
    # an accent with alpha is read over the paper, so on-accent text sees a pale fill
    assert any(
        "on-accent on accent" in p
        for p in _problems(_file(light={"accent": "rgba(15,111,99,.2)"}))
    )
    # a see-through paper sits on white (light) or black (dark)
    assert any(
        "light ink on paper" in p
        for p in _problems(_file(light={"paper": "rgba(0,0,0,0)", "ink": "#ffffff"}))
    )
    assert any(
        "dark ink on paper" in p
        for p in _problems(
            _file(dark={"paper": "rgba(255,255,255,0)", "ink": "#000000"})
        )
    )


def test_a_refused_value_adds_no_noise_contrast_problem():
    # `ink` is refused; the pair is skipped rather than judged on the standard ink
    problems = _problems(_file(light={"ink": "red"}))
    assert problems == [
        "[light] ink: not a colour; use #rgb, #rrggbb, #rrggbbaa, rgb(r,g,b) or rgba(r,g,b,a) with plain numbers"
    ]


def test_a_good_blue_theme_passes_and_reports_its_ratios():
    data = _file(
        light={"accent": "#0a5cc2", "accent-ink": "#08469a", "on-accent": "#ffffff"},
        dark={"accent": "#7fb2f5", "accent-ink": "#b3d1f9", "on-accent": "#06182f"},
    )
    found, problems = theme.check(data)
    assert problems == []
    rows = {(r.scheme, r.fg, r.bg): r for r in theme.contrasts(found)}
    assert rows["light", "on-accent", "accent"].ratio > 6
    assert all(r.ok for r in rows.values())


# --- css() and the theme in force ---------------------------------------------------


def test_css_is_empty_with_no_theme():
    assert theme.active() is None
    assert theme.css() == ""
    with theme.override(None):
        assert theme.css() == ""
    assert theme.Theme().css() == ""
    assert theme.parse(OK).css() == ""


def test_css_is_one_root_block_then_a_dark_block_shaped_like_design_root_css():
    t = theme.parse(
        _file(
            light={"accent": "#0a5cc2", "paper": "#ffffff"},
            dark={"accent": "#7fb2f5"},
            fonts={"sans": "Inter, sans-serif", "mono": "Fira Code, monospace"},
        )
    )
    with theme.override(t):
        out = theme.css()
    assert out == (
        ":root{\n  --paper:#ffffff;\n  --accent:#0a5cc2;"
        '\n  --sans:"Inter",sans-serif;\n  --sans-system:"Inter",sans-serif;'
        '\n  --sans-short:"Inter",sans-serif;'
        '\n  --mono:"Fira Code",monospace;\n  --mono-short:"Fira Code",monospace;\n}\n'
        "@media (prefers-color-scheme:dark){\n:root{"
        # paper was set in light only: dark restates the standard dark value, since the
        # standard dark block comes first and this light block would otherwise win
        f"\n  --paper:{design.dark('paper')};\n  --accent:#7fb2f5;\n}}}}\n"
    )
    assert out.startswith(":root{") and design.ROOT_CSS.count("@media") == 1


def test_a_dark_only_theme_has_no_light_block_and_a_light_only_theme_restores_dark():
    dark_only = theme.parse(_file(dark={"accent": "#7fb2f5"})).css()
    assert dark_only.startswith("@media (prefers-color-scheme:dark){")
    assert dark_only.count("--accent") == 1
    light_only = theme.parse(_file(light={"line": "#dddddd"})).css()
    assert f"--line:{design.dark('line')};" in light_only.split("@media", 1)[1]


def test_bar_ink_and_their_derived_names():
    css = theme.parse(_file(light={"bar": "#0a5cc2", "ink": "#101010"})).css()
    light, dark = css.split("@media", 1)
    assert "--bar:#0a5cc2;" in light and "--bar-soft:rgba(10,92,194,0.14);" in light
    assert "--ink:#101010;" in light and "--rule:#101010;" in light
    assert "--bar:#069c97;" in dark and "--bar-soft:rgba(6,156,151,.18);" in dark
    assert f"--ink:{design.dark('ink')};" in dark and "--rule:#e9eae4;" in dark
    # a fixed alpha wins over the colour's own for the derived tint
    assert (
        "--bar-soft:rgba(95,168,255,0.18);"
        in theme.parse(_file(dark={"bar": "rgba(95,168,255,.9)"})).css()
    )


def test_a_theme_never_emits_a_locked_name():
    t = theme.parse(
        _file(
            light={k: theme.standard(k, 0) for k in theme.COLOUR_KEYS},
            fonts={"sans": "serif"},
        )
    )
    css = t.css()
    for v in design.VALUES:
        if v.kind == design.LOCKED and v.name not in (
            "sans-system",
            "sans-short",
            "mono-short",
        ):
            assert f"--{v.name}:" not in css


def test_override_nests_and_restores():
    a, b = theme.parse(OK), theme.parse(_file(light={"line": "#dddddd"}))
    with theme.override(a):
        assert theme.active() is a
        with theme.override(b):
            assert theme.active() is b and theme.css() != ""
        assert theme.active() is a
    assert theme.active() is None


def test_the_theme_file_setting_is_read_once_per_path(tmp_path):
    path = tmp_path / "t.toml"
    path.write_bytes(_file(light={"line": "#dddddd"}))
    theme.reset()
    try:
        with settings.override(theme_file=str(path)):
            first = theme.active()
            assert first is not None and first is theme.active()
            path.write_bytes(_file(light={"line": "#cccccc"}))
            assert theme.active() is first  # loaded once
            theme.reset()
            assert theme.active() is not first
            assert "#cccccc" in theme.css()
        assert theme.css() == ""
    finally:
        theme.reset()


def test_a_reset_picks_up_a_new_file_and_the_setting_is_read_without_current(tmp_path):
    one, two = tmp_path / "one.toml", tmp_path / "two.toml"
    one.write_bytes(_file(light={"line": "#dddddd"}))
    two.write_bytes(_file(light={"line": "#cccccc"}))
    theme.reset()
    try:
        with settings.override(theme_file=str(one)):
            assert settings.theme_file() == str(one)
            first = theme.active()
            assert "#dddddd" in theme.css()
            assert theme.active() is first
            one.write_bytes(_file(light={"line": "#bbbbbb"}))
            assert theme.active() is first  # held until a reset
            theme.reset()
            assert "#bbbbbb" in theme.css()
            with settings.override(theme_file=str(two)):  # another path: read again
                assert "#cccccc" in theme.css()
            with settings.override(theme_file=""):
                assert theme.active() is None
        assert settings.theme_file() == ""
    finally:
        theme.reset()


def test_active_does_not_build_settings_each_call(tmp_path, monkeypatch):
    path = tmp_path / "t.toml"
    path.write_bytes(_file(light={"line": "#dddddd"}))
    theme.reset()
    try:
        with settings.override(theme_file=str(path)):
            theme.active()
            monkeypatch.setattr(
                settings, "current", lambda: pytest.fail("Settings built")
            )
            assert theme.active() is not None
            with theme.override(None):
                assert theme.active() is None
    finally:
        theme.reset()


def test_load_and_parse_raise_with_every_problem(tmp_path):
    path = tmp_path / "t.toml"
    path.write_bytes(_file(light={"acent": "#fff", "ink": "red"}))
    with pytest.raises(theme.ThemeError) as exc:
        theme.load(str(path))
    assert len(exc.value.problems) == 2
    with pytest.raises(theme.ThemeError):
        theme.parse(b"not toml = =")
    assert theme.load.__module__ == "ream.theme"


# --- settings -----------------------------------------------------------------------


def test_the_setting_is_unset_by_default_and_read_under_either_name(
    tmp_path, monkeypatch
):
    assert settings.current().theme_file == ""
    assert settings.current().problems() == []
    path = tmp_path / "t.toml"
    path.write_bytes(OK.encode())
    for name in ("REAM_THEME_FILE", "ARTIFACTS_THEME_FILE"):
        monkeypatch.setenv(name, str(path))
        assert settings.current().theme_file == str(path)
        monkeypatch.delenv(name)
    monkeypatch.setenv("REAM_THEME_FILE", str(path))
    monkeypatch.setenv("ARTIFACTS_THEME_FILE", str(tmp_path / "other.toml"))
    with pytest.raises(envnames.EnvConflict, match="THEME_FILE"):
        settings.current()


def test_a_good_theme_file_is_no_problem(tmp_path):
    path = tmp_path / "t.toml"
    path.write_bytes(_file(light={"accent": "#0a5cc2"}))
    with settings.override(theme_file=str(path)):
        assert settings.current().problems() == []
        assert settings.validate_for_serve().theme_file == str(path)


def test_a_bad_theme_file_stops_start_up_naming_each_problem(tmp_path):
    path = tmp_path / "t.toml"
    path.write_bytes(_file(light={"acent": "#fff", "ink": "#cccccc"}))
    with settings.override(theme_file=str(path)):
        problems = settings.current().problems()
        assert (
            problems[0]
            == "REAM_THEME_FILE: [light] 'acent' is not a theme key; nearest: accent"
        )
        assert len(problems) == 3 and all(
            p.startswith("REAM_THEME_FILE: ") for p in problems
        )
        with pytest.raises(SystemExit) as exc:
            settings.validate_for_serve()
    assert "REAM_THEME_FILE: " in str(exc.value) and str(path) not in str(exc.value)


def test_an_unreadable_theme_file_stops_start_up(tmp_path):
    with settings.override(theme_file=str(tmp_path / "missing.toml")):
        assert settings.current().problems() == [
            "REAM_THEME_FILE: cannot be read (FileNotFoundError)"
        ]
    with settings.override(theme_file=str(tmp_path)):  # a directory
        assert "cannot be read" in settings.current().problems()[0]


# --- artifacts-admin theme-check ----------------------------------------------------


def test_theme_check_prints_a_contrast_table_and_exits_clean(tmp_path, capsys):
    path = tmp_path / "t.toml"
    path.write_bytes(_file(light={"accent": "#0a5cc2"}))
    admin.main(["theme-check", str(path)])
    out, err = capsys.readouterr()
    lines = out.splitlines()
    assert lines[0] == "theme acme: ok" and err == ""
    assert lines[1] == "scheme\ttext\tsurface\tratio\tfloor"
    assert len(lines) == 2 + 2 * len(theme.CHECKS)
    assert re.fullmatch(r"light\tink\tpaper\t\d+\.\d\d\t4\.5", lines[2])


def test_theme_check_prints_every_problem_and_exits_1(tmp_path, capsys):
    path = tmp_path / "t.toml"
    path.write_bytes(_file(light={"acent": "#fff", "ink": "#cccccc"}))
    with pytest.raises(SystemExit) as exc:
        admin.main(["theme-check", str(path)])
    assert exc.value.code == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert len(err.splitlines()) == 3 and "nearest: accent" in err


def test_theme_check_on_a_missing_file_exits_1(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        admin.main(["theme-check", str(tmp_path / "nope.toml")])
    assert exc.value.code == 1
    assert "cannot be read (FileNotFoundError)" in capsys.readouterr().err


def test_theme_check_needs_no_database_driver():
    import subprocess
    import sys

    code = (
        "import sys; sys.modules['psycopg'] = None; "
        "from ream import admin; admin.main(['theme-check', sys.argv[1]])"
    )
    import tempfile

    with tempfile.NamedTemporaryFile("wb", suffix=".toml") as handle:
        handle.write(OK.encode())
        handle.flush()
        run = subprocess.run(  # noqa: S603 -- our own interpreter and a fixed script
            [sys.executable, "-I", "-c", code, handle.name],
            capture_output=True,
            text=True,
            check=False,
        )
    assert run.returncode == 0, run.stderr
    assert run.stdout.startswith("theme acme: ok")
