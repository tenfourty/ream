"""The closed placeholder-word list, `url_query_secret` as an assignment shape and the whole
placeholder private-key block (runcove-5t3oj.139, slices 2-4): what an honest page documenting a
secret's shape may write, and the rows that must still refuse. Every row goes through `scan.scan`."""

import base64
import os

import pytest

from ream import scan

WORDS = ["value", "string", "removed", "hidden", "masked", "omitted", "...", "…"]
KEY = "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC2dE4fG6hI8jK0l"
# one line that makes each shape fire; `{v}` is the value
TEMPLATES = {
    "password_assignment": "password={v}",
    "token_assignment": "token={v}",
    "secret_assignment": "secret={v}",
    "private_key_field": "PrivateKey = {v}",
    "url_inline_credentials": "http://user:{v}@host/",
    "url_query_secret": "http://h/p?key={v}",
}
HEADER = "-----BEGIN RSA " + "PRIVATE KEY-----"
FOOTER = "-----END RSA " + "PRIVATE KEY-----"


def shapes(body):
    return {f.shape for f in scan.scan(f"<p>{body}</p>")}


def block_shapes(body):
    return {f.shape for f in scan.scan(f"<pre>{body}</pre>")}


# --- slice 2: the closed word list -------------------------------------------------------


@pytest.mark.parametrize(
    "word", WORDS + [w.upper() for w in WORDS] + ["Value", "MaSkEd"]
)
@pytest.mark.parametrize("shape", sorted(TEMPLATES))
def test_a_listed_word_alone_is_a_placeholder_value(shape, word):
    assert shapes(TEMPLATES[shape].format(v=word)) == set()


@pytest.mark.parametrize("word", WORDS)
@pytest.mark.parametrize("shape", ["password_assignment", "token_assignment"])
def test_a_listed_word_in_quotes_or_backticks_is_still_the_whole_value(shape, word):
    for wrapped in (f'"{word}"', f"'{word}'", f"`{word}`"):
        assert shapes(TEMPLATES[shape].format(v=wrapped)) == set()


@pytest.mark.parametrize(
    "value",
    [
        "ghp_abc…",
        "sk-live-...",
        "value2",
        "valuex",
        "xvalue",
        "my-value",
        "value-",
        "value_",
        "value.",
        "values",
        "mask",
        "masked1",
        "hidden-key",
        "ghp_aB3dE5gH7jK9mN1pQ3sT5vW7yZ9...",  # a real-looking key then `...`, no space
        KEY + "...",
        KEY + "…",
        "....",
        "..",
        "`value",
        "value`",
        "maſked",  # long s: Unicode folding would read it as `s`
        "hıdden",  # dotless i
        "hİdden",  # dotted capital I
        "vаlue",  # Cyrillic a
        "ｖalue",  # fullwidth v
        "ｖａｌｕｅ",  # fullwidth word
    ],
)
def test_a_longer_or_look_alike_value_is_never_the_word(value):
    found = shapes(f"password={value}")
    assert "password_assignment" in found, value


def test_the_word_list_is_ascii_case_folded_only():
    import re

    assert scan._PLACEHOLDER_WORD.flags & re.ASCII
    assert scan._PLACEHOLDER_WORD.flags & re.IGNORECASE
    for look_alike in ("maſked", "hıdden", "vаlue", "ｖalue"):
        assert scan._PLACEHOLDER_WORD.fullmatch(look_alike) is None
    assert scan._PLACEHOLDER_WORD.fullmatch("MASKED") is not None


@pytest.mark.parametrize("shape", sorted(scan._ASSIGNMENT_SHAPES & set(TEMPLATES)))
def test_a_key_after_a_listed_word_on_the_same_line_is_refused(shape):
    line = TEMPLATES[shape].format(v="masked")
    assert shape in shapes(line + "," + KEY)
    assert shape in shapes(line + " " + KEY)


def test_an_unquoted_wrapper_word_still_needs_nothing_after_it():
    assert shapes("password=&lt;value&gt;") == set()
    assert "password_assignment" in shapes("password=&lt;value&gt;" + KEY)
    assert "password_assignment" in shapes("password=value" + KEY)


# --- slice 3: url_query_secret is an assignment shape --------------------------------------


def test_url_query_secret_is_an_assignment_shape():
    assert "url_query_secret" in scan._ASSIGNMENT_SHAPES
    assert "url_query_secret" in scan.EXCUSE_HINTS
    assert "url_query_secret" not in scan.NO_EXCUSE_SHAPES


@pytest.mark.parametrize(
    "form",
    ["&lt;your-token&gt;", "${TOKEN}", "{{TOKEN}}", "xxxx", "REDACTED", "changeme"],
)
def test_the_old_placeholder_forms_excuse_a_query_value_too(form):
    assert shapes(f"https://h/p?token={form}") == set()


@pytest.mark.parametrize("real", ["hunter2", KEY, "FAKETOKEN123"])
def test_a_real_value_in_a_query_is_still_refused(real):
    assert "url_query_secret" in shapes(f"https://h/p?token={real}")
    assert "url_query_secret" in shapes(f"https://h/p?key={real}")


def test_the_second_parameter_is_read_on_its_own():
    found = scan.scan("<p>https://h/p?token=VALUE&key=hunter2</p>")
    assert [f.shape for f in found if f.shape == "url_query_secret"] == [
        "url_query_secret"
    ]
    assert "url_query_secret" in shapes("https://h/p?token=VALUE&amp;key=hunter2")
    assert "url_query_secret" in shapes("https://h/p?api_key=VALUE&secret=hunter2")
    assert shapes("https://h/p?token=VALUE&amp;key=VALUE") == set()
    assert shapes("https://h/p?token=VALUE&key=VALUE&password=...") == set()


def test_a_key_after_a_query_placeholder_on_its_line_is_refused():
    assert "url_query_secret" in shapes(f"https://h/p?token=VALUE {KEY}")
    assert "url_query_secret" in shapes(f"https://h/p?token=VALUE&other={KEY}")


# --- slice 4: a placeholder private-key block ---------------------------------------------


def block(body, header=HEADER, footer=FOOTER):
    return f"{header}\n{body}\n{footer}"


@pytest.mark.parametrize("word", WORDS + [w.upper() for w in WORDS])
def test_a_block_whose_only_content_is_a_listed_word_is_excused(word):
    assert block_shapes(block(word)) == set()


@pytest.mark.parametrize(
    "label",
    [
        "RSA PRIVATE KEY",
        "EC PRIVATE KEY",
        "OPENSSH PRIVATE KEY",
        "PRIVATE KEY",
        "ENCRYPTED PRIVATE KEY",
        "PGP PRIVATE KEY BLOCK",
    ],
)
def test_each_private_key_header_shape_is_excused_as_a_whole_block(label):
    text = f"-----BEGIN {label}-----\n...\n-----END {label}-----"
    assert block_shapes(text) == set()
    assert block_shapes(text.replace("...", "")) != set()  # an empty body is not a word
    assert block_shapes(text.replace("...", "value\nvalue")) != set()


@pytest.mark.parametrize("wrapped", ["&lt;value&gt;", '"value"', "'value'", "`value`"])
def test_a_wrapped_word_is_the_word(wrapped):
    assert block_shapes(block(wrapped)) == set()


def test_blank_lines_and_spaces_around_the_word_are_cut_off():
    assert block_shapes(f"{HEADER}\n\n  value  \n\n{FOOTER}") == set()
    assert block_shapes(f"{HEADER} value {FOOTER}") == set()
    assert block_shapes(f"{HEADER}{FOOTER}") != set()


def test_a_real_first_line_then_a_placeholder_is_refused():
    line = base64.b64encode(os.urandom(48)).decode()
    assert block_shapes(block(f"{line}\nvalue")) != set()
    assert block_shapes(block(f"value\n{line}")) != set()
    assert block_shapes(block(line)) != set()


@pytest.mark.parametrize(
    "body",
    [
        "Proc-Type: 4,ENCRYPTED\nvalue",
        "DEK-Info: AES-128-CBC,0123456789ABCDEF0123456789ABCDEF\nvalue",
        "value value",
        "value\nvalue",
        "value\nstring",
        "value x",
        "value2",
        "valuevalue",
        "my-value",
        "ghp_abc…",
        "<value>",  # an unescaped tag: the text view deletes it and the body is empty
        "<span>value</span>",
        "value<br>",
        "<!-- a -->value",
        "",
        "\n\n",
        "a\nb\nvalue\nd\ne",  # more than three lines
        "xxxxxxxx",  # the other placeholder forms are not words of the list
        "redacted",
        "changeme",
    ],
)
def test_any_other_body_is_refused(body):
    assert block_shapes(block(body)) != set(), body


def test_a_footer_with_another_label_is_refused():
    other = "-----END EC " + "PRIVATE KEY-----"
    assert block_shapes(block("value", footer=other)) != set()
    lower = "-----END rsa " + "private key-----"
    assert block_shapes(block("value", footer=lower)) != set()
    spaced = "-----END RSA  " + "PRIVATE KEY-----"
    assert block_shapes(block("value", footer=spaced)) != set()
    trailing = FOOTER + "-"
    assert block_shapes(block("value", footer=trailing)) != set()
    assert block_shapes(f"{HEADER}\nvalue\n") != set()  # no footer at all
    assert block_shapes(f"{HEADER}\nvalue") != set()


def test_a_footer_beyond_the_window_is_refused():
    assert block_shapes(f"{HEADER}\nvalue\n{'a ' * 100}\n{FOOTER}") != set()
    assert block_shapes(f"{HEADER}\nvalue\n\n\n\n\n{FOOTER}") != set()


def test_a_second_begin_inside_the_block_is_refused():
    assert block_shapes(f"{HEADER}\n{HEADER}\nvalue\n{FOOTER}") != set()
    assert block_shapes(f"{HEADER}\nvalue\n{HEADER}\n{FOOTER}") != set()
    inner = "-----BEGIN EC " + "PRIVATE KEY-----"
    assert block_shapes(f"{HEADER}\n{inner}\nvalue\n{FOOTER}") != set()


@pytest.mark.parametrize("dash", ["‐", "‑", "‒", "–", "—", "−", "－"])
def test_a_look_alike_dash_in_the_header_or_footer_is_refused(dash):
    four = "----" + dash
    assert block_shapes(block("value", header=four + HEADER[5:])) != set()
    assert block_shapes(block("value", footer=FOOTER[:-1] + dash)) != set()
    assert block_shapes(block("value", header=dash + HEADER)) != set()
    assert block_shapes(block("value", footer=FOOTER[:5] + dash + FOOTER[6:])) != set()


@pytest.mark.parametrize("length", [55, 58, 60])
def test_a_look_alike_dash_after_a_longest_label_is_refused(length):
    # security, 7 Dec: the dash check must reach the trailing hyphens of a label of up to
    # `_BLOCK_LABEL_MAX` characters (BEGIN, a space, the label and five hyphens).
    label = "X" * (length - 12) + " PRIVATE KEY"
    assert len(label) == length <= scan._BLOCK_LABEL_MAX
    head, foot = f"-----BEGIN {label}", f"-----END {label}"
    # the label is accepted with ASCII hyphens, so the refusals below are the dashes'
    assert block_shapes(f"{head}-----\nvalue\n{foot}-----") == set()
    assert block_shapes(f"{head}" + "\u2014" * 5 + f"\nvalue\n{foot}-----") != set()
    assert block_shapes(f"{head}-----\nvalue\n{foot}" + "\u2014" * 5) != set()


def test_a_dash_as_a_character_reference_is_refused():
    for ref in ("&#8212;", "&#x2013;", "&mdash;", "&minus;", "&hyphen;", "&#45;"):
        assert block_shapes(block("value", header=ref + HEADER[1:])) != set(), ref
        assert block_shapes(block("value", footer=FOOTER[:-1] + ref)) != set(), ref


def test_the_wrong_number_of_ascii_hyphens_is_refused():
    assert block_shapes(block("value", header="-" + HEADER)) != set()
    assert block_shapes(block("value", header=HEADER[1:])) != set()
    assert block_shapes(block("value", footer="-" + FOOTER)) != set()
    assert block_shapes(block("value", footer=FOOTER[:-1])) != set()


def test_a_placeholder_block_then_a_real_block_is_refused_for_the_real_one():
    line = base64.b64encode(os.urandom(48)).decode()
    body = block("value") + "\n" + block(line)
    assert block_shapes(body) != set()
    found = scan.scan(f"<pre>{body}</pre>")
    assert {f.line for f in found} == {4}  # only the real block's header line
    assert block_shapes(block(line) + "\n" + block("value")) != set()
    other = "-----BEGIN EC " + "PRIVATE KEY-----"
    assert block_shapes(block("value") + "\n" + other) != set()


def test_a_page_may_hold_several_placeholder_blocks():
    body = "\n".join(block(word) for word in ("value", "...", "masked"))
    assert block_shapes(body) == set()


def test_a_placeholder_block_does_not_excuse_a_value_on_the_page():
    assert "password_assignment" in shapes(f"{block('value')}\npassword=hunter2")


def test_every_view_must_agree():
    # the text view deletes the tag and reads the word; the raw view reads the tag as the body
    assert block_shapes(block("<b>value</b>")) != set()
    # the raw view reads an escaped word; the text view decodes it: both are the word
    assert block_shapes(block("&lt;value&gt;")) == set()
    # a comment in the header's label: the raw view has no header, the text view joins it into the
    # block a reader sees, which is the placeholder block
    split = "-----BEGIN RSA <!-- x -->PRIVATE KEY-----"
    assert block_shapes(f"{split}\nvalue\n{FOOTER}") == set()
    assert block_shapes(f"{split}\nMIIE\n{FOOTER}") != set()


def test_the_attribute_value_of_a_tag_is_read_as_a_block_too():
    attr = f'<input value="{HEADER}&#10;value&#10;{FOOTER}">'
    assert (
        scan.scan(attr) != []
    )  # the character references are `&`: refused as a possible dash
    plain = f'<input value="{HEADER}\nvalue\n{FOOTER}">'
    assert scan.scan(plain) == []


def test_a_flood_of_headers_is_refused_and_bounded():
    flood = ("-----BEGIN RSA " + "PRIVATE KEY-----\nvalue\n" + FOOTER + "\n") * 2100
    assert (
        scan.scan(f"<pre>{flood}</pre>") != []
    )  # past the marker cap: nothing is excused
    open_blocks = (HEADER + "\n") * 5000
    assert scan.scan(f"<pre>{open_blocks}</pre>") != []


def test_age_and_other_headers_are_never_excused():
    assert "age_encrypted_header" in block_shapes(
        "-----BEGIN AGE "
        + "ENCRYPTED FILE-----\nvalue\n-----END AGE ENCRYPTED FILE-----"
    )


# --- the classification -------------------------------------------------------------------


def test_every_shape_is_excusable_by_a_value_by_a_block_or_never():
    names = {name for name, _ in scan.SHAPES}
    by_value = set(scan.EXCUSE_HINTS) - scan._BLOCK_SHAPES
    assert scan._BLOCK_SHAPES <= set(scan.EXCUSE_HINTS)
    assert scan._ASSIGNMENT_SHAPES <= by_value
    assert not by_value & scan._BLOCK_SHAPES
    assert not set(scan.EXCUSE_HINTS) & scan.NO_EXCUSE_SHAPES
    assert names == set(scan.EXCUSE_HINTS) | scan.NO_EXCUSE_SHAPES
    assert scan._BLOCK_SHAPES <= names


def test_the_hint_says_what_is_excused():
    for word in (
        "value",
        "string",
        "removed",
        "hidden",
        "masked",
        "omitted",
        "...",
        "…",
    ):
        assert word in scan.EXCUSE_HINTS["password_assignment"]
        assert word in scan.EXCUSE_HINTS["rsa_private_key_header"]
    assert "same label" in scan.EXCUSE_HINTS["pgp_private_key_header"]
    assert "Unicode dash" in scan.EXCUSE_HINTS["private_key_header"]
    assert "?token=VALUE" in scan.EXCUSE_HINTS["url_query_secret"]
