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

"""Tests for CI job triage."""

from __future__ import annotations

import json
from functools import partial
from pathlib import Path
from textwrap import dedent
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from repomatic.cli.main import repomatic
from repomatic.github.ci_status import (
    FAILED_POLL_LIMIT,
    RATE_LIMIT_MAX_RETRY_SECONDS,
    RATE_LIMIT_RETRY_SECONDS,
    STABLE_GLYPH,
    TIP_RUN_GRACE_SECONDS,
    UNSTABLE_GLYPH,
    CIStatus,
    JobStatus,
    RunStatus,
    WatchState,
    latest_run,
    monitored_workflows,
    read_ci_status,
    watch_ci_status,
    workflow_files,
    write_failed_logs,
)
from repomatic.github.gh import GhCommandError, GhOutputError
from repomatic.github.outputs import AnnotationLevel
from tests.conftest import WORKFLOWS_DIR, load_workflow


def job(name: str, conclusion: str = "success", status: str = "completed"):
    """Shorthand for a settled job."""
    return JobStatus(name=name, status=status, conclusion=conclusion)


def run(
    *jobs: JobStatus,
    conclusion: str = "success",
    status: str = "completed",
    on_tip: bool = False,
):
    """Shorthand for a run carrying *jobs*."""
    return RunStatus(
        workflow="🔬 Tests",
        run_id=1,
        head_sha="abc1234def",
        status=status,
        conclusion=conclusion,
        jobs=jobs,
        on_tip=on_tip,
    )


UNEXPANDED_MATRIX_JOB = (
    "${{ matrix.state == 'stable' && '✅' || '⁉️' }} ${{ matrix.os }} /"
    " py${{ matrix.python-label || matrix.python-version }}"
)
"""The name of a matrix job GitHub never expanded: its `name:` expression."""


# -- Job classification -------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "required"),
    (
        ("✅ ubuntu-26.04 / py3.10", True),
        ("⁉️ ubuntu-26.04 / py3.15-dev", False),
        # The release engine prefixes the workflow, so the glyph is not the
        # first token of the name. Splitting on " / " would misfile both.
        ("release / ✅ ubuntu-26.04, abc1234 build", True),
        ("release / ⁉️ windows-11-arm, abc1234 build", False),
        # A non-matrix job carries no glyph and is required.
        ("Lint types", True),
        ("Sync pull request", True),
        # A matrix GitHub never expanded keeps its `name:` expression, which
        # spells both glyphs. Some of its cells are required, so it is.
        pytest.param(UNEXPANDED_MATRIX_JOB, True, id="unexpanded matrix"),
        pytest.param(
            f"release / {UNEXPANDED_MATRIX_JOB}",
            True,
            id="unexpanded matrix behind a caller",
        ),
    ),
)
def test_job_requirement_reads_the_glyph(name, required):
    """Classification keys off the glyph, never a positional field."""
    assert job(name).required is required


def test_a_job_name_template_reads_as_required():
    """Every job name that picks its glyph from the matrix is required unexpanded.

    GitHub shows the `name:` expression as written for a matrix it never
    expanded. Each of those templates holds both glyphs. One that held the
    unstable glyph alone would read as a probe, and hide the required cells
    that never ran.
    """
    templates = [
        (path.name, job_id, str(definition.get("name") or ""))
        for path in sorted(WORKFLOWS_DIR.glob("*.yaml"))
        for job_id, definition in load_workflow(path.name).get("jobs", {}).items()
    ]
    stability_templates = [
        (filename, job_id, name)
        for filename, job_id, name in templates
        if "${{" in name and (STABLE_GLYPH in name or UNSTABLE_GLYPH in name)
    ]
    # An empty population would make the loop below prove nothing.
    assert stability_templates
    for filename, job_id, name in stability_templates:
        assert job(name).required, (
            f"{filename}: an unexpanded {job_id!r} job reads as a probe. Its name"
            f" template must hold both stability glyphs: {name!r}"
        )


def test_a_matrix_never_expanded_is_required():
    """A run stopped before its matrix got its cells left required cells undone.

    One cancelled job stands for the whole matrix, and every other job passed.
    Reading that job as a probe makes the run green.
    """
    status = run(
        job("🧬 Project metadata"),
        job(UNEXPANDED_MATRIX_JOB, "cancelled"),
        conclusion="cancelled",
    )
    assert status.verdict == "cancelled (1 required job(s))"
    assert status.inconclusive is True


def test_a_matrix_never_expanded_is_named_in_the_findings():
    """The reader learns that no cell ran, not only that a job was cancelled."""
    status = run(
        job("🧬 Project metadata"),
        job(UNEXPANDED_MATRIX_JOB, "cancelled"),
        conclusion="cancelled",
    )
    assert status.unexpanded_jobs == (job(UNEXPANDED_MATRIX_JOB, "cancelled"),)
    assert any(
        level is AnnotationLevel.WARNING and "never evaluated" in message
        for level, message in status.findings()
    )
    assert run(job("✅ ubuntu-26.04 / py3.11")).unexpanded_jobs == ()


def test_a_skipped_matrix_never_expanded_is_a_notice():
    """A matrix its `if:` ruled out is named, without a warning to act on."""
    status = run(job("🧬 Project metadata"), job(UNEXPANDED_MATRIX_JOB, "skipped"))
    assert [level for level, _ in status.findings()] == [AnnotationLevel.NOTICE]
    assert status.verdict == "green"


def test_a_failed_matrix_never_expanded_blocks():
    """A matrix that failed before it expanded is a required failure."""
    status = run(job(UNEXPANDED_MATRIX_JOB, "failure"), conclusion="failure")
    assert status.failed_probes == ()
    assert status.blocking is True
    assert status.verdict == "1 required job(s) failed"


def test_probe_failure_does_not_block():
    """An allowed-failure cell is reported and never gates."""
    status = run(job("✅ ubuntu-26.04 / py3.10"), job("⁉️ py3.15-dev", "failure"))
    assert status.failed_required == ()
    assert len(status.failed_probes) == 1
    assert status.blocking is False
    assert "1 probe(s) failed" in status.verdict


def test_required_failure_blocks():
    """A red required cell holds up the merge."""
    status = run(job("✅ ubuntu-26.04 / py3.10", "failure"), conclusion="failure")
    assert status.blocking is True
    assert "1 required job(s) failed" in status.verdict


def test_a_probe_failure_inside_a_green_run_is_still_surfaced():
    """`continue-on-error` folds a crash into a green run conclusion.

    This is why the run's own conclusion never answers "is anything broken".
    """
    status = run(job("⁉️ py3.15-dev", "failure"), conclusion="success")
    assert status.conclusion == "success"
    assert len(status.failed_probes) == 1


def test_queued_run_status_does_not_hide_finished_jobs():
    """A run reads `queued` while its jobs are already settling."""
    status = run(
        job("✅ ubuntu-26.04 / py3.10", "failure"),
        job("✅ macos-26 / py3.10", "", "in_progress"),
        status="queued",
        conclusion="",
    )
    assert status.status == "queued"
    assert status.blocking is True
    assert len(status.running_jobs) == 1


def test_workflow_level_failure_has_no_failed_job():
    """A run failing around its jobs is a workflow error, not a benign one."""
    status = run(job("✅ ubuntu-26.04 / py3.10"), conclusion="failure")
    assert status.workflow_level_failure is True
    assert status.blocking is True
    assert status.verdict == "workflow-level failure"


def test_a_run_github_could_not_start_is_workflow_level():
    """A run that never started has no job: only its conclusion says it failed."""
    status = run(conclusion="startup_failure")
    assert status.workflow_level_failure is True
    assert status.blocking is True
    assert status.inconclusive is False
    assert status.verdict == "workflow-level failure"


def test_a_normal_failure_is_not_read_as_workflow_level():
    """With a failed job to point at, the run failed inside a job."""
    status = run(job("Lint types", "failure"), conclusion="failure")
    assert status.workflow_level_failure is False


def test_a_required_job_github_cancelled_still_gates_the_merge():
    """A required job no runner picked up fails its run with no failed job.

    It is no workflow error, so the verdict names the job instead. Its commit
    has no result for that job, so the run still blocks.
    """
    status = run(job("✅ a"), job("✅ b", "cancelled"), conclusion="failure")
    assert status.workflow_level_failure is False
    assert status.stopped_required == (job("✅ b", "cancelled"),)
    assert status.blocking is True
    assert status.inconclusive is False
    assert status.verdict == "1 required job(s) cancelled"


@pytest.mark.parametrize(
    ("conclusion", "on_tip"),
    (
        pytest.param("failure", False, id="never-picked-up"),
        pytest.param("cancelled", True, id="cancelled-on-the-tip"),
    ),
)
def test_a_probe_github_cancelled_gates_no_merge(conclusion, on_tip):
    """A probe that no runner picked up fails its run with no failed job.

    It is no workflow error, and like a failed probe it holds nothing up: the
    finding names it as a warning.
    """
    probe = job("⁉️ macos-26 / py3.16-dev", "cancelled")
    status = run(job("✅ a"), probe, conclusion=conclusion, on_tip=on_tip)
    assert status.workflow_level_failure is False
    assert status.blocking is False
    assert status.inconclusive is False
    assert status.verdict == "green (1 probe(s) cancelled)"
    assert list(status.findings()) == [
        (
            AnnotationLevel.WARNING,
            "🔬 Tests: allowed-failure probe cancelled: ⁉️ macos-26 / py3.16-dev",
        )
    ]
    assert status.stopped_probes == (probe,)


def test_a_failure_with_no_failed_and_no_cancelled_job_is_workflow_level():
    """Only a failed or a cancelled job explains a failed run: a skip does not."""
    status = run(job("✅ a"), job("⁉️ b", "skipped"), conclusion="failure")
    assert status.workflow_level_failure is True
    assert status.blocking is True


def test_a_cancelled_run_is_not_a_stopped_one():
    """A newer push cancels the whole run: its conclusion is `cancelled`."""
    status = run(job("✅ a"), job("✅ b", "cancelled"), conclusion="cancelled")
    assert status.stopped_required == ()
    assert status.blocking is False


def test_a_cancelled_run_on_the_tip_gates_the_merge():
    """A job past its timeout concludes its run `cancelled`, like a push does.

    No newer push stopped a run on the tip, so its commit gets no result from
    any other run, and the run blocks.
    """
    status = run(
        job("✅ a"), job("✅ b", "cancelled"), conclusion="cancelled", on_tip=True
    )
    assert status.stopped_required == (job("✅ b", "cancelled"),)
    assert status.blocking is True
    assert status.inconclusive is False
    assert status.verdict == "1 required job(s) cancelled"


def test_skipped_and_cancelled_jobs_are_not_failures():
    """Only `failure` blocks: a skipped job is a gate that did not apply."""
    status = run(job("✅ a", "skipped"), job("✅ b", "cancelled"))
    assert status.failed_required == ()
    assert status.blocking is False


@pytest.mark.parametrize(
    ("jobs", "conclusion", "verdict", "inconclusive"),
    (
        # A skipped job beside jobs that ran is a gate that did not apply.
        ((("✅ a", "success"), ("✅ b", "skipped")), "success", "green", False),
        # A cancelled probe gates nothing.
        ((("✅ a", "success"), ("⁉️ b", "cancelled")), "cancelled", "green", False),
        # Every job skipped, as `tests.yaml` does for a version-bump commit.
        (
            (("🧬 Project metadata", "skipped"), ("✅ a", "skipped")),
            "skipped",
            "skipped (no job ran)",
            True,
        ),
        # A newer push stopped the run of the commit under it.
        (
            (("✅ a", "cancelled"), ("✅ b", "success"), ("⁉️ c", "cancelled")),
            "cancelled",
            "cancelled (1 required job(s))",
            True,
        ),
        # Stopped, or skipped, before GitHub created a job.
        ((), "cancelled", "cancelled (no job ran)", True),
        ((), "skipped", "skipped (no job ran)", True),
    ),
)
def test_a_run_without_a_result_never_reads_green(
    jobs, conclusion, verdict, inconclusive
):
    """A run that was cancelled, or that ran no job, says nothing about its commit.

    It is not a failure, so it never blocks. It is not a pass either: a `green`
    verdict there hides that the matrix never ran on the newest commits.
    """
    status = run(*(job(name, outcome) for name, outcome in jobs), conclusion=conclusion)
    assert status.verdict == verdict
    assert status.inconclusive is inconclusive
    assert status.blocking is False


def test_a_failure_outranks_a_cancellation():
    """A cancelled run that already holds a red required job is a red run."""
    status = run(
        job("✅ a", "failure"), job("✅ b", "cancelled"), conclusion="cancelled"
    )
    assert status.verdict == "1 required job(s) failed"
    assert status.blocking is True
    assert status.inconclusive is False


def test_a_run_still_going_is_not_inconclusive_yet():
    """Cancelled jobs beside running ones belong to a run that has not settled."""
    status = run(
        job("✅ a", "cancelled"),
        job("✅ b", "", "in_progress"),
        status="in_progress",
        conclusion="",
    )
    assert status.verdict == "1 job(s) still running"
    assert status.inconclusive is False


def test_a_concluded_job_with_a_stale_status_has_settled():
    """A job GitHub left at `in_progress` after its conclusion is not running.

    Counted as running, it would hold a watch open until the watch times out,
    on a run that is already green.
    """
    status = run(job("🧬 Project metadata", "success", "in_progress"))
    assert status.running_jobs == ()
    assert status.verdict == "green"
    assert CIStatus(branch="main", tip_sha="abc1234def", runs=[status]).settled is True


@pytest.mark.parametrize("run_status", ("queued", "pending", "waiting", "in_progress"))
def test_a_run_with_no_job_yet_is_neither_green_nor_settled(run_status):
    """A run GitHub has yet to give a job says nothing about its commit yet.

    It waits that way for a runner, or behind the run ahead of it in its
    concurrency group. Read as green and settled, it ends a watch before the
    matrix even started.
    """
    status = run(status=run_status, conclusion="")
    assert status.verdict == "not started"
    assert status.blocking is False
    assert status.inconclusive is False
    assert CIStatus(branch="main", tip_sha="abc1234def", runs=[status]).settled is False


@pytest.mark.parametrize(
    ("status", "expected"),
    (
        pytest.param(run(job("✅ a")), [], id="green"),
        pytest.param(
            run(job("✅ a", "failure"), job("⁉️ b", "failure"), conclusion="failure"),
            [
                (AnnotationLevel.ERROR, "🔬 Tests: required job failed: ✅ a"),
                (
                    AnnotationLevel.WARNING,
                    "🔬 Tests: allowed-failure probe failed: ⁉️ b",
                ),
            ],
            id="required-then-probe",
        ),
        pytest.param(
            run(job("✅ a", "skipped"), conclusion="skipped"),
            [
                (
                    AnnotationLevel.WARNING,
                    "🔬 Tests: run 1 ran no job, so abc1234d has no result from it.",
                )
            ],
            id="skipped",
        ),
    ),
)
def test_findings_put_what_gates_a_merge_first(status, expected):
    """Errors gate a merge, warnings do not: each finding says which it is."""
    assert list(status.findings()) == expected


def test_workflow_level_failure_is_an_error_finding():
    """A run failing around its jobs names the place to look instead."""
    (finding,) = run(job("✅ a"), conclusion="failure").findings()
    assert finding[0] is AnnotationLevel.ERROR
    assert "workflow-level error" in finding[1]


def test_a_required_job_github_cancelled_is_an_error_finding():
    """The finding names the cancelled job and a command for each of its causes."""
    ((level, message),) = run(
        job("✅ a"), job("✅ b", "cancelled"), conclusion="failure"
    ).findings()
    assert level is AnnotationLevel.ERROR
    assert "required job cancelled: ✅ b." in message
    assert "Read the reason with `gh run view 1`." in message
    assert "picked the job up, start a new run with `gh workflow run`" in message
    assert "After a timeout, re-run the job with `gh run rerun 1 --failed`." in message
    assert "workflow-level" not in message


def test_run_cells_follow_the_table_columns():
    """The table row is the workflow, the short SHA, the status, the verdict."""
    assert run(job("✅ a")).cells() == ("🔬 Tests", "abc1234d", "completed", "green")


# -- Workflow discovery -------------------------------------------------------


def test_monitored_workflows_selects_push_triggered_files(tmp_path):
    """Derived from the tree, so a new workflow is watched automatically."""
    (tmp_path / "tests.yaml").write_text(
        dedent("""\
            name: Tests
            on:
              push:
                branches: [main]
            """),
        encoding="UTF-8",
    )
    (tmp_path / "_engine.yaml").write_text(
        "name: Engine\non:\n  workflow_call:\n", encoding="UTF-8"
    )
    (tmp_path / "nightly.yaml").write_text(
        "name: Nightly\non:\n  schedule:\n    - cron: '0 0 * * *'\n", encoding="UTF-8"
    )
    assert monitored_workflows(tmp_path) == ["tests.yaml"]


def test_monitored_workflows_reads_the_yaml_boolean_on_key(tmp_path):
    """A bare `on:` parses as the boolean `True` under YAML 1.1."""
    (tmp_path / "lint.yaml").write_text(
        "name: Lint\non:\n  push: null\n", encoding="UTF-8"
    )
    assert monitored_workflows(tmp_path) == ["lint.yaml"]


def test_workflow_discovery_reads_a_single_event_and_an_event_list(tmp_path):
    """`on:` can name one event, or list several, in place of a mapping."""
    (tmp_path / "tests.yaml").write_text("name: Tests\non: push\n", encoding="UTF-8")
    (tmp_path / "lint.yml").write_text(
        "name: Lint\non: [pull_request, push]\n", encoding="UTF-8"
    )
    (tmp_path / "labels.yml").write_text(
        "name: Labels\non: [pull_request]\n", encoding="UTF-8"
    )
    assert monitored_workflows(tmp_path) == ["lint.yml", "tests.yaml"]
    assert workflow_files(tmp_path) == ("labels.yml", "lint.yml", "tests.yaml")


def test_monitored_workflows_missing_directory(tmp_path):
    """A repo with no workflows reports none rather than raising."""
    assert monitored_workflows(tmp_path / "absent") == []


def test_monitored_workflows_skips_unparsable_file(tmp_path):
    """One malformed file never aborts the sweep."""
    (tmp_path / "broken.yaml").write_text("name: [unclosed\n", encoding="UTF-8")
    (tmp_path / "ok.yaml").write_text("name: Ok\non:\n  push:\n", encoding="UTF-8")
    assert monitored_workflows(tmp_path) == ["ok.yaml"]


# -- Reading runs -------------------------------------------------------------


TIP_SHA = "a" * 40
PARENT_SHA = "b" * 40
STALE_SHA = "c" * 40
NEWER_SHA = "d" * 40

BAD_GATEWAY = (
    "HTTP 502: Server Error"
    " (https://api.github.com/repos/kiwi/orchard/actions/runs/42/jobs?per_page=100)"
)
"""What `gh run view` prints while GitHub cannot serve the jobs of one run."""

RATE_LIMITED = (
    "HTTP 403: API rate limit exceeded for user ID 1."
    " (https://api.github.com/repos/kiwi/orchard/actions/runs/42)"
)
"""What `gh` prints once the token spent its hourly quota."""

GREEN_JOB = {
    "name": "✅ ubuntu-26.04 / py3.10",
    "status": "completed",
    "conclusion": "success",
}
RED_JOB = {
    "name": "✅ ubuntu-26.04 / py3.10",
    "status": "completed",
    "conclusion": "failure",
}
CANCELLED_JOB = {
    "name": "✅ ubuntu-26.04 / py3.10",
    "status": "completed",
    "conclusion": "cancelled",
}
SKIPPED_JOB = {
    "name": "🧬 Project metadata",
    "status": "completed",
    "conclusion": "skipped",
}


def _run_entry(
    run_id, filename, branch="main", conclusion="success", sha="", repo=None
):
    """One entry of a run listing, of the commit *sha* when one is given.

    *repo* names the repository that holds the commit, like a fork for the run
    of a pull request. The entry names none when it is `None`.
    """
    entry = {
        "id": run_id,
        "path": f".github/workflows/{filename}",
        "head_branch": branch,
        "head_sha": sha,
        "conclusion": conclusion,
    }
    if repo is not None:
        entry["head_repository"] = {"full_name": repo}
    return entry


def _detail(sha, *jobs, conclusion="success", status="completed"):
    """The `run view` payload of one run."""
    return {
        "workflowName": "🔬 Tests",
        "headSha": sha,
        "status": status,
        "conclusion": conclusion,
        "jobs": list(jobs),
    }


def _gh(history=(), runs_by_sha=None, listing=(), details=None, catalog=(), recent=()):
    """A `run_gh_command` double serving every read shape.

    The commit list answers from *history*, a per-commit run listing from
    *runs_by_sha*, the unfiltered run listing from *recent*, a workflow's run
    listing (the endpoint and `gh run list` alike) from *listing*, a `run view`
    from *details* by run ID, and a workflow list from *catalog*. A detail that
    is an exception is raised.
    """
    runs_by_sha = runs_by_sha or {}
    details = details or {}

    def dispatch(args, **_kwargs):
        if args[0] == "api":
            if "/commits?" in args[1]:
                return json.dumps([{"sha": sha} for sha in history])
            if "/actions/workflows/" in args[1]:
                return json.dumps({"workflow_runs": list(listing)})
            if "/actions/runs?per_page=" in args[1]:
                return json.dumps({"workflow_runs": list(recent)})
            sha = args[1].partition("head_sha=")[2].partition("&")[0]
            return json.dumps({"workflow_runs": runs_by_sha.get(sha, [])})
        if args[0] == "workflow":
            return json.dumps(list(catalog))
        if args[1] == "list":
            return json.dumps(list(listing))
        detail = details[int(args[2])]
        if isinstance(detail, Exception):
            raise detail
        return json.dumps(detail)

    return dispatch


def _called(mock, *words):
    """Whether any `gh` command line holds every one of *words*."""
    return any(
        all(word in " ".join(call.args[0]) for word in words)
        for call in mock.call_args_list
    )


def test_latest_run_reads_jobs():
    """The run and its jobs come back as one object."""
    details = {
        42: _detail(
            TIP_SHA,
            RED_JOB,
            {"name": "⁉️ py3.15-dev", "status": "completed", "conclusion": "failure"},
            status="queued",
            conclusion="",
        )
    }
    with patch(
        "repomatic.github.gh.run_gh_command",
        side_effect=_gh(listing=[{"id": 42}], details=details),
    ):
        status = latest_run("tests.yaml", "main")
    assert status is not None
    assert status.run_id == 42
    assert status.head_sha == TIP_SHA
    assert len(status.failed_required) == 1
    assert len(status.failed_probes) == 1


def test_latest_run_with_no_run():
    """An empty listing is not an error: GitHub may not have materialized one."""
    with patch("repomatic.github.gh.run_gh_command", side_effect=_gh()):
        assert latest_run("tests.yaml", "main") is None


def test_an_unreadable_run_fails_rather_than_reading_green():
    """A payload that is not a run raises instead of producing a jobless run."""
    with (
        patch(
            "repomatic.github.gh.run_gh_command",
            side_effect=_gh(listing=[{"id": 42}], details={42: None}),
        ),
        pytest.raises(GhOutputError, match="run 42"),
    ):
        latest_run("tests.yaml", "main")


def test_read_ci_status_skips_workflows_without_a_run():
    """A workflow with no run drops out rather than reporting a fake green."""
    with patch("repomatic.github.gh.run_gh_command", side_effect=_gh()):
        status = read_ci_status(["tests.yaml", "lint.yaml"], "main")
    assert status.runs == []
    assert status.tip_sha == ""
    assert status.blocking == []
    assert status.settled is True


def test_read_ci_status_anchors_on_the_tip():
    """Every workflow that ran on the tip is read there, and the walk stops."""
    runs_by_sha = {
        TIP_SHA: [
            # A tag pushed on the same commit: not a run of the branch.
            _run_entry(43, "tests.yaml", branch="v1.2.3"),
            _run_entry(42, "tests.yaml"),
            # An older run of the same workflow, which the newest-first scan skips.
            _run_entry(41, "tests.yaml"),
            _run_entry(40, "lint.yaml"),
        ]
    }
    details = {run_id: _detail(TIP_SHA, GREEN_JOB) for run_id in (40, 41, 42, 43)}
    with patch(
        "repomatic.github.gh.run_gh_command",
        side_effect=_gh([TIP_SHA, PARENT_SHA], runs_by_sha, details=details),
    ) as mock:
        status = read_ci_status(["tests.yaml", "lint.yaml"], "main")
    assert [run.run_id for run in status.runs] == [42, 40]
    assert status.tip_sha == TIP_SHA
    assert status.runs_on_tip == status.runs
    # One commit list, one run listing for the tip, two run views: the parent
    # is never read, and the branch listing is never consulted.
    assert mock.call_count == 4
    assert not _called(mock, PARENT_SHA)
    assert not _called(mock, "list")


def test_read_ci_status_finds_the_tip_in_the_unfiltered_listing():
    """A tip that its own listing does not show yet is read in the unfiltered one.

    Right after a push, the `head_sha` listing can answer no run for minutes
    while GitHub already runs the tip. In the unfiltered listing, a run of a tag
    on the same commit and a run of another commit do not count.
    """
    runs_by_sha = {PARENT_SHA: [_run_entry(31, "tests.yaml")]}
    recent = [
        _run_entry(44, "tests.yaml", branch="v1.2.3", sha=TIP_SHA),
        _run_entry(43, "tests.yaml", sha=PARENT_SHA),
        _run_entry(42, "tests.yaml", sha=TIP_SHA),
    ]
    details = {
        42: _detail(TIP_SHA, GREEN_JOB),
        31: _detail(PARENT_SHA, RED_JOB, conclusion="failure"),
    }
    with patch(
        "repomatic.github.gh.run_gh_command",
        side_effect=_gh(
            [TIP_SHA, PARENT_SHA], runs_by_sha, details=details, recent=recent
        ),
    ):
        status = read_ci_status(["tests.yaml"], "main")
    assert [run.run_id for run in status.runs_on_tip] == [42]
    assert status.blocking == []


def test_read_ci_status_finds_an_earlier_commit_in_the_unfiltered_listing():
    """A commit under the tip whose own listing lags is read, not skipped.

    Skipping it reads the run of an older commit in its place: here a green run
    of the parent stands in for the red run of the commit above it.
    """
    runs_by_sha = {
        TIP_SHA: [_run_entry(50, "changelog.yaml")],
        PARENT_SHA: [_run_entry(31, "tests.yaml")],
    }
    recent = [
        _run_entry(50, "changelog.yaml", sha=TIP_SHA),
        _run_entry(42, "tests.yaml", sha=STALE_SHA),
        _run_entry(31, "tests.yaml", sha=PARENT_SHA),
    ]
    details = {
        50: _detail(TIP_SHA, GREEN_JOB),
        42: _detail(STALE_SHA, RED_JOB, conclusion="failure"),
        31: _detail(PARENT_SHA, GREEN_JOB),
    }
    with patch(
        "repomatic.github.gh.run_gh_command",
        side_effect=_gh(
            [TIP_SHA, STALE_SHA, PARENT_SHA],
            runs_by_sha,
            details=details,
            recent=recent,
        ),
    ):
        status = read_ci_status(["changelog.yaml", "tests.yaml"], "main")
    assert [(run.run_id, run.head_sha) for run in status.runs] == [
        (50, TIP_SHA),
        (42, STALE_SHA),
    ]
    assert status.blocking


def test_read_ci_status_reads_the_unfiltered_listing_once():
    """Commits with no run of their own cost one unfiltered read in all.

    A push of several commits starts runs on the newest one alone, so the
    commits under it have none.
    """
    runs_by_sha = {PARENT_SHA: [_run_entry(31, "tests.yaml")]}
    details = {31: _detail(PARENT_SHA, GREEN_JOB)}
    with patch(
        "repomatic.github.gh.run_gh_command",
        side_effect=_gh([TIP_SHA, STALE_SHA, PARENT_SHA], runs_by_sha, details=details),
    ) as mock:
        status = read_ci_status(["tests.yaml"], "main")
    assert [run.run_id for run in status.runs] == [31]
    calls = [" ".join(call.args[0]) for call in mock.call_args_list]
    assert sum("/actions/runs?per_page=" in call for call in calls) == 1


def test_read_ci_status_reads_on_past_a_run_it_cannot_read():
    """A transient error on one run leaves the other workflows read."""
    runs_by_sha = {TIP_SHA: [_run_entry(42, "tests.yaml"), _run_entry(40, "lint.yaml")]}
    details = {42: GhCommandError(BAD_GATEWAY), 40: _detail(TIP_SHA, GREEN_JOB)}
    with patch(
        "repomatic.github.gh.run_gh_command",
        side_effect=_gh([TIP_SHA], runs_by_sha, details=details),
    ):
        status = read_ci_status(["tests.yaml", "lint.yaml"], "main")
    assert [run.run_id for run in status.runs] == [40]
    assert status.unreadable == {"tests.yaml": BAD_GATEWAY}


def test_read_ci_status_ends_on_a_rate_limit():
    """A rate limit refuses every call alike, so it ends the read of every run."""
    runs_by_sha = {TIP_SHA: [_run_entry(42, "tests.yaml"), _run_entry(40, "lint.yaml")]}
    details = {42: GhCommandError(RATE_LIMITED), 40: _detail(TIP_SHA, GREEN_JOB)}
    with (
        patch(
            "repomatic.github.gh.run_gh_command",
            side_effect=_gh([TIP_SHA], runs_by_sha, details=details),
        ),
        pytest.raises(GhCommandError, match="rate limit exceeded"),
    ):
        read_ci_status(["tests.yaml", "lint.yaml"], "main")


def test_read_ci_status_skips_a_workflow_github_does_not_know():
    """A workflow file the checkout holds but GitHub does not has no run.

    Its run listing answers `404`, which must not end the read of the others.
    """
    serve = _gh(
        [TIP_SHA],
        {TIP_SHA: [_run_entry(42, "tests.yaml")]},
        details={42: _detail(TIP_SHA, GREEN_JOB)},
    )

    def dispatch(args, **_kwargs):
        if args[0] == "api" and "/actions/workflows/harvest.yaml/runs" in args[1]:
            raise GhCommandError("gh: Not Found (HTTP 404)")
        return serve(args)

    with patch("repomatic.github.gh.run_gh_command", side_effect=dispatch) as mock:
        status = read_ci_status(["tests.yaml", "harvest.yaml"], "main")
    assert _called(mock, "actions/workflows/harvest.yaml/runs")
    assert [run.run_id for run in status.runs] == [42]
    assert status.unreadable == {}


def test_read_ci_status_ends_on_a_run_error_that_lasts():
    """An error that no new poll clears still ends the read."""
    runs_by_sha = {TIP_SHA: [_run_entry(42, "tests.yaml")]}
    not_found = (
        "HTTP 404: Not Found"
        " (https://api.github.com/repos/kiwi/orchard/actions/runs/42)"
    )
    details = {42: GhCommandError(not_found)}
    with (
        patch(
            "repomatic.github.gh.run_gh_command",
            side_effect=_gh([TIP_SHA], runs_by_sha, details=details),
        ),
        pytest.raises(GhCommandError, match="HTTP 404"),
    ):
        read_ci_status(["tests.yaml"], "main")


def test_read_ci_status_walks_back_to_a_path_filtered_workflow():
    """A workflow the tip skipped is read on the commit that last started it."""
    runs_by_sha = {
        TIP_SHA: [_run_entry(42, "tests.yaml")],
        # The parent's own run of `tests.yaml` is older than the tip's.
        PARENT_SHA: [_run_entry(31, "tests.yaml"), _run_entry(30, "docs.yaml")],
    }
    details = {
        42: _detail(TIP_SHA, GREEN_JOB),
        31: _detail(PARENT_SHA, RED_JOB, conclusion="failure"),
        30: _detail(PARENT_SHA, GREEN_JOB),
    }
    with patch(
        "repomatic.github.gh.run_gh_command",
        side_effect=_gh([TIP_SHA, PARENT_SHA], runs_by_sha, details=details),
    ):
        status = read_ci_status(["tests.yaml", "docs.yaml"], "main")
    assert [(run.run_id, run.head_sha) for run in status.runs] == [
        (42, TIP_SHA),
        (30, PARENT_SHA),
    ]
    assert [run.run_id for run in status.runs_on_tip] == [42]
    assert status.blocking == []


def test_read_ci_status_walks_back_from_a_run_that_ran_no_job():
    """A workflow that skipped every job on the tip is read where it last ran.

    The tip is a version-bump commit: `tests.yaml` skips it, and its push
    cancelled the run of the commit under it. The skipped run reads as a
    finished one with no failure, which hides that the matrix never ran on the
    change.
    """
    runs_by_sha = {
        TIP_SHA: [
            _run_entry(42, "tests.yaml", conclusion="skipped"),
            _run_entry(40, "docs.yaml"),
        ],
        PARENT_SHA: [_run_entry(31, "tests.yaml", conclusion="cancelled")],
    }
    details = {
        42: _detail(TIP_SHA, SKIPPED_JOB, conclusion="skipped"),
        40: _detail(TIP_SHA, GREEN_JOB),
        31: _detail(PARENT_SHA, CANCELLED_JOB, conclusion="cancelled"),
    }
    with patch(
        "repomatic.github.gh.run_gh_command",
        side_effect=_gh([TIP_SHA, PARENT_SHA], runs_by_sha, details=details),
    ):
        status = read_ci_status(["tests.yaml", "docs.yaml"], "main")
    assert [(run.run_id, run.head_sha) for run in status.runs] == [
        (31, PARENT_SHA),
        (40, TIP_SHA),
    ]
    assert status.skipped_on_tip == ["tests.yaml"]
    assert [run.on_tip for run in status.runs] == [False, True]
    assert status.runs[0].verdict == "cancelled (1 required job(s))"
    assert [run.inconclusive for run in status.runs] == [True, False]
    assert status.blocking == []


def test_read_ci_status_stops_at_a_cancelled_run():
    """A cancelled run is the newest word on its workflow, whatever ran before.

    The green run of the parent is older than the commit left without a result:
    reporting it would read as a pass on a tree it never saw. No newer push
    stopped a run on the tip, so it blocks.
    """
    runs_by_sha = {
        TIP_SHA: [_run_entry(42, "tests.yaml", conclusion="cancelled")],
        PARENT_SHA: [_run_entry(31, "tests.yaml")],
    }
    details = {
        42: _detail(TIP_SHA, CANCELLED_JOB, conclusion="cancelled"),
        31: _detail(PARENT_SHA, GREEN_JOB),
    }
    with patch(
        "repomatic.github.gh.run_gh_command",
        side_effect=_gh([TIP_SHA, PARENT_SHA], runs_by_sha, details=details),
    ) as mock:
        status = read_ci_status(["tests.yaml"], "main")
    assert [(run.run_id, run.head_sha) for run in status.runs] == [(42, TIP_SHA)]
    assert status.runs[0].on_tip is True
    assert status.runs[0].verdict == "1 required job(s) cancelled"
    assert status.blocking == status.runs
    assert status.skipped_on_tip == []
    assert not _called(mock, PARENT_SHA)


ORCHARD_REPO = "orchard/papaya"
"""The repository whose branch a test reads the runs of."""

FORK_REPO = "kiwi/papaya"
"""A fork of {data}`ORCHARD_REPO`, which opens its pull requests from `main`."""

STOPPED_RUN = _run_entry(
    42, "tests.yaml", conclusion="cancelled", sha=TIP_SHA, repo=ORCHARD_REPO
)
"""The cancelled run of the tip, as the unfiltered run listing lists it."""


@pytest.mark.parametrize(
    ("recent", "moved"),
    (
        pytest.param(
            [_run_entry(50, "tests.yaml", sha=NEWER_SHA, repo=ORCHARD_REPO)],
            True,
            id="newer-push",
        ),
        pytest.param(
            [
                _run_entry(
                    50, "tests.yaml", branch="v1.2.3", sha=NEWER_SHA, repo=ORCHARD_REPO
                )
            ],
            False,
            id="tag-run",
        ),
        pytest.param(
            [_run_entry(41, "tests.yaml", sha=NEWER_SHA, repo=ORCHARD_REPO)],
            False,
            id="older-run",
        ),
        pytest.param(
            [_run_entry(50, "tests.yaml", sha=PARENT_SHA, repo=ORCHARD_REPO)],
            False,
            id="listed-commit",
        ),
        pytest.param(
            [_run_entry(50, "tests.yaml", sha=NEWER_SHA, repo=FORK_REPO)],
            False,
            id="fork-pull-request-from-main",
        ),
    ),
)
def test_read_ci_status_moves_past_a_tip_a_newer_push_cancelled(recent, moved):
    """A run that a newer push cancelled does not block, though the history lags.

    The commit listing can still name the commit under that push as the tip,
    while the unfiltered run listing already holds a run of the new commit. A run
    of a tag, an older run, or a run of a commit the history lists is not one.
    Nor is the run of a pull request from a fork whose branch has the same name:
    its commit is in no history of the branch, and it cancelled no run there.
    """
    runs_by_sha = {TIP_SHA: [_run_entry(42, "tests.yaml", conclusion="cancelled")]}
    details = {42: _detail(TIP_SHA, CANCELLED_JOB, conclusion="cancelled")}
    with patch(
        "repomatic.github.gh.run_gh_command",
        side_effect=_gh(
            [TIP_SHA, PARENT_SHA],
            runs_by_sha,
            details=details,
            recent=[*recent, STOPPED_RUN],
        ),
    ):
        status = read_ci_status(["tests.yaml"], "main")
    assert status.tip_sha == (NEWER_SHA if moved else TIP_SHA)
    assert status.runs[0].on_tip is not moved
    assert bool(status.blocking) is not moved


def test_read_ci_status_keeps_a_tip_whose_stopped_run_left_the_listing():
    """A newer run moves the tip only while the listing still holds a stopped run.

    Past a page of newer runs, the push that stopped them is not recent, and
    the commit listing no longer lags behind it.
    """
    runs_by_sha = {TIP_SHA: [_run_entry(42, "tests.yaml", conclusion="cancelled")]}
    details = {42: _detail(TIP_SHA, CANCELLED_JOB, conclusion="cancelled")}
    newer = _run_entry(50, "tests.yaml", sha=NEWER_SHA, repo=ORCHARD_REPO)
    with patch(
        "repomatic.github.gh.run_gh_command",
        side_effect=_gh(
            [TIP_SHA, PARENT_SHA], runs_by_sha, details=details, recent=[newer]
        ),
    ):
        status = read_ci_status(["tests.yaml"], "main")
    assert status.tip_sha == TIP_SHA
    assert status.blocking == status.runs


def test_read_ci_status_reports_a_workflow_that_only_skipped():
    """With nothing but skipped runs in the window, the newest one is reported.

    Its own verdict says the tip has no result, so the tip note leaves it out.
    """
    runs_by_sha = {
        TIP_SHA: [_run_entry(42, "tests.yaml", conclusion="skipped")],
        PARENT_SHA: [_run_entry(31, "tests.yaml", conclusion="skipped")],
    }
    details = {
        42: _detail(TIP_SHA, SKIPPED_JOB, conclusion="skipped"),
        31: _detail(PARENT_SHA, SKIPPED_JOB, conclusion="skipped"),
    }
    with patch(
        "repomatic.github.gh.run_gh_command",
        side_effect=_gh([TIP_SHA, PARENT_SHA], runs_by_sha, details=details),
    ) as mock:
        status = read_ci_status(["tests.yaml"], "main")
    assert [(run.run_id, run.head_sha) for run in status.runs] == [(42, TIP_SHA)]
    assert status.runs[0].verdict == "skipped (no job ran)"
    assert status.runs[0].inconclusive is True
    assert status.skipped_on_tip == []
    assert not _called(mock, "actions/workflows/")


@pytest.mark.parametrize(("with_result", "skipped"), ((44, 43), (43, 44)))
def test_read_ci_status_prefers_a_run_with_a_result_on_the_same_commit(
    with_result, skipped
):
    """Of two runs on one commit, the one that ran a job is read, newer or not.

    The usual case is a run dispatched on a commit whose push run skipped every
    job. The other order is a later event that no job of the workflow answers.
    """
    entries = {
        with_result: _run_entry(with_result, "tests.yaml"),
        skipped: _run_entry(skipped, "tests.yaml", conclusion="skipped"),
    }
    # Newest first, as the API lists them.
    runs_by_sha = {TIP_SHA: [entries[run_id] for run_id in sorted(entries)[::-1]]}
    details = {
        with_result: _detail(TIP_SHA, GREEN_JOB),
        skipped: _detail(TIP_SHA, SKIPPED_JOB, conclusion="skipped"),
    }
    with patch(
        "repomatic.github.gh.run_gh_command",
        side_effect=_gh([TIP_SHA, PARENT_SHA], runs_by_sha, details=details),
    ) as mock:
        status = read_ci_status(["tests.yaml"], "main")
    assert [run.run_id for run in status.runs] == [with_result]
    assert status.skipped_on_tip == []
    assert status.runs[0].inconclusive is False
    assert not _called(mock, PARENT_SHA)


def test_read_ci_status_ignores_a_stale_branch_listing():
    """A months-old snapshot from the branch listing never reaches the report.

    The listing below claims the latest `tests.yaml` run failed on an old
    commit, while the tip's own run is green. A reader trusting the listing
    reports the old red.
    """
    stale_listing = [
        {
            "databaseId": 1,
            "workflowDatabaseId": 7,
            "workflowName": "🔬 Tests",
            "status": "completed",
            "conclusion": "failure",
            "headSha": STALE_SHA,
        }
    ]
    details = {
        1: _detail(STALE_SHA, RED_JOB, conclusion="failure"),
        42: _detail(TIP_SHA, GREEN_JOB),
    }
    with patch(
        "repomatic.github.gh.run_gh_command",
        side_effect=_gh(
            [TIP_SHA],
            {TIP_SHA: [_run_entry(42, "tests.yaml")]},
            listing=stale_listing,
            details=details,
            catalog=[{"id": 7, "path": ".github/workflows/tests.yaml"}],
        ),
    ):
        status = read_ci_status(["tests.yaml"], "main")
    assert [run.head_sha for run in status.runs] == [TIP_SHA]
    assert status.blocking == []


def test_read_ci_status_falls_back_past_the_window():
    """A workflow with no run on the newest commits asks its dated run listing."""
    details = {7: _detail(STALE_SHA, GREEN_JOB)}
    with patch(
        "repomatic.github.gh.run_gh_command",
        side_effect=_gh([TIP_SHA], {TIP_SHA: []}, listing=[{"id": 7}], details=details),
    ) as mock:
        status = read_ci_status(["nightly.yaml"], "main")
    assert [run.run_id for run in status.runs] == [7]
    assert status.runs_on_tip == []
    assert _called(mock, "actions/workflows/nightly.yaml/runs", "created=%3E%3D")
    assert not _called(mock, "run list")


KIWI_PULL = {"number": 7, "head": {"ref": "kiwi"}}
"""An open pull request from the `kiwi` branch of a fork."""

MAIN_PULL = {"number": 6, "head": {"ref": "main"}}
"""An open pull request from the `main` branch of a fork."""


def _fork_gh(pulls, *args, error="gh: Not Found (HTTP 404)", **kwargs):
    """`_gh` for the `kiwi` branch, which only a fork has.

    The read of that branch fails with *error*. The listing of open pull
    requests answers *pulls*, and every other read goes to `_gh`.
    """
    serve = _gh(*args, **kwargs)

    def dispatch(args, **_kwargs):
        if args[0] == "api" and "/commits?sha=kiwi&" in args[1]:
            raise GhCommandError(error)
        if args[:2] == ["api", "--paginate"] and "/pulls?" in args[-1]:
            return json.dumps([pulls])
        return serve(args)

    return dispatch


def test_read_ci_status_reads_a_fork_branch_from_its_pull_request():
    """The branch of a pull request from a fork is read from the pull request.

    Its commits come from the ref of the pull request, and its runs from the
    name of the branch.
    """
    runs_by_sha = {TIP_SHA: [_run_entry(42, "tests.yaml", branch="kiwi")]}
    details = {42: _detail(TIP_SHA, GREEN_JOB)}
    gh = _fork_gh([MAIN_PULL, KIWI_PULL], [TIP_SHA], runs_by_sha, details=details)
    with patch("repomatic.github.gh.run_gh_command", side_effect=gh) as mock:
        status = read_ci_status(["tests.yaml"], "kiwi")
    assert status.tip_sha == TIP_SHA
    assert [run.run_id for run in status.runs_on_tip] == [42]
    assert _called(mock, "/commits?sha=refs%2Fpull%2F7%2Fhead&")


@pytest.mark.parametrize(
    ("http_status", "pulls"),
    (
        pytest.param(404, [MAIN_PULL], id="no-pull-request"),
        pytest.param(502, [KIWI_PULL], id="server-error"),
    ),
)
def test_read_ci_status_keeps_an_unread_branch_an_error(http_status, pulls):
    """A branch no open pull request comes from fails as the repository answered.

    So does a branch whose read failed on anything else than a `404`, which no
    pull request explains.
    """
    gh = _fork_gh(pulls, [TIP_SHA], error=f"gh: HTTP {http_status}")
    with (
        patch("repomatic.github.gh.run_gh_command", side_effect=gh) as mock,
        pytest.raises(GhCommandError) as caught,
    ):
        read_ci_status(["tests.yaml"], "kiwi")
    assert caught.value.status == http_status
    assert _called(mock, "/pulls?") is (http_status == 404)


def test_read_ci_status_refuses_a_branch_name_two_forks_share():
    """Two open pull requests from branches of the same name leave no tip to read."""
    pulls = [{"number": 9, "head": {"ref": "kiwi"}}, KIWI_PULL]
    with (
        patch(
            "repomatic.github.gh.run_gh_command",
            side_effect=_fork_gh(pulls, [TIP_SHA]),
        ),
        pytest.raises(RuntimeError, match="#7, #9 all come from a branch named"),
    ):
        read_ci_status(["tests.yaml"], "kiwi")


def test_runs_on_tip_is_empty_before_the_tip_runs():
    """Right after a push, every run read belongs to an earlier commit."""
    earlier = RunStatus(
        workflow="🔬 Tests",
        run_id=1,
        head_sha=PARENT_SHA,
        status="completed",
        conclusion="success",
    )
    status = CIStatus(branch="main", tip_sha=TIP_SHA, runs=[earlier])
    assert status.runs_on_tip == []
    assert status.settled is True


def test_ci_status_command_reports_a_run_without_a_result():
    """The command says which commit has no result, and still exits clean.

    Nothing failed, so nothing is fatal: the report is what tells a cancelled
    or skipped run from a green one.
    """
    cancelled = RunStatus(
        workflow="🔬 Tests",
        run_id=31,
        head_sha=PARENT_SHA,
        status="completed",
        conclusion="cancelled",
        jobs=(job("✅ ubuntu-26.04 / py3.10", "cancelled"),),
    )
    green = RunStatus(
        workflow="📚 Docs",
        run_id=40,
        head_sha=TIP_SHA,
        status="completed",
        conclusion="success",
        jobs=(job("Deploy docs"),),
    )
    skipped = RunStatus(
        workflow="🧹 Lint",
        run_id=50,
        head_sha=TIP_SHA,
        status="completed",
        conclusion="skipped",
        jobs=(job("🛡️ Lint types", "skipped"),),
    )
    status = CIStatus(
        branch="main",
        tip_sha=TIP_SHA,
        runs=[cancelled, green, skipped],
        skipped_on_tip=["tests.yaml"],
    )
    with (
        patch(
            "repomatic.cli.ci.monitored_workflows",
            return_value=["tests.yaml", "docs.yaml", "lint.yaml"],
        ),
        patch("repomatic.cli.ci.read_ci_status", return_value=status),
    ):
        result = CliRunner().invoke(repomatic, ["ci-status"])

    assert result.exit_code == 0, result.output
    assert "cancelled (1 required job(s))" in result.output
    assert "skipped (no job ran)" in result.output
    assert (
        "⚠ 🔬 Tests: run 31 was cancelled before its required jobs finished, so"
        " bbbbbbbb has no result from it." in result.output
    )
    assert (
        "⚠ 🧹 Lint: run 50 ran no job, so aaaaaaaa has no result from it."
        in result.output
    )
    assert (
        "… no job ran on the tip of 'main' (aaaaaaaa) for: tests.yaml. Each one"
        " is read on an earlier commit." in result.output
    )
    assert "📚 Docs: run 40" not in result.output


def test_ci_status_command_reports_an_unreadable_run_as_an_error():
    """A run `gh` cannot read fails the command with a message, not a traceback."""
    with (
        patch("repomatic.cli.ci.monitored_workflows", return_value=["tests.yaml"]),
        patch(
            "repomatic.cli.ci.read_ci_status",
            side_effect=GhOutputError("Could not read run 42 of tests.yaml."),
        ),
    ):
        result = CliRunner().invoke(repomatic, ["ci-status"])

    assert result.exit_code == 1
    assert "Could not read run 42 of tests.yaml." in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)


def test_workflow_files_keeps_everything_with_runs_of_its_own(tmp_path):
    """Every trigger counts except `workflow_call`, which creates no run.

    `monitored_workflows` answers "what does a push start", which is a
    narrower question than "what may I name": a schedule-only workflow has
    runs worth reading, and a reusable one never does.
    """
    (tmp_path / "tests.yaml").write_text(
        "name: Tests\non:\n  push:\n    branches: [main]\n", encoding="UTF-8"
    )
    (tmp_path / "_engine.yaml").write_text(
        "name: Engine\non:\n  workflow_call:\n", encoding="UTF-8"
    )
    (tmp_path / "nightly.yaml").write_text(
        "name: Nightly\non:\n  schedule:\n    - cron: '0 0 * * *'\n", encoding="UTF-8"
    )
    assert workflow_files(tmp_path) == ("nightly.yaml", "tests.yaml")


def test_workflow_files_missing_directory(tmp_path):
    """A repository with no workflow directory offers no workflow."""
    assert workflow_files(tmp_path / "absent") == ()


# -- Failed-job logs ----------------------------------------------------------


def test_write_failed_logs_writes_one_file_per_failed_required_job(tmp_path):
    """Each failed required job lands in a file named after its workflow and job."""
    failed = RunStatus(
        workflow="🔬 Tests",
        run_id=7,
        head_sha=TIP_SHA,
        status="completed",
        conclusion="failure",
        jobs=(
            JobStatus("✅ ubuntu-26.04 / py3.11", "completed", "failure", job_id=101),
            JobStatus("⁉️ ubuntu-26.04 / py3.15-dev", "completed", "failure", 102),
            JobStatus("1️⃣ Run-once tests", "completed", "success", 103),
        ),
    )
    status = CIStatus(branch="main", tip_sha=TIP_SHA, runs=[failed])
    fetched = []

    def fetch(job_id):
        fetched.append(job_id)
        return f"log of {job_id}\n"

    written = write_failed_logs(status, tmp_path / "logs", fetch=fetch)
    assert fetched == [101]
    assert [path.name for path in written] == ["Tests--ubuntu-26.04-py3.11.log"]
    assert written[0].read_text(encoding="UTF-8") == "log of 101\n"


def test_write_failed_logs_skips_a_job_without_an_id(tmp_path, caplog):
    """A listing with no job ID leaves the log unfetched, and says so."""
    status = CIStatus(
        branch="main",
        tip_sha=TIP_SHA,
        runs=[run(job("✅ a", "failure"), conclusion="failure")],
    )
    with caplog.at_level("WARNING"):
        written = write_failed_logs(status, tmp_path, fetch=lambda job_id: "")
    assert written == []
    assert "no job ID" in caplog.text


def test_write_failed_logs_skips_a_log_it_cannot_read(tmp_path, caplog):
    """A log read that fails costs its own file: the next log is still written."""
    failed = RunStatus(
        workflow="🔬 Tests",
        run_id=7,
        head_sha=TIP_SHA,
        status="completed",
        conclusion="failure",
        jobs=(
            JobStatus("✅ ubuntu-26.04 / py3.11", "completed", "failure", job_id=101),
            JobStatus("✅ macos-26 / py3.11", "completed", "failure", job_id=102),
        ),
    )
    status = CIStatus(branch="main", tip_sha=TIP_SHA, runs=[failed])

    def fetch(job_id):
        if job_id == 101:
            raise GhCommandError("HTTP 404: Not Found")
        return f"log of {job_id}\n"

    with caplog.at_level("WARNING"):
        written = write_failed_logs(status, tmp_path, fetch=fetch)
    assert [path.name for path in written] == ["Tests--macos-26-py3.11.log"]
    assert "HTTP 404" in caplog.text


# -- Watch --------------------------------------------------------------------


def _status(*runs: RunStatus, tip: str = TIP_SHA) -> CIStatus:
    return CIStatus(branch="main", tip_sha=tip, runs=list(runs))


def _tests_run(conclusion: str, sha: str = TIP_SHA, **job_kwargs) -> RunStatus:
    status = "completed" if conclusion else "in_progress"
    return RunStatus(
        workflow="🔬 Tests",
        run_id=1,
        head_sha=sha,
        status=status,
        conclusion=conclusion,
        jobs=(job("✅ a", conclusion, status),),
    )


def test_watch_state_reports_each_verdict_once(tmp_path):
    """A verdict already in the file is not a change; a new one is, and is saved."""
    path = tmp_path / "state.json"
    state = WatchState.load(path)
    first = state.record(_status(_tests_run("")))
    assert [run.verdict for run in first] == ["1 job(s) still running"]
    assert WatchState.load(path).seen == {
        f"🔬 Tests@{TIP_SHA}": "1 job(s) still running"
    }
    assert state.record(_status(_tests_run(""))) == []
    assert [run.verdict for run in state.record(_status(_tests_run("success")))] == [
        "green"
    ]
    assert WatchState.load(path).seen[f"🔬 Tests@{TIP_SHA}"] == "green"


def test_watch_state_survives_an_unreadable_file(tmp_path):
    """A corrupt state file starts the watch from an empty baseline."""
    path = tmp_path / "state.json"
    path.write_text("not json", encoding="UTF-8")
    assert WatchState.load(path).seen == {}


def test_watch_state_survives_a_file_it_cannot_open(tmp_path, monkeypatch):
    """A state file the watch is refused starts it from an empty baseline too."""
    path = tmp_path / "state.json"
    path.write_text("{}", encoding="UTF-8")

    def refuse(self, *args, **kwargs):
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "read_text", refuse)
    assert WatchState.load(path).seen == {}


def test_watch_ends_when_every_run_settled_on_the_tip():
    """Polls go on while a run is live, and stop once the tip settled green."""
    polls = iter([_status(_tests_run("")), _status(_tests_run("success"))])
    slept: list[float] = []
    with patch(
        "repomatic.github.ci_status.read_ci_status", side_effect=lambda *a: next(polls)
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=30,
                sleep=slept.append,
            )
        )
    assert [status.settled for status, _changed in seen] == [False, True]
    assert slept == [30]
    assert [run.verdict for run in seen[1][1]] == ["green"]


def test_watch_ends_on_the_first_failed_required_job():
    """A red required job is the moment to act, not one to wait through."""
    polls = iter([_status(_tests_run("failure"))])
    with patch(
        "repomatic.github.ci_status.read_ci_status", side_effect=lambda *a: next(polls)
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=30,
                sleep=lambda delay: pytest.fail("slept after a failure"),
            )
        )
    assert len(seen) == 1
    assert seen[0][0].blocking


def test_watch_keeps_polling_until_the_tip_has_a_run():
    """A settled run of an older commit is not the tip's result."""
    older = _tests_run("success", sha=PARENT_SHA)
    polls = iter([_status(older), _status(older, _tests_run("success"))])
    slept: list[float] = []
    with patch(
        "repomatic.github.ci_status.read_ci_status", side_effect=lambda *a: next(polls)
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=10,
                sleep=slept.append,
            )
        )
    assert len(seen) == 2
    assert slept == [10]


def test_watch_waits_through_a_failure_the_tip_can_replace():
    """A red run of the commit before the tip gives way to the tip's own run."""
    failed_before = _tests_run("failure", sha=PARENT_SHA)
    polls = iter([
        _status(failed_before),
        _status(_tests_run("")),
        _status(_tests_run("success")),
    ])
    slept: list[float] = []
    with patch(
        "repomatic.github.ci_status.read_ci_status", side_effect=lambda *a: next(polls)
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=10,
                sleep=slept.append,
            )
        )
    assert len(seen) == 3
    assert slept == [10, 10]
    assert not seen[-1][0].blocking


def test_watch_ends_on_a_failure_of_an_earlier_commit_once_the_tip_settled():
    """A workflow the tip did not run keeps its red verdict once the tip is done."""
    lint_on_tip = RunStatus(
        workflow="🧹 Lint",
        run_id=2,
        head_sha=TIP_SHA,
        status="completed",
        conclusion="success",
        jobs=(job("✅ lint", "success"),),
    )
    polls = iter([_status(_tests_run("failure", sha=PARENT_SHA), lint_on_tip)])
    with patch(
        "repomatic.github.ci_status.read_ci_status", side_effect=lambda *a: next(polls)
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml", "lint.yaml"],
                "main",
                state=WatchState(),
                interval=10,
                sleep=lambda delay: pytest.fail("slept after the tip settled"),
            )
        )
    assert len(seen) == 1
    assert [run.head_sha for run in seen[0][0].blocking_on_tip] == [PARENT_SHA]


@pytest.mark.parametrize("conclusion", ("failure", "success"))
def test_watch_judges_the_latest_runs_once_the_tip_grace_passed(conclusion):
    """A tip that no watched workflow runs on stops being waited for.

    A `paths:` filter can skip the push of the tip for every watched workflow,
    so no run on it ever comes. Past the grace, the latest run stands as the
    verdict, red or green.
    """
    earlier = _status(_tests_run(conclusion, sha=PARENT_SHA))
    ticks = iter([0, TIP_RUN_GRACE_SECONDS - 1, TIP_RUN_GRACE_SECONDS])
    slept: list[float] = []
    with patch(
        "repomatic.github.ci_status.read_ci_status",
        side_effect=[earlier] * 3 + [AssertionError("polled past the grace")],
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=10,
                sleep=slept.append,
                clock=lambda: next(ticks),
            )
        )
    assert len(seen) == 3
    assert slept == [10, 10]
    assert bool(seen[-1][0].blocking) is (conclusion == "failure")


def test_watch_lets_a_tip_run_within_the_grace_replace_an_earlier_failure():
    """A run that reaches the tip before the grace passed replaces the red."""
    failed_before = _status(_tests_run("failure", sha=PARENT_SHA))
    polls = iter([failed_before, failed_before, _status(_tests_run("success"))])
    ticks = iter([0, TIP_RUN_GRACE_SECONDS - 1])
    with patch(
        "repomatic.github.ci_status.read_ci_status", side_effect=lambda *a: next(polls)
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=10,
                sleep=lambda delay: None,
                clock=lambda: next(ticks),
            )
        )
    assert len(seen) == 3
    assert not seen[-1][0].blocking
    assert seen[-1][0].runs_on_tip


def test_watch_gives_a_new_tip_the_whole_grace():
    """A push during the watch starts the wait for a run on its own tip again."""
    earlier = _tests_run("success", sha=PARENT_SHA)
    polls = [
        _status(earlier),
        _status(earlier, tip=STALE_SHA),
        _status(earlier, tip=STALE_SHA),
        AssertionError("polled past the grace"),
    ]
    ticks = iter([0, TIP_RUN_GRACE_SECONDS, 2 * TIP_RUN_GRACE_SECONDS])
    with patch("repomatic.github.ci_status.read_ci_status", side_effect=polls):
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=10,
                sleep=lambda delay: None,
                clock=lambda: next(ticks),
            )
        )
    assert [status.tip_sha for status, _changed in seen] == [
        TIP_SHA,
        STALE_SHA,
        STALE_SHA,
    ]


def test_watch_until_change_stops_at_the_first_new_verdict():
    """A re-armed watcher wakes once per event and never sleeps past it."""
    polls = iter([_status(_tests_run(""))])
    with patch(
        "repomatic.github.ci_status.read_ci_status", side_effect=lambda *a: next(polls)
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=10,
                until_change=True,
                sleep=lambda delay: pytest.fail("slept after a change"),
            )
        )
    assert len(seen) == 1


def _run_with_jobs(*conclusions: str) -> RunStatus:
    """A Tests run of the tip, one required job per conclusion, `""` running."""
    return RunStatus(
        workflow="🔬 Tests",
        run_id=1,
        head_sha=TIP_SHA,
        status="in_progress",
        conclusion="",
        jobs=tuple(
            job(f"✅ {name}", outcome, "completed" if outcome else "in_progress")
            for name, outcome in zip("abc", conclusions)
        ),
    )


def test_watch_until_change_waits_through_a_failure_it_already_reported():
    """A re-armed watcher does not wake again on a red job the state file holds.

    The first wake reported the failure. Ending every later tick on it at once
    turns a watch re-armed on each wake into a busy loop.
    """
    state = WatchState()
    state.record(_status(_run_with_jobs("failure", "")))
    polls = iter([
        _status(_run_with_jobs("failure", "")),
        _status(_run_with_jobs("failure", "failure")),
    ])
    slept: list[float] = []
    with patch(
        "repomatic.github.ci_status.read_ci_status", side_effect=lambda *a: next(polls)
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=state,
                interval=10,
                until_change=True,
                sleep=slept.append,
            )
        )
    assert len(seen) == 2
    assert slept == [10]
    assert [run.verdict for run in seen[1][1]] == ["2 required job(s) failed"]


def test_watch_gives_up_at_the_timeout():
    """A watch with a timeout ends once the clock passes it, whatever the state."""
    polls = iter([_status(_tests_run("")), _status(_tests_run(""))])
    ticks = iter([0, 40, 70])
    with patch(
        "repomatic.github.ci_status.read_ci_status", side_effect=lambda *a: next(polls)
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=10,
                timeout=60,
                sleep=lambda delay: None,
                clock=lambda: next(ticks),
            )
        )
    assert len(seen) == 2


def test_watch_never_sleeps_past_the_timeout():
    """The last sleep shrinks to the time left, so a watch ends at its deadline."""
    polls = iter([_status(_tests_run(""))] * 3)
    ticks = iter([0, 0, 60, 90])
    slept: list[float] = []
    with patch(
        "repomatic.github.ci_status.read_ci_status", side_effect=lambda *a: next(polls)
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=60,
                timeout=90,
                sleep=slept.append,
                clock=lambda: next(ticks),
            )
        )
    assert len(seen) == 3
    assert slept == [60, 30]


GATEWAY_TIMEOUT = (
    "HTTP 504: We couldn't respond to your request in time. Sorry about that."
    " Please try resubmitting your request and contact us if the problem"
    " persists. (https://api.github.com/repos/kiwi/orchard/actions/runs/1/jobs"
    "?per_page=100)"
)
"""What `gh run view` prints when GitHub times out on the jobs of a run."""


@pytest.mark.parametrize(
    "stderr",
    (
        pytest.param(GATEWAY_TIMEOUT, id="server-error"),
        pytest.param(
            "stream error: stream ID 5; CANCEL; received from peer",
            id="stream-cancelled",
        ),
        pytest.param(
            'failed to get run: Get "https://api.github.com/repos/kiwi/orchard'
            '/actions/runs/1": net/http: TLS handshake timeout',
            id="tls-handshake-timeout",
        ),
        pytest.param(
            'Get "https://api.github.com/repos/kiwi/orchard/actions/runs?per_page=100":'
            " read tcp 192.0.2.7:63530->192.0.2.80:443: read: connection reset by"
            " peer",
            id="connection-reset",
        ),
        pytest.param(
            'failed to get run: Get "https://api.github.com/repos/kiwi/orchard'
            '/actions/runs/1": dial tcp 192.0.2.80:443: connect: network is down',
            id="network-down",
        ),
        pytest.param(
            'Get "https://api.github.com/repos/kiwi/orchard/commits?sha=main&per_page=10":'
            " dial tcp 192.0.2.80:443: connect: network is unreachable",
            id="network-unreachable",
        ),
        pytest.param(
            'failed to get run: Get "https://api.github.com/repos/kiwi/orchard'
            '/actions/runs/1": dial tcp 192.0.2.80:443: connect: no route to host',
            id="no-route",
        ),
        pytest.param(
            'Get "https://api.github.com/repos/kiwi/orchard/commits?sha=main&per_page=10":'
            " dial tcp 192.0.2.80:443: i/o timeout",
            id="dial-timeout",
        ),
    ),
)
def test_watch_skips_a_poll_that_fails_transiently(stderr, caplog):
    """A transient read failure costs its poll alone: the watch ends as usual."""
    slept: list[float] = []
    with (
        patch(
            "repomatic.github.ci_status.read_ci_status",
            side_effect=[GhCommandError(stderr), _status(_tests_run("success"))],
        ) as mock,
        caplog.at_level("WARNING"),
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=30,
                sleep=slept.append,
            )
        )
    assert mock.call_count == 2
    assert slept == [30]
    assert [status.settled for status, _changed in seen] == [True]
    assert f"(1/{FAILED_POLL_LIMIT} failed polls in a row)" in caplog.text


def test_watch_ends_after_too_many_failed_polls_in_a_row():
    """A fault that lasts the whole bound ends the watch with its error."""
    slept: list[float] = []
    with (
        patch(
            "repomatic.github.ci_status.read_ci_status",
            side_effect=[
                GhCommandError(GATEWAY_TIMEOUT) for _ in range(FAILED_POLL_LIMIT)
            ],
        ) as mock,
        pytest.raises(GhCommandError, match="HTTP 504"),
    ):
        list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=30,
                sleep=slept.append,
            )
        )
    assert mock.call_count == FAILED_POLL_LIMIT
    assert slept == [30] * (FAILED_POLL_LIMIT - 1)


def test_watch_counts_only_the_failed_polls_in_a_row():
    """A poll that reads resets the count, so scattered faults never end a watch."""
    faults = [GhCommandError(GATEWAY_TIMEOUT) for _ in range(FAILED_POLL_LIMIT - 1)]
    polls = [*faults, _status(_tests_run("")), *faults, _status(_tests_run("success"))]
    with patch("repomatic.github.ci_status.read_ci_status", side_effect=polls) as mock:
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=30,
                sleep=lambda delay: None,
            )
        )
    assert mock.call_count == len(polls)
    assert [status.settled for status, _changed in seen] == [False, True]


@pytest.mark.parametrize(
    ("reset_wait", "pause"),
    (
        pytest.param(600.0, 600, id="primary-limit"),
        pytest.param(5.0, 30, id="reset-within-the-interval"),
        pytest.param(0.0, 30, id="reset-passed"),
    ),
)
def test_watch_waits_out_a_rate_limit(reset_wait, pause, caplog):
    """A rate limit never ends the watch: it polls again once GitHub lifts it."""
    limited = [GhCommandError(RATE_LIMITED) for _ in range(FAILED_POLL_LIMIT + 1)]
    slept: list[float] = []
    with (
        patch(
            "repomatic.github.ci_status.read_ci_status",
            side_effect=[*limited, _status(_tests_run("success"))],
        ) as mock,
        patch("repomatic.github.ci_status.rate_limit_wait", return_value=reset_wait),
        caplog.at_level("WARNING"),
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=30,
                sleep=slept.append,
            )
        )
    assert mock.call_count == FAILED_POLL_LIMIT + 2
    assert slept == [pause] * (FAILED_POLL_LIMIT + 1)
    assert [status.settled for status, _changed in seen] == [True]
    assert f"polling again in {pause} seconds" in caplog.text
    assert "failed polls in a row" not in caplog.text


def test_watch_backs_off_a_rate_limit_with_no_reset_time(caplog):
    """Each refusal doubles the wait up to its cap, and a poll that reads resets it."""
    polls = [
        *[GhCommandError(RATE_LIMITED) for _ in range(6)],
        _status(_tests_run("")),
        *[GhCommandError(RATE_LIMITED) for _ in range(2)],
        _status(_tests_run("success")),
    ]
    slept: list[float] = []
    with (
        patch("repomatic.github.ci_status.read_ci_status", side_effect=polls) as mock,
        patch("repomatic.github.ci_status.rate_limit_wait", return_value=None),
        caplog.at_level("WARNING"),
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=30,
                sleep=slept.append,
            )
        )
    first, cap = RATE_LIMIT_RETRY_SECONDS, RATE_LIMIT_MAX_RETRY_SECONDS
    assert mock.call_count == len(polls)
    assert slept[:6] == [first, 2 * first, 4 * first, 8 * first, cap, cap]
    assert slept[6:] == [30, first, 2 * first]
    assert [status.settled for status, _changed in seen] == [False, True]
    assert f"polling again in {cap} seconds" in caplog.text
    assert "failed polls in a row" not in caplog.text


def test_watch_waits_out_a_rate_limit_no_longer_than_the_timeout():
    """A rate limit that outlasts the timeout ends the watch with its error."""
    ticks = iter([0, 10, 70])
    slept: list[float] = []
    with (
        patch(
            "repomatic.github.ci_status.read_ci_status",
            side_effect=[GhCommandError(RATE_LIMITED) for _ in range(2)],
        ) as mock,
        patch("repomatic.github.ci_status.rate_limit_wait", return_value=600.0),
        pytest.raises(GhCommandError, match="rate limit exceeded"),
    ):
        list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=30,
                timeout=60,
                sleep=slept.append,
                clock=lambda: next(ticks),
            )
        )
    assert mock.call_count == 2
    assert slept == [50]


def test_watch_stops_reading_a_run_it_keeps_failing_to_read(caplog):
    """A run GitHub keeps failing to serve is dropped: the rest end the watch."""
    calls: list[list[str]] = []

    def poll(names, branch):
        calls.append(list(names))
        return CIStatus(
            branch=branch,
            tip_sha=TIP_SHA,
            runs=[_tests_run("success")],
            unreadable={"lint.yaml": BAD_GATEWAY} if "lint.yaml" in names else {},
        )

    with (
        patch("repomatic.github.ci_status.read_ci_status", side_effect=poll),
        caplog.at_level("WARNING"),
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml", "lint.yaml"],
                "main",
                state=WatchState(),
                interval=30,
                sleep=lambda delay: None,
            )
        )
    assert calls == [["tests.yaml", "lint.yaml"]] * FAILED_POLL_LIMIT
    assert seen[-1][0].unreadable == {"lint.yaml": BAD_GATEWAY}
    assert f"(1/{FAILED_POLL_LIMIT} failed polls in a row)" in caplog.text
    assert (
        "Stop reading lint.yaml: its run stayed unreadable for"
        f" {FAILED_POLL_LIMIT} polls in a row: {BAD_GATEWAY}"
    ) in caplog.text


def test_watch_counts_only_the_failed_reads_of_a_run_in_a_row(caplog):
    """A run that reads again resets its count, so scattered faults drop nothing."""

    def unreadable_lint() -> CIStatus:
        status = _status(_tests_run(""))
        status.unreadable["lint.yaml"] = BAD_GATEWAY
        return status

    faults = [unreadable_lint() for _ in range(FAILED_POLL_LIMIT - 1)]
    polls = [*faults, _status(_tests_run(""))]
    polls += [unreadable_lint() for _ in range(FAILED_POLL_LIMIT - 1)]
    polls.append(_status(_tests_run("success")))
    with (
        patch("repomatic.github.ci_status.read_ci_status", side_effect=polls) as mock,
        caplog.at_level("WARNING"),
    ):
        seen = list(
            watch_ci_status(
                ["tests.yaml", "lint.yaml"],
                "main",
                state=WatchState(),
                interval=30,
                sleep=lambda delay: None,
            )
        )
    assert mock.call_count == len(polls)
    assert seen[-1][0].unreadable == {}
    assert "Stop reading" not in caplog.text


def test_watch_ends_once_it_stops_reading_the_only_run_on_the_tip():
    """The run it stops reading can be the run of the tip, so it waits no more.

    The run left reads on an earlier commit, as a `paths:` filter leaves it.
    """
    slept: list[float] = []

    def poll(names, branch):
        return CIStatus(
            branch=branch,
            tip_sha=TIP_SHA,
            runs=[_tests_run("success", sha=PARENT_SHA)],
            unreadable={"docs.yaml": BAD_GATEWAY} if "docs.yaml" in names else {},
        )

    def sleep(delay):
        slept.append(delay)
        assert len(slept) < 2 * FAILED_POLL_LIMIT, "the watch never ended"

    with patch("repomatic.github.ci_status.read_ci_status", side_effect=poll):
        seen = list(
            watch_ci_status(
                ["tests.yaml", "docs.yaml"],
                "main",
                state=WatchState(),
                interval=30,
                sleep=sleep,
            )
        )
    assert len(seen) == FAILED_POLL_LIMIT
    assert seen[-1][0].unreadable == {"docs.yaml": BAD_GATEWAY}


@pytest.mark.parametrize(
    "stderr",
    (
        pytest.param(
            "HTTP 404: Not Found"
            " (https://api.github.com/repos/kiwi/orchard/actions/runs/1)",
            id="not-found",
        ),
        pytest.param(
            "HTTP 403: Resource not accessible by integration"
            " (https://api.github.com/repos/kiwi/orchard/actions/runs/1)",
            id="forbidden",
        ),
    ),
)
def test_watch_ends_at_once_on_a_client_error(stderr):
    """A client error gets the same answer on every poll, so the first one ends it."""
    with (
        patch(
            "repomatic.github.ci_status.read_ci_status",
            side_effect=[GhCommandError(stderr)],
        ) as mock,
        pytest.raises(GhCommandError) as excinfo,
    ):
        list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=30,
                sleep=lambda delay: pytest.fail("slept after a client error"),
            )
        )
    assert mock.call_count == 1
    assert excinfo.value.stderr == stderr


def test_watch_raises_at_the_timeout_when_no_poll_read():
    """A watch whose every poll failed has no status to end on, only the error."""
    ticks = iter([0, 40, 70])
    slept: list[float] = []
    with (
        patch(
            "repomatic.github.ci_status.read_ci_status",
            side_effect=[GhCommandError(GATEWAY_TIMEOUT) for _ in range(2)],
        ) as mock,
        pytest.raises(GhCommandError, match="HTTP 504"),
    ):
        list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=30,
                timeout=60,
                sleep=slept.append,
                clock=lambda: next(ticks),
            )
        )
    assert mock.call_count == 2
    assert slept == [20]


def test_watch_ends_on_the_last_status_read_at_the_timeout():
    """A timeout right after a failed poll ends the watch on the poll before it."""
    ticks = iter([0, 10, 70])
    slept: list[float] = []
    with patch(
        "repomatic.github.ci_status.read_ci_status",
        side_effect=[_status(_tests_run("")), GhCommandError(GATEWAY_TIMEOUT)],
    ) as mock:
        seen = list(
            watch_ci_status(
                ["tests.yaml"],
                "main",
                state=WatchState(),
                interval=30,
                timeout=60,
                sleep=slept.append,
                clock=lambda: next(ticks),
            )
        )
    assert mock.call_count == 2
    assert slept == [30]
    assert [status.settled for status, _changed in seen] == [False]


def test_ci_status_command_waits_and_prints_each_change(tmp_path):
    """Under --wait the command prints the changes, then the table of the last poll."""
    polls = iter([_status(_tests_run("")), _status(_tests_run("success"))])
    slept: list[float] = []
    with (
        patch("repomatic.cli.ci.monitored_workflows", return_value=["tests.yaml"]),
        patch(
            "repomatic.github.ci_status.read_ci_status",
            side_effect=lambda *a: next(polls),
        ),
        patch(
            "repomatic.cli.ci.watch_ci_status",
            partial(watch_ci_status, sleep=slept.append),
        ),
    ):
        result = CliRunner().invoke(
            repomatic,
            [
                "ci-status",
                "--wait",
                "--interval",
                "5",
                "--state-file",
                str(tmp_path / "s"),
            ],
        )
    assert result.exit_code == 0, result.output
    assert f"⏱ 🔬 Tests ({TIP_SHA[:8]}): 1 job(s) still running" in result.output
    assert f"⏱ 🔬 Tests ({TIP_SHA[:8]}): green" in result.output
    assert slept == [5]
    assert (tmp_path / "s").is_file()


def test_ci_status_command_waits_through_a_server_error():
    """One GitHub timeout under --wait costs a poll, not the exit code."""
    slept: list[float] = []
    with (
        patch("repomatic.cli.ci.monitored_workflows", return_value=["tests.yaml"]),
        patch(
            "repomatic.github.ci_status.read_ci_status",
            side_effect=[
                GhCommandError(GATEWAY_TIMEOUT),
                _status(_tests_run("success")),
            ],
        ),
        patch(
            "repomatic.cli.ci.watch_ci_status",
            partial(watch_ci_status, sleep=slept.append),
        ),
    ):
        result = CliRunner().invoke(
            repomatic, ["ci-status", "--wait", "--interval", "5"]
        )
    assert result.exit_code == 0, result.output
    assert f"⏱ 🔬 Tests ({TIP_SHA[:8]}): green" in result.output
    assert slept == [5]


@pytest.mark.parametrize(
    "runs",
    (
        pytest.param([_tests_run("success")], id="beside-a-run"),
        pytest.param([], id="alone"),
    ),
)
def test_ci_status_command_reports_a_run_it_cannot_read(runs):
    """An unreadable run gets a warning line, and alone it is not fatal.

    No run is listed when it is alone, so no line says that every run listed
    belongs to an earlier commit.
    """
    status = CIStatus(
        branch="main",
        tip_sha=TIP_SHA,
        runs=runs,
        unreadable={"lint.yaml": BAD_GATEWAY},
    )
    with (
        patch(
            "repomatic.cli.ci.monitored_workflows",
            return_value=["tests.yaml", "lint.yaml"],
        ),
        patch("repomatic.cli.ci.read_ci_status", return_value=status),
    ):
        result = CliRunner().invoke(repomatic, ["ci-status"])
    assert result.exit_code == 0, result.output
    assert f"⚠ lint.yaml: cannot read its run: {BAD_GATEWAY}" in result.output
    assert "No run found" not in result.output
    assert "no run on the tip" not in result.output


def test_ci_status_command_writes_the_failed_logs(tmp_path):
    """--failed-logs names each file it wrote."""
    failed = RunStatus(
        workflow="🔬 Tests",
        run_id=7,
        head_sha=TIP_SHA,
        status="completed",
        conclusion="failure",
        jobs=(JobStatus("✅ a", "completed", "failure", job_id=5),),
    )
    with (
        patch("repomatic.cli.ci.monitored_workflows", return_value=["tests.yaml"]),
        patch("repomatic.cli.ci.read_ci_status", return_value=_status(failed)),
        patch("repomatic.github.ci_status.job_log", return_value="boom\n"),
    ):
        result = CliRunner().invoke(
            repomatic, ["ci-status", "--no-fatal", "--failed-logs", str(tmp_path)]
        )
    assert result.exit_code == 0, result.output
    log = tmp_path / "Tests--a.log"
    assert f"📄 {log}" in result.output
    assert log.read_text(encoding="UTF-8") == "boom\n"


@pytest.mark.parametrize(
    ("status", "expected"),
    (
        pytest.param(
            CIStatus(branch="main", tip_sha=TIP_SHA, runs=[]),
            ["No run found on 'main' for: tests.yaml."],
            id="no-run",
        ),
        pytest.param(
            _status(_tests_run("", sha=PARENT_SHA)),
            [
                (
                    f"… no run on the tip of 'main' ({TIP_SHA[:8]}) yet: every run"
                    " above belongs to an earlier commit."
                ),
                "… some runs have not settled yet.",
            ],
            id="tip-not-run-yet",
        ),
        # A run GitHub has yet to give a job holds no job to call unsettled.
        pytest.param(
            _status(_run_with_jobs()),
            ["not started", "… some runs have not settled yet."],
            id="tip-not-started",
        ),
    ),
)
def test_ci_status_command_says_what_it_has_no_result_for(status, expected):
    """Each state with no result yet is reported, and the command exits clean."""
    with (
        patch("repomatic.cli.ci.monitored_workflows", return_value=["tests.yaml"]),
        patch("repomatic.cli.ci.read_ci_status", return_value=status),
    ):
        result = CliRunner().invoke(repomatic, ["ci-status"])
    assert result.exit_code == 0, result.output
    for line in expected:
        assert line in result.output


@pytest.mark.parametrize(
    ("automation_prs", "release_pr", "expected"),
    (
        pytest.param(
            [
                {
                    "number": 12,
                    "headRefName": "sync-uv-lock",
                    "baseRefName": "main",
                    "title": "Sync `uv.lock`",
                    "changedFiles": 1,
                    "additions": 4,
                    "deletions": 4,
                    "url": "https://example.test/pull/12",
                    "behindBy": 3,
                }
            ],
            {
                "number": 13,
                "title": "Release v1.2.3",
                "url": "https://example.test/pull/13",
                "isDraft": True,
                "headRefOid": "feedfacefeedface",
                "behindBy": 0,
            },
            [
                (
                    "🔀 #12 sync-uv-lock: Sync `uv.lock` (1 file(s), +4/-4, 3"
                    " commit(s) behind main) https://example.test/pull/12"
                ),
                (
                    "🚀 Release PR #13 (draft): Release v1.2.3, head feedface, 0"
                    " commit(s) behind main. https://example.test/pull/13"
                ),
            ],
            id="open",
        ),
        pytest.param(
            [],
            None,
            [
                "No automation pull request is open.",
                "No release pull request is open on 'prepare-release'.",
            ],
            id="none-open",
        ),
    ),
)
def test_ci_status_command_reports_the_automation_and_release_prs(
    automation_prs, release_pr, expected
):
    """The extra reads print one line per automation PR, and one for the release PR."""
    with (
        patch("repomatic.cli.ci.monitored_workflows", return_value=["tests.yaml"]),
        patch(
            "repomatic.cli.ci.read_ci_status",
            return_value=_status(_tests_run("success")),
        ),
        patch("repomatic.cli.ci.list_automation_prs", return_value=automation_prs),
        patch("repomatic.cli.ci.release_pr_status", return_value=release_pr),
    ):
        result = CliRunner().invoke(
            repomatic, ["ci-status", "--automation-prs", "--release-pr"]
        )
    assert result.exit_code == 0, result.output
    for line in expected:
        assert line in result.output
