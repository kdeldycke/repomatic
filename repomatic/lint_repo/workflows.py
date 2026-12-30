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

"""Checks of the repository's workflow files.

The permissions, the tokens the checkouts store, the `paths:` filters of the
triggers, the runner images, the Python test matrix and the pull requests its
values follow, the release-only gates, the metadata keys a workflow asks for,
and the repository-local PR templates. The thin callers of the upstream reusable
workflows get four checks of their own: the pinned version, the triggers and the
secrets they pass, and the manual trigger every other workflow carries.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import NamedTuple

from ..checks import CheckResult
from ..components import ALL_WORKFLOW_FILES
from ..frontmatter import split_frontmatter
from ..github.gh import gh_json
from ..github.urls import parse_github_repo, repo_name
from ..github.workflow_files import (
    iter_jobs,
    jobs_of,
    literal_runners,
    path_filter_match,
    path_filters,
    steps_of,
    workflow_triggers,
)
from ..github.workflow_sync import canonical_workflow, extract_trigger_info
from ..matrix.axes import KNOWN_RUNNERS, UNSTABLE_PYTHON_VERSIONS
from ..matrix.model import PYTHON_VERSION_AXIS
from ..metadata.core import METADATA_SUBCOMMAND, unknown_metadata_keys
from ..metadata.output import Dialect
from ..pypi import get_source_url
from ..templating import footer_opted_out
from ..upstream import DEFAULT_REPO

TYPE_CHECKING = False
if TYPE_CHECKING:
    import pathlib
    from collections.abc import Mapping
    from typing import Any, Final

    from ..config import Config, TestMatrixConfig
    from ..metadata.core import Metadata
    from .context import LintContext


DEPENDENCY_AXIS_SUFFIX = "-version"
"""The end of a test matrix axis that selects the version of one dependency.

The `apricot-version` axis selects a version of the `apricot` package, so the
part before the suffix names the package that a pull request ref of the axis
belongs to.
"""

OWN_PUSH_RE: Final = re.compile(
    r"\bgit\b[^\n|;&]*\spush\b|\brepomatic\b.*\sgit-tag\b", re.DOTALL
)
"""A `run:` that pushes with the token its checkout stored.

Either a `git push` of its own, or `repomatic git-tag`.
"""

PR_TEMPLATE_DIR = Path(".github/pr-templates")
"""Canonical home for a repository's own `pr-sync --template-file` templates.

`.github/` already namespaces by subdirectory (`ISSUE_TEMPLATE/`, `workflows/`,
`actions/`), and a dedicated one leaves each template's basename free to carry
the operation name, so it can match its job ID and PR branch. Templates sitting
flat in `.github/` need a `pr-` prefix purely to disambiguate, which breaks that
identity and puts them next to GitHub's own `pull_request_template.md`, an
unrelated human-facing file.
"""

PULL_REQUEST_PUSH_RE: Final = re.compile(
    r"\brepomatic\b.*\s(?:pr-sync|--pr-sync|bump-version)\b", re.DOTALL
)
"""A `run:` that pushes a pull request branch.

Through `pr-sync`, `sync-deps --pr-sync` or `bump-version`. Each of them pushes
with `GH_TOKEN`: see {func}`~repomatic.git_ops.push_credentials`.
"""

PULL_REQUEST_REF_RE: Final = re.compile(
    r"(?:refs/)?pull/(?P<number>[1-9][0-9]*)/(?:head|merge)"
)
"""A git ref that GitHub serves for a pull request: its head, or its test merge.

As a test matrix value, it makes a cell install the pull request of a
dependency, to see what the pull request breaks before it reaches a release.
The `refs/` prefix is optional.
"""

PYTHON_CLASSIFIER_PREFIX = "Programming Language :: Python :: "
"""Prefix of the classifiers naming a supported interpreter version.

Only the dotted ones carry a version: the bare `3` and `3 :: Only` state the
major series, and `Implementation :: CPython` the interpreter.
"""

TEMPLATE_FILE_ARG_RE = re.compile(r"--template-file[=\s]+(?P<path>\S+)")
"""A `repomatic pr-sync --template-file` argument inside a workflow `run:` block.

Matched against the raw YAML text rather than the parsed document: the argument
sits inside a folded scalar, so the surrounding `run:` value is one opaque
string whichever way the file is parsed.
"""

UPSTREAM_WORKFLOW_RE: Final = re.compile(
    rf"^{re.escape(DEFAULT_REPO)}/\.github/workflows/(?P<workflow>[^@]+)@(?P<ref>.+)$"
)
"""A job-level `uses:` calling an upstream reusable workflow, with its ref.

The same references {func}`~repomatic.github.workflow_sync.canonical_workflow`
reads to tell a thin caller apart.
"""

WORKFLOW_TOKENS: Final = frozenset({
    "${{github.token}}",
    "${{secrets.GITHUB_TOKEN}}",
})
"""The expressions that name the token of the job, each without its spaces.

A checkout given no `token:` stores that one.
"""

FLOATING_UPSTREAM_REF = "main"
"""The upstream branch a thin caller must not track instead of a release."""

CHECKOUT_ACTION = "actions/checkout@"
"""The start of a `uses:` that checks out a repository, whatever its pinned ref."""


def _checks_out_without_contents(
    data: Mapping[str, Any], job: Mapping[str, Any]
) -> bool:
    """Whether *job* checks out its repository with a token holding no `contents`.

    A job-level `permissions:` replaces the top-level one, and a mapping
    without `contents` is the case to flag. An absent key at both levels takes
    the repository default, and `read-all` or `write-all` grant `contents`.
    A checkout given its own `token` does not use the token of the job. One of
    another `repository` gains nothing from a `contents` scope, which covers
    only the repository the workflow runs in.
    """
    scopes = job.get("permissions", data.get("permissions"))
    if not isinstance(scopes, dict) or "contents" in scopes:
        return False
    for step in steps_of(job):
        options = step.get("with")
        keys = set(options) if isinstance(options, dict) else set()
        if str(step.get("uses", "")).startswith(CHECKOUT_ACTION) and not (
            keys & {"token", "repository"}
        ):
            return True
    return False


def check_workflow_permissions(ctx: LintContext) -> list[CheckResult]:
    """Check workflow `permissions` declarations for least privilege.

    Three failure modes are flagged:

    1. A workflow that defines its own `steps:` should carry a top-level
       `permissions` key (`permissions: {}` for least privilege) so its
       jobs default to no scopes rather than the repository default.
    2. A job that calls a reusable workflow (a job-level `uses:`) hands its
       own permissions *down*, and the reusable workflow's jobs are capped by
       them: they cannot escalate beyond what the caller grants. A
       reusable-call job with no `permissions:` block of its own hands down
       the repository default token, which is read-only on a new repository,
       or no scope at all under a top-level `permissions: {}`. GitHub then
       aborts the run at startup the moment a nested job requests a scope the
       caller never granted. Such a job must name the union of the scopes its
       reusable workflow needs (mirror the reusable workflow's own top-level
       `{}` plus per-job grants).
    3. A job that checks out its repository with a token holding no
       `contents` scope. Any token reads a public repository, so the checkout
       works until the repository goes private, and then fails with
       `Repository not found`.
    """
    if not ctx.workflows:
        return [
            CheckResult(None, "Workflow permissions check: skipped (no workflows).")
        ]

    results: list[CheckResult] = []
    for wf_path, data in ctx.workflows.items():
        has_custom_steps = any("steps" in job for _name, job in jobs_of(data))
        # Reusable-workflow-calling jobs (a job-level `uses:`) that declare no
        # `permissions:` of their own, so they hand down whatever token the
        # workflow level gives them.
        starved_calls = sorted(
            name
            for name, job in jobs_of(data)
            if job.get("uses") and "permissions" not in job
        )
        starved_checkouts = sorted(
            name
            for name, job in jobs_of(data)
            if _checks_out_without_contents(data, job)
        )

        # Only workflows subject to one of the checks are reported on. A
        # starved checkout is a step, so `has_custom_steps` covers it.
        if not has_custom_steps and not starved_calls:
            continue

        failures: list[str] = []
        if has_custom_steps and "permissions" not in data:
            failures.append(
                f"Workflow {wf_path.name} defines custom job steps but has no"
                f" top-level `permissions` key. Add `permissions: {{}}` for"
                f" least-privilege security."
            )
        if starved_calls:
            joined = ", ".join(f"`{name}`" for name in starved_calls)
            failures.append(
                f"Workflow {wf_path.name}: {joined} call a reusable workflow"
                f" without their own `permissions:` block. They hand down the"
                f" repository default token, read-only on a new repository, or"
                f" no scope under a top-level `permissions: {{}}`, and GitHub"
                f" rejects the run at startup once a nested job requests a scope"
                f" that token lacks. Grant each job the union of the scopes its"
                f" reusable workflow needs."
            )
        if starved_checkouts:
            joined = ", ".join(f"`{name}`" for name in starved_checkouts)
            failures.append(
                f"Workflow {wf_path.name}: {joined} check out the repository with"
                f" no `contents` scope, which a private repository refuses with"
                f" `Repository not found`. Add `contents: read` to the"
                f" `permissions:` of each job."
            )

        if failures:
            results.extend(CheckResult(False, msg) for msg in failures)
        else:
            results.append(
                CheckResult(True, f"Workflow {wf_path.name}: permissions declared.")
            )

    if not results:
        results.append(
            CheckResult(
                None,
                "Workflow permissions check: no custom-step workflows found.",
            )
        )
    return results


def _stores_own_token(step: Mapping[str, Any]) -> bool:
    """Whether *step* is a checkout that stores a token other than the job's.

    A checkout of another `repository`, or one with `submodules`, can need its
    token for the fetch, so it does not count.
    """
    options = step.get("with")
    if not str(step.get("uses", "")).startswith(CHECKOUT_ACTION) or not isinstance(
        options, dict
    ):
        return False
    token = "".join(str(options.get("token", "")).split())
    return (
        token not in {"", *WORKFLOW_TOKENS}
        and str(options.get("persist-credentials", True)).lower() != "false"
        and not options.keys() & {"repository", "submodules"}
    )


def check_checkout_token(ctx: LintContext) -> list[CheckResult]:
    """Check that no checkout stores a token for a push that does not use it.

    `actions/checkout` stores the `token:` it gets, and every later step of the
    job can read it. The commands that {data}`PULL_REQUEST_PUSH_RE` matches push
    with `GH_TOKEN` instead, so a job with no other push needs no `token:`. A
    job that also pushes on its own, which {data}`OWN_PUSH_RE` matches, is left
    alone.
    """
    checked = 0
    stored: list[str] = []
    for path, job_id, job in iter_jobs(ctx.workflows):
        scripts = [str(step.get("run", "")) for step in steps_of(job)]
        if not any(PULL_REQUEST_PUSH_RE.search(script) for script in scripts):
            continue
        if any(OWN_PUSH_RE.search(script) for script in scripts):
            continue
        checked += 1
        if any(_stores_own_token(step) for step in steps_of(job)):
            stored.append(f"{path.name}:{job_id}")

    if not checked:
        return [
            CheckResult(
                None, "Checkout token check: skipped (no job to check for a token)."
            )
        ]
    if not stored:
        return [
            CheckResult(
                True, "No job that pushes with GH_TOKEN stores a token in its checkout."
            )
        ]
    return [
        CheckResult(
            False,
            f"{where}: the checkout stores its `token:`, which every step of the job"
            " can read. The job pushes its pull request branch with `GH_TOKEN`, so"
            " drop the `token:`.",
        )
        for where in stored
    ]


class UpstreamLane(NamedTuple):
    """One job of a thin caller, calling an upstream reusable workflow."""

    # Spelled in full: Sphinx renders the signature of a named tuple from
    # its generated `__new__`, which reads no import of this module.
    path: pathlib.Path
    """The caller's workflow file."""

    job_id: str
    """The calling job."""

    job: dict[str, Any]
    """The calling job's mapping."""

    workflow: str
    """The upstream workflow the job calls, like `lint.yaml`."""

    ref: str
    """The upstream ref the job pins, after the `@`."""

    @property
    def where(self) -> str:
        """The `file:job` location the messages name."""
        return f"{self.path.name}:{self.job_id}"


def _upstream_lanes(workflows: Mapping[Path, Mapping[str, Any]]) -> list[UpstreamLane]:
    """Every job across *workflows* that calls an upstream reusable workflow."""
    lanes = []
    for path, job_id, job in iter_jobs(workflows):
        match = UPSTREAM_WORKFLOW_RE.match(str(job.get("uses", "")))
        if match:
            lanes.append(
                UpstreamLane(path, job_id, job, match["workflow"], match["ref"])
            )
    return lanes


def check_workflow_dispatch(ctx: LintContext) -> list[CheckResult]:
    """Check that each standalone workflow can be started by hand.

    A `workflow_dispatch` trigger lets a maintainer rerun a workflow without a
    push. Two kinds of workflow are left out. A thin caller follows the
    triggers of the workflow it calls, which {func}`check_thin_caller_triggers`
    checks instead: some upstream workflows, like `cancel-runs.yaml`, have no
    manual trigger on purpose. A reusable workflow, which declares
    `workflow_call`, starts the way its callers decide.
    """
    results: list[CheckResult] = []
    for path, data in ctx.workflows.items():
        triggers = workflow_triggers(data)
        if "workflow_call" in triggers or canonical_workflow(data) is not None:
            continue
        if "workflow_dispatch" in triggers:
            results.append(
                CheckResult(True, f"{path.name}: has workflow_dispatch trigger.")
            )
        else:
            results.append(
                CheckResult(False, f"{path.name}: missing workflow_dispatch trigger.")
            )
    if not results:
        results.append(
            CheckResult(
                None, "Workflow dispatch check: skipped (no standalone workflow)."
            )
        )
    return results


def _path_filter_fix(path: Path, config: Config) -> str:
    """Tell how to correct the `paths:` filter of the workflow at *path*.

    `repomatic init` rewrites the filter of a workflow it syncs, so an edit to
    the file itself is lost on the next sync, and the fix goes through
    {class}`~repomatic.config.WorkflowConfig` instead.
    """
    if config.workflow.sync and path.name in ALL_WORKFLOW_FILES:
        return (
            "`repomatic init` writes this filter: replace it with `[tool.repomatic]"
            " workflow.paths`, drop an entry with `workflow.ignore-paths`, or add"
            " one with `workflow.extend-paths`."
        )
    return "Correct the filter in the workflow file."


def check_path_filter_matches(ctx: LintContext) -> list[CheckResult]:
    """Flag a `paths:` filter that no tracked file but the workflow itself matches.

    GitHub starts a workflow on a push or a pull request only when a changed
    file matches the `paths:` filter of the trigger. A synced filter lists the
    workflow file itself, so a filter whose other entries all miss still
    starts the workflow, but only when that one file changes: a change to the
    code never starts it. GitHub matches case-sensitively, so a `tests/**`
    entry misses a `Tests/` folder, and a tests workflow left with that entry
    and its own file never tests a change. A filter whose entries all miss is
    caught the same way.

    A filter whose every entry names the workflow file itself means to start
    on that file alone, and passes. An entry that starts with `!` only removes
    files, so a filter with no other entry is left out.

    Fatal, like {func}`~repomatic.lint_repo.site.check_cloudflare_redirects`: the
    trigger is already dead for every change but one, and GitHub reports
    nothing, since no run starts to fail.
    """
    filters = [f for f in path_filters(ctx.workflows) if f.entries]
    if not filters:
        return [CheckResult(None, "Path filters: skipped (no paths: filter).")]
    tracked = ctx.tracked_paths
    if tracked is None:
        return [CheckResult(None, "Path filters: skipped (no git checkout).")]

    results: list[CheckResult] = []
    for path_filter in filters:
        path, event = path_filter.path, path_filter.event
        outside = path_filter.outside_entries()
        if path_filter.reaches_beyond_itself(tracked):
            results.append(
                CheckResult(
                    True,
                    f"{path.name}: the {event} paths: filter matches tracked files"
                    " besides the workflow.",
                )
            )
        elif not outside:
            results.append(
                CheckResult(
                    True,
                    f"{path.name}: the {event} paths: filter names only the"
                    " workflow file, so it starts the workflow on that file alone.",
                )
            )
        else:
            joined = ", ".join(f"`{entry}`" for entry in outside)
            results.append(
                CheckResult(
                    False,
                    f"{path.name}: no entry of the `paths:` filter of its `{event}`"
                    f" trigger matches a tracked file besides the workflow itself"
                    f" ({joined}), so a change to another file never starts the"
                    f" workflow. The match is case-sensitive, as on GitHub."
                    f" {_path_filter_fix(path, ctx.config)}",
                )
            )
    return results


def check_path_filter_case(ctx: LintContext) -> list[CheckResult]:
    """Warn about a `paths:` entry that misses a tracked path only by its case.

    GitHub matches each entry case-sensitively, so a `tests/**` entry misses a
    `Tests/` folder, and its trigger does not start on a change there. An
    entry that matches no tracked path in any case, like `citation.cff` in a
    repository with no citation file, is left alone: it starts the workflow
    once the repository adds the file, which is why a canonical filter
    carries it.

    Advisory: the filter can still start the workflow through its other
    entries, and {func}`check_path_filter_matches` fails the run when none can.
    """
    filters = path_filters(ctx.workflows)
    if not filters:
        return [CheckResult(None, "Path filter case: skipped (no paths: filter).")]
    tracked = ctx.tracked_paths
    if tracked is None:
        return [CheckResult(None, "Path filter case: skipped (no git checkout).")]

    # The tracked spelling of each dead entry, once per workflow: `push` and
    # `pull_request` usually carry the same filter.
    spellings: dict[tuple[Path, str], str] = {}
    for path_filter in filters:
        for entry in path_filter.dead_entries(tracked):
            key = (path_filter.path, entry)
            if key in spellings:
                continue
            spelling = path_filter_match(entry, tracked, ignore_case=True)
            if spelling is not None:
                spellings[key] = spelling

    if not spellings:
        return [
            CheckResult(
                True, "Path filter case: no entry misses a tracked path by its case."
            )
        ]
    return [
        CheckResult(
            False,
            f"{path.name}: the `paths:` entry `{entry}` matches no tracked file,"
            f" but it matches `{spelling}` once case is ignored. GitHub matches"
            f" case-sensitively. {_path_filter_fix(path, ctx.config)}",
        )
        for (path, entry), spelling in spellings.items()
    ]


def check_thin_caller_pins(ctx: LintContext) -> list[CheckResult]:
    """Check that each thin caller pins the upstream workflows to a release.

    A `@main` reference runs whatever the upstream default branch holds at the
    moment the job starts, so a change no release has tested reaches the
    repository unannounced. A tag, or a commit SHA carrying its tag as a
    comment, moves only through a reviewed pull request.
    """
    lanes = _upstream_lanes(ctx.workflows)
    if not lanes:
        return [CheckResult(None, "Thin caller pins: skipped (no thin caller).")]

    floating: dict[Path, list[str]] = {}
    for lane in lanes:
        refs = floating.setdefault(lane.path, [])
        if lane.ref == FLOATING_UPSTREAM_REF:
            refs.append(lane.job_id)

    results: list[CheckResult] = []
    for path, job_ids in floating.items():
        if job_ids:
            jobs = ", ".join(f"`{job_id}`" for job_id in job_ids)
            results.append(
                CheckResult(
                    False,
                    f"{path.name}: {jobs} use @{FLOATING_UPSTREAM_REF} instead of"
                    " a version tag.",
                )
            )
        else:
            results.append(CheckResult(True, f"{path.name}: version is pinned."))
    return results


def check_thin_caller_triggers(ctx: LintContext) -> list[CheckResult]:
    """Check that each thin caller carries the triggers of the workflow it calls.

    The caller must hold every trigger the upstream workflow declares besides
    `workflow_call`, and no other. An upstream workflow that declares none, like
    the call-only `_release-engine.yaml`, leaves the caller free to pick its
    own: the downstream `release.yaml` synthesizes `push` and
    `workflow_dispatch` for that reason.
    """
    results: list[CheckResult] = []
    for path, data in ctx.workflows.items():
        canonical = canonical_workflow(data)
        if canonical is None:
            continue
        try:
            expected = set(extract_trigger_info(canonical).non_call_triggers)
        except (FileNotFoundError, ValueError):
            results.append(
                CheckResult(
                    None,
                    f"{path.name}: calls {canonical}, which this repomatic"
                    " release does not bundle.",
                )
            )
            continue
        caller_triggers = set(workflow_triggers(data))
        missing = expected - caller_triggers
        extra = (caller_triggers - expected - {"workflow_call"}) if expected else set()
        problems: list[str] = []
        if missing:
            problems.append(f"missing: {', '.join(sorted(missing))}")
        if extra:
            problems.append(f"extra: {', '.join(sorted(extra))}")
        if problems:
            results.append(
                CheckResult(
                    False,
                    f"{path.name}: triggers diverge from canonical"
                    f" {canonical} ({'; '.join(problems)}).",
                )
            )
        else:
            results.append(CheckResult(True, f"{path.name}: triggers match canonical."))
    if not results:
        results.append(
            CheckResult(None, "Thin caller triggers: skipped (no thin caller).")
        )
    return results


def _canonical_lane(path: Path, data: Mapping[str, Any]) -> UpstreamLane | None:
    """The job of a thin caller that calls its canonical workflow.

    The canonical workflow is the one
    {func}`~repomatic.github.workflow_sync.canonical_workflow` names: the last
    upstream workflow the file calls, so its job is the last upstream lane of
    the file. For the downstream `release.yaml`, that is the engine lane, the
    only one of its two lanes that declares secrets.

    :return: The calling job, or `None` when the file is no thin caller.
    """
    lanes = _upstream_lanes({path: data})
    return lanes[-1] if lanes else None


def check_thin_caller_secrets(ctx: LintContext) -> list[CheckResult]:
    """Check that each thin caller passes every secret its canonical workflow declares.

    The secrets are read off the job that calls the canonical workflow, and
    that job alone: another job of the same file, like the build lane of the
    downstream `release.yaml`, cannot vouch for it. The job passes them as an
    explicit `secrets:` mapping, or forwards them all with `secrets: inherit`.
    """
    results: list[CheckResult] = []
    for path, data in ctx.workflows.items():
        lane = _canonical_lane(path, data)
        if lane is None:
            continue
        try:
            declared = set(extract_trigger_info(lane.workflow).call_secrets)
        except (FileNotFoundError, ValueError):
            results.append(
                CheckResult(
                    None,
                    f"{lane.where}: calls {lane.workflow}, which this repomatic"
                    " release does not bundle.",
                )
            )
            continue
        passed = lane.job.get("secrets")
        if not declared:
            results.append(
                CheckResult(
                    True, f"{lane.where}: no secrets required by {lane.workflow}."
                )
            )
        elif passed == "inherit":
            results.append(CheckResult(True, f"{lane.where}: secrets: inherit is set."))
        elif not isinstance(passed, dict):
            results.append(
                CheckResult(
                    False,
                    f"{lane.where}: no secrets passed but {lane.workflow} defines"
                    " secrets.",
                )
            )
        elif missing := declared - set(passed):
            results.append(
                CheckResult(
                    False,
                    f"{lane.where}: missing secrets for {lane.workflow}:"
                    f" {', '.join(sorted(missing))}.",
                )
            )
        else:
            results.append(
                CheckResult(
                    True, f"{lane.where}: all secrets passed to {lane.workflow}."
                )
            )
    if not results:
        results.append(
            CheckResult(None, "Thin caller secrets: skipped (no thin caller).")
        )
    return results


def check_test_matrix_excludes(ctx: LintContext) -> list[CheckResult]:
    """Flag `[tool.repomatic.test-matrix] exclude` entries that match no axis.

    An exclude naming a value absent from every matrix axis (like a renamed
    runner) can never match a combination, so `Matrix.prune()` drops it
    silently and its exclusion intent is lost. Reporting it as a warning makes
    the drift visible in CI instead of silently weakening the matrix.
    """
    metadata = ctx.md
    if not metadata.config.test_matrix.exclude:
        return [
            CheckResult(None, "Test matrix excludes check: skipped (none configured).")
        ]

    stale = metadata.stale_test_matrix_excludes
    if not stale:
        return [
            CheckResult(
                True, "Test matrix excludes check: all entries match a live axis."
            )
        ]

    results: list[CheckResult] = []
    for entry, bad in stale:
        msg = (
            f"Test matrix exclude {entry} references values absent from the "
            f"matrix axes ({bad}); it is silently dropped and never takes "
            "effect. Update it (for instance after an upstream runner rename) "
            "or remove it."
        )
        results.append(CheckResult(False, msg))
    return results


class PullRequestPin(NamedTuple):
    """A test matrix value that follows a pull request of a dependency."""

    axis: str
    """The matrix key that holds the value, like `apricot-version`."""

    ref: str
    """The value, like `refs/pull/42/head`."""

    number: int
    """The number of the pull request, read off {attr}`ref`."""


def pull_request_pins(test_matrix: TestMatrixConfig) -> list[PullRequestPin]:
    """Each distinct test matrix value that follows a pull request.

    :param test_matrix: The `[tool.repomatic.test-matrix]` table.
    :return: One pin per distinct axis and value, whichever directives name
        it, sorted.
    """
    return sorted({
        PullRequestPin(axis, value, int(match["number"]))
        for axis, value in test_matrix.axis_values()
        if (match := PULL_REQUEST_REF_RE.fullmatch(value))
    })


def axis_repository(axis: str) -> str | None:
    """The GitHub repository of the dependency that a test matrix axis selects.

    The axis name gives the package: `apricot-version` selects a version of
    `apricot`. The package gives the repository: the GitHub source URL that
    it declares on PyPI, per {func}`~repomatic.pypi.get_source_url`. So the
    lookup needs no configuration of its own.

    :param axis: A test matrix key, like `apricot-version`.
    :return: The `owner/name` slug, or `None` when the axis name does not end
        in {data}`DEPENDENCY_AXIS_SUFFIX`, or when the package declares no
        GitHub repository on PyPI.
    """
    package = axis.removesuffix(DEPENDENCY_AXIS_SUFFIX)
    if not package or package == axis:
        return None
    source = get_source_url(package)
    parsed = parse_github_repo(source) if source else None
    return "/".join(parsed) if parsed else None


def check_test_matrix_pull_requests(ctx: LintContext) -> list[CheckResult]:
    """Flag test matrix values that follow a merged or closed pull request.

    A value like `refs/pull/42/head` makes a cell test a pull request of a
    dependency before it merges. Once the pull request is merged or closed,
    the ref stays on its last commit, so the cell tests old code. A cell
    marked `unstable` also fails without failing the run, so no other report
    shows it.

    Each pin gets one result: a pass while its pull request is open, a
    warning once it is merged or closed, and a skip when the repository of
    the axis or the pull request cannot be read.
    """
    pins = pull_request_pins(ctx.config.test_matrix)
    if not pins:
        return [
            CheckResult(
                None,
                "Test matrix pull requests check: skipped"
                " (no value follows a pull request).",
            )
        ]
    return [_pull_request_pin_result(pin) for pin in pins]


def _pull_request_pin_result(pin: PullRequestPin) -> CheckResult:
    """Judge one pin by the state of its pull request."""
    value = f"`{pin.axis} = {pin.ref}`"
    slug = axis_repository(pin.axis)
    if slug is None:
        return CheckResult(
            None,
            f"Test matrix pull requests check: skipped for {value}"
            f" (no GitHub repository found for the `{pin.axis}` axis).",
        )
    url = f"https://github.com/{slug}/pull/{pin.number}"
    pull = gh_json(["api", f"repos/{slug}/pulls/{pin.number}"], soft=True)
    if not isinstance(pull, dict) or pull.get("state") not in {"open", "closed"}:
        return CheckResult(
            None,
            f"Test matrix pull requests check: skipped for {value}"
            f" (could not read {url}).",
        )
    if pull["state"] == "open":
        return CheckResult(
            True, f"Test matrix value {value} follows the open pull request {url}."
        )
    merged = str(pull.get("merged_at") or "")[:10]
    if not merged:
        closed = str(pull.get("closed_at") or "")[:10]
        return CheckResult(
            False,
            f"Test matrix value {value} follows {url}, closed without a merge"
            f" on {closed}. Drop the entries that name it.",
        )
    base = pull.get("base")
    branch = base.get("ref") if isinstance(base, dict) else None
    if not branch:
        return CheckResult(
            False,
            f"Test matrix value {value} follows {url}, merged on {merged}."
            " Drop the entries that name it.",
        )
    return CheckResult(
        False,
        f"Test matrix value {value} follows {url}, merged into `{branch}` on"
        f" {merged}. Point the entries that name it at `{branch}`, or drop them.",
    )


def _advertised_python_versions(metadata: Metadata) -> list[tuple[int, int]]:
    """`(major, minor)` pairs from the project's Python version classifiers.

    `3` and `3 :: Only` carry no minor version, and `Implementation :: CPython`
    is not a version at all, so only dotted numeric suffixes are kept.

    :param metadata: The repository metadata to read the classifiers from.
    :return: A sorted list of `(major, minor)` pairs, empty when none are set.
    """
    versions: set[tuple[int, int]] = set()
    for classifier in metadata.pyproject.classifiers if metadata.pyproject else []:
        suffix = classifier.removeprefix(PYTHON_CLASSIFIER_PREFIX)
        if suffix == classifier:
            continue
        major, _, minor = suffix.partition(".")
        if major.isdigit() and minor.isdigit():
            versions.add((int(major), int(minor)))
    return sorted(versions)


def _literal_python_axes(workflows: Mapping[Path, dict]) -> dict[str, list[str]]:
    """Test matrix `python-version` axes spelled out as a literal list.

    A matrix assembled at runtime, as repomatic's own
    `${{ fromJSON(...).test_matrix }}` is, reads back as an opaque string. Those
    are skipped: their axes come from {mod}`repomatic.matrix.axes` and are
    canonical by construction, so there is nothing left to reconcile.

    :param workflows: Parsed workflows, keyed by path.
    :return: A mapping of `<file>:<job>` to the versions that job names.
    """
    axes: dict[str, list[str]] = {}
    for path, job_id, job in iter_jobs(workflows):
        matrix = job.get("strategy", {}).get("matrix")
        if not isinstance(matrix, dict):
            continue
        versions = matrix.get(PYTHON_VERSION_AXIS)
        if isinstance(versions, list) and versions:
            axes[f"{path.name}:{job_id}"] = [str(v) for v in versions]
    return axes


def check_python_version_consistency(ctx: LintContext) -> list[CheckResult]:
    """Reconcile the Python versions a project requires, advertises and tests.

    The same fact is stated in up to three places, and nothing else holds them
    together: the `requires-python` lower bound, the
    `Programming Language :: Python :: X.Y` classifiers PyPI renders, and any
    test matrix naming its versions literally.

    Two failure modes are flagged:

    1. The lowest classifier disagrees with the `requires-python` floor. One of
       the two is then lying to resolvers about what installs.
    2. A literal test matrix does not reach both ends of the advertised range,
       or names a released version the classifiers never claim. Coverage of the
       *ends* is the invariant rather than of every version in between, so that
       a matrix testing the floor, the latest release and the development
       version stays conformant: skipping intermediate releases is a deliberate
       way to cut CI load, advertising an untested boundary is not.

    Versions in {data}`~repomatic.matrix.axes.UNSTABLE_PYTHON_VERSIONS` are
    exempt from the second rule, being tested precisely because they are not
    released yet and so cannot be advertised. Build flavors carrying a suffix
    (the free-threaded `3.14t`) count as their base version.
    """
    metadata = ctx.md
    advertised = _advertised_python_versions(metadata)
    if not advertised:
        return [
            CheckResult(
                None, "Python version consistency: skipped (no version classifiers)."
            )
        ]

    results: list[CheckResult] = []

    floor = min(advertised)
    declared = metadata.requires_python_floor
    if declared is None:
        results.append(
            CheckResult(
                None, "Python floor check: skipped (no requires-python lower bound)."
            )
        )
    else:
        floor_str = ".".join(map(str, floor))
        if declared != floor:
            results.append(
                CheckResult(
                    False,
                    f"requires-python floor is"
                    f" {'.'.join(map(str, declared))} but the lowest"
                    f" `Programming Language :: Python` classifier is"
                    f" {floor_str}. Resolvers read the first and humans read"
                    f" the second, so they have to agree.",
                )
            )
        else:
            results.append(
                CheckResult(
                    True,
                    f"Python floor check: requires-python and classifiers"
                    f" agree on {floor_str}.",
                )
            )

    axes = _literal_python_axes(ctx.workflows)
    if not axes:
        results.append(
            CheckResult(None, "Python test matrix: skipped (no literal axis found).")
        )
        return results

    advertised_labels = {".".join(map(str, v)) for v in advertised}
    boundaries = {
        ".".join(map(str, min(advertised))),
        ".".join(map(str, max(advertised))),
    }
    for location, versions in sorted(axes.items()):
        # A build flavor ("3.14t") exercises its base version's interpreter.
        tested = {v.rstrip("t") for v in versions}
        unadvertised = sorted(
            (tested - advertised_labels) - set(UNSTABLE_PYTHON_VERSIONS)
        )
        missing = sorted(boundaries - tested)
        if unadvertised:
            results.append(
                CheckResult(
                    False,
                    f"{location} tests Python {', '.join(unadvertised)}, which"
                    f" the classifiers do not advertise. Add the classifier, or"
                    f" drop the version from the matrix.",
                )
            )
        if missing:
            results.append(
                CheckResult(
                    False,
                    f"{location} never tests Python {', '.join(missing)}, at the"
                    f" edge of the advertised range. Testing between the ends is"
                    f" optional, reaching them is not.",
                )
            )
        if not unadvertised and not missing:
            results.append(
                CheckResult(True, f"{location}: matrix spans the advertised range.")
            )
    return results


def check_runner_images(ctx: LintContext) -> list[CheckResult]:
    """Flag runner images that move on their own, or that no axis knows about.

    Neither Dependabot nor `sync-workflow-pins` touches a `runs-on:` value:
    the first only rewrites `uses:` references, the second only the version
    literals of install and download commands. So only
    `sync-runner-images` moves a runner. It rewrites a literal `runs-on:` when
    GitHub retires the image or lists a newer version of it.

    Two failure modes are flagged:

    1. A `-latest` alias. GitHub repoints those to a new image on its own
       schedule, so the build changes underneath the repository with no commit
       to review, and a breakage arrives unattached to any change.
    2. An image outside the curated axes in {mod}`repomatic.matrix.axes`. Those
       carry measured guidance on speed and cost; an image picked outside them
       is one nobody has weighed, and is usually a leftover.

    An image outside the axes that `[tool.repomatic.sync-runner-images] ignore`
    names is reported, not flagged. The repository weighed it there, since that
    list also stops `sync-runner-images` from moving a job off the image.

    Values built from an expression (`${{ matrix.os }}`) name no image here and
    are left alone: the axis they draw from is checked at its definition.
    """
    declined = frozenset(ctx.config.sync_runner_images.ignore)
    seen = literal_runners(workflows=ctx.workflows)
    if not seen:
        # The two skips are worth telling apart: no workflows at all is a
        # different repository from one whose jobs all delegate.
        if not ctx.workflows:
            return [CheckResult(None, "Runner images check: skipped (no workflows).")]
        return [
            CheckResult(None, "Runner images check: skipped (none named literally).")
        ]

    results: list[CheckResult] = []
    for runner, locations in sorted(seen.items()):
        where = ", ".join(sorted(locations))
        if runner.endswith("-latest"):
            results.append(
                CheckResult(
                    False,
                    f"{where} run on `{runner}`, which GitHub repoints without"
                    f" a commit here. Pin the image instead.",
                )
            )
        elif runner not in KNOWN_RUNNERS and runner in declined:
            results.append(
                CheckResult(
                    None,
                    f"{where} run on `{runner}`, outside the test matrix axes,"
                    f" as `[tool.repomatic.sync-runner-images] ignore` records.",
                )
            )
        elif runner not in KNOWN_RUNNERS:
            known = ", ".join(f"`{r}`" for r in sorted(KNOWN_RUNNERS))
            results.append(
                CheckResult(
                    False,
                    f"{where} run on `{runner}`, which is not one of the images"
                    f" the test matrix axes are drawn from ({known}). It is one"
                    f" nobody has weighed for speed or cost.",
                )
            )
        else:
            results.append(CheckResult(True, f"{where}: runner `{runner}` is known."))
    return results


class ReleaseGate(NamedTuple):
    """A release-only step or job, and the project capability it needs.

    `metadata_key` names the {class}`~repomatic.metadata.core.Metadata` field that
    both decides whether the step runs and supplies what it consumes. `None`
    marks a step that needs nothing beyond being on a release commit.
    """

    name: str
    workflow: str
    metadata_key: str | None
    needs: str


RELEASE_ONLY_GATES: tuple[ReleaseGate, ...] = (
    ReleaseGate(
        "Pre-bake tag SHA",
        "_release-build.yaml",
        "cli_scripts",
        "a `[project.scripts]` entry, since click-extra's prebake finds the"
        " module to stamp through it",
    ),
    ReleaseGate(
        "📌 Tag release",
        "_release-engine.yaml",
        None,
        "nothing beyond the release commit",
    ),
    ReleaseGate(
        # Lives in the caller, not the engine, and reaches its capability gate
        # transitively: the build lane only sets `package_built` when
        # `build-package` ran, and that job is the one gated on
        # `is_python_project`. So there is no key of its own to check.
        "🐍 Publish to PyPI",
        "release.yaml",
        None,
        "a wheel from the build lane",
    ),
    ReleaseGate(
        "🐙 Create GitHub release draft",
        "_release-engine.yaml",
        None,
        "nothing beyond the release commit",
    ),
    ReleaseGate(
        "📖 Man pages",
        "_release-engine.yaml",
        "manpages_script",
        "a configured man-page script",
    ),
    ReleaseGate(
        "📎 Extra release assets",
        "_release-engine.yaml",
        "release_assets",
        "at least one configured extra asset",
    ),
    ReleaseGate(
        "🎉 Publish GitHub release",
        "_release-engine.yaml",
        None,
        "nothing beyond the release commit",
    ),
)
"""Every step and job that runs only on a release commit.

These are invisible on an ordinary push: each is gated behind a condition that
holds open only for the one commit that tags, publishes and releases. A project
can therefore build green for its entire life and meet them for the first time
on release day, where a failure costs a reverted release rather than a red push.

`VirusTotal scan` is deliberately absent: it gates on a repository secret rather
than a project capability, so there is nothing in the tree to check it against.
"""


def check_release_path(ctx: LintContext) -> list[CheckResult]:
    """Resolve the release path against this project, on an ordinary push.

    Two arms, because the two failure modes live in different repositories.

    The first runs in every Python package, downstream included. It resolves
    each entry of {data}`RELEASE_ONLY_GATES` against the local project and
    reports which release-only steps a release commit would actually run. That
    turns a surface nothing exercises until release day into a line of output
    on every push, so the answer is known long before it is expensive.

    The second runs only where the reusable workflows live, since a downstream
    repository holds a thin caller and not the steps themselves. It asserts each
    gate's `if:` really does test the metadata key its step depends on. That
    invariant is what a release-only step gets wrong: the condition looks
    complete because it correctly waits for a release, while saying nothing
    about the capability the step consumes. `Pre-bake tag SHA` shipped that way,
    gated on the version alone, and every project with no `[project.scripts]`
    built green until the release commit ran prebake against a module that was
    not there.
    """
    metadata = ctx.md
    if not metadata.is_python_project:
        return [
            CheckResult(None, "Release path check: skipped (not a Python project).")
        ]
    # A uv virtual project builds nothing to release, and `init` deploys it no
    # `release.yaml`, so no commit of it ever takes the release path.
    if not metadata.is_python_package:
        return [
            CheckResult(
                None,
                "Release path check: skipped (`[tool.uv] package = false`: the"
                " project builds no package to release).",
            )
        ]

    # Resolved through `dump`, not `getattr`: several of these keys are assembled
    # by the dump factories or come from `Config`, so they are not attributes at
    # all and `getattr` would quietly return None for every one of them. Going
    # through `dump` also reads them exactly as the workflow's `fromJSON` does.
    wanted = tuple({g.metadata_key for g in RELEASE_ONLY_GATES if g.metadata_key})
    resolved = json.loads(metadata.dump(Dialect.json, keys=wanted))

    results: list[CheckResult] = []

    for gate in RELEASE_ONLY_GATES:
        if gate.metadata_key is None:
            results.append(CheckResult(True, f"Release path: `{gate.name}` will run."))
            continue
        if gate.metadata_key not in resolved:
            results.append(
                CheckResult(
                    False,
                    f"`{gate.name}` is registered against metadata key"
                    f" `{gate.metadata_key}`, which no longer exists. The"
                    f" workflow gate reading it resolves to empty, so the step"
                    f" silently never runs.",
                )
            )
            continue
        value = resolved[gate.metadata_key]
        verb = "will run" if value else "will be skipped"
        results.append(
            CheckResult(
                True,
                f"Release path: `{gate.name}` {verb} (`{gate.metadata_key}`"
                f" is {'set' if value else 'empty'}; it needs {gate.needs}).",
            )
        )

    # Second arm. Absent the reusable workflows there is nothing to read, which is
    # the normal downstream case rather than a failure.
    engine = {
        path.name: data
        for path, data in ctx.workflows.items()
        if path.name in {gate.workflow for gate in RELEASE_ONLY_GATES}
    }
    if not engine:
        return results

    # One condition walk per workflow, however many gates read it.
    indexes: dict[str, tuple[list[tuple[str, str]], list[tuple[str, str]]]] = {}
    for gate in RELEASE_ONLY_GATES:
        if gate.metadata_key is None:
            continue
        data = engine.get(gate.workflow)
        if data is None:
            continue
        index = indexes.get(gate.workflow)
        if index is None:
            index = indexes[gate.workflow] = _collect_conditions(data)
        conditions = _conditions_for(index, gate.name)
        if not conditions:
            results.append(
                CheckResult(
                    False,
                    f"`{gate.name}` is registered as release-only but no step or"
                    f" job of that name carries an `if:` in {gate.workflow}."
                    f" Either the name drifted or the gate was dropped.",
                )
            )
        elif not any(gate.metadata_key in cond for cond in conditions):
            results.append(
                CheckResult(
                    False,
                    f"`{gate.name}` in {gate.workflow} needs {gate.needs}, but its"
                    f" `if:` never tests `{gate.metadata_key}`. It will fire on the"
                    f" release commit of a project that has none, which is the one"
                    f" run no ordinary push rehearses.",
                )
            )
        else:
            results.append(
                CheckResult(
                    True,
                    f"`{gate.name}` gates on `{gate.metadata_key}`.",
                )
            )

    return results


def _collect_conditions(
    workflow: dict,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Walk a workflow once, collecting every job's and step's `(name, if)`.

    The gate roster asks {func}`_conditions_for` about several names in the
    same document, so one walk feeds every question.

    :param workflow: Parsed workflow document.
    :return: `(job_pairs, step_pairs)`, each a `(name, condition)` list with
        the empty-condition entries kept so the name filter decides.
    """
    job_pairs: list[tuple[str, str]] = []
    step_pairs: list[tuple[str, str]] = []
    for _job_id, job in jobs_of(workflow):
        job_name = job.get("name", "")
        if isinstance(job_name, str):
            job_pairs.append((job_name, str(job.get("if", ""))))
        for step in steps_of(job):
            step_name = step.get("name")
            if isinstance(step_name, str):
                step_pairs.append((step_name, str(step.get("if", ""))))
    return job_pairs, step_pairs


def _conditions_for(
    index: tuple[list[tuple[str, str]], list[tuple[str, str]]],
    name: str,
) -> list[str]:
    """Collect the `if:` expressions attached to a named job or step.

    A job is matched on its `name:`, a step on its `name:` too, so the registry
    can address both by the label that shows up in the Actions UI. A job's own
    condition is returned alongside its steps', since either can be where the
    gate lives.

    :param index: A workflow's `(job_pairs, step_pairs)`, from
        {func}`_collect_conditions`.
    :param name: Job or step name; a job matches on its rendered prefix so a
        name carrying a `${{ }}` suffix still matches, a step on equality.
    :return: Every non-empty `if:` expression found, as strings.
    """
    job_pairs, step_pairs = index
    found = [cond for job_name, cond in job_pairs if job_name.startswith(name)]
    found.extend(cond for step_name, cond in step_pairs if step_name == name)
    return [cond for cond in found if cond]


def check_metadata_keys(ctx: LintContext) -> list[CheckResult]:
    """Check the metadata keys workflows request still exist.

    A downstream repository owns the job bodies of its header-only workflows:
    `repomatic init` syncs their `name`, `on` and `concurrency` blocks and the
    `uses:` pins, and never touches the steps below. So a key retired upstream
    keeps being asked for by a `run:` line nothing sweeps, and the
    `show-metadata` command answers a retired key with a `UsageError`. Since
    every other job in a test workflow reaches it through `needs:`, the whole
    run dies at the first job, on the next push, from a workflow file that
    looks freshly synced.

    That is not hypothetical: `coverage_cells` went away with the Codecov
    integration and took a downstream test workflow down with it. Failing here
    instead moves the report to lint time, where it names the file and the job.
    """
    if not ctx.workflows:
        return [CheckResult(None, "Metadata keys check: skipped (no workflows).")]

    package = repo_name(DEFAULT_REPO)
    command = f"{package} {METADATA_SUBCOMMAND}"
    results: list[CheckResult] = []
    for request in unknown_metadata_keys(ctx.workflows, package):
        where = f"{request.path.name}:{request.job_id}"
        if request.unknown:
            names = ", ".join(f"`{key}`" for key in request.unknown)
            results.append(
                CheckResult(
                    False,
                    f"{where} asks `{command}` for {names}, which no longer"
                    f" exists. The command rejects an unknown key outright, so"
                    f" this job fails on its next run, and every job gated on"
                    f" it through `needs:` with it. Run `{command} --list-keys`"
                    f" for the current set.",
                )
            )
        else:
            count = len(request.keys)
            plural = "" if count == 1 else "s"
            results.append(
                CheckResult(
                    True,
                    f"{where}: {count} requested metadata key{plural}"
                    f" exist{'s' if count == 1 else ''}.",
                )
            )

    if not results:
        return [CheckResult(None, f"Metadata keys check: no `{command}` calls.")]
    return results


def check_pr_templates(ctx: LintContext) -> list[CheckResult]:
    """Check a repository's own `pr-sync --template-file` templates.

    A repo with a custom PR-opening job ships the body as a file of its own
    rather than adding a template upstream. Three failure modes are flagged:

    1. The file sits outside {data}`PR_TEMPLATE_DIR`.
    2. A workflow references a path that does not exist, which the job only
       discovers when it runs and `pr-sync` rejects the missing file.
    3. The frontmatter lacks a `title`, or does not opt out of the attribution
       footer the way {func}`~repomatic.templating.footer_opted_out` reads
       it. An absent field, `'False'`, and every other value keep the footer,
       and the failure is silent: the rendered body carries it twice.

    A `docs` field is not required. It deep-links the hosted workflows
    reference, which documents upstream jobs only.
    """
    # Map each referenced path to the workflows naming it, so a misplaced
    # template is reported against the file someone has to edit. Keys stay
    # POSIX throughout: a workflow always spells the path with `/`, so the
    # glob below must too, or on Windows one template lands in `candidates`
    # twice and the backslash spelling loses its referencing workflow.
    referenced: dict[str, set[str]] = {}
    for wf, content in ctx.workflow_texts.items():
        for match in TEMPLATE_FILE_ARG_RE.finditer(content):
            arg_path = match["path"].strip("\"'")
            referenced.setdefault(arg_path, set()).add(wf.name)

    # Templates already in the canonical directory are checked even when no
    # workflow names them, so a body built by a script is covered too.
    candidates = set(referenced)
    if PR_TEMPLATE_DIR.is_dir():
        candidates.update(found.as_posix() for found in PR_TEMPLATE_DIR.glob("*.md"))

    if not candidates:
        return [
            CheckResult(None, "PR template check: no repository-local templates found.")
        ]

    results: list[CheckResult] = []
    for raw_path in sorted(candidates):
        path = Path(raw_path)
        callers = ", ".join(
            f"`{name}`" for name in sorted(referenced.get(raw_path, ()))
        )
        origin = f" (referenced by {callers})" if callers else ""
        failures: list[str] = []

        if path.parent != PR_TEMPLATE_DIR:
            failures.append(
                f"PR template `{raw_path}`{origin} lives outside"
                f" `{PR_TEMPLATE_DIR.as_posix()}/`. Move it there and drop any"
                f" `pr-` prefix from its name, so the basename can match its"
                f" job ID and PR branch."
            )

        if not path.is_file():
            failures.append(
                f"PR template `{raw_path}`{origin} does not exist. The job"
                f" fails when it runs."
            )
        else:
            meta, _body = split_frontmatter(path.read_text(encoding="UTF-8"))
            if not meta.get("title"):
                failures.append(
                    f"PR template `{raw_path}` has no `title` in its"
                    f" frontmatter, so the PR and its commit are left unnamed."
                )
            if "footer" not in meta:
                failures.append(
                    f"PR template `{raw_path}` declares no `footer` field, so"
                    f" it opts in to an attribution footer the metadata block"
                    f" already appends. Add `footer: false`."
                )
            elif not footer_opted_out(meta):
                failures.append(
                    f"PR template `{raw_path}` sets `footer:"
                    f" {meta['footer']!r}`, which keeps the attribution footer"
                    f" the metadata block already appends. Set `footer: false`."
                )

        if failures:
            results.extend(CheckResult(False, msg) for msg in failures)
        else:
            results.append(CheckResult(True, f"PR template `{raw_path}`: conforms."))

    return results
