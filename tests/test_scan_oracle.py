"""The differential oracle: whatever text html5lib puts in a page's DOM, the scan finds or refuses.

The text is read as a browser's page text is: every element's text and tail in DOM order,
joined across elements with nothing between them, `title`, `textarea`, `select`, `script` and
`style` text included (what a person copies from the page or a script reads out of it), and each
attribute value apart. Pages are seeded, built from tags that change how a page tokenizes and
fake keys split across elements. Known limit, left out of the pieces: text a script or a stylesheet assembles. (Foster parenting, a
`table` moving text, is read: `tests/test_scan_exact.py`, runcove-0cn27.285.)"""

import random

import pytest

from ream import scan, scanslots

html5lib = pytest.importorskip("html5lib")

AWS = "AKIA" + "IOSFODNN7EXAMPLE"
H1, H2 = "-----BEGIN RSA ", "PRIVATE KEY-----"
HEADER = {"private_key_header", "rsa_private_key_header"}

_TAGS = [
    "<b>", "</b>", "<i>", "</i>", "<p>", "</p>", "<div>", "</div>", "<span>", "</span>",
    "<title>", "</title>", "<textarea>", "</textarea>", "<select>", "</select>",
    "<option>", "<script>", "</script>", "<style>", "</style>", "<xmp>", "</xmp>",
    "<noscript>", "</noscript>", "<svg>", "</svg>", "<math>", "</math>", "<g>",
    "<foreignObject>", "</foreignObject>", "<![CDATA[", "]]>", "<!--", "-->",
    "<template>", "</template>", "<a title=\"", "\">", "<iframe>", "</iframe>",
    "<plaintext>", "<br>", "<em>", "<font color=x>", "<details>", "<dialog>",
]  # fmt: skip
_BITS = [H1, H2, "AKIA", "IOSFODNN7EXAMPLE", "x", " ", "\n", "&shy;", "<", ">"]


def _dom_text(page: str) -> tuple[str, list[str]]:
    """The page text of html5lib's tree (stock html5lib) and its attribute values."""
    root = html5lib.HTMLParser(namespaceHTMLElements=False).parse(page)
    text: list[str] = []
    values: list[str] = []

    def walk(node) -> None:
        if isinstance(node.tag, str):
            text.append(node.text or "")
            values.extend(node.attrib.values())
            for child in node:
                walk(child)
        text.append(node.tail or "")

    for child in root:
        walk(child) if isinstance(child.tag, str) else text.append(child.tail or "")
    return "".join(text), values


def _outcome(page: str) -> set[str] | None:
    """The shapes the scan finds, or None where it refuses (`ScanBusy`, `ScanTooComplex`)."""
    try:
        return {f.shape for f in scan._scan(page, None)}
    except (scanslots.ScanBusy, scan.ScanTimeout):
        return None


def _split(rnd: random.Random, key: str) -> str:
    """`key` with random tags and bits between some of its characters."""
    out = []
    for ch in key:
        out.append(ch)
        if rnd.random() < 0.15:
            out.append(rnd.choice(_TAGS))
    return "".join(out)


def _pages(seed: int, count: int):
    rnd = random.Random(seed)
    for _ in range(count):
        parts = []
        for _ in range(rnd.randint(1, 8)):
            kind = rnd.random()
            if kind < 0.3:
                parts.append(_split(rnd, AWS))
            elif kind < 0.5:
                parts.append(_split(rnd, H1 + H2))
            elif kind < 0.8:
                parts.append(rnd.choice(_TAGS))
            else:
                parts.append(rnd.choice(_BITS))
        yield "".join(parts)


def test_every_html5lib_text_match_is_found():
    missed, checked = [], 0
    for page in _pages(2761, 1500):
        text, values = _dom_text(page)
        shown = [text, *values]
        want_aws = any(AWS in s for s in shown)
        want_header = any(H1 + H2 in s for s in shown)
        if not (want_aws or want_header):
            continue
        checked += 1
        found = _outcome(page)
        if found is None:
            continue  # refused: acceptable
        if (
            want_aws
            and "aws_access_key_id" not in found
            or want_header
            and not HEADER <= found
        ):
            missed.append(page)
    assert checked > 100, checked  # the generator does produce matches to check
    assert not missed, (len(missed), missed[:5])


@pytest.mark.parametrize(
    "page",
    [
        "AKIA<title>IOSFODN</title>N7EXAMPLE",
        "AKIA<textarea>IOSF</textarea>ODNN7EXAMPLE",
        "AKIA<select><option>IOSFODNN</option></select>7EXAMPLE",
        "AKIA<b>IOS</b><i>FODNN7</i>EXAMPLE",
        "<script>AKIA</script><style>IOSFODNN7EXAMPLE</style>",
        "<svg><title>AKIA</title></svg>IOSFODNN7EXAMPLE",
    ],
)
def test_text_split_across_elements_is_found_by_the_oracle_and_the_scan(page):
    text, _ = _dom_text(page)
    assert AWS in text
    found = _outcome(page)
    assert found is None or "aws_access_key_id" in found
