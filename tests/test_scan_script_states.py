"""Where a script ends (`scan._script_end`) against html5lib's tokenizer, which follows the
WHATWG script data states: every string of up to seven of the tokens that change them."""

import itertools

import pytest

from ream import scan

html5lib = pytest.importorskip("html5lib")

_TOKENS = ["<", "!", "-", ">", "/", "script", " "]
_PREFIX = "<script>"


def _tokenizer_end(content: str) -> int:
    """The offset in `content` of the `</script` that ends the script, by html5lib's tokenizer
    with its state set as the tree builder sets it after a `<script>` start tag, or the length
    of `content` when none does."""
    from html5lib import _tokenizer
    from html5lib.constants import tokenTypes

    tokenizer = _tokenizer.HTMLTokenizer(_PREFIX + content)
    tokens = iter(tokenizer)
    first = next(tokens)
    assert first["type"] == tokenTypes["StartTag"] and first["name"] == "script"
    tokenizer.state = tokenizer.scriptDataState
    length = 0
    for token in tokens:
        kind = token["type"]
        if kind in (tokenTypes["Characters"], tokenTypes["SpaceCharacters"]):
            length += len(token["data"])
        elif kind == tokenTypes["EndTag"]:
            return length
    return length


def _ours(content: str) -> int:
    page = _PREFIX + content
    return scan._script_end(page, len(_PREFIX)) - len(_PREFIX)


@pytest.mark.parametrize(
    "content, end",
    [
        ("a</script>b", 1),
        ("<!--</script>x", 4),  # the end tag ends an escaped script
        ("<!--<script></script></script>x", 21),
        ("<!-->a</script>", 6),  # `<!-->` does not escape
        ("<!--->a</script>", 7),
        ("<!--<script><!--></script>", 17),  # `<!-->` ends the double escape (p6)
        ("<!--<script></script>-->a</script>", 25),
        ("<!--<script1></script>a", 13),  # `<script1` is no double escape start
        ("no end", 6),
    ],
)
def test_script_end_cases(content, end):
    assert _ours(content) == end
    assert _tokenizer_end(content) == end


def test_matches_html5lib_exhaustively():
    """Every string of up to seven tokens: the same end as the tokenizer's."""
    wrong = []
    for length in range(8):
        for combo in itertools.product(_TOKENS, repeat=length):
            content = "".join(combo)
            if _ours(content) != _tokenizer_end(content):
                wrong.append(content)
                if len(wrong) > 5:
                    break
        if len(wrong) > 5:
            break
    assert not wrong, wrong


def test_a_long_dash_run_takes_linear_time():
    """Round 4 review, finding 1: `-{2,}>` tried every dash of a run to its end (quadratic, one
    C call, no clock). A run ten times longer must take about ten times as long, not a hundred."""
    import time

    def cost(n):
        page = "<script>" + "-" * n
        best = 9.0
        for _ in range(3):
            t = time.thread_time()
            scan._script_end(page, 8)
            best = min(best, time.thread_time() - t)
        return best

    small, big = cost(20_000), cost(200_000)
    assert big < 0.5, big  # quadratic: about 50 s
    assert big < max(small, 0.002) * 40, (small, big)
