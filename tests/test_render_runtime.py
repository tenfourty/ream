"""A render's copy of a page carries the null page runtime (`ream.rendercopy`), so a live page
is not reported as broken by the render check (runcove-5t3oj.211.7: "runtime is not defined").

No browser: the renderer is stubbed and what it was handed is read back."""

import inspect

from ream import content, pdfs, rendercopy, rendercore, shots, thumbs

LIVE = (
    "<!doctype html><title>T</title>"
    '<script>(async()=>{const db=await runtime.use("db")})()</script>'
)


def test_the_null_runtime_runs_before_the_pages_own_script():
    out = rendercopy.for_render(LIVE)
    assert (
        out == "<!doctype html>" + content.INERT_SHIM + LIVE[len("<!doctype html>") :]
    )
    assert "window.runtime=" in content.INERT_SHIM
    assert "window.claude=" in content.INERT_SHIM


def test_the_line_numbers_of_a_finding_do_not_move():
    page = LIVE.replace("<title>", "\n<title>")
    assert rendercopy.for_render(page).count("\n") == page.count("\n")


def test_a_page_that_names_no_runtime_is_handed_over_unchanged():
    page = "<!doctype html><title>T</title><p>hi</p>"
    assert rendercopy.for_render(page) is page


def test_a_page_at_the_edge_of_the_cap_is_rendered_as_it_was(monkeypatch):
    monkeypatch.setattr(rendercore, "RENDER_MAX_BYTES", len(LIVE.encode()))
    assert rendercopy.for_render(LIVE) is LIVE


def test_a_tile_and_a_preview_are_rendered_with_it(monkeypatch):
    sent = []
    monkeypatch.setattr(thumbs, "browser_path", lambda: "/bin/true")
    monkeypatch.setattr(
        rendercore,
        "screenshot",
        lambda binary, html, *a, **k: (
            sent.append(html) or rendercore.Report(None, [], None)
        ),
    )
    thumbs.render_report(LIVE)
    assert sent == [rendercopy.for_render(LIVE)]


def test_every_render_path_goes_through_the_one_function():
    for module in (thumbs, shots, pdfs):
        source = inspect.getsource(module)
        assert "rendercopy.for_render(" in source, module.__name__
        assert "inline_shared_for_render" not in source, module.__name__
