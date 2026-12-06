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

"""Read the version updates a repository asks Dependabot for.

A `dependabot.yml` file turns on Dependabot version updates, with one entry of
its `updates` list per ecosystem. The dependency updaters of `repomatic` run
some of the same updates, and an entry that asks Dependabot for one of them
makes each bump arrive twice, as two pull requests. {class}`DependabotConfig`
tells those entries from the ones no repomatic job runs. The
`superseded-dependabot-updates` check of `lint-repo` names them, and
`repomatic init --delete-unmodified` deletes a file that holds nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

import yaml

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Container, Mapping
    from pathlib import Path

    from ..config import Config


ROOT_ACTION_FILES = ("action.yml", "action.yaml")
"""The metadata file of an action that a repository publishes from its root."""

ROOT_DIRECTORIES = frozenset({"", "."})
"""The spellings of the repository root, once the slashes around them are cut.

Dependabot writes the root `/`, and reads `/.` and `./` the same way.
"""


@dataclass(frozen=True)
class DependabotUpdate:
    """One entry of the `updates` list of a Dependabot config."""

    ecosystem: str
    """Its `package-ecosystem`, like `github-actions` or `cargo`."""

    directories: tuple[str, ...]
    """Its `directory`, or the items of its `directories`, as written."""

    updater: str | None = None
    """The repomatic job that runs the same update, or `None` when no job does.

    {meth}`DependabotConfig.parse` sets it.
    """

    @property
    def at_root(self) -> bool:
        """Whether every directory of the entry is the repository root.

        `False` for an entry that names no directory: nothing then says which
        files it updates.
        """
        return bool(self.directories) and all(
            directory.strip().strip("/") in ROOT_DIRECTORIES
            for directory in self.directories
        )

    @property
    def label(self) -> str:
        """The entry the way a `lint-repo` line names it, like `` `uv` on `/` ``."""
        if not self.directories:
            return f"`{self.ecosystem}`"
        where = ", ".join(f"`{directory}`" for directory in self.directories)
        return f"`{self.ecosystem}` on {where}"


def _directories(entry: Mapping[str, object]) -> tuple[str, ...] | None:
    """Read the directories of one `updates` entry.

    :param entry: The entry, parsed.
    :return: The `directory` value, then the `directories` items, in that
        order. `None` when one of them is not text.
    """
    found: list[object] = []
    if "directory" in entry:
        found.append(entry["directory"])
    if "directories" in entry:
        listed = entry["directories"]
        if not isinstance(listed, list):
            return None
        found.extend(listed)
    if not all(isinstance(directory, str) for directory in found):
        return None
    return tuple(str(directory) for directory in found)


@dataclass(frozen=True)
class DependabotConfig:
    """The updates one Dependabot config file asks for.

    A file that is no Dependabot config keeps its path, no update, and the
    reason in {attr}`error`. Nothing then tells which updates it asks for, so
    no caller counts it as clean, nor as superseded.
    """

    PATHS: ClassVar[tuple[str, ...]] = (
        ".github/dependabot.yml",
        ".github/dependabot.yaml",
    )
    """Where GitHub reads a Dependabot config, relative to the repository root.

    GitHub accepts both extensions, so a repository can hold either file.
    """

    COVERED_ECOSYSTEMS: ClassVar[Mapping[str, str]] = {
        "github-actions": "sync-action-pins",
        "uv": "sync-uv-lock",
    }
    """The Dependabot ecosystems a repomatic job updates, each mapped to that job.

    `sync-action-pins` bumps each action that a workflow or a composite action
    under `.github/` pins, which is what the `github-actions` ecosystem
    updates. `sync-uv-lock` runs `uv lock --upgrade` on the `uv.lock` at the
    repository root, which is what the `uv` ecosystem updates.

    The `pip` ecosystem is not covered. It updates the `requirements.txt`,
    `Pipfile`, `setup.py` and `setup.cfg` files, and the specifiers of
    `pyproject.toml`. `sync-uv-lock` reads none of these files and rewrites no
    specifier: it re-locks `uv.lock` within the specifiers as written. Without
    the entry, Dependabot would stop updating these files, and no job would
    update them in its place.

    An entry of a covered ecosystem counts as covered only when every directory
    it names is the repository root (see {attr}`DependabotUpdate.at_root`).
    `sync-uv-lock` re-locks the root `uv.lock` alone, so a `uv` entry on
    `/docs` names a lockfile no job updates. An entry on another directory
    therefore stays uncovered, even a `github-actions` entry on a composite
    action that `sync-action-pins` reads: the check then misses one duplicate,
    where a wrong deletion would stop an update. {meth}`updaters` drops the
    ecosystems that a repository leaves to Dependabot.
    """

    path: str
    """The file, relative to the repository root, like `.github/dependabot.yml`."""

    updates: tuple[DependabotUpdate, ...] = ()
    """Each entry of its `updates` list, in file order."""

    error: str | None = None
    """Why the file is no Dependabot config, or `None` when it parsed."""

    @classmethod
    def updaters(cls, config: Config, root: Path) -> dict[str, str]:
        """The ecosystems a repomatic job updates in a repository, mapped to the job.

        Starts from {attr}`COVERED_ECOSYSTEMS`, and drops an ecosystem in two
        cases:

        - `[tool.repomatic]` turns its job off, like `uv-lock.sync = false`
          does for `sync-uv-lock`. Dependabot is then the only updater of the
          ecosystem.
        - It is `github-actions`, and the root holds the `action.yml` of an
          action. Dependabot reads that file for an entry on `/`, and
          `sync-action-pins` does not read it.

        :param config: The `[tool.repomatic]` configuration.
        :param root: The repository root.
        """
        jobs = {
            ecosystem: job
            for ecosystem, job in cls.COVERED_ECOSYSTEMS.items()
            # The switch of a `sync-X` job is the `X.sync` key.
            if config.is_enabled(f"{job.removeprefix('sync-')}.sync")
        }
        if any((root / name).is_file() for name in ROOT_ACTION_FILES):
            jobs.pop("github-actions", None)
        return jobs

    @classmethod
    def parse(cls, path: str, text: str, jobs: Mapping[str, str]) -> DependabotConfig:
        """Read the `updates` entries of a Dependabot config.

        A file with no `updates` key asks for no update, and parses.

        :param path: The file *text* comes from, relative to the repository
            root.
        :param text: The content of the file.
        :param jobs: The ecosystems a repomatic job updates in the repository,
            from {meth}`updaters`.
        :return: The config. {attr}`error` is set when *text* is not YAML, or
            when an entry of `updates` names no ecosystem or a directory that
            is not text.
        """
        try:
            document = yaml.safe_load(text)
        except yaml.YAMLError as error:
            mark = getattr(error, "problem_mark", None)
            where = f" at line {mark.line + 1}" if mark is not None else ""
            return cls(path, error=f"not valid YAML{where}")
        if not isinstance(document, dict):
            return cls(path, error="not a YAML mapping")
        entries = document.get("updates") or []
        if not isinstance(entries, list):
            return cls(path, error="`updates` is not a list")
        updates: list[DependabotUpdate] = []
        for entry in entries:
            if not isinstance(entry, dict):
                return cls(path, error="an `updates` entry is not a mapping")
            ecosystem = entry.get("package-ecosystem")
            if not isinstance(ecosystem, str) or not ecosystem:
                return cls(
                    path, error="an `updates` entry names no `package-ecosystem`"
                )
            directories = _directories(entry)
            if directories is None:
                return cls(
                    path,
                    error=f"the `{ecosystem}` entry names a directory that is not text",
                )
            update = DependabotUpdate(ecosystem, directories)
            if update.at_root:
                update = DependabotUpdate(ecosystem, directories, jobs.get(ecosystem))
            updates.append(update)
        return cls(path, tuple(updates))

    @classmethod
    def read_all(cls, root: Path, config: Config) -> list[DependabotConfig]:
        """Read each Dependabot config of a repository, in {attr}`PATHS` order.

        :param root: The repository root.
        :param config: The `[tool.repomatic]` configuration, for {meth}`updaters`.
        :return: One config per file present, none when the repository has no
            such file.
        """
        jobs = cls.updaters(config, root)
        found = []
        for path in cls.PATHS:
            target = root / path
            if not target.is_file():
                continue
            try:
                text = target.read_text(encoding="UTF-8")
            except (OSError, UnicodeDecodeError) as error:
                found.append(cls(path, error=f"unreadable: {error}"))
                continue
            found.append(cls.parse(path, text, jobs))
        return found

    def duplicates(self, kept: Container[str] = ()) -> tuple[DependabotUpdate, ...]:
        """The entries that ask for an update a repomatic job runs.

        :param kept: Ecosystems the repository keeps with Dependabot on
            purpose, left out of the answer.
        """
        return tuple(
            update
            for update in self.updates
            if update.updater and update.ecosystem not in kept
        )

    def uncovered(self) -> tuple[DependabotUpdate, ...]:
        """The entries that ask for an update no repomatic job runs."""
        return tuple(update for update in self.updates if not update.updater)

    def verdict(self, kept: Container[str] = ()) -> bool | None:
        """Whether the file asks for no update a repomatic job runs.

        :param kept: Ecosystems the repository keeps with Dependabot on
            purpose, which do not count.
        :return: `None` when the file does not parse.
        """
        if self.error is not None:
            return None
        return not self.duplicates(kept)

    @property
    def superseded(self) -> bool:
        """Whether a repomatic job runs every update the file asks for.

        `False` for a file that asks for no update, and for one that does not
        parse, whose updates are unknown.
        """
        return self.error is None and bool(self.updates) and not self.uncovered()
