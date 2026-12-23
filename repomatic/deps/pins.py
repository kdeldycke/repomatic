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

"""Self-hosted dependency-version updaters: the replacement for Renovate.

Backs the `sync-tool-versions`, `sync-action-pins`, and `sync-workflow-pins`
commands. Each discovers the latest eligible upstream version from a datasource
(GitHub releases, PyPI, or npm), gated by the shared `[tool.repomatic]
minimum-release-age` cooldown (the GitHub/PyPI/npm counterpart to uv's
`exclude-newer`, which guards `sync-uv-lock`), then rewrites the pinned version
in place.

The datasource adapters and version selection live here; the file I/O and
checksum recompute that the commands drive stay in {mod}`repomatic.deps.sync`.
The string-level helpers (`set_tool_version`, `find_action_pins`,
`find_workflow_literals`, and the `apply_*` rewriters) are pure so they can be
unit-tested without network access.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import StrEnum
from functools import cache
from typing import NamedTuple

from click_extra import parse_friendly_duration
from packaging.specifiers import InvalidSpecifier, SpecifierSet

from ..git_ops import FULL_SHA_PATTERN
from ..github.gh import api_headers
from ..github.releases import (
    GitHubReleasesUnavailable,
    extract_version,
    get_release_tags,
)
from ..http import FetchError, get_text
from ..humanize import SECONDS_PER_DAY
from ..npm import NPM_PACKAGE_URL, npm_release_dates
from ..pypi import PYPI_PACKAGE_URL, pypi_release_dates
from ..release.self_pin import (
    add_cooldown_exemption,
    align_inline_pins,
    find_inline_pins,
)
from ..tooling.registry import ToolBackend
from ..versions import is_newer, safe_version

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    # An alias, because `Candidate` names one of its own fields `date`.
    from datetime import date as Day

    from packaging.version import Version

    from ..tooling.registry import ToolSpec

MINIMUM_RELEASE_AGE_URL = "https://repomatic.net/configuration#minimum-release-age"
"""Docs anchor for the `minimum-release-age` cooldown, linked from PR bodies."""

MIN_AGE_HELD_BACK_NOTE = (
    "Newer releases already published but withheld because they are still"
    f" inside the [`minimum-release-age`]({MINIMUM_RELEASE_AGE_URL}) cooldown"
    " window."
)
"""Intro paragraph for the version-sync held-back section.

The GitHub/PyPI/npm counterpart to
{data}`repomatic.deps.report.EXCLUDE_NEWER_HELD_BACK_NOTE`.
"""

ACTION_PIN_RE = re.compile(
    r"(?P<prefix>uses:\s*)"
    r"(?P<slug>[\w.-]+/[\w.-]+)"
    rf"@(?P<sha>{FULL_SHA_PATTERN})"
    r"(?P<gap>\s*#\s*)"
    r"(?P<ref>v?\d[\w.-]*)"
)
"""Match a SHA-pinned GitHub Action `uses:` reference with its version comment.

The SHA is a full one of either {class}`~repomatic.git_ops.ObjectFormat`: an
action repository whose format is `sha256` gives a 64-character pin.

The `slug/slug@<sha>` shape only matches `owner/repo` actions, so local
`./…` refs and reusable-workflow refs carrying a subpath
(`owner/repo/.github/workflows/x.yaml@…`) are skipped automatically.
"""

# npm install commands: `npm install awesome-lint@2.3.0`.
#
# `npx` counts too, and is the more common spelling in a workflow: it runs a tool
# once without installing it, which is exactly what CI wants. Left out, an
# `npx --yes html-validate@10.1.1` pin was the one version literal in a workflow
# that nothing walked forward. Its flags sit between the command and the package
# (`--yes`, `--quiet`), so they are skipped over rather than assumed absent, and
# the leading `-` in the flag pattern keeps it from swallowing the package name.
_NPM_PIN = r'"?(?P<package>@?[a-z0-9-]+(?:/[a-z0-9-]+)?)@(?P<version>[0-9][0-9.]*)"?'
_NPM_LITERAL_RE = re.compile(
    r"(?P<command>npm\s+(?:install|i|add)|npx)\s+(?:-{1,2}[a-z-]+\s+)*" + _NPM_PIN
)

# The next package of the `npm install` command of a `_NPM_LITERAL_RE` match,
# matched from where the package before it ends. One install names its packages
# side by side, and a folded `run: >` block can put each on a line of its own:
# `npm install --no-save apricot@1.0.0 apricot-config@2.0.0`. Read alone, the
# first one moves past the peer range that the others declare for it. `npx` runs
# its first package, so the words after it are arguments, never pins.
_NPM_NEXT_LITERAL_RE = re.compile(r"\s+(?:-{1,2}[a-z-]+\s+)*" + _NPM_PIN)

# Python pins in uv/uvx commands: `uvx 'papaya-cli==11.2.8'`,
# `--with 'pkg[extra]==1.2.3'`.
#
# The text between the command and the pin can hold whole quoted arguments, so a
# pin that follows one is found too: `--with 'apricot<2' --from 'papaya==1.2'`.
# A quote in that text always opens a string that the next quote closes, so the
# closing quote of one argument never pairs with the opening quote of the next.
_PYPI_ARGUMENTS = r"(?:[^'\n]|'[^'\n]*')*?"
_PYPI_PIN = (
    r"'(?P<package>[a-z][a-z0-9._-]*)(?:\[[^\]]+\])?==(?P<version>[0-9][0-9.]*)'"
)
_PYPI_LITERAL_RE = re.compile(r"(?:uvx?|--with)" + _PYPI_ARGUMENTS + _PYPI_PIN)

# The next pin on the line of a `_PYPI_LITERAL_RE` match, matched from where the
# previous pin ends. A `_PYPI_LITERAL_RE` match stops at the first pin after its
# `uv`, `uvx` or `--with`, so this one reads the pins after it on the same line:
# `--with 'apricot==1.0' --from 'papaya==1.2'`.
_PYPI_NEXT_LITERAL_RE = re.compile(_PYPI_ARGUMENTS + _PYPI_PIN)

# A `uv` or `uvx` command word. The lookarounds leave out the `uv` of a longer
# word (`setup-uv`, `uvloop`) and of a quoted package name (`'uv==0.9.0'`).
_UV_COMMAND_RE = re.compile(r"(?<![\w.'-])uvx?(?![\w.-])")

# A uv command that installs into the virtual environment of the job, from its
# `uv` to its subcommand: `uv run`, `uv --directory docs run`, `uv --no-progress
# pip install`. A global option can take the next word as its value. `uv tool
# run`, `uv tool install` and `uvx` do not match.
_UV_VENV_COMMAND_RE = re.compile(
    r"uv(?:\s+-\S+(?:\s+[^\s-]\S*)?)*?\s+(?:run|pip\s+install)\s"
)

# A line that opens with an option, like `--with 'apricot==1.0'`. In a folded
# `run: >` block, such a line continues the command of the line above it. The
# `- ` of a YAML sequence item is no option.
_CONTINUATION_RE = re.compile(r"[^\S\n]*-\S")

# Release assets fetched by tag: `gh release download v0.3.2 --repo owner/repo`.
#
# The tag is the pin, so it has to come right after `download`. The options
# between it and `--repo` (`--pattern`, `--output`, `--clobber`) are skipped
# over, across the line breaks of a folded `run: >` block or a `\` continuation.
# An option value never starts with `-`, which keeps `--repo` from passing for
# the value of the flag before it. A bare `gh release download` names no tag and
# fetches the newest release, so it is no pin and never matches.
_GH_RELEASE_LITERAL_RE = re.compile(
    r"\bgh\s+release\s+download\s+"
    r"(?P<tag>v?[0-9][0-9A-Za-z.+-]*)"
    r"(?:[\s\\]+-{1,2}[A-Za-z][\w-]*"
    r"""(?:[= ](?:"[^"\n]*"|'[^'\n]*'|[^\s"'\\-][^\s\\]*))?)*?"""
    r"""[\s\\]+(?:--repo|-R)[= ]["']?(?P<repo>[\w.-]+/[\w.-]+)"""
)

SETUP_UV_PACKAGE = "uv"
"""PyPI project backing the `astral-sh/setup-uv` version pin."""

SETUP_UV_SLUG = "astral-sh/setup-uv"
"""Action slug provisioning uv, whose own pin decides what CI can verify."""

SETUP_UV_CHECKSUMS_PATH = "src/download/checksum/known-checksums.json"
"""Path of the checksum table inside the {data}`SETUP_UV_SLUG` repository.

The layout of every release since `v10.1.0`. An older pin holds the table
inline in a TypeScript file instead, which reads as an unknown table: the uv
pin then holds until `sync-action-pins` moves the action past it.
"""

GITHUB_API_CONTENTS_URL = (
    "https://api.github.com/repos/{slug}/contents/{path}?ref={ref}"
)
"""GitHub API URL for reading one file at one commit.

Requested with the `raw` media type, so the body arrives verbatim: the JSON
form base64-encodes it and caps out at 1 MB, and the checksum table is already
past half of that.
"""

_SETUP_UV_CHECKSUM_KEY_RE = re.compile(r'"[a-z0-9_-]+-(?P<version>\d+\.\d+\.\d+)"')
"""Match the uv version tail of a `KNOWN_CHECKSUMS` key.

Keys are ``{target-triple}-{version}`` (`aarch64-apple-darwin-0.12.4`). The
triple has no fixed segment count (`arm-unknown-linux-musleabihf` against
`x86_64-apple-darwin`), so the version anchors the match instead: the leading
character class holds no dot, which is what stops it eating into the version.
"""

# The uv build `astral-sh/setup-uv` installs, as a `version:` input on the step.
_SETUP_UV_VERSION_RE = re.compile(
    rf"uses:[^\S\n]*astral-sh/setup-uv@{FULL_SHA_PATTERN}[^\n]*\n"
    # Intervening `with:` line, sibling inputs and their comments. Lazy, so the
    # match stops at this step's own `version:` rather than a later step's.
    r"(?:[^\S\n]+(?:with:|#[^\n]*|[a-z][a-z0-9-]*:[^\n]*)\n)*?"
    r"[^\S\n]+version:[^\S\n]*"
    r'"(?P<version>[0-9][0-9.]*)"'
)
"""Match the uv version pinned on a `setup-uv` step.

```{note}
Without this pin `setup-uv` installs the newest uv satisfying `required-version`,
which leaves the tool that enforces every other cooldown installed without one.
The two knobs are deliberately different: `required-version` stays a lower bound,
so contributors and downstream repos are never capped, while this pin fixes what
CI downloads and `sync-workflow-pins` walks it forward once a uv release clears
`minimum-release-age`.
```

Every `setup-uv` step must carry the input, which `tests/test_workflows.py`
enforces: the lazy middle section stops at the first `version:` it finds, so a
step missing one would otherwise borrow the next step's.
"""


@dataclass(frozen=True)
class Candidate:
    """A single release version offered by a datasource.

    Its date and version are parsed once, at construction, since every
    selection sweep over a datasource's releases compares both.
    """

    version: str
    """Comparable, display version (like `1.7.12`)."""

    date: str
    """Publication date in `YYYY-MM-DD` format."""

    ref: str
    """Upstream reference to pin downstream.

    The raw git tag for GitHub releases (needed to resolve the commit SHA and
    write the pin comment); identical to `version` for PyPI and npm.
    """

    requires_python: str = ""
    """The `requires-python` of a PyPI release, empty when it declares none.

    Always empty for a GitHub or npm release.
    """

    released: Day | None = field(init=False, repr=False, compare=False)
    """{attr}`date`, parsed. `None` when it is no `YYYY-MM-DD` date."""

    parsed: Version | None = field(init=False, repr=False, compare=False)
    """{attr}`version`, parsed. `None` when it is no PEP 440 version."""

    def __post_init__(self) -> None:
        try:
            released: Day | None = date.fromisoformat(self.date)
        except ValueError:
            released = None
        object.__setattr__(self, "released", released)
        object.__setattr__(self, "parsed", safe_version(self.version))

    def supports_python(self, python: tuple[int, int]) -> bool:
        """Whether the release can install on Python *python*.

        The specifier reads the `.0` release of *python*, so a release that
        needs a later patch of that Python reads as one that leaves it out.

        :param python: The Python version, as `(major, minor)`.
        :return: `False` only when {attr}`requires_python` parses and leaves
            *python* out.
        """
        if not self.requires_python:
            return True
        try:
            specifier = SpecifierSet(self.requires_python)
        except InvalidSpecifier:
            return True
        return specifier.contains(f"{python[0]}.{python[1]}")


class ActionPin(NamedTuple):
    """A SHA-pinned GitHub Action reference found in a workflow file."""

    slug: str
    """The `owner/repo` action slug."""

    sha: str
    """The currently pinned full commit SHA."""

    ref: str
    """The version in the trailing `# vX.Y.Z` comment."""


class UpstreamRefPin(NamedTuple):
    """An upstream thin-caller `uses:` ref found in a workflow file.

    The counterpart of {class}`ActionPin` for the upstream repo's own reusable
    workflows and composite actions. Those refs carry a subpath
    (`owner/repo/.github/workflows/x.yaml@…`), which {data}`ACTION_PIN_RE`
    deliberately does not match, so they need their own parser.
    """

    version: str
    """The bare version in the trailing `# vX.Y.Z` comment, or in the tag ref."""

    sha: str | None
    """The pinned full commit SHA, or `None` for a bare tag pin."""


class Ecosystem(StrEnum):
    """The registry a workflow version literal resolves from."""

    GITHUB = "github"
    """GitHub releases, for `gh release download` tags. The package is the
    `owner/repo` slug."""

    NPM = "npm"
    PYPI = "pypi"

    def candidates(self, package: str) -> list[Candidate]:
        """The releases the registry offers for *package*."""
        if self is Ecosystem.GITHUB:
            return github_candidates(self.package_url(package))
        if self is Ecosystem.NPM:
            return npm_candidates(package)
        return pypi_candidates(package)

    def package_url(self, package: str) -> str:
        """The registry's page for *package*."""
        if self is Ecosystem.GITHUB:
            return f"https://github.com/{package}"
        url = NPM_PACKAGE_URL if self is Ecosystem.NPM else PYPI_PACKAGE_URL
        return url.format(package=package)


class WorkflowLiteral(NamedTuple):
    """A version literal embedded in a workflow command."""

    ecosystem: Ecosystem
    """The registry the literal resolves from."""

    package: str
    """The package name."""

    version: str
    """The currently pinned version, without the `v` of a release tag."""


def parse_min_age(value: str) -> timedelta:
    """Parse a `minimum-release-age` value into a {class}`~datetime.timedelta`.

    Accepts the friendly relative durations uv allows for `exclude-newer`
    (`8 days`, `2 weeks`, `36 hours`). An unrecognized value logs a warning and
    yields no cooldown.

    :param value: The configured `minimum-release-age` string.
    :return: The cooldown duration, or `timedelta(0)` when *value* does not
        parse.
    """
    duration = parse_friendly_duration(value or "")
    if duration is None:
        logging.warning(
            f"Unrecognized minimum-release-age {value!r}; applying no cooldown."
        )
        return timedelta(0)
    return duration


def min_release_age_days(value: str) -> int:
    """Convert a `minimum-release-age` value to whole days for npm's cooldown.

    npm's [`min-release-age`](https://docs.npmjs.com/cli/v11/using-npm/config#min-release-age)
    resolver option (npm 11.10.0+) refuses any package version younger than the
    given number of *days*, across the whole resolved tree, transitive
    dependencies included. It is the runtime, transitive-tree counterpart to the
    pin cooldown {func}`parse_min_age` feeds `sync-workflow-pins`: the same
    `minimum-release-age` window, enforced by npm at install time.

    Sub-day remainders round up, so a cooldown always over-protects rather than
    collapsing to `0`, npm's "no cooldown" sentinel.

    :param value: The configured `minimum-release-age` string (e.g. `8 days`).
    :return: The cooldown as a whole number of days (`0` when disabled).
    """
    return math.ceil(parse_min_age(value).total_seconds() / SECONDS_PER_DAY)


def exclude_newer_cutoff(value: str, today: date) -> str | None:
    """uv `--exclude-newer` cutoff date for a `minimum-release-age` value.

    uv's cooldown knob is an absolute date, so the relative window is resolved
    live against *today*: packages uploaded on or after the returned date drop
    out of resolution. This gates ad-hoc `uvx` tool installs (via
    {func}`repomatic.tooling.runner.run_tool`) by the same window
    `sync-workflow-pins` applies to pins. The uv counterpart to
    {func}`min_release_age_days` (npm).

    :param value: The configured `minimum-release-age` string (e.g. `8 days`).
    :param today: Reference date, resolved once per run.
    :return: The cutoff as `YYYY-MM-DD`, or `None` when the cooldown is disabled
        (`0 days` or an unrecognized value), so callers omit the flag.
    """
    min_age = parse_min_age(value)
    if not min_age:
        return None
    return (today - min_age).isoformat()


def format_cooldown_note(age_label: str, cutoff: date) -> str:
    """Render the `minimum-release-age` cutoff sentence for a diff table.

    The version-sync counterpart to
    {func}`repomatic.deps.report.format_exclude_newer_note`. uv records an absolute
    `exclude-newer` timestamp; here the cooldown is a relative span, so the
    effective cutoff is `today - min_age`, recomputed each run rather than
    stored.

    :param age_label: The configured `minimum-release-age` value (e.g.
        `8 days`).
    :param cutoff: The effective cutoff date (`today - min_age`); releases
        published after it are held back.
    :return: A one-line markdown note for
        {func}`repomatic.deps.report.format_diff_table`.
    """
    return (
        f"Resolved with [`minimum-release-age`]({MINIMUM_RELEASE_AGE_URL})"
        f" cooldown `{age_label}`: releases after `{cutoff:%Y-%m-%d}` are"
        " held back."
    )


def follows_prereleases(pinned: str | None) -> bool:
    """Whether a pin on *pinned* may move to a prerelease.

    Only a pin that is a prerelease itself does. A project that tags each
    release as a prerelease, like `v2.1.7-beta`, then still gets updates, and a
    pin on a final release never moves to a prerelease.

    :param pinned: The version a caller pins now, or `None` when it pins none.
    :return: `True` when *pinned* parses as a PEP 440 prerelease.
    """
    parsed = safe_version(pinned or "")
    return parsed is not None and parsed.is_prerelease


def _best_candidate(
    candidates: list[Candidate],
    keep: Callable[[Candidate, date], bool],
    prereleases: bool = False,
) -> Candidate | None:
    """Return the highest-versioned candidate passing the *keep* predicate.

    Shared sweep for {func}`select_latest` and {func}`select_held_back`:
    candidates with an unparsable date or version are skipped, and so are
    prereleases unless *prereleases* is set. Then *keep* (receiving the
    candidate and its release date) decides eligibility and the highest PEP 440
    version wins.
    """
    best: Candidate | None = None
    best_version: Version | None = None
    for candidate in candidates:
        released, parsed = candidate.released, candidate.parsed
        if released is None or parsed is None:
            continue
        if parsed.is_prerelease and not prereleases:
            continue
        if not keep(candidate, released):
            continue
        if best_version is None or parsed > best_version:
            best, best_version = candidate, parsed
    return best


def cleared_cooldown(released: date, cutoff: date) -> bool:
    """Whether a release dated *released* is safely older than *cutoff*.

    The comparison is **strict**, and that one character is load-bearing.
    Datasources report a release *date*, while the cooldown this gates is
    enforced downstream at *instant* granularity: uv's `--exclude-newer` cutoff
    is `now - min_age`, carrying the run's time of day. An inclusive `<=`
    therefore adopts a release published on the cutoff day but later in the day
    than the run's own clock, which uv then refuses to resolve, pinning a
    version that cannot be installed until it ages out.

    That is not hypothetical: a `sync-workflow-pins` run at `05:20` UTC adopted
    a release published at `17:07` on the cutoff date, and every binary build
    failed on `No solution found` until the window elapsed.

    Being strict costs up to 24 hours of extra window and guarantees
    correctness, since a release dated before the cutoff day is older than any
    instant on it. Same "over-protect rather than under-protect" convention as
    {func}`min_release_age_days`.

    :param released: Release date, as reported by the datasource.
    :param cutoff: The window boundary, `today - min_age`.
    :return: `True` when the release may be adopted.
    """
    return released < cutoff


def select_latest(
    candidates: list[Candidate],
    min_age: timedelta,
    today: date,
    pinned: str | None = None,
) -> Candidate | None:
    """Return the highest version old enough to clear the cooldown.

    Candidates published more recently than *min_age* are held back, then the
    highest remaining PEP 440 version wins. Versions that do not parse are
    skipped, and so are prereleases unless {func}`follows_prereleases` admits
    them for *pinned*.

    :param candidates: Versions offered by a datasource.
    :param min_age: The stabilization window from `minimum-release-age`.
    :param today: Reference date for the cooldown computation.
    :param pinned: The version the caller pins now, or `None` when it pins
        none.
    :return: The winning {class}`Candidate`, or `None` when none qualify.
    """
    cutoff = today - min_age
    return _best_candidate(
        candidates,
        keep=lambda _candidate, released: cleared_cooldown(released, cutoff),
        prereleases=follows_prereleases(pinned),
    )


def select_held_back(
    candidates: list[Candidate],
    pinned: str,
    min_age: timedelta,
    today: date,
) -> Candidate | None:
    """Return the highest release withheld from *pinned* only by the cooldown.

    The counterpart to {func}`select_latest`: among candidates strictly newer
    than *pinned*, keep those still inside the cooldown window (published more
    recently than *min_age*) and return the highest. These are the releases a
    later run adopts once they age out, surfaced in the `## ⏸️ Held back by
    cooldown` PR section. No extra network call is needed: the candidates are
    already in hand from the {func}`select_latest` sweep. Prereleases count
    only when {func}`follows_prereleases` admits them for *pinned*.

    :param candidates: Versions offered by a datasource.
    :param pinned: The version this run settled on; only strictly newer
        candidates can be held back.
    :param min_age: The stabilization window from `minimum-release-age`.
    :param today: Reference date for the cooldown computation.
    :return: The withheld {class}`Candidate`, or `None` when nothing newer is
        inside the cooldown.
    """
    cutoff = today - min_age
    return _best_candidate(
        candidates,
        # Negated against the same predicate select_latest adopts on, so the two
        # sets stay an exact partition: anything this keeps is a release
        # select_latest declined, never one it would already have taken.
        keep=lambda candidate, released: (
            not cleared_cooldown(released, cutoff)
            and is_newer(candidate.version, pinned)
        ),
        prereleases=follows_prereleases(pinned),
    )


def pinned_release_date(candidates: list[Candidate], pinned: str) -> date | None:
    """The release date the datasource reports for *pinned*.

    :param candidates: Versions offered by the datasource.
    :param pinned: The version to find among *candidates*.
    :return: The release date, or `None` when *pinned* is not among
        *candidates* or carries an unparsable date.
    """
    return next((c.released for c in candidates if c.version == pinned), None)


def pin_inside_cooldown(
    candidates: list[Candidate],
    pinned: str,
    min_age: timedelta,
    today: date,
) -> date | None:
    """The release date of *pinned* when it has not yet cleared the cooldown.

    Audits a pin already written to disk, where {func}`select_latest` only ever
    judges one it is about to write. The two ask the same question through
    {func}`cleared_cooldown`, so an audit can never disagree with the decision
    that produced the pin.

    Worth auditing separately because a pin can enter the tree without passing
    the selector at all: hand-edited, merged from a branch, restored from a
    revert, or written by an older release whose selector had a different
    boundary. Such a pin resolves through `uvx` in CI, where no per-package
    exemption is reachable, so it fails the whole job until it ages out.

    :param candidates: Versions offered by the datasource, as already fetched
        for the selection pass.
    :param pinned: The version currently written in the workflow.
    :param min_age: The stabilization window from `minimum-release-age`.
    :param today: Reference date for the cooldown computation.
    :return: The release date when *pinned* is still inside the window, or
        `None` when it has cleared, is not among *candidates*, or carries an
        unparsable date.
    """
    released = pinned_release_date(candidates, pinned)
    if released is None or cleared_cooldown(released, today - min_age):
        return None
    return released


def github_candidates(repo_url: str, tag_pattern: str | None = None) -> list[Candidate]:
    """Collect release candidates from a GitHub repository.

    :param repo_url: The repository URL.
    :param tag_pattern: Per-tool version-extraction regex (see
        {attr}`repomatic.tooling.registry.ToolSpec.tag_pattern`).
    :return: One {class}`Candidate` per release whose tag yields a version.
        Empty when the API is unavailable (logged, never raised).
    """
    try:
        tags = get_release_tags(repo_url)
    except GitHubReleasesUnavailable as exc:
        logging.warning(f"Skipping {repo_url}: {exc}")
        return []
    candidates = []
    for tag, release in tags.items():
        version = extract_version(tag, tag_pattern)
        if version:
            candidates.append(Candidate(version=version, date=release.date, ref=tag))
    return candidates


def pypi_candidates(package: str) -> list[Candidate]:
    """Collect non-yanked release candidates from PyPI.

    :param package: The PyPI package name.
    :return: One {class}`Candidate` per non-yanked version.
    """
    return [
        Candidate(
            version=version,
            date=release.date,
            ref=version,
            requires_python=release.requires_python,
        )
        for version, release in pypi_release_dates(package).items()
        if not release.yanked
    ]


def npm_candidates(package: str) -> list[Candidate]:
    """Collect release candidates from the npm registry.

    :param package: The npm package name.
    :return: One {class}`Candidate` per published version.
    """
    return [
        Candidate(version=version, date=published, ref=version)
        for version, published in npm_release_dates(package).items()
    ]


def tool_candidates(spec: ToolSpec) -> list[Candidate]:
    """Collect release candidates for a `repomatic run` tool.

    Each backend reads the datasource it installs from: GitHub releases for a
    binary, the npm registry for an npm tool, and PyPI for the rest.
    `sync-tool-versions` picks the version to pin from this list, and
    `lint-repo` dates the version already pinned from the same list.

    :param spec: The registry entry.
    :return: One {class}`Candidate` per release. Empty when the datasource
        cannot be read, or when a binary tool names no `source_url`.
    """
    backend = spec.backend
    if backend is ToolBackend.BINARY:
        if not spec.source_url:
            return []
        return github_candidates(spec.source_url, spec.tag_pattern)
    if backend is ToolBackend.NPM:
        return npm_candidates(spec.package or spec.name)
    return pypi_candidates(spec.pypi_name)


@cache
def _checksum_table(sha: str) -> frozenset[str] | None:
    """Read the uv versions listed in one `setup-uv` commit's checksum table.

    Cached per commit for the process: the content at a SHA is immutable, and
    both `sync-workflow-pins` and `lint-repo`'s coverage check read the same
    half-megabyte file.

    :param sha: The pinned {data}`SETUP_UV_SLUG` commit.
    :return: Every uv version the table names, or `None` when the table could
        not be read or yielded no key (a format change upstream), which callers
        treat as "unknown" rather than as "verifies nothing".
    """
    headers = {**api_headers(), "Accept": "application/vnd.github.raw"}
    url = GITHUB_API_CONTENTS_URL.format(
        slug=SETUP_UV_SLUG, path=SETUP_UV_CHECKSUMS_PATH, ref=sha
    )
    try:
        table = get_text(url, headers=headers)
    except FetchError as exc:
        failure = str(exc)
    else:
        versions: frozenset[str] = frozenset(
            match.group("version")
            for match in _SETUP_UV_CHECKSUM_KEY_RE.finditer(table)
        )
        if versions:
            return versions
        failure = "no checksum key parsed"
    logging.warning(
        f"Could not read the {SETUP_UV_SLUG} checksum table at {sha} ({failure})."
    )
    return None


def setup_uv_verified_versions(shas: Iterable[str]) -> frozenset[str] | None:
    """uv releases every pinned `setup-uv` commit can checksum-verify.

    `setup-uv` verifies a download against a checksum table bundled into the
    action release. A version absent from that table is not refused. Before
    `v10.1.0` it installs with no verification at all, on a `core.debug` line no
    CI log shows by default (`src/download/checksum/checksum.ts`). From
    `v10.1.0` it is checked against the `sha256` in the uv manifest, which the
    action fetches from the `main` branch of `astral-sh/versions` at run time:
    a hash, but not one the pin fixes. uv ships weekly and `setup-uv` roughly
    monthly, and `sync-action-pins` and `sync-workflow-pins` walk the two pins
    independently, so the uv pin drifts past the table on its own. Measured on
    2026-08-20: `setup-uv` `v9.0.0` stopped at uv `0.11.30` while every workflow
    here pinned `0.12.3`, five releases later.

    Intersecting rather than picking one table keeps a repository mid-bump
    honest: while `sync-action-pins` has landed on some files and not others,
    the only uv a *whole* fleet can verify is one both tables carry. By the same
    rule, one unreadable table leaves the whole answer unknown: it may be the
    narrowest.

    :param shas: Every distinct {data}`SETUP_UV_SLUG` commit pinned in the
        repository.
    :return: The uv versions verifiable by all of them, or `None` when no pin
        was found or any pinned table could not be read.
    """
    tables: list[frozenset[str]] = []
    for sha in sorted(set(shas)):
        table = _checksum_table(sha)
        if table is None:
            return None
        tables.append(table)
    if not tables:
        return None
    return tables[0].intersection(*tables[1:])


def set_tool_version(content: str, name: str, new_version: str) -> str:
    """Rewrite a tool's `version=` field in the `tooling/registry.py` source.

    Targets the first `version="…"` inside the named `ToolSpec(` entry, stopping
    at the next entry so a later tool is never touched.

    :param content: The `tooling/registry.py` source text.
    :param name: The `TOOL_REGISTRY` key (e.g. `"gitleaks"`).
    :param new_version: The version to write.
    :return: The updated source text.
    """
    pattern = re.compile(
        rf'("{re.escape(name)}":\s*ToolSpec\((?:(?!ToolSpec\().)*?\bversion=)'
        r'"[^"]*"',
        re.DOTALL,
    )
    return pattern.sub(rf'\g<1>"{new_version}"', content, count=1)


def set_with_package_version(content: str, package: str, new_version: str) -> str:
    """Rewrite a `with_packages` pin in the `tooling/registry.py` source.

    Targets the `"{package}=={version}"` literal wherever it appears, unlike
    {func}`set_tool_version`, which is scoped to one `ToolSpec(` entry. Two tools
    pinning the same package therefore converge on one version rather than
    drifting apart, matching how `repomatic.deps.sync._widest_changes`
    collapses a name pinned at several versions elsewhere.

    :param content: The `tooling/registry.py` source text.
    :param package: The package name as spelled in the pin (`"mdformat-gfm"`).
    :param new_version: The version to write.
    :return: The updated source text.
    """
    pattern = re.compile(rf'"{re.escape(package)}==[^"]*"')
    return pattern.sub(f'"{package}=={new_version}"', content)


def find_action_pins(content: str) -> list[ActionPin]:
    """Find every SHA-pinned GitHub Action reference in a workflow file."""
    return [
        ActionPin(slug=m.group("slug"), sha=m.group("sha"), ref=m.group("ref"))
        for m in ACTION_PIN_RE.finditer(content)
    ]


def apply_action_pins(
    content: str,
    resolved: dict[str, tuple[str, str]],
) -> tuple[str, list[tuple[str, str, str]]]:
    """Rewrite SHA-pinned actions to their resolved SHA and version comment.

    :param content: The workflow file text.
    :param resolved: Mapping of `owner/repo` slug to `(new_sha, new_ref)`.
    :return: The updated text and a list of `(slug, old_ref, new_ref)` changes
        actually applied (entries whose SHA already matched are skipped).
    """
    changes: list[tuple[str, str, str]] = []

    def replace(match: re.Match[str]) -> str:
        slug = match.group("slug")
        if slug not in resolved:
            return match.group(0)
        new_sha, new_ref = resolved[slug]
        if new_sha == match.group("sha"):
            return match.group(0)
        changes.append((slug, match.group("ref"), new_ref))
        return f"{match.group('prefix')}{slug}@{new_sha}{match.group('gap')}{new_ref}"

    return ACTION_PIN_RE.sub(replace, content), changes


def _pypi_literal_matches(content: str) -> list[re.Match[str]]:
    """Return the match of each quoted PyPI pin of a `uv` or `uvx` command.

    A `_PYPI_LITERAL_RE` match stops at the first pin of its command. Each pin
    after it on the same line is matched with `_PYPI_NEXT_LITERAL_RE`, from where
    the pin before it ends.

    :param content: The workflow file text.
    :return: The matches in the order of the text. No two of them overlap.
    """
    matches: list[re.Match[str]] = []
    position = 0
    while match := _PYPI_LITERAL_RE.search(content, position):
        while match:
            matches.append(match)
            position = match.end()
            match = _PYPI_NEXT_LITERAL_RE.match(content, position)
    return matches


def _npm_literal_matches(content: str) -> list[re.Match[str]]:
    """Return the match of each npm pin of an `npm install` or `npx` command.

    A `_NPM_LITERAL_RE` match stops at the first package of its command. After an
    `npm install`, each package that follows is matched with
    `_NPM_NEXT_LITERAL_RE`, from where the package before it ends. After `npx`,
    the words are arguments of the tool it runs.

    :param content: The workflow file text.
    :return: The matches in the order of the text. No two of them overlap.
    """
    matches: list[re.Match[str]] = []
    position = 0
    while match := _NPM_LITERAL_RE.search(content, position):
        installs = match.group("command") != "npx"
        while match:
            matches.append(match)
            position = match.end()
            match = _NPM_NEXT_LITERAL_RE.match(content, position) if installs else None
    return matches


def _substitute(
    content: str,
    matches: Iterable[re.Match[str]],
    replacement: Callable[[re.Match[str]], str],
) -> str:
    """Return *content* with each of *matches* set to its *replacement*.

    `re.sub` for a list of matches that no single pattern finds, like the
    output of {func}`_pypi_literal_matches` or {func}`_npm_literal_matches`.

    :param content: The text the matches come from.
    :param matches: Matches of *content* in the order of the text, with no two
        of them overlapping.
    :param replacement: The text that takes the place of each match.
    :return: The new text.
    """
    pieces: list[str] = []
    position = 0
    for match in matches:
        pieces.extend((content[position : match.start()], replacement(match)))
        position = match.end()
    pieces.append(content[position:])
    return "".join(pieces)


def find_workflow_literals(
    content: str, self_pin: str | None = None
) -> list[WorkflowLiteral]:
    """Find npm, PyPI and release-tag version literals embedded in a workflow file.

    :param content: The workflow file text.
    :param self_pin: The package of the upstream toolkit. Its pin is read in
        every shape {func}`~repomatic.release.self_pin.inline_pin_re` matches,
        the shapes the `lint-repo` lockstep check reads, rather than in the
        quoted `uvx` and `--with` shapes alone.
    :return: One literal per pin found.
    """
    literals = [
        WorkflowLiteral(Ecosystem.NPM, m.group("package"), m.group("version"))
        for m in _npm_literal_matches(content)
    ]
    literals.extend(
        WorkflowLiteral(
            Ecosystem.GITHUB, m.group("repo"), m.group("tag").removeprefix("v")
        )
        for m in _GH_RELEASE_LITERAL_RE.finditer(content)
    )
    literals.extend(
        WorkflowLiteral(Ecosystem.PYPI, m.group("package"), m.group("version"))
        for m in _pypi_literal_matches(content)
        if m.group("package") != self_pin
    )
    if self_pin:
        literals.extend(
            WorkflowLiteral(Ecosystem.PYPI, self_pin, version)
            for version in find_inline_pins(content, self_pin)
        )
    literals.extend(
        WorkflowLiteral(Ecosystem.PYPI, SETUP_UV_PACKAGE, m.group("version"))
        for m in _SETUP_UV_VERSION_RE.finditer(content)
    )
    return literals


def _command_text(content: str, position: int) -> str:
    """Return the shell command that runs up to *position*, from its start.

    The command starts on the line of *position*, or on a line above it when a
    line continues the line before: a line that opens with an option, the way
    a folded `run: >` block spreads one command, or a line after one that ends
    in a `\\`.

    :param content: The workflow file text.
    :param position: An index into *content*.
    :return: The text from the start of the command to *position*.
    """
    begin = content.rfind("\n", 0, position) + 1
    while begin:
        above = content.rfind("\n", 0, begin - 1) + 1
        if not (
            _CONTINUATION_RE.match(content, begin)
            or content[above : begin - 1].rstrip().endswith("\\")
        ):
            break
        begin = above
    return content[begin:position]


def _is_venv_command(command: str) -> bool:
    """Whether the last `uv` or `uvx` command of *command* installs into the venv.

    :param command: Shell text, as {func}`_command_text` returns it.
    :return: `False` too when *command* holds no `uv` or `uvx` command.
    """
    # The shell reads a `\` at the end of a line as a space.
    flat = command.replace("\\\n", " \n")
    words = list(_UV_COMMAND_RE.finditer(flat))
    return (
        bool(words) and _UV_VENV_COMMAND_RE.match(flat, words[-1].start()) is not None
    )


def find_venv_packages(content: str) -> frozenset[str]:
    """Return the packages that a pin of a workflow file installs into the venv.

    `uv run --with` adds the package to the environment of the project, and
    `uv pip install` installs it into the virtual environment of the job. Both
    run on the Python of the job. A `uvx` or `uv tool` command makes an
    environment of its own, so its pins are left out.

    :param content: The workflow file text.
    :return: The package names, spelled as {func}`find_workflow_literals` reads
        them.
    """
    return frozenset(
        match.group("package")
        for match in _pypi_literal_matches(content)
        if _is_venv_command(_command_text(content, match.start("package")))
    )


def _splice_group(match: re.Match[str], group: str, value: str) -> str:
    """Return the text of *match*, with the span of its *group* set to *value*.

    Only that span changes: another part of the match can hold the same text.

    :param match: A match of one of the literal patterns of this module.
    :param group: The name of the group to replace.
    :param value: The new text of the group.
    :return: The text of the whole match, with the group replaced.
    """
    start, end = (index - match.start() for index in match.span(group))
    return match.group(0)[:start] + value + match.group(0)[end:]


def apply_workflow_literals(
    content: str,
    resolved: Mapping[tuple[str, str], str],
    self_pin: str | None = None,
) -> tuple[str, list[tuple[str, str, str]]]:
    """Rewrite npm, PyPI and release-tag version literals to their resolved version.

    :param content: The workflow file text.
    :param resolved: Mapping of `(ecosystem, package)` to the new version. A
        {attr}`Ecosystem.GITHUB` entry maps the slug to the whole release tag,
        written as it is, since a repository picks its own tag scheme.
    :param self_pin: The package of the upstream toolkit. Its pin is rewritten
        in every shape {func}`find_workflow_literals` reads it in, and its
        `uvx` commands get the exemption of
        {func}`~repomatic.release.self_pin.add_cooldown_exemption`: the rewrite
        bypasses the cooldown, so the version it writes can be minutes old.
    :return: The updated text and a list of `(package, old_version,
        new_version)` changes actually applied.

    ```{important}
    The returned list covers version moves only. A *self_pin* splice edits the
    text while reporting nothing, because it names a package rather than moving
    a version, so a caller deciding whether to write must compare the returned
    text against its input rather than test the list. Gating on the list
    silently discards the backfill, which is what stranded downstream repos
    already pinned at the newest release.
    ```
    """
    changes: list[tuple[str, str, str]] = []

    def replace(ecosystem: Ecosystem):
        def inner(match: re.Match[str]) -> str:
            package = match.group("package")
            new_version = resolved.get((ecosystem, package))
            old_version = match.group("version")
            if package == self_pin or not new_version or new_version == old_version:
                return match.group(0)
            changes.append((package, old_version, new_version))
            # Spliced at the version's own span: a quoted argument before the
            # pin can hold the same `==` and version, like a marker.
            return _splice_group(match, "version", new_version)

        return inner

    def replace_setup_uv(match: re.Match[str]) -> str:
        """Rewrite a `setup-uv` step's `version:` input.

        Separate from {func}`replace` because the package name is implied by the
        step rather than captured from the text, and the version is delimited by
        `version: "…"` instead of a `pkg==version` separator.
        """
        new_version = resolved.get((Ecosystem.PYPI, SETUP_UV_PACKAGE))
        old_version = match.group("version")
        if not new_version or new_version == old_version:
            return match.group(0)
        changes.append((SETUP_UV_PACKAGE, old_version, new_version))
        return match.group(0).replace(f'"{old_version}"', f'"{new_version}"')

    def replace_release_tag(match: re.Match[str]) -> str:
        """Rewrite the tag of a `gh release download` command.

        Spliced at the tag's own span: the command around it can repeat the
        same string, for example in an `--output` path.
        """
        repo, old_tag = match.group("repo"), match.group("tag")
        new_tag = resolved.get((Ecosystem.GITHUB, repo))
        if not new_tag or new_tag == old_tag:
            return match.group(0)
        changes.append((repo, old_tag, new_tag))
        return _splice_group(match, "tag", new_tag)

    content = _GH_RELEASE_LITERAL_RE.sub(replace_release_tag, content)
    content = _substitute(
        content, _npm_literal_matches(content), replace(Ecosystem.NPM)
    )
    content = _substitute(
        content, _pypi_literal_matches(content), replace(Ecosystem.PYPI)
    )
    content = _SETUP_UV_VERSION_RE.sub(replace_setup_uv, content)
    if self_pin:
        version = resolved.get((Ecosystem.PYPI, self_pin))
        if version:
            content, pin_changes = align_inline_pins(content, self_pin, version)
            changes.extend(pin_changes)
        # After the pin itself moved, so the exemption lands on the new version
        # and a file the rewrite left alone still gets a missing flag backfilled.
        content = add_cooldown_exemption(content, self_pin)
    return content, changes


@cache
def _upstream_ref_re(upstream_repo: str) -> re.Pattern[str]:
    """Compile the upstream `uses:` ref pattern, once per repo slug.

    Memoized because {func}`find_upstream_ref_pins` runs once per workflow
    file, in loops that always name the same upstream repository.
    """
    return re.compile(
        rf"{re.escape(upstream_repo)}/\.github/(?:workflows|actions)/[^@\s]+"
        r"@(?:(?P<sha>[0-9a-f]+)\s+#\s+)?v(?P<version>[0-9]+(?:\.[0-9]+)*)"
    )


def find_upstream_ref_pins(content: str, upstream_repo: str) -> list[UpstreamRefPin]:
    """Extract the `uses:` refs of the upstream repo's workflows, with their SHAs.

    Matches reusable-workflow and composite-action refs of *upstream_repo*,
    both SHA-pinned with a trailing version comment
    (``owner/repo/.github/workflows/lint.yaml@abc123 # v1.2.3``) and directly
    tag-pinned (``...@v1.2.3``, which yields a `None` SHA).

    Shared by `lint-repo`'s inline-pin lockstep check, `sync-workflow-pins`'
    upstream-pin alignment and `init`'s pin floor
    ({func}`repomatic.init.upgrade.highest_upstream_pin`), so all three read
    the refs the same way.
    """
    pattern = _upstream_ref_re(upstream_repo)
    return [UpstreamRefPin(m["version"], m["sha"]) for m in pattern.finditer(content)]


def find_upstream_ref_versions(content: str, upstream_repo: str) -> set[str]:
    """Extract the bare `uses:` ref versions of the upstream repo's workflows.

    The version-only view of {func}`find_upstream_ref_pins`.
    """
    return {pin.version for pin in find_upstream_ref_pins(content, upstream_repo)}
