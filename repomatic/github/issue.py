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

"""GitHub issue lifecycle management.

Lists, creates, updates, closes and reopens the issues CI jobs maintain, used
by {mod}`repomatic.broken_links`, the setup guide and the `squashed-release`
command. The writes that issues share with pull requests (labels, locks) live
in {mod}`~repomatic.github.threads`.

The life-cycle of issues created in CI jobs is managed here by hand because the
`create-issue-from-file` action blindly creates issues ad-nauseam.

See:
- https://github.com/peter-evans/create-issue-from-file/issues/298
- https://github.com/lycheeverse/lychee-action/issues/74#issuecomment-1587089689
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from operator import itemgetter
from typing import NamedTuple

from ..metadata.core import Metadata
from .gh import gh_json, parse_create_output, run_gh_command
from .pr_body import fit_github_body, generate_pr_metadata_block, temp_body_file
from .threads import add_labels, repo_args, run_unlocking

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Generator, Sequence
    from pathlib import Path
    from typing import Any


ISSUE_LIST_LIMIT = 100
"""Issues {func}`list_issues` reads at most.

`gh issue list` stops at 30 unless told otherwise. A title search matches a
handful of issues, since a recurring condition reopens its one issue instead of
filing a new one, so this bound is never reached in practice. It also bounds the
open issues listed beside the search, newest first.
"""

NO_ISSUES_COMMENT = "No more issues."
"""Comment {func}`manage_issue_lifecycle` leaves on an issue it closes as resolved."""


class Triage(NamedTuple):
    """What {func}`triage_issues` decided for the issues sharing one title."""

    keep: int | None
    """The issue to update, or `None` when no issue is needed or none exists."""

    keep_state: str | None
    """The state of the kept issue, `OPEN` or `CLOSED`."""

    close: set[int]
    """The open issues to close as duplicates or as resolved."""


def list_issues(title: str, *, repository: str | None = None) -> list[dict[str, Any]]:
    """List the issues, open and closed, whose title is *title*.

    ```{note}

    No `--author` filter is applied. When `REPOMATIC_PAT`
    is configured, `gh` authenticates as the token owner (not
    `github-actions[bot]`), so issues may be authored by either identity.
    Filtering by author would miss issues created under the other identity,
    breaking deduplication.
    ```

    ```{note}

    A title search reads GitHub's search index, which can leave an issue out
    for good. That issue never reaches {func}`triage_issues`, so it stays open
    beside the one the job updates. The open issues are also listed without a
    search, and the two listings merge.
    ```

    :param title: The exact title the issues carry.
    :param repository: Repository in `owner/name` form, or `None` to let `gh`
        resolve it.
    :return: List of issue dicts with `number`, `title`, `createdAt`,
        and `state`.
    """
    args = [
        "issue",
        "list",
        *repo_args(repository),
        "--limit",
        str(ISSUE_LIST_LIMIT),
        "--json",
        "number,title,createdAt,state",
    ]
    matches: dict[int, dict[str, Any]] = {}
    for listing in (
        [*args, "--state", "all", "--search", f"{title} in:title"],
        [*args, "--state", "open"],
    ):
        for issue in gh_json(listing) or []:
            # Neither listing matches the title exactly: `--search` is
            # full-text, and the open listing names every open issue.
            if issue["title"] == title:
                matches[issue["number"]] = issue
    return list(matches.values())


def close_issue(number: int, comment: str, *, repository: str | None = None) -> None:
    """Close an issue with a comment.

    :param number: The issue number to close.
    :param comment: The comment to add when closing.
    :param repository: Repository in `owner/name` form, or `None` to let `gh`
        resolve it.
    """
    run_unlocking(
        ["issue", "close", str(number), "--comment", comment],
        number,
        repository=repository,
    )
    logging.info(f"Closed issue #{number}")


def reopen_issue(
    number: int, comment: str = "", *, repository: str | None = None
) -> None:
    """Reopen a previously closed issue.

    A closed issue old enough to reopen is old enough to have been autolocked,
    so the write goes through {func}`~repomatic.github.threads.run_unlocking`.

    :param number: The issue number to reopen.
    :param comment: Optional comment to add when reopening.
    :param repository: Repository in `owner/name` form, or `None` to let `gh`
        resolve it.
    """
    args = ["issue", "reopen", str(number)]
    if comment:
        args.extend(["--comment", comment])
    run_unlocking(args, number, repository=repository)
    logging.info(f"Reopened issue #{number}")


def create_issue(
    body_file: Path,
    labels: Sequence[str],
    title: str,
    *,
    repository: str | None = None,
    assignees: Sequence[str] = (),
) -> int:
    """Create a new issue, then label and assign it.

    `gh issue create` fails whole when one of its labels does not exist, which
    is the case on a new repository until its labels first sync. It also fails
    on an assignee GitHub refuses, like `github-actions[bot]`. So the issue is
    created bare, and {func}`~repomatic.github.threads.add_labels` adds the
    labels and the assignees in two later calls: a refusal then costs only
    that call, with a warning, and never the issue.

    :param body_file: Path to the file containing the issue body, already
        trimmed to GitHub's size limit (see
        {func}`~repomatic.github.pr_body.fit_github_body`).
    :param labels: Labels to apply.
    :param title: Issue title.
    :param repository: Repository in `owner/name` form, or `None` to let `gh`
        resolve it.
    :param assignees: Logins to assign the issue to.
    :return: The created issue number.
    :raises RuntimeError: When the output carries no parsable issue URL.
    """
    output = run_gh_command([
        "issue",
        "create",
        *repo_args(repository),
        "--title",
        title,
        "--body-file",
        str(body_file),
    ])
    issue_number, _url = parse_create_output(output, "issue")
    logging.info(f"Created issue #{issue_number}")
    add_labels(issue_number, labels, assignees=assignees, repository=repository)
    return issue_number


def update_issue(
    number: int, body_file: Path, *, repository: str | None = None
) -> None:
    """Update an existing issue body.

    :param number: The issue number to update.
    :param body_file: Path to the file containing the new issue body, already
        trimmed to GitHub's size limit (see
        {func}`~repomatic.github.pr_body.fit_github_body`).
    :param repository: Repository in `owner/name` form, or `None` to let `gh`
        resolve it.
    """
    run_gh_command([
        "issue",
        "edit",
        str(number),
        *repo_args(repository),
        "--body-file",
        str(body_file),
    ])
    logging.info(f"Updated issue #{number}")


def triage_issues(issues: Sequence[dict[str, Any]], needed: bool) -> Triage:
    """Triage the issues sharing one title, for deduplication.

    If *needed*, the most recent issue is kept (with its state) and every
    older open one is closed. If not, every open issue is closed. An issue
    already closed is never closed again.

    :param issues: Issue dicts from `gh issue list --json
        number,title,createdAt,state`, already filtered to one title (see
        {func}`list_issues`).
    :param needed: Whether an issue with this title should exist.
    :return: The issue to keep, its state, and the issues to close.
    """
    keep: int | None = None
    keep_state: str | None = None
    close: set[int] = set()

    for issue in sorted(issues, key=itemgetter("createdAt"), reverse=True):
        logging.debug(f"Processing {issue!r} ...")
        if needed and keep is None:
            logging.debug(f"{issue!r} is the most recent matching issue.")
            keep = issue["number"]
            keep_state = issue["state"]
        elif issue["state"] == "OPEN":
            logging.debug(f"{issue!r} is a duplicate to close.")
            close.add(issue["number"])
        else:
            logging.debug(f"{issue!r} is already closed, skip.")

    return Triage(keep, keep_state, close)


@contextmanager
def _fitted_body_file(body: str) -> Generator[Path, None, None]:
    """Write *body* to a temporary file, fitted to GitHub's size limit.

    The body is fitted before it ever touches disk, so no write path needs to
    rewrite the file in place.
    """
    fitted = fit_github_body(body)
    if fitted != body:
        logging.warning("Issue body exceeds GitHub's size limit, trimming.")
    with temp_body_file(fitted) as body_path:
        yield body_path


def manage_issue_lifecycle(
    has_issues: bool,
    body: str,
    labels: Sequence[str],
    title: str,
    no_issues_comment: str = NO_ISSUES_COMMENT,
    *,
    repository: str | None = None,
    assignees: Sequence[str] = (),
    update_on_close: bool = False,
) -> int | None:
    """Manage the full issue lifecycle: list, triage, close, create/update.

    This function handles:

    1. Listing all issues (open and closed) via `gh issue list`.
    2. Triaging matching issues (keep newest if needed, close duplicates).
    3. Closing duplicate open issues via `gh issue close`.
    4. Creating, updating, or reopening the main issue via `gh issue create`,
       `gh issue edit`, or `gh issue reopen`.

    When `has_issues` is `True` and the most recent matching issue is
    closed, it is reopened and updated rather than creating a duplicate. A
    conversation lock standing in the way of that reopen is cleared first, so a
    recurring issue survives the autolock workflow that closes over it; see
    {func}`~repomatic.github.threads.run_unlocking`.

    :param has_issues: Whether issues were found that warrant an open issue.
    :param body: The rendered markdown issue body. Written to a temporary file
        only when a create or update actually happens, since a run that just
        closes issues needs one only with *update_on_close*.
    :param labels: Labels to apply when creating a new issue.
    :param title: Issue title to match and create.
    :param no_issues_comment: Comment to add when closing issues because
        the condition no longer applies.
    :param repository: Repository in `owner/name` form, or `None` to let `gh`
        resolve it.
    :param assignees: Logins to assign a newly created issue to. An issue
        that already exists keeps its assignees.
    :param update_on_close: Write *body* into each issue that closes because
        the condition no longer applies, before it closes. The closed issue
        then shows the state that closed it: without the write, it keeps the
        state of the last run that held it open. The write comes first, so a
        failed close leaves an open issue that the next run closes. Off by
        default: a caller that only closes, like the `issue --close` command,
        has no body to write.
    :return: The number of the issue created, updated or reopened, or `None`
        when *has_issues* is false.
    """
    issues = list_issues(title, repository=repository)
    logging.info(f"Found {len(issues)} issues matching {title!r}")

    triage = triage_issues(issues, has_issues)

    # Generate workflow metadata block for issue comments.
    metadata_block = generate_pr_metadata_block(Metadata())

    # An issue that closes as resolved first takes the body of this run. An
    # issue that closes as a duplicate keeps its own.
    if update_on_close and triage.keep is None and triage.close:
        with _fitted_body_file(body) as body_path:
            for issue_number in sorted(triage.close):
                update_issue(issue_number, body_path, repository=repository)

    # Close duplicate/obsolete open issues.
    for issue_number in triage.close:
        if triage.keep:
            comment = f"Superseded by #{triage.keep}."
        else:
            comment = no_issues_comment
        close_issue(
            issue_number, f"{comment}\n\n{metadata_block}", repository=repository
        )

    if not has_issues:
        return None

    # Create, update, or reopen the issue.
    with _fitted_body_file(body) as body_path:
        if triage.keep:
            if triage.keep_state == "CLOSED":
                reopen_issue(
                    triage.keep,
                    comment=f"Condition recurred.\n\n{metadata_block}",
                    repository=repository,
                )
            update_issue(triage.keep, body_path, repository=repository)
            return triage.keep
        return create_issue(
            body_path,
            labels,
            title=title,
            repository=repository,
            assignees=assignees,
        )
