# Changelog

## [`9.1.1.dev0` (unreleased)](https://github.com/kdeldycke/repomatic/compare/v9.1.0...main)

> [!WARNING]
> This version is **not released yet** and is under active development.

## [`9.1.0` (2027-01-01)](https://github.com/kdeldycke/repomatic/compare/v9.0.0...v9.1.0)

- Add the `format-javascript` job, which formats JavaScript files with Biome through the new `repomatic run --paths` option.
- Add the `checkout-token` check to `lint-repo`, which warns when a job that pushes only through `pr-sync` passes a `token:` to its checkout.
- Add three bundled skills: `audit-repo-issues` scouts the issues of another repository, `pr-triage` audits open pull requests, and `wrapup-session` closes a session.
- Add to the `sphinx-docs` agent the rules that make a `{todo}` reach the `todolist` page.
- Add `sphinx_sitemap` to the canonical extension list of the `sphinx-docs` agent.
- Add to the `sphinx-docs` agent a warning that the `replacements` extension turns `(c)`, `(r)` and `(tm)` into symbols.
- Add to the `sphinx-docs` agent how a CLI that does not use Click renders its help live with `{python:run}`.
- Add to the `sphinx-docs` agent the doctest pattern that runs the `pycon` examples of a readme and of the docs pages.
- Add to the `repomatic-upgrade` skill that a hand pin move commits the fix of each value the release rejects.
- Add to the `repomatic-blame-ignore` skill that a commit changing only binary files stays out of the list.
- Add to the `babysit-ci` skill that a job no runner acquired takes a new run with `gh workflow run`, not a rerun with `--failed`.
- Add to the `babysit-ci` skill that a CI fix starts from the job's exact error message and starting state.
- Add to the `repomatic-changelog` skill the rules that give a feature one bullet with its parts, and group the entries that only add documentation by area.
- Add to the `repomatic-ship` skill that its gate runs ShellCheck once the pin moved, which CI does only when a push changes a shell file.
- Add to the `repomatic-ship` skill that a defect older than the cycle is release work when the cycle promises the behavior it breaks.
- Add to the `file-bug-report` skill that a report tests the other explanations of its observations before it names one.
- Add to the `file-bug-report` skill that a reproducer runs as the draft prints it, through the entry point that the report names.
- Add to the `file-bug-report` skill that a fact sheet quotes the project's AI rules, and names the sources that are private.
- The bundled `awesome-triage`, `repomatic-blame-ignore`, `repomatic-ship` and `repomatic-upgrade` skills now close with the `wrapup-session` skill when the session has it.
- The bundled `awesome-triage` skill now fails an issue that arrived without its form's label, and counts an author's same-day submissions across all of GitHub.
- The bundled `awesome-triage` skill now closes a rejected link suggestion as `not planned`.
- The bundled `file-bug-report` skill now writes its drafts to the folder that the user's instructions name for drafts, not to the session's scratch directory.
- `ci-status --wait` doubles its wait on each refusal of a rate limit that names no reset time, up to 10 minutes.
- The error for `site.deploy = "cloudflare-pages"` now links the runbook that moves a site to Cloudflare Workers.
- The octicon registry of `title-octicons` and the `sphinx-docs` agent now gives `mscp.md` the `shield-check` octicon.
- `lint-repo` now fails on a `_redirects` pattern that never fires because a live Worker sorts the patterns by source, whatever their order in the file.
- `sync-action-pins`, `sync-workflow-pins` and `sync-tool-versions` now move a pin on a prerelease, like `v2.1.7-beta`, to a newer prerelease.
- Fix the dependencies page, where the `(c)` label of an inline list rendered as a copyright sign.
- Fix the packaging page: setuptools discovery skips `docs` and `tests`, and fails on any other top-level directory, like `assets`.
- Fix `ci-status` advising a re-run for a job that no runner picked up, which can end in `startup_failure`: it now asks for a new run.
- Fix `lint-repo` asking to delete a draft release that an unfinished `release.yaml` run can still publish.
- Fix `repomatic init` saying the `repomatic-upgrade` skill is not installed when `~/.claude/skills` holds it.
- Fix the binaries, where `init` and each other command that reads a top-level file of the bundled data failed with `Data file not found`.
- Fix the release jobs that failed at configuration load when the commit they check out sets a `[tool.repomatic]` value that the running release rejects.
- Fix `sync-uv-lock` proposing the next dev version of a git-tracked dependency beside the `sync-dep-sources` pull request that adopts its release.
- Fix `sync-dep-sources` opening its pull request up to a day after the release, as it read a cached PyPI answer.
- Fix the `Held back by cooldown` table listing a newer commit of a git-tracked dependency as a withheld release.
- Document which part of a generated workflow a sync rewrites, the pins that no updater reads, and installs with no cooldown knob.
- Document that only an `include` entry keeps `[tool.lychee]` in sync outside awesome-list repositories.
- Document why the Workers lane builds each site in GitHub Actions, and what Workers Builds would change.
- Document the rerun that recovers a Docs deploy run before the token edit, and where the token form lists the Workers role.
- Document that a new Worker can take the name of a Pages project that still exists.
- Document the browser caching and the charset that a site loses on Workers, and the `_headers` rules that restore them.
- Document the order of the deletions that limits the downtime of a move to Workers, the credential that attaches the domain, and the new Web Analytics entry.

## [`9.0.0` (2026-12-22)](https://github.com/kdeldycke/repomatic/compare/v8.6.0...v9.0.0)

> [!NOTE]
> `9.0.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/9.0.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v9.0.0).

- **Breaking:** Replace the `cloudflare-pages` site target with `cloudflare-workers`, which deploys the built site to a Cloudflare Worker with static assets. Move each site by hand with the migration steps of the Cloudflare page.
- **Breaking:** Rename `repomatic cloudflare-pages` to `repomatic cloudflare-workers`, which adds `--deploy` and `--dry-run`, and drops `--apply`, `--check` and `--dump`.
- **Breaking:** Rename `site.cloudflare-project` to `site.cloudflare-worker`, and the `--project` option of `cloudflare-r2` and `cloudflare-workers` to `--worker`.
- **Breaking:** Remove `site.cloudflare-compatibility-date`, `site.cloudflare-placement`, the `cloudflare-config-drift` job and the `wrangler-toml` check of `lint-repo`.
- **Breaking:** The deploy token now needs the *Individual Workers Editor* role on the site's Worker, in place of *Cloudflare Pages → Edit*. Set the `CLOUDFLARE_ACCOUNT_ID` repository variable when that token cannot list its account.
- **Breaking:** Replace actionlint with [arbitre](https://github.com/jdx/arbitre) `3.1.0` in the `lint-github-actions` job and `repomatic run`, which drops `run actionlint` and its bundled config. Rename a `[tool.actionlint]` table to `[tool.arbitre]`, and set `profile = "correctness"` there to keep the checks of actionlint.
- **Breaking:** `format-shell` now formats Zsh files, and the `shfmt_files` metadata key lists them. A job that passes `shfmt_files` to ShellCheck must leave out the `zsh_files`.
- **Breaking:** Remove the `pr-body` command: `pr-sync --template` and `--template-file` render the same templates.
- **Breaking:** Remove `labels.extra-files`. Commit each file it downloaded under `extra-labels/` instead, where `sync-labels` applies the profile its `defaults.profile` names, else `default`.
- **Breaking:** Remove the `cache.*`, `gitignore.location`, `notification.max-unsubscribes` and `notification.months` keys. Set the cache with the `REPOMATIC_CACHE_DIR` and `REPOMATIC_CACHE_MAX_AGE` environment variables instead.
- **Breaking:** Remove ten `show-metadata` keys that no workflow reads: `active_autodoc`, `cloudflare_project`, `gitignore_exists`, `project_description`, `pyproject_files`, `released_version`, `runner_arch`, `uses_myst`, `workflow_files` and `yaml_files`.
- **Breaking:** Remove the `debug.yaml` workflow and `debug.sync`: `repomatic init` deletes an unmodified downstream copy. Drop a `workflows/debug.yaml` entry from `[tool.repomatic] exclude`, which `init` now rejects.
- **Breaking:** The bundled `ruff.toml` now holds only `preview = true`: Ruff's default rules apply, and `ruff check` fixes only with `--fix`, which `format-python` now passes. Add an exception, like `escape-sequence-in-docstring`, to your own `[tool.ruff]`, beside `preview = true`.
- **Breaking:** Remove the `ty` tool config: `repomatic init ty` and a `ty` entry in `[tool.repomatic] include` or `exclude` now fail. A `[tool.ty]` that `init ty` seeded can drop its `rules.unsound-return`, a rule ty leaves off by default.
- Add the `superseded-dependabot-updates` check to `lint-repo`, which warns while `dependabot.yml` asks for updates that `sync-action-pins` or `sync-uv-lock` already run.
- Add the `retired-tool-sections` check to `lint-repo`, which warns while `pyproject.toml` keeps the section of a tool repomatic dropped, like `[tool.actionlint]`.
- Remove the `superseded-local-excludes` check of `lint-repo`, which no repository trips any more.
- Remove the `stale-gh-pages-branch` check of `lint-repo`, and the `gh-pages` step of the `setup-guide` issue.
- Add two `lint-repo` checks on workflow `paths:` filters: `path-filter-matches` fails when no tracked file but the workflow itself matches, and `path-filter-case` warns on case mismatches.
- Add the `sync-blame-ignore-revs` command and job, which append the commit of each merged `format-*` pull request to `.git-blame-ignore-revs`.
- Add `[tool.repomatic] blame-ignore-revs.sync`, which turns off the `sync-blame-ignore-revs` job.
- Add the `blame-ignore-revs` check to `lint-repo`, which fails when an entry of `.git-blame-ignore-revs` is not the full SHA of a commit of the history.
- Add the `setup-uv-required-version` check to `lint-repo`, which fails when an `astral-sh/setup-uv` step pins a uv outside the `required-version` of `uv.toml` or `[tool.uv]`.
- Add the `test-matrix-pull-requests` check to `lint-repo`, which warns while a test matrix value follows a merged or closed pull request.
- Add the `build-docs` job to `docs.yaml`, which builds the Sphinx site of a pull request without deploying it.
- Add the `repomatic-blame-ignore` skill, which writes the first `.git-blame-ignore-revs` of a repository.
- Add `[tool.repomatic] site.path-prefix` and `cloudflare-workers --nest`, which serve a Cloudflare Workers site under a folder of its host through a route on its own Worker, its `_redirects` and `_headers` rules included.
- Raise the `wcmatch` floor to `10.1`, the first release with the `fnmatch.compile()` that the `path-filter-*` checks of `lint-repo` call.
- Raise the `extra-platforms` floor to `15.0`, the first release with the `machine_architecture()` that `repomatic run` reads to pick a tool binary.
- Raise the `packaging` floor to `22.0`, the first release that refuses a malformed version specifier instead of reading it as a legacy one.
- Update the tools that `repomatic run` pins, like ty to `1.4.0` and ShellCheck to `0.12.0`, and the uv of the bundled workflows to `0.13.12`.
- `cloudflare-workers --deploy` now warns when it cannot read the expiry of its API token.
- `repomatic init --delete-unmodified`, which the `sync-repomatic` job passes, now deletes a `dependabot.yml` that asks only for updates repomatic jobs run, unless `lint-repo.declined` keeps an ecosystem.
- `repomatic init` now writes a new `[tool.*]` section at the place `pyproject-fmt` sorts it to, instead of after the last table.
- `repomatic init` now seeds `[tool.ruff]`, `[tool.pytest]` and `[tool.coverage]` in the form `pyproject-fmt` writes, so `format-pyproject` leaves them unchanged.
- `repomatic init`, `lint-repo` and the VirusTotal scan drop the upgrade steps of `7.x` and `8.x`, like pruning the files those releases dropped: upgrade to `8.6.0` first.
- `repomatic init` no longer warns about local edits in a skill or agent copy when the new copy holds them, or when the two differ only by CRLF line endings.
- The Dependabot step of `setup-guide` now checks `dependabot.yml` for updates a repomatic job runs, in place of a version updates toggle that GitHub removed.
- Generated callers of `changelog.yaml` and `labels.yaml` now cap the cache access of the workflow they call with `cache-mode: read`.
- Jobs that use no cache, like the release jobs that hold a write scope, now set `cache-mode: none`, so GitHub gives them no cache token.
- The `compile-binaries` job now uploads its binaries without compression.
- The `fix-vulnerable-deps` job now reads Dependabot alerts with the `vulnerability-alerts: read` scope of the workflow token, in place of `security-events: read`.
- The `fix-vulnerable-deps` pull request now lists the advisories its upgrade leaves in a table of their own.
- `fix-vulnerable-deps` now upgrades within the cooldown first, bypasses it only where the cooldown holds back a fix, and keeps only the upgrades that fix an advisory.
- The `fix-typos` job now syncs its pull request before it fails on a typo it cannot fix, with the new `repomatic run --no-fail-on-findings` option.
- The `update-docs` job now runs in every Sphinx project, so it refreshes the self-updating blocks of a project without autodoc too.
- GitHub release notes now label the tag comparison `Full changes`, since that link shows the code diff and not the changelog.
- The octicon registry of `title-octicons` and the `sphinx-docs` agent now lists seven more pages, like `settings.md` for `sliders`, and gives `changelog.md` the `note` octicon in place of `diff`.
- The `title-octicons` check now reads the pages in the subfolders of `docs/` too, like the tutorials of a site.
- `repomatic run yamllint` with no argument now lints the YAML files that `.gitignore` keeps, instead of every YAML file below the current folder.
- `fix-long-lines` now carries the overflow of a comment line into the next line of its wrapped paragraph, as it does in a docstring.
- The release pull request of a first release now asks to review the root commit and its comparison with `main`.
- `lint-deps` now names the `lint-deps.allow` exemption in the remedy it prints for a floor inside the cooldown.
- The bundled `typos` config now accepts `arbitre` and `unparseable`, and no longer rewrites `Contents/MacOS`, the folder of the executable in a macOS app bundle.
- The bundled `lychee.toml` now excludes the `*.medium.com` blogs of Medium authors and publications, which answer a link checker with `403` like `medium.com`.
- The bundled awesome template's Chinese contribution guide now matches the English one on where the linter runs and on item order.
- The bundled `awesome-triage` skill now rejects a GitHub project whose README or recent commits announce its retirement or a successor.
- The bundled `brand-assets` skill now compares each re-exported PNG with its committed version pixel by pixel, and embeds each picture of a contact sheet as a `data:` URI.
- The bundled `file-bug-report` skill now opens each reply draft with one or two sentences ready to post, and keeps the evidence below them.
- The bundled `repomatic-changelog` skill gains an `archive` mode, which `repomatic-ship` runs on a major release to move the old major series to the changelog archive.
- The bundled `repomatic-changelog` and `repomatic-ship` skills now read the cycle from the freeze commit of a merged release whose tag does not exist yet.
- The bundled `repomatic-ship` and `repomatic-upgrade` skills now sync a checkout behind the remote before they read the cycle or the pin.
- The bundled `repomatic-deps` skill now builds the docs at the floors of the `docs` group, and reads the whole lockfile history when no release tag exists.
- The bundled `repomatic-ship` skill now chases an agent that stays idle after its own background task ends, and asks for reports of at most 3000 characters.
- The bundled `repomatic-ship` skill now scopes each design line of a sweep brief, and gives each docs build an output directory of its own.
- The bundled `repomatic-test-matrix` skill now marks a probe unstable on its `full-include` row, never with a partial `include` that rewrites every PR job.
- The bundled `repomatic-topics` skill now drops a topic whose GitHub page answers 404, reads the `private` flag, and works in a repository with no `[project]` table.
- The bundled `repomatic-upgrade` skill now opens each item of its closing lists with a checkbox: ticked under *Done*, open under *Left to do*.
- The bundled `repomatic-upgrade` skill now waits for the runs of the upgrade commit before it reads the automation pull requests.
- The bundled `repomatic-upgrade` skill now ports the job changes of upstream's `tests.yaml` between the two tags, which no sync carries.
- The bundled `repomatic-upgrade` skill now reads upstream from the tags of a sibling checkout, and proves a generator fix with its development CLI.
- The bundled `repomatic-upgrade` skill now checks that `init` repairs damaged entries in its throwaway copy before it trusts an empty diff.
- The bundled `repomatic-upgrade` skill now syncs every extra and dependency group before it runs ty, as the `lint-types` job does.
- The bundled `sphinx-docs` agent now sets `copybutton_line_continuation_character`, and matches a `> ` prompt only where no code block starts a line with `> `.
- The bundled `sphinx-docs` agent now lists `click_extra.config_docstring_heading`, which fails the build on a Markdown heading in a `{click:config}` option docstring.
- The bundled `sphinx-docs` agent now pins `COLUMNS` in a `{python:run}` block that renders a help screen, which otherwise takes the width of the build host.
- The bundled `sphinx-docs` agent now names `cloudflare-workers` for the `cloudflare` page, which a downstream links instead of carrying.
- The bundled `sphinx-docs` agent now adds `## Requirements` and `## Shell completion` to the install page where they apply, and a Downloads badge once Pepy lists the package.
- The bundled `sphinx-docs` agent now covers the edit link of a generated page, and the sidebar icons of the GitHub and Funding links.
- The bundled `sphinx-docs` agent now starts `manpages_url` with `/` under `dirhtml`, annotates the hooks of `conf.py`, and takes the colors of `404.html` from the project's logo.
- The bundled `sphinx-docs` agent now builds the docs into a new output directory each time, and type-checks with the docs group installed.
- Fix `repomatic init` listing a workflow twice in its report and upgrade record when the run writes that file twice.
- Fix `setup-guide` leaving the closed issue with the step marks of the last run that held it open.
- Fix `sync-mailmap` writing all aliases of a contributor on one line, of which git maps only the first: it now writes one line per alias.
- Fix `sync-workflow-pins` moving only the first package of an `npm install`, past the peer range that the next packages declare for it.
- Fix `ci-status --wait` ending on a network error, a proxy's `Bad Gateway` or three rate-limited polls: it now polls again, and waits out a rate limit first.
- Fix `ci-status` blocking on the jobs that a newer push cancelled, while GitHub's commit listing still names the commit under that push as the tip.
- Fix `ci-status` failing with `HTTP 404` on a workflow file that the checkout holds but GitHub does not: it now skips that workflow.
- Fix `repomatic audit` naming the wrong version for a Dependabot alert on a package locked at several versions, and listing an alert the lock already fixes.
- Fix commands reading an outdated `pyproject.toml` or `uv.lock` after a rewrite that kept its size and modification time.
- Fix the `prepare-release` job opening a second release pull request for the same version when its run checked out the base just before the merge.
- Fix `lint-repo` and `setup-guide` reading a rate-limited, failed or timed-out `REPOMATIC_PAT` probe as a missing permission or an unreachable repository: they now skip it.
- Fix the checks of an automated pull request never running after a refresh: the job now pushes its branch with the `GH_TOKEN` that opens the pull request.
- Fix `format-images`, `lint-zsh` and the docs jobs failing on a broken third-party apt source of the runner image: they now refresh only the Ubuntu archive.
- Fix a `|` in a report table cell, like in an issue title of `unsubscribe-threads`, splitting the row and dropping its last cells.
- Fix `create-release`, `sync-dev-release` and `sync-github-releases` failing on release notes longer than the 128 KiB that Linux allows in one argument.
- Fix the `undeclared-labels` check of `lint-repo` counting every profile of an `extra-labels/` file, of which `sync-labels` applies only one.
- Document how to run ty locally with every dependency group, which mypy comments to drop, and where a `# ty: ignore` goes inside brackets.

## [`8.6.0` (2026-12-03)](https://github.com/kdeldycke/repomatic/compare/v8.5.0...v8.6.0)

> [!NOTE]
> `8.6.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/8.6.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v8.6.0).

- **Breaking:** Replace mypy with ty `1.0.0` in the `lint-types` job, `repomatic run` and `repomatic init`, which drops `run mypy`, `init mypy` and the `mypy_params` metadata key. Rewrite each `# type: ignore[code]` as `# ty: ignore[rule]`: ty skips mypy codes.
- The `lint-types` job now turns each type error into an annotation on the line it names.
- Add `workflow.extend-paths`, which appends entries to the `paths:` filter of one workflow and, unlike a `workflow.paths` override, keeps its canonical list.
- Support SHA-256 Git repositories: `show-metadata` takes 64 zeros as no start commit, and `sync-action-pins` and the bundled skills read 64-character pins.
- `lint-repo` and `setup-guide` now ask a public repository to turn on Secret Protection and push protection.
- `lint-repo` now flags a job that calls a reusable workflow without its own `permissions:` block, not only under a top-level `permissions: {}`.
- `lint-repo` and `setup-guide` now recommend that a public awesome list restrict pull requests to collaborators, so outsiders suggest links through its `new-link` issue form.
- When GitHub refuses a pull request from `GITHUB_TOKEN`, the error and the `setup-guide` issue now name `REPOMATIC_PAT` and the repository setting that allows it.
- `lint-repo` and `setup-guide` now recommend turning off wikis, projects and discussions, and deleting each head branch once its pull request merges.
- `setup-guide` now asks, as a manual step, to turn off comments on individual commits and to turn on the auto-close of linked issues.
- The bundled awesome template drops its pull request template, which `repomatic init` deletes when unmodified, and its contribution guides ask for links through the `new-link` issue form.
- The bundled `awesome-triage` skill now fails a link suggested in a blank issue, and asks the maintainer to clear the queue of outside pull requests.
- Bump the `repomatic run` pins of `biome` to `2.6.9`, `nuitka` to `4.4`, `pyproject-fmt` to `2.31.2`, `ruff` to `0.17.6`, `wrangler` to `4.168.0` and `zizmor` to `1.33.1`.
- `repomatic run nuitka` runs Nuitka from a `uv run --with` layer again, and no longer installs it into the project virtualenv.
- `repomatic run nuitka` no longer writes `ccache.conf`, whose `compiler_check` setting the release workflow exports as `CCACHE_COMPILERCHECK`.
- The `sync-gitignore` job now also runs in a repository without a `.gitignore`, and opens a pull request that creates it.
- `fix-changelog` and `bump-version` now also run after a failed release run whose GitHub release was published, through the new `release_published` metadata key.
- The bundled `repomatic-upgrade` skill now recommends `workflow.extend-paths` for a `workflow.paths` copy that only adds entries to the canonical list.
- The bundled `repomatic-upgrade` skill now labels its proposals `Decide + Commit:` and `Implement + Commit:`: accepting one authorizes its local commit, never a push.
- The bundled `repomatic-upgrade` skill now leaves `--has-pat` off a local `lint-repo` run, and reads the PAT checks from the CI job log.
- The bundled `upstream-audit` skill now keeps a merged, fixed or declined item to its link, and adds prose only for what the thread lacks.
- The bundled `repomatic-ship` skill now also reads how the pinned `repomatic` calls each API the release breaks.
- The bundled `typos` template and its docs now say to start with `(?i)` a pattern that replaces an `extend-words` entry, so it matches every case.
- The bundled `sphinx-docs` agent now flags a `{click:run}` session working from a random temporary folder, which changes the page on every build.
- The bundled `sphinx-docs` agent now exempts a self-contained library from the split of guide and API pages, when each guide page documents the objects it explains.
- The bundled `sphinx-docs-sync` skill now says that `-D` cannot override a setting whose default is a set, like `myst_enable_extensions`.
- The bundled `sphinx-docs-sync` skill now builds in an isolated environment into a fresh output directory, and overrides through `-c` a setting `-D` cannot express.
- The bundled `file-bug-report` skill now writes a fact sheet where AI text is barred, links confirmations from other projects, and checks a regenerated environment report.
- The bundled `babysit-ci` skill now says that a filtered run listing, like `head_sha`, can stay empty for minutes after a push.
- Fix `[tool.uv] exclude-newer` keeping `1 week` when `minimum-release-age` sets another window, which made CI resolve `uv.lock` again: `repomatic init` now writes that window.
- Fix `gh` reads, `gh pr edit` and `gh pr create` failing on a GitHub `5xx` error such as `504`: they now retry.
- Fix an automation pull request that never opens once a run pushed its branch and then failed to create it.
- Fix `lint-deps` explaining a direct reference in a dependency group or `[build-system]` as a transitive dependency that nothing declares.
- Fix the changelog comparison links stuck on `main` after a project's first release: each release compares from the previous tag, the first lists its commits.
- Fix a GitHub release claiming PyPI availability after a failed upload: `fix-changelog` now syncs the newest release notes from the changelog. Set `github-releases.sync = false` to keep notes edited by hand.
- Fix `repomatic run` failing to install an npm tool like `wrangler` on one transient registry error: it now runs `npm audit signatures` up to three times.
- Fix `ci-status --wait` ending when a GitHub API call hits a TLS handshake timeout: it now polls again, as on a server error.
- Fix `ci-status --wait` ending on a failure of an earlier commit while the tip's own runs are still due: it now waits for them to settle.
- Fix `ci-status --wait` polling forever when no watched workflow runs on the tip, like a `--workflow` whose `paths:` filter skipped the push: after 30 minutes, the latest runs stand.
- Fix `ci-status` reading a run that GitHub could not start (`startup_failure`) as green: it is now a workflow-level failure that blocks the merge.
- Fix `ci-status` missing the runs of a fresh push while GitHub's filtered run listings lag behind it: it now also reads the unfiltered listing.
- Fix `sync-bumpversion` and `repomatic init bumpversion` writing the `0.0.0.dev0` placeholder as `current_version`: they now take the project's `[project] version`, and replace a placeholder an earlier release wrote.
- Fix bumps failing in a project without a `urls.Download` link: the bundled bump-my-version rule for that link now sets `ignore_missing_version`.
- Fix `fix-typos` failing on, or rewriting, a package name in the generated dependency graph: `repomatic run typos` now excludes the `dependency-graph.output` file.
- Fix the `update-dep-graph` job failing in a Python project without a `uv.lock`: `repomatic update-dep-graph` now skips such a project.
- Fix the `test-package-install` job of `tests.yaml` logging two `setup-uv` warnings: it sets `enable-cache: false` and `ignore-empty-workdir: true`. Edit an existing copy by hand: `repomatic init` keeps the job body.
- Fix uv copying every file it installs into the venv in the `compile-binaries` job of `_release-engine.yaml`, on a Windows x86 runner and in a `manylinux` container: the uv cache now sits beside the checkout.
- Fix `lint-deps` and the release PR banner awaiting a `sync-dep-sources` swap for a git `rev` or `tag` pin, which only a `branch` track gets.
- Fix `pr-sync` reporting `Base branch 'main' does not exist` on any failed fetch: it now shows git's error unless the branch is really missing.
- Fix `pr-sync` losing the labels of a pull request when GitHub refuses its assignee, like `github-actions[bot]`.
- Fix thin callers aborting at startup on a new repository, whose default token is read-only: each caller job now grants its reusable workflow's scopes.
- Fix the setup guide and the other issues CI opens failing on a new repository, whose labels do not exist yet: labels and assignees are now added after creation.
- Fix `repomatic init` wrapping its first-push next step over two lines: it now prints on one line, like the other steps.
- Fix the first label sync of a new repository failing on GitHub's default `invalid` and `wontfix` labels: only `wontfix` becomes `🚫 wont do/fix`.
- Fix the file lists of `run` and `show-metadata` taking in the files of a virtualenv when the repository has no `.gitignore` yet.
- Fix `lint-repo` reporting a default `.gitignore` rule that `gitignore.extra-content` keeps behind a `**/` prefix, which matches the same paths at any depth.
- Fix `repomatic init` crashing on a local comment with a `tomlrt` older than `2.2.10`, which is now the floor.
- Fix the bundled `repomatic-upgrade` skill writing `workflow.ignore-paths` and `workflow.extra-paths` as TOML tables: both are lists under `[tool.repomatic]`.
- Keep `run` downloading the tool binaries of the machine under `extra-platforms` `15.0.0`, not of an emulated Python.
- Document how to start a project from an empty repository, with a minimal `pyproject.toml`.

## [`8.5.0` (2026-11-27)](https://github.com/kdeldycke/repomatic/compare/v8.4.0...v8.5.0)

> [!NOTE]
> `8.5.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/8.5.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v8.5.0).

- **Breaking:** Remove `autopep8` from `repomatic run`: `repomatic run autopep8` now fails, and `sync-tool-versions` stops bumping it. Run `repomatic fix-long-lines` in its place.
- Add `fix-long-lines`, which wraps the comment and docstring lines that Ruff's `E501` or `W505` reports, and run it in the `format-python` job in place of `autopep8`.
- `lint-repo.declined` now also declines a default rule left out of `gitignore.extra-content`, as `gitignore.extra-content."{rule}"`: `lint-repo` reports the reason instead of a warning.
- The bundled `repomatic-upgrade` skill now moves the pin by hand with `init --no-cooldown`, for a release still inside the cooldown.
- The bundled `brand-assets` skill now warns that `qlmanage` can render a stale thumbnail of a rewritten SVG.
- The bundled skills and agents drop the rules that a check enforces, the repeated rules and the incident stories, and fix their stale claims.
- The bundled `lychee.toml` now excludes crates.io crate pages and `www.gnu.org`, which answer a link checker with `404` and `429`.
- The bundled `pytest.toml` now sets `faulthandler_timeout` to 5 minutes, so a hung test prints the traceback of every thread. `lint-repo` warns on a seeded `[tool.pytest]` that lacks the key: add it, or decline it.
- The octicon registry now gives the `repo` icon to a `man.md` page, as one family with `man-page.md`. `lint-repo` warns on a `man.md` title that keeps the `book` icon.
- The release freeze now pins the versioned CLI examples of every docs page beside `install.md`, `{package} == X.Y.Z` included, and skips the changelog pages.
- The bundled `sphinx-docs` agent now sets the copy button to a prompt pattern, which also leaves the output of a `{click:run}` block out of the copy.
- The bundled `sphinx-docs` agent now puts the class tree of a module on its API page, above its members, and says how to move a site to one API page per module.
- Bump the `repomatic run` pins of `gh` to `2.105.0`, `npm` to `12.2.3`, `pyproject-fmt` to `2.31.1` and `wrangler` to `4.165.0`.
- Fix `ci-status` and the `workflow-dispatch` and `thin-caller-triggers` checks of `lint-repo` ignoring an `on:` key that is a list or a single event.
- Fix `ci-status` failing, and `ci-status --wait` ending, when GitHub cannot serve the run of one workflow: it now warns about it and reads the others.
- Fix `ci-status` reporting a blocking workflow-level failure when GitHub cancels an allowed-failure probe, like one no runner picked up: it now warns about the probe.
- Fix the binaries page that `sync-binaries` creates failing the `title-octicons` check of `lint-repo`: its title now carries the `desktop-download` octicon. Add the icon to an existing page by hand.
- Fix the cooldown comment of every workflow, which said a synced copy keeps its window by hand: `repomatic init` writes it from `minimum-release-age`.
- Fix the `deploy-docs` job of `docs.yaml` failing when `deploy-pages` looks up the Pages artifact before GitHub lists it: it now retries twice.
- Fix the `pat-permissions` check of `lint-repo` failing, and the setup guide never closing, on a private repository whose `REPOMATIC_PAT` holds Workflows: neither probes that permission.
- Fix the `release-path` check of `lint-repo` listing release steps for a project with `[tool.uv] package = false`, which never releases: the check now skips it.
- Fix `repomatic run --verify` reporting import-sorting drift in a Python file whose copy lacked the `__init__.py` of a parent folder.
- Fix the `sample-metrics` charts after an SVG optimizer like SVGO rewrites them: curves no longer fill black, and the caption follows the dark theme.
- Fix `sync-workflow-pins` stepping the uv pin back below the uv `required-version` of the project, which fails every job that installs it.
- Fix `sync-workflow-pins` bumping a `uv run --with` or `uv pip install` pin to a release whose `requires-python` leaves out the oldest Python of the project.
- Fix the `test-package-install` job of `tests.yaml` installing the newest `pipx` and its dependencies: it installs `pipx` under the cooldown, at a pin that `sync-workflow-pins` bumps. Edit an existing copy by hand: `repomatic init` keeps the job body.

## [`8.4.0` (2026-11-24)](https://github.com/kdeldycke/repomatic/compare/v8.3.1...v8.4.0)

> [!NOTE]
> `8.4.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/8.4.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v8.4.0).

- **Breaking:** Stop deploying the `publish-pypi` composite action to downstream repositories, whose `release.yaml` calls the upstream copy. `repomatic init` deletes an unmodified copy, and fails on an `exclude` or `include` entry naming `publish-pypi-action` until the entry is dropped.
- The `broken-links` issue now warns that its Sphinx linkcheck section lists each URL at its first location only.
- The `workflow-permissions` check of `lint-repo` now warns about a job that checks out the repository with no `contents` scope, which a private repository refuses.
- The `repomatic-upgrade` and `babysit-ci` skills now recognize the `repomatic init` failure on an `exclude` or `include` entry naming a dropped component.
- Fix a release or version-bump push cancelling the `autofix.yaml` and `lint.yaml` runs of the commit before it, which then got no result from either workflow.
- Fix the reusable workflows on a private repository: each job that checks out the code now holds `contents: read`, without which GitHub answers `Repository not found`.
- Fix the ruleset checks of `lint-repo` on a private repository whose plan has no rulesets: `branch-ruleset-on-default` now warns, `classic-branch-protection` skips and `tag-protection-rules` passes.
- Fix the setup guide never closing on a private repository: it leaves out fork pull request approval, and branch rulesets on a plan without them.
- Fix the `broken-links` issue listing every github.com `/blob/` link as broken in CI: lychee now checks them on raw.githubusercontent.com, signed with `GITHUB_TOKEN`.
- Fix `repomatic broken-links` passing lychee the files its `exclude_path` excludes, which each logged `No files found for this input source`.

## [`8.3.1` (2026-11-21)](https://github.com/kdeldycke/repomatic/compare/v8.3.0...v8.3.1)

> [!NOTE]
> `8.3.1` is available on [🐍 PyPI](https://pypi.org/project/repomatic/8.3.1/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v8.3.1).

- Add the `gitignore-default-rules` check to `lint-repo`, which warns when `gitignore.extra-content` leaves out a rule of its default value.
- The `sync-repomatic` pull request now shows the release notes under its upgraded release table, and the `repomatic init` output under its upgrade review.
- The `sync-repomatic` pull request now omits its breaking changes section when no release it crosses has a `**Breaking:**` or `**Deprecated:**` entry.
- The octicon registry of the `title-octicons` check and of the bundled `sphinx-docs` agent now gives the `bug` icon to a `bug-report.md` page.
- The bundled `babysit-ci`, `repomatic-changelog` and `repomatic-ship` skills now keep a warning about one release asset, like a missing binary, out of the changelog.
- The bundled `file-bug-report` skill now names a third party's account by its role, not its address, in a vendor's support email too.
- The bundled `repomatic-changelog` and `repomatic-ship` skills now stop when nothing since the last tag is left to ship, and `repomatic-ship` fetches the tags first.
- The bundled `repomatic-ship` skill and `sphinx-docs` agent now build the docs with the configured `sphinx.builder`, and the skill refreshes a stale `<!-- matrix -->` block.
- The bundled `repomatic-ship` skill now checks a moved name for a warning at its old address, and a released named tuple for an inserted field.
- The bundled `sphinx-docs` agent and `sphinx-docs-sync` skill now keep a MyST extension only when the docs use it, in generated text too.
- The bundled `sphinx-docs` agent now recommends the `docutils` heading slug preset of myst-parser `5.2`, in place of the `make_id` import path.
- Bump the `repomatic run` pins of Biome to `2.6.7`, gh to `2.104.0`, Ruff to `0.17.5`, typos to `1.52.2` and Wrangler to `4.162.0`.
- Fix `ci-status` reporting a job as still running when GitHub left its status at `in_progress` after the job concluded.
- Fix `ci-status --wait` hanging on a stalled `gh` call: each `gh` call now stops after five minutes, or thirty for a release asset transfer.
- Fix `ci-status --wait` ending on an HTTP/2 stream the server cancelled, like `stream error: stream ID 5; CANCEL; received from peer`: it now polls again.
- Fix a job that opens or refreshes a pull request failing on GitHub's `Something went wrong while executing your query` error, which it now retries twice.
- Fix `show-metadata` warning about a `test-matrix.exclude` entry that only the narrower pull request matrix drops.
- Fix `sync-workflow-pins` skipping a PyPI pin that follows another quoted argument on its line, like `--with 'apricot==1.0' --from 'papaya==1.2'`.
- Fix the purge of old cache entries failing with `FileNotFoundError` when a concurrent `repomatic` command renames a cache file.

## [`8.3.0` (2026-11-17)](https://github.com/kdeldycke/repomatic/compare/v8.2.0...v8.3.0)

> [!NOTE]
> `8.3.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/8.3.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v8.3.0).

- Add the `gitleaks-default-rules` check to `lint-repo`, which warns when `[tool.gitleaks]` leaves gitleaks with no rule to scan with.
- Add the `issue` command, which opens, updates or closes one issue from a title and a body file, for a job outside repomatic.
- A `repomatic init` that moves the upstream pin now records its run in `.git/repomatic/upgrade.json`, which the `repomatic-upgrade` skill reads.
- `repomatic init` no longer prints its commit-and-push step after a pin move, and prints its first-push step only on a first adoption.
- The `sync-repomatic` pull request now asks to run `/repomatic-upgrade` once it is merged and pulled.
- `docs.yaml` now runs on a push that touches only a Markdown file at the root of `.github/`, like the contribution guide of an awesome list.
- The awesome-template contribution guide now asks to replace a `40x` link only when a browser gets the error too, and to open a capture before linking it.
- `sync-uv-lock` and `sync-tool-versions` now hold back a release with a file that carries no provenance, after a release attested on every file.
- The `Provenance` column of `sync-uv-lock` and `sync-tool-versions` now flags a release where only some files carry provenance, and a trusted publisher whose workflow changed.
- The octicon registry of the `title-octicons` check and of the bundled `sphinx-docs` agent now gives the `inbox` icon to a `formats.md` page.
- The bundled `babysit-ci` skill now names a required job that no runner picked up, or that ran past its timeout, as a failure to re-run.
- The bundled `file-bug-report` skill now checks the code at the tip of `main` for a fix, and matches the depth of the reports its maintainer accepted.
- The bundled `file-bug-report` skill now names the posting order of two drafts that link each other, and diffs a posted body against its draft.
- The bundled `probe-workflow` skill now tries a local VM before a probe, and runs one on the runner label of the job it stands in for.
- The bundled `repomatic-ship` skill now reads the warnings of the cycle's merged automation pull requests, for an edit their job left to a human.
- The bundled `repomatic-ship` skill now resolves the last published release under the cooldown, like every other install.
- The bundled `repomatic-upgrade` skill now commits the upgrade, then its own changes, and pushes nothing.
- The bundled `typos` template now says that the sync drops a reason written beside `extend-words` or `extend-identifiers`, and where to keep it instead.
- The bundled `upstream-audit` skill now keeps a closed issue under "Open upstream" until a release ships its fix.
- Bump the `repomatic run` pins of Biome to `2.6.6`, npm to `12.2.2`, Nuitka to `4.3.5`, pyproject-fmt to `2.30.6`, Ruff to `0.17.4` and Wrangler to `4.158.0`.
- Fix `repomatic apply-labels`, which failed the labels job on a pull request from a fork instead of skipping the labels with a warning.
- Fix `repomatic ci-status`, which reported a required job that no runner picked up as a workflow-level error, and one past its timeout as a superseded run.
- Fix `repomatic ci-status`, which failed with an HTTP `404` on the branch of a pull request from a fork.
- Fix `repomatic init`, which rewrote or deleted managed files while the cooldown held its pin, and named a pin it never wrote.
- Fix `repomatic sync-uv-lock`, which gave a held-back release capped by another held-back package an `Eligible` date already past.
- Fix the bundled `babysit-ci` skill, which cancelled the runs on the first failure while it also said to keep them alive until a fix.

## [`8.2.0` (2026-11-12)](https://github.com/kdeldycke/repomatic/compare/v8.1.0...v8.2.0)

> [!NOTE]
> `8.2.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/8.2.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v8.2.0).

- Add the `lint-shell` job to `lint.yaml`, and make a bare `repomatic run shellcheck` lint the shell scripts that `format-shell` formats.
- Add the `title-octicons` check to `lint-repo`, which warns when a docs page title strays from the octicon registry of the `sphinx-docs` agent.
- `lint-changelog` now warns about an entry the newest released section gained after its release tag, which a rebase across a release files there.
- `repomatic run` now warns when mdformat or shfmt targets a file outside the working directory, which the config it writes there does not reach.
- Add the `shfmt_changed` metadata key, which says whether the commit range touches a file of `shfmt_files`.
- `repomatic init` now warns when it overwrites local edits in a skill or agent copy.
- A `repomatic init` that moves the upstream pin now names each tool pin of the new release still inside the cooldown, like `lint-repo` does.
- `update-docs` now refreshes a page whose only self-updating block is a click-extra `<!-- envelope -->` region.
- The default `gitignore.extra-content` now keeps the `scripts/` folder of an agent skill, which the virtualenv template's `[Ss]cripts` rule ignored.
- The bundled `babysit-ci` skill, `sphinx-docs` agent and `pytest` template now say that pytest `9.2.0` with pytest-xdist `3.8.0` ignores `xdist_group`, and the first two how to lock the shared resource.
- The bundled `benchmark-update` skill now drops an excluded project from the metrics subjects and store, and follows a transferred one in both.
- The bundled `benchmark-update` skill now marks incomplete support 🪫 in place of 🟡, and leaves a cell blank in place of `N/A`.
- The bundled `file-bug-report` skill now covers a reply on an existing issue, and paces its `gh search` calls under the search API rate limit.
- The bundled `repomatic-upgrade` skill now passes `lint-repo` the `--has-*` flag of each secret the repository holds, which a local run cannot read.
- The bundled `repomatic-upgrade` skill no longer ports the local edits of a synced copy that upstream `main` already holds.
- The bundled `repomatic-upgrade` skill now reads the annotations of a cancelled CI job, where GitHub names a runner image it is retiring.
- The bundled `repomatic-upgrade` skill now reports a `repomatic run` tool pinned inside the cooldown as a breaking row.
- The bundled `repomatic-deps` skill now takes `modernize --no-bump`, which adopts only what the declared floors provide, and the `repomatic-ship` skill runs it in its code pass.
- The bundled `repomatic-deps` skill now checks each `{todo}` naming an upgraded package against its new floor, and ranks a removal candidate by the packages it frees.
- The bundled `repomatic-deps` skill now passes `--exclude-newer-package` to a floor test install when `[tool.uv]` exempts a release still inside the cooldown.
- The bundled `repomatic-ship` skill now takes `--deep`, which refactors the whole repository before the reconciliation sweep.
- The bundled `repomatic-ship` skill now says which installs a cooldown-blocked fresh resolution also breaks: those exempting the release itself, like a downstream `repomatic` pin.
- The bundled `repomatic-ship` skill now also fixes an in-cycle defect that a cycle test states, and requires a regression test that CI runs.
- The bundled `repomatic-ship` skill now resolves the last published release fresh, and reports a crash there for the maintainer to yank or patch.
- The bundled `repomatic-ship` skill now reports a `{todo}` that schedules its work for the version the release cuts.
- The bundled `repomatic-ship` skill now checks that each `{click:run}` block renders output, since an empty render exits 0 and passes the error scan.
- The bundled `brand-assets` skill now covers a mark that exists only as a raster illustration, and reads its alpha channel before calling a background opaque.
- The bundled `sphinx-docs` agent now lists `click_extra.todo_unrendered` among its strictness flags.
- The bundled `sphinx-docs` agent now covers hiding the readme banner on the docs front page.
- The bundled `sphinx-docs` agent now covers `copybutton_exclude`, `sitemap_excludes` per builder, sidebar icon selectors under `dirhtml`, and the doctree and `viewcode` hooks click-extra `10.2.0` registers.
- The bundled `sphinx-docs` agent now keeps the `linkcheck_ignore` entry of a host that timed out until several runs pass, and the default `^!` of `linkcheck_anchors_ignore`.
- The bundled `sphinx-docs` agent now puts each link exclude in the list of the checker that meets the link: lychee reads the doc files, Sphinx linkcheck the built pages.
- The bundled `sphinx-docs` agent now registers icons for `agents.md`, `design.md`, `performance.md` and nine click-extra pages, and gives the `history`, `operation-contracts`, `parameters`, `todolist` and `types` pages new icons.
- The bundled `sphinx-docs` agent now lists click-extra's marker regions and text-only docs tests, and links the upstream `dependencies`, `nuitka` and `commit-messages` pages.
- The bundled `sphinx-docs` agent now enables a MyST extension only once the docs use its syntax, and no longer recommends `ogp_image_alt` or a `myst.domains` suppression.
- The bundled `sphinx-docs` agent now keys its icon registry by octicon, with one row per icon listing the pages that take it.
- The bundled `sphinx-docs` agent now takes each octicon name from the icon set of the locked sphinx-design version.
- The bundled `sphinx-docs` agent now leaves its icon uniqueness rules to the `title-octicons` check of `lint-repo`.
- The bundled `sphinx-docs` agent now warns against a `conf.py` helper named after a config value, like `today`.
- The bundled `sphinx-docs-sync` skill now tests the removal of a setting with `sphinx-build -D`, without an edit to a shared `conf.py`.
- The bundled `github-housekeeping` skill now gives a branch-sync PR the milestone of the PRs it carries, in place of its live milestone.
- Raise the `click-extra` floor to `10.0`, which drops the `boltons` and `deepmerge` dependencies, and the `extra-platforms` floor to the `14.0` it requires.
- Bump the `repomatic run` pins of Biome to `2.6.4`, bump-my-version to `1.8.1`, gh to `2.103.3`, mypy to `2.4.1`, Nuitka to `4.3.4`, Ruff to `0.17.3`, typos to `1.52.0`, Wrangler to `4.157.0` and zizmor to `1.32.0`.
- Download a pinned binary of a GitHub release through the REST API when a token is set, and keep the token off the redirect to the asset host.
- Fix `lint-deps --fatal` and the release PR verdict passing a floor below the locked release when every release it admits is inside the cooldown.
- Fix a CI job leaving a duplicate of its issue, like `Broken links`, open when GitHub's search index misses that duplicate.
- Fix a re-run of the `docs.yaml` GitHub Pages deploy failing on the `github-pages` artifact its first attempt left in the run.
- Fix `lint-repo` warning about a young `nuitka` pin in a repository that compiles no binary, where nothing installs it.
- Fix `sync-runner-images` never retiring an image that only a repository's own matrix names: it moves a `[tool.repomatic.test-matrix]` entry and reports a workflow one.
- Fix a Sigstore server error failing the `build-package` job: it now tries the PEP 740 signing three times, a minute apart.
- Fix `prune-caches` failing the build job of a container that ships no `gh`, like the `manylinux` one, when the pinned `gh` cannot be downloaded.
- Fix `ci-status --wait` ending on one GitHub `5xx` or rate limit: it skips that poll, and ends after three failed polls in a row.
- Fix `ci-status` warning about a matrix job whose `if:` skipped it, like a release stage on an ordinary push: it now prints a notice.
- Fix `ci-status --failed-logs` keeping the terminal hyperlinks and other escape sequences that are not colors in the logs it writes.
- Fix the `docs/binaries.md` page `sync-binaries` creates claiming every push compiles all binaries, where a push builds the `nuitka.dev-targets` canary alone. An existing page keeps its prose: edit it by hand.
- Fix the `build-finished` hook of the docs and of the bundled `sphinx-docs` agent deleting `.buildinfo` locally, which hid html-only setting changes from incremental builds.
- Fix the bundled `sphinx-docs` agent advising against asserting `result.exit_code` in `{click:run}` blocks.
- Fix the bundled `sphinx-docs` agent naming click-extra modules and helpers that its `10.0` release renamed or removed, like `sphinx/click.py` and `_run_mirror`.
- Fix the bundled `sphinx-docs` agent claiming a `:mirror:` block cannot import a module beside its page, and that the subagents page runs `{click:run}`.
- Fix the bundled `sphinx-docs` agent and `repomatic-ship` skill treating a downstream install page as carrying versioned download URLs, which only repomatic's freeze pins.
- Fix the bundled `brand-assets` skill naming the social banner after its style, where its own `docs/conf.py` wiring reads `banner-social`.
- Regrade the benchmark with ✅, 🪫 and ❌ marks, each linked to its evidence, in place of plain `✓` and `~`.
- Move `cruft`, which has had no commit since December 2024, from the benchmark tables to its excluded projects.
- Add a support envelope section to the install page, which lists the Python versions `repomatic` no longer supports.
- Document the `.staging/` folder of the claude.ai skill sync, which a symlinked user skills directory also needs in `.gitignore`.
- Document the `typos` trap of a bracket glob like `[Ss]cripts`, which reports `cripts` as a typo.
- Render each bundled subagent on a docs page of its own, where the `sphinx-docs` icon registry shows its icons.
- Fix the `show-metadata` sample of the test matrix page, which rendered no output.

## [`8.1.0` (2026-11-03)](https://github.com/kdeldycke/repomatic/compare/v8.0.0...v8.1.0)

> [!NOTE]
> `8.1.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/8.1.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v8.1.0).

- **Breaking:** Retire the `repomatic-audit` skill, folded into `repomatic-upgrade` as its second pass. `repomatic init` deletes an unmodified copy, and fails on an `exclude` or `include` entry naming `skills/repomatic-audit` until the entry is dropped.
- **Breaking:** Generated workflows and the bundled agents and skills now name `AGENTS.md` as the instructions file in place of `claude.md`. Rename a downstream `claude.md` to match.
- Add the `instructions-file-name` check to `lint-repo`: it warns about a root `claude.md`, or an `agents.md` in another case, in place of `AGENTS.md`.
- Add the `sphinx.fail-on-warning` setting, which makes the Sphinx build of `docs.yaml` fail on any warning.
- The Sphinx build of `docs.yaml` now reads in parallel with `--jobs auto`. Under `sphinx.fail-on-warning`, an extension that does not declare itself safe for a parallel read fails the build.
- Add the `source = "sdist"` matrix key: its cell runs the suite from the unpacked sdist, outside a git checkout, on the newest dependencies. A downstream `tests.yaml` needs the steps that read `matrix.source`.
- `lint-deps` now warns about a dependency extra that `uv.lock` resolves to no package, like `coverage[toml]` since coverage `7.17.0`.
- `lint-deps` now warns about a `lint-deps.allow` entry that matches no finding, and gives the normalized spelling when that would match.
- The bundled `repomatic-upgrade` skill now compares the test matrix at both pins, dispatches `release.yaml` to self-test every binary, and counts each old finding of a new gating job.
- The bundled `repomatic-upgrade` skill now ends with two numbered lists: the applied rows, and the remaining actions, each labelled `Decide:`, `Implement:`, `Commit:`, `Push:` or `Report:`.
- The bundled `awesome-template` contributing guide and `awesome-triage` skill now reject a link to a temporary, development or preproduction address, like a `pages.dev` default domain.
- The bundled `grunt-qa` agent and the `babysit-ci`, `repomatic-changelog` and `repomatic-deps` skills now run `repomatic` at the version the workflows pin, like `repomatic-ship`.
- The bundled `repomatic-ship` skill now waits out a long CI cycle with a background `ci-status --wait`, and reads the newest `schedule` or `workflow_dispatch` build of `release.yaml`.
- In a repository `repomatic` depends on, like click-extra, the bundled `repomatic-ship` skill now checks that the pinned `repomatic` imports against the release tree.
- The bundled `babysit-ci` skill now passes `ci-status --wait` one `--workflow` per workflow a push started, when an older red run would end the wait at once.
- The bundled `babysit-ci` skill now leaves for the next release a `📦 Package install` red that only a release can heal, and watches the other jobs past it.
- Bump Nuitka from `4.3.1` to `4.3.3`, which guards the `--main-entry-point` launcher itself, and drop the plugin `repomatic run nuitka` loaded for it.
- Bump the `repomatic run` pins of Biome to `2.6.3`, bump-my-version to `1.6.7`, gh to `2.103.2`, labelmaker to `0.6.5`, Ruff to `0.17.2` and Wrangler to `4.152.0`.
- The default cache directory follows an absolute `XDG_CACHE_HOME` on macOS too, and ignores a relative one on Linux.
- Fix 18 commands, like `changelog`, `lint-changelog` and `prepare-release`, failing with `ModuleNotFoundError` under click-extra `10.0.0`, which moved `click_extra.blocks`, and the bundled `sphinx-docs` agent naming that module.
- Fix `lint-repo` asking to remove a `lint-repo.declined` entry that names a list, where the entry needs the key of the missing member.
- Fix `lint-repo` and `init` passing a workflow step that calls `show-metadata --format`, which `8.0.0` renamed to `--output-format`.
- Fix `lint-repo` passing a `[tool.lychee] exclude` entry that the bundled template dropped, like the star-history.com pattern `8.0.0` removed.
- Fix `lint-deps` blocking a release on a dependency group floor inside the cooldown, which never ships, and naming every such floor a project dependency.
- Fix `ci-status --wait --timeout` sleeping up to one `--interval` past its deadline.
- Fix `ci-status` reading a run GitHub has yet to give a job as `green`: it now reads `not started`, and `--wait` waits for it.
- Fix `ci-status --wait --until-change` returning at once, on every re-armed watch, on a failed required job it already reported.
- Fix `pr-sync` failing its job when a concurrent run pushed the same branch first: it keeps a push built on its base or a newer one, and pushes again over an older one.
- Fix `update-dep-graph` labelling the edge of a main dependency with the floor that a dependency group or an extra declares for the same package.
- Fix `repomatic run ruff` with the bundled config targeting ruff's default Python, whose safe `UP` fixes broke a project with an older `requires-python` floor.
- Fix PyPI lookups that read a released package as missing when the CDN served a cut-off body: every request now asks for gzip.
- Fix the Windows binary builds failing on `UnicodeEncodeError` when `prune-caches` prints its table to the cp1252 console.
- Fix the bundled `babysit-ci` skill running ruff over folders only this repository has, sending a downstream checksum mismatch to `update-checksums`, and starting the local tests with a `&` that ignores `SIGINT`.
- Document three tool traps: the `**/` prefix a `[tool.biome]` `files.includes` pattern needs, silencing half a hyphenated `typos` word, and the `.gitignore` entries a symlinked user skills directory needs.
- Document that cloud sessions skip the plugin `repomatic init plugin` declares, but load the skills and agents committed to the repository.
- Fix two docs samples: the `lint.yaml` thin caller now has its `workflow_dispatch` trigger and secrets, and `gitignore.extra-content` its `.wrangler/` entry.

## [`8.0.0` (2026-10-29)](https://github.com/kdeldycke/repomatic/compare/v7.18.0...v8.0.0)

> [!NOTE]
> `8.0.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/8.0.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v8.0.0).

- **Breaking:** Drop Python 3.10, past its end of life: repomatic needs Python 3.11, and the default test matrix starts at 3.11 on every runner.
- **Breaking:** Remove the `metadata` alias of `show-metadata` and the hidden `workflow lint` command, as their deprecation warnings announced. `lint-repo` and `init` flag a workflow step that still calls `metadata`.
- **Breaking:** Remove `lint-workflows`: `lint-repo` runs its checks as `workflow-dispatch`, `thin-caller-pins`, `thin-caller-triggers` and `thin-caller-secrets`.
- **Breaking:** Remove `git-commit-push`, which no bundled workflow calls since `7.14.0`.
- **Breaking:** Rename `show-metadata --format` to `--output-format`, like every other command. A workflow step passing `--format` needs the new name.
- **Breaking:** `changelog` now writes in place at `changelog.location`, and its `--source` option becomes `--changelog`. Pass `-` to print instead.
- **Breaking:** Remove `sync-binaries --backfill-records`, the `show-metadata --force` and `--replace` aliases, and the `GHA_PR_*` environment variables.
- **Breaking:** `pr-body` and `pr-sync` read the diff table and the upgrade report only from `REPOMATIC_DIFF_TABLE_FILE` and `REPOMATIC_UPGRADE_REPORT_FILE`.
- **Breaking:** Remove the `[tool.repomatic.flavor]` table and the `metrics.skip` and `cache.github-release-ttl` keys. A config that sets them gets an unknown-key warning.
- **Breaking:** Remove the `new_commits`, `release_commits`, `release_notes`, `release_notes_with_admonition`, `minor_bump_allowed`, `major_bump_allowed`, `skip_binary_build` and `nuitka_extras` keys of `show-metadata`, which no workflow reads.
- **Breaking:** Replace the `unsubscribe-phase1` and `unsubscribe-phase2` templates with one `unsubscribe-report` template.
- **Breaking:** `lint-repo` drops the `pat-stale-statuses-permission` check, so it no longer posts a commit status on each run.
- **Breaking:** `init` no longer deletes the files of assets removed before `7.0.0`. A repository upgrading from `6.x` deletes them by hand.
- **Breaking:** `scan-virustotal` and `sync-binaries` refuse a scan history kept only in the pre-`7.13.0` JSON file, and no longer migrate old binaries page markers.
- **Breaking:** `cloudflare-r2 --offload` writes its report through the new `--output` option instead of `$GITHUB_STEP_SUMMARY`, and needs a project name like the other modes.
- **Breaking:** Remove the `close-stale-bump-pr` command and the `pr-body --pr-ref` option. `bump-version` and `squashed-release` do their work.
- **Breaking:** `broken-links` now runs lychee itself and drops `--lychee-exit-code` and `--body-file`. Pass `--no-lychee` to skip the crawl.
- **Breaking:** `show-metadata` replaces `site_cloudflare_project` with `cloudflare_project`, which falls back to the repository name.
- **Breaking:** The `github-json` format of `show-metadata` now writes a list of objects, like `build_targets`, as a JSON array. Drop the `fromJSON` that decoded it.
- **Breaking:** The `_release-engine.yaml` reusable workflow takes the metadata of the build lane as a required `metadata` input, and loses its `🧬 Project metadata` job.
- **Breaking:** `labels.yaml` merges its `sponsor-label` job into `apply-labels`. A required check that names the old job needs the new name.
- **Breaking:** Rename the `detect-squash-merge` job of `_release-build.yaml` to `squashed-release`, and title its issue `🚨 Squashed release`.
- **Breaking:** `repomatic run pyproject-fmt` now exits 0 after a rewrite it verified, instead of 1.
- **Breaking:** The bundled `zizmor.yaml` now requires hash pins for third-party actions.
- **Breaking:** The bundled `labels.toml` no longer renames the `🎁 feature request` label, and `lychee.toml` no longer skips star-history.com links.
- **Breaking:** The bundled `uv.toml` floors uv at `0.12.22`, the first release writing the committed `uv.lock` format. Move a `setup-uv` pin below it before syncing.
- Drop the `boltons` dependency: the test matrix model, `sync-mailmap` and the Cloudflare Pages drift check use the standard library instead.
- Drop the `arrow` dependency: relative times like `in 4 days` and the `unsubscribe` month cutoff are computed in-house, with the same wording.
- Drop the `pyelftools` dependency: `verify-binary` reads ELF headers with its own parser, as it already did for Mach-O and PE.
- Drop the `vt-py` dependency and the `aiohttp` stack beneath it: `scan-virustotal` calls the VirusTotal REST API through the standard library.
- Enable the `D205`, `D209`, `E501`, `PLC0415`, `RUF100`, `RUF102`, `RUF103`, `RUF104` and `TC` ruff rules in the bundled `ruff.toml`.
- The bundled `pytest.toml` schedules with `--dist=loadgroup`, so an `xdist_group` marker keeps its tests on one worker, and sets `strict_config` and `strict_markers`.
- The bundled `pytest.toml` runs one xdist worker per logical CPU with `--numprocesses=logical`: `auto` counted physical cores and halved the workers on the x86 runners.
- Add `prune-caches`, which deletes the GitHub Actions caches a newer save superseded. The `compile-binaries`, `sync-deps` and `sync-tool-versions` jobs run it after their restore, and gain the `actions: write` scope.
- Add the `tool_versions` key to `show-metadata`, the pinned version of every `repomatic run` tool. Each tool cache is now keyed on it, so a cache rotates with the pin instead of with every registry edit.
- Raise the `click-extra` floor to `9.5`, which keeps the lazy command modules unloaded when a configuration file is read, and `py-walk` to `0.3.3`.
- Raise the test and docs dependency floors to the releases the suite and the Sphinx build rely on, pytest `9.0.3` among them for CVE-2025-71176.
- `repomatic run nuitka` spells the macOS ccache opt-out `--disable-cache=ccache`, the documented form of the hidden `--disable-ccache` alias.
- `repomatic run gitleaks` prints each finding with its file, line, commit and rule, and redacts the secret, so a red `lint-secrets` run names what it found.
- `repomatic run typos` now installs on Windows ARM64, and `repomatic run lychee` on x86_64 macOS.
- `repomatic run --verify` prints the unified diff of each file it would rewrite, below its `Would rewrite:` line.
- An npm tool install now ends with `npm audit signatures`, which verifies the registry signature and the provenance of every installed package.
- `repomatic run` manages `wrangler`, and the `deploy-docs-cloudflare` job deploys through it instead of an `npx` call.
- `update-checksums` and `sync-tool-versions` verify the upstream attestation of each actionlint, Biome, gh, shfmt and typos download before recording its checksum.
- `sync-uv-lock` and `sync-tool-versions` hold back a PyPI release that lost the PEP 740 provenance its predecessor had, and show each release's trusted publisher.
- The updates table of a dependency PR moves its `Provenance` column next to `Change`, ahead of `Released`.
- The documentation's copy button skips the prompt and output lines of a shell session, and its sitemap drops the search and index pages.
- Set `wrap = "no"` in the bundled `mdformat.toml`, so `format-markdown` joins the lines of a hard-wrapped paragraph.
- The bundled `zizmor.yaml` ignores the `unpinned-images` audit of `_release-engine.yaml`, whose `container:` value the build matrix supplies.
- `lint-changelog` warns on an entry filed out of the Breaking, then Deprecated, then ordinary order and on a `#N` naming no issue, and `--fix` strips a `v` tag prefix off a heading.
- The `prepare-release` job waits until the unreleased changelog section holds an entry, read from the new `changelog_has_entries` metadata key.
- Add `ci-status --wait`, which polls in-process until a required job fails or every run settled, with `--until-change` and `--state-file` for a re-armed watch.
- Add `ci-status --failed-logs`, `--automation-prs` and `--release-pr`, and report a matrix job GitHub never expanded.
- Add a `lint-python` job to `lint.yaml`, which fails on the ruff findings no safe fix clears, where `format-python` only annotates them.
- Add `lint-coverage`, which flags a `[tool.coverage] report.fail_under` floor more than two points under the coverage total. The `tests` job of `tests.yaml` runs it after the unit tests.
- `repomatic` now imports only the module of the command it runs: `repomatic --version` starts in 0.3 s instead of 0.45 s.
- Add the `sync-runner-images.sync` and `github-releases.sync` keys to turn off these two syncs.
- Add the `bump-version`, `create-release`, `pack-manpages`, `squashed-release` and `wait-pypi` commands, which replace the shell steps of the release workflows.
- Add `prepare-release --commit` and `--output`, `--upload-to` on `pack-attestation` and `pack-binaries`, and `pack-attestation --require-declared` and `--verify`.
- Add `sync-deps --pr-sync`, which syncs each updater from a clean tree, opens or refreshes its own pull request, and refuses uncommitted changes.
- Add the `show-metadata` keys `is_awesome`, `builds_sphinx`, `main_cli_script`, `import_name`, `latest_stable_python`, `is_release_push` and `release_commit`.
- `nuitka_matrix` is now empty when the binary build is skipped, and each entry gains a `nuitka_cache` flag.
- `manpages_asset_name` now gives its `<package>-manpages` default instead of an empty value.
- The help screen gains "Site & docs" and "Tools" sections, and lists every `sync-*` command under "Sync".
- Every `--output` option now accepts `-o`, and `-` for stdout.
- `apply-labels`, `lock-threads`, `sync-labels`, `sponsor-label` and `sync-binaries` fall back to the repository of the git remote when `--repo` is missing.
- Library helpers now read the configuration the CLI resolved, so `--config` reaches the tool cooldown, the cache settings and the `init` pins.
- `lint-repo` and `setup-guide` now read the repository once and probe each setup step once, which saves API calls on every run.
- `lint-repo` now warns when a `repomatic run` tool pin is still inside the cooldown, and names the `exclude-newer-package` entry that admits it.
- `lint-repo` now warns when a MyST Sphinx build does not fail on `myst.xref_missing`, the dead fragment links `lint-anchors` caught until `7.18.0`.
- `lint-repo` no longer warns that a `REPOMATIC_PAT` limited to its own repository likely has access to all repositories.
- `lint-repo` no longer warns about a runner image outside the test matrix axes when `[tool.repomatic.sync-runner-images] ignore` names it.
- `immutable-releases` now applies to every repository with a changelog, not only to Python packages.
- `description-matches` and `website-for-sphinx` skip when no repository is named, instead of failing.
- `ci-status` and the workflow checks of `lint-repo` now read `.yml` workflow files too.
- The setup guide issue now stays open while `REPOMATIC_PAT` also has access to another repository of its owner, and the token step names it.
- `run --list` and the tool reference now find the bump-my-version configuration in `[tool.bumpversion]`.
- `sync-tool-versions` now downloads only the artifacts of the tools it bumps, and fetches release data in parallel, like `sync-action-pins`.
- `sync-workflow-pins` now realigns the inline `repomatic` pin in every shape `lint-repo` checks, extras included.
- Add the `workflow-pins.ignore` key: `sync-workflow-pins` leaves the pins of each package it lists as written.
- `sync-workflow-pins` now bumps the tag of a `gh release download vX.Y.Z --repo owner/repo` command, and `--release-notes` collects that release's notes.
- Generated tool configs are cached under a content digest, so two checkouts no longer overwrite each other's config.
- A bare `repomatic run gitleaks` now scans the git history, and a bare `repomatic run lychee` checks the documentation files.
- Add `repomatic run shellcheck` and `repomatic run npm`. `repomatic run actionlint` puts shellcheck on `PATH` and annotates its findings in CI.
- `repomatic run nuitka` now installs `nuitka.extras`, prepares the compile cache, and adds the macOS deployment flags.
- npm tools now always install through the pinned npm, so the cooldown holds whatever npm the runner provides.
- `update-docs` now reformats the `pyproject.toml` files it changes.
- `cancel-runs` now spares the runs of a release push.
- Tool downloads stop at once on an HTTP 4xx and send the `repomatic/{version}` User-Agent. An install failure prints an error, not a traceback.
- `audit --fix` links each version change to its GitHub comparison.
- Dependency pull requests fetch release notes with one listing per repository, show GitHub-only releases, and leave out pre-releases inside the range.
- `lint-deps` policy warnings name locations as TOML paths, like `project.dependencies`.
- The output of uv no longer interleaves with the progress display of `sync-deps`, `audit --fix` and `update-dep-graph`.
- `init` reports a merged `pyproject.toml` once under "Updated", and a new changelog starts with a section that `lint-changelog` can parse.
- `include = ["awesome-template"]` now writes the template in any repository, like other `include` entries.
- The `github` format of `show-metadata` trims a value over the step-output limit with a warning, instead of failing the step.
- Outside CI, the repository slug now comes from the `origin` remote before `gh`.
- `sync-labels` picks the awesome-list label profile from `--repo` instead of the checkout.
- `sample-metrics` refuses a metrics store holding an unknown source.
- The `metrics.yaml` schedule moves from weekly to quarterly, which thin callers mirror at their next sync.
- The `unsubscribe-threads` report warns when its first phase cannot fetch notifications, and shows dates beside relative times.
- The `fix-typos` pull request title and commit message now read "Fix typos".
- Release lookups leave out draft releases, and `sync-github-releases --live` reads fresh release bodies and continues past a failed edit.
- `sync-dev-release` fails instead of creating a duplicate draft when it cannot edit the listed draft.
- `scan-virustotal` counts two API calls per upload and shares one rate budget with polling.
- The `scan-virustotal` job now times out after 30 minutes instead of 15, and passes with its steps skipped when no API key is set.
- The squashed release issue now carries the `🤖 ci` label, updates on a re-run instead of opening a duplicate, and reopens when a squash merge recurs.
- Freeze and post-release commits are now authored by `github-actions[bot]` instead of the actor who triggered the run.
- The generated autofix caller now grants `security-events: read`, so `fix-vulnerable-deps` reads Dependabot alerts with the workflow token.
- The release workflows now pin `pypi-attestations`, and call the pinned `gh` of the tool registry instead of the runner's.
- `git-tag` errors now include the output of git.
- `lint-changelog` tolerates release versions that are not PEP 440.
- Binary builds now count the `workflow.source-paths` directories, so a source-only push to a src-layout project builds its binaries.
- The bundled `tests.yaml` drops its step that forced a native Python on Windows ARM64, since uv `0.13.0` picks it unaided. A downstream copy can drop the same step.
- The Windows binaries now build on uv's managed Python, like the binaries of the other platforms.
- The test matrix now runs Python `3.15` as the stable release and `3.16` as the development one, and smoke-tests the free-threaded `3.15t`.
- The managed `setup-uv` pin moves to `0.13.4`, the first uv release that ships the Python `3.16` alpha, so the development cell installs its interpreter again.
- Bump Nuitka from `4.3` to `4.3.1`, which stops a new kind of local variable from recompiling every C file of the binary.
- The bundled `benchmark-update` skill now grades each cell ✅, 🟡 or ❌, links it to its evidence, and audits blank cells against quoted sources.
- The bundled `repomatic-audit` skill now reads the CI state of the default branch, and checks that `[tool.gitleaks]` keeps the built-in rules.
- The bundled `repomatic-deps` skill now flags, in its `explore` mode, thin dependencies that in-house code could replace.
- The bundled `repomatic-upgrade` skill now runs the newly pinned `mypy` and `ruff` on the untouched tree, since the changelog often leaves a tool bump out.
- The bundled `repomatic-upgrade` skill now tells a local edit that upstream already holds from one the upgrade drops, with a three-way merge.
- The bundled `repomatic-upgrade` skill now reads the binary self-test of `Build & release` when an upgrade changes how binaries build.
- The bundled `repomatic-upgrade` skill now runs `repomatic run actionlint` after a row that touches a workflow.
- The bundled skills and the `sphinx-docs` agent read the cooldown window from the repository's workflows instead of assuming `1 week`.
- The bundled `repomatic-test-matrix` skill now replays a `lowest-direct` cell, judges each run by its exit code, and needs `--frozen` on every later `uv run`. The skill and the test matrix guide now say that `full-include` drops the `python-version` axis.
- The bundled `repomatic-ship` skill now watches CI itself after a cycle under 10 minutes, and spawns the babysitter only on a red required job.
- The bundled `repomatic-ship` skill now reads a `--version` banner captured from a checkout as the dev version, not as a sample lagging the released tag.
- Fix the YAML and workflow lint jobs running on every push: `yaml_changed`, `workflows_changed` and `zsh_changed` now read the commit range, shallow clones included.
- Fix a later push cancelling the tests of a release push: they now run in a concurrency group of their own.
- Fix a failed lychee run, or a run where no link checker ran, closing the "Broken links" issue.
- Fix `audit` running `uv audit` when the configured sources leave it out.
- Fix `repomatic run mypy` on projects whose Python floor is `3.8` or `3.9`.
- Fix `exclude-newer = "0 days"` and a `false` entry in `exclude-newer-package`, which `sync-uv-lock` could not read.
- Fix the generated `release.yaml` and `tests.yaml` header exporting the default cooldown instead of the repository's `minimum-release-age`.
- Fix `init --upstream-repo` exempting `repomatic` from the cooldown instead of the package of the named repository.
- Fix `lint-deps --pyproject` reading the `pyproject.toml` next to the file it names.
- Fix `show-metadata` and `update-docs` crashing on a `conf.py` with a tuple or subscript assignment.
- Fix `current_version`, which reported the oldest commit of a multi-commit push instead of the newest.
- Fix the draft GitHub release of a first release, which lacked the "first version" wording of its changelog entry.
- Fix the malformed table of the `release-sync-report` template, and the doubled footer of `sync-runner-images` pull requests.
- Fix `cloudflare-pages` and `cloudflare-r2` printing a traceback on a timeout or a dropped connection.
- Fix GraphQL queries for a repository named like a number or a boolean, such as `2048`.
- Fix `init` reporting four phantom updates in awesome-list repositories, and missing the `#readme` link of their template.
- Fix `init --output-dir` building `paths:` filters from the working directory instead of the target project.
- Fix `cancel-runs` matching the wrong runs for a branch name holding `+`, `&` or `#`.
- Fix the thin-caller secrets check reading the first job with secrets instead of the job that calls the reusable workflow.
- Fix the binaries leaving out the `prepare-release` and `release-sync-report` templates.
- Fix the Linux binaries baking no git field: the build job now trusts the checkout inside the manylinux container.
- Fix the binary of a CLI that starts worker processes, which ran the whole CLI again in each worker since `7.18.0`.
- Fix the file lists of `repomatic` commands including the files that `.git/info/exclude` ignores, like an agent worktree under `.claude/worktrees/`.
- Fix stale claims of the bundled `babysit-ci`, `repomatic-ship` and `repomatic-test-matrix` skills on release runs, binary skips and `format-python` pull requests.
- Fix the bundled `repomatic-ship` skill testing with repomatic's own dependency groups, including a `typing` group that downstream repositories may not define.
- Fix a dependency pull request picking up the staged changes of an updater whose commit failed.
- Fix the `sync-gitignore` help naming `gitignore-extra-content` and `gitignore-location` instead of the `gitignore.extra-content` and `gitignore.location` keys.
- Fix `lint-repo`'s `pypi-trusted-publisher` check showing the raw `[project] name`, not the normalized one PyPI uses, in its messages and settings link.
- Fix `audit`, `lint-changelog`, `pack-plugin`, `prepare-release`, `sync-gitignore`, `sync-uv-lock`, `update-dep-graph` and `verify-binary` printing a traceback on a missing file, a failed fetch or a failed `uv` call.
- Fix a command printing a traceback when `uv` or `uvx` is missing from `PATH`.
- Fix `lint-deps` passing in a directory with no `pyproject.toml`, which it read as a project with no dependency.
- Fix `show-metadata` crashing on `nuitka_matrix` for a project with a CLI but no bump-my-version configuration.
- Fix the help of `sync-workflow-pins`, which named two of the five pin shapes it rewrites, and the `unsubscribe-threads` examples, which lacked `--live`.
- Fix the note `init` prints for a removed codecov file, which named `--cov-fail-under` instead of `[tool.coverage] report.fail_under`.
- Fix `init` dropping the downstream jobs of a thin caller that indents its jobs by four spaces.
- Fix the commands that read GitHub releases crashing on a corrupt release cache holding a JSON list.
- Fix `sync-deps` reporting all dependencies up to date when an updater failed to resolve.
- Fix `show-metadata --no-overwrite` announcing that it overwrites the target file it then keeps.

## [`7.18.0` (2026-10-13)](https://github.com/kdeldycke/repomatic/compare/v7.17.1...v7.18.0)

> [!NOTE]
> `7.18.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.18.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.18.0).

- **Breaking:** Remove the `lint-anchors` command and the Docs workflow step running it. A Sphinx build reports the same broken fragment links as `myst.xref_missing` warnings.
- **Breaking:** `nuitka_matrix` replaces the `module_path` and `nuitka_python_flags` keys with `main_entry_point`, the value of Nuitka's `--main-entry-point`. A workflow reading either key needs the new one.
- The `update-dep-graph` job moves from the release workflow to Autofix: it refreshes the graph on every push, for uv virtual projects too.
- Add `dependency-graph.update` to turn off the dependency graph updates.
- Add `lint-repo.declined` to record why a seeded tool config leaves out a bundled template entry, which `lint-repo` then stops warning about.
- `lint-repo` now names a table that a seeded list lacks by the inline TOML that writes it, which is also its `lint-repo.declined` key.
- `lint-repo` now fails on a `_redirects` rule that Cloudflare Pages can never apply: a source it cannot compile, a destination token it never replaces, or an exact rule that a pattern above it answers first.
- The bundled `tests.yaml` now resolves again any matrix cell that carries a `resolution` key, so a `lowest-direct` cell runs every declared dependency floor.
- A src-layout project now gets its binaries: each entry point compiles by name, through Nuitka's `--main-entry-point`. Set `nuitka.enabled = false` to build none.
- `sync-uv-lock` now prunes the fixed `exclude-newer-package` cutoff of a package the lockfile does not hold, once the cooldown has passed it, and reports it as *not locked*.
- Bump Nuitka from `4.2.2` to `4.3`, which ships the content of each symlink in an `--include-data-dir` tree: `repomatic run nuitka` no longer stages a symlink-free copy.
- `repomatic run nuitka` now turns off Nuitka's update check, which warned on each build made while a release newer than the pinned one existed.
- `repomatic run nuitka` now installs Nuitka into the project virtualenv, so its compile cache survives a change of `pyproject.toml` or `uv.lock`.
- Relax the `arrow`, `boltons` and `pyyaml` floors to `>=1`, `>=19` and `>=6.0.1`.
- The bundled `mypy` config now sets `check_untyped_defs`, which also type-checks the functions without annotations.
- The bundled `mypy` config now skips imports into `sphinx.*`: Sphinx `9.1.0` syntax stopped the check of a project below Python 3.12.
- The bundled `lychee` config now excludes `claude.ai` links, which a Cloudflare challenge hides from some crawlers.
- Every setup guide step now reads like the token step: one lead sentence, numbered actions, form fields in a table, and the long explanations left in `docs/`.
- `job-timings`, `cancel-runs` and the `ci-status` fallback now list runs with a date filter, so a stale run listing no longer feeds them weeks-old runs.
- `cloudflare-r2 --offload` now writes why it dropped a file as Markdown in the step summary, with code-formatted names and a docs link.
- The bundled `babysit-ci` and `repomatic-ship` skills now run their local tests with the `test` dependency group, which repositories without default groups need.
- The bundled `babysit-ci` skill now says to dispatch `tests.yaml` when a version-bump commit cancels the runs of the commit under it.
- The bundled `benchmark-update` skill now assesses every competitor cell of a row added since the last pass, and re-anchors pinned evidence links by content after a release.
- The bundled `file-bug-report` skill now searches pull requests, recent threads, development branches and release notes before it calls a report new.
- The bundled `file-bug-report` skill now says to run the reproducer in a second implementation, and to read each code of conduct to its end.
- The bundled `file-bug-report` skill now says not to offer a comment on an issue that a maintainer already answered as in progress.
- The bundled `repomatic-audit` and `repomatic-upgrade` skills now read a `lint-repo.declined` entry as a decision, and record there a template entry left out on purpose.
- The bundled `repomatic-audit` skill now runs the adopted release's `init` in a throwaway worktree first, which compares every managed file at once.
- The bundled `repomatic-deps` skill now checks for a dependency floor set too low, and says how to relock after a floor change.
- The bundled `repomatic-deps` skill now reads the whole `modernize` range off the lockfile when several `sync-uv-lock` pull requests merged since the last release.
- The bundled `repomatic-ship` skill now says how to take over a sweep lane after its agent dies mid-edit.
- The bundled `repomatic-ship` skill now says how to watch CI past the 30-minute `Monitor` deadline, and to watch a dispatched run by its ID.
- The bundled `repomatic-ship` skill now limits its docs build fixes to the warnings the cycle added, and runs its tool smoke checks in a throwaway worktree.
- The bundled `repomatic-test-matrix` skill now says how to run every declared dependency floor in one `lowest-direct` cell.
- The bundled `upstream-audit` skill now assigns each item to the project that produced it, and lists every issue the maintainer reported.
- The bundled `sphinx-docs` agent now runs `sphinx-build` with the command sandbox off: `sphinx_sitemap` fails inside it.
- The bundled `sphinx-docs` agent now says to fail a build on `myst.xref_missing` warnings with `click_extra_fail_on_warnings`, and never to suppress them.
- Fix `lint-repo` reporting every bundled key missing from a `[tool.pytest]` section kept under `ini_options`, and asking for native keys pytest refuses beside that table.
- Fix `lint-repo` advising to drop a bare `[tool.lychee] exclude` entry that no anchored form sits beside: it now names the anchored form to write instead.
- Fix `lint-repo` skipping its PAT repository-scope check on every run: the probe of another repository of the same owner now runs.
- Fix `repomatic init` dropping the comments beside a local key it keeps when re-syncing a tool config.
- Fix `repomatic init` re-syncing a multi-line tool config array at a four-space indent, which `format-pyproject` then rewrote to two in its own pull request.
- Fix the setup guide's R2 keys step describing a dashboard route the R2 page does not have: it now links the account token form.
- Fix `fix-typos` failing on `certifi` in a dependency graph that includes `requests`: the bundled `typos` config now accepts it.
- Fix `repomatic run ruff` and `repomatic run typos` ignoring the tool's exclude list for a file named on the command line.
- Fix `repomatic run mdformat` skipping its MyST directive repairs for the files below a directory argument.
- Fix `repomatic run --verify` ending in a traceback when it cannot copy a target: it now names the path and exits with code `2`.
- Fix a `.gitignore` pattern with a non-ASCII character missing its files on a machine whose locale is not UTF-8.
- Fix `update-docs` not reading a MyST `toctree` fence in an API index, and filing a package page that has no submodule pages under `Submodules`.
- Fix `sync-workflow-pins` bumping the uv pin when it cannot read the `setup-uv` checksum table: it now holds the pin until the table reads again.
- Fix `update-checksums` and `sync-tool-versions` stopping at the first failed download: each download is now retried, like a tool install.
- Fix `sync-uv-lock` never freezing or pruning an `exclude-newer-package` entry whose key spells its package name differently from the lockfile.
- Fix `sync-runner-images` failing to push its pull request: its checkout now passes `REPOMATIC_PAT`, which GitHub requires to update a workflow file.
- Fix the `packaging` and `vt-py` floors, which allowed releases the code cannot run on: they are now `>=20` and `>=0.18.3`.
- Fix the two CLI self-test steps of the bundled `tests.yaml`, which every run skipped: they indexed `cli_scripts`, a space-separated string. A downstream copy of the workflow needs the same edit.
- Fix `ci-status` reporting a cancelled run, or a run that ran no job, as `green`, and reading a workflow on a tip commit where it ran no job.
- Fix `ci-status` counting a matrix job that GitHub never expanded as an allowed-failure probe: it is now a required job.
- Fix the Docs workflow skipping a push that only changes `claude.md`, `license` or `.github/code-of-conduct.md`, which the documentation includes.
- Fix the bundled `babysit-ci` skill pointing at a matrix `exclude` section that the bundled `tests.yaml` does not have: it now names `repomatic show-test-matrix`.
- Fix the bundled `repomatic-deps` skill saying that a same-maintainer package keeps its `exclude-newer-package` span: only a git or path source does.
- Fix four statements of the bundled `sphinx-docs` agent: what `nitpicky` does, how to enable `autosectionlabel`, which page holds the dependency graph, and a `uvx` command with no cooldown.
- New upstream page tracks the pull requests and issues repomatic sends to the projects it depends on.
- Give each release of the changelog and changelog archive pages a stable anchor made from its version, like `https://repomatic.net/changelog#v7-17-1`. The numbered `#id1` anchors, which moved with each release, are removed.
- The workflows reference now lists every `lint-repo` check, rendered from the check roster like `lint-repo --help`.
- Document that mdformat also deletes backslash escapes and entities from a Markdown image's alt-text.
- Document in the bundled `uv` config that CI installs the uv each `setup-uv` step pins, not the newest release above the floor.
- Document that a tool the registry pins before its release clears the cooldown needs an `exclude-newer-package` entry, in a downstream repository too.

## [`7.17.1` (2026-09-30)](https://github.com/kdeldycke/repomatic/compare/v7.17.0...v7.17.1)

> [!NOTE]
> `7.17.1` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.17.1/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.17.1).

- `fix-typos` now checks hidden files and directories like `.github/` and `.claude/`, through the bundled `[tool.typos]` config.
- `lint-repo --help` now lists every check the command runs, rendered from the check roster.
- The setup guide's R2 keys step now mirrors the Cloudflare Pages step, with the wrangler and dashboard routes and a dated token name.
- `ci-status` now reads runs back from the branch tip, commit by commit, so a stale run listing no longer reports months-old runs as the latest.
- Fix the setup guide's notes showing a literal `[!NOTE]` or `[!IMPORTANT]` marker: GitHub renders no alert inside a step's collapsible block.
- `lint-repo` no longer flags a PR template that opts out of the footer with the quoted `footer: 'false'`, which `pr-body` honors.
- Fix `repomatic init` dropping the comments on the local array items it keeps when re-syncing a tool config, like each `[tool.typos] extend-ignore-re` entry's.
- The bundled `repomatic-test-matrix` skill now says `lint-repo` warns about a runner outside the test matrices, rather than rejecting it.
- The bundled `babysit-ci` and `repomatic-test-matrix` skills and the `grunt-qa` agent no longer read runs through `gh run list`, which can list weeks-old runs as the newest.
- The bundled `repomatic-ship` skill now keeps a parallel session's edits out of its release commit, and runs its checks on that exact commit.

## [`7.17.0` (2026-09-30)](https://github.com/kdeldycke/repomatic/compare/v7.16.3...v7.17.0)

> [!NOTE]
> `7.17.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.17.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.17.0).

- **Breaking:** The Docs workflow's Cloudflare deploy now fails when it has to drop a file over 25 MiB, once the rest of the site is published. Declare `site.cloudflare-r2-bucket` to serve such files instead.
- Add `cloudflare-r2` and the `site.cloudflare-r2-bucket` and `site.cloudflare-r2-domain` keys: the Docs workflow's Cloudflare deploy now serves files over 25 MiB from that R2 bucket.
- `lint-repo` now warns about a tracked file over the 25 MiB Cloudflare Pages limit when no R2 bucket is declared.
- `lint-repo` and the setup guide now ask for `CLOUDFLARE_R2_ACCESS_KEY_ID` and `CLOUDFLARE_R2_SECRET_ACCESS_KEY` when `site.cloudflare-r2-bucket` is declared.
- The bundled `repomatic-deps` skill now bisects a floor that rests on a behavior rather than an API, and reads deprecated calls off the test suite's warnings summary.
- The bundled `awesome-triage` skill now closes a declined commercial submission with one fixed sponsorship phrase, and orders draft comments shortest first.
- The bundled `awesome-triage` skill now traces a candidate to its primary source, and verifies every row of a small factual table.
- The bundled `repomatic-ship` skill now keeps signed commits inside the sandbox when the sandbox settings allow the signing agent's socket and files.
- The bundled `babysit-ci` skill now fetches run logs inside the sandbox first, and leaves it only when the `gh` cache write fails.
- The bundled `babysit-ci` skill now reports a Cloudflare deploy that dropped a file over 25 MiB, and re-runs it only when the upload failed.
- The bundled `babysit-ci` and `repomatic-ship` skills now keep their failure catalog and two rare procedures in `references/` pages, read on demand.
- Raise the `tomlrt` floor to `2.2.4`.

## [`7.16.3` (2026-09-30)](https://github.com/kdeldycke/repomatic/compare/v7.16.2...v7.16.3)

> [!NOTE]
> `7.16.3` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.16.3/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.16.3).

- `lint-repo` now warns when a seeded tool config (`ruff`, `pytest`, `coverage`, `mypy`, `mdformat`) lacks an entry its bundled template gained after the seeding.
- `lint-repo` now warns when a `[tool.lychee] exclude` entry is the bare form of one the bundled template has since anchored, which an ongoing sync grafts back beside its own replacement.
- `update-docs` now lists each generated API page in its parent `toctree`, so a new module no longer needs a hand edit.
- `scan-virustotal` gains `--download` and `--repo`, fetching the tag's versioned binaries once its release lists them.
- The bundled `[tool.repomatic.gitignore] extra-content` default now ignores `.wrangler/`, the local state `wrangler` writes in a checkout.
- The bundled `lychee.toml` now excludes `medium.com`, which returns 403 to anonymous crawlers but serves the full article to a browser.
- The bundled `awesome-template` contributing guide and `awesome-triage` skill now separate a crawler-blocked `403`, which keeps its live URL behind a `[tool.lychee]` exclude, from a `404`, which gets archived.
- The bundled `sphinx-docs` agent now warns that an incremental build's warning count covers only the pages it re-read.
- The bundled `sphinx-docs` agent and `sphinx-docs-sync` skill now place developer setup on the `contributing` page, and flag a copy kept in `readme.md` or `claude.md`.
- The bundled `sphinx-docs` agent now compares two builds only under equal dependency groups, and requires a fully qualified reference in a base-class docstring.
- The bundled `qa-engineer` agent now moves a `CLAUDE.md` rule about one function, test or page beside that code.
- The bundled `repomatic-ship` skill now names the transient empty run page a watcher must poll through rather than read as a finished suite.
- The bundled `repomatic-ship` skill now classifies a version derived from a checked-in spec, whose bump breaks the recipe invoking it, and points a reading agent at `git show HEAD:<path>` instead of `git stash`.
- The bundled `repomatic-ship` skill now re-reads the tree after the last gate command, which can re-create a mutation already reverted.
- The bundled `repomatic-ship` skill now builds the docs with `--fresh-env`, so a reference broken in an unchanged page still surfaces.
- The bundled `file-bug-report` skill now carries the evidence rules for an upstream report and the numbering behind a GitHub Actions log anchor.
- The bundled `babysit-ci` skill now notes that `gh run rerun --failed` also re-runs the jobs skipped behind a failed or cancelled dependency.
- Generated workflows, the `lint-changelog` annotations and the bundled `typos`, `uv` and `zizmor` configurations now cite the published documentation in place of `claude.md`, which downstream repositories no longer receive.
- Raise the `click-extra` floor to `9.3`.
- Fix `scan-virustotal` failing when the freshly published release still lists no asset, which skipped the whole scan for that version.
- Fix `repomatic run --verify` exiting `0` when it had no path to verify, like a bare `typos` run.
- The bundled `🤖 ci` content rules no longer match `.github`, which pre-labelled every issue filed through an awesome list's own new-link form.
- Fix the bundled `repomatic-audit` skill claiming `init` refreshes a seeded `mypy`, `pytest` or `coverage` section, which it never revisits.
- Fix the bundled `repomatic-ship` skill claiming CI resolves the project's dependencies fresh, when its jobs install from `uv.lock`.
- Fix the bundled `sphinx-docs` agent pointing a rule at a `claude.md` section, which downstream repositories do not receive.
- The `metrics` and `metric_chart` docstrings now state that a star gained on a repository's creation day replaces its `created` anchor, so not every series carries one.
- The plugin page now warns that an account-enabled plugin also loads in the CLI, so pairing it with `init skills` registers every skill twice.
- The plugin page now names the Desktop panel that takes the archive, the supported marketplace hosts, and where the off-by-default `Sync automatically` switch lives.
- The plugin page now records that the CLI compares `plugin.json` rather than the catalog entry to detect an update, and that the Desktop app updates with no version change, both measured.
- The contributing page now carries the conventions for developing `repomatic` itself: operation naming and contracts, and the rules for bundled agents and skills.
- The workflows page now explains the over-long entry and empty release warnings that the `lint-changelog` annotations link to.
- Fix the plugin page's file-install command, which named an `agents` component instead of `subagents`.
- Fix stale statements on the workflows, security, test matrix, operation contracts and upstream development pages.

## [`7.16.2` (2026-09-20)](https://github.com/kdeldycke/repomatic/compare/v7.16.1...v7.16.2)

> [!NOTE]
> `7.16.2` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.16.2/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.16.2).

- The bundled `babysit-ci` skill now recognizes a runner that died mid-step, which ignores a cancel and leaves no log, and re-runs its job.
- The bundled `ruff.toml` now ignores `D301`, whose raw-docstring prefix breaks the `\b` marker Click reads in a command's help text.
- Fix `verify-binary` crashing on a Linux binary linked with packed relocations, which requires the `GLIBC_ABI_DT_RELR` symbol version.
- Fix `lint-changelog` calling a release gap confirmed live when the GitHub lookup failed, and calling a gap on PyPI alone unconfirmed.
- Fix the bundled `babysit-ci` skill waiting for a whole run to end before reading a failed job's log, and fetching it without `--allow-escape-sequences`.
- Fix an `init` test that queried GitHub and failed for a distribution building a release inside the cooldown window.

## [`7.16.1` (2026-09-19)](https://github.com/kdeldycke/repomatic/compare/v7.16.0...v7.16.1)

> [!NOTE]
> `7.16.1` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.16.1/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.16.1).

- **Breaking:** the bundled `repomatic-upgrade` skill drops its `review` and `fix` modes. It now always applies its changes, uncommitted.
- Ship the test suite, and the repository files it reads, in the PyPI sdist, where tests needing a git checkout skip themselves.
- `sync-workflow-pins` pull requests now label a uv pin stepped back onto the `setup-uv` checksum table `⏪ stepped back`.
- `sync-uv-lock` pull requests now warn when the comment above `exclude-newer-package` still names an entry they cleared.
- The bundled `probe-workflow` skill now keeps findings out of the retirement commit, gives a side-branch probe a `push` trigger, and records two hosted `macos-26` traps.
- The bundled `repomatic-upgrade` skill now catches local edits to synced skills and subagents that the upgrade reverts, and passes `--repo` to `lint-repo` so its API-backed checks run.
- The bundled `repomatic-upgrade` skill now runs a changed job's released code on the repository's own inputs, and regenerates a committed upgrade in a scratch clone to check it.
- The bundled `sphinx-docs-sync` skill now builds the documentation and counts its warnings before auditing, and re-locks `uv.lock` when it adds a docs dependency.
- The bundled `upstream-audit` skill now sweeps an author's issues and pull requests across GitHub, and resolves their states in one GraphQL query.
- Remove anecdotes naming past releases or other projects' threads from the bundled skills and the `sphinx-docs` agent.
- Pause before retrying a truncated HTTP response, and retry it twice instead of once.
- Fix `lint-repo` asking for GitHub topics that multi-word keywords already declare: `Weather forecast` now matches the `weather-forecast` topic.
- Fix `lint-changelog` reporting a release newer than its day-old cache as missing, and `--fix` marking it unavailable, when the release's section has no availability note yet.
- Fix `sync-workflow-pins` and `lint-repo` for `astral-sh/setup-uv` `v10.1.0` and newer: read its moved checksum table, and stop warning that an off-table uv installs unverified.
- Fix concurrent `repomatic run mdformat` or `shfmt` calls in one directory losing the temporary config another call wrote.
- Fix the bundled `sphinx-docs` agent asking for a `robots.txt` on a GitHub Pages project site, where crawlers never read it.

## [`7.16.0` (2026-09-18)](https://github.com/kdeldycke/repomatic/compare/v7.15.0...v7.16.0)

> [!NOTE]
> `7.16.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.16.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.16.0).

- **Breaking:** `sample-metrics` drops `--backfill-wayback` and `--import-csv`, since GitHub's star-history endpoint now rebuilds every curve. Readings they already wrote stay in the store.
- **Breaking:** `unsubscribe-threads` replaces `--batch-size` with `--max-unsubscribes`, which caps unsubscribes instead of inspections. The `unsubscribe` workflow's `batch-size` input is renamed `max-unsubscribes` to match.
- Add `repomatic init --upgrade`, which runs as the newest release past the `minimum-release-age` cooldown, so the upstream pin and every managed file move together.
- The `sync-repomatic` job now opens an `Upgrade repomatic to vX.Y.Z` pull request once a newer release clears the cooldown, listing the breaking changes it crosses. Opt out with `[tool.repomatic] upstream-pin.sync = false`.
- Add the `repomatic-upgrade` skill, which reviews what a newer `repomatic` release lets a downstream repository adopt, reuse or drop, then applies it.
- `repomatic init` and the `sync-workflow-pins` and `sync-repomatic` pull requests now suggest the upgrade review after they move the `repomatic` pin.
- `sample-metrics` now rebuilds every GitHub subject's weekly star curve from GitHub's star-history endpoint, back to its first star, for any public repository rather than only administered ones.
- `lint-repo` now warns about labels a repository carries that no configured source declares, which `sync-labels` never deletes on its own.
- Add `[tool.repomatic] notification.max-unsubscribes` and `notification.months`, which `repomatic init` bakes into the generated unsubscribe caller.
- `unsubscribe-threads` now fetches only notifications last updated before the cutoff, unsubscribes the oldest first, and resolves their states in GraphQL batches of 50.
- `sync-workflow-pins` now steps a uv pin back onto the checksum table of the pinned `astral-sh/setup-uv`, so every job installs a verified uv.
- Raise the `click-extra` floor to `9.1`.
- Relative dates in the dependency tables and the `cloudflare-pages` token-expiry warning now count hours within the same day, instead of reading `just now` or `0 days away`.
- Fix the unsubscribe report's phase-1 tables, whose first row carried an empty leading cell and last row two trailing ones.
- The `unsubscribe` backlog warning now links the workflow's manual-run page, and no longer breaks its prose into short lines in the job summary.
- The bundled `repomatic-ship` skill now runs a downstream repository's local checks on the `repomatic` version its workflows pin, so their tool versions match CI.
- The bundled `repomatic-ship` skill now also checks hand-maintained registry blocks and the canary build's binary self-test, and filters run listings by creation date.
- The bundled `repomatic-ship` skill now recommends `ruff -- check --no-fix` for a read-only pass, smoke-tests the `oxipng` pin with `--version`, and takes `:mirror:` blocks from the `update-docs` pull request.
- The bundled `repomatic-ship` skill now reads a sub-agent's report from its idle notification when the agent cannot send one.
- The bundled `repomatic-ship` skill now runs `pyproject-fmt` before `uv lock` when a release touches `pyproject.toml`.
- The bundled `babysit-ci` skill now caps a commit body at two lines and 25 words, and filters per-workflow run listings by creation date.
- Fix stale claims in the bundled `benchmark-update`, `brand-assets`, `github-housekeeping` and `sphinx-docs-sync` skills and the `sphinx-docs` agent about star-history curves, undeclared labels, and logo and `ogp_image` wiring.
- Add a man-page index to the documentation, and cover `--man`, the release tarball and regeneration on the installation page.
- Rename the installation page's `Try it`, `Install methods` and `Executables` sections to `Try it now`, `Installation methods` and `Binaries`. Their old anchors no longer resolve.
- Publish a sitemap, a `robots.txt` and a custom 404 page, and stop publishing a copy of every documentation source under `_sources/`.
- Split the `Development` sidebar section into `Contributing`, `API reference`, `Release and hosting` and `Project`.

## [`7.15.0` (2026-09-07)](https://github.com/kdeldycke/repomatic/compare/v7.14.0...v7.15.0)

> [!NOTE]
> `7.15.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.15.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.15.0).

- **Breaking:** the `manpages` release job now renders through `click-extra wrap --help-format man`. The `--man` flag it used no longer writes roff.
- **Breaking:** `show-test-matrix` now lists one row per job by default, and `--flat` is gone. Pass the new `--grid` for the compact two-axis pivot the command used to print.
- **Breaking:** `.claude/package-skills.sh` is gone. It packaged one ZIP per skill for the Claude Desktop **Customize > Skills** panel, which a plugin supersedes by carrying every skill and agent at once.
- **Deprecated:** `repomatic metadata` prints a deprecation warning and will be removed in `8.0.0`. Use `show-metadata`, which joins `show-config` and `show-test-matrix`.
- **Deprecated:** `repomatic workflow lint` prints a deprecation warning and will be removed in `8.0.0`. Use `lint-workflows`, a flat command replacing the `workflow` group.
- Add the `probe-workflow` skill: validate a claim about real-host behavior with a temporary GitHub Actions workflow, then retire it with its findings recorded in the retirement commit.
- `lint-repo` gains a `manpages-toolchain` check, warning when a project opting into man pages locks a `click-extra` its release job cannot render with.
- Add a `runner_arch` metadata key, mapping every runner label in the full test matrix to its CPU architecture.
- Render each command's worked examples in a dedicated `Examples` section of its help screen and man page, with the command lines highlighted.
- Options taking a project-specific value now validate it, list the choices in `--help` and complete them in the shell: `show-test-matrix`, `pr-body`, `pr-sync`, `update-dep-graph`, `ci-status` and `job-timings`.
- Help-screen sections regroup around a new "CI & runners" section, and each section now lists its subcommands alphabetically.
- Sharpen the one-line help descriptions of `show-metadata`, `prepare-release`, `lint-repo`, `run`, `fix-awesome-toc` and `cloudflare-pages`.
- `sync-runner-images` now rewrites a literal `runs-on:` as soon as a newer image supersedes it, instead of waiting for the old one to be deprecated.
- The `scan-virustotal` pull request is now titled `Update released binaries database`, with a one-line body replacing its scan-records commentary.
- Release blockers now carry a `Clears` countdown, in both the release pull request's alert and a new `lint-deps` column, each linking the pull request of the job that lifts it.
- The release pull request's `Squash and merge` alert drops from caution to warning, leaving caution for the blocker banner the release lane cannot catch in time.
- Trim the prose of the `bump-version`, `detect-squash-merge`, `prepare-release`, `sample-metrics`, `setup-guide-cloudflare-pages`, `setup-guide-token`, `sync-dep-sources` and `sync-runner-images` pull request templates.
- The Claude Code plugin marketplace now installs `.claude/` through a `git-subdir` source, which Claude Desktop and Cowork accept, and tracks the default branch so skill fixes land between releases. Adding the catalog at a tag still installs that release.
- The plugin manifest moved to `.claude/.claude-plugin/plugin.json`, so `claude --plugin-dir .claude` loads the plugin straight from a checkout.
- Document the Intel macOS support policy: `macos-x64` binaries ship for as long as GitHub Actions offers an Intel runner image to build them.
- Illustrate the readme and docs with live captures: the CLI help screen, an animated `sync-deps --dry-run` session, the test-matrix grid and a configuration example.
- Raise the `click-extra` floor to `9`, required by the new `Examples` help sections and the `manpages` release job.
- Bump Nuitka from `4.1.3` to `4.2`.
- Fix uv's resolution summary scribbling over the `sync-deps` progress trail.
- Fix `repomatic run` printing a Python traceback for an unknown tool name. It is now a usage error listing every registered tool.
- Fix the `plugin` component rewriting a settings file `format-json` had already settled, which kept `sync-repomatic` and the autofix lane undoing each other. The wiring now compares the parsed document, not its text.
- Fix the generated `release.yaml` ending on a stray blank line, alone among the workflow callers.
- Fix `lint-repo` asking for GitHub topics a project already declares: topics now match `[project] keywords` case-insensitively, since GitHub lowercases every topic it stores.
- Fix `sync-runner-images` proposing a probe for a runner image the repository already runs, which marked every test-matrix cell on that image `continue-on-error`.
- Fix `run {tool} --verify` crashing with a `FileExistsError` on a path resolving to the working directory, which now verifies the tool's own default file set.
- The bundled `babysit-ci`, `probe-workflow` and `repomatic-ship` skills now read CI runs through the GitHub API, after `gh run list` reported month-old runs as the newest.
- Fix stale references in the bundled `babysit-ci`, `repomatic-audit`, `repomatic-changelog`, `repomatic-ship` and `repomatic-test-matrix` skills: dangling `claude.md` pointers, a retired `lychee.toml` path, an inverted binary-build condition and stale workflow names.
- The bundled `file-bug-report` skill now states when a GitHub permalink renders as a code snippet, and how to read a line range off the commit it pins.
- The bundled `babysit-ci` and `repomatic-ship` skills now treat a wall-clock budget failing on a shared runner as a test defect to fix, not transient infra to re-run.
- The bundled `repomatic-ship` skill now warns that `actionlint` and `zizmor` can contradict each other, and says how to settle a conflict between them.
- Document the mdformat defect that silently deletes a backtick code span inside a Markdown image's alt-text.

## [`7.14.0` (2026-08-27)](https://github.com/kdeldycke/repomatic/compare/v7.13.0...v7.14.0)

> [!NOTE]
> `7.14.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.14.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.14.0).

- **Breaking:** the `agent` component is gone, with the `agent.location` config key and the bundled `claude.md` reference document. `repomatic init` no longer writes to a repository's instructions file, which each repository now owns outright.
- **Breaking:** `CLOUDFLARE_ACCOUNT_ID` is gone: the account derives from `CLOUDFLARE_API_TOKEN` alone. `cloudflare-pages --account-id` and `lint-repo --has-cloudflare-account-id` are removed with it.
- **Breaking:** the `debug.yaml` workflow is now opt-in, gated by a new `[tool.repomatic] debug.sync` key. A repository already carrying it keeps it by setting `debug.sync = true`.
- **Breaking:** the `arch` field of `repomatic metadata`'s `build_targets` and `nuitka_matrix` output now reads `x86_64` and `aarch64`, not `x64` and `arm64`. Update any workflow branching on `matrix.arch`.
- **Breaking:** `build_targets` and `nuitka_matrix` replace the `glibc_floor` and `min_os` keys with a single `floor`, holding the same versions. A workflow reading `matrix.min_os` needs `matrix.floor`.
- `lint-repo` gains two checks: `setup-uv-checksum-coverage`, warning when CI installs the pinned uv unverified, and `classic-branch-protection`, reporting a branch protection rule left beside a ruleset.
- `show-test-matrix` gains `--row-axis`, `--col-axis` and `--flat`, laying the grid out on any job key the matrix carries or listing one row per job.
- `show-test-matrix` states how many jobs a cell stands for (`✅ stable ×5`), and sorts its Python rows by release instead of job order.
- `scan-virustotal` and `sample-metrics` publish through one long-lived pull request that each run appends to, instead of committing to the default branch. No file-modifying job pushes there any more.
- Both gain `--carry-from`, restoring the store from a remote branch first, so records pending in an open pull request are appended to rather than dropped.
- `sample-metrics` names the phase (`forward`, `reconstruct`, `import` or `wayback`) in a new column of its report table, so one subject reads as one outcome per phase.
- `cloudflare-pages --create` is now idempotent: an existing Pages project is reused and reconciled against the declared settings, instead of failing on the API's `409` duplicate-name refusal.
- The Todo list documentation page lists the project's pending work: each deferred change is written as a `todo` admonition beside the code or prose it acts on.
- The `repomatic-ship` skill now sweeps those admonitions: pending work the cycle introduced is written as one, and a todo whose upstream trigger fired is retired with the shim it guards.
- `metadata` and every glob-driven check now walk the repository tree once and skip `.git/`, instead of re-walking it on every lookup.
- `ci-status` locates every workflow's newest run through one branch-wide listing instead of one query per workflow.
- Every HTTP fetch now identifies itself with a `repomatic/{version}` user agent.
- `sync-workflow-pins` no longer bumps the uv pin past what the pinned `astral-sh/setup-uv` can checksum-verify: the action silently skips validation for a version its bundled table does not list.
- `show-config` wraps its widest columns instead of running past 240 characters. A format unable to hold a wrapped cell, like `github` or `csv`, stays unwrapped.
- `list-skills` renders a table honoring `--table-format`, replacing the hand-padded lines that ran to 500 characters.
- `sync-runner-images` takes `--live` like every other command with a dry-run mode, replacing its odd `--no-dry-run` spelling.
- Dependency-update pull requests no longer list yanked or pre-release versions in their intermediate release notes.
- The bundled `[tool.typos]` config no longer checks SVG content: a terminal capture splits words across `<text>` runs, so correcting a fragment corrupts the image.
- The `lint-repo` stale gh-pages check now passes only on a confirmed `404`: any other API failure reports as skipped instead of green.
- Fix `lint-repo` flagging every `test-matrix.exclude` entry as stale on a `full-include` matrix, and the finding now names the missing axis values.
- Fix `lint-deps` missing a dependency floor declared with `>` when checking floors against the cooldown window.
- Fix `lint-deps` asking an aggregate extra selecting the project's own extras for a version floor, which a project can never declare on itself.
- Fix `metadata` leaving the checkout on a past commit with changes stashed when a mid-scan git command fails.
- Fix the `sample-metrics` chart crashing on a series whose peak is `0` or `1`.
- Fix `sample-metrics` abandoning the tail of a sampling pass to GitHub's secondary rate limit: the `gh` plumbing now retries the refusal on a bounded backoff.
- `sample-metrics --backfill-wayback` gives up after ten consecutive refusals and reports to retry later, instead of spending every remaining capture's retry schedule against an exhausted per-IP budget.
- Fix `show-test-matrix` leaving a cell bare when several jobs share it: every state of a `stable, unstable` cell now carries its own glyph.
- Fix the `plugin` component writing tab-indented settings into a repository whose Biome config asks for spaces, which had `sync-repomatic` and `format-json` fighting each other. The indent now follows that config.
- Fix `init` leaving behind the folder of a removed skill whose `SKILL.md` was already gone: the tombstone addresses the file, so an empty folder outlived every later run.
- Fix `format-images` dropping its optimization summary table from the PR body, lost in `7.11.0` when its two PR-publishing steps collapsed into one.
- The skills, subagents and plugin documentation pages group under an Agent tooling section and move to `/agent-skills`, `/subagents` and `/claude-code-plugin`, with the old URLs redirecting.
- The generated API reference moves off the guide pages and splits one page per module (`/repomatic.awesome_toc`), instead of stacking a whole package onto one page. The guide pages keep their prose and link to it.
- The Python compatibility table of the install page marks a version a release neither declared nor excluded with `–`, instead of counting it as unsupported.
- The `commit-messages` page and the bundled skills now hold a commit body to three cases: bundled orthogonal work, a link to a public record, or a `Closes #N` pointer.
- Fix the `exclude` example of the configuration page naming `zizmor`, which is not a component: copying it made `repomatic init` fail.
- Fix stale guidance in the bundled skills: two module pointers the regroup broke, the scan history now published through a pull request, and a retired upstream contribution target.
- Fix the dead `claude.md` section cross-references the bundled skills and subagents carried, and guard against new ones.
- Sphinx linkcheck no longer reports every release-asset download URL as broken: `conf.py` withholds its github.com credential from those URLs, which GitHub redirects to a host that answers 401.
- Fix the dead links on the install and operation-contracts pages, and the API reference documenting every regrouped module twice.

## [`7.13.0` (2026-08-17)](https://github.com/kdeldycke/repomatic/compare/v7.12.1...v7.13.0)

> [!NOTE]
> `7.13.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.13.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.13.0).

- **Breaking:** the `agents` component is renamed `subagents`, its config key `agents.location` becoming `subagents.location`. Naming the old component in `[tool.repomatic] include` or `exclude` fails the init; the old config key is ignored with a warning.
- **Breaking:** `repomatic init claude` is renamed `repomatic init agent`, and its destination follows `[tool.repomatic] agent.location` (defaulting per `[tool.repomatic.flavor] agent`) rather than a fixed root-level `claude.md`, reaching instructions kept as `AGENTS.md` or outside the root.
- **Breaking:** the `runner-images` command, its workflow job and its `[tool.repomatic] runner-images` config key are gone, along with the issue they maintained; `sync-runner-images` closes that issue on its first run.
- **Breaking:** the Cloudflare Pages deploy needs only `CLOUDFLARE_API_TOKEN`: a token scoped to `Cloudflare Pages: Edit` resolves its own account, so `CLOUDFLARE_ACCOUNT_ID` becomes an override for a credential spanning several accounts; `cloudflare-pages --account-id` prints the identifier for that case.
- **Breaking:** the VirusTotal scan history moves from `docs/assets/virustotal-scans.json` to `virustotal-scans.csv`. The first `scan-virustotal` run after upgrading converts the old JSON on its own; delete the stale `.json` afterwards.
- New `[tool.repomatic] site.deploy` config choosing where the built site publishes: `github-pages`, the default, or `cloudflare-pages` through `wrangler pages deploy`, with `site.cloudflare-project` naming a Pages project that predates the repository.
- New `cloudflare-pages` command reconciling the live Pages project against the declared `site.*` state: `--check`, `--apply`, `--dump`, and `--create` for rebuilding from nothing. Warns a month before the API token expires, which Cloudflare never signals.
- New `cloudflare-pages --attach-domain` serving a project at a custom domain, creating the proxied `CNAME` record the bare API leaves missing.
- New `cloudflare-config-drift` job in the Docs workflow running that check apart from the deploy, so drift is loud without holding up publishing.
- `lint-repo` now fails a committed `_redirects` file that would lose rules to the Cloudflare Pages engine's silent budget accounting, naming each URL a dropped rule leaves dead or silently misredirected.
- `lint-repo` now warns when `wrangler.toml` contradicts the declared Cloudflare Pages project name or compatibility date, and checks a migrated site keeps its GitHub Pages custom domain pointing at the new host so published `github.io` URLs keep redirecting.
- The Cloudflare deploy job now drops files over Direct Upload's 25 MiB per-file limit, naming each in the log, instead of failing the whole upload on the first one.
- The Docs workflow now runs monthly, mirrored into downstream callers: a lapsed Cloudflare token becomes a red run, and link rot surfaces between pushes.
- The Docs workflow no longer publishes Sphinx's parse cache: doctrees now build in the runner's temp directory instead of riding the Pages upload, 118 MB of a 182 MB artifact on an autodoc-heavy project.
- Every setup guide step is rewritten to the actions it asks for; the guide and `lint-repo` now ask about whichever host `site.deploy` names, and the Cloudflare step hands out a pre-filled account-owned token form.
- New `sample-metrics` command recording what forges say about the repositories a project tracks into one committed CSV: star count, newest release or tag, and newest commit, read from GitHub, GitLab and Forgejo instances.
- `sample-metrics` renders the accumulated history as themeable SVG charts, replacing the star-history embeds GitHub's 2026 stargazer restriction broke. Star history recovers from per-star timestamps, archived pages with `--backfill-wayback`, or a star-history.com export with `--import-csv`.
- New `[tool.repomatic.metrics] charts` option `scale = "logarithmic"`, measuring the vertical axis in powers of ten so series orders of magnitude apart stay legible on one chart.
- New opt-in `metrics.yaml` workflow running the sampler weekly and committing its store. Enable with `[tool.repomatic] metrics.sync = true` and declare the repositories to follow in `[tool.repomatic.metrics] subjects`.
- New `sync-runner-images` command and weekly job opening a pull request that moves a deprecated runner image onto its successor, or probes a strictly newer one as `continue-on-error`. Decline a proposal for good with `[tool.repomatic.sync-runner-images] ignore`.
- New `job-timings` command reporting median whole-job wall-clock per runner image, read from recent successful runs.
- `lint-deps` now warns about a dependency floor comment running past `[tool.repomatic] lint-deps.comment-word-threshold` words, 40 by default.
- New `lint-anchors` command checking every authored same-page fragment link against the anchors the built site actually carries, run by the Docs workflow before each deploy.
- New `pr-body` and `pr-sync` option `--template-arg-file KEY=PATH`, reading a template value from a file for a value with no ceiling on its size.
- New `git-commit-push` option `--all-changes`, staging everything the working tree carries instead of a named path list.
- New bundled `repomatic-test-matrix` skill deciding which Python versions, operating systems and runner images earn a test-matrix cell.
- Bundled guidance moves its release-repair, label-retirement and test-matrix procedures out of `claude.md` and into the skills that run them, leaving the always-loaded file carrying rules rather than checklists.
- The bundled `repomatic-ship` skill now names all three shapes an unanswered hardware-key signing prompt produces, treating a silent hang as a missed prompt rather than a slow command.
- The bundled `sphinx-docs` agent's page roster gains the `plugin`, `commit-messages` and `history` pages.
- The release PR's unshippable-dependency warning is now a single line naming each package, each linked to the line declaring it, instead of a paragraph and a four-column table.
- The binaries catalog now leaves the VirusTotal cell empty unless a scan record backs it, instead of linking every binary to an analysis page that was never created.
- The bundled `[tool.typos]` config now accepts `PNGs` and `PATCHed`, which typos otherwise splits and rewrites to `ONGs` and `PATCHead`.
- `repomatic init` no longer drops the comment documenting a bundled template's first key: six of the nine templates were losing their opening comment, the `[tool.typos]` proper-noun map among them.
- Fix `ci-status --help` collapsing everything after its first example into one garbled line.
- `update-dep-graph` now reads the root's direct dependencies from `uv.lock`: uv's SBOM export promoted a dependency-group package to a primary dependency whenever an extra pulled it in transitively.
- New Cloudflare Pages documentation page covering Direct Upload, token scoping and rotation, the drift check, and the redirects engine's undocumented accounting. It opens on a runbook taking a bare domain name to a published site in seven commands.
- This project's documentation moves to [repomatic.net](https://repomatic.net), and its links move with it: every reference now names the extensionless URL Cloudflare Pages serves. The old `kdeldycke.github.io/repomatic` addresses keep redirecting.

## [`7.12.1` (2026-08-15)](https://github.com/kdeldycke/repomatic/compare/v7.12.0...v7.12.1)

> [!NOTE]
> `7.12.1` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.12.1/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.12.1).

- New `[tool.repomatic] sphinx.builder` config choosing the Sphinx builder the Docs workflow deploys, so a project can publish extension-less URLs with `dirhtml`.
- The bundled `repomatic-ship` skill now reads a green CI run as stale when supersession cancelled every run between it and `HEAD`, and ships a release's own reflection findings in that same release.
- Bundled guidance now requires a duration baseline and per-job timestamps before calling a CI run hung, and `repomatic-ship` no longer holds a green release waiting for a binary build.
- Fix stale guidance in the bundled agents and skills: the `update-docs` job credited to the wrong workflow, Furo logo and OpenGraph settings contradicting a working configuration, and a `repomatic` invocation that fails outside the canonical repository.
- New `repomatic init claude` component projecting the audience-tagged sections of the bundled `claude.md` into a repository, leaving every section that repository wrote for itself untouched.
- Bundled guidance now declares which repositories each `claude.md` section applies to, and documents what a repository consuming repomatic owns: its workflow content, its pin, and its configuration.
- The bundled `repomatic-audit` skill now reads those tags to tell a synced section from a repository's own, instead of classifying each one by hand.
- Fix two stale claims in the bundled guidance: the workflow permissions contract is generated rather than hand-written, and PAT-gated `lint-repo` checks report as skipped rather than failing the job.

## [`7.12.0` (2026-08-14)](https://github.com/kdeldycke/repomatic/compare/v7.11.0...v7.12.0)

> [!NOTE]
> `7.12.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.12.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.12.0).

- New `ci-status` command reporting each workflow's latest run and which of its failing jobs gate a merge, read from jobs rather than run conclusions.
- New `repomatic run <tool> --verify` reporting which files a formatter would rewrite, without touching the working tree.
- `repomatic run` now resolves a tool's targets itself when given no arguments, and skips a tool with no matching file instead of invoking it pathless.
- New repeatable `pr-sync --add-path` option limiting what the pull request commits to a git pathspec list.
- `lint-deps` now warns about declarations departing from version policy: upper bounds, missing floors, unsorted lists, misplaced type stubs, uncommented floors. Disabled with `--no-policy`.
- `lint-deps` now names the `lint-deps.allow` exemption in the remedy it prints for a git source.
- `sync-workflow-pins` now backfills a missing `--exclude-newer-package` exemption on a run that moves no version, instead of computing the splice and discarding it.
- `lint-repo` now fails when an inline upstream pin resolving under a cooldown carries no `--exclude-newer-package` exemption, which takes every `needs: metadata` job down with it.
- `lint-repo` now warns when an `astral-sh/setup-uv` step declares no `version:` input, or when steps across the repository pin more than one uv version.
- `lint-repo` now fails, and `repomatic init` now warns, when a workflow asks `repomatic metadata` for a key that no longer exists.
- `lint-repo` now warns when a Sphinx project's GitHub website field differs from the documentation URL declared in `[project.urls]`.
- `lint-changelog` now warns about a released section holding no entry.
- `runner-images` now watches every image the workflows name literally, not just the curated test axes.
- A bare `repomatic init` now re-syncs a tool config the repository already carries, so `[tool.typos]`, `[tool.uv]` and `[tool.bumpversion]` follow the bundled template once adopted.
- Every job now caps its runtime with `timeout-minutes`, so a hung job frees its runner in minutes instead of the platform's 6-hour ceiling. Downstream callers inherit the caps.
- The Docs workflow now triggers on `readme.*.md`, so a push touching only a translated readme no longer skips link checking.
- `repomatic run actionlint` now ships a bundled config declaring the `ubuntu-26.04` runner labels actionlint `1.7.12` predates.
- The bundled `lychee.toml` now excludes `bitdefender.com`, `npmjs.com`, `star-history.com` and `githubstatus.com`, which answer bots with 403, 405 or JavaScript rather than a link.
- `cancel-runs` now spares a run whose head commit carries `[changelog] Release`, so a sweep of the default branch cannot kill a release matrix.
- Fix `gh` re-downloading on every command instead of once per version: a binary nested in an archive subdirectory was stored under one cache key and looked up under another.
- Fix `repomatic init` realigning a workflow's inline `repomatic==X.Y.Z` pin without the cooldown exemption beside it, leaving a command that cannot resolve the version just written.
- Fix `audit --fix` dirtying `uv.lock` with a cooldown-override record when no upgrade was reachable, which opened a `fix-vulnerable-deps` pull request carrying no fix.
- Fix `repomatic init` restyling a locally added array item when it re-syncs a tool config, which had `sync-repomatic` and `format-pyproject` endlessly opening pull requests undoing each other.
- A formatter exiting with its rewrite status while leaving every target unchanged is now reported as a crash, instead of passing for a successful reformat that never happened.
- Fix stale guidance across the bundled skills: wrong `[tool.repomatic.workflow]` key names, wrong workflow and job names for `lint-deps` and `lint-changelog`, which tools a bundled default actually covers, and downstream audits comparing against `main` rather than the adopted release.
- Fix the bundled `babysit-ci` skill classifying a CI job by a leading `✅`, which dropped every required job whose name carries no stability glyph from the failures it collects.

## [`7.11.0` (2026-08-13)](https://github.com/kdeldycke/repomatic/compare/v7.10.0...v7.11.0)

> [!NOTE]
> `7.11.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.11.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.11.0).

- **Breaking:** `labels.content-rules` and `labels.file-rules` are now tables mapping each label to its patterns, like `"📚 docs" = ["docs/**"]`. The array-of-tables form and its `actions/labeler` v5 matcher schema are gone; an un-migrated config is ignored with a warning.
- **Breaking:** the `file-labeller` and `content-labeller` jobs merged into a single `apply-labels` job. Update any required check or `needs:` edge naming them.
- **Breaking:** `repomatic init` and `repomatic workflow lint` take `--upstream-repo` for the upstream toolkit; `--repo` now means the `owner/name` slug everywhere, including on `sync-labels`.
- New `pr-sync` command replacing `peter-evans/create-pull-request` in every job: opens, refreshes or retires an automation PR from one `--template` flag. Its PR closes even when the job's `if:` gate skips the rest of the step.
- New `lock-threads` command replacing `dessant/lock-threads` in the autolock job. It skips threads carrying the `🤖 ci` label, so an issue repomatic maintains is no longer locked out of reopening when its condition recurs.
- New `apply-labels` command replacing `actions/labeler` and `github/issue-labeler` in the labeller job. A rule's entry overrides the bundled default for that label, and an empty list disables it.
- The debug job's context dump no longer runs `crazy-max/ghaction-dump-context`, and no longer installs `cgroup-tools` and `cpuid` to read them. It now reports the kernel, disk, CPU and memory of every runner using only what the image already ships.
- A bare content pattern is now a keyword, matched case-insensitively on word boundaries, so `"🐛 bug" = ["bug", "error"]` works as written; the `/…/flags` form passes a regex through. Keyword lists used to be AND-joined and never fired.
- `repomatic init labels` no longer writes `.github/labeller-content-based.yaml` or `.github/labeller-file-based.yaml`: the default rules live in the package, and `repomatic init` now prunes an unmodified committed copy automatically. Move customizations to `[tool.repomatic.labels]`; a hand-edited copy is left for review instead of deleted.
- The `sponsor-label` command now applies the `💖 sponsor` label the registry defines, instead of a plural variant that exists in no repository and failed every labelling attempt.
- `pr-sync` now clears a conversation lock standing in the way of retiring a stale automation PR, instead of dying on the refused close comment.
- `sync-labels` now hands labelmaker the canonical token (`REPOMATIC_PAT`, then `GH_TOKEN`, then `GITHUB_TOKEN`), so an environment carrying only the PAT syncs authenticated.
- Every re-lock (`sync-dep-sources`, `audit --fix`) now passes the project's own `[tool.uv] exclude-newer` explicitly, so CI's ambient `UV_EXCLUDE_NEWER` can no longer retime the lock.
- `lint-repo` now runs the branch-ruleset and immutable-releases checks it already defined but never invoked.
- `apply-labels` no longer applies `💖 sponsor` from the words "funding" or "sponsor", or from a pull request touching `.github/funding.yml`: only `sponsor-label` sets it, from actual sponsorship.
- Every `gh` call now runs the registry-pinned, checksum-verified binary, falling back to `$PATH` with a warning when it cannot be installed.
- Test jobs running an unreleased Python are now titled `py3.15-dev`, so a `continue-on-error` cell states why it is allowed to fail.

## [`7.10.0` (2026-08-12)](https://github.com/kdeldycke/repomatic/compare/v7.9.0...v7.10.0)

> [!NOTE]
> `7.10.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.10.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.10.0).

- **Breaking:** the `update-dep-graph` job moved from `autofix.yaml` into the release engine, its only firing moment being a release push. A required check or `needs:` edge naming it under Autofix must follow.
- **Breaking:** manual version-bump commits now read `` [changelog] Bump minor version to `vX.Y.0` ``: every version-machinery commit carries the `[changelog] ` prefix, and anything matching the old unprefixed titles must follow.
- **Breaking:** the default test matrix moved to `ubuntu-26.04-arm` and `ubuntu-26.04`, retiring `ubuntu-slim`: every job now runs on a test-matrix runner. Pin the old images back with `test-matrix.replace.os = { "ubuntu-26.04-arm" = "ubuntu-24.04-arm" }`.
- **Breaking:** a report emitted with `--output-format github-actions` now travels as a file: the step output is named `<key>_file` and holds a path, so a large report reaches a PR body intact. A workflow reading `steps.<id>.outputs.diff_table` must read `.diff_table_file` instead.
- New `lint-deps` command and release-lane job, blocking a release whose dependencies do not all resolve from PyPI: git branches, forks, local paths, direct URLs and private indexes. Exempt a package with `[tool.repomatic] lint-deps.allow`.
- New `runner-images` job and CLI command, opening an issue that lists GitHub's open runner-image announcements and flags the ones retiring an image the repo runs on. Opt out with `runner-images = false`.
- New `is_python_package` metadata key. `sync-bumpversion` now gates on it instead of `is_python_project`, so the job no longer opens `[tool.bumpversion]` PRs against a uv virtual project (`[tool.uv] package = false`).
- New `--prefix-file` option on `pr-body`, and a matching `GHA_PR_BODY_PREFIX_FILE` variable, reading the body prefix from a file.
- Autofix jobs no longer run on version-bump pushes, which only re-checked machine-generated commits; drift stays covered by the next push and the weekly sweep.
- `repomatic init` no longer writes the running version's workflow content beside a pin the cooldown held back: a repository that already carries workflows keeps them untouched until the release is adopted.
- The `repomatic-ship` skill now reconciles bundled skills and agents as a third pass, judges a false-positive autofix PR against current `main`, and distinguishes a superseded intra-cycle measurement from a genuine contradiction.
- macOS Nuitka builds now hit their compile cache: ccache hashes paths relative to the runner root (`base_dir`), so uv's randomly-named cache path no longer changes the hashed compiler arguments every run.
- The tool runner now retries a download up to 3 times on transient network failures, instead of failing the job on a one-off TLS or truncation error.
- Standalone binary tests now run for every healthy target when a sibling build fails, instead of being skipped wholesale.
- Oversized step outputs are trimmed instead of killing the step that reads them with `Argument list too long`.
- The setup guide issue now reopens when Actions SHA pinning is turned off, instead of closing while reporting every repository setting complete.

## [`7.9.0` (2026-08-10)](https://github.com/kdeldycke/repomatic/compare/v7.8.0...v7.9.0)

> [!NOTE]
> `7.9.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.9.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.9.0).

- **Breaking:** `REPOMATIC_PAT` now requires `Administration: Read-only`, and `lint-repo` fails without it. Regenerate the token with the setup guide's pre-filled link; steps that cannot be verified now say so instead of vanishing.
- New `[tool.repomatic] nuitka.dev-targets` option: an ordinary push now compiles binaries only for a canary subset, `["linux-arm64"]` by default. Release commits, a new weekly schedule and manual dispatches build the full 6-target fleet.
- `lint-repo` now also verifies versionless `releases/latest/download` URLs in `docs/install.md`, catching a renamed asset that leaves the guide pointing at a 404.
- `sync-workflow-pins` now walks `npx pkg@1.2.3` version literals forward, not just `npm install` and `uvx` pins.
- `repomatic init` now realigns a workflow's inline `repomatic==X.Y.Z` literal onto the pin it writes into the `uses:` refs, in either direction.
- Nuitka compile caches now persist across runs, so a warm build skips most of the C compilation. Release commits and macOS builds opt out, so no published binary is influenced by cached objects.
- Compile, binary-test and VirusTotal-scan jobs now carry execution timeouts, so a hung job frees its runner slot instead of squatting it for 6 hours.
- Scheduled and manually dispatched release runs get their own concurrency group, so a later push no longer cancels them mid-build.
- Binary self-tests on non-release pushes now run inside the compile job; the standalone per-target test jobs run on release commits only.
- `sync-gitignore` no longer discards rules added by hand to the committed `.gitignore`: it refuses to write when the rebuild would lose one, naming the rules. New `--drop-orphans` flag confirms an intended loss.
- The setup guide no longer asks a uv virtual project to register a PyPI Trusted Publisher, and `lint-repo` no longer checks one: both now gate on whether the project builds a distributable.
- Fix the broken-links issue never being filed: `docs.yaml` ran lychee through `xargs`, which reported its "broken links found" exit status as a crash.
- A `Bad credentials` 401 now fails immediately instead of retrying a token that cannot recover, so a revoked `REPOMATIC_PAT` reports itself plainly rather than as a chain of unrelated check failures.
- New [Nuitka compilation guide](https://kdeldycke.github.io/repomatic/nuitka.html) covering build targets, fleet cadence, compile caching, the LTO stance, and upstream workarounds.
- New *Build backends* section in the packaging guide, covering the `[tool.setuptools]` package-discovery shim a distribution needs when it builds a `uv-build` project with setuptools.
- The documentation sidebar logo now follows Furo's light and dark toggle, so the wordmark no longer renders near-black against the dark theme.

## [`7.8.0` (2026-08-09)](https://github.com/kdeldycke/repomatic/compare/v7.7.0...v7.8.0)

> [!NOTE]
> `7.8.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.8.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.8.0).

- **Breaking:** the Codecov integration is removed, along with the `codecov` component, its `.github/codecov.yaml`, and the `coverage_cells` metadata key. `repomatic init` prunes an untouched orphaned config; delete the `CODECOV_TOKEN` secret and coverage badge by hand.
- **Breaking:** attestation bundles now carry the full filename of the asset they attest, so `repomatic-manpages.attestation.json` becomes `repomatic-manpages.tar.gz.attestation.json`. A repository declaring one extra asset gets `<filename>.attestation.json` in place of `<package-name>-extra-assets.attestation.json`.
- New `pack-attestation` command names an attestation bundle after the asset it attests and prints the release upload list.
- New `coverage` component: `repomatic init coverage` writes a `[tool.coverage]` section carrying branch coverage, report precision and a `report.fail_under` ratchet, shipped disabled.
- `lint-repo` now warns when a release download URL in `docs/install.md` names a file its release does not carry.
- The bundled pytest config drops `--cov-branch` and `--cov-precision` from `addopts`, now carried by the `coverage` component. Existing `[tool.pytest]` sections are left alone; run `repomatic init coverage` to pick the settings back up.
- The release lane's `publish-release` job now checks out the repository, so uploading binaries to the release no longer fails with `Failed to spawn: repomatic`. `7.7.0` shipped with no standalone executables because of it.
- `lint-changelog` re-confirms a release live before dropping its availability admonition, so a day-old cache no longer reports a just-published version as missing.
- The readme's logo is now an absolute URL, so it renders on the PyPI project page instead of 404ing.
- The install guide's executable table points at the last release that carries binaries, instead of a version whose upload lane failed.

## [`7.7.0` (2026-08-09)](https://github.com/kdeldycke/repomatic/compare/v7.6.0...v7.7.0)

> [!NOTE]
> `7.7.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.7.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.7.0).

- **Breaking:** drop the `check-version` command: nothing invoked it, and workflows read the `minor_bump_allowed` and `major_bump_allowed` metadata keys instead.
- **Breaking:** drop the `clean-unmodified-configs` command, superseded by `repomatic init --delete-unmodified`.
- **Breaking:** `repomatic metadata` no longer emits the `toml_files`, `changelog_bullet_word_threshold`, `nuitka_enabled` and `nuitka_nofollow_imports` keys. No workflow consumed them; the three config fields are read directly by their subcommands.
- New `github-housekeeping` skill backfills and curates labels and milestones across a repository's full issue and PR history: taxonomy design, cache-backed bulk classification with review gates, AI-slop detection from closed-without-comment signals, and milestone assignment by changelog, git-tag, and release-date archaeology.
- New `pack-binaries` command materializes the versionless binary aliases and prints the release upload list, replacing the release engine's shell loop: the asset naming convention now has one Python definition, shared with the install-guide freeze.
- New `--default-branch` option on the `changelog` command, so a repository whose default branch is not `main` gets a comparison URL that round-trips through the release freeze.
- `init` no longer writes the release lane (`changelog.md`, `changelog.yaml`, `release.yaml`, the PyPI publish action) into a uv virtual project (`[tool.uv] package = false`). Dependency locking, coverage and test tooling still apply.
- `init` now lists each `awesome-template` file it writes instead of one summary line, and `init labels` no longer reports its regenerated files as unmodified configs to clean up.
- Rename the Claude Code plugin release asset to `repomatic-claude-plugin.zip`, as `repomatic-plugin.zip` read as a plugin for repomatic. `/plugin install` is unaffected.
- Attestation bundles are now named after the asset they cover (`repomatic-manpages.attestation.json`) rather than the job that produced them, so the eight binary bundles no longer overwrite each other down to a single file.
- The VirusTotal detections chart now pins its CDN script with a Subresource Integrity digest, so a tampered copy is refused by the browser.
- `sync-workflow-pins` now splices the `--exclude-newer-package` cooldown exemption beside the inline `repomatic==X.Y.Z` pin it realigns, in the single spelling the release freeze writes and the post-release unfreeze recognizes.
- The changelog's `[!CAUTION]` admonition for a yanked release now quotes the reason PyPI recorded for the yank, when there is one.
- Changelog links are discovered under any capitalization of the PyPI `project_urls` key, matching how source URLs were already resolved.
- PyPI release lookups order same-day publications by PEP 440, so `1.10.0` is no longer ranked below `1.9.0`.
- Dependency-update PR bodies omit the version comparison link when the upstream repository publishes no matching tags, instead of linking to a 404.
- `format-images` now installs and verifies its `oxipng` binary once per run instead of once per optimized image.
- Registry binary downloads and `update-checksums` now carry a stall timeout, and `update-checksums` rejects truncated bodies instead of recording their digest as the new canonical checksum.
- GitHub token validation now times out instead of hanging forever when the API is unreachable.
- The `zsh_files` metadata key now lists only shell scripts whose shebang names zsh, so a bash `.sh` file is no longer linted as Zsh.
- `repomatic metadata` no longer aborts on a src-layout project: a Nuitka entry point with no module file at the repository root is skipped with a warning.
- `lint-repo` now reports an unreadable rulesets API as a skipped branch-protection check rather than a failed one.
- The broken-links issue no longer claims broken links when lychee itself failed to run.
- The release freeze now warns when it finds no changelog section for the version being released, instead of silently doing nothing.
- `lint-changelog --fix` now exits non-zero when it could not repair every problem it reported, instead of reporting success as soon as any one fix landed.
- `lint-changelog --fix` no longer stamps an undatable orphaned version with a `0000-00-00` placeholder date, and files a datable one in order even when every existing heading is a `.devN` development section.
- `sync-uv-lock` parses `uv.lock` once per phase instead of once per lookup, cutting several hundred milliseconds off each run.
- Fix downstream tool caches frozen at their first write: the reusable workflows' cache keys hashed a file that only exists upstream. Keys now rotate with the reusable workflow's own commit SHA.
- Fix `init` misreading a thin caller's trailing comment or odd-indented job line as extra downstream jobs, which silently flipped the file onto the explicit-permissions contract or duplicated the managed job's tail below the regenerated lanes.
- Fix `init` mishandling a consumer's extra release jobs: the extra `needs:` edges declared on the `release` lane were dropped, and a blank line accumulated above the jobs on every sync.
- Fix `init --output-dir` scanning the current directory for unmodified configs, which made `--delete-unmodified` act on the wrong tree.
- Fix the generated `release.yaml` emitting a bare `needs:` (which GitHub rejects at startup) when every canonical edge is filtered out.
- Fix a `[tool.repomatic.workflow] paths` override emitting entries like `**/*.py` unquoted when the canonical block held no quoted entry to copy, which parsed as a YAML alias and left the workflow silently ignored.
- Fix `repomatic metadata` crashing on a repository carrying a tag the version parser refuses, like `v1.2.3_hotfix`.
- Fix `sync-action-pins` and `sync-workflow-pins` silently reverting each other's edits when one `sync-deps` run bumps both kinds of pin in the same workflow file.
- Fix a mid-resolve failure of `sync-uv-lock` leaving synced policy pins beside a stale lockfile for the CI job to commit: the project is now restored to its pre-run state on any error.
- Fix `sync-mailmap` crashing with `UnboundLocalError` on a repository that has no `.mailmap` yet, the exact bootstrap its default `--create-if-missing` advertises.
- Fix the sponsor labeller treating an empty `pull_request` event payload as a pull request.
- Fix issue-filing jobs failing to record a new issue when `gh` prints a notice above the issue URL.
- Fix `update-dep-graph` failing on Windows when a dependency's SBOM metadata contains non-ASCII characters.
- Fix `cache clean` scoping: `--namespace` no longer wipes binaries and tool configs, `--tool` no longer wipes HTTP responses, and `--max-age` now applies to cached configs instead of deleting them all.
- Fix `repomatic run mypy` aborting with `Unable to find lockfile` in a repository without a `uv.lock`: the tool now runs in an isolated, cooldown-gated environment when there is no lockfile to freeze.
- Fix binary tools executing a just-deleted staging copy when the cache write is lost (Docker overlay runners) or the cache root is unwritable: the fallback copy now survives for the whole process.
- Fix the published plugin manifest declaring the post-release `.devN` version rather than the release it ships with.
- Fix image optimization leaving a `.bak` file in the working tree when interrupted.

## [`7.6.0` (2026-08-08)](https://github.com/kdeldycke/repomatic/compare/v7.5.0...v7.6.0)

> [!NOTE]
> `7.6.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.6.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.6.0).

- **Breaking:** the `labels` component is now ephemeral: `labels.toml` and the two labeller YAMLs are staged only when named explicitly (`repomatic init labels`). A repository that committed them sees them reported as excluded files on disk, removable with `init --delete-excluded`.
- New `fix-awesome-toc` command deletes the table-of-contents entries awesome-lint forbids from `readme.md` and every `readme.{lang}.md` beside it, matching translated sections by position rather than by their English name.
- The bundled skills and agents are now published as a Claude Code plugin: `/plugin marketplace add kdeldycke/repomatic` then `/plugin install repomatic@kdeldycke`. Needs Claude Code 2.1.224 or later. Addresses [#2378](https://github.com/kdeldycke/repomatic/issues/2378).
- New `pack-plugin` command builds the attested `repomatic-plugin.zip` asset every GitHub release now carries, with the marketplace URL pinned to the release tag.
- New `init plugin` component merges the plugin's marketplace and enablement keys into a repository's `.claude/settings.json`, leaving every other setting untouched. New `[tool.repomatic] settings.location` moves the destination.
- `lint-repo` now checks a repository's own `pr-body --template-file` templates: they belong in `.github/pr-templates/`, must exist, and must carry a `title` and a bare `footer: false`.
- A failed `extra-assets` job now leaves the GitHub release as a draft instead of publishing it without the declared assets. A skipped job still publishes, so repositories declaring no extra assets are unaffected.
- `sync-labels` now exports to a scratch directory instead of the repository root, so it no longer leaves three untracked files behind. Both committed and downloaded `extra-labels/` files are applied, a download shadowing a committed file of the same name.
- The generated downstream `release.yaml` now carries the canonical deny-by-default `permissions: {}`, so a consumer job appended below the managed lanes no longer runs with the repository's default token scopes.
- The generated `release.yaml` keeps the extra `needs:` edges a consumer declares on its `release` lane, so a caller-side asset build can gate the engine. Edges naming a managed lane, a vanished job, or an upstream-only job are still dropped.
- Fix `init` downgrading the upstream `uses:` pins of a repository that adopted a release still inside the `minimum-release-age` window. The cooldown now gates adoptions only, and a rollback to an older repomatic is honored.
- `init` no longer closes with "commit the generated files and push" on a run that produced nothing but ephemeral output.
- Fix the broken-links and setup-guide jobs dying on a recurring issue that the `autolock` workflow had locked. A conversation lock blocking a close or reopen comment is now cleared and the write retried.
- Fix `repomatic run` finding no binary on a Linux distribution `extra-platforms` cannot name, which broke every registry tool inside the AlmaLinux-based manylinux build container.
- Fix a crash when `pyproject.toml` is removed while being read, which now falls back to an empty configuration as documented.
- Re-lock `uv.lock` in the release freeze commit, so a release no longer ships with its version ahead of its own lock entry. The desync made the Windows binary builds fail.

## [`7.5.0` (2026-08-07)](https://github.com/kdeldycke/repomatic/compare/v7.4.1...v7.5.0)

> [!NOTE]
> `7.5.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.5.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.5.0).

- **Breaking:** bundled skills drop `model` and `disable-model-invocation`, so every skill is now model-invocable and runs on the session model. The recommended model moved to the spec's `compatibility` field.
- **Breaking:** workflows now run the CLI from `uv.lock` with `uv run --frozen` instead of `uvx --from .`, so installs are hash-verified. The release freeze still pins downstream to `uvx 'repomatic==X.Y.Z'`.
- `minimum-release-age` now defaults to `1 week` (was `8 days`) and `[tool.uv] exclude-newer` tracks it, closing the band where `uv.lock` could pin a version CI then refused to install.
- Reject a dependency floor naming a release still inside the cooldown window, which would ship a package that downstream repos and `uvx` users cannot resolve.
- Fix the `sync-*` updaters adopting a release published on the cutoff day itself, which uv then refused to resolve because it applies the window to the hour rather than the day.
- `sync-workflow-pins` now warns when a pin already in the tree sits inside the cooldown, instead of only judging the version it is about to write.
- A `lint-repo` check that cannot read its GitHub API response now reports one "could not query API" outcome instead of separate unreachable-API and unparsable-JSON messages.
- Fix `prepare-release` and `sync-github-releases` reading `./changelog.md` instead of the configured `changelog.location`.
- Fix a PR body template's `footer: false` being ignored, appending the attribution footer to a template that opted out of it.
- Fix template and skill frontmatter truncating at a value that embeds `---`, dropping every field below it.
- Trim the hand-maintained example dumps from `metadata`'s module and `nuitka_matrix` docstrings, which had drifted from the values they claimed to show.
- Fix docstrings where a brace placeholder against a closing backtick rendered as a spurious role, swallowing the prose after it.
- Every workflow now gates package installs behind the `minimum-release-age` cooldown, so no `uvx`, `uv pip install`, `npm install` or `npx` resolves a release published inside the window.
- A thin caller carrying extra downstream jobs now gets a top-level `permissions: {}`, and on its managed job the union of the scopes the reusable workflow's jobs declare. Callers with no extra jobs are untouched.
- `astral-sh/setup-uv` steps now pin the uv version, bumped by `sync-workflow-pins` once a release clears the cooldown, instead of installing the newest build satisfying `required-version`.
- `repomatic run mdformat` provisions its own `shfmt` at the registry-pinned version, so formatting shell blocks in Markdown no longer needs a system `shfmt`.
- New `path_tools` field on a tool spec, naming registry tools whose binary must be on `PATH` while it runs.
- Fix `repomatic run mdformat` aborting on Windows ARM64, where `shfmt` publishes no binary: a companion missing for the platform is now skipped with a warning.
- Fix the macOS binary builds, which crashed in code signing once skills joined the bundled data: an `--include-data-dir` source holding symlinks is now staged symlink-free. Reported upstream as [Nuitka/Nuitka#3994](https://github.com/Nuitka/Nuitka/issues/3994).
- The `format-markdown` job drops back to the lean `ubuntu-slim` runner, and its awesome-list fixup uses `sed` instead of `gawk`.
- `apt-get` replaces `apt` in every workflow step, with `--no-install-recommends` throughout.
- Add `gh` to the `repomatic run` registry. The release engine's attestation check now uses it instead of adding GitHub's RPM repository to the build container and installing an unpinned `gh`.
- A tool's `strip_components` accepts a per-platform mapping, like `archive_format` already did.
- Add `oxipng` to the `repomatic run` registry, bumped to `10.1.1`. `format-images` now uses the pinned, checksum-verified build instead of a hand-fetched `.deb` installed with `dpkg`.
- Dependency-updater reports now close on the `Held back by cooldown` section, below `Cooldown bypasses`, so a PR opens on what the run changed instead of what it left alone.
- `sync-tool-versions` leaves `autofix.yaml` for a new upstream-only `self-maintenance.yaml`, and polls daily instead of weekly. Downstream `autofix.yaml` loses the four steps it could never run.
- `sync-tool-versions` now also bumps the packages pinned alongside a tool in its `uvx` environment, like mdformat's plugin set, reporting them like every other row.
- Fix `get_source_url` returning a bug-tracker or changelog sub-path instead of the repository root, and matching `project_urls` keys case-sensitively.
- The bundled ruff config sets `output-prefer-rule-codes`, so diagnostics report `ISC004` instead of `implicit-string-concatenation-in-collection-literal`. Requires ruff `0.16.1`.
- `repomatic init` holds the derived upstream workflow pin back to the newest release past the `minimum-release-age` cooldown; `--no-cooldown` pins the running version immediately.
- Commands honoring `--output` now log their destination uniformly, always naming what is written instead of mixing `Save updated results to` and a subject-less `Write to`.
- Align bundled skills with the [Agent Skills specification](https://agentskills.io/specification): `babysit-ci` gains its required `name` field, and `allowed-tools` moves to the spec's space-separated form.
- Skills are now installed as whole folders, so one can ship the spec's optional `scripts/`, `references/` and `assets/` directories alongside its `SKILL.md`.
- Add `[tool.repomatic.flavor]` with `agent` and `ci` keys, declaring the ecosystems a repository targets. Values are [extra-platforms](https://github.com/kdeldycke/extra-platforms) trait IDs.
- `[tool.repomatic.labels.extra]` entries now carry `labelmaker`'s full per-label specification, adding `rename-from` in-place renames, multi-color lists, and the `create`, `update`, `enforce-case` and `on-rename-clash` knobs. An unknown field now warns instead of being dropped silently.
- New `release-assets` filename list in `[tool.repomatic]`: each named asset is built by a caller-side job, attested like the compiled binaries, and attached to the release draft before publication locks it.
- The man-page tarball is now attested like the compiled binaries, with its sigstore bundle attached as a `manpages.attestation.json` release asset.
- `skills.location` and `agents.location` now default to the layout of the configured `flavor.agent`, and still win when set explicitly.
- `repomatic run mdformat` drops the `mdformat-ruff` plugin and its separate ruff pin, and the bundled ruff config drops `extend-include`: ruff formats fenced Python blocks in Markdown on its own.
- Teach the `repomatic-ship` and `babysit-ci` skills to act on the first failing CI job instead of waiting out full matrices, pay down pre-existing and `⁉️`-probe test debt before the first push, and hold prose-only pushes while binary matrices drain.
- Chart the `/repomatic-ship` convergence loop (first-failing-job fixes, push timing, debt paydown) on the skills docs page.
- Re-base the release PR onto the current `main` HEAD after every build by also running `prepare-release` on `workflow_run`, so a reconciliation commit that misses `changelog.yaml`'s `paths:` filter no longer leaves the PR stale.
- `/repomatic-topics` pre-approves the `Agent` tool instead of the retired `Task` name.
- Add a `history` documentation page retracing the project from its 2021 reusable-workflow origins through the `gha-utils` CLI to the `repomatic` rename.
- Recenter the readme and the workflows page on the CLI-first design: workflows only trigger CLI commands, with local-run examples and links to the standalone binaries and history pages.
- Document Agent Skills spec conformance, and `argument-hint` as the single accepted deviation, on the skills documentation page.
- Correct the readme and benchmark page: both carried stale reusable-workflow counts, and listed `jpegoptim` among the tools `repomatic run` manages when it never was.

## [`7.4.1` (2026-08-01)](https://github.com/kdeldycke/repomatic/compare/v7.4.0...v7.4.1)

> [!NOTE]
> `7.4.1` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.4.1/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.4.1).

- Add two review links to the release PR's `How-to release` checklist: the draft dev pre-release and the full changes against `main`.
- Teach the `repomatic-ship` pre-push gate to read the latest conclusive ancestor CI run when HEAD's own runs are still in-flight, catching a pre-existing platform-gated failure before the first push.
- Lower the uv `required-version` floor from `>=0.12` to `>=0.11.15`, the actual resolver minimum.
- Extend the `uvx` script-equals-package guard to the `pipx run <script>` install check, so `📦 Package install` no longer fails permanently for projects whose CLI script differs from their package name.

## [`7.4.0` (2026-07-31)](https://github.com/kdeldycke/repomatic/compare/v7.3.1...v7.4.0)

> [!NOTE]
> `7.4.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.4.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.4.0).

- **Breaking:** Rename `update-deps-graph` to `update-dep-graph` across the CLI command, autofix job, PR branch, and body template, aligning with the `dependency-graph` config key. Close any open `update-deps-graph` pull request; the next run reopens it on the new branch.
- **Breaking:** `repomatic init` component selectors are now case-sensitive, validated by the same code path as the `exclude` and `include` configuration entries.
- Lower the compiled-binary OS floors: Linux glibc `2.28`, built and self-tested in `manylinux_2_28` containers (RHEL 8, Debian 10, Ubuntu 20.04 and later), and macOS `11.0` (Apple silicon) / `10.15` (Intel) via uv's embedded python-build-standalone interpreter.
- Enforce each binary's OS floor at build time: `verify-binary` parses ELF, Mach-O and PE headers natively and no longer needs exiftool.
- Keep `tkinter` and its Tcl/Tk stack out of compiled binaries via the new `[tool.repomatic]` `nuitka.nofollow-imports` setting (default `["tkinter"]`, set to `[]` to bundle it).
- Emit man pages for repomatic's own CLI on docs builds and attach a `repomatic-manpages.tar.gz` asset to each release.
- Add `update-docs --check` to report out-of-date self-updating content and exit non-zero without writing, for CI drift detection. The docs update script must accept its own `--check` flag to participate.
- Add a `check_sha_pinning_required` lint check and setup-guide step for GitHub's `sha_pinning_required` Actions setting, the platform-enforced backstop for action SHA pinning.
- Unify the `lint-repo` checks on one tri-state result protocol: skipped checks now print `ℹ` instead of a misleading `✓`.
- Key the CI tool-binary caches on `tool_registry.py` instead of the whole runner module, so engine-only changes stop invalidating cached tools.
- Report `sync-deps` and `update-checksums` progress as a `✓`/`✘` trail with a running tally and a timed summary.
- Warn about unknown `[tool.repomatic]` keys once per project and process, instead of on every configuration re-load.
- Loosen the uv `required-version` pin to a lower bound (`>=0.12`), dropping the per-minor upper cap so uv can update across minors without a manual bump.
- Move the docs link checker from `ubuntu-slim` to `ubuntu-24.04-arm`: the crawl outgrew the slim runner's 15-minute job cap.
- Extend the bundled lychee configuration with generic excludes: GitHub issue-comment fragments, release binary downloads, and DOI-to-Zenodo redirects.
- Declare least-privilege permissions on the canonical `release.yaml`, clearing the workflow `check_workflow_permissions` lint.
- Extend the `check_workflow_permissions` lint to flag a reusable-workflow call inheriting an empty top-level `permissions: {}` without its own grants: the misconfiguration that aborts a run at startup.
- Block install-time scripts and apply the `minimum-release-age` cooldown on every npm install of `awesome-lint`, hardening both the runtime and CI-provisioning paths against supply-chain attacks.
- Surface `uv audit`'s stderr when it exits without emitting JSON, replacing the bare `produced no output` error.
- Keep `metadata` from crashing when git refuses the repository (dubious ownership, unresolvable range): it now logs git's stderr and continues.
- Accept `sur` (macOS Big Sur, Homebrew's `big_sur` bottle tag) as a valid word in the bundled typos configuration, so `fix-typos` stops correcting it to `sure`.
- Document the minimum OS requirement of each binary target, and the distributions it opens execution to, in a new [Minimum OS requirements](https://kdeldycke.github.io/repomatic/binaries.html#minimum-os-requirements) section that downstream binaries pages link to.
- Document how to verify a downloaded binary's build-provenance attestation with `gh attestation verify` on the installation page.
- Order the installation docs' Python-compatibility table newest-first, so the latest release and Python version read from the upper-left.
- Rename the binaries page chart markers to `binaries-chart`/`binaries-chart-end`, aligning on click-extra's `<!-- name --> / <!-- name-end -->` marker grammar; pages carrying older markers are migrated on their next refresh.
- Fix the click-extra `{matrix}` directive link on the installation page, and realign page octicons with the `sphinx-docs` agent's extended icon registry.
- Emit an absolute `og:image` URL for social previews: `ogp_site_url` now backs `ogp_image` in the docs configuration.
- Pin the install guide's versioned CLI examples (`pkg@X.Y.Z`, `pkg==X.Y.Z`) to the release in the prepare-release freeze step.
- Direct the `babysit-ci` skill to announce its early exit and name the still-unverified `release.yaml` binary run, instead of stopping on a silent idle.
- Harden the `repomatic-ship` skill: forbid detached `Monitor` polling, read the whole unreleased changelog section at invocation, and align every convention description its docs pass corrects.
- Extend the `sphinx-docs` agent and `sphinx-docs-sync` skill: the `{click:run}` `--version` trap, thin-schema combined CLI page, Cloudflare-blocked intersphinx probes, mdformat seed-block collapse, plus release-asset, self-healing-marker, and linkcheck audit guards.
- Note in the `repomatic-ship` skill that changelog released sections are immutable, and that a workflow cache-key line-length fix cannot lift `hashFiles()` into a workflow-level `env:`.

## [`7.3.1` (2026-07-28)](https://github.com/kdeldycke/repomatic/compare/v7.3.0...v7.3.1)

> [!NOTE]
> `7.3.1` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.3.1/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.3.1).

- Refresh the bundled pytest defaults to the canonical configuration: `importlib` import mode, `tests/`-restricted collection, the `once` marker, parallel runs via `pytest-xdist`, and `--cov-report=xml` left to the test workflow's command line.
- Mark the `validate-arch` job of `tests.yaml` as canonical-repository-only: downstream repos drop the job and its `build_targets` metadata field when adapting the workflow.
- Point the `lint-changelog` `not found on PyPI` warning at its remedy: list intentionally-unpublished releases under `[tool.repomatic] abandoned-versions`.
- Fix the post-release re-trigger of `changelog.yaml`: its `workflow_run` filter still watched the pre-emoji `Build & release` workflow name and never fired.
- Fix `lint-changelog --fix` treating a published pre-release (`X.Y.Z.dev0`, `rc`, `alpha`, `beta`) as a missing changelog entry, which inserted a spurious section and rewrote the adjacent release's comparison URL.
- Fix the `update-docs` autofix job opening a duplicate of the `format-pyproject` pull request: it now reformats `pyproject.toml` only when `update-docs` changed it.
- Skip the bare `uvx <script>` invocation of the package-install smoke job when the CLI script is not named after its package.
- Restructure the `repomatic-ship` skill: rules shared by every spawned agent move to a single section, and accumulated incident notes compress into their operative rules.
- Harden the `repomatic-ship` release checks: dispatch `release.yaml` past a content-skipped binary matrix, revert formatter moves whole, read the freeze scope from the regenerated release PR, and verify `{click:run}` blocks against the live CLI.
- Direct the `repomatic-ship` docs pass to advance version samples lagging the released tag up to it.
- Note in the `repomatic-ship` and `babysit-ci` skills that CI log fetches write under `~/.cache/gh` and need the sandbox off.

## [`7.3.0` (2026-07-23)](https://github.com/kdeldycke/repomatic/compare/v7.2.0...v7.3.0)

> [!NOTE]
> `7.3.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.3.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.3.0).

- **Breaking:** Move the MyST docstring toolchain upstream to click-extra, now floored at `8.5`: the `repomatic.myst_docstrings` Sphinx extension becomes `click_extra.sphinx.myst_docstrings` (point `conf.py` at the new module path), and the `convert-to-myst` command becomes `click-extra convert-to-myst`.
- Warn on unknown `[tool.repomatic]` keys through click-extra's schema layer, covering nested tables too; the warning now names keys in snake_case.
- Upload each release binary under a versionless alias, so the stable `releases/latest/download` URLs keep resolving across releases.
- Mark the upstream toolkit's lockstep-aligned pin with a `⛓️ lockstep` docs link in the `sync-workflow-pins` PR table, instead of an empty `Released` cell.
- Add a ⚙️ emoji to the `Configuration` section heading of PR bodies, and swap the `Held back by cooldown` section's 🔜 emoji for ⏸️.
- Disable ruff's `unsafe-fixes` in the bundled defaults, so `--fix` and the autofix workflow only apply semantics-preserving fixes.
- Expose `GITHUB_TOKEN` to the Sphinx linkcheck step of the docs workflow, so a repo's `conf.py` can authenticate its github.com checks via `linkcheck_request_headers`.
- Space out the Windows exiftool install with step-level retries, absorbing Chocolatey community-feed outages that punch through choco's own `--retry-count`.
- Fix the `exclude` and `include` configuration reference to list `agents` among the default-excluded components.
- Exclude `once`-marked tests from every test-matrix cell and run them in a dedicated single-runner `once-tests` job with its own coverage upload.
- Teach the `repomatic-ship` and `babysit-ci` skills that the Nuitka binary matrix only exists on projects enabling `[tool.repomatic] nuitka.enabled`, and how to verify binary-less releases.
- Fix the `repomatic-ship` local-gate tool recipes: pass `biome` and `shfmt` their args forms, and smoke checksum-pinned tools with no matching files via `--version` only.
- Broaden the `repomatic-ship` review scopes: version samples are audited against the last freeze commit's file list, and platform-gated tests are reviewed with the inputs they consume.
- Require the `repomatic-ship` sweep agents to message their final reports to the orchestrator, with one chase on a silent idle.
- Point the changelog over-length warning and the `repomatic-changelog` skill at the canonical entry-length guideline URL, which downstream `CLAUDE.md` copies lack.

## [`7.2.0` (2026-07-16)](https://github.com/kdeldycke/repomatic/compare/v7.1.0...v7.2.0)

> [!NOTE]
> `7.2.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.2.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.2.0).

- **Breaking:** the `release-prep` command is renamed `prepare-release`, matching the job, template, and PR branch it drives.
- **Breaking:** the `version-check` command is renamed `check-version`.
- Add `cancel-runs`: cancels a branch's in-progress and queued workflow runs, replacing the bash block in `cancel-runs.yaml`; run listings now paginate past the first page.
- Add `[tool.repomatic] binaries.sync`: set to `false` to stop the release pipeline from committing the binaries catalog and scan records to the default branch.
- Add `sync-dep-sources`, a fifth `sync-deps` updater: once the release named by a git-tracked dependency's `.dev` floor ships on PyPI, it drops the `[tool.uv.sources]` override, tightens the floor, and freezes the adopted release through the cooldown. Disable with `[tool.repomatic] dep-sources.sync`.
- `Dialect`, `ArchiveFormat`, and `WorkflowFormat` now carry their dispatch as enum methods (`serialize`, `extract`, `write_workflow`).
- Rename cross-module internals to public names: `COMPONENTS_BY_NAME`, `is_source_repo`, `format_released`, `format_upload_date`, `date_to_utc_cutoff`.
- The `sponsor-labeller` job in `labels.yaml` is renamed `sponsor-label`, matching the CLI command it runs.
- Remove the dead `get_default_repo` and `list_open_issues` helpers and the unused `REQUIRED_PAT_PERMISSIONS` constant.
- `update-deps-graph` now keeps only directly-declared dependencies inside the `--group` and `--extra` boxes, renders transitive dependencies as plain ovals, and counts an extra's transitives as depth 2 under `--level`.
- The unsubscribe workflow's GraphQL phase now re-validates each item's staleness client-side and reports the items it holds back.
- The `unsubscribe.yaml` workflow now streams per-thread progress to the job log.
- Generated PR and issue bodies now use `##` section headings, with `Release notes` nested as a `###` subsection; release bodies embedded in dropdowns get their headings demoted below the per-version heading.
- Generated PR bodies drop the boilerplate `Description` section, and the `Workflow metadata` block becomes a compact list led by a `Documentation` link to the job's section of the workflows reference.
- The `Cooldown bypasses` PR section is now a single table: `🧹 cleared:`, `📌 frozen:`, and `🚧 unreleased:` rows with a `Held until` expiry column.
- Diff tables label added and removed packages with `🆕 new:` and `🗑️ removed:` prefixes ahead of the version.
- `sync-action-pins` and `sync-workflow-pins` PR bodies now report an action or package pinned at several versions as a single row spanning from the oldest pin.
- The `update-docs` job now re-formats `pyproject.toml` files with `pyproject-fmt` after running the project's update script.
- GitHub Releases API reads now resolve their token like every other GitHub access (`REPOMATIC_PAT` first), instead of hitting the anonymous rate limit.
- PyPI, npm, and GitHub API lookups now retry once on a truncated response instead of crashing with `IncompleteRead`.
- The release freeze and unfreeze steps now cover `.yml` workflow files alongside `.yaml`.
- The gitignore.io template download now times out after 10 seconds instead of hanging on a stalled connection.
- Version bumps no longer overwrite the `cff-version:` schema field in `citation.cff` when it coincides with the package version.
- `sync-action-pins` no longer rewrites `uses:` pins inside files `repomatic init` deploys verbatim, like the `publish-pypi` composite action.
- The `run typos` guidance now recommends `extend-ignore-re` guards for encoded hashes and intentional-typo examples.
- Document the scan job contract and the release-lane direct-commit exception.

## [`7.1.0` (2026-07-08)](https://github.com/kdeldycke/repomatic/compare/v7.0.0...v7.1.0)

> [!NOTE]
> `7.1.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.1.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.1.0).

- **Breaking:** `scan-virustotal` no longer writes scan tables into GitHub release notes; the `--update-release` and `--repo` options are removed, and `--binaries-dir` is now required.
- Add `sync-binaries`: regenerates `docs/assets/binaries.csv` and its `docs/binaries.md` page, a catalog of every released binary with download links, VirusTotal analyses, and a detection trend chart.
- `sync-binaries --backfill-records` recovers detection snapshots from the VirusTotal tables of legacy release notes into the scan history file.
- The release pipeline now records each binary's `flagged / total` snapshot in `docs/assets/virustotal-scans.json` and refreshes the binaries page instead of editing release notes.
- The documentation build gains `sphinx-datatables`, rendering the binaries catalog as a searchable, sortable table; downstream repos can opt in with the same extension.
- Add `git-commit-push`: commits files and pushes them, rebasing and retrying on rejection, for release jobs publishing generated files to the default branch.
- Add a global `--jobs` option controlling how many parallel workers commands may use, defaulting to one fewer than the host's logical CPUs.
- `update-checksums`, `sync-tool-versions`, and `sync-deps` now download artifacts and resolve updates concurrently, sized by `--jobs`; Ctrl+C aborts the fan-out promptly and `--verbosity DEBUG` collapses it to sequential.
- `sync-uv-lock` PR bodies gain a `Cooldown bypasses` section: each active `exclude-newer-package` freeze with the date it expires and is cleared from `pyproject.toml`, plus the entries the run froze or pruned.
- The `Held back by cooldown` table now also lists releases blocked by an `exclude-newer-package` freeze, not only those inside the global `exclude-newer` window.
- `update-docs` gains a fourth phase refreshing self-updating `{matrix}` directive blocks in `docs/` and `readme.md`; the Python compatibility matrix in the installation docs now renders from those markers instead of an in-repo generator.
- The CLI, configuration, and tool-runner references in the docs render live through the `click:tree`, `click:config`, and `{python:render}` directives; the checked-in generated tables and `docs/docs_update.py` are removed.
- Each tool section in the tool-runner reference shows Stars and Last release badges; the separate `Comparison` table is removed.
- Require `click-extra >= 8.3`, adding the `--export-config` option, `--theme auto` terminal-background detection, and the `click:config` Sphinx directive.
- Label added and removed packages in dependency report tables consistently after the version, with 🆕 and 🗑️ status emoji.
- `sync-workflow-pins` now aligns the inline `repomatic` pin to the newest `uses:` ref version, bypassing the release-age cooldown.
- `sync-action-pins` now converges actions pinned at several versions onto the highest pin, even when no newer release clears the cooldown.
- Trim oversized PR and issue bodies to GitHub's 65536-character limit, preserving the refresh tip, metadata block, and attribution footer.
- Add the humanized age next to `Released` dates in `fix-vulnerable-deps` reports, matching the other dependency updaters.
- `update-deps-graph` now places a package declared by several groups or extras in the box where most of its dependents live, drawing the duplicates with a dashed border and a dotted identity link to the real node.
- The setup guide and `lint-repo` now flag a missing `REPOMATIC_NOTIFICATIONS_PAT` secret when `notification.unsubscribe` is enabled.
- Exclude VirusTotal analysis links from lychee broken-link checks.
- Update the `av-false-positive` skill to start from the scan history file and to record post-submission re-scans into it.
- The `babysit-ci` and `repomatic-ship` skills now mandate sleeps between CI polls and document GitHub API rate-limit exhaustion, whose symptoms masquerade as PAT permission errors.
- Fix `sync-uv-lock` reporting `No dependency changes` and writing no PR body when a run only prunes or freezes cooldown bypasses in `pyproject.toml`.
- Fix downstream manual dispatches of the `unsubscribe` workflow ignoring their inputs and always running live: generated thin callers now forward `workflow_dispatch` inputs to the reusable workflow.
- The `publish-pypi` composite action and the `unsubscribe` workflow no longer trigger setup-uv's cache-invalidation and `Empty workdir detected` warnings on downstream runs, which execute without a checkout.
- The PR-creation steps of the changelog workflow now time out after 10 minutes instead of hanging when the GitHub API is rate-limit starved.
- Fix the binary cache purging fresh entries whose release archive carries an old build date: cached binaries are now aged by their store time, not the archive's mtime.
- `repomatic run` now reports a truncated tool download as `got X of Y bytes` instead of a SHA-256 mismatch, which read as a stale checksum or a tampered artifact.
- Rebuild binaries on pushes that only touch `.github/workflows/_release-engine.yaml`: the release workflow split left the engine lane outside the binary-affecting paths.
- Disable mouse zoom on the class inheritance diagrams of the documentation's API sections, so they no longer hijack page scrolling; the fullscreen viewer keeps zoom.

## [`7.0.0` (2026-07-02)](https://github.com/kdeldycke/repomatic/compare/v6.31.0...v7.0.0)

> [!NOTE]
> `7.0.0` is available on [🐍 PyPI](https://pypi.org/project/repomatic/7.0.0/) and [🐙 GitHub](https://github.com/kdeldycke/repomatic/releases/tag/v7.0.0).

- **Breaking:** Remove the Renovate integration: the `renovate.yaml` workflow, the bundled `renovate.json5`, the `check-renovate` command, and the Dependabot-to-Renovate migration are gone, replaced by self-hosted dependency updates (below). Downstream repos prune the orphaned files on their next `repomatic init`.
- **Breaking:** `repomatic update-checksums` is now registry-only: the workflow-file argument and the `--registry` flag are removed, so it only refreshes the binary tool checksums.
- Add `sync-deps`, the single entry point for dependency updates: runs every enabled updater or a named subset in parallel and applies them in order, with a `--dry-run` preview.
- Add `sync-tool-versions`: bumps each `repomatic run` tool to its latest release past the cooldown and refreshes the binary tool checksums in the same pass.
- Add `sync-action-pins`: bumps SHA-pinned GitHub Actions to their latest release past the cooldown, resolving each release tag to its commit SHA.
- Add `sync-workflow-pins`: bumps the npm and PyPI version literals embedded in workflow YAML past the cooldown.
- Add `[tool.repomatic] minimum-release-age` (default `8 days`), the shared stabilization cooldown for the sync updaters, plus per-updater `tool-versions.sync`, `action-pins.sync`, and `workflow-pins.sync` toggles.
- `repomatic run` now runs npm-backed tools, starting with `awesome-lint`, installed from the npm registry with per-tarball integrity and the `minimum-release-age` cooldown; the `lint-awesome` job now calls `repomatic run awesome-lint`.
- Add a `[tool.repomatic] changelog.archive-location` option pointing at an archive file for older release sections, so `lint-changelog` treats archived versions as documented instead of flagging them as orphans.
- Dependency-updater PR bodies now share `sync-uv-lock`'s format: a cooldown cutoff date, a `Held back by cooldown` section, and a `Release notes` dropdown between them.
- `repomatic run` now applies the `minimum-release-age` cooldown to the transitive dependencies of its `uvx`-installed tools; binary and `uv run` tools stay pinned as before.
- The autofix workflow now runs the dependency updaters weekly on a schedule, so quiet repositories still pick up dependency, tool, and action-pin updates.
- `REPOMATIC_PAT` no longer requires the `Commit statuses` permission; `lint-repo` now warns when a token still grants it so it can be tightened.
- Drop the `pydriller` dependency: Git history operations now invoke the `git` CLI directly, shrinking the install and compiled-binary footprint.
- `repomatic run` now animates a spinner while downloading a tool whose server omits a `Content-Length`, where it previously showed nothing.
- The generated Python compatibility matrix in `install.md` now covers pre-classifier releases, falling back to `requires-python`, Poetry, or `setup.py` metadata to infer supported versions.
- Fix `update-deps-graph` rendering only one of several extras or dependency groups that share a directly-declared dependency; each now gets its own subgraph.
- Fix broken documentation links: the standalone-binary downloads (versionless 404s), the `pipx` installation guide, and the GitHub matrix-strategy reference.

## Earlier releases

> [!NOTE]
> Releases `6.31.0` and earlier are recorded in the [changelog archive](https://repomatic.net/changelog-archive).
