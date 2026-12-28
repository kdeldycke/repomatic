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

"""Keep `.git-blame-ignore-revs` listing the commits of the formatter pull requests.

`git blame` skips each commit the file lists, and credits the lines of that
commit to the commit before it. The blame view of GitHub reads the file at the
root of the repository by itself. A local `git blame` reads it once the
`blame.ignoreRevsFile` setting names it.

The file belongs to the repository. The `repomatic-blame-ignore` skill writes
its first version, which also lists the reformatting commits that no formatter
pull request made. The `sync-blame-ignore-revs` command then appends the commit
of each formatter pull request merged since. It never rewrites or removes a
line, and never adds a SHA that the file mentions, in an entry or in a comment.

```{note}
A pull request cannot list its own commit. The rebase and squash merges of
GitHub create the commit that reaches the default branch, and that commit gets
a SHA that no branch held before the merge. So the command reads the merged
pull requests back from the GitHub API, and takes the commit that each one put
on the default branch. The head branch of the pull request tells a formatter
pull request from the others: the commit subject plays no part.
```

```{tip}
To read the file in every clone of a machine, set `blame.ignoreRevsFile` to
`:(optional).git-blame-ignore-revs` once, in the global git configuration. Git
`2.52.0` and later skip a setting with the `:(optional)` prefix in a repository
that has no such file. Without the prefix, `git blame` stops there with
`fatal: could not open object name list`. An older git reads the prefix as
part of the path, so the setting then fails in every repository.
```
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from .git_ops import FULL_SHA_PATTERN, ObjectFormat
from .github.gh import iter_graphql_nodes

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from typing import Any, Final


BLAME_IGNORE_REVS_PATH = Path(".git-blame-ignore-revs")
"""Path to the file in the repository root, where the blame view of GitHub reads it."""

FORMATTER_BRANCHES: Final[tuple[str, ...]] = (
    "format-javascript",
    "format-json",
    "format-markdown",
    "format-pyproject",
    "format-python",
    "format-shell",
)
"""Head branches of the pull requests whose commit only reformats files.

Each one is the branch of a `format-*` job of the autofix workflow.
`format-images` stays out: it rewrites binary files, which `git blame` does not
read. `tests/test_blame_ignore_revs.py` holds every bundled `format-*` template
to this list.
"""

BLAME_IGNORE_REVS_HEADER = """\
# Commits that only reformat files. git blame skips each one, and credits its
# lines to the commit before. The blame view of GitHub reads this file by
# itself. For a local git blame, run once in each clone:
#   git config blame.ignoreRevsFile .git-blame-ignore-revs
#
# repomatic sync-blame-ignore-revs appends the commit of each merged formatter
# pull request. It never adds a SHA that this file mentions: to drop an entry
# for good, comment it out instead of deleting it.
"""
"""Comment that opens the file when `sync-blame-ignore-revs` creates it."""

MERGED_PULL_REQUESTS_QUERY = """
query($owner: String!, $name: String!, $branch: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(
      states: MERGED
      headRefName: $branch
      first: 100
      after: $cursor
      orderBy: {field: CREATED_AT, direction: ASC}
    ) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number
        title
        mergedAt
        headRefOid
        isCrossRepository
        commits { totalCount }
        mergeCommit {
          oid
          parents { totalCount }
          associatedPullRequests(first: 10) { nodes { number } }
        }
      }
    }
  }
}
"""
"""Merged pull requests of one head branch, with the commits each one merged."""

_FULL_SHA_RE = re.compile(FULL_SHA_PATTERN, re.IGNORECASE)
"""A full SHA, in the upper or lower case that git reads in the file."""

_HEX_RUN_RE = re.compile(
    rf"[0-9a-f]{{{min(fmt.hex_length for fmt in ObjectFormat)},}}", re.IGNORECASE
)
"""A run of hex digits long enough to be a full SHA, wherever it stands."""


@dataclass(frozen=True)
class Entry:
    """One line of the file that `git blame` reads as an object name."""

    line: int
    """Number of the line in the file, from 1."""

    text: str
    """The line, without its comment and the whitespace around it."""

    @property
    def is_full_sha(self) -> bool:
        """Whether git can read the entry.

        Git stops `git blame` with `fatal: invalid object name` on any other
        text, like an abbreviated SHA or a branch name.
        """
        return _FULL_SHA_RE.fullmatch(self.text) is not None


def parse_entries(content: str) -> tuple[Entry, ...]:
    """Read the entries of *content* the way `git blame` reads the file.

    Like git, cut each line at its first `#`, strip the whitespace around what
    remains, and skip a line that ends up empty.

    :param content: The text of the file.
    :return: Each entry, in file order.
    """
    entries = []
    for number, line in enumerate(content.splitlines(), start=1):
        text = line.split("#", 1)[0].strip()
        if text:
            entries.append(Entry(number, text))
    return tuple(entries)


def mentioned_shas(content: str) -> frozenset[str]:
    """Every full SHA that *content* holds, in an entry or in a comment, lowercased.

    :param content: The text of the file.
    """
    return frozenset(match.lower() for match in _HEX_RUN_RE.findall(content))


@dataclass(frozen=True)
class FormatterCommit:
    """The commit that one merged formatter pull request put on the default branch."""

    sha: str
    """Full SHA of the commit, lowercased."""

    merged_at: str
    """Time of the merge, in ISO 8601."""

    title: str
    """Title of the pull request."""

    number: int
    """Number of the pull request."""

    @classmethod
    def from_pull_request(
        cls, pull_request: Mapping[str, Any]
    ) -> FormatterCommit | None:
        """Read the commit that *pull_request* put on the default branch.

        :param pull_request: One node of {data}`MERGED_PULL_REQUESTS_QUERY`.
        :return: `None` for a pull request from a fork, for one with more than
            one commit, and for one whose merge commit is not its own. A commit
            added by hand to a formatter pull request can change more than the
            layout, and a rebase merge puts each of its commits on the default
            branch while GitHub reports the last one only.

        ```{caution}
        GitHub can report a merge commit that another pull request made. When
        the changes of a pull request are already on the default branch, its
        rebase merge creates no commit, and GitHub then reports the head of the
        branch at the time of the merge, like a dependency bump merged a minute
        before. So a merge commit counts only when GitHub associates it with
        the pull request.
        ```
        """
        number = pull_request["number"]
        if pull_request.get("isCrossRepository"):
            logging.debug(f"Skip PR #{number}: it comes from a fork.")
            return None
        commit_count = (pull_request.get("commits") or {}).get("totalCount", 0)
        if commit_count != 1:
            logging.info(
                f"Skip PR #{number}: it holds {commit_count} commits. Check them"
                f" by hand before you add them to {BLAME_IGNORE_REVS_PATH}."
            )
            return None
        merge_commit = pull_request.get("mergeCommit") or {}
        if not merge_commit.get("oid"):
            logging.info(f"Skip PR #{number}: GitHub reports no merge commit.")
            return None
        associated = {
            node.get("number")
            for node in (merge_commit.get("associatedPullRequests") or {}).get(
                "nodes", ()
            )
            if node
        }
        if number not in associated:
            logging.info(
                f"Skip PR #{number}: its merge commit {merge_commit['oid']} belongs"
                " to another pull request, so the merge added no commit."
            )
            return None
        # A merge commit keeps the commit of the branch in the history, and
        # changes no line of its own. A rebase or a squash merge creates the
        # commit that reaches the branch, which GitHub reports as the merge
        # commit.
        if (merge_commit.get("parents") or {}).get("totalCount", 1) > 1:
            sha = pull_request["headRefOid"]
        else:
            sha = merge_commit["oid"]
        return cls(
            sha=sha.lower(),
            merged_at=pull_request["mergedAt"],
            title=pull_request["title"],
            number=number,
        )

    @property
    def entry(self) -> str:
        """The lines of the entry: a comment naming the pull request, then the SHA."""
        return f"# {self.merged_at[:10]} {self.title} (#{self.number})\n{self.sha}"


def merged_formatter_commits(
    repo: str, branches: Iterable[str] = FORMATTER_BRANCHES
) -> tuple[FormatterCommit, ...]:
    """Read the commit of each merged formatter pull request of *repo*.

    :param repo: The repository, in `owner/name` form.
    :param branches: The head branches of the formatter pull requests.
    :return: One commit per pull request {meth}`FormatterCommit.from_pull_request`
        keeps, in merge order.
    :raises GhCommandError: When a `gh` call fails.
    :raises GhOutputError: When `gh` answers something other than JSON.
    """
    owner, name = repo.split("/", 1)
    commits = []
    for branch in branches:
        for pull_request in iter_graphql_nodes(
            MERGED_PULL_REQUESTS_QUERY,
            ("repository", "pullRequests"),
            {"owner": owner, "name": name, "branch": branch},
        ):
            commit = FormatterCommit.from_pull_request(pull_request)
            if commit is not None:
                commits.append(commit)
    return tuple(sorted(commits, key=lambda commit: (commit.merged_at, commit.number)))


def unlisted_commits(
    content: str, commits: Iterable[FormatterCommit]
) -> tuple[FormatterCommit, ...]:
    """Keep the commits whose SHA *content* does not mention.

    A SHA in a comment counts, so an entry commented out stays out.

    :param content: The text of the file.
    :param commits: The candidates, in the order to append them.
    """
    mentioned = mentioned_shas(content)
    return tuple(commit for commit in commits if commit.sha not in mentioned)


def append_entries(content: str, commits: Sequence[FormatterCommit]) -> str:
    """Append one entry per commit to *content*, each after a blank line.

    :param content: The text of the file, kept as it is.
    :param commits: The commits to append, in order.
    :return: The new text of the file, with one final newline.
    """
    blocks = [content.rstrip("\n")] if content.strip() else []
    blocks.extend(commit.entry for commit in commits)
    return "\n\n".join(blocks) + "\n"
