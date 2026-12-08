import random
import re
import sys
import time

import pytest

from ream import scan, store

FAKE_AWS = "AKIA" + "IOSFODNN7EXAMPLE"
FAKE_PRIVATE_KEY = "-----BEGIN OPENSSH PRIVATE KEY-----"
# the bech32 alphabet written out twice, 58 characters of it: a fake age identity body
_AGE_BODY = ("QPZRY9X8GF2TVDW0S3JN54KHCE6MUA7L" * 2)[:58]


def test_clean_body_has_no_findings():
    assert scan.scan("<!doctype html><title>Board</title><p>42 issues open</p>") == []


def test_aws_key_shape_is_found_with_its_line():
    findings = scan.scan(f"line one\nconst k = '{FAKE_AWS}'\n")
    assert findings and findings[0].line == 2


def test_private_key_header_is_found():
    assert scan.scan(FAKE_PRIVATE_KEY) != []


def test_shapes_file_still_carries_the_shapes_we_rely_on():
    names = {name for name, _ in scan.SHAPES}
    assert {"aws_access_key_id", "private_key_header"} <= names


def test_a_finding_never_carries_the_matched_text():
    # Finding is a frozen dataclass of exactly (shape, line) -- there is no
    # field a caller could accidentally log or return that holds the secret
    # itself. This is a structural guarantee, checked here so it stays true.
    field_names = set(scan.Finding.__dataclass_fields__.keys())
    assert field_names == {"shape", "line"}
    findings = scan.scan(f"const k = '{FAKE_AWS}'")
    assert findings
    for finding in findings:
        assert FAKE_AWS not in repr(finding)


# --- fail-closed: a malformed shapes source never loads with reduced or
# empty coverage; it refuses to load at all. ---------------------------------


def test_a_shapes_line_missing_its_tab_fails_closed_instead_of_matching_everything():
    with pytest.raises(scan.ShapesError):
        scan.parse_shapes("this_line_has_no_tab_or_pattern")


def test_a_shapes_line_with_an_uncompilable_pattern_fails_closed():
    with pytest.raises(scan.ShapesError):
        scan.parse_shapes("bad_shape\t(unbalanced[")


def test_an_empty_shapes_source_fails_closed_instead_of_scanning_nothing():
    # Zero shapes is indistinguishable, from the outside, from "nothing here
    # ever matches" -- exactly what a caller relying on scan() to gate a
    # publish must never see silently.
    with pytest.raises(scan.ShapesError):
        scan.parse_shapes("# just a comment\n\n")


def test_a_pattern_matching_the_empty_string_is_rejected():
    with pytest.raises(scan.ShapesError):
        scan.parse_shapes("wide\t.*")


def test_duplicate_shape_names_are_rejected():
    with pytest.raises(scan.ShapesError):
        scan.parse_shapes("dup\tfoo\ndup\tbar\n")


def test_a_shapes_pattern_using_a_whole_body_anchor_is_rejected():
    with pytest.raises(scan.ShapesError):
        scan.parse_shapes("bad_anchor\t\\Asecret=")


def test_a_well_formed_shapes_source_parses_without_raising():
    shapes = scan.parse_shapes("# comment\n\nsecret_assignment\tsecret=\n")
    assert [name for name, _ in shapes] == ["secret_assignment"]


@pytest.mark.parametrize(
    "pattern",
    [
        "(?i:[a-z]+_token=)",  # a class
        "(?i:token|secret)=",  # an alternation
        "(?i:pass(word)?=)",  # a group and a quantifier
        "(?i:api_?key)",  # a quantifier
        "(?i:token.)",  # any character
        "(?i:\\S+=)",  # an escape that lowercases to its opposite (\S -> \s)
        "(?i:\\x41KIA)",  # an escape that names an uppercase letter
    ],
)
def test_a_case_insensitive_group_that_is_not_a_plain_literal_is_rejected(pattern):
    # scan() searches a (?i:...) shape case-sensitively, with the group's text
    # lowercased, over an ASCII-lowercased copy of the view. That is only
    # the same search when the group is plain literal text: lowercasing
    # `\S` gives `\s`, and `\x41` never matches a lowercased body. Such a
    # shape would load and then quietly match the wrong thing.
    with pytest.raises(scan.ShapesError):
        scan.parse_shapes(f"unsafe_fold\t{pattern}\n")


@pytest.mark.parametrize(
    "pattern",
    [
        "(?i:X-Api-Key:)",
        "(?i:client_secret=)",
        "(?i:api\\.key=)",
        "(?i:bearer)\\s+[A-Za-z0-9]{16,}",
    ],
)
def test_a_case_insensitive_group_of_plain_literal_text_still_loads(pattern):
    assert [name for name, _ in scan.parse_shapes(f"safe_fold\t{pattern}\n")] == [
        "safe_fold"
    ]


@pytest.mark.parametrize(
    "pattern",
    [
        "(?i:api_key=)AKIA",  # an uppercase literal outside the group
        "(?i:token=)[A-Z0-9]{20}",  # an uppercase-only class outside the group
        "(?i:token=)\\x41",  # an escape that names an uppercase letter
        "(?i:token=)[^A-Z]",  # negated, naming A-Z without a-z
        "(?i:token=)[A-Za-f]",  # a counterpart, but only for A-F: G-Z would never match
        "(?i:token=)[^a-z]+",  # negated, a-z without A-Z: `A` matches, its lowercase does not
        "(?i:token=)?\\d{6}",  # a quantifier after a group (bare-text folding broke it)
    ],
)
def test_a_shape_the_lowercased_search_would_narrow_is_rejected(pattern):
    # A (?i:...) shape is searched, in full, over a lowercased copy of the
    # body, with each group folded to its lowercased text. Anything that
    # search would stop matching -- an uppercase letter (the copy has none),
    # or a quantifier after a group -- is refused at load.
    with pytest.raises(scan.ShapesError):
        scan.parse_shapes(f"narrowed\t{pattern}\n")


@pytest.mark.parametrize(
    "pattern",
    [
        "(?i:token=)\\S+",  # case-neutral escapes are not letters
        "(?i:token=)[A-Za-z0-9]{20}",  # a class admitting both cases
        "(?i:token=)[^A-Za-z]",  # negated too
        "(?i:key=)[0-9A-Fa-f]{32}",  # hex: each uppercase letter has its counterpart
        "(?i:token=)[A-Fa-z]",  # the counterpart present, and wider
        "(?i:token=)(?P<Value>[a-z]+)",  # a group name is syntax, not matched text
    ],
)
def test_a_pattern_that_matches_the_same_once_lowered_still_loads(pattern):
    assert [name for name, _ in scan.parse_shapes(f"same_lowered\t{pattern}\n")] == [
        "same_lowered"
    ]


@pytest.mark.parametrize(
    "pattern",
    [
        # Fix round 5: the eight shapes the round-4 review got past the guard.
        # Each loaded, its original pattern matched a body, and scan() found
        # nothing on that body.
        "(?i:contraseña)=\\S+",  # non-ASCII: `.lower()` folds ñ, the lowered copy keeps Ñ
        "(?i:İd)=\\S+",  # non-ASCII: İ lowercases to two code points
        "x(?i:a\\))?=\\S+",  # a quantifier after a group whose body holds `\)`
        "pw(?i:\\(old\\))?=\\S+",  # the same
        "(?x)x(?i:tok) ?=\\S+",  # verbose: a space before the quantifier
        "x(?i:tok)(?#c)?=\\S+",  # a comment before the quantifier
        "secret[(?i:=)]\\S+",  # a `(?i:` inside a character class
        "(?:\\(?i:\\)x)=\\S+",  # a `(?i:` after an escaped paren
    ],
)
def test_every_guard_bypass_the_round_4_review_built_is_refused(pattern):
    with pytest.raises(scan.ShapesError):
        scan.parse_shapes(f"bypass\t{pattern}\n")


@pytest.mark.parametrize(
    "pattern",
    [
        "(?i:token=)ñ",  # non-ASCII outside the group: Ñ in the body never lowers to it
        "(?i:token=)\\S+(?-x:a)",  # any inline flag set naming x
        "(?ix:a)(?i:token=)",  # the same, combined with i
        "\\\\(?i:token=)",  # a `(?i:` straight after a backslash, even an escaped one
        "(?i:token=)\\(?P<Abc>",  # not a group name: `\(` is a literal paren, P and A are text
        "(?i:token=)[\\(?P<A>]",  # nor inside a class
    ],
)
def test_the_rest_of_the_pattern_is_read_as_re_reads_it_not_textually(pattern):
    with pytest.raises(scan.ShapesError):
        scan.parse_shapes(f"textual\t{pattern}\n")


@pytest.mark.parametrize(
    ("pattern", "body"),
    [
        # Folded to bare text, `{1,` and `2` and `}` became the quantifier
        # `{1,2}`; folded into a non-capturing group they stay literal text.
        ("x{1,(?i:2)}y=", "x{1,2}y=hunter2fake"),
        ("x{(?i:2)}y=", "x{2}y=hunter2fake"),
        # A non-ASCII letter in the body is left alone by the lowering, so a
        # negated class still matches it: `.lower()` would turn the Kelvin
        # sign into an ASCII `k` that `[^A-Za-z]` refuses.
        ("(?i:token=)[^A-Za-z]", "TOKEN=\u212a"),
        ("(?i:token=)[^A-Za-z]", "token=\u0130"),
    ],
)
def test_the_fast_path_finds_what_the_original_pattern_finds(
    monkeypatch, pattern, body
):
    shapes = scan.parse_shapes(f"probe\t{pattern}\n")
    [(_, compiled)] = shapes
    assert compiled.search(body)
    monkeypatch.setattr(scan, "SHAPES", shapes)
    assert [f.shape for f in scan.scan(body)] == ["probe"]


@pytest.mark.parametrize(
    "pattern",
    [
        "(?i:password=)(?!changeme)\\S+",  # `Changeme...` is excluded once lowered, not before
        "(?i:password=)(?<!x)\\S+",
        "(?i:token=)(?!(?:abc|def))\\w+",
    ],
)
def test_a_negative_lookaround_in_a_case_insensitive_shape_is_rejected(pattern):
    # A negative lookaround says what must NOT be there, so text it misses
    # on the original body but matches on the lowercased copy takes a real
    # match away: `(?!changeme)` lets `PASSWORD=Changeme2026!Xq9fake`
    # through on the original and excludes it once lowered.
    with pytest.raises(scan.ShapesError):
        scan.parse_shapes(f"lookaround\t{pattern}\n")


def test_a_positive_lookaround_in_a_case_insensitive_shape_still_loads():
    pattern = "(?i:token=)(?=[a-z0-9]{8})\\S+"
    assert [name for name, _ in scan.parse_shapes(f"lookahead\t{pattern}\n")] == [
        "lookahead"
    ]


def test_the_packaged_shapes_file_passes_every_load_time_guard():
    text = (scan.resources.files("ream") / "secret_shapes.txt").read_text(
        encoding="utf-8"
    )
    assert [name for name, _ in scan.parse_shapes(text)] == [
        name for name, _ in scan.SHAPES
    ]
    assert (
        len(scan.SHAPES) == 33
    )  # +2 spaced and fullwidth token, secret and password forms (runcove-0cn27.308); +1 bare-colon password (runcove-0cn27.309); +1 age identity (runcove-0cn27.279); +2 key-field shapes (runcove-0cn27.277); +1 Slack token, 24 Sep 2026


# --- performance: each view is scanned once per shape, not once per line
# per shape, and results are bounded regardless of match density. ----------


def test_a_megabyte_of_newlines_scans_in_under_two_seconds():
    body = "\n" * 1_000_000
    start = time.perf_counter()
    scan.scan(body)
    # Generous for the same reason as the dense-body case below: a wall clock
    # on a shared runner measures the runner.
    assert time.perf_counter() - start < 10.0


def test_a_dense_single_line_body_gives_a_small_bounded_result_quickly():
    # Before bounding, one Finding per MATCH (not per line) meant a 1 MB
    # single-line body dense with hits produced on the order of 200k
    # Finding objects in about a second -- Task 5's 422 echoes every shape
    # name, so that became several MB of response body for one publish.
    body = "?token=1&password=1&secret=1" * 40_000  # ~1.1 MB, one line
    start = time.perf_counter()
    findings = scan.scan(body)
    elapsed = time.perf_counter() - start
    # THE COUNT is the regression, and it is asserted on the next line. The
    # clock is only a smoke check against a catastrophic blow-up, so it is
    # generous on purpose: at 1.0s this failed on a box at load average 12.6
    # while passing in 0.35s idle, which makes it a test of how busy the
    # machine is. That matters more than it sounds — a shared CI runner is
    # busiest exactly when someone is pushing a fix, so a tight wall clock
    # blocks the deploy at the worst possible moment and blames the code.
    assert elapsed < 10.0, f"took {elapsed:.2f}s — not merely slow, something blew up"
    assert 0 < len(findings) <= scan._MAX_FINDINGS_TOTAL
    # A single-line body: de-duplication to (shape, line) must have
    # collapsed tens of thousands of matches per shape down to one each.
    assert all(f.line == 1 for f in findings)


def test_a_match_repeated_on_many_distinct_lines_is_capped_per_shape():
    body = "token=fakevalue1234567890\n" * 100_000
    start = time.perf_counter()
    findings = scan.scan(body)
    elapsed = time.perf_counter() - start
    # The CAP below is the regression. Generous clock: see the dense-body test.
    assert elapsed < 10.0, f"took {elapsed:.2f}s — something blew up"
    token_findings = [f for f in findings if f.shape == "token_assignment"]
    assert 0 < len(token_findings) <= scan._MAX_LINES_PER_SHAPE


# --- every shape gets a positive fake it must catch and a near-miss it must
# not. --------------------------------------------------------------------

SHAPE_FIXTURES: dict[str, tuple[str, str]] = {
    "authorization_header": (
        "Authorization: Bearer FAKETOKEN123",
        "Authorization required for this page",
    ),
    "bearer_token": (
        "Bearer FAKETOKEN1234567890AB",
        "the bearer of this token must present it",
    ),
    "password_assignment": ("password=FAKEPASS123", "passwordless login is enabled"),
    "passwd_assignment": ("passwd=fakepw123", "passwdgen is a tool name"),
    "pass_assignment": ("pass=fakepw123", "password=fake123"),
    "password_colon_value": (
        "pass" + "word: FAKEPASS123",
        "Pass" + "word: required",
    ),
    "credential_field_value": (
        "tok" + "en = Xk9fakeNotReal1",
        "tok" + "en = None",
    ),
    "credential_fullwidth_equals": (
        "tok" + "en ＝ Xk9fakeNotReal1",
        "tok" + "en ＝ None",
    ),
    "api_key_literal": ("api_key=FAKEKEY123", "our api key rotation policy"),
    "apikey_literal": ("apikey=FAKEKEY123", "the API key rotation policy"),
    "token_assignment": ("token=FAKETOKEN123", "tokenize the input string"),
    "secret_assignment": ("secret=FAKESECRET123", "secretary meeting notes"),
    "x_auth_token_header": (
        "X-Auth-Token: FAKEVALUE123",
        "X Auth Token missing entirely",
    ),
    "age_encrypted_header": (
        "-----BEGIN AGE ENCRYPTED FILE-----\nFAKE\n-----END AGE ENCRYPTED FILE-----",
        "beginning age-encrypted formats are old news",
    ),
    "pgp_private_key_header": (
        "-----BEGIN PGP PRIVATE KEY BLOCK-----\nFAKE\n-----END PGP PRIVATE KEY BLOCK-----",
        "begin pgp private conversation",
    ),
    "openssh_private_key_header": (
        FAKE_PRIVATE_KEY,
        "openssh private key rotation guide",
    ),
    "rsa_private_key_header": (
        "-----BEGIN RSA PRIVATE KEY-----\nFAKE\n-----END RSA PRIVATE KEY-----",
        "rsa private key rotation guide",
    ),
    "ec_private_key_header": (
        "-----BEGIN EC PRIVATE KEY-----\nFAKE\n-----END EC PRIVATE KEY-----",
        "ec private key rotation guide",
    ),
    "private_key_field": (
        "PrivateKey = FAKEBASE64KEYDATA",
        "PrivateKeystore uses AES-256",
    ),
    "preshared_key_field": (
        "PresharedKey = FAKEBASE64KEYDATA",
        "PresharedKeys rotate weekly",
    ),
    "key_field_fullwidth_equals": (
        "PrivateKey \uff1d FAKEBASE64KEYDATA",
        "PrivateKeystore \uff1d is a name",
    ),
    "key_field_secret": (
        "PrivateKey: AbCdEfGhIjKlMnOpQrStUvWxYz0123456789AbCdEfG=",
        "the private key is stored in the vault",
    ),
    "credential_set_literal": (
        "the credential-set fake-creds-01 was rotated",
        "credentials are set nightly by the job",
    ),
    "url_query_secret": (
        "https://example.test/page?token=FAKETOKEN123&other=1",
        "https://example.test/page?key=",
    ),
    "url_inline_credentials": (
        "redis://user:FAKEPASSWORD123@cache.internal:6379/0",
        "https://example.test/path",
    ),
    "aws_access_key_id": (FAKE_AWS, "AKIA" + "SHORT"),
    "mailgun_sending_key": (
        "MAILGUN_SENDING_KEY: 0123456789abcdef0123456789abcdef-01234567-89abcdef",
        "request id 123e4567-e89b-12d3-a456-426614174000",
    ),
    "mailgun_private_key": (
        "api key-0123456789abcdef0123456789abcdef",
        "the monkey-business report",
    ),
    "slack_token": (
        "const slack = 'xoxb-111111111111-FAKEFAKEFAKEFAKE';",
        "the xoxb- prefix on its own",
    ),
    "mcp_access_token": (
        "const t = 'rmo_FAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKE';",
        "rmo_ alone, too short to be a token",
    ),
    "mcp_refresh_token": (
        "const t = 'rmr_FAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKE';",
        "rmr_ alone, too short to be a token",
    ),
    "age_secret_key": (
        "AGE-SECRET-KEY-1" + _AGE_BODY,
        "an age identity starts with AGE-SECRET-KEY-1",
    ),
    "private_key_header": (
        "-----BEGIN DSA PRIVATE KEY-----\nFAKE\n-----END DSA PRIVATE KEY-----",
        "-----BEGIN CERTIFICATE-----",
    ),
}


def test_every_shape_name_has_a_fixture():
    assert set(SHAPE_FIXTURES) == {name for name, _ in scan.SHAPES}


@pytest.mark.parametrize("name", sorted(SHAPE_FIXTURES))
def test_shape_catches_its_fake_and_ignores_its_near_miss(name):
    positive, near_miss = SHAPE_FIXTURES[name]
    caught = scan.scan(positive)
    assert any(f.shape == name for f in caught), (
        f"{name} did not fire on its own positive fake"
    )
    missed = scan.scan(near_miss)
    assert not any(f.shape == name for f in missed), f"{name} fired on its near-miss"


def test_url_query_secret_is_case_insensitive_like_every_other_key_name():
    """CHANGED 21 Sep 2026, and the old assertion is worth explaining because
    it was the opposite.

    This test used to read `... ?Key=FAKETOKEN123") == []` with no stated
    reason -- a bare line, unlike its neighbour below, which carries a
    measured paragraph about why bearer_token is NOT blanket
    case-insensitive. That difference turned out to be the whole story: the
    shapes file says key-name shapes are wrapped `(?i:...)` because the
    commonest way a credential reaches a page is an environment dump, which
    is uppercase by convention -- and this shape, which matches four key
    names, was simply missed in that pass.

    THE GAP IT LEFT. An uppercase KEY parameter in a URL query was caught by
    NOTHING. Its three siblings were still caught by their assignment shapes,
    so only one of the four fell through, which is how it survived review.

    MEASURED BEFORE CHANGING IT, to the standard bearer_token's comment sets
    (blanket insensitivity there fired on 32 of 214 homelab docs, and that
    measurement is why it was refused). Across 1,393 files of this repo and
    the homelab docs, the case-insensitive form fires on FOUR lines the
    case-sensitive one did not, and all four were inside this change itself:
    this test and the shape file's own comment about it, since then reworded.
    Zero in real content. So the case-sensitivity was protecting against
    nothing that exists here.

    (The shape file trips its own shapes regardless, and always has: a line
    defining `password_assignment` necessarily contains that literal. That is
    expected and is not what this measurement was about.)

    Found by the shape-by-transformation matrix on its first run.
    """
    for spelling in ("key", "Key", "KEY", "aPi_KeY"):
        assert scan.scan(f"https://example.test/page?{spelling}=FAKETOKEN123"), (
            f"?{spelling}= went undetected"
        )
    # The near-miss still does not fire: a query key that merely CONTAINS one
    # of the names is not one of them, and an empty value is a placeholder.
    assert scan.scan("https://example.test/page?monKey=FAKETOKEN123") == []
    assert scan.scan("https://example.test/page?KEY=") == []


def test_bearer_token_requires_a_token_shaped_value_not_just_the_word():
    # Round 1 kept this shape case-sensitive to dodge prose ("the bearer of
    # this token..."), reasoning that RFC-correctness made the scheme name
    # case-sensitive -- wrong, RFC 9110 SS11.1 makes auth schemes
    # case-insensitive on the wire. Blanket case-insensitivity alone then
    # fired on 32 of 214 homelab docs files. The value-shape requirement
    # (16+ base64url-ish characters) is what actually distinguishes a
    # credential from prose, not case, and it catches JSON/dict forms too.
    assert scan.scan("the bearer of this token must present it") == []
    assert scan.scan("Bearer FAKETOKEN1234567890AB") != []
    assert scan.scan("bearer FAKETOKEN1234567890AB") != []  # lowercase scheme
    assert scan.scan('{"authorization": "bearer FAKETOKEN1234567890AB"}') != []


# --- the two BRE-translated shapes: proof the translation was necessary,
# not just claimed. -----------------------------------------------------


def test_pasting_either_untranslated_bre_source_back_in_would_go_undetected(
    monkeypatch,
):
    bre_sources = {
        "url_query_secret": r"[?&]\(api_\)\?\(key\|token\|secret\|password\)=[^&[:space:]]",
        "url_inline_credentials": r"://[^/[:space:]:]\+:[^/[:space:]@]\+@",
    }
    patched = [
        (name, re.compile(bre_sources[name]) if name in bre_sources else pattern)
        for name, pattern in scan.SHAPES
    ]
    monkeypatch.setattr(scan, "SHAPES", patched)
    findings = scan.scan(
        "?token=FAKETOKEN123 and redis://user:FAKEPASSWORD123@cache.internal:6379/0"
    )
    assert not any(f.shape in bre_sources for f in findings)


# --- case-insensitive key-name shapes: the commonest real leak class -------


@pytest.mark.parametrize(
    ("body", "expected_shape"),
    [
        ("DB_PASSWORD=hunter2fake", "password_assignment"),
        ("GITHUB_TOKEN=ghp_FAKETOKEN123", "token_assignment"),
        ("OPENAI_API_KEY=sk-FAKEKEY123", "api_key_literal"),
    ],
)
def test_uppercase_environment_variable_dumps_are_caught(body, expected_shape):
    findings = scan.scan(body)
    assert any(f.shape == expected_shape for f in findings)


# --- placeholder values are excluded only for assignment-style shapes,
# fullmatch not prefix, and real-looking values are never mistaken for one.


@pytest.mark.parametrize(
    "body",
    [
        "password=<YOUR_PASSWORD_HERE>",
        "token=${GITHUB_TOKEN}",
        "secret={{ vault_secret }}",
        "password=********",
        "password=xxxxxxxx",
        "password=changeme",
        "token=REDACTED",
    ],
)
def test_placeholder_values_are_excluded_for_assignment_shapes(body):
    assert scan.scan(body) == []


def test_placeholder_exclusion_does_not_apply_to_non_assignment_shapes():
    # api_key_literal's match is just the bare key name -- it never has a
    # value to classify, so unlike password=/token=/secret=, a
    # placeholder-looking tail must not suppress it (fix round 1's
    # regression applied placeholder logic to every shape, not just
    # assignment ones).
    assert scan.scan("api_key=example") != []


def test_an_assignment_with_no_value_at_all_is_treated_as_a_placeholder():
    assert scan.scan("password=") == []
    assert scan.scan("password=\n") == []


def test_a_realistic_looking_value_is_not_mistaken_for_a_placeholder():
    assert scan.scan("password=hunter2fake123") != []


def test_a_placeholder_body_password_wrapped_in_a_url_still_flags_the_url_shape():
    findings = scan.scan("password=<REDACTED>\ntoken=FAKETOKEN123")
    assert any(f.shape == "token_assignment" for f in findings)
    # Refused on purpose (fix round 4): `<REDACTED>` is a tag to the text view,
    # exactly like `<br>`, so `password=` there takes its value from the next
    # line. A browser hides an unescaped `<REDACTED>` anyway; a visible
    # placeholder is written `&lt;REDACTED&gt;`, which stays excluded.
    assert any(f.shape == "password_assignment" for f in findings)


def test_an_escaped_angle_placeholder_followed_by_more_lines_is_still_excluded():
    assert scan.scan("DB_PASSWORD=&lt;YOUR_DB_PASSWORD&gt;\nDB_HOST=localhost") == []


def test_a_bare_secret_with_nothing_after_it_still_fires():
    assert scan.scan(FAKE_AWS) != []
    assert scan.scan(FAKE_PRIVATE_KEY) != []


@pytest.mark.parametrize(
    "value",
    [
        "changeme2026!Xq9",
        "examplePassw0rd!",
        "xxxhunter2fake",
        "XXXX-real-fake-9f8e",
    ],
)
def test_a_value_merely_starting_like_a_placeholder_is_not_excluded(value):
    # A prefix match (fix round 1's other defect) wrongly excluded any value
    # that merely STARTS with changeme/example/a run of x -- these are
    # real-looking values, not placeholders, and must fullmatch to exclude.
    assert scan.scan(f"password={value}") != []


# --- HTML markup around a credential must not hide it: two views (raw body,
# tag-stripped/entity-unescaped text) are merged. ---------------------------


@pytest.mark.parametrize(
    ("body", "expected_shape"),
    [
        (f"<td>{FAKE_AWS}</td>", "aws_access_key_id"),
        (f"<code>{FAKE_AWS}</code>", "aws_access_key_id"),
        (f"{FAKE_AWS}<br>", "aws_access_key_id"),
        (f"key id: {FAKE_AWS} <span>", "aws_access_key_id"),
        (
            "<pre>-----BEGIN PRIVATE KEY-----<br>MIIEfakebase64data",
            "private_key_header",
        ),
        ("<pre>-----BEGIN PRIVATE KEY-----</pre>", "private_key_header"),
        ("<p>password=<b>hunter2fake</b></p>", "password_assignment"),
        ("api_key<br>sk-proj-fakekey123", "api_key_literal"),
        ("X-Auth-Token: <code>fakevalue123</code>", "x_auth_token_header"),
        (
            "Authorization: <code>Basic ZmFrZWJhc2ljZmFrZQ==</code>",
            "authorization_header",
        ),
        ("<td>DB_PASSWORD=</td><td>hunter2fake</td>", "password_assignment"),
        ("<dt>OPENAI_API_KEY</dt><dd>sk-proj-fake123</dd>", "api_key_literal"),
        ("password=<PASSWORD> actually it is hunter2fake", "password_assignment"),
        ("password=${PW}hunter2fake", "password_assignment"),
    ],
)
def test_a_credential_next_to_or_split_by_markup_is_still_caught(body, expected_shape):
    findings = scan.scan(body)
    assert any(f.shape == expected_shape for f in findings), (
        f"expected {expected_shape} to fire on markup-adjacent fake"
    )


@pytest.mark.parametrize(
    ("body", "expected_shape"),
    [
        (
            "redis://default:changeme-prod-fake@db.example.test:6379",
            "url_inline_credentials",
        ),
        ("redis://default:xxxYfakeZ@db.example.test:6379", "url_inline_credentials"),
        ("?token=example_live_fake123", "url_query_secret"),
    ],
)
def test_a_placeholder_look_alike_url_value_with_a_real_suffix_still_fires(
    body, expected_shape
):
    findings = scan.scan(body)
    assert any(f.shape == expected_shape for f in findings)


def test_a_pkcs8_header_split_across_html_elements_is_still_caught():
    findings = scan.scan(
        "<pre>-----BEGIN PRIVATE KEY-----</pre><pre>MIIEfakebase64</pre>"
    )
    assert any(f.shape == "private_key_header" for f in findings)


_HEADER_SPACES = {
    "plain space": " ",
    "named reference": "&nbsp;",
    "decimal reference": "&#160;",
    "hex reference": "&#xA0;",
    "raw U+00A0": "\u00a0",
    "tab": "\t",
    "raw U+2003": "\u2003",
    "raw U+202F": "\u202f",
    "raw U+3000": "\u3000",
    "decimal carriage-return reference": "&#13;",
    "hex carriage-return reference": "&#x0d;",
}


@pytest.mark.parametrize(
    "space", list(_HEADER_SPACES.values()), ids=list(_HEADER_SPACES)
)
@pytest.mark.parametrize(
    ("header", "shape"),
    [
        ("BEGIN PGP PRIVATE KEY BLOCK", "pgp_private_key_header"),
        ("BEGIN RSA PRIVATE KEY", "rsa_private_key_header"),
        ("BEGIN OPENSSH PRIVATE KEY", "openssh_private_key_header"),
        ("BEGIN PRIVATE KEY", "private_key_header"),
        ("BEGIN EC PRIVATE KEY", "ec_private_key_header"),
        ("BEGIN AGE ENCRYPTED FILE", "age_encrypted_header"),
    ],
)
def test_a_key_header_with_another_space_character_is_still_caught(
    header, shape, space
):
    # The shapes spell their header words with plain spaces; a page that
    # writes one of them as a non-breaking space shows the reader the same line.
    line = "-----" + header.replace(" ", space) + "-----"
    body = f"<pre>{line}\nFAKEFAKEFAKE\n</pre>"
    shapes = [f.shape for f in scan.scan(body)]
    assert shape in shapes, f"{shape} not found for a header written with {space!r}"


@pytest.mark.parametrize(
    "space",
    ["\u00a0", "&nbsp;", "\t", "\u2003", "\u202f", "\u3000", "&#13;", "&#x0D;"],
    ids=[
        "raw U+00A0",
        "named reference",
        "tab",
        "U+2003",
        "U+202F",
        "U+3000",
        "decimal carriage-return reference",
        "hex carriage-return reference",
    ],
)
@pytest.mark.parametrize(
    ("template", "shape"),
    [
        ("PrivateKey{s}= FAKEBASE64KEYDATA", "private_key_field"),
        ("PrivateKey ={s}FAKEBASE64KEYDATA", "private_key_field"),
        ("PresharedKey{s}={s}FAKEBASE64KEYDATA", "preshared_key_field"),
        ("password={s}hunter2realvalue", "password_assignment"),
        ("token={s}hunter2realvalue", "token_assignment"),
    ],
)
def test_a_value_shape_with_another_space_character_next_to_it_is_still_caught(
    template, shape, space
):
    # `PrivateKey =` is spelled with a plain space in the shape, and a value that
    # follows the `=` is read after whatever space comes next; other space
    # characters read as the plain one in both places.
    body = "<pre>" + template.format(s=space) + "</pre>"
    assert shape in [f.shape for f in scan.scan(body)]


@pytest.mark.parametrize(
    "space", ["\u00a0", "\t", "\u2003"], ids=["U+00A0", "tab", "U+2003"]
)
@pytest.mark.parametrize(
    ("template", "shape"),
    [
        ('<input value="-----BEGIN{s}PRIVATE KEY-----">', "private_key_header"),
        ('<p title="PrivateKey{s}= FAKEBASE64KEYDATA">x</p>', "private_key_field"),
    ],
)
def test_other_space_characters_inside_a_tag_attribute_are_read_as_spaces(
    template, shape, space
):
    # The text view deletes tags, so only the raw view sees an attribute's value:
    # it reads other space characters as plain spaces too.
    body = template.format(s=space)
    assert shape in [f.shape for f in scan.scan(body)]


@pytest.mark.parametrize(
    "body",
    [
        "<pre>PrivateKey = FAKEBASE64KEYDATA</pre>",
        "<pre>password= hunter2realvalue</pre>",
    ],
    ids=["private_key_field", "password_assignment"],
)
def test_the_plain_space_forms_of_the_value_rows_are_caught(body):
    # The control for the rows above: the same lines with plain spaces.
    assert scan.scan(body) != []


def test_a_placeholder_value_after_another_space_character_is_still_a_placeholder():
    assert scan.scan("<pre>password= xxxxxxxx</pre>") == []
    assert scan.scan("<pre>password=\u00a0xxxxxxxx</pre>") == []
    assert scan.scan("<pre>password=&nbsp;xxxxxxxx</pre>") == []


def test_other_space_characters_leave_line_numbers_where_they_were():
    plain = "one two\nthree four\nfive six\nPrivateKey = FAKEBASE64KEYDATA\n"
    other = "one\u00a0two\nthree\tfour\n&nbsp;five\u3000six\nPrivateKey\u00a0= FAKEBASE64KEYDATA\n"
    assert scan.scan(plain) == [scan.Finding(shape="private_key_field", line=4)]
    assert scan.scan(other) == [scan.Finding(shape="private_key_field", line=4)]


def test_other_space_characters_leave_a_text_view_line_number_where_it_was():
    # Only the text view sees the key through its tags and reference; the line
    # it is on is the line of the raw body.
    other = "a\u00a0b\n&nbsp;\n<b>Private</b>Key&#160;= FAKEBASE64KEYDATA\n"
    assert scan.scan(other) == [scan.Finding(shape="private_key_field", line=3)]


@pytest.mark.parametrize(
    "line_end", ["\n", "\r\n", "\r", "\x0b", "\x0c", "\x85", "\u2028", "\u2029"]
)
def test_a_line_end_between_header_words_is_read_as_a_space_for_the_header_shapes(
    line_end,
):
    # Every line end is a space for the header shapes, a `pre` too: a header split over two
    # lines there is a finding (accepted), reported on the line it starts on.
    for body in (
        f"<pre>-----BEGIN{line_end}PRIVATE KEY-----</pre>",
        f"<pre>-----BEGIN PRIVATE{line_end}KEY-----</pre>",
    ):
        assert scan.scan(body) == [scan.Finding(shape="private_key_header", line=1)]


@pytest.mark.parametrize("ref", ["&#8232;", "&#x2028;", "&#x2029;"])
def test_a_reference_to_a_line_separator_is_a_space_between_header_words(ref):
    # These change what is matched: the reference becomes U+2028/U+2029, read as a space.
    body = f"<pre>-----BEGIN{ref}PRIVATE KEY-----</pre>"
    assert scan.scan(body) == [scan.Finding(shape="private_key_header", line=1)]


@pytest.mark.parametrize("ref", ["&#11;", "&#28;", "&#29;", "&#30;"])
def test_a_reference_to_a_c0_line_end_between_header_words_is_caught_only_by_the_glue(
    ref,
):
    # `html.unescape` drops these references, so the words are glued (`BEGINPRIVATE`), which
    # the `[ \n]*` between the words matches. This does not exercise `_TEXT_VIEW_SPACES`.
    body = f"<pre>-----BEGIN{ref}PRIVATE KEY-----</pre>"
    assert scan.scan(body) == [scan.Finding(shape="private_key_header", line=1)]


def test_the_other_spaces_are_every_space_character_but_a_line_end():
    expected = {
        chr(code)
        for code in range(0x110000)
        if chr(code).isspace() and (code >= 0x80 or code == 9)
    } - set(scan._OTHER_LINE_ENDS)
    assert set(scan._OTHER_SPACES) == expected
    assert len(scan._OTHER_SPACES) >= 15, "the list emptied out"


def test_other_spaces_become_one_plain_space_each_and_line_ends_stay():
    text = "a\u00a0b\tc\u2003d\u202fe\u3000f\ng\u2028h\x85i"
    out = scan._other_spaces_as_space(text)
    assert out == "a b c d e f\ng\u2028h\x85i"
    assert len(out) == len(text)
    assert scan._other_spaces_as_space("plain text") == "plain text"


def test_a_carriage_return_is_a_space_in_the_text_view_only():
    for ref in ("&#13;", "&#x0d;", "&#X0D;"):
        assert scan._text_view(f"a{ref}b") == "a b", ref
    # the raw view's own carriage returns are line ends by then, and stay so
    assert scan._other_spaces_as_space("a\rb") == "a\rb"
    assert scan._other_spaces_as_space("a\rb", None, scan._TEXT_VIEW_SPACES) == "a b"
    assert scan._one_line_ending("a\rb") == "a\nb"


def test_a_past_deadline_stops_the_other_spaces_rewrite():
    with pytest.raises(scan.ScanTimeout):
        scan._other_spaces_as_space("a\u00a0b", _past_deadline())
    with pytest.raises(scan.ScanTimeout):
        scan._other_spaces_as_space("a\tb", _past_deadline())
    # nothing to rewrite, so nothing to check
    assert scan._other_spaces_as_space("a b", _past_deadline()) == "a b"


def test_a_text_view_only_hit_is_placed_with_the_text_views_own_newlines():
    # Only the text view sees `<b>password</b>=...`, and deleting two long
    # tags puts that match at a text-view offset smaller than the raw body's
    # first newline. Looked up in the raw view's newline table it would be
    # reported on line 1; each view must use its own table. The raw-view
    # `Authorization:` hit (the first shape scanned) makes the raw table the
    # first one built, so a shared table would be the wrong one.
    long_tag = '<p class="' + "x" * 200 + '">'
    body = (
        f"{long_tag}Authorization: a</p>\n{long_tag}b</p>\n<b>password</b>=hunter2fake"
    )
    findings = scan.scan(body)
    assert [f.line for f in findings if f.shape == "password_assignment"] == [3]


def test_detagging_never_changes_line_numbers_the_raw_body_would_report():
    # A tag replaces to the same number of newlines it contained, so a
    # credential on line 3 of the raw body is still reported as line 3, not
    # shifted by however much markup surrounds it.
    body = "one\ntwo\n<div>\n  password=FAKEPASS123\n</div>\nfive"
    findings = scan.scan(body)
    assert any(f.shape == "password_assignment" and f.line == 4 for f in findings)


# --- fix round 3: a stray `<` with no later `>` must not make the tag
# matcher quadratic. ---------------------------------------------------


def test_a_stray_angle_bracket_with_no_closing_bracket_scans_quickly():
    # `x <- 1` (R assignment) has a `<` on every line and never a `>` at
    # all. Under the old `<[^>]*>` tag pattern this was quadratic: every
    # `<` made the engine scan to the end of the body hunting for a `>`
    # that never comes. A clean 1 MiB body of this shape cost 11.1s under
    # the old pattern; this must stay well under a second.
    body = "x <- 1\n" * 150_000  # ~1 MiB, no ">" anywhere
    start = time.perf_counter()
    findings = scan.scan(body)
    elapsed = time.perf_counter() - start
    # Unlike the other timings here, THIS clock is the test: the regression is
    # quadratic backtracking, which cost 11.1s on this body. 5s still separates
    # linear from quadratic by a wide margin while surviving a loaded runner —
    # a 1s bound was measuring the machine, and a 10s bound would no longer
    # catch the 11.1s case it exists for.
    assert elapsed < 5.0, f"took {elapsed:.2f}s — suspect quadratic backtracking"
    assert findings == []


# --- fix round 3: the raw-match safety valve must count only real matches,
# never placeholders, or a flood of placeholders hides a real secret behind
# it. --------------------------------------------------------------------


def test_a_real_secret_behind_500_placeholder_lines_is_still_caught():
    placeholder_lines = "DB_PASSWORD=${DB_PASSWORD}\n" * 500
    body = placeholder_lines + "DB_PASSWORD=hunter2fake\n"
    findings = scan.scan(body)
    hits = [f for f in findings if f.shape == "password_assignment"]
    assert hits, "the real secret after 500 placeholders was not found"
    assert all(f.line == 501 for f in hits)


# --- fix round 3: deleting a tag (not blanking it with whitespace) must
# reunite a token markup splits through its middle. -------------------------


@pytest.mark.parametrize(
    ("body", "expected_shape"),
    [
        (
            (
                '<span class="na">DB_PASSWORD</span><span class="o">=</span>'
                '<span class="s">hunter2fake</span>'
            ),
            "password_assignment",
        ),
        ("<code>password</code>=hunter2fake", "password_assignment"),
        (f"{FAKE_AWS[:4]}<wbr>{FAKE_AWS[4:]}", "aws_access_key_id"),
        (f"{FAKE_AWS[:4]}&shy;{FAKE_AWS[4:]}", "aws_access_key_id"),
        ("redis://u:<b>pw</b>@h", "url_inline_credentials"),
    ],
)
def test_a_token_split_through_its_middle_by_markup_is_still_caught(
    body, expected_shape
):
    findings = scan.scan(body)
    assert any(f.shape == expected_shape for f in findings), (
        f"expected {expected_shape} to fire on a token split by markup"
    )


def test_soft_hyphen_and_zero_width_characters_are_stripped_from_the_text_view():
    zero_width_space = chr(0x200B)
    body = f"password{zero_width_space}=hunter2fake"
    assert scan.scan(body) != []


# --- fix round 3 (proof, not assumption): deleting tags glues adjacent
# cells together in the text view -- does that ever cost a match a format-
# strict shape would otherwise have made? -----------------------------------


def test_two_aws_keys_glued_together_by_tag_deletion_are_still_both_findable():
    # <td>AKIA...</td><td>AKIA...</td> becomes one glued run in the text
    # view once tags are deleted. aws_access_key_id's pattern is
    # AKIA[0-9A-Z]{16} -- an EXACT 16-character class, not open-ended -- so
    # the first match consumes exactly 20 characters and finditer's next
    # search position lands exactly on the second key's leading "AKIA",
    # with no `\b` involved at all. The raw view never glues anything in
    # the first place: it still sees `>AKIA...<` with both keys' boundaries
    # intact. Both routes should mean detection on this line is not lost.
    body = f"<td>{FAKE_AWS}</td><td>{FAKE_AWS}</td>"
    findings = scan.scan(body)
    assert any(f.shape == "aws_access_key_id" for f in findings), (
        "aws_access_key_id did not fire at all on two keys glued by tag deletion"
    )


# --- fix round 3: the case-insensitive fast path must lowercase with a
# length-preserving table, never str.lower(), or an offset shifts. ----------


def test_a_length_changing_uppercase_letter_earlier_in_the_body_does_not_corrupt_offsets():
    # U+0130 (LATIN CAPITAL LETTER I WITH DOT ABOVE) lowercases via
    # str.lower() to TWO code points (i + combining dot above) -- exactly
    # the length-changing transform the case-insensitive fast path must not
    # use, since it would shift every offset after it in a lowered copy
    # relative to the original body, corrupting both the line number
    # reported for a later match and the value read back for placeholder
    # classification.
    turkish_i = chr(0x0130)
    body = f"{turkish_i}stanbul is a city\npassword=hunter2fake123\ntoken=${{TOKEN}}"
    findings = scan.scan(body)
    password_hit = next(f for f in findings if f.shape == "password_assignment")
    assert password_hit.line == 2
    assert not any(f.shape == "token_assignment" for f in findings)


# --- fix round 3: a body with nothing for the text view to strip should not
# pay for a second scan pass. ------------------------------------------------


def test_a_body_with_no_markup_or_entities_does_not_duplicate_findings_via_a_second_view():
    # If the text view were built and scanned even when identical to the
    # raw view, a match would still only be de-duplicated to one line
    # (Finding de-dup is per shape+line, not per view) -- so this cannot
    # observe the skip directly through finding counts. It exists as a
    # behavioural pin: a plain-text body's result is unaffected by whether
    # the (skipped) second view would have been scanned.
    body = "password=hunter2fake123\ntoken=anotherfaketoken456"
    findings = scan.scan(body)
    assert any(f.shape == "password_assignment" for f in findings)
    assert any(f.shape == "token_assignment" for f in findings)


# --- fix round 4: an assignment whose value starts on the next line still
# has a value. With nothing after the operator on its own line, the first
# token of the next non-blank line (at most 3 lines ahead) is classified. ---


@pytest.mark.parametrize(
    ("body", "expected_shape"),
    [
        ("password=\nhunter2fake", "password_assignment"),
        ("DB_PASSWORD=\r\nhunter2fake", "password_assignment"),
        ('const password=\n  "hunter2fake";', "password_assignment"),
        ("token=\x0cfakeTOK9fakeFAKE", "token_assignment"),
        ("DB_PASSWORD=<br>\nhunter2fake", "password_assignment"),
        ("password=\n\n\nhunter2fake", "password_assignment"),  # 3 lines down: in range
        ("password= \nhunter2fake", "password_assignment"),  # NBSP is nothing
        ("password= \t　'\nhunter2fake", "password_assignment"),  # so is this mix
    ],
)
def test_a_value_on_the_next_line_is_classified_not_dropped(body, expected_shape):
    findings = scan.scan(body)
    assert [f.line for f in findings if f.shape == expected_shape] == [1]


@pytest.mark.parametrize(
    "body",
    [
        "password=\n${PASSWORD}",
        "password=\n{{ vault_pw }}",
        "password=\n\n  '${PASSWORD}'",
    ],
)
def test_a_placeholder_on_the_next_line_is_still_a_placeholder(body):
    assert scan.scan(body) == []


@pytest.mark.parametrize(
    ("body", "line"),
    [
        # A plain-text value four lines down: round 4 accepted missing this,
        # and the same change closes it.
        ("password=\n\n\n\nhunter2fake", 1),
        ("password=\n\n\n\n\n\n\n\n\n\nhunter2fake", 1),
        # Every deleted tag leaves the blank line it stood on, so markup
        # alone puts a value further down than any line count would allow.
        # These five are the reviewer's table, verbatim: the first two were
        # caught before this commit, the last three were published clean.
        ("<tr>\n<td>DB_PASSWORD=</td>\n<td>hunter2fake</td>", 2),
        ("<td>DB_PASSWORD=</td>\n<td>\n<code>\nhunter2fake", 1),
        ("<td>DB_PASSWORD=</td>\n<td>\n<div>\n<code>\nhunter2fake", 1),
        ("<dl>\n<dt>API_TOKEN=</dt>\n<dd>\n<pre>\n<code>\nfakeTOK9fakeTOK9", 2),
        ("<td>token=</td>\n</tr>\n<tr>\n<td>\nfakeTOK9fakeTOK9", 1),
        # Indented markup, and a run of void elements, reach the same place.
        (
            (
                "<dl>\n  <dt>DB_PASSWORD=</dt>\n  <dd>\n    <code>\n"
                "      hunter2fake\n    </code>\n  </dd>\n</dl>"
            ),
            2,
        ),
        (
            (
                "<table>\n<tr><td>API_TOKEN=</td></tr>\n<tr>\n<td>\n"
                "fakeTOK9fakeTOK9\n</td>\n</tr>\n</table>"
            ),
            2,
        ),
        ("<p>password=</p>\n<br>\n<br>\n<br>\n<br>\n<span>hunter2fake</span>", 1),
    ],
)
def test_a_value_any_number_of_blank_lines_down_is_still_classified(body, line):
    # Blank lines are skipped, not counted: what ends the lookahead is the
    # first line with something on it, not a line budget.
    assert [f.line for f in scan.scan(body) if f.shape.endswith("_assignment")] == [
        line
    ]


@pytest.mark.parametrize(
    "body",
    [
        "password=\n\n\n\n${PASSWORD}",
        "password=\n\n\n\n\n\n  '{{ vault_pw }}'",
        "<td>DB_PASSWORD=</td>\n<td>\n<code>\n&lt;YOUR_PASSWORD&gt;",
        "password=\n\n\n\n",
    ],
)
def test_a_placeholder_any_number_of_blank_lines_down_is_still_a_placeholder(body):
    assert scan.scan(body) == []


@pytest.mark.parametrize(
    "body",
    [
        "password= hunter2fake",
        "password=\thunter2fake",
        "password= hunter2fake",  # NBSP: missed at c2ff307
        "<p>password=&nbsp;hunter2fake</p>",  # NBSP as an entity: missed at c2ff307
        "password=　hunter2fake",  # ideographic space: missed at c2ff307
        'password="hunter2fake"',
        "password= ' hunter2fake'",
        "password=" + " " * 250 + "hunter2fake",  # past the old 200-character window
    ],
)
def test_whitespace_or_a_quote_before_a_value_does_not_hide_it(body):
    # Whitespace is "nothing" whatever its kind, before a value on the same
    # line just as before a line break.
    assert any(f.shape == "password_assignment" for f in scan.scan(body))


def test_a_flood_of_empty_assignments_each_looking_past_blank_lines_scans_quickly():
    # Every match skips four blank lines to reach the next key, in both
    # views: the leading `&amp;` makes the text view differ. Each blank run
    # is skipped once, by one match, so the work stays linear however far a
    # value sits from its key.
    body = "&amp;\n" + "pass=\n\n\n\n" * 116_000  # ~1 MiB
    start = time.perf_counter()
    findings = scan.scan(body)
    elapsed = time.perf_counter() - start
    assert len(findings) <= scan._MAX_FINDINGS_TOTAL
    # The cap above is the regression. Generous clock: see the dense-body test.
    assert elapsed < 10.0, f"took {elapsed:.2f}s — something blew up"


# --- fix round 5: a value that begins with `&`, `;` or `,` is a value. Only
# `&` starting the next query parameter (`&name=`, `&amp;name=`) or closing
# the query, and `;`/`,` with nothing after them, leave it empty. -----------


@pytest.mark.parametrize(
    ("body", "expected_shape"),
    [
        ("DB_PASSWORD=&k2Lq9fakeXv", "password_assignment"),
        ("DB_PASSWORD='&k2Lq9fakeXv'", "password_assignment"),
        ("<pre>DB_PASSWORD=&amp;k2Lq9fakeXv</pre>", "password_assignment"),
        ("DB_PASSWORD=;k2Lq9fakeXv", "password_assignment"),
        ("DB_PASSWORD=,k2Lq9fakeXv", "password_assignment"),
        ("API_TOKEN=&k2Lq9fakeXv", "token_assignment"),
        ("client_secret=;k2Lq9fakeXv", "secret_assignment"),
        ("password=\n&hunter2fake", "password_assignment"),
        # Inside an attribute only the raw view sees it: the text view
        # deletes the whole tag.
        ('<input value="password=&amp;k2Lq9fakeXv">', "password_assignment"),
        ('<div data-env="password=&quot;hunter2fake&quot;">', "password_assignment"),
    ],
)
def test_a_value_starting_with_an_ampersand_semicolon_or_comma_is_classified(
    body, expected_shape
):
    findings = scan.scan(body)
    assert [f.line for f in findings if f.shape == expected_shape] == [1]


@pytest.mark.parametrize(
    "body",
    [
        "https://x.invalid/?password=&next=1",  # an empty query parameter
        '<a href="https://x.invalid/?token=&amp;next=1">x</a>',  # the same, escaped
        "&amp;token=&amp;",  # an empty last parameter, escaped
        '<a href="https://x.invalid/?token=&">x</a>',  # a trailing `&`
        "pass=;",  # a statement with an empty value
        "password=; set it in the vault",  # an INI-style comment after nothing
        "DB_PASSWORD=,\nDB_USER=,",
        # html.escape() output: quotes and angle brackets arrive as entities
        # in the raw view, and the value inside them is still a placeholder.
        "<code>password = &quot;changeme&quot;</code>",
        "<code>password=&#x27;${DB_PASSWORD}&#x27;</code>",
        "<code>password=&quot;&lt;YOUR_PASSWORD&gt;&quot;</code>",
        "password=&nbsp;${DB_PASSWORD}",
    ],
)
def test_an_empty_parameter_or_an_escaped_placeholder_stays_clean(body):
    assert scan.scan(body) == []


@pytest.mark.parametrize(
    "body",
    [
        # The visible placeholder form in a table or a code element: the raw
        # view read `</code>` as part of the value once `&` stopped meaning
        # "empty", so these were refused.
        "<code>API_TOKEN=&lt;your-token&gt;</code>",
        "<td>DB_PASSWORD=&lt;YOUR_DB_PASSWORD&gt;</td>",
        "<p>password=&nbsp;${DB_PASSWORD}</p>",
        # The same, unescaped: refused before fix round 5 as well.
        "<td>password=${DB_PASSWORD}</td>",
        "<td>password=changeme</td>",
        # An empty value closed by a tag: the tag is not the value.
        "<td>DB_PASSWORD=</td>",
        '<td>password=""</td>',
        "<td>password=&quot;&quot;</td>",
    ],
)
def test_a_tag_straight_after_a_placeholder_is_not_part_of_it(body):
    assert scan.scan(body) == []


@pytest.mark.parametrize(
    "body",
    [
        "<td>password=hunter2fake</td>",
        "<code>password=${PW}hunter2fake</code>",
        "<td>password=changeme<span>9fakeXv</span></td>",  # the text view joins them
    ],
)
def test_a_real_value_next_to_a_tag_is_still_caught(body):
    assert any(f.shape == "password_assignment" for f in scan.scan(body))


# --- fix round 5: a body with one non-ASCII character anywhere is lowered
# and stripped as fast as an ASCII one, and still scanned the same. ---------


@pytest.mark.parametrize(
    "body",
    [
        "\U0001f600\npassword=hunter2fake",  # stored four bytes per character
        "caf\u00e9\npassword=hunter2fake",  # one byte per character, not ASCII
        "\u2013\npassword=hunter2fake",  # two bytes per character
        "\ud800\npassword=hunter2fake",  # a lone surrogate, as JSON can deliver one
        "\U0001f600\npassword\u200b=hunter2fake",  # a zero-width space to strip
        "\U0001f600\nPASS\u00ad=hunter2fake",  # a soft hyphen to strip
    ],
)
def test_a_non_ascii_body_is_scanned_the_same(body):
    findings = scan.scan(body)
    assert [f.line for f in findings if f.shape.endswith("_assignment")] == [2]


@pytest.mark.parametrize(
    "text",
    [
        "PASSWORD=Xy",
        "\u0130STANBUL",
        "\u212aEY=",
        "\ud800A\udfffB",
        "\U0001f600Z\n",
        "CAF\u00c9",
    ],
)
def test_the_lowered_copy_lowers_a_to_z_and_nothing_else(text):
    lowered = scan._lower_ascii(text)
    assert lowered == text.translate(
        str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
    )
    assert len(lowered) == len(text)


# --- fix round 5, final commit: a space written as an HTML character
# reference is a space, in every form. ---------------------------------------

SKIPPED_REFERENCES = [
    "&ensp;",  # every one of these refused a placeholder before this commit
    "&emsp;",
    "&thinsp;",
    "&#32;",
    "&Tab;",
    "&MediumSpace;",
    "&nbsp;",
    "&nbsp",  # html.unescape reads the semicolon-less form too
    "&#xA0;",  # hex, either case
    "&#xa0;",
    "&#8203;",  # a zero-width space is no more part of a value than a space is
    "&quot;",
    "&#39;",
]


@pytest.mark.parametrize("reference", SKIPPED_REFERENCES)
@pytest.mark.parametrize(
    ("wrap", "line"), [("{}", 1), ("<td>{}</td>", 1), ('<div data-x="{}">', 1)]
)
def test_an_escaped_space_before_a_placeholder_does_not_make_it_a_value(
    reference, wrap, line
):
    assert scan.scan(wrap.format(f"password={reference}${{DB_PASSWORD}}")) == []


@pytest.mark.parametrize("reference", SKIPPED_REFERENCES)
def test_an_escaped_space_before_a_real_value_does_not_hide_it(reference):
    body = f"password={reference}hunter2fake"
    assert [f.line for f in scan.scan(body) if f.shape == "password_assignment"] == [1]


def test_every_html_space_or_quote_reference_is_skipped_before_a_value():
    # Completeness, not a list someone kept up to date: every named
    # reference in html.entities.html5 that stands for whitespace, a quote
    # or an invisible character must behave like the character it writes.
    import html.entities

    references = {
        f"&{name}" if name.endswith(";") else f"&{name};"
        for name, char in html.entities.html5.items()
        if char and all(c in scan._SKIPPABLE for c in char) and "\n" not in char
    }
    assert len(references) > 20
    missed = [r for r in references if scan.scan(f"password={r}hunter2fake") == []]
    refused = [
        r for r in references if scan.scan(f"password={r}${{DB_PASSWORD}}") != []
    ]
    assert missed == []
    assert refused == []


def test_a_decimal_charref_split_by_tags_does_not_crash_once_detagged():
    """`&#1<b></b>1<b></b>1...` holds no long digit run in the raw body --
    the digits only become one contiguous run after `_detag` deletes the
    tags between them (task 5 fix round 2). Before the fix this reached
    `html.unescape` as a multi-thousand-digit decimal reference and raised
    inside CPython's int(str) conversion."""
    body = "&#" + "1<b></b>" * 2000 + "1"
    assert scan.scan(body) == []


def test_a_huge_decimal_charref_with_no_semicolon_does_not_crash():
    body = "&#" + "0" * 4301 + "7"
    assert scan.scan(body) == []


def test_exactly_4300_decimal_digits_does_not_crash():
    """4300 is CPython's own integer-string conversion limit -- exactly at
    it does not raise even unfixed, but the defang applies regardless of
    that boundary (no legitimate reference needs more than seven digits),
    so this pins that the fix does not regress the boundary case."""
    body = "&#" + "1" * 4300
    assert scan.scan(body) == []


def test_a_huge_hex_charref_does_not_crash_and_is_not_defanged():
    """Base 16 is exempt from CPython's integer-string conversion limit, so
    a long hex reference never crashed and must not be treated as the
    decimal case: `_defang_huge_decimal_charrefs` only matches `&#` followed
    directly by decimal digits, never `&#x`."""
    body = "&#x" + "1" * 17200 + ";"
    assert scan.scan(body) == []


def test_a_legitimate_short_decimal_charref_still_decodes():
    """The defang only catches runs longer than any real code point needs --
    an ordinary reference like `&#65;` (`A`) must still unescape and scan
    normally, not get swept up by a fix aimed at absurd inputs. `&#65;&#75;
    &#73;&#65;` spells AKIA."""
    findings = scan.scan("token &#65;&#75;&#73;&#65;IOSFODNN7EXAMPLE end")
    assert any(f.shape == "aws_access_key_id" for f in findings)


# --- fix round 3: the first version of the crash defang was fail-open on
# any zero-padded reference, silently losing detections instead of raising.
# -----------------------------------------------------------------------


def test_a_zero_padded_charref_inside_an_aws_key_is_still_found():
    """The regression that started fix round 3: `&#00000065;` is a
    perfectly legitimate, if unusually padded, reference to `A` -- the
    first defang counted its 8 digit characters, decided it was "too long",
    and defanged it, so `html.unescape` never decoded it and the key was
    never assembled in the text view. `AKI&#00000065;IOSFODNN7EXAMPLE`
    published clean at 201 before this fix."""
    findings = scan.scan("AKI&#00000065;IOSFODNN7EXAMPLE")
    assert any(f.shape == "aws_access_key_id" for f in findings)


def test_an_extremely_zero_padded_charref_is_still_found_and_does_not_crash():
    """Padding a legitimate reference with thousands of zeros must neither
    lose the detection (the fail-open regression) nor crash (the original
    bug) -- stripping leading zeros is a `str.lstrip`, never an `int()`
    conversion, so it costs the same whether padded with none or with
    4301."""
    padded = "&#" + ("0" * 4301) + "65;"
    findings = scan.scan("AKI" + padded + "IOSFODNN7EXAMPLE")
    assert any(f.shape == "aws_access_key_id" for f in findings)


def test_an_unpadded_charref_is_still_found():
    findings = scan.scan("AKI&#65;IOSFODNN7EXAMPLE")
    assert any(f.shape == "aws_access_key_id" for f in findings)


def test_more_than_seven_significant_digits_is_never_a_real_code_point():
    """8 significant digits, no leading zeros -- the smallest 8-digit
    number, 10,000,000, already exceeds 0x10FFFF (1,114,111), the highest
    real code point, so this can never be legitimate at any padding.
    Confirms the >7-significant branch still runs (does not crash, finds
    nothing new) now that it is reached only after zeros are stripped."""
    assert scan.scan("&#12345678") == []


def _zero_padded_charref(char: str, width: int = 12) -> str:
    return f"&#{ord(char):0{width}d};"


def _charref_encode(text: str, width: int = 12) -> str:
    """Every character of `text` written as its own zero-padded decimal
    character reference -- round-trips losslessly through `html.unescape`,
    so a shape that matches `text` must match this encoding of it too, once
    decoded."""
    return "".join(_zero_padded_charref(char, width) for char in text)


@pytest.mark.parametrize("name", sorted(SHAPE_FIXTURES))
def test_every_shape_still_fires_zero_padded_charref_encoded(name):
    """Makes the fix round 3 regression permanent: a unit test on one
    encoding (`aws_access_key_id`, unpadded `&#65;`) is exactly what let a
    24-detection, 8-shape regression through undetected. Every shape gets
    its own genuine positive fixture, re-encoded character-by-character as
    zero-padded charrefs -- a shape found in plain form and lost once
    encoded fails here."""
    positive, _ = SHAPE_FIXTURES[name]
    encoded = _charref_encode(positive)
    findings = scan.scan(encoded)
    assert any(f.shape == name for f in findings), (
        f"{name} matched its plain fixture but not the zero-padded-charref encoding of it"
    )


# --- fix round 4: the >7-significant defang branch was still `&`-initial,
# which fooled `url_query_secret`'s own lookahead into reading "no value at
# all". ---------------------------------------------------------------


def test_a_query_secret_with_a_defanged_run_right_after_the_key_is_still_found():
    """The exact reported regression: `?key=&#12345678MYREALTOKEN99` scanned
    completely clean and published 201, while the page rendered
    `?key=<U+FFFD>MYREALTOKEN99` -- a real token, just not the one this
    input started with."""
    findings = scan.scan("<p>https://example.test/p?key=&#12345678MYREALTOKEN99</p>")
    assert any(f.shape == "url_query_secret" for f in findings)


def test_a_defanged_run_alone_as_a_query_secrets_value_still_fires():
    findings = scan.scan("?token=&#99999999")
    assert any(f.shape == "url_query_secret" for f in findings)


@pytest.mark.parametrize(
    ("position", "body"),
    [
        ("before", "password=MYREALSECRET99&#12345678"),
        ("after", "password=&#12345678MYREALSECRET99"),
        ("beside", "note &#12345678 password=MYREALSECRET99 end"),
        ("on its own preceding line", "&#12345678\npassword=MYREALSECRET99"),
        ("on its own following line", "password=MYREALSECRET99\n&#12345678"),
    ],
)
def test_a_defanged_run_never_suppresses_a_real_credential_near_it(position, body):
    """The `&#` prefix the first attempt at this defang kept was the only
    thing stopping an all-`x` filler from `fullmatch`ing the placeholder
    valve (`_PLACEHOLDER`'s `[*xX]{3,}`) and being read as the WHOLE value
    -- dropping a real credential that happened to sit next to one. The
    fixed filler is plain mixed-case letters, which can never fullmatch
    that valve alone or concatenated with a real value on either side."""
    findings = scan.scan(body)
    assert any(f.shape == "password_assignment" for f in findings), position


_BIG_DEFANG_RUN = "&#12345678"  # 8 significant digits, no leading zeros -- never a real
# code point at any padding, so this is always the >7-significant, defanged branch.


@pytest.mark.parametrize("name", sorted(scan._ASSIGNMENT_SHAPES | {"url_query_secret"}))
def test_a_shape_anchored_on_an_operator_still_fires_with_a_defang_right_after_it(name):
    """Generalises the reported miss beyond the one shape the report used:
    every shape whose own match depends on what character comes right
    after an operator (`_ASSIGNMENT_SHAPES`, plus `url_query_secret`'s
    lookahead) gets the same construction -- a >7-significant defangable
    run sitting immediately after the operator, ahead of the rest of a
    genuine value -- so a narrower regression than this one cannot recur
    unnoticed. The reviewer's own sweep (4170 comparisons) found losses
    only here and only at this position; this is that finding made
    permanent."""
    positive, _ = SHAPE_FIXTURES[name]
    operator_end = max(positive.find("="), positive.find("\uff1d")) + 1
    injected = positive[:operator_end] + _BIG_DEFANG_RUN + positive[operator_end:]
    findings = scan.scan(injected)
    assert any(f.shape == name for f in findings), (
        f"{name} lost its match with a defanged run right after its operator"
    )


# --- standing property: the defang must behave exactly as `html.unescape`
# would if CPython's own integer-string conversion limit did not exist.
# Three bugs in a row (round 2's fail-open, fix3-1's `&`-initial replacement,
# and whatever the next rewriting mistake turns out to be) were all the same
# shape: a rewriting step upstream changed something a later stage depended
# on. A property test catches the SHAPE of that mistake without anyone
# first having to think of the specific example that demonstrates it. ------


def _control_scan(text, monkeypatch):
    """`scan.scan`, with the crash-preventing defang stubbed to a no-op and
    CPython's own integer-string conversion limit lifted for the call --
    the oracle for what the scanner would find if `html.unescape` simply
    never had a limit to hit. Only ever used here: lifting the limit
    process-wide is exactly the exposure this module exists to avoid in
    production, which is why the real fix cannot be "lift the limit"."""
    monkeypatch.setattr(
        scan,
        "_defang_huge_decimal_charrefs",
        lambda detagged, deadline=None: detagged,
    )
    original_limit = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(0)
    try:
        return scan.scan(text)
    finally:
        sys.set_int_max_str_digits(original_limit)


def _property_corpus() -> list[str]:
    corpus = []
    for positive, _ in SHAPE_FIXTURES.values():
        corpus.append(positive)
        corpus.append(_charref_encode(positive))
        if "=" in positive:
            operator_end = max(positive.find("="), positive.find("\uff1d")) + 1
            corpus.append(
                positive[:operator_end] + _BIG_DEFANG_RUN + positive[operator_end:]
            )
    corpus += [
        "&#" + "1<b></b>" * 2000 + "1",
        "&#" + "0" * 4301 + "7",
        "&#" + "1" * 4300,
        "&#x" + "1" * 17200 + ";",
        "AKI&#00000065;IOSFODNN7EXAMPLE",
        "AKI&#" + ("0" * 4301) + "65;IOSFODNN7EXAMPLE",
        "AKI&#65;IOSFODNN7EXAMPLE",
        "&#12345678",
        "&#12345678;",
        "&#99999999999999999999;",
        "&#1114111;",
        "&#1114112;",
        "<p>https://example.test/p?key=&#12345678MYREALTOKEN99</p>",
        "?api_key=&#123456789012",
        "password=MYREALSECRET99&#12345678",
        "password=&#12345678MYREALSECRET99",
        "note &#12345678 password=MYREALSECRET99 end",
    ]
    return corpus


def test_the_defang_matches_unescape_with_the_limit_lifted_over_the_corpus(monkeypatch):
    """This is the test that would have caught fix round 2's regression (a
    zero-padded reference silently lost) and fix round 3's first attempt
    (`url_query_secret` silently lost) without anyone first constructing
    the specific example that demonstrated either -- both showed up as an
    inequality here, not as a hand-picked failing case.

    `monkeypatch.undo()` after each body, not only at test teardown: the
    real scan for the NEXT body must run with the real defang restored,
    not with the previous iteration's stub for
    `_defang_huge_decimal_charrefs` still in place -- otherwise every
    corpus item after the first would compare the stub against itself.
    """
    mismatches = []
    for body in _property_corpus():
        real = {(f.shape, f.line) for f in scan.scan(body)}
        control = {(f.shape, f.line) for f in _control_scan(body, monkeypatch)}
        monkeypatch.undo()
        if real != control:
            mismatches.append((body, real, control))
    assert not mismatches, mismatches


def test_the_defang_matches_unescape_with_the_limit_lifted_over_random_bodies(
    monkeypatch,
):
    """Fuzzed rather than fixture-driven, over the alphabet a rewriting bug
    like fix round 2's or fix round 3's hides in: digits, `&#;`, markup and
    whitespace. Seeded so a failure is reproducible."""
    rng = random.Random(20260919)
    alphabet = "&#;0123456789xX<>/bp \né"
    mismatches = []
    for _ in range(2000):
        length = rng.randint(0, 60)
        body = "".join(rng.choice(alphabet) for _ in range(length))
        real = {(f.shape, f.line) for f in scan.scan(body)}
        control = {(f.shape, f.line) for f in _control_scan(body, monkeypatch)}
        monkeypatch.undo()
        if real != control:
            mismatches.append((body, real, control))
    assert not mismatches, mismatches[:5]


# --- homelab-ij8.7: the matrix, every shape against every transformation ------
#
# The 19 Sep fail-open (24 lost detections across 8 shapes) got through because
# the unit test used ONE hand-picked encoding, which happened to be the single
# form the broken threshold could not touch. The two differentials above made
# that one encoding permanent. This makes the AXIS permanent.
#
# The reviewer's finding, and the reason this is a matrix rather than a bigger
# corpus: all three bugs lived in the rewrite-before-matching layer, and none
# would have been found by better inputs. The variable that finds them is which
# TRANSFORMATION the credential arrives wrapped in.
#
# Every rewrite `_text_view` performs gets a column here, plus the lowered view
# `scan` matches against. A shape found in plain form and lost through any one
# of them fails, by name, saying which transformation lost it.


def _wrap_in_tags(text: str) -> str:
    """Tag deletion. A tag between every character, which is what a rich-text
    editor or a diff view does to a pasted credential."""
    return "<b>" + "</b><i>".join(text) + "</i>"


def _entity_encode(text: str) -> str:
    """Entity unescaping. Named entities where they exist, numeric otherwise --
    the form a page gets from escaping user input twice."""
    named = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}
    return "".join(named.get(c, f"&#{ord(c)};") if not c.isalnum() else c for c in text)


def _sprinkle_invisibles(text: str) -> str:
    """The zero-width / soft-hyphen strip. One invisible between every pair of
    characters, cycling through the whole set rather than picking one -- a
    strip that dropped a single member is exactly the shape of the bug this
    guards, and one hand-picked character would not have seen it."""
    out = []
    for index, char in enumerate(text):
        out.append(char)
        out.append(scan._INVISIBLE[index % len(scan._INVISIBLE)])
    return "".join(out)


def _upper_ascii(text: str) -> str:
    """The length-preserving ASCII lowercase view. Shouting the credential is
    what exercises it; a fixture that is already lowercase proves nothing about
    a view whose whole job is case."""
    return text.upper()


_TRANSFORMATIONS = {
    "tag_deletion": _wrap_in_tags,
    "entity_unescaping": _entity_encode,
    "invisible_strip": _sprinkle_invisibles,
    "ascii_lowercase_view": _upper_ascii,
    "zero_padded_charrefs": _charref_encode,
}


@pytest.mark.parametrize("transformation", sorted(_TRANSFORMATIONS))
@pytest.mark.parametrize("name", sorted(SHAPE_FIXTURES))
def test_every_shape_survives_every_transformation(name, transformation):
    positive, _near_miss = SHAPE_FIXTURES[name]
    wrapped = _TRANSFORMATIONS[transformation](positive)
    findings = scan.scan(wrapped)
    assert any(f.shape == name for f in findings), (
        f"{name} matched its plain fixture but was LOST through "
        f"{transformation} -- the scanner rewrites before it matches, and this "
        "is the layer all three of the 19 Sep fail-opens lived in"
    )


def test_the_matrix_covers_every_shape_and_is_not_vacuous():
    """A positive count, so the matrix cannot pass by testing nothing.

    The regression this whole file exists for was invisible to a green suite.
    A parametrised test that silently enumerated an empty set would be green
    in exactly the same way, so the sizes are asserted rather than assumed --
    and against `scan.SHAPES`, the loaded table, not against a second list
    here that could drift from it.
    """
    assert set(SHAPE_FIXTURES) == {n for n, _ in scan.SHAPES}
    assert len(SHAPE_FIXTURES) >= 8, "the fixture table emptied out"
    assert len(_TRANSFORMATIONS) >= 5, "a transformation column disappeared"
    # Every rewrite `_text_view` performs has a column. Named explicitly: the
    # point of this bead is that a NEW rewrite added later without a column
    # here reopens the exact hole, and a reader adding one should find this
    # list and notice.
    assert {"tag_deletion", "entity_unescaping", "invisible_strip"} <= set(
        _TRANSFORMATIONS
    )


def test_each_transformation_actually_changes_the_text():
    """A transformation that returned its input would make its whole column a
    re-run of the plain test -- green, and proving nothing. This is the
    vacuous-pass guard for the columns themselves."""
    sample = "Authorization: Bearer FAKETOKEN123"
    for label, transform in sorted(_TRANSFORMATIONS.items()):
        assert transform(sample) != sample, f"{label} left the text untouched"


def test_the_invisible_column_uses_every_invisible_the_scanner_strips():
    """A column that exercised one member of `_INVISIBLE` would be the same
    mistake as the one hand-picked encoding that started all this."""
    wrapped = _sprinkle_invisibles("x" * len(scan._INVISIBLE))
    for char in scan._INVISIBLE:
        assert char in wrapped, f"{char!r} is stripped by the scanner but never tested"


def test_a_slack_token_in_a_script_string_is_caught_here_too():
    """24 Sep 2026: ggshield refused one that no local shape matched."""
    tok = "xoxb-" + "1" * 12 + "-" + "2" * 13 + "-" + "aB3" * 8
    body = f'<!doctype html>\n<script>const slack = "{tok}";</script>\n'
    assert [f.shape for f in scan.scan(body)] == ["slack_token"]
    assert scan.scan("<p>the xoxb- prefix alone is not a token</p>") == []


_BREAKS = [
    "\n",
    "\r\n",
    "\r",
    "\x0b",
    "\x0c",
    "\x1c",
    "\x1d",
    "\x1e",
    "\x85",
    "\u2028",
    "\u2029",
]


def test_the_one_line_ending_view_is_what_splitlines_and_join_give():
    rng = random.Random(11)
    pieces = [*_BREAKS, "a", "b", "\r\n\r", " "]
    texts = ["", "\n", "\r\n", "a", "a\n", "a\r", "\n\n", "a\x85", "\r\n\r\n"]
    texts += [
        "".join(rng.choice(pieces) for _ in range(rng.randrange(1, 40)))
        for _ in range(2000)
    ]
    for brk in _BREAKS:
        texts += [f"x{brk}y", f"x{brk}", f"{brk}x", f"x{brk}{brk}y"]
    for text in texts:
        assert scan._one_line_ending(text) == "\n".join(text.splitlines()), repr(text)


@pytest.mark.parametrize("brk", _BREAKS, ids=repr)
def test_a_finding_is_on_the_line_splitlines_would_give_it(brk):
    body = f"one{brk}two{brk}{brk}const k = '{FAKE_AWS}'{brk}"
    (finding,) = [f for f in scan.scan(body) if f.shape == "aws_access_key_id"]
    assert finding.line == 4


def test_a_page_of_newlines_is_scanned_in_no_list():
    import tracemalloc

    # the word "begin" is a header shape's first word; the shapes search only the two views
    body = "\n" * (8 * 1024 * 1024 - 100) + f"const k = '{FAKE_AWS}' // begin\n"
    tracemalloc.start()
    try:
        findings = scan.scan(body)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert [(f.shape, f.line) for f in findings if f.shape == "aws_access_key_id"] == [
        ("aws_access_key_id", 8 * 1024 * 1024 - 100 + 1)
    ]
    assert peak < 40 * 1024 * 1024, "no per-line list is made"


def test_an_age_key_prefix_before_a_page_of_newlines_is_scanned_in_little_memory():
    import tracemalloc

    # the gap before each body character is possessive: a plain `*` saved a backtrack point
    # per repeat (about 1 GB for 8 MiB of newlines after the prefix)
    body = "AGE-SECRET-KEY-1" + "\n" * (8 * 1024 * 1024 - 40) + "-"
    tracemalloc.start()
    try:
        findings = scan.scan(body)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert [f for f in findings if f.shape == "age_secret_key"] == []
    assert peak < 40 * 1024 * 1024, f"peak {peak / 2**20:.0f} MiB"


def test_an_age_key_prefix_before_a_page_of_encoded_newlines_is_matched_in_little_memory():
    import tracemalloc

    # The shape itself, on the raw text: `scan.scan` decodes `&#10;` at several seconds a
    # MiB, and under tracemalloc that runs into its own CPU bound before it reaches the shape.
    shape = dict(scan.SHAPES)["age_secret_key"]
    body = "age-secret-key-1" + "&#10;" * (8 * 1024 * 1024 // 5 - 40) + "-"
    tracemalloc.start()
    try:
        found = shape.search(body)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert found is None
    assert peak < 40 * 1024 * 1024, f"peak {peak / 2**20:.0f} MiB"


@pytest.mark.scaling
def test_the_one_line_ending_view_of_a_big_non_ascii_page_is_fast():
    """A table-driven `translate` took over a second on an 8 MiB page holding one
    non-ASCII character (about 36 times an ASCII page of the same length); plain
    `replace` calls do not care. So the bound is relative, not a fixed number of
    seconds that the slow code also met."""
    count = 4 * 1024 * 1024
    timed = {}
    for label, unit in (("ascii", "e\n"), ("non-ascii", "é\n")):
        text = unit * count
        started = time.perf_counter()
        out = scan._one_line_ending(text)
        timed[label] = time.perf_counter() - started
        assert out == text[:-1]
    assert timed["non-ascii"] < 5 * timed["ascii"] + 0.05, (
        f"non-ascii {timed['non-ascii']:.3f}s, ascii {timed['ascii']:.3f}s"
    )


def _past_deadline() -> "scan._Deadline":
    deadline = scan._Deadline(10.0, 10.0)
    deadline.cpu_until = 0.0  # the thread clock is long past it
    return deadline


def test_a_past_deadline_stops_the_text_view_of_an_entity_heavy_page(monkeypatch):
    # No shapes: the only place left to notice the deadline is building the views, so a
    # ScanTimeout here comes from `_one_line_ending` / `_text_view`, not from a shape.
    monkeypatch.setattr(scan, "SHAPES", [])
    page = "<p>" + "&#65;" * 50_000 + "</p>"
    with pytest.raises(scan.ScanTimeout):
        scan._scan(page, deadline=_past_deadline())
    assert scan._scan(page) == []  # the same page, with no deadline, is scanned


def test_a_past_deadline_stops_the_numeric_reference_rewrite(monkeypatch):
    # the rewrite itself, not only the reading that calls it: it asks the clock before each of
    # its two substitutions, and the second ask is what stops the second one
    with pytest.raises(scan.ScanTimeout):
        scan._defang_huge_decimal_charrefs("&#65;" * 1000, _past_deadline())
    asked = []
    real = scan._check_deadline
    monkeypatch.setattr(
        scan, "_check_deadline", lambda d: (asked.append(d), real(d))[1]
    )
    scan._defang_huge_decimal_charrefs("&#65;" * 3, scan._Deadline(1e9, 1e9))
    assert len(asked) == 2
    with pytest.raises(scan.ScanTimeout):
        scan._text_view("&#65;" * 1000, _past_deadline())
    assert scan._text_view("&#65;" * 3) == "AAA"


def test_a_past_deadline_stops_a_page_of_named_entities_after_the_unescape():
    with pytest.raises(scan.ScanTimeout):
        scan._text_view("&amp;" * 1000, _past_deadline())


def test_a_past_deadline_stops_the_line_ending_rewrite():
    for text in ("a\r\nb", "a\rb", "a b"):
        with pytest.raises(scan.ScanTimeout):
            scan._one_line_ending(text, _past_deadline())
    assert scan._one_line_ending("a\r\nb\rc") == "a\nb\nc"
    # nothing to rewrite, so nothing to check
    assert scan._one_line_ending("a\nb", _past_deadline()) == "a\nb"


# --- other spacing between header words -------------------------------------------------

_HEADER_ROWS = [
    ("PGP PRIVATE KEY BLOCK", "pgp_private_key_header"),
    ("AGE ENCRYPTED FILE", "age_encrypted_header"),
    ("RSA PRIVATE KEY", "rsa_private_key_header"),
    ("OPENSSH PRIVATE KEY", "openssh_private_key_header"),
    ("EC PRIVATE KEY", "ec_private_key_header"),
    ("PRIVATE KEY", "private_key_header"),
]


def _header(words: str, spacing: str) -> str:
    return "-----BEGIN" + spacing + words.replace(" ", spacing) + "-----"


@pytest.mark.parametrize(("words", "shape"), _HEADER_ROWS)
@pytest.mark.parametrize(
    "spacing",
    [
        "  ",
        "     ",
        "&nbsp;&nbsp;",
        " &nbsp; ",
        "\t ",
        " \t\t",
        "&#12;",
        "&#x0c; ",
        "&#12;&#x0C;",
    ],
    ids=[
        "two spaces",
        "five spaces",
        "two named references",
        "mixed space and reference",
        "tab and space",
        "space and tabs",
        "form feed reference",
        "hex form feed and space",
        "two form feed references",
    ],
)
def test_a_header_with_other_spacing_between_its_words_is_still_caught(
    words, shape, spacing
):
    body = f"<p>{_header(words, spacing)}</p>"
    assert shape in [f.shape for f in scan.scan(body)]
    assert shape in [f.shape for f in scan.scan(_header(words, spacing))]


@pytest.mark.parametrize(("words", "shape"), _HEADER_ROWS)
@pytest.mark.parametrize(
    "brk", ["\n", "\r\n", "\n\n", "\n  "], ids=["LF", "CRLF", "blank", "indent"]
)
@pytest.mark.parametrize(
    "template",
    [
        "<p>{h}</p>",
        "<div>\n{h}\n</div>",
        "{h}",
        "<span>BEGIN</span><b>x</b>\n<p>{h}</p>",
    ],
    ids=["p", "div", "bare text", "after other tags"],
)
def test_a_line_break_between_header_words_outside_pre_is_read_as_a_space(
    words, shape, brk, template
):
    # HTML shows a line break outside a `pre` as a space.
    body = template.format(h=_header(words, brk))
    assert shape in [f.shape for f in scan.scan(body)]


@pytest.mark.parametrize(("words", "shape"), _HEADER_ROWS)
@pytest.mark.parametrize("brk", ["\n", "\r\n"], ids=["LF", "CRLF"])
@pytest.mark.parametrize(
    "template",
    [
        "<pre>{h}</pre>",
        "<textarea>{h}</textarea>",
        "<plaintext>{h}",
        "<div><pre>x</div>{h}",
        '<a title="<pre>">x</a>{h}',
        "<!-- <pre> -->{h}",
        "<title><pre></title>{h}",
        "<xmp><pre></xmp>{h}",
        "<textarea><!--</textarea>{h}",
    ],
    ids=[
        "pre",
        "textarea",
        "plaintext",
        "implied close",
        "pre in an attribute",
        "pre in a comment",
        "pre in a title",
        "pre in xmp",
        "comment open in a textarea",
    ],
)
def test_a_header_split_over_a_line_break_is_found_wherever_the_page_puts_it(
    words, shape, brk, template
):
    # Every line break is read as a space, with no parse of the page's elements: a header
    # split inside a `pre` is a finding too (accepted, as an extra finding on such a page).
    body = template.format(h=_header(words, brk))
    assert shape in [f.shape for f in scan.scan(body)]


def test_a_comment_before_a_split_header_does_not_move_it():
    pad = "c" * 300
    body = f"<!-- {pad} -->\n<p>-----BEGIN PGP\nPRIVATE KEY BLOCK-----</p>\n<pre>{pad}</pre>"
    assert scan.scan(body) == [scan.Finding(shape="pgp_private_key_header", line=2)]


def test_a_split_inside_a_tag_between_header_words_is_found():
    body = "<p>-----BEGIN <span\nclass=k>RSA PRIVATE KEY-----</p>"
    assert "rsa_private_key_header" in [f.shape for f in scan.scan(body)]
    body = "<p>-----BEGIN <span\nclass=k>PGP</span> PRIVATE KEY-----</p>"
    assert "pgp_private_key_header" in [f.shape for f in scan.scan(body)]


def test_a_literal_unit_separator_does_not_move_a_line_number():
    body = "a\x1fb\nc\x1f\x1f\n<p>-----BEGIN PGP\nPRIVATE KEY BLOCK-----</p>\n"
    assert scan.scan(body) == [scan.Finding(shape="pgp_private_key_header", line=3)]
    body = "a\x1f\nAKIAIOSFODNN7EXAMPLE\n"
    assert [f.line for f in scan.scan(body)] == [2]


def test_a_header_split_over_a_line_break_reports_the_line_it_starts_on():
    body = "one\ntwo\n<p>three\n-----BEGIN PGP\nPRIVATE KEY BLOCK-----</p>\nsix"
    assert scan.scan(body) == [scan.Finding(shape="pgp_private_key_header", line=4)]


def test_a_header_split_over_a_line_break_reports_its_line_through_tags():
    body = "a\n<b>\nb</b>\n<p class='x'>-----BEGIN</p>\nPGP\n<i>PRIVATE</i> KEY\nlast"
    assert scan.scan(body) == [scan.Finding(shape="pgp_private_key_header", line=4)]


def test_a_header_after_earlier_lines_keeps_its_line_with_spacing_in_it():
    body = "a\n\nb &nbsp;\n<p>-----BEGIN  AGE   ENCRYPTED FILE-----</p>\n"
    assert scan.scan(body) == [scan.Finding(shape="age_encrypted_header", line=4)]


def test_a_split_header_leaves_a_later_header_line_number_alone():
    body = "<p>-----BEGIN PGP\nPRIVATE KEY BLOCK-----</p>\n<pre>\nx\n-----BEGIN RSA PRIVATE KEY-----</pre>"
    found = [(f.shape, f.line) for f in scan.scan(body)]
    assert ("pgp_private_key_header", 1) in found
    assert ("rsa_private_key_header", 5) in found
    assert ("pgp_private_key_header", 5) not in found


@pytest.mark.parametrize("ref", ["&#12;", "&#x0c;", "&#X0C;"])
def test_a_form_feed_reference_is_a_space_in_the_text_view_only(ref):
    assert scan._text_view(f"a{ref}b") == "a b"
    # a form feed in the page itself is a line end, as before
    assert scan._one_line_ending("a\x0cb") == "a\nb"


def test_a_long_run_of_spaces_in_a_header_scans_quickly():
    import time

    for body in (
        "-----BEGIN" + " " * 50_000 + "x",
        "-----BEGIN PGP" + " " * 50_000 + "x",
        "BEGIN" + " " * 50_000 + "PGP" + " " * 50_000 + "x",
        ("BEGIN PGP" + " " * 500 + "\n") * 5_000,
        ("<p>BEGIN\n" + " " * 100) * 30_000,
    ):
        start = time.thread_time()
        scan.scan(body)
        assert time.thread_time() - start < 5, body[:30]


@pytest.mark.parametrize(("words", "shape"), _HEADER_ROWS)
@pytest.mark.parametrize(
    "joiner",
    ["<br>", "</p><p>", "</div><div>", "<br/>"],
)
def test_a_line_breaking_tag_between_header_words_with_no_newline_is_caught(
    words, shape, joiner
):
    head, _, tail = words.partition(" ")
    body = f"<p>-----BEGIN{joiner}{words.replace(' ', joiner)}-----</p>"
    assert shape in [f.shape for f in scan.scan(body)]
    body = f"<p>-----BEGIN {head}{joiner}{tail}-----</p>"
    assert shape in [f.shape for f in scan.scan(body)]


@pytest.mark.parametrize(
    ("field", "shape"),
    [
        ("PrivateKey", "private_key_field"),
        ("PresharedKey", "preshared_key_field"),
    ],
)
@pytest.mark.parametrize(
    "template",
    [
        "<p>{f}\n= FAKEBASE64KEYDATA</p>",
        "<p>{f}<br>= FAKEBASE64KEYDATA</p>",
        "<td>{f}</td><td>= FAKEBASE64KEYDATA</td>",
        "<p>{f}</p><p>= FAKEBASE64KEYDATA</p>",
        "{f}=FAKEBASE64KEYDATA",
        "[Interface]\n{f}=FAKEBASE64KEYDATA\n",
    ],
    ids=["newline", "br", "cells", "paragraphs", "no space", "wireguard"],
)
def test_a_key_field_is_caught_with_any_gap_before_its_equals_sign(
    field, shape, template
):
    assert shape in [f.shape for f in scan.scan(template.format(f=field))]


@pytest.mark.parametrize("field", ["PrivateKey", "PresharedKey"])
def test_a_key_field_with_a_placeholder_value_is_still_exempt_with_no_gap(field):
    assert scan.scan(f"{field}=<your-key>") == []
    assert scan.scan(f"{field}=xxxxxxxx") == []
    assert scan.scan(f"<td>{field}</td><td>=xxxxxxxx</td>") == []


_SPACED_NAMES = [
    ("password", "password_assignment"),
    ("passwd", "passwd_assignment"),
    ("pass", "pass_assignment"),
]
_SPACED_OPERATORS = [
    "=",
    " =",
    "= ",
    " = ",
    "  =  ",
    "\t=\t",
    ":=",
    " := ",
    ": =",
    " : = ",
    "&nbsp;=&nbsp;",
]


@pytest.mark.parametrize(("name", "shape"), _SPACED_NAMES)
@pytest.mark.parametrize("operator", _SPACED_OPERATORS)
def test_a_password_assignment_is_caught_with_spaces_around_its_operator(
    name, shape, operator
):
    body = f"{name}{operator}hunter2isnotreal99"
    assert shape in [f.shape for f in scan.scan(body)]
    upper = f"<pre>DB_{name.upper()}{operator}hunter2isnotreal99</pre>"
    assert shape in [f.shape for f in scan.scan(upper)]


@pytest.mark.parametrize(("name", "shape"), _SPACED_NAMES)
@pytest.mark.parametrize(
    "template",
    [
        "<td>{n}</td><td> = hunter2isnotreal99</td>",
        "<p>{n}</p><p>= hunter2isnotreal99</p>",
        "<code>{n}</code> = <code>hunter2isnotreal99</code>",
        "{n}" + " " * 300 + "= hunter2isnotreal99",
        "{n} = " + " " * 300 + "hunter2isnotreal99",
        "{n} =\nhunter2isnotreal99",
        '{n} = "hunter2isnotreal99"',
    ],
    ids=[
        "cells",
        "paragraphs",
        "code",
        "long gap",
        "long gap after",
        "next line",
        "quoted",
    ],
)
def test_a_spaced_password_assignment_is_caught_across_markup_and_long_gaps(
    name, shape, template
):
    assert shape in [f.shape for f in scan.scan(template.format(n=name))]


@pytest.mark.parametrize(("name", "shape"), _SPACED_NAMES)
@pytest.mark.parametrize(
    "template",
    [
        "{n}=<placeholder> K",
        "{n}=<YOUR_PASSWORD_HERE> and then K",
        "{n}=${{PW}}hunter2isnotreal99",
        "{n}=xxxxxxxx",
        "{n}=\nhunter2isnotreal99",
        "{n}=<br>\nhunter2isnotreal99",
        "{n}=changeme2026!Xq9",
        "{n}=<REDACTED> k2Lq9fakeXv",
    ],
)
def test_a_spaced_password_assignment_reads_its_value_as_the_unspaced_one_does(
    name, shape, template
):
    plain = template.format(n=name)
    unspaced = [f.shape for f in scan.scan(plain)]
    for operator in (" = ", "\t=\t", " := ", " : = ", "  =", "=  "):
        spaced = plain.replace("=", operator, 1)
        assert [f.shape for f in scan.scan(spaced)] == unspaced, spaced


@pytest.mark.parametrize(("name", "shape"), _SPACED_NAMES)
@pytest.mark.parametrize(
    "operator", ["=", " = ", "  =  ", "\t=\t", " := ", " : = ", "&nbsp;=&nbsp;"]
)
@pytest.mark.parametrize(
    "value",
    [
        "<YOUR_PASSWORD_HERE>",
        "&lt;your-password&gt;",
        "${PASSWORD}",
        "{{ vault_pw }}",
        "********",
        "xxxxxxxx",
        "changeme",
        "REDACTED",
        "",
    ],
)
def test_a_spaced_password_assignment_with_a_placeholder_value_is_exempt(
    name, shape, operator, value
):
    assert scan.scan(f"{name}{operator}{value}") == []
    assert scan.scan(f"<pre>{name}{operator}{value}</pre>") == []


@pytest.mark.parametrize(("name", "shape"), _SPACED_NAMES)
@pytest.mark.parametrize(
    "body",
    [
        "{n}\n= hunter2isnotreal99",  # a line break is not a gap: two lines, no assignment
        "{n}: hunter2isnotreal99",  # a bare colon is not an operator (YAML, a table label)
        "{n} hunter2isnotreal99",
        "{n} is = hunter2isnotreal99",
        "{n}less = true",
        "{n}\n\n  = hunter2isnotreal99",
    ],
)
def test_a_password_name_not_joined_to_its_operator_on_one_line_is_no_assignment(
    name, shape, body
):
    assert shape not in [f.shape for f in scan.scan(body.format(n=name))]


@pytest.mark.parametrize(
    ("body", "shape"),
    [
        ("password === hunter2isnotreal99", "password_assignment"),
        ("password == hunter2isnotreal99", "password_assignment"),
        ("pass => hunter2isnotreal99", "pass_assignment"),
    ],
)
def test_a_comparison_or_an_arrow_after_a_password_name_is_refused_on_purpose(
    body, shape
):
    # a comparison against a literal is a hard-coded secret
    assert shape in [f.shape for f in scan.scan(body)]


def test_spaced_password_shapes_stay_linear_on_hostile_bodies():
    for body in (
        "password" + " " * 1_000_000,
        "password" + " " * 500_000 + ":" + " " * 500_000,
        "password :" * 100_000,
        "pass " * 200_000,
        ("password" + " " * 40 + "\n") * 20_000,
    ):
        start = time.perf_counter()
        scan.scan(body)
        elapsed = time.perf_counter() - start
        assert elapsed < 10.0, f"took {elapsed:.2f}s on {len(body)} characters"


_COLON_VALUE = "hunter2isnotreal99"
_NAMES = (
    ("~U~", "PASS" + "WORD"),
    ("~C~", "Pass" + "word"),
    ("~P~", "pass" + "word"),
    ("~D~", "pass" + "wd"),
    ("~T~", "tok" + "en"),
    ("~E~", "sec" + "ret"),
)


def _n(body):
    """Spell the field names the test strings leave as ~P~ (so no line of this file reads as a set password)."""
    for mark, word in _NAMES:
        body = body.replace(mark, word)
    return body


@pytest.mark.parametrize(
    "body",
    [
        "~P~: {v}",
        "~D~: {v}",
        "~U~: {v}",
        "DB_~U~: {v}",
        "POSTGRES_~U~:   {v}",
        '"~P~": "{v}"',
        '"~P~" : "{v}"',
        "'~P~': '{v}'",
        "~P~: '{v}'",
        '~P~: "{v}",',
        "  ~P~:\t{v}",
        "<pre>DB_~U~: {v}</pre>",
        "<td>~P~:</td>\n<td>{v}</td>".replace("</td>\n<td>", " "),
        "~P~:&nbsp;{v}",
        "~P~:</td><td>{v}</td>",  # the text view joins the cells
        '~P~: "Ab(9{v}"',
        "~P~: '{v}(9)'",
        "~P~: {v} # was SecureRandom.hex(16)",
        '"~P~": "&Xk9fakeNotReal"',
        '"~P~": "!Xk9fakeNotReal"',
        '"~P~": "*Xk9fakeNotReal"',
        "~P~: '&Xk9fakeNotReal'",
        "~P~: '*Xk9fakeNotReal'",
        '~P~: "!Xk9fakeNotReal"',
        "DB_~U~: '&Xk9fakeNotReal'",
        "~P~: '(Xk9fakeNotReal'",
        '{{"~P~": "&Xk9fakeNotReal"}}',
    ],
)
def test_a_password_set_with_a_bare_colon_and_a_credential_shaped_value_is_refused(
    body,
):
    found = [f.shape for f in scan.scan(_n(body).format(v=_COLON_VALUE))]
    assert "password_colon_value" in found


@pytest.mark.parametrize(
    "value", ["Tr0ub4dor&3xx", "p@ssw0rd!x", "correct-horse-9", "12345678", "abcdefg+"]
)
def test_the_bare_colon_password_value_may_be_a_digit_or_a_symbol_run(value):
    assert "password_colon_value" in [f.shape for f in scan.scan(_n(f"~P~: {value}"))]


@pytest.mark.parametrize(
    "body",
    [
        "~C~: required",
        "~P~: Required",
        "~P~: mandatory",
        "~P~: see the vault",
        "~P~: see-vault-entry",
        "~P~: str",
        "~P~: string",
        "~P~: Optional[str]",
        "~P~: s3cr3t",  # seven characters: under the floor
        "~P~:",
        "~P~: ",
        "~P~:\nhunter2isnotreal99",  # a line break is not a gap
        "~P~: ${DB_~U~1}",
        "~P~: $DB_~U~1",
        "~P~: {{ .Values.db.~P~1 }}",
        "~P~: <~P~1>",
        "~P~: &lt;~P~1&gt;",
        "~P~: *****",
        "~P~: ********1",
        "~P~: !vault2026x",
        "~P~: SecureRandom.hex(16)",
        "~P~: os.environ.get(DB_PW2)",
        "~P~: gen_pw(12)",
        "~P~: generate_a_pw(12)",
        "~P~: Settings.fetch_secret9(1)",
        '"~P~": "${DB_PW2}"',
        '~P~: "$DB_PW2xx"',
        "~P~: '<Xk9fakeNotReal>'",
        "let v = r~P~::prompt_~P~2026()",
        "~P~: *anchor2026",
        "~P~: [REDACTED2026]",
        "~P~: (see 2026 vault)",
        "~P~: changeme",
        "~P~: REDACTED",
        "~P~: example",
        "~P~: xxxxxxxxxx",
        "bypass: hunter2isnotreal99",
        "pass: hunter2isnotreal99",
        "~P~_hint: hunter2isnotreal99",
        "<td>~C~:</td><td>Req2</td>",
        "~P~: = hunter2isnotreal99",
    ],
)
def test_prose_types_references_and_placeholders_after_a_bare_colon_are_not_refused(
    body,
):
    assert "password_colon_value" not in [f.shape for f in scan.scan(_n(body))]


def test_a_long_unquoted_bare_colon_value_is_still_refused():
    assert "password_colon_value" in [
        f.shape for f in scan.scan(_n("~P~: " + "a1" * 300))
    ]


def test_a_bare_colon_password_finding_never_carries_the_value():
    finding = scan.scan(_n(f"~P~: {_COLON_VALUE}"))[0]
    assert _COLON_VALUE not in repr(finding)


def test_the_bare_colon_password_shape_stays_linear_on_hostile_bodies():
    mib = 1024 * 1024
    for body in (
        "~P~:" * (mib // 9),
        "~P~: " * (mib // 10),
        "~P~:" + "a" * mib,
        "~P~: " + "a" * 127 + "1" + "a" * mib,
        "~P~:" + "9" * mib,
        ("~P~: " + "a" * 126 + " ") * (mib // 137),
        "~U~:'" * (mib // 10),
        "~P~" + " " * mib + ":",
        "~P~:" + " " * mib + "x",
        "~P~: 1" * (mib // 11),
        "~P~:1" * (mib // 10) + "(",
        ("~P~: " + "a1" * 4000 + "(") * 100,
    ):
        start = time.perf_counter()
        scan.scan(_n(body))
        elapsed = time.perf_counter() - start
        assert elapsed < 10.0, f"took {elapsed:.2f}s on {len(body)} characters"


# References after a bare colon (runcove-5t3oj.196): three narrow forms are not leaked values;
# a scheme alone never is one (`scan._REFERENCE`).
_REFERENCES = [
    "op://Private/db-prod-2/password",
    "op://Private/db-prod-2/section.1/password",
    "op://vault1/item/field",
    "process.env.DB_PW2",
    "process.env._DB_PW2",
    "vault://secret/data/db2#password",
    "vault:secret/data/db2#password",
    "vault:secret/data/db2#password#12",
    "vault://secret2/db",
]


@pytest.mark.parametrize("ref", _REFERENCES)
@pytest.mark.parametrize(
    "form",
    [
        "~P~: {r}",
        "~U~: {r}",
        "DB_~U~:   {r}",
        '"~P~": "{r}"',
        "~P~: '{r}'",
        "~P~: {r}\n",
        "~P~: {r}\nnext: line",
        "~P~: {r}  # the vault entry",
        "~P~: {r},",
        '{{"~P~": "{r}", "user": "u"}}',
        "{{~P~: {r}}}",
        "<pre>~P~: {r}</pre>",
        "<td>~P~:</td><td>{r}</td>",
        "<td>~P~: {r}</td>",
        "~P~:&nbsp;{r}",
    ],
)
def test_a_reference_after_a_bare_colon_is_not_refused(form, ref):
    body = _n(form.format(r=ref))
    # the same line with a real value fires, so the form is one the shape reads
    assert "password_colon_value" in [
        f.shape for f in scan.scan(_n(form.format(r=_COLON_VALUE)))
    ]
    assert scan.scan(body) == []


@pytest.mark.parametrize(
    "value",
    [
        # a scheme that carries a credential, or is not one of the three
        "https://user:pass2026@host/x",
        "postgres://u:p4ss2026@db/x",
        "op://user:pw2@vault/item/field",
        "op://vault/item/fi@eld2",
        "vault://user:pw2026@host/secret/db",
        "vault://host:8200/secret/db2",
        "vault:v1:Xk9fakeNotReal1abc==",
        "vault:secret2",
        "vault://secret2/db#",
        "vault://secret2/db#key#1234567",
        "s3cr3t://vault/item/field",
        "ssh://git@host2/repo",
        # the wrong number of names, a name that is too long, an empty name
        "op://vault1/item",
        "op://vault1/a/b/c/d",
        "op://vault1//field",
        "op://" + "a" * 64 + "1/b/c",
        "op://vault1/item/field/",
        "process.env.-9",
        "process.env.2DB",
        "process.env." + "A" * 64 + "1",
        "process.env.DB_PW2.length",
        "process.env.DB_PW2[0]",
        # a reference followed by more text, or a prefix glued to a real value
        "op://vault1/item/field,hunter2isnotreal99",
        "op://vault1/item/field;hunter2isnotreal99",
        "op://vault1/item/fieldhunter2isnotreal99!",
        "op://vault1/item/field?x=hunter2",
        "op://vault1/item/field#hunter2isnotreal99",
        "op://vault1/item/field%20hunter2isnotreal99",
        "op://vault1/item/field|hunter2isnotreal99",
        "op://vault1/item/field||hunter2isnotreal99",
        "op://vault1/item/field@host2",
        "process.env.DB_PW2||hunter2isnotreal99",
        "process.env.DB_PW2+hunter2isnotreal99",
        "process.env.DB_PW2\\hunter2isnotreal99",
        "process.env.DB_PW2!hunter2isnotreal99",
        "vault:secret/db2#password@host",
        "vault:secret/db2hunter2isnotreal99!@",
        "op://vault1/item/field" + "9" * 200,
        # the scheme words are lowercase ASCII only
        "OP://vault1/item/field",
        "Op://vault1/item/field",
        "oP://vault1/item/field",
        "Process.env.DB_PW2",
        "process.ENV.DB_PW2",
        "PROCESS.ENV.DB_PW2",
        "Vault://secret/data/db2",
        "VAULT:secret/data/db2",
        "\u043ep://vault1/item/field",  # Cyrillic o
        "op\u2236//vault1/item/field",  # ratio sign for the colon
        "op:\u2215/vault1/item/field",  # division slash
        "vault1:secret/data/db2",
        "pr\u043ecess.env.DB_PW2",
        "process\u2024env.DB_PW2",  # one dot leader
        "\u212aault:secret/data/db2",  # Kelvin sign
        "op://vault1/it\u0435m/field",  # a non-ASCII name
        "op://vault1/item/field\u200b",
        "op://vault1/item/field\u00a0x9",
    ],
)
def test_a_value_that_is_not_a_whole_reference_after_a_bare_colon_is_still_refused(
    value,
):
    for form in ("~P~: {v}", '"~P~": "{v}"', "~P~: '{v}'", "DB_~U~: {v}"):
        found = [f.shape for f in scan.scan(_n(form.format(v=value)))]
        # the value holds a digit or a symbol and is 8 characters or more, so the shape reads it;
        # only the three whole references above are excused
        assert "password_colon_value" in found, (form, value)


@pytest.mark.parametrize(
    "tail",
    [
        ' || "hunter2isnotreal99"',
        " || 'hunter2isnotreal99'",
        ' ?? "hunter2isnotreal99"',
        ",hunter2isnotreal99",
        '" + "hunter2isnotreal99',
        " hunter2isnotreal99",
        "&hunter2isnotreal99",
        '"hunter2isnotreal99',
    ],
)
@pytest.mark.parametrize("ref", ["op://vault1/item/field", "process.env.DB_PW2"])
def test_a_reference_with_a_hard_coded_fallback_after_it_is_refused(tail, ref):
    body = _n("~P~: " + ref + tail)
    assert "password_colon_value" in [f.shape for f in scan.scan(body)]


@pytest.mark.parametrize(
    "body",
    [
        # a tail glued after a closing bracket, a comma or a quote
        "~P~: op://a1/b/c)Hunter2fakeNotReal9",
        "~P~: op://a1/b/c]Hunter2fakeNotReal9",
        "~P~: op://a1/b/c}Hunter2fakeNotReal9",
        "~P~: op://a1/b/c,]Hunter2fakeNotReal9",
        "~P~: op://a1/b/c),Hunter2fakeNotReal9",
        "~P~: 'op://a1/b/c)Hunter2fakeNotReal9'",
        "~P~: 'op://a1/b/c]Hunter2fakeNotReal9'",
        "~P~: process.env.X)Hunter2fakeNotReal9",
        "~P~: process.env.X1]Hunter2fakeNotReal9",
        "~P~: vault:a/b}Hunter2fakeNotReal9",
        "~P~: vault:a1/b)Hunter2fakeNotReal9",
        # a second password hidden in the same run
        "~P~:op://a/b/c,~P~:Hunter2fakeNotReal9",
        "~P~: op://a1/b/c,Xk9fakeSecretValue123:",
        "~P~: op://a1/b/c;Xk9fakeSecretValue123:",
        "~P~: process.env.X1,Xk9fakeSecretValue123:",
        "~P~: vault:a1/b,Xk9fakeSecretValue123:",
        "~P~: op://a1/b/c),Xk9fakeSecretValue123:",
        "~D~:op://a/b/c,~D~:Hunter2fakeNotReal9",
        "~P~:op://a/b/c,~P~:<b></b>Hunter2fakeNotReal9",
        "~P~:process.env.X1,~P~:Hunter2fakeNotReal9",
        # tags deleted in the text view join what they separated
        "<tr><td>~P~: op://Private/db/password</td><td>deadbeefcafe0123456789abcdef</td></tr>",
        "<li>~P~: process.env.DB_PW</li><li>Hunter2fakeNotReal9</li>",
        "<li>~P~: vault:secret/db</li><li>Hunter2fakeNotReal9</li>",
        "<p>~P~: op://Private/db/password</p><p>Hunter2fakeNotReal9</p>",
        "~P~: op://a1/b/c<br>Hunter2fakeNotReal9",
        "~P~: op://a1/b/c<!-- -->Hunter2fakeNotReal9",
        "<td>~P~:</td><td>op://a1/b/c</td><td>Hunter2fakeNotReal9</td>",
        "~P~:&nbsp;op://a1/b/c<i></i>Hunter2fakeNotReal9",
    ],
)
def test_a_reference_with_text_glued_on_in_any_view_is_still_refused(body):
    assert "password_colon_value" in [f.shape for f in scan.scan(_n(body))]


def test_a_reference_joined_in_the_text_view_is_not_excused_by_another_one_elsewhere():
    body = _n("<p>op://a1/b/c</p><p>~P~: op://a1/b/c</p><p>Hunter2fakeNotReal9</p>")
    assert "password_colon_value" in [f.shape for f in scan.scan(body)]


def test_collecting_the_references_of_the_raw_view_obeys_the_deadline():
    view = "op://a/b/c " * 5000
    expired = scan._Deadline(-1.0, 30.0)
    with pytest.raises(scan.ScanTimeout):
        scan._raw_references(view, expired)
    assert scan._raw_references(view, scan._Deadline(10.0, 30.0)) == {"op://a/b/c"}


def test_a_reference_does_not_excuse_the_next_password_on_the_line():
    body = _n("~P~: op://vault1/item/field ~P~: " + _COLON_VALUE)
    assert "password_colon_value" in [f.shape for f in scan.scan(body)]


def test_the_reference_check_reads_the_original_case_not_the_lowered_copy():
    # the shape is searched in a lowered copy of the page; the reference is read in the original
    assert scan.scan(_n("~P~: op://vault1/item/field")) == []
    assert scan.scan(_n("~P~: OP://VAULT1/ITEM/FIELD")) != []


def test_the_reference_shape_stays_linear_on_hostile_bodies():
    mib = 1024 * 1024
    for body in (
        "~P~: op://" * (mib // 10),
        "~P~: op://a/b/c " * (mib // 16),
        "~P~: op://" + "a/" * (mib // 2),
        "~P~: op://" + "a" * mib,
        "~P~: op://" + "a-" * 32 + "/" + "b" * mib,
        "~P~: process.env." + "A" * mib,
        "~P~: process.env.A" * (mib // 17),
        "~P~: vault://" + "a/" * (mib // 2),
        "~P~: vault:a/b#" * (mib // 15),
        "~P~: vault:a/b" + "#1" * (mib // 2),
        ("~P~: op://" + "a" * 63 + "/") * (mib // 74),
        "~P~: op://a/b/c" + " " * mib + "x",
        "~P~: op://a/b/c" + ',"' * (mib // 2),
        '~P~: "op://a/b/c' + '"' * mib,
    ):
        start = time.perf_counter()
        scan.scan(_n(body))
        elapsed = time.perf_counter() - start
        assert elapsed < 10.0, f"took {elapsed:.2f}s on {len(body)} characters"


_CRED = "Xk9fakeNotReal1"


@pytest.mark.parametrize(
    "name", ["~T~", "~E~", "~P~", "~D~", "~U~", "DB_~T~", "API_~U~"]
)
@pytest.mark.parametrize(
    "form",
    [
        "{n} = {v}",
        "{n}   =   {v}",
        "{n}\t=\t{v}",
        "{n} := {v}",
        "{n}: str = {v}",
        "{n}: Optional[str] = {v}",
        "{n} : str = {v}",
        '{n} = "{v}"',
        "{n} = '{v}'",
        '{n} = b"{v}"',
        '{n} = r"{v}"',
        '"{n}" = "{v}"',
        "'{n}' = '{v}'",
        '{n}: str = "{v}"',
        '{n}: &str = "{v}"',
        '{n} => "{v}"',
        '{n} == "{v}"',
        "<pre>{n} = {v}</pre>",
        "{n} =&nbsp;{v}",
        "{n} ＝ {v}",
        '"{n}" ＝ "{v}"',
        "{n}: str ＝ {v}",
    ],
)
def test_a_spaced_quoted_or_typed_credential_with_a_credential_shaped_value_is_refused(
    name, form
):
    found = [f.shape for f in scan.scan(_n(form.format(n=name, v=_CRED)))]
    assert "credential_field_value" in found or "credential_fullwidth_equals" in found


@pytest.mark.parametrize("name", ["~T~", "~E~", "~P~", "~D~"])
@pytest.mark.parametrize(
    "body",
    [
        "{n} = None",
        "{n} = null",
        "{n} = true",
        "{n} = requested",  # letters only
        "{n} = request.args",
        "{n} = request.form[1]",
        "{n} = tokens[0]",
        "{n} = self.tok2",
        "{n} = os.environ.get(KEY1)",
        "{n} = secrets.token_hex(16)",
        "{n} = gen_value(12)",
        "{n} = $VALUE1",
        "{n} = ${{VALUE1}}",
        "{n} = {{{{ value1 }}}}",
        "{n} = <VALUE1>",
        "{n} = &lt;VALUE1&gt;",
        "{n} = xxxxxxxxxx",
        "{n} = ********",
        "{n} = changeme",
        "{n} = REDACTED",
        '{n} = "${{VALUE1}}"',
        '{n} = "$VALUE1x"',
        '{n} = "<VALUE1x>"',
        "{n} = s3cr3t",  # seven characters
        "{n} =",
        "{n}\n= Xk9fakeNotReal1",  # a line break is not a gap
        "{n}: str",
        "{n}: Optional[str] = None",
        "{n}: str = os.environ[KEY1]",
        "{n}: required",
        "{n} is = Xk9fakeNotReal1",
        "{n}less = Xk9fakeNotReal1",
        "csrf_{n} = None",
        "next_{n} = request.args[1]",
        "{n} += Xk9fakeNotReal1",
        "{n} ＝ None",
        "{n} ＝ requested",
        "{n} ＝ ${{VALUE1}}",
    ],
)
def test_code_that_names_a_credential_without_a_credential_shaped_value_is_not_refused_by_the_spaced_shape(
    name, body
):
    found = [f.shape for f in scan.scan(_n(body.format(n=name)))]
    assert "credential_field_value" not in found
    assert "credential_fullwidth_equals" not in found


def test_the_spaced_shape_is_a_second_net_for_the_names_it_shares_with_the_unspaced_ones():
    # the unspaced `tok` + `en=` shape is unchanged: any non-placeholder value is refused
    assert [f.shape for f in scan.scan(_n("~T~=requested"))] == ["token_assignment"]
    assert [f.shape for f in scan.scan(_n("~E~=requested"))] == ["secret_assignment"]


def test_a_spaced_credential_finding_never_carries_the_value():
    for body in (_n(f"~T~ = {_CRED}"), _n(f"~T~ ＝ {_CRED}")):
        assert _CRED not in repr(scan.scan(body))


def test_the_spaced_and_fullwidth_shapes_stay_linear_on_hostile_bodies():
    mib = 1024 * 1024
    for body in (
        "~T~:" * (mib // 4),
        "~T~ = " * (mib // 8),
        "~T~: " + "a" * 40 + " " * mib,
        "~T~:" + " " * mib + "=",
        "~T~ = " + "a" * 127 + "1" + "a" * mib,
        "~T~ =" + "9" * mib,
        ("~T~ = " + "a" * 126 + " ") * (mib // 133),
        "~T~ = 1" * (mib // 8),
        "~T~ =1" * (mib // 7) + "(",
        ("~T~ = " + "a1" * 4000 + "(") * 100,
        ("~T~: " + "a" * 41 + "=") * (mib // 48),
        "~T~: " + "a b " * (mib // 4),
        "~T~\"'" * (mib // 6),
        "~E~ ＝ " * (mib // 8),
        "~T~: a" + "&" * mib,
        "~T~ = b" * (mib // 8),
        "~P~: " + "A, " * (mib // 3),
    ):
        start = time.perf_counter()
        scan.scan(_n(body))
        elapsed = time.perf_counter() - start
        assert elapsed < 10.0, f"took {elapsed:.2f}s on {len(body)} characters"


@pytest.mark.parametrize("name", ["~T~", "~E~", "~P~"])
@pytest.mark.parametrize(
    "form",
    [
        'const {n}: &\'static str = "{v}";',  # Rust, a lifetime in the type
        '{n}: std::string::String = "{v}"',  # a path in the type
        '{n}?: string = "{v}"',  # TypeScript optional
        'private {n}!: string = "{v}"',  # definite assignment
        '{n} = """{v}"""',
        "{n} = '''{v}'''",
        '{n} = @"{v}"',  # C# verbatim
        '{n} = u8"{v}"',  # C++ prefixes
        '{n} = L"{v}"',
        '{n} ＝ u8"{v}"',
        "{n} = rb'{v}'",
        'config["{n}"] = "{v}"',  # a quoted name in an index
        "os.environ['API_{n}'] = '{v}'",
        "$config['{n}'] = '{v}';",
        "{n} === {v}",
        "{n}: = {v}",
        "{n}: str = {v}",
    ],
)
def test_the_typed_prefixed_and_indexed_forms_are_refused(name, form):
    found = [f.shape for f in scan.scan(_n(form.format(n=name, v=_CRED)))]
    assert "credential_field_value" in found or "credential_fullwidth_equals" in found


@pytest.mark.parametrize("name", ["~T~", "~E~", "~P~"])
@pytest.mark.parametrize(
    "body",
    [
        "creation{n} = 1644442601",  # a number is not a credential
        "{n} = 12345678",
        "package {n}: machine=laptop-1 office=api",  # log prose, no spaces round the sign
        "{n}: machine=laptop-1",
        '    "per_{n} = 4\\nallow"',  # an escaped line break is not part of a value
        "{n} = 12345678\\n",  # all digits, then an escaped line break
        "{n} = abc\\defghi1",  # the backslash ends a run of fewer than 8
        "{n} = rf'(?:abc123xyz)'",  # a regex literal
        '{n} = "(?:abc123xyz)"',
        '{n} = """(?:abc123xyz)"""',
        "{n} = abcdefg",
        '{n} = "abcdefg"',  # seven characters
        "{n} = a1bbbbb",
        "{n}: " + "A" * 41 + " = {v}",  # the type is over 40 characters
        "{n} = " + "a" * 128 + "1",  # the only digit is the 129th character
        '{n} = "' + "a" * 128 + '1"',
        "{n} = 12345678.",  # all digits, then a full stop
        "{n} = 12345678...",
        "{n} = self.tok2.x",
        "{n} = request.args",
        "{n} = abcdefgh.",  # no digit or symbol
        "{n} = abcdefg1.x",  # a dotted value is still no value
        "{n} = abcdefg1.x1",
        "{n} = abcdefg1._x",
        '{{"cell": "{n} = \\\\"&lt;your-token-1&gt;\\\\""}}',  # an escaped quoted placeholder
        '{n} = \\"&lt;your-token-1&gt;\\"',
        '{{"cell": "{n} = \\"$VALUE1\\""}}',
        '{{"cell": "{n} = \\"${{X}}\\""}}',
    ],
)
def test_prose_numbers_and_regex_literals_are_not_refused_by_the_spaced_shape(
    name, body
):
    found = [f.shape for f in scan.scan(_n(body.format(n=name, v=_CRED)))]
    assert "credential_field_value" not in found
    assert "credential_fullwidth_equals" not in found


@pytest.mark.parametrize("name", ["~T~", "~E~", "~P~"])
@pytest.mark.parametrize(
    "body",
    [
        "{n} = a1bbbbbb",  # eight characters
        '{n} = "a1bbbbbb"',
        "{n}: " + "A" * 40 + " = {v}",  # a type of 40 characters
        "{n} = " + "a" * 127 + "1",  # the digit is the 128th character
        '{n} = "' + "a" * 127 + '1"',
        "{n} == {v}",
        "{n} === {v}",
        "{n}: = {v}",
        "{n} => {v}",
        "per_{n} = abcdefg1\\nallow",  # a backslash right after the value does not hide it
        '{{"env": "API_{n} = Xk9fakeNotReal1\\nDEBUG = 1"}}',
        '"{n} = Xk9fakeNotReal1\\r\\n"',
        '<script>x="{n} = Xk9fakeNotReal1&a"</script>',
        "{n} = Xk9fakeNotReal1\\nfoo",
        "Set {n} = Xk9fakeNotReal1.",  # a sentence's full stop does not hide it
        "Set {n} = Xk9fakeNotReal1...",
        "Set {n} = Xk9fakeNotReal1. Then",
        "{n} = Xk9fakeNotReal1.\\n",  # a literal backslash and n after the full stop
        "({n} = Xk9fakeNotReal1.)",
        "{n} = Xk9fakeNotReal1.,",
        "{n} = Xk9fakeNotReal1.;",
        "{n} = Xk9fakeNotReal1.`",
        "[{n} = Xk9fakeNotReal1.]",
        '{{"cell": "{n} = b\\"Xk9fakeNotReal1\\""}}',  # a prefix before an escaped quote
        '{{"cell": "{n} = f\\"Xk9fakeNotReal1\\""}}',
        '{{"cell": "{n} = \\\\"Xk9fakeNotReal1\\\\""}}',  # an escaped backslash before the quote
        '{{"cell": "API_{n} = \\"Xk9fakeNotReal1\\"\\n"}}',  # quotes escaped in a JSON string
        '{{"cell": "{n} = \\\'Xk9fakeNotReal1\\\'"}}',
        '{{"cell": "{n} = \\"\\"\\"Xk9fakeNotReal1\\"\\"\\""}}',
    ],
)
def test_the_bounds_of_the_spaced_shape_hit_side(name, body):
    found = [f.shape for f in scan.scan(_n(body.format(n=name, v=_CRED)))]
    assert "credential_field_value" in found


def test_the_hostile_bodies_scaled_to_the_largest_page_stay_inside_the_scan_bound():
    # one MiB of each, scaled to the largest body the service stores, on the thread's own CPU
    # time (what the scan bound counts): the look-ahead once retried at every `=` count and
    # prefix, 16 s for the ASCII body and 14 s for the fullwidth one at 8 MiB
    from ream import store

    mib = 1024 * 1024
    for unit in ("~T~===rb", "~T~＝＝＝rb", "~E~=>rb", "~T~: a=rb", "~T~ = a1bbbbbb\\"):
        body = _n(unit) * (mib // len(unit))
        began = time.thread_time()
        scan.scan(body)
        scaled = (time.thread_time() - began) * (store.MAX_BODY_BYTES / len(body))
        assert scaled < scan.SCAN_CPU_SECONDS, (
            f"{unit!r}: {scaled:.1f}s at the largest body"
        )


def test_a_page_of_several_views_stays_inside_the_scan_bound():
    # a page that splits into several views (escaped, entity-coded, fullwidth) costs about three
    # times one view; the hostile units are repeated with an entity and an escaped-quote tail so
    # that every view is long. Scaled to the largest stored body on the thread's own CPU time.
    from ream import store

    mib = 1024 * 1024
    for unit in (
        '~T~ = a1bbbbbb\\"&amp;lt;&#61;',
        '~T~ ＝ a1bbbbbb.&amp;#x3d;\\"',
        '~E~ = \\"a1bbbbbb.&amp;',
    ):
        body = _n(unit) * (mib // len(unit))
        began = time.thread_time()
        scan.scan(body)
        scaled = (time.thread_time() - began) * (store.MAX_BODY_BYTES / len(body))
        assert scaled < scan.SCAN_CPU_SECONDS, (
            f"{unit!r}: {scaled:.1f}s at the largest body"
        )


def test_the_trailing_full_stop_and_escaped_quote_bodies_stay_linear():
    mib = 1024 * 1024
    for body in (
        "~T~ = a1bbbbbb." * (mib // 15),
        "~T~ = a1bbbbbb" + "." * mib,
        "~T~ = a1bbbbbb" + ".)" * (mib // 2),
        "~T~ = b" + '\\\\"' * (mib // 3),
        "~T~ = " + "a" * 127 + "1" + "." * mib,
        "~T~ = 1" + "." * mib,
        ('~T~ = \\"') * (mib // 9),
        "~T~ = " + '\\"' * (mib // 2),
        "~E~ ＝ " + '\\"' * (mib // 2),
    ):
        start = time.perf_counter()
        scan.scan(_n(body))
        elapsed = time.perf_counter() - start
        assert elapsed < 10.0, f"took {elapsed:.2f}s on {len(body)} characters"


def test_an_invisible_character_does_not_excuse_a_real_looking_named_value():
    # `_is_placeholder` strips invisible characters from a named value; a real-looking value
    # with one in it (or before it) is still refused
    for body in (
        "~T~ = \u200bXk9fakeNotReal1",
        "~T~ = Xk9fake\u200bNotReal1",
        '~T~ = "\u200bXk9fakeNotReal1"',
    ):
        found = [f.shape for f in scan.scan(_n(body))]
        assert "credential_field_value" in found, body


def test_header_shapes_cost_no_page_length_copy():
    # A page with "begin" in it once built four more page-length strings. The peak with the
    # word must stay near the peak without it (the same page, one letter changed).
    import tracemalloc

    def peak(word: str) -> int:
        body = "\U0001f600 &amp; " + word + "\n" + ("x" * 79 + "\n") * 13_000
        tracemalloc.start()
        try:
            scan.scan(body)
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    size = 13_000 * 80
    assert peak("begin") <= peak("bagin") + size, (
        "a header word built page-length copies"
    )


@pytest.mark.parametrize(
    "body",
    [
        "PrivateKey = ${A\nB}",
        "PrivateKey = {{ a\n }}",
        "PresharedKey = ${A\nB} begin",
        "<p>PresharedKey = {{ a\n }}</p>",
    ],
    ids=[
        "private dollar",
        "private braces",
        "preshared dollar",
        "preshared braces in a tag",
    ],
)
def test_an_assignment_with_a_split_value_is_still_read_with_its_line_breaks(body):
    # a value split over lines is a placeholder only when its own line break is a space,
    # so the views with their line breaks stay searched for these shapes
    found = [f.shape for f in scan.scan(body)]
    assert any(shape.endswith("_key_field") for shape in found)


# --- a header that markup, a reference or an unusual character runs through -----------------

_HEADERS = [
    ("RSA PRIVATE KEY", "rsa_private_key_header"),
    ("OPENSSH PRIVATE KEY", "openssh_private_key_header"),
    ("PGP PRIVATE KEY BLOCK", "pgp_private_key_header"),
    ("EC PRIVATE KEY", "ec_private_key_header"),
    ("PRIVATE KEY", "private_key_header"),
    ("ENCRYPTED PRIVATE KEY", "private_key_header"),
]
_HEADER_IDS = [words for words, _ in _HEADERS]


def _shapes(body: str) -> list[str]:
    return [f.shape for f in scan.scan(body)]


@pytest.mark.parametrize(("words", "shape"), _HEADERS, ids=_HEADER_IDS)
@pytest.mark.parametrize(
    "gap",
    [
        " <!-- a>b --> ",
        " <!----> ",
        " <!-- a>b --!> ",
        " <!--\n>\n--> ",
        ' <b title=">"></b> ',
        " <b title='>'></b> ",
        ' <b title="a > b" class=x></b> ',
        ' <b data-x = ">" ></b> ',
        ' <i title="<">',
        ' <img alt="<b>">',
    ],
    ids=[
        "comment",
        "empty comment",
        "comment closed by --!>",
        "comment over lines",
        "double-quoted >",
        "single-quoted >",
        "quoted > among attributes",
        "spaced equals",
        "quoted <",
        "quoted tag",
    ],
)
def test_a_header_split_by_a_comment_or_a_quoted_attribute_with_a_bracket_is_caught(
    words, shape, gap
):
    head, _, rest = words.partition(" ")
    body = f"<p>-----BEGIN{gap}{words}-----</p>"
    assert shape in _shapes(body)
    # and between the words of the header itself
    if rest:
        assert shape in _shapes(f"<p>-----BEGIN {head}{gap}{rest}-----</p>")


@pytest.mark.parametrize(
    "body",
    [
        "<p>a &lt; b and c &gt; d</p>",
        "<p>if (a < b) { x = 1 } else { y = 2 > 1 }</p>",
        '<a title="x>y" href="/a">text</a><p>-----BEGIN CERTIFICATE-----</p>',
        "<!-- a note about > things --><p>hello</p>",
        "<!-- -----BEGIN CERTIFICATE ----- --><p>BEGIN</p><p>RSA</p>",
        "<input value=\"plain\" placeholder='plain' title=plain>",
        "<p>5 < 6 and 7 > 6</p>\n<p>BEGIN</p>\n<p>PUBLIC KEY</p>",
        '<b title="">a</b><!--->b<!-->c',
    ],
)
def test_ordinary_markup_with_brackets_and_quotes_is_still_clean(body):
    assert scan.scan(body) == []


def test_an_unterminated_comment_or_quote_does_not_hide_a_later_header():
    # A browser shows nothing after an unclosed comment; the scanner still reads it.
    assert "rsa_private_key_header" in _shapes(
        "<!-- never closed <p>BEGIN</p><p>RSA PRIVATE KEY</p>"
    )
    assert "rsa_private_key_header" in _shapes(
        '<b title="never closed><p>BEGIN</p><p>RSA PRIVATE KEY</p>'
    )


@pytest.mark.parametrize(
    "body",
    [
        "<!--" * 400_000,
        '<a "' * 400_000,
        "<a '" * 200_000 + '<a "' * 200_000,
        '<a title="' * 300_000,
        "<a x=" * 400_000,
        "<!-- --> <a x='" * 150_000,
    ],
    ids=["comments", "double quotes", "mixed quotes", "values", "equals", "mixed"],
)
def test_unterminated_markup_is_scanned_in_linear_time(body):
    # The thread's own CPU time, as the other time bounds here: wall time on a busy runner
    # measured 5.7 s for "mixed" (main run 142610), while a quadratic scan takes minutes.
    start = time.thread_time()
    scan.scan(body)
    assert time.thread_time() - start < 5


def test_a_header_found_through_a_comment_is_on_the_line_it_starts_on():
    body = "one\ntwo\n<p>-----BEGIN <!-- a>\nb\n--> RSA PRIVATE KEY-----</p>\nfive"
    assert {f.line for f in scan.scan(body)} == {3}
    assert "rsa_private_key_header" in _shapes(body)


# (b) character references inside an attribute value

_ATTRS = ["value", "placeholder", "title", "alt", "aria-label", "data-x"]


@pytest.mark.parametrize(("words", "shape"), _HEADERS, ids=_HEADER_IDS)
@pytest.mark.parametrize(
    "gap",
    ["&#32;", "&nbsp;", "&#10;", "&#x20;", "&#9;", "&Tab;", "&NewLine;", "&ensp;"],
)
def test_a_reference_between_the_words_of_a_header_in_an_attribute_value_is_caught(
    words, shape, gap
):
    value = "-----BEGIN" + gap + words.replace(" ", gap) + "-----"
    body = f'<input value="{value}">'
    assert shape in _shapes(body)


@pytest.mark.parametrize(("words", "shape"), _HEADERS, ids=_HEADER_IDS)
@pytest.mark.parametrize("attr", _ATTRS)
@pytest.mark.parametrize("quote", ['"', "'", ""], ids=["double", "single", "bare"])
def test_a_header_with_a_reference_in_any_attribute_value_is_caught(
    words, shape, attr, quote
):
    # an unquoted value cannot hold a space; its words are joined by references alone
    text = words.replace(" ", "&#32;" if quote == "" else " ")
    body = f"<input {attr}={quote}-----&#66;EGIN&#32;{text}-----{quote}>"
    assert shape in _shapes(body)


@pytest.mark.parametrize(
    "value",
    [
        "-----BEGIN&#32;RSA PRIVATE KEY-----",
        "-----BEGIN&nbsp;RSA PRIVATE KEY-----",
        "-----BEGIN&#10;RSA PRIVATE KEY-----",
        "-----&#66;EGIN RSA PRIVATE KEY-----",
        "-----BEGIN RSA&#x20;PRIVATE&#32;KEY-----",
        "-----BEGIN&shy; RSA PRIVATE KEY-----",
    ],
)
def test_the_named_attribute_examples_are_caught(value):
    assert "rsa_private_key_header" in _shapes(f'<input value="{value}">')


def test_a_header_in_an_attribute_value_is_on_the_line_of_the_value():
    body = 'a\n<input\n class=x\n value="-----BEGIN&#32;RSA PRIVATE KEY----->">\nz'
    assert {f.line for f in scan.scan(body)} == {4}
    assert "rsa_private_key_header" in _shapes(body)
    body = 'a\n<input value="x\ny\n-----BEGIN&#32;RSA PRIVATE KEY-----">\nz'
    assert {f.line for f in scan.scan(body)} == {4}
    assert "rsa_private_key_header" in _shapes(body)


def test_an_attribute_value_does_not_come_between_the_pieces_of_a_split_token():
    # the tag is deleted and the text either side glued, whatever its attributes say
    assert "aws_access_key_id" in _shapes('AKIA<b title="zz&amp;">IOSFODNN7EXAMPLE</b>')
    assert "aws_access_key_id" in _shapes('AKIA<b title="é">IOSFODNN7EXAMPLE</b>')


@pytest.mark.parametrize(
    "body",
    [
        '<a href="/x?a=1&amp;b=2" title="Tom &amp; Jerry">go</a>',
        '<input value="&#32;" placeholder="&nbsp;&lt;name&gt;">',
        '<p title="caf&eacute; &mdash; menu">x</p>',
        '<b title="BEGIN">a</b><i title="RSA">b</i><u title="PRIVATE KEY">c</u>',
    ],
)
def test_ordinary_attribute_values_with_references_stay_clean(body):
    assert scan.scan(body) == []


# (c) characters that draw nothing between the letters of a header


_NEW_INVISIBLES = [
    chr(code)
    for code in (
        0x200E,
        0x200F,
        0x034F,
        0x2062,
        0xFE0F,
        0x180E,
        0x2061,
        0x2063,
        0x2064,
        0x061C,
        0x202A,
        0x202E,
        0x2066,
        0x2069,
        0x206A,
        0x180B,
        0xFE00,
        0x3164,
        0xFFA0,
        0x115F,
        0x17B4,
        0xE0001,
        0xE0041,
        0xE0100,
    )
]


@pytest.mark.parametrize(("words", "shape"), _HEADERS, ids=_HEADER_IDS)
@pytest.mark.parametrize(
    "char", _NEW_INVISIBLES, ids=[f"U+{ord(c):04X}" for c in _NEW_INVISIBLES]
)
def test_an_invisible_character_in_or_between_header_words_is_stripped(
    words, shape, char
):
    head, _, rest = words.partition(" ")
    assert shape in _shapes(f"<p>-----BEGIN{char} {words}-----</p>")
    assert shape in _shapes(f"<p>-----BEGIN {head[0]}{char}{head[1:]} {rest}-----</p>")
    assert shape in _shapes(f"<p>-----BEG{char}IN {words}-----</p>")


@pytest.mark.parametrize(("words", "shape"), _HEADERS, ids=_HEADER_IDS)
@pytest.mark.parametrize("ref", ["&lrm;", "&rlm;", "&#8206;", "&#x200F;", "&#x34f;"])
def test_a_reference_to_an_invisible_character_in_a_header_is_stripped(
    words, shape, ref
):
    body = f"<p>-----BEGIN{ref} {words.replace(' ', ref + ' ', 1)}-----</p>"
    assert shape in _shapes(body)
    body = f'<input value="-----BEGIN{ref} {words}----->">'
    assert shape in _shapes(body)


def _format_characters() -> list[str]:
    import unicodedata

    return [
        chr(code) for code in range(0x110000) if unicodedata.category(chr(code)) == "Cf"
    ]


def test_every_format_character_is_stripped():
    # Cf is what a font draws nothing for; the list is written out, so a Unicode
    # update that adds one fails here and not on a page.
    missing = [c for c in _format_characters() if not scan._INVISIBLE_RE.fullmatch(c)]
    assert missing == [], [f"U+{ord(c):04X}" for c in missing]


def test_the_invisible_list_holds_no_space_character():
    for char in scan._INVISIBLE:
        assert not char.isspace(), hex(ord(char))
        assert scan._INVISIBLE_RE.fullmatch(char)


def test_stripping_invisibles_leaves_ordinary_non_ascii_text_alone():
    text = "café 日本語 \U0001f600 العربية"
    assert scan._text_view(text) == text
    assert scan.scan(f"<p>{text}</p>") == []


# (d) dashes that look like the hyphen of a header line

_DASHES = [
    chr(code)
    for code in (
        0x2010,
        0x2011,
        0x2012,
        0x2013,
        0x2014,
        0x2015,
        0x2212,
        0xFF0D,
        0xFE63,
        0xFE58,
    )
]


@pytest.mark.parametrize(
    "words", ["PRIVATE KEY", "ENCRYPTED PRIVATE KEY"], ids=["pkcs8", "encrypted pkcs8"]
)
@pytest.mark.parametrize("dash", _DASHES, ids=[f"U+{ord(c):04X}" for c in _DASHES])
def test_unicode_dashes_in_a_pkcs8_header_are_read_as_hyphens(words, dash):
    assert "private_key_header" in _shapes(f"<p>{dash * 5}BEGIN {words}{dash * 5}</p>")
    assert "private_key_header" in _shapes(f"<p>-----BEGIN {words}{dash * 5}</p>")
    assert "private_key_header" in _shapes(
        f"<p>{dash}-{dash}-{dash}BEGIN {words}-----</p>"
    )


@pytest.mark.parametrize(
    "words", ["PRIVATE KEY", "ENCRYPTED PRIVATE KEY"], ids=["pkcs8", "encrypted pkcs8"]
)
@pytest.mark.parametrize(
    "ref", ["&hyphen;", "&dash;", "&#8208;", "&#x2011;", "&minus;"]
)
def test_a_reference_to_a_dash_in_a_pkcs8_header_is_read_as_a_hyphen(words, ref):
    assert "private_key_header" in _shapes(f"<p>{ref * 5}BEGIN {words}{ref * 5}</p>")
    assert "private_key_header" in _shapes(
        f'<input value="{ref * 5}BEGIN {words}-----">'
    )


def test_dashes_leave_line_numbers_and_other_text_alone():
    body = "a–b\n—\n<p>-‐-‑-BEGIN PRIVATE KEY-----</p>"
    assert scan.scan(body) == [scan.Finding(shape="private_key_header", line=3)]
    assert scan.scan("<p>pages 3–5 — the end, 2−1 = 1</p>") == []


def test_attribute_values_on_several_lines_are_each_reported_on_their_own_line():
    body = (
        '<p title="a&amp;b">x</p>\n<p title="plain">y</p>\n'
        '<p title="c&#32;d">z</p>\n<p class=k\n title="-----BEGIN&#32;RSA PRIVATE KEY-----">'
    )
    assert {f.line for f in scan.scan(body)} == {5}
    assert "rsa_private_key_header" in _shapes(body)
    body = '<b title="BEGIN&#32;RSA&#32;PRIVATE KEY">\n\n<i title="&amp;">'
    assert {f.line for f in scan.scan(body)} == {1}


def test_a_separator_in_a_value_does_not_make_two_values_one():
    # U+001F ends each value in the attribute view; a literal one is read as a space
    body = '<b title="BEGIN&#32;RSA\x1fPRIVATE KEY">'
    assert "rsa_private_key_header" in _shapes(body)
    body = '<b title="BEGIN&#32;RSA"><i title="PRIVATE KEY&#32;">'
    assert scan.scan(body) == []


# --- where a tag ends is where a browser ends it ---------------------------------------------


@pytest.mark.parametrize(("words", "shape"), _HEADERS, ids=_HEADER_IDS)
@pytest.mark.parametrize(
    "gap",
    [
        '<b a=x=">',
        '<b =">',
        '<b a==">',
        '<b a="x"=">',
        '</ a=">',
        "<b a=x'>",
        "<b a='x'='>",
        "</>",
        '<b a=">">',
        '<b\ta\n=\n">">',
    ],
)
def test_a_quote_that_opens_no_value_does_not_make_a_tag_swallow_visible_text(
    words, shape, gap
):
    # A quote opens a value only straight after an attribute name's `=`; an unquoted value,
    # or a name, runs on through quotes and `=` to the next space or `>`.
    head, _, rest = words.partition(" ")
    gap_ends_at_first_bracket = gap != '<b a=">">' and gap != '<b\ta\n=\n">">'
    body = f'<p>-----BEGIN {gap}{head}<i></i> {rest}-----"></p>'
    if gap_ends_at_first_bracket:
        assert shape in _shapes(body)
    else:
        assert shape in _shapes(f"<p>-----BEGIN {gap}{head} {rest}-----</p>")


def test_a_split_token_after_a_quote_that_opens_no_value_is_still_one_token():
    assert "aws_access_key_id" in _shapes(
        '<p>AKIA<b a=x=">IOSF<i></i>ODNN7EXAMPLE"></p>'
    )
    assert "aws_access_key_id" in _shapes(
        "<p>AKIA<b a='x'='>IOSF<i></i>ODNN7EXAMPLE'></p>"
    )


@pytest.mark.parametrize("quote", ['"', "'"])
@pytest.mark.parametrize("size", [16_000, 100_000])
def test_a_tag_that_never_closes_is_read_in_linear_time(quote, size):
    body = "<a" + f"={quote}<a{quote}" * size + "<"
    start = time.thread_time()
    scan.scan(body)
    assert time.thread_time() - start < 3


@pytest.mark.parametrize(
    "body",
    [
        "<a" + '="<a"' * 20_000 + "<" + "<b>x</b>" * 20_000,
        "<a " + "b=c " * 100_000,
        "<!x" * 200_000,
        "<![CDATA[" * 100_000,
        "</ " * 200_000,
        "<a b" + "<a b='" * 100_000,
    ],
    ids=["tail", "attrs", "bogus", "cdata", "end tag", "single"],
)
def test_other_unclosed_markup_is_read_in_linear_time(body):
    start = time.thread_time()
    scan.scan(body)
    assert time.thread_time() - start < 3


def test_a_scan_of_a_page_of_open_tags_stops_at_the_deadline():
    body = "<b>x</b>" * 600_000
    with pytest.raises(scan.ScanTimeout):
        scan._text_view(body, _past_deadline())


def test_a_tag_that_never_closes_hides_nothing_after_it():
    # the rest of the page is read as the plain tags the old rule read
    body = '<a b="<a x="<a b="<p>BEGIN</p><p>RSA PRIVATE KEY</p>'
    assert "rsa_private_key_header" in _shapes(body)


# CDATA in svg and math is text a browser shows: the markers go, what they hold stays


@pytest.mark.parametrize(
    "body",
    [
        "<svg><text>-----BEGIN <![CDATA[RSA]]><!----><![CDATA[ PRIVATE KEY-----]]></text></svg>",
        "<svg><text>-----BEGIN RSA <![CDATA[PRIVATE KEY]]>-----</text></svg>",
        "<math><mtext><![CDATA[-----BEGIN RSA PRIVATE KEY-----]]></mtext></math>",
        "<svg><text>-----BEG<![CDATA[IN RSA PRIV]]>ATE KEY-----</text></svg>",
        "<svg><text>-----BEGIN <![CDATA[RSA PRIVATE KEY-----</text></svg>",
        "<svg><text>-----BEGIN <![CDATA[ <b>RSA</b> PRIVATE KEY-----]]></text></svg>",
    ],
)
def test_text_inside_cdata_is_read_as_text(body):
    assert "rsa_private_key_header" in _shapes(body)


def test_a_cdata_section_keeps_its_lines():
    body = (
        "a\n<svg><text><![CDATA[x\ny\n-----BEGIN RSA PRIVATE KEY-----]]></text></svg>"
    )
    assert {f.line for f in scan.scan(body)} == {4}


# the dashes: every Unicode dash punctuation, and the look-alikes of a hyphen-minus


def test_every_dash_punctuation_character_and_the_look_alikes_are_read_as_hyphens():
    import unicodedata

    expected = {
        chr(code) for code in range(0x110000) if unicodedata.category(chr(code)) == "Pd"
    } - {"-"}
    expected |= {chr(code) for code in scan._DASH_LOOK_ALIKES}
    assert expected <= set(scan._DASHES), [
        f"U+{ord(c):04X}" for c in expected - set(scan._DASHES)
    ]
    assert "-" not in scan._DASHES


@pytest.mark.parametrize(
    "code", [0x2796, 0x02D7, 0x2500, 0x30FC, 0x207B, 0x208B, 0x2212, 0x1806, 0x301C]
)
def test_the_wider_dashes_read_as_hyphens_in_a_header(code):
    dash = chr(code)
    assert "private_key_header" in _shapes(
        f"<p>{dash * 5}BEGIN PRIVATE KEY{dash * 5}</p>"
    )


# an attribute value is read as text is: what text refuses, a value refuses


@pytest.mark.parametrize(
    "plain, attribute",
    [
        (
            "<p>/sort?by=name&amp;key=title</p>",
            '<a href="/sort?by=name&amp;key=title">x</a>',
        ),
        (
            "<p>Bearer&nbsp;abcdefghijklmnopqrstu</p>",
            '<p title="Bearer&nbsp;abcdefghijklmnopqrstu">x</p>',
        ),
    ],
)
def test_an_attribute_value_is_refused_where_the_same_text_in_the_body_is(
    plain, attribute
):
    assert scan.scan(plain) != []
    assert scan.scan(attribute) != []


# --- review round: one tag's newlines, HTML's own spaces, raw-text elements ---------------------


def test_one_tag_of_very_many_values_is_read_in_linear_time():
    body = "<a" + (" b=&" * 65536)[:262141] + ">"
    start = time.thread_time()
    scan.scan(body)
    assert time.thread_time() - start < 3


def test_a_value_after_newlines_in_its_tag_has_its_own_line():
    body = '<a\nb="x"\n\nc="Bearer&nbsp;abcdefghijklmnopqrstu">'
    assert [f.line for f in scan.scan(body)] == [4]


_AKIA = "AKIA<i></i>IOSFODNN7EXAMPLE"


@pytest.mark.parametrize(
    "opening",
    [
        '<b a=\x0b">',
        '<b a=\x85">',
        '<b a=\u2028">',
        '<b a=\u2029">',
        '<b a=\x1c">',
        '<b a=\x1d">',
        '<b a=\x1e">',
        '<b a=\xa0">',
        '<b\x1ca=">',
        '<b\x0b="">',
        '<b a=\x0b"x>',
        '<b a=\x85"x>',
    ],
)
def test_only_html_spaces_end_a_name_or_open_a_value_when_a_tag_is_read(opening):
    # a browser keeps VT, FS, GS, RS, NEL, LS, PS and NBSP inside a name or an unquoted
    # value, so the quote after one opens nothing and the tag ends at its first `>`
    body = f'{opening}{_AKIA}</b><i title="y">'
    assert "aws_access_key_id" in _shapes(body)


@pytest.mark.parametrize(
    "body",
    [
        '<textarea>Use <a title="</textarea><p>{a}</p><i title="">',
        '<title>Use <a title="</title><p>{a}</p><i title="">',
        '<xmp>Use <a title="</xmp><p>{a}</p><i title="">',
        '<iframe>x <a title="</iframe><p>{a}</p><i title="">',
        'x<script>for(i=0;i<n; s = "x</script><p>{a}</p>"; </script>',
        '<script>var s = "<!--";</script><p>{a}</p><!-- note -->',
        "<style>a{{content:'<!--'}}</style><p>{a}</p><!-- note -->",
        "<textarea><!--</textarea><p>{a}</p><!-- note -->",
        "<title><!--</title><p>{a}</p><!-- note -->",
        '<SCRIPT>"</SCRIPT ><p>{a}</p><i a="',
        '<script type=x>"</script/><p>{a}</p><i a="',
    ],
)
def test_the_content_of_a_raw_text_element_holds_no_markup(body):
    assert "aws_access_key_id" in _shapes(body.format(a=_AKIA))


def test_a_raw_text_element_that_never_ends_reads_to_the_end_of_the_page():
    assert "aws_access_key_id" in _shapes("<script>x <b>" + _AKIA)


def test_the_markup_of_a_page_with_a_script_still_comes_out_as_before():
    body = '<p>-----BEGIN <script></script>RSA<b a="1"> PRIVATE KEY-----</p>'
    assert "rsa_private_key_header" in _shapes(body)


def test_a_page_of_many_tags_after_an_unclosed_comment_stops_at_the_deadline():
    body = "<!--" + "<a &>" * 600_000
    with pytest.raises(scan.ScanTimeout):
        scan._text_view(body, _past_deadline())
    body = "<![CDATA[" + "<a &>" * 600_000
    with pytest.raises(scan.ScanTimeout):
        scan._text_view(body, _past_deadline())


# --- the delta review of the tag reader: five ways a browser hides less than it read ------------
_HIDDEN_KEY = "AKIA<b></b>IOSFODNN7EXAMPLE"


@pytest.mark.parametrize(
    "body",
    [
        # a raw-text end tag is matched in ASCII only: U+017F (long s) is no `s`
        "<script></ſcript><!--</script>{k}<!---->",
        "<style></ſtyle><!--</style>{k}<!---->",
        # a script's double-escaped state is not modelled; the old rule's reading is scanned too
        "<script><!--<script></script><!--</script>{k}<!---->",
        # no raw text inside svg, math or select
        '<svg><style><x a="</style><!--"></x></style></svg>{k}<!---->',
        '<math><mi><style><x a="</style><!--"></x></style></mi></math>{k}<!---->',
        '<select><xmp><x a="</xmp><!--"></select>{k}<!---->',
        '<noscript><x a="</noscript><!--"></x></noscript>{k}<!---->',
        # look-alike dashes make no comment
        "<!‐‐ x>{k} -->",
        "<!-‑ x>{k} -->",
        "\xa0<!‐‐ x>{k} -->",
        # CDATA is a real section only in foreign content
        '<![CDATA[><a title="]]><!--">{k}<!---->',
    ],
)
def test_the_tag_reader_never_hides_what_a_browser_shows(body):
    assert "aws_access_key_id" in _shapes(body.format(k=_HIDDEN_KEY))


def test_the_raw_text_end_tag_is_ascii_only():
    assert scan._RAW_TEXT_END["script"].search("</ſcript>") is None
    assert scan._RAW_TEXT_END["script"].search("</SCRIPT>") is not None


_HEADER = '-----BEGIN RSA <i x=">">PRIVATE KEY-----'


@pytest.mark.parametrize(
    "body",
    [
        # raw text is not assumed inside svg, math or select: the HTML-only view reads markup
        "<svg><style><p>" + _HEADER,
        "<math><style><p>" + _HEADER,
        "<select><xmp></select>" + _HEADER,
        # CDATA in HTML content is a bogus comment that ends at the first `>`
        '<![CDATA[>-----BEGIN RSA <i x="]]>">PRIVATE KEY-----',
    ],
)
def test_a_header_behind_markup_is_found_whatever_the_raw_text_state(body):
    assert "rsa_private_key_header" in _shapes(body)


@pytest.mark.parametrize(
    "tail", [chr(0x200E), chr(0x200E) + "abc", chr(0x200F), chr(0x2062)]
)
def test_the_old_rule_view_keeps_the_characters_the_first_version_kept(tail):
    # the mailgun key's end is a word edge only while the character after it is not stripped
    key = "0123456789abcdef<b></b>0123456789abcdef-01234567-89abcdef"
    assert "mailgun_sending_key" in _shapes(key + tail)


def test_tags_are_read_without_the_dash_rewrite_and_without_raw_text_in_the_html_view():
    body = "<!‐‐ x>" + _HIDDEN_KEY + " -->"
    raw = scan._dashes_as_hyphen(scan._one_line_ending(body))
    markup = scan._markup_view(body)
    # read in the rewritten view the look-alike dashes would open a comment; read in `markup` not
    assert "AKIAIOSFODNN7EXAMPLE" in scan._text_view(raw, None, None, markup)
    assert "AKIAIOSFODNN7EXAMPLE" not in scan._text_view(raw, None, None, None)
    # the HTML-only view: no raw text, CDATA a bogus comment
    svg = '<style><p x=">">K'
    assert scan._detag(svg, None, None, svg, True) == "K"
    assert scan._detag(svg, None, None, svg) == '">K'
    cdata = "<![CDATA[a>b]]>"
    assert scan._detag(cdata, None, None, cdata, True) == "b]]>"
    assert scan._detag(cdata, None, None, cdata) == "a>b"


# --- a key after a placeholder, and the other spellings of a key field (runcove-0cn27.277) ---

_WG = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789AbCdEfG="  # 44 characters, WireGuard-shaped, fake
assert len(_WG) == 44

_PLACEHOLDER_THEN_KEY = [
    "PrivateKey = xxxxxxxx {K}",
    "PrivateKey=REDACTED,{K}",
    "PrivateKey = ${{WG_KEY}} {K}",
    "<p>PrivateKey = <your-key> {K}</p>",
    "PrivateKey = <your-key> {K}",
    "PrivateKey = {{{{ vault_key }}}} {K}",
    "PrivateKey = &lt;your-key&gt; {K}",
    "PresharedKey = xxxxxxxx {K}",
    "password=xxxxxxxx {K}",
    "password=${{PW}} {K}",
    "PrivateKey = xxxxxxxx" + " " * 300 + "{K}",
    "PrivateKey = xxxxxxxx\t{K}",
    "PrivateKey = xxxxxxxx ${{A}} {K}",
    'PrivateKey = xxxxxxxx "{K}"',
]

_OTHER_SPELLINGS = [
    "PrivateKey := {K}",
    "PrivateKey: = {K}",
    "Private Key = {K}",
    "private_key = {K}",
    "private-key = {K}",
    "Preshared Key = {K}",
    "preshared_key = {K}",
    'preshared-key="{K}"',
    '{{"PrivateKey": "{K}"}}',
    '{{"private_key": "{K}"}}',
    "PrivateKey: {K}",
    "PresharedKey: {K}",
    '"PrivateKey" = "{K}"',
    "private_key: '{K}'",
    "| PrivateKey | = | {K} |",
    "| PrivateKey | {K} |",
    "|PrivateKey|{K}|",
    "<dt>PrivateKey</dt><dd>{K}</dd>",
    "<td>PrivateKey</td><td>{K}</td>",
    "PrivateKey ＝ {K}",
    "PrivateKey＝{K}",
    "wg set %i private-key <(echo {K})",
    "wg set wg0 private-key /dev/stdin <<< {K}",
]


@pytest.mark.parametrize("body", _PLACEHOLDER_THEN_KEY + _OTHER_SPELLINGS)
def test_a_wireguard_key_is_refused_however_the_field_is_spelled(body):
    assert scan.scan(body.format(K=_WG)) != []


_PLACEHOLDER_ONLY = [
    "PrivateKey = xxxxxxxx",
    "PrivateKey = ${WG_KEY}",
    "PrivateKey = <your-key>",
    "PrivateKey = <your-key-here-as-a-long-placeholder-name>",
    "PrivateKey=REDACTED",
    "PrivateKey = {{ vault_key }}",
    "PrivateKey = &lt;your-key&gt;",
    "<p>PrivateKey = <your-key></p>",
    "<p>PrivateKey = &lt;your-key&gt; (from the vault)</p>",
    "PrivateKey = xxxxxxxx  # replace with your own key from the vault",
    "PresharedKey = xxxxxxxx",
    "password=xxxxxxxx",
    "password=${PW}",
    "password=<your-password>",
    "password=xxxxxxxx and then some prose about rotating credentials",
    '{"PrivateKey": "xxxxxxxx"}',
    '{"PrivateKey": "<your-key>"}',
    '{"private_key": "${WG_KEY}"}',
    "PrivateKey: xxxxxxxx",
    "PrivateKey: <your-key>",
    "PrivateKey: ${WG_KEY}",
    '"PrivateKey" = "xxxxxxxx"',
    '"PrivateKey" = "<your-key>"',
    "PrivateKey := <your-key>",
    "Private Key = <your-key>",
    "private_key = xxxxxxxx",
    "private-key = ${WG_KEY}",
    "| PrivateKey | = | xxxxxxxx |",
    "| PrivateKey | <your-key> |",
    "<dt>PrivateKey</dt><dd>xxxxxxxx</dd>",
    "PrivateKey ＝ <your-key>",
    "wg set %i private-key <(echo <your-key>)",
    "wg set wg0 private-key /dev/stdin <<< xxxxxxxx",
    "the private key is stored in the vault",
    "Private Key: stored in the vault, never in the repo",
    "Your private key must be kept secret.",
    "| Private key | rotated quarterly by the platform team |",
    "<dt>Private key</dt><dd>kept offline in the safe</dd>",
    "private_key is read from the environment at start-up",
    "the private-key file is mode 0600",
]


@pytest.mark.parametrize("body", _PLACEHOLDER_ONLY)
def test_a_placeholder_alone_or_plain_prose_about_a_key_is_allowed(body):
    assert scan.scan(body) == []


_LONG = 50_000


@pytest.mark.parametrize(
    "body",
    [
        "PrivateKey = xxxxxxxx " * (_LONG // 22),
        "password=xxxxxxxx " * (_LONG // 18),
        "PrivateKey = <a> " * (_LONG // 17),
        "private key " * (_LONG // 12),
        "private_key" + " " * _LONG + "x",
        "private-key:" + " " * _LONG + "x",
        '"PrivateKey"' + " " * _LONG + "x",
        "| PrivateKey |" + " |" * (_LONG // 2),
        "PrivateKey" + "|" * _LONG,
        "PrivateKey" + ":" * _LONG,
        "PrivateKey = xxxxxxxx " + "-" * _LONG,
        "PrivateKey: " + "A" * _LONG,
        "PrivateKey: " + "A B " * (_LONG // 4),
        "<dt>PrivateKey</dt>" + "<dd>" * (_LONG // 4),
        "wg set private-key " + "<(" * (_LONG // 2),
        "private-key " * (_LONG // 12),
    ],
)
def test_the_key_field_shapes_stay_linear_on_a_long_line(body):
    start = time.thread_time()
    scan.scan(body)
    assert time.thread_time() - start < 0.2, body[:30]


# --- the review of the first fix (runcove-0cn27.277) ---

_K = "A" * 43 + "="
_P = "Ab" * 21 + "Q="  # a fake public key
_SHA256 = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"

_REVIEW_REFUSED = [
    "<table>\n  <tr>\n    <td>PrivateKey</td>\n    <td>@K</td>\n  </tr>\n</table>",
    "<dl>\n  <dt>PrivateKey</dt>\n  <dd>@K</dd>\n</dl>",
    '{\n  "PrivateKey":\n    "@K"\n}',
    '{\n  "private_key": "@K"\n}',
    "<p>Private  Key: @K</p>",
    "<p>Private\n  Key = @K</p>",
    "<p>Preshared  Key: @K</p>",
    "<p>Preshared\n  Key = @K</p>",
    "<p>Private\n  Key ＝ @K</p>",
    "password=REDACTED,@K",
    "<p>password=&lt;your-password&gt; @K</p>",
    "[Interface]\nPrivateKey = xxxxxxxx @K\n[Peer]\nPublicKey = @P",
    "PrivateKey = ${WG_KEY} @K\nPublicKey = @P",
    "PrivateKey = xxxxxxxx  # see /usr/local/share/doc @K",
]


@pytest.mark.parametrize("body", _REVIEW_REFUSED)
def test_review_a_key_is_refused_across_lines_and_in_spaced_names(body):
    assert scan.scan(body.replace("@K", _K).replace("@P", _P)) != []


_REVIEW_ALLOWED = [
    "[Interface]\nPrivateKey = xxxxxxxx\nAddress = 10.0.0.2/32\n\n[Peer]\nPublicKey = @P",
    "PrivateKey = &lt;your-key&gt;\nPublicKey = @P",
    '<input placeholder="password=&lt;your-password&gt;">'
    + "<p>text</p>\n" * 40
    + '<a href="/docs/configuration/secrets/management/overview?a=1&amp;b=2">x</a>',
    '<abbr title="PrivateKey &amp; PublicKey">x</abbr><p>text</p>\n<code title="@P&amp;">y</code>',
    "wg set wg0 listen-port 51820 private-key /path/to/private-key peer @P allowed-ips 10.0.0.0/24",
    '{"private_key": "${WG_KEY}", "public_key": "@P"}',
    "| PrivateKey | <your-key> | PublicKey | @P |",
    'PrivateKey = &lt;your-key&gt;\n<script integrity="sha384-'
    + "Ab" * 30
    + '"></script>',
    'PrivateKey = &lt;your-key&gt; <img src="data:image/png;base64,'
    + "iVBOR" * 20
    + '">',
    "PrivateKey = xxxxxxxx  # see /usr/local/share/doc/wireguard/examples",
    "PrivateKey = xxxxxxxx  # see /usr/local/share/doc/wireguard/examples/",
    "password=&lt;pw&gt; the digest of the file is " + _SHA256,
    "password=xxxxxxxx the digest of the file is " + _SHA256,
]


@pytest.mark.parametrize("body", _REVIEW_ALLOWED)
def test_review_a_placeholder_and_a_public_key_or_markup_are_allowed(body):
    assert scan.scan(body.replace("@P", _P)) == []


def test_review_the_look_ahead_is_linear_in_runs_of_almost_a_key():
    body = "password=xxxxxxxx " * 7 + ("A" * 31 + ".<b></b>") * 8_000
    start = time.thread_time()
    scan.scan(body)
    assert time.thread_time() - start < 1.0
    base = "password=xxxxxxxx " * 7 + ("A" * 31 + ".") * 8_000
    start = time.thread_time()
    scan.scan(base)
    assert time.thread_time() - start < 1.0


# --- the delta review of ec9df74 (runcove-0cn27.277) ---

_KS = "AbC/dEf/GhI/jKl/" + "M" * 27 + "="  # a key with four slashes
_H = "0123456789abcdef" * 4  # 64 hex characters
assert len(_KS) == 44 and len(_H) == 64

_DELTA_REFUSED = [
    "PrivateKey_peer1 = @K",
    "private_key (peer A): @K",
    "PrivateKey (peer A) = @K",
    "PrivateKey for the public gateway: @K",
    "| PrivateKey (peer laptop) | @K |",
    "<tr><td>PrivateKey for peer laptop</td><td>@K</td></tr>",
    "password=REDACTED,@KS",
    "PrivateKey = xxxxxxxx" + " " * 60 + "@KS",
    "password=REDACTED,@H",
    "token=${T} " + "0123456789abcdef" * 2 + "01234567",
    "password=" + "x" * 200 + "@K",
    "PrivateKey = " + "x" * 200 + "@K",
    "password=" + "x" * 199 + "@K",
    "password=" + "x" * 201 + "@K",
]


@pytest.mark.parametrize("body", _DELTA_REFUSED)
def test_delta_a_key_is_refused(body):
    assert scan.scan(body.replace("@KS", _KS).replace("@K", _K).replace("@H", _H)) != []


_DELTA_ALLOWED = [
    "password=&lt;pw&gt; sha256: @H",
    "password=xxxxxxxx md5 @H",
    "wg set wg0 private-key /path/to/private-key peer @P allowed-ips 10.0.0.0/24",
    "| PrivateKey | <your-key> | Public Key | @P |",
    "password=" + "x" * 300,
]


@pytest.mark.parametrize("body", _DELTA_ALLOWED)
def test_delta_a_digest_or_public_key_after_a_placeholder_is_allowed(body):
    assert scan.scan(body.replace("@H", _H).replace("@P", _P)) == []


@pytest.mark.parametrize(
    "body",
    [
        "password=xxxxxxxx " + "/usr/local/share/doc/wg/" * 2000,
        "password=xxxxxxxx " + (_H + " ") * 700,
        "password=xxxxxxxx " + ("digest " + _H + " ") * 600,
        "password=xxxxxxxx " + ("A" * 31 + "/") * 1500,
        "password=" * 5000,
        "password=" + "x" * 50_000,
        "password=" + "x" * 150 + ("password=" + "x" * 150) * 300,
    ],
    ids=["paths", "hex", "digest-words", "slashes", "flood", "long-run", "cut-flood"],
)
def test_delta_the_look_ahead_stays_linear(body):
    start = time.thread_time()
    scan.scan(body)
    assert time.thread_time() - start < 0.5


# --- the third delta read of 13e2cdb (runcove-0cn27.277) ---

_THIRD_REFUSED = [
    "WEBHOOK_HASH_SECRET=REDACTED,@H",
    "VAULT_TOKEN=${VAULT_TOKEN} # HashiCorp Vault, the live one is @H",
    "sha256 of the page, " + "word " * 30 + "password=REDACTED,@H",
    "password=" + "x" * 5000 + "@K",
    "PrivateKey = " + "x" * 5000 + "@K",
    "password="
    + "x" * 5000,  # past the bound a value is never a placeholder: fails closed
]


@pytest.mark.parametrize("body", _THIRD_REFUSED[:-1])
def test_third_a_key_after_a_word_that_only_looks_like_a_digest_is_refused(body):
    assert scan.scan(body.replace("@K", _K).replace("@H", _H)) != []


def test_third_a_digest_listing_after_two_placeholders_is_allowed():
    body = "password=xxxxxxxx sha256 " + _H + " token=${T} md5 " + _H
    assert scan.scan(body) == []


def _cpu(body: str) -> float:
    start = time.thread_time()
    scan.scan(body)
    return time.thread_time() - start


_SEVEN = "password=xxxxxxxx token=xxxxxxxx secret=xxxxxxxx PrivateKey = xxxxxxxx " * 2


@pytest.mark.parametrize(
    "body",
    [
        _SEVEN + ("A" * 31 + ".") * 8_000,
        _SEVEN + ("A" * 31 + ".<b></b>") * 6_000,
        _SEVEN + "sha256 " + ("0123456789abcdef0123 ") * 10_000,
        _SEVEN + "sha256 " + ("0123456789abcdef0123.") * 10_000,
        "secret=xxxxxxxx " + ("a" * 25 + " ") * 9_000,
        "PrivateKey = xxxxxxxx " + ("a" * 25 + "=" + " ") * 9_000,
        "PrivateKey = xxxxxxxx " + ("A" * 31 + "/") * 9_000,
        ("token=xxxxxxxx digest " + _H + " ") * 800,
        ("PrivateKey = xxxxxxxx md5 " + _H + " ") * 800,
        "password=" + "x" * 150 + ("password=" + "x" * 150) * 300,
    ],
    ids=[
        "short runs",
        "short runs and tags",
        "hex 20 with a digest word",
        "hex 20 dotted",
        "plain words",
        "padded 26",
        "slashes",
        "digest listing token",
        "digest listing key",
        "cut flood",
    ],
)
def test_third_the_look_ahead_is_cheap_on_runs_of_almost_a_key(body):
    assert _cpu(body) < 1.0


def test_third_one_look_ahead_over_a_long_line_looks_at_the_clock(monkeypatch):
    body = "password=xxxxxxxx " + ("A" * 31 + ".") * 100_000
    ahead = scan._Ahead(scan._Deadline(0.0, 100.0))
    with pytest.raises(scan.ScanTimeout):
        ahead.key_after(body, 17)


# --- the look-ahead after a placeholder: entities, separators, digest words (runcove-0cn27.277) ---

_FRESH_KEY = "".join(chr(65 + (i * 7) % 26) + str(i % 10) for i in range(22)) + "="


@pytest.mark.parametrize(
    "body",
    [
        "password=xxxxxxxx &lt;- the real one: <code>@K</code>",
        "password=xxxxxxxx &lt;- the real one: @K",
        "password=xxxxxxxx &lt;b&gt; <code>@K</code>",
        "<p>password=xxxxxxxx &#60;- the real one:</p><code>@K</code>",
        "password=xxxxxxxx \x1f @K",
        "password=xxxxxxxx <- @K",
        "password=xxxxxxxx < @K",
        "password=xxxxxxxx <= @K",
        "password=xxxxxxxx <3 @K",
        "password=xxxxxxxx <- the real one: @K",
        "password=xxxxxxxx <- " + "Zq9" * 11,
        "password=xxxxxxxx < " + "Zq9" * 11,
        "password=xxxxxxxx <= " + "Zq9" * 11,
        "password=xxxxxxxx <3 " + "Zq9" * 11,
        "password=xxxxxxxx sha1 password=xxxxxxxx " + "0123456789abcdef" * 2,
    ],
)
def test_a_key_after_a_placeholder_is_refused_past_an_escaped_angle_or_a_stray_separator(
    body,
):
    assert scan.scan(body.replace("@K", _FRESH_KEY)) != []


def test_a_real_tag_still_ends_the_raw_look_ahead():
    # the long run is an attribute value: the page never shows it, so only the tag stop in the
    # raw view keeps it from being read as a key after the placeholder
    body = 'password=xxxxxxxx <a href="' + "Zq9" * 11 + '">link</a>'
    assert scan.scan(body) == []


@pytest.mark.parametrize(
    "body",
    [
        '<input value="password=xxxxxxxx <b @K">',
        '<p title="password=xxxxxxxx <b @K">',
        "<p title='password=xxxxxxxx <b @K'>",
        '<p title="password=xxxxxxxx<b @K">',
    ],
    ids=["input-value", "title", "single-quoted", "no-space"],
)
def test_a_key_after_a_placeholder_in_a_quoted_value_with_a_less_than_is_refused(body):
    # a `<` inside a quoted attribute value is text, not a tag: the value goes to the attribute
    # view, where the look-ahead has no tag stop
    assert scan.scan(body.replace("@K", _FRESH_KEY)) != []


@pytest.mark.parametrize(
    "body",
    [
        'password=xxxxxxxx <input value="@K">',
        "password=xxxxxxxx\f@K",
        '<p title="password=xxxxxxxx <b" data-x="@K">',
        "<!-- password=xxxxxxxx <b @K -->",
        "<?x password=xxxxxxxx <b @K>",
        "password=xxxxxxxx\x1d@K",
        "password=xxxxxxxx\x1e@K",
    ],
    ids=[
        "later-tag-value",
        "form-feed",
        "same-tag-later-attribute",
        "comment",
        "bogus-comment",
        "group-separator",
        "record-separator",
    ],
)
def test_named_limits_of_the_look_ahead_stay_clean(body):
    # NAMED LIMITS (module docstring): the look-ahead ends at a real tag and at any line end, so
    # these are known misses, pinned so a change to them is a decision
    assert scan.scan(body.replace("@K", _FRESH_KEY)) == []


def test_a_digest_after_a_placeholder_and_a_tag_is_still_allowed():
    assert scan.scan("password=xxxxxxxx sha1 " + "0123456789abcdef" * 2) == []
    assert scan.scan("password=xxxxxxxx <b>sha256</b> " + "0123456789abcdef" * 4) == []


@pytest.mark.parametrize(
    "body",
    [
        "password=xxxxxxxx " + "sha1 " * 51_000 + "0123456789abcdef" * 2,
        ("password=xxxxxxxx sha1 " * 11_000) + "0123456789abcdef" * 2,
    ],
    # only "placeholders-and-words" fails on the regression this guards (bbaed91); "words"
    # passes there too and is kept as a baseline
    ids=["words", "placeholders-and-words"],
)
def test_the_digest_word_look_ahead_is_linear_at_the_size_cap(body):
    assert len(body) < 256 * 1024
    start = time.thread_time()
    scan.scan(body)
    assert time.thread_time() - start < 3.0


# --- age identities (runcove-0cn27.279): AGE-SECRET-KEY-1 and the post-quantum
# AGE-SECRET-KEY-PQ-1, then 58 bech32 characters, either case ---------------

_AGE_KEY = "AGE-SECRET-KEY-1" + _AGE_BODY
_AGE_PQ_KEY = "AGE-SECRET-KEY-PQ-1" + _AGE_BODY


def _age_shapes(body):
    return [f.shape for f in scan.scan(body) if f.shape == "age_secret_key"]


@pytest.mark.parametrize(
    "key",
    [_AGE_KEY, _AGE_PQ_KEY],
    ids=["classic", "post-quantum"],
)
@pytest.mark.parametrize(
    "case",
    [str, str.lower, str.title],
    ids=["upper", "lower", "mixed"],
)
@pytest.mark.parametrize(
    "template",
    [
        "{k}",
        "key: {k}\n",
        "<p>{k}</p>",
        "<pre>{k}</pre>",
        "<pre>\n# created: 2026-12-01T10:00:00Z\n# public key: age1fake\n{k}\n</pre>",
        '<a title="{k}">x</a>',
        "<div data-note='{k}'></div>",
        "<code>{k}</code>",
    ],
    ids=[
        "bare",
        "line",
        "p",
        "pre",
        "keygen output",
        "attribute",
        "single quotes",
        "code",
    ],
)
def test_an_age_identity_is_refused_in_either_case_wherever_the_page_puts_it(
    key, case, template
):
    assert _age_shapes(template.format(k=case(key))) == ["age_secret_key"]


@pytest.mark.parametrize(
    "key", [_AGE_KEY, _AGE_PQ_KEY], ids=["classic", "post-quantum"]
)
@pytest.mark.parametrize(
    "joiner",
    ["<b></b>", "<wbr>", "<span class=x></span>", "<!-- x -->", "&shy;", "\u200b"],
    ids=["empty b", "wbr", "empty span", "comment", "soft hyphen", "zero-width space"],
)
@pytest.mark.parametrize("at", [8, 16, 30, 40, 70])
def test_an_age_identity_split_by_markup_or_an_invisible_is_still_refused(
    key, joiner, at
):
    body = f"<p>{key[:at]}{joiner}{key[at:]}</p>"
    assert _age_shapes(body) == ["age_secret_key"]


@pytest.mark.parametrize(
    "encode",
    [
        lambda k: k.replace("-", "&#45;"),
        lambda k: k.replace("-", "&#x2d;").replace("Q", "&#81;"),
        lambda k: k.replace("S", "&#83;").replace("1", "&#49;"),
        lambda k: "&#65;GE-SECRET-KEY-1" + k[16:],
        lambda k: k[:30] + "&#x51;" + k[31:],
    ],
    ids=[
        "hyphens",
        "hex hyphens and Q",
        "S and 1",
        "first letter",
        "one body character",
    ],
)
def test_an_entity_encoded_age_identity_is_refused(encode):
    assert _age_shapes(f"<p>{encode(_AGE_KEY)}</p>") == ["age_secret_key"]
    assert _age_shapes(f'<a title="{encode(_AGE_KEY)}">x</a>') == ["age_secret_key"]


def test_an_age_identity_after_a_line_break_is_refused_with_its_line():
    body = f"line one\nline two\n<p>the key\n{_AGE_KEY}</p>\n"
    assert scan.scan(body) == [scan.Finding(shape="age_secret_key", line=4)]


@pytest.mark.parametrize(
    "body",
    [
        "an age identity starts with AGE-SECRET-KEY-1",
        "<p>an age identity starts with <code>AGE-SECRET-KEY-1</code>.</p>",
        "post-quantum ones start with AGE-SECRET-KEY-PQ-1",
        "AGE-SECRET-KEY-1" + _AGE_BODY[:57],
        "AGE-SECRET-KEY-PQ-1" + _AGE_BODY[:57],
        "AGE-SECRET-KEY-" + _AGE_BODY,
        "AGE-SECRET-KEY-2" + _AGE_BODY,
        "AGE-SECRET-KEY-1" + "B" + _AGE_BODY[1:],
        "AGE-SECRET-KEY-1" + "I" + _AGE_BODY[1:],
        "AGE-SECRET-KEY-1" + "O" + _AGE_BODY[1:],
        "AGE-SECRET-KEY-1" + "1" + _AGE_BODY[1:],
        "age1" + _AGE_BODY.lower(),
        "age1pq1" + _AGE_BODY.lower(),
        "# public key: age1" + "q" * 58,
        "AGE-PLUGIN-YUBIKEY-1" + _AGE_BODY,
    ],
    ids=[
        "prefix in prose",
        "prefix in a code tag",
        "post-quantum prefix in prose",
        "classic body one short",
        "post-quantum body one short",
        "no 1",
        "wrong digit",
        "b in the body",
        "i in the body",
        "o in the body",
        "1 in the body",
        "public recipient",
        "post-quantum public recipient",
        "public key line",
        "plugin identity",
    ],
)
def test_an_age_identity_look_alike_is_not_refused(body):
    assert _age_shapes(body) == []


def test_an_age_identity_inside_a_longer_run_is_still_refused():
    # no trailing boundary: the first 58 characters are the key, whatever follows
    assert _age_shapes("AGE-SECRET-KEY-1" + _AGE_BODY + "QQQQ") == ["age_secret_key"]
    assert _age_shapes("xAGE-SECRET-KEY-1" + _AGE_BODY) == ["age_secret_key"]


def test_an_adversarial_line_of_age_prefixes_and_bech32_runs_scans_quickly():
    for body in (
        "AGE-SECRET-KEY-1" * 3_125,
        "AGE-SECRET-KEY-PQ-1" * 2_632,
        "AGE-SECRET-KEY-1" + "q" * 50_000,
        "AGE-SECRET-KEY-1"
        + "Q" * 57
        + "-"
        + ("AGE-SECRET-KEY-1" + "Q" * 57 + "-") * 700,
        ("AGE-SECRET-KEY-1" + _AGE_BODY[:57] + " ") * 800,
        "AGE-SECRET-KEY-PQ-" * 2_800 + "q" * 50_000,
        "<b>" + "AGE-SECRET-KEY-1" + "<i>q</i>" * 6_000,
        "<p>AGE-SECRET-KEY-1" + "q" * 57 + "</p>\n" * 10_000,
    ):
        assert len(body) >= 45_000
        start = time.thread_time()
        scan.scan(body)
        assert time.thread_time() - start < 5, body[:30]


# --- an age identity whose body is wrapped by one line break (runcove-0cn27.279) --


def _split_at(key, prefix_len, at, brk):
    cut = prefix_len + at
    return key[:cut] + brk + key[cut:]


@pytest.mark.parametrize(
    ("key", "prefix_len"),
    [(_AGE_KEY, len("AGE-SECRET-KEY-1")), (_AGE_PQ_KEY, len("AGE-SECRET-KEY-PQ-1"))],
    ids=["classic", "post-quantum"],
)
@pytest.mark.parametrize(
    ("at", "brk"),
    [
        (0, "\n"),
        (1, "\n"),
        (29, "\n"),
        (57, "\n"),
        # the CRLF rows pass because the raw view reads CR and CRLF as "\n" before the
        # shape runs (scan._one_line_ending), not because the shape names a CR
        (1, "\r\n"),
        (29, "\r\n"),
        (57, "\r\n"),
    ],
    ids=[
        "right after the prefix",
        "after first",
        "mid body",
        "before last",
        "crlf after first",
        "crlf mid body",
        "crlf before last",
    ],
)
def test_an_age_identity_split_by_a_line_break_in_its_body_is_refused(
    key, prefix_len, at, brk
):
    body = f"<pre>{_split_at(key, prefix_len, at, brk)}</pre>"
    assert _age_shapes(body) == ["age_secret_key"]
    assert _age_shapes(_split_at(key, prefix_len, at, brk).lower()) == [
        "age_secret_key"
    ]


def test_an_age_identity_wrapped_at_every_character_is_refused():
    wrapped = "AGE-SECRET-KEY-1" + "\n".join(_AGE_BODY)
    assert _age_shapes(wrapped) == ["age_secret_key"]


@pytest.mark.parametrize("brk", ["\n\n", "\r\n\r\n", "\n \n", "\n\t\n"])
def test_an_age_body_with_a_blank_line_inside_it_is_refused(brk):
    # Was "not the shape". A gap is now any run of blanks, real line breaks and encoded breaks,
    # because a key spread over tags (`\n<br>\n`, `</p>\n\n<p>`) reaches the shape with blank
    # lines in it. Over-refusing key-shaped text costs nothing.
    for at in (0, 29):
        body = "AGE-SECRET-KEY-1" + _AGE_BODY[:at] + brk + _AGE_BODY[at:]
        assert _age_shapes(body) == ["age_secret_key"], repr(body)


_BLANK_GAPS = [
    "&#10;&nbsp;&nbsp;",
    "&nbsp;&#10;",
    "&#10;&#32;",
    "<br>&nbsp;&nbsp;",
    "<br> ",
    " <br>",
    "</div> <div>",
    # a run of blanks on its own is a gap: every encoded break and every tag is a blank in a
    # text view, so a key spread over them cannot be told from a key spread over a space
    " ",
    "   ",
    "\t",
    "&nbsp;",
]


@pytest.mark.parametrize("gap", _BLANK_GAPS)
@pytest.mark.parametrize("at", [0, 29])
@pytest.mark.parametrize(
    ("key", "prefix_len"),
    [(_AGE_KEY, len("AGE-SECRET-KEY-1")), (_AGE_PQ_KEY, len("AGE-SECRET-KEY-PQ-1"))],
    ids=["classic", "post-quantum"],
)
def test_an_age_identity_spread_over_blanks_or_tags_is_refused(
    key, prefix_len, at, gap
):
    # U+00A0 needs no place in the shape's blank class: `&nbsp;` is already a plain space
    # in the text view the shape reads
    body = _split_at(key, prefix_len, at, gap)
    assert _age_shapes(body) == ["age_secret_key"], repr(body)


_TAG_GAPS = [
    "\n<br>\n",
    "\n<br/>\n  ",
    "<br>\n\n",
    "\n<span>\n",
    "\n</span>\n<span>",
    "\n<!-- x -->\n",
    "\n<wbr>\n",
    "</p>\n\n<p>",
    "</div>\n\n<div>",
]


@pytest.mark.parametrize("gap", _TAG_GAPS)
@pytest.mark.parametrize("at", [0, 29])
@pytest.mark.parametrize("wrap", ["{k}", "<pre>{k}</pre>"], ids=["bare", "pre"])
@pytest.mark.parametrize(
    ("key", "prefix_len"),
    [(_AGE_KEY, len("AGE-SECRET-KEY-1")), (_AGE_PQ_KEY, len("AGE-SECRET-KEY-PQ-1"))],
    ids=["classic", "post-quantum"],
)
def test_an_age_identity_spread_over_lines_and_tags_is_refused(
    key, prefix_len, at, gap, wrap
):
    body = wrap.format(k=_split_at(key, prefix_len, at, gap))
    assert _age_shapes(body) == ["age_secret_key"], repr(body)


@pytest.mark.parametrize(
    "brk",
    ["&#x0a", "&#10", "&#13", "&#x0d", "&#13&#10;", "&#x0d&#x0a;"],
)
@pytest.mark.parametrize(
    ("key", "prefix_len"),
    [(_AGE_KEY, len("AGE-SECRET-KEY-1")), (_AGE_PQ_KEY, len("AGE-SECRET-KEY-PQ-1"))],
    ids=["classic", "post-quantum"],
)
def test_an_unterminated_break_inside_an_html_comment_is_still_refused(
    key, prefix_len, brk
):
    # pins the lookahead after the numeric breaks: with `;` only, this row is not refused
    body = (
        "<!--"
        + key[:prefix_len]
        + _AGE_BODY[:29]
        + brk
        + "Q"
        + _AGE_BODY[30:]
        + "-with-split-->"
    )
    assert _age_shapes(body) == ["age_secret_key"], repr(body)


# the hex form without its `;`, checked where the next character is not a hex digit (else it
# is a longer number): the body character at the split point is replaced by `Q`
@pytest.mark.parametrize("brk", ["&#x0a", "&#xA", "&#X0A"])
@pytest.mark.parametrize("at", [0, 1, 29, 57])
@pytest.mark.parametrize(
    ("key", "prefix_len"),
    [(_AGE_KEY, len("AGE-SECRET-KEY-1")), (_AGE_PQ_KEY, len("AGE-SECRET-KEY-PQ-1"))],
    ids=["classic", "post-quantum"],
)
def test_a_hex_break_without_its_semicolon_is_a_break_before_a_non_hex_character(
    key, prefix_len, at, brk
):
    body = _AGE_BODY[:at] + "Q" + _AGE_BODY[at + 1 :] if at < 58 else _AGE_BODY
    body = key[:prefix_len] + body[:at] + brk + body[at:]
    assert _age_shapes(body) == ["age_secret_key"], body


@pytest.mark.parametrize("digit", ["a", "c", "d", "A", "0", "9"])
def test_a_hex_break_followed_by_a_hex_digit_is_a_longer_number_not_a_break(digit):
    # `&#x0a` + `a` is `&#x0aa`, one other character: not a break, not a blank, key cut
    body = "AGE-SECRET-KEY-1" + _AGE_BODY[:29] + "&#x0a" + digit + _AGE_BODY[29:-1]
    assert _age_shapes(body) == []


@pytest.mark.parametrize("brk", ["&#10;&#10;", "&#13;&#10;&#13;&#10;"])
def test_two_encoded_breaks_are_now_refused_as_a_run_of_blanks(brk):
    # Was "not the shape". In the text view each encoded break is a space, so two of them are
    # a run of blanks, which is a gap on its own. Over-refusing key-shaped text is fine. Two
    # REAL line breaks (`\n\n`) are refused as well, see the blank-line test above.
    for at in (0, 29):
        body = _split_at(_AGE_KEY, len("AGE-SECRET-KEY-1"), at, brk)
        assert _age_shapes(body) == ["age_secret_key"], repr(body)


@pytest.mark.parametrize("brk", ["&newline;", "&NEWLINE;"])
def test_a_miscased_named_newline_is_refused_only_because_the_search_is_lowered(brk):
    # Named references are case-sensitive: these two are not HTML references and decode to
    # nothing. They are refused only because the shape runs on a lowered copy where they read
    # as `&newline;`; the over-refusal of key-shaped text is harmless.
    for at in (0, 29):
        body = _split_at(_AGE_KEY, len("AGE-SECRET-KEY-1"), at, brk)
        assert _age_shapes(body) == ["age_secret_key"], repr(body)


def test_an_age_body_of_57_characters_is_not_the_shape_even_when_split():
    short = _AGE_BODY[:57]
    assert _age_shapes("AGE-SECRET-KEY-1" + short) == []
    assert _age_shapes("AGE-SECRET-KEY-1" + short[:20] + "\n" + short[20:]) == []
    assert _age_shapes("AGE-SECRET-KEY-PQ-1" + short[:20] + "\r\n" + short[20:]) == []


def test_an_age_identity_split_by_a_line_break_reports_the_line_it_starts_on():
    key = _split_at(_AGE_KEY, len("AGE-SECRET-KEY-1"), 10, "\n")
    assert scan.scan(f"one\ntwo\n{key}\n") == [
        scan.Finding(shape="age_secret_key", line=3)
    ]


_ENCODED_BREAKS = [
    "&#10;",
    "&#010;",
    "&#0000010;",
    "&#x0a;",
    "&#xA;",
    "&#x000A;",
    "&NewLine;",
    "&#13;&#10;",
    "&#x0d;&#x0a;",
    "&#13;\n",
    # without the `;` the reference still ends at a non-digit, and html5lib decodes it
    # to a line break: `A&#10P` is `A\nP` (the next body character is never a digit here)
    "&#10",
    "&#010",
]


@pytest.mark.parametrize("brk", _ENCODED_BREAKS)
@pytest.mark.parametrize("at", [0, 1, 29, 57])
@pytest.mark.parametrize(
    ("key", "prefix_len"),
    [(_AGE_KEY, len("AGE-SECRET-KEY-1")), (_AGE_PQ_KEY, len("AGE-SECRET-KEY-PQ-1"))],
    ids=["classic", "post-quantum"],
)
def test_an_age_identity_split_by_an_encoded_line_break_is_refused(
    key, prefix_len, at, brk
):
    split = _split_at(key, prefix_len, at, brk)
    for body in (f"<pre>{split}</pre>", f'<a title="{split}">x</a>', split.lower()):
        assert _age_shapes(body) == ["age_secret_key"], body


@pytest.mark.parametrize(
    "brk",
    [
        "\n    ",
        "\n\t",
        " \n",
        "\t\n",
        "  \n  ",
        " \t \n \t ",
        " &#10;  ",
        "&NewLine;\t",
    ],
)
def test_an_age_identity_split_by_a_break_with_blanks_around_it_is_refused(brk):
    for at in (0, 20):
        body = _split_at(_AGE_KEY, len("AGE-SECRET-KEY-1"), at, brk)
        assert _age_shapes(body) == ["age_secret_key"], repr(body)


@pytest.mark.parametrize(
    "brk",
    [
        "&NewLine",
        "&#1000;",
        "&#x0ab;",
        "&NewLines;",
    ],
)
def test_an_age_body_with_a_malformed_break_is_not_the_shape(brk):
    # (an encoded break next to a real one is not a row: the text view reads the encoded one as
    # a space, so `&#10;\n` is one break with a blank before it there, and is refused)
    for at in (0, 29):
        body = _split_at(_AGE_KEY, len("AGE-SECRET-KEY-1"), at, brk)
        assert _age_shapes(body) == [], repr(body)


def test_a_break_inside_the_age_prefix_is_a_named_limit_not_read():
    assert _age_shapes("AGE-SECRET-\nKEY-1" + _AGE_BODY) == []


def test_a_worst_case_for_the_age_shape_is_scanned_in_linear_time():
    # many prefixes, each followed by 57 body characters with a break and blanks between every
    # one, then a non-body character: every start reads to its end and fails, so a repeat with
    # two ways to match would blow up here. Over several MB; the bound is generous on purpose.
    unit = "AGE-SECRET-KEY-1" + " \n ".join("Q" * 57) + "-"
    body = unit * (4_000_000 // len(unit) + 1)
    assert len(body) >= 4_000_000
    start = time.thread_time()
    assert _age_shapes(body) == []
    assert time.thread_time() - start < 60
    # the same shape with encoded breaks
    unit = "AGE-SECRET-KEY-1" + " &#x0a; ".join("Q" * 57) + "-"
    body = unit * (4_000_000 // len(unit) + 1)
    start = time.thread_time()
    assert _age_shapes(body) == []
    assert time.thread_time() - start < 60
    # blanks only between every pair (a gap on its own is now a match shape too)
    unit = "AGE-SECRET-KEY-1" + "   ".join("Q" * 57) + "-"
    body = unit * (4_000_000 // len(unit) + 1)
    assert len(body) >= 4_000_000
    start = time.thread_time()
    assert _age_shapes(body) == []
    assert time.thread_time() - start < 60


def test_a_long_run_of_line_breaks_after_an_age_prefix_is_scanned_in_linear_time():
    import time

    body = "AGE-SECRET-KEY-1" + _AGE_BODY[:30] + "\n" * 200_000
    start = time.perf_counter()
    assert _age_shapes(body) == []
    assert time.perf_counter() - start < 5


def test_a_million_line_breaks_after_an_age_prefix_are_scanned_in_linear_time():
    for key in (_AGE_KEY, _AGE_PQ_KEY):
        prefix = key[: key.index("1") + 1]
        body = prefix + "\n" * 1000 * 1000 + "-"
        start = time.thread_time()
        assert _age_shapes(body) == []
        assert time.thread_time() - start < 5


def test_the_defang_rewrites_long_references_and_leaves_ordinary_ones():
    text = "&#00000000065;&#99999999;x&#12345678&#20013;"
    assert scan._defang_huge_decimal_charrefs(text) == "&#65;\ufffdx\ufffd&#20013;"


def test_chunked_unescape_equals_one_unescape_and_reads_the_clocks_between_pieces():
    text = ("a&amp;#65;&#20013;&NewLine;&notit;&#x41" + "&" * 3 + "z" * 70_000) * 4
    deadline = scan._Deadline(10.0, 10.0)
    assert scan._unescape(text, deadline) == scan.html.unescape(text)
    with pytest.raises(scan.ScanTimeout):
        scan._unescape(text, _past_deadline())
    # a reference straddling the chunk size is not split
    text = "x" * (scan._UNESCAPE_CHUNK - 3) + "&#20013;&amp;" * 3
    assert scan._unescape(text, deadline) == scan.html.unescape(text)


def test_chunked_unescape_over_random_bodies_with_a_tiny_chunk(monkeypatch):
    monkeypatch.setattr(scan, "_UNESCAPE_CHUNK", 7)
    rng = random.Random(20261205)
    alphabet = "&#;0123456789xXaAmpnotlg<> \né"
    deadline = scan._Deadline(10.0, 10.0)
    for _ in range(3000):
        body = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 120)))
        assert scan._unescape(body, deadline) == scan.html.unescape(body), body


def test_the_defang_keeps_leading_zero_and_all_zero_references_as_before():
    old = lambda t: scan.re.sub(
        r"&#([0-9]+)(;?)",
        lambda m: (
            "�"
            if len(m.group(1).lstrip("0") or "0") > 7
            else "&#" + (m.group(1).lstrip("0") or "0") + m.group(2)
        ),
        t,
    )
    rng = random.Random(7)
    alphabet = "&#;00012345678x"
    for _ in range(5000):
        body = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40)))
        got = scan.html.unescape(scan._defang_huge_decimal_charrefs(body))
        assert got == scan.html.unescape(old(body)), body
    for body in (
        "&#00000065;",
        "&#0;",
        "&#000",
        "&#" + "0" * 4301 + ";",
        "&#" + "0" * 4301 + "65",
    ):
        assert scan.html.unescape(
            scan._defang_huge_decimal_charrefs(body)
        ) == scan.html.unescape(old(body))
    assert scan._text_view("AKI&#00000065;IOSF") == "AKIAIOSF"


@pytest.mark.parametrize("opening", ["&#x", "&#"], ids=["hex", "decimal"])
def test_many_tags_sharing_one_end_read_a_long_run_of_zeros_once(opening):
    """255 `<pre` tags with no gap close at one `>`, which a reference `&#x000...` follows: each tag
    used to read the run again (`_marked_newlines`), 47 s of CPU for 8 MiB with the clock asked
    once. Scaled from this page to the largest body the service stores, the whole reading is
    well inside the bound."""
    size = 1 << 20
    page = ("<pre" + "/<pre" * 255 + "/>" + opening + "0" * size)[:size]
    began = time.thread_time()
    assert scan._marked_newlines(page, scan._Deadline(1e9, 1e9)) is None
    scaled = (time.thread_time() - began) * (store.MAX_BODY_BYTES / size)
    assert scaled < scan.SCAN_CPU_SECONDS / 4, scaled
    ended = page[:-1] + "a" if opening == "&#x" else page[:-2] + "10"
    marked = scan._marked_newlines(ended, None)
    assert marked is not None and marked.count(scan._DROPPED_LF) == 1


# runcove-5t3oj.161.14: a table cell `flux_token=allowed` was refused.
@pytest.mark.parametrize(
    "word", ["allowed", "true", "False", "none", "null", "placeholder"]
)
def test_a_token_setting_word_is_no_token_value(word):
    assert scan.scan(f"<td><code>flux_token={word}</code></td>") == []
    assert scan.scan(f"flux_token={word}\n") == []


@pytest.mark.parametrize(
    "value",
    ["allowed2026", "allowedXq9Lm", "Zq8Xv2LmP9", "allowed-by-ops", "nonexistent"],
)
def test_a_value_that_only_starts_like_a_setting_word_is_still_found(value):
    assert "token_assignment" in [f.shape for f in scan.scan(f"flux_token={value}\n")]


def test_the_setting_words_excuse_only_the_token_shape():
    assert scan.scan("password=allowed\n") != []
    assert scan.scan("secret=true\n") != []


def test_a_setting_word_with_a_key_after_it_on_its_line_is_still_found():
    assert scan.scan("token=none," + FAKE_AWS + "\n") != []


def test_a_finding_for_an_assignment_names_the_key_as_written_never_the_value():
    value = "Zq8Xv2" + "LmP9Rt"
    (finding,) = [
        f
        for f in scan.scan(f"one\nflux_token={value}\n")
        if f.shape == "token_assignment"
    ]
    assert finding.line == 2 and finding.near == "token="
    assert value not in finding.near


def test_near_keeps_the_case_the_key_was_written_in():
    (finding,) = scan.scan("FLUX_TOKEN=Zq8Xv2" + "LmP9Rt\n")[-1:]
    assert finding.shape == "token_assignment" and finding.near == "TOKEN="


def _near_of(text):
    return [f.near for f in scan.scan(text) if f.shape == "token_assignment"]


def test_near_never_carries_a_neighbouring_value():
    # the four probes: a letters-only value right before the key, the letter tail of a glued
    # token-like string, a password value right before a token key, the previous table cell
    letters = "qwfpgjluyarstdhn"
    glued = "ghp_" + "Ab9Zq" + "xkwjhgfdsa"
    pw = "hunter" + "sevenwords"
    cell = "prevcellsecretwords"
    bodies = [
        f"{letters}token=Zq8Xv2LmP9Rt\n",
        f"{glued}token=Zq8Xv2LmP9Rt\n",
        f"password={pw}token=Zq8Xv2LmP9Rt\n",
        f"<td>{cell}</td><td>token=Zq8Xv2LmP9Rt</td>\n",
        f"<td>{cell}</td><td>flux_token=Zq8Xv2LmP9Rt</td>\n",
    ]
    for body in bodies:
        got = _near_of(body)
        assert got, body
        for near in got:
            assert near == "token=", (body, near)
            for leaked in (letters, glued, pw, cell, "Zq8Xv2", "LmP9Rt"):
                assert leaked not in near


def test_a_finding_for_a_value_shape_carries_no_near():
    assert [f.near for f in scan.scan(f"k = '{FAKE_AWS}'")] == [""]
    assert set(scan.Finding.__dataclass_fields__) == {"shape", "line"}
