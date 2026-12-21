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

"""Vulnerability audit and remediation for locked dependencies.

Backs the `audit` command and the `fix-vulnerable-deps` job: queries the
advisory sources enabled in `[tool.repomatic] vulnerable-deps.sources`,
unions and deduplicates their findings into {class}`VulnerablePackage`
records, and (`--fix`) upgrades each fixable package through uv.

Two advisory sources are consulted:

- `uv audit` queries the [PyPA Advisory
  Database](https://github.com/pypa/advisory-database) (OSV-backed).
- GitHub's Dependabot alerts query the [GitHub Advisory
  Database](https://github.com/advisories) (GHSA).

Coverage diverges in practice: GHSA frequently lists a CVE before the PyPA
database mirrors it, and transitive lockfile vulnerabilities sometimes only
surface in GHSA. By unioning both sources, `audit` catches CVEs that either
database alone would miss.
"""

from __future__ import annotations

import json
import logging
import operator
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from functools import partial

from click_extra import ColumnSpec
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from ..github.gh import gh_json
from ..pypi import PYPI_PACKAGE_URL
from .cooldown import LIFT_SPAN, UvSettings
from .lockfile import LockFile, diff_lock_versions
from .report import (
    build_comparison_urls,
    fetch_release_notes,
    format_diff_table,
    format_exclude_newer_note,
    format_release_notes,
    markdown_section,
    pypi_name_urls,
)
from .uv import run_uv, uv_cmd

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence
    from datetime import date
    from pathlib import Path

AUDIT_HEADER_DEFS: tuple[ColumnSpec, ...] = (
    ColumnSpec("package", "Package"),
    ColumnSpec("version", "Version"),
    ColumnSpec("advisory", "Advisory"),
    ColumnSpec("fixed", "Fixed"),
    ColumnSpec("sources", "Sources"),
)
"""Column definitions for the `repomatic audit` table.

Lives beside {class}`VulnerablePackage`, whose {attr}`~VulnerablePackage.row`
fills the columns, so the two cannot drift apart. The CLI derives its
`--sort-by` choices from it.
"""

GHSA_RANGE_CLAUSE = re.compile(r"(<=|>=|<|>|=)\s*(\S+)")
"""One clause of a GitHub Advisory Database version range, like `>= 3.1.30`.

A range joins its clauses with commas, and covers a version that meets all of
them. Each clause compares by version order, which differs from a PEP 440
specifier: `< 3.0.2` covers `3.0.2rc1`, where `<3.0.2` excludes it.
"""

UNFIXED_NOTE = (
    "The upgrade leaves these versions locked: it keeps no release that fixes them."
)
"""Intro of the report section that lists the advisories an upgrade leaves.

A Python floor below the one the patched releases need is a common cause: uv
then keeps the vulnerable release for the older Pythons. So is an advisory with
no patched release at all. So is a fix of a version that the lock lists before
the last one of its package, which the upgrade restores.
"""

_GHSA_OPERATORS: dict[str, Callable[[Version, Version], bool]] = {
    "<": operator.lt,
    "<=": operator.le,
    "=": operator.eq,
    ">": operator.gt,
    ">=": operator.ge,
}
"""Comparison of each {data}`GHSA_RANGE_CLAUSE` operator."""

_SUPPORTED_AUDIT_SCHEMA_VERSIONS = frozenset({"preview"})
"""`uv audit --output-format json` schema versions the parser understands.

The JSON layout is a uv *preview* feature whose schema may change without
warning, so {func}`parse_uv_audit_json` gates on the report's advertised
`schema.version` and raises for any version not listed here (rather than risk
misreading a changed layout as "no vulnerabilities"). Add a version once its
field layout is verified against the parser.
"""


class AdvisorySource(StrEnum):
    """Where a vulnerability advisory was detected.

    Each source has a distinct upstream database and ingestion pipeline, so
    coverage diverges in practice (GHSA frequently lists a CVE before the PyPA
    Advisory Database mirrors it, for one). Tracking the source per
    {class}`VulnerablePackage` lets the union deduplicate by advisory ID
    while still attributing each entry to the database that produced it.
    """

    UV_AUDIT = "uv-audit"
    """Detected by `uv audit` (PyPA Advisory Database, OSV-backed)."""

    GITHUB_ADVISORIES = "github-advisories"
    """Detected via the repository's Dependabot alerts (GitHub Advisory Database)."""

    @classmethod
    def from_config(cls, values: Iterable[str]) -> list[AdvisorySource]:
        """Read `[tool.repomatic] vulnerable-deps.sources`.

        An unknown name is logged and skipped. The list stays empty when the
        configuration names no known source: an empty list queries nothing,
        where `None` would mean every source.

        :param values: The configured source names.
        :return: The known sources, in configuration order.
        """
        sources = []
        for value in values:
            try:
                sources.append(cls(value))
            except ValueError:
                logging.warning(
                    f"Unknown vulnerable-deps source {value!r};"
                    f" expected one of {[source.value for source in cls]}."
                )
        return sources


@dataclass
class VulnerablePackage:
    """A single vulnerability advisory for a Python package."""

    name: str
    """Package name."""

    current_version: str
    """Currently resolved version."""

    advisory_id: str
    """Advisory identifier (like `GHSA-xxxx-xxxx-xxxx`)."""

    advisory_title: str
    """Short description of the vulnerability."""

    fixed_version: str
    """Version that contains the fix, or empty string if unknown."""

    advisory_url: str
    """URL to the advisory details."""

    aliases: set[str] = field(default_factory=set)
    """Alternate identifiers for the same advisory (CVE, GHSA, PYSEC, OSV).

    Advisory databases cross-reference each other: the PyPA database (via
    `uv audit`) keys records by OSV/`PYSEC` IDs while listing the matching
    `GHSA`/`CVE` IDs as aliases, and Dependabot keys by `GHSA` while listing
    the `CVE`. {func}`collect_vulnerable_packages` unions entries whose
    identifier sets overlap, so a shared alias deduplicates the same
    advisory reported under different primary IDs by different sources.
    """

    sources: set[AdvisorySource] = field(default_factory=set)
    """Advisory databases that surfaced this entry.

    A set rather than a single value because the same advisory can be
    reported by multiple sources after deduplication. Empty only for
    entries built without source attribution (test fixtures); every
    production code path records at least one source.
    """

    source_urls: dict[AdvisorySource, str] = field(default_factory=dict)
    """Per-source URL pointing to the advisory page in each database.

    Each source has its own canonical URL even when reporting the same
    advisory ID (PyPA's `osv.dev` page against GitHub's `/advisories/` page),
    so the rendered table can link the source name to the database that
    actually surfaced it.
    """

    vulnerable_range: str = ""
    """Versions the advisory covers, as the GitHub Advisory Database writes them.

    Like `>= 3.1.30, < 3.1.47`. Only a Dependabot alert carries one: an alert
    names no locked version, so {meth}`affects` matches it against each
    version the lock holds. `uv audit` reports the locked version it found
    instead.
    """

    @property
    def identifiers(self) -> set[str]:
        """The advisory identifier and its aliases."""
        return {self.advisory_id, *self.aliases} - {""}

    def affects(self, version: str) -> bool:
        """Whether {attr}`vulnerable_range` covers *version*.

        A range that is empty or does not parse covers every version below
        {attr}`fixed_version`. A version that does not parse counts as covered,
        so a doubt keeps the advisory in the report.

        :param version: A locked version.
        """
        try:
            locked = Version(version)
        except InvalidVersion:
            return True
        clauses = parse_ghsa_range(self.vulnerable_range)
        if clauses is None:
            try:
                return locked < Version(self.fixed_version)
            except InvalidVersion:
                return True
        return all(compare(locked, bound) for compare, bound in clauses)

    def matches(self, other: VulnerablePackage) -> bool:
        """Whether *other* reports this advisory on the same locked version.

        :param other: An entry from another scan, like one of the upgraded lock.
        """
        return (
            canonicalize_name(self.name) == canonicalize_name(other.name)
            and self.current_version == other.current_version
            and bool(self.identifiers & other.identifiers)
        )

    @property
    def row(self) -> tuple[str, str, str, str, str]:
        """The advisory as a row of {data}`AUDIT_HEADER_DEFS`."""
        return (
            self.name,
            self.current_version,
            self.advisory_id,
            self.fixed_version or "unknown",
            ", ".join(sorted(source.value for source in self.sources)) or "—",
        )


def parse_ghsa_range(
    text: str,
) -> list[tuple[Callable[[Version, Version], bool], Version]] | None:
    """Split a GitHub Advisory Database version range into its clauses.

    :param text: The range, like `>= 3.1.30, < 3.1.47`.
    :return: One `(comparison, bound)` pair per {data}`GHSA_RANGE_CLAUSE`, or
        `None` when the text is empty or a clause does not parse.
    """
    clauses = []
    for part in text.split(","):
        match = GHSA_RANGE_CLAUSE.fullmatch(part.strip())
        if not match:
            return None
        try:
            bound = Version(match.group(2))
        except InvalidVersion:
            return None
        clauses.append((_GHSA_OPERATORS[match.group(1)], bound))
    return clauses


def parse_uv_audit_json(output: str) -> list[VulnerablePackage]:
    """Parse `uv audit --output-format json` output into vulnerability records.

    The structured contract avoids the regex fragility of scraping
    human-readable lines, and exposes the advisory `aliases` (cross-referenced
    CVE/GHSA/PYSEC IDs) that let {func}`collect_vulnerable_packages`
    deduplicate the same advisory across sources.

    :param output: stdout from `uv audit --output-format json`.
    :return: A list of {class}`VulnerablePackage` entries (empty when the
        audit found nothing).
    :raises RuntimeError: when the output is unusable as JSON (empty,
        malformed, or carrying an unrecognized `schema.version`). Raising
        rather than returning an empty list keeps the scanner from silently
        passing when the preview schema changes under it.
    """
    output = output.strip()
    if not output:
        raise RuntimeError("`uv audit --output-format json` produced no output.")
    try:
        report = json.loads(output)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"`uv audit` did not return valid JSON: {error}.") from error
    # A non-object payload (list, scalar) has no recognizable schema, so it
    # fails the same version guard as a missing or unknown schema version.
    schema = report.get("schema") if isinstance(report, dict) else None
    version = schema.get("version") if isinstance(schema, dict) else None
    if version not in _SUPPORTED_AUDIT_SCHEMA_VERSIONS:
        raise RuntimeError(
            f"Unrecognized `uv audit` JSON schema version {version!r}; expected "
            f"one of {sorted(_SUPPORTED_AUDIT_SCHEMA_VERSIONS)}. The preview "
            "schema may have changed: update parse_uv_audit_json."
        )

    vulns: list[VulnerablePackage] = []
    for entry in report.get("vulnerabilities") or []:
        dependency = entry.get("dependency") or {}
        # `display_id` is uv's preferred human-facing identifier (matching its
        # text output); `id` is the OSV record's primary key. Keep every other
        # known identifier as an alias for cross-source deduplication.
        primary = entry.get("display_id") or entry.get("id") or ""
        aliases = {entry.get("id") or "", *(entry.get("aliases") or [])}
        aliases.discard("")
        aliases.discard(primary)
        fix_versions = entry.get("fix_versions") or []
        url = entry.get("link") or ""
        vulns.append(
            VulnerablePackage(
                name=dependency.get("name", ""),
                current_version=dependency.get("version", ""),
                advisory_id=primary,
                advisory_title=entry.get("summary") or "",
                fixed_version=", ".join(fix_versions),
                advisory_url=url,
                aliases=aliases,
                sources={AdvisorySource.UV_AUDIT},
                source_urls={AdvisorySource.UV_AUDIT: url} if url else {},
            )
        )
    return vulns


def format_vulnerability_table(
    vulns: list[VulnerablePackage],
    heading: str = "Vulnerabilities",
    note: str = "",
) -> str:
    """Format vulnerability data as a markdown table.

    Includes a `Sources` column listing the advisory databases that surfaced
    each entry, so reviewers can see which database (PyPA Advisory DB,
    GitHub Advisory DB, or both) detected the vulnerability.

    :param vulns: List of {class}`VulnerablePackage` entries.
    :param heading: The section heading, without the `## `.
    :param note: Intro paragraph shown between heading and table.
    :return: A markdown string with the heading and the table, or an empty
        string if no vulnerabilities are provided.
    """
    if not vulns:
        return ""
    rows: list[tuple[str, ...]] = []
    for v in vulns:
        pkg_link = f"[{v.name}]({PYPI_PACKAGE_URL.format(package=v.name)})"
        if v.advisory_url:
            adv_link = f"[{v.advisory_id}]({v.advisory_url})"
        else:
            adv_link = v.advisory_id
        fixed = f"`{v.fixed_version}`" if v.fixed_version else "unknown"
        # Link each source name to its own advisory URL so reviewers can
        # inspect both databases when they agree.
        source_cells: list[str] = []
        for s in sorted(v.sources, key=lambda s: s.value):
            url = v.source_urls.get(s, "")
            label = f"`{s.value}`"
            source_cells.append(f"[{label}]({url})" if url else label)
        sources = ", ".join(source_cells) or "—"
        rows.append((
            pkg_link,
            f"{adv_link}: {v.advisory_title}",
            f"`{v.current_version}`",
            fixed,
            sources,
        ))
    return markdown_section(
        heading,
        note,
        ("Package", "Advisory", "Current", "Fixed", "Sources"),
        rows,
    )


def _run_uv_audit(lock_path: Path) -> list[VulnerablePackage]:
    """Run `uv audit --output-format json` and parse the result.

    The `[tool.uv] required-version` floor and the uv the workflows pin both
    sit above the release that introduced the JSON output, and a uv too old
    to know the flag dies before printing anything, which the empty-output
    guard below reports.

    :param lock_path: Path to the `uv.lock` file (used to derive the project
        directory).
    :return: A list of {class}`VulnerablePackage` entries detected by
        `uv audit`. Empty when no vulnerabilities are found.
    :raises RuntimeError: when `uv` exits without emitting JSON (its stderr is
        surfaced as the cause), or when its JSON output is unparsable.
    """
    result = run_uv(
        [
            *uv_cmd("audit", frozen=True),
            "--output-format",
            "json",
            "--preview-features",
            "json-output",
        ],
        cwd=lock_path.parent,
        check=False,
    )
    # An empty stdout means uv died before emitting JSON (a `required-version`
    # mismatch, an unknown flag), not that the audit found nothing: its stderr
    # carries the actual cause, which the JSON parser cannot see. The exit
    # code cannot discriminate here since `uv audit` also exits non-zero when
    # it does find vulnerabilities.
    if not result.stdout.strip():
        stderr = result.stderr.strip()
        raise RuntimeError(
            "`uv audit --output-format json` produced no output"
            + (f":\n{stderr}" if stderr else " and no stderr.")
        )
    return parse_uv_audit_json(result.stdout)


def collect_vulnerable_packages(
    lock_path: Path,
    repo: str | None = None,
    sources: list[AdvisorySource] | None = None,
    alerts: list[VulnerablePackage] | None = None,
) -> list[VulnerablePackage]:
    """Collect vulnerability advisories from all configured sources.

    Queries each enabled advisory database, then deduplicates the entries of
    each locked version of a package by advisory identity: two entries merge
    when their identifier sets (`advisory_id` plus `aliases`) overlap, so the
    same advisory reported under a PYSEC/OSV ID by `uv audit` and a GHSA ID by
    Dependabot collapses into one. Merging preserves the union of `sources` so
    the rendered table credits both databases when they agree.

    `uv audit` reports each locked version it finds vulnerable. A Dependabot
    alert names a vulnerable range instead, so it gives one entry for each
    locked version its range covers. An alert that covers no locked version is
    left out: the lock already holds a fixed release, and Dependabot closes the
    alert at its next scan of the default branch.

    :param lock_path: Path to the `uv.lock` file.
    :param repo: Repository in `owner/repo` format. Required for the
        {attr}`AdvisorySource.GITHUB_ADVISORIES` source; pass `None` to skip
        it (the result then reflects `uv audit` only).
    :param sources: Advisory databases to consult. Defaults to all known
        sources.
    :param alerts: Dependabot alerts that {func}`fetch_dependabot_alerts`
        already returned, matched against this lock instead of a new fetch.
        `None` fetches them when *sources* and *repo* allow it.
    :return: Deduplicated list of {class}`VulnerablePackage` entries.
    """
    if sources is None:
        sources = list(AdvisorySource)

    collected: list[VulnerablePackage] = []
    if AdvisorySource.UV_AUDIT in sources:
        collected.extend(_run_uv_audit(lock_path))
    if AdvisorySource.GITHUB_ADVISORIES in sources:
        if alerts is None:
            alerts = fetch_dependabot_alerts(repo) if repo else []
        if alerts:
            lock = LockFile.load(lock_path)
            # Each entry gets its own sets: the merge below grows them in place.
            collected.extend(
                replace(
                    alert,
                    current_version=version,
                    aliases=set(alert.aliases),
                    sources=set(alert.sources),
                    source_urls=dict(alert.source_urls),
                )
                for alert in alerts
                for version in lock.versions_of(alert.name)
                if alert.affects(version)
            )

    # Deduplicate within each locked version of a package, unioning sources.
    # Two advisories are the same when their identifier sets overlap: a shared
    # CVE/GHSA/PYSEC/OSV alias links the same advisory reported under
    # different primary IDs by different sources (a PYSEC from `uv audit`
    # and the equivalent GHSA from Dependabot, say).
    groups: dict[tuple[str, str], list[tuple[VulnerablePackage, set[str]]]] = {}
    for v in collected:
        ids = v.identifiers
        bucket = groups.setdefault((canonicalize_name(v.name), v.current_version), [])
        for existing, existing_ids in bucket:
            if ids & existing_ids:
                existing_ids |= ids
                existing.aliases |= ids - {existing.advisory_id}
                existing.sources |= v.sources
                for src, url in v.source_urls.items():
                    existing.source_urls.setdefault(src, url)
                # Prefer non-empty fields from whichever source has them.
                if not existing.fixed_version and v.fixed_version:
                    existing.fixed_version = v.fixed_version
                if not existing.advisory_url and v.advisory_url:
                    existing.advisory_url = v.advisory_url
                if not existing.advisory_title and v.advisory_title:
                    existing.advisory_title = v.advisory_title
                break
        else:
            bucket.append((v, ids))

    return sorted(
        (entry for bucket in groups.values() for entry, _ids in bucket),
        key=lambda v: (v.name.lower(), v.advisory_id, v.current_version),
    )


@dataclass
class AuditFix:
    """What `audit --fix` found, and what it upgraded."""

    vulnerabilities: list[VulnerablePackage] = field(default_factory=list)
    """Every advisory the sources reported."""

    remaining: list[VulnerablePackage] = field(default_factory=list)
    """The advisories the lock still matches after the upgrade.

    Every advisory remains when nothing was upgraded.
    """

    changes: list[tuple[str, str, str]] = field(default_factory=list)
    """The `(name, old, new)` version moves the upgrade made."""

    lock: LockFile = field(default_factory=LockFile)
    """The upgraded lock."""

    release_notes: dict[str, tuple[str, list[tuple[str, str]]]] = field(
        default_factory=dict
    )
    """Release notes of the upgraded packages, as
    {func}`repomatic.deps.report.fetch_release_notes` returns them."""

    @property
    def resolved(self) -> list[VulnerablePackage]:
        """The advisories the upgrade removed from the lock."""
        return [
            vuln
            for vuln in self.vulnerabilities
            if not any(vuln.matches(other) for other in self.remaining)
        ]

    @property
    def has_fixes(self) -> bool:
        """Whether the upgrade fixed at least one advisory."""
        return bool(self.resolved)

    def render(self, reference_date: date) -> str:
        """Render the advisories, the version moves and the release notes.

        The advisories the upgrade fixed come first, then the ones it left.

        :param reference_date: The day the "Released" hints count back from.
        :return: The markdown report, sections separated by a blank line.
        """
        sections = (
            format_vulnerability_table(self.resolved),
            format_vulnerability_table(
                self.remaining, heading="Unfixed vulnerabilities", note=UNFIXED_NOTE
            ),
            format_diff_table(
                self.changes,
                self.lock.upload_times,
                format_exclude_newer_note(self.lock.exclude_newer),
                comparison_urls=build_comparison_urls(self.changes, self.release_notes),
                reference_date=reference_date,
                name_urls=pypi_name_urls(name for name, _old, _new in self.changes),
            ),
            format_release_notes(self.release_notes),
        )
        return "\n\n".join(section for section in sections if section)


def _fixed_packages(
    before: list[VulnerablePackage], after: list[VulnerablePackage]
) -> set[str]:
    """Canonical names of the packages *after* matches fewer advisories of.

    Each entry counts one advisory on one locked version. A count is the
    measure, not the set of entries: an upgrade that moves a package from one
    vulnerable version to another changes its entries and fixes nothing.

    :param before: The scan of the lock before the upgrade.
    :param after: The scan of the upgraded lock.
    """
    old = Counter(canonicalize_name(vuln.name) for vuln in before)
    new = Counter(canonicalize_name(vuln.name) for vuln in after)
    return {name for name, count in old.items() if new[name] < count}


def _moved_packages(before: LockFile, after: LockFile) -> set[str]:
    """Canonical names of the packages whose move the version view of the lock shows.

    {attr}`~repomatic.deps.lockfile.LockFile.versions` holds the last version of
    a package locked at several. A move of another version, like the release of
    the older Pythons, does not show there: the report lists no version change
    for it, and no exemption holds it.

    :param before: The lock before the upgrade.
    :param after: The upgraded lock.
    """
    return {
        canonicalize_name(name)
        for name, _old, _new in diff_lock_versions(before.versions, after.versions)
    }


def _upgrade_pass(
    lock_path: Path,
    settings: UvSettings,
    candidates: Sequence[str],
    scan: list[VulnerablePackage],
    rescan: Callable[[], list[VulnerablePackage]],
    lift: bool,
) -> tuple[set[str], list[VulnerablePackage]]:
    """Upgrade *candidates*, and keep the upgrade of the packages it fixes.

    Each try upgrades every candidate in one resolution: sequential ones would
    undo each other. A try that leaves the advisories of a candidate in place
    restores the lock, then tries again with the candidates it fixed. The set
    shrinks until a try fixes all of it, or none.

    A candidate counts as fixed only when its move shows in the version view of
    the lock, per {func}`_moved_packages`. A fix of another version of a package
    locked at several is restored, like a try that fixes nothing.

    :param lock_path: Path to the `uv.lock` file.
    :param settings: The uv settings of the project, whose window every try
        keeps for the packages it does not lift.
    :param candidates: Canonical names of the packages to upgrade.
    :param scan: The advisories the lock matches before the pass.
    :param rescan: Scans the upgraded lock.
    :param lift: Whether to lift the cooldown for the candidates.
    :return: The packages the pass fixed, and the scan of the lock it leaves.
        The lock is byte-identical to how the pass found it when it fixes
        nothing.
    """
    # The raw bytes ride along with the version map, so a try that fixes
    # nothing can be rolled back verbatim.
    baseline = lock_path.read_bytes()
    start = LockFile.load(lock_path)
    window = "past" if lift else "within"
    while candidates:
        upgrades: list[str] = []
        for name in candidates:
            upgrades += ["--upgrade-package", name]
        logging.info(f"Upgrading {', '.join(candidates)} {window} the cooldown...")
        # The project's own window rides along explicitly (see
        # UvSettings.window), so only the lifted packages bypass the cooldown.
        run_uv(
            settings.lock_command(
                *upgrades,
                exclude_newer_packages=(
                    dict.fromkeys(candidates, LIFT_SPAN) if lift else None
                ),
            ),
            cwd=lock_path.parent,
        )
        upgraded = scan
        lock = LockFile.load(lock_path)
        if lock.locked_versions != start.locked_versions:
            upgraded = rescan()
        fixed = _fixed_packages(scan, upgraded) & set(candidates)
        hidden = sorted(fixed - _moved_packages(start, lock))
        if hidden:
            logging.warning(
                f"Leaving out the upgrade of {', '.join(hidden)}: it moves a"
                " version that the lock lists before the last one of the package,"
                " so the report would show no version change, and no exemption"
                " would hold it."
            )
            fixed -= set(hidden)
        if fixed == set(candidates):
            return fixed, upgraded

        # uv records the `--exclude-newer-package` overrides it was handed in
        # the lock's own `[options]` table, whether or not they moved the
        # resolution. A fix that cannot land (another dependency capping the
        # vulnerable package below its patched release) therefore still leaves
        # that one metadata line behind: enough for `fix-vulnerable-deps` to
        # open a pull request carrying no fix and an empty report, and which
        # the next `sync-uv-lock` re-lock strips again. Roll the file back so a
        # failed fix leaves no trace. Discarding any other rewrite uv made in
        # passing is intentional: normalizing the lock belongs to
        # `sync-uv-lock`, which runs in the same workflow.
        lock_path.write_bytes(baseline)
        candidates = sorted(fixed)
    return set(), scan


def fix_vulnerable_deps(
    lock_path: Path,
    repo: str | None = None,
    sources: list[AdvisorySource] | None = None,
) -> AuditFix:
    """Detect vulnerable packages and upgrade them in the lock file.

    Queries every advisory source enabled by *sources* (defaults to all),
    then upgrades each fixable package with `uv lock --upgrade-package`.

    The upgrade keeps the `exclude-newer` cooldown first: a patched release
    older than the window needs no bypass. Only the packages that this first
    pass leaves vulnerable get a second pass, which lifts the cooldown for them
    alone with `--exclude-newer-package`. The first pass resolves inside the
    window, so the second cannot undo it. The exemptions a lifted fix needs are
    persisted in `pyproject.toml`, so that later `uv lock --upgrade` runs (from
    the `sync-uv-lock` job, say) do not downgrade the fixed packages back
    within the cooldown window.

    A package keeps its upgrade only when the upgraded lock matches fewer of
    its advisories: a new version is not a fix. When the patched releases need
    a newer Python than the project's floor, uv forks the resolution. It keeps
    the vulnerable release for the older Pythons, and can still move the other
    fork to a newer release that fixes nothing. Each pass then tries again with
    the packages it fixed alone, so the others get neither a bump nor an
    exemption.

    The move of a fixed package must also show in
    {attr}`~repomatic.deps.lockfile.LockFile.versions`, which holds the last
    version of a package locked at several. A fix of another version is
    restored, like an upgrade that moves no version: the report would list no
    version change, and no exemption would hold the fix.

    :param lock_path: Path to the `uv.lock` file.
    :param repo: Repository in `owner/repo` format. Required when
        {attr}`AdvisorySource.GITHUB_ADVISORIES` is among *sources*.
    :param sources: Advisory databases to consult. Defaults to all known
        sources.
    :return: The advisories, and the upgrade they led to. No change when
        nothing was fixable.
    """
    if sources is None:
        sources = list(AdvisorySource)
    # Both scans match the same alerts: a second fetch that failed would read
    # as every alert fixed.
    alerts = (
        fetch_dependabot_alerts(repo)
        if repo and AdvisorySource.GITHUB_ADVISORIES in sources
        else []
    )
    vulns = collect_vulnerable_packages(lock_path, sources=sources, alerts=alerts)
    if not vulns:
        logging.info("No vulnerabilities found.")
        return AuditFix()

    # Several advisories can target one package.
    fixable = sorted({canonicalize_name(v.name) for v in vulns if v.fixed_version})
    if not fixable:
        logging.warning(
            f"Found {len(vulns)} vulnerabilities but none have a known fix version."
        )
        return AuditFix(vulnerabilities=vulns, remaining=vulns)
    logging.info(
        f"Found {len(vulns)} vulnerabilities across {len(fixable)} fixable"
        f" packages: {', '.join(fixable)}."
    )

    before = LockFile.load(lock_path)
    settings = UvSettings.load(lock_path.parent / "pyproject.toml")

    rescan = partial(
        collect_vulnerable_packages, lock_path, sources=sources, alerts=alerts
    )
    cooled, remaining = _upgrade_pass(
        lock_path, settings, fixable, vulns, rescan, lift=False
    )
    # A package the first pass fixed in part still has a fixable advisory left.
    rest = sorted({canonicalize_name(v.name) for v in remaining if v.fixed_version})
    lifted, remaining = _upgrade_pass(
        lock_path, settings, rest, remaining, rescan, lift=True
    )
    unfixed = [name for name in rest if name not in lifted]
    if unfixed:
        logging.warning(
            f"The upgrade keeps no fix for the remaining advisories of"
            f" {', '.join(unfixed)}."
        )
    if not cooled | lifted:
        return AuditFix(vulnerabilities=vulns, remaining=vulns)

    # Persist an exemption only for a fixed release still inside the window: a
    # package a normal `uv lock --upgrade` reaches needs no override.
    after = LockFile.load(lock_path)
    changes = diff_lock_versions(before.versions, after.versions)
    upgraded = (name for name, _old, _new in changes)
    if settings.exempt(upgraded, after, datetime.now(UTC)):
        settings.save()

    return AuditFix(
        vulnerabilities=vulns,
        remaining=remaining,
        changes=changes,
        lock=after,
        release_notes=fetch_release_notes(changes),
    )


def fetch_dependabot_alerts(repo: str) -> list[VulnerablePackage]:
    """Fetch open `pip`-ecosystem Dependabot alerts for a repository.

    Calls `GET /repos/{repo}/dependabot/alerts?state=open&ecosystem=pip`
    via the `gh` CLI, then maps each alert into a
    {class}`VulnerablePackage` tagged with
    {attr}`AdvisorySource.GITHUB_ADVISORIES`.

    Returns an empty list when the API is unreachable, the token lacks the
    `Dependabot alerts` permission, or the repository has no open alerts.
    A network or auth failure must not break the autofix workflow: the
    `uv audit` source is still consulted independently.

    ```{note}
    In a repository created with GitHub's SHA-256 preview, the Dependabot job
    that graphs `uv.lock` fails with HTTP 500. Dependabot then raises no alert
    on the packages of `uv.lock`, and this source finds none.
    ```

    ```{todo}
    Remove the note above once the Dependabot graph update of `uv.lock` passes
    in a SHA-256 repository, as asked in
    [community/community#214647](https://github.com/orgs/community/discussions/214647).
    ```

    :param repo: Repository in `owner/repo` format.
    :return: List of {class}`VulnerablePackage` entries with
        a known fixed version. Alerts without `first_patched_version` are
        skipped (no upgrade target).
    """
    try:
        alerts = gh_json([
            "api",
            "--paginate",
            f"repos/{repo}/dependabot/alerts?state=open&ecosystem=pip&per_page=100",
        ])
    except RuntimeError as exc:
        logging.warning(
            f"Could not fetch Dependabot alerts for {repo}: {exc}."
            " Continuing with `uv audit` results only."
        )
        return []

    vulns: list[VulnerablePackage] = []
    for alert in alerts or []:
        vuln = alert.get("security_vulnerability") or {}
        package = vuln.get("package") or {}
        advisory = alert.get("security_advisory") or {}
        name = package.get("name", "")
        first_patched = (vuln.get("first_patched_version") or {}).get("identifier", "")
        if not name or not first_patched:
            continue
        ghsa_id = advisory.get("ghsa_id", "")
        # Cross-referenced identifiers (CVE, GHSA) let the same advisory
        # deduplicate against `uv audit`, which keys records by OSV/PYSEC IDs.
        aliases = {advisory.get("cve_id") or ""}
        aliases.update(
            identifier.get("value") or ""
            for identifier in advisory.get("identifiers") or []
        )
        aliases.discard("")
        aliases.discard(ghsa_id)
        url = advisory.get("html_url") or (
            f"https://github.com/advisories/{ghsa_id}" if ghsa_id else ""
        )
        vulns.append(
            VulnerablePackage(
                name=name,
                # The alert carries the vulnerable range, not the locked
                # version: collect_vulnerable_packages matches the range
                # against the lock.
                current_version="",
                advisory_id=ghsa_id,
                advisory_title=advisory.get("summary", ""),
                fixed_version=first_patched,
                advisory_url=url,
                aliases=aliases,
                sources={AdvisorySource.GITHUB_ADVISORIES},
                source_urls=({AdvisorySource.GITHUB_ADVISORIES: url} if url else {}),
                vulnerable_range=vuln.get("vulnerable_version_range") or "",
            )
        )
    logging.info(f"Fetched {len(vulns)} fixable Dependabot alert(s) for {repo}.")
    return vulns
