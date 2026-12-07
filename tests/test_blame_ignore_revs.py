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

"""Tests for keeping `.git-blame-ignore-revs` current."""

from __future__ import annotations

from importlib.resources import files
from typing import Any
from unittest.mock import patch

import pytest
from click_extra.testing import CliRunner

from repomatic.blame_ignore_revs import (
    BLAME_IGNORE_REVS_HEADER,
    BLAME_IGNORE_REVS_PATH,
    FORMATTER_BRANCHES,
    MERGED_PULL_REQUESTS_QUERY,
    FormatterCommit,
    append_entries,
    mentioned_shas,
    merged_formatter_commits,
    parse_entries,
    unlisted_commits,
)
from repomatic.cli.main import repomatic

APPLE = "a" * 40
BANANA = "b" * 40
CHERRY = "c" * 64

MERGED_AT = "2026-03-14T09:26:53Z"
"""Merge time of the pull requests the tests build, unless one sets its own."""

REPO = "orchard/fruit-basket"
"""Repository the CLI tests name with `--repo`."""


def _pull_request(
    number: int = 7,
    *,
    sha: str = APPLE,
    head: str = BANANA,
    commits: int = 1,
    parents: int = 1,
    associated: tuple[int, ...] | None = None,
    fork: bool = False,
    merged_at: str = MERGED_AT,
) -> dict[str, Any]:
    """One node of {data}`MERGED_PULL_REQUESTS_QUERY`, as GitHub answers it.

    The merge commit belongs to the pull request itself unless *associated*
    names other pull requests.
    """
    owners = (number,) if associated is None else associated
    return {
        "number": number,
        "title": f"Tidy crate {number}",
        "mergedAt": merged_at,
        "headRefOid": head,
        "isCrossRepository": fork,
        "commits": {"totalCount": commits},
        "mergeCommit": {
            "oid": sha,
            "parents": {"totalCount": parents},
            "associatedPullRequests": {
                "nodes": [{"number": owner} for owner in owners]
            },
        },
    }


def _commit(sha: str, number: int = 7) -> FormatterCommit:
    """A formatter commit merged at {data}`MERGED_AT`."""
    return FormatterCommit(
        sha=sha, merged_at=MERGED_AT, title=f"Tidy crate {number}", number=number
    )


# --- Reading the file ---


@pytest.mark.parametrize(
    ("content", "expected"),
    (
        pytest.param("", (), id="empty"),
        pytest.param("# Fruit crates\n\n   \n", (), id="comments-and-blank-lines"),
        pytest.param(f"{APPLE}\n", ((1, APPLE),), id="bare-sha"),
        pytest.param(
            f"# Fruit crates\n\n  {APPLE}  # Tidy the apples\n",
            ((3, APPLE),),
            id="trailing-comment",
        ),
        pytest.param(f"{APPLE}\r\n{BANANA}\r\n", ((1, APPLE), (2, BANANA)), id="crlf"),
    ),
)
def test_parse_entries(content: str, expected: tuple[tuple[int, str], ...]):
    """The parser cuts each comment and the whitespace around an entry, as git does."""
    assert tuple((entry.line, entry.text) for entry in parse_entries(content)) == (
        expected
    )


@pytest.mark.parametrize(
    ("text", "is_full_sha"),
    (
        pytest.param(APPLE, True, id="sha1"),
        pytest.param(CHERRY, True, id="sha256"),
        pytest.param(APPLE.upper(), True, id="upper-case"),
        pytest.param(APPLE[:12], False, id="abbreviated"),
        pytest.param("a" * 41, False, id="too-long"),
        pytest.param("main", False, id="branch-name"),
        pytest.param(f"{APPLE} {BANANA}", False, id="two-shas-on-a-line"),
    ),
)
def test_entry_is_full_sha(text: str, is_full_sha: bool):
    """Git reads a full SHA of either object format, and stops on anything else."""
    (entry,) = parse_entries(text)
    assert entry.is_full_sha is is_full_sha


def test_mentioned_shas_reads_comments_too():
    """A SHA counts wherever it stands, in any case, so a commented one stays out."""
    content = f"# Kept out: {APPLE.upper()}\n{BANANA}\n# {CHERRY}\n"
    assert mentioned_shas(content) == {APPLE, BANANA, CHERRY}


# --- Reading the merged pull requests ---


@pytest.mark.parametrize(
    ("pull_request", "sha"),
    (
        pytest.param(_pull_request(), APPLE, id="rebase-or-squash-merge"),
        pytest.param(_pull_request(parents=2), BANANA, id="merge-commit-keeps-head"),
        pytest.param(_pull_request(sha=APPLE.upper()), APPLE, id="lowercased"),
        pytest.param(_pull_request(fork=True), None, id="fork"),
        pytest.param(_pull_request(commits=2), None, id="commit-added-by-hand"),
        pytest.param(_pull_request(associated=(8,)), None, id="another-pr-merged-it"),
        pytest.param(
            {**_pull_request(), "mergeCommit": None}, None, id="no-merge-commit"
        ),
    ),
)
def test_from_pull_request(pull_request: dict[str, Any], sha: str | None):
    """Only the commit a formatter pull request made itself reaches the file."""
    commit = FormatterCommit.from_pull_request(pull_request)
    assert (commit.sha if commit else None) == sha


def test_entry_names_the_pull_request():
    """An entry is a comment with the merge date and the pull request, then the SHA."""
    assert _commit(APPLE).entry == f"# 2026-03-14 Tidy crate 7 (#7)\n{APPLE}"


def test_merged_formatter_commits_queries_each_branch_in_merge_order():
    """Every formatter branch is read, and the commits come back in merge order."""
    pages = {
        "format-json": [_pull_request(3, sha=BANANA, merged_at="2026-05-01T08:00:00Z")],
        "format-python": [
            _pull_request(2, sha=APPLE, merged_at="2026-04-01T08:00:00Z"),
            _pull_request(4, sha=CHERRY, commits=3),
        ],
    }
    queried = []

    def fake_nodes(query, connection_path, variables):
        assert query == MERGED_PULL_REQUESTS_QUERY
        assert connection_path == ("repository", "pullRequests")
        assert (variables["owner"], variables["name"]) == ("orchard", "fruit-basket")
        queried.append(variables["branch"])
        return iter(pages.get(variables["branch"], ()))

    with patch(
        "repomatic.blame_ignore_revs.iter_graphql_nodes", side_effect=fake_nodes
    ):
        commits = merged_formatter_commits(REPO)

    assert queried == list(FORMATTER_BRANCHES)
    assert [commit.number for commit in commits] == [2, 3]


def test_formatter_branches_cover_every_text_formatter():
    """Each bundled `format-*` template names a formatter branch, but `format-images`.

    A new formatter job would otherwise reach no entry of the file, and a renamed
    one would leave a branch that no pull request comes from.
    """
    formatters = {
        item.name.removesuffix(".md")
        for item in files("repomatic.templates").iterdir()
        if item.name.startswith("format-") and item.name.endswith(".md")
    }
    assert formatters - set(FORMATTER_BRANCHES) == {"format-images"}
    assert set(FORMATTER_BRANCHES) <= formatters


# --- Writing the file ---


def test_unlisted_commits_skips_a_sha_the_file_mentions():
    """A listed SHA and a SHA in a comment are both left out."""
    commits = (_commit(APPLE, 1), _commit(BANANA, 2), _commit(CHERRY, 3))
    content = f"{APPLE}\n# Kept out on purpose: {BANANA}\n"
    assert unlisted_commits(content, commits) == (commits[2],)


@pytest.mark.parametrize(
    "content",
    (
        pytest.param("", id="empty"),
        pytest.param(f"# Fruit crates\n{BANANA}", id="no-final-newline"),
        pytest.param(f"# Fruit crates\n{BANANA}\n\n\n", id="extra-blank-lines"),
    ),
)
def test_append_entries_adds_one_block_per_commit(content: str):
    """Each entry follows a blank line, and the file ends on one newline."""
    expected = f"# 2026-03-14 Tidy crate 7 (#7)\n{APPLE}\n"
    if content:
        expected = f"# Fruit crates\n{BANANA}\n\n{expected}"
    assert append_entries(content, (_commit(APPLE),)) == expected


# --- The sync-blame-ignore-revs command ---


def _sync(*args: str, commits: tuple[FormatterCommit, ...] = ()) -> Any:
    """Run the command against a stubbed API answer, and return the stub too."""
    with patch(
        "repomatic.cli.repo.merged_formatter_commits", return_value=commits
    ) as stub:
        result = CliRunner().invoke(
            repomatic, ["sync-blame-ignore-revs", "--repo", REPO, *args]
        )
    return result, stub


def test_sync_creates_the_file_with_its_header(tmp_path, monkeypatch):
    """A first run writes the header, then the commit of each formatter PR."""
    monkeypatch.chdir(tmp_path)

    result, stub = _sync(commits=(_commit(APPLE),))

    assert result.exit_code == 0, result.output
    stub.assert_called_once_with(REPO)
    assert (tmp_path / BLAME_IGNORE_REVS_PATH).read_text(encoding="UTF-8") == (
        f"{BLAME_IGNORE_REVS_HEADER}\n# 2026-03-14 Tidy crate 7 (#7)\n{APPLE}\n"
    )


def test_sync_appends_only_the_commits_the_file_lacks(tmp_path, monkeypatch):
    """The lines on disk stay as they are, and a listed SHA is not added again."""
    path = tmp_path / BLAME_IGNORE_REVS_PATH
    path.write_text(f"# Fruit crates\n{APPLE}\n", encoding="UTF-8")
    monkeypatch.chdir(tmp_path)

    result, _ = _sync(commits=(_commit(APPLE, 1), _commit(BANANA, 2)))

    assert result.exit_code == 0, result.output
    assert path.read_text(encoding="UTF-8") == (
        f"# Fruit crates\n{APPLE}\n\n# 2026-03-14 Tidy crate 2 (#2)\n{BANANA}\n"
    )


def test_sync_leaves_a_current_file_alone(tmp_path, monkeypatch):
    """A file that mentions every commit is not written."""
    path = tmp_path / BLAME_IGNORE_REVS_PATH
    content = f"# Kept out: {APPLE}\n"
    path.write_text(content, encoding="UTF-8")
    monkeypatch.chdir(tmp_path)

    result, _ = _sync(commits=(_commit(APPLE),))

    assert result.exit_code == 0, result.output
    assert path.read_text(encoding="UTF-8") == content


def test_sync_skip_if_missing_reads_nothing(tmp_path, monkeypatch):
    """Without the file, `--skip-if-missing` exits before it calls the API."""
    monkeypatch.chdir(tmp_path)

    result, stub = _sync("--skip-if-missing")

    assert result.exit_code == 0, result.output
    stub.assert_not_called()
    assert not (tmp_path / BLAME_IGNORE_REVS_PATH).exists()


def test_sync_exits_when_the_flag_is_off(tmp_path, monkeypatch):
    """`blame-ignore-revs.sync = false` ends the command before it calls the API."""
    (tmp_path / "pyproject.toml").write_text(
        "[tool.repomatic]\nblame-ignore-revs.sync = false\n", encoding="UTF-8"
    )
    monkeypatch.chdir(tmp_path)

    result, stub = _sync()

    assert result.exit_code == 0, result.output
    stub.assert_not_called()
    assert not (tmp_path / BLAME_IGNORE_REVS_PATH).exists()


def test_sync_reports_an_api_failure(tmp_path, monkeypatch):
    """A failed API call ends the command with an error, and writes nothing."""
    monkeypatch.chdir(tmp_path)

    with patch(
        "repomatic.cli.repo.merged_formatter_commits",
        side_effect=RuntimeError("HTTP 502"),
    ):
        result = CliRunner().invoke(
            repomatic, ["sync-blame-ignore-revs", "--repo", REPO]
        )

    assert result.exit_code == 1
    assert "Cannot read the merged pull requests of orchard/fruit-basket" in (
        result.output
    )
    assert not (tmp_path / BLAME_IGNORE_REVS_PATH).exists()
