# {octicon}`sliders` Configuration

repomatic reads two kinds of `pyproject.toml` configuration. Its own settings live in `[tool.repomatic]`, documented below. The third-party tools it runs are configured through their own standard `[tool.*]` sections (`[tool.ruff]`, `[tool.ty]`, `[tool.typos]`, `[tool.nuitka]`, and so on); repomatic discovers and resolves these through its [tool runner](tool-runner.md), where they are documented.

## `[tool.repomatic]` configuration

Downstream projects can customize workflow behavior by adding a `[tool.repomatic]` section in their `pyproject.toml`. These options control the defaults for the corresponding [CLI commands](cli.md).

The `[tool.repomatic]` section is powered by [Click Extra's `pyproject.toml` configuration](https://kdeldycke.github.io/click-extra/config-formats.html#pyproject-toml). Click Extra handles [CWD-first discovery](https://kdeldycke.github.io/click-extra/config-formats.html#cwd-first-discovery) (walking up to the VCS root), [key normalization](https://kdeldycke.github.io/click-extra/config-schema.html#key-normalization) (kebab-case to snake_case), and [typed dataclass schemas](https://kdeldycke.github.io/click-extra/config-schema.html#dataclass-schema) (nested sub-tables, opaque dict fields, strict validation).

![A minimal tool.repomatic section, syntax-highlighted](assets/config-snippet-screen.svg)

```toml
[tool.repomatic]
pypi-package-history = ["old-name", "older-name"]

awesome-template.sync = false
binaries.sync = false
bumpversion.sync = false
dep-sources.sync = false
dev-release.sync = false
gitignore.sync = false
labels.sync = false
mailmap.sync = false
setup-guide = false
sphinx.builder = "dirhtml"
sphinx.fail-on-warning = true
site.deploy = "cloudflare-workers"
site.cloudflare-worker = "my-legacy-worker-name"
site.cloudflare-r2-bucket = "my-site-files"
site.cloudflare-r2-domain = "files.example.com"
site.path-prefix = "app"
uv-lock.sync = false

dependency-graph.update = true
dependency-graph.output = "./docs/assets/dependencies.mmd"
dependency-graph.all-groups = true
dependency-graph.all-extras = true
dependency-graph.no-groups = []
dependency-graph.no-extras = []
dependency-graph.level = 0

metrics.sync = true
metrics.store = "./docs/assets/metrics.csv"

gitignore.extra-categories = ["terraform", "go"]
gitignore.extra-content = '''
# Claude Code
.claude/
'''

exclude = ["skills", "workflows/autolock.yaml"]

nuitka.dev-targets = ["linux-arm64", "windows-x64"]
nuitka.enabled = false
nuitka.entry-points = ["mpm"]
nuitka.nofollow-imports = []
nuitka.unstable-targets = ["linux-arm64", "windows-arm64"]

workflow.sync = false
workflow.source-paths = ["extra_platforms"]
workflow.extra-paths = ["install.sh", "dotfiles/**"]
workflow.ignore-paths = ["uv.lock"]

[tool.repomatic.labels.file-rules]
"📚 docs" = ["docs/**", "!docs/generated/**"]

[tool.repomatic.labels.content-rules]
"🛡️ security" = ["CVE", "vulnerability"]

[tool.repomatic.workflow.extend-paths]
"docs.yaml" = ["recipes/**"]

[tool.repomatic.workflow.paths]
"tests.yaml" = ["install.sh", "packages.toml", ".github/workflows/tests.yaml"]
```

```{click:config} repomatic
from repomatic.cli.main import repomatic
```

### Ephemeral components

Most components write files a repository is meant to commit. The `labels` component does not: `labels.toml` is an input that `sync-labels` regenerates from this configuration right before handing it to labelmaker, so a copy sitting in the working tree is never the one that gets used.

The file is therefore staged only when the component is named explicitly:

```shell-session
$ repomatic init labels
```

A bare `repomatic init` leaves it out, and listing `labels` in `include` does not change that: the override is refused with a warning rather than silently honored. Everything downstream repositories customize (`labels.extra`, `labels.file-rules`, `labels.content-rules`) is read straight from `pyproject.toml`, so no generated label file needs committing. A `.github/labeller-*.yaml` left over from the era when the labeller ran as a GitHub Action is dead weight: nothing reads it any more, delete it.

### Diverging from a managed file

Every file repomatic manages is a generated output, not a starting template. `sync-repomatic`, `sync-gitignore` and their siblings rebuild these files from `[tool.repomatic]` on each run and open a pull request for the difference, so an edit made straight to the file survives exactly until the next sync. The revert arrives as an ordinary-looking sync pull request, which is what makes it easy to miss: the diff is undoing a deliberate local decision and reads like routine maintenance.

`sync-gitignore` is the exception, because there the loss is silent and total rather than a visible diff line: it refuses to write when a rule on disk is absent from what it generated, listing the rules at stake and exiting non-zero. Move them into `gitignore.extra-content` to keep them, or pass `--drop-orphans` to confirm they should go. Comments and ordering are not compared, so a reformatted file is not mistaken for a rewritten one.

`init` warns about each skill or agent copy whose local edits it overwrites. It reads the PyPI wheel of the release the repository pinned before the run: a copy that matches no file of that wheel holds local edits. `init` does not warn when the new copy already holds all of these edits, like edits sent upstream before the release. Restore the edits from git, then port them upstream so that the next sync keeps them.

There are two ways to keep a divergence, and picking the wrong one is why the edit keeps coming back.

When the file already exposes a knob for what you want to change, set the knob. `.gitignore` is the common case: everything past the gitignore.io block is `gitignore.extra-content`, so a pattern appended by hand to the generated file is dropped on the next sync, while the same pattern in `pyproject.toml` is emitted every time. Mind that the option **replaces** its default rather than extending it, so the entries repomatic ships have to be repeated alongside the new ones or they disappear too:

```toml
gitignore.extra-content = '''
# Claude Code local files.
.claude/scheduled_tasks.lock
.claude/settings.local.json
**/.claude/.cc-writes/

# Agent skill scripts, which the virtualenv `[Ss]cripts` rule ignores.
!**/skills/*/scripts/

# Cloudflare wrangler local state.
.wrangler/

# Sphinx linkcheck output.
docs/_linkcheck/

# Downloaded weather readings, re-fetched on demand.
weather-samples/
'''
```

Everything above the last entry there is the shipped default, quoted back verbatim; only `weather-samples/` is this repository's own. Drop one of the repeated lines and the pattern it carried stops being emitted. The `gitignore-default-rules` check of `lint-repo` names each rule of the default that the value leaves out. A rule the value keeps behind a `**/` prefix counts as kept, since that form matches the same paths at any depth. It only warns, since a rule left out on purpose is a legitimate choice. Record that choice under `lint-repo.declined`, keyed by `gitignore.extra-content` and the rule (see [§ Adopting a tool config](#adopting-a-tool-config)), and the check reports the reason in place of the warning.

When no knob covers the change, reach for `exclude` only if you understand what it means, because it is not an opt-out from syncing: it declares that the repository has no such file. The `sync-repomatic` job runs `repomatic init --upgrade --delete-unmodified --delete-excluded`, so the first sync after the entry lands opens a pull request **deleting** the file rather than leaving the local version alone. Excluding a workflow to protect your edits to it removes your CI instead.

Keeping a customized file therefore means keeping it out of the managed set entirely, by giving it a name repomatic does not own:

```toml
# The repository has no upstream tests.yaml: its own check lives unmanaged in
# workflows/install.yaml, which repomatic never generates and never deletes.
exclude = ["workflows/tests.yaml"]
```

The rename is what preserves the file; the `exclude` entry merely stops repomatic from recreating the managed one beside it. A repository that wants to freeze workflows under their existing names has the blunter `workflow.sync = false`, which returns before any workflow is written and leaves every file on disk untouched, at the cost of ending upstream fixes for all of them, not just the customized one.

Prefer a knob whenever one exists. Reach for a rename when a file's purpose genuinely diverges from the template, and for `workflow.sync = false` when a repository has taken over its workflows wholesale.

A generated workflow takes one more kind of divergence: jobs of the repository's own, below the managed ones. A job is managed when it calls repomatic, as a reusable workflow or as an action. The sync rebuilds the file down to the end of its last managed job, so a hand edit there is lost. That holds for each managed job of a caller with several, like `release.yaml`. Everything after that point belongs to the repository, and the sync carries it over, comments and blank lines included, even when the text holds no job. Write a comment above the first job of your own that says where the managed part ends: the sync keeps it and never writes one.

The sync also writes both halves of a caller's permissions: the top-level `permissions: {}`, and on each managed job the scopes that its reusable workflow needs. When the `workflow-permissions` check of `lint-repo` reports a managed job with no `permissions:` block, run the sync again, since it overwrites a block added by hand. Declare the least privilege on each job of your own, which no sync rewrites.

A workflow that calls no reusable workflow, like `tests.yaml`, has a managed part too: its header, which is everything above `jobs:`, triggers and `paths:` filters included. The sync rewrites that header, and the jobs below it belong to the repository. Change a filter through `[tool.repomatic]`: `workflow.extra-paths` appends entries to the `paths:` of every workflow, `workflow.extend-paths` to the list of one workflow, and `workflow.paths` replaces the whole list of one workflow.

Workflow triggers deserve particular care, because a reverted trigger restores itself. GitHub builds a `pull_request` run from the [merge commit](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows) rather than from either branch alone, so removing a `pull_request:` trigger on the default branch takes effect immediately for open pull requests: their merge commits pick up the new file and stop firing. The sync pull request restoring that trigger is the exception, since it is the one merge commit where the trigger still exists, and it re-enables the workflow for itself. A repository that removes a trigger and then watches a single pull request keep running it is usually looking at the sync that puts it back, and excluding the file settles both halves at once.

### Labeller rules

`repomatic apply-labels` evaluates both families on every issue and pull request opened. Each is a table mapping a label to the patterns that apply it: `labels.content-rules` against the thread's title and body, `labels.file-rules` against the paths a pull request changes. Any one pattern matching applies the label.

```toml
[tool.repomatic.labels.content-rules]
"📦 manager: apk" = ["apk", "alpine", "alpine linux"]
"🐛 bug" = []

[tool.repomatic.labels.file-rules]
"📦 manager: apk" = ["managers/apk.*", "tests/*apk*"]
```

A content pattern is a plain keyword by default: matched case-insensitively and anchored on word boundaries, so `Alpine` matches and `prefix` does not trip a `fix` rule. Wrap a pattern in slashes (`/traceback|stack trace/i`) to pass a regex through instead, with the `i`, `m` and `s` flags honored. File patterns are `minimatch`-dialect globs (`**` crosses directories, `{a,b}` expands, a leading dot needs no special casing), and a `!`-prefixed glob subtracts from the label's other globs the way a `.gitignore` line would.

Your entry for a label **replaces** the bundled default entry for that label, an empty list disables it (as `"🐛 bug" = []` above), and labels the defaults do not mention are added. Untouched defaults keep flowing from upstream releases. The default rule sets ship in {data}`repomatic.github.labels.DEFAULT_CONTENT_RULES` and {data}`repomatic.github.labels.DEFAULT_FILE_RULES`, and every rule must name a label the repository actually defines: see `labels.extra` above for declaring new ones.

Tune rules for precision, not recall. The labeller pre-labels for the maintainer's first pass and never replaces it: a missing label costs one manual click, while a wrong one is noise on every thread that trips it. Never key a rule off a token the project prints in its own output, or a user pasting a trace sets every such label at once.

### Forge sampling

`sample-metrics` records what forges say about a set of repositories, into one CSV committed here. It is opt-in, and `metrics.sync` is also what decides whether `repomatic init` hands the repository the `metrics.yaml` workflow at all.

The quarterly job publishes through one long-lived pull request that every run appends to, so enabling this leaves a pull request open for you to merge whenever you want the readings live. Leaving it open costs freshness and never a reading: see [§ Sampling accumulates in one pull request](operation-contracts.md#sampling-accumulates-in-one-pull-request).

Every reading is one row: which repository, which metric, on which date, what it said, and where the figure came from. How long a row is kept is a property of the metric rather than of the caller. A **counter** like the star count accrues, so its curve can be charted. An **attribute** like the date of a project's newest commit keeps a single row, restamped only when the value moves, since nothing reads it chronologically and a hundred subjects sampled every quarter would still pile up over a thousand rows a year.

```toml
[tool.repomatic.metrics]
store = "./docs/assets/metrics.csv"
sync = true

# A bare owner/name is GitHub; anything else is a full URL on whichever forge
# hosts it.
[tool.repomatic.metrics.subjects]
apricot = "apricot-org/apricot"
papaya = "https://gitlab.com/papaya/papaya"

# A project that reopened under a new repository: its forerunner is drawn
# dashed, in the successor's hue, and stops where the successor begins.
[tool.repomatic.metrics.predecessors]
papaya = "old-owner/papaya"

# A self-hosted instance is never guessed from its name.
[tool.repomatic.metrics.forges]
"gitlab.example.org" = "gitlab"

[[tool.repomatic.metrics.charts]]
output = "./docs/assets/star-history.svg"

[[tool.repomatic.metrics.charts]]
mode = "relative"
output = "./docs/assets/star-history-by-age.svg"

[[tool.repomatic.metrics.charts]]
only = ["apricot"]
output = "./docs/assets/star-history-apricot.svg"

[[tool.repomatic.metrics.charts]]
scale = "logarithmic"
output = "./docs/assets/star-history-compared.svg"
```

A chart plots one metric, `stars` unless `metric` names another, and only a metric the store accrues can be charted. The two axes are set independently: `mode` measures the horizontal one as `absolute` (one shared calendar) or `relative` (every curve measured from its own origin, which compares trajectories rather than dates), and `scale` measures the vertical one as `linear` or `logarithmic`. A chart comparing projects of different sizes usually wants both, since a shared origin still leaves the smallest curve flat against the axis. `title` names the chart for a screen reader. Hues come from a twelve-slot palette assigned in draw order; pin one with `[tool.repomatic.metrics.colors]` when it must survive a reordering.

One collector is GitHub-only and skips every other forge with a note. The **reconstruction** (`--reconstruct`, on by default) rebuilds a subject's whole star curve from GitHub's star history, so the curve is complete from the repository's first star rather than starting on the day sampling did. The endpoint is anonymous, so this covers every subject a project tracks and not only the ones its token administers.

It reads by week and stores by week, keeping one reading per week that gained a star. The endpoint resolves to the day, but a cumulative curve counts the stars a repository *still* holds, so one withdrawal years ago lowers every later point: at daily resolution a single unstar would rewrite thousands of committed rows.

The week is the endpoint's own bucket, not the run cadence: every run rebuilds each week's row whatever the gap since the last one, so the quarterly schedule keeps the same resolution and only dates the newest weeks later. A subject on another forge has no such endpoint and is sampled forward instead, one reading per run, so for that curve the cadence is the resolution and a scheduled run that never starts leaves a gap nothing refills.

### Repository scope

A bare `repomatic init` writes only what a repository can actually use. Three traits, all read from the repository itself, decide what that means:

| Trait          | Detected from                                        | Gates                                                 |
| :------------- | :--------------------------------------------------- | :---------------------------------------------------- |
| Awesome list   | A repository name starting with `awesome-`           | `awesome-template`, the awesome-only skills, `lychee` |
| Python project | A PEP 621 `[project]` table that validates           | Dependency locking, the test matrix                   |
| Distributable  | A Python project without `[tool.uv] package = false` | `changelog.md`, `changelog.yaml`, `release.yaml`      |

The last two come apart for a **uv virtual project**: a repository that declares `[project]` purely to carry dependencies and opts out of being built with `[tool.uv] package = false`. Blogs, docs sites and dotfiles repositories managed with uv all look like this. They keep everything a Python project needs (a `uv.lock` to sync, coverage config, the test matrix) and skip the release lane, which has nothing to publish or tag. Before you add or remove `[project]` or `package = false`, run `repomatic show-metadata` on a scratch clone with and without the change, and compare the two outputs: the difference names every gate the change flips.

A `pyproject.toml` carrying only `[tool.*]` sections is not a Python project at all, so it gets neither group.

Scope is a default, not a rule. Naming a component on the command line, or listing it in `include`, materializes it regardless:

```shell-session
$ repomatic init changelog
```

A feature flag is the opposite: it is authoritative. `metrics.yaml` ships only where its `metrics.sync` key says so, and no CLI argument overrides that, since the flag is the repository's own answer about whether it wants the feature at all. `repomatic init workflows/metrics.yaml` on a repository that never set `metrics.sync = true` therefore writes nothing: set the key first.

### Adopting a tool config

Tool configs are the one group a bare `repomatic init` never introduces. `[tool.typos]`, `[tool.ruff]`, `[tool.pytest]` and their siblings land only when named:

```shell-session
$ repomatic init typos
```

`init` writes the new section in the form and at the place that `pyproject-fmt` gives it, so the `format-pyproject` job has nothing to change afterwards.

Adoption is one-way. Once the section exists, a bare `init` picks it back up on every run, so the `sync-repomatic` job keeps it aligned with the bundled template from then on: new canonical rules arrive, local additions survive. The section is a managed file like any other after that, which makes it subject to [§ Diverging from a managed file](#diverging-from-a-managed-file): the sync rebuilds it from the template and grafts local content back. The graft keeps each key the template does not define, merges a table present in both, and appends the local-only items of an array after the template's. A scalar that the template also defines takes the template's value, so put such a deviation behind a `[tool.repomatic]` setting. A comment beside a local key or a local array item survives, and so does every comment inside a table the template does not define. A comment beside a key the template also defines is lost: the template's own comment replaces it, like its value.

Only the configs repomatic keeps syncing behave this way: `typos`, `uv` and `bumpversion` through this adoption path, plus `lychee` on awesome-list repos, where it lands by default rather than through explicit naming. Any other repository lists `lychee` in `include` to keep its `[tool.lychee]` in sync: a section that `repomatic init lychee` alone wrote gets no later update. The rest (`ruff`, `pytest`, `coverage`, `mdformat`) are starting points the repository owns outright after the first write, and `init` never revisits them. That leaves one thing the ownership cannot cover: a knob the bundled template gains *afterwards* has no route in, and the section quietly stops being the configuration repomatic ships. `lint-repo` reports the difference so the repository can take it or decline it, and reports nothing about a value it tuned, a key it added or a comment it rewrote. A template entry every project is meant to replace, like pytest's `--cov=.`, is declared on the component and never reported.

To decline an entry, name it under `lint-repo.declined` with the reason it stays out. Write it at the path it has in the tool's own section:

```toml
[tool.repomatic.lint-repo.declined]
# One member of a list: the path of the list, then the member.
pytest.addopts."--numprocesses=logical" = "The tests share one orchard fixture."
# A whole key.
coverage.run.branch = "The orchard reports line coverage only."
# A default `.gitignore` rule: the key of the value, then the rule.
gitignore.extra-content."docs/_linkcheck/" = "The orchard builds no Sphinx docs."
# A Dependabot ecosystem: the key of the list, then the ecosystem.
dependabot.updates.github-actions = "Dependabot groups the orchard action bumps."
```

`lint-repo` then reports the entry with its reason in place of the warning, so the decision stays visible. An entry names one key or one list member, never a whole section. An entry that declines nothing gets a warning of its own: the section took back what it names, the template dropped it, or the entry names a list that the section has since gained, so that the gap is one of its members. In that last case the warning gives the key to write.

A Dependabot entry answers the `superseded-dependabot-updates` check, which warns while `.github/dependabot.yml` asks for an update that a repomatic job runs. The `sync-repomatic` job deletes such a file when it asks for nothing else, and any entry below `dependabot` keeps it.

An ongoing sync has the mirror-image gap on the arrays it grafts. The graft appends every item the template does not carry and retires nothing, so an entry the template *replaced* or dropped stays in the section after the sync: remove it by hand.

A tool that repomatic drops leaves its section behind in the same way: no sync removes a section, and no bundled job reads it any more. `lint-repo` reports `[tool.actionlint]`, since arbitre replaced actionlint. A dropped tool that reads its section itself keeps the section live while a workflow job of the repository runs it: `lint-repo` then reports the section as skipped and names the job.

## `[tool.X]` bridge and tool runner

`repomatic run` also bridges the gap for tools that can't read `pyproject.toml` natively: write your config in `[tool.<name>]` and repomatic translates it to the tool's native format at invocation time. See the [tool runner](tool-runner.md) page for the full list of supported tools, config resolution precedence, binary caching, and a tutorial.

Every option above maps to a field on the `Config` dataclass, whose reference is on the [`repomatic.config`](repomatic.config.md) page.
