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

"""Tests for the setup guide issue lifecycle and step rendering.

The setup guide fans out to the GitHub and PyPI APIs: the PAT permission
probe, the repository-settings checks, and an org-type lookup. Every seam is
patched here through `_offline_setup_guide`, so the suite runs offline
and fast while the real issue-body assembly (template rendering, per-step
collapse state, and the close/keep-open decision) stays under test.
"""

from __future__ import annotations

import json
import re
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from repomatic.checks import CheckResult
from repomatic.cli.main import repomatic as repomatic_cli
from repomatic.config import Config, LintRepoConfig
from repomatic.github.gh import GhCommandError
from repomatic.github.issue import manage_issue_lifecycle
from repomatic.lint_repo.context import LintContext
from repomatic.lint_repo.settings import REPOSITORY_FEATURES
from repomatic.setup_guide import CANNOT_VERIFY, SETUP_STEPS
from repomatic.templating import PrTemplate
from tests.conftest import PLAN_WITHOUT_RULESETS_403, pat_results

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Generator
    from unittest.mock import MagicMock

    from repomatic.github.token import PatPermissionResults

# A neutral slug fed through GITHUB_REPOSITORY so Metadata resolves the repo
# from the environment (no `gh repo view` call) while the body still renders
# real repository links.
REPO_SLUG = "orchard/papaya"

MISSING_ALERTS_PAT = pat_results(
    vulnerability_alerts=(
        False,
        (
            "Token lacks 'Dependabot alerts: Read-only' permission."
            " Update the PAT to include this permission."
        ),
    )
)
"""A PAT passing every probe but the Dependabot-alerts one."""


@contextmanager
def _offline_setup_guide(
    *,
    pat: PatPermissionResults | None = None,
    scope_ok: CheckResult | None = None,
    branch_ok: CheckResult | None = None,
    immutable_ok: CheckResult | None = None,
    fork_pr_ok: CheckResult | None = None,
    sha_pinning_ok: CheckResult | None = None,
    secret_scanning_ok: CheckResult | None = None,
    pr_policy_ok: CheckResult | None = None,
    features_ok: list[CheckResult] | None = None,
    pypi_ok: CheckResult | None = None,
    pages_ok: CheckResult | None = None,
    owner_type: str = "User",
    private: bool = False,
    plan_without_rulesets: bool = False,
) -> Generator[tuple[MagicMock, list[str]], None, None]:
    """Patch every network seam `manage_setup_guide` reaches.

    Each check passes by default, so the issue closes unless an argument
    overrides one seam to exercise its failure branch. Yields the captured
    `manage_issue_lifecycle` mock plus the list of issue bodies it received,
    so callers can assert on both the lifecycle decision and the rendered
    markdown.

    :param pat: Result of the PAT permission probe (defaults to all checks
        passing).
    :param scope_ok: Return of the PAT repository-scope check.
    :param branch_ok: Return of the branch-ruleset check.
    :param immutable_ok: Return of the immutable-releases check.
    :param fork_pr_ok: Return of the fork-PR approval-policy check.
    :param sha_pinning_ok: Return of the SHA-pinning-required check.
    :param secret_scanning_ok: Return of the secret scanning check.
    :param pr_policy_ok: Return of the pull request creation policy check.
    :param features_ok: Results of the repository features check, one per
        setting.
    :param pypi_ok: Return of the PyPI Trusted Publisher check.
    :param pages_ok: Return of the Pages deployment-source check.
    :param owner_type: Owner `type` of the repository object the context reads.
    :param private: Whether the repository object reads as private.
    :param plan_without_rulesets: Answer the rulesets read with the `403` of a
        plan that gives a private repository no rulesets.
    """
    if pat is None:
        pat = pat_results()
    if scope_ok is None:
        scope_ok = CheckResult(
            True, "PAT scope: no access to other repositories (3 probed)."
        )
    if branch_ok is None:
        branch_ok = CheckResult(True, "Active branch rulesets found: main.")
    if immutable_ok is None:
        immutable_ok = CheckResult(True, "Immutable releases enabled.")
    if fork_pr_ok is None:
        fork_pr_ok = CheckResult(True, "Fork PR approval is required.")
    if sha_pinning_ok is None:
        sha_pinning_ok = CheckResult(True, "SHA pinning required: enabled.")
    if secret_scanning_ok is None:
        secret_scanning_ok = CheckResult(True, "Push protection is enabled.")
    if pr_policy_ok is None:
        pr_policy_ok = CheckResult(True, "Only collaborators can open a pull request.")
    if features_ok is None:
        features_ok = [CheckResult(True, "Wikis: off.")]
    if pypi_ok is None:
        pypi_ok = CheckResult(True, "Trusted publisher is configured.")
    if pages_ok is None:
        pages_ok = CheckResult(True, "Pages deployment source is GitHub Actions.")
    bodies: list[str] = []
    with ExitStack() as stack:
        enter = stack.enter_context
        enter(patch("repomatic.github.token.validate_gh_token_env"))
        enter(
            patch(
                "repomatic.lint_repo.context.check_all_pat_permissions",
                return_value=pat,
            )
        )
        enter(
            patch(
                "repomatic.lint_repo.context.check_pat_repository_scope",
                return_value=scope_ok,
            )
        )
        enter(
            patch(
                "repomatic.setup_guide.check_branch_ruleset_on_default",
                return_value=branch_ok,
            )
        )
        enter(
            patch(
                "repomatic.setup_guide.check_immutable_releases",
                return_value=immutable_ok,
            )
        )
        enter(
            patch(
                "repomatic.setup_guide.check_fork_pr_approval_policy",
                return_value=fork_pr_ok,
            )
        )
        enter(
            patch(
                "repomatic.setup_guide.check_sha_pinning_required",
                return_value=sha_pinning_ok,
            )
        )
        enter(
            patch(
                "repomatic.setup_guide.check_secret_scanning",
                return_value=secret_scanning_ok,
            )
        )
        enter(
            patch(
                "repomatic.setup_guide.check_pull_request_creation_policy",
                return_value=pr_policy_ok,
            )
        )
        enter(
            patch(
                "repomatic.setup_guide.check_repository_features",
                return_value=features_ok,
            )
        )
        enter(
            patch(
                "repomatic.setup_guide.check_pypi_trusted_publisher",
                return_value=pypi_ok,
            )
        )
        enter(
            patch(
                "repomatic.setup_guide.check_pages_deployment_source",
                return_value=pages_ok,
            )
        )

        # The remote reads the guide makes itself. The repository object: its
        # owner type decides the organization tip, and its visibility the
        # steps a private repository cannot do. And the rulesets.
        def answer(args: list[str], **_kwargs: object) -> dict[str, object]:
            if plan_without_rulesets and f"repos/{REPO_SLUG}/rulesets" in args:
                raise GhCommandError(PLAN_WITHOUT_RULESETS_403)
            return {"owner": {"type": owner_type}, "private": private}

        enter(patch("repomatic.lint_repo.context.gh_json", side_effect=answer))
        lifecycle = enter(patch("repomatic.setup_guide.manage_issue_lifecycle"))
        lifecycle.side_effect = lambda **kw: bodies.append(kw["body"])
        yield lifecycle, bodies


FULLY_CONFIGURED = {
    "HAS_CLOUDFLARE_API_TOKEN": "true",
}
"""Secrets a fully-configured repository holds, beyond what `_invoke` sets.

These tests run against this repository's own `pyproject.toml`, which declares
`site.deploy = "cloudflare-workers"` while it dogfoods that lane, and compiles
binaries. So the Cloudflare and VirusTotal steps apply to them. A test of what
closes the issue, or holds it open, passes this mapping and
`--has-virustotal-key`. Without them the issue stays open whatever the test
changes.
"""


def _invoke(args: list[str], env: dict[str, str] | None = None):
    """Invoke the setup-guide CLI with GITHUB_REPOSITORY and no ambient PAT.

    Pre-setting GITHUB_REPOSITORY keeps Metadata offline; clearing
    REPOMATIC_PAT makes the `--has-pat` auto-detection deterministic.
    """
    full_env = {"GITHUB_REPOSITORY": REPO_SLUG, "REPOMATIC_PAT": "", **(env or {})}
    return CliRunner(env=full_env).invoke(repomatic_cli, args)


def test_setup_guide_no_pat_opens_setup_issue():
    """When no PAT is configured, the setup issue opens."""
    with _offline_setup_guide() as (lifecycle, _bodies):
        result = _invoke(["setup-guide", "--has-virustotal-key"], env=FULLY_CONFIGURED)
    assert result.exit_code == 0
    assert lifecycle.call_count == 1
    setup_kwargs = lifecycle.call_args_list[0][1]
    assert setup_kwargs["has_issues"] is True
    assert setup_kwargs["labels"] == ["🤖 ci"]
    assert setup_kwargs["title"] == "Repomatic setup guide"


def test_setup_guide_pat_without_repo_keeps_issue_open():
    """A PAT with no repository to read cannot verify the settings."""
    with _offline_setup_guide() as (lifecycle, _bodies):
        result = _invoke(
            ["setup-guide", "--has-pat", "--has-virustotal-key"],
            # `--repo` reads this variable, so leaving the flag out is not enough.
            env={**FULLY_CONFIGURED, "GITHUB_REPOSITORY": ""},
        )
    assert result.exit_code == 0
    assert lifecycle.call_count == 1
    assert lifecycle.call_args_list[0][1]["has_issues"] is True


def test_setup_guide_body_contains_template():
    """The setup body carries the token step's own content, not just its title.

    Anchored on the secret name and on a row of the permission table, the two
    things that step exists to convey. It used to assert on a sentence of
    navigation prose, which made trimming the step read as a regression.
    """
    with _offline_setup_guide() as (_lifecycle, bodies):
        _invoke(["setup-guide"])
    content = bodies[0]
    assert "REPOMATIC_PAT" in content
    assert "Dependabot alerts" in content


@patch("repomatic.github.token.validate_gh_token_env")
@patch("repomatic.setup_guide.manage_issue_lifecycle")
def test_setup_guide_disabled_skips(mock_lifecycle, _mock_token, tmp_path, monkeypatch):
    """When setup-guide is disabled in config, the command exits without action."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text("[tool.repomatic]\nsetup-guide = false\n", encoding="UTF-8")
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    result = runner.invoke(repomatic_cli, ["setup-guide"])
    assert result.exit_code == 0
    mock_lifecycle.assert_not_called()


@pytest.mark.parametrize(
    ("branch_ok", "has_vt_key", "expected_has_issues"),
    (
        pytest.param(
            CheckResult(True, "Active branch rulesets found: main."),
            True,
            False,
            id="all-pass-closes",
        ),
        pytest.param(
            CheckResult(False, "No active branch rulesets found."),
            True,
            True,
            id="branch-missing-opens",
        ),
        pytest.param(
            CheckResult(True, "Active branch rulesets found: main."),
            False,
            True,
            id="vt-key-missing-opens",
        ),
        pytest.param(
            CheckResult(None, "Branch ruleset check: skipped (could not query)."),
            True,
            True,
            id="branch-indeterminate-opens",
        ),
    ),
)
def test_setup_guide_lifecycle_reflects_check_outcomes(
    branch_ok, has_vt_key, expected_has_issues
):
    """The issue closes only when every verifiable step passes.

    All checks pass by default, so the issue closes; a failing branch ruleset
    or a missing VirusTotal key (with Nuitka active in this repo) keeps it
    open. An indeterminate ruleset probe (an unreadable API) counts as
    incomplete too, so the step keeps prompting rather than quietly passing.
    """
    args = ["setup-guide", "--has-pat", "--repo", REPO_SLUG]
    if has_vt_key:
        args.append("--has-virustotal-key")
    with _offline_setup_guide(branch_ok=branch_ok) as (lifecycle, _bodies):
        result = _invoke(args, env=FULLY_CONFIGURED)
    assert result.exit_code == 0
    assert lifecycle.call_args_list[0][1]["has_issues"] is expected_has_issues


def test_setup_guide_pat_missing_permission_keeps_issue_open():
    """When PAT is configured but a permission is missing, the issue stays open."""
    with _offline_setup_guide(pat=MISSING_ALERTS_PAT) as (
        lifecycle,
        _bodies,
    ):
        result = _invoke(
            ["setup-guide", "--has-pat", "--repo", REPO_SLUG, "--has-virustotal-key"],
            env=FULLY_CONFIGURED,
        )
    assert result.exit_code == 0
    assert lifecycle.call_count == 1
    assert lifecycle.call_args_list[0][1]["has_issues"] is True


def test_setup_guide_pat_missing_permission_body_contains_warning():
    """When PAT has missing permissions, the issue body contains a warning section."""
    with _offline_setup_guide(pat=MISSING_ALERTS_PAT) as (
        _lifecycle,
        bodies,
    ):
        _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG])
    content = bodies[0]
    assert "missing some permissions" in content
    assert "Dependabot alerts" in content


def test_setup_guide_completed_step_collapsed():
    """Completed steps render as collapsed details blocks with a checkmark."""
    with _offline_setup_guide() as (_lifecycle, bodies):
        _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG])
    content = bodies[0]
    # Token step should be collapsed with checkmark.
    assert "<details>\n<summary>✅ <strong>Create and configure the token" in content
    # Branch step should be collapsed with checkmark.
    assert "<details>\n<summary>✅ <strong>Protect the main branch" in content


def test_setup_guide_incomplete_step_expanded():
    """Incomplete steps render as open details blocks with an error indicator."""
    with _offline_setup_guide() as (_lifecycle, bodies):
        _invoke(["setup-guide"])
    content = bodies[0]
    # Token step should be expanded with warning indicator.
    assert "<details open>" in content
    assert "❌" in content
    assert "<strong>Create and configure the token" in content


MISSING_ADMIN_PAT = pat_results(
    administration=(
        False,
        (
            "Token lacks 'Administration: Read-only' permission."
            " Update the PAT to include this permission."
        ),
    )
)
"""A PAT passing every probe but the Administration one."""

UNREADABLE = CheckResult(None, "Check skipped (could not query).")
"""What an Administration-scoped probe answers to a token without it."""


@pytest.mark.parametrize(
    ("title", "fork_pr_ok", "sha_pinning_ok"),
    (
        pytest.param(
            "Require approval for fork PR workflows", UNREADABLE, None, id="fork-pr"
        ),
        pytest.param(
            "Require SHA pinning for GitHub Actions", None, UNREADABLE, id="sha-pinning"
        ),
    ),
)
def test_setup_guide_unverifiable_step_renders_with_reason(
    title, fork_pr_ok, sha_pinning_ok
):
    """A check that could not run keeps its step, and says why.

    Both settings are read through Administration-scoped endpoints. Deleting
    the step on a 403 removed the only notice that the setting is unverified,
    and hid the token gap itself: a missing Administration permission has no
    other symptom. The step now renders indeterminate, naming what to fix.

    The seam left at `None` keeps its passing default, so each case exercises
    one unreadable probe beside one that resolved.
    """
    with _offline_setup_guide(fork_pr_ok=fork_pr_ok, sha_pinning_ok=sha_pinning_ok) as (
        _lifecycle,
        bodies,
    ):
        _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG])
    content = bodies[0]
    assert f"<summary>ℹ️ <strong>{title}</strong></summary>" in content
    assert "could not be verified" in content
    assert "**Administration: Read-only**" in content


def test_setup_guide_unverifiable_step_does_not_block_closing():
    """An unreadable probe leaves the issue closable.

    The reader cannot satisfy a check that never runs, so holding the issue
    open on it would be the same trap the PyPI publisher gate used to set.
    """
    with _offline_setup_guide(fork_pr_ok=UNREADABLE, sha_pinning_ok=UNREADABLE) as (
        lifecycle,
        _bodies,
    ):
        _invoke(
            [
                "setup-guide",
                "--has-pat",
                "--repo",
                REPO_SLUG,
                "--has-virustotal-key",
            ],
            env=FULLY_CONFIGURED,
        )
    assert lifecycle.call_args_list[0][1]["has_issues"] is False


@pytest.mark.parametrize(
    ("private", "plan_without_rulesets", "has_issues"),
    (
        pytest.param(True, True, False, id="private-on-a-plan-without-rulesets"),
        pytest.param(False, False, True, id="public-control"),
    ),
)
def test_setup_guide_leaves_out_what_a_private_repository_cannot_do(
    private, plan_without_rulesets, has_issues
):
    """Drop the ruleset and fork PR steps a private Free repository cannot do.

    Its plan holds no ruleset, and GitHub has no fork PR approval policy for a
    private repository: kept, the two steps would hold the issue open forever.
    The public control fails the same probes and stays open.
    """
    with _offline_setup_guide(
        branch_ok=CheckResult(False, "No active branch rulesets found."),
        fork_pr_ok=UNREADABLE,
        private=private,
        plan_without_rulesets=plan_without_rulesets,
    ) as (lifecycle, bodies):
        _invoke(
            [
                "setup-guide",
                "--has-pat",
                "--repo",
                REPO_SLUG,
                "--has-virustotal-key",
            ],
            env=FULLY_CONFIGURED,
        )
    assert lifecycle.call_args_list[0][1]["has_issues"] is has_issues
    (body,) = bodies
    assert ("Protect the main branch" in body) is has_issues
    assert ("Require approval for fork PR workflows" in body) is not private
    assert ("Enable Secret Protection and push protection" in body) is not private
    # A code project wants outside pull requests, public or private.
    assert "Restrict pull requests to collaborators" not in body


@pytest.mark.parametrize(
    ("seams", "has_issues"),
    (
        pytest.param({}, False, id="all-on-control"),
        pytest.param(
            {"fork_pr_ok": CheckResult(False, "Fork PR approval is not required.")},
            True,
            id="fork-pr",
        ),
        pytest.param(
            {"sha_pinning_ok": CheckResult(False, "SHA pinning is not required.")},
            True,
            id="sha-pinning",
        ),
        pytest.param(
            {"secret_scanning_ok": CheckResult(False, "Push protection is off.")},
            True,
            id="secret-scanning",
        ),
    ),
)
def test_setup_guide_disabled_setting_keeps_issue_open(seams, has_issues):
    """A readable probe reporting a setting off holds the issue open.

    The counterpart to the unreadable case above: here the reader *can* act, so
    the guide has to keep asking. Every other step passes, so the one setting
    turned off decides the outcome. The control closes the issue.
    """
    with _offline_setup_guide(**seams) as (lifecycle, _bodies):
        _invoke(
            ["setup-guide", "--has-pat", "--repo", REPO_SLUG, "--has-virustotal-key"],
            env=FULLY_CONFIGURED,
        )
    assert lifecycle.call_args_list[0][1]["has_issues"] is has_issues


GATE_EXEMPT_STEPS = {
    # A walkthrough with no settings API behind it: gating on it would wedge
    # the issue open forever, which is why it renders ❌ on every run.
    "Verify the setup",
    # Informational, per the gate comment in `manage_setup_guide`.
    "Enable immutable releases",
    # A recommendation: a project may want outside pull requests.
    "Restrict pull requests to collaborators",
    # A recommendation: a project may keep its wiki or its discussions.
    "Turn off wikis, projects and discussions, and delete merged branches",
    # Settings no API reaches, like the walkthrough above: it renders ❌ on
    # every run.
    "Turn off commit comments and close linked issues on merge",
}
"""Setup steps deliberately left out of the issue's close gate."""


def test_setup_guide_pull_request_policy_never_holds_the_issue_open():
    """On an awesome list, a policy open to anyone renders the step.

    The issue still closes: the step is a recommendation.
    """
    with _offline_setup_guide(
        pr_policy_ok=CheckResult(False, "Anyone can open a pull request.")
    ) as (lifecycle, bodies):
        _invoke(
            [
                "setup-guide",
                "--has-pat",
                "--repo",
                "orchard/awesome-papaya",
                "--has-virustotal-key",
            ],
            env=FULLY_CONFIGURED,
        )
    assert lifecycle.call_args_list[0][1]["has_issues"] is False
    assert "Restrict pull requests to collaborators" in bodies[0]


FEATURES_STEP = "Turn off wikis, projects and discussions, and delete merged branches"
"""Title of the step that applies the four feature settings in one command."""

MANUAL_SETTINGS_STEP = "Turn off commit comments and close linked issues on merge"
"""Title of the step for the two settings no API reaches."""


@pytest.mark.parametrize(
    ("features_ok", "summary"),
    (
        pytest.param(
            [CheckResult(True, "Wikis: off."), CheckResult(True, "Projects: off.")],
            f"<details>\n<summary>✅ <strong>{FEATURES_STEP}</strong>",
            id="all-recommended",
        ),
        pytest.param(
            [CheckResult(True, "Wikis: off."), CheckResult(False, "Projects: on.")],
            f"<details open>\n<summary>❌ <strong>{FEATURES_STEP}</strong>",
            id="one-to-change",
        ),
        pytest.param(
            [
                CheckResult(True, "Wikis: off."),
                CheckResult(None, "Automatically delete head branches check: skipped."),
            ],
            f"<details>\n<summary>ℹ️ <strong>{FEATURES_STEP}</strong>",
            id="one-unread",
        ),
    ),
)
def test_setup_guide_repository_features_never_holds_the_issue_open(
    features_ok, summary
):
    """The step folds the four settings into one state, and never gates closure.

    One setting to change opens the step, one that could not be read marks it
    unknown. The issue closes either way: the step is a recommendation.
    """
    with _offline_setup_guide(features_ok=features_ok) as (lifecycle, bodies):
        _invoke(
            ["setup-guide", "--has-pat", "--repo", REPO_SLUG, "--has-virustotal-key"],
            env=FULLY_CONFIGURED,
        )
    assert summary in bodies[0]
    assert lifecycle.call_args_list[0][1]["has_issues"] is False


def test_setup_guide_repository_features_command_sets_every_setting():
    """The one command writes each setting the check reads, in its wanted state."""
    with _offline_setup_guide() as (_lifecycle, bodies):
        _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG])
    prefix = f"gh api --method PATCH --silent repos/{REPO_SLUG} --field has_wiki="
    commands = [line for line in bodies[0].splitlines() if line.startswith(prefix)]
    assert len(commands) == 1
    for toggle in REPOSITORY_FEATURES:
        assert f"--field {toggle.field}={str(toggle.wanted).lower()}" in commands[0]


def test_setup_guide_asks_by_hand_for_the_settings_no_api_reaches():
    """The two settings with no API field render open on every run.

    Nothing can read them, so the step can never pass, and it never holds the
    issue open either.
    """
    with _offline_setup_guide() as (lifecycle, bodies):
        _invoke(
            ["setup-guide", "--has-pat", "--repo", REPO_SLUG, "--has-virustotal-key"],
            env=FULLY_CONFIGURED,
        )
    body = bodies[0]
    assert (
        f"<details open>\n<summary>❌ <strong>{MANUAL_SETTINGS_STEP}</strong>" in body
    )
    page = f"**[Settings → General](https://github.com/{REPO_SLUG}/settings)**"
    assert f"{page} → **Commits** → uncheck **Allow comments on individual" in body
    assert f"{page} → **Issues** → check **Auto-close issues with merged" in body
    assert lifecycle.call_args_list[0][1]["has_issues"] is False


def test_setup_guide_closing_run_writes_its_marks_into_the_issue():
    """The run that closes the guide first writes the body it rendered.

    Without that write, the closed issue keeps the marks of the last run that
    held it open: ❌ on each step that the closing run found done. A step that
    no API can confirm keeps its ❌, as on every other run.
    """
    listing = json.dumps([
        {
            "number": 1,
            "title": "Repomatic setup guide",
            "createdAt": "2026-01-01T00:00:00Z",
            "state": "OPEN",
        }
    ])
    calls: list[list[str]] = []
    written: list[str] = []

    def fake_gh(args: list[str], **_kwargs: object) -> str:
        calls.append(list(args))
        if args[:2] == ["issue", "list"]:
            return listing
        if args[:2] == ["issue", "edit"]:
            body_file = Path(args[args.index("--body-file") + 1])
            written.append(body_file.read_text(encoding="UTF-8"))
        return ""

    with (
        _offline_setup_guide() as (lifecycle, _bodies),
        patch("repomatic.github.gh.run_gh_command", side_effect=fake_gh),
        patch("repomatic.github.issue.run_gh_command", side_effect=fake_gh),
        patch("repomatic.github.threads.run_gh_command", side_effect=fake_gh),
        patch("repomatic.github.issue.Metadata"),
        patch("repomatic.github.issue.generate_pr_metadata_block", return_value=""),
    ):
        lifecycle.side_effect = manage_issue_lifecycle
        result = _invoke(
            ["setup-guide", "--has-pat", "--repo", REPO_SLUG, "--has-virustotal-key"],
            env=FULLY_CONFIGURED,
        )

    assert result.exit_code == 0, result.output
    assert [args[:3] for args in calls[2:]] == [
        ["issue", "edit", "1"],
        ["issue", "close", "1"],
    ]
    (body,) = written
    assert "<details>\n<summary>✅ <strong>Create and configure the token" in body
    assert "❌ <strong>Create and configure the token" not in body
    assert (
        f"<details open>\n<summary>❌ <strong>{MANUAL_SETTINGS_STEP}</strong>" in body
    )


def test_setup_guide_requests_administration_permission():
    """The token step asks for Administration, in the form and in the table."""
    with _offline_setup_guide() as (_lifecycle, bodies):
        _invoke(["setup-guide"])
    content = bodies[0]
    assert "administration=read" in content
    assert "**Administration**" in content


def test_setup_guide_names_the_pull_request_setting():
    """The token step names the setting a repository without the token needs.

    Without `REPOMATIC_PAT`, every job that opens a pull request uses
    `GITHUB_TOKEN`, and GitHub refuses that pull request while the setting is
    off. `GITHUB_TOKEN` cannot read the setting either, so the guide is where
    a reader learns of it.
    """
    with _offline_setup_guide() as (_lifecycle, bodies):
        _invoke(["setup-guide"])
    assert "Allow GitHub Actions to create and approve pull requests" in bodies[0]


def test_setup_guide_missing_administration_is_reported():
    """A PAT without Administration is named in the permission warning table."""
    with _offline_setup_guide(pat=MISSING_ADMIN_PAT) as (_lifecycle, bodies):
        _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG])
    content = bodies[0]
    assert "missing some permissions" in content
    assert "Administration: Read-only" in content


OVERSCOPED = CheckResult(
    False,
    "PAT also has access to orchard/cherry."
    " Limit it to this repository under 'Only select repositories'.",
)
"""What the scope probe answers for a PAT that covers another repository."""


@pytest.mark.parametrize(
    ("scope_ok", "expected_has_issues"),
    (
        pytest.param(OVERSCOPED, True, id="another-repository-answers"),
        pytest.param(None, False, id="every-probe-refused"),
        pytest.param(
            CheckResult(None, "PAT scope check: skipped (no other repos to probe)."),
            False,
            id="undecided",
        ),
    ),
)
def test_setup_guide_holds_open_on_a_pat_that_covers_another_repository(
    scope_ok, expected_has_issues
):
    """A PAT that covers another repository reopens the token step, and says why.

    The step asks for this repository and nothing else. An undecided probe
    closes the issue like a pass does, since the reader cannot act on it.
    `None` keeps the passing default of the seam.
    """
    with _offline_setup_guide(scope_ok=scope_ok) as (lifecycle, bodies):
        _invoke(
            ["setup-guide", "--has-pat", "--repo", REPO_SLUG, "--has-virustotal-key"],
            env=FULLY_CONFIGURED,
        )
    assert lifecycle.call_args_list[0][1]["has_issues"] is expected_has_issues
    content = bodies[0]
    reopened = "<details open>\n<summary>❌ <strong>Create and configure the token"
    assert (reopened in content) is expected_has_issues
    warned = f"> ⚠️ **Warning**: {OVERSCOPED.message}" in content
    assert warned is expected_has_issues


def test_setup_guide_scope_probe_needs_a_pat():
    """Without a PAT there is no token to probe, and the step says nothing of scope."""
    with (
        _offline_setup_guide() as (_lifecycle, bodies),
        patch("repomatic.lint_repo.context.check_pat_repository_scope") as probe,
    ):
        _invoke(["setup-guide", "--repo", REPO_SLUG])
    probe.assert_not_called()
    assert "⚠️ **Warning**: PAT" not in bodies[0]


PACKAGE_PYPROJECT = """\
[project]
name = "papaya"
version = "1.0.0"
"""
"""A plain PEP 621 project, which uv builds and publishes."""

VIRTUAL_PYPROJECT = """\
[project]
name = "papaya"
version = "1.0.0"

[tool.uv]
package = false
"""
"""A uv virtual project: same `[project] name`, nothing ever published."""


@pytest.mark.parametrize(
    ("pyproject", "step_rendered", "expected_has_issues"),
    (
        pytest.param(PACKAGE_PYPROJECT, True, True, id="package-renders-step"),
        pytest.param(VIRTUAL_PYPROJECT, False, False, id="virtual-project-skips-step"),
    ),
)
def test_setup_guide_pypi_step_gated_on_package_build(
    tmp_path, monkeypatch, pyproject, step_rendered, expected_has_issues
):
    """The Trusted Publisher step follows `is_python_package`, not `package_name`.

    Both projects below declare the same `[project] name`, so a gate reading
    that name alone cannot tell them apart. Only the first one is built and
    published, and only it should be asked to register a publisher.

    The lifecycle assertion is the point of the test. With the publisher check
    failing and every other check passing, the virtual project still closes its
    issue, where a `package_name` gate would hold it open forever: the name is
    set, so the gate keeps demanding provenance for an upload that no workflow
    in the repository can ever perform.
    """
    (tmp_path / "pyproject.toml").write_text(pyproject, encoding="UTF-8")
    monkeypatch.chdir(tmp_path)
    unregistered = CheckResult(False, "PyPI Trusted Publisher mismatch for 'papaya'.")
    with _offline_setup_guide(pypi_ok=unregistered) as (lifecycle, bodies):
        result = _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG])
    assert result.exit_code == 0
    assert ("Trusted Publisher" in bodies[0]) is step_rendered
    assert lifecycle.call_args_list[0][1]["has_issues"] is expected_has_issues


def test_setup_guide_virtual_project_skips_pypi_probe(tmp_path, monkeypatch):
    """A virtual project never reaches the PyPI API.

    The probe is skipped rather than run-and-ignored, so a repository that
    happens to share its `[project] name` with an unrelated PyPI project is
    never measured against that stranger's release.
    """
    (tmp_path / "pyproject.toml").write_text(VIRTUAL_PYPROJECT, encoding="UTF-8")
    monkeypatch.chdir(tmp_path)
    with (
        _offline_setup_guide() as (_lifecycle, _bodies),
        patch("repomatic.setup_guide.check_pypi_trusted_publisher") as probe,
    ):
        result = _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG])
    assert result.exit_code == 0
    probe.assert_not_called()


def test_setup_guide_pypi_step_names_the_canonical_project(tmp_path, monkeypatch):
    """The Trusted Publisher step names the project the way PyPI files it.

    PyPI normalizes a project name, so the settings page of `Fig_Tree` lives
    under `fig-tree`, and a pending publisher is registered under that name.
    """
    (tmp_path / "pyproject.toml").write_text(
        PACKAGE_PYPROJECT.replace('"papaya"', '"Fig_Tree"'), encoding="UTF-8"
    )
    monkeypatch.chdir(tmp_path)
    unregistered = CheckResult(False, "PyPI Trusted Publisher mismatch.")
    with _offline_setup_guide(pypi_ok=unregistered) as (_lifecycle, bodies):
        result = _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG])
    assert result.exit_code == 0
    assert "https://pypi.org/manage/project/fig-tree/settings/publishing/" in bodies[0]
    assert "**PyPI Project Name** set to `fig-tree`" in bodies[0]
    assert "`Fig_Tree`" not in bodies[0]


def test_setup_guide_nuitka_disabled_hides_vt_step(tmp_path, monkeypatch):
    """When Nuitka is disabled, the VT step is omitted from the setup guide."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        "[project]\nname = 'papaya'\nversion = '1.0'\n\n"
        "[tool.repomatic.nuitka]\nenabled = false\n",
        encoding="UTF-8",
    )
    monkeypatch.chdir(tmp_path)
    with _offline_setup_guide() as (lifecycle, bodies):
        result = _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG])
    assert result.exit_code == 0
    content = bodies[0]
    assert "VirusTotal" not in content
    # Issue closes without VT key when Nuitka is disabled.
    assert lifecycle.call_args_list[0][1]["has_issues"] is False


def test_setup_guide_vt_step_shown_when_nuitka_active():
    """When Nuitka is active, the VT step appears in the setup guide body."""
    with _offline_setup_guide() as (_lifecycle, bodies):
        _invoke(["setup-guide"])
    content = bodies[0]
    assert "VirusTotal" in content


PAGES_STEP = "Set GitHub Pages deployment source to GitHub Actions"
"""Title of the step only a GitHub Pages project is asked to perform."""

CLOUDFLARE_STEP = "Configure the Cloudflare Workers credentials"
"""Title of the step only a Cloudflare Workers project is asked to perform."""

R2_STEP = "Configure the R2 upload keys"
"""Title of the step only a site declaring an R2 bucket is asked to perform."""


def _site_project(
    tmp_path, monkeypatch, target: str, *, sphinx: bool = True, r2: bool = False
) -> None:
    """Materialize a project deploying its site to *target*, and enter it.

    The `docs/conf.py` is what `Metadata.is_sphinx` looks for. The GitHub
    Pages step is gated on it; the Cloudflare step follows the declared
    target alone, so *sphinx* can be turned off to model a repository whose
    site is built by its own workflow. *r2* declares the bucket that serves
    the site's oversized files.
    """
    if sphinx:
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "conf.py").write_text(
            "project = 'papaya'\n", encoding="UTF-8"
        )
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'papaya'\nversion = '1.0'\n\n"
        f"[tool.repomatic]\nsite.deploy = '{target}'\n"
        + (
            "site.cloudflare-r2-bucket = 'papaya-files'\n"
            "site.cloudflare-r2-domain = 'files.example.com'\n"
            if r2
            else ""
        ),
        encoding="UTF-8",
    )
    monkeypatch.chdir(tmp_path)


@pytest.mark.parametrize(
    ("target", "rendered", "omitted"),
    (
        pytest.param("github-pages", PAGES_STEP, CLOUDFLARE_STEP, id="github-pages"),
        pytest.param(
            "cloudflare-workers", CLOUDFLARE_STEP, PAGES_STEP, id="cloudflare-workers"
        ),
    ),
)
def test_setup_guide_asks_about_the_configured_host_only(
    tmp_path, monkeypatch, target, rendered, omitted
):
    """Exactly one deploy step renders, the one `site.deploy` names.

    The two hosts want different things set up and only one of them ever runs,
    so a guide showing both sends the maintainer to configure a deployment
    surface nothing publishes to.
    """
    _site_project(tmp_path, monkeypatch, target)
    with _offline_setup_guide() as (_lifecycle, bodies):
        result = _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG])
    assert result.exit_code == 0
    assert rendered in bodies[0]
    assert omitted not in bodies[0]


def test_setup_guide_prefills_a_dated_token_name(tmp_path, monkeypatch):
    """The token name carries its month, in the table and in the fallback form.

    Cloudflare's token list shows what each token can do and never how old it
    is, so the month has to be carried in the name or a one-year expiry has
    nothing to be read against.

    A template URL that names no permission fills in nothing, not even the
    name, so no link may carry a name alone.
    """
    _site_project(tmp_path, monkeypatch, "cloudflare-workers")
    with _offline_setup_guide() as (_lifecycle, bodies):
        result = _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG])
    assert result.exit_code == 0
    stamped = f"papaya-deploy-{datetime.now(UTC):%Y-%m}"
    # Once in the table, once in the account-wide form's `name=`.
    assert bodies[0].count(stamped) == 2
    assert "api-tokens&name=" not in bodies[0]


@pytest.mark.parametrize(
    ("env", "expected_has_issues"),
    (
        pytest.param({}, True, id="no-secret"),
        pytest.param(
            {"HAS_CLOUDFLARE_API_TOKEN": "true"}, False, id="token-alone-closes"
        ),
    ),
)
def test_setup_guide_holds_open_until_the_cloudflare_token_lands(
    tmp_path, monkeypatch, env, expected_has_issues
):
    """The token alone closes the step.

    Unlike the VirusTotal key, a missing token fails the deploy rather than
    skipping it, so it gates closure. Nothing else does: the account is
    derived from the token at run time, so there is no second identifier to
    demand.
    """
    _site_project(tmp_path, monkeypatch, "cloudflare-workers")
    with _offline_setup_guide() as (lifecycle, _bodies):
        result = _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG], env=env)
    assert result.exit_code == 0
    assert lifecycle.call_args_list[0][1]["has_issues"] is expected_has_issues


@pytest.mark.parametrize("r2", (False, True))
def test_setup_guide_asks_for_r2_keys_only_with_a_bucket(tmp_path, monkeypatch, r2):
    """Without a declared bucket, the deploy drops oversized files by design."""
    _site_project(tmp_path, monkeypatch, "cloudflare-workers", r2=r2)
    with _offline_setup_guide() as (_lifecycle, bodies):
        result = _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG])
    assert result.exit_code == 0
    assert (R2_STEP in bodies[0]) is r2


@pytest.mark.parametrize(
    ("env", "expected_has_issues"),
    (
        pytest.param({"HAS_CLOUDFLARE_API_TOKEN": "true"}, True, id="no-keys"),
        pytest.param(
            {"HAS_CLOUDFLARE_API_TOKEN": "true", "HAS_CLOUDFLARE_R2_KEYS": "true"},
            False,
            id="keys-close",
        ),
    ),
)
def test_setup_guide_holds_open_until_the_r2_keys_land(
    tmp_path, monkeypatch, env, expected_has_issues
):
    """A declared bucket without its keys drops the files it exists to serve."""
    _site_project(tmp_path, monkeypatch, "cloudflare-workers", r2=True)
    with _offline_setup_guide() as (lifecycle, bodies):
        result = _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG], env=env)
    assert result.exit_code == 0
    assert "gh secret set CLOUDFLARE_R2_ACCESS_KEY_ID" in bodies[0]
    assert "--domain files.example.com" in bodies[0]
    assert f"papaya-r2-{datetime.now(UTC):%Y-%m}" in bodies[0]
    assert lifecycle.call_args_list[0][1]["has_issues"] is expected_has_issues


def test_setup_guide_asks_a_non_sphinx_site_for_its_cloudflare_credentials(
    tmp_path, monkeypatch
):
    """Declaring the Cloudflare target is the opt-in, Sphinx or not.

    A repository whose site is built by its own workflow (a Pelican blog, a
    hand-rolled static tree) deploys with the same project and the same
    token, so the guide walks it through them. The GitHub Pages step stays
    away: repomatic runs no publisher for that combination.
    """
    _site_project(tmp_path, monkeypatch, "cloudflare-workers", sphinx=False)
    with _offline_setup_guide() as (lifecycle, bodies):
        result = _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG])
    assert result.exit_code == 0
    assert CLOUDFLARE_STEP in bodies[0]
    assert PAGES_STEP not in bodies[0]
    # And the missing credentials hold the issue open, same as for Sphinx.
    assert lifecycle.call_args_list[0][1]["has_issues"] is True


def test_setup_guide_closes_with_github_pages_never_configured(tmp_path, monkeypatch):
    """A Cloudflare Workers project closes its issue with no GitHub Pages source set.

    `check_pages_deployment_source` answers `404` for a repository that never
    enabled Pages, which the step reads as `None` and collapses to incomplete
    because it tolerates no unknown. Gated on `is_sphinx` alone, that wedged
    the guide open forever on a Cloudflare-hosted project, demanding a
    deployment source for a host nothing publishes to.
    """
    _site_project(tmp_path, monkeypatch, "cloudflare-workers")
    unconfigured = CheckResult(None, "Pages deployment source check: skipped.")
    with _offline_setup_guide(pages_ok=unconfigured) as (lifecycle, _bodies):
        result = _invoke(
            ["setup-guide", "--has-pat", "--repo", REPO_SLUG],
            env={"HAS_CLOUDFLARE_API_TOKEN": "true"},
        )
    assert result.exit_code == 0
    assert lifecycle.call_args_list[0][1]["has_issues"] is False


def test_setup_guide_probes_each_step_once():
    """A step's probe runs once, though both its section and the gate read it."""
    with (
        _offline_setup_guide() as (_lifecycle, _bodies),
        patch(
            "repomatic.setup_guide.check_fork_pr_approval_policy",
            return_value=CheckResult(True, "Fork PR approval policy: all."),
        ) as probe,
    ):
        _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG])
    assert probe.call_count == 1


DEPENDABOT_STEP = next(
    step for step in SETUP_STEPS if step.placeholder == "step_dependabot"
)
"""The setup step that asks to stop the Dependabot updates repomatic runs."""

ACTIONS_ONLY_DEPENDABOT = (
    "version: 2\nupdates:\n  - package-ecosystem: github-actions\n    directory: /\n"
)
"""A Dependabot config asking for an update that `sync-action-pins` runs."""

CARGO_ONLY_DEPENDABOT = (
    "version: 2\nupdates:\n  - package-ecosystem: cargo\n    directory: /\n"
)
"""A Dependabot config asking for an update no repomatic job runs."""


@pytest.mark.parametrize(
    ("text", "declined", "alerts", "passed"),
    (
        pytest.param(None, {}, True, True, id="no-config"),
        pytest.param(ACTIONS_ONLY_DEPENDABOT, {}, True, False, id="covered-entry"),
        pytest.param(CARGO_ONLY_DEPENDABOT, {}, True, True, id="uncovered-only"),
        pytest.param("updates: [\n", {}, True, False, id="unparseable"),
        pytest.param(
            ACTIONS_ONLY_DEPENDABOT,
            {"dependabot": {"updates": {"github-actions": "Orchard closed."}}},
            True,
            True,
            id="declined",
        ),
        pytest.param(
            CARGO_ONLY_DEPENDABOT,
            {"dependabot": {"updates": {"cargo": "Orchard closed."}}},
            True,
            True,
            id="record-declining-nothing",
        ),
        pytest.param(None, {}, False, False, id="alerts-off"),
    ),
)
def test_setup_guide_dependabot_step_stays_open_while_dependabot_duplicates_a_job(
    text, declined, alerts, passed, tmp_path, monkeypatch
):
    """The step reads the verdict of the `superseded-dependabot-updates` check.

    It stays open while a file asks for an update a repomatic job runs, and
    while one does not parse. A record entry that declines nothing is a
    `lint-repo` warning only: it names no Dependabot setting to fix.
    """
    monkeypatch.chdir(tmp_path)
    if text is not None:
        target = tmp_path / ".github" / "dependabot.yml"
        target.parent.mkdir()
        target.write_text(text, encoding="UTF-8")
    ctx = LintContext(
        config=Config(lint_repo=LintRepoConfig(declined=declined)),
        repo=REPO_SLUG,
        has_pat=True,
    )
    ctx.__dict__["pat_permissions"] = pat_results() if alerts else MISSING_ALERTS_PAT
    assert DEPENDABOT_STEP.outcome(ctx) is passed


@pytest.mark.parametrize(
    ("owner_type", "tipped"),
    (
        pytest.param("Organization", True, id="organization"),
        pytest.param("User", False, id="user"),
    ),
)
def test_setup_guide_suggests_a_machine_user_to_an_organization(owner_type, tipped):
    """The owner type comes off the repository object the checks read too."""
    with _offline_setup_guide(owner_type=owner_type) as (_lifecycle, bodies):
        _invoke(["setup-guide", "--has-pat", "--repo", REPO_SLUG])
    assert ("**For organizations**" in bodies[0]) is tipped


def test_every_setup_step_feeds_the_close_gate():
    """Every rendered step decides the issue's fate, or is exempt on purpose.

    A step whose outcome no gate reads renders its ❌ into a body nobody
    reopens. `sha_pinning_ok` shipped that way: the guide closed itself with
    "repository settings complete" while the setting was off, and the only
    remaining symptom was a `lint-repo` warning nobody reads twice. Asserting
    over the table means the next step has to be gated or exempted
    deliberately.
    """
    ungated = {
        step.title
        for step in SETUP_STEPS
        if not step.gates_closure and step.title not in GATE_EXEMPT_STEPS
    }
    assert not ungated, f"setup steps rendered but never gated: {sorted(ungated)}"
    # Keep the exemptions honest: a title that no longer renders must not
    # linger here, silently excusing a future step that reuses the name.
    assert GATE_EXEMPT_STEPS <= {step.title for step in SETUP_STEPS}


GITHUB_ALERT = re.compile(
    r"^\s*> \[!(?:NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]", re.MULTILINE
)
"""A GitHub alert marker, which renders as literal text inside `<details>`."""


@pytest.mark.parametrize(
    ("name", "body"),
    (
        *(
            pytest.param(
                step.template, PrTemplate.load(step.template).body, id=step.template
            )
            for step in SETUP_STEPS
        ),
        pytest.param("CANNOT_VERIFY", CANNOT_VERIFY, id="CANNOT_VERIFY"),
    ),
)
def test_setup_steps_carry_no_github_alert(name, body):
    """Every step renders inside a `<details>` block, where GitHub renders no alert.

    A `> [!NOTE]` there shows its marker as plain text in the issue. A step
    writes its notes as emoji-labelled quotes instead, like the organization tip.
    """
    assert not GITHUB_ALERT.search(body), (
        f"{name} uses GitHub alert syntax, which the setup guide's <details>"
        " blocks render as plain text. Write `> ⚠️ **Warning**: …` instead."
    )


def test_setup_step_placeholders_match_the_template():
    """Every step fills a `$placeholder` the guide template actually declares.

    A step whose placeholder the template never names renders into nothing,
    and `string.Template.substitute` raises on a template placeholder no step
    fills, so the two rosters have to agree exactly.
    """
    body = PrTemplate.load("setup-guide").body
    declared = set(re.findall(r"\$([_a-z][_a-z0-9]*)", body))
    filled = {step.placeholder for step in SETUP_STEPS}
    assert filled <= declared, f"steps fill unknown placeholders: {filled - declared}"
    # The template's remaining placeholders are the ones the driver fills.
    assert declared - filled == {
        "missing_permissions_section",
        "org_tip",
        "repo_url",
    }
