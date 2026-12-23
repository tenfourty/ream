# How a core change reaches production

Since 23 Dec 2026 (`docs/decisions.md`) this repo only tests. Its images are built in
`runcove/ream-build` and published from `runcove-release/ream-release`, whose README is the runbook for both: the steps,
their failures and their settings. For a contributor: merge an approved pull request with a merge commit (`AGENTS.md`,
"Start here", step 6), and it is published.

1. A push to `main` here runs `.forgejo/workflows/ci.yml`. The commit may be published once its `fast-gate` job
   (`lint` and `smoke`) is green. The rest of the suite runs alongside: a failure there stays a red `test` check
   on the commit, to be fixed forward, and does not hold publishing. Publishing finds the job by its name and
   reads main's own run, so do not rename `fast-gate` or `ci.yml`.
2. `ream-build` builds two images from the commit's Dockerfile, and `ream-release` publishes them. `--target full` (its last stage, the image with
   the browser) is published as `ream-deploy/artifacts:<sha12>` and, under the same digest, as
   `ream-deploy/artifacts-renderer:<sha12>`; `--target app` (no browser) as `ream-deploy/artifacts-core:<sha12>`.
   Images from before that date are in `runcove`, under the same names.
   The core and renderer digests always differ: the deployed service has no browser, and the renderer needs one.
3. `ream-release` then opens or updates the one pull request on `runcove/ream-homelab` (`core: lock <sha12>`, branch
   `core-lock/next`) that moves `core.lock` and `renderer.lock` to those images, set to merge when that repo's
   checks succeed. ream-homelab's CI runs the combined suite against the new core and refuses a malformed lock,
   or two locks with the same digest. Green, it merges by itself. Red, it stays open for whoever landed the core change.
4. The deployed image (core plus ream-homelab's plug-ins) goes the same way through both, as a
   `main-<stamp>-<sha12>` pair (the app image and, when `renderer.lock`'s tag equals `core.lock`'s, the renderer
   image) in the private `ream-deploy` org. Homelab's lander deploys only a complete pair: it commits the image
   lines to homelab main and Flux deploys them. When the two locks' tags differ, only an app tag is published and
   nothing deploys until they match again.

## Roll back

Production's rollback is homelab's hand pin of an earlier image (homelab's rollback notes), not a change here.
