# {octicon}`workflow` Reusable workflows

The `repomatic` CLI is invoked in CI from [reusable GitHub Actions workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows). You configure behavior via [`[tool.repomatic]`](configuration.md) in `pyproject.toml`; the workflows trigger jobs and wire their outputs together, the CLI does the work.

## Example usage

The fastest way to adopt these workflows is with `repomatic init` (see [Quick start](install.md#quick-start)). It generates all the thin-caller workflow files for you.

If you prefer to set up a single workflow manually, create a `.github/workflows/lint.yaml` file [using the `uses` syntax](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows#calling-a-reusable-workflow). The caller needs every trigger and every secret of the workflow it calls, and `lint-repo` warns when one is missing. Its job also needs a `permissions:` block with the scopes of the workflow it calls, because the default token of a new repository is read-only:

```{code-block} yaml
name: Lint
on:
  workflow_dispatch:
  push:
  pull_request:

permissions: {}

jobs:
  lint:
    uses: kdeldycke/repomatic/.github/workflows/lint.yaml@v8.6.0
    permissions:
      contents: read
    secrets:
      CLOUDFLARE_API_TOKEN: ${{ secrets.CLOUDFLARE_API_TOKEN }}
      CLOUDFLARE_R2_ACCESS_KEY_ID: ${{ secrets.CLOUDFLARE_R2_ACCESS_KEY_ID }}
      CLOUDFLARE_R2_SECRET_ACCESS_KEY: ${{ secrets.CLOUDFLARE_R2_SECRET_ACCESS_KEY }}
      REPOMATIC_NOTIFICATIONS_PAT: ${{ secrets.REPOMATIC_NOTIFICATIONS_PAT }}
      REPOMATIC_PAT: ${{ secrets.REPOMATIC_PAT }}
      VIRUSTOTAL_API_KEY: ${{ secrets.VIRUSTOTAL_API_KEY }}
```

## GitHub Actions limitations

GitHub Actions has several design limitations that the workflows work around:

| Limitation                                                                                                                                                                       | Status           | Addressed by                                                                                                                                                                                                                                                                                    |
| :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :--------------- | :---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [No conditional step groups](https://github.com/orgs/community/discussions/43467)                                                                                                | ✅ Addressed     | [`metadata` job](#what-is-this-metadata-job) + [`repomatic show-metadata`](cli.md)                                                                                                                                                                                                              |
| [Workflow inputs only accept strings](https://github.com/actions/runner/issues/1483)                                                                                             | ✅ Addressed     | String parsing in [`repomatic`](cli.md)                                                                                                                                                                                                                                                         |
| [Matrix outputs not cumulative](https://github.com/actions/runner/issues/1835)                                                                                                   | ✅ Addressed     | [`metadata`](#what-is-this-metadata-job) pre-computes matrices                                                                                                                                                                                                                                  |
| [Static matrix can't express conditional dimensions](https://github.com/orgs/community/discussions/9044) or [array excludes](https://github.com/orgs/community/discussions/7835) | ✅ Addressed     | [Dynamic test matrices](#dynamic-test-matrices) via [`[tool.repomatic.test-matrix]`](configuration.md)                                                                                                                                                                                          |
| [`cancel-in-progress` evaluated on new run, not old](https://github.com/orgs/community/discussions/69704)                                                                        | ✅ Addressed     | [SHA-based concurrency groups](security.md#concurrency-and-cancellation) in [`release.yaml`](#github-workflows-release-yaml-jobs), [`tests.yaml`](#github-workflows-tests-yaml-jobs), [`autofix.yaml`](#github-workflows-autofix-yaml-jobs) and [`lint.yaml`](#github-workflows-lint-yaml-jobs) |
| [Cross-event concurrency cancellation](https://docs.github.com/en/actions/writing-workflows/choosing-what-your-workflow-does/control-the-concurrency-of-workflows-and-jobs)      | ✅ Addressed     | [`event_name` in `changelog.yaml` concurrency group](security.md#concurrency-and-cancellation)                                                                                                                                                                                                  |
| [PR close doesn't cancel runs](https://github.com/orgs/community/discussions/25432)                                                                                              | ✅ Addressed     | [`cancel-runs.yaml`](#github-workflows-cancel-runs-yaml-jobs)                                                                                                                                                                                                                                   |
| [`pull_request.branches-ignore` filters base branch, not head](https://github.com/actions/runner/issues/1591)                                                                    | ✅ Addressed     | `github.head_ref` check in `metadata` job's `if:`, propagated via `needs:`. See [`tests.yaml`](#github-workflows-tests-yaml-jobs), [`lint.yaml`](#github-workflows-lint-yaml-jobs), [`labels.yaml`](#github-workflows-labels-yaml-jobs)                                                         |
| [`pull_request` workflow read from the merge commit](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows)                           | ✅ Addressed     | A sync pull request restoring a removed trigger re-enables it for itself: [exclude the workflow](configuration.md#diverging-from-a-managed-file)                                                                                                                                                |
| [`GITHUB_TOKEN` can't modify workflow files](https://github.com/orgs/community/discussions/26583)                                                                                | ✅ Addressed     | [`REPOMATIC_PAT` fine-grained PAT](security.md#permissions-and-token)                                                                                                                                                                                                                           |
| [Tag pushes from Actions don't trigger workflows](https://docs.github.com/en/actions/using-workflows/triggering-a-workflow#triggering-a-workflow-from-a-workflow)                | ✅ Addressed     | [Custom PAT](security.md#permissions-and-token) for tag operations                                                                                                                                                                                                                              |
| [Default input values not propagated across events](https://github.com/orgs/community/discussions/29242)                                                                         | ✅ Addressed     | Manual defaults in `env:` section                                                                                                                                                                                                                                                               |
| [`head_commit` only has latest commit in multi-commit pushes](https://docs.github.com/en/webhooks/webhook-events-and-payloads#push)                                              | ✅ Addressed     | [`repomatic show-metadata`](#what-is-this-metadata-job) extracts full commit range                                                                                                                                                                                                              |
| [`actions/checkout` uses merge commit for PRs](https://github.com/actions/checkout/issues/426)                                                                                   | ✅ Addressed     | Explicit `ref: github.event.pull_request.head.sha`                                                                                                                                                                                                                                              |
| [Multiline output encoding fragile](https://github.com/orgs/community/discussions/26288)                                                                                         | ✅ Addressed     | Random delimiters in `repomatic/github/outputs.py`                                                                                                                                                                                                                                              |
| [`workflow_run.head_sha` stale after upstream commits](https://github.com/actions/checkout/issues/1425)                                                                          | ✅ Addressed     | Always use `github.sha` in [`changelog.yaml`](#github-workflows-changelog-yaml-jobs) checkout; see [`workflow_run` checkout pitfall](#workflow-run-checkout-pitfall)                                                                                                                            |
| [Windows default shell swallows non-zero exit codes](https://github.com/actions/runner/issues/351)                                                                               | ✅ Addressed     | Force `bash` shell with `set -e` in [`tests.yaml`](#github-workflows-tests-yaml-jobs)                                                                                                                                                                                                           |
| [Windows runners use non-UTF-8 encoding for redirected output](https://github.com/actions/runner/issues/2451)                                                                    | ✅ Addressed     | Set `PYTHONIOENCODING=utf8` in [`tests.yaml`](#github-workflows-tests-yaml-jobs); [click#2121](https://github.com/pallets/click/issues/2121)                                                                                                                                                    |
| [Branch deletion doesn't cancel runs](https://github.com/orgs/community/discussions/137976)                                                                                      | ❌ Not addressed | Same root cause as PR close; partially mitigated by [`cancel-runs.yaml`](#github-workflows-cancel-runs-yaml-jobs) since branch deletion typically follows PR closure                                                                                                                            |
| [No native way to depend on all matrix jobs completing](https://github.com/orgs/community/discussions/26822)                                                                     | ❌ Not addressed | GitHub limitation; use `needs:` with a summary job as workaround                                                                                                                                                                                                                                |
| [No default `timeout-minutes`, so an uncapped job runs 6 hours](https://docs.github.com/en/actions/reference/limits)                                                             | ✅ Addressed     | [Per-job runtime caps](#job-runtime-caps), enforced by `tests/test_workflows.py::test_every_job_caps_its_runtime`                                                                                                                                                                               |

## Job runtime caps

Every job that occupies a runner declares `timeout-minutes`. GitHub offers no workflow-level or organization-level default for it, so the key has to be repeated on each job, and a job that omits it runs until the platform's [6-hour ceiling](https://docs.github.com/en/actions/reference/limits). That default is the wrong shape for a shared account: the macOS and Windows runner pools are capped per account and shared by every repository in it, so one hung cell starves all the others for the rest of those six hours. The cost of the omission lands on projects that have nothing to do with the workflow that hung.

The caps are runaway backstops, not performance budgets. Each leaves headroom above the measured worst case of the jobs it covers, so ordinary growth does not trip one. The worst cases are the longest whole-job wall-clock among recent successful runs, measured at `8.0.0`, except the `tests` figure, measured at `9.0.0` for [§ Speed tendencies](test-matrix.md#speed-tendencies). [`repomatic job-timings`](test-matrix.md#measuring-your-own) reads the same figure per runner image:

| Cap        | Applies to                                                                                                          | Measured worst case                                                                             |
| :--------- | :------------------------------------------------------------------------------------------------------------------ | :---------------------------------------------------------------------------------------------- |
| 10 minutes | `test-binaries`'s per-target smoke test, gated to release commits                                                   | 4.9 min (`test-binaries` on `macos-26-intel`)                                                   |
| 15 minutes | Bounded local work or a handful of API calls: linting, formatting, `metadata`, the sync jobs, label management      | 1.9 min (`format-markdown`)                                                                     |
| 30 minutes | Jobs that provision a toolchain, iterate a matrix cell, poll an external service, or paginate a whole issue history | 5.8 min (`scan-virustotal`, releases `8.0.0` to `8.6.0`), 9.4 min (`tests` on `macos-26-intel`) |
| 45 minutes | `compile-binaries`, and `check-broken-links` whose crawl is paced by other people's servers                         | 32.0 min (`compile-binaries` on `macos-26-intel`), 22.4 min (the link crawl)                    |

Two jobs carry no cap, and cannot: `release.yaml`'s `build` and `release` delegate to a reusable workflow via `uses:`, where GitHub accepts only `name`, `uses`, `with`, `secrets`, `needs`, `if` and `permissions`. Their runtime is bounded by the caps on the jobs of the workflow they call.

Downstream repositories inherit all of this: the caps live on the reusable workflows' own jobs, so a thin caller gets them without configuring anything.

(github-workflows-autofix-yaml-jobs)=

## 🪄 [`.github/workflows/autofix.yaml` jobs](https://github.com/kdeldycke/repomatic/blob/main/.github/workflows/autofix.yaml)

This workflow runs on every push to `main` and on a **weekly schedule** so quiet repos that see few pushes still receive dependency and pin updates automatically. Version-bump pushes (a release's `[changelog]` pair, manual major/minor bumps) skip every job: those commits are machine-generated and ship-gated, and any drift they could introduce is caught by the next ordinary push or the weekly sweep.

*Setup* — guide new users through initial configuration:

### 📖 Setup guide (`setup-guide`)

- Detects missing `REPOMATIC_PAT` secret and opens an issue with step-by-step setup instructions
- When the PAT is present, validates its administration, contents, issues, pull requests and Dependabot alerts permissions using the same checks as `lint-repo`. It cannot validate Workflows: GitHub lists only write endpoints for that permission, so no read-only call can tell whether the token holds it
- Keeps the issue open with a diagnostic table when the PAT exists but permissions are incomplete
- Keeps the issue open while the PAT also has access to another repository of the same owner, and names that repository in the token step, using the same check as `lint-repo`
- Keeps the issue open while `.github/dependabot.yml` asks for an update that a repomatic job runs, or does not parse, using the verdict of the `superseded-dependabot-updates` check of `lint-repo`
- For projects published to PyPI, probes the latest release's PEP 740 provenance and keeps the issue open until a successful OIDC-attested upload confirms the [Trusted Publisher entry](https://docs.pypi.org/trusted-publishers/adding-a-publisher/) is registered for this repo's own `release.yaml`
- Includes the setup step of whichever host `site.deploy` names, and only that one: the GitHub Pages deployment source (Sphinx projects, the only ones repomatic publishes there), or the Cloudflare Worker and its deploy token (any repository declaring the target, since a site built by its own workflow needs the same secret). A site that also declares `site.cloudflare-r2-bucket` gets one more step, for the R2 bucket and its upload key pair, and the issue stays open until both keys are set
- When Nuitka binary compilation is active, includes a VirusTotal API key setup step and keeps the issue open until the key is configured
- When the unsubscribe workflow is enabled (`notification.unsubscribe = true`), includes a notifications token setup step and keeps the issue open until `REPOMATIC_NOTIFICATIONS_PAT` is configured
- Leaves out the fork PR approval step and the Secret Protection step on a private repository: GitHub has no such policy there, and Secret Protection needs a paid license. On a private repository whose plan has no rulesets, like GitHub Free, it also leaves out the branch protection step: the `branch-ruleset-on-default` check of `lint-repo` still warns that the branch is open to deletion and force pushes
- On a public awesome list, recommends restricting pull requests to collaborators, so outsiders suggest links through the `new-link` issue form. No setting records the choice to keep outside pull requests, so this step never holds the issue open
- Recommends turning off wikis, projects and discussions, and deleting each head branch once its pull request merges, with one `gh api` call. A second step asks to turn off comments on individual commits, and to turn on the auto-close of the issues a merged pull request links. No API reaches those two settings, so that step renders as incomplete on every run. Neither step holds the issue open, since a project may keep any of these settings on purpose
- Automatically closes the issue once the secret is configured and all permissions are verified. The run that closes it first rewrites its body, so the closed issue shows the marks of that run
- **Skipped if**:
  - the event is not a push or a `workflow_dispatch`, like the weekly schedule
  - `setup-guide = false` in `[tool.repomatic]`

### 🖥️ Sync runner images (`sync-runner-images`)

- Looks every runner label this repository runs up in the [*Available Images* table](https://github.com/actions/runner-images#available-images), and opens a pull request carrying the mechanical half of whatever it finds, so the decision is made against a real CI run rather than against a description
- A **retirement** rewrites every literal `runs-on:` naming a deprecated image onto its successor. A released image always wins over a preview, since a forced move should not trade a known deadline for an unknown one; a newer preview passed over is named in the pull request body rather than taken
- An **upgrade** to a strictly newer *version* has two halves. Every literal `runs-on:` naming the old image is rewritten onto the new one, since a matrix cell cannot reach a job that names its image outright. The full test matrix also gains the image as a `continue-on-error` probe (`test-matrix.variations.os` plus a `test-matrix.unstable` entry)
- The probe half is skipped when the matrix already runs the successor: its `unstable` entry marks every cell on that image `continue-on-error`, so one job left pinned to an older image would otherwise stop the current image from gating the build. The rewrite half still applies, and is what stops that job being left behind
- A rewritten `runs-on:` is evidenced by the proposal's own CI run only for a job that run executes. A workflow triggered by `schedule` or `workflow_dispatch` alone shows nothing on the pull request, so review its diff rather than its checks
- Strictly newer by **version** is what separates an upgrade from a flavour. `Windows 11 Arm64 with Visual Studio 2026` sits at the same version as `Windows 11 Arm64`: a different toolchain, not a newer image, and it is never proposed as one
- Nothing bumps a `runs-on:` value automatically (`sync-action-pins` rewrites `uses:` references, `sync-workflow-pins` rewrites version literals), so a retirement otherwise arrives as a failing build with no warning
- Only literal `runs-on:` values are rewritten. A value built from an expression draws on a matrix axis, which the axis owner moves
- A retirement also moves an image the repository lists itself in `[tool.repomatic.test-matrix]`, the one axis it owns. Its `include`, `full-include` and `replace` entries move onto the successor. A `variations.os` entry moves too, or goes when the full matrix already runs the successor
- A retiring image that a job's own matrix lists outright, like a literal `os:` list, is reported but never rewritten: the pull request body and a workflow annotation name the job, to move by hand
- The announcement feed is deliberately not read. It reports what changed for anyone; the table reports what is true here, and only the second decides anything. The cost is that GitHub badges an image `deprecated` when deprecation *begins* rather than when it is announced, so a retirement surfaces months later than the feed would have shown it, still well before the image stops working
- **Runs on**: the weekly schedule and manual `workflow_dispatch` only
- **Requires**:
  - `REPOMATIC_PAT` secret with workflows write permission: the pull request rewrites `.github/workflows/*.yaml`, which the default `GITHUB_TOKEN` cannot push
- **Skipped if**:
  - `sync-runner-images.sync = false` in `[tool.repomatic]`, for a repository that moves its runner images by hand
  - A label is named in `[tool.repomatic.sync-runner-images] ignore`, which is how a declined proposal stays declined: a `sync-*` job regenerates on every run, so closing its pull request alone brings the proposal back
  - The *Available Images* table cannot be read or parsed, which fails closed

*Formatters* — rewrite files to enforce canonical style:

### 🐍 Format Python (`format-python`)

- Auto-formats Python code using [`ruff`](https://github.com/astral-sh/ruff): `ruff check --fix` applies the safe fixes, whatever the `fix` setting of the project, then `ruff format` runs
- Then runs `repomatic fix-long-lines` on the comment and docstring lines that Ruff's `E501` or `W505` reports: the words past the limit move into the next line of a docstring paragraph, or of a wrapped comment paragraph, and open a new line otherwise
- When the project has no `[tool.ruff]` section or `ruff.toml`, [repomatic's bundled config](https://github.com/kdeldycke/repomatic/blob/main/repomatic/data/ruff.toml) is applied at runtime: Ruff's own default rules, with `preview = true`
- **Requires**:
  - Python files (`**/*.{py,pyi,pyw,pyx,ipynb}`) in the repository, or
  - documentation files (`**/*.{markdown,mdown,mkdn,mdwn,mkd,md,mdtxt,mdtext,mdx,rst,tex}`)

```{todo}
Collapse the job's two Ruff steps, `check` then `format`, into one invocation once Ruff unifies linting and formatting behind a single command: [astral-sh/ruff#8232](https://github.com/astral-sh/ruff/issues/8232). Drop the `fix-long-lines` step and its command once Ruff wraps long comments and docstrings: [astral-sh/ruff#7414](https://github.com/astral-sh/ruff/issues/7414).
```

### 📐 Format `pyproject.toml` (`format-pyproject`)

- Auto-formats `pyproject.toml` using [`pyproject-fmt`](https://github.com/tox-dev/pyproject-fmt)
- **Requires**:
  - Python project with a `pyproject.toml` file

### ✍️ Format Markdown (`format-markdown`)

- Auto-formats Markdown files using [`mdformat`](https://github.com/hukkin/mdformat) and its plugins
- On an `awesome-*` repository, follows up with `repomatic fix-awesome-toc` to delete the table-of-contents entries [awesome-lint forbids](https://github.com/sindresorhus/awesome-lint/blob/v2.2.2/rules/toc.js#L14-L18), from `readme.md` and from every `readme.{lang}.md` translation beside it
- **Requires**:
  - Markdown files (`**/*.{markdown,mdown,mkdn,mdwn,mkd,md,mdtxt,mdtext,mdx}`) in the repository

### 🐚 Format Shell (`format-shell`)

- Auto-formats shell scripts using [`shfmt`](https://github.com/mvdan/sh)
- **Requires**:
  - Shell files (`**/*.{bash,bats,ksh,mksh,sh}`), Zsh files (`**/*.zsh`) or shell dotfiles (`.bashrc`, `.zshrc`, `.profile`, etc.) in the repository

### 🔧 Format JSON (`format-json`)

- Auto-formats JSON and JSONC files using [Biome](https://github.com/biomejs/biome)
- **Requires**:
  - JSON files (`**/*.{json,jsonc}`, `**/.code-workspace`, `!**/package-lock.json`) in the repository

### 🔧 Format JavaScript (`format-javascript`)

- Auto-formats JavaScript files using [Biome](https://github.com/biomejs/biome), through `repomatic run biome --paths javascript_files`
- **Requires**:
  - JavaScript files (`**/*.{js,cjs,mjs,jsx}`, `!**/*.min.js`, `!**/node_modules/**`) in the repository

*Fixers* — correct or improve existing content in-place:

### ✏️ Fix typos (`fix-typos`)

- Automatically fixes typos in the codebase using [`typos`](https://github.com/crate-ci/typos)
- Checks hidden files and directories too (`.github/`, `.claude/`) in a repository that [adopted](configuration.md#adopting-a-tool-config) the bundled `[tool.typos]` config. It skips `.git`, and the `.gitignore` and `.mailmap` files that sync jobs maintain.
- Skips the dependency graph that [`update-dep-graph`](#update-dependency-graph-update-dep-graph) writes to [`dependency-graph.output`](configuration.md#dependency-graph-output), with or without a typos config in the repository: package names like `certifi` are not words.
- Fails on a typo it cannot fix, like a word for which typos offers more than one correction: typos leaves that word unchanged and exits `2`. The job still syncs its pull request first: it publishes the fixes of the run, or closes a stale pull request. A second typos run then fails the job. Correct the word by hand, or accept it in `[tool.typos]`.

### 🛡️ Fix vulnerable dependencies (`fix-vulnerable-deps`)

- Invokes [`repomatic audit --fix`](cli.md#repomatic-audit), which detects vulnerable packages from two advisory sources, unioned and deduplicated per locked version of a package by advisory identity (a shared `advisory_id` or a cross-referenced CVE/GHSA/PYSEC alias):
  - [`uv audit`](https://docs.astral.sh/uv/reference/cli/#uv-audit) against the [Python Packaging Advisory Database](https://github.com/pypa/advisory-database) (OSV-backed). Works locally and in CI without a GitHub token.
  - The repository's [Dependabot alerts](https://docs.github.com/en/code-security/dependabot/dependabot-alerts/about-dependabot-alerts) feed against the [GitHub Advisory Database](https://github.com/advisories). Catches CVEs (including transitive `uv.lock` packages) that the PyPA database has not yet ingested. An alert names a vulnerable range, which the job matches against each version the lock holds.
- Upgrades with `uv lock --upgrade-package` within the [`exclude-newer`](https://docs.astral.sh/uv/reference/settings/#exclude-newer) cooldown first. Only a package that this leaves vulnerable gets a second upgrade with the [`--exclude-newer-package`](https://docs.astral.sh/uv/reference/settings/#exclude-newer-package) bypass, which reaches a fix released inside the cooldown.
- Audits the upgraded lock again, and keeps the upgrade of a package only when the lock then matches fewer of its advisories. A package with no fix in reach gets no version bump and no cooldown bypass.
- PR body includes a table of the vulnerabilities the upgrade fixes (with the source database that surfaced each one), a table of the ones it leaves, and the updated package versions with release notes
- Opens no pull request when no patched release is in reach, and restores the lockfile to how the job found it, since `uv` records the cooldown bypass in its `[options]` table even when the resolution does not move. A patched release is out of reach in two cases:
  - Another dependency caps the vulnerable package below it. `uv lock --upgrade-package` keeps the old version instead of failing, so the alert stays open until that cap lifts.
  - It needs a newer Python than the `requires-python` floor of the project. uv then [forks the resolution](https://docs.astral.sh/uv/reference/settings/#fork-strategy) and keeps the vulnerable version for the older Pythons. Raising the floor to the one of the patched release removes it.
- **Requires**:
  - Python project with a `pyproject.toml` file
  - `uv` >= `0.11.15`, for the `uv audit --output-format json` output that `repomatic audit` parses. An older `uv` rejects the flag, and the job fails on uv's own error rather than silently scanning nothing
  - For the GitHub Advisory Database source: a token that can read the Dependabot alerts, and Dependabot alerts enabled on the repository. `REPOMATIC_PAT` needs its `Dependabot alerts: Read-only` permission. The workflow `GITHUB_TOKEN` gets the `vulnerability-alerts: read` scope the job grants
- **Skipped if**:
  - `vulnerable-deps.sync = false` in `[tool.repomatic]`

### 🖼️ Format images (`format-images`)

- Losslessly compresses PNG and JPEG images using [`repomatic format-images`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/images.py) with `oxipng` and `jpegoptim`
- Skips files where savings are below `--min-savings` (percentage, default 5%) or `--min-savings-bytes` (absolute, default 1024 bytes)
- **Requires**:
  - Image files (`**/*.{jpeg,jpg,png,webp,avif}`) in the repository

*Syncers* — regenerate files from external sources or project state:

### 🙈 Sync `.gitignore` (`sync-gitignore`)

- Regenerates `.gitignore` from [gitignore.io](https://github.com/toptal/gitignore.io) templates using [`repomatic sync-gitignore`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/cli/repo.py), and creates it in a repository that has none
- **Skipped if**:
  - `gitignore.sync = false` in `[tool.repomatic]`
- **Fails if**: the rebuild would drop a rule the committed `.gitignore` carries, since the generated file replaces it whole. The job lists the rules and stops without opening a pull request; move them into `gitignore.extra-content`, or add `--drop-orphans` to the step to discard them

### 🔄 Sync bumpversion config (`sync-bumpversion`)

- Re-derives the `[tool.bumpversion]` configuration in `pyproject.toml` from the bundled template on every run using [`repomatic sync-bumpversion`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/cli/release.py), overwriting canonical entries while preserving local-only additions
- Keeps the `current_version` that the section already sets. A new section, or one without that key, takes `[project] version`, and keeps the template placeholder only when the project declares no version
- **Requires**:
  - A Python project that builds a distributable, gated on the `is_python_package` metadata key rather than `is_python_project`: a uv virtual project (`[tool.uv] package = false`) has a `[project]` table but nothing to version
- **Skipped if**:
  - `bumpversion.sync = false` in `[tool.repomatic]`

### 🔄 Sync repomatic (`sync-repomatic`)

- Runs [`repomatic init --upgrade --delete-unmodified --delete-excluded`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/init/run.py) to sync all repomatic-managed files: thin-caller workflows, configuration files, and skill definitions
- Upgrades the repository once a newer `repomatic` release clears the [`minimum-release-age`](configuration.md#minimum-release-age) cooldown. The job hands off to that release through `uvx`, so the upstream `uses:` refs, the inline `repomatic==` pins and every managed file move in one pull request titled after that release, like `Upgrade repomatic to v8.6.0`
- The upgrade pull request opens on the version move and the release notes of every release it crosses, then lists their `**Breaking:**` and `**Deprecated:**` entries when there are any. The review command follows, then the warnings the new release printed (like a `[tool.repomatic]` key it no longer knows, or a skill copy whose local edits it overwrote) above the collapsed output of `repomatic init`. The newest release the cooldown still holds back comes last
- Never moves the upstream pin back: a release pinned by hand inside the cooldown stays, and the job only regenerates its files. Set `upstream-pin.sync = false` in `[tool.repomatic]` to keep syncing at the pinned release
- Removes unmodified config files identical to bundled defaults and cleans up excluded or stale files (disabled opt-in workflows, auto-excluded skills)
- Deletes `.github/dependabot.yml` or `.github/dependabot.yaml` when a repomatic job already runs every update it asks for, as the `superseded-dependabot-updates` check of [`lint-repo`](#lint-repository-metadata-lint-repo) reports. A file that also asks for another update stays, and so does a file that does not parse. An entry below `dependabot` in [`lint-repo.declined`](configuration.md#lint-repo-declined) keeps the file too
- Prunes orphans of assets repomatic has dropped (renamed or removed skills, agents, workflows or other bundled files, like the `debug.yaml` workflow), so an upstream rename propagates automatically instead of leaving a stale file behind. A release prunes only what its own major series dropped: a repository on an older series upgrades to the last release of that series first. A copy of a skill, an agent or another bundled file is deleted when its content matches any version repomatic shipped; a removed reusable workflow's thin-caller is deleted when its `uses:` line still points at the dropped upstream workflow. A locally modified copy (edited content, or a thin-caller with extra jobs) is reported for manual review, never deleted. Pass `--keep-removed` to report these without deleting, or `--delete-removed-modified` to also delete locally modified ones
- In the upstream repository, regenerates bundled data files from the project's own config (workflows are excluded via `[tool.repomatic]`)
- The upgrade pull request gives the command launching the [`/repomatic-upgrade`](agent-skills.md) skill with both versions filled in, to run once the pull request is merged. The skill applies what the new release lets the repository adopt, reuse or drop, then audits the drift against the adopted tag. It commits the upgrade, then its own changes, and pushes nothing. A manual `repomatic init` that moves the upstream pin prints the same command as its last next step, in place of the commit-and-push step, and records the run in `.git/repomatic/upgrade.json` for the skill to read. When the new release pins a tool that the cooldown still holds back, its first next step names that pin, and the `exclude-newer-package` entry to add when one can admit it

### 🫣 Sync `.git-blame-ignore-revs` (`sync-blame-ignore-revs`)

- Appends the commit of each merged `format-*` pull request to `.git-blame-ignore-revs` using [`repomatic sync-blame-ignore-revs`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/blame_ignore_revs.py), so `git blame` skips those commits. `format-images` stays out, since `git blame` does not read binary files
- Reads from the GitHub API the commit that each pull request put on the default branch, since a rebase or squash merge gives it a new SHA. Skips a pull request with more than one commit, and never adds a SHA that the file already mentions, even in a comment
- The [`/repomatic-blame-ignore`](agent-skills.md) skill writes the first version of the file, with the reformatting commits that no formatter pull request made
- The blame view of GitHub reads the file by itself. For a local `git blame`, set `blame.ignoreRevsFile` to `:(optional).git-blame-ignore-revs` once in the global git configuration: git `2.52.0` and later skip it in a repository without the file
- **Requires**:
  - A `.git-blame-ignore-revs` file in the repository root
- **Skipped if**:
  - `blame-ignore-revs.sync = false` in `[tool.repomatic]`

### 📬 Sync `.mailmap` (`sync-mailmap`)

- Keeps `.mailmap` file up to date with contributors using [`repomatic sync-mailmap`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/mailmap.py)
- **Requires**:
  - A `.mailmap` file in the repository root
- **Skipped if**:
  - `mailmap.sync = false` in `[tool.repomatic]`

### 🔗 Sync dependencies (`sync-deps`)

One consolidated job runs four dependency updaters on a shared runner, sharing a single `actions/checkout`, `astral-sh/setup-uv`, and a cached `~/.cache/repomatic` directory (repomatic's TTL-gated HTTP cache of PyPI/GitHub/npm release metadata) across all four updaters. The cache is saved under the run's own key and restored from the newest previous run, so the job first runs [`repomatic prune-caches`](cli.md#repomatic-prune-caches) to delete the older entries nothing reads again.

The job runs them through one [`repomatic sync-deps --pr-sync`](cli.md#repomatic-sync-deps) call. Each updater still opens its own pull request on its own branch (`sync-dep-sources`, `sync-uv-lock`, `sync-action-pins`, `sync-workflow-pins`), all labelled `🔗 dependencies`.

The working tree goes back to `HEAD` before each updater so their diffs never bleed together, keeping review and revert independent. An updater with nothing to act on in the repository (no `uv.lock`, no workflow file, no git-tracked source) only closes a stale pull request. An updater that fails leaves its pull request as it is, never stops the others, and fails the job once all of them ran.

To run all enabled updaters locally, or a named subset, use [`repomatic sync-deps`](cli.md#repomatic-sync-deps).

#### 🔀 `sync-dep-sources` updater

- Swaps a dependency tracked from a git branch back to its released version using [`repomatic sync-dep-sources`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/deps/sources.py)
- Manages one idiom: a `[tool.uv.sources]` entry tracking a git **branch**, paired with a `.dev` version floor naming the awaited release (like `mango>=2.1.0.dev0`); path or workspace sources, `rev`/`tag` pins, and floor-less branch tracks are never touched
- Once a stable, non-yanked release satisfying the floor ships on PyPI, one PR drops the source override, tightens the `.dev` floor to its base release, freezes the adopted release through the [`exclude-newer`](https://docs.astral.sh/uv/reference/settings/#exclude-newer) cooldown (an `exclude-newer-package` entry the `sync-uv-lock` lifecycle prunes once it ages out), and re-locks
- Reads the releases live from PyPI, past the HTTP cache the job restores, so the PR opens on the first run after the release
- The swap is all-or-nothing: a resolution conflict, or a lock landing on an unexpected version, restores the project untouched and reports nothing
- PR body leads with a `Source swaps` table (tracked branch, adopted release, ship date) above the usual updated-packages table and release notes
- **Requires**:
  - A `[tool.uv.sources]` entry in `pyproject.toml` that tracks a git branch
- **Skipped if**:
  - `dep-sources.sync = false` in `[tool.repomatic]`

#### ⛓️ `sync-uv-lock` updater

- Runs `uv lock --upgrade` to update transitive dependencies to their latest allowed versions using [`repomatic sync-uv-lock`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/deps/cooldown.py)
- Syncs the canonical `[tool.uv]` pins (`required-version`, `exclude-newer`) from the bundled template into `pyproject.toml`, so the lock resolves against the pinned uv floor and cooldown, while leaving every other project-owned `[tool.uv]` key untouched
- Holds a git-tracked dependency at its locked commit once the release its `.dev` floor awaits has shipped: the branch then builds the next dev version, while the `sync-dep-sources` PR adopts the release. With `dep-sources.sync = false`, the lock keeps following the branch
- Only creates a PR when the lock file contains real dependency changes or a cooldown-bypass edit (timestamp-only noise is detected and skipped)
- PR body includes a table of updated packages with version ranges linked to GitHub comparison diffs, plus collapsible release notes for all intermediate versions
- Reviews the [PEP 740](https://peps.python.org/pep-0740/) provenance of every file of each PyPI release it moves to. A release is held back at the previous version, and listed in a `Held back for missing provenance` table, in two cases: it has a file with none while every file of the release it replaces carries provenance, or it has no attested file while the release it replaces has some. An upload that bypassed the project's own workflow, like one with a stolen API token, looks exactly like that, whether it published a whole release or added one file to it. The diff table gains a `Provenance` column naming each release's trusted publisher. It flags a publisher whose repository or workflow changed, and a release where only some files carry provenance. A lookup PyPI does not answer holds nothing
- PR body then tracks the [`exclude-newer-package`](https://docs.astral.sh/uv/reference/settings/#exclude-newer-package) cooldown bypasses in a single `Cooldown bypasses` table: one row per freeze with its held version and a `Held until` expiry, `📌 frozen:` and `🧹 cleared:` labels on the entries the run rewrote or removed, a `🚧 unreleased:` label with a *needs release* expiry for freezes holding git or path sources (*needs swap* once `sync-dep-sources` is ready to adopt the release), and *not locked* in place of a version for a package the lockfile does not hold. A warning under the table names each cleared entry that the comment above `exclude-newer-package` still mentions, since only a human can rewrite that comment
- PR body closes on the releases held back by the `exclude-newer` cooldown, including those blocked by an `exclude-newer-package` freeze: newer versions already published but not lockable yet, with the date each becomes lockable. That date is the day the release leaves the window, or the day a package that caps it does. It comes last because it is the only section reporting what the run left alone rather than what it changed
- **Requires**:
  - A `uv.lock` file in the repository root
- **Skipped if**:
  - `uv-lock.sync = false` in `[tool.repomatic]`

#### 📌 `sync-action-pins` updater

- Bumps SHA-pinned GitHub Actions (`uses: owner/repo@<sha> # vX.Y.Z`) to the latest release past the [`minimum-release-age`](configuration.md#minimum-release-age) cooldown using [`repomatic sync-action-pins`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/cli/deps.py)
- Handles the SHA-to-semver mapping automatically: reads the trailing `# vX.Y.Z` comment, fetches the latest release, resolves it to a commit SHA, and rewrites the `uses:` line
- Leaves pins owned by `sync-repomatic` untouched: upstream `kdeldycke/repomatic` refs and any `uses:` line inside a file `repomatic init` deploys verbatim. Bumping those here would be reset on the next init sync, ping-ponging the two pull requests
- PR body lists each updated action with old and new versions
- **Requires**:
  - Workflow files (`.github/workflows/**/*.yaml`) in the repository
- **Skipped if**:
  - `action-pins.sync = false` in `[tool.repomatic]`

#### 🔢 `sync-workflow-pins` updater

- Bumps npm `pkg@x.y.z` version literals, `uvx 'pkg==x.y.z'` PyPI pins and the tag of a `gh release download vX.Y.Z --repo owner/repo` command embedded in workflow YAML to their latest release past the [`minimum-release-age`](configuration.md#minimum-release-age) cooldown using [`repomatic sync-workflow-pins`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/cli/deps.py)
- Targets inline version literals that `sync-action-pins` does not cover (action `uses:` lines are handled there; `npm install`, `npx` and `uvx` pins are handled here). Flags sitting between the command and the package (`npx --yes pkg@1.2.3`) are skipped over, and scoped npm names are matched
- The upstream toolkit's own pin (like `uvx 'repomatic==x.y.z'`) is exempt from the cooldown: the repomatic `uses:` refs are its source of truth (kept current by `repomatic init`'s thin-caller regeneration), and the `lint-repo` job fails on any drift between them, so the pin aligns to those refs in lockstep. Because that alignment ignores the cooldown, the rewrite also splices `--exclude-newer-package {package}=P0D` in ahead of the pin: `uvx` reads no per-package exemption from the environment, from `pyproject.toml`, or from an adjacent `uv.toml` ([astral-sh/uv#20995](https://github.com/astral-sh/uv/issues/20995) tracks the missing environment variable), so the flag has to ride on the command line for the workflow's own `UV_EXCLUDE_NEWER` not to withhold the version just written. Its PR table row shows a `⛓️ lockstep` marker in the `Released` column instead of a PyPI upload date, since no cooldown-checked release listing was consulted
- Backfills that same `--exclude-newer-package` flag even on a run that moves no pin version at all, so a repository already pinned at the newest release still gets the splice instead of carrying a broken pin indefinitely. A PR opening for the splice alone carries a `🩹 Restored cooldown exemption` section in place of the usual pin-diff table
- The uv pin carries a second ceiling on top of the cooldown: `setup-uv` verifies a download against a pinned hash only for the versions in the checksum table its own release bundles. Anything else installs with no verification before `v10.1.0`, and against a hash fetched at run time from `v10.1.0` on, so a uv absent from the table pinned in the repository is never adopted. The ceiling moves when the action pin moves, not when uv publishes. A pin already sitting above that ceiling is the one case where the job steps a version backwards, down to the newest release the pinned action can verify: waiting for `sync-action-pins` to catch up repairs nothing while the newest `setup-uv` is the one already pinned, and every job keeps installing uv without a pinned hash for as long as that holds. `lint-repo` reports the same condition. The step back never goes below the uv `required-version` of the project, which every `uv run` checks first: when the table stops below it, the pin holds until `sync-action-pins` moves `setup-uv`. An unreadable table holds the uv pin where it is: a blind bump could overshoot the table, and the first run that reads it again would step the pin back. A `setup-uv` pin older than `v10.1.0` counts as unreadable, since the job only reads the JSON table those releases introduced
- Reads a `gh release download` tag right after `download`, with `--repo` among the options that follow it, across the line breaks of a folded `run: >` block. The newest release of that repository past the cooldown replaces the tag, written in the repository's own scheme, `v` prefix included. A `gh release download` with no tag fetches the newest release on every run, so it is no pin and stays as written
- Moves a package pinned in a `uv run --with` or `uv pip install` command only to a release whose `requires-python` accepts the oldest Python of the project. Those commands install into the virtual environment of the job, so a release that leaves the oldest Python out fails each job on that Python, while the jobs on newer Pythons pass. The job writes one version per package, so the same limit holds the `uvx` pins of that package. A package pinned only in `uvx` or `uv tool` commands has no such limit, since those commands make an environment of their own
- Leaves every pin of a package named in `workflow-pins.ignore` as written. The job moves an exact literal to the newest release past the cooldown, a new major included, so a pin held below a release that breaks the job otherwise comes back on every run. The upstream toolkit's own pin keeps following its `uses:` refs whatever the list says
- PR body lists each updated pin with old and new versions. A uv pin stepped back onto the checksum table shows a `⏪ stepped back` label in the `Change` column, linking to this section
- When the bump moves `repomatic` itself, the PR body also invites the maintainer to run the [`/repomatic-upgrade`](agent-skills.md) skill, with both versions filled into the launch command
- **Requires**:
  - Workflow files (`.github/workflows/**/*.yaml`) in the repository
- **Skipped if**:
  - `workflow-pins.sync = false` in `[tool.repomatic]`

```{note}
A fifth updater, [`sync-tool-versions`](#github-workflows-sync-tool-versions-yaml-jobs), shares this family but not this job: it rewrites repomatic's own tool registry, so it lives in the upstream-only [`self-maintenance.yaml`](#github-workflows-self-maintenance-yaml-jobs).
```

### 🕸️ Update dependency graph (`update-dep-graph`)

- Generates a Mermaid dependency graph of the Python project using [`repomatic update-dep-graph`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/deps/graph.py), and opens a PR with the refreshed diagram
- Keeps the graph current between releases: it shows no package versions, so a lock refresh changes it only when the dependency tree changes shape or a declared version requirement changes
- Covers uv virtual projects (`[tool.uv] package = false`), which lock dependencies but never run a release
- **Requires**:
  - Python project with a `pyproject.toml` file
- **Skipped if**:
  - `dependency-graph.update = false` in `[tool.repomatic]`
  - No `uv.lock` file at the root of the repository

### 📚 Update docs (`update-docs`)

- Regenerates Sphinx autodoc files using [`sphinx-apidoc`](https://github.com/sphinx-doc/sphinx) when `docs/conf.py` activates `sphinx.ext.autodoc`, converting the generated RST stubs to [MyST markdown](https://myst-parser.readthedocs.io/) when the docs tree uses it
- Lists every generated page in the `toctree` of its parent index page (`Subpackages` for a package, `Submodules` for a module), so a module added later never sits orphaned. An index page lacking the section a new page needs is left alone and named in the job log
- Runs `docs/docs_update.py` if present to generate dynamic content (tables, diagrams, Sphinx directives)
- Re-formats with [`pyproject-fmt`](https://github.com/tox-dev/pyproject-fmt) each `pyproject.toml` that `docs/docs_update.py` rewrote, so this job's pull request cannot ping-pong with the `format-pyproject` job. A `pyproject.toml` the run left alone keeps its drift, which belongs to `format-pyproject`
- Refreshes self-updating directive blocks (like [`{matrix}` compatibility tables](https://kdeldycke.github.io/click-extra/python-directives.html#matrix-directives)) in `docs/` and `readme.md` with `click-extra refresh-directives`
- **Requires**:
  - Python project with a `pyproject.toml` file
  - `docs` dependency group
  - Sphinx configuration (`docs/conf.py`)

(github-workflows-autolock-yaml-jobs)=

## 🔒 [`.github/workflows/autolock.yaml` jobs](https://github.com/kdeldycke/repomatic/blob/main/.github/workflows/autolock.yaml)

### 🔒 Lock inactive threads (`lock`)

- Automatically locks closed issues and PRs after 90 days of inactivity with `repomatic lock-threads`
- Counts the 90 days from a thread's last update, so a closed thread people are still replying to is left alone
- Posts a short comment pointing at a fresh issue before locking, and skips anything carrying the `🤖 ci` label, since those issues are meant to reopen when their condition recurs

(github-workflows-cancel-runs-yaml-jobs)=

## ✂️ [`.github/workflows/cancel-runs.yaml` jobs](https://github.com/kdeldycke/repomatic/blob/main/.github/workflows/cancel-runs.yaml)

### ✂️ Cancel PR runs (`cancel-runs`)

- Cancels all in-progress and queued workflow runs for a PR's branch when the PR is closed using [`repomatic cancel-runs`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/github/runs.py). A run whose head commit carries `[changelog] Release` or `[changelog] Post-release bump` is spared, so pointing the sweep at a default branch cannot kill a release matrix. A rebase-merged release push ends on its post-release bump, which names its runs
- Prevents wasted CI resources from long-running jobs (e.g. Nuitka binary builds) that continue after a PR is closed
- GitHub Actions does not natively cancel runs on PR close — the `concurrency` mechanism only triggers cancellation when a *new* run enters the same group

(github-workflows-changelog-yaml-jobs)=

## 🆙 [`.github/workflows/changelog.yaml` jobs](https://github.com/kdeldycke/repomatic/blob/main/.github/workflows/changelog.yaml)

### 🆙 Bump version (`bump-version`)

- Runs `repomatic bump-version --part` once for the minor and once for the major part. When the bump is allowed, it bumps the part with [`bump-my-version`](https://github.com/callowayproject/bump-my-version) and opens or refreshes the draft PR on the `<part>-version-increment` branch. When it is no longer allowed, it closes the PR an earlier run left open
- Re-locks `uv.lock` in the same commit with a plain `uv lock`, never `--upgrade`: a version bump refreshes only the project's own entry, and dependency upgrades stay the job of the [`sync-uv-lock`](#github-workflows-autofix-yaml-jobs) updater
- Uses commit message parsing as fallback when tags aren't available yet
- **Requires**:
  - `bump-my-version` configuration in `pyproject.toml`
  - A `changelog.md` file
- **Runs on**:
  - Schedule (daily at 6:00 UTC)
  - Manual dispatch
  - After `release.yaml` workflow completes successfully (via `workflow_run` trigger, to ensure tags exist before checking bump eligibility), or fails after it published its GitHub release. Checks out the latest `main` HEAD, not the triggering workflow's commit.

### 📋 Fix changelog (`fix-changelog`)

- Checks and fixes changelog dates, availability admonitions, and orphaned versions using [`repomatic lint-changelog --fix`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/lint_changelog.py)
- Rewrites the notes of the newest GitHub release from the fixed changelog, with [`repomatic sync-github-releases --live --latest`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/github/release_sync.py). A release draft states PyPI availability before the upload ends, so a failed upload would leave that claim. Set [`github-releases.sync`](configuration.md#github-releases-sync) to `false` to keep notes edited by hand.
- Warns without failing about each unreleased entry longer than [`changelog.bullet-word-threshold`](configuration.md#changelog-bullet-word-threshold) words (`40` by default, and `0` disables the check). An entry is a release note, not a commit message. Write one sentence of 10 to 25 words that names what changed for a reader. Add a second sentence only for a breaking change or a migration step. Mechanism, rationale and history belong in the commit, the pull request, a code comment or `docs/`. Released sections are immutable and never flagged
- Warns without failing about each released section holding no entry. The GitHub release body is rebuilt from that section, so an empty one publishes an empty release. Add one bullet that names what moved, even when the whole cycle was mechanical (a pin bump or a regenerated file). An availability or editorial admonition does not count as an entry. The unreleased section is never flagged, since the post-release bump creates it empty
- Warns without failing about an unreleased entry filed out of the `**Breaking:**`, then `**Deprecated:**`, then unmarked order. A reader scans the notes for what breaks first, so those entries lead the section, in that order.
- Warns without failing about a `#N` in an unreleased entry that names no issue or pull request of the repository, since GitHub links every `#N` to the thread of that number: write a position in words. The check is skipped when `gh` cannot read the repository.
- Warns without failing about an entry the newest released section gained after its release tag. A commit rebased or cherry-picked across a release puts the entry of a later change there, and git reports no conflict: move it to the unreleased section. The date and the admonitions do not count, and the check is skipped when the checkout holds no tag.
- Fails on a heading that writes its version with the `v` of a git tag, which no check reads. `--fix` strips the prefix instead, and leaves the comparison URL alone.
- A sanity gate exits the job with status `2` (no file written, no PR opened) when the GitHub Releases or PyPI lookup looks unhealthy: a network error from GitHub combined with any existing GitHub coverage, or an empty PyPI response combined with three or more existing PyPI links. Without the gate, a transient API hiccup would silently strip every affected link from the changelog ([pypi/warehouse#1388](https://github.com/pypi/warehouse/issues/1388) and [pypi/warehouse#9536](https://github.com/pypi/warehouse/issues/9536) explain why a 404 or empty result from PyPI is not authoritative).
- **Runs on**:
  - Push to `main` when `changelog.md`, a `pyproject.toml`, `uv.lock`, a workflow file, a Python file or a file under `docs/` changes. Skipped during release cycles.
  - After `release.yaml` workflow completes successfully (via `workflow_run` trigger), when the GitHub release is published and visible to the public API.
  - After `release.yaml` workflow fails once its GitHub release is published, like when only the PyPI upload failed. The `release_published` metadata key reads the release live, so the job does not run after a release run that left a draft or no tag.

### 🎬 Prepare release (`prepare-release`)

- Creates a release PR with two commits: a **freeze commit** that freezes everything to the release version, and an **unfreeze commit** that reverts to development references and bumps the patch version. `repomatic prepare-release --commit` creates both, authored by `github-actions[bot]`, and names each after the versions it carries
- The PR body's `How-to release` checklist opens with two review links, the draft dev pre-release and the full changes against `main`, before the merge instructions. A first release has no prior release to compare against, so its full changes are the root commit and the comparison from it. Each link is omitted when its GitHub data is unavailable (no dev pre-release, a failed API call, or an unauthenticated run, which cannot see a draft)
- The body opens on a dependency shippability verdict, regenerated on every push to `main`: the usual "This PR is ready to be merged" sentence, or a `[!CAUTION]` block naming each dependency the release would ship unresolvable. See [Dependency management § Shippable sources](dependencies.md#shippable-sources)
- Waits for a changelog entry: the job is skipped while the unreleased section holds none (the `changelog_has_entries` metadata key), so a release never publishes empty release notes. Add one bullet naming what moved, even on a mechanical cycle, and the next push opens the pull request
- Uses [`bump-my-version`](https://github.com/callowayproject/bump-my-version) and [`repomatic changelog`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/changelog.py)
- Re-locks `uv.lock` in both commits with a plain `uv lock` (never `--upgrade`: a version bump refreshes only the project's own entry, never its dependencies), so a tag never ships with `pyproject.toml` ahead of its own lock entry
- Must be merged with "Rebase and merge" (not squash): the auto-tagging job needs both commits separate
- **Requires**:
  - `bump-my-version` configuration in `pyproject.toml`
  - A `changelog.md` file
- **Runs on**:
  - Push to `main` when `changelog.md`, a `pyproject.toml`, `uv.lock`, a workflow file, a Python file or a file under `docs/` changes
  - After every successful `release.yaml` run on `main` (via `workflow_run` trigger): it re-bases the release PR after a push that matched none of the paths above, like one that only touches a skill or `readme.md`
  - Manual dispatch
  - `workflow_call` from downstream repositories

(github-workflows-docs-yaml-jobs)=

## 📚 [`.github/workflows/docs.yaml` jobs](https://github.com/kdeldycke/repomatic/blob/main/.github/workflows/docs.yaml)

Beside its push triggers, the workflow runs monthly, and the thin callers mirror that schedule downstream. The cron is the heartbeat for two things a push-only trigger cannot surface on a quiet repository: a lapsed Cloudflare API token (Cloudflare warns about neither an approaching expiry nor a passed one, so the first symptom must be a red run and its email), and the link rot `check-broken-links` only sees when it runs.

A pull request that touches the same files runs the `build-docs` job alone, and deploys nothing.

These jobs require a `docs` [dependency group](https://docs.astral.sh/uv/concepts/projects/dependencies/#dependency-groups) in `pyproject.toml` so they can determine the right Sphinx version to install and its dependencies:

```toml
[dependency-groups]
docs = [
  "furo",
  "myst-parser",
  "sphinx",
  # …
]
```

### 📖 Deploy Sphinx doc (`deploy-docs`)

- Builds Sphinx-based documentation and publishes it to GitHub Pages using [`sphinx`](https://github.com/sphinx-doc/sphinx), [`upload-pages-artifact`](https://github.com/actions/upload-pages-artifact) and [`deploy-pages`](https://github.com/actions/deploy-pages)
- Builder is `sphinx.builder` in `[tool.repomatic]`, defaulting to `html`; set it to `dirhtml` to publish extension-less URLs (`/page/` instead of `/page.html`)
- Set `sphinx.fail-on-warning` to `true` in `[tool.repomatic]` to fail the build on any Sphinx warning: the job then passes `--fail-on-warning` to `sphinx-build`, and a warning stops the deploy
- Reads the sources in parallel with `--jobs auto`. An extension that does not declare itself safe for a parallel read makes Sphinx warn and read serially, and `sphinx.fail-on-warning` turns that warning into a failure
- Runs only when `site.deploy` is `github-pages`, its default. The other target has its own job below, and exactly one of the two ever runs. A pull request runs neither: it runs the `build-docs` job below instead
- **Requires**:
  - Python project with a `pyproject.toml` file
  - `docs` dependency group
  - Sphinx configuration file at `docs/conf.py`
  - Pages deployment source set to **GitHub Actions** (the setup guide issue walks through it)

### 📖 Deploy Sphinx doc to Cloudflare Workers (`deploy-docs-cloudflare`)

- Same build as the job above, uploaded to a [Cloudflare Worker](https://developers.cloudflare.com/workers/) that serves the tree as static assets, through [`repomatic cloudflare-workers --deploy`](cloudflare.md) instead of the Pages artifact pair. The command generates the Wrangler config and runs the pinned `wrangler` from the [tool runner](tool-runner.md) with it, installed with install scripts blocked and its registry signatures verified. Cloudflare never builds anything and needs no access to the repository; see the [Cloudflare Workers guide](cloudflare.md) for how this hosting model works
- Runs only when `site.deploy` is `cloudflare-workers`. The job holds `contents: read` alone, for its checkout: no `id-token`, no `pages` scope and no environment, since it authenticates against Cloudflare rather than the repository's own deployment surface
- With `site.path-prefix` set, [`repomatic cloudflare-workers --nest`](cloudflare.md#serving-the-site-under-a-path-prefix) first moves the built tree into that folder, for the route on the site's own Worker that forwards one path of a shared host to it. `_redirects` and `_headers` stay at the root of the upload, with their paths under the prefix
- Files over the 25 MiB per-file limit of static assets leave the tree before the upload, through [`repomatic cloudflare-r2 --offload`](cloudflare.md#files-over-25-mib): `wrangler` would otherwise fail the whole deploy on the first one it meets. With `site.cloudflare-r2-bucket` declared, each moves to that R2 bucket and its old path redirects there. A file that cannot move, or any file without a bucket, is dropped with an error annotation, and the job fails once everything else is published
- Choose it for what the edge can do rather than for speed: a custom domain on a Worker carries its own certificate, so a zone's apex can stay proxied, which is what a `_redirects` file, a real `404.html` and any apex edge rule all depend on
- **Requires**:
  - Everything the GitHub Pages job requires, minus the Pages deployment source
  - A Cloudflare Worker named after the repository (or after `site.cloudflare-worker`, for a Worker that predates repomatic), created ahead of the first run: the CI token holds a per-Worker role and cannot create one, and `repomatic cloudflare-workers --create` scripts that step
  - `CLOUDFLARE_API_TOKEN` repository secret, an account-owned token holding the Editor role on that Worker, at the Individual Workers scope
  - Optionally, `CLOUDFLARE_R2_ACCESS_KEY_ID` and `CLOUDFLARE_R2_SECRET_ACCESS_KEY`, an R2 key pair limited to the bucket, for a site that serves files over the size limit: see [files over 25 MiB](cloudflare.md#files-over-25-mib)
- `CLOUDFLARE_API_TOKEN` is a prerequisite, not an enhancement: the job fails without it, so `lint-repo` warns about the gap and the setup guide issue stays open until it is set. Give the token a one-year TTL and let the machinery watch it: the deploy warns a month before the token expires, and the workflow's monthly run turns a lapsed token into a red run and an email
- The account resolves from the token at run time, from the `CLOUDFLARE_ACCOUNT_ID` variable when the token cannot name it, and by which account owns the Worker when a credential reaches several. See [§ The token](cloudflare.md#the-token)

### 📖 Build Sphinx doc (`build-docs`)

- Runs the build of the deploy jobs above on a pull request, and publishes nothing. A change that breaks the build then fails its pull request, not the deploy after the merge: a dependency update that only `uv.lock` carries is the usual case
- Reads `sphinx.builder` and `sphinx.fail-on-warning` like the deploy jobs, so a warning fails the pull request whenever it would stop the deploy. The job runs with the flag off too: an error fails the build in both modes
- Holds `contents: read` alone and reads no secret
- **Requires**:
  - Everything the GitHub Pages job requires, minus the Pages deployment source
- **Skipped for**:
  - Version-bump pull requests: `major-version-increment`, `minor-version-increment` and `prepare-release`

### 💔 Check broken links (`check-broken-links`)

- Checks for broken links in documentation with two complementary scanners, then files a single combined issue via [`repomatic broken-links`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/broken_links.py):
  - [`lychee`](https://github.com/lycheeverse/lychee) scans every documentation file for dead external URLs. `repomatic broken-links` runs it itself, as a bare `repomatic run lychee` does, and reads its report and its exit code back. With `GITHUB_TOKEN` set, as this job sets it, lychee signs its github.com requests with the token. Many requests to a `/blob/` page get `503` on a runner, signed or not. So lychee checks each github.com `/blob/` URL at its raw.githubusercontent.com address, and signs that request too. The issue lists a broken `/blob/` link at that raw address. Lychee also skips release downloads, which a signed request breaks. Sphinx linkcheck still checks the release downloads of the pages it builds, without the token
  - Sphinx's built-in [`linkcheck`](https://www.sphinx-doc.org/en/master/usage/builders/index.html#sphinx.builders.linkcheck.CheckExternalLinksBuilder) builder additionally catches broken auto-generated links (intersphinx, autodoc, type annotations) that Lychee cannot see; this step only runs for Sphinx projects. Sphinx checks each URL once and reports only its first location. The Sphinx section of the issue says so, and asks for a search of the repository for the other locations before a fix
- Creates/updates one issue covering the findings of both scanners
- **Requires**:
  - Documentation files (`**/*.{markdown,mdown,mkdn,mdwn,mkd,md,mdtxt,mdtext,mdx,rst,tex}`) in the repository
  - For the Sphinx linkcheck step: a Python project with a `pyproject.toml` file, a `docs` dependency group and a Sphinx configuration file at `docs/conf.py`
- **Skipped for**:
  - Pull requests
  - `prepare-release` branch
  - Post-release bump commits

(github-workflows-labels-yaml-jobs)=

## 🏷️ [`.github/workflows/labels.yaml` jobs](https://github.com/kdeldycke/repomatic/blob/main/.github/workflows/labels.yaml)

None of these jobs read a label config committed to the repository, except the hand-written label files of `extra-labels/`. `labels.toml` is [ephemeral](configuration.md#ephemeral-components), regenerated from `[tool.repomatic]` right before labelmaker reads it, and the labeller rules live in the package rather than in any file at all. Without an `extra-labels/` file, the only thing a downstream repository maintains is its `pyproject.toml`.

### 🔄 Sync labels (`sync-labels`)

- Synchronizes repository labels using [`repomatic sync-labels`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/cli/github.py) and [`labelmaker`](https://github.com/jwodder/labelmaker)
- Uses [`labels.toml`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/data/labels.toml) with multiple profiles:
  - `default` profile applied to all repositories
  - `awesome` profile additionally applied to `awesome-*` repositories
- Then applies each label file committed under `extra-labels/`, with no `--profile`: labelmaker then applies the `defaults.profile` of the file, or its `default` profile. The inline `labels.extra` definitions of `[tool.repomatic]` come last
- **Skipped if**:
  - `labels.sync = false` in `[tool.repomatic]`

### 🏷️ Apply labels (`apply-labels`)

- Labels freshly opened issues and PRs with `repomatic apply-labels`: content rules match the title and body, file rules match a pull request's changed paths
- Rules are configured as `[tool.repomatic.labels]` tables mapping each label to its patterns, overlaid on the bundled defaults
- Additive only: labels already on the thread stay, and none is ever removed
- A pull request from a fork runs this job with a read-only token, so the labeller warns and leaves its labels to the maintainer
- Then adds a `💖 sponsor` label to issues and PRs from sponsors with `repomatic sponsor-label`, using the GitHub GraphQL API. Nothing else sets that label. This step runs even when the labeller failed
- **Skipped for**:
  - `prepare-release`, `major-version-increment` and `minor-version-increment` branches
  - Bot-created PRs

(github-workflows-lint-yaml-jobs)=

## 🧹 [`.github/workflows/lint.yaml` jobs](https://github.com/kdeldycke/repomatic/blob/main/.github/workflows/lint.yaml)

### 🏠 Lint repository metadata (`lint-repo`)

- Validates repository metadata and settings using [`repomatic lint-repo`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/cli/repo.py), which reads `pyproject.toml` directly. Its checks, in report order:
  ```{python:render}
  from repomatic.lint_repo.roster import repo_check_reference

  print(repo_check_reference())
  ```
- Runs on every repository, Python project or not. A check whose subject the repository lacks, like a package name or a Sphinx site, is skipped
- A check that cannot read its subject is skipped too, on an `ℹ` line, and never fails the job. Several checks read a repository setting through an endpoint that needs a permission of `REPOMATIC_PAT`, like `Administration: Read-only`: when that call fails, the setting goes unchecked. Do not read a skipped check as a passing one. The `pat-permissions` check does fail on a token with a missing permission, and the issue of the [`setup-guide` job](#setup-guide-setup-guide) then gives the pre-filled link that makes the token again
- Fetches the whole history in a repository that has a `.git-blame-ignore-revs` file, for the `blame-ignore-revs` check to look up each of its entries
- **Skipped for**:
  - `prepare-release` branch

### 🐍 Lint Python (`lint-python`)

- Lints Python code with [`ruff`](https://github.com/astral-sh/ruff), and fails on every finding no safe fix clears. The safe fixes are applied first, since [`format-python`](#format-python-format-python) lands those as a pull request: this job reddens only on a rule with no fix, or one whose fix is unsafe, which that job annotates and never gates
- **Requires**:
  - Python files (`**/*.{py,pyi,pyw,pyx,ipynb}`) in the repository
- **Skipped for**:
  - `prepare-release` branch

### 🛡️ Lint types (`lint-types`)

- Type-checks Python code using [`ty`](https://github.com/astral-sh/ty), and turns each finding into an annotation on the file and the line it names
- **Requires**:
  - Python files (`**/*.{py,pyi,pyw,pyx,ipynb}`) in the repository
- **Skipped for**:
  - `prepare-release` branch

### 📄 Lint YAML (`lint-yaml`)

- Lints YAML files using [`yamllint`](https://github.com/adrienverge/yamllint)
- **Requires**:
  - YAML files (`**/*.{yaml,yml}`) in the repository
  - A YAML file changed by the push or pull request (a manual run has no change to read, so any YAML file in the repository qualifies)
- **Skipped for**:
  - `prepare-release` branch
  - Bot-created PRs

### 🐚 Lint Shell (`lint-shell`)

- Lints shell scripts using [`shellcheck`](https://github.com/koalaman/shellcheck), on the files [`format-shell`](#format-shell-format-shell) formats, less the Zsh files: they go to [`lint-zsh`](#lint-zsh-lint-zsh) instead, since ShellCheck does not support Zsh
- **Requires**:
  - Shell files (`**/*.{bash,bats,ksh,mksh,sh}`) or bash dotfiles (`.bashrc`, `.bash_profile`, `.profile`, etc.) in the repository, other than a file whose shebang names zsh
  - A shell file, Zsh included, changed by the push or pull request (a manual run has no change to read, so any shell file in the repository qualifies)
- **Skipped for**:
  - `prepare-release` branch
  - Bot-created PRs

### 🐚 Lint Zsh (`lint-zsh`)

- Syntax-checks Zsh scripts using `zsh --no-exec`
- **Requires**:
  - Zsh files in the repository: `**/*.zsh`, the zsh dotfiles (`.zshrc`, `.zprofile`, `.zshenv`, `.zlogin`), and any `**/*.sh` whose shebang names zsh. Claiming `.sh` by extension alone would hand every bash script to `zsh --no-exec`, so the shebang keeps this job and [`lint-shell`](#lint-shell-lint-shell) from ever seeing the same file
  - A Zsh file changed by the push or pull request (a manual run has no change to read, so any Zsh file in the repository qualifies)
- **Skipped for**:
  - `prepare-release` branch
  - Bot-created PRs

### ⚡ Lint GitHub Actions (`lint-github-actions`)

- Lints workflow files, composite actions and the Dependabot configuration using [`arbitre`](https://github.com/jdx/arbitre), and the shell scripts of their `run:` steps with [`shellcheck`](https://github.com/koalaman/shellcheck). `repomatic run arbitre` puts the pinned, checksum-verified shellcheck on `PATH`, and registers arbitre's problem matcher so each finding annotates the line it names
- **Requires**:
  - Workflow files (`.github/workflows/**/*.{yaml,yml}`) in the repository
  - A workflow file changed by the push or pull request (a manual run has no change to read, so any workflow file in the repository qualifies)
- **Skipped for**:
  - `prepare-release` branch
  - Bot-created PRs

```{todo}
Check by 2027-06-05 that [jdx/arbitre](https://github.com/jdx/arbitre) still ships releases. If it stopped, move this job to another maintained fork of [rhysd/actionlint](https://github.com/rhysd/actionlint), like [kjanat/actionlint](https://github.com/kjanat/actionlint).
```

### 🔒 Lint workflow security (`lint-workflow-security`)

- Audits workflow files for security issues using [`zizmor`](https://github.com/zizmorcore/zizmor) (template injection, excessive permissions, supply chain risks, etc.)
- **Requires**:
  - Workflow files (`.github/workflows/**/*.{yaml,yml}`) in the repository
  - A workflow file changed by the push or pull request (a manual run has no change to read, so any workflow file in the repository qualifies)
- **Skipped for**:
  - `prepare-release` branch
  - Bot-created PRs

### 🌟 Lint Awesome list (`lint-awesome`)

- Lints awesome lists using [`awesome-lint`](https://github.com/sindresorhus/awesome-lint). The npm on the runner only installs the pinned npm of the `repomatic run` registry, which installs awesome-lint under the [`minimum-release-age`](configuration.md#minimum-release-age) cooldown
- **Requires**:
  - Repository name starts with `awesome-`
- **Skipped for**:
  - `prepare-release` branch

### 🔐 Lint secrets (`lint-secrets`)

- Scans the git history for leaked secrets using [`gitleaks`](https://github.com/gitleaks/gitleaks). Each finding names its file, line, commit and rule, with the secret redacted
- **Skipped for**:
  - `prepare-release` branch
  - Bot-created PRs

(github-workflows-release-yaml-jobs)=

## 🚀 [`.github/workflows/release.yaml` jobs](https://github.com/kdeldycke/repomatic/blob/main/.github/workflows/release.yaml)

This is the **entry** workflow. It owns the `push`, `schedule` and `workflow_dispatch` triggers and wires three jobs: a `build` call to the `_release-build.yaml` fast lane, the `publish-pypi` job, and a `release` call to the `_release-engine.yaml` engine. Both `publish-pypi` and the engine lane depend on `build`. Because `publish-pypi` needs only the build lane, the wheel reaches PyPI as soon as it is built instead of after the whole engine (binary compilation, scanning) completes. The engine also waits on `build` so its `create-release` and `sync-dev-release` jobs can download the run-scoped wheel. Every downstream repo (repomatic included) has its own `release.yaml` that follows this same shape.

The `publish-pypi` job lives here rather than inside a reusable lane so each repo's OIDC `job_workflow_ref` claim resolves to its own `release.yaml`: the exact filename each repo registers with PyPI as a Trusted Publisher. A job inside `_release-build.yaml` or `_release-engine.yaml` would mint a token pointing at the upstream path, breaking the publisher match on every downstream. See [pypi/warehouse#11096](https://github.com/pypi/warehouse/issues/11096).

`repomatic init` regenerates this file on every sync, and unlike a single-job thin caller it has jobs of its own, so two properties are worth knowing:

- It always carries a deny-by-default top-level `permissions: {}`, like every thin caller, with each managed lane declaring only the scopes its reusable workflow needs. Without it, a consumer job appended below the managed lanes would run with the repository's default token scopes.
- Extra `needs:` edges a consumer declares on the `release` lane survive the sync. That is what lets a caller-side asset build job gate the engine, as [§ Extra release assets](#extra-release-assets-extra-assets) instructs. An edge naming a managed lane (already in the canonical set), a job that no longer exists, or a job that exists only in the upstream workflow is dropped: the last would make GitHub reject the workflow at startup.

### 🐍 Publish to PyPI (`publish-pypi`)

- Uploads packages to PyPI with attestations using [`uv publish --trusted-publishing automatic`](https://github.com/astral-sh/uv) over OIDC.
- The job lives in each repo's own `release.yaml` entry, never in the `_release-engine.yaml` reusable: repomatic and downstreams alike publish from a `release.yaml` (the same filename everywhere). It invokes the [`publish-pypi`](https://github.com/kdeldycke/repomatic/blob/main/.github/actions/publish-pypi/action.yaml) composite action. Composite actions inherit the calling job's OIDC context, so the token's `job_workflow_ref` claim resolves to that `release.yaml`: the path each repo registers with PyPI as a Trusted Publisher. This works around [pypi/warehouse#11096](https://github.com/pypi/warehouse/issues/11096), where a job inside the reusable engine would claim the upstream path and fail the publisher match.
- **Requires**:
  - A one-time PyPI Trusted Publisher registration for the repo's `release.yaml` entry, the same filename in every repo (repomatic included), so no per-repo workflow-name divergence (see [PyPI Trusted Publishers docs](https://docs.pypi.org/trusted-publishers/adding-a-publisher/)).
  - `id-token: write` permission on the caller-side job (auto-emitted by `repomatic init workflows`).
  - The `release_commits_matrix` output from the `build` lane (`_release-build.yaml`), which drives the matrix and gates the job to release commits.
  - The `package_built` output from the `build` lane, reflecting whether the `build-package` job succeeded.
- The job is guarded by `always()` and gated on `package_built`, so it is decoupled from the run's overall result: a wheel that built cleanly still publishes even when an unrelated job (like the binary tests in the engine lane) fails the run. PyPI receives only the wheel and sdist, never the compiled binaries, so a binary regression must not block the package upload.
- The job touches only PyPI; it does not edit the GitHub release. The PyPI availability admonition is baked into the release notes by the engine's `create-release` job at draft creation, which removes the cross-lane race where editing the release from this fast lane ran before the engine had created it (and silently dropped the admonition under `continue-on-error`).
- After the upload, `repomatic wait-pypi` blocks until PyPI serves the new version, so automation reacting to the release (a downstream pin bump) does not race its propagation. The action runs that command from the repomatic source tree it was fetched with, since a downstream caller checks nothing out.
- Runs on `ubuntu-26.04`.

### 🧩 Pack Claude Code plugin (`pack-plugin`)

```{note}
Repomatic-only. This job is not part of the shape `repomatic init` generates: it exists in the upstream `release.yaml` alone, as the reference consumer of the `release-assets` handoff described under [§ Extra release assets](#extra-release-assets-extra-assets). A downstream repository that wants its own extra asset writes an equivalent job of its own.
```

- Runs `repomatic pack-plugin`, which assembles `.claude/.claude-plugin/plugin.json` and every skill and agent the component registry declares into `repomatic-claude-plugin.zip`, then uploads it as the `release-asset-repomatic-claude-plugin.zip` run artifact the engine's `extra-assets` job collects. See [§ Claude Code plugin](claude-code-plugin.md).
- The job itself is unconditional, with no `if:` and no matrix. The `release` job gates on it, so a skip here would cascade into skipping the whole engine on ordinary pushes, taking `sync-dev-release` with it. Its steps run on a release push only, the one push that consumes the artifact.
- It packs the release commit, whose version `pack-plugin` stamps into the packaged manifest: on a release push, `main` HEAD is the post-release bump that follows it.
- Runs on `ubuntu-26.04`.

(github-workflows-release-build-yaml-jobs)=

## 📦 [`.github/workflows/_release-build.yaml` jobs](https://github.com/kdeldycke/repomatic/blob/main/.github/workflows/_release-build.yaml)

The release **fast lane**: it runs the squash-merge guard and the dependency shippability gate, computes project metadata, and builds (and signs) the Python wheel and sdist. The entry `release.yaml` calls it first so the `publish-pypi` job can ship to PyPI the moment the wheel exists, without waiting for the engine's binary compilation. It exposes the `package_built` and `release_commits_matrix` outputs that `publish-pypi` consumes, and the `metadata` output the engine lane reads instead of computing its own.

### 🧯 Squashed release (`squashed-release`)

- Detects squash-merged release PRs with `repomatic squashed-release`, which opens a GitHub issue labeled `🤖 ci` and assigned to the workflow actor, then fails the workflow. A re-run updates that issue instead of opening a second one
- Running it in the build lane fails fast: `release.yaml` gates the engine on `needs: build`, so a detected squash merge skips the engine (binaries, tag, release) entirely
- The release is effectively skipped: `create-tag` only matches commits with the `[changelog] Release v` prefix, so no tag, PyPI publish, or GitHub release is created from a squash merge
- The net effect of squashing freeze + unfreeze leaves `main` in a valid state for the next development cycle; the maintainer just releases the next version when ready
- **Runs on**:
  - Push to `main` only

### 🔗 Lint deps (`lint-deps`)

- Runs `repomatic lint-deps` against the tree being released, refusing to publish a project whose dependencies do not all resolve from the index its users install from
- Also reports version-policy warnings (upper bounds, missing floors, extras that install nothing, unsorted lists, misplaced type stubs, uncommented floors, over-long floor comments) alongside the shippability findings; these never affect the gate, see [§ What is checked automatically](dependencies.md#what-is-checked-automatically)
- Warns about a `lint-deps.allow` entry that matches no finding, since it would also exempt the next finding of its package: see [§ Allowing an exception](dependencies.md#allowing-an-exception)
- Reports a floor inside the cooldown as a warning, not a blocker, when only an array outside the published metadata declares it, like a dependency group: see [§ What blocks](dependencies.md#what-blocks)
- Fatal only on a release commit; every other push reports and annotates without failing, so test-driving a git branch mid-cycle stays frictionless
- `build-package` depends on it, which is what makes it a gate: a failure skips the wheel build, leaving `package_built` false so `publish-pypi` never fires, and fails the lane so the engine's tag, release and publish jobs are skipped with it
- Checks out the release commit rather than the push head: a rebase-merged release PR delivers the freeze and the post-release bump together, so `main` HEAD already carries the next `.devN`
- See [Dependency management § Shippable sources](dependencies.md#shippable-sources) for the rules, the failure classes, and the `lint-deps.allow` exemption
- **Requires**:
  - Python project with a `pyproject.toml` file

### 📦 Build package (`build-package`)

- Builds Python wheel and sdist packages using [`uv build`](https://github.com/astral-sh/uv), then signs each distribution with a PEP 740 attestation
- Tries the signing three times, a minute apart, since Sigstore's transparency log answers a server error now and then
- The signed artifact is shared run-scoped with both `publish-pypi` (PyPI upload) and the engine's `create-release` (GitHub release), so a single build feeds both
- **Requires**:
  - Python project with a `pyproject.toml` file
  - A green `lint-deps` gate

(github-workflows-release-engine-yaml-jobs)=

## 🚀 [`.github/workflows/_release-engine.yaml` jobs](https://github.com/kdeldycke/repomatic/blob/main/.github/workflows/_release-engine.yaml)

[Release Engineering is a full-time job, and full of edge-cases](https://web.archive.org/web/20250126113318/https://blog.axo.dev/2023/02/cargo-dist) that nobody wants to deal with. This workflow automates most of it for Python projects. The entry `release.yaml` gates it on `needs: build`, so it starts once the fast lane's wheel is ready (binary compilation therefore begins roughly one package build after the push). It computes no metadata of its own: the entry passes it the build lane's `metadata` output as its `metadata` input.

Every job here that holds a write scope sets `cache-mode: none`, so GitHub grants it no cache token, and turns off the cache of `astral-sh/setup-uv` with `enable-cache: false`. Any workflow of the default branch can write a cache entry, so restoring one into a job that tags, attests, uploads or publishes could carry a poisoned package into a release. `compile-binaries` keeps its compile cache, which a release commit never restores.

**Cross-platform binaries** — Targets 6 platform/architecture combinations (Linux/macOS/Windows × `x86_64`/`aarch64`). Unstable targets use `continue-on-error` so builds don't fail on experimental platforms. Job names are prefixed with ✅ (stable, must pass) or ⁉️ (unstable, allowed to fail) for quick visual triage in the GitHub Actions UI.

**Canary builds on ordinary pushes** — The full fleet only compiles for release commits, the weekly `schedule` trigger, and manual `workflow_dispatch` runs; an ordinary push rebuilds only the `[tool.repomatic] nuitka.dev-targets` canary subset. The [Nuitka compilation](nuitka.md) page is the canonical reference for the build cadence, compile caching, and measured build times.

At a glance, the build lane feeds both the PyPI publish and this engine; the engine runs a binary lane and the tag-and-release sequence, with a separate dev-release path for non-release pushes (dotted edges are uploaded assets):

```mermaid
flowchart TD
    push([Push to main]) --> squash{squashed-release}
    squash -->|squashed release PR| fail[Open issue, fail run]
    squash -->|clean| deps{lint-deps}
    deps -->|unshippable dependency| blocked[Fail lane, nothing published]
    deps -->|clean| build[build-package]
    build --> pypi[publish-pypi]
    build --> nuitka[compile-binaries]
    build --> relcommit{release commit?}
    relcommit -->|no| dev[sync-dev-release]
    relcommit -->|yes| tag[create-tag]
    nuitka --> testbin[test-binaries]
    tag --> draft[create-release draft]
    build -. wheel + sdist .-> draft
    nuitka -. binaries .-> draft
    draft --> pubrel[publish-release]
    pubrel --> vt[scan-virustotal]
    build -. assets .-> dev
    nuitka -. assets .-> dev
```

### ✅ Compile binaries (`compile-binaries`)

- Compiles standalone binaries using [`Nuitka`](https://github.com/Nuitka/Nuitka) for Linux/macOS/Windows on `x86_64`/`aarch64`
- Linux targets compile inside digest-pinned `manylinux_2_28` containers and macOS targets pin `MACOSX_DEPLOYMENT_TARGET`, so binaries keep the [documented OS floors](binaries.md#minimum-os-requirements) instead of inheriting the runner image's
- `repomatic run nuitka` prepares each build: it installs the `nuitka.extras` of `[tool.repomatic]`, resets a compile cache that grew past 2 GiB, runs Nuitka from a `uv run --with` layer over the project virtualenv, and adds what the target needs (`MACOSX_DEPLOYMENT_TARGET` and `--disable-cache=ccache` on macOS)
- Persists the Nuitka compile caches across runs with `actions/cache` (ccache objects on the gcc targets, Nuitka's internal `clcache` objects on MSVC, downloads and bytecode alongside them), so a warm build skips most of the C compilation. Release commits neither restore nor save the cache, and macOS is left out of it entirely: the `nuitka_cache` flag of each matrix entry says which. Each run saves a snapshot under its own commit key, so after the restore the job runs [`repomatic prune-caches`](cli.md#repomatic-prune-caches), which deletes every older snapshot of the target but the one just restored: without it the dead snapshots fill the 10 GB cache quota of the repository, and GitHub evicts live caches to make room. See [](nuitka.md#compile-caching)
- On non-release runs, self-tests the freshly-built binary in place with [`click-extra test-suite`](https://kdeldycke.github.io/click-extra/test-suite.html); the standalone `test-binaries` job is reserved for release commits
- Verifies each binary's architecture and measures its actual glibc / macOS floor against the declared one (`repomatic verify-binary`, parsing ELF/Mach-O/PE headers natively)
- On release pushes, each binary is attested, and [`repomatic pack-attestation --verify`](cli.md) checks its provenance and renames its sigstore bundle after the binary it covers (`<binary-name>.attestation.json`), so no two targets collide once the bundles are merged. Binaries and bundles leave the job as run artifacts, and [`publish-release`](#publish-release-publish-release) attaches them to the release
- **Requires**:
  - Python project with [CLI entry points](https://docs.astral.sh/uv/concepts/projects/config/#entry-points) defined in `pyproject.toml`
- **Skipped if** `[tool.repomatic] nuitka.enabled = false` is set in `pyproject.toml` (for projects with CLI entry points that don't need standalone binaries)
- **Skipped for** branches that don't affect code:
  - `format-images` (image formatting)
  - `format-javascript` (JavaScript formatting)
  - `format-json` (JSON formatting)
  - `format-markdown` (documentation formatting)
  - `format-shell` (shell script formatting)
  - `sync-blame-ignore-revs` (`.git-blame-ignore-revs` sync)
  - `sync-gitignore` (`.gitignore` sync)
  - `sync-mailmap` (`.mailmap` sync)
  - `update-dep-graph` (dependency graph docs)

### ✅ Test binaries (`test-binaries`)

- Runs test suites against compiled binaries using [`click-extra test-suite`](https://kdeldycke.github.io/click-extra/test-suite.html)
- Release commits only: re-validates each published artifact on a pristine VM, through the same upload/download round-trip a user's binary takes; non-release builds self-test inside `compile-binaries` instead of paying a second runner-queue slot per target
- Linux targets run inside the same `manylinux_2_28` container as the compile job, proving the glibc `2.28` floor at runtime
- **Requires**:
  - Compiled binaries from `compile-binaries` job
  - Test suite file (configured via `[tool.click-extra.test-suite]`; default `./tests/cli-test-suite.toml`)
- **Skipped for**:
  - Same branches as `compile-binaries`

### 📌 Create tag (`create-tag`)

- Creates a Git tag for the release version
- **Requires**:
  - A push that lands release commits on `main`, which the `is_release_push` metadata key reports
  - Release commits matrix from [`repomatic show-metadata`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/metadata/core.py)

### 🐙 Create release draft (`create-release`)

- Creates a GitHub release **draft** with the Python package attached, using `repomatic create-release`. A release that already carries the tag is left as it is, so a re-run passes
- The draft notes are the changelog section of the release commit, with the PyPI availability admonition from the start, so they never depend on a later cross-lane edit; non-PyPI projects get the plain release notes
- Attaches no binary: [`publish-release`](#publish-release-publish-release) uploads them, with their attestation bundles, from the [`compile-binaries`](#compile-binaries-compile-binaries) run artifacts while the release is still a draft (uploading to drafts is allowed)
- **Requires**:
  - Successful `create-tag` job

### 📖 Man pages (`manpages`)

- Renders one roff `.1` file per (sub)command in the Click tree declared by `[tool.repomatic.manpages]` by shelling out to `click-extra wrap --help-format man --output-dir man -- "${SCRIPT}"` against the consumer's already-synced venv
- Bundles the pages as a single, byte-deterministic `<asset-name>.tar.gz` with `repomatic pack-manpages`, and uploads it to the GitHub release **draft** with `repomatic pack-attestation --upload-to`, before `publish-release` publishes and locks the release
- The tarball is attested with the same provenance chain as the compiled binaries: its sigstore bundle rides along as an `<asset-name>.tar.gz.attestation.json` asset, named by [`repomatic pack-attestation`](cli.md) after the file it covers, and provenance verifies with `gh attestation verify <asset-name>.tar.gz --repo <consumer> --signer-repo kdeldycke/repomatic`, which `pack-attestation --verify` runs before the upload
- **Requires**:
  - `manpages.script = "..."` in `[tool.repomatic]`. The value follows the same shape as `click-extra wrap SCRIPT`: a `module:function` path (preferred when the console-script entry point dispatches through a wrapper), an entry-point name, a `.py` file path, or a plain importable module name
  - The consumer's `click-extra` floor is `>= 9`: `--help-format man` renders the roff source, and its `--output-dir DIR` option writes one `.1` file per resolved (sub)command into `DIR`, creating the directory if missing. On `8.x` the roff came from `wrap --man`, which `9.0` repurposed to page the typeset manual instead, so a consumer still on `8.x` fails this job until it upgrades
  - Successful `create-release` job (the draft must exist; the asset must be attached before `publish-release` locks the release: see [§ Immutable releases](#immutable-releases))
- The tarball stem defaults to `<package-name>-manpages`; override with `manpages.asset-name` in `[tool.repomatic]` to publish under a different name
- **Skipped if**:
  - `manpages.script` is empty (the default), which keeps the job silent for every project that has not opted in

### 📎 Extra release assets (`extra-assets`)

- Attaches consumer-built assets declared by the `release-assets` filename list in `[tool.repomatic]`: each file must be uploaded as a `release-asset-<filename>` run artifact by a job the consumer defines in its own release workflow, the same caller-side handoff the wheel's `build` lane uses
- The build code therefore stays in the downstream repository as regular workflow code, reviewed and linted there: the engine never executes consumer-supplied commands, it only downloads, attests, verifies, and uploads
- Assets are attested with the same provenance chain as the compiled binaries and uploaded to the GitHub release **draft** together with their sigstore bundle, before `publish-release` publishes and locks the release; provenance verifies with `gh attestation verify <file> --repo <consumer> --signer-repo kdeldycke/repomatic`
- [`repomatic pack-attestation`](cli.md) names that bundle. A repository declaring a single asset gets `<filename>.attestation.json`, matching the binaries and the man-page tarball, so the sidecar sorts directly beside what it covers. Several declared assets share one bundle (`actions/attest` emits a single attestation listing every subject), which then falls back to `<package-name>-extra-assets.attestation.json` because no one filename can claim it
- A declared asset whose artifact never landed fails the job loudly (`pack-attestation --require-declared`, before anything is attached), and that failure blocks `publish-release`, so a broken consumer build lane cannot silently ship a release without its asset. The release stays a draft, which is the recoverable state: re-run the lane, or attach the file by hand, then publish. Once published the release is immutable and the asset can never be added
- **Requires**:
  - A non-empty `release-assets` list in the consumer's `pyproject.toml`, with space-free filenames
  - A consumer-side job uploading each `release-asset-<filename>` artifact; gate the engine call on it (like `needs: build` for the wheel) so the artifact exists before the engine reaches this job
  - Successful `create-release` job (the draft must exist; the assets must be attached before `publish-release` locks the release: see [§ Immutable releases](#immutable-releases))
- **Skipped if**:
  - `release-assets` is empty (the default), which keeps the job silent for every project that has not opted in

### 🎉 Publish release (`publish-release`)

- Publishes the draft GitHub release after all assets (Python package, binaries, man pages, extra assets) have been uploaded
- Attaches the compiled binaries and their attestation bundles itself, from the run artifacts [`compile-binaries`](#compile-binaries-compile-binaries) left behind. [`repomatic pack-binaries --upload-to`](cli.md) copies each versioned binary to a versionless alias (`repomatic-linux-x64.bin`) so the `releases/latest/download` URLs keep resolving, then uploads them, leaving out the Python distributions `create-release` already attached
- Supports [GitHub immutable releases](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases): once published, tags and assets are locked, so flipping `--draft=false` is the terminal step of the release engine and every asset-uploading job must run upstream of it
- Uses `always()` so it runs even when `compile-binaries`, `manpages` or `extra-assets` is skipped (non-binary projects, no man pages, no extra assets), and still publishes when `compile-binaries` or `manpages` partially fails (unstable platforms): shipping the Python distributions beats blocking the release on one unstable platform
- That trade-off is permanent rather than deferred. Publishing locks the asset list, so a binary missing at this point can never be attached to that version: `v6.30.0` shipped without `windows-arm64`, `v7.5.0` without either Windows build, and `v7.7.0` without any binary at all. This is the intended behavior, not a gap to plug: a short release is recovered by releasing again, which a fast cycle makes cheap, so fix the build and let the next version carry it. What a short ship does leave behind is an install guide still linking the missing binaries: see [§ Repairing a short ship](https://github.com/kdeldycke/repomatic/blob/main/.claude/skills/repomatic-ship/SKILL.md#repairing-a-short-ship) for that cleanup
- A **failed** `extra-assets` is the one blocker: a file the consumer declared in `release-assets` must be on the release before it locks, or it never can be. The release is left as a draft instead
- **Requires**:
  - Successful `create-release` job (draft must exist)
  - Waits for `compile-binaries`, `manpages` and `extra-assets` so every asset is attached before the release locks

### 🛡️ VirusTotal scan (`scan-virustotal`)

- Downloads the release's versioned binaries (`.bin` and `.exe`) with `repomatic scan-virustotal --download`, which first waits for a freshly published release to list its assets
- Uploads those binaries to [VirusTotal](https://www.virustotal.com/), polls for analysis completion, and records each binary's `flagged / total` snapshot in `docs/assets/virustotal-scans.csv`
- Seeds AV vendor databases to reduce false positive detections for downstream distributors (Chocolatey, Scoop, etc.)
- Regenerates the binaries catalog (`docs/assets/binaries.csv` and its `docs/binaries.md` page) from the GitHub Releases API and the scan history via `repomatic sync-binaries`, then publishes the files through the job's pull request via `repomatic pr-sync`. Release notes stay clean: raw detection counts next to a download link read as a malware verdict without the context the page provides
- **Requires**:
  - `VIRUSTOTAL_API_KEY` repository secret ([free API key](https://www.virustotal.com/gui/my-apikey))
  - Successful `publish-release` job
- **Skipped if**:
  - `VIRUSTOTAL_API_KEY` secret is not configured: a job condition cannot read a secret, so the job's first step probes it and every later step is skipped without it
  - `publish-release` job did not succeed
- **Recording steps skipped if**: `binaries.sync = false` in [`[tool.repomatic]`](configuration.md) (the scan still runs and seeds AV vendor databases; the catalog and scan history are not committed)

> [!IMPORTANT]
> The recording lands in one long-lived pull request every release appends to, merged whenever you like. The detection counts are a trend read across releases rather than a verdict on any one of them, so nothing is lost by leaving it open: only the published binaries page lags. See [§ Scanning accumulates in one pull request](operation-contracts.md#scanning-accumulates-in-one-pull-request) for the full rationale, and set `binaries.sync = false` to disable the recording while keeping the scan.

### 🔄 Sync dev pre-release (`sync-dev-release`)

- Maintains a rolling dev pre-release on GitHub that mirrors the unreleased changelog section
- Attaches binaries and Python packages from build jobs via `--upload-assets`
- The dev tag (`vX.Y.Z.dev0`) is force-updated to point to the latest `main` commit
- Automatically cleaned up when a real release is created
- **Runs on**: Non-release pushes to `main` only
- **Requires**:
  - The wheel from the build lane (`build-package`, downloaded run-scoped) and the `compile-binaries` job (uses `always()` for resilience)
- **Skipped if**:
  - `dev-release.sync = false` in `[tool.repomatic]`

(github-workflows-self-maintenance-yaml-jobs)=

## 🔧 [`.github/workflows/self-maintenance.yaml` jobs](https://github.com/kdeldycke/repomatic/blob/main/.github/workflows/self-maintenance.yaml)

This workflow maintains repomatic's own package source and is the one file in `.github/workflows/` that `repomatic init` never materializes downstream. Because a consumer's repository never receives it, its jobs need no `github.repository` guard and it can pick a schedule without spending downstream CI on runs that would skip every step.

(github-workflows-sync-tool-versions-yaml-jobs)=

### 🔼 Sync tool versions (`sync-tool-versions`)

- **Upstream-only**: rewrites `repomatic/tooling/registry.py`, which exists only in this repository; downstream repos receive updated tool versions when they sync against a new repomatic release
- Bumps every tool in the `repomatic run` registry to its latest release past the [`minimum-release-age`](configuration.md#minimum-release-age) cooldown: GitHub Releases for binary tools (arbitre, Biome, gh, gitleaks, labelmaker, lychee, oxipng, ShellCheck, shfmt, typos), the npm registry for npm tools (awesome-lint, npm, Wrangler), PyPI for the rest (bump-my-version, mdformat, Nuitka, pyproject-fmt, ruff, ty, yamllint, zizmor)
- Bumps the packages pinned *alongside* a tool in its `uvx` environment too (mdformat's plugin set), which no other updater sees
- Reviews the PEP 740 provenance of every file of each PyPI release it bumps a tool or package to, like `sync-uv-lock` does: a release with an unattested file, after a release attested on every file, keeps the previous pin. So does a release with no attested file, after one with some
- Recomputes the SHA-256 checksums of the binary tools it bumps in the same pass, and downloads only their artifacts, so version bump and checksum land in one PR branch
- Verifies each download against its upstream attestation before recording its checksum, with the pinned `gh`: SLSA build provenance for arbitre, Biome and gh, the immutable release attestation for shfmt and typos. A download that does not verify fails the job, and no pull request opens
- Refreshes the bundled arbitre problem matcher from the tag of the arbitre it pins
- Runs via `uv run` against the local editable source, rewriting `repomatic/tooling/registry.py` directly
- **Runs on**: daily schedule and manual dispatch. Daily rather than weekly because the `minimum-release-age` cooldown already delays every adoption on its own, and a release becomes eligible on whatever weekday its cooldown expires
- **Requires**:
  - `REPOMATIC_PAT` secret with contents write permission
- **Skipped if**:
  - `tool-versions.sync = false` in `[tool.repomatic]`

(github-workflows-metrics-yaml-jobs)=

## 📈 [`.github/workflows/metrics.yaml` jobs](https://github.com/kdeldycke/repomatic/blob/main/.github/workflows/metrics.yaml)

Opt-in: `repomatic init` only materializes this file for a repository that set `metrics.sync = true`, since an accumulating store is a commitment rather than a default.

### 📈 Sample forge metrics (`sample-metrics`)

- Reads every repository in `[tool.repomatic.metrics] subjects` through whichever API its host speaks (GitHub, GitLab or Forgejo) with [`repomatic sample-metrics`](https://github.com/kdeldycke/repomatic/blob/main/repomatic/metrics/store.py), and appends one CSV row per subject, metric and date
- A counter like the star count accrues, so its curve can be charted; an attribute like the date of the newest release or commit keeps a single row, restamped only when it moves, so a run that finds it unchanged leaves the file untouched
- Rebuilds every GitHub subject's whole star curve from GitHub's star history, one reading per week that gained a star: those curves are complete from their first star rather than from the day sampling started. The endpoint is anonymous, so this covers the repositories a project merely tracks as well as the ones it owns. A subject on another forge has no such endpoint and is sampled forward instead, one reading per run, so for that curve the cadence is the resolution
- Redraws the configured SVG charts, stamped with the newest reading of the metric they plot rather than the run date, so a run that moved nothing rewrites nothing
- Publishes the store through one long-lived pull request that every run appends to, restoring the store from its branch before sampling so readings still awaiting review are added to rather than replaced (see [§ Sampling accumulates in one pull request](operation-contracts.md#sampling-accumulates-in-one-pull-request))
- Until that pull request is merged, the charts published from the default branch lag behind. Merging it starts a fresh accrual
- **Runs on**: quarterly schedule, manual dispatch, and `workflow_call` from downstream repositories. Quarterly because the charts plot multi-year trends and every run rebuilds a GitHub subject's curve whole, so a finer cadence adds commits without moving a curve. Never on push: sampling the same value twice in a day writes the same row
- **Requires**:
  - `REPOMATIC_PAT` secret with contents write permission, to open a pull request whose checks actually run
- **Skipped if**:
  - `metrics.sync = false` in `[tool.repomatic]`, or no subject is declared

(github-workflows-tests-yaml-jobs)=

## 🔬 [`.github/workflows/tests.yaml` jobs](https://github.com/kdeldycke/repomatic/blob/main/.github/workflows/tests.yaml)

### 📦 Package install (`test-package-install`)

- Verifies the package can be installed and all CLI entry points run correctly via every install method: `uvx`, `uvx --from`, `uv run --with`, module invocation (`-m`), `uv tool install`, `uv pip install` and `pipx run`
- Tests both the latest PyPI release and the current `main` branch from GitHub
- Runs once on a single stable OS/Python: install correctness does not vary by platform
- **Requires**:
  - `cli_scripts` from `metadata` job (skipped if no `[project.scripts]` entries)
- **Skipped for**:
  - Pull requests: the job installs the PyPI release and the `main` branch, not the code of the pull request

### 🔬 Run tests (`tests`)

- Runs the test suite across a matrix of OS (Linux/macOS/Windows × `x86_64`/`aarch64`) and Python versions: `3.11`, `3.15`, and the `continue-on-error` development `3.16` on every runner, plus the free-threaded `3.15t` as a stable single-runner smoke test (see [test matrix](test-matrix.md))
- Installs all optional extras (`--all-extras`) to catch incompatibilities between optional dependency groups
- Resolves the project again in any cell that carries a `resolution` matrix key, so a `lowest-direct` cell runs every declared dependency floor (see [test matrix § Run every declared floor in one cell](test-matrix.md#run-every-declared-floor-in-one-cell))
- Runs the suite from the unpacked sdist, outside the checkout and on the newest dependency releases, in any cell that carries a `source = "sdist"` matrix key (see [test matrix § Test the source distribution like a distribution](test-matrix.md#test-the-source-distribution-like-a-distribution))
- Runs `pytest` under the `[tool.coverage] report.fail_under` coverage floor, excluding `once`-marked tests (covered by the dedicated `once-tests` job)
- Runs `repomatic lint-coverage --no-fatal` on the coverage report, which warns when the floor sits more than two points under the coverage total
- Runs self-tests against the CLI test suite, through both the console script and `python -m`
- Job names prefixed with **✅** (stable) or **⁉️** (unstable, e.g., unreleased Python versions)

### 1️⃣ Run-once tests (`once-tests`)

- Runs the `once`-marked tests (CLI invocability, plugin registration, metadata checks) on a single stable runner: their outcome does not vary across the OS/Python matrix
- The matrix `tests` job excludes them with `pytest -m "not once"`
- Opts out of the coverage floor with `--cov-fail-under=0`: this slice alone covers a fraction of the package, so the matrix job owns the ratchet

### 🖥️ Validate architecture (`validate-arch`)

- Checks that the detected CPU architecture matches what the runner image advertises
- Ensures runners are not silently using emulation (like x86_64 on aarch64)
- **Requires**:
  - Build targets from `metadata` job
- **Skipped for**:
  - Pull requests: the architecture of a runner image does not depend on the code

(github-workflows-unsubscribe-yaml-jobs)=

## 🔕 [`.github/workflows/unsubscribe.yaml` jobs](https://github.com/kdeldycke/repomatic/blob/main/.github/workflows/unsubscribe.yaml)

### 🔕 Unsubscribe from closed threads (`unsubscribe-threads`)

- Unsubscribes from notification threads of closed issues and pull requests after a configurable inactivity period (default: 3 months)
- Asks the API for the threads last updated before the cutoff and inspects them all, oldest first. Only the unsubscribes are capped (default: 200 per run, which a manual run can raise with its `max-unsubscribes` input), since each one costs two REST calls where fifty inspections cost one GraphQL point
- Supports dry-run mode via `workflow_dispatch` to preview candidates without acting
- Streams per-thread progress to the job log; the markdown report lands in the step summary
- **Requires**:
  - `REPOMATIC_NOTIFICATIONS_PAT` secret, a classic PAT with the `notifications` scope (skips silently when not configured; the setup guide issue walks through creating it)
  - `notification.unsubscribe = true` in `[tool.repomatic]` (opt-in; thin caller workflow is not generated by default)
- **Skipped if**:
  - upstream `kdeldycke/repomatic` repo (except via `workflow_call`)

(what-is-this-metadata-job)=

## 🧬 What is this `metadata` job?

Most jobs in this repository depend on a shared parent job called `metadata`. It runs first to extract contextual information, reconcile and combine it, and expose it for downstream jobs to consume.

This expands the capabilities of GitHub Actions, since it allows to:

- Share complex data across jobs (like build matrix)
- Remove limitations of conditional jobs
- Allow for runner introspection
- Fix quirks (like missing environment variables, events/commits mismatch, merge commits, etc.)

This job relies on the [`repomatic show-metadata` command](https://github.com/kdeldycke/repomatic/blob/main/repomatic/metadata/core.py) to gather data from multiple sources:

- **Git**: current branch, latest tag, commit messages, changed files
- **GitHub**: event type, actor, PR labels
- **Environment**: OS, architecture
- **`pyproject.toml`**: project name, version, entry points

To see the full set of keys it exposes to downstream jobs, run `repomatic show-metadata --list-keys`:

```{click:source}
:hide-source:
from repomatic.cli.main import repomatic
```

```{click:run}
result = invoke(repomatic, args=['show-metadata', '--list-keys'])
assert result.exit_code == 0
```

> [!IMPORTANT]
> This flexibility comes at the cost of:
>
> - Making the whole workflow a bit more computationally intensive
> - Introducing a small delay at the beginning of the run
> - Preventing child jobs to run in parallel before its completion
>
> But is worth it given how [GitHub Actions can be frustrating](https://nesbitt.io/2025/12/06/github-actions-package-manager.html).

## How does it work?

### `uv` everywhere

All Python dependencies and CLIs are installed via [`uv`](https://github.com/astral-sh/uv) for speed and reproducibility.

### Smart job skipping

Jobs are guarded by conditions to skip unnecessary steps: file type detection (only lint Python if `.py` files exist), change detection (only lint YAML when the push or pull request changes a YAML file), branch filtering (`prepare-release` skipped for most linting), and bot detection.

### Dynamic test matrices

GitHub's `strategy.matrix` is a static Cartesian product: you list values per axis, optionally add or exclude fixed combinations, and that's it. There is no way to conditionally add dimensions, replace values in-place, or remove axis entries based on project configuration.

`repomatic` generates matrices dynamically in the [`metadata` job](#what-is-this-metadata-job), applying a chain of transformations that downstream projects control via [`[tool.repomatic.test-matrix]`](configuration.md):

1. `replace`: swap one axis value for another (e.g., pin a specific Python patch version).
2. `remove`: delete values from an axis entirely.
3. `variations`: add new dimensions or extend existing ones (full CI only, keeping PR feedback fast).
4. `exclude`: remove matching combinations, with partial matching across axes.
5. `include`: add or augment combinations, processed after excludes so they take priority.

Operations are applied in that order, so downstream projects can express matrix shapes that static YAML cannot: different dimensions for PR vs full CI, axis-level transformations without rewriting the entire matrix, and ordered operations that compose predictably.

For how to *choose* what the matrix tests (covering the shipped config broadly while keeping forward-looking axes cheap, pinning a dependency floor, selecting runners by measured speed) plus a runner-speed inventory and a worked example, see [Test matrix](test-matrix.md).

### Matrix `fail-fast` strategy

Whether a matrix job overrides the default `fail-fast: true` depends on what the cells produce, not on which workflow they live in. Three categories:

1. **Asset-producing matrices that feed an immutable downstream artifact.** Each cell builds something the next job ships and cannot retroactively fix. Override to `fail-fast: false` so a transient runner crash on one cell does not cancel siblings whose output was already valid: shipping partial coverage is strictly better than shipping nothing. Downstream gates must accept `result != 'skipped'` (not `== 'success'`) so partial-success runs still flow through. **Applies to:** `compile-binaries` (binaries that `publish-release` attaches to the draft release before [§ Immutable releases](#immutable-releases) locks them).
2. **Info-gathering matrices.** Each cell collects diagnostic data and the value of the run scales with how many cells reported. Override to `fail-fast: false` so a single failure does not erase the rest of the snapshot. **Applies to:** `tests` (per-cell `continue-on-error` already decides what fails the workflow) and `test-binaries` (gated with `always()` besides, so one failed build cell neither skips nor cancels the healthy targets' tests: its own cell fails on the missing artifact, which the advisory nature tolerates).
3. **Advisory or single-cell matrices.** Tests that do not gate publication, validations, or matrices that typically run with one cell. Keep the default `fail-fast: true`: cancelling siblings on the first failure saves runner minutes, and a real regression is resolved by fixing the underlying code (then re-running) or, for already-published releases, by skipping that version (see [§ Immutable releases](#immutable-releases)) rather than by exhaustively diagnosing every platform up front. **Applies to:** `validate-arch` and the single-cell publish-pipeline matrices (`build-package`, `create-tag`, `publish-pypi`, `create-release`, `publish-release`, `scan-virustotal`).

GitHub resolves a job's `strategy.matrix` during setup even when the job's `if:` guard will skip it, so a matrix expression that resolves to an empty or null value can abort the entire run with `Unexpected value ''` before `if:` is ever checked. This surfaces when a project disables binary builds (`nuitka.enabled = false` makes `nuitka_matrix` null), turning every non-release push red. Two triggers exist: a `workflow_call` output read as a bare string (an empty `release_commits_matrix` becomes `fromJSON('')`), and a matrix-derived `runs-on: ${{ matrix.os }}` that cannot resolve against an absent matrix. The fix is a fallback to a valid empty matrix. `matrix: ${{ ... || fromJSON('{"include":[]}') }}` expands the job to zero runs, so it skips cleanly instead of failing the workflow. `compile-binaries`, `test-binaries`, and the caller's `publish-pypi` job carry this fallback; a job that pins a static `runs-on` and has no other matrix-derived fields (like `create-tag`) already skips cleanly on a null matrix and needs none.

### Maintainer-in-the-loop

Workflows never act silently. Every proposed change opens a pull request; every action needed opens an issue. You review and decide, and no change to your source lands without your approval.

Every file-modifying job goes through a pull request, scanning and sampling included: the two that accrue a history publish through one long-lived pull request each run appends to, rather than one per run nobody would read. The only writes reaching the default branch on their own are the version machinery's `[changelog]` commits, which carry the release you triggered rather than a change proposed to you.

### Configurable with sensible defaults

Downstream projects customize behavior via [`[tool.repomatic]`](configuration.md) in `pyproject.toml`. Workflows also accept `inputs` for fine-tuning, but the configuration file is the primary interface.

### Idempotent operations

Safe to re-run: tag creation skips if already exists, version bumps have eligibility checks, PRs update existing branches.

### Graceful degradation

Fallback tokens (`secrets.REPOMATIC_PAT || secrets.GITHUB_TOKEN`) and `continue-on-error` for unstable targets. Job names use emoji prefixes for at-a-glance status: **✅** for stable jobs that must pass, **⁉️** for unstable jobs (like experimental Python versions or unreleased platforms) that are expected to fail and won't block the workflow. [`repomatic ci-status`](cli.md) reads the same glyphs back, reporting each workflow's latest run and which of its failing jobs actually gate a merge. It reports a run that was cancelled, or whose jobs were all skipped, as such and never as green: that commit has no result from the workflow. A run that GitHub could not start (`startup_failure`) has no job either, and reads as a workflow-level failure that blocks the merge. A run that has no job yet reads `not started`, and `--wait` keeps waiting for it.

### Dogfooding

This repository uses these workflows for itself.

### Dependency strategy

All dependencies are pinned to specific versions for stability, reproducibility, and security. The update machinery is entirely self-hosted: no third-party dependency bot is required.

#### Pinning mechanisms

| Mechanism                   | What it pins                       | How it's updated                                                    |
| :-------------------------- | :--------------------------------- | :------------------------------------------------------------------ |
| `uv.lock`                   | Project Python dependencies        | `sync-uv-lock` updater in `sync-deps` job                           |
| SHA-pinned `uses:` refs     | GitHub Actions                     | `sync-action-pins` updater in `sync-deps` job                       |
| Inline version literals     | npm packages, `uvx` PyPI pins      | `sync-workflow-pins` updater in `sync-deps` job                     |
| Binary tool registry        | `repomatic run` tool versions      | `sync-tool-versions` job in `self-maintenance.yaml` (upstream only) |
| `uv --exclude-newer` option | Transitive Python dependencies     | Time-based window                                                   |
| Tagged workflow URLs        | Remote workflow `uses:` references | Release process (freeze/unfreeze commits)                           |
| `uv run --frozen`           | CLI from the project lockfile      | Release freeze                                                      |

#### Hard-coded versions in workflows

GitHub Actions and npm packages are pinned directly in YAML files:

```yaml
  - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
  - run: npm install eslint@9.39.1       # Pinned npm package
```

GitHub Actions are pinned to full commit SHAs, with the semver tag preserved as a trailing comment. The `sync-action-pins` updater reads the comment, fetches the latest release, and rewrites the `uses:` line with the new SHA. The `sync-workflow-pins` updater handles the npm and PyPI version literals.

Give each tool that a workflow calls an exact version in a shape one of these updaters reads: a SHA-pinned `uses:` ref, a `uvx 'pkg==x.y.z'` or `--with 'pkg==x.y.z'` literal, an `npm install pkg@x.y.z` or `npx pkg@x.y.z` literal, the tag of `gh release download vX.Y.Z --repo owner/repo`, or the `version:` input of `astral-sh/setup-uv`. Three kinds of tool escape them:

- A tool with no version resolves to the newest release on every run, outside the cooldown.
- A tool that the runner image provides has no version in the repository for a job to bump. Use a pinned dependency that already does the same work.
- A version literal in another shape looks maintained, and no job reads it. A `gh release download vX.Y.Z` with no `--repo` is the usual one. Where a pin cannot take a recognized shape, write a comment beside it that names who bumps it. A job that such a pin breaks stays red on every run, which teaches readers to ignore the red runs of its workflow.

Write the tag of a release once. `sync-workflow-pins` rewrites that literal alone, so an asset name or a checksum lookup that repeats the version breaks on the next bump: match the asset with a glob.

#### Cooldowns

Every updater respects a cooldown, whether it runs inside `sync-deps` or on its own. `sync-action-pins`, `sync-workflow-pins`, and `sync-tool-versions` share [`minimum-release-age`](configuration.md#minimum-release-age) (default `"1 week"`): a release is only adopted once it has been public for at least that long, giving upstream time to yank a bad cut. uv's `--exclude-newer` is its counterpart guarding `sync-uv-lock`, and `sync-dep-sources` adopts a fresh release through that same window with an explicit `exclude-newer-package` freeze.

These three updaters also skip prereleases, unless the pin is a prerelease itself. A pin like `gh release download v2.1.7-beta` then moves to a newer prerelease or final release, so a project that tags each release as a prerelease still gets updates. A pin on a final release never moves to a prerelease.

To [mitigate supply chain attacks](https://blog.yossarian.net/2025/11/21/We-should-all-be-using-dependency-cooldowns), a new release reaching the cooldown threshold produces a PR automatically.

Each cooldown-gated PR mirrors the `sync-uv-lock` body. Above the update table it prints the effective cutoff date (`today` minus `minimum-release-age`). For pins that resolve to a GitHub source (every action, the GitHub-backed registry tools, and the PyPI version literals and `gh release download` tags in workflows), a `Release notes` dropdown then collects the adopted versions' upstream notes; npm literals have no source-discovery path, so they carry no notes. A final `⏸️ Held back by cooldown` section lists every scanned pin with a newer release still inside the window, alongside the date each becomes adoptable.

#### `uv.lock` and `--exclude-newer`

The `uv.lock` file pins all project Python dependencies. The `sync-uv-lock` updater runs `uv lock --upgrade` on a schedule and opens a PR when real changes are detected (timestamp-only noise is skipped).

The [`exclude-newer`](https://docs.astral.sh/uv/reference/settings/#exclude-newer) setting in `[tool.uv]` ignores packages released within a short window, providing a buffer against freshly-published broken releases. The window is a relative span (`1 week`), so it moves forward on its own at every lock. The `sync-uv-lock` updater re-applies it from the bundled template before each re-lock.

`sync-uv-lock` passes that window to `uv lock` as an explicit `--exclude-newer` flag instead of letting uv read it from `pyproject.toml`. Every workflow exports a `UV_EXCLUDE_NEWER` (see [install-time cooldown](#install-time-cooldown) below), and an environment variable outranks `[tool.uv]`: left implicit, a CI lock would resolve against a different window than a developer running the same command, and the two machines would keep reverting each other's lock.

#### Install-time cooldown

The cooldowns above gate what gets *written into a pin or a lockfile*. A separate layer gates what any command *resolves at run time*: each workflow declares `UV_EXCLUDE_NEWER` and `NPM_CONFIG_MIN_RELEASE_AGE` in a workflow-level `env:` block, so every `uvx`, `uv pip install`, `uv run --with`, `uv tool install`, `npm install` and `npx` in every job refuses a package published inside the window, transitive dependencies included.

The block sits at workflow level rather than on each job or each command because the gap it closes is the command nobody thought to protect: a debugging step, a one-off experiment, a job added next year. Its window is a literal rather than a `metadata` job output, since a workflow-level `env:` block cannot reference `needs`, and the `metadata` job itself runs `uvx` to compute its outputs. `tests/test_workflows.py` holds that literal equal to [`minimum-release-age`](configuration.md#minimum-release-age).

uv takes the window as a friendly duration (`1 week`), an ISO 8601 span (`P7D`) or an absolute date. npm counts whole days and needs `11.10.0` or newer: an older npm ignores the setting without an error. A knob with such a version floor needs a floor check beside it, so `repomatic run` reads the version of the npm that installs a tool, and warns when the cooldown does not apply.

A client of a live registry with no cooldown knob gets no floating version range. Pin an exact version that a cooldown-gated updater already vetted, or route the install through a client that has a knob. [meta-package-manager's inventory](https://kdeldycke.github.io/meta-package-manager/cooldown.html#supported-managers) lists the clients that have one, and they keep gaining it: `pip` got `--uploaded-prior-to` in `26.1`, and `pipx` inherits it from the pip inside each environment it manages.

A cooldown is not a hash. A cooldown proves that a version has been public long enough for a compromise to show. A pin proves that everyone resolves the same version. A checksum proves that the bytes are the ones that version shipped. A tree that `uvx` resolves has the cooldown and no checksum, because a `uvx` environment has no lockfile: `uv.lock` is the only place where a Python dependency is pinned by hash.

A resolution that the cooldown filtered is not a dependency conflict, and no exit code tells the two apart. Read the `hint:` line of a uv `No solution found` error first: it names the filtered package, the cutoff it hit and the version uv would otherwise pick. The cooldown can also hold back the release that fixes a bug, so compare the version that resolved against the newest release before you trace the bug into the dependency.

Five installs opt out, each as narrowly as it can:

| Install                                    | Scope       | Why                                                                                                                                                                                                                                                                                                                             |
| :----------------------------------------- | :---------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| The frozen `repomatic` self-pin            | One package | Moves in lockstep with the `uses:` refs, so it names a release published minutes earlier. Both the release freeze and `sync-workflow-pins` splice `--exclude-newer-package` in beside the pin.                                                                                                                                  |
| A security fix inside the window           | One package | `audit --fix` reaches the fix through an `exclude-newer-package` entry rather than lifting `exclude-newer` for everything.                                                                                                                                                                                                      |
| A registry tool pinned ahead of the window | One package | A hand bump can pin a tool before its release clears the window. A dated `exclude-newer-package` entry in `pyproject.toml` then admits it, and `sync-uv-lock` prunes the entry once the window has passed its date. The entry covers one repository: another one that adopts the release before that date needs the same entry. |
| A dependency its own maintainer publishes  | One package | The cooldown guards against a compromised upstream, which does not apply when the publisher and the consumer are one person. A zero-span `exclude-newer-package` entry admits one release: `sync-uv-lock` freezes the span to a date, then prunes the entry once that release clears the window.                                |
| The `test-package-install` job             | One job     | Its subject *is* the fresh release, so a cooldown makes the question it answers unanswerable. It holds no secrets and inherits `permissions: {}`.                                                                                                                                                                               |

A consuming repository holds its own exemptions to the same rule, and usually has none. Each one carries a comment that names what breaks without it, at the narrowest scope that still works: a package before a job, a job before a workflow.

The handful of `apt-get install` steps are not a sixth exemption: a distro archive is not a live registry. It is frozen at release and moves only through the distribution's own staging, so the delay a cooldown adds is already built in one layer down, and a distro version string names the maintainer's build rather than an upstream publish date, leaving a publish-date filter nothing to filter on. [meta-package-manager's inventory](https://kdeldycke.github.io/meta-package-manager/cooldown.html#supported-managers) marks these managers N/A rather than unsupported for that reason. A third-party repository added by hand (a PPA, a vendor `.repo` file) is the real exception, since it is a single-publisher registry with none of that staging behind it: pin the version there, or fetch an artifact with a checksum.

Each of those steps refreshes the Ubuntu archive alone, with `apt-get update -o Dir::Etc::sourcelist=/etc/apt/sources.list.d/ubuntu.sources -o Dir::Etc::sourceparts=-`. The runner image also ships third-party sources, like `packages.microsoft.com`, and a fault in one of them would otherwise fail a job that installs nothing from it.

Prefer the [tool registry](tool-runner.md) to `apt-get` when both can supply a binary: the registry version is pinned, verified against a checksum, and the same on every runner and every developer machine. For a tool that a plugin shells out to, declare it in the `path_tools` of the plugin's host, as `mdformat` does for `shfmt`. Write the calls that remain with `apt-get`, which the `apt(8)` man page prefers to `apt` in a script, and with `--no-install-recommends`. Then name each package that the dropped Recommends provided.

#### Tagged workflow URLs

Workflows in this repository are **self-referential**. The [`prepare-release`](https://github.com/kdeldycke/repomatic/blob/main/.github/workflows/changelog.yaml) job's freeze commit rewrites workflow URL references from `main` to the release tag, ensuring released versions reference immutable URLs. The unfreeze commit reverts them back to `main` for development.

### Release engineering

A maintainer cuts a release with the [`/repomatic-ship`](agent-skills.md) skill, which reconciles the tree, commits and pushes, waits on CI, and runs `/babysit-ci` for each failure until `main` is green. The maintainer then merges the release PR with "Rebase and merge". Everything below is what that merge triggers.

A complete release consists of all of the following:

- Git tag (`vX.Y.Z`) created on the freeze commit.
- GitHub release with release notes matching the `changelog.md` entry.
- Binaries attached for all 6 platform/architecture combinations (linux-arm64, linux-x64, macos-arm64, macos-x64, windows-arm64, windows-x64).
- PyPI package published at the matching version.
- `changelog.md` entry with the release date and comparison URL finalized.

If any item is missing, the release is incomplete.

#### Freeze and unfreeze commits

The [`prepare-release`](#github-workflows-changelog-yaml-jobs) job creates a PR with exactly **two commits** that must be merged via "Rebase and merge" (never squash):

1. **Freeze commit** (`[changelog] Release vX.Y.Z`): finalizes the changelog date and comparison URL, removes the "unreleased" warning, freezes workflow action references to `@vX.Y.Z`, freezes CLI invocations to a PyPI version, and re-locks `uv.lock` so the tag carries a lock entry matching its own version.
2. **Unfreeze commit** (`[changelog] Post-release bump`): reverts action references back to `@main`, reverts CLI invocations to local source, adds a new unreleased changelog section, bumps the version to the next patch, and re-locks again.

Not everything the freeze pins is reverted. Four release pins **ratchet forward** instead: the binary download URLs in `docs/install.md`, the versioned CLI examples of every top-level page of `docs/` but the changelog pages (like the `Specific version` tab of `docs/install.md`), the plugin marketplace entry's `version` in `.claude-plugin/marketplace.json`, and the `version` of the plugin manifest in `.claude/.claude-plugin/plugin.json`. The freeze moves them to the new tag and the unfreeze leaves them there, so `main` names the newest published release rather than a tag that does not exist yet. That marketplace entry's `ref` beside it round-trips like a workflow reference, since a tag pin would freeze the plugin's content for a whole cycle.

The auto-tagging job depends on these being **separate commits**: it uses `release_commits_matrix` to identify and tag only the freeze commit. Squashing would merge both into one, breaking the tagging logic.

On `main`, workflows run the CLI with `uv --no-progress run --frozen -- repomatic`, which installs the project from `uv.lock` (dogfooding). The freeze commit rewrites these to `uvx --no-progress --exclude-newer-package repomatic=P0D 'repomatic==X.Y.Z'` so tagged releases resolve a published package from PyPI, which is what a downstream repo needs: it has no lockfile for this project. The unfreeze commit reverts them for the next development cycle.

The asymmetry is deliberate. A lockfile entry is pinned *and* hash-verified, so it is a stronger guarantee than the publication-age cooldown, and unlike an index resolution it cannot be made unsatisfiable by one. An isolated `uvx --from .` re-resolved `[project.dependencies]` on every call while reading neither `uv.lock` nor any project configuration that could have carried an `exclude-newer-package` exemption, so raising a dependency floor onto a release younger than [`minimum-release-age`](configuration.md) took every workflow down at once, with nowhere to record the exemption.

Insulating this repository does not remove the hazard, it relocates it: a runtime or extra floor inside the window now resolves fine here and breaks only whoever installs the release from an index. A conformance test rejects such a floor before it can be merged.

The version string moves through the two commits and back to a fresh development cycle:

```mermaid
stateDiagram-v2
    direction LR
    [*] --> Development
    Development: Dev cycle. X.Y.Z.dev0 on main, refs @main
    Development --> ReleasePR: prepare-release opens the PR
    state "Release PR, rebase-merge only" as ReleasePR {
        [*] --> Freeze
        Freeze: Freeze commit. Refs at @vX.Y.Z, CLI at X.Y.Z
        Freeze --> Unfreeze
        Unfreeze: Unfreeze commit. Refs back to @main, next patch
    }
    ReleasePR --> Tagged: rebase-merge, auto-tag hits the freeze commit
    Tagged: Tagged release vX.Y.Z. Built, published, GitHub release
    Tagged --> Development: unfreeze lands, main on next dev cycle
```

#### Squash merge safeguard

The [`squashed-release`](#github-workflows-release-build-yaml-jobs) job catches squash-merged release PRs by checking if the head commit message starts with `` Release `v `` (the PR title pattern) rather than `[changelog] Release v` (the canonical freeze commit pattern). When detected, it opens a GitHub issue assigned to the person who merged, then fails the workflow. A later squash merge, or a re-run, reopens or updates that one issue instead of opening another. Existing safeguards in `create-tag` prevent tagging, publishing, and releasing from a squashed commit.

The net effect of squashing freeze + unfreeze leaves `main` in a valid state for the next development cycle: the maintainer releases the next version when ready.

#### `workflow_run` checkout pitfall

When `workflow_run` fires, `github.event.workflow_run.head_sha` points to the commit that *triggered* the upstream workflow, not the latest commit on `main`. If the release cycle added commits after that trigger (freeze + unfreeze), checking out `head_sha` produces a stale tree.

The fix: use `github.sha` instead, which for `workflow_run` events resolves to the latest commit on the default branch. The `workflow_run` trigger's purpose is *timing* (ensuring tags exist), not pinning to a specific commit. See [actions/checkout#504](https://github.com/actions/checkout/issues/504) for context on checkout's default merge commit behavior.

#### Immutable releases

The release workflow creates a draft, uploads all assets, then publishes. Once published with [GitHub immutable releases](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases) enabled, tags and assets are locked. Tag names are permanently burned: reinforcing the skip-and-move-forward principle.

Immutability only blocks **asset uploads and modifications** on published releases (`HTTP 422: Cannot upload assets to an immutable release`). Published releases can still be **deleted** (along with their tags via `--cleanup-tag`).

**Dev releases use drafts.** The [`sync-dev-release`](#github-workflows-release-engine-yaml-jobs) job creates dev pre-releases as drafts (`--draft --prerelease`) rather than published pre-releases. Drafts allow the workflow to upload binaries and packages after creation. The release stays as a draft permanently: it is never published. On the next push, the job edits the draft of the current version in place. A push that skips binary compilation then keeps the binaries of the previous build. The job also deletes the dev drafts of earlier versions (drafts are always deletable). A real release deletes every dev draft with `repomatic sync-dev-release --delete`, which calls `cleanup_dev_releases()`. See `repomatic/github/dev_release.py` for implementation.

#### Concurrency strategies

Every workflow cancels with `cancel-in-progress: true`, and its group decides what a newer run supersedes. Read the `concurrency:` block in each workflow file for the exact YAML.

**`release.yaml`: SHA-based unique groups.** Tagging, PyPI publishing, and GitHub release creation must run to completion. The block lives on the push-triggered entry workflow, not the reusable `_release-engine.yaml` it calls: GitHub decides run cancellation from the entry workflow's group, and a block on the engine lane (reached via `needs: build`) joins its group only after the build lane finishes, too late to cancel queued or building runs. A simple thin caller cancels fine without its own block because its single job joins the reusable workflow's group immediately; the release entry can't, so it declares concurrency itself. Using conditional `cancel-in-progress: false` doesn't work: it's evaluated on the *new* workflow, not the old one. If a regular commit is pushed while a release workflow is running, the new workflow would cancel the release because they share the same concurrency group. The solution: give each release run its own unique group using the commit SHA. Both `[changelog] Release` and `[changelog] Post-release` patterns must be matched because when a release is pushed, the event contains **two commits bundled together** and `github.event.head_commit` refers to the most recent one (the post-release bump). `schedule` and `workflow_dispatch` runs are isolated the same way, keyed on `github.run_id` rather than a SHA: they compile the [full target fleet](nuitka.md#build-cadence) on purpose, and a dispatch sharing the branch group was observed cancelled mid-build by the next push.

**`tests.yaml`: SHA-based unique groups for a release push.** The run of a release push is the one post-merge test of the release tree, so it gets a group of its own the same way, and no later push cancels it.

**`autofix.yaml` and `lint.yaml`: SHA-based unique groups for a version-machinery push.** Every job of these two workflows skips a push whose head commit carries the `[changelog] ` prefix: a version bump, or a release push, which ends on its post-release bump. In the branch group, that push would cancel the run of the commit before it and run nothing in its place, so that commit would get no lint and no autofix pass. In a group of its own, the push leaves that run to finish.

**Every other workflow: one group per branch.** A newer run supersedes an older one, which is the right outcome there: `labels.yaml` runs only `sync-labels` on a release push, which the next push runs again, and a later `docs.yaml` run publishes a newer tree. Sparing the docs run of a release push would let its deploy finish last and put the older site back live.

**`changelog.yaml`: event-scoped groups.** `changelog.yaml` includes `github.event_name` in its concurrency group to prevent cross-event cancellation. Without `event_name`, the `workflow_run` event (which fires when "🚀 Build & release" completes) would cancel the `push` event's `prepare-release` job, then skip `prepare-release` itself (due to `if: github.event_name != 'workflow_run'`), so `prepare-release` would never run.

The generator behind these workflow files is documented on the [`repomatic.github.workflow_sync`](repomatic.github.workflow_sync.md) page.
