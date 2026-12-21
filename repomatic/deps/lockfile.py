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

"""Read a `uv.lock` through the views the dependency commands need.

A lock runs to hundreds of kilobytes, and one command asks it many questions:
the locked versions, their upload times, the cooldown it was resolved under,
the specifiers each package declares, the extras that install nothing.
{class}`LockFile` is the one entry point.
It parses the file through the shared TOML cache, and builds each view the
first time a caller asks for it.

uv locks a package at several versions when its resolution forks on the Python
version. {attr}`LockFile.versions`, {attr}`LockFile.upload_times` and
{meth}`LockFile.uploaded_at` keep the last version the file lists, and so do the
readers built on them: the exemptions of
{meth}`~repomatic.deps.cooldown.UvSettings.exempt`, the pruning of
{meth}`~repomatic.deps.cooldown.UvSettings.prune` and the diff table of
{func}`~repomatic.deps.report.format_diff_table`. So `fix-vulnerable-deps`
restores a fix that moves another version of such a package.

```{todo}
When the diff table can list each fork, read every locked version from
{attr}`LockFile.locked_versions` in the exemptions, the pruning, the upload
times and the diff table. Then let `fix-vulnerable-deps` keep a fix of a version
that the lock lists before the last one of its package.
```
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cached_property

from click_extra import parse_iso8601_duration
from packaging.utils import canonicalize_name

from ..humanize import parse_iso_datetime
from ..pyproject import cached_toml

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import timedelta
    from pathlib import Path
    from typing import Any

LOCK_TIMESTAMP_SENTINEL = "0001-01-01T00:00:00Z"
"""Placeholder uv writes to `options.exclude-newer` in `uv.lock` when the
user-configured value is a relative span. The real cutoff is in
`options.exclude-newer-span` as an ISO 8601 duration."""

UTC_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
"""The RFC 3339 UTC form of an instant, as uv writes it into `uv.lock`.

uv stores a value in this form verbatim, on every machine. That is why every
cutoff this package writes uses it.
"""

EXTRA_MARKER_RE = re.compile(r"\bextra\s*==\s*'([^']+)'")
"""Match the extra a `requires-dist` marker gates its dependency behind.

Searched rather than anchored: uv writes the bare `extra == 'x'` form most of
the time, but combines it with a version guard (`python_full_version >= '3.11'
and extra == 'x'`) when the declaration carries one. Anchoring would read those
as unconditional dependencies.
"""


@dataclass
class LockSpecifiers:
    """Dependency specifiers extracted from a `uv.lock` file.

    Three views of the same data, built in a single pass over the lock packages:

    `by_package`
        `{package_name: {dep_name: specifier}}`. Every dependency declared by
        a package (main and dev) keyed by the declaring package name. Used for
        edge labels in dependency graphs. A package that is also declared
        unconditionally carries that declaration's specifier, which labels the
        edge a plain install draws, even when an extra or a dev group sets
        another floor for it.

    `by_subgraph`
        `{subgraph_name: {dep_name: specifier}}`. Primary dependencies keyed
        by dev-group name or extra name. Used for node labels inside subgraphs.

    `by_main`
        `{package_name: {dep_name: specifier}}`. Only the dependencies a
        package declares unconditionally, behind neither an extra nor a dev
        group. This is the authoritative answer to "what does installing this
        project pull in by default", which a CycloneDX SBOM does not reliably
        give. See {func}`~repomatic.deps.graph.filter_root_edges`. A package
        with no `metadata` table is absent from the mapping entirely, telling
        "declares nothing unconditionally" apart from "not described here".
    """

    by_package: dict[str, dict[str, str]]
    by_subgraph: dict[str, dict[str, str]]
    by_main: dict[str, dict[str, str]] = field(default_factory=dict)


def _read_lock(lock_path: Path) -> Mapping[str, Any]:
    """Parse *lock_path* through the shared TOML cache.

    The parse is memoized per file content (see
    {func}`~repomatic.pyproject.cached_toml`), so however many passes a command
    makes over the same lock, the document is parsed once. The upgrade-then-diff
    flows rely on every rewrite of the file (`uv lock` itself, a byte-level
    restore) to re-parse, including one that keeps the size and the modification
    time. Treat the result as read-only.

    :param lock_path: Path to the `uv.lock` file.
    :return: The parsed document, or an empty mapping when the file is absent.
    """
    try:
        data: Mapping[str, Any] = cached_toml(lock_path)
    except OSError:
        return {}
    return data


class LockFile:
    """A parsed `uv.lock`, with one lazily built view per question.

    A missing lock reads as an empty one rather than as an error: several
    callers run before the first `uv lock`.
    """

    def __init__(self, data: Mapping[str, Any] | None = None) -> None:
        self.data: Mapping[str, Any] = data or {}
        """The parsed document. Shared with the TOML cache: read-only."""

    @classmethod
    def load(cls, lock_path: Path) -> LockFile:
        """Read *lock_path*, or an empty lock when the file does not exist."""
        return cls(_read_lock(lock_path))

    @cached_property
    def versions(self) -> dict[str, str]:
        """Package name to locked version, keyed by the canonical name uv writes.

        A package locked at several versions keeps the last one the file lists:
        {attr}`locked_versions` keeps each.
        """
        return {
            pkg["name"]: pkg["version"]
            for pkg in self.data.get("package", [])
            if "name" in pkg and "version" in pkg
        }

    @cached_property
    def locked_versions(self) -> dict[str, tuple[str, ...]]:
        """Package name to every version the lock holds for it, in file order.

        uv locks a package at several versions when its resolution forks. By
        default, it picks the newest release for each Python version the project
        supports. When the newest releases need a newer Python than the project's
        floor, the older Pythons keep an older release, under a
        `python_full_version` marker.
        """
        held: dict[str, list[str]] = {}
        for pkg in self.data.get("package", []):
            if "name" in pkg and "version" in pkg:
                held.setdefault(pkg["name"], []).append(pkg["version"])
        return {name: tuple(versions) for name, versions in held.items()}

    @cached_property
    def upload_times(self) -> dict[str, str]:
        """Package name to the ISO 8601 `upload-time` of its `sdist` entry.

        Packages with no `sdist` or no upload time are absent: a git or path
        source has no release to date.
        """
        upload_times: dict[str, str] = {}
        for pkg in self.data.get("package", []):
            name = pkg.get("name", "")
            upload_time = pkg.get("sdist", {}).get("upload-time", "")
            if name and upload_time:
                upload_times[name] = upload_time
        return upload_times

    @cached_property
    def registries(self) -> dict[str, str]:
        """Package name to the URL of the index it is locked from.

        Packages from a git, path or URL source are absent: they come from no
        index.
        """
        return {
            pkg["name"]: pkg["source"]["registry"]
            for pkg in self.data.get("package", [])
            if "name" in pkg
            and isinstance(pkg.get("source"), dict)
            and isinstance(pkg["source"].get("registry"), str)
        }

    @cached_property
    def dependencies(self) -> dict[str, frozenset[str]]:
        """Package name to the names of the packages it depends on.

        Joins the `dependencies`, `optional-dependencies` and `dev-dependencies`
        of every entry of a package, so a package locked at several versions
        keeps the edges of each. uv records the name of a dependency but not its
        specifier: this view says which packages constrain each other, not how.
        """
        graph: dict[str, set[str]] = {}
        for pkg in self.data.get("package", []):
            name = pkg.get("name", "")
            if not name:
                continue
            groups = [
                pkg.get("dependencies", []),
                *pkg.get("optional-dependencies", {}).values(),
                *pkg.get("dev-dependencies", {}).values(),
            ]
            graph.setdefault(name, set()).update(
                dep["name"]
                for group in groups
                for dep in group
                if isinstance(dep, dict) and dep.get("name")
            )
        return {name: frozenset(edges) for name, edges in graph.items()}

    @cached_property
    def cooldown_span(self) -> timedelta | None:
        """Width of the rolling cooldown, from `options.exclude-newer-span`.

        `None` when the lock records an absolute cutoff instead of a span, which
        leaves the cooldown-expiry forecasts nothing to project against.
        """
        raw = self.data.get("options", {}).get("exclude-newer-span", "")
        return parse_iso8601_duration(raw) if raw else None

    @cached_property
    def exclude_newer(self) -> str:
        """Effective `options.exclude-newer` cutoff, as an ISO 8601 instant.

        When the project configures a relative span, uv writes
        {data}`LOCK_TIMESTAMP_SENTINEL` here and the real width to
        `options.exclude-newer-span`. The cutoff then resolves to `now - span`
        the first time it is read. Empty when neither field is present.
        """
        timestamp: str = self.data.get("options", {}).get("exclude-newer", "")
        if timestamp and timestamp != LOCK_TIMESTAMP_SENTINEL:
            return timestamp
        if self.cooldown_span is not None:
            cutoff = datetime.now(UTC) - self.cooldown_span
            return cutoff.strftime(UTC_TIMESTAMP_FORMAT)
        return ""

    @cached_property
    def specifiers(self) -> LockSpecifiers:
        """The dependency specifiers of every package, in three views.

        A single pass reads `[package.metadata].requires-dist` and
        `[package.metadata.requires-dev]`. See {class}`LockSpecifiers`.
        """
        by_package: dict[str, dict[str, str]] = {}
        by_subgraph: dict[str, dict[str, str]] = {}
        by_main: dict[str, dict[str, str]] = {}

        for package in self.data.get("package", []):
            pkg_name = package.get("name", "")
            if not pkg_name:
                continue

            pkg_deps: dict[str, str] = {}
            main_deps: dict[str, str] = {}
            metadata = package.get("metadata", {})

            for dep in metadata.get("requires-dist", []):
                if not isinstance(dep, dict):
                    continue
                dep_name = dep.get("name", "")
                specifier = dep.get("specifier", "")
                if dep_name and specifier:
                    pkg_deps[dep_name] = specifier
                if not dep_name:
                    continue
                # Index by extra when the marker gates the dependency behind one;
                # everything else is declared unconditionally.
                match = EXTRA_MARKER_RE.search(dep.get("marker", ""))
                if match:
                    by_subgraph.setdefault(match.group(1), {})[dep_name] = specifier
                else:
                    main_deps[dep_name] = specifier

            for group_name, group_deps in metadata.get("requires-dev", {}).items():
                group_specs: dict[str, str] = {}
                for dep in group_deps:
                    if not isinstance(dep, dict):
                        continue
                    dep_name = dep.get("name", "")
                    specifier = dep.get("specifier", "")
                    if dep_name:
                        group_specs[dep_name] = specifier
                        if specifier:
                            pkg_deps[dep_name] = specifier
                if group_specs:
                    by_subgraph[group_name] = group_specs

            # The unconditional declaration wins, an empty specifier included:
            # the edge it labels is the one a plain install of the package draws.
            for dep_name, specifier in main_deps.items():
                if specifier:
                    pkg_deps[dep_name] = specifier
                else:
                    pkg_deps.pop(dep_name, None)

            if pkg_deps:
                by_package[pkg_name] = pkg_deps
            # Only the workspace's own packages carry a `metadata` table, and
            # those are the ones a dependency graph can be rooted on. Record the
            # key even when nothing is declared unconditionally, so an empty
            # mapping stays distinguishable from a package the lock omits.
            if metadata:
                by_main[pkg_name] = main_deps

        return LockSpecifiers(
            by_package=by_package, by_subgraph=by_subgraph, by_main=by_main
        )

    @cached_property
    def empty_extras(self) -> dict[str, frozenset[str]]:
        """Package name to the extras requested of it that install nothing.

        A project's own entry records the extras its declarations select, in
        the `extras` field of `[package.metadata]`. The selected package lists
        what each extra pulls in under `[package.optional-dependencies]`, and
        uv leaves an extra out of that table when it adds no package: the
        package does not define the extra, or markers exclude all its
        requirements on the Python versions the project supports. A package
        locked at several versions keeps an extra that any one of them
        resolves.

        Only the extras the lock was resolved with are judged, so a declaration
        added since the last `uv lock` never reads as an empty extra. A package
        the lock does not hold is absent.
        """
        requested: dict[str, set[str]] = {}
        resolved: dict[str, set[str]] = {}
        for package in self.data.get("package", []):
            name = package.get("name", "")
            if not name:
                continue
            resolved.setdefault(canonicalize_name(name), set()).update(
                canonicalize_name(extra)
                for extra in package.get("optional-dependencies", {})
            )
            metadata = package.get("metadata", {})
            declarations = [
                *metadata.get("requires-dist", []),
                *(
                    dep
                    for group in metadata.get("requires-dev", {}).values()
                    for dep in group
                ),
            ]
            for dep in declarations:
                if isinstance(dep, dict) and dep.get("name") and dep.get("extras"):
                    requested.setdefault(canonicalize_name(dep["name"]), set()).update(
                        canonicalize_name(extra) for extra in dep["extras"]
                    )
        return {
            name: frozenset(extras - resolved[name])
            for name, extras in requested.items()
            if name in resolved and extras - resolved[name]
        }

    def version_of(self, name: str) -> str:
        """Locked version of *name*, in any PEP 503 spelling.

        uv writes every package under its canonical name, while a declaration
        or an `exclude-newer-package` key keeps the spelling its author typed.

        :param name: A package name, in any spelling.
        :return: The version, or empty when the lock does not hold the package.
        """
        return self.versions.get(canonicalize_name(name), "")

    def versions_of(self, name: str) -> tuple[str, ...]:
        """Every locked version of *name*, in any PEP 503 spelling.

        :param name: A package name, in any spelling.
        :return: The {attr}`locked_versions` of *name*, or an empty tuple when
            the lock does not hold the package.
        """
        return self.locked_versions.get(canonicalize_name(name), ())

    def upload_time_of(self, name: str) -> str:
        """Upload time of the locked version of *name*, in any PEP 503 spelling.

        :param name: A package name, in any spelling.
        :return: The ISO 8601 upload time. Empty for a package the lock does
            not hold, and for one it holds from a git or path source:
            {meth}`version_of` tells the two apart.
        """
        return self.upload_times.get(canonicalize_name(name), "")

    def uploaded_at(self, name: str) -> datetime | None:
        """Parsed {meth}`upload_time_of`, or `None` when there is none to parse."""
        return parse_iso_datetime(self.upload_time_of(name))

    def empty_extras_of(self, name: str) -> frozenset[str]:
        """The {attr}`empty_extras` of *name*, in any PEP 503 spelling.

        :param name: A package name, in any spelling.
        :return: The canonical names of its extras that install nothing.
        """
        return self.empty_extras.get(canonicalize_name(name), frozenset())

    def neighbors_of(self, name: str) -> frozenset[str]:
        """The packages *name* depends on, and the packages that depend on it.

        :param name: A package name, in any spelling.
        :return: Their canonical names, without *name* itself.
        """
        canonical = canonicalize_name(name)
        dependents = {
            other for other, edges in self.dependencies.items() if canonical in edges
        }
        own = self.dependencies.get(canonical, frozenset())
        return (own | dependents) - {canonical}


def diff_lock_versions(
    before: Mapping[str, str],
    after: Mapping[str, str],
) -> list[tuple[str, str, str]]:
    """Compare two version mappings and return the list of changes.

    :param before: Package versions before the upgrade.
    :param after: Package versions after the upgrade.
    :return: A sorted list of `(name, old_version, new_version)` tuples.
        `old_version` is empty for added packages; `new_version` is empty
        for removed packages.
    """
    changes = []
    for name in sorted(set(before) | set(after)):
        old = before.get(name, "")
        new = after.get(name, "")
        if old != new:
            changes.append((name, old, new))
    return changes
