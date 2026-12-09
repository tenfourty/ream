# How a core change reaches production

Since 9 Nov 2026 (`docs/decisions.md`) production's image is built by `runcove/ream-homelab`, not
here:

1. A push to `main` here passes `test` (the gate over `lint`, the `scaling`, `postgres` and `sqlite` shards and the `browser` shards); `image` builds two images from the
   Dockerfile. `--target full` (its last stage, the image with the browser) is pushed as
   `runcove/artifacts:<sha12>` and, under the same digest, as `runcove/artifacts-renderer:<sha12>`
   (printing `PUBLISHED renderer image=... digest=...`; job output `renderer_ref`). `--target app` (no
   browser) is pushed as `runcove/artifacts-core:<sha12>`, printing `PUBLISHED core image=... digest=...`.
   **From 22 Nov 2026 (step 3 of the browser-free image) the core and renderer images differ by
   digest**: the core image carries no browser, so the deployed service cannot render in its own
   process whatever its settings say, and the renderer image must never be the app image. The core step
   fails if its digest equals the full image's. A `REUSED core` line means no new image: step 2 is
   skipped. The last step, `core image has no browser`, pulls the pushed core ref (on a re-run, the
   tag's current image), runs it and the full image, and fails if the core image finds a browser or the
   full image finds none. That check runs after the tags are pushed: if it fails, the images stay
   published but `core-lock` is skipped for that commit, and a re-run does not recover it (the re-run
   finds the pushed tag and reuses it, so `core_ref` is empty). Only a new commit on main unblocks the
   deploy. The same holds when `lint` or `smoke` (the fast gate) fails after `image` has pushed:
   `core-lock` needs `fast-gate`, so it is skipped, and the re-run that turns them green reuses the tag (run
   126026, 6 Dec 2026, when it still waited for the whole suite). A failure in the rest of the suite on main
   no longer skips `core-lock`: the deploy goes ahead and `test` stays a red check on the commit, to be fixed forward.
   **Under the Ream names too (step 3 of the rename).** The step `push Ream-named images` also pushes each
   image under its new name, with the same digest: `runcove/ream:<sha12>`, `runcove/ream-core:<sha12>` and
   `runcove/ream-renderer:<sha12>`. It tags each from the digest the old step read back, pushes, reads the
   digest back from the registry and fails the job unless it equals the old name's (and unless
   `ream-core`'s differs from `ream`'s). It prints the old names' labels with the new path,
   `PUBLISHED image=<...>/runcove/ream:<sha12> digest=...`, `PUBLISHED core image=<...>/ream-core:...` and
   `PUBLISHED renderer image=<...>/ream-renderer:...`, with nothing after the digest (the shape the pin
   lander binds to either name), and the proof of equal digests on a `SAME-DIGEST` line. A Ream tag that
   already exists is not pushed again: with the old name's digest it logs `REUSED` (no PUBLISHED line)
   and passes, with another digest the job fails. A run that reused the old images pushes nothing. The
   old names stay the job's outputs and what `core-lock` moves; `core-lock` switches to the new names,
   and the old names stop, in a later step (the contract step).
2. `core-lock` runs `.forgejo/scripts/core-lock-pr.sh`: it force-pushes branch `core-lock/next` on
   ream-homelab with `core.lock` set to that ref, opens (or updates) the one PR `core: lock <sha12>`,
   and asks the forge to merge it when checks succeed. It touches only a PR whose head is that
   branch on ream-homelab itself and sits at the commit it pushed. It stands down if `core.lock`
   already names this commit or a newer one. When the `image` job also published
   `runcove/artifacts-renderer:<sha12>` (`PUBLISHED renderer image=...`), the same commit writes
   `renderer.lock` (one line, the renderer's `<repo>:<sha12>@sha256:<digest>`, created if absent), so one
   PR moves both. If the renderer step failed or reused a tag, only `core.lock` moves and the
   renderer pin stays where it was until the next run that publishes one. The stand-down rules read
   `core.lock` only; an existing `renderer.lock` that is not exactly one renderer ref is refused, not
   overwritten.
3. ream-homelab's CI runs the combined suite; green, the PR merges by itself. Red, it stays open
   for this office.
4. ream-homelab's `image` job builds the deployed image, and its last step, `flux tags`, pushes it as a
   `main-<stamp>-<sha12>` pair (the app image and, when `renderer.lock`'s tag equals `core.lock`'s, the renderer image)
   to the private `ream-deploy` org, printing a `flux-tags: TAGGED image=... digest=...` line per tag. Production follows
   those pairs: homelab's lander on baba deploys only a complete pair and commits its image lines to homelab main, and
   Flux deploys them. There is no pin PR any more (ream-homelab's `pin` job is removed, runcove-5t3oj.209), so no merge by the
   homelab maintainer is needed. The renderer moves only when `renderer.lock`'s tag equals `core.lock`'s; when it lags,
   only an app tag is pushed, the lander skips a lone tag, and nothing deploys until the two locks match again.
   **The two digests are
   now checked in two places.** Here, the core step of the `image` job refuses a core digest equal to the
   full image's, which is the renderer's. In ream-homelab, `pin-pr.sh --check-renderer-lock` is to
   refuse a `renderer.lock` whose digest equals `core.lock`'s (that check is added in ream-homelab,
   separately from this repo's change, and agreed with homelab). Homelab's `ream-renderer-pod-guard.sh`
   checks only the renderer image's repository name (`artifacts-renderer:<12 hex>@sha256:`); it does not
   compare digests, and the deployed app image (core plus ream-homelab's plug-ins layer) can never equal
   the renderer's anyway. The renderer's tag still follows the app's (`renderer.lock` tag equals
   `core.lock`'s), but the two files hold different digests.

Needs the secret `CORE_LOCK_TOKEN` on `runcove/artifacts` (write access to ream-homelab, nothing
else; never in a file or on a command line). Without it `core-lock` fails with "CORE_LOCK_TOKEN is
not set". Core's own `pin` job and `pin-pr.sh` are off; `pin-pr.sh` stays only for its selftest in
the `test` job and for a rollback.

## Roll back

Production's rollback is homelab's hand pin of an earlier image (homelab's rollback notes), not a change here. The rest of
this section is about core's own, switched-off `pin` job.

Core's `pin` job, if switched back on, pins `runcove/artifacts:<sha12>`, a plain `full` image with the
browser and without ream-homelab's plug-ins layer, so it is not a rollback for the deployed service
(which is built on `artifacts-core`, no browser, plus the plug-ins). Change the `if:` on the `pin` job in `.forgejo/workflows/ci.yml` (now `(github.repository == 'runcove/artifacts' || github.repository == 'runcove/ream') && false`)
back to its main-only condition, keeping the repository-name conjunct (the workflow-runner guard
refuses a job without it; while the forge repo is renamed to `runcove/ream`, step 2 of 9, it accepts `runcove/artifacts`, `runcove/ream` or a parenthesised `||` of just those two, and goes back to `runcove/ream` alone after), and take `core-lock` off main. Homelab's pin lander must also accept `runcove/artifacts` as a source
again, which is the homelab maintainer's change; without it the pin PRs are refused. Close any open
`core-lock/next` PR on ream-homelab by hand.
