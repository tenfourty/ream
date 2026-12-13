# An embargoed security fix: staging it for security to read

Since 12 Dec 2026 every Ream fix, a security fix included, lands on public `main` with neutral
wording (`docs/decisions.md`, 12 Dec 2026). Since 13 Dec 2026 the private repo
`runcove-sec/artifacts-sec` is only a **read-only staging place**: the one way to let security read
an embargoed fix before it is published, because security's VM cannot reach the management machine
(`docs/decisions.md`, 13 Dec 2026). It has no CI, builds no image and pins nothing; nothing in it is
deployed. It holds only fixes that are not yet out.

## The steps

1. **Build and review it locally.** Write the fix and its tests in the working clone below, run the
   tests the way the repo says (CI on a `ci/` branch is public, so it is not for this: see step 4).
   Commit subjects, code comments and test names name the behaviour, never the weakness, as they
   will once public.
2. **Push it to the staging repo as `sec/<name>`**, from the working clone below, whose only remote
   is `runcove-sec/artifacts-sec`: `PUSH_COUNT=<n> git push origin sec/<name>`. The repo is
   private, a fork of nothing, and has **no push mirror and no pull mirror**.
   Read back by homelab: 13 Dec 2026 05:12Z, by homelab-maintainer (an owner of the
   `runcove-sec` organisation) through the forge API: `GET /api/v1/repos/runcove-sec/artifacts-sec/push_mirrors`
   answered `[]` (no push mirror); `GET /api/v1/repos/runcove-sec/artifacts-sec` gave `mirror: false`,
   empty `mirror_interval` and `original_url` (not a pull mirror), `private: true`, `fork: false`; the
   `runcove-sec` organisation's visibility is `private`. To repeat it:
   `FORGE_AS=<an account with admin on the repo> forge tea api --repo runcove-sec/artifacts-sec repos/runcove-sec/artifacts-sec/push_mirrors`
   (an office account without admin cannot list mirrors; ask the homelab maintainer).
3. **Tell security, in its thread, with the head** (the full commit id of `sec/<name>`, and what to
   read: the branch name on the staging repo). Security reads it there. Wait for its SHIP in that
   thread; a fix security wants changed goes back to step 1 and a new head.
4. **Publish only after security's SHIP in that thread.** Bring the fix to the everyday clone (whose
   `origin` is the public repo) without a remote to the staging repo: in the working clone
   `git format-patch origin/main..sec/<name> -o <dir>`, in the everyday clone `git am <dir>/*.patch`.
   Then push to a public `ci/<name>` branch and land on `main` the usual way. **A public `ci/`
   branch is publication**: the public forge repo mirrors every branch to GitHub, and the branch,
   its CI log and its commits are readable at once. So nothing goes to a public branch before the SHIP.
5. **Once public and deployed, tell security** in the same thread, for its live retest. Then ask the
   homelab maintainer to delete the `sec/<name>` branch, so the repo holds only fixes not yet out. Do not
   delete it yourself: `sec/**` is protected (push only for `artifacts-maintainer`, no force-push) and this
   forge cannot let anyone delete a protected branch. Homelab's scripted step
   `forge-artifacts-sec-access.sh --delete-sec-branches <names>` lifts the rule, deletes only the
   named branches, restores the rule and reads it back. Then `git branch -D sec/<name>` in the working clone.

## Wording of anything public

Until the fix is released, no detail in Telegram, a commit, a PR, a comment or a test name: they say
what the code now does, never what it used to allow. Security reads the wording on the staging
branch too; a subject it finds too revealing is changed before step 4, not after.

## The working clone

Embargoed work happens in its own clone whose ONLY remote is the staging repo, never in the
everyday clone whose `origin` is the public repo:

```bash
git clone https://git.tenfourty.site/runcove-sec/artifacts-sec.git artifacts-sec-work
# or over ssh: git clone git@git-ssh.tenfourty.site:runcove-sec/artifacts-sec.git artifacts-sec-work
cd artifacts-sec-work
lefthook install        # the pre-push guard below lives in this clone's hooks, nowhere else
git remote -v           # exactly one remote, origin, and it is runcove-sec/artifacts-sec
git switch -c sec/<name>
```

The staging repo's `main` is not kept current and nothing builds from it: branch from the public
`main` fetched by URL (`git fetch "$PUB" main`, then `git switch -c sec/<name> FETCH_HEAD`), so the
patch applies cleanly in step 4. The public repo's address depends on whether the forge repo has been
renamed from `runcove/artifacts` to `runcove/ream`; set `PUB` from one test:

```bash
FORGE_AS=<you> forge tea api /repos/runcove/ream     # an answer: use the new name; not found: the old
PUB=https://git.tenfourty.site/runcove/ream.git          # it answered: renamed
PUB=https://git.tenfourty.site/runcove/artifacts.git     # not found: not renamed yet
```

Before the rename never push to `ream.git` (the name does not exist, and a push might create a
repository); after it never use the old name (git over HTTPS does not follow its redirect). Here
`PUB` is only ever fetched.

- **Never add the public repo (or the GitHub mirror) as a remote of this clone.** Fetch it by URL;
  fetching publishes nothing. Never push anything from this clone to the public repo.
- **Never prove a fix on a public `ci/<name>` branch.** A pushed branch of the public repo is public
  at once, with its CI log and its commits. Step 4 comes after the SHIP.
- The pre-push guard `scripts/guards/sec-branch-guard.sh` backs this up: it refuses any push of a
  `sec/*` branch or tag (in any letter case, by either side of the refspec, and `HEAD` while on a
  `sec/` branch) to a remote that is not exactly `runcove-sec/artifacts-sec` on the forge: https
  on `git.tenfourty.site`, or ssh (`ssh://` or `git@host:owner/repo`, port 22 or none) on
  `git.tenfourty.site` or on the forge's ssh endpoint `git-ssh.tenfourty.site`; https on
  `git-ssh.tenfourty.site`, any other host or lookalike of it, and any other port are refused. It also
  refuses by content: a push whose commit is, or builds on, the tip of a local `sec/*` branch or
  tag is refused under whatever name it goes (`HEAD~0:main`, `@{-1}:main`, a raw commit id, a
  `main` with the fix merged in). That is why the fix reaches the public repo as a patch from the
  everyday clone, which has no `sec/*` ref. The repository's old name `runcove/artifacts-sec` does not
  pass either, because a redirect from it is not the repository. It has no override and it is only a
  back-up: the clone with one remote is the main control. Deleting a `sec/*` ref on a public remote is
  allowed (the clean-up of a leak) and prints a note: it undoes nothing, so tell security.
- **`runcove-sec/artifacts-sec` must never be made public**, given a mirror (push or pull), forked,
  or moved to an owner that is not private: the staged fix and the talk about it would be public with
  it. If someone adds a mirror, tell the homelab maintainer and security at once.
