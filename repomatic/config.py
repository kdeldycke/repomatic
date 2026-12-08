# Copyright Kevin Deldycke <kevin@deldycke.com> and contributors.
#
# This program is Free Software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 59 Temple Place - Suite 330, Boston, MA  02111-1307, USA.

"""Configuration schema and loading for `[tool.repomatic]` in `pyproject.toml`.

Defines the `Config` dataclass, the helpers that read it by dotted
`[tool.repomatic]` key, and the `load_repomatic_config` function that reads,
validates, and returns a typed `Config` instance.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, fields, is_dataclass
from functools import cache
from pathlib import Path
from textwrap import dedent

from click_extra import (
    CONFIG_PATH_METADATA_KEY,
    NORMALIZE_KEYS_METADATA_KEY,
    make_schema_callable,
    schema_field_infos,
)

from .pyproject import read_pyproject_toml

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Iterator
    from dataclasses import Field
    from typing import Any, Final


@dataclass
class CacheConfig:
    """Nested schema for `[tool.repomatic.cache]`."""

    dir: str = ""
    """Override the binary cache directory path.

    When empty (the default), the cache uses the platform convention:
    `%LOCALAPPDATA%\\repomatic\\Cache` on Windows. Elsewhere, an absolute
    `XDG_CACHE_HOME` puts it in `$XDG_CACHE_HOME/repomatic`, else in
    `~/Library/Caches/repomatic` on macOS and `~/.cache/repomatic` on Linux.
    The `REPOMATIC_CACHE_DIR` environment variable takes precedence over this
    setting.
    """

    github_releases_ttl: int = 86400
    """Freshness TTL for cached all-releases responses (seconds).

    New releases can appear at any time, so a shorter TTL (24 hours) balances
    freshness with API savings. The release notes of a dependency report read
    the same cached listing.
    """

    max_age: int = 30
    """Auto-purge cached entries older than this many days.

    Set to `0` to disable auto-purge. The `REPOMATIC_CACHE_MAX_AGE`
    environment variable takes precedence over this setting.
    """

    npm_ttl: int = 86400
    """Freshness TTL for cached npm registry metadata (seconds).

    New npm versions can appear at any time, so a 24-hour TTL balances
    freshness with request savings. Set to `0` to disable caching for npm
    lookups.
    """

    pypi_ttl: int = 86400
    """Freshness TTL for cached PyPI metadata (seconds).

    PyPI metadata changes when new versions are published. A 24-hour TTL
    avoids redundant API calls while keeping data reasonably current.
    """


@dataclass
class DependencyGraphConfig:
    """Nested schema for `[tool.repomatic.dependency-graph]`."""

    all_extras: bool = True
    """Whether to include all optional extras in the graph.

    When `True`, the `update-dep-graph` command behaves as if
    `--all-extras` was passed.
    """

    all_groups: bool = True
    """Whether to include all dependency groups in the graph.

    When `True`, the `update-dep-graph` command behaves as if
    `--all-groups` was passed. Projects that want to exclude development
    dependency groups (docs, test, typing) from their published graph can
    set this to `false`.
    """

    level: int | None = None
    """Maximum depth of the dependency graph.

    `None` means unlimited. `1` = directly-declared deps only, `2` = adds
    their deps, etc. Equivalent to `--level`.
    """

    no_extras: list[str] = field(default_factory=list)
    """Optional extras to exclude from the graph.

    Equivalent to passing `--no-extra` for each entry. Takes precedence
    over `dependency-graph.all-extras`.
    """

    no_groups: list[str] = field(default_factory=list)
    """Dependency groups to exclude from the graph.

    Equivalent to passing `--no-group` for each entry. Takes precedence
    over `dependency-graph.all-groups`.
    """

    output: str = "./docs/assets/dependencies.mmd"
    """Path where the dependency graph Mermaid diagram should be written.

    The dependency graph visualizes the project's dependency tree in Mermaid format.
    """

    update: bool = True
    """Whether the `update-dep-graph` command writes the graph.

    Set to `false` for a project that keeps no dependency graph: the command
    then exits without writing, so the `update-dep-graph` job opens no pull
    request.
    """


@dataclass
class DocsConfig:
    """Nested schema for `[tool.repomatic.docs]`."""

    apidoc_exclude: list[str] = field(default_factory=list)
    """Glob patterns for modules to exclude from `sphinx-apidoc`.

    Passed as positional exclude arguments after the source directory
    (e.g., `["setup.py", "tests"]`).
    """

    apidoc_extra_args: list[str] = field(default_factory=list)
    """Extra arguments appended to the `sphinx-apidoc` invocation.

    The base flags `--no-toc --module-first` are always applied.
    Use this for project-specific options (e.g., `["--implicit-namespaces"]`).
    """

    update_script: str = "./docs/docs_update.py"
    """Path to a Python script run after `sphinx-apidoc` to generate dynamic content.

    Resolved relative to the repository root. Must reside under the `docs/`
    directory for security. Set to an empty string to disable.
    """


CLOUDFLARE_PLACEMENT_MODES: Final[frozenset[str]] = frozenset((
    "",
    "off",
    "smart",
))
"""Values `site.cloudflare-placement` accepts, empty meaning unmanaged.

The vocabulary of the Pages project's `placement.mode` field, which is what
`repomatic cloudflare-pages` writes the setting through. Anything else would
be PATCHed to the live project verbatim and rejected there, far from the
`pyproject.toml` line that caused it.
"""

SITE_DEPLOY_TARGETS: Final[frozenset[str]] = frozenset((
    "cloudflare-pages",
    "github-pages",
))
"""Hosts a repository's built site can be published to.

One deploy job per target, each with the permissions its own host needs, so a
value outside this set has no job at all behind it. `Config.__post_init__`
rejects one rather than letting the workflow run green and publish nothing.
"""

SITE_PATH_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"[\w~-][\w.~-]*(?:/[\w~-][\w.~-]*)*", re.ASCII
)
"""Shape of `site.path-prefix`: folder names joined by `/`, no slash at either end.

A name holds the unreserved characters of a URL alone (letters, digits, `-`,
`.`, `_` and `~`), and does not start with a dot, so `.` and `..` cannot climb
out of the uploaded tree. That also keeps out what the `_redirects` engine
reads as syntax: a `*` or a `:` would turn every rule into a pattern rule, and
a space or a `#` would split it.
"""


def deploys_to(site_deploy: str, target: str, *, is_sphinx: bool) -> bool:
    """Whether a repository declaring *site_deploy* publishes its site to *target*.

    The one routing rule behind both the `lint-repo` audit and the setup
    guide, which used to carry mirror copies kept in sync by prose. The
    GitHub Pages half stays gated on Sphinx, because the Docs workflow is the
    only publisher repomatic runs for that host and it only builds Sphinx
    trees. The Cloudflare half follows the declaration alone: a repository
    whose site is built by its own workflow still needs the project and the
    credentials the checks and the guide cover.
    """
    if site_deploy != target:
        return False
    if target == "github-pages":
        return is_sphinx
    return True


def location_path(location: str) -> str:
    """Normalize a `*.location` config value into a bare repo-relative path.

    The location defaults carry a `./` prefix (they read as paths in the
    reference table) and a directory location a trailing slash; neither
    belongs in a registry target or an `output_dir / path` join. One
    normalizer keeps every consumer spelling the same value the same way.

    :param location: A `Config` location field value, class default or
        resolved instance value alike.
    :return: The path with no `./` prefix and no trailing slash.
    """
    return location.removeprefix("./").rstrip("/")


@dataclass
class GitignoreConfig:
    """Nested schema for `[tool.repomatic.gitignore]`."""

    extra_categories: list[str] = field(default_factory=list)
    """Additional gitignore template categories to fetch from gitignore.io.

    List of template names (e.g., `["Python", "Node", "Terraform"]`) to combine
    with the generated `.gitignore` content.
    """

    extra_content: str = field(
        default_factory=lambda: dedent(
            """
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
            """
        ).strip()
    )
    """Content appended at the end of the generated `.gitignore` file.

    "Appended" describes where the string lands, after the gitignore.io block,
    not how a downstream value combines with the default above: setting this key
    **replaces** that default wholesale, so the entries shown there are lost
    unless the override repeats them. {func}`repomatic.gitignore.orphaned_rules`
    catches that for any rule an earlier sync already wrote to disk, but not for
    one this repository never materialized, so copy the default and extend it
    rather than writing only the new lines. A rule the default gains after that
    copy is named by
    {func}`~repomatic.lint_repo.tool_config.check_gitignore_default_rules`, the
    `gitignore-default-rules` check of `lint-repo`. Record a rule left out on
    purpose in {attr}`~repomatic.config.LintRepoConfig.declined`. Reach for
    {attr}`~repomatic.config.GitignoreConfig.extra_categories` instead when adding
    whole gitignore.io templates: that one is additive.

    Among the Claude Code entries, `.cc-writes` alone carries a `**/` prefix,
    because it is the one Claude Code does not place at the repository root: it is
    staged beside whichever working directory the session tracks, so a single
    `cd` into a subtree leaves one there instead. Anchoring it would miss every
    copy but the root's.

    The skill-scripts negation follows the base `virtualenv` category, which
    ignores every `[Ss]cripts` directory and so hides the helper scripts a skill
    keeps. Its `**/` prefix reaches every skills directory, wherever it sits.

    A repository that symlinks the user skills directory into its tree also needs
    the names of Claude Code's own claude.ai skill sync ignored: the downloaded
    copies land in `synced/`, a skill the sync stops shipping is moved to
    `.trash/`, and the sync also reserves `.staging/` (Claude Code `2.1.284`).
    All three are children of the skills directory itself, so the rules travel
    with wherever that directory sits:

    ```
    **/.agents/skills/synced/
    **/.agents/skills/.trash/
    **/.agents/skills/.staging/
    ```
    """

    location: str = "./.gitignore"
    """File path of the `.gitignore` to update, relative to the root of the repository.
    """

    sync: bool = True
    """Whether `.gitignore` sync is enabled for this project.

    Projects that manage their own `.gitignore` and do not want the autofix job
    to overwrite it can set this to `false`.
    """


@dataclass
class LabelsConfig:
    """Nested schema for `[tool.repomatic.labels]`."""

    content_rules: dict[str, list[str]] = field(default_factory=dict)
    """Per-label patterns matched against an issue or pull request's text.

    The `[tool.repomatic.labels.content-rules]` table maps each label to the
    patterns that apply it, evaluated by `apply-labels` against the title and
    body. Any one pattern matching applies the label:

    ```toml
    [tool.repomatic.labels.content-rules]
    "🥭 mango" = ["mango", "papaya"]
    "🐛 bug" = []
    ```

    A bare pattern is a literal keyword, matched case-insensitively on word
    boundaries; the `/regex/flags` form passes a regex through instead, with
    `i`, `m` and `s` honored. An entry for a label the bundled defaults also
    carry replaces the default entry, and an empty list disables it (see
    {data}`repomatic.github.labels.DEFAULT_CONTENT_RULES`).
    """

    extra: list[dict[str, str | bool | list[str]]] = field(default_factory=list)
    """Inline label definitions applied at sync time under the `default` profile.

    Each entry is a mapping carrying `labelmaker`'s per-label specification:
    `name` (required), `color` (single color or multi-color list),
    `description`, `create`, `update`, `enforce-case`, `rename-from` and
    `on-rename-clash`. A `rename-from` list renames an existing label in
    place, preserving its issue and PR associations. Entries are serialized
    into a temporary TOML file as `[[profiles.default.labels]]` blocks and
    applied by `labelmaker apply`, so no `extra-labels/*.toml` file needs
    committing.

    For label sets that need multiple profiles, commit a hand-written file
    under `extra-labels/` or download one via `extra-files` instead.
    """

    extra_files: list[str] = field(default_factory=list)
    """URLs of additional label definition files (JSON, JSON5, TOML, or YAML).

    Each URL is downloaded into `extra-labels/` and applied separately by
    `labelmaker`. For inline definitions that need no external file, use
    `extra` instead.
    """

    file_rules: dict[str, list[str]] = field(default_factory=dict)
    """Per-label globs matched against the paths a pull request changes.

    The `[tool.repomatic.labels.file-rules]` table maps each label to the
    globs that apply it, evaluated by `apply-labels` against the changed
    files. The label applies when any changed file matches the glob set:

    ```toml
    [tool.repomatic.labels.file-rules]
    "🥭 mango" = ["orchard/**", "!orchard/generated/**"]
    ```

    Globs follow the `minimatch` dialect (`**` crosses directories, `{a,b}`
    expands, a leading dot needs no special casing), and a `!`-prefixed entry
    subtracts from the label's other globs the way a `.gitignore` line would.
    An entry for a label the bundled defaults also carry replaces the default
    entry, and an empty list disables it (see
    {data}`repomatic.github.labels.DEFAULT_FILE_RULES`).
    """

    sync: bool = True
    """Whether label sync is enabled for this project.

    Projects that manage their own repository labels and do not want the
    labels workflow to overwrite them can set this to `false`.
    """


@dataclass
class LintDepsConfig:
    """Nested schema for `[tool.repomatic.lint-deps]`."""

    allow: dict[str, str] = field(default_factory=dict)
    """Packages that may ship despite a `lint-deps` finding, and why.

    `lint-deps` blocks a release whose dependencies do not all resolve from
    the index its users will install from. A handful of arrangements are
    legitimate exceptions: a member of the same monorepo published under its
    own name, a private mirror an internal project genuinely targets, a floor
    on a release still inside the cooldown window. Name each one here, mapped
    to the reason it is safe:

    ```toml
    [tool.repomatic]
    lint-deps.allow = { papaya = "monorepo workspace member, published separately" }
    ```

    A floor inside the cooldown is safe to allow when its release came out
    before the one being cut: an install whose cooldown admits the new release
    admits that release too.

    A mapping rather than a list, deliberately: the reason is the point.
    An exemption without one is indistinguishable from a forgotten
    development shortcut six months later, which is the exact thing this gate
    exists to catch. The reason renders in the report and in the release PR
    banner, so an accepted exception stays visible instead of disappearing.

    Per-package only, with no global off switch, following
    `exclude-newer-package`: an exemption narrow enough to name is one
    somebody weighed. Listing a package does not silence its transitive
    dependencies, which stay gated on their own.

    An entry that matches no finding draws a `lint-deps` warning, since it would
    still exempt the next finding of its package. Spell each name in its
    normalized form, as findings do.
    """

    comment_word_threshold: int = 40
    """Word count above which `lint-deps` warns about a floor comment.

    A floor comment justifies the version in force: what breaks below it, and
    where the project would notice. It is not a running log of every earlier
    floor, which is what it turns into when each bump appends a paragraph and
    deletes nothing. `lint-deps` emits a non-fatal warning for every comment
    longer than this many words. Set to `0` to disable the check.

    It starts at the same 40 words as `changelog.bullet-word-threshold`, and
    stays an independent knob: both cap a paragraph written for a reader who
    came looking for one fact, but a project that wants its floors terser than
    its release notes says so here alone.
    """


def _leaf_entries(
    node: object, path: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], object]]:
    """Yield each leaf of a nested table, with the keys leading to it.

    An empty table is a leaf too: it holds nothing to descend into, so the
    caller sees it where a value was expected.
    """
    if isinstance(node, Mapping) and node:
        for key, value in node.items():
            yield from _leaf_entries(value, (*path, str(key)))
    elif path:
        yield path, node


@dataclass
class LintRepoConfig:
    """Nested schema for `[tool.repomatic.lint-repo]`."""

    declined: dict[str, dict[str, object]] = field(default_factory=dict)
    """Bundled entries this repository leaves out on purpose, and why.

    `lint-repo` warns when a tool config that `init` seeded once (`[tool.ruff]`,
    `[tool.pytest]`, `[tool.coverage]`, `[tool.ty]`, `[tool.mdformat]`) lacks
    an entry its bundled template carries, and when
    {attr}`~repomatic.config.GitignoreConfig.extra_content` leaves out a rule of
    its default. It also warns when `.github/dependabot.yml` asks Dependabot for
    an ecosystem that a repomatic job updates. Some of those findings are
    decisions. Name each one here, mapped to the reason behind it. A tool config
    entry goes at the path it has in the tool's own section, a `.gitignore` rule
    below `gitignore.extra-content`, and a Dependabot ecosystem below
    `dependabot.updates`:

    ```toml
    [tool.repomatic.lint-repo.declined]
    # One member of a list: the path of the list, then the member.
    pytest.addopts."--numprocesses=logical" = "The tests share one orchard fixture."
    # A whole key.
    ty.rules.unsound-return = "The harvest module returns raw season records."
    # A default `.gitignore` rule: the key of the value, then the rule.
    gitignore.extra-content."docs/_linkcheck/" = "The orchard builds no Sphinx docs."
    # A Dependabot ecosystem: the key of the list, then the ecosystem.
    dependabot.updates.github-actions = "Dependabot groups the orchard action bumps."
    ```

    An entry below `dependabot` also keeps `.github/dependabot.yml` from the
    deletion of `repomatic init --delete-unmodified`.

    A mapping rather than a list, following `lint-deps.allow`: the reason is
    the point. A declined entry is no longer a warning, and its reason renders
    in the `lint-repo` report, so the decision stays visible instead of
    disappearing.

    Per-entry only, with no switch for a whole section: an entry names one key
    or one list member, and the other members of that list stay reported. An
    entry that declines nothing is reported in its turn, since the section now
    carries what it names or the bundled template dropped it.
    """

    def declined_entries(self) -> dict[tuple[str, ...], object]:
        """Flatten {attr}`declined` into one entry per leaf.

        :return: Each leaf value, keyed by the path to it: the tool, the keys
            of its section, and the list member when the entry names one. The
            value is the reason, or whatever the repository wrote in its place.
        """
        return dict(_leaf_entries(self.declined))


@dataclass
class MetricsConfig:
    """Nested schema for `[tool.repomatic.metrics]`."""

    charts: list[dict[str, str | list[str]]] = field(default_factory=list)
    """Charts to draw from the accumulated history, one array-of-tables entry each.

    Each entry carries an `output` path, an optional `metric` (`stars` by
    default, and only a metric the store accrues can be charted), an optional
    `mode` (`absolute`, the default, or `relative`) measuring the horizontal
    axis, an optional `scale` (`linear`, the default, or `logarithmic`)
    measuring the vertical one, an optional `only` list naming the subjects to
    plot in draw order, and an optional `title` used as the chart's accessible
    name:

    ```toml
    [[tool.repomatic.metrics.charts]]
    output = "./docs/assets/star-history.svg"

    [[tool.repomatic.metrics.charts]]
    mode = "relative"
    output = "./docs/assets/star-history-by-age.svg"

    [[tool.repomatic.metrics.charts]]
    only = [ "apricot" ]
    output = "./docs/assets/star-history-apricot.svg"

    [[tool.repomatic.metrics.charts]]
    scale = "logarithmic"
    output = "./docs/assets/star-history-compared.svg"
    ```

    The two axes are independent, and a chart comparing projects of different
    sizes usually wants both: `mode = "relative"` slides every curve onto a
    common origin, and `scale = "logarithmic"` keeps the smallest of them off
    the axis.

    An entry omitting `only` plots every declared subject. Declaring none of
    these leaves the history accruing with nothing drawn from it, which is a
    valid way to collect first and decide later.
    """

    colors: dict[str, list[str]] = field(default_factory=dict)
    """Per-subject `[light, dark]` hex pairs overriding the positional palette.

    Hues are assigned from {data}`repomatic.metrics.chart.SERIES_PALETTE` in
    draw order, so a subject keeps its colour as long as the order holds. Pin
    one here when it must survive a reordering, or when a chart plots more
    curves than the palette holds:

    ```toml
    [tool.repomatic.metrics.colors]
    apricot = [ "#2a78d6", "#3987e5" ]
    ```
    """

    forges: dict[str, str] = field(default_factory=dict)
    """Self-hosted forge instances, mapping each host to the software it runs.

    Merged over {data}`repomatic.metrics.forge.FORGE_APIS`, which only knows the three
    public hosts. A self-hosted instance is never guessed from its name, so an
    undeclared host raises rather than sampling nothing:

    ```toml
    [tool.repomatic.metrics.forges]
    "gitlab.example.org" = "gitlab"
    "codeberg.example.org" = "forgejo"
    ```

    Values are `forgejo`, `github` or `gitlab`; Gitea instances read as
    `forgejo`, whose API they share.
    """

    predecessors: dict[str, str] = field(default_factory=dict)
    """Retired forerunners, mapping the subject they precede to their own repository.

    A project that reopened under a new repository carries an audience it
    inherited rather than one it gathered, which a by-age chart would otherwise
    misreport as the fastest start in the field:

    ```toml
    [tool.repomatic.metrics.predecessors]
    papaya = "old-owner/papaya"
    ```

    Drawn in the successor's own hue to tie the two together, but dashed and
    never joined to it: the counts are independent tallies on separate
    repositories, so a continuous line would claim a running total no
    repository ever showed. The forerunner's line stops where its successor's
    begins.
    """

    store: str = "./docs/assets/metrics.csv"
    """Where the readings accumulate, one row per subject, metric and date."""

    subjects: dict[str, str] = field(default_factory=dict)
    """Repositories to track, mapping each subject name to its repository.

    The name labels the curve and keys its colour, so it is what a reader sees.
    A bare `owner/name` is GitHub; anything else is a full URL on whichever
    forge hosts it:

    ```toml
    [tool.repomatic.metrics.subjects]
    apricot = "apricot-org/apricot"
    papaya = "https://gitlab.com/papaya/papaya"
    ```

    Every subject is read for every metric its forge answers. The star-curve
    reconstruction is GitHub-only and skips the rest with a note: it reads a
    star-history endpoint only GitHub serves.
    """

    sync: bool = False
    """Whether `sample-metrics` records readings for this repository.

    Opt-in, and the gate on the `metrics.yaml` workflow: a repository tracking
    nothing should not carry a quarterly job, and an accumulating store is a
    commitment a maintainer makes deliberately.
    """


@dataclass
class SyncRunnerImagesConfig:
    """Nested schema for `[tool.repomatic.sync-runner-images]`."""

    ignore: list[str] = field(default_factory=list)
    """Runner labels never to propose, whatever GitHub announces about them.

    A `sync-*` job regenerates on every push, so a proposal declined by closing
    its pull request comes back on the next one. Without somewhere to record
    the decision, the only way to stop a proposal already considered and
    rejected is to disable the whole operation. Naming the label here is the
    one-line commit that makes a "no" stick:

    ```toml
    [tool.repomatic.sync-runner-images]
    # 26.04 stays out until its capacity settles: queue time matters more here
    # than the compute it wins.
    ignore = [ "ubuntu-26.04", "ubuntu-26.04-arm" ]
    ```

    Applies to both shapes: an ignored label is neither probed when it arrives
    nor proposed as a successor when something retires onto it. A job already
    on an ignored label stays there, which is how a repository keeps one job on
    an image outside the curated axes. `lint-repo` then reports that image
    instead of warning that nobody weighed it.
    """

    sync: bool = True
    """Whether the `sync-runner-images` job proposes runner image changes.

    Set to `false` for a repository that moves its runner images by hand: the
    command then reads no image table and proposes nothing.
    """


@dataclass
class TestMatrixConfig:
    """Nested schema for `[tool.repomatic.test-matrix]`.

    Keys inside `replace` and `variations` are GitHub Actions matrix
    identifiers (e.g., `os`, `python-version`) and must not be
    normalized to snake_case. Click Extra's
    `click_extra.normalize_keys = False` metadata on the parent field
    prevents this.
    """

    exclude: list[dict[str, str]] = field(default_factory=list)
    """Extra exclude rules applied to both full and PR test matrices.

    Each entry is a dict of GitHub Actions matrix keys (like
    `{"os": "windows-11-arm"}`) that removes matching combinations.
    Additive to the upstream default excludes.
    """

    full_include: list[dict[str, str]] = field(
        default_factory=list,
        metadata={CONFIG_PATH_METADATA_KEY: "full-include"},
    )
    """Full-matrix-only job rows, added as standalone matrix combinations.

    Each entry is a dict of GitHub Actions matrix keys fully describing one job
    (like `{"os": "ubuntu-26.04-arm", "python-version": "3.11",
    "click-version": "8.3.1"}`). Unlike `include`, these are appended as
    independent rows of the full matrix, never merged into the base
    cross-product, so a cell can't overwrite a shipped-config job that shares
    its `os` and `python-version`. Keys left out inherit the matrix defaults
    (the single-key `include` entries, plus `state: stable`), so a cell lists
    only what differs from the shipped configuration.

    Use this for heterogeneous coverage, like pinning each release of a
    dependency to its own runner and Python, where carving the same shape from
    the base cross-product with `exclude` would take many rules. Like
    `variations` and `unstable`, it touches the full matrix only; the PR matrix
    stays a curated reduced set. Adding any entry makes the full matrix emit as
    a flat job list (`{"include": [...]}`), which GitHub runs verbatim with no
    cross-product expansion.
    """

    include: list[dict[str, str]] = field(default_factory=list)
    """Extra include directives applied to both full and PR test matrices.

    Each entry is a dict of GitHub Actions matrix keys that adds or augments
    matrix combinations. Additive to the upstream default includes.

    Because includes apply to both matrices, a directive whose keys are not PR
    base axes is risky. In the PR matrix only `os` and `python-version` are base
    axes, so a key like `click-version` (injected by another include) has
    nothing to match and GitHub's expansion adds the directive to every PR job,
    overwriting it. To flag a value continue-on-error, prefer `unstable` over an
    `include` carrying `state: unstable`.
    """

    remove: dict[str, list[str]] = field(default_factory=dict)
    """Per-axis value removals applied to both full and PR test matrices.

    Outer key is the variation/axis ID (e.g., `os`, `python-version`).
    Inner list contains values to drop from that axis. Applied after
    replacements but before excludes, includes, and variations.
    """

    replace: dict[str, dict[str, str]] = field(default_factory=dict)
    """Per-axis value replacements applied to both full and PR test matrices.

    Outer key is the variation/axis ID (e.g., `os`, `python-version`).
    Inner dict maps old values to new values. Applied before removals,
    excludes, includes, and variations.
    """

    unstable: list[dict[str, str]] = field(default_factory=list)
    """Full-matrix-only combinations to flag continue-on-error in CI.

    Each entry is a dict of GitHub Actions matrix keys (like
    `{"click-version": "main"}`). Every full-matrix combination matching an
    entry gets a `state: unstable` value, which `tests.yaml` reads to set
    `continue-on-error`. Like `variations`, this applies to the full matrix
    only; the PR matrix stays a curated stable set.

    Prefer this over an `include` entry carrying `state: unstable`. `include`
    applies to both matrices, and in the PR matrix a key like `click-version`
    is not a base axis (another `include` injects it), so GitHub's expansion
    would add the directive to every PR job and overwrite it. `unstable` only
    touches the full matrix, sidestepping that hijack.
    """

    variations: dict[str, list[str]] = field(default_factory=dict)
    """Extra matrix dimension values added to the full test matrix only.

    Each key is a dimension ID (e.g., `os`, `click-version`) and its value
    is a list of additional entries. For existing dimensions, values are merged
    with the upstream defaults. For new dimension IDs, a new axis is created.
    Only affects the full matrix; the PR matrix stays a curated reduced set.
    """


@dataclass
class VulnerableDepsConfig:
    """Nested schema for `[tool.repomatic.vulnerable-deps]`."""

    sources: list[str] = field(
        default_factory=lambda: ["uv-audit", "github-advisories"],
    )
    """Advisory databases to consult for known vulnerabilities.

    Recognized values:

    - `"uv-audit"`: PyPA Advisory Database via `uv audit` (works locally
      and in CI without a GitHub token).
    - `"github-advisories"`: GitHub Advisory Database via the
      repository's Dependabot alerts (CI-only, requires a token with
      `Dependabot alerts: Read-only`).

    Sources are unioned and deduplicated per package by advisory
    identity: entries sharing an `advisory_id` or a cross-referenced
    CVE/GHSA/PYSEC alias are merged. Repositories that distrust GHSA, or
    have no Dependabot alerts enabled, can opt out with
    `sources = ["uv-audit"]`.
    """

    sync: bool = True
    """Whether the `fix-vulnerable-deps` job is enabled for this project.

    Projects that manage their own vulnerability remediation flow can set
    this to `false` to skip the autofix job.
    """


@dataclass
class WorkflowConfig:
    """Nested schema for `[tool.repomatic.workflow]`."""

    source_paths: list[str] | None = None
    """Source code directory names for workflow trigger `paths:` filters.

    When set, thin-caller and header-only workflows include `paths:` filters
    using these directory names (as `name/**` globs) alongside universal paths
    like `pyproject.toml` and `uv.lock`.

    When `None` (default), source paths are auto-derived from
    `[project.name]` in `pyproject.toml` by replacing hyphens with
    underscores, the universal Python convention. For example,
    `name = "extra-platforms"` automatically uses `["extra_platforms"]`.
    """

    extra_paths: list[str] = field(default_factory=list)
    """Literal entries to append to every workflow's `paths:` filter.

    Applies to thin-caller and header-only sync. Useful for repo-specific
    files that should re-trigger CI but are not detected by the canonical
    `paths:` filter (e.g., `install.sh`, `dotfiles/**`).

    Per-workflow overrides in `paths` ignore this list: when an entry exists
    for a given filename, that entry is treated as the complete list. To append
    entries to one workflow only, use `extend_paths`.
    """

    ignore_paths: list[str] = field(default_factory=list)
    """Literal entries to strip from every workflow's `paths:` filter.

    Useful for canonical entries that don't exist downstream (e.g.,
    `tests/**`, `uv.lock` in repos with no Python tests or lockfile).
    Match is by exact string equality. Applies before `extra_paths`.

    Per-workflow overrides in `paths` ignore this list.
    """

    paths: dict[str, list[str]] = field(default_factory=dict)
    """Per-workflow override of the `paths:` filter, keyed by filename.

    When a workflow filename appears here, its `paths:` blocks (in `push`,
    `pull_request`, etc.) are replaced wholesale with the listed entries.
    `source_paths`, `extra_paths`, `ignore_paths` and `extend_paths` do **not**
    apply when a per-workflow override is set: the list is treated as
    authoritative. An entry that upstream adds to the canonical list later never
    reaches that workflow: to only add entries to it, use `extend_paths`.

    Override only takes effect on triggers that already have a `paths:`
    filter in the canonical workflow. Workflows without `paths:` upstream
    keep their unrestricted trigger semantics.

    The `path-filter-matches` check of `lint-repo` fails on a filter that no
    tracked file but the workflow itself matches. The `path-filter-case` check
    warns about an entry that matches a tracked path only once case is
    ignored, like a `tests/**` entry in a repository whose tests live in
    `Tests/`.

    Example:

    ```toml
    [tool.repomatic.workflow.paths]
    "tests.yaml" = ["install.sh", "packages.toml", ".github/workflows/tests.yaml"]
    ```
    """

    extend_paths: dict[str, list[str]] = field(default_factory=dict)
    """Per-workflow entries to append to the `paths:` filter, keyed by filename.

    The per-workflow counterpart of `extra_paths`. The entries of a workflow are
    appended to its canonical list, after `source_paths`, `ignore_paths` and
    `extra_paths` apply. The canonical list still applies, so an entry that
    upstream adds to it later reaches the workflow on the next sync. A `paths`
    override would miss that entry.

    Ignored for a workflow that `paths` overrides: that list stays
    authoritative.

    Example:

    ```toml
    [tool.repomatic.workflow.extend-paths]
    "docs.yaml" = ["recipes/**"]
    ```
    """

    sync: bool = True
    """Whether workflow sync is enabled for this project.

    Projects that manage their own workflow files and do not want the autofix job
    to sync thin callers or headers can set this to `false`.
    """


@dataclass
class Config:
    """Configuration schema for `[tool.repomatic]` in `pyproject.toml`.

    This dataclass defines the structure and default values for repomatic configuration.
    Each field has a docstring explaining its purpose.
    """

    abandoned_versions: list[str] = field(default_factory=list)
    """Versions documented in the changelog but never published.

    A version reached only its `[changelog] Release vX.Y.Z` freeze and was then
    skipped (botched build, broken artifact, bad metadata) without rewriting
    history: the next release took its place. List those versions here
    so `lint-changelog` reports them as skipped (an info log line) instead of
    flagging them every run as `⚠ X.Y.Z: not found on PyPI`. Applies to both
    PyPI lookups and the git-tag fallback.
    """

    action_pins_sync: bool = field(
        default=True,
        metadata={CONFIG_PATH_METADATA_KEY: "action-pins.sync"},
    )
    """Whether the `sync-action-pins` job is enabled for this project.

    Bumps SHA-pinned GitHub Actions (`uses: owner/repo@<sha> # vX.Y.Z`) to the
    latest release passing the `minimum-release-age` cooldown. Projects that
    pin actions by hand can set this to `false`.
    """

    awesome_template_sync: bool = field(
        default=True,
        metadata={CONFIG_PATH_METADATA_KEY: "awesome-template.sync"},
    )
    """Whether awesome-template sync is enabled for this project.

    Repositories whose name starts with `awesome-` get their boilerplate synced
    from files bundled in `repomatic`. Set to `false` to opt out.
    """

    binaries_sync: bool = field(
        default=True,
        metadata={CONFIG_PATH_METADATA_KEY: "binaries.sync"},
    )
    """Whether the release pipeline records released binaries into the repository.

    When enabled, the `scan-virustotal` release job regenerates the binaries
    catalog (`docs/binaries.md` and `docs/assets/binaries.csv`) and publishes
    it, along with the scan history (`docs/assets/virustotal-scans.csv`),
    through one long-lived pull request that each release appends to: the
    contract documented in
    [`docs/operation-contracts.md`](https://repomatic.net/operation-contracts#scan-job-contract).
    Set to `false` to keep the repository untouched: binaries are still
    scanned on VirusTotal (seeding AV vendor databases), but no catalog page,
    CSV, or scan record is published.
    """

    blame_ignore_revs_sync: bool = field(
        default=True,
        metadata={CONFIG_PATH_METADATA_KEY: "blame-ignore-revs.sync"},
    )
    """Whether the `sync-blame-ignore-revs` job keeps `.git-blame-ignore-revs` current.

    The job runs only in a repository that has the file, and appends the commit
    of each merged formatter pull request to it. Projects that maintain the
    file by hand can set this to `false`.
    """

    bumpversion_sync: bool = field(
        default=True,
        metadata={CONFIG_PATH_METADATA_KEY: "bumpversion.sync"},
    )
    """Whether bumpversion config sync is enabled for this project.

    Projects that manage their own `[tool.bumpversion]` section and do not want
    the autofix job to overwrite it can set this to `false`.
    """

    cache: CacheConfig = field(default_factory=CacheConfig)
    """Binary cache configuration."""

    changelog_archive_location: str = field(
        default="",
        metadata={CONFIG_PATH_METADATA_KEY: "changelog.archive-location"},
    )
    """File path of the changelog archive, relative to the root of the repository.

    The archive holds older release sections split out of the live changelog to
    keep it small. Empty (the default) disables archive handling.

    When set, `lint-changelog` treats versions documented in the archive as
    present, so they are neither reported nor re-inserted as *orphans* (versions
    found on PyPI, GitHub, or git tags but missing from the changelog). The
    archive is frozen: its released entries are immutable and are not
    re-validated against their canonical release dates.
    """

    changelog_bullet_word_threshold: int = field(
        default=40,
        metadata={CONFIG_PATH_METADATA_KEY: "changelog.bullet-word-threshold"},
    )
    """Word count above which `lint-changelog` warns about a changelog bullet.

    A changelog entry is a release note, not a commit message: ideally one
    short sentence of 10 to 25 words stating what changed. `lint-changelog`
    emits a non-fatal warning for every bullet in the *unreleased* section
    longer than this many words, nudging verbose, implementation-heavy entries
    back toward a user-facing summary. Released sections are immutable and
    never flagged. Set to `0` to disable the check.
    """

    changelog_location: str = field(
        default="./changelog.md",
        metadata={CONFIG_PATH_METADATA_KEY: "changelog.location"},
    )
    """File path of the changelog, relative to the root of the repository."""

    debug_sync: bool = field(
        default=False,
        metadata={CONFIG_PATH_METADATA_KEY: "debug.sync"},
    )
    """Whether the `debug.yaml` workflow is deployed to this project.

    Opt-in: the workflow dumps the GitHub contexts and the runner's host probes
    across every build target, which answers a question a maintainer asks while
    chasing a runner difference and nothing else reads. Left on by default it
    spends a monthly matrix of runners, the scarce macOS and Windows ones
    included, producing logs nobody opens.
    """

    dep_sources_sync: bool = field(
        default=True,
        metadata={CONFIG_PATH_METADATA_KEY: "dep-sources.sync"},
    )
    """Whether the `sync-dep-sources` updater is enabled for this project.

    Swaps a dependency tracked from a git branch back to its released version
    once the release named by its `.dev` version floor ships on PyPI (see
    {mod}`repomatic.deps.sources` for the managed idiom). Projects that manage
    `[tool.uv.sources]` overrides by hand can set this to `false`.
    """

    dependency_graph: DependencyGraphConfig = field(
        default_factory=DependencyGraphConfig
    )
    """Dependency graph generation configuration."""

    dev_release_sync: bool = field(
        default=True,
        metadata={CONFIG_PATH_METADATA_KEY: "dev-release.sync"},
    )
    """Whether dev pre-release sync is enabled for this project.

    Projects that do not want a rolling draft pre-release maintained on
    GitHub can set this to `false`.
    """

    docs: DocsConfig = field(default_factory=DocsConfig)
    """Sphinx documentation generation configuration."""

    exclude: list[str] = field(default_factory=list)
    """Additional components and files to exclude from repomatic operations.

    Additive to the default exclusions,
    {data}`~repomatic.components.DEFAULT_EXCLUDED_COMPONENTS`. Bare names
    exclude an entire component (like `"workflows"`). Qualified
    `component/identifier` entries exclude a specific file within a component
    (like `"workflows/autolock.yaml"` or `"skills/repomatic-topics"`).

    Affects `repomatic init`. Explicit CLI positional arguments override this
    list.
    """

    github_releases_sync: bool = field(
        default=True,
        metadata={CONFIG_PATH_METADATA_KEY: "github-releases.sync"},
    )
    """Whether `sync-github-releases` rewrites drifted GitHub release notes.

    The command rebuilds the body of each GitHub release from its section of
    the changelog. Set to `false` for a project that edits its release notes on
    GitHub by hand: the command then reads and writes no release.
    """

    gitignore: GitignoreConfig = field(default_factory=GitignoreConfig)
    """`.gitignore` sync configuration."""

    include: list[str] = field(default_factory=list)
    """Components and files to force-include, overriding default exclusions.

    Use this to opt into a component of
    {data}`~repomatic.components.DEFAULT_EXCLUDED_COMPONENTS`. An ephemeral one,
    like `labels`, stays out: the commands that read its files regenerate them
    on demand. Each entry is subtracted from the effective exclude set
    (defaults + user `exclude`) and bypasses `RepoScope` filtering, so
    scope-restricted components (like awesome-only skills or the package-only
    `changelog`) are included regardless of repository type.
    Qualified entries (`component/file`) implicitly select the parent
    component. Same syntax as `exclude`.
    """

    labels: LabelsConfig = field(default_factory=LabelsConfig)
    """Repository label sync configuration."""

    lint_deps: LintDepsConfig = field(default_factory=LintDepsConfig)
    """Dependency shippability gate configuration."""

    lint_repo: LintRepoConfig = field(default_factory=LintRepoConfig)
    """Repository lint configuration."""

    mailmap_sync: bool = field(
        default=True,
        metadata={CONFIG_PATH_METADATA_KEY: "mailmap.sync"},
    )
    """Whether `.mailmap` sync is enabled for this project.

    Projects that manage their own `.mailmap` and do not want the autofix job
    to overwrite it can set this to `false`.
    """

    manpages_asset_name: str = field(
        default="",
        metadata={CONFIG_PATH_METADATA_KEY: "manpages.asset-name"},
    )
    """Filename stem (without the `.tar.gz` extension) for the man-page tarball
    uploaded to the GitHub release.

    Defaults to `<package-name>-manpages` when left empty and `manpages.script`
    is set. Has no effect when `manpages.script` is empty. The
    `manpages_asset_name` metadata key carries the resolved stem.
    """

    manpages_script: str = field(
        default="",
        metadata={CONFIG_PATH_METADATA_KEY: "manpages.script"},
    )
    """Click command target whose tree gets rendered as roff `.1` files and
    attached as a tarball asset on every GitHub release.

    Same shape the `click-extra wrap` CLI accepts: a `module:function` path
    (preferred for projects whose console-script entry point dispatches through
    a wrapper), an entry-point name, a `.py` file path, or a plain importable
    module name. Leave empty to disable release-attached man pages.

    The release job renders the tree with `click-extra wrap --help-format man`,
    so the project needs `click-extra >= 9` in its own environment.
    """

    metrics: MetricsConfig = field(default_factory=MetricsConfig)
    """What forges say about the repositories this project tracks, over time."""

    minimum_release_age: str = field(
        default="1 week",
        metadata={CONFIG_PATH_METADATA_KEY: "minimum-release-age"},
    )
    """Stabilization window before a new upstream release is adopted.

    Shared cooldown for the `sync-tool-versions`, `sync-action-pins`, and
    `sync-workflow-pins` jobs: a release is only proposed once it has been
    public for at least this long, giving upstream time to yank a bad cut. It
    also gates `repomatic run`'s ad-hoc installs at run time, so their
    transitive trees honor the same window: `uvx` tools via uv's
    `--exclude-newer`, npm tools via npm's `min-release-age`. `repomatic init`
    honors it too, while the running release is inside the window: a first
    adoption pins the newest release past it, and a repository that already
    pins an older release keeps every managed file at that pin until the pin
    moves (override with `--no-cooldown`). `repomatic init` also writes the same
    window into `[tool.uv] exclude-newer`, which guards `sync-uv-lock`, so
    `uv.lock` records the span the workflows install with. Accepts the same
    friendly durations (`8 days`, `2 weeks`, `36 hours`). Set to `0 days` to
    adopt releases immediately.
    """

    notification_max_unsubscribes: int = field(
        default=200,
        metadata={CONFIG_PATH_METADATA_KEY: "notification.max-unsubscribes"},
    )
    """Threads the unsubscribe workflow unsubscribes from per scheduled run.

    Inspection is not capped: the cutoff filter bounds what is fetched, and a
    batched lookup resolves fifty subjects per request. Each unsubscribe is two
    REST calls and about a second of wall clock, so this is where the budget
    goes. Raise it where a backlog needs more than one run to drain.

    Read at `repomatic init` time, not at run time: the unsubscribe job checks
    out nothing, so no `pyproject.toml` is on the runner to read. The value is
    baked into the generated thin caller, and a manual dispatch still overrides
    it.
    """

    notification_months: int = field(
        default=3,
        metadata={CONFIG_PATH_METADATA_KEY: "notification.months"},
    )
    """Inactivity a closed thread must reach before the unsubscribe workflow
    acts on it.

    Baked into the generated thin caller for the reason
    `notification.max-unsubscribes` is.
    """

    notification_unsubscribe: bool = field(
        default=False,
        metadata={CONFIG_PATH_METADATA_KEY: "notification.unsubscribe"},
    )
    """Whether the unsubscribe-threads workflow is enabled.

    Notifications are per-user across all repos. Enable on the single repo where
    you want scheduled cleanup of closed notification threads. Requires a classic
    PAT with `notifications` scope stored as `REPOMATIC_NOTIFICATIONS_PAT`.
    """

    nuitka_dev_targets: list[str] = field(
        default_factory=lambda: ["linux-arm64"],
        metadata={CONFIG_PATH_METADATA_KEY: "nuitka.dev-targets"},
    )
    """Nuitka build targets compiled on ordinary pushes, as a canary.

    An ordinary push to the default branch rebuilds binaries only for these
    targets: enough to catch a compilation break early, while freeing runner
    slots the full fleet would occupy on every code push just to refresh the
    rolling dev pre-release (a draft). The full target roster still builds on
    release commits, on the weekly `schedule` trigger, and on
    `workflow_dispatch`. Defaults to `["linux-arm64"]`, the fastest and
    cheapest builder. Set to `[]` to skip dev builds entirely.
    """

    nuitka_enabled: bool = field(
        default=True,
        metadata={CONFIG_PATH_METADATA_KEY: "nuitka.enabled"},
    )
    """Whether Nuitka binary compilation is enabled for this project.

    Projects with `[project.scripts]` entries that are not intended to produce
    standalone binaries (e.g., libraries with convenience CLI wrappers) can set this
    to `false` to opt out of Nuitka compilation.
    """

    nuitka_entry_points: list[str] = field(
        default_factory=list,
        metadata={CONFIG_PATH_METADATA_KEY: "nuitka.entry-points"},
    )
    """Which `[project.scripts]` entry points produce Nuitka binaries.

    List of CLI IDs (e.g., `["mpm"]`) to compile. When empty (the default),
    deduplicates by callable target: keeps the first entry point for each
    unique `module:callable` pair. This avoids building duplicate binaries
    when a project declares alias entry points (like both `mpm` and
    `meta-package-manager` pointing to the same function).
    """

    nuitka_extras: list[str] = field(
        default_factory=list,
        metadata={CONFIG_PATH_METADATA_KEY: "nuitka.extras"},
    )
    """`[project.optional-dependencies]` extras to install before the Nuitka build.

    List of extra names (like `["sbom"]`) to sync into the build venv before
    invoking Nuitka. By default the binary build only sees the project's base
    dependencies, which matches a bare `pip install <package>` and excludes
    optional features. Listing an extra here makes `repomatic run nuitka` call
    `uv sync --frozen --inexact --extra <name>` before the build so the binary
    can bundle the optional feature's third-party packages (paired with
    `--include-package` in `[tool.nuitka]` for imports guarded behind
    `try/except`).
    """

    nuitka_nofollow_imports: list[str] = field(
        default_factory=lambda: ["tkinter"],
        metadata={CONFIG_PATH_METADATA_KEY: "nuitka.nofollow-imports"},
    )
    """Module names Nuitka must not follow into the compiled binary.

    Each name is forwarded as a `--nofollow-import-to` flag by `repomatic run
    nuitka`. Defaults to `["tkinter"]`: `boltons.ecoutils` (in the dependency
    tree of every click-extra CLI) probes tkinter inside a guarded `try`/
    `except` import, which otherwise drags the whole Tcl/Tk stack into every
    binary. Excluded modules raise `ImportError` when imported at run time,
    which guarded imports absorb. GUI projects that really ship tkinter can
    set this to `[]`.
    """

    nuitka_unstable_targets: list[str] = field(
        default_factory=list,
        metadata={CONFIG_PATH_METADATA_KEY: "nuitka.unstable-targets"},
    )
    """Nuitka build targets allowed to fail without blocking the release.

    List of target names (e.g., `["linux-arm64", "windows-x64"]`) that are marked as
    unstable. Jobs for these targets will be allowed to fail without preventing the
    release workflow from succeeding.
    """

    pypi_package_history: list[str] = field(default_factory=list)
    """Former PyPI package names for projects that were renamed.

    When a project changes its PyPI name, older versions remain published under
    the previous name. List former names here so `lint-changelog` can fetch
    release metadata from all names and generate correct PyPI URLs.
    """

    release_assets: list[str] = field(
        default_factory=list,
        metadata={CONFIG_PATH_METADATA_KEY: "release-assets"},
    )
    """Extra asset filenames attached to every GitHub release.

    Each listed file must be produced by a job the consumer defines in its own
    release workflow (alongside the `build` lane the engine call already gates
    on) and uploaded as a run artifact named `release-asset-<filename>`. The
    engine's `extra-assets` job downloads the artifacts, attests them with the
    same provenance chain as the compiled binaries, and attaches them to the
    release draft before publication locks it (GitHub immutable releases).

    The build code stays in the downstream repository as regular workflow
    code, reviewed and linted there: the engine never executes
    consumer-supplied commands. Filenames must be space-free, as they travel
    through a space-separated job environment variable. Leave empty to
    disable, which keeps the job silent.
    """

    settings_location: str = field(
        default="./.claude/settings.json",
        metadata={CONFIG_PATH_METADATA_KEY: "settings.location"},
    )
    """Path to the agent's project settings file, relative to the repository root.

    Only the `plugin` component writes here, merging the marketplace and
    enablement keys it owns into whatever the file already holds.
    """

    setup_guide: bool = True
    """Whether the setup guide issue is enabled for this project.

    Projects that do not need `REPOMATIC_PAT` or manage their
    own PAT setup can set this to `false` to suppress the setup guide issue.
    """

    site_cloudflare_compatibility_date: str = field(
        default="",
        metadata={CONFIG_PATH_METADATA_KEY: "site.cloudflare-compatibility-date"},
    )
    """Workers runtime date the Cloudflare Pages project is pinned to.

    A `YYYY-MM-DD` date, compared and enforced by `repomatic cloudflare-pages`
    against the live project's `deployment_configs`, on both the production and
    preview environments. Inert while the project has no Pages Functions, which
    is exactly how it drifts unnoticed: the value only starts mattering the
    moment a Function is added, long after anyone last chose it. Empty (the
    default) leaves the live value unmanaged.

    This is server-side state, not the `wrangler.toml` key of the same name:
    Cloudflare honours the project's own configuration, and the file only
    matters to a build that a Direct Upload project never runs. `lint-repo`
    warns when a committed `wrangler.toml` disagrees, so the repository states
    one value rather than two.
    """

    site_cloudflare_placement: str = field(
        default="",
        metadata={CONFIG_PATH_METADATA_KEY: "site.cloudflare-placement"},
    )
    """Smart Placement mode declared for the Cloudflare Pages project.

    `smart` or `off`, compared and enforced by `repomatic cloudflare-pages` on
    both environments. For a static site it changes nothing measurable and
    costs nothing; declaring it means the dashboard toggle stops looking like
    an accident. Empty (the default) leaves the live value unmanaged.
    """

    site_cloudflare_project: str = field(
        default="",
        metadata={CONFIG_PATH_METADATA_KEY: "site.cloudflare-project"},
    )
    """Name of the Cloudflare Pages project the site deploys into.

    Empty (the default) names the project after the repository, which is what
    the deploy job falls back to. Set it when the project predates repomatic or
    otherwise cannot carry the repository's name: renaming a live Pages project
    would move the `<project>.pages.dev` hostname every custom domain CNAMEs
    through.
    """

    site_cloudflare_r2_bucket: str = field(
        default="",
        metadata={CONFIG_PATH_METADATA_KEY: "site.cloudflare-r2-bucket"},
    )
    """R2 bucket that serves the site's files over the Cloudflare Pages limit.

    Direct Upload rejects any file over 25 MiB. With a bucket declared, the
    deploy moves each such file there and redirects its path to the copy,
    through `repomatic cloudflare-r2 --offload`. Empty (the default) drops the
    file instead: everything else still publishes, then the deploy job fails
    with an error pointing here. Goes with `site.cloudflare-r2-domain`.
    """

    site_cloudflare_r2_domain: str = field(
        default="",
        metadata={CONFIG_PATH_METADATA_KEY: "site.cloudflare-r2-domain"},
    )
    """Hostname that serves `site.cloudflare-r2-bucket`, like `files.example.com`.

    A custom domain on a zone of the same Cloudflare account, attached by
    `repomatic cloudflare-r2 --create`. The redirects the offload writes point
    there. The bucket's `r2.dev` URL cannot replace it: Cloudflare rate-limits
    that URL and meant it for development only.
    """

    site_deploy: str = field(
        default="github-pages",
        metadata={CONFIG_PATH_METADATA_KEY: "site.deploy"},
    )
    """Where this repository's built site is published.

    `github-pages`, the default, has the Docs workflow upload the Sphinx tree
    as a Pages artifact and deploy it with the repository's own OIDC identity:
    no stored credential, and nothing to configure beyond enabling Pages.

    `cloudflare-pages` uploads it to a Cloudflare Pages project instead, named
    per `site.cloudflare-project`, through `wrangler pages deploy`. That path
    needs one repository secret, `CLOUDFLARE_API_TOKEN`, and it trades the
    OIDC deploy for a long-lived token: the Docs workflow's monthly run is
    what surfaces its expiry, since Cloudflare warns about neither an
    approaching lapse nor a passed one.

    A property of the site rather than of Sphinx. A repository whose site is
    built by its own workflow (a Pelican blog, a hand-rolled static tree)
    declares the target here too: that is what turns on the credential checks,
    the setup-guide step and the Cloudflare drift job for it, even though the
    Docs workflow's own Sphinx build never runs.

    Choose Cloudflare for what the edge can do rather than for speed. A custom
    domain on Cloudflare Pages carries its own certificate, so the zone's apex
    can be proxied, which is what a `_redirects` file, a real `404.html` and
    any edge rule on the apex all depend on.
    """

    site_path_prefix: str = field(
        default="",
        metadata={CONFIG_PATH_METADATA_KEY: "site.path-prefix"},
    )
    """Path of the site on its host, like `app` for `https://example.com/app/`.

    For a site that shares its host with another one. A Worker or another
    proxy on that host sends each request under the prefix to the Cloudflare
    Pages project, with its path unchanged, so the project must serve the
    prefix itself. Before the upload, `repomatic cloudflare-pages --nest` moves
    the built tree into a folder of that name. It moves `_redirects` and
    `_headers` back to the root, where Cloudflare reads them, with each of
    their paths under the prefix.

    Write one folder name or more, joined by `/`, with no slash at either end:
    `app` or `docs/v2`. Empty (the default) serves the site from the root of
    its host. Only the Cloudflare deploy job nests the tree, so a prefix needs
    `site.deploy` set to `cloudflare-pages`.
    """

    skills_location: str = field(
        default="./.claude/skills/",
        metadata={CONFIG_PATH_METADATA_KEY: "skills.location"},
    )
    """Directory prefix for skill folders, relative to the repository root.

    Skill files are written as `{skills_location}/{skill-id}/SKILL.md`.
    Useful for repositories where `.claude/` is not at the root (like
    dotfiles repos that store configs under a subdirectory).
    """

    sphinx_builder: str = field(
        default="html",
        metadata={CONFIG_PATH_METADATA_KEY: "sphinx.builder"},
    )
    """Sphinx builder producing the deployed documentation site.

    The default `html` writes `page.html`, so the site serves `/page.html`.
    Setting it to `dirhtml` writes `page/index.html` instead, so the same page
    serves at `/page/` and the published URLs carry no extension, which is the
    shape search engines and most static hosts expect.

    A Sphinx setting a project cannot make in its own `conf.py`, hence a
    config key: the builder is chosen on the command line, and `docs.yaml` is
    what runs it. Switching an already-published site republishes every URL it
    has: the old paths stop existing, so the repository's own absolute
    self-links (readme, packaging specs) move in the same commit, and whatever
    fronts the site redirects the old ones.
    """

    sphinx_fail_on_warning: bool = field(
        default=False,
        metadata={CONFIG_PATH_METADATA_KEY: "sphinx.fail-on-warning"},
    )
    """Fail the documentation build on any Sphinx warning.

    `docs.yaml` then passes `--fail-on-warning` to `sphinx-build`, so a warning
    stops the deploy. Off by default, so a site that builds with warnings keeps
    deploying. The build reads in parallel, so an extension that does not
    declare itself safe for a parallel read fails it too.

    Like `sphinx.builder`, a command-line option that `conf.py` cannot set. To
    fail on some warning types only, list them in the
    `click_extra_fail_on_warnings` value of `conf.py` instead.
    """

    subagents_location: str = field(
        default="./.claude/agents/",
        metadata={CONFIG_PATH_METADATA_KEY: "subagents.location"},
    )
    """Directory prefix for subagent definitions, relative to the repository root.

    Subagent files are written as `{subagents_location}/{agent-id}.md`.
    Useful for repositories where `.claude/` is not at the root (like
    dotfiles repos that store configs under a subdirectory).
    """

    sync_runner_images: SyncRunnerImagesConfig = field(
        default_factory=SyncRunnerImagesConfig
    )
    """Runner image pull request configuration."""

    test_matrix: TestMatrixConfig = field(
        default_factory=TestMatrixConfig,
        metadata={
            CONFIG_PATH_METADATA_KEY: "test-matrix",
            NORMALIZE_KEYS_METADATA_KEY: False,
        },
    )
    """Per-project customizations for the GitHub Actions CI test matrix.

    Keys inside this section are GitHub Actions matrix identifiers (e.g.,
    `os`, `python-version`) and must not be normalized to snake_case.
    """

    tool_versions_sync: bool = field(
        default=True,
        metadata={CONFIG_PATH_METADATA_KEY: "tool-versions.sync"},
    )
    """Whether the `sync-tool-versions` job is enabled for this project.

    Bumps every tool in the `repomatic run` registry to the latest release
    passing the `minimum-release-age` cooldown (GitHub releases for binary
    tools, PyPI for the rest), recomputing binary checksums in the same pass.
    Projects that pin tool versions by hand can set this to `false`.
    """

    upstream_pin_sync: bool = field(
        default=True,
        metadata={CONFIG_PATH_METADATA_KEY: "upstream-pin.sync"},
    )
    """Whether `repomatic init --upgrade` moves this repository to a newer `repomatic`.

    The `sync-repomatic` job passes `--upgrade`, so it opens one pull request
    moving the upstream `uses:` pin to the newest release past the
    `minimum-release-age` cooldown, with every managed file regenerated by that
    release. Set to `false` to keep the job syncing files at the release already
    pinned.
    """

    uv_lock_sync: bool = field(
        default=True,
        metadata={CONFIG_PATH_METADATA_KEY: "uv-lock.sync"},
    )
    """Whether `uv.lock` sync is enabled for this project.

    Projects that manage their own lock file strategy and do not want the
    `sync-uv-lock` job to run `uv lock --upgrade` can set this to `false`.
    """

    vulnerable_deps: VulnerableDepsConfig = field(default_factory=VulnerableDepsConfig)
    """Vulnerable dependency detection and remediation configuration."""

    workflow: WorkflowConfig = field(default_factory=WorkflowConfig)
    """Workflow sync configuration."""

    workflow_pins_ignore: list[str] = field(
        default_factory=list,
        metadata={CONFIG_PATH_METADATA_KEY: "workflow-pins.ignore"},
    )
    """Packages whose workflow pins `sync-workflow-pins` leaves as written.

    The job moves every exact literal to the newest release past the cooldown,
    a new major included, so a pin held below a release that breaks the job
    comes back as a proposal on every run. Naming the package here is the
    one-line commit that keeps it where it is:

    ```toml
    [tool.repomatic]
    # tree-sitter 0.26 crashes the analyzer this job runs.
    workflow-pins.ignore = [ "tree-sitter" ]
    ```

    Names are npm or PyPI package names, an `owner/repo` slug for a
    `gh release download` tag, and `uv` for the `version:` of
    `astral-sh/setup-uv`. The upstream toolkit's own pin is the exception: it
    follows the `uses:` refs, whatever this list says.
    """

    workflow_pins_sync: bool = field(
        default=True,
        metadata={CONFIG_PATH_METADATA_KEY: "workflow-pins.sync"},
    )
    """Whether the `sync-workflow-pins` job is enabled for this project.

    Bumps version literals embedded in workflow YAML (npm `pkg@x` installs,
    `uvx` and `--with` PyPI pins, the tag of a `gh release download` command,
    and the uv `version:` of `astral-sh/setup-uv`) to the latest release passing
    the `minimum-release-age` cooldown. Projects that pin these by hand can set
    this to `false`.
    """

    def __post_init__(self) -> None:
        """Reject the site settings no deploy can honor.

        A `site.deploy` target nothing implements would otherwise read as a
        workflow that runs and publishes nowhere, and a
        `site.cloudflare-placement` value the Pages API would bounce far from
        the line that caused it. An R2 bucket and its domain must come as a
        pair, and the domain must be a bare hostname: the offload builds
        ``https://{domain}/{key}`` URLs from it. A path prefix needs the
        Cloudflare target, whose deploy job alone nests the tree, and the shape
        of {data}`SITE_PATH_PREFIX_RE`.
        """
        if self.site_deploy not in SITE_DEPLOY_TARGETS:
            targets = ", ".join(sorted(SITE_DEPLOY_TARGETS))
            msg = (
                f"Unsupported site.deploy {self.site_deploy!r}. Pick one of: {targets}."
            )
            raise ValueError(msg)
        if self.site_cloudflare_placement not in CLOUDFLARE_PLACEMENT_MODES:
            modes = ", ".join(
                sorted(mode for mode in CLOUDFLARE_PLACEMENT_MODES if mode)
            )
            msg = (
                f"Unsupported site.cloudflare-placement"
                f" {self.site_cloudflare_placement!r}. Pick one of: {modes}."
            )
            raise ValueError(msg)
        if bool(self.site_cloudflare_r2_bucket) != bool(self.site_cloudflare_r2_domain):
            msg = (
                "site.cloudflare-r2-bucket and site.cloudflare-r2-domain go"
                " together: the offload needs a bucket to upload to and a host"
                " to redirect to."
            )
            raise ValueError(msg)
        if "/" in self.site_cloudflare_r2_domain:
            msg = (
                f"site.cloudflare-r2-domain {self.site_cloudflare_r2_domain!r}"
                " must be a bare hostname, like files.example.com."
            )
            raise ValueError(msg)
        prefix = self.site_path_prefix
        if prefix and self.site_deploy != "cloudflare-pages":
            msg = (
                f"site.path-prefix {prefix!r} needs site.deploy set to"
                " cloudflare-pages: no other deploy job nests the site."
            )
            raise ValueError(msg)
        if prefix and not SITE_PATH_PREFIX_RE.fullmatch(prefix):
            msg = (
                f"site.path-prefix {prefix!r} must be folder names joined by /,"
                " with no slash at either end, like app or docs/v2."
            )
            raise ValueError(msg)

    def cloudflare_project(self, repo_name: str) -> str:
        """The Cloudflare Pages project the site of *repo_name* deploys into.

        :param repo_name: The repository name, which names the project when
            `site.cloudflare-project` does not.
        :return: The project name, empty when neither names one.
        """
        return self.site_cloudflare_project or repo_name

    def is_enabled(self, key: str) -> bool:
        """Whether the `[tool.repomatic]` setting at the dotted *key* is on.

        A key reaches its field one of two ways. `metrics.sync` is a key of a
        nested table ({class}`MetricsConfig`), while `notification.unsubscribe`
        is a flat field whose dotted path is only its metadata. The map from
        {func}`config_key_paths` resolves both, so a caller names the key the
        user writes and never the attribute that stores it.

        :param key: A dotted `[tool.repomatic]` key, like `debug.sync`.
        :return: The truth value of the setting.
        :raises ValueError: When *key* names no field. A gate wired to a key
            that does not exist would otherwise read as a feature switched off.
        """
        path = config_key_paths().get(key)
        if path is None:
            msg = f"[tool.repomatic] has no {key!r} key."
            raise ValueError(msg)
        node: object = self
        for attribute in path:
            node = getattr(node, attribute)
        return bool(node)


def _field_key(schema_field: Field[Any]) -> str:
    """The `[tool.repomatic]` key segment of one dataclass field.

    The metadata path wins when the field sets one; otherwise the field name is
    kebab-cased (`setup_guide` becomes `setup-guide`). That is the rule
    click-extra applies when it reads the table.
    """
    path = schema_field.metadata.get(CONFIG_PATH_METADATA_KEY)
    return str(path) if path else schema_field.name.replace("_", "-")


@cache
def config_key_paths() -> dict[str, tuple[str, ...]]:
    """Map every dotted `[tool.repomatic]` key to the attributes that store it.

    Built once from the field metadata of {class}`Config`, recursing into the
    nested tables: `metrics.sync` maps to `("metrics", "sync")`, and the flat
    `debug.sync` field to `("debug_sync",)`.

    :return: The attribute path of each leaf key, keyed by the dotted key.
    """
    paths: dict[str, tuple[str, ...]] = {}

    def walk(schema: type[Any], prefix: str, attributes: tuple[str, ...]) -> None:
        for schema_field in fields(schema):
            key = f"{prefix}{_field_key(schema_field)}"
            path = (*attributes, schema_field.name)
            # A nested table is the one field whose default is built by its
            # own dataclass.
            factory: object = schema_field.default_factory
            if is_dataclass(factory) and isinstance(factory, type):
                walk(factory, f"{key}.", path)
            else:
                paths[key] = path

    walk(Config, "", ())
    return paths


def config_reference() -> list[tuple[str, str, Any, str]]:
    """The `[tool.repomatic]` reference: one row per configuration key.

    Introspection comes from click-extra's `schema_field_infos()`: the dotted
    kebab-case key, the type annotation, the default and the summary of the
    attribute docstring of every leaf field. The `show-config` command renders
    the rows.

    :return: `(key, type_hint, default, summary)` rows, in field order.
    """
    return [
        (info.key, info.type_hint, info.default, info.summary)
        for info in schema_field_infos(Config)
    ]


_UNKNOWN_KEYS_WARNED: set[Path] = set()
"""Projects whose unknown `[tool.repomatic]` keys were already reported.

Every helper needing a setting (cache TTLs, tool cooldowns) re-loads the
config, so a single stale key would otherwise be re-warned on each call,
drowning one actionable line in a dozen duplicates per invocation.
"""

_CONFIG_CACHE: dict[int, tuple[Mapping[str, Any], Config]] = {}
"""Loaded `Config` instances, keyed by the identity of the parse they came from.

Rebuilding a `Config` walks the whole schema through click-extra's dataclass
instantiation (~0.6 ms), and the hot paths re-load it constantly: every HTTP
cache access resolves {func}`repomatic.cache.cache_dir` and every PyPI, npm and
GitHub lookup re-reads its TTL, so a dependency sweep pays for hundreds of
identical rebuilds. `read_pyproject_toml` returns the *same* document for an
unchanged file (its own cache is keyed on mtime and size), so that object's
identity is the file's identity: the entry keeps a strong reference to the
keyed document, both to pin its `id` and to guard against reuse. An edited file
parses into a new document and misses the cache naturally.

Safe to share unguarded for the same reason the parse cache is: no production
caller mutates a loaded `Config` (tests that flip flags build their own
`Config()` directly). Cleared wholesale past {data}`_CONFIG_CACHE_MAX` entries,
a bound only a test session churning through fixture projects ever reaches.
"""

_CONFIG_CACHE_MAX = 64
"""Entry count past which {data}`_CONFIG_CACHE` is reset."""

_published_config: Config | None = None
"""The configuration of the running command, once {func}`publish_config` sets it.

A module-level slot rather than a context variable: the worker threads of
`click_extra.run_jobs` read it too, and a thread does not inherit the context
variables of the thread that started it.
"""


def publish_config(config: Config | None) -> None:
    """Make *config* the configuration of the running command.

    The CLI resolves its configuration through click-extra: an upward search
    from the working directory, the user configuration folder, or a `--config`
    file. A library helper that reads a setting on its own (a cache TTL, the
    install cooldown of `repomatic run`) calls {func}`load_repomatic_config`
    with no argument, which reads `./pyproject.toml` alone. Publishing the CLI's
    config makes both answer the same, so one command sees one configuration.

    :param config: The resolved configuration, or `None` to clear the slot.
    """
    global _published_config
    _published_config = config


def _is_working_directory(project_root: Path | None) -> bool:
    """Whether *project_root* names the working directory.

    `None` names it by convention. A root that cannot be resolved names
    something else.
    """
    if project_root is None:
        return True
    try:
        return project_root.resolve() == Path.cwd().resolve()
    except OSError:
        return False


def load_repomatic_config(
    pyproject_data: Mapping[str, Any] | None = None,
    *,
    project_root: Path | None = None,
) -> Config:
    """Load `[tool.repomatic]` config merged with `Config` defaults.

    Delegates to click-extra's schema-aware dataclass instantiation, which
    handles normalization, flattening, nested dataclasses, and opaque field
    extraction automatically based on field metadata and type hints. The
    `[tool.repomatic]` table is converted to plain data first, so the
    `Config` never holds a `tomlrt` object.

    Loads are memoized per parsed document (see `_CONFIG_CACHE`), so
    treat the returned instance as read-only.

    :param pyproject_data: Pre-parsed `pyproject.toml` content. When set, the
        configuration is built from it alone.
    :param project_root: Directory holding the `pyproject.toml` to read when
        *pyproject_data* is `None`. Defaults to the working directory. For the
        working directory, the configuration {func}`publish_config` published
        wins over the file.
    """
    warn_unknown = True
    if pyproject_data is None:
        if _published_config is not None and _is_working_directory(project_root):
            return _published_config
        root = Path() if project_root is None else project_root
        pyproject_data = read_pyproject_toml(root)
        # Warn about unknown keys once per project and process: the resolved
        # pyproject.toml path is the project's identity.
        pyproject_path = (root / "pyproject.toml").resolve()
        warn_unknown = pyproject_path not in _UNKNOWN_KEYS_WARNED
        _UNKNOWN_KEYS_WARNED.add(pyproject_path)

    cached = _CONFIG_CACHE.get(id(pyproject_data))
    if cached is not None and cached[0] is pyproject_data:
        return cached[1]

    user_config = pyproject_data.get("tool", {}).get("repomatic", {})
    # A cached `tomlrt` document carries live tables, which a `Config` must not
    # hold: they do not serialize like plain data, and they are shared.
    to_dict = getattr(user_config, "to_dict", None)
    if to_dict is not None:
        user_config = to_dict()

    # The [tool.repomatic] section is schema-only (the CLI group runs with
    # included_params=()), so warn_unknown flags any key the schema does not
    # know as a typo, nested tables included.
    schema_callable = make_schema_callable(
        Config, strict=False, warn_unknown=warn_unknown
    )
    assert schema_callable is not None
    config: Config = schema_callable(user_config)
    if len(_CONFIG_CACHE) >= _CONFIG_CACHE_MAX:
        _CONFIG_CACHE.clear()
    _CONFIG_CACHE[id(pyproject_data)] = (pyproject_data, config)
    return config
