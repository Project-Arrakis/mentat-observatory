# Releasing

This repository follows the organization's release requirement, Requirement 34: one release scheme for every repository. This page is the monitor's side of it: what the files are, what the maintainer runs, and what an installation pins to. *Operator* decides and approves, *maintainer* runs the tag and release commands, *Admin* is the GitHub role.

## The scheme in short

- Versions are SemVer. A tag is `vX.Y.Z` (final), `vX.Y.Z-beta.N` (feature-complete, on a test target) or `vX.Y.Z-rc.N` (frozen except fixes, every check green, evidence complete). `-alpha.N` exists but is never published. The stage is dotted (`rc.10` sorts above `rc.9`).
- **`VERSION` holds the target `X.Y.Z`, never the stage.** The stage lives only in the tag.
- **The final is the same commit as the last accepted `-rc.N`**, tagged again. A fix is a new commit and the next `-rc.N`. An accepted beta is not promoted: its commit gets `-rc.1` first.
- Tags are annotated, made on a commit that is on `main`, and never moved, renamed or deleted (a documented emergency repair approved by the operator is the one exception). A mistake is answered by a new tag.
- Only a final release is marked Latest. Production installs a final tag only.
- **Tagging is publishing**: pushing the tag runs `.github/workflows/release.yml`, which creates the GitHub release. The release has no files: it is the notes.

## The files

| File | What it does |
|---|---|
| `VERSION` | The target version. |
| `lib/release_check.py` | The tag check and the pre-tag check, the release notes from `CHANGELOG.md`, the check-run gate, and the lookup of the candidate behind a final. Standard library only; it changes nothing. |
| `lib/verify-release.sh` | Run by `install.sh --tag`: checks that the checkout is exactly that annotated tag. |
| `.github/workflows/release.yml` | On a `v*` tag (or run by hand on `main` with an existing tag): verify, then create or resume the release as a draft, fill the notes, publish. |
| `tests/test_release_check.py`, `tests/test_verify_release.py` | Their tests, run by the `Shell Test Suite (bats)` job. |

The tag check fails unless: the tag has the right shape; `VERSION` at the commit equals the tag without `v` and without the stage; `CHANGELOG.md` at the commit has a non-empty `## [X.Y.Z] - YYYY-MM-DD` section; the commit is on `origin/main`; the tag is annotated and points at that commit; and, for a final tag, an annotated `-rc.N` tag of the same `X.Y.Z` points at the same commit. The workflow also requires every check run of the commit to have finished and succeeded, with `Shell Test Suite (bats)` and `CI Gate` among them.

## Cutting a release (the maintainer)

`<FULL_SHA>` is the full 40-digit commit id of the merged release PR.

1. **Release PR** (branch `release/X.Y.Z`, own issue): set `VERSION` to `X.Y.Z`; in `CHANGELOG.md` move the entries under `## [X.Y.Z] - date` (the PR's merge date) and keep `## [Unreleased]` above it; link the evidence. Merge it.
2. **Pre-tag check**, on the merged commit, before any tag exists:

   ```sh
   git fetch origin --tags
   python3 -I lib/release_check.py check --tag vX.Y.Z-rc.1 --ref <FULL_SHA> --pre-tag
   python3 -I lib/release_check.py notes --tag vX.Y.Z-rc.1 --ref <FULL_SHA>
   gh api "repos/<OWNER>/<REPO>/commits/<FULL_SHA>/check-runs?per_page=100" --paginate > runs.json
   python3 -I lib/release_check.py checks --json runs.json --require "Shell Test Suite (bats)" --require "CI Gate"
   ```

   Each must print `ok` (or the notes). The pre-tag check also fails when the tag name is already taken: a tag is never moved, take the next number. The last command is the gate the workflow runs after the tag exists; a red or unfinished check there would leave a tag that cannot be released, so it is run first. Tag creation is the last step.
3. **Tag the candidate** (Admin only, once the tag ruleset is on):

   ```sh
   git tag -a vX.Y.Z-rc.1 <FULL_SHA> -m "mentat-observatory X.Y.Z release candidate 1"
   git push origin refs/tags/vX.Y.Z-rc.1
   ```

   The workflow creates a draft, writes the notes from the changelog section, and publishes a pre-release that is not Latest. If a step fails, fix the cause and run the workflow again from the Actions tab with the tag as input: it resumes the same draft and never moves the tag. A release that is already published is left alone.
4. **Run the candidate on the test target** (`install.sh --target test --tag <tag>`), record the evidence and the operator's acceptance. A fix goes in as an ordinary PR that adds its line under the same `## [X.Y.Z]` section, and the next candidate is tagged.
5. **Promote**: the final is the same commit as the last accepted `-rc.N`.

   ```sh
   python3 -I lib/release_check.py check --tag vX.Y.Z --ref <FULL_SHA> --pre-tag
   git tag -a vX.Y.Z <FULL_SHA> -m "mentat-observatory X.Y.Z"
   git push origin refs/tags/vX.Y.Z
   ```

   The workflow writes the same notes and publishes the final as Latest. There are no assets to promote; if a candidate ever has some, the workflow stops, because the checksum check of the promotion is not written yet.

A production emergency may shorten only the time a candidate spends on the test target. It never skips the `-rc.N`, the same-commit rule or the evidence, and the shortening, its reason and the operator's approval are recorded in the evidence.

## Installing (the operator)

On the host: `git fetch origin --tags`, `git checkout --detach <tag>`, then `bash install.sh --tag <tag>` (production takes a final tag only; `--target test` also takes a candidate tag or a full commit id). The script prints the tag, the full commit id, whether it is on `origin/main` and the stage, and refuses a lightweight tag, a commit that is not on `origin/main`, a bare commit id or a candidate tag on production, and a checkout that is not exactly that commit or has changed files. Write down the tag, the commit and the date; rollback is the previous tag written down at the last install. The first tagged install has no previous tag: its rollback target is the bare commit that ran before it, a one-time exception. `install.sh` does not edit the crontab; the cron entries point into the checkout, so a new tag takes effect when the checkout moves.

## Not yet in place

Signed tags and build-provenance attestations are on the security roadmap and not required yet; a tag gives traceability, not authenticity. The tag rulesets and "Immutable releases" are repository settings that the operator owns; the maintainer applies them once the first release has worked (the JSON is in the adoption pull request).
