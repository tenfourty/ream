"""Theming, slice 5 (docs/agent/specs/2026-12-08-theming-design.md): an install's own mark.
The SVG is inlined into every gallery page and served as the tab icon, so the reader is an
allowlist; the corpus below is every way found to make a drawing do more than draw."""

import hashlib

import pytest
from fastapi.testclient import TestClient

from ream import admin, keys, logo, marksvg, settings, store, theme
from ream.app import create_app, create_gallery_app

NS = 'xmlns="http://www.w3.org/2000/svg"'
GOOD = (
    f'<svg {NS} viewBox="0 0 64 64" width="64" height="64">\n'
    "  <!-- a comment is dropped -->\n"
    '  <g fill="none" stroke-width="2">\n'
    '    <path class="mark-i" d="M4 4 L60 4 L60 60 Z"/>\n'
    '    <circle class="mark-l" cx="32" cy="32" r="10" stroke="#0a5cc2"/>\n'
    "  </g>\n"
    "</svg>\n"
)
SMALL = f'<svg {NS} viewBox="0 0 16 16"><rect x="2" y="2" width="12" height="12" class="mark-i"/></svg>'
OK = 'schema = 1\nname = "acme"\n'
GALLERY_HOST = "artifacts.tenfourty.site"
GOLDEN = {
    "css": "9746f1c90e2a4ce0f2ab085727c01e5e6ede39386e66a2f9812260039aea6af6",
    "icon": "c28b9fcfed02af70d123c0b02661516496b0fb3b6106d969c5a4ad78b96d8349",
    "large": "7bb5ddee84744c6b2051d6e5a128207aa26189a0bd386f0e190abcde0c258c44",
    "small": "1416acfe4dbd15bc3732bf86e6f65d237174888843aae923d0a8f751a937f33b",
}


def _svg(inner: str = "", root: str = 'viewBox="0 0 64 64"', ns: str = NS) -> bytes:
    return f"<svg {ns} {root}>{inner}</svg>".encode()


def _problems(data: bytes) -> list[str]:
    found, problems = marksvg.check(data)
    assert (found is None) == bool(problems)
    return problems


def _theme_dir(tmp_path, mark: str = 'file = "mark.svg"\n', **files: bytes):
    """A theme file with a `[mark]` table, and the drawings beside it."""
    for name, data in {"mark.svg": GOOD.encode(), **files}.items():
        (tmp_path / name).write_bytes(data)
    path = tmp_path / "theme.toml"
    path.write_text(f"{OK}[mark]\n{mark}", encoding="utf-8")
    return path


# --- the validator: what is kept ---------------------------------------------------


def test_a_good_drawing_is_rebuilt_from_the_tree_never_the_bytes():
    found, problems = marksvg.check(GOOD.encode())
    assert problems == [] and found is not None
    assert found.viewbox == "0 0 64 64"
    assert found.attrs == ""  # the root's width and height are the gallery's to set
    assert found.body == (
        '<g fill="none" stroke-width="2">'
        '<path class="mark-i" d="M4 4 L60 4 L60 60 Z"/>'
        '<circle class="mark-l" cx="32" cy="32" r="10" stroke="#0a5cc2"/></g>'
    )
    assert "comment" not in found.body and "\n" not in found.body


def test_the_root_keeps_its_paint_and_a_byte_order_mark_is_fine():
    found, problems = marksvg.check(
        b"\xef\xbb\xbf" + _svg('<path d="M0 0L1 1"/>', 'viewBox="0,0,8,8" fill="none"')
    )
    assert problems == [] and found is not None
    assert found.viewbox == "0 0 8 8" and found.attrs == ' fill="none"'


def test_every_allowed_element_and_attribute_is_accepted():
    inner = (
        '<g transform="translate(1 2) rotate(3)">'
        '<path d="M0 0h1v1z" fill="rgb(1,2,3)" stroke="currentColor"/>'
        '<rect x="1" y="1" width="2" height="2" rx="1" ry="1"/>'
        '<ellipse cx="1" cy="1" rx="1" ry="2"/><line x1="0"/>'
        "</g>"
    )
    # `line` has x1 and friends in SVG, which are not on the list: it is refused for them.
    assert any("x1" in p for p in _problems(_svg(inner)))
    inner = inner.replace('<line x1="0"/>', '<line x="0" y="0"/>')
    inner += '<polyline points="0,0 1,1"/><polygon points="0,0 1,1 2,0" stroke-linecap="round" stroke-linejoin="round"/>'
    assert _problems(_svg(inner)) == []


# --- the validator: the injection corpus ---------------------------------------------

MARKER = "pwnedmarker"
CORPUS = {
    "script": _svg(f"<script>alert('{MARKER}')</script>"),
    "script in g": _svg(f"<g><script>{MARKER}</script></g>"),
    "onload": _svg(f'<path d="M0 0" onload="{MARKER}()"/>'),
    "onload on the root": _svg("", f'viewBox="0 0 8 8" onload="{MARKER}()"'),
    "onclick": _svg(f'<g onclick="{MARKER}"/>'),
    "foreignObject": _svg(f"<foreignObject><div>{MARKER}</div></foreignObject>"),
    "use href": _svg(f'<use href="#{MARKER}"/>'),
    "use xlink": _svg(
        f'<use xlink:href="http://example.com/{MARKER}.svg#a"/>',
        ns=f'{NS} xmlns:xlink="http://www.w3.org/1999/xlink"',
    ),
    "xlink href on a path": _svg(
        f'<path d="M0 0" xlink:href="{MARKER}"/>',
        ns=f'{NS} xmlns:xlink="http://www.w3.org/1999/xlink"',
    ),
    "href on a path": _svg(f'<path d="M0 0" href="{MARKER}"/>'),
    "image": _svg(f'<image href="https://example.com/{MARKER}.png"/>'),
    "style attribute": _svg(f'<path d="M0 0" style="fill:red;{MARKER}:1"/>'),
    "style element": _svg(f"<style>.a{{{MARKER}:url(x)}}</style>"),
    "url in fill": _svg(f'<path d="M0 0" fill="url(#{MARKER})"/>'),
    "url in stroke, upper case": _svg(f'<path d="M0 0" stroke="URL(#{MARKER})"/>'),
    "url with space": _svg(f'<path d="M0 0" fill="url (#{MARKER})"/>'),
    "url by character reference": _svg(f'<path d="M0 0" fill="&#117;rl(#{MARKER})"/>'),
    "url by css escape": _svg(f'<path d="M0 0" fill="\\75rl(#{MARKER})"/>'),
    "url in transform": _svg(f'<g transform="url({MARKER})"/>'),
    "var()": _svg(f'<path d="M0 0" fill="var(--{MARKER})"/>'),
    "image-set()": _svg(f'<path d="M0 0" fill="image-set({MARKER})"/>'),
    "a value that closes the attribute": _svg(f'<path d="M0 0" fill=\'a"{MARKER}\'/>'),
    "a value with a tag": _svg(f'<path d="M0 0" fill="&lt;script&gt;{MARKER}"/>'),
    "doctype": b'<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://example.com/'
    + MARKER.encode()
    + b'.dtd">'
    + _svg(),
    "doctype, lower case": b"<!doctype svg>" + _svg(),
    "entity": f'<!DOCTYPE svg [<!ENTITY {MARKER} "x">]>'.encode() + _svg("<g>&x;</g>"),
    "external entity": b'<!DOCTYPE svg [<!ENTITY a SYSTEM "file:///etc/passwd">]>'
    + _svg("<g/>"),
    "processing instruction": b'<?xml-stylesheet href="https://example.com/a.css"?>'
    + _svg(),
    "processing instruction inside": _svg(f"<g><?{MARKER} x?></g>"),
    "unknown element": _svg(f"<{MARKER}/>"),
    "element in another namespace": _svg(
        f'<{MARKER} xmlns="http://www.w3.org/1999/xhtml"/>'
    ),
    "html in the svg": _svg('<a href="x"><path d="M0 0"/></a>'),
    "text": _svg(f"<g>{MARKER}</g>"),
    "cdata": _svg(f"<g><![CDATA[{MARKER}]]></g>"),
    "title": _svg(f"<title>{MARKER}</title>"),
    "unknown attribute": _svg(f'<path d="M0 0" {MARKER}="1"/>'),
    "id": _svg('<path d="M0 0" id="x"/>'),
    "bad class": _svg(f'<path d="M0 0" class="{MARKER}"/>'),
    "a good class beside a bad one": _svg(f'<path d="M0 0" class="mark-i {MARKER}"/>'),
    "empty class": _svg('<path d="M0 0" class=""/>'),
    "path data with a letter it may not have": _svg(f'<path d="M0 0 {MARKER}"/>'),
    "points with a letter": _svg(f'<polyline points="0,0 {MARKER}"/>'),
    "viewBox on a g": _svg(
        f'<g viewBox="&lt;/svg&gt;&lt;script&gt;{MARKER}()&lt;/script&gt; url(x) &quot;"/>'
    ),
    "viewBox on a path": _svg('<path viewBox="url(http://example.com/x)" d="M0 0"/>'),
    "viewBox on a harmless g": _svg('<g viewBox="0 0 8 8"/>'),
    "class with both": _svg('<path d="M0 0" class="mark-i mark-l"/>'),
    "class with a no-break space": _svg('<path d="M0 0" class="mark-i\u00a0mark-l"/>'),
    "class with a vertical tab": _svg('<path d="M0 0" class="mark-i\x0bmark-l"/>'),
    "class on the root": _svg(root='viewBox="0 0 8 8" class="mark-i"'),
    "transform on the root": _svg(root='viewBox="0 0 8 8" transform="scale(2)"'),
    "x on the root": _svg(root='viewBox="0 0 8 8" x="2"'),
    "nested svg": _svg(f'<svg {NS} viewBox="0 0 1 1"/>'),
    "no namespace": b'<svg viewBox="0 0 8 8"><path d="M0 0"/></svg>',
    "wrong namespace": _svg(ns='xmlns="http://www.w3.org/1999/xhtml"'),
    "not svg at the root": b'<html xmlns="http://www.w3.org/2000/svg"><g/></html>',
    "no viewBox": _svg(root=""),
    "viewBox of zero size": _svg(root='viewBox="0 0 0 0"'),
    "viewBox that is not numbers": _svg(root=f'viewBox="0 0 {MARKER} 8"'),
    "not well-formed": b"<svg " + NS.encode() + b' viewBox="0 0 8 8"><g></svg>',
    "not xml": MARKER.encode(),
    "empty": b"",
    "not UTF-8": b"\xff\xfe<\x00s\x00v\x00g\x00",
    "oversize": _svg("<g/>" * 5000),
    "oversize by one": b"<svg "
    + NS.encode()
    + b' viewBox="0 0 8 8">'
    + b" " * 16384
    + b"</svg>",
    "too many elements": _svg("<g/>" * 401),
    "too deep": _svg("<g>" * 30 + "</g>" * 30),
}


# A plain element or attribute name is named in the problem, as a theme's own keys are.
NAMED = {"unknown element", "element in another namespace", "unknown attribute"}


@pytest.mark.parametrize("name", CORPUS)
def test_the_corpus_is_refused_and_no_problem_quotes_the_file(name):
    problems = _problems(CORPUS[name])
    assert problems, name
    for problem in problems:
        assert name in NAMED or MARKER not in problem, problem
        assert "<" not in problem and "example.com" not in problem
        assert "etc/passwd" not in problem and "&" not in problem


def test_every_problem_is_listed_together():
    problems = _problems(
        _svg(
            '<script/><path d="M0 0" onload="x" fill="url(#a)" class="no"/>'
            '<use href="#a"/><image/>'
        )
    )
    assert len(problems) == 6, problems


def test_a_lone_class_may_have_ascii_space_around_it():
    found, problems = marksvg.check(_svg('<path d="M0 0" class=" mark-l\n"/>'))
    assert problems == [] and found is not None
    assert found.body == '<path d="M0 0" class="mark-l"/>'


def test_the_root_ignores_only_its_width_and_height():
    found, problems = marksvg.check(_svg("", 'viewBox="0 0 8 8" width="5" height="5"'))
    assert problems == [] and found is not None and found.attrs == ""
    problems = _problems(_svg("", 'viewBox="0 0 8 8" transform="x" class="mark-i"'))
    assert problems == [
        "attribute transform on the root svg is not allowed",
        "attribute class on the root svg is not allowed",
    ]


def test_the_size_cap_is_16_kib_to_the_byte():
    head = _svg('<path d="M0 0"/>')
    exact = head.replace(b"</svg>", b" " * (marksvg.MAX_BYTES - len(head)) + b"</svg>")
    assert len(exact) == marksvg.MAX_BYTES and _problems(exact) == []
    over = exact.replace(b"</svg>", b" </svg>")
    assert _problems(over) == ["is larger than 16 KiB"]


def test_what_is_emitted_holds_nothing_outside_the_allowlist():
    import re
    from xml.etree import ElementTree

    everything = (
        '<g transform="translate(1 2) rotate(3)" fill="rgb(1,2,3)" class="mark-i">'
        '<path d="M0 0h1v1z" fill="none" stroke="#0a5cc2" stroke-width="2"'
        ' stroke-linecap="round" stroke-linejoin="round"/>'
        '<rect x="1" y="1" width="2" height="2" rx="1" ry="1" class="mark-l"/>'
        '<ellipse cx="1" cy="1" rx="1" ry="2"/><circle cx="1" cy="1" r="1"/>'
        '<line x="0" y="0"/><polyline points="0,0 1,1"/><polygon points="0,0 1,1 2,0"/>'
        "</g>"
    )
    for source in (GOOD.encode(), _svg(everything)):
        found, problems = marksvg.check(source)
        assert problems == [] and found is not None
        tree = ElementTree.fromstring(f"<svg>{found.body}</svg>")  # noqa: S314
        for element in tree.iter():
            assert element.tag == "svg" or element.tag in marksvg.ELEMENTS
            assert set(element.attrib) <= marksvg.ATTRIBUTES - {"viewBox"}
            assert (element.text or "").strip() == ""
            for name, value in element.attrib.items():
                assert not re.search(
                    r"url|[<>&\"'\\]|javascript|var\(", value, re.IGNORECASE
                ), (
                    name,
                    value,
                )
                assert name != "class" or value in marksvg.CLASSES
    assert (
        'viewBox="0 0 64 64"' == f'viewBox="{marksvg.check(GOOD.encode())[0].viewbox}"'
    )


# --- the theme file's [mark] table --------------------------------------------------


def test_a_mark_is_read_from_beside_the_theme_file(tmp_path):
    path = _theme_dir(
        tmp_path,
        'file = "mark.svg"\nsmall = "small.svg"\n',
        **{"small.svg": SMALL.encode()},
    )
    found = theme.load(str(path))
    assert found.mark is not None
    assert found.mark.large.viewbox == "0 0 64 64"
    assert found.mark.small is not None and found.mark.small.viewbox == "0 0 16 16"
    assert theme.check_file(str(path))[1] == []


def test_the_small_drawing_is_optional(tmp_path):
    found = theme.load(str(_theme_dir(tmp_path)))
    assert found.mark is not None and found.mark.small is None


def test_a_mark_in_a_subdirectory_is_found(tmp_path):
    (tmp_path / "art").mkdir()
    (tmp_path / "art" / "m.svg").write_bytes(GOOD.encode())
    path = _theme_dir(tmp_path, 'file = "art/m.svg"\n')
    assert theme.load(str(path)).mark is not None


@pytest.mark.parametrize(
    ("mark", "needle"),
    [
        ('small = "small.svg"\n', "[mark] file: is required"),
        ('file = "mark.svg"\nsmal = "small.svg"\n', "nearest: small"),
        ('file = "mark.svg"\nsize = 3\n', "'size' is not a theme key"),
        ('file = "nope.svg"\n', "[mark] file: cannot be read (FileNotFoundError)"),
        ('file = "sub"\n', "[mark] file: is not a file"),
        ('file = "/etc/hostname"\n', "relative to the theme file"),
        ('file = "../mark.svg"\n', "relative to the theme file"),
        ('file = "a/../mark.svg"\n', "relative to the theme file"),
        ('file = "a//mark.svg"\n', "relative to the theme file"),
        ('file = "\\\\mark.svg"\n', "relative to the theme file"),
        ('file = ""\n', "relative to the theme file"),
        ("file = 5\n", "relative to the theme file"),
        ('file = "mark.svg"\nsmall = ""\n', "[mark] small: must be a file name"),
        (
            'file = "mark.svg"\nsmall = "bad.svg"\n',
            "[mark] small: element 'script' is not allowed",
        ),
        ('file = "bad.svg"\n', "[mark] file: element 'script' is not allowed"),
    ],
)
def test_a_bad_mark_is_refused_with_the_other_problems(tmp_path, mark, needle):
    (tmp_path / "sub").mkdir()
    path = _theme_dir(tmp_path, mark, **{"bad.svg": _svg("<script/>")})
    path.write_text(path.read_text() + '[light]\nacent = "#fff"\n', encoding="utf-8")
    found, problems = theme.check_file(str(path))
    assert found is None
    assert any(needle in p for p in problems), problems
    assert any("nearest: accent" in p for p in problems), (
        "the other refusals are listed too"
    )
    with pytest.raises(theme.ThemeError) as raised:
        theme.load(str(path))
    assert raised.value.problems == problems


def test_a_symbolic_link_that_resolves_inside_the_directory_is_followed(tmp_path):
    path = _theme_dir(tmp_path, 'file = "link.svg"\n')
    (tmp_path / "link.svg").symlink_to(tmp_path / "mark.svg")
    assert theme.check_file(str(path))[1] == []
    assert theme.load(str(path)).mark is not None


def test_a_configmap_shaped_mount_is_accepted(tmp_path):
    # ..2026_x/ holds the files, ..data -> ..2026_x, and each name -> ..data/<name>
    (tmp_path / "..2026_12_08").mkdir()
    (tmp_path / "..2026_12_08" / "mark.svg").write_bytes(GOOD.encode())
    (tmp_path / "..2026_12_08" / "small.svg").write_bytes(SMALL.encode())
    (tmp_path / "..data").symlink_to("..2026_12_08", target_is_directory=True)
    (tmp_path / "mark.svg").symlink_to("..data/mark.svg")
    (tmp_path / "small.svg").symlink_to("..data/small.svg")
    path = tmp_path / "theme.toml"
    path.write_text(
        f'{OK}[mark]\nfile = "mark.svg"\nsmall = "small.svg"\n', encoding="utf-8"
    )
    found = theme.load(str(path))
    assert found.mark is not None and found.mark.small is not None


def test_a_symbolic_link_to_a_file_outside_the_directory_is_refused(tmp_path):
    outside = tmp_path / "outside.svg"
    outside.write_bytes(GOOD.encode())
    home = tmp_path / "home"
    home.mkdir()
    (home / "link.svg").symlink_to(outside)
    (home / "theme.toml").write_text(
        f'{OK}[mark]\nfile = "link.svg"\n', encoding="utf-8"
    )
    assert theme.check_file(str(home / "theme.toml"))[1] == [
        "[mark] file: resolves to a place outside the theme file's directory"
    ]


def test_a_link_loop_is_refused(tmp_path):
    path = _theme_dir(tmp_path, 'file = "a.svg"\n')
    (tmp_path / "a.svg").symlink_to("b.svg")
    (tmp_path / "b.svg").symlink_to("a.svg")
    problems = theme.check_file(str(path))[1]
    assert len(problems) == 1 and problems[0].startswith("[mark] file: ")


def test_a_symbolic_link_to_a_directory_that_leaves_the_theme_directory_is_refused(
    tmp_path,
):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "m.svg").write_bytes(GOOD.encode())
    home = tmp_path / "home"
    home.mkdir()
    (home / "art").symlink_to(outside, target_is_directory=True)
    (home / "theme.toml").write_text(
        f'{OK}[mark]\nfile = "art/m.svg"\n', encoding="utf-8"
    )
    assert theme.check_file(str(home / "theme.toml"))[1] == [
        "[mark] file: resolves to a place outside the theme file's directory"
    ]


def test_a_symbolic_link_to_a_directory_that_stays_inside_is_fine(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "m.svg").write_bytes(GOOD.encode())
    (tmp_path / "art").symlink_to(tmp_path / "real", target_is_directory=True)
    path = _theme_dir(tmp_path, 'file = "art/m.svg"\n')
    assert theme.check_file(str(path))[1] == []


def test_a_pipe_is_refused_without_blocking(tmp_path):
    import os

    path = _theme_dir(tmp_path, 'file = "pipe.svg"\n')
    os.mkfifo(tmp_path / "pipe.svg")
    assert theme.check_file(str(path))[1] == ["[mark] file: is not a file"]


def test_the_mark_table_must_be_a_table(tmp_path):
    path = tmp_path / "t.toml"
    path.write_text(f"{OK}mark = 5\n", encoding="utf-8")
    assert theme.check_file(str(path))[1] == ["[mark] must be a table"]


def test_a_mark_needs_a_file_to_be_read_from():
    found, problems = theme.check(f'{OK}[mark]\nfile = "m.svg"\n'.encode())
    assert found is None
    assert problems == [
        "[mark] file: can only be read when the theme comes from a file"
    ]


def test_a_drawing_over_the_cap_is_refused_before_it_is_parsed(tmp_path):
    path = _theme_dir(tmp_path, 'file = "big.svg"\n', **{"big.svg": b"<" * 40000})
    assert theme.check_file(str(path))[1] == ["[mark] file: is larger than 16 KiB"]


def test_a_bad_mark_stops_start_up_like_any_bad_theme(tmp_path):
    path = _theme_dir(tmp_path, 'file = "nope.svg"\n')
    with settings.override(theme_file=str(path)):
        found = settings.current().problems()
    assert any(p.startswith("REAM_THEME_FILE: [mark] file:") for p in found), found


def test_theme_check_names_a_bad_mark_and_exits_1(tmp_path, capsys):
    path = _theme_dir(
        tmp_path, 'file = "bad.svg"\n', **{"bad.svg": _svg("<use href='#a'/>")}
    )
    with pytest.raises(SystemExit) as exc:
        admin.main(["theme-check", str(path)])
    assert exc.value.code == 1
    assert "[mark] file: element 'use' is not allowed" in capsys.readouterr().err


# --- logo: functions of the theme in force -----------------------------------------


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def test_with_no_theme_the_mark_is_byte_identical_to_before():
    with theme.override(None):
        got = {
            "css": logo.css(),
            "icon": logo.icon(),
            "large": logo.large(),
            "small": logo.small(),
        }
    assert {name: _hash(text) for name, text in got.items()} == GOLDEN


def test_a_theme_without_a_mark_leaves_the_mark_alone():
    with theme.override(theme.parse(OK + '[light]\naccent = "#0a5cc2"\n')):
        assert _hash(logo.large()) == GOLDEN["large"]
        assert _hash(logo.icon()) == GOLDEN["icon"]


def test_the_mark_colours_of_a_theme_reach_the_icon():
    themed = theme.parse(
        OK + '[light]\nmark-ink = "#112233"\n[dark]\nmark-lift = "#aabbcc"\n'
    )
    with theme.override(themed):
        light, dark = logo.css().split("@media (prefers-color-scheme:dark)", 1)
    assert "fill:#112233" in light and "stroke:#0f6f63" in light
    assert "stroke:#aabbcc" in dark and "fill:#e9eae4" in dark


def test_a_custom_mark_replaces_the_bar_mark_and_the_icon(tmp_path):
    active = theme.load(str(_theme_dir(tmp_path)))
    with theme.override(active):
        large, small, icon = logo.large(), logo.small(), logo.icon()
    body = active.mark.large.body
    assert (
        large
        == f'<svg class="mark mark-lg" viewBox="0 0 64 64" aria-hidden="true">{body}</svg>'
    )
    assert small == large.replace(
        "mark-lg", "mark-sm"
    )  # no small drawing: the large one
    assert icon.startswith(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    )
    assert icon.endswith(f"</style>{body}</svg>")
    assert "rooted" not in large and "M4 4 L60 4" in large


def test_a_small_drawing_serves_the_small_sizes_and_the_icon(tmp_path):
    active = theme.load(
        str(
            _theme_dir(
                tmp_path,
                'file = "mark.svg"\nsmall = "s.svg"\n',
                **{"s.svg": SMALL.encode()},
            )
        )
    )
    with theme.override(active):
        assert "M4 4 L60 4" in logo.large() and "<rect" not in logo.large()
        assert "<rect" in logo.small() and 'viewBox="0 0 16 16"' in logo.small()
        assert "<rect" in logo.icon() and 'viewBox="0 0 16 16"' in logo.icon()


def test_the_root_paint_rides_on_the_bar_svg(tmp_path):
    svg = _svg('<path d="M0 0L9 9"/>', 'viewBox="0 0 9 9" fill="none" stroke="#000"')
    active = theme.load(str(_theme_dir(tmp_path, **{"mark.svg": svg})))
    with theme.override(active):
        assert logo.large().startswith(
            '<svg class="mark mark-lg" viewBox="0 0 9 9" fill="none" stroke="#000" aria-hidden="true">'
        )


# --- the gallery, the favicon and the agents' twin -----------------------------------


@pytest.fixture()
def client(db) -> TestClient:
    return TestClient(create_app(db), follow_redirects=False)


@pytest.fixture()
def mark_theme(tmp_path):
    return theme.load(str(_theme_dir(tmp_path)))


def _icon(client, **headers):
    return client.get("/favicon.svg", headers={"host": GALLERY_HOST, **headers})


def test_the_favicon_carries_a_content_hash_etag_and_answers_304(client):
    with theme.override(None):
        first = _icon(client)
        tag = first.headers["etag"]
        assert first.status_code == 200
        assert tag == f'"{hashlib.sha256(first.content).hexdigest()[:32]}"'
        assert first.headers["cache-control"] == "private, max-age=86400"
        again = _icon(client, **{"If-None-Match": tag})
        assert again.status_code == 304 and again.content == b""
        assert again.headers["etag"] == tag
        assert again.headers["cache-control"] == "private, max-age=86400"
        assert "default-src 'none'" in again.headers["content-security-policy"]
        assert _icon(client, **{"If-None-Match": f'W/{tag}, "x"'}).status_code == 304
        assert _icon(client, **{"If-None-Match": "*"}).status_code == 304
        assert _icon(client, **{"If-None-Match": '"stale"'}).status_code == 200


def test_the_favicon_serves_the_themed_icon_and_its_etag_follows_it(client, mark_theme):
    with theme.override(None):
        standard = _icon(client)
    with theme.override(mark_theme):
        themed = _icon(client, **{"If-None-Match": standard.headers["etag"]})
        assert themed.status_code == 200
        assert themed.headers["etag"] != standard.headers["etag"]
        assert themed.text == logo.icon() and "M4 4 L60 4" in themed.text
        assert themed.headers["content-type"].startswith("image/svg+xml")
        assert (
            _icon(client, **{"If-None-Match": themed.headers["etag"]}).status_code
            == 304
        )


def test_the_gallery_bar_shows_the_custom_mark(db, mark_theme):
    published = store.publish(
        db, "ops-seat", "Board", "<!doctype html><title>x</title><p>x</p>"
    )
    gallery = TestClient(create_gallery_app(db))
    with theme.override(mark_theme):
        wall = gallery.get("/").text
        page = gallery.get(f"/a/{published.id}").text
    assert 'class="mark mark-lg" viewBox="0 0 64 64"' in wall and "M4 4 L60 4" in wall
    assert 'class="mark mark-sm" viewBox="0 0 64 64"' in page and "M4 4 L60 4" in page
    with theme.override(None):
        assert "M4 4 L60 4" not in gallery.get("/").text


def test_the_theme_answer_says_whether_a_mark_is_set_and_never_sends_it(db, mark_theme):
    keys_client = TestClient(create_gallery_app(db), base_url="https://testserver")
    token, _ = keys.mint(db, agent="ops-seat")
    head = {"Authorization": f"Bearer {token}"}
    with theme.override(None):
        plain = keys_client.get("/api/v1/theme", headers=head)
    with theme.override(mark_theme):
        marked = keys_client.get("/api/v1/theme", headers=head)
    assert plain.json()["mark"] is False and marked.json()["mark"] is True
    assert plain.headers["etag"] != marked.headers["etag"]
    assert "M4 4" not in marked.text and "svg" not in marked.text.replace("svg_", "")


def test_a_changed_drawing_changes_the_theme_etag(tmp_path):
    first = theme.load(str(_theme_dir(tmp_path)))
    other = theme.load(
        str(
            _theme_dir(
                tmp_path, **{"mark.svg": GOOD.replace("L60 4", "L50 4").encode()}
            )
        )
    )
    with theme.override(first):
        a = theme.describe()["etag"]
    with theme.override(other):
        b = theme.describe()["etag"]
    assert a != b


def test_the_mcp_tool_answers_the_same_payload(mark_theme):
    from ream import mcp_tools

    with theme.override(mark_theme):
        assert mcp_tools._get_theme(None, {}) == theme.describe()
        assert mcp_tools._get_theme(None, {})["mark"] is True
