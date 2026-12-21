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

"""Find, read and walk the GitHub Actions workflow files of a repository.

Every reader of a workflow goes through this module: the repository lint, the
workflow lint, the CI status report, `repomatic init` and the pin updaters. So
they agree on which files count as workflows (both extensions GitHub accepts),
on how a file parses, and on what a job or a step is.

A leaf module: it imports nothing from the rest of the package, so any module
can use it without the risk of an import cycle.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import NamedTuple

import yaml
from wcmatch import fnmatch

# The fastest safe YAML loader this PyYAML build provides. `CSafeLoader` binds
# libyaml and parses about ten times faster than the pure-Python `SafeLoader`.
# Both resolve the same YAML 1.1 types, so a document reads the same through
# either. A PyYAML built without libyaml lacks the C loader. Imported rather
# than read with `getattr()`, so ruff's S506 sees a safe loader at each call.
try:
    from yaml import CSafeLoader as _YAML_LOADER
except ImportError:
    from yaml import SafeLoader as _YAML_LOADER

TYPE_CHECKING = False
if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from typing import Any, Final

WORKFLOW_DIR: Final[Path] = Path(".github/workflows")
"""Directory GitHub reads a repository's workflows from, relative to its root.

`repomatic init` writes the workflows there and every check reads them from
there, so the generator and the checks cannot disagree about where a workflow
lives.
"""

GITHUB_YAML_PATTERNS: Final[tuple[str, ...]] = (
    ".github/workflows/*.yaml",
    ".github/workflows/*.yml",
    ".github/actions/**/*.yaml",
    ".github/actions/**/*.yml",
)
"""Globs matching every workflow and composite-action file of a repository.

Rooted at the repository root rather than at `.github/`, so the same patterns
work against the current directory and against an arbitrary target tree. Both
`.yml` and `.yaml` are listed because GitHub accepts either, whatever this
project's own [long-extension convention](https://repomatic.net)
prefers: a downstream repository is free to have picked the short one.

The pin updaters read the pins to bump from these files, and `repomatic init`
reads them to floor a new pin. The two must agree on which files carry a pin,
or `init` would floor against a file `sync-workflow-pins` never bumps.
"""

WORKFLOW_SUFFIXES: Final[frozenset[str]] = frozenset((".yaml", ".yml"))
"""File extensions GitHub reads a workflow from."""

PATH_FILTER_EVENTS: Final[tuple[str, ...]] = (
    "push",
    "pull_request",
    "pull_request_target",
)
"""The triggers that take a `paths:` filter, in GitHub's workflow syntax."""

PATH_FILTER_FLAGS: Final[int] = (
    fnmatch.CASE | fnmatch.DOTMATCH | fnmatch.EXTMATCH | fnmatch.FORCEUNIX
)
"""The wcmatch `fnmatch` flags that read a pattern of {func}`path_filter_pattern`.

`CASE` and `FORCEUNIX` keep the match case-sensitive on every platform, as
GitHub's is: an entry `tests/**` matches no file under `Tests/`. `DOTMATCH`
lets `*` match a leading dot, as GitHub's `*` does. `EXTMATCH` reads the
`?(...)` and `+(...)` groups that the translation writes.
"""


def github_yaml_paths(root: Path) -> list[Path]:
    """Every workflow and composite-action file under *root*.

    :param root: Root of the repository to scan.
    :return: The files matching {data}`GITHUB_YAML_PATTERNS`, sorted.
    """
    return sorted({
        path for pattern in GITHUB_YAML_PATTERNS for path in root.glob(pattern)
    })


def workflow_paths(directory: Path = WORKFLOW_DIR) -> list[Path]:
    """Every workflow file in *directory*.

    :param directory: Directory holding the workflow files.
    :return: The `.yaml` and `.yml` files, sorted. Empty when the directory
        does not exist.
    """
    if not directory.is_dir():
        return []
    return sorted(
        path
        for path in directory.iterdir()
        if path.suffix in WORKFLOW_SUFFIXES and path.is_file()
    )


def read_texts(paths: Iterable[Path]) -> dict[Path, str]:
    """Read each of *paths*, skipping the files that cannot be read.

    :param paths: The files to read.
    :return: A mapping of path to file content, in the order of *paths*. A file
        that cannot be read is logged as a warning and left out.
    """
    texts: dict[Path, str] = {}
    for path in paths:
        try:
            texts[path] = path.read_text(encoding="UTF-8")
        except OSError as error:
            logging.warning(f"Could not read {path}: {error}")
    return texts


def read_workflow_texts(directory: Path = WORKFLOW_DIR) -> dict[Path, str]:
    """Read every workflow file in *directory*, skipping the unreadable ones.

    The raw-text half of the workflow walk, for the checks that match against
    the file as written rather than as parsed: an argument inside a folded
    scalar is one opaque string to a YAML parser, whichever way the file is
    loaded.

    :param directory: Directory holding the workflow files.
    :return: A mapping of path to file content, in sorted path order.
    """
    return read_texts(workflow_paths(directory))


def load_workflow(text: str) -> dict[str, Any] | None:
    """Parse the text of one workflow file.

    :param text: The file content.
    :return: The parsed document, or `None` when *text* is not YAML or does not
        parse into a mapping, which is the only shape a workflow can take.
    """
    try:
        data = yaml.load(text, Loader=_YAML_LOADER)
    except yaml.YAMLError as error:
        logging.debug(f"Workflow text does not parse as YAML: {error}")
        return None
    return data if isinstance(data, dict) else None


def parse_workflow_texts(texts: Mapping[Path, str]) -> dict[Path, dict[str, Any]]:
    """Parse pre-read workflow texts, keeping the ones that hold a mapping.

    The parsed half of the workflow walk. A file that does not parse is
    reported as a warning naming it, then skipped.

    :param texts: Raw file contents keyed by path, from
        {func}`read_workflow_texts`.
    :return: A mapping of path to parsed document.
    """
    workflows: dict[Path, dict[str, Any]] = {}
    for path, text in texts.items():
        try:
            data = yaml.load(text, Loader=_YAML_LOADER)
        except yaml.YAMLError as error:
            logging.warning(f"Could not parse {path}: {error}")
            continue
        if isinstance(data, dict):
            workflows[path] = data
    return workflows


def load_workflows(directory: Path = WORKFLOW_DIR) -> dict[Path, dict[str, Any]]:
    """Read and parse every workflow file in *directory*.

    :param directory: Directory holding the workflow files.
    :return: A mapping of path to parsed document, in sorted path order.
    """
    return parse_workflow_texts(read_workflow_texts(directory))


def workflow_triggers(data: object) -> dict[str, Any]:
    """Extract a parsed workflow's triggers, as a mapping of event to settings.

    GitHub accepts three shapes for `on:`: a single event (`on: push`), a list of
    events (`on: [push, pull_request]`) and a mapping of each event to its
    settings. The first two read as a mapping of each event to `None`. That is
    also how the third shape parses an event with no settings, so every caller
    reads the events the same way, whatever shape the file uses.

    ```{note}
    PyYAML follows YAML 1.1, where a bare `on` key parses as the boolean `True`
    while a quoted `"on"` stays a string. Both spellings occur in the wild, so
    every reader of a workflow's triggers has to try the boolean key first and
    the string key second. Resolving that here once keeps the quirk from being
    re-remembered at each call site.
    ```

    :param data: A parsed workflow, from {func}`load_workflow`.
    :return: The trigger mapping, empty when *data* is not a mapping or declares
        no triggers.
    """
    if not isinstance(data, dict):
        return {}
    triggers = data.get(True, data.get("on"))
    if isinstance(triggers, str):
        return {triggers: None}
    if isinstance(triggers, list):
        return dict.fromkeys(event for event in triggers if isinstance(event, str))
    return triggers if isinstance(triggers, dict) else {}


def path_filter_pattern(entry: str) -> str:
    """Spell one entry of a `paths:` filter in the wcmatch `fnmatch` dialect.

    GitHub's
    [filter syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#filter-pattern-cheat-sheet)
    is not a shell glob. Its `?` and `+` repeat the character before them, as
    in a regular expression, and its `**` also matches `/` inside a path
    segment: `**.js` matches `src/app.js`. The wcmatch `glob` dialect reads
    these three in another way. The `fnmatch` dialect reads `/` as an ordinary
    character, and its extended groups give the rest:

    - `**/` becomes `?(*/)`: no directory, or any number of them.
    - `**` becomes `*`: any characters, `/` included.
    - `*` becomes `*([!/])`: any characters but `/`.
    - `c?` becomes `?(c)` and `c+` becomes `+(c)`, where `c` is the character
      or the bracket class before the operator.
    - `[...]` stays a bracket class.

    Each other character is escaped, so it matches only itself.

    :param entry: One entry, without the `!` that negates it.
    :return: The pattern to match with {data}`PATH_FILTER_FLAGS`.
    """
    tokens: list[str] = []
    index = 0
    while index < len(entry):
        char = entry[index]
        if entry.startswith("**/", index):
            tokens.append("?(*/)")
            index += 3
            continue
        if entry.startswith("**", index):
            tokens.append("*")
            index += 2
            continue
        close = entry.find("]", index + 2) if char == "[" else -1
        if close != -1:
            tokens.append(entry[index : close + 1])
            index = close + 1
            continue
        if char == "*":
            tokens.append("*([!/])")
        elif char in "?+" and tokens:
            tokens[-1] = f"{char}({tokens[-1]})"
        else:
            tokens.append(fnmatch.escape(char))
        index += 1
    return "".join(tokens)


def path_filter_match(
    entry: str, paths: Iterable[str], *, ignore_case: bool = False
) -> str | None:
    """Find the first of *paths* that one entry of a `paths:` filter matches.

    :param entry: One entry, without the `!` that negates it.
    :param paths: Repository paths, relative to its root, with `/` as the
        separator.
    :param ignore_case: Match without regard to case. GitHub never does: this
        finds the path that an entry misses only by its case.
    :return: The first path that the entry matches, or `None`.
    """
    flags = PATH_FILTER_FLAGS
    if ignore_case:
        flags = (flags & ~fnmatch.CASE) | fnmatch.IGNORECASE
    matcher = fnmatch.compile(path_filter_pattern(entry), flags=flags)
    return next((path for path in paths if matcher.match(path)), None)


class PathFilter(NamedTuple):
    """The `paths:` filter of one trigger of one workflow."""

    # Spelled in full: Sphinx renders the signature of a named tuple from its
    # generated `__new__`, which reads no import of this module.
    path: pathlib.Path
    """The workflow file."""

    event: str
    """The trigger, one of {data}`PATH_FILTER_EVENTS`."""

    entries: tuple[str, ...]
    """The entries that select files, in file order.

    An entry that starts with `!` is left out. It only removes files that an
    entry before it selects, so it never starts a run.
    """

    @property
    def workflow_path(self) -> str:
        """The path of the workflow file in the repository, as git spells it.

        GitHub reads a workflow only from {data}`WORKFLOW_DIR`, so the file
        name is enough, whatever directory {attr}`path` is relative to.
        """
        return f"{WORKFLOW_DIR.as_posix()}/{self.path.name}"

    def dead_entries(self, paths: Sequence[str]) -> tuple[str, ...]:
        """The entries that match none of *paths*.

        :param paths: Repository paths, relative to its root, with `/` as the
            separator.
        :return: The entries, in file order.
        """
        return tuple(
            entry for entry in self.entries if path_filter_match(entry, paths) is None
        )

    def outside_entries(self) -> tuple[str, ...]:
        """The entries that do not match the workflow file itself.

        A filter with none, like the one of a workflow meant to run only when
        its own file changes, starts on that file alone by design.
        """
        return tuple(
            entry
            for entry in self.entries
            if path_filter_match(entry, (self.workflow_path,)) is None
        )

    def reaches_beyond_itself(self, paths: Sequence[str]) -> bool:
        """Whether an entry matches a path of *paths* other than the workflow file.

        :param paths: Repository paths, relative to its root, with `/` as the
            separator.
        """
        others = [path for path in paths if path != self.workflow_path]
        return any(path_filter_match(entry, others) for entry in self.entries)


def path_filters(workflows: Mapping[Path, Mapping[str, Any]]) -> list[PathFilter]:
    """Every `paths:` filter of *workflows*, in file order, then trigger order.

    Only the triggers of {data}`PATH_FILTER_EVENTS` take one. A `paths:` value
    that is not a list is skipped, and so is an entry that is not a string.

    :param workflows: Parsed workflow documents, keyed by path.
    """
    filters = []
    for path, data in workflows.items():
        for event, settings in workflow_triggers(data).items():
            entries = settings.get("paths") if isinstance(settings, dict) else None
            if event not in PATH_FILTER_EVENTS or not isinstance(entries, list):
                continue
            selecting = tuple(
                entry
                for entry in entries
                if isinstance(entry, str) and not entry.startswith("!")
            )
            filters.append(PathFilter(path, event, selecting))
    return filters


def jobs_of(data: Mapping[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield `(job_id, job)` for every job mapping of one workflow.

    The one place the "a job is a mapping" guard lives: a `jobs:` key that is
    not a mapping yields nothing, and a malformed job (a string, a list) is
    skipped, so no walker trips over either.

    :param data: One parsed workflow document.
    """
    jobs = data.get("jobs")
    if not isinstance(jobs, dict):
        return
    for job_id, job in jobs.items():
        if isinstance(job, dict):
            yield str(job_id), job


def steps_of(job: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    """Yield every step mapping of one job, with the guard of {func}`jobs_of`.

    :param job: One job mapping.
    """
    steps = job.get("steps")
    if not isinstance(steps, list):
        return
    for step in steps:
        if isinstance(step, dict):
            yield step


def iter_jobs(
    workflows: Mapping[Path, Mapping[str, Any]],
) -> Iterator[tuple[Path, str, dict[str, Any]]]:
    """Yield `(path, job_id, job)` for every job across *workflows*.

    :param workflows: Parsed workflow documents, keyed by path.
    """
    for path, data in workflows.items():
        for job_id, job in jobs_of(data):
            yield path, job_id, job


def iter_steps(
    workflows: Mapping[Path, Mapping[str, Any]],
) -> Iterator[tuple[Path, str, dict[str, Any]]]:
    """Yield `(path, job_id, step)` for every step across *workflows*.

    :param workflows: Parsed workflow documents, keyed by path.
    """
    for path, job_id, job in iter_jobs(workflows):
        for step in steps_of(job):
            yield path, job_id, step


def literal_runners(
    workflow_dir: Path = WORKFLOW_DIR,
    workflows: Mapping[Path, Mapping[str, Any]] | None = None,
) -> dict[str, list[str]]:
    """Every runner image this repository names outright, and where.

    Only literals: a value built from an expression (`${{ matrix.os }}`) names
    no image here, and the axis it draws from is checked at its definition, like
    the literal list {func}`matrix_runners` reads. A thin caller declares no
    `steps:` and runs on whatever the reusable workflow chose, which is that
    workflow's business rather than this repository's.

    Separate from {data}`~repomatic.matrix.axes.KNOWN_RUNNERS`, and
    deliberately so. That set is what this project has *chosen*; this function
    reports what it is *running*, and the two diverge exactly when something has
    been left behind. Callers wanting "an image this repository has a stake in"
    need the union of both.

    :param workflow_dir: Directory holding the workflow files. Ignored when
        *workflows* is supplied.
    :param workflows: Pre-parsed workflows, read from disk when `None`.
    :return: A mapping of runner label to the `file.yaml:job-id` locations
        naming it, empty when no job names one literally.
    """
    if workflows is None:
        workflows = load_workflows(workflow_dir)
    seen: dict[str, list[str]] = {}
    for path, job_id, job in iter_jobs(workflows):
        if "steps" not in job:
            continue
        runner = job.get("runs-on")
        if not isinstance(runner, str) or "${{" in runner:
            continue
        seen.setdefault(runner, []).append(f"{path.name}:{job_id}")
    return seen


def matrix_runners(
    workflow_dir: Path = WORKFLOW_DIR,
    workflows: Mapping[Path, Mapping[str, Any]] | None = None,
) -> dict[str, list[str]]:
    """Every runner image a job's own matrix lists outright, and where.

    A job whose `runs-on:` reads `matrix.os` runs on each image of its matrix:
    the `os` axis, and the `os` of each `include` row. When that matrix is
    written out in the workflow rather than computed, its labels are as literal
    as a `runs-on:` value, and {func}`literal_runners` cannot see them. A
    matrix built from an expression, like the test matrix `show-metadata`
    computes, names no image here.

    :param workflow_dir: Directory holding the workflow files. Ignored when
        *workflows* is supplied.
    :param workflows: Pre-parsed workflows, read from disk when `None`.
    :return: A mapping of runner label to the `file.yaml:job-id` locations
        listing it, empty when no job's matrix lists one literally.
    """
    if workflows is None:
        workflows = load_workflows(workflow_dir)
    seen: dict[str, list[str]] = {}
    for path, job_id, job in iter_jobs(workflows):
        runner = job.get("runs-on")
        if "steps" not in job or not isinstance(runner, str):
            continue
        if "matrix.os" not in runner:
            continue
        matrix = (job.get("strategy") or {}).get("matrix")
        if not isinstance(matrix, dict):
            continue
        axis = matrix.get("os")
        labels = list(axis) if isinstance(axis, list) else []
        for row in matrix.get("include") or ():
            if isinstance(row, dict):
                labels.append(row.get("os"))
        location = f"{path.name}:{job_id}"
        for label in labels:
            if not isinstance(label, str) or "${{" in label:
                continue
            locations = seen.setdefault(label, [])
            if location not in locations:
                locations.append(location)
    return seen
