# Reading a CI run's log without a browser

Through the forge API, as yourself (`FORGE_AS=<you> forge tea api …`):

1. `/repos/runcove/artifacts/actions/runs?limit=N&page=1` gives the run's `id`. Always send
   `page=1`: Forgejo ignores `limit` without it and loads every run, a heavy query on the forge's
   database.
2. `/repos/runcove/artifacts/actions/runs/<id>/jobs` gives the job's `id`.
3. `/repos/runcove/artifacts/actions/jobs/<job id>/logs` gives the log.

The paths here name `runcove/artifacts`, the repo's name until the forge renames it to `runcove/ream`.
Use `runcove/ream` in them if `forge tea api /repos/runcove/ream` answers, and `runcove/artifacts` if it
says not found. Do not rely on the old name still working after the rename, least of all for the cancel
below, which is a write.

Grep out only the lines you need. The tests mint throwaway keys, and a log carries their
`Bearer art_…` lines.

A superseded run still holds the runner. Cancel it before pushing again to the same branch:
`forge tea api -X POST /repos/<repo>/actions/runs/<id>/cancel`, with `<repo>` the name that test gave
(`runcove/ream`, or `runcove/artifacts` before the rename).

## Proving the browser tests ran

Green alone does not say so: they skip without a browser. CI installs chromium (step "install
chromium") and sets `REAM_REQUIRE_BROWSER=1`, so a missing browser fails the run at start.
The "browser tests" step, in the three `browser` jobs of ci.yml (in sec.yml, the `test-sqlite` job; the Postgres suite runs in the `postgres` jobs), runs with `-v`, so each test has its own line: grep the log for `chromium --version`,
then count `test_panel_browser.*PASSED` (and `test_shim_marks`, `test_thumbs`,
`test_thumbnail_wall`); none of them may appear in the `SKIPPED` summary.

## Where the time goes

Every pytest call in ci.yml ends with `--durations=30`: the 30 slowest tests of that step, under
`slowest 30 durations`. A job's steps have no timestamps of their own in the log text: each line starts
with one, so read a step's length from its first and last line (the `passed ... in` line of pytest).
`Set-up` is everything before the first test line: checkout, `uv sync` and, in `browser`, the chromium
install take about 20 s and 50 s on a warm runner.

## The CI job image

`Dockerfile.ci` is the image the ci.yml test jobs run in (chromium, fonts, pinned uv on `node:22-bookworm`). The `ci-image` job of ci.yml builds it on a push to `main` only when `git.tenfourty.site/ream-ci/ream-ci:ci-<16 hex of sha256 of Dockerfile.ci>` is not in the registry yet. Find its digest in that job's log: the one line `CI-IMAGE image=<ref>@sha256:<digest>` (absent when the tag already existed: then the job says "already in the registry", and the digest is the one the test jobs already name). To change what the jobs have installed, edit `Dockerfile.ci`, land it, read the line, and move the test jobs' image digest to it. The uv pins in `Dockerfile.ci` must equal those in `scripts/guards/workflow-runner-guard.sh` (`scripts/guards/ci-image-pins-check.sh`).

The six test jobs of ci.yml (`lint`, `smoke`, `scaling`, `postgres`, `sqlite`, `browser`) name the image by digest in their `container: image:` line, all the same one; a new image is rolled out by replacing that digest in every one of them (`scripts/guards/ci-image-digest-check.py` refuses a mismatch, an all-zero digest, a tag instead of a digest and any old `runcove/ream-ci` path). The pull uses the job-level `credentials:` of `ream-ci-registry`, a read-only account in the org `ream-ci` (secret `REAM_CI_REGISTRY_READ_TOKEN`). sec.yml does not use the image: it does not pull, build or push it, and the guard refuses a `ream-ci` name there. The Postgres service is reached as `postgres:5432` from the job container, as before. The forge keeps the newest 20 versions of every package, so keep the pin on one of the newest 20 `ream-ci` images (homelab, 12 Dec 2026).
